"""Page through source evidence for the target rows of a normalized relationship."""
from hashlib import sha256

from dashboard_templates import template_revisions
from view_edits import current_dependent_views
from deterministic_json import compact_sorted_json
from relationship_tools import (
    build_relation_condition, build_right_relation_cte, non_empty_key_condition, normalize_pre_aggregation,
    load_relationships, qualified, right_measure_sql,
)
from sqlite_helpers import quote_identifier, table_columns


GROUPS = {"unique": "matches = 1", "missing": "matches = 0", "multiple": "matches > 1"}
PAGE_SIZE = 20


class RelationshipEditConflict(ValueError):
    code = "RELATIONSHIP_EDIT_CONFLICT"

    def __init__(self, message="这条关系已被修改或删除，请重新加载并核对。"):
        super().__init__(message)


def relationship_revision(connection, relation):
    d = connection.descriptor
    if not d.user_workspace_key or not d.workspace_key:
        return ""
    keys = ("relationKey", "leftTableKey", "rightTableKey", "fieldMappings", "relationFilters",
            "preAggregation", "joinType", "enabled", "name", "talentSync", "validation",
            "sort", "domainEnhancementSource", "createdAt", "updatedAt")
    return sha256(compact_sorted_json([d.user_workspace_key, d.workspace_key, *(relation.get(k) for k in keys)]).encode()).hexdigest()


def validate_relationship_edit(connection, payload, key, usage_for=None, *, check_views=False):
    """Use the display revision, checked again inside the audited mutation before changing anything."""
    if "expectedRelationshipRevision" not in payload:
        return
    expected = payload["expectedRelationshipRevision"]
    current = next((r for r in load_relationships(connection) if r["relationKey"] == key), None)
    if not current or not expected or expected != relationship_revision(connection, current):
        raise RelationshipEditConflict()
    if check_views:
        affected = current_dependent_views(connection, current)
        confirmed = payload.get("confirmedViews", [])
        if (not isinstance(confirmed, list) or sorted(map(compact_sorted_json, affected)) != sorted(map(compact_sorted_json, confirmed))):
            raise RelationshipEditConflict("补入字段所影响的视图尚未确认或已发生变化，请刷新并重新核对影响范围。")
    if usage_for:
        # The confirmation covers the exact widgets and the dashboard versions the user saw.
        usage = usage_for(connection, current, include_scope=True)
        revisions = template_revisions(connection) if usage else {}
        actual = [{"dashboardKey": w["dashboardKey"], "moduleKey": w["moduleKey"],
                   "revision": revisions.get(w["dashboardKey"], {}).get("templateRevision")} for w in usage]
        confirmed = payload.get("confirmedWidgets", [])
        if (not isinstance(confirmed, list) or any(not item["revision"] for item in actual)
                or sorted(map(compact_sorted_json, actual)) != sorted(map(compact_sorted_json, confirmed))):
            raise RelationshipEditConflict("使用此关系的看板或组件已变化。请刷新后重新核对影响范围。")


def compare_relationship_mapping(connection, relation, pair):
    """Count both sets of physical matches in one statement, before any aggregation."""
    if not isinstance(pair, dict) or set(pair) != {"leftField", "rightField"}:
        raise ValueError("请分别选择一个目标字段和来源字段")
    left, right = relation["leftTableKey"], relation["rightTableKey"]
    mappings = relation["fieldMappings"]
    targets, sources = table_columns(connection, left), table_columns(connection, right)
    for field, allowed in (("leftField", targets), ("rightField", sources)):
        value = pair[field]
        if (not isinstance(value, str) or not value.strip() or value == "id" or value not in allowed
                or any(m[field] == value for m in mappings)):
            raise ValueError("所选字段不存在或已参与匹配，请重新选择")
    proposal = [*mappings, pair]
    normalize_pre_aggregation(relation.get("preAggregation"), proposal, list(sources))
    cte, params, _ = build_right_relation_cte(right, mappings, relation["relationFilters"], None)
    current = build_relation_condition(mappings, right_keys_non_empty=True)
    proposed = build_relation_condition(proposal, right_keys_non_empty=True)
    keys = list(dict.fromkeys(m["leftField"] for m in proposal))
    projected = ", ".join(f"LEFT(CAST({qualified('l', key)} AS VARCHAR), 120) AS v{i}" for i, key in enumerate(keys))
    identity = 'l."id"' if "id" in targets else "NULL"
    order = ", ".join(f"v{i}" for i in range(len(keys)))
    rows = connection.execute(f"""{cte},
        narrowed AS (
            SELECT * FROM right_relation r WHERE {non_empty_key_condition("r", [pair["rightField"]])}
        ), compared AS (
            SELECT {identity} AS target_id, {projected},
                (SELECT COUNT(*) FROM right_relation r WHERE {current}) AS old_n,
                (SELECT COUNT(*) FROM narrowed r WHERE {proposed}) AS new_n
            FROM {quote_identifier(left)} l
        ), tagged AS (
            SELECT *, LEAST(old_n, 2) AS old_group, LEAST(new_n, 2) AS new_group
            FROM compared
        )
        SELECT old_group, new_group, COUNT(*) OVER bucket AS n, target_id, old_n, new_n, {order}
        FROM tagged
        WINDOW bucket AS (PARTITION BY old_group, new_group)
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY old_group, new_group ORDER BY old_n DESC, target_id, {order}
        ) <= 3
        ORDER BY old_group, new_group, target_id, {order}""", params).fetchall()
    before, after = dict.fromkeys(GROUPS, 0), dict.fromkeys(GROUPS, 0)
    groups = ["missing", "unique", "multiple"]
    changes = {}
    for row in rows:
        a, b = groups[row[0]], groups[row[1]]
        if (a, b) not in changes:
            count = int(row[2])
            before[a] += count
            after[b] += count
            changes[a, b] = {"before": a, "after": b, "count": count, "examples": []}
        if a != b:
            changes[a, b]["examples"].append({
                "id": str(row[3]) if row[3] is not None else None,
                "oldMatches": int(row[4]), "newMatches": int(row[5]),
                "values": [row[6 + i] for i in range(len(keys))],
            })
    return {"before": before, "after": after, "fields": keys,
            "changes": [v for (a, b), v in changes.items() if a != b]}


def relationship_effect_page(connection, relation, group="unique", offset=0):
    if not isinstance(group, str) or group not in GROUPS or type(offset) is not int or not 0 <= offset <= 2**63 - 1:
        raise ValueError("无效的补字段预览分组或分页位置")
    left, right = relation["leftTableKey"], relation["rightTableKey"]
    mappings = relation["fieldMappings"]
    aggregation = relation.get("preAggregation")
    measures = (aggregation or {}).get("measures", [])
    left_fields, right_fields = set(table_columns(connection, left)), set(table_columns(connection, right))
    cte, params, _ = build_right_relation_cte(right, mappings, relation["relationFilters"], aggregation)
    right_keys = list(dict.fromkeys(m["rightField"] for m in mappings))
    # Number physical target records, including separate rows sharing all match keys.
    left_order = list(dict.fromkeys(
        (["id"] if "id" in left_fields else []) + [m["leftField"] for m in mappings]
        + [f for m in measures for f in (m["field"], m["outputField"]) if f in left_fields]
    ))
    condition = build_relation_condition(mappings, right_keys_non_empty=True)
    names = {field: f"v{i}" for i, field in enumerate(left_order)}
    projected = ", ".join(f"{qualified('l', field)} AS {alias}" for field, alias in names.items())
    page_mappings = [{**m, "leftField": names[m["leftField"]]} for m in mappings]
    classified = f"""{cte}, valid_source AS (
        SELECT * FROM right_scoped r WHERE {non_empty_key_condition("r", right_keys)}
    ), classified AS (
        SELECT {projected}, ROW_NUMBER() OVER (ORDER BY {', '.join(qualified('l', f) for f in left_order)}) AS target_no,
               (SELECT COUNT(*) FROM valid_source r WHERE {condition}) AS matches
        FROM {quote_identifier(left)} l
    ) """
    totals = connection.execute(classified + "SELECT " + ", ".join(
        f"COUNT(*) FILTER (WHERE {where})" for where in GROUPS.values()) +
        ", COALESCE(SUM(matches) FILTER (WHERE matches > 1), 0), COALESCE(MAX(matches), 0) FROM classified",
        params).fetchone()
    counts = dict(zip(GROUPS, map(int, totals)))
    columns, expressions = [], []

    def column(side, field, expression):
        columns.append({"side": side, "field": field})
        expressions.append(f"CAST({expression} AS VARCHAR) AS c{len(columns)}")

    if group == "missing":
        checks = [f"WHEN NOT ({non_empty_key_condition('p', [m['leftField'] for m in page_mappings])}) THEN '匹配字段为空'"]
        if relation["relationFilters"]:
            raw_match = build_relation_condition(page_mappings, "p", "raw")
            checks.append(f"WHEN EXISTS (SELECT 1 FROM {quote_identifier(right)} raw WHERE {raw_match}) THEN '来源行被筛选条件排除'")
        if len(mappings) > 1:
            first_match = build_relation_condition(page_mappings[:1], "p", "raw")
            checks.append(f"WHEN EXISTS (SELECT 1 FROM right_scoped raw WHERE {first_match}) THEN '首个匹配字段相同，其余条件未同时满足'")
        column("reason", "原因", "CASE " + " ".join(checks) + " ELSE '来源中没有对应键值' END")
    # Present each existing local field next to the value supplied by this rule.
    for measure in sorted(measures, key=lambda m: not (m["field"] in left_fields or m["outputField"] in left_fields)):
        source, output = measure["field"], measure["outputField"]
        for original in dict.fromkeys([source, output]):
            if original in left_fields:
                column("original", original, qualified("p", names[original]))
        if measure["aggregation"] == "none":
            column("passthrough", output, qualified("r", source))
        else:
            column("candidate", source, qualified("r", source))
            column("aggregate", output, right_measure_sql("a", right_keys[0], measure))
    for mapping in mappings:
        column("targetKey", mapping["leftField"], qualified("p", names[mapping["leftField"]]))
        column("sourceKey", mapping["rightField"], qualified("r", mapping["rightField"]))
    if "id" in right_fields:
        column("sourceRow", "id", qualified("r", "id"))
    extra_join = ""
    if any(m["aggregation"] != "none" for m in measures):
        extra_join = " LEFT JOIN right_relation a ON " + " AND ".join(
            f"{qualified('r', f)} = {qualified('a', f)}" for f in right_keys)
    source_order = list(dict.fromkeys((["id"] if "id" in right_fields else []) + right_keys + [m["field"] for m in measures]))
    target_id = f"CAST(p.{names['id']} AS VARCHAR)" if "id" in left_fields else "NULL"
    detail = connection.execute(f"""{classified}
        SELECT p.target_no, p.matches, {target_id} AS target_id, {', '.join(expressions)}
        FROM classified p LEFT JOIN valid_source r
          ON {build_relation_condition(page_mappings, "p", "r", right_keys_non_empty=True)}
        {extra_join} WHERE p.{GROUPS[group]}
        ORDER BY p.target_no, {', '.join(qualified('r', f) for f in source_order)}
        LIMIT ? OFFSET ?""", (*params, PAGE_SIZE + 1, offset)).fetchall() if counts[group] else []
    return {"counts": counts, "candidateRows": int(totals[3]), "maxMatches": int(totals[4]),
            "columns": columns, "hasMore": len(detail) > PAGE_SIZE, "hasTargetId": "id" in left_fields,
            "pageSize": PAGE_SIZE, "rows": [{"target": row[0], "matches": row[1], "targetId": row[2],
                                             "values": [row[i + 3] for i in range(len(columns))]}
                                            for row in detail[:PAGE_SIZE]]}

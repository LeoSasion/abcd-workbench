"""Shared merge predicates, persistent counts and an on-demand, masked preview."""

import re
from typing import Any

from security_utils import is_sensitive_config_key, string_contains_embedded_secret
from sqlite_helpers import quote_identifier


SAMPLE_ROWS = 6
SAMPLE_FIELDS = 5
SAMPLE_CHARS = 80
SHOP_IDS = {"店铺id", "店铺编号", "店铺编码", "门店id", "门店编号", "门店编码",
            "shopid", "shopcode", "storeid", "storecode"}
SHOP_LABELS = {"店铺标记", "店铺名称", "店铺", "店名", "门店标记", "门店名称", "门店",
               "shopname", "shop", "storename", "store"}
PLATFORM_IDS = {"平台id", "平台编号", "平台编码", "platformid", "platformcode"}
PLATFORM_NAMES = {"平台", "平台名称", "交易平台", "platform", "platformname"}
MISSING_ID_SQL = "('', '-', '--', '0', '/')"
PRIVATE_FIELD = re.compile(
    r"密码|口令|密钥|令牌|凭据|验证码|身份证|证件|银行卡|卡号|收件|收货|联系人|联系地址|姓名|地址|电话|手机|邮箱|"
    r"买家|用户昵称|真实姓名|客户姓名|微信|phone|mobile|email|address|recipient|contact|fullname|idcard|bankcard",
    re.I,
)


def normalized_column_sql(alias: str, field: str) -> str:
    return f"COALESCE(TRIM(CAST({alias}.{quote_identifier(field)} AS TEXT)), '')"


def fillable_column_sql(column: str) -> str:
    return f"{normalized_column_sql('t', column)} = '' AND {normalized_column_sql('s', column)} <> ''"


def all_empty_key_sql(alias: str, unique_fields: list[str]) -> str:
    return " AND ".join(f"{normalized_column_sql(alias, field)} = ''" for field in unique_fields)


def join_unique_key_sql(target: str, incoming: str, unique_fields: list[str]) -> str:
    equals = " AND ".join(
        f"{normalized_column_sql(target, field)} = {normalized_column_sql(incoming, field)}"
        for field in unique_fields
    )
    # Equality of the normalized keys makes the two empty-key tests equivalent.
    # Filter the target so a LEFT JOIN can keep every incoming row and still
    # hash the keys, including when the entire target is much larger than the file.
    return f"({equals}) AND NOT ({all_empty_key_sql(target, unique_fields)})"


def shop_fields(columns, *, for_merge=False):
    # Keep every physical column, including equivalent spellings. A group
    # label such as “直营” can describe many independently numbered stores.
    names = [(field, re.sub(r"[ _-]", "", field.lower())) for field in columns]
    ids = [field for field, name in names if name in SHOP_IDS]
    labels = [field for field, name in names if name in SHOP_LABELS]
    # An explicit platform ID takes precedence over its display name.
    platform_ids = [field for field, name in names if name in PLATFORM_IDS]
    platform = platform_ids or [field for field, name in names if name in PLATFORM_NAMES]
    # Explicit platform IDs can disambiguate orders even in the absence
    # of a shop column. A generic platform label alone is not an ID.
    if not (ids or labels):
        platform = platform_ids if for_merge else []
    return ids, labels, platform, bool(platform_ids)


def _identity_checks(ids, labels, platform, selected):
    checks = {}
    aliases = {}
    for group in (ids, platform):
        # Match the review planner: different columns for one identifier must agree
        # within a row, even when both files repeat the same contradiction.
        for index, field in enumerate(group):
            source, current = normalized_column_sql("s", field), normalized_column_sql("t", field)
            if index:
                aliases[field] = f"{source} <> {normalized_column_sql('s', group[0])}"
            extra = f" OR {aliases[field]}" if index else ""
            checks[field] = f"({source} IN {MISSING_ID_SQL} OR {source} <> {current}{extra})"
    # A rename is safe only when the user chose a stable identifier and
    # all present identifiers agree. Otherwise inspect labels as well.
    if not set(ids).intersection(selected):
        for field in labels:
            if field not in selected:
                source, current = normalized_column_sql("s", field), normalized_column_sql("t", field)
                checks[field] = f"({source} <> '' AND {current} <> '' AND {source} <> {current})"
    return checks, aliases


def shop_conflict_message(check: dict) -> str:
    if check.get("platformOnly"):
        hint = "请先核对同一行中不一致的平台编号" if check.get("conflictingIds") else "请核对平台编号和唯一键"
        return f"平台编号待核，已暂停合并。本次写入 0 行，{hint}并重新预演。"
    if check.get("conflictingIds"):
        return "店铺身份待核，已暂停合并。本次写入 0 行，请先核对同一行中不一致的店铺或平台标识，再重新预演。"
    ids = check.get("identityFields")
    uncertain = (check.get("missingFileRows") or check.get("missingTargetRows")
                 or ids and not set(ids).intersection(check.get("conflictFields", [])))
    reason = "店铺身份待核" if uncertain else "跨店同号"
    return reason + "，已暂停合并。本次写入 0 行，请调整唯一键并重新预演。"


def _collisions(connection: Any, stage: str, target: str, selected: list[str],
                checks: dict[str, str], ids: list[str], aliases: dict[str, str]) -> dict | None:
    """Count each conflicting key once, including rows hidden by last-in-file deduplication."""
    multiple, fields, sort_key, indicators = [], [], [], []
    for i, (field, mismatch) in enumerate(checks.items()):
        value = normalized_column_sql("s", field)
        source = value if field in ids else f"NULLIF({value}, '')"
        differs = f"MIN({source}) <> MAX({source})"
        if field in ids:
            # Deduplication loses rows even when the key has no target yet.
            differs += f" OR (COUNT(*)>1 AND MIN({source}) IN {MISSING_ID_SQL})"
            if field in aliases:
                differs += f" OR (COUNT(*)>1 AND BOOL_OR({aliases[field]}))"
        multiple.append(f"({differs})")
        fields.append(f"({differs} OR BOOL_OR(t.id IS NOT NULL AND {mismatch})) AS conflict_{i}")
        indicators.append(f"BOOL_OR(conflict_{i})")
        sort_key.append(value)
    by_shop = "row(" + ", ".join([*sort_key, "s.__row_no"]) + ")"
    by_key = ", ".join(normalized_column_sql("s", field) for field in selected)
    row = connection.execute(f"""
        WITH grouped AS (
            SELECT COUNT(*) AS incoming, COUNT(t.id)>0 AS existing,
                   {' OR '.join(multiple)} AS multiple, {', '.join(fields)},
                   arg_min(s.__row_no, {by_shop}) AS first_shop,
                   arg_max(s.__row_no, {by_shop}) AS last_shop
            FROM {quote_identifier(stage)} s LEFT JOIN {quote_identifier(target)} t
              ON {join_unique_key_sql('t', 's', selected)}
            WHERE NOT ({all_empty_key_sql('s', selected)})
            GROUP BY {by_key}
        ), conflicts AS (
            SELECT * FROM grouped WHERE {' OR '.join(f'conflict_{i}' for i in range(len(checks)))}
        )
        SELECT COUNT(*), SUM(incoming), COUNT(*) FILTER (WHERE existing), COUNT(*) FILTER (WHERE multiple),
               MIN(first_shop, 3), arg_min(last_shop, first_shop, 3), {', '.join(indicators)}
        FROM conflicts
    """).fetchone()
    if not row[0]:
        return None
    return {
        "collisionGroups": int(row[0]), "affectedFileRows": int(row[1]), "affectedTargetRows": int(row[2]),
        "fileCollisionGroups": int(row[3]), "sampleRows": sorted(set(row[4] + row[5])),
        "conflictFields": [field for i, field in enumerate(checks) if row[6 + i]],
    }


def shop_key_advice(
    connection: Any, stage: str, target: str, columns: list[str], selected: list[str], *, collision_rows: int | None = None,
) -> dict | None:
    """Count full-key conflicts before file deduplication, including shops hidden by the last row."""
    ids, labels, platform, _ = shop_fields(columns, for_merge=True)
    checks, aliases = _identity_checks(ids, labels, platform, selected)
    if not checks:
        return None
    # The target must be unique before joining. An ambiguous target follows
    # its existing hard refusal and can only offer a candidate for a new plan.
    conflicts = None
    if collision_rows is not None:
        conflicts = _collisions(connection, stage, target, selected, checks, ids + platform, aliases)
        if not conflicts:
            return None
    conflicts_at = (conflicts or {}).get("conflictFields", [])
    identity = platform + (ids or (labels if platform else conflicts_at or list(checks)))
    shop = next((field for field in identity if field in conflicts_at), identity[0])
    # A mutable label in the key would turn the next rename into an insert.
    basis = [f for f in selected if f not in identity and not (ids and f in labels)]
    candidate = [*identity, *basis]
    incomplete = " OR ".join(normalized_column_sql('s', field) +
                             (f" IN {MISSING_ID_SQL}" if field in ids + platform else " = ''") for field in candidate)
    by_key = ", ".join(normalized_column_sql("s", field) for field in basis)
    shop_key = "row(" + ", ".join(normalized_column_sql("s", field) for field in identity) + ")"

    inconsistent = " OR ".join(aliases.values()) or "FALSE"

    def stats(table: str) -> tuple[int, int, int, bool]:
        row = connection.execute(f"""
            WITH keys AS (
                SELECT COUNT(*) AS n, COUNT(*) FILTER (WHERE {incomplete}) AS missing,
                       BOOL_OR({inconsistent}) AS inconsistent,
                       COUNT(DISTINCT {shop_key}) FILTER (WHERE NOT ({incomplete})) AS shops
                FROM {quote_identifier(table)} s {'GROUP BY ' + by_key if by_key else ''}
            )
            SELECT COUNT(*) FILTER (WHERE shops > 1), COALESCE(SUM(missing), 0),
                   COALESCE(SUM(n - missing - shops), 0), BOOL_OR(inconsistent)
            FROM keys
        """).fetchone()
        return int(row[0]), int(row[1]), int(row[2]), bool(row[3])

    file_groups, file_missing, file_duplicates, file_conflict = stats(stage)
    target_groups, target_missing, target_duplicates, target_conflict = stats(target)
    conflicting_ids = file_conflict or target_conflict
    if not (conflicts or file_groups or target_groups):
        return None
    return {
        "shopField": shop, "identityFields": platform + ids, "labelFields": labels,
        "collisionRows": collision_rows, "fileCollisionGroups": file_groups,
        "targetCollisionGroups": target_groups, "missingFileRows": file_missing, "missingTargetRows": target_missing,
        "remainingDuplicateRows": file_duplicates, "remainingTargetDuplicates": target_duplicates,
        **({"platformOnly": True} if not ids and not labels else {}),
        **({"conflictingIds": True} if conflicting_ids else {}),
        "suggestedFields": [] if (not basis or file_missing or target_missing or target_duplicates or conflicting_ids
                                   or set(candidate) == set(selected)) else candidate,
        **(conflicts or {}),
    }


def merge_review_summary(
    connection: Any, stage: str, dedup: str, target: str, columns: list[str], selected: list[str], rule: str,
    *, duplicate_rows: int, preview: bool,
) -> tuple[int, int, dict | None]:
    """Share one hash join for direct, preview and write-time checks. Never seal cell values."""
    protect = rule in {"overwrite", "fillEmpty"}
    ids, labels, platform, _ = shop_fields(columns, for_merge=True)
    checks, _ = _identity_checks(ids, labels, platform, selected) if preview or protect else ({}, {})
    collision = f"t.id IS NOT NULL AND ({' OR '.join(checks.values())})" if checks else "FALSE"
    matched = f"NOT ({all_empty_key_sql('t', selected)})"
    if rule == "fillEmpty":
        changed = " OR ".join(f"({fillable_column_sql(column)})" for column in columns)
    elif preview or rule == "overwrite":
        changed = " OR ".join(
            f"t.{quote_identifier(column)} IS DISTINCT FROM s.{quote_identifier(column)}" for column in columns
        )
    else:
        changed = "FALSE"
    samples = f""", MIN(n, 2) FILTER (WHERE collision), MIN(n, 3) FILTER (WHERE matched AND changed),
                    MIN(n, 2) FILTER (WHERE NOT matched), MIN(n, {SAMPLE_ROWS})""" if preview else ""
    counts = connection.execute(f"""
        WITH impacts AS (
            SELECT s.__row_no AS n, {matched} AS matched, ({collision}) AS collision, ({changed}) AS changed
            FROM temp.{quote_identifier(dedup)} s LEFT JOIN {quote_identifier(target)} t
              ON {join_unique_key_sql('t', 's', selected)}
        )
        SELECT COUNT(*) FILTER (WHERE matched), COUNT(*) FILTER (WHERE matched AND changed),
               COUNT(*) FILTER (WHERE collision) {samples}
        FROM impacts
    """).fetchone()
    matched_rows, changed_rows, collisions = map(int, counts[:3])
    check = None
    if checks and (collisions or duplicate_rows):
        check = shop_key_advice(connection, stage, target, columns, selected, collision_rows=collisions)
    if check:
        check["blocked"] = protect
        collision_samples = check.pop("sampleRows")
        if protect:
            return matched_rows, changed_rows, {"sampleRows": collision_samples, "shopCheck": check}
    if not preview:
        return matched_rows, changed_rows, None
    numbers = dict.fromkeys(n for group in counts[3:] for n in group or [])
    review = {"sampleRows": list(numbers)[:SAMPLE_ROWS], "shopCheck": check}
    if ids and labels and not check:
        review["shopIdentity"] = {"identityFields": ids, "labelFields": labels,
                                  "byId": bool(set(ids).intersection(selected))}
    return matched_rows, changed_rows, review


def _display_value(field: str, value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    if (len(value) > SAMPLE_CHARS or is_sensitive_config_key(field) or PRIVATE_FIELD.search(field)
            or string_contains_embedded_secret(value) or "@" in value or re.search(r"\d{11,}", value)):
        return "已隐藏"
    return value


def merge_review_rows(connection: Any, stage: str, target: str, rule_preview: dict, columns: list[str]) -> list[dict]:
    """Only resolve sealed row numbers after the caller verifies both source and target versions."""
    plan = rule_preview["mergePlan"]
    numbers = plan["review"]["sampleRows"][:SAMPLE_ROWS]
    if not numbers:
        return []
    keys = rule_preview["uniqueFields"]
    rule = rule_preview["conflictRule"]
    check = plan["review"].get("shopCheck") or {}
    blocked_fields = set(check.get("conflictFields") or [check["shopField"]]) if check.get("blocked") else set()
    if blocked_fields and check.get("conflictingIds"):
        # Column-by-column values may be identical across the two files. Show
        # the related identifiers so the discrepancy within a row is visible.
        ids, _, platforms, _ = shop_fields(columns, for_merge=True)
        for group in (ids, platforms):
            if not blocked_fields.isdisjoint(group):
                blocked_fields.update(group)
    values = []
    for column in columns:
        field = quote_identifier(column)
        values.extend([
            f"LEFT(CAST(t.{field} AS VARCHAR), {SAMPLE_CHARS + 1})",
            f"LEFT(CAST(s.{field} AS VARCHAR), {SAMPLE_CHARS + 1})",
            fillable_column_sql(column) if rule == "fillEmpty" else f"t.{field} IS DISTINCT FROM s.{field}",
        ])
    rows = connection.execute(f"""
        SELECT s.__row_no, NOT ({all_empty_key_sql('t', keys)}), {', '.join(values)}
        FROM {quote_identifier(stage)} s LEFT JOIN {quote_identifier(target)} t
          ON {join_unique_key_sql('t', 's', keys)}
        WHERE s.__row_no IN (SELECT UNNEST(?)) ORDER BY s.__row_no LIMIT {SAMPLE_ROWS}
    """, (numbers,)).fetchall()
    result = []
    for row in rows:
        number, matched = row[0], row[1]
        action = "abort" if plan["willAbort"] else rule if matched else "insert"
        changes = []
        for i, column in enumerate(columns):
            before, incoming, changed = row[2 + 3*i:5 + 3*i]
            if blocked_fields:
                if column not in blocked_fields:
                    continue
            elif action in {"abort", "keepExisting"} or (matched and not changed):
                continue
            if not matched and (column in keys or not incoming):
                continue
            changes.append({"field": column, "before": _display_value(column, before),
                            "after": _display_value(column, incoming)})
        if matched and not changes and action in {"overwrite", "fillEmpty"}:
            action = "unchanged"
        result.append({
            "rowNumber": number, "action": action,
            "keys": [{"field": key, "value": _display_value(key, row[3 + 3*columns.index(key)])} for key in keys[:3]],
            "changes": changes[:SAMPLE_FIELDS], "moreChanges": max(0, len(changes) - SAMPLE_FIELDS),
        })
    return result

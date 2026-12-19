"""Compare the rendered view or source with its scoped state inside the write transaction."""
from __future__ import annotations

from hashlib import sha256

from workspace_schema import NAV_TABLE, TABLE_VIEW_TABLE
from stored_json import decode_json_object_or_empty
from deterministic_json import compact_sorted_json
from sqlite_helpers import quote_identifier, table_columns, table_exists
from calculated_fields import analysis_field_names
from table_query_tools import detail_field_sources, external_detail_relationships


class ViewEditConflict(ValueError):
    def __init__(self, *, source=False):
        self.code = "VIEW_SOURCE_CHANGED" if source else "VIEW_EDIT_CONFLICT"
        super().__init__("来源表或工作区已变化，请核对后再保存视图。" if source else
                         "此视图已在其他页面修改或删除，本次操作未写入。")


def _revision(connection, kind, *values):
    d = connection.descriptor
    if not d.user_workspace_key or not d.workspace_key:
        return ""
    return sha256(compact_sorted_json([d.user_workspace_key, d.workspace_key, kind, *values]).encode()).hexdigest()


def _dependent_view(key, name, revision, config, outputs):
    if config.get("analysisType") == "pivot" or not outputs:
        return None
    columns = config.get("columns")
    used = {str(v) for v in columns} if isinstance(columns, list) else set(outputs)
    sort = config.get("sort")
    if isinstance(sort, dict):
        used.add(str(sort.get("field") or sort.get("key") or "").strip())
    filters = config.get("filters")
    if isinstance(filters, list):
        used.update(str(f.get("field") or "").strip() for f in filters if isinstance(f, dict) and f.get("enabled") is not False)
    elif isinstance(filters, dict):
        # Mirror getViewFilters. A scalar 0 or false is a nonempty filter.
        for field, rule in filters.items():
            enabled = rule.get("enabled") is not False if isinstance(rule, dict) else rule is not None and str(rule).strip()
            if enabled:
                used.add(field)
    search_columns = config.get("searchColumns")
    if isinstance(search_columns, list) and search_columns:
        used.update(str(c) for c in search_columns)
    elif str(config.get("search") or "").strip() or config.get("searchTerms"):
        used.update(outputs)
    fields = sorted(used.intersection(outputs))
    return {"viewKey": key, "name": name, "revision": revision, "fields": fields} if fields else None


def current_dependent_views(connection, relation):
    """Confirm view dependencies against the transaction's current field ownership."""
    if not relation["enabled"] or not relation.get("preAggregation") or not table_exists(connection, TABLE_VIEW_TABLE):
        return []
    table = relation["leftTableKey"]
    if not table_exists(connection, table):
        return []
    models = external_detail_relationships(connection, table, analysis_field_names(connection, table))
    outputs = {m["outputField"] for item in models if item["relationKey"] == relation["relationKey"]
               for m in item["preAggregation"]["measures"]}
    affected = []
    if outputs:
        rows = connection.execute(
            f'SELECT "id", "视图键", "模块键", "数据表键", "视图名称", "标签名", "排序", "配置JSON" '
            f'FROM {quote_identifier(TABLE_VIEW_TABLE)} WHERE "数据表键" = ?', (table,),
        ).fetchall()
        for row in rows:
            config = decode_json_object_or_empty(row[7])
            revision = _revision(connection, "view", *(row[i] for i in range(7)), config)
            impact = _dependent_view(row[1], row[4], revision, config, outputs)
            if impact:
                affected.append(impact)
    return affected


def annotate_view_targets(connection, payload):
    # Hash exactly what was rendered. A separate lookup could pin a fresher
    # revision than the configuration the editor actually received.
    for view in payload["config"]["tableViews"]:
        view["viewRevision"] = _revision(
            connection, "view", view["id"], view["viewKey"], view["moduleKey"], view["tableKey"],
            view["name"], view["tagName"], view["sort"], view["config"],
        )
    payload["detailFieldSources"] = detail_field_sources(payload)
    by_table = {}
    for view in payload["config"]["tableViews"]:
        by_table.setdefault(view["tableKey"], []).append(view)
    for model in payload["config"]["relationships"]:
        table = model["leftTableKey"]
        outputs = {field for field, key in payload["detailFieldSources"].get(table, {}).items()
                   if key == model["relationKey"]}
        if not outputs:
            continue
        for view in by_table.get(table, []):
            impact = _dependent_view(view["viewKey"], view["name"], view["viewRevision"], view["config"], outputs)
            if impact:
                model.setdefault("dependentViews", []).append(impact)
    for module in payload["config"]["navigation"]:
        table = module["tableKey"]
        if module["type"] == "table" and table in payload["tableColumns"]:
            module["sourceRevision"] = _revision(
                connection, "source", module["id"], module["moduleKey"], table, module["name"], payload["tableColumns"][table],
            )


def validate_view_source(connection, payload, module, table):
    if "expectedSourceRevision" not in payload:
        return
    row = connection.execute(
        f'SELECT "id", "模块名称" FROM {quote_identifier(NAV_TABLE)} '
        'WHERE "模块类型"=? AND "模块键"=? AND "数据表键"=?', ("table", module, table),
    ).fetchone()
    expected = payload.get("expectedSourceRevision")
    if not row or not isinstance(expected, str) or not expected:
        raise ViewEditConflict(source=True)
    columns = [name for name in table_columns(connection, table) if name != "id"]
    if expected != _revision(connection, "source", row[0], module, table, row[1], columns):
        raise ViewEditConflict(source=True)


def validate_view_edit(connection, payload, key):
    if "expectedViewRevision" not in payload:
        return
    row = connection.execute(
        f'SELECT "id", "模块键", "数据表键", "视图名称", "标签名", "排序", "配置JSON" '
        f'FROM {quote_identifier(TABLE_VIEW_TABLE)} WHERE "视图键"=?', (key,),
    ).fetchone()
    expected = payload["expectedViewRevision"]
    if (not row or not isinstance(expected, str) or not expected
            or expected != _revision(connection, "view", row[0], key, row[1], row[2], row[3],
                                     row[4], row[5], decode_json_object_or_empty(row[6]))):
        raise ViewEditConflict()

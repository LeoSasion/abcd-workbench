"""仪表盘筛选的数据源、状态投影与按 ID 移除规则。"""
from __future__ import annotations

import sqlite3
from typing import Any

from calculated_fields import analysis_field_names
from sqlite_helpers import quote_identifier, table_exists
from stored_json import decode_json_or_default
from workspace_schema import DASHBOARD_WIDGET_TABLE


def dashboard_widget_table_keys(connection: sqlite3.Connection, dashboard_key: str) -> list[str]:
    if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
        return []
    keys: list[str] = []
    rows = connection.execute(
        f'SELECT "数据源键", "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} '
        'WHERE "仪表盘键" = ? AND "启用" = 1 ORDER BY "排序", "id"',
        (dashboard_key,),
    ).fetchall()
    for row in rows:
        config = decode_json_or_default(row["配置JSON"], {})
        relationship = config.get("relationship") if isinstance(config, dict) and isinstance(config.get("relationship"), dict) else {}
        for candidate in [row["数据源键"], relationship.get("leftTableKey"), relationship.get("rightTableKey")]:
            table_key = str(candidate or "").strip()
            if table_key and table_key not in keys and table_exists(connection, table_key):
                keys.append(table_key)
    return keys


def filter_columns_by_table(connection: sqlite3.Connection, table_keys: list[str]) -> dict[str, set[str]]:
    return {key: set(analysis_field_names(connection, key)) for key in table_keys}


def filter_field_sources(columns_by_table: dict[str, set[str]], field: str) -> list[str]:
    return [key for key, columns in columns_by_table.items() if field in columns]


def classify_dashboard_filters(
    connection: sqlite3.Connection,
    state: dict[str, Any],
    table_keys: list[str],
    *,
    restrict_to_table_keys: bool = False,
) -> dict[str, Any]:
    columns_by_table = filter_columns_by_table(connection, table_keys)
    columns = sorted({column for table_columns_set in columns_by_table.values() for column in table_columns_set})
    filters = [
        {
            "id": str(item.get("id", "")),
            "field": str(item.get("field", "")),
            "operator": str(item.get("operator", "")),
            "value": item.get("value", ""),
            "enabled": item.get("enabled", True) is not False,
            "sourceTableKey": str(item.get("sourceTableKey", "")),
            "origin": str(item.get("origin", "filter-center")),
            **({"rollingDays": item["rollingDays"]} if "rollingDays" in item else {}),
            "targetMode": str(item.get("targetMode", "compatible")),
            "targetWidgetIds": item.get("targetWidgetIds", []),
        }
        for item in state.get("filters", [])
        if isinstance(item, dict)
    ]
    applicable, stale, disabled = [], [], []
    for item in filters:
        if not item["sourceTableKey"] and not restrict_to_table_keys:
            candidates = filter_field_sources(columns_by_table, item["field"])
            if len(candidates) == 1:
                item["sourceTableKey"] = candidates[0]
        source = item["sourceTableKey"]
        if not item["enabled"]:
            # Disabled rules remain visible even when the active scope is one table.
            disabled.append(item)
        elif restrict_to_table_keys and source not in columns_by_table:
            continue
        elif item["field"] and source in columns_by_table and item["field"] in columns_by_table[source]:
            applicable.append(item)
        else:
            stale.append(item)
    return {
        "tableKeys": table_keys,
        "columns": columns,
        "filters": filters,
        "applicableFilters": applicable,
        "staleFilters": stale,
        "disabledFilters": disabled,
    }


def remove_filter_rules(state: dict[str, Any], selected: list[dict[str, Any]]) -> set[str]:
    """只删除有 ID 的规则，保留未被选中的原始值和扩展字段。"""
    remove_ids = {item["id"] for item in selected if item["id"]}
    state["filters"] = [
        item for item in state.get("filters", [])
        if isinstance(item, dict) and str(item.get("id", "")) not in remove_ids
    ]
    return remove_ids

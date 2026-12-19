"""仪表盘配置的初始化、读写和复制。由调用方控制事务、权限和审计。"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from bi_metadata import dump_json
from dashboard_schema import (
    ensure_dashboard_tables,
    insert_dashboard_config,
    insert_dashboard_widgets,
    read_dashboard_config_row,
    read_dashboard_snapshot_widget_rows,
    upsert_dashboard_config,
)
from sqlite_helpers import next_sort
from stored_json import decode_json_or_default
from workspace_schema import DASHBOARD_CONFIG_TABLE


def new_dashboard_state(
    connection: sqlite3.Connection, name: str, canvas_width_mode: str = "stretch",
) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "name": name,
        "sort": next_sort(connection, DASHBOARD_CONFIG_TABLE, "id"),
        "canvasWidthMode": canvas_width_mode,
        "filters": [],
    }


def _dashboard_name(dashboard_key: str) -> str:
    return "默认仪表盘" if dashboard_key == "default" else dashboard_key


def read_existing_dashboard_state(connection: sqlite3.Connection, dashboard_key: str) -> dict[str, Any] | None:
    ensure_dashboard_tables(connection)
    row = read_dashboard_config_row(connection, dashboard_key)
    if not row:
        return None
    state = decode_json_or_default(row["配置JSON"], {})
    if not isinstance(state, dict):
        state = {}
    state["schemaVersion"] = 1
    if not isinstance(state.get("filters"), list):
        state["filters"] = []
    return state


def load_dashboard_state(connection: sqlite3.Connection, dashboard_key: str = "default") -> dict[str, Any]:
    state = read_existing_dashboard_state(connection, dashboard_key)
    if state is None:
        return {"schemaVersion": 1, "name": _dashboard_name(dashboard_key), "sort": 10, "filters": []}
    return state


def save_dashboard_state(connection: sqlite3.Connection, state: dict[str, Any], dashboard_key: str = "default") -> None:
    ensure_dashboard_tables(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    state["schemaVersion"] = 1
    state.setdefault("name", _dashboard_name(dashboard_key))
    state.setdefault("sort", 10)
    if not isinstance(state.get("filters"), list):
        state["filters"] = []
    upsert_dashboard_config(connection, dashboard_key, dump_json(state), timestamp)


def clone_dashboard_filter_rules(filters: Any, seed: str) -> list[dict[str, Any]]:
    if not isinstance(filters, list):
        return []
    cloned: list[dict[str, Any]] = []
    for index, item in enumerate(filters):
        if not isinstance(item, dict):
            continue
        next_item = dict(item)
        next_item["id"] = f"filter-copy-{seed}-{index + 1}"
        cloned.append(next_item)
    return cloned


def clone_dashboard_widget_config(
    config: Any,
    seed: str,
    widget_index: int,
    next_module_key: str,
    keep_filters: bool = True,
    shift_layout: bool = False,
) -> dict[str, Any]:
    next_config = dict(config) if isinstance(config, dict) else {}
    layout = next_config.get("layout")
    if isinstance(layout, dict):
        next_layout = dict(layout)
        next_layout["i"] = next_module_key
        if shift_layout:
            try:
                x = int(next_layout.get("x", 0) or 0)
                y = int(next_layout.get("y", 0) or 0)
                w = int(next_layout.get("w", 4) or 4)
                if x + w + 1 <= 12:
                    next_layout["x"] = x + 1
                else:
                    next_layout["y"] = y + 1
            except (TypeError, ValueError):
                pass
        next_config["layout"] = next_layout
    next_config["filters"] = (
        clone_dashboard_filter_rules(next_config.get("filters"), f"{seed}-widget-{widget_index + 1}")
        if keep_filters
        else []
    )
    return next_config


def copy_dashboard(
    connection: sqlite3.Connection,
    *,
    source_dashboard_key: str,
    source_config: str,
    target_dashboard_key: str,
    target_name: str,
    seed: str,
    created_by: str,
    agent_managed: int,
) -> dict[str, Any]:
    """复制已校验的源配置及组件，按新组件键重映射筛选引用。"""
    source_state = decode_json_or_default(source_config, {})
    if not isinstance(source_state, dict):
        source_state = {}
    timestamp = datetime.now().isoformat(timespec="seconds")
    target_state = dict(source_state)
    target_state["schemaVersion"] = 1
    target_state["name"] = target_name
    target_state["sort"] = next_sort(connection, DASHBOARD_CONFIG_TABLE, "id")
    target_state["filters"] = clone_dashboard_filter_rules(source_state.get("filters"), seed)
    target_state.pop("defaultTableKey", None)

    module_rows = read_dashboard_snapshot_widget_rows(connection, source_dashboard_key)
    copied_modules = []
    copied_ids = {}
    for index, row in enumerate(module_rows):
        chart_type = str(row["图表类型"] or "widget").strip() or "widget"
        next_module_key = f"{chart_type}-copy-{seed}-{index + 1}"
        copied_ids[row["模块键"]] = next_module_key
        config = clone_dashboard_widget_config(decode_json_or_default(row["配置JSON"], {}), seed, index, next_module_key)
        copied_modules.append(
            (
                target_dashboard_key,
                next_module_key,
                row["标题"],
                row["图表类型"],
                row["数据源键"],
                dump_json(config),
                int(row["启用"]),
                row["排序"],
                timestamp,
                timestamp,
            )
        )

    for rule in target_state["filters"]:
        if rule.get("sourceWidgetId"):
            rule["sourceWidgetId"] = copied_ids.get(str(rule["sourceWidgetId"]), "")
        if isinstance(rule.get("targetWidgetIds"), list):
            rule["targetWidgetIds"] = [copied_ids[key] for key in rule["targetWidgetIds"]
                                       if isinstance(key, str) and key in copied_ids]
    insert_dashboard_config(
        connection,
        target_dashboard_key,
        dump_json(target_state),
        timestamp,
        created_by=created_by,
        agent_managed=agent_managed,
    )
    if copied_modules:
        insert_dashboard_widgets(connection, copied_modules)
    return {
        "copiedDashboard": target_dashboard_key,
        "sourceDashboard": source_dashboard_key,
        "name": target_name,
        "widgets": len(copied_modules),
        "filters": len(target_state.get("filters", [])),
    }

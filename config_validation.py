"""校验存储中的工作区配置，并为系统体检提供公共校验规则。"""
from __future__ import annotations

import json
import re
import sqlite3
from functools import cache
from typing import Any

from bi_metadata import ensure_ai_metadata_tables, load_navigation, validate_ai_metadata
from connector_sync import CONNECTOR_TABLE, ensure_connector_table, validate_connector_metadata
from dashboard_schema import ensure_dashboard_tables, read_dashboard_config_row
from portable_config import CONFIG_TABLES
from relationship_tools import (
    RelationshipConfigCheck,
    VALID_RELATION_AGGREGATIONS,
    decode_stored_relationship_fields,
    ensure_relationship_table,
    read_relationship_validation_rows,
    relationship_table_keys,
)
from sqlite_helpers import quote_identifier, table_columns, table_exists
from stored_json import decode_json_or_default, decode_stored_json
from table_query_tools import queryable_analysis_field_names, view_filters_from_config, view_sort_from_config
from workspace_schema import (
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    IMPORT_POLICY_TABLE,
    RELATION_TABLE,
    TABLE_FIELD_TABLE,
    TABLE_VIEW_TABLE,
)


VALID_TABLE_KEY = re.compile(r"^table_\d+$")


def missing_config_tables(connection: sqlite3.Connection) -> list[str]:
    return [f"缺少配置表：{name}" for name in CONFIG_TABLES if not table_exists(connection, name)]


def widget_config_for_validation(raw: Any, module_key: str, errors: list[str]) -> dict | None:
    try:
        config = decode_stored_json(raw)
    except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
        config = None
    if not isinstance(config, dict):
        errors.append(f"仪表盘组件配置 JSON 无效：{module_key}")
        return None
    return config


def validate_view_columns(view_key: str, config: dict, columns: frozenset[str], errors: list[str]) -> None:
    fields = config.get("columns")
    if isinstance(fields, list):
        for field in fields:
            if str(field) not in columns:
                errors.append(f"表格视图显示字段不存在：{view_key}.{field}")


def validate_relationship_widget_config(
    connection: sqlite3.Connection,
    module_key: str,
    config: dict[str, Any],
    table_keys: set[str],
    errors: list[str],
) -> None:
    relationship = config.get("relationship")
    if not isinstance(relationship, dict):
        errors.append(f"跨表仪表盘组件缺少关系配置：{module_key}")
        return
    check = RelationshipConfigCheck(
        module_key,
        str(relationship.get("leftTableKey", "")).strip(),
        str(relationship.get("rightTableKey", "")).strip(),
        relationship.get("joinType"),
        widget=True,
    )
    columns = check.check_sources(table_keys, lambda key: set(table_columns(connection, key)), errors)
    mappings = relationship.get("fieldMappings")
    check.check_mappings(connection, mappings, relationship, columns, errors, strip_fields=True)
    if not isinstance(mappings, list) or not mappings:
        errors.append(f"跨表组件字段映射无效：{module_key}")
    left_columns, right_columns = columns
    aggregation = relationship.get("aggregation")
    if not isinstance(aggregation, str) or aggregation not in VALID_RELATION_AGGREGATIONS:
        errors.append(f"跨表组件聚合方式无效：{module_key} -> {aggregation}")
    group_fields = relationship.get("groupFields", [])
    if not isinstance(group_fields, list):
        errors.append(f"跨表组件分组字段无效：{module_key}")
    else:
        for item in group_fields:
            if not isinstance(item, dict):
                errors.append(f"跨表组件分组字段项无效：{module_key}")
                continue
            side = str(item.get("side", "")).strip()
            field = str(item.get("field", "")).strip()
            columns = left_columns if side == "left" else right_columns if side == "right" else set()
            if side not in {"left", "right"}:
                errors.append(f"跨表组件分组字段来源无效：{module_key}.{field}")
            elif field not in columns:
                errors.append(f"跨表组件分组字段不存在：{module_key}.{field}")
    measure = relationship.get("measure")
    if aggregation not in ("count", "match-rate"):
        if not isinstance(measure, dict):
            errors.append(f"跨表组件指标字段无效：{module_key}")
        else:
            side = str(measure.get("side", "")).strip()
            field = str(measure.get("field", "")).strip()
            columns = left_columns if side == "left" else right_columns if side == "right" else set()
            if side not in {"left", "right"}:
                errors.append(f"跨表组件指标字段来源无效：{module_key}.{field}")
            elif field not in columns:
                errors.append(f"跨表组件指标字段不存在：{module_key}.{field}")


def ensure_config_schema(connection: sqlite3.Connection) -> None:
    ensure_dashboard_tables(connection)
    ensure_relationship_table(connection)
    ensure_connector_table(connection)
    ensure_ai_metadata_tables(connection)


class _Sources:
    """只在一次校验内复用物理字段和分析字段，下一次重新读取。"""

    def __init__(self, connection: sqlite3.Connection, table_keys: set[str]):
        self.table_keys = table_keys
        self.relationship_keys = relationship_table_keys(connection, table_keys)

        @cache
        def columns(table: str) -> frozenset[str]:
            return frozenset(table_columns(connection, table))

        @cache
        def query_columns(table: str) -> frozenset[str]:
            fields = list(columns(table)) if table in table_keys else []
            return frozenset(queryable_analysis_field_names(connection, table, fields))

        self.columns = columns
        self.query_columns = query_columns


def _check_fields_and_views(
    connection: sqlite3.Connection, sources: _Sources, errors: list[str], warnings: list[str],
) -> dict[str, str]:
    if table_exists(connection, TABLE_FIELD_TABLE):
        rows = connection.execute(
            f'SELECT "数据表键", "字段名" FROM {quote_identifier(TABLE_FIELD_TABLE)}'
        ).fetchall()
        for row in rows:
            table_key = row["数据表键"]
            if table_key not in sources.table_keys:
                warnings.append(f"字段配置引用了未导航的数据表：{table_key}")
            if row["字段名"] not in sources.columns(table_key):
                errors.append(f"字段配置引用不存在字段：{table_key}.{row['字段名']}")

    view_table_keys: dict[str, str] = {}
    if table_exists(connection, TABLE_VIEW_TABLE):
        rows = connection.execute(
            f'SELECT "视图键", "数据表键", "配置JSON" FROM {quote_identifier(TABLE_VIEW_TABLE)}'
        ).fetchall()
        for row in rows:
            view_table_keys[str(row["视图键"])] = str(row["数据表键"])
            if row["数据表键"] not in sources.table_keys:
                errors.append(f"表格视图引用不存在数据表：{row['视图键']} -> {row['数据表键']}")
            config = decode_json_or_default(row["配置JSON"], None)
            if not isinstance(config, dict):
                errors.append(f"表格视图配置 JSON 无效：{row['视图键']}")
                continue
            columns = sources.query_columns(row["数据表键"])
            validate_view_columns(row["视图键"], config, columns, errors)
            view = {"config": config, "tableKey": row["数据表键"], "viewKey": row["视图键"]}
            for label, rules in (("筛选", view_filters_from_config), ("排序", view_sort_from_config)):
                for item in rules(view, list(columns)):
                    if item["field"] not in columns:
                        errors.append(f"表格视图{label}字段不存在：{row['视图键']}.{item['field']}")

    return view_table_keys


def _check_policies_and_metadata(
    connection: sqlite3.Connection, sources: _Sources, errors: list[str], warnings: list[str],
) -> None:
    if table_exists(connection, IMPORT_POLICY_TABLE):
        rows = connection.execute(
            f'SELECT "数据表键", "唯一键JSON" FROM {quote_identifier(IMPORT_POLICY_TABLE)}'
        ).fetchall()
        for row in rows:
            fields = decode_json_or_default(row["唯一键JSON"], None)
            if not isinstance(fields, list):
                errors.append(f"导入策略唯一键 JSON 无效：{row['数据表键']}")
                continue
            columns = sources.columns(row["数据表键"])
            for field in fields:
                if field not in columns:
                    errors.append(f"导入策略唯一键字段不存在：{row['数据表键']}.{field}")

    if table_exists(connection, RELATION_TABLE):
        rows = read_relationship_validation_rows(connection)
        for row in rows:
            check = RelationshipConfigCheck(row["关系键"], row["左数据表键"], row["右数据表键"], row["连接类型"])
            columns = check.check_sources(sources.relationship_keys, sources.columns, errors)
            mappings, scope = decode_stored_relationship_fields(row, check.key, errors)
            check.check_mappings(connection, mappings, scope, columns, errors, strip_fields=True)

    if table_exists(connection, CONNECTOR_TABLE):
        rows = connection.execute(
            f"""
            SELECT "连接器键", "连接器名称", "连接器类型", "状态", "配置JSON", "调度JSON"
            FROM {quote_identifier(CONNECTOR_TABLE)}
            """
        ).fetchall()
        for row in rows:
            connector_key = row["连接器键"]
            errors.extend(validate_connector_metadata(
                connector_key,
                name=row["连接器名称"],
                connector_type=row["连接器类型"],
                status=row["状态"],
            ))
            if not isinstance(decode_json_or_default(row["配置JSON"], None), dict):
                errors.append(f"连接器配置 JSON 无效：{connector_key}")
            if not isinstance(decode_json_or_default(row["调度JSON"], None), dict):
                errors.append(f"连接器调度 JSON 无效：{connector_key}")

    ai_errors, ai_warnings = validate_ai_metadata(connection)
    errors.extend(ai_errors)
    warnings.extend(ai_warnings)


def _check_widgets(
    connection: sqlite3.Connection, sources: _Sources, view_table_keys: dict[str, str],
    errors: list[str], warnings: list[str],
) -> None:
    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        rows = connection.execute(
            f'SELECT "模块键", "标题", "数据源键", "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}'
        ).fetchall()
        for row in rows:
            if row["数据源键"] and row["数据源键"] not in sources.table_keys:
                errors.append(f"仪表盘组件引用不存在数据源：{row['标题']} -> {row['数据源键']}")
            config = widget_config_for_validation(row["配置JSON"], row["模块键"], errors)
            if config is None:
                continue
            if config.get("dataMode") == "relationship":
                validate_relationship_widget_config(
                    connection,
                    row["模块键"],
                    config,
                    sources.relationship_keys,
                    warnings,
                )
            else:
                view_key = str(config.get("viewKey", "") or "").strip()
                if config.get("dataMode") == "view" and not view_key:
                    errors.append(f"视图模式仪表盘组件缺少 viewKey：{row['模块键']}")
                source_columns = sources.columns(row["数据源键"]) if row["数据源键"] in sources.table_keys else set()
                analysis_columns = sources.query_columns(row["数据源键"]) if row["数据源键"] in sources.table_keys else set()
                if view_key:
                    view_table_key = view_table_keys.get(view_key)
                    if not view_table_key:
                        errors.append(f"仪表盘组件引用不存在视图：{row['模块键']} -> {view_key}")
                    elif row["数据源键"] and row["数据源键"] != view_table_key:
                        errors.append(f"仪表盘组件视图和数据源不匹配：{row['模块键']} -> {view_key}/{row['数据源键']}")
                dimension = str(config.get("dimension", "") or "").strip()
                measure = str(config.get("measure", "") or "").strip()
                aggregation = str(config.get("aggregation", "") or "count").strip()
                if dimension and dimension not in source_columns:
                    errors.append(f"仪表盘组件维度字段不存在：{row['模块键']}.{dimension}")
                if aggregation != "count" and measure and measure not in analysis_columns:
                    errors.append(f"仪表盘组件指标字段不存在：{row['模块键']}.{measure}")


def validate_config(
    connection: sqlite3.Connection,
    *,
    initialize_schema: bool = True,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if initialize_schema:
        ensure_config_schema(connection)
    errors.extend(missing_config_tables(connection))

    table_keys = set()
    navigation = load_navigation(connection)
    for module in navigation:
        if module["type"] != "table":
            continue
        table_key = str(module["tableKey"] or "")
        if not table_key:
            errors.append(f"导航模块缺少数据表键：{module['name']}")
            continue
        if not VALID_TABLE_KEY.match(table_key):
            warnings.append(f"数据表键不是 table_数字 格式：{table_key}")
        if not table_exists(connection, table_key):
            errors.append(f"导航指向的物理表不存在：{module['name']} -> {table_key}")
            continue
        table_keys.add(table_key)

    sources = _Sources(connection, table_keys)
    view_table_keys = _check_fields_and_views(connection, sources, errors, warnings)
    _check_policies_and_metadata(connection, sources, errors, warnings)
    _check_widgets(connection, sources, view_table_keys, errors, warnings)

    if table_exists(connection, DASHBOARD_CONFIG_TABLE):
        row = read_dashboard_config_row(connection, 'default')
        if row:
            config = decode_json_or_default(row["配置JSON"], None)
            if not isinstance(config, dict):
                errors.append("默认仪表盘配置 JSON 无效")

    return errors, warnings

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from datetime import datetime
from functools import cache
from typing import Any

from calculated_fields import analysis_field_names, read_calculated_field
from dashboard_schema import ensure_dashboard_tables, read_dashboard_config_catalog_rows
from deterministic_json import compact_sorted_json
from formula_engine import ast_dependencies, parse_and_validate_formula
from relationship_tools import relationship_field_calculation_capabilities, relationship_signature, scoped_relationship_signature
from stored_json import decode_json_object_or_empty, decode_json_or_default, iter_matching_json_strings
from sqlite_helpers import quote_identifier, table_columns, table_exists
from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE, METRIC_TABLE, RELATION_TABLE


def _load_widget_configs(connection: sqlite3.Connection, table_key: str = "") -> list[dict[str, Any]]:
    if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
        return []
    rows = connection.execute(
        f"""
        SELECT "标题", "数据源键", "配置JSON", "启用"
        FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
        WHERE COALESCE("启用", 1) = 1
        """
    ).fetchall()
    widgets = []
    for row in rows:
        config = decode_json_object_or_empty(row["配置JSON"])
        source_key = str(row["数据源键"] or config.get("tableKey") or "")
        if table_key and source_key != table_key:
            continue
        widgets.append({
            "title": str(row["标题"] or ""),
            "sourceKey": source_key,
            "config": config,
        })
    return widgets


def calculated_field_usage_by_name(
    connection: sqlite3.Connection,
    table_key: str,
    field_names: Iterable[str],
) -> dict[str, list[str]]:
    usage: dict[str, list[str]] = {name: [] for name in field_names}
    if not usage:
        return usage
    if table_exists(connection, METRIC_TABLE):
        rows = connection.execute(
            f"""
            SELECT "指标名称", "指标字段", "依赖JSON", "启用"
            FROM {quote_identifier(METRIC_TABLE)}
            WHERE "数据表键" = ? AND COALESCE("启用", 1) = 1
            """,
            (table_key,),
        ).fetchall()
        for row in rows:
            dependencies = decode_json_object_or_empty(row["依赖JSON"])
            dependency_fields = dependencies.get("fields")
            if not isinstance(dependency_fields, list):
                dependency_fields = []
            metric_field = str(row["指标字段"] or "")
            for field_name, refs in usage.items():
                if field_name == metric_field or field_name in dependency_fields:
                    refs.append(f"指标：{row['指标名称']}")

    @cache
    def available_fields() -> set[str]:
        return set(analysis_field_names(connection, table_key))

    @cache
    def formula_fields(formula_text: str) -> set[str]:
        ast = parse_and_validate_formula(formula_text, mode="aggregate", available_fields=available_fields())
        return set(ast_dependencies(ast))

    for widget in _load_widget_configs(connection, table_key):
        config = widget["config"]
        formula_text = str(config.get("metricFormulaText") or "")
        try:
            formula_dependencies = formula_fields(formula_text) if formula_text else set()
        except Exception:
            formula_dependencies = None
        config_fields = set()
        for matching_name in iter_matching_json_strings(config, usage):
            config_fields.add(matching_name)
            if len(config_fields) == len(usage):
                break
        for field_name, refs in usage.items():
            formula_uses_field = (
                field_name in formula_dependencies if formula_dependencies is not None else f"[{field_name}]" in formula_text
            )
            if field_name in config_fields or formula_uses_field:
                refs.append(f"组件：{widget['title']}")
    return usage


def calculated_field_usage(connection: sqlite3.Connection, table_key: str, field_name: str) -> list[str]:
    return calculated_field_usage_by_name(connection, table_key, (field_name,))[field_name]


def calculated_field_disable_references(
    connection: sqlite3.Connection, table_key: str, field_key: str,
) -> list[str]:
    field = read_calculated_field(connection, table_key, field_key)
    return calculated_field_usage(connection, table_key, str(field.get("name") or "")) if field else []


def metric_usage(connection: sqlite3.Connection, table_key: str, metric_key: str) -> list[str]:
    refs: list[str] = []
    for widget in _load_widget_configs(connection, table_key):
        if str(widget["config"].get("metricKey") or "") == metric_key:
            refs.append(f"组件：{widget['title']}")
    return refs


def normalize_widget_filters(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    filters = []
    for item in value:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field", "") or "").strip()
        if not field:
            continue
        filters.append(
            {
                "field": field,
                "operator": str(item.get("operator", "equals") or "equals").strip(),
                "value": str(item.get("value", "") or "").strip(),
            }
        )
    return sorted(filters, key=lambda item: (item["field"], item["operator"], item["value"]))


def widget_semantic_fingerprint(widget_type: str, source_key: str, config: dict[str, Any]) -> str:
    metric_formula = re.sub(r"\s+", "", str(config.get("metricFormulaText", "") or ""))
    aggregation = str(config.get("aggregation", "count") or "count")
    relationship = config.get("relationship") if isinstance(config.get("relationship"), dict) else {}
    semantic_config = {
        "type": str(widget_type or ""),
        "source": str(source_key or ""),
        "dataMode": str(config.get("dataMode", "table") or "table"),
        "viewKey": str(config.get("viewKey", "") or ""),
        "dimension": str(config.get("dimension", "") or ""),
        "timeGrain": str(config.get("timeGrain", "") or ""),
        "measure": "" if metric_formula or aggregation == "count" else str(config.get("measure", "") or ""),
        "metricKey": str(config.get("metricKey", "") or ""),
        "metricFormulaText": metric_formula,
        "aggregation": aggregation,
        "filters": normalize_widget_filters(config.get("filters")),
        "relationship": relationship,
        "textContent": str(config.get("textContent", "") or "").strip() if widget_type == "text" else "",
    }
    return compact_sorted_json(semantic_config)


def existing_dashboard_widgets(connection: sqlite3.Connection, dashboard_key: str) -> list[dict[str, Any]]:
    if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
        return []
    rows = connection.execute(
        f"""
        SELECT "模块键", "标题", "图表类型", "数据源键", "配置JSON"
        FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
        WHERE "仪表盘键" = ? AND "启用" = 1
        ORDER BY "排序", "id"
        """,
        (dashboard_key,),
    ).fetchall()
    widgets = []
    for row in rows:
        config = decode_json_or_default(row["配置JSON"], {})
        if not isinstance(config, dict):
            config = {}
        widget_type = str(row["图表类型"] or "")
        source_key = str(row["数据源键"] or "")
        widgets.append(
            {
                "widgetId": str(row["模块键"] or ""),
                "title": str(row["标题"] or ""),
                "type": widget_type,
                "tableKey": source_key,
                "fingerprint": widget_semantic_fingerprint(widget_type, source_key, config),
            }
        )
    return widgets


def find_semantic_duplicate_widgets(
    connection: sqlite3.Connection,
    dashboard_key: str,
    widget_type: str,
    source_key: str,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    fingerprint = widget_semantic_fingerprint(widget_type, source_key, config)
    return [
        widget
        for widget in existing_dashboard_widgets(connection, dashboard_key)
        if widget["fingerprint"] == fingerprint
    ]


def _read_enabled_relationship_widget_configs(
    connection: sqlite3.Connection, dashboard_key: str = "",
) -> Iterator[tuple[sqlite3.Row, dict[str, Any]]]:
    where = 'COALESCE("启用", 1) = 1'
    params = ()
    if dashboard_key:
        where += ' AND "仪表盘键" = ?'
        params = (dashboard_key,)
    rows = connection.execute(
        f'''
        SELECT "仪表盘键", "模块键", "标题", "图表类型", "配置JSON"
        FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
        WHERE {where}
        ORDER BY "仪表盘键", "排序", "id"
        ''',
        params,
    ).fetchall()

    # Read the complete catalog here and decode rows in order as consumers iterate.
    def iter_configs() -> Iterator[tuple[sqlite3.Row, dict[str, Any]]]:
        for row in rows:
            config = decode_json_or_default(row["配置JSON"], {})
            if isinstance(config, dict) and config.get("dataMode") == "relationship":
                yield row, config

    return iter_configs()


def _relationship_widget_reference(row: sqlite3.Row, dashboard_names: dict[str, str]) -> dict[str, str]:
    dashboard_key = str(row["仪表盘键"] or "default")
    return {
        "dashboardKey": dashboard_key,
        "dashboardName": dashboard_names.get(dashboard_key, dashboard_key),
        "moduleKey": str(row["模块键"] or ""),
        "title": str(row["标题"] or ""),
        "chartType": str(row["图表类型"] or ""),
    }


def find_relationship_widget_usage(
    connection: sqlite3.Connection,
    relationship: dict[str, Any],
    *,
    include_scope: bool,
) -> list[dict[str, str]]:
    """Find enabled widgets by saved relation key or matching definition."""
    usage = find_relationship_widget_usage_by_key(connection, [relationship], include_scope=include_scope)
    return usage[relationship.get("relationKey")]


def find_relationship_widget_usage_by_key(
    connection: sqlite3.Connection,
    relationships: list[dict[str, Any]],
    *,
    include_scope: bool,
) -> dict[Any, list[dict[str, str]]]:
    """Read the enabled widget catalog once and preserve its order for each saved relation."""
    relations_by_key = {relationship.get("relationKey"): relationship for relationship in relationships}
    usage_by_key: dict[Any, list[dict[str, str]]] = {key: [] for key in relations_by_key}
    if not usage_by_key:
        return usage_by_key
    ensure_dashboard_tables(connection)
    signature = scoped_relationship_signature if include_scope else relationship_signature
    keys_by_saved_id = defaultdict(set)
    keys_by_signature = defaultdict(set)
    for key, relationship in relations_by_key.items():
        saved_id = str(relationship.get("relationKey") or "").strip()
        if saved_id:
            keys_by_saved_id[saved_id].add(key)
        keys_by_signature[signature(relationship)].add(key)

    dashboard_names: dict[str, str] = {}
    if table_exists(connection, DASHBOARD_CONFIG_TABLE):
        for row in read_dashboard_config_catalog_rows(connection, order_by_id=False):
            state = decode_json_or_default(row["配置JSON"], {})
            dashboard_key = row["配置键"]
            default_name = "默认仪表盘" if dashboard_key == "default" else dashboard_key
            name = state.get("name") if isinstance(state, dict) else ""
            dashboard_names[dashboard_key] = str(name or default_name)
    if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
        return usage_by_key
    configs = _read_enabled_relationship_widget_configs(connection)
    saved_keys = {row[0] for row in connection.execute(
        f'SELECT "关系键" FROM {quote_identifier(RELATION_TABLE)}'
    ).fetchall()} if table_exists(connection, RELATION_TABLE) else set()
    no_keys = frozenset()
    for row, config in configs:
        widget_relationship = config.get("relationship")
        if not isinstance(widget_relationship, dict):
            continue
        widget_relation_key = str(widget_relationship.get("relationKey", "") or "").strip()
        matched_keys = keys_by_saved_id.get(widget_relation_key, no_keys)
        if widget_relation_key not in saved_keys and len(matched_keys) != len(usage_by_key):
            matched_keys = matched_keys | keys_by_signature.get(signature(widget_relationship), no_keys)
        if not matched_keys:
            continue
        for key in matched_keys:
            usage_by_key[key].append(_relationship_widget_reference(row, dashboard_names))
    return usage_by_key


def build_relationship_widget_link_plan(
    connection: sqlite3.Connection,
    relationships: list[dict[str, Any]],
    *,
    dashboard_key: str = "",
    relation_key: str = "",
) -> tuple[dict[str, Any], list[tuple[str, str, str]]]:
    """Plan a key/name binding for historical widgets using their mapping signature."""
    dashboard_names: dict[str, str] = {}
    if table_exists(connection, DASHBOARD_CONFIG_TABLE):
        for row in read_dashboard_config_catalog_rows(connection, order_by_id=False):
            state = decode_json_or_default(row["配置JSON"], {})
            name = state.get("name") if isinstance(state, dict) else ""
            key = str(row["配置键"] or "default")
            dashboard_names[key] = str(name or ("默认仪表盘" if key == "default" else key))
    relationships_by_signature: dict[tuple[str, str, str, tuple[tuple[str, str], ...]], list[dict[str, Any]]] = {}
    for relationship in relationships:
        relationships_by_signature.setdefault(relationship_signature(relationship), []).append(relationship)

    configs = _read_enabled_relationship_widget_configs(connection, dashboard_key)

    scanned = 0
    already_linked: list[dict[str, str]] = []
    planned: list[dict[str, Any]] = []
    skipped_no_match: list[dict[str, str]] = []
    skipped_ambiguous: list[dict[str, Any]] = []
    skipped_invalid: list[dict[str, str]] = []
    updates: list[tuple[str, str, str]] = []
    timestamp = datetime.now().isoformat(timespec="seconds")
    for row, config in configs:
        scanned += 1
        widget_relationship = config.get("relationship")
        base = _relationship_widget_reference(row, dashboard_names)
        if not isinstance(widget_relationship, dict):
            skipped_invalid.append({**base, "reason": "组件缺少 relationship 配置"})
            continue
        current_relation_key = str(widget_relationship.get("relationKey", "") or "").strip()
        candidates = relationships_by_signature.get(relationship_signature(widget_relationship), [])
        if relation_key:
            candidates = [item for item in candidates if item["relationKey"] == relation_key]
        if len(candidates) == 0:
            skipped_no_match.append(base)
            continue
        if len(candidates) > 1:
            skipped_ambiguous.append({
                **base,
                "candidateRelationships": [item["relationKey"] for item in candidates],
            })
            continue
        matched = candidates[0]
        next_relation_key = str(matched["relationKey"] or "")
        next_relation_name = str(matched.get("name") or "")
        if current_relation_key == next_relation_key and str(widget_relationship.get("relationName", "") or "") == next_relation_name:
            already_linked.append({**base, "relationKey": next_relation_key, "relationName": next_relation_name})
            continue
        next_relationship = {
            **widget_relationship,
            "relationKey": next_relation_key,
            "relationName": next_relation_name,
        }
        next_config = {**config, "relationship": next_relationship}
        planned.append({
            **base,
            "currentRelationKey": current_relation_key,
            "nextRelationKey": next_relation_key,
            "nextRelationName": next_relation_name,
            "leftTableKey": str(matched.get("leftTableKey") or ""),
            "rightTableKey": str(matched.get("rightTableKey") or ""),
            "fieldMappings": matched.get("fieldMappings") if isinstance(matched.get("fieldMappings"), list) else [],
            "joinType": str(matched.get("joinType") or "left"),
        })
        updates.append((
            json.dumps(next_config, ensure_ascii=False, separators=(",", ":")),
            timestamp,
            base["moduleKey"],
        ))
    plan = {
        "scannedRelationshipWidgets": scanned,
        "matchedWidgets": len(planned),
        "updatedWidgets": 0,
        "alreadyLinkedWidgets": already_linked,
        "matches": planned,
        "skipped": {
            "noMatch": skipped_no_match,
            "ambiguous": skipped_ambiguous,
            "invalid": skipped_invalid,
        },
    }
    return plan, updates


def apply_relationship_widget_link_plan(
    connection: sqlite3.Connection, updates: list[tuple[str, str, str]],
) -> int:
    connection.executemany(
        f'UPDATE {quote_identifier(DASHBOARD_WIDGET_TABLE)} '
        'SET "配置JSON" = ?, "更新时间" = ? WHERE "模块键" = ?',
        updates,
    )
    return len(updates)


def _read_widget_migration_config(
    connection: sqlite3.Connection,
    module_key: str,
) -> dict[str, Any] | None:
    row = connection.execute(
        f'SELECT "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
        (module_key,),
    ).fetchone()
    if not row:
        return None
    try:
        config = json.loads(row["配置JSON"] or "{}")
    except json.JSONDecodeError:
        return {}
    return config if isinstance(config, dict) else {}


def build_relationship_widget_migration_plan(
    connection: sqlite3.Connection,
    current_relationship: dict[str, Any],
    next_relationship: dict[str, Any],
) -> list[dict[str, Any]]:
    usage = find_relationship_widget_usage(connection, current_relationship, include_scope=True)
    left_columns = set(table_columns(connection, next_relationship["leftTableKey"]))
    right_columns = set(table_columns(connection, next_relationship["rightTableKey"]))
    pre_aggregation = next_relationship.get("preAggregation")
    if not isinstance(pre_aggregation, dict) or not pre_aggregation.get("enabled"):
        pre_aggregation = None
    right_group_fields = set(pre_aggregation.get("groupFields", []) if pre_aggregation else [])
    measures = pre_aggregation["measures"] if pre_aggregation else []
    outputs = {m["outputField"] for m in measures}
    # Grouping uses projection names. Older metrics can still refer to a
    # source column if it selects exactly one output.
    sources = Counter(m["field"] for m in measures)
    unique_sources = {field for field, count in sources.items() if count == 1} - right_group_fields
    # Match query resolution: an explicit output wins over a legacy source name.
    projections = {m["field"]: m for m in measures if m["field"] in unique_sources}
    projections.update({m["outputField"]: m for m in measures})
    right_measure_fields = set(projections)
    numeric_checks = []
    right_available_fields = right_group_fields | outputs
    filter_fields = right_group_fields | (unique_sources - outputs) | {
        m["field"] for m in measures if m["field"] == m["outputField"]
    }
    plan: list[dict[str, Any]] = []
    for item in usage:
        issues: list[str] = []
        config = _read_widget_migration_config(connection, item["moduleKey"]) or {}
        widget_relationship = config.get("relationship")
        if not isinstance(widget_relationship, dict):
            issues.append("组件关系配置不存在")
        else:
            if widget_relationship.get("aggregation") == "match-rate" and next_relationship["joinType"] != "left":
                issues.append("匹配率只能使用左连接")

            def validate_field(raw_field: Any, label: str, right_allowed: set[str] = right_available_fields) -> None:
                if not isinstance(raw_field, dict):
                    issues.append(f"{label}配置格式错误")
                    return
                side = str(raw_field.get("side", "") or "").strip()
                field = str(raw_field.get("field", "") or "").strip()
                columns = left_columns if side == "left" else right_columns if side == "right" else set()
                if side == "right" and pre_aggregation:
                    if field not in right_allowed:
                        issues.append(f"{label}“{field}”未包含在新的右表预聚合输出中")
                elif not field or field not in columns:
                    issues.append(f"{label}“{field or '未指定'}”不在新的{'左表' if side == 'left' else '右表'}中")

            raw_groups = widget_relationship.get("groupFields", [])
            for group in raw_groups if isinstance(raw_groups, list) else []:
                validate_field(group, "维度字段")
            measure = widget_relationship.get("measure")
            if measure:
                validate_field(measure, "指标字段", right_measure_fields)
                if (isinstance(measure, dict) and measure.get("side") == "right"
                        and widget_relationship.get("aggregation") in ("sum", "avg", "min", "max")):
                    field = str(measure.get("field") or "").strip()
                    projection = projections.get(field)
                    if projection and projection["aggregation"] == "none":
                        numeric_checks.append((len(plan), field, projection["field"]))
            raw_filters = config.get("filters", [])
            for widget_filter in raw_filters if isinstance(raw_filters, list) else []:
                if not isinstance(widget_filter, dict):
                    continue
                field = str(widget_filter.get("field", "") or "").strip()
                if not field:
                    continue
                side, source = widget_filter.get("side"), widget_filter.get("sourceTableKey")
                exists_on_left = side != "right" and (not source or source == next_relationship["leftTableKey"]) and field in left_columns
                exists_on_right = side != "left" and (not source or source == next_relationship["rightTableKey"]) and field in right_columns
                if not exists_on_left and not exists_on_right:
                    issues.append(f"组件筛选字段“{field}”不在新的左右表中")
                elif not exists_on_left and pre_aggregation and field not in filter_fields:
                    issues.append(f"组件筛选字段“{field}”未包含在新的右表预聚合输出中")
        plan.append({**item, "compatible": not issues, "issues": issues})
    if numeric_checks:
        capabilities = relationship_field_calculation_capabilities(
            connection, next_relationship["rightTableKey"], [source for _, _, source in numeric_checks],
        )
        for index, field, source in numeric_checks:
            if not capabilities[source]["numeric"]:
                plan[index]["compatible"] = False
                plan[index]["issues"].append(f"指标字段“{field}”改为直接取“{source}”后不支持数值计算")
    return plan


def migrate_relationship_widgets(
    connection: sqlite3.Connection,
    migration_plan: list[dict[str, Any]],
    next_relationship: dict[str, Any],
    timestamp: str,
) -> list[dict[str, Any]]:
    incompatible = [item for item in migration_plan if not item.get("compatible")]
    if incompatible:
        raise ValueError("存在不兼容的看板组件，不能迁移关系")
    migrated: list[dict[str, Any]] = []
    for item in migration_plan:
        config = _read_widget_migration_config(connection, item["moduleKey"])
        if config is None:
            raise ValueError(f"待迁移组件不存在：{item['moduleKey']}")
        widget_relationship = config.get("relationship")
        if not isinstance(widget_relationship, dict):
            raise ValueError(f"待迁移组件缺少关系配置：{item['moduleKey']}")
        config["relationship"] = {
            **widget_relationship,
            "relationKey": next_relationship["relationKey"],
            "leftTableKey": next_relationship["leftTableKey"],
            "rightTableKey": next_relationship["rightTableKey"],
            "fieldMappings": next_relationship["fieldMappings"],
            "relationFilters": next_relationship.get("relationFilters", []),
            "preAggregation": next_relationship.get("preAggregation"),
            "joinType": next_relationship["joinType"],
        }
        if "tableKey" in config:
            config["tableKey"] = next_relationship["leftTableKey"]
        connection.execute(
            f'''
            UPDATE {quote_identifier(DASHBOARD_WIDGET_TABLE)}
            SET "数据源键" = ?, "配置JSON" = ?, "更新时间" = ?
            WHERE "模块键" = ?
            ''',
            (
                next_relationship["leftTableKey"],
                json.dumps(config, ensure_ascii=False, separators=(",", ":")),
                timestamp,
                item["moduleKey"],
            ),
        )
        migrated.append({key: value for key, value in item.items() if key != "issues"})
    return migrated

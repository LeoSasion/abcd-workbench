from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any, Mapping

from web_agent.runs import ensure_web_agent_run_tables, summarize_runs
from bi_metadata import (
    ensure_ai_metadata_tables,
    ensure_theme_palette_table,
    ensure_user_preferences_table,
    validate_ai_metadata,
)
from calculated_fields import ensure_calculated_field_table
from connector_sync import (
    FILE_CONNECTOR_TYPE,
    PAUSED_CONNECTOR_TYPES,
    ensure_connector_table,
    validate_connector_metadata,
)
from export_dashboard_data import load_app_config
from import_dashboard_data import list_legacy_import_status_receipts
from import_job_runtime import list_import_job_summaries
from portable_config import CONFIG_TABLES
from product_hardening import (
    ensure_product_hardening_tables,
    list_audit_events,
)
from query_observability import query_diagnostic_summary
from relationship_tools import (
    VALID_RELATION_JOIN_TYPES,
    decode_stored_relationship_fields,
    ensure_relationship_table,
    read_relationship_validation_rows,
    relationship_contract_error,
    relationship_table_keys,
)
from stored_json import decode_stored_json
from sqlite_helpers import quote_identifier, table_columns, table_data_columns, table_count, table_exists
from table_query_tools import queryable_analysis_field_names
from workspace_database import WorkspaceDatabaseConnection
from workspace_schema import DASHBOARD_WIDGET_TABLE, RELATION_TABLE
from workspace_registry import count_pending_workspace_repairs


_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY_PATHS: set[str] = set()


def _count_by_key(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = str(item.get(key) or "未填写")
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])))


def _prepare_schema(connection: sqlite3.Connection, db_path: Path) -> None:
    database_key = str(db_path.resolve())
    with _SCHEMA_LOCK:
        if database_key in _SCHEMA_READY_PATHS:
            return
        # DuckDB WebAgent migrations require a clean transaction so they can
        # own their commit/rollback boundary. Run them before the other schema
        # initializers, which may open a transaction on first use.
        ensure_web_agent_run_tables(connection)
        ensure_product_hardening_tables(connection)
        ensure_connector_table(connection)
        ensure_relationship_table(connection)
        ensure_ai_metadata_tables(connection)
        ensure_calculated_field_table(connection)
        ensure_user_preferences_table(connection)
        ensure_theme_palette_table(connection)
        connection.commit()
        _SCHEMA_READY_PATHS.add(database_key)


def validate_system_config(
    connection: sqlite3.Connection,
    config: Mapping[str, Any],
    *,
    table_facts: Mapping[str, tuple[list[str], int]] | None = None,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    @cache
    def columns_for(table: str) -> frozenset[str]:
        facts = table_facts.get(table) if table_facts is not None else None
        return frozenset(facts[0] if facts is not None else table_columns(connection, table))

    query_columns_for = cache(lambda table: frozenset(queryable_analysis_field_names(connection, table, list(columns_for(table)))))
    for table_name in CONFIG_TABLES:
        if not table_exists(connection, table_name):
            errors.append(f"缺少配置表：{table_name}")

    navigation = config.get("navigation") if isinstance(config.get("navigation"), list) else []
    table_keys: set[str] = set()
    for module in navigation:
        if not isinstance(module, dict) or module.get("type") != "table":
            continue
        table_key = str(module.get("tableKey") or "")
        if not table_key:
            errors.append(f"导航模块缺少数据表键：{module.get('name') or module.get('moduleKey') or '未命名'}")
        elif not table_exists(connection, table_key):
            errors.append(f"导航指向的物理表不存在：{module.get('name') or table_key} -> {table_key}")
        else:
            table_keys.add(table_key)

    for field in config.get("tableFields") if isinstance(config.get("tableFields"), list) else []:
        if not isinstance(field, dict):
            continue
        table_key = str(field.get("tableKey") or "")
        field_name = str(field.get("name") or "")
        if table_key not in table_keys:
            warnings.append(f"字段配置引用了未导航的数据表：{table_key}")
        elif field_name not in columns_for(table_key):
            errors.append(f"字段配置引用不存在字段：{table_key}.{field_name}")

    for view in config.get("tableViews") if isinstance(config.get("tableViews"), list) else []:
        if not isinstance(view, dict):
            continue
        table_key = str(view.get("tableKey") or "")
        if table_key not in table_keys:
            errors.append(f"表格视图引用不存在数据表：{view.get('viewKey') or ''} -> {table_key}")
            continue
        columns = query_columns_for(table_key)
        view_config = view.get("config") if isinstance(view.get("config"), dict) else {}
        for field in view_config.get("columns") if isinstance(view_config.get("columns"), list) else []:
            if str(field) not in columns:
                errors.append(f"表格视图显示字段不存在：{view.get('viewKey') or ''}.{field}")

    relationships: list[dict[str, Any]] = []
    if table_exists(connection, RELATION_TABLE):
        rows = read_relationship_validation_rows(connection)
        for row in rows:
            relation_key = str(row["关系键"] or "")
            mappings, scope = decode_stored_relationship_fields(row, relation_key, errors)
            relationships.append({
                "relationKey": relation_key,
                "leftTableKey": str(row["左数据表键"] or ""),
                "rightTableKey": str(row["右数据表键"] or ""),
                "fieldMappings": mappings,
                "relationFilters": scope.get("relationFilters", []),
                "preAggregation": scope.get("preAggregation"),
                "validation": scope.get("validation"),
                "talentSync": scope.get("talentSync"),
                "joinType": str(row["连接类型"] or ""),
            })
    else:
        relationships = [
            item for item in config.get("relationships", [])
            if isinstance(item, dict)
        ] if isinstance(config.get("relationships"), list) else []
    allowed_relationship_table_keys = relationship_table_keys(connection, table_keys)
    pre_aggregation_errors: dict[tuple[str, tuple[str, ...]], str] | None = (
        {} if connection.in_transaction else None
    )
    for relationship in relationships:
        relation_key = str(relationship.get("relationKey") or "")
        left_key = str(relationship.get("leftTableKey") or "")
        right_key = str(relationship.get("rightTableKey") or "")
        if left_key not in allowed_relationship_table_keys:
            errors.append(f"数据源关系左表不存在或未导航：{relation_key} -> {left_key}")
        if right_key not in allowed_relationship_table_keys:
            errors.append(f"数据源关系右表不存在或未导航：{relation_key} -> {right_key}")
        if relationship.get("joinType") not in VALID_RELATION_JOIN_TYPES:
            errors.append(f"数据源关系连接类型无效：{relation_key} -> {relationship.get('joinType')}")
        mappings = relationship.get("fieldMappings")
        if not isinstance(mappings, list) or not mappings:
            errors.append(f"数据源关系字段映射 JSON 无效：{relation_key}")
        contract_error = relationship_contract_error(
            connection,
            left_key,
            right_key,
            mappings,
            join_type=str(relationship.get("joinType") or ""),
            talent_sync=relationship.get("talentSync"),
            relation_filters=relationship.get("relationFilters", []),
            pre_aggregation=relationship.get("preAggregation"),
            validation=relationship.get("validation"),
            allowed_table_keys=allowed_relationship_table_keys,
            columns_for=columns_for,
            pre_aggregation_errors=pre_aggregation_errors,
        )
        if contract_error:
            errors.append(f"数据源关系合同无效：{relation_key} -> {contract_error}")
        left_columns = columns_for(left_key) if left_key in allowed_relationship_table_keys else set()
        right_columns = columns_for(right_key) if right_key in allowed_relationship_table_keys else set()
        for mapping in mappings if isinstance(mappings, list) else []:
            if not isinstance(mapping, dict):
                errors.append(f"数据源关系字段映射项无效：{relation_key}")
                continue
            left_field = str(mapping.get("leftField") or "")
            right_field = str(mapping.get("rightField") or "")
            if left_columns and left_field not in left_columns:
                errors.append(f"数据源关系左字段不存在：{relation_key}.{left_field}")
            if right_columns and right_field not in right_columns:
                errors.append(f"数据源关系右字段不存在：{relation_key}.{right_field}")

    connectors = config.get("connectors") if isinstance(config.get("connectors"), list) else []
    for connector in connectors:
        if not isinstance(connector, dict):
            continue
        errors.extend(validate_connector_metadata(
            str(connector.get("connectorKey") or ""),
            name=connector.get("name"),
            connector_type=connector.get("type"),
            status=connector.get("status"),
        ))

    modules: list[dict[str, Any]] = []
    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        rows = connection.execute(
            f'''
            SELECT "模块键", "标题", "数据源键", "配置JSON", "启用"
            FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
            '''
        ).fetchall()
        for row in rows:
            module_key = str(row["模块键"] or "")
            try:
                module_config = decode_stored_json(row["配置JSON"])
            except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
                module_config = None
                errors.append(f"仪表盘组件配置 JSON 无效：{module_key}")
            else:
                if not isinstance(module_config, dict):
                    errors.append(f"仪表盘组件配置 JSON 无效：{module_key}")
            modules.append({
                "moduleKey": module_key,
                "title": str(row["标题"] or ""),
                "sourceKey": str(row["数据源键"] or ""),
                "enabled": bool(row["启用"]),
                "config": module_config,
            })
    else:
        modules = [
            item for item in config.get("dashboardModules", [])
            if isinstance(item, dict)
        ] if isinstance(config.get("dashboardModules"), list) else []
    view_keys = {
        str(view.get("viewKey") or "")
        for view in config.get("tableViews") if isinstance(config.get("tableViews"), list)
        if isinstance(view, dict)
    }
    for module in modules:
        if not isinstance(module, dict):
            continue
        source_key = str(module.get("sourceKey") or "")
        module_config = module.get("config")
        if not isinstance(module_config, dict):
            module_key = str(module.get("moduleKey") or "")
            if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
                errors.append(f"仪表盘组件配置 JSON 无效：{module_key}")
            continue
        if source_key and source_key not in table_keys:
            errors.append(f"仪表盘组件引用不存在数据源：{module.get('title') or ''} -> {source_key}")
        view_key = str(module_config.get("viewKey") or "")
        if module_config.get("dataMode") == "view" and not view_key:
            errors.append(f"视图模式仪表盘组件缺少 viewKey：{module.get('moduleKey') or ''}")
        elif view_key and view_key not in view_keys:
            errors.append(f"仪表盘组件引用不存在视图：{module.get('moduleKey') or ''} -> {view_key}")
        if module_config.get("dataMode") == "relationship":
            module_key = str(module.get("moduleKey") or "")
            relationship = module_config.get("relationship")
            if not isinstance(relationship, dict):
                errors.append(f"跨表仪表盘组件缺少关系配置：{module_key}")
                continue
            left_key = str(relationship.get("leftTableKey") or "")
            right_key = str(relationship.get("rightTableKey") or "")
            mappings = relationship.get("fieldMappings")
            if left_key not in allowed_relationship_table_keys:
                errors.append(f"跨表组件左表不存在：{module_key} -> {left_key}")
            if right_key not in allowed_relationship_table_keys:
                errors.append(f"跨表组件右表不存在：{module_key} -> {right_key}")
            if relationship.get("joinType") not in VALID_RELATION_JOIN_TYPES:
                errors.append(f"跨表组件关系类型无效：{module_key} -> {relationship.get('joinType')}")
            if not isinstance(mappings, list) or not mappings:
                errors.append(f"跨表组件字段映射无效：{module_key}")
            contract_error = relationship_contract_error(
                connection,
                left_key,
                right_key,
                mappings,
                join_type=str(relationship.get("joinType") or ""),
                talent_sync=relationship.get("talentSync"),
                relation_filters=relationship.get("relationFilters", []),
                pre_aggregation=relationship.get("preAggregation"),
                validation=relationship.get("validation"),
                allowed_table_keys=allowed_relationship_table_keys,
                columns_for=columns_for,
                pre_aggregation_errors=pre_aggregation_errors,
            )
            if contract_error:
                errors.append(f"跨表组件关系合同无效：{module_key} -> {contract_error}")
            left_columns = columns_for(left_key) if left_key in allowed_relationship_table_keys else set()
            right_columns = columns_for(right_key) if right_key in allowed_relationship_table_keys else set()
            for mapping in mappings if isinstance(mappings, list) else []:
                if not isinstance(mapping, dict):
                    errors.append(f"跨表组件字段映射项无效：{module_key}")
                    continue
                left_field = str(mapping.get("leftField") or "")
                right_field = str(mapping.get("rightField") or "")
                if left_columns and left_field not in left_columns:
                    errors.append(f"跨表组件左字段不存在：{module_key}.{left_field}")
                if right_columns and right_field not in right_columns:
                    errors.append(f"跨表组件右字段不存在：{module_key}.{right_field}")

    ai_errors, ai_warnings = validate_ai_metadata(connection)
    errors.extend(ai_errors)
    warnings.extend(ai_warnings)
    return errors, warnings


def pending_repair_count(project_root: Path, *, user_workspace_key: str, workspace_key: str) -> int | None:
    try:
        return count_pending_workspace_repairs(
            project_root, user_workspace_key=user_workspace_key, workspace_key=workspace_key,
        )
    except (sqlite3.Error, OSError, ValueError):
        # A missing or busy control database must not be reported as a clean queue.
        return None


def build_system_status(
    connection: WorkspaceDatabaseConnection,
    db_path: Path,
    *,
    user_workspace_key: str,
    workspace_key: str,
    project_root: Path | None = None,
) -> dict[str, Any]:
    db_path = Path(db_path).resolve()
    _prepare_schema(connection, db_path)
    table_facts: dict[str, tuple[list[str], int]] = {}
    config = load_app_config(connection, table_facts=table_facts)
    legacy_import_jobs = list_legacy_import_status_receipts(connection, limit=100)
    errors, warnings = validate_system_config(connection, config, table_facts=table_facts)

    navigation = config.get("navigation") if isinstance(config.get("navigation"), list) else []
    table_modules = [item for item in navigation if isinstance(item, dict) and item.get("type") == "table"]
    tables: list[dict[str, Any]] = []
    total_rows = 0
    total_columns = 0
    table_names: dict[str, str] = {}

    @cache
    def read_table_facts(table_key: str) -> tuple[bool, int, int]:
        if not table_key or not table_exists(connection, table_key):
            return False, 0, 0
        facts = table_facts.get(table_key)
        if facts is not None:
            columns, rows = facts
            return True, sum(column != "id" for column in columns), rows
        return True, len(table_data_columns(connection, table_key)), table_count(connection, table_key)

    for module in table_modules:
        table_key = str(module.get("tableKey") or "")
        exists, columns, rows = read_table_facts(table_key)
        total_rows += rows
        total_columns += columns
        table_names[table_key] = str(module.get("name") or table_key)
        tables.append({
            "name": table_names[table_key],
            "moduleKey": str(module.get("moduleKey") or ""),
            "tableKey": table_key,
            "exists": exists,
            "rows": rows,
            "columns": columns,
        })

    views = [item for item in config.get("tableViews", []) if isinstance(item, dict)]
    raw_modules = [item for item in config.get("dashboardModules", []) if isinstance(item, dict)]
    modules: list[dict[str, Any]] = []
    dashboard_module_counts: dict[str, int] = {}
    dashboard_source_keys: dict[str, list[str]] = {}
    relationship_widget_count = 0
    view_widget_count = 0
    for item in raw_modules:
        module_config = item.get("config") if isinstance(item.get("config"), dict) else {}
        dashboard_key = str(item.get("dashboardKey") or "default")
        data_mode = str(module_config.get("dataMode") or "table")
        relationship = module_config.get("relationship") if isinstance(module_config.get("relationship"), dict) else {}
        module = {**item, "dataMode": data_mode}
        modules.append(module)
        dashboard_module_counts[dashboard_key] = dashboard_module_counts.get(dashboard_key, 0) + 1
        source_keys = dashboard_source_keys.setdefault(dashboard_key, [])
        for source_key in (item.get("sourceKey"), relationship.get("leftTableKey"), relationship.get("rightTableKey")):
            normalized = str(source_key or "")
            if normalized and normalized not in source_keys:
                source_keys.append(normalized)
        relationship_widget_count += int(data_mode == "relationship")
        view_widget_count += int(data_mode == "view")

    dashboards: list[dict[str, Any]] = []
    for item in config.get("dashboards", []) if isinstance(config.get("dashboards"), list) else []:
        if not isinstance(item, dict):
            continue
        dashboard_key = str(item.get("key") or "default")
        source_keys = dashboard_source_keys.get(dashboard_key, [])
        dashboards.append({
            "key": dashboard_key,
            "name": str(item.get("name") or dashboard_key),
            "sourceCount": len(source_keys),
            "sourceNames": [table_names.get(key, key) for key in source_keys],
            "widgets": dashboard_module_counts.get(dashboard_key, 0),
            "filters": len(item.get("filters") or []) if isinstance(item.get("filters"), list) else 0,
            "updatedAt": str(item.get("updatedAt") or ""),
        })

    connectors = [item for item in config.get("connectors", []) if isinstance(item, dict)]
    relationships = [item for item in config.get("relationships", []) if isinstance(item, dict)]
    semantics = [item for item in config.get("fieldSemantics", []) if isinstance(item, dict)]
    metrics = [item for item in config.get("metricDefinitions", []) if isinstance(item, dict) and item.get("enabled", True)]
    index_recommendations = [item for item in config.get("indexRecommendations", []) if isinstance(item, dict)][:20]
    relationship_recommendations = [item for item in config.get("relationshipRecommendations", []) if isinstance(item, dict)][:12]
    llm_status = config.get("llmStatus") if isinstance(config.get("llmStatus"), dict) else {}
    import_jobs = list_import_job_summaries(
        connection,
        Path(project_root or db_path.parent),
        user_workspace_key,
        workspace_key,
        legacy_jobs=legacy_import_jobs,
        limit=100,
    )
    import_failed = sum(1 for item in import_jobs if item.get("status") == "failed")
    latest_import = None
    if import_jobs:
        latest_import = {
            key: import_jobs[0].get(key)
            for key in (
                "jobKey", "status", "filename", "action", "tableKey", "tableName",
                "importedRows", "insertedRows", "overwrittenRows", "skippedRows",
                "errorMessage", "createdAt",
            )
        }
    connector_type_counts = _count_by_key(connectors, "type")
    connector_status_counts = _count_by_key(connectors, "status")

    notes: list[str] = []
    if not tables:
        notes.append("当前还没有可分析的数据源；请先导入 CSV 或 Excel 工作簿。")
    if not import_jobs:
        notes.append("当前没有导入任务日志；历史数据可能来自初始化脚本或旧流程。")
    if relationship_widget_count and not relationships:
        notes.append("当前有跨表仪表盘组件，但没有保存的数据源关系；组件可以运行，若要复用关系建议保存到数据源关系表。")
    if any(item.get("type") != FILE_CONNECTOR_TYPE for item in connectors):
        notes.append("当前只有 file 文件连接器可配置并手动同步；ERP/API/database 仅保留为只读历史配置。")
    if not semantics:
        notes.append("当前还没有保存字段语义；建议先运行 infer-semantics，为图表推荐和 AI 分析打基础。")
    if not metrics:
        notes.append("当前还没有保存指标口径；建议运行 infer-metrics 或 add-metric 固化常用统计口径。")
    if relationship_recommendations and not relationships:
        notes.append("已发现可推荐的数据源关系；可运行 recommend-relationships 预览，再保存高置信关系。")
    if not llm_status.get("configured"):
        notes.append("当前未配置 LLM；AI 助手仍可使用规则规划，CLIAgent 仍可执行受控命令；配置后可支持自然语言分析规划。")

    agent_run_summary = summarize_runs(
        connection,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
    )
    ok = not errors
    return {
        "ok": ok,
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "dbPath": str(db_path),
        "health": {
            "ok": ok,
            "errors": errors,
            "warnings": warnings,
            "errorCount": len(errors),
            "warningCount": len(warnings),
        },
        "summary": {
            "tables": len(tables),
            "totalRows": total_rows,
            "totalColumns": total_columns,
            "views": len(views),
            "dashboards": len(dashboards),
            "widgets": len(modules),
            "dashboardFilters": sum(item["filters"] for item in dashboards),
            "savedRelationships": len(relationships),
            "relationshipWidgets": relationship_widget_count,
            "viewWidgets": view_widget_count,
            "connectors": len(connectors),
            "importJobs": len(import_jobs),
            "failedImportJobs": import_failed,
            "pendingRepairs": pending_repair_count(
                Path(project_root or db_path.parent), user_workspace_key=user_workspace_key, workspace_key=workspace_key,
            ),
            "semanticFields": len(semantics),
            "metrics": len(metrics),
            "indexRecommendations": len(index_recommendations),
            "relationshipRecommendations": len(relationship_recommendations),
            "llmConfigured": bool(llm_status.get("configured")),
            "agentRuns": agent_run_summary["total"],
            "activeAgentRuns": agent_run_summary["active"],
            "failedAgentRuns": agent_run_summary["failed"],
        },
        "tables": tables,
        "views": {"count": len(views), "byTable": _count_by_key(views, "tableKey")},
        "dashboards": dashboards,
        "widgets": {
            "byType": _count_by_key(modules, "chartType"),
            "byDataMode": _count_by_key(modules, "dataMode"),
        },
        "imports": {
            "total": len(import_jobs),
            "failed": import_failed,
            "byStatus": _count_by_key(import_jobs, "status"),
            "latest": latest_import,
        },
        "connectors": {
            "total": len(connectors),
            "byType": connector_type_counts,
            "byStatus": connector_status_counts,
            "executableTypes": [FILE_CONNECTOR_TYPE],
            "pausedHistoricalTypes": list(PAUSED_CONNECTOR_TYPES),
        },
        "relationships": {
            "saved": len(relationships),
            "widgets": relationship_widget_count,
            "recommendations": relationship_recommendations,
        },
        "semanticLayer": {"fields": len(semantics), "byRole": _count_by_key(semantics, "role")},
        "metricsLayer": {"metrics": len(metrics), "byTable": _count_by_key(metrics, "tableKey")},
        "performance": {"indexRecommendations": index_recommendations},
        "queryDiagnostics": query_diagnostic_summary(connection, limit=50),
        "agentRuns": agent_run_summary,
        "audit": {
            "recent": list_audit_events(
                connection,
                limit=30,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
            )
        },
        "llm": llm_status,
        "notes": notes,
        "recommendedCommands": [
            "python bi_cli.py --json validate-config",
            "python bi_cli.py --json list-tables",
            "python bi_cli.py --json infer-semantics",
            "python bi_cli.py --json infer-metrics",
            "python bi_cli.py --json recommend-relationships",
            "python bi_cli.py --json recommend-indexes",
            "python bi_cli.py --json list-dashboards",
            "python bi_cli.py --json list-import-jobs --limit 10",
        ],
    }

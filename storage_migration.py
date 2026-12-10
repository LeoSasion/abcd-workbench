from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from runtime_dependencies import load_duckdb
from storage_engine import (
    DuckDBSnapshotAdapter,
    SQLiteSnapshotAdapter,
    StorageMigrationError,
    WorkspaceStorageDescriptor,
    duckdb_restricted_connection_config,
    quote_identifier,
)
from workspace_paths import path_is_symlink_or_junction, workspaces_root
from workspace_schema import DASHBOARD_WIDGET_TABLE, TABLE_VIEW_TABLE


MIGRATION_SCHEMA = "abcd.workspace-storage-migration/v2"
MIGRATION_MANIFEST_NAME = "workspace.duckdb.migration.json"
PRODUCT_VALIDATION_SCHEMA = "abcd.workspace-storage-product-validation/v1"
PRODUCT_VALIDATION_IMPLEMENTATION_VERSION = "4"
# Shared query and metadata helpers are bound by the required startup receipt.
_PRODUCT_VALIDATION_IMPLEMENTATION_FILES = (
    "formula_engine.py",
    "storage_migration.py",
    "table_query_tools.py",
)
WORKSPACE_STARTUP_SCHEMA_VALIDATION_SCHEMA = "abcd.workspace-startup-schema-validation/v1"
WORKSPACE_STARTUP_SCHEMA_IMPLEMENTATION_VERSION = "1"
_WORKSPACE_STARTUP_SCHEMA_IMPLEMENTATION_FILES = (
    "asset_provenance.py",
    "bi_metadata.py",
    "business_knowledge.py",
    "calculated_fields.py",
    "config/theme_palettes.json",
    "config/user_preferences_defaults.json",
    "connector_sync.py",
    "dashboard_schema.py",
    "deterministic_json.py",
    "field_profiles.py",
    "import_dashboard_data.py",
    "import_job_runtime.py",
    "import_job_schema.py",
    "process_file_lock.py",
    "product_hardening.py",
    "relationship_tools.py",
    "sqlite_helpers.py",
    "storage_engine.py",
    "stored_json.py",
    "talent_map_service.py",
    "web_agent/runs.py",
    "web_agent/sessions.py",
    "workspace_database.py",
    "workspace_paths.py",
    "workspace_schema.py",
    "workspace_snapshot_lifecycle.py",
)


def _implementation_files_digest(relative_paths: tuple[str, ...], error_message: str) -> str:
    module_root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for relative_path in relative_paths:
        path = module_root / relative_path
        try:
            content = path.read_bytes()
        except OSError as error:
            raise StorageMigrationError(
                error_message,
                engine="duckdb",
                details={"path": relative_path},
            ) from error
        encoded_path = relative_path.encode("utf-8")
        digest.update(len(encoded_path).to_bytes(4, "big"))
        digest.update(encoded_path)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def _product_validation_implementation_digest() -> str:
    return _implementation_files_digest(
        _PRODUCT_VALIDATION_IMPLEMENTATION_FILES,
        "无法读取产品级迁移验证实现",
    )


def _workspace_startup_schema_implementation_digest() -> str:
    return _implementation_files_digest(
        _WORKSPACE_STARTUP_SCHEMA_IMPLEMENTATION_FILES,
        "无法读取工作区启动 schema 迁移实现",
    )


def _candidate_workspace_startup_schema_migrators() -> tuple[
    tuple[str, Callable[[Any], None]],
    ...,
]:
    """Return the ordered writable schema path exercised by normal workspace use."""

    from asset_provenance import ensure_domain_enhancement_asset_columns
    from bi_metadata import (
        ensure_local_secret_table,
        ensure_theme_palette_table,
        ensure_user_preferences_table,
    )
    from business_knowledge import ensure_business_knowledge_table
    from calculated_fields import ensure_calculated_field_table
    from connector_sync import ensure_connector_table
    from dashboard_schema import ensure_dashboard_tables
    from field_profiles import ensure_field_profile_cache_table
    from import_dashboard_data import ensure_import_job_table, ensure_import_policy_table
    from import_job_runtime import ensure_import_runtime_tables
    from product_hardening import ensure_product_hardening_tables
    from relationship_tools import ensure_relationship_table
    from talent_map_service import ensure_talent_map_table
    from web_agent.runs import ensure_web_agent_run_tables
    from web_agent.sessions import ensure_web_agent_session_table

    return (
        ("dashboard_schema.ensure_dashboard_tables", ensure_dashboard_tables),
        ("relationship_tools.ensure_relationship_table", ensure_relationship_table),
        ("connector_sync.ensure_connector_table", ensure_connector_table),
        ("asset_provenance.ensure_domain_enhancement_asset_columns", ensure_domain_enhancement_asset_columns),
        ("bi_metadata.ensure_user_preferences_table", ensure_user_preferences_table),
        ("bi_metadata.ensure_theme_palette_table", ensure_theme_palette_table),
        ("bi_metadata.ensure_local_secret_table", ensure_local_secret_table),
        ("calculated_fields.ensure_calculated_field_table", ensure_calculated_field_table),
        ("field_profiles.ensure_field_profile_cache_table", ensure_field_profile_cache_table),
        ("import_dashboard_data.ensure_import_policy_table", ensure_import_policy_table),
        ("import_dashboard_data.ensure_import_job_table", ensure_import_job_table),
        ("import_job_runtime.ensure_import_runtime_tables", ensure_import_runtime_tables),
        ("product_hardening.ensure_product_hardening_tables", ensure_product_hardening_tables),
        ("talent_map_service.ensure_talent_map_table", ensure_talent_map_table),
        ("web_agent.runs.ensure_web_agent_run_tables", ensure_web_agent_run_tables),
        ("web_agent.sessions.ensure_web_agent_session_table", ensure_web_agent_session_table),
        ("business_knowledge.ensure_business_knowledge_table", ensure_business_knowledge_table),
    )


def _run_candidate_workspace_startup_schema_migrations(
    candidate_path: Path,
    *,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    """Exercise every startup schema migration against the unpublished DuckDB."""

    from workspace_database import workspace_database

    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        Path(candidate_path).resolve(),
        user_workspace_key,
        workspace_key,
    )
    migrators = _candidate_workspace_startup_schema_migrators()
    applied: list[str] = []
    with workspace_database(
        descriptor,
        read_only=False,
        purpose="storage-candidate-startup-schema",
        project_root=project_root,
    ) as connection:
        for name, migrate in migrators:
            try:
                migrate(connection)
                if connection.in_transaction:
                    connection.commit()
            except Exception as error:
                if connection.in_transaction:
                    try:
                        connection.rollback()
                    except Exception:
                        pass
                raise StorageMigrationError(
                    "DuckDB 候选未通过工作区启动 schema 迁移",
                    engine="duckdb",
                    details={
                        "migrator": name,
                        "errorType": type(error).__name__,
                        "error": str(error)[:500],
                    },
                ) from error
            applied.append(name)

    return {
        "schema": WORKSPACE_STARTUP_SCHEMA_VALIDATION_SCHEMA,
        "implementationVersion": WORKSPACE_STARTUP_SCHEMA_IMPLEMENTATION_VERSION,
        "implementationSha256": _workspace_startup_schema_implementation_digest(),
        "status": "passed",
        "migrators": applied,
        "migratorListSha256": sha256_compact_sorted_json(applied),
    }


def _bind_candidate_startup_schema_validation(
    validation: Mapping[str, Any],
    candidate_sha256: str,
) -> dict[str, Any]:
    receipt = dict(validation)
    receipt["candidate"] = {"engine": "duckdb", "sha256": candidate_sha256}
    receipt["receiptSha256"] = sha256_compact_sorted_json(receipt)
    return receipt


def _validate_bound_startup_schema_receipt(
    raw_receipt: Any,
    *,
    candidate_sha256: str,
) -> dict[str, Any]:
    if not isinstance(raw_receipt, dict):
        raise StorageMigrationError("产品级验证缺少启动 schema 迁移回执", engine="duckdb")
    receipt = dict(raw_receipt)
    if receipt.get("schema") != WORKSPACE_STARTUP_SCHEMA_VALIDATION_SCHEMA:
        raise StorageMigrationError("启动 schema 迁移回执版本无效", engine="duckdb")
    if receipt.get("implementationVersion") != WORKSPACE_STARTUP_SCHEMA_IMPLEMENTATION_VERSION:
        raise StorageMigrationError("启动 schema 迁移实现版本已变化，请重新 prepare", engine="duckdb")
    if receipt.get("implementationSha256") != _workspace_startup_schema_implementation_digest():
        raise StorageMigrationError("启动 schema 迁移实现摘要已变化，请重新 prepare", engine="duckdb")
    if receipt.get("status") != "passed":
        raise StorageMigrationError("启动 schema 迁移未通过", engine="duckdb")
    expected_migrators = [name for name, _ in _candidate_workspace_startup_schema_migrators()]
    if receipt.get("migrators") != expected_migrators:
        raise StorageMigrationError("启动 schema 迁移清单已变化，请重新 prepare", engine="duckdb")
    if receipt.get("migratorListSha256") != sha256_compact_sorted_json(expected_migrators):
        raise StorageMigrationError("启动 schema 迁移清单摘要无效", engine="duckdb")
    if receipt.get("candidate") != {"engine": "duckdb", "sha256": candidate_sha256}:
        raise StorageMigrationError("启动 schema 迁移回执未绑定当前 DuckDB 摘要", engine="duckdb")
    stored_receipt_digest = str(receipt.pop("receiptSha256", "") or "")
    if stored_receipt_digest != sha256_compact_sorted_json(receipt):
        raise StorageMigrationError("启动 schema 迁移回执摘要不一致", engine="duckdb")
    return dict(raw_receipt)


def _normalize_product_value(value: Any, *, unordered_rows: bool = False) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return {"$number": str(value)}
    if isinstance(value, float):
        if math.isnan(value):
            return {"$number": "nan"}
        if math.isinf(value):
            return {"$number": "inf" if value > 0 else "-inf"}
        return {"$number": format(value, ".12g")}
    if isinstance(value, (bytes, bytearray, memoryview)):
        payload = bytes(value)
        return {"$binaryBytes": len(payload), "$binarySha256": hashlib.sha256(payload).hexdigest()}
    if isinstance(value, Mapping):
        normalized = {
            str(key): _normalize_product_value(item, unordered_rows=unordered_rows)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
        rows = normalized.get("rows")
        if unordered_rows and isinstance(rows, list):
            normalized["rows"] = sorted(
                rows,
                key=compact_sorted_json,
            )
        return normalized
    if isinstance(value, (list, tuple)):
        return [_normalize_product_value(item, unordered_rows=unordered_rows) for item in value]
    return str(value)


def _product_error_outcome(error: BaseException) -> dict[str, Any]:
    message = re.sub(r"\s+", " ", str(error or "产品查询失败")).strip()
    if isinstance(error, ValueError):
        category = "product-configuration"
    else:
        category = str(getattr(error, "code", "") or "").strip()
        if not category:
            category = f"{error.__class__.__module__}.{error.__class__.__name__}"
    return {
        "status": "error",
        "category": category,
        "message": message[:500],
        "messageSha256": hashlib.sha256(message.encode("utf-8")).hexdigest(),
    }


def _capture_product_outcome(
    operation: Any,
    *,
    unordered_rows: bool = False,
) -> dict[str, Any]:
    try:
        result = operation()
    except BaseException as error:
        return _product_error_outcome(error)
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], bool):
        result, dynamic_unordered_rows = result
        unordered_rows = unordered_rows or dynamic_unordered_rows
    normalized = _normalize_product_value(result, unordered_rows=unordered_rows)
    return {
        "status": "ok",
        "resultSha256": sha256_compact_sorted_json(normalized),
    }


def _row_mapping(row: Any) -> dict[str, Any]:
    return {str(key): row[key] for key in row.keys()}


def _parse_json_object(value: Any, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(str(value or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} JSON 无效") from error
    if not isinstance(payload, dict):
        raise ValueError(f"{label} 必须是 JSON 对象")
    return payload


def _load_product_assets(connection: Any) -> dict[str, Any]:
    from bi_metadata import get_table_modules
    from dashboard_schema import read_dashboard_config_catalog_rows_by_key, read_dashboard_widget_catalog_rows
    from relationship_tools import load_relationships
    from sqlite_helpers import table_exists

    modules = get_table_modules(connection)
    views: list[dict[str, Any]] = []
    if table_exists(connection, TABLE_VIEW_TABLE):
        views = [
            _row_mapping(row)
            for row in connection.execute(
                'SELECT "视图键", "模块键", "数据表键", "配置JSON" '
                f'FROM {quote_identifier(TABLE_VIEW_TABLE)} ORDER BY "模块键", "排序", "id"'
            ).fetchall()
        ]
    dashboards = [_row_mapping(row) for row in read_dashboard_config_catalog_rows_by_key(connection)]
    widgets: list[dict[str, Any]] = []
    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        widgets = [_row_mapping(row) for row in read_dashboard_widget_catalog_rows(connection)]
    return {
        "modules": modules,
        "views": views,
        "relationships": load_relationships(connection),
        "dashboards": dashboards,
        "widgets": widgets,
    }


def _analysis_columns(connection: Any, table_key: str) -> list[str]:
    from sqlite_helpers import table_columns
    from table_query_tools import analysis_field_names

    return analysis_field_names(connection, table_key, table_columns(connection, table_key))


def _effective_filters(raw_filters: Any, columns: Sequence[str]) -> list[dict[str, Any]]:
    allowed = set(columns)
    if isinstance(raw_filters, list):
        candidates = [item for item in raw_filters if isinstance(item, dict)]
    elif isinstance(raw_filters, dict):
        candidates = []
        for field, value in raw_filters.items():
            if isinstance(value, dict):
                candidates.append({"field": field, **value})
            elif str(value or "").strip():
                candidates.append({"field": field, "operator": "contains", "value": value})
    else:
        candidates = []
    return [
        dict(item)
        for item in candidates
        if item.get("enabled", True) is not False
        and str(item.get("field") or "").strip() in allowed
    ]


def _view_query_payload(connection: Any, view: Mapping[str, Any]) -> tuple[str, dict[str, Any], bool]:
    table_key = str(view.get("数据表键") or "").strip()
    config = _parse_json_object(view.get("配置JSON"), f"视图 {view.get('视图键') or ''}")
    columns = _analysis_columns(connection, table_key)
    filters = _effective_filters(config.get("filters"), columns)
    search = str(config.get("search") or "")
    if str(config.get("analysisType") or "") == "pivot":
        pivot = config.get("pivot") if isinstance(config.get("pivot"), dict) else {}
        raw_groups = [
            *[item for item in pivot.get("rows", []) if isinstance(item, dict)],
            *[item for item in pivot.get("columns", []) if isinstance(item, dict)],
        ]
        groups: list[dict[str, Any]] = []
        for index, item in enumerate(raw_groups[:4]):
            field = str(item.get("field") or "").strip()
            if field not in columns:
                continue
            group = {"field": field, "alias": f"__pivot_group_{index}"}
            grain = str(item.get("timeGrain") or "").strip()
            if grain:
                group["timeGrain"] = grain
            groups.append(group)
        if not groups and columns:
            groups = [{"field": columns[0], "alias": "__pivot_group_0"}]
        values = [item for item in pivot.get("values", []) if isinstance(item, dict)][:3]
        payload: dict[str, Any] = {
            "mode": "aggregate",
            "groupFields": groups,
            "filters": filters,
            "search": search,
            "limit": 500,
        }
        if len(values) > 1:
            payload["measures"] = [
                {
                    "field": str(item.get("field") or ""),
                    "aggregation": str(item.get("aggregation") or "count"),
                    "alias": f"__pivot_value_{index}",
                }
                for index, item in enumerate(values)
            ]
        else:
            item = values[0] if values else {}
            payload["measure"] = str(item.get("field") or "")
            payload["aggregation"] = str(item.get("aggregation") or "count")
        return table_key, payload, False

    configured_columns = config.get("columns")
    selected = (
        [str(item) for item in configured_columns if str(item) in columns]
        if isinstance(configured_columns, list)
        else None
    )
    raw_sort = config.get("sort")
    sort_item = raw_sort[0] if isinstance(raw_sort, list) and raw_sort else raw_sort
    sort: list[dict[str, str]] = []
    if isinstance(sort_item, dict):
        field = str(sort_item.get("field") or sort_item.get("key") or "").strip()
        if field in columns:
            sort = [{
                "field": field,
                "direction": "desc" if str(sort_item.get("direction") or sort_item.get("dir") or "").lower() == "desc" else "asc",
            }]
    payload = {
        "mode": "detail",
        "filters": filters,
        "search": search,
        "sort": sort,
        "limit": 100,
        "offset": 0,
    }
    if selected is not None:
        if not selected:
            raise ValueError(f"视图 {view.get('视图键') or ''} 没有可查询字段")
        payload["columns"] = selected
    return table_key, payload, not sort


def _metric_output_name(aggregation: str, measure: str) -> str:
    if aggregation == "count":
        return "记录数"
    if aggregation == "count-distinct":
        return f"去重计数_{measure}"
    return f"{aggregation}_{measure}"


def _widget_query(
    connection: Any,
    widget_row: Mapping[str, Any],
    dashboard_config: Mapping[str, Any],
    views_by_key: Mapping[str, Mapping[str, Any]],
) -> tuple[Any, bool]:
    from relationship_tools import build_relationship_query
    from table_query_tools import build_table_query

    widget_key = str(widget_row.get("模块键") or "")
    config = _parse_json_object(widget_row.get("配置JSON"), f"看板组件 {widget_key}")
    widget_type = str(widget_row.get("图表类型") or "").strip()
    if widget_type == "text":
        return {"mode": "static", "config": config}, False
    dashboard_filters = dashboard_config.get("filters") if isinstance(dashboard_config.get("filters"), list) else []
    widget_filters = config.get("filters") if isinstance(config.get("filters"), list) else []

    if str(config.get("dataMode") or "table") == "relationship":
        relationship = config.get("relationship")
        if not isinstance(relationship, dict):
            raise ValueError(f"看板组件 {widget_key} 缺少关系配置")
        left_key = str(relationship.get("leftTableKey") or "")
        right_key = str(relationship.get("rightTableKey") or "")
        filter_columns = [*_analysis_columns(connection, left_key), *_analysis_columns(connection, right_key)]
        filters = _effective_filters([*dashboard_filters, *widget_filters], filter_columns)
        result = build_relationship_query(
            connection,
            left_key,
            right_key,
            relationship.get("fieldMappings") if isinstance(relationship.get("fieldMappings"), list) else [],
            group_fields=relationship.get("groupFields") if isinstance(relationship.get("groupFields"), list) else [],
            measure=relationship.get("measure") if isinstance(relationship.get("measure"), dict) else None,
            aggregation=str(relationship.get("aggregation") or "count"),
            join_type=str(relationship.get("joinType") or "left"),
            filters=filters,
            limit=max(1, min(int(config.get("topN") or 12), 500)),
            sort_by=str(config.get("sortBy") or "metric"),
            sort_direction=str(config.get("sortDirection") or "desc"),
            relation_filters=relationship.get("relationFilters") if isinstance(relationship.get("relationFilters"), list) else [],
            pre_aggregation=relationship.get("preAggregation") if isinstance(relationship.get("preAggregation"), dict) else None,
            minimum_group_count=int(relationship.get("minimumGroupCount") or 0),
        )
        return result, False

    table_key = str(widget_row.get("数据源键") or config.get("tableKey") or "").strip()
    columns = _analysis_columns(connection, table_key)
    view_filters: list[dict[str, Any]] = []
    view_search = ""
    view_sort: list[dict[str, str]] = []
    view_columns: list[str] | None = None
    view_key = str(config.get("viewKey") or "").strip()
    if view_key and view_key in views_by_key:
        _, view_payload, _ = _view_query_payload(connection, views_by_key[view_key])
        view_filters = list(view_payload.get("filters") or [])
        view_search = str(view_payload.get("search") or "")
        view_sort = list(view_payload.get("sort") or [])
        configured_view_columns = view_payload.get("columns")
        if isinstance(configured_view_columns, list):
            view_columns = configured_view_columns
    filters = _effective_filters([*view_filters, *dashboard_filters, *widget_filters], columns)
    limit = max(1, min(int(config.get("topN") or 12), 500))
    if widget_type == "metric":
        payload: dict[str, Any] = {
            "mode": "aggregate",
            "filters": filters,
            "search": view_search,
            "limit": 1,
        }
        formula = str(config.get("metricFormulaText") or "").strip()
        metric_key = str(config.get("metricKey") or "").strip()
        if formula:
            payload.update({
                "metricFormulaText": formula,
                "metricFormulaName": str(config.get("metricFormulaName") or widget_row.get("标题") or "自定义公式"),
            })
        elif metric_key:
            payload["metricKey"] = metric_key
        else:
            measure = str(config.get("measure") or "").strip()
            payload["measure"] = measure
            payload["aggregation"] = str(config.get("aggregation") or ("sum" if measure else "count"))
        return build_table_query(connection, table_key, payload), False
    if widget_type == "table":
        selected = view_columns or columns[: max(1, min(int(config.get("tableColumnLimit") or 6), 20))]
        payload = {
            "mode": "detail",
            "columns": selected,
            "filters": filters,
            "search": view_search,
            "sort": view_sort,
            "limit": 100,
            "offset": 0,
        }
        return build_table_query(connection, table_key, payload), not view_sort
    if widget_type == "histogram":
        field = str(config.get("measure") or "").strip()
        if not field:
            raise ValueError(f"看板组件 {widget_key} 缺少直方图字段")
        return build_table_query(connection, table_key, {
            "mode": "aggregate",
            "filters": filters,
            "search": view_search,
            "histogram": {"field": field, "bins": max(2, min(int(config.get("histogramBins") or 12), 50))},
            "limit": 50,
        }), False
    if widget_type == "pivot" and isinstance(config.get("pivot"), dict):
        synthetic_view = {"视图键": widget_key, "数据表键": table_key, "配置JSON": json.dumps({
            "analysisType": "pivot",
            "pivot": config.get("pivot"),
            "filters": filters,
            "search": view_search,
        }, ensure_ascii=False)}
        _, payload, unordered = _view_query_payload(connection, synthetic_view)
        return build_table_query(connection, table_key, payload), unordered

    dimension = str(config.get("dimension") or "").strip()
    if not dimension:
        dimension = next((column for column in columns if column != "id"), "")
    if not dimension:
        raise ValueError(f"看板组件 {widget_key} 缺少维度字段")
    if widget_type == "slicer":
        return build_table_query(connection, table_key, {
            "mode": "aggregate",
            "groupFields": [dimension],
            "aggregation": "count",
            "filters": filters,
            "search": view_search,
            "limit": 500,
        }), False
    if widget_type == "scatter":
        first = str(config.get("measure") or "").strip()
        second = str(config.get("secondaryMeasure") or "").strip()
        if not first or not second or first == second:
            raise ValueError(f"看板组件 {widget_key} 缺少两个不同的数值字段")
        first_aggregation = str(config.get("aggregation") or "sum")
        second_aggregation = str(config.get("secondaryAggregation") or "sum")
        first_name = _metric_output_name(first_aggregation, first)
        return build_table_query(connection, table_key, {
            "mode": "aggregate",
            "groupFields": [dimension],
            "measures": [
                {"field": first, "aggregation": first_aggregation, "alias": first_name},
                {"field": second, "aggregation": second_aggregation, "alias": _metric_output_name(second_aggregation, second)},
            ],
            "filters": filters,
            "search": view_search,
            "sort": [{"field": first_name, "direction": str(config.get("sortDirection") or "desc")}],
            "limit": limit,
        }), False

    measure = str(config.get("measure") or "").strip()
    aggregation = str(config.get("aggregation") or ("sum" if measure else "count"))
    group: dict[str, Any] = {"field": dimension}
    time_grain = str(config.get("timeGrain") or "").strip()
    if time_grain:
        group["timeGrain"] = time_grain
    payload = {
        "mode": "aggregate",
        "groupFields": [group],
        "measure": measure,
        "aggregation": aggregation,
        "metricKey": str(config.get("metricKey") or ""),
        "metricFormulaText": str(config.get("metricFormulaText") or ""),
        "metricFormulaName": str(config.get("metricFormulaName") or widget_row.get("标题") or "自定义公式"),
        "filters": filters,
        "search": view_search,
        "limit": limit,
    }
    if not payload["metricKey"] and not payload["metricFormulaText"]:
        metric_name = _metric_output_name(aggregation, measure)
        if str(config.get("sortBy") or "metric") == "dimension":
            metric_name = dimension
        payload["sort"] = [{
            "field": metric_name,
            "direction": "asc" if str(config.get("sortDirection") or "desc") == "asc" else "desc",
        }]
    return build_table_query(connection, table_key, payload), False


def _read_audit_product_view(connection: Any, user_workspace_key: str, workspace_key: str) -> list[dict[str, Any]]:
    from product_hardening import (
        AUDIT_EVENT_TABLE,
        DASHBOARD_RESTORE_AUDIT_VERSION_COLUMN,
        DASHBOARD_SAVE_AUDIT_VERSION_COLUMN,
    )
    from sqlite_helpers import table_exists

    if not table_exists(connection, AUDIT_EVENT_TABLE):
        return []
    rows = connection.execute(
        f'SELECT * FROM {quote_identifier(AUDIT_EVENT_TABLE)} '
        'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? '
        'ORDER BY "创建时间" DESC, "id" DESC LIMIT 100',
        (user_workspace_key, workspace_key),
    ).fetchall()
    result = []
    for row in rows:
        item = _row_mapping(row)
        # The source can predate either nullable version binding.
        for column in (DASHBOARD_RESTORE_AUDIT_VERSION_COLUMN, DASHBOARD_SAVE_AUDIT_VERSION_COLUMN):
            if item.get(column) is None:
                item.pop(column, None)
        try:
            item["详情JSON"] = json.loads(str(item.get("详情JSON") or "{}"))
        except json.JSONDecodeError as error:
            raise ValueError("操作审计详情 JSON 无效") from error
        result.append(item)
    return result


def _product_check_specs(assets: Mapping[str, Any], user_workspace_key: str, workspace_key: str) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for module in assets.get("modules", []):
        table_key = str(module.get("tableKey") or "")
        module_key = str(module.get("moduleKey") or table_key)
        specs.extend([
            {"kind": "table-detail", "key": module_key, "tableKey": table_key, "unorderedRows": True},
            {"kind": "table-aggregate", "key": module_key, "tableKey": table_key},
        ])
    for view in assets.get("views", []):
        specs.append({"kind": "table-view", "key": str(view.get("视图键") or ""), "view": view})
    for relationship in assets.get("relationships", []):
        if relationship.get("enabled"):
            specs.append({
                "kind": "relationship",
                "key": str(relationship.get("relationKey") or ""),
                "relationship": relationship,
            })
    dashboard_configs = {
        str(item.get("配置键") or ""): item
        for item in assets.get("dashboards", [])
    }
    for dashboard_key, dashboard in dashboard_configs.items():
        specs.append({"kind": "dashboard", "key": dashboard_key, "dashboard": dashboard})
    for widget in assets.get("widgets", []):
        if bool(widget.get("启用", 1)):
            dashboard_key = str(widget.get("仪表盘键") or "default")
            specs.append({
                "kind": "dashboard-widget",
                "key": f"{dashboard_key}/{widget.get('模块键') or ''}",
                "widget": widget,
                "dashboard": dashboard_configs.get(dashboard_key, {"配置JSON": "{}"}),
            })
    specs.append({
        "kind": "audit-read",
        "key": f"{user_workspace_key}/{workspace_key}",
        "userWorkspaceKey": user_workspace_key,
        "workspaceKey": workspace_key,
    })
    return specs


def _execute_product_check(connection: Any, spec: Mapping[str, Any], assets: Mapping[str, Any]) -> tuple[Any, bool]:
    from relationship_tools import build_relationship_query
    from table_query_tools import build_table_query

    kind = str(spec.get("kind") or "")
    if kind == "table-detail":
        return build_table_query(connection, str(spec.get("tableKey") or ""), {
            "mode": "detail", "limit": 100, "offset": 0,
        }), True
    if kind == "table-aggregate":
        return build_table_query(connection, str(spec.get("tableKey") or ""), {
            "mode": "aggregate", "aggregation": "count", "limit": 1,
        }), False
    if kind == "table-view":
        table_key, payload, unordered = _view_query_payload(connection, spec["view"])
        return build_table_query(connection, table_key, payload), unordered
    if kind == "relationship":
        relationship = spec["relationship"]
        return build_relationship_query(
            connection,
            str(relationship.get("leftTableKey") or ""),
            str(relationship.get("rightTableKey") or ""),
            relationship.get("fieldMappings") if isinstance(relationship.get("fieldMappings"), list) else [],
            aggregation="count",
            join_type=str(relationship.get("joinType") or "left"),
            limit=50,
            relation_filters=relationship.get("relationFilters") if isinstance(relationship.get("relationFilters"), list) else [],
            pre_aggregation=relationship.get("preAggregation") if isinstance(relationship.get("preAggregation"), dict) else None,
        ), False
    if kind == "dashboard":
        return _parse_json_object(spec["dashboard"].get("配置JSON"), f"看板 {spec.get('key') or ''}"), False
    if kind == "dashboard-widget":
        dashboard_config = _parse_json_object(
            spec["dashboard"].get("配置JSON"),
            f"看板 {spec['widget'].get('仪表盘键') or 'default'}",
        )
        views_by_key = {
            str(item.get("视图键") or ""): item
            for item in assets.get("views", [])
        }
        return _widget_query(connection, spec["widget"], dashboard_config, views_by_key)
    if kind == "audit-read":
        return _read_audit_product_view(
            connection,
            str(spec.get("userWorkspaceKey") or ""),
            str(spec.get("workspaceKey") or ""),
        ), False
    raise ValueError(f"未知产品迁移验证项：{kind}")


def validate_workspace_product_equivalence(
    baseline_path: Path,
    candidate_path: Path,
    *,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    source_sha256: str,
    baseline_sha256: str,
    startup_schema_validation: Mapping[str, Any],
) -> dict[str, Any]:
    """Compare the raw migrated DuckDB baseline with its startup-migrated candidate.

    SQLite is deliberately confined to the physical offline migration and digest
    validation path.  Product planners therefore execute only against DuckDB,
    which keeps normal query code free of a second SQL dialect while still
    proving that writable startup migrations preserve every product outcome.
    """

    from workspace_database import workspace_database

    project = Path(project_root).resolve()
    baseline = Path(baseline_path).resolve()
    candidate = Path(candidate_path).resolve()
    baseline_before = DuckDBSnapshotAdapter(project_root=project).validate_database(baseline)
    if baseline_before["sha256"] != baseline_sha256:
        raise StorageMigrationError("DuckDB 启动前产品验证基线摘要不一致", engine="duckdb")
    candidate_before = DuckDBSnapshotAdapter(project_root=project).validate_database(candidate)
    bound_startup_schema = _validate_bound_startup_schema_receipt(
        startup_schema_validation,
        candidate_sha256=str(candidate_before["sha256"]),
    )
    baseline_descriptor = WorkspaceStorageDescriptor("duckdb", baseline, user_workspace_key, workspace_key)
    candidate_descriptor = WorkspaceStorageDescriptor("duckdb", candidate, user_workspace_key, workspace_key)
    with workspace_database(
        baseline_descriptor,
        read_only=True,
        purpose="storage-product-validation-baseline",
        project_root=project,
    ) as baseline_connection, workspace_database(
        candidate_descriptor,
        read_only=True,
        purpose="storage-product-validation-candidate",
        project_root=project,
    ) as candidate_connection:
        baseline_assets = _load_product_assets(baseline_connection)
        candidate_assets = _load_product_assets(candidate_connection)
        baseline_inventory = _normalize_product_value(baseline_assets)
        candidate_inventory = _normalize_product_value(candidate_assets)
        baseline_inventory_digest = sha256_compact_sorted_json(baseline_inventory)
        candidate_inventory_digest = sha256_compact_sorted_json(candidate_inventory)
        if baseline_inventory_digest != candidate_inventory_digest:
            raise StorageMigrationError(
                "DuckDB 启动后产品资产清单与启动前基线不一致",
                engine="duckdb",
                details={
                    "baselineInventorySha256": baseline_inventory_digest,
                    "candidateInventorySha256": candidate_inventory_digest,
                },
            )
        checks: list[dict[str, Any]] = []
        for spec in _product_check_specs(baseline_assets, user_workspace_key, workspace_key):
            baseline_unordered = bool(spec.get("unorderedRows"))
            baseline_outcome = _capture_product_outcome(
                lambda spec=spec: _execute_product_check(baseline_connection, spec, baseline_assets),
                unordered_rows=baseline_unordered,
            )
            candidate_unordered = bool(spec.get("unorderedRows"))
            candidate_outcome = _capture_product_outcome(
                lambda spec=spec: _execute_product_check(candidate_connection, spec, candidate_assets),
                unordered_rows=candidate_unordered,
            )
            if baseline_outcome != candidate_outcome:
                raise StorageMigrationError(
                    "DuckDB 启动后产品级查询与启动前基线不等价",
                    engine="duckdb",
                    details={
                        "kind": spec.get("kind"),
                        "key": spec.get("key"),
                        "baselineOutcome": baseline_outcome,
                        "candidateOutcome": candidate_outcome,
                    },
                )
            equivalent_failure = baseline_outcome.get("status") == "error"
            check = {
                "kind": str(spec.get("kind") or ""),
                "key": str(spec.get("key") or ""),
                "status": "equivalent-failure" if equivalent_failure else "matched",
                "outcomeSha256": sha256_compact_sorted_json(baseline_outcome),
            }
            if equivalent_failure:
                check["failureCategory"] = baseline_outcome.get("category")
                check["failureMessageSha256"] = baseline_outcome.get("messageSha256")
                check["failureMessage"] = baseline_outcome.get("message")
            checks.append(check)

    baseline_after = DuckDBSnapshotAdapter(project_root=project).validate_database(baseline)
    candidate_after = DuckDBSnapshotAdapter(project_root=project).validate_database(candidate)
    if baseline_after["sha256"] != baseline_before["sha256"]:
        raise StorageMigrationError("产品级验证期间 DuckDB 启动前基线发生变化", engine="duckdb")
    if candidate_after["sha256"] != candidate_before["sha256"]:
        raise StorageMigrationError("产品级验证期间 DuckDB 候选发生变化", engine="duckdb")
    matched = sum(1 for item in checks if item["status"] == "matched")
    equivalent_failures = len(checks) - matched
    receipt: dict[str, Any] = {
        "schema": PRODUCT_VALIDATION_SCHEMA,
        "implementationVersion": PRODUCT_VALIDATION_IMPLEMENTATION_VERSION,
        "implementationSha256": _product_validation_implementation_digest(),
        "status": "passed",
        "source": {"engine": "sqlite", "sha256": source_sha256},
        "baseline": {"engine": "duckdb", "sha256": baseline_after["sha256"]},
        "candidate": {"engine": "duckdb", "sha256": candidate_after["sha256"]},
        "startupSchema": bound_startup_schema,
        "assetInventorySha256": baseline_inventory_digest,
        "checks": checks,
        "summary": {
            "checks": len(checks),
            "matched": matched,
            "equivalentFailures": equivalent_failures,
        },
    }
    receipt["comparisonSha256"] = sha256_compact_sorted_json({
        "baseline": receipt["baseline"],
        "startupSchema": receipt["startupSchema"],
        "assetInventorySha256": receipt["assetInventorySha256"],
        "checks": checks,
    })
    receipt["receiptSha256"] = sha256_compact_sorted_json(receipt)
    return receipt


def _validate_bound_product_receipt(
    manifest: Mapping[str, Any],
    *,
    source_sha256: str,
    baseline_sha256: str,
    candidate_sha256: str,
) -> dict[str, Any]:
    raw_receipt = manifest.get("productValidation")
    if not isinstance(raw_receipt, dict):
        raise StorageMigrationError("迁移清单缺少产品级等价验证回执", engine="duckdb")
    receipt = dict(raw_receipt)
    if receipt.get("schema") != PRODUCT_VALIDATION_SCHEMA:
        raise StorageMigrationError("产品级等价验证回执版本无效", engine="duckdb")
    if receipt.get("implementationVersion") != PRODUCT_VALIDATION_IMPLEMENTATION_VERSION:
        raise StorageMigrationError("产品级等价验证实现版本已变化，请重新 prepare", engine="duckdb")
    if receipt.get("implementationSha256") != _product_validation_implementation_digest():
        raise StorageMigrationError("产品级等价验证实现摘要已变化，请重新 prepare", engine="duckdb")
    if receipt.get("status") != "passed":
        raise StorageMigrationError("产品级等价验证未通过", engine="duckdb")
    if receipt.get("source") != {"engine": "sqlite", "sha256": source_sha256}:
        raise StorageMigrationError("产品级验证回执未绑定当前 SQLite 摘要", engine="sqlite")
    if receipt.get("baseline") != {"engine": "duckdb", "sha256": baseline_sha256}:
        raise StorageMigrationError("产品级验证回执未绑定启动前 DuckDB 基线摘要", engine="duckdb")
    if receipt.get("candidate") != {"engine": "duckdb", "sha256": candidate_sha256}:
        raise StorageMigrationError("产品级验证回执未绑定当前 DuckDB 摘要", engine="duckdb")
    startup_schema = _validate_bound_startup_schema_receipt(
        receipt.get("startupSchema"),
        candidate_sha256=candidate_sha256,
    )
    checks = receipt.get("checks")
    if not isinstance(checks, list) or not checks:
        raise StorageMigrationError("产品级验证回执缺少查询明细", engine="duckdb")
    if any(
        not isinstance(item, dict)
        or item.get("status") not in {"matched", "equivalent-failure"}
        or not str(item.get("kind") or "")
        or not str(item.get("outcomeSha256") or "")
        for item in checks
    ):
        raise StorageMigrationError("产品级验证查询明细格式无效", engine="duckdb")
    expected_comparison = sha256_compact_sorted_json({
        "baseline": receipt.get("baseline"),
        "startupSchema": startup_schema,
        "assetInventorySha256": receipt.get("assetInventorySha256"),
        "checks": checks,
    })
    if receipt.get("comparisonSha256") != expected_comparison:
        raise StorageMigrationError("产品级验证比较摘要不一致", engine="duckdb")
    stored_receipt_digest = str(receipt.pop("receiptSha256", "") or "")
    if stored_receipt_digest != sha256_compact_sorted_json(receipt):
        raise StorageMigrationError("产品级验证回执摘要不一致", engine="duckdb")
    return dict(raw_receipt)


@dataclass(frozen=True)
class ColumnMigration:
    name: str
    sqlite_type: str
    duckdb_type: str
    not_null: bool
    default_sql: str | None
    primary_key_position: int


@dataclass(frozen=True)
class ForeignKeyMigration:
    source_columns: tuple[str, ...]
    target_table: str
    target_columns: tuple[str, ...]
    on_update: str
    on_delete: str


@dataclass(frozen=True)
class TableMigration:
    name: str
    columns: tuple[ColumnMigration, ...]
    row_count: int
    row_digest: str
    foreign_keys: tuple[ForeignKeyMigration, ...] = ()


def _canonical_value(value: Any) -> bytes:
    if value is None:
        return b"N"
    if isinstance(value, bytes):
        return b"B" + value.hex().encode("ascii")
    if isinstance(value, bool):
        return b"I1" if value else b"I0"
    if isinstance(value, int):
        return b"I" + str(value).encode("ascii")
    if isinstance(value, float):
        if math.isnan(value):
            return b"Fnan"
        if math.isinf(value):
            return b"Finf" if value > 0 else b"F-inf"
        return b"F" + value.hex().encode("ascii")
    if isinstance(value, str):
        return b"S" + value.encode("utf-8")
    return b"S" + str(value).encode("utf-8")


def _update_row_digest(digest: Any, row: Sequence[Any]) -> None:
    for value in row:
        encoded = _canonical_value(value)
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)


def _sqlite_tables(connection: sqlite3.Connection) -> list[str]:
    unsupported = connection.execute(
        """
        SELECT type, name
        FROM sqlite_schema
        WHERE type NOT IN ('table', 'index')
          AND name NOT LIKE 'sqlite_%'
        ORDER BY type, name
        """
    ).fetchall()
    if unsupported:
        raise StorageMigrationError(
            "SQLite 工作区含有 DuckDB 迁移内核尚未支持的 schema 对象",
            engine="sqlite",
            details={"objects": [{"type": row[0], "name": row[1]} for row in unsupported[:50]]},
        )
    return [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]


def _sqlite_column_storage_types(connection: sqlite3.Connection, table_name: str, column_name: str) -> set[str]:
    rows = connection.execute(
        f"SELECT DISTINCT typeof({quote_identifier(column_name)}) "
        f"FROM {quote_identifier(table_name)} "
        f"WHERE {quote_identifier(column_name)} IS NOT NULL"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _duckdb_type(sqlite_type: str, storage_types: set[str], *, table_name: str, column_name: str) -> str:
    actual = storage_types - {"null"}
    if not actual:
        declared = str(sqlite_type or "").upper()
        if "INT" in declared:
            return "BIGINT"
        if any(token in declared for token in ("REAL", "FLOA", "DOUB", "NUM", "DEC")):
            return "DOUBLE"
        if "BLOB" in declared:
            return "BLOB"
        return "VARCHAR"
    if actual <= {"integer"}:
        return "BIGINT"
    if actual <= {"integer", "real"}:
        return "DOUBLE"
    if actual <= {"text"}:
        return "VARCHAR"
    if actual <= {"blob"}:
        return "BLOB"
    raise StorageMigrationError(
        "SQLite 动态类型列含有不可无损映射的混合存储类型",
        engine="sqlite",
        details={"table": table_name, "column": column_name, "storageTypes": sorted(actual)},
    )


def _sqlite_table_columns(connection: sqlite3.Connection, table_name: str) -> tuple[ColumnMigration, ...]:
    rows = connection.execute(f"PRAGMA table_xinfo({quote_identifier(table_name)})").fetchall()
    if not rows:
        raise StorageMigrationError("SQLite 表缺少字段", engine="sqlite", details={"table": table_name})
    columns: list[ColumnMigration] = []
    for row in rows:
        hidden = int(row[6] or 0) if len(row) > 6 else 0
        if hidden:
            raise StorageMigrationError(
                "SQLite 生成列尚未进入 DuckDB 迁移合同",
                engine="sqlite",
                details={"table": table_name, "column": str(row[1])},
            )
        name = str(row[1])
        sqlite_type = str(row[2] or "")
        columns.append(
            ColumnMigration(
                name=name,
                sqlite_type=sqlite_type,
                duckdb_type=_duckdb_type(
                    sqlite_type,
                    _sqlite_column_storage_types(connection, table_name, name),
                    table_name=table_name,
                    column_name=name,
                ),
                not_null=bool(row[3]),
                default_sql=None if row[4] is None else str(row[4]),
                primary_key_position=int(row[5] or 0),
            )
        )
    return tuple(columns)


def _sqlite_foreign_keys(connection: sqlite3.Connection, table_name: str) -> tuple[ForeignKeyMigration, ...]:
    grouped: dict[int, list[Sequence[Any]]] = {}
    for row in connection.execute(f"PRAGMA foreign_key_list({quote_identifier(table_name)})").fetchall():
        grouped.setdefault(int(row[0]), []).append(row)
    foreign_keys: list[ForeignKeyMigration] = []
    for rows in grouped.values():
        ordered = sorted(rows, key=lambda item: int(item[1]))
        target_tables = {str(item[2]) for item in ordered}
        on_updates = {str(item[5] or "NO ACTION").upper() for item in ordered}
        on_deletes = {str(item[6] or "NO ACTION").upper() for item in ordered}
        matches = {str(item[7] or "NONE").upper() for item in ordered}
        if len(target_tables) != 1 or len(on_updates) != 1 or len(on_deletes) != 1:
            raise StorageMigrationError(
                "SQLite 复合外键元数据不一致",
                engine="sqlite",
                details={"table": table_name},
            )
        on_update = next(iter(on_updates))
        on_delete = next(iter(on_deletes))
        if on_update not in {"NO ACTION", "RESTRICT"} or on_delete not in {"NO ACTION", "RESTRICT"}:
            raise StorageMigrationError(
                "SQLite 外键动作无法由 DuckDB 1.5.4 等价表达",
                engine="sqlite",
                details={
                    "table": table_name,
                    "targetTable": next(iter(target_tables)),
                    "onUpdate": on_update,
                    "onDelete": on_delete,
                },
            )
        if matches != {"NONE"} or any(item[3] is None or item[4] is None for item in ordered):
            raise StorageMigrationError(
                "SQLite 外键匹配合同无法由 DuckDB 等价表达",
                engine="sqlite",
                details={"table": table_name},
            )
        foreign_keys.append(
            ForeignKeyMigration(
                source_columns=tuple(str(item[3]) for item in ordered),
                target_table=next(iter(target_tables)),
                target_columns=tuple(str(item[4]) for item in ordered),
                on_update=on_update,
                on_delete=on_delete,
            )
        )
    return tuple(foreign_keys)


def _tables_in_dependency_order(
    table_names: Sequence[str],
    foreign_keys: dict[str, tuple[ForeignKeyMigration, ...]],
) -> list[str]:
    all_tables = set(table_names)
    dependencies = {
        table_name: {
            foreign_key.target_table
            for foreign_key in foreign_keys.get(table_name, ())
            if foreign_key.target_table != table_name
        }
        for table_name in table_names
    }
    missing = {
        dependency
        for values in dependencies.values()
        for dependency in values
        if dependency not in all_tables
    }
    if missing:
        raise StorageMigrationError(
            "SQLite 外键引用了迁移范围外的表",
            engine="sqlite",
            details={"tables": sorted(missing)},
        )
    ordered: list[str] = []
    pending = set(table_names)
    while pending:
        ready = sorted(table for table in pending if not (dependencies[table] & pending))
        if not ready:
            raise StorageMigrationError(
                "SQLite 外键依赖成环，DuckDB 迁移无法按完整约束建表",
                engine="sqlite",
                details={"tables": sorted(pending)},
            )
        ordered.extend(ready)
        pending.difference_update(ready)
    return ordered


def _sequence_name(table_name: str, column_name: str) -> str:
    digest = hashlib.sha256(f"{table_name}\x00{column_name}".encode("utf-8")).hexdigest()[:20]
    return f"abcd_seq_{digest}"


def _create_duckdb_table(
    source: sqlite3.Connection,
    target: Any,
    table_name: str,
    columns: tuple[ColumnMigration, ...],
    foreign_keys: tuple[ForeignKeyMigration, ...],
) -> None:
    primary_columns = sorted(
        (column for column in columns if column.primary_key_position),
        key=lambda item: item.primary_key_position,
    )
    generated_sequence: tuple[str, str] | None = None
    if len(primary_columns) == 1 and primary_columns[0].duckdb_type == "BIGINT":
        primary = primary_columns[0]
        maximum = source.execute(
            f"SELECT COALESCE(MAX({quote_identifier(primary.name)}), 0) FROM {quote_identifier(table_name)}"
        ).fetchone()[0]
        sequence_name = _sequence_name(table_name, primary.name)
        target.execute(f"CREATE SEQUENCE {quote_identifier(sequence_name)} START {max(1, int(maximum or 0) + 1)}")
        generated_sequence = (primary.name, sequence_name)
    definitions: list[str] = []
    for column in columns:
        parts = [quote_identifier(column.name), column.duckdb_type]
        if column.not_null or column.primary_key_position:
            parts.append("NOT NULL")
        if generated_sequence and generated_sequence[0] == column.name:
            escaped_sequence = generated_sequence[1].replace("'", "''")
            parts.append(f"DEFAULT nextval('{escaped_sequence}')")
        elif column.default_sql is not None:
            parts.append(f"DEFAULT {column.default_sql}")
        definitions.append(" ".join(parts))
    if primary_columns:
        definitions.append(
            "PRIMARY KEY (" + ", ".join(quote_identifier(column.name) for column in primary_columns) + ")"
        )
    for foreign_key in foreign_keys:
        definitions.append(
            "FOREIGN KEY ("
            + ", ".join(quote_identifier(column) for column in foreign_key.source_columns)
            + ") REFERENCES "
            + quote_identifier(foreign_key.target_table)
            + " ("
            + ", ".join(quote_identifier(column) for column in foreign_key.target_columns)
            + f") ON UPDATE {foreign_key.on_update} ON DELETE {foreign_key.on_delete}"
        )
    target.execute(f"CREATE TABLE {quote_identifier(table_name)} ({', '.join(definitions)})")


def _copy_table_rows(
    source: sqlite3.Connection,
    target: Any,
    table_name: str,
    columns: tuple[ColumnMigration, ...],
    *,
    batch_size: int,
) -> tuple[int, str]:
    names = [column.name for column in columns]
    primary_columns = sorted(
        (column for column in columns if column.primary_key_position),
        key=lambda item: item.primary_key_position,
    )
    order_sql = (
        ", ".join(quote_identifier(column.name) for column in primary_columns)
        if primary_columns
        else "rowid"
    )
    cursor = source.execute(
        f"SELECT {', '.join(quote_identifier(name) for name in names)} "
        f"FROM {quote_identifier(table_name)} ORDER BY {order_sql}"
    )
    insert_sql = (
        f"INSERT INTO {quote_identifier(table_name)} "
        f"({', '.join(quote_identifier(name) for name in names)}) "
        f"VALUES ({', '.join('?' for _ in names)})"
    )
    count = 0
    digest = hashlib.sha256()
    while rows := cursor.fetchmany(batch_size):
        for row in rows:
            _update_row_digest(digest, row)
        target.executemany(insert_sql, rows)
        count += len(rows)
    return count, digest.hexdigest()


def _create_duckdb_indexes(source: sqlite3.Connection, target: Any, table_name: str) -> None:
    for row in source.execute(f"PRAGMA index_list({quote_identifier(table_name)})").fetchall():
        index_name = str(row[1])
        unique = bool(row[2])
        origin = str(row[3] or "") if len(row) > 3 else ""
        partial = bool(row[4]) if len(row) > 4 else False
        if origin == "pk":
            continue
        if partial:
            raise StorageMigrationError(
                "SQLite partial index 尚未进入 DuckDB 迁移合同",
                engine="sqlite",
                details={"table": table_name, "index": index_name},
            )
        index_rows = source.execute(f"PRAGMA index_info({quote_identifier(index_name)})").fetchall()
        if not index_rows or any(int(item[1]) < 0 or item[2] is None for item in index_rows):
            raise StorageMigrationError(
                "SQLite 表达式索引尚未进入 DuckDB 迁移合同",
                engine="sqlite",
                details={"table": table_name, "index": index_name},
            )
        columns = [str(item[2]) for item in sorted(index_rows, key=lambda item: int(item[0]))]
        target.execute(
            f"CREATE {'UNIQUE ' if unique else ''}INDEX {quote_identifier(index_name)} "
            f"ON {quote_identifier(table_name)} ({', '.join(quote_identifier(column) for column in columns)})"
        )


def _duckdb_table_digest(connection: Any, table: TableMigration, *, batch_size: int) -> tuple[int, str]:
    primary_columns = sorted(
        (column for column in table.columns if column.primary_key_position),
        key=lambda item: item.primary_key_position,
    )
    order_sql = (
        ", ".join(quote_identifier(column.name) for column in primary_columns)
        if primary_columns
        else "rowid"
    )
    cursor = connection.execute(
        f"SELECT {', '.join(quote_identifier(column.name) for column in table.columns)} "
        f"FROM {quote_identifier(table.name)} ORDER BY {order_sql}"
    )
    digest = hashlib.sha256()
    count = 0
    while rows := cursor.fetchmany(batch_size):
        for row in rows:
            _update_row_digest(digest, row)
        count += len(rows)
    return count, digest.hexdigest()


def migrate_sqlite_database_to_duckdb(
    source_path: Path,
    target_path: Path,
    *,
    project_root: Path | None = None,
    batch_size: int = 10_000,
) -> dict[str, Any]:
    if batch_size < 1:
        raise ValueError("batch_size 必须大于 0")
    source = Path(source_path).resolve()
    target = Path(target_path).resolve()
    if source == target:
        raise StorageMigrationError("存储迁移目标不能覆盖来源数据库", engine="duckdb")
    if target.exists():
        raise StorageMigrationError("DuckDB 迁移目标已存在", engine="duckdb", details={"target": str(target)})
    SQLiteSnapshotAdapter().validate_database(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    duckdb = load_duckdb(project_root)
    tables: list[TableMigration] = []
    try:
        with closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True, timeout=30)) as source_connection:
            source_connection.row_factory = None
            table_names = _sqlite_tables(source_connection)
            foreign_keys_by_table = {
                table_name: _sqlite_foreign_keys(source_connection, table_name)
                for table_name in table_names
            }
            ordered_table_names = _tables_in_dependency_order(table_names, foreign_keys_by_table)
            target_connection = duckdb.connect(
                str(target),
                config=duckdb_restricted_connection_config(),
            )
            try:
                target_connection.execute("BEGIN TRANSACTION")
                for table_name in ordered_table_names:
                    columns = _sqlite_table_columns(source_connection, table_name)
                    foreign_keys = foreign_keys_by_table[table_name]
                    _create_duckdb_table(
                        source_connection,
                        target_connection,
                        table_name,
                        columns,
                        foreign_keys,
                    )
                    row_count, row_digest = _copy_table_rows(
                        source_connection,
                        target_connection,
                        table_name,
                        columns,
                        batch_size=batch_size,
                    )
                    _create_duckdb_indexes(source_connection, target_connection, table_name)
                    tables.append(TableMigration(table_name, columns, row_count, row_digest, foreign_keys))
                target_connection.execute("COMMIT")
                target_connection.execute("CHECKPOINT")
            except Exception:
                try:
                    target_connection.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                target_connection.close()
        validation = validate_sqlite_to_duckdb_migration(
            source,
            target,
            expected_tables=tables,
            project_root=project_root,
            batch_size=batch_size,
        )
        return {
            "schema": MIGRATION_SCHEMA,
            "sourceEngine": "sqlite",
            "targetEngine": "duckdb",
            "sourcePath": str(source),
            "targetPath": str(target),
            "tableCount": len(tables),
            "rowCount": sum(item.row_count for item in tables),
            "tables": [
                {
                    **asdict(table),
                    "columns": [asdict(column) for column in table.columns],
                    "foreign_keys": [asdict(foreign_key) for foreign_key in table.foreign_keys],
                }
                for table in tables
            ],
            "validation": validation,
        }
    except Exception as error:
        target.unlink(missing_ok=True)
        if isinstance(error, StorageMigrationError):
            raise
        raise StorageMigrationError(f"SQLite → DuckDB 迁移失败：{error}", engine="duckdb") from error


def validate_sqlite_to_duckdb_migration(
    source_path: Path,
    target_path: Path,
    *,
    expected_tables: Sequence[TableMigration] | None = None,
    project_root: Path | None = None,
    batch_size: int = 10_000,
) -> dict[str, Any]:
    source = Path(source_path).resolve()
    target = Path(target_path).resolve()
    SQLiteSnapshotAdapter().validate_database(source)
    target_info = DuckDBSnapshotAdapter(project_root=project_root).validate_database(target)
    duckdb = load_duckdb(project_root)
    with closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True, timeout=30)) as source_connection:
        tables = list(expected_tables or ())
        if not tables:
            for table_name in _sqlite_tables(source_connection):
                columns = _sqlite_table_columns(source_connection, table_name)
                foreign_keys = _sqlite_foreign_keys(source_connection, table_name)
                count, digest = _source_table_digest(source_connection, table_name, columns, batch_size=batch_size)
                tables.append(TableMigration(table_name, columns, count, digest, foreign_keys))
        target_connection = duckdb.connect(
            str(target),
            read_only=True,
            config=duckdb_restricted_connection_config(),
        )
        try:
            target_names = {
                str(row[0])
                for row in target_connection.execute(
                    "SELECT table_name FROM duckdb_tables() WHERE internal = false AND temporary = false"
                ).fetchall()
            }
            expected_names = {table.name for table in tables}
            if target_names != expected_names:
                raise StorageMigrationError(
                    "DuckDB 迁移后的表集合不一致",
                    engine="duckdb",
                    details={"expected": sorted(expected_names), "actual": sorted(target_names)},
                )
            verified_rows = 0
            for table in tables:
                actual_columns = [
                    str(row[1])
                    for row in target_connection.execute(f"PRAGMA table_info({quote_identifier(table.name)})").fetchall()
                ]
                expected_columns = [column.name for column in table.columns]
                if actual_columns != expected_columns:
                    raise StorageMigrationError(
                        "DuckDB 迁移后的字段顺序不一致",
                        engine="duckdb",
                        details={"table": table.name, "expected": expected_columns, "actual": actual_columns},
                    )
                actual_foreign_keys = {
                    (
                        tuple(str(value) for value in row[0]),
                        str(row[1]),
                        tuple(str(value) for value in row[2]),
                    )
                    for row in target_connection.execute(
                        """
                        SELECT constraint_column_names, referenced_table, referenced_column_names
                        FROM duckdb_constraints()
                        WHERE table_name = ? AND constraint_type = 'FOREIGN KEY'
                        """,
                        [table.name],
                    ).fetchall()
                }
                expected_foreign_keys = {
                    (
                        foreign_key.source_columns,
                        foreign_key.target_table,
                        foreign_key.target_columns,
                    )
                    for foreign_key in table.foreign_keys
                }
                if actual_foreign_keys != expected_foreign_keys:
                    raise StorageMigrationError(
                        "DuckDB 迁移后的外键集合不一致",
                        engine="duckdb",
                        details={
                            "table": table.name,
                            "expected": sorted(expected_foreign_keys),
                            "actual": sorted(actual_foreign_keys),
                        },
                    )
                count, digest = _duckdb_table_digest(target_connection, table, batch_size=batch_size)
                if count != table.row_count or digest != table.row_digest:
                    raise StorageMigrationError(
                        "DuckDB 迁移后的行摘要不一致",
                        engine="duckdb",
                        details={
                            "table": table.name,
                            "expectedRows": table.row_count,
                            "actualRows": count,
                            "expectedDigest": table.row_digest,
                            "actualDigest": digest,
                        },
                    )
                verified_rows += count
        finally:
            target_connection.close()
    return {
        "ok": True,
        "tableCount": len(tables),
        "rowCount": verified_rows,
        "targetSha256": target_info["sha256"],
        "targetSizeBytes": target_info["sizeBytes"],
    }


def _source_table_digest(
    connection: sqlite3.Connection,
    table_name: str,
    columns: tuple[ColumnMigration, ...],
    *,
    batch_size: int,
) -> tuple[int, str]:
    primary_columns = sorted(
        (column for column in columns if column.primary_key_position),
        key=lambda item: item.primary_key_position,
    )
    order_sql = (
        ", ".join(quote_identifier(column.name) for column in primary_columns)
        if primary_columns
        else "rowid"
    )
    cursor = connection.execute(
        f"SELECT {', '.join(quote_identifier(column.name) for column in columns)} "
        f"FROM {quote_identifier(table_name)} ORDER BY {order_sql}"
    )
    digest = hashlib.sha256()
    count = 0
    while rows := cursor.fetchmany(batch_size):
        for row in rows:
            _update_row_digest(digest, row)
        count += len(rows)
    return count, digest.hexdigest()


def migration_artifact_relative_path(project_root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError as error:
        raise StorageMigrationError(
            "存储迁移工件不在当前项目目录内",
            engine="duckdb",
            details={"path": str(path)},
        ) from error


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_workspace_migration_manifest(
    project_root: Path,
    default_db_path: Path,
    manifest_path: Path,
    *,
    user_workspace_key: str,
    workspace_key: str,
) -> tuple[dict[str, Any], Path, Path, str]:
    project = Path(project_root).resolve()
    path = Path(manifest_path).resolve()
    if (
        path.name != MIGRATION_MANIFEST_NAME
        or not path.is_file()
        or path_is_symlink_or_junction(path)
        or path_is_symlink_or_junction(path.parent)
    ):
        raise StorageMigrationError("DuckDB 迁移清单不存在或路径不受信任", engine="duckdb")
    try:
        content = path.read_bytes()
        manifest = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StorageMigrationError("DuckDB 迁移清单无法读取", engine="duckdb") from error
    if not isinstance(manifest, dict) or manifest.get("schema") != MIGRATION_SCHEMA:
        raise StorageMigrationError("DuckDB 迁移清单版本无效", engine="duckdb")
    if (
        manifest.get("userWorkspaceKey") != user_workspace_key
        or manifest.get("workspaceKey") != workspace_key
    ):
        raise StorageMigrationError("DuckDB 迁移清单作用域不一致", engine="duckdb")
    source = (project / str(manifest.get("sourcePath") or "")).resolve()
    candidate = (project / str(manifest.get("candidatePath") or "")).resolve()
    if candidate.parent != path.parent or candidate.name != "workspace.duckdb":
        raise StorageMigrationError("DuckDB 候选路径与迁移清单不一致", engine="duckdb")
    allowed_root = workspaces_root(project)
    if source != Path(default_db_path).resolve() and allowed_root not in source.parents:
        raise StorageMigrationError("SQLite 迁移来源路径越界", engine="sqlite")
    if allowed_root not in candidate.parents:
        raise StorageMigrationError("DuckDB 候选路径越界", engine="duckdb")
    if path_is_symlink_or_junction(source) or path_is_symlink_or_junction(candidate) or path_is_symlink_or_junction(candidate.parent):
        raise StorageMigrationError("存储迁移数据库或沙盒目录不能是链接", engine="duckdb")
    manifest_digest = hashlib.sha256(content).hexdigest()
    if str(manifest.get("manifestSha256") or manifest_digest) != manifest_digest:
        raise StorageMigrationError("DuckDB 迁移清单摘要不一致", engine="duckdb")
    return manifest, source, candidate, manifest_digest


def prepare_duckdb_migration_candidate(
    project: Path,
    default_db_path: Path,
    source: Path,
    *,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    """Stage and verify the candidate for the caller’s locked SQLite source."""
    workspace_directory = (
        workspaces_root(project) / user_workspace_key / workspace_key
        if source == Path(default_db_path).resolve()
        else source.parent
    )
    if path_is_symlink_or_junction(workspace_directory) or (
        workspace_directory.exists() and not workspace_directory.is_dir()
    ):
        raise StorageMigrationError("DuckDB 迁移沙盒目录不安全", engine="duckdb")
    workspace_directory.mkdir(parents=True, exist_ok=True)
    candidate = workspace_directory / "workspace.duckdb"
    manifest = workspace_directory / MIGRATION_MANIFEST_NAME
    if candidate.exists() or manifest.exists():
        raise StorageMigrationError(
            "DuckDB 迁移候选或清单已存在；请先激活、回滚或显式清理旧候选",
            engine="duckdb",
            details={"candidatePath": str(candidate), "manifestPath": str(manifest)},
        )
    temporary = workspace_directory / f".workspace.{uuid.uuid4().hex[:8]}.migration.duckdb"
    baseline = workspace_directory / f".workspace.{uuid.uuid4().hex[:8]}.migration-baseline.duckdb"
    source_info = SQLiteSnapshotAdapter().validate_database(source)
    published = False
    try:
        result = migrate_sqlite_database_to_duckdb(source, temporary, project_root=project)
        raw_candidate_info = DuckDBSnapshotAdapter(project_root=project).validate_database(temporary)
        if str((result.get("validation") or {}).get("targetSha256") or "") != raw_candidate_info["sha256"]:
            raise StorageMigrationError(
                "SQLite 物理迁移回执未绑定启动前 DuckDB 基线",
                engine="duckdb",
            )
        baseline_info = DuckDBSnapshotAdapter(project_root=project).restore_copy(
            temporary,
            baseline,
        )
        if baseline_info["sha256"] != raw_candidate_info["sha256"]:
            raise StorageMigrationError("DuckDB 启动前产品验证基线复制不一致", engine="duckdb")
        startup_schema_validation = _run_candidate_workspace_startup_schema_migrations(
            temporary,
            project_root=project,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        )
        current_source_info = SQLiteSnapshotAdapter().validate_database(source)
        if current_source_info["sha256"] != source_info["sha256"]:
            raise StorageMigrationError("SQLite 来源在迁移期间发生变化", engine="sqlite")
        temporary_info = DuckDBSnapshotAdapter(project_root=project).validate_database(temporary)
        bound_startup_schema = _bind_candidate_startup_schema_validation(
            startup_schema_validation,
            str(temporary_info["sha256"]),
        )
        product_validation = validate_workspace_product_equivalence(
            baseline,
            temporary,
            project_root=project,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            source_sha256=str(source_info["sha256"]),
            baseline_sha256=str(baseline_info["sha256"]),
            startup_schema_validation=bound_startup_schema,
        )
        current_source_info = SQLiteSnapshotAdapter().validate_database(source)
        current_temporary_info = DuckDBSnapshotAdapter(project_root=project).validate_database(temporary)
        if current_source_info["sha256"] != source_info["sha256"]:
            raise StorageMigrationError("SQLite 来源在产品级验证期间发生变化", engine="sqlite")
        if current_temporary_info["sha256"] != temporary_info["sha256"]:
            raise StorageMigrationError("DuckDB 候选在产品级验证期间发生变化", engine="duckdb")
        temporary.replace(candidate)
        published = True
        candidate_info = DuckDBSnapshotAdapter(project_root=project).validate_database(candidate)
        if candidate_info["sha256"] != temporary_info["sha256"]:
            raise StorageMigrationError("DuckDB 候选发布期间发生变化", engine="duckdb")
        payload = {
            "schema": MIGRATION_SCHEMA,
            "userWorkspaceKey": user_workspace_key,
            "workspaceKey": workspace_key,
            "sourceEngine": "sqlite",
            "targetEngine": "duckdb",
            "sourcePath": migration_artifact_relative_path(project, source),
            "candidatePath": migration_artifact_relative_path(project, candidate),
            "sourceSha256": source_info["sha256"],
            "candidateSha256": candidate_info["sha256"],
            "validation": result["validation"],
            "productValidation": product_validation,
        }
        _write_json_atomic(manifest, payload)
        manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        return {
            **payload,
            "activationKey": manifest_digest,
            "manifestPath": migration_artifact_relative_path(project, manifest),
        }
    except Exception:
        temporary.unlink(missing_ok=True)
        if published and not manifest.exists():
            candidate.unlink(missing_ok=True)
        raise
    finally:
        baseline.unlink(missing_ok=True)


@dataclass(frozen=True)
class ValidatedWorkspaceStorageSwitch:
    user_workspace_key: str
    workspace_key: str
    expected_engine: str
    expected_database_path: str
    target_engine: str
    target_database_path: str
    activation_key: str
    manifest_path: str
    source_sha256: str
    candidate_sha256: str
    product_validation: dict[str, Any]
    state: str


def validate_workspace_storage_switch(
    project_root: Path,
    default_db_path: Path,
    payload: dict[str, Any],
    *,
    rollback: bool,
) -> ValidatedWorkspaceStorageSwitch:
    """Verify the artifacts before the registry publishes the storage identity."""
    project = Path(project_root).resolve()
    user_key = str(payload.get("userWorkspaceKey") or "").strip().lower()
    workspace_key = str(payload.get("workspaceKey") or "").strip().lower()
    manifest_relative = str(payload.get("manifestPath") or "").strip()
    manifest, source, candidate, manifest_digest = load_workspace_migration_manifest(
        project,
        default_db_path,
        project / manifest_relative,
        user_workspace_key=user_key,
        workspace_key=workspace_key,
    )
    if payload.get("activationKey") != manifest_digest:
        raise StorageMigrationError("存储切换 activationKey 与迁移清单不一致", engine="duckdb")
    source_info = SQLiteSnapshotAdapter().validate_database(source)
    candidate_info = DuckDBSnapshotAdapter(project_root=project).validate_database(candidate)
    if source_info["sha256"] != manifest.get("sourceSha256"):
        raise StorageMigrationError("SQLite 回滚锚点已变化", engine="sqlite")
    if candidate_info["sha256"] != manifest.get("candidateSha256"):
        raise StorageMigrationError(
            "DuckDB 自迁移后已有写入或文件变化，拒绝无损回滚/激活",
            engine="duckdb",
        )
    product_validation = (
        dict(manifest.get("productValidation") or {})
        if rollback
        else _validate_bound_product_receipt(
            manifest,
            source_sha256=source_info["sha256"],
            baseline_sha256=str((manifest.get("validation") or {}).get("targetSha256") or ""),
            candidate_sha256=candidate_info["sha256"],
        )
    )
    startup_schema = product_validation.get("startupSchema")
    if not isinstance(startup_schema, dict):
        # Legacy candidates were byte-for-byte schema copies, so re-run their
        # physical cross-engine comparison.  Current candidates deliberately run
        # writable startup migrators before publication; those may add or upgrade
        # operational tables.  Their exact post-migration file is instead bound
        # by the candidate hash and the validated startup/product receipts above.
        validate_sqlite_to_duckdb_migration(source, candidate, project_root=project)
    if rollback:
        expected_engine, target_engine = "duckdb", "sqlite"
        expected_path, target_path = candidate, source
        state = "rolledBack"
    else:
        expected_engine, target_engine = "sqlite", "duckdb"
        expected_path, target_path = source, candidate
        state = "active"
    return ValidatedWorkspaceStorageSwitch(
        user_workspace_key=user_key,
        workspace_key=workspace_key,
        expected_engine=expected_engine,
        expected_database_path=migration_artifact_relative_path(project, expected_path),
        target_engine=target_engine,
        target_database_path=migration_artifact_relative_path(project, target_path),
        activation_key=manifest_digest,
        manifest_path=manifest_relative,
        source_sha256=source_info["sha256"],
        candidate_sha256=candidate_info["sha256"],
        product_validation=product_validation,
        state=state,
    )

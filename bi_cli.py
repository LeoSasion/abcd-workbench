import argparse
import getpass
import base64
import hashlib
import json
import re
import sqlite3
import sys
import time
import uuid
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime
from functools import cache, partial
from pathlib import Path
from typing import Any, Callable

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from stored_json import decode_json_or_default, decode_stored_json
from sqlite_helpers import next_sort, quote_identifier, row_to_dict, table_columns, table_data_columns, table_count, table_exists
from connector_sync import (
    CONNECTOR_TABLE,
    FILE_CONNECTOR_TYPE,
    VALID_CONNECTOR_STATUSES,
    VALID_CONNECTOR_TYPES,
    ConnectorCapabilityError,
    assert_connector_save_allowed,
    delete_connector_settings,
    connector_sync_result_for_request,
    complete_connector_sync_postprocess,
    ensure_connector_table,
    prepare_connector_sync,
    read_connector_catalog,
    read_connector_delete_key,
    read_connector_edit_metadata,
    sync_connector as run_connector_sync,
    upsert_connector_settings,
    validate_connector_metadata,
)
from bi_metadata import (
    DEFAULT_USER_PREFERENCES,
    add_metric_definition,
    ensure_ai_metadata_tables,
    ensure_asset_metadata_columns,
    ensure_user_preferences_table,
    infer_metric_definitions,
    infer_table_semantics,
    list_metrics,
    read_metric,
    list_semantics,
    load_llm_private_config,
    load_llm_status,
    load_navigation,
    load_table_views,
    list_theme_palettes,
    insert_table_view,
    next_table_view_sort,
    read_latest_table_field_config_row,
    read_table_field_config_rows,
    read_table_view_module_row,
    normalize_asset_origin,
    plan_recommended_index,
    public_llm_status,
    prune_inferred_metric_definitions,
    prune_stale_ai_metadata,
    recommend_indexes,
    recommend_relationships,
    save_inferred_metric_definitions,
    save_llm_config,
    upsert_table_field_configs,
    upsert_semantics,
    validate_ai_metadata,
)
from calculated_fields import (
    CalculatedFieldDisableError,
    analysis_field_names,
    list_calculated_fields,
    read_calculated_field,
    upsert_expression_calculated_field,
)
from export_dashboard_data import build_payload, write_payload_files
from field_equivalence_store import definitions_changed
from formula_engine import FormulaError, parse_and_validate_formula
from import_dashboard_data import (
    ImportValidationError,
    read_import_policy_row,
    replace_schema_plan_revision,
    table_import_revision,
)
from import_job_runtime import (
    ImportRuntimeConflict,
    ImportRuntimeError,
    commit_synchronous_import_job,
    complete_synchronous_import_postprocess,
    fail_synchronous_import_job,
    get_upload as get_persistent_import_upload,
    get_import_job as get_persistent_import_job,
    import_job_preview_is_expired,
    import_job_replace_schema_audit_details,
    import_job_replace_schema_change,
    mark_import_job_preview_expired,
    mark_import_job_replace_schema_confirmed,
    prepare_synchronous_import_job,
    update_import_job as update_persistent_import_job,
)
from relationship_tools import (
    VALID_PRE_AGGREGATIONS,
    VALID_RELATION_AGGREGATIONS,
    VALID_RELATION_JOIN_TYPES,
    build_relationship_preview,
    build_relationship_query,
    decode_stored_relationship_fields,
    delete_relationship,
    ensure_relationship_table,
    read_relationship_validation_rows,
    load_relationship,
    load_relationships,
    normalize_pre_aggregation,
    normalize_relation_filters,
    parse_relationship_field_ref,
    persist_relationship,
    relationship_contract_error,
    relationship_key_exists,
    relationship_table_keys,
    relationship_signature,
)
from table_query_tools import build_table_query as build_generic_table_query
from table_query_tools import normalize_filter_operator as normalize_table_filter_operator
from table_query_tools import queryable_analysis_field_names
from portable_config import (
    CONFIG_SCHEMA_VERSION,
    CONFIG_TABLES,
    InvalidConfigPayload,
    MissingConfigTableError,
    export_config_tables,
    prepare_config_schema,
    restore_config_tables,
    validated_config_tables,
)
from web_agent.context import activate_web_agent_context
from semantic_units import require_formula_units
from settings_registry import load_settings_state, save_setting_overrides, setting_overrides_intent_digest
from chart_capabilities import load_chart_capabilities, validate_chart_request
from product_hardening import (
    AUDIT_EVENT_TABLE,
    AuditEventSpec,
    AuditRequestConflict,
    AuditedMutationResult,
    commit_audited_global_llm_config,
    dashboard_version_restore_receipt,
    list_audit_events,
    list_control_plane_audit_events,
    list_dashboard_versions,
    list_relationship_validation_history,
    public_audit_receipt,
    record_dashboard_version,
    restore_dashboard_version,
    run_audited_dashboard_restore,
    run_control_plane_audited_mutation,
    run_audited_mutation,
    system_event_summary,
)
from workspace_paths import credential_database_path, path_is_symlink_or_junction
from workspace_service_probe import (
    ABCD_WEB_SERVICE_CONNECTION_REFUSED,
    ABCD_WEB_SERVICE_CURRENT_REPOSITORY,
    ABCD_WEB_SERVICE_FOREIGN_REPOSITORY,
    probe_abcd_web_service as probe_workspace_service,
)
from workspace_control_store import (
    CLI_WORKSPACE_LIFECYCLE_ACTIONS,
    CLI_WORKSPACE_LIFECYCLE_TERMINAL_STATUSES,
    WorkspaceMutationError,
    cli_workspace_lifecycle_request,
    enqueue_cli_workspace_lifecycle_request,
)
from workspace_registry import (
    DEFAULT_USER_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_KEY,
    create_user_workspace as create_registered_user_workspace,
    create_workspace as create_registered_workspace,
    delete_workspace as delete_registered_workspace,
    find_user_workspace,
    find_workspace,
    load_workspace_registry,
    load_workspace_settings_state,
    list_user_workspaces,
    list_user_workspace_members,
    list_workspace_mutation_audit_events,
    list_workspaces,
    require_workspace_delete_confirmation,
    resolve_workspace_storage_path,
    rename_user_workspace,
    rename_workspace,
    set_workspace_status,
    set_user_workspace_status,
    set_user_workspace_member,
    user_workspace_password_required,
    user_workspace_operation_lifecycle,
    verify_user_workspace_password,
    workspace_mutation_intent_for_request,
    verify_workspace_snapshot,
)
from storage_engine import StorageEngineError, WorkspaceStorageDescriptor, sha256_file, workspace_store
from workspace_database import WorkspaceDatabaseConnection, connect_workspace_database
from workspace_snapshot_lifecycle import WorkspaceSnapshotError, workspace_dangerous_operation_lifecycle
from workspace_snapshot import (
    automatic_snapshot_request_key,
    create_workspace_snapshot,
    list_workspace_snapshots,
)
from workspace_operation_lock import workspace_operation_lifecycle
from llm_service import test_llm_connection
from llm_config_registry import (
    DEEPSEEK_API_KEY_ENV_NAMES,
    DEEPSEEK_MODEL_IDS,
    DEFAULT_DEEPSEEK_MODEL,
    GlobalLlmConfigChanged,
    LEGACY_DEEPSEEK_MATCH_MODEL,
    build_global_llm_candidate,
    connection_uses_global_llm_config,
    initialize_global_llm_config,
    load_global_llm_private_config,
    model_id_for_variant,
)
from llm_client import DEEPSEEK_BASE_URL, DEEPSEEK_PROVIDER, DEFAULT_DEEPSEEK_REASONING_EFFORT
from llm_client import test_connection as test_llm_config_candidate
from operation_handlers import build_operation_handler_registry
from operation_runtime import OperationScheduler, OperationTimedOut, ProcessBackend, TaskSpec
from web_agent.operation_handlers import (
    build_web_agent_operation_context_digest,
    load_web_agent_operation_context,
)
from system_status_service import build_system_status
from dashboard_schema import (
    can_delete_dashboard,
    dashboard_exists,
    delete_dashboard_and_widgets,
    ensure_dashboard_tables,
    rolling_filter_value,
    insert_dashboard_config,
    insert_dashboard_widget,
    insert_dashboard_widgets,
    read_dashboard_catalog,
    read_dashboard_config_catalog_rows,
    read_dashboard_config_row,
    read_dashboard_snapshot_widget_rows,
    read_dashboard_widget_catalog_rows,
    read_dashboard_widget_row,
    update_dashboard_config_json,
    upsert_dashboard_config,
)
from source_lifecycle import (
    SourceLifecycleError,
    assert_source_not_system_reference,
    delete_table_source,
    read_source_delete_audit_replay,
)

from analysis_matching import (
    configured_field_types,
    infer_table_field_roles,
    is_business_dimension_id,
    is_date_like_column,
    is_identifier_column,
)
from dashboard_widget_catalog import (
    apply_relationship_widget_link_plan,
    build_relationship_widget_link_plan,
    calculated_field_disable_references,
    existing_dashboard_widgets,
    find_relationship_widget_usage,
    find_relationship_widget_usage_by_key,
    find_semantic_duplicate_widgets,
    widget_semantic_fingerprint,
)
from workspace_schema import (
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    IMPORT_POLICY_TABLE,
    NAV_TABLE,
    RELATION_TABLE,
    TABLE_FIELD_TABLE,
    TABLE_VIEW_TABLE,
)


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "financial_reports.sqlite"



VALID_TABLE_KEY = re.compile(r"^table_\d+$")
VALID_AGGREGATIONS = {"count", "count-distinct", "sum", "avg", "min", "max"}
VALID_FILTER_OPERATORS = {
    "=", "equals", "!=", "notEquals", "not-equals", "contains", "in",
    "gt", "gte", "lt", "lte", "between", "empty", "notEmpty", "not-empty",
}
CHART_CAPABILITY_REGISTRY = load_chart_capabilities()
VALID_WIDGET_TYPES = {
    str(item.get("type") or "")
    for item in CHART_CAPABILITY_REGISTRY.get("capabilities") or []
    if isinstance(item, dict)
    and item.get("type")
    and not (isinstance(item.get("constraints"), dict) and item["constraints"].get("savedViewOnly") is True)
}
VALID_RELATIONSHIP_WIDGET_TYPES = {
    str(item.get("type") or "")
    for item in CHART_CAPABILITY_REGISTRY.get("capabilities") or []
    if isinstance(item, dict)
    and isinstance(item.get("constraints"), dict)
    and item["constraints"].get("supportsRelationship") is True
}
VALID_WIDGET_AGGREGATIONS = {"count", "count-distinct", "sum", "avg", "max", "min"}
VALID_TIME_GRAINS = {"day", "month", "quarter", "year"}
DASHBOARD_FILTER_OPERATORS = {"contains", "equals", "in", "between", "notEquals", "gt", "gte", "lt", "lte", "empty", "notEmpty"}
VALID_COLOR_PALETTES = {"default", "fresh", "warm", "contrast", "mono"}
VALID_BAR_ORIENTATIONS = {"vertical", "horizontal"}
VALID_PIE_SHAPES = {"donut", "pie"}
VALID_SORT_BY = {"metric", "dimension"}
VALID_RANKING_MODES = {"standard", "ranked"}
VALID_CONNECTOR_IMPORT_MODES = {"auto", "create", "merge", "append", "replace"}
RELATIONSHIP_AGGREGATION_LABELS = {
    "count": "记录数",
    "count-distinct": "去重数",
    "sum": "合计",
    "avg": "平均值",
    "min": "最小值",
    "max": "最大值",
    "match-rate": "匹配率",
}


class CliError(Exception):
    pass


def probe_abcd_web_service(*, timeout_seconds: float = 0.5) -> tuple[str, str]:
    return probe_workspace_service(ROOT, timeout_seconds=timeout_seconds)


def abcd_web_service_active(*, timeout_seconds: float = 0.5) -> bool:
    state, _detail = probe_abcd_web_service(timeout_seconds=timeout_seconds)
    return state == ABCD_WEB_SERVICE_CURRENT_REPOSITORY


def require_web_workspace_lifecycle_when_active() -> None:
    state, detail = probe_abcd_web_service()
    if state == ABCD_WEB_SERVICE_CURRENT_REPOSITORY:
        raise CliError(
            "检测到本仓库的 8765 Web 服务正在运行；为避免跨进程工作区竞态，请改用 Web 执行工作区生命周期操作。"
        )
    if state in {ABCD_WEB_SERVICE_CONNECTION_REFUSED, ABCD_WEB_SERVICE_FOREIGN_REPOSITORY}:
        return
    raise CliError(
        f"无法可靠确认 8765 Web 服务状态（{detail}）；为避免跨进程工作区竞态，已拒绝 CLI 生命周期写入。"
    )


def wait_for_service_owned_workspace_lifecycle(
    *,
    action: str,
    request_key: str,
    user_workspace_key: str,
    workspace_key: str | None,
    payload: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    queued, replayed = enqueue_cli_workspace_lifecycle_request(
        ROOT,
        request_key=request_key,
        action=action,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        payload=payload,
        actor="local-owner",
        role="owner",
    )
    deadline = time.monotonic() + max(1.0, float(timeout_seconds))
    current = queued
    while current.get("status") not in CLI_WORKSPACE_LIFECYCLE_TERMINAL_STATUSES:
        if time.monotonic() >= deadline:
            raise CliError(
                "服务已受理工作区生命周期请求，但等待终态超时；"
                f"请保留并使用同一 requestKey 重试：{request_key}"
            )
        time.sleep(0.25)
        current = cli_workspace_lifecycle_request(ROOT, request_key) or current
    if current.get("status") == "succeeded":
        result = current.get("result") if isinstance(current.get("result"), dict) else {}
        return {
            **result,
            "broker": {
                "executionOwner": "web-service",
                "queued": True,
                "replayed": replayed,
                "status": "succeeded",
            },
        }
    error = current.get("error") if isinstance(current.get("error"), dict) else {}
    code = str(error.get("code") or "CLI_WORKSPACE_LIFECYCLE_FAILED")
    message = str(error.get("message") or "工作区生命周期请求执行失败")
    if current.get("status") == "pending_repair":
        message += f"；请修复后使用同一 requestKey 重试：{request_key}"
    raise CliError(f"[{code}] {message}")


def load_import_tools():
    try:
        from import_dashboard_data import (
            ImportValidationError,
            assert_generic_import_target_writable,
            delete_import_job,
            get_import_job_log,
            list_import_jobs,
            record_failed_import_job,
            save_import_policy,
        )
    except ModuleNotFoundError as error:
        if error.name == "openpyxl":
            raise CliError("兼容读取 XLSX/XLSM 需要 openpyxl。请使用项目依赖环境或安装 openpyxl。") from error
        raise
    return {
        "ImportValidationError": ImportValidationError,
        "assert_generic_import_target_writable": assert_generic_import_target_writable,
        "delete_import_job": delete_import_job,
        "get_import_job_log": get_import_job_log,
        "list_import_jobs": list_import_jobs,
        "record_failed_import_job": record_failed_import_job,
        "save_import_policy": save_import_policy,
    }


def cli_workspace_storage_descriptor(db_path: Path) -> WorkspaceStorageDescriptor:
    path = Path(db_path).expanduser().resolve()
    registered_workspace = _registered_workspace_for_database_path(path)
    if registered_workspace is not None:
        engine = str(registered_workspace.get("storageEngine") or "").strip().lower()
        if engine != "duckdb":
            raise CliError(
                "已注册工作区必须显式使用 DuckDB；"
                f"当前 storageEngine={engine or '缺失'}，请先由 CodingAgent 完成离线迁移"
            )
        user_workspace_key = str(registered_workspace.get("userWorkspaceKey") or "").strip()
        workspace_key = str(registered_workspace.get("key") or "").strip()
        if not user_workspace_key or not workspace_key:
            raise CliError("已注册工作区缺少 userWorkspaceKey/workspaceKey 作用域，拒绝打开业务库")
        return WorkspaceStorageDescriptor(
            engine=engine,
            database_path=path,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        )
    if path.suffix.lower() != ".duckdb":
        raise CliError("自定义 --db 只接受开发者控制的 tmp/ DuckDB 副本（文件名必须以 .duckdb 结尾）")
    return WorkspaceStorageDescriptor(
        engine="duckdb",
        database_path=path,
        user_workspace_key="local-db",
        workspace_key=cli_local_database_key(path),
    )


def open_connection(db_path: Path) -> WorkspaceDatabaseConnection:
    if not db_path.exists():
        raise CliError(f"未找到数据库：{db_path}")
    return connect_workspace_database(
        cli_workspace_storage_descriptor(db_path),
        purpose="query",
        project_root=ROOT,
    )


def cli_audit_request_key(args: argparse.Namespace, prefix: str) -> str:
    supplied = str(
        getattr(args, "request_key", "")
        or getattr(args, "request_id", "")
        or ""
    ).strip()
    return supplied or f"{prefix}-{uuid.uuid4().hex}"


def cli_intent_digest(value: Any) -> str:
    return sha256_compact_sorted_json(value, default=str)


def cli_request_derived_key(request_key: str, prefix: str, *, digest_length: int = 12) -> str:
    """Derive retry-stable resource keys from the caller's audit request key."""
    digest = uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:digest_length]
    return f"{prefix}{digest}"


def cli_audited_mutation(
    args: argparse.Namespace,
    connection: sqlite3.Connection,
    *,
    request_prefix: str,
    object_type: str,
    object_key: str,
    action: str,
    details: dict[str, Any],
    mutation: Callable[[sqlite3.Connection], Any],
    request_key: str = "",
    event_key: str = "",
    audit_runner: Callable[
        [sqlite3.Connection, AuditEventSpec, Callable[[sqlite3.Connection], Any]],
        AuditedMutationResult[Any],
    ] | None = None,
    version_dashboard_key: str | tuple[str, ...] | Callable[[Any], str] = (),
) -> Any:
    user_workspace_key, workspace_key, _ = cli_current_audit_scope(args)
    audit_spec = AuditEventSpec(
        event_key=event_key or f"audit-{uuid.uuid4().hex}",
        request_key=request_key or cli_audit_request_key(args, request_prefix),
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        actor="local-owner",
        role="owner",
        source="cli",
        object_type=object_type,
        object_key=object_key,
        action=action,
        details=details,
    )

    def apply(target: sqlite3.Connection) -> Any:
        result = mutation(target)
        # Bind the persisted snapshot to the same transaction as the write and
        # its audit. Replayed requests never invoke this callback.
        keys = version_dashboard_key(result) if callable(version_dashboard_key) else version_dashboard_key
        for key in (keys,) if isinstance(keys, str) else keys:
            if not key:
                continue
            record_dashboard_version(
                target, key, source="cli", actor=audit_spec.actor,
                action_log_key=audit_spec.request_key, summary="CLI 更新看板",
            )
        return result

    try:
        outcome = (audit_runner or run_audited_mutation)(connection, audit_spec, apply)
        connection.commit()
        return outcome
    except AuditRequestConflict as error:
        raise CliError(str(error)) from error


def cli_local_database_key(db_path: Path) -> str:
    return f"local-{uuid.uuid5(uuid.NAMESPACE_URL, str(db_path.resolve())).hex[:16]}"


def cli_current_audit_scope(args: argparse.Namespace) -> tuple[str, str, bool]:
    workspace = getattr(args, "workspace_info", None)
    if isinstance(workspace, dict):
        user_workspace_key = str(workspace.get("userWorkspaceKey") or "").strip()
        workspace_key = str(workspace.get("key") or "").strip()
        if user_workspace_key and workspace_key:
            return user_workspace_key, workspace_key, True
        raise CliError("当前注册工作区缺少 userWorkspaceKey/workspaceKey")
    return "local-db", cli_local_database_key(args.db), False


def cli_registered_workspace_scope(args: argparse.Namespace) -> tuple[str, str]:
    user_workspace_key, workspace_key, registered = cli_current_audit_scope(args)
    if not registered:
        raise CliError(
            "preferences 只写入已注册工作区的层级设置；自定义 --db 不再写旧沙盒偏好，请改用 --workspace"
        )
    return user_workspace_key, workspace_key


def _cli_local_recovery_backup(
    args: argparse.Namespace,
    *,
    request_key: str,
    reason: str,
    label: str,
) -> dict[str, Any]:
    descriptor = cli_workspace_storage_descriptor(args.db)
    if descriptor.engine != "duckdb":
        raise CliError("CLI 本地恢复备份只支持 DuckDB 业务库")
    snapshot_adapter = workspace_store(descriptor, project_root=ROOT).snapshot_adapter()
    token = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"{args.db.resolve()}|{request_key}|{reason}",
    ).hex[:16]
    backup_path = args.db.with_suffix(args.db.suffix + f".bak_cli_{token}")
    manifest_path = backup_path.with_suffix(backup_path.suffix + ".manifest.json")
    if not backup_path.exists():
        temporary_path = backup_path.with_suffix(backup_path.suffix + ".tmp")
        temporary_path.unlink(missing_ok=True)
        try:
            try:
                copied_database = snapshot_adapter.create_consistent_copy(args.db, temporary_path)
            except StorageEngineError as error:
                raise CliError(f"CLI 本地恢复备份创建失败：{error}") from error
            if str(copied_database.get("engine") or "") != "duckdb":
                raise CliError("CLI 本地恢复备份引擎校验失败")
            temporary_path.replace(backup_path)
        finally:
            temporary_path.unlink(missing_ok=True)
        try:
            database_validation = snapshot_adapter.validate_database(backup_path)
        except StorageEngineError as error:
            raise CliError(f"CLI 本地恢复备份完整性检查失败：{error}") from error
        manifest = {
            "snapshotKey": f"local-backup-{token}",
            "status": "ready",
            "label": label,
            "reason": reason,
            "requestKey": request_key,
            "scope": {
                "userWorkspaceKey": "local-db",
                "workspaceKey": cli_local_database_key(args.db),
                "workspaceName": args.db.name,
            },
            "database": {
                "engine": "duckdb",
                "relativePath": backup_path.name,
                "sizeBytes": int(database_validation["sizeBytes"]),
                "sha256": str(database_validation["sha256"]),
                "tableCount": int(database_validation["tableCount"]),
                "integrityCheck": "readable",
            },
            "createdBy": {"actor": "local-owner", "role": "owner", "source": "cli"},
            "createdAt": datetime.now().isoformat(timespec="seconds"),
            "localBackupPath": str(backup_path),
        }
        manifest_text = compact_sorted_json(manifest)
        manifest_path.write_text(manifest_text + "\n", encoding="utf-8")
    else:
        if not manifest_path.is_file():
            raise CliError("CLI 本地恢复备份缺少清单，拒绝继续危险操作")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise CliError("CLI 本地恢复备份清单无效，拒绝继续危险操作") from error
        database = manifest.get("database") if isinstance(manifest, dict) else None
        if (
            not isinstance(database, dict)
            or database.get("engine") != "duckdb"
            or manifest.get("requestKey") != request_key
            or manifest.get("reason") != reason
            or database.get("sizeBytes") != backup_path.stat().st_size
            or database.get("sha256") != sha256_file(backup_path)
        ):
            raise CliError("CLI 本地恢复备份与请求或摘要不一致，拒绝继续危险操作")
        try:
            database_validation = snapshot_adapter.validate_database(backup_path)
        except StorageEngineError as error:
            raise CliError(f"CLI 本地恢复备份完整性检查失败：{error}") from error
        if (
            str(database_validation.get("engine") or "") != "duckdb"
            or database_validation.get("sizeBytes") != database.get("sizeBytes")
            or str(database_validation.get("sha256") or "") != str(database["sha256"])
            or database_validation.get("tableCount") != database.get("tableCount")
        ):
            raise CliError("CLI 本地恢复备份完整性检查失败")
    manifest_digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    database = manifest["database"]
    return {
        **manifest,
        "manifestSha256": manifest_digest,
        "sizeBytes": int(database["sizeBytes"]),
        "sha256": str(database["sha256"]),
    }


def cli_recovery_snapshot(
    args: argparse.Namespace,
    *,
    request_key: str,
    reason: str,
    label: str,
) -> dict[str, Any]:
    user_workspace_key, workspace_key, registered = cli_current_audit_scope(args)
    if not registered:
        return _cli_local_recovery_backup(
            args,
            request_key=request_key,
            reason=reason,
            label=label,
        )
    return _create_registered_recovery_snapshot(
        user_workspace_key,
        workspace_key,
        request_key=request_key,
        reason=reason,
        label=label,
    )


def _create_registered_recovery_snapshot(
    user_workspace_key: str,
    workspace_key: str,
    *,
    request_key: str,
    reason: str,
    label: str,
) -> dict[str, Any]:
    snapshot_request_key = automatic_snapshot_request_key(request_key, reason)
    try:
        return create_workspace_snapshot(
            ROOT,
            DB_PATH,
            user_workspace_key,
            workspace_key,
            label=label,
            reason=reason,
            request_key=snapshot_request_key,
            actor="local-owner",
            role="owner",
            source="cli",
        )
    except (WorkspaceSnapshotError, WorkspaceMutationError) as error:
        raise CliError(f"危险操作前未能创建恢复点，操作未执行：{error}") from error


def cli_recovery_snapshot_receipt(snapshot: dict[str, Any]) -> dict[str, Any]:
    scope = snapshot.get("scope") if isinstance(snapshot.get("scope"), dict) else {}
    database = snapshot.get("database") if isinstance(snapshot.get("database"), dict) else {}
    return {
        "snapshotKey": str(snapshot.get("snapshotKey") or ""),
        "label": str(snapshot.get("label") or "恢复点"),
        "reason": str(snapshot.get("reason") or ""),
        "status": str(snapshot.get("status") or "invalid"),
        "sourceWorkspaceKey": str(scope.get("workspaceKey") or ""),
        "sourceWorkspaceName": str(scope.get("workspaceName") or ""),
        "createdAt": str(snapshot.get("createdAt") or ""),
        "sizeBytes": int(snapshot.get("sizeBytes") or database.get("sizeBytes") or 0),
        "sha256": str(snapshot.get("sha256") or database.get("sha256") or ""),
        "manifestSha256": str(snapshot.get("manifestSha256") or ""),
        "localBackupPath": str(snapshot.get("localBackupPath") or ""),
    }




def read_json_file(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json_file(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def print_payload(payload: Any, as_json: bool = False) -> None:
    if as_json:
        output = json.dumps(payload, ensure_ascii=False, indent=2)
        stdout_encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        try:
            output.encode(stdout_encoding)
        except UnicodeEncodeError:
            output = json.dumps(payload, ensure_ascii=True, indent=2)
        print(output)
        return
    if isinstance(payload, str):
        print(payload)
        return
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                print(" | ".join(f"{key}: {value}" for key, value in item.items()))
            else:
                print(item)
        return
    if isinstance(payload, dict):
        for key, value in payload.items():
            print(f"{key}: {value}")
        return
    print(payload)












def resolve_table_key(connection: sqlite3.Connection, value: str) -> str:
    candidate = value.strip()
    if not candidate:
        raise CliError("数据表不能为空。")
    if table_exists(connection, candidate):
        return candidate
    for module in load_navigation(connection):
        if module["type"] != "table":
            continue
        if candidate in {module["name"], module["moduleKey"], module["tableKey"]}:
            table_key = module["tableKey"]
            if table_exists(connection, table_key):
                return table_key
    raise CliError(f"未找到数据表：{value}")


def resolve_table_module(connection: sqlite3.Connection, value: str) -> dict[str, Any]:
    candidate = str(value or "").strip()
    if not candidate:
        raise CliError("数据源不能为空。")
    matches = [
        module
        for module in load_navigation(connection)
        if module["type"] == "table"
        and candidate in {str(module["name"]), str(module["moduleKey"]), str(module["tableKey"])}
    ]
    if len(matches) == 1:
        module = matches[0]
        if not module["tableKey"] or not table_exists(connection, module["tableKey"]):
            raise CliError(f"数据源引用的物理表不存在：{module['name']} -> {module['tableKey']}")
        return module
    if len(matches) > 1:
        raise CliError(f"数据源名称不唯一，请改用 moduleKey 或 tableKey：{value}")
    if table_exists(connection, candidate):
        module = next((item for item in load_navigation(connection) if item["type"] == "table" and item["tableKey"] == candidate), None)
        if module:
            return module
    raise CliError(f"未找到数据源：{value}")


def table_display_name(
    connection: sqlite3.Connection,
    table_key: str,
    *,
    navigation: list[dict[str, Any]] | None = None,
    fallback: str | None = None,
) -> str:
    modules = load_navigation(connection) if navigation is None else navigation
    return next((module["name"] for module in modules if module["tableKey"] == table_key), table_key if fallback is None else fallback)


def _table_display_name_resolver(connection: sqlite3.Connection) -> Callable[[str], str]:
    """Reuse the ordered navigation snapshot within one command."""
    load_modules = cache(partial(load_navigation, connection))

    def resolve(table_key: str) -> str:
        return table_display_name(connection, table_key, navigation=load_modules())

    return resolve


def relationship_field_label(table_name: str, field: str) -> str:
    return f"{table_name}.{field}" if field else table_name


def build_relationship_widget_title(
    resolve_table_name: Callable[[str], str],
    left_table_key: str,
    right_table_key: str,
    group_fields: list[dict[str, Any]],
    measure: dict[str, Any] | None,
    aggregation: str,
) -> str:
    group = group_fields[0] if group_fields else None
    group_table_key = right_table_key if group and group.get("side") == "right" else left_table_key
    group_label = relationship_field_label(resolve_table_name(group_table_key), str(group.get("field") or "")) if group else ""
    measure_table_key = right_table_key if measure and measure.get("side") == "right" else left_table_key
    measure_label = (
        relationship_field_label(resolve_table_name(measure_table_key), str(measure.get("field") or ""))
        if measure
        else resolve_table_name(left_table_key)
    )
    aggregation_label = RELATIONSHIP_AGGREGATION_LABELS.get(aggregation, aggregation)
    if group_label and aggregation == "count":
        return f"按{group_label}统计关联记录数"
    if group_label:
        return f"按{group_label}看{measure_label}{aggregation_label}"
    if aggregation == "count":
        return f"{measure_label}关联记录数"
    return f"{measure_label}{aggregation_label}"


def is_machine_relationship_title(title: str) -> bool:
    normalized = str(title or "").strip()
    if not normalized:
        return True
    return bool(re.search(r"(^|[ /])(?:sum|avg|min|max|count|count-distinct|count_distinct)_", normalized)) or any(
        marker in normalized
        for marker in ("左表.", "右表.", "left.", "right.")
    )


def normalize_view_direction(value: Any) -> str:
    return "desc" if str(value or "").strip().lower() == "desc" else "asc"


def resolve_view(connection: sqlite3.Connection, value: str, table_key: str = "") -> dict[str, Any]:
    candidate = str(value or "").strip()
    if not candidate:
        raise CliError("视图不能为空。")
    views = load_table_views(connection, table_key)
    exact = [
        view for view in views
        if candidate in {str(view["viewKey"]), str(view["name"])}
    ]
    if len(exact) == 1:
        view = exact[0]
        if not table_exists(connection, view["tableKey"]):
            raise CliError(f"视图引用的数据表不存在：{view['viewKey']} -> {view['tableKey']}")
        return view
    if len(exact) > 1:
        raise CliError(f"视图名称不唯一，请改用视图键：{candidate}")
    scope = f"（数据表 {table_key}）" if table_key else ""
    raise CliError(f"未找到视图{scope}：{value}")


def view_columns_from_config(view: dict[str, Any], all_columns: list[str]) -> list[str]:
    raw_columns = view.get("config", {}).get("columns") if isinstance(view.get("config"), dict) else None
    configured = []
    if isinstance(raw_columns, list):
        configured = [str(column) for column in raw_columns if str(column) in all_columns and str(column) != "id"]
    return configured or [column for column in all_columns if column != "id"]


def view_sort_from_config(view: dict[str, Any], all_columns: list[str]) -> list[dict[str, str]]:
    config = view.get("config") if isinstance(view.get("config"), dict) else {}
    raw_sort = config.get("sort") if isinstance(config, dict) else None
    if not isinstance(raw_sort, dict):
        return []
    field = str(raw_sort.get("field") or raw_sort.get("key") or "").strip()
    if not field or field not in all_columns or field == "id":
        return []
    return [{"field": field, "direction": normalize_view_direction(raw_sort.get("direction") or raw_sort.get("dir"))}]


def view_search_from_config(view: dict[str, Any]) -> str:
    config = view.get("config") if isinstance(view.get("config"), dict) else {}
    return str(config.get("search") or "").strip() if isinstance(config, dict) else ""


def view_filters_from_config(view: dict[str, Any], all_columns: list[str]) -> list[dict[str, Any]]:
    config = view.get("config") if isinstance(view.get("config"), dict) else {}
    raw_filters = config.get("filters") if isinstance(config, dict) else None
    normalized: list[dict[str, Any]] = []

    def append_filter(field: str, operator: Any = "contains", value: Any = "", enabled: bool = True) -> None:
        field = str(field or "").strip()
        if not field or field not in all_columns or field == "id" or enabled is False:
            return
        try:
            normalized_operator = normalize_table_filter_operator(str(operator or "contains"))
        except ValueError:
            normalized_operator = "contains"
        normalized.append(
            {
                "field": field,
                "operator": normalized_operator,
                "value": value,
                "enabled": True,
            }
        )

    if isinstance(raw_filters, list):
        for item in raw_filters:
            if isinstance(item, dict):
                append_filter(item.get("field", ""), item.get("operator", "contains"), item.get("value", ""), item.get("enabled", True))
        return normalized

    if isinstance(raw_filters, dict):
        for field, raw_value in raw_filters.items():
            if isinstance(raw_value, dict):
                append_filter(field, raw_value.get("operator", "contains"), raw_value.get("value", ""), raw_value.get("enabled", True))
            else:
                value = str(raw_value or "").strip()
                if value:
                    append_filter(field, "contains", value, True)
    return normalized


def view_summary(
    connection: sqlite3.Connection,
    view: dict[str, Any],
    *,
    resolve_table_name: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    all_columns = table_data_columns(connection, view["tableKey"])
    visible_columns = view_columns_from_config(view, all_columns)
    filters = view_filters_from_config(view, all_columns)
    sort = view_sort_from_config(view, all_columns)
    search = view_search_from_config(view)
    return {
        "viewKey": view["viewKey"],
        "name": view["name"],
        "tagName": view["tagName"],
        "tableKey": view["tableKey"],
        "tableName": (
            resolve_table_name(view["tableKey"]) if resolve_table_name else table_display_name(connection, view["tableKey"])
        ),
        "moduleKey": view["moduleKey"],
        "sort": view["sort"],
        "createdBy": view.get("createdBy", "manual"),
        "agentManaged": bool(view.get("agentManaged")),
        "columns": visible_columns,
        "columnCount": len(visible_columns),
        "filterCount": len(filters),
        "filters": filters,
        "search": search,
        "sortRules": sort,
    }


def validate_column(columns: list[str], field: str, label: str = "字段") -> str:
    if field not in columns:
        raise CliError(f"{label}不存在：{field}")
    return field






















def infer_widget_dimension(widget_type: str, columns: list[str], dimensions: list[str]) -> str:
    date_columns = [column for column in columns if is_date_like_column(column)]
    non_date_dimensions = [column for column in dimensions if not is_date_like_column(column)]
    if widget_type == "line":
        return (date_columns or dimensions or columns or [""])[0]
    if widget_type in {"bar", "pie", "slicer"}:
        return (non_date_dimensions or dimensions or columns or [""])[0]
    return (dimensions or columns or [""])[0]


def power_shell_arg(value: str) -> str:
    if value == "":
        return "''"
    return "'" + value.replace("'", "''") + "'"


def capped_distinct_count(connection: sqlite3.Connection, table_key: str, column: str, cap: int = 501) -> int:
    column_sql = quote_identifier(column)
    rows = connection.execute(
        f"""
        SELECT 1
        FROM {quote_identifier(table_key)}
        WHERE COALESCE(CAST({column_sql} AS VARCHAR), '') <> ''
        GROUP BY {column_sql}
        LIMIT ?
        """,
        (cap,),
    ).fetchall()
    return len(rows)


def add_widget_command(
    widget_type: str,
    table_key: str,
    title: str,
    dimension: str = "",
    measure: str = "",
    aggregation: str = "",
    top_n: int | None = None,
    value_format: str = "",
    dashboard_key: str = "",
) -> str:
    parts = [
        "python bi_cli.py add-widget",
    ]
    if dashboard_key:
        parts.extend(["--dashboard", dashboard_key])
    parts.extend([
        "--type",
        widget_type,
        "--table",
        table_key,
        "--title",
        power_shell_arg(title),
    ])
    if dimension:
        parts.extend(["--dimension", power_shell_arg(dimension)])
    if measure:
        parts.extend(["--measure", power_shell_arg(measure)])
    if aggregation:
        parts.extend(["--agg", aggregation])
    if top_n is not None:
        parts.extend(["--top-n", str(top_n)])
    if value_format:
        parts.extend(["--value-format", value_format])
    return " ".join(parts)


def default_widget_layout(widget_type: str, widget_id: str, index: int) -> dict[str, int | str]:
    fallback_y = (index // 2) * 6
    if widget_type == "metric":
        return {"i": widget_id, "x": (index * 3) % 12, "y": fallback_y, "w": 3, "h": 4, "minW": 2, "minH": 4}
    if widget_type == "slicer":
        return {"i": widget_id, "x": (index * 4) % 12, "y": fallback_y, "w": 4, "h": 5, "minW": 3, "minH": 4}
    if widget_type == "table":
        return {"i": widget_id, "x": 0, "y": fallback_y + 3, "w": 8, "h": 8, "minW": 5, "minH": 6}
    if widget_type == "text":
        return {"i": widget_id, "x": (index * 4) % 12, "y": fallback_y, "w": 4, "h": 4, "minW": 3, "minH": 3}
    return {"i": widget_id, "x": (index * 6) % 12, "y": fallback_y, "w": 6, "h": 7, "minW": 4, "minH": 5}




def normalize_connector_key(value: str) -> str:
    text = value.strip()
    if not text:
        return f"connector_{uuid.uuid4().hex[:10]}"
    normalized = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", text)
    return normalized[:64] or f"connector_{uuid.uuid4().hex[:10]}"


def _decode_connector_json_object(value: Any) -> dict[str, Any]:
    parsed = decode_json_or_default(value, {})
    return parsed if isinstance(parsed, dict) else {}


def load_connectors(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    ensure_connector_table(connection)
    return read_connector_catalog(connection, decode_json_object=_decode_connector_json_object)






def find_saved_relationship_by_signature(
    relationships: list[dict[str, Any]],
    left_table_key: str,
    right_table_key: str,
    mappings: list[dict[str, str]],
    join_type: str,
) -> dict[str, Any] | None:
    signature = relationship_signature({
        "leftTableKey": left_table_key,
        "rightTableKey": right_table_key,
        "fieldMappings": mappings,
        "joinType": join_type,
    })
    return next((relationship for relationship in relationships if relationship_signature(relationship) == signature), None)


def normalize_relation_mappings(
    raw_mappings: list[str],
    left_columns: list[str],
    right_columns: list[str],
) -> list[dict[str, str]]:
    if not raw_mappings:
        raise CliError("关系至少需要一个字段映射。格式：--map 左字段:右字段；同名字段可写 --map 字段名")
    mappings: list[dict[str, str]] = []
    for raw in raw_mappings:
        text = raw.strip()
        if not text:
            continue
        if ":" in text:
            left_field, right_field = [part.strip() for part in text.split(":", 1)]
        else:
            left_field = text
            right_field = text
        validate_column(left_columns, left_field, "左表关联字段")
        validate_column(right_columns, right_field, "右表关联字段")
        mappings.append({"leftField": left_field, "rightField": right_field})
    if not mappings:
        raise CliError("关系至少需要一个有效字段映射。")
    return mappings


def load_dashboard_state(connection: sqlite3.Connection, dashboard_key: str = "default") -> dict[str, Any]:
    ensure_dashboard_tables(connection)
    row = read_dashboard_config_row(connection, dashboard_key)
    if not row:
        return {"schemaVersion": 1, "name": "默认仪表盘" if dashboard_key == "default" else dashboard_key, "sort": 10, "filters": []}
    state = decode_json_or_default(row["配置JSON"], {})
    if not isinstance(state, dict):
        state = {}
    state["schemaVersion"] = 1
    if not isinstance(state.get("filters"), list):
        state["filters"] = []
    return state


def resolve_dashboard_key(connection: sqlite3.Connection, value: str) -> str:
    ensure_dashboard_tables(connection)
    text = str(value or "").strip()
    if not text:
        return "default"
    rows = read_dashboard_config_catalog_rows(connection)
    keys = [str(row["配置键"]) for row in rows]
    if text in keys:
        return text
    matches: list[str] = []
    for row in rows:
        state = decode_json_or_default(row["配置JSON"], {})
        name = state.get("name") if isinstance(state, dict) else ""
        fallback_name = "默认仪表盘" if row["配置键"] == "default" else row["配置键"]
        if text == str(name or fallback_name):
            matches.append(str(row["配置键"]))
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise CliError(f"仪表盘名称不唯一：{text}。请改用仪表盘 ID。")
    raise CliError(f"未找到仪表盘：{text}")


def save_dashboard_state(connection: sqlite3.Connection, state: dict[str, Any], dashboard_key: str = "default") -> None:
    ensure_dashboard_tables(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    state["schemaVersion"] = 1
    state.setdefault("name", "默认仪表盘" if dashboard_key == "default" else dashboard_key)
    state.setdefault("sort", 10)
    if not isinstance(state.get("filters"), list):
        state["filters"] = []
    upsert_dashboard_config(
        connection, dashboard_key, json.dumps(state, ensure_ascii=False, separators=(",", ":")), timestamp,
    )


def encode_dashboard_filter_value(operator: str, raw_value: str) -> str:
    if operator in {"empty", "notEmpty"}:
        return ""
    if operator == "between":
        parts = [item.strip() for item in raw_value.split(",", 1)]
        if len(parts) != 2:
            raise CliError("between 筛选值应为 起始,结束")
        return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    if operator == "in":
        values = [item.strip() for item in raw_value.split(",") if item.strip()]
        if not values:
            raise CliError("in 筛选至少需要一个值")
        return json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return raw_value


def dashboard_widget_table_keys(connection: sqlite3.Connection, dashboard_key: str) -> list[str]:
    if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
        return []
    keys: list[str] = []
    rows = connection.execute(
        f'SELECT "数据源键", "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键" = ? AND "启用" = 1 ORDER BY "排序", "id"',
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


def resolve_dashboard_filter_table_keys(connection: sqlite3.Connection, dashboard_key: str, requested_table: str = "") -> list[str]:
    if requested_table:
        return [resolve_table_key(connection, requested_table)]
    return dashboard_widget_table_keys(connection, dashboard_key)


def validate_dashboard_filter_field(connection: sqlite3.Connection, table_keys: list[str], field: str) -> None:
    columns = {
        column
        for table_key in table_keys
        for column in analysis_field_names(connection, table_key)
    }
    if not table_keys:
        raise CliError("当前看板还没有数据组件；请用 --table 明确筛选字段所属数据源。")
    validate_column(sorted(columns), field, "筛选字段")


def resolve_dashboard_filter_source_table_key(
    connection: sqlite3.Connection,
    dashboard_key: str,
    requested_table: str,
    field: str,
) -> str:
    table_keys = resolve_dashboard_filter_table_keys(connection, dashboard_key, requested_table)
    candidates = [
        table_key
        for table_key in table_keys
        if field in analysis_field_names(connection, table_key)
    ]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        validate_dashboard_filter_field(connection, table_keys, field)
    raise CliError(f"筛选字段“{field}”同时存在于多个数据源；请用 --table 明确指定来源。")


def _display_rolling_filters(connection, filters):
    # Only mutate the output projection. Persistence and version signatures
    # must keep the original range, including across Shanghai midnight.
    today = None
    for rule in filters:
        if "rollingDays" not in rule:
            continue
        if today is None:
            today = connection.execute("SELECT CAST(timezone('Asia/Shanghai', CURRENT_TIMESTAMP) AS DATE)").fetchone()[0]
        try:
            rule["value"] = rolling_filter_value(rule["rollingDays"], today)
        except ValueError as error:
            raise CliError(str(error)) from error


def dashboard_filter_status(
    connection: sqlite3.Connection,
    state: dict[str, Any],
    table_keys: list[str],
    *,
    restrict_to_table_keys: bool = False,
) -> dict[str, Any]:
    columns_by_table = {
        table_key: set(analysis_field_names(connection, table_key))
        for table_key in table_keys
    }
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
    _display_rolling_filters(connection, filters)
    for item in filters:
        if item["sourceTableKey"] or restrict_to_table_keys:
            continue
        candidates = [table_key for table_key, table_columns_set in columns_by_table.items() if item["field"] in table_columns_set]
        if len(candidates) == 1:
            item["sourceTableKey"] = candidates[0]
    scoped_filters = (
        [item for item in filters if item["sourceTableKey"] in columns_by_table]
        if restrict_to_table_keys
        else filters
    )
    applicable = [
        item for item in scoped_filters
        if item["enabled"]
        and item["field"]
        and item["sourceTableKey"] in columns_by_table
        and item["field"] in columns_by_table[item["sourceTableKey"]]
    ]
    stale = [item for item in scoped_filters if item["enabled"] and item not in applicable]
    disabled = [item for item in filters if not item["enabled"]]
    return {
        "tableKeys": table_keys,
        "columns": columns,
        "filters": filters,
        "applicableFilters": applicable,
        "staleFilters": stale,
        "disabledFilters": disabled,
    }


def parse_filter(raw: str) -> tuple[str, str, list[str]]:
    parts = raw.split(":", 2)
    if len(parts) < 2:
        raise CliError(f"筛选条件格式错误：{raw}，应为 字段:操作符:值")
    if len(parts) == 2:
        field, operator = parts
        value = ""
    else:
        field, operator, value = parts
    operator = operator.strip()
    if operator not in VALID_FILTER_OPERATORS:
        raise CliError(f"不支持的筛选操作符：{operator}")
    if operator == "between":
        values = [item.strip() for item in value.split(",", 1)]
        if len(values) != 2:
            raise CliError("between 筛选值应为 起始,结束")
    elif operator == "in":
        values = [item.strip() for item in value.split(",") if item.strip()]
        if not values:
            raise CliError("in 筛选至少需要一个值")
    else:
        values = [value.strip()]
    return field.strip(), operator, values


def command_list_tables(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        tables = []
        for module in load_navigation(connection):
            if module["type"] != "table":
                continue
            table_key = module["tableKey"]
            exists = table_exists(connection, table_key)
            tables.append(
                {
                    "name": module["name"],
                    "tableKey": table_key,
                    "moduleKey": module["moduleKey"],
                    "rows": table_count(connection, table_key) if exists else 0,
                    "columns": len(table_data_columns(connection, table_key)) if exists else 0,
                    "exists": exists,
                    "createdBy": module.get("createdBy", "manual"),
                    "agentManaged": bool(module.get("agentManaged")),
                }
            )
    print_payload(tables, args.json)


def command_rename_source(args: argparse.Namespace) -> None:
    next_name = str(args.name or "").strip()
    if not next_name:
        raise CliError("请提供新的数据源名称：--name")
    source_ref = str(args.source).strip()

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        module = resolve_table_module(connection, source_ref)
        duplicate = next(
            (
                item
                for item in load_navigation(connection)
                if item["type"] == "table"
                and item["moduleKey"] != module["moduleKey"]
                and str(item["name"]) == next_name
            ),
            None,
        )
        if duplicate:
            raise CliError(f"已存在同名数据源：{next_name}（{duplicate['moduleKey']}）")
        connection.execute(
            f"""
            UPDATE {quote_identifier(NAV_TABLE)}
            SET "模块名称" = ?,
                "更新时间" = ?
            WHERE "模块键" = ?
              AND "模块类型" = 'table'
            """,
            (next_name, datetime.now().isoformat(timespec="seconds"), module["moduleKey"]),
        )
        return {
            "renamedSource": module["moduleKey"],
            "tableKey": module["tableKey"],
            "oldName": module["name"],
            "name": next_name,
        }

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="source-rename",
            object_type="source",
            object_key=source_ref,
            action="rename",
            details={"sourceRef": source_ref, "nextName": next_name},
            mutation=mutation,
        )
    result = outcome.value or {
        "renamedSource": source_ref,
        "tableKey": "",
        "oldName": "",
        "name": next_name,
    }
    refresh_payload_files(args.db)
    print_payload({**result, "audit": outcome.receipt()}, args.json)


def build_delete_source_plan(connection: sqlite3.Connection, module: dict[str, Any]) -> dict[str, Any]:
    table_key = str(module["tableKey"])
    assert_source_not_system_reference(table_key)
    module_key = str(module["moduleKey"])
    affected_views = []
    affected_relationships = []
    affected_widgets = []
    affected_dashboards = []

    if table_exists(connection, TABLE_VIEW_TABLE):
        affected_views = [
            row_to_dict(row)
            for row in connection.execute(
                f"""
                SELECT "视图键", "视图名称"
                FROM {quote_identifier(TABLE_VIEW_TABLE)}
                WHERE "模块键" = ? OR "数据表键" = ?
                ORDER BY "排序", "id"
                """,
                (module_key, table_key),
            ).fetchall()
        ]

    if table_exists(connection, RELATION_TABLE):
        affected_relationships = [
            row_to_dict(row)
            for row in connection.execute(
                f"""
                SELECT "关系键", "关系名称", "左数据表键", "右数据表键"
                FROM {quote_identifier(RELATION_TABLE)}
                WHERE "左数据表键" = ? OR "右数据表键" = ?
                ORDER BY "排序", "id"
                """,
                (table_key, table_key),
            ).fetchall()
        ]

    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        affected_widgets = [
            row_to_dict(row)
            for row in connection.execute(
                f"""
                SELECT "仪表盘键", "模块键", "标题", "图表类型"
                FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
                WHERE "数据源键" = ?
                ORDER BY "仪表盘键", "排序", "id"
                """,
                (table_key,),
            ).fetchall()
        ]

    if table_exists(connection, DASHBOARD_CONFIG_TABLE):
        for row in read_dashboard_config_catalog_rows(connection):
            state = decode_json_or_default(row["配置JSON"], {})
            if isinstance(state, dict) and str(state.get("defaultTableKey") or "") == table_key:
                affected_dashboards.append(
                    {
                        "dashboardKey": row["配置键"],
                        "name": state.get("name") or row["配置键"],
                    }
                )

    return {
        "source": {
            "moduleKey": module_key,
            "name": module["name"],
            "tableKey": table_key,
            "rows": table_count(connection, table_key),
            "columns": len(table_data_columns(connection, table_key)),
        },
        "impact": {
            "views": len(affected_views),
            "fieldConfigs": connection.execute(
                f"SELECT COUNT(*) FROM {quote_identifier(TABLE_FIELD_TABLE)} WHERE \"数据表键\" = ?",
                (table_key,),
            ).fetchone()[0] if table_exists(connection, TABLE_FIELD_TABLE) else 0,
            "importPolicies": connection.execute(
                f"SELECT COUNT(*) FROM {quote_identifier(IMPORT_POLICY_TABLE)} WHERE \"数据表键\" = ?",
                (table_key,),
            ).fetchone()[0] if table_exists(connection, IMPORT_POLICY_TABLE) else 0,
            "relationships": len(affected_relationships),
            "dashboardWidgets": len(affected_widgets),
            "legacyDashboardConfigs": len(affected_dashboards),
        },
        "affectedViews": affected_views,
        "affectedRelationships": affected_relationships,
        "affectedWidgets": affected_widgets,
        "affectedLegacyDashboardConfigs": affected_dashboards,
    }


def delete_source_from_connection(connection: sqlite3.Connection, module: dict[str, Any]) -> dict[str, Any]:
    plan = build_delete_source_plan(connection, module)
    delete_table_source(
        connection,
        str(module["moduleKey"]),
        str(module["tableKey"]),
        planned_dashboard_keys=[row["dashboardKey"] for row in plan["affectedLegacyDashboardConfigs"]],
    )
    return plan


def cli_successful_source_delete_replay(
    args: argparse.Namespace,
    connection: sqlite3.Connection,
    *,
    request_key: str,
    source_ref: str,
) -> dict[str, Any] | None:
    """Recover the receipt for a committed delete whose source no longer resolves."""
    if not table_exists(connection, AUDIT_EVENT_TABLE):
        return None
    user_workspace_key, workspace_key, registered = cli_current_audit_scope(args)
    try:
        replay = read_source_delete_audit_replay(
            connection,
            request_key=request_key,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            actor="local-owner",
            role="owner",
            source="cli",
            source_ref=source_ref,
        )
    except AuditRequestConflict as error:
        raise CliError(str(error)) from error
    if replay is None:
        return None

    snapshot_key = replay["recoverySnapshotKey"]
    snapshot_digest = replay["recoverySnapshotDigest"]
    if registered:
        snapshot_request_key = automatic_snapshot_request_key(request_key, "before-source-delete")
        try:
            recovery_snapshot = verify_workspace_snapshot(ROOT, DB_PATH, user_workspace_key, workspace_key, snapshot_key)
        except WorkspaceSnapshotError:
            recovery_snapshot = None
        if (
            recovery_snapshot is None
            or recovery_snapshot.get("snapshotKey") != snapshot_key
            or recovery_snapshot.get("manifestSha256") != snapshot_digest
            or recovery_snapshot.get("requestKey") != snapshot_request_key
            or recovery_snapshot["scope"].get("workspaceKey") != workspace_key
        ):
            raise CliError("数据源删除回放缺少与已提交审计一致的可信恢复点")
    else:
        recovery_snapshot = _cli_local_recovery_backup(
            args,
            request_key=request_key,
            reason="before-source-delete",
            label=f"删除数据源前 · {source_ref}",
        )
        if (
            recovery_snapshot.get("snapshotKey") != snapshot_key
            or recovery_snapshot.get("manifestSha256") != snapshot_digest
        ):
            raise CliError("数据源删除回放的本地恢复备份与已提交审计不一致")
    return {
        "result": {"module": {"moduleKey": source_ref}, "plan": {}},
        "recoverySnapshot": recovery_snapshot,
        "audit": public_audit_receipt(
            event_key=replay["eventKey"],
            request_key=request_key,
            replayed=True,
        ),
    }


def command_delete_source(args: argparse.Namespace) -> None:
    source_ref = str(args.source).strip()
    request_key = cli_audit_request_key(args, "source-delete")
    with closing(open_connection(args.db)) as connection:
        try:
            module = resolve_table_module(connection, source_ref)
        except CliError:
            replay = cli_successful_source_delete_replay(
                args,
                connection,
                request_key=request_key,
                source_ref=source_ref,
            )
            if replay is None or not args.yes:
                raise
            result = replay["result"]
            payload_refreshed, warnings = refresh_payload_files_after_commit(
                args.db,
                action_label="数据源删除回放",
            )
            print_payload({
                "deletedSource": result["module"]["moduleKey"],
                "dryRun": False,
                "committed": True,
                "payloadRefreshed": payload_refreshed,
                "warnings": warnings,
                **result["plan"],
                "recoverySnapshot": cli_recovery_snapshot_receipt(replay["recoverySnapshot"]),
                "audit": replay["audit"],
            }, args.json)
            return
        plan = build_delete_source_plan(connection, module)
        if not args.yes:
            print_payload({"dryRun": True, "confirmationRequired": True, **plan}, args.json)
            return

    recovery_snapshot = cli_recovery_snapshot(
        args,
        request_key=request_key,
        reason="before-source-delete",
        label=f"删除数据源前 · {module['name']}",
    )
    with closing(open_connection(args.db)) as connection:

        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            module = resolve_table_module(target, source_ref)
            return {
                "module": module,
                "plan": delete_source_from_connection(target, module),
            }

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="source-delete",
            object_type="source",
            object_key=source_ref,
            action="delete",
            details={
                "sourceRef": source_ref,
                "recoverySnapshotKey": recovery_snapshot["snapshotKey"],
                "recoverySnapshotDigest": recovery_snapshot["manifestSha256"],
            },
            mutation=mutation,
            request_key=request_key,
        )
    result = outcome.value or {"module": {"moduleKey": source_ref}, "plan": {}}
    payload_refreshed, warnings = refresh_payload_files_after_commit(
        args.db,
        action_label="数据源删除",
    )
    print_payload({
        "deletedSource": result["module"]["moduleKey"],
        "dryRun": False,
        "committed": True,
        "payloadRefreshed": payload_refreshed,
        "warnings": warnings,
        **result["plan"],
        "recoverySnapshot": cli_recovery_snapshot_receipt(recovery_snapshot),
        "audit": outcome.receipt(),
    }, args.json)


def command_inspect_table(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        table_key = resolve_table_key(connection, args.table)
        columns = table_data_columns(connection, table_key)
        module = next((item for item in load_navigation(connection) if item["tableKey"] == table_key), {})
        field_rows = [
            {key: value for key, value in row_to_dict(row).items() if key != "数据表键"}
            for row in read_table_field_config_rows(connection, table_key=table_key)
        ]
        views = []
        if table_exists(connection, TABLE_VIEW_TABLE):
            views = [
                row_to_dict(row)
                for row in connection.execute(
                    f"""
                    SELECT "视图键", "视图名称", "标签名", "排序"
                    FROM {quote_identifier(TABLE_VIEW_TABLE)}
                    WHERE "数据表键" = ?
                    ORDER BY "排序", "id"
                    """,
                    (table_key,),
                ).fetchall()
            ]
        policy = {}
        if table_exists(connection, IMPORT_POLICY_TABLE):
            row = read_import_policy_row(connection, table_key)
            if row:
                policy = {
                    "uniqueFields": decode_json_or_default(row["唯一键JSON"], []),
                    "conflictRule": row["冲突规则"],
                    "updatedAt": row["更新时间"],
                }
        payload = {
            "name": module.get("name", table_key),
            "tableKey": table_key,
            "rows": table_count(connection, table_key),
            "columns": columns,
            "fieldConfig": field_rows,
            "views": views,
            "importPolicy": policy,
        }
    print_payload(payload, args.json)


def command_set_field_config(args: argparse.Namespace) -> None:
    with closing(open_connection(args.db)) as connection:
        table_key = resolve_table_key(connection, args.table)
        columns = table_data_columns(connection, table_key)
        validate_column(columns, args.field, "字段")
        existing = read_latest_table_field_config_row(connection, table_key, args.field)
        label = args.label if args.label is not None else (existing["显示名"] if existing else args.field)
        saved_label = str(label or args.field).strip() or args.field
        field_type = existing["字段类型"] if existing else configured_field_types(connection, table_key).get(args.field, "text")
        filterable = bool(existing["可筛选"]) if existing else True
        sortable = bool(existing["可排序"]) if existing else True
        default_visible = bool(existing["默认显示"]) if existing else True
        width = int(existing["宽度"] or 160) if existing else 160
        sort = int(existing["排序"] or ((columns.index(args.field) + 1) * 10)) if existing else (columns.index(args.field) + 1) * 10

        if args.visible:
            default_visible = True
        if args.hidden:
            default_visible = False
        if args.filterable:
            filterable = True
        if args.not_filterable:
            filterable = False
        if args.sortable:
            sortable = True
        if args.not_sortable:
            sortable = False
        if args.width is not None:
            width = min(520, max(80, int(args.width)))
        timestamp = datetime.now().isoformat(timespec="seconds")
        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            if not existing or existing["显示名"] != saved_label:
                definitions_changed(target, table_key, {args.field})
            upsert_table_field_configs(
                target,
                [(
                    table_key,
                    args.field,
                    saved_label,
                    field_type,
                    1 if filterable else 0,
                    1 if sortable else 0,
                    1 if default_visible else 0,
                    width,
                    sort,
                    timestamp,
                    timestamp,
                )],
            )
            return {"updated": args.field}

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="field-config-save",
            object_type="field-config",
            object_key=f"{table_key}.{args.field}",
            action="upsert",
            details={
                "tableKey": table_key,
                "field": args.field,
                "intentDigest": cli_intent_digest({
                    "label": label,
                    "filterable": filterable,
                    "sortable": sortable,
                    "defaultVisible": default_visible,
                    "width": width,
                }),
            },
            mutation=mutation,
        )
    refresh_payload_files(args.db)
    print_payload(
        {
            "updatedField": args.field,
            "tableKey": table_key,
            "label": saved_label,
            "filterable": filterable,
            "sortable": sortable,
            "defaultVisible": default_visible,
            "width": width,
            "audit": outcome.receipt(),
        },
        args.json,
    )


def parse_usage_flags(values: list[str]) -> dict[str, bool]:
    usage: dict[str, bool] = {}
    for value in values:
        for item in str(value or "").replace("，", ",").split(","):
            token = item.strip()
            if not token:
                continue
            enabled = True
            if token.startswith("no-"):
                enabled = False
                token = token[3:]
            usage[token] = enabled
    return usage


def parse_tag_list(values: list[str]) -> list[str]:
    tags: list[str] = []
    for value in values:
        for item in str(value or "").replace("，", ",").split(","):
            token = item.strip()
            if token and token not in tags:
                tags.append(token)
    return tags


def metric_filters_from_cli(raw_filters: list[str]) -> list[dict[str, Any]]:
    filters = []
    for raw_filter in raw_filters:
        field, operator, values = parse_filter(raw_filter)
        if operator == "in":
            value: Any = values
        elif operator == "between":
            value = values[:2]
        else:
            value = values[0] if values else ""
        filters.append({"field": field, "operator": operator, "value": value, "enabled": True})
    return filters


def command_infer_semantics(args: argparse.Namespace) -> None:
    outcome = None
    with closing(open_connection(args.db)) as connection:
        targets = []
        if args.table:
            targets = [resolve_table_key(connection, args.table)]
        else:
            targets = [
                module["tableKey"]
                for module in load_navigation(connection)
                if module["type"] == "table" and module["tableKey"] and table_exists(connection, module["tableKey"])
            ]
        proposals = []
        for table_key in targets:
            proposals.extend(infer_table_semantics(connection, table_key))
        written = 0
        if args.yes:
            outcome = cli_audited_mutation(
                args,
                connection,
                request_prefix="semantics-infer",
                object_type="semantic-config",
                object_key=targets[0] if len(targets) == 1 else "all",
                action="infer",
                details={"tableKeys": targets, "overwriteManual": bool(args.overwrite_manual)},
                mutation=lambda target: upsert_semantics(
                    target,
                    proposals,
                    overwrite_manual=args.overwrite_manual,
                ),
            )
            written = int(outcome.value or 0)
    if args.yes:
        refresh_payload_files(args.db)
    payload = {"proposed": len(proposals), "written": written, "semantics": proposals}
    if outcome is not None:
        payload["audit"] = outcome.receipt()
    print_payload(payload, args.json)


def command_list_semantics(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        table_key = resolve_table_key(connection, args.table) if args.table else ""
        rows = list_semantics(connection, table_key)
    print_payload(rows, args.json)


def command_set_semantic(args: argparse.Namespace) -> None:
    with closing(open_connection(args.db)) as connection:
        table_key = resolve_table_key(connection, args.table)
        columns = table_data_columns(connection, table_key)
        validate_column(columns, args.field, "字段")
        existing = next((item for item in list_semantics(connection, table_key) if item["field"] == args.field), None)
        usage = dict(existing.get("usage", {}) if existing else {})
        usage.update(parse_usage_flags(args.usage))
        tags = parse_tag_list(args.tag)
        if existing:
            for tag in existing.get("tags", []):
                if tag not in tags:
                    tags.append(tag)
        item = {
            "tableKey": table_key,
            "field": args.field,
            "role": args.role,
            "tags": tags,
            "usage": usage,
            "confidence": args.confidence,
            "source": "manual",
            "note": args.note or "",
        }
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="semantic-save",
            object_type="semantic-field",
            object_key=f"{table_key}.{args.field}",
            action="upsert",
            details={
                "tableKey": table_key,
                "field": args.field,
                "role": args.role,
                "intentDigest": cli_intent_digest(item),
            },
            mutation=lambda target: upsert_semantics(target, [item], overwrite_manual=True),
        )
        written = int(outcome.value or 0)
    refresh_payload_files(args.db)
    print_payload({"updated": written, "semantic": item, "audit": outcome.receipt()}, args.json)


def command_infer_metrics(args: argparse.Namespace) -> None:
    outcome = None
    with closing(open_connection(args.db)) as connection:
        if args.table:
            targets = [resolve_table_key(connection, args.table)]
        else:
            targets = [
                module["tableKey"]
                for module in load_navigation(connection)
                if module["type"] == "table" and module["tableKey"] and table_exists(connection, module["tableKey"])
            ]
        def collect_metrics(target: sqlite3.Connection, save: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            proposals: list[dict[str, Any]] = []
            saved: list[dict[str, Any]] = []
            for table_key in targets:
                if not list_semantics(target, table_key):
                    upsert_semantics(
                        target,
                        infer_table_semantics(target, table_key),
                        overwrite_manual=False,
                    )
                metrics = infer_metric_definitions(target, table_key)
                proposals.extend(metrics)
                if save:
                    prune_inferred_metric_definitions(target, table_key)
                    saved.extend(save_inferred_metric_definitions(target, table_key, metrics))
            return proposals, saved

        if args.yes:
            outcome = cli_audited_mutation(
                args,
                connection,
                request_prefix="metrics-infer",
                object_type="metric-config",
                object_key=targets[0] if len(targets) == 1 else "all",
                action="infer",
                details={"tableKeys": targets},
                mutation=lambda target: collect_metrics(target, True),
            )
            proposals, saved = outcome.value or collect_metrics(connection, False)
        else:
            proposals, saved = collect_metrics(connection, False)
    if args.yes:
        refresh_payload_files(args.db)
    payload = {"proposed": len(proposals), "saved": len(saved), "metrics": saved if args.yes else proposals}
    if outcome is not None:
        payload["audit"] = outcome.receipt()
    print_payload(payload, args.json)


def command_list_metrics(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        table_key = resolve_table_key(connection, args.table) if args.table else ""
        rows = list_metrics(connection, table_key, enabled_only=not args.all)
    print_payload(rows, args.json)


def command_list_calculated_fields(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        table_key = resolve_table_key(connection, args.table) if args.table else ""
        rows = list_calculated_fields(connection, table_key, enabled_only=not args.all)
    print_payload(rows, args.json)


def command_add_calculated_field(args: argparse.Namespace) -> None:
    expected_unit = "ratio" if args.value_format == "percent" else "currency" if args.value_format == "currency" else None
    try:
        unit_validation = require_formula_units(args.formula, expected_unit=expected_unit)
    except ValueError as error:
        raise CliError(str(error)) from error
    request_key = cli_audit_request_key(args, "calculated-field-save")
    field_key = str(args.id or "").strip() or f"calc_{uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:16]}"
    with closing(open_connection(args.db)) as connection:
        table_key = resolve_table_key(connection, args.table)

        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            if args.disabled:
                refs = calculated_field_disable_references(target, table_key, field_key)
                if refs:
                    raise CliError(f"附加字段正在被使用，不能停用：{'、'.join(refs)}")
            try:
                return upsert_expression_calculated_field(
                    target,
                    table_key,
                    field_key=field_key,
                    name=args.name,
                    label=args.label or args.name,
                    formula_text=args.formula,
                    value_type=args.value_type,
                    fmt={} if args.value_format == "auto" else {"type": args.value_format},
                    source=args.origin,
                    agent_managed=args.agent_managed,
                    enabled=not args.disabled,
                )
            except CalculatedFieldDisableError as error:
                raise CliError(str(error)) from error

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="calculated-field-save",
            request_key=request_key,
            object_type="calculated-field",
            object_key=field_key,
            action="upsert",
            details={
                "tableKey": table_key,
                "fieldKey": field_key,
                "valueType": args.value_type,
                "valueFormat": args.value_format,
                "origin": args.origin,
                "enabled": not args.disabled,
                "formulaDigest": cli_intent_digest(args.formula),
            },
            mutation=mutation,
        )
        field = outcome.value or read_calculated_field(connection, table_key, field_key)
        if field is None:
            # Preserve the CLI error for a replay whose field was removed.
            raise StopIteration
    refresh_payload_files(args.db)
    print_payload({
        "savedCalculatedField": field,
        "unitValidation": unit_validation,
        "audit": outcome.receipt(),
    }, args.json)


def command_prune_ai_metadata(args: argparse.Namespace) -> None:
    outcome = None
    with closing(open_connection(args.db)) as connection:
        if args.yes:
            outcome = cli_audited_mutation(
                args,
                connection,
                request_prefix="ai-metadata-prune",
                object_type="ai-metadata",
                object_key="stale",
                action="prune",
                details={},
                mutation=lambda target: prune_stale_ai_metadata(target, apply=True),
            )
            result = outcome.value or prune_stale_ai_metadata(connection, apply=False)
        else:
            result = prune_stale_ai_metadata(connection, apply=False)
    if args.yes:
        refresh_payload_files(args.db)
    payload = {"dryRun": not args.yes, "confirmationRequired": not args.yes, **result}
    if outcome is not None:
        payload["audit"] = outcome.receipt()
    print_payload(payload, args.json)


def command_add_metric(args: argparse.Namespace) -> None:
    request_key = cli_audit_request_key(args, "metric-save")
    metric_key = str(args.id or "").strip() or f"metric_{uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:16]}"
    with closing(open_connection(args.db)) as connection:
        table_key = resolve_table_key(connection, args.table)
        metric_filters = metric_filters_from_cli(args.filter)
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="metric-save",
            request_key=request_key,
            object_type="metric",
            object_key=metric_key,
            action="upsert",
            details={
                "tableKey": table_key,
                "metricKey": metric_key,
                "field": args.field or "",
                "aggregation": args.agg,
                "intentDigest": cli_intent_digest({
                    "name": args.name,
                    "timeField": args.time_field,
                    "filters": metric_filters,
                    "format": args.value_format,
                    "description": args.description,
                }),
            },
            mutation=lambda target: add_metric_definition(
                target,
                name=args.name,
                table_key=table_key,
                field=args.field or "",
                aggregation=args.agg,
                time_field=args.time_field or "",
                filters=metric_filters,
                fmt={"type": args.value_format or "number"},
                description=args.description or "",
                metric_key=metric_key,
                source="manual",
            ),
        )
        metric = outcome.value or next(iter(
            list_metrics(connection, table_key, enabled_only=False, metric_key=metric_key)
        ))
    refresh_payload_files(args.db)
    print_payload({"savedMetric": metric, "audit": outcome.receipt()}, args.json)


def command_query_metric(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        metric = read_metric(connection, args.metric, enabled_only=False)
        if metric is None:
            raise CliError(f"未找到指标：{args.metric}")
        table_key = metric["tableKey"]
        filters = metric_filters_from_cli(args.filter)
        groups = []
        for group in args.group:
            if ":" in group:
                field, grain, alias = (group.split(":", 2) + ["", ""])[:3]
                groups.append({"field": field, "timeGrain": grain, "alias": alias or f"{field}_{grain}"})
            else:
                groups.append({"field": group})
        if args.time_grain:
            if not metric.get("timeField"):
                raise CliError(f"指标没有配置时间字段，无法按 {args.time_grain} 分组：{args.metric}")
            groups.insert(0, {"field": metric["timeField"], "timeGrain": args.time_grain, "alias": "时间"})
        payload = {"mode": "aggregate", "groupFields": groups, "filters": filters, "limit": args.limit}
        if str(metric.get("metricType") or "basic") == "formula":
            payload["metricKey"] = metric["metricKey"]
        else:
            payload["aggregation"] = metric["aggregation"]
            payload["measure"] = metric.get("field", "")
            payload["filters"] = [*(metric.get("filters") or []), *filters]
        if args.sort:
            field, _, direction = args.sort.partition(":")
            payload["sort"] = [{"field": field, "direction": direction or "asc"}]
        result = build_generic_table_query(connection, table_key, payload)
    print_payload({"metric": metric, "result": result}, args.json)


def command_llm_config(args: argparse.Namespace) -> None:
    workspace = getattr(args, "workspace_info", None)
    registered = isinstance(workspace, dict)
    with closing(open_connection(args.db)) as scope_connection:
        uses_global_registry = connection_uses_global_llm_config(scope_connection, ROOT, DB_PATH)
    if registered != uses_global_registry:
        if uses_global_registry:
            raise CliError("注册工作区数据库不能作为自定义 --db 修改全局配置，请改用 --workspace")
        raise CliError("当前 --workspace 未解析到注册数据库")

    if not args.set:
        with closing(open_connection(args.db)) as connection:
            current_status = load_llm_status(connection, project_root=ROOT, default_db_path=DB_PATH)
            if args.test:
                payload: dict[str, Any] = {
                    "status": current_status,
                    "test": test_llm_connection(connection),
                }
            else:
                payload = dict(current_status)
        payload["configScope"] = "global-registry" if registered else "local-database"
        if not registered:
            payload["database"] = str(args.db.resolve())
        print_payload(payload, args.json)
        return

    api_key = str(args.api_key or "").strip()
    if not api_key and args.api_key_env:
        import os

        api_key = os.environ.get(args.api_key_env, "").strip()
    selected_model = model_id_for_variant(args.model_variant) if args.model_variant else args.model
    request_key = cli_audit_request_key(
        args,
        "llm-config-save" if registered else "llm-config-local-save",
    )

    try:
        if registered:
            initialize_global_llm_config(ROOT)
            candidate = build_global_llm_candidate(
                ROOT,
                api_key=api_key,
                model_variant=selected_model,
            )
            connection_test = test_llm_config_candidate(candidate) if args.test else None
            outcome = commit_audited_global_llm_config(
                ROOT,
                request_key=request_key,
                actor="local-owner",
                role="owner",
                source="cli",
                api_key=api_key,
                model_variant=selected_model,
                candidate=candidate,
                bind_tested_values=args.test,
                connection_test_passed=bool(connection_test),
            )
            private_config = outcome.value or load_global_llm_private_config(ROOT)
            saved_status = public_llm_status(private_config)
            config_scope = "global-registry"
            database = ""
        else:
            local_key = cli_local_database_key(args.db)
            with closing(open_connection(args.db)) as connection:
                existing = load_llm_private_config(
                    connection,
                    project_root=ROOT,
                    default_db_path=DB_PATH,
                )
                candidate = {
                    "provider": DEEPSEEK_PROVIDER,
                    "apiKey": api_key or str(existing.get("apiKey") or ""),
                    "baseUrl": str(args.base_url or DEEPSEEK_BASE_URL).rstrip("/"),
                    "model": selected_model,
                    "matchModel": selected_model,
                    "reasoningEffort": args.reasoning_effort,
                    "thinking": not args.no_thinking,
                }
                connection_test = test_llm_config_candidate(candidate) if args.test else None
                audit_spec = AuditEventSpec(
                    request_key=request_key,
                    user_workspace_key="local-db",
                    workspace_key=local_key,
                    actor="local-owner",
                    role="owner",
                    source="cli",
                    object_type="llm-config-local",
                    object_key=local_key,
                    action="save",
                    details={
                        "scope": "local-database",
                        "model": selected_model,
                        "apiKeyUpdated": bool(api_key),
                        "connectionTest": "passed" if connection_test else "not-requested",
                    },
                )
                outcome = run_audited_mutation(
                    connection,
                    audit_spec,
                    lambda target: save_llm_config(
                        target,
                        provider=DEEPSEEK_PROVIDER,
                        api_key=api_key,
                        base_url=args.base_url,
                        model=selected_model,
                        match_model=selected_model,
                        reasoning_effort=args.reasoning_effort,
                        thinking=not args.no_thinking,
                        project_root=ROOT,
                        default_db_path=DB_PATH,
                    ),
                )
                connection.commit()
                saved_status = outcome.value or load_llm_status(
                    connection,
                    project_root=ROOT,
                    default_db_path=DB_PATH,
                )
            config_scope = "local-database"
            database = str(args.db.resolve())
    except (AuditRequestConflict, GlobalLlmConfigChanged) as error:
        raise CliError(str(error)) from error

    if args.test:
        result: dict[str, Any] = {"status": saved_status, "test": connection_test}
    else:
        result = dict(saved_status)
    result["configScope"] = config_scope
    if database:
        result["database"] = database
    result["audit"] = outcome.receipt()
    print_payload(result, args.json)


def command_recommend_indexes(args: argparse.Namespace) -> None:
    with closing(open_connection(args.db)) as connection:
        table_key = resolve_table_key(connection, args.table) if args.table else ""
        if table_key and not list_semantics(connection, table_key):
            cli_audited_mutation(
                args,
                connection,
                request_prefix="index-semantics-infer",
                object_type="semantic-config",
                object_key=table_key,
                action="infer-for-index",
                details={"tableKey": table_key},
                mutation=lambda target: upsert_semantics(
                    target,
                    infer_table_semantics(target, table_key),
                    overwrite_manual=False,
                ),
            )
        rows = recommend_indexes(connection, table_key)
    print_payload(rows[: args.limit], args.json)


def command_create_index(args: argparse.Namespace) -> None:
    if not args.dry_run and not args.yes:
        raise CliError("创建索引会修改 DuckDB 业务库。请加 --yes 确认。")
    connection = open_connection(args.db)
    with (closing(connection) if args.dry_run else connection):
        table_key = resolve_table_key(connection, args.table)
        plan = plan_recommended_index(connection, table_key, args.field)
        if args.dry_run:
            print_payload({"indexPlan": plan.preview(), "dryRun": True}, args.json)
            return
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="index-create",
            object_type="index",
            object_key=plan.index_name,
            action="create",
            details={"tableKey": table_key, "field": args.field},
            mutation=plan.apply,
        )
        result = outcome.value or plan.receipt()
    print_payload({"createdIndex": result, "audit": outcome.receipt()}, args.json)


def command_recommend_relationships(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        rows = recommend_relationships(connection, limit=args.limit)
    print_payload(rows, args.json)


def command_list_views(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        table_key = resolve_table_key(connection, args.table) if args.table else ""
        resolve_table_name = _table_display_name_resolver(connection)
        views = [
            view_summary(connection, view, resolve_table_name=resolve_table_name)
            for view in load_table_views(connection, table_key)
        ]
    print_payload(views, args.json)


def command_copy_view(args: argparse.Namespace) -> None:
    request_key = cli_audit_request_key(args, "table-view-copy")
    view_key = cli_request_derived_key(request_key, "view-copy-", digest_length=16)
    created_by, agent_managed = asset_metadata_for_args(args)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        source = resolve_view(connection, args.view)
        name = str(args.name or "").strip() or f"{source['name']} - 副本"
        tag_name = source["tagName"] if args.tag is None else str(args.tag or "").strip()
        timestamp = datetime.now().isoformat(timespec="seconds")
        ensure_asset_metadata_columns(connection)
        if read_table_view_module_row(connection, view_key) is not None:
            raise CliError(f"目标视图 ID 已存在：{view_key}")
        sort = next_table_view_sort(connection, source["moduleKey"])
        insert_table_view(
            connection,
            view_key,
            module_key=source["moduleKey"],
            name=name,
            tag_name=tag_name,
            table_key=source["tableKey"],
            config_json=json.dumps(source["config"], ensure_ascii=False, separators=(",", ":")),
            sort=sort,
            created_by=created_by,
            agent_managed=agent_managed,
            timestamp=timestamp,
        )
        return {
            "copiedViewKey": view_key,
            "sourceViewKey": source["viewKey"],
            "view": view_summary(connection, resolve_view(connection, view_key)),
        }

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="table-view-copy",
            request_key=request_key,
            object_type="table-view",
            object_key=view_key,
            action="copy",
            details={
                "sourceViewRef": str(args.view),
                "name": str(args.name or ""),
                "tag": args.tag,
                "origin": created_by,
                "agentManaged": bool(agent_managed),
            },
            mutation=mutation,
        )
        result = outcome.value
        if result is None:
            try:
                replay_view = view_summary(connection, resolve_view(connection, view_key))
            except CliError:
                replay_view = None
            result = {
                "copiedViewKey": view_key,
                "sourceViewKey": str(args.view),
                "view": replay_view,
            }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **result,
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_list_dashboards(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        ensure_dashboard_tables(connection)
        ensure_asset_metadata_columns(connection)
        requested_dashboard_key = resolve_dashboard_key(connection, args.dashboard) if getattr(args, "dashboard", "") else ""
        dashboards = [
            {
                "key": dashboard["key"],
                "name": dashboard["name"],
                "filters": len(dashboard["filters"]),
                "widgets": 0,
                "sourceKeys": [],
                "sort": dashboard["sort"],
                "updatedAt": dashboard["updatedAt"],
                "createdBy": dashboard["createdBy"],
                "agentManaged": dashboard["agentManaged"],
                "domainEnhancementSource": dashboard["domainEnhancementSource"],
            }
            for dashboard, _ in read_dashboard_catalog(connection)
        ]
        if requested_dashboard_key:
            dashboards = [item for item in dashboards if item["key"] == requested_dashboard_key]
        dashboard_by_key = {item["key"]: item for item in dashboards}
        resolve_table_name = _table_display_name_resolver(connection)
        modules = []
        if table_exists(connection, DASHBOARD_WIDGET_TABLE):
            modules = [
                build_dashboard_module_summary(row, resolve_table_name)
                for row in read_dashboard_widget_catalog_rows(connection)
            ]
        if requested_dashboard_key:
            modules = [module for module in modules if module.get("dashboardKey", "default") == requested_dashboard_key]
        for module in modules:
            dashboard_key = module.get("dashboardKey", "default")
            if dashboard_key in dashboard_by_key:
                dashboard = dashboard_by_key[dashboard_key]
                dashboard["widgets"] += 1
                relationship = module.get("relationship") if isinstance(module.get("relationship"), dict) else {}
                for source_key in [module.get("sourceKey"), relationship.get("leftTableKey"), relationship.get("rightTableKey")]:
                    source_key = str(source_key or "")
                    if source_key and source_key not in dashboard["sourceKeys"]:
                        dashboard["sourceKeys"].append(source_key)
        for dashboard in dashboards:
            dashboard["sourceNames"] = [resolve_table_name(table_key) for table_key in dashboard["sourceKeys"]]
        payload = {"dashboards": sorted(dashboards, key=lambda item: (item["sort"], item["key"])), "widgets": modules}
    print_payload(payload, args.json)


def build_dashboard_module_summary(row: sqlite3.Row, resolve_table_name: Callable[[str], str]) -> dict[str, Any]:
    config = decode_json_or_default(row["配置JSON"], {})
    if not isinstance(config, dict):
        config = {}
    data_mode = str(config.get("dataMode", "table") or "table")
    relationship = config.get("relationship") if isinstance(config.get("relationship"), dict) else {}
    title = str(row["标题"] or "")
    if data_mode == "relationship" and relationship and is_machine_relationship_title(title):
        title = build_relationship_widget_title(
            resolve_table_name,
            str(relationship.get("leftTableKey", "") or ""),
            str(relationship.get("rightTableKey", "") or ""),
            relationship.get("groupFields", []) if isinstance(relationship.get("groupFields"), list) else [],
            relationship.get("measure") if isinstance(relationship.get("measure"), dict) else None,
            str(relationship.get("aggregation", "") or "count"),
        )
    relationship_summary = None
    if data_mode == "relationship":
        left_table_key = str(relationship.get("leftTableKey", "") or "")
        right_table_key = str(relationship.get("rightTableKey", "") or "")
        group_fields = relationship.get("groupFields", []) if isinstance(relationship.get("groupFields"), list) else []
        measure = relationship.get("measure") if isinstance(relationship.get("measure"), dict) else None
        relationship_summary = {
            "leftTableKey": left_table_key,
            "leftTableName": resolve_table_name(left_table_key) if left_table_key else "",
            "rightTableKey": right_table_key,
            "rightTableName": resolve_table_name(right_table_key) if right_table_key else "",
            "joinType": relationship.get("joinType", ""),
            "fieldMappings": relationship.get("fieldMappings", []) if isinstance(relationship.get("fieldMappings"), list) else [],
            "groups": group_fields,
            "groupFields": group_fields,
            "measure": measure,
            "aggregation": relationship.get("aggregation", ""),
        }
    return {
        "dashboardKey": row["仪表盘键"] if "仪表盘键" in row.keys() else "default",
        "moduleKey": row["模块键"],
        "title": title,
        "chartType": row["图表类型"],
        "sourceKey": row["数据源键"],
        "dataMode": data_mode,
        "viewKey": str(config.get("viewKey", "") or ""),
        "relationship": relationship_summary,
        "enabled": bool(row["启用"]),
        "sort": row["排序"],
    }


def normalize_dashboard_key(value: str) -> str:
    text = value.strip()
    if not text:
        return f"dashboard_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    return re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", text)[:64] or f"dashboard_{datetime.now().strftime('%Y%m%d%H%M%S')}"


def asset_metadata_for_args(args: argparse.Namespace) -> tuple[str, int]:
    origin = normalize_asset_origin(getattr(args, "origin", "manual"))
    agent_managed = bool(getattr(args, "agent_managed", False) or origin == "agent")
    return origin, 1 if agent_managed else 0


def command_add_dashboard(args: argparse.Namespace) -> None:
    request_key = cli_audit_request_key(args, "dashboard-create")
    dashboard_key = (
        normalize_dashboard_key(args.id)
        if str(args.id or "").strip()
        else cli_request_derived_key(request_key, "dashboard_", digest_length=12)
    )
    created_by, agent_managed = asset_metadata_for_args(args)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if dashboard_exists(connection, dashboard_key):
            raise CliError(f"仪表盘 ID 已存在：{dashboard_key}")
        state = {
            "schemaVersion": 1,
            "name": args.name,
            "sort": next_sort(connection, DASHBOARD_CONFIG_TABLE, "id"),
            "canvasWidthMode": "stretch",
            "filters": [],
        }
        timestamp = datetime.now().isoformat(timespec="seconds")
        insert_dashboard_config(
            connection,
            dashboard_key,
            json.dumps(state, ensure_ascii=False, separators=(",", ":")),
            timestamp,
            created_by=created_by,
            agent_managed=agent_managed,
        )
        return {"addedDashboard": dashboard_key, "name": args.name}

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-create",
            request_key=request_key,
            object_type="dashboard",
            object_key=dashboard_key,
            action="create",
            version_dashboard_key=dashboard_key,
            details={"name": args.name, "origin": created_by, "agentManaged": bool(agent_managed)},
            mutation=mutation,
        )
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **(outcome.value or {"addedDashboard": dashboard_key, "name": args.name}),
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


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


def command_copy_dashboard(args: argparse.Namespace) -> None:
    request_key = cli_audit_request_key(args, "dashboard-copy")
    source_dashboard_key = normalize_dashboard_key(args.dashboard_id)
    target_name = args.name.strip()
    if not target_name:
        raise CliError("请提供新仪表盘名称：--name")
    target_dashboard_key = (
        normalize_dashboard_key(args.id)
        if str(args.id or "").strip()
        else cli_request_derived_key(request_key, "dashboard_", digest_length=12)
    )
    if target_dashboard_key == source_dashboard_key:
        raise CliError("新仪表盘 ID 不能和源仪表盘相同")
    created_by, agent_managed = asset_metadata_for_args(args)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        source_row = read_dashboard_config_row(connection, source_dashboard_key)
        if not source_row:
            raise CliError(f"未找到源仪表盘：{source_dashboard_key}")
        if dashboard_exists(connection, target_dashboard_key):
            raise CliError(f"目标仪表盘 ID 已存在：{target_dashboard_key}")

        source_state = decode_json_or_default(source_row["配置JSON"], {})
        if not isinstance(source_state, dict):
            source_state = {}
        seed = uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:10]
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
                    json.dumps(config, ensure_ascii=False, separators=(",", ":")),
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
            json.dumps(target_state, ensure_ascii=False, separators=(",", ":")),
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

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-copy",
            request_key=request_key,
            object_type="dashboard",
            object_key=target_dashboard_key,
            action="copy",
            version_dashboard_key=target_dashboard_key,
            details={
                "sourceDashboardKey": source_dashboard_key,
                "name": target_name,
                "origin": created_by,
                "agentManaged": bool(agent_managed),
            },
            mutation=mutation,
        )
        result = outcome.value
        if result is None:
            row = read_dashboard_config_row(connection, target_dashboard_key)
            state = decode_json_or_default(row["配置JSON"], {}) if row else {}
            widget_count = connection.execute(
                f'SELECT COUNT(*) FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键" = ?',
                (target_dashboard_key,),
            ).fetchone()[0]
            result = {
                "copiedDashboard": target_dashboard_key,
                "sourceDashboard": source_dashboard_key,
                "name": target_name,
                "widgets": int(widget_count or 0),
                "filters": len(state.get("filters", [])) if isinstance(state, dict) and isinstance(state.get("filters"), list) else 0,
            }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **result,
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_rename_dashboard(args: argparse.Namespace) -> None:
    dashboard_key = normalize_dashboard_key(args.dashboard_id)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        row = read_dashboard_config_row(connection, dashboard_key)
        if not row:
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        state = decode_json_or_default(row["配置JSON"], {})
        if not isinstance(state, dict):
            state = {}
        state["schemaVersion"] = 1
        state["name"] = args.name
        state.setdefault("sort", 10)
        state.pop("defaultTableKey", None)
        timestamp = datetime.now().isoformat(timespec="seconds")
        update_dashboard_config_json(
            connection, dashboard_key, json.dumps(state, ensure_ascii=False, separators=(",", ":")), timestamp,
        )
        return {"renamedDashboard": dashboard_key, "name": args.name}

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-rename",
            object_type="dashboard",
            object_key=dashboard_key,
            action="rename",
            version_dashboard_key=dashboard_key,
            details={"name": args.name},
            mutation=mutation,
        )
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **(outcome.value or {"renamedDashboard": dashboard_key, "name": args.name}),
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_retarget_dashboard_widgets(args: argparse.Namespace) -> None:
    dashboard_key = normalize_dashboard_key(args.dashboard_id)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        row = read_dashboard_config_row(connection, dashboard_key)
        if not row:
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        target_table_key = resolve_table_key(connection, args.table)
        target_table_name = table_display_name(connection, target_table_key)
        state = decode_json_or_default(row["配置JSON"], {})
        if not isinstance(state, dict):
            state = {}

        @cache
        def target_columns() -> list[str]:
            return table_data_columns(connection, target_table_key)

        def read_target_fields() -> tuple[list[str], list[str], list[str], list[str]]:
            columns = target_columns()
            metric_columns = analysis_field_names(connection, target_table_key, columns)
            measures, dimensions = infer_table_field_roles(connection, target_table_key, columns)
            return columns, metric_columns, measures, dimensions

        # An explicit widget-table target can change its sampled values as this command updates widgets.
        target_fields = read_target_fields if target_table_key == DASHBOARD_WIDGET_TABLE else cache(read_target_fields)
        retargeted_widgets: list[dict[str, Any]] = []
        skipped_widgets: list[dict[str, Any]] = []
        stale_filters = [
            item
            for item in state.get("filters", [])
            if isinstance(item, dict)
            and item.get("enabled", True)
            and str(item.get("field", "") or "")
            and str(item.get("field", "") or "") not in target_columns()
        ]

        timestamp = datetime.now().isoformat(timespec="seconds")
        rows = connection.execute(
            f"""
            SELECT "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用"
            FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
            WHERE "仪表盘键" = ?
            ORDER BY "排序", "id"
            """,
            (dashboard_key,),
        ).fetchall()
        for widget_row in rows:
            module_key = str(widget_row["模块键"])
            title = str(widget_row["标题"] or "")
            widget_type = str(widget_row["图表类型"] or "")
            config = decode_json_or_default(widget_row["配置JSON"], {})
            if not isinstance(config, dict):
                config = {"schemaVersion": 1}
            data_mode = str(config.get("dataMode", "table") or "table")
            if not bool(widget_row["启用"]):
                skipped_widgets.append({"moduleKey": module_key, "title": title, "reason": "disabled"})
                continue
            if widget_type == "text":
                skipped_widgets.append({"moduleKey": module_key, "title": title, "reason": "text"})
                continue
            if data_mode == "relationship" or isinstance(config.get("relationship"), dict):
                skipped_widgets.append({"moduleKey": module_key, "title": title, "reason": "relationship"})
                continue
            if data_mode == "view" or str(config.get("viewKey", "") or "").strip():
                skipped_widgets.append({"moduleKey": module_key, "title": title, "reason": "view"})
                continue
            columns, metric_columns, measures, dimensions = target_fields()
            next_config, changes = retarget_widget_config_to_table(
                widget_type, config, columns=columns, metric_columns=metric_columns,
                measures=measures, dimensions=dimensions, subtitle=target_table_name,
            )
            next_title = str(changes.get("titleAfter") or title)
            connection.execute(
                f"""
                UPDATE {quote_identifier(DASHBOARD_WIDGET_TABLE)}
                SET "标题" = ?, "数据源键" = ?, "配置JSON" = ?, "更新时间" = ?
                WHERE "模块键" = ?
                """,
                (
                    next_title,
                    target_table_key,
                    json.dumps(next_config, ensure_ascii=False, separators=(",", ":")),
                    timestamp,
                    module_key,
                ),
            )
            retargeted_widgets.append(
                {
                    "moduleKey": module_key,
                    "title": title,
                    "titleAfter": next_title,
                    "type": widget_type,
                    "fromTableKey": str(widget_row["数据源键"] or ""),
                    "toTableKey": target_table_key,
                    "fieldChanges": changes,
                }
            )
        return {
            "dashboardKey": dashboard_key,
            "targetTableKey": target_table_key,
            "targetTableName": target_table_name,
            "retargetedWidgets": retargeted_widgets,
            "skippedWidgets": skipped_widgets,
            "staleGlobalFilters": [
                {"id": str(item.get("id", "") or ""), "field": str(item.get("field", "") or "")}
                for item in stale_filters
            ],
        }

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-retarget-widgets",
            object_type="dashboard",
            object_key=dashboard_key,
            action="retarget-widgets",
            version_dashboard_key=dashboard_key,
            details={"targetTableRef": str(args.table)},
            mutation=mutation,
        )
        result = outcome.value or {
            "dashboardKey": dashboard_key,
            "targetTableKey": str(args.table),
            "targetTableName": str(args.table),
            "retargetedWidgets": [],
            "skippedWidgets": [],
            "staleGlobalFilters": [],
        }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **result,
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_remove_dashboard(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("删除仪表盘需要确认。请加 --yes。")
    dashboard_key = normalize_dashboard_key(args.dashboard_id)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if not can_delete_dashboard(connection):
            raise CliError("至少保留一个仪表盘。")
        row = read_dashboard_config_row(connection, dashboard_key)
        if not row:
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        state = decode_json_or_default(row["配置JSON"], {})
        delete_dashboard_and_widgets(connection, dashboard_key)
        return {"removedDashboard": dashboard_key, "name": state.get("name", dashboard_key)}

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-delete",
            object_type="dashboard",
            object_key=dashboard_key,
            action="delete",
            details={},
            mutation=mutation,
        )
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **(outcome.value or {"removedDashboard": dashboard_key, "name": dashboard_key}),
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_list_filters(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        dashboard_key = normalize_dashboard_key(args.dashboard)
        ensure_dashboard_tables(connection)
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        state = load_dashboard_state(connection, dashboard_key)
        table_keys = resolve_dashboard_filter_table_keys(connection, dashboard_key, args.table)
        status = dashboard_filter_status(
            connection,
            state,
            table_keys,
            restrict_to_table_keys=bool(args.table),
        )
        resolve_table_name = _table_display_name_resolver(connection)
        table_names = [resolve_table_name(table_key) for table_key in table_keys]
    print_payload(
        {
            "dashboard": dashboard_key,
            "sourceTableKeys": table_keys,
            "sourceTableNames": table_names,
            "filters": status["filters"],
            "applicableFilters": status["applicableFilters"],
            "staleFilters": status["staleFilters"],
            "disabledFilters": status["disabledFilters"],
        },
        args.json,
    )


def command_add_filter(args: argparse.Namespace) -> None:
    if args.operator not in DASHBOARD_FILTER_OPERATORS:
        raise CliError(f"不支持的仪表盘筛选操作符：{args.operator}")
    request_key = cli_audit_request_key(args, "dashboard-filter-create")
    dashboard_key = normalize_dashboard_key(args.dashboard)
    filter_id = str(args.id or "").strip() or cli_request_derived_key(
        request_key,
        "filter-",
        digest_length=16,
    )

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        source_table_key = resolve_dashboard_filter_source_table_key(connection, dashboard_key, args.table, args.field)
        state = load_dashboard_state(connection, dashboard_key)
        filters = [item for item in state.get("filters", []) if isinstance(item, dict)]
        if any(str(item.get("id", "")) == filter_id for item in filters):
            raise CliError(f"筛选器 ID 已存在：{filter_id}")
        value = encode_dashboard_filter_value(args.operator, args.value)
        filters.append(
            {
                "id": filter_id,
                "field": args.field,
                "operator": args.operator,
                "value": value,
                "enabled": not args.disabled,
                "sourceTableKey": source_table_key,
                "sourceWidgetId": "",
                "origin": "filter-center",
                "targetMode": "compatible",
            }
        )
        state["filters"] = filters
        state.pop("defaultTableKey", None)
        save_dashboard_state(connection, state, dashboard_key)
        return {"dashboard": dashboard_key, "addedFilter": filter_id, "sourceTableKey": source_table_key, "field": args.field, "operator": args.operator, "value": value}

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-filter-create",
            request_key=request_key,
            object_type="dashboard-filter",
            object_key=f"{dashboard_key}:{filter_id}",
            action="create",
            version_dashboard_key=dashboard_key,
            details={
                "dashboardKey": dashboard_key,
                "tableRef": args.table,
                "field": args.field,
                "operator": args.operator,
                "valueDigest": cli_intent_digest(args.value),
                "enabled": not args.disabled,
            },
            mutation=mutation,
        )
        result = outcome.value
        if result is None:
            state = load_dashboard_state(connection, dashboard_key)
            replay_filter = next(
                (item for item in state.get("filters", []) if isinstance(item, dict) and str(item.get("id", "")) == filter_id),
                {},
            )
            result = {
                "dashboard": dashboard_key,
                "addedFilter": filter_id,
                "sourceTableKey": replay_filter.get("sourceTableKey", ""),
                "field": replay_filter.get("field", args.field),
                "operator": replay_filter.get("operator", args.operator),
                "value": replay_filter.get("value", encode_dashboard_filter_value(args.operator, args.value)),
            }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_set_filter(args: argparse.Namespace) -> None:
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        state = load_dashboard_state(connection, dashboard_key)
        filters = [item for item in state.get("filters", []) if isinstance(item, dict)]
        target = next((item for item in filters if str(item.get("id", "")) == args.filter_id), None)
        if target is None:
            raise CliError(f"未找到筛选器：{args.filter_id}")
        previous_binding = (target.get("sourceTableKey"), target.get("field"), target.get("operator"))
        next_field = args.field if args.field is not None else str(target.get("field", ""))
        if next_field:
            requested_table = args.table or str(target.get("sourceTableKey", ""))
            target["sourceTableKey"] = resolve_dashboard_filter_source_table_key(
                connection,
                dashboard_key,
                requested_table,
                next_field,
            )
            target["field"] = next_field
            target["origin"] = str(target.get("origin", "filter-center"))
            target["targetMode"] = str(target.get("targetMode", "compatible"))
        next_operator = args.operator if args.operator is not None else str(target.get("operator", "contains"))
        if next_operator not in DASHBOARD_FILTER_OPERATORS:
            raise CliError(f"不支持的仪表盘筛选操作符：{next_operator}")
        target["operator"] = next_operator
        if args.value is not None:
            target["value"] = encode_dashboard_filter_value(next_operator, args.value)
            target.pop("rollingDays", None)
        elif "rollingDays" in target and previous_binding != (target.get("sourceTableKey"), target.get("field"), next_operator):
            raise CliError("修改滚动筛选的数据源、字段或条件时，请用 --value 指定固定筛选值")
        if args.enable:
            target["enabled"] = True
        if args.disable:
            target["enabled"] = False
        state["filters"] = filters
        save_dashboard_state(connection, state, dashboard_key)
        return {"dashboard": dashboard_key, "updatedFilter": args.filter_id, "filter": target}

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-filter-update",
            object_type="dashboard-filter",
            object_key=f"{dashboard_key}:{args.filter_id}",
            action="update",
            version_dashboard_key=dashboard_key,
            details={
                "intentDigest": cli_intent_digest({
                    "dashboardKey": dashboard_key,
                    "filterId": args.filter_id,
                    "tableRef": args.table,
                    "field": args.field,
                    "operator": args.operator,
                    "valueDigest": cli_intent_digest(args.value) if args.value is not None else "",
                    "enable": bool(args.enable),
                    "disable": bool(args.disable),
                }),
            },
            mutation=mutation,
        )
        result = outcome.value
        if result is None:
            state = load_dashboard_state(connection, dashboard_key)
            replay_filter = next(
                (item for item in state.get("filters", []) if isinstance(item, dict) and str(item.get("id", "")) == args.filter_id),
                None,
            )
            result = {"dashboard": dashboard_key, "updatedFilter": args.filter_id, "filter": replay_filter}
        if isinstance(result.get("filter"), dict):
            result["filter"] = dict(result["filter"])
            _display_rolling_filters(connection, [result["filter"]])
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_remove_filter(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("删除筛选器需要确认。请加 --yes。")
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        state = load_dashboard_state(connection, dashboard_key)
        filters = [item for item in state.get("filters", []) if isinstance(item, dict)]
        next_filters = [item for item in filters if str(item.get("id", "")) != args.filter_id]
        if len(next_filters) == len(filters):
            raise CliError(f"未找到筛选器：{args.filter_id}")
        state["filters"] = next_filters
        save_dashboard_state(connection, state, dashboard_key)
        return {"dashboard": dashboard_key, "removedFilter": args.filter_id}

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-filter-delete",
            object_type="dashboard-filter",
            object_key=f"{dashboard_key}:{args.filter_id}",
            action="delete",
            version_dashboard_key=dashboard_key,
            details={"dashboardKey": dashboard_key},
            mutation=mutation,
        )
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **(outcome.value or {"dashboard": dashboard_key, "removedFilter": args.filter_id}),
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_remove_stale_filters(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("清除失效筛选会修改仪表盘配置。确认执行请加 --yes。")
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        state = load_dashboard_state(connection, dashboard_key)
        table_keys = resolve_dashboard_filter_table_keys(connection, dashboard_key, args.table)
        status = dashboard_filter_status(
            connection,
            state,
            table_keys,
            restrict_to_table_keys=bool(args.table),
        )
        stale_ids = {item["id"] for item in status["staleFilters"] if item["id"]}
        filters = [item for item in state.get("filters", []) if isinstance(item, dict)]
        state["filters"] = [item for item in filters if str(item.get("id", "")) not in stale_ids]
        save_dashboard_state(connection, state, dashboard_key)
        resolve_table_name = _table_display_name_resolver(connection)
        return {
            "dashboard": dashboard_key,
            "sourceTableKeys": table_keys,
            "sourceTableNames": [resolve_table_name(table_key) for table_key in table_keys],
            "removedFilters": status["staleFilters"],
            "removedCount": len(status["staleFilters"]),
            "remainingFilters": len(state.get("filters", [])),
        }

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-remove-stale-filters",
            object_type="dashboard",
            object_key=dashboard_key,
            action="remove-stale-filters",
            version_dashboard_key=dashboard_key,
            details={"tableRef": str(args.table or "")},
            mutation=mutation,
        )
        result = outcome.value or {
            "dashboard": dashboard_key,
            "sourceTableKeys": [],
            "sourceTableNames": [],
            "removedFilters": [],
            "removedCount": 0,
            "remainingFilters": len(load_dashboard_state(connection, dashboard_key).get("filters", [])),
        }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_clear_filters(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("清空筛选会修改仪表盘配置。确认执行请加 --yes。")
    scope = args.scope
    if scope not in {"applicable", "stale", "all", "disabled"}:
        raise CliError("筛选清空范围只支持 applicable/stale/all/disabled。")
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        state = load_dashboard_state(connection, dashboard_key)
        table_keys = resolve_dashboard_filter_table_keys(connection, dashboard_key, args.table)
        status = dashboard_filter_status(
            connection,
            state,
            table_keys,
            restrict_to_table_keys=bool(args.table),
        )
        if scope == "all":
            remove_ids = {item["id"] for item in status["filters"] if item["id"]}
        elif scope == "applicable":
            remove_ids = {item["id"] for item in status["applicableFilters"] if item["id"]}
        elif scope == "stale":
            remove_ids = {item["id"] for item in status["staleFilters"] if item["id"]}
        else:
            remove_ids = {item["id"] for item in status["disabledFilters"] if item["id"]}
        filters = [item for item in state.get("filters", []) if isinstance(item, dict)]
        removed_filters = [
            item
            for item in status["filters"]
            if item["id"] in remove_ids
        ]
        state["filters"] = [item for item in filters if str(item.get("id", "")) not in remove_ids]
        save_dashboard_state(connection, state, dashboard_key)
        table_key = table_keys[0] if len(table_keys) == 1 else ""
        resolve_table_name = _table_display_name_resolver(connection)
        table_names = [resolve_table_name(item) for item in table_keys]
        return {
            "dashboard": dashboard_key,
            "scope": scope,
            "tableKey": table_key,
            "tableName": table_names[0] if table_key else "",
            "sourceTableKeys": table_keys,
            "sourceTableNames": table_names,
            "removedFilters": removed_filters,
            "removedCount": len(removed_filters),
            "remainingFilters": len(state.get("filters", [])),
        }

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-clear-filters",
            object_type="dashboard",
            object_key=dashboard_key,
            action="clear-filters",
            version_dashboard_key=dashboard_key,
            details={"scope": scope, "tableRef": str(args.table or "")},
            mutation=mutation,
        )
        result = outcome.value or {
            "dashboard": dashboard_key,
            "scope": scope,
            "tableKey": "",
            "tableName": "",
            "sourceTableKeys": [],
            "sourceTableNames": [],
            "removedFilters": [],
            "removedCount": 0,
            "remainingFilters": len(load_dashboard_state(connection, dashboard_key).get("filters", [])),
        }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_list_relationships(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        relationships = load_relationships(connection)
        navigation = load_navigation(connection)
        usage_by_key = find_relationship_widget_usage_by_key(connection, relationships, include_scope=False)
    name_by_table = {module["tableKey"]: module["name"] for module in navigation if module["type"] == "table"}
    payload = [
        {
            **relation,
            "leftTableName": name_by_table.get(relation["leftTableKey"], relation["leftTableKey"]),
            "rightTableName": name_by_table.get(relation["rightTableKey"], relation["rightTableKey"]),
            "usedByWidgets": usage_by_key.get(relation["relationKey"], []),
        }
        for relation in relationships
    ]
    print_payload(payload, args.json)


def command_link_relationship_widgets(args: argparse.Namespace) -> None:
    with closing(open_connection(args.db)) as connection:
        ensure_dashboard_tables(connection)
        ensure_relationship_table(connection)
        relationships = load_relationships(connection, relation_key=args.relationship or None)
        if args.relationship and not relationships:
            raise CliError(f"未找到数据源关系：{args.relationship}")
        if not args.include_disabled:
            relationships = [item for item in relationships if item.get("enabled")]
        dashboard_key = resolve_dashboard_key(connection, args.dashboard) if args.dashboard else ""
        plan, updates = build_relationship_widget_link_plan(
            connection, relationships, dashboard_key=dashboard_key, relation_key=args.relationship,
        )
        payload = {
            "dryRun": not args.yes,
            "relationshipFilter": args.relationship,
            "dashboardFilter": dashboard_key,
            **plan,
        }
        if args.yes:
            outcome = cli_audited_mutation(
                args,
                connection,
                request_prefix="dashboard-link-relationship-widgets",
                object_type="dashboard-widget-batch",
                object_key=dashboard_key or "all",
                action="link-relationships",
                version_dashboard_key=tuple(dict.fromkeys(item["dashboardKey"] for item in plan["matches"])),
                details={
                    "dashboardRef": str(args.dashboard or ""),
                    "relationshipRef": str(args.relationship or ""),
                    "includeDisabled": bool(args.include_disabled),
                },
                mutation=lambda target: apply_relationship_widget_link_plan(target, updates),
            )
            payload["updatedWidgets"] = int(outcome.value or 0)
            payload["audit"] = outcome.receipt()
    if args.yes:
        payload["payloadRefreshed"] = refresh_payload_files(args.db)
    print_payload(payload, args.json)


def parse_cli_json_object(value: str, label: str) -> dict[str, Any]:
    if not str(value or "").strip():
        return {}
    payload = decode_json_or_default(value, None)
    if not isinstance(payload, dict):
        raise CliError(f"{label}必须是 JSON 对象。")
    return payload


def command_list_connectors(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        connectors = load_connectors(connection)
        if args.type:
            connectors = [item for item in connectors if item["type"] == args.type]
        if args.status:
            connectors = [item for item in connectors if item["status"] == args.status]
    print_payload({"connectors": connectors, "count": len(connectors)}, args.json)


def command_save_connector(args: argparse.Namespace) -> None:
    connector_type = str(args.type or FILE_CONNECTOR_TYPE).strip().lower()
    status = args.status if args.status in VALID_CONNECTOR_STATUSES else "draft"
    config = parse_cli_json_object(args.config, "连接器配置")
    schedule = parse_cli_json_object(args.schedule, "同步计划")
    assert_connector_save_allowed(connector_type, schedule)
    if args.endpoint:
        config["endpoint"] = args.endpoint
    if args.import_mode:
        if args.import_mode not in VALID_CONNECTOR_IMPORT_MODES:
            raise CliError(f"不支持的连接器导入方式：{args.import_mode}")
        config["importMode"] = args.import_mode
    if args.table:
        with closing(open_connection(args.db)) as connection:
            config["targetTableKey"] = resolve_table_key(connection, args.table)
    if args.unique_field:
        config["uniqueFields"] = args.unique_field
    if args.conflict_rule:
        config["conflictRule"] = args.conflict_rule
    connector_key = normalize_connector_key(args.id or args.name)
    timestamp = datetime.now().isoformat(timespec="seconds")
    with closing(open_connection(args.db)) as connection:
        ensure_connector_table(connection)
        existing = read_connector_edit_metadata(connection, connector_key, with_sort=True)
        sort = (
            args.sort
            if args.sort is not None
            else int(existing["排序"])
            if existing
            else next_sort(connection, CONNECTOR_TABLE)
        )
        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            upsert_connector_settings(
                target,
                connector_key,
                name=args.name,
                connector_type=connector_type,
                provider=args.provider,
                status=status,
                config=config,
                schedule=schedule,
                sort=sort,
                created_at=existing["创建时间"] if existing else timestamp,
                updated_at=timestamp,
            )
            return next(item for item in load_connectors(target) if item["connectorKey"] == connector_key)

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="connector-save",
            object_type="connector",
            object_key=connector_key,
            action="upsert",
            details={
                "connectorType": connector_type,
                "status": status,
                "provider": args.provider,
                "intentDigest": cli_intent_digest({
                    "name": args.name,
                    "config": config,
                    "schedule": schedule,
                    "sort": sort,
                }),
            },
            mutation=mutation,
        )
        connector = outcome.value or next(
            item for item in load_connectors(connection) if item["connectorKey"] == connector_key
        )
    payload_refreshed, warnings = refresh_payload_files_after_commit(
        args.db,
        action_label="连接器配置保存",
    )
    print_payload({
        "savedConnector": connector_key,
        "connector": connector,
        "committed": True,
        "payloadRefreshed": payload_refreshed,
        "warnings": warnings,
        "audit": outcome.receipt(),
    }, args.json)


def command_remove_connector(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("删除连接器配置需要加 --yes 确认。")
    connector_ref = str(args.connector).strip()
    with closing(open_connection(args.db)) as connection:
        ensure_connector_table(connection)
        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            connector_key = read_connector_delete_key(target, connector_ref, match_name=True)
            if connector_key is None:
                raise CliError(f"未找到连接器：{connector_ref}")
            rows = delete_connector_settings(target, connector_key)
            return {"connectorKey": connector_key, "rows": rows}

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="connector-delete",
            object_type="connector",
            object_key=connector_ref,
            action="delete",
            details={"connectorRef": connector_ref},
            mutation=mutation,
        )
        result = outcome.value or {"connectorKey": connector_ref, "rows": 0}
    payload_refreshed, warnings = refresh_payload_files_after_commit(
        args.db,
        action_label="连接器配置删除",
    )
    print_payload({
        "removedConnector": result["connectorKey"],
        "rows": result["rows"],
        "committed": True,
        "payloadRefreshed": payload_refreshed,
        "warnings": warnings,
        "audit": outcome.receipt(),
    }, args.json)


def command_sync_connector(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("同步连接器会写入或更新数据表，需要加 --yes 确认。")
    try:
        with closing(open_connection(args.db)) as connection:
            ensure_connector_table(connection)
            connector = next(
                (
                    item
                    for item in load_connectors(connection)
                    if item["connectorKey"] == args.connector or item["name"] == args.connector
                ),
                None,
            )
            if connector is None:
                raise CliError(f"未找到连接器：{args.connector}")
            connector_key = str(connector["connectorKey"])
            request_key = cli_audit_request_key(args, "connector-sync")
            user_workspace_key, workspace_key, _ = cli_current_audit_scope(args)
            descriptor = cli_workspace_storage_descriptor(args.db)
            prepared_import = prepare_connector_sync(
                connector_key,
                connection=connection,
                request_key=request_key,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
                project_root=ROOT,
                import_engine=workspace_store(descriptor, project_root=ROOT).import_engine(),
            )
            import_mode = str(prepared_import["action"])
        recovery_snapshot = None
        if import_mode == "replace":
            recovery_snapshot = cli_recovery_snapshot(
                args,
                request_key=request_key,
                reason="before-connector-replace",
                label=f"连接器替换整表前 · {connector['name']}",
            )
        with closing(open_connection(args.db)) as connection:
            outcome = cli_audited_mutation(
                args,
                connection,
                request_prefix="connector-sync",
                request_key=request_key,
                object_type="connector",
                object_key=connector_key,
                action="sync",
                details={
                    "connectorType": connector["type"],
                    "importMode": import_mode,
                    **({
                        "recoverySnapshotKey": recovery_snapshot["snapshotKey"],
                        "recoverySnapshotDigest": recovery_snapshot["manifestSha256"],
                    } if recovery_snapshot else {}),
                },
                mutation=lambda target: run_connector_sync(
                    connector_key,
                    connection=target,
                    request_key=request_key,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    project_root=ROOT,
                    prepared=prepared_import,
                ),
            )
            result = outcome.value or connector_sync_result_for_request(
                connection,
                connector_key,
                request_key,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
            )
        with closing(open_connection(args.db)) as postprocess_connection:
            enriched_result, postprocess_warnings = complete_connector_sync_postprocess(
                postprocess_connection,
                prepared_import,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
            )
        result["importResult"] = enriched_result
    except ImportValidationError as error:
        payload = {"error": str(error), **error.details}
        print_payload(payload, args.json)
        raise SystemExit(1)
    payload_refreshed, warnings = refresh_payload_files_after_commit(
        args.db,
        action_label="连接器同步",
    )
    print_payload({
        "connectorSync": result,
        "committed": True,
        "payloadRefreshed": payload_refreshed,
        "warnings": [*postprocess_warnings, *warnings],
        **({"recoverySnapshot": cli_recovery_snapshot_receipt(recovery_snapshot)} if recovery_snapshot else {}),
        "audit": outcome.receipt(),
    }, args.json)


def command_add_relationship(args: argparse.Namespace) -> None:
    if args.join_type not in VALID_RELATION_JOIN_TYPES:
        raise CliError(f"不支持的连接类型：{args.join_type}")
    timestamp = datetime.now().isoformat(timespec="seconds")
    request_key = cli_audit_request_key(args, "relationship-add")
    with closing(open_connection(args.db)) as connection:
        ensure_relationship_table(connection)
        left_table_key = resolve_table_key(connection, args.left_table)
        right_table_key = resolve_table_key(connection, args.right_table)
        if left_table_key == right_table_key:
            raise CliError("左表和右表不能是同一张表。")
        left_columns = table_data_columns(connection, left_table_key)
        right_columns = table_data_columns(connection, right_table_key)
        mappings = normalize_relation_mappings(args.map, left_columns, right_columns)
        relation_filters = normalize_relation_filters(
            [parse_relationship_filter(item) for item in args.relation_filter],
            left_columns,
            right_columns,
        )
        if any(item["side"] != "right" for item in relation_filters):
            raise CliError("关系级限定条件当前只支持右表")
        pre_aggregation = normalize_pre_aggregation(
            {
                "side": "right",
                "measures": [parse_pre_aggregation_measure(item) for item in args.pre_aggregate],
            } if args.pre_aggregate else None,
            mappings,
            right_columns,
        )
        contract_error = relationship_contract_error(
            connection,
            left_table_key,
            right_table_key,
            mappings,
            join_type=args.join_type,
            relation_filters=relation_filters,
            pre_aggregation=pre_aggregation,
            validation=None,
        )
        if contract_error:
            raise CliError(contract_error)
        relation_key = args.id.strip() or f"rel_{uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:16]}"
        resolve_table_name = _table_display_name_resolver(connection)
        name = args.name.strip() or f"{resolve_table_name(left_table_key)} -> {resolve_table_name(right_table_key)}"
        sort = next_sort(connection, RELATION_TABLE)
        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            if relationship_key_exists(target, relation_key):
                raise CliError(f"关系键已存在：{relation_key}")
            relation = {
                "relationKey": relation_key,
                "name": name,
                "leftTableKey": left_table_key,
                "rightTableKey": right_table_key,
                "fieldMappings": mappings,
                "relationFilters": relation_filters,
                "preAggregation": pre_aggregation,
                "validation": None,
                "joinType": args.join_type,
                "enabled": not args.disabled,
            }
            persist_relationship(target, relation, sort=sort, created_at=timestamp, timestamp=timestamp)
            return {"relationKey": relation_key}

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="relationship-add",
            request_key=request_key,
            object_type="relationship",
            object_key=relation_key,
            action="create",
            details={
                "leftTableKey": left_table_key,
                "rightTableKey": right_table_key,
                "joinType": args.join_type,
                "enabled": not args.disabled,
                "intentDigest": cli_intent_digest({
                    "name": name,
                    "mappings": mappings,
                    "relationFilters": relation_filters,
                    "preAggregation": pre_aggregation,
                }),
            },
            mutation=mutation,
        )
    refresh_payload_files(args.db)
    print_payload(
        {
            "addedRelationship": relation_key,
            "name": name,
            "leftTableKey": left_table_key,
            "rightTableKey": right_table_key,
            "fieldMappings": mappings,
            "relationFilters": relation_filters,
            "preAggregation": pre_aggregation,
            "joinType": args.join_type,
            "enabled": not args.disabled,
            "audit": outcome.receipt(),
        },
        args.json,
    )


def command_remove_relationship(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("删除数据源关系需要确认。请加 --yes。")
    with closing(open_connection(args.db)) as connection:
        ensure_relationship_table(connection)
        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            relationship = load_relationship(target, args.relation_id)
            if relationship is None:
                raise CliError(f"未找到数据源关系：{args.relation_id}")
            usage = find_relationship_widget_usage(target, relationship, include_scope=False)
            if usage and not args.force:
                sample = "、".join(f"{item['dashboardName']}.{item['title']}" for item in usage[:5])
                raise CliError(f"关系正在被 {len(usage)} 个看板组件使用：{sample}。如确认只删除关系元数据并保留组件独立配置，请加 --force。")
            rows = delete_relationship(target, args.relation_id)
            return {"usage": usage, "rows": rows}

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="relationship-delete",
            object_type="relationship",
            object_key=args.relation_id,
            action="delete",
            details={"force": bool(args.force)},
            mutation=mutation,
        )
        result = outcome.value or {"usage": [], "rows": 0}
    refresh_payload_files(args.db)
    print_payload({
        "removedRelationship": args.relation_id,
        "affectedWidgets": result["usage"],
        "force": args.force,
        "audit": outcome.receipt(),
    }, args.json)


def command_preview_relationship(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        (
            left_table_key, right_table_key, mappings, join_type, relation_filters, pre_aggregation, _,
        ) = resolve_relationship_inputs(
            args, connection, missing_tables_error="预览未保存关系时，需要 --left-table 和 --right-table。",
        )
        try:
            payload = build_relationship_preview(
                connection,
                left_table_key,
                right_table_key,
                mappings,
                join_type=join_type,
                sample_limit=args.limit,
                relation_filters=relation_filters,
                pre_aggregation=pre_aggregation,
            )
        except ValueError as error:
            raise CliError(str(error)) from error
    print_payload(payload, args.json)


def resolve_relationship_inputs(
    args: argparse.Namespace,
    connection: sqlite3.Connection,
    *,
    missing_tables_error: str = "未指定已保存关系时，需要 --left-table 和 --right-table。",
) -> tuple[str, str, list[dict[str, str]], str, list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    relation = None
    if getattr(args, "relationship", ""):
        ensure_relationship_table(connection)
        relation = load_relationship(connection, args.relationship)
        if relation is None:
            raise CliError(f"未找到数据源关系：{args.relationship}")
        left_table_key = relation["leftTableKey"]
        right_table_key = relation["rightTableKey"]
        mappings = relation["fieldMappings"]
        join_type = relation["joinType"]
        relation_filters = relation.get("relationFilters", [])
        pre_aggregation = relation.get("preAggregation")
        validation = relation.get("validation")
        talent_sync = relation.get("talentSync")
    else:
        if not args.left_table or not args.right_table:
            raise CliError(missing_tables_error)
        left_table_key = resolve_table_key(connection, args.left_table)
        right_table_key = resolve_table_key(connection, args.right_table)
        left_columns = table_data_columns(connection, left_table_key)
        right_columns = table_data_columns(connection, right_table_key)
        mappings = normalize_relation_mappings(args.map, left_columns, right_columns)
        join_type = args.join_type
        relation_filters = normalize_relation_filters(
            [parse_relationship_filter(item) for item in args.relation_filter], left_columns, right_columns,
        )
        pre_aggregation = normalize_pre_aggregation(
            {"side": "right", "measures": [parse_pre_aggregation_measure(item) for item in args.pre_aggregate]}
            if args.pre_aggregate else None,
            mappings,
            right_columns,
        )
        validation = None
        talent_sync = None
    contract_error = relationship_contract_error(
        connection,
        left_table_key,
        right_table_key,
        mappings,
        join_type=join_type,
        talent_sync=talent_sync,
        relation_filters=relation_filters,
        pre_aggregation=pre_aggregation,
        validation=validation,
    )
    if contract_error:
        raise CliError(contract_error)
    return left_table_key, right_table_key, mappings, join_type, relation_filters, pre_aggregation, relation


def parse_relationship_filter(raw_filter: str) -> dict[str, Any]:
    parts = raw_filter.split(":", 3)
    if len(parts) == 4:
        side, field, operator, value = parts
    elif len(parts) == 3:
        side = ""
        field, operator, value = parts
    elif len(parts) == 2:
        side = ""
        field, operator = parts
        value = ""
    else:
        raise CliError(f"跨表筛选格式错误：{raw_filter}，应为 left:字段:操作符:值 或 字段:操作符:值")
    return {
        "side": side.strip(),
        "field": field.strip(),
        "operator": operator.strip(),
        "value": value.strip(),
        "enabled": True,
    }


def parse_pre_aggregation_measure(raw_measure: str) -> dict[str, str]:
    text = str(raw_measure or "").strip()
    if not text:
        raise CliError("预聚合字段不能为空")
    field, separator, aggregation = text.rpartition(":")
    if not separator or aggregation not in VALID_PRE_AGGREGATIONS:
        field = text
        aggregation = "sum"
    return {"field": field.strip(), "aggregation": aggregation.strip(), "outputField": field.strip()}


def command_query_relationship(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        (
            left_table_key, right_table_key, mappings, join_type, relation_filters, pre_aggregation, _,
        ) = resolve_relationship_inputs(args, connection)
        try:
            group_fields = [parse_relationship_field_ref(item) for item in args.group]
            measure = parse_relationship_field_ref(args.measure) if args.measure else None
            filters = [parse_relationship_filter(item) for item in args.filter]
            payload = build_relationship_query(
                connection,
                left_table_key,
                right_table_key,
                mappings,
                group_fields=group_fields,
                measure=measure,
                aggregation=args.agg,
                join_type=join_type,
                filters=filters,
                limit=args.limit,
                sort_by=args.sort_by,
                sort_direction=args.sort_direction,
                relation_filters=relation_filters,
                pre_aggregation=pre_aggregation,
                minimum_group_count=args.minimum_group_count,
            )
        except ValueError as error:
            raise CliError(str(error)) from error
    print_payload(payload, args.json)


def export_config(connection: sqlite3.Connection) -> dict[str, Any]:
    prepare_config_schema(connection, ensure_dashboard_defaults=False)
    return {
        "schemaVersion": CONFIG_SCHEMA_VERSION,
        "exportedAt": datetime.now().isoformat(timespec="seconds"),
        "database": DB_PATH.name,
        "tables": export_config_tables(connection),
    }


def command_export_config(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        payload = export_config(connection)
    output_path = args.output
    write_json_file(output_path, payload)
    print_payload({"exported": str(output_path), "tables": list(payload["tables"].keys())}, args.json)


def command_apply_config(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("导入配置会覆盖现有配置表。确认执行请加 --yes。")
    config = read_json_file(args.input)
    try:
        tables = validated_config_tables(config)
    except InvalidConfigPayload as error:
        if error.table_name is None:
            raise CliError(f"{error}。") from error
        raise CliError(f"配置表内容必须是对象数组：{error.table_name}") from error
    request_key = cli_audit_request_key(args, "config-apply")
    recovery_snapshot = cli_recovery_snapshot(
        args,
        request_key=request_key,
        reason="before-config-apply",
        label=f"应用配置前 · {args.input.name}",
    )

    def mutation(connection: sqlite3.Connection) -> dict[str, int]:
        prepare_config_schema(connection, ensure_dashboard_defaults=False)
        try:
            restored = restore_config_tables(connection, tables, normalize_connector_json_nulls=False)
        except MissingConfigTableError as error:
            raise CliError(f"配置表不存在，无法导入：{error.table_name}") from error
        config_errors, _ = validate_config(connection, initialize_schema=False)
        if config_errors:
            raise CliError("配置校验失败：" + "；".join(config_errors[:12]))
        return restored

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="config-apply",
            request_key=request_key,
            object_type="configuration",
            object_key="metadata-tables",
            action="apply",
            details={
                "filename": args.input.name,
                "contentDigest": hashlib.sha256(args.input.read_bytes()).hexdigest(),
                "tableNames": sorted(str(key) for key in config["tables"]),
                "recoverySnapshotKey": recovery_snapshot["snapshotKey"],
                "recoverySnapshotDigest": recovery_snapshot["manifestSha256"],
            },
            mutation=mutation,
        )
        restored = outcome.value or {}
    payload_refreshed, warnings = refresh_payload_files_after_commit(
        args.db,
        action_label="配置应用",
    )
    print_payload({
        "restored": restored,
        "committed": True,
        "payloadRefreshed": payload_refreshed,
        "warnings": warnings,
        "recoverySnapshot": cli_recovery_snapshot_receipt(recovery_snapshot),
        "audit": outcome.receipt(),
    }, args.json)


def command_preferences(args: argparse.Namespace) -> None:
    updates: dict[str, Any] = {}
    if args.require_delete_name is not None:
        updates["requireDeleteNameConfirmation"] = bool(args.require_delete_name)
    if args.auto_save_on_switch is not None:
        updates["autoSaveDashboardOnSwitch"] = bool(args.auto_save_on_switch)
    if args.agent_manage_ai_assets is not None:
        updates["agentCanManageGeneratedAssets"] = bool(args.agent_manage_ai_assets)
    if args.agent_manage_manual_assets is not None:
        updates["agentCanManageManualAssets"] = bool(args.agent_manage_manual_assets)
    if args.theme:
        updates["themeKey"] = str(args.theme).strip()
    user_workspace_key, workspace_key = cli_registered_workspace_scope(args)
    settings = load_workspace_settings_state(ROOT, DB_PATH, user_workspace_key, workspace_key)
    with closing(open_connection(args.db)) as connection:
        theme_palettes = list_theme_palettes(connection)
        connection.commit()
    current = settings["effective"]
    if not updates:
        print_payload(
            {
                "preferences": current,
                "preferenceSettings": settings,
                "savedPreferenceScope": "workspace",
                "themePalettes": theme_palettes,
            },
            args.json,
        )
        return
    preview = {**current, **updates}
    valid_themes = {item["themeKey"] for item in theme_palettes}
    if "themeKey" in updates and preview["themeKey"] not in valid_themes:
        raise CliError(f"主题不存在或未启用：{preview['themeKey']}")
    if not args.yes:
        print_payload(
            {
                "dryRun": True,
                "confirmationRequired": True,
                "preferences": current,
                "preview": preview,
                "savedPreferenceScope": "workspace",
                "themePalettes": theme_palettes,
            },
            args.json,
        )
        return

    workspace_overrides = {**settings["overrides"]["workspace"], **updates}
    audit_spec = AuditEventSpec(
        request_key=cli_audit_request_key(args, "settings-workspace-save"),
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        actor="local-owner",
        role="owner",
        source="cli",
        object_type="settings",
        object_key=workspace_key,
        action="save-workspace",
        details={"scope": "workspace", "keys": sorted(updates)},
    )
    registry_path = credential_database_path(ROOT)
    try:
        with closing(sqlite3.connect(registry_path, timeout=30)) as registry_connection:
            registry_connection.row_factory = sqlite3.Row
            outcome = run_control_plane_audited_mutation(
                registry_connection,
                audit_spec,
                lambda target: save_setting_overrides(
                    ROOT,
                    DB_PATH,
                    user_workspace_key,
                    workspace_key,
                    "workspace",
                    workspace_overrides,
                    connection=target,
                ),
                settings_intent_digest=setting_overrides_intent_digest("workspace", updates),
            )
            registry_connection.commit()
    except AuditRequestConflict as error:
        raise CliError(str(error)) from error
    saved_settings = outcome.value or load_settings_state(
        ROOT, DB_PATH, user_workspace_key, workspace_key
    )
    refresh_payload_files(args.db)
    print_payload(
        {
            "savedPreferences": saved_settings["effective"],
            "preferenceSettings": {**saved_settings, "context": settings["context"]},
            "savedPreferenceScope": "workspace",
            "audit": outcome.receipt(),
        },
        args.json,
    )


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
    left_table_key = str(relationship.get("leftTableKey", "")).strip()
    right_table_key = str(relationship.get("rightTableKey", "")).strip()
    if left_table_key not in table_keys:
        errors.append(f"跨表组件左表不存在：{module_key} -> {left_table_key}")
        left_columns: set[str] = set()
    else:
        left_columns = set(table_columns(connection, left_table_key))
    if right_table_key not in table_keys:
        errors.append(f"跨表组件右表不存在：{module_key} -> {right_table_key}")
        right_columns: set[str] = set()
    else:
        right_columns = set(table_columns(connection, right_table_key))
    if relationship.get("joinType") not in VALID_RELATION_JOIN_TYPES:
        errors.append(f"跨表组件关系类型无效：{module_key} -> {relationship.get('joinType')}")
    mappings = relationship.get("fieldMappings")
    contract_error = relationship_contract_error(
        connection,
        left_table_key,
        right_table_key,
        mappings,
        join_type=str(relationship.get("joinType") or ""),
        talent_sync=relationship.get("talentSync"),
        relation_filters=relationship.get("relationFilters", []),
        pre_aggregation=relationship.get("preAggregation"),
        validation=relationship.get("validation"),
    )
    if contract_error:
        errors.append(f"跨表组件关系合同无效：{module_key} -> {contract_error}")
    if not isinstance(mappings, list) or not mappings:
        errors.append(f"跨表组件字段映射无效：{module_key}")
    else:
        for mapping in mappings:
            if not isinstance(mapping, dict):
                errors.append(f"跨表组件字段映射项无效：{module_key}")
                continue
            left_field = str(mapping.get("leftField", "")).strip()
            right_field = str(mapping.get("rightField", "")).strip()
            if left_columns and left_field not in left_columns:
                errors.append(f"跨表组件左字段不存在：{module_key}.{left_field}")
            if right_columns and right_field not in right_columns:
                errors.append(f"跨表组件右字段不存在：{module_key}.{right_field}")
    aggregation = relationship.get("aggregation")
    if aggregation not in VALID_RELATION_AGGREGATIONS:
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
    if aggregation not in {"count", "match-rate"}:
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


def validate_config(
    connection: sqlite3.Connection,
    *,
    initialize_schema: bool = True,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if initialize_schema:
        ensure_config_schema(connection)
    columns_for = cache(lambda table: frozenset(table_columns(connection, table)))
    for table_name in CONFIG_TABLES:
        if not table_exists(connection, table_name):
            errors.append(f"缺少配置表：{table_name}")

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

    allowed_relationship_table_keys = relationship_table_keys(connection, table_keys)

    query_columns_for = cache(lambda table: frozenset(queryable_analysis_field_names(
        connection, table, list(columns_for(table)) if table in table_keys else [])))

    if table_exists(connection, TABLE_FIELD_TABLE):
        rows = connection.execute(
            f'SELECT "数据表键", "字段名" FROM {quote_identifier(TABLE_FIELD_TABLE)}'
        ).fetchall()
        for row in rows:
            table_key = row["数据表键"]
            if table_key not in table_keys:
                warnings.append(f"字段配置引用了未导航的数据表：{table_key}")
            if row["字段名"] not in columns_for(table_key):
                errors.append(f"字段配置引用不存在字段：{table_key}.{row['字段名']}")

    view_table_keys: dict[str, str] = {}
    if table_exists(connection, TABLE_VIEW_TABLE):
        rows = connection.execute(
            f'SELECT "视图键", "数据表键", "配置JSON" FROM {quote_identifier(TABLE_VIEW_TABLE)}'
        ).fetchall()
        for row in rows:
            view_table_keys[str(row["视图键"])] = str(row["数据表键"])
            if row["数据表键"] not in table_keys:
                errors.append(f"表格视图引用不存在数据表：{row['视图键']} -> {row['数据表键']}")
            config = decode_json_or_default(row["配置JSON"], None)
            if not isinstance(config, dict):
                errors.append(f"表格视图配置 JSON 无效：{row['视图键']}")
                continue
            columns = query_columns_for(row["数据表键"])
            raw_columns = config.get("columns")
            if isinstance(raw_columns, list):
                for field in raw_columns:
                    if str(field) not in columns:
                        errors.append(f"表格视图显示字段不存在：{row['视图键']}.{field}")
            for item in view_filters_from_config(
                {"config": config, "tableKey": row["数据表键"], "viewKey": row["视图键"]},
                list(columns),
            ):
                if item["field"] not in columns:
                    errors.append(f"表格视图筛选字段不存在：{row['视图键']}.{item['field']}")
            for item in view_sort_from_config(
                {"config": config, "tableKey": row["数据表键"], "viewKey": row["视图键"]},
                list(columns),
            ):
                if item["field"] not in columns:
                    errors.append(f"表格视图排序字段不存在：{row['视图键']}.{item['field']}")

    if table_exists(connection, IMPORT_POLICY_TABLE):
        rows = connection.execute(
            f'SELECT "数据表键", "唯一键JSON" FROM {quote_identifier(IMPORT_POLICY_TABLE)}'
        ).fetchall()
        for row in rows:
            fields = decode_json_or_default(row["唯一键JSON"], None)
            if not isinstance(fields, list):
                errors.append(f"导入策略唯一键 JSON 无效：{row['数据表键']}")
                continue
            columns = columns_for(row["数据表键"])
            for field in fields:
                if field not in columns:
                    errors.append(f"导入策略唯一键字段不存在：{row['数据表键']}.{field}")

    if table_exists(connection, RELATION_TABLE):
        rows = read_relationship_validation_rows(connection)
        for row in rows:
            relation_key = row["关系键"]
            left_table_key = row["左数据表键"]
            right_table_key = row["右数据表键"]
            if left_table_key not in allowed_relationship_table_keys:
                errors.append(f"数据源关系左表不存在或未导航：{relation_key} -> {left_table_key}")
                left_columns = set()
            else:
                left_columns = columns_for(left_table_key)
            if right_table_key not in allowed_relationship_table_keys:
                errors.append(f"数据源关系右表不存在或未导航：{relation_key} -> {right_table_key}")
                right_columns = set()
            else:
                right_columns = columns_for(right_table_key)
            if row["连接类型"] not in VALID_RELATION_JOIN_TYPES:
                errors.append(f"数据源关系连接类型无效：{relation_key} -> {row['连接类型']}")
            mappings, scope = decode_stored_relationship_fields(row, relation_key, errors)
            contract_error = relationship_contract_error(
                connection,
                left_table_key,
                right_table_key,
                mappings,
                join_type=str(row["连接类型"] or ""),
                talent_sync=scope.get("talentSync"),
                relation_filters=scope.get("relationFilters", []),
                pre_aggregation=scope.get("preAggregation"),
                validation=scope.get("validation"),
            )
            if contract_error:
                errors.append(f"数据源关系合同无效：{relation_key} -> {contract_error}")
            for mapping in mappings if isinstance(mappings, list) else []:
                if not isinstance(mapping, dict):
                    errors.append(f"数据源关系字段映射项无效：{relation_key}")
                    continue
                left_field = str(mapping.get("leftField", "")).strip()
                right_field = str(mapping.get("rightField", "")).strip()
                if left_columns and left_field not in left_columns:
                    errors.append(f"数据源关系左字段不存在：{relation_key}.{left_field}")
                if right_columns and right_field not in right_columns:
                    errors.append(f"数据源关系右字段不存在：{relation_key}.{right_field}")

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

    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        rows = connection.execute(
            f'SELECT "模块键", "标题", "数据源键", "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}'
        ).fetchall()
        for row in rows:
            if row["数据源键"] and row["数据源键"] not in table_keys:
                errors.append(f"仪表盘组件引用不存在数据源：{row['标题']} -> {row['数据源键']}")
            try:
                config = decode_stored_json(row["配置JSON"])
            except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
                config = None
            if not isinstance(config, dict):
                errors.append(f"仪表盘组件配置 JSON 无效：{row['模块键']}")
                continue
            if config.get("dataMode") == "relationship":
                relationship_widget_warnings: list[str] = []
                validate_relationship_widget_config(
                    connection,
                    row["模块键"],
                    config,
                    allowed_relationship_table_keys,
                    relationship_widget_warnings,
                )
                warnings.extend(relationship_widget_warnings)
            else:
                view_key = str(config.get("viewKey", "") or "").strip()
                if config.get("dataMode") == "view" and not view_key:
                    errors.append(f"视图模式仪表盘组件缺少 viewKey：{row['模块键']}")
                source_columns = columns_for(row["数据源键"]) if row["数据源键"] in table_keys else set()
                analysis_columns = query_columns_for(row["数据源键"]) if row["数据源键"] in table_keys else set()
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

    if table_exists(connection, DASHBOARD_CONFIG_TABLE):
        row = read_dashboard_config_row(connection, 'default')
        if row:
            config = decode_json_or_default(row["配置JSON"], None)
            if not isinstance(config, dict):
                errors.append("默认仪表盘配置 JSON 无效")

    return errors, warnings


def command_validate_config(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        errors, warnings = validate_config(connection)
    payload = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
    }
    print_payload(payload, args.json)
    if errors:
        raise SystemExit(1)


def command_query(args: argparse.Namespace) -> None:
    if args.agg not in VALID_AGGREGATIONS:
        raise CliError(f"不支持的聚合方式：{args.agg}")
    with open_connection(args.db) as connection:
        table_key = resolve_table_key(connection, args.table)
        payload: dict[str, Any] = {
            "mode": "aggregate",
            "groupFields": args.group,
            "aggregation": args.agg,
            "measure": args.measure,
            "filters": [parse_table_query_filter(item) for item in args.filter],
            "limit": args.limit,
        }
        if args.sort:
            field, _, direction = args.sort.partition(":")
            payload["sort"] = [{"field": field, "direction": direction or "desc"}]
        result = build_generic_table_query(connection, table_key, payload)
        payload = {
            "tableKey": table_key,
            "sqlShape": {
                "groups": args.group,
                "measure": args.measure,
                "aggregation": args.agg,
                "filters": args.filter,
                "limit": result["limit"],
            },
            "metricName": result.get("metricName", ""),
            "rows": result["rows"],
        }
    print_payload(payload, args.json)


def parse_table_query_filter(raw_filter: str) -> dict[str, Any]:
    field, operator, values = parse_filter(raw_filter)
    normalized_operator = normalize_table_filter_operator(operator)
    if normalized_operator in {"empty", "notEmpty"}:
        value: Any = ""
    elif normalized_operator in {"in", "between"}:
        value = values
    else:
        value = values[0] if values else ""
    return {
        "field": field,
        "operator": normalized_operator,
        "value": value,
        "enabled": True,
    }

def parse_widget_filter(raw_filter: str, columns: list[str]) -> dict[str, Any]:
    field, operator, values = parse_filter(raw_filter)
    validate_column(columns, field, "组件筛选字段")
    normalized_operator = normalize_table_filter_operator(operator)
    raw_value = ",".join(values)
    return {
        "id": f"widget-filter-{uuid.uuid4().hex[:10]}",
        "field": field,
        "operator": normalized_operator,
        "value": encode_dashboard_filter_value(normalized_operator, raw_value),
        "enabled": True,
    }


def parse_table_query_group(raw_group: str) -> str | dict[str, str]:
    parts = [item.strip() for item in raw_group.split(":", 2)]
    field = parts[0] if parts else ""
    if not field:
        raise CliError("分组字段不能为空")
    if len(parts) == 1:
        return field
    group: dict[str, str] = {"field": field, "timeGrain": parts[1]}
    if len(parts) == 3 and parts[2]:
        group["alias"] = parts[2]
    return group


def parse_table_query_sort(raw_sort: str) -> dict[str, str]:
    field, _, direction = raw_sort.partition(":")
    field = field.strip()
    if not field:
        raise CliError("排序字段不能为空")
    return {"field": field, "direction": direction.strip().lower() or "asc"}


def command_query_table(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        view = None
        if args.view:
            scoped_table_key = resolve_table_key(connection, args.table) if args.table else ""
            view = resolve_view(connection, args.view, scoped_table_key)
            table_key = view["tableKey"]
            all_columns = table_data_columns(connection, table_key)
            view_columns = view_columns_from_config(view, all_columns)
            view_filters = view_filters_from_config(view, all_columns)
            view_sort = view_sort_from_config(view, all_columns)
            view_search = view_search_from_config(view)
        else:
            if not args.table:
                raise CliError("query-table 需要指定 --table 或 --view。")
            table_key = resolve_table_key(connection, args.table)
            view_columns = []
            view_filters = []
            view_sort = []
            view_search = ""
        cli_filters = [parse_table_query_filter(item) for item in args.filter]
        cli_sort = [parse_table_query_sort(item) for item in args.sort]
        payload = {
            "mode": args.mode,
            "columns": args.column or (view_columns if view and args.mode == "detail" else None),
            "filters": [*view_filters, *cli_filters],
            "sort": cli_sort or (view_sort if args.mode == "detail" else []),
            "search": args.search if args.search is not None else view_search,
            "offset": args.offset,
            "limit": args.limit,
            "groupFields": [parse_table_query_group(item) for item in args.group],
            "measure": args.measure,
            "aggregation": args.agg,
            "metricFormulaText": args.metric_formula,
            "metricFormulaName": args.metric_name,
        }
        result = build_generic_table_query(connection, table_key, payload)
        if view:
            result["viewKey"] = view["viewKey"]
            result["viewName"] = view["name"]
    print_payload({"tableQuery": result}, args.json)


def build_widget_recommendation_payload(
    connection: sqlite3.Connection,
    table_key: str,
    limit: int,
    *,
    navigation: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    columns = table_data_columns(connection, table_key)
    if not columns:
        raise CliError(f"数据表没有可分析字段：{table_key}")
    table_name = table_display_name(connection, table_key, navigation=navigation)
    measures, dimensions = infer_table_field_roles(connection, table_key, columns)
    date_dimensions = [column for column in dimensions if is_date_like_column(column)]
    dimension_summaries = []
    for column in dimensions[: min(len(dimensions), 12)]:
        distinct_count = capped_distinct_count(connection, table_key, column, 501)
        dimension_summaries.append(
            {
                "field": column,
                "distinctCountCapped": distinct_count,
                "isDateLike": is_date_like_column(column),
                "isIdentifier": is_identifier_column(column),
            }
        )

    recommendations: list[dict[str, Any]] = []

    def add_recommendation(
        widget_type: str,
        title: str,
        reason: str,
        dimension: str = "",
        measure: str = "",
        aggregation: str = "count",
        top_n: int | None = 12,
        value_format: str = "",
    ) -> None:
        if len(recommendations) >= limit:
            return
        recommendations.append(
            {
                "type": widget_type,
                "title": title,
                "dimension": dimension,
                "measure": measure,
                "aggregation": aggregation,
                "topN": top_n,
                "valueFormat": value_format or "auto",
                "reason": reason,
                "command": add_widget_command(
                    widget_type,
                    table_key,
                    title,
                    dimension=dimension,
                    measure=measure,
                    aggregation=aggregation,
                    top_n=top_n,
                    value_format=value_format,
                ),
            }
        )

    add_recommendation(
        "metric",
        "记录数",
        "先放一个总记录数，方便确认当前看板筛选后还剩多少明细。",
        aggregation="count",
        top_n=None,
        value_format="plain",
    )

    for measure in measures[:3]:
        add_recommendation(
            "metric",
            f"{measure} 汇总",
            "数值字段适合做指标卡，快速查看总额或总量。",
            measure=measure,
            aggregation="sum",
            top_n=None,
            value_format="auto",
        )

    primary_measure = measures[0] if measures else ""
    low_cardinality_dimensions = [
        item["field"]
        for item in dimension_summaries
        if 1 < int(item["distinctCountCapped"]) <= 30
        and (not item["isIdentifier"] or is_business_dimension_id(str(item["field"])))
        and not item["isDateLike"]
    ]
    broad_dimensions = [
        item["field"]
        for item in dimension_summaries
        if int(item["distinctCountCapped"]) > 1
        and (not item["isIdentifier"] or is_business_dimension_id(str(item["field"])))
        and not item["isDateLike"]
    ]
    if not broad_dimensions:
        broad_dimensions = [
            item["field"]
            for item in dimension_summaries
            if int(item["distinctCountCapped"]) > 1
            and (not item["isIdentifier"] or is_business_dimension_id(str(item["field"])))
        ]

    if primary_measure:
        if date_dimensions:
            add_recommendation(
                "line",
                f"{date_dimensions[0]} {primary_measure}趋势",
                "时间字段适合做趋势图，用来观察金额或数量随时间变化。",
                dimension=date_dimensions[0],
                measure=primary_measure,
                aggregation="sum",
                top_n=30,
            )
        for dimension in broad_dimensions[:3]:
            add_recommendation(
                "bar",
                f"{dimension} {primary_measure}排行",
                "分类字段加数值字段适合做排行图，用来发现贡献最高的类别。",
                dimension=dimension,
                measure=primary_measure,
                aggregation="sum",
                top_n=12,
            )
        for dimension in low_cardinality_dimensions[:2]:
            add_recommendation(
                "pie",
                f"{dimension} {primary_measure}构成",
                "分类数量不多时适合做构成图，看各类别占比。",
                dimension=dimension,
                measure=primary_measure,
                aggregation="sum",
                top_n=10,
            )
    else:
        for dimension in broad_dimensions[:3]:
            add_recommendation(
                "bar",
                f"{dimension} 记录数排行",
                "没有可靠数值指标时，先按分类统计记录数。",
                dimension=dimension,
                aggregation="count",
                top_n=12,
                value_format="plain",
            )

    for dimension in low_cardinality_dimensions[:2]:
        add_recommendation(
            "slicer",
            f"{dimension} 筛选器",
            "常用分类字段适合作为切片器，方便查看时快速筛选其他图表。",
            dimension=dimension,
            aggregation="count",
            top_n=8,
            value_format="plain",
        )

    add_recommendation(
        "table",
        f"{table_name} 明细",
        "明细表方便从汇总结果下钻回原始记录。",
        aggregation="count",
        top_n=None,
    )

    return {
        "tableKey": table_key,
        "tableName": table_name,
        "rows": table_count(connection, table_key),
        "fields": {
            "measures": measures[:10],
            "dimensions": dimensions[:12],
            "dateDimensions": date_dimensions[:6],
            "dimensionSummaries": dimension_summaries,
        },
        "recommendations": recommendations[:limit],
    }


def command_recommend_widgets(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        if args.all and args.table:
            raise CliError("--all 和 --table 不能同时使用")
        if args.all:
            navigation = load_navigation(connection)
            table_modules = [module for module in navigation if module["type"] == "table" and module["tableKey"]]
            tables = []
            skipped = []
            for module in table_modules:
                try:
                    tables.append(build_widget_recommendation_payload(connection, module["tableKey"], args.limit, navigation=navigation))
                except CliError as error:
                    skipped.append({"tableKey": module["tableKey"], "tableName": module["name"], "reason": str(error)})
            payload = {
                "mode": "all",
                "tableCount": len(tables),
                "skipped": skipped,
                "tables": tables,
                "recommendations": [
                    {
                        **recommendation,
                        "tableKey": table["tableKey"],
                        "tableName": table["tableName"],
                    }
                    for table in tables
                    for recommendation in table["recommendations"]
                ],
            }
        else:
            if not args.table:
                raise CliError("请用 --table 明确推荐组件的数据源，或使用 --all 查看全部数据源。")
            table_key = resolve_table_key(connection, args.table)
            payload = build_widget_recommendation_payload(connection, table_key, args.limit)
    print_payload(payload, args.json)


def recommendation_to_widget_args(recommendation: dict[str, Any]) -> argparse.Namespace:
    return argparse.Namespace(
        title=str(recommendation.get("title", "") or ""),
        subtitle=None,
        text_content="",
        dimension=str(recommendation.get("dimension", "") or ""),
        secondary_dimension=str(recommendation.get("secondaryDimension", "") or ""),
        measure=str(recommendation.get("measure", "") or ""),
        secondary_measure=str(recommendation.get("secondaryMeasure", "") or ""),
        agg=str(recommendation.get("aggregation", "") or ""),
        secondary_agg=str(recommendation.get("secondaryAggregation", "") or "sum"),
        histogram_bins=int(recommendation.get("histogramBins") or 12),
        filter=[],
        sort_direction="desc",
        top_n=recommendation.get("topN"),
        value_format=str(recommendation.get("valueFormat", "") or "auto"),
        decimal_places=2,
        table_column_limit=6,
        slicer_display="list",
        slicer_multi_select=False,
        no_slicer_search=False,
        hide_legend=False,
        hide_axis=False,
        show_data_label=False,
        color_palette="default",
        bar_orientation="vertical",
        no_line_smooth=False,
        area_fill=False,
        pie_shape="donut",
        no_cross_filter=False,
        no_drill_down=False,
        global_filter_target=False,
    )


def dashboard_widget_count(connection: sqlite3.Connection, dashboard_key: str) -> int:
    if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
        return 0
    return int(
        connection.execute(
            f'SELECT COUNT(*) FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键" = ?',
            (dashboard_key,),
        ).fetchone()[0]
        or 0
    )














def command_add_recommended_widgets(args: argparse.Namespace) -> None:
    request_key = cli_audit_request_key(args, "dashboard-add-recommended-widgets")
    with closing(open_connection(args.db)) as connection:
        ensure_dashboard_tables(connection)
        dashboard_key = resolve_dashboard_key(connection, args.dashboard)
        if not args.table:
            raise CliError("请用 --table 明确要加入推荐组件的数据源。")
        table_key = resolve_table_key(connection, args.table)
        recommendation_payload = build_widget_recommendation_payload(connection, table_key, args.limit)
        recommendations = recommendation_payload["recommendations"][: args.limit]
        planned_widgets = []
        skipped_widgets = []
        existing_fingerprints = {
            widget["fingerprint"] for widget in existing_dashboard_widgets(connection, dashboard_key)
        }
        timestamp = datetime.now().isoformat(timespec="seconds")
        base_index = dashboard_widget_count(connection, dashboard_key)
        next_sort_value = next_sort(connection, DASHBOARD_WIDGET_TABLE)
        candidate_widget_ids: list[str] = []

        for index, recommendation in enumerate(recommendations):
            widget_type = str(recommendation.get("type", "") or "")
            if widget_type not in VALID_WIDGET_TYPES:
                continue
            widget_id = cli_request_derived_key(
                f"{request_key}:{index + 1}",
                f"{args.id_prefix}-",
                digest_length=16,
            )
            candidate_widget_ids.append(widget_id)
            widget_args = recommendation_to_widget_args(recommendation)
            title, source_key, config = build_widget_config(
                connection,
                widget_type,
                table_key,
                widget_id,
                base_index + len(planned_widgets),
                widget_args,
            )
            fingerprint = widget_semantic_fingerprint(widget_type, source_key, config)
            if not args.allow_duplicates and fingerprint in existing_fingerprints:
                skipped_widgets.append(
                    {
                        "type": widget_type,
                        "title": title,
                        "tableKey": source_key,
                        "reason": "same semantic widget already exists",
                    }
                )
                continue
            existing_fingerprints.add(fingerprint)
            planned_widgets.append(
                {
                    "widgetId": widget_id,
                    "type": widget_type,
                    "title": title,
                    "tableKey": source_key,
                    "reason": recommendation.get("reason", ""),
                    "layout": config.get("layout", {}),
                    "config": config,
                    "sort": next_sort_value + len(planned_widgets) * 10,
                }
            )

        payload = {
            "dryRun": not args.yes,
            "dashboardKey": dashboard_key,
            "tableKey": table_key,
            "tableName": recommendation_payload["tableName"],
            "requestedLimit": args.limit,
            "plannedCount": len(planned_widgets),
            "skippedCount": len(skipped_widgets),
            "plannedWidgets": [
                {key: value for key, value in item.items() if key != "config"}
                for item in planned_widgets
            ],
            "skippedWidgets": skipped_widgets,
        }
        if not args.yes:
            duplicate_flag = " --allow-duplicates" if args.allow_duplicates else ""
            payload["nextCommand"] = (
                f"python bi_cli.py add-recommended-widgets --dashboard {power_shell_arg(dashboard_key)} "
                f"--table {power_shell_arg(table_key)} --limit {args.limit}{duplicate_flag} "
                f"--request-key {power_shell_arg(request_key)} --yes"
            )
            print_payload(payload, args.json)
            return

        def mutation(target: sqlite3.Connection) -> list[str]:
            for item in planned_widgets:
                insert_dashboard_widget(
                    target,
                    (
                        dashboard_key,
                        item["widgetId"],
                        item["title"],
                        item["type"],
                        item["tableKey"],
                        json.dumps(item["config"], ensure_ascii=False, separators=(",", ":")),
                        1,
                        item["sort"],
                        timestamp,
                        timestamp,
                    ),
                )
            return [str(item["widgetId"]) for item in planned_widgets]

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-add-recommended-widgets",
            request_key=request_key,
            object_type="dashboard",
            object_key=dashboard_key,
            action="add-recommended-widgets",
            version_dashboard_key=dashboard_key,
            details={
                "tableKey": table_key,
                "limit": int(args.limit),
                "idPrefix": str(args.id_prefix),
                "allowDuplicates": bool(args.allow_duplicates),
            },
            mutation=mutation,
        )
        added_ids = outcome.value
        if added_ids is None and candidate_widget_ids:
            placeholders = ", ".join("?" for _ in candidate_widget_ids)
            added_ids = [
                str(row[0])
                for row in connection.execute(
                    f'SELECT "模块键" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} '
                    f'WHERE "仪表盘键" = ? AND "模块键" IN ({placeholders})',
                    (dashboard_key, *candidate_widget_ids),
                ).fetchall()
            ]
        elif added_ids is None:
            added_ids = []
        payload["audit"] = outcome.receipt()
    payload_refreshed = refresh_payload_files(args.db)
    payload["dryRun"] = False
    payload["addedCount"] = len(added_ids)
    payload["refreshedPayload"] = payload_refreshed
    payload["payloadRefreshed"] = payload_refreshed
    print_payload(payload, args.json)


def refresh_payload_files(db_path: Path, *, force: bool = False) -> bool:
    if not force and db_path.resolve() != DB_PATH.resolve():
        return False
    with open_connection(db_path) as connection:
        payload = build_payload(connection)
    return bool(write_payload_files(payload, force=force))


def refresh_payload_files_after_commit(
    db_path: Path,
    *,
    action_label: str,
) -> tuple[bool, list[str]]:
    """Keep a committed mutation truthful when derived payload refresh fails."""
    try:
        return refresh_payload_files(db_path), []
    except Exception as error:
        return False, [f"{action_label}已提交，但派生载荷刷新失败：{error}"]


def command_refresh_data(args: argparse.Namespace) -> None:
    refreshed = refresh_payload_files(args.db)
    print_payload({"refreshed": ["api/dashboard-data"] if refreshed else [], "legacyStaticExport": False}, args.json)


def build_widget_config(
    connection: sqlite3.Connection,
    widget_type: str,
    table_key: str,
    widget_id: str,
    widget_index: int,
    args: argparse.Namespace,
    view: dict[str, Any] | None = None,
) -> tuple[str, str, dict[str, Any]]:
    all_columns = table_data_columns(connection, table_key) if table_key else []
    columns = view_columns_from_config(view, all_columns) if view else all_columns
    metric_columns = analysis_field_names(connection, table_key, all_columns) if table_key else []
    measures, dimensions = (
        infer_table_field_roles(connection, table_key, columns) if table_key else ([], [])
    )

    dimension = "" if widget_type in {"metric", "histogram"} else args.dimension or infer_widget_dimension(widget_type, columns, dimensions)
    secondary_dimension = str(getattr(args, "secondary_dimension", "") or "")
    measure = args.measure or ("" if widget_type == "slicer" else measures[0] if measures else "")
    secondary_measure = str(getattr(args, "secondary_measure", "") or "")
    secondary_aggregation = str(getattr(args, "secondary_agg", "") or "sum")
    histogram_bins = max(2, min(50, int(getattr(args, "histogram_bins", 12) or 12)))
    aggregation = args.agg or ("count" if widget_type in {"slicer", "table", "text", "histogram"} else "sum" if measure else "count")
    if aggregation not in VALID_WIDGET_AGGREGATIONS:
        raise CliError(f"不支持的组件聚合方式：{aggregation}")
    if aggregation == "count" and widget_type != "histogram":
        measure = ""
    metric_formula_text = str(getattr(args, "metric_formula", "") or "").strip()
    metric_formula_name = str(getattr(args, "metric_name", "") or "").strip()
    metric_formula_prompt = str(getattr(args, "metric_formula_prompt", "") or "").strip()
    if table_key:
        if dimension:
            validate_column(columns, dimension, "维度字段")
        if secondary_dimension:
            validate_column(columns, secondary_dimension, "系列/层级维度字段")
            if secondary_dimension == dimension:
                raise CliError("主维度和系列/层级维度不能相同")
        if measure:
            validate_column(metric_columns, measure, "指标字段")
        if secondary_measure:
            validate_column(metric_columns, secondary_measure, "第二指标字段")
            if secondary_measure == measure:
                raise CliError("散点图 X/Y 指标不能相同")
        if widget_type in {"stacked-bar", "heatmap"} and not secondary_dimension:
            secondary_dimension = next((field for field in dimensions if field != dimension), "")
            if not secondary_dimension:
                raise CliError("堆叠条形图和热力图需要两个不同维度")
        if widget_type == "scatter" and not secondary_measure:
            secondary_measure = next((field for field in measures if field != measure), "")
            if not measure or not secondary_measure:
                raise CliError("散点图需要两个不同数值指标")
        if widget_type == "histogram" and not measure:
            raise CliError("直方图需要一个数值字段")
        if metric_formula_text:
            if widget_type in {"text", "table", "slicer", "scatter", "histogram"}:
                raise CliError("文本、明细表、切片器、散点图和直方图不支持公式计算")
            try:
                parse_and_validate_formula(metric_formula_text, mode="aggregate", available_fields=set(metric_columns))
            except FormulaError as error:
                raise CliError(f"公式计算无效：{error}") from error
            measure = ""
    if widget_type in {"metric", "histogram"}:
        dimension = ""
    if widget_type in {"text", "table"} and not args.dimension:
        dimension = ""
    if widget_type in {"slicer", "text", "table"} and not args.measure:
        measure = ""
    time_grain = getattr(args, "time_grain", None)
    if time_grain is None:
        time_grain = "month" if widget_type == "line" and dimension and is_date_like_column(dimension) else ""
    if time_grain and time_grain not in VALID_TIME_GRAINS:
        raise CliError("时间粒度只支持 day/month/quarter/year")
    dimension_count = len([field for field in (dimension, secondary_dimension) if field])
    if widget_type in {"metric", "histogram"}:
        dimension_count = 0
    if widget_type == "metric":
        measure_count = 1
    elif widget_type == "histogram":
        measure_count = 1 if measure else 0
    else:
        measure_count = len([field for field in (metric_formula_text or measure, secondary_measure) if field])
        if not measure_count and widget_type not in {"slicer", "text", "table"}:
            measure_count = 1
    capability_check = validate_chart_request(
        widget_type,
        dimension_count=dimension_count,
        measure_count=measure_count,
        registry=CHART_CAPABILITY_REGISTRY,
    )
    if not capability_check["ok"]:
        raise CliError("；".join(issue["message"] for issue in capability_check["issues"]))
    widget_filters = []
    if getattr(args, "filter", None):
        if widget_type == "text":
            raise CliError("文本组件不支持组件筛选")
        widget_filters = [parse_widget_filter(item, columns) for item in args.filter]
    title = args.title or {
        "metric": f"{measure} 汇总" if measure and aggregation != "count" else "记录数",
        "bar": f"{dimension} 分布" if dimension else "柱状图",
        "line": f"{dimension} 趋势" if dimension else "折线图",
        "pie": f"{dimension} 构成" if dimension else "饼图",
        "table": "明细表",
        "text": "文本",
        "slicer": f"{dimension} 筛选器" if dimension else "切片器",
        "stacked-bar": f"{dimension}按{secondary_dimension}构成" if dimension and secondary_dimension else "堆叠条形图",
        "scatter": f"{measure}与{secondary_measure}关系" if measure and secondary_measure else "散点图",
        "heatmap": f"{dimension}与{secondary_dimension}热力" if dimension and secondary_dimension else "热力图",
        "waterfall": f"{dimension}增减贡献" if dimension else "瀑布图",
        "treemap": f"{dimension}层级构成" if dimension else "矩形树图",
        "histogram": f"{measure}分布" if measure else "直方图",
    }[widget_type]
    table_name = table_display_name(connection, table_key, fallback="")
    subtitle = args.subtitle if args.subtitle is not None else (view["name"] if view else table_name)
    config = {
        "schemaVersion": 1,
        "subtitle": subtitle,
        "textContent": args.text_content if widget_type == "text" else "",
        "dataMode": "view" if view else "table",
        "viewKey": view["viewKey"] if view else "",
        "dimension": dimension,
        "secondaryDimension": secondary_dimension,
        "timeGrain": time_grain,
        "measure": measure,
        "secondaryMeasure": secondary_measure,
        "secondaryAggregation": secondary_aggregation,
        "histogramBins": histogram_bins,
        "metricFormulaText": "" if widget_type == "text" else metric_formula_text,
        "metricFormulaName": "" if widget_type == "text" else ((metric_formula_name or title) if metric_formula_text else ""),
        "metricFormulaDraftPrompt": "" if widget_type == "text" else metric_formula_prompt,
        "aggregation": aggregation,
        "sortBy": getattr(args, "sort_by", "metric"),
        "sortDirection": args.sort_direction,
        "topN": args.top_n,
        "valueFormat": args.value_format,
        "decimalPlaces": args.decimal_places,
        "tableColumnLimit": args.table_column_limit,
        "slicerDisplay": args.slicer_display,
        "slicerMultiSelect": args.slicer_multi_select,
        "slicerSearchable": not args.no_slicer_search,
        "filters": widget_filters,
        "showLegend": not args.hide_legend,
        "showAxis": not args.hide_axis,
        "showDataLabel": args.show_data_label,
        "rankingMode": getattr(args, "ranking_mode", "standard"),
        "xAxisTitle": getattr(args, "x_axis_title", ""),
        "yAxisTitle": getattr(args, "y_axis_title", ""),
        "legendTitle": getattr(args, "legend_title", ""),
        "colorPalette": args.color_palette,
        "barOrientation": args.bar_orientation,
        "lineSmooth": not args.no_line_smooth,
        "areaFill": args.area_fill,
        "pieShape": args.pie_shape,
        "crossFilter": not args.no_cross_filter,
        "drillDown": False if widget_type == "slicer" else not args.no_drill_down,
        "globalFilterTarget": args.global_filter_target,
        "layout": default_widget_layout(widget_type, widget_id, widget_index),
    }
    return title, table_key, config


def build_widget_title_from_config(widget_type: str, config: dict[str, Any]) -> str:
    dimension = str(config.get("dimension", "") or "")
    secondary_dimension = str(config.get("secondaryDimension", "") or "")
    measure = str(config.get("measure", "") or "")
    secondary_measure = str(config.get("secondaryMeasure", "") or "")
    aggregation = str(config.get("aggregation", "") or "")
    if widget_type == "metric":
        return "记录数" if aggregation == "count" or not measure else f"{measure} 汇总"
    if widget_type == "line":
        if dimension and measure:
            return f"{dimension} {measure}趋势"
        return f"{dimension} 记录趋势" if dimension else "折线图"
    if widget_type == "bar":
        if dimension and measure:
            return f"{dimension} {measure}排行"
        return f"{dimension} 分布" if dimension else "柱状图"
    if widget_type == "pie":
        if dimension and measure:
            return f"{dimension} {measure}构成"
        return f"{dimension} 构成" if dimension else "饼图"
    if widget_type == "stacked-bar":
        return f"{dimension}按{secondary_dimension}构成" if dimension and secondary_dimension else "堆叠条形图"
    if widget_type == "scatter":
        return f"{measure}与{secondary_measure}关系" if measure and secondary_measure else "散点图"
    if widget_type == "heatmap":
        return f"{dimension}与{secondary_dimension}热力" if dimension and secondary_dimension else "热力图"
    if widget_type == "waterfall":
        return f"{dimension}增减贡献" if dimension else "瀑布图"
    if widget_type == "treemap":
        return f"{dimension}层级构成" if dimension else "矩形树图"
    if widget_type == "histogram":
        return f"{measure}分布" if measure else "直方图"
    if widget_type == "slicer":
        return f"{dimension} 筛选器" if dimension else "切片器"
    if widget_type == "table":
        return "明细表"
    if widget_type == "text":
        return "文本"
    return widget_type or "组件"


def retarget_widget_config_to_table(
    widget_type: str,
    config: dict[str, Any],
    *,
    columns: list[str],
    metric_columns: list[str],
    measures: list[str],
    dimensions: list[str],
    subtitle: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    next_config = dict(config)
    next_config["schemaVersion"] = 1
    next_config["dataMode"] = "table"
    next_config["viewKey"] = ""
    next_config.pop("relationship", None)
    changes: dict[str, Any] = {
        "removedFilters": [],
        "dimensionBefore": str(next_config.get("dimension", "") or ""),
        "measureBefore": str(next_config.get("measure", "") or ""),
        "aggregationBefore": str(next_config.get("aggregation", "") or ""),
    }

    if widget_type in {"metric", "histogram"}:
        next_config["dimension"] = ""
    elif widget_type in {"text", "table"}:
        next_config["dimension"] = ""
    else:
        current_dimension = str(next_config.get("dimension", "") or "")
        if not current_dimension or current_dimension not in columns:
            next_config["dimension"] = infer_widget_dimension(widget_type, columns, dimensions)

    current_aggregation = str(next_config.get("aggregation", "") or "")
    current_measure = str(next_config.get("measure", "") or "")
    if widget_type in {"slicer", "text", "table"}:
        next_config["measure"] = ""
        next_config.setdefault("aggregation", "count")
    elif current_aggregation == "count" and widget_type != "histogram":
        next_config["measure"] = ""
        next_config["aggregation"] = "count"
    elif not current_measure or current_measure not in metric_columns:
        next_measure = measures[0] if measures else ""
        next_config["measure"] = next_measure
        next_config["aggregation"] = (
            current_aggregation
            if current_aggregation in VALID_WIDGET_AGGREGATIONS and current_aggregation != "count" and next_measure
            else "sum" if next_measure else "count"
        )

    if widget_type in {"stacked-bar", "heatmap", "treemap"}:
        current_secondary_dimension = str(next_config.get("secondaryDimension", "") or "")
        if current_secondary_dimension not in columns or current_secondary_dimension == next_config.get("dimension"):
            next_config["secondaryDimension"] = next(
                (field for field in dimensions if field != next_config.get("dimension")),
                "",
            )
    else:
        next_config["secondaryDimension"] = ""
    if widget_type == "scatter":
        current_secondary_measure = str(next_config.get("secondaryMeasure", "") or "")
        if current_secondary_measure not in metric_columns or current_secondary_measure == next_config.get("measure"):
            next_config["secondaryMeasure"] = next(
                (field for field in measures if field != next_config.get("measure")),
                "",
            )
    else:
        next_config["secondaryMeasure"] = ""

    retained_filters = []
    for item in next_config.get("filters") if isinstance(next_config.get("filters"), list) else []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field", "") or "")
        if field and field in columns:
            retained_filters.append(item)
        else:
            changes["removedFilters"].append(field or "<空字段>")
    next_config["filters"] = retained_filters
    next_config["subtitle"] = subtitle
    changes["dimensionAfter"] = str(next_config.get("dimension", "") or "")
    changes["measureAfter"] = str(next_config.get("measure", "") or "")
    changes["aggregationAfter"] = str(next_config.get("aggregation", "") or "")
    changes["titleAfter"] = build_widget_title_from_config(widget_type, next_config)
    return next_config, changes


def command_add_widget(args: argparse.Namespace) -> None:
    if args.type not in VALID_WIDGET_TYPES:
        raise CliError(f"不支持的组件类型：{args.type}")
    request_key = cli_audit_request_key(args, "dashboard-widget-create")
    widget_id = str(args.id or "").strip() or cli_request_derived_key(
        request_key,
        f"{args.type}-",
        digest_length=16,
    )
    dashboard_key = str(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        view = None
        if args.view:
            scoped_table_key = resolve_table_key(connection, args.table) if args.table else ""
            view = resolve_view(connection, args.view, scoped_table_key)
            table_key = view["tableKey"]
        else:
            if args.type != "text" and not args.table:
                raise CliError("非文本组件必须用 --table 明确数据源。")
            table_key = resolve_table_key(connection, args.table) if args.table else ""
        timestamp = datetime.now().isoformat(timespec="seconds")
        existing = connection.execute(
            f'SELECT 1 FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
            (widget_id,),
        ).fetchone()
        if existing:
            raise CliError(f"组件 ID 已存在：{widget_id}")
        widget_index = table_count(connection, DASHBOARD_WIDGET_TABLE)
        title, source_key, config = build_widget_config(connection, args.type, table_key, widget_id, widget_index, args, view=view)
        duplicate_widgets = find_semantic_duplicate_widgets(
            connection,
            dashboard_key,
            args.type,
            source_key,
            config,
        )
        if duplicate_widgets and not args.allow_duplicates:
            duplicate = duplicate_widgets[0]
            raise CliError(
                f"目标仪表盘已有相同口径组件：{duplicate['title']} ({duplicate['widgetId']})。"
                "如确需重复创建，请显式传入 --allow-duplicates。"
            )
        sort = next_sort(connection, DASHBOARD_WIDGET_TABLE)
        insert_dashboard_widget(
            connection,
            (
                dashboard_key,
                widget_id,
                title,
                args.type,
                source_key,
                json.dumps(config, ensure_ascii=False, separators=(",", ":")),
                1,
                sort,
                timestamp,
                timestamp,
            ),
        )
        return {
            "addedWidget": widget_id,
            "dashboardKey": dashboard_key,
            "type": args.type,
            "title": title,
            "tableKey": source_key,
            "dataMode": "view" if args.view else "table",
            "viewKey": view["viewKey"] if view else "",
        }

    intent_fields = (
        "dashboard", "type", "table", "view", "id", "title", "subtitle", "text_content",
        "dimension", "secondary_dimension", "measure", "secondary_measure", "agg", "secondary_agg",
        "histogram_bins", "metric_formula", "metric_name", "metric_formula_prompt", "filter", "sort_by",
        "sort_direction", "time_grain", "top_n", "value_format", "decimal_places", "table_column_limit",
        "slicer_display", "slicer_multi_select", "no_slicer_search", "hide_legend", "hide_axis",
        "show_data_label", "ranking_mode", "x_axis_title", "y_axis_title", "legend_title", "color_palette",
        "bar_orientation", "no_line_smooth", "area_fill", "pie_shape", "no_cross_filter", "no_drill_down",
        "global_filter_target", "allow_duplicates",
    )
    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-widget-create",
            request_key=request_key,
            object_type="dashboard-widget",
            object_key=widget_id,
            action="create",
            version_dashboard_key=dashboard_key,
            details={
                "dashboardKey": dashboard_key,
                "widgetType": args.type,
                "intentDigest": cli_intent_digest({field: getattr(args, field, None) for field in intent_fields}),
            },
            mutation=mutation,
        )
        result = outcome.value
        if result is None:
            row = connection.execute(
                f'SELECT "标题", "图表类型", "数据源键", "配置JSON", "仪表盘键" '
                f'FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
                (widget_id,),
            ).fetchone()
            config = decode_json_or_default(row["配置JSON"], {}) if row else {}
            result = {
                "addedWidget": widget_id,
                "dashboardKey": str(row["仪表盘键"] if row else dashboard_key),
                "type": str(row["图表类型"] if row else args.type),
                "title": str(row["标题"] if row else args.title),
                "tableKey": str(row["数据源键"] if row else args.table),
                "dataMode": str(config.get("dataMode", "table")) if isinstance(config, dict) else "table",
                "viewKey": str(config.get("viewKey", "")) if isinstance(config, dict) else "",
            }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_add_relationship_widget(args: argparse.Namespace) -> None:
    if args.type not in VALID_RELATIONSHIP_WIDGET_TYPES:
        raise CliError(f"不支持的跨表组件类型：{args.type}")
    request_key = cli_audit_request_key(args, "dashboard-relationship-widget-create")
    widget_id = str(args.id or "").strip() or cli_request_derived_key(
        request_key,
        f"relation-{args.type}-",
        digest_length=16,
    )
    with closing(open_connection(args.db)) as connection:
        ensure_dashboard_tables(connection)
        dashboard_key = args.dashboard
        if not dashboard_exists(connection, dashboard_key):
            raise CliError(f"未找到仪表盘：{dashboard_key}")
        (
            left_table_key, right_table_key, mappings, join_type, relation_filters, pre_aggregation, saved_relationship,
        ) = resolve_relationship_inputs(args, connection)
        if not args.relationship:
            saved_relationship = find_saved_relationship_by_signature(
                load_relationships(connection), left_table_key, right_table_key, mappings, join_type,
            )
        group_fields = [parse_relationship_field_ref(item) for item in args.group]
        if args.type in {"bar", "line", "pie"} and not group_fields:
            raise CliError(f"{args.type} 跨表图表至少需要一个 --group。")
        measure = parse_relationship_field_ref(args.measure) if args.measure else None
        try:
            query_result = build_relationship_query(
                connection,
                left_table_key,
                right_table_key,
                mappings,
                group_fields=group_fields,
                measure=measure,
                aggregation=args.agg,
                join_type=join_type,
                minimum_group_count=args.minimum_group_count,
                limit=args.top_n,
                sort_by=args.sort_by,
                sort_direction=args.sort_direction,
                relation_filters=relation_filters,
                pre_aggregation=pre_aggregation,
            )
        except ValueError as error:
            raise CliError(str(error)) from error

        timestamp = datetime.now().isoformat(timespec="seconds")
        widget_index = table_count(connection, DASHBOARD_WIDGET_TABLE)
        group_name = query_result["groups"][0]["outputName"] if query_result["groups"] else ""
        metric_name = query_result["metricName"]
        resolve_table_name = _table_display_name_resolver(connection)
        title = args.title or build_relationship_widget_title(
            resolve_table_name,
            left_table_key,
            right_table_key,
            query_result["groups"],
            query_result["measure"],
            query_result["aggregation"],
        )
        subtitle = args.subtitle if args.subtitle is not None else f"{resolve_table_name(left_table_key)} -> {resolve_table_name(right_table_key)}"
        widget_aggregation = "avg" if args.agg == "match-rate" else "count" if args.agg == "count-distinct" else args.agg
        config = {
            "schemaVersion": 1,
            "dataMode": "relationship",
            "relationship": {
                "leftTableKey": left_table_key,
                "rightTableKey": right_table_key,
                "relationKey": saved_relationship["relationKey"] if saved_relationship else "",
                "relationName": saved_relationship["name"] if saved_relationship else "",
                "fieldMappings": mappings,
                "relationFilters": relation_filters,
                "preAggregation": pre_aggregation,
                "joinType": join_type,
                "groupFields": [{"side": item["side"], "field": item["field"]} for item in query_result["groups"]],
                "measure": (
                    {"side": query_result["measure"]["side"], "field": query_result["measure"]["field"]}
                    if query_result["measure"]
                    else None
                ),
                "aggregation": query_result["aggregation"],
                "minimumGroupCount": query_result["minimumGroupCount"],
            },
            "subtitle": subtitle,
            "dimension": group_name,
            "measure": metric_name,
            "aggregation": widget_aggregation,
            "sortBy": args.sort_by,
            "sortDirection": args.sort_direction,
            "topN": args.top_n,
            "valueFormat": args.value_format,
            "decimalPlaces": args.decimal_places,
            "tableColumnLimit": args.table_column_limit,
            "showLegend": not args.hide_legend,
            "showAxis": not args.hide_axis,
            "showDataLabel": args.show_data_label,
            "rankingMode": args.ranking_mode,
            "xAxisTitle": args.x_axis_title,
            "yAxisTitle": args.y_axis_title,
            "legendTitle": args.legend_title,
            "colorPalette": args.color_palette,
            "barOrientation": args.bar_orientation,
            "lineSmooth": not args.no_line_smooth,
            "areaFill": args.area_fill,
            "pieShape": args.pie_shape,
            "crossFilter": True,
            "drillDown": False,
            "layout": default_widget_layout(args.type, widget_id, widget_index),
        }
        sort = next_sort(connection, DASHBOARD_WIDGET_TABLE)
        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            existing = target.execute(
                f'SELECT 1 FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
                (widget_id,),
            ).fetchone()
            if existing:
                raise CliError(f"组件 ID 已存在：{widget_id}")
            insert_dashboard_widget(
                target,
                (
                    dashboard_key,
                    widget_id,
                    title,
                    args.type,
                    left_table_key,
                    json.dumps(config, ensure_ascii=False, separators=(",", ":")),
                    1,
                    sort,
                    timestamp,
                    timestamp,
                ),
            )
            return {
                "addedWidget": widget_id,
                "dashboardKey": dashboard_key,
                "type": args.type,
                "title": title,
                "tableKey": left_table_key,
                "dataMode": "relationship",
                "rows": query_result["rows"][: min(len(query_result["rows"]), 5)],
            }

        intent_fields = (
            "dashboard", "type", "relationship", "left_table", "right_table", "map", "relation_filter",
            "pre_aggregate", "join_type", "group", "measure", "agg", "minimum_group_count", "id", "title",
            "subtitle", "sort_by", "sort_direction", "top_n", "value_format", "decimal_places",
            "table_column_limit", "hide_legend", "hide_axis", "show_data_label", "ranking_mode", "x_axis_title",
            "y_axis_title", "legend_title", "color_palette", "bar_orientation", "no_line_smooth", "area_fill",
            "pie_shape",
        )
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-relationship-widget-create",
            request_key=request_key,
            object_type="dashboard-widget",
            object_key=widget_id,
            action="create",
            version_dashboard_key=dashboard_key,
            details={
                "dashboardKey": dashboard_key,
                "widgetType": args.type,
                "intentDigest": cli_intent_digest({field: getattr(args, field, None) for field in intent_fields}),
            },
            mutation=mutation,
        )
        result = outcome.value
        if result is None:
            row = connection.execute(
                f'SELECT "仪表盘键", "标题", "图表类型", "数据源键" '
                f'FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
                (widget_id,),
            ).fetchone()
            result = {
            "addedWidget": widget_id,
                "dashboardKey": str(row["仪表盘键"] if row else dashboard_key),
                "type": str(row["图表类型"] if row else args.type),
                "title": str(row["标题"] if row else title),
                "tableKey": str(row["数据源键"] if row else left_table_key),
            "dataMode": "relationship",
                "rows": query_result["rows"][: min(len(query_result["rows"]), 5)],
            }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_set_widget(args: argparse.Namespace) -> None:
    updates = []
    values: list[Any] = []
    with closing(open_connection(args.db)) as connection:
        ensure_dashboard_tables(connection)
        row = connection.execute(
            f"""
            SELECT "仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON"
            FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
            WHERE "模块键" = ?
            """,
            (args.widget_id,),
        ).fetchone()
        if not row:
            raise CliError(f"未找到组件：{args.widget_id}")
        widget_type = row["图表类型"]
        source_key = row["数据源键"]
        config = decode_json_or_default(row["配置JSON"], {})
        if not isinstance(config, dict):
            config = {"schemaVersion": 1}
        config["schemaVersion"] = 1
        relationship_config = config.get("relationship")
        if not isinstance(relationship_config, dict):
            relationship_config = None
        if args.clear_filters and args.filter:
            raise CliError("--clear-filters 和 --filter 不能同时使用")
        active_view = None
        source_changed = bool(args.view or args.table)
        if args.view:
            scoped_table_key = resolve_table_key(connection, args.table) if args.table else ""
            active_view = resolve_view(connection, args.view, scoped_table_key)
            source_key = active_view["tableKey"]
            updates.append('"数据源键" = ?')
            values.append(source_key)
            config["dataMode"] = "view"
            config["viewKey"] = active_view["viewKey"]
            config.pop("relationship", None)
            if args.subtitle is None:
                config["subtitle"] = active_view["name"]
        elif args.table:
            source_key = resolve_table_key(connection, args.table)
            updates.append('"数据源键" = ?')
            values.append(source_key)
            config["dataMode"] = "table"
            config["viewKey"] = ""
            config.pop("relationship", None)
        else:
            current_view_key = str(config.get("viewKey", "") or "").strip()
            if current_view_key:
                try:
                    active_view = resolve_view(connection, current_view_key, source_key)
                except CliError:
                    active_view = None
        all_columns = table_data_columns(connection, source_key) if source_key else []
        columns = view_columns_from_config(active_view, all_columns) if active_view else all_columns
        metric_columns = analysis_field_names(connection, source_key, all_columns) if source_key else []
        if source_changed and source_key:
            measures, dimensions = infer_table_field_roles(connection, source_key, columns)
            if widget_type in {"metric", "histogram"}:
                config["dimension"] = ""
            elif widget_type in {"text", "table"}:
                config["dimension"] = ""
            else:
                current_dimension = str(config.get("dimension", "") or "")
                if not current_dimension or current_dimension not in columns:
                    config["dimension"] = infer_widget_dimension(widget_type, columns, dimensions)

            current_aggregation = str(config.get("aggregation", "") or "")
            current_measure = str(config.get("measure", "") or "")
            if widget_type in {"slicer", "text", "table"}:
                if args.measure is None:
                    config["measure"] = ""
                config.setdefault("aggregation", "count")
            elif current_aggregation == "count" and widget_type != "histogram":
                if args.measure is None:
                    config["measure"] = ""
                config["aggregation"] = "count"
            elif not current_measure or current_measure not in metric_columns:
                next_measure = measures[0] if measures else ""
                config["measure"] = next_measure
                config["aggregation"] = (
                    current_aggregation
                    if current_aggregation in VALID_WIDGET_AGGREGATIONS and current_aggregation != "count" and next_measure
                    else "sum" if next_measure else "count"
                )
            if widget_type in {"stacked-bar", "heatmap", "treemap"}:
                current_secondary_dimension = str(config.get("secondaryDimension", "") or "")
                if current_secondary_dimension not in columns or current_secondary_dimension == config.get("dimension"):
                    config["secondaryDimension"] = next(
                        (field for field in dimensions if field != config.get("dimension")),
                        "",
                    )
            else:
                config["secondaryDimension"] = ""
            if widget_type == "scatter":
                current_secondary_measure = str(config.get("secondaryMeasure", "") or "")
                if current_secondary_measure not in metric_columns or current_secondary_measure == config.get("measure"):
                    config["secondaryMeasure"] = next(
                        (field for field in measures if field != config.get("measure")),
                        "",
                    )
            else:
                config["secondaryMeasure"] = ""
            if active_view is None and args.subtitle is None:
                config["subtitle"] = table_display_name(connection, source_key)
        if args.dimension is not None:
            if args.dimension:
                validate_column(columns, args.dimension, "维度字段")
            config["dimension"] = args.dimension
        if getattr(args, "secondary_dimension", None) is not None:
            if args.secondary_dimension:
                validate_column(columns, args.secondary_dimension, "系列/层级维度字段")
                if args.secondary_dimension == config.get("dimension"):
                    raise CliError("主维度和系列/层级维度不能相同")
            config["secondaryDimension"] = args.secondary_dimension
        if args.measure is not None:
            if args.measure:
                validate_column(metric_columns, args.measure, "指标字段")
            config["measure"] = args.measure
        if getattr(args, "secondary_measure", None) is not None:
            if args.secondary_measure:
                validate_column(metric_columns, args.secondary_measure, "第二指标字段")
                if args.secondary_measure == config.get("measure"):
                    raise CliError("散点图 X/Y 指标不能相同")
            config["secondaryMeasure"] = args.secondary_measure
        if args.agg is not None:
            valid_aggregations = VALID_RELATION_AGGREGATIONS if relationship_config else VALID_WIDGET_AGGREGATIONS
            if args.agg not in valid_aggregations:
                raise CliError(f"不支持的组件聚合方式：{args.agg}")
            if relationship_config:
                relationship_config["aggregation"] = args.agg
            else:
                config["aggregation"] = args.agg
        if getattr(args, "secondary_agg", None) is not None:
            if args.secondary_agg not in VALID_WIDGET_AGGREGATIONS:
                raise CliError(f"不支持的第二指标聚合方式：{args.secondary_agg}")
            config["secondaryAggregation"] = args.secondary_agg
        if getattr(args, "histogram_bins", None) is not None:
            if not 2 <= args.histogram_bins <= 50:
                raise CliError("直方图分箱数量必须在 2 至 50 之间")
            config["histogramBins"] = args.histogram_bins
        if args.subtitle is not None:
            config["subtitle"] = args.subtitle
        if args.text_content is not None:
            config["textContent"] = args.text_content
        if getattr(args, "clear_filters", False):
            config["filters"] = []
        elif getattr(args, "filter", None) is not None:
            if widget_type == "text" and args.filter:
                raise CliError("文本组件不支持组件筛选")
            config["filters"] = [parse_widget_filter(item, columns) for item in args.filter]
        if args.top_n is not None:
            config["topN"] = args.top_n
        if args.sort_by is not None:
            if args.sort_by not in VALID_SORT_BY:
                raise CliError("排序依据只支持 metric 或 dimension")
            config["sortBy"] = args.sort_by
        if args.sort_direction is not None:
            if args.sort_direction not in {"asc", "desc"}:
                raise CliError("排序方向只支持 asc 或 desc")
            config["sortDirection"] = args.sort_direction
        if args.time_grain is not None:
            if args.time_grain and args.time_grain not in VALID_TIME_GRAINS:
                raise CliError("时间粒度只支持 day/month/quarter/year")
            config["timeGrain"] = args.time_grain
        if args.value_format is not None:
            if args.value_format not in {"auto", "plain", "compact", "currency", "percent"}:
                raise CliError("数值格式只支持 auto/plain/compact/currency/percent")
            config["valueFormat"] = args.value_format
        if args.decimal_places is not None:
            config["decimalPlaces"] = args.decimal_places
        if args.color_palette is not None:
            config["colorPalette"] = args.color_palette
        if args.bar_orientation is not None:
            config["barOrientation"] = args.bar_orientation
        if args.line_smooth and args.no_line_smooth:
            raise CliError("--line-smooth 和 --no-line-smooth 不能同时使用")
        if args.line_smooth:
            config["lineSmooth"] = True
        if args.no_line_smooth:
            config["lineSmooth"] = False
        if args.area_fill and args.no_area_fill:
            raise CliError("--area-fill 和 --no-area-fill 不能同时使用")
        if args.area_fill:
            config["areaFill"] = True
        if args.no_area_fill:
            config["areaFill"] = False
        if args.pie_shape is not None:
            config["pieShape"] = args.pie_shape
        if args.ranking_mode is not None:
            config["rankingMode"] = args.ranking_mode
        if args.x_axis_title is not None:
            config["xAxisTitle"] = args.x_axis_title
        if args.y_axis_title is not None:
            config["yAxisTitle"] = args.y_axis_title
        if args.legend_title is not None:
            config["legendTitle"] = args.legend_title
        if getattr(args, "cross_filter", False) and getattr(args, "no_cross_filter", False):
            raise CliError("--cross-filter 和 --no-cross-filter 不能同时使用")
        if getattr(args, "cross_filter", False):
            if widget_type == "text":
                raise CliError("文本组件不支持图表联动筛选")
            config["crossFilter"] = True
        if getattr(args, "no_cross_filter", False):
            config["crossFilter"] = False
        if args.title is not None:
            updates.append('"标题" = ?')
            values.append(args.title)
        updates.append('"配置JSON" = ?')
        values.append(json.dumps(config, ensure_ascii=False, separators=(",", ":")))
        updates.append('"更新时间" = ?')
        values.append(datetime.now().isoformat(timespec="seconds"))
        values.append(args.widget_id)
        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            target.execute(
                f'UPDATE {quote_identifier(DASHBOARD_WIDGET_TABLE)} SET {", ".join(updates)} WHERE "模块键" = ?',
                values,
            )
            return {"updatedWidget": args.widget_id, "type": widget_type, "tableKey": source_key}

        intent_fields = (
            "widget_id", "table", "view", "title", "subtitle", "text_content", "dimension",
            "secondary_dimension", "measure", "secondary_measure", "agg", "secondary_agg", "histogram_bins",
            "filter", "clear_filters", "sort_by", "sort_direction", "time_grain", "top_n", "value_format",
            "decimal_places", "color_palette", "bar_orientation", "line_smooth", "no_line_smooth", "area_fill",
            "no_area_fill", "pie_shape", "ranking_mode", "x_axis_title", "y_axis_title", "legend_title",
            "cross_filter", "no_cross_filter",
        )
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-widget-update",
            object_type="dashboard-widget",
            object_key=args.widget_id,
            action="update",
            version_dashboard_key=row["仪表盘键"],
            details={
                "intentDigest": cli_intent_digest({field: getattr(args, field, None) for field in intent_fields}),
            },
            mutation=mutation,
        )
        result = outcome.value or {"updatedWidget": args.widget_id, "type": widget_type, "tableKey": source_key}
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_copy_widget(args: argparse.Namespace) -> None:
    if args.keep_filters and args.clear_filters:
        raise CliError("--keep-filters 和 --clear-filters 不能同时使用")
    request_key = cli_audit_request_key(args, "dashboard-widget-copy")
    next_module_key = str(args.id or "").strip() or cli_request_derived_key(
        request_key,
        "widget-copy-",
        digest_length=16,
    )

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_dashboard_tables(connection)
        row = read_dashboard_widget_row(connection, args.widget_id)
        if not row:
            raise CliError(f"未找到组件：{args.widget_id}")
        source_dashboard_key = str(row["仪表盘键"] if "仪表盘键" in row.keys() else "default")
        target_dashboard_key = args.dashboard or source_dashboard_key
        if not dashboard_exists(connection, target_dashboard_key):
            raise CliError(f"未找到目标仪表盘：{target_dashboard_key}")
        widget_type = str(row["图表类型"] or "widget").strip() or "widget"
        seed = uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:10]
        if connection.execute(
            f'SELECT 1 FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
            (next_module_key,),
        ).fetchone():
            raise CliError(f"组件 ID 已存在：{next_module_key}")
        source_config = decode_json_or_default(row["配置JSON"], {})
        if not isinstance(source_config, dict):
            source_config = {}
        keep_filters = not args.clear_filters
        next_config = clone_dashboard_widget_config(
            source_config,
            seed,
            0,
            next_module_key,
            keep_filters=keep_filters,
            shift_layout=target_dashboard_key == source_dashboard_key,
        )
        timestamp = datetime.now().isoformat(timespec="seconds")
        title = args.title if args.title is not None else f"{row['标题']} - 副本"
        sort = next_sort(connection, DASHBOARD_WIDGET_TABLE)
        insert_dashboard_widget(
            connection,
            (
                target_dashboard_key,
                next_module_key,
                title,
                row["图表类型"],
                row["数据源键"],
                json.dumps(next_config, ensure_ascii=False, separators=(",", ":")),
                int(row["启用"]),
                sort,
                timestamp,
                timestamp,
            ),
        )
        return {
            "copiedWidget": next_module_key,
            "sourceWidget": args.widget_id,
            "sourceDashboard": source_dashboard_key,
            "dashboardKey": target_dashboard_key,
            "title": title,
            "type": widget_type,
            "filtersKept": keep_filters,
            "filters": len(next_config.get("filters", [])) if isinstance(next_config.get("filters"), list) else 0,
        }

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-widget-copy",
            request_key=request_key,
            object_type="dashboard-widget",
            object_key=next_module_key,
            action="copy",
            version_dashboard_key=lambda result: result["dashboardKey"],
            details={
                "sourceWidget": args.widget_id,
                "targetDashboard": str(args.dashboard or ""),
                "title": args.title,
                "keepFilters": not args.clear_filters,
            },
            mutation=mutation,
        )
        result = outcome.value
        if result is None:
            row = connection.execute(
                f'SELECT "仪表盘键", "标题", "图表类型", "配置JSON" '
                f'FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
                (next_module_key,),
            ).fetchone()
            config = decode_json_or_default(row["配置JSON"], {}) if row else {}
            filters = config.get("filters", []) if isinstance(config, dict) else []
            result = {
                "copiedWidget": next_module_key,
                "sourceWidget": args.widget_id,
                "sourceDashboard": "",
                "dashboardKey": str(row["仪表盘键"] if row else args.dashboard),
                "title": str(row["标题"] if row else args.title or ""),
                "type": str(row["图表类型"] if row else "widget"),
                "filtersKept": not args.clear_filters,
                "filters": len(filters) if isinstance(filters, list) else 0,
            }
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": payload_refreshed, "audit": outcome.receipt()}, args.json)


def command_remove_widget(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("删除组件需要确认。请加 --yes。")

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
            raise CliError("仪表盘组件表不存在。")
        row = connection.execute(
            f'SELECT "标题", "仪表盘键" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
            (args.widget_id,),
        ).fetchone()
        if not row:
            raise CliError(f"未找到组件：{args.widget_id}")
        connection.execute(
            f'DELETE FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
            (args.widget_id,),
        )
        return {"removedWidget": args.widget_id, "title": row["标题"], "dashboardKey": row["仪表盘键"]}

    with closing(open_connection(args.db)) as connection:
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-widget-delete",
            object_type="dashboard-widget",
            object_key=args.widget_id,
            action="delete",
            version_dashboard_key=lambda result: result["dashboardKey"],
            details={},
            mutation=mutation,
        )
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        **(outcome.value or {"removedWidget": args.widget_id, "title": "", "dashboardKey": ""}),
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_set_import_policy(args: argparse.Namespace) -> None:
    tools = load_import_tools()
    with closing(open_connection(args.db)) as connection:
        table_key = resolve_table_key(connection, args.table)
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="import-policy-save",
            object_type="import-policy",
            object_key=table_key,
            action="upsert",
            details={
                "tableKey": table_key,
                "uniqueFields": args.unique_field,
                "conflictRule": args.conflict_rule,
            },
            mutation=lambda target: tools["save_import_policy"](
                target,
                table_key,
                args.unique_field,
                args.conflict_rule,
            ),
        )
        policy = outcome.value or {
            "tableKey": table_key,
            "uniqueFields": args.unique_field,
            "conflictRule": args.conflict_rule,
        }
    print_payload({
        "tableKey": table_key,
        "policy": policy,
        "audit": outcome.receipt(),
    }, args.json)


def command_preview_import(args: argparse.Namespace) -> None:
    if not args.file.exists():
        raise CliError(f"未找到文件：{args.file}")
    tools = load_import_tools()
    try:
        table_key = ""
        action = str(args.mode or ("merge" if args.table else "create"))
        request_key = cli_audit_request_key(args, "file-preview")
        user_workspace_key, workspace_key, _ = cli_current_audit_scope(args)
        descriptor = cli_workspace_storage_descriptor(args.db)
        store = workspace_store(descriptor, project_root=ROOT)
        with open_connection(args.db) as connection:
            if action != "create":
                if not args.table:
                    raise CliError(f"{action} 预演需要指定 --table")
                table_key = resolve_table_key(connection, args.table)
                tools["assert_generic_import_target_writable"](table_key)
            job, upload, staging, _ = prepare_synchronous_import_job(
                connection,
                project_root=ROOT,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
                source_path=args.file.expanduser().resolve(),
                action=action,
                table_key=table_key,
                unique_fields=args.unique_field,
                conflict_rule=args.conflict_rule or "",
                request_key=request_key,
                import_engine=store.import_engine(),
                execution="preview",
                compute_target_revision=True,
            )
            payload = {
                **dict(job.get("preview") or {}),
                "jobKey": str(job["jobKey"]),
                "planDigest": str(job["planDigest"]),
                "status": str(job["status"]),
                "upload": {
                    "uploadToken": str(upload["uploadToken"]),
                    "sha256": str(upload["sha256"]),
                    "sizeBytes": int(upload["sizeBytes"]),
                },
                "staging": {
                    "rowCount": int(staging.get("rowCount") or 0),
                    "parser": str(staging.get("parser") or ""),
                },
            }
    except (tools["ImportValidationError"], ImportRuntimeError) as error:
        payload = {"error": str(error), **error.details}
        print_payload(payload, args.json)
        raise SystemExit(1)
    print_payload(payload, args.json)


def command_list_import_jobs(args: argparse.Namespace) -> None:
    tools = load_import_tools()
    with open_connection(args.db) as connection:
        jobs = tools["list_import_jobs"](connection, args.limit)
        if args.status:
            jobs = [job for job in jobs if job["status"] == args.status]
        if args.table:
            table_key = resolve_table_key(connection, args.table)
            jobs = [job for job in jobs if job["tableKey"] == table_key]
        if args.search:
            keyword = str(args.search).strip().lower()
            jobs = [job for job in jobs if import_job_matches_search(job, keyword)]
    print_payload({"importJobs": jobs, "count": len(jobs)}, args.json)


def command_remove_import_job(args: argparse.Namespace) -> None:
    tools = load_import_tools()
    with closing(open_connection(args.db)) as connection:
        if not args.yes:
            target = tools["get_import_job_log"](connection, args.job_key)
            if not target:
                raise CliError(f"未找到导入任务日志：{args.job_key}")
            print_payload(
                {
                    "dryRun": True,
                    "message": "将删除这条导入任务日志；不会删除任何业务数据。确认后加 --yes 执行。",
                    "job": target,
                },
                args.json,
            )
            return
        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="import-job-delete",
            object_type="import-job",
            object_key=args.job_key,
            action="delete",
            details={},
            mutation=lambda target_connection: tools["delete_import_job"](
                target_connection,
                args.job_key,
            ),
        )
        deleted = outcome.value or {"jobKey": args.job_key, "filename": "", "tableKey": "", "status": ""}
    refresh_payload_files(args.db)
    print_payload(
        {
            "dryRun": False,
            "removedImportJob": deleted.get("jobKey"),
            "filename": deleted.get("filename"),
            "tableKey": deleted.get("tableKey"),
            "status": deleted.get("status"),
            "audit": outcome.receipt(),
        },
        args.json,
    )


def import_job_matches_search(job: dict[str, Any], keyword: str) -> bool:
    if not keyword:
        return True
    values = [
        job.get("jobKey", ""),
        job.get("jobType", ""),
        job.get("source", ""),
        job.get("status", ""),
        job.get("filename", ""),
        job.get("action", ""),
        job.get("tableKey", ""),
        job.get("moduleKey", ""),
        job.get("tableName", ""),
        job.get("conflictRule", ""),
        job.get("errorMessage", ""),
        *(job.get("uniqueFields") or []),
    ]
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    values.append(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return keyword in " ".join(str(value) for value in values).lower()




def command_status(args: argparse.Namespace) -> None:
    user_workspace_key, workspace_key, _ = cli_current_audit_scope(args)
    with closing(open_connection(args.db)) as connection:
        payload = build_system_status(
            connection,
            args.db,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            project_root=ROOT,
        )
    print_payload(payload, args.json)
    if not payload["health"]["ok"]:
        raise SystemExit(1)


def command_dashboard_versions(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        dashboard_key = resolve_dashboard_key(connection, args.dashboard)
        versions = list_dashboard_versions(connection, dashboard_key, args.limit)
    print_payload({"dashboardKey": dashboard_key, "versions": versions, "count": len(versions)}, args.json)


def command_restore_dashboard_version(args: argparse.Namespace) -> None:
    if not args.yes:
        print_payload({
            "dryRun": True,
            "dashboard": args.dashboard,
            "versionId": args.version_id,
            "message": "恢复会写入一个新版本；添加 --yes 后执行。",
        }, args.json)
        return
    with closing(open_connection(args.db)) as connection:
        dashboard_key = resolve_dashboard_key(connection, args.dashboard)

        outcome = cli_audited_mutation(
            args,
            connection,
            request_prefix="dashboard-restore-version",
            object_type="dashboard",
            object_key=dashboard_key,
            action="restore-version",
            details={"versionId": int(args.version_id), "versionActor": str(args.actor)},
            mutation=lambda target: restore_dashboard_version(
                target,
                dashboard_key,
                args.version_id,
                actor=args.actor,
            ),
            audit_runner=run_audited_dashboard_restore,
        )
        result = outcome.value
        if result is None:
            result = dashboard_version_restore_receipt(connection, dashboard_key, int(args.version_id))
    payload_refreshed = refresh_payload_files(args.db)
    print_payload({
        "dryRun": False,
        **result,
        "payloadRefreshed": payload_refreshed,
        "audit": outcome.receipt(),
    }, args.json)


def command_relationship_validation_history(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        rows = list_relationship_validation_history(connection, args.relationship or "", args.limit)
    print_payload({"relationship": args.relationship or "", "history": rows, "count": len(rows)}, args.json)


def command_system_events(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        payload = system_event_summary(connection, args.limit)
    print_payload(payload, args.json)


def command_audit_events(args: argparse.Namespace) -> None:
    user_workspace_key, workspace_key, registered = cli_current_audit_scope(args)
    limit = max(1, min(int(args.limit), 500))
    with closing(open_connection(args.db)) as connection:
        events = list_audit_events(
            connection,
            limit,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            sort_by_event_key=True,
        )
    if registered:
        registry_path = credential_database_path(ROOT)
        if registry_path.exists():
            with closing(sqlite3.connect(registry_path, timeout=30)) as registry_connection:
                registry_connection.row_factory = sqlite3.Row
                events.extend(list_control_plane_audit_events(
                    registry_connection,
                    limit,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    sort_by_event_key=True,
                ))
        events.extend(list_workspace_mutation_audit_events(
            ROOT,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            limit=limit,
        ))
    events = sorted(
        events,
        key=lambda item: (str(item.get("createdAt") or ""), str(item.get("eventKey") or "")),
        reverse=True,
    )[:limit]
    print_payload({"events": events, "count": len(events)}, args.json)


def _cli_default_user_workspace_key() -> str:
    registry = load_workspace_registry(ROOT, DB_PATH)
    key = str(registry.get("defaultUserWorkspaceKey") or DEFAULT_USER_WORKSPACE_KEY).strip().lower()
    try:
        user_workspace = find_user_workspace(ROOT, DB_PATH, key)
    except ValueError as error:
        raise CliError(str(error)) from error
    if user_workspace.get("status") != "active":
        raise CliError("当前没有可用的默认用户工作区")
    return str(user_workspace["key"])


def command_list_workspaces(args: argparse.Namespace) -> None:
    user_workspace_key = args.user_workspace or _cli_default_user_workspace_key()
    user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
    all_workspaces = list_workspaces(ROOT, DB_PATH, user_workspace_key)
    active_count = sum(1 for item in all_workspaces if item.get("status") == "active")
    default_workspace_key = str((user_workspace or {}).get("defaultWorkspaceKey") or DEFAULT_WORKSPACE_KEY)
    requested_status = str(getattr(args, "status", "all") or "all")
    workspaces = []
    for item in all_workspaces:
        status = str(item.get("status") or "active")
        if requested_status != "all" and status != requested_status:
            continue
        blocking_reasons: list[str] = []
        can_archive = status == "active" and active_count > 1
        can_restore = status == "archived" and user_workspace.get("status") == "active"
        if status == "active" and not can_archive:
            blocking_reasons.append("用户工作区至少需要保留一个活跃沙盒")
        if status == "archived" and user_workspace.get("status") != "active":
            blocking_reasons.append("需先恢复所属用户工作区")
        if str((item.get("summary") or {}).get("health") or "") in {"missing", "error"}:
            blocking_reasons.append("工作区数据库缺失或无法校验")
        workspaces.append({
            **item,
            "isDefault": item.get("key") == default_workspace_key,
            "canArchive": can_archive,
            "canRestore": can_restore,
            "canDelete": status == "archived",
            "purgeAfter": item.get("purgeAfter"),
            "blockingReasons": blocking_reasons,
        })
    print_payload({
        "workspaces": workspaces,
        "defaultWorkspaceKey": default_workspace_key,
        "status": requested_status,
        "count": len(workspaces),
    }, args.json)


def command_list_user_workspaces(args: argparse.Namespace) -> None:
    requested_status = str(getattr(args, "status", "active") or "active")
    all_user_workspaces = list_user_workspaces(ROOT, DB_PATH, include_archived=requested_status != "active")
    active_count = sum(1 for item in all_user_workspaces if item.get("status") == "active")
    default_user_workspace_key = str(
        load_workspace_registry(ROOT, DB_PATH).get("defaultUserWorkspaceKey") or DEFAULT_USER_WORKSPACE_KEY
    )
    user_workspaces = []
    for item in all_user_workspaces:
        status = str(item.get("status") or "active")
        if requested_status != "all" and status != requested_status:
            continue
        user_workspaces.append({
            **item,
            "isDefault": item.get("key") == default_user_workspace_key,
            "canArchive": status == "active" and active_count > 1,
            "canRestore": status == "archived",
            "canDelete": False,
            "purgeAfter": item.get("purgeAfter"),
            "blockingReasons": (
                ["至少需要保留一个活跃用户工作区"]
                if status == "active" and active_count <= 1
                else []
            ),
        })
    print_payload({
        "userWorkspaces": user_workspaces,
        "defaultUserWorkspaceKey": default_user_workspace_key,
        "status": requested_status,
        "count": len(user_workspaces),
    }, args.json)


def command_rename_workspace(args: argparse.Namespace) -> None:
    workspace = find_workspace(ROOT, DB_PATH, args.workspace)
    if not args.yes:
        print_payload({
            "dryRun": True,
            "action": "rename",
            "workspace": workspace,
            "newName": args.name,
            "message": f"确认后将工作区改名为：{args.name}",
        }, args.json)
        return
    request_key = cli_audit_request_key(args, "workspace-rename")
    updated = rename_workspace(
        ROOT,
        DB_PATH,
        str(workspace["key"]),
        args.name,
        expected_user_workspace_key=str(workspace["userWorkspaceKey"]),
        request_key=request_key,
        actor="local-owner",
        role="owner",
        source="cli",
    )
    print_payload({
        "dryRun": False,
        "action": "rename",
        "workspace": updated,
        "audit": {"requestKey": request_key, "source": "cli"},
    }, args.json)


def command_rename_user_workspace(args: argparse.Namespace) -> None:
    user_workspace = find_user_workspace(ROOT, DB_PATH, args.user_workspace)
    if not args.yes:
        print_payload({
            "dryRun": True,
            "action": "rename",
            "userWorkspace": user_workspace,
            "newName": args.name,
            "message": f"确认后将用户工作区改名为：{args.name}",
        }, args.json)
        return
    request_key = cli_audit_request_key(args, "user-workspace-rename")
    updated = rename_user_workspace(
        ROOT,
        DB_PATH,
        str(user_workspace["key"]),
        args.name,
        request_key=request_key,
        actor="local-owner",
        role="owner",
        source="cli",
    )
    print_payload({
        "dryRun": False,
        "action": "rename",
        "userWorkspace": updated,
        "audit": {"requestKey": request_key, "source": "cli"},
    }, args.json)


def command_user_workspace_lifecycle(args: argparse.Namespace) -> None:
    action = {
        "archive-user-workspace": "archive",
        "restore-user-workspace": "restore",
    }[args.command]
    user_workspace = find_user_workspace(ROOT, DB_PATH, args.user_workspace)
    if not args.yes:
        print_payload({
            "dryRun": True,
            "action": action,
            "userWorkspace": user_workspace,
            "message": f"确认后将{'归档' if action == 'archive' else '恢复'}用户工作区：{user_workspace.get('name')}",
        }, args.json)
        return
    request_key = cli_audit_request_key(args, f"user-workspace-{action}")
    if getattr(args, "service_owned_lifecycle", False):
        response = wait_for_service_owned_workspace_lifecycle(
            action=args.command,
            request_key=request_key,
            user_workspace_key=str(user_workspace["key"]),
            workspace_key=None,
            payload={"userWorkspace": user_workspace},
            timeout_seconds=args.timeout_seconds,
        )
        print_payload({
            "dryRun": False,
            "action": action,
            **response,
            "audit": {
                "requestKey": request_key,
                "source": "cli",
                "replayed": bool((response.get("broker") or {}).get("replayed")),
            },
        }, args.json)
        return
    require_web_workspace_lifecycle_when_active()
    updated = set_user_workspace_status(
        ROOT,
        DB_PATH,
        str(user_workspace["key"]),
        "archived" if action == "archive" else "active",
        request_key=request_key,
        actor="local-owner",
        role="owner",
        source="cli",
    )
    print_payload({
        "dryRun": False,
        "action": action,
        "userWorkspace": updated,
        "audit": {"requestKey": request_key, "source": "cli"},
    }, args.json)


def command_list_workspace_snapshots(args: argparse.Namespace) -> None:
    workspace = find_workspace(ROOT, DB_PATH, args.workspace)
    user_workspace_key = str(workspace.get("userWorkspaceKey") or "")
    snapshots = list_workspace_snapshots(
        ROOT,
        DB_PATH,
        user_workspace_key,
        str(workspace["key"]),
    )
    requested_status = str(args.status or "all")
    if requested_status != "all":
        snapshots = [item for item in snapshots if item.get("status") == requested_status]
    print_payload({
        "userWorkspaceKey": user_workspace_key,
        "workspaceKey": workspace["key"],
        "status": requested_status,
        "snapshots": snapshots,
        "count": len(snapshots),
    }, args.json)


def command_verify_workspace_snapshot(args: argparse.Namespace) -> None:
    workspace = find_workspace(ROOT, DB_PATH, args.workspace)
    snapshot = verify_workspace_snapshot(
        ROOT,
        DB_PATH,
        str(workspace.get("userWorkspaceKey") or ""),
        str(workspace["key"]),
        args.snapshot,
    )
    print_payload({"snapshot": snapshot, "verified": snapshot.get("status") == "ready"}, args.json)


def command_create_workspace_snapshot(args: argparse.Namespace) -> None:
    workspace = find_workspace(ROOT, DB_PATH, args.workspace)
    if not args.yes:
        print_payload({
            "dryRun": True,
            "action": "create-snapshot",
            "workspace": workspace,
            "label": args.label,
            "message": "确认后将创建并完整校验一个手动恢复点。",
        }, args.json)
        return
    request_key = cli_audit_request_key(args, "workspace-snapshot-create")
    snapshot = create_workspace_snapshot(
        ROOT,
        DB_PATH,
        str(workspace.get("userWorkspaceKey") or ""),
        str(workspace["key"]),
        label=args.label,
        reason="manual",
        request_key=request_key,
        actor="local-owner",
        role="owner",
        source="cli",
    )
    print_payload({
        "dryRun": False,
        "snapshot": snapshot,
        "audit": {"requestKey": request_key, "source": "cli"},
    }, args.json)


def command_list_workspace_members(args: argparse.Namespace) -> None:
    find_user_workspace(ROOT, DB_PATH, args.user_workspace)
    members = list_user_workspace_members(ROOT, args.user_workspace)
    print_payload({"userWorkspaceKey": args.user_workspace, "members": members, "count": len(members)}, args.json)


def command_set_workspace_member(args: argparse.Namespace) -> None:
    if not args.yes:
        print_payload({
            "dryRun": True,
            "userWorkspaceKey": args.user_workspace,
            "memberKey": args.member,
            "role": args.role,
            "enabled": not args.disabled,
        }, args.json)
        return
    user_workspace = find_user_workspace(ROOT, DB_PATH, args.user_workspace)
    user_workspace_key = str(user_workspace["key"])
    member_key = str(args.member).strip().lower()
    password = _read_cli_password("设置成员独立密码：", from_stdin=True) if args.password_stdin else None
    request_key = cli_audit_request_key(args, "workspace-member-upsert")
    audit_spec = AuditEventSpec(
        request_key=request_key,
        user_workspace_key=user_workspace_key,
        workspace_key="registry",
        actor="local-owner",
        role="owner",
        source="cli",
        object_type="workspace-member",
        object_key=member_key,
        action="upsert",
        details={"role": args.role, "enabled": not args.disabled},
    )
    try:
        with closing(sqlite3.connect(credential_database_path(ROOT), timeout=30)) as connection:
            connection.row_factory = sqlite3.Row
            outcome = run_control_plane_audited_mutation(
                connection,
                audit_spec,
                lambda target: set_user_workspace_member(
                    ROOT,
                    user_workspace_key,
                    member_key,
                    args.name,
                    args.role,
                    enabled=not args.disabled,
                    password=password,
                    connection=target,
                ),
            )
            connection.commit()
    except AuditRequestConflict as error:
        raise CliError(str(error)) from error
    member = outcome.value or next(
        (
            item
            for item in list_user_workspace_members(ROOT, user_workspace_key)
            if item["memberKey"] == member_key
        ),
        None,
    )
    if member is None:
        raise CliError("审计重放对应的工作区成员不存在")
    print_payload({
        "dryRun": False,
        "member": member,
        "audit": outcome.receipt(),
    }, args.json)


def _read_cli_password(prompt: str, *, from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline()
        if password == "":
            raise CliError("标准输入中没有可读取的密码")
        password = password.rstrip("\r\n")
        if not password:
            raise CliError("密码不能为空")
        return password
    if not sys.stdin.isatty():
        raise CliError("当前不是交互终端，请使用对应的 --password-stdin 参数安全传入密码")
    password = getpass.getpass(prompt)
    confirmation = getpass.getpass("再次输入密码：")
    if password != confirmation:
        raise CliError("两次输入的密码不一致")
    return password


def _read_new_user_workspace_password(args: argparse.Namespace) -> str | None:
    if args.password_stdin:
        return _read_cli_password("设置密码：", from_stdin=True)
    if args.no_password:
        return None
    if not sys.stdin.isatty():
        raise CliError(
            "创建用户工作区必须显式选择密码策略：使用 --password-stdin 设置密码，"
            "或使用 --no-password 确认创建无密码工作区"
        )
    while True:
        print("是否为新用户工作区设置密码？[Y/n] ", end="", file=sys.stderr, flush=True)
        answer = sys.stdin.readline().strip().lower()
        if answer in {"", "y", "yes"}:
            return _read_cli_password("设置密码：", from_stdin=False)
        if answer in {"n", "no"}:
            return None
        print("请输入 y 或 n。", file=sys.stderr)


def _registered_workspace_for_database_path(database_path: Path) -> dict[str, Any] | None:
    target = database_path.expanduser()
    registry = load_workspace_registry(ROOT, DB_PATH)
    for workspace in registry.get("workspaces") or []:
        if not isinstance(workspace, dict):
            continue
        raw_database_path = str(workspace.get("databasePath") or "").strip()
        if not raw_database_path:
            continue
        raw_path = Path(raw_database_path)
        candidate = raw_path if raw_path.is_absolute() else ROOT / raw_path
        try:
            same_database = candidate.samefile(target)
        except (OSError, ValueError):
            same_database = candidate.resolve() == target.resolve()
        if same_database:
            return workspace
    return None


def _cli_workspace_purge_intent(args: argparse.Namespace, request_key: str) -> dict[str, Any] | None:
    if not request_key:
        return None
    intent = workspace_mutation_intent_for_request(ROOT, request_key)
    if intent is None:
        return None
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    workspace_snapshot = (
        payload.get("workspaceSnapshot") if isinstance(payload.get("workspaceSnapshot"), dict) else {}
    )
    if (
        intent.get("action") != "workspace.purge"
        or intent.get("actor") != "local-owner"
        or intent.get("role") != "owner"
        or intent.get("source") != "cli"
        or intent.get("workspaceKey") != str(args.workspace)
        or payload.get("workspaceKey") != str(args.workspace)
        or workspace_snapshot.get("key") != str(args.workspace)
        or intent.get("userWorkspaceKey") != payload.get("expectedUserWorkspaceKey")
    ):
        raise CliError("requestKey 已用于不同的工作区永久删除意图")
    return intent


def _cli_workspace_purge_recovery_snapshot(intent: dict[str, Any]) -> dict[str, Any]:
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    reference = payload.get("recoverySnapshot") if isinstance(payload.get("recoverySnapshot"), dict) else {}
    user_key = str(intent.get("userWorkspaceKey") or "")
    workspace_key = str(intent.get("workspaceKey") or "")
    if not reference or reference.get("userWorkspaceKey") != user_key or reference.get("sourceWorkspaceKey") != workspace_key:
        raise CliError("工作区永久删除意图缺少同作用域恢复点绑定")
    try:
        snapshot = verify_workspace_snapshot(
            ROOT,
            DB_PATH,
            user_key,
            workspace_key,
            str(reference.get("snapshotKey") or ""),
        )
    except (WorkspaceSnapshotError, ValueError) as error:
        raise CliError(f"工作区永久删除回放绑定的恢复点不再可信：{error}") from error
    if (
        snapshot.get("manifestSha256") != reference.get("manifestSha256")
        or snapshot.get("requestKey") != reference.get("requestKey")
        or snapshot.get("reason") != "before-workspace-delete"
    ):
        raise CliError("工作区永久删除回放绑定的恢复点与耐久意图不一致")
    return snapshot


def _cli_authentication_user_workspace_key(
    args: argparse.Namespace,
    workspace_info: dict[str, Any] | None,
) -> str:
    command = str(args.command or "")
    if command == "list-user-workspaces":
        return ""
    if command in {
        "archive-user-workspace",
        "rename-user-workspace",
        "restore-user-workspace",
    }:
        return str(args.user_workspace or _cli_default_user_workspace_key())
    if command in {"list-workspace-members", "set-workspace-member"}:
        return str(args.user_workspace or _cli_default_user_workspace_key())
    if command == "list-workspaces":
        return str(args.user_workspace or _cli_default_user_workspace_key())
    if command == "create-user-workspace":
        source_key = str(args.source_workspace or "")
        if not source_key:
            default_user = find_user_workspace(ROOT, DB_PATH, _cli_default_user_workspace_key())
            source_key = str(default_user.get("defaultWorkspaceKey") or DEFAULT_WORKSPACE_KEY)
        source_workspace = find_workspace(ROOT, DB_PATH, source_key)
        return str(source_workspace.get("userWorkspaceKey") or _cli_default_user_workspace_key())
    if command == "create-workspace":
        if args.user_workspace:
            return str(args.user_workspace)
        if args.source_workspace:
            source_workspace = find_workspace(ROOT, DB_PATH, args.source_workspace)
            return str(source_workspace.get("userWorkspaceKey") or _cli_default_user_workspace_key())
        return _cli_default_user_workspace_key()
    if command in {
        "archive-workspace",
        "create-workspace-snapshot",
        "delete-workspace",
        "list-workspace-snapshots",
        "rename-workspace",
        "restore-workspace",
        "verify-workspace-snapshot",
    }:
        try:
            target_workspace = find_workspace(ROOT, DB_PATH, args.workspace)
        except ValueError:
            if command != "delete-workspace":
                raise
            request_key = str(getattr(args, "request_key", "") or "").strip()
            replay_intent = _cli_workspace_purge_intent(args, request_key)
            if replay_intent is None or replay_intent.get("status") not in {"success", "pending_repair"}:
                raise CliError(f"工作区不存在：{args.workspace}")
            return str(replay_intent.get("userWorkspaceKey") or _cli_default_user_workspace_key())
        return str(target_workspace.get("userWorkspaceKey") or _cli_default_user_workspace_key())
    if isinstance(workspace_info, dict):
        return str(workspace_info.get("userWorkspaceKey") or _cli_default_user_workspace_key())
    return ""


def _authenticate_cli_user_workspace(args: argparse.Namespace, user_workspace_key: str) -> None:
    key = str(user_workspace_key or "").strip()
    if not key:
        return
    find_user_workspace(ROOT, DB_PATH, key)
    if not user_workspace_password_required(ROOT, key):
        return
    if args.auth_password_stdin:
        password = sys.stdin.readline()
        if password == "":
            raise CliError("标准输入中没有可读取的用户工作区密码")
        password = password.rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            raise CliError(
                f"用户工作区 {key} 受密码保护；请使用 --auth-password-stdin 从标准输入传入密码"
            )
        password = getpass.getpass(f"输入用户工作区 {key} 的密码：")
    if not verify_user_workspace_password(ROOT, DB_PATH, key, password):
        raise CliError(f"用户工作区密码错误：{key}")


def command_create_user_workspace(args: argparse.Namespace) -> None:
    password = _read_new_user_workspace_password(args)
    default_user_workspace_key = _cli_default_user_workspace_key()
    source_workspace_key = args.source_workspace or str(
        find_user_workspace(ROOT, DB_PATH, default_user_workspace_key).get("defaultWorkspaceKey") or DEFAULT_WORKSPACE_KEY
    )
    request_key = cli_audit_request_key(args, "user-workspace-create")
    user_workspace, primary_workspace = create_registered_user_workspace(
        ROOT,
        DB_PATH,
        args.name,
        password=password or None,
        source_workspace_key=source_workspace_key,
        request_key=request_key,
        actor="local-owner",
        role="owner",
        source="cli",
    )
    preference_settings = load_workspace_settings_state(ROOT, DB_PATH, user_workspace["key"], primary_workspace["key"])
    print_payload({
        "userWorkspace": user_workspace,
        "workspace": primary_workspace,
        "preferenceSettings": preference_settings,
        "effectiveDomainEnhancementPackKey": preference_settings["effective"]["domainEnhancementPackKey"],
        "audit": {"requestKey": request_key, "source": "cli"},
        "message": f"已创建用户工作区：{user_workspace['name']}",
    }, args.json)


def command_create_workspace(args: argparse.Namespace) -> None:
    source_workspace = find_workspace(ROOT, DB_PATH, args.source_workspace) if args.source_workspace else None
    user_workspace_key = args.user_workspace or str(
        (source_workspace or {}).get("userWorkspaceKey") or _cli_default_user_workspace_key()
    )
    source_workspace_key = args.source_workspace or str(
        find_user_workspace(ROOT, DB_PATH, user_workspace_key).get("defaultWorkspaceKey") or DEFAULT_WORKSPACE_KEY
    )
    if not args.yes:
        print_payload({
            "dryRun": True,
            "action": "create",
            "name": args.name,
            "mode": args.mode,
            "sourceWorkspaceKey": source_workspace_key,
            "userWorkspaceKey": user_workspace_key,
            "message": "确认目标、创建方式和来源后添加 --yes 执行。",
        }, args.json)
        return
    request_key = cli_audit_request_key(args, "workspace-create")
    if getattr(args, "service_owned_lifecycle", False):
        response = wait_for_service_owned_workspace_lifecycle(
            action="create-workspace",
            request_key=request_key,
            user_workspace_key=user_workspace_key,
            workspace_key=source_workspace_key,
            payload={
                "mode": args.mode,
                "name": args.name,
                "sourceWorkspaceKey": source_workspace_key,
            },
            timeout_seconds=args.timeout_seconds,
        )
        print_payload({
            "dryRun": False,
            **response,
            "audit": {
                "requestKey": request_key,
                "source": "cli",
                "replayed": bool((response.get("broker") or {}).get("replayed")),
            },
        }, args.json)
        return
    require_web_workspace_lifecycle_when_active()
    workspace = create_registered_workspace(
        ROOT,
        DB_PATH,
        args.name,
        mode=args.mode,
        source_workspace_key=source_workspace_key,
        user_workspace_key=user_workspace_key,
        request_key=request_key,
        actor="local-owner",
        role="owner",
        source="cli",
    )
    preference_settings = load_workspace_settings_state(ROOT, DB_PATH, user_workspace_key, workspace["key"])
    print_payload({
        "dryRun": False,
        "workspace": workspace,
        "preferenceSettings": preference_settings,
        "effectiveDomainEnhancementPackKey": preference_settings["effective"]["domainEnhancementPackKey"],
        "audit": {"requestKey": request_key, "source": "cli"},
        "message": f"已创建工作区：{workspace['name']}",
    }, args.json)


def command_workspace_lifecycle(args: argparse.Namespace) -> None:
    action = {
        "archive-workspace": "archive",
        "restore-workspace": "restore",
        "delete-workspace": "delete",
    }[args.command]
    action_label = {"archive": "归档", "restore": "恢复", "delete": "彻底删除"}[action]
    supplied_request_key = str(getattr(args, "request_key", "") or "").strip()
    request_key = cli_audit_request_key(args, f"workspace-{action}")
    replay_intent = None
    try:
        workspace = find_workspace(ROOT, DB_PATH, args.workspace)
    except ValueError as error:
        replay_intent = (
            _cli_workspace_purge_intent(args, supplied_request_key)
            if action == "delete" and supplied_request_key
            else None
        )
        if replay_intent is None or replay_intent.get("status") not in {"success", "pending_repair"}:
            raise CliError(str(error)) from error
        payload = replay_intent.get("payload") if isinstance(replay_intent.get("payload"), dict) else {}
        workspace = dict(payload.get("workspaceSnapshot") or {})
    if not args.yes:
        print_payload({
            "dryRun": True,
            "action": action,
            "workspace": workspace,
            **({
                "confirmationRequired": True,
                "expectedConfirmationName": workspace.get("name"),
            } if action == "delete" else {}),
            "message": f"确认后将{action_label}工作区：{workspace.get('name')}",
        }, args.json)
        return
    confirmation_name = None
    if action == "delete":
        try:
            confirmation_name = require_workspace_delete_confirmation(
                getattr(args, "confirm_name", None),
                str(workspace.get("name") or ""),
            )
        except ValueError as error:
            raise CliError(str(error)) from error
    user_workspace_key = str(workspace.get("userWorkspaceKey") or "").strip()
    if getattr(args, "service_owned_lifecycle", False):
        response = wait_for_service_owned_workspace_lifecycle(
            action=args.command,
            request_key=request_key,
            user_workspace_key=user_workspace_key,
            workspace_key=str(workspace.get("key") or args.workspace),
            payload={
                "workspace": workspace,
                **({"confirmationName": confirmation_name} if action == "delete" else {}),
            },
            timeout_seconds=args.timeout_seconds,
        )
        print_payload({
            "dryRun": False,
            "action": action,
            **response,
            "audit": {
                "requestKey": request_key,
                "source": "cli",
                "replayed": bool((response.get("broker") or {}).get("replayed")),
            },
        }, args.json)
        return
    require_web_workspace_lifecycle_when_active()
    recovery_snapshot = None
    if action == "delete":
        recovery_snapshot = (
            _cli_workspace_purge_recovery_snapshot(replay_intent)
            if replay_intent is not None
            else _create_registered_recovery_snapshot(
                user_workspace_key,
                str(workspace.get("key") or args.workspace),
                request_key=request_key,
                reason="before-workspace-delete",
                label=f"永久删除沙盒前 · {workspace.get('name') or args.workspace}",
            )
        )
    updated = (
        delete_registered_workspace(
            ROOT,
            DB_PATH,
            args.workspace,
            expected_user_workspace_key=user_workspace_key,
            request_key=request_key,
            actor="local-owner",
            role="owner",
            source="cli",
            recovery_snapshot=recovery_snapshot,
            confirmation_name=confirmation_name,
        )
        if action == "delete"
        else set_workspace_status(
            ROOT,
            DB_PATH,
            args.workspace,
            "archived" if action == "archive" else "active",
            expected_user_workspace_key=user_workspace_key,
            request_key=request_key,
            actor="local-owner",
            role="owner",
            source="cli",
        )
    )
    print_payload({
        "dryRun": False,
        "action": action,
        "workspace": updated,
        **({"recoverySnapshot": cli_recovery_snapshot_receipt(recovery_snapshot)} if recovery_snapshot else {}),
        "audit": {"requestKey": request_key, "source": "cli", "replayed": replay_intent is not None},
    }, args.json)


def save_data_url_image(data_url: str, output_path: Path) -> str:
    if not data_url.startswith("data:image/") or "," not in data_url:
        return ""
    header, encoded = data_url.split(",", 1)
    extension = "png"
    match = re.search(r"data:image/([a-zA-Z0-9+.-]+)", header)
    if match:
        extension = "svg" if match.group(1).lower() == "svg+xml" else match.group(1).lower()
    if output_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".svg"}:
        output_path = output_path.with_suffix(f".{extension}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(base64.b64decode(encoded))
    return str(output_path)


def command_douyin_auth(args: argparse.Namespace) -> None:
    import dashboard_server as server

    server.DB_PATH = Path(args.db)
    workspace_info = getattr(args, "workspace_info", None)
    user_workspace_key = str(
        workspace_info.get("userWorkspaceKey") or server.DEFAULT_USER_WORKSPACE_KEY
        if isinstance(workspace_info, dict)
        else server.DEFAULT_USER_WORKSPACE_KEY
    )
    workspace_key = str(
        workspace_info.get("key") or server.DEFAULT_WORKSPACE_KEY
        if isinstance(workspace_info, dict)
        else server.DEFAULT_WORKSPACE_KEY
    )
    server.ACTIVE_USER_WORKSPACE_KEY.set(user_workspace_key)
    server.ACTIVE_WORKSPACE_KEY.set(workspace_key)

    def bridge(path_name: str, payload: dict | None = None, timeout: int = 30) -> dict:
        if path_name != "/status":
            server.ensure_douyin_bridge_process()
        return server.request_douyin_bridge(path_name, payload, timeout=timeout)

    try:
        if args.status and not args.phone and not args.sms_code and not args.show_qr:
            status = bridge("/status", timeout=8)
        else:
            status = bridge("/start", {"keyword": args.keyword}, timeout=30)
    except Exception as error:
        if args.status:
            status = {
                "running": False,
                "authenticated": False,
                "message": f"桥接服务未启动：{error}",
                "updatedAt": "",
                "url": "",
                "loginState": {},
            }
        else:
            raise

    if args.show_qr:
        status = bridge("/qr", {}, timeout=30)
    if args.phone:
        status = bridge("/phone", {"phone": args.phone}, timeout=30)
    if args.sms_code:
        status = bridge("/sms", {"code": args.sms_code}, timeout=30)

    with server.open_connection() as connection:
        if status.get("authenticated") and status.get("cookie"):
            server.require_douyin_bridge_scope(status)
            auth_status = server.save_douyin_cookie(connection, str(status.get("cookie") or ""))
        else:
            auth_status = server.public_douyin_auth_status(server.load_douyin_auth(connection))

    qr_path = ""
    qr_data_url = str(status.get("qrDataUrl") or "")
    if qr_data_url:
        output_path = Path(args.qr_output) if args.qr_output else ROOT / "tmp" / "douyin_auth_qr.png"
        qr_path = save_data_url_image(qr_data_url, output_path)

    payload = {
        "running": bool(status.get("running")),
        "authenticated": bool(status.get("authenticated")),
        "message": str(status.get("message") or ""),
        "updatedAt": str(status.get("updatedAt") or ""),
        "url": str(status.get("url") or ""),
        "loginState": status.get("loginState") if isinstance(status.get("loginState"), dict) else {},
        "qrImagePath": qr_path,
        "douyinAuth": auth_status,
    }
    if args.json:
        print_payload(payload, True)
        return
    print(f"状态：{payload['message'] or ('已登录' if payload['authenticated'] else '等待登录')}")
    if qr_path:
        print(f"二维码图片：{qr_path}")
    if payload["authenticated"]:
        print("已保存本地抖音桥接 Cookie，可以回到网页执行“从抖音同步”。")
    elif not qr_path:
        print("未提取到真实二维码图片。可以重试 --show-qr、用 --phone/--sms-code 转发备用验证，或查看后台浏览器当前页面。")


def command_ask(args: argparse.Namespace) -> None:
    prompt = " ".join(args.prompt).strip()
    workspace_info = getattr(args, "workspace_info", None)
    workspace_info = dict(workspace_info) if isinstance(workspace_info, dict) else {}
    user_workspace_key = str(workspace_info.get("userWorkspaceKey") or DEFAULT_USER_WORKSPACE_KEY)
    workspace_key = str(
        workspace_info.get("key")
        or workspace_info.get("workspaceKey")
        or args.workspace
        or DEFAULT_WORKSPACE_KEY
    )
    workspace_info.setdefault("userWorkspaceKey", user_workspace_key)
    workspace_info.setdefault("key", workspace_key)
    settings, web_agent_context_receipt = load_web_agent_operation_context(
        ROOT,
        DB_PATH,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
    )

    def current_context_digest(_task_spec: TaskSpec) -> str:
        current_settings, current_receipt = load_web_agent_operation_context(
            ROOT,
            DB_PATH,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        )
        return build_web_agent_operation_context_digest(
            args.db,
            settings=current_settings,
            web_agent_context_receipt=current_receipt,
        )

    backend = ProcessBackend(
        max_workers=1,
        trusted_context={
            "databasePath": str(args.db.resolve()),
            "userWorkspaceKey": user_workspace_key,
            "workspaceKey": workspace_key,
            "workspaceInfo": workspace_info,
            "webAgentContextReceipt": web_agent_context_receipt,
        },
        context_digest_provider=current_context_digest,
    )
    scheduler = OperationScheduler(
        handler_registry=build_operation_handler_registry(),
        backends={"process": backend},
    )
    operation_key = f"cli_ask_{uuid.uuid4().hex}"
    try:
        scheduler.submit(TaskSpec.create(
            operation_key=operation_key,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            kind="web-agent.plan-analysis",
            payload={"prompt": prompt},
            timeout_seconds=120,
            backend_policy="process",
            persistence_policy="memory",
            actor="local-owner",
            role="owner",
            context_digest=build_web_agent_operation_context_digest(
                args.db,
                settings=settings,
                web_agent_context_receipt=web_agent_context_receipt,
            ),
        ), dispatch=True)
        receipt = scheduler.wait(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor="local-owner",
            role="owner",
            timeout=125,
        )
        if receipt["status"] != "succeeded":
            error = receipt.get("error") if isinstance(receipt.get("error"), dict) else {}
            raise CliError(str(error.get("message") or receipt.get("message") or "AI 分析规划失败"))
        print_payload(receipt.get("result") or {}, args.json)
    except OperationTimedOut as error:
        try:
            scheduler.cancel(
                user_workspace_key,
                workspace_key,
                operation_key,
                actor="local-owner",
                role="owner",
            )
        except Exception:
            pass
        raise CliError(str(error)) from error
    finally:
        scheduler.shutdown()


def command_import_file(args: argparse.Namespace) -> None:
    if args.preview_job:
        if args.file is not None:
            raise CliError("使用 --preview-job 提交预演时不得再次提供文件")
        if not str(args.plan_digest or "").strip():
            raise CliError("使用 --preview-job 提交预演时必须提供 --plan-digest")
    elif args.file is None:
        raise CliError("直接导入必须提供文件；或使用 --preview-job 提交已有预演")
    elif args.confirm_replace_schema:
        raise CliError("--confirm-replace-schema 仅用于提交已有 --preview-job，不能随首次上传传入")
    tools = load_import_tools()
    content_digest = ""
    request_key = cli_audit_request_key(args, "file-import")
    user_workspace_key, workspace_key, _ = cli_current_audit_scope(args)
    target_table_key = ""
    persistent_job_key = ""
    filename = args.file.name if args.file is not None else ""
    import_action = str(args.mode)
    import_unique_fields = list(args.unique_field)
    import_conflict_rule = str(args.conflict_rule or "")
    recovery_snapshot: dict[str, Any] | None = None
    recovery_snapshot_receipt: dict[str, Any] | None = None
    try:
        descriptor = cli_workspace_storage_descriptor(args.db)
        store = workspace_store(descriptor, project_root=ROOT)
        with closing(open_connection(args.db)) as connection:
            if args.preview_job:
                job = get_persistent_import_job(
                    connection,
                    str(args.preview_job),
                    user_workspace_key,
                    workspace_key,
                )
                schema_change = import_job_replace_schema_change(job)
                if str(job.get("execution")) != "preview" and not schema_change:
                    raise ImportRuntimeError(
                        "--preview-job 必须引用 preview-import 创建的任务，或字段变化后暂停的 replace 任务"
                    )
                if import_job_preview_is_expired(job):
                    with connection:
                        expiration = mark_import_job_preview_expired(connection, job)
                    expiration.details["jobKey"] = job["jobKey"]
                    raise expiration
                if str(job.get("planDigest") or "") != str(args.plan_digest):
                    raise ImportRuntimeError(
                        "导入计划摘要不匹配，请重新预演",
                        {"code": "IMPORT_PLAN_CHANGED", "jobKey": job["jobKey"]},
                    )
                upload = get_persistent_import_upload(
                    connection,
                    str(job["uploadToken"]),
                    user_workspace_key,
                    workspace_key,
                    allow_expired=True,
                    project_root=ROOT,
                )
                staging = upload.get("staging") if isinstance(upload.get("staging"), dict) else {}
                filename = str(upload["filename"])
                import_action = str(job["action"])
                target_table_key = str(job["tableKey"])
                import_unique_fields = list(job["uniqueFields"])
                import_conflict_rule = str(job["conflictRule"])
                if job["status"] == "preview-ready":
                    if schema_change and not bool(args.confirm_replace_schema):
                        raise ImportRuntimeConflict(
                            "替换整表字段发生变化，提交时必须提供 --confirm-replace-schema",
                            {
                                "code": "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED",
                                "jobKey": job["jobKey"],
                                "planDigest": str(job["planDigest"]),
                                "schemaChange": schema_change,
                            },
                        )
                    current_revision = (
                        replace_schema_plan_revision(connection, target_table_key, schema_change)
                        if schema_change
                        else table_import_revision(connection, target_table_key)
                        if import_action != "create"
                        else "new-table"
                    )
                    if current_revision != str(job["targetRevision"]):
                        with connection:
                            update_persistent_import_job(
                                connection,
                                str(job["jobKey"]),
                                user_workspace_key,
                                workspace_key,
                                status="preview-stale",
                                stage="preview-stale",
                                progress=100,
                                message="目标数据在预演后已变化，请重新预演",
                                error={"code": "IMPORT_PREVIEW_STALE", "message": "目标数据在预演后已变化"},
                            )
                        raise ImportRuntimeError(
                            "目标数据在预演后已变化，请重新预演",
                            {"code": "IMPORT_PREVIEW_STALE", "jobKey": job["jobKey"]},
                        )
                    with connection:
                        if schema_change:
                            job = mark_import_job_replace_schema_confirmed(connection, job)
                        update_persistent_import_job(
                            connection,
                            str(job["jobKey"]),
                            user_workspace_key,
                            workspace_key,
                            status="committing",
                            stage="committing",
                            progress=55,
                            message="已确认导入，等待 CLI 事务写入",
                        )
                    job = get_persistent_import_job(
                        connection,
                        str(job["jobKey"]),
                        user_workspace_key,
                        workspace_key,
                    )
                elif job["status"] not in {"committing", "succeeded"}:
                    raise ImportRuntimeError(
                        "当前预演任务不能提交",
                        {"status": job["status"], "jobKey": job["jobKey"]},
                    )
            else:
                source_path = args.file.expanduser().resolve()
                if import_action != "create":
                    if not args.table:
                        raise CliError(f"{import_action} 导入需要指定 --table")
                    target_table_key = resolve_table_key(connection, args.table)
                    tools["assert_generic_import_target_writable"](target_table_key)
                job, upload, staging, _ = prepare_synchronous_import_job(
                    connection,
                    project_root=ROOT,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    source_path=source_path,
                    action=import_action,
                    table_key=target_table_key,
                    unique_fields=import_unique_fields,
                    conflict_rule=import_conflict_rule,
                    request_key=request_key,
                    import_engine=store.import_engine(),
                )
            persistent_job_key = str(job["jobKey"])
            content_digest = str(upload["sha256"])
            plan_digest = str(job.get("planDigest") or "")
            staging_warnings = [str(item) for item in staging.get("warnings") or []]
            if import_action == "replace" and job["status"] == "succeeded":
                stored_result = job.get("result") if isinstance(job.get("result"), dict) else {}
                stored_snapshot = (
                    stored_result.get("recoverySnapshot")
                    if isinstance(stored_result.get("recoverySnapshot"), dict)
                    else None
                )
                if stored_snapshot:
                    recovery_snapshot_receipt = dict(stored_snapshot)

        if import_action == "replace" and job["status"] != "succeeded":
            recovery_snapshot = cli_recovery_snapshot(
                args,
                request_key=request_key,
                reason="before-import-replace",
                label=f"替换整表前 · {filename}",
            )
            recovery_snapshot_receipt = cli_recovery_snapshot_receipt(recovery_snapshot)

        audit_event_key = f"audit-{uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex}"
        with closing(open_connection(args.db)) as connection:
            current = get_persistent_import_job(
                connection,
                persistent_job_key,
                user_workspace_key,
                workspace_key,
            )
            if current["status"] not in {"committing", "succeeded"}:
                raise ImportValidationError("持久导入任务状态已变化，未执行写入", {"status": current["status"]})

            def mutation(target: Any) -> dict[str, Any]:
                result, _ = commit_synchronous_import_job(
                    target,
                    project_root=ROOT,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    job_key=persistent_job_key,
                    plan_digest=plan_digest,
                    request_key=request_key,
                    source="cli",
                    recovery_snapshot=recovery_snapshot_receipt,
                    audit=public_audit_receipt(
                        event_key=audit_event_key,
                        request_key=request_key,
                        replayed=False,
                    ),
                    confirm_replace_schema=bool(args.confirm_replace_schema),
                )
                return result

            outcome = cli_audited_mutation(
                args,
                connection,
                request_prefix="file-import",
                request_key=request_key,
                object_type="data-import",
                object_key=target_table_key or f"new-source:{filename}",
                action=import_action,
                details={
                    "filename": filename,
                    "contentDigest": content_digest,
                    "targetTableKey": target_table_key,
                    "uniqueFields": import_unique_fields,
                    "conflictRule": import_conflict_rule,
                    "persistentJobKey": persistent_job_key,
                    "planDigest": plan_digest,
                    **import_job_replace_schema_audit_details(current),
                    **({
                        "recoverySnapshotKey": recovery_snapshot_receipt["snapshotKey"],
                        "recoverySnapshotDigest": recovery_snapshot_receipt["manifestSha256"],
                    } if recovery_snapshot_receipt else {}),
                },
                mutation=mutation,
                event_key=audit_event_key,
            )
            result = outcome.value
            if result is None:
                replayed_job = get_persistent_import_job(
                    connection,
                    persistent_job_key,
                    user_workspace_key,
                    workspace_key,
                )
                stored = replayed_job.get("result") if isinstance(replayed_job.get("result"), dict) else {}
                result = dict(stored.get("importResult") or {})
                if not result:
                    raise RuntimeError("导入已重放，但无法恢复持久回执")
    except (tools["ImportValidationError"], ImportRuntimeError) as error:
        error_details = getattr(error, "details", {})
        failure_job_key = persistent_job_key or str(error_details.get("persistentJobKey") or "")
        if not persistent_job_key:
            persistent_job_key = str(
                error_details.get("persistentJobKey")
                or error_details.get("jobKey")
                or ""
            )
        if failure_job_key and error_details.get("code") not in {
            "IMPORT_PREVIEW_STALE",
            "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED",
        }:
            try:
                with closing(open_connection(args.db)) as failure_connection:
                    fail_synchronous_import_job(
                        failure_connection,
                        failure_job_key,
                        error,
                        user_workspace_key=user_workspace_key,
                        workspace_key=workspace_key,
                        details=getattr(error, "details", {}),
                    )
            except Exception:
                pass
        failure_request_key = f"{request_key[:180]}:failed"
        with closing(open_connection(args.db)) as connection:
            failure_outcome = cli_audited_mutation(
                args,
                connection,
                request_prefix="file-import-failed",
                request_key=failure_request_key,
                object_type="import-job",
                object_key=failure_request_key,
                action="record-failure",
                details={
                    "filename": filename,
                    "mode": import_action,
                    "contentDigest": content_digest,
                    "targetTableKey": target_table_key,
                    "errorType": type(error).__name__,
                    "errorDetailKeys": sorted(str(key) for key in error.details),
                },
                mutation=lambda target: tools["record_failed_import_job"](
                    target,
                    filename,
                    import_action,
                    table_key=target_table_key,
                    source="cli",
                    error_message=str(error),
                    details=error.details,
                ),
            )
        payload = {"error": str(error), **error.details}
        payload["audit"] = failure_outcome.receipt()
        print_payload(payload, args.json)
        raise SystemExit(1)

    with closing(open_connection(args.db)) as postprocess_connection:
        result, postprocess_warnings = complete_synchronous_import_postprocess(
            postprocess_connection,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            job_key=persistent_job_key,
        )
    payload_refreshed, warnings = refresh_payload_files_after_commit(
        args.db,
        action_label="文件导入",
    )
    print_payload({
        "importResult": result,
        "persistentImportJobKey": persistent_job_key,
        "committed": True,
        "payloadRefreshed": payload_refreshed,
        "warnings": [*postprocess_warnings, *warnings],
        **({"recoverySnapshot": recovery_snapshot_receipt} if recovery_snapshot_receipt else {}),
        "audit": outcome.receipt(),
    }, args.json)


def add_cli_audit_request_argument(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--request-key",
        "--request-id",
        dest="request_key",
        default="",
        help="审计幂等键；重试时复用",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ABCD 的受控 CLI 入口")
    parser.add_argument(
        "--db",
        type=Path,
        default=DB_PATH,
        help="DuckDB 业务库路径；自定义路径仅用于开发者控制的 tmp/ .duckdb 副本",
    )
    parser.add_argument("--workspace", default="", help="按工作区键选择隔离数据库；不能与自定义 --db 同时使用")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果，方便 CLIAgent 或外部 harness 读取")
    parser.add_argument(
        "--auth-password-stdin",
        action="store_true",
        help="从标准输入读取一行现有用户工作区密码；必须写在子命令之前",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ask = subparsers.add_parser("ask", help="把自然语言需求转换为安全 CLI 操作建议，不直接写入数据")
    ask.add_argument("prompt", nargs=argparse.REMAINDER, help="自然语言需求")
    ask.set_defaults(func=command_ask)

    status = subparsers.add_parser("status", help="巡检当前数据源、视图、仪表盘、导入任务和配置健康")
    status.set_defaults(func=command_status)

    system_events_cmd = subparsers.add_parser("system-events", help="查看最近系统运行事件")
    system_events_cmd.add_argument("--limit", type=int, default=50)
    system_events_cmd.set_defaults(func=command_system_events)

    audit_events_cmd = subparsers.add_parser("audit-events", help="查看当前沙盒的操作审计记录")
    audit_events_cmd.add_argument("--limit", type=int, default=100)
    audit_events_cmd.set_defaults(func=command_audit_events)

    list_user_workspaces_cmd = subparsers.add_parser("list-user-workspaces", help="列出用户工作区；不显示密码哈希")
    list_user_workspaces_cmd.add_argument(
        "--status", choices=["active", "archived", "all"], default="active", help="按生命周期状态过滤"
    )
    list_user_workspaces_cmd.set_defaults(func=command_list_user_workspaces)

    rename_user_workspace_cmd = subparsers.add_parser("rename-user-workspace", help="修改用户工作区显示名；默认只预览")
    rename_user_workspace_cmd.add_argument("user_workspace", help="用户工作区键")
    rename_user_workspace_cmd.add_argument("--name", required=True, help="新的显示名")
    rename_user_workspace_cmd.add_argument("--yes", action="store_true", help="确认改名")
    rename_user_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    rename_user_workspace_cmd.set_defaults(func=command_rename_user_workspace)

    archive_user_workspace_cmd = subparsers.add_parser(
        "archive-user-workspace",
        help="归档用户工作区及其全部沙盒；默认只预览",
    )
    archive_user_workspace_cmd.add_argument("user_workspace", help="用户工作区键")
    archive_user_workspace_cmd.add_argument("--yes", action="store_true", help="确认归档")
    archive_user_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    archive_user_workspace_cmd.add_argument(
        "--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数"
    )
    archive_user_workspace_cmd.set_defaults(func=command_user_workspace_lifecycle)

    restore_user_workspace_cmd = subparsers.add_parser(
        "restore-user-workspace",
        help="恢复回收站中的用户工作区；默认只预览",
    )
    restore_user_workspace_cmd.add_argument("user_workspace", help="用户工作区键")
    restore_user_workspace_cmd.add_argument("--yes", action="store_true", help="确认恢复")
    restore_user_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    restore_user_workspace_cmd.add_argument(
        "--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数"
    )
    restore_user_workspace_cmd.set_defaults(func=command_user_workspace_lifecycle)

    list_workspace_members_cmd = subparsers.add_parser("list-workspace-members", help="列出用户工作区成员和角色")
    list_workspace_members_cmd.add_argument("user_workspace")
    list_workspace_members_cmd.set_defaults(func=command_list_workspace_members)

    set_workspace_member_cmd = subparsers.add_parser("set-workspace-member", help="新增或更新用户工作区成员角色")
    set_workspace_member_cmd.add_argument("user_workspace")
    set_workspace_member_cmd.add_argument("member")
    set_workspace_member_cmd.add_argument("--name", required=True)
    set_workspace_member_cmd.add_argument("--role", choices=["owner", "editor", "viewer"], required=True)
    set_workspace_member_cmd.add_argument("--disabled", action="store_true")
    set_workspace_member_cmd.add_argument("--password-stdin", action="store_true", help="从标准输入读取一行成员独立密码")
    set_workspace_member_cmd.add_argument("--yes", action="store_true")
    set_workspace_member_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    set_workspace_member_cmd.set_defaults(func=command_set_workspace_member)

    create_user_workspace_cmd = subparsers.add_parser("create-user-workspace", help="创建用户工作区及其首个沙盒工作区")
    create_user_workspace_cmd.add_argument("--name", required=True, help="负责人、部门或公司名称")
    create_user_workspace_cmd.add_argument("--source-workspace", default="", help="用于复制数据库结构的源工作区；默认使用当前默认工作区")
    create_password_group = create_user_workspace_cmd.add_mutually_exclusive_group()
    create_password_group.add_argument("--password-stdin", action="store_true", help="从标准输入读取一行新工作区密码")
    create_password_group.add_argument("--no-password", action="store_true", help="明确确认创建无密码用户工作区")
    create_user_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    create_user_workspace_cmd.set_defaults(func=command_create_user_workspace)

    list_workspaces_cmd = subparsers.add_parser("list-workspaces", help="列出指定用户工作区下的工作区及健康摘要")
    list_workspaces_cmd.add_argument("--user-workspace", default="", help="只列出该用户工作区的内容")
    list_workspaces_cmd.add_argument(
        "--status", choices=["active", "archived", "all"], default="all", help="按生命周期状态过滤"
    )
    list_workspaces_cmd.set_defaults(func=command_list_workspaces)

    rename_workspace_cmd = subparsers.add_parser("rename-workspace", help="修改沙盒工作区显示名；默认只预览")
    rename_workspace_cmd.add_argument("workspace", help="工作区键")
    rename_workspace_cmd.add_argument("--name", required=True, help="新的显示名")
    rename_workspace_cmd.add_argument("--yes", action="store_true", help="确认改名")
    rename_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    rename_workspace_cmd.set_defaults(func=command_rename_workspace)

    create_workspace_cmd = subparsers.add_parser("create-workspace", help="创建空白工作区或复制现有工作区")
    create_workspace_cmd.add_argument("--name", required=True, help="工作区名称")
    create_workspace_cmd.add_argument("--mode", choices=["blank", "clone"], default="clone", help="空白创建或复制源工作区")
    create_workspace_cmd.add_argument("--source-workspace", default="", help="提供结构或复制内容的源工作区键；默认使用所属用户的默认工作区")
    create_workspace_cmd.add_argument("--user-workspace", default="", help="目标用户工作区；必须与源数据环境属于同一父级")
    create_workspace_cmd.add_argument("--yes", action="store_true", help="确认创建")
    create_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")
    create_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    create_workspace_cmd.set_defaults(func=command_create_workspace)

    archive_workspace_cmd = subparsers.add_parser("archive-workspace", help="归档工作区；默认只预览")
    archive_workspace_cmd.add_argument("workspace", help="工作区键")
    archive_workspace_cmd.add_argument("--yes", action="store_true", help="确认归档")
    archive_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    archive_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")
    archive_workspace_cmd.set_defaults(func=command_workspace_lifecycle)

    restore_workspace_cmd = subparsers.add_parser("restore-workspace", help="恢复回收站中的工作区；默认只预览")
    restore_workspace_cmd.add_argument("workspace", help="工作区键")
    restore_workspace_cmd.add_argument("--yes", action="store_true", help="确认恢复")
    restore_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    restore_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")
    restore_workspace_cmd.set_defaults(func=command_workspace_lifecycle)

    delete_workspace_cmd = subparsers.add_parser("delete-workspace", help="彻底删除回收站中的工作区；默认只预览")
    delete_workspace_cmd.add_argument("workspace", help="工作区键")
    delete_workspace_cmd.add_argument("--yes", action="store_true", help="确认永久删除数据库和全部配置")
    delete_workspace_cmd.add_argument(
        "--confirm-name",
        default="",
        metavar="CURRENT_FULL_NAME",
        help="永久删除时再次输入对象当前完整名称；必须与 --yes 同时使用并完全一致",
    )
    delete_workspace_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    delete_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")
    delete_workspace_cmd.set_defaults(func=command_workspace_lifecycle)

    list_snapshots_cmd = subparsers.add_parser("list-workspace-snapshots", help="列出一个沙盒的恢复点")
    list_snapshots_cmd.add_argument("workspace", help="工作区键")
    list_snapshots_cmd.add_argument(
        "--status", choices=["ready", "invalid", "missing", "all"], default="all", help="按校验状态过滤"
    )
    list_snapshots_cmd.set_defaults(func=command_list_workspace_snapshots)

    verify_snapshot_cmd = subparsers.add_parser("verify-workspace-snapshot", help="完整校验一个沙盒恢复点")
    verify_snapshot_cmd.add_argument("workspace", help="源工作区键")
    verify_snapshot_cmd.add_argument("snapshot", help="恢复点键")
    verify_snapshot_cmd.set_defaults(func=command_verify_workspace_snapshot)

    create_snapshot_cmd = subparsers.add_parser("create-workspace-snapshot", help="创建手动恢复点；默认只预览")
    create_snapshot_cmd.add_argument("workspace", help="源工作区键")
    create_snapshot_cmd.add_argument("--label", default="", help="恢复点标签")
    create_snapshot_cmd.add_argument("--yes", action="store_true", help="确认创建并完整校验")
    create_snapshot_cmd.add_argument("--request-key", "--request-id", dest="request_key", default="")
    create_snapshot_cmd.set_defaults(func=command_create_workspace_snapshot)

    douyin_auth = subparsers.add_parser("douyin-auth", help="抖音登录桥接：启动电脑端本地浏览器、提取二维码图片资源")
    douyin_auth.add_argument("--keyword", default="", help="打开抖音登录页时使用的上下文关键词")
    douyin_auth.add_argument("--status", action="store_true", help="只查看当前桥接状态")
    douyin_auth.add_argument("--show-qr", action="store_true", help="切换到二维码登录并保存二维码图片")
    douyin_auth.add_argument("--phone", default="", help="备用：把手机号转发到本机官方抖音登录页，不保存")
    douyin_auth.add_argument("--sms-code", default="", help="备用：把短信验证码转发到本机官方抖音登录页，不保存")
    douyin_auth.add_argument("--qr-output", default="", help="二维码图片输出路径，默认 tmp/douyin_auth_qr.png")
    douyin_auth.add_argument("--no-interactive", action="store_true", help="兼容旧脚本参数；不会主动询问手机号和验证码")
    douyin_auth.set_defaults(func=command_douyin_auth)

    list_tables = subparsers.add_parser("list-tables", help="列出前端导航中的数据表")
    list_tables.set_defaults(func=command_list_tables)

    rename_source = subparsers.add_parser("rename-source", help="重命名左侧数据源显示名，不改物理表和业务明细")
    rename_source.add_argument("source", help="数据源名称、moduleKey 或 table_xx")
    rename_source.add_argument("--name", required=True, help="新的数据源显示名")
    add_cli_audit_request_argument(rename_source)
    rename_source.set_defaults(func=command_rename_source)

    delete_source = subparsers.add_parser("delete-source", help="预检或删除数据源物理表及相关配置；默认只预检")
    delete_source.add_argument("source", help="数据源名称、moduleKey 或 table_xx")
    delete_source.add_argument("--yes", action="store_true", help="确认删除；不加时只输出影响预检")
    add_cli_audit_request_argument(delete_source)
    delete_source.set_defaults(func=command_delete_source)

    inspect_table = subparsers.add_parser("inspect-table", help="查看数据表字段、视图和导入策略")
    inspect_table.add_argument("table", help="表名、模块键或 table_xx")
    inspect_table.set_defaults(func=command_inspect_table)

    set_field_config = subparsers.add_parser("set-field-config", help="修改单个字段的显示名、默认显示、筛选和排序配置")
    set_field_config.add_argument("table", help="表名、模块键或 table_xx")
    set_field_config.add_argument("--field", required=True, help="字段名")
    set_field_config.add_argument("--label", default=None, help="显示名；不传则保留原值")
    set_field_config.add_argument("--visible", action="store_true", help="设为默认显示")
    set_field_config.add_argument("--hidden", action="store_true", help="设为默认隐藏")
    set_field_config.add_argument("--filterable", action="store_true", help="允许作为筛选字段")
    set_field_config.add_argument("--not-filterable", action="store_true", help="不作为筛选字段候选")
    set_field_config.add_argument("--sortable", action="store_true", help="允许排序")
    set_field_config.add_argument("--not-sortable", action="store_true", help="不作为排序字段")
    set_field_config.add_argument("--width", type=int, default=None, help="预览宽度，80-520")
    add_cli_audit_request_argument(set_field_config)
    set_field_config.set_defaults(func=command_set_field_config)

    infer_semantics = subparsers.add_parser("infer-semantics", help="按字段名、类型和样本值推断字段语义；默认只预览")
    infer_semantics.add_argument("--table", default="", help="只推断某张数据源；默认全部数据源")
    infer_semantics.add_argument("--yes", action="store_true", help="写入字段语义配置")
    infer_semantics.add_argument("--overwrite-manual", action="store_true", help="覆盖人工设置的字段语义")
    add_cli_audit_request_argument(infer_semantics)
    infer_semantics.set_defaults(func=command_infer_semantics)

    list_semantics_cmd = subparsers.add_parser("list-semantics", help="列出字段语义配置")
    list_semantics_cmd.add_argument("--table", default="", help="只列出某张数据源")
    list_semantics_cmd.set_defaults(func=command_list_semantics)

    set_semantic = subparsers.add_parser("set-semantic", help="人工设置单个字段的语义角色和分析用途")
    set_semantic.add_argument("table")
    set_semantic.add_argument("field")
    set_semantic.add_argument("--role", required=True, choices=["time", "measure", "dimension", "identifier", "status", "text"])
    set_semantic.add_argument("--tag", action="append", default=[], help="语义标签，可重复或逗号分隔")
    set_semantic.add_argument("--usage", action="append", default=[], help="分析用途，如 groupable,aggregatable,joinable,uniqueKeyCandidate；no- 前缀表示关闭")
    set_semantic.add_argument("--confidence", type=float, default=1.0)
    set_semantic.add_argument("--note", default="")
    add_cli_audit_request_argument(set_semantic)
    set_semantic.set_defaults(func=command_set_semantic)

    infer_metrics = subparsers.add_parser("infer-metrics", help="根据字段语义推断常用指标；默认只预览")
    infer_metrics.add_argument("--table", default="", help="只推断某张数据源；默认全部数据源")
    infer_metrics.add_argument("--yes", action="store_true", help="写入指标定义")
    add_cli_audit_request_argument(infer_metrics)
    infer_metrics.set_defaults(func=command_infer_metrics)

    list_metrics_cmd = subparsers.add_parser("list-metrics", help="列出已保存的指标口径")
    list_metrics_cmd.add_argument("--table", default="", help="只列出某张数据源")
    list_metrics_cmd.add_argument("--all", action="store_true", help="包含已停用指标")
    list_metrics_cmd.set_defaults(func=command_list_metrics)

    list_calculated = subparsers.add_parser("list-calculated-fields", help="列出附加字段；附加字段不属于源文件物理字段")
    list_calculated.add_argument("--table", default="", help="只列出某张数据源")
    list_calculated.add_argument("--all", action="store_true", help="包含已停用附加字段")
    list_calculated.set_defaults(func=command_list_calculated_fields)

    add_calculated = subparsers.add_parser("add-calculated-field", help="新增或更新附加字段；不修改源表物理列")
    add_calculated.add_argument("--id", default="", help="附加字段键；更新时传入")
    add_calculated.add_argument("--table", required=True, help="目标数据表")
    add_calculated.add_argument("--name", required=True, help="附加字段名称")
    add_calculated.add_argument("--label", default="", help="显示名")
    add_calculated.add_argument("--formula", required=True, help="逐行计算公式")
    add_calculated.add_argument("--value-type", default="number", choices=["number", "text", "date", "boolean"])
    add_calculated.add_argument("--value-format", default="auto", choices=["auto", "number", "currency", "percent"])
    add_calculated.add_argument("--origin", default="manual", choices=["manual", "agent"])
    add_calculated.add_argument("--agent-managed", action="store_true")
    add_calculated.add_argument("--disabled", action="store_true")
    add_cli_audit_request_argument(add_calculated)
    add_calculated.set_defaults(func=command_add_calculated_field)

    prune_ai = subparsers.add_parser("prune-ai-metadata", help="清理已删除数据源残留的字段语义和指标定义；默认只预览")
    prune_ai.add_argument("--yes", action="store_true", help="确认删除无效 AI 元数据")
    add_cli_audit_request_argument(prune_ai)
    prune_ai.set_defaults(func=command_prune_ai_metadata)

    add_metric = subparsers.add_parser("add-metric", help="新增或更新一个指标口径")
    add_metric.add_argument("--id", default="", help="指标键；不传则自动生成")
    add_metric.add_argument("--name", required=True)
    add_metric.add_argument("--table", required=True)
    add_metric.add_argument("--field", default="")
    add_metric.add_argument("--agg", default="count", choices=["count", "count-distinct", "sum", "avg", "min", "max"])
    add_metric.add_argument("--time-field", default="")
    add_metric.add_argument("--filter", action="append", default=[], help="字段:操作符:值，可重复")
    add_metric.add_argument("--value-format", default="number", choices=["number", "currency", "percent"])
    add_metric.add_argument("--description", default="")
    add_cli_audit_request_argument(add_metric)
    add_metric.set_defaults(func=command_add_metric)

    query_metric = subparsers.add_parser("query-metric", help="按已保存指标执行安全聚合查询")
    query_metric.add_argument("metric")
    query_metric.add_argument("--group", action="append", default=[], help="分组字段，时间字段可写 字段:month:别名")
    query_metric.add_argument("--time-grain", default="", choices=["", "day", "month", "quarter", "year"])
    query_metric.add_argument("--filter", action="append", default=[], help="字段:操作符:值，可重复")
    query_metric.add_argument("--sort", default="")
    query_metric.add_argument("--limit", type=int, default=100)
    query_metric.set_defaults(func=command_query_metric)

    llm_config = subparsers.add_parser("llm-config", help="查看、保存或测试全局 DeepSeek V4 配置")
    llm_config.add_argument("--set", action="store_true", help="保存全局 DeepSeek V4 配置")
    llm_config.add_argument("--test", action="store_true", help="测试当前全局模型连接；可与 --set 同时使用")
    llm_config.add_argument("--api-key", default="", help="API key；不会输出到结果中")
    llm_config.add_argument("--api-key-env", default=DEEPSEEK_API_KEY_ENV_NAMES[0], help="从环境变量读取 API key")
    llm_config.add_argument("--base-url", default=DEEPSEEK_BASE_URL)
    llm_config.add_argument("--model", default=DEFAULT_DEEPSEEK_MODEL)
    llm_config.add_argument("--match-model", default=LEGACY_DEEPSEEK_MATCH_MODEL)
    llm_config.add_argument("--model-variant", choices=tuple(DEEPSEEK_MODEL_IDS), default="", help="全局 DeepSeek V4 模型版本")
    llm_config.add_argument("--reasoning-effort", default=DEFAULT_DEEPSEEK_REASONING_EFFORT)
    llm_config.add_argument("--no-thinking", action="store_true")
    llm_config.add_argument("--request-key", "--request-id", dest="request_key", default="", help="审计幂等键；重试时复用")
    llm_config.set_defaults(func=command_llm_config)

    recommend_indexes_cmd = subparsers.add_parser("recommend-indexes", help="根据字段语义推荐 DuckDB ART 等值索引")
    recommend_indexes_cmd.add_argument("--table", default="", help="只推荐某张数据源")
    recommend_indexes_cmd.add_argument("--limit", type=int, default=30)
    add_cli_audit_request_argument(recommend_indexes_cmd)
    recommend_indexes_cmd.set_defaults(func=command_recommend_indexes)

    create_index = subparsers.add_parser("create-index", help="为指定表字段创建推荐索引")
    create_index.add_argument("table")
    create_index.add_argument("field")
    create_index.add_argument("--dry-run", action="store_true", help="只校验并显示计划，不创建索引")
    create_index.add_argument("--yes", action="store_true")
    add_cli_audit_request_argument(create_index)
    create_index.set_defaults(func=command_create_index)

    recommend_relations = subparsers.add_parser("recommend-relationships", help="根据字段语义和样本值推荐可保存的数据源关系")
    recommend_relations.add_argument("--limit", type=int, default=30)
    recommend_relations.set_defaults(func=command_recommend_relationships)

    list_views = subparsers.add_parser("list-views", help="列出保存的表格视图")
    list_views.add_argument("--table", default="", help="只查看某张数据表的视图")
    list_views.set_defaults(func=command_list_views)

    copy_view = subparsers.add_parser("copy-view", help="复制一个保存视图及其字段、筛选、排序和搜索配置")
    copy_view.add_argument("view", help="源视图键或唯一视图名称")
    copy_view.add_argument("--name", default="", help="新视图名称，默认 源视图 - 副本")
    copy_view.add_argument("--tag", default=None, help="新视图副标题；不传则沿用源视图")
    copy_view.add_argument("--origin", default="manual", choices=["manual", "agent"], help="新视图来源标记")
    copy_view.add_argument("--agent-managed", action="store_true", help="允许受控 AI 动作后续管理这个新视图")
    add_cli_audit_request_argument(copy_view)
    copy_view.set_defaults(func=command_copy_view)

    list_dashboards = subparsers.add_parser("list-dashboards", help="列出仪表盘和组件")
    list_dashboards.add_argument("--dashboard", default="", help="只列出指定仪表盘 ID 或唯一名称")
    list_dashboards.set_defaults(func=command_list_dashboards)

    dashboard_versions_cmd = subparsers.add_parser("dashboard-versions", help="查看看板版本历史")
    dashboard_versions_cmd.add_argument("--dashboard", required=True)
    dashboard_versions_cmd.add_argument("--limit", type=int, default=50)
    dashboard_versions_cmd.set_defaults(func=command_dashboard_versions)

    restore_dashboard_version_cmd = subparsers.add_parser("restore-dashboard-version", help="恢复看板历史版本并保留当前快照")
    restore_dashboard_version_cmd.add_argument("--dashboard", required=True)
    restore_dashboard_version_cmd.add_argument("--version-id", type=int, required=True)
    restore_dashboard_version_cmd.add_argument("--actor", default="local-owner")
    restore_dashboard_version_cmd.add_argument("--yes", action="store_true")
    add_cli_audit_request_argument(restore_dashboard_version_cmd)
    restore_dashboard_version_cmd.set_defaults(func=command_restore_dashboard_version)

    add_dashboard = subparsers.add_parser("add-dashboard", help="新增一个仪表盘页面")
    add_dashboard.add_argument("--id", default="", help="自定义仪表盘 ID")
    add_dashboard.add_argument("--name", required=True, help="仪表盘名称")
    add_dashboard.add_argument("--origin", default="manual", choices=["manual", "agent"], help="仪表盘来源标记")
    add_dashboard.add_argument("--agent-managed", action="store_true", help="允许受控 AI 动作后续管理这个仪表盘")
    add_cli_audit_request_argument(add_dashboard)
    add_dashboard.set_defaults(func=command_add_dashboard)

    copy_dashboard = subparsers.add_parser("copy-dashboard", help="复制仪表盘页面、组件、布局和筛选")
    copy_dashboard.add_argument("dashboard_id", help="源仪表盘 ID")
    copy_dashboard.add_argument("--id", default="", help="自定义新仪表盘 ID")
    copy_dashboard.add_argument("--name", required=True, help="新仪表盘名称")
    copy_dashboard.add_argument("--origin", default="manual", choices=["manual", "agent"], help="新仪表盘来源标记")
    copy_dashboard.add_argument("--agent-managed", action="store_true", help="允许受控 AI 动作后续管理这个新仪表盘")
    add_cli_audit_request_argument(copy_dashboard)
    copy_dashboard.set_defaults(func=command_copy_dashboard)

    rename_dashboard = subparsers.add_parser("rename-dashboard", help="重命名仪表盘页面")
    rename_dashboard.add_argument("dashboard_id", help="仪表盘 ID")
    rename_dashboard.add_argument("--name", required=True, help="新名称")
    add_cli_audit_request_argument(rename_dashboard)
    rename_dashboard.set_defaults(func=command_rename_dashboard)

    retarget_dashboard_widgets = subparsers.add_parser("retarget-dashboard-widgets", help="将普通表组件批量改用指定数据源")
    retarget_dashboard_widgets.add_argument("dashboard_id", help="仪表盘 ID")
    retarget_dashboard_widgets.add_argument("--table", required=True, help="目标数据源表；跳过文本、跨表关系和保存视图组件")
    add_cli_audit_request_argument(retarget_dashboard_widgets)
    retarget_dashboard_widgets.set_defaults(func=command_retarget_dashboard_widgets)

    remove_dashboard = subparsers.add_parser("remove-dashboard", help="删除仪表盘页面及其组件")
    remove_dashboard.add_argument("dashboard_id", help="仪表盘 ID")
    remove_dashboard.add_argument("--yes", action="store_true", help="确认删除")
    add_cli_audit_request_argument(remove_dashboard)
    remove_dashboard.set_defaults(func=command_remove_dashboard)

    list_filters = subparsers.add_parser("list-filters", help="列出仪表盘筛选规则")
    list_filters.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    list_filters.add_argument("--table", default="", help="只分类绑定指定数据表的 applicable/stale 规则；不传时使用当前看板组件的数据源集合")
    list_filters.set_defaults(func=command_list_filters)

    add_filter = subparsers.add_parser("add-filter", help="新增仪表盘筛选规则")
    add_filter.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    add_filter.add_argument("--table", default="", help="筛选字段所属数据源；同名字段跨表时必须明确指定")
    add_filter.add_argument("--id", default="", help="自定义筛选器 ID")
    add_filter.add_argument("--field", required=True, help="筛选字段")
    add_filter.add_argument("--operator", default="contains", choices=sorted(DASHBOARD_FILTER_OPERATORS), help="筛选操作符")
    add_filter.add_argument("--value", default="", help="筛选值。in 用逗号分隔，between 用 起始,结束")
    add_filter.add_argument("--disabled", action="store_true", help="新增后先禁用")
    add_cli_audit_request_argument(add_filter)
    add_filter.set_defaults(func=command_add_filter)

    set_filter = subparsers.add_parser("set-filter", help="修改仪表盘筛选规则")
    set_filter.add_argument("filter_id", help="筛选器 ID")
    set_filter.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    set_filter.add_argument("--table", default="", help="筛选字段所属数据源；改字段或消除同名歧义时使用")
    set_filter.add_argument("--field", default=None, help="筛选字段")
    set_filter.add_argument("--operator", default=None, help="筛选操作符")
    set_filter.add_argument("--value", default=None, help="筛选值。in 用逗号分隔，between 用 起始,结束")
    set_filter.add_argument("--enable", action="store_true", help="启用筛选器")
    set_filter.add_argument("--disable", action="store_true", help="禁用筛选器")
    add_cli_audit_request_argument(set_filter)
    set_filter.set_defaults(func=command_set_filter)

    remove_filter = subparsers.add_parser("remove-filter", help="删除仪表盘筛选规则")
    remove_filter.add_argument("filter_id", help="筛选器 ID")
    remove_filter.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    remove_filter.add_argument("--yes", action="store_true", help="确认删除")
    add_cli_audit_request_argument(remove_filter)
    remove_filter.set_defaults(func=command_remove_filter)

    remove_stale_filters = subparsers.add_parser("remove-stale-filters", help="清除判定范围内已经失效的仪表盘筛选规则")
    remove_stale_filters.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    remove_stale_filters.add_argument("--table", default="", help="只清除绑定指定数据表且已失效的规则；不传时使用当前看板组件的数据源集合")
    remove_stale_filters.add_argument("--yes", action="store_true", help="确认清除失效筛选")
    add_cli_audit_request_argument(remove_stale_filters)
    remove_stale_filters.set_defaults(func=command_remove_stale_filters)

    clear_filters = subparsers.add_parser("clear-filters", help="批量清空仪表盘全局筛选")
    clear_filters.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    clear_filters.add_argument("--scope", default="applicable", choices=["applicable", "stale", "all", "disabled"], help="清空范围：当前数据源有效筛选、失效筛选、全部筛选或禁用筛选")
    clear_filters.add_argument("--table", default="", help="applicable/stale 只处理绑定指定数据表的规则；不传时使用当前看板组件的数据源集合")
    clear_filters.add_argument("--yes", action="store_true", help="确认清空筛选")
    add_cli_audit_request_argument(clear_filters)
    clear_filters.set_defaults(func=command_clear_filters)

    list_relations = subparsers.add_parser("list-relationships", help="列出数据源之间的字段关系")
    list_relations.set_defaults(func=command_list_relationships)

    relation_history_cmd = subparsers.add_parser("relationship-validation-history", help="查看关系验证历史")
    relation_history_cmd.add_argument("--relationship", default="")
    relation_history_cmd.add_argument("--limit", type=int, default=50)
    relation_history_cmd.set_defaults(func=command_relationship_validation_history)

    link_relation_widgets = subparsers.add_parser("link-relationship-widgets", help="把历史跨表组件按字段签名绑定到已保存关系")
    link_relation_widgets.add_argument("--relationship", default="", help="只绑定指定关系 ID 的匹配组件")
    link_relation_widgets.add_argument("--dashboard", default="", help="只扫描指定仪表盘 ID 或名称")
    link_relation_widgets.add_argument("--include-disabled", action="store_true", help="允许绑定到禁用关系；默认只使用启用关系")
    link_relation_widgets.add_argument("--yes", action="store_true", help="确认写入组件 relationKey；不传时只预览")
    add_cli_audit_request_argument(link_relation_widgets)
    link_relation_widgets.set_defaults(func=command_link_relationship_widgets)

    list_connectors = subparsers.add_parser("list-connectors", help="列出外部数据连接器配置")
    list_connectors.add_argument("--type", choices=sorted(VALID_CONNECTOR_TYPES), default="", help="按连接器类型过滤")
    list_connectors.add_argument("--status", choices=sorted(VALID_CONNECTOR_STATUSES), default="", help="按状态过滤")
    list_connectors.set_defaults(func=command_list_connectors)

    save_connector = subparsers.add_parser("save-connector", help="新增或更新外部数据连接器配置")
    save_connector.add_argument("--id", default="", help="连接器 ID；不传则根据名称生成")
    save_connector.add_argument("--name", required=True, help="连接器名称")
    save_connector.add_argument("--type", default=FILE_CONNECTOR_TYPE, metavar="file", help="连接器类型；当前仅 file 可保存")
    save_connector.add_argument("--provider", default="", help="提供方，例如 jushuitan")
    save_connector.add_argument("--status", default="draft", choices=sorted(VALID_CONNECTOR_STATUSES), help="状态")
    save_connector.add_argument("--config", default="{}", help="连接配置 JSON 对象，不建议写入明文密钥")
    save_connector.add_argument("--schedule", default="{}", help="同步方式 JSON；当前仅支持 {\"mode\":\"manual\"}")
    save_connector.add_argument("--endpoint", default="", help="CSV / XLSX / XLSM 文件路径，会写入 config.endpoint")
    save_connector.add_argument("--import-mode", default="", choices=["", *sorted(VALID_CONNECTOR_IMPORT_MODES)], help="文件同步导入方式")
    save_connector.add_argument("--table", default="", help="文件同步目标数据表，用于 merge/append/replace")
    save_connector.add_argument("--unique-field", action="append", default=[], help="文件同步唯一键字段，可重复")
    save_connector.add_argument(
        "--conflict-rule",
        default="",
        choices=["", "overwrite", "keepExisting", "fillEmpty", "abort"],
        help="文件同步重复处理策略",
    )
    save_connector.add_argument("--sort", type=int, default=None, help="排序")
    add_cli_audit_request_argument(save_connector)
    save_connector.set_defaults(func=command_save_connector)

    remove_connector = subparsers.add_parser("remove-connector", help="删除外部数据连接器配置")
    remove_connector.add_argument("connector", help="连接器 ID 或名称")
    remove_connector.add_argument("--yes", action="store_true", help="确认删除")
    add_cli_audit_request_argument(remove_connector)
    remove_connector.set_defaults(func=command_remove_connector)

    sync_connector = subparsers.add_parser("sync-connector", help="执行连接器同步；当前支持 file 文件连接器")
    sync_connector.add_argument("connector", help="连接器 ID 或名称")
    sync_connector.add_argument("--yes", action="store_true", help="确认同步会写入或更新数据表")
    add_cli_audit_request_argument(sync_connector)
    sync_connector.set_defaults(func=command_sync_connector)

    add_relation = subparsers.add_parser("add-relationship", help="新增数据源关系配置")
    add_relation.add_argument("--id", default="", help="自定义关系 ID")
    add_relation.add_argument("--name", default="", help="关系名称")
    add_relation.add_argument("--left-table", required=True, help="左侧数据表、模块键或前端名称")
    add_relation.add_argument("--right-table", required=True, help="右侧数据表、模块键或前端名称")
    add_relation.add_argument("--map", action="append", default=[], help="字段映射，格式 左字段:右字段；同名字段可只写字段名")
    add_relation.add_argument("--relation-filter", action="append", default=[], help="关系级右表限定，格式 right:字段:操作符:值；在预聚合前执行")
    add_relation.add_argument("--pre-aggregate", action="append", default=[], help="右表按复合键处理字段，格式 字段:聚合方式；非数值字段仅支持 none（不计算、唯一匹配），默认 sum，可重复")
    add_relation.add_argument("--join-type", default="left", choices=sorted(VALID_RELATION_JOIN_TYPES), help="关系类型")
    add_relation.add_argument("--disabled", action="store_true", help="新增后先禁用")
    add_cli_audit_request_argument(add_relation)
    add_relation.set_defaults(func=command_add_relationship)

    remove_relation = subparsers.add_parser("remove-relationship", help="删除数据源关系配置")
    remove_relation.add_argument("relation_id", help="关系 ID")
    remove_relation.add_argument("--yes", action="store_true", help="确认删除")
    remove_relation.add_argument("--force", action="store_true", help="关系被看板组件使用时仍删除关系元数据，组件会保留独立跨表配置")
    add_cli_audit_request_argument(remove_relation)
    remove_relation.set_defaults(func=command_remove_relationship)

    preview_relation = subparsers.add_parser("preview-relationship", help="预览跨表关系匹配效果，不修改数据")
    preview_relation.add_argument("--relationship", default="", help="已保存的关系 ID")
    preview_relation.add_argument("--left-table", default="", help="左侧数据表、模块键或前端名称")
    preview_relation.add_argument("--right-table", default="", help="右侧数据表、模块键或前端名称")
    preview_relation.add_argument("--map", action="append", default=[], help="字段映射，格式 左字段:右字段；同名字段可只写字段名")
    preview_relation.add_argument("--relation-filter", action="append", default=[], help="关系级右表限定，格式 right:字段:操作符:值")
    preview_relation.add_argument("--pre-aggregate", action="append", default=[], help="右表按复合键处理字段，格式 字段:聚合方式；非数值字段仅支持 none 且要求唯一匹配")
    preview_relation.add_argument("--join-type", default="left", choices=sorted(VALID_RELATION_JOIN_TYPES), help="关系类型")
    preview_relation.add_argument("--limit", type=int, default=20, help="样例行数，最大 200")
    preview_relation.set_defaults(func=command_preview_relationship)

    query_relation = subparsers.add_parser("query-relationship", help="基于数据源关系执行安全跨表聚合查询")
    query_relation.add_argument("--relationship", default="", help="已保存的关系 ID")
    query_relation.add_argument("--left-table", default="", help="左侧数据表、模块键或前端名称")
    query_relation.add_argument("--right-table", default="", help="右侧数据表、模块键或前端名称")
    query_relation.add_argument("--map", action="append", default=[], help="字段映射，格式 左字段:右字段；同名字段可只写字段名")
    query_relation.add_argument("--relation-filter", action="append", default=[], help="关系级右表限定，格式 right:字段:操作符:值")
    query_relation.add_argument("--pre-aggregate", action="append", default=[], help="右表按复合键处理字段，格式 字段:聚合方式；非数值字段仅支持 none 且要求唯一匹配")
    query_relation.add_argument("--join-type", default="left", choices=sorted(VALID_RELATION_JOIN_TYPES), help="关系类型")
    query_relation.add_argument("--group", action="append", default=[], help="分组字段，格式 left:字段 或 right:字段，可重复")
    query_relation.add_argument("--measure", default="", help="指标字段，格式 left:字段 或 right:字段；count 聚合可不填")
    query_relation.add_argument("--agg", default="count", choices=sorted(VALID_RELATION_AGGREGATIONS), help="聚合方式")
    query_relation.add_argument("--minimum-group-count", type=int, default=0, help="分组后最少样本数，0 表示不限制")
    query_relation.add_argument("--filter", action="append", default=[], help="筛选，格式 left:字段:操作符:值 或 字段:操作符:值，可重复")
    query_relation.add_argument("--sort-by", default="metric", choices=sorted(VALID_SORT_BY), help="排序依据：metric 按指标值，dimension 按维度名")
    query_relation.add_argument("--sort-direction", default="desc", choices=["asc", "desc"], help="排序方向")
    query_relation.add_argument("--limit", type=int, default=50, help="最多返回行数，最大 10000")
    query_relation.set_defaults(func=command_query_relationship)

    validate = subparsers.add_parser("validate-config", help="校验导航、字段、视图、仪表盘配置引用")
    validate.set_defaults(func=command_validate_config)

    export = subparsers.add_parser("export-config", help="导出元数据配置，不导出业务明细数据")
    export.add_argument("output", type=Path, help="输出 JSON 文件")
    export.set_defaults(func=command_export_config)

    apply_config = subparsers.add_parser("apply-config", help="导入元数据配置，会覆盖配置表")
    apply_config.add_argument("input", type=Path, help="配置 JSON 文件")
    apply_config.add_argument("--yes", action="store_true", help="确认覆盖现有配置表")
    add_cli_audit_request_argument(apply_config)
    apply_config.set_defaults(func=command_apply_config)

    preferences = subparsers.add_parser("preferences", help="查看或保存本机用户偏好；写入前默认只预览")
    preferences.add_argument("--require-delete-name", dest="require_delete_name", action=argparse.BooleanOptionalAction, default=None, help="删除资产时是否要求输入完整名称")
    preferences.add_argument("--auto-save-on-switch", dest="auto_save_on_switch", action=argparse.BooleanOptionalAction, default=None, help="切换模块/仪表盘前是否自动保存仪表盘草稿")
    preferences.add_argument("--agent-manage-ai-assets", dest="agent_manage_ai_assets", action=argparse.BooleanOptionalAction, default=None, help="是否允许受控 AI 动作管理 AI 创建资产")
    preferences.add_argument("--agent-manage-manual-assets", dest="agent_manage_manual_assets", action=argparse.BooleanOptionalAction, default=None, help="是否允许受控 AI 动作管理人工创建资产")
    preferences.add_argument("--theme", default="", help="选择主题配色键，例如 L1、L2、L3、L4、D1、D2")
    preferences.add_argument("--yes", action="store_true", help="确认保存偏好")
    preferences.add_argument("--request-key", "--request-id", dest="request_key", default="", help="审计幂等键；重试时复用")
    preferences.set_defaults(func=command_preferences)

    query = subparsers.add_parser("query", help="执行安全的分组聚合查询")
    query.add_argument("--table", required=True, help="表名、模块键或 table_xx")
    query.add_argument("--group", action="append", default=[], help="分组字段，可重复")
    query.add_argument("--measure", default="", help="指标字段，count 聚合可不填")
    query.add_argument("--agg", default="count", choices=sorted(VALID_AGGREGATIONS), help="聚合方式")
    query.add_argument("--filter", action="append", default=[], help="筛选，格式 字段:操作符:值，可重复")
    query.add_argument("--sort", default="", help="排序，格式 字段:asc 或 字段:desc")
    query.add_argument("--limit", type=int, default=50, help="最多返回行数，最大 10000")
    query.set_defaults(func=command_query)

    query_table = subparsers.add_parser("query-table", help="通用表查询，支持明细分页和聚合，使用后端同一套查询逻辑")
    query_table.add_argument("--table", default="", help="表名、模块键或 table_xx；不传时必须指定 --view")
    query_table.add_argument("--view", default="", help="保存视图键或视图名称；会自动应用视图字段、筛选、排序和搜索")
    query_table.add_argument("--mode", default="detail", choices=["detail", "aggregate"], help="查询模式")
    query_table.add_argument("--column", action="append", default=[], help="明细字段，可重复；不传则返回前 50 个字段")
    query_table.add_argument("--group", action="append", default=[], help="聚合分组字段，可重复。支持 字段 或 字段:month:别名")
    query_table.add_argument("--measure", default="", help="汇总字段")
    query_table.add_argument("--agg", default="count", choices=sorted(VALID_AGGREGATIONS), help="聚合方式")
    query_table.add_argument("--metric-formula", default="", help="一次性公式计算，例如 SUM(IF([字段]>0,[金额],0))")
    query_table.add_argument("--metric-name", default="", help="一次性公式计算显示名")
    query_table.add_argument("--filter", action="append", default=[], help="筛选，格式 字段:操作符:值，可重复")
    query_table.add_argument("--sort", action="append", default=[], help="排序，格式 字段:asc 或 字段:desc，可重复")
    query_table.add_argument("--search", default=None, help="搜索词；不传时使用视图保存的搜索词")
    query_table.add_argument("--limit", type=int, default=100, help="最多返回行数，最大 10000")
    query_table.add_argument("--offset", type=int, default=0, help="明细分页起始行")
    query_table.set_defaults(func=command_query_table)

    recommend_widgets = subparsers.add_parser("recommend-widgets", help="根据字段结构推荐可创建的仪表盘组件")
    recommend_widgets.add_argument("--table", default="", help="明确指定数据源表；与 --all 二选一")
    recommend_widgets.add_argument("--all", action="store_true", help="为全部数据源分别生成推荐")
    recommend_widgets.add_argument("--limit", type=int, default=10, help="最多返回多少条推荐")
    recommend_widgets.set_defaults(func=command_recommend_widgets)

    add_recommended_widgets = subparsers.add_parser("add-recommended-widgets", help="按推荐结果批量新增仪表盘组件")
    add_recommended_widgets.add_argument("--dashboard", default="default", help="目标仪表盘 ID 或名称")
    add_recommended_widgets.add_argument("--table", required=True, help="推荐组件使用的数据源")
    add_recommended_widgets.add_argument("--limit", type=int, default=4, help="最多新增多少个推荐组件")
    add_recommended_widgets.add_argument("--id-prefix", default="rec", help="批量生成组件 ID 前缀")
    add_recommended_widgets.add_argument("--allow-duplicates", action="store_true", help="允许新增同类型、同标题、同数据源的重复组件")
    add_recommended_widgets.add_argument("--yes", action="store_true", help="确认写入 SQL；不传时只预览计划")
    add_cli_audit_request_argument(add_recommended_widgets)
    add_recommended_widgets.set_defaults(func=command_add_recommended_widgets)

    refresh = subparsers.add_parser("refresh-data", help="检查 DuckDB 当前数据和配置可通过 /api/dashboard-data 读取")
    refresh.set_defaults(func=command_refresh_data)

    add_widget = subparsers.add_parser("add-widget", help="新增一个仪表盘组件")
    add_widget.add_argument("--dashboard", default="default", help="目标仪表盘 ID")
    add_widget.add_argument("--type", required=True, choices=sorted(VALID_WIDGET_TYPES), help="组件类型")
    add_widget.add_argument("--table", default="", help="数据源表；除文本组件外必须明确指定")
    add_widget.add_argument("--view", default="", help="保存视图键或视图名称；传入后组件会复用该视图的字段、筛选、排序和搜索")
    add_widget.add_argument("--id", default="", help="自定义组件 ID")
    add_widget.add_argument("--title", default="", help="组件标题")
    add_widget.add_argument("--subtitle", default=None, help="组件副标题")
    add_widget.add_argument("--text-content", default="", help="文本组件正文")
    add_widget.add_argument("--dimension", default="", help="维度字段")
    add_widget.add_argument("--secondary-dimension", default="", help="堆叠、热力或矩形树图的系列/层级维度字段")
    add_widget.add_argument("--measure", default="", help="指标字段")
    add_widget.add_argument("--secondary-measure", default="", help="散点图第二指标字段")
    add_widget.add_argument("--agg", default="", help="聚合方式：count/sum/avg/max/min")
    add_widget.add_argument("--secondary-agg", default="sum", choices=sorted(VALID_WIDGET_AGGREGATIONS), help="散点图第二指标聚合方式")
    add_widget.add_argument("--histogram-bins", type=int, default=12, help="直方图分箱数量，2 至 50")
    add_widget.add_argument("--metric-formula", default="", help="组件内一次性公式计算，不写入全局口径定义")
    add_widget.add_argument("--metric-name", default="", help="组件内一次性公式计算显示名")
    add_widget.add_argument("--metric-formula-prompt", default="", help="生成该公式的自然语言来源，便于审计")
    add_widget.add_argument("--filter", action="append", default=[], help="组件内部筛选，格式 字段:操作符:值，可重复；只影响当前组件")
    add_widget.add_argument("--sort-by", default="metric", choices=sorted(VALID_SORT_BY), help="排序依据：metric 按指标值，dimension 按维度名")
    add_widget.add_argument("--sort-direction", default="desc", choices=["asc", "desc"], help="排序方向")
    add_widget.add_argument("--time-grain", default=None, choices=["", "day", "month", "quarter", "year"], help="折线时间粒度；不传时日期折线默认按月")
    add_widget.add_argument("--top-n", type=int, default=12, help="图表最多展示多少组")
    add_widget.add_argument("--value-format", default="auto", choices=["auto", "plain", "compact", "currency", "percent"], help="数值格式")
    add_widget.add_argument("--decimal-places", type=int, default=2, help="小数位")
    add_widget.add_argument("--table-column-limit", type=int, default=6, help="明细表默认列数")
    add_widget.add_argument("--slicer-display", default="list", choices=["list", "dropdown", "range"], help="切片器展示方式")
    add_widget.add_argument("--slicer-multi-select", action="store_true", help="切片器允许多选")
    add_widget.add_argument("--no-slicer-search", action="store_true", help="关闭切片器搜索")
    add_widget.add_argument("--hide-legend", action="store_true", help="隐藏图例")
    add_widget.add_argument("--hide-axis", action="store_true", help="隐藏坐标轴")
    add_widget.add_argument("--show-data-label", action="store_true", help="显示数据标签")
    add_widget.add_argument("--ranking-mode", default="standard", choices=sorted(VALID_RANKING_MODES), help="柱状图展示模式")
    add_widget.add_argument("--x-axis-title", default="", help="X 轴标题")
    add_widget.add_argument("--y-axis-title", default="", help="Y 轴标题")
    add_widget.add_argument("--legend-title", default="", help="图例名称")
    add_widget.add_argument("--color-palette", default="default", choices=sorted(VALID_COLOR_PALETTES), help="图表配色")
    add_widget.add_argument("--bar-orientation", default="vertical", choices=sorted(VALID_BAR_ORIENTATIONS), help="柱状图方向")
    add_widget.add_argument("--no-line-smooth", action="store_true", help="关闭折线平滑")
    add_widget.add_argument("--area-fill", action="store_true", help="折线图显示面积填充")
    add_widget.add_argument("--pie-shape", default="donut", choices=sorted(VALID_PIE_SHAPES), help="饼图形态")
    add_widget.add_argument("--no-cross-filter", action="store_true", help="关闭图表联动筛选")
    add_widget.add_argument("--no-drill-down", action="store_true", help="关闭明细下钻")
    add_widget.add_argument("--global-filter-target", action="store_true", help="允许全局筛选器影响该组件")
    add_widget.add_argument("--allow-duplicates", action="store_true", help="显式允许新增语义口径相同的重复组件")
    add_cli_audit_request_argument(add_widget)
    add_widget.set_defaults(func=command_add_widget)

    add_relation_widget = subparsers.add_parser("add-relationship-widget", help="新增一个跨表关系仪表盘组件")
    add_relation_widget.add_argument("--dashboard", default="default", help="目标仪表盘 ID")
    add_relation_widget.add_argument("--type", default="bar", choices=sorted(VALID_RELATIONSHIP_WIDGET_TYPES), help="组件类型")
    add_relation_widget.add_argument("--relationship", default="", help="使用已保存的数据源关系 ID")
    add_relation_widget.add_argument("--left-table", default="", help="左侧数据源表")
    add_relation_widget.add_argument("--right-table", default="", help="右侧数据源表")
    add_relation_widget.add_argument("--map", action="append", default=[], help="关联字段映射，格式 左字段:右字段；同名字段可写 字段名")
    add_relation_widget.add_argument("--relation-filter", action="append", default=[], help="关系级右表限定，格式 right:字段:操作符:值")
    add_relation_widget.add_argument("--pre-aggregate", action="append", default=[], help="右表按复合键处理字段，格式 字段:聚合方式；非数值字段仅支持 none 且要求唯一匹配")
    add_relation_widget.add_argument("--join-type", default="left", choices=sorted(VALID_RELATION_JOIN_TYPES), help="关系类型")
    add_relation_widget.add_argument("--group", action="append", default=[], help="分组字段，格式 left:字段 或 right:字段，可重复")
    add_relation_widget.add_argument("--measure", default="", help="指标字段，格式 left:字段 或 right:字段；count 可不填")
    add_relation_widget.add_argument("--agg", default="sum", choices=sorted(VALID_RELATION_AGGREGATIONS), help="聚合方式")
    add_relation_widget.add_argument("--minimum-group-count", type=int, default=0, help="分组后最少样本数，0 表示不限制")
    add_relation_widget.add_argument("--id", default="", help="自定义组件 ID")
    add_relation_widget.add_argument("--title", default="", help="组件标题")
    add_relation_widget.add_argument("--subtitle", default=None, help="组件副标题")
    add_relation_widget.add_argument("--sort-by", default="metric", choices=sorted(VALID_SORT_BY), help="排序依据：metric 按指标值，dimension 按维度名")
    add_relation_widget.add_argument("--sort-direction", default="desc", choices=["asc", "desc"], help="排序方向")
    add_relation_widget.add_argument("--top-n", type=int, default=12, help="图表最多展示多少组")
    add_relation_widget.add_argument("--value-format", default="auto", choices=["auto", "plain", "compact", "currency", "percent"], help="数值格式")
    add_relation_widget.add_argument("--decimal-places", type=int, default=2, help="小数位")
    add_relation_widget.add_argument("--table-column-limit", type=int, default=6, help="明细表默认列数")
    add_relation_widget.add_argument("--hide-legend", action="store_true", help="隐藏图例")
    add_relation_widget.add_argument("--hide-axis", action="store_true", help="隐藏坐标轴")
    add_relation_widget.add_argument("--show-data-label", action="store_true", help="显示数据标签")
    add_relation_widget.add_argument("--ranking-mode", default="standard", choices=sorted(VALID_RANKING_MODES), help="柱状图展示模式")
    add_relation_widget.add_argument("--x-axis-title", default="", help="X 轴标题")
    add_relation_widget.add_argument("--y-axis-title", default="", help="Y 轴标题")
    add_relation_widget.add_argument("--legend-title", default="", help="图例名称")
    add_relation_widget.add_argument("--color-palette", default="default", choices=sorted(VALID_COLOR_PALETTES), help="图表配色")
    add_relation_widget.add_argument("--bar-orientation", default="vertical", choices=sorted(VALID_BAR_ORIENTATIONS), help="柱状图方向")
    add_relation_widget.add_argument("--no-line-smooth", action="store_true", help="关闭折线平滑")
    add_relation_widget.add_argument("--area-fill", action="store_true", help="折线图显示面积填充")
    add_relation_widget.add_argument("--pie-shape", default="donut", choices=sorted(VALID_PIE_SHAPES), help="饼图形态")
    add_cli_audit_request_argument(add_relation_widget)
    add_relation_widget.set_defaults(func=command_add_relationship_widget)

    set_widget = subparsers.add_parser("set-widget", help="修改一个默认仪表盘组件")
    set_widget.add_argument("widget_id", help="组件 ID")
    set_widget.add_argument("--table", default="", help="数据源表")
    set_widget.add_argument("--view", default="", help="保存视图键或视图名称；传入后组件会复用该视图的字段、筛选、排序和搜索")
    set_widget.add_argument("--title", default=None, help="组件标题")
    set_widget.add_argument("--subtitle", default=None, help="组件副标题")
    set_widget.add_argument("--text-content", default=None, help="文本组件正文")
    set_widget.add_argument("--dimension", default=None, help="维度字段，传空字符串可清空")
    set_widget.add_argument("--secondary-dimension", default=None, help="系列/层级维度字段，传空字符串可清空")
    set_widget.add_argument("--measure", default=None, help="指标字段，传空字符串可清空")
    set_widget.add_argument("--secondary-measure", default=None, help="散点图第二指标字段，传空字符串可清空")
    set_widget.add_argument("--agg", default=None, help="聚合方式；关系组件额外支持 match-rate")
    set_widget.add_argument("--secondary-agg", default=None, choices=sorted(VALID_WIDGET_AGGREGATIONS), help="散点图第二指标聚合方式")
    set_widget.add_argument("--histogram-bins", type=int, default=None, help="直方图分箱数量，2 至 50")
    set_widget.add_argument("--filter", action="append", default=None, help="替换组件内部筛选，格式 字段:操作符:值，可重复；只影响当前组件")
    set_widget.add_argument("--clear-filters", action="store_true", help="清空组件内部筛选")
    set_widget.add_argument("--sort-by", default=None, choices=sorted(VALID_SORT_BY), help="排序依据：metric 按指标值，dimension 按维度名")
    set_widget.add_argument("--sort-direction", default=None, help="排序方向：asc/desc")
    set_widget.add_argument("--time-grain", default=None, choices=["", "day", "month", "quarter", "year"], help="折线时间粒度：day/month/quarter/year，空字符串表示原始值")
    set_widget.add_argument("--top-n", type=int, default=None, help="图表最多展示多少组")
    set_widget.add_argument("--value-format", default=None, help="数值格式：auto/plain/compact/currency/percent")
    set_widget.add_argument("--decimal-places", type=int, default=None, help="小数位")
    set_widget.add_argument("--color-palette", default=None, choices=sorted(VALID_COLOR_PALETTES), help="图表配色")
    set_widget.add_argument("--bar-orientation", default=None, choices=sorted(VALID_BAR_ORIENTATIONS), help="柱状图方向")
    set_widget.add_argument("--line-smooth", action="store_true", help="开启折线平滑")
    set_widget.add_argument("--no-line-smooth", action="store_true", help="关闭折线平滑")
    set_widget.add_argument("--area-fill", action="store_true", help="开启折线面积填充")
    set_widget.add_argument("--no-area-fill", action="store_true", help="关闭折线面积填充")
    set_widget.add_argument("--pie-shape", default=None, choices=sorted(VALID_PIE_SHAPES), help="饼图形态")
    set_widget.add_argument("--ranking-mode", default=None, choices=sorted(VALID_RANKING_MODES), help="柱状图展示模式")
    set_widget.add_argument("--x-axis-title", default=None, help="X 轴标题，传空字符串可清空")
    set_widget.add_argument("--y-axis-title", default=None, help="Y 轴标题，传空字符串可清空")
    set_widget.add_argument("--legend-title", default=None, help="图例名称，传空字符串可清空")
    set_widget.add_argument("--cross-filter", action="store_true", help="开启图表双击联动筛选")
    set_widget.add_argument("--no-cross-filter", action="store_true", help="关闭图表双击联动筛选")
    add_cli_audit_request_argument(set_widget)
    set_widget.set_defaults(func=command_set_widget)

    copy_widget = subparsers.add_parser("copy-widget", help="复制一个仪表盘组件，可选择是否保留局部筛选")
    copy_widget.add_argument("widget_id", help="源组件 ID")
    copy_widget.add_argument("--dashboard", default="", help="目标仪表盘 ID；不传则复制到源组件所在仪表盘")
    copy_widget.add_argument("--id", default="", help="自定义新组件 ID")
    copy_widget.add_argument("--title", default=None, help="新组件标题；不传则使用 源标题 - 副本")
    copy_widget.add_argument("--keep-filters", action="store_true", help="保留源组件局部筛选；默认就是保留")
    copy_widget.add_argument("--clear-filters", action="store_true", help="清空源组件局部筛选后复制")
    add_cli_audit_request_argument(copy_widget)
    copy_widget.set_defaults(func=command_copy_widget)

    remove_widget = subparsers.add_parser("remove-widget", help="删除一个默认仪表盘组件")
    remove_widget.add_argument("widget_id", help="组件 ID")
    remove_widget.add_argument("--yes", action="store_true", help="确认删除")
    add_cli_audit_request_argument(remove_widget)
    remove_widget.set_defaults(func=command_remove_widget)

    set_policy = subparsers.add_parser("set-import-policy", help="设置某张表的唯一键和重复处理策略")
    set_policy.add_argument("table", help="表名、模块键或 table_xx")
    set_policy.add_argument("--unique-field", action="append", default=[], help="唯一键字段，可重复")
    set_policy.add_argument(
        "--conflict-rule",
        default="overwrite",
        choices=["overwrite", "keepExisting", "fillEmpty", "abort"],
        help="重复数据处理策略",
    )
    add_cli_audit_request_argument(set_policy)
    set_policy.set_defaults(func=command_set_import_policy)

    preview_import = subparsers.add_parser("preview-import", help="预检导入文件，检查字段和已有表匹配情况")
    preview_import.add_argument("file", type=Path, help="CSV 或 Excel 工作簿（XLS/XLSX/XLSM/XLSB）")
    preview_import.add_argument(
        "--mode",
        default="",
        choices=["", "create", "merge", "append", "replace"],
        help="预演模式；未指定时，无 --table 为 create，有 --table 为 merge",
    )
    preview_import.add_argument("--table", default="", help="按指定目标表和当前规则重新预估合并结果")
    preview_import.add_argument("--unique-field", action="append", default=[], help="当前规则的唯一键字段，可重复")
    preview_import.add_argument(
        "--conflict-rule",
        default=None,
        choices=["overwrite", "keepExisting", "fillEmpty", "abort"],
        help="当前规则的重复数据处理策略",
    )
    add_cli_audit_request_argument(preview_import)
    preview_import.set_defaults(func=command_preview_import)

    list_import_jobs_cmd = subparsers.add_parser("list-import-jobs", help="查看最近导入任务和失败日志")
    list_import_jobs_cmd.add_argument("--limit", type=int, default=50, help="最多返回多少条任务")
    list_import_jobs_cmd.add_argument("--status", choices=["success", "failed"], default="", help="按任务状态过滤")
    list_import_jobs_cmd.add_argument("--table", default="", help="按数据表过滤")
    list_import_jobs_cmd.add_argument("--search", default="", help="按文件名、表名、来源、错误原因、唯一键等关键词过滤")
    list_import_jobs_cmd.set_defaults(func=command_list_import_jobs)

    remove_import_job_cmd = subparsers.add_parser("remove-import-job", help="删除一条导入任务日志，不删除业务数据")
    remove_import_job_cmd.add_argument("job_key", help="导入任务键，例如 import_xxxxx")
    remove_import_job_cmd.add_argument("--yes", action="store_true", help="确认删除这条日志")
    add_cli_audit_request_argument(remove_import_job_cmd)
    remove_import_job_cmd.set_defaults(func=command_remove_import_job)

    import_file = subparsers.add_parser("import-file", help="通过 CLI 导入 CSV 或 Excel 工作簿")
    import_file.add_argument("file", nargs="?", type=Path, help="CSV 或 Excel 工作簿（XLS/XLSX/XLSM/XLSB）；提交预演任务时省略")
    import_file.add_argument(
        "--mode",
        default="create",
        choices=["create", "merge", "append", "replace"],
        help="导入模式，默认新建表",
    )
    import_file.add_argument("--table", default="", help="merge/append/replace 的目标表")
    import_file.add_argument("--preview-job", default="", help="提交 preview-import 返回的持久任务键，不再读取源文件")
    import_file.add_argument("--plan-digest", default="", help="提交预演任务时必须逐字匹配的计划摘要")
    import_file.add_argument(
        "--confirm-replace-schema",
        action="store_true",
        help="显式确认 replace 将采用预演报告中的新字段结构；仅与 --preview-job 一起使用",
    )
    import_file.add_argument("--unique-field", action="append", default=[], help="唯一键字段，可重复")
    import_file.add_argument(
        "--conflict-rule",
        default=None,
        choices=["overwrite", "keepExisting", "fillEmpty", "abort"],
        help="重复数据处理策略",
    )
    add_cli_audit_request_argument(import_file)
    import_file.set_defaults(func=command_import_file)

    return parser


CLI_WORKSPACE_REGISTRY_COMMANDS = frozenset({
    "list-user-workspaces",
    "rename-user-workspace",
    "archive-user-workspace",
    "restore-user-workspace",
    "list-workspace-members",
    "set-workspace-member",
    "create-user-workspace",
    "list-workspaces",
    "rename-workspace",
    "create-workspace",
    "archive-workspace",
    "restore-workspace",
    "delete-workspace",
    "list-workspace-snapshots",
    "verify-workspace-snapshot",
    "create-workspace-snapshot",
})
CLI_READ_COMMANDS = frozenset({
    "list-user-workspaces", "list-workspaces", "list-workspace-snapshots",
    "verify-workspace-snapshot", "list-tables", "inspect-table",
    "list-semantics", "list-metrics", "list-calculated-fields", "query-metric",
    "recommend-relationships",
    "query-relationship", "export-config", "query", "query-table",
    "recommend-widgets",
})
CLI_WRITE_COMMANDS = frozenset({
    "ask", "status", "system-events", "audit-events", "list-workspace-members",
    "set-workspace-member", "create-user-workspace", "rename-user-workspace",
    "archive-user-workspace", "restore-user-workspace", "create-workspace",
    "rename-workspace", "archive-workspace", "restore-workspace", "delete-workspace",
    "create-workspace-snapshot", "douyin-auth",
    "rename-source", "delete-source", "set-field-config", "infer-semantics",
    "set-semantic", "infer-metrics", "add-calculated-field", "prune-ai-metadata",
    "add-metric", "llm-config", "recommend-indexes", "create-index", "list-views",
    "copy-view", "list-dashboards", "dashboard-versions", "list-filters",
    "list-relationships", "list-connectors",
    "restore-dashboard-version", "add-dashboard", "copy-dashboard", "rename-dashboard",
    "retarget-dashboard-widgets", "remove-dashboard", "add-filter", "set-filter",
    "remove-filter", "remove-stale-filters", "clear-filters",
    "relationship-validation-history", "preview-relationship", "link-relationship-widgets",
    "save-connector", "remove-connector", "sync-connector",
    "add-relationship", "remove-relationship", "validate-config", "apply-config", "preferences",
    "add-recommended-widgets", "add-widget", "add-relationship-widget", "set-widget",
    "copy-widget", "remove-widget", "set-import-policy", "preview-import",
    "list-import-jobs", "remove-import-job", "import-file", "refresh-data",
})
CLI_DANGEROUS_WRITE_COMMANDS = frozenset({
    "apply-config",
    "delete-source",
    "import-file",
    "sync-connector",
})


def validate_cli_command_lock_classification(parser: argparse.ArgumentParser) -> set[str]:
    subparsers = next(action for action in parser._actions if action.dest == "command")
    commands = set(subparsers.choices)
    overlap = CLI_READ_COMMANDS & CLI_WRITE_COMMANDS
    unclassified = commands - CLI_READ_COMMANDS - CLI_WRITE_COMMANDS
    stale = (CLI_READ_COMMANDS | CLI_WRITE_COMMANDS) - commands
    if overlap or unclassified or stale:
        raise RuntimeError(
            "CLI 命令读写分类不完整："
            f"overlap={sorted(overlap)}, unclassified={sorted(unclassified)}, stale={sorted(stale)}"
        )
    if not CLI_DANGEROUS_WRITE_COMMANDS <= CLI_WRITE_COMMANDS:
        raise RuntimeError("CLI 危险命令必须同时属于写命令")
    return commands


def _cli_require_existing_database_file(path: Path, *, label: str) -> Path:
    candidate = path.expanduser()
    if path_is_symlink_or_junction(candidate) or not candidate.is_file():
        raise CliError(f"{label}必须是仍然存在的普通数据库文件：{candidate}")
    return candidate.resolve()


def _cli_revalidate_registered_workspace_scope(
    user_workspace_key: str,
    workspace_key: str,
) -> tuple[dict[str, Any], Path]:
    try:
        user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
        if user_workspace.get("status") != "active":
            raise ValueError(f"用户工作区已归档：{user_workspace.get('name') or user_workspace_key}")
        return resolve_workspace_storage_path(
            ROOT,
            DB_PATH,
            workspace_key,
            expected_user_workspace_key=user_workspace_key,
        )
    except ValueError as error:
        raise CliError(str(error)) from error


@contextmanager
def cli_command_database_lifecycle(args: argparse.Namespace):
    if args.command in CLI_WORKSPACE_LIFECYCLE_ACTIONS:
        state, detail = probe_abcd_web_service()
        if state == ABCD_WEB_SERVICE_CURRENT_REPOSITORY:
            args.service_owned_lifecycle = True
            yield
            return
        if state not in {ABCD_WEB_SERVICE_CONNECTION_REFUSED, ABCD_WEB_SERVICE_FOREIGN_REPOSITORY}:
            raise CliError(
                f"无法可靠确认 8765 Web 服务状态（{detail}）；已拒绝工作区生命周期写入。"
            )
        args.service_owned_lifecycle = False
    if args.command in {"archive-user-workspace", "restore-user-workspace"}:
        user_workspace_key = str(args.user_workspace or "").strip().lower()
        with user_workspace_operation_lifecycle(ROOT, DB_PATH, user_workspace_key):
            yield
        return
    if args.command in {"archive-workspace", "restore-workspace", "delete-workspace"}:
        try:
            workspace = find_workspace(ROOT, DB_PATH, args.workspace)
        except ValueError:
            supplied_request_key = str(getattr(args, "request_key", "") or "").strip()
            intent = (
                _cli_workspace_purge_intent(args, supplied_request_key)
                if args.command == "delete-workspace" and supplied_request_key
                else None
            )
            payload = intent.get("payload") if isinstance(intent, dict) else None
            workspace = dict(payload.get("workspaceSnapshot") or {}) if isinstance(payload, dict) else {}
        user_workspace_key = str(workspace.get("userWorkspaceKey") or "").strip()
        workspace_key = str(workspace.get("key") or args.workspace).strip()
        if not user_workspace_key:
            raise CliError("工作区生命周期操作缺少所属用户工作区作用域")
        with workspace_dangerous_operation_lifecycle(
            ROOT,
            user_workspace_key,
            workspace_key,
        ):
            yield
        return
    if args.command == "create-workspace":
        source_workspace = find_workspace(ROOT, DB_PATH, args.source_workspace) if args.source_workspace else None
        user_workspace_key = str(
            args.user_workspace
            or (source_workspace or {}).get("userWorkspaceKey")
            or _cli_default_user_workspace_key()
        )
        with user_workspace_operation_lifecycle(ROOT, DB_PATH, user_workspace_key):
            if source_workspace is not None:
                try:
                    resolve_workspace_storage_path(
                        ROOT,
                        DB_PATH,
                        str(source_workspace.get("key") or ""),
                        expected_user_workspace_key=user_workspace_key,
                    )
                except ValueError as error:
                    raise CliError(str(error)) from error
            yield
        return
    if args.command in {"list-workspace-members", "set-workspace-member"}:
        user_workspace_key = str(args.user_workspace or "").strip().lower()
        with user_workspace_operation_lifecycle(ROOT, DB_PATH, user_workspace_key):
            try:
                user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
            except ValueError as error:
                raise CliError(str(error)) from error
            if user_workspace.get("status") != "active":
                raise CliError(f"用户工作区已归档：{user_workspace.get('name') or user_workspace_key}")
            yield
        return
    if args.command in CLI_WORKSPACE_REGISTRY_COMMANDS:
        yield
        return
    user_workspace_key, workspace_key, registered_scope = cli_current_audit_scope(args)
    original_database_path = Path(args.db).expanduser().resolve()
    lifecycle = (
        workspace_dangerous_operation_lifecycle(
            ROOT,
            user_workspace_key,
            workspace_key,
        )
        if args.command in CLI_DANGEROUS_WRITE_COMMANDS
        else workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key)
    )
    with lifecycle:
        if registered_scope:
            workspace, current_database_path = _cli_revalidate_registered_workspace_scope(
                user_workspace_key,
                workspace_key,
            )
            locked_database_path = _cli_require_existing_database_file(
                current_database_path,
                label="注册工作区数据库",
            )
            if locked_database_path != original_database_path:
                raise CliError("等待写锁期间工作区数据库路径已变化；已拒绝继续写入")
            args.db = current_database_path
            args.workspace_info = workspace
        else:
            locked_database_path = _cli_require_existing_database_file(
                Path(args.db),
                label="本地数据库",
            )
            if locked_database_path != original_database_path:
                raise CliError("等待写锁期间本地数据库路径已变化；已拒绝继续写入")
            args.db = locked_database_path
        yield


def main() -> None:
    parser = build_parser()
    validate_cli_command_lock_classification(parser)
    args = parser.parse_args()
    try:
        workspace_commands = CLI_WORKSPACE_REGISTRY_COMMANDS
        if args.workspace and args.command not in workspace_commands:
            if args.db.resolve() != DB_PATH.resolve():
                raise CliError("--workspace 不能与自定义 --db 同时使用")
            workspace, database_path = resolve_workspace_storage_path(ROOT, DB_PATH, args.workspace)
            args.db = database_path
            args.workspace_info = workspace
        elif args.command not in workspace_commands and args.db.resolve() != DB_PATH.resolve():
            registered_workspace = _registered_workspace_for_database_path(args.db)
            if registered_workspace is not None:
                workspace, database_path = resolve_workspace_storage_path(
                    ROOT,
                    DB_PATH,
                    str(registered_workspace.get("key") or ""),
                )
                args.db = database_path
                args.workspace_info = workspace
        elif not args.workspace and args.command not in workspace_commands and args.db.resolve() == DB_PATH.resolve():
            default_user = find_user_workspace(ROOT, DB_PATH, _cli_default_user_workspace_key())
            default_key = str(default_user.get("defaultWorkspaceKey") or DEFAULT_WORKSPACE_KEY)
            if default_key != DEFAULT_WORKSPACE_KEY:
                workspace, database_path = resolve_workspace_storage_path(ROOT, DB_PATH, default_key)
                args.db = database_path
                args.workspace_info = workspace
        workspace_info = getattr(args, "workspace_info", None)
        if (
            args.command not in workspace_commands
            and not isinstance(workspace_info, dict)
            and args.db.resolve() == DB_PATH.resolve()
        ):
            workspace_info, database_path = resolve_workspace_storage_path(ROOT, DB_PATH, DEFAULT_WORKSPACE_KEY)
            args.db = database_path
            args.workspace_info = workspace_info
        authentication_key = _cli_authentication_user_workspace_key(args, workspace_info)
        _authenticate_cli_user_workspace(args, authentication_key)
        enhancement_context = nullcontext()
        if args.command not in workspace_commands:
            enhancement_key = DEFAULT_USER_PREFERENCES["domainEnhancementPackKey"]
            user_workspace_key = DEFAULT_USER_WORKSPACE_KEY
            workspace_key = str(getattr(args, "workspace", "") or DEFAULT_WORKSPACE_KEY)
            if isinstance(workspace_info, dict):
                user_workspace_key = str(workspace_info.get("userWorkspaceKey") or DEFAULT_USER_WORKSPACE_KEY)
                workspace_key = str(workspace_info.get("key") or args.workspace or DEFAULT_WORKSPACE_KEY)
                settings = load_settings_state(ROOT, DB_PATH, user_workspace_key, workspace_key)
                enhancement_key = settings["effective"]["domainEnhancementPackKey"]
            enhancement_context = activate_web_agent_context(
                enhancement_key,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
            )
        with enhancement_context:
            with cli_command_database_lifecycle(args):
                args.func(args)
    except ConnectorCapabilityError as error:
        if getattr(args, "json", False):
            print_payload(error.payload(), True)
        else:
            print(f"错误 [{error.code}]：{error}", file=sys.stderr)
        raise SystemExit(2)
    except CliError as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(2)
    except SourceLifecycleError as error:
        payload = {"error": str(error), "code": error.code, **error.details}
        if getattr(args, "json", False):
            print_payload(payload, True)
        else:
            print(f"错误 [{error.code}]：{error}", file=sys.stderr)
        raise SystemExit(2)
    except sqlite3.Error as error:
        print(f"数据库错误：{error}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()

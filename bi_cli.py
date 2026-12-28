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
from functools import cache, cached_property, partial
from pathlib import Path
from typing import Any, Callable

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from stored_json import decode_json_or_default
from sqlite_helpers import next_sort, quote_identifier, row_to_dict, table_data_columns, table_count, table_exists
from cli_arguments import (
    DASHBOARD_FILTER_OPERATORS,
    VALID_AGGREGATIONS,
    VALID_CONNECTOR_IMPORT_MODES,
    VALID_SORT_BY,
    build_cli_parser,
)
from connector_sync import (
    CONNECTOR_TABLE,
    FILE_CONNECTOR_TYPE,
    VALID_CONNECTOR_STATUSES,
    ConnectorCapabilityError,
    assert_connector_save_allowed,
    delete_connector_settings,
    connector_sync_audit_details,
    connector_sync_result_for_request,
    complete_connector_sync_postprocess,
    ensure_connector_table,
    prepare_connector_sync,
    read_connector_catalog,
    read_connector_delete_key,
    read_connector_edit_metadata,
    sync_connector as run_connector_sync,
    upsert_connector_settings,
)
from bi_metadata import (
    DEFAULT_USER_PREFERENCES,
    add_metric_definition,
    ensure_asset_metadata_columns,
    infer_metric_definitions,
    infer_table_semantics,
    list_metrics,
    read_metric,
    list_semantics,
    load_llm_status,
    load_navigation,
    load_table_views,
    list_theme_palettes,
    insert_table_view,
    next_table_view_sort,
    read_latest_table_field_config_row,
    read_table_field_config_rows,
    read_table_view_module_row,
    asset_creation_metadata,
    plan_recommended_index,
    prune_inferred_metric_definitions,
    prune_stale_ai_metadata,
    recommend_indexes,
    recommend_relationships,
    save_inferred_metric_definitions,
    upsert_table_field_configs,
    upsert_semantics,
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
from import_dashboard_data import ImportValidationError, read_import_policy_row
from import_job_plan import confirm_cli_import_preview, import_plan_audit_details, load_cli_import_preview
from import_job_runtime import (
    ImportRuntimeError,
    commit_synchronous_import_job,
    complete_synchronous_import_postprocess,
    fail_synchronous_import_job,
    get_import_job as get_persistent_import_job,
    import_needs_recovery,
    prepare_synchronous_import_job,
    read_cli_import_progress,
)
from relationship_service import RelationshipConflict, create_relationship, relationship_delete_impact
from relationship_tools import (
    VALID_PRE_AGGREGATIONS,
    VALID_RELATION_AGGREGATIONS,
    VALID_RELATION_JOIN_TYPES,
    build_relationship_preview,
    build_relationship_query,
    delete_relationship,
    ensure_relationship_table,
    load_relationship,
    load_relationships,
    normalize_pre_aggregation,
    normalize_relation_filters,
    parse_relationship_field_ref,
    relationship_contract_error,
    relationship_signature,
)
from table_query_tools import build_table_query as build_generic_table_query
from table_query_tools import normalize_filter_operator as normalize_table_filter_operator
from table_query_tools import (
    view_columns_from_config,
    view_filters_from_config,
    view_search_from_config,
    view_sort_from_config,
)
from config_validation import ensure_config_schema, validate_config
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
from settings_registry import load_settings_state
from settings_service import (
    SettingsAudit,
    commit_preferences,
    save_global_model_settings,
    save_local_model_settings,
    validate_preference_theme,
)
from product_hardening import (
    AUDIT_EVENT_TABLE,
    AuditEventSpec,
    AuditRequestConflict,
    AuditedMutationResult,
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
    GlobalLlmConfigChanged,
    connection_uses_global_llm_config,
    model_id_for_variant,
)
from llm_client import test_connection as test_llm_config_candidate
from operation_handlers import build_operation_handler_registry
from operation_runtime import OperationScheduler, OperationTimedOut, ProcessBackend, TaskSpec
from web_agent.operation_handlers import (
    build_web_agent_operation_context_digest,
    load_web_agent_operation_context,
)
from system_status_service import build_system_status
from dashboard_filters import (
    classify_dashboard_filters,
    dashboard_widget_table_keys,
    filter_columns_by_table,
    filter_field_sources,
    remove_filter_rules,
)
from dashboard_pages import (
    clone_dashboard_widget_config,
    copy_dashboard,
    load_dashboard_state,
    new_dashboard_state,
    read_existing_dashboard_state,
    save_dashboard_state,
)
from dashboard_schema import (
    can_delete_dashboard,
    dashboard_exists,
    delete_dashboard_and_widgets,
    ensure_dashboard_tables,
    rolling_filter_value,
    insert_dashboard_config,
    insert_dashboard_widget,
    read_dashboard_catalog,
    read_dashboard_config_catalog_rows,
    read_dashboard_config_row,
    read_dashboard_widget_catalog_rows,
    read_dashboard_widget_row,
    update_dashboard_config_json,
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
    is_date_like_column,
    is_identifier_column,
)
from dashboard_widget_config import (
    VALID_RELATIONSHIP_WIDGET_TYPES,
    VALID_TIME_GRAINS,
    VALID_WIDGET_AGGREGATIONS,
    VALID_WIDGET_TYPES,
    WidgetConfigError,
    build_widget_title_from_config,
    default_widget_layout,
    recommend_widget_configs,
    resolve_widget_fields,
    retarget_widget_config_to_table,
    retarget_widget_fields,
    validate_widget_fields,
)
from dashboard_widget_catalog import (
    apply_relationship_widget_link_plan,
    build_relationship_widget_link_plan,
    calculated_field_disable_references,
    existing_dashboard_widgets,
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



VALID_FILTER_OPERATORS = {
    "=", "equals", "!=", "notEquals", "not-equals", "contains", "in",
    "gt", "gte", "lt", "lte", "between", "empty", "notEmpty", "not-empty",
}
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
        **({"userWorkspaceKey": str(scope.get("userWorkspaceKey") or "")}
           if snapshot.get("reason") in {"before-import-merge", "before-connector-merge"} else {}),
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


def resolve_dashboard_filter_table_keys(connection: sqlite3.Connection, dashboard_key: str, requested_table: str = "") -> list[str]:
    if requested_table:
        return [resolve_table_key(connection, requested_table)]
    return dashboard_widget_table_keys(connection, dashboard_key)


def resolve_dashboard_filter_source_table_key(
    connection: sqlite3.Connection,
    dashboard_key: str,
    requested_table: str,
    field: str,
) -> str:
    table_keys = resolve_dashboard_filter_table_keys(connection, dashboard_key, requested_table)
    if not table_keys:
        raise CliError("当前看板还没有数据组件；请用 --table 明确筛选字段所属数据源。")
    candidates = filter_field_sources(filter_columns_by_table(connection, table_keys), field)
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise CliError(f"筛选字段不存在：{field}")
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


def cli_settings_audit(args: argparse.Namespace, prefix: str) -> SettingsAudit:
    return SettingsAudit(
        request_key=cli_audit_request_key(args, prefix),
        actor="local-owner",
        role="owner",
        source="cli",
    )


def command_llm_config(args: argparse.Namespace) -> None:
    registered = isinstance(getattr(args, "workspace_info", None), dict)
    with closing(open_connection(args.db)) as scope_connection:
        uses_global_registry = connection_uses_global_llm_config(scope_connection, ROOT, DB_PATH)
    if registered != uses_global_registry:
        if uses_global_registry:
            raise CliError("注册工作区数据库不能作为自定义 --db 修改全局配置，请改用 --workspace")
        raise CliError("当前 --workspace 未解析到注册数据库")

    saved = None
    if not args.set:
        with closing(open_connection(args.db)) as connection:
            status = load_llm_status(connection, project_root=ROOT, default_db_path=DB_PATH)
            test = test_llm_connection(connection) if args.test else None
    else:
        api_key = str(args.api_key or "").strip()
        if not api_key and args.api_key_env:
            import os

            api_key = os.environ.get(args.api_key_env, "").strip()
        model = model_id_for_variant(args.model_variant) if args.model_variant else args.model
        audit = cli_settings_audit(args, "llm-config-save" if registered else "llm-config-local-save")
        test_candidate = test_llm_config_candidate if args.test else None
        try:
            if registered:
                saved = save_global_model_settings(
                    ROOT, audit=audit, api_key=api_key, model_variant=model, test_candidate=test_candidate,
                )
            else:
                with closing(open_connection(args.db)) as connection:
                    saved = save_local_model_settings(
                        connection, ROOT, DB_PATH, audit=audit, local_key=cli_local_database_key(args.db),
                        api_key=api_key, base_url=args.base_url, model=model, reasoning_effort=args.reasoning_effort,
                        thinking=not args.no_thinking, test_candidate=test_candidate,
                    )
        except (AuditRequestConflict, GlobalLlmConfigChanged) as error:
            raise CliError(str(error)) from error
        status, test = saved.status, saved.test

    payload = {"status": status, "test": test} if args.test else dict(status)
    payload["configScope"] = "global-registry" if registered else "local-database"
    if not registered:
        payload["database"] = str(args.db.resolve())
    if saved is not None:
        payload["audit"] = saved.audit
    print_payload(payload, args.json)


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
    print_refreshed_mutation(args, outcome, result)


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
    return asset_creation_metadata(getattr(args, "origin", "manual"), getattr(args, "agent_managed", False))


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
        state = new_dashboard_state(connection, args.name)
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
    print_refreshed_mutation(args, outcome, outcome.value or {"addedDashboard": dashboard_key, "name": args.name})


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

        return copy_dashboard(
            connection,
            source_dashboard_key=source_dashboard_key,
            source_config=source_row["配置JSON"],
            target_dashboard_key=target_dashboard_key,
            target_name=target_name,
            seed=uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:10],
            created_by=created_by,
            agent_managed=agent_managed,
        )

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
    print_refreshed_mutation(args, outcome, result)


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
    print_refreshed_mutation(args, outcome, outcome.value or {"renamedDashboard": dashboard_key, "name": args.name})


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
    print_refreshed_mutation(args, outcome, result)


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
    print_refreshed_mutation(args, outcome, outcome.value or {"removedDashboard": dashboard_key, "name": dashboard_key})


def _require_dashboard_state(connection: sqlite3.Connection, dashboard_key: str) -> dict[str, Any]:
    state = read_existing_dashboard_state(connection, dashboard_key)
    if state is None:
        raise CliError(f"未找到仪表盘：{dashboard_key}")
    return state


def dashboard_filter_status(
    connection: sqlite3.Connection,
    state: dict[str, Any],
    table_keys: list[str],
    *,
    restrict_to_table_keys: bool = False,
) -> dict[str, Any]:
    status = classify_dashboard_filters(connection, state, table_keys, restrict_to_table_keys=restrict_to_table_keys)
    _display_rolling_filters(connection, status["filters"])
    return status


def _read_dashboard_filters(
    connection: sqlite3.Connection, dashboard_key: str, requested_table: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    state = _require_dashboard_state(connection, dashboard_key)
    table_keys = resolve_dashboard_filter_table_keys(connection, dashboard_key, requested_table)
    status = dashboard_filter_status(connection, state, table_keys, restrict_to_table_keys=bool(requested_table))
    return state, status


def command_list_filters(args: argparse.Namespace) -> None:
    with open_connection(args.db) as connection:
        dashboard_key = normalize_dashboard_key(args.dashboard)
        _, status = _read_dashboard_filters(connection, dashboard_key, args.table)
        table_keys = status["tableKeys"]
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
        state = _require_dashboard_state(connection, dashboard_key)
        source_table_key = resolve_dashboard_filter_source_table_key(connection, dashboard_key, args.table, args.field)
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
    print_refreshed_mutation(args, outcome, result)


def command_set_filter(args: argparse.Namespace) -> None:
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        state = _require_dashboard_state(connection, dashboard_key)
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
    print_refreshed_mutation(args, outcome, result)


def command_remove_filter(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("删除筛选器需要确认。请加 --yes。")
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        state = _require_dashboard_state(connection, dashboard_key)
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
    print_refreshed_mutation(args, outcome, outcome.value or {"dashboard": dashboard_key, "removedFilter": args.filter_id})


def command_remove_stale_filters(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("清除失效筛选会修改仪表盘配置。确认执行请加 --yes。")
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        state, status = _read_dashboard_filters(connection, dashboard_key, args.table)
        table_keys = status["tableKeys"]
        remove_filter_rules(state, status["staleFilters"])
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
    print_refreshed_mutation(args, outcome, result)


def command_clear_filters(args: argparse.Namespace) -> None:
    if not args.yes:
        raise CliError("清空筛选会修改仪表盘配置。确认执行请加 --yes。")
    scope = args.scope
    if scope not in {"applicable", "stale", "all", "disabled"}:
        raise CliError("筛选清空范围只支持 applicable/stale/all/disabled。")
    dashboard_key = normalize_dashboard_key(args.dashboard)

    def mutation(connection: sqlite3.Connection) -> dict[str, Any]:
        state, status = _read_dashboard_filters(connection, dashboard_key, args.table)
        table_keys = status["tableKeys"]
        selected = status["filters" if scope == "all" else f"{scope}Filters"]
        remove_ids = remove_filter_rules(state, selected)
        removed_filters = [item for item in status["filters"] if item["id"] in remove_ids]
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
    print_refreshed_mutation(args, outcome, result)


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
        if prepared_import["recoveryRequired"]:
            label = "连接器合并修改前" if import_mode == "merge" else "连接器替换整表前"
            recovery_snapshot = cli_recovery_snapshot(
                args,
                request_key=request_key,
                reason="before-connector-" + import_mode,
                label=f"{label} · {connector['name']}",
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
                details=connector_sync_audit_details(connector["type"], import_mode, recovery_snapshot),
                mutation=lambda target: run_connector_sync(
                    connector_key,
                    connection=target,
                    request_key=request_key,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    project_root=ROOT,
                    prepared=prepared_import,
                    recovery_snapshot=cli_recovery_snapshot_receipt(recovery_snapshot) if recovery_snapshot else None,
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
    except (ImportValidationError, ImportRuntimeError) as error:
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
        (
            left_table_key, right_table_key, mappings, join_type, relation_filters, pre_aggregation, _,
        ) = resolve_relationship_inputs(args, connection, creating=True)
        relation_key = args.id.strip() or f"rel_{uuid.uuid5(uuid.NAMESPACE_URL, request_key).hex[:16]}"
        resolve_table_name = _table_display_name_resolver(connection)
        name = args.name.strip() or f"{resolve_table_name(left_table_key)} -> {resolve_table_name(right_table_key)}"
        sort = next_sort(connection, RELATION_TABLE)
        fields = {
            "name": name,
            "leftTableKey": left_table_key,
            "rightTableKey": right_table_key,
            "fieldMappings": mappings,
            "relationFilters": relation_filters,
            "preAggregation": pre_aggregation,
            "joinType": join_type,
            "enabled": not args.disabled,
        }

        def mutation(target: sqlite3.Connection) -> dict[str, Any]:
            try:
                return create_relationship(
                    target, {"relationKey": relation_key, **fields, "validation": None}, sort=sort, timestamp=timestamp,
                )
            except RelationshipConflict as error:
                raise CliError(str(error)) from error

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
            **fields,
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
            try:
                relationship, usage = relationship_delete_impact(
                    target, args.relation_id, include_scope=False, force=args.force,
                )
            except RelationshipConflict as error:
                usage = error.details["affectedWidgets"]
                sample = "、".join(f"{item['dashboardName']}.{item['title']}" for item in usage[:5])
                raise CliError(
                    f"关系正在被 {len(usage)} 个看板组件使用：{sample}。如确认只删除关系元数据并保留组件独立配置，请加 --force。"
                ) from error
            if relationship is None:
                raise CliError(f"未找到数据源关系：{args.relation_id}")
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
    creating: bool = False,
    missing_tables_error: str = "未指定已保存关系时，需要 --left-table 和 --right-table。",
) -> tuple[str, str, list[dict[str, str]], str, list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    relation = None
    if not creating and getattr(args, "relationship", ""):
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
        if not creating and (not args.left_table or not args.right_table):
            raise CliError(missing_tables_error)
        left_table_key = resolve_table_key(connection, args.left_table)
        right_table_key = resolve_table_key(connection, args.right_table)
        if creating and left_table_key == right_table_key:
            raise CliError("左表和右表不能是同一张表。")
        left_columns = table_data_columns(connection, left_table_key)
        right_columns = table_data_columns(connection, right_table_key)
        mappings = normalize_relation_mappings(args.map, left_columns, right_columns)
        join_type = args.join_type
        relation_filters = normalize_relation_filters(
            [parse_relationship_filter(item) for item in args.relation_filter], left_columns, right_columns,
        )
        if creating and any(item["side"] != "right" for item in relation_filters):
            raise CliError("关系级限定条件当前只支持右表")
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
    for key, value in (
        ("requireDeleteNameConfirmation", args.require_delete_name),
        ("autoSaveDashboardOnSwitch", args.auto_save_on_switch),
        ("agentCanManageGeneratedAssets", args.agent_manage_ai_assets),
        ("agentCanManageManualAssets", args.agent_manage_manual_assets),
    ):
        if value is not None:
            updates[key] = bool(value)
    if args.theme:
        updates["themeKey"] = str(args.theme).strip()

    user_key, workspace_key = cli_registered_workspace_scope(args)
    settings = load_workspace_settings_state(ROOT, DB_PATH, user_key, workspace_key)
    with closing(open_connection(args.db)) as connection:
        themes = list_theme_palettes(connection)
        connection.commit()
    if "themeKey" in updates:
        try:
            validate_preference_theme(themes, updates["themeKey"], "workspace")
        except ValueError as error:
            raise CliError(str(error)) from error

    if not updates or not args.yes:
        current = settings["effective"]
        if updates:
            payload = {
                "dryRun": True, "confirmationRequired": True, "preferences": current,
                "preview": {**current, **updates},
            }
        else:
            payload = {"preferences": current, "preferenceSettings": settings}
        payload.update(savedPreferenceScope="workspace", themePalettes=themes)
        print_payload(payload, args.json)
        return

    try:
        saved, audit = commit_preferences(
            ROOT, DB_PATH, user_key, workspace_key,
            audit=cli_settings_audit(args, "settings-workspace-save"),
            scope="workspace", action="save", updates=updates, base_overrides=settings["overrides"]["workspace"],
        )
    except AuditRequestConflict as error:
        raise CliError(str(error)) from error
    refresh_payload_files(args.db)
    print_payload(
        {
            "savedPreferences": saved["effective"],
            "preferenceSettings": {**saved, "context": settings["context"]},
            "savedPreferenceScope": "workspace",
            "audit": audit,
        },
        args.json,
    )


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


class _WidgetSource:
    """同一命令写入前按需读取一次字段和导航，不跨连接或写入复用。"""

    def __init__(
        self,
        connection: sqlite3.Connection,
        table_key: str,
        *,
        view: dict[str, Any] | None = None,
        navigation: list[dict[str, Any]] | None = None,
    ) -> None:
        self.connection = connection
        self.table_key = table_key
        self.view = view
        self.navigation = navigation

    @cached_property
    def all_columns(self) -> list[str]:
        return table_data_columns(self.connection, self.table_key) if self.table_key else []

    @cached_property
    def columns(self) -> list[str]:
        return view_columns_from_config(self.view, self.all_columns) if self.view else self.all_columns

    @cached_property
    def metric_columns(self) -> list[str]:
        return analysis_field_names(self.connection, self.table_key, self.all_columns) if self.table_key else []

    @cached_property
    def field_roles(self) -> tuple[list[str], list[str]]:
        return infer_table_field_roles(self.connection, self.table_key, self.columns) if self.table_key else ([], [])

    def display_name(self, *, fallback: str | None = None) -> str:
        if self.navigation is None:
            self.navigation = load_navigation(self.connection)
        return table_display_name(self.connection, self.table_key, navigation=self.navigation, fallback=fallback)


def build_widget_recommendation_payload(
    connection: sqlite3.Connection,
    table_key: str,
    limit: int,
    *,
    navigation: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return _widget_recommendations(_WidgetSource(connection, table_key, navigation=navigation), limit)


def _widget_recommendations(source: _WidgetSource, limit: int) -> dict[str, Any]:
    connection, table_key = source.connection, source.table_key
    if not source.columns:
        raise CliError(f"数据表没有可分析字段：{table_key}")
    table_name = source.display_name()
    measures, dimensions = source.field_roles
    date_dimensions = [column for column in dimensions if is_date_like_column(column)]
    dimension_summaries = []
    for column in dimensions[:12]:
        distinct_count = capped_distinct_count(connection, table_key, column, 501)
        dimension_summaries.append(
            {
                "field": column,
                "distinctCountCapped": distinct_count,
                "isDateLike": is_date_like_column(column),
                "isIdentifier": is_identifier_column(column),
            }
        )

    recommendations = recommend_widget_configs(table_name, measures, date_dimensions, dimension_summaries, limit)
    for item in recommendations:
        item["command"] = add_widget_command(
            item["type"], table_key, item["title"],
            dimension=item["dimension"], measure=item["measure"], aggregation=item["aggregation"],
            top_n=item["topN"], value_format=item["valueFormat"],
        )
        item["valueFormat"] = item["valueFormat"] or "auto"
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
        "recommendations": recommendations,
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
        source = _WidgetSource(connection, table_key)
        recommendation_payload = _widget_recommendations(source, args.limit)
        recommendations = recommendation_payload["recommendations"]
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
            title, source_key, config = _new_widget_config(
                source,
                widget_type,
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


def print_refreshed_mutation(
    args: argparse.Namespace, outcome: AuditedMutationResult[Any], result: dict[str, Any],
) -> None:
    refreshed = refresh_payload_files(args.db)
    print_payload({**result, "payloadRefreshed": refreshed, "audit": outcome.receipt()}, args.json)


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


def _widget_display_options(args: argparse.Namespace, *, filters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """普通组件包含切片器选项和局部筛选，跨表组件只保存公共显示选项。"""
    slicer_options = {} if filters is None else {
        "slicerDisplay": args.slicer_display,
        "slicerMultiSelect": args.slicer_multi_select,
        "slicerSearchable": not args.no_slicer_search,
        "filters": filters,
    }
    return {
        "sortBy": getattr(args, "sort_by", "metric"),
        "sortDirection": args.sort_direction,
        "topN": args.top_n,
        "valueFormat": args.value_format,
        "decimalPlaces": args.decimal_places,
        "tableColumnLimit": args.table_column_limit,
        **slicer_options,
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
    }


def build_widget_config(
    connection: sqlite3.Connection,
    widget_type: str,
    table_key: str,
    widget_id: str,
    widget_index: int,
    args: argparse.Namespace,
    view: dict[str, Any] | None = None,
) -> tuple[str, str, dict[str, Any]]:
    return _new_widget_config(_WidgetSource(connection, table_key, view=view), widget_type, widget_id, widget_index, args)


def _new_widget_config(
    source: _WidgetSource,
    widget_type: str,
    widget_id: str,
    widget_index: int,
    args: argparse.Namespace,
) -> tuple[str, str, dict[str, Any]]:
    view = source.view
    columns = source.columns
    metric_columns = source.metric_columns
    measures, dimensions = source.field_roles
    secondary_aggregation = str(getattr(args, "secondary_agg", "") or "sum")
    histogram_bins = max(2, min(50, int(getattr(args, "histogram_bins", 12) or 12)))
    metric_formula_text = str(getattr(args, "metric_formula", "") or "").strip()
    metric_formula_name = str(getattr(args, "metric_name", "") or "").strip()
    metric_formula_prompt = str(getattr(args, "metric_formula_prompt", "") or "").strip()
    try:
        fields = resolve_widget_fields(
            widget_type,
            has_source=bool(source.table_key),
            columns=columns, metric_columns=metric_columns, measures=measures, dimensions=dimensions,
            dimension=args.dimension, secondary_dimension=str(getattr(args, "secondary_dimension", "") or ""),
            measure=args.measure, secondary_measure=str(getattr(args, "secondary_measure", "") or ""),
            aggregation=args.agg, metric_formula_text=metric_formula_text, time_grain=getattr(args, "time_grain", None),
        )
    except WidgetConfigError as error:
        raise CliError(str(error)) from error
    widget_filters = []
    if getattr(args, "filter", None):
        if widget_type == "text":
            raise CliError("文本组件不支持组件筛选")
        widget_filters = [parse_widget_filter(item, columns) for item in args.filter]
    title = args.title or build_widget_title_from_config(widget_type, fields, detailed=False)
    table_name = source.display_name(fallback="")
    subtitle = args.subtitle if args.subtitle is not None else (view["name"] if view else table_name)
    config = {
        "schemaVersion": 1,
        "subtitle": subtitle,
        "textContent": args.text_content if widget_type == "text" else "",
        "dataMode": "view" if view else "table",
        "viewKey": view["viewKey"] if view else "",
        "dimension": fields["dimension"],
        "secondaryDimension": fields["secondaryDimension"],
        "timeGrain": fields["timeGrain"],
        "measure": fields["measure"],
        "secondaryMeasure": fields["secondaryMeasure"],
        "secondaryAggregation": secondary_aggregation,
        "histogramBins": histogram_bins,
        "metricFormulaText": "" if widget_type == "text" else metric_formula_text,
        "metricFormulaName": "" if widget_type == "text" else ((metric_formula_name or title) if metric_formula_text else ""),
        "metricFormulaDraftPrompt": "" if widget_type == "text" else metric_formula_prompt,
        "aggregation": fields["aggregation"],
        **_widget_display_options(args, filters=widget_filters),
        "crossFilter": not args.no_cross_filter,
        "drillDown": False if widget_type == "slicer" else not args.no_drill_down,
        "globalFilterTarget": args.global_filter_target,
        "layout": default_widget_layout(widget_type, widget_id, widget_index),
    }
    return title, source.table_key, config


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
    print_refreshed_mutation(args, outcome, result)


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
            **_widget_display_options(args),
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
    print_refreshed_mutation(args, outcome, result)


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
        source = _WidgetSource(connection, source_key, view=active_view)
        columns = source.columns
        metric_columns = source.metric_columns
        if source_changed and source_key:
            measures, dimensions = source.field_roles
            config = retarget_widget_fields(
                widget_type, config, columns=columns, metric_columns=metric_columns,
                measures=measures, dimensions=dimensions, has_measure_override=args.measure is not None,
            )
            if active_view is None and args.subtitle is None:
                config["subtitle"] = source.display_name()
        field_options = {
            "dimension": args.dimension,
            "secondaryDimension": getattr(args, "secondary_dimension", None),
            "measure": args.measure,
            "secondaryMeasure": getattr(args, "secondary_measure", None),
        }
        changes = {field: value for field, value in field_options.items() if value is not None}
        try:
            validate_widget_fields(changes, columns=columns, metric_columns=metric_columns, current=config)
        except WidgetConfigError as error:
            raise CliError(str(error)) from error
        config.update(changes)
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
    print_refreshed_mutation(args, outcome, result)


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
    print_refreshed_mutation(args, outcome, result)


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
    print_refreshed_mutation(args, outcome, outcome.value or {"removedWidget": args.widget_id, "title": "", "dashboardKey": ""})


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
    if args.persistent_job is not None or args.import_request_key is not None:
        if args.status or args.table or args.search:
            raise CliError("核对持久任务时不可同时按业务日志状态、数据表或关键词筛选")
        user_workspace_key, workspace_key, _ = cli_current_audit_scope(args)
        try:
            with closing(open_connection(args.db)) as connection:
                progress = read_cli_import_progress(
                    connection, user_workspace_key, workspace_key,
                    job_key=args.persistent_job, request_key=args.import_request_key,
                )
        except ImportRuntimeError as error:
            print_payload({"code": error.code, "error": str(error), "nextStep": "reconcile"}, args.json)
            raise SystemExit(2) from error
        print_payload({"importJobs": [progress], "count": 1}, args.json)
        return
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
    import douyin_bridge

    user_key, workspace_key, _ = cli_current_audit_scope(args)
    descriptor = cli_workspace_storage_descriptor(args.db)
    if (descriptor.user_workspace_key, descriptor.workspace_key) != (user_key, workspace_key):
        raise CliError("抖音桥接工作区与目标数据库不匹配")
    scope_key = douyin_bridge.douyin_bridge_scope_key(user_key, workspace_key)

    try:
        if args.status and not args.phone and not args.sms_code and not args.show_qr:
            status = douyin_bridge.request_douyin_bridge("/status", scope_key=scope_key)
        else:
            status = douyin_bridge.run_bridge_action(scope_key, "/start", {"keyword": args.keyword})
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
        status = douyin_bridge.run_bridge_action(scope_key, "/qr", {})
    if args.phone:
        status = douyin_bridge.run_bridge_action(scope_key, "/phone", {"phone": args.phone})
    if args.sms_code:
        status = douyin_bridge.run_bridge_action(scope_key, "/sms", {"code": args.sms_code})

    save_cookie = status.get("authenticated") and status.get("cookie")
    if save_cookie:
        douyin_bridge.require_douyin_bridge_scope(status, scope_key)
    with connect_workspace_database(
        descriptor, purpose="query", project_root=ROOT, close_on_context_exit=True,
    ) as connection:
        if save_cookie:
            auth_status = douyin_bridge.save_douyin_cookie(connection, str(status["cookie"]))
        else:
            auth_status = douyin_bridge.public_douyin_auth_status(douyin_bridge.load_douyin_auth(connection))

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
                job, upload = load_cli_import_preview(
                    connection,
                    project_root=ROOT,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    job_key=str(args.preview_job),
                    plan_digest=str(args.plan_digest),
                )
                filename = str(upload["filename"])
                import_action = str(job["action"])
                target_table_key = str(job["tableKey"])
                import_unique_fields = list(job["uniqueFields"])
                import_conflict_rule = str(job["conflictRule"])
                job = confirm_cli_import_preview(
                    connection, job, confirm_replace_schema=bool(args.confirm_replace_schema),
                )
                if import_action == "merge" and job["status"] == "succeeded":
                    # This sealed plan already owns a single durable audit and snapshot.
                    previous_key = ((job.get("result") or {}).get("audit") or {}).get("requestKey")
                    if not previous_key or (args.request_key and previous_key != request_key):
                        print_payload({
                            "code": "IMPORT_ALREADY_COMMITTED", "committed": True, "jobKey": job["jobKey"],
                            "error": "合并已提交，请按原 requestKey 或任务键核对回执。",
                        }, args.json)
                        raise SystemExit(1)
                    request_key = previous_key
            else:
                source_path = args.file.expanduser().resolve()
                if import_action != "create":
                    if not args.table:
                        raise CliError(f"{import_action} 导入需要指定 --table")
                    target_table_key = resolve_table_key(connection, args.table)
                    tools["assert_generic_import_target_writable"](target_table_key)
                job, upload, _, _ = prepare_synchronous_import_job(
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
            if import_needs_recovery(job) and job["status"] == "succeeded":
                stored_result = job.get("result") if isinstance(job.get("result"), dict) else {}
                stored_snapshot = (
                    stored_result.get("recoverySnapshot")
                    if isinstance(stored_result.get("recoverySnapshot"), dict)
                    else None
                )
                if stored_snapshot:
                    recovery_snapshot_receipt = dict(stored_snapshot)

        if import_needs_recovery(job) and job["status"] != "succeeded":
            label = "合并修改前" if import_action == "merge" else "替换整表前"
            recovery_snapshot = cli_recovery_snapshot(
                args,
                request_key=request_key,
                reason="before-import-" + import_action,
                label=f"{label} · {filename}",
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
                    validate_target_revision=bool(args.preview_job and import_action == "merge"),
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
                    **import_plan_audit_details(current, recovery_snapshot_receipt),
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
            "IMPORT_MERGE_SHOP_CONFLICT",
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


def build_parser() -> argparse.ArgumentParser:
    # 命令名与执行函数的唯一绑定点。参数模块不依赖 CLI 的连接、认证或写入代码。
    return build_cli_parser(DB_PATH, {
        "ask": command_ask,
        "status": command_status,
        "system-events": command_system_events,
        "audit-events": command_audit_events,
        "list-user-workspaces": command_list_user_workspaces,
        "rename-user-workspace": command_rename_user_workspace,
        "archive-user-workspace": command_user_workspace_lifecycle,
        "restore-user-workspace": command_user_workspace_lifecycle,
        "list-workspace-members": command_list_workspace_members,
        "set-workspace-member": command_set_workspace_member,
        "create-user-workspace": command_create_user_workspace,
        "list-workspaces": command_list_workspaces,
        "rename-workspace": command_rename_workspace,
        "create-workspace": command_create_workspace,
        "archive-workspace": command_workspace_lifecycle,
        "restore-workspace": command_workspace_lifecycle,
        "delete-workspace": command_workspace_lifecycle,
        "list-workspace-snapshots": command_list_workspace_snapshots,
        "verify-workspace-snapshot": command_verify_workspace_snapshot,
        "create-workspace-snapshot": command_create_workspace_snapshot,
        "douyin-auth": command_douyin_auth,
        "list-tables": command_list_tables,
        "rename-source": command_rename_source,
        "delete-source": command_delete_source,
        "inspect-table": command_inspect_table,
        "set-field-config": command_set_field_config,
        "infer-semantics": command_infer_semantics,
        "list-semantics": command_list_semantics,
        "set-semantic": command_set_semantic,
        "infer-metrics": command_infer_metrics,
        "list-metrics": command_list_metrics,
        "list-calculated-fields": command_list_calculated_fields,
        "add-calculated-field": command_add_calculated_field,
        "prune-ai-metadata": command_prune_ai_metadata,
        "add-metric": command_add_metric,
        "query-metric": command_query_metric,
        "llm-config": command_llm_config,
        "recommend-indexes": command_recommend_indexes,
        "create-index": command_create_index,
        "recommend-relationships": command_recommend_relationships,
        "list-views": command_list_views,
        "copy-view": command_copy_view,
        "list-dashboards": command_list_dashboards,
        "dashboard-versions": command_dashboard_versions,
        "restore-dashboard-version": command_restore_dashboard_version,
        "add-dashboard": command_add_dashboard,
        "copy-dashboard": command_copy_dashboard,
        "rename-dashboard": command_rename_dashboard,
        "retarget-dashboard-widgets": command_retarget_dashboard_widgets,
        "remove-dashboard": command_remove_dashboard,
        "list-filters": command_list_filters,
        "add-filter": command_add_filter,
        "set-filter": command_set_filter,
        "remove-filter": command_remove_filter,
        "remove-stale-filters": command_remove_stale_filters,
        "clear-filters": command_clear_filters,
        "list-relationships": command_list_relationships,
        "relationship-validation-history": command_relationship_validation_history,
        "link-relationship-widgets": command_link_relationship_widgets,
        "list-connectors": command_list_connectors,
        "save-connector": command_save_connector,
        "remove-connector": command_remove_connector,
        "sync-connector": command_sync_connector,
        "add-relationship": command_add_relationship,
        "remove-relationship": command_remove_relationship,
        "preview-relationship": command_preview_relationship,
        "query-relationship": command_query_relationship,
        "validate-config": command_validate_config,
        "export-config": command_export_config,
        "apply-config": command_apply_config,
        "preferences": command_preferences,
        "query": command_query,
        "query-table": command_query_table,
        "recommend-widgets": command_recommend_widgets,
        "add-recommended-widgets": command_add_recommended_widgets,
        "refresh-data": command_refresh_data,
        "add-widget": command_add_widget,
        "add-relationship-widget": command_add_relationship_widget,
        "set-widget": command_set_widget,
        "copy-widget": command_copy_widget,
        "remove-widget": command_remove_widget,
        "set-import-policy": command_set_import_policy,
        "preview-import": command_preview_import,
        "list-import-jobs": command_list_import_jobs,
        "remove-import-job": command_remove_import_job,
        "import-file": command_import_file,
    })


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

import argparse
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import stat
import subprocess
import threading
import time
import uuid
from copy import deepcopy
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager, nullcontext, suppress
from contextvars import Context, ContextVar, copy_context
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator, Literal, Mapping
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import parse_qs, unquote, urlparse

from deterministic_json import sha256_compact_sorted_json
from stored_json import decode_json_object_or_empty
from sqlite_helpers import next_sort, quote_identifier, row_to_dict, table_columns, table_data_columns, table_exists
from asset_provenance import (
    DOMAIN_ENHANCEMENT_SOURCE_COLUMN,
    AssetProvenanceError,
    collect_domain_enhancement_impact,
    dump_domain_enhancement_source,
    resolve_domain_enhancement_source,
)
from connector_sync import (
    CONNECTOR_TABLE,
    FILE_CONNECTOR_TYPE,
    VALID_CONNECTOR_STATUSES,
    ConnectorCapabilityError,
    assert_connector_save_allowed,
    delete_connector_settings,
    connector_sync_result_for_request,
    complete_connector_sync_postprocess,
    ensure_connector_table,
    load_connector,
    prepare_connector_sync,
    read_connector_delete_key,
    read_connector_edit_metadata,
    sync_connector as run_connector_sync,
    upsert_connector_settings,
)
from portable_config import (
    CONFIG_SCHEMA_VERSION,
    InvalidConfigPayload,
    export_config_tables,
    prepare_config_schema,
    restore_config_tables,
    validated_config_tables,
)
from web_agent.context import (
    WebAgentContextReceipt,
    activate_configured_web_agent_context,
    current_web_agent_context_receipt,
    current_web_agent_domain_pack,
    current_web_agent_domain_pack_key,
)
from web_agent.domain_packs import (
    NO_DOMAIN_PACK,
    WebAgentDomainPackError,
    WebAgentDomainPackScope,
    list_web_agent_domain_pack_catalog,
    resolve_web_agent_domain_pack,
)
from semantic_units import require_formula_units
from product_hardening import (
    auto_revalidate_relationships,
    AUDIT_EVENT_TABLE,
    AuditEventSpec,
    AuditRequestConflict,
    commit_audited_global_llm_config,
    dashboard_diff_summary,
    dashboard_restore_preview,
    dashboard_snapshot,
    dashboard_version_restore_receipt,
    dashboard_version_save_receipt,
    list_audit_events,
    list_control_plane_audit_events,
    list_dashboard_versions,
    list_relationship_validation_history,
    public_audit_receipt,
    record_dashboard_version,
    record_relationship_validation,
    relationship_validation_receipt_for_audit,
    record_system_event,
    restore_dashboard_version,
    run_audited_dashboard_restore,
    run_audited_dashboard_save,
    run_control_plane_audited_mutation,
    run_audited_mutation,
)
from bi_metadata import (
    DEFAULT_THEME_PALETTE,
    delete_local_secret_row,
    delete_table_view_row,
    ensure_ai_metadata_tables,
    ensure_asset_metadata_columns,
    ensure_local_secret_table,
    ensure_user_preferences_table,
    insert_table_view,
    read_metric,
    list_theme_palettes,
    read_theme_palette,
    next_table_view_sort,
    normalize_asset_origin,
    normalize_metric_formula_key,
    plan_recommended_index,
    delete_theme_palette,
    upsert_theme_palette,
    upsert_metric_formula_definition,
    public_llm_status,
    read_local_secret_row,
    read_navigation_module_identity,
    read_table_view_module_row,
    recommend_relationships,
    replace_table_field_configs,
    update_table_view_row,
    upsert_local_secret_row,
)
from llm_config_registry import build_global_llm_candidate, initialize_global_llm_config, load_global_llm_private_config
from llm_client import test_connection as test_llm_config_connection
from dashboard_schema import (
    can_delete_dashboard,
    dashboard_exists,
    delete_dashboard_and_widgets,
    delete_dashboard_widgets,
    ensure_dashboard_tables,
    validate_rolling_filters,
    insert_dashboard_config,
    insert_dashboard_widgets,
    read_dashboard_config_row,
    update_dashboard_config_json,
    upsert_dashboard_config,
)
from dashboard_widget_catalog import (
    build_relationship_widget_migration_plan,
    calculated_field_disable_references,
    calculated_field_usage,
    calculated_field_usage_by_name,
    find_relationship_widget_usage,
    metric_usage,
    migrate_relationship_widgets,
)
from web_agent.application_service import (
    WebAgentExecutionGrantError,
    authorize_web_agent_execution_grant,
    build_confirmation_prompt,
    capture_web_agent_confirmation_high_water,
)
from system_status_service import build_system_status, pending_repair_count, validate_system_config
from export_dashboard_data import build_payload as build_database_payload, load_app_config, write_payload_files
from view_edits import ViewEditConflict, annotate_view_targets, validate_view_edit, validate_view_source
from import_dashboard_data import (
    TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL,
    TALENT_TABLE_SYNC_JOB_TYPE,
    ImportValidationError,
    build_post_import_recommendations,
    build_staged_import_preview,
    delete_import_job,
    execute_staged_import,
    get_import_job_log,
    insert_import_job,
    list_import_jobs,
    replace_schema_plan_revision,
    stage_uploaded_table,
    table_import_revision,
)
from import_job_schema import IMPORT_ACTIVE_STATUSES, IMPORT_TERMINAL_STATUSES, IMPORT_WORKER_STOP_STATUSES
from import_job_runtime import (
    PROCESS_INSTANCE_KEY,
    ImportRuntimeConflict,
    ImportRuntimeError,
    ImportRuntimeForbidden,
    ImportRuntimeNotFound,
    assert_first_import_batch_job_allowed,
    assert_import_job_replace_schema_confirmed,
    calculate_plan_digest,
    calculate_staging_table_digest,
    cancel_first_import_batch,
    cancel_import_folder_copy,
    cleanup_expired_import_runtime,
    cleanup_job_artifacts,
    complete_first_import_batch,
    complete_import_folder_copy,
    copy_import_folder_file_from_upload,
    copy_import_folder_file_stream,
    create_import_folder_copy,
    create_import_job,
    finalize_canceled_preview_artifacts,
    get_import_job,
    get_upload,
    import_cancel_needs_settlement,
    import_job_needs_worker,
    import_job_preview_is_expired,
    import_job_replace_schema_audit_details,
    import_job_replace_schema_change,
    import_job_replace_schema_is_confirmed,
    import_result_has_pending_postprocess,
    interrupted_job,
    list_import_job_summaries,
    list_import_runtime_jobs_for_summary,
    mark_import_job_canceled,
    mark_import_job_preview_expired,
    mark_import_job_replace_schema_confirmed,
    pending_first_import_batch,
    persist_upload_stream,
    read_import_job_recovery_page,
    record_import_job_cancel_request,
    reserve_first_import_batch,
    reusable_import_staging,
    seal_import_staging,
    staging_receipt_digest_matches,
    update_import_job,
    verified_upload_staging_source,
)
from talent_map_service import (
    TalentImportError,
    apply_talent_map_import,
    build_reference_sources,
    ensure_talent_map_table as service_ensure_talent_map_table,
    find_talent_sources_for_sync,
    load_talent_conflict_source_snapshot,
    load_talent_map_row,
    load_talent_map_rows,
    normalize_talent_map_edit,
    persist_talent_map_edit,
    persist_talent_map_edits,
    preview_talent_map_import,
    sync_talent_sources,
)
from source_lifecycle import (
    SourceCleanupBlocked,
    SourceCleanupPlanStale,
    SourceLifecycleError,
    build_source_cleanup_plan,
    build_source_cleanup_candidates,
    cleanup_source,
    delete_table_source,
    read_source_delete_audit_replay,
)
from relationship_effect import (
    RelationshipEditConflict, compare_relationship_mapping, relationship_effect_page,
    relationship_revision, validate_relationship_edit,
)
from relationship_tools import (
    VALID_RELATION_JOIN_TYPES,
    build_relationship_preview,
    build_relationship_query,
    delete_relationship,
    ensure_relationship_table,
    group_value_sql,
    normalize_pre_aggregation,
    normalize_relation_filters,
    normalize_relationship_talent_sync,
    persist_relationship,
    project_relationship_mutation_row,
    read_relationship_mutation_row,
    relationship_reference_contract_error,
    relationship_table_keys,
    relationship_widget_analysis,
    require_pre_aggregation_field_types,
    relationship_validation_issues,
    scoped_relationship_signature,
)
import apparel_review_plan
import decision_review
import apparel_followup
import apparel_tracking
from dashboard_templates import (
    DashboardEditConflict, TemplateConflict, annotate_template_targets,
    validate_dashboard_copy, validate_dashboard_edit, validate_template_save,
)
import business_templates
import business_auxiliaries
import grouped_import
import grouped_import_worker
import trade_reconciliation
import trade_actions
import field_equivalence_actions as equivalence_actions
from field_equivalence import scan_batch as scan_equivalence_batch
from field_equivalence_store import TABLE as EQUIVALENCE_TABLE, digest as equivalence_digest
from field_equivalence_worker import IdleWorker
from table_query_tools import (
    build_table_duplicate_report, build_table_query, build_where_sql, custom_metric_formula_sql,
    normalize_filters, reconcile_analysis_widget,
)
from query_cache import (
    BoundedTtlCache,
    DatabaseFingerprint,
    TableQueryCache,
    TableQueryCacheKey,
    table_query_request_key,
)
from query_admission import QueryAdmission
from query_observability import build_query_receipt, build_query_shape, query_diagnostic_summary
from safe_file_runtime import TrustedDirectory, TrustedPathError
from operation_runtime import (
    OPERATION_REGISTRY,
    OperationCanceled,
    OperationConflict,
    OperationContext,
    OperationError,
    OperationNotFound,
    OperationValidationError,
    ThreadBackend,
    OperationTimedOut,
    OperationScheduler,
    TaskSpec,
    operation_idempotency_intent_digest,
    same_task_idempotency_intent,
)
from operation_handlers import build_operation_handler_registry
from web_agent.operation_handlers import (
    build_web_agent_operation_context_digest,
    load_web_agent_operation_context,
)
from multipart_stream import MultipartStreamError, cleanup_uploaded_files, parse_multipart_stream
from calculated_fields import (
    analysis_field_names,
    VALID_FORMULA_TYPES,
    calculated_field_expression,
    calculated_field_query_cache,
    ensure_calculated_field_table,
    list_calculated_fields,
    read_calculated_field,
    normalize_calculated_field_key,
    upsert_expression_calculated_field,
)
from field_checks import field_check_stats, validate_field_checks
from field_profiles import analyze_table_fields, invalidate_field_profiles, load_cached_field_profiles
from formula_engine import FormulaError, ast_dependencies, ast_to_sql, parse_and_validate_formula
from storage_engine import StorageEngineError, WorkspaceStorageDescriptor
from workspace_database import (
    WorkspaceDatabaseConnection,
    WorkspaceDatabaseContractError,
    connect_workspace_database,
    duckdb_identifier_key,
    workspace_database,
)
from workspace_paths import (
    WORKSPACES_DIRECTORY_NAME,
    WORKSPACE_KEY_PATTERN,
    abcd_project_root_digest,
    credential_database_path,
)
from workspace_recovery import recover_pending_workspace_mutations
from workspace_control_store import (
    WorkspaceMutationRequestConflict,
    claim_cli_workspace_lifecycle_request,
    finalize_cli_workspace_lifecycle_request,
)
from workspace_registry import (
    DEFAULT_USER_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_KEY,
    WorkspaceArchivePublication,
    WorkspaceMutationFailedReplay,
    WorkspaceDeleteConfirmationMismatch,
    WorkspaceMutationPendingRepair,
    WorkspaceMutationRepairRequired,
    create_user_workspace as create_registered_user_workspace,
    create_workspace as create_registered_workspace,
    delete_workspace as delete_registered_workspace,
    find_user_workspace,
    list_workspace_mutation_audit_events,
    list_workspaces,
    list_user_workspaces,
    load_workspace_registry,
    load_workspace_settings_state,
    pending_user_workspace_purge_recovery_intent,
    require_workspace_delete_confirmation,
    list_user_workspace_members,
    resolve_workspace_store,
    resolve_workspace_storage_path,
    set_user_workspace_password,
    set_workspace_status,
    set_user_workspace_status,
    set_user_workspace_member,
    delete_user_workspace as delete_registered_user_workspace,
    user_workspace_member_role,
    user_workspace_password_required,
    user_workspace_operation_lifecycle,
    workspace_archive_publication,
    verify_user_workspace_password,
    verify_user_workspace_member_password,
    verify_workspace_snapshot,
    workspace_settings_context,
)
from workspace_snapshot_lifecycle import WorkspaceSnapshotError, workspace_dangerous_operation_lifecycle
from workspace_snapshot import (
    WorkspaceSnapshotRestoreError,
    automatic_snapshot_request_key,
    create_workspace_snapshot,
    find_ready_workspace_snapshot_for_request,
    list_user_workspace_snapshots,
    restore_workspace_snapshot,
)
from workspace_operation_lock import WorkspaceOperationLockTimeout, workspace_operation_lifecycle
from settings_registry import (
    clear_setting_overrides,
    load_settings_state,
    save_setting_overrides,
    setting_overrides_intent_digest,
)
from web_agent.runs import (
    WebAgentRunError,
    WebAgentRunOperationContext,
    WebAgentRunStore,
    connection_scope as agent_run_connection_scope,
    ensure_web_agent_run_tables,
    get_scoped_request_run as get_web_agent_request_run,
    get_scoped_run as get_web_agent_run_record,
    read_scoped_run_update as read_web_agent_run_update,
    list_scoped_runs as list_web_agent_runs,
)
from web_agent.sessions import (
    WebAgentSessionError,
    clear_session as clear_web_agent_session,
    ensure_web_agent_session_table,
    get_session as get_web_agent_session,
    read_session_for_restore as read_web_agent_session_for_restore,
    save_session as save_web_agent_session,
)
from web_agent.workflow import (
    WebAgentWorkflowError,
    begin_verification,
    confirm_action,
    confirm_match,
    new_workflow,
    normalize_selection,
    public_workflow,
    update_selection,
)
from business_knowledge import (
    BusinessKnowledgeError,
    build_business_context,
    create_knowledge,
    delete_knowledge,
    ensure_business_knowledge_table,
    get_knowledge,
    list_knowledge,
    update_knowledge,
)
from chart_capabilities import load_chart_capabilities
from apparel_metrics import REQUIRED_COLUMNS, ROLE_LABELS, build_apparel_metrics, build_apparel_review, read_snapshot_dates
from analysis_definition import (
    SERVER_ANALYSIS_RECEIPT_ORIGIN,
    build_analysis_receipt,
    build_definition_digest,
)
from formula_suggestion_service import suggest_metric_formula
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    METRIC_TABLE,
    NAV_TABLE,
    RELATION_TABLE,
    TALENT_MAP_TABLE,
)


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "financial_reports.sqlite"
ACTIVE_WORKSPACE_KEY: ContextVar[str | None] = ContextVar("active_workspace_key", default=None)
ACTIVE_USER_WORKSPACE_KEY: ContextVar[str | None] = ContextVar("active_user_workspace_key", default=None)
ACTIVE_WORKSPACE_DB_PATH: ContextVar[Path | None] = ContextVar("active_workspace_db_path", default=None)
ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR: ContextVar[WorkspaceStorageDescriptor | None] = ContextVar(
    "active_workspace_storage_descriptor",
    default=None,
)
ACTIVE_WORKSPACE_INFO: ContextVar[dict[str, Any] | None] = ContextVar("active_workspace_info", default=None)
USER_WORKSPACE_SESSION_TTL_SECONDS = 8 * 60 * 60
USER_WORKSPACE_SESSIONS: dict[str, tuple[str, float, str, str]] = {}
USER_WORKSPACE_SESSION_LOCK = threading.Lock()
def bounded_environment_seconds(name: str, default: float) -> float:
    try:
        return max(1.0, float(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return max(1.0, float(default))


def bounded_environment_bytes(name: str, default: int) -> int:
    try:
        return max(1024 * 1024, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return max(1024 * 1024, int(default))


TABLE_QUERY_CACHE = TableQueryCache()
FIELD_CHECK_CACHE = TableQueryCache(max_entries=128)
QUERY_ADMISSION = QueryAdmission()
SYSTEM_STATUS_CACHE = BoundedTtlCache(max_entries=64, ttl_seconds=2.0)
TABLE_QUERY_TIMEOUT_SECONDS = bounded_environment_seconds("BI_TABLE_QUERY_TIMEOUT_SECONDS", 15)
TABLE_DUPLICATE_ANALYSIS_TIMEOUT_SECONDS = bounded_environment_seconds("BI_TABLE_DUPLICATE_ANALYSIS_TIMEOUT_SECONDS", 180)
RELATIONSHIP_QUERY_TIMEOUT_SECONDS = bounded_environment_seconds("BI_RELATIONSHIP_QUERY_TIMEOUT_SECONDS", 30)
FIELD_PROFILE_ANALYSIS_TIMEOUT_SECONDS = bounded_environment_seconds("BI_FIELD_PROFILE_ANALYSIS_TIMEOUT_SECONDS", 180)
RELATIONSHIP_RECOMMENDATION_TIMEOUT_SECONDS = bounded_environment_seconds("BI_RELATIONSHIP_RECOMMENDATION_TIMEOUT_SECONDS", 90)
IMPORT_TIMEOUT_SECONDS = bounded_environment_seconds("BI_IMPORT_TIMEOUT_SECONDS", 1800)
HTTP_REQUEST_TIMEOUT_SECONDS = bounded_environment_seconds("BI_HTTP_REQUEST_TIMEOUT_SECONDS", 30)
HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS = bounded_environment_seconds(
    "BI_HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS",
    HTTP_REQUEST_TIMEOUT_SECONDS,
)
MAX_JSON_BODY_BYTES = bounded_environment_bytes("BI_MAX_JSON_BODY_BYTES", 8 * 1024 * 1024)
MAX_UPLOAD_BODY_BYTES = bounded_environment_bytes("BI_MAX_UPLOAD_BODY_BYTES", 512 * 1024 * 1024)
DIRECT_IMPORT_UPLOAD_MEDIA_TYPES = frozenset({
    "application/octet-stream",
    "application/vnd.ms-excel",
    "application/vnd.ms-excel.sheet.binary.macroenabled.12",
    "application/vnd.ms-excel.sheet.macroenabled.12",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/csv",
})
MULTIPART_UPLOAD_ROUTES = frozenset({
    "/api/import-data",
    "/api/module-import",
    "/api/talent-map/import-preview",
    "/api/talent-map/import",
})
_JSON_BODY_UNSET = object()
IMPORT_SCOPE_QUOTA_BYTES = bounded_environment_bytes("BI_IMPORT_SCOPE_QUOTA_BYTES", 2 * 1024 * 1024 * 1024)
IMPORT_USER_QUOTA_BYTES = bounded_environment_bytes("BI_IMPORT_USER_QUOTA_BYTES", 8 * 1024 * 1024 * 1024)
WEB_AGENT_INITIALIZED_SCOPES: set[tuple[str, str, str]] = set()
WEB_AGENT_INITIALIZE_LOCK = threading.Lock()
WEB_AGENT_SCHEDULERS: dict[tuple[str, str, str, str], OperationScheduler] = {}


class RequestBodyError(ValueError):
    def __init__(self, message: str, code: str, *, status: int):
        super().__init__(message)
        self.code = code
        self.status = status
WEB_AGENT_SCHEDULER_LOCK = threading.RLock()
WEB_AGENT_LIFECYCLE_LOCKS: dict[tuple[str, str, str], threading.RLock] = {}
WEB_AGENT_LIFECYCLE_LOCKS_LOCK = threading.Lock()
WEB_AGENT_USER_WORKSPACE_LIFECYCLE_LOCKS: dict[str, threading.RLock] = {}
WEB_AGENT_USER_WORKSPACE_LIFECYCLE_LOCKS_LOCK = threading.Lock()
IMPORT_JOB_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="abcd-import")
IMPORT_JOB_SCHEDULE_LOCK = threading.Lock()
IMPORT_JOB_SCHEDULED: set[tuple[str, str, str]] = set()
IMPORT_WORKSPACE_OWNER_LOCKS: dict[tuple[str, str, str], threading.RLock] = {}
IMPORT_WORKSPACE_OWNER_LOCKS_GUARD = threading.Lock()
IMPORT_WORKSPACE_JOB_QUEUES: dict[
    tuple[str, str, str],
    deque[tuple[Context, tuple[Any, ...], tuple[str, str, str]]],
] = {}
# A claim is reserved for one executor invocation. None marks a running owner.
IMPORT_WORKSPACE_ACTIVE_OWNERS: dict[tuple[str, str, str], object | None] = {}
IMPORT_WORKSPACE_RECOVERY_PAGE_SIZE = 16


@dataclass
class _ImportRecoverySweep:
    context: Context
    excluded_job_keys: tuple[str, ...]
    cursor: tuple[str, str] | None = None
    finished: bool = False


IMPORT_WORKSPACE_RECOVERY_SWEEPS: dict[tuple[str, str, str], _ImportRecoverySweep] = {}

EQUIVALENCE_IDLE = IdleWorker()


def equivalence_business_busy():
    with IMPORT_JOB_SCHEDULE_LOCK:
        if IMPORT_JOB_SCHEDULED:
            return True
    if OPERATION_REGISTRY.has_active_work():
        return True
    with WEB_AGENT_SCHEDULER_LOCK:
        return any(backend.has_active_work() for scheduler in WEB_AGENT_SCHEDULERS.values()
                   for backend in scheduler.backends.values() if isinstance(backend, ThreadBackend))


def equivalence_idle_batch(scope, recovery, refresh):
    user_key, workspace_key = scope
    with workspace_operation_lifecycle(ROOT, user_key, workspace_key):
        if EQUIVALENCE_IDLE.foreground_count or equivalence_business_busy():
            return "已让位给业务任务"
        try:
            workspace, store = resolve_workspace_store(ROOT, DB_PATH, workspace_key, expected_user_workspace_key=user_key)
            if workspace.get("status") != "active" or find_user_workspace(ROOT, DB_PATH, user_key).get("status") != "active":
                return "未启用"
        except ValueError:
            return "未启用"
        with web_agent_lifecycle_stack([], user_workspace_key=user_key), web_agent_lifecycle_lock(store.database_path, user_key, workspace_key):
            if EQUIVALENCE_IDLE.foreground_count or equivalence_business_busy():
                return "已让位给业务任务"
            with connect_workspace_database(store.descriptor, project_root=ROOT, purpose="field-equivalence", close_on_context_exit=True) as connection:
                if recovery and not table_exists(connection, EQUIVALENCE_TABLE):
                    return "未启用"
                return "已完成" if scan_equivalence_batch(connection, refresh=refresh) else "空闲分析中"


WORKSPACE_DANGEROUS_POST_ROUTES = frozenset({
    "/api/trade-adjustment/preview",
    "/api/trade-adjustment/apply",
    "/api/grouped-import/apply",
    "/api/grouped-import/preview",
    "/api/auxiliary-tables/apply",
    "/api/auxiliary-tables/preview",
    "/api/business-template/apply",
    "/api/business-template/preview",
    "/api/config-apply",
    "/api/import-jobs",
    "/api/talent-map/cleanup-source",
    "/api/workspace-snapshots",
})
WORKSPACE_MUTATING_GET_ROUTES = frozenset({
    "/api/audit-events",
    "/api/business-knowledge",
    "/api/config-export",
    "/api/dashboard-data",
    "/api/dashboard-versions",
    "/api/domain-enhancement-impact",
    "/api/douyin-auth",
    "/api/douyin-auth/qr-status",
    "/api/preferences",
    "/api/query-diagnostics",
    "/api/relationship-validation-history",
    "/api/field-equivalences",
    "/api/field-equivalences/export",
    "/api/field-equivalences/matches",
    "/api/system-status",
    "/api/talent-map",
    "/api/web-agent/runs",
    "/api/web-agent/session",
})


def workspace_post_is_dangerous(route: str) -> bool:
    return (
        route in WORKSPACE_DANGEROUS_POST_ROUTES
        or route == "/api/import-folder-copies"
        or route.startswith("/api/import-folder-copies/")
        or (route.startswith("/api/import-jobs/") and route.endswith("/commit"))
        or route.startswith("/api/navigation/")
        or route.startswith("/api/workspace-snapshots/")
        or (route.startswith("/api/connectors/") and route.endswith("/sync"))
    )


def import_workspace_owner_lock(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> threading.RLock:
    """Return the process-local single writer/owner queue for one workspace."""

    identity = (
        str(database_path.resolve()),
        str(user_workspace_key),
        str(workspace_key),
    )
    with IMPORT_WORKSPACE_OWNER_LOCKS_GUARD:
        return IMPORT_WORKSPACE_OWNER_LOCKS.setdefault(identity, threading.RLock())


def workspace_get_requires_write_lifecycle(route: str) -> bool:
    """GET handlers that may migrate schema, refresh caches, or persist auth state."""

    return (
        route in WORKSPACE_MUTATING_GET_ROUTES
        or route.startswith("/api/web-agent/runs/")
    )


class WebAgentShutdownError(RuntimeError):
    pass


def web_agent_scope(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> tuple[str, str, str]:
    return (str(database_path.resolve()), user_workspace_key, workspace_key)


def web_agent_lifecycle_lock(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> threading.RLock:
    scope = web_agent_scope(database_path, user_workspace_key, workspace_key)
    with WEB_AGENT_LIFECYCLE_LOCKS_LOCK:
        lock = WEB_AGENT_LIFECYCLE_LOCKS.get(scope)
        if lock is None:
            lock = threading.RLock()
            WEB_AGENT_LIFECYCLE_LOCKS[scope] = lock
        return lock


def web_agent_user_workspace_lifecycle_lock(user_workspace_key: str) -> threading.RLock:
    key = str(user_workspace_key or "").strip().lower()
    if not key:
        raise ValueError("用户工作区键不能为空")
    with WEB_AGENT_USER_WORKSPACE_LIFECYCLE_LOCKS_LOCK:
        lock = WEB_AGENT_USER_WORKSPACE_LIFECYCLE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            WEB_AGENT_USER_WORKSPACE_LIFECYCLE_LOCKS[key] = lock
        return lock


def assert_web_agent_scope_active(
    user_workspace_key: str,
    workspace_key: str,
    database_path: Path | None = None,
) -> None:
    registry = load_workspace_registry(ROOT, DB_PATH)
    user_workspace = next(
        (
            item for item in registry.get("userWorkspaces", [])
            if isinstance(item, dict) and item.get("key") == user_workspace_key
        ),
        None,
    )
    workspace = next(
        (
            item for item in registry.get("workspaces", [])
            if isinstance(item, dict) and item.get("key") == workspace_key
        ),
        None,
    )
    if (
        not user_workspace
        or user_workspace.get("status") != "active"
        or not workspace
        or workspace.get("status") != "active"
        or workspace.get("userWorkspaceKey") != user_workspace_key
    ):
        raise OperationConflict("工作区已归档或不存在，不能启动新任务")
    if database_path is None:
        return
    try:
        _, registered_database_path = resolve_workspace_storage_path(
            ROOT,
            DB_PATH,
            workspace_key,
            expected_user_workspace_key=user_workspace_key,
        )
    except ValueError as error:
        raise OperationConflict("工作区数据库已删除或不可用，不能启动新任务") from error
    if registered_database_path.resolve() != database_path.resolve():
        raise OperationConflict("工作区数据库路径已变更，不能复用旧 WebAgent 服务实例")


@contextmanager
def web_agent_workspace_operation_lifecycle(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
):
    with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
        assert_web_agent_scope_active(
            user_workspace_key,
            workspace_key,
            database_path,
        )
        yield


@contextmanager
def serialized_workspace_web_agent_lifecycle(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
):
    """Acquire every workspace write boundary in the canonical order.

    The workspace operation lifecycle must always precede the per-user and
    per-workspace WebAgent locks.  Import terminal payload refreshes share this
    boundary with background refreshes so DuckDB metadata upserts cannot race,
    while active import control-plane polling stays entirely outside it.
    """

    resolved_database_path = database_path.resolve()
    with web_agent_workspace_operation_lifecycle(
        resolved_database_path,
        user_workspace_key,
        workspace_key,
    ):
        with web_agent_lifecycle_stack(
            [(resolved_database_path, user_workspace_key, workspace_key)],
            user_workspace_key=user_workspace_key,
        ):
            assert_web_agent_scope_active(
                user_workspace_key,
                workspace_key,
                resolved_database_path,
            )
            yield


class WebAgentWorkspaceScheduler(OperationScheduler):
    def __init__(
        self,
        *,
        lifecycle_lock: threading.RLock,
        user_workspace_key: str,
        workspace_key: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._lifecycle_lock = lifecycle_lock
        self._user_workspace_key = user_workspace_key
        self._workspace_key = workspace_key

    def _assert_scope_active(self) -> None:
        assert_web_agent_scope_active(self._user_workspace_key, self._workspace_key)

    def submit(self, *args: Any, **kwargs: Any) -> tuple[dict[str, Any], bool]:
        with web_agent_workspace_operation_lifecycle(
            self.durable_store.database_path,
            self._user_workspace_key,
            self._workspace_key,
        ):
            with self._lifecycle_lock:
                return super().submit(*args, **kwargs)

    def dispatch(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        with web_agent_workspace_operation_lifecycle(
            self.durable_store.database_path,
            self._user_workspace_key,
            self._workspace_key,
        ):
            with self._lifecycle_lock:
                return super().dispatch(*args, **kwargs)

    def _cancel_context(self, context: Any) -> dict[str, Any]:
        if isinstance(context, WebAgentRunOperationContext):
            return context.request_workflow_cancel()
        return super()._cancel_context(context)


def require_duckdb_workspace_descriptor(
    descriptor: WorkspaceStorageDescriptor,
    *,
    operation: str,
) -> WorkspaceStorageDescriptor:
    if descriptor.engine != "duckdb":
        raise StorageEngineError(
            f"{operation}仅支持 DuckDB 业务工作区；当前注册引擎为 {descriptor.engine}",
            engine=descriptor.engine,
            details={
                "userWorkspaceKey": descriptor.user_workspace_key,
                "workspaceKey": descriptor.workspace_key,
            },
        )
    return descriptor


def active_storage_descriptor() -> WorkspaceStorageDescriptor:
    descriptor = ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.get()
    if descriptor is None:
        _, store = resolve_workspace_store(
            ROOT,
            DB_PATH,
            DEFAULT_WORKSPACE_KEY,
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
        )
        descriptor = store.descriptor
    return require_duckdb_workspace_descriptor(descriptor, operation="正常业务运行")


def active_db_path() -> Path:
    return active_storage_descriptor().database_path


def active_workspace_key() -> str:
    return ACTIVE_WORKSPACE_KEY.get() or DEFAULT_WORKSPACE_KEY


def active_user_workspace_key() -> str:
    return ACTIVE_USER_WORKSPACE_KEY.get() or DEFAULT_USER_WORKSPACE_KEY


def active_settings_state() -> dict[str, Any]:
    return load_workspace_settings_state(
        ROOT,
        DB_PATH,
        active_user_workspace_key(),
        active_workspace_key(),
    )


def web_agent_operation_context_digest(
    database_path: Path,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> str:
    resolved_user_workspace_key = user_workspace_key or active_user_workspace_key()
    resolved_workspace_key = workspace_key or active_workspace_key()
    settings, receipt = load_web_agent_operation_context(
        ROOT,
        DB_PATH,
        user_workspace_key=resolved_user_workspace_key,
        workspace_key=resolved_workspace_key,
    )
    return build_web_agent_operation_context_digest(
        database_path,
        settings=settings,
        web_agent_context_receipt=receipt,
    )


def build_payload(connection: sqlite3.Connection) -> dict:
    ensure_web_agent_tables(connection)
    payload, _ = _assemble_dashboard_payload(connection)
    return payload


def _assemble_dashboard_payload(connection: sqlite3.Connection) -> tuple[dict, tuple[str, ...]]:
    settings = active_settings_state()
    scope = WebAgentDomainPackScope(
        active_user_workspace_key(),
        active_workspace_key(),
    )
    registry = list_web_agent_domain_pack_catalog(scope=scope)
    with activate_configured_web_agent_context(
        str(settings["effective"]["domainEnhancementPackKey"]),
        user_workspace_key=scope.user_workspace_key,
        workspace_key=scope.workspace_key,
    ):
        payload = build_database_payload(connection)
    # Keep the kind and bounded examples used by field pickers and recommendations.
    # Full historical charts and advice are fetched only for the requested field.
    for profiles in payload.get("fieldProfiles", {}).values():
        for profile in profiles:
            analysis = profile.pop("analysis", None)
            if isinstance(analysis, dict) and analysis.get("kind") in ("number", "time", "identifier", "category", "text"):
                profile["analysisKind"] = analysis["kind"]
            profile.pop("sourceFingerprint", None)
    annotate_template_targets(connection, payload["config"])
    for relation in payload["config"]["relationships"]:
        relation["relationshipRevision"] = relationship_revision(connection, relation)
    if ACTIVE_WORKSPACE_INFO.get():
        payload["workspace"] = active_workspace_info()
    payload["config"]["preferences"] = settings["effective"]
    payload["config"]["preferenceSettings"] = settings
    payload["config"]["domainEnhancementPacks"] = registry["packs"]
    payload["config"]["domainEnhancementPackDiagnostics"] = registry["diagnostics"]
    payload["config"]["referenceSources"] = build_reference_sources(
        connection,
        bool(settings["effective"].get("talentPluginEnabled", True)),
    )
    annotate_view_targets(connection, payload)
    cleanup_expired_import_runtime(
        connection,
        ROOT,
        active_user_workspace_key(),
        active_workspace_key(),
    )
    durable_jobs = list_import_runtime_jobs_for_summary(
        connection,
        active_user_workspace_key(),
        active_workspace_key(),
        limit=100,
    )
    for durable_job in durable_jobs:
        durable_subject = import_job_subject(durable_job)
        if import_job_needs_worker(durable_job) and durable_subject is not None:
            schedule_persistent_import_job(
                active_db_path(),
                active_user_workspace_key(),
                active_workspace_key(),
                str(durable_job["jobKey"]),
                durable_subject[0],
                durable_subject[1],
                str(durable_job.get("source") or "frontend"),
            )
    legacy_jobs = payload["config"].get("importJobs") if isinstance(payload["config"].get("importJobs"), list) else []
    payload["config"]["importJobs"] = list_import_job_summaries(
        connection,
        ROOT,
        active_user_workspace_key(),
        active_workspace_key(),
        legacy_jobs=legacy_jobs,
        durable_jobs=durable_jobs,
        limit=100,
    )
    payload["chartCapabilities"] = load_chart_capabilities()
    return payload, tuple(str(job["jobKey"]) for job in durable_jobs) if len(durable_jobs) == 100 else ()


def read_dashboard_payload() -> dict:
    with closing(open_connection(close_on_context_exit=False)) as connection:
        # DuckDB schema upgrades must finish before opening the request transaction.
        ensure_web_agent_tables(connection)
        with connection:
            payload, recovery_exclusions = _assemble_dashboard_payload(connection)
    if recovery_exclusions:
        _schedule_import_recovery(active_db_path(), active_user_workspace_key(), active_workspace_key(), recovery_exclusions)
    payload["workspace"] = active_workspace_info()
    return payload


def ensure_web_agent_tables(connection: sqlite3.Connection) -> None:
    ensure_web_agent_run_tables(connection)
    ensure_web_agent_session_table(connection)
    ensure_business_knowledge_table(connection)


def validate_web_agent_task_membership(
    task_spec: TaskSpec,
    *,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> None:
    if (
        task_spec.scope.user_workspace_key != user_workspace_key
        or task_spec.scope.workspace_key != workspace_key
    ):
        raise OperationNotFound(f"未找到当前工作区内的操作：{task_spec.operation_key}")
    actor = str(task_spec.scope.actor or "").strip()
    role = str(task_spec.scope.role or "").strip().lower()
    if not actor or role not in {"owner", "editor", "viewer"}:
        raise OperationValidationError("WebAgent 任务缺少有效的成员身份")
    try:
        current_role = user_workspace_member_role(project_root, user_workspace_key, actor)
    except (OSError, ValueError, sqlite3.Error) as error:
        raise OperationValidationError("WebAgent 任务的成员身份已失效") from error
    if current_role != role:
        raise OperationValidationError("WebAgent 任务的成员身份或角色已经变化")


def web_agent_scheduler(
    database_path: Path,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
    *,
    context_receipt: WebAgentContextReceipt | None = None,
) -> OperationScheduler:
    resolved_path = database_path.resolve()
    resolved_user_workspace_key = user_workspace_key or active_user_workspace_key()
    resolved_workspace_key = workspace_key or active_workspace_key()
    lifecycle_lock = web_agent_lifecycle_lock(
        resolved_path,
        resolved_user_workspace_key,
        resolved_workspace_key,
    )
    with lifecycle_lock:
        assert_web_agent_scope_active(
            resolved_user_workspace_key,
            resolved_workspace_key,
            resolved_path,
        )
        if context_receipt is None:
            _, context_receipt = load_web_agent_operation_context(
                ROOT,
                DB_PATH,
                user_workspace_key=resolved_user_workspace_key,
                workspace_key=resolved_workspace_key,
            )
        elif context_receipt["scope"] != {
            "userWorkspaceKey": resolved_user_workspace_key,
            "workspaceKey": resolved_workspace_key,
        }:
            raise OperationValidationError("WebAgent 上下文回执与工作区作用域不一致")
        identity = (
            str(resolved_path),
            resolved_user_workspace_key,
            resolved_workspace_key,
            context_receipt["contextDigest"],
        )
        with WEB_AGENT_SCHEDULER_LOCK:
            scheduler = WEB_AGENT_SCHEDULERS.get(identity)
            if scheduler is not None:
                return scheduler
            current_workspace_info = ACTIVE_WORKSPACE_INFO.get()
            if not isinstance(current_workspace_info, dict):
                current_workspace_info = {}
            registered_workspace, registered_store = resolve_workspace_store(
                ROOT,
                DB_PATH,
                resolved_workspace_key,
                expected_user_workspace_key=resolved_user_workspace_key,
            )
            if registered_store.database_path.resolve() != resolved_path:
                raise OperationConflict("工作区数据库路径已变更，不能创建 WebAgent Backend")
            workspace_info = {
                **current_workspace_info,
                **registered_workspace,
                "userWorkspaceKey": resolved_user_workspace_key,
                "key": resolved_workspace_key,
            }
            trusted_context = {
                "databasePath": str(resolved_path),
                "userWorkspaceKey": resolved_user_workspace_key,
                "workspaceKey": resolved_workspace_key,
                "workspaceInfo": workspace_info,
                "webAgentContextReceipt": context_receipt,
            }
            context_digest_provider = lambda _task_spec: web_agent_operation_context_digest(
                resolved_path,
                resolved_user_workspace_key,
                resolved_workspace_key,
            )

            def validate_web_agent_task(task_spec: TaskSpec) -> None:
                validate_web_agent_task_membership(
                    task_spec,
                    project_root=ROOT,
                    user_workspace_key=resolved_user_workspace_key,
                    workspace_key=resolved_workspace_key,
                )

            require_duckdb_workspace_descriptor(
                registered_store.descriptor,
                operation="WebAgent Scheduler",
            )
            backend_policy = "thread"
            backend = ThreadBackend(
                max_workers=2,
                trusted_context=trusted_context,
                context_digest_provider=context_digest_provider,
                task_validator=validate_web_agent_task,
            )
            scheduler = WebAgentWorkspaceScheduler(
                lifecycle_lock=lifecycle_lock,
                user_workspace_key=resolved_user_workspace_key,
                workspace_key=resolved_workspace_key,
                durable_store=WebAgentRunStore(
                    resolved_path,
                    resolved_user_workspace_key,
                    resolved_workspace_key,
                    write_lifecycle=lambda: web_agent_workspace_operation_lifecycle(
                        resolved_path,
                        resolved_user_workspace_key,
                        resolved_workspace_key,
                    ),
                ),
                handler_registry=build_operation_handler_registry(),
                backends={backend_policy: backend},
            )
            WEB_AGENT_SCHEDULERS[identity] = scheduler
            return scheduler


def cancel_web_agent_operation(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    operation_key: str,
    *,
    actor: str,
    role: str,
) -> dict[str, Any]:
    current_scheduler = web_agent_scheduler(database_path, user_workspace_key, workspace_key)
    scope = web_agent_scope(database_path, user_workspace_key, workspace_key)
    with WEB_AGENT_SCHEDULER_LOCK:
        schedulers = tuple(
            scheduler
            for identity, scheduler in WEB_AGENT_SCHEDULERS.items()
            if identity[:3] == scope
        )
    try:
        return current_scheduler.cancel(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor=actor,
            role=role,
            peer_schedulers=schedulers,
        )
    except OperationNotFound as error:
        raise OperationNotFound(f"未找到当前工作区内的操作：{operation_key}") from error


def shutdown_web_agent_schedulers(wait: bool = True) -> None:
    with WEB_AGENT_SCHEDULER_LOCK:
        scheduler_identities: dict[OperationScheduler, list[tuple[str, str, str, str]]] = {}
        for identity, scheduler in WEB_AGENT_SCHEDULERS.items():
            scheduler_identities.setdefault(scheduler, []).append(identity)
    succeeded: list[OperationScheduler] = []
    failures: list[Exception] = []
    for scheduler in scheduler_identities:
        try:
            scheduler.shutdown(wait=wait)
            succeeded.append(scheduler)
        except Exception as error:
            failures.append(error)
    with WEB_AGENT_SCHEDULER_LOCK:
        for scheduler in succeeded:
            for identity in scheduler_identities[scheduler]:
                if WEB_AGENT_SCHEDULERS.get(identity) is scheduler:
                    WEB_AGENT_SCHEDULERS.pop(identity, None)
    with WEB_AGENT_INITIALIZE_LOCK:
        with WEB_AGENT_SCHEDULER_LOCK:
            active_scopes = {identity[:3] for identity in WEB_AGENT_SCHEDULERS}
            WEB_AGENT_INITIALIZED_SCOPES.intersection_update(active_scopes)
    if failures:
        messages = "; ".join(str(error) for error in failures)
        raise WebAgentShutdownError(f"WebAgent 服务关闭不完整：{messages}") from failures[0]


def shutdown_web_agent_schedulers_for_workspace(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    wait: bool = True,
) -> int:
    resolved_path = str(database_path.resolve())
    scope = (resolved_path, user_workspace_key, workspace_key)
    lifecycle_lock = web_agent_lifecycle_lock(database_path, user_workspace_key, workspace_key)
    scheduler_identities: dict[OperationScheduler, list[tuple[str, str, str, str]]] = {}
    prepared: list[OperationScheduler] = []
    failures: list[Exception] = []
    with lifecycle_lock:
        with WEB_AGENT_SCHEDULER_LOCK:
            identities = [identity for identity in WEB_AGENT_SCHEDULERS if identity[:3] == scope]
            for identity in identities:
                scheduler_identities.setdefault(WEB_AGENT_SCHEDULERS[identity], []).append(identity)
        for scheduler in scheduler_identities:
            try:
                # Closing a ThreadBackend with wait=True while holding this
                # lifecycle lock can deadlock with a worker that has started
                # but is waiting to enter the same workspace.  First stop new
                # submissions and cooperatively cancel queued/running work.
                scheduler.shutdown(wait=False)
                prepared.append(scheduler)
            except Exception as error:
                failures.append(error)

    succeeded: list[OperationScheduler] = []
    for scheduler in prepared:
        if not wait:
            succeeded.append(scheduler)
            continue
        try:
            # The lifecycle lock is intentionally released while joining.
            # Canceled workers can now leave their lock wait and reach a
            # terminal state without racing the subsequent workspace delete.
            scheduler.shutdown(wait=True)
            succeeded.append(scheduler)
        except Exception as error:
            failures.append(error)

    with lifecycle_lock:
        with WEB_AGENT_INITIALIZE_LOCK:
            with WEB_AGENT_SCHEDULER_LOCK:
                for scheduler in succeeded:
                    for identity in scheduler_identities[scheduler]:
                        if WEB_AGENT_SCHEDULERS.get(identity) is scheduler:
                            WEB_AGENT_SCHEDULERS.pop(identity, None)
                if not any(identity[:3] == scope for identity in WEB_AGENT_SCHEDULERS):
                    WEB_AGENT_INITIALIZED_SCOPES.discard(scope)
        if failures:
            messages = "; ".join(str(error) for error in failures)
            raise WebAgentShutdownError(
                f"工作区 {workspace_key} 的 WebAgent 服务关闭不完整：{messages}"
            ) from failures[0]
        return len(succeeded)


def registered_web_agent_targets(
    user_workspace_key: str,
    workspace_key: str | None = None,
) -> list[tuple[Path, str, str]]:
    registry = load_workspace_registry(ROOT, DB_PATH)
    targets: list[tuple[Path, str, str]] = []
    workspace_root = (ROOT / WORKSPACES_DIRECTORY_NAME).resolve()
    default_database_path = DB_PATH.resolve()
    for workspace in registry.get("workspaces", []):
        if not isinstance(workspace, dict) or workspace.get("userWorkspaceKey") != user_workspace_key:
            continue
        key = str(workspace.get("key") or "").strip().lower()
        if not WORKSPACE_KEY_PATTERN.fullmatch(key):
            display_key = key or "<空>"
            raise ValueError(f"工作区注册表损坏：工作区键格式错误（{display_key}）")
        raw_database_value = str(workspace.get("databasePath") or "").strip()
        if not raw_database_value:
            raise ValueError(f"工作区注册表损坏：{key} 缺少数据库路径")
        try:
            raw_database_path = Path(raw_database_value)
            database_path = (
                raw_database_path
                if raw_database_path.is_absolute()
                else ROOT.resolve() / raw_database_path
            ).resolve()
        except (OSError, RuntimeError, ValueError) as error:
            raise ValueError(f"工作区注册表损坏：{key} 的数据库路径无效") from error
        if database_path != default_database_path and workspace_root not in database_path.parents:
            raise ValueError(f"工作区注册表损坏：{key} 的数据库路径越界")
        if workspace_key and key != workspace_key:
            continue
        if database_path.exists():
            try:
                _, database_path = resolve_workspace_storage_path(
                    ROOT,
                    DB_PATH,
                    key,
                    allow_archived=True,
                    expected_user_workspace_key=user_workspace_key,
                )
            except ValueError as error:
                raise ValueError(f"工作区注册表损坏：{key} 无法解析（{error}）") from error
        targets.append((database_path, user_workspace_key, key))
    return targets


def web_agent_lifecycle_stack(
    targets: list[tuple[Path, str, str]],
    *,
    user_workspace_key: str | None = None,
) -> ExitStack:
    stack = ExitStack()
    unique_targets = {
        web_agent_scope(database_path, user_workspace_key, workspace_key): (
            database_path,
            user_workspace_key,
            workspace_key,
        )
        for database_path, user_workspace_key, workspace_key in targets
    }
    try:
        if user_workspace_key is not None:
            stack.enter_context(web_agent_user_workspace_lifecycle_lock(user_workspace_key))
        for scope in sorted(unique_targets):
            database_path, user_workspace_key, workspace_key = unique_targets[scope]
            stack.enter_context(
                web_agent_lifecycle_lock(database_path, user_workspace_key, workspace_key)
            )
    except Exception:
        stack.close()
        raise
    return stack


def shutdown_web_agent_targets(
    targets: list[tuple[Path, str, str]],
    *,
    wait: bool = True,
) -> int:
    stopped = 0
    failures: list[Exception] = []
    for database_path, user_workspace_key, workspace_key in targets:
        try:
            stopped += shutdown_web_agent_schedulers_for_workspace(
                database_path,
                user_workspace_key,
                workspace_key,
                wait=wait,
            )
        except Exception as error:
            failures.append(error)
    if failures:
        messages = "; ".join(str(error) for error in failures)
        raise WebAgentShutdownError(f"WebAgent 服务关闭不完整：{messages}") from failures[0]
    return stopped


def require_web_agent_shutdown(targets: list[tuple[Path, str, str]]) -> None:
    try:
        shutdown_web_agent_targets(targets)
    except WebAgentShutdownError as error:
        raise WorkspaceMutationRepairRequired(
            "WebAgent 服务关闭不完整；请使用相同 requestKey 重试"
        ) from error


@contextmanager
def web_agent_archive_publication(user_workspace_key: str, workspace_key: str | None = None):
    with workspace_archive_publication(ROOT, DB_PATH, user_workspace_key, workspace_key) as publication:
        publication.hold_guard(web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key))
        yield publication


def web_agent_targets_lifecycle(
    targets: list[tuple[Path, str, str]],
    user_workspace_key: str,
    publication: WorkspaceArchivePublication | None,
):
    if publication is None:
        return web_agent_lifecycle_stack(targets, user_workspace_key=user_workspace_key)
    publication.hold_guard(web_agent_lifecycle_stack(targets))
    return nullcontext()


def publish_archive_and_shutdown_web_agent(
    publication: WorkspaceArchivePublication,
    targets: list[tuple[Path, str, str]],
    **mutation_context: Any,
) -> dict[str, Any]:
    return publication.archive(
        after_mutation=lambda _result: require_web_agent_shutdown(targets),
        **mutation_context,
    )


def execute_cli_workspace_lifecycle_request(request: dict[str, Any]) -> dict[str, Any]:
    """Execute one durable CLIAgent lifecycle request inside the service owner."""

    action = str(request.get("action") or "").strip().lower()
    request_key = str(request.get("requestKey") or "").strip()
    user_workspace_key = str(request.get("userWorkspaceKey") or "").strip().lower()
    workspace_key = str(request.get("workspaceKey") or "").strip().lower()
    payload = request.get("payload") if isinstance(request.get("payload"), dict) else {}
    if request.get("actor") != "local-owner" or request.get("role") != "owner":
        raise ValueError("CLI 生命周期请求缺少已认证的本机 owner 身份")

    mutation_context = {
        "request_key": request_key,
        "actor": "local-owner",
        "role": "owner",
        "source": "cli",
    }
    if action in {"archive-user-workspace", "restore-user-workspace"}:
        lifecycle = (
            web_agent_archive_publication(user_workspace_key)
            if action == "archive-user-workspace"
            else user_workspace_operation_lifecycle(ROOT, DB_PATH, user_workspace_key)
        )
        with lifecycle as publication:
            find_user_workspace(ROOT, DB_PATH, user_workspace_key)
            targets = registered_web_agent_targets(user_workspace_key)
            with web_agent_targets_lifecycle(targets, user_workspace_key, publication):
                if publication is not None:
                    user_workspace = publish_archive_and_shutdown_web_agent(publication, targets, **mutation_context)
                else:
                    user_workspace = set_user_workspace_status(
                        ROOT,
                        DB_PATH,
                        user_workspace_key,
                        "active",
                        **mutation_context,
                    )
        return {
            "userWorkspace": user_workspace,
            "userWorkspaces": list_user_workspaces(ROOT, DB_PATH, include_archived=True),
            "requestKey": request_key,
            "executionOwner": "web-service",
        }

    if action == "create-workspace":
        source_key = str(payload.get("sourceWorkspaceKey") or workspace_key).strip().lower()
        with user_workspace_operation_lifecycle(ROOT, DB_PATH, user_workspace_key):
            with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                workspace = create_registered_workspace(
                    ROOT,
                    DB_PATH,
                    str(payload.get("name") or ""),
                    mode=str(payload.get("mode") or "clone"),
                    source_workspace_key=source_key,
                    user_workspace_key=user_workspace_key,
                    **mutation_context,
                )
        return {
            "workspace": workspace,
            "workspaces": list_workspaces(ROOT, DB_PATH, user_workspace_key),
            "requestKey": request_key,
            "executionOwner": "web-service",
        }

    workspace = next(
        (
            item for item in list_workspaces(ROOT, DB_PATH, user_workspace_key)
            if item.get("key") == workspace_key
        ),
        None,
    )
    if workspace is None and isinstance(payload.get("workspace"), dict):
        workspace = dict(payload["workspace"])
    if workspace is None:
        raise ValueError(f"工作区不存在：{workspace_key}")
    if workspace.get("userWorkspaceKey") != user_workspace_key:
        raise ValueError("该工作区不属于当前用户工作区")

    archiving = action == "archive-workspace"
    targets = None if archiving else registered_web_agent_targets(user_workspace_key, workspace_key)
    recovery_snapshot: dict[str, Any] | None = None
    lifecycle = (
        web_agent_archive_publication(user_workspace_key, workspace_key)
        if archiving
        else workspace_dangerous_operation_lifecycle(ROOT, user_workspace_key, workspace_key)
    )
    with lifecycle as publication:
        if targets is None:
            targets = registered_web_agent_targets(user_workspace_key, workspace_key)
        with web_agent_targets_lifecycle(targets, user_workspace_key, publication):
            if publication is not None:
                updated = publish_archive_and_shutdown_web_agent(publication, targets, **mutation_context)
            elif action == "delete-workspace":
                confirmation_name = require_workspace_delete_confirmation(
                    payload.get("confirmationName"),
                    str(workspace.get("name") or ""),
                )
                snapshot_request_key = derived_snapshot_request_key(request_key, "before-workspace-delete")
                recovery_snapshot = find_ready_workspace_snapshot_for_request(
                    ROOT,
                    DB_PATH,
                    user_workspace_key,
                    workspace_key,
                    snapshot_request_key,
                    "before-workspace-delete",
                )
                if recovery_snapshot is None:
                    if not any(
                        item.get("key") == workspace_key
                        for item in list_workspaces(ROOT, DB_PATH, user_workspace_key)
                    ):
                        raise WorkspaceSnapshotError("永久删除重放缺少可信恢复点")
                    recovery_snapshot = create_workspace_snapshot(
                        ROOT,
                        DB_PATH,
                        user_workspace_key,
                        workspace_key,
                        label=f"永久删除沙盒前 · {workspace.get('name') or workspace_key}",
                        reason="before-workspace-delete",
                        request_key=snapshot_request_key,
                        actor="local-owner",
                        role="owner",
                        source="cli",
                    )
                if recovery_snapshot.get("status") != "ready":
                    raise WorkspaceSnapshotError("永久删除前恢复点尚未进入可信 ready 状态")
                updated = delete_registered_workspace(
                    ROOT,
                    DB_PATH,
                    workspace_key,
                    expected_user_workspace_key=user_workspace_key,
                    before_mutation=lambda: require_web_agent_shutdown(targets),
                    recovery_snapshot=recovery_snapshot,
                    confirmation_name=confirmation_name,
                    **mutation_context,
                )
            elif action == "restore-workspace":
                updated = set_workspace_status(
                    ROOT,
                    DB_PATH,
                    workspace_key,
                    "active",
                    expected_user_workspace_key=user_workspace_key,
                    **mutation_context,
                )
            else:
                raise ValueError(f"不支持的 CLI 工作区生命周期动作：{action}")
    return {
        "workspace": updated,
        "workspaces": list_workspaces(ROOT, DB_PATH, user_workspace_key),
        **({"recoverySnapshot": public_workspace_snapshot(recovery_snapshot)} if recovery_snapshot else {}),
        "requestKey": request_key,
        "executionOwner": "web-service",
    }


def run_cli_workspace_lifecycle_worker(stop_event: threading.Event) -> None:
    queue_database = credential_database_path(ROOT)
    last_observed_mtime: object = object()
    next_forced_poll = 0.0
    while not stop_event.is_set():
        now = time.monotonic()
        try:
            current_mtime = queue_database.stat().st_mtime_ns
        except FileNotFoundError:
            current_mtime = None
        if current_mtime == last_observed_mtime and now < next_forced_poll:
            stop_event.wait(min(0.1, max(0.0, next_forced_poll - now)))
            continue
        last_observed_mtime = current_mtime
        next_forced_poll = now + 5.0
        try:
            request = claim_cli_workspace_lifecycle_request(ROOT)
        except Exception as error:
            print(f"CLI 工作区生命周期队列读取失败：{error}")
            next_forced_poll = time.monotonic() + 0.25
            stop_event.wait(0.25)
            continue
        if request is None:
            stop_event.wait(0.1)
            continue
        terminal_status = "succeeded"
        result: dict[str, Any] | None = None
        error_payload: dict[str, Any] | None = None
        try:
            result = execute_cli_workspace_lifecycle_request(request)
        except (WorkspaceMutationPendingRepair, WorkspaceMutationRepairRequired) as error:
            terminal_status = "pending_repair"
            error_payload = {"code": error.code, "message": str(error)}
        except Exception as error:
            terminal_status = "failed"
            error_payload = {
                "code": str(getattr(error, "code", "CLI_WORKSPACE_LIFECYCLE_FAILED")),
                "message": str(error),
            }
        try:
            finalize_cli_workspace_lifecycle_request(
                ROOT,
                str(request["requestKey"]),
                status=terminal_status,
                result=result,
                error=error_payload,
            )
        except Exception as error:
            print(
                "CLI 工作区生命周期终态持久化失败；"
                f"请求将保持 running 并在下一轮重放：{request.get('requestKey')}（{error}）"
            )
            next_forced_poll = time.monotonic() + 0.25
            stop_event.wait(0.25)


def initialize_web_agent_service(
    database_path: Path,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> list[dict[str, Any]]:
    resolved_database_path = database_path.resolve()
    resolved_user_workspace_key = user_workspace_key or active_user_workspace_key()
    resolved_workspace_key = workspace_key or active_workspace_key()
    identity = (
        str(resolved_database_path),
        resolved_user_workspace_key,
        resolved_workspace_key,
    )
    with web_agent_workspace_operation_lifecycle(
        resolved_database_path,
        resolved_user_workspace_key,
        resolved_workspace_key,
    ):
        with web_agent_lifecycle_stack(
            [(resolved_database_path, resolved_user_workspace_key, resolved_workspace_key)],
            user_workspace_key=resolved_user_workspace_key,
        ):
            assert_web_agent_scope_active(
                resolved_user_workspace_key,
                resolved_workspace_key,
                resolved_database_path,
            )
            with WEB_AGENT_INITIALIZE_LOCK:
                if identity in WEB_AGENT_INITIALIZED_SCOPES:
                    return []
            assert_web_agent_scope_active(
                resolved_user_workspace_key,
                resolved_workspace_key,
                resolved_database_path,
            )
            with agent_run_connection_scope(resolved_database_path) as connection:
                ensure_web_agent_tables(connection)
                connection.commit()
            assert_web_agent_scope_active(
                resolved_user_workspace_key,
                resolved_workspace_key,
                resolved_database_path,
            )
            recovered = web_agent_scheduler(
                resolved_database_path,
                resolved_user_workspace_key,
                resolved_workspace_key,
            ).recover()
            with WEB_AGENT_INITIALIZE_LOCK:
                WEB_AGENT_INITIALIZED_SCOPES.add(identity)
            return recovered


def initialize_registered_web_agent_services() -> dict[str, Any]:
    registry = load_workspace_registry(ROOT, DB_PATH)
    initialized = 0
    recovered = 0
    failures: list[dict[str, str]] = []
    for workspace in registry.get("workspaces", []):
        if not isinstance(workspace, dict) or workspace.get("status") != "active":
            continue
        workspace_key = str(workspace.get("key") or "")
        user_workspace_key = str(workspace.get("userWorkspaceKey") or "")
        try:
            _, database_path = resolve_workspace_storage_path(
                ROOT,
                DB_PATH,
                workspace_key,
                expected_user_workspace_key=user_workspace_key,
            )
            recovered_runs = initialize_web_agent_service(database_path, user_workspace_key, workspace_key)
            EQUIVALENCE_IDLE.register((user_workspace_key, workspace_key), recovery=True)
            initialized += 1
            recovered += len(recovered_runs)
        except Exception as error:
            failures.append({"workspaceKey": workspace_key, "error": str(error)[:240]})
    return {"initialized": initialized, "recovered": recovered, "failures": failures}


def issue_user_workspace_session(user_workspace_key: str, member_key: str = "local-owner", role: str = "owner") -> str:
    token = secrets.token_urlsafe(32)
    with USER_WORKSPACE_SESSION_LOCK:
        USER_WORKSPACE_SESSIONS[token] = (user_workspace_key, time.monotonic() + USER_WORKSPACE_SESSION_TTL_SECONDS, member_key, role)
    return token


def active_user_workspace_session(
    user_workspace_key: str,
    token: str,
) -> tuple[str, float, str, str] | None:
    if not token:
        return None
    now = time.monotonic()
    with USER_WORKSPACE_SESSION_LOCK:
        stale = [key for key, session in USER_WORKSPACE_SESSIONS.items() if session[1] <= now]
        for key in stale:
            USER_WORKSPACE_SESSIONS.pop(key, None)
        session = USER_WORKSPACE_SESSIONS.get(token)
        if not session or session[0] != user_workspace_key or session[1] <= now:
            return None
        return session


def validate_user_workspace_session(user_workspace_key: str, token: str) -> bool:
    return active_user_workspace_session(user_workspace_key, token) is not None


def user_workspace_session_recovery_identity(
    user_workspace_key: str,
    token: str,
) -> tuple[str, str] | None:
    """Read the unexpired session tuple without consulting deleted member rows.

    Callers must additionally bind this identity to a strictly matched durable
    purge intent; this helper alone never authorizes a normal workspace request.
    """
    session = active_user_workspace_session(user_workspace_key, token)
    if session is None:
        return None
    member_key = str(session[2] or "").strip().lower()
    role = str(session[3] or "").strip().lower()
    if not WORKSPACE_KEY_PATTERN.fullmatch(member_key) or role not in {"owner", "editor", "viewer"}:
        return None
    return member_key, role


def user_workspace_session_identity(user_workspace_key: str, token: str) -> tuple[str, str] | None:
    session_identity = user_workspace_session_recovery_identity(user_workspace_key, token)
    if session_identity is None:
        return None
    member_key, session_role = session_identity
    try:
        current_role = user_workspace_member_role(ROOT, user_workspace_key, member_key)
    except ValueError:
        with USER_WORKSPACE_SESSION_LOCK:
            USER_WORKSPACE_SESSIONS.pop(token, None)
        return None
    if current_role != session_role:
        with USER_WORKSPACE_SESSION_LOCK:
            current = USER_WORKSPACE_SESSIONS.get(token)
            if current:
                USER_WORKSPACE_SESSIONS[token] = (current[0], current[1], current[2], current_role)
    return member_key, current_role


def revoke_user_workspace_sessions(user_workspace_key: str) -> None:
    with USER_WORKSPACE_SESSION_LOCK:
        stale = [key for key, session in USER_WORKSPACE_SESSIONS.items() if session[0] == user_workspace_key]
        for key in stale:
            USER_WORKSPACE_SESSIONS.pop(key, None)


def revoke_user_workspace_member_sessions(user_workspace_key: str, member_key: str) -> None:
    with USER_WORKSPACE_SESSION_LOCK:
        stale = [
            key for key, session in USER_WORKSPACE_SESSIONS.items()
            if session[0] == user_workspace_key and session[2] == member_key
        ]
        for key in stale:
            USER_WORKSPACE_SESSIONS.pop(key, None)


def active_workspace_info() -> dict[str, Any]:
    workspace = ACTIVE_WORKSPACE_INFO.get()
    if workspace is not None:
        return workspace
    try:
        workspace, _ = resolve_workspace_storage_path(ROOT, DB_PATH, DEFAULT_WORKSPACE_KEY)
        return workspace
    except ValueError:
        return {
            "key": DEFAULT_WORKSPACE_KEY,
            "name": "本地用户工作区",
            "type": "main",
            "status": "active",
            "databasePath": DB_PATH.name,
        }


WORKSPACE_SNAPSHOT_REASON_LABELS = {
    "manual": "手动恢复点",
    "before-import-replace": "替换整表前",
    "before-source-delete": "删除数据源前",
    "before-talent-source-cleanup": "清理达人来源表前",
    "before-config-apply": "应用配置前",
    "before-connector-replace": "连接器替换整表前",
    "before-workspace-delete": "永久删除沙盒前",
}


def derived_snapshot_request_key(request_key: str, reason: str) -> str:
    return automatic_snapshot_request_key(str(request_key).strip(), reason)


def public_workspace_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    scope = snapshot.get("scope") if isinstance(snapshot.get("scope"), dict) else {}
    created_by = snapshot.get("createdBy") if isinstance(snapshot.get("createdBy"), dict) else {}
    database = snapshot.get("database") if isinstance(snapshot.get("database"), dict) else {}
    reason = str(snapshot.get("reason") or "manual")
    return {
        "snapshotKey": str(snapshot.get("snapshotKey") or ""),
        "status": str(snapshot.get("status") or "invalid"),
        "label": str(snapshot.get("label") or WORKSPACE_SNAPSHOT_REASON_LABELS.get(reason) or "恢复点"),
        "reason": reason,
        "origin": "manual" if reason == "manual" else "automatic",
        "sourceWorkspaceKey": str(scope.get("workspaceKey") or ""),
        "sourceWorkspaceName": str(scope.get("workspaceName") or scope.get("workspaceKey") or "未知沙盒"),
        "userWorkspaceKey": str(scope.get("userWorkspaceKey") or ""),
        "createdAt": str(snapshot.get("createdAt") or ""),
        "createdBy": str(created_by.get("actor") or "system"),
        "createdRole": str(created_by.get("role") or "system"),
        "createdSource": str(created_by.get("source") or "system"),
        "sizeBytes": int(snapshot.get("sizeBytes") or database.get("sizeBytes") or 0),
        "sha256": str(snapshot.get("sha256") or database.get("sha256") or ""),
        "manifestSha256": str(snapshot.get("manifestSha256") or ""),
        "requestKey": str(snapshot.get("requestKey") or ""),
        "error": str(snapshot.get("error") or ""),
    }


def reconcile_dashboard_analysis_rows(
    connection: sqlite3.Connection,
    rows: list[tuple[Any, ...]],
    *,
    require_success: bool = False,
) -> list[tuple[Any, ...]]:
    reconciled_rows: list[tuple[Any, ...]] = []
    for row in rows:
        values = list(row)
        config = decode_json_object_or_empty(values[5])
        definition = config.get("analysisDefinition") if isinstance(config.get("analysisDefinition"), dict) else {}
        if not definition:
            config.pop("analysisReceipt", None)
            config.pop("analysisReceiptKey", None)
            values[5] = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
            reconciled_rows.append(tuple(values))
            continue
        widget = {
            **config,
            "id": str(values[1] or ""),
            "title": str(values[2] or ""),
            "type": str(values[3] or ""),
            "tableKey": str(values[4] or ""),
        }
        result = reconcile_analysis_widget(connection, str(values[4] or ""), widget)
        if require_success and result.get("status") != "passed":
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_ANALYSIS_RECONCILIATION_FAILED",
                str(result.get("reason") or "AI 组件未通过服务端数值对账"),
            )
        reconciliation = {
            key: result.get(key)
            for key in ("status", "expected", "actual", "difference", "reason")
            if key in result
        }
        receipt_key = "receipt_" + hashlib.sha256(
            (
                f"{str(values[0] or '')}|{str(values[1] or '')}|"
                f"{str(definition.get('definitionDigest') or build_definition_digest(definition))}"
            ).encode("utf-8")
        ).hexdigest()[:16]
        next_receipt = build_analysis_receipt(
            definition,
            status="executed",
            assets=[{"type": "dashboard-widget", "key": str(values[1] or ""), "dashboardKey": str(values[0] or "")}],
            row_counts=result.get("rowCounts") if isinstance(result.get("rowCounts"), dict) else {},
            reconciliation=reconciliation,
            error=str(result.get("reason") or "") if result.get("status") == "failed" else "",
            receipt_key=receipt_key,
            origin=SERVER_ANALYSIS_RECEIPT_ORIGIN,
        )
        config["analysisReceipt"] = next_receipt
        config["analysisReceiptKey"] = next_receipt["receiptKey"]
        values[5] = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
        reconciled_rows.append(tuple(values))
    return reconciled_rows


def _file_cache_fingerprint(path: Path) -> tuple[int, int]:
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return 0, 0


def database_cache_fingerprint() -> DatabaseFingerprint:
    database_path = active_db_path()
    return _file_cache_fingerprint(database_path), _file_cache_fingerprint(Path(f"{database_path}.wal"))


def invalidate_table_query_cache(*table_keys: str) -> int:
    scope = (active_user_workspace_key(), active_workspace_key())
    # A calculated field may reference another table in the same workspace.
    FIELD_CHECK_CACHE.invalidate(scope, ())
    return TABLE_QUERY_CACHE.invalidate(scope, table_keys)


def refresh_committed_workspace_payload(
    payload: dict[str, Any] | Callable[[], dict[str, Any]],
    *,
    action_label: str,
    table_keys: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Refresh a committed payload, with optional assembly after cache invalidation."""
    warnings = []
    if table_keys:
        try:
            invalidate_table_query_cache(*table_keys)
        except Exception as error:
            warnings.append(f"{action_label}已提交，但查询缓存刷新失败：{error}")
    response = payload() if callable(payload) else payload
    try:
        write_payload_files(response)
    except Exception as error:
        warnings.append(f"{action_label}已提交，但运行时载荷文件刷新失败：{error}")
    if warnings:
        response["warnings"] = [*response.get("warnings", []), *warnings]
    return response


DASHBOARD_DIR = ROOT / "dashboard"
DOUYIN_AUTH_KEY = "douyin_auth"
DOUYIN_SYNC_DELAY_SECONDS = max(3.0, float(os.environ.get("DOUYIN_SYNC_DELAY_SECONDS", "8.0") or "8.0"))
TALENT_SYNC_CONFLICT_TTL_SECONDS = 300.0
TALENT_SYNC_CONFLICT_TABLE = "达人同步冲突状态"
DOUYIN_BRIDGE_PORT = 18765
DOUYIN_BRIDGE_PROCESS: subprocess.Popen | None = None
DOUYIN_BRIDGE_PROCESS_SCOPE: str | None = None
DOUYIN_BRIDGE_LOCK = threading.RLock()
DOUYIN_BRIDGE_TOKENS: dict[str, str] = {}
JUSHUITAN_CONFIG_PATH = ROOT / "tmp" / "jushuitan" / "export.config.json"
JUSHUITAN_RUN_DIR = ROOT / "tmp" / "jushuitan" / "runs"
JUSHUITAN_SCRIPT_PATH = ROOT / "scripts" / "jushuitan_export_automation.mjs"
JUSHUITAN_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
JUSHUITAN_CONTINUE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")
JUSHUITAN_RUN_STATE_FILE = "run-state.json"
JUSHUITAN_CONTINUE_TOKEN_PREFIX = "continue-token-"
JUSHUITAN_RPA_PROCESSES: dict[tuple[str, str, str], subprocess.Popen] = {}
JUSHUITAN_CONTINUE_LOCK = threading.RLock()
CODEX_NODE_RUNTIME_PATH = Path.home() / ".cache" / "codex-runtimes" / "codex-primary-runtime" / "dependencies" / "node"
NODE_EXE_CANDIDATES = [
    Path(r"C:\Program Files\nodejs\node.exe"),
    CODEX_NODE_RUNTIME_PATH / "bin" / "node.exe",
]
NODE_EXE = Path(os.environ["CODEX_NODE_EXE"]) if os.environ.get("CODEX_NODE_EXE") else next(
    (candidate for candidate in NODE_EXE_CANDIDATES if candidate.exists()),
    NODE_EXE_CANDIDATES[-1],
)
PLAYWRIGHT_PACKAGE_CANDIDATES = [
    CODEX_NODE_RUNTIME_PATH / "node_modules" / ".pnpm" / "playwright@1.61.1" / "node_modules" / "playwright",
    CODEX_NODE_RUNTIME_PATH / "node_modules" / "playwright",
    CODEX_NODE_RUNTIME_PATH / "node_modules" / ".pnpm" / "playwright@1.60.0" / "node_modules" / "playwright",
]
PLAYWRIGHT_PACKAGE = Path(os.environ["CODEX_PLAYWRIGHT_PACKAGE"]) if os.environ.get("CODEX_PLAYWRIGHT_PACKAGE") else next(
    (candidate for candidate in PLAYWRIGHT_PACKAGE_CANDIDATES if candidate.exists()),
    PLAYWRIGHT_PACKAGE_CANDIDATES[-1],
)
CHROME_EXE_CANDIDATES = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
]


def read_json_file(path: Path, fallback: Any = None) -> Any:
    try:
        if not path.exists():
            return fallback
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return fallback


def write_json_file(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def safe_relative_path(path: Path | str) -> str:
    try:
        resolved = Path(path).resolve()
        return str(resolved.relative_to(ROOT.resolve())).replace("\\", "/")
    except Exception:
        return str(path).replace("\\", "/")


def sanitize_run_id(value: str) -> str:
    text = str(value or "")
    if not JUSHUITAN_RUN_ID_PATTERN.fullmatch(text):
        raise ValueError("聚水潭 runId 格式错误")
    return text


class JushuitanRpaStateError(ValueError):
    code = "JUSHUITAN_RPA_STATE_INVALID"
    http_status = 409


def normalize_jushuitan_scope_key(value: str, label: str) -> str:
    text = str(value or "")
    if not WORKSPACE_KEY_PATTERN.fullmatch(text):
        raise JushuitanRpaStateError(f"{label}格式错误")
    return text


def jushuitan_scope(
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> tuple[str, str]:
    return (
        normalize_jushuitan_scope_key(
            user_workspace_key if user_workspace_key is not None else active_user_workspace_key(),
            "用户工作区键",
        ),
        normalize_jushuitan_scope_key(
            workspace_key if workspace_key is not None else active_workspace_key(),
            "沙盒工作区键",
        ),
    )


def jushuitan_process_key(
    run_id: str,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> tuple[str, str, str]:
    scoped_user_key, scoped_workspace_key = jushuitan_scope(user_workspace_key, workspace_key)
    return scoped_user_key, scoped_workspace_key, sanitize_run_id(run_id)


def _jushuitan_directory_identity(metadata: os.stat_result) -> tuple[int, int]:
    identity = int(metadata.st_dev), int(metadata.st_ino)
    if identity[1] == 0:
        raise TrustedPathError("聚水潭安全目录缺少可验证身份")
    return identity


def _assert_jushuitan_directory_metadata(path: Path, metadata: os.stat_result) -> None:
    reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
    file_attributes = int(getattr(metadata, "st_file_attributes", 0))
    if not stat.S_ISDIR(metadata.st_mode) or (reparse_flag and file_attributes & reparse_flag):
        raise TrustedPathError(f"聚水潭安全路径不是可信目录：{path}")


@contextmanager
def trusted_jushuitan_directory(
    components: list[str],
    *,
    create: bool,
):
    root_path = Path(os.path.abspath(ROOT))
    run_root = Path(os.path.abspath(JUSHUITAN_RUN_DIR))
    try:
        run_root_parts = list(run_root.relative_to(root_path).parts)
    except ValueError as error:
        raise TrustedPathError("聚水潭运行目录不属于项目根目录") from error
    try:
        root_metadata = root_path.lstat()
    except OSError as error:
        raise TrustedPathError("聚水潭项目根目录不可用") from error
    _assert_jushuitan_directory_metadata(root_path, root_metadata)
    with ExitStack() as stack:
        current = stack.enter_context(TrustedDirectory(
            root_path,
            expected_identity=_jushuitan_directory_identity(root_metadata),
            trusted_anchor=root_path,
        ))
        for raw_component in [*run_root_parts, *components]:
            component = str(raw_component or "")
            if (
                not component
                or component in {".", ".."}
                or Path(component).name != component
                or "/" in component
                or "\\" in component
                or ":" in component
            ):
                raise TrustedPathError("聚水潭安全目录子项格式错误")
            child_path = current.path / component
            try:
                child_metadata = child_path.lstat()
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    child = current.create_directory(component)
                except FileExistsError:
                    child_metadata = child_path.lstat()
                    _assert_jushuitan_directory_metadata(child_path, child_metadata)
                    child = TrustedDirectory(
                        child_path,
                        expected_identity=_jushuitan_directory_identity(child_metadata),
                        trusted_anchor=root_path,
                    )
            else:
                _assert_jushuitan_directory_metadata(child_path, child_metadata)
                child = TrustedDirectory(
                    child_path,
                    expected_identity=_jushuitan_directory_identity(child_metadata),
                    trusted_anchor=root_path,
                )
            current = stack.enter_context(child)
        yield current


@contextmanager
def trusted_jushuitan_manual_directory(
    run_id: str,
    *,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
    create: bool = False,
):
    scoped_user_key, scoped_workspace_key = jushuitan_scope(user_workspace_key, workspace_key)
    safe_run_id = sanitize_run_id(run_id)
    with trusted_jushuitan_directory(
        [scoped_user_key, scoped_workspace_key, safe_run_id, "manual"],
        create=create,
    ) as directory:
        yield directory


def read_trusted_jushuitan_json(directory: TrustedDirectory, name: str) -> dict[str, Any]:
    descriptor = directory.open_file(name)
    try:
        metadata = os.fstat(descriptor)
        if metadata.st_size > 64 * 1024:
            raise JushuitanRpaStateError("聚水潭人工步骤状态文件过大")
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            descriptor = -1
            payload = json.load(handle)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise JushuitanRpaStateError("聚水潭人工步骤状态文件无效") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if not isinstance(payload, dict):
        raise JushuitanRpaStateError("聚水潭人工步骤状态文件无效")
    return payload


def create_trusted_jushuitan_json(
    directory: TrustedDirectory,
    name: str,
    payload: Mapping[str, Any],
) -> None:
    data = (json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    descriptor = directory.create_file(name)
    try:
        offset = 0
        while offset < len(data):
            written = os.write(descriptor, data[offset:])
            if written <= 0:
                raise OSError("聚水潭人工步骤回执写入不完整")
            offset += written
        os.fsync(descriptor)
    except BaseException:
        directory.discard_file(descriptor, name)
        descriptor = -1
        raise
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def initialize_jushuitan_run_state(
    run_id: str,
    *,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> dict[str, Any]:
    scoped_user_key, scoped_workspace_key = jushuitan_scope(user_workspace_key, workspace_key)
    safe_run_id = sanitize_run_id(run_id)
    state = {
        "schemaVersion": 1,
        "kind": "jushuitan-rpa-run",
        "userWorkspaceKey": scoped_user_key,
        "workspaceKey": scoped_workspace_key,
        "runId": safe_run_id,
        "continuationSecret": secrets.token_hex(32),
        "createdAt": datetime.now().isoformat(timespec="seconds"),
    }
    with trusted_jushuitan_manual_directory(
        safe_run_id,
        user_workspace_key=scoped_user_key,
        workspace_key=scoped_workspace_key,
        create=True,
    ) as directory:
        if JUSHUITAN_RUN_STATE_FILE in directory.list_names():
            raise JushuitanRpaStateError("聚水潭 runId 已存在，请使用新的 runId")
        try:
            create_trusted_jushuitan_json(directory, JUSHUITAN_RUN_STATE_FILE, state)
        except (FileExistsError, TrustedPathError) as error:
            if JUSHUITAN_RUN_STATE_FILE in directory.list_names():
                raise JushuitanRpaStateError("聚水潭 runId 已存在，请使用新的 runId") from error
            raise
    return state


def load_jushuitan_run_state(
    directory: TrustedDirectory,
    run_id: str,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    try:
        state = read_trusted_jushuitan_json(directory, JUSHUITAN_RUN_STATE_FILE)
    except FileNotFoundError as error:
        raise JushuitanRpaStateError("聚水潭任务缺少可信继续状态，请重新启动任务") from error
    expected = {
        "schemaVersion": 1,
        "kind": "jushuitan-rpa-run",
        "userWorkspaceKey": user_workspace_key,
        "workspaceKey": workspace_key,
        "runId": run_id,
    }
    if any(state.get(key) != value for key, value in expected.items()):
        raise JushuitanRpaStateError("聚水潭任务继续状态与当前工作区不匹配")
    secret = str(state.get("continuationSecret") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", secret):
        raise JushuitanRpaStateError("聚水潭任务继续状态无效")
    return state


def jushuitan_worker_token(
    status_payload: Mapping[str, Any],
    run_id: str,
    *,
    token_field: str = "token",
) -> tuple[str, int]:
    step_index = status_payload.get("stepIndex")
    if isinstance(step_index, bool) or not isinstance(step_index, int) or not 1 <= step_index <= 999999:
        raise JushuitanRpaStateError("聚水潭人工步骤序号无效")
    worker_token = str(status_payload.get(token_field) or "")
    expected_pattern = re.compile(rf"^{re.escape(run_id)}-{step_index}-[0-9]{{13}}$")
    if not expected_pattern.fullmatch(worker_token):
        raise JushuitanRpaStateError("聚水潭人工步骤内部凭据无效")
    return worker_token, step_index


def build_jushuitan_continue_token(
    state: Mapping[str, Any],
    worker_token: str,
) -> str:
    message = "\0".join((
        "abcd-jushuitan-continue-v1",
        str(state["userWorkspaceKey"]),
        str(state["workspaceKey"]),
        str(state["runId"]),
        worker_token,
    )).encode("utf-8")
    digest = hmac.new(
        bytes.fromhex(str(state["continuationSecret"])),
        message,
        hashlib.sha256,
    ).digest()
    token = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    if not JUSHUITAN_CONTINUE_TOKEN_PATTERN.fullmatch(token):
        raise JushuitanRpaStateError("聚水潭人工继续凭据签发失败")
    return token


def ensure_jushuitan_continue_token_receipt(
    directory: TrustedDirectory,
    state: Mapping[str, Any],
    worker_token: str,
    step_index: int,
) -> str:
    token = build_jushuitan_continue_token(state, worker_token)
    name = f"{JUSHUITAN_CONTINUE_TOKEN_PREFIX}{token}.json"
    expected = {
        "schemaVersion": 1,
        "kind": "jushuitan-rpa-continuation-token",
        "userWorkspaceKey": state["userWorkspaceKey"],
        "workspaceKey": state["workspaceKey"],
        "runId": state["runId"],
        "token": token,
        "workerToken": worker_token,
        "stepIndex": step_index,
    }
    if name in directory.list_names():
        receipt = read_trusted_jushuitan_json(directory, name)
        if any(receipt.get(key) != value for key, value in expected.items()):
            raise JushuitanRpaStateError("聚水潭人工继续凭据回执冲突")
        return token
    try:
        create_trusted_jushuitan_json(
            directory,
            name,
            {**expected, "issuedAt": datetime.now().isoformat(timespec="seconds")},
        )
    except (FileExistsError, TrustedPathError):
        if name not in directory.list_names():
            raise
        receipt = read_trusted_jushuitan_json(directory, name)
        if any(receipt.get(key) != value for key, value in expected.items()):
            raise JushuitanRpaStateError("聚水潭人工继续凭据回执冲突")
    return token


def jushuitan_run_paths(
    run_id: str,
    *,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> dict[str, Path]:
    scoped_user_key, scoped_workspace_key = jushuitan_scope(user_workspace_key, workspace_key)
    safe_id = sanitize_run_id(run_id)
    run_dir = JUSHUITAN_RUN_DIR / scoped_user_key / scoped_workspace_key / safe_id
    manual_dir = run_dir / "manual"
    return {
        "run": run_dir,
        "manual": manual_dir,
        "status": manual_dir / "status.json",
        "stdout": run_dir / "stdout.log",
        "stderr": run_dir / "stderr.log",
    }


def list_jushuitan_runs(limit: int = 8) -> list[dict]:
    scoped_user_key, scoped_workspace_key = jushuitan_scope()
    try:
        with trusted_jushuitan_directory(
            [scoped_user_key, scoped_workspace_key],
            create=False,
        ) as scope_directory:
            run_names = scope_directory.list_names()
    except (FileNotFoundError, TrustedPathError):
        return []
    result: list[dict[str, Any]] = []
    for run_id in run_names:
        if not JUSHUITAN_RUN_ID_PATTERN.fullmatch(run_id):
            continue
        try:
            with trusted_jushuitan_manual_directory(
                run_id,
                user_workspace_key=scoped_user_key,
                workspace_key=scoped_workspace_key,
            ) as manual_directory:
                status = read_trusted_jushuitan_json(manual_directory, "status.json")
        except (FileNotFoundError, JushuitanRpaStateError, TrustedPathError):
            continue
        result.append({
            "runId": run_id,
            "status": jushuitan_public_status_value(status.get("status")),
        })
    result.sort(key=lambda item: str(item.get("runId") or ""), reverse=True)
    return result[:max(1, min(int(limit), 100))]


def jushuitan_public_status_value(value: object) -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in {
        "starting",
        "running",
        "waiting_manual",
        "completed",
        "failed",
    } else "unknown"


def public_jushuitan_manual_status(
    run_id: str,
    status_payload: Mapping[str, Any],
    *,
    user_workspace_key: str,
    workspace_key: str,
    include_continue_token: bool = False,
) -> dict[str, Any]:
    if status_payload.get("runId") != run_id:
        raise JushuitanRpaStateError("聚水潭人工步骤与请求 runId 不匹配")
    public_status: dict[str, Any] = {
        "runId": run_id,
        "status": jushuitan_public_status_value(status_payload.get("status")),
    }
    raw_step_index = status_payload.get("stepIndex")
    if (
        isinstance(raw_step_index, int)
        and not isinstance(raw_step_index, bool)
        and raw_step_index >= 0
    ):
        public_status["stepIndex"] = raw_step_index
    if public_status["status"] != "waiting_manual" or not include_continue_token:
        return public_status
    worker_token, step_index = jushuitan_worker_token(status_payload, run_id)
    with JUSHUITAN_CONTINUE_LOCK:
        with trusted_jushuitan_manual_directory(
            run_id,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        ) as directory:
            state = load_jushuitan_run_state(
                directory,
                run_id,
                user_workspace_key,
                workspace_key,
            )
            public_status["token"] = ensure_jushuitan_continue_token_receipt(
                directory,
                state,
                worker_token,
                step_index,
            )
    return public_status


def collect_jushuitan_status(
    run_id: str = "",
    *,
    include_continue_token: bool = False,
) -> dict:
    scoped_user_key, scoped_workspace_key = jushuitan_scope()
    runs = list_jushuitan_runs()
    requested_run_id = sanitize_run_id(run_id) if run_id else ""
    known_run_ids = {str(item.get("runId") or "") for item in runs}
    selected_run_id = (
        requested_run_id
        if requested_run_id in known_run_ids
        else (str(runs[0]["runId"]) if not requested_run_id and runs else "")
    )
    process_key = (
        jushuitan_process_key(selected_run_id, scoped_user_key, scoped_workspace_key)
        if selected_run_id
        else None
    )
    process = JUSHUITAN_RPA_PROCESSES.get(process_key) if process_key else None
    running = bool(process and process.poll() is None)
    exit_code = process.poll() if process else None
    if process_key and process and exit_code is not None:
        JUSHUITAN_RPA_PROCESSES.pop(process_key, None)
    status_payload: dict = {}
    if selected_run_id:
        try:
            with trusted_jushuitan_manual_directory(
                selected_run_id,
                user_workspace_key=scoped_user_key,
                workspace_key=scoped_workspace_key,
            ) as manual_directory:
                status_payload = read_trusted_jushuitan_json(manual_directory, "status.json")
        except FileNotFoundError:
            status_payload = {}
        if status_payload:
            status_payload = public_jushuitan_manual_status(
                selected_run_id,
                status_payload,
                user_workspace_key=scoped_user_key,
                workspace_key=scoped_workspace_key,
                include_continue_token=include_continue_token,
            )
    return {
        "configured": False,
        "scopedConfigAvailable": False,
        "configurationBlocked": True,
        "configurationCode": "JUSHUITAN_SCOPED_CONFIG_REQUIRED",
        "nodeAvailable": NODE_EXE.exists(),
        "playwrightAvailable": PLAYWRIGHT_PACKAGE.exists(),
        "scriptAvailable": JUSHUITAN_SCRIPT_PATH.exists(),
        "activeRunId": selected_run_id,
        "running": running,
        "exitCode": exit_code,
        "status": status_payload,
        "runs": runs,
    }


def normalize_jushuitan_continue_token(value: Any) -> str:
    token = str(value or "")
    if not JUSHUITAN_CONTINUE_TOKEN_PATTERN.fullmatch(token):
        raise ValueError("聚水潭人工继续 token 格式错误")
    return token


def continue_jushuitan_manual_step(
    run_id: str,
    token: str,
    *,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> bool:
    safe_run_id = sanitize_run_id(run_id)
    safe_token = normalize_jushuitan_continue_token(token)
    scoped_user_key, scoped_workspace_key = jushuitan_scope(user_workspace_key, workspace_key)
    with JUSHUITAN_CONTINUE_LOCK:
        try:
            directory_context = trusted_jushuitan_manual_directory(
                safe_run_id,
                user_workspace_key=scoped_user_key,
                workspace_key=scoped_workspace_key,
            )
            with directory_context as directory:
                state = load_jushuitan_run_state(
                    directory,
                    safe_run_id,
                    scoped_user_key,
                    scoped_workspace_key,
                )
                token_receipt_name = f"{JUSHUITAN_CONTINUE_TOKEN_PREFIX}{safe_token}.json"
                try:
                    token_receipt = read_trusted_jushuitan_json(directory, token_receipt_name)
                except FileNotFoundError as error:
                    raise JushuitanRpaStateError("聚水潭人工继续凭据未知、已失效或不属于当前工作区") from error
                worker_token, step_index = jushuitan_worker_token(
                    token_receipt,
                    safe_run_id,
                    token_field="workerToken",
                )
                expected_token = build_jushuitan_continue_token(state, worker_token)
                expected_receipt = {
                    "schemaVersion": 1,
                    "kind": "jushuitan-rpa-continuation-token",
                    "userWorkspaceKey": scoped_user_key,
                    "workspaceKey": scoped_workspace_key,
                    "runId": safe_run_id,
                    "token": safe_token,
                    "workerToken": worker_token,
                    "stepIndex": step_index,
                }
                if not hmac.compare_digest(safe_token, expected_token):
                    raise JushuitanRpaStateError("聚水潭人工继续凭据签名无效")
                if any(token_receipt.get(key) != value for key, value in expected_receipt.items()):
                    raise JushuitanRpaStateError("聚水潭人工继续凭据绑定无效")
                signal_name = f"continue-{worker_token}.json"
                expected_signal = {
                    "schemaVersion": 1,
                    "kind": "jushuitan-rpa-continuation",
                    "userWorkspaceKey": scoped_user_key,
                    "workspaceKey": scoped_workspace_key,
                    "runId": safe_run_id,
                    "token": safe_token,
                    "workerToken": worker_token,
                    "stepIndex": step_index,
                }
                if signal_name in directory.list_names():
                    existing_signal = read_trusted_jushuitan_json(directory, signal_name)
                    if any(existing_signal.get(key) != value for key, value in expected_signal.items()):
                        raise JushuitanRpaStateError("聚水潭人工继续信号与可信回执冲突")
                    return True
                try:
                    current_status = read_trusted_jushuitan_json(directory, "status.json")
                except (FileNotFoundError, TrustedPathError) as error:
                    raise JushuitanRpaStateError("聚水潭任务当前不在可继续的人工步骤") from error
                current_matches = (
                    current_status.get("status") == "waiting_manual"
                    and current_status.get("runId") == safe_run_id
                )
                if current_matches:
                    current_worker_token, current_step_index = jushuitan_worker_token(
                        current_status,
                        safe_run_id,
                    )
                    current_matches = (
                        hmac.compare_digest(current_worker_token, worker_token)
                        and current_step_index == step_index
                    )
                if not current_matches:
                    raise JushuitanRpaStateError("聚水潭人工继续凭据已失效")
                try:
                    create_trusted_jushuitan_json(
                        directory,
                        signal_name,
                        {
                            **expected_signal,
                            "continuedAt": datetime.now().isoformat(timespec="seconds"),
                        },
                    )
                except (FileExistsError, TrustedPathError):
                    if signal_name not in directory.list_names():
                        raise
                    existing_signal = read_trusted_jushuitan_json(directory, signal_name)
                    if any(existing_signal.get(key) != value for key, value in expected_signal.items()):
                        raise JushuitanRpaStateError("聚水潭人工继续信号与可信回执冲突")
                    return True
                return False
        except (FileNotFoundError, TrustedPathError) as error:
            raise JushuitanRpaStateError("聚水潭人工继续凭据未知、已失效或不属于当前工作区") from error


def open_connection(
    *,
    read_only: bool = False,
    purpose: str = "query",
    close_on_context_exit: bool = True,
) -> WorkspaceDatabaseConnection:
    return connect_workspace_database(
        active_storage_descriptor(),
        read_only=read_only,
        purpose=purpose,
        project_root=ROOT,
        close_on_context_exit=close_on_context_exit,
    )


def open_import_control_connection(
    *,
    read_only: bool = False,
    purpose: str = "import-control",
) -> WorkspaceDatabaseConnection:
    """Open an import connection across a bounded Windows DuckDB handoff.

    Every physical DuckDB connection uses the canonical workspace config.  The
    retry is deliberately limited to Windows-style ``Cannot open file`` handoff
    failures; configuration mismatches and all other errors remain immediate.
    """
    for attempt in range(51):
        try:
            return open_connection(read_only=read_only, purpose=purpose)
        except Exception as error:
            if "Cannot open file" not in str(error) or attempt >= 50:
                raise
            time.sleep(0.01)
    raise RuntimeError("无法打开导入任务控制连接")


@contextmanager
def first_import_batch_transaction() -> Iterator[tuple[WorkspaceDatabaseConnection, str, str]]:
    user_key, workspace_key = active_user_workspace_key(), active_workspace_key()
    with (
        workspace_operation_lifecycle(ROOT, user_key, workspace_key),
        open_import_control_connection() as connection,
    ):
        yield connection, user_key, workspace_key
        connection.commit()


def write_system_event_safely(
    event_type: str,
    status: str,
    *,
    started_at: float,
    object_type: str = "",
    object_key: str = "",
    details: dict[str, Any] | None = None,
    renew_query: TableQueryCacheKey | None = None,
) -> None:
    """System-event telemetry must never turn a successful product request into a failure."""
    before = None
    try:
        before = database_cache_fingerprint()
    except OSError:
        pass
    try:
        with open_connection() as connection:
            record_system_event(
                connection,
                event_type,
                status,
                duration_ms=(time.perf_counter() - started_at) * 1000,
                object_type=object_type,
                object_key=object_key,
                details=details,
            )
            connection.commit()
        if before is not None:
            # Query POST routes hold the workspace lifecycle through this diagnostics-only write.
            TABLE_QUERY_CACHE.refresh_after_telemetry(
                (active_user_workspace_key(), active_workspace_key()), before, database_cache_fingerprint(),
                renew=renew_query,
            )
    except Exception:
        return


def import_job_subject(job: dict[str, Any]) -> tuple[str, str] | None:
    actor = str(job.get("actor") or "").strip()
    role = str(job.get("role") or "").strip().lower()
    return (actor, role) if actor and role else None


def import_job_operation_receipt(job: dict[str, Any]) -> dict[str, Any] | None:
    operation_key = str(job.get("operationKey") or "")
    subject = import_job_subject(job)
    if not operation_key or subject is None:
        return None
    try:
        return OPERATION_REGISTRY.get(
            str(job.get("userWorkspaceKey") or ""),
            str(job.get("workspaceKey") or ""),
            operation_key,
            actor=subject[0],
            role=subject[1],
        )
    except OperationNotFound:
        return None


def begin_import_control_transaction(connection: WorkspaceDatabaseConnection) -> None:
    """Start the shortest DuckDB atomic job-control transaction."""

    if connection.in_transaction:
        return
    if connection.engine != "duckdb":
        raise StorageEngineError(
            "导入任务控制只支持 DuckDB 业务工作区",
            engine=connection.engine,
        )
    connection.execute("BEGIN TRANSACTION")


def settle_abandoned_import_cancel(
    job_key: str,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    """Converge a persisted cancel after a process lost its live operation."""

    with open_import_control_connection() as connection:
        begin_import_control_transaction(connection)
        latest = get_import_job(
            connection,
            job_key,
            user_workspace_key,
            workspace_key,
            ensure_tables=False,
        )
        operation_receipt = import_job_operation_receipt(latest)
        if import_cancel_needs_settlement(latest, operation_receipt):
            mark_import_job_canceled(connection, job_key, user_workspace_key, workspace_key)
        connection.commit()
        return get_import_job(
            connection,
            job_key,
            user_workspace_key,
            workspace_key,
            ensure_tables=False,
        )


def _ensure_import_operation(
    connection: sqlite3.Connection,
    job: dict[str, Any],
    *,
    force_new: bool = False,
) -> OperationContext:
    subject = import_job_subject(job)
    if subject is None:
        raise ImportRuntimeConflict("导入任务缺少可信操作者或角色，已拒绝启动")
    user_workspace_key, workspace_key = str(job["userWorkspaceKey"]), str(job["workspaceKey"])
    operation_key = str(job.get("operationKey") or "")
    if operation_key and not force_new:
        try:
            existing = OPERATION_REGISTRY.context(
                user_workspace_key,
                workspace_key,
                operation_key,
                actor=subject[0],
                role=subject[1],
            )
            if existing.public().get("status") in {"queued", "running", "canceling"}:
                return existing
        except OperationNotFound:
            pass
    operation_key = f"importop_{uuid.uuid4().hex}"
    operation = OPERATION_REGISTRY.begin(
        operation_key,
        user_workspace_key,
        workspace_key,
        "import",
        timeout_seconds=IMPORT_TIMEOUT_SECONDS,
        actor=subject[0],
        role=subject[1],
    )
    update_import_job(
        connection,
        str(job["jobKey"]),
        user_workspace_key,
        workspace_key,
        operation_key=operation_key,
        worker_instance=PROCESS_INSTANCE_KEY,
    )
    job["operationKey"] = operation_key
    job["workerInstance"] = PROCESS_INSTANCE_KEY
    return operation


def _import_job_error_payload(error: Exception) -> dict[str, Any]:
    details = getattr(error, "details", None)
    return {
        "code": str(getattr(error, "code", "IMPORT_JOB_FAILED")),
        "message": str(error) or "导入失败",
        "retryable": isinstance(
            error,
            (OperationTimedOut, sqlite3.OperationalError, StorageEngineError, WorkspaceDatabaseContractError),
        ),
        "details": dict(details) if isinstance(details, dict) else {},
    }


def _persistent_import_store(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
):
    workspace, store = resolve_workspace_store(
        ROOT,
        DB_PATH,
        workspace_key,
        expected_user_workspace_key=user_workspace_key,
    )
    if store.database_path.resolve() != Path(database_path).resolve():
        raise OperationConflict("导入任务的工作区存储路径已变化，请重新发起导入")
    if str(workspace.get("status") or "active") != "active":
        raise OperationConflict("导入任务所属工作区已归档")
    require_duckdb_workspace_descriptor(store.descriptor, operation="持久化导入任务")
    return store


def _persist_import_job_failure(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
    error: Exception,
    operation: OperationContext | None,
) -> None:
    canceled = isinstance(error, OperationCanceled)
    try:
        store = _persistent_import_store(database_path, user_workspace_key, workspace_key)
        with workspace_database(
            store.descriptor,
            purpose="import-failure",
            project_root=ROOT,
        ) as connection:
            current = get_import_job(connection, job_key, user_workspace_key, workspace_key)
            if operation is None and current.get("operationKey"):
                subject = import_job_subject(current)
                try:
                    operation = (
                        OPERATION_REGISTRY.context(
                            user_workspace_key,
                            workspace_key,
                            str(current["operationKey"]),
                            actor=subject[0],
                            role=subject[1],
                        )
                        if subject is not None
                        else None
                    )
                except OperationNotFound:
                    operation = None
            if current["status"] not in IMPORT_WORKER_STOP_STATUSES:
                update_import_job(
                    connection,
                    job_key,
                    user_workspace_key,
                    workspace_key,
                    status="canceled" if canceled else "failed",
                    stage="canceled" if canceled else "failed",
                    progress=100 if canceled else None,
                    message=str(error) or ("导入已取消" if canceled else "导入失败"),
                    error=_import_job_error_payload(error),
                    worker_instance=PROCESS_INSTANCE_KEY,
                )
            connection.commit()
    except Exception:
        pass
    if operation is not None:
        try:
            operation.fail(error)
        except OperationError:
            pass


def _run_import_postprocess(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
) -> None:
    with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
        store = _persistent_import_store(database_path, user_workspace_key, workspace_key)
        with workspace_database(
            store.descriptor,
            purpose="import-postprocess",
            project_root=ROOT,
        ) as connection:
            job = get_import_job(connection, job_key, user_workspace_key, workspace_key)
            result_payload = dict(job.get("result") or {})
            if job["status"] != "succeeded" or not import_result_has_pending_postprocess(result_payload):
                return
            import_result = dict(result_payload.get("importResult") or {})
            table_key = str(import_result.get("tableKey") or job.get("tableKey") or "")
            try:
                recommendations = build_post_import_recommendations(connection, table_key)
                relationship_receipts = auto_revalidate_relationships(
                    connection,
                    table_key,
                    str(import_result.get("jobKey") or ""),
                )
                completed_result = {
                    **result_payload,
                    "importResult": {**import_result, "postImportRecommendations": recommendations},
                    "relationshipValidationReceipts": relationship_receipts,
                    "postprocess": {"status": "completed", "updatedAt": datetime.now().isoformat(timespec="seconds")},
                }
                update_import_job(connection, job_key, user_workspace_key, workspace_key, result=completed_result)
                connection.commit()
            except Exception as error:
                if connection.in_transaction:
                    connection.rollback()
                warning = f"数据已导入，但派生建议或关系重验失败：{error}"
                warnings = [str(item) for item in result_payload.get("warnings") or []]
                if warning not in warnings:
                    warnings.append(warning)
                result_payload["warnings"] = warnings
                result_payload["postprocess"] = {
                    "status": "failed",
                    "updatedAt": datetime.now().isoformat(timespec="seconds"),
                    "error": {"code": "IMPORT_POSTPROCESS_FAILED", "message": str(error)},
                }
                update_import_job(connection, job_key, user_workspace_key, workspace_key, result=result_payload)
                connection.commit()


def _run_persistent_import_job(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
    actor: str,
    role: str,
    source: str,
    *,
    release_schedule: Callable[[], None],
) -> None:
    # ThreadPool workers may run different workspaces concurrently, but one
    # workspace has exactly one database/catalog writer.  This owner queue also
    # serializes intents sharing an upload staging table.  It is intentionally
    # independent of the workspace operation lifecycle so GET/cancel control
    # plane requests never wait behind parsing or staging.
    with import_workspace_owner_lock(
        database_path,
        user_workspace_key,
        workspace_key,
    ):
        _run_persistent_import_job_owned(
            database_path,
            user_workspace_key,
            workspace_key,
            job_key,
            actor,
            role,
            source,
            release_schedule=release_schedule,
        )


def _run_persistent_import_job_owned(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
    actor: str,
    role: str,
    source: str,
    *,
    release_schedule: Callable[[], None],
) -> None:
    operation: OperationContext | None = None
    worker_guard = ExitStack()
    try:
        with open_import_control_connection(
            read_only=True,
            purpose="import-worker-bootstrap",
        ) as bootstrap_connection:
            bootstrap_job = get_import_job(
                bootstrap_connection,
                job_key,
                user_workspace_key,
                workspace_key,
                ensure_tables=False,
            )
        will_commit_in_this_run = (
            bootstrap_job.get("status") == "committing"
            or bootstrap_job.get("execution") == "direct"
        )
        worker_guard.enter_context(
            workspace_dangerous_operation_lifecycle(ROOT, user_workspace_key, workspace_key)
            if will_commit_in_this_run and bootstrap_job.get("action") == "replace"
            else workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key)
        )

        # Staging and planning write the workspace catalog, so they share the
        # canonical workspace lifecycle with terminal payload refreshes and
        # cross-process writers.  Active GET/cancel are dedicated control-plane
        # routes outside this lock, so a large parse remains observable and
        # interruptible without allowing a terminal GET to race the next writer.
        # Replace jobs acquire the stronger user -> workspace guard before this
        # block so planning, recovery snapshot and commit keep one lock order.
        with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
            store = _persistent_import_store(database_path, user_workspace_key, workspace_key)
            planned_job: dict[str, Any] = {}
            planned_upload: dict[str, Any] = {}
            staging: dict[str, Any] = {}
            planned_in_current_lock = False

            # Parse and plan first, persist the reusable staging state, then close
            # the workspace connection.  DuckDB snapshots cannot safely open a
            # second physical connection while the import connection is alive.
            with open_import_control_connection(
                purpose="import-plan",
            ) as connection:
                job = get_import_job(connection, job_key, user_workspace_key, workspace_key)
                if job.get("cancelRequested"):
                    raise OperationCanceled("导入已取消")
                pending_postprocess = job["status"] == "succeeded" and import_result_has_pending_postprocess(job.get("result"))
                if pending_postprocess:
                    planned_job = dict(job)
                if job["status"] in IMPORT_WORKER_STOP_STATUSES:
                    if not pending_postprocess:
                        return
                if job["status"] != "succeeded":
                    assert_first_import_batch_job_allowed(connection, job)
                if planned_job:
                    connection.commit()
                else:
                    operation = _ensure_import_operation(
                        connection,
                        job,
                        force_new=interrupted_job(job),
                    )
                    update_import_job(
                        connection,
                        job_key,
                        user_workspace_key,
                        workspace_key,
                        worker_instance=PROCESS_INSTANCE_KEY,
                        message="正在准备导入",
                        stage="staging",
                        progress=2,
                    )
                    connection.commit()
                    operation.progress("staging", 2, "正在准备上传暂存")

                    upload = get_upload(
                        connection,
                        job["uploadToken"],
                        user_workspace_key,
                        workspace_key,
                        allow_expired=True,
                        project_root=ROOT,
                        ensure_tables=False,
                    )
                    staging = reusable_import_staging(
                        connection, upload, str(job["stagingTable"]), sealed=job["status"] == "committing",
                    )
                    if staging is None:
                        with verified_upload_staging_source(upload, project_root=ROOT) as (
                            staging_source,
                            verified_upload_digest,
                        ):
                            with operation.database_connection(connection):
                                staged = stage_uploaded_table(
                                    connection,
                                    str(job["stagingTable"]),
                                    str(upload["filename"]),
                                    staging_source,
                                    operation,
                                    import_engine=store.import_engine(),
                                    allowed_root=staging_source.parent,
                                )
                        staging = seal_import_staging(
                            connection, str(upload["uploadToken"]), user_workspace_key, workspace_key,
                            str(job["stagingTable"]), staged, verified_upload_digest,
                        )
                        connection.commit()

                    job = get_import_job(connection, job_key, user_workspace_key, workspace_key, ensure_tables=False)
                    if job["status"] != "committing":
                        operation.progress("planning", 45, "正在计算导入计划")
                        update_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            status="planning",
                            stage="planning",
                            progress=45,
                            message="正在计算导入计划",
                            worker_instance=PROCESS_INSTANCE_KEY,
                        )
                        connection.commit()
                        job = get_import_job(connection, job_key, user_workspace_key, workspace_key, ensure_tables=False)
                        preview, target_revision = build_staged_import_preview(
                            connection,
                            str(job["stagingTable"]),
                            str(upload["filename"]),
                            action=str(job["action"]),
                            target_table_key=str(job["tableKey"]),
                            unique_fields=list(job["uniqueFields"]),
                            conflict_rule=str(job["conflictRule"]),
                            compute_target_revision=job["execution"] == "preview",
                        )
                        plan_digest = calculate_plan_digest(
                            job,
                            preview,
                            target_revision,
                            str(staging.get("stagingDigest") or ""),
                        )
                        schema_confirmation_required = bool(
                            isinstance(preview.get("schemaChange"), dict)
                            and preview["schemaChange"].get("kind") == "replace-schema"
                            and preview["schemaChange"].get("confirmationRequired") is True
                        )
                        if job["execution"] == "preview" or schema_confirmation_required:
                            update_import_job(
                                connection,
                                job_key,
                                user_workspace_key,
                                workspace_key,
                                status="preview-ready",
                                stage="preview-ready",
                                progress=100,
                                message=(
                                    "替换整表字段发生变化，等待显式确认"
                                    if schema_confirmation_required
                                    else "预演完成，等待确认"
                                ),
                                preview=preview,
                                plan_digest=plan_digest,
                                target_revision=target_revision,
                                error={},
                                worker_instance=PROCESS_INSTANCE_KEY,
                            )
                            connection.commit()
                            operation.succeed(
                                {"jobKey": job_key, "planDigest": plan_digest, "preview": preview},
                                "导入预演完成",
                            )
                            return
                        planned_in_current_lock = True
                        update_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            status="committing",
                            stage="committing",
                            progress=55,
                            message="导入计划已确认，正在写入",
                            preview=preview,
                            plan_digest=plan_digest,
                            target_revision=target_revision,
                            error={},
                            worker_instance=PROCESS_INSTANCE_KEY,
                        )
                        connection.commit()
                        job = get_import_job(connection, job_key, user_workspace_key, workspace_key, ensure_tables=False)

                    planned_job = dict(job)
                    planned_upload = dict(upload)

            if planned_job.get("status") == "succeeded":
                _run_import_postprocess(database_path, user_workspace_key, workspace_key, job_key)
                return

            if operation is None:
                raise ImportRuntimeConflict("导入任务缺少活动操作上下文")

            recovery_snapshot = None
            if planned_job["action"] == "replace":
                operation.progress("snapshot", 58, "正在创建替换前恢复点")
                recovery_snapshot = create_workspace_snapshot(
                    ROOT,
                    DB_PATH,
                    user_workspace_key,
                    workspace_key,
                    label=f"替换整表前 · {planned_upload['filename']}",
                    reason="before-import-replace",
                    request_key=derived_snapshot_request_key(str(planned_job["requestKey"]), "before-import-replace"),
                    actor=actor,
                    role=role,
                    source=source,
                )

            # Reopen only after the snapshot adapter has closed its own DuckDB
            # connection, then revalidate every plan boundary inside the lock.
            with open_import_control_connection(
                purpose="import-commit",
            ) as connection:
                job = get_import_job(connection, job_key, user_workspace_key, workspace_key)
                upload = get_upload(
                    connection,
                    str(job["uploadToken"]),
                    user_workspace_key,
                    workspace_key,
                    allow_expired=True,
                    project_root=ROOT,
                    ensure_tables=False,
                )
                operation.check_canceled()
                if job.get("cancelRequested"):
                    raise OperationCanceled("导入已取消")
                if job["status"] != "committing":
                    raise ImportRuntimeConflict("导入任务状态已变化，未执行写入", {"status": job["status"]})
                assert_first_import_batch_job_allowed(connection, job)
                assert_import_job_replace_schema_confirmed(job)
                if str(job["planDigest"]) != str(planned_job["planDigest"]):
                    raise ImportRuntimeConflict("导入计划摘要已变化，请重新预演")
                if str(job["stagingTable"]) != str(planned_job["stagingTable"]) or not table_exists(
                    connection,
                    str(job["stagingTable"]),
                ):
                    raise ImportRuntimeConflict("导入暂存已变化或不存在，请重新上传")
                staging = upload.get("staging") if isinstance(upload.get("staging"), dict) else {}
                upload_digest = str(upload.get("sha256") or "")
                stored_staging_digest = str(staging.get("stagingDigest") or "")
                try:
                    actual_staging_digest = calculate_staging_table_digest(
                        connection,
                        str(job["stagingTable"]),
                    )
                except Exception as error:
                    raise ImportRuntimeConflict(
                        "导入暂存摘要缺失或不一致，请重新上传",
                        {"code": "IMPORT_STAGING_DIGEST_MISMATCH"},
                    ) from error
                if not (
                    staging.get("status") == "ready"
                    and upload_digest
                    and stored_staging_digest
                    and staging_receipt_digest_matches(upload_digest, str(staging.get("uploadDigest") or ""))
                    and staging_receipt_digest_matches(stored_staging_digest, actual_staging_digest)
                ):
                    raise ImportRuntimeConflict(
                        "导入暂存摘要缺失或不一致，请重新上传",
                        {"code": "IMPORT_STAGING_DIGEST_MISMATCH"},
                    )
                sealed_schema_change = import_job_replace_schema_change(job)
                current_revision = (
                    str(job["targetRevision"])
                    if planned_in_current_lock
                    else replace_schema_plan_revision(connection, str(job["tableKey"]), sealed_schema_change)
                    if sealed_schema_change
                    else table_import_revision(connection, str(job["tableKey"]))
                    if job["action"] != "create"
                    else "new-table"
                )
                recomputed_plan_digest = calculate_plan_digest(
                    job,
                    dict(job.get("preview") or {}),
                    current_revision,
                    actual_staging_digest,
                )
                if (
                    current_revision != str(job["targetRevision"])
                    or recomputed_plan_digest != str(job["planDigest"])
                ):
                    update_import_job(
                        connection,
                        job_key,
                        user_workspace_key,
                        workspace_key,
                        status="preview-stale",
                        stage="preview-stale",
                        message="目标数据在预演后已变化，请重新预演",
                        error={"code": "IMPORT_PREVIEW_STALE", "message": "目标数据在预演后已变化"},
                    )
                    connection.commit()
                    stale_error = ImportRuntimeConflict("目标数据在预演后已变化，请重新预演")
                    operation.fail(stale_error)
                    return

                audit_spec = AuditEventSpec(
                    event_key=f"audit-{uuid.uuid4().hex}",
                    request_key=str(job["requestKey"]),
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    actor=actor,
                    role=role,
                    source=source,
                    object_type="data-source-import",
                    object_key=str(job["tableKey"] or f"upload-{upload['sha256'][:16]}"),
                    action=str(job["action"]),
                    details={
                        "tableKey": str(job["tableKey"]),
                        "fileDigest": str(upload["sha256"]),
                        "fileSize": int(upload["sizeBytes"]),
                        "fileType": str(upload["suffix"]),
                        "mode": str(job["action"]),
                        "uniqueFields": list(job["uniqueFields"]),
                        "conflictRule": str(job["conflictRule"]),
                        "planDigest": str(job["planDigest"]),
                        **import_job_replace_schema_audit_details(job),
                        **({
                            "recoverySnapshotKey": recovery_snapshot["snapshotKey"],
                            "recoverySnapshotDigest": recovery_snapshot["manifestSha256"],
                        } if recovery_snapshot else {}),
                    },
                )
                operation.progress("writing", 62, "正在写入数据")
                operation.check_canceled()
                commit_receipt = operation.set_cancelable(
                    False,
                    stage="committing",
                    message="正在提交导入事务",
                )
                if commit_receipt.get("cancelRequested"):
                    raise OperationCanceled("导入已取消")

                def mutation(target: Any) -> dict[str, Any]:
                    with operation.database_connection(target):
                        result = execute_staged_import(
                            target,
                            staging_table=str(job["stagingTable"]),
                            filename=str(upload["filename"]),
                            action=str(job["action"]),
                            table_key=str(job["tableKey"]),
                            unique_fields=list(job["uniqueFields"]),
                            conflict_rule=str(job["conflictRule"]),
                            source="web",
                            operation_context=operation,
                            request_key=audit_spec.request_key,
                            include_recommendations=False,
                            confirm_replace_schema=bool(sealed_schema_change),
                        )
                    target_table_key = str(result.get("tableKey") or job["tableKey"])
                    record_system_event(
                        target,
                        "import",
                        "success",
                        object_type="table",
                        object_key=target_table_key,
                        details={"filename": upload["filename"], "mode": job["action"], "rows": result.get("importedRows", 0)},
                    )
                    return {"importResult": result, "relationshipValidationReceipts": []}

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                if outcome.value is None:
                    prior_result = import_result_for_request(connection, audit_spec.request_key)
                    if prior_result is None:
                        raise RuntimeError("导入已提交，但无法恢复原始回执")
                    mutation_result = {"importResult": prior_result, "relationshipValidationReceipts": []}
                else:
                    mutation_result = dict(outcome.value)
                stored_job_result = job.get("result") if isinstance(job.get("result"), dict) else {}
                schema_confirmation = (
                    dict(stored_job_result.get("schemaConfirmation"))
                    if isinstance(stored_job_result.get("schemaConfirmation"), dict)
                    else None
                )
                result_payload = {
                    **mutation_result,
                    "schemaConfirmation": schema_confirmation,
                    "recoverySnapshot": public_workspace_snapshot(recovery_snapshot) if recovery_snapshot else None,
                    "warnings": list(staging.get("warnings") or []),
                    "postprocess": {"status": "pending", "updatedAt": datetime.now().isoformat(timespec="seconds")},
                    "audit": outcome.receipt(),
                    "committed": True,
                }
                update_import_job(
                    connection,
                    job_key,
                    user_workspace_key,
                    workspace_key,
                    status="succeeded",
                    stage="succeeded",
                    progress=100,
                    message="导入完成",
                    result=result_payload,
                    error={},
                    worker_instance=PROCESS_INSTANCE_KEY,
                )
                connection.commit()

            import_result = mutation_result["importResult"]
            operation.succeed(
                {
                    "jobKey": job_key,
                    "tableKey": str(import_result.get("tableKey") or planned_job["tableKey"]),
                    "importedRows": int(import_result.get("importedRows") or 0),
                    "committed": True,
                    "auditEventKey": outcome.event_key,
                },
                "导入完成",
            )
            warnings: list[str] = []
            target_key = str(import_result.get("tableKey") or planned_job["tableKey"])
            try:
                invalidate_table_query_cache(target_key)
            except Exception as error:
                warnings.append(f"导入已提交，但查询缓存刷新失败：{error}")
            try:
                with serialized_workspace_web_agent_lifecycle(
                    database_path,
                    user_workspace_key,
                    workspace_key,
                ):
                    with workspace_database(
                        store.descriptor,
                        purpose="import-payload-refresh",
                        project_root=ROOT,
                    ) as connection:
                        dashboard_data = build_payload(connection)
                        write_payload_files(dashboard_data)
                        if warnings:
                            result_payload["warnings"] = [*result_payload.get("warnings", []), *warnings]
                            update_import_job(
                                connection, job_key, user_workspace_key, workspace_key, result=result_payload,
                            )
                        connection.commit()
            except Exception as error:
                warnings.append(f"导入已提交，但运行时载荷文件刷新失败：{error}")
                try:
                    with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
                        with workspace_database(
                            store.descriptor,
                            purpose="import-warning",
                            project_root=ROOT,
                        ) as connection:
                            result_payload["warnings"] = [*result_payload.get("warnings", []), *warnings]
                            update_import_job(
                                connection, job_key, user_workspace_key, workspace_key, result=result_payload,
                            )
                            connection.commit()
                except Exception:
                    pass
            _run_import_postprocess(database_path, user_workspace_key, workspace_key, job_key)
    except Exception as error:
        _persist_import_job_failure(
            database_path,
            user_workspace_key,
            workspace_key,
            job_key,
            error,
            operation,
        )
    finally:
        worker_guard.close()
        release_schedule()


def _run_scheduled_import_job(
    context: Context,
    arguments: tuple[Any, ...],
    identity: tuple[str, str, str],
) -> None:
    released = False

    def release_schedule() -> None:
        nonlocal released
        with IMPORT_JOB_SCHEDULE_LOCK:
            if not released:
                IMPORT_JOB_SCHEDULED.discard(identity)
                released = True

    try:
        context.run(_run_persistent_import_job, *arguments, release_schedule=release_schedule)
    except Exception as error:
        _persist_import_job_failure(
            Path(arguments[0]),
            str(arguments[1]),
            str(arguments[2]),
            str(arguments[3]),
            error,
            None,
        )
    finally:
        # Only this run's first release may change the registration.
        release_schedule()


def _reserve_import_owner_locked(scope: tuple[str, str, str]) -> object:
    claim = object()
    IMPORT_WORKSPACE_ACTIVE_OWNERS[scope] = claim
    return claim


def _take_import_owner_claim_locked(scope: tuple[str, str, str], claim: object) -> bool:
    if IMPORT_WORKSPACE_ACTIVE_OWNERS.get(scope) is not claim:
        return False
    IMPORT_WORKSPACE_ACTIVE_OWNERS[scope] = None
    return True


def _claim_import_owner(scope: tuple[str, str, str], claim: object) -> None:
    with IMPORT_JOB_SCHEDULE_LOCK:
        if not _take_import_owner_claim_locked(scope, claim):
            return
    _drain_import_workspace_queue(scope)


def _drain_import_workspace_queue(scope: tuple[str, str, str]) -> None:
    """Run one workspace queue without occupying workers for blocked siblings."""

    while True:
        with IMPORT_JOB_SCHEDULE_LOCK:
            queue = IMPORT_WORKSPACE_JOB_QUEUES.get(scope)
            if queue:
                scheduled = queue.popleft()
                sweep = None
            else:
                scheduled = None
                IMPORT_WORKSPACE_JOB_QUEUES.pop(scope, None)
                sweep = IMPORT_WORKSPACE_RECOVERY_SWEEPS.get(scope)
                if sweep is None or sweep.finished:
                    IMPORT_WORKSPACE_RECOVERY_SWEEPS.pop(scope, None)
                    IMPORT_WORKSPACE_ACTIVE_OWNERS.pop(scope, None)
                    return
        if scheduled is not None:
            _run_scheduled_import_job(*scheduled)
            continue

        handoff = None
        try:
            sweep.cursor = sweep.context.run(_recover_import_page, scope, sweep)
            sweep.finished = sweep.cursor is None
            with IMPORT_JOB_SCHEDULE_LOCK:
                more_work = not sweep.finished or bool(IMPORT_WORKSPACE_JOB_QUEUES.get(scope))
                if more_work:
                    handoff = _reserve_import_owner_locked(scope)
            if handoff is not None:
                # Yield the executor to other workspaces at each recovery page.
                IMPORT_JOB_EXECUTOR.submit(_claim_import_owner, scope, handoff)
                return
        except Exception as error:
            with IMPORT_JOB_SCHEDULE_LOCK:
                if handoff is not None and not _take_import_owner_claim_locked(scope, handoff):
                    # The queued continuation can be claimed even when submit raises.
                    return
                IMPORT_WORKSPACE_RECOVERY_SWEEPS.pop(scope, None)
            logging.getLogger(__name__).warning("导入恢复已暂停，下次打开工作区时重试 (%s)", type(error).__name__)
            # This owner still drains explicitly scheduled jobs if resubmission failed.


def _recover_import_page(scope: tuple[str, str, str], sweep: _ImportRecoverySweep) -> tuple[str, str] | None:
    database, user_workspace_key, workspace_key = scope
    database_path = Path(database)
    with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
        if find_user_workspace(ROOT, DB_PATH, user_workspace_key).get("status") != "active":
            return None
        store = _persistent_import_store(database_path, user_workspace_key, workspace_key)
        with workspace_database(store.descriptor, read_only=True, purpose="import-recovery", project_root=ROOT) as connection:
            jobs, cursor = read_import_job_recovery_page(
                connection, user_workspace_key, workspace_key, excluded_job_keys=sweep.excluded_job_keys,
                after=sweep.cursor, limit=IMPORT_WORKSPACE_RECOVERY_PAGE_SIZE,
            )
    for job in jobs:
        subject = import_job_subject(job)
        if subject is not None:
            schedule_persistent_import_job(
                database_path, user_workspace_key, workspace_key, job["jobKey"], *subject, job["source"],
            )
    return cursor


def _schedule_import_recovery(
    database_path: Path, user_workspace_key: str, workspace_key: str, excluded_job_keys: tuple[str, ...],
) -> None:
    # Called with the already resolved path from the authorized workspace context.
    scope = (str(database_path), user_workspace_key, workspace_key)
    with IMPORT_JOB_SCHEDULE_LOCK:
        if scope in IMPORT_WORKSPACE_RECOVERY_SWEEPS:
            return
        sweep = _ImportRecoverySweep(copy_context(), excluded_job_keys)
        IMPORT_WORKSPACE_RECOVERY_SWEEPS[scope] = sweep
        if scope in IMPORT_WORKSPACE_ACTIVE_OWNERS:
            return
        claim = _reserve_import_owner_locked(scope)
    try:
        _submit_initial_import_owner(scope, claim)
    except Exception as error:
        logging.getLogger(__name__).warning("导入恢复提交异常，可在下次打开工作区时重试 (%s)", type(error).__name__)


def _submit_initial_import_owner(
    scope: tuple[str, str, str], claim: object, *, new_identity: tuple[str, str, str] | None = None,
) -> None:
    try:
        IMPORT_JOB_EXECUTOR.submit(_claim_import_owner, scope, claim)
    except Exception:
        with IMPORT_JOB_SCHEDULE_LOCK:
            if not _take_import_owner_claim_locked(scope, claim):
                # Another worker claimed this submission; do not discard its work.
                raise
            if new_identity is not None:
                queue = IMPORT_WORKSPACE_JOB_QUEUES.get(scope)
                if queue:
                    queue = deque(item for item in queue if item[2] != new_identity)
                    if queue:
                        IMPORT_WORKSPACE_JOB_QUEUES[scope] = queue
                    else:
                        IMPORT_WORKSPACE_JOB_QUEUES.pop(scope, None)
                IMPORT_JOB_SCHEDULED.discard(new_identity)
            if IMPORT_WORKSPACE_JOB_QUEUES.get(scope) or (
                new_identity is not None and scope in IMPORT_WORKSPACE_RECOVERY_SWEEPS
            ):
                replacement = _reserve_import_owner_locked(scope)
            else:
                IMPORT_WORKSPACE_ACTIVE_OWNERS.pop(scope, None)
                IMPORT_WORKSPACE_RECOVERY_SWEEPS.pop(scope, None)
                replacement = None
        if replacement is not None:
            try:
                IMPORT_JOB_EXECUTOR.submit(_claim_import_owner, scope, replacement)
            except Exception:
                with IMPORT_JOB_SCHEDULE_LOCK:
                    if _take_import_owner_claim_locked(scope, replacement):
                        IMPORT_WORKSPACE_ACTIVE_OWNERS.pop(scope, None)
                        IMPORT_WORKSPACE_RECOVERY_SWEEPS.pop(scope, None)
                # Followers keep their registrations and can take an owner on the next request.
        raise


def schedule_persistent_import_job(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
    actor: str,
    role: str,
    source: str = "frontend",
) -> bool:
    resolved_database_path = database_path.resolve()
    database_identity = str(resolved_database_path)
    identity = (database_identity, workspace_key, job_key)
    scope = (database_identity, user_workspace_key, workspace_key)
    context = copy_context()
    arguments = (
        resolved_database_path,
        user_workspace_key,
        workspace_key,
        job_key,
        actor,
        role,
        source,
    )
    with IMPORT_JOB_SCHEDULE_LOCK:
        added = identity not in IMPORT_JOB_SCHEDULED
        if added:
            IMPORT_JOB_SCHEDULED.add(identity)
            IMPORT_WORKSPACE_JOB_QUEUES.setdefault(scope, deque()).append((context, arguments, identity))
        if scope in IMPORT_WORKSPACE_ACTIVE_OWNERS:
            return added
        claim = _reserve_import_owner_locked(scope)
    try:
        _submit_initial_import_owner(scope, claim, new_identity=identity if added else None)
    except Exception:
        if added:
            raise
    return added


def has_column(connection: sqlite3.Connection, table_name: str, column_name: str) -> bool:
    return column_name in table_columns(connection, table_name)


def ensure_talent_map_sync_columns(connection: sqlite3.Connection) -> None:
    service_ensure_talent_map_table(connection)
    ensure_talent_sync_conflict_table(connection)


def ensure_talent_sync_conflict_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} (
            "冲突令牌" TEXT PRIMARY KEY,
            "用户工作区键" TEXT NOT NULL,
            "工作区键" TEXT NOT NULL,
            "状态JSON" TEXT NOT NULL,
            "过期时间" REAL NOT NULL,
            "已占用" INTEGER NOT NULL DEFAULT 0,
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_talent_sync_conflict_scope "
        f"ON {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} (\"用户工作区键\", \"工作区键\", \"过期时间\")"
    )


def register_talent_sync_conflicts(
    conflicts: list[dict[str, Any]],
    source_cleanup_sources: list[str | dict[str, Any]] | None = None,
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    registration = prepare_talent_sync_conflict_registration(conflicts, source_cleanup_sources)
    publish_talent_sync_conflict_registration(registration, connection=connection)
    return dict(registration["response"])


def prepare_talent_sync_conflict_registration(
    conflicts: list[dict[str, Any]],
    source_cleanup_sources: list[str | dict[str, Any]] | None = None,
) -> dict[str, Any]:
    now = time.time()
    user_workspace_key = active_user_workspace_key()
    workspace_key = active_workspace_key()
    token = secrets.token_urlsafe(24) if conflicts else ""
    cleanup_snapshots: list[dict[str, Any]] = []
    for source in source_cleanup_sources or []:
        if isinstance(source, dict):
            table_key = str(source.get("tableKey") or "").strip()
            if not table_key:
                continue
            cleanup_snapshots.append({
                "moduleKey": str(source.get("moduleKey") or ""),
                "tableKey": table_key,
                "name": str(source.get("name") or table_key),
                "planDigest": str(source.get("planDigest") or ""),
                "disposable": bool(source.get("disposable")),
            })
        else:
            table_key = str(source or "").strip()
            if table_key:
                cleanup_snapshots.append({"tableKey": table_key, "planDigest": ""})
    pending = {
        "userWorkspaceKey": user_workspace_key,
        "workspaceKey": workspace_key,
        "expiresAt": now + TALENT_SYNC_CONFLICT_TTL_SECONDS,
        "conflicts": [dict(item) for item in conflicts],
        "sourceCleanupTableKeys": [item["tableKey"] for item in cleanup_snapshots],
        "sourceCleanupSnapshots": cleanup_snapshots,
    } if conflicts else None
    return {
        "response": {"requiresConflictResolution": bool(conflicts), "conflictToken": token},
        "pending": pending,
    }


def publish_talent_sync_conflict_registration(
    registration: dict[str, Any],
    *,
    connection: sqlite3.Connection | None = None,
) -> None:
    if connection is None:
        with closing(open_connection()) as owned_connection:
            publish_talent_sync_conflict_registration(registration, connection=owned_connection)
            owned_connection.commit()
        return
    response = registration["response"]
    pending = registration.get("pending")
    user_workspace_key = str((pending or {}).get("userWorkspaceKey") or active_user_workspace_key())
    workspace_key = str((pending or {}).get("workspaceKey") or active_workspace_key())
    ensure_talent_sync_conflict_table(connection)
    connection.execute(
        f"DELETE FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} "
        'WHERE "过期时间" <= ? OR ("用户工作区键" = ? AND "工作区键" = ?)',
        (time.time(), user_workspace_key, workspace_key),
    )
    if pending:
        timestamp = datetime.now().isoformat(timespec="seconds")
        state = {
            "conflicts": pending.get("conflicts") or [],
            "sourceCleanupTableKeys": pending.get("sourceCleanupTableKeys") or [],
            "sourceCleanupSnapshots": pending.get("sourceCleanupSnapshots") or [],
        }
        connection.execute(
            f"INSERT INTO {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} "
            '("冲突令牌", "用户工作区键", "工作区键", "状态JSON", "过期时间", "已占用", "创建时间", "更新时间") '
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (
                str(response["conflictToken"]),
                user_workspace_key,
                workspace_key,
                json.dumps(state, ensure_ascii=False, separators=(",", ":")),
                float(pending["expiresAt"]),
                timestamp,
                timestamp,
            ),
        )


def reserve_talent_sync_conflict_state(
    token: str,
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    if connection is None:
        with closing(open_connection()) as owned_connection:
            state = reserve_talent_sync_conflict_state(token, connection=owned_connection)
            owned_connection.commit()
            return state
    ensure_talent_sync_conflict_table(connection)
    connection.execute(
        f"DELETE FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} WHERE \"过期时间\" <= ?",
        (time.time(),),
    )
    row = connection.execute(
        f"SELECT * FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} WHERE \"冲突令牌\" = ?",
        (token,),
    ).fetchone()
    if not row:
        raise ValueError("同步差异确认已过期，请重新同步后再选择")
    if str(row["用户工作区键"] or "") != active_user_workspace_key() or str(row["工作区键"] or "") != active_workspace_key():
        raise PermissionError("同步差异确认不属于当前工作区")
    if int(row["已占用"] or 0):
        raise ValueError("同步差异确认正在处理，请稍后重试")
    timestamp = datetime.now().isoformat(timespec="seconds")
    cursor = connection.execute(
        f"UPDATE {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} SET \"已占用\" = 1, \"更新时间\" = ? "
        'WHERE "冲突令牌" = ? AND "已占用" = 0',
        (timestamp, token),
    )
    if cursor.rowcount != 1:
        raise ValueError("同步差异确认正在处理，请稍后重试")
    snapshot = decode_json_object_or_empty(str(row["状态JSON"] or "{}"))
    conflicts = snapshot.get("conflicts")
    return {
        "conflicts": [dict(item) for item in conflicts] if isinstance(conflicts, list) else [],
        "sourceCleanupTableKeys": [
            str(item) for item in snapshot.get("sourceCleanupTableKeys") or [] if str(item)
        ],
        "sourceCleanupSnapshots": [
            dict(item) for item in snapshot.get("sourceCleanupSnapshots") or [] if isinstance(item, dict)
        ],
    }


def release_talent_sync_conflict_state(token: str, *, connection: sqlite3.Connection | None = None) -> None:
    if connection is None:
        with closing(open_connection()) as owned_connection:
            release_talent_sync_conflict_state(token, connection=owned_connection)
            owned_connection.commit()
        return
    ensure_talent_sync_conflict_table(connection)
    connection.execute(
        f"UPDATE {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} SET \"已占用\" = 0, \"更新时间\" = ? "
        'WHERE "冲突令牌" = ? AND "用户工作区键" = ? AND "工作区键" = ?',
        (datetime.now().isoformat(timespec="seconds"), token, active_user_workspace_key(), active_workspace_key()),
    )


def consume_talent_sync_conflict_state(token: str, *, connection: sqlite3.Connection | None = None) -> None:
    if connection is None:
        with closing(open_connection()) as owned_connection:
            consume_talent_sync_conflict_state(token, connection=owned_connection)
            owned_connection.commit()
        return
    ensure_talent_sync_conflict_table(connection)
    connection.execute(
        f"DELETE FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} "
        'WHERE "冲突令牌" = ? AND "用户工作区键" = ? AND "工作区键" = ?',
        (token, active_user_workspace_key(), active_workspace_key()),
    )


def take_talent_sync_conflict_state(token: str, *, connection: sqlite3.Connection | None = None) -> dict[str, Any]:
    if connection is None:
        with closing(open_connection()) as owned_connection:
            state = reserve_talent_sync_conflict_state(token, connection=owned_connection)
            consume_talent_sync_conflict_state(token, connection=owned_connection)
            owned_connection.commit()
            return state
    state = reserve_talent_sync_conflict_state(token, connection=connection)
    consume_talent_sync_conflict_state(token, connection=connection)
    return state


def take_talent_sync_conflicts(token: str) -> list[dict[str, Any]]:
    return take_talent_sync_conflict_state(token)["conflicts"]


def refresh_talent_cleanup_candidates(
    connection: sqlite3.Connection,
    snapshots: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not snapshots:
        return []
    current_candidates = build_source_cleanup_candidates(
        connection,
        [str(item.get("tableKey") or "") for item in snapshots],
    )
    current_by_table = {
        str(item.get("tableKey") or ""): item
        for item in current_candidates
        if item.get("tableKey")
    }
    refreshed: list[dict[str, Any]] = []
    for snapshot in snapshots:
        table_key = str(snapshot.get("tableKey") or "")
        expected_digest = str(snapshot.get("planDigest") or "")
        current = current_by_table.get(table_key)
        if current and expected_digest and str(current.get("planDigest") or "") == expected_digest:
            refreshed.append(current)
            continue
        candidate = dict(current or {
            "moduleKey": str(snapshot.get("moduleKey") or ""),
            "tableKey": table_key,
            "name": str(snapshot.get("name") or table_key),
            "blockers": [],
            "disposable": bool(snapshot.get("disposable")),
        })
        candidate["planDigest"] = expected_digest
        candidate["allowed"] = False
        blockers = [dict(item) for item in candidate.get("blockers") or [] if isinstance(item, dict)]
        blockers.append({
            "type": "sourceChanged",
            "label": "来源已变化",
            "detail": "来源表在同步后已变化，请重新同步",
        })
        candidate["blockers"] = blockers
        refreshed.append(candidate)
    return refreshed


def initialize_auxiliary_talents(connection, item, timestamp):
    ensure_talent_map_sync_columns(connection)
    if connection.execute(f'SELECT 1 FROM "{TALENT_MAP_TABLE}" LIMIT 1').fetchone():
        raise ValueError("目标达人映射已变化，请重新预演")
    source = dict(tableKey=item["key"], tableName=item["name"], talentIdField="达人ID",
                  nicknameField="达人昵称", videoAccountField="视频账号", timeField="")
    result = sync_talent_sources(connection, [source], timestamp)
    if result["conflicts"]:
        raise ValueError("达人账号存在冲突，已回滚")
    return len(result["talentMap"])


def record_talent_operation(
    connection: sqlite3.Connection,
    *,
    job_key: str,
    job_type: str,
    action: str,
    imported_rows: int,
    inserted_rows: int,
    updated_rows: int,
    overwritten_rows: int,
    skipped_rows: int,
    before_rows: int,
    after_rows: int,
    conflict_rule: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    conflict_items = details.get("conflictItems") if isinstance(details.get("conflictItems"), list) else []
    raw_conflicts = details.get("conflicts")
    conflict_count = int(
        details.get("conflictCount")
        or len(conflict_items)
        or (raw_conflicts if not isinstance(raw_conflicts, list) else len(raw_conflicts))
        or 0
    )
    receipt = insert_import_job(connection, {
        "jobKey": job_key,
        "jobType": job_type,
        "source": "frontend",
        "status": "success",
        "filename": "",
        "action": action,
        "tableKey": TALENT_MAP_TABLE,
        "moduleKey": "talent-map",
        "tableName": TALENT_MAP_TABLE,
        "importedRows": imported_rows,
        "insertedRows": inserted_rows,
        "updatedRows": updated_rows,
        "overwrittenRows": overwritten_rows,
        "skippedRows": skipped_rows,
        "beforeRows": before_rows,
        "afterRows": after_rows,
        "uniqueFields": ["达人ID"],
        "conflictRule": conflict_rule,
        "result": details,
    })
    public_receipt = {
        "jobKey": receipt["jobKey"],
        "jobType": job_type,
        "status": "success",
        "source": "frontend",
        "action": action,
        "importedRows": imported_rows,
        "insertedRows": inserted_rows,
        "updatedRows": updated_rows,
        "overwrittenRows": overwritten_rows,
        "skippedRows": skipped_rows,
        "beforeRows": before_rows,
        "afterRows": after_rows,
        "conflictRule": conflict_rule,
        "conflicts": conflict_count,
    }
    return public_receipt


def load_talent_operation_receipt(connection: sqlite3.Connection, job_key: str) -> tuple[dict[str, Any], int]:
    receipt = get_import_job_log(connection, job_key, include_talent_sync_replay=True)
    if receipt is None:
        raise RuntimeError("达人操作幂等重放后无法恢复任务回执")
    details = receipt.get("result") if isinstance(receipt.get("result"), dict) else {}
    filled_video_accounts = (
        details.get(TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL) if receipt["jobType"] == TALENT_TABLE_SYNC_JOB_TYPE else None
    )
    # Historical table-sync receipts only stored the combined updatedRows count.
    if type(filled_video_accounts) is not int or not 0 <= filled_video_accounts <= receipt["updatedRows"]:
        filled_video_accounts = 0
    conflict_items = details.get("conflictItems") if isinstance(details.get("conflictItems"), list) else []
    cleanup_snapshots = details.get("sourceCleanupSnapshots") if isinstance(details.get("sourceCleanupSnapshots"), list) else []
    return {
        "jobKey": receipt["jobKey"],
        "jobType": receipt["jobType"],
        "status": receipt["status"],
        "source": receipt["source"],
        "action": receipt["action"],
        "importedRows": receipt["importedRows"],
        "insertedRows": receipt["insertedRows"],
        "updatedRows": receipt["updatedRows"],
        "overwrittenRows": receipt["overwrittenRows"],
        "skippedRows": receipt["skippedRows"],
        "beforeRows": receipt["beforeRows"],
        "afterRows": receipt["afterRows"],
        "conflictRule": receipt["conflictRule"],
        "conflicts": int(details.get("conflictCount") or len(conflict_items) or details.get("conflicts") or 0),
        "conflictItems": [dict(item) for item in conflict_items if isinstance(item, dict)],
        "conflictToken": str(details.get("conflictToken") or ""),
        "sourceCleanupSnapshots": [dict(item) for item in cleanup_snapshots if isinstance(item, dict)],
        "sourceTableKeys": [str(item) for item in details.get("sourceTableKeys") or [] if str(item)],
    }, filled_video_accounts


def normalize_cookie_header(value: str) -> str:
    text = (value or "").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.lower().startswith(("cookie:", "set-cookie:")):
            line = line.split(":", 1)[1].strip() if ":" in line else ""
        if line:
            lines.append(line)
    cookie = "; ".join(lines)
    cookie = re.sub(r"\s*;\s*", "; ", cookie).strip(" ;")
    return cookie[:20000]


def load_douyin_auth(connection: sqlite3.Connection) -> dict:
    row = read_local_secret_row(connection, DOUYIN_AUTH_KEY)
    if not row:
        return {"enabled": False, "cookie": "", "updatedAt": "", "cookieLength": 0}
    payload = decode_json_object_or_empty(row["凭据JSON"])
    cookie = normalize_cookie_header(str(payload.get("cookie") or ""))
    return {
        "enabled": bool(cookie),
        "cookie": cookie,
        "updatedAt": row["更新时间"],
        "cookieLength": len(cookie),
    }


def public_douyin_auth_status(auth: dict) -> dict:
    return {
        "enabled": bool(auth.get("enabled")),
        "updatedAt": str(auth.get("updatedAt") or ""),
        "cookieLength": int(auth.get("cookieLength") or 0),
    }


def find_chrome_executable() -> Path:
    for candidate in CHROME_EXE_CANDIDATES:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("未找到 Chrome 或 Edge 浏览器")


def save_douyin_cookie(connection: sqlite3.Connection, cookie: str) -> dict:
    cookie = normalize_cookie_header(cookie)
    if not cookie:
        return public_douyin_auth_status(load_douyin_auth(connection))
    timestamp = datetime.now().isoformat(timespec="seconds")
    ensure_local_secret_table(connection)
    upsert_local_secret_row(connection, DOUYIN_AUTH_KEY, json.dumps({"cookie": cookie}, ensure_ascii=False), timestamp, timestamp)
    return public_douyin_auth_status(load_douyin_auth(connection))


def douyin_bridge_scope_key(
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> str:
    user_key = str(user_workspace_key or active_user_workspace_key()).strip()
    sandbox_key = str(workspace_key or active_workspace_key()).strip()
    return hashlib.sha256(f"{user_key}\n{sandbox_key}".encode("utf-8")).hexdigest()


def require_douyin_bridge_scope(status: dict, expected_scope: str | None = None) -> str:
    expected = str(expected_scope or douyin_bridge_scope_key())
    actual = str(status.get("workspaceScope") or "")
    if not actual:
        raise PermissionError("检测到未绑定工作区的旧版抖音桥接，请先关闭后再重新启动")
    if actual != expected:
        raise PermissionError("抖音桥接已绑定其他工作区；请先在原工作区关闭登录桥接")
    return actual


def douyin_bridge_profile_dir(scope_key: str) -> Path:
    return ROOT / "tmp" / "douyin-auth-profiles" / scope_key


def douyin_bridge_instance_token(scope_key: str) -> str:
    with DOUYIN_BRIDGE_LOCK:
        cached = DOUYIN_BRIDGE_TOKENS.get(scope_key)
        if cached:
            return cached
        token_path = douyin_bridge_profile_dir(scope_key) / ".bridge-token"
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        if len(token) < 32:
            token = secrets.token_urlsafe(48)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(token, encoding="utf-8")
        DOUYIN_BRIDGE_TOKENS[scope_key] = token
        return token


def request_douyin_bridge(
    path_name: str,
    payload: dict | None = None,
    timeout: int = 8,
    *,
    expected_scope: str | None = None,
) -> dict:
    url = f"http://127.0.0.1:{DOUYIN_BRIDGE_PORT}{path_name}"
    data = None
    headers = {"Accept": "application/json"}
    scope_key = str(expected_scope or douyin_bridge_scope_key())
    headers["X-ABCD-Workspace-Scope"] = scope_key
    headers["X-ABCD-Bridge-Token"] = douyin_bridge_instance_token(scope_key)
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib_request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    opener = urllib_request.build_opener(urllib_request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            text = response.read(6_000_000).decode(response.headers.get_content_charset() or "utf-8", errors="replace")
    except urllib_error.HTTPError as exc:
        text = exc.read(6_000_000).decode(exc.headers.get_content_charset() or "utf-8", errors="replace")
        try:
            loaded_error = json.loads(text)
        except json.JSONDecodeError:
            loaded_error = {}
        if isinstance(loaded_error, dict):
            message = str(loaded_error.get("error") or loaded_error.get("message") or f"HTTP {exc.code}")
            if exc.code in {403, 409}:
                raise PermissionError(message) from exc
            raise RuntimeError(message) from exc
        raise
    loaded = json.loads(text)
    status = loaded if isinstance(loaded, dict) else {}
    require_douyin_bridge_scope(status, scope_key)
    return status


def ensure_douyin_bridge_process() -> None:
    global DOUYIN_BRIDGE_PROCESS, DOUYIN_BRIDGE_PROCESS_SCOPE
    expected_scope = douyin_bridge_scope_key()
    with DOUYIN_BRIDGE_LOCK:
        running_status: dict | None = None
        try:
            running_status = request_douyin_bridge("/status", timeout=2, expected_scope=expected_scope)
        except PermissionError:
            raise
        except Exception:
            pass
        if running_status is not None:
            require_douyin_bridge_scope(running_status, expected_scope)
            DOUYIN_BRIDGE_PROCESS_SCOPE = expected_scope
            return

        if DOUYIN_BRIDGE_PROCESS and DOUYIN_BRIDGE_PROCESS.poll() is None:
            if DOUYIN_BRIDGE_PROCESS_SCOPE != expected_scope:
                raise PermissionError("抖音桥接已绑定其他工作区；请先在原工作区关闭登录桥接")
        else:
            DOUYIN_BRIDGE_PROCESS = None
            DOUYIN_BRIDGE_PROCESS_SCOPE = None
            if not NODE_EXE.exists():
                raise FileNotFoundError(f"未找到 Node.js：{NODE_EXE}")
            if not PLAYWRIGHT_PACKAGE.exists():
                raise FileNotFoundError(f"未找到 Playwright：{PLAYWRIGHT_PACKAGE}")
            chrome_exe = find_chrome_executable()
            script_path = ROOT / "scripts" / "douyin_auth_bridge.mjs"
            profile_dir = douyin_bridge_profile_dir(expected_scope)
            env = os.environ.copy()
            env.update({
                "DOUYIN_BRIDGE_PORT": str(DOUYIN_BRIDGE_PORT),
                "DOUYIN_BRIDGE_PROFILE": str(profile_dir),
                "DOUYIN_BRIDGE_WORKSPACE_SCOPE": expected_scope,
                "DOUYIN_BRIDGE_INSTANCE_TOKEN": douyin_bridge_instance_token(expected_scope),
                "CHROME_EXECUTABLE_PATH": str(chrome_exe),
                "PLAYWRIGHT_PACKAGE": str(PLAYWRIGHT_PACKAGE),
            })
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            DOUYIN_BRIDGE_PROCESS = subprocess.Popen(
                [str(NODE_EXE), str(script_path)],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo,
                creationflags=creationflags,
            )
            DOUYIN_BRIDGE_PROCESS_SCOPE = expected_scope

        deadline = time.monotonic() + 8.0
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            if DOUYIN_BRIDGE_PROCESS and DOUYIN_BRIDGE_PROCESS.poll() is not None:
                break
            try:
                status = request_douyin_bridge("/status", timeout=2, expected_scope=expected_scope)
                require_douyin_bridge_scope(status, expected_scope)
                return
            except PermissionError:
                raise
            except Exception as error:
                last_error = error
                time.sleep(0.15)
        raise RuntimeError(f"抖音桥接启动失败：{last_error or '进程未就绪'}")


def normalize_bridge_status(status: dict, auth_status: dict | None = None) -> dict:
    return {
        "running": bool(status.get("running")),
        "authenticated": bool(status.get("authenticated")),
        "qrDataUrl": str(status.get("qrDataUrl") or ""),
        "qrSource": str(status.get("qrSource") or ""),
        "qrElement": str(status.get("qrElement") or ""),
        "loginState": status.get("loginState") if isinstance(status.get("loginState"), dict) else {},
        "browserVisible": bool(status.get("browserVisible")),
        "url": str(status.get("url") or ""),
        "message": str(status.get("message") or ""),
        "updatedAt": str(status.get("updatedAt") or ""),
        "cookieLength": int(status.get("cookieLength") or 0),
        "douyinAuth": auth_status or {},
    }


def normalize_douyin_identifier(value) -> str:
    return re.sub(r"\s+", "", str(value or "").strip())


def is_valid_douyin_talent_id(talent_id: str) -> bool:
    return len(normalize_douyin_identifier(talent_id)) >= 4


def fetch_douyin_nickname(talent_id: str) -> dict[str, str]:
    talent_id = normalize_douyin_identifier(talent_id)
    if not is_valid_douyin_talent_id(talent_id):
        return {
            "status": "skipped",
            "nickname": "",
            "sourceUrl": "",
            "message": "达人ID少于4个字符，已跳过抖音搜索",
        }
    try:
        ensure_douyin_bridge_process()
        bridge_result = request_douyin_bridge("/search-user", {"talentId": talent_id}, timeout=35)
        search_result = bridge_result.get("searchResult") if isinstance(bridge_result.get("searchResult"), dict) else {}
        if search_result.get("nickname"):
            return {
                "status": "success",
                "nickname": str(search_result.get("nickname") or ""),
                "sourceUrl": str(search_result.get("sourceUrl") or ""),
                "message": str(search_result.get("message") or ""),
            }
        if search_result.get("status") == "skipped":
            return {
                "status": "skipped",
                "nickname": "",
                "sourceUrl": str(search_result.get("sourceUrl") or ""),
                "message": str(search_result.get("message") or ""),
            }
        if search_result.get("message"):
            return {
                "status": "failed",
                "nickname": "",
                "sourceUrl": str(search_result.get("sourceUrl") or ""),
                "message": str(search_result.get("message") or ""),
            }
    except Exception as exc:
        return {
            "status": "failed",
            "nickname": "",
            "sourceUrl": "",
            "message": f"网页登录搜索失败：{exc}",
        }
    return {
        "status": "failed",
        "nickname": "",
        "sourceUrl": "",
        "message": "网页登录搜索未返回结果",
    }


def normalize_dashboard_key(value: str) -> str:
    text = value.strip()
    if not text:
        return f"dashboard_{uuid.uuid4().hex[:10]}"
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in text)[:64] or f"dashboard_{uuid.uuid4().hex[:10]}"


def import_result_for_request(connection: sqlite3.Connection, request_key: str) -> dict[str, Any] | None:
    normalized_key = str(request_key or "").strip()
    if not normalized_key:
        return None
    for job in list_import_jobs(connection, 500):
        result = job.get("result") if isinstance(job.get("result"), dict) else {}
        if str(result.get("requestKey") or "").strip() == normalized_key:
            return {**result, "jobKey": job["jobKey"]}
    return None


def normalize_connector_key(value: str) -> str:
    text = value.strip()
    if not text:
        return f"connector_{uuid.uuid4().hex[:10]}"
    normalized = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in text)
    return normalized[:64] or f"connector_{uuid.uuid4().hex[:10]}"


def normalize_connector_status(value: str) -> str:
    return value if value in VALID_CONNECTOR_STATUSES else "draft"


def export_metadata_config(connection: sqlite3.Connection) -> dict:
    prepare_config_schema(connection, ensure_dashboard_defaults=True)
    return {
        "schemaVersion": CONFIG_SCHEMA_VERSION,
        "kind": "local-bi-config",
        "exportedAt": datetime.now().isoformat(timespec="seconds"),
        "tables": export_config_tables(connection),
    }


def finish_early_http_reply(connection: socket.socket, deadline: float) -> None:
    # Windows may reset a connection closed with unread bytes before the client
    # sees the response. Send EOF first, then discard a bounded prefix only.
    try:
        connection.shutdown(socket.SHUT_WR)
        remaining = 64 * 1024
        while remaining and (wait := deadline - time.monotonic()) > 0:
            connection.settimeout(wait)
            chunk = connection.recv(min(8192, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
    except OSError:
        pass


class DashboardHandler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DASHBOARD_DIR), **kwargs)

    def handle_one_request(self) -> None:
        self._workspace_context_tokens = []
        self._web_agent_context_manager = None
        self._request_user_workspace_key = ""
        self._request_workspace_key = ""
        self._json_body_cache = _JSON_BODY_UNSET
        self._request_body_error_sent = False
        self._unread_body = False
        self._request_content_length = 0
        self._request_media_type = ""
        self._request_actor = "local-owner"
        self._request_role = "owner"
        try:
            super().handle_one_request()
            if self._unread_body:
                finish_early_http_reply(self.connection, time.monotonic() + 0.1)
        except WorkspaceOperationLockTimeout as error:
            self.reject_request(str(error), "WORKSPACE_OPERATION_LOCK_TIMEOUT", status=503)
        finally:
            self.clear_workspace_context()

    def clear_workspace_context(self) -> None:
        web_agent_context_manager = getattr(self, "_web_agent_context_manager", None)
        try:
            if web_agent_context_manager is not None:
                web_agent_context_manager.__exit__(None, None, None)
        finally:
            self._web_agent_context_manager = None
            for context, token in reversed(getattr(self, "_workspace_context_tokens", [])):
                context.reset(token)
            self._workspace_context_tokens = []

    def reject_request(self, message: str, code: str, *, status: int) -> bool:
        self.close_connection_with_unread_body()
        self.send_json({"error": message, "code": code}, status=status)
        return False

    def validate_local_request_boundary(self) -> bool:
        host_headers = self.headers.get_all("Host") or []
        if len(host_headers) != 1:
            return self.reject_request(
                "请求必须包含唯一的 localhost Host",
                "LOCAL_SERVICE_HOST_REQUIRED",
                status=403,
            )
        host_header = str(host_headers[0] or "").strip()
        host_authority = parse_local_http_authority(
            host_header,
            default_port=int(getattr(self.server, "server_port", 80)),
        )
        if host_authority is None:
            return self.reject_request(
                "ABCD 本地服务只接受 localhost 请求",
                "LOCAL_SERVICE_HOST_REQUIRED",
                status=403,
            )
        fetch_site = str(self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site in {"cross-site", "same-site"}:
            return self.reject_request(
                "已拒绝非同源浏览器请求",
                "CROSS_ORIGIN_REQUEST_REJECTED",
                status=403,
            )
        origin_headers = self.headers.get_all("Origin") or []
        if len(origin_headers) > 1:
            return self.reject_request(
                "请求只能包含一个 Origin",
                "CROSS_ORIGIN_REQUEST_REJECTED",
                status=403,
            )
        origin_header = str(origin_headers[0] if origin_headers else "").strip()
        if not origin_header:
            return True
        origin_authority = parse_local_http_origin(origin_header)
        if origin_authority != host_authority:
            return self.reject_request(
                "请求 Origin 与本地服务地址不一致",
                "CROSS_ORIGIN_REQUEST_REJECTED",
                status=403,
            )
        return True

    def validate_post_body_headers(self) -> bool:
        if any(str(value or "").strip() for value in self.headers.get_all("Transfer-Encoding") or []):
            return self.reject_request(
                "本地服务不接受分块请求体",
                "REQUEST_BODY_TRANSFER_ENCODING_UNSUPPORTED",
                status=400,
            )
        length_headers = self.headers.get_all("Content-Length") or []
        if len(length_headers) > 1:
            return self.reject_request("Content-Length 不能重复", "REQUEST_BODY_LENGTH_INVALID", status=400)
        raw_length = str(length_headers[0] if length_headers else "0").strip()
        try:
            content_length = int(raw_length)
        except (TypeError, ValueError):
            return self.reject_request("Content-Length 格式错误", "REQUEST_BODY_LENGTH_INVALID", status=400)
        if content_length < 0:
            return self.reject_request("Content-Length 不能为负数", "REQUEST_BODY_LENGTH_INVALID", status=400)
        self._request_content_length = content_length
        self._request_media_type = ""
        if content_length == 0:
            return True
        content_type_headers = self.headers.get_all("Content-Type") or []
        if len(content_type_headers) != 1:
            return self.reject_request(
                "带请求体的 POST 必须包含唯一的 Content-Type",
                "REQUEST_CONTENT_TYPE_UNSUPPORTED",
                status=415,
            )
        media_type = str(content_type_headers[0] or "").split(";", 1)[0].strip().lower()
        route = urlparse(self.path).path
        upload_media_types: frozenset[str] | None = None
        if route == "/api/import-uploads":
            upload_media_types = DIRECT_IMPORT_UPLOAD_MEDIA_TYPES
        elif route in MULTIPART_UPLOAD_ROUTES:
            upload_media_types = frozenset({"multipart/form-data"})
        elif route.startswith("/api/import-folder-copies/"):
            relative_route = route.removeprefix("/api/import-folder-copies/")
            parts = [part for part in relative_route.split("/") if part]
            if len(parts) == 2 and parts[1] == "files":
                upload_media_types = frozenset({"application/octet-stream"})
        allowed_media_types = upload_media_types or frozenset({"application/json"})
        if media_type not in allowed_media_types:
            return self.reject_request(
                "请求体类型与当前接口不匹配",
                "REQUEST_CONTENT_TYPE_UNSUPPORTED",
                status=415,
            )
        self._request_media_type = media_type
        if upload_media_types is None and content_length > MAX_JSON_BODY_BYTES:
            return self.reject_request(
                f"JSON 请求体不能超过 {MAX_JSON_BODY_BYTES} 字节",
                "REQUEST_JSON_BODY_TOO_LARGE",
                status=413,
            )
        if upload_media_types is not None and content_length > MAX_UPLOAD_BODY_BYTES:
            return self.reject_request(
                f"上传请求体不能超过 {MAX_UPLOAD_BODY_BYTES} 字节",
                "REQUEST_UPLOAD_BODY_TOO_LARGE",
                status=413,
            )
        return True

    def send_request_body_error(self, error: Exception) -> bool:
        body_error = error
        if isinstance(error, TimeoutError):
            body_error = RequestBodyError(
                "读取请求体超时",
                "REQUEST_BODY_TIMEOUT",
                status=408,
            )
        if not isinstance(body_error, RequestBodyError):
            return False
        if not getattr(self, "_request_body_error_sent", False):
            self._request_body_error_sent = True
            self.close_connection = True
            self._unread_body = True
            self.send_json(
                {"error": str(body_error), "code": body_error.code},
                status=body_error.status,
            )
        return True

    def _read_json_request_body(self, length: int) -> Any:
        try:
            body_bytes = self.rfile.read(length) if length else b"{}"
        except TimeoutError as error:
            raise RequestBodyError("读取 JSON 请求体超时", "REQUEST_BODY_TIMEOUT", status=408) from error
        if length and len(body_bytes) != length:
            raise RequestBodyError("JSON 请求体不完整", "REQUEST_BODY_INCOMPLETE", status=400)
        try:
            body = body_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            raise RequestBodyError("JSON 请求体必须使用 UTF-8", "REQUEST_JSON_ENCODING_INVALID", status=400) from error
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as error:
            raise RequestBodyError("JSON 格式错误", "REQUEST_JSON_INVALID", status=400) from error
        if not isinstance(payload, dict):
            raise RequestBodyError(
                "JSON 请求体顶层必须是对象",
                "REQUEST_JSON_OBJECT_REQUIRED",
                status=400,
            )
        return payload

    def prepare_post_body(self) -> bool:
        if not self.validate_post_body_headers():
            return False
        length = int(getattr(self, "_request_content_length", 0) or 0)
        media_type = str(getattr(self, "_request_media_type", "") or "")
        if length == 0:
            self._json_body_cache = {}
            return True
        if media_type != "application/json":
            return True
        try:
            self._json_body_cache = self._read_json_request_body(length)
            return True
        except RequestBodyError as error:
            self.send_request_body_error(error)
            return False

    def workspace_scope_policy(self, route: str) -> str:
        method = str(getattr(self, "command", "GET") or "GET").upper()
        if method == "GET":
            if route == "/api/user-workspaces":
                return "none"
            if route == "/api/app-bootstrap":
                return "bootstrap"
            if (
                route.startswith("/api/user-workspaces/")
                and route.endswith("/members")
            ) or route == "/api/workspaces":
                return "user"
            return "full"
        if route == "/api/user-workspaces":
            return "none"
        if (
            route.startswith("/api/user-workspaces/")
            and route.endswith("/verify")
        ):
            return "none"
        if route.startswith("/api/user-workspaces/"):
            return "user"
        if route == "/api/workspaces" or route.startswith("/api/workspaces/"):
            return "user"
        return "full"

    def workspace_scope_header_values(self, name: str) -> list[str]:
        get_all = getattr(self.headers, "get_all", None)
        if callable(get_all):
            values = get_all(name) or []
        else:
            value = self.headers.get(name)
            values = [] if value is None else [value]
        return [str(value if value is not None else "") for value in values]

    def reject_workspace_scope(self, *, required: bool) -> bool:
        return self.reject_request(
            "请求必须明确提供工作区作用域"
            if required
            else "工作区作用域请求头无效",
            "WORKSPACE_SCOPE_REQUIRED" if required else "WORKSPACE_SCOPE_INVALID",
            status=400,
        )

    def validate_api_workspace_scope(self, route: str) -> bool:
        policy = self.workspace_scope_policy(route)
        self._request_user_workspace_key = ""
        self._request_workspace_key = ""
        if policy == "none":
            return True

        user_values = self.workspace_scope_header_values("X-BI-User-Workspace-Key")
        workspace_values = (
            self.workspace_scope_header_values("X-BI-Workspace-Key")
            if policy in {"full", "bootstrap"}
            else []
        )
        if policy == "bootstrap" and not user_values and not workspace_values:
            return True
        if len(user_values) > 1 or len(workspace_values) > 1:
            return self.reject_workspace_scope(required=False)

        user_workspace_key = str(user_values[0] if user_values else "").strip().lower()
        workspace_key = str(workspace_values[0] if workspace_values else "").strip().lower()
        if user_values and not WORKSPACE_KEY_PATTERN.fullmatch(user_workspace_key):
            return self.reject_workspace_scope(required=False)
        if workspace_values and not WORKSPACE_KEY_PATTERN.fullmatch(workspace_key):
            return self.reject_workspace_scope(required=False)
        if not user_values or (policy in {"full", "bootstrap"} and not workspace_values):
            return self.reject_workspace_scope(required=True)

        if policy == "user":
            if route.startswith("/api/user-workspaces/"):
                relative_route = route.removeprefix("/api/user-workspaces/")
                route_user_workspace_key = unquote(relative_route.split("/", 1)[0]).strip().lower()
                if (
                    not WORKSPACE_KEY_PATTERN.fullmatch(route_user_workspace_key)
                    or route_user_workspace_key != user_workspace_key
                ):
                    return self.reject_workspace_scope(required=False)
            self._request_user_workspace_key = user_workspace_key
            return True

        try:
            registry = load_workspace_registry(ROOT, DB_PATH)
        except ValueError:
            return self.reject_workspace_scope(required=False)
        user_workspace = next(
            (
                item
                for item in registry.get("userWorkspaces", [])
                if isinstance(item, dict) and item.get("key") == user_workspace_key
            ),
            None,
        )
        workspace = next(
            (
                item
                for item in registry.get("workspaces", [])
                if isinstance(item, dict) and item.get("key") == workspace_key
            ),
            None,
        )
        if (
            user_workspace is None
            or workspace is None
            or workspace.get("userWorkspaceKey") != user_workspace_key
            or (
                policy == "full"
                and (
                    user_workspace.get("status") != "active"
                    or workspace.get("status") != "active"
                )
            )
        ):
            return self.reject_workspace_scope(required=False)
        self._request_user_workspace_key = user_workspace_key
        self._request_workspace_key = workspace_key
        return True

    def requested_user_workspace_key(self) -> str:
        validated = str(getattr(self, "_request_user_workspace_key", "") or "")
        if validated:
            return validated
        raw_value = self.headers.get("X-BI-User-Workspace-Key")
        return "" if raw_value is None else str(raw_value).strip().lower()

    def requested_workspace_key(self) -> str:
        validated = str(getattr(self, "_request_workspace_key", "") or "")
        if validated:
            return validated
        raw_value = self.headers.get("X-BI-Workspace-Key")
        return "" if raw_value is None else str(raw_value).strip().lower()

    def close_connection_with_unread_body(self) -> None:
        """Prevent an authentication rejection body from becoming the next request line."""

        if str(getattr(self, "command", "")).upper() in {"POST", "PUT", "PATCH"}:
            self.close_connection = True
            self._unread_body = True

    def authorize_user_workspace(self, user_workspace_key: str, *, send_error: bool = True) -> bool:
        try:
            user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
        except ValueError as error:
            if send_error:
                self.close_connection_with_unread_body()
                self.send_json({"error": str(error), "userWorkspaceKey": user_workspace_key}, status=400)
            return False
        if not user_workspace_password_required(ROOT, user_workspace_key):
            self._request_actor = "local-owner"
            self._request_role = "owner"
            return True
        token = str(self.headers.get("X-BI-User-Workspace-Token") or "").strip()
        identity = user_workspace_session_identity(user_workspace_key, token)
        if identity:
            self._request_actor, self._request_role = identity
            return True
        if send_error:
            self.close_connection_with_unread_body()
            self.send_json({
                "error": "用户工作区需要密码验证",
                "code": "USER_WORKSPACE_AUTH_REQUIRED",
                "userWorkspaceKey": user_workspace_key,
            }, status=401)
        return False

    def activate_request_workspace(self) -> bool:
        user_workspace_key = self.requested_user_workspace_key()
        workspace_key = self.requested_workspace_key()
        if not user_workspace_key or not workspace_key:
            return self.reject_workspace_scope(required=True)
        if (
            not WORKSPACE_KEY_PATTERN.fullmatch(user_workspace_key)
            or not WORKSPACE_KEY_PATTERN.fullmatch(workspace_key)
        ):
            return self.reject_workspace_scope(required=False)
        return self.activate_workspace_context(user_workspace_key, workspace_key)

    def activate_workspace_context(self, user_workspace_key: str, workspace_key: str) -> bool:
        self.clear_workspace_context()
        if not self.authorize_user_workspace(user_workspace_key):
            return False
        try:
            user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
            if user_workspace.get("status") != "active":
                raise ValueError("用户工作区已归档，不能激活数据环境")
            workspace, database_path = resolve_workspace_storage_path(
                ROOT,
                DB_PATH,
                workspace_key,
                expected_user_workspace_key=user_workspace_key,
            )
        except ValueError as error:
            self.close_connection_with_unread_body()
            self.send_json({"error": str(error), "workspaceKey": workspace_key}, status=400)
            return False
        try:
            descriptor = WorkspaceStorageDescriptor(
                engine=str(workspace.get("storageEngine") or ""),
                database_path=database_path,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
            )
            require_duckdb_workspace_descriptor(descriptor, operation="激活业务工作区")
        except (StorageEngineError, ValueError) as error:
            self.close_connection_with_unread_body()
            self.send_json(
                {
                    "error": str(error),
                    "code": str(getattr(error, "code", "STORAGE_ENGINE_ERROR")),
                    "workspaceKey": workspace_key,
                },
                status=409,
            )
            return False
        settings = load_settings_state(ROOT, DB_PATH, user_workspace_key, workspace_key)
        self._workspace_context_tokens = [
            (ACTIVE_USER_WORKSPACE_KEY, ACTIVE_USER_WORKSPACE_KEY.set(user_workspace_key)),
            (ACTIVE_WORKSPACE_KEY, ACTIVE_WORKSPACE_KEY.set(workspace_key)),
            (ACTIVE_WORKSPACE_DB_PATH, ACTIVE_WORKSPACE_DB_PATH.set(database_path)),
            (
                ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR,
                ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.set(descriptor),
            ),
            (ACTIVE_WORKSPACE_INFO, ACTIVE_WORKSPACE_INFO.set(workspace)),
        ]
        web_agent_context_manager = activate_configured_web_agent_context(
            settings["effective"]["domainEnhancementPackKey"],
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        )
        web_agent_context_manager.__enter__()
        self._web_agent_context_manager = web_agent_context_manager
        return True

    @EQUIVALENCE_IDLE.foreground
    def do_GET(self):
        if not self.validate_local_request_boundary():
            return
        parsed_url = urlparse(self.path)
        route = parsed_url.path
        query = parse_qs(parsed_url.query)
        if route in {"", "/", "/index.html"}:
            self.send_app_index()
            return
        if route == "/favicon.svg" or route.startswith("/assets/"):
            super().do_GET()
            return
        if route.startswith("/api/") and not self.validate_api_workspace_scope(route):
            return
        if route == "/api/user-workspaces":
            self.send_user_workspaces()
            return
        if route == "/api/app-bootstrap":
            self.send_app_bootstrap()
            return
        if route.startswith("/api/user-workspaces/") and route.endswith("/members"):
            user_workspace_key = unquote(route.removeprefix("/api/user-workspaces/").removesuffix("/members"))
            with user_workspace_operation_lifecycle(ROOT, DB_PATH, user_workspace_key):
                try:
                    user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
                except ValueError as error:
                    self.send_json({"error": str(error)}, status=404)
                    return
                if user_workspace.get("status") != "active":
                    self.send_json({"error": "用户工作区已归档"}, status=409)
                    return
                with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                    self.send_user_workspace_members(user_workspace_key)
            return
        if route == "/api/workspaces":
            user_workspace_key = self.requested_user_workspace_key()
            with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                targets = registered_web_agent_targets(user_workspace_key)
                with web_agent_lifecycle_stack(targets):
                    self.send_workspaces()
            return
        if not route.startswith("/api/"):
            super().do_GET()
            return

        user_workspace_key = self.requested_user_workspace_key()
        workspace_key = self.requested_workspace_key()
        if route.startswith("/api/operations/"):
            if not self.activate_workspace_context(user_workspace_key, workspace_key):
                return
            operation_key = unquote(route.removeprefix("/api/operations/"))
            self.send_operation_receipt(operation_key)
            return
        if route.startswith("/api/import-jobs/"):
            # Import polling is a control-plane read.  Do not wait for the
            # workspace write lifecycle while a large staging/commit operation
            # owns it.  Context activation still enforces the authenticated
            # user-workspace + sandbox pair, and the job row is scoped again by
            # both keys in send_persistent_import_job().  Successful terminal
            # refreshes acquire the canonical write/WebAgent lock order there.
            if not self.activate_workspace_context(user_workspace_key, workspace_key):
                return
            job_key = unquote(route.removeprefix("/api/import-jobs/"))
            self.send_persistent_import_job(job_key)
            return
        if workspace_get_requires_write_lifecycle(route):
            if not self.activate_workspace_context(user_workspace_key, workspace_key):
                return
            with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
                if not self.activate_workspace_context(user_workspace_key, workspace_key):
                    return
                with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                    with web_agent_lifecycle_lock(
                        active_db_path(),
                        user_workspace_key,
                        workspace_key,
                    ):
                        self._dispatch_workspace_GET(route, query)
            return
        with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
            if not self.activate_workspace_context(user_workspace_key, workspace_key):
                return
            with web_agent_lifecycle_lock(
                active_db_path(),
                user_workspace_key,
                workspace_key,
            ):
                self._dispatch_workspace_GET(route, query)

    def _dispatch_workspace_GET(self, route: str, query: dict[str, list[str]]) -> None:
        if route == "/api/import-batches":
            try:
                batch = None
                if self.request_role() in {"owner", "editor"}:
                    with open_import_control_connection(read_only=True) as connection:
                        batch = pending_first_import_batch(
                            connection, active_user_workspace_key(), active_workspace_key(),
                            actor=self.request_actor(), role=self.request_role(), source="frontend",
                        )
                self.send_json({"batch": batch})
            except Exception as error:
                self.send_import_runtime_error(error)
            return
        if route == "/api/apparel-review-plan":
            self.apparel_review_plan_request(write=False)
            return
        if route == "/api/workspace-snapshots":
            self.send_workspace_snapshots()
            return
        if route in ("/api/field-equivalences", "/api/field-equivalences/export", "/api/field-equivalences/matches"):
            scope = (active_user_workspace_key(), active_workspace_key())
            EQUIVALENCE_IDLE.register(scope)
            try:
                with open_connection() as connection:
                    if route.endswith("/export"):
                        result = equivalence_actions.export(connection, (query.get("revision") or [None])[0])
                    elif route.endswith("/matches"):
                        result = equivalence_actions.suggestions(connection, (query.get("target") or [""])[0], (query.get("source") or [""])[0])
                    else:
                        result = equivalence_actions.state(connection)
                if route == "/api/field-equivalences":
                    result["progress"]["status"] = EQUIVALENCE_IDLE.status(scope)
                self.send_json(result)
            except ValueError as error:
                self.send_json({"error": str(error)}, status=400)
            return
        if route == "/api/dashboard-data":
            EQUIVALENCE_IDLE.register((active_user_workspace_key(), active_workspace_key()))
            self.send_dashboard_data()
            return
        if route == "/api/config-export":
            self.send_config_export()
            return
        if route == "/api/system-status":
            self.send_system_status()
            return
        if route == "/api/dashboard-versions":
            self.send_dashboard_versions(str((query.get("dashboardKey") or ["default"])[0]), query.get("previewVersionId"))
            return
        if route == "/api/relationship-validation-history":
            self.send_relationship_validation_history(str((query.get("relationKey") or [""])[0]))
            return
        if route == "/api/query-diagnostics":
            self.send_query_diagnostics()
            return
        if route == "/api/audit-events":
            self.send_audit_events()
            return
        if route == "/api/preferences":
            self.send_preferences()
            return
        if route == "/api/domain-enhancement-impact":
            self.send_domain_enhancement_impact(query)
            return
        if route == "/api/web-agent/session":
            self.send_web_agent_session(query)
            return
        if route == "/api/web-agent/runs":
            self.send_web_agent_runs(query)
            return
        if route.startswith("/api/web-agent/runs/"):
            run_key = unquote(route.removeprefix("/api/web-agent/runs/"))
            self.send_web_agent_run(run_key, query)
            return
        if route == "/api/business-knowledge":
            self.send_business_knowledge(query)
            return
        if route == "/api/chart-capabilities":
            self.send_json({"chartCapabilities": load_chart_capabilities()})
            return
        if route == "/api/talent-map":
            self.send_talent_map()
            return
        if route == "/api/douyin-auth":
            self.send_douyin_auth()
            return
        if route == "/api/douyin-auth/qr-status":
            self.send_douyin_qr_status()
            return
        if route == "/api/jushuitan-rpa":
            self.send_jushuitan_rpa()
            return
        super().do_GET()

    def do_HEAD(self):
        if not self.validate_local_request_boundary():
            return
        route = urlparse(self.path).path
        if route in {"", "/", "/index.html"}:
            self.send_app_index(include_body=False)
            return
        if route == "/favicon.svg" or route.startswith("/assets/"):
            super().do_HEAD()
            return
        super().do_HEAD()

    def send_app_index(self, include_body: bool = True) -> None:
        index_path = DASHBOARD_DIR / "index.html"
        if not index_path.exists():
            self.send_error(404, "index.html not found")
            return
        body = index_path.read_bytes()
        if b'<script id="bi-scoped-theme-bootstrap">' not in body:
            # Older official builds may still read an unscoped browser cache.
            html_text = body.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            bootstrap_script = self.build_theme_bootstrap_script()
            if "<head>" in html_text:
                html_text = html_text.replace("<head>", f"<head>\n    {bootstrap_script}", 1)
            elif "</title>" in html_text:
                html_text = html_text.replace("</title>", f"</title>\n    {bootstrap_script}", 1)
            elif "</head>" in html_text:
                html_text = html_text.replace("</head>", f"{bootstrap_script}\n  </head>", 1)
            body = html_text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        if not include_body and self.headers.get("X-ABCD-Restart-Probe") == "1":
            busy = EQUIVALENCE_IDLE.foreground_count or equivalence_business_busy()
            self.send_header("X-ABCD-Restart-State", "busy" if busy else "idle")
        self.end_headers()
        if include_body:
            self.wfile.write(body)

    def build_theme_bootstrap_script(self) -> str:
        fallback_tokens = DEFAULT_THEME_PALETTE["tokens"]
        initial_bg = str(fallback_tokens["bg"])
        initial_text = str(fallback_tokens["text"])
        initial_color_scheme = str(DEFAULT_THEME_PALETTE["mode"])
        return f"""<style id="bi-initial-theme-style">
      html {{
        min-width: 0;
        min-height: 100%;
        background: var(--bi-bg, {initial_bg});
        color: var(--bi-text, {initial_text});
        color-scheme: {initial_color_scheme};
      }}

      body,
      #root {{
        min-width: 0;
        min-height: 100%;
        background: var(--bi-bg, {initial_bg});
        color: var(--bi-text, {initial_text});
      }}

      body {{
        margin: 0;
      }}
    </style>
    <script>
      (function() {{
        var theme = null;
        try {{
          if (window.localStorage) {{
            var keyPattern = /^[a-z0-9][a-z0-9_-]{{0,63}}$/;
            var rawUserKey = window.localStorage.getItem('biActiveUserWorkspaceKey');
            var rawWorkspaceKey = window.localStorage.getItem('biActiveWorkspaceKey');
            var pinned = window.history.state?.biScope;
            if (pinned !== undefined) {{
              if (!Array.isArray(pinned) || pinned.length !== 2 || !pinned.every(function(k) {{ return typeof k === 'string' && keyPattern.test(k); }})) return;
              rawUserKey = pinned[0]; rawWorkspaceKey = pinned[1];
            }}
            var userKey = (rawUserKey === null ? 'user-main' : rawUserKey).trim().toLowerCase();
            var workspaceKey = (rawWorkspaceKey === null ? 'main' : rawWorkspaceKey).trim().toLowerCase();
            if (keyPattern.test(userKey) && keyPattern.test(workspaceKey)) {{
              theme = JSON.parse(window.localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey) || 'null');
            }}
          }}
          if (!theme || !theme.tokens) return;
          var root = document.documentElement;
          var mode = theme.mode === 'dark' ? 'dark' : 'light';
          var map = {{
            bg: '--bi-bg',
            surface: '--bi-surface',
            panel: '--bi-panel',
            soft: '--bi-accent-soft',
            selected: '--bi-accent-tint',
            border: '--bi-border',
            text: '--bi-text',
            muted: '--bi-muted',
            primary: '--bi-accent',
            primaryHover: '--bi-accent-strong',
            railActive: '--bi-rail-active',
            railTop: '--bi-rail-top',
            railMid: '--bi-rail-mid',
            railBottom: '--bi-rail-bottom'
          }};
          function syncBodyTheme() {{
            if (!document.body) return;
            document.body.setAttribute('theme-mode', mode);
            if (theme.tokens.bg) document.body.style.backgroundColor = theme.tokens.bg;
            if (theme.tokens.text) document.body.style.color = theme.tokens.text;
          }}
          root.dataset.biThemeMode = mode;
          root.dataset.biThemeKey = theme.themeKey || '';
          root.style.colorScheme = mode;
          if (theme.tokens.bg) root.style.backgroundColor = theme.tokens.bg;
          if (theme.tokens.text) root.style.color = theme.tokens.text;
          syncBodyTheme();
          if (!document.body) document.addEventListener('DOMContentLoaded', syncBodyTheme, {{ once: true }});
          Object.keys(map).forEach(function(key) {{
            if (theme.tokens[key]) root.style.setProperty(map[key], theme.tokens[key]);
          }});
          if (theme.tokens.primary) {{
            root.style.setProperty('--semi-color-primary', theme.tokens.primary);
            root.style.setProperty('--semi-color-link', theme.tokens.primary);
          }}
          if (theme.tokens.primaryHover) {{
            root.style.setProperty('--bi-accent-deep', theme.tokens.primaryHover);
            root.style.setProperty('--semi-color-primary-hover', theme.tokens.primaryHover);
            root.style.setProperty('--semi-color-primary-active', theme.tokens.primaryHover);
          }}
          if (theme.tokens.selected) {{
            root.style.setProperty('--bi-selected', theme.tokens.selected);
            root.style.setProperty('--semi-color-primary-light-default', theme.tokens.selected);
            root.style.setProperty('--semi-color-primary-light-hover', theme.tokens.selected);
          }}
          if (theme.tokens.soft) root.style.setProperty('--semi-color-primary-light-active', theme.tokens.soft);
          if (theme.tokens.primary && theme.tokens.border) {{
            root.style.setProperty('--bi-accent-border', 'color-mix(in srgb, ' + theme.tokens.primary + ' 45%, ' + theme.tokens.border + ')');
          }}
        }} catch (error) {{}}
      }})();
    </script>"""

    @EQUIVALENCE_IDLE.foreground
    def do_POST(self):
        if not self.validate_local_request_boundary():
            return
        route = urlparse(self.path).path
        if route.startswith("/api/") and not self.validate_api_workspace_scope(route):
            return
        if not self.prepare_post_body():
            return
        if route == "/api/user-workspaces":
            self._dispatch_POST()
            return
        body = getattr(self, "_json_body_cache", None)
        archive_requested = isinstance(body, dict) and str(body.get("action") or "").strip().lower() == "archive"
        if route.startswith("/api/user-workspaces/"):
            relative_route = route.removeprefix("/api/user-workspaces/")
            user_workspace_key = unquote(relative_route.split("/", 1)[0])
            if archive_requested and "/" not in relative_route:
                with web_agent_archive_publication(user_workspace_key) as publication:
                    self._dispatch_POST(archive_publication=publication)
                return
            with user_workspace_operation_lifecycle(
                ROOT,
                DB_PATH,
                user_workspace_key,
            ):
                is_lifecycle_request = "/" not in relative_route
                if not is_lifecycle_request:
                    try:
                        user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
                    except ValueError as error:
                        self.send_json({"error": str(error)}, status=404)
                        return
                    if user_workspace.get("status") != "active":
                        self.send_json({"error": "用户工作区已归档"}, status=409)
                        return
                with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                    self._dispatch_POST()
            return
        if route == "/api/workspaces" or route.startswith("/api/workspaces/"):
            user_workspace_key = self.requested_user_workspace_key()
            if route == "/api/workspaces":
                lifecycle = user_workspace_operation_lifecycle(
                    ROOT,
                    DB_PATH,
                    user_workspace_key,
                )
            else:
                relative_route = route.removeprefix("/api/workspaces/")
                target_workspace_key = unquote(relative_route.split("/", 1)[0])
                if (
                    archive_requested
                    and "/" not in relative_route
                    and WORKSPACE_KEY_PATTERN.fullmatch(target_workspace_key.strip().lower())
                ):
                    with web_agent_archive_publication(user_workspace_key, target_workspace_key) as publication:
                        self._dispatch_POST(archive_publication=publication)
                    return
                lifecycle = workspace_dangerous_operation_lifecycle(
                    ROOT,
                    user_workspace_key,
                    target_workspace_key,
                )
            with lifecycle:
                with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                    self._dispatch_POST()
            return
        if not route.startswith("/api/"):
            self._dispatch_POST()
            return

        user_workspace_key = self.requested_user_workspace_key()
        workspace_key = self.requested_workspace_key()
        if (
            (route.startswith("/api/operations/") and route.endswith("/cancel"))
            or (route.startswith("/api/import-jobs/") and route.endswith("/cancel"))
            or route == "/api/import-jobs"
        ):
            # Import intent creation and cancellation are control-plane
            # requests.  An active worker may own the workspace write lock for
            # staging, so waiting here would make the queue/cancel API stall
            # behind the work it is meant to observe or interrupt.  Scope,
            # membership and role are still revalidated before the short
            # durable job-control transaction.
            if self.activate_workspace_context(user_workspace_key, workspace_key):
                self._dispatch_POST(workspace_context_active=True)
            return
        if not self.activate_workspace_context(user_workspace_key, workspace_key):
            return
        lifecycle = (
            workspace_dangerous_operation_lifecycle(ROOT, user_workspace_key, workspace_key)
            if workspace_post_is_dangerous(route)
            else workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key)
        )
        with lifecycle:
            if not self.activate_workspace_context(user_workspace_key, workspace_key):
                return
            with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                with web_agent_lifecycle_lock(
                    active_db_path(),
                    user_workspace_key,
                    workspace_key,
                ):
                    self._dispatch_POST(workspace_context_active=True)

    def _dispatch_POST(
        self,
        *,
        workspace_context_active: bool = False,
        archive_publication: WorkspaceArchivePublication | None = None,
    ):
        route = urlparse(self.path).path
        if route == "/api/user-workspaces":
            self.create_user_workspace_entry()
            return
        if route.startswith("/api/user-workspaces/") and route.endswith("/verify"):
            user_workspace_key = unquote(route.removeprefix("/api/user-workspaces/").removesuffix("/verify"))
            self.verify_user_workspace_entry(user_workspace_key)
            return
        if route.startswith("/api/user-workspaces/") and route.endswith("/password"):
            user_workspace_key = unquote(route.removeprefix("/api/user-workspaces/").removesuffix("/password"))
            self.update_user_workspace_password(user_workspace_key)
            return
        if route.startswith("/api/user-workspaces/") and route.endswith("/members"):
            user_workspace_key = unquote(route.removeprefix("/api/user-workspaces/").removesuffix("/members"))
            self.update_user_workspace_member_entry(user_workspace_key)
            return
        if route.startswith("/api/user-workspaces/"):
            user_workspace_key = unquote(route.removeprefix("/api/user-workspaces/"))
            self.update_user_workspace_entry(user_workspace_key, archive_publication=archive_publication)
            return
        if route == "/api/workspaces":
            self.create_workspace_entry()
            return
        if route.startswith("/api/workspaces/"):
            workspace_key = unquote(route.removeprefix("/api/workspaces/"))
            self.update_workspace_entry(workspace_key, archive_publication=archive_publication)
            return
        if (
            route.startswith("/api/")
            and not workspace_context_active
            and not self.activate_request_workspace()
        ):
            return
        viewer_allowed_post = route in {
            "/api/web-agent/runs",
            "/api/web-agent/session",
            "/api/business-context/preview",
            "/api/formula-preview",
            "/api/formula-suggest",
            "/api/relationship-preview",
            "/api/relationship-query",
            "/api/trade-reconciliation",
            "/api/trade-evidence",
            "/api/apparel-metrics",
            "/api/table-duplicates/analyze",
            "/api/field-profiles/history",
            "/api/table-query",
        } or (route.startswith("/api/web-agent/runs/") and route.endswith("/cancel")) \
            or (route.startswith("/api/operations/") and route.endswith("/cancel"))
        if self.request_role() == "viewer" and not viewer_allowed_post:
            self.close_connection_with_unread_body()
            self.send_json({"error": "查看者没有写入权限", "code": "WORKSPACE_ROLE_FORBIDDEN"}, status=403)
            return
        if route == "/api/apparel-followup":
            self.save_review_followup()
            return
        if route == "/api/apparel-review-plan":
            self.apparel_review_plan_request(write=True)
            return
        if route == "/api/workspace-snapshots":
            self.create_workspace_snapshot_entry()
            return
        if route.startswith("/api/workspace-snapshots/"):
            relative_route = route.removeprefix("/api/workspace-snapshots/")
            parts = [unquote(part) for part in relative_route.split("/") if part]
            if len(parts) == 2 and parts[1] == "verify":
                self.verify_workspace_snapshot_entry(parts[0])
                return
            if len(parts) == 2 and parts[1] == "restore":
                self.restore_workspace_snapshot_entry(parts[0])
                return
            self.send_json({"error": "未知的恢复点操作"}, status=404)
            return
        if route == "/api/douyin-auth":
            self.update_douyin_auth()
            return
        if route == "/api/douyin-auth/finalize":
            self.finalize_douyin_auth()
            return
        if route == "/api/douyin-auth/start-qr":
            self.start_douyin_qr_auth()
            return
        if route == "/api/douyin-auth/phone":
            self.submit_douyin_phone_auth()
            return
        if route == "/api/douyin-auth/sms":
            self.submit_douyin_sms_auth()
            return
        if route == "/api/douyin-auth/risk-sms-start":
            self.start_douyin_risk_sms_auth()
            return
        if route == "/api/douyin-auth/risk-sms-resend":
            self.resend_douyin_risk_sms_auth()
            return
        if route == "/api/douyin-auth/show-qr":
            self.show_douyin_qr_auth()
            return
        if route == "/api/douyin-auth/toggle-browser":
            self.toggle_douyin_browser_auth()
            return
        if route == "/api/douyin-auth/stop-qr":
            self.stop_douyin_qr_auth()
            return
        if route == "/api/talent-map/sync-douyin":
            self.sync_douyin_talent_map()
            return
        if route == "/api/talent-map/sync-table":
            self.sync_table_talent_map()
            return
        if route == "/api/talent-map/resolve-conflicts":
            self.resolve_talent_sync_conflicts()
            return
        if route == "/api/talent-map/import-preview":
            self.preview_talent_map_file()
            return
        if route == "/api/talent-map/import":
            self.import_talent_map_file()
            return
        if route == "/api/talent-map/cleanup-source":
            self.cleanup_talent_source()
            return
        if route == "/api/talent-map":
            self.update_talent_maps()
            return
        if route == "/api/jushuitan-rpa/config":
            self.update_jushuitan_rpa_config()
            return
        if route == "/api/jushuitan-rpa/dry-run":
            self.dry_run_jushuitan_rpa()
            return
        if route == "/api/jushuitan-rpa/start":
            self.start_jushuitan_rpa()
            return
        if route == "/api/jushuitan-rpa/continue":
            self.continue_jushuitan_rpa()
            return
        if route == "/api/preferences":
            self.update_preferences()
            return
        if route == "/api/llm-config":
            self.update_llm_config()
            return
        if route == "/api/theme-palettes":
            self.update_theme_palette()
            return
        if route == "/api/table-views":
            self.create_table_view()
            return
        if route == "/api/import-uploads":
            self.create_persistent_import_upload()
            return
        if route == "/api/import-folder-copies":
            self.create_import_folder_copy_entry()
            return
        if route.startswith("/api/import-folder-copies/"):
            relative_route = route.removeprefix("/api/import-folder-copies/")
            parts = [unquote(part) for part in relative_route.split("/") if part]
            if len(parts) == 2 and parts[1] == "from-upload":
                self.copy_import_folder_upload(parts[0])
                return
            if len(parts) == 2 and parts[1] == "files":
                self.upload_import_folder_copy_file(parts[0])
                return
            if len(parts) == 2 and parts[1] == "complete":
                self.complete_import_folder_copy_entry(parts[0])
                return
            if len(parts) == 2 and parts[1] == "cancel":
                self.cancel_import_folder_copy_entry(parts[0])
                return
            self.close_connection_with_unread_body()
            self.send_json({"error": "未知的文件夹副本操作"}, status=404)
            return
        if route in ("/api/grouped-import/preview", "/api/grouped-import/apply"):
            self.grouped_first_import(route.endswith("/preview"))
            return
        if route == "/api/import-batches":
            self.reserve_first_import_batch_entry()
            return
        if route.startswith("/api/import-batches/"):
            relative_route = route.removeprefix("/api/import-batches/")
            parts = [unquote(part) for part in relative_route.split("/") if part]
            if len(parts) == 2 and parts[1] == "complete":
                self.finish_first_import_batch_entry(parts[0], complete_first_import_batch)
                return
            if len(parts) == 2 and parts[1] == "cancel":
                self.finish_first_import_batch_entry(parts[0], cancel_first_import_batch)
                return
            self.close_connection_with_unread_body()
            self.send_json({"error": "未知的批量首次导入操作"}, status=404)
            return
        if route == "/api/import-jobs":
            self.create_persistent_import_job()
            return
        if route.startswith("/api/import-jobs/"):
            relative_route = route.removeprefix("/api/import-jobs/")
            parts = [unquote(part) for part in relative_route.split("/") if part]
            if len(parts) == 2 and parts[1] == "commit":
                self.commit_persistent_import_job(parts[0])
                return
            if len(parts) == 2 and parts[1] == "cancel":
                self.cancel_persistent_import_job(parts[0])
                return
            if len(parts) == 1:
                self.delete_import_job_log(parts[0])
                return
            self.send_json({"error": "未知的导入任务操作"}, status=404)
            return
        if route in {"/api/import-data", "/api/module-import"}:
            # These multipart endpoints executed a second, synchronous import
            # stack.  Do not consume or parse the legacy body: close this HTTP
            # connection and direct every client to upload/job/staging.
            self.close_connection_with_unread_body()
            self.send_json({
                "error": "该同步导入端点已移除，请使用持久导入任务接口",
                "code": "LEGACY_IMPORT_ENDPOINT_REMOVED",
                "replacement": {
                    "upload": "POST /api/import-uploads",
                    "createJob": "POST /api/import-jobs",
                    "status": "GET /api/import-jobs/{jobKey}",
                },
            }, status=410)
            return
        if route == "/api/dashboards":
            self.create_dashboard()
            return
        if route == "/api/dashboard-modules":
            self.save_dashboard_modules()
            return
        if route == "/api/dashboard-versions/restore":
            self.restore_dashboard_version_entry()
            return
        if route == "/api/indexes":
            self.create_index()
            return
        if route == "/api/config-apply":
            self.apply_config_export()
            return
        if route.startswith("/api/dashboards/"):
            dashboard_key = unquote(route.removeprefix("/api/dashboards/"))
            self.update_dashboard(dashboard_key)
            return
        if route == "/api/relationship-preview":
            self.preview_relationship()
            return
        if route == "/api/field-profiles/analyze":
            self.analyze_field_profiles()
            return
        if route == "/api/field-profiles/history":
            self.field_profile_history()
            return
        if route in ("/api/auxiliary-tables/options", "/api/auxiliary-tables/preview", "/api/auxiliary-tables/apply"):
            self.auxiliary_templates(route.rsplit("/", 1)[1])
            return
        if route in ("/api/business-template/versions", "/api/business-template/preview", "/api/business-template/apply"):
            self.business_template(route.rsplit("/", 1)[1])
            return
        if route == "/api/field-checks":
            self.check_source_field()
            return
        if route in ("/api/field-equivalences/preview", "/api/field-equivalences/apply"):
            self.update_field_equivalence(route.endswith("/preview"))
            return
        if route == "/api/relationship-recommendations":
            self.recommend_relationship_candidates()
            return
        if route == "/api/relationship-query":
            self.query_relationship()
            return
        if route in ("/api/trade-evidence", "/api/trade-evidence/export"):
            self.trade_evidence(export=route.endswith("/export"))
            return
        if route in ("/api/trade-adjustment/preview", "/api/trade-adjustment/apply"):
            self.trade_adjustment(apply=route.endswith("/apply"))
            return
        if route == "/api/trade-reconciliation":
            self.reconcile_trade()
            return
        if route == "/api/apparel-metrics":
            self.query_apparel_metrics()
            return
        if route == "/api/table-query":
            self.query_table()
            return
        if route == "/api/table-duplicates/analyze":
            self.analyze_table_duplicates()
            return
        if route.startswith("/api/operations/") and route.endswith("/cancel"):
            operation_key = unquote(route.removeprefix("/api/operations/").removesuffix("/cancel"))
            self.cancel_operation(operation_key)
            return
        if route == "/api/formula-preview":
            self.preview_formula()
            return
        if route == "/api/web-agent/runs":
            self.create_web_agent_run()
            return
        if route.startswith("/api/web-agent/runs/") and route.endswith("/cancel"):
            run_key = unquote(route.removeprefix("/api/web-agent/runs/").removesuffix("/cancel"))
            self.cancel_web_agent_run(run_key)
            return
        if route == "/api/web-agent/session":
            self.update_web_agent_session()
            return
        if route == "/api/business-context/preview":
            self.preview_business_context()
            return
        if route == "/api/business-knowledge":
            self.create_business_knowledge()
            return
        if route.startswith("/api/business-knowledge/"):
            knowledge_key = unquote(route.removeprefix("/api/business-knowledge/"))
            self.update_business_knowledge(knowledge_key)
            return
        if route == "/api/formula-suggest":
            self.suggest_formula()
            return
        if route.startswith("/api/table-fields/"):
            table_key = unquote(route.removeprefix("/api/table-fields/"))
            self.update_table_fields(table_key)
            return
        if route.startswith("/api/calculated-fields/"):
            table_key = unquote(route.removeprefix("/api/calculated-fields/"))
            self.update_calculated_fields(table_key)
            return
        if route.startswith("/api/metric-formulas/"):
            table_key = unquote(route.removeprefix("/api/metric-formulas/"))
            self.update_metric_formulas(table_key)
            return
        if route == "/api/relationships":
            self.save_relationship()
            return
        if route == "/api/connectors":
            self.save_connector()
            return
        if route.startswith("/api/connectors/") and route.endswith("/sync"):
            connector_key = unquote(route.removeprefix("/api/connectors/").removesuffix("/sync"))
            self.sync_connector(connector_key)
            return
        if route.startswith("/api/relationships/"):
            relation_key = unquote(route.removeprefix("/api/relationships/"))
            self.update_relationship(relation_key)
            return
        if route.startswith("/api/connectors/"):
            connector_key = unquote(route.removeprefix("/api/connectors/"))
            self.update_connector(connector_key)
            return
        if route.startswith("/api/navigation/"):
            module_key = unquote(route.removeprefix("/api/navigation/"))
            self.update_navigation(module_key)
            return
        if route.startswith("/api/table-views/"):
            view_key = unquote(route.removeprefix("/api/table-views/"))
            self.update_table_view(view_key)
            return
        if route.startswith("/api/import-jobs/"):
            job_key = unquote(route.removeprefix("/api/import-jobs/"))
            self.delete_import_job_log(job_key)
            return
        if route.startswith("/api/talent-map/"):
            talent_id = unquote(route.removeprefix("/api/talent-map/"))
            self.update_talent_map(talent_id)
            return
        self.send_error(404, "Not found")

    def do_PUT(self):
        self.do_POST()

    def send_user_workspaces(self) -> None:
        try:
            requested_key = self.requested_user_workspace_key()
            user_workspaces = list_user_workspaces(ROOT, DB_PATH, include_archived=True)
            active_keys = {item["key"] for item in user_workspaces if item.get("status") == "active"}
            selected_key = requested_key if requested_key in active_keys else DEFAULT_USER_WORKSPACE_KEY
            self.send_json({
                "userWorkspaces": user_workspaces,
                "activeUserWorkspaceKey": selected_key,
                "defaultUserWorkspaceKey": DEFAULT_USER_WORKSPACE_KEY,
            })
        except ValueError as error:
            self.send_json({"error": str(error)}, status=500)

    def send_app_bootstrap(self) -> None:
        try:
            raw_requested_user_key = self.headers.get("X-BI-User-Workspace-Key")
            user_workspace_was_requested = raw_requested_user_key is not None
            requested_user_key = str(
                raw_requested_user_key
                if user_workspace_was_requested
                else DEFAULT_USER_WORKSPACE_KEY
            ).strip().lower()
            raw_requested_workspace_key = self.headers.get("X-BI-Workspace-Key")
            workspace_was_requested = raw_requested_workspace_key is not None
            requested_workspace_key = str(
                raw_requested_workspace_key if workspace_was_requested else ""
            ).strip().lower()
            for _ in range(3):
                user_workspaces = list_user_workspaces(ROOT, DB_PATH, include_archived=True)
                active_users = [item for item in user_workspaces if item.get("status") == "active"]
                active_user_keys = {item["key"] for item in active_users}
                if user_workspace_was_requested:
                    requested_user_workspace = next(
                        (item for item in user_workspaces if item.get("key") == requested_user_key),
                        None,
                    )
                    if requested_user_workspace is None:
                        self.send_json({
                            "error": f"用户工作区不存在：{requested_user_key}",
                            "code": "USER_WORKSPACE_NOT_FOUND",
                            "userWorkspaceKey": requested_user_key,
                        }, status=404)
                        return
                    if requested_user_workspace.get("status") != "active":
                        self.send_json({
                            "error": "用户工作区已归档",
                            "code": "USER_WORKSPACE_ARCHIVED",
                            "userWorkspaceKey": requested_user_key,
                        }, status=409)
                        return
                    selected_user_key = requested_user_key
                else:
                    selected_user_key = (
                        DEFAULT_USER_WORKSPACE_KEY
                        if DEFAULT_USER_WORKSPACE_KEY in active_user_keys
                        else str(active_users[0]["key"] if active_users else "")
                    )
                if not selected_user_key:
                    return
                try:
                    user_workspace = find_user_workspace(ROOT, DB_PATH, selected_user_key)
                except ValueError:
                    continue
                if user_workspace.get("status") != "active":
                    continue
                if not self.authorize_user_workspace(selected_user_key):
                    return
                workspaces = list_workspaces(ROOT, DB_PATH, selected_user_key)
                active_workspaces = [item for item in workspaces if item.get("status") == "active"]
                active_workspace_keys = {item["key"] for item in active_workspaces}
                default_workspace_key = str(user_workspace.get("defaultWorkspaceKey") or "")
                if default_workspace_key not in active_workspace_keys:
                    default_workspace_key = str(active_workspaces[0]["key"] if active_workspaces else "")
                if workspace_was_requested:
                    requested_workspace = next(
                        (item for item in workspaces if item.get("key") == requested_workspace_key),
                        None,
                    )
                    if requested_workspace is None:
                        self.send_json({
                            "error": f"工作区不存在：{requested_workspace_key}",
                            "code": "WORKSPACE_NOT_FOUND",
                            "workspaceKey": requested_workspace_key,
                        }, status=404)
                        return
                    if requested_workspace.get("status") != "active":
                        self.send_json({
                            "error": "工作区已归档",
                            "code": "WORKSPACE_ARCHIVED",
                            "workspaceKey": requested_workspace_key,
                        }, status=409)
                        return
                    selected_workspace_key = requested_workspace_key
                else:
                    selected_workspace_key = default_workspace_key
                if not selected_workspace_key:
                    return
                with workspace_operation_lifecycle(
                    ROOT,
                    selected_user_key,
                    selected_workspace_key,
                ):
                    if not self.activate_workspace_context(selected_user_key, selected_workspace_key):
                        return
                    selected_database_path = active_db_path()
                    with web_agent_lifecycle_stack(
                        [(selected_database_path, selected_user_key, selected_workspace_key)],
                        user_workspace_key=selected_user_key,
                    ):
                        if not self.activate_workspace_context(selected_user_key, selected_workspace_key):
                            return
                        dashboard_data = read_dashboard_payload()
                        EQUIVALENCE_IDLE.register((selected_user_key, selected_workspace_key))
                        self.send_json({
                            "userWorkspaceRegistry": {
                                "userWorkspaces": user_workspaces,
                                "activeUserWorkspaceKey": selected_user_key,
                                "defaultUserWorkspaceKey": DEFAULT_USER_WORKSPACE_KEY,
                            },
                            "workspaceRegistry": {
                                "workspaces": workspaces,
                                "activeWorkspaceKey": selected_workspace_key,
                                "defaultWorkspaceKey": default_workspace_key,
                                "activeUserWorkspaceKey": selected_user_key,
                            },
                            "session": {
                                "memberKey": self.request_actor(),
                                "role": self.request_role(),
                            },
                            "dashboardData": dashboard_data,
                        })
                        return
            self.send_json({"error": "工作区状态正在变化，请刷新后重试"}, status=409)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=500)

    def send_user_workspace_members(self, user_workspace_key: str) -> None:
        if not self.authorize_user_workspace(user_workspace_key):
            return
        if self.request_role() != "owner":
            self.send_json({"error": "只有用户工作区所有者可以查看成员"}, status=403)
            return
        try:
            members = list_user_workspace_members(ROOT, user_workspace_key)
            self.send_json({"userWorkspaceKey": user_workspace_key, "members": members, "count": len(members)})
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)

    def update_user_workspace_member_entry(self, user_workspace_key: str) -> None:
        if not self.authorize_user_workspace(user_workspace_key):
            return
        if self.request_role() != "owner":
            self.send_json({"error": "只有用户工作区所有者可以管理成员"}, status=403)
            return
        try:
            payload = self.read_json_body()
            member_key = str(payload.get("memberKey") or "").strip().lower()
            if member_key != "local-owner" and not user_workspace_password_required(ROOT, user_workspace_key):
                raise ValueError("请先为用户工作区设置所有者密码，再添加成员")
            current_members = list_user_workspace_members(ROOT, user_workspace_key)
            existing_member = next((item for item in current_members if item["memberKey"] == member_key), None)
            password = payload.get("password")
            if member_key != "local-owner" and existing_member is None and not password:
                raise ValueError("新增成员必须设置独立密码")
            role = str(payload.get("role") or "viewer").strip().lower()
            enabled = payload.get("enabled", True) is not False
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="workspace-member-upsert",
                object_type="workspace-member",
                object_key=member_key,
                action="upsert",
                details={"role": role, "enabled": enabled, "passwordChanged": bool(password)},
                source="frontend",
                user_workspace_key=user_workspace_key,
                workspace_key="registry",
            )
            registry_path = credential_database_path(ROOT)
            registry_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(registry_path, timeout=30)) as registry_connection:
                registry_connection.row_factory = sqlite3.Row
                outcome = run_control_plane_audited_mutation(
                    registry_connection,
                    audit_spec,
                    lambda target: set_user_workspace_member(
                        ROOT,
                        user_workspace_key,
                        member_key,
                        str(payload.get("displayName") or ""),
                        role,
                        enabled=enabled,
                        password=str(password) if password else None,
                        connection=target,
                    ),
                )
                member = outcome.value or existing_member
                if member is None:
                    raise RuntimeError("成员幂等重放后无法恢复结果")
                registry_connection.commit()
            revoke_user_workspace_member_sessions(user_workspace_key, member["memberKey"])
            self.send_json({
                "userWorkspaceKey": user_workspace_key,
                "member": member,
                "audit": outcome.receipt(),
            })
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "保存用户工作区成员失败：")
        except (ValueError, json.JSONDecodeError) as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_audited_mutation_error(error, "保存用户工作区成员失败：")

    def update_user_workspace_entry(
        self,
        user_workspace_key: str,
        *,
        archive_publication: WorkspaceArchivePublication | None = None,
    ) -> None:
        try:
            payload = self.read_json_body()
            action = str(payload.get("action") or "").strip().lower()
            if action not in {"archive", "restore", "delete"}:
                raise ValueError("用户工作区操作只支持 archive、restore 或 delete")
            request_key = self.audit_request_key(payload, f"user-workspace-{action}")
            confirmation_name_value = payload.get("confirmationName")
            if action == "delete" and not isinstance(confirmation_name_value, str):
                raise WorkspaceDeleteConfirmationMismatch("永久删除确认名称与对象当前完整名称不一致")
            confirmation_name = confirmation_name_value if isinstance(confirmation_name_value, str) else ""
            replay_proof = str(payload.get("replayProof") or "")
            replay_authorization_token = str(
                self.headers.get("X-BI-User-Workspace-Token") or ""
            ).strip()
            if not self.authorize_user_workspace(user_workspace_key, send_error=False):
                identity = None
                if replay_authorization_token:
                    recovery_identity = user_workspace_session_recovery_identity(
                        user_workspace_key,
                        replay_authorization_token,
                    )
                    registry = load_workspace_registry(ROOT, DB_PATH)
                    user_workspace_registered = any(
                        isinstance(item, dict) and item.get("key") == user_workspace_key
                        for item in registry.get("userWorkspaces", [])
                    )
                    identity = (
                        user_workspace_session_identity(
                            user_workspace_key,
                            replay_authorization_token,
                        )
                        if user_workspace_registered
                        else recovery_identity
                    )
                recovery_intent = (
                    pending_user_workspace_purge_recovery_intent(
                        ROOT,
                        request_key,
                        user_workspace_key,
                        actor=identity[0] if identity is not None else None,
                        role=identity[1] if identity is not None else None,
                        source="frontend",
                        confirmation_name=confirmation_name,
                        replay_proof=replay_proof,
                        authorization_token=replay_authorization_token,
                    )
                    if action == "delete"
                    else None
                )
                if recovery_intent is None:
                    self.authorize_user_workspace(user_workspace_key)
                    return
                self._request_actor = str(recovery_intent.get("actor") or "")
                self._request_role = str(recovery_intent.get("role") or "")
            if self.request_role() != "owner":
                self.send_json({"error": "只有用户工作区所有者可以管理用户工作区生命周期"}, status=403)
                return
            mutation_context = {
                "request_key": request_key,
                "actor": self.request_actor(),
                "role": self.request_role(),
                "source": "frontend",
            }
            web_agent_targets = registered_web_agent_targets(user_workspace_key)
            with web_agent_targets_lifecycle(web_agent_targets, user_workspace_key, archive_publication):
                if archive_publication is not None:
                    workspace = publish_archive_and_shutdown_web_agent(
                        archive_publication, web_agent_targets, **mutation_context,
                    )
                elif action == "delete":
                    workspace = delete_registered_user_workspace(
                        ROOT,
                        DB_PATH,
                        user_workspace_key,
                        before_mutation=lambda: require_web_agent_shutdown(web_agent_targets),
                        confirmation_name=confirmation_name,
                        replay_proof=replay_proof,
                        replay_authorization_token=replay_authorization_token,
                        **mutation_context,
                    )
                elif action == "archive":
                    raise RuntimeError("用户工作区归档缺少发布门")
                else:
                    workspace = set_user_workspace_status(
                        ROOT, DB_PATH, user_workspace_key, "active", **mutation_context,
                    )
            registry = load_workspace_registry(ROOT, DB_PATH)
            self.send_json({
                "userWorkspace": workspace,
                "userWorkspaces": list_user_workspaces(ROOT, DB_PATH, include_archived=True),
                "activeUserWorkspaceKey": registry.get("defaultUserWorkspaceKey", DEFAULT_USER_WORKSPACE_KEY),
                "requestKey": request_key,
            })
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except WorkspaceDeleteConfirmationMismatch as error:
            self.send_json({"error": str(error), "code": error.code}, status=400)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"更新用户工作区失败：{error}"}, status=500)

    def send_workspaces(self) -> None:
        try:
            user_workspace_key = self.requested_user_workspace_key()
            if not self.authorize_user_workspace(user_workspace_key):
                return
            user_workspace = find_user_workspace(ROOT, DB_PATH, user_workspace_key)
            workspaces = list_workspaces(ROOT, DB_PATH, user_workspace_key)
            requested_key = str(self.headers.get("X-BI-Workspace-Key") or DEFAULT_WORKSPACE_KEY).strip().lower()
            active_keys = {item["key"] for item in workspaces if item.get("status") == "active"}
            default_key = str(user_workspace.get("defaultWorkspaceKey") or "")
            if default_key not in active_keys:
                default_key = next(iter(active_keys), "")
            selected_key = requested_key if requested_key in active_keys else default_key
            self.send_json({
                "workspaces": workspaces,
                "activeWorkspaceKey": selected_key,
                "defaultWorkspaceKey": default_key,
                "activeUserWorkspaceKey": user_workspace_key,
            })
        except ValueError as error:
            self.send_json({"error": str(error)}, status=500)

    def create_user_workspace_entry(self) -> None:
        try:
            payload = self.read_json_body()
            password_mode = str(payload.get("passwordMode") or "").strip().lower()
            if password_mode not in {"set", "none"}:
                raise ValueError("新建用户工作区必须明确选择设置密码或确认无密码")
            password = str(payload.get("password") or "")
            confirm_password = str(payload.get("confirmPassword") or "")
            if password_mode == "set" and not password:
                raise ValueError("选择设置密码后必须输入密码")
            if password_mode == "none" and (password or confirm_password):
                raise ValueError("确认无密码时不能同时提交密码")
            if password != confirm_password:
                raise ValueError("两次输入的密码不一致")
            source_key = str(
                payload.get("sourceWorkspaceKey")
                or self.headers.get("X-BI-Workspace-Key")
                or DEFAULT_WORKSPACE_KEY
            ).strip().lower()
            request_key = self.audit_request_key(payload, "user-workspace-create")
            user_workspace, primary_workspace = create_registered_user_workspace(
                ROOT,
                DB_PATH,
                str(payload.get("name") or ""),
                password=password if password_mode == "set" else None,
                source_workspace_key=source_key,
                request_key=request_key,
                actor=self.request_actor(),
                role=self.request_role(),
                source="frontend",
            )
            preference_settings = load_workspace_settings_state(
                ROOT, DB_PATH, user_workspace["key"], primary_workspace["key"]
            )
            token = issue_user_workspace_session(user_workspace["key"]) if password else ""
            self.send_json({
                "userWorkspace": user_workspace,
                "workspace": primary_workspace,
                "preferenceSettings": preference_settings,
                "effectiveDomainEnhancementPackKey": preference_settings["effective"]["domainEnhancementPackKey"],
                "token": token,
                "requestKey": request_key,
            }, status=201)
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"创建用户工作区失败：{error}"}, status=500)

    def verify_user_workspace_entry(self, user_workspace_key: str) -> None:
        try:
            payload = self.read_json_body()
            member_key = str(payload.get("memberKey") or "local-owner").strip().lower()
            if not verify_user_workspace_member_password(
                ROOT,
                DB_PATH,
                user_workspace_key,
                member_key,
                str(payload.get("password") or ""),
            ):
                self.send_json({"error": "密码错误", "code": "INVALID_USER_WORKSPACE_PASSWORD"}, status=401)
                return
            role = user_workspace_member_role(ROOT, user_workspace_key, member_key)
            token = issue_user_workspace_session(user_workspace_key, member_key, role)
            self.send_json({
                "verified": True,
                "userWorkspaceKey": user_workspace_key,
                "token": token,
                "memberKey": member_key,
                "role": role,
            })
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)

    def update_user_workspace_password(self, user_workspace_key: str) -> None:
        try:
            payload = self.read_json_body()
            authorized = self.authorize_user_workspace(user_workspace_key, send_error=False)
            if authorized and self.request_role() != "owner":
                self.send_json({"error": "只有用户工作区所有者可以修改密码"}, status=403)
                return
            if not authorized:
                current_password = str(payload.get("currentPassword") or "")
                if not verify_user_workspace_password(ROOT, DB_PATH, user_workspace_key, current_password):
                    self.send_json({"error": "当前密码错误", "code": "INVALID_USER_WORKSPACE_PASSWORD"}, status=401)
                    return
                self._request_actor = "local-owner"
                self._request_role = "owner"
            clear_password = bool(payload.get("clear"))
            password = str(payload.get("password") or "")
            confirm_password = str(payload.get("confirmPassword") or "")
            if not clear_password and password != confirm_password:
                raise ValueError("两次输入的密码不一致")
            audit_action = "clear-password" if clear_password else "update-password"
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix=f"user-workspace-{audit_action}",
                object_type="user-workspace",
                object_key=user_workspace_key,
                action=audit_action,
                details={"passwordChanged": True},
                source="frontend",
                user_workspace_key=user_workspace_key,
                workspace_key="registry",
            )
            registry_path = credential_database_path(ROOT)
            registry_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(registry_path, timeout=30)) as registry_connection:
                registry_connection.row_factory = sqlite3.Row
                outcome = run_control_plane_audited_mutation(
                    registry_connection,
                    audit_spec,
                    lambda target: set_user_workspace_password(
                        ROOT,
                        DB_PATH,
                        user_workspace_key,
                        None if clear_password else password,
                        connection=target,
                    ),
                )
                user_workspace = outcome.value
                registry_connection.commit()
            if user_workspace is None:
                user_workspace = next(
                    (item for item in list_user_workspaces(ROOT, DB_PATH) if item["key"] == user_workspace_key),
                    None,
                )
            if user_workspace is None:
                raise RuntimeError("用户工作区密码幂等重放后无法恢复结果")
            revoke_user_workspace_sessions(user_workspace_key)
            token = "" if clear_password else issue_user_workspace_session(
                user_workspace_key,
                self.request_actor(),
                self.request_role(),
            )
            self.send_json({
                "userWorkspace": user_workspace,
                "token": token,
                "audit": outcome.receipt(),
            })
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "更新用户工作区密码失败：")
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_audited_mutation_error(error, "更新用户工作区密码失败：")

    def create_workspace_entry(self) -> None:
        try:
            user_workspace_key = self.requested_user_workspace_key()
            if not self.authorize_user_workspace(user_workspace_key):
                return
            if self.request_role() == "viewer":
                self.send_json({"error": "查看者没有创建工作区权限", "code": "WORKSPACE_ROLE_FORBIDDEN"}, status=403)
                return
            payload = self.read_json_body()
            source_key = str(
                payload.get("sourceWorkspaceKey")
                or self.headers.get("X-BI-Workspace-Key")
                or DEFAULT_WORKSPACE_KEY
            ).strip().lower()
            request_key = self.audit_request_key(payload, "workspace-create")
            with web_agent_lifecycle_stack([], user_workspace_key=user_workspace_key):
                workspace = create_registered_workspace(
                    ROOT,
                    DB_PATH,
                    str(payload.get("name") or ""),
                    mode=str(payload.get("mode") or "clone"),
                    source_workspace_key=source_key,
                    user_workspace_key=user_workspace_key,
                    request_key=request_key,
                    actor=self.request_actor(),
                    role=self.request_role(),
                    source="frontend",
                )
            preference_settings = load_workspace_settings_state(ROOT, DB_PATH, user_workspace_key, workspace["key"])
            self.send_json({
                "workspace": workspace,
                "workspaces": list_workspaces(ROOT, DB_PATH, user_workspace_key),
                "preferenceSettings": preference_settings,
                "effectiveDomainEnhancementPackKey": preference_settings["effective"]["domainEnhancementPackKey"],
                "requestKey": request_key,
            }, status=201)
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"创建工作区失败：{error}"}, status=500)

    def update_workspace_entry(
        self,
        workspace_key: str,
        *,
        archive_publication: WorkspaceArchivePublication | None = None,
    ) -> None:
        try:
            user_workspace_key = self.requested_user_workspace_key()
            if not self.authorize_user_workspace(user_workspace_key):
                return
            if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理工作区生命周期"):
                return
            payload = self.read_json_body()
            action = str(payload.get("action") or "").strip().lower()
            if action not in {"archive", "restore", "delete"}:
                raise ValueError("工作区操作只支持 archive、restore 或 delete")
            requested_key = str(
                self.headers.get("X-BI-Workspace-Key") or DEFAULT_WORKSPACE_KEY
            ).strip().lower()
            if action in {"archive", "delete"} and workspace_key == requested_key:
                raise ValueError("当前工作区不能直接归档或删除，请先切换到其他工作区")
            request_key = self.audit_request_key(payload, f"workspace-{action}")
            mutation_context = {
                "request_key": request_key,
                "actor": self.request_actor(),
                "role": self.request_role(),
                "source": "frontend",
            }
            web_agent_targets = registered_web_agent_targets(user_workspace_key, workspace_key)
            recovery_snapshot: dict[str, Any] | None = None
            with web_agent_targets_lifecycle(web_agent_targets, user_workspace_key, archive_publication):
                if archive_publication is not None:
                    workspace = publish_archive_and_shutdown_web_agent(
                        archive_publication, web_agent_targets, **mutation_context,
                    )
                elif action == "delete":
                    target_workspace = next(
                        (
                            item for item in list_workspaces(ROOT, DB_PATH, user_workspace_key)
                            if item.get("key") == workspace_key
                        ),
                        None,
                    )
                    if target_workspace is not None:
                        confirmation_name = require_workspace_delete_confirmation(
                            payload.get("confirmationName"),
                            str(target_workspace.get("name") or ""),
                        )
                    else:
                        confirmation_name_value = payload.get("confirmationName")
                        if not isinstance(confirmation_name_value, str):
                            raise WorkspaceDeleteConfirmationMismatch(
                                "永久删除确认名称与对象当前完整名称不一致"
                            )
                        confirmation_name = confirmation_name_value
                    snapshot_request_key = derived_snapshot_request_key(request_key, "before-workspace-delete")
                    recovery_snapshot = find_ready_workspace_snapshot_for_request(
                        ROOT,
                        DB_PATH,
                        user_workspace_key,
                        workspace_key,
                        snapshot_request_key,
                        "before-workspace-delete",
                    )
                    if recovery_snapshot is None:
                        if not any(
                            item.get("key") == workspace_key
                            for item in list_workspaces(ROOT, DB_PATH, user_workspace_key)
                        ):
                            raise WorkspaceSnapshotError(
                                "未找到该删除请求对应的可信恢复点，拒绝回放永久删除"
                            )
                        recovery_snapshot = create_workspace_snapshot(
                            ROOT,
                            DB_PATH,
                            user_workspace_key,
                            workspace_key,
                            label=f"永久删除沙盒前 · {(target_workspace or {}).get('name') or workspace_key}",
                            reason="before-workspace-delete",
                            request_key=snapshot_request_key,
                            actor=self.request_actor(),
                            role=self.request_role(),
                            source="frontend",
                        )
                    if recovery_snapshot.get("status") != "ready":
                        raise WorkspaceSnapshotError("永久删除前恢复点尚未进入可信 ready 状态")

                    def prepare_workspace_delete() -> None:
                        require_web_agent_shutdown(web_agent_targets)

                    workspace = delete_registered_workspace(
                        ROOT,
                        DB_PATH,
                        workspace_key,
                        expected_user_workspace_key=user_workspace_key,
                        before_mutation=prepare_workspace_delete,
                        recovery_snapshot=recovery_snapshot,
                        confirmation_name=confirmation_name,
                        **mutation_context,
                    )
                elif action == "archive":
                    # A noncanonical route keeps the established workspace-key rejection.
                    with workspace_dangerous_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
                        raise RuntimeError("工作区归档缺少发布门")
                else:
                    workspace = set_workspace_status(
                        ROOT, DB_PATH, workspace_key, "active",
                        expected_user_workspace_key=user_workspace_key,
                        **mutation_context,
                    )
            response = {
                "workspace": workspace,
                "workspaces": list_workspaces(ROOT, DB_PATH, user_workspace_key),
                "requestKey": request_key,
            }
            if recovery_snapshot is not None:
                response["recoverySnapshot"] = public_workspace_snapshot(recovery_snapshot)
            self.send_json(response)
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except WorkspaceDeleteConfirmationMismatch as error:
            self.send_json({"error": str(error), "code": error.code}, status=400)
        except WorkspaceSnapshotError as error:
            self.send_json({
                "error": f"永久删除前未能创建恢复点，工作区未删除：{error}",
                "code": "WORKSPACE_SNAPSHOT_REQUIRED",
            }, status=409)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"更新工作区失败：{error}"}, status=500)

    def automatic_workspace_snapshot(
        self,
        *,
        reason: str,
        request_key: str,
        label: str = "",
        workspace_key: str | None = None,
    ) -> dict[str, Any]:
        source_workspace_key = str(workspace_key or active_workspace_key()).strip().lower()
        reason_label = WORKSPACE_SNAPSHOT_REASON_LABELS.get(reason, reason)
        source_name = str(active_workspace_info().get("name") or source_workspace_key)
        return create_workspace_snapshot(
            ROOT,
            DB_PATH,
            active_user_workspace_key(),
            source_workspace_key,
            label=label or f"{reason_label} · {source_name}",
            reason=reason,
            request_key=derived_snapshot_request_key(request_key, reason),
            actor=self.request_actor(),
            role=self.request_role(),
            source="frontend",
        )

    def send_workspace_snapshots(self) -> None:
        try:
            snapshots = list_user_workspace_snapshots(
                ROOT,
                DB_PATH,
                active_user_workspace_key(),
            )
            self.send_json({
                "currentWorkspaceKey": active_workspace_key(),
                "snapshots": [public_workspace_snapshot(snapshot) for snapshot in snapshots],
            })
        except WorkspaceSnapshotError as error:
            self.send_json({"error": str(error), "code": "WORKSPACE_SNAPSHOT_INVALID"}, status=409)
        except Exception as error:
            self.send_json({"error": f"恢复点加载失败：{error}"}, status=500)

    def create_workspace_snapshot_entry(self) -> None:
        try:
            payload = self.read_json_body()
            if not isinstance(payload, dict):
                raise ValueError("恢复点请求必须是 JSON 对象")
            request_key = self.audit_request_key(payload, "workspace-snapshot-create")
            snapshot = create_workspace_snapshot(
                ROOT,
                DB_PATH,
                active_user_workspace_key(),
                active_workspace_key(),
                label=str(payload.get("label") or "").strip(),
                reason="manual",
                request_key=request_key,
                actor=self.request_actor(),
                role=self.request_role(),
                source="frontend",
            )
            self.send_json({
                "snapshot": public_workspace_snapshot(snapshot),
                "requestKey": request_key,
            }, status=201)
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except WorkspaceSnapshotError as error:
            self.send_json({"error": str(error), "code": "WORKSPACE_SNAPSHOT_INVALID"}, status=409)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"创建恢复点失败：{error}"}, status=500)

    def verify_workspace_snapshot_entry(self, snapshot_key: str) -> None:
        try:
            payload = self.read_json_body()
            if not isinstance(payload, dict):
                raise ValueError("恢复点校验请求必须是 JSON 对象")
            source_workspace_key = str(payload.get("sourceWorkspaceKey") or "").strip().lower()
            if not source_workspace_key:
                raise ValueError("缺少来源沙盒键")
            snapshot = verify_workspace_snapshot(
                ROOT,
                DB_PATH,
                active_user_workspace_key(),
                source_workspace_key,
                snapshot_key,
            )
            self.send_json({"snapshot": public_workspace_snapshot(snapshot)})
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except WorkspaceSnapshotError as error:
            status = 404 if error.status == "missing" else 409
            self.send_json({"error": str(error), "code": "WORKSPACE_SNAPSHOT_INVALID"}, status=status)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"校验恢复点失败：{error}"}, status=500)

    def restore_workspace_snapshot_entry(self, snapshot_key: str) -> None:
        if self.request_role() != "owner":
            self.send_json({"error": "只有用户工作区所有者可以恢复数据版本", "code": "WORKSPACE_ROLE_FORBIDDEN"}, status=403)
            return
        try:
            payload = self.read_json_body()
            if not isinstance(payload, dict):
                raise ValueError("恢复请求必须是 JSON 对象")
            source_workspace_key = str(payload.get("sourceWorkspaceKey") or "").strip().lower()
            workspace_name = str(payload.get("name") or "").strip()
            if not source_workspace_key:
                raise ValueError("缺少来源沙盒键")
            verified = verify_workspace_snapshot(
                ROOT,
                DB_PATH,
                active_user_workspace_key(),
                source_workspace_key,
                snapshot_key,
            )
            expected_digest = str(payload.get("expectedManifestSha256") or "").strip().lower()
            if expected_digest and expected_digest != str(verified.get("manifestSha256") or "").lower():
                self.send_json({
                    "error": "恢复点已变化，请重新校验后再恢复",
                    "code": "WORKSPACE_SNAPSHOT_STALE",
                }, status=409)
                return
            request_key = self.audit_request_key(payload, "workspace-snapshot-restore")
            result = restore_workspace_snapshot(
                ROOT,
                DB_PATH,
                active_user_workspace_key(),
                source_workspace_key,
                snapshot_key,
                workspace_name,
                registration_source_workspace_key=active_workspace_key(),
                request_key=request_key,
                actor=self.request_actor(),
                role=self.request_role(),
                source="frontend",
            )
            self.send_json({
                "snapshot": public_workspace_snapshot(result["snapshot"]),
                "workspace": result["workspace"],
                "workspaces": list_workspaces(ROOT, DB_PATH, active_user_workspace_key()),
                "preExistingWorkspaceOverwritten": False,
                "requestKey": request_key,
            }, status=201)
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except WorkspaceSnapshotRestoreError as error:
            self.send_json({"error": str(error), "code": "WORKSPACE_SNAPSHOT_RESTORE_FAILED"}, status=500)
        except WorkspaceSnapshotError as error:
            status = 404 if error.status == "missing" else 409
            self.send_json({"error": str(error), "code": "WORKSPACE_SNAPSHOT_INVALID"}, status=status)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"恢复数据版本失败：{error}"}, status=500)

    def send_dashboard_data(self) -> None:
        self.send_json(read_dashboard_payload())

    def send_import_runtime_error(self, error: Exception, *, batch_transition: bool = False) -> None:
        if self.send_request_body_error(error):
            return
        if isinstance(error, ImportRuntimeError):
            # A rejected reservation/complete/cancel transition did not change
            # the batch. Transport failures and worker errors remain uncertain.
            details = dict(error.details)
            if batch_transition and error.http_status < 500:
                details.setdefault("committed", False)
            self.send_json(
                {"error": str(error), "code": error.code, **details},
                status=error.http_status,
            )
            return
        if isinstance(error, ImportValidationError):
            self.send_json(
                {"error": str(error), "code": "IMPORT_VALIDATION_FAILED", **dict(error.details)},
                status=error.http_status,
            )
            return
        if isinstance(error, json.JSONDecodeError):
            self.send_json({"error": "JSON 格式错误", "code": "REQUEST_JSON_INVALID"}, status=400)
            return
        self.send_json({"error": f"导入任务失败：{error}", "code": "IMPORT_JOB_FAILED"}, status=500)

    def create_persistent_import_upload(self) -> None:
        try:
            content_type = str(self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type not in DIRECT_IMPORT_UPLOAD_MEDIA_TYPES:
                raise ImportRuntimeError("上传接口需要直接发送 CSV 或 Excel 文件内容")
            try:
                content_length = int(self.headers.get("Content-Length") or "0")
            except ValueError as error:
                raise ImportRuntimeError("Content-Length 格式错误") from error
            filename = unquote(str(self.headers.get("X-BI-Filename") or "").strip())
            request_key = str(
                self.headers.get("X-BI-Request-Key")
                or self.headers.get("Idempotency-Key")
                or self.headers.get("X-BI-Operation-Key")
                or ""
            ).strip()
            with open_import_control_connection() as connection:
                cleanup_expired_import_runtime(
                    connection,
                    ROOT,
                    active_user_workspace_key(),
                    active_workspace_key(),
                )
                # Release expired files before enforcing the quota for the incoming upload.
                connection.commit()
                upload = persist_upload_stream(
                    connection,
                    ROOT,
                    active_user_workspace_key(),
                    active_workspace_key(),
                    filename,
                    self.rfile,
                    content_length,
                    request_key=request_key,
                    max_body_bytes=MAX_UPLOAD_BODY_BYTES,
                    scope_quota_bytes=IMPORT_SCOPE_QUOTA_BYTES,
                    user_quota_bytes=IMPORT_USER_QUOTA_BYTES,
                )
                connection.commit()
            self.send_json({"upload": upload}, status=201)
        except Exception as error:
            self.send_import_runtime_error(error)

    def assert_import_folder_copy_role(self) -> None:
        if self.request_role() not in {"owner", "editor"}:
            self.close_connection_with_unread_body()
            raise ImportRuntimeForbidden("当前角色无权创建项目内文件夹副本")

    def create_import_folder_copy_entry(self) -> None:
        try:
            self.assert_import_folder_copy_role()
            payload = self.read_json_body()
            request_key = self.audit_request_key(payload, "import-folder-copy")
            receipt = create_import_folder_copy(
                ROOT,
                active_user_workspace_key(),
                active_workspace_key(),
                root_name=str(payload.get("rootName") or ""),
                expected_files=int(payload.get("expectedFiles") or 0),
                expected_bytes=int(payload.get("expectedBytes") or 0),
                request_key=request_key,
                actor=self.request_actor(),
                role=self.request_role(),
                source="frontend",
                user_quota_bytes=IMPORT_USER_QUOTA_BYTES,
            )
            self.send_json({"folderCopy": receipt}, status=201)
        except Exception as error:
            self.send_import_runtime_error(error)

    def copy_import_folder_upload(self, copy_key: str) -> None:
        try:
            self.assert_import_folder_copy_role()
            payload = self.read_json_body()
            with open_import_control_connection() as connection:
                receipt = copy_import_folder_file_from_upload(
                    connection,
                    ROOT,
                    active_user_workspace_key(),
                    active_workspace_key(),
                    copy_key,
                    str(payload.get("uploadToken") or ""),
                    str(payload.get("relativePath") or ""),
                    max_body_bytes=MAX_UPLOAD_BODY_BYTES,
                )
            self.send_json({"folderCopy": receipt})
        except Exception as error:
            self.send_import_runtime_error(error)

    def upload_import_folder_copy_file(self, copy_key: str) -> None:
        try:
            self.assert_import_folder_copy_role()
            try:
                content_length = int(self.headers.get("Content-Length") or "0")
            except ValueError as error:
                raise ImportRuntimeError("Content-Length 格式错误") from error
            relative_path = unquote(str(self.headers.get("X-BI-Relative-Path") or "").strip())
            receipt = copy_import_folder_file_stream(
                ROOT,
                active_user_workspace_key(),
                active_workspace_key(),
                copy_key,
                relative_path,
                self.rfile,
                content_length,
                max_body_bytes=MAX_UPLOAD_BODY_BYTES,
            )
            self.send_json({"folderCopy": receipt})
        except Exception as error:
            self.close_connection_with_unread_body()
            self.send_import_runtime_error(error)

    def complete_import_folder_copy_entry(self, copy_key: str) -> None:
        try:
            self.assert_import_folder_copy_role()
            self.read_json_body()
            receipt = complete_import_folder_copy(
                ROOT,
                active_user_workspace_key(),
                active_workspace_key(),
                copy_key,
            )
            self.send_json({"folderCopy": receipt})
        except Exception as error:
            self.send_import_runtime_error(error)

    def cancel_import_folder_copy_entry(self, copy_key: str) -> None:
        try:
            self.assert_import_folder_copy_role()
            payload = self.read_json_body()
            self.audit_request_key(payload, "import-folder-copy-cancel")
            receipt = cancel_import_folder_copy(
                ROOT,
                active_user_workspace_key(),
                active_workspace_key(),
                copy_key,
            )
            self.send_json({"folderCopy": receipt})
        except Exception as error:
            self.send_import_runtime_error(error)

    def grouped_first_import(self, preview: bool) -> None:
        op = None
        try:
            self.assert_import_folder_copy_role()
            body = self.read_json_body()
            if not isinstance(body, dict) or not isinstance(body.get("intent"), dict):
                raise ValueError("请提供导入批次")
            scope = active_user_workspace_key(), active_workspace_key()
            actor = self.request_actor(), self.request_role()
            intent = body["intent"]
            batch_key = intent.get("batchKey")
            if not isinstance(batch_key, str) or not grouped_import.IMPORT_BATCH_KEY_PATTERN.fullmatch(batch_key):
                raise ValueError("请选择有效的批次")
            op = self.begin_request_operation("grouped-import", IMPORT_TIMEOUT_SECONDS, body)
            with workspace_operation_lifecycle(ROOT, *scope):
                if preview:
                    with open_import_control_connection() as db:
                        response = grouped_import.preview(db, ROOT, scope, intent, actor, op)
                    op.succeed({"groups": len(response["plan"])}, "已核对分组")
                    self.send_json(response)
                    return
                grouped_import_worker.replay_only_request(body)
                if not body.get("requestKey") or not body.get("token"):
                    raise ValueError("请预演并确认批次后再导入")
                _, store = resolve_workspace_store(ROOT, DB_PATH, scope[1], expected_user_workspace_key=scope[0])
                spec = self.audit_event_spec(body, request_prefix="grouped", object_type="first-import-batch",
                    object_key=batch_key, action="create", details={"manifest": equivalence_digest(
                        [intent, body.get("plan"), body["token"]])})
                outcome, rows = grouped_import_worker.execute(store.descriptor, ROOT, spec, body, op)
                op.succeed({"committed": True, "fileCount": len(rows)}, "整批导入已完成")
                if not outcome.replayed:
                    invalidate_table_query_cache()
                    try:
                        with open_import_control_connection() as db:
                            for row in rows:
                                cleanup_job_artifacts(db, dict(userWorkspaceKey=scope[0], workspaceKey=scope[1],
                                    uploadToken=row["uploadToken"]), delete_upload=True, project_root=ROOT)
                            db.commit()
                    except Exception:
                        self.log_message("%s", "批量上传副本清理未完成，将由过期清理接管")
                    EQUIVALENCE_IDLE.wake(scope)
            self.send_json({"committed": True, "replayed": outcome.replayed, "files": rows,
                            "audit": outcome.receipt()})
        except (OperationCanceled, OperationTimedOut, OperationConflict, OperationNotFound) as error:
            self.send_operation_error(error, op, status=error.http_status)
        except Exception as error:
            if op:
                op.fail(error)
            if isinstance(error, (ValueError, AuditRequestConflict)):
                self.send_json({"error": str(error), "committed": False}, status=409)
            else:
                self.send_import_runtime_error(error)

    def reserve_first_import_batch_entry(self) -> None:
        try:
            self.assert_import_folder_copy_role()
            payload = self.read_json_body()
            request_key = self.audit_request_key(payload, "first-import-batch")
            with first_import_batch_transaction() as (connection, user_key, workspace_key):
                receipt = reserve_first_import_batch(
                    connection,
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    batch_key=str(payload.get("batchKey") or ""),
                    request_key=request_key,
                    actor=self.request_actor(),
                    role=self.request_role(),
                    source="frontend",
                )
            self.send_json({"batch": receipt})
        except Exception as error:
            self.send_import_runtime_error(error, batch_transition=True)

    def finish_first_import_batch_entry(
        self, batch_key: str,
        transition: Callable[..., dict[str, Any]],
    ) -> None:
        try:
            self.assert_import_folder_copy_role()
            payload = self.read_json_body()
            kwargs = {"actor": self.request_actor(), "role": self.request_role(), "source": "frontend"}
            if transition is cancel_first_import_batch:
                revision = payload.get("expectedRevision")
                if "expectedRevision" in payload and (not isinstance(revision, str) or not revision):
                    raise ImportRuntimeError("释放导入预留需要有效的批次版本")
                kwargs["expected_revision"] = revision
            with first_import_batch_transaction() as (connection, user_key, workspace_key):
                receipt = transition(connection, user_key, workspace_key, batch_key, **kwargs)
            self.send_json({"batch": receipt})
        except Exception as error:
            self.send_import_runtime_error(error, batch_transition=True)

    def create_persistent_import_job(self) -> None:
        try:
            payload = self.read_json_body()
            request_key = self.audit_request_key(payload, "import-job")
            operation_key = str(
                self.headers.get("X-BI-Operation-Key")
                or payload.get("operationKey")
                or f"importop_{uuid.uuid4().hex}"
            ).strip()
            with open_import_control_connection() as connection:
                job, created = create_import_job(
                    connection,
                    upload_token=str(payload.get("uploadToken") or ""),
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                    execution=str(payload.get("execution") or "direct"),
                    action=str(payload.get("action") or "create"),
                    table_key=str(payload.get("tableKey") or ""),
                    unique_fields=[str(item) for item in payload.get("uniqueFields") or []],
                    conflict_rule=str(payload.get("conflictRule") or ""),
                    request_key=request_key,
                    operation_key=operation_key,
                    project_root=ROOT,
                    actor=self.request_actor(),
                    role=self.request_role(),
                    source="frontend",
                    batch_key=str(payload.get("batchKey") or ""),
                )
                if created:
                    operation = _ensure_import_operation(connection, job)
                else:
                    operation = None
                connection.commit()
                job = get_import_job(
                    connection,
                    str(job["jobKey"]),
                    active_user_workspace_key(),
                    active_workspace_key(),
                )
            if import_job_needs_worker(job):
                subject = import_job_subject(job)
                if subject is None:
                    raise ImportRuntimeConflict("导入任务缺少可信操作者或角色，已拒绝启动")
                schedule_persistent_import_job(
                    active_db_path(),
                    active_user_workspace_key(),
                    active_workspace_key(),
                    str(job["jobKey"]),
                    subject[0],
                    subject[1],
                    str(job.get("source") or "frontend"),
                )
            self.send_json(
                {"job": job, "operation": import_job_operation_receipt(job), "created": created},
                status=202 if created else 200,
            )
        except Exception as error:
            self.send_import_runtime_error(error)

    def send_persistent_import_job(self, job_key: str) -> None:
        try:
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            database_path = active_db_path()

            def read_scoped_job() -> dict[str, Any]:
                with open_import_control_connection(read_only=True) as connection:
                    return get_import_job(
                        connection,
                        job_key,
                        user_workspace_key,
                        workspace_key,
                        ensure_tables=False,
                    )

            def build_response(job: dict[str, Any]) -> dict[str, Any]:
                response: dict[str, Any] = {
                    "job": job,
                    "operation": import_job_operation_receipt(job),
                }
                if job.get("preview"):
                    response["preview"] = job["preview"]
                result = job.get("result") if isinstance(job.get("result"), dict) else {}
                for key in (
                    "importResult",
                    "relationshipValidationReceipts",
                    "recoverySnapshot",
                    "warnings",
                    "audit",
                    "committed",
                ):
                    if key in result and result[key] is not None:
                        response[key] = result[key]
                return response

            # The first read is deliberately lock-free at the workspace
            # lifecycle level.  get_import_job scopes the row by both the
            # authenticated user workspace and sandbox, so an active worker can
            # be observed (and restarted) without opening an authorization gap.
            job = read_scoped_job()
            operation_receipt = import_job_operation_receipt(job)
            if import_cancel_needs_settlement(job, operation_receipt):
                job = settle_abandoned_import_cancel(
                    job_key,
                    user_workspace_key,
                    workspace_key,
                )
            if import_job_needs_worker(job):
                subject = import_job_subject(job)
                if subject is None:
                    raise ImportRuntimeConflict("导入任务缺少可信操作者或角色，已拒绝启动")
                # An already scheduled worker needs no second identical poll.
                # A newly recovered worker may have advanced the durable job.
                if schedule_persistent_import_job(
                    database_path,
                    user_workspace_key,
                    workspace_key,
                    str(job["jobKey"]),
                    subject[0],
                    subject[1],
                    str(job.get("source") or "frontend"),
                ):
                    job = read_scoped_job()

            if job["status"] == "succeeded":
                # Re-read and revalidate inside the canonical lock order.  The
                # job could have crossed the terminal boundary after the first
                # control-plane read, and build_payload may persist profile or
                # WebAgent metadata.  Serializing both background and request
                # refreshes prevents duplicate DuckDB upserts and ABBA locks.
                with serialized_workspace_web_agent_lifecycle(
                    database_path,
                    user_workspace_key,
                    workspace_key,
                ):
                    job = read_scoped_job()
                    response = build_response(job)
                    if job["status"] == "succeeded":
                        try:
                            with open_connection(purpose="import-terminal-refresh") as connection:
                                response["dashboardData"] = build_payload(connection)
                        except Exception as refresh_error:
                            # The durable job and business audit are already
                            # committed.  A derived payload refresh must never
                            # turn terminal truth into an HTTP failure or invite
                            # a duplicate import.
                            refresh_warning = f"导入已提交，但界面数据刷新失败：{refresh_error}"
                            response["warnings"] = [
                                *[str(item) for item in response.get("warnings") or []],
                                refresh_warning,
                            ]
            else:
                response = build_response(job)
            self.send_json(response)
        except Exception as error:
            self.send_import_runtime_error(error)

    def commit_persistent_import_job(self, job_key: str) -> None:
        try:
            payload = self.read_json_body()
            supplied_digest = str(payload.get("planDigest") or "").strip()
            if not supplied_digest:
                raise ImportRuntimeError("确认导入必须提供 planDigest")
            user_workspace_key, workspace_key = active_user_workspace_key(), active_workspace_key()
            with open_connection() as connection:
                begin_import_control_transaction(connection)
                job = get_import_job(
                    connection,
                    job_key,
                    user_workspace_key,
                    workspace_key,
                )
                # The worker and its audit use the subject persisted at preview time.
                # Check it before updating expiry, confirming schema changes or scheduling.
                if import_job_subject(job) != (self.request_actor(), self.request_role()):
                    raise ImportRuntimeNotFound("未找到当前主体的导入任务", {"committed": False})
                if import_job_preview_is_expired(job):
                    expiration = mark_import_job_preview_expired(connection, job)
                    connection.commit()
                    expiration.details["committed"] = False
                    raise expiration
                if job["planDigest"] != supplied_digest:
                    raise ImportRuntimeConflict("导入计划已变化，请重新预演", {"code": "IMPORT_PLAN_CHANGED"})
                schema_change = import_job_replace_schema_change(job)
                if (
                    schema_change
                    and job["status"] != "succeeded"
                    and payload.get("confirmReplaceSchema") is not True
                    and not import_job_replace_schema_is_confirmed(job)
                ):
                    raise ImportRuntimeConflict(
                        "替换整表字段发生变化，必须显式确认字段结构覆盖",
                        {
                            "code": "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED",
                            "jobKey": job_key,
                            "planDigest": str(job.get("planDigest") or ""),
                            "schemaChange": schema_change,
                        },
                    )
                if job["status"] in {"committing", "succeeded"}:
                    pass
                elif job["status"] != "preview-ready":
                    raise ImportRuntimeConflict("当前任务不能确认写入", {"status": job["status"]})
                else:
                    if schema_change:
                        job = mark_import_job_replace_schema_confirmed(connection, job)
                    operation = _ensure_import_operation(connection, job, force_new=True)
                    update_import_job(
                        connection,
                        job_key,
                        user_workspace_key,
                        workspace_key,
                        status="committing",
                        stage="committing",
                        progress=55,
                        message="已确认导入，等待写入",
                        operation_key=operation.operation_key,
                        worker_instance=PROCESS_INSTANCE_KEY,
                    )
                    connection.commit()
                    job = get_import_job(
                        connection,
                        job_key,
                        user_workspace_key,
                        workspace_key,
                    )
            if job["status"] == "committing":
                subject = import_job_subject(job)
                if subject is None:
                    raise ImportRuntimeConflict("导入任务缺少可信操作者或角色，已拒绝启动")
                schedule_persistent_import_job(
                    active_db_path(),
                    user_workspace_key,
                    workspace_key,
                    job_key,
                    subject[0],
                    subject[1],
                    str(job.get("source") or "frontend"),
                )
            self.send_json({"job": job, "operation": import_job_operation_receipt(job)}, status=202)
        except Exception as error:
            self.send_import_runtime_error(error)

    def cancel_persistent_import_job(self, job_key: str) -> None:
        try:
            self.read_json_body()
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            request_actor = self.request_actor()
            request_role = self.request_role()
            if request_role not in {"owner", "editor"}:
                raise ImportRuntimeForbidden("查看者不能取消导入任务")

            # Persist the cancel intent before touching the in-memory registry.
            # If the process exits in the gap, the next control-plane read sees
            # cancelRequested and settles the abandoned job instead of
            # rescheduling business work.  This transaction never waits for the
            # workspace operation lifecycle held by the worker.
            with open_import_control_connection() as connection:
                begin_import_control_transaction(connection)
                job = get_import_job(
                    connection,
                    job_key,
                    user_workspace_key,
                    workspace_key,
                    ensure_tables=False,
                )
                if import_job_subject(job) != (request_actor, request_role):
                    raise ImportRuntimeNotFound("未找到当前主体的导入任务")
                cancel_receipt = import_job_operation_receipt(job)
                decision = record_import_job_cancel_request(connection, job, cancel_receipt)
                should_interrupt = decision == "interrupt"
                cleanup_preview_artifacts = decision == "canceled-preview"
                cancel_accepted = decision != "rejected"
                connection.commit()
                job = get_import_job(
                    connection,
                    job_key,
                    user_workspace_key,
                    workspace_key,
                    ensure_tables=False,
                )

            if should_interrupt:
                try:
                    cancel_receipt = OPERATION_REGISTRY.cancel(
                        user_workspace_key,
                        workspace_key,
                        str(job["operationKey"]),
                        actor=request_actor,
                        role=request_role,
                    )
                except OperationNotFound:
                    cancel_receipt = None

                if cancel_receipt is None:
                    job = settle_abandoned_import_cancel(
                        job_key,
                        user_workspace_key,
                        workspace_key,
                    )
                    cancel_accepted = job["status"] == "canceled"
                elif cancel_receipt.get("status") == "canceled":
                    # Queued operations can become terminal immediately; mirror
                    # that exact state into the durable job row.
                    with open_import_control_connection() as connection:
                        begin_import_control_transaction(connection)
                        latest = get_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            ensure_tables=False,
                        )
                        if latest["status"] in IMPORT_ACTIVE_STATUSES:
                            mark_import_job_canceled(connection, job_key, user_workspace_key, workspace_key)
                        connection.commit()
                        job = get_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            ensure_tables=False,
                        )
                    cancel_accepted = job["status"] == "canceled"
                elif cancel_receipt.get("status") == "canceling":
                    with open_import_control_connection(read_only=True) as connection:
                        job = get_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            ensure_tables=False,
                        )
                    cancel_accepted = True
                else:
                    # The worker crossed the non-cancelable boundary between
                    # the preflight receipt and the interrupt.  Remove the
                    # provisional flag if the durable transaction is still
                    # active, and return the actual operation/job truth.
                    with open_import_control_connection() as connection:
                        begin_import_control_transaction(connection)
                        latest = get_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            ensure_tables=False,
                        )
                        if latest["status"] in IMPORT_ACTIVE_STATUSES:
                            update_import_job(
                                connection,
                                job_key,
                                user_workspace_key,
                                workspace_key,
                                cancel_requested=False,
                            )
                        connection.commit()
                        job = get_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            ensure_tables=False,
                        )
                    cancel_accepted = job["status"] == "canceled"

            # Re-read after the interrupt when the worker may have already
            # completed its rollback and terminal state update.
            if should_interrupt and cancel_receipt is not None and cancel_receipt.get("status") == "canceling":
                with open_import_control_connection(read_only=True) as connection:
                    latest = get_import_job(
                        connection,
                        job_key,
                        user_workspace_key,
                        workspace_key,
                        ensure_tables=False,
                    )
                    if latest["status"] in IMPORT_TERMINAL_STATUSES:
                        job = latest
                        cancel_accepted = latest["status"] == "canceled"
            if cleanup_preview_artifacts:
                # Preview cancellation is also the explicit release point for
                # a staging table shared with a completed append job.  Wait for
                # the canonical workspace writer to leave before dropping the
                # table so DuckDB never races catalog cleanup with postprocess.
                with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):
                    with open_import_control_connection(purpose="import-preview-cleanup") as connection:
                        latest = get_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            ensure_tables=False,
                        )
                        finalize_canceled_preview_artifacts(
                            connection,
                            latest,
                            project_root=ROOT,
                        )
                        connection.commit()
                        job = get_import_job(
                            connection,
                            job_key,
                            user_workspace_key,
                            workspace_key,
                            ensure_tables=False,
                        )
            self.send_json({
                "job": job,
                "operation": import_job_operation_receipt(job),
                "cancelAccepted": cancel_accepted,
            })
        except Exception as error:
            self.send_import_runtime_error(error)

    def request_actor(self) -> str:
        return str(getattr(self, "_request_actor", "local-owner") or "local-owner")

    def request_role(self) -> str:
        role = str(getattr(self, "_request_role", "owner") or "owner").strip().lower()
        return role if role in {"owner", "editor", "viewer"} else "viewer"

    def require_owner_role(self, message: str) -> bool:
        if self.request_role() == "owner":
            return True
        self.close_connection_with_unread_body()
        self.send_json({
            "error": message,
            "code": "WORKSPACE_ROLE_FORBIDDEN",
        }, status=403)
        return False

    def audit_request_key(self, payload: dict[str, Any] | None, prefix: str) -> str:
        body = payload if isinstance(payload, dict) else {}
        supplied = str(
            self.headers.get("X-BI-Request-Key")
            or self.headers.get("Idempotency-Key")
            or self.headers.get("X-BI-Operation-Key")
            or body.get("requestKey")
            or body.get("requestId")
            or body.get("operationKey")
            or body.get("actionLogKey")
            or ""
        ).strip()
        return supplied or f"{prefix}-{uuid.uuid4().hex}"

    def audit_event_spec(
        self,
        payload: dict[str, Any] | None,
        *,
        request_prefix: str,
        object_type: str,
        object_key: str,
        action: str,
        details: dict[str, Any] | None = None,
        source: str = "frontend",
        user_workspace_key: str | None = None,
        workspace_key: str | None = None,
    ) -> AuditEventSpec:
        request_key = self.audit_request_key(payload, request_prefix)
        return AuditEventSpec(
            event_key=f"audit-{uuid.uuid4().hex}",
            request_key=request_key,
            user_workspace_key=user_workspace_key or active_user_workspace_key(),
            workspace_key=workspace_key or active_workspace_key(),
            actor=self.request_actor(),
            role=self.request_role(),
            source=source,
            object_type=object_type,
            object_key=object_key,
            action=action,
            details=details or {},
        )

    def send_audited_mutation_error(self, error: Exception, prefix: str) -> None:
        if isinstance(error, equivalence_actions.ReviewChanged):
            self.send_json({"error": str(error), "code": "REVIEW_CHANGED", "committed": False}, status=409)
            return
        if isinstance(error, (ViewEditConflict, RelationshipEditConflict)):
            self.send_json({"error": str(error), "code": error.code, "committed": False}, status=409)
            return
        if isinstance(error, DashboardEditConflict):
            self.send_json({"error": str(error), "code": "DASHBOARD_EDIT_CONFLICT", "committed": False}, status=409)
            return
        if isinstance(error, TemplateConflict):
            self.send_json({"error": str(error), "code": "DASHBOARD_TEMPLATE_CONFLICT", "committed": False}, status=409)
            return
        if isinstance(error, WebAgentExecutionGrantError):
            self.send_json({
                "error": str(error),
                "code": error.code,
                "committed": False,
            }, status=error.status)
            return
        if isinstance(error, AuditRequestConflict):
            self.send_json({
                "error": str(error),
                "code": "AUDIT_REQUEST_CONFLICT",
                "committed": False,
            }, status=409)
            return
        self.send_json({
            "error": f"{prefix}{error}",
            "code": "AUDIT_TRANSACTION_FAILED",
            "committed": False,
        }, status=500)

    def send_workspace_mutation_error(
        self,
        error: WorkspaceMutationRequestConflict
        | WorkspaceMutationFailedReplay
        | WorkspaceMutationPendingRepair
        | WorkspaceMutationRepairRequired,
    ) -> None:
        intent = error.intent if isinstance(error.intent, dict) else {}
        repair_required = isinstance(
            error,
            (WorkspaceMutationPendingRepair, WorkspaceMutationRepairRequired),
        )
        self.send_json({
            "error": str(error),
            "code": error.code,
            "requestKey": str(intent.get("requestKey") or "") or None,
            "intentKey": str(intent.get("intentKey") or "") or None,
            "intentStatus": str(intent.get("status") or "") or None,
            "repairRequired": repair_required,
            "retryable": repair_required,
        }, status=503 if repair_required else 409)

    def commit_audited_mutation(
        self,
        connection: sqlite3.Connection,
        audit_spec: AuditEventSpec,
        mutation: Any,
        *,
        error_prefix: str,
        mutation_payload: Mapping[str, Any] | None = None,
        audit_runner: Callable[..., Any] | None = None,
    ) -> Any | None:
        try:
            authorize_web_agent_execution_grant(connection, audit_spec, mutation_payload)
            outcome = (audit_runner or run_audited_mutation)(connection, audit_spec, mutation)
            connection.commit()
            return outcome
        except Exception as error:
            if connection.in_transaction:
                connection.rollback()
            self.send_audited_mutation_error(error, error_prefix)
            return None

    def begin_request_operation(
        self,
        kind: str,
        timeout_seconds: float,
        payload: dict[str, Any] | None = None,
    ) -> OperationContext:
        operation_key = str(
            self.headers.get("X-BI-Operation-Key")
            or ((payload or {}).get("operationKey") if isinstance(payload, dict) else "")
            or ""
        ).strip()
        return OPERATION_REGISTRY.begin(
            operation_key,
            active_user_workspace_key(),
            active_workspace_key(),
            kind,
            timeout_seconds=timeout_seconds,
            actor=self.request_actor(),
            role=self.request_role(),
        )

    def send_operation_receipt(self, operation_key: str) -> None:
        try:
            receipt = OPERATION_REGISTRY.get(
                active_user_workspace_key(),
                active_workspace_key(),
                operation_key,
                actor=self.request_actor(),
                role=self.request_role(),
            )
            self.send_json({"operation": receipt})
        except OperationNotFound:
            # Synchronous business requests register only after they acquire
            # the workspace lifecycle lock.  Their status poll can overtake
            # that queued request, so an absent receipt is a valid
            # pre-registration state rather than an HTTP/network failure.
            self.send_json({"operation": None, "pendingRegistration": True})
        except OperationError as error:
            self.send_json({"error": str(error), "code": error.code}, status=error.http_status)

    def cancel_operation(self, operation_key: str) -> None:
        try:
            self.read_json_body()
            actor = self.request_actor()
            role = self.request_role()
            if role not in {"owner", "editor"}:
                self.send_json(
                    {"error": "查看者不能取消操作", "code": "WORKSPACE_ROLE_FORBIDDEN"},
                    status=403,
                )
                return
            receipt = OPERATION_REGISTRY.cancel(
                active_user_workspace_key(),
                active_workspace_key(),
                operation_key,
                actor=actor,
                role=role,
            )
            self.send_json({"operation": receipt})
        except OperationNotFound:
            self.send_json({"operation": None, "cancelAccepted": True, "pendingRegistration": True})
        except OperationError as error:
            self.send_json({"error": str(error), "code": error.code}, status=error.http_status)

    def send_operation_error(
        self,
        error: Exception,
        operation: OperationContext | None,
        *,
        status: int,
        prefix: str = "",
        result: dict[str, Any] | None = None,
    ) -> None:
        self.send_json(DashboardHandler.operation_error_payload(self, error, operation, prefix=prefix, result=result), status=status)

    def operation_error_payload(
        self,
        error: Exception,
        operation: OperationContext | None,
        *,
        prefix: str = "",
        result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        receipt = operation.fail(error, result=result) if operation else None
        message = f"{prefix}{error}" if prefix else str(error)
        payload: dict[str, Any] = {"error": message}
        code = getattr(error, "code", "")
        if code:
            payload["code"] = code
        if receipt:
            payload["operation"] = receipt
        return payload

    def send_dashboard_versions(self, dashboard_key: str, preview_ids: list[str] | None = None) -> None:
        try:
            can_restore = self.request_role() == "owner"
            if preview_ids is not None:
                if not can_restore:
                    self.send_json({"error": "只有用户工作区所有者可以预览恢复操作"}, status=403)
                    return
                if len(preview_ids) != 1 or not re.fullmatch(r"[1-9][0-9]{0,17}", preview_ids[0]):
                    raise ValueError("请选择一个有效的看板版本")
                with open_connection(read_only=True) as connection:
                    preview = dashboard_restore_preview(connection, normalize_dashboard_key(dashboard_key), int(preview_ids[0]))
                self.send_json(preview)
                return
            with open_connection() as connection:
                ensure_dashboard_tables(connection)
                versions = list_dashboard_versions(connection, normalize_dashboard_key(dashboard_key), 100)
            self.send_json({"dashboardKey": dashboard_key, "versions": versions, "count": len(versions), "canRestore": can_restore})
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)

    def restore_dashboard_version_entry(self) -> None:
        if self.request_role() != "owner":
            self.send_json({"error": "只有用户工作区所有者可以恢复看板版本"}, status=403)
            return
        committed = False
        try:
            payload = self.read_json_body()
            dashboard_key = normalize_dashboard_key(str(payload.get("dashboardKey") or "default"))
            raw_id = payload.get("versionId")
            if type(raw_id) not in (int, str) or not re.fullmatch(r"[1-9][0-9]{0,17}", str(raw_id)):
                raise ValueError("请选择一个有效的看板版本")
            version_id = int(raw_id)
            expected = payload.get("expectedCurrentSignature")
            if "expectedCurrentSignature" in payload and (not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected)):
                raise ValueError("无效的看板预览签名，请重新查看恢复影响")
            details: dict[str, Any] = {"versionId": version_id}
            if expected is not None:
                details["previewDigest"] = hashlib.sha256(expected.encode("ascii")).hexdigest()
            with open_connection() as connection:
                ensure_dashboard_tables(connection)
                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="dashboard-restore-version",
                    object_type="dashboard",
                    object_key=dashboard_key,
                    action="restore-version",
                    details=details,
                )
                outcome = run_audited_dashboard_restore(
                    connection,
                    audit_spec,
                    lambda target: restore_dashboard_version(
                        target,
                        dashboard_key,
                        version_id,
                        actor=self.request_actor(),
                        expected_current_signature=expected,
                    ),
                )
                # A replay already has a durable restore, even if reloading its response fails.
                committed = outcome.replayed
                result = outcome.value
                if result is None:
                    result = dashboard_version_restore_receipt(connection, dashboard_key, version_id)
                if outcome.replayed and (result["restoredVersion"] is None or result["newVersion"] is None):
                    raise RuntimeError("看板版本幂等重放后无法恢复结果")
                # A request key can replay its durable receipt. An editor retry also
                # needs to know whether the previewed version is still current.
                if outcome.replayed and (expected is not None or self.headers.get("X-BI-Operation-Key")):
                    latest = list_dashboard_versions(connection, dashboard_key, limit=1)
                    try:
                        restored = dashboard_restore_preview(connection, dashboard_key, version_id)
                    except ValueError:
                        restored = None
                    if (not latest or not restored or not restored["matchesCurrent"]
                            or result["newVersion"] not in (None, latest[0]["version"])):
                        connection.rollback()
                        self.send_json({
                            "error": "此前的恢复已执行，看板随后已变化。请刷新看板后核对。",
                            "code": "DASHBOARD_RESTORE_SUPERSEDED", "committed": True,
                            "audit": outcome.receipt(),
                        }, status=409)
                        return
                response = build_payload(connection)
                connection.commit()
                committed = True
        except Exception as error:
            if committed:
                self.send_json({
                    "error": "看板版本已恢复，读取最新配置失败。请刷新看板后核对。",
                    "code": "DASHBOARD_RESTORE_REFRESH_FAILED", "committed": True,
                    "audit": outcome.receipt(),
                }, status=500)
            elif isinstance(error, (TypeError, ValueError)) and not isinstance(error, AuditRequestConflict):
                self.send_json({"error": str(error)}, status=400)
            else:
                self.send_audited_mutation_error(error, "恢复看板版本失败：")
            return

        refresh_committed_workspace_payload(response, action_label="看板版本恢复")
        response["dashboardVersionRestore"] = result
        response["audit"] = outcome.receipt()
        response["committed"] = True
        self.send_json(response)

    def send_relationship_validation_history(self, relation_key: str) -> None:
        with open_connection() as connection:
            history = list_relationship_validation_history(connection, relation_key, 100)
        self.send_json({"relationKey": relation_key, "history": history, "count": len(history)})

    def save_review_followup(self) -> None:
        try:
            body = self.read_json_body()
            scope = active_user_workspace_key(), active_workspace_key()
            ticket = apparel_followup.validate(body, scope)
            spec = self.audit_event_spec(
                body, request_prefix="review-followup", object_type="apparel-followup",
                object_key=equivalence_digest(ticket["item"]), action=ticket["action"],
                details={"reviewDigest": equivalence_digest(ticket)},
            )
            with open_connection(purpose="apparel-followup") as connection:
                authorize_web_agent_execution_grant(connection, spec, body)
                result = run_audited_mutation(connection, spec,
                    lambda db: apparel_followup.save(db, ticket, (spec.actor, spec.role)))
                connection.commit()
        except apparel_review_plan.PlanConflict as error:
            self.send_json({"error": str(error), "code": "APPAREL_REVIEW_PLAN_CONFLICT", "committed": False}, status=409)
            return
        except (AuditRequestConflict, WebAgentExecutionGrantError) as error:
            self.send_audited_mutation_error(error, "复盘跟进未保存：")
            return
        except (TypeError, ValueError, KeyError) as error:
            self.send_json({"error": str(error), "committed": False}, status=400)
            return
        except Exception:
            self.send_json({"error": "复盘跟进保存失败，请重新计算并核实状态", "committed": False}, status=500)
            return
        self.send_json({"committed": True, "replayed": result.replayed, "audit": result.receipt()})

    def apparel_review_plan_request(self, *, write: bool) -> None:
        try:
            if write:
                payload = self.read_json_body()
                apparel_review_plan.validate_request(payload, active_user_workspace_key(), active_workspace_key())
                spec = self.audit_event_spec(
                    payload, request_prefix="apparel-review", object_type="apparel-review-plan",
                    object_key="default", action="clear" if payload["plan"] is None else "save",
                    details={"revision": payload["revision"], "plan": payload["plan"]},
                )
                with open_connection(purpose="apparel-review-plan-save") as connection:
                    authorize_web_agent_execution_grant(connection, spec, payload)
                    result = apparel_review_plan.save(connection, payload, spec)
            else:
                with open_connection(read_only=True, purpose="apparel-review-plan") as connection, connection.read_snapshot():
                    result = apparel_review_plan.read(connection)
        except apparel_review_plan.PlanConflict as error:
            self.send_json({"error": str(error), "code": "APPAREL_REVIEW_PLAN_CONFLICT"}, status=409)
            return
        except (AuditRequestConflict, WebAgentExecutionGrantError) as error:
            self.send_audited_mutation_error(error, "复盘方案保存失败：")
            return
        except ValueError as error:
            self.send_json({"error": str(error), "code": "APPAREL_REVIEW_PLAN_INVALID"}, status=400)
            return
        except Exception:
            self.send_json({"error": "复盘方案暂时不可用，请重新读取", "code": "APPAREL_REVIEW_PLAN_FAILED"}, status=500)
            return
        self.send_json(result)

    def send_query_diagnostics(self) -> None:
        with open_connection() as connection:
            payload = query_diagnostic_summary(connection, 100)
        self.send_json(payload)

    def send_audit_events(self) -> None:
        with open_connection() as connection:
            events = list_audit_events(
                connection,
                200,
                user_workspace_key=active_user_workspace_key(),
                workspace_key=active_workspace_key(),
            )
        registry_path = credential_database_path(ROOT)
        if registry_path.exists():
            with closing(sqlite3.connect(registry_path)) as connection:
                connection.row_factory = sqlite3.Row
                registry_events = list_control_plane_audit_events(
                    connection,
                    500,
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                    include_registry_scope=True,
                    include_global_scope=self.request_role() == "owner",
                )
            events.extend(registry_events)
            events.extend(list_workspace_mutation_audit_events(
                ROOT,
                user_workspace_key=active_user_workspace_key(),
                workspace_key=active_workspace_key(),
                limit=500,
            ))
            if self.request_role() == "owner":
                events.extend(list_workspace_mutation_audit_events(
                    ROOT,
                    user_workspace_key="global",
                    workspace_key="global",
                    limit=500,
                ))
            events.sort(key=lambda event: (event["createdAt"], int(event["id"])), reverse=True)
            events = events[:200]
        self.send_json({"events": events, "count": len(events)})

    def send_preferences(self) -> None:
        with open_connection() as connection:
            palettes = list_theme_palettes(connection)
            connection.commit()
        settings = active_settings_state()
        scope = WebAgentDomainPackScope(
            active_user_workspace_key(),
            active_workspace_key(),
        )
        registry = list_web_agent_domain_pack_catalog(scope=scope)
        self.send_json({
            "preferences": settings["effective"],
            "settings": settings,
            "themePalettes": palettes,
            "domainEnhancementPacks": registry["packs"],
            "domainEnhancementPackDiagnostics": registry["diagnostics"],
        })

    def send_domain_enhancement_impact(self, query: dict[str, list[str]]) -> None:
        settings = active_settings_state()
        effective_key = str(settings["effective"].get("domainEnhancementPackKey") or "none").strip().lower()
        pack_key = str((query.get("packKey") or [effective_key])[0] or effective_key).strip().lower()
        target_pack_key = str((query.get("targetPackKey") or [pack_key])[0] or "none").strip().lower()
        scope = WebAgentDomainPackScope(
            active_user_workspace_key(),
            active_workspace_key(),
        )
        resolution = resolve_web_agent_domain_pack(pack_key, scope=scope)
        installed_pack = resolution.snapshot if resolution.status == "active" else None
        try:
            with open_connection() as connection:
                impact = collect_domain_enhancement_impact(
                    connection,
                    pack_key,
                    target_pack_key=target_pack_key,
                    installed_pack=installed_pack,
                )
                connection.commit()
            self.send_json({"domainEnhancementImpact": impact})
        except AssetProvenanceError as error:
            self.send_json({"error": str(error)}, status=400)

    def update_preferences(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以修改设置"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        if not isinstance(payload, dict):
            self.send_json({"error": "偏好设置必须是 JSON 对象"}, status=400)
            return
        scope = str(payload.get("scope") or "workspace").strip().lower()
        action = str(payload.get("action") or "save").strip().lower()
        preferences_payload = payload.get("preferences", payload)
        if not isinstance(preferences_payload, dict):
            self.send_json({"error": "preferences 必须是对象"}, status=400)
            return
        if scope not in {"global", "user", "workspace"}:
            self.send_json({"error": f"不支持的设置层级：{scope}"}, status=400)
            return
        enhancement_key = str(preferences_payload.get("domainEnhancementPackKey", "") or "").strip().lower()
        valid_enhancement_keys = {
            NO_DOMAIN_PACK,
            *(
                item["packKey"]
                for item in list_web_agent_domain_pack_catalog(
                    scope=WebAgentDomainPackScope(
                        active_user_workspace_key(),
                        active_workspace_key(),
                    )
                )["packs"]
            ),
        }
        if enhancement_key and enhancement_key not in valid_enhancement_keys:
            self.send_json({"error": f"领域增强包不存在或不可用：{enhancement_key}"}, status=400)
            return
        with open_connection() as connection:
            themes = list_theme_palettes(connection)
            valid_themes = {item["themeKey"] for item in themes}
            theme_key = str(preferences_payload.get("themeKey", "") or "").strip()
            if theme_key and theme_key not in valid_themes:
                self.send_json({"error": f"主题不存在或未启用：{theme_key}"}, status=400)
                return
            if scope != "workspace" and theme_key:
                selected_theme = next((item for item in themes if item["themeKey"] == theme_key), None)
                if selected_theme and str(selected_theme.get("createdBy") or "system") != "system":
                    self.send_json({"error": "全局和用户设置只能选择内置主题；自定义主题属于当前沙盒"}, status=400)
                    return
            connection.commit()
        scope_object_key = (
            "global" if scope == "global"
            else active_user_workspace_key() if scope == "user"
            else active_workspace_key()
        )
        audit_spec = self.audit_event_spec(
            payload,
            request_prefix=f"settings-{scope}-{action}",
            object_type="settings",
            object_key=scope_object_key,
            action=f"{action}-{scope}",
            details={
                "scope": scope,
                "keys": sorted(
                    str(key) for key in preferences_payload
                    if key not in {"requestKey", "requestId", "actionLogKey"}
                ),
            },
            user_workspace_key="global" if scope == "global" else active_user_workspace_key(),
            workspace_key="registry" if scope in {"global", "user"} else active_workspace_key(),
        )
        # Catalog initialization can migrate legacy credentials in its own transaction.
        settings_context = workspace_settings_context(
            ROOT, DB_PATH, active_user_workspace_key(), active_workspace_key()
        )
        registry_path = credential_database_path(ROOT)
        with closing(sqlite3.connect(registry_path, timeout=30)) as registry_connection:
            registry_connection.row_factory = sqlite3.Row
            if action == "clear":
                mutation = lambda target: clear_setting_overrides(
                    ROOT, DB_PATH, active_user_workspace_key(), active_workspace_key(), scope,
                    connection=target,
                )
            else:
                mutation = lambda target: save_setting_overrides(
                    ROOT, DB_PATH, active_user_workspace_key(), active_workspace_key(), scope,
                    preferences_payload, connection=target,
                )
            try:
                outcome = run_control_plane_audited_mutation(
                    registry_connection, audit_spec, mutation,
                    settings_intent_digest=(
                        None if action == "clear" else setting_overrides_intent_digest(scope, preferences_payload)
                    ),
                )
            except AuditRequestConflict as error:
                self.send_audited_mutation_error(error, "保存偏好设置失败：")
                return
            registry_connection.commit()
        settings = outcome.value or load_settings_state(
            ROOT, DB_PATH, active_user_workspace_key(), active_workspace_key()
        )
        self.send_committed_settings_receipt(
            {
                "savedPreferences": settings["effective"],
                "savedPreferenceScope": scope,
                "audit": outcome.receipt(),
            },
            config_fallback={
                "preferences": settings["effective"],
                "preferenceSettings": {**settings, "context": settings_context},
            },
            committed_message="偏好设置已更新",
        )

    def send_committed_settings_receipt(
        self,
        receipt: dict[str, Any],
        *,
        config_fallback: dict[str, Any],
        committed_message: str,
    ) -> None:
        try:
            with open_connection() as connection:
                dashboard_data = build_payload(connection)
            try:
                write_payload_files(dashboard_data)
            except Exception:
                dashboard_data["warnings"] = [f"{committed_message}，但运行时载荷文件未能刷新"]
            dashboard_data.update(receipt)
            response_json = _encode_response_json(dashboard_data)
        except Exception:
            response_json = _encode_response_json({
                "config": config_fallback,
                "warnings": [f"{committed_message}，但当前工作区数据未能刷新"],
                **receipt,
            })
        _send_encoded_json(self, response_json)

    def update_llm_config(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以修改全局模型配置"):
            return
        try:
            payload = self.read_json_body()
            api_key = str(payload.get("apiKey") or "").strip()
            model_variant = str(payload.get("modelVariant") or "").strip().lower()
            initialize_global_llm_config(ROOT)
            candidate = build_global_llm_candidate(
                ROOT,
                api_key=api_key,
                model_variant=model_variant,
            )
            if not candidate.get("apiKey"):
                raise ValueError("请填写 DeepSeek API Key")
            connection_test = test_llm_config_connection(candidate, timeout=30)
            try:
                outcome = commit_audited_global_llm_config(
                    ROOT,
                    request_key=self.audit_request_key(payload, "llm-config-save"),
                    actor=self.request_actor(),
                    role=self.request_role(),
                    source="frontend",
                    api_key=api_key,
                    model_variant=model_variant,
                    candidate=candidate,
                    bind_tested_values=True,
                    connection_test_passed=True,
                )
            except sqlite3.IntegrityError:
                self.send_audited_mutation_error(
                    RuntimeError("模型配置与审计均未提交"),
                    "保存模型配置失败：",
                )
                return
            SYSTEM_STATUS_CACHE.clear()
            saved_config = outcome.value or load_global_llm_private_config(ROOT)
            saved_status = public_llm_status(saved_config)
            receipt = {
                "savedLlmStatus": saved_status,
                "llmTest": connection_test,
                "audit": outcome.receipt(),
            }
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
            return

        self.send_committed_settings_receipt(
            receipt,
            config_fallback={"llmStatus": saved_status},
            committed_message="模型配置已保存",
        )

    def update_theme_palette(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理主题"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        action = str(payload.get("action") or "upsert").strip()
        try:
            with open_connection() as connection:
                if action == "delete":
                    theme_key = str(payload.get("themeKey") or "").strip()
                    audit_spec = self.audit_event_spec(
                        payload,
                        request_prefix="theme-delete",
                        object_type="theme-palette",
                        object_key=theme_key,
                        action="delete",
                        details={"themeKey": theme_key},
                    )
                    outcome = run_audited_mutation(
                        connection, audit_spec,
                        lambda target: delete_theme_palette(target, theme_key),
                    )
                    receipt = {"deletedThemePalette": outcome.value or {"themeKey": theme_key, "replayed": True}}
                else:
                    if action not in {"upsert", "save"}:
                        self.send_json({"error": f"未知主题操作：{action}"}, status=400)
                        return
                    theme_payload = payload.get("theme", payload)
                    if not isinstance(theme_payload, dict):
                        self.send_json({"error": "theme 必须是对象"}, status=400)
                        return
                    theme_key = str(theme_payload.get("themeKey") or "").strip()
                    audit_spec = self.audit_event_spec(
                        payload,
                        request_prefix="theme-save",
                        object_type="theme-palette",
                        object_key=theme_key,
                        action="save",
                        details={"themeKey": theme_key, "name": str(theme_payload.get("name") or "").strip()},
                    )
                    outcome = run_audited_mutation(
                        connection, audit_spec,
                        lambda target: upsert_theme_palette(target, theme_payload),
                    )
                    saved = outcome.value
                    if saved is None:
                        saved = read_theme_palette(connection, theme_key)
                    if saved is None:
                        raise RuntimeError("主题幂等重放后无法恢复结果")
                    receipt = {"savedThemePalette": saved}
                dashboard_data = build_payload(connection)
                write_payload_files(dashboard_data)
                dashboard_data.update(receipt)
                dashboard_data["audit"] = outcome.receipt()
                response_json = _encode_response_json(dashboard_data)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"保存主题失败：{error}"}, status=500)
        else:
            _send_encoded_json(self, response_json)

    def send_config_export(self) -> None:
        with open_connection() as connection:
            payload = export_metadata_config(connection)
        self.send_json(payload)

    def send_douyin_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以查看抖音凭据状态"):
            return
        with open_connection() as connection:
            auth = load_douyin_auth(connection)
        self.send_json({"douyinAuth": public_douyin_auth_status(auth)})

    def send_douyin_qr_status(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以查看抖音登录桥接状态"):
            return
        try:
            status = request_douyin_bridge("/status", timeout=8)
        except Exception as error:
            with open_connection(read_only=True) as connection:
                auth = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "bridge": normalize_bridge_status({
                    "running": False,
                    "authenticated": False,
                    "message": f"桥接服务未启动：{error}",
                }, auth)
            })
            return
        with open_connection(read_only=True) as connection:
            auth_status = public_douyin_auth_status(load_douyin_auth(connection))
        self.send_json({"bridge": normalize_bridge_status(status, auth_status)})

    def finalize_douyin_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以完成抖音凭据保存"):
            return
        try:
            self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        try:
            status = request_douyin_bridge("/status", timeout=8)
            require_douyin_bridge_scope(status)
            cookie = normalize_cookie_header(str(status.get("cookie") or ""))
            if not status.get("authenticated") or not cookie:
                with open_connection(read_only=True) as connection:
                    auth_status = public_douyin_auth_status(load_douyin_auth(connection))
                self.send_json({
                    "error": "抖音桥接尚未完成登录",
                    "code": "DOUYIN_AUTH_NOT_READY",
                    "bridge": normalize_bridge_status(status, auth_status),
                }, status=409)
                return
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({
                "bridge": normalize_bridge_status(status, auth_status),
                "finalized": True,
            })
        except PermissionError as error:
            self.send_json({
                "error": str(error),
                "code": "DOUYIN_BRIDGE_SCOPE_INVALID",
                "committed": False,
            }, status=409)
        except Exception as error:
            self.send_audited_mutation_error(error, "保存抖音桥接凭据失败：")

    def send_system_status(self) -> None:
        database_path = active_db_path()
        enhancement_pack = current_web_agent_domain_pack() or {}
        context_receipt = current_web_agent_context_receipt() or {}
        registry_path = credential_database_path(ROOT)
        # A CLI save changes the shared SQLite control plane without clearing this process's cache.
        # Bind its pre-read fingerprint so an in-flight build cannot publish old settings under a new version.
        registry_fingerprint = (
            _file_cache_fingerprint(registry_path),
            _file_cache_fingerprint(Path(f"{registry_path}-wal")),
        )
        scope_key = (
            "system-status",
            registry_fingerprint,
            active_user_workspace_key(),
            active_workspace_key(),
            str(database_path.resolve()),
            str(current_web_agent_domain_pack_key() or NO_DOMAIN_PACK),
            str(enhancement_pack.get("version") or ""),
            str(context_receipt.get("contextDigest") or ""),
        )
        # The workspace GET dispatcher already serializes this scope.
        cache_key = (*scope_key, database_cache_fingerprint())
        payload = SYSTEM_STATUS_CACHE.get(cache_key)
        if payload is None:
            clear_revision = SYSTEM_STATUS_CACHE.clear_revision
            with open_connection() as connection:
                payload = build_system_status(
                    connection,
                    database_path,
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                    project_root=ROOT,
                )
            cache_key = (*scope_key, database_cache_fingerprint())
            SYSTEM_STATUS_CACHE.set(cache_key, payload, expected_clear_revision=clear_revision)
        else:
            # Registry intents can change without changing the business database fingerprint.
            payload = {**payload, "summary": {**payload["summary"], "pendingRepairs": pending_repair_count(
                ROOT, user_workspace_key=active_user_workspace_key(), workspace_key=active_workspace_key(),
            )}}
        payload["workspace"] = active_workspace_info()
        self.send_json(payload)

    def apply_config_export(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以应用配置"):
            return
        try:
            body = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        if not isinstance(body, dict):
            self.send_json({"error": "配置导入请求必须是 JSON 对象"}, status=400)
            return

        if body.get("confirm") is not True:
            self.send_json({"error": "导入配置需要 confirm=true"}, status=400)
            return
        config = body.get("config", body)
        try:
            tables = validated_config_tables(config)
        except InvalidConfigPayload as error:
            self.send_json({"error": str(error)}, status=400)
            return

        config_digest = sha256_compact_sorted_json(config)
        expected_counts = {table_name: len(rows) for table_name, rows in tables.items()}
        try:
            request_key = self.audit_request_key(body, "config-import")
            recovery_snapshot = self.automatic_workspace_snapshot(
                reason="before-config-apply",
                request_key=request_key,
            )
            audit_spec = self.audit_event_spec(
                {**body, "requestKey": request_key},
                request_prefix="config-import",
                object_type="configuration",
                object_key="dashboard-config",
                action="restore",
                details={
                    "configDigest": config_digest,
                    "tableRowCounts": expected_counts,
                    "recoverySnapshotKey": recovery_snapshot["snapshotKey"],
                    "recoverySnapshotDigest": recovery_snapshot["manifestSha256"],
                },
                source="frontend",
            )
            with closing(open_connection()) as connection:
                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    prepare_config_schema(target, ensure_dashboard_defaults=True)
                    restored = restore_config_tables(target, tables, normalize_connector_json_nulls=True)
                    config_errors, _ = validate_system_config(target, load_app_config(target))
                    if config_errors:
                        raise ValueError("配置校验失败：" + "；".join(config_errors[:12]))
                    return {"response": build_payload(target), "restored": restored}

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                if outcome.value is None:
                    response = build_payload(connection)
                    restored = expected_counts
                else:
                    response = outcome.value["response"]
                    restored = outcome.value["restored"]
                response["appliedConfig"] = {
                    "restored": restored,
                    "committed": True,
                    "replayed": outcome.replayed,
                    "recoverySnapshot": public_workspace_snapshot(recovery_snapshot),
                }
                response["audit"] = outcome.receipt()
                json.dumps(response, ensure_ascii=False)
                connection.commit()
            post_commit_warnings = []
            try:
                write_payload_files(response)
            except Exception as error:
                post_commit_warnings.append(f"配置已提交，但运行时载荷文件刷新失败：{error}")
            try:
                invalidate_table_query_cache()
            except Exception as error:
                post_commit_warnings.append(f"配置已提交，但查询缓存刷新失败：{error}")
            if post_commit_warnings:
                response["warnings"] = [*response.get("warnings", []), *post_commit_warnings]
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "导入配置失败：")
            return
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
            return
        except WorkspaceSnapshotError as error:
            self.send_json({
                "error": f"应用配置前未能创建恢复点，配置未修改：{error}",
                "code": "WORKSPACE_SNAPSHOT_REQUIRED",
            }, status=409)
            return
        except ConnectorCapabilityError as error:
            self.send_json(error.payload(), status=409)
            return
        except ValueError as error:
            self.send_json({"error": f"导入配置失败：{error}"}, status=400)
            return
        except sqlite3.IntegrityError as error:
            self.send_json({"error": f"导入配置失败：配置约束冲突：{error}"}, status=400)
            return
        except Exception as error:
            self.send_json({"error": f"导入配置失败：{error}"}, status=500)
            return
        self.send_json(response)

    def send_talent_map(self) -> None:
        with open_connection() as connection:
            ensure_talent_map_sync_columns(connection)
            connection.commit()
            payload = load_talent_map_rows(connection)
        self.send_json({"talentMap": payload})

    def update_douyin_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音凭据"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        action = str(payload.get("action") or "save").strip().lower()
        if action not in {"save", "clear"}:
            self.send_json({"error": "抖音凭据操作只支持 save 或 clear"}, status=400)
            return
        cookie = ""
        if action == "save":
            cookie = normalize_cookie_header(str(payload.get("cookie") or ""))
            if not cookie:
                self.send_json({"error": "请粘贴抖音网页登录后的 Cookie"}, status=400)
                return
            if "=" not in cookie or ";" not in cookie:
                self.send_json({"error": "Cookie 格式看起来不完整，请粘贴完整请求 Cookie"}, status=400)
                return

        timestamp = datetime.now().isoformat(timespec="seconds")
        audit_spec = self.audit_event_spec(
            payload,
            request_prefix=f"douyin-auth-{action}",
            object_type="credential",
            object_key=DOUYIN_AUTH_KEY,
            action=action,
            details={
                "credentialType": "douyin-cookie",
                "credentialChanged": True,
                "credentialDigest": hashlib.sha256(cookie.encode("utf-8")).hexdigest() if cookie else "cleared",
            },
            source="frontend",
        )
        try:
            with open_connection() as connection:
                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    ensure_local_secret_table(target)
                    if action == "clear":
                        delete_local_secret_row(target, DOUYIN_AUTH_KEY)
                        return {}
                    upsert_local_secret_row(
                        target, DOUYIN_AUTH_KEY, json.dumps({"cookie": cookie}, ensure_ascii=False), timestamp, timestamp,
                    )
                    return load_douyin_auth(target)

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                auth = outcome.value if outcome.value is not None else load_douyin_auth(connection)
                connection.commit()
            self.send_json({
                "douyinAuth": public_douyin_auth_status(auth),
                "audit": outcome.receipt(),
            })
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "保存抖音凭据失败：")
        except Exception as error:
            self.send_audited_mutation_error(error, "保存抖音凭据失败：")

    def persist_bridge_cookie_if_authenticated(self, status: dict) -> dict:
        if self.request_role() != "owner":
            raise PermissionError("只有用户工作区所有者可以保存抖音凭据")
        require_douyin_bridge_scope(status)
        with open_connection() as connection:
            if status.get("authenticated") and status.get("cookie"):
                cookie = normalize_cookie_header(str(status.get("cookie") or ""))
                credential_digest = hashlib.sha256(cookie.encode("utf-8")).hexdigest()
                audit_spec = AuditEventSpec(
                    event_key=f"audit-{uuid.uuid4().hex}",
                    request_key=f"douyin-bridge-cookie-{credential_digest}",
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                    actor=self.request_actor(),
                    role=self.request_role(),
                    source="frontend",
                    object_type="credential",
                    object_key=DOUYIN_AUTH_KEY,
                    action="save-bridge-cookie",
                    details={
                        "credentialType": "douyin-cookie",
                        "credentialDigest": credential_digest,
                    },
                )
                outcome = run_audited_mutation(
                    connection,
                    audit_spec,
                    lambda target: save_douyin_cookie(target, cookie),
                )
                auth_status = outcome.value or public_douyin_auth_status(load_douyin_auth(connection))
                connection.commit()
                return auth_status
            return public_douyin_auth_status(load_douyin_auth(connection))

    def start_douyin_qr_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            payload = {}
        keyword = str(payload.get("keyword") or "").strip()
        try:
            ensure_douyin_bridge_process()
            status = request_douyin_bridge("/start", {"keyword": keyword}, timeout=30)
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({"bridge": normalize_bridge_status(status, auth_status)})
        except Exception as error:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": f"启动抖音二维码桥接失败：{error}",
                "bridge": normalize_bridge_status({"message": str(error)}, auth_status),
            }, status=500)

    def submit_douyin_phone_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            payload = {}
        phone = str(payload.get("phone") or "").strip()
        if not phone:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": "请输入手机号",
                "bridge": normalize_bridge_status({"running": False, "message": "请输入手机号"}, auth_status),
            }, status=400)
            return
        try:
            ensure_douyin_bridge_process()
            status = request_douyin_bridge("/phone", {"phone": phone}, timeout=30)
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({"bridge": normalize_bridge_status(status, auth_status)})
        except Exception as error:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": f"提交手机号到抖音桥接失败：{error}",
                "bridge": normalize_bridge_status({"running": True, "message": str(error)}, auth_status),
            }, status=500)

    def submit_douyin_sms_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            payload = {}
        code = str(payload.get("code") or "").strip()
        if not code:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": "请输入验证码",
                "bridge": normalize_bridge_status({"running": False, "message": "请输入验证码"}, auth_status),
            }, status=400)
            return
        try:
            ensure_douyin_bridge_process()
            status = request_douyin_bridge("/sms", {"code": code}, timeout=30)
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({"bridge": normalize_bridge_status(status, auth_status)})
        except Exception as error:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": f"提交验证码到抖音桥接失败：{error}",
                "bridge": normalize_bridge_status({"running": True, "message": str(error)}, auth_status),
            }, status=500)

    def start_douyin_risk_sms_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        try:
            ensure_douyin_bridge_process()
            status = request_douyin_bridge("/risk-sms-start", {}, timeout=30)
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({"bridge": normalize_bridge_status(status, auth_status)})
        except Exception as error:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": f"点击接收手机验证码失败：{error}",
                "bridge": normalize_bridge_status({"running": True, "message": str(error)}, auth_status),
            }, status=500)

    def resend_douyin_risk_sms_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        try:
            ensure_douyin_bridge_process()
            status = request_douyin_bridge("/risk-sms-resend", {}, timeout=30)
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({"bridge": normalize_bridge_status(status, auth_status)})
        except Exception as error:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": f"重新发送验证码失败：{error}",
                "bridge": normalize_bridge_status({"running": True, "message": str(error)}, auth_status),
            }, status=500)

    def show_douyin_qr_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        try:
            ensure_douyin_bridge_process()
            status = request_douyin_bridge("/qr", {}, timeout=30)
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({"bridge": normalize_bridge_status(status, auth_status)})
        except Exception as error:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": f"切换二维码登录失败：{error}",
                "bridge": normalize_bridge_status({"message": str(error)}, auth_status),
            }, status=500)

    def toggle_douyin_browser_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        try:
            ensure_douyin_bridge_process()
            status = request_douyin_bridge("/toggle-browser", {}, timeout=30)
            auth_status = self.persist_bridge_cookie_if_authenticated(status)
            self.send_json({"bridge": normalize_bridge_status(status, auth_status)})
        except Exception as error:
            with open_connection() as connection:
                auth_status = public_douyin_auth_status(load_douyin_auth(connection))
            self.send_json({
                "error": f"切换抖音浏览器显示状态失败：{error}",
                "bridge": normalize_bridge_status({"message": str(error)}, auth_status),
            }, status=500)

    def stop_douyin_qr_auth(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理抖音登录桥接"):
            return
        global DOUYIN_BRIDGE_PROCESS, DOUYIN_BRIDGE_PROCESS_SCOPE
        expected_scope = douyin_bridge_scope_key()
        try:
            status = request_douyin_bridge("/shutdown", {}, timeout=8, expected_scope=expected_scope)
        except Exception:
            status = {"running": False, "authenticated": False, "message": "桥接服务已停止或未启动"}
        finally:
            with DOUYIN_BRIDGE_LOCK:
                if DOUYIN_BRIDGE_PROCESS_SCOPE == expected_scope:
                    if DOUYIN_BRIDGE_PROCESS and DOUYIN_BRIDGE_PROCESS.poll() is None:
                        try:
                            DOUYIN_BRIDGE_PROCESS.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            DOUYIN_BRIDGE_PROCESS.terminate()
                    DOUYIN_BRIDGE_PROCESS = None
                    DOUYIN_BRIDGE_PROCESS_SCOPE = None
        with open_connection() as connection:
            auth_status = public_douyin_auth_status(load_douyin_auth(connection))
        self.send_json({"bridge": normalize_bridge_status(status, auth_status)})

    def read_json_body(self) -> dict:
        cached = getattr(self, "_json_body_cache", _JSON_BODY_UNSET)
        if cached is not _JSON_BODY_UNSET:
            return cached
        length = int(self.headers.get("Content-Length", "0"))
        return self._read_json_request_body(length)

    def send_web_agent_error(self, error: Exception) -> None:
        if isinstance(error, AuditRequestConflict):
            self.send_json({"error": str(error), "code": "AUDIT_REQUEST_CONFLICT"}, status=409)
            return
        if isinstance(error, (WebAgentRunError, WebAgentSessionError, WebAgentWorkflowError, BusinessKnowledgeError)):
            self.send_json({"error": str(error), "code": error.code}, status=error.status)
            return
        if isinstance(error, OperationError):
            self.send_json({"error": str(error), "code": error.code}, status=error.http_status)
            return
        if isinstance(error, WebAgentDomainPackError):
            self.send_json({"error": str(error), "code": error.code}, status=409)
            return
        if isinstance(error, json.JSONDecodeError):
            self.send_json({"error": "JSON 格式错误", "code": "REQUEST_JSON_INVALID"}, status=400)
            return
        if isinstance(error, (TypeError, ValueError)):
            self.send_json({"error": str(error), "code": "REQUEST_INVALID"}, status=400)
            return
        self.send_json({"error": str(error) or "请求失败", "code": "WEB_AGENT_FAILED"}, status=500)

    def send_web_agent_session(self, query: dict[str, list[str]]) -> None:
        try:
            initialize_web_agent_service(active_db_path())
            session_key = str((query.get("sessionKey") or [""])[0]).strip()
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            actor = self.request_actor()
            role = self.request_role()
            with open_connection() as connection:
                session, runs = read_web_agent_session_for_restore(
                    connection,
                    session_key,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    actor=actor,
                    role=role,
                )
            self.send_json({"agentSession": session, "recentRuns": runs})
        except Exception as error:
            self.send_web_agent_error(error)

    def update_web_agent_session(self) -> None:
        try:
            payload = self.read_json_body()
            initialize_web_agent_service(active_db_path())
            action = str(payload.get("action") or "save").strip()
            session_key = str(payload.get("sessionKey") or "").strip()
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            actor = self.request_actor()
            role = self.request_role()
            if action == "clear":
                with open_connection() as connection:
                    if session_key and not get_web_agent_session(
                        connection,
                        session_key,
                        user_workspace_key=user_workspace_key,
                        workspace_key=workspace_key,
                        actor=actor,
                        role=role,
                    ):
                        raise WebAgentSessionError("SESSION_NOT_FOUND", "未找到会话", status=404)
                    deleted = clear_web_agent_session(
                        connection,
                        session_key,
                        user_workspace_key=user_workspace_key,
                        workspace_key=workspace_key,
                        actor=actor,
                        role=role,
                    )
                    encoded_response = _encode_response_json({"agentSession": None, "cleared": deleted})
                _send_encoded_json(self, encoded_response)
                return
            with open_connection() as connection:
                snapshot = payload.get("snapshot")
                if not isinstance(snapshot, dict):
                    raise WebAgentSessionError("SESSION_SNAPSHOT_INVALID", "会话快照必须是对象")
                expected_version = payload.get("expectedVersion")
                current_run_key = str(payload.get("currentRunKey") or "").strip()
                if current_run_key:
                    current_run = get_web_agent_run_record(
                        connection,
                        current_run_key,
                        user_workspace_key=user_workspace_key,
                        workspace_key=workspace_key,
                        actor=actor,
                        role=role,
                    )
                    if not current_run:
                        raise WebAgentSessionError("SESSION_RUN_NOT_FOUND", "未找到当前主体的会话任务", status=404)
                    run_session_key = str(current_run.get("sessionKey") or "")
                    if session_key and run_session_key != session_key:
                        raise WebAgentSessionError(
                            "SESSION_RUN_SCOPE_MISMATCH",
                            "当前任务不属于待保存会话",
                            status=409,
                        )
                    session_key = session_key or run_session_key
                session = save_web_agent_session(
                    connection,
                    snapshot=snapshot,
                    keep=bool(payload.get("keep")),
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    actor=actor,
                    role=role,
                    session_key=session_key,
                    expected_version=int(expected_version) if expected_version is not None else None,
                    workflow_key=str(payload.get("workflowKey") or ""),
                    current_run_key=current_run_key,
                )
            self.send_json({"agentSession": session})
        except Exception as error:
            self.send_web_agent_error(error)

    def send_web_agent_runs(self, query: dict[str, list[str]]) -> None:
        try:
            initialize_web_agent_service(active_db_path())
            session_key = str((query.get("sessionKey") or [""])[0]).strip()
            if not session_key:
                raise WebAgentRunError("RUN_SESSION_REQUIRED", "缺少会话键", status=400)
            limit = int((query.get("limit") or ["50"])[0])
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            actor = self.request_actor()
            role = self.request_role()
            with open_connection() as connection:
                runs = list_web_agent_runs(
                    connection,
                    session_key,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    actor=actor,
                    role=role,
                    limit=limit,
                )
            self.send_json({"agentRuns": runs})
        except Exception as error:
            self.send_web_agent_error(error)

    def send_web_agent_run(self, run_key: str, query: dict[str, list[str]]) -> None:
        try:
            initialize_web_agent_service(active_db_path())
            after_sequence = int((query.get("afterSequence") or ["0"])[0])
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            actor = self.request_actor()
            role = self.request_role()
            with open_connection() as connection:
                run, events = read_web_agent_run_update(
                    connection,
                    run_key,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    actor=actor,
                    role=role,
                    after_sequence=after_sequence,
                )
            self.send_json({"agentRun": run, "events": events})
        except Exception as error:
            self.send_web_agent_error(error)

    def create_web_agent_run(self) -> None:
        try:
            payload = self.read_json_body()
            idempotency_request = deepcopy(payload)
            initialize_web_agent_service(active_db_path())
            event_type = str(payload.get("eventType") or "start-request").strip()
            session_key = str(payload.get("sessionKey") or "").strip() or f"session_{uuid.uuid4().hex}"
            request_id = str(payload.get("requestId") or "").strip()
            keep_session = bool(payload.get("keepSession"))
            request_actor = self.request_actor()
            request_role = self.request_role()
            run_kinds = {
                "start-request": "web-agent.ask",
                "update-selection": "web-agent.match-update",
                "confirm-match": "web-agent.plan",
                "confirm-action": "web-agent.action-confirmation",
                "action-result": "web-agent.action-result",
            }
            run_kind = run_kinds.get(event_type)
            if not run_kind:
                raise WebAgentWorkflowError("WORKFLOW_EVENT_INVALID", f"不支持的工作流事件：{event_type}")
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            idempotency_digest = (
                operation_idempotency_intent_digest({
                    "schema": "abcd.web-agent.run-idempotency-intent.v1",
                    "kind": run_kind,
                    "scope": {
                        "userWorkspaceKey": user_workspace_key,
                        "workspaceKey": workspace_key,
                        "actor": request_actor,
                        "role": request_role,
                    },
                    "request": idempotency_request,
                })
                if request_id
                else ""
            )
            if request_id:
                with open_connection() as connection:
                    replay_run = get_web_agent_request_run(
                        connection,
                        request_id,
                        user_workspace_key=user_workspace_key,
                        workspace_key=workspace_key,
                        actor=request_actor,
                        role=request_role,
                    )
                if replay_run:
                    stored_spec_value = (
                        replay_run.get("taskSpec")
                        if isinstance(replay_run.get("taskSpec"), dict)
                        else {}
                    )
                    try:
                        stored_spec = TaskSpec.from_mapping(stored_spec_value)
                        requested_spec = TaskSpec.create(
                            operation_key="run_idempotency_probe",
                            user_workspace_key=user_workspace_key,
                            workspace_key=workspace_key,
                            kind=run_kind,
                            persistence_policy="durable",
                            request_id=request_id,
                            idempotency_digest=idempotency_digest,
                            actor=request_actor,
                            role=request_role,
                        )
                    except Exception as error:
                        raise OperationConflict("requestId 的既有幂等意图无效") from error
                    if not same_task_idempotency_intent(stored_spec, requested_spec):
                        raise OperationConflict("requestId 已用于不同幂等意图")
                    stored_request = replay_run.get("request") if isinstance(replay_run.get("request"), dict) else {}
                    stored_result = replay_run.get("result") if isinstance(replay_run.get("result"), dict) else {}
                    response_workflow = (
                        stored_result.get("workflowState")
                        if isinstance(stored_result.get("workflowState"), dict)
                        else stored_result.get("workflow")
                        if isinstance(stored_result.get("workflow"), dict)
                        else stored_request.get("workflowState")
                        if isinstance(stored_request.get("workflowState"), dict)
                        else {}
                    )
                    if not response_workflow:
                        raise OperationConflict("requestId 的既有 WebAgent 工作流回执不完整")
                    self.send_json({
                        "agentRun": replay_run,
                        "workflow": public_workflow(response_workflow),
                        "session": {
                            "sessionKey": str(replay_run.get("sessionKey") or session_key),
                            "keep": bool(stored_request.get("keepSession")),
                        },
                        "created": False,
                    }, status=200)
                    return
            selection = normalize_selection(payload.get("selection") if isinstance(payload.get("selection"), dict) else {})
            previous_run: dict[str, Any] | None = None
            previous_result: dict[str, Any] = {}
            previous_agent_ask: dict[str, Any] = {}
            previous_workflow: dict[str, Any] = {}
            action: dict[str, Any] = {}
            action_key = ""
            execution: dict[str, Any] = {}

            if event_type != "start-request":
                previous_run_key = str(payload.get("previousRunKey") or "").strip()
                if not previous_run_key:
                    raise WebAgentRunError("RUN_PREVIOUS_REQUIRED", "缺少上一阶段任务", status=400)
                with open_connection() as connection:
                    previous_run = get_web_agent_run_record(
                        connection,
                        previous_run_key,
                        user_workspace_key=active_user_workspace_key(),
                        workspace_key=active_workspace_key(),
                        actor=request_actor,
                        role=request_role,
                    )
                if not previous_run or previous_run.get("sessionKey") != session_key:
                    raise WebAgentRunError("RUN_NOT_FOUND", "未找到当前会话的上一阶段任务", status=404)
                previous_task_spec = (
                    previous_run.get("taskSpec")
                    if isinstance(previous_run.get("taskSpec"), dict)
                    else {}
                )
                previous_scope = (
                    previous_task_spec.get("scope")
                    if isinstance(previous_task_spec.get("scope"), dict)
                    else {}
                )
                if (
                    str(previous_scope.get("actor") or "").strip() != request_actor
                    or str(previous_scope.get("role") or "").strip().lower() != request_role
                ):
                    raise WebAgentRunError(
                        "RUN_SUBJECT_CHANGED",
                        "WebAgent 工作流操作者或角色已变化，请由当前主体重新发起",
                        status=409,
                    )
                previous_result = previous_run.get("result") if isinstance(previous_run.get("result"), dict) else {}
                previous_agent_ask = previous_result.get("agentAsk") if isinstance(previous_result.get("agentAsk"), dict) else {}
                previous_workflow = (
                    previous_result.get("workflowState")
                    if isinstance(previous_result.get("workflowState"), dict)
                    else previous_result.get("workflow") if isinstance(previous_result.get("workflow"), dict) else {}
                )
                if not previous_agent_ask or not previous_workflow:
                    raise WebAgentRunError("RUN_RESULT_INCOMPLETE", "上一阶段结果不完整，请重新分析", status=409)

            if event_type == "start-request":
                prompt = str(payload.get("prompt") or "").strip()
                if not prompt:
                    raise WebAgentRunError("AGENT_PROMPT_REQUIRED", "请输入分析需求", status=400)
                if len(prompt) > 2000:
                    raise WebAgentRunError("AGENT_PROMPT_TOO_LONG", "分析需求过长，请控制在 2000 字以内", status=400)
                workflow = new_workflow(prompt=prompt, selection=selection)
                run_kind = "web-agent.ask"
                title = "理解分析需求"
            elif event_type == "update-selection":
                workflow = update_selection(previous_workflow, selection)
                prompt = str(previous_agent_ask.get("question") or previous_run.get("request", {}).get("prompt") or "")
                run_kind = "web-agent.match-update"
                title = "更新匹配对象"
            elif event_type == "confirm-match":
                workflow = update_selection(previous_workflow, selection)
                expected_digest = str(payload.get("selectionDigest") or "").strip()
                if not expected_digest:
                    expected_digest = str(workflow.get("selectionDigest") or "")
                workflow = confirm_match(workflow, expected_selection_digest=expected_digest)
                prompt = build_confirmation_prompt(
                    str(previous_agent_ask.get("question") or previous_run.get("request", {}).get("prompt") or ""),
                    previous_agent_ask,
                    selection,
                )
                run_kind = "web-agent.plan"
                title = "生成分析计划"
            elif event_type == "confirm-action":
                if request_role not in {"owner", "editor"}:
                    raise WebAgentRunError(
                        "WORKSPACE_ROLE_FORBIDDEN",
                        "查看者不能确认 WebAgent 操作",
                        status=403,
                    )
                action = payload.get("action") if isinstance(payload.get("action"), dict) else {}
                action_key = str(payload.get("actionKey") or "").strip()
                workflow = confirm_action(
                    previous_workflow,
                    expected_plan_digest=str(payload.get("planDigest") or "").strip(),
                    action_key=action_key,
                    action=action,
                )
                with open_connection() as connection:
                    workflow["confirmationHighWater"] = capture_web_agent_confirmation_high_water(
                        connection,
                        action,
                        action_key=action_key,
                        user_workspace_key=active_user_workspace_key(),
                        workspace_key=active_workspace_key(),
                        actor=request_actor,
                        role=request_role,
                    )
                prompt = str(previous_agent_ask.get("question") or previous_run.get("request", {}).get("prompt") or "")
                run_kind = "web-agent.action-confirmation"
                title = "确认执行操作"
            elif event_type == "action-result":
                action = payload.get("action") if isinstance(payload.get("action"), dict) else {}
                action_key = str(payload.get("actionKey") or "").strip()
                execution = payload.get("execution") if isinstance(payload.get("execution"), dict) else {}
                workflow = begin_verification(
                    previous_workflow,
                    action_key=action_key,
                    action=action,
                    # This event can only verify a previously audited mutation;
                    # it does not authorize a new business side effect.
                    allow_expired=True,
                )
                prompt = str(previous_agent_ask.get("question") or previous_run.get("request", {}).get("prompt") or "")
                run_kind = "web-agent.action-result"
                title = "验证操作结果"
            else:
                raise WebAgentWorkflowError("WORKFLOW_EVENT_INVALID", f"不支持的工作流事件：{event_type}")

            database_path = active_db_path().resolve()
            run_request = {
                "eventType": event_type,
                "prompt": prompt,
                "selection": selection,
                "keepSession": keep_session,
                "previousRunKey": previous_run.get("runKey") if previous_run else "",
                "actionKey": action_key,
                "action": action,
                "execution": execution,
                "workflowState": workflow,
            }
            operation_key = f"run_{uuid.uuid4().hex}"
            settings, context_receipt = load_web_agent_operation_context(
                ROOT,
                DB_PATH,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
            )
            scheduler = web_agent_scheduler(
                database_path,
                user_workspace_key,
                workspace_key,
                context_receipt=context_receipt,
            )
            operation, created = scheduler.submit(TaskSpec.create(
                operation_key=operation_key,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
                kind=run_kind,
                payload={
                    "_agentRun": {
                        "sessionKey": session_key,
                        "workflowKey": str(workflow["workflowKey"]),
                        "title": title,
                        "stage": str(workflow["stage"]),
                        "startMessage": "正在启动 AI 分析",
                    },
                    "request": run_request,
                },
                timeout_seconds=120,
                backend_policy="thread",
                persistence_policy="durable",
                request_id=request_id,
                idempotency_digest=idempotency_digest,
                context_digest=build_web_agent_operation_context_digest(
                    database_path,
                    settings=settings,
                    web_agent_context_receipt=context_receipt,
                ),
                actor=request_actor,
                role=request_role,
            ), dispatch=True)
            with open_connection() as connection:
                run = get_web_agent_run_record(
                    connection,
                    operation["operationKey"],
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=workspace_key,
                    actor=request_actor,
                    role=request_role,
                )
            if not run:
                raise WebAgentRunError("RUN_NOT_FOUND", "任务提交后未找到持久记录", status=500)

            stored_request = run.get("request") if isinstance(run.get("request"), dict) else {}
            stored_result = run.get("result") if isinstance(run.get("result"), dict) else {}
            response_workflow = (
                stored_result.get("workflowState")
                if isinstance(stored_result.get("workflowState"), dict)
                else stored_result.get("workflow")
                if isinstance(stored_result.get("workflow"), dict)
                else stored_request.get("workflowState")
                if isinstance(stored_request.get("workflowState"), dict)
                else workflow
            )
            response_session_key = str(run.get("sessionKey") or session_key)
            response_keep_session = bool(stored_request.get("keepSession"))
            self.send_json({
                "agentRun": run,
                "workflow": public_workflow(response_workflow),
                "session": {"sessionKey": response_session_key, "keep": response_keep_session},
                "created": created,
            }, status=202 if created else 200)
        except Exception as error:
            self.send_web_agent_error(error)

    def cancel_web_agent_run(self, run_key: str) -> None:
        try:
            initialize_web_agent_service(active_db_path())
            user_workspace_key = active_user_workspace_key()
            workspace_key = active_workspace_key()
            actor = self.request_actor()
            role = self.request_role()
            if role not in {"owner", "editor"}:
                raise WebAgentRunError(
                    "WORKSPACE_ROLE_FORBIDDEN",
                    "查看者不能取消 WebAgent 任务",
                    status=403,
                )
            with open_connection() as connection:
                current = get_web_agent_run_record(
                    connection,
                    run_key,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    actor=actor,
                    role=role,
                )
                if not current:
                    raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
            cancel_web_agent_operation(
                active_db_path().resolve(),
                user_workspace_key,
                workspace_key,
                run_key,
                actor=actor,
                role=role,
            )
            with open_connection() as connection:
                run = get_web_agent_run_record(
                    connection,
                    run_key,
                    user_workspace_key=user_workspace_key,
                    workspace_key=workspace_key,
                    actor=actor,
                    role=role,
                )
            if not run:
                raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
            self.send_json({"agentRun": run})
        except Exception as error:
            self.send_web_agent_error(error)

    def send_business_knowledge(self, query: dict[str, list[str]]) -> None:
        try:
            initialize_web_agent_service(active_db_path())
            kind = str((query.get("kind") or [""])[0]).strip()
            search = str((query.get("search") or [""])[0]).strip()
            include_archived = str((query.get("includeArchived") or ["false"])[0]).lower() == "true"
            with open_connection() as connection:
                entries = list_knowledge(connection, kind=kind, search=search, include_archived=include_archived)
            self.send_json({"businessKnowledge": entries})
        except Exception as error:
            self.send_web_agent_error(error)

    def create_business_knowledge(self) -> None:
        try:
            payload = dict(self.read_json_body())
            initialize_web_agent_service(active_db_path())
            knowledge_key = str(payload.get("knowledgeKey") or f"knowledge_{uuid.uuid4().hex}").strip()
            payload["knowledgeKey"] = knowledge_key
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="business-knowledge-create",
                object_type="business-knowledge",
                object_key=knowledge_key,
                action="create",
                details={
                    "kind": str(payload.get("kind") or "").strip(),
                    "name": str(payload.get("name") or "").strip(),
                },
            )
            with open_connection() as connection:
                outcome = run_audited_mutation(
                    connection,
                    audit_spec,
                    lambda target: create_knowledge(target, payload, actor=self.request_actor()),
                )
                entry = outcome.value or get_knowledge(connection, knowledge_key)
                if entry is None:
                    raise RuntimeError("业务知识幂等重放后无法恢复结果")
            self.send_json({
                "businessKnowledgeEntry": entry,
                "audit": outcome.receipt(),
            }, status=201)
        except Exception as error:
            self.send_web_agent_error(error)

    def update_business_knowledge(self, knowledge_key: str) -> None:
        try:
            payload = self.read_json_body()
            initialize_web_agent_service(active_db_path())
            action = str(payload.get("action") or "update")
            if action == "delete" and self.request_role() != "owner":
                self.send_json({"error": "只有所有者可以彻底删除业务知识", "code": "WORKSPACE_ROLE_FORBIDDEN"}, status=403)
                return
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix=f"business-knowledge-{action}",
                object_type="business-knowledge",
                object_key=knowledge_key,
                action=action,
                details={
                    "kind": str(payload.get("kind") or "").strip(),
                    "name": str(payload.get("name") or "").strip(),
                },
            )
            with open_connection() as connection:
                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    raw_version = payload.get("expectedVersion")
                    expected_version = int(raw_version) if raw_version is not None else None
                    if action == "delete":
                        return delete_knowledge(target, knowledge_key, expected_version=expected_version)
                    return update_knowledge(
                        target, knowledge_key, payload, actor=self.request_actor(), expected_version=expected_version,
                    )

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                entry = outcome.value
                if outcome.replayed and action != "delete":
                    entry = get_knowledge(connection, knowledge_key)
                if action != "delete" and entry is None:
                    raise RuntimeError("业务知识幂等重放后无法恢复结果")
            self.send_json({
                "businessKnowledgeEntry": None if action == "delete" else entry,
                "deleted": action == "delete",
                "audit": outcome.receipt(),
            })
        except Exception as error:
            self.send_web_agent_error(error)

    def preview_business_context(self) -> None:
        try:
            payload = self.read_json_body()
            initialize_web_agent_service(active_db_path())
            with open_connection() as connection:
                context = build_business_context(
                    connection,
                    prompt=str(payload.get("prompt") or ""),
                    table_keys=payload.get("tableKeys") or [],
                    fields=payload.get("fields") or [],
                    metric_keys=payload.get("metricKeys") or [],
                    relationship_keys=payload.get("relationshipKeys") or [],
                    dashboard_key=str(payload.get("dashboardKey") or ""),
                    character_budget=int(payload.get("characterBudget") or 6000),
                )
            self.send_json({"businessContext": context})
        except Exception as error:
            self.send_web_agent_error(error)

    def suggest_formula(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        prompt = str(payload.get("prompt") or "").strip()
        table_ref = str(payload.get("tableKey") or "").strip()
        scope = str(payload.get("scope") or "metric").strip().lower()
        if scope not in {"metric", "aggregate"}:
            self.send_json({"error": "公式建议暂只支持看板公式计算"}, status=400)
            return
        if not prompt:
            self.send_json({"error": "请输入公式需求"}, status=400)
            return
        if len(prompt) > 1200:
            self.send_json({"error": "公式需求过长，请控制在 1200 字以内"}, status=400)
            return
        try:
            with open_connection() as connection:
                table_key = self.resolve_query_table_key(connection, table_ref)
                suggestion = suggest_metric_formula(connection, prompt, table_key)
            self.send_json({"formulaSuggestion": suggestion})
        except (ValueError, FormulaError) as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"生成公式失败：{error}"}, status=500)

    def read_multipart_body(
        self,
        operation: OperationContext | None = None,
    ) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
        content_type = self.headers.get("Content-Type", "")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            return parse_multipart_stream(
                self.rfile,
                content_type,
                length,
                max_body_bytes=MAX_UPLOAD_BODY_BYTES,
                on_progress=(
                    lambda received, total: operation.progress(
                        "uploading",
                        min(4, round((received / max(1, total)) * 4)),
                        f"已接收 {received / 1024 / 1024:.1f} / {total / 1024 / 1024:.1f} MB",
                    )
                    if operation
                    else None
                ),
            )
        except TimeoutError as error:
            raise RequestBodyError("读取上传请求体超时", "REQUEST_BODY_TIMEOUT", status=408) from error
        except (TypeError, ValueError, MultipartStreamError) as error:
            raise ImportValidationError(str(error)) from error

    def resolve_query_table_key(self, connection: sqlite3.Connection, table_ref: str) -> str:
        text = str(table_ref or "").strip()
        if not text:
            raise ValueError("请选择数据源")
        if table_exists(connection, NAV_TABLE):
            row = connection.execute(
                f"""
                SELECT "数据表键"
                FROM {quote_identifier(NAV_TABLE)}
                WHERE "模块类型" = 'table'
                  AND ("数据表键" = ? OR "模块键" = ? OR "模块名称" = ?)
                LIMIT 1
                """,
                (text, text, text),
            ).fetchone()
            if row and row["数据表键"]:
                return str(row["数据表键"])
        if text.startswith("table_") and table_exists(connection, text):
            return text
        raise ValueError(f"数据源不存在或未在左侧导航登记：{text}")

    def trade_evidence(self, *, export: bool) -> None:
        op = None
        try:
            body = self.read_json_body()
            scope = active_user_workspace_key(), active_workspace_key()
            op = self.begin_request_operation("trade-evidence", RELATIONSHIP_QUERY_TIMEOUT_SECONDS)
            with QUERY_ADMISSION.slot(scope, op.check_canceled), open_connection(
                read_only=True, purpose="trade-evidence",
            ) as db, op.database_connection(db), db.read_snapshot():
                result = trade_actions.list_evidence(db, scope, body, op, export=export)
            op.succeed({"export": export}, "已核对清单")
            if not export:
                self.send_json(result)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.send_header("Content-Disposition", 'attachment; filename="missing-orders.xlsx"')
            self.send_header("Content-Length", str(len(result)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-BI-User-Workspace-Key", scope[0])
            self.send_header("X-BI-Workspace-Key", scope[1])
            self.end_headers()
            self.wfile.write(result)
        except OperationError as error:
            self.send_operation_error(error, op, status=error.http_status)
        except (TypeError, ValueError) as error:
            self.send_operation_error(error, op, status=400)
        except Exception as error:
            self.send_operation_error(error, op, status=500, prefix="未能读取核对清单：")

    def trade_adjustment(self, *, apply: bool) -> None:
        op = None
        try:
            body = self.read_json_body()
            action = trade_actions.validate(body, apply=apply)
            scope = active_user_workspace_key(), active_workspace_key()
            actor = self.request_actor(), self.request_role()
            op = self.begin_request_operation("trade-adjustment", IMPORT_TIMEOUT_SECONDS)
            with workspace_operation_lifecycle(ROOT, *scope), QUERY_ADMISSION.slot(scope, op.check_canceled):
                with open_import_control_connection(purpose="trade-adjustment") as db, op.database_connection(db):
                    trade_actions.check_scope(db, scope)
                    if not apply:
                        response = trade_actions.decide(db, ROOT, scope, actor, body, op)
                        db.rollback()
                    else:
                        spec = self.audit_event_spec(body, request_prefix="trade", object_type="trade-review",
                            object_key=scope[1], action=action,
                            details={"reviewDigest": equivalence_digest([body["selection"], body["intent"], body["token"]])})
                        if spec.request_key != body["requestKey"]:
                            raise ValueError("操作回执与本次确认不一致")
                        authorize_web_agent_execution_grant(db, spec, body)
                        outcome = run_audited_mutation(db, spec, lambda target:
                            trade_actions.decide(target, ROOT, scope, actor, body, op, apply=True))
                        db.commit()
                        response = dict(committed=True, replayed=outcome.replayed, audit=outcome.receipt())
                op.succeed({"committed": apply}, "核对依据已保存" if apply else "核对预演完成")
                if apply and action == "supplement" and not outcome.replayed:
                    try:
                        with open_import_control_connection() as cleanup:
                            cleanup_job_artifacts(cleanup, dict(userWorkspaceKey=scope[0], workspaceKey=scope[1],
                                uploadToken=body["intent"]["uploadToken"]), delete_upload=True, project_root=ROOT)
                    except Exception:
                        self.log_message("%s", "补录上传副本将由过期清理接管")
            self.send_json(response)
        except OperationError as error:
            self.send_operation_error(error, op, status=error.http_status)
        except (WebAgentExecutionGrantError, AuditRequestConflict) as error:
            if op:
                op.fail(error)
            self.send_audited_mutation_error(error, "")
        except (ValueError, TypeError, ImportValidationError) as error:
            self.send_operation_error(error, op, status=400)
        except Exception as error:
            self.send_operation_error(error, op, status=500, prefix="核对依据未能保存：")

    def reconcile_trade(self) -> None:
        op = None
        try:
            selection = self.read_json_body()
            scope = active_user_workspace_key(), active_workspace_key()
            op = self.begin_request_operation("trade-reconciliation", RELATIONSHIP_QUERY_TIMEOUT_SECONDS)
            with QUERY_ADMISSION.slot(scope, op.check_canceled), open_connection(
                read_only=True, purpose="trade-reconciliation",
            ) as db, op.database_connection(db), db.read_snapshot():
                if scope != (db.descriptor.user_workspace_key, db.descriptor.workspace_key):
                    raise ValueError("工作区已变更，请重新选择")
                report = trade_reconciliation.review(db, selection, op)
            op.check_canceled()
            receipt = op.succeed({"tables": 3}, "经营核对完成")
            self.send_json({"report": report, "operation": receipt})
        except OperationError as error:
            self.send_operation_error(error, op, status=error.http_status)
        except (TypeError, ValueError) as error:
            self.send_operation_error(error, op, status=400)
        except Exception as error:
            self.send_operation_error(error, op, status=500, prefix="经营核对失败：")

    def query_apparel_metrics(self) -> None:
        operation = None
        try:
            payload = self.read_json_body()
            keys = set(payload) if isinstance(payload, dict) else set()
            if keys == {"describe"} and payload["describe"] is True:
                self.send_json({"roles": [
                    {"key": key, "name": ROLE_LABELS[key], "fields": list(columns)}
                    for key, columns in REQUIRED_COLUMNS.items()
                ], "platformRoles": decision_review.ROLES})
                return
            checking_dates = keys == {"snapshotTable"}
            if "review" in keys:
                if keys - {"asOf", "reviewRevision", "rules"} != {"bindings", "review"}:
                    raise ValueError("请仅指定七表绑定、复盘模式和可选的回看日期、目标预警及方案版本")
                rules = payload.get("rules", {})
                apparel_tracking.validate_rules(rules)
                if "asOf" in keys and not isinstance(payload["asOf"], str):
                    raise ValueError("请提供 YYYY-MM-DD 格式的回看日期")
                if "reviewRevision" in keys:
                    revision = payload["reviewRevision"]
                    if not isinstance(revision, str) or not revision.strip():
                        raise ValueError("复盘方案版本无效，请重新读取方案")
            elif not checking_dates and keys != {"bindings", "start", "end"}:
                raise ValueError("请指定七表绑定和统计起止日期或复盘模式")
            operation = self.begin_request_operation("apparel-metrics", RELATIONSHIP_QUERY_TIMEOUT_SECONDS)
            scope = (active_user_workspace_key(), active_workspace_key())
            operation.progress("querying", 10, "正在读取库存快照日期" if checking_dates else "正在核对经营数据与期间覆盖")
            with QUERY_ADMISSION.slot(scope, operation.check_canceled), open_connection(
                read_only=True, purpose="apparel-metrics",
            ) as connection, operation.database_connection(connection), connection.read_snapshot():
                if checking_dates:
                    report = read_snapshot_dates(connection, payload["snapshotTable"])
                elif "review" in keys:
                    if "reviewRevision" in keys:
                        saved_plan = apparel_review_plan.validate_review_revision(connection, payload["bindings"], revision)
                        saved_rules = saved_plan.get("rules", {})
                        rules = payload.get("rules", saved_rules)
                    if decision_review.platform(payload["bindings"]):
                        if rules or "asOf" in keys:
                            raise ValueError("平台复盘不适用库存快照日或出库目标")
                        report = decision_review.build_platform(
                            connection, payload["bindings"], payload["review"], operation.check_canceled)
                    else:
                        report = build_apparel_review(
                            connection, payload["bindings"], payload["review"],
                            as_of=payload.get("asOf"), check_canceled=operation.check_canceled,
                            add_decision_brief=decision_review.apparel_brief,
                        )
                    if rules:
                        report["tracking"] = apparel_tracking.evaluate(report, rules)
                    use_saved = ("reviewRevision" in keys and "asOf" not in keys and rules == saved_rules
                                 and saved_plan["review"] == report["review"]["mode"])
                    report["followup"] = apparel_followup.describe(
                        connection, report, (self.request_actor(), self.request_role()), revision if use_saved else None,
                    )
                else:
                    report = build_apparel_metrics(connection, **payload)
            operation.check_canceled()
            if checking_dates:
                receipt = operation.succeed({"totalDays": report["totalDays"]}, "已读取库存快照日期")
                self.send_json({**report, "operation": receipt})
                return
            summary = {
                "analysisWindow": report["analysisWindow"], "rowCounts": report["rowCounts"],
                "diagnosticCount": len(report["diagnostics"]),
            }
            if "review" in keys:
                summary.update(review=report["review"], previousWindow=report["previous"]["analysisWindow"])
                summary["diagnosticCount"] += len(report["previous"]["diagnostics"])
            receipt = operation.succeed(summary, "经营分析完成")
            self.send_json({**report, "operation": receipt})
        except OperationError as error:
            self.send_operation_error(error, operation, status=error.http_status)
        except (TypeError, ValueError) as error:
            self.send_operation_error(error, operation, status=400)
        except Exception as error:
            self.send_operation_error(error, operation, status=500, prefix="经营分析失败：")

    def analyze_table_duplicates(self) -> None:
        operation: OperationContext | None = None
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        try:
            operation = self.begin_request_operation(
                "table-duplicate-analysis",
                TABLE_DUPLICATE_ANALYSIS_TIMEOUT_SECONDS,
                payload,
            )
            requested_fields = payload.get("fields")
            if not isinstance(requested_fields, list):
                raise ValueError("唯一键字段列表格式错误")
            table_ref = str(payload.get("tableKey") or payload.get("moduleKey") or "").strip()
            sample_limit = max(1, min(int(payload.get("sampleLimit", 30) or 30), 100))
            operation.progress("resolving", 5, "正在核对查重字段")
            with QUERY_ADMISSION.slot((active_user_workspace_key(), active_workspace_key()), operation.check_canceled), open_connection(read_only=True, purpose="table-duplicate-analysis") as connection:
                with operation.database_connection(connection):
                    table_key = self.resolve_query_table_key(connection, table_ref)
                    operation.progress("querying", 20, "正在扫描重复组合")
                    report = build_table_duplicate_report(
                        connection,
                        table_key,
                        requested_fields,
                        sample_limit=sample_limit,
                    )
            report["analyzedAt"] = datetime.now().isoformat(timespec="seconds")
            receipt = operation.succeed({
                "tableKey": report["tableKey"],
                "fieldCount": len(report["fields"]),
                "totalRows": report["totalRows"],
                "duplicateGroupCount": report["duplicateGroupCount"],
                "duplicateRowCount": report["duplicateRowCount"],
                "excessDuplicateRows": report["excessDuplicateRows"],
                "analyzedAt": report["analyzedAt"],
            }, "整表查重完成")
            self.send_json({**report, "operation": receipt})
        except (OperationCanceled, OperationTimedOut, OperationConflict, OperationNotFound) as error:
            self.send_operation_error(error, operation, status=error.http_status)
        except (TypeError, ValueError) as error:
            self.send_operation_error(error, operation, status=400)
        except Exception as error:
            self.send_operation_error(error, operation, status=500, prefix="整表查重失败：")

    def query_table(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        if "queries" not in payload:
            response, status = DashboardHandler.table_query_response(self, payload)
            _send_encoded_json(self, b"".join(response), status)
            return
        queries = payload["queries"]
        if (
            not isinstance(queries, list) or not 1 <= len(queries) <= 4
            or self.headers.get("X-BI-Operation-Key")
            or any(not isinstance(query, dict) or query.get("mode") != "aggregate"
                   or not isinstance(query.get("operationKey"), str) or not query["operationKey"].strip() for query in queries)
        ):
            self.send_json({"error": "批量查询需要 1 至 4 个聚合查询，且每项须有操作键"}, status=400)
            return
        responses: list[tuple[tuple[bytes, ...], int] | None] = [None] * len(queries)
        operations = []
        for index, query in enumerate(queries):
            try:
                # Register before waiting so cancellation and timeouts cover the whole batch.
                operation = self.begin_request_operation("table-query", TABLE_QUERY_TIMEOUT_SECONDS, query)
                operations.append((index, query, operation))
            except Exception as error:
                response, status = DashboardHandler.query_error_response(self, error, None, time.perf_counter())
                responses[index] = (_encode_response_json(response),), status
        try:
            if operations:
                with open_connection(read_only=True, purpose="table-query") as connection:
                    for index, query, operation in operations:
                        responses[index] = DashboardHandler.table_query_response(self, query, connection, operation)
        except Exception as error:
            for index, _, operation in operations:
                if responses[index] is None:
                    response, status = DashboardHandler.query_error_response(self, error, operation, time.perf_counter())
                    responses[index] = (_encode_response_json(response),), status
        parts = [b'{"queries":[']
        for index, entry in enumerate(responses):
            if index:
                parts.append(b",")
            if entry is None:
                parts.append(b"null")
                continue
            body, status = entry
            parts.extend((b'{"status":', str(status).encode("ascii"), b',"body":', *body, b"}"))
        parts.append(b"]}")
        _send_encoded_json(self, b"".join(parts))

    def table_query_response(
        self, payload: dict[str, Any], shared_connection=None, operation: OperationContext | None = None,
    ) -> tuple[tuple[bytes, ...], int]:
        started_at = time.perf_counter()
        table_key = ""
        query_shape: dict[str, Any] = {}
        admission = ExitStack()

        try:
            operation = operation or self.begin_request_operation("table-query", TABLE_QUERY_TIMEOUT_SECONDS, payload)
            payload = dict(payload)
            payload.pop("operationKey", None)
            query_shape = build_query_shape(payload)
            operation.progress("resolving", 5, "正在解析查询")
            # Serialize identical aggregate computations until their cache snapshot is
            # published. Every waiter keeps its own scope, cancellation and receipt.
            query_key = table_query_request_key(payload) if payload.get("mode") == "aggregate" else None
            scope = (active_user_workspace_key(), active_workspace_key())
            admission.enter_context(QUERY_ADMISSION.slot(
                scope, operation.check_canceled, key=query_key,
            ))
            table_ref = str(payload.get("tableKey") or payload.get("moduleKey") or payload.get("sourceKey") or "").strip()
            table_key = table_ref
            cache_key, result = None, None
            if query_key is not None:
                cache_key, result = TABLE_QUERY_CACHE.lookup(
                    scope, table_key, query_key, database_cache_fingerprint(),
                )
            cache_hit = result is not None
            if not cache_hit:
                with (nullcontext(shared_connection) if shared_connection is not None
                      else open_connection(read_only=True, purpose="table-query")) as connection:
                    with operation.database_connection(connection):
                        table_key = self.resolve_query_table_key(connection, table_ref)
                        operation.progress("querying", 20, "正在查询数据")
                        if query_key is not None:
                            cache_key, result = TABLE_QUERY_CACHE.lookup(
                                scope, table_key, query_key, database_cache_fingerprint(),
                            )
                        cache_hit = result is not None
                        if not cache_hit:
                            result = build_table_query(connection, table_key, payload)
            if cache_key is not None:
                result["cache"] = {"hit": cache_hit, "ttlSeconds": TABLE_QUERY_CACHE.ttl_seconds}
            query_receipt = build_query_receipt(
                request_id=operation.operation_key,
                duration_ms=(time.perf_counter() - started_at) * 1000,
                cache_hit=cache_hit,
                result=result,
                query_shape=query_shape,
            )
            query_json = _encode_response_json({**result, "queryReceipt": query_receipt})
            if cache_key is not None and not cache_hit:
                # Publish only an encodable result under the version/fingerprint used to compute it.
                # Concurrent mutations make that old key unreachable or remove it.
                TABLE_QUERY_CACHE.publish(cache_key, result)
            admission.close()
            receipt = operation.succeed(query_receipt, "查询完成")
        except Exception as error:
            response, status = DashboardHandler.query_error_response(self, error, operation, started_at, table_key, query_shape)
            return (_encode_response_json(response),), status
        finally:
            admission.close()
        write_system_event_safely(
            "table-query",
            "ok",
            started_at=started_at,
            object_type="table",
            object_key=table_key,
            details=query_receipt,
            renew_query=cache_key,
        )
        return _query_response_parts("tableQuery", query_json, receipt), 200

    def query_error_response(
        self,
        error: Exception,
        operation: OperationContext | None,
        started_at: float,
        object_key: str = "",
        query_shape: dict[str, Any] | None = None,
        *,
        query_kind: Literal["table", "relationship"] = "table",
    ) -> tuple[dict[str, Any], int]:
        canceled = isinstance(error, OperationCanceled)
        timed_out = isinstance(error, OperationTimedOut)
        if isinstance(error, OperationError):
            status = error.http_status
            event_status = "canceled" if canceled else "timed-out" if timed_out else "rejected"
        elif isinstance(error, ValueError):
            status = 400
            event_status = "rejected"
        else:
            status = 500
            event_status = "failed"

        query_receipt = build_query_receipt(
            request_id=operation.operation_key if operation else "",
            duration_ms=(time.perf_counter() - started_at) * 1000,
            cache_hit=False,
            result=None,
            query_shape=query_shape or {},
            canceled=canceled,
            timed_out=timed_out,
        )
        write_system_event_safely(
            f"{query_kind}-query",
            event_status,
            started_at=started_at,
            object_type=query_kind,
            object_key=object_key,
            details=query_receipt,
        )
        prefix = ""
        if event_status == "failed":
            prefix = "跨表查询失败：" if query_kind == "relationship" else "查询失败："
        return DashboardHandler.operation_error_payload(
            self, error, operation, prefix=prefix, result=query_receipt,
        ), status

    def preview_formula(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        scope = str(payload.get("scope") or "row").strip().lower()
        table_ref = str(payload.get("tableKey") or "").strip()
        formula_text = str(payload.get("formulaText") or "").strip()
        output_name = str(payload.get("name") or payload.get("metricName") or "公式预览").strip() or "公式预览"
        try:
            with open_connection() as connection, calculated_field_query_cache():
                table_key = self.resolve_query_table_key(connection, table_ref)
                columns = table_columns(connection, table_key)
                if not columns:
                    raise ValueError(f"数据表不存在：{table_key}")
                raw_fields = {column for column in columns if column != "id"}
                calc_fields = list_calculated_fields(connection, table_key, enabled_only=True)
                calc_names = {field["name"] for field in calc_fields}
                if scope == "row":
                    ast = parse_and_validate_formula(formula_text, mode="row", available_fields=raw_fields | calc_names)

                    def resolve_row_field(field: str) -> str:
                        if field in raw_fields:
                            return quote_identifier(field)
                        if field in calc_names:
                            return f"({calculated_field_expression(connection, table_key, field)})"
                        raise ValueError(f"字段不存在：{field}")

                    expression = ast_to_sql(ast, mode="row", resolve_field=resolve_row_field)
                    dependencies = ast_dependencies(ast)
                    select_parts = [
                        f"{quote_identifier(field)} AS {quote_identifier(field)}"
                        for field in dependencies
                        if field in raw_fields
                    ]
                    select_parts.append(f"{expression} AS {quote_identifier(output_name)}")
                    rows = connection.execute(
                        f"SELECT {', '.join(select_parts)} FROM {quote_identifier(table_key)} LIMIT 20"
                    ).fetchall()
                    self.send_json({
                        "formulaPreview": {
                            "scope": "row",
                            "tableKey": table_key,
                            "formulaText": formula_text,
                            "formulaAst": ast,
                            "dependencies": {"fields": dependencies},
                            "columns": [*dependencies, output_name],
                            "rows": [dict(row) for row in rows],
                        }
                    })
                    return
                if scope in {"metric", "aggregate"}:
                    expression, output_name, definition = custom_metric_formula_sql(
                        connection, table_key, formula_text, output_name,
                    )
                    filters = normalize_filters(analysis_field_names(connection, table_key, columns), payload.get("filters", []))
                    where, params = build_where_sql(filters, connection, table_key)
                    total_row = connection.execute(
                        f"SELECT {expression} AS {quote_identifier(output_name)} FROM {quote_identifier(table_key)}{where}", params,
                    ).fetchone()
                    group_field = str(payload.get("groupField") or "").strip()
                    group_rows: list[dict[str, Any]] = []
                    group_alias = ""
                    if group_field:
                        if group_field not in raw_fields and group_field not in calc_names:
                            raise ValueError(f"分组字段不存在：{group_field}")
                        group_alias = str(payload.get("groupAlias") or group_field).strip() or group_field
                        if duckdb_identifier_key(group_alias) == duckdb_identifier_key(output_name):
                            raise ValueError("分组字段和指标输出名称重复")
                        group_expression = group_value_sql(
                            quote_identifier(group_field) if group_field in raw_fields
                            else f"({calculated_field_expression(connection, table_key, group_field)})"
                        )
                        group_rows = [
                            row_to_dict(row)
                            for row in connection.execute(
                                f"""
                                SELECT {group_expression} AS {quote_identifier(group_alias)},
                                       {expression} AS {quote_identifier(output_name)}
                                FROM {quote_identifier(table_key)}{where}
                                GROUP BY {group_expression}
                                ORDER BY {quote_identifier(output_name)} DESC, {quote_identifier(group_alias)} ASC
                                LIMIT 20
                                """, params,
                            ).fetchall()
                        ]
                    self.send_json({
                        "formulaPreview": {
                            "scope": "metric",
                            "tableKey": table_key,
                            "formulaText": formula_text,
                            "formulaAst": definition["formulaAst"],
                            "dependencies": definition["dependencies"],
                            "filters": filters,
                            "columns": [output_name],
                            "rows": [dict(total_row)] if total_row else [],
                            "groupColumns": [group_alias, output_name] if group_alias else [],
                            "groupRows": group_rows,
                        }
                    })
                    return
                raise ValueError("公式预览范围只支持 row 或 metric")
        except (ValueError, FormulaError) as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"公式预览失败：{error}"}, status=500)

    def update_metric_formulas(self, table_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        action = str(payload.get("action") or "upsert").strip().lower()
        try:
            with open_connection() as connection:
                if not table_exists(connection, table_key):
                    self.send_json({"error": f"未找到数据表：{table_key}"}, status=404)
                    return
                ensure_ai_metadata_tables(connection)
                if action == "delete":
                    metric_key = str(payload.get("metricKey") or "").strip()
                    existing = read_metric(connection, metric_key, table_key, enabled_only=False)
                    if not existing:
                        self.send_json({"error": f"未找到指标：{metric_key}"}, status=404)
                        return
                    refs = metric_usage(connection, table_key, metric_key)
                    if refs:
                        self.send_json({"error": "指标正在被组件使用，不能删除", "references": refs}, status=400)
                        return
                    audit_action = "delete"
                    unit_validation = None
                else:
                    item = payload.get("metric") if isinstance(payload.get("metric"), dict) else payload
                    metric_name = str(item.get("name") or "").strip()
                    formula_text = str(item.get("formulaText") or "").strip()
                    metric_key = str(item.get("metricKey") or "").strip() or normalize_metric_formula_key(
                        metric_name,
                        table_key,
                        formula_text,
                    )
                    existing = read_metric(connection, metric_key, table_key, enabled_only=False)
                    if existing and str(existing.get("metricType") or "basic") != "formula":
                        self.send_json({"error": "普通指标不能在公式编辑器里改写"}, status=400)
                        return
                    enabled = item.get("enabled", True) is not False
                    if existing and not enabled:
                        refs = metric_usage(connection, table_key, metric_key)
                        if refs:
                            self.send_json({"error": "指标正在被组件使用，不能停用", "references": refs}, status=400)
                            return
                    metric_format = item.get("format") if isinstance(item.get("format"), dict) else {}
                    expected_unit = "ratio" if metric_format.get("type") == "percent" else "currency" if metric_format.get("type") == "currency" else None
                    unit_validation = require_formula_units(formula_text, expected_unit=expected_unit)
                    audit_action = "upsert"

                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix=f"metric-formula-{audit_action}",
                    object_type="metric-formula",
                    object_key=f"{table_key}:{metric_key}",
                    action=audit_action,
                    details={"tableKey": table_key, "metricKey": metric_key},
                    source="frontend",
                )

                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    if audit_action == "delete":
                        target.execute(
                            f"DELETE FROM {quote_identifier(METRIC_TABLE)} WHERE \"指标键\" = ? AND \"数据表键\" = ?",
                            (metric_key, table_key),
                        )
                        return {"metricKey": metric_key}
                    previous = existing or {}
                    filters = item.get("filters", previous.get("filters", []))
                    if not isinstance(filters, list):
                        raise ValueError("指标筛选条件必须是数组")
                    normalized = normalize_filters(analysis_field_names(target, table_key), filters)
                    build_where_sql(normalized, target, table_key)
                    return upsert_metric_formula_definition(
                        target,
                        metric_key=metric_key,
                        table_key=table_key,
                        name=metric_name,
                        formula_text=formula_text,
                        time_field=str(item.get("timeField", previous.get("timeField")) or "").strip(),
                        filters=filters,
                        fmt=metric_format,
                        description=str(item.get("description") or "").strip(),
                        source=str(item.get("source") or "manual"),
                        agent_managed=bool(item.get("agentManaged", False)),
                        enabled=enabled,
                        domain_enhancement_source=item.get("domainEnhancementSource"),
                    )

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                response = build_payload(connection)
                if audit_action == "delete":
                    response["deletedMetricFormula"] = metric_key
                else:
                    saved = outcome.value or read_metric(connection, metric_key, table_key, enabled_only=False)
                    if saved is None:
                        raise RuntimeError("指标公式幂等重放后无法恢复结果")
                    response["savedMetricFormula"] = saved
                    response["unitValidation"] = unit_validation
                response["audit"] = outcome.receipt()
                json.dumps(response, ensure_ascii=False)
                connection.commit()
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "保存指标公式失败：")
            return
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
            return
        except Exception as error:
            self.send_audited_mutation_error(error, "保存指标公式失败：")
            return
        refresh_committed_workspace_payload(response, action_label="指标公式", table_keys=(table_key,))
        self.send_json(response)

    def delete_import_job_log(self, job_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        if payload.get("action") != "delete":
            self.send_json({"error": "未知的导入任务操作"}, status=400)
            return

        try:
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="import-job-delete",
                object_type="import-job",
                object_key=job_key,
                action="delete",
                details={},
                source="frontend",
            )
            with open_connection() as connection:
                outcome = run_audited_mutation(
                    connection,
                    audit_spec,
                    lambda target: delete_import_job(target, job_key),
                )
                deleted_job = outcome.value or {
                    "jobKey": job_key,
                    "filename": "",
                    "tableKey": "",
                    "status": "",
                }
                dashboard_data = build_payload(connection)
                dashboard_data["deletedImportJob"] = deleted_job
                dashboard_data["audit"] = outcome.receipt()
                json.dumps(dashboard_data, ensure_ascii=False)
                connection.commit()
            refresh_committed_workspace_payload(dashboard_data, action_label="导入任务日志删除")
            self.send_json(dashboard_data)
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "删除导入任务日志失败：")
        except ImportValidationError as error:
            response = {"error": str(error)}
            response.update(error.details)
            self.send_json(response, status=404)
        except Exception as error:
            self.send_json({"error": f"删除导入任务日志失败：{error}"}, status=500)

    def update_navigation(self, module_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        action = str(payload.get("action", "update")).strip()
        timestamp = datetime.now().isoformat(timespec="seconds")
        try:
            request_key = self.audit_request_key(
                payload,
                "source-delete" if action == "delete" else "source-rename",
            )

            recovery_snapshot = None
            delete_preflight = None
            if action == "delete":
                # Close the read connection before copying the checkpointed DuckDB file.
                # The held lifecycle lock still covers the second read and mutation.
                with open_connection() as lookup_connection:
                    delete_preflight = read_navigation_module_identity(lookup_connection, module_key)
                    if delete_preflight is not None and (
                        delete_preflight["type"] != "table" or not delete_preflight["tableKey"]
                    ):
                        self.send_json({"error": "只能删除数据表模块"}, status=400)
                        return
                if delete_preflight is not None:
                    recovery_snapshot = self.automatic_workspace_snapshot(
                        reason="before-source-delete",
                        request_key=request_key,
                        label=f"删除数据源前 · {delete_preflight['name'] or delete_preflight['tableKey']}",
                    )

            with open_connection() as connection:
                existing = read_navigation_module_identity(connection, module_key)
                if existing is None:
                    replay = (
                        read_source_delete_audit_replay(
                            connection,
                            request_key=request_key,
                            user_workspace_key=active_user_workspace_key(),
                            workspace_key=active_workspace_key(),
                            actor=self.request_actor(),
                            role=self.request_role(),
                            source="frontend",
                            source_ref=module_key,
                        )
                        if action == "delete" and table_exists(connection, AUDIT_EVENT_TABLE)
                        else None
                    )
                    if replay is not None:
                        snapshot_request_key = derived_snapshot_request_key(request_key, "before-source-delete")
                        recovery_snapshot = find_ready_workspace_snapshot_for_request(
                            ROOT,
                            DB_PATH,
                            active_user_workspace_key(),
                            active_workspace_key(),
                            snapshot_request_key,
                            "before-source-delete",
                        )
                        if (
                            recovery_snapshot is None
                            or recovery_snapshot.get("snapshotKey") != replay["recoverySnapshotKey"]
                            or recovery_snapshot.get("manifestSha256") != replay["recoverySnapshotDigest"]
                        ):
                            raise WorkspaceSnapshotError("数据源删除回放缺少与已提交审计一致的可信恢复点")
                        response = build_payload(connection)
                        response["updatedModuleKey"] = module_key
                        response["navigationAction"] = "delete"
                        response["audit"] = public_audit_receipt(
                            event_key=replay["eventKey"],
                            request_key=request_key,
                            replayed=True,
                        )
                        response["recoverySnapshot"] = public_workspace_snapshot(recovery_snapshot)
                        response["committed"] = True
                        json.dumps(response, ensure_ascii=False)
                        table_key = replay["objectKey"]
                        connection.commit()
                        refresh_committed_workspace_payload(response, action_label="数据源删除", table_keys=(table_key,))
                        # Do not publish a successful replay while the DuckDB file
                        # is still held by this request thread.  A client can issue
                        # the next workspace operation as soon as it receives the
                        # response, which otherwise races the Windows file handle.
                        connection.close()
                        self.send_json(response)
                        return
                    self.send_json({"error": f"未找到模块：{module_key}"}, status=404)
                    return

                table_key = existing["tableKey"]
                audit_action = "delete" if action == "delete" else "rename"
                if action == "delete":
                    if existing["type"] != "table" or not table_key:
                        self.send_json({"error": "只能删除数据表模块"}, status=400)
                        return
                    if delete_preflight is None or recovery_snapshot is None:
                        raise WorkspaceSnapshotError("删除前未能绑定可信恢复点")
                    if existing != delete_preflight:
                        raise WorkspaceSnapshotError("恢复点创建后数据源身份发生变化，拒绝删除")
                    if recovery_snapshot.get("status") != "ready":
                        raise WorkspaceSnapshotError("删除前恢复点尚未进入可信 ready 状态")
                    name = ""
                else:
                    name = str(payload.get("name", "")).strip()
                    if not name:
                        self.send_json({"error": "模块名称不能为空"}, status=400)
                        return

                audit_spec = self.audit_event_spec(
                    {**payload, "requestKey": request_key},
                    request_prefix=f"source-{audit_action}",
                    object_type="source" if table_key else "navigation",
                    object_key=table_key or module_key,
                    action=audit_action,
                    details={
                        "moduleKey": module_key,
                        "tableKey": table_key,
                        "previousName": existing["name"],
                        "name": name,
                        **({
                            "recoverySnapshotKey": recovery_snapshot["snapshotKey"],
                            "recoverySnapshotDigest": recovery_snapshot["manifestSha256"],
                        } if recovery_snapshot else {}),
                    },
                    source="frontend",
                )

                def mutation(target: sqlite3.Connection) -> dict[str, str]:
                    if action == "delete":
                        delete_table_source(target, module_key, table_key, planned_dashboard_keys=None)
                    else:
                        target.execute(
                            f"""
                            UPDATE "{NAV_TABLE}"
                            SET "模块名称" = ?,
                                "更新时间" = ?
                            WHERE "模块键" = ?
                            """,
                            (name, timestamp, module_key),
                        )
                    return {"moduleKey": module_key, "tableKey": table_key}

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                response = build_payload(connection)
                response["updatedModuleKey"] = module_key
                response["navigationAction"] = action
                response["audit"] = outcome.receipt()
                response["committed"] = True
                if recovery_snapshot:
                    response["recoverySnapshot"] = public_workspace_snapshot(recovery_snapshot)
                json.dumps(response, ensure_ascii=False)
                connection.commit()
            refresh_committed_workspace_payload(
                response,
                action_label="数据源删除" if action == "delete" else "数据源重命名",
                table_keys=(table_key,) if action == "delete" else (),
            )
            self.send_json(response)
        except SourceLifecycleError as error:
            self.send_json(
                {"error": str(error), "code": error.code, **error.details},
                status=error.http_status,
            )
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "更新数据源失败：")
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except WorkspaceSnapshotError as error:
            self.send_json({
                "error": f"删除数据源前未能创建恢复点，删除未执行：{error}",
                "code": "WORKSPACE_SNAPSHOT_REQUIRED",
            }, status=409)
        except Exception as error:
            self.send_audited_mutation_error(error, "更新数据源失败：")

    def update_table_fields(self, table_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        fields = payload.get("fields")
        if not isinstance(fields, list):
            self.send_json({"error": "fields 必须是数组"}, status=400)
            return

        timestamp = datetime.now().isoformat(timespec="seconds")
        try:
            with open_connection() as connection:
                if not table_exists(connection, table_key):
                    self.send_json({"error": f"未找到数据表：{table_key}"}, status=404)
                    return
                columns = table_data_columns(connection, table_key)
                column_set = set(columns)
                normalized = []
                seen = set()
                for index, item in enumerate(fields):
                    if not isinstance(item, dict):
                        self.send_json({"error": "字段配置项必须是对象"}, status=400)
                        return
                    name = str(item.get("name", "")).strip()
                    if not name or name not in column_set or name in seen:
                        continue
                    seen.add(name)
                    label = str(item.get("label", "")).strip() or name
                    field_type = str(item.get("type", "")).strip() or "text"
                    try:
                        width = int(item.get("width") or 160)
                    except (TypeError, ValueError):
                        width = 160
                    width = min(520, max(80, width))
                    normalized.append(
                        (
                            table_key,
                            name,
                            label,
                            field_type,
                            1 if item.get("filterable") is not False else 0,
                            1 if item.get("sortable") is not False else 0,
                            1 if item.get("defaultVisible") is not False else 0,
                            width,
                            int(item.get("sort") or ((index + 1) * 10)),
                            timestamp,
                            timestamp,
                        )
                    )
                for index, column in enumerate(columns):
                    if column in seen:
                        continue
                    normalized.append((table_key, column, column, "text", 1, 1, 1, 160, (index + 1) * 10, timestamp, timestamp))

                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="table-fields-update",
                    object_type="source-fields",
                    object_key=table_key,
                    action="update",
                    details={"fieldCount": len(normalized)},
                    source="frontend",
                )

                def mutation(target: sqlite3.Connection) -> int:
                    return replace_table_field_configs(target, table_key, normalized)

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                response = build_payload(connection)
                response["updatedTableFields"] = table_key
                response["audit"] = outcome.receipt()
                json.dumps(response, ensure_ascii=False)
                connection.commit()
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "保存字段配置失败：")
            return
        except Exception as error:
            self.send_audited_mutation_error(error, "保存字段配置失败：")
            return
        refresh_committed_workspace_payload(response, action_label="字段配置", table_keys=(table_key,))
        self.send_json(response)

    def update_calculated_fields(self, table_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        action = str(payload.get("action") or "").strip().lower()
        if action in {"upsert", "delete"}:
            self.update_calculated_formula(table_key, payload, action)
            return

        fields = payload.get("fields")
        if not isinstance(fields, list):
            self.send_json({"error": "fields 必须是数组"}, status=400)
            return

        timestamp = datetime.now().isoformat(timespec="seconds")
        with open_connection() as connection:
            if not table_exists(connection, table_key):
                self.send_json({"error": f"未找到数据表：{table_key}"}, status=404)
                return
            ensure_calculated_field_table(connection)
            existing_rows = {
                item["fieldKey"]: item
                for item in list_calculated_fields(connection, table_key, enabled_only=False)
            }
            usage_by_name = calculated_field_usage_by_name(
                connection, table_key, (item["name"] for item in existing_rows.values()),
            )

            updates = []
            seen = set()
            for item in fields:
                if not isinstance(item, dict):
                    self.send_json({"error": "附加字段配置项必须是对象"}, status=400)
                    return
                field_key = str(item.get("fieldKey", "")).strip()
                if not field_key or field_key in seen:
                    continue
                seen.add(field_key)
                existing = existing_rows.get(field_key)
                if not existing:
                    self.send_json({"error": f"未找到附加字段：{field_key}"}, status=404)
                    return
                formula_type = str(existing.get("formulaType") or "")
                if formula_type not in VALID_FORMULA_TYPES:
                    self.send_json({"error": f"不支持的附加字段公式：{formula_type}"}, status=400)
                    return
                field_name = str(existing.get("name") or "")
                enabled = 1 if item.get("enabled") is not False else 0
                if not enabled and usage_by_name.get(field_name):
                    refs = "、".join(usage_by_name[field_name][:4])
                    more = len(usage_by_name[field_name]) - 4
                    suffix = f" 等 {len(usage_by_name[field_name])} 处" if more > 0 else ""
                    self.send_json({"error": f"附加字段“{field_name}”正在被使用：{refs}{suffix}，不能直接停用"}, status=400)
                    return
                label = str(item.get("label", "")).strip() or field_name
                if len(label) > 80:
                    self.send_json({"error": f"附加字段显示名过长：{field_name}"}, status=400)
                    return
                fmt = item.get("format") if isinstance(item.get("format"), dict) else existing.get("format", {})
                agent_managed = 1 if item.get("agentManaged", existing.get("agentManaged")) else 0
                provenance = resolve_domain_enhancement_source(
                    None,
                    existing.get("domainEnhancementSource"),
                    actor="manual",
                    timestamp=timestamp,
                )
                updates.append((
                    label,
                    json.dumps(fmt, ensure_ascii=False, separators=(",", ":")),
                    enabled,
                    agent_managed,
                    dump_domain_enhancement_source(provenance),
                    timestamp,
                    field_key,
                    table_key,
                ))

            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="calculated-fields-update",
                object_type="calculated-fields",
                object_key=table_key,
                action="update",
                details={"fieldCount": len(updates)},
                source="frontend",
            )

            def mutation(target: sqlite3.Connection) -> int:
                if updates:
                    target.executemany(
                        f"""
                        UPDATE {quote_identifier(CALCULATED_FIELD_TABLE)}
                        SET "显示名" = ?,
                            "格式JSON" = ?,
                            "启用" = ?,
                            "Agent可管理" = ?,
                            "领域增强来源JSON" = ?,
                            "更新时间" = ?
                        WHERE "字段键" = ? AND "数据表键" = ?
                        """,
                        updates,
                    )
                    invalidate_field_profiles(target)
                return len(updates)

            outcome = self.commit_audited_mutation(
                connection,
                audit_spec,
                mutation,
                error_prefix="保存附加字段配置失败：",
            )
            if outcome is None:
                return
            response = refresh_committed_workspace_payload(
                lambda: build_payload(connection), action_label="附加字段配置", table_keys=(table_key,),
            )
            response["updatedCalculatedFields"] = table_key
            response["audit"] = outcome.receipt()
        self.send_json(response)

    def update_calculated_formula(self, table_key: str, payload: dict[str, Any], action: str) -> None:
        try:
            with open_connection() as connection:
                if not table_exists(connection, table_key):
                    self.send_json({"error": f"未找到数据表：{table_key}"}, status=404)
                    return
                ensure_calculated_field_table(connection)
                if action == "delete":
                    field_key = str(payload.get("fieldKey") or "").strip()
                    existing = read_calculated_field(connection, table_key, field_key)
                    if not existing:
                        self.send_json({"error": f"未找到附加字段：{field_key}"}, status=404)
                        return
                    refs = calculated_field_usage(connection, table_key, str(existing.get("name") or ""))
                    if refs:
                        self.send_json({"error": "附加字段正在被使用，不能删除", "references": refs}, status=400)
                        return
                    audit_spec = self.audit_event_spec(
                        payload,
                        request_prefix="calculated-field-delete",
                        object_type="calculated-field",
                        object_key=f"{table_key}:{field_key}",
                        action="delete",
                        details={"tableKey": table_key, "fieldKey": field_key},
                        source="frontend",
                    )
                    def delete_mutation(target: sqlite3.Connection) -> int:
                        deleted = target.execute(
                            f"DELETE FROM {quote_identifier(CALCULATED_FIELD_TABLE)} WHERE \"字段键\" = ? AND \"数据表键\" = ?",
                            (field_key, table_key),
                        ).rowcount
                        invalidate_field_profiles(target)
                        return deleted

                    outcome = run_audited_mutation(connection, audit_spec, delete_mutation)
                    connection.commit()
                    response = refresh_committed_workspace_payload(
                        lambda: build_payload(connection), action_label="附加字段", table_keys=(table_key,),
                    )
                    response["deletedCalculatedField"] = field_key
                    response["audit"] = outcome.receipt()
                    self.send_json(response)
                    return

                item = payload.get("field") if isinstance(payload.get("field"), dict) else payload
                field_key = str(item.get("fieldKey") or "").strip()
                existing = read_calculated_field(connection, table_key, field_key)
                old_name = str(existing.get("name") or "") if existing else ""
                old_formula_type = str(existing.get("formulaType") or "") if existing else ""
                if old_formula_type and old_formula_type != "expression":
                    self.send_json({"error": "内置模板公式不能直接改写，请先复制为自定义公式"}, status=400)
                    return
                name = str(item.get("name") or old_name).strip()
                formula_text = str(item.get("formulaText") or "").strip()
                field_key = field_key or normalize_calculated_field_key(table_key, name, formula_text)
                field_format = item.get("format") if isinstance(item.get("format"), dict) else {}
                expected_unit = "ratio" if field_format.get("type") == "percent" else "currency" if field_format.get("type") == "currency" else None
                unit_validation = require_formula_units(formula_text, expected_unit=expected_unit)
                if existing and old_name and name != old_name:
                    refs = calculated_field_usage(connection, table_key, old_name)
                    if refs:
                        self.send_json({"error": "附加字段正在被使用，不能重命名", "references": refs}, status=400)
                        return
                enabled = item.get("enabled", True) is not False
                if not enabled:
                    refs = calculated_field_disable_references(connection, table_key, field_key)
                    if refs:
                        self.send_json({"error": "附加字段正在被使用，不能停用", "references": refs}, status=400)
                        return
                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="calculated-field-upsert",
                    object_type="calculated-field",
                    object_key=f"{table_key}:{field_key}",
                    action="upsert",
                    details={"tableKey": table_key, "fieldKey": field_key, "name": name},
                    source="frontend",
                )

                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    saved_field = upsert_expression_calculated_field(
                        target,
                        table_key,
                        field_key=field_key,
                        name=name,
                        label=str(item.get("label") or name).strip(),
                        formula_text=formula_text,
                        value_type=str(item.get("valueType") or "number"),
                        fmt=field_format,
                        source=str(item.get("createdBy") or "manual"),
                        agent_managed=bool(item.get("agentManaged", False)),
                        enabled=enabled,
                        domain_enhancement_source=item.get("domainEnhancementSource"),
                    )
                    invalidate_field_profiles(target)
                    return saved_field

                authorize_web_agent_execution_grant(connection, audit_spec, payload)
                outcome = run_audited_mutation(connection, audit_spec, mutation)
                saved = outcome.value or read_calculated_field(connection, table_key, field_key)
                if saved is None:
                    raise RuntimeError("附加字段幂等重放后无法恢复结果")
                connection.commit()
                response = refresh_committed_workspace_payload(
                    lambda: build_payload(connection), action_label="附加字段", table_keys=(table_key,),
                )
                response["savedCalculatedField"] = saved
                response["unitValidation"] = unit_validation
                response["audit"] = outcome.receipt()
                self.send_json(response)
        except WebAgentExecutionGrantError as error:
            self.send_audited_mutation_error(error, "保存附加字段失败：")
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "保存附加字段失败：")
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_audited_mutation_error(error, "保存附加字段失败：")

    def preview_talent_map_file(self) -> None:
        files: dict[str, dict[str, Any]] = {}
        try:
            fields, files = self.read_multipart_body()
            file_item = files.get("file")
            if file_item is None or not file_item.get("filename") or int(file_item.get("size") or 0) <= 0:
                raise ImportValidationError("请选择非空的 CSV 或 Excel 工作簿")
            field_mapping = decode_json_object_or_empty(str(fields.get("fieldMapping") or "{}"))
            with open_connection() as connection:
                response = preview_talent_map_import(
                    connection,
                    str(file_item["filename"]),
                    Path(str(file_item["path"])),
                    field_mapping,
                    active_user_workspace_key(),
                    active_workspace_key(),
                )
            self.send_json(response)
        except RequestBodyError as error:
            self.send_request_body_error(error)
        except TalentImportError as error:
            self.send_json({"error": str(error), "code": error.code, **error.details}, status=error.http_status)
        except ImportValidationError as error:
            self.send_json({"error": str(error), "code": "TALENT_IMPORT_INVALID", **error.details}, status=400)
        except Exception as error:
            self.send_json({"error": f"达人 Excel 预览失败：{error}"}, status=500)
        finally:
            cleanup_uploaded_files(files)

    def import_talent_map_file(self) -> None:
        files: dict[str, dict[str, Any]] = {}
        try:
            fields, files = self.read_multipart_body()
            file_item = files.get("file")
            if file_item is None or not file_item.get("filename") or int(file_item.get("size") or 0) <= 0:
                raise ImportValidationError("请选择非空的 CSV 或 Excel 工作簿")
            preview_token = str(fields.get("previewToken") or "").strip()
            if not preview_token:
                raise TalentImportError("缺少 previewToken，请先预览")
            field_mapping = decode_json_object_or_empty(str(fields.get("fieldMapping") or "{}"))
            request_key = self.audit_request_key(fields, "talent-map-import")
            with open_connection() as connection:
                response = apply_talent_map_import(
                    connection,
                    str(file_item["filename"]),
                    Path(str(file_item["path"])),
                    preview_token,
                    field_mapping,
                    str(fields.get("defaultDecision") or "keep"),
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                    actor=self.request_actor(),
                    role=self.request_role(),
                    request_key=request_key,
                )
            self.send_json(response)
        except RequestBodyError as error:
            self.send_request_body_error(error)
        except TalentImportError as error:
            self.send_json({"error": str(error), "code": error.code, **error.details}, status=error.http_status)
        except ImportValidationError as error:
            self.send_json({"error": str(error), "code": "TALENT_IMPORT_INVALID", **error.details}, status=400)
        except Exception as error:
            self.send_json({"error": f"达人 Excel 导入失败：{error}"}, status=500)
        finally:
            cleanup_uploaded_files(files)

    def cleanup_talent_source(self) -> None:
        if self.request_role() != "owner":
            self.send_json({"error": "只有所有者可以删除物理数据源", "code": "WORKSPACE_ROLE_FORBIDDEN"}, status=403)
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        module_key = str(payload.get("moduleKey") or "").strip()
        plan_digest = str(payload.get("planDigest") or "").strip()
        if not module_key or not plan_digest:
            self.send_json({"error": "缺少 moduleKey 或 planDigest", "code": "SOURCE_CLEANUP_PLAN_STALE"}, status=409)
            return
        connection: sqlite3.Connection | None = None
        try:
            request_key = self.audit_request_key(payload, "talent-source-cleanup")
            connection = open_connection()
            existing_cleanup = None
            if table_exists(connection, AUDIT_EVENT_TABLE):
                existing_cleanup = connection.execute(
                    f'SELECT 1 FROM {quote_identifier(AUDIT_EVENT_TABLE)} '
                    'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? '
                    'AND "请求幂等键" = ? AND "动作" = ? LIMIT 1',
                    (
                        active_user_workspace_key(),
                        active_workspace_key(),
                        request_key,
                        "talent-sync-cleanup",
                    ),
                ).fetchone()
            recovery_snapshot = None
            snapshot_request_key = derived_snapshot_request_key(request_key, "before-talent-source-cleanup")
            if existing_cleanup is None:
                cleanup_plan = build_source_cleanup_plan(connection, module_key)
                if cleanup_plan["planDigest"] != plan_digest:
                    raise SourceCleanupPlanStale(
                        "数据源依赖已变化，请重新确认删除影响",
                        {"deletePlan": cleanup_plan},
                    )
                if not cleanup_plan["allowed"]:
                    raise SourceCleanupBlocked(
                        "数据源仍有下游依赖，不能安全删除",
                        {"deletePlan": cleanup_plan},
                    )
                # The snapshot copies the DuckDB file after CHECKPOINT on its own connection.
                connection.close()
                connection = None
                recovery_snapshot = self.automatic_workspace_snapshot(
                    reason="before-talent-source-cleanup",
                    request_key=request_key,
                    label=f"清理达人来源表前 · {cleanup_plan['source']['name']}",
                )
                connection = open_connection()
            talent_map = load_talent_map_rows(connection)
            result = cleanup_source(
                connection,
                module_key,
                plan_digest,
                user_workspace_key=active_user_workspace_key(),
                workspace_key=active_workspace_key(),
                actor=self.request_actor(),
                role=self.request_role(),
                request_key=request_key,
                recovery_snapshot_key=str((recovery_snapshot or {}).get("snapshotKey") or ""),
                recovery_snapshot_digest=str((recovery_snapshot or {}).get("manifestSha256") or ""),
            )
            if recovery_snapshot is None:
                recovery_snapshot = find_ready_workspace_snapshot_for_request(
                    ROOT,
                    DB_PATH,
                    active_user_workspace_key(),
                    active_workspace_key(),
                    snapshot_request_key,
                    "before-talent-source-cleanup",
                )
                cleanup_receipt = (
                    result.get("sourceCleanup")
                    if isinstance(result.get("sourceCleanup"), dict)
                    else {}
                )
                if (
                    recovery_snapshot is None
                    or not cleanup_receipt.get("recoverySnapshotKey")
                    or not cleanup_receipt.get("recoverySnapshotDigest")
                    or recovery_snapshot.get("snapshotKey") != cleanup_receipt.get("recoverySnapshotKey")
                    or recovery_snapshot.get("manifestSha256") != cleanup_receipt.get("recoverySnapshotDigest")
                ):
                    raise WorkspaceSnapshotError(
                        "达人来源表清理回放缺少与已提交审计一致的可信恢复点"
                    )
            if recovery_snapshot is not None:
                result["recoverySnapshot"] = public_workspace_snapshot(recovery_snapshot)
        except SourceLifecycleError as error:
            self.send_json({"error": str(error), "code": error.code, **error.details}, status=error.http_status)
            return
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
            return
        except WorkspaceSnapshotError as error:
            self.send_json({
                "error": f"删除来源表前未能创建恢复点，清理未执行：{error}",
                "code": "WORKSPACE_SNAPSHOT_REQUIRED",
            }, status=409)
            return
        except Exception as error:
            self.send_json({"error": f"安全清理数据源失败：{error}"}, status=500)
            return
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
        result["talentMap"] = talent_map
        result["sourceCleanupCandidates"] = []
        try:
            invalidate_table_query_cache(str(result["deletedSource"].get("tableKey") or ""))
        except Exception:
            pass
        self.send_json(result)

    def update_talent_maps(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        rows = payload.get("talentMap", [])
        if not isinstance(rows, list):
            self.send_json({"error": "talentMap 必须是数组"}, status=400)
            return

        timestamp = datetime.now().isoformat(timespec="seconds")
        updates = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            talent_id = str(row.get("达人ID", "")).strip()
            if not talent_id:
                continue
            fields = normalize_talent_map_edit(row)
            if fields:
                updates.append((talent_id, fields))

        with open_connection() as connection:
            ensure_talent_map_sync_columns(connection)
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="talent-map-update-batch",
                object_type="talent-map",
                object_key="talent-map",
                action="update-batch",
                details={"rowCount": len(updates), "talentIds": [talent_id for talent_id, _ in updates]},
                source="frontend",
            )

            outcome = self.commit_audited_mutation(
                connection,
                audit_spec,
                lambda target: persist_talent_map_edits(target, updates, timestamp),
                error_prefix="保存达人映射失败：",
            )
            if outcome is None:
                return
            talent_map = load_talent_map_rows(connection)

        self.send_json({"talentMap": talent_map, "audit": outcome.receipt()})

    def sync_douyin_talent_map(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        has_talent_ids = "talentIds" in payload
        raw_ids = payload.get("talentIds", [])
        if raw_ids is None:
            raw_ids = []
        if not isinstance(raw_ids, list):
            self.send_json({"error": "talentIds 必须是数组"}, status=400)
            return
        requested_ids = [str(item).strip() for item in raw_ids if str(item).strip()]
        requested_ids = list(dict.fromkeys(requested_ids))

        with open_connection() as connection:
            ensure_talent_map_sync_columns(connection)
            if has_talent_ids and not requested_ids:
                target_rows = []
            elif requested_ids:
                placeholders = ",".join("?" for _ in requested_ids)
                target_rows = connection.execute(
                    f"""
                    SELECT "达人ID", "达人昵称"
                    FROM {quote_identifier(TALENT_MAP_TABLE)}
                    WHERE "达人ID" IN ({placeholders})
                    ORDER BY "更新时间" DESC, "达人ID"
                    """,
                    requested_ids,
                ).fetchall()
            else:
                target_rows = connection.execute(
                    f"""
                    SELECT "达人ID", "达人昵称"
                    FROM {quote_identifier(TALENT_MAP_TABLE)}
                    ORDER BY "更新时间" DESC, "达人ID"
                    LIMIT 200
                    """
                ).fetchall()

            timestamp = datetime.now().isoformat(timespec="seconds")
            results = []
            conflicts: list[dict[str, Any]] = []
            filled_blank_count = 0
            success_count = 0
            skipped_count = 0
            blocked_count = 0
            target_items = [
                {
                    "达人ID": str(row["达人ID"] or "").strip(),
                }
                for row in target_rows
                if str(row["达人ID"] or "").strip()
            ]
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="talent-douyin-sync",
                object_type="talent-map",
                object_key=TALENT_MAP_TABLE,
                action="sync-douyin",
                details={
                    "requestedCount": len(target_items),
                    "selectionMode": "selected" if has_talent_ids else "recent",
                },
                source="frontend",
            )
            sync_results: dict[str, dict[str, str]] = {}
            for index, item in enumerate(target_items):
                talent_id = item["达人ID"]
                if index > 0:
                    time.sleep(DOUYIN_SYNC_DELAY_SECONDS)
                try:
                    sync_results[talent_id] = fetch_douyin_nickname(talent_id)
                except Exception as exc:
                    sync_results[talent_id] = {
                        "status": "failed",
                        "nickname": "",
                        "sourceUrl": "",
                        "message": str(exc),
                    }
                if sync_results[talent_id].get("status") == "blocked":
                    for remaining in target_items[index + 1:]:
                        sync_results[remaining["达人ID"]] = {
                            "status": "blocked",
                            "nickname": "",
                            "sourceUrl": "",
                            "message": "已暂停：抖音要求图形安全验证，未继续请求后续达人ID",
                        }
                    break

            def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                nonlocal success_count, filled_blank_count, skipped_count, blocked_count
                for item in target_items:
                    talent_id = item["达人ID"]
                    sync_result = sync_results.get(talent_id, {
                        "status": "failed",
                        "nickname": "",
                        "sourceUrl": "",
                        "message": "同步任务未返回结果",
                    })
                    douyin_nickname = sync_result["nickname"].strip()
                    status = str(sync_result.get("status") or "")
                    if douyin_nickname:
                        status = status or "success"
                    elif status not in {"skipped", "blocked"}:
                        status = "failed"
                    message = sync_result.get("message", "")
                    if douyin_nickname:
                        success_count += 1
                        current_row = target.execute(
                            f'SELECT "达人昵称" FROM {quote_identifier(TALENT_MAP_TABLE)} WHERE "达人ID" = ?',
                            (talent_id,),
                        ).fetchone()
                        current_nickname = "" if not current_row else str(current_row["达人昵称"] or "").strip()
                        if current_nickname:
                            if current_nickname != douyin_nickname:
                                conflicts.append({
                                    "talentId": talent_id,
                                    "field": "达人昵称",
                                    "existingValue": current_nickname,
                                    "incomingValue": douyin_nickname,
                                    "source": "douyin",
                                    "sourceTableKey": "",
                                    "sourceTableName": "抖音在线同步",
                                    "sourceField": "抖音昵称",
                                    "sourceTime": timestamp,
                                })
                            target.execute(
                                f"""
                                UPDATE {quote_identifier(TALENT_MAP_TABLE)}
                                SET "抖音昵称" = ?,
                                    "抖音同步状态" = ?,
                                    "抖音同步时间" = ?,
                                    "更新时间" = ?
                                WHERE "达人ID" = ?
                                """,
                                (douyin_nickname, "success", timestamp, timestamp, talent_id),
                            )
                        else:
                            cursor = target.execute(
                                f"""
                                UPDATE {quote_identifier(TALENT_MAP_TABLE)}
                                SET "抖音昵称" = ?,
                                    "抖音同步状态" = ?,
                                    "抖音同步时间" = ?,
                                    "达人昵称" = ?,
                                    "更新时间" = ?
                                WHERE "达人ID" = ?
                                  AND TRIM(COALESCE("达人昵称", '')) = ''
                                """,
                                (douyin_nickname, "success", timestamp, douyin_nickname, timestamp, talent_id),
                            )
                            if cursor.rowcount:
                                filled_blank_count += 1
                            else:
                                latest_row = target.execute(
                                    f'SELECT "达人昵称" FROM {quote_identifier(TALENT_MAP_TABLE)} WHERE "达人ID" = ?',
                                    (talent_id,),
                                ).fetchone()
                                latest_nickname = "" if not latest_row else str(latest_row["达人昵称"] or "").strip()
                                target.execute(
                                    f"""
                                    UPDATE {quote_identifier(TALENT_MAP_TABLE)}
                                    SET "抖音昵称" = ?,
                                        "抖音同步状态" = ?,
                                        "抖音同步时间" = ?,
                                        "更新时间" = ?
                                    WHERE "达人ID" = ?
                                    """,
                                    (douyin_nickname, "success", timestamp, timestamp, talent_id),
                                )
                                if latest_nickname and latest_nickname != douyin_nickname:
                                    conflicts.append({
                                        "talentId": talent_id,
                                        "field": "达人昵称",
                                        "existingValue": latest_nickname,
                                        "incomingValue": douyin_nickname,
                                        "source": "douyin",
                                        "sourceTableKey": "",
                                        "sourceTableName": "抖音在线同步",
                                        "sourceField": "抖音昵称",
                                        "sourceTime": timestamp,
                                    })
                    else:
                        target.execute(
                            f"""
                            UPDATE {quote_identifier(TALENT_MAP_TABLE)}
                            SET "抖音同步状态" = ?,
                                "抖音同步时间" = ?,
                                "更新时间" = ?
                            WHERE "达人ID" = ?
                            """,
                            (message or "failed", timestamp, timestamp, talent_id),
                        )
                        if status == "skipped":
                            skipped_count += 1
                        if status == "blocked":
                            blocked_count += 1
                    results.append({
                        "达人ID": talent_id,
                        "抖音昵称": douyin_nickname,
                        "status": status,
                        "message": message,
                    })
                return {"processed": len(results), "conflicts": len(conflicts)}

            outcome = self.commit_audited_mutation(
                connection,
                audit_spec,
                mutation,
                error_prefix="同步抖音达人昵称失败：",
            )
            if outcome is None:
                return

        with open_connection() as connection:
            talent_map = load_talent_map_rows(connection)

        conflict_state = register_talent_sync_conflicts(conflicts)
        self.send_json({
            "talentMap": talent_map,
            "syncSummary": {
                "requested": len(target_rows),
                "processed": len(results),
                "success": success_count,
                "filledBlankNicknames": filled_blank_count,
                "conflicts": len(conflicts),
                "skipped": skipped_count,
                "blocked": blocked_count,
                "failed": len(results) - success_count - skipped_count - blocked_count,
                "mode": "sequential",
                "delaySeconds": DOUYIN_SYNC_DELAY_SECONDS,
                "failureReasons": dict(Counter(
                    result.get("message") or "failed"
                    for result in results
                    if result.get("status") not in {"success", "skipped", "blocked"}
                )),
                "blockedReasons": dict(Counter(
                    result.get("message") or "blocked"
                    for result in results
                    if result.get("status") == "blocked"
                )),
            },
            "results": results,
            "conflicts": conflicts,
            "audit": outcome.receipt(),
            **conflict_state,
        })

    def sync_table_talent_map(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        timestamp = datetime.now().isoformat(timespec="seconds")

        class TalentSyncSourcesMissing(ValueError):
            pass

        try:
            request_key = self.audit_request_key(payload, "talent-map-sync-table")
            job_key = "talent_sync_" + hashlib.sha256(
                f"{active_user_workspace_key()}|{active_workspace_key()}|{request_key}".encode("utf-8")
            ).hexdigest()[:16]
            with open_connection() as connection:
                ensure_talent_map_sync_columns(connection)
                payload_digest = sha256_compact_sorted_json(payload)
                audit_spec = self.audit_event_spec(
                    {**payload, "requestKey": request_key},
                    request_prefix="talent-map-sync-table",
                    object_type="talent-map",
                    object_key=TALENT_MAP_TABLE,
                    action="sync-table",
                    details={"jobKey": job_key, "payloadDigest": payload_digest},
                    source="frontend",
                )

                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    sources = find_talent_sources_for_sync(target)
                    if not sources:
                        raise TalentSyncSourcesMissing
                    cleanup_sources = [str(source.get("tableKey") or "") for source in sources if source.get("tableKey")]
                    before_rows = len(load_talent_map_rows(target))
                    next_response = sync_talent_sources(target, sources, timestamp)
                    cleanup_candidates = build_source_cleanup_candidates(target, cleanup_sources)
                    conflicts = next_response.get("conflicts") or []
                    next_registration = prepare_talent_sync_conflict_registration(conflicts, cleanup_candidates)
                    publish_talent_sync_conflict_registration(next_registration, connection=target)
                    next_response.update(next_registration["response"])
                    next_response["sourceCleanupCandidates"] = [] if conflicts else cleanup_candidates
                    cleanup_snapshots = list((next_registration.get("pending") or {}).get("sourceCleanupSnapshots") or [])
                    summary = next_response.get("syncSummary") or {}
                    filled_video_accounts = int(summary.get("filledBlankVideoAccounts") or 0)
                    next_response["syncReceipt"] = record_talent_operation(
                        target,
                        job_key=job_key,
                        job_type=TALENT_TABLE_SYNC_JOB_TYPE,
                        action="sync-table",
                        imported_rows=int(summary.get("scannedRows") or 0),
                        inserted_rows=int(summary.get("insertedTalentIds") or 0),
                        updated_rows=int(summary.get("filledBlankNicknames") or 0) + filled_video_accounts,
                        overwritten_rows=0,
                        skipped_rows=len(conflicts),
                        before_rows=before_rows,
                        after_rows=len(next_response.get("talentMap") or []),
                        conflict_rule="preserve-existing",
                        details={
                            "conflictCount": len(conflicts),
                            "conflictItems": conflicts,
                            "conflictToken": str(next_registration["response"].get("conflictToken") or ""),
                            "sourceCleanupSnapshots": cleanup_snapshots,
                            "sourceTableKeys": cleanup_sources,
                            TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL: filled_video_accounts,
                        },
                    )
                    return {"response": next_response}

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                if outcome.value is None:
                    receipt, filled_video_accounts = load_talent_operation_receipt(connection, job_key)
                    response = {
                        "talentMap": load_talent_map_rows(connection),
                        "syncSummary": {
                            "scannedRows": receipt["importedRows"],
                            "insertedTalentIds": receipt["insertedRows"],
                            "filledBlankNicknames": receipt["updatedRows"] - filled_video_accounts,
                            "filledBlankVideoAccounts": filled_video_accounts,
                            "conflicts": receipt["conflicts"],
                        },
                        "results": [],
                        "conflicts": receipt["conflictItems"],
                        "requiresConflictResolution": bool(receipt["conflictItems"]),
                        "conflictToken": receipt["conflictToken"],
                        "sourceCleanupCandidates": [] if receipt["conflictItems"] else build_source_cleanup_candidates(connection, receipt["sourceTableKeys"]),
                        "syncReceipt": receipt,
                    }
                else:
                    response = outcome.value["response"]
                response["audit"] = outcome.receipt()
                connection.commit()
        except TalentSyncSourcesMissing:
            self.send_json({"error": "请先在关联建模中配置至少一条达人映射关系"}, status=400)
            return
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "达人表同步失败：")
            return
        except Exception:
            self.send_json({
                "error": "达人表同步未提交，请重试",
                "code": "TALENT_SYNC_TRANSACTION_FAILED",
            }, status=500)
            return
        self.send_json(response)

    def resolve_talent_sync_conflicts(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        token = str(payload.get("conflictToken") or "").strip()
        decision = str(payload.get("decision") or "").strip().lower()
        if not token or decision not in {"keep", "overwrite"}:
            self.send_json({"error": "请选择保留已有或覆盖已有"}, status=400)
            return
        timestamp = datetime.now().isoformat(timespec="seconds")
        stale: list[dict[str, Any]] = []
        response: dict[str, Any] = {}

        class TalentConflictStale(RuntimeError):
            pass

        try:
            explicit_request_key = any(
                str(getattr(self, "headers", {}).get(header) or "").strip()
                for header in ("X-BI-Request-Key", "Idempotency-Key", "X-BI-Operation-Key")
            ) or any(
                str(payload.get(field) or "").strip()
                for field in ("requestKey", "requestId", "operationKey", "actionLogKey")
            )
            audit_payload = dict(payload)
            if not explicit_request_key:
                audit_payload["requestKey"] = token
            request_key = self.audit_request_key(audit_payload, "talent-map-resolve-conflicts")
            job_key = "talent_resolution_" + hashlib.sha256(
                f"{active_user_workspace_key()}|{active_workspace_key()}|{request_key}".encode("utf-8")
            ).hexdigest()[:16]
            payload_digest = sha256_compact_sorted_json(payload)
            audit_spec = self.audit_event_spec(
                {**audit_payload, "requestKey": request_key},
                request_prefix="talent-map-resolve-conflicts",
                object_type="talent-map",
                object_key=TALENT_MAP_TABLE,
                action="resolve-conflicts",
                details={"jobKey": job_key, "payloadDigest": payload_digest, "decision": decision},
                source="frontend",
            )
            with open_connection() as connection:
                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    nonlocal stale
                    conflict_state = reserve_talent_sync_conflict_state(token, connection=target)
                    conflicts = conflict_state["conflicts"]
                    ensure_talent_map_sync_columns(target)
                    before_rows = len(load_talent_map_rows(target))
                    overwritten_count = 0
                    if decision == "overwrite":
                        for conflict in conflicts:
                            talent_id = str(conflict.get("talentId") or "").strip()
                            field = str(conflict.get("field") or "").strip()
                            if not talent_id or field not in {"达人昵称", "视频账号"}:
                                stale.append({**conflict, "stalePart": "target"})
                                continue
                            row = target.execute(
                                f"SELECT {quote_identifier(field)} AS current_value FROM {quote_identifier(TALENT_MAP_TABLE)} WHERE \"达人ID\" = ?",
                                (talent_id,),
                            ).fetchone()
                            current_value = "" if not row or row["current_value"] is None else str(row["current_value"]).strip()
                            if current_value != str(conflict.get("existingValue") or "").strip():
                                stale.append({**conflict, "stalePart": "target", "currentValue": current_value})
                                continue
                            try:
                                source_value, source_time = load_talent_conflict_source_snapshot(target, conflict)
                            except ValueError as error:
                                stale.append({**conflict, "stalePart": "source", "sourceError": str(error)})
                                continue
                            expected_source_value = str(conflict.get("incomingValue") or "").strip()
                            expected_source_time = str(conflict.get("sourceTime") or "").strip()
                            time_must_match = str(conflict.get("source") or "") == "douyin" or bool(conflict.get("sourceTimeField"))
                            if source_value != expected_source_value or (time_must_match and source_time != expected_source_time):
                                stale.append({
                                    **conflict,
                                    "stalePart": "source",
                                    "currentSourceValue": source_value,
                                    "currentSourceTime": source_time,
                                })
                        if stale:
                            raise TalentConflictStale()
                        for conflict in conflicts:
                            field = str(conflict["field"])
                            expected_value = str(conflict.get("existingValue") or "").strip()
                            cursor = target.execute(
                                f"""
                                UPDATE {quote_identifier(TALENT_MAP_TABLE)}
                                SET {quote_identifier(field)} = ?, "更新时间" = ?
                                WHERE "达人ID" = ?
                                  AND TRIM(COALESCE({quote_identifier(field)}, '')) = ?
                                """,
                                (
                                    str(conflict.get("incomingValue") or "").strip(),
                                    timestamp,
                                    str(conflict["talentId"]),
                                    expected_value,
                                ),
                            )
                            if cursor.rowcount != 1:
                                stale.append({**conflict, "stalePart": "target"})
                                break
                            overwritten_count += 1
                        if stale:
                            raise TalentConflictStale()
                    talent_map = load_talent_map_rows(target)
                    cleanup_candidates = refresh_talent_cleanup_candidates(
                        target,
                        conflict_state.get("sourceCleanupSnapshots") or [],
                    )
                    resolution_receipt = record_talent_operation(
                        target,
                        job_key=job_key,
                        job_type="talent-map-conflict-resolution",
                        action="resolve-conflicts",
                        imported_rows=len(conflicts),
                        inserted_rows=0,
                        updated_rows=0,
                        overwritten_rows=overwritten_count,
                        skipped_rows=len(conflicts) if decision == "keep" else 0,
                        before_rows=before_rows,
                        after_rows=len(talent_map),
                        conflict_rule=decision,
                        details={"conflicts": len(conflicts), "decision": decision},
                    )
                    consume_talent_sync_conflict_state(token, connection=target)
                    return {
                        "talentMap": talent_map,
                        "resolution": {
                            "decision": decision,
                            "conflictCount": len(conflicts),
                            "overwrittenCount": overwritten_count,
                        },
                        "resolutionReceipt": resolution_receipt,
                        "sourceCleanupCandidates": cleanup_candidates,
                    }

                outcome = run_audited_mutation(connection, audit_spec, mutation)
                if outcome.value is None:
                    receipt, _ = load_talent_operation_receipt(connection, job_key)
                    response = {
                        "talentMap": load_talent_map_rows(connection),
                        "resolution": {
                            "decision": decision,
                            "conflictCount": receipt["conflicts"],
                            "overwrittenCount": receipt["overwrittenRows"],
                        },
                        "resolutionReceipt": receipt,
                        "sourceCleanupCandidates": [],
                    }
                else:
                    response = outcome.value
                response["audit"] = outcome.receipt()
                connection.commit()
        except TalentConflictStale:
            consume_talent_sync_conflict_state(token)
            with open_connection() as connection:
                stale_talent_map = load_talent_map_rows(connection)
            self.send_json({
                "error": "达人映射或同步来源已发生变化，请重新同步后再确认覆盖",
                "code": "TALENT_SYNC_CONFLICT_STALE",
                "staleConflicts": stale,
                "talentMap": stale_talent_map,
            }, status=409)
            return
        except PermissionError as error:
            release_talent_sync_conflict_state(token)
            self.send_json({"error": str(error), "code": "TALENT_SYNC_CONFLICT_SCOPE"}, status=409)
            return
        except AuditRequestConflict as error:
            release_talent_sync_conflict_state(token)
            self.send_audited_mutation_error(error, "达人冲突处理失败：")
            return
        except ValueError as error:
            release_talent_sync_conflict_state(token)
            self.send_json({"error": str(error), "code": "TALENT_SYNC_CONFLICT_EXPIRED"}, status=409)
            return
        except Exception:
            release_talent_sync_conflict_state(token)
            self.send_json({
                "error": "达人冲突处理未提交，请重试",
                "code": "TALENT_SYNC_RESOLUTION_FAILED",
            }, status=500)
            return
        consume_talent_sync_conflict_state(token)
        self.send_json(response)

    def create_table_view(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        module_key = str(payload.get("moduleKey", "")).strip()
        table_key = str(payload.get("tableKey", "")).strip()
        name = str(payload.get("name", "")).strip()
        tag_name = str(payload.get("tagName", "")).strip()
        config = payload.get("config", {})
        created_by = normalize_asset_origin(payload.get("createdBy") or payload.get("origin") or "manual")
        agent_managed = 1 if bool(payload.get("agentManaged")) or created_by == "agent" else 0
        if not module_key or not table_key or not name:
            self.send_json({"error": "模块、数据表和视图名称不能为空"}, status=400)
            return
        if not isinstance(config, dict):
            self.send_json({"error": "配置必须是对象"}, status=400)
            return

        timestamp = datetime.now().isoformat(timespec="seconds")
        request_key = self.audit_request_key(payload, "table-view-create")
        audit_payload = {**payload, "requestKey": request_key}
        key_digest = hashlib.sha256(
            f"{active_user_workspace_key()}|{active_workspace_key()}|{request_key}".encode("utf-8")
        ).hexdigest()[:10]
        view_key = f"{module_key}-{key_digest}"
        config_text = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
        provenance = resolve_domain_enhancement_source(
            payload.get("domainEnhancementSource"),
            actor=created_by,
            timestamp=timestamp,
        )

        with open_connection() as connection:
            ensure_asset_metadata_columns(connection)
            sort = next_table_view_sort(connection, module_key)
            audit_spec = self.audit_event_spec(
                audit_payload,
                request_prefix="table-view-create",
                object_type="table-view",
                object_key=view_key,
                action="create",
                details={"moduleKey": module_key, "tableKey": table_key, "name": name},
                source="frontend",
            )

            def mutation(target: sqlite3.Connection) -> str:
                validate_view_source(target, payload, module_key, table_key)
                insert_table_view(
                    target,
                    view_key,
                    module_key=module_key,
                    name=name,
                    tag_name=tag_name,
                    table_key=table_key,
                    config_json=config_text,
                    sort=sort,
                    created_by=created_by,
                    agent_managed=agent_managed,
                    timestamp=timestamp,
                    provenance_json=dump_domain_enhancement_source(provenance),
                )
                return view_key

            outcome = self.commit_audited_mutation(
                connection,
                audit_spec,
                mutation,
                error_prefix="新建视图失败：",
                mutation_payload=audit_payload,
            )
            if outcome is None:
                return
            response = build_payload(connection)
            refresh_committed_workspace_payload(response, action_label="视图创建")
            response["createdViewKey"] = view_key
            response["audit"] = outcome.receipt()

        self.send_json(response)

    def update_table_view(self, view_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        if not isinstance(payload, dict):
            self.send_json({"error": "视图配置必须是对象"}, status=400)
            return

        def missing_view():
            if "expectedViewRevision" in payload:
                self.send_audited_mutation_error(ViewEditConflict(), "")
            else:
                self.send_json({"error": f"未找到视图：{view_key}"}, status=404)

        def mutate_view(target, action, *args, **kwargs):
            validate_view_edit(target, payload, view_key)
            return action(target, view_key, *args, **kwargs)

        timestamp = datetime.now().isoformat(timespec="seconds")
        if str(payload.get("action", "")).strip() == "delete":
            with open_connection() as connection:
                existing = read_table_view_module_row(connection, view_key)
                if not existing:
                    missing_view()
                    return
                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="table-view-delete",
                    object_type="table-view",
                    object_key=view_key,
                    action="delete",
                    details={"moduleKey": str(existing["模块键"] or "")},
                    source="frontend",
                )
                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    lambda target: mutate_view(target, delete_table_view_row),
                    error_prefix="删除视图失败：",
                )
                if outcome is None:
                    return
                response = build_payload(connection)
                refresh_committed_workspace_payload(response, action_label="视图删除")
                response["deletedViewKey"] = view_key
                response["audit"] = outcome.receipt()
            self.send_json(response)
            return

        changes: dict[str, str | int] = {}
        if "name" in payload:
            name = str(payload.get("name", "")).strip()
            if not name:
                self.send_json({"error": "视图名称不能为空"}, status=400)
                return
            changes["name"] = name
        if "tagName" in payload:
            changes["tag_name"] = str(payload.get("tagName", "")).strip()
        if "tableKey" in payload:
            table_key = str(payload.get("tableKey", "")).strip()
            if not table_key:
                self.send_json({"error": "数据表不能为空"}, status=400)
                return
            changes["table_key"] = table_key
        if "sort" in payload:
            try:
                sort_value = int(payload.get("sort"))
            except (TypeError, ValueError):
                self.send_json({"error": "排序必须是数字"}, status=400)
                return
            changes["sort"] = sort_value
        if "config" in payload:
            config = payload.get("config")
            if not isinstance(config, dict):
                self.send_json({"error": "配置必须是对象"}, status=400)
                return
            changes["config_json"] = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
        if not changes:
            self.send_json({"error": "没有可保存的配置"}, status=400)
            return

        with open_connection() as connection:
            ensure_asset_metadata_columns(connection)
            existing = read_table_view_module_row(connection, view_key, with_provenance=True)
            if not existing:
                missing_view()
                return
            provenance = resolve_domain_enhancement_source(
                payload.get("domainEnhancementSource"),
                existing[DOMAIN_ENHANCEMENT_SOURCE_COLUMN],
                actor=payload.get("createdBy") or payload.get("changeSource") or "manual",
                timestamp=timestamp,
            )
            changes["provenance_json"] = dump_domain_enhancement_source(provenance)
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="table-view-update",
                object_type="table-view",
                object_key=view_key,
                action="update",
                details={"moduleKey": str(existing["模块键"] or ""), "fields": sorted(payload)},
                source="frontend",
            )
            outcome = self.commit_audited_mutation(
                connection,
                audit_spec,
                lambda target: mutate_view(target, update_table_view_row, timestamp, **changes),
                error_prefix="更新视图失败：",
            )
            if outcome is None:
                return
            response = build_payload(connection)
            refresh_committed_workspace_payload(response, action_label="视图更新")
            response["updatedViewKey"] = view_key
            response["audit"] = outcome.receipt()

        self.send_json(response)

    def create_dashboard(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        name = str(payload.get("name", "") or "").strip() or "新建仪表盘"
        requested_key = str(payload.get("dashboardKey", "") or "").strip()
        request_key = self.audit_request_key(payload, "dashboard-create")
        audit_payload = {**payload, "requestKey": request_key}
        key_digest = hashlib.sha256(
            f"{active_user_workspace_key()}|{active_workspace_key()}|{request_key}".encode("utf-8")
        ).hexdigest()
        dashboard_key = normalize_dashboard_key(requested_key) if requested_key else f"dashboard_{key_digest[:10]}"
        canvas_width_mode = str(payload.get("canvasWidthMode", "stretch") or "stretch").strip()
        if canvas_width_mode not in {"stretch", "center"}:
            canvas_width_mode = "stretch"
        created_by = normalize_asset_origin(payload.get("createdBy") or payload.get("origin") or "manual")
        agent_managed = 1 if bool(payload.get("agentManaged")) or created_by == "agent" else 0
        timestamp = datetime.now().isoformat(timespec="seconds")
        provenance = resolve_domain_enhancement_source(
            payload.get("domainEnhancementSource"),
            actor=created_by,
            timestamp=timestamp,
        )
        try:
            with open_connection() as connection:
                ensure_dashboard_tables(connection)
                prior_audit = None
                if table_exists(connection, AUDIT_EVENT_TABLE):
                    prior_audit = connection.execute(
                        f"SELECT \"对象键\" FROM {quote_identifier(AUDIT_EVENT_TABLE)} "
                        "WHERE \"用户工作区键\" = ? AND \"沙盒工作区键\" = ? "
                        "AND \"请求幂等键\" = ? AND \"对象类型\" = 'dashboard' AND \"动作\" = 'create'",
                        (active_user_workspace_key(), active_workspace_key(), request_key),
                    ).fetchone()
                if prior_audit:
                    dashboard_key = str(prior_audit["对象键"] or dashboard_key)
                elif requested_key and dashboard_exists(connection, dashboard_key):
                    dashboard_key = f"{dashboard_key}_{key_digest[:6]}"
                state = {
                    "schemaVersion": 1,
                    "name": name,
                    "sort": next_sort(connection, DASHBOARD_CONFIG_TABLE, "id"),
                    "canvasWidthMode": canvas_width_mode,
                    "filters": [],
                }
                audit_spec = self.audit_event_spec(
                    audit_payload,
                    request_prefix="dashboard-create",
                    object_type="dashboard",
                    object_key=dashboard_key,
                    action="create",
                    details={"name": name},
                    source="frontend",
                )

                def mutation(target: sqlite3.Connection) -> str:
                    insert_dashboard_config(
                        target,
                        dashboard_key,
                        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
                        timestamp,
                        created_by=created_by,
                        agent_managed=agent_managed,
                        provenance_json=dump_domain_enhancement_source(provenance),
                    )
                    record_dashboard_version(
                        target, dashboard_key, actor=self.request_actor(), action_log_key=audit_spec.request_key,
                        summary="新建仪表盘",
                    )
                    return dashboard_key

                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    mutation,
                    error_prefix="新建仪表盘失败：",
                )
                if outcome is None:
                    return
                response = build_payload(connection)
                refresh_committed_workspace_payload(response, action_label="仪表盘创建")
                response["createdDashboardKey"] = dashboard_key
                response["audit"] = outcome.receipt()
            self.send_json(response)
        except Exception as error:
            self.send_json({"error": f"新建仪表盘失败：{error}"}, status=500)

    def update_dashboard(self, dashboard_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        action = str(payload.get("action", "update")).strip()
        timestamp = datetime.now().isoformat(timespec="seconds")
        try:
            with open_connection() as connection:
                ensure_dashboard_tables(connection)
                row = read_dashboard_config_row(connection, dashboard_key, with_provenance=True)
                if not row:
                    self.send_json({"error": f"未找到仪表盘：{dashboard_key}"}, status=404)
                    return
                if action == "delete":
                    if not can_delete_dashboard(connection):
                        self.send_json({"error": "至少保留一个仪表盘"}, status=400)
                        return
                    audit_spec = self.audit_event_spec(
                        payload,
                        request_prefix="dashboard-delete",
                        object_type="dashboard",
                        object_key=dashboard_key,
                        action="delete",
                        details={},
                        source="frontend",
                    )

                    def delete_mutation(target: sqlite3.Connection) -> str:
                        validate_dashboard_edit(target, payload, dashboard_key)
                        delete_dashboard_and_widgets(target, dashboard_key)
                        return dashboard_key

                    outcome = self.commit_audited_mutation(
                        connection,
                        audit_spec,
                        delete_mutation,
                        error_prefix="删除仪表盘失败：",
                        mutation_payload=payload,
                    )
                    if outcome is None:
                        return
                    response = build_payload(connection)
                    refresh_committed_workspace_payload(response, action_label="仪表盘删除")
                    response["deletedDashboardKey"] = dashboard_key
                    response["audit"] = outcome.receipt()
                    self.send_json(response)
                    return

                state = decode_json_object_or_empty(row["配置JSON"])
                name = str(payload.get("name", "") or "").strip()
                if name:
                    state["name"] = name
                state.pop("defaultTableKey", None)
                if "canvasWidthMode" in payload:
                    canvas_width_mode = str(payload.get("canvasWidthMode", "stretch") or "stretch").strip()
                    state["canvasWidthMode"] = canvas_width_mode if canvas_width_mode in {"stretch", "center"} else "stretch"
                state.setdefault("schemaVersion", 1)
                state.setdefault("sort", 10)
                state.setdefault("canvasWidthMode", "stretch")
                if not isinstance(state.get("filters"), list):
                    state["filters"] = []
                provenance = resolve_domain_enhancement_source(
                    payload.get("domainEnhancementSource"),
                    row[DOMAIN_ENHANCEMENT_SOURCE_COLUMN],
                    actor=payload.get("createdBy") or payload.get("changeSource") or "manual",
                    timestamp=timestamp,
                )
                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="dashboard-update",
                    object_type="dashboard",
                    object_key=dashboard_key,
                    action="update",
                    details={"name": str(state.get("name") or "")},
                    source="frontend",
                )

                def update_mutation(target: sqlite3.Connection) -> str:
                    validate_dashboard_edit(target, payload, dashboard_key)
                    update_dashboard_config_json(
                        target,
                        dashboard_key,
                        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
                        timestamp,
                        provenance_json=dump_domain_enhancement_source(provenance),
                    )
                    record_dashboard_version(
                        target, dashboard_key, actor=self.request_actor(), action_log_key=audit_spec.request_key,
                        summary="更新仪表盘配置",
                    )
                    return dashboard_key

                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    update_mutation,
                    error_prefix="更新仪表盘失败：",
                )
                if outcome is None:
                    return
                response = build_payload(connection)
                refresh_committed_workspace_payload(response, action_label="仪表盘更新")
                response["updatedDashboardKey"] = dashboard_key
                response["audit"] = outcome.receipt()
                self.send_json(response)
        except Exception as error:
            self.send_json({"error": f"更新仪表盘失败：{error}"}, status=500)

    def create_index(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        table_key = str(payload.get("tableKey", "") or "").strip()
        field = str(payload.get("field", "") or "").strip()
        if not table_key or not field:
            self.send_json({"error": "数据表和字段不能为空"}, status=400)
            return
        try:
            with open_connection() as connection:
                plan = plan_recommended_index(connection, table_key, field)
                if payload.get("dryRun") is True:
                    self.send_json({"indexPlan": plan.preview(), "dryRun": True})
                    return
                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="index-create",
                    object_type="index",
                    object_key=f"{table_key}:{field}",
                    action="create",
                    details={"tableKey": table_key, "field": field},
                    source="frontend",
                )
                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    plan.apply,
                    error_prefix="创建索引失败：",
                    mutation_payload=payload,
                )
                if outcome is None:
                    return
                result = outcome.value or plan.receipt()
                response = build_payload(connection)
                refresh_committed_workspace_payload(response, action_label="索引创建")
                response["createdIndex"] = result
                response["audit"] = outcome.receipt()
            self.send_json(response)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"创建索引失败：{error}"}, status=500)

    def save_dashboard_modules(self) -> None:
        started_at = time.perf_counter()
        if self.request_role() == "viewer":
            self.send_json({"error": "查看者不能修改看板"}, status=403)
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        if not isinstance(payload, dict):
            self.send_json({"error": "看板配置必须是 JSON 对象"}, status=400)
            return

        widgets = payload.get("widgets", [])
        layout = payload.get("layout", [])
        filters = payload.get("filters", [])
        dashboard_key = normalize_dashboard_key(str(payload.get("dashboardKey", "default") or "default"))
        dashboard_name = str(payload.get("dashboardName", "") or "").strip()
        canvas_width_mode = str(payload.get("canvasWidthMode", "stretch") or "stretch").strip()
        change_source = str(payload.get("changeSource") or "human").strip().lower()
        if change_source not in {"human", "ai", "system"}:
            change_source = "human"
        action_log_key = str(payload.get("actionLogKey") or "").strip()[:120]
        append_widgets = "preserveWidgetIds" in payload
        retained_ids = payload.get("preserveWidgetIds", [])
        if not isinstance(retained_ids, list) or any(not isinstance(key, str) or not key for key in retained_ids):
            self.send_json({"error": "保留组件必须是组件键数组"}, status=400)
            return
        if append_widgets and (
            change_source != "ai" or not action_log_key.startswith("web-action-")
            or self.audit_request_key(payload, "dashboard-save") != action_log_key
        ):
            self.send_json({"error": "保留原组件的追加操作必须对应已确认的看板动作"}, status=403)
            return
        if canvas_width_mode not in {"stretch", "center"}:
            canvas_width_mode = "stretch"
        if not isinstance(widgets, list):
            self.send_json({"error": "widgets 必须是数组"}, status=400)
            return
        if not isinstance(layout, list):
            self.send_json({"error": "layout 必须是数组"}, status=400)
            return
        if not isinstance(filters, list):
            self.send_json({"error": "filters 必须是数组"}, status=400)
            return
        if any(not isinstance(item, dict) for item in layout):
            self.send_json({"error": "layout 每一项必须是对象"}, status=400)
            return

        timestamp = datetime.now().isoformat(timespec="seconds")
        layout_by_id = {
            str(item.get("i", "")): item
            for item in layout
            if isinstance(item, dict) and str(item.get("i", "")).strip()
        }

        rows = []
        for index, widget in enumerate(widgets):
            if not isinstance(widget, dict):
                self.send_json({"error": f"widgets[{index}] 必须是对象"}, status=400)
                return
            if isinstance(widget.get("filters"), list) and any(
                isinstance(rule, dict) and "rollingDays" in rule for rule in widget["filters"]
            ):
                self.send_json({"error": "滚动日期仅支持看板全局筛选，请在筛选中心设置"}, status=400)
                return
            module_key = str(widget.get("id", "")).strip()
            title = str(widget.get("title", "")).strip()
            chart_type = str(widget.get("type", "")).strip()
            source_key = str(widget.get("tableKey", "") or "").strip()
            if not module_key or not title or not chart_type:
                self.send_json({"error": f"widgets[{index}] 缺少 id、title 或 type"}, status=400)
                return
            is_text_widget = chart_type == "text"
            if is_text_widget:
                source_key = ""

            analysis_definition = widget.get("analysisDefinition") if isinstance(widget.get("analysisDefinition"), dict) else None
            analysis_definition_digest = str(widget.get("analysisDefinitionDigest") or "").strip()
            analysis_receipt = widget.get("analysisReceipt") if isinstance(widget.get("analysisReceipt"), dict) else None
            if analysis_definition:
                calculated_definition_digest = build_definition_digest(analysis_definition)
                if analysis_definition_digest and analysis_definition_digest != calculated_definition_digest:
                    analysis_definition = {
                        **analysis_definition,
                        "status": "blocked",
                        "blockingReasons": [
                            *[str(item) for item in analysis_definition.get("blockingReasons") or [] if str(item)],
                            "组件携带的分析口径摘要与定义内容不一致",
                        ],
                    }
                    analysis_definition_digest = build_definition_digest(analysis_definition)
                    analysis_definition["definitionDigest"] = analysis_definition_digest
                    analysis_receipt = build_analysis_receipt(
                        analysis_definition,
                        status="failed",
                        error="组件携带的分析口径摘要与定义内容不一致",
                        receipt_key=str((analysis_receipt or {}).get("receiptKey") or ""),
                    )
                else:
                    analysis_definition_digest = calculated_definition_digest
            if analysis_receipt and analysis_definition_digest:
                if str(analysis_receipt.get("definitionDigest") or "") != analysis_definition_digest:
                    analysis_receipt = {
                        **analysis_receipt,
                        "status": "failed",
                        "error": "执行回执与分析口径摘要不一致",
                    }
                elif change_source == "ai" and analysis_receipt.get("status") == "validated":
                    analysis_receipt = {
                        **analysis_receipt,
                        "status": "executed",
                        "assets": [{"type": "dashboard-widget", "key": module_key, "dashboardKey": dashboard_key}],
                    }

            raw_widget_provenance = (
                widget.get("domainEnhancementSource")
                if isinstance(widget.get("domainEnhancementSource"), dict)
                else {}
            )
            if change_source == "human" or raw_widget_provenance.get("state") == "modified":
                widget_provenance = resolve_domain_enhancement_source(
                    None,
                    raw_widget_provenance,
                    actor=change_source,
                    timestamp=timestamp,
                )
            else:
                widget_provenance = resolve_domain_enhancement_source(
                    raw_widget_provenance,
                    actor=change_source,
                    timestamp=timestamp,
                )

            config = {
                "schemaVersion": 1,
                "subtitle": widget.get("subtitle", ""),
                "textContent": widget.get("textContent", ""),
                "dataMode": "table" if is_text_widget else widget.get("dataMode", "table"),
                "viewKey": "" if is_text_widget else widget.get("viewKey", ""),
                "relationship": None if is_text_widget else widget.get("relationship"),
                "dimension": "" if is_text_widget else widget.get("dimension", ""),
                "secondaryDimension": "" if is_text_widget else widget.get("secondaryDimension", ""),
                "timeGrain": "" if is_text_widget else widget.get("timeGrain", ""),
                "measure": "" if is_text_widget else widget.get("measure", ""),
                "secondaryMeasure": "" if is_text_widget else widget.get("secondaryMeasure", ""),
                "secondaryAggregation": "" if is_text_widget else widget.get("secondaryAggregation", ""),
                "histogramBins": 12 if is_text_widget else widget.get("histogramBins", 12),
                "metricKey": "" if is_text_widget else widget.get("metricKey", ""),
                "metricName": "" if is_text_widget else widget.get("metricName", ""),
                "metricFormulaText": "" if is_text_widget else widget.get("metricFormulaText", ""),
                "metricFormulaName": "" if is_text_widget else widget.get("metricFormulaName", ""),
                "metricFormulaDraftPrompt": "" if is_text_widget else widget.get("metricFormulaDraftPrompt", ""),
                "aggregation": "count" if is_text_widget else widget.get("aggregation", ""),
                "sortBy": widget.get("sortBy", "metric"),
                "sortDirection": widget.get("sortDirection", "desc"),
                "topN": widget.get("topN", 12),
                "valueFormat": widget.get("valueFormat", "auto"),
                "decimalPlaces": widget.get("decimalPlaces", 2),
                "tableColumnLimit": widget.get("tableColumnLimit", 6),
                "slicerDisplay": widget.get("slicerDisplay", "list"),
                "slicerMultiSelect": widget.get("slicerMultiSelect", False),
                "slicerSearchable": widget.get("slicerSearchable", True),
                "filters": [] if is_text_widget else widget.get("filters", []),
                "showLegend": widget.get("showLegend", True),
                "showAxis": widget.get("showAxis", True),
                "showDataLabel": widget.get("showDataLabel", False),
                "rankingMode": widget.get("rankingMode", "standard"),
                "xAxisTitle": widget.get("xAxisTitle", ""),
                "yAxisTitle": widget.get("yAxisTitle", ""),
                "legendTitle": widget.get("legendTitle", ""),
                "colorPalette": widget.get("colorPalette", "default"),
                "barOrientation": widget.get("barOrientation", "vertical"),
                "lineSmooth": widget.get("lineSmooth", True),
                "areaFill": widget.get("areaFill", False),
                "pieShape": widget.get("pieShape", "donut"),
                "crossFilter": False if is_text_widget else widget.get("crossFilter", True),
                "drillDown": False if is_text_widget else widget.get("drillDown", True),
                "globalFilterTarget": False if is_text_widget else widget.get("globalFilterTarget", False),
                "analysisDefinition": analysis_definition,
                "analysisDefinitionDigest": analysis_definition_digest,
                "analysisReceipt": analysis_receipt,
                "analysisReceiptKey": str(widget.get("analysisReceiptKey") or (analysis_receipt or {}).get("receiptKey") or ""),
                "analysisSemanticKey": str(widget.get("analysisSemanticKey") or ""),
                "layout": layout_by_id.get(module_key, {}),
            }
            rows.append(
                (
                    dashboard_key,
                    module_key,
                    title,
                    chart_type,
                    source_key,
                    json.dumps(config, ensure_ascii=False, separators=(",", ":")),
                    1,
                    (index + 1) * 10,
                    dump_domain_enhancement_source(widget_provenance),
                    timestamp,
                    timestamp,
                )
            )

        filter_rows = []
        dashboard_widget_ids = {str(row[1]) for row in rows}
        if append_widgets:
            if (not rows or len(set(retained_ids)) != len(retained_ids)
                    or dashboard_widget_ids.intersection(retained_ids)
                    or set(layout_by_id) != dashboard_widget_ids):
                self.send_json({"error": "追加请求只能提交新增组件及其布局"}, status=400)
                return
            dashboard_widget_ids.update(retained_ids)
        for index, item in enumerate(filters):
            if not isinstance(item, dict):
                self.send_json({"error": f"filters[{index}] 必须是对象"}, status=400)
                return
            field = str(item.get("field", "")).strip()
            operator = str(item.get("operator", "contains")).strip()
            if not field:
                self.send_json({"error": f"filters[{index}] 缺少 field"}, status=400)
                return
            target_mode = "selected" if str(item.get("targetMode", "")).strip() == "selected" else "compatible"
            raw_target_widget_ids = item.get("targetWidgetIds")
            target_widget_ids = []
            if isinstance(raw_target_widget_ids, list):
                target_widget_ids = list(dict.fromkeys(
                    str(widget_id).strip()
                    for widget_id in raw_target_widget_ids
                    if str(widget_id).strip() in dashboard_widget_ids
                ))
            origin = str(item.get("origin", "")).strip()
            if origin not in {"filter-center", "interactive-filter"}:
                origin = "filter-center"
            filter_row = {
                "id": str(item.get("id", "") or uuid.uuid4().hex[:10]),
                "field": field,
                "operator": operator,
                "value": str(item.get("value", "")),
                "enabled": bool(item.get("enabled", True)),
                "sourceTableKey": str(item.get("sourceTableKey", "")).strip(),
                "sourceWidgetId": (
                    str(item.get("sourceWidgetId", "")).strip()
                    if str(item.get("sourceWidgetId", "")).strip() in dashboard_widget_ids
                    else ""
                ),
                "origin": origin,
                "targetMode": target_mode,
            }
            if target_mode == "selected":
                filter_row["targetWidgetIds"] = target_widget_ids
            if "rollingDays" in item:
                filter_row["rollingDays"] = item["rollingDays"]
            filter_rows.append(filter_row)

        dashboard_state = {
            "schemaVersion": 1,
            "name": dashboard_name or ("默认仪表盘" if dashboard_key == "default" else dashboard_key),
            "canvasWidthMode": canvas_width_mode,
            "filters": filter_rows,
        }

        with open_connection() as connection:
            try:
                validate_rolling_filters(connection, filters)
            except ValueError as error:
                self.send_json({"error": str(error)}, status=400)
                return
            ensure_dashboard_tables(connection)
            try:
                normalized_rows = []
                for row in rows:
                    config = json.loads(row[5])
                    raw_relationship = config.get("relationship")
                    if config.get("dataMode") == "relationship":
                        if not isinstance(raw_relationship, dict):
                            raise ValueError(f"关系组件 {row[1]} 缺少有效 relationship 配置")
                        had_relation_key = bool(str(raw_relationship.get("relationKey") or "").strip())
                        normalized_relationship = self.normalize_relationship_payload(
                            connection,
                            raw_relationship,
                            str(raw_relationship.get("relationKey") or "").strip(),
                        )
                        if not had_relation_key:
                            normalized_relationship.pop("relationKey", None)
                        normalized_relationship.update(relationship_widget_analysis(raw_relationship))
                        config["relationship"] = normalized_relationship
                        row = (*row[:5], json.dumps(config, ensure_ascii=False, separators=(",", ":")), *row[6:])
                    normalized_rows.append(row)
                rows = normalized_rows
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                connection.rollback()
                self.send_json({"error": f"看板关系组件配置无效：{error}"}, status=400)
                return
            try:
                rows = reconcile_dashboard_analysis_rows(
                    connection,
                    rows,
                    require_success=action_log_key.startswith("web-action-"),
                )
            except Exception as error:
                if connection.in_transaction:
                    connection.rollback()
                if not isinstance(error, WebAgentExecutionGrantError):
                    # Native diagnostics may contain source values or SQL text.
                    self.log_error("分析对账失败 (%s)", type(error).__name__)
                    error = RuntimeError("无法完成分析对账")
                self.send_audited_mutation_error(error, "保存看板失败：")
                return
            grant_mutation_payload: Mapping[str, Any] = payload
            if action_log_key.startswith("web-action-"):
                current_dashboard_snapshot = dashboard_snapshot(connection, dashboard_key)
                # Build the complete proposal for the existing grant check. Old cards
                # keep their original JSON, provenance, layout and audit timestamps.
                retained = []
                if append_widgets:
                    saved = connection.execute(
                        f'SELECT "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", '
                        f'"领域增强来源JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} '
                        'WHERE "仪表盘键" = ? ORDER BY "排序", "id"', (dashboard_key,),
                    ).fetchall()
                    # The client only sees enabled cards. Keep disabled rows in the
                    # proposal so the grant still checks the complete stored baseline.
                    saved_ids = [item["模块键"] for item in saved if item["启用"] == 1]
                    # The second form permits an exact replay. The original grant,
                    # request digest and persisted version must still match.
                    appended_ids = [row[1] for row in rows]
                    if saved_ids not in (retained_ids, retained_ids + appended_ids):
                        self.send_json({"error": "已保存组件发生变化，请刷新看板后重新确认"}, status=409)
                        return
                    if saved_ids != retained_ids:
                        if [item["模块键"] for item in saved[-len(rows):]] != appended_ids:
                            self.send_json({"error": "追加组件顺序已变化，请重新确认"}, status=409)
                            return
                        saved = saved[:-len(rows)]
                    retained = [dict(item) for item in saved]
                    last_sort = max((int(item["排序"] or 0) for item in retained), default=0)
                    rows = [(*row[:7], last_sort + row[7], *row[8:]) for row in rows]
                current_dashboard_config = (
                    current_dashboard_snapshot.get("config")
                    if isinstance(current_dashboard_snapshot.get("config"), Mapping)
                    else {}
                )
                proposed_dashboard_state = deepcopy(dashboard_state)
                if append_widgets:
                    # Compare against the exact shape of older CLI snapshots.
                    # Only omit values the catalog supplies by default.
                    if "canvasWidthMode" not in current_dashboard_config and canvas_width_mode == "stretch":
                        proposed_dashboard_state.pop("canvasWidthMode")
                    existing_filters = current_dashboard_config.get("filters")
                    if isinstance(existing_filters, list):
                        for proposed, original in zip(proposed_dashboard_state["filters"], existing_filters):
                            if (isinstance(original, dict) and "sourceWidgetId" not in original
                                    and proposed["sourceWidgetId"] == "" and proposed["origin"] == "filter-center"):
                                proposed.pop("sourceWidgetId")
                proposed_dashboard_state["sort"] = current_dashboard_config.get("sort", 10)
                if not dashboard_name:
                    proposed_dashboard_state["name"] = (
                        current_dashboard_config.get("name") or proposed_dashboard_state["name"]
                    )
                grant_mutation_payload = {
                    **payload,
                    # This canonical snapshot is derived only after server-side parsing,
                    # relationship normalization, and analysis-receipt reconciliation.
                    "_webAgentDashboardSnapshot": {
                        "dashboardKey": dashboard_key,
                        "config": proposed_dashboard_state,
                        "widgets": retained + [
                            {
                                "模块键": str(row[1]),
                                "标题": str(row[2]),
                                "图表类型": str(row[3]),
                                "数据源键": str(row[4]),
                                "配置JSON": str(row[5]),
                                "启用": row[6],
                                "排序": row[7],
                                "领域增强来源JSON": str(row[8]),
                            }
                            for row in rows
                        ],
                    },
                }
            payload_digest = sha256_compact_sorted_json(payload)
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="dashboard-save",
                object_type="dashboard",
                object_key=dashboard_key,
                action="save",
                # HTTP payload provenance remains business metadata; it is not proof of an Agent confirmation.
                source="frontend",
                details={
                    "widgets": len(retained_ids) + len(rows),
                    "filters": len(filter_rows),
                    "payloadDigest": payload_digest,
                    **({"templateMode": payload["templateIntent"].get("mode")}
                       if isinstance(payload.get("templateIntent"), dict) else {}),
                },
            )

            def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                existing_state = read_dashboard_config_row(target, dashboard_key, with_provenance=True)
                validate_dashboard_edit(target, payload, dashboard_key)
                if "copyIntent" in payload:
                    validate_dashboard_copy(target, payload, dashboard_key, bool(existing_state))
                if "templateIntent" in payload:
                    validate_template_save(target, payload, dashboard_key, bool(existing_state))
                if existing_state:
                    before_snapshot = dashboard_snapshot(target, dashboard_key)
                    record_dashboard_version(
                        target,
                        dashboard_key,
                        source=change_source,
                        actor=self.request_actor(),
                        action_log_key=action_log_key,
                        summary="保存前快照",
                        snapshot=before_snapshot,
                    )
                else:
                    before_snapshot = {"dashboardKey": dashboard_key, "config": {}, "widgets": []}
                if existing_state:
                    previous = decode_json_object_or_empty(existing_state["配置JSON"])
                    dashboard_state["sort"] = previous.get("sort", 10)
                    if not dashboard_name:
                        dashboard_state["name"] = previous.get("name") or dashboard_state["name"]
                else:
                    dashboard_state["sort"] = next_sort(target, DASHBOARD_CONFIG_TABLE, "id")
                if not append_widgets:
                    dashboard_provenance = resolve_domain_enhancement_source(
                        payload.get("domainEnhancementSource"),
                        existing_state[DOMAIN_ENHANCEMENT_SOURCE_COLUMN] if existing_state else None,
                        actor=change_source,
                        timestamp=timestamp,
                    )
                    # The ordinary editor receives enabled cards only. Explicit
                    # template replacement keeps its separate, all-cards contract.
                    visible_only = (change_source == "human" and "expectedDashboardRevision" in payload
                                    and "templateIntent" not in payload and "copyIntent" not in payload)
                    if visible_only:
                        hidden = {w["模块键"] for w in before_snapshot["widgets"] if w["启用"] != 1}
                        if any(row[1] in hidden for row in rows):
                            raise DashboardEditConflict("组件标识与停用组件冲突，原看板未修改。")
                    delete_dashboard_widgets(target, dashboard_key, visible_only=visible_only)
                    upsert_dashboard_config(
                        target,
                        dashboard_key,
                        json.dumps(dashboard_state, ensure_ascii=False, separators=(",", ":")),
                        timestamp,
                        provenance_json=dump_domain_enhancement_source(dashboard_provenance),
                    )
                if rows:
                    insert_dashboard_widgets(target, rows, with_provenance=True)
                after_snapshot = dashboard_snapshot(target, dashboard_key)
                dashboard_version = record_dashboard_version(
                    target,
                    dashboard_key,
                    source=change_source,
                    actor=self.request_actor(),
                    action_log_key=action_log_key,
                    summary=dashboard_diff_summary(before_snapshot, after_snapshot),
                    snapshot=after_snapshot,
                )
                duration_ms = (time.perf_counter() - started_at) * 1000
                record_system_event(
                    target,
                    "dashboard-save",
                    "success",
                    duration_ms=duration_ms,
                    object_type="dashboard",
                    object_key=dashboard_key,
                    details={"widgets": len(retained_ids) + len(rows), "filters": len(filter_rows), "source": change_source},
                )
                return dashboard_version

            outcome = self.commit_audited_mutation(
                connection,
                audit_spec,
                mutation,
                error_prefix="保存看板失败：",
                mutation_payload=grant_mutation_payload,
                audit_runner=run_audited_dashboard_save,
            )
            if outcome is None:
                return
            dashboard_version = outcome.value
            if dashboard_version is None:
                dashboard_version = dashboard_version_save_receipt(connection, dashboard_key)
                if dashboard_version is None:
                    self.send_json({"error": "看板保存幂等重放后无法恢复版本"}, status=500)
                    return
            if outcome.replayed and any(
                key in payload for key in ("expectedDashboardRevision", "templateIntent", "copyIntent")
            ):
                latest = list_dashboard_versions(connection, dashboard_key, limit=1)
                # Older receipts have no version. A recorded one must still identify
                # the latest save, even if a later edit restored identical content.
                current = bool(latest) and dashboard_version["version"] in (None, latest[0]["version"])
                if current:
                    try:
                        current = dashboard_restore_preview(connection, dashboard_key, latest[0]["id"])["matchesCurrent"]
                    except ValueError:
                        current = False
                if not current:
                    self.send_json({
                        "error": "此前的保存已提交，看板随后已变化或删除。请刷新看板后核对。",
                        "code": "DASHBOARD_SAVE_SUPERSEDED", "committed": True,
                        "audit": outcome.receipt(),
                    }, status=409)
                    return
            response = build_payload(connection)
            response["savedDashboardKey"] = dashboard_key
            response["savedDashboardModules"] = len(retained_ids) + len(rows)
            response["savedDashboardFilters"] = len(filter_rows)
            response["dashboardVersion"] = dashboard_version
            response["audit"] = outcome.receipt()
            response["committed"] = True
            json.dumps(response, ensure_ascii=False)

        refresh_committed_workspace_payload(response, action_label="看板")
        self.send_json(response)

    def normalize_relationship_payload(self, connection: sqlite3.Connection, payload: dict, relation_key: str = "") -> dict:
        ensure_relationship_table(connection)
        requested_key = relation_key or str(payload.get("relationKey", "")).strip()
        saved_payload: dict[str, Any] = {}
        if requested_key:
            saved = read_relationship_mutation_row(connection, requested_key)
            if saved:
                saved_payload = project_relationship_mutation_row(saved, preserve_mapping_shape=True)
                saved_payload.pop("relationKey")
        effective = {**saved_payload, **payload}
        left_table_key = str(effective.get("leftTableKey", "")).strip()
        right_table_key = str(effective.get("rightTableKey", "")).strip()
        if not left_table_key or not right_table_key:
            raise ValueError("请选择关系两端的数据源")
        if left_table_key == right_table_key:
            raise ValueError("关系两端不能是同一张数据源")
        allowed_table_keys = relationship_table_keys(connection)
        if left_table_key not in allowed_table_keys:
            raise ValueError(f"左侧数据源不存在或不是可关联来源：{left_table_key}")
        if right_table_key not in allowed_table_keys:
            raise ValueError(f"右侧数据源不存在或不是可关联来源：{right_table_key}")

        left_columns = set(table_columns(connection, left_table_key))
        right_columns = set(table_columns(connection, right_table_key))
        raw_mappings = effective.get("fieldMappings", [])
        if not isinstance(raw_mappings, list) or not raw_mappings:
            raise ValueError("至少需要一组关联字段")
        mappings = []
        for item in raw_mappings:
            if not isinstance(item, dict):
                raise ValueError("字段映射格式错误")
            left_field = str(item.get("leftField", "")).strip()
            right_field = str(item.get("rightField", "")).strip()
            if left_field not in left_columns:
                raise ValueError(f"左侧关联字段不存在：{left_field}")
            if right_field not in right_columns:
                raise ValueError(f"右侧关联字段不存在：{right_field}")
            mappings.append({"leftField": left_field, "rightField": right_field})

        reference_mapping_error = relationship_reference_contract_error(
            connection,
            left_table_key,
            right_table_key,
            mappings,
        )
        if reference_mapping_error:
            raise ValueError(reference_mapping_error)
        talent_sync = normalize_relationship_talent_sync(
            left_table_key, right_table_key, mappings, effective.get("talentSync"), left_columns, right_columns,
        )

        join_type = str(effective.get("joinType", "left")).strip() or "left"
        if join_type not in VALID_RELATION_JOIN_TYPES:
            raise ValueError(f"不支持的关系类型：{join_type}")

        raw_relation_filters = effective.get("relationFilters", [])
        if not isinstance(raw_relation_filters, list):
            raise ValueError("关系限定条件格式错误")
        relation_filters = normalize_relation_filters(raw_relation_filters, list(left_columns), list(right_columns))
        if any(item["side"] != "right" for item in relation_filters):
            raise ValueError("关系级限定条件当前只支持右表")
        pre_aggregation = normalize_pre_aggregation(effective.get("preAggregation"), mappings, list(right_columns))
        require_pre_aggregation_field_types(connection, right_table_key, pre_aggregation)
        validation = effective.get("validation")
        if validation is not None:
            if not isinstance(validation, dict) or validation.get("status") not in {"draft", "validated"}:
                raise ValueError("关系验证状态格式错误")
            if validation.get("status") == "validated" and (
                not str(validation.get("validatedAt", "")).strip()
                or not isinstance(validation.get("metrics"), dict)
            ):
                raise ValueError("已验证关系必须包含验证时间和预览指标")
        key = requested_key or f"rel_{uuid.uuid4().hex[:10]}"
        name = str(effective.get("name", "")).strip() or f"{left_table_key} -> {right_table_key}"
        return {
            "relationKey": key,
            "name": name,
            "leftTableKey": left_table_key,
            "rightTableKey": right_table_key,
            "fieldMappings": mappings,
            "relationFilters": relation_filters,
            "preAggregation": pre_aggregation,
            "validation": validation,
            "talentSync": talent_sync,
            "joinType": join_type,
            "enabled": bool(effective.get("enabled", True)),
        }

    def save_relationship(self) -> None:
        started_at = time.perf_counter()
        if self.request_role() == "viewer":
            self.send_json({"error": "查看者不能修改数据关系"}, status=403)
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        if not isinstance(payload, dict):
            self.send_json({"error": "关系配置必须是 JSON 对象"}, status=400)
            return

        timestamp = datetime.now().isoformat(timespec="seconds")
        try:
            request_key = self.audit_request_key(payload, "relationship-save")
            relationship_payload = {**payload, "requestKey": request_key}
            if not str(payload.get("relationKey") or "").strip():
                relation_digest = hashlib.sha256(
                    f"{active_user_workspace_key()}|{active_workspace_key()}|{request_key}".encode("utf-8")
                ).hexdigest()[:12]
                relationship_payload["relationKey"] = f"rel_{relation_digest}"
            with open_connection() as connection:
                ensure_relationship_table(connection)
                relation = self.normalize_relationship_payload(connection, relationship_payload)
                if (relation.get("validation") or {}).get("status") == "validated":
                    validation_preview = build_relationship_preview(
                        connection,
                        relation["leftTableKey"],
                        relation["rightTableKey"],
                        relation["fieldMappings"],
                        join_type=relation["joinType"],
                        sample_limit=1,
                        relation_filters=relation["relationFilters"],
                        pre_aggregation=relation["preAggregation"],
                    )
                    validation_metrics = validation_preview["metrics"]
                    validation_issues = relationship_validation_issues(validation_metrics)
                    if validation_issues:
                        raise ValueError("关系预览未通过复用验证：" + "；".join(validation_issues))
                    relation["validation"] = {
                        "status": "validated",
                        "validatedAt": timestamp,
                        "metrics": validation_metrics,
                    }
                existing = read_relationship_mutation_row(connection, relation["relationKey"], with_save_metadata=True)
                migration_plan: list[dict[str, Any]] = []
                migrated_widgets: list[dict[str, Any]] = []
                check_usage = False
                if existing:
                    existing_relation = project_relationship_mutation_row(existing)
                    if scoped_relationship_signature(existing_relation) != scoped_relationship_signature(relation):
                        check_usage = True
                        usage = find_relationship_widget_usage(connection, existing_relation, include_scope=True)
                        if usage:
                            migration_plan = build_relationship_widget_migration_plan(connection, existing_relation, relation)
                            incompatible = [item for item in migration_plan if not item["compatible"]]
                            if not bool(payload.get("force")) or not bool(payload.get("migrateWidgets")):
                                self.send_json({
                                    "error": f"关系正在被 {len(usage)} 个看板组件使用。请选择另存为新关系，或确认迁移全部兼容组件。",
                                    "affectedWidgets": usage,
                                    "migrationPlan": migration_plan,
                                    "alternatives": ["saveAsNew", "migrateCompatibleWidgets"],
                                    "requiresForce": True,
                                    "requiresMigration": True,
                                }, status=409)
                                return
                            if incompatible:
                                self.send_json({
                                    "error": f"有 {len(incompatible)} 个组件与新关系不兼容，未修改关系或组件。",
                                    "affectedWidgets": usage,
                                    "migrationPlan": migration_plan,
                                    "alternatives": ["saveAsNew"],
                                    "requiresMigration": True,
                                }, status=409)
                                return
                sort = existing["排序"] if existing else next_sort(connection, RELATION_TABLE)
                created_at = existing["创建时间"] if existing else timestamp
                incoming_provenance = payload.get("domainEnhancementSource")
                provenance = resolve_domain_enhancement_source(
                    incoming_provenance,
                    existing[DOMAIN_ENHANCEMENT_SOURCE_COLUMN] if existing else None,
                    actor=payload.get("createdBy") or payload.get("changeSource") or ("agent" if incoming_provenance else "manual"),
                    timestamp=timestamp,
                )
                payload_digest = sha256_compact_sorted_json(payload)
                audit_spec = self.audit_event_spec(
                    relationship_payload,
                    request_prefix="relationship-save",
                    object_type="relationship",
                    object_key=relation["relationKey"],
                    action="save",
                    details={"payloadDigest": payload_digest},
                )

                def mutation(target: sqlite3.Connection) -> dict[str, Any]:
                    validate_relationship_edit(
                        target, payload, relation["relationKey"], find_relationship_widget_usage if check_usage else None,
                        check_views=check_usage or bool(existing and bool(existing["启用"]) != relation["enabled"]),
                    )
                    persist_relationship(
                        target, relation, sort=sort, created_at=created_at, timestamp=timestamp, provenance=provenance,
                    )
                    affected_dashboards = sorted({item["dashboardKey"] for item in migration_plan})
                    for dashboard_key in affected_dashboards:
                        record_dashboard_version(
                            target, dashboard_key, actor=self.request_actor(), action_log_key=audit_spec.request_key,
                            summary="关联组件迁移前快照",
                        )
                    next_migrated_widgets = (
                        migrate_relationship_widgets(target, migration_plan, relation, timestamp)
                        if migration_plan else []
                    )
                    for dashboard_key in affected_dashboards:
                        record_dashboard_version(
                            target, dashboard_key, actor=self.request_actor(), action_log_key=audit_spec.request_key,
                            summary=f"迁移关联组件 · {relation['name']}",
                        )
                    next_validation_receipt = record_relationship_validation(
                        target,
                        relation["relationKey"],
                        relation.get("validation") or {"status": "draft"},
                        trigger=str(payload.get("validationTrigger") or "manual"),
                        source_job_key=str(payload.get("sourceJobKey") or ""),
                        source_audit_event_key=audit_spec.event_key,
                    )
                    duration_ms = (time.perf_counter() - started_at) * 1000
                    record_system_event(
                        target,
                        "relationship-validation",
                        "success" if next_validation_receipt["status"] == "validated" else "draft",
                        duration_ms=duration_ms,
                        object_type="relationship",
                        object_key=relation["relationKey"],
                        details={
                            "status": next_validation_receipt["status"],
                            "trigger": payload.get("validationTrigger") or "manual",
                            "migratedWidgets": len(next_migrated_widgets),
                        },
                    )
                    return {
                        "validationReceipt": next_validation_receipt,
                        "migratedWidgets": next_migrated_widgets,
                    }

                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    mutation,
                    error_prefix="保存关系失败：",
                    mutation_payload=relationship_payload,
                )
                if outcome is None:
                    return
                if outcome.value is None:
                    validation_receipt = relationship_validation_receipt_for_audit(
                        connection, relation["relationKey"], outcome.event_key,
                    )
                    if validation_receipt is None:
                        self.send_json({"error": "关系保存幂等重放后无法恢复验证回执"}, status=500)
                        return
                    migrated_widgets = []
                else:
                    validation_receipt = outcome.value["validationReceipt"]
                    migrated_widgets = outcome.value["migratedWidgets"]
                response = build_payload(connection)
                response["savedRelationship"] = relation["relationKey"]
                response["relationshipValidationReceipt"] = validation_receipt
                response["committed"] = True
                response["audit"] = outcome.receipt()
                if migrated_widgets:
                    response["relationshipMigrationReceipt"] = {
                        "affectedCount": len(migration_plan),
                        "migratedCount": len(migrated_widgets),
                        "widgets": migrated_widgets,
                    }
                json.dumps(response, ensure_ascii=False)
            refresh_committed_workspace_payload(
                response,
                action_label="关系",
                table_keys=(relation["leftTableKey"], relation["rightTableKey"]),
            )
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
            return
        except Exception as error:
            self.send_json({"error": f"保存关系失败：{error}"}, status=500)
            return
        self.send_json(response)

    def field_profile_history(self) -> None:
        try:
            payload = self.read_json_body()
            field = payload.get("field")
            row_count = payload.get("rowCount")
            if (set(payload) != {"tableKey", "field", "rowCount"}
                    or not isinstance(field, str) or not field.strip() or field == "id"
                    or not isinstance(payload.get("tableKey"), str) or not payload["tableKey"].strip()
                    or type(row_count) is not int or not 0 <= row_count < 2**63):
                raise ValueError("请选择一条历史记录")
            with open_connection(purpose="field-profile-history") as connection:
                table_key = self.resolve_query_table_key(connection, payload.get("tableKey"))
                if table_key != payload.get("tableKey"):
                    raise ValueError("数据源已变化，请刷新后重试")
                profiles = load_cached_field_profiles(connection, table_key, [field], row_count)
            self.send_json({"profile": profiles[0] if profiles else None})
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"读取历史统计失败：{error}"}, status=500)

    def check_source_field(self) -> None:
        operation = None
        try:
            payload = self.read_json_body()
            operation = self.begin_request_operation("field-check", FIELD_PROFILE_ANALYSIS_TIMEOUT_SECONDS, payload)
            if payload.get("scope") != "table" or set(payload) - {"scope", "tableKey", "field", "checks", "operationKey"}:
                raise ValueError("请明确选择单个字段和全表范围")
            checks = validate_field_checks(payload.get("checks"))
            field = payload.get("field")
            table_key = payload.get("tableKey")
            if not isinstance(field, str) or not field.strip() or field == "id" or not isinstance(table_key, str) or not table_key:
                raise ValueError("请选择数据源和一个可检查的字段")
            scope = (active_user_workspace_key(), active_workspace_key())
            identity = ("field-check-v1", table_key, field, *checks)
            operation.progress("resolving", 5, "正在核对检查范围")
            with QUERY_ADMISSION.slot(scope, operation.check_canceled, key=identity):
                cache_key, result = FIELD_CHECK_CACHE.lookup(
                    scope, table_key, json.dumps(identity, ensure_ascii=False).encode("utf-8"), database_cache_fingerprint(),
                )
                cached = result is not None
                if not cached:
                    with open_connection(purpose="field-check") as connection, operation.database_connection(connection):
                        if self.resolve_query_table_key(connection, table_key) != table_key:
                            raise ValueError("数据源已变化，请刷新后重试")
                        expression = ""
                        if field not in table_columns(connection, table_key):
                            calculated = list_calculated_fields(connection, table_key, enabled_only=True)
                            if not any(item.get("name") == field for item in calculated):
                                raise ValueError("字段不存在或不可检查")
                            expression = calculated_field_expression(connection, table_key, field)
                        operation.progress("querying", 15, f"正在检查「{field}」的 {len(checks)} 个项目")
                        stats = field_check_stats(connection, table_key, field, checks, value_expression=expression)
                        operation.check_canceled()
                        result = {"tableKey": table_key, "field": field, "checks": checks, "stats": stats,
                                  "checkedAt": datetime.now().isoformat(timespec="seconds")}
                operation.check_canceled()
                receipt = operation.succeed({"tableKey": table_key, "field": field, "checks": checks,
                                             "rows": result["stats"]["rows"], "cacheHit": cached}, "字段检查完成")
                if not cached:
                    FIELD_CHECK_CACHE.publish(cache_key, result)
            self.send_json({**result, "operation": receipt, "cacheHit": cached})
        except (OperationCanceled, OperationTimedOut, OperationConflict, OperationNotFound) as error:
            self.send_operation_error(error, operation, status=error.http_status)
        except ValueError as error:
            self.send_operation_error(error, operation, status=400)
        except Exception as error:
            self.send_operation_error(error, operation, status=500, prefix="字段检查失败：")

    def analyze_field_profiles(self) -> None:
        operation: OperationContext | None = None
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        try:
            operation = self.begin_request_operation(
                "field-profile-analysis",
                FIELD_PROFILE_ANALYSIS_TIMEOUT_SECONDS,
                payload,
            )
            operation.progress("resolving", 5, "正在核对数据源字段")
            table_ref = str(payload.get("tableKey") or payload.get("moduleKey") or "").strip()
            requested_payload = payload.get("fields")
            if "checks" in payload or "field" in payload or "scope" in payload:
                raise ValueError("单项检查请使用字段检查入口")
            if "fields" in payload and (not isinstance(requested_payload, list) or not requested_payload
                                        or not all(isinstance(field, str) for field in requested_payload)
                                        or not any(field.strip() for field in requested_payload)):
                raise ValueError("请至少选择一个有效字段")
            with QUERY_ADMISSION.slot((active_user_workspace_key(), active_workspace_key()), operation.check_canceled), open_connection(purpose="field-profile-analysis") as connection:
                with operation.database_connection(connection):
                    table_key = self.resolve_query_table_key(connection, table_ref)
                    requested_fields, profiles = analyze_table_fields(
                        connection,
                        table_key,
                        requested_payload,
                        on_analyzing=lambda count: operation.progress("analyzing", 12, f"正在分析 {count} 个字段"),
                        requested_only=payload.get("requestedOnly") is True,
                        before_field=lambda index, field, total: operation.progress(
                            "querying", 12 + int(index * 85 / total),
                            f"正在分析第 {index + 1}/{total} 列「{field}」",
                        ),
                    )
            result = {
                "tableKey": table_key,
                "analyzedFields": requested_fields,
                "fieldProfiles": profiles,
                "analyzedAt": datetime.now().isoformat(timespec="seconds"),
            }
            receipt = operation.succeed({
                "tableKey": table_key,
                "analyzedFieldCount": len(requested_fields),
                "cachedProfileCount": len(profiles),
                "analyzedAt": result["analyzedAt"],
            }, "字段分析完成")
            self.send_json({**result, "operation": receipt})
        except (OperationCanceled, OperationTimedOut, OperationConflict, OperationNotFound) as error:
            self.send_operation_error(error, operation, status=error.http_status)
        except ValueError as error:
            self.send_operation_error(error, operation, status=400)
        except Exception as error:
            self.send_operation_error(error, operation, status=500, prefix="字段分析失败：")

    def auxiliary_templates(self, action: str) -> None:
        if not self.require_owner_role("仅工作区所有者可复用辅助表"):
            return
        try:
            body = self.read_json_body()
            intent = body.get("intent") if isinstance(body, dict) else None
            source_key = intent.get("source") if isinstance(intent, dict) else None
            user, sandbox = active_user_workspace_key(), active_workspace_key()
            if not isinstance(source_key, str) or not source_key or source_key == sandbox:
                raise ValueError("请显式选择另一个来源工作区")
            info, store = resolve_workspace_store(ROOT, DB_PATH, source_key, expected_user_workspace_key=user)
            if (info.get("status"), info.get("userWorkspaceKey"), info.get("key")) != ("active", user, source_key):
                raise ValueError("来源工作区不可用")
            actor = self.request_actor(), self.request_role()
            with connect_workspace_database(store.descriptor, project_root=ROOT, read_only=True,
                                            purpose="auxiliary-source", close_on_context_exit=True) as source, \
                    source.read_snapshot(), open_connection(purpose="auxiliary-target") as db:
                if action == "options":
                    self.send_json({"tables": business_auxiliaries.options(source, db)})
                    return
                if action == "preview":
                    self.send_json(business_auxiliaries.review(source, db, (user, sandbox), intent, actor))
                    return
                token = body.get("token")
                if body.get("confirm") is not True or not isinstance(token, str) or not token or not body.get("requestKey"):
                    raise ValueError("请预演并确认复制所选辅助表")
                spec = self.audit_event_spec(body, request_prefix="auxiliary", object_type="auxiliary-tables",
                    object_key=sandbox, action="copy", details={"sourceWorkspace": source_key,
                    "sourceTables": intent.get("tables"), "talentSource": intent.get("talent"),
                    "reviewDigest": equivalence_digest([intent, token])})

                def copy(target):
                    return business_auxiliaries.review(source, target, (user, sandbox), intent, actor,
                        token=token, request_key=spec.request_key, sync=initialize_auxiliary_talents)

                outcome = self.commit_audited_mutation(db, spec, copy, error_prefix="未复制辅助表：", mutation_payload=body)
                if outcome is None:
                    return
            invalidate_table_query_cache()
            EQUIVALENCE_IDLE.wake((user, sandbox))
            self.send_json({"committed": True, "report": outcome.value, "replayed": outcome.replayed,
                            "audit": outcome.receipt()})
        except (ValueError, TypeError, KeyError) as error:
            self.send_json({"error": str(error), "committed": False}, status=400)

    def business_template(self, action: str) -> None:
        if not self.require_owner_role("仅工作区所有者可预演或套用业务模板"):
            return
        try:
            body = self.read_json_body()
            intent = body.get("intent") if isinstance(body, dict) else None
            if (not isinstance(intent, dict) or set(intent) - {"repairSettlement"} != {"source", "mode", "version"}
                    or ("repairSettlement" in intent and (intent["repairSettlement"] is not True
                        or intent["mode"] != "copy" or intent["version"] != 0))):
                raise ValueError("请指定来源工作区、操作和版本")
            source_key, mode, version = intent["source"], intent["mode"], intent["version"]
            if not isinstance(source_key, str) or not source_key or type(version) is not int or version < 0:
                raise ValueError("来源或版本无效")
            user, sandbox = active_user_workspace_key(), active_workspace_key()
            if mode not in ("publish", "copy") or (mode == "publish" and (source_key != sandbox or version)):
                raise ValueError("只能在当前工作区发布经验版本")
            if mode == "copy" and source_key == sandbox:
                raise ValueError("请选择其他来源工作区")
            info, store = resolve_workspace_store(ROOT, DB_PATH, source_key, expected_user_workspace_key=user)
            if info.get("status") != "active" or info.get("key") != source_key or info.get("userWorkspaceKey") != user:
                raise ValueError("来源工作区不可用")
            with connect_workspace_database(store.descriptor, project_root=ROOT, read_only=True,
                                            purpose="template-source", close_on_context_exit=True) as source, source.read_snapshot():
                head = business_templates.revisions(source)
                if action == "versions":
                    self.send_json({"head": head})
                    return
                model = business_templates.read_source(source, version)
            actor = (self.request_actor(), self.request_role())
            with open_connection(purpose="business-template") as connection:
                if action == "preview":
                    self.send_json(business_templates.review(connection, model, intent, actor))
                    return
                token = body.get("token")
                if body.get("confirm") is not True or not isinstance(token, str) or not token or not body.get("requestKey"):
                    raise ValueError("请先预演并确认本次操作")
                spec = self.audit_event_spec(body, request_prefix="template", object_type="business-template",
                    object_key=sandbox, action=mode,
                    details={"sourceWorkspace": source_key, "revision": version,
                             "reviewDigest": equivalence_digest([intent, token])})
                def install(target):
                    return business_templates.review(target, model, intent, actor, token=token, request_key=spec.request_key)
                outcome = self.commit_audited_mutation(connection, spec, install, error_prefix="模板未应用：",
                                                       mutation_payload=body)
                if outcome is None:
                    return
            invalidate_table_query_cache()
            EQUIVALENCE_IDLE.wake((user, sandbox))
            self.send_json({"committed": True, "report": outcome.value, "replayed": outcome.replayed,
                            "audit": outcome.receipt()})
        except (ValueError, TypeError, KeyError) as error:
            self.send_json({"error": str(error), "committed": False}, status=400)

    def update_field_equivalence(self, preview_only: bool) -> None:
        payload = self.read_json_body()
        intent = payload.get("intent")
        if not isinstance(intent, dict):
            self.send_json({"error": "缺少明确的字段等价操作"}, status=400)
            return
        try:
            with open_connection() as connection:
                if preview_only:
                    self.send_json(equivalence_actions.preview(connection, intent, actor=(self.request_actor(), self.request_role())))
                    return
                token = payload.get("token")
                spec = self.audit_event_spec(payload, request_prefix="field-equivalence", object_type="field-equivalence",
                    object_key=str(intent.get("key") or "industry-template"), action=str(intent.get("action") or ""),
                    details={"intentDigest": equivalence_digest([intent, token])})
                authorize_web_agent_execution_grant(connection, spec, payload)
                outcome = run_audited_mutation(connection, spec, lambda target: equivalence_actions.apply(target, intent, token, actor=(self.request_actor(), self.request_role())))
                connection.commit()
            EQUIVALENCE_IDLE.wake((active_user_workspace_key(), active_workspace_key()))
            self.send_json({"audit": outcome.receipt()})
        except equivalence_actions.ReviewChanged as error:
            self.send_json({"error": str(error)}, status=409)
        except (WebAgentExecutionGrantError, AuditRequestConflict) as error:
            self.send_audited_mutation_error(error, "")
        except (ValueError, TypeError) as error:
            self.send_json({"error": str(error)}, status=400)

    def recommend_relationship_candidates(self) -> None:
        operation: OperationContext | None = None
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        try:
            operation = self.begin_request_operation(
                "relationship-recommendation",
                RELATIONSHIP_RECOMMENDATION_TIMEOUT_SECONDS,
                payload,
            )
            limit = max(1, min(int(payload.get("limit", 40) or 40), 100))
            operation.progress("analyzing", 8, "正在分析可关联字段")
            with QUERY_ADMISSION.slot((active_user_workspace_key(), active_workspace_key()), operation.check_canceled), open_connection(purpose="relationship-recommendation") as connection:
                with operation.database_connection(connection):
                    recommendations = recommend_relationships(connection, limit=limit)
            result = {
                "relationshipRecommendations": recommendations,
                "generatedAt": datetime.now().isoformat(timespec="seconds"),
                "excludedSavedRelationships": True,
            }
            receipt = operation.succeed({
                "recommendationCount": len(recommendations),
                "generatedAt": result["generatedAt"],
                "excludedSavedRelationships": True,
            }, "关系候选推荐完成")
            self.send_json({**result, "operation": receipt})
        except (OperationCanceled, OperationTimedOut, OperationConflict, OperationNotFound) as error:
            self.send_operation_error(error, operation, status=error.http_status)
        except (TypeError, ValueError) as error:
            self.send_operation_error(error, operation, status=400)
        except Exception as error:
            self.send_operation_error(error, operation, status=500, prefix="关系候选推荐失败：")

    def preview_relationship(self) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        if not isinstance(payload, dict):
            self.send_json({"error": "关系预览参数必须是对象"}, status=400)
            return
        try:
            limit = int(payload.get("limit", 20) or 20)
            with open_connection() as connection:
                if "additionalMapping" in payload and set(payload) != {
                    "relationKey", "expectedRelationshipRevision", "additionalMapping",
                }:
                    self.send_json({"error": "试算仅接受一条已保存关系和一组新增字段"}, status=400)
                    return
                try:
                    validate_relationship_edit(connection, payload, payload.get("relationKey"))
                except RelationshipEditConflict as error:
                    self.send_audited_mutation_error(error, "")
                    return
                relation = self.normalize_relationship_payload(connection, payload)
                if "additionalMapping" in payload:
                    response = {"comparison": compare_relationship_mapping(connection, relation, payload["additionalMapping"])}
                elif "effectGroup" in payload:
                    page = relationship_effect_page(connection, relation, payload["effectGroup"], payload.get("offset", 0))
                    response = {"effect": page}
                else:
                    preview = build_relationship_preview(
                        connection,
                        relation["leftTableKey"],
                        relation["rightTableKey"],
                        relation["fieldMappings"],
                        join_type=relation["joinType"],
                        sample_limit=limit,
                        relation_filters=relation["relationFilters"],
                        pre_aggregation=relation["preAggregation"],
                    )
                    response = {"relationshipPreview": preview}
            self.send_json(response)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"预览关系失败：{error}"}, status=500)

    def query_relationship(self) -> None:
        started_at = time.perf_counter()
        operation: OperationContext | None = None
        query_shape: dict[str, Any] = {}
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        try:
            operation = self.begin_request_operation("relationship-query", RELATIONSHIP_QUERY_TIMEOUT_SECONDS, payload)
            payload = dict(payload)
            payload.pop("operationKey", None)
            query_shape = build_query_shape(payload, kind="relationship")
            operation.progress("resolving", 5, "正在解析关系查询")
            limit = int(payload.get("limit", 50) or 50)
            group_fields = payload.get("groupFields", [])
            if not isinstance(group_fields, list):
                raise ValueError("分组字段格式错误")
            filters = payload.get("filters", [])
            if not isinstance(filters, list):
                raise ValueError("筛选条件格式错误")
            measure = payload.get("measure")
            if measure is not None and not isinstance(measure, dict):
                raise ValueError("指标字段格式错误")
            aggregation = str(payload.get("aggregation", "count")).strip() or "count"
            sort_by = str(payload.get("sortBy", "metric")).strip() or "metric"
            sort_direction = str(payload.get("sortDirection", "desc")).strip() or "desc"
            minimum_group_count = int(payload.get("minimumGroupCount", 0) or 0)
            with QUERY_ADMISSION.slot((active_user_workspace_key(), active_workspace_key()), operation.check_canceled), open_connection() as connection:
                with operation.database_connection(connection):
                    relation = self.normalize_relationship_payload(connection, payload)
                    query_shape = build_query_shape(
                        {
                            **payload,
                            "fieldMappings": relation["fieldMappings"],
                            "relationFilters": relation["relationFilters"],
                            "preAggregation": relation["preAggregation"],
                        },
                        kind="relationship",
                    )
                    operation.progress("querying", 20, "正在执行关系预聚合查询")
                    result = build_relationship_query(
                        connection,
                        relation["leftTableKey"],
                        relation["rightTableKey"],
                        relation["fieldMappings"],
                        group_fields=group_fields,
                        measure=measure,
                        aggregation=aggregation,
                        join_type=relation["joinType"],
                        filters=filters,
                        limit=limit,
                        sort_by=sort_by,
                        sort_direction=sort_direction,
                        relation_filters=relation["relationFilters"],
                        pre_aggregation=relation["preAggregation"],
                        minimum_group_count=minimum_group_count,
                    )
            query_receipt = build_query_receipt(
                request_id=operation.operation_key,
                duration_ms=(time.perf_counter() - started_at) * 1000,
                cache_hit=False,
                result=result,
                query_shape=query_shape,
            )
            result["queryReceipt"] = query_receipt
            query_json = _encode_response_json(result)
            receipt = operation.succeed(query_receipt, "跨表查询完成")
        except Exception as error:
            response, status = DashboardHandler.query_error_response(
                self, error, operation, started_at, str(payload.get("relationKey") or ""),
                query_shape, query_kind="relationship",
            )
            self.send_json(response, status=status)
            return
        write_system_event_safely(
            "relationship-query",
            "ok",
            started_at=started_at,
            object_type="relationship",
            object_key=str(payload.get("relationKey") or ""),
            details=query_receipt,
        )
        _send_encoded_json(self, b"".join(_query_response_parts("relationshipQuery", query_json, receipt)))

    def update_relationship(self, relation_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        action = str(payload.get("action", "update")).strip()
        if action != "delete":
            self.send_json({"error": "关系保存请使用 /api/relationships"}, status=400)
            return

        try:
            with open_connection() as connection:
                ensure_relationship_table(connection)
                row = read_relationship_mutation_row(connection, relation_key)
                if row is None:
                    if "expectedRelationshipRevision" in payload:
                        self.send_audited_mutation_error(RelationshipEditConflict(), "")
                        return
                    self.send_json({"error": f"未找到关系：{relation_key}"}, status=404)
                    return
                relationship = project_relationship_mutation_row(row)
                usage = find_relationship_widget_usage(connection, relationship, include_scope=True)
                if usage and not bool(payload.get("force")):
                    self.send_json({
                        "error": f"关系正在被 {len(usage)} 个看板组件使用。确认只删除关系元数据并保留组件独立配置后再继续。",
                        "affectedWidgets": usage,
                        "requiresForce": True,
                    }, status=409)
                    return
                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="relationship-delete",
                    object_type="relationship",
                    object_key=relation_key,
                    action="delete",
                    details={"affectedWidgets": len(usage), "force": bool(payload.get("force"))},
                    source="frontend",
                )
                def delete(target):
                    validate_relationship_edit(target, payload, relation_key, find_relationship_widget_usage, check_views=True)
                    return delete_relationship(target, relation_key)

                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    delete,
                    error_prefix="删除关系失败：",
                )
                if outcome is None:
                    return
                invalidate_table_query_cache(relationship["leftTableKey"], relationship["rightTableKey"])
                response = build_payload(connection)
            refresh_committed_workspace_payload(response, action_label="关系删除")
            response["deletedRelationship"] = relation_key
            response["affectedWidgets"] = usage
            response["audit"] = outcome.receipt()
            self.send_json(response)
        except Exception as error:
            self.send_json({"error": f"删除关系失败：{error}"}, status=500)

    def send_jushuitan_rpa(self) -> None:
        query = urlparse(self.path).query
        run_id = ""
        if query:
            params = dict(item.split("=", 1) if "=" in item else (item, "") for item in query.split("&") if item)
            run_id = unquote(params.get("runId", ""))
        try:
            if run_id:
                run_id = sanitize_run_id(run_id)
            self.send_json({
                "jushuitanRpa": collect_jushuitan_status(
                    run_id,
                    include_continue_token=self.request_role() == "owner",
                ),
            })
        except (ValueError, JushuitanRpaStateError) as error:
            self.send_json({
                "error": str(error),
                "code": getattr(error, "code", "JUSHUITAN_RUN_ID_INVALID"),
            }, status=getattr(error, "http_status", 400))

    def update_jushuitan_rpa_config(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以修改聚水潭导出配置"):
            return
        self.reject_unscoped_jushuitan_config()

    def reject_unscoped_jushuitan_config(self) -> None:
        self.close_connection_with_unread_body()
        self.send_json({
            "error": "聚水潭导出配置尚未迁移到双作用域可信存储，配置写入与任务启动已停用",
            "code": "JUSHUITAN_SCOPED_CONFIG_REQUIRED",
            "committed": False,
        }, status=409)

    def build_jushuitan_command(
        self,
        config_path: Path,
        payload: dict,
        *,
        dry_run: bool = False,
        run_id: str = "",
        manual_dir: Path | None = None,
    ) -> list[str]:
        command = [str(NODE_EXE), str(JUSHUITAN_SCRIPT_PATH), "--config", str(config_path)]
        if dry_run:
            command.append("--dry-run")
        if payload.get("login", True) and not dry_run:
            command.append("--login")
        if payload.get("headless"):
            command.append("--headless")
        if payload.get("keepOpen"):
            command.append("--keep-open")
        if run_id:
            command.extend(["--run-id", run_id])
        if manual_dir is not None:
            command.extend(["--manual-signal-dir", str(manual_dir)])
        manual_timeout = int(payload.get("manualTimeoutMs") or 0)
        if manual_timeout > 0:
            command.extend(["--manual-timeout", str(manual_timeout)])
        output_dir = str(payload.get("outputDir") or "").strip()
        if output_dir:
            command.extend(["--output-dir", output_dir])
        selected_jobs = payload.get("jobs", [])
        if isinstance(selected_jobs, list):
            for job_key in selected_jobs:
                job_key = str(job_key or "").strip()
                if job_key:
                    command.extend(["--job", job_key])
        return command

    def jushuitan_env(self) -> dict:
        env = os.environ.copy()
        env["PLAYWRIGHT_PACKAGE"] = str(PLAYWRIGHT_PACKAGE)
        chrome_exe = find_chrome_executable()
        if chrome_exe:
            env["JUSHUITAN_BROWSER"] = str(chrome_exe)
        return env

    def dry_run_jushuitan_rpa(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以预检聚水潭导出"):
            return
        self.reject_unscoped_jushuitan_config()

    def start_jushuitan_rpa(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以启动聚水潭导出"):
            return
        self.reject_unscoped_jushuitan_config()

    def continue_jushuitan_rpa(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以继续聚水潭导出"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        raw_run_id = str(payload.get("runId") or "")
        raw_token = str(payload.get("token") or "")
        if not raw_run_id or not raw_token:
            self.send_json({"error": "缺少 runId 或 token，无法继续人工步骤"}, status=400)
            return
        try:
            run_id = sanitize_run_id(raw_run_id)
            token = normalize_jushuitan_continue_token(raw_token)
            replayed = continue_jushuitan_manual_step(run_id, token)
            self.send_json({
                "jushuitanRpa": collect_jushuitan_status(
                    run_id,
                    include_continue_token=True,
                ),
                "continuation": {"runId": run_id, "replayed": replayed},
            })
        except JushuitanRpaStateError as error:
            self.send_json({
                "error": f"继续聚水潭导出失败：{error}",
                "code": error.code,
            }, status=error.http_status)
        except ValueError as error:
            self.send_json({
                "error": f"继续聚水潭导出失败：{error}",
                "code": "JUSHUITAN_CONTINUE_INPUT_INVALID",
            }, status=400)
        except Exception as error:
            self.send_json({"error": f"继续聚水潭导出失败：{error}"}, status=500)

    def save_connector(self) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理连接器配置"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        try:
            name = str(payload.get("name", "")).strip()
            if not name:
                raise ValueError("连接器名称不能为空")
            raw_connector_key = str(payload.get("connectorKey", "") or "").strip()
            connector_type = str(payload.get("type") or "").strip().lower() or FILE_CONNECTOR_TYPE
            provider = str(payload.get("provider", "") or "").strip()
            status = normalize_connector_status(str(payload.get("status", "draft") or "draft"))
            config = payload.get("config", {})
            schedule = payload.get("schedule", {})
            if not isinstance(config, dict):
                raise ValueError("连接器配置必须是 JSON 对象")
            if not isinstance(schedule, dict):
                raise ValueError("同步计划必须是 JSON 对象")
            assert_connector_save_allowed(connector_type, schedule)
            request_key = self.audit_request_key(payload, "connector-save")
            audit_payload = {**payload, "requestKey": request_key}
            connector_digest = hashlib.sha256(
                f"{active_user_workspace_key()}|{active_workspace_key()}|{request_key}".encode("utf-8")
            ).hexdigest()[:10]
            connector_key = normalize_connector_key(
                raw_connector_key or f"connector_{connector_digest}"
            )
            timestamp = datetime.now().isoformat(timespec="seconds")
            with closing(open_connection()) as connection:
                ensure_connector_table(connection)
                existing = read_connector_edit_metadata(connection, connector_key)
                sort = int(payload.get("sort") or next_sort(connection, CONNECTOR_TABLE))
                audit_spec = self.audit_event_spec(
                    audit_payload,
                    request_prefix="connector-save",
                    object_type="connector",
                    object_key=connector_key,
                    action="save",
                    details={"type": connector_type, "provider": provider, "status": status},
                    source="frontend",
                )

                def mutation(target: sqlite3.Connection) -> str:
                    upsert_connector_settings(
                        target,
                        connector_key,
                        name=name,
                        connector_type=connector_type,
                        provider=provider,
                        status=status,
                        config=config,
                        schedule=schedule,
                        sort=sort,
                        created_at=existing["创建时间"] if existing else timestamp,
                        updated_at=timestamp,
                    )
                    return connector_key

                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    mutation,
                    error_prefix="保存连接器失败：",
                )
                if outcome is None:
                    return
                response = build_payload(connection)
            refresh_committed_workspace_payload(response, action_label="连接器保存")
            response["savedConnector"] = connector_key
            response["audit"] = outcome.receipt()
            self.send_json(response)
        except ConnectorCapabilityError as error:
            self.send_json(error.payload(), status=409)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"保存连接器失败：{error}"}, status=500)

    def update_connector(self, connector_key: str) -> None:
        if not DashboardHandler.require_owner_role(self, "只有用户工作区所有者可以管理连接器配置"):
            return
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        action = str(payload.get("action", "update")).strip()
        if action != "delete":
            self.send_json({"error": "连接器保存请使用 /api/connectors"}, status=400)
            return

        try:
            with closing(open_connection()) as connection:
                ensure_connector_table(connection)
                if read_connector_delete_key(connection, connector_key) is None:
                    self.send_json({"error": f"未找到连接器：{connector_key}"}, status=404)
                    return
                audit_spec = self.audit_event_spec(
                    payload,
                    request_prefix="connector-delete",
                    object_type="connector",
                    object_key=connector_key,
                    action="delete",
                    details={},
                    source="frontend",
                )
                outcome = self.commit_audited_mutation(
                    connection,
                    audit_spec,
                    lambda target: delete_connector_settings(target, connector_key),
                    error_prefix="删除连接器失败：",
                )
                if outcome is None:
                    return
                response = build_payload(connection)
            refresh_committed_workspace_payload(response, action_label="连接器删除")
            response["deletedConnector"] = connector_key
            response["audit"] = outcome.receipt()
            self.send_json(response)
        except Exception as error:
            self.send_json({"error": f"删除连接器失败：{error}"}, status=500)

    def sync_connector(self, connector_key: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return
        if not isinstance(payload, dict):
            self.send_json({"error": "连接器同步请求必须是 JSON 对象"}, status=400)
            return
        try:
            with closing(open_connection()) as connection:
                connector = load_connector(connection, connector_key)
                request_key = self.audit_request_key(payload, "connector-sync")
                _, connector_store = resolve_workspace_store(
                    ROOT,
                    DB_PATH,
                    active_workspace_key(),
                    expected_user_workspace_key=active_user_workspace_key(),
                )
                prepared_import = prepare_connector_sync(
                    str(connector["connectorKey"]),
                    connection=connection,
                    request_key=request_key,
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                    project_root=ROOT,
                    import_engine=connector_store.import_engine(),
                )
            import_mode = str(prepared_import["action"])
            recovery_snapshot = None
            if import_mode == "replace":
                # prepare_connector_sync durably commits its upload, staging table
                # and plan.  Release that DuckDB connection before copying the
                # checkpointed workspace on Windows, then reopen for the audited
                # business-data transaction below.
                recovery_snapshot = self.automatic_workspace_snapshot(
                    reason="before-connector-replace",
                    request_key=request_key,
                    label=f"连接器替换整表前 · {connector['name']}",
                )
            audit_spec = self.audit_event_spec(
                {**payload, "requestKey": request_key},
                request_prefix="connector-sync",
                object_type="connector",
                object_key=str(connector["connectorKey"]),
                action="sync",
                details={
                    "connectorType": connector["type"],
                    "importMode": import_mode,
                    **({
                        "recoverySnapshotKey": recovery_snapshot["snapshotKey"],
                        "recoverySnapshotDigest": recovery_snapshot["manifestSha256"],
                    } if recovery_snapshot else {}),
                },
                source="frontend",
            )
            with closing(open_connection()) as connection:
                outcome = run_audited_mutation(
                    connection,
                    audit_spec,
                    lambda target: run_connector_sync(
                        str(connector["connectorKey"]),
                        connection=target,
                        request_key=request_key,
                        user_workspace_key=active_user_workspace_key(),
                        workspace_key=active_workspace_key(),
                        project_root=ROOT,
                        prepared=prepared_import,
                    ),
                )
                result = outcome.value or connector_sync_result_for_request(
                    connection,
                    str(connector["connectorKey"]),
                    request_key,
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                )
                # Business data + durable receipt + audit are committed before
                # rebuildable semantic/recommendation post-processing.
                connection.commit()
                enriched_result, postprocess_warnings = complete_connector_sync_postprocess(
                    connection,
                    prepared_import,
                    user_workspace_key=active_user_workspace_key(),
                    workspace_key=active_workspace_key(),
                )
                result["importResult"] = enriched_result
                response = build_payload(connection)
                response["connectorSync"] = result
                response["audit"] = outcome.receipt()
                response["committed"] = True
                if postprocess_warnings:
                    response["warnings"] = [*response.get("warnings", []), *postprocess_warnings]
                if recovery_snapshot:
                    response["recoverySnapshot"] = public_workspace_snapshot(recovery_snapshot)
                json.dumps(response, ensure_ascii=False)
            synced_table_key = str(enriched_result.get("tableKey") or "")
            refresh_committed_workspace_payload(
                response,
                action_label="连接器同步",
                table_keys=(synced_table_key,) if synced_table_key else (),
            )
            self.send_json(response)
        except AuditRequestConflict as error:
            self.send_audited_mutation_error(error, "连接器同步失败：")
        except (
            WorkspaceMutationRequestConflict,
            WorkspaceMutationFailedReplay,
            WorkspaceMutationPendingRepair,
            WorkspaceMutationRepairRequired,
        ) as error:
            self.send_workspace_mutation_error(error)
        except WorkspaceSnapshotError as error:
            self.send_json({
                "error": f"连接器替换整表前未能创建恢复点，同步未执行：{error}",
                "code": "WORKSPACE_SNAPSHOT_REQUIRED",
            }, status=409)
        except ConnectorCapabilityError as error:
            self.send_json(error.payload(), status=409)
        except ImportRuntimeError as error:
            self.send_import_runtime_error(error)
        except ImportValidationError as error:
            payload = {"error": str(error)}
            payload.update(error.details)
            self.send_json(payload, status=error.http_status)
        except ValueError as error:
            self.send_json({"error": str(error)}, status=400)
        except Exception as error:
            self.send_json({"error": f"连接器同步失败：{error}"}, status=500)

    def update_talent_map(self, talent_id: str) -> None:
        try:
            payload = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"error": "JSON 格式错误"}, status=400)
            return

        fields = normalize_talent_map_edit(payload)
        if not fields:
            self.send_json({"error": "请提供达人昵称或视频账号"}, status=400)
            return
        timestamp = datetime.now().isoformat(timespec="seconds")

        with open_connection() as connection:
            ensure_talent_map_sync_columns(connection)
            existing = connection.execute(
                f'SELECT 1 FROM {quote_identifier(TALENT_MAP_TABLE)} WHERE "达人ID" = ?',
                (talent_id,),
            ).fetchone()
            if not existing:
                self.send_json({"error": f"未找到达人ID：{talent_id}"}, status=404)
                return
            audit_spec = self.audit_event_spec(
                payload,
                request_prefix="talent-map-update",
                object_type="talent",
                object_key=talent_id,
                action="update",
                details={"updatedFields": list(fields)},
                source="frontend",
            )
            outcome = self.commit_audited_mutation(
                connection,
                audit_spec,
                lambda target: persist_talent_map_edit(target, talent_id, fields, timestamp),
                error_prefix="保存达人映射失败：",
            )
            if outcome is None:
                return
            response = load_talent_map_row(connection, talent_id)

        response["audit"] = outcome.receipt()
        self.send_json(response)

    def send_json(self, payload, status: int = 200) -> None:
        _send_encoded_json(self, _encode_response_json(payload), status)

    def log_message(self, format, *args):
        timestamp = datetime.now().strftime("%H:%M:%S")
        print(f"[{timestamp}] {self.address_string()} {format % args}")


def _query_response_parts(
    result_key: Literal["tableQuery", "relationshipQuery"], result_json: bytes, receipt: dict[str, Any],
) -> tuple[bytes, ...]:
    return (b'{"', result_key.encode("ascii"), b'":', result_json, b',"operation":', _encode_response_json(receipt), b"}")


def _encode_response_json(payload: Any) -> bytes:
    def encode_native_value(value: Any) -> str:
        if isinstance(value, (date, Decimal)):
            return str(value)
        return json.JSONEncoder().default(value)

    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=encode_native_value).encode("utf-8")


def _send_encoded_json(handler: BaseHTTPRequestHandler, data: bytes, status: int = 200) -> None:
    handler.send_response(status)
    if getattr(handler, "_unread_body", False):
        handler.send_header("Connection", "close")
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-ABCD-Service", "ABCD")
    handler.send_header("X-ABCD-Project-Root-Digest", abcd_project_root_digest(ROOT))
    handler.send_header("X-BI-User-Workspace-Key", active_user_workspace_key())
    handler.send_header("X-BI-Workspace-Key", active_workspace_key())
    handler.end_headers()
    handler.wfile.write(data)


class DashboardHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = True
    max_request_threads = 128
    max_overload_closing_connections = 32
    max_overload_drain_bytes = 64 * 1024
    overload_close_timeout_seconds = 1.0

    def __init__(self, server_address, RequestHandlerClass, bind_and_activate=True):
        host, port = server_address
        self._request_slots = threading.BoundedSemaphore(self.max_request_threads)
        self._overload_closes: dict[socket.socket, tuple[float, int]] = {}
        super().__init__(
            (validated_local_bind_host(host), port),
            RequestHandlerClass,
            bind_and_activate=bind_and_activate,
        )

    def process_request(self, request, client_address):
        if not self._request_slots.acquire(blocking=False):
            self._reject_overloaded_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

    def _reject_overloaded_request(self, request: socket.socket) -> None:
        try:
            request.settimeout(0.1)
            request.sendall(
                b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n"
                b"Retry-After: 1\r\nConnection: close\r\n\r\n"
            )
            request.shutdown(socket.SHUT_WR)
            if len(self._overload_closes) < self.max_overload_closing_connections:
                request.setblocking(False)
                self._overload_closes[request] = (
                    time.monotonic() + self.overload_close_timeout_seconds,
                    self.max_overload_drain_bytes,
                )
                return
        except OSError:
            pass
        self._close_overloaded_request(request)

    def _close_overloaded_request(self, request: socket.socket) -> None:
        self._overload_closes.pop(request, None)
        with suppress(OSError):
            self.close_request(request)

    def service_actions(self) -> None:
        super().service_actions()
        if not self._overload_closes:
            return
        # Keep rejected sockets out of request threads and let the accept loop
        # perform a bounded, nonblocking receive after closing the write side.
        now = time.monotonic()
        for request, (deadline, remaining) in tuple(self._overload_closes.items()):
            if now < deadline:
                try:
                    received = len(request.recv(remaining))
                except BlockingIOError:
                    continue
                except OSError:
                    pass
                else:
                    if 0 < received < remaining:
                        self._overload_closes[request] = (deadline, remaining - received)
                        continue
            self._close_overloaded_request(request)

    def server_close(self) -> None:
        for request in tuple(self._overload_closes):
            self._close_overloaded_request(request)
        super().server_close()

    def get_request(self):
        request, client_address = super().get_request()
        request.settimeout(HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS)
        return request, client_address


LOCAL_BIND_HOSTS = frozenset({"127.0.0.1", "localhost"})
LOCAL_REQUEST_HOSTS = frozenset({*LOCAL_BIND_HOSTS, "::1"})


def validated_local_bind_host(value: str) -> str:
    host = str(value or "").strip().lower()
    if host not in LOCAL_BIND_HOSTS:
        raise argparse.ArgumentTypeError("ABCD 只支持 127.0.0.1/localhost 本机监听")
    return host


def parse_local_http_authority(value: str, *, default_port: int) -> tuple[str, int] | None:
    try:
        parsed = urlparse(f"//{str(value or '').strip()}")
        host = str(parsed.hostname or "").lower()
        if (
            parsed.username is not None
            or parsed.password is not None
            or host not in LOCAL_REQUEST_HOSTS
            or parsed.path
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            return None
        return host, int(parsed.port or default_port)
    except (TypeError, ValueError):
        return None


def parse_local_http_origin(value: str) -> tuple[str, int] | None:
    try:
        parsed = urlparse(str(value or "").strip())
        host = str(parsed.hostname or "").lower()
        if (
            parsed.scheme.lower() != "http"
            or parsed.username is not None
            or parsed.password is not None
            or host not in LOCAL_REQUEST_HOSTS
            or parsed.path not in {"", "/"}
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            return None
        return host, int(parsed.port or 80)
    except (TypeError, ValueError):
        return None


def parse_args():
    parser = argparse.ArgumentParser(description="ABCD 本地智能数据服务")
    parser.add_argument("--host", default="127.0.0.1", type=validated_local_bind_host)
    parser.add_argument("--port", type=int, default=8765)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not DB_PATH.exists():
        raise FileNotFoundError(f"未找到数据库：{DB_PATH}")
    initialize_global_llm_config(ROOT)
    workspace_mutation_startup = recover_pending_workspace_mutations(ROOT, DB_PATH)
    web_agent_startup = initialize_registered_web_agent_services()
    server = DashboardHttpServer((args.host, args.port), DashboardHandler)
    cli_lifecycle_stop = threading.Event()
    cli_lifecycle_worker = threading.Thread(
        target=run_cli_workspace_lifecycle_worker,
        args=(cli_lifecycle_stop,),
        name="abcd-cli-workspace-lifecycle",
        daemon=True,
    )
    cli_lifecycle_worker.start()
    equivalence_worker = threading.Thread(target=EQUIVALENCE_IDLE.run,
        args=(cli_lifecycle_stop, equivalence_business_busy, equivalence_idle_batch), name="abcd-field-equivalence", daemon=True)
    equivalence_worker.start()
    url = f"http://{args.host}:{args.port}/"
    print(f"ABCD 服务已启动：{url}")
    print(
        "工作区变更恢复："
        f"检查 {workspace_mutation_startup['pending']} 个未完成意图，"
        f"收敛 {workspace_mutation_startup['recovered']} 个，"
        f"待人工处理 {len(workspace_mutation_startup['failures'])} 个"
    )
    print(
        "WebAgent 服务："
        f"已检查 {web_agent_startup['initialized']} 个活跃沙盒，"
        f"清算 {web_agent_startup['recovered']} 个中断任务，"
        f"失败 {len(web_agent_startup['failures'])} 个"
    )
    print("按 Ctrl+C 停止服务")
    try:
        server.serve_forever()
    finally:
        cli_lifecycle_stop.set()
        cli_lifecycle_worker.join()
        equivalence_worker.join()
        server.server_close()
        shutdown_web_agent_schedulers()


if __name__ == "__main__":
    main()

from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
import uuid
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from deterministic_json import compact_sorted_json
import storage_migration
import workspace_snapshot_artifacts as snapshot_artifacts
from import_job_schema import (
    IMPORT_EXECUTION_JOB_TABLE,
    IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN,
    IMPORT_REUSABLE_UPLOAD_STATUSES,
    IMPORT_STAGING_TABLE_PATTERN,
    IMPORT_TERMINAL_STATUSES,
    IMPORT_UPLOAD_TABLE,
)
from settings_registry import load_settings_state, save_setting_overrides
from workspace_paths import WORKSPACES_DIRECTORY_NAME, path_is_symlink_or_junction
from workspace_control_store import WorkspaceMutationRequestConflict
from workspace_registry import (
    WorkspaceMutationRepairRequired,
    delete_workspace,
    ensure_workspace_restore_target,
    find_user_workspace,
    load_trusted_workspace_snapshot,
    load_workspace_registry,
    plan_workspace_restore_target,
    resolve_workspace_storage_path,
    run_workspace_registry_mutation,
    set_workspace_status,
    verify_workspace_snapshot,
    workspace_mutation_intent_for_request,
    workspace_snapshot_creation_intent,
    workspace_snapshot_mutation_request_key,
    workspace_settings_context,
)
from workspace_operation_lock import workspace_operation_lifecycle
from workspace_snapshot_lifecycle import (
    WorkspaceSnapshotError,
    safe_snapshot_child,
    snapshot_directory,
    snapshot_root,
    snapshot_scope_directory,
    user_workspace_snapshot_lifecycle,
    validated_snapshot_key,
    workspace_dangerous_operation_lifecycle,
)
from storage_engine import (
    DATABASE_NAMES_BY_ENGINE,
    StorageEngineError,
    WorkspaceStorageDescriptor,
    quote_identifier,
    snapshot_adapter_for_engine,
)
from workspace_database import (
    connect_workspace_database,
    database_table_columns,
    database_table_names,
)


class WorkspaceSnapshotRestoreError(WorkspaceSnapshotError):
    def __init__(
        self,
        message: str,
        *,
        created_workspace: dict[str, Any] | None = None,
        cleanup_error: Exception | None = None,
    ) -> None:
        super().__init__(message)
        self.created_workspace = dict(created_workspace or {})
        self.cleanup_error = cleanup_error


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _is_import_stage_table(value: Any) -> bool:
    return bool(IMPORT_STAGING_TABLE_PATTERN.fullmatch(str(value or "")))


def _require_snapshot_runtime_columns(
    connection: Any,
    storage_engine: str,
    table_name: str,
    required: set[str],
) -> set[str]:
    if storage_engine == "sqlite":
        columns = {
            str(row[1])
            for row in connection.execute(
                f"PRAGMA table_info({quote_identifier(table_name)})"
            ).fetchall()
        }
    else:
        columns = set(database_table_columns(connection, table_name))
    missing = sorted(required - columns)
    if missing:
        raise WorkspaceSnapshotError(
            f"快照运行态净化无法识别 {table_name}：缺少字段 {', '.join(missing)}"
        )
    return columns


def _inspect_snapshot_import_runtime(connection: Any, storage_engine: str) -> dict[str, Any]:
    if storage_engine == "sqlite":
        table_names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
    else:
        table_names = set(database_table_names(connection))
    physical_stages = {name for name in table_names if _is_import_stage_table(name)}
    stage_references = set(physical_stages)
    uploads: list[tuple[str, str, str, str, str, str]] = []
    jobs: list[tuple[str, str]] = []
    pending_preview_cleanup = False

    if IMPORT_UPLOAD_TABLE in table_names:
        _require_snapshot_runtime_columns(
            connection,
            storage_engine,
            IMPORT_UPLOAD_TABLE,
            {"上传令牌", "状态", "暂存表名", "存储路径", "认领任务键", "暂存JSON"},
        )
        uploads = [
            tuple(str(row[index] or "") for index in range(6))
            for row in connection.execute(
                f"SELECT \"上传令牌\", \"状态\", \"暂存表名\", \"存储路径\", "
                f"\"认领任务键\", \"暂存JSON\" "
                f"FROM {quote_identifier(IMPORT_UPLOAD_TABLE)}"
            ).fetchall()
        ]
        stage_references.update(stage for _, _, stage, _, _, _ in uploads if _is_import_stage_table(stage))

    if IMPORT_EXECUTION_JOB_TABLE in table_names:
        job_columns = _require_snapshot_runtime_columns(
            connection,
            storage_engine,
            IMPORT_EXECUTION_JOB_TABLE,
            {"任务键", "上传令牌", "状态", "暂存表名"},
        )
        pending_column = (
            quote_identifier(IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN)
            if IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN in job_columns else "0"
        )
        stored_jobs = connection.execute(
            f'SELECT "状态", "暂存表名", {pending_column} FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)}'
        ).fetchall()
        jobs = [(str(row[0] or ""), str(row[1] or "")) for row in stored_jobs]
        pending_preview_cleanup = any(bool(row[2]) for row in stored_jobs)
        stage_references.update(stage for _, stage in jobs if _is_import_stage_table(stage))

    return {
        "physicalStages": physical_stages,
        "stageReferences": stage_references,
        "uploads": uploads,
        "jobs": jobs,
        "pendingPreviewCleanup": pending_preview_cleanup,
    }


@contextmanager
def _snapshot_sanitizer_connection(
    project_root: Path,
    storage_engine: str,
    database_path: Path,
    *,
    read_only: bool,
):
    if storage_engine == "sqlite":
        try:
            connection = (
                snapshot_artifacts.open_readonly_sqlite_snapshot(database_path)
                if read_only
                else sqlite3.connect(database_path, timeout=30)
            )
            with closing(connection):
                connection.row_factory = sqlite3.Row
                try:
                    yield connection
                    if not read_only:
                        connection.commit()
                except Exception:
                    if not read_only:
                        connection.rollback()
                    raise
        except sqlite3.Error as error:
            raise WorkspaceSnapshotError(f"SQLite 离线快照净化连接失败：{error}") from error
        return
    if storage_engine != "duckdb":
        raise WorkspaceSnapshotError(f"快照运行态净化不支持存储引擎：{storage_engine or '空'}")
    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        database_path,
        "snapshot-sanitizer",
        "snapshot-sanitizer",
    )
    connection = connect_workspace_database(
        descriptor,
        read_only=read_only,
        purpose="query" if read_only else "write",
        project_root=project_root,
        close_on_context_exit=True,
    )
    with connection:
        yield connection


def _sanitize_snapshot_database(
    project_root: Path,
    storage_engine: str,
    database_path: Path,
) -> dict[str, Any]:
    """Remove import-only runtime state from a copied snapshot database.

    The source workspace is never opened here.  Sanitization is transactional on
    the unpublished copy, then reopened and verified before its digest is sealed.
    """

    timestamp = now_text()
    counts = {
        "matchedStageReferences": 0,
        "removedStageTables": 0,
        "terminatedImportJobs": 0,
        "consumedImportUploads": 0,
        "cleanedJobStageReferences": 0,
        "cleanedUploadArtifacts": 0,
    }
    try:
        with _snapshot_sanitizer_connection(
            project_root,
            storage_engine,
            database_path,
            read_only=False,
        ) as connection:
            state = _inspect_snapshot_import_runtime(connection, storage_engine)
            stage_references = set(state["stageReferences"])
            physical_stages = set(state["physicalStages"])
            counts["matchedStageReferences"] = len(stage_references)

            # Stored status literals are exact even when a legacy column uses NOCASE.
            stored_status = 'COALESCE(CAST("状态" AS TEXT), \'\') COLLATE "binary"'

            if any(status not in IMPORT_TERMINAL_STATUSES for status, _ in state["jobs"]):
                job_columns = {
                    "状态", "阶段", "进度", "消息", "计划摘要", "目标版本", "暂存表名",
                    "预演JSON", "结果JSON", "错误JSON", "运行实例键", "取消请求", "更新时间",
                }
                _require_snapshot_runtime_columns(
                    connection,
                    storage_engine,
                    IMPORT_EXECUTION_JOB_TABLE,
                    job_columns | {"任务键"},
                )
                error_json = compact_sorted_json(
                    {
                        "code": "SNAPSHOT_TRANSIENT_IMPORT_REMOVED",
                        "message": "恢复点不包含未完成导入的运行态，请重新选择文件导入",
                    },
                )
                terminal_statuses = tuple(sorted(IMPORT_TERMINAL_STATUSES))
                status_placeholders = ", ".join("?" for _ in terminal_statuses)
                result = connection.execute(
                    f"UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} SET "
                    '"状态" = \'canceled\', "阶段" = \'canceled\', "进度" = 100, '
                    '"消息" = ?, "计划摘要" = \'\', "目标版本" = \'\', "暂存表名" = \'\', '
                    '"预演JSON" = \'{}\', "结果JSON" = \'{}\', "错误JSON" = ?, '
                    '"运行实例键" = \'\', "取消请求" = 1, "更新时间" = ? '
                    f'WHERE {stored_status} NOT IN ({status_placeholders})',
                    ("恢复点已移除未完成导入运行态；请重新选择文件导入", error_json, timestamp, *terminal_statuses),
                )
                counts["terminatedImportJobs"] = result.rowcount

            terminal_stages = sorted({
                stage for status, stage in state["jobs"]
                if status in IMPORT_TERMINAL_STATUSES and stage in stage_references
            })
            # Stay below the legacy SQLite parameter limit without scanning once per receipt.
            for offset in range(0, len(terminal_stages), 500):
                batch = terminal_stages[offset:offset + 500]
                stage_placeholders = ", ".join("?" for _ in batch)
                connection.execute(
                    f"UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} SET "
                    '"暂存表名" = \'\', "更新时间" = ? '
                    f'WHERE "暂存表名" COLLATE "binary" IN ({stage_placeholders})',
                    (timestamp, *batch),
                )
            counts["cleanedJobStageReferences"] = sum(
                1 for _, stage in state["jobs"] if stage in stage_references
            )
            if state["pendingPreviewCleanup"]:
                pending_column = quote_identifier(IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN)
                connection.execute(
                    f"UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} "
                    f"SET {pending_column} = 0 WHERE {pending_column} <> 0"
                )

            if state["uploads"]:
                upload_columns = {
                    "上传令牌", "状态", "存储路径", "认领任务键", "暂存表名", "暂存JSON", "更新时间",
                }
                _require_snapshot_runtime_columns(
                    connection,
                    storage_engine,
                    IMPORT_UPLOAD_TABLE,
                    upload_columns,
                )
                status_placeholders = ", ".join("?" for _ in IMPORT_REUSABLE_UPLOAD_STATUSES)
                connection.execute(
                    f"UPDATE {quote_identifier(IMPORT_UPLOAD_TABLE)} SET "
                    f'"状态" = CASE WHEN {stored_status} IN ({status_placeholders}) '
                    'THEN \'consumed\' ELSE "状态" END, "存储路径" = \'\', "认领任务键" = \'\', '
                    '"暂存表名" = \'\', "暂存JSON" = \'{}\', "更新时间" = ?',
                    (*IMPORT_REUSABLE_UPLOAD_STATUSES, timestamp),
                )
                counts["consumedImportUploads"] = len({
                    upload_token
                    for upload_token, status, _, _, _, _ in state["uploads"]
                    if status in IMPORT_REUSABLE_UPLOAD_STATUSES
                })
                counts["cleanedUploadArtifacts"] = len({
                    upload_token
                    for upload_token, _, stage, path, claimed_job, staging in state["uploads"]
                    if stage or path or claimed_job or staging not in {"", "{}"}
                })

            for stage_table in sorted(physical_stages):
                connection.execute(f"DROP TABLE {quote_identifier(stage_table)}")
            counts["removedStageTables"] = len(physical_stages)

        with _snapshot_sanitizer_connection(
            project_root,
            storage_engine,
            database_path,
            read_only=True,
        ) as verification:
            state = _inspect_snapshot_import_runtime(verification, storage_engine)
            if state["physicalStages"]:
                raise WorkspaceSnapshotError("快照运行态净化后仍包含导入暂存表")
            if state["stageReferences"]:
                raise WorkspaceSnapshotError("快照运行态净化后仍包含导入暂存引用")
            if state["pendingPreviewCleanup"]:
                raise WorkspaceSnapshotError("快照运行态净化后仍包含待执行的预演产物清理")
            if any(
                status not in IMPORT_TERMINAL_STATUSES
                for status, _ in state["jobs"]
            ):
                raise WorkspaceSnapshotError("快照运行态净化后仍包含未终止的导入任务")
            if any(
                status in IMPORT_REUSABLE_UPLOAD_STATUSES
                for _, status, _, _, _, _ in state["uploads"]
            ):
                raise WorkspaceSnapshotError("快照运行态净化后仍包含可复用的导入上传")
            if any(
                stage or path or claimed_job or staging not in {"", "{}"}
                for _, _, stage, path, claimed_job, staging in state["uploads"]
            ):
                raise WorkspaceSnapshotError("快照运行态净化后仍包含导入上传工件引用")
        snapshot_adapter_for_engine(storage_engine, project_root=project_root).validate_database(database_path)
    except WorkspaceSnapshotError:
        raise
    except Exception as error:
        raise WorkspaceSnapshotError(f"快照运行态净化失败：{error}") from error
    return {
        "sanitizerVersion": snapshot_artifacts.SNAPSHOT_RUNTIME_SANITIZER_VERSION,
        "counts": counts,
    }


def automatic_snapshot_request_key(request_key: str, reason: str) -> str:
    """Derive a durable recovery-point request key from the caller's operation key."""
    candidate = f"{request_key}:snapshot:{reason}"
    if len(candidate) <= 200:
        return candidate
    return f"workspace-snapshot-{hashlib.sha256(candidate.encode('utf-8')).hexdigest()}"


def _snapshot_key_for_request(user_workspace_key: str, workspace_key: str, request_key: str) -> str:
    digest = hashlib.sha256(
        f"{user_workspace_key}|{workspace_key}|{request_key}".encode("utf-8")
    ).hexdigest()
    return f"snapshot-{digest[:16]}"


def _cleanup_snapshot_creation_temporaries(scope_directory: Path, snapshot_key: str) -> None:
    key = validated_snapshot_key(snapshot_key, "快照键")
    pattern = re.compile(rf"^\.{re.escape(key)}\.[0-9a-f]{{8}}\.tmp$")
    if not scope_directory.exists():
        return
    for candidate in scope_directory.iterdir():
        if not pattern.fullmatch(candidate.name):
            continue
        safe_candidate = safe_snapshot_child(scope_directory, candidate.name)
        if path_is_symlink_or_junction(safe_candidate) or not safe_candidate.is_dir():
            raise WorkspaceSnapshotError(f"快照创建临时工件不安全：{safe_candidate}")
        shutil.rmtree(safe_candidate)


def _cleanup_snapshot_restore_temporaries(target_database: Path) -> None:
    pattern = re.compile(
        rf"^\.{re.escape(target_database.name)}\.[0-9a-f]{{8}}\.restore\.tmp$"
    )
    parent = target_database.parent
    if not parent.exists():
        return
    for candidate in parent.iterdir():
        if not pattern.fullmatch(candidate.name):
            continue
        if path_is_symlink_or_junction(candidate) or not candidate.is_file():
            raise WorkspaceSnapshotError(f"快照恢复临时工件不安全：{candidate}")
        candidate.unlink()


def _create_workspace_snapshot_once(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    label: str = "",
    reason: str = "manual",
    snapshot_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    offline_legacy_sqlite: bool = False,
    request_key: str,
) -> dict[str, Any]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    normalized_reason = str(reason or "manual").strip() or "manual"
    if len(normalized_reason) > 200:
        raise WorkspaceSnapshotError("快照原因最多 200 个字符")
    provided_label = str(label or "").strip()
    if normalized_reason == "manual" and provided_label and len(provided_label) > 80:
        raise WorkspaceSnapshotError("快照名称最多 80 个字符")
    key = validated_snapshot_key(snapshot_key, "快照键")
    if offline_legacy_sqlite and (
        str(actor or "") != "coding-agent"
        or str(role or "") != "owner"
        or str(source or "") != "coding-agent"
    ):
        raise WorkspaceSnapshotError("SQLite 离线迁移恢复点仅允许 CodingAgent owner 创建")

    with user_workspace_snapshot_lifecycle(project_root, user_key):
        workspace, database_path = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            source_key,
            allow_archived=True,
            expected_user_workspace_key=user_key,
            allow_legacy_sqlite=offline_legacy_sqlite,
        )
        storage_engine = str(workspace.get("storageEngine") or "").strip().lower()
        try:
            snapshot_adapter = snapshot_adapter_for_engine(storage_engine, project_root=project_root)
        except StorageEngineError as error:
            raise WorkspaceSnapshotError(str(error)) from error
        find_user_workspace(project_root, default_db_path, user_key)
        display_label = provided_label or f"{workspace.get('name') or source_key} 快照"
        if len(display_label) > 80:
            display_label = f"{display_label[:79].rstrip()}…"
        scope_directory = snapshot_scope_directory(project_root, user_key, source_key)
        scope_directory.mkdir(parents=True, exist_ok=True)
        _cleanup_snapshot_creation_temporaries(scope_directory, key)
        target_directory = snapshot_directory(project_root, user_key, source_key, key)
        if target_directory.exists():
            existing_manifest, _, existing_digest = snapshot_artifacts.load_verified_snapshot(
                project_root,
                user_key,
                source_key,
                key,
            )
            existing = snapshot_artifacts.public_snapshot_manifest(existing_manifest, existing_digest)
            if (
                existing.get("requestKey") != request_key
                or existing.get("reason") != normalized_reason
                or existing.get("label") != display_label
            ):
                raise WorkspaceSnapshotError(f"快照键已被另一项请求占用：{key}")
            return existing
        temporary = safe_snapshot_child(scope_directory, f".{key}.{uuid.uuid4().hex[:8]}.tmp")
        temporary.mkdir(parents=False, exist_ok=False)
        published = False
        try:
            target_database = temporary / snapshot_adapter.database_name
            if storage_engine == "sqlite":
                snapshot_artifacts.backup_sqlite_snapshot_database(database_path, target_database)
            else:
                try:
                    snapshot_adapter.create_consistent_copy(database_path, target_database)
                except StorageEngineError as error:
                    raise WorkspaceSnapshotError(str(error)) from error
            runtime_sanitizer = _sanitize_snapshot_database(
                project_root,
                storage_engine,
                target_database,
            )
            settings_state = load_settings_state(project_root, default_db_path, user_key, source_key)
            workspace_override = settings_state.get("overrides", {}).get("workspace", {})
            if not isinstance(workspace_override, dict):
                raise WorkspaceSnapshotError("当前工作区设置无法形成快照")
            timestamp = now_text()
            manifest = {
                "schemaVersion": snapshot_artifacts.SNAPSHOT_SCHEMA_VERSION,
                "snapshotKey": key,
                "status": "ready",
                "label": display_label,
                "reason": normalized_reason,
                "requestKey": request_key,
                "scope": {
                    "userWorkspaceKey": user_key,
                    "workspaceKey": source_key,
                    "workspaceName": str(workspace.get("name") or source_key),
                },
                "database": {
                    "engine": storage_engine,
                    "relativePath": snapshot_adapter.database_name,
                    "sha256": snapshot_artifacts.sha256_file(target_database),
                    "sizeBytes": target_database.stat().st_size,
                    "integrityCheck": "ok",
                },
                "runtimeSanitizer": runtime_sanitizer,
                "workspaceSettingsOverride": dict(workspace_override),
                "createdBy": {
                    "actor": str(actor or "system"),
                    "role": str(role or "system"),
                    "source": str(source or "system"),
                },
                "createdAt": timestamp,
            }
            snapshot_artifacts.write_snapshot_manifest(temporary, manifest)
            snapshot_artifacts.publish_snapshot_directory(temporary, target_directory)
            published = True
            published_manifest, _, published_digest = snapshot_artifacts.load_verified_snapshot(
                project_root,
                user_key,
                source_key,
                key,
            )
            return snapshot_artifacts.public_snapshot_manifest(published_manifest, published_digest)
        except Exception:
            cleanup_target = target_directory if published else temporary
            if cleanup_target.exists() and not path_is_symlink_or_junction(cleanup_target):
                shutil.rmtree(cleanup_target)
            raise


def _create_workspace_snapshot_locked(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    label: str = "",
    reason: str = "manual",
    snapshot_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    offline_legacy_sqlite: bool = False,
) -> dict[str, Any]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    stable_request_key = str(request_key or f"workspace-snapshot-{uuid.uuid4().hex}").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise WorkspaceSnapshotError("requestKey 必须为 1-200 个字符")
    key = (
        validated_snapshot_key(snapshot_key, "快照键")
        if snapshot_key
        else _snapshot_key_for_request(user_key, source_key, stable_request_key)
    )
    mutation_request_key = workspace_snapshot_mutation_request_key(
        "create",
        user_key,
        source_key,
        stable_request_key,
    )
    result = run_workspace_registry_mutation(
        project_root,
        request_key=mutation_request_key,
        action="workspace.snapshot.create",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=user_key,
        workspace_key=source_key,
        payload={
            "businessRequestKey": stable_request_key,
            "label": str(label or "").strip(),
            "reason": str(reason or "manual").strip() or "manual",
            "snapshotKey": key,
            "userWorkspaceKey": user_key,
            "workspaceKey": source_key,
            **({"offlineLegacySqlite": True} if offline_legacy_sqlite else {}),
        },
        mutation=lambda: _create_workspace_snapshot_once(
            project_root,
            default_db_path,
            user_key,
            source_key,
            label=label,
            reason=reason,
            snapshot_key=key,
            actor=actor,
            role=role,
            source=source,
            offline_legacy_sqlite=offline_legacy_sqlite,
            request_key=stable_request_key,
        ),
        recovery=lambda _intent: _create_workspace_snapshot_once(
            project_root,
            default_db_path,
            user_key,
            source_key,
            label=label,
            reason=reason,
            snapshot_key=key,
            actor=actor,
            role=role,
            source=source,
            offline_legacy_sqlite=offline_legacy_sqlite,
            request_key=stable_request_key,
        ),
    )
    if not isinstance(result, dict):
        raise WorkspaceSnapshotError("快照创建回执格式错误")
    _cleanup_snapshot_creation_temporaries(snapshot_scope_directory(project_root, user_key, source_key), key)
    verified = verify_workspace_snapshot(project_root, default_db_path, user_key, source_key, key)
    if verified.get("requestKey") != stable_request_key:
        raise WorkspaceSnapshotError("快照创建回执与 requestKey 不一致")
    return verified


def create_workspace_snapshot(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    label: str = "",
    reason: str = "manual",
    snapshot_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    offline_legacy_sqlite: bool = False,
) -> dict[str, Any]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    with workspace_dangerous_operation_lifecycle(project_root, user_key, source_key):
        return _create_workspace_snapshot_locked(
            project_root,
            default_db_path,
            user_key,
            source_key,
            label=label,
            reason=reason,
            snapshot_key=snapshot_key,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
            offline_legacy_sqlite=offline_legacy_sqlite,
        )


def _reconcile_workspace_snapshot_create_intent_locked(
    project_root: Path,
    default_db_path: Path,
    intent: dict[str, Any],
) -> dict[str, Any]:
    """Complete a durable snapshot-create intent after a process interruption."""
    if intent.get("action") != "workspace.snapshot.create":
        raise WorkspaceMutationRepairRequired("快照创建恢复收到不匹配的工作区变更意图", intent)
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    user_key = validated_snapshot_key(payload.get("userWorkspaceKey"), "用户工作区键")
    source_key = validated_snapshot_key(payload.get("workspaceKey"), "工作区键")
    key = validated_snapshot_key(payload.get("snapshotKey"), "快照键")
    business_request_key = str(payload.get("businessRequestKey") or "").strip()
    offline_legacy_sqlite = payload.get("offlineLegacySqlite") is True
    if not business_request_key or len(business_request_key) > 200:
        raise WorkspaceMutationRepairRequired("快照创建意图缺少有效业务 requestKey", intent)
    if (
        intent.get("userWorkspaceKey") != user_key
        or intent.get("workspaceKey") != source_key
        or intent.get("requestKey")
        != workspace_snapshot_mutation_request_key("create", user_key, source_key, business_request_key)
    ):
        raise WorkspaceMutationRepairRequired("快照创建意图的作用域或 requestKey 不一致", intent)

    target_directory = snapshot_directory(project_root, user_key, source_key, key)
    if target_directory.exists():
        try:
            manifest, _, manifest_digest = snapshot_artifacts.load_verified_snapshot(
                project_root,
                user_key,
                source_key,
                key,
            )
        except WorkspaceSnapshotError as error:
            raise WorkspaceMutationRepairRequired("快照创建副作用不完整或已被篡改", intent) from error
        expected_label = str(payload.get("label") or "").strip()
        expected_reason = str(payload.get("reason") or "manual").strip() or "manual"
        if (
            manifest.get("requestKey") != business_request_key
            or manifest.get("reason") != expected_reason
            or (expected_label and manifest.get("label") != expected_label)
        ):
            raise WorkspaceMutationRepairRequired("快照创建结果与耐久意图不一致", intent)
        return snapshot_artifacts.public_snapshot_manifest(manifest, manifest_digest)

    return _create_workspace_snapshot_once(
        project_root,
        default_db_path,
        user_key,
        source_key,
        label=str(payload.get("label") or ""),
        reason=str(payload.get("reason") or "manual"),
        snapshot_key=key,
        actor=str(intent.get("actor") or "system"),
        role=str(intent.get("role") or "system"),
        source=str(intent.get("source") or "system"),
        offline_legacy_sqlite=offline_legacy_sqlite,
        request_key=business_request_key,
    )


def reconcile_workspace_snapshot_create_intent(
    project_root: Path,
    default_db_path: Path,
    intent: dict[str, Any],
) -> dict[str, Any]:
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    user_key = validated_snapshot_key(payload.get("userWorkspaceKey"), "用户工作区键")
    source_key = validated_snapshot_key(payload.get("workspaceKey"), "工作区键")
    with workspace_dangerous_operation_lifecycle(project_root, user_key, source_key):
        return _reconcile_workspace_snapshot_create_intent_locked(
            project_root,
            default_db_path,
            intent,
        )


def find_ready_workspace_snapshot_for_request(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    request_key: str,
    reason: str,
) -> dict[str, Any] | None:
    """Resolve and verify only the recovery point bound to this scoped request."""
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    find_user_workspace(project_root, default_db_path, user_key)
    user_directory = safe_snapshot_child(snapshot_root(project_root), user_key)
    if not user_directory.exists():
        return None
    try:
        source_key = validated_snapshot_key(workspace_key, "工作区键")
    except WorkspaceSnapshotError:
        return None
    if (user_key, source_key) != (user_workspace_key, workspace_key):
        return None
    intent = workspace_snapshot_creation_intent(project_root, user_key, source_key, request_key)
    if intent is None or not isinstance(intent["payload"].get("snapshotKey"), str):
        return None
    try:
        manifest, _, manifest_digest = load_trusted_workspace_snapshot(
            project_root, user_key, source_key, intent["payload"]["snapshotKey"],
        )
    except WorkspaceSnapshotError:
        return None
    if manifest.get("requestKey") != request_key or manifest.get("reason") != reason:
        return None
    return snapshot_artifacts.public_snapshot_manifest(manifest, manifest_digest)


def list_workspace_snapshots(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> list[dict[str, Any]]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    find_user_workspace(project_root, default_db_path, user_key)
    scope_directory = snapshot_scope_directory(project_root, user_key, source_key)
    if not scope_directory.exists():
        return []
    snapshots: list[dict[str, Any]] = []
    for entry in scope_directory.iterdir():
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        try:
            key = validated_snapshot_key(entry.name, "快照键")
            snapshots.append(verify_workspace_snapshot(project_root, default_db_path, user_key, source_key, key))
        except WorkspaceSnapshotError as error:
            snapshots.append(
                {
                    "snapshotKey": entry.name,
                    "status": error.status,
                    "scope": {"userWorkspaceKey": user_key, "workspaceKey": source_key},
                    "error": str(error),
                }
            )
    snapshots.sort(key=lambda item: (str(item.get("createdAt") or ""), str(item.get("snapshotKey") or "")), reverse=True)
    return snapshots


def list_user_workspace_snapshots(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
) -> list[dict[str, Any]]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    find_user_workspace(project_root, default_db_path, user_key)
    user_directory = safe_snapshot_child(snapshot_root(project_root), user_key)
    if not user_directory.exists():
        return []
    snapshots: list[dict[str, Any]] = []
    for workspace_entry in user_directory.iterdir():
        if not workspace_entry.is_dir() or workspace_entry.name.startswith("."):
            continue
        try:
            source_key = validated_snapshot_key(workspace_entry.name, "工作区键")
            snapshots.extend(
                list_workspace_snapshots(
                    project_root,
                    default_db_path,
                    user_key,
                    source_key,
                )
            )
        except WorkspaceSnapshotError as error:
            snapshots.append(
                {
                    "snapshotKey": "",
                    "status": error.status,
                    "scope": {"userWorkspaceKey": user_key, "workspaceKey": workspace_entry.name},
                    "error": str(error),
                }
            )
    snapshots.sort(key=lambda item: (str(item.get("createdAt") or ""), str(item.get("snapshotKey") or "")), reverse=True)
    return snapshots


def _registration_source_workspace_key(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    requested_key: str | None,
) -> str:
    if requested_key:
        workspace, _ = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            requested_key,
            expected_user_workspace_key=user_workspace_key,
        )
        return str(workspace["key"])
    registry = load_workspace_registry(project_root, default_db_path)
    user_workspace = find_user_workspace(project_root, default_db_path, user_workspace_key)
    active = [
        item
        for item in registry.get("workspaces", [])
        if isinstance(item, dict)
        and item.get("userWorkspaceKey") == user_workspace_key
        and item.get("status") == "active"
    ]
    preferred_key = str(user_workspace.get("defaultWorkspaceKey") or "")
    preferred = next((item for item in active if item.get("key") == preferred_key), None)
    selected = preferred or (active[0] if active else None)
    if selected is None:
        raise WorkspaceSnapshotError("当前用户工作区没有可用于注册恢复副本的活动沙盒")
    resolve_workspace_storage_path(
        project_root,
        default_db_path,
        str(selected["key"]),
        expected_user_workspace_key=user_workspace_key,
    )
    return str(selected["key"])


def _derived_request_key(request_key: str | None, suffix: str) -> str | None:
    if not request_key:
        return None
    candidate = f"{str(request_key).strip()}:{suffix}"
    if len(candidate) <= 200:
        return candidate
    return f"snapshot-{hashlib.sha256(candidate.encode('utf-8')).hexdigest()}"


def _cleanup_failed_restore(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    request_key: str | None,
    actor: str,
    role: str,
    source: str,
) -> None:
    archived_workspace = set_workspace_status(
        project_root,
        default_db_path,
        workspace_key,
        "archived",
        expected_user_workspace_key=user_workspace_key,
        request_key=_derived_request_key(request_key, "cleanup-archive"),
        actor=actor,
        role=role,
        source=source,
    )
    delete_workspace(
        project_root,
        default_db_path,
        workspace_key,
        expected_user_workspace_key=user_workspace_key,
        request_key=_derived_request_key(request_key, "cleanup-purge"),
        actor=actor,
        role=role,
        source=source,
        confirmation_name=str(archived_workspace.get("name") or ""),
    )


def _restore_workspace_snapshot_once_locked(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
    new_workspace_name: str,
    *,
    registration_source_workspace_key: str | None = None,
    source_snapshot_engine: str,
    target_storage_engine: str,
    planned_target_workspace_key: str,
    planned_target_database_path: str,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    key = validated_snapshot_key(snapshot_key, "快照键")
    workspace_name = str(new_workspace_name or "").strip()
    if not workspace_name or len(workspace_name) > 80:
        raise WorkspaceSnapshotError("恢复副本名称必须为 1-80 个字符")
    user_workspace = find_user_workspace(project_root, default_db_path, user_key)
    if user_workspace.get("status") != "active":
        raise WorkspaceSnapshotError("用户工作区已归档，不能恢复快照")
    manifest, snapshot_database, manifest_digest = load_trusted_workspace_snapshot(
        project_root,
        user_key,
        source_key,
        key,
    )
    actual_snapshot_engine, _ = snapshot_artifacts.snapshot_engine_and_name(manifest)
    if actual_snapshot_engine != source_snapshot_engine:
        raise WorkspaceMutationRepairRequired("快照恢复意图中的来源引擎与快照不一致")
    if target_storage_engine != "duckdb":
        raise WorkspaceMutationRepairRequired("快照恢复目标必须使用 DuckDB")
    template_key = _registration_source_workspace_key(
        project_root,
        default_db_path,
        user_key,
        registration_source_workspace_key,
    )

    created_workspace: dict[str, Any] | None = None
    try:
        created_workspace = ensure_workspace_restore_target(
            project_root,
            default_db_path,
            workspace_name,
            source_workspace_key=template_key,
            user_workspace_key=user_key,
            restore_snapshot_key=key,
            planned_target_workspace_key=planned_target_workspace_key,
            planned_target_database_path=planned_target_database_path,
            storage_engine=target_storage_engine,
        )
        if created_workspace.get("userWorkspaceKey") != user_key:
            raise WorkspaceSnapshotError("恢复副本注册到了错误的用户工作区")
        if str(created_workspace.get("storageEngine") or "").strip().lower() != target_storage_engine:
            raise WorkspaceMutationRepairRequired("恢复副本注册的存储引擎与耐久目标不一致")
        _, target_database = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            str(created_workspace["key"]),
            expected_user_workspace_key=user_key,
        )
        _cleanup_snapshot_restore_temporaries(target_database)
        temporary_database = target_database.with_name(f".{target_database.name}.{uuid.uuid4().hex[:8]}.restore.tmp")
        try:
            try:
                if source_snapshot_engine == "sqlite":
                    storage_migration.migrate_sqlite_database_to_duckdb(
                        snapshot_database,
                        temporary_database,
                        project_root=project_root,
                    )
                else:
                    snapshot_adapter_for_engine(
                        source_snapshot_engine,
                        project_root=project_root,
                    ).restore_copy(snapshot_database, temporary_database)
                    from trade_history_store import bind_workspace_copy

                    bind_workspace_copy(project_root, temporary_database, user_key, source_key, created_workspace["key"])
                startup_validation = (
                    storage_migration._run_candidate_workspace_startup_schema_migrations(
                        temporary_database,
                        project_root=project_root,
                        user_workspace_key=user_key,
                        workspace_key=str(created_workspace["key"]),
                    )
                )
                candidate_validation = snapshot_adapter_for_engine(
                    target_storage_engine,
                    project_root=project_root,
                ).validate_database(temporary_database)
                bound_startup_validation = (
                    storage_migration._bind_candidate_startup_schema_validation(
                        startup_validation,
                        str(candidate_validation["sha256"]),
                    )
                )
                storage_migration._validate_bound_startup_schema_receipt(
                    bound_startup_validation,
                    candidate_sha256=str(candidate_validation["sha256"]),
                )
            except StorageEngineError as error:
                raise WorkspaceSnapshotError(str(error)) from error
            temporary_database.replace(target_database)
        finally:
            temporary_database.unlink(missing_ok=True)
        workspace_key = str(created_workspace["key"])
        settings_context = workspace_settings_context(project_root, default_db_path, user_key, workspace_key)
        restored_settings = save_setting_overrides(
            project_root,
            default_db_path,
            user_key,
            workspace_key,
            "workspace",
            dict(manifest["workspaceSettingsOverride"]),
        )
        return {
            "workspace": created_workspace,
            "snapshot": snapshot_artifacts.public_snapshot_manifest(manifest, manifest_digest),
            "preExistingWorkspaceOverwritten": False,
            "restoredAt": now_text(),
            "workspaceSettings": {**restored_settings, "context": settings_context},
        }
    except Exception as error:
        if created_workspace is None:
            raise
        cleanup_error: Exception | None = None
        try:
            _cleanup_failed_restore(
                project_root,
                default_db_path,
                user_key,
                str(created_workspace["key"]),
                request_key=request_key,
                actor=actor,
                role=role,
                source=source,
            )
        except Exception as failure:
            cleanup_error = failure
        message = "快照恢复失败；原沙盒未被覆盖"
        if cleanup_error is not None:
            message += "，但新建恢复副本未能完整清理"
            repair_error = WorkspaceMutationRepairRequired(message)
            repair_error.created_workspace = dict(created_workspace)
            repair_error.cleanup_error = cleanup_error
            raise repair_error from error
        raise WorkspaceSnapshotRestoreError(
            message,
            created_workspace=created_workspace,
            cleanup_error=cleanup_error,
        ) from error


def _restore_target_plan_from_payload(
    user_workspace_key: str,
    source_workspace_key: str,
    payload: dict[str, Any],
    *,
    intent: dict[str, Any] | None = None,
) -> tuple[str, str, str, str]:
    target_key = validated_snapshot_key(
        payload.get("plannedTargetWorkspaceKey"),
        "恢复目标工作区键",
    )
    source_key = validated_snapshot_key(source_workspace_key, "工作区键")
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    if target_key == source_key:
        raise WorkspaceMutationRepairRequired("快照恢复目标不能覆盖源工作区", intent)
    source_snapshot_engine = str(payload.get("sourceSnapshotEngine") or "").strip().lower()
    if source_snapshot_engine not in DATABASE_NAMES_BY_ENGINE:
        raise WorkspaceMutationRepairRequired("快照恢复意图中的来源快照引擎无效", intent)
    target_storage_engine = str(payload.get("storageEngine") or "").strip().lower()
    if target_storage_engine != "duckdb":
        raise WorkspaceMutationRepairRequired("快照恢复意图中的目标存储引擎必须为 DuckDB", intent)
    database_name = DATABASE_NAMES_BY_ENGINE[target_storage_engine]
    expected_database_path = (
        Path(WORKSPACES_DIRECTORY_NAME) / user_key / target_key / database_name
    ).as_posix()
    planned_database_path = str(payload.get("plannedTargetDatabasePath") or "").strip()
    if planned_database_path != expected_database_path:
        raise WorkspaceMutationRepairRequired(
            "快照恢复意图中的目标路径与目标键不一致",
            intent,
        )
    return target_key, planned_database_path, source_snapshot_engine, target_storage_engine


def _restore_workspace_snapshot_locked(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
    new_workspace_name: str,
    *,
    registration_source_workspace_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    """Restore while the caller holds the per-user snapshot lifecycle lock."""

    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    key = validated_snapshot_key(snapshot_key, "快照键")
    workspace_name = str(new_workspace_name or "").strip()
    if not workspace_name or len(workspace_name) > 80:
        raise WorkspaceSnapshotError("恢复副本名称必须为 1-80 个字符")
    stable_request_key = str(request_key or f"workspace-snapshot-restore-{uuid.uuid4().hex}").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise WorkspaceSnapshotError("requestKey 必须为 1-200 个字符")
    trusted_manifest, _, _ = load_trusted_workspace_snapshot(
        project_root,
        user_key,
        source_key,
        key,
    )
    source_snapshot_engine, _ = snapshot_artifacts.snapshot_engine_and_name(trusted_manifest)
    target_storage_engine = "duckdb"

    mutation_request_key = workspace_snapshot_mutation_request_key(
        "restore",
        user_key,
        source_key,
        stable_request_key,
    )
    existing_intent = workspace_mutation_intent_for_request(project_root, mutation_request_key)
    requested_registration_source = str(registration_source_workspace_key or "").strip() or None
    if existing_intent is not None:
        if existing_intent.get("action") != "workspace.snapshot.restore":
            raise WorkspaceMutationRequestConflict(
                "requestKey 已用于另一项工作区变更",
                existing_intent,
            )
        existing_payload = (
            existing_intent.get("payload")
            if isinstance(existing_intent.get("payload"), dict)
            else None
        )
        if existing_payload is None:
            raise WorkspaceMutationRepairRequired("快照恢复意图缺少耐久参数", existing_intent)
        recorded_registration_source = (
            str(existing_payload.get("registrationSourceWorkspaceKey") or "").strip() or None
        )
        request_matches = (
            existing_intent.get("actor") == actor
            and existing_intent.get("role") == role
            and existing_intent.get("source") == source
            and existing_intent.get("userWorkspaceKey") == user_key
            and existing_intent.get("workspaceKey") == source_key
            and existing_payload.get("businessRequestKey") == stable_request_key
            and existing_payload.get("newWorkspaceName") == workspace_name
            and existing_payload.get("snapshotKey") == key
            and existing_payload.get("sourceWorkspaceKey") == source_key
            and existing_payload.get("userWorkspaceKey") == user_key
            and str(existing_payload.get("sourceSnapshotEngine") or "") == source_snapshot_engine
            and str(existing_payload.get("storageEngine") or "") == target_storage_engine
            and (
                requested_registration_source is None
                or recorded_registration_source == requested_registration_source
            )
        )
        if not request_matches:
            raise WorkspaceMutationRequestConflict(
                "requestKey 已用于参数不同的快照恢复",
                existing_intent,
            )
        if recorded_registration_source is None:
            raise WorkspaceMutationRepairRequired(
                "快照恢复意图缺少注册来源工作区",
                existing_intent,
            )
        template_key = validated_snapshot_key(recorded_registration_source, "注册来源工作区键")
        (
            planned_target_key,
            planned_target_database_path,
            recorded_snapshot_engine,
            recorded_target_engine,
        ) = _restore_target_plan_from_payload(
            user_key,
            source_key,
            existing_payload,
            intent=existing_intent,
        )
        if (
            recorded_snapshot_engine != source_snapshot_engine
            or recorded_target_engine != target_storage_engine
        ):
            raise WorkspaceMutationRequestConflict(
                "requestKey 已用于存储引擎不同的快照恢复",
                existing_intent,
            )
    else:
        template_key = _registration_source_workspace_key(
            project_root,
            default_db_path,
            user_key,
            requested_registration_source,
        )
        target_plan = plan_workspace_restore_target(
            project_root,
            default_db_path,
            workspace_name,
            source_workspace_key=template_key,
            user_workspace_key=user_key,
            restore_snapshot_key=key,
            storage_engine=target_storage_engine,
        )
        if target_plan.get("userWorkspaceKey") != user_key:
            raise WorkspaceSnapshotError("快照恢复目标规划到了错误的用户工作区")
        planned_target_key = validated_snapshot_key(
            target_plan.get("workspaceKey"),
            "恢复目标工作区键",
        )
        planned_target_database_path = str(target_plan.get("databasePath") or "").strip()

    mutation_payload = {
        "businessRequestKey": stable_request_key,
        "newWorkspaceName": workspace_name,
        "plannedTargetDatabasePath": planned_target_database_path,
        "plannedTargetWorkspaceKey": planned_target_key,
        "registrationSourceWorkspaceKey": template_key,
        "snapshotKey": key,
        "sourceSnapshotEngine": source_snapshot_engine,
        "sourceWorkspaceKey": source_key,
        "storageEngine": target_storage_engine,
        "userWorkspaceKey": user_key,
    }

    with ExitStack() as operation_locks:
        for locked_workspace_key in sorted({source_key, planned_target_key}):
            operation_locks.enter_context(
                workspace_operation_lifecycle(project_root, user_key, locked_workspace_key)
            )

        def restore_once() -> dict[str, Any]:
            return _restore_workspace_snapshot_once_locked(
                project_root,
                default_db_path,
                user_key,
                source_key,
                key,
                workspace_name,
                registration_source_workspace_key=template_key,
                source_snapshot_engine=source_snapshot_engine,
                target_storage_engine=target_storage_engine,
                planned_target_workspace_key=planned_target_key,
                planned_target_database_path=planned_target_database_path,
                request_key=mutation_request_key,
                actor=actor,
                role=role,
                source=source,
            )

        result = run_workspace_registry_mutation(
            project_root,
            request_key=mutation_request_key,
            action="workspace.snapshot.restore",
            actor=actor,
            role=role,
            source=source,
            user_workspace_key=user_key,
            workspace_key=source_key,
            payload=mutation_payload,
            mutation=restore_once,
            recovery=lambda _intent: restore_once(),
        )
        if not isinstance(result, dict):
            raise WorkspaceSnapshotError("快照恢复回执格式错误")
        restored_workspace = result.get("workspace") if isinstance(result.get("workspace"), dict) else {}
        restored_workspace_key = str(restored_workspace.get("key") or "").strip()
        if restored_workspace_key:
            if restored_workspace_key != planned_target_key:
                raise WorkspaceMutationRepairRequired("快照恢复回执与耐久目标不一致")
            _, restored_database = resolve_workspace_storage_path(
                project_root,
                default_db_path,
                restored_workspace_key,
                expected_user_workspace_key=user_key,
            )
            _cleanup_snapshot_restore_temporaries(restored_database)
        return result


def restore_workspace_snapshot(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
    new_workspace_name: str,
    *,
    registration_source_workspace_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    with user_workspace_snapshot_lifecycle(project_root, user_key):
        return _restore_workspace_snapshot_locked(
            project_root,
            default_db_path,
            user_key,
            source_key,
            snapshot_key,
            new_workspace_name,
            registration_source_workspace_key=registration_source_workspace_key,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
        )


def _reconcile_workspace_snapshot_restore_intent_locked(
    project_root: Path,
    default_db_path: Path,
    intent: dict[str, Any],
) -> dict[str, Any]:
    """Idempotently finish a durable snapshot-restore intent after restart."""
    if intent.get("action") != "workspace.snapshot.restore":
        raise WorkspaceMutationRepairRequired("快照恢复收到不匹配的工作区变更意图", intent)
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    user_key = validated_snapshot_key(payload.get("userWorkspaceKey"), "用户工作区键")
    source_key = validated_snapshot_key(payload.get("sourceWorkspaceKey"), "工作区键")
    key = validated_snapshot_key(payload.get("snapshotKey"), "快照键")
    business_request_key = str(payload.get("businessRequestKey") or "").strip()
    mutation_request_key = str(intent.get("requestKey") or "").strip()
    if not business_request_key or len(business_request_key) > 200:
        raise WorkspaceMutationRepairRequired("快照恢复意图缺少有效业务 requestKey", intent)
    if (
        intent.get("userWorkspaceKey") != user_key
        or intent.get("workspaceKey") != source_key
        or mutation_request_key
        != workspace_snapshot_mutation_request_key("restore", user_key, source_key, business_request_key)
    ):
        raise WorkspaceMutationRepairRequired("快照恢复意图的作用域或 requestKey 不一致", intent)
    registration_source_key = validated_snapshot_key(
        payload.get("registrationSourceWorkspaceKey"),
        "注册来源工作区键",
    )
    (
        planned_target_key,
        planned_target_database_path,
        source_snapshot_engine,
        target_storage_engine,
    ) = _restore_target_plan_from_payload(
        user_key,
        source_key,
        payload,
        intent=intent,
    )
    return _restore_workspace_snapshot_once_locked(
        project_root,
        default_db_path,
        user_key,
        source_key,
        key,
        str(payload.get("newWorkspaceName") or ""),
        registration_source_workspace_key=registration_source_key,
        source_snapshot_engine=source_snapshot_engine,
        target_storage_engine=target_storage_engine,
        planned_target_workspace_key=planned_target_key,
        planned_target_database_path=planned_target_database_path,
        request_key=mutation_request_key,
        actor=str(intent.get("actor") or "system"),
        role=str(intent.get("role") or "system"),
        source=str(intent.get("source") or "system"),
    )


def reconcile_workspace_snapshot_restore_intent(
    project_root: Path,
    default_db_path: Path,
    intent: dict[str, Any],
) -> dict[str, Any]:
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    user_key = validated_snapshot_key(payload.get("userWorkspaceKey"), "用户工作区键")
    source_key = validated_snapshot_key(payload.get("sourceWorkspaceKey"), "工作区键")
    planned_target_key, _, _, _ = _restore_target_plan_from_payload(
        user_key,
        source_key,
        payload,
        intent=intent,
    )
    with user_workspace_snapshot_lifecycle(project_root, user_key):
        with ExitStack() as operation_locks:
            for locked_workspace_key in sorted({source_key, planned_target_key}):
                operation_locks.enter_context(
                    workspace_operation_lifecycle(
                        project_root,
                        user_key,
                        locked_workspace_key,
                    )
                )
            result = run_workspace_registry_mutation(
                project_root,
                request_key=str(intent.get("requestKey") or ""),
                action="workspace.snapshot.restore",
                actor=str(intent.get("actor") or "system"),
                role=str(intent.get("role") or "system"),
                source=str(intent.get("source") or "system"),
                user_workspace_key=user_key,
                workspace_key=source_key,
                payload=payload,
                mutation=lambda: _reconcile_workspace_snapshot_restore_intent_locked(
                    project_root,
                    default_db_path,
                    intent,
                ),
                recovery=lambda current_intent: _reconcile_workspace_snapshot_restore_intent_locked(
                    project_root,
                    default_db_path,
                    current_intent,
                ),
            )
            if not isinstance(result, dict):
                raise WorkspaceMutationRepairRequired("快照恢复回执格式错误", intent)
            return result

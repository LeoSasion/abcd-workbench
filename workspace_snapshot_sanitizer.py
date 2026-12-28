"""Remove import runtime state from unpublished workspace copies and recovery points."""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from deterministic_json import compact_sorted_json
import workspace_snapshot_artifacts as snapshot_artifacts
from workspace_snapshot_lifecycle import WorkspaceSnapshotError
from storage_engine import WorkspaceStorageDescriptor, quote_identifier, snapshot_adapter_for_engine
from import_job_schema import (
    IMPORT_EXECUTION_JOB_TABLE,
    IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN,
    IMPORT_REUSABLE_UPLOAD_STATUSES,
    IMPORT_STAGING_TABLE_PATTERN,
    IMPORT_TERMINAL_STATUSES,
    IMPORT_UPLOAD_TABLE,
)
from workspace_database import (
    connect_workspace_database,
    database_table_columns,
    database_table_names,
)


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


def sanitize_snapshot_database(
    project_root: Path,
    storage_engine: str,
    database_path: Path,
) -> dict[str, Any]:
    """Remove import-only runtime state from a copied snapshot database.

    The source workspace is never opened here.  Sanitization is transactional on
    the unpublished copy, then reopened and verified before its digest is sealed.
    """

    timestamp = datetime.now().isoformat(timespec="seconds")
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
                removed = {
                    "code": "SNAPSHOT_TRANSIENT_IMPORT_REMOVED",
                    "message": "恢复点不包含未完成导入的运行态，请重新选择文件导入",
                }
                terminal_statuses = tuple(sorted(IMPORT_TERMINAL_STATUSES))
                status_placeholders = ", ".join("?" for _ in terminal_statuses)
                result = connection.execute(
                    f"UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} SET "
                    '"状态" = \'canceled\', "阶段" = \'canceled\', "进度" = 100, '
                    '"消息" = ?, "计划摘要" = \'\', "目标版本" = \'\', "暂存表名" = \'\', '
                    '"预演JSON" = \'{}\', "结果JSON" = \'{}\', '
                    f'"错误JSON" = CASE WHEN {stored_status} = \'preview-ready\' THEN ? ELSE ? END, '
                    '"运行实例键" = \'\', "取消请求" = 1, "更新时间" = ? '
                    f'WHERE {stored_status} NOT IN ({status_placeholders})',
                    ("恢复点已移除未完成导入运行态；请重新选择文件导入",
                     compact_sorted_json(dict(removed, previewSealed=True)), compact_sorted_json(removed),
                     timestamp, *terminal_statuses),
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

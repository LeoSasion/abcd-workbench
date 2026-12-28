"""WebAgent 运行记录与事件持久化投影。"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Callable, ContextManager, Mapping

from operation_runtime import (
    ACTIVE_STATUSES as ACTIVE_RUN_STATUSES,
    RECEIPT_SCHEMA,
    STATUS_CANCELED as RUN_CANCELED,
    STATUS_CANCELING as RUN_CANCELING,
    STATUS_FAILED as RUN_FAILED,
    STATUS_QUEUED as RUN_QUEUED,
    STATUS_RUNNING as RUN_RUNNING,
    STATUS_SUCCEEDED as RUN_SUCCEEDED,
    STATUS_TIMED_OUT as RUN_TIMED_OUT,
    TERMINAL_STATUSES as TERMINAL_RUN_STATUSES,
    OperationCanceled,
    OperationConflict,
    OperationNotFound,
    OperationTimedOut,
    TaskSpec,
    same_task_idempotency_intent,
)
from sqlite_helpers import quote_identifier
from storage_engine import WorkspaceStorageDescriptor
from stored_json import (
    decode_coerced_json_object_or_empty,
    decode_coerced_json_or_default,
    encode_compact_stored_json,
)
from web_agent.workflow import TERMINAL_STAGES, cancel_workflow, public_workflow
from workspace_database import (
    WorkspaceDatabaseConnection,
    add_database_column,
    connect_workspace_database,
    database_table_columns,
    database_table_exists,
    list_database_indexes,
)


RUN_TABLE = "Agent运行"
EVENT_TABLE = "Agent运行事件"
DUCKDB_SCOPE_IDEMPOTENCY_INDEX = "idx_web_agent_run_subject_scope_idempotency"
LEGACY_DUCKDB_SCOPE_IDEMPOTENCY_INDEX = "idx_web_agent_run_scope_idempotency"
DUCKDB_SCOPE_IDEMPOTENCY_COLUMNS = (
    "用户工作区键",
    "工作区键",
    "操作者",
    "作用域幂等键",
)

RUN_RESTORE_ANCHOR_SCHEMA = "abcd-web-agent-run-restore-anchor/v1"
RESTORABLE_WEB_AGENT_EVENT_TYPES = frozenset({
    "start-request",
    "update-selection",
    "confirm-match",
    "confirm-action",
    "action-result",
})

READ_ONLY_RUN_TYPES = frozenset({
    "web-agent.plan-analysis",
    "web-agent.ask",
    "web-agent.plan",
    "web-agent.match-update",
    "verify",
    "relationship-preview",
    "table-query",
})


class WebAgentRunError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class WebAgentRunCanceled(RuntimeError):
    pass


def now_text() -> str:
    # Deadlines are measured from the persisted creation time, including queueing.
    # Dropping fractional seconds can consume almost a second before dispatch.
    return datetime.now().isoformat(timespec="microseconds")


def _scope_key(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WebAgentRunError("RUN_SCOPE_INVALID", f"任务缺少 {label}", status=400)
    return value.strip()


def _workspace_descriptor(
    database_path: Path | str,
    *,
    user_workspace_key: str = "",
    workspace_key: str = "",
) -> WorkspaceStorageDescriptor:
    path = Path(database_path).resolve()
    if path.suffix.lower() != ".duckdb":
        raise WebAgentRunError(
            "RUN_STORAGE_ENGINE_UNSUPPORTED",
            "WebAgent 正常运行只支持 DuckDB 业务工作区",
            status=500,
        )
    return WorkspaceStorageDescriptor(
        engine="duckdb",
        database_path=path,
        user_workspace_key=str(user_workspace_key or ""),
        workspace_key=str(workspace_key or ""),
    )


def connect(
    database_path: Path | str,
    *,
    user_workspace_key: str = "",
    workspace_key: str = "",
) -> WorkspaceDatabaseConnection:
    return connect_workspace_database(
        _workspace_descriptor(
            database_path,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        ),
        purpose="query",
        project_root=Path(__file__).resolve().parents[1],
    )


@contextmanager
def connection_scope(
    database_path: Path | str,
    *,
    user_workspace_key: str = "",
    workspace_key: str = "",
):
    connection = connect(
        database_path,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
    )
    try:
        yield connection
    finally:
        connection.close()


def _duckdb_scope_idempotency_index_matches(index: Any) -> bool:
    return bool(
        index
        and index.unique
        and index.columns == DUCKDB_SCOPE_IDEMPOTENCY_COLUMNS
    )


def _duckdb_scope_idempotency_index(indexes: Mapping[str, Any]) -> Any | None:
    """Return the existing subject-scoped unique index, regardless of its name.

    SQLite-to-DuckDB copies can retain the legacy index name after its columns
    have already been upgraded.  Replacing that index with an identical index
    under a new name in one DuckDB transaction fails at commit with a spurious
    duplicate-key error.  The uniqueness contract is defined by columns and
    semantics, not by the implementation name.
    """

    for name in (DUCKDB_SCOPE_IDEMPOTENCY_INDEX, LEGACY_DUCKDB_SCOPE_IDEMPOTENCY_INDEX):
        index = indexes.get(name)
        if _duckdb_scope_idempotency_index_matches(index):
            return index
    return None


def _duckdb_run_schema_ready(connection: WorkspaceDatabaseConnection) -> bool:
    required_run_columns = {
        "运行键", "用户工作区键", "工作区键", "操作者", "角色", "会话键", "工作流键", "请求幂等键",
        "作用域幂等键", "任务类型", "状态", "阶段", "进度", "标题", "当前步骤", "请求JSON",
        "任务信封JSON", "超时秒数", "结果JSON", "错误JSON", "取消请求", "事件序号",
        "创建时间", "开始时间", "更新时间", "完成时间",
    }
    required_event_columns = {
        "运行键", "序号", "事件类型", "级别", "阶段", "进度", "消息", "数据JSON", "创建时间",
    }
    if not database_table_exists(connection, RUN_TABLE) or not database_table_exists(connection, EVENT_TABLE):
        return False
    if not required_run_columns <= set(database_table_columns(connection, RUN_TABLE)):
        return False
    if not required_event_columns <= set(database_table_columns(connection, EVENT_TABLE)):
        return False
    indexes = {item.name: item for item in list_database_indexes(connection, RUN_TABLE)}
    event_indexes = {item.name: item for item in list_database_indexes(connection, EVENT_TABLE)}
    event_foreign_key = connection.execute(
        """
        SELECT 1 FROM duckdb_constraints()
        WHERE schema_name = current_schema() AND table_name = ? AND constraint_type = 'FOREIGN KEY'
        LIMIT 1
        """,
        (EVENT_TABLE,),
    ).fetchone()
    canonical_scope_index = indexes.get(DUCKDB_SCOPE_IDEMPOTENCY_INDEX)
    if canonical_scope_index is not None and not _duckdb_scope_idempotency_index_matches(
        canonical_scope_index
    ):
        return False
    scope_index = _duckdb_scope_idempotency_index(indexes)
    return bool(
        scope_index
        and {
            "idx_agent_run_session_updated",
            "idx_agent_run_status_updated",
            "idx_agent_run_operation_scope",
            "idx_agent_run_request_scope",
            "idx_agent_run_subject_session_updated",
            "idx_agent_run_subject_operation_scope",
            "idx_agent_run_subject_request_scope",
        } <= set(indexes)
        and "idx_agent_run_event_created" in event_indexes
        and event_foreign_key is None
    )


def _ensure_duckdb_web_agent_run_tables(connection: WorkspaceDatabaseConnection) -> None:
    if _duckdb_run_schema_ready(connection):
        return
    if connection.in_transaction:
        raise WebAgentRunError(
            "RUN_SCHEMA_MIGRATION_REQUIRES_CLEAN_TRANSACTION",
            "WebAgent 运行表需要升级，但当前 DuckDB 连接已开始业务事务；已拒绝隐式提交。",
            status=503,
        )

    with connection:
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {quote_identifier(RUN_TABLE)} (
                "运行键" TEXT PRIMARY KEY,
                "用户工作区键" TEXT NOT NULL DEFAULT '', "工作区键" TEXT NOT NULL DEFAULT '',
                "操作者" TEXT NOT NULL DEFAULT '', "角色" TEXT NOT NULL DEFAULT '',
                "会话键" TEXT NOT NULL, "工作流键" TEXT NOT NULL, "请求幂等键" TEXT,
                "作用域幂等键" TEXT, "任务类型" TEXT NOT NULL, "状态" TEXT NOT NULL,
                "阶段" TEXT NOT NULL DEFAULT '', "进度" INTEGER, "标题" TEXT NOT NULL DEFAULT '',
                "当前步骤" TEXT NOT NULL DEFAULT '', "请求JSON" TEXT NOT NULL DEFAULT '{{}}',
                "任务信封JSON" TEXT NOT NULL DEFAULT '{{}}', "超时秒数" REAL NOT NULL DEFAULT 120,
                "结果JSON" TEXT NOT NULL DEFAULT '{{}}', "错误JSON" TEXT NOT NULL DEFAULT '{{}}',
                "取消请求" INTEGER NOT NULL DEFAULT 0, "事件序号" INTEGER NOT NULL DEFAULT 0,
                "创建时间" TEXT NOT NULL, "开始时间" TEXT NOT NULL DEFAULT '',
                "更新时间" TEXT NOT NULL, "完成时间" TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {quote_identifier(EVENT_TABLE)} (
                "运行键" TEXT NOT NULL, "序号" INTEGER NOT NULL, "事件类型" TEXT NOT NULL,
                "级别" TEXT NOT NULL DEFAULT 'info', "阶段" TEXT NOT NULL DEFAULT '', "进度" INTEGER,
                "消息" TEXT NOT NULL DEFAULT '', "数据JSON" TEXT NOT NULL DEFAULT '{{}}', "创建时间" TEXT NOT NULL,
                PRIMARY KEY ("运行键", "序号")
            )
            """
        )
        event_foreign_key = connection.execute(
            """
            SELECT 1 FROM duckdb_constraints()
            WHERE schema_name = current_schema() AND table_name = ? AND constraint_type = 'FOREIGN KEY'
            LIMIT 1
            """,
            (EVENT_TABLE,),
        ).fetchone()
        if event_foreign_key is not None:
            replacement = f"{EVENT_TABLE}__without_fk"
            connection.execute(f"DROP TABLE IF EXISTS {quote_identifier(replacement)}")
            connection.execute(
                f"""
                CREATE TABLE {quote_identifier(replacement)} (
                    "运行键" TEXT NOT NULL, "序号" INTEGER NOT NULL, "事件类型" TEXT NOT NULL,
                    "级别" TEXT NOT NULL DEFAULT 'info', "阶段" TEXT NOT NULL DEFAULT '', "进度" INTEGER,
                    "消息" TEXT NOT NULL DEFAULT '', "数据JSON" TEXT NOT NULL DEFAULT '{{}}', "创建时间" TEXT NOT NULL,
                    PRIMARY KEY ("运行键", "序号")
                )
                """
            )
            event_columns = '"运行键", "序号", "事件类型", "级别", "阶段", "进度", "消息", "数据JSON", "创建时间"'
            connection.execute(
                f"INSERT INTO {quote_identifier(replacement)} ({event_columns}) "
                f"SELECT {event_columns} FROM {quote_identifier(EVENT_TABLE)}"
            )
            connection.execute(f"DROP TABLE {quote_identifier(EVENT_TABLE)}")
            connection.execute(f"ALTER TABLE {quote_identifier(replacement)} RENAME TO {quote_identifier(EVENT_TABLE)}")

        additions = {
            "用户工作区键": "TEXT NOT NULL DEFAULT ''",
            "工作区键": "TEXT NOT NULL DEFAULT ''",
            "操作者": "TEXT NOT NULL DEFAULT ''",
            "角色": "TEXT NOT NULL DEFAULT ''",
            "任务信封JSON": "TEXT NOT NULL DEFAULT '{}'",
            "超时秒数": "REAL NOT NULL DEFAULT 120",
            "作用域幂等键": "TEXT",
        }
        existing_columns = set(database_table_columns(connection, RUN_TABLE))
        for name, declaration in additions.items():
            if name not in existing_columns:
                add_database_column(connection, RUN_TABLE, name, declaration)

        indexes = {item.name: item for item in list_database_indexes(connection, RUN_TABLE)}
        canonical_scope_index = indexes.get(DUCKDB_SCOPE_IDEMPOTENCY_INDEX)
        if canonical_scope_index is not None and not _duckdb_scope_idempotency_index_matches(
            canonical_scope_index
        ):
            raise WebAgentRunError(
                "RUN_SCHEMA_MIGRATION_FAILED",
                "WebAgent 运行表 DuckDB 主体作用域幂等索引定义冲突",
                status=500,
            )
        scope_index = _duckdb_scope_idempotency_index(indexes)
        using_legacy_subject_index = bool(
            scope_index
            and scope_index.name == LEGACY_DUCKDB_SCOPE_IDEMPOTENCY_INDEX
        )
        if scope_index is None:
            connection.execute(f'UPDATE {quote_identifier(RUN_TABLE)} SET "作用域幂等键" = NULL')
            connection.execute(
                f"""
                WITH ranked AS (
                    SELECT "运行键", ROW_NUMBER() OVER (
                        PARTITION BY "用户工作区键", "工作区键", "操作者", "请求幂等键"
                        ORDER BY "创建时间" ASC, "运行键" ASC
                    ) AS "幂等顺序"
                    FROM {quote_identifier(RUN_TABLE)}
                    WHERE "请求幂等键" IS NOT NULL AND "请求幂等键" <> ''
                )
                UPDATE {quote_identifier(RUN_TABLE)} SET "作用域幂等键" = "请求幂等键"
                WHERE "运行键" IN (SELECT "运行键" FROM ranked WHERE "幂等顺序" = 1)
                """
            )
            connection.execute(
                f'CREATE UNIQUE INDEX "{DUCKDB_SCOPE_IDEMPOTENCY_INDEX}" '
                f'ON {quote_identifier(RUN_TABLE)} ("用户工作区键", "工作区键", "操作者", "作用域幂等键")'
            )
        # A legacy-named index whose columns already match the subject-scoped
        # contract remains canonical in place.  Creating an identical unique
        # index and dropping this one in the same DuckDB transaction fails only
        # at commit, despite the rows being unique.  A genuine three-column
        # legacy index is removed after the four-column replacement exists.
        if not using_legacy_subject_index:
            connection.execute(f'DROP INDEX IF EXISTS "{LEGACY_DUCKDB_SCOPE_IDEMPOTENCY_INDEX}"')
        connection.execute('DROP INDEX IF EXISTS "idx_agent_run_idempotency"')
        connection.execute('DROP INDEX IF EXISTS "idx_agent_run_scope_idempotency"')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_session_updated" ON {quote_identifier(RUN_TABLE)} ("会话键", "更新时间" DESC)')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_status_updated" ON {quote_identifier(RUN_TABLE)} ("状态", "更新时间" DESC)')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_event_created" ON {quote_identifier(EVENT_TABLE)} ("运行键", "创建时间")')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_operation_scope" ON {quote_identifier(RUN_TABLE)} ("用户工作区键", "工作区键", "运行键")')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_request_scope" ON {quote_identifier(RUN_TABLE)} ("用户工作区键", "工作区键", "请求幂等键")')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_subject_session_updated" ON {quote_identifier(RUN_TABLE)} ("用户工作区键", "工作区键", "操作者", "会话键", "更新时间" DESC)')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_subject_operation_scope" ON {quote_identifier(RUN_TABLE)} ("用户工作区键", "工作区键", "操作者", "运行键")')
        connection.execute(f'CREATE INDEX IF NOT EXISTS "idx_agent_run_subject_request_scope" ON {quote_identifier(RUN_TABLE)} ("用户工作区键", "工作区键", "操作者", "请求幂等键")')
        if not _duckdb_run_schema_ready(connection):
            raise WebAgentRunError(
                "RUN_SCHEMA_MIGRATION_FAILED",
                "WebAgent 运行表 DuckDB 升级后校验未通过",
                status=500,
            )


def ensure_web_agent_run_tables(connection: sqlite3.Connection) -> None:
    if getattr(connection, "engine", "") != "duckdb":
        raise WebAgentRunError(
            "RUN_STORAGE_ENGINE_UNSUPPORTED",
            "WebAgent 正常运行只支持 DuckDB 业务工作区",
            status=500,
        )
    _ensure_duckdb_web_agent_run_tables(connection)
    return



def _normalize_progress(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return max(0, min(100, int(value)))
    except (TypeError, ValueError):
        raise WebAgentRunError("RUN_PROGRESS_INVALID", "任务进度必须是 0-100 的整数", status=400)


def _run_subject(
    actor: Any,
    role: Any,
    task_spec: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    scope = task_spec.get("scope") if isinstance(task_spec, Mapping) else None
    scope = scope if isinstance(scope, Mapping) else {}
    normalized_actor = _scope_key(scope.get("actor") or actor or "system", "actor")
    normalized_role = _scope_key(scope.get("role") or role or "system", "role").lower()
    return normalized_actor, normalized_role


def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
    columns = set(row.keys())
    run_key = str(row["运行键"])
    return {
        "runKey": run_key,
        "operationKey": run_key,
        "userWorkspaceKey": str(row["用户工作区键"] or "") if "用户工作区键" in columns else "",
        "workspaceKey": str(row["工作区键"] or "") if "工作区键" in columns else "",
        "actor": str(row["操作者"] or "") if "操作者" in columns else "",
        "role": str(row["角色"] or "") if "角色" in columns else "",
        "sessionKey": str(row["会话键"]),
        "workflowKey": str(row["工作流键"]),
        "requestId": str(row["请求幂等键"] or ""),
        "kind": str(row["任务类型"]),
        "status": str(row["状态"]),
        "stage": str(row["阶段"] or ""),
        "progress": row["进度"],
        "title": str(row["标题"] or ""),
        "currentStep": str(row["当前步骤"] or ""),
        "request": decode_coerced_json_or_default(row["请求JSON"], {}),
        "taskSpec": decode_coerced_json_or_default(row["任务信封JSON"], {}) if "任务信封JSON" in columns else {},
        "timeoutSeconds": float(row["超时秒数"] or 120) if "超时秒数" in columns else 120,
        "result": decode_coerced_json_or_default(row["结果JSON"], {}),
        "error": decode_coerced_json_or_default(row["错误JSON"], {}),
        "cancelRequested": bool(row["取消请求"]),
        "lastSequence": int(row["事件序号"] or 0),
        "createdAt": str(row["创建时间"]),
        "startedAt": str(row["开始时间"] or ""),
        "updatedAt": str(row["更新时间"]),
        "finishedAt": str(row["完成时间"] or ""),
    }


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "runKey": str(row["运行键"]),
        "sequence": int(row["序号"]),
        "type": str(row["事件类型"]),
        "level": str(row["级别"]),
        "stage": str(row["阶段"] or ""),
        "progress": row["进度"],
        "message": str(row["消息"] or ""),
        "data": decode_coerced_json_or_default(row["数据JSON"], {}),
        "createdAt": str(row["创建时间"]),
    }


def get_run(connection: sqlite3.Connection, run_key: str) -> dict[str, Any] | None:
    ensure_web_agent_run_tables(connection)
    return _read_run(connection, run_key)


def _read_run(connection: sqlite3.Connection, run_key: str) -> dict[str, Any] | None:
    """Read back a row after the caller has prepared this connection's schema."""
    row = connection.execute(
        f"SELECT * FROM {quote_identifier(RUN_TABLE)} WHERE \"运行键\" = ?",
        (str(run_key),),
    ).fetchone()
    return _row_to_run(row) if row else None


def _read_run_for_subject(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any] | None:
    row = connection.execute(
        f"""
        SELECT * FROM {quote_identifier(RUN_TABLE)}
        WHERE "运行键" = ? AND "用户工作区键" = ? AND "工作区键" = ?
          AND "操作者" = ? AND "角色" = ?
        """,
        (run_key, user_workspace_key, workspace_key, actor, role),
    ).fetchone()
    return _row_to_run(row) if row else None


def _read_request_run_for_actor(
    connection: sqlite3.Connection,
    request_id: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
) -> dict[str, Any] | None:
    """Find the oldest row for the durable request identity, before comparing intent."""
    row = connection.execute(
        f"""
        SELECT * FROM {quote_identifier(RUN_TABLE)}
        WHERE "用户工作区键" = ? AND "工作区键" = ?
          AND "操作者" = ? AND "作用域幂等键" = ?
        ORDER BY "创建时间" ASC, "运行键" ASC LIMIT 1
        """,
        (user_workspace_key, workspace_key, actor, request_id),
    ).fetchone()
    return _row_to_run(row) if row else None


def get_scoped_run(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any] | None:
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    normalized_actor, normalized_role = _run_subject(actor, role)
    return _read_run_for_subject(
        connection,
        str(run_key),
        user_workspace_key=normalized_user_workspace_key,
        workspace_key=normalized_workspace_key,
        actor=normalized_actor,
        role=normalized_role,
    )


def read_scoped_session_run(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    session_key: str,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Read the scoped current run and validate its restore ancestry."""
    normalized_run_key = str(run_key or "").strip()
    normalized_session_key = str(session_key or "").strip()
    if not normalized_run_key:
        return None, None
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    normalized_actor, normalized_role = _run_subject(actor, role)

    def read_run(key: str) -> dict[str, Any] | None:
        return _read_run_for_subject(
            connection,
            key,
            user_workspace_key=normalized_user_workspace_key,
            workspace_key=normalized_workspace_key,
            actor=normalized_actor,
            role=normalized_role,
        )
    anchor_run_key = normalized_run_key
    current_run = read_run(anchor_run_key)
    if not normalized_session_key:
        return current_run, None
    workflow_key = ""
    visited: set[str] = set()
    run = current_run
    while True:
        visited.add(normalized_run_key)
        if not run or str(run.get("sessionKey") or "").strip() != normalized_session_key:
            return current_run, None
        run_workflow_key = str(run.get("workflowKey") or "").strip()
        if not run_workflow_key or (workflow_key and run_workflow_key != workflow_key):
            return current_run, None
        workflow_key = run_workflow_key

        request = run.get("request")
        if not isinstance(request, Mapping):
            return current_run, None
        event_type = str(request.get("eventType") or "").strip()
        if event_type not in RESTORABLE_WEB_AGENT_EVENT_TYPES:
            return current_run, None
        request_workflow = request.get("workflowState")
        if isinstance(request_workflow, Mapping):
            request_workflow_key = str(request_workflow.get("workflowKey") or "").strip()
            if request_workflow_key and request_workflow_key != workflow_key:
                return current_run, None
        previous_run_key = str(request.get("previousRunKey") or "").strip()
        if event_type == "start-request":
            if previous_run_key:
                return current_run, None
            return current_run, {
                "schema": RUN_RESTORE_ANCHOR_SCHEMA,
                "sessionKey": normalized_session_key,
                "workflowKey": workflow_key,
                "runKey": anchor_run_key,
            }
        if not previous_run_key or previous_run_key in visited:
            return current_run, None
        normalized_run_key = previous_run_key
        run = read_run(previous_run_key)


def get_scoped_request_run(
    connection: sqlite3.Connection,
    request_id: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any] | None:
    """Return the actor-scoped requestId row so callers can verify its full intent.

    The durable uniqueness key intentionally includes actor but not role.  Querying
    that exact boundary lets the caller distinguish an exact replay from a role or
    payload collision before it performs any live workflow transition.
    """
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    normalized_actor, _ = _run_subject(actor, role)
    normalized_request_id = str(request_id or "").strip()
    if not normalized_request_id:
        return None
    return _read_request_run_for_actor(
        connection,
        normalized_request_id,
        user_workspace_key=normalized_user_workspace_key,
        workspace_key=normalized_workspace_key,
        actor=normalized_actor,
    )


def create_run(
    connection: sqlite3.Connection,
    *,
    session_key: str,
    workflow_key: str,
    kind: str,
    title: str,
    request: Mapping[str, Any] | None = None,
    stage: str = "",
    request_id: str = "",
    timestamp: str | None = None,
    run_key: str = "",
    user_workspace_key: str = "",
    workspace_key: str = "",
    task_spec: Mapping[str, Any] | None = None,
    timeout_seconds: float = 120,
    actor: str = "system",
    role: str = "system",
) -> tuple[dict[str, Any], bool]:
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    normalized_actor, normalized_role = _run_subject(actor, role, task_spec)
    normalized_request_id = str(request_id or "").strip()
    if normalized_request_id:
        existing = _read_request_run_for_actor(
            connection,
            normalized_request_id,
            user_workspace_key=normalized_user_workspace_key,
            workspace_key=normalized_workspace_key,
            actor=normalized_actor,
        )
        if existing:
            return existing, False
    normalized_run_key = str(run_key or "").strip() or f"run_{uuid.uuid4().hex}"
    if _read_run(connection, normalized_run_key):
        raise WebAgentRunError("RUN_KEY_CONFLICT", "运行键已存在")
    created_at = timestamp or now_text()
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(RUN_TABLE)} (
            "运行键", "用户工作区键", "工作区键", "操作者", "角色", "会话键", "工作流键",
            "请求幂等键", "作用域幂等键",
            "任务类型", "状态", "阶段", "进度", "标题", "当前步骤", "请求JSON", "任务信封JSON",
            "超时秒数", "结果JSON", "错误JSON", "取消请求", "事件序号",
            "创建时间", "更新时间"
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{{}}', '{{}}', 0, 0, ?, ?)
        """,
        (
            normalized_run_key, normalized_user_workspace_key, normalized_workspace_key,
            normalized_actor, normalized_role, session_key,
            workflow_key, normalized_request_id or None, normalized_request_id or None,
            kind, RUN_QUEUED, stage, 0, title, "等待开始",
            encode_compact_stored_json(dict(request or {})), encode_compact_stored_json(dict(task_spec or {})),
            max(0.1, float(timeout_seconds)), created_at, created_at,
        ),
    )
    _append_event_locked(
        connection,
        normalized_run_key,
        event_type="queued",
        stage=stage,
        progress=0,
        message="任务已进入队列",
        timestamp=created_at,
    )
    return _read_run(connection, normalized_run_key) or {}, True


def _append_event_locked(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    event_type: str,
    level: str = "info",
    stage: str = "",
    progress: int | None = None,
    message: str = "",
    data: Mapping[str, Any] | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    row = connection.execute(
        f"SELECT \"事件序号\", \"状态\" FROM {quote_identifier(RUN_TABLE)} WHERE \"运行键\" = ?",
        (run_key,),
    ).fetchone()
    if not row:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    sequence = int(row["事件序号"] or 0) + 1
    created_at = timestamp or now_text()
    normalized_progress = _normalize_progress(progress)
    updates = ['"事件序号" = ?', '"更新时间" = ?']
    values: list[Any] = [sequence, created_at]
    if stage:
        updates.append('"阶段" = ?')
        values.append(stage)
    if normalized_progress is not None:
        updates.append('"进度" = ?')
        values.append(normalized_progress)
    if message:
        updates.append('"当前步骤" = ?')
        values.append(message)
    values.append(run_key)
    connection.execute(
        f"UPDATE {quote_identifier(RUN_TABLE)} SET {', '.join(updates)} WHERE \"运行键\" = ?",
        values,
    )
    # DuckDB rejects updating a referenced parent row after a child row exists,
    # even when the primary key itself is unchanged.  Advance the parent state
    # first and insert the event second inside the same transaction.
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(EVENT_TABLE)}
        ("运行键", "序号", "事件类型", "级别", "阶段", "进度", "消息", "数据JSON", "创建时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_key, sequence, event_type, level, stage, normalized_progress, message,
            encode_compact_stored_json(dict(data or {})), created_at,
        ),
    )
    event_row = connection.execute(
        f"SELECT * FROM {quote_identifier(EVENT_TABLE)} WHERE \"运行键\" = ? AND \"序号\" = ?",
        (run_key, sequence),
    ).fetchone()
    return _row_to_event(event_row)


def append_event(connection: sqlite3.Connection, run_key: str, **kwargs: Any) -> dict[str, Any]:
    ensure_web_agent_run_tables(connection)
    with connection:
        return _append_event_locked(connection, run_key, **kwargs)


def mark_running(connection: sqlite3.Connection, run_key: str, *, stage: str = "", message: str = "正在处理") -> dict[str, Any]:
    ensure_web_agent_run_tables(connection)
    timestamp = now_text()
    with connection:
        cursor = connection.execute(
            f"""
            UPDATE {quote_identifier(RUN_TABLE)}
            SET "状态" = ?, "开始时间" = ?, "更新时间" = ?
            WHERE "运行键" = ? AND "状态" = ? AND "取消请求" = 0
            """,
            (RUN_RUNNING, timestamp, timestamp, run_key, RUN_QUEUED),
        )
        if cursor.rowcount != 1:
            current = _read_run(connection, run_key)
            if not current:
                raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
            if current["status"] == RUN_CANCELING or current.get("cancelRequested"):
                raise WebAgentRunCanceled("任务已取消")
            raise WebAgentRunError("RUN_STATE_INVALID", "只有排队中的任务可以开始")
        _append_event_locked(connection, run_key, event_type="started", stage=stage, progress=1, message=message, timestamp=timestamp)
    return _read_run(connection, run_key) or {}


def finish_run(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    result: Mapping[str, Any] | None = None,
    message: str = "任务已完成",
) -> dict[str, Any]:
    current = get_run(connection, run_key)
    if not current:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    if current["status"] in TERMINAL_RUN_STATUSES:
        return current
    timestamp = now_text()
    with connection:
        connection.execute(
            f"""
            UPDATE {quote_identifier(RUN_TABLE)}
            SET "状态" = ?, "进度" = 100, "结果JSON" = ?, "错误JSON" = '{{}}',
                "当前步骤" = ?, "完成时间" = ?, "更新时间" = ?
            WHERE "运行键" = ?
            """,
            (RUN_SUCCEEDED, encode_compact_stored_json(dict(result or {})), message, timestamp, timestamp, run_key),
        )
        _append_event_locked(connection, run_key, event_type="succeeded", stage=current["stage"], progress=100, message=message, timestamp=timestamp)
    return _read_run(connection, run_key) or {}


def fail_run(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    code: str,
    message: str,
    retryable: bool = False,
    requires_review: bool = False,
    details: Mapping[str, Any] | None = None,
    status: str = RUN_FAILED,
) -> dict[str, Any]:
    current = get_run(connection, run_key)
    if not current:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    if current["status"] in TERMINAL_RUN_STATUSES:
        return current
    timestamp = now_text()
    if status not in {RUN_FAILED, RUN_TIMED_OUT}:
        raise WebAgentRunError("RUN_STATE_INVALID", f"不支持的失败终态：{status}")
    error = {
        "code": code,
        "message": message,
        "retryable": retryable,
        "requiresReview": requires_review,
        "details": dict(details or {}),
    }
    with connection:
        connection.execute(
            f"""
            UPDATE {quote_identifier(RUN_TABLE)}
            SET "状态" = ?, "错误JSON" = ?, "当前步骤" = ?, "完成时间" = ?, "更新时间" = ?
            WHERE "运行键" = ?
            """,
            (status, encode_compact_stored_json(error), message, timestamp, timestamp, run_key),
        )
        _append_event_locked(
            connection, run_key, event_type=status, level="error", stage=current["stage"],
            progress=current["progress"], message=message, data=error, timestamp=timestamp,
        )
    return _read_run(connection, run_key) or {}


def _canceled_workflow_result(current: Mapping[str, Any]) -> str | None:
    result = current.get("result") if isinstance(current.get("result"), dict) else {}
    request = current.get("request") if isinstance(current.get("request"), dict) else {}
    workflow = result.get("workflowState")
    if not isinstance(workflow, dict):
        workflow = request.get("workflowState")
    if not isinstance(workflow, dict) or not workflow or workflow.get("stage") in TERMINAL_STAGES:
        return None
    canceled = cancel_workflow(workflow)
    return encode_compact_stored_json({
        **result,
        "workflow": public_workflow(canceled),
        "workflowState": canceled,
    })


def request_cancel(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    update_workflow: bool = False,
) -> dict[str, Any]:
    current = get_run(connection, run_key)
    if not current:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    if current["status"] in TERMINAL_RUN_STATUSES:
        return current
    immediate = current["status"] == RUN_QUEUED
    return _persist_cancel_transition(
        connection,
        current,
        terminal=immediate,
        message="任务已取消" if immediate else "已收到取消请求",
        result_json=_canceled_workflow_result(current) if update_workflow else None,
    )


def mark_canceled(connection: sqlite3.Connection, run_key: str, message: str = "任务已取消") -> dict[str, Any]:
    current = get_run(connection, run_key)
    if not current:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    if current["status"] in TERMINAL_RUN_STATUSES:
        return current
    return _persist_cancel_transition(connection, current, terminal=True, message=message)


def _persist_cancel_transition(
    connection: sqlite3.Connection,
    current: Mapping[str, Any],
    *,
    terminal: bool,
    message: str,
    result_json: str | None = None,
) -> dict[str, Any]:
    run_key = current["runKey"]
    timestamp = now_text()
    with connection:
        connection.execute(
            f"""
            UPDATE {quote_identifier(RUN_TABLE)}
            SET "状态" = ?, "取消请求" = 1, "当前步骤" = ?, "更新时间" = ?,
                "完成时间" = COALESCE(?, "完成时间"), "结果JSON" = COALESCE(?, "结果JSON")
            WHERE "运行键" = ?
            """,
            (
                RUN_CANCELED if terminal else RUN_CANCELING,
                message if terminal else "正在取消",
                timestamp,
                timestamp if terminal else None,
                result_json,
                run_key,
            ),
        )
        _append_event_locked(
            connection, run_key, event_type="canceled" if terminal else "cancel-requested",
            level="warning", stage=current["stage"], progress=current["progress"],
            message=message, timestamp=timestamp,
        )
    return _read_run(connection, run_key) or {}


def list_scoped_runs(
    connection: sqlite3.Connection,
    session_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    normalized_actor, normalized_role = _run_subject(actor, role)
    rows = connection.execute(
        f"""
        SELECT * FROM {quote_identifier(RUN_TABLE)}
        WHERE "用户工作区键" = ? AND "工作区键" = ?
          AND "操作者" = ? AND "角色" = ? AND "会话键" = ?
        ORDER BY "更新时间" DESC LIMIT ?
        """,
        (
            normalized_user_workspace_key,
            normalized_workspace_key,
            normalized_actor,
            normalized_role,
            session_key,
            max(1, min(int(limit), 100)),
        ),
    ).fetchall()
    return [_row_to_run(row) for row in rows]


def summarize_runs(
    connection: sqlite3.Connection,
    *,
    user_workspace_key: str,
    workspace_key: str,
    failure_limit: int = 5,
) -> dict[str, Any]:
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    failure_limit = max(1, min(int(failure_limit), 20))
    # Compare status bytes to preserve exact matching under a DuckDB collation.
    # Mask the error column in the original report order, including timestamp ties.
    rows = connection.execute(
        f"""
        SELECT * EXCLUDE (is_failure) REPLACE (
            CASE WHEN is_failure
                  AND SUM(is_failure::INTEGER) OVER (ROWS UNBOUNDED PRECEDING) <= ?
                 THEN "错误JSON" END AS "错误JSON"
        )
        FROM (
            SELECT "运行键", "任务类型", "状态", "阶段", "标题",
                   "创建时间", "开始时间", "更新时间", "完成时间", "错误JSON",
                   encode(TRY_CAST("状态" AS VARCHAR)) IN (?, ?) AS is_failure
            FROM {quote_identifier(RUN_TABLE)}
            WHERE "用户工作区键" = ? AND "工作区键" = ?
            ORDER BY "更新时间" DESC
        ) AS ordered_runs
        """,
        (
            failure_limit, RUN_FAILED.encode("utf-8"), RUN_TIMED_OUT.encode("utf-8"),
            normalized_user_workspace_key, normalized_workspace_key,
        ),
    ).fetchall()
    by_status: dict[str, int] = {}
    longest_run: dict[str, Any] | None = None
    longest_duration_ms = -1
    recent_failures: list[dict[str, Any]] = []
    now = datetime.now()

    for row in rows:
        status = str(row["状态"])
        by_status[status] = by_status.get(status, 0) + 1
        updated_at = str(row["更新时间"])
        start_text = str(row["开始时间"] or row["创建时间"] or "")
        end_text = str(row["完成时间"] or updated_at)
        try:
            started_at = datetime.fromisoformat(start_text)
            ended_at = now if status in ACTIVE_RUN_STATUSES else datetime.fromisoformat(end_text)
            duration_ms = max(0, int((ended_at - started_at).total_seconds() * 1000))
        except (TypeError, ValueError):
            duration_ms = 0
        if duration_ms > longest_duration_ms:
            longest_duration_ms = duration_ms
            longest_run = {
                "runKey": str(row["运行键"]),
                "kind": str(row["任务类型"]),
                "status": status,
                "stage": str(row["阶段"] or ""),
                "title": str(row["标题"] or ""),
                "durationMs": duration_ms,
                "updatedAt": updated_at,
            }
        if len(recent_failures) < failure_limit and status in {RUN_FAILED, RUN_TIMED_OUT}:
            error = decode_coerced_json_object_or_empty(row["错误JSON"])
            recent_failures.append({
                "runKey": str(row["运行键"]),
                "kind": str(row["任务类型"]),
                "stage": str(row["阶段"] or ""),
                "errorCode": str(error.get("code") or ""),
                "message": str(error.get("message") or "")[:240],
                "retryable": bool(error.get("retryable")),
                "requiresReview": bool(error.get("requiresReview")),
                "updatedAt": updated_at,
            })

    return {
        "total": len(rows),
        "active": sum(by_status.get(status, 0) for status in ACTIVE_RUN_STATUSES),
        "failed": by_status.get(RUN_FAILED, 0),
        "timedOut": by_status.get(RUN_TIMED_OUT, 0),
        "succeeded": by_status.get(RUN_SUCCEEDED, 0),
        "canceled": by_status.get(RUN_CANCELED, 0),
        "byStatus": by_status,
        "longestRun": longest_run,
        "recentFailedStage": recent_failures[0]["stage"] if recent_failures else "",
        "recentFailures": recent_failures,
    }


def update_run_result(
    connection: sqlite3.Connection,
    run_key: str,
    result: Mapping[str, Any],
) -> dict[str, Any]:
    ensure_web_agent_run_tables(connection)
    current = _read_run(connection, run_key)
    if not current:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    with connection:
        connection.execute(
            f"UPDATE {quote_identifier(RUN_TABLE)} SET \"结果JSON\" = ?, \"更新时间\" = ? WHERE \"运行键\" = ?",
            (encode_compact_stored_json(dict(result)), now_text(), run_key),
        )
    return _read_run(connection, run_key) or {}


def list_events(connection: sqlite3.Connection, run_key: str, *, after_sequence: int = 0, limit: int = 500) -> list[dict[str, Any]]:
    ensure_web_agent_run_tables(connection)
    if not _read_run(connection, run_key):
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    rows = connection.execute(
        f"""
        SELECT * FROM {quote_identifier(EVENT_TABLE)}
        WHERE "运行键" = ? AND "序号" > ?
        ORDER BY "序号" ASC LIMIT ?
        """,
        (run_key, max(0, int(after_sequence)), max(1, min(int(limit), 500))),
    ).fetchall()
    return [_row_to_event(row) for row in rows]


def read_scoped_run_update(
    connection: sqlite3.Connection,
    run_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
    after_sequence: int = 0,
    limit: int = 500,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read the current scoped run and its ordered event page."""
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    normalized_actor, normalized_role = _run_subject(actor, role)
    run = _read_run_for_subject(
        connection, str(run_key), user_workspace_key=normalized_user_workspace_key,
        workspace_key=normalized_workspace_key, actor=normalized_actor, role=normalized_role,
    )
    if not run:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    rows = connection.execute(
        f"""
        SELECT r."运行键" AS "作用域运行键", e.*
        FROM {quote_identifier(RUN_TABLE)} AS r
        LEFT JOIN {quote_identifier(EVENT_TABLE)} AS e
          ON e."运行键" = r."运行键" AND e."序号" > ?
        WHERE r."运行键" = ? AND r."用户工作区键" = ? AND r."工作区键" = ?
          AND r."操作者" = ? AND r."角色" = ?
        ORDER BY e."序号" ASC LIMIT ?
        """,
        (
            max(0, int(after_sequence)),
            str(run_key),
            normalized_user_workspace_key,
            normalized_workspace_key,
            normalized_actor,
            normalized_role,
            max(1, min(int(limit), 500)),
        ),
    ).fetchall()
    if not rows:
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到任务", status=404)
    return run, [_row_to_event(row) for row in rows if row["序号"] is not None]


def recover_interrupted_runs(
    connection: sqlite3.Connection,
    *,
    user_workspace_key: str,
    workspace_key: str,
) -> list[dict[str, Any]]:
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    rows = connection.execute(
        f"""
        SELECT * FROM {quote_identifier(RUN_TABLE)}
        WHERE "用户工作区键" = ? AND "工作区键" = ? AND "状态" IN (?, ?, ?)
        """,
        (
            normalized_user_workspace_key,
            normalized_workspace_key,
            RUN_QUEUED,
            RUN_RUNNING,
            RUN_CANCELING,
        ),
    ).fetchall()
    recovered: list[dict[str, Any]] = []
    for row in rows:
        current = _row_to_run(row)
        if current["status"] == RUN_CANCELING:
            recovered.append(mark_canceled(connection, current["runKey"], "服务重启后确认任务已取消"))
            continue
        retryable = current["kind"] in READ_ONLY_RUN_TYPES
        recovered.append(fail_run(
            connection,
            current["runKey"],
            code="RUN_INTERRUPTED_BY_RESTART",
            message="服务重启中断了任务，可重新发起" if retryable else "服务重启中断了写入任务，请检查结果后再操作",
            retryable=retryable,
            requires_review=not retryable,
        ))
    return recovered


def prune_runs(
    connection: sqlite3.Connection,
    *,
    user_workspace_key: str,
    workspace_key: str,
    older_than_days: int = 30,
    keep_per_session: int = 50,
) -> int:
    ensure_web_agent_run_tables(connection)
    normalized_user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
    normalized_workspace_key = _scope_key(workspace_key, "workspaceKey")
    cutoff = (datetime.now() - timedelta(days=max(1, int(older_than_days)))).isoformat(timespec="seconds")
    terminal_statuses = tuple(sorted(TERMINAL_RUN_STATUSES))
    placeholders = ",".join("?" for _ in terminal_statuses)
    candidates = connection.execute(
        f"""
        SELECT "运行键", "会话键", "更新时间",
               ROW_NUMBER() OVER (PARTITION BY "会话键" ORDER BY "更新时间" DESC) AS rn
        FROM {quote_identifier(RUN_TABLE)}
        WHERE "用户工作区键" = ? AND "工作区键" = ? AND "状态" IN ({placeholders})
        """,
        (normalized_user_workspace_key, normalized_workspace_key, *terminal_statuses),
    ).fetchall()
    run_keys = [
        str(row["运行键"])
        for row in candidates
        if int(row["rn"]) > max(1, int(keep_per_session)) and str(row["更新时间"]) < cutoff
    ]
    if not run_keys:
        return 0
    placeholders = ",".join("?" for _ in run_keys)
    with connection:
        connection.execute(f"DELETE FROM {quote_identifier(EVENT_TABLE)} WHERE \"运行键\" IN ({placeholders})", run_keys)
        connection.execute(f"DELETE FROM {quote_identifier(RUN_TABLE)} WHERE \"运行键\" IN ({placeholders})", run_keys)
    return len(run_keys)


def _operation_receipt(run: Mapping[str, Any]) -> dict[str, Any]:
    status = str(run.get("status") or RUN_FAILED)
    started_text = str(run.get("startedAt") or "")
    ended_text = str(run.get("finishedAt") or run.get("updatedAt") or "")
    duration_ms = 0.0
    if started_text:
        try:
            started_at = datetime.fromisoformat(started_text)
            ended_at = datetime.now() if status in ACTIVE_RUN_STATUSES else datetime.fromisoformat(ended_text)
            duration_ms = round(max(0, (ended_at - started_at).total_seconds()) * 1000, 2)
        except (TypeError, ValueError):
            duration_ms = 0.0
    error = run.get("error") if isinstance(run.get("error"), Mapping) else {}
    user_workspace_key = str(run.get("userWorkspaceKey") or "")
    workspace_key = str(run.get("workspaceKey") or "")
    actor = str(run.get("actor") or "")
    role = str(run.get("role") or "")
    return {
        "schema": RECEIPT_SCHEMA,
        "operationKey": str(run.get("runKey") or run.get("operationKey") or ""),
        "runKey": str(run.get("runKey") or run.get("operationKey") or ""),
        "userWorkspaceKey": user_workspace_key,
        "workspaceKey": workspace_key,
        "scope": {
            "userWorkspaceKey": user_workspace_key,
            "workspaceKey": workspace_key,
            "actor": actor,
            "role": role,
        },
        "kind": str(run.get("kind") or "operation"),
        "status": status,
        "stage": str(run.get("stage") or ""),
        "progress": run.get("progress"),
        "message": str(run.get("currentStep") or ""),
        "queuedAt": str(run.get("createdAt") or ""),
        "startedAt": started_text,
        "finishedAt": str(run.get("finishedAt") or "") or None,
        "durationMs": duration_ms,
        "timeoutSeconds": float(run.get("timeoutSeconds") or 120),
        "requestId": str(run.get("requestId") or ""),
        "cancelRequested": bool(run.get("cancelRequested")),
        "cancelable": status in ACTIVE_RUN_STATUSES,
        "lastSequence": int(run.get("lastSequence") or 0),
        "error": dict(error) if error else None,
        "result": dict(run.get("result") or {}),
    }


def _check_run_canceled(run: Mapping[str, Any]) -> None:
    if run.get("cancelRequested") or run["status"] == RUN_CANCELING:
        raise OperationCanceled("任务已取消")
    queued_at = str(run.get("createdAt") or "")
    if queued_at:
        try:
            elapsed = (datetime.now() - datetime.fromisoformat(queued_at)).total_seconds()
        except ValueError:
            elapsed = 0
        if elapsed >= float(run.get("timeoutSeconds") or 120):
            raise OperationTimedOut("任务超时，已停止执行")


def _serialized_workspace_write(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._write_lifecycle():
            result = method(self, *args, **kwargs)
        if isinstance(result, dict) and result.get("status") in TERMINAL_RUN_STATUSES:
            with self._settled:
                self._settled.notify_all()
        return result

    return locked


class WebAgentRunStore:
    """Durable operation Store backed by the existing WebAgent run and event tables."""

    def __init__(
        self,
        database_path: Path | str,
        user_workspace_key: str,
        workspace_key: str,
        *,
        write_lifecycle: Callable[[], ContextManager[Any]] | None = None,
    ) -> None:
        self.database_path = Path(database_path).resolve()
        self.user_workspace_key = _scope_key(user_workspace_key, "userWorkspaceKey")
        self.workspace_key = _scope_key(workspace_key, "workspaceKey")
        self._write_lifecycle = write_lifecycle or nullcontext
        # DuckDB can serve multiple connections in one process, but on Windows
        # racing the last close with a new open from another thread can be
        # mistaken for an external-process file owner.  A durable run store is
        # shared by its scheduler's request and control threads, so serialize
        # each complete short-connection lifetime for this store.  The
        # workspace lifecycle still provides the wider cross-process write
        # boundary; this lock only closes the local open/use/close race.
        self._connection_lock = threading.RLock()
        self._settled = threading.Condition(self._connection_lock)

    @contextmanager
    def _connection_scope(self):
        with self._connection_lock:
            with connection_scope(
                self.database_path,
                user_workspace_key=self.user_workspace_key,
                workspace_key=self.workspace_key,
            ) as connection:
                yield connection

    def _assert_spec_scope(self, spec: TaskSpec) -> None:
        if (
            spec.scope.user_workspace_key != self.user_workspace_key
            or spec.scope.workspace_key != self.workspace_key
        ):
            raise OperationNotFound(f"未找到当前工作区内的操作：{spec.operation_key}")

    def _read_workspace_run(self, connection: WorkspaceDatabaseConnection, operation_key: str) -> dict[str, Any]:
        row = connection.execute(
            f'''SELECT * FROM {quote_identifier(RUN_TABLE)}
            WHERE "运行键" = ? AND "用户工作区键" = ? AND "工作区键" = ?''',
            (str(operation_key), self.user_workspace_key, self.workspace_key),
        ).fetchone()
        if not row:
            raise OperationNotFound(f"未找到当前工作区内的操作：{operation_key}")
        return _row_to_run(row)

    @contextmanager
    def _scoped_run_connection(self, operation_key: str):
        with self._connection_scope() as connection:
            ensure_web_agent_run_tables(connection)
            yield connection, self._read_workspace_run(connection, operation_key)

    def _run(self, operation_key: str) -> dict[str, Any]:
        # submit/context already prepared the schema. Re-read the live scoped row
        # for every probe, without running migrations on a cancellation poll.
        with self._connection_scope() as connection:
            return self._read_workspace_run(connection, operation_key)

    @_serialized_workspace_write
    def submit(self, task_spec: TaskSpec | Mapping[str, Any]) -> tuple["WebAgentRunOperationContext", bool]:
        spec = task_spec if isinstance(task_spec, TaskSpec) else TaskSpec.from_mapping(task_spec)
        self._assert_spec_scope(spec)
        if spec.persistence_policy != "durable":
            raise OperationConflict("WebAgent Run Store 只接受 durable 任务")
        payload = dict(spec.payload)
        metadata = payload.get("_agentRun") if isinstance(payload.get("_agentRun"), Mapping) else payload
        session_key = str(metadata.get("sessionKey") or "").strip()
        workflow_key = str(metadata.get("workflowKey") or "").strip()
        if not session_key or not workflow_key:
            raise OperationConflict("durable WebAgent 任务缺少 sessionKey 或 workflowKey")
        request_payload = payload.get("request") if isinstance(payload.get("request"), Mapping) else {
            key: value for key, value in payload.items() if key != "_agentRun"
        }
        with self._connection_scope() as connection:
            ensure_web_agent_run_tables(connection)
            if spec.request_id:
                existing = _read_request_run_for_actor(
                    connection,
                    spec.request_id,
                    user_workspace_key=self.user_workspace_key,
                    workspace_key=self.workspace_key,
                    actor=str(spec.scope.actor or "system"),
                )
                if existing:
                    stored_spec = existing.get("taskSpec") if isinstance(existing.get("taskSpec"), Mapping) else {}
                    try:
                        stored_task_spec = TaskSpec.from_mapping(stored_spec)
                    except Exception as error:
                        raise OperationConflict("requestId 的既有幂等意图无效") from error
                    if not same_task_idempotency_intent(stored_task_spec, spec):
                        raise OperationConflict("requestId 已用于不同幂等意图")
                    return WebAgentRunOperationContext(self, existing["runKey"]), False
            try:
                with connection:
                    run, created = create_run(
                        connection,
                        run_key=spec.operation_key,
                        user_workspace_key=self.user_workspace_key,
                        workspace_key=self.workspace_key,
                        session_key=session_key,
                        workflow_key=workflow_key,
                        kind=spec.kind,
                        title=str(metadata.get("title") or spec.kind),
                        request=request_payload,
                        stage=str(metadata.get("stage") or ""),
                        request_id=spec.request_id,
                        task_spec=spec.to_dict(),
                        timeout_seconds=spec.timeout_seconds,
                        actor=spec.scope.actor,
                        role=spec.scope.role,
                    )
            except WebAgentRunError as error:
                if error.code == "RUN_KEY_CONFLICT":
                    raise OperationConflict(str(error)) from error
                raise
        return WebAgentRunOperationContext(self, run["runKey"]), created

    def context(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> "WebAgentRunOperationContext":
        if str(user_workspace_key) != self.user_workspace_key or str(workspace_key) != self.workspace_key:
            raise OperationNotFound(f"未找到当前工作区内的操作：{operation_key}")
        with self._connection_scope() as connection:
            run = get_scoped_run(
                connection,
                operation_key,
                user_workspace_key=self.user_workspace_key,
                workspace_key=self.workspace_key,
                actor=actor,
                role=role,
            )
        if not run:
            raise OperationNotFound(f"未找到当前主体内的操作：{operation_key}")
        return WebAgentRunOperationContext(self, str(operation_key))

    @_serialized_workspace_write
    def start(self, operation_key: str, *, stage: str = "", message: str = "正在处理") -> dict[str, Any]:
        with self._scoped_run_connection(operation_key) as (connection, current):
            if current["status"] == RUN_QUEUED:
                _check_run_canceled(current)
            try:
                return _operation_receipt(mark_running(connection, operation_key, stage=stage, message=message))
            except WebAgentRunCanceled as error:
                raise OperationCanceled(str(error)) from error

    @_serialized_workspace_write
    def progress(
        self,
        operation_key: str,
        *,
        stage: str,
        progress: int | None,
        message: str,
        data: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._scoped_run_connection(operation_key) as (connection, current):
            if current["status"] == RUN_TIMED_OUT and not current.get("cancelRequested"):
                raise OperationTimedOut("任务超时，已停止执行")
            _check_run_canceled(current)
            append_event(
                connection,
                operation_key,
                event_type="progress",
                stage=stage,
                progress=progress,
                message=message,
                data=data,
            )
            return _operation_receipt(self._read_workspace_run(connection, operation_key))

    @_serialized_workspace_write
    def succeed(
        self,
        operation_key: str,
        result: Mapping[str, Any] | None = None,
        message: str = "任务已完成",
    ) -> dict[str, Any]:
        with self._scoped_run_connection(operation_key) as (connection, current):
            _check_run_canceled(current)
            return _operation_receipt(finish_run(connection, operation_key, result=result, message=message))

    @_serialized_workspace_write
    def fail(
        self,
        operation_key: str,
        error: Exception,
        result: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._scoped_run_connection(operation_key) as (connection, _):
            if isinstance(error, OperationCanceled):
                return _operation_receipt(mark_canceled(connection, operation_key, str(error) or "任务已取消"))
            status = RUN_TIMED_OUT if isinstance(error, OperationTimedOut) else RUN_FAILED
            code = str(getattr(error, "code", "RUN_EXECUTION_FAILED"))
            default_retryable = status == RUN_TIMED_OUT or code == "RUN_EXECUTION_FAILED"
            if result:
                update_run_result(connection, operation_key, result)
            return _operation_receipt(fail_run(
                connection,
                operation_key,
                code=code,
                message=str(error) or "任务执行失败",
                retryable=bool(getattr(error, "retryable", default_retryable)),
                requires_review=bool(getattr(error, "requires_review", False)),
                details=getattr(error, "details", {}),
                status=status,
            ))

    @_serialized_workspace_write
    def cancel(self, operation_key: str, *, update_workflow: bool = False) -> dict[str, Any]:
        with self._scoped_run_connection(operation_key) as (connection, _):
            return _operation_receipt(request_cancel(connection, operation_key, update_workflow=update_workflow))

    def events(self, operation_key: str, after_sequence: int = 0) -> list[dict[str, Any]]:
        with self._scoped_run_connection(operation_key) as (connection, _):
            events = list_events(connection, operation_key, after_sequence=after_sequence)
        return [{**event, "operationKey": event["runKey"]} for event in events]

    @_serialized_workspace_write
    def recover(self) -> list[dict[str, Any]]:
        with self._connection_scope() as connection:
            return [
                _operation_receipt(run)
                for run in recover_interrupted_runs(
                    connection,
                    user_workspace_key=self.user_workspace_key,
                    workspace_key=self.workspace_key,
                )
            ]

    @_serialized_workspace_write
    def prune(self) -> int:
        with self._connection_scope() as connection:
            return prune_runs(
                connection,
                user_workspace_key=self.user_workspace_key,
                workspace_key=self.workspace_key,
            )


@dataclass(frozen=True)
class WebAgentRunOperationContext:
    store: WebAgentRunStore
    operation_key: str

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.store.user_workspace_key, self.store.workspace_key, self.operation_key

    @property
    def task_spec(self) -> TaskSpec:
        run = self.store._run(self.operation_key)
        stored = run.get("taskSpec") if isinstance(run.get("taskSpec"), Mapping) else {}
        if stored:
            return TaskSpec.from_mapping(stored)
        return TaskSpec.create(
            operation_key=self.operation_key,
            user_workspace_key=self.store.user_workspace_key,
            workspace_key=self.store.workspace_key,
            kind=str(run.get("kind") or "operation"),
            payload=run.get("request") or {},
            timeout_seconds=float(run.get("timeoutSeconds") or 120),
            persistence_policy="durable",
            request_id=str(run.get("requestId") or ""),
            actor=str(run.get("actor") or ""),
            role=str(run.get("role") or ""),
        )

    def public(self) -> dict[str, Any]:
        return _operation_receipt(self.store._run(self.operation_key))

    def events(self, after_sequence: int = 0) -> list[dict[str, Any]]:
        return self.store.events(self.operation_key, after_sequence)

    def start(self) -> dict[str, Any]:
        metadata = self.task_spec.payload.get("_agentRun")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        return self.store.start(
            self.operation_key,
            stage=str(metadata.get("stage") or ""),
            message=str(metadata.get("startMessage") or "正在处理"),
        )

    def cancel(self) -> dict[str, Any]:
        return self.store.cancel(self.operation_key)

    def request_workflow_cancel(self) -> dict[str, Any]:
        return self.store.cancel(self.operation_key, update_workflow=True)

    def wait(self, timeout: float | None = None) -> dict[str, Any]:
        deadline = None if timeout is None else time.monotonic() + max(0, float(timeout))
        # Read and subscribe under the same lock. Wait releases it, so a poller
        # cannot keep reopening DuckDB ahead of the worker trying to settle.
        with self.store._settled:
            while True:
                receipt = self.public()
                if receipt["status"] in TERMINAL_RUN_STATUSES:
                    return receipt
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise OperationTimedOut(
                        "等待任务完成超时",
                        details={"operationKey": self.operation_key, "waitTimeoutSeconds": timeout},
                    )
                # Other stores and processes update the same database without notifying this one.
                self.store._settled.wait(0.5 if remaining is None else min(0.5, remaining))

    def check_canceled(self) -> None:
        _check_run_canceled(self.store._run(self.operation_key))

    def progress(
        self,
        stage: str,
        progress: int | None,
        message: str,
        data: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.check_canceled()
        return self.store.progress(
            self.operation_key,
            stage=stage,
            progress=progress,
            message=message,
            data=data,
        )

    def succeed(self, result: Mapping[str, Any] | None = None, message: str = "任务已完成") -> dict[str, Any]:
        return self.store.succeed(self.operation_key, result, message)

    def fail(self, error: Exception, result: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.store.fail(self.operation_key, error, result)

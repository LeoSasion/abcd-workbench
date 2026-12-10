"""WebAgent 会话快照持久化。"""

from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping

from sqlite_helpers import quote_identifier
from stored_json import decode_coerced_json_or_default, encode_compact_stored_json
from web_agent.runs import list_scoped_runs, read_scoped_session_run
from workspace_database import (
    WorkspaceDatabaseConnection,
    WorkspaceRow,
    database_table_columns,
    database_table_exists,
    list_database_indexes,
)


SESSION_TABLE = "WebAgent会话"
SESSION_SCHEMA = "abcd-web-agent-session/v1"
COMPACT_THRESHOLD_BYTES = 192 * 1024
MAX_SNAPSHOT_BYTES = 256 * 1024


class WebAgentSessionError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _byte_size(value: Any) -> int:
    return len(encode_compact_stored_json(value).encode("utf-8"))


def _scope_key(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WebAgentSessionError("SESSION_SCOPE_INVALID", f"会话缺少 {label}")
    return value.strip()


def _session_scope(
    user_workspace_key: str, workspace_key: str, actor: str, role: str,
) -> tuple[str, str, str, str]:
    return (
        _scope_key(user_workspace_key, "userWorkspaceKey"),
        _scope_key(workspace_key, "workspaceKey"),
        _scope_key(actor, "actor"),
        _scope_key(role, "role").lower(),
    )


_SESSION_COLUMNS = frozenset({
    "会话键", "用户工作区键", "工作区键", "操作者", "角色", "保持", "版本", "工作流键", "当前运行键",
    "快照JSON", "上下文摘要JSON", "原始大小", "压缩大小", "创建时间", "更新时间",
})
_SESSION_LEGACY_COLUMNS = _SESSION_COLUMNS - {"操作者", "角色"}
_SESSION_SUBJECT_KEY_INDEX = "idx_web_agent_session_subject_key"
_SESSION_SUBJECT_UPDATED_INDEX = "idx_web_agent_session_subject_updated"


def _session_indexes(
    connection: WorkspaceDatabaseConnection,
) -> dict[str, tuple[bool, tuple[str, ...]]]:
    return {
        index.name: (index.unique, index.columns)
        for index in list_database_indexes(connection, SESSION_TABLE)
    }


def _session_columns(
    connection: WorkspaceDatabaseConnection,
) -> set[str]:
    return set(database_table_columns(connection, SESSION_TABLE))


def _session_table_exists(
    connection: WorkspaceDatabaseConnection,
) -> bool:
    return database_table_exists(connection, SESSION_TABLE)


def _session_table_ddl(table_name: str) -> str:
    return f"""
        CREATE TABLE {quote_identifier(table_name)} (
            "会话键" TEXT NOT NULL,
            "用户工作区键" TEXT NOT NULL DEFAULT '',
            "工作区键" TEXT NOT NULL DEFAULT '',
            "操作者" TEXT NOT NULL DEFAULT '',
            "角色" TEXT NOT NULL DEFAULT '',
            "保持" INTEGER NOT NULL DEFAULT 0,
            "版本" INTEGER NOT NULL DEFAULT 1,
            "工作流键" TEXT NOT NULL DEFAULT '',
            "当前运行键" TEXT NOT NULL DEFAULT '',
            "快照JSON" TEXT NOT NULL DEFAULT '{{}}',
            "上下文摘要JSON" TEXT NOT NULL DEFAULT '{{}}',
            "原始大小" INTEGER NOT NULL DEFAULT 0,
            "压缩大小" INTEGER NOT NULL DEFAULT 0,
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL,
            PRIMARY KEY ("用户工作区键", "工作区键", "操作者", "角色", "会话键")
        )
    """


def _adapter_session_schema_ready(connection: WorkspaceDatabaseConnection) -> bool:
    indexes = _session_indexes(connection)
    subject_key = indexes.get(_SESSION_SUBJECT_KEY_INDEX)
    return bool(
        _SESSION_COLUMNS <= _session_columns(connection)
        and subject_key
        and subject_key == (
            True,
            ("用户工作区键", "工作区键", "操作者", "角色", "会话键"),
        )
        and _SESSION_SUBJECT_UPDATED_INDEX in indexes
    )


def ensure_web_agent_session_table(
    connection: WorkspaceDatabaseConnection,
) -> None:
    if _adapter_session_schema_ready(connection):
        return
    if connection.in_transaction:
        raise WebAgentSessionError(
            "SESSION_SCHEMA_MIGRATION_REQUIRES_CLEAN_TRANSACTION",
            "WebAgent 会话表需要初始化，但当前 DuckDB 连接已开始业务事务；已拒绝隐式提交。",
            status=503,
        )

    # DuckDB 没有 executescript 原子合同，所有 DDL 必须在同一个显式连接事务中执行。
    with connection:
        exists = _session_table_exists(connection)
        columns = _session_columns(connection) if exists else set()
        indexes = _session_indexes(connection) if exists else {}
        subject_key = indexes.get(_SESSION_SUBJECT_KEY_INDEX)
        subject_key_ready = subject_key == (
            True,
            ("用户工作区键", "工作区键", "操作者", "角色", "会话键"),
        )
        if exists and not subject_key_ready:
            if not _SESSION_LEGACY_COLUMNS <= columns:
                raise WebAgentSessionError(
                    "SESSION_SCHEMA_MIGRATION_FAILED",
                    "WebAgent 会话旧表缺少必要字段，已拒绝破坏性迁移",
                    status=500,
                )
            replacement = f"{SESSION_TABLE}__subject_migration"
            connection.execute(f"DROP TABLE IF EXISTS {quote_identifier(replacement)}")
            connection.execute(_session_table_ddl(replacement))
            actor_expression = '"操作者"' if "操作者" in columns else "''"
            role_expression = '"角色"' if "角色" in columns else "''"
            connection.execute(
                f"""
                INSERT INTO {quote_identifier(replacement)} (
                    "会话键", "用户工作区键", "工作区键", "操作者", "角色", "保持", "版本",
                    "工作流键", "当前运行键", "快照JSON", "上下文摘要JSON", "原始大小",
                    "压缩大小", "创建时间", "更新时间"
                )
                SELECT
                    "会话键", "用户工作区键", "工作区键", {actor_expression}, {role_expression},
                    "保持", "版本", "工作流键", "当前运行键", "快照JSON", "上下文摘要JSON",
                    "原始大小", "压缩大小", "创建时间", "更新时间"
                FROM {quote_identifier(SESSION_TABLE)}
                """
            )
            connection.execute(f"DROP TABLE {quote_identifier(SESSION_TABLE)}")
            connection.execute(
                f"ALTER TABLE {quote_identifier(replacement)} RENAME TO {quote_identifier(SESSION_TABLE)}"
            )
        elif not exists:
            connection.execute(_session_table_ddl(SESSION_TABLE))
        connection.execute(
            f"""
            CREATE UNIQUE INDEX IF NOT EXISTS {quote_identifier(_SESSION_SUBJECT_KEY_INDEX)}
            ON {quote_identifier(SESSION_TABLE)} (
                "用户工作区键", "工作区键", "操作者", "角色", "会话键"
            )
            """
        )
        connection.execute(
            f"""
            CREATE INDEX IF NOT EXISTS {quote_identifier(_SESSION_SUBJECT_UPDATED_INDEX)}
            ON {quote_identifier(SESSION_TABLE)} (
                "用户工作区键", "工作区键", "操作者", "角色", "更新时间" DESC
            )
            """
        )
        if not _adapter_session_schema_ready(connection):
            raise WebAgentSessionError(
                "SESSION_SCHEMA_MIGRATION_FAILED",
                "WebAgent 会话表初始化后校验未通过",
                status=500,
            )


def _compact_agent_result(result: Mapping[str, Any]) -> dict[str, Any]:
    compact = deepcopy(dict(result))
    compact.pop("availableTables", None)
    llm_plan = compact.get("llmPlan")
    if isinstance(llm_plan, dict):
        llm_plan.pop("usage", None)
    matched = compact.get("matched")
    if isinstance(matched, dict):
        for key, limit in (
            ("dashboardCandidates", 20),
            ("tableCandidates", 20),
            ("fieldCandidates", 20),
            ("profileMatches", 10),
            ("businessScopeCandidates", 10),
        ):
            value = matched.get(key)
            if isinstance(value, list):
                matched[key] = value[:limit]
        for key in ("fieldCandidates", "profileMatches"):
            value = matched.get(key)
            if not isinstance(value, list):
                continue
            cleaned: list[Any] = []
            for item in value:
                if not isinstance(item, dict):
                    cleaned.append(item)
                    continue
                candidate = deepcopy(item)
                for noisy_key in ("samples", "values", "valueCounts", "rawProfile", "rows"):
                    candidate.pop(noisy_key, None)
                cleaned.append(candidate)
            matched[key] = cleaned
    return compact


def compact_session_snapshot(snapshot: Mapping[str, Any]) -> tuple[dict[str, Any], int, int, bool]:
    if not isinstance(snapshot, Mapping):
        raise WebAgentSessionError("SESSION_SNAPSHOT_INVALID", "会话快照必须是对象")
    original = deepcopy(dict(snapshot))
    original_size = _byte_size(original)
    if original_size <= COMPACT_THRESHOLD_BYTES:
        return original, original_size, original_size, False

    compact = deepcopy(original)
    for key in ("agentAsk", "result"):
        value = compact.get(key)
        if isinstance(value, Mapping):
            compact[key] = _compact_agent_result(value)
    for key, limit in (("actionLog", 20), ("messages", 20), ("runEvents", 50), ("recentRuns", 20)):
        value = compact.get(key)
        if isinstance(value, list):
            compact[key] = value[-limit:]
    diagnostics = compact.get("diagnostics")
    if isinstance(diagnostics, dict):
        for key in ("rawPrompts", "rawResponses", "stack", "debug", "profiles"):
            diagnostics.pop(key, None)
        if not diagnostics:
            compact.pop("diagnostics", None)
    compact_size = _byte_size(compact)
    if compact_size > MAX_SNAPSHOT_BYTES:
        raise WebAgentSessionError(
            "SESSION_SNAPSHOT_TOO_LARGE",
            f"会话快照压缩后仍有 {compact_size} 字节，超过 {MAX_SNAPSHOT_BYTES} 字节限制",
            status=413,
        )
    return compact, original_size, compact_size, True


def build_context_summary(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    workflow = snapshot.get("workflow") if isinstance(snapshot.get("workflow"), Mapping) else {}
    result = snapshot.get("agentAsk") if isinstance(snapshot.get("agentAsk"), Mapping) else snapshot.get("result")
    result = result if isinstance(result, Mapping) else {}
    matched = result.get("matched") if isinstance(result.get("matched"), Mapping) else {}
    llm_plan = result.get("llmPlan") if isinstance(result.get("llmPlan"), Mapping) else {}
    plan = llm_plan.get("plan") if isinstance(llm_plan.get("plan"), Mapping) else {}
    analysis_definition = result.get("analysisDefinition") if isinstance(result.get("analysisDefinition"), Mapping) else {}
    analysis_receipt = result.get("analysisReceipt") if isinstance(result.get("analysisReceipt"), Mapping) else {}
    action_states = snapshot.get("actionStates") if isinstance(snapshot.get("actionStates"), Mapping) else {}
    completed_actions = [
        key for key, value in action_states.items()
        if isinstance(value, Mapping) and isinstance(value.get("result"), Mapping)
    ]
    return {
        "schema": "abcd-web-agent-context-summary/v1",
        "prompt": str(snapshot.get("prompt") or result.get("question") or ""),
        "workflow": {
            "workflowKey": str(workflow.get("workflowKey") or ""),
            "stage": str(workflow.get("stage") or ""),
            "selectionDigest": str(workflow.get("selectionDigest") or ""),
            "planRevision": int(workflow.get("planRevision") or 0),
            "planDigest": str(workflow.get("planDigest") or ""),
            "analysisDefinitionDigest": str(
                workflow.get("analysisDefinitionDigest") or analysis_definition.get("definitionDigest") or ""
            ),
        },
        "selection": deepcopy(snapshot.get("selection") if isinstance(snapshot.get("selection"), Mapping) else {}),
        "matched": {
            "table": deepcopy(matched.get("table") if isinstance(matched.get("table"), Mapping) else {}),
            "dashboard": deepcopy(matched.get("dashboard") if isinstance(matched.get("dashboard"), Mapping) else {}),
            "referencedFields": list(matched.get("referencedFields") or []),
            "selectedBusinessScope": deepcopy(
                matched.get("selectedBusinessScope") if isinstance(matched.get("selectedBusinessScope"), Mapping) else {}
            ),
            "relationshipMatch": deepcopy(
                matched.get("relationshipMatch") if isinstance(matched.get("relationshipMatch"), Mapping) else {}
            ),
        },
        "plan": {
            "summary": str(plan.get("summary") or ""),
            "analysisPlan": [str(item) for item in plan.get("analysisPlan") or []],
            "needsClarification": bool(plan.get("needsClarification")),
        },
        "analysis": {
            "definitionDigest": str(analysis_definition.get("definitionDigest") or ""),
            "definitionStatus": str(analysis_definition.get("status") or ""),
            "receiptKey": str(analysis_receipt.get("receiptKey") or ""),
            "receiptStatus": str(analysis_receipt.get("status") or ""),
        },
        "completedActionKeys": completed_actions,
        "updatedAt": now_text(),
    }


def _row_to_session(row: WorkspaceRow) -> dict[str, Any]:
    return {
        "schema": SESSION_SCHEMA,
        "sessionKey": str(row["会话键"]),
        "userWorkspaceKey": str(row["用户工作区键"] or ""),
        "workspaceKey": str(row["工作区键"] or ""),
        "actor": str(row["操作者"] or ""),
        "role": str(row["角色"] or ""),
        "scope": {
            "userWorkspaceKey": str(row["用户工作区键"] or ""),
            "workspaceKey": str(row["工作区键"] or ""),
            "actor": str(row["操作者"] or ""),
            "role": str(row["角色"] or ""),
        },
        "keep": bool(row["保持"]),
        "version": int(row["版本"]),
        "workflowKey": str(row["工作流键"] or ""),
        "currentRunKey": str(row["当前运行键"] or ""),
        "snapshot": decode_coerced_json_or_default(row["快照JSON"], {}),
        "contextSummary": decode_coerced_json_or_default(row["上下文摘要JSON"], {}),
        "originalSize": int(row["原始大小"] or 0),
        "compactSize": int(row["压缩大小"] or 0),
        "createdAt": str(row["创建时间"]),
        "updatedAt": str(row["更新时间"]),
    }


def get_session(
    connection: WorkspaceDatabaseConnection,
    session_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any] | None:
    ensure_web_agent_session_table(connection)
    scope = _session_scope(user_workspace_key, workspace_key, actor, role)
    return _read_session(connection, str(session_key), scope)


def _read_session(
    connection: WorkspaceDatabaseConnection,
    session_key: str,
    scope: tuple[str, str, str, str],
) -> dict[str, Any] | None:
    row = connection.execute(
        f"""
        SELECT * FROM {quote_identifier(SESSION_TABLE)}
        WHERE "会话键" = ? AND "用户工作区键" = ? AND "工作区键" = ?
          AND "操作者" = ? AND "角色" = ?
        """,
        (session_key, *scope),
    ).fetchone()
    return _row_to_session(row) if row else None


def get_latest_session(
    connection: WorkspaceDatabaseConnection,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any] | None:
    ensure_web_agent_session_table(connection)
    scope = _session_scope(user_workspace_key, workspace_key, actor, role)
    row = connection.execute(
        f"""
        SELECT * FROM {quote_identifier(SESSION_TABLE)}
        WHERE "用户工作区键" = ? AND "工作区键" = ?
          AND "操作者" = ? AND "角色" = ? AND "保持" = 1
        ORDER BY "更新时间" DESC LIMIT 1
        """,
        scope,
    ).fetchone()
    return _row_to_session(row) if row else None


def read_session_for_restore(
    connection: WorkspaceDatabaseConnection,
    session_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Read the scoped session, recent runs, and verified restore anchor in order."""
    scope = {
        "user_workspace_key": user_workspace_key,
        "workspace_key": workspace_key,
        "actor": actor,
        "role": role,
    }
    if session_key:
        session = get_session(connection, session_key, **scope)
        if session is None:
            raise WebAgentSessionError("SESSION_NOT_FOUND", "未找到会话", status=404)
    else:
        session = get_latest_session(connection, **scope)
        if session is None:
            return None, []

    stored_session_key = session["sessionKey"]
    recent_runs = list_scoped_runs(connection, stored_session_key, limit=20, **scope)
    current_run_key = str(session.get("currentRunKey") or "").strip()
    current_run, restore_anchor = read_scoped_session_run(
        connection, current_run_key, session_key=stored_session_key, **scope,
    )
    if (
        current_run
        and current_run.get("sessionKey") == stored_session_key
        and not any(item.get("runKey") == current_run_key for item in recent_runs)
    ):
        recent_runs.append(current_run)
    session_workflow_key = str(session.get("workflowKey") or "").strip()
    if restore_anchor and (
        not session_workflow_key or restore_anchor["workflowKey"] == session_workflow_key
    ):
        session["restoreAnchorRunKey"] = restore_anchor["runKey"]
    return session, recent_runs


def save_session(
    connection: WorkspaceDatabaseConnection,
    *,
    snapshot: Mapping[str, Any],
    keep: bool,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
    session_key: str = "",
    expected_version: int | None = None,
    workflow_key: str = "",
    current_run_key: str = "",
    timestamp: str | None = None,
) -> dict[str, Any] | None:
    ensure_web_agent_session_table(connection)
    scope = _session_scope(user_workspace_key, workspace_key, actor, role)
    normalized_session_key = str(session_key or "").strip() or f"session_{uuid.uuid4().hex}"

    def read_current() -> dict[str, Any] | None:
        # Without a caller-owned transaction, this read can start a new snapshot.
        if not connection.in_transaction:
            ensure_web_agent_session_table(connection)
        return _read_session(connection, normalized_session_key, scope)

    current = read_current()
    if not keep:
        if current:
            if not connection.in_transaction:
                ensure_web_agent_session_table(connection)
            _delete_session(connection, normalized_session_key, scope)
        return None
    if current and expected_version is not None and int(expected_version) != current["version"]:
        raise WebAgentSessionError("SESSION_VERSION_CONFLICT", "会话已在其他页面更新，请重新加载", status=409)
    if not current and expected_version not in (None, 0):
        raise WebAgentSessionError("SESSION_VERSION_CONFLICT", "会话版本已经失效，请重新加载", status=409)
    compact, original_size, compact_size, _ = compact_session_snapshot(snapshot)
    summary = build_context_summary(compact)
    updated_at = timestamp or now_text()
    if current:
        with connection:
            connection.execute(
                f"""
                UPDATE {quote_identifier(SESSION_TABLE)}
                SET "保持" = 1, "版本" = "版本" + 1, "工作流键" = ?, "当前运行键" = ?,
                    "快照JSON" = ?, "上下文摘要JSON" = ?, "原始大小" = ?, "压缩大小" = ?, "更新时间" = ?
                WHERE "会话键" = ? AND "用户工作区键" = ? AND "工作区键" = ?
                  AND "操作者" = ? AND "角色" = ?
                """,
                (
                    workflow_key, current_run_key, encode_compact_stored_json(compact), encode_compact_stored_json(summary),
                    original_size, compact_size,
                    updated_at, normalized_session_key, *scope,
                ),
            )
    else:
        with connection:
            connection.execute(
                f"""
                INSERT INTO {quote_identifier(SESSION_TABLE)}
                ("会话键", "用户工作区键", "工作区键", "操作者", "角色", "保持", "版本",
                 "工作流键", "当前运行键", "快照JSON", "上下文摘要JSON",
                 "原始大小", "压缩大小", "创建时间", "更新时间")
                VALUES (?, ?, ?, ?, ?, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized_session_key, *scope,
                    workflow_key, current_run_key, encode_compact_stored_json(compact), encode_compact_stored_json(summary),
                    original_size, compact_size, updated_at, updated_at,
                ),
            )
    return read_current()


def clear_session(
    connection: WorkspaceDatabaseConnection,
    session_key: str = "",
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> int:
    ensure_web_agent_session_table(connection)
    scope = _session_scope(user_workspace_key, workspace_key, actor, role)
    return _delete_session(connection, session_key, scope)


def _delete_session(
    connection: WorkspaceDatabaseConnection,
    session_key: str,
    scope: tuple[str, str, str, str],
) -> int:
    with connection:
        if session_key:
            cursor = connection.execute(
                f"""
                DELETE FROM {quote_identifier(SESSION_TABLE)}
                WHERE "会话键" = ? AND "用户工作区键" = ? AND "工作区键" = ?
                  AND "操作者" = ? AND "角色" = ?
                """,
                (session_key, *scope),
            )
        else:
            cursor = connection.execute(
                f"""
                DELETE FROM {quote_identifier(SESSION_TABLE)}
                WHERE "用户工作区键" = ? AND "工作区键" = ?
                  AND "操作者" = ? AND "角色" = ?
                """,
                scope,
            )
    return max(0, int(cursor.rowcount or 0))

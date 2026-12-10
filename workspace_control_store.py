"""Persist the CLI lifecycle queue in the shared workspace control database."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from workspace_paths import WORKSPACE_KEY_PATTERN, credential_database_path


CLI_WORKSPACE_LIFECYCLE_ACTIONS = frozenset({
    "archive-user-workspace",
    "archive-workspace",
    "create-workspace",
    "delete-workspace",
    "restore-user-workspace",
    "restore-workspace",
})
CLI_WORKSPACE_LIFECYCLE_TERMINAL_STATUSES = frozenset({
    "succeeded",
    "failed",
    "pending_repair",
})


class WorkspaceMutationError(RuntimeError):
    code = "WORKSPACE_MUTATION_ERROR"

    def __init__(self, message: str, intent: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.intent = dict(intent or {})


class WorkspaceMutationRequestConflict(WorkspaceMutationError):
    code = "WORKSPACE_MUTATION_REQUEST_CONFLICT"


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def validated_workspace_key(value: str, label: str = "工作区") -> str:
    key = str(value or "").strip().lower()
    if not WORKSPACE_KEY_PATTERN.fullmatch(key):
        raise ValueError(f"{label}键格式错误")
    return key


def ensure_workspace_control_schema(connection: sqlite3.Connection) -> None:
    """Initialize the existing credential, mutation-intent and lifecycle queue tables together."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS user_workspace_credentials (
            user_workspace_key TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            password_salt TEXT NOT NULL,
            password_iterations INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS user_workspace_members (
            user_workspace_key TEXT NOT NULL,
            member_key TEXT NOT NULL,
            display_name TEXT NOT NULL,
            role TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_workspace_key, member_key)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS user_workspace_member_credentials (
            user_workspace_key TEXT NOT NULL,
            member_key TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            password_salt TEXT NOT NULL,
            password_iterations INTEGER NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_workspace_key, member_key)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS workspace_mutation_intents (
            intent_key TEXT PRIMARY KEY,
            request_key TEXT NOT NULL UNIQUE,
            action_key TEXT NOT NULL,
            actor TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'system',
            source TEXT NOT NULL DEFAULT 'system',
            user_workspace_key TEXT,
            workspace_key TEXT,
            payload_json TEXT NOT NULL,
            payload_digest TEXT NOT NULL,
            status TEXT NOT NULL,
            side_effects_started INTEGER NOT NULL DEFAULT 0,
            result_json TEXT,
            error_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT
        )
        """
    )
    intent_columns = {
        str(row[1])
        for row in connection.execute("PRAGMA table_info(workspace_mutation_intents)").fetchall()
    }
    if "role" not in intent_columns:
        connection.execute(
            "ALTER TABLE workspace_mutation_intents ADD COLUMN role TEXT NOT NULL DEFAULT 'system'"
        )
    if "source" not in intent_columns:
        connection.execute(
            "ALTER TABLE workspace_mutation_intents ADD COLUMN source TEXT NOT NULL DEFAULT 'system'"
        )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_workspace_mutation_intents_status_updated
        ON workspace_mutation_intents(status, updated_at)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS cli_workspace_lifecycle_requests (
            request_key TEXT PRIMARY KEY,
            action_key TEXT NOT NULL,
            actor TEXT NOT NULL,
            role TEXT NOT NULL,
            user_workspace_key TEXT NOT NULL,
            workspace_key TEXT,
            payload_json TEXT NOT NULL,
            request_digest TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT,
            error_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_cli_workspace_lifecycle_status_updated
        ON cli_workspace_lifecycle_requests(status, updated_at)
        """
    )


def decode_control_record_json(value: Any) -> Any:
    """Read a nullable JSON cell from a persisted control database receipt."""
    if value in {None, ""}:
        return None
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return None


def _cli_workspace_lifecycle_public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "requestKey": str(row["request_key"]),
        "action": str(row["action_key"]),
        "actor": str(row["actor"]),
        "role": str(row["role"]),
        "source": "cli",
        "userWorkspaceKey": str(row["user_workspace_key"]),
        "workspaceKey": str(row["workspace_key"] or "") or None,
        "payload": decode_control_record_json(row["payload_json"]) or {},
        "requestDigest": str(row["request_digest"]),
        "status": str(row["status"]),
        "result": decode_control_record_json(row["result_json"]),
        "error": decode_control_record_json(row["error_json"]),
        "createdAt": str(row["created_at"]),
        "updatedAt": str(row["updated_at"]),
        "completedAt": str(row["completed_at"] or "") or None,
    }


def _select_cli_workspace_lifecycle_row(connection: sqlite3.Connection, request_key: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM cli_workspace_lifecycle_requests WHERE request_key = ?",
        (request_key,),
    ).fetchone()


def enqueue_cli_workspace_lifecycle_request(
    project_root: Path,
    *,
    request_key: str,
    action: str,
    user_workspace_key: str,
    workspace_key: str | None = None,
    payload: dict[str, Any] | None = None,
    actor: str = "local-owner",
    role: str = "owner",
) -> tuple[dict[str, Any], bool]:
    """Publish one authenticated CLIAgent lifecycle request for the running service.

    The queue contains only structured lifecycle intent.  Passwords and other
    secrets are deliberately outside this contract.
    """

    normalized_request_key = str(request_key or "").strip()
    if not normalized_request_key or len(normalized_request_key) > 200:
        raise ValueError("requestKey 必须为 1-200 个字符")
    normalized_action = str(action or "").strip().lower()
    if normalized_action not in CLI_WORKSPACE_LIFECYCLE_ACTIONS:
        raise ValueError(f"不支持的 CLI 工作区生命周期动作：{normalized_action}")
    normalized_user_key = validated_workspace_key(user_workspace_key, "用户工作区")
    normalized_workspace_key = (
        validated_workspace_key(workspace_key)
        if str(workspace_key or "").strip()
        else None
    )
    if normalized_action not in {"archive-user-workspace", "restore-user-workspace"} and not normalized_workspace_key:
        raise ValueError("CLI 工作区生命周期请求缺少工作区键")
    normalized_actor = str(actor or "").strip()
    normalized_role = str(role or "").strip()
    if normalized_actor != "local-owner" or normalized_role != "owner":
        raise ValueError("CLI 工作区生命周期队列只接受已认证的本机 owner 身份")
    normalized_payload = dict(payload or {})
    payload_json = compact_sorted_json(normalized_payload)
    digest_payload = {
        "action": normalized_action,
        "actor": normalized_actor,
        "payload": normalized_payload,
        "role": normalized_role,
        "userWorkspaceKey": normalized_user_key,
        "workspaceKey": normalized_workspace_key,
    }
    request_digest = sha256_compact_sorted_json(digest_payload)
    database_path = credential_database_path(project_root)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        ensure_workspace_control_schema(connection)
        connection.execute("BEGIN IMMEDIATE")
        existing = _select_cli_workspace_lifecycle_row(connection, normalized_request_key)
        if existing is not None:
            current = _cli_workspace_lifecycle_public(existing)
            if current["requestDigest"] != request_digest:
                connection.rollback()
                raise WorkspaceMutationRequestConflict(
                    "requestKey 已用于另一项 CLI 工作区生命周期请求",
                    current,
                )
            if current["status"] == "pending_repair":
                timestamp = now_text()
                connection.execute(
                    """
                    UPDATE cli_workspace_lifecycle_requests
                    SET status = 'queued', error_json = NULL, updated_at = ?, completed_at = NULL
                    WHERE request_key = ? AND status = 'pending_repair'
                    """,
                    (timestamp, normalized_request_key),
                )
                row = _select_cli_workspace_lifecycle_row(connection, normalized_request_key)
                assert row is not None
                current = _cli_workspace_lifecycle_public(row)
            connection.commit()
            return current, True
        timestamp = now_text()
        connection.execute(
            """
            INSERT INTO cli_workspace_lifecycle_requests (
                request_key, action_key, actor, role, user_workspace_key, workspace_key,
                payload_json, request_digest, status, result_json, error_json,
                created_at, updated_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', NULL, NULL, ?, ?, NULL)
            """,
            (
                normalized_request_key,
                normalized_action,
                normalized_actor,
                normalized_role,
                normalized_user_key,
                normalized_workspace_key,
                payload_json,
                request_digest,
                timestamp,
                timestamp,
            ),
        )
        row = _select_cli_workspace_lifecycle_row(connection, normalized_request_key)
        assert row is not None
        connection.commit()
    return _cli_workspace_lifecycle_public(row), False


def cli_workspace_lifecycle_request(project_root: Path, request_key: str) -> dict[str, Any] | None:
    normalized_request_key = str(request_key or "").strip()
    if not normalized_request_key:
        return None
    database_path = credential_database_path(project_root)
    if not database_path.exists():
        return None
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("cli_workspace_lifecycle_requests",),
        ).fetchone()
        if table_exists is None:
            return None
        row = _select_cli_workspace_lifecycle_row(connection, normalized_request_key)
    return _cli_workspace_lifecycle_public(row) if row is not None else None


def claim_cli_workspace_lifecycle_request(project_root: Path) -> dict[str, Any] | None:
    """Claim the oldest queued request, or resume one left running by a crash."""

    database_path = credential_database_path(project_root)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        ensure_workspace_control_schema(connection)
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """
            SELECT * FROM cli_workspace_lifecycle_requests
            WHERE status IN ('queued', 'running')
            ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END, created_at, request_key
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            connection.commit()
            return None
        timestamp = now_text()
        connection.execute(
            """
            UPDATE cli_workspace_lifecycle_requests
            SET status = 'running', updated_at = ?
            WHERE request_key = ?
            """,
            (timestamp, str(row["request_key"])),
        )
        claimed = _select_cli_workspace_lifecycle_row(connection, str(row["request_key"]))
        assert claimed is not None
        connection.commit()
    return _cli_workspace_lifecycle_public(claimed)


def finalize_cli_workspace_lifecycle_request(
    project_root: Path,
    request_key: str,
    *,
    status: str,
    result: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if status not in CLI_WORKSPACE_LIFECYCLE_TERMINAL_STATUSES:
        raise ValueError(f"不支持的 CLI 工作区生命周期终态：{status}")
    database_path = credential_database_path(project_root)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        ensure_workspace_control_schema(connection)
        timestamp = now_text()
        cursor = connection.execute(
            """
            UPDATE cli_workspace_lifecycle_requests
            SET status = ?, result_json = ?, error_json = ?, updated_at = ?, completed_at = ?
            WHERE request_key = ? AND status = 'running'
            """,
            (
                status,
                compact_sorted_json(result) if result is not None else None,
                compact_sorted_json(error) if error is not None else None,
                timestamp,
                timestamp,
                str(request_key),
            ),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            existing = cli_workspace_lifecycle_request(project_root, request_key)
            if existing is not None and existing.get("status") == status:
                return existing
            raise RuntimeError(f"CLI 工作区生命周期请求终态更新失败：{request_key}")
        row = _select_cli_workspace_lifecycle_row(connection, str(request_key))
        assert row is not None
        connection.commit()
    return _cli_workspace_lifecycle_public(row)

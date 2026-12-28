from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, ContextManager, Iterator

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
import settings_registry
import workspace_snapshot_artifacts as snapshot_artifacts
from process_file_lock import exclusive_file_lock
from storage_engine import StorageMigrationError, duckdb_restricted_connection_config
from storage_migration import (
    load_workspace_migration_manifest,
    migration_artifact_relative_path,
    prepare_duckdb_migration_candidate,
    validate_workspace_storage_switch,
)
from workspace_control_store import (
    WorkspaceMutationError,
    WorkspaceMutationRequestConflict,
    decode_control_record_json,
    ensure_workspace_control_schema as _ensure_credential_schema,
    now_text,
    validated_workspace_key as _validated_workspace_key,
)
from workspace_operation_lock import workspace_operation_lifecycle
from workspace_paths import (
    WORKSPACES_DIRECTORY_NAME,
    WORKSPACE_KEY_PATTERN,
    credential_database_path,
    path_is_symlink_or_junction,
    registry_path,
    workspaces_root,
)
from workspace_schema import (
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    NAV_TABLE,
    PRODUCT_METADATA_TABLES,
    TABLE_VIEW_TABLE,
)
from workspace_snapshot_lifecycle import (
    WorkspaceSnapshotError,
    user_workspace_snapshot_directory,
    user_workspace_snapshot_lifecycle,
    workspace_dangerous_operation_lifecycle,
)


REGISTRY_SCHEMA_VERSION = 6
DEFAULT_USER_WORKSPACE_KEY = "user-main"
DEFAULT_WORKSPACE_KEY = "main"
WORKSPACE_STORAGE_ENGINE = "duckdb"
WORKSPACE_DATABASE_NAME = "workspace.duckdb"
DEFAULT_WORKSPACE_DATABASE_PATH = (
    Path(WORKSPACES_DIRECTORY_NAME) / DEFAULT_USER_WORKSPACE_KEY / DEFAULT_WORKSPACE_KEY / WORKSPACE_DATABASE_NAME
).as_posix()
PASSWORD_ITERATIONS = 310_000
_REGISTRY_LOCAL_LOCKS_GUARD = threading.Lock()
_REGISTRY_LOCAL_LOCKS: dict[str, threading.RLock] = {}
_REGISTRY_LOCK_STATE = threading.local()
WORKSPACE_MUTATION_STATUSES = frozenset({"intent", "success", "failed", "pending_repair"})
_WORKSPACE_STORAGE_SWITCH_ACTIONS = frozenset({"workspace.storage.activate", "workspace.storage.rollback"})
_USER_WORKSPACE_UPDATE_ACTIONS = frozenset({
    "workspace.user.archive", "workspace.user.rename", "workspace.user.restore",
})
USER_WORKSPACE_PURGE_REPLAY_PROOF_SCHEMA = "abcd-user-workspace-purge-replay-proof/v1"
USER_WORKSPACE_PURGE_REPLAY_PROOF_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43,128}$")


class WorkspaceMutationPendingRepair(WorkspaceMutationError):
    code = "WORKSPACE_MUTATION_PENDING_REPAIR"


class WorkspaceMutationFailedReplay(WorkspaceMutationError):
    code = "WORKSPACE_MUTATION_FAILED_REPLAY"


class WorkspaceDeleteConfirmationMismatch(ValueError):
    code = "WORKSPACE_DELETE_CONFIRMATION_MISMATCH"


class WorkspaceStorageConfirmationMismatch(ValueError):
    pass


def require_workspace_delete_confirmation(confirmation_name: str | None, expected_name: str) -> str:
    expected = expected_name if isinstance(expected_name, str) else ""
    confirmation = confirmation_name if isinstance(confirmation_name, str) else None
    if expected == "" or confirmation != expected:
        raise WorkspaceDeleteConfirmationMismatch("永久删除确认名称与对象当前完整名称不一致")
    return expected


def resolve_workspace_delete_confirmation(
    confirmation_name: str | None,
    expected_name: str,
    *,
    source: str,
) -> str:
    candidate = confirmation_name
    if candidate is None and str(source or "system").strip().lower() not in {"frontend", "cli"}:
        candidate = expected_name
    return require_workspace_delete_confirmation(candidate, expected_name)


@contextmanager
def user_workspace_operation_lifecycle(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    *,
    workspace_keys: list[str] | tuple[str, ...] | None = None,
):
    """Hold the canonical user gate, then all declared child workspace write locks."""

    user_key = _validated_workspace_key(user_workspace_key, "用户工作区")
    with user_workspace_snapshot_lifecycle(project_root, user_key):
        if workspace_keys is None:
            registry = load_workspace_registry(project_root, default_db_path)
            workspace_keys = [
                str(item.get("key") or "")
                for item in registry["workspaces"]
                if isinstance(item, dict) and item.get("userWorkspaceKey") == user_key
            ]
        child_keys = sorted({
            _validated_workspace_key(workspace_key)
            for workspace_key in workspace_keys
            if workspace_key
        })
        with ExitStack() as operation_locks:
            for child_key in child_keys:
                operation_locks.enter_context(
                    workspace_operation_lifecycle(project_root, user_key, child_key)
                )
            yield


class WorkspaceMutationRepairRequired(WorkspaceMutationError):
    code = "WORKSPACE_MUTATION_REPAIR_REQUIRED"


def _replace_workspace_artifact(source: Path, tombstone: Path, timeout_seconds: float = 2.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            source.replace(tombstone)
            return
        except PermissionError as error:
            if time.monotonic() >= deadline:
                raise PermissionError("工作区数据库仍被占用；请使用 Web 完成删除，或先停止 8765 服务后重试") from error
            time.sleep(0.05)


class WorkspaceRegistryLockError(RuntimeError):
    pass


def _require_workspace_database_path_without_links(root: Path, target: Path) -> None:
    lexical_root = Path(os.path.abspath(Path(root).expanduser()))
    lexical_target = Path(os.path.abspath(Path(target).expanduser()))
    if lexical_target != lexical_root and lexical_root not in lexical_target.parents:
        raise ValueError("工作区数据库路径越界")
    current = lexical_root
    candidates = [current]
    for part in lexical_target.relative_to(lexical_root).parts:
        current /= part
        candidates.append(current)
    if any(path_is_symlink_or_junction(candidate) for candidate in candidates):
        raise ValueError("工作区数据库路径不能包含符号链接或目录联接")


def _registry_lock_path(project_root: Path) -> Path:
    project = project_root.resolve()
    root = workspaces_root(project)
    if root != project / WORKSPACES_DIRECTORY_NAME:
        raise WorkspaceRegistryLockError("工作区注册表锁根目录越界")
    if path_is_symlink_or_junction(root) or (root.exists() and not root.is_dir()):
        raise WorkspaceRegistryLockError("工作区注册表目录不安全")
    root.mkdir(parents=True, exist_ok=True)
    target = root / ".registry.lock"
    if target.resolve().parent != root.resolve():
        raise WorkspaceRegistryLockError("工作区注册表锁路径越界")
    return target


def _registry_local_lock(identity: str) -> threading.RLock:
    with _REGISTRY_LOCAL_LOCKS_GUARD:
        return _REGISTRY_LOCAL_LOCKS.setdefault(identity, threading.RLock())


def _cleanup_registry_temporary_artifacts(project_root: Path) -> None:
    target = registry_path(project_root)
    if not target.parent.exists():
        return
    for temporary in target.parent.glob(f".{target.name}.*.tmp"):
        if temporary.is_file() or path_is_symlink_or_junction(temporary):
            temporary.unlink(missing_ok=True)


def _registry_lifecycle_is_held(project_root: Path) -> bool:
    identity = str(_registry_lock_path(project_root).resolve())
    state = getattr(_REGISTRY_LOCK_STATE, "held", None)
    return isinstance(state, dict) and int(state.get(identity, 0)) > 0


@contextmanager
def workspace_registry_lifecycle(
    project_root: Path,
    *,
    timeout_seconds: float = 120.0,
) -> Iterator[None]:
    """Serialize one registry.json transaction across threads and processes.

    Callers that also need broader lifecycle locks must enter them in this
    order: user snapshot gate, sorted workspace operation locks, registry,
    then SQLite or workspace database transactions.
    """

    lock_path = _registry_lock_path(project_root)
    identity = str(lock_path.resolve())
    local_lock = _registry_local_lock(identity)
    state = getattr(_REGISTRY_LOCK_STATE, "held", None)
    if state is None:
        state = {}
        _REGISTRY_LOCK_STATE.held = state
    with local_lock:
        if identity in state:
            state[identity] += 1
            try:
                yield
            finally:
                state[identity] -= 1
            return
        if path_is_symlink_or_junction(lock_path) or (lock_path.exists() and not lock_path.is_file()):
            raise WorkspaceRegistryLockError("工作区注册表锁文件不安全")
        with (
            lock_path.open("a+b") as stream,
            exclusive_file_lock(
                stream,
                timeout_seconds=timeout_seconds,
                timeout_error=WorkspaceRegistryLockError("等待工作区注册表写锁超时"),
            ),
        ):
            state[identity] = 1
            try:
                _cleanup_registry_temporary_artifacts(project_root)
                yield
            finally:
                state.pop(identity, None)


def _default_user_workspace(timestamp: str | None = None) -> dict[str, Any]:
    created_at = timestamp or now_text()
    return {
        "key": DEFAULT_USER_WORKSPACE_KEY,
        "name": "本地用户工作区",
        "status": "active",
        "defaultWorkspaceKey": DEFAULT_WORKSPACE_KEY,
        "createdAt": created_at,
        "updatedAt": created_at,
    }


def _default_workspace(default_db_path: Path) -> dict[str, Any]:
    timestamp = now_text()
    return {
        "key": DEFAULT_WORKSPACE_KEY,
        "name": "工作区 1",
        "type": "workspace",
        "userWorkspaceKey": DEFAULT_USER_WORKSPACE_KEY,
        "status": "active",
        "databasePath": DEFAULT_WORKSPACE_DATABASE_PATH,
        "storageEngine": WORKSPACE_STORAGE_ENGINE,
        "createdAt": timestamp,
        "updatedAt": timestamp,
        "archivedAt": None,
    }


def _write_registry(project_root: Path, payload: dict[str, Any]) -> None:
    if not _registry_lifecycle_is_held(project_root):
        raise WorkspaceRegistryLockError("写入工作区注册表必须持有跨进程写锁")
    target = registry_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _normalise_registry(payload: dict[str, Any], default_db_path: Path) -> tuple[dict[str, Any], bool]:
    if not isinstance(payload.get("workspaces"), list):
        raise ValueError("工作区注册表格式错误")
    changed = int(payload.get("schemaVersion") or 1) < REGISTRY_SCHEMA_VERSION
    main = next(
        (item for item in payload["workspaces"] if isinstance(item, dict) and item.get("key") == DEFAULT_WORKSPACE_KEY),
        None,
    )
    if main is None and not payload["workspaces"]:
        main = _default_workspace(default_db_path)
        payload["workspaces"].insert(0, main)
        changed = True

    raw_users = payload.get("userWorkspaces")
    if not isinstance(raw_users, list) or not raw_users:
        parent_name = str((main or {}).get("name") or "本地用户工作区")
        default_user = _default_user_workspace(str((main or {}).get("createdAt") or now_text()))
        default_user["name"] = parent_name
        payload["userWorkspaces"] = [default_user]
        changed = True

    user_keys = {
        str(item.get("key") or "")
        for item in payload["userWorkspaces"]
        if isinstance(item, dict)
    }
    if DEFAULT_USER_WORKSPACE_KEY not in user_keys:
        payload["userWorkspaces"].insert(0, _default_user_workspace())
        changed = True

    for user in payload["userWorkspaces"]:
        if not isinstance(user, dict):
            continue
        defaults = {
            "status": "active",
            "createdAt": now_text(),
            "updatedAt": now_text(),
        }
        for key, value in defaults.items():
            if key not in user:
                user[key] = value
                changed = True

    for workspace in payload["workspaces"]:
        if not isinstance(workspace, dict):
            continue
        if not workspace.get("userWorkspaceKey"):
            workspace["userWorkspaceKey"] = DEFAULT_USER_WORKSPACE_KEY
            changed = True
        if workspace.get("type") != "workspace":
            workspace["type"] = "workspace"
            changed = True
        raw_database_path = str(workspace.get("databasePath") or "").strip()
        if not raw_database_path:
            raise ValueError("工作区缺少数据库路径")
        raw_engine = str(workspace.get("storageEngine") or "").strip().lower()
        if not raw_engine:
            raise ValueError("工作区缺少显式存储引擎")
        if raw_engine not in {"sqlite", "duckdb"}:
            raise ValueError(f"工作区存储引擎无效：{raw_engine}")
        expected_suffixes = {"sqlite": {".sqlite", ".sqlite3", ".db"}, "duckdb": {".duckdb"}}
        if Path(raw_database_path).suffix.lower() not in expected_suffixes[raw_engine]:
            raise ValueError(
                f"工作区存储引擎与数据库扩展名不一致：{raw_engine} / {raw_database_path}"
            )

    for user in payload["userWorkspaces"]:
        if not isinstance(user, dict):
            continue
        children = [
            item for item in payload["workspaces"]
            if isinstance(item, dict) and item.get("userWorkspaceKey") == user.get("key")
        ]
        active_children = [item for item in children if item.get("status") != "archived"]
        current_default = str(user.get("defaultWorkspaceKey") or user.get("primaryWorkspaceKey") or "")
        active_keys = {str(item.get("key") or "") for item in active_children}
        next_default = current_default if current_default in active_keys else str((active_children or children or [{}])[0].get("key") or "")
        if user.get("defaultWorkspaceKey") != next_default:
            user["defaultWorkspaceKey"] = next_default
            changed = True
        if "primaryWorkspaceKey" in user:
            user.pop("primaryWorkspaceKey", None)
            changed = True

    active_user_keys = [
        str(item.get("key") or "")
        for item in payload["userWorkspaces"]
        if isinstance(item, dict) and item.get("status") != "archived" and item.get("key")
    ]
    all_user_keys = [
        str(item.get("key") or "")
        for item in payload["userWorkspaces"]
        if isinstance(item, dict) and item.get("key")
    ]
    current_default_user = str(payload.get("defaultUserWorkspaceKey") or "")
    next_default_user = (
        current_default_user
        if current_default_user in active_user_keys
        else str((active_user_keys or all_user_keys or [DEFAULT_USER_WORKSPACE_KEY])[0])
    )
    if payload.get("defaultUserWorkspaceKey") != next_default_user:
        payload["defaultUserWorkspaceKey"] = next_default_user
        changed = True
    if payload.get("schemaVersion") != REGISTRY_SCHEMA_VERSION:
        payload["schemaVersion"] = REGISTRY_SCHEMA_VERSION
        changed = True
    return payload, changed


def _workspace_mutation_public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "intentKey": str(row["intent_key"]),
        "requestKey": str(row["request_key"]),
        "action": str(row["action_key"]),
        "actor": str(row["actor"]),
        "role": str(row["role"] or "system"),
        "source": str(row["source"] or "system"),
        "userWorkspaceKey": str(row["user_workspace_key"] or "") or None,
        "workspaceKey": str(row["workspace_key"] or "") or None,
        "payload": decode_control_record_json(row["payload_json"]),
        "payloadDigest": str(row["payload_digest"]),
        "status": str(row["status"]),
        "sideEffectsStarted": bool(row["side_effects_started"]),
        "result": decode_control_record_json(row["result_json"]),
        "error": decode_control_record_json(row["error_json"]),
        "createdAt": str(row["created_at"]),
        "updatedAt": str(row["updated_at"]),
        "completedAt": str(row["completed_at"] or "") or None,
    }


def _select_workspace_mutation_row(connection: sqlite3.Connection, intent_key: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM workspace_mutation_intents WHERE intent_key = ?",
        (intent_key,),
    ).fetchone()
    if row is None:
        raise ValueError(f"工作区变更意图不存在：{intent_key}")
    return row


def _workspace_mutation_row(project_root: Path, intent_key: str) -> dict[str, Any]:
    database_path = credential_database_path(project_root)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_credential_schema(connection)
        connection.commit()
        row = _select_workspace_mutation_row(connection, intent_key)
    return _workspace_mutation_public(row)


def _workspace_mutation_by_request_key(project_root: Path, request_key: str | None) -> dict[str, Any] | None:
    if request_key is None:
        return None
    normalized_request_key = str(request_key).strip()
    if not normalized_request_key or len(normalized_request_key) > 200:
        raise ValueError("requestKey 必须为 1-200 个字符")
    database_path = credential_database_path(project_root)
    if not database_path.exists():
        return None
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_credential_schema(connection)
        connection.commit()
        row = connection.execute(
            "SELECT * FROM workspace_mutation_intents WHERE request_key = ?",
            (normalized_request_key,),
        ).fetchone()
    return _workspace_mutation_public(row) if row is not None else None


def workspace_mutation_intent_for_request(project_root: Path, request_key: str | None) -> dict[str, Any] | None:
    """Expose a read-only durable-intent lookup for strict adapter replay."""
    return _workspace_mutation_by_request_key(project_root, request_key)


def _user_workspace_purge_replay_proof_digest(
    replay_proof: str | None,
    *,
    authorization_token: str | None,
    request_key: str | None,
    user_workspace_key: str,
    confirmation_name: str,
    actor: str,
    role: str,
    source: str,
) -> str:
    proof = str(replay_proof or "")
    if not USER_WORKSPACE_PURGE_REPLAY_PROOF_PATTERN.fullmatch(proof):
        raise ValueError("永久删除重放凭证无效")
    normalized_request_key = str(request_key or "").strip()
    if not normalized_request_key or len(normalized_request_key) > 200:
        raise ValueError("requestKey 必须为 1-200 个字符")
    binding = {
        "action": "workspace.user.purge",
        "actor": str(actor or "system").strip() or "system",
        "authorizationToken": str(authorization_token or ""),
        "confirmationName": str(confirmation_name or ""),
        "proof": proof,
        "requestKey": normalized_request_key,
        "role": str(role or "system").strip() or "system",
        "schema": USER_WORKSPACE_PURGE_REPLAY_PROOF_SCHEMA,
        "source": str(source or "system").strip() or "system",
        "userWorkspaceKey": str(user_workspace_key or ""),
        "workspaceKey": "registry",
    }
    return sha256_compact_sorted_json(binding)


def _user_workspace_purge_replay_proof_matches(
    expected_digest: Any,
    replay_proof: str | None,
    **binding: Any,
) -> bool:
    candidate = str(expected_digest or "")
    if not re.fullmatch(r"[0-9a-f]{64}", candidate):
        return False
    try:
        actual = _user_workspace_purge_replay_proof_digest(replay_proof, **binding)
    except ValueError:
        return False
    return hmac.compare_digest(candidate, actual)


def pending_user_workspace_purge_recovery_intent(
    project_root: Path,
    request_key: str | None,
    user_workspace_key: str,
    *,
    actor: str | None,
    role: str | None,
    source: str,
    confirmation_name: str,
    replay_proof: str | None,
    authorization_token: str | None,
) -> dict[str, Any] | None:
    """Return a strictly matched durable purge intent for post-delete HTTP replay.

    This is intentionally narrower than a normal request-key lookup: it only
    authorizes an exact pending-repair or successful replay after the registry
    row has been removed.
    """
    intent = _workspace_mutation_by_request_key(project_root, request_key)
    if intent is None:
        return None
    if (
        intent.get("status") not in {"pending_repair", "success"}
        or intent.get("action") != "workspace.user.purge"
        or intent.get("userWorkspaceKey") != user_workspace_key
        or intent.get("source") != source
        or (actor is not None and intent.get("actor") != str(actor).strip())
        or (role is not None and intent.get("role") != str(role).strip())
    ):
        return None
    payload = intent.get("payload")
    if not isinstance(payload, dict):
        return None
    snapshot = payload.get("userWorkspaceSnapshot")
    if (
        payload.get("userWorkspaceKey") != user_workspace_key
        or not isinstance(snapshot, dict)
        or snapshot.get("key") != user_workspace_key
        or not isinstance(payload.get("passwordRequired"), bool)
        or payload.get("confirmationName") != confirmation_name
    ):
        return None
    if payload.get("replayProofSchema") != USER_WORKSPACE_PURGE_REPLAY_PROOF_SCHEMA:
        return None
    if not _user_workspace_purge_replay_proof_matches(
        payload.get("replayProofDigest"),
        replay_proof,
        authorization_token=(authorization_token if payload.get("passwordRequired") else ""),
        request_key=request_key,
        user_workspace_key=user_workspace_key,
        confirmation_name=confirmation_name,
        actor=str(intent.get("actor") or ""),
        role=str(intent.get("role") or ""),
        source=str(intent.get("source") or ""),
    ):
        return None
    if intent.get("status") == "success":
        result = intent.get("result")
        if not isinstance(result, dict) or result.get("key") != user_workspace_key:
            return None
    return intent


@contextmanager
def _workspace_mutation_intent_reader(project_root: Path) -> Iterator[sqlite3.Connection]:
    database_path = credential_database_path(project_root)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_credential_schema(connection)
        connection.commit()
        yield connection


def count_pending_workspace_repairs(project_root: Path, *, user_workspace_key: str, workspace_key: str) -> int:
    """Read a scoped count only, without fetching any mutation details or modifying the registry."""
    owner = _validated_workspace_key(user_workspace_key, "用户工作区")
    sandbox = _validated_workspace_key(workspace_key)
    uri = credential_database_path(project_root).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as connection:
        return int(connection.execute(
            """SELECT COUNT(*) FROM workspace_mutation_intents
               WHERE status = 'pending_repair' AND user_workspace_key = ? AND workspace_key = ?""",
            (owner, sandbox),
        ).fetchone()[0])


def list_workspace_mutation_intents(
    project_root: Path,
    *,
    statuses: set[str] | frozenset[str] | None = None,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
    include_user_scope: bool = False,
    request_key: str | None = None,
) -> list[dict[str, Any]]:
    requested_statuses = set(statuses or WORKSPACE_MUTATION_STATUSES)
    unsupported = requested_statuses - WORKSPACE_MUTATION_STATUSES
    if unsupported:
        raise ValueError(f"不支持的工作区变更状态：{', '.join(sorted(unsupported))}")
    with _workspace_mutation_intent_reader(project_root) as connection:
        if not requested_statuses:
            return []
        placeholders = ", ".join("?" for _ in requested_statuses)
        conditions = [f"status IN ({placeholders})"]
        parameters: list[Any] = list(sorted(requested_statuses))
        if request_key is not None:
            conditions.append("request_key = ?")
            parameters.append(request_key)
        if user_workspace_key is not None:
            conditions.append("user_workspace_key = ?")
            parameters.append(str(user_workspace_key))
        if workspace_key is not None:
            if include_user_scope:
                conditions.append("(workspace_key = ? OR workspace_key IS NULL)")
            else:
                conditions.append("workspace_key = ?")
            parameters.append(str(workspace_key))
        rows = connection.execute(
            f"""
            SELECT * FROM workspace_mutation_intents
            WHERE {' AND '.join(conditions)}
            ORDER BY created_at, intent_key
            """,
            tuple(parameters),
        ).fetchall()
    return [_workspace_mutation_public(row) for row in rows]


def workspace_snapshot_creation_intent(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    business_request_key: str,
) -> dict[str, Any] | None:
    intent_request_key = workspace_snapshot_mutation_request_key(
        "create", user_workspace_key, workspace_key, business_request_key,
    )
    intents = list_workspace_mutation_intents(
        project_root,
        statuses={"success"},
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        request_key=intent_request_key,
    )
    return next((
        intent for intent in intents
        if intent.get("action") == "workspace.snapshot.create"
        and intent.get("requestKey") == intent_request_key
        and isinstance(intent.get("payload"), dict)
        and intent["payload"].get("businessRequestKey") == business_request_key
    ), None)


def _require_trusted_snapshot_record(
    project_root: Path,
    manifest: dict[str, Any],
    manifest_sha256: str,
) -> None:
    scope = manifest["scope"]
    snapshot_key = str(manifest["snapshotKey"])
    database = manifest["database"]
    trusted = workspace_snapshot_creation_intent(
        project_root,
        str(scope["userWorkspaceKey"]),
        str(scope["workspaceKey"]),
        str(manifest.get("requestKey") or ""),
    )
    if (
        trusted is None
        or trusted["payload"].get("snapshotKey") != snapshot_key
        or not isinstance(trusted.get("result"), dict)
    ):
        raise WorkspaceSnapshotError("快照缺少可信创建回执")
    result = trusted["result"]
    if (
        result.get("snapshotKey") != snapshot_key
        or result.get("manifestSha256") != manifest_sha256
        or result.get("sha256") != database.get("sha256")
        or result.get("sizeBytes") != database.get("sizeBytes")
    ):
        raise WorkspaceSnapshotError("快照与可信创建回执不一致，文件可能已被篡改")


def load_trusted_workspace_snapshot(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
) -> tuple[dict[str, Any], Path, str]:
    manifest, database_path, manifest_sha256 = snapshot_artifacts.load_verified_snapshot(
        project_root,
        user_workspace_key,
        workspace_key,
        snapshot_key,
    )
    _require_trusted_snapshot_record(project_root, manifest, manifest_sha256)
    return manifest, database_path, manifest_sha256


def workspace_snapshot_mutation_request_key(
    action: str,
    user_workspace_key: str,
    workspace_key: str,
    business_request_key: str,
) -> str:
    digest = hashlib.sha256(
        f"v1|{action}|{user_workspace_key}|{workspace_key}|{business_request_key}".encode("utf-8")
    ).hexdigest()
    return f"workspace-snapshot-{action}-{digest}"


def verify_workspace_snapshot(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
    *,
    review_counts: bool = False,
) -> dict[str, Any]:
    find_user_workspace(project_root, default_db_path, user_workspace_key)
    manifest, database, manifest_digest = load_trusted_workspace_snapshot(
        project_root,
        user_workspace_key,
        workspace_key,
        snapshot_key,
    )
    result = snapshot_artifacts.public_snapshot_manifest(manifest, manifest_digest)
    if review_counts and snapshot_artifacts.snapshot_engine_and_name(manifest)[0] == "duckdb":
        from review_history import snapshot_inventory

        result["reviewCounts"] = snapshot_inventory(project_root, database, user_workspace_key, workspace_key)
    return result


def list_workspace_mutation_audit_events(
    project_root: Path,
    *,
    user_workspace_key: str,
    workspace_key: str,
    limit: int = 100,
) -> list[dict[str, Any]]:
    statuses = sorted(WORKSPACE_MUTATION_STATUSES)
    placeholders = ", ".join("?" for _ in statuses)
    with _workspace_mutation_intent_reader(project_root) as connection:
        rows = connection.execute(
            f"""
            SELECT * FROM workspace_mutation_intents
            WHERE status IN ({placeholders}) AND user_workspace_key = ?
              AND (
                  COALESCE(workspace_key, '') = ? COLLATE BINARY
                  OR (typeof(action_key) = 'text' AND instr(action_key, 'workspace.user.') = 1)
              )
            ORDER BY created_at DESC, intent_key DESC
            LIMIT ?
            """,
            (*statuses, str(user_workspace_key), workspace_key, max(1, min(int(limit), 500))),
        ).fetchall()
    events: list[dict[str, Any]] = []
    for row in rows:
        intent = _workspace_mutation_public(row)
        action_key = str(intent["action"])
        object_type = "user-workspace" if action_key.startswith("workspace.user.") else "workspace"
        object_key = str(
            intent.get("userWorkspaceKey") if object_type == "user-workspace"
            else intent.get("workspaceKey")
            or "registry"
        )
        status = "pending-repair" if intent["status"] == "pending_repair" else str(intent["status"])
        numeric_id = int(hashlib.sha256(str(intent["intentKey"]).encode("utf-8")).hexdigest()[:13], 16)
        events.append({
            "id": numeric_id,
            "eventKey": intent["intentKey"],
            "requestKey": intent["requestKey"],
            "userWorkspaceKey": intent.get("userWorkspaceKey") or user_workspace_key,
            "workspaceKey": "registry" if object_type == "user-workspace" else intent.get("workspaceKey") or "registry",
            "actor": intent["actor"],
            "role": intent["role"],
            "source": intent["source"],
            "objectType": object_type,
            "objectKey": object_key,
            "action": action_key.removeprefix("workspace.user.").removeprefix("workspace."),
            "status": status,
            "details": {
                "payload": intent.get("payload"),
                "result": intent.get("result"),
                "error": intent.get("error"),
                "sideEffectsStarted": intent.get("sideEffectsStarted"),
            },
            "createdAt": intent["createdAt"],
            "updatedAt": intent["updatedAt"],
        })
    return events


def _require_archive_settled_before_restore(
    connection: sqlite3.Connection,
    scope: tuple[str, str | None],
) -> None:
    user_workspace_key, workspace_key = scope
    user_workspace_key = _validated_workspace_key(user_workspace_key, "用户工作区")
    if workspace_key is not None:
        workspace_key = _validated_workspace_key(workspace_key)
    archive_action = "workspace.user.archive" if workspace_key is None else "workspace.archive"
    rows = connection.execute(
        """
        SELECT user_workspace_key, payload_json
        FROM workspace_mutation_intents
        WHERE status IN ('intent', 'pending_repair')
          AND action_key = ?
          AND LOWER(TRIM(user_workspace_key)) = ?
          AND LOWER(TRIM(workspace_key)) IS ?
        """,
        (archive_action, user_workspace_key, workspace_key),
    )
    for row in rows:
        intent = {
            "userWorkspaceKey": row["user_workspace_key"],
            "payload": decode_control_record_json(row["payload_json"]),
        }
        try:
            archived_scope = (
                (_user_workspace_update_intent_scope(intent), None)
                if workspace_key is None
                else _workspace_intent_child_scope(intent)
            )
        except ValueError:
            continue
        if archived_scope == (user_workspace_key, workspace_key):
            raise WorkspaceMutationPendingRepair("工作区归档尚待修复；请先完成原归档再恢复")


def _record_workspace_mutation_intent(
    project_root: Path,
    *,
    request_key: str | None,
    action: str,
    actor: str,
    role: str,
    source: str,
    user_workspace_key: str | None,
    workspace_key: str | None,
    payload: dict[str, Any],
    restore_scope: tuple[str, str | None] | None = None,
) -> tuple[dict[str, Any], bool]:
    normalized_request_key = f"auto:{uuid.uuid4().hex}" if request_key is None else str(request_key).strip()
    if not normalized_request_key or len(normalized_request_key) > 200:
        raise ValueError("requestKey 必须为 1-200 个字符")
    normalized_action = str(action or "").strip()
    if not normalized_action or len(normalized_action) > 120:
        raise ValueError("工作区变更 action 必须为 1-120 个字符")
    normalized_actor = str(actor or "system").strip() or "system"
    if len(normalized_actor) > 120:
        raise ValueError("工作区变更 actor 最多 120 个字符")
    normalized_role = str(role or "system").strip() or "system"
    normalized_source = str(source or "system").strip() or "system"
    payload_json = compact_sorted_json(payload)
    payload_digest = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    database_path = credential_database_path(project_root)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_credential_schema(connection)
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT * FROM workspace_mutation_intents WHERE request_key = ?",
            (normalized_request_key,),
        ).fetchone()
        if existing is not None:
            intent = _workspace_mutation_public(existing)
            if (
                intent["action"] != normalized_action
                or intent["actor"] != normalized_actor
                or intent["role"] != normalized_role
                or intent["source"] != normalized_source
                or intent["payloadDigest"] != payload_digest
            ):
                raise WorkspaceMutationRequestConflict(
                    "requestKey 已用于另一项工作区变更",
                    intent,
                )
            if restore_scope is not None and intent["status"] in {"intent", "pending_repair"}:
                _require_archive_settled_before_restore(connection, restore_scope)
            connection.commit()
            return intent, True
        if restore_scope is not None:
            _require_archive_settled_before_restore(connection, restore_scope)
        timestamp = now_text()
        intent_key = f"workspace-intent-{uuid.uuid4().hex}"
        connection.execute(
            """
            INSERT INTO workspace_mutation_intents (
                intent_key, request_key, action_key, actor, role, source, user_workspace_key, workspace_key,
                payload_json, payload_digest, status, side_effects_started,
                result_json, error_json, created_at, updated_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'intent', 0, NULL, NULL, ?, ?, NULL)
            """,
            (
                intent_key,
                normalized_request_key,
                normalized_action,
                normalized_actor,
                normalized_role,
                normalized_source,
                str(user_workspace_key or "").strip() or None,
                str(workspace_key or "").strip() or None,
                payload_json,
                payload_digest,
                timestamp,
                timestamp,
            ),
        )
        row = _select_workspace_mutation_row(connection, intent_key)
        connection.commit()
    return _workspace_mutation_public(row), False


def _mark_workspace_mutation_started(project_root: Path, intent_key: str) -> dict[str, Any]:
    database_path = credential_database_path(project_root)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_credential_schema(connection)
        timestamp = now_text()
        cursor = connection.execute(
            """
            UPDATE workspace_mutation_intents
            SET status = 'pending_repair', side_effects_started = 1, updated_at = ?
            WHERE intent_key = ? AND status = 'intent' AND side_effects_started = 0
            """,
            (timestamp, intent_key),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            raise WorkspaceMutationPendingRepair(
                "工作区变更未能取得副作用执行权",
                _workspace_mutation_row(project_root, intent_key),
            )
        row = _select_workspace_mutation_row(connection, intent_key)
        connection.commit()
    return _workspace_mutation_public(row)


def _finalize_workspace_mutation_intent(
    project_root: Path,
    intent_key: str,
    *,
    status: str,
    result: Any = None,
    error: BaseException | None = None,
) -> dict[str, Any]:
    if status not in {"success", "failed", "pending_repair"}:
        raise ValueError(f"不支持的工作区变更终态：{status}")
    result_json = compact_sorted_json(result) if result is not None else None
    error_json = (
        compact_sorted_json({"type": type(error).__name__, "message": str(error)[:1000]})
        if error is not None
        else None
    )
    database_path = credential_database_path(project_root)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_credential_schema(connection)
        timestamp = now_text()
        cursor = connection.execute(
            """
            UPDATE workspace_mutation_intents
            SET status = ?, result_json = ?, error_json = ?, updated_at = ?, completed_at = ?
            WHERE intent_key = ? AND side_effects_started = 1
            """,
            (
                status,
                result_json,
                error_json,
                timestamp,
                timestamp if status in {"success", "failed"} else None,
                intent_key,
            ),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            raise RuntimeError(f"工作区变更意图终态更新失败：{intent_key}")
        row = _select_workspace_mutation_row(connection, intent_key)
        connection.commit()
    return _workspace_mutation_public(row)


def run_workspace_registry_mutation(
    project_root: Path,
    *,
    request_key: str | None,
    action: str,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
    payload: dict[str, Any] | None = None,
    mutation: Callable[[], Any],
    recovery: Callable[[dict[str, Any]], Any] | None = None,
    validate_mutation: Callable[[], None] | None = None,
    before_mutation: Callable[[], None] | None = None,
    after_mutation: Callable[[Any], None] | None = None,
    restore_scope: tuple[str, str | None] | None = None,
) -> Any:
    intent, replay = _record_workspace_mutation_intent(
        project_root,
        request_key=request_key,
        action=action,
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        payload=dict(payload or {}),
        restore_scope=restore_scope,
    )
    if replay:
        if intent["status"] == "success":
            return intent["result"]
        if intent["status"] == "failed":
            raise WorkspaceMutationFailedReplay("该 requestKey 对应的工作区变更此前已失败", intent)
        if recovery is None:
            raise WorkspaceMutationPendingRepair("该 requestKey 对应的工作区变更尚待修复", intent)
        if not intent["sideEffectsStarted"]:
            intent = _mark_workspace_mutation_started(project_root, intent["intentKey"])
        try:
            if validate_mutation is not None:
                validate_mutation()
            if before_mutation is not None:
                before_mutation()
            result = recovery(intent)
            if after_mutation is not None:
                after_mutation(result)
            _finalize_workspace_mutation_intent(
                project_root,
                intent["intentKey"],
                status="success",
                result=result,
            )
            return result
        except WorkspaceMutationError as error:
            try:
                current = _finalize_workspace_mutation_intent(
                    project_root,
                    intent["intentKey"],
                    status="pending_repair",
                    error=error,
                )
                error.intent = current
            except Exception as terminal_error:
                error.add_note(f"工作区恢复状态未能更新：{terminal_error}")
            raise
        except Exception as error:
            try:
                current = _finalize_workspace_mutation_intent(
                    project_root,
                    intent["intentKey"],
                    status="pending_repair",
                    error=error,
                )
            except Exception as terminal_error:
                current = _workspace_mutation_row(project_root, intent["intentKey"])
                error.add_note(f"工作区恢复状态未能更新：{terminal_error}")
            raise WorkspaceMutationPendingRepair("工作区变更自动恢复失败，仍需修复", current) from error

    try:
        _mark_workspace_mutation_started(project_root, intent["intentKey"])
    except Exception as error:
        current = _workspace_mutation_row(project_root, intent["intentKey"])
        raise WorkspaceMutationPendingRepair("工作区变更意图已持久化，但未能安全进入执行态", current) from error

    try:
        if validate_mutation is not None:
            validate_mutation()
        if before_mutation is not None:
            before_mutation()
        result = mutation()
        if after_mutation is not None:
            after_mutation(result)
    except (WorkspaceMutationPendingRepair, WorkspaceMutationRepairRequired) as error:
        try:
            current = _finalize_workspace_mutation_intent(
                project_root,
                intent["intentKey"],
                status="pending_repair",
                error=error,
            )
            error.intent = current
        except Exception as terminal_error:
            error.add_note(f"工作区变更终态未能更新，保留 pending_repair 意图：{terminal_error}")
        raise
    except Exception as error:
        try:
            _finalize_workspace_mutation_intent(
                project_root,
                intent["intentKey"],
                status="failed",
                error=error,
            )
        except Exception as terminal_error:
            error.add_note(f"工作区变更终态未能更新，保留 pending_repair 意图：{terminal_error}")
        raise

    try:
        _finalize_workspace_mutation_intent(
            project_root,
            intent["intentKey"],
            status="success",
            result=result,
        )
    except Exception as error:
        current = _workspace_mutation_row(project_root, intent["intentKey"])
        raise WorkspaceMutationPendingRepair(
            "工作区变更已执行，但成功终态未持久化；禁止以同一 requestKey 重复执行",
            current,
        ) from error
    return result


def _ensure_default_owner(connection: sqlite3.Connection, user_workspace_key: str) -> None:
    timestamp = now_text()
    connection.execute(
        """
        INSERT INTO user_workspace_members
        (user_workspace_key, member_key, display_name, role, enabled, created_at, updated_at)
        VALUES (?, 'local-owner', '本机所有者', 'owner', 1, ?, ?)
        ON CONFLICT(user_workspace_key, member_key) DO NOTHING
        """,
        (user_workspace_key, timestamp, timestamp),
    )


def list_user_workspace_members(project_root: Path, user_workspace_key: str) -> list[dict[str, Any]]:
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    database_path = credential_database_path(project_root)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_credential_schema(connection)
        _ensure_default_owner(connection, key)
        connection.commit()
        rows = connection.execute(
            """
            SELECT members.member_key, members.display_name, members.role, members.enabled,
                   members.created_at, members.updated_at,
                   CASE
                       WHEN members.member_key = 'local-owner' THEN EXISTS(
                           SELECT 1 FROM user_workspace_credentials workspace_credentials
                           WHERE workspace_credentials.user_workspace_key = members.user_workspace_key
                       )
                       ELSE EXISTS(
                           SELECT 1 FROM user_workspace_member_credentials member_credentials
                           WHERE member_credentials.user_workspace_key = members.user_workspace_key
                             AND member_credentials.member_key = members.member_key
                       )
                   END AS password_configured
            FROM user_workspace_members members
            WHERE members.user_workspace_key = ?
            ORDER BY CASE members.role WHEN 'owner' THEN 0 WHEN 'editor' THEN 1 ELSE 2 END,
                     members.created_at, members.member_key
            """,
            (key,),
        ).fetchall()
    return [_public_user_workspace_member(row) for row in rows]


def _count_enabled_user_workspace_members(project_root: Path, user_workspace_key: str) -> int:
    """Count members without creating the credential database or its schema."""
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    database_path = credential_database_path(project_root)
    if not database_path.is_file():
        return 1
    try:
        connection = sqlite3.connect(
            f"{database_path.resolve().as_uri()}?mode=ro",
            uri=True,
            timeout=30,
        )
    except sqlite3.OperationalError:
        if not database_path.exists():
            return 1
        raise
    with closing(connection):
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'user_workspace_members'"
        ).fetchone()
        if table_exists is None:
            return 1
        row = connection.execute(
            """
            SELECT COUNT(*)
            FROM user_workspace_members
            WHERE user_workspace_key = ?
              AND member_key <> 'local-owner'
              AND enabled <> 0
            """,
            (key,),
        ).fetchone()
    return 1 + int((row or [0])[0] or 0)


def _public_user_workspace_member(row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
    return {
        "memberKey": row["member_key"] if isinstance(row, sqlite3.Row) else row[0],
        "displayName": row["display_name"] if isinstance(row, sqlite3.Row) else row[1],
        "role": row["role"] if isinstance(row, sqlite3.Row) else row[2],
        "enabled": bool(row["enabled"] if isinstance(row, sqlite3.Row) else row[3]),
        "passwordConfigured": bool(row["password_configured"] if isinstance(row, sqlite3.Row) else row[6]),
        "createdAt": row["created_at"] if isinstance(row, sqlite3.Row) else row[4],
        "updatedAt": row["updated_at"] if isinstance(row, sqlite3.Row) else row[5],
    }


def set_user_workspace_member(
    project_root: Path,
    user_workspace_key: str,
    member_key: str,
    display_name: str,
    role: str,
    *,
    enabled: bool = True,
    password: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    parent_key = _validated_workspace_key(user_workspace_key, "用户工作区")
    key = _validated_workspace_key(member_key, "成员")
    normalized_role = str(role or "").strip().lower()
    if normalized_role not in {"owner", "editor", "viewer"}:
        raise ValueError("成员角色只支持 owner、editor 或 viewer")
    name = str(display_name or "").strip()
    if not name or len(name) > 80:
        raise ValueError("成员名称必须为 1-80 个字符")
    if key == "local-owner" and (normalized_role != "owner" or not enabled):
        raise ValueError("本地默认所有者不能停用或降级")
    timestamp = now_text()
    database_path = credential_database_path(project_root)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    owns_connection = connection is None
    active_connection = connection or sqlite3.connect(database_path)
    try:
        _ensure_credential_schema(active_connection)
        _ensure_default_owner(active_connection, parent_key)
        active_connection.execute(
            """
            INSERT INTO user_workspace_members
            (user_workspace_key, member_key, display_name, role, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_workspace_key, member_key) DO UPDATE SET
                display_name = excluded.display_name,
                role = excluded.role,
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
            """,
            (parent_key, key, name, normalized_role, 1 if enabled else 0, timestamp, timestamp),
        )
        if key != "local-owner" and password is not None:
            record = _password_record(password)
            active_connection.execute(
                """
                INSERT INTO user_workspace_member_credentials (
                    user_workspace_key, member_key, password_hash, password_salt,
                    password_iterations, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_workspace_key, member_key) DO UPDATE SET
                    password_hash = excluded.password_hash,
                    password_salt = excluded.password_salt,
                    password_iterations = excluded.password_iterations,
                    updated_at = excluded.updated_at
                """,
                (
                    parent_key,
                    key,
                    record["passwordHash"],
                    record["passwordSalt"],
                    int(record["passwordIterations"]),
                    record["passwordUpdatedAt"],
                ),
            )
        row = active_connection.execute(
            """
            SELECT members.member_key, members.display_name, members.role, members.enabled,
                   members.created_at, members.updated_at,
                   CASE
                       WHEN members.member_key = 'local-owner' THEN EXISTS(
                           SELECT 1 FROM user_workspace_credentials workspace_credentials
                           WHERE workspace_credentials.user_workspace_key = members.user_workspace_key
                       )
                       ELSE EXISTS(
                           SELECT 1 FROM user_workspace_member_credentials member_credentials
                           WHERE member_credentials.user_workspace_key = members.user_workspace_key
                             AND member_credentials.member_key = members.member_key
                       )
                   END AS password_configured
            FROM user_workspace_members members
            WHERE members.user_workspace_key = ? AND members.member_key = ?
            """,
            (parent_key, key),
        ).fetchone()
        if row is None:
            raise RuntimeError("成员写入后未能读取回执")
        if owns_connection:
            active_connection.commit()
        return _public_user_workspace_member(row)
    except Exception:
        if owns_connection:
            active_connection.rollback()
        raise
    finally:
        if owns_connection:
            active_connection.close()


def user_workspace_member_role(project_root: Path, user_workspace_key: str, member_key: str) -> str:
    key = _validated_workspace_key(member_key or "local-owner", "成员")
    member = next(
        (item for item in list_user_workspace_members(project_root, user_workspace_key) if item["memberKey"] == key and item["enabled"]),
        None,
    )
    if not member:
        raise ValueError("成员不存在或已停用")
    return str(member["role"])


def verify_user_workspace_member_password(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    member_key: str,
    password: str,
) -> bool:
    parent_key = _validated_workspace_key(user_workspace_key, "用户工作区")
    key = _validated_workspace_key(member_key or "local-owner", "成员")
    find_user_workspace(project_root, default_db_path, parent_key)
    if key == "local-owner":
        return verify_user_workspace_password(project_root, default_db_path, parent_key, password)
    try:
        user_workspace_member_role(project_root, parent_key, key)
    except ValueError:
        return False
    database_path = credential_database_path(project_root)
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        _ensure_credential_schema(connection)
        row = connection.execute(
            """
            SELECT password_hash, password_salt, password_iterations
            FROM user_workspace_member_credentials
            WHERE user_workspace_key = ? AND member_key = ?
            """,
            (parent_key, key),
        ).fetchone()
    if not row:
        return False
    try:
        salt = bytes.fromhex(str(row[1] or ""))
        iterations = int(row[2] or PASSWORD_ITERATIONS)
    except (TypeError, ValueError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, iterations).hex()
    return hmac.compare_digest(str(row[0] or ""), actual)


def _read_credential(project_root: Path, user_workspace_key: str) -> dict[str, Any] | None:
    target = credential_database_path(project_root)
    if not target.is_file():
        return None
    try:
        connection = sqlite3.connect(
            f"{target.resolve().as_uri()}?mode=ro",
            uri=True,
            timeout=30,
        )
    except sqlite3.OperationalError:
        if not target.exists():
            return None
        raise
    with closing(connection):
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'user_workspace_credentials'"
        ).fetchone()
        if table_exists is None:
            return None
        row = connection.execute(
            """
            SELECT password_hash, password_salt, password_iterations, updated_at
            FROM user_workspace_credentials
            WHERE user_workspace_key = ?
            """,
            (user_workspace_key,),
        ).fetchone()
    if not row:
        return None
    return {
        "passwordHash": row[0],
        "passwordSalt": row[1],
        "passwordIterations": row[2],
        "passwordUpdatedAt": row[3],
    }


def _write_credential(
    project_root: Path,
    user_workspace_key: str,
    record: dict[str, Any] | None,
    *,
    connection: sqlite3.Connection | None = None,
) -> None:
    target = credential_database_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    owns_connection = connection is None
    active_connection = connection or sqlite3.connect(target, timeout=30)
    try:
        _ensure_credential_schema(active_connection)
        if record is None:
            active_connection.execute(
                "DELETE FROM user_workspace_credentials WHERE user_workspace_key = ?",
                (user_workspace_key,),
            )
        else:
            active_connection.execute(
                """
                INSERT INTO user_workspace_credentials (
                    user_workspace_key,
                    password_hash,
                    password_salt,
                    password_iterations,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_workspace_key) DO UPDATE SET
                    password_hash = excluded.password_hash,
                    password_salt = excluded.password_salt,
                    password_iterations = excluded.password_iterations,
                    updated_at = excluded.updated_at
                """,
                (
                    user_workspace_key,
                    record["passwordHash"],
                    record["passwordSalt"],
                    int(record["passwordIterations"]),
                    record["passwordUpdatedAt"],
                ),
            )
        if owns_connection:
            active_connection.commit()
    except Exception:
        if owns_connection:
            active_connection.rollback()
        raise
    finally:
        if owns_connection:
            active_connection.close()


def _migrate_legacy_credentials(project_root: Path, payload: dict[str, Any]) -> bool:
    changed = False
    for user_workspace in payload.get("userWorkspaces", []):
        if not isinstance(user_workspace, dict):
            continue
        user_workspace_key = str(user_workspace.get("key") or "")
        legacy_hash = str(user_workspace.get("passwordHash") or "")
        if user_workspace_key and legacy_hash and _read_credential(project_root, user_workspace_key) is None:
            _write_credential(
                project_root,
                user_workspace_key,
                {
                    "passwordHash": legacy_hash,
                    "passwordSalt": str(user_workspace.get("passwordSalt") or ""),
                    "passwordIterations": int(user_workspace.get("passwordIterations") or PASSWORD_ITERATIONS),
                    "passwordUpdatedAt": str(user_workspace.get("passwordUpdatedAt") or now_text()),
                },
            )
        for key in ("passwordHash", "passwordSalt", "passwordIterations", "passwordUpdatedAt"):
            if key in user_workspace:
                user_workspace.pop(key, None)
                changed = True
    return changed


def load_workspace_registry(project_root: Path, default_db_path: Path) -> dict[str, Any]:
    with workspace_registry_lifecycle(project_root):
        target = registry_path(project_root)
        if not target.exists():
            payload = {
                "schemaVersion": REGISTRY_SCHEMA_VERSION,
                "defaultUserWorkspaceKey": DEFAULT_USER_WORKSPACE_KEY,
                "userWorkspaces": [_default_user_workspace()],
                "workspaces": [_default_workspace(default_db_path)],
            }
            _write_registry(project_root, payload)
            return payload
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"工作区注册表无法读取：{error}") from error
        if not isinstance(payload, dict):
            raise ValueError("工作区注册表格式错误")
        payload, changed = _normalise_registry(payload, default_db_path)
        changed = _migrate_legacy_credentials(project_root, payload) or changed
        if changed:
            _write_registry(project_root, payload)
        return payload


def workspace_settings_context(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, str]:
    """Resolve display context through the workspace catalog lifecycle."""

    registry = load_workspace_registry(project_root, default_db_path)
    user_workspace = next(
        (item for item in registry.get("userWorkspaces", []) if item.get("key") == user_workspace_key),
        {},
    )
    workspace = next(
        (item for item in registry.get("workspaces", []) if item.get("key") == workspace_key),
        {},
    )
    return {
        "userWorkspaceKey": user_workspace_key,
        "userWorkspaceName": str(user_workspace.get("name") or user_workspace_key),
        "workspaceKey": workspace_key,
        "workspaceName": str(workspace.get("name") or workspace_key),
    }


def load_workspace_settings_state(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    context = workspace_settings_context(
        project_root, default_db_path, user_workspace_key, workspace_key
    )
    state = settings_registry.load_settings_state(
        project_root, default_db_path, user_workspace_key, workspace_key
    )
    return {**state, "context": context}


def find_user_workspace(project_root: Path, default_db_path: Path, user_workspace_key: str) -> dict[str, Any]:
    key = _validated_workspace_key(user_workspace_key or DEFAULT_USER_WORKSPACE_KEY, "用户工作区")
    registry = load_workspace_registry(project_root, default_db_path)
    user_workspace = next(
        (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == key),
        None,
    )
    if not user_workspace:
        raise ValueError(f"用户工作区不存在：{key}")
    return user_workspace


def public_user_workspace(project_root: Path, user_workspace: dict[str, Any]) -> dict[str, Any]:
    credential = _read_credential(project_root, str(user_workspace.get("key") or ""))
    return {
        **user_workspace,
        "passwordRequired": credential is not None,
        "passwordUpdatedAt": credential.get("passwordUpdatedAt") if credential else None,
    }


def user_workspace_password_required(project_root: Path, user_workspace_key: str) -> bool:
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    return _read_credential(project_root, key) is not None


def list_user_workspaces(
    project_root: Path,
    default_db_path: Path,
    *,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    registry = load_workspace_registry(project_root, default_db_path)
    counts: dict[str, int] = {}
    for workspace in registry["workspaces"]:
        if isinstance(workspace, dict) and workspace.get("status") != "archived":
            parent_key = str(workspace.get("userWorkspaceKey") or "")
            counts[parent_key] = counts.get(parent_key, 0) + 1
    result = []
    for item in registry["userWorkspaces"]:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        if status != "active" and not (include_archived and status == "archived"):
            continue
        key = str(item.get("key") or "")
        result.append({
            **public_user_workspace(project_root, item),
            "workspaceCount": counts.get(key, 0),
            "memberCount": _count_enabled_user_workspace_members(project_root, key),
        })
    return result


def _password_record(password: str) -> dict[str, Any]:
    value = str(password or "")
    if not 6 <= len(value) <= 128:
        raise ValueError("密码长度必须为 6-128 个字符")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return {
        "passwordHash": digest.hex(),
        "passwordSalt": salt.hex(),
        "passwordIterations": PASSWORD_ITERATIONS,
        "passwordUpdatedAt": now_text(),
    }


def verify_user_workspace_password(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    password: str,
) -> bool:
    find_user_workspace(project_root, default_db_path, user_workspace_key)
    credential = _read_credential(project_root, _validated_workspace_key(user_workspace_key, "用户工作区"))
    if credential is None:
        return True
    expected = str(credential.get("passwordHash") or "")
    try:
        salt = bytes.fromhex(str(credential.get("passwordSalt") or ""))
        iterations = int(credential.get("passwordIterations") or PASSWORD_ITERATIONS)
    except (TypeError, ValueError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, iterations).hex()
    return hmac.compare_digest(expected, actual)


def set_user_workspace_password(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    password: str | None,
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        user_workspace = next(
            (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == key),
            None,
        )
        if not user_workspace:
            raise ValueError(f"用户工作区不存在：{key}")
        record = None if password is None else _password_record(password)
        _write_credential(project_root, key, record, connection=connection)
        if connection is None:
            user_workspace["updatedAt"] = now_text()
            _write_registry(project_root, registry)
            return public_user_workspace(project_root, user_workspace)
        return {
            **user_workspace,
            "passwordRequired": record is not None,
            "passwordUpdatedAt": record.get("passwordUpdatedAt") if record else None,
        }


def find_workspace(project_root: Path, default_db_path: Path, workspace_key: str) -> dict[str, Any]:
    key = _validated_workspace_key(workspace_key or DEFAULT_WORKSPACE_KEY)
    registry = load_workspace_registry(project_root, default_db_path)
    workspace = next((item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == key), None)
    if not workspace:
        raise ValueError(f"工作区不存在：{key}")
    return workspace


def _registered_workspace_storage_engine(
    workspace: dict[str, Any],
    *,
    allow_legacy_sqlite: bool,
) -> str:
    engine = str(workspace.get("storageEngine") or "").strip().lower()
    if not engine:
        raise ValueError("工作区缺少显式存储引擎")
    if engine == WORKSPACE_STORAGE_ENGINE:
        return engine
    if engine == "sqlite" and allow_legacy_sqlite:
        return engine
    if engine == "sqlite":
        raise ValueError(
            "普通工作区运行时仅支持 DuckDB；SQLite 工作区必须先由 CodingAgent 离线迁移"
        )
    raise ValueError(f"工作区存储引擎无效：{engine}")


def resolve_workspace_storage_path(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    allow_archived: bool = False,
    expected_user_workspace_key: str | None = None,
    allow_legacy_sqlite: bool = False,
) -> tuple[dict[str, Any], Path]:
    workspace = find_workspace(project_root, default_db_path, workspace_key)
    if expected_user_workspace_key:
        expected_parent = _validated_workspace_key(expected_user_workspace_key, "用户工作区")
        if workspace.get("userWorkspaceKey") != expected_parent:
            raise ValueError("该数据环境不属于当前用户工作区")
    if workspace.get("status") == "archived" and not allow_archived:
        raise ValueError(f"工作区已归档：{workspace.get('name') or workspace.get('key')}")
    raw_path = str(workspace.get("databasePath") or "").strip()
    if not raw_path:
        raise ValueError("工作区缺少数据库路径")
    project_root = project_root.resolve()
    raw_database_path = Path(raw_path)
    database_candidate = (
        raw_database_path
        if raw_database_path.is_absolute()
        else project_root / raw_database_path
    )
    lexical_database_path = Path(os.path.abspath(database_candidate))
    resolved_default_path = Path(default_db_path).expanduser().resolve()
    allowed_root = Path(os.path.abspath(workspaces_root(project_root)))
    if lexical_database_path.resolve() == resolved_default_path:
        _require_workspace_database_path_without_links(project_root, lexical_database_path)
    elif allowed_root in lexical_database_path.parents:
        _require_workspace_database_path_without_links(allowed_root, lexical_database_path)
    else:
        raise ValueError("工作区数据库路径越界")
    database_path = lexical_database_path.resolve()
    resolved_allowed_root = allowed_root.resolve()
    if database_path != resolved_default_path and resolved_allowed_root not in database_path.parents:
        raise ValueError("工作区数据库路径越界")
    if not database_path.is_file():
        raise ValueError(f"工作区数据库不存在：{database_path}")
    engine = _registered_workspace_storage_engine(
        workspace,
        allow_legacy_sqlite=allow_legacy_sqlite,
    )
    expected_suffixes = {"sqlite": {".sqlite", ".sqlite3", ".db"}, "duckdb": {".duckdb"}}
    if engine not in expected_suffixes:
        raise ValueError(f"工作区存储引擎无效：{engine}")
    if database_path.suffix.lower() not in expected_suffixes[engine]:
        raise ValueError("工作区存储引擎与数据库路径不一致")
    return workspace, database_path


def resolve_workspace_database(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    allow_archived: bool = False,
    expected_user_workspace_key: str | None = None,
) -> tuple[dict[str, Any], Path]:
    """Fail closed for the retired SQLite-only workspace resolver."""

    raise ValueError(
        "resolve_workspace_database() 已退役；普通运行时必须使用 resolve_workspace_store()"
    )


def resolve_workspace_store(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    allow_archived: bool = False,
    expected_user_workspace_key: str | None = None,
):
    from storage_engine import WorkspaceStorageDescriptor, workspace_store

    workspace, database_path = resolve_workspace_storage_path(
        project_root,
        default_db_path,
        workspace_key,
        allow_archived=allow_archived,
        expected_user_workspace_key=expected_user_workspace_key,
    )
    descriptor = WorkspaceStorageDescriptor(
        engine=_registered_workspace_storage_engine(
            workspace,
            allow_legacy_sqlite=False,
        ),
        database_path=database_path,
        user_workspace_key=str(workspace.get("userWorkspaceKey") or ""),
        workspace_key=str(workspace.get("key") or workspace_key),
    )
    return workspace, workspace_store(descriptor, project_root=project_root)


def switch_workspace_storage(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    expected_user_workspace_key: str,
    expected_engine: str,
    expected_database_path: str,
    target_engine: str,
    target_database_path: str,
    activation_key: str,
    migration_manifest_path: str,
    state: str,
) -> dict[str, Any]:
    """Atomically publish one prevalidated storage target in the registry.

    This function moves no files and performs no compatibility fallback.  The
    caller must stage and validate the target first, then pass both the exact
    expected source identity and the exact target identity.  Replays are only
    accepted when the same activation key already owns the published state.
    """

    user_key = _validated_workspace_key(expected_user_workspace_key, "用户工作区")
    key = _validated_workspace_key(workspace_key)
    source_engine = str(expected_engine or "").strip().lower()
    destination_engine = str(target_engine or "").strip().lower()
    if source_engine not in {"sqlite", "duckdb"} or destination_engine not in {"sqlite", "duckdb"}:
        raise ValueError("工作区存储切换引擎无效")
    if source_engine == destination_engine:
        raise ValueError("工作区存储切换的来源与目标引擎不能相同")
    normalized_state = str(state or "").strip()
    if normalized_state not in {"active", "rolledBack"}:
        raise ValueError("工作区存储切换状态无效")
    stable_activation_key = str(activation_key or "").strip()
    if not stable_activation_key or len(stable_activation_key) > 200:
        raise ValueError("storage activationKey 必须为 1-200 个字符")

    expected_source = _workspace_intent_database_path(
        project_root,
        default_db_path,
        expected_database_path,
    )
    expected_target = _workspace_intent_database_path(
        project_root,
        default_db_path,
        target_database_path,
    )
    manifest_path = _workspace_intent_database_path(
        project_root,
        default_db_path,
        migration_manifest_path,
    )
    duckdb_path = expected_target if destination_engine == "duckdb" else expected_source
    sqlite_path = expected_source if source_engine == "sqlite" else expected_target
    if duckdb_path.parent != manifest_path.parent:
        raise ValueError("DuckDB 数据库与迁移清单必须位于同一沙盒目录")
    if sqlite_path != default_db_path.resolve() and sqlite_path.parent != duckdb_path.parent:
        raise ValueError("非默认工作区的存储切换来源与目标必须位于同一沙盒目录")
    if not expected_target.is_file() or path_is_symlink_or_junction(expected_target):
        raise ValueError("存储切换目标数据库不存在或不是可信普通文件")
    if not manifest_path.is_file() or path_is_symlink_or_junction(manifest_path):
        raise ValueError("存储切换迁移清单不存在或不是可信普通文件")
    target_suffixes = {"sqlite": {".sqlite", ".sqlite3", ".db"}, "duckdb": {".duckdb"}}
    if expected_target.suffix.lower() not in target_suffixes[destination_engine]:
        raise ValueError("存储切换目标引擎与路径扩展名不一致")

    source_relative = _workspace_intent_relative_path(project_root, expected_source)
    target_relative = _workspace_intent_relative_path(project_root, expected_target)
    manifest_relative = _workspace_intent_relative_path(project_root, manifest_path)
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next(
            (
                item
                for item in registry["workspaces"]
                if isinstance(item, dict) and item.get("key") == key
            ),
            None,
        )
        if workspace is None:
            raise ValueError(f"工作区不存在：{key}")
        if workspace.get("userWorkspaceKey") != user_key:
            raise ValueError("该数据环境不属于当前用户工作区")
        current_engine = str(workspace.get("storageEngine") or "").strip().lower()
        current_path = str(workspace.get("databasePath") or "").strip()
        current_migration = (
            workspace.get("storageMigration")
            if isinstance(workspace.get("storageMigration"), dict)
            else {}
        )
        if current_engine == destination_engine and current_path == target_relative:
            if (
                current_migration.get("activationKey") == stable_activation_key
                and current_migration.get("state") == normalized_state
                and current_migration.get("manifestPath") == manifest_relative
            ):
                return workspace
            raise WorkspaceMutationRepairRequired("工作区已指向目标引擎，但迁移身份不一致")
        if current_engine != source_engine or current_path != source_relative:
            raise WorkspaceMutationRepairRequired("工作区当前存储身份与切换前置条件不一致")

        timestamp = now_text()
        workspace["storageEngine"] = destination_engine
        workspace["databasePath"] = target_relative
        workspace["storageMigration"] = {
            "activationKey": stable_activation_key,
            "fromDatabasePath": source_relative,
            "fromEngine": source_engine,
            "manifestPath": manifest_relative,
            "state": normalized_state,
            "toDatabasePath": target_relative,
            "toEngine": destination_engine,
            "updatedAt": timestamp,
        }
        workspace["updatedAt"] = timestamp
        _write_registry(project_root, registry)
        return workspace


def prepare_workspace_duckdb_candidate(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    project = Path(project_root).resolve()
    with workspace_operation_lifecycle(project, user_workspace_key, workspace_key):
        workspace, source = resolve_workspace_storage_path(
            project,
            default_db_path,
            workspace_key,
            expected_user_workspace_key=user_workspace_key,
            allow_legacy_sqlite=True,
        )
        if str(workspace.get("storageEngine") or "").strip().lower() != "sqlite":
            raise StorageMigrationError("只有 SQLite 沙盒可以准备 DuckDB 迁移候选", engine="sqlite")
        return prepare_duckdb_migration_candidate(
            project,
            default_db_path,
            source,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        )


def _publish_workspace_storage_switch(
    project_root: Path,
    default_db_path: Path,
    payload: dict[str, Any],
    *,
    rollback: bool,
) -> dict[str, Any]:
    project = Path(project_root).resolve()
    plan = validate_workspace_storage_switch(project, default_db_path, payload, rollback=rollback)
    workspace = switch_workspace_storage(
        project,
        default_db_path,
        plan.workspace_key,
        expected_user_workspace_key=plan.user_workspace_key,
        expected_engine=plan.expected_engine,
        expected_database_path=plan.expected_database_path,
        target_engine=plan.target_engine,
        target_database_path=plan.target_database_path,
        activation_key=plan.activation_key,
        migration_manifest_path=plan.manifest_path,
        state=plan.state,
    )
    return {
        "workspace": workspace,
        "activationKey": plan.activation_key,
        "manifestPath": plan.manifest_path,
        "sourceSha256": plan.source_sha256,
        "candidateSha256": plan.candidate_sha256,
        "productValidation": plan.product_validation,
        "state": plan.state,
    }


def _storage_switch_request_key(
    action: str,
    user_workspace_key: str,
    workspace_key: str,
    request_key: str,
) -> str:
    identity = f"{action}\0{user_workspace_key}\0{workspace_key}\0{request_key}"
    return f"workspace-storage-{action}-{hashlib.sha256(identity.encode('utf-8')).hexdigest()}"


def _workspace_storage_switch(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    manifest_path: Path,
    *,
    rollback: bool,
    expected_activation_key: str,
    request_key: str,
    actor: str,
    role: str,
    source: str,
) -> dict[str, Any]:
    project = Path(project_root).resolve()
    stable_request_key = str(request_key or "").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise ValueError("requestKey 必须为 1-200 个字符")
    action_name = "rollback" if rollback else "activate"
    mutation_request_key = _storage_switch_request_key(
        action_name,
        user_workspace_key,
        workspace_key,
        stable_request_key,
    )
    with workspace_operation_lifecycle(project, user_workspace_key, workspace_key):
        _, _, _, manifest_digest = load_workspace_migration_manifest(
            project,
            default_db_path,
            manifest_path,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
        )
        if expected_activation_key != manifest_digest:
            raise WorkspaceStorageConfirmationMismatch("activationKey 与当前迁移清单摘要不一致")
        payload = {
            "activationKey": expected_activation_key,
            "businessRequestKey": stable_request_key,
            "manifestPath": migration_artifact_relative_path(project, manifest_path),
            "userWorkspaceKey": user_workspace_key,
            "workspaceKey": workspace_key,
        }
        result = run_workspace_registry_mutation(
            project,
            request_key=mutation_request_key,
            action=f"workspace.storage.{action_name}",
            actor=actor,
            role=role,
            source=source,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            payload=payload,
            mutation=lambda: _publish_workspace_storage_switch(
                project,
                default_db_path,
                payload,
                rollback=rollback,
            ),
            recovery=lambda intent: _reconcile_workspace_storage_switch_intent(
                project,
                default_db_path,
                intent,
            ),
        )
    if not isinstance(result, dict):
        raise StorageMigrationError("存储切换回执格式错误", engine="duckdb")
    return result


def activate_workspace_duckdb_candidate(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    manifest_path: Path,
    *,
    expected_activation_key: str,
    request_key: str,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    return _workspace_storage_switch(
        project_root,
        default_db_path,
        user_workspace_key,
        workspace_key,
        manifest_path,
        rollback=False,
        expected_activation_key=expected_activation_key,
        request_key=request_key,
        actor=actor,
        role=role,
        source=source,
    )


def rollback_workspace_duckdb_activation(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    manifest_path: Path,
    *,
    expected_activation_key: str,
    request_key: str,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    return _workspace_storage_switch(
        project_root,
        default_db_path,
        user_workspace_key,
        workspace_key,
        manifest_path,
        rollback=True,
        expected_activation_key=expected_activation_key,
        request_key=request_key,
        actor=actor,
        role=role,
        source=source,
    )


def _reconcile_workspace_storage_switch_intent(
    project_root: Path,
    default_db_path: Path,
    intent: dict[str, Any],
) -> dict[str, Any]:
    action = str(intent.get("action") or "")
    if action not in _WORKSPACE_STORAGE_SWITCH_ACTIONS:
        raise StorageMigrationError("存储切换恢复收到不匹配的意图", engine="duckdb")
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else None
    if payload is None:
        raise StorageMigrationError("存储切换意图缺少耐久参数", engine="duckdb")
    return _publish_workspace_storage_switch(
        project_root,
        default_db_path,
        payload,
        rollback=action.endswith("rollback"),
    )


def _workspace_key_for_name(name: str, existing_keys: set[str], fallback: str = "workspace") -> str:
    ascii_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32]
    base = ascii_slug or fallback
    for _ in range(20):
        candidate = f"{base}-{uuid.uuid4().hex[:8]}"
        if candidate not in existing_keys:
            return candidate
    raise ValueError("无法生成唯一工作区键")


def _reserved_workspace_artifact_keys(project_root: Path) -> set[str]:
    """Keep detached data and recovery history from being rebound to a new workspace."""
    root = workspaces_root(project_root)
    if not root.exists():
        return set()
    reserved: set[str] = set()
    snapshots_root = root / ".snapshots"
    if snapshots_root.exists() and not path_is_symlink_or_junction(snapshots_root):
        for user_directory in snapshots_root.iterdir():
            if not user_directory.is_dir() or path_is_symlink_or_junction(user_directory):
                continue
            for source_directory in user_directory.iterdir():
                if (
                    source_directory.is_dir()
                    and not path_is_symlink_or_junction(source_directory)
                    and WORKSPACE_KEY_PATTERN.fullmatch(source_directory.name)
                ):
                    reserved.add(source_directory.name)
    for user_directory in root.iterdir():
        if (
            user_directory.name == ".snapshots"
            or not user_directory.is_dir()
            or path_is_symlink_or_junction(user_directory)
        ):
            continue
        for workspace_directory in user_directory.iterdir():
            if (
                workspace_directory.is_dir()
                and not path_is_symlink_or_junction(workspace_directory)
                and WORKSPACE_KEY_PATTERN.fullmatch(workspace_directory.name)
            ):
                reserved.add(workspace_directory.name)
    return reserved


def _create_user_workspace_once(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    password: str | None = None,
    source_workspace_key: str = DEFAULT_WORKSPACE_KEY,
    planned_user_key: str | None = None,
    planned_primary_key: str | None = None,
    storage_engine: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    settings_registry.ensure_settings_migrated(project_root, default_db_path)
    user_name = str(name or "").strip()
    if not user_name or len(user_name) > 80:
        raise ValueError("用户工作区名称必须为 1-80 个字符")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        users = [item for item in registry["userWorkspaces"] if isinstance(item, dict)]
        if any(str(item.get("name") or "").casefold() == user_name.casefold() for item in users):
            raise ValueError(f"用户工作区名称已存在：{user_name}")
        existing_keys = {
            str(item.get("key") or "")
            for collection in (registry["userWorkspaces"], registry["workspaces"])
            for item in collection
            if isinstance(item, dict)
        }
        user_key = (
            _validated_workspace_key(planned_user_key, "用户工作区")
            if planned_user_key
            else _workspace_key_for_name(user_name, existing_keys, "user")
        )
        primary_key = (
            _validated_workspace_key(planned_primary_key)
            if planned_primary_key
            else _workspace_key_for_name("workspace-1", existing_keys | {user_key})
        )
        if user_key in existing_keys or primary_key in existing_keys or primary_key == user_key:
            raise ValueError("工作区创建计划中的键已被占用")
        source_workspace, source_database = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            source_workspace_key,
        )
        source_engine = _registered_workspace_storage_engine(
            source_workspace,
            allow_legacy_sqlite=False,
        )
        target_engine = str(storage_engine or WORKSPACE_STORAGE_ENGINE).strip().lower()
        if source_engine != WORKSPACE_STORAGE_ENGINE or target_engine != WORKSPACE_STORAGE_ENGINE:
            raise ValueError("新用户工作区的来源和目标必须使用 DuckDB")
        relative_database = Path(WORKSPACES_DIRECTORY_NAME) / user_key / primary_key / WORKSPACE_DATABASE_NAME
        target_database = (project_root.resolve() / relative_database).resolve()
        target_database.parent.mkdir(parents=True, exist_ok=False)
        try:
            from storage_engine import create_blank_duckdb_database

            create_blank_duckdb_database(
                source_database,
                target_database,
                PRODUCT_METADATA_TABLES,
                project_root=project_root,
            )
            timestamp = now_text()
            user_workspace = {
                "key": user_key,
                "name": user_name,
                "status": "active",
                "defaultWorkspaceKey": primary_key,
                "createdAt": timestamp,
                "updatedAt": timestamp,
            }
            primary_workspace = {
                "key": primary_key,
                "name": "工作区 1",
                "type": "workspace",
                "userWorkspaceKey": user_key,
                "status": "active",
                "databasePath": relative_database.as_posix(),
                "storageEngine": target_engine,
                "createdFrom": source_workspace_key,
                "creationMode": "blank",
                "createdAt": timestamp,
                "updatedAt": timestamp,
                "archivedAt": None,
            }
            registry["userWorkspaces"].append(user_workspace)
            registry["workspaces"].append(primary_workspace)
            if password:
                _write_credential(project_root, user_key, _password_record(password))
            _write_registry(project_root, registry)
            settings_registry.initialize_user_workspace_settings(project_root, default_db_path, user_key, primary_key)
            return public_user_workspace(project_root, user_workspace), primary_workspace
        except Exception as operation_error:
            repair_errors: list[str] = []
            if 'registry' in locals():
                registry["userWorkspaces"] = [item for item in registry["userWorkspaces"] if item.get("key") != user_key]
                registry["workspaces"] = [item for item in registry["workspaces"] if item.get("key") != primary_key]
                try:
                    _write_registry(project_root, registry)
                except Exception as error:
                    repair_errors.append(f"registry rollback: {error}")
            try:
                settings_registry.clear_created_context_settings(
                    project_root,
                    user_workspace_key=user_key if 'user_key' in locals() else None,
                    workspace_key=primary_key if 'primary_key' in locals() else None,
                )
            except Exception as error:
                repair_errors.append(f"settings rollback: {error}")
            if 'user_key' in locals():
                try:
                    _write_credential(project_root, user_key, None)
                except Exception as error:
                    repair_errors.append(f"credential rollback: {error}")
            if target_database.exists():
                try:
                    target_database.unlink()
                except Exception as error:
                    repair_errors.append(f"database rollback: {error}")
            current = target_database.parent
            while current != workspaces_root(project_root) and current.exists():
                try:
                    current.rmdir()
                except OSError:
                    break
                current = current.parent
            if repair_errors:
                raise WorkspaceMutationRepairRequired(
                    "用户工作区创建失败且补偿不完整：" + "; ".join(repair_errors),
                ) from operation_error
            raise


def _create_workspace_once(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    mode: str = "clone",
    source_workspace_key: str = DEFAULT_WORKSPACE_KEY,
    user_workspace_key: str | None = None,
    planned_workspace_key: str | None = None,
    restore_snapshot_key: str | None = None,
    storage_engine: str | None = None,
) -> dict[str, Any]:
    settings_registry.ensure_settings_migrated(project_root, default_db_path)
    workspace_name = str(name or "").strip()
    if not workspace_name or len(workspace_name) > 80:
        raise ValueError("工作区名称必须为 1-80 个字符")
    if mode not in {"blank", "clone", "restore"}:
        raise ValueError("工作区创建方式无效")
    if mode == "restore" and not restore_snapshot_key:
        raise ValueError("恢复工作区必须绑定恢复点")
    if mode != "restore" and restore_snapshot_key:
        raise ValueError("普通工作区创建不能绑定恢复点")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        source_workspace, source_database = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            source_workspace_key,
        )
        source_engine = _registered_workspace_storage_engine(
            source_workspace,
            allow_legacy_sqlite=False,
        )
        target_engine = str(storage_engine or WORKSPACE_STORAGE_ENGINE).strip().lower()
        if source_engine != WORKSPACE_STORAGE_ENGINE or target_engine != WORKSPACE_STORAGE_ENGINE:
            raise ValueError("工作区的来源和目标必须使用 DuckDB")
        parent_key = _validated_workspace_key(
            user_workspace_key or str(source_workspace.get("userWorkspaceKey") or DEFAULT_USER_WORKSPACE_KEY),
            "用户工作区",
        )
        parent_workspace = find_user_workspace(project_root, default_db_path, parent_key)
        if parent_workspace.get("status") != "active":
            raise ValueError("用户工作区已归档，不能创建新工作区")
        if source_workspace.get("userWorkspaceKey") != parent_key:
            raise ValueError("只能在同一用户工作区内复制或创建沙盒")
        existing = [
            item for item in registry["workspaces"]
            if isinstance(item, dict) and item.get("userWorkspaceKey") == parent_key
        ]
        if any(str(item.get("name") or "").casefold() == workspace_name.casefold() for item in existing):
            raise ValueError(f"工作区名称已存在：{workspace_name}")
        all_keys = {str(item.get("key") or "") for item in registry["workspaces"] if isinstance(item, dict)}
        key = (
            _validated_workspace_key(planned_workspace_key)
            if planned_workspace_key
            else _workspace_key_for_name(workspace_name, all_keys)
        )
        if key in all_keys:
            raise ValueError("工作区创建计划中的键已被占用")
        relative_database = Path(WORKSPACES_DIRECTORY_NAME) / parent_key / key / WORKSPACE_DATABASE_NAME
        target_database = (project_root.resolve() / relative_database).resolve()
        target_database.parent.mkdir(parents=True, exist_ok=False)
        try:
            if mode == "clone":
                from storage_engine import snapshot_adapter_for_engine

                snapshot_adapter_for_engine(
                    target_engine,
                    project_root=project_root,
                ).create_consistent_copy(source_database, target_database)
                from trade_history_store import bind_workspace_copy
                from import_update_coverage import bind_copy
                from workspace_snapshot_sanitizer import sanitize_snapshot_database

                sanitize_snapshot_database(project_root, target_engine, target_database)
                bind_copy(project_root, target_database, parent_key, source_workspace["key"], key)
                bind_workspace_copy(project_root, target_database, parent_key, source_workspace["key"], key)
            elif mode == "blank":
                from storage_engine import create_blank_duckdb_database

                create_blank_duckdb_database(
                    source_database,
                    target_database,
                    PRODUCT_METADATA_TABLES,
                    project_root=project_root,
                )
            else:
                from runtime_dependencies import load_duckdb

                target_connection = load_duckdb(project_root).connect(
                    str(target_database),
                    config=duckdb_restricted_connection_config(),
                )
                target_connection.close()
            timestamp = now_text()
            workspace = {
                "key": key,
                "name": workspace_name,
                "type": "workspace",
                "userWorkspaceKey": parent_key,
                "status": "active",
                "databasePath": relative_database.as_posix(),
                "storageEngine": target_engine,
                "createdFrom": (
                    f"snapshot:{_validated_workspace_key(restore_snapshot_key, '恢复点')}"
                    if mode == "restore"
                    else source_workspace.get("key")
                ),
                "creationMode": mode,
                "createdAt": timestamp,
                "updatedAt": timestamp,
                "archivedAt": None,
            }
            registry["workspaces"].append(workspace)
            _write_registry(project_root, registry)
            settings_registry.initialize_workspace_settings(
                project_root,
                default_db_path,
                parent_key,
                key,
                mode=mode,
                source_workspace_key=source_workspace.get("key") or source_workspace_key,
            )
            return workspace
        except Exception as operation_error:
            repair_errors: list[str] = []
            if 'registry' in locals() and 'key' in locals():
                registry["workspaces"] = [item for item in registry["workspaces"] if item.get("key") != key]
                try:
                    _write_registry(project_root, registry)
                except Exception as error:
                    repair_errors.append(f"registry rollback: {error}")
            try:
                settings_registry.clear_created_context_settings(project_root, workspace_key=key if 'key' in locals() else None)
            except Exception as error:
                repair_errors.append(f"settings rollback: {error}")
            try:
                _cleanup_unregistered_workspace_artifacts(
                    project_root, default_db_path, target_database, parent_key, key,
                )
            except Exception as error:
                repair_errors.append(f"database rollback: {error}")
            if repair_errors:
                raise WorkspaceMutationRepairRequired(
                    "工作区创建失败且补偿不完整：" + "; ".join(repair_errors),
                ) from operation_error
            raise


def _set_workspace_status_once(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    status: str,
    *,
    expected_user_workspace_key: str | None = None,
) -> dict[str, Any]:
    if status not in {"active", "archived"}:
        raise ValueError("工作区状态只支持 active 或 archived")
    key = _validated_workspace_key(workspace_key)
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next((item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == key), None)
        if not workspace:
            raise ValueError(f"工作区不存在：{key}")
        if expected_user_workspace_key and workspace.get("userWorkspaceKey") != expected_user_workspace_key:
            raise ValueError("该数据环境不属于当前用户工作区")
        parent_key = str(workspace.get("userWorkspaceKey") or "")
        if status == "active":
            parent_workspace = next(
                (
                    item for item in registry["userWorkspaces"]
                    if isinstance(item, dict) and item.get("key") == parent_key
                ),
                None,
            )
            if not parent_workspace or parent_workspace.get("status") != "active":
                raise ValueError("用户工作区已归档，不能激活子工作区")
            _, database_path = resolve_workspace_storage_path(
                project_root,
                default_db_path,
                key,
                allow_archived=True,
                expected_user_workspace_key=expected_user_workspace_key,
            )
            summary = workspace_summary(
                database_path,
                storage_engine=str(workspace.get("storageEngine") or ""),
                project_root=project_root,
            )
            if summary.get("health") != "ready":
                raise ValueError("归档工作区数据库尚不可读取，恢复未执行")
        active_siblings = [
            item for item in registry["workspaces"]
            if isinstance(item, dict)
            and item.get("userWorkspaceKey") == parent_key
            and item.get("status") != "archived"
            and item.get("key") != key
        ]
        if status == "archived" and workspace.get("status") != "archived" and not active_siblings:
            raise ValueError("每个用户工作区至少保留一个可用工作区")
        timestamp = now_text()
        workspace["status"] = status
        workspace["updatedAt"] = timestamp
        workspace["archivedAt"] = timestamp if status == "archived" else None
        workspace["purgeAfter"] = (
            (datetime.fromisoformat(timestamp) + timedelta(days=30)).isoformat(timespec="seconds")
            if status == "archived"
            else None
        )
        if status == "archived":
            user_workspace = next(
                (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == parent_key),
                None,
            )
            if user_workspace and user_workspace.get("defaultWorkspaceKey") == key:
                user_workspace["defaultWorkspaceKey"] = str(active_siblings[0].get("key") or "")
                user_workspace["updatedAt"] = timestamp
        _write_registry(project_root, registry)
        return workspace


def _validate_workspace_delete_once(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    expected_user_workspace_key: str | None = None,
    confirmation_name: str | None = None,
) -> None:
    key = _validated_workspace_key(workspace_key)
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next((item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == key), None)
        if not workspace:
            return
        if expected_user_workspace_key and workspace.get("userWorkspaceKey") != expected_user_workspace_key:
            raise ValueError("该工作区不属于当前用户工作区")
        require_workspace_delete_confirmation(confirmation_name, str(workspace.get("name") or ""))
        if workspace.get("status") != "archived":
            raise ValueError("只有回收站中的工作区才能彻底删除")
        database_path = _workspace_intent_database_path(
            project_root,
            default_db_path,
            workspace.get("databasePath"),
        )
        _validate_workspace_artifacts_available_for_delete(database_path)


def _delete_workspace_once(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    expected_user_workspace_key: str | None = None,
    confirmation_name: str | None = None,
) -> dict[str, Any]:
    key = _validated_workspace_key(workspace_key)
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next((item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == key), None)
        if not workspace:
            raise ValueError(f"工作区不存在：{key}")
        parent_key = str(workspace.get("userWorkspaceKey") or "")
        if expected_user_workspace_key and parent_key != expected_user_workspace_key:
            raise ValueError("该工作区不属于当前用户工作区")
        require_workspace_delete_confirmation(confirmation_name, str(workspace.get("name") or ""))
        if workspace.get("status") != "archived":
            raise ValueError("只有回收站中的工作区才能彻底删除")

        _, database_path = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            key,
            allow_archived=True,
            expected_user_workspace_key=expected_user_workspace_key,
        )
        storage_artifacts = _workspace_storage_file_artifacts(
            project_root,
            default_db_path,
            workspace,
            database_path,
        )
        moved: list[tuple[Path, Path]] = []
        try:
            for source in storage_artifacts:
                if not source.exists():
                    continue
                tombstone = source.with_name(f"{source.name}.deleting-{uuid.uuid4().hex[:8]}")
                _replace_workspace_artifact(source, tombstone)
                moved.append((source, tombstone))

            registry["workspaces"] = [
                item for item in registry["workspaces"]
                if not (isinstance(item, dict) and item.get("key") == key)
            ]
            user_workspace = next(
                (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == parent_key),
                None,
            )
            if user_workspace and user_workspace.get("defaultWorkspaceKey") == key:
                active_sibling = next(
                    (
                        item for item in registry["workspaces"]
                        if isinstance(item, dict)
                        and item.get("userWorkspaceKey") == parent_key
                        and item.get("status") != "archived"
                    ),
                    None,
                )
                user_workspace["defaultWorkspaceKey"] = str((active_sibling or {}).get("key") or "")
                user_workspace["updatedAt"] = now_text()
            _write_registry(project_root, registry)
        except Exception as operation_error:
            repair_errors: list[str] = []
            for source, tombstone in reversed(moved):
                if tombstone.exists():
                    try:
                        tombstone.replace(source)
                    except Exception as error:
                        repair_errors.append(f"restore {source}: {error}")
            if repair_errors:
                raise WorkspaceMutationRepairRequired(
                    "工作区删除失败且文件补偿不完整：" + "; ".join(repair_errors),
                ) from operation_error
            if isinstance(operation_error, PermissionError):
                raise WorkspaceMutationRepairRequired(str(operation_error)) from operation_error
            raise

        try:
            for _, tombstone in moved:
                _remove_workspace_storage_artifact(tombstone)
            _cleanup_workspace_storage_temporaries(database_path)
            settings_registry.clear_created_context_settings(project_root, workspace_key=key)
        except Exception as error:
            raise WorkspaceMutationRepairRequired(
                f"工作区已从注册表删除，但沙盒设置或待删除文件仍需清理：{error}"
            ) from error
        workspace_root = workspaces_root(project_root)
        parent_directory = workspace_root / parent_key
        current = database_path.parent
        while current != parent_directory and workspace_root in current.parents and current.exists():
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
        return {**workspace, "deletedAt": now_text()}


def _plan_user_workspace_creation(
    project_root: Path,
    default_db_path: Path,
    name: str,
    source_workspace_key: str,
) -> tuple[str, str, str, str]:
    user_name = str(name or "").strip()
    if not user_name or len(user_name) > 80:
        raise ValueError("用户工作区名称必须为 1-80 个字符")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        users = [item for item in registry["userWorkspaces"] if isinstance(item, dict)]
        if any(str(item.get("name") or "").casefold() == user_name.casefold() for item in users):
            raise ValueError(f"用户工作区名称已存在：{user_name}")
        source_workspace, _ = resolve_workspace_storage_path(project_root, default_db_path, source_workspace_key)
        storage_engine = _registered_workspace_storage_engine(
            source_workspace,
            allow_legacy_sqlite=False,
        )
        existing_keys = {
            str(item.get("key") or "")
            for collection in (registry["userWorkspaces"], registry["workspaces"])
            for item in collection
            if isinstance(item, dict)
        }
        existing_keys.update(_reserved_workspace_artifact_keys(project_root))
        user_key = _workspace_key_for_name(user_name, existing_keys, "user")
        primary_key = _workspace_key_for_name("workspace-1", existing_keys | {user_key})
    relative_database = Path(WORKSPACES_DIRECTORY_NAME) / user_key / primary_key / WORKSPACE_DATABASE_NAME
    return user_key, primary_key, relative_database.as_posix(), storage_engine


def _plan_workspace_creation(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    mode: str,
    source_workspace_key: str,
    user_workspace_key: str | None,
    storage_engine: str | None = None,
) -> tuple[str, str, str]:
    workspace_name = str(name or "").strip()
    if not workspace_name or len(workspace_name) > 80:
        raise ValueError("工作区名称必须为 1-80 个字符")
    if mode not in {"blank", "clone", "restore"}:
        raise ValueError("工作区创建方式无效")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        source_workspace, _ = resolve_workspace_storage_path(project_root, default_db_path, source_workspace_key)
        source_engine = _registered_workspace_storage_engine(
            source_workspace,
            allow_legacy_sqlite=False,
        )
        target_engine = str(storage_engine or WORKSPACE_STORAGE_ENGINE).strip().lower()
        if source_engine != WORKSPACE_STORAGE_ENGINE or target_engine != WORKSPACE_STORAGE_ENGINE:
            raise ValueError("工作区的来源和目标必须使用 DuckDB")
        parent_key = _validated_workspace_key(
            user_workspace_key or str(source_workspace.get("userWorkspaceKey") or DEFAULT_USER_WORKSPACE_KEY),
            "用户工作区",
        )
        find_user_workspace(project_root, default_db_path, parent_key)
        if source_workspace.get("userWorkspaceKey") != parent_key:
            raise ValueError("只能在同一用户工作区内复制或创建沙盒")
        existing = [
            item for item in registry["workspaces"]
            if isinstance(item, dict) and item.get("userWorkspaceKey") == parent_key
        ]
        if any(str(item.get("name") or "").casefold() == workspace_name.casefold() for item in existing):
            raise ValueError(f"工作区名称已存在：{workspace_name}")
        all_keys = {
            str(item.get("key") or "")
            for item in registry["workspaces"]
            if isinstance(item, dict)
        }
        all_keys.update(_reserved_workspace_artifact_keys(project_root))
        key = _workspace_key_for_name(workspace_name, all_keys)
    relative_database = Path(WORKSPACES_DIRECTORY_NAME) / parent_key / key / WORKSPACE_DATABASE_NAME
    return parent_key, key, relative_database.as_posix()


def plan_workspace_restore_target(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    source_workspace_key: str,
    user_workspace_key: str,
    restore_snapshot_key: str,
    storage_engine: str = WORKSPACE_STORAGE_ENGINE,
) -> dict[str, str]:
    """Plan, but do not publish, the target owned by one snapshot restore.

    This deliberately exposes no generic ``planned_workspace_key`` escape
    hatch on :func:`create_workspace`: only the snapshot-restore path may
    reserve and later replay an explicitly planned key.
    """

    _validated_workspace_key(restore_snapshot_key, "恢复点")
    parent_key, workspace_key, database_path = _plan_workspace_creation(
        project_root,
        default_db_path,
        name,
        mode="restore",
        source_workspace_key=source_workspace_key,
        user_workspace_key=user_workspace_key,
        storage_engine=storage_engine,
    )
    return {
        "userWorkspaceKey": parent_key,
        "workspaceKey": workspace_key,
        "databasePath": database_path,
    }


def ensure_workspace_restore_target(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    source_workspace_key: str,
    user_workspace_key: str,
    restore_snapshot_key: str,
    planned_target_workspace_key: str,
    planned_target_database_path: str,
    storage_engine: str = WORKSPACE_STORAGE_ENGINE,
) -> dict[str, Any]:
    """Publish or replay the exact target recorded by a restore intent.

    Callers must already hold the restore lifecycle locks for both source and
    target workspaces.  Every persisted identity is revalidated here before a
    partial restore can be resumed.
    """

    parent_key = _validated_workspace_key(user_workspace_key, "用户工作区")
    source_key = _validated_workspace_key(source_workspace_key)
    target_key = _validated_workspace_key(planned_target_workspace_key)
    snapshot_key = _validated_workspace_key(restore_snapshot_key, "恢复点")
    if target_key == source_key:
        raise WorkspaceMutationRepairRequired("快照恢复目标不能覆盖源工作区")
    normalized_engine = str(storage_engine or "").strip().lower()
    if normalized_engine != WORKSPACE_STORAGE_ENGINE:
        raise WorkspaceMutationRepairRequired("快照恢复目标必须使用 DuckDB")
    database_name = WORKSPACE_DATABASE_NAME
    expected_relative_path = (
        Path(WORKSPACES_DIRECTORY_NAME) / parent_key / target_key / database_name
    ).as_posix()
    if str(planned_target_database_path or "").strip() != expected_relative_path:
        raise WorkspaceMutationRepairRequired("快照恢复目标路径与耐久计划不一致")
    expected_target = (project_root.resolve() / expected_relative_path).resolve()
    planned_target = _workspace_intent_database_path(
        project_root,
        default_db_path,
        planned_target_database_path,
    )
    if planned_target != expected_target:
        raise WorkspaceMutationRepairRequired("快照恢复目标路径越界或不规范")

    workspace_name = str(name or "").strip()
    if not workspace_name or len(workspace_name) > 80:
        raise ValueError("工作区名称必须为 1-80 个字符")
    expected_created_from = f"snapshot:{snapshot_key}"
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next(
            (
                item
                for item in registry["workspaces"]
                if isinstance(item, dict) and item.get("key") == target_key
            ),
            None,
        )
        path_owner = next(
            (
                item
                for item in registry["workspaces"]
                if isinstance(item, dict)
                and str(item.get("databasePath") or "") == expected_relative_path
                and item.get("key") != target_key
            ),
            None,
        )
        if path_owner is not None:
            raise WorkspaceMutationRepairRequired("快照恢复目标路径已被其他工作区占用")
        if workspace is not None:
            if (
                workspace.get("userWorkspaceKey") != parent_key
                or str(workspace.get("name") or "") != workspace_name
                or workspace.get("status") != "active"
                or workspace.get("creationMode") != "restore"
                or workspace.get("createdFrom") != expected_created_from
                or str(workspace.get("databasePath") or "") != expected_relative_path
                or str(workspace.get("storageEngine") or "") != normalized_engine
                or not expected_target.is_file()
            ):
                raise WorkspaceMutationRepairRequired(
                    "快照恢复目标与耐久计划不一致"
                )
            settings_registry.initialize_workspace_settings(
                project_root,
                default_db_path,
                parent_key,
                target_key,
                mode="restore",
                source_workspace_key=source_key,
            )
            return workspace

        _cleanup_unregistered_workspace_artifacts(
            project_root, default_db_path, expected_target, parent_key, target_key,
        )
        return _create_workspace_once(
            project_root,
            default_db_path,
            workspace_name,
            mode="restore",
            source_workspace_key=source_key,
            user_workspace_key=parent_key,
            planned_workspace_key=target_key,
            restore_snapshot_key=snapshot_key,
            storage_engine=normalized_engine,
        )


def _set_user_workspace_status_once(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    status: str,
) -> dict[str, Any]:
    if status not in {"active", "archived"}:
        raise ValueError("用户工作区状态只支持 active 或 archived")
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next((item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == key), None)
        if not workspace:
            raise ValueError(f"用户工作区不存在：{key}")
        active_others = [item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") != key and item.get("status") != "archived"]
        if status == "archived" and not active_others:
            raise ValueError("至少保留一个可用用户工作区")
        timestamp = now_text()
        workspace["status"] = status
        workspace["updatedAt"] = timestamp
        workspace["archivedAt"] = timestamp if status == "archived" else None
        workspace["purgeAfter"] = (datetime.fromisoformat(timestamp) + timedelta(days=30)).isoformat(timespec="seconds") if status == "archived" else None
        if status == "archived" and registry.get("defaultUserWorkspaceKey") == key:
            registry["defaultUserWorkspaceKey"] = str(active_others[0].get("key") or DEFAULT_USER_WORKSPACE_KEY)
        _write_registry(project_root, registry)
        return workspace


def _validate_user_workspace_delete_once(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    *,
    confirmation_name: str | None = None,
) -> None:
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    if key == DEFAULT_USER_WORKSPACE_KEY:
        raise ValueError("默认用户工作区不能彻底删除")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next((item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == key), None)
        if not workspace:
            return
        require_workspace_delete_confirmation(confirmation_name, str(workspace.get("name") or ""))
        if workspace.get("status") != "archived":
            raise ValueError("只有回收站中的用户工作区才能彻底删除")
        _validate_user_workspace_snapshot_artifacts_for_delete(
            project_root,
            key,
        )
        for child in registry["workspaces"]:
            if not isinstance(child, dict) or child.get("userWorkspaceKey") != key:
                continue
            database_path = _workspace_intent_database_path(
                project_root,
                default_db_path,
                child.get("databasePath"),
            )
            _validate_workspace_artifacts_available_for_delete(database_path)


def _delete_user_workspace_once(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    *,
    confirmation_name: str | None = None,
) -> dict[str, Any]:
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    if key == DEFAULT_USER_WORKSPACE_KEY:
        raise ValueError("默认用户工作区不能彻底删除")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next((item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == key), None)
        if not workspace:
            raise ValueError(f"用户工作区不存在：{key}")
        require_workspace_delete_confirmation(confirmation_name, str(workspace.get("name") or ""))
        if workspace.get("status") != "archived":
            raise ValueError("只有回收站中的用户工作区才能彻底删除")
        children = [item for item in registry["workspaces"] if isinstance(item, dict) and item.get("userWorkspaceKey") == key]
        database_paths: list[Path] = []
        storage_artifacts_by_database: list[tuple[Path, list[Path]]] = []
        for child in children:
            _, database_path = resolve_workspace_storage_path(project_root, default_db_path, str(child.get("key") or ""), allow_archived=True, expected_user_workspace_key=key)
            database_paths.append(database_path)
            storage_artifacts_by_database.append((
                database_path,
                _workspace_storage_file_artifacts(
                    project_root,
                    default_db_path,
                    child,
                    database_path,
                ),
            ))
        moved: list[tuple[Path, Path]] = []
        moved_snapshot_directory: tuple[Path, Path] | None = None
        try:
            snapshot_directory = user_workspace_snapshot_directory(project_root, key)
            _validate_user_workspace_snapshot_artifacts_for_delete(project_root, key)
            if snapshot_directory.exists():
                snapshot_tombstone = snapshot_directory.with_name(
                    f"{snapshot_directory.name}.deleting-{uuid.uuid4().hex[:8]}"
                )
                _replace_workspace_artifact(snapshot_directory, snapshot_tombstone)
                moved_snapshot_directory = (snapshot_directory, snapshot_tombstone)
            from import_job_runtime import import_folder_copy_user_directory

            folder_copy_user_root = import_folder_copy_user_directory(
                project_root,
                key,
                create=False,
            )
            folder_copy_tombstones = _workspace_delete_artifact_tombstones(folder_copy_user_root)
            if folder_copy_user_root.exists() and folder_copy_tombstones:
                raise WorkspaceMutationRepairRequired(
                    f"用户工作区文件夹副本与删除墓碑同时存在：{folder_copy_user_root}"
                )
            if not folder_copy_user_root.exists():
                if len(folder_copy_tombstones) > 1:
                    raise WorkspaceMutationRepairRequired(
                        f"用户工作区文件夹副本存在多个删除墓碑：{folder_copy_user_root}"
                    )
                if folder_copy_tombstones:
                    _replace_workspace_artifact(folder_copy_tombstones[0], folder_copy_user_root)
            if folder_copy_user_root.exists():
                folder_copy_tombstone = folder_copy_user_root.with_name(
                    f"{folder_copy_user_root.name}.deleting-{uuid.uuid4().hex[:8]}"
                )
                _replace_workspace_artifact(folder_copy_user_root, folder_copy_tombstone)
                moved.append((folder_copy_user_root, folder_copy_tombstone))
            for _, storage_artifacts in storage_artifacts_by_database:
                for source in storage_artifacts:
                    if not source.exists():
                        continue
                    tombstone = source.with_name(f"{source.name}.deleting-{uuid.uuid4().hex[:8]}")
                    _replace_workspace_artifact(source, tombstone)
                    moved.append((source, tombstone))
            registry["workspaces"] = [item for item in registry["workspaces"] if not (isinstance(item, dict) and item.get("userWorkspaceKey") == key)]
            registry["userWorkspaces"] = [item for item in registry["userWorkspaces"] if not (isinstance(item, dict) and item.get("key") == key)]
            _write_registry(project_root, registry)
        except Exception as operation_error:
            repair_errors: list[str] = []
            for source, tombstone in reversed(moved):
                if tombstone.exists():
                    try:
                        tombstone.replace(source)
                    except Exception as error:
                        repair_errors.append(f"restore {source}: {error}")
            if moved_snapshot_directory is not None:
                source, tombstone = moved_snapshot_directory
                if tombstone.exists():
                    try:
                        tombstone.replace(source)
                    except Exception as error:
                        repair_errors.append(f"restore {source}: {error}")
            if repair_errors:
                raise WorkspaceMutationRepairRequired(
                    "用户工作区删除失败且文件补偿不完整：" + "; ".join(repair_errors),
                ) from operation_error
            if isinstance(operation_error, PermissionError):
                raise WorkspaceMutationRepairRequired(str(operation_error)) from operation_error
            raise
        try:
            # Keep the authenticated member records until every live/sidecar
            # tombstone is durably gone. If file cleanup needs a same-request
            # retry, a non-default owner must still be able to prove identity.
            for _, tombstone in moved:
                _remove_workspace_storage_artifact(tombstone)
            for database_path in database_paths:
                _cleanup_workspace_storage_temporaries(database_path)
            _cleanup_user_workspace_snapshot_artifacts(project_root, key)
            settings_registry.clear_created_context_settings(project_root, user_workspace_key=key)
            for child in children:
                settings_registry.clear_created_context_settings(project_root, workspace_key=str(child.get("key") or ""))
            with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
                _ensure_credential_schema(connection)
                connection.execute("DELETE FROM user_workspace_member_credentials WHERE user_workspace_key = ?", (key,))
                connection.execute("DELETE FROM user_workspace_members WHERE user_workspace_key = ?", (key,))
                connection.execute("DELETE FROM user_workspace_credentials WHERE user_workspace_key = ?", (key,))
                connection.commit()
        except Exception as error:
            raise WorkspaceMutationRepairRequired(
                f"用户工作区已从注册表删除，但凭据、恢复点或待删除文件仍需清理：{error}",
            ) from error
        parent_directory = workspaces_root(project_root) / key
        if parent_directory.exists():
            try: parent_directory.rmdir()
            except OSError: pass
        return {**workspace, "deletedAt": now_text()}


def _workspace_intent_database_path(project_root: Path, default_db_path: Path, value: Any) -> Path:
    raw_value = str(value or "").strip()
    if not raw_value:
        raise WorkspaceMutationRepairRequired("工作区恢复信息缺少数据库路径")
    raw_path = Path(raw_value)
    target = (raw_path if raw_path.is_absolute() else project_root.resolve() / raw_path).resolve()
    workspace_root = workspaces_root(project_root)
    if target != default_db_path.resolve() and workspace_root not in target.parents:
        raise WorkspaceMutationRepairRequired(f"工作区恢复路径越界：{target}")
    return target


def _workspace_delete_artifact_tombstones(source: Path) -> list[Path]:
    tombstones: list[Path] = []
    for path in source.parent.glob(f"{source.name}.deleting-*"):
        if path_is_symlink_or_junction(path):
            raise WorkspaceMutationRepairRequired(f"待删除工件不能是符号链接或目录联接：{path}")
        if path.is_file() or path.is_dir():
            tombstones.append(path)
        elif path.exists():
            raise WorkspaceMutationRepairRequired(f"待删除工件不是普通文件或目录：{path}")
    return sorted(tombstones, key=lambda path: path.name)


def _remove_workspace_storage_artifact(path: Path) -> None:
    if not path.exists():
        return
    if path_is_symlink_or_junction(path):
        raise WorkspaceMutationRepairRequired(f"拒绝清理链接型工作区工件：{path}")
    if path.is_dir():
        shutil.rmtree(path)
        return
    if path.is_file():
        path.unlink()
        return
    raise WorkspaceMutationRepairRequired(f"工作区工件不是普通文件或目录：{path}")


def _user_workspace_snapshot_tombstones(snapshot_directory: Path) -> list[Path]:
    return sorted(
        snapshot_directory.parent.glob(f"{snapshot_directory.name}.deleting-*"),
        key=lambda path: path.name,
    )


def _require_safe_user_workspace_snapshot_artifact(
    project_root: Path,
    user_workspace_key: str,
    artifact: Path,
) -> None:
    snapshot_directory = user_workspace_snapshot_directory(project_root, user_workspace_key)
    snapshot_root = snapshot_directory.parent
    if snapshot_root.exists() and path_is_symlink_or_junction(snapshot_root):
        raise WorkspaceMutationRepairRequired("恢复点根目录不能是符号链接或目录联接")
    if artifact.parent.resolve() != snapshot_root.resolve():
        raise WorkspaceMutationRepairRequired(f"拒绝清理恢复点根目录外的工件：{artifact}")
    name = artifact.name
    expected_name = snapshot_directory.name
    if name != expected_name and not re.fullmatch(
        rf"{re.escape(expected_name)}\.deleting-[0-9a-f]{{8}}",
        name,
    ):
        raise WorkspaceMutationRepairRequired(f"恢复点删除墓碑名称异常：{artifact}")
    if path_is_symlink_or_junction(artifact):
        raise WorkspaceMutationRepairRequired(f"恢复点工件不能是符号链接或目录联接：{artifact}")
    if artifact.exists() and not artifact.is_dir():
        raise WorkspaceMutationRepairRequired(f"恢复点工件不是目录：{artifact}")


def _validate_user_workspace_snapshot_artifacts_for_delete(
    project_root: Path,
    user_workspace_key: str,
) -> None:
    snapshot_directory = user_workspace_snapshot_directory(project_root, user_workspace_key)
    _require_safe_user_workspace_snapshot_artifact(
        project_root,
        user_workspace_key,
        snapshot_directory,
    )
    tombstones = _user_workspace_snapshot_tombstones(snapshot_directory)
    for tombstone in tombstones:
        _require_safe_user_workspace_snapshot_artifact(
            project_root,
            user_workspace_key,
            tombstone,
        )
    if snapshot_directory.exists() and tombstones:
        raise WorkspaceMutationRepairRequired(
            f"用户工作区恢复点与删除墓碑同时存在，无法安全恢复：{snapshot_directory}"
        )
    if len(tombstones) > 1:
        raise WorkspaceMutationRepairRequired(
            f"用户工作区恢复点存在多个删除墓碑，无法确定恢复来源：{snapshot_directory}"
        )


def _restore_user_workspace_snapshot_artifacts_for_delete_replay(
    project_root: Path,
    user_workspace_key: str,
) -> None:
    snapshot_directory = user_workspace_snapshot_directory(project_root, user_workspace_key)
    _validate_user_workspace_snapshot_artifacts_for_delete(project_root, user_workspace_key)
    if snapshot_directory.exists():
        return
    tombstones = _user_workspace_snapshot_tombstones(snapshot_directory)
    if tombstones:
        _replace_workspace_artifact(tombstones[0], snapshot_directory)


def _remove_user_workspace_snapshot_tree(
    project_root: Path,
    user_workspace_key: str,
    artifact: Path,
) -> None:
    _require_safe_user_workspace_snapshot_artifact(
        project_root,
        user_workspace_key,
        artifact,
    )
    if artifact.exists():
        shutil.rmtree(artifact)


def _cleanup_user_workspace_snapshot_artifacts(
    project_root: Path,
    user_workspace_key: str,
) -> None:
    snapshot_directory = user_workspace_snapshot_directory(project_root, user_workspace_key)
    _validate_user_workspace_snapshot_artifacts_for_delete(project_root, user_workspace_key)
    if snapshot_directory.exists():
        tombstone = snapshot_directory.with_name(
            f"{snapshot_directory.name}.deleting-{uuid.uuid4().hex[:8]}"
        )
        _replace_workspace_artifact(snapshot_directory, tombstone)
    for tombstone in _user_workspace_snapshot_tombstones(snapshot_directory):
        _remove_user_workspace_snapshot_tree(
            project_root,
            user_workspace_key,
            tombstone,
        )
    snapshot_root = snapshot_directory.parent
    if snapshot_root.exists():
        try:
            snapshot_root.rmdir()
        except OSError:
            pass


def _validate_workspace_artifacts_available_for_delete(database_path: Path) -> None:
    database_tombstones = _workspace_delete_artifact_tombstones(database_path)
    if database_path.is_file():
        if database_tombstones:
            raise WorkspaceMutationRepairRequired(
                f"工作区数据库与删除墓碑同时存在，无法安全恢复：{database_path}"
            )
        return
    if len(database_tombstones) == 1:
        return
    if not database_tombstones:
        raise WorkspaceMutationRepairRequired(
            f"工作区数据库及删除墓碑均不存在：{database_path}"
        )
    raise WorkspaceMutationRepairRequired(
        f"工作区数据库存在多个删除墓碑，无法确定恢复来源：{database_path}"
    )


def _workspace_storage_file_artifacts(
    project_root: Path,
    default_db_path: Path,
    workspace: dict[str, Any],
    database_path: Path,
) -> list[Path]:
    paths = [database_path, Path(f"{database_path}-wal"), Path(f"{database_path}-shm")]
    migration = workspace.get("storageMigration") if isinstance(workspace.get("storageMigration"), dict) else {}
    for field in ("fromDatabasePath", "toDatabasePath", "manifestPath"):
        raw_path = str(migration.get(field) or "").strip()
        if not raw_path:
            continue
        candidate = _workspace_intent_database_path(project_root, default_db_path, raw_path)
        if candidate == default_db_path.resolve() and candidate != database_path.resolve():
            if not (
                workspace.get("key") == DEFAULT_WORKSPACE_KEY
                and workspace.get("userWorkspaceKey") == DEFAULT_USER_WORKSPACE_KEY
            ):
                continue
        if (
            candidate.parent != database_path.parent
            and not (
                candidate == default_db_path.resolve()
                and workspace.get("key") == DEFAULT_WORKSPACE_KEY
                and workspace.get("userWorkspaceKey") == DEFAULT_USER_WORKSPACE_KEY
            )
        ):
            continue
        paths.append(candidate)
        if candidate.suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
            paths.extend((Path(f"{candidate}-wal"), Path(f"{candidate}-shm")))
    user_workspace_key = str(workspace.get("userWorkspaceKey") or "").strip()
    workspace_key = str(workspace.get("key") or "").strip()
    if user_workspace_key and workspace_key:
        from import_job_runtime import import_folder_copy_workspace_directory

        paths.append(import_folder_copy_workspace_directory(
            project_root,
            user_workspace_key,
            workspace_key,
            create=False,
        ))
    unique: list[Path] = []
    for path in paths:
        if path not in unique:
            unique.append(path)
    return unique


def _cleanup_workspace_storage_temporaries(database_path: Path) -> None:
    temporary_directory = database_path.parent / "temp"
    if not temporary_directory.exists():
        return
    if path_is_symlink_or_junction(temporary_directory) or not temporary_directory.is_dir():
        raise WorkspaceMutationRepairRequired("DuckDB 临时目录不是可信普通目录")
    if temporary_directory.resolve().parent != database_path.parent.resolve():
        raise WorkspaceMutationRepairRequired("DuckDB 临时目录越界")
    shutil.rmtree(temporary_directory)


def _restore_workspace_artifacts_for_delete_replay(
    project_root: Path,
    default_db_path: Path,
    database_path: Path,
    workspace: dict[str, Any] | None = None,
) -> None:
    target = database_path.resolve()
    workspace_root = workspaces_root(project_root)
    if target != default_db_path.resolve() and workspace_root not in target.parents:
        raise WorkspaceMutationRepairRequired(f"拒绝恢复工作区目录外的删除墓碑：{target}")
    artifacts = _workspace_storage_file_artifacts(
        project_root,
        default_db_path,
        workspace or {},
        target,
    )
    for source in artifacts:
        tombstones = _workspace_delete_artifact_tombstones(source)
        if source.exists():
            if tombstones:
                raise WorkspaceMutationRepairRequired(
                    f"工作区文件与删除墓碑同时存在，无法安全恢复：{source}"
                )
            continue
        if not tombstones:
            if source == target:
                raise WorkspaceMutationRepairRequired(
                    f"工作区数据库及删除墓碑均不存在：{source}"
                )
            continue
        if len(tombstones) != 1:
            raise WorkspaceMutationRepairRequired(
                f"工作区文件存在多个删除墓碑，无法确定恢复来源：{source}"
            )
        _replace_workspace_artifact(tombstones[0], source)


def _workspace_intent_relative_path(project_root: Path, database_path: Path) -> str:
    try:
        return database_path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError as error:
        raise WorkspaceMutationRepairRequired(f"工作区数据库不在项目目录内：{database_path}") from error


def _cleanup_unregistered_workspace_artifacts(
    project_root: Path,
    default_db_path: Path,
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> None:
    """Remove only the unpublished DuckDB candidate owned by this creation plan."""
    owner = _validated_workspace_key(user_workspace_key, "用户工作区")
    key = _validated_workspace_key(workspace_key)
    target = workspaces_root(project_root) / owner / key / WORKSPACE_DATABASE_NAME
    with workspace_registry_lifecycle(project_root):
        _require_workspace_database_path_without_links(workspaces_root(project_root), target)
        if database_path != target or target.resolve() != target:
            raise WorkspaceMutationRepairRequired("创建残留路径与工作区双键不一致")
        registry = load_workspace_registry(project_root, default_db_path)
        for item in registry["workspaces"]:
            if not isinstance(item, dict):
                continue
            registered = project_root / str(item["databasePath"])
            if item.get("key") == key or registered.resolve().parent == target.parent:
                raise WorkspaceMutationRepairRequired("拒绝清理已注册的工作区目录")
        if not target.parent.exists():
            return
        # Validate the entire directory before the first removal. DuckDB opens
        # create temp/ even for validation, before registry publication.
        spill = target.parent / "temp"
        wal = target.with_name(target.name + ".wal")
        for entry in target.parent.iterdir():
            if path_is_symlink_or_junction(entry):
                raise WorkspaceMutationRepairRequired("工作区创建残留不能包含链接")
            if entry == spill:
                if not spill.is_dir() or any(spill.iterdir()):
                    raise WorkspaceMutationRepairRequired("工作区临时目录不是空目录")
            elif entry not in (target, wal) or not entry.is_file() or entry.stat().st_nlink != 1:
                raise WorkspaceMutationRepairRequired("工作区创建目录含未确认的工件")
        # A copy can be interrupted after creating the destination but before
        # the first write. An empty destination cannot own a recovery log.
        if target.is_file() and target.stat().st_size:
            with target.open("rb") as stream:
                if stream.read(12)[8:] != b"DUCK":
                    raise WorkspaceMutationRepairRequired("创建残留不是可识别的 DuckDB 文件")
        elif wal.exists():
            raise WorkspaceMutationRepairRequired("工作区创建目录存在孤立的日志文件")
        if spill.exists():
            spill.rmdir()
        wal.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        target.parent.rmdir()


def _cleanup_workspace_tombstones(
    project_root: Path,
    default_db_path: Path,
    database_path: Path,
    workspace: dict[str, Any] | None = None,
) -> None:
    target = database_path.resolve()
    workspace_root = workspaces_root(project_root)
    if target != default_db_path.resolve() and workspace_root not in target.parents:
        raise WorkspaceMutationRepairRequired(f"拒绝清理工作区目录外的删除墓碑：{target}")
    artifacts = _workspace_storage_file_artifacts(
        project_root,
        default_db_path,
        workspace or {},
        target,
    )
    for source in artifacts:
        for tombstone in source.parent.glob(f"{source.name}.deleting-*"):
            _remove_workspace_storage_artifact(tombstone)
    _cleanup_workspace_storage_temporaries(target)


def _workspace_purge_snapshot_reference(
    recovery_snapshot: dict[str, Any] | None,
    *,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any] | None:
    if recovery_snapshot is None:
        return None
    scope = recovery_snapshot.get("scope") if isinstance(recovery_snapshot.get("scope"), dict) else {}
    reference = {
        "snapshotKey": str(recovery_snapshot.get("snapshotKey") or "").strip(),
        "manifestSha256": str(recovery_snapshot.get("manifestSha256") or "").strip().lower(),
        "requestKey": str(recovery_snapshot.get("requestKey") or "").strip(),
        "reason": str(recovery_snapshot.get("reason") or "").strip(),
        "userWorkspaceKey": str(scope.get("userWorkspaceKey") or "").strip(),
        "sourceWorkspaceKey": str(scope.get("workspaceKey") or "").strip(),
    }
    if (
        recovery_snapshot.get("status") != "ready"
        or not WORKSPACE_KEY_PATTERN.fullmatch(reference["snapshotKey"])
        or not re.fullmatch(r"[0-9a-f]{64}", reference["manifestSha256"])
        or not reference["requestKey"]
        or reference["reason"] != "before-workspace-delete"
        or reference["userWorkspaceKey"] != user_workspace_key
        or reference["sourceWorkspaceKey"] != workspace_key
    ):
        raise ValueError("永久删除沙盒必须绑定当前作用域下可信的 ready 恢复点")
    return reference


def _validate_workspace_purge_recovery_snapshot(
    project_root: Path,
    default_db_path: Path,
    payload: dict[str, Any],
    *,
    required: bool = False,
) -> dict[str, Any] | None:
    reference = payload.get("recoverySnapshot")
    if not isinstance(reference, dict):
        if required:
            raise WorkspaceMutationRepairRequired("永久删除沙盒的耐久意图缺少恢复点绑定", payload)
        return None
    user_key = _validated_workspace_key(payload.get("expectedUserWorkspaceKey"), "用户工作区")
    workspace_key = _validated_workspace_key(payload.get("workspaceKey"))
    if (
        reference.get("userWorkspaceKey") != user_key
        or reference.get("sourceWorkspaceKey") != workspace_key
        or reference.get("reason") != "before-workspace-delete"
    ):
        raise WorkspaceMutationRepairRequired("永久删除沙盒的恢复点作用域与耐久意图不一致", payload)
    try:
        verified = verify_workspace_snapshot(
            project_root,
            default_db_path,
            user_key,
            workspace_key,
            str(reference.get("snapshotKey") or ""),
        )
    except (WorkspaceSnapshotError, ValueError) as error:
        raise WorkspaceMutationRepairRequired("永久删除沙盒绑定的恢复点不再可信", payload) from error
    if (
        verified.get("status") != "ready"
        or verified.get("manifestSha256") != reference.get("manifestSha256")
        or verified.get("requestKey") != reference.get("requestKey")
        or verified.get("reason") != reference.get("reason")
    ):
        raise WorkspaceMutationRepairRequired("永久删除沙盒绑定的恢复点与耐久意图不一致", payload)
    return verified


def _remove_user_workspace_credentials(project_root: Path, user_workspace_key: str) -> None:
    with closing(sqlite3.connect(credential_database_path(project_root), timeout=30)) as connection:
        _ensure_credential_schema(connection)
        connection.execute(
            "DELETE FROM user_workspace_member_credentials WHERE user_workspace_key = ?",
            (user_workspace_key,),
        )
        connection.execute(
            "DELETE FROM user_workspace_members WHERE user_workspace_key = ?",
            (user_workspace_key,),
        )
        connection.execute(
            "DELETE FROM user_workspace_credentials WHERE user_workspace_key = ?",
            (user_workspace_key,),
        )
        connection.commit()


def _workspace_intent_child_scope(intent: dict[str, Any]) -> tuple[str, str]:
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    workspace_key = _validated_workspace_key(payload.get("workspaceKey"))
    user_key = _validated_workspace_key(
        payload.get("expectedUserWorkspaceKey") or intent.get("userWorkspaceKey"),
        "用户工作区",
    )
    return user_key, workspace_key


def _workspace_storage_switch_intent_scope(intent: dict[str, Any]) -> tuple[str, str]:
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    return (
        _validated_workspace_key(payload.get("userWorkspaceKey"), "用户工作区"),
        _validated_workspace_key(payload.get("workspaceKey")),
    )


def _user_workspace_update_intent_scope(intent: dict[str, Any]) -> str:
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
    return _validated_workspace_key(payload.get("userWorkspaceKey"), "用户工作区")


def _reconcile_workspace_mutation_intent(
    project_root: Path,
    default_db_path: Path,
    intent: dict[str, Any],
    *,
    password: str | None = None,
    _lifecycle_active: bool = False,
) -> Any:
    action = str(intent.get("action") or "")
    payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}

    if not _lifecycle_active and action == "workspace.purge":
        workspace_key = _validated_workspace_key(payload.get("workspaceKey"))
        snapshot = payload.get("workspaceSnapshot") if isinstance(payload.get("workspaceSnapshot"), dict) else {}
        user_key = _validated_workspace_key(
            payload.get("expectedUserWorkspaceKey") or snapshot.get("userWorkspaceKey"),
            "用户工作区",
        )
        with workspace_dangerous_operation_lifecycle(project_root, user_key, workspace_key):
            return _reconcile_workspace_mutation_intent(
                project_root,
                default_db_path,
                intent,
                password=password,
                _lifecycle_active=True,
            )

    if not _lifecycle_active and action == "workspace.rename":
        user_key, workspace_key = _workspace_intent_child_scope(intent)
        with workspace_operation_lifecycle(project_root, user_key, workspace_key):
            return _reconcile_workspace_mutation_intent(
                project_root,
                default_db_path,
                intent,
                password=password,
                _lifecycle_active=True,
            )

    if not _lifecycle_active and action in {"workspace.archive", "workspace.restore"}:
        user_key, workspace_key = _workspace_intent_child_scope(intent)
        with workspace_dangerous_operation_lifecycle(project_root, user_key, workspace_key):
            return _reconcile_workspace_mutation_intent(
                project_root,
                default_db_path,
                intent,
                password=password,
                _lifecycle_active=True,
            )

    if not _lifecycle_active and action in _USER_WORKSPACE_UPDATE_ACTIONS:
        user_key = _user_workspace_update_intent_scope(intent)
        with user_workspace_operation_lifecycle(project_root, default_db_path, user_key):
            return _reconcile_workspace_mutation_intent(
                project_root,
                default_db_path,
                intent,
                password=password,
                _lifecycle_active=True,
            )

    if not _lifecycle_active and action == "workspace.user.purge":
        user_key = _validated_workspace_key(payload.get("userWorkspaceKey"), "用户工作区")
        child_keys = sorted({
            _validated_workspace_key(item.get("key"))
            for item in (payload.get("childWorkspaceSnapshots") or [])
            if isinstance(item, dict) and item.get("key")
        })
        with user_workspace_operation_lifecycle(
            project_root,
            default_db_path,
            user_key,
            workspace_keys=child_keys,
        ):
            result = _reconcile_workspace_mutation_intent(
                project_root,
                default_db_path,
                intent,
                password=password,
                _lifecycle_active=True,
            )
            return result

    if not _lifecycle_active and action == "workspace.user.create":
        source_key = _validated_workspace_key(
            payload.get("sourceWorkspaceKey") or DEFAULT_WORKSPACE_KEY
        )
        source_workspace = find_workspace(project_root, default_db_path, source_key)
        source_user_key = _validated_workspace_key(
            source_workspace.get("userWorkspaceKey"),
            "用户工作区",
        )
        with user_workspace_operation_lifecycle(
            project_root,
            default_db_path,
            source_user_key,
            workspace_keys=[source_key],
        ):
            resolve_workspace_storage_path(
                project_root,
                default_db_path,
                source_key,
                expected_user_workspace_key=source_user_key,
            )
            return _reconcile_workspace_mutation_intent(
                project_root,
                default_db_path,
                intent,
                password=password,
                _lifecycle_active=True,
            )

    if action in _WORKSPACE_STORAGE_SWITCH_ACTIONS:
        # Startup recovery holds the sandbox lifecycle lock through settlement.
        return _reconcile_workspace_storage_switch_intent(project_root, default_db_path, intent)

    if action in {"workspace.create", "workspace.user.create"}:
        owner_field = "userWorkspaceKey" if action == "workspace.create" else "targetUserWorkspaceKey"
        owner = _validated_workspace_key(payload.get(owner_field), "用户工作区")
        key = _validated_workspace_key(payload.get("targetWorkspaceKey"))
        expected = (Path("workspaces") / owner / key / WORKSPACE_DATABASE_NAME).as_posix()
        if (
            intent.get("userWorkspaceKey") != owner or intent.get("workspaceKey") != key
            or payload.get("targetDatabasePath") != expected
            or payload.get("storageEngine") != WORKSPACE_STORAGE_ENGINE
            or sha256_compact_sorted_json(payload)
            != intent.get("payloadDigest")
        ):
            raise WorkspaceMutationRepairRequired("工作区创建意图的作用域、路径或摘要不一致", intent)

    if action == "workspace.create":
        registry = load_workspace_registry(project_root, default_db_path)
        parent_key = _validated_workspace_key(payload.get("userWorkspaceKey"), "用户工作区")
        workspace_key = _validated_workspace_key(payload.get("targetWorkspaceKey"))
        database_path = _workspace_intent_database_path(project_root, default_db_path, payload.get("targetDatabasePath"))
        workspace = next(
            (item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == workspace_key),
            None,
        )
        if workspace is not None:
            if (
                workspace.get("userWorkspaceKey") != parent_key
                or str(workspace.get("databasePath") or "") != _workspace_intent_relative_path(project_root, database_path)
                or str(workspace.get("storageEngine") or "")
                != str(payload.get("storageEngine") or "")
                or not database_path.is_file()
            ):
                raise WorkspaceMutationRepairRequired("工作区创建结果与耐久意图不一致", intent)
            settings_registry.initialize_workspace_settings(
                project_root,
                default_db_path,
                parent_key,
                workspace_key,
                mode=str(payload.get("mode") or "blank"),
                source_workspace_key=str(payload.get("sourceWorkspaceKey") or DEFAULT_WORKSPACE_KEY),
            )
            return workspace
        _cleanup_unregistered_workspace_artifacts(project_root, default_db_path, database_path, parent_key, workspace_key)
        settings_registry.clear_created_context_settings(project_root, workspace_key=workspace_key)
        return _create_workspace_once(
            project_root,
            default_db_path,
            str(payload.get("name") or ""),
            mode=str(payload.get("mode") or "blank"),
            source_workspace_key=str(payload.get("sourceWorkspaceKey") or DEFAULT_WORKSPACE_KEY),
            user_workspace_key=parent_key,
            planned_workspace_key=workspace_key,
            restore_snapshot_key=(str(payload.get("restoreSnapshotKey") or "").strip() or None),
            storage_engine=str(payload.get("storageEngine") or ""),
        )

    if action == "workspace.user.create":
        registry = load_workspace_registry(project_root, default_db_path)
        user_key = _validated_workspace_key(payload.get("targetUserWorkspaceKey"), "用户工作区")
        workspace_key = _validated_workspace_key(payload.get("targetWorkspaceKey"))
        database_path = _workspace_intent_database_path(project_root, default_db_path, payload.get("targetDatabasePath"))
        user_workspace = next(
            (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == user_key),
            None,
        )
        primary_workspace = next(
            (item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == workspace_key),
            None,
        )
        if (user_workspace is None) != (primary_workspace is None):
            raise WorkspaceMutationRepairRequired("用户工作区创建只完成了部分注册表副作用", intent)
        password_required = bool(payload.get("passwordProvided"))
        if user_workspace is not None and primary_workspace is not None:
            if (
                primary_workspace.get("userWorkspaceKey") != user_key
                or str(primary_workspace.get("databasePath") or "") != _workspace_intent_relative_path(project_root, database_path)
                or str(primary_workspace.get("storageEngine") or "")
                != str(payload.get("storageEngine") or "")
                or not database_path.is_file()
            ):
                raise WorkspaceMutationRepairRequired("用户工作区创建结果与耐久意图不一致", intent)
            if password_required and _read_credential(project_root, user_key) is None:
                if password is None:
                    raise WorkspaceMutationPendingRepair("用户工作区恢复需要原请求重新提供密码", intent)
                _write_credential(project_root, user_key, _password_record(password))
            settings_registry.initialize_user_workspace_settings(project_root, default_db_path, user_key, workspace_key)
            return [public_user_workspace(project_root, user_workspace), primary_workspace]
        if password_required and password is None:
            raise WorkspaceMutationPendingRepair("用户工作区恢复需要原请求重新提供密码", intent)
        _cleanup_unregistered_workspace_artifacts(project_root, default_db_path, database_path, user_key, workspace_key)
        settings_registry.clear_created_context_settings(
            project_root,
            user_workspace_key=user_key,
            workspace_key=workspace_key,
        )
        _write_credential(project_root, user_key, None)
        created_user, created_workspace = _create_user_workspace_once(
            project_root,
            default_db_path,
            str(payload.get("name") or ""),
            password=password,
            source_workspace_key=str(payload.get("sourceWorkspaceKey") or DEFAULT_WORKSPACE_KEY),
            planned_user_key=user_key,
            planned_primary_key=workspace_key,
            storage_engine=str(payload.get("storageEngine") or ""),
        )
        return [created_user, created_workspace]

    if action == "workspace.rename":
        registry = load_workspace_registry(project_root, default_db_path)
        user_key, workspace_key = _workspace_intent_child_scope(intent)
        normalized_name = str(payload.get("name") or "").strip()
        workspace = next(
            (item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == workspace_key),
            None,
        )
        if workspace is None:
            raise WorkspaceMutationRepairRequired("工作区改名恢复时目标已不存在", intent)
        if workspace.get("userWorkspaceKey") != user_key:
            raise WorkspaceMutationRepairRequired("工作区改名恢复时作用域已变化", intent)
        if str(workspace.get("name") or "") == normalized_name:
            return workspace
        if str(workspace.get("name") or "") != str(payload.get("previousName") or ""):
            raise WorkspaceMutationRepairRequired("工作区改名恢复时名称已被其他请求修改", intent)
        return _rename_workspace_once(
            project_root,
            default_db_path,
            workspace_key,
            normalized_name,
            expected_user_workspace_key=user_key,
        )

    if action == "workspace.user.rename":
        registry = load_workspace_registry(project_root, default_db_path)
        user_key = _user_workspace_update_intent_scope(intent)
        normalized_name = str(payload.get("name") or "").strip()
        user_workspace = next(
            (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == user_key),
            None,
        )
        if user_workspace is None:
            raise WorkspaceMutationRepairRequired("用户工作区改名恢复时目标已不存在", intent)
        if str(user_workspace.get("name") or "") == normalized_name:
            return public_user_workspace(project_root, user_workspace)
        if str(user_workspace.get("name") or "") != str(payload.get("previousName") or ""):
            raise WorkspaceMutationRepairRequired("用户工作区改名恢复时名称已被其他请求修改", intent)
        return _rename_user_workspace_once(
            project_root,
            default_db_path,
            user_key,
            normalized_name,
        )

    if action in {"workspace.archive", "workspace.restore"}:
        registry = load_workspace_registry(project_root, default_db_path)
        workspace_key = _validated_workspace_key(payload.get("workspaceKey"))
        target_status = "active" if action.endswith("restore") else "archived"
        workspace = next(
            (item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == workspace_key),
            None,
        )
        if workspace is None:
            raise WorkspaceMutationRepairRequired("工作区状态恢复时目标已不存在", intent)
        if workspace.get("status") == target_status:
            return workspace
        return _set_workspace_status_once(
            project_root,
            default_db_path,
            workspace_key,
            target_status,
            expected_user_workspace_key=payload.get("expectedUserWorkspaceKey"),
        )

    if action in {"workspace.user.archive", "workspace.user.restore"}:
        registry = load_workspace_registry(project_root, default_db_path)
        user_key = _user_workspace_update_intent_scope(intent)
        target_status = "active" if action.endswith("restore") else "archived"
        user_workspace = next(
            (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == user_key),
            None,
        )
        if user_workspace is None:
            raise WorkspaceMutationRepairRequired("用户工作区状态恢复时目标已不存在", intent)
        if user_workspace.get("status") == target_status:
            return user_workspace
        return _set_user_workspace_status_once(project_root, default_db_path, user_key, target_status)

    if action == "workspace.purge":
        registry = load_workspace_registry(project_root, default_db_path)
        workspace_key = _validated_workspace_key(payload.get("workspaceKey"))
        _validate_workspace_purge_recovery_snapshot(
            project_root,
            default_db_path,
            payload,
            required=(
                str(intent.get("source") or "") in {"frontend", "cli"}
                or bool(payload.get("recoverySnapshot"))
            ),
        )
        snapshot = payload.get("workspaceSnapshot") if isinstance(payload.get("workspaceSnapshot"), dict) else {}
        database_path = _workspace_intent_database_path(project_root, default_db_path, payload.get("targetDatabasePath"))
        workspace = next(
            (item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == workspace_key),
            None,
        )
        if workspace is not None:
            _restore_workspace_artifacts_for_delete_replay(
                project_root,
                default_db_path,
                database_path,
                workspace,
            )
            result = _delete_workspace_once(
                project_root,
                default_db_path,
                workspace_key,
                expected_user_workspace_key=payload.get("expectedUserWorkspaceKey"),
                confirmation_name=str(
                    payload.get("confirmationName")
                    or snapshot.get("name")
                    or workspace.get("name")
                    or ""
                ),
            )
        else:
            result = {**snapshot, "key": snapshot.get("key") or workspace_key, "deletedAt": now_text()}
        _cleanup_workspace_tombstones(
            project_root,
            default_db_path,
            database_path,
            workspace or snapshot,
        )
        settings_registry.clear_created_context_settings(project_root, workspace_key=workspace_key)
        return result

    if action == "workspace.user.purge":
        user_key = _validated_workspace_key(payload.get("userWorkspaceKey"), "用户工作区")

        with user_workspace_snapshot_lifecycle(project_root, user_key) as snapshot_directory:
            registry = load_workspace_registry(project_root, default_db_path)
            declared_snapshot_directory = str(payload.get("snapshotDirectory") or "").strip()
            if declared_snapshot_directory:
                intended_snapshot_directory = _workspace_intent_database_path(
                    project_root,
                    default_db_path,
                    declared_snapshot_directory,
                )
                if intended_snapshot_directory != snapshot_directory.resolve():
                    raise WorkspaceMutationRepairRequired(
                        "用户工作区恢复点目录与耐久删除意图不一致",
                        intent,
                    )
            snapshot = payload.get("userWorkspaceSnapshot") if isinstance(payload.get("userWorkspaceSnapshot"), dict) else {}
            user_workspace = next(
                (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == user_key),
                None,
            )
            if user_workspace is not None:
                _restore_user_workspace_snapshot_artifacts_for_delete_replay(
                    project_root,
                    user_key,
                )
                child_snapshots = {
                    str(child.get("databasePath") or ""): child
                    for child in (payload.get("childWorkspaceSnapshots") or [])
                    if isinstance(child, dict)
                }
                for path_value in payload.get("childDatabasePaths") or []:
                    database_path = _workspace_intent_database_path(project_root, default_db_path, path_value)
                    _restore_workspace_artifacts_for_delete_replay(
                        project_root,
                        default_db_path,
                        database_path,
                        child_snapshots.get(str(path_value or "")),
                    )
                result = _delete_user_workspace_once(
                    project_root,
                    default_db_path,
                    user_key,
                    confirmation_name=str(
                        payload.get("confirmationName")
                        or snapshot.get("name")
                        or user_workspace.get("name")
                        or ""
                    ),
                )
            else:
                result = {**snapshot, "key": snapshot.get("key") or user_key, "deletedAt": now_text()}
            child_snapshots = {
                str(child.get("databasePath") or ""): child
                for child in (payload.get("childWorkspaceSnapshots") or [])
                if isinstance(child, dict)
            }
            for path_value in payload.get("childDatabasePaths") or []:
                database_path = _workspace_intent_database_path(project_root, default_db_path, path_value)
                _cleanup_workspace_tombstones(
                    project_root,
                    default_db_path,
                    database_path,
                    child_snapshots.get(str(path_value or "")),
                )
            _cleanup_user_workspace_snapshot_artifacts(project_root, user_key)
            settings_registry.clear_created_context_settings(project_root, user_workspace_key=user_key)
            for child in payload.get("childWorkspaceSnapshots") or []:
                if isinstance(child, dict) and child.get("key"):
                    settings_registry.clear_created_context_settings(project_root, workspace_key=str(child["key"]))
            _remove_user_workspace_credentials(project_root, user_key)
            return result

    raise WorkspaceMutationRepairRequired(f"不支持自动恢复的工作区变更：{action}", intent)


WorkspaceMutationReconciler = Callable[[Path, Path, dict[str, Any]], Any]


def recover_workspace_mutation_intents(
    project_root: Path,
    default_db_path: Path,
    *,
    resolve_reconciler: Callable[[str], WorkspaceMutationReconciler | None],
) -> dict[str, Any]:
    """Claim and settle outstanding intents using the startup action dispatcher."""
    pending_statuses = {"intent", "pending_repair"}
    intents = list_workspace_mutation_intents(project_root, statuses=pending_statuses)
    recovered: list[str] = []
    failures: list[dict[str, str]] = []
    for intent in intents:
        action = str(intent.get("action") or "")
        is_user_update = action in _USER_WORKSPACE_UPDATE_ACTIONS
        is_storage_switch = action in _WORKSPACE_STORAGE_SWITCH_ACTIONS
        try:
            with ExitStack() as lifecycle:
                if (
                    is_user_update or is_storage_switch
                    or action in {"workspace.create", "workspace.rename", "workspace.archive", "workspace.restore"}
                ):
                    if action == "workspace.create":
                        user_key = str(intent.get("userWorkspaceKey") or "")
                        workspace_key = None
                        gate = user_workspace_operation_lifecycle(
                            project_root, default_db_path, user_key, workspace_keys=(),
                        )
                    elif is_user_update:
                        user_key = _user_workspace_update_intent_scope(intent)
                        workspace_key = None
                        gate = user_workspace_operation_lifecycle(project_root, default_db_path, user_key)
                    elif is_storage_switch:
                        user_key, workspace_key = _workspace_storage_switch_intent_scope(intent)
                        gate = workspace_operation_lifecycle(project_root, user_key, workspace_key)
                    else:
                        user_key, workspace_key = _workspace_intent_child_scope(intent)
                        if action == "workspace.rename":
                            gate = workspace_operation_lifecycle(project_root, user_key, workspace_key)
                        else:
                            gate = workspace_dangerous_operation_lifecycle(project_root, user_key, workspace_key)
                    # Match the action's normal owner through the terminal write.
                    lifecycle.enter_context(gate)
                    current = _workspace_mutation_row(project_root, intent["intentKey"])
                    if action == "workspace.create":
                        if current["action"] != action or current["userWorkspaceKey"] != user_key:
                            raise WorkspaceMutationRepairRequired("工作区创建恢复意图的动作或所属用户工作区已变化")
                    elif is_user_update:
                        if (
                            current["action"] != action
                            or current["userWorkspaceKey"] != intent["userWorkspaceKey"]
                            or current["workspaceKey"] != intent["workspaceKey"]
                            or _user_workspace_update_intent_scope(current) != user_key
                        ):
                            raise WorkspaceMutationRepairRequired("用户工作区启动恢复意图的动作或作用域已变化")
                    elif is_storage_switch:
                        if (
                            current["action"] != action
                            or current["userWorkspaceKey"] != intent["userWorkspaceKey"]
                            or current["workspaceKey"] != intent["workspaceKey"]
                            or _workspace_storage_switch_intent_scope(current) != (user_key, workspace_key)
                        ):
                            raise WorkspaceMutationRepairRequired("存储切换启动恢复意图的动作或作用域已变化")
                    elif current["action"] != action or _workspace_intent_child_scope(current) != (user_key, workspace_key):
                        operation = "改名" if action == "workspace.rename" else "状态"
                        raise WorkspaceMutationRepairRequired(f"工作区{operation}恢复意图的动作或作用域已变化")
                    if current["status"] not in pending_statuses:
                        continue
                    intent = current

                try:
                    if not intent["sideEffectsStarted"]:
                        intent = _mark_workspace_mutation_started(project_root, intent["intentKey"])
                    reconcile = resolve_reconciler(action) or _reconcile_workspace_mutation_intent
                    result = reconcile(project_root, default_db_path, intent)
                    _finalize_workspace_mutation_intent(
                        project_root,
                        intent["intentKey"],
                        status="success",
                        result=result,
                    )
                    recovered.append(str(intent["intentKey"]))
                except Exception as error:
                    try:
                        _finalize_workspace_mutation_intent(
                            project_root,
                            intent["intentKey"],
                            status="pending_repair",
                            error=error,
                        )
                    except Exception as terminal_error:
                        error.add_note(f"工作区启动恢复状态未能更新：{terminal_error}")
                    raise
        except Exception as error:
            failures.append({
                "intentKey": str(intent.get("intentKey") or ""),
                "action": str(intent.get("action") or ""),
                "error": str(error)[:240],
            })
    return {"pending": len(intents), "recovered": len(recovered), "recoveredIntentKeys": recovered, "failures": failures}


def _create_user_workspace_locked(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    password: str | None = None,
    source_workspace_key: str = DEFAULT_WORKSPACE_KEY,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> tuple[dict[str, Any], dict[str, Any]]:
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    if existing_intent is not None and existing_intent["action"] != "workspace.user.create":
        raise WorkspaceMutationRequestConflict("requestKey 已用于另一项工作区变更", existing_intent)
    existing_payload = existing_intent.get("payload") if existing_intent is not None else None
    if isinstance(existing_payload, dict):
        planned_user_key = str(existing_payload.get("targetUserWorkspaceKey") or "")
        planned_primary_key = str(existing_payload.get("targetWorkspaceKey") or "")
        planned_database_path = str(existing_payload.get("targetDatabasePath") or "")
        if not planned_user_key or not planned_primary_key or not planned_database_path:
            raise WorkspaceMutationPendingRepair("已有创建意图缺少目标恢复信息", existing_intent)
        planned_storage_engine = str(existing_payload.get("storageEngine") or "").strip().lower()
        if planned_storage_engine != WORKSPACE_STORAGE_ENGINE:
            raise WorkspaceMutationPendingRepair("已有创建意图缺少 DuckDB 目标", existing_intent)
    else:
        planned_user_key, planned_primary_key, planned_database_path, planned_storage_engine = _plan_user_workspace_creation(
            project_root,
            default_db_path,
            name,
            source_workspace_key,
        )
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.user.create",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=planned_user_key,
        workspace_key=planned_primary_key,
        payload={
            "name": str(name or "").strip(),
            "passwordProvided": bool(password),
            "sourceWorkspaceKey": source_workspace_key,
            "storageEngine": planned_storage_engine,
            "targetDatabasePath": planned_database_path,
            "targetUserWorkspaceKey": planned_user_key,
            "targetWorkspaceKey": planned_primary_key,
        },
        mutation=lambda: _create_user_workspace_once(
            project_root,
            default_db_path,
            name,
            password=password,
            source_workspace_key=source_workspace_key,
            planned_user_key=planned_user_key,
            planned_primary_key=planned_primary_key,
            storage_engine=planned_storage_engine,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
            password=password,
            _lifecycle_active=True,
        ),
    )
    if not isinstance(result, (list, tuple)) or len(result) != 2:
        raise RuntimeError("用户工作区创建回执格式错误")
    return dict(result[0]), dict(result[1])


def create_user_workspace(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    password: str | None = None,
    source_workspace_key: str = DEFAULT_WORKSPACE_KEY,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> tuple[dict[str, Any], dict[str, Any]]:
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    if existing_intent is not None and existing_intent["action"] != "workspace.user.create":
        raise WorkspaceMutationRequestConflict("requestKey 已用于另一项工作区变更", existing_intent)
    existing_payload = existing_intent.get("payload") if existing_intent is not None else None
    lifecycle_source_key = _validated_workspace_key(
        (
            existing_payload.get("sourceWorkspaceKey")
            if isinstance(existing_payload, dict)
            else source_workspace_key
        )
        or DEFAULT_WORKSPACE_KEY
    )
    source_workspace = find_workspace(project_root, default_db_path, lifecycle_source_key)
    source_user_key = _validated_workspace_key(
        source_workspace.get("userWorkspaceKey"),
        "用户工作区",
    )
    with user_workspace_operation_lifecycle(
        project_root,
        default_db_path,
        source_user_key,
        workspace_keys=[lifecycle_source_key],
    ):
        resolve_workspace_storage_path(
            project_root,
            default_db_path,
            lifecycle_source_key,
            expected_user_workspace_key=source_user_key,
        )
        return _create_user_workspace_locked(
            project_root,
            default_db_path,
            name,
            password=password,
            source_workspace_key=source_workspace_key,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
        )


def create_workspace(
    project_root: Path,
    default_db_path: Path,
    name: str,
    *,
    mode: str = "clone",
    source_workspace_key: str = DEFAULT_WORKSPACE_KEY,
    user_workspace_key: str | None = None,
    restore_snapshot_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    if existing_intent is not None and existing_intent["action"] != "workspace.create":
        raise WorkspaceMutationRequestConflict("requestKey 已用于另一项工作区变更", existing_intent)
    existing_payload = existing_intent.get("payload") if existing_intent is not None else None
    if isinstance(existing_payload, dict):
        planned_parent_key = str(existing_payload.get("userWorkspaceKey") or "")
        planned_workspace_key = str(existing_payload.get("targetWorkspaceKey") or "")
        planned_database_path = str(existing_payload.get("targetDatabasePath") or "")
        if not planned_parent_key or not planned_workspace_key or not planned_database_path:
            raise WorkspaceMutationPendingRepair("已有创建意图缺少目标恢复信息", existing_intent)
        planned_storage_engine = str(existing_payload.get("storageEngine") or "").strip().lower()
        if planned_storage_engine != WORKSPACE_STORAGE_ENGINE:
            raise WorkspaceMutationPendingRepair("已有创建意图缺少 DuckDB 目标", existing_intent)
    else:
        planned_parent_key, planned_workspace_key, planned_database_path = _plan_workspace_creation(
            project_root,
            default_db_path,
            name,
            mode=mode,
            source_workspace_key=source_workspace_key,
            user_workspace_key=user_workspace_key,
        )
        if Path(planned_database_path).suffix.lower() != ".duckdb":
            raise WorkspaceMutationRepairRequired("工作区创建计划的目标不是 DuckDB")
        planned_storage_engine = WORKSPACE_STORAGE_ENGINE
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.create",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=planned_parent_key,
        workspace_key=planned_workspace_key,
        payload={
            "mode": mode,
            "name": str(name or "").strip(),
            "requestedUserWorkspaceKey": user_workspace_key,
            "sourceWorkspaceKey": source_workspace_key,
            "storageEngine": planned_storage_engine,
            "targetDatabasePath": planned_database_path,
            "targetWorkspaceKey": planned_workspace_key,
            "userWorkspaceKey": planned_parent_key,
            **({"restoreSnapshotKey": restore_snapshot_key} if restore_snapshot_key else {}),
        },
        mutation=lambda: _create_workspace_once(
            project_root,
            default_db_path,
            name,
            mode=mode,
            source_workspace_key=source_workspace_key,
            user_workspace_key=planned_parent_key,
            planned_workspace_key=planned_workspace_key,
            restore_snapshot_key=restore_snapshot_key,
            storage_engine=planned_storage_engine,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
        ),
    )
    if not isinstance(result, dict):
        raise RuntimeError("工作区创建回执格式错误")
    return result


def _rename_workspace_once(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    name: str,
    *,
    expected_user_workspace_key: str | None = None,
) -> dict[str, Any]:
    key = _validated_workspace_key(workspace_key)
    workspace_name = str(name or "").strip()
    if not workspace_name or len(workspace_name) > 80:
        raise ValueError("工作区名称必须为 1-80 个字符")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        workspace = next(
            (item for item in registry["workspaces"] if isinstance(item, dict) and item.get("key") == key),
            None,
        )
        if workspace is None:
            raise ValueError(f"工作区不存在：{key}")
        parent_key = str(workspace.get("userWorkspaceKey") or "")
        if expected_user_workspace_key and parent_key != expected_user_workspace_key:
            raise ValueError("该工作区不属于当前用户工作区")
        duplicate = next(
            (
                item for item in registry["workspaces"]
                if isinstance(item, dict)
                and item.get("key") != key
                and item.get("userWorkspaceKey") == parent_key
                and str(item.get("name") or "").casefold() == workspace_name.casefold()
            ),
            None,
        )
        if duplicate is not None:
            raise ValueError(f"工作区名称已存在：{workspace_name}")
        workspace["name"] = workspace_name
        workspace["updatedAt"] = now_text()
        _write_registry(project_root, registry)
        return workspace


def _rename_workspace_locked(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    name: str,
    *,
    expected_user_workspace_key: str,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    normalized_name = str(name or "").strip()
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    if existing_intent is not None and existing_intent.get("action") != "workspace.rename":
        raise WorkspaceMutationRequestConflict("requestKey 已用于另一项工作区变更", existing_intent)
    existing_payload = existing_intent.get("payload") if isinstance(existing_intent, dict) else None
    if isinstance(existing_payload, dict):
        previous_name = str(existing_payload.get("previousName") or "")
    else:
        current_workspace = find_workspace(project_root, default_db_path, workspace_key)
        if current_workspace.get("userWorkspaceKey") != expected_user_workspace_key:
            raise ValueError("该工作区不属于当前用户工作区")
        previous_name = str(current_workspace.get("name") or "")
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.rename",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=expected_user_workspace_key,
        workspace_key=workspace_key,
        payload={
            "expectedUserWorkspaceKey": expected_user_workspace_key,
            "name": normalized_name,
            "previousName": previous_name,
            "workspaceKey": workspace_key,
        },
        mutation=lambda: _rename_workspace_once(
            project_root,
            default_db_path,
            workspace_key,
            normalized_name,
            expected_user_workspace_key=expected_user_workspace_key,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
            _lifecycle_active=True,
        ),
    )
    if not isinstance(result, dict):
        raise RuntimeError("工作区改名回执格式错误")
    return result


def rename_workspace(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    name: str,
    *,
    expected_user_workspace_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    workspace = find_workspace(project_root, default_db_path, workspace_key)
    user_key = _validated_workspace_key(
        expected_user_workspace_key or workspace.get("userWorkspaceKey"),
        "用户工作区",
    )
    with workspace_operation_lifecycle(project_root, user_key, workspace_key):
        return _rename_workspace_locked(
            project_root,
            default_db_path,
            workspace_key,
            name,
            expected_user_workspace_key=user_key,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
        )


def _set_workspace_status_locked(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    status: str,
    *,
    lifecycle_user_workspace_key: str,
    expected_user_workspace_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    after_mutation: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.restore" if status == "active" else "workspace.archive",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=expected_user_workspace_key,
        workspace_key=workspace_key,
        payload={
            "expectedUserWorkspaceKey": expected_user_workspace_key,
            "status": status,
            "workspaceKey": workspace_key,
        },
        mutation=lambda: _set_workspace_status_once(
            project_root,
            default_db_path,
            workspace_key,
            status,
            expected_user_workspace_key=expected_user_workspace_key,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
            _lifecycle_active=True,
        ),
        after_mutation=after_mutation,
        restore_scope=(lifecycle_user_workspace_key, workspace_key) if status == "active" else None,
    )
    if not isinstance(result, dict):
        raise RuntimeError("工作区状态变更回执格式错误")
    return result


def set_workspace_status(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    status: str,
    *,
    expected_user_workspace_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    after_mutation: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    user_key = str(expected_user_workspace_key or "").strip().lower()
    if not user_key:
        workspace = find_workspace(project_root, default_db_path, workspace_key)
        user_key = str(workspace.get("userWorkspaceKey") or "").strip().lower()

    with workspace_dangerous_operation_lifecycle(project_root, user_key, workspace_key):
        return _set_workspace_status_locked(
            project_root,
            default_db_path,
            workspace_key,
            status,
            lifecycle_user_workspace_key=user_key,
            expected_user_workspace_key=expected_user_workspace_key,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
            after_mutation=after_mutation,
        )


def _delete_workspace_locked(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    expected_user_workspace_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    before_mutation: Callable[[], None] | None = None,
    recovery_snapshot: dict[str, Any] | None = None,
    confirmation_name: str | None = None,
) -> dict[str, Any]:
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    if existing_intent is not None and existing_intent["action"] != "workspace.purge":
        raise WorkspaceMutationRequestConflict("requestKey 已用于另一项工作区变更", existing_intent)
    existing_payload = existing_intent.get("payload") if existing_intent is not None else None
    if isinstance(existing_payload, dict):
        mutation_payload = dict(existing_payload)
        workspace_snapshot = (
            mutation_payload.get("workspaceSnapshot")
            if isinstance(mutation_payload.get("workspaceSnapshot"), dict)
            else {}
        )
        stored_workspace_key = str(
            mutation_payload.get("workspaceKey") or workspace_snapshot.get("key") or ""
        )
        stored_user_workspace_key = str(
            mutation_payload.get("expectedUserWorkspaceKey")
            or workspace_snapshot.get("userWorkspaceKey")
            or ""
        )
        if (
            stored_workspace_key != workspace_key
            or (
                expected_user_workspace_key
                and stored_user_workspace_key != expected_user_workspace_key
            )
        ):
            raise WorkspaceMutationRequestConflict(
                "requestKey 已用于另一工作区的永久删除",
                existing_intent,
            )
        confirmed_name = resolve_workspace_delete_confirmation(
            confirmation_name,
            str(workspace_snapshot.get("name") or ""),
            source=source,
        )
        stored_confirmation = str(mutation_payload.get("confirmationName") or "")
        if stored_confirmation and stored_confirmation != confirmed_name:
            raise WorkspaceDeleteConfirmationMismatch("永久删除确认与既有 requestKey 不一致")
    else:
        workspace, database_path = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            workspace_key,
            allow_archived=True,
            expected_user_workspace_key=expected_user_workspace_key,
        )
        confirmed_name = resolve_workspace_delete_confirmation(
            confirmation_name,
            str(workspace.get("name") or ""),
            source=source,
        )
        mutation_payload = {
            "confirmationName": confirmed_name,
            "expectedUserWorkspaceKey": expected_user_workspace_key or workspace.get("userWorkspaceKey"),
            "targetDatabasePath": _workspace_intent_relative_path(project_root, database_path),
            "workspaceKey": workspace_key,
            "workspaceSnapshot": workspace,
        }
        recovery_reference = _workspace_purge_snapshot_reference(
            recovery_snapshot,
            user_workspace_key=str(workspace.get("userWorkspaceKey") or ""),
            workspace_key=str(workspace.get("key") or workspace_key),
        )
        if recovery_reference is not None:
            mutation_payload["recoverySnapshot"] = recovery_reference
    _validate_workspace_purge_recovery_snapshot(
        project_root,
        default_db_path,
        mutation_payload,
        required=(
            str((existing_intent or {}).get("source") or source) in {"frontend", "cli"}
            or bool(mutation_payload.get("recoverySnapshot"))
        ),
    )
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.purge",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=expected_user_workspace_key,
        workspace_key=workspace_key,
        payload=mutation_payload,
        mutation=lambda: _delete_workspace_once(
            project_root,
            default_db_path,
            workspace_key,
            expected_user_workspace_key=expected_user_workspace_key,
            confirmation_name=confirmed_name,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
            _lifecycle_active=True,
        ),
        validate_mutation=lambda: _validate_workspace_delete_once(
            project_root,
            default_db_path,
            workspace_key,
            expected_user_workspace_key=expected_user_workspace_key,
            confirmation_name=confirmed_name,
        ) or _validate_workspace_purge_recovery_snapshot(
            project_root,
            default_db_path,
            mutation_payload,
            required=(
                str((existing_intent or {}).get("source") or source) in {"frontend", "cli"}
                or bool(mutation_payload.get("recoverySnapshot"))
            ),
        ),
        before_mutation=before_mutation,
    )
    if not isinstance(result, dict):
        raise RuntimeError("工作区删除回执格式错误")
    return result


def delete_workspace(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    expected_user_workspace_key: str | None = None,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    before_mutation: Callable[[], None] | None = None,
    recovery_snapshot: dict[str, Any] | None = None,
    confirmation_name: str | None = None,
) -> dict[str, Any]:
    user_key = str(expected_user_workspace_key or "").strip().lower()
    if not user_key:
        existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
        existing_payload = existing_intent.get("payload") if isinstance(existing_intent, dict) else None
        if isinstance(existing_payload, dict):
            snapshot = existing_payload.get("workspaceSnapshot")
            user_key = str(
                existing_payload.get("expectedUserWorkspaceKey")
                or (snapshot.get("userWorkspaceKey") if isinstance(snapshot, dict) else "")
            ).strip().lower()
    if not user_key:
        workspace, _ = resolve_workspace_storage_path(
            project_root,
            default_db_path,
            workspace_key,
            allow_archived=True,
        )
        user_key = str(workspace.get("userWorkspaceKey") or "").strip().lower()

    with workspace_dangerous_operation_lifecycle(project_root, user_key, workspace_key):
        return _delete_workspace_locked(
            project_root,
            default_db_path,
            workspace_key,
            expected_user_workspace_key=expected_user_workspace_key,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
            before_mutation=before_mutation,
            recovery_snapshot=recovery_snapshot,
            confirmation_name=confirmation_name,
        )


def _rename_user_workspace_once(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    name: str,
) -> dict[str, Any]:
    key = _validated_workspace_key(user_workspace_key, "用户工作区")
    workspace_name = str(name or "").strip()
    if not workspace_name or len(workspace_name) > 80:
        raise ValueError("用户工作区名称必须为 1-80 个字符")
    with workspace_registry_lifecycle(project_root):
        registry = load_workspace_registry(project_root, default_db_path)
        user_workspace = next(
            (item for item in registry["userWorkspaces"] if isinstance(item, dict) and item.get("key") == key),
            None,
        )
        if user_workspace is None:
            raise ValueError(f"用户工作区不存在：{key}")
        duplicate = next(
            (
                item for item in registry["userWorkspaces"]
                if isinstance(item, dict)
                and item.get("key") != key
                and str(item.get("name") or "").casefold() == workspace_name.casefold()
            ),
            None,
        )
        if duplicate is not None:
            raise ValueError(f"用户工作区名称已存在：{workspace_name}")
        user_workspace["name"] = workspace_name
        user_workspace["updatedAt"] = now_text()
        _write_registry(project_root, registry)
        return public_user_workspace(project_root, user_workspace)


def _rename_user_workspace_locked(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    name: str,
    *,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    normalized_name = str(name or "").strip()
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    if existing_intent is not None and existing_intent.get("action") != "workspace.user.rename":
        raise WorkspaceMutationRequestConflict("requestKey 已用于另一项工作区变更", existing_intent)
    existing_payload = existing_intent.get("payload") if isinstance(existing_intent, dict) else None
    previous_name = (
        str(existing_payload.get("previousName") or "")
        if isinstance(existing_payload, dict)
        else str(find_user_workspace(project_root, default_db_path, user_workspace_key).get("name") or "")
    )
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.user.rename",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=user_workspace_key,
        payload={
            "name": normalized_name,
            "previousName": previous_name,
            "userWorkspaceKey": user_workspace_key,
        },
        mutation=lambda: _rename_user_workspace_once(
            project_root,
            default_db_path,
            user_workspace_key,
            normalized_name,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
            _lifecycle_active=True,
        ),
    )
    if not isinstance(result, dict):
        raise RuntimeError("用户工作区改名回执格式错误")
    return result


def rename_user_workspace(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    name: str,
    *,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
) -> dict[str, Any]:
    user_key = _validated_workspace_key(user_workspace_key, "用户工作区")
    with user_workspace_operation_lifecycle(project_root, default_db_path, user_key):
        return _rename_user_workspace_locked(
            project_root,
            default_db_path,
            user_key,
            name,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
        )


def _set_user_workspace_status_locked(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    status: str,
    *,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    after_mutation: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.user.restore" if status == "active" else "workspace.user.archive",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=user_workspace_key,
        payload={"status": status, "userWorkspaceKey": user_workspace_key},
        mutation=lambda: _set_user_workspace_status_once(
            project_root,
            default_db_path,
            user_workspace_key,
            status,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
            _lifecycle_active=True,
        ),
        after_mutation=after_mutation,
        restore_scope=(user_workspace_key, None) if status == "active" else None,
    )
    if not isinstance(result, dict):
        raise RuntimeError("用户工作区状态变更回执格式错误")
    return result


def set_user_workspace_status(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    status: str,
    *,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    after_mutation: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    with user_workspace_operation_lifecycle(
        project_root,
        default_db_path,
        user_workspace_key,
    ):
        return _set_user_workspace_status_locked(
            project_root,
            default_db_path,
            user_workspace_key,
            status,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
            after_mutation=after_mutation,
        )


class WorkspaceArchivePublication:
    """A scoped archive holds publication locks until its journal runs after_mutation."""

    def __init__(
        self,
        project_root: Path,
        default_db_path: Path,
        user_workspace_key: str,
        workspace_key: str | None,
        locks: ExitStack,
    ) -> None:
        self._project_root = project_root
        self._default_db_path = default_db_path
        self._user_workspace_key = user_workspace_key
        self._workspace_key = workspace_key
        self._locks = locks

    def hold_guard(self, guard: ContextManager[Any]) -> None:
        self._locks.enter_context(guard)

    def archive(
        self,
        *,
        request_key: str | None,
        actor: str,
        role: str,
        source: str,
        after_mutation: Callable[[Any], None],
    ) -> dict[str, Any]:
        def after_publication(result: Any) -> None:
            self._locks.close()
            after_mutation(result)

        context = {
            "request_key": request_key,
            "actor": actor,
            "role": role,
            "source": source,
            "after_mutation": after_publication,
        }
        if self._workspace_key is None:
            return _set_user_workspace_status_locked(
                self._project_root,
                self._default_db_path,
                self._user_workspace_key,
                "archived",
                **context,
            )
        return _set_workspace_status_locked(
            self._project_root,
            self._default_db_path,
            self._workspace_key,
            "archived",
            lifecycle_user_workspace_key=self._user_workspace_key,
            expected_user_workspace_key=self._user_workspace_key,
            **context,
        )


@contextmanager
def workspace_archive_publication(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str | None = None,
) -> Iterator[WorkspaceArchivePublication]:
    with user_workspace_snapshot_lifecycle(project_root, user_workspace_key):
        with ExitStack() as locks:
            if workspace_key is None:
                locks.enter_context(user_workspace_operation_lifecycle(project_root, default_db_path, user_workspace_key))
            else:
                locks.enter_context(workspace_dangerous_operation_lifecycle(project_root, user_workspace_key, workspace_key))
            yield WorkspaceArchivePublication(project_root, default_db_path, user_workspace_key, workspace_key, locks)


def _delete_user_workspace_locked(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    *,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    before_mutation: Callable[[], None] | None = None,
    confirmation_name: str | None = None,
    replay_proof: str | None = None,
    replay_authorization_token: str | None = None,
) -> dict[str, Any]:
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    if existing_intent is not None and existing_intent["action"] != "workspace.user.purge":
        raise WorkspaceMutationRequestConflict("requestKey 已用于另一项工作区变更", existing_intent)
    existing_payload = existing_intent.get("payload") if existing_intent is not None else None
    if isinstance(existing_payload, dict):
        mutation_payload = dict(existing_payload)
        user_workspace_snapshot = (
            mutation_payload.get("userWorkspaceSnapshot")
            if isinstance(mutation_payload.get("userWorkspaceSnapshot"), dict)
            else {}
        )
        stored_user_workspace_key = str(
            mutation_payload.get("userWorkspaceKey") or user_workspace_snapshot.get("key") or ""
        )
        if stored_user_workspace_key != user_workspace_key:
            raise WorkspaceMutationRequestConflict(
                "requestKey 已用于另一用户工作区的永久删除",
                existing_intent,
            )
        confirmed_name = resolve_workspace_delete_confirmation(
            confirmation_name,
            str(user_workspace_snapshot.get("name") or ""),
            source=source,
        )
        stored_confirmation = str(mutation_payload.get("confirmationName") or "")
        if stored_confirmation and stored_confirmation != confirmed_name:
            raise WorkspaceDeleteConfirmationMismatch("永久删除确认与既有 requestKey 不一致")
        if existing_intent.get("source") == "frontend":
            if mutation_payload.get("replayProofSchema") != USER_WORKSPACE_PURGE_REPLAY_PROOF_SCHEMA:
                raise ValueError("永久删除重放凭证无效")
            if not _user_workspace_purge_replay_proof_matches(
                mutation_payload.get("replayProofDigest"),
                replay_proof,
                authorization_token=(
                    replay_authorization_token
                    if mutation_payload.get("passwordRequired") is True
                    else ""
                ),
                request_key=request_key,
                user_workspace_key=user_workspace_key,
                confirmation_name=confirmed_name,
                actor=actor,
                role=role,
                source=source,
            ):
                raise ValueError("永久删除重放凭证无效")
    else:
        registry = load_workspace_registry(project_root, default_db_path)
        user_workspace = next(
            (
                item for item in registry["userWorkspaces"]
                if isinstance(item, dict) and item.get("key") == user_workspace_key
            ),
            None,
        )
        if user_workspace is None:
            raise ValueError(f"用户工作区不存在：{user_workspace_key}")
        confirmed_name = resolve_workspace_delete_confirmation(
            confirmation_name,
            str(user_workspace.get("name") or ""),
            source=source,
        )
        child_snapshots = [
            dict(item) for item in registry["workspaces"]
            if isinstance(item, dict) and item.get("userWorkspaceKey") == user_workspace_key
        ]
        child_database_paths = []
        for child in child_snapshots:
            _, database_path = resolve_workspace_storage_path(
                project_root,
                default_db_path,
                str(child.get("key") or ""),
                allow_archived=True,
                expected_user_workspace_key=user_workspace_key,
            )
            child_database_paths.append(_workspace_intent_relative_path(project_root, database_path))
        password_required = _read_credential(project_root, user_workspace_key) is not None
        if (
            str(source or "system").strip() == "frontend"
            and password_required
            and not USER_WORKSPACE_PURGE_REPLAY_PROOF_PATTERN.fullmatch(
                str(replay_authorization_token or "")
            )
        ):
            raise ValueError("永久删除认证凭证无效")
        mutation_payload = {
            "childDatabasePaths": child_database_paths,
            "childWorkspaceSnapshots": child_snapshots,
            "confirmationName": confirmed_name,
            "passwordRequired": password_required,
            "snapshotDirectory": _workspace_intent_relative_path(
                project_root,
                user_workspace_snapshot_directory(project_root, user_workspace_key),
            ),
            "userWorkspaceKey": user_workspace_key,
            "userWorkspaceSnapshot": user_workspace,
        }
        if str(source or "system").strip() == "frontend":
            mutation_payload.update({
                "replayProofDigest": _user_workspace_purge_replay_proof_digest(
                    replay_proof,
                    authorization_token=(replay_authorization_token if password_required else ""),
                    request_key=request_key,
                    user_workspace_key=user_workspace_key,
                    confirmation_name=confirmed_name,
                    actor=actor,
                    role=role,
                    source=source,
                ),
                "replayProofSchema": USER_WORKSPACE_PURGE_REPLAY_PROOF_SCHEMA,
            })
    result = run_workspace_registry_mutation(
        project_root,
        request_key=request_key,
        action="workspace.user.purge",
        actor=actor,
        role=role,
        source=source,
        user_workspace_key=user_workspace_key,
        payload=mutation_payload,
        mutation=lambda: _delete_user_workspace_once(
            project_root,
            default_db_path,
            user_workspace_key,
            confirmation_name=confirmed_name,
        ),
        recovery=lambda intent: _reconcile_workspace_mutation_intent(
            project_root,
            default_db_path,
            intent,
            _lifecycle_active=True,
        ),
        validate_mutation=lambda: _validate_user_workspace_delete_once(
            project_root,
            default_db_path,
            user_workspace_key,
            confirmation_name=confirmed_name,
        ),
        before_mutation=before_mutation,
    )
    if not isinstance(result, dict):
        raise RuntimeError("用户工作区删除回执格式错误")
    return result


def delete_user_workspace(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    *,
    request_key: str | None = None,
    actor: str = "system",
    role: str = "system",
    source: str = "system",
    before_mutation: Callable[[], None] | None = None,
    confirmation_name: str | None = None,
    replay_proof: str | None = None,
    replay_authorization_token: str | None = None,
) -> dict[str, Any]:
    existing_intent = _workspace_mutation_by_request_key(project_root, request_key)
    existing_payload = existing_intent.get("payload") if isinstance(existing_intent, dict) else None
    replay_child_keys = None
    if isinstance(existing_payload, dict):
        replay_child_keys = [
            str(item.get("key") or "")
            for item in (existing_payload.get("childWorkspaceSnapshots") or [])
            if isinstance(item, dict) and item.get("key")
        ]
    with user_workspace_operation_lifecycle(
        project_root,
        default_db_path,
        user_workspace_key,
        workspace_keys=replay_child_keys,
    ):
        result = _delete_user_workspace_locked(
            project_root,
            default_db_path,
            user_workspace_key,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
            before_mutation=before_mutation,
            confirmation_name=confirmation_name,
            replay_proof=replay_proof,
            replay_authorization_token=replay_authorization_token,
        )
        return result


def workspace_summary(
    database_path: Path,
    *,
    storage_engine: str = WORKSPACE_STORAGE_ENGINE,
    project_root: Path | None = None,
) -> dict[str, Any]:
    summary = {"tables": 0, "dashboards": 0, "views": 0, "widgets": 0, "health": "ready"}
    engine = str(storage_engine or "").strip().lower()
    try:
        if path_is_symlink_or_junction(database_path) or not database_path.is_file():
            raise ValueError("workspace database is missing or link-like")
        if engine != WORKSPACE_STORAGE_ENGINE:
            raise ValueError("普通工作区运行时仅支持 DuckDB")
        from storage_engine import WorkspaceStorageDescriptor, workspace_store

        store = workspace_store(
            WorkspaceStorageDescriptor(engine, database_path),
            project_root=Path(project_root or Path(__file__).resolve().parent),
        )
        with store.connect(read_only=True) as connection:
            table_names = set(store.query_engine().table_names(connection))
            for table_name, summary_key in (
                (NAV_TABLE, "tables"),
                (DASHBOARD_CONFIG_TABLE, "dashboards"),
                (TABLE_VIEW_TABLE, "views"),
                (DASHBOARD_WIDGET_TABLE, "widgets"),
            ):
                if table_name not in table_names:
                    continue
                if table_name == NAV_TABLE:
                    row = connection.execute(
                        f'SELECT COUNT(*) FROM "{NAV_TABLE}" WHERE "模块类型" = ?',
                        ["table"],
                    ).fetchone()
                else:
                    row = connection.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()
                summary[summary_key] = int(row[0])
    except Exception:
        summary["health"] = "error"
    return summary


def list_workspaces(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str | None = None,
) -> list[dict[str, Any]]:
    registry = load_workspace_registry(project_root, default_db_path)
    parent_key = _validated_workspace_key(user_workspace_key, "用户工作区") if user_workspace_key else None
    result = []
    for item in registry["workspaces"]:
        if not isinstance(item, dict) or (parent_key and item.get("userWorkspaceKey") != parent_key):
            continue
        try:
            workspace, database_path = resolve_workspace_storage_path(
                project_root,
                default_db_path,
                str(item.get("key") or ""),
                allow_archived=True,
                expected_user_workspace_key=parent_key,
            )
            summary = workspace_summary(
                database_path,
                storage_engine=str(workspace.get("storageEngine") or ""),
                project_root=project_root,
            )
        except ValueError:
            summary = {"tables": 0, "dashboards": 0, "views": 0, "widgets": 0, "health": "missing"}
        result.append({**item, "summary": summary})
    return result

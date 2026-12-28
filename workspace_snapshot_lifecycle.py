"""Snapshot path checks and lock ordering for recovery-bound workspace operations."""

from __future__ import annotations

import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path

from process_file_lock import exclusive_file_lock
from workspace_operation_lock import workspace_operation_lifecycle
from workspace_paths import WORKSPACES_DIRECTORY_NAME, WORKSPACE_KEY_PATTERN, path_is_symlink_or_junction, workspaces_root


SNAPSHOT_STATUSES = frozenset({"ready", "invalid", "missing"})
_SNAPSHOT_LOCKS_GUARD = threading.Lock()
_SNAPSHOT_LOCKS: dict[str, threading.RLock] = {}
_SNAPSHOT_LOCK_STATE = threading.local()


class WorkspaceSnapshotError(ValueError):
    def __init__(self, message: str, *, status: str = "invalid") -> None:
        super().__init__(message)
        self.status = status if status in SNAPSHOT_STATUSES else "invalid"


def validated_snapshot_key(value: str, label: str) -> str:
    key = str(value or "").strip().lower()
    if not WORKSPACE_KEY_PATTERN.fullmatch(key):
        raise WorkspaceSnapshotError(f"{label}格式错误")
    return key


def automatic_snapshot_request_key(request_key: str, reason: str) -> str:
    """Derive a durable recovery-point request key from the caller's operation key."""
    candidate = f"{request_key}:snapshot:{reason}"
    if len(candidate) <= 200:
        return candidate
    return f"workspace-snapshot-{hashlib.sha256(candidate.encode('utf-8')).hexdigest()}"


def snapshot_key_for_request(user_workspace_key: str, workspace_key: str, request_key: str) -> str:
    digest = hashlib.sha256(
        f"{user_workspace_key}|{workspace_key}|{request_key}".encode("utf-8")
    ).hexdigest()
    return f"snapshot-{digest[:16]}"


def automatic_snapshot_key(user: str, sandbox: str, request_key: str, reason: str) -> str:
    """Match a public automatic recovery receipt without exposing the internal request key."""
    return snapshot_key_for_request(user, sandbox, automatic_snapshot_request_key(request_key.strip(), reason))


def snapshot_root(project_root: Path) -> Path:
    project = project_root.resolve()
    workspace_root = workspaces_root(project_root)
    resolved_workspace_root = workspace_root.resolve()
    if resolved_workspace_root != project / WORKSPACES_DIRECTORY_NAME:
        raise WorkspaceSnapshotError("快照根目录越界")
    raw_root = workspace_root / ".snapshots"
    if path_is_symlink_or_junction(raw_root):
        raise WorkspaceSnapshotError("快照根目录不能是符号链接或目录联接")
    resolved_root = raw_root.resolve()
    if resolved_root != resolved_workspace_root / ".snapshots":
        raise WorkspaceSnapshotError("快照根目录越界")
    return raw_root


def safe_snapshot_child(root: Path, *parts: str) -> Path:
    target = root.joinpath(*parts)
    resolved_root = root.resolve()
    resolved_target = target.resolve()
    if resolved_target != resolved_root and resolved_root not in resolved_target.parents:
        raise WorkspaceSnapshotError("快照路径越界")
    current = target
    while True:
        if path_is_symlink_or_junction(current):
            raise WorkspaceSnapshotError("快照路径不能经过符号链接或目录联接")
        if current == root:
            break
        current = current.parent
    return target


def snapshot_scope_directory(project_root: Path, user_workspace_key: str, workspace_key: str) -> Path:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    return safe_snapshot_child(snapshot_root(project_root), user_key, source_key)


def user_workspace_snapshot_directory(project_root: Path, user_workspace_key: str) -> Path:
    """Return the only allowed recovery-point root for one user workspace."""
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    return safe_snapshot_child(snapshot_root(project_root), user_key)


def _user_snapshot_process_lock_path(project_root: Path, user_workspace_key: str) -> Path:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    lock_root = safe_snapshot_child(workspaces_root(project_root), ".snapshot-locks")
    if path_is_symlink_or_junction(lock_root) or (lock_root.exists() and not lock_root.is_dir()):
        raise WorkspaceSnapshotError("恢复点锁目录不安全")
    lock_root.mkdir(parents=True, exist_ok=True)
    return safe_snapshot_child(lock_root, f"{user_key}.lock")


def _local_user_snapshot_lock(project_root: Path, user_workspace_key: str) -> threading.RLock:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    identity = f"{project_root.resolve()}::{user_key}"
    with _SNAPSHOT_LOCKS_GUARD:
        return _SNAPSHOT_LOCKS.setdefault(identity, threading.RLock())


@contextmanager
def user_workspace_snapshot_lifecycle(project_root: Path, user_workspace_key: str):
    """Serialize one user's snapshot publication and purge across threads and processes."""
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    directory = user_workspace_snapshot_directory(project_root, user_key)
    local_lock = _local_user_snapshot_lock(project_root, user_key)
    state = getattr(_SNAPSHOT_LOCK_STATE, "held", None)
    if state is None:
        state = {}
        _SNAPSHOT_LOCK_STATE.held = state
    identity = str(_user_snapshot_process_lock_path(project_root, user_key).resolve())
    with local_lock:
        if identity in state:
            state[identity] += 1
            try:
                yield directory
            finally:
                state[identity] -= 1
            return
        lock_path = Path(identity)
        if path_is_symlink_or_junction(lock_path) or (lock_path.exists() and not lock_path.is_file()):
            raise WorkspaceSnapshotError("恢复点生命周期锁文件不安全")
        with (
            lock_path.open("a+b") as stream,
            exclusive_file_lock(
                stream,
                timeout_seconds=120.0,
                timeout_error=WorkspaceSnapshotError("等待该用户工作区的恢复点生命周期锁超时"),
                blocking_posix=True,
            ),
        ):
            state[identity] = 1
            try:
                yield directory
            finally:
                state.pop(identity, None)


@contextmanager
def workspace_dangerous_operation_lifecycle(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
):
    """Hold the canonical user -> workspace lock order for recovery-bound writes."""

    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    with user_workspace_snapshot_lifecycle(project_root, user_key):
        with workspace_operation_lifecycle(project_root, user_key, source_key):
            yield


def snapshot_directory(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
) -> Path:
    key = validated_snapshot_key(snapshot_key, "快照键")
    return safe_snapshot_child(snapshot_scope_directory(project_root, user_workspace_key, workspace_key), key)

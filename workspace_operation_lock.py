from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from typing import Callable, Iterator

from process_file_lock import exclusive_file_lock
from workspace_paths import WORKSPACES_DIRECTORY_NAME, WORKSPACE_KEY_PATTERN, path_is_symlink_or_junction


_LOCAL_LOCKS_GUARD = threading.Lock()
_LOCAL_LOCKS: dict[str, threading.RLock] = {}
_LOCK_STATE = threading.local()


class WorkspaceOperationLockError(RuntimeError):
    pass


class WorkspaceOperationLockTimeout(WorkspaceOperationLockError):
    pass


def _validated_scope_key(value: str, label: str) -> str:
    key = str(value or "").strip().lower()
    if not WORKSPACE_KEY_PATTERN.fullmatch(key):
        raise WorkspaceOperationLockError(f"{label}格式错误")
    return key


def _operation_lock_path(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> Path:
    project = project_root.resolve()
    workspace_root = project_root / WORKSPACES_DIRECTORY_NAME
    if workspace_root.resolve() != project / WORKSPACES_DIRECTORY_NAME:
        raise WorkspaceOperationLockError("工作区操作锁根目录越界")
    lock_root = workspace_root / ".operation-locks"
    if path_is_symlink_or_junction(lock_root) or (lock_root.exists() and not lock_root.is_dir()):
        raise WorkspaceOperationLockError("工作区操作锁目录不安全")
    lock_root.mkdir(parents=True, exist_ok=True)
    user_key = _validated_scope_key(user_workspace_key, "用户工作区键")
    scope_key = _validated_scope_key(workspace_key, "工作区键")
    lock_path = lock_root / f"{user_key}--{scope_key}.lock"
    if lock_path.resolve().parent != lock_root.resolve():
        raise WorkspaceOperationLockError("工作区操作锁路径越界")
    return lock_path


def _local_operation_lock(identity: str) -> threading.RLock:
    with _LOCAL_LOCKS_GUARD:
        return _LOCAL_LOCKS.setdefault(identity, threading.RLock())


@contextmanager
def workspace_operation_lifecycle(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    timeout_seconds: float = 120.0,
    check_wait: Callable[[], None] | None = None,
) -> Iterator[None]:
    """Serialize writes to one workspace across threads and processes.

    This lock deliberately does not acquire the per-user snapshot/purge lock.
    Callers that need both must acquire the user lock first, then enter here.
    """

    lock_path = _operation_lock_path(project_root, user_workspace_key, workspace_key)
    identity = str(lock_path.resolve())
    local_lock = _local_operation_lock(identity)
    state = getattr(_LOCK_STATE, "held", None)
    if state is None:
        state = {}
        _LOCK_STATE.held = state
    timeout_seconds = max(0.0, timeout_seconds)
    deadline = monotonic() + timeout_seconds
    timeout_error = WorkspaceOperationLockTimeout("等待该工作区的写入生命周期锁超时")
    if check_wait is None:
        if not local_lock.acquire(timeout=timeout_seconds):
            raise timeout_error
    else:
        while True:
            check_wait()
            if local_lock.acquire(timeout=max(0, min(0.05, deadline - monotonic()))):
                break
            if monotonic() >= deadline:
                raise timeout_error
    try:
        if identity in state:
            state[identity] += 1
            try:
                yield
            finally:
                state[identity] -= 1
            return
        if path_is_symlink_or_junction(lock_path) or (lock_path.exists() and not lock_path.is_file()):
            raise WorkspaceOperationLockError("工作区操作锁文件不安全")
        with (
            lock_path.open("a+b") as stream,
            exclusive_file_lock(
                stream,
                timeout_seconds=max(0.0, deadline - monotonic()),
                timeout_error=timeout_error,
                check_wait=check_wait,
            ),
        ):
            state[identity] = 1
            try:
                yield
            finally:
                state.pop(identity, None)
    finally:
        local_lock.release()

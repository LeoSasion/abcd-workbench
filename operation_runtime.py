from __future__ import annotations

import hmac
import json
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Protocol

from deterministic_json import sha256_compact_sorted_json


TASK_SCHEMA = "abcd-operation-task/v1"
RECEIPT_SCHEMA = "abcd-operation-receipt/v1"
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_CANCELING = "canceling"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELED = "canceled"
STATUS_TIMED_OUT = "timed-out"
ACTIVE_STATUSES = frozenset({STATUS_QUEUED, STATUS_RUNNING, STATUS_CANCELING})
TERMINAL_STATUSES = frozenset({STATUS_SUCCEEDED, STATUS_FAILED, STATUS_CANCELED, STATUS_TIMED_OUT})
OPERATION_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
KIND_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
BACKEND_POLICIES = frozenset({"inline", "thread", "process"})
PERSISTENCE_POLICIES = frozenset({"memory", "durable"})
MAX_REQUEST_ID_LENGTH = 256
MAX_OPERATION_RESULT_BYTES = 4 * 1024 * 1024
WORKER_ENVELOPE_SCHEMA = "abcd-worker-envelope/v1"
MAX_WORKER_INPUT_BYTES = 1024 * 1024
MAX_WORKER_OUTPUT_BYTES = 6 * 1024 * 1024
IDEMPOTENCY_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class OperationError(Exception):
    code = "OPERATION_FAILED"
    http_status = 500
    retryable = False
    requires_review = False

    def __init__(
        self,
        message: str = "操作失败",
        *,
        retryable: bool | None = None,
        requires_review: bool | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(str(message or "操作失败"))
        self.retryable = self.retryable if retryable is None else bool(retryable)
        self.requires_review = self.requires_review if requires_review is None else bool(requires_review)
        self.details = dict(details or {})


class OperationValidationError(OperationError):
    code = "OPERATION_INVALID"
    http_status = 400


class OperationConflict(OperationError):
    code = "OPERATION_CONFLICT"
    http_status = 409


class OperationContextChanged(OperationConflict):
    code = "OPERATION_CONTEXT_CHANGED"
    retryable = True


class OperationNotFound(OperationError):
    code = "OPERATION_NOT_FOUND"
    http_status = 404


class OperationCanceled(OperationError):
    code = "OPERATION_CANCELED"
    http_status = 409


class OperationTimedOut(OperationError):
    code = "OPERATION_TIMED_OUT"
    http_status = 408
    retryable = True


def now_text() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def normalize_operation_key(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return f"operation_{uuid.uuid4().hex}"
    if not OPERATION_KEY_PATTERN.fullmatch(text):
        raise OperationValidationError("operationKey 只支持字母、数字、下划线和短横线，最长 128 个字符")
    return text


def _required_text(value: Any, field_name: str, *, maximum: int = 128) -> str:
    text = str(value or "").strip()
    if not text:
        raise OperationValidationError(f"缺少 {field_name}")
    if len(text) > maximum:
        raise OperationValidationError(f"{field_name} 最长 {maximum} 个字符")
    return text


def operation_idempotency_intent_digest(value: Mapping[str, Any]) -> str:
    """Return a stable digest for one caller-visible idempotency intent."""
    if not isinstance(value, Mapping):
        raise OperationValidationError("幂等意图必须是对象")
    try:
        digest = sha256_compact_sorted_json(value, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise OperationValidationError("幂等意图必须可稳定序列化为 JSON") from error
    return f"sha256:{digest}"


@dataclass(frozen=True)
class OperationScope:
    user_workspace_key: str
    workspace_key: str
    actor: str = ""
    role: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "user_workspace_key", _required_text(self.user_workspace_key, "userWorkspaceKey"))
        object.__setattr__(self, "workspace_key", _required_text(self.workspace_key, "workspaceKey"))
        object.__setattr__(self, "actor", _required_text(self.actor, "actor")[:128])
        object.__setattr__(self, "role", _required_text(self.role, "role").lower()[:64])

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "OperationScope":
        if not isinstance(value, Mapping):
            raise OperationValidationError("TaskSpec.scope 必须是对象")
        return cls(
            user_workspace_key=value.get("userWorkspaceKey", ""),
            workspace_key=value.get("workspaceKey", ""),
            actor=value.get("actor", ""),
            role=value.get("role", ""),
        )

    def to_dict(self, *, include_actor: bool = True) -> dict[str, str]:
        result = {
            "userWorkspaceKey": self.user_workspace_key,
            "workspaceKey": self.workspace_key,
        }
        if include_actor:
            result.update({"actor": self.actor, "role": self.role})
        return result


@dataclass(frozen=True)
class TaskSpec:
    operation_key: str
    kind: str
    scope: OperationScope
    payload: Mapping[str, Any] = field(default_factory=dict)
    timeout_seconds: float = 120
    backend_policy: str = "inline"
    persistence_policy: str = "memory"
    request_id: str = ""
    context_digest: str = ""
    idempotency_digest: str = ""
    schema: str = TASK_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != TASK_SCHEMA:
            raise OperationValidationError(f"不支持的 TaskSpec schema：{self.schema}")
        operation_key = normalize_operation_key(self.operation_key)
        kind = _required_text(self.kind, "kind")
        if not KIND_PATTERN.fullmatch(kind):
            raise OperationValidationError("kind 只支持字母、数字、下划线和短横线，最长 128 个字符")
        if not isinstance(self.scope, OperationScope):
            raise OperationValidationError("TaskSpec.scope 无效")
        if not isinstance(self.payload, Mapping):
            raise OperationValidationError("TaskSpec.payload 必须是对象")
        try:
            timeout_seconds = float(self.timeout_seconds)
        except (TypeError, ValueError) as error:
            raise OperationValidationError("timeoutSeconds 必须是数字") from error
        if timeout_seconds <= 0:
            raise OperationValidationError("timeoutSeconds 必须大于 0")
        backend_policy = str(self.backend_policy or "inline").strip()
        if backend_policy not in BACKEND_POLICIES:
            raise OperationValidationError(f"不支持的 backendPolicy：{backend_policy}")
        persistence_policy = str(self.persistence_policy or "memory").strip()
        if persistence_policy not in PERSISTENCE_POLICIES:
            raise OperationValidationError(f"不支持的 persistencePolicy：{persistence_policy}")
        request_id = str(self.request_id or "").strip()
        if len(request_id) > MAX_REQUEST_ID_LENGTH:
            raise OperationValidationError(f"requestId 最长 {MAX_REQUEST_ID_LENGTH} 个字符")
        context_digest = str(self.context_digest or "").strip()
        if len(context_digest) > 256:
            raise OperationValidationError("contextDigest 最长 256 个字符")
        payload = dict(self.payload)
        idempotency_digest = str(self.idempotency_digest or "").strip().lower()
        if idempotency_digest and not request_id:
            raise OperationValidationError("idempotencyDigest 必须与 requestId 一起使用")
        if idempotency_digest and not IDEMPOTENCY_DIGEST_PATTERN.fullmatch(idempotency_digest):
            raise OperationValidationError("idempotencyDigest 必须是 sha256 摘要")
        if request_id and not idempotency_digest:
            idempotency_digest = operation_idempotency_intent_digest({
                "schema": "abcd-operation-idempotency-intent/v1",
                "kind": kind,
                "scope": self.scope.to_dict(),
                "payload": payload,
            })
        object.__setattr__(self, "operation_key", operation_key)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "payload", payload)
        object.__setattr__(self, "timeout_seconds", timeout_seconds)
        object.__setattr__(self, "backend_policy", backend_policy)
        object.__setattr__(self, "persistence_policy", persistence_policy)
        object.__setattr__(self, "request_id", request_id)
        object.__setattr__(self, "context_digest", context_digest)
        object.__setattr__(self, "idempotency_digest", idempotency_digest)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "TaskSpec":
        if not isinstance(value, Mapping):
            raise OperationValidationError("TaskSpec 必须是对象")
        return cls(
            schema=str(value.get("schema") or TASK_SCHEMA),
            operation_key=value.get("operationKey", ""),
            kind=value.get("kind", ""),
            scope=OperationScope.from_mapping(value.get("scope") or {}),
            payload=value.get("payload") or {},
            timeout_seconds=value.get("timeoutSeconds", 120),
            backend_policy=value.get("backendPolicy", "inline"),
            persistence_policy=value.get("persistencePolicy", "memory"),
            request_id=value.get("requestId", ""),
            context_digest=value.get("contextDigest", ""),
            idempotency_digest=value.get("idempotencyDigest", ""),
        )

    @classmethod
    def create(
        cls,
        *,
        operation_key: Any = "",
        user_workspace_key: str,
        workspace_key: str,
        kind: str,
        payload: Mapping[str, Any] | None = None,
        timeout_seconds: float = 120,
        backend_policy: str = "inline",
        persistence_policy: str = "memory",
        request_id: str = "",
        context_digest: str = "",
        idempotency_digest: str = "",
        actor: str = "",
        role: str = "",
    ) -> "TaskSpec":
        return cls(
            operation_key=normalize_operation_key(operation_key),
            kind=kind,
            scope=OperationScope(user_workspace_key, workspace_key, actor, role),
            payload=dict(payload or {}),
            timeout_seconds=timeout_seconds,
            backend_policy=backend_policy,
            persistence_policy=persistence_policy,
            request_id=request_id,
            context_digest=context_digest,
            idempotency_digest=idempotency_digest,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "operationKey": self.operation_key,
            "kind": self.kind,
            "scope": self.scope.to_dict(),
            "payload": dict(self.payload),
            "timeoutSeconds": self.timeout_seconds,
            "backendPolicy": self.backend_policy,
            "persistencePolicy": self.persistence_policy,
            "requestId": self.request_id,
            "contextDigest": self.context_digest,
            "idempotencyDigest": self.idempotency_digest,
        }


def same_task_idempotency_intent(left: TaskSpec, right: TaskSpec) -> bool:
    if left.kind != right.kind or left.scope != right.scope or left.request_id != right.request_id:
        return False
    if not left.idempotency_digest or not right.idempotency_digest:
        return False
    return hmac.compare_digest(left.idempotency_digest, right.idempotency_digest)


ContextDigestProvider = Callable[[TaskSpec], str]


def _validate_task_context_digest(
    task_spec: TaskSpec,
    context_digest_provider: ContextDigestProvider | None,
) -> None:
    expected = task_spec.context_digest
    if not expected:
        return
    if context_digest_provider is None:
        raise OperationValidationError("当前执行后端未配置 contextDigest 校验器")
    actual = str(context_digest_provider(task_spec) or "").strip()
    if not actual:
        raise OperationValidationError("当前执行上下文没有生成 contextDigest")
    if actual != expected:
        raise OperationContextChanged(
            "任务上下文已变化，请重新提交",
            details={"expectedContextDigest": expected, "actualContextDigest": actual},
        )


class _OperationConnectionBinding:
    def __init__(self, connection: Any) -> None:
        self._connection = connection
        self._lock = threading.Lock()
        self._detached = threading.Event()

    def _try_interrupt(self) -> bool:
        with self._lock:
            if self._connection is None:
                return False
            try:
                self._connection.interrupt()
            except Exception:
                return False
            return bool(getattr(self._connection, "read_only", False))

    def interrupt(self) -> None:
        # DuckDB can clear an early interrupt at the start of the next query.
        # Only repeat for this read binding, never during write rollback.
        if self._try_interrupt():
            threading.Thread(target=self._interrupt_read, daemon=True).start()

    def _interrupt_read(self) -> None:
        while not self._detached.wait(0.02):
            if not self._try_interrupt():
                return

    def detach(self) -> None:
        # Wait for an in-flight interrupt before the caller can reuse the connection.
        with self._lock:
            self._connection = None
            self._detached.set()


@dataclass
class _OperationState:
    operation_key: str
    user_workspace_key: str
    workspace_key: str
    kind: str
    timeout_seconds: float
    task_spec: TaskSpec
    status: str = STATUS_QUEUED
    stage: str = "queued"
    progress: int | None = 0
    message: str = "等待执行"
    queued_at: str = field(default_factory=now_text)
    queued_monotonic: float = field(default_factory=time.monotonic)
    started_at: str = ""
    started_monotonic: float | None = None
    finished_at: str = ""
    finished_monotonic: float | None = None
    cancel_requested: bool = False
    cancelable: bool = True
    error_code: str = ""
    error_message: str = ""
    error_retryable: bool = False
    error_requires_review: bool = False
    error_details: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)
    last_sequence: int = 0
    events: list[dict[str, Any]] = field(default_factory=list, repr=False)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    connection_binding: _OperationConnectionBinding | None = field(default=None, repr=False)
    generation: object = field(default_factory=object, repr=False)

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.user_workspace_key, self.workspace_key, self.operation_key


class OperationRegistry:
    def __init__(
        self,
        max_entries: int = 512,
        retention_seconds: float = 3600,
        max_events_per_operation: int = 512,
        pre_cancel_ttl_seconds: float = 30,
        max_pre_cancel_tombstones: int | None = None,
    ) -> None:
        self.max_entries = max(16, int(max_entries))
        self.retention_seconds = max(60, float(retention_seconds))
        self.max_events_per_operation = max(16, int(max_events_per_operation))
        self.pre_cancel_ttl_seconds = max(0.1, float(pre_cancel_ttl_seconds))
        self.max_pre_cancel_tombstones = max(
            16,
            int(max_pre_cancel_tombstones if max_pre_cancel_tombstones is not None else self.max_entries),
        )
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._items: OrderedDict[tuple[str, str, str], _OperationState] = OrderedDict()
        self._request_ids: dict[tuple[str, str, str, str, str], tuple[str, str, str]] = {}
        self._pre_cancel_tombstones: OrderedDict[tuple[str, str, str, str, str], float] = OrderedDict()

    def has_active_work(self) -> bool:
        with self._lock:
            return any(state.status in ACTIVE_STATUSES for state in self._items.values())

    def _public(self, state: _OperationState) -> dict[str, Any]:
        ended = state.finished_monotonic or time.monotonic()
        duration = max(0, ended - state.started_monotonic) if state.started_monotonic is not None else 0
        return {
            "schema": RECEIPT_SCHEMA,
            "operationKey": state.operation_key,
            "userWorkspaceKey": state.user_workspace_key,
            "workspaceKey": state.workspace_key,
            "scope": {
                "userWorkspaceKey": state.user_workspace_key,
                "workspaceKey": state.workspace_key,
                "actor": state.task_spec.scope.actor,
                "role": state.task_spec.scope.role,
            },
            "kind": state.kind,
            "status": state.status,
            "stage": state.stage,
            "progress": state.progress,
            "message": state.message,
            "queuedAt": state.queued_at,
            "startedAt": state.started_at,
            "finishedAt": state.finished_at or None,
            "queueMs": round(max(0, (state.started_monotonic or ended) - state.queued_monotonic) * 1000, 2),
            "durationMs": round(duration * 1000, 2),
            "totalMs": round(max(0, ended - state.queued_monotonic) * 1000, 2),
            "timeoutSeconds": state.timeout_seconds,
            "requestId": state.task_spec.request_id,
            "cancelRequested": state.cancel_requested,
            "cancelable": state.cancelable and state.status in ACTIVE_STATUSES,
            "lastSequence": state.last_sequence,
            "error": (
                {
                    "code": state.error_code,
                    "message": state.error_message,
                    "retryable": state.error_retryable,
                    "requiresReview": state.error_requires_review,
                    "details": dict(state.error_details),
                }
                if state.error_code or state.error_message
                else None
            ),
            "result": dict(state.result),
        }

    def _append_event_locked(
        self,
        state: _OperationState,
        event_type: str,
        *,
        level: str = "info",
        data: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        state.last_sequence += 1
        event = {
            "operationKey": state.operation_key,
            "sequence": state.last_sequence,
            "type": str(event_type),
            "level": str(level),
            "stage": state.stage,
            "progress": state.progress,
            "message": state.message,
            "data": dict(data or {}),
            "createdAt": now_text(),
        }
        state.events.append(event)
        if len(state.events) > self.max_events_per_operation:
            del state.events[: len(state.events) - self.max_events_per_operation]
        return dict(event)

    def _remove_locked(self, identity: tuple[str, str, str]) -> None:
        state = self._items.pop(identity, None)
        if state is None or not state.task_spec.request_id:
            return
        request_identity = (
            state.user_workspace_key,
            state.workspace_key,
            state.task_spec.scope.actor,
            state.task_spec.scope.role,
            state.task_spec.request_id,
        )
        if self._request_ids.get(request_identity) == identity:
            self._request_ids.pop(request_identity, None)

    def _prune_pre_cancel_tombstones_locked(self) -> None:
        now = time.monotonic()
        expired = [
            identity
            for identity, expires_at in self._pre_cancel_tombstones.items()
            if expires_at <= now
        ]
        for identity in expired:
            self._pre_cancel_tombstones.pop(identity, None)

    def _record_pre_cancel_tombstone_locked(
        self,
        identity: tuple[str, str, str, str, str],
    ) -> None:
        self._prune_pre_cancel_tombstones_locked()
        self._pre_cancel_tombstones[identity] = time.monotonic() + self.pre_cancel_ttl_seconds
        self._pre_cancel_tombstones.move_to_end(identity)
        while len(self._pre_cancel_tombstones) > self.max_pre_cancel_tombstones:
            self._pre_cancel_tombstones.popitem(last=False)

    def _consume_pre_cancel_tombstone_locked(
        self,
        identity: tuple[str, str, str, str, str],
    ) -> bool:
        self._prune_pre_cancel_tombstones_locked()
        return self._pre_cancel_tombstones.pop(identity, None) is not None

    def _prune_locked(self) -> None:
        self._prune_pre_cancel_tombstones_locked()
        cutoff = time.monotonic() - self.retention_seconds
        stale = [
            identity
            for identity, state in self._items.items()
            if state.status in TERMINAL_STATUSES
            and state.finished_monotonic is not None
            and state.finished_monotonic < cutoff
        ]
        for identity in stale:
            self._remove_locked(identity)
        while len(self._items) >= self.max_entries:
            removable = next(
                (identity for identity, state in self._items.items() if state.status in TERMINAL_STATUSES),
                None,
            )
            if removable is None:
                raise OperationConflict("当前运行中的操作过多，请等待部分操作完成后重试", retryable=True)
            self._remove_locked(removable)

    def _create_locked(self, spec: TaskSpec, *, status: str) -> "OperationContext":
        self._prune_locked()
        identity = (spec.scope.user_workspace_key, spec.scope.workspace_key, spec.operation_key)
        if identity in self._items:
            raise OperationConflict(f"operationKey 已存在：{spec.operation_key}")
        subject_identity = (
            identity[0],
            identity[1],
            spec.scope.actor,
            spec.scope.role,
            identity[2],
        )
        pre_canceled = self._consume_pre_cancel_tombstone_locked(subject_identity)
        state = _OperationState(
            operation_key=spec.operation_key,
            user_workspace_key=spec.scope.user_workspace_key,
            workspace_key=spec.scope.workspace_key,
            kind=spec.kind,
            timeout_seconds=spec.timeout_seconds,
            task_spec=spec,
            status=status,
            stage="starting" if status == STATUS_RUNNING else "queued",
            message="正在准备" if status == STATUS_RUNNING else "等待执行",
        )
        if status == STATUS_RUNNING:
            state.started_at = state.queued_at
            state.started_monotonic = state.queued_monotonic
        self._items[identity] = state
        if spec.request_id:
            self._request_ids[(
                identity[0],
                identity[1],
                spec.scope.actor,
                spec.scope.role,
                spec.request_id,
            )] = identity
        if pre_canceled:
            state.cancel_requested = True
            state.cancel_event.set()
            # A canceled queued read never began execution.
            self._finish_locked(
                state,
                STATUS_CANCELED,
                message="操作在注册前已取消",
                error=OperationCanceled("操作在注册前已取消"),
            )
        else:
            self._append_event_locked(state, "started" if status == STATUS_RUNNING else "queued")
            self._condition.notify_all()
        return OperationContext(self, identity, state.generation)

    def begin(
        self,
        operation_key: Any,
        user_workspace_key: str,
        workspace_key: str,
        kind: str,
        *,
        timeout_seconds: float,
        actor: str,
        role: str,
    ) -> "OperationContext":
        spec = TaskSpec.create(
            operation_key=operation_key,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            kind=kind,
            timeout_seconds=timeout_seconds,
            actor=actor,
            role=role,
        )
        with self._condition:
            return self._create_locked(spec, status=STATUS_RUNNING)

    def submit(self, task_spec: TaskSpec | Mapping[str, Any]) -> tuple["OperationContext", bool]:
        spec = task_spec if isinstance(task_spec, TaskSpec) else TaskSpec.from_mapping(task_spec)
        identity = (spec.scope.user_workspace_key, spec.scope.workspace_key, spec.operation_key)
        with self._condition:
            self._prune_locked()
            if spec.request_id:
                request_identity = (
                    identity[0],
                    identity[1],
                    spec.scope.actor,
                    spec.scope.role,
                    spec.request_id,
                )
                existing_identity = self._request_ids.get(request_identity)
                existing = self._items.get(existing_identity) if existing_identity else None
                if existing is not None:
                    if not same_task_idempotency_intent(existing.task_spec, spec):
                        raise OperationConflict("requestId 已用于不同幂等意图")
                    self._items.move_to_end(existing.identity)
                    return OperationContext(self, existing.identity, existing.generation), False
            if identity in self._items:
                raise OperationConflict(f"operationKey 已存在：{spec.operation_key}")
            return self._create_locked(spec, status=STATUS_QUEUED), True

    def start(self, identity: tuple[str, str, str], *, expected_generation: object | None = None) -> dict[str, Any]:
        with self._condition:
            state = self._state(identity, expected_generation)
            if state.status in TERMINAL_STATUSES or state.status in {STATUS_RUNNING, STATUS_CANCELING}:
                return self._public(state)
            if state.status != STATUS_QUEUED:
                raise OperationConflict(f"不支持从 {state.status} 启动任务")
            # A sibling can still be live when a queued batch gets the lock.
            started = time.monotonic()
            try:
                self._check_state_canceled(state, started)
            except OperationTimedOut as error:
                return self._finish_locked(state, STATUS_TIMED_OUT, message=str(error), error=error)
            state.status = STATUS_RUNNING
            state.stage = "starting"
            state.message = "正在准备"
            state.started_at = now_text()
            state.started_monotonic = started
            self._append_event_locked(state, "started")
            self._condition.notify_all()
            return self._public(state)

    def _scoped_state(
        self,
        identity: tuple[str, str, str],
        *,
        actor: str,
        role: str,
        expected_generation: object | None = None,
    ) -> _OperationState:
        normalized_scope = OperationScope(identity[0], identity[1], actor, role)
        state = self._matching_state(identity, expected_generation)
        if (
            state is None
            or state.task_spec.scope.actor != normalized_scope.actor
            or state.task_spec.scope.role != normalized_scope.role
        ):
            raise OperationNotFound(f"未找到当前主体内的操作：{identity[2]}")
        return state

    def get(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
        expected_generation: object | None = None,
    ) -> dict[str, Any]:
        identity = (str(user_workspace_key), str(workspace_key), str(operation_key))
        with self._lock:
            state = self._scoped_state(identity, actor=actor, role=role, expected_generation=expected_generation)
            self._items.move_to_end(identity)
            return self._public(state)

    def context(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> "OperationContext":
        identity = (str(user_workspace_key), str(workspace_key), str(operation_key))
        with self._lock:
            state = self._scoped_state(identity, actor=actor, role=role)
            return OperationContext(self, identity, state.generation)

    def list_events(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
        after_sequence: int = 0,
        expected_generation: object | None = None,
    ) -> list[dict[str, Any]]:
        identity = (str(user_workspace_key), str(workspace_key), str(operation_key))
        with self._lock:
            state = self._scoped_state(identity, actor=actor, role=role, expected_generation=expected_generation)
            threshold = max(0, int(after_sequence))
            return [dict(event) for event in state.events if int(event["sequence"]) > threshold]

    def wait(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
        timeout: float | None = None,
        expected_generation: object | None = None,
    ) -> dict[str, Any]:
        identity = (str(user_workspace_key), str(workspace_key), str(operation_key))
        deadline = None if timeout is None else time.monotonic() + max(0, float(timeout))
        with self._condition:
            while True:
                state = self._scoped_state(identity, actor=actor, role=role, expected_generation=expected_generation)
                if state.status in TERMINAL_STATUSES:
                    return self._public(state)
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise OperationTimedOut(
                        "等待任务完成超时",
                        details={"operationKey": operation_key, "waitTimeoutSeconds": timeout},
                    )
                self._condition.wait(timeout=remaining)

    def cancel(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
        expected_generation: object | None = None,
    ) -> dict[str, Any]:
        identity = (str(user_workspace_key), str(workspace_key), str(operation_key))
        normalized_scope = OperationScope(identity[0], identity[1], actor, role)
        subject_identity = (
            identity[0],
            identity[1],
            normalized_scope.actor,
            normalized_scope.role,
            identity[2],
        )
        connection_binding = None
        with self._condition:
            state = self._matching_state(identity, expected_generation)
            if (
                state is None
                or state.task_spec.scope.actor != normalized_scope.actor
                or state.task_spec.scope.role != normalized_scope.role
            ):
                self._record_pre_cancel_tombstone_locked(subject_identity)
                raise OperationNotFound(f"未找到当前主体内的操作：{operation_key}")
            if state.status in TERMINAL_STATUSES or not state.cancelable:
                return self._public(state)
            first_cancel = not state.cancel_requested
            if first_cancel:
                state.cancel_requested = True
                state.cancel_event.set()
                state.message = "正在取消"
                self._append_event_locked(state, "cancel-requested")
            if state.status == STATUS_QUEUED:
                receipt = self._finish_locked(
                    state,
                    STATUS_CANCELED,
                    message="操作已取消",
                    error=OperationCanceled("操作已取消"),
                )
            else:
                state.status = STATUS_CANCELING
                state.stage = "canceling"
                connection_binding = state.connection_binding
                receipt = self._public(state)
                self._condition.notify_all()
        if connection_binding is not None and first_cancel:
            connection_binding.interrupt()
        return receipt

    def _matching_state(
        self,
        identity: tuple[str, str, str],
        expected_generation: object | None,
    ) -> _OperationState | None:
        state = self._items.get(identity)
        if expected_generation is not None and (state is None or state.generation is not expected_generation):
            raise OperationNotFound(f"操作已不存在：{identity[2]}")
        return state

    def _state(self, identity: tuple[str, str, str], expected_generation: object | None) -> _OperationState:
        state = self._matching_state(identity, expected_generation)
        if state is None:
            raise OperationNotFound(f"操作已不存在：{identity[2]}")
        return state

    @staticmethod
    def _check_state_canceled(state: _OperationState, now: float | None = None) -> None:
        if state.cancel_event.is_set():
            raise OperationCanceled("操作已取消")
        elapsed = (time.monotonic() if now is None else now) - state.queued_monotonic
        if state.timeout_seconds > 0 and elapsed >= state.timeout_seconds:
            raise OperationTimedOut("操作超时，已停止执行")

    def check_canceled(self, identity: tuple[str, str, str], *, expected_generation: object) -> None:
        with self._lock:
            self._check_state_canceled(self._state(identity, expected_generation))

    def update(
        self,
        identity: tuple[str, str, str],
        *,
        stage: str | None = None,
        progress: int | None = None,
        message: str | None = None,
        cancelable: bool | None = None,
        data: Mapping[str, Any] | None = None,
        expected_generation: object | None = None,
    ) -> dict[str, Any]:
        with self._condition:
            state = self._state(identity, expected_generation)
            settled = state.status in TERMINAL_STATUSES
            # Disabling cancellation on an already settled operation remains a no-op.
            if not settled or cancelable is not False:
                self._check_state_canceled(state)
            if settled:
                return self._public(state)
            if stage is not None:
                state.stage = str(stage)
            if progress is not None:
                state.progress = max(0, min(100, int(progress)))
            if message is not None:
                state.message = str(message)
            if cancelable is not None:
                state.cancelable = bool(cancelable)
            if stage is not None or progress is not None or message is not None or data:
                self._append_event_locked(state, "progress", data=data)
            self._condition.notify_all()
            return self._public(state)

    def attach_connection(
        self, identity: tuple[str, str, str], connection: Any, *, expected_generation: object,
    ) -> _OperationConnectionBinding:
        binding = _OperationConnectionBinding(connection)
        with self._lock:
            state = self._state(identity, expected_generation)
            state.connection_binding = binding
            canceled = state.cancel_requested
        if canceled:
            binding.interrupt()
        return binding

    def detach_connection(self, identity: tuple[str, str, str], binding: _OperationConnectionBinding) -> None:
        binding.detach()
        with self._lock:
            state = self._items.get(identity)
            if state is not None and state.connection_binding is binding:
                state.connection_binding = None

    def _finish_locked(
        self,
        state: _OperationState,
        status: str,
        *,
        message: str,
        result: Mapping[str, Any] | None = None,
        error: OperationError | Exception | None = None,
    ) -> dict[str, Any]:
        if state.status in TERMINAL_STATUSES:
            return self._public(state)
        state.status = status
        state.stage = "completed" if status == STATUS_SUCCEEDED else status
        state.progress = 100 if status == STATUS_SUCCEEDED else state.progress
        state.message = str(message)
        state.cancelable = False
        state.finished_at = now_text()
        state.finished_monotonic = time.monotonic()
        state.connection_binding = None
        state.result = dict(result or {})
        if error is not None:
            state.error_code = str(getattr(error, "code", "OPERATION_FAILED"))
            state.error_message = str(error)
            state.error_retryable = bool(getattr(error, "retryable", False))
            state.error_requires_review = bool(getattr(error, "requires_review", False))
            state.error_details = dict(getattr(error, "details", {}) or {})
        event_level = "info" if status in {STATUS_SUCCEEDED, STATUS_CANCELED} else "error"
        self._append_event_locked(state, status, level=event_level)
        self._condition.notify_all()
        return self._public(state)

    def finish(
        self,
        identity: tuple[str, str, str],
        status: str,
        *,
        message: str,
        result: Mapping[str, Any] | None = None,
        error: OperationError | Exception | None = None,
        expected_generation: object | None = None,
    ) -> dict[str, Any]:
        if status not in TERMINAL_STATUSES:
            raise ValueError(f"不支持的操作终态：{status}")
        with self._condition:
            state = self._state(identity, expected_generation)
            if status == STATUS_SUCCEEDED:
                self._items.move_to_end(identity)
                if state.cancelable:
                    self._check_state_canceled(state)
            return self._finish_locked(state, status, message=message, result=result, error=error)

    def task_spec(self, identity: tuple[str, str, str], *, expected_generation: object | None = None) -> TaskSpec:
        with self._lock:
            return self._state(identity, expected_generation).task_spec

    def clear(self) -> None:
        with self._condition:
            states = list(self._items.values())
            self._items.clear()
            self._request_ids.clear()
            self._pre_cancel_tombstones.clear()
            self._condition.notify_all()
        for state in states:
            state.cancel_event.set()
            if state.connection_binding is not None:
                state.connection_binding.interrupt()


@dataclass(frozen=True)
class OperationContext:
    registry: OperationRegistry
    identity: tuple[str, str, str]
    _generation: object = field(repr=False)

    @property
    def operation_key(self) -> str:
        return self.identity[2]

    @property
    def subject(self) -> tuple[str, str]:
        scope = self.task_spec.scope
        return scope.actor, scope.role

    @property
    def task_spec(self) -> TaskSpec:
        return self.registry.task_spec(self.identity, expected_generation=self._generation)

    def public(self) -> dict[str, Any]:
        actor, role = self.subject
        return self.registry.get(*self.identity, actor=actor, role=role, expected_generation=self._generation)

    def events(self, after_sequence: int = 0) -> list[dict[str, Any]]:
        actor, role = self.subject
        return self.registry.list_events(
            *self.identity,
            actor=actor,
            role=role,
            after_sequence=after_sequence,
            expected_generation=self._generation,
        )

    def start(self) -> dict[str, Any]:
        return self.registry.start(self.identity, expected_generation=self._generation)

    def wait(self, timeout: float | None = None) -> dict[str, Any]:
        actor, role = self.subject
        return self.registry.wait(
            *self.identity, actor=actor, role=role, timeout=timeout, expected_generation=self._generation,
        )

    def cancel(self) -> dict[str, Any]:
        actor, role = self.subject
        return self.registry.cancel(*self.identity, actor=actor, role=role, expected_generation=self._generation)

    def check_canceled(self) -> None:
        self.registry.check_canceled(self.identity, expected_generation=self._generation)

    def progress(
        self,
        stage: str,
        progress: int | None,
        message: str,
        data: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.registry.update(
            self.identity,
            stage=stage,
            progress=progress,
            message=message,
            data=data,
            expected_generation=self._generation,
        )

    def set_cancelable(
        self,
        cancelable: bool,
        *,
        stage: str | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        return self.registry.update(
            self.identity,
            cancelable=cancelable,
            stage=stage,
            message=message,
            expected_generation=self._generation,
        )

    @contextmanager
    def database_connection(self, connection: Any) -> Iterator[None]:
        if getattr(connection, "engine", "") != "duckdb" or not callable(
            getattr(connection, "interrupt", None)
        ):
            raise OperationValidationError("操作取消连接必须是可中断的 DuckDB 工作区连接")
        self.check_canceled()
        binding = self.registry.attach_connection(self.identity, connection, expected_generation=self._generation)
        try:
            # Close the small race between the pre-attach cancellation check and
            # publishing the DuckDB connection that registry.cancel() interrupts.
            self.check_canceled()
            yield
        except Exception:
            self.check_canceled()
            raise
        finally:
            self.registry.detach_connection(self.identity, binding)

    def succeed(self, result: Mapping[str, Any] | None = None, message: str = "操作完成") -> dict[str, Any]:
        return self.registry.finish(
            self.identity, STATUS_SUCCEEDED, message=message, result=result,
            expected_generation=self._generation,
        )

    def fail(self, error: Exception, result: Mapping[str, Any] | None = None) -> dict[str, Any]:
        message = str(error)
        if isinstance(error, OperationTimedOut):
            status = STATUS_TIMED_OUT
        elif isinstance(error, OperationCanceled):
            status = STATUS_CANCELED
        else:
            status = STATUS_FAILED
            message = message or "操作失败"
        return self.registry.finish(
            self.identity,
            status,
            message=message,
            result=result,
            error=error,
            expected_generation=self._generation,
        )


class OperationStore(Protocol):
    def submit(self, task_spec: TaskSpec | Mapping[str, Any]) -> tuple[Any, bool]: ...

    def context(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> Any: ...


MemoryOperationStore = OperationRegistry


@dataclass(frozen=True)
class TaskHandlerDefinition:
    kind: str
    execute: Callable[[Any, Mapping[str, Any]], Mapping[str, Any] | None] | None = None
    allowed_backends: frozenset[str] = frozenset({"inline"})
    writes: bool = False
    required_role: str = ""

    def __post_init__(self) -> None:
        kind = _required_text(self.kind, "handler kind")
        if not KIND_PATTERN.fullmatch(kind):
            raise OperationValidationError("handler kind 无效")
        allowed = frozenset(str(item) for item in self.allowed_backends)
        if not allowed or not allowed.issubset(BACKEND_POLICIES):
            raise OperationValidationError("Handler 的 allowed_backends 无效")
        if "process" not in allowed and self.execute is None:
            raise OperationValidationError("非进程 Handler 必须提供 execute")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "allowed_backends", allowed)


class TaskHandlerRegistry:
    def __init__(self, handlers: Iterator[TaskHandlerDefinition] | None = None) -> None:
        self._handlers: dict[str, TaskHandlerDefinition] = {}
        for handler in handlers or ():
            self.register(handler)

    def register(self, handler: TaskHandlerDefinition) -> None:
        if handler.kind in self._handlers:
            raise OperationConflict(f"任务 Handler 已注册：{handler.kind}")
        self._handlers[handler.kind] = handler

    def get(self, kind: str) -> TaskHandlerDefinition:
        handler = self._handlers.get(str(kind))
        if handler is None:
            raise OperationValidationError(f"未注册的任务类型：{kind}")
        return handler

    def contains(self, kind: str) -> bool:
        return str(kind) in self._handlers


def _matches_active_context(owner: Any, requested: Any) -> bool:
    if isinstance(owner, OperationContext) or isinstance(requested, OperationContext):
        return owner == requested
    return True


class ExecutionBackend(Protocol):
    policy: str

    def submit(self, context: Any, handler: TaskHandlerDefinition) -> None: ...

    def cancel(self, context: Any) -> None: ...

    def shutdown(self, wait: bool = True) -> None: ...


def _normalize_handler_result(result: Mapping[str, Any] | None) -> dict[str, Any]:
    if result is None:
        return {}
    if not isinstance(result, Mapping):
        raise OperationValidationError("任务 Handler 必须返回对象")
    normalized = dict(result)
    encoded = json.dumps(normalized, ensure_ascii=False, default=str).encode("utf-8")
    if len(encoded) > MAX_OPERATION_RESULT_BYTES:
        raise OperationValidationError("任务结果过大，请返回受控资产引用和摘要")
    return normalized


def _execute_local_handler(
    context: Any,
    handler: TaskHandlerDefinition,
    context_digest_provider: ContextDigestProvider | None = None,
) -> None:
    try:
        _validate_task_context_digest(context.task_spec, context_digest_provider)
        started = context.start()
        if started.get("status") in TERMINAL_STATUSES:
            return
        context.check_canceled()
        if handler.execute is None:
            raise OperationValidationError(f"任务 {handler.kind} 没有本地执行函数")
        result = _normalize_handler_result(handler.execute(context, context.task_spec.payload))
        context.check_canceled()
        context.succeed(result)
    except Exception as error:
        context.fail(error)


class InlineBackend:
    policy = "inline"

    def __init__(self, context_digest_provider: ContextDigestProvider | None = None) -> None:
        self.context_digest_provider = context_digest_provider

    def submit(self, context: Any, handler: TaskHandlerDefinition) -> None:
        _execute_local_handler(context, handler, self.context_digest_provider)

    def cancel(self, context: Any) -> None:
        return None

    def shutdown(self, wait: bool = True) -> None:
        return None


@dataclass
class _ThreadSubmission:
    context: Any
    timer: threading.Timer
    future: Future[Any] | None = None
    cancel_requested: bool = False


class ThreadBackend:
    policy = "thread"

    def __init__(
        self,
        max_workers: int = 2,
        trusted_context: Mapping[str, Any] | None = None,
        context_digest_provider: ContextDigestProvider | None = None,
        task_validator: Callable[[TaskSpec], None] | None = None,
    ) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="abcd-operation")
        self.trusted_context = dict(trusted_context or {})
        self.context_digest_provider = context_digest_provider
        self.task_validator = task_validator
        self._lock = threading.RLock()
        self._active: dict[tuple[str, str, str], _ThreadSubmission] = {}
        self._closed = False

    def submit(self, context: Any, handler: TaskHandlerDefinition) -> None:
        identity = tuple(context.identity)
        with self._lock:
            if self._closed:
                raise OperationConflict("Thread Backend 已关闭，不能提交新任务")
            if identity in self._active:
                raise OperationConflict(f"任务已在执行：{identity[2]}")
            if self.task_validator is not None:
                self.task_validator(context.task_spec)
            timeout_error = OperationTimedOut(
                "任务超时，线程执行已隔离为失败终态",
                details={
                    "backend": "thread",
                    "cooperativeStopRequested": True,
                    "executionMayStillBeRunning": True,
                },
            )

            def mark_timed_out() -> None:
                with self._lock:
                    if self._active.get(identity) is not submission:
                        return
                try:
                    context.fail(timeout_error)
                except Exception:
                    return
                future = submission.future
                if future is not None:
                    future.cancel()

            timeout_timer = threading.Timer(
                max(0.001, float(context.task_spec.timeout_seconds)),
                mark_timed_out,
            )
            timeout_timer.daemon = True
            submission = _ThreadSubmission(context, timeout_timer)
            self._active[identity] = submission

        trusted_context = self.trusted_context

        class TrustedThreadContext:
            def __init__(self, wrapped: Any) -> None:
                self._wrapped = wrapped
                self.trusted_context = trusted_context

            def __getattr__(self, name: str) -> Any:
                return getattr(self._wrapped, name)

        def execute() -> None:
            try:
                if self.task_validator is not None:
                    self.task_validator(context.task_spec)
                _execute_local_handler(TrustedThreadContext(context), handler, self.context_digest_provider)
            except Exception as error:
                context.fail(error)

        def retire(_future: Future[Any]) -> None:
            timeout_timer.cancel()
            with self._lock:
                if self._active.get(identity) is submission:
                    self._active.pop(identity, None)

        try:
            future = self._executor.submit(execute)
        except Exception:
            with self._lock:
                self._active.pop(identity, None)
            raise
        with self._lock:
            submission.future = future
            cancel_requested = submission.cancel_requested
        future.add_done_callback(retire)
        if not cancel_requested or not future.cancel():
            timeout_timer.start()

    def cancel(self, context: Any) -> None:
        identity = tuple(context.identity)
        with self._lock:
            active = self._active.get(identity)
        if active is None or not _matches_active_context(active.context, context):
            return
        try:
            context.fail(OperationCanceled("操作已取消；线程执行已隔离为取消终态"))
        except Exception:
            pass
        with self._lock:
            active.cancel_requested = True
            future = active.future
        if future is not None:
            future.cancel()

    def has_active_work(self) -> bool:
        with self._lock:
            return bool(self._active)

    def is_active(self, identity: tuple[str, str, str]) -> bool:
        with self._lock:
            return tuple(identity) in self._active

    def shutdown(self, wait: bool = True) -> None:
        with self._lock:
            self._closed = True
            active = list(self._active.values())
        for submission in active:
            submission.timer.cancel()
            try:
                submission.context.cancel()
            except Exception:
                pass
            future = submission.future
            if future is not None:
                future.cancel()
        self._executor.shutdown(wait=wait, cancel_futures=True)


class ProcessBackend:
    policy = "process"

    def __init__(
        self,
        *,
        max_workers: int = 2,
        worker_path: Path | str | None = None,
        terminate_grace_seconds: float = 1.0,
        max_output_bytes: int = MAX_WORKER_OUTPUT_BYTES,
        trusted_context: Mapping[str, Any] | None = None,
        context_digest_provider: ContextDigestProvider | None = None,
        task_validator: Callable[[TaskSpec], None] | None = None,
    ) -> None:
        self.worker_path = Path(worker_path or Path(__file__).with_name("operation_worker.py")).resolve()
        self.terminate_grace_seconds = max(0.1, float(terminate_grace_seconds))
        self.max_output_bytes = max(1024 * 1024, int(max_output_bytes))
        self.trusted_context = dict(trusted_context or {})
        self.context_digest_provider = context_digest_provider
        self.task_validator = task_validator
        try:
            trusted_context_bytes = json.dumps(
                self.trusted_context,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError) as error:
            raise OperationValidationError("Process Backend 的 trustedContext 必须可序列化") from error
        if len(trusted_context_bytes) > 256 * 1024:
            raise OperationValidationError("Process Backend 的 trustedContext 超过输入上限")
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="abcd-process-control")
        self._lock = threading.RLock()
        self._active: dict[tuple[str, str, str], tuple[Any, subprocess.Popen[bytes]]] = {}
        self._futures: dict[Future[Any], Any] = {}
        self._closed = False

    def _forget_future(self, future: Future[Any]) -> None:
        with self._lock:
            self._futures.pop(future, None)

    def _terminate(self, process: subprocess.Popen[bytes]) -> None:
        if process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=self.terminate_grace_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=self.terminate_grace_seconds)
        except OSError:
            pass

    @staticmethod
    def _read_stream(
        stream: Any,
        channel: str,
        messages: queue.Queue[tuple[str, bytes]],
        byte_limit: int,
    ) -> None:
        total = 0
        try:
            while True:
                # Read one extra byte to distinguish overflow from EOF at the limit.
                line = stream.readline(byte_limit - total + 1)
                if not line:
                    break
                total += len(line)
                if total > byte_limit:
                    messages.put(("overflow", channel.encode("ascii")))
                    break
                messages.put((channel, line))
        finally:
            try:
                stream.close()
            except OSError:
                pass
            messages.put((f"{channel}-closed", b""))

    def submit(self, context: Any, handler: TaskHandlerDefinition) -> None:
        identity = tuple(context.identity)
        with self._lock:
            if self._closed:
                raise OperationConflict("Process Backend 已关闭，不能提交新任务")
            if identity in self._active:
                raise OperationConflict(f"任务已在执行：{identity[2]}")
            if self.task_validator is not None:
                self.task_validator(context.task_spec)
            future = self._executor.submit(self._run, context, handler)
            self._futures[future] = context
            future.add_done_callback(self._forget_future)

    def _run(self, context: Any, handler: TaskHandlerDefinition) -> None:
        identity = tuple(context.identity)
        process: subprocess.Popen[bytes] | None = None
        parent_pipes = []
        messages: queue.Queue[tuple[str, bytes]] = queue.Queue()
        stderr_parts: list[str] = []
        final_result: dict[str, Any] | None = None
        final_error: Exception | None = None
        stdout_closed = False
        stderr_closed = False
        try:
            with self._lock:
                closed_before_start = self._closed
            if closed_before_start:
                context.cancel()
                return
            task_spec = context.task_spec
            _validate_task_context_digest(task_spec, self.context_digest_provider)
            started = context.start()
            if started.get("status") in TERMINAL_STATUSES:
                return
            context.check_canceled()
            if not self.worker_path.is_file():
                raise OperationValidationError(f"受控 Worker 不存在：{self.worker_path.name}")
            worker_envelope = {
                "schema": WORKER_ENVELOPE_SCHEMA,
                "task": task_spec.to_dict(),
                "trustedContext": self.trusted_context,
            }
            payload = json.dumps(worker_envelope, ensure_ascii=False).encode("utf-8")
            if len(payload) > MAX_WORKER_INPUT_BYTES:
                raise OperationValidationError("TaskSpec 超过 Worker 输入上限")
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            process = subprocess.Popen(
                [sys.executable, str(self.worker_path)],
                cwd=str(self.worker_path.parent),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
            parent_pipes = [process.stdin, process.stdout, process.stderr]
            with self._lock:
                closed_after_start = self._closed
                if not closed_after_start:
                    self._active[identity] = (context, process)
            if closed_after_start:
                context.cancel()
                raise OperationCanceled("操作已取消")
            stdout_thread = threading.Thread(
                target=self._read_stream,
                args=(process.stdout, "stdout", messages, self.max_output_bytes),
                daemon=True,
            )
            stderr_thread = threading.Thread(
                target=self._read_stream,
                args=(process.stderr, "stderr", messages, self.max_output_bytes),
                daemon=True,
            )
            stdout_thread.start()
            parent_pipes.remove(process.stdout)
            stderr_thread.start()
            parent_pipes.remove(process.stderr)
            if process.stdin is None:
                raise OperationError("无法写入受控 Worker")
            if self.task_validator is not None:
                self.task_validator(context.task_spec)
            # Cancellation can be accepted while the child is starting and not yet registered.
            context.check_canceled()
            try:
                process.stdin.write(payload)
                process.stdin.close()
            except OSError:
                # An accepted cancellation can close the child's input during the write.
                context.check_canceled()
                raise

            while True:
                try:
                    context.check_canceled()
                except (OperationCanceled, OperationTimedOut) as error:
                    final_error = error
                    self._terminate(process)
                try:
                    channel, raw = messages.get(timeout=0.03)
                except queue.Empty:
                    channel, raw = "", b""
                if channel == "overflow":
                    final_error = OperationError(
                        "Worker 输出超过限制",
                        retryable=False,
                        requires_review=handler.writes,
                        details={"channel": raw.decode("ascii", errors="replace")},
                    )
                    final_error.code = "WORKER_OUTPUT_TOO_LARGE"
                    self._terminate(process)
                elif channel == "stderr":
                    stderr_parts.append(raw.decode("utf-8", errors="replace"))
                elif channel == "stdout":
                    try:
                        message = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as error:
                        final_error = OperationError("Worker 返回了无效协议", details={"reason": str(error)})
                        final_error.code = "WORKER_PROTOCOL_INVALID"
                        self._terminate(process)
                    else:
                        message_type = str(message.get("type") or "")
                        if message_type == "progress":
                            context.progress(
                                str(message.get("stage") or "running"),
                                message.get("progress"),
                                str(message.get("message") or "正在处理"),
                                message.get("data") if isinstance(message.get("data"), Mapping) else {},
                            )
                        elif message_type == "result":
                            final_result = _normalize_handler_result(message.get("result") or {})
                        elif message_type == "error":
                            remote = message.get("error") if isinstance(message.get("error"), Mapping) else {}
                            remote_code = str(remote.get("code") or "WORKER_EXECUTION_FAILED")
                            remote_kwargs = {
                                "retryable": bool(remote.get("retryable")),
                                "requires_review": bool(remote.get("requiresReview")) or handler.writes,
                                "details": remote.get("details") if isinstance(remote.get("details"), Mapping) else {},
                            }
                            if remote_code == OperationTimedOut.code:
                                remote_error = OperationTimedOut(
                                    str(remote.get("message") or "Worker 执行超时"),
                                    **remote_kwargs,
                                )
                            else:
                                remote_error = OperationError(
                                    str(remote.get("message") or "Worker 执行失败"),
                                    **remote_kwargs,
                                )
                                remote_error.code = remote_code
                            final_error = remote_error
                elif channel == "stdout-closed":
                    stdout_closed = True
                elif channel == "stderr-closed":
                    stderr_closed = True

                if process.poll() is not None and stdout_closed and stderr_closed:
                    break
                if final_error is not None and process.poll() is not None:
                    stdout_thread.join(timeout=0.2)
                    stderr_thread.join(timeout=0.2)
                    stdout_closed = stdout_closed or not stdout_thread.is_alive()
                    stderr_closed = stderr_closed or not stderr_thread.is_alive()
                    if stdout_closed and stderr_closed:
                        break

            if final_error is None and final_result is None:
                final_error = OperationError(
                    "Worker 未返回任务结果",
                    retryable=True,
                    requires_review=handler.writes,
                    details={
                        "exitCode": process.returncode,
                        "stderr": "".join(stderr_parts)[-2000:],
                    },
                )
                final_error.code = "WORKER_RESULT_MISSING"
        except Exception as error:
            final_error = error
            if process is not None:
                self._terminate(process)
        finally:
            for pipe in parent_pipes:
                if pipe is not None and not pipe.closed:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            with self._lock:
                active = self._active.get(identity)
                if active is not None and active[1] is process:
                    self._active.pop(identity)

        if final_error is None:
            try:
                context.succeed(final_result or {})
            except (OperationCanceled, OperationTimedOut) as error:
                final_error = error
        if final_error is not None:
            if isinstance(final_error, OperationTimedOut) and handler.writes:
                final_error = OperationTimedOut(
                    str(final_error),
                    retryable=final_error.retryable,
                    requires_review=True,
                    details=getattr(final_error, "details", {}),
                )
            context.fail(final_error)

    def cancel(self, context: Any) -> None:
        identity = tuple(context.identity)
        with self._lock:
            active = self._active.get(identity)
        if active is not None and _matches_active_context(active[0], context):
            self._terminate(active[1])

    def is_active(self, identity: tuple[str, str, str]) -> bool:
        with self._lock:
            return tuple(identity) in self._active

    def shutdown(self, wait: bool = True) -> None:
        with self._lock:
            self._closed = True
            processes = [process for _, process in self._active.values()]
            futures = list(self._futures.items())
        for future, context in futures:
            try:
                context.cancel()
            except Exception:
                pass
            future.cancel()
        for process in processes:
            self._terminate(process)
        self._executor.shutdown(wait=wait, cancel_futures=True)


class OperationScheduler:
    """Lifecycle facade shared by adapters; execution backends are attached separately."""

    def __init__(
        self,
        *,
        memory_store: OperationStore | None = None,
        durable_store: OperationStore | None = None,
        handler_registry: TaskHandlerRegistry | None = None,
        backends: Mapping[str, ExecutionBackend] | None = None,
    ) -> None:
        self.memory_store = memory_store or OperationRegistry()
        self.durable_store = durable_store
        self.handler_registry = handler_registry or TaskHandlerRegistry()
        self.backends = dict(backends or {})
        self._state_lock = threading.RLock()
        self._accepting_submissions = True

    def _store_for_spec(self, task_spec: TaskSpec) -> OperationStore:
        if task_spec.persistence_policy == "memory":
            return self.memory_store
        if self.durable_store is None:
            raise OperationValidationError("当前运行时未配置 durable Store")
        return self.durable_store

    def _contexts(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> Iterator[Any]:
        stores = [self.memory_store]
        if self.durable_store is not None and self.durable_store is not self.memory_store:
            stores.append(self.durable_store)
        for store in stores:
            try:
                yield store.context(
                    user_workspace_key,
                    workspace_key,
                    operation_key,
                    actor=actor,
                    role=role,
                )
            except OperationNotFound:
                continue

    def _context(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> Any:
        context = next(
            self._contexts(
                user_workspace_key,
                workspace_key,
                operation_key,
                actor=actor,
                role=role,
            ),
            None,
        )
        if context is None:
            raise OperationNotFound(f"未找到当前工作区内的操作：{operation_key}")
        return context

    def submit(
        self,
        task_spec: TaskSpec | Mapping[str, Any],
        *,
        dispatch: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        with self._state_lock:
            if not self._accepting_submissions:
                raise OperationConflict("运行时正在关闭，不能提交新任务")
            spec = task_spec if isinstance(task_spec, TaskSpec) else TaskSpec.from_mapping(task_spec)
            context, created = self._store_for_spec(spec).submit(spec)
            if created and dispatch:
                try:
                    # Keep the exact context created by the selected store. Looking up
                    # the key again could select a different store's namesake.
                    self._dispatch_context(context)
                except Exception as error:
                    context.fail(error)
            return context.public(), created

    def _dispatch_context(self, context: Any) -> None:
        task_spec = context.task_spec
        handler = self.handler_registry.get(task_spec.kind)
        if task_spec.backend_policy not in handler.allowed_backends:
            raise OperationValidationError(
                f"任务 {task_spec.kind} 不允许使用 {task_spec.backend_policy} Backend"
            )
        backend = self.backends.get(task_spec.backend_policy)
        if backend is None:
            raise OperationValidationError(f"当前运行时未配置 {task_spec.backend_policy} Backend")
        backend.submit(context, handler)

    def dispatch(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> dict[str, Any]:
        with self._state_lock:
            if not self._accepting_submissions:
                raise OperationConflict("运行时正在关闭，不能分派新任务")
            context = self._context(
                user_workspace_key,
                workspace_key,
                operation_key,
                actor=actor,
                role=role,
            )
            self._dispatch_context(context)
            return context.public()

    def context(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> Any:
        return self._context(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor=actor,
            role=role,
        )

    def get(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> dict[str, Any]:
        return self.context(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor=actor,
            role=role,
        ).public()

    def start(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
    ) -> dict[str, Any]:
        return self.context(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor=actor,
            role=role,
        ).start()

    def _cancel_context(self, context: Any) -> dict[str, Any]:
        return context.cancel()

    def cancel(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
        peer_schedulers: tuple[OperationScheduler, ...] = (),
    ) -> dict[str, Any]:
        """Cancel once, then notify the schedulers using the same operation store."""
        context = self.context(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor=actor,
            role=role,
        )
        receipt = self._cancel_context(context)
        try:
            policy = context.task_spec.backend_policy
        except (OperationNotFound, OperationValidationError):
            return receipt
        notified: set[int] = set()
        for scheduler in (self, *peer_schedulers):
            backend = scheduler.backends.get(policy)
            if backend is not None and id(backend) not in notified:
                backend.cancel(context)
                notified.add(id(backend))
        return receipt

    def wait(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        return self.context(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor=actor,
            role=role,
        ).wait(timeout=timeout)

    def events(
        self,
        user_workspace_key: str,
        workspace_key: str,
        operation_key: str,
        *,
        actor: str,
        role: str,
        after_sequence: int = 0,
    ) -> list[dict[str, Any]]:
        return self.context(
            user_workspace_key,
            workspace_key,
            operation_key,
            actor=actor,
            role=role,
        ).events(after_sequence)

    def recover(self) -> list[dict[str, Any]]:
        if self.durable_store is None or not hasattr(self.durable_store, "recover"):
            return []
        return list(self.durable_store.recover())

    def prune(self) -> int:
        if self.durable_store is None or not hasattr(self.durable_store, "prune"):
            return 0
        return int(self.durable_store.prune())

    def shutdown(self, wait: bool = True) -> None:
        with self._state_lock:
            self._accepting_submissions = False
        seen: set[int] = set()
        failures: list[Exception] = []
        for backend in self.backends.values():
            if id(backend) in seen:
                continue
            seen.add(id(backend))
            try:
                backend.shutdown(wait=wait)
            except Exception as error:
                failures.append(error)
        if failures:
            messages = "; ".join(str(error) for error in failures)
            raise RuntimeError(f"运行时关闭不完整：{messages}") from failures[0]


OPERATION_REGISTRY = OperationRegistry()

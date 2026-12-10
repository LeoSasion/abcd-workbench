from __future__ import annotations

import json
import sys
import time
from typing import Any, Mapping

from operation_handlers import get_worker_handler
from operation_runtime import (
    MAX_OPERATION_RESULT_BYTES,
    MAX_WORKER_INPUT_BYTES,
    OperationError,
    OperationTimedOut,
    OperationValidationError,
    TaskSpec,
    WORKER_ENVELOPE_SCHEMA,
)


def emit(message: Mapping[str, Any]) -> None:
    encoded = json.dumps(dict(message), ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    if len(encoded) > MAX_OPERATION_RESULT_BYTES:
        raise OperationValidationError("Worker 协议消息过大")
    sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


class WorkerContext:
    def __init__(self, task_spec: TaskSpec, trusted_context: Mapping[str, Any] | None = None) -> None:
        self.task_spec = task_spec
        self.trusted_context = dict(trusted_context or {})
        self.started_monotonic = time.monotonic()

    def check_canceled(self) -> None:
        if time.monotonic() - self.started_monotonic >= self.task_spec.timeout_seconds:
            raise OperationTimedOut("任务超时，Worker 已停止执行")

    def progress(
        self,
        stage: str,
        progress: int | None,
        message: str,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        self.check_canceled()
        emit({
            "type": "progress",
            "stage": str(stage),
            "progress": None if progress is None else max(0, min(100, int(progress))),
            "message": str(message),
            "data": dict(data or {}),
        })


def read_worker_input() -> tuple[TaskSpec, dict[str, Any]]:
    raw = sys.stdin.buffer.read(MAX_WORKER_INPUT_BYTES + 1)
    if len(raw) > MAX_WORKER_INPUT_BYTES:
        raise OperationValidationError("TaskSpec 超过 Worker 输入上限")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OperationValidationError("Worker 收到无效 TaskSpec JSON") from error
    if not isinstance(payload, Mapping):
        raise OperationValidationError("Worker 输入必须是对象")
    if payload.get("schema") == WORKER_ENVELOPE_SCHEMA:
        task_payload = payload.get("task")
        trusted_context = payload.get("trustedContext") or {}
        if not isinstance(task_payload, Mapping):
            raise OperationValidationError("Worker Envelope 缺少 TaskSpec")
        if not isinstance(trusted_context, Mapping):
            raise OperationValidationError("Worker Envelope 的 trustedContext 必须是对象")
    else:
        task_payload = payload
        trusted_context = {}
    task_spec = TaskSpec.from_mapping(task_payload)
    if task_spec.backend_policy != "process":
        raise OperationValidationError("operation_worker 只接受 process Backend 任务")
    return task_spec, dict(trusted_context)


def main() -> int:
    try:
        task_spec, trusted_context = read_worker_input()
        handler = get_worker_handler(task_spec.kind)
        context = WorkerContext(task_spec, trusted_context)
        result = handler(context, task_spec.payload) or {}
        if not isinstance(result, Mapping):
            raise OperationValidationError("Worker Handler 必须返回对象")
        emit({"type": "result", "result": dict(result)})
        return 0
    except Exception as error:
        operation_error = error if isinstance(error, OperationError) else OperationError(
            str(error) or "Worker 执行失败",
            retryable=True,
        )
        emit({
            "type": "error",
            "error": {
                "code": str(getattr(operation_error, "code", "WORKER_EXECUTION_FAILED")),
                "message": str(operation_error),
                "retryable": bool(getattr(operation_error, "retryable", False)),
                "requiresReview": bool(getattr(operation_error, "requires_review", False)),
                "details": dict(getattr(operation_error, "details", {}) or {}),
            },
        })
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

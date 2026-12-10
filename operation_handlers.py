from __future__ import annotations

import time
from typing import Any, Callable, Mapping, Protocol

from operation_runtime import (
    OperationValidationError,
    TaskHandlerDefinition,
    TaskHandlerRegistry,
)
from web_agent.operation_handlers import (
    WEB_AGENT_WORKER_HANDLERS,
    web_agent_handler_definitions,
)


class WorkerHandlerContext(Protocol):
    trusted_context: Mapping[str, Any]

    def check_canceled(self) -> None: ...

    def progress(
        self,
        stage: str,
        progress: int | None,
        message: str,
        data: Mapping[str, Any] | None = None,
    ) -> None: ...


WorkerHandler = Callable[[WorkerHandlerContext, Mapping[str, Any]], Mapping[str, Any] | None]

def operation_echo(context: WorkerHandlerContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
    context.check_canceled()
    context.progress("worker", 50, "受控 Worker 正在处理")
    return {"echo": dict(payload)}


def operation_wait(context: WorkerHandlerContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        seconds = max(0, min(float(payload.get("seconds") or 0), 30))
    except (TypeError, ValueError) as error:
        raise OperationValidationError("seconds 必须是数字") from error
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        context.check_canceled()
        elapsed = time.monotonic() - started
        progress = int(min(95, (elapsed / max(seconds, 0.001)) * 100))
        context.progress("worker-wait", progress, "受控 Worker 正在等待")
        time.sleep(0.03)
    context.check_canceled()
    return {"waitedSeconds": round(seconds, 3)}


def operation_fail(context: WorkerHandlerContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
    context.check_canceled()
    raise OperationValidationError(str(payload.get("message") or "受控 Worker 按要求失败"))


WORKER_HANDLERS: dict[str, WorkerHandler] = {
    "operation-echo": operation_echo,
    "operation-wait": operation_wait,
    "operation-fail": operation_fail,
    **WEB_AGENT_WORKER_HANDLERS,
}


def build_operation_handler_registry() -> TaskHandlerRegistry:
    return TaskHandlerRegistry(iter([
        TaskHandlerDefinition(kind="operation-echo", allowed_backends=frozenset({"process"})),
        TaskHandlerDefinition(kind="operation-wait", allowed_backends=frozenset({"process"})),
        TaskHandlerDefinition(kind="operation-fail", allowed_backends=frozenset({"process"})),
        *web_agent_handler_definitions(),
    ]))


def get_worker_handler(kind: str) -> WorkerHandler:
    handler = WORKER_HANDLERS.get(str(kind))
    if handler is None:
        raise OperationValidationError(f"Worker 未注册任务类型：{kind}")
    return handler

"""Request-local admission for cancellable HTTP reads. No database work while waiting."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from threading import Condition, local
from typing import Callable, Iterator

from operation_runtime import (
    OperationConflict, OperationContext, OperationError, OperationNotFound, OperationRegistry, TaskSpec,
)


class UserWorkspaceGate:
    """Keep writes exclusive. Only separately locked sandbox reads may share a user."""

    def __init__(self) -> None:
        self.condition = Condition()
        self.owner = local()
        self.readers = self.waiting_writers = 0
        self.writing = False

    @contextmanager
    def hold(self, *, shared: bool = False, check_wait: Callable[[], None] | None = None) -> Iterator[None]:
        # Existing lifecycle owners re-enter around metadata and publication.
        if hasattr(self.owner, "shared"):
            if self.owner.shared and not shared:
                raise RuntimeError("只读请求不能升级为用户工作区写入")
            yield
            return
        with self.condition:
            if not shared:
                self.waiting_writers += 1
            try:
                while self.writing or (self.waiting_writers if shared else self.readers):
                    if check_wait:
                        check_wait()
                    self.condition.wait(0.05 if check_wait else None)
                if check_wait:
                    check_wait()
                if shared:
                    self.readers += 1
                else:
                    self.writing = True
                self.owner.shared = shared
            finally:
                if not shared:
                    self.waiting_writers -= 1
                    if not self.writing:
                        self.condition.notify_all()
        try:
            yield
        finally:
            with self.condition:
                del self.owner.shared
                if shared:
                    self.readers -= 1
                else:
                    self.writing = False
                self.condition.notify_all()


@contextmanager
def interruptible_lock(lock, check_wait: Callable[[], None]) -> Iterator[None]:
    while not lock.acquire(timeout=0.05):
        check_wait()
    try:
        check_wait()
        yield
    finally:
        lock.release()


def valid_query_batch(queries, header_key) -> bool:
    return (
        isinstance(queries, list) and 1 <= len(queries) <= 4 and not header_key
        and all(isinstance(query, dict) and query.get("mode") == "aggregate"
                and isinstance(query.get("operationKey"), str) and query["operationKey"].strip()
                for query in queries)
    )


class NoPendingReads(Exception):
    """All slots stopped before dispatch, including an entirely canceled batch."""


class ReadQueue:
    def __init__(
        self, registry: OperationRegistry, kind: str, keys: list[str], timeout: float, *,
        user_workspace_key: str, workspace_key: str, actor: str, role: str, batch: bool,
    ) -> None:
        self.kind = kind
        self.batch = batch
        self.slots: list[OperationContext | OperationError] = []
        self.index = 0
        for key in keys:
            try:
                operation, _ = registry.submit(TaskSpec.create(
                    operation_key=key, kind=kind, timeout_seconds=timeout,
                    user_workspace_key=user_workspace_key, workspace_key=workspace_key,
                    actor=actor, role=role,
                ))
                self.slots.append(operation)
            except OperationError as error:
                # One duplicate or invalid key must not consume or cancel a sibling.
                self.slots.append(error)

    def check_wait(self) -> None:
        for slot in self.slots:
            if isinstance(slot, OperationContext):
                try:
                    slot.check_canceled()
                    return
                except OperationError:
                    pass
        raise NoPendingReads()

    def stopped_response(self) -> tuple[dict, int]:
        responses = []
        for slot in self.slots:
            receipt = None
            if isinstance(slot, OperationContext):
                try:
                    slot.check_canceled()
                    raise OperationConflict("读取状态已变化，请按原号核对")
                except OperationError as error:
                    failure = error
                    with suppress(OperationNotFound):
                        receipt = slot.fail(error)
            else:
                failure = slot
            body = {"error": str(failure), "code": failure.code}
            if receipt:
                body["operation"] = receipt
            responses.append({"body": body, "status": failure.http_status})
        if self.batch:
            return {"queries": responses}, 200
        return responses[0]["body"], responses[0]["status"]

    def take(self, kind: str, key: str) -> OperationContext:
        if kind != self.kind or self.index >= len(self.slots):
            raise OperationConflict("读取请求已变化，请按原号核对")
        slot = self.slots[self.index]
        if isinstance(slot, OperationError):
            self.index += 1
            raise slot
        if key and slot.operation_key != key:
            raise OperationConflict("读取操作键已变化，请按原号核对")
        self.index += 1
        slot.start()
        return slot

    def close(self, error: OperationError | None = None) -> None:
        # Validation/authorization may have rejected the request before take().
        for slot in self.slots[self.index:]:
            if isinstance(slot, OperationContext):
                with suppress(OperationNotFound):
                    slot.fail(error or OperationConflict("读取未执行，请重新核对工作区、权限与请求参数"))

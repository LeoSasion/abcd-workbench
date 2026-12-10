"""Bound expensive reads without tying up database connections while waiting."""
from collections import Counter, deque
from contextlib import contextmanager
from os import cpu_count
from threading import Event, Lock
from typing import Callable, Hashable, Iterator

from operation_runtime import OperationError


class QueryOverloaded(OperationError):
    code = "QUERY_OVERLOADED"
    http_status = 503
    retryable = True


class QueryAdmission:
    def __init__(self, concurrent: int | None = None, per_scope: int | None = None, waiting: int = 64):
        self.concurrent = max(1, concurrent if concurrent is not None else min(32, 2 * (cpu_count() or 1)))
        self.per_scope = max(1, min(per_scope if per_scope is not None else self.concurrent // 2, self.concurrent))
        self.waiting = max(1, waiting)
        self._lock = Lock()
        self._active: Counter[Hashable] = Counter()
        self._keys: set[Hashable] = set()
        self._pending: deque[tuple[Event, Hashable, Hashable | None]] = deque()

    def _drain(self) -> None:
        # Wake only admitted requests, rather than every waiter on each completion.
        while sum(self._active.values()) < self.concurrent:
            ticket = next((item for item in self._pending
                          if self._active[item[1]] < self.per_scope and item[2] not in self._keys), None)
            if ticket is None:
                return
            self._pending.remove(ticket)
            self._active[ticket[1]] += 1
            if ticket[2] is not None:
                self._keys.add(ticket[2])
            ticket[0].set()

    @contextmanager
    def slot(self, scope: Hashable, check_canceled: Callable[[], None], *, key: Hashable | None = None) -> Iterator[None]:
        check_canceled()
        ticket = (Event(), scope, (scope, key) if key is not None else None)
        with self._lock:
            if len(self._pending) >= self.waiting:
                raise QueryOverloaded("查询较多，请稍后重试")
            self._pending.append(ticket)
            self._drain()
        try:
            while not ticket[0].wait(0.1):
                check_canceled()
            check_canceled()
            yield
        finally:
            with self._lock:
                if ticket[0].is_set():
                    self._keys.discard(ticket[2])
                    self._active[scope] -= 1
                    if not self._active[scope]:
                        del self._active[scope]
                else:
                    self._pending.remove(ticket)
                self._drain()

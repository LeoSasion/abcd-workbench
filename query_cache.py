from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Any, Callable, Hashable, Iterable, NamedTuple

from deterministic_json import compact_sorted_json


DatabaseFingerprint = tuple[tuple[int, int], tuple[int, int]]


def table_query_request_key(payload: dict[str, Any]) -> bytes:
    """Use the same canonical request identity for admission and cached snapshots."""
    # JSON transports may carry an escaped lone surrogate in a text value.
    return sha256(compact_sorted_json(payload).encode("utf-8", errors="surrogatepass")).digest()


class BoundedTtlCache:
    def __init__(
        self,
        max_entries: int = 256,
        ttl_seconds: float = 30.0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(0.1, float(ttl_seconds))
        self._clock = clock
        self._items: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()
        self._publications: dict[object, tuple[Hashable, float]] = {}
        self._clear_revision = 0
        self._lock = Lock()

    def get(self, key: Hashable) -> Any | None:
        now = self._clock()
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            created_at, value = item
            if now - created_at > self.ttl_seconds:
                self._items.pop(key, None)
                return None
            self._items.move_to_end(key)
        # Stored snapshots are private and never mutated; copying a captured
        # value need not block unrelated cache hits or invalidation.
        return deepcopy(value)

    @property
    def clear_revision(self) -> int:
        with self._lock:
            return self._clear_revision

    def set(
        self,
        key: Hashable,
        value: Any,
        *,
        expected_clear_revision: int | None = None,
        discard_before_publish: Callable[[Hashable], bool] | None = None,
    ) -> None:
        """Publish a snapshot and discard matching published entries in the same step."""
        publication = self._reserve_publication(key, expected_clear_revision=expected_clear_revision)
        if publication is not None:
            self._publish_reserved(publication, value, discard_before_publish=discard_before_publish)

    def _reserve_publication(
        self, key: Hashable, *, expected_clear_revision: int | None = None,
    ) -> object | None:
        with self._lock:
            if expected_clear_revision is not None and expected_clear_revision != self._clear_revision:
                return None
            publication = object()
            self._publications[publication] = (key, self._clock())
            return publication

    def _publish_reserved(
        self,
        publication: object,
        value: Any,
        *,
        discard_before_publish: Callable[[Hashable], bool] | None = None,
    ) -> None:
        try:
            snapshot = deepcopy(value)
        except BaseException:
            with self._lock:
                self._publications.pop(publication, None)
            raise
        with self._lock:
            # Invalidation can revoke the pending publication while it copies.
            reserved = self._publications.pop(publication, None)
            if reserved is None:
                return
            key, created_at = reserved
            if discard_before_publish is not None:
                obsolete = [candidate for candidate in self._items if discard_before_publish(candidate)]
                for candidate in obsolete:
                    del self._items[candidate]
            self._items[key] = (created_at, snapshot)
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def rekey(self, replacement: Callable[[Hashable], Hashable | None], *, renew: Hashable | None = None) -> None:
        """Move matching snapshots in place. Only the requested snapshot renews its lifetime."""
        with self._lock:
            now = self._clock()
            moved: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()
            renewed_key: Hashable | None = None
            for key, item in self._items.items():
                target = replacement(key)
                if target is None:
                    moved[key] = item
                elif now - item[0] <= self.ttl_seconds and (target == key or target not in self._items):
                    if key == renew:
                        moved[target] = (now, item[1])
                        renewed_key = target
                    else:
                        moved[target] = item
            if renewed_key is not None:
                moved.move_to_end(renewed_key)
            self._items = moved

    def clear(self) -> None:
        with self._lock:
            self._clear_revision += 1
            self._items.clear()
            self._publications.clear()

    def delete_where(self, predicate: Callable[[Hashable], bool]) -> int:
        with self._lock:
            keys = [key for key in self._items if predicate(key)]
            publications = [
                publication for publication, (key, _) in self._publications.items() if predicate(key)
            ]
            for key in keys:
                self._items.pop(key, None)
            for publication in publications:
                del self._publications[publication]
            return len(keys)

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._items)


class TableQueryCacheKey(NamedTuple):
    scope: tuple[str, str]
    table_key: str
    revisions: tuple[int, int]
    fingerprint: DatabaseFingerprint
    request_key: bytes


class TableQueryCache:
    """Bounded aggregate snapshots bound to a scope, table and database revision."""

    def __init__(self, max_entries: int = 256, ttl_seconds: float = 30.0) -> None:
        self._snapshots = BoundedTtlCache(max_entries, ttl_seconds)
        self.ttl_seconds = self._snapshots.ttl_seconds
        self._revisions_lock = Lock()
        self._scope_versions: dict[tuple[str, str], int] = {}
        self._table_versions: dict[tuple[tuple[str, str], str], int] = {}

    def lookup(
        self,
        scope: tuple[str, str],
        table_key: str,
        request_key: bytes,
        fingerprint: DatabaseFingerprint,
    ) -> tuple[TableQueryCacheKey, dict[str, Any] | None]:
        with self._revisions_lock:
            revisions = self._revisions_for(scope, table_key)
        key = TableQueryCacheKey(scope, table_key, revisions, fingerprint, request_key)
        return key, self._snapshots.get(key)

    def _revisions_for(self, scope: tuple[str, str], table_key: str) -> tuple[int, int]:
        return self._scope_versions.get(scope, 0), self._table_versions.get((scope, table_key), 0)

    def publish(self, key: TableQueryCacheKey, result: dict[str, Any]) -> None:
        """Publish the computed fingerprint while the caller holds its workspace lifecycle."""
        with self._revisions_lock:
            if key.revisions != self._revisions_for(key.scope, key.table_key):
                return
            publication = self._snapshots._reserve_publication(key)
        if publication is not None:
            self._snapshots._publish_reserved(
                publication,
                result,
                discard_before_publish=lambda candidate: (
                    candidate.scope == key.scope and candidate.fingerprint != key.fingerprint
                ),
            )

    def refresh_after_telemetry(
        self,
        scope: tuple[str, str],
        before: DatabaseFingerprint,
        after: DatabaseFingerprint,
        *,
        renew: TableQueryCacheKey | None = None,
    ) -> None:
        """Carry current snapshots through a diagnostics-only write in their workspace."""
        if before == after and renew is None:
            return
        with self._revisions_lock:
            scope_version = self._scope_versions.get(scope, 0)

            def replacement(candidate):
                if candidate.scope != scope or candidate.fingerprint != before:
                    return None
                table_version = self._table_versions.get((scope, candidate.table_key), 0)
                if candidate.revisions != (scope_version, table_version):
                    return None
                return candidate._replace(fingerprint=after)

            self._snapshots.rekey(replacement, renew=renew)

    def invalidate(self, scope: tuple[str, str], table_keys: Iterable[str]) -> int:
        normalized = {str(table_key).strip() for table_key in table_keys if str(table_key).strip()}
        with self._revisions_lock:
            removed = self._snapshots.delete_where(
                lambda key: key.scope == scope and (not normalized or key.table_key in normalized)
            )
            if normalized:
                for table_key in normalized:
                    identity = scope, table_key
                    self._table_versions[identity] = self._table_versions.get(identity, 0) + 1
            else:
                self._scope_versions[scope] = self._scope_versions.get(scope, 0) + 1
            return removed

    def clear(self) -> None:
        self._snapshots.clear()

    @property
    def size(self) -> int:
        return self._snapshots.size

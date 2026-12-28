import sqlite3
import sys
import tempfile
import threading
import time
import http.client
import io
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager, nullcontext
from functools import partial
from unittest.mock import patch
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bi_metadata import plan_recommended_index
from import_dashboard_data import IMPORT_JOB_TABLE, execute_staged_import, stage_uploaded_table
from operation_runtime import (
    OperationCanceled,
    OperationConflict,
    OperationNotFound,
    OperationRegistry,
    OperationTimedOut,
    OperationValidationError,
    TaskSpec,
)
from product_hardening import AuditEventSpec, list_audit_events, run_audited_mutation
from query_cache import BoundedTtlCache, TableQueryCache, table_query_request_key
from query_observability import build_query_receipt, build_query_shape
from runtime_dependencies import load_duckdb
from sqlite_helpers import quote_identifier
from scripts.lib.regression_fixtures import TMP_ROOT, create_regression_database
from scripts.lib.import_update_checks import test_import_update_batches
from storage_engine import WorkspaceStorageDescriptor, workspace_store
from benchmark_large_data import (
    DEFAULT_SCOPE_HEADERS,
    request_get_json,
    request_import_upload,
    request_json,
    request_json_error,
    summarize_results,
    temporary_benchmark_project,
    temporary_dashboard_server,
    wait_import_job,
    wait_import_postprocess,
)
from connector_sync import CONNECTOR_FILE_ROOT_NAME
from workspace_database import (
    connect_workspace_database,
    database_index_exists,
    database_table_exists,
    workspace_database,
)
from workspace_registry import DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY


OPERATION_RECEIPT_FIELDS = {
    "operationKey", "userWorkspaceKey", "workspaceKey", "kind", "status", "stage", "progress",
    "message", "startedAt", "finishedAt", "durationMs", "timeoutSeconds", "cancelRequested",
    "cancelable", "error", "result",
}


def assert_true(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def capture_query_transport(handler, data: bytes, status: int = 200) -> None:
    handler.send_json(json.loads(data), status=status)


@contextmanager
def isolated_temp_root(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    previous = tempfile.tempdir
    tempfile.tempdir = str(root)
    try:
        yield
    finally:
        tempfile.tempdir = previous


def test_bounded_ttl_cache() -> None:
    now = [100.0]
    cache = BoundedTtlCache(max_entries=2, ttl_seconds=5, clock=lambda: now[0])
    cache.set("a", {"rows": [{"value": 1}]})
    first = cache.get("a")
    assert_true(first == {"rows": [{"value": 1}]}, "cache should return stored result")
    first["rows"][0]["value"] = 99
    assert_true(cache.get("a")["rows"][0]["value"] == 1, "cache results must be defensive copies")

    cache.set("b", {"value": 2})
    cache.set("c", {"value": 3})
    assert_true(cache.get("a") is None, "cache should evict the least recently used entry")
    assert_true(cache.size == 2, "cache should stay within max_entries")

    now[0] += 6
    assert_true(cache.get("b") is None, "cache entries should expire after ttl")

    cache.set(("scope-a", "table-a"), {"value": 1})
    cache.set(("scope-a", "table-b"), {"value": 2})
    removed = cache.delete_where(lambda key: isinstance(key, tuple) and key[-1] == "table-a")
    assert_true(removed == 1 and cache.get(("scope-a", "table-b")) == {"value": 2}, "targeted deletion should preserve unrelated entries")


def test_cache_copy_does_not_hold_lock() -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    copying, release = Event(), Event()

    class Snapshot:
        def __deepcopy__(self, memo):
            copying.set()
            if not release.wait(5):
                raise AssertionError("cache copy was never released")
            return Snapshot()

    cache = BoundedTtlCache(max_entries=2)
    release.set()
    cache.set("large", Snapshot())
    cache.set("small", {"value": 1})
    copying.clear()
    release.clear()
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(cache.get, "large")
        try:
            assert_true(copying.wait(2), "large cache hit must start its defensive copy")
            assert_true(pool.submit(cache.get, "small").result(timeout=2) == {"value": 1},
                        "unrelated cache hits must not wait for the large copy")
            pool.submit(cache.clear).result(timeout=2)
        finally:
            release.set()
        assert_true(isinstance(pending.result(timeout=2), Snapshot),
                    "in-flight reads retain their captured snapshot after invalidation")
    assert_true(cache.get("large") is None, "in-flight copies must not repopulate invalidated entries")


def test_cache_publication_does_not_hold_lock() -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    for invalidated in ("pending", "unrelated", None):
        cache = BoundedTtlCache(max_entries=2)
        cache.set("unrelated", {"value": 1})
        copying, release = Event(), Event()

        class Snapshot:
            def __deepcopy__(self, memo):
                copying.set()
                assert release.wait(5), "cache publication was never released"
                return {"value": 2}

        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(cache.set, "pending", Snapshot())
            try:
                assert copying.wait(2), "publication must start its defensive copy"
                assert pool.submit(cache.get, "unrelated").result(timeout=2) == {"value": 1}
                if invalidated is None:
                    pool.submit(cache.clear).result(timeout=2)
                else:
                    pool.submit(cache.delete_where, lambda key: key == invalidated).result(timeout=2)
            finally:
                release.set()
            pending.result(timeout=2)

        assert cache.get("pending") == ({"value": 2} if invalidated == "unrelated" else None)
        assert cache.get("unrelated") == ({"value": 1} if invalidated == "pending" else None)
        cache.set("pending", {"value": 3})
        assert cache.get("pending") == {"value": 3}, "new publications must survive prior invalidation"


def test_cache_rekey() -> None:
    now = [100.0]
    cache = BoundedTtlCache(max_entries=2, ttl_seconds=5, clock=lambda: now[0])

    def move(old, new) -> None:
        cache.rekey(lambda key: new if key == old else None, renew=old)

    original = {"rows": [{"value": 1}]}
    cache.set("a", original)
    original["rows"][0]["value"] = 9
    now[0] += 4
    move("a", "b")
    assert cache.size == 1
    assert cache.get("a") is None and cache.get("b")["rows"][0]["value"] == 1
    detached = cache.get("b")
    detached["rows"][0]["value"] = 7
    assert cache.get("b")["rows"][0]["value"] == 1
    now[0] += 4
    assert cache.get("b") is not None, "rekey renews the same TTL as the previous write-back"
    move("b", "b")
    assert cache.size == 1
    cache.set("other", {"value": 2})
    move("missing", "other")
    assert cache.get("other") == {"value": 2}
    cache.delete_where(lambda key: key == "b")
    move("b", "new")
    assert cache.get("new") is None, "invalidated snapshots cannot be revived"
    cache.clear()
    move("other", "new")
    assert cache.size == 0

    class Snapshot:
        copies = 0
        def __deepcopy__(self, memo):
            self.copies += 1
            return self

    value = Snapshot()
    cache.set("0", value)
    for index in range(30):
        move(str(index), str(index + 1))
    assert value.copies == 1 and cache.size == 1, "moving a private snapshot must not copy it or accumulate old keys"
    now[0] += 6
    move("30", "expired")
    assert cache.get("expired") is None, "expired snapshots cannot be renewed"

    cache.set("peer", {"value": 3})
    cache.set("active", {"value": 4})
    now[0] += 4
    cache.rekey(lambda key: f"moved-{key}", renew="active")
    now[0] += 2
    assert cache.get("moved-peer") is None and cache.get("moved-active") == {"value": 4}
    cache.set("destination", {"value": 5})
    move("moved-active", "destination")
    assert cache.get("destination") == {"value": 5}, "do not replace a snapshot already under the new key"


def test_table_query_cache_scope() -> None:
    cache = TableQueryCache()
    scope = ("user-a", "sandbox-a")
    other_scopes = (("user-b", "sandbox-a"), ("user-a", "sandbox-b"))
    fingerprint = ((1, 1), (0, 0))
    request_key = table_query_request_key({"mode": "aggregate"})
    result = {"rows": [{"value": 3}]}

    def lookup(candidate_scope, table_key):
        return cache.lookup(candidate_scope, table_key, request_key, fingerprint)

    entries = [(scope, "table-a"), (scope, "table-b"), *((item, "table-a") for item in other_scopes)]
    for candidate_scope, table_key in entries:
        key, missing = lookup(candidate_scope, table_key)
        assert missing is None
        cache.publish(key, result)

    stale_key, _ = lookup(scope, "table-a")
    assert cache.invalidate(scope, [" table-a "]) == 1
    cache.publish(stale_key, result)  # A computation that finished after invalidation still has the old revision.
    assert lookup(scope, "table-a")[1] is None
    assert lookup(scope, "table-b")[1] == result
    assert all(lookup(other_scope, "table-a")[1] == result for other_scope in other_scopes)

    assert cache.invalidate(scope, []) == 1
    assert lookup(scope, "table-b")[1] is None
    assert all(lookup(other_scope, "table-a")[1] == result for other_scope in other_scopes)

    original = {"mode": "aggregate", "filters": [{"field": "category", "value": "A"}]}
    original_key = table_query_request_key(original)
    assert isinstance(original_key, bytes) and len(original_key) == 32
    assert table_query_request_key(dict(reversed(list(original.items())))) == original_key
    # Preserve the parsed distinction even for escaped Unicode code units in JSON.
    assert table_query_request_key({"alias": "\ud800"}) != table_query_request_key({"alias": "\ud801"})
    assert table_query_request_key({"order": ["A", "B"]}) != table_query_request_key({"order": ["B", "A"]})
    changed = {"mode": "aggregate", "filters": [{"field": "category", "value": "B"}]}
    changed_key = table_query_request_key(changed)
    key, _ = cache.lookup(scope, "table-a", original_key, fingerprint)
    cache.publish(key, result)
    peer, _ = cache.lookup(scope, "table-a", changed_key, fingerprint)
    cache.publish(peer, {"rows": [{"value": 4}]})
    next_fingerprint = ((2, 1), (0, 0))
    cache.refresh_after_telemetry(scope, next_fingerprint, next_fingerprint, renew=key)
    assert cache.lookup(scope, "table-a", original_key, next_fingerprint)[1] is None
    cache.refresh_after_telemetry(scope, fingerprint, next_fingerprint, renew=key)
    assert cache.lookup(scope, "table-a", original_key, next_fingerprint)[1] == result
    assert cache.lookup(scope, "table-a", changed_key, next_fingerprint)[1] == {"rows": [{"value": 4}]}
    assert all(lookup(other_scope, "table-a")[1] == result for other_scope in other_scopes)


def test_table_query_cache_rejects_stale_publications() -> None:
    scope = ("user-a", "sandbox-a")
    peers = (("user-a", "sandbox-b"), ("user-b", "sandbox-a"))
    old_fingerprint = ((1, 1), (0, 0))
    new_fingerprint = ((2, 1), (0, 0))
    for tables in (["source"], []):
        cache = TableQueryCache(max_entries=3)
        stale_key, _ = cache.lookup(scope, "source", b"aggregate", old_fingerprint)
        assert cache.invalidate(scope, tables) == 0
        fresh_key, _ = cache.lookup(scope, "source", b"aggregate", new_fingerprint)
        fresh = {"rows": [{"amount": 2}]}
        for peer in peers:
            peer_key, _ = cache.lookup(peer, "source", b"aggregate", old_fingerprint)
            cache.publish(peer_key, fresh)
        cache.publish(fresh_key, fresh)
        cache.publish(stale_key, {"rows": [{"amount": 1}]})
        assert cache.lookup(scope, "source", b"aggregate", new_fingerprint)[1] == fresh
        assert all(cache.lookup(peer, "source", b"aggregate", old_fingerprint)[1] == fresh for peer in peers)
        assert cache.size == 3


def test_table_query_cache_invalidation_racing_publication() -> None:
    cache = TableQueryCache()
    scope = ("user-a", "sandbox-a")
    fingerprint = ((1, 1), (0, 0))
    initial_key, _ = cache.lookup(scope, "source", b"aggregate", fingerprint)
    cache.publish(initial_key, {"rows": [{"amount": 1}]})
    deleting, release = threading.Event(), threading.Event()
    real_delete = cache._snapshots.delete_where
    new_result = {"rows": [{"amount": 2}]}

    def pause_delete(predicate):
        deleting.set()
        assert release.wait(5)
        return real_delete(predicate)

    def publish_next():
        key, _ = cache.lookup(scope, "source", b"aggregate", fingerprint)
        cache.publish(key, new_result)

    with patch.object(cache._snapshots, "delete_where", pause_delete), ThreadPoolExecutor(max_workers=2) as pool:
        invalidation = pool.submit(cache.invalidate, scope, ["source"])
        try:
            assert deleting.wait(2)
            publisher = pool.submit(publish_next)
            if not cache._revisions_lock.locked():
                # The gap in the previous implementation lets this publication
                # finish before the invalidation deletes the old revision.
                publisher.result(timeout=2)
        finally:
            release.set()
        deleted = invalidation.result(timeout=2)
        publisher.result(timeout=2)
    assert cache.lookup(scope, "source", b"aggregate", fingerprint)[1] == new_result
    assert deleted == 1 and cache.size == 1


def test_table_query_cache_fingerprint_publication() -> None:
    scope = ("user-a", "sandbox-a")
    peers = (("user-b", "sandbox-a"), ("user-a", "sandbox-b"))
    fingerprint = ((1, 1), (0, 0))
    next_fingerprint = ((2, 1), (0, 0))
    telemetry_fingerprint = ((3, 1), (0, 0))
    now = [100.0]
    cache = TableQueryCache(max_entries=4, ttl_seconds=5)
    cache._snapshots._clock = lambda: now[0]

    def lookup(candidate_scope, table, version):
        return cache.lookup(candidate_scope, table, b"aggregate", version)

    snapshot = {"rows": [{"value": 1}]}
    for peer, table in [*((peer, "source") for peer in peers), (scope, "source"), (scope, "other-source")]:
        cache.publish(lookup(peer, table, fingerprint)[0], snapshot)

    now[0] += 1
    current_key, result = lookup(scope, "source", next_fingerprint)
    assert result is None
    updated = {"rows": [{"value": 2}]}
    cache.publish(current_key, updated)
    assert all(lookup(peer, "source", fingerprint)[1] == snapshot for peer in peers), (
        "an obsolete fingerprint must not evict a valid sibling scope"
    )
    assert lookup(scope, "source", fingerprint)[1] is None
    assert lookup(scope, "other-source", fingerprint)[1] is None
    assert lookup(scope, "source", next_fingerprint)[1] == updated
    cache.publish(lookup(scope, "other-source", next_fingerprint)[0], snapshot)
    assert lookup(scope, "source", next_fingerprint)[1] == updated, "a current peer must remain available"

    now[0] += 3
    cache.refresh_after_telemetry(scope, next_fingerprint, telemetry_fingerprint, renew=current_key)
    assert lookup(scope, "source", telemetry_fingerprint)[1] == updated
    assert lookup(scope, "other-source", telemetry_fingerprint)[1] == snapshot
    assert all(lookup(peer, "source", fingerprint)[1] == snapshot for peer in peers)
    now[0] += 2.1
    assert lookup(scope, "source", telemetry_fingerprint)[1] == updated
    assert lookup(scope, "other-source", telemetry_fingerprint)[1] is None, "only the selected snapshot renews its TTL"


def test_table_query_cache_canceled_fingerprint_publication() -> None:
    cache = TableQueryCache(max_entries=3)
    scope = ("user-a", "sandbox-a")
    peer = ("user-b", "sandbox-a")
    fingerprint = ((1, 1), (0, 0))
    next_fingerprint = ((2, 1), (0, 0))
    previous_key, _ = cache.lookup(scope, "old-source", b"aggregate", fingerprint)
    new_key, _ = cache.lookup(scope, "new-source", b"aggregate", next_fingerprint)
    peer_key, _ = cache.lookup(peer, "old-source", b"aggregate", fingerprint)
    snapshot = {"rows": [{"value": 1}]}
    cache.publish(previous_key, snapshot)
    cache.publish(peer_key, snapshot)
    copying, release = threading.Event(), threading.Event()

    class SlowValue:
        def __deepcopy__(self, memo):
            copying.set()
            assert release.wait(5)
            return {"value": 2}

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(cache.publish, new_key, {"rows": [SlowValue()]})
        try:
            assert copying.wait(2)
            assert pool.submit(cache.lookup, peer, "old-source", b"aggregate", fingerprint).result(timeout=2)[1] == snapshot
            assert pool.submit(cache.invalidate, scope, ["new-source"]).result(timeout=2) == 0
        finally:
            release.set()
        pending.result(timeout=2)
    assert cache.lookup(scope, "old-source", b"aggregate", fingerprint)[1] == snapshot
    assert cache.lookup(scope, "new-source", b"aggregate", next_fingerprint)[1] is None


def test_query_cache_handler() -> None:
    """Exercise the real query handler and SQL using only a synthetic DuckDB.

    Transport, request lifecycle, and telemetry are local stand-ins. No formal
    service, workspace registry, schema template, or business database is read.
    """
    import dashboard_server as server

    with tempfile.TemporaryDirectory(prefix="abcd-cache-handler-", dir=ROOT / "tmp") as temporary:
        database = Path(temporary) / "fixture.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "cache-fixture-user", "cache-fixture-workspace")
        with workspace_database(descriptor, purpose="cache-handler-regression", project_root=ROOT) as connection:
            connection.execute('CREATE TABLE cache_fixture (category TEXT, amount REAL)')
            connection.execute("INSERT INTO cache_fixture VALUES ('A', 10), ('A', 20), ('B', 5)")
            cache = TableQueryCache()
            scope = {"user": "cache-fixture-user", "workspace": "cache-fixture-workspace", "fingerprint": 0}
            audit_action = [None]
            request_number = [0]
            query = {"mode": "aggregate", "tableKey": "cache_fixture", "groupFields": [{"field": "category"}], "measure": "amount", "aggregation": "sum", "limit": 20}

            def telemetry(*args, **kwargs):
                scope["fingerprint"] += 1
                if audit_action[0]:
                    action, audit_action[0] = audit_action[0], None
                    action()

            class Operation:
                def __init__(self):
                    request_number[0] += 1
                    self.operation_key = f"cache-query-{request_number[0]}"
                def progress(self, *args): pass
                def check_canceled(self): pass
                def database_connection(self, value): return nullcontext(value)
                def succeed(self, receipt, message): return {"status": "succeeded", "result": receipt}

            class Handler:
                response = None
                def read_json_body(self): return dict(query, operationKey="synthetic-operation")
                def begin_request_operation(self, *args): return Operation()
                def resolve_query_table_key(self, value, table_ref): return table_ref
                def send_json(self, payload, **kwargs): self.response = payload
                def send_operation_error(self, error, *args, **kwargs): raise AssertionError(error)

            with ExitStack() as stack:
                replacements = {
                    "TABLE_QUERY_CACHE": cache,
                    "_send_encoded_json": capture_query_transport,
                    "active_user_workspace_key": lambda: scope["user"], "active_workspace_key": lambda: scope["workspace"],
                    "database_cache_fingerprint": lambda: ((scope["fingerprint"], 1), (0, 0)),
                    "open_connection": lambda **kwargs: nullcontext(connection), "record_system_event": telemetry,
                }
                for name, value in replacements.items(): stack.enter_context(patch.object(server, name, value))
                builder = stack.enter_context(patch.object(server, "build_table_query", wraps=server.build_table_query))
                writes = stack.enter_context(patch.object(cache, "publish", wraps=cache.publish))
                request_keys = stack.enter_context(
                    patch.object(server, "table_query_request_key", wraps=server.table_query_request_key),
                )

                def request(expected_hit):
                    handler = Handler()
                    previous_keys = request_keys.call_count
                    server.DashboardHandler.query_table(handler)
                    assert request_keys.call_count - previous_keys == int(query["mode"] == "aggregate")
                    result = handler.response["tableQuery"]
                    receipt = result["queryReceipt"]
                    assert receipt["cacheHit"] is expected_hit
                    assert handler.response["operation"]["result"] == receipt
                    assert "cache-query-" in receipt["requestId"]
                    return result

                def mutate_table():
                    connection.execute('UPDATE cache_fixture SET amount = amount * 2')
                    server.invalidate_table_query_cache("cache_fixture")

                first = request(False)
                for _ in range(5):
                    hit = request(True)
                    assert hit["rows"] == first["rows"] and hit["cache"]["hit"]
                assert builder.call_count == writes.call_count == 1 and cache.size == 1
                _, snapshot = cache.lookup(
                    (scope["user"], scope["workspace"]), "cache_fixture", table_query_request_key(query),
                    server.database_cache_fingerprint(),
                )
                assert "queryReceipt" not in snapshot
                audit_action[0] = cache.clear
                request(True)
                assert cache.size == 0, "a clear between hit and publication must prevent rekey"
                request(False)
                audit_action[0] = mutate_table
                request(True)
                assert cache.size == 0, "changed table revisions cannot inherit the old query result"
                refreshed = request(False)
                assert refreshed["rows"] != first["rows"], "the next request must read changed database values"
                cache.clear()
                audit_action[0] = mutate_table
                request(False)
                assert cache.size == 0, "a miss computed before invalidation must not be published under the new revision"
                assert request(False)["rows"] != refreshed["rows"]
                scope["workspace"] = "other-workspace"
                request(False)
                request(True)
                scope["user"] = "other-user"
                request(False)
                query["mode"] = "detail"
                before_writes = writes.call_count
                assert "cache" not in request(False)
                assert "cache" not in request(False)
                assert writes.call_count == before_writes, "detail queries must bypass the cache"


def test_table_query_batch() -> None:
    """Run batch SQL, cancellation and scoped receipts against disposable DuckDBs."""
    import dashboard_server as server
    from calculated_fields import upsert_expression_calculated_field

    with tempfile.TemporaryDirectory(prefix="abcd-query-batch-", dir=ROOT / "tmp") as temporary, ExitStack() as stack:
        descriptors = []
        for index in range(2):
            database = Path(temporary) / f"fixture-{index}.duckdb"
            load_duckdb(ROOT).connect(str(database)).close()
            descriptor = WorkspaceStorageDescriptor("duckdb", database, f"batch-user-{index}", f"batch-workspace-{index}")
            descriptors.append(descriptor)
            with workspace_database(descriptor, project_root=ROOT) as connection:
                connection.execute('CREATE TABLE fixture (id INTEGER, category TEXT, amount TEXT)')
                connection.executemany('INSERT INTO fixture VALUES (?, ?, ?)', [
                    (1, "A", str(10 * (index + 1))), (2, "A", "20"), (3, "B", "5"), (4, "B", None),
                ])
                upsert_expression_calculated_field(connection, "fixture", name="adjusted", formula_text="[amount] * 2")
                connection.commit()

        current = [descriptors[0]]
        registry = OperationRegistry()
        opens = [0]
        subject = {"actor": "batch-owner", "role": "owner"}
        base = {"tableKey": "fixture", "mode": "aggregate", "aggregation": "sum", "measure": "amount"}

        def open_fixture(**kwargs):
            opens[0] += 1
            return connect_workspace_database(current[0], project_root=ROOT, **kwargs)

        replacements = {
            "OPERATION_REGISTRY": registry, "TABLE_QUERY_CACHE": TableQueryCache(), "open_connection": open_fixture,
            "_send_encoded_json": capture_query_transport,
            "active_user_workspace_key": lambda: current[0].user_workspace_key,
            "active_workspace_key": lambda: current[0].workspace_key,
            "database_cache_fingerprint": lambda: ((0, 0), (0, 0)), "write_system_event_safely": lambda *args, **kwargs: None,
        }
        for name, value in replacements.items(): stack.enter_context(patch.object(server, name, value))

        class Handler:
            def __init__(self, payload, headers=None): self.payload, self.headers = payload, headers or {}
            def read_json_body(self): return self.payload
            def request_actor(self): return subject["actor"]
            def request_role(self): return subject["role"]
            def resolve_query_table_key(self, connection, ref): return ref
            def begin_request_operation(self, kind, timeout, payload):
                timeout = 0.001 if payload.get("operationKey") == "queue-timeout" else timeout
                return server.DashboardHandler.begin_request_operation(self, kind, timeout, payload)
            def send_json(self, payload, status=200): self.response, self.status = payload, status

        def request(payload, headers=None):
            handler = Handler(payload, headers)
            server.DashboardHandler.query_table(handler)
            return handler

        def query(key, **overrides): return {**base, "operationKey": key, **overrides}
        def receipt(key):
            return registry.get(current[0].user_workspace_key, current[0].workspace_key, key, **subject)
        def cancel(key):
            return registry.cancel(current[0].user_workspace_key, current[0].workspace_key, key, **subject)

        queries = [query("sum"), query("filtered", filters=[{"field": "category", "operator": "equals", "value": "B"}]),
                   query("calculated", measure="adjusted"), query("grouped", groupFields=["category"])]
        result = request({"queries": queries})
        assert result.status == 200 and opens[0] == 1, "one batch must reuse one read-only connection"
        with workspace_database(current[0], read_only=True, project_root=ROOT) as connection:
            for entry, payload in zip(result.response["queries"], queries):
                assert entry["status"] == 200, entry
                actual = {key: value for key, value in entry["body"]["tableQuery"].items() if key not in {"cache", "queryReceipt"}}
                assert actual == server.build_table_query(connection, "fixture", payload)
                assert entry["body"]["operation"]["operationKey"] == payload["operationKey"]
                assert receipt(payload["operationKey"])["status"] == "succeeded"
        assert result.response["queries"][0]["body"]["tableQuery"]["rows"] == [{"sum_amount": 35.0}]
        assert result.response["queries"][2]["body"]["tableQuery"]["rows"] == [{"sum_adjusted": 70.0}]

        filter_queries = [
            query("filter-json-list", filters=[{"field": "category", "operator": "in", "value": '["B", ""]'}]),
            query("filter-range", filters=[{"field": "amount", "operator": "between", "value": "5，10"}]),
            query("filter-range-lower-only", filters=[{"field": "amount", "operator": "between", "value": ["12", ""]}]),
            query("filter-range-upper-only", filters=[{"field": "amount", "operator": "between", "value": ["", "12"]}]),
        ]
        filtered = request({"queries": filter_queries})
        assert filtered.status == 200
        for entry, expected in zip(filtered.response["queries"], (5.0, 15.0, 20.0, 15.0), strict=True):
            assert entry["status"] == 200, entry
            assert entry["body"]["tableQuery"]["rows"] == [{"sum_amount": expected}]

        invalid = [[], {}, [query("a")] * 5, [query("a", mode="detail")],
                   [dict(base)], [query(7)], [None]]
        before_opens = opens[0]
        for queries in invalid:
            assert request({"queries": queries}).status == 400
        assert request({"queries": [query("header-a")]}, {"X-BI-Operation-Key": "outer-key"}).status == 400
        assert opens[0] == before_opens, "invalid batches must be rejected before opening the database"
        duplicate = request({"queries": [query("duplicate"), query(" duplicate "), query("after-duplicate")]})
        assert [item["status"] for item in duplicate.response["queries"]] == [200, 409, 200]

        mixed = request({"queries": [query("bad-field", measure="missing"), query("good-after-error")]})
        assert [item["status"] for item in mixed.response["queries"]] == [400, 200]
        assert receipt("bad-field")["status"] == "failed"
        conflict = request({"queries": [query("sum"), query("good-after-conflict")]})
        assert [item["status"] for item in conflict.response["queries"]] == [409, 200]
        assert conflict.response["queries"][0]["body"]["code"] == "OPERATION_CONFLICT"
        assert receipt("sum")["status"] == "succeeded", "a duplicate must not modify an existing operation"

        try: cancel("pre-canceled")
        except OperationNotFound: pass
        canceled = request({"queries": [query("pre-canceled"), query("good-after-pre-cancel")]})
        assert canceled.response["queries"][0]["body"]["code"] == "OPERATION_CANCELED"
        assert canceled.response["queries"][1]["status"] == 200

        real_builder = server.build_table_query
        def delayed_builder(connection, table_key, payload):
            if payload.get("search") == "queue-delay":
                assert receipt("queue-timeout")["status"] == "running", "pending children must register before SQL starts"
                time.sleep(0.01)
            return real_builder(connection, table_key, payload)
        with patch.object(server, "build_table_query", side_effect=delayed_builder):
            queued = request({"queries": [query("queue-first", search="queue-delay"), query("queue-timeout"), query("queue-last")]})
        assert [item["body"].get("code") for item in queued.response["queries"]] == [None, "OPERATION_TIMED_OUT", None]

        # Interrupt real DuckDB work, then run another query on the same connection.
        started = threading.Event()
        def slow_builder(connection, table_key, payload):
            if payload.get("search") == "interrupt-me":
                assert receipt("cancel-pending")["status"] == "running"
                cancel("cancel-pending")
                started.set()
                connection.execute('SELECT SUM(SIN(i)) FROM range(100000000) t(i)').fetchone()
                raise AssertionError("the slow query was not interrupted")
            return real_builder(connection, table_key, payload)
        def cancel_running():
            assert started.wait(5), "the synthetic slow query did not start"
            time.sleep(0.02)
            return cancel("cancel-running")
        with patch.object(server, "build_table_query", side_effect=slow_builder), ThreadPoolExecutor(max_workers=1) as pool:
            cancellation = pool.submit(cancel_running)
            interrupted = request({"queries": [query("cancel-running", search="interrupt-me"), query("cancel-pending"), query("after-interrupt")]})
            cancellation.result(timeout=5)
        assert [item["body"].get("code") for item in interrupted.response["queries"]] == ["OPERATION_CANCELED", "OPERATION_CANCELED", None]
        assert interrupted.response["queries"][2]["status"] == 200

        with patch.object(server, "open_connection", side_effect=RuntimeError("synthetic open failure")):
            failed = request({"queries": [query("open-fail-1"), query("open-fail-2")]})
        assert all(item["status"] == 500 and item["body"]["operation"]["status"] == "failed" for item in failed.response["queries"])

        for descriptor, expected in zip(descriptors, (35.0, 45.0)):
            current[0] = descriptor
            isolated = request({"queries": [query("scoped", userWorkspaceKey="wrong-user", workspaceKey="wrong-workspace")]})
            body = isolated.response["queries"][0]["body"]
            assert body["tableQuery"]["rows"] == [{"sum_amount": expected}]
            assert body["operation"]["userWorkspaceKey"] == descriptor.user_workspace_key
            assert body["operation"]["workspaceKey"] == descriptor.workspace_key


def test_calculated_expression_dependencies() -> None:
    """Compile shared dependencies once and execute them on disposable DuckDB data."""
    import calculated_fields as fields
    from table_query_tools import build_table_query

    with tempfile.TemporaryDirectory(prefix="abcd-formula-dependencies-", dir=ROOT / "tmp") as temporary, ExitStack() as stack:
        connections = []
        for workspace in ("one", "two"):
            database = Path(temporary) / f"{workspace}.duckdb"
            load_duckdb(ROOT).connect(str(database)).close()
            connection = stack.enter_context(workspace_database(
                WorkspaceStorageDescriptor("duckdb", database, f"formula-user-{workspace}", workspace),
                purpose="formula-dependencies-regression", project_root=ROOT,
            ))
            connection.execute('CREATE TABLE fixture (id INTEGER, amount DOUBLE, direction TEXT, "达人ID" TEXT)')
            connection.execute("INSERT INTO fixture VALUES (1, 12, '出账', '001'), (2, NULL, '入账', '002')")
            fields.ensure_calculated_field_table(connection)
            connections.append(connection)
        connection, other = connections

        def save(name, formula, *, target=connection, kind="expression", dependencies=None, enabled=1):
            target.execute('DELETE FROM "计算字段" WHERE "字段名" = ?', [name])
            target.execute('''INSERT INTO "计算字段"
                ("字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本", "依赖字段JSON", "启用", "创建时间", "更新时间")
                VALUES (?, 'fixture', ?, ?, ?, ?, ?, ?, '', '')''',
                [name, name, name, kind, formula, json.dumps(dependencies or {}), enabled])

        for name, formula in {"base": "[amount] * 2", "double": "[base] + [base]",
                              "branch": "[double] + [base]", "total": "[branch] + [double] + [base]"}.items():
            save(name, formula)
        with patch.object(fields, "parse_and_validate_formula", wraps=fields.parse_and_validate_formula) as parsing, \
             patch.object(fields, "table_columns", wraps=fields.table_columns) as columns, \
             patch.object(fields, "list_calculated_fields", wraps=fields.list_calculated_fields) as metadata:
            expression = fields.calculated_field_expression(connection, "fixture", "total")
            assert parsing.call_count == 4, "shared formulas must be parsed once per expression"
            assert metadata.call_count == 1, "dependency traversal must reuse the field map"
            assert sum(call.args[1] == "fixture" for call in columns.call_args_list) == 1
        rows = connection.execute(f'SELECT {expression} AS value FROM fixture ORDER BY id').fetchall()
        assert [row["value"] for row in rows] == [144, None]
        detail = build_table_query(connection, "fixture", {"mode": "detail", "columns": ["total"],
            "filters": [{"field": "total", "operator": "gt", "value": 100}]})
        assert detail["rows"] == [{"total": 144}] and detail["filteredRows"] == 1
        aggregate = build_table_query(connection, "fixture", {"mode": "aggregate", "measure": "total", "aggregation": "sum"})
        assert list(aggregate["rows"][0].values()) == [144]
        with patch.object(fields, "parse_and_validate_formula", wraps=fields.parse_and_validate_formula) as parsing, \
             patch.object(fields, "table_columns", wraps=fields.table_columns) as columns, \
             patch.object(fields, "list_calculated_fields", wraps=fields.list_calculated_fields) as metadata:
            assert fields.validate_calculated_fields(connection, {"fixture"}) == ([], [])
            assert parsing.call_count == 8, "each formula needs one validation and one compilation across the whole batch"
            assert metadata.call_count == 2, "one complete list and one enabled field map per table"
            assert sum(call.args[1] == "fixture" for call in columns.call_args_list) == 1

        saved_disabled = fields.upsert_expression_calculated_field(
            connection, "fixture", name="valid_disabled", formula_text="[base] + 1", enabled=False,
        )
        assert saved_disabled["enabled"] is False
        assert fields.validate_calculated_fields(connection, {"fixture"}) == ([], [])
        try:
            fields.upsert_expression_calculated_field(
                connection, "fixture", field_key="base", name="renamed_base", formula_text="[base]", enabled=False,
            )
        except ValueError as error:
            assert "字段不存在：base" in str(error)
        else:
            raise AssertionError("a disabled edit must not reference the definition it replaces")
        assert fields.calculated_field_expression(connection, "fixture", "base")

        # No compiled state survives a top-level call or crosses a connection.
        save("total", "[amount] + 1", target=other)
        assert fields.calculated_field_expression(other, "fixture", "total") != expression
        save("total", "[unknown] + 1", target=other)
        assert any("unknown" in error for error in fields.validate_calculated_fields(other, {"fixture"})[0])
        assert fields.validate_calculated_fields(connection, {"fixture"}) == ([], [])
        save("base", "[amount] * 3")
        refreshed = fields.calculated_field_expression(connection, "fixture", "total")
        assert connection.execute(f'SELECT {refreshed} FROM fixture WHERE id = 1').fetchone()[0] == 216
        save("off", "[amount]", enabled=0)
        assert fields.validate_calculated_fields(connection, {"fixture"}) == ([], [])
        save("off_dependency", "[off]", enabled=0)
        save("active_dependency_of_off", "[off]")
        save("cycle_a", "[cycle_b]")
        save("cycle_b", "[cycle_a]")
        save("self", "[self]")
        save("broken", "[unknown] + 1")
        save("invalid", "[amount] +")
        save("unsupported", "", kind="unsupported")
        save("invalid_flag", "[amount]", enabled=2)
        validation_errors, _ = fields.validate_calculated_fields(connection, {"fixture"})
        assert any("fixture.invalid_flag -> 附加字段不存在" in error for error in validation_errors)
        assert any("fixture.off_dependency -> 字段不存在：off" in error for error in validation_errors)
        assert any("fixture.active_dependency_of_off -> 字段不存在：off" in error for error in validation_errors)
        assert sum("循环依赖" in error for error in validation_errors) == 2, "one failed cycle must not poison the next root"
        for name, error in [("off", "附加字段不存在"), ("missing", "附加字段不存在"),
                            ("cycle_a", "循环依赖"), ("self", "循环依赖"),
                            ("broken", "公式无效"), ("invalid", "公式无效"), ("unsupported", "不支持")]:
            try:
                fields.calculated_field_expression(connection, "fixture", name)
            except ValueError as caught:
                assert error in str(caught), (name, caught)
            else:
                raise AssertionError(f"{name} must remain invalid")
        save("cycle_b", "[amount]")
        assert fields.calculated_field_expression(connection, "fixture", "cycle_a")
        assert all("循环依赖" not in error for error in fields.validate_calculated_fields(connection, {"fixture"})[0])

        save("signed", "", kind=fields.SIGNED_AMOUNT_FORMULA,
             dependencies={"directionField": "direction", "amountField": "amount"})
        signed = fields.calculated_field_expression(connection, "fixture", "signed")
        assert connection.execute(f'SELECT {signed} FROM fixture WHERE id = 1').fetchone()[0] == -12
        save("talent", "", kind=fields.TALENT_NICKNAME_LOOKUP_FORMULA)
        connection.execute('CREATE TABLE "达人映射" ("达人ID" TEXT, "达人昵称" TEXT, "更新时间" TEXT)')
        connection.execute('''INSERT INTO "达人映射" VALUES ('001', 'old', '2025'), ('001', 'new', '2026')''')
        with patch.object(fields, "table_columns", wraps=fields.table_columns) as columns:
            lookup = fields.calculated_field_expression(connection, "fixture", "talent")
            assert sum(call.args[1] == "达人映射" for call in columns.call_args_list) == 2
        assert connection.execute(f'SELECT {lookup} FROM fixture WHERE id = 1').fetchone()[0] == "new"
        connection.execute('ALTER TABLE fixture DROP COLUMN direction')
        assert any("signed -> direction" in error for error in fields.validate_calculated_fields(connection, {"fixture"})[0])
        try:
            fields.calculated_field_expression(connection, "fixture", "signed")
        except ValueError as caught:
            assert "依赖缺失" in str(caught)
        else:
            raise AssertionError("removed columns must be observed by the next compilation")


def test_json_response_transport() -> None:
    """Exercise production serialization over an isolated HTTP/1.1 socket, without a database."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import dashboard_server as server

    payloads = [
        {"rows": [{"中文字段": "  保留 空格\n与引号\"和表情😀", "value": None, "zero": 0,
                   "enabled": False, "negative": -12.5}], "nested": {"list": [1, "two", True]}},
        {"error": "字段不存在：合计", "ok": False},
        {"rows": [], "totalRows": 0},
    ]

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        send_json = server.DashboardHandler.send_json
        def do_GET(self):
            index = int(self.path[1:])
            self.send_json(payloads[index], status=400 if index == 1 else 200)
        def log_message(self, *args): pass

    with patch.object(server, "active_user_workspace_key", return_value="synthetic-user"), \
         patch.object(server, "active_workspace_key", return_value="synthetic-workspace"), \
         ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http_server:
        worker = threading.Thread(target=http_server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        try:
            with closing(http.client.HTTPConnection("127.0.0.1", http_server.server_port, timeout=3)) as client:
                for index, payload in enumerate(payloads):
                    client.request("GET", f"/{index}")
                    response = client.getresponse()
                    body = response.read()
                    assert json.loads(body) == payload, "values and string whitespace must survive serialization"
                    assert response.status == (400 if index == 1 else 200)
                    assert int(response.getheader("Content-Length")) == len(body), "length must count UTF-8 bytes"
                    assert len(body) < len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                    assert response.getheader("Content-Type") == "application/json; charset=utf-8"
                    assert response.getheader("Cache-Control") == "no-store"
                    assert response.getheader("X-ABCD-Service") == "ABCD"
                    assert response.getheader("X-BI-User-Workspace-Key") == "synthetic-user"
                    assert response.getheader("X-BI-Workspace-Key") == "synthetic-workspace"
        finally:
            http_server.shutdown()
            worker.join(timeout=3)
            assert not worker.is_alive()


def test_temporary_server_drains_requests() -> None:
    import dashboard_server as server

    workers = []
    handle = server.DashboardHttpServer.process_request_thread

    def observe(instance, request, address):
        workers.append((threading.current_thread(), instance.block_on_close))
        return handle(instance, request, address)

    with temporary_benchmark_project("abcd-http-drain-") as project:
        with (
            patch.object(server.DashboardHttpServer, "process_request_thread", observe),
            temporary_dashboard_server(project, project / "control.sqlite") as origin,
        ):
            endpoint = urlsplit(origin)
            with closing(http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=5)) as client:
                client.request("GET", "/api/app-bootstrap", headers=DEFAULT_SCOPE_HEADERS)
                response = client.getresponse()
                response.read()
                assert response.status == 200
        assert workers and all(block and not t.daemon and not t.is_alive() for t, block in workers)


def test_workspace_native_json_payload() -> None:
    from scripts.lib.regression_fixtures import ensure_fixture_catalog_tables
    from workspace_registry import DEFAULT_WORKSPACE_DATABASE_PATH
    from workspace_schema import NAV_TABLE

    expected = {"day": "2026-03-01", "amount": "12345678901234.12000000", "seen_at": "2026-03-01 06:07:08.123456"}
    with (
        temporary_benchmark_project("abcd-native-json-") as project,
        patch("bi_metadata.LLM_PROJECT_ROOT", project),
        temporary_dashboard_server(project, project / "control.sqlite") as origin,
    ):
        descriptor = WorkspaceStorageDescriptor(
            "duckdb", project / DEFAULT_WORKSPACE_DATABASE_PATH, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
        )
        with workspace_database(descriptor, project_root=ROOT) as connection:
            ensure_fixture_catalog_tables(connection)
            connection.execute("CREATE TABLE calendar (id INTEGER, day DATE, amount DECIMAL(22,8), seen_at TIMESTAMP)")
            connection.execute(
                "INSERT INTO calendar VALUES (1, DATE '2026-03-01', 12345678901234.12000000, "
                "TIMESTAMP '2026-03-01 06:07:08.123456')",
            )
            connection.execute(
                f'INSERT INTO "{NAV_TABLE}" ("模块键", "模块名称", "模块类型", "数据表键", "创建时间", "更新时间") VALUES (?, ?, ?, ?, ?, ?)',
                ("calendar", "Calendar", "table", "calendar", "fixed", "fixed"),
            )
            connection.commit()

        address = urlsplit(origin)
        with closing(http.client.HTTPConnection(address.hostname, address.port, timeout=5)) as client:
            for path in ("/api/app-bootstrap", "/api/dashboard-data"):
                client.request("GET", path, headers=DEFAULT_SCOPE_HEADERS)
                response = client.getresponse()
                assert response.status == 200, path
                assert response.getheader("X-BI-User-Workspace-Key") == DEFAULT_USER_WORKSPACE_KEY
                assert response.getheader("X-BI-Workspace-Key") == DEFAULT_WORKSPACE_KEY
                payload = json.loads(response.read())
                sample = payload.get("dashboardData", payload)["tableData"]["calendar"][0]
                assert {key: sample[key] for key in expected} == expected, sample

        detail = {"tableKey": "calendar", "mode": "detail", "columns": list(expected)}
        aggregate = {"tableKey": "calendar", "mode": "aggregate", "aggregation": "count", "groupFields": ["day"]}
        result = request_json(origin, "/api/table-query", detail, 5)["tableQuery"]
        assert result["rows"] == [expected], result
        batch = request_json(origin, "/api/table-query", {"queries": [
            {**aggregate, "operationKey": "native-group"},
            {"tableKey": "calendar", "mode": "aggregate", "aggregation": "count", "operationKey": "native-total"},
        ]}, 5)["queries"]
        assert [item["status"] for item in batch] == [200, 200], batch
        grouped = batch[0]["body"]["tableQuery"]
        assert grouped["rows"] == [{"day": expected["day"], grouped["metricName"]: 1}], grouped
        total = batch[1]["body"]["tableQuery"]
        assert total["rows"] == [{total["metricName"]: 1}], total


def test_table_query_unsupported_wire_value() -> None:
    import dashboard_server as server
    from workspace_registry import DEFAULT_WORKSPACE_DATABASE_PATH

    with (
        temporary_benchmark_project("abcd-query-wire-") as project,
        patch("bi_metadata.LLM_PROJECT_ROOT", project),
        temporary_dashboard_server(project, project / "control.sqlite") as origin,
    ):
        descriptor = WorkspaceStorageDescriptor(
            "duckdb", project / DEFAULT_WORKSPACE_DATABASE_PATH, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
        )
        with workspace_database(descriptor, project_root=ROOT) as connection:
            connection.execute("CREATE TABLE table_wire_fixture (id BIGINT, label TEXT, value BLOB)")
            connection.execute("INSERT INTO table_wire_fixture VALUES (1, 'synthetic', ?)", (b"synthetic-private-blob",))
            connection.commit()

        def request(route, payload=None):
            address = urlsplit(origin)
            with closing(http.client.HTTPConnection(address.hostname, address.port, timeout=5)) as client:
                client.request(
                    "GET" if payload is None else "POST", route,
                    body=None if payload is None else json.dumps(payload),
                    headers={"Content-Type": "application/json", **DEFAULT_SCOPE_HEADERS},
                )
                response = client.getresponse()
                raw = response.read()
                decoded = json.loads(raw)
                assert int(response.getheader("Content-Length")) == len(raw)
                assert raw == json.dumps(decoded, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                return response.status, decoded

        base = {"tableKey": "table_wire_fixture"}
        aggregate = {**base, "mode": "aggregate", "aggregation": "count", "groupFields": ["value"]}
        bad_queries = [
            {**base, "mode": "detail", "operationKey": "wire-bad-detail"},
            {**aggregate, "operationKey": "wire-bad-group"},
            {**aggregate, "operationKey": "wire-bad-group-retry"},
        ]
        rejected = {}
        for query in bad_queries:
            status, body = request("/api/table-query", query)
            assert status == 500 and body["operation"]["status"] == "failed"
            rejected[query["operationKey"]] = body["operation"]["result"]
        assert server.TABLE_QUERY_CACHE.size == 0

        good = {**aggregate, "groupFields": ["label"]}
        status, batch = request("/api/table-query", {"queries": [
            {**good, "operationKey": "wire-good-first"},
            {**aggregate, "operationKey": "wire-bad-batch"},
            {**good, "operationKey": "wire-good-last"},
        ]})
        assert status == 200 and [entry["status"] for entry in batch["queries"]] == [200, 500, 200]
        assert list(batch) == ["queries"] and all(list(entry) == ["status", "body"] for entry in batch["queries"])
        for index in (0, 2):
            parts = batch["queries"][index]["body"]
            assert list(parts) == ["tableQuery", "operation"]
            assert list(parts["tableQuery"])[-2:] == ["cache", "queryReceipt"]
            assert parts["operation"]["status"] == "succeeded"
            assert parts["tableQuery"]["rows"][0]["label"] == "synthetic"
        rejected["wire-bad-batch"] = batch["queries"][1]["body"]["operation"]["result"]
        status, diagnostics = request("/api/query-diagnostics")
        assert status == 200 and diagnostics["total"] == 6 and diagnostics["failed"] == 4
        assert {
            event["details"]["requestId"]: event["details"]
            for event in diagnostics["recent"] if event["status"] == "failed"
        } == rejected
        for operation_key, query_receipt in rejected.items():
            assert query_receipt["requestId"] == operation_key and query_receipt["cacheHit"] is False
            status, latest = request("/api/operations/" + operation_key)
            assert status == 200 and latest["operation"]["status"] == "failed"
            assert latest["operation"]["result"] == query_receipt
        assert "synthetic-private-blob" not in json.dumps(diagnostics)

        operation_key = "wire-cancel-after-encode"
        encoded = threading.Event()
        release = threading.Event()
        encode = server._encode_response_json

        def pause_after_encoding(payload):
            data = encode(payload)
            if payload.get("queryReceipt", {}).get("requestId") == operation_key:
                encoded.set()
                assert release.wait(4)
            return data

        with patch.object(server, "_encode_response_json", new=pause_after_encoding), ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(request, "/api/table-query", {**good, "limit": 1, "operationKey": operation_key})
            try:
                assert encoded.wait(4)
                status, cancel = request("/api/operations/" + operation_key + "/cancel", {})
                assert status == 200 and cancel["operation"]["cancelRequested"] is True
            finally:
                release.set()
            status, canceled = pending.result(timeout=4)
        assert status == 409 and canceled["code"] == "OPERATION_CANCELED"
        assert canceled["operation"]["status"] == "canceled"
        status, diagnostics = request("/api/query-diagnostics")
        assert status == 200 and diagnostics["total"] == 7 and diagnostics["failed"] == 4
        assert [event["status"] for event in diagnostics["recent"] if event["details"].get("requestId") == operation_key] == ["canceled"]


def test_benchmark_temporary_project() -> None:
    previous_temp_root = tempfile.gettempdir()
    with temporary_benchmark_project("abcd-benchmark-root-") as project_root:
        assert project_root.parent == TMP_ROOT
        assert Path(tempfile.gettempdir()) == project_root
    assert tempfile.gettempdir() == previous_temp_root
    assert not project_root.exists()


def test_benchmark_summary() -> None:
    results = [
        {
            "chain": "product-api",
            "rows": 100,
            "batchRows": 5000,
            "totalSeconds": total,
            "peakWorkingSetMB": peak,
            "withinBudget": True,
            "correctness": {"rowsMatch": True},
            "steps": [{"name": "import-orders", "durationMs": duration, "rowsPerSecond": throughput}],
        }
        for total, peak, duration, throughput in (
            (2.0, 70.0, 100.0, 1000.0),
            (2.2, 72.0, 120.0, 900.0),
            (2.1, 71.0, 110.0, 950.0),
        )
    ]
    summary = summarize_results(results)[0]
    assert_true(summary["runs"] == 3, "benchmark summary should retain the repeat count")
    assert_true(summary["totalMedianSeconds"] == 2.1, "benchmark summary should use the median")
    assert_true(summary["totalMinSeconds"] == 2.0 and summary["totalMaxSeconds"] == 2.2, "benchmark summary should retain the range")
    assert_true(summary["peakWorkingSetMaxMB"] == 72.0, "benchmark summary should retain peak memory")
    assert_true(summary["steps"][0]["rowsPerSecondMedian"] == 950.0, "step summary should retain median throughput")

    shape = build_query_shape({
        "mode": "aggregate",
        "filters": [{"field": "customer_secret", "operator": "=", "value": "private-value"}],
        "groupFields": [{"field": "sku"}],
        "search": "sensitive search",
        "aggregation": "sum",
    })
    assert_true("customer_secret" not in json.dumps(shape) and "private-value" not in json.dumps(shape), "query shapes must not retain fields or values")
    assert_true(shape["filterOperators"] == {"equals": 1}, "query shapes should recognize equality aliases")
    receipt = build_query_receipt(
        request_id="request-1",
        duration_ms=12.345,
        cache_hit=True,
        result={"totalRows": 10, "filteredRows": 4, "rows": [{"value": 1}]},
        query_shape=shape,
    )
    assert_true(receipt["inputRows"] == 10 and receipt["filteredRows"] == 4 and receipt["outputRows"] == 1, "query receipts should expose row reconciliation")
    relationship_shape = build_query_shape({
        "filters": [
            {"field": "status", "operator": "!=", "value": "private-value"},
            {"field": "owner", "operator": "NOT_EMPTY", "value": ""},
            {"field": "owner", "operator": "unknown", "value": "private-value"},
        ],
        "groupFields": [{"side": "left", "field": "sku"}],
        "aggregation": "match-rate",
    }, kind="relationship")
    assert_true(
        relationship_shape["filterOperators"] == {"notEmpty": 1, "notEquals": 1, "other": 1}
        and relationship_shape["aggregation"] == "match-rate",
        "query shapes should preserve supported request enums",
    )
    relationship_receipt = build_query_receipt(
        request_id="relationship-1",
        duration_ms=8,
        cache_hit=False,
        result={"inputRows": 12, "filteredRows": 7, "rows": [{"match": 0.5}]},
        query_shape=relationship_shape,
    )
    assert_true(
        relationship_receipt["inputRows"] == 12
        and relationship_receipt["filteredRows"] == 7
        and relationship_receipt["outputRows"] == 1,
        "relationship receipts should retain populated row counts",
    )


def test_index_dry_run_plan() -> None:
    temp_base = ROOT / "tmp"
    temp_base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-index-plan-duckdb-", dir=temp_base) as temporary:
        database = Path(temporary) / "index-plan.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "user-a", "sandbox-a")
        with workspace_database(
            descriptor,
            purpose="index-plan-regression",
            project_root=ROOT,
        ) as connection:
            connection.execute('CREATE TABLE "table_test" ("id" INTEGER, "amount" DOUBLE)')
            plan = plan_recommended_index(connection, "table_test", "amount")
            assert_true(plan.preview()["willCreate"] is True, "new index plan should report willCreate")
            assert_true(
                not database_index_exists(connection, plan.index_name),
                "dry-run planning must not create an index",
            )
            with patch.object(connection, "execute", wraps=connection.execute) as planned_write:
                created = plan.apply(connection)
            assert_true(planned_write.call_count == 1, "an already validated index plan only executes its DDL")
            assert_true(created["created"] is True, "confirmed index creation should report created")
            second_plan = plan_recommended_index(connection, "table_test", "amount")
            assert_true(second_plan.exists and not second_plan.preview()["willCreate"], "existing index should be reusable")


def test_operation_registry_scope_and_terminal_states() -> None:
    registry = OperationRegistry(max_entries=16, retention_seconds=60)
    subject = {"actor": "owner-a", "role": "owner"}
    context = registry.begin(
        "same-key", "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
    )
    receipt = context.public()
    assert_true(OPERATION_RECEIPT_FIELDS.issubset(receipt), f"operation receipt contract changed: {receipt}")
    assert_true(receipt["status"] == "running" and receipt["error"] is None, "new operations must start running without an error")
    assert_true(OperationValidationError.code == "OPERATION_INVALID", "validation error code is a compatibility contract")
    assert_true(OperationConflict.code == "OPERATION_CONFLICT", "conflict error code is a compatibility contract")
    assert_true(OperationNotFound.code == "OPERATION_NOT_FOUND", "not-found error code is a compatibility contract")
    assert_true(OperationCanceled.code == "OPERATION_CANCELED", "canceled error code is a compatibility contract")
    assert_true(OperationTimedOut.code == "OPERATION_TIMED_OUT", "timeout error code is a compatibility contract")
    try:
        registry.begin(
            "invalid key", "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
        )
        raise AssertionError("invalid operation keys must fail closed")
    except OperationValidationError as error:
        assert_true(error.code == "OPERATION_INVALID", "invalid operation keys must use the stable error code")
    try:
        registry.begin(
            "same-key", "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
        )
        raise AssertionError("duplicate operationKey in one scope must be rejected")
    except OperationConflict:
        pass

    sibling = registry.begin(
        "same-key", "user-a", "sandbox-b", "table-query", timeout_seconds=5, **subject,
    )
    assert_true(sibling.public()["workspaceKey"] == "sandbox-b", "the same key should be isolated by sandbox")
    try:
        registry.get("user-b", "sandbox-a", "same-key", **subject)
        raise AssertionError("cross-user operation lookup must not be visible")
    except OperationNotFound:
        pass

    tombstone_registry = OperationRegistry(
        max_entries=16,
        retention_seconds=60,
        pre_cancel_ttl_seconds=0.1,
        max_pre_cancel_tombstones=16,
    )
    for index in range(20):
        try:
            tombstone_registry.cancel("user-a", "sandbox-a", f"pre-cancel-{index}", **subject)
            raise AssertionError("canceling an unregistered operation must retain the not-found protocol")
        except OperationNotFound:
            pass
    assert_true(
        len(tombstone_registry._pre_cancel_tombstones) == 16,
        "pre-cancel tombstones must stay within their configured capacity",
    )
    evicted = tombstone_registry.begin(
        "pre-cancel-0", "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
    )
    assert_true(evicted.public()["status"] == "running", "oldest pre-cancel tombstones should be evicted first")
    evicted.succeed()
    retained = tombstone_registry.begin(
        "pre-cancel-19", "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
    )
    assert_true(retained.public()["status"] == "canceled", "retained pre-cancel tombstones must stop later registration")
    try:
        tombstone_registry.cancel("user-a", "sandbox-a", "pre-cancel-expiring", **subject)
        raise AssertionError("canceling an unregistered operation must retain the not-found protocol")
    except OperationNotFound:
        pass
    time.sleep(0.12)
    expired = tombstone_registry.begin(
        "pre-cancel-expiring", "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
    )
    assert_true(expired.public()["status"] == "running", "expired pre-cancel tombstones must not block later requests")
    expired.succeed()

    other_subject = {"actor": "editor-b", "role": "editor"}
    try:
        registry.get("user-a", "sandbox-a", "same-key", **other_subject)
        raise AssertionError("cross-subject operation lookup must not be visible")
    except OperationNotFound:
        pass
    try:
        registry.cancel("user-a", "sandbox-a", "same-key", **other_subject)
        raise AssertionError("cross-subject operation cancel must fail closed")
    except OperationNotFound:
        pass
    assert_true(not context.public()["cancelRequested"], "cross-subject cancel must not mutate the owner task")

    subject_tombstones = OperationRegistry(max_entries=16, retention_seconds=60)
    try:
        subject_tombstones.cancel("user-a", "sandbox-a", "subject-pre-cancel", **other_subject)
    except OperationNotFound:
        pass
    owner_after_editor_cancel = subject_tombstones.begin(
        "subject-pre-cancel",
        "user-a",
        "sandbox-a",
        "table-query",
        timeout_seconds=5,
        **subject,
    )
    assert_true(
        owner_after_editor_cancel.public()["status"] == "running",
        "one subject's pre-cancel tombstone must not cancel another subject",
    )
    owner_after_editor_cancel.succeed()

    context.set_cancelable(False, stage="finalizing", message="正在完成写入")
    ignored_cancel = registry.cancel("user-a", "sandbox-a", "same-key", **subject)
    assert_true(not ignored_cancel["cancelRequested"], "finalizing operations must not claim cancellation")
    assert_true(context.succeed()["status"] == "succeeded", "finalizing operation should complete normally")
    sibling.succeed()

    timed = registry.begin(
        "timeout", "user-a", "sandbox-a", "table-query", timeout_seconds=0.1, **subject,
    )
    time.sleep(0.12)
    try:
        timed.check_canceled()
        raise AssertionError("expired operation must stop")
    except OperationTimedOut as error:
        receipt = timed.fail(error, result={"timedOut": True, "queryShape": {"mode": "detail"}})
    assert_true(receipt["status"] == "timed-out", "timeout should produce a terminal receipt")
    assert_true(receipt["result"]["timedOut"] is True, "terminal receipts should retain redacted query diagnostics")
    assert_true(
        receipt["error"]["code"] == "OPERATION_TIMED_OUT"
        and receipt["error"]["message"] == "操作超时，已停止执行"
        and receipt["error"]["retryable"] is True,
        "timeout error shape must stay compatible and structured",
    )


def test_unified_operation_lifecycle_protocol() -> None:
    registry = OperationRegistry(max_entries=16, retention_seconds=60)
    spec = TaskSpec.create(
        operation_key="queued-task",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.plan-analysis",
        payload={"prompt": "test"},
        timeout_seconds=5,
        backend_policy="thread",
        request_id="request-1",
        context_digest="sha256:context-a",
        actor="owner-a",
        role="owner",
    )
    context, created = registry.submit(spec)
    duplicate, duplicate_created = registry.submit(TaskSpec.create(
        operation_key="retry-with-another-key",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.plan-analysis",
        payload={"prompt": "test"},
        timeout_seconds=5,
        backend_policy="thread",
        request_id="request-1",
        context_digest="sha256:context-b",
        actor="owner-a",
        role="owner",
    ))
    assert_true(created and not duplicate_created, "requestId retry must be idempotent")
    assert_true(duplicate.operation_key == context.operation_key, "idempotent retry must return the original task")
    cross_actor, cross_actor_created = registry.submit(TaskSpec.create(
        operation_key="retry-cross-actor",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.plan-analysis",
        payload={"prompt": "test"},
        request_id="request-1",
        actor="editor-b",
        role="editor",
    ))
    assert_true(
        cross_actor_created and cross_actor.operation_key == "retry-cross-actor",
        "requestId must be isolated by exact actor+role subject",
    )
    for conflicting_spec in (
        TaskSpec.create(
            operation_key="retry-cross-payload",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="web-agent.plan-analysis",
            payload={"prompt": "different"},
            request_id="request-1",
            actor="owner-a",
            role="owner",
        ),
    ):
        try:
            registry.submit(conflicting_spec)
            raise AssertionError("requestId must not cross actor, role, or payload intents")
        except OperationConflict:
            pass
    queued = context.public()
    assert_true(queued["schema"] == "abcd-operation-receipt/v1" and queued["status"] == "queued", "submitted tasks must expose the unified queued receipt")
    assert_true(
        queued["scope"] == {
            "userWorkspaceKey": "user-a",
            "workspaceKey": "sandbox-a",
            "actor": "owner-a",
            "role": "owner",
        },
        "unified receipts must retain workspace and subject scopes",
    )
    assert_true(context.events()[0]["type"] == "queued", "submitted tasks must emit a queued event")
    context.start()
    context.progress("planning", 40, "正在规划", {"candidateCount": 2})

    completed = threading.Event()

    def finish_task() -> None:
        time.sleep(0.02)
        context.succeed({"ok": True})
        completed.set()

    thread = threading.Thread(target=finish_task)
    thread.start()
    receipt = context.wait(timeout=1)
    thread.join(timeout=1)
    assert_true(completed.is_set() and receipt["status"] == "succeeded", "wait must return the terminal receipt")
    events = context.events()
    assert_true([item["sequence"] for item in events] == list(range(1, len(events) + 1)), "operation event sequence must be monotonic")
    assert_true([item["type"] for item in events] == ["queued", "started", "progress", "succeeded"], f"unexpected lifecycle events: {events}")

    queued_cancel, _ = registry.submit(TaskSpec.create(
        operation_key="queued-cancel",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.plan-analysis",
        timeout_seconds=5,
        request_id="request-cancel",
        actor="owner-a",
        role="owner",
    ))
    canceled = registry.cancel(
        "user-a", "sandbox-a", queued_cancel.operation_key, actor="owner-a", role="owner",
    )
    assert_true(canceled["status"] == "canceled" and canceled["cancelRequested"], "queued cancellation must finish immediately")
    assert_true(queued_cancel.wait(timeout=0.1)["status"] == "canceled", "wait must return an already canceled task")

    waiting, _ = registry.submit(TaskSpec.create(
        operation_key="wait-timeout",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.plan-analysis",
        timeout_seconds=5,
        actor="owner-a",
        role="owner",
    ))
    try:
        waiting.wait(timeout=0.01)
        raise AssertionError("wait timeout must fail with a structured timeout")
    except OperationTimedOut as error:
        assert_true(error.details["operationKey"] == "wait-timeout", "wait timeout must identify the task")
    registry.cancel(
        "user-a", "sandbox-a", waiting.operation_key, actor="owner-a", role="owner",
    )


def test_duckdb_interrupt_stays_with_the_attached_query() -> None:
    registry = OperationRegistry()
    scope = "user-a", "sandbox-a"
    subject = {"actor": "owner-a", "role": "owner"}
    old_query = registry.begin("first_shared_query", *scope, "table-query", timeout_seconds=8, **subject)
    new_query = registry.begin("second_shared_query", *scope, "table-query", timeout_seconds=8, **subject)
    first_attached = threading.Event()
    release_first = threading.Event()
    first_exiting = threading.Event()
    interrupt_pending = threading.Event()
    release_interrupt = threading.Event()
    second_started = threading.Event()
    release_second = threading.Event()

    with tempfile.TemporaryDirectory(prefix="shared-query-interrupt-", dir=TMP_ROOT) as temporary:
        database = Path(temporary) / "query.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)

        def query_gate(value: int) -> int:
            second_started.set()
            assert release_second.wait(5)
            return value

        def run_shared_queries() -> int:
            with workspace_database(descriptor, project_root=ROOT, purpose="query-cancel-regression") as connection:
                connection.raw_connection.create_function("query_gate", query_gate, side_effects=True)
                interrupt = connection.interrupt

                def delayed_interrupt() -> None:
                    interrupt_pending.set()
                    assert release_interrupt.wait(5)
                    interrupt()

                with patch.object(connection, "interrupt", side_effect=delayed_interrupt):
                    with old_query.database_connection(connection):
                        assert connection.execute("SELECT 1").fetchone()[0] == 1
                        first_attached.set()
                        assert release_first.wait(5)
                        first_exiting.set()
                    with new_query.database_connection(connection):
                        return connection.execute(
                            "SELECT SUM(query_gate(i)) FROM range(32) AS sample(i)",
                        ).fetchone()[0]

        with ThreadPoolExecutor(max_workers=3) as executor:
            queries = executor.submit(run_shared_queries)
            try:
                assert first_attached.wait(4)
                cancel = executor.submit(registry.cancel, *scope, old_query.operation_key, **subject)
                assert interrupt_pending.wait(4)
                release_first.set()
                assert first_exiting.wait(4)
                current = executor.submit(old_query.public).result(timeout=2)
                assert current["status"] == "canceling", "the pending interrupt must not hold the registry lock"
                assert not second_started.wait(0.5), "the next query reused a connection with a pending interrupt"
                release_interrupt.set()
                assert cancel.result(timeout=4)["status"] == "canceling"
                release_second.set()
                assert queries.result(timeout=5) == 496
            finally:
                release_first.set()
                release_interrupt.set()
                release_second.set()


def test_duckdb_cancel_and_import_rollback() -> float:
    registry = OperationRegistry(max_entries=16, retention_seconds=60)
    subject = {"actor": "owner-a", "role": "owner"}
    rejected = registry.begin(
        "reject-sqlite-cancel", "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
    )
    with closing(sqlite3.connect(":memory:")) as unsupported_connection:
        try:
            with rejected.database_connection(unsupported_connection):
                pass
            raise AssertionError("operation cancellation must reject SQLite connections")
        except OperationValidationError as error:
            rejected.fail(error)
    assert_true(rejected.public()["status"] == "failed", "SQLite cancellation connection must fail closed")
    temp_base = ROOT / "tmp"
    temp_base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-duckdb-cancel-", dir=temp_base) as temporary:
        query_database = Path(temporary) / "query.duckdb"
        load_duckdb(ROOT).connect(str(query_database)).close()
        query_descriptor = WorkspaceStorageDescriptor(
            "duckdb", query_database, "user-a", "sandbox-a",
        )
        def check_cancel(key: str, before_execute: bool) -> float:
            query = registry.begin(
                key, "user-a", "sandbox-a", "table-query", timeout_seconds=5, **subject,
            )
            query_ready = threading.Event()
            start_sql = threading.Event()
            query_errors: list[Exception] = []

            def run_query() -> None:
                try:
                    with workspace_database(
                        query_descriptor,
                        read_only=True,
                        purpose="operation-cancel-regression",
                        project_root=ROOT,
                    ) as connection:
                        with query.database_connection(connection):
                            query_ready.set()
                            if before_execute:
                                assert_true(start_sql.wait(2), "cancel must return before the delayed SQL starts")
                            connection.execute(
                                "SELECT SUM(sin(CAST(i AS DOUBLE))) FROM range(1000000000) AS values(i)"
                            ).fetchone()
                    query.succeed()
                except Exception as error:
                    query_errors.append(error)
                    query.fail(error)

            query_thread = threading.Thread(target=run_query)
            query_thread.start()
            assert_true(query_ready.wait(2), "long query should attach its DuckDB connection")
            cancel_started = time.perf_counter()
            registry.cancel("user-a", "sandbox-a", key, **subject)
            start_sql.set()
            query_thread.join(timeout=5)
            query_cancel_ms = (time.perf_counter() - cancel_started) * 1000
            assert_true(not query_thread.is_alive(), "cancel should interrupt the server-side DuckDB query")
            assert_true(any(isinstance(error, OperationCanceled) for error in query_errors), "query should report canceled")
            assert_true(query.public()["status"] == "canceled", "query cancellation should be terminal")

            return query_cancel_ms

        query_cancel_ms = check_cancel("long-query", False)
        check_cancel("cancel-before-execute", True)

        database = Path(temporary) / "import.duckdb"
        create_regression_database(database)
        import_descriptor = WorkspaceStorageDescriptor(
            "duckdb", database, "user-a", "sandbox-a",
        )
        upload = Path(temporary) / "rollback.csv"
        upload.write_text("value\nfirst\nsecond\n", encoding="utf-8")
        staging_table = "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa"
        import_engine = workspace_store(import_descriptor, project_root=ROOT).import_engine()
        audit_spec = AuditEventSpec(
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            source="frontend",
            object_type="data-source-import",
            object_key="rows",
            action="append",
            request_key="staged-append-rollback",
            **subject,
        )
        write_fault = RuntimeError("synthetic fault after staged append")

        def fail_after_staged_write(connection) -> None:
            result = execute_staged_import(
                connection,
                staging_table=staging_table,
                filename=upload.name,
                action="append",
                table_key="rows",
                request_key=audit_spec.request_key,
                include_recommendations=False,
            )
            assert_true(result["insertedRows"] == 2 and result["jobKey"], "staged append must write rows and a receipt")
            assert_true(
                connection.execute('SELECT COUNT(*) FROM "rows"').fetchone()[0] == 2,
                "both appended rows must be visible inside the audit transaction before the fault",
            )
            receipt_count = connection.execute(
                f'SELECT COUNT(*) FROM {quote_identifier(IMPORT_JOB_TABLE)} WHERE "任务键" = ?',
                (result["jobKey"],),
            ).fetchone()[0]
            assert_true(receipt_count == 1, "the staged import receipt must exist before the fault")
            raise write_fault

        with workspace_database(
            import_descriptor,
            purpose="staged-append-rollback",
            project_root=ROOT,
        ) as connection:
            connection.execute('CREATE TABLE "rows" ("value" VARCHAR)')
            stage_uploaded_table(connection, staging_table, upload.name, upload, import_engine=import_engine)
            connection.commit()
            try:
                run_audited_mutation(connection, audit_spec, fail_after_staged_write)
            except RuntimeError as error:
                assert_true(error is write_fault, f"audit rollback replaced its original fault: {error}")
            else:
                raise AssertionError("the staged append audit transaction must fail after the write")
            assert_true(not connection.in_transaction, "the audit owner must roll back before the connection closes")

        with workspace_database(
            import_descriptor,
            read_only=True,
            purpose="staged-append-rollback-verify",
            project_root=ROOT,
        ) as verify:
            count = verify.execute('SELECT COUNT(*) FROM "rows"').fetchone()[0]
            import_count = verify.execute(f"SELECT COUNT(*) FROM {quote_identifier(IMPORT_JOB_TABLE)}").fetchone()[0]
            stage_count = verify.execute(f"SELECT COUNT(*) FROM {quote_identifier(staging_table)}").fetchone()[0]
            assert_true(count == 0 and import_count == 0, "failed staged append must roll back its rows and import receipt")
            assert_true(not list_audit_events(verify), "failed staged append must leave no success audit")
            assert_true(stage_count == 2, "rollback must preserve the committed staging rows")
        return query_cancel_ms


def test_operation_http_cancel_route() -> None:
    with tempfile.TemporaryDirectory(prefix="abcd-operation-http-", dir=TMP_ROOT) as temporary:
        project_root = Path(temporary)
        database = project_root / "main.sqlite"
        with temporary_dashboard_server(project_root, database, storage_engine="duckdb") as base_url:
            import dashboard_server

            context = dashboard_server.OPERATION_REGISTRY.begin(
                "http-cancel",
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                "table-query",
                timeout_seconds=5,
                actor="local-owner",
                role="owner",
            )
            ready = threading.Event()

            def run_query() -> None:
                try:
                    with dashboard_server.open_connection(
                        read_only=True,
                        purpose="operation-http-cancel-regression",
                    ) as connection:
                        with context.database_connection(connection):
                            ready.set()
                            connection.execute(
                                "SELECT SUM(sin(CAST(i AS DOUBLE))) "
                                "FROM range(1000000000) AS values(i)"
                            ).fetchone()
                    context.succeed()
                except Exception as error:
                    context.fail(error)

            thread = threading.Thread(target=run_query)
            thread.start()
            assert_true(ready.wait(2), "HTTP cancellation fixture should start its DuckDB query")
            cancel_response = request_json(
                base_url,
                "/api/operations/http-cancel/cancel",
                {},
                5,
            )
            assert_true(
                cancel_response["operation"]["status"] in {"canceling", "canceled"},
                "cancel endpoint should acknowledge server-side cancellation",
            )
            thread.join(timeout=5)
            assert_true(not thread.is_alive(), "HTTP cancel should interrupt the attached DuckDB query")

            target = urlsplit(base_url)
            connection = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
            try:
                connection.request("GET", "/api/operations/http-cancel", headers=DEFAULT_SCOPE_HEADERS)
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
            finally:
                connection.close()
            assert_true(response.status == 200, "operation receipt endpoint should be readable")
            assert_true(payload["operation"]["status"] == "canceled", "HTTP receipt should expose the terminal state")

            connection = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
            try:
                connection.request("GET", "/api/operations/pending-registration", headers=DEFAULT_SCOPE_HEADERS)
                pending_response = connection.getresponse()
                pending_payload = json.loads(pending_response.read().decode("utf-8"))
            finally:
                connection.close()
            assert_true(
                pending_response.status == 200,
                "receipt polling before operation registration must not create an HTTP/network error",
            )
            assert_true(
                pending_payload == {"operation": None, "pendingRegistration": True},
                "missing receipt polling should expose an explicit pending-registration state",
            )

            connection = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
            try:
                missing_body = b"{}"
                connection.request(
                    "POST",
                    "/api/operations/not-started/cancel",
                    body=missing_body,
                    headers={"Content-Type": "application/json", "Content-Length": str(len(missing_body)), **DEFAULT_SCOPE_HEADERS},
                )
                missing_response = connection.getresponse()
                missing_payload = json.loads(missing_response.read().decode("utf-8"))
                connection.request("GET", "/api/operations/http-cancel", headers=DEFAULT_SCOPE_HEADERS)
                followup_response = connection.getresponse()
                followup_payload = json.loads(followup_response.read().decode("utf-8"))
            finally:
                connection.close()
            assert_true(missing_response.status == 200, "cancel should be idempotent before operation registration")
            assert_true(
                missing_payload == {"operation": None, "cancelAccepted": True, "pendingRegistration": True},
                "missing cancellation should acknowledge a scoped pre-cancel reservation",
            )
            assert_true(
                followup_response.status == 200 and followup_payload["operation"]["status"] == "canceled",
                "cancel should consume its optional body so the HTTP/1.1 connection remains reusable",
            )

            pre_canceled = dashboard_server.OPERATION_REGISTRY.begin(
                "not-started",
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                "table-query",
                timeout_seconds=5,
                actor="local-owner",
                role="owner",
            )
            pre_canceled_receipt = pre_canceled.public()
            assert_true(
                pre_canceled_receipt["status"] == "canceled"
                and pre_canceled_receipt["cancelRequested"] is True
                and pre_canceled_receipt["error"]["code"] == "OPERATION_CANCELED",
                "an operation registered after its cancel request must enter the canceled terminal state",
            )
            business_body_executed = False
            try:
                pre_canceled.progress("executing", 10, "不应执行")
                business_body_executed = True
            except OperationCanceled:
                pass
            assert_true(not business_body_executed, "pre-canceled operations must stop before business execution")

            isolated = dashboard_server.OPERATION_REGISTRY.begin(
                "not-started",
                DEFAULT_USER_WORKSPACE_KEY,
                "other-sandbox",
                "table-query",
                timeout_seconds=5,
                actor="local-owner",
                role="owner",
            )
            assert_true(isolated.public()["status"] == "running", "pre-cancel tombstones must remain workspace-scoped")
            isolated.succeed()
            assert_query_stops_before_progress(base_url)


def assert_query_stops_before_progress(base_url: str) -> None:
    import dashboard_server

    table_key = "table_progress_fixture"
    with dashboard_server.open_connection(purpose="query-progress-regression") as connection:
        connection.execute(f"CREATE TABLE {table_key} (id INTEGER PRIMARY KEY, metric INTEGER)")
        connection.execute(f"INSERT INTO {table_key} VALUES (1, 11), (2, 22)")

    registry = dashboard_server.OPERATION_REGISTRY
    update = registry.update
    query = dashboard_server.build_table_query
    scope = (DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY)
    subject = {"actor": "local-owner", "role": "owner"}
    observed = {}
    for scenario, http_status, terminal, error in (
        ("ordinary", 200, "succeeded", None),
        ("cancel", 409, "canceled", OperationCanceled.code),
        ("timeout", 408, "timed-out", OperationTimedOut.code),
    ):
        operation_key = f"query-progress-{scenario}"
        identity = (*scope, operation_key)
        reached_update = threading.Event()
        release_update = threading.Event()
        native_rows = []

        def pause_before_progress(target, **changes):
            if target == identity and changes.get("stage") == "querying":
                reached_update.set()
                assert release_update.wait(10), "The test did not release the progress update"
            return update(target, **changes)

        def observe_query(connection, key, payload):
            result = query(connection, key, payload)
            if key == table_key:
                native_rows.append(len(result["rows"]))
            return result

        with (
            patch.object(registry, "update", side_effect=pause_before_progress),
            patch.object(dashboard_server, "build_table_query", side_effect=observe_query),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            request = pool.submit(request_json_error, base_url, "/api/table-query", {
                "mode": "detail", "tableKey": table_key, "operationKey": operation_key, "limit": 10,
            }, 15)
            try:
                assert reached_update.wait(5), "The query did not reach the native execution boundary"
                if scenario == "cancel":
                    accepted = request_json(base_url, f"/api/operations/{operation_key}/cancel", {}, 5)
                    assert accepted["operation"]["status"] == "canceling"
                elif scenario == "timeout":
                    with registry._lock:
                        state = registry._items[identity]
                        state.queued_monotonic = time.monotonic() - state.timeout_seconds
            finally:
                release_update.set()
            status, response = request.result(timeout=10)

        receipt = request_get_json(base_url, f"/api/operations/{operation_key}", 5)["operation"]
        assert (status, response.get("code"), receipt["status"]) == (http_status, error, terminal)
        if error:
            assert receipt["error"]["code"] == error
        events = registry.list_events(*identity, **subject)
        assert [event["type"] for event in events if event["type"] in {"succeeded", "canceled", "timed-out", "failed"}] == [terminal]
        querying_events = sum(event["type"] == "progress" and event["stage"] == "querying" for event in events)
        observed[scenario] = (querying_events, native_rows)

    assert observed == {"ordinary": (1, [2]), "cancel": (0, []), "timeout": (0, [])}, observed


def test_operation_cancelable_updates() -> None:
    registry = OperationRegistry()
    subject = {"actor": "owner-a", "role": "owner"}
    context = registry.begin("toggle", "user-a", "sandbox-a", "table-query", timeout_seconds=20, **subject)
    context.set_cancelable(False)
    assert not context.cancel()["cancelRequested"]
    assert context.set_cancelable(True)["cancelable"]

    update = registry.update

    def cancel_before_update(*args, **kwargs):
        assert context.cancel()["status"] == "canceling"
        return update(*args, **kwargs)

    with patch.object(registry, "update", side_effect=cancel_before_update):
        try:
            context.set_cancelable(True, stage="querying")
        except OperationCanceled as error:
            assert context.public()["stage"] == "canceling"
            canceled = context.fail(error)
        else:
            raise AssertionError("Enabling cancellation must not advance an already stopped operation")

    assert context.set_cancelable(False, stage="ignored") == canceled
    expired = registry.begin("expired-toggle", "user-a", "sandbox-a", "table-query", timeout_seconds=20, **subject)
    with registry._lock:
        state = registry._items[expired.identity]
        state.queued_monotonic = time.monotonic() - state.timeout_seconds
    try:
        expired.set_cancelable(False, stage="commit")
    except OperationTimedOut as error:
        timed_out = expired.fail(error)
    else:
        raise AssertionError("An expired operation cannot enter its noncancelable commit stage")
    assert expired.set_cancelable(False, stage="ignored") == timed_out


def test_query_receipt_and_targeted_import_invalidation() -> None:
    import dashboard_server
    from import_dashboard_data import insert_import_job
    from workspace_registry import resolve_workspace_store

    with tempfile.TemporaryDirectory(prefix="abcd-query-receipt-", dir=TMP_ROOT) as temporary:
        project_root = Path(temporary)
        database = project_root / "main.sqlite"
        csv_path = project_root / "receipt.csv"
        csv_path.write_text("category,amount\nA,10\nA,20\nB,5\n", encoding="utf-8")
        with temporary_dashboard_server(project_root, database, storage_engine="duckdb") as base_url:
            import_sequence = 0
            target = urlsplit(base_url)

            def call(
                method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None,
            ) -> tuple[int, dict]:
                client = http.client.HTTPConnection(target.hostname, target.port, timeout=10)
                try:
                    client.request(method, path, body=body, headers={**DEFAULT_SCOPE_HEADERS, **(headers or {})})
                    response = client.getresponse()
                    return response.status, json.loads(response.read().decode("utf-8") or "{}")
                finally:
                    client.close()

            def get_json(path: str) -> dict:
                status, payload = call("GET", path)
                assert_true(status == 200, f"GET {path} failed: {payload}")
                return payload

            def persistent_import(action: str, table_key: str = "") -> dict:
                nonlocal import_sequence
                import_sequence += 1
                content = csv_path.read_bytes()

                status, uploaded = call("POST", "/api/import-uploads", content, {
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(content)),
                    "X-BI-Filename": csv_path.name,
                    "X-BI-Request-Key": f"query-cache-upload-{import_sequence}",
                })
                assert_true(status == 201, f"query-cache upload failed: {uploaded}")
                body = json.dumps({
                    "uploadToken": uploaded["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": action,
                    "tableKey": table_key,
                    "requestKey": f"query-cache-job-{import_sequence}",
                }).encode()
                status, created = call("POST", "/api/import-jobs", body, {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(body)),
                })
                assert_true(status == 202, f"query-cache import job failed: {created}")
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    status, latest = call("GET", f"/api/import-jobs/{created['job']['jobKey']}", b"", {})
                    assert_true(status == 200, f"query-cache import status failed: {latest}")
                    if latest["job"]["status"] in {"succeeded", "failed"}:
                        assert_true(latest["job"]["status"] == "succeeded", f"query-cache import failed: {latest}")
                        return latest
                    time.sleep(0.03)
                raise AssertionError("query-cache persistent import timed out")

            imported = persistent_import("create")
            audit = imported["audit"]
            assert audit["eventKey"].startswith("audit-")
            assert audit == {"eventKey": audit["eventKey"], "requestKey": "query-cache-job-1", "replayed": False}
            assert imported["job"]["result"]["audit"] == audit
            with patch.object(
                dashboard_server, "import_job_operation_receipt", wraps=dashboard_server.import_job_operation_receipt,
            ) as operation_receipts:
                assert get_json(f"/api/import-jobs/{imported['job']['jobKey']}")["audit"] == audit
                assert operation_receipts.call_count == 2
            table_key = str(imported["importResult"]["tableKey"])
            initial_payload = get_json("/api/dashboard-data")
            assert_true(initial_payload["fieldProfiles"][table_key] == [], "payload load must not auto-analyze fields")
            single = {"tableKey": table_key, "field": "category", "checks": ["blank"], "scope": "table"}
            initial_check = request_json(base_url, "/api/field-checks", single, 10)
            assert_true(initial_check["stats"] == {"blank": 0, "rows": 3} and not initial_check["cacheHit"],
                        "blank-only check must return only the requested counts")
            repeated = request_json(base_url, "/api/field-checks", single, 10)
            assert_true(repeated["cacheHit"] and repeated["checkedAt"] == initial_check["checkedAt"],
                        "identical field checks should reuse valid results")
            kinds = request_json(base_url, "/api/field-checks", {**single, "checks": ["distinct", "duplicates", "top"]}, 10)
            assert_true(not kinds["cacheHit"] and kinds["stats"] == {"rows": 3, "nonEmpty": 3, "distinct": 2,
                        "duplicates": 1, "top": [{"value": "A", "count": 2}, {"value": "B", "count": 1}]},
                        "counts should match the selected checks, keeping the blank-only result separate")
            assert_true(get_json("/api/dashboard-data")["fieldProfiles"][table_key] == [],
                        "partial checks must never create a full profile")
            for endpoint, invalid in [
                ("/api/field-checks", {**single, "checks": []}),
                ("/api/field-checks", {**single, "scope": "sample"}),
                ("/api/field-checks", {**single, "field": "unknown"}),
                ("/api/field-checks", {**single, "checks": ["unsupported"]}),
                ("/api/field-profiles/analyze", {"tableKey": table_key, "fields": []}),
                ("/api/field-profiles/analyze", {"tableKey": table_key, "fields": ["", " "]}),
                ("/api/field-profiles/analyze", {"tableKey": table_key, "fields": ["category", 0]}),
                ("/api/field-profiles/analyze", {"tableKey": table_key, "fields": None}),
                ("/api/field-profiles/analyze", single),
            ]:
                target = urlsplit(base_url)
                with closing(http.client.HTTPConnection(target.hostname, target.port, timeout=10)) as client:
                    client.request("POST", endpoint, json.dumps(invalid), {**DEFAULT_SCOPE_HEADERS, "Content-Type": "application/json"})
                    response = client.getresponse()
                    response.read()
                    assert_true(response.status == 400, f"invalid scope must not start analysis: {invalid} {response.status}")
            assert_true(
                initial_payload["config"]["relationshipRecommendations"] == []
                and initial_payload["summary"]["relationshipRecommendations"] == 0,
                "payload load must not auto-recommend relationships",
            )
            duplicate_report = request_json(
                base_url,
                "/api/table-duplicates/analyze",
                {"tableKey": table_key, "fields": ["category"]},
                10,
            )
            assert_true(
                duplicate_report["operation"]["status"] == "succeeded"
                and duplicate_report["totalRows"] == 3
                and duplicate_report["distinctKeyCount"] == 2
                and duplicate_report["duplicateGroupCount"] == 1
                and duplicate_report["duplicateRowCount"] == 2
                and duplicate_report["excessDuplicateRows"] == 1
                and duplicate_report["sampledGroups"] == [{
                    "values": {"category": "A"},
                    "duplicateCount": 2,
                }],
                "manual whole-table duplicate analysis should distinguish groups, involved rows, and excess rows",
            )
            exact_row_report = request_json(
                base_url,
                "/api/table-duplicates/analyze",
                {"tableKey": table_key, "fields": ["category", "amount"]},
                10,
            )
            assert_true(
                exact_row_report["duplicateGroupCount"] == 0
                and exact_row_report["duplicateRowCount"] == 0
                and exact_row_report["excessDuplicateRows"] == 0,
                "a composite key with unique rows should report no duplicates",
            )
            analyzed = request_json(
                base_url,
                "/api/field-profiles/analyze",
                {"tableKey": table_key, "fields": [" category ", "", "category"]},
                10,
            )
            assert_true(
                analyzed["operation"]["status"] == "succeeded"
                and analyzed["analyzedFields"] == ["category"]
                and [item["field"] for item in analyzed["fieldProfiles"]] == ["category"],
                "a manual request must normalize and de-duplicate the same field",
            )
            status, rejected = call(
                "POST", "/api/field-profiles/analyze",
                json.dumps({"tableKey": table_key, "fields": ["amount", "missing"]}).encode(),
                {"Content-Type": "application/json"},
            )
            assert status == 400 and rejected["error"] == "字段不存在或不可分析：missing", rejected
            cached_payload = get_json("/api/dashboard-data")
            summary = cached_payload["fieldProfiles"][table_key][0]
            assert_true("analysis" not in summary and summary["analysisKind"] == analyzed["fieldProfiles"][0]["analysis"]["kind"],
                        "payload should retain field type but omit historical detail")
            previous = request_json(base_url, "/api/field-profiles/history",
                                    {"tableKey": table_key, "field": "category", "rowCount": 3}, 10)
            assert_true(previous["profile"] == analyzed["fieldProfiles"][0], "history may only return the cached field")
            assert_true(
                [item["field"] for item in cached_payload["fieldProfiles"][table_key]] == ["category"],
                "payload should expose a manually created cached profile without recomputing missing fields",
            )
            recommendations = request_json(base_url, "/api/relationship-recommendations", {"limit": 40}, 10)
            assert_true(
                recommendations["operation"]["status"] == "succeeded"
                and recommendations["relationshipRecommendations"] == []
                and recommendations["excludedSavedRelationships"] is True,
                "manual relationship recommendation should return a scoped terminal receipt",
            )
            private_filter_value = "private-filter-marker"
            query = {
                "mode": "aggregate",
                "tableKey": table_key,
                "groupFields": ["category"],
                "filters": [
                    {"field": "category", "operator": "=", "value": "A"},
                    {"field": "category", "operator": "!=", "value": private_filter_value},
                ],
                "measure": "amount",
                "aggregation": "sum",
                "limit": 20,
            }
            first = request_json(base_url, "/api/table-query", query, 10)
            second = request_json(base_url, "/api/table-query", query, 10)
            first_result = first["tableQuery"]
            second_result = second["tableQuery"]
            assert_true(first_result["queryReceipt"]["cacheHit"] is False, "first aggregate should report a cache miss")
            assert_true(second_result["queryReceipt"]["cacheHit"] is True, "repeated aggregate should report a cache hit")
            alternate = {**query, "aggregation": "count"}
            for expected_query, expected_hit in ((alternate, False), (query, True), (alternate, True)):
                observed = request_json(base_url, "/api/table-query", expected_query, 10)["tableQuery"]
                assert observed["queryReceipt"]["cacheHit"] is expected_hit, observed["queryReceipt"]
            assert_true(
                second_result["queryReceipt"]["requestId"] == second["operation"]["result"]["requestId"],
                "query and operation receipts should share one request identifier",
            )
            receipt = second_result["queryReceipt"]
            assert receipt["filteredRows"] == 2
            assert receipt["queryShape"]["groupCount"] == receipt["queryShape"]["measureCount"] == 1, receipt
            assert receipt["queryShape"]["filterOperators"] == {"equals": 1, "notEquals": 1}, receipt
            receipt_text = json.dumps(receipt, ensure_ascii=False)
            assert_true(
                all(value not in receipt_text for value in ("category", "amount", private_filter_value)),
                "API receipts must not expose field names or filter values",
            )
            # Include successful events without relying on a wall-clock duration.
            include_successes = partial(dashboard_server.query_diagnostic_summary, slow_threshold_ms=0)
            with patch.object(dashboard_server, "query_diagnostic_summary", include_successes):
                diagnostics = get_json("/api/query-diagnostics")
            matching = [event for event in diagnostics["recent"] if event["details"].get("requestId") == receipt["requestId"]]
            assert len(matching) == 1, matching
            assert matching[0]["status"] == "ok" and matching[0]["details"] == receipt

            operation_key = "settled-before-query-diagnostics"
            telemetry_started = threading.Event()
            release_telemetry = threading.Event()
            original_telemetry = dashboard_server.write_system_event_safely

            def delay_success_event(event_type, status, **data):
                if event_type == "table-query" and status == "ok" and data["details"]["requestId"] == operation_key:
                    telemetry_started.set()
                    assert release_telemetry.wait(5)
                return original_telemetry(event_type, status, **data)

            with (
                patch.object(dashboard_server, "write_system_event_safely", side_effect=delay_success_event),
                ThreadPoolExecutor(max_workers=1) as executor,
            ):
                pending = executor.submit(request_json, base_url, "/api/table-query", {
                    **query, "operationKey": operation_key,
                }, 10)
                try:
                    assert telemetry_started.wait(4)
                    canceled = request_json(base_url, f"/api/operations/{operation_key}/cancel", {}, 5)
                finally:
                    release_telemetry.set()
                settled = pending.result(timeout=6)
            assert canceled["operation"] == settled["operation"]
            assert settled["operation"]["status"] == "succeeded"
            with patch.object(dashboard_server, "query_diagnostic_summary", include_successes):
                diagnostics = get_json("/api/query-diagnostics")
            matching = [event for event in diagnostics["recent"] if event["details"].get("requestId") == operation_key]
            assert [event["status"] for event in matching] == ["ok"], matching

            with patch.object(dashboard_server.TABLE_QUERY_CACHE, "refresh_after_telemetry", side_effect=OSError("fixture fingerprint unavailable")):
                without_cache_refresh = request_json(base_url, "/api/table-query", query, 10)
            assert without_cache_refresh["operation"]["status"] == "succeeded"
            assert without_cache_refresh["tableQuery"]["rows"] == second_result["rows"]

            implicit_query = {"tableKey": table_key, "groupFields": ["category"]}
            implicit_result = request_json(base_url, "/api/table-query", implicit_query, 10)["tableQuery"]
            implicit_shape = implicit_result["queryReceipt"]["queryShape"]
            assert implicit_result["mode"] == implicit_shape["mode"] == "aggregate"
            assert implicit_shape["groupCount"] == 1 and implicit_shape["measureCount"] == 0

            blank_groups = request_json(base_url, "/api/table-query", {
                "tableKey": table_key, "groupFields": [" ", {"field": " "}],
            }, 10)["tableQuery"]
            blank_shape = blank_groups["queryReceipt"]["queryShape"]
            assert blank_groups["mode"] == blank_shape["mode"] == "aggregate"
            assert blank_groups["groups"] == [] and blank_shape["groupCount"] == 0

            aliases = ("private-group-alias", "private-total-alias", "private-count-alias")
            multi_result = request_json(base_url, "/api/table-query", {
                "mode": "aggregate", "tableKey": table_key,
                "groupFields": [{"field": "category", "alias": aliases[0]}],
                "measures": [
                    {"field": "amount", "aggregation": "sum", "alias": aliases[1]},
                    {"aggregation": "count", "outputName": aliases[2]},
                ],
                "measure": "amount",
            }, 10)["tableQuery"]
            multi_receipt = multi_result["queryReceipt"]
            assert multi_result["metricNames"] == list(aliases[1:])
            assert multi_receipt["queryShape"]["measureCount"] == len(multi_result["measures"]) == 2
            assert multi_receipt["queryShape"]["groupCount"] == len(multi_result["groups"]) == 1
            assert all(value not in json.dumps(multi_receipt) for value in aliases)

            formula_name = "private-formula-alias"
            formula_text = "SUM([amount]) * 2"
            formula = request_json(base_url, "/api/table-query", {
                "mode": "aggregate", "tableKey": table_key, "measure": "unused-scalar-field",
                "metricFormulaText": formula_text, "metricFormulaName": formula_name,
            }, 10)["tableQuery"]
            formula_receipt = formula["queryReceipt"]
            assert formula["rows"] == [{formula_name: 70.0}]
            assert formula_receipt["queryShape"]["measureCount"] == 1
            assert all(value not in json.dumps(formula_receipt) for value in (formula_name, formula_text, "unused-scalar-field"))

            invalid_mode = "private-invalid-query-mode"
            status, rejected = call("POST", "/api/table-query", json.dumps({
                "mode": invalid_mode, "tableKey": table_key, "groupFields": ["category"],
            }).encode("utf-8"), {"Content-Type": "application/json"})
            assert status == 400 and invalid_mode in rejected["error"]
            rejected_receipt = rejected["operation"]["result"]
            assert rejected_receipt["queryShape"]["mode"] == "aggregate"
            assert invalid_mode not in json.dumps(rejected_receipt)

            persistent_import("append", table_key)
            invalidated_payload = get_json("/api/dashboard-data")
            assert_true(
                invalidated_payload["fieldProfiles"][table_key] == [],
                "import mutation should invalidate profiles without automatically recomputing them",
            )
            after_import = request_json(base_url, "/api/table-query", query, 10)["tableQuery"]
            changed = request_json(base_url, "/api/field-checks", single, 10)
            assert_true(not changed["cacheHit"] and changed["stats"] == {"rows": 6, "blank": 0},
                        "a source update must invalidate the field check")
            assert_true(after_import["queryReceipt"]["cacheHit"] is False, "import should invalidate the affected table cache")
            assert_true(after_import["queryReceipt"]["inputRows"] == 6, "post-import receipt should reconcile the new row count")

            private_values = {"relationKey": "private-relation", "groupFields": "private-group", "search": "private-search"}
            status, invalid = call(
                "POST", "/api/relationship-query", json.dumps(private_values).encode("utf-8"),
                {"Content-Type": "application/json"},
            )
            assert_true(status == 400 and invalid.get("error") == "分组字段格式错误", f"unexpected relationship error: {invalid}")
            operation = invalid["operation"]
            receipt = operation["result"]
            assert operation["status"] == "failed" and receipt["requestId"] == operation["operationKey"]
            diagnostics = get_json("/api/query-diagnostics")
            matching = [event for event in diagnostics["recent"] if event["details"].get("requestId") == receipt["requestId"]]
            assert len(matching) == 1, matching
            event = matching[0]
            assert event["type"] == "relationship-query" and event["status"] == "rejected"
            assert event["objectKey"] == "" and event["details"] == receipt
            diagnostic_text = json.dumps(event, ensure_ascii=False)
            assert all(value not in diagnostic_text for value in private_values.values()), diagnostic_text

            # The delete endpoint owns historical logs, while the live import above owns a runtime receipt.
            _, store = resolve_workspace_store(
                project_root, database, DEFAULT_WORKSPACE_KEY, expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            )
            with closing(connect_workspace_database(store.descriptor, project_root=ROOT)) as connection, connection:
                historical_job = insert_import_job(connection, {
                    "filename": csv_path.name, "tableKey": table_key, "status": "success",
                })
            job_key = historical_job["jobKey"]
            delete_route = f"/api/import-jobs/{job_key}"
            delete_body = b'{"action":"delete"}'
            delete_headers = {"Content-Type": "application/json", "X-BI-Request-Key": "delete-completed-import-log"}

            def fail_log_export(payload):
                assert (dashboard_server.active_user_workspace_key(), dashboard_server.active_workspace_key()) == (
                    DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
                )
                assert payload["deletedImportJob"]["jobKey"] == job_key and "warnings" not in payload
                assert all(job["jobKey"] != job_key for job in payload["config"]["importJobs"])
                raise OSError("fixture static export unavailable")

            warning = "导入任务日志删除已提交，但运行时载荷文件刷新失败：fixture static export unavailable"
            with (
                patch.object(dashboard_server, "write_payload_files", side_effect=fail_log_export) as exported,
                patch.object(dashboard_server, "invalidate_table_query_cache") as invalidated,
            ):
                status, deleted = call("POST", delete_route, delete_body, delete_headers)
                assert status == 200 and deleted["warnings"] == [warning], (status, deleted)
                assert deleted["deletedImportJob"]["filename"] == csv_path.name
                assert deleted["deletedImportJob"]["tableKey"] == table_key
                assert deleted["audit"]["replayed"] is False
                status, replayed = call("POST", delete_route, delete_body, delete_headers)
                assert status == 200 and replayed["warnings"] == [warning], (status, replayed)
                assert replayed["audit"] == {**deleted["audit"], "replayed": True}
                assert replayed["deletedImportJob"] == {"jobKey": job_key, "filename": "", "tableKey": "", "status": ""}
                status, missing = call("POST", delete_route, delete_body, {
                    **delete_headers, "X-BI-Request-Key": "delete-completed-import-log-again",
                })
                assert status == 404 and missing["jobKey"] == job_key, (status, missing)
                assert exported.call_count == 2
                invalidated.assert_not_called()


def test_connector_configuration_static_refresh() -> None:
    import dashboard_server

    connector_key = "fixture_static_refresh"
    secret = "fixture secret value"
    save = {
        "connectorKey": connector_key, "name": "Fixture connector", "type": "file", "status": "draft",
        "config": {"apiKey": secret}, "schedule": {"mode": "manual"}, "requestKey": "save-fixture-connector",
    }
    delete = {"action": "delete", "requestKey": "delete-fixture-connector"}
    delete_route = f"/api/connectors/{connector_key}"
    connectors_present = []

    def fail_export(payload):
        assert (dashboard_server.active_user_workspace_key(), dashboard_server.active_workspace_key()) == (
            DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
        )
        assert not {"savedConnector", "deletedConnector", "audit", "warnings"}.intersection(payload)
        assert secret not in json.dumps(payload)
        connectors_present.append(any(
            item["connectorKey"] == connector_key for item in payload["config"]["connectors"]
        ))
        raise OSError("fixture connector export failed")

    with tempfile.TemporaryDirectory(prefix="abcd-connector-refresh-", dir=TMP_ROOT) as temporary:
        project = Path(temporary)
        with (
            temporary_dashboard_server(project, project / "control.sqlite") as origin,
            patch.object(dashboard_server, "write_payload_files", side_effect=fail_export),
            patch.object(dashboard_server, "invalidate_table_query_cache") as invalidated,
        ):
            status, saved = request_json_error(origin, "/api/connectors", save, 10)
            assert status == 200 and saved["savedConnector"] == connector_key, (status, saved)
            assert saved["warnings"] == ["连接器保存已提交，但运行时载荷文件刷新失败：fixture connector export failed"]
            assert saved["audit"]["replayed"] is False
            status, replay = request_json_error(origin, "/api/connectors", save, 10)
            assert status == 200 and replay["audit"] == {**saved["audit"], "replayed": True}, (status, replay)
            status, deleted = request_json_error(origin, delete_route, delete, 10)
            assert status == 200 and deleted["deletedConnector"] == connector_key, (status, deleted)
            assert deleted["warnings"] == ["连接器删除已提交，但运行时载荷文件刷新失败：fixture connector export failed"]
            assert deleted["audit"]["replayed"] is False
            status, repeated = request_json_error(origin, delete_route, delete, 10)
            assert status == 404, (status, repeated)
            assert connectors_present == [True, True, False]
            invalidated.assert_not_called()


def test_first_import_batch_http_transitions() -> None:
    from unittest.mock import Mock
    from dashboard_server import DashboardHandler, _send_encoded_json
    from workspace_registry import create_workspace

    for failure in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
        handler = Mock(_unread_body=False)
        handler.request_role.return_value = "viewer"
        handler.send_json.side_effect = lambda obj: DashboardHandler.send_json(handler, obj)
        handler.wfile.write.side_effect = failure
        DashboardHandler._dispatch_workspace_GET(handler, "/api/import-batches", {})
        handler.send_json.assert_called_once_with({"batch": None})
        handler.send_import_runtime_error.assert_not_called()
        assert handler.close_connection is True
        handler.log_message.assert_called_once()
        other = Mock(_unread_body=False)
        other.end_headers.side_effect = failure
        _send_encoded_json(other, b"{}")
        other.wfile.write.assert_not_called()
        assert other.close_connection is True

    with tempfile.TemporaryDirectory(prefix="abcd-first-batch-http-", dir=TMP_ROOT) as temporary:
        project = Path(temporary)
        control = project / "control.sqlite"
        with temporary_dashboard_server(project, control) as origin:
            def blank_scope(name: str) -> dict[str, str]:
                workspace = create_workspace(project, control, name, mode="blank")
                return {**DEFAULT_SCOPE_HEADERS, "X-BI-Workspace-Key": workspace["key"]}

            scope = blank_scope("First import")
            sibling_scope = blank_scope("Sibling import")
            reserve_route = "/api/import-batches"
            first_key = "batch-http-cancel-fixture"
            first_payload = {"batchKey": first_key, "requestKey": "first-batch-http-cancel"}
            first_route = f"{reserve_route}/{first_key}"
            status, reserved = request_json_error(origin, reserve_route, first_payload, 10, scope)
            assert status == 200 and reserved["batch"]["status"] == "reserved", reserved
            assert reserved["batch"]["userWorkspaceKey"] == scope["X-BI-User-Workspace-Key"]
            assert reserved["batch"]["workspaceKey"] == scope["X-BI-Workspace-Key"]
            assert request_json_error(origin, reserve_route, first_payload, 10, scope) == (200, reserved)

            for action in ("complete", "cancel"):
                assert request_json_error(origin, f"{first_route}/{action}", {}, 10, sibling_scope) == (
                    404, {"error": "未找到批量首次导入预留", "code": "IMPORT_RUNTIME_NOT_FOUND", "committed": False},
                )
            assert request_json_error(origin, f"{first_route}/complete", {}, 10, scope) == (
                409, {"error": "批量首次导入尚未创建任何数据源", "code": "IMPORT_RUNTIME_CONFLICT", "committed": False},
            )
            status, canceled = request_json_error(origin, f"{first_route}/cancel", {}, 10, scope)
            assert status == 200 and canceled["batch"]["status"] == "canceled", canceled
            assert request_json_error(origin, f"{first_route}/cancel", {}, 10, scope) == (200, canceled)
            assert request_json_error(origin, f"{first_route}/complete", {}, 10, scope) == (
                409, {"error": "批量首次导入已经结束", "code": "IMPORT_RUNTIME_CONFLICT", "status": "canceled", "committed": False},
            )

            second_key = "batch-http-complete-fixture"
            second_payload = {"batchKey": second_key, "requestKey": "first-batch-http-complete"}
            second_route = f"{reserve_route}/{second_key}"
            status, reserved = request_json_error(origin, reserve_route, second_payload, 10, scope)
            assert status == 200 and reserved["batch"]["status"] == "reserved", reserved
            job_payload = {"execution": "direct", "action": "create", "batchKey": second_key}
            status, missing_upload = request_json_error(origin, "/api/import-jobs", {
                **job_payload, "uploadToken": "upload_" + "0" * 32, "requestKey": "first-batch-http-missing-upload",
            }, 10, scope)
            assert status == 404 and missing_upload["code"] == "IMPORT_RUNTIME_NOT_FOUND", missing_upload
            assert request_json_error(origin, reserve_route, second_payload, 10, scope) == (200, reserved)

            source = project / "first-batch.csv"
            source.write_bytes(b"account,amount\nA,10\n")
            upload = request_import_upload(origin, source, 10, request_key="first-batch-http-upload", headers=scope)
            status, created = request_json_error(origin, "/api/import-jobs", {
                **job_payload, "uploadToken": upload["upload"]["uploadToken"], "requestKey": "first-batch-http-job",
            }, 10, scope)
            assert status == 202, created
            job = wait_import_job(
                origin, created["job"]["jobKey"], {"succeeded", "failed", "canceled"}, 15, headers=scope,
            )
            assert job["job"]["status"] == "succeeded", job
            status, active = request_json_error(origin, reserve_route, second_payload, 10, scope)
            assert status == 200 and active["batch"]["status"] == "active", active
            status, completed = request_json_error(origin, f"{second_route}/complete", {}, 10, scope)
            assert status == 200 and completed["batch"]["status"] == "completed", completed
            assert request_json_error(origin, f"{second_route}/complete", {}, 10, scope) == (200, completed)
            assert request_json_error(origin, f"{second_route}/cancel", {}, 10, scope) == (200, completed)
            wait_import_postprocess(origin, created["job"]["jobKey"], 15, headers=scope)


def test_merge_review() -> None:
    from unittest import TestCase
    from import_dashboard_data import ImportValidationError, merge_staged_table, preview_staged_merge_plan
    from import_job_plan import read_merge_review
    from import_job_runtime import (
        ImportRuntimeConflict, ImportRuntimeNotFound, build_import_job_preview, create_import_job, get_import_job,
        get_upload, persist_upload_stream, seal_import_job_plan, seal_import_staging, stage_import_job_upload,
    )
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE
    from import_merge_review import merge_review_rows

    raises = TestCase().assertRaises
    with tempfile.TemporaryDirectory(prefix="merge-review-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "orders.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        keys, combined = ["订单号"], ["店铺标记", "订单号"]
        with workspace_database(descriptor, project_root=ROOT) as db:
            db.execute('CREATE TABLE "应用导航" ("模块键" VARCHAR, "模块名称" VARCHAR, "模块类型" VARCHAR, '
                       '"数据表键" VARCHAR, "排序" BIGINT, "id" BIGINT)')
            db.execute("INSERT INTO \"应用导航\" VALUES ('orders', '订单', 'table', 'orders', 10, 1)")
            db.execute("CREATE SEQUENCE order_seq START 1")
            db.execute("CREATE TABLE orders (id BIGINT PRIMARY KEY DEFAULT nextval('order_seq'), "
                       "店铺标记 VARCHAR, 订单号 VARCHAR, 金额 VARCHAR, 颜色 VARCHAR, 收件人 VARCHAR, 备注 VARCHAR)")
            db.execute("INSERT INTO orders (店铺标记,订单号,金额,收件人) VALUES "
                       "('甲店','001','120','原姓名'),('甲店','002','200','旧姓名')")
            contents = ("店铺标记,订单号,金额,颜色,收件人,备注\n甲店,001,140,红,新姓名,示例\n"
                        "乙店,002,250,蓝,某姓名,fixture@example.test\n").encode("utf-8-sig")
            token = persist_upload_stream(
                db, root, *scope, "orders.csv", io.BytesIO(contents), len(contents),
                request_key="review-upload", max_body_bytes=1024,
            )["uploadToken"]
            upload = get_upload(db, token, *scope, project_root=root)
            job, _ = create_import_job(
                db, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                action="merge", table_key="orders", unique_fields=keys, conflict_rule="overwrite",
                execution="preview", request_key="review-preview", actor="one", role="editor", project_root=root,
            )
            stage, key = job["stagingTable"], job["jobKey"]
            staged, checksum = stage_import_job_upload(
                db, job, upload, project_root=root, import_engine=workspace_store(descriptor, project_root=ROOT).import_engine(),
            )
            seal_import_staging(db, token, *scope, stage, staged, checksum)
            # The first click can be a direct import. Both planning and the final
            # transaction must reject cross-shop writes, even when a caller skips the UI.
            for strategy in ("overwrite", "fillEmpty"):
                _, blocked, target_version = preview_staged_merge_plan(
                    db, stage, "orders", keys, strategy, compute_target_revision=False,
                )
                assert blocked["willAbort"] and target_version != "locked-direct", blocked
                assert blocked["insertedRows"] == blocked["overwrittenRows"] == blocked["updatedRows"] == 0
                assert blocked["beforeRows"] == blocked["afterRows"] == blocked["skippedRows"] == 2
                with raises(ImportValidationError) as refused:
                    merge_staged_table(db, "orders", "orders.csv", stage, operation="merge",
                                       unique_fields=keys, conflict_rule=strategy)
                assert refused.exception.details["code"] == "IMPORT_MERGE_SHOP_CONFLICT"
                assert [tuple(row) for row in db.execute("SELECT 店铺标记,金额,颜色 FROM orders ORDER BY id")] == [
                    ("甲店", "120", None), ("甲店", "200", None),
                ]
            preview, revision = build_import_job_preview(db, job, upload, compute_target_revision=True)
            digest, waiting = seal_import_job_plan(db, job, staged, preview, revision, committing_message="test")
            db.commit()
            rule = preview["customRulePreview"]
            check = rule["mergePlan"]["review"]["shopCheck"]
            assert waiting and rule["uniqueFields"] == keys and rule["mergePlan"]["willAbort"]
            assert check["blocked"] and check["collisionGroups"] == check["affectedFileRows"] == check["affectedTargetRows"] == 1
            assert check["collisionRows"] == 1 and check["suggestedFields"] == combined

        def sample(connection, receipt=digest, workspace=scope, actor="one", role="editor"):
            return read_merge_review(connection, key, receipt, workspace, actor=actor, role=role)["rows"]

        with workspace_database(descriptor, project_root=ROOT, read_only=True) as db:
            before = get_import_job(db, key, *scope, ensure_tables=False)
            assert not any(value in json.dumps(before, ensure_ascii=False) for value in ("甲店", "乙店", "新姓名", "示例"))
            rows = sample(db)
            assert len(rows) == 1 and rows[0]["rowNumber"] == 2 and rows[0]["action"] == "abort"
            assert rows[0]["changes"] == [{"field": "店铺标记", "before": "甲店", "after": "乙店"}]
            assert "姓名" not in str(rows) and "fixture@" not in str(rows)
            for options in ({"actor": "two"}, {"role": "owner"}, {"role": "viewer"},
                            {"workspace": ("other", "main")}, {"workspace": ("user-main", "other")}):
                with raises(ImportRuntimeNotFound):
                    sample(db, **options)
            with raises(ImportRuntimeConflict):
                sample(db, receipt="other")
            assert get_import_job(db, key, *scope, ensure_tables=False) == before

        with workspace_database(descriptor, project_root=ROOT) as db:
            table = quote_identifier(stage)

            def simulate(fields=keys, strategy="overwrite"):
                _, plan, _ = preview_staged_merge_plan(db, stage, "orders", fields, strategy)
                current = {"mergePlan": plan, "uniqueFields": fields, "conflictRule": strategy}
                return plan, merge_review_rows(db, stage, "orders", current, preview["headers"])

            plan, rows = simulate(combined)
            assert plan["insertedRows"] == plan["overwrittenRows"] == 1 and plan["review"]["shopCheck"] is None
            assert plan["recoveryRequired"]
            assert [row["action"] for row in rows] == ["overwrite", "insert"]
            assert rows[0]["changes"][0] == {"field": "金额", "before": "120", "after": "140"}
            assert "姓名" not in str(rows) and "fixture@" not in str(rows) and "已隐藏" in str(rows)
            for strategy in ("overwrite", "fillEmpty", "keepExisting"):
                with patch("import_dashboard_data.table_import_revision") as compute_digest:
                    _, direct, revision = preview_staged_merge_plan(
                        db, stage, "orders", combined, strategy, compute_target_revision=False,
                    )
                compute_digest.assert_not_called()
                assert revision == "locked-direct" and "review" not in direct
                assert direct["recoveryRequired"] == (strategy != "keepExisting")
            plan, rows = simulate(keys, "keepExisting")
            assert not plan["willAbort"] and not plan["review"]["shopCheck"]["blocked"]
            assert not plan["recoveryRequired"] and all(row["action"] == "keepExisting" for row in rows)
            plan, rows = simulate(combined, "abort")
            assert plan["willAbort"] and plan["insertedRows"] == 0 and plan["afterRows"] == plan["beforeRows"]
            assert all(row["action"] == "abort" and not row["changes"] for row in rows)
            _, rows = simulate(combined, "keepExisting")
            assert rows[0]["action"] == "keepExisting" and not rows[0]["changes"] and rows[1]["action"] == "insert"
            _, rows = simulate(combined, "fillEmpty")
            assert rows[0]["changes"] == [{"field": "颜色", "before": None, "after": "红"},
                                          {"field": "备注", "before": None, "after": "示例"}]
            db.execute(f"UPDATE {table} SET 金额='141' WHERE 订单号='001'")
            with raises(ImportRuntimeConflict):
                sample(db)
            db.execute(f"UPDATE {table} SET 金额='140' WHERE 订单号='001'")
            assert sample(db)
            with raises(ImportValidationError) as refused:
                merge_staged_table(db, "orders", "orders.csv", stage, operation="merge",
                                   unique_fields=combined, conflict_rule="overwrite")
            assert refused.exception.details["code"] == "WORKSPACE_SNAPSHOT_REQUIRED"
            merged = merge_staged_table(db, "orders", "orders.csv", stage, operation="merge",
                                        unique_fields=combined, conflict_rule="overwrite", merge_recovery_ready=True)
            assert merged["insertedRows"] == merged["overwrittenRows"] == 1
            assert [tuple(row) for row in db.execute("SELECT 店铺标记,订单号,金额 FROM orders ORDER BY id")] == [
                ("甲店", "001", "140"), ("甲店", "002", "200"), ("乙店", "002", "250"),
            ]
            with raises(ImportRuntimeConflict):
                sample(db)
            with raises(ImportValidationError) as error:
                simulate()
            assert error.exception.details["code"] == "IMPORT_TARGET_KEY_AMBIGUOUS"
            advice = error.exception.details["shopCheck"]
            assert advice["targetCollisionGroups"] == 1 and advice["suggestedFields"] == combined
            db.execute("INSERT INTO orders (店铺标记,订单号) VALUES ('乙店','002')")
            with raises(ImportValidationError) as error:
                simulate()
            advice = error.exception.details["shopCheck"]
            assert advice["remainingTargetDuplicates"] == 1 and not advice["suggestedFields"]
            db.execute("DELETE FROM orders WHERE 店铺标记='乙店'")
            db.execute(f"INSERT INTO {table} (__row_no,店铺标记,订单号,金额) VALUES (3,'甲店','002','260'),(4,'甲店','002','270')")
            plan, rows = simulate()
            advice = plan["review"]["shopCheck"]
            assert advice["fileCollisionGroups"] == advice["remainingDuplicateRows"] == 1
            assert advice["blocked"] and plan["willAbort"] and not plan["recoveryRequired"]
            assert (advice["collisionGroups"], advice["affectedFileRows"], advice["affectedTargetRows"]) == (1, 3, 1)
            assert {row["changes"][0]["after"] for row in rows} == {"甲店", "乙店"}
            assert all(row["action"] == "abort" for row in rows)
            db.execute(f"INSERT INTO {table} (__row_no,店铺标记,订单号) VALUES (5,'',''),(6,'','')")
            plan, rows = simulate()
            assert not plan["review"]["shopCheck"]["suggestedFields"] and plan["emptyKeyRows"] == 2
            _, rows = simulate(combined)
            assert [row["action"] for row in rows[-2:]] == ["insert", "insert"]
            # No target match. A partial composite key still deduplicates and
            # must not silently discard the first store. Entirely empty keys do not match.
            db.execute(f"INSERT INTO {table} (__row_no,店铺标记,订单号) VALUES (7,'甲店','009'),(8,'乙店','009')")
            plan, rows = simulate(["订单号", "备注"], "fillEmpty")
            assert plan["willAbort"] and any(row["rowNumber"] == 7 for row in rows)
            db.execute(f"DELETE FROM {table} WHERE __row_no IN (2, 8)")
            db.execute(f"UPDATE {table} SET 店铺标记='甲店' WHERE __row_no=5")
            db.execute(f"UPDATE {table} SET 店铺标记='乙店' WHERE __row_no=6")
            plan, rows = simulate()
            assert not plan["willAbort"] and plan["review"]["shopCheck"] is None
            assert any(row["rowNumber"] == 4 and row["changes"][0]["after"] == "270" for row in rows)
            # Store comparisons use the same trimmed keys and empty-value semantics as the write.
            db.execute(f"UPDATE {table} SET 店铺标记=' 乙店 ', 订单号=' 001 ' WHERE __row_no=1")
            plan, rows = simulate()
            assert plan["willAbort"] and plan["review"]["shopCheck"]["affectedTargetRows"] == 1
            db.execute(f"UPDATE {table} SET 店铺标记='13912345678' WHERE __row_no=1")
            plan, rows = simulate()
            assert rows[0]["changes"][0]["after"] == "已隐藏" and "13912345678" not in str(plan)
            for value in ("  甲店  ", " ", None):
                db.execute(f"UPDATE {table} SET 店铺标记=? WHERE __row_no=1", (value,))
                plan, _ = simulate()
                assert not plan["willAbort"] and plan["review"]["shopCheck"] is None
            db.execute(f"UPDATE {table} SET 店铺标记='甲店', 订单号='001' WHERE __row_no=1")
            # Empty composite keys never match (including blanks and NULL), but
            # an equal partial key still matches exactly one target. Keep the
            # large-preview path free of a per-pair comparison of the tables.
            from import_merge_review import join_unique_key_sql
            predicate = join_unique_key_sql("t", "s", ["shop", "line"])
            joined = f"""
                SELECT s.n, t.n FROM (VALUES (1, '  ', NULL), (2, NULL, ' A '),
                  (3, 'B', NULL), (4, 'C', 'D')) s(n, shop, line)
                LEFT JOIN (VALUES (1, NULL, NULL), (2, '', 'A'), (3, 'B ', ''), (4, 'C', 'D'),
                  (5, '  ', '')) t(n, shop, line) ON {predicate} ORDER BY s.n
            """
            assert [tuple(r) for r in db.execute(joined)] == [(1, None), (2, 2), (3, 3), (4, 4)]
            physical = " ".join(str(row[1]) for row in db.execute("EXPLAIN " + joined))
            assert "BLOCKWISE_NL_JOIN" not in physical and "CROSS_PRODUCT" not in physical, physical
            db.execute(f"INSERT INTO {table} (__row_no,订单号) SELECT i, i::VARCHAR FROM range(9,109) r(i)")
            plan, rows = simulate()
            assert len(plan["review"]["sampleRows"]) == len(rows) == 6
            db.execute(f'UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} SET "过期时间" = ? WHERE "任务键" = ?',
                       ("2000-01-01T00:00:00", key))
            with patch("import_job_plan.import_job_target_revision") as revision_check, raises(ImportRuntimeConflict):
                sample(db)
            revision_check.assert_not_called()


def test_bounded_import_digests() -> None:
    """Changing query batches must not change existing seals or mix two snapshots."""
    from import_dashboard_data import table_import_revision
    from import_job_runtime import ImportRuntimeConflict, calculate_staging_table_digest
    from import_job_schema import import_staging_table_name
    from unittest import TestCase

    with tempfile.TemporaryDirectory(prefix="import-digest-", dir=TMP_ROOT) as temporary:
        database = Path(temporary) / "orders.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "user-main", "main")
        stage = import_staging_table_name("compat-test")
        with workspace_database(descriptor, project_root=ROOT) as writer:
            writer.execute(f"""CREATE TABLE {stage} AS
                SELECT i+1 AS __row_no, '门店' || i::VARCHAR AS "商""品",
                       CASE WHEN i%3=0 THEN NULL WHEN i%3=1 THEN '' ELSE '现金/' || (i%9)::VARCHAR END AS "订单",
                       (i%8)::VARCHAR AS k, CAST(i AS DECIMAL(12,2)) AS amount
                FROM range(8193) t(i) ORDER BY i DESC""")
            writer.execute(f"""CREATE TABLE test_sparse AS SELECT (__row_no-217)*7 AS id, * EXCLUDE (__row_no)
                               FROM {stage} ORDER BY __row_no%73""")
            writer.commit()
            # Original v1 digests for two whole 4096-row chunks and a one-row tail.
            cases = (
                (stage, "__row_no", calculate_staging_table_digest,
                 "c2232bf4ed73413dbe4b94682c9fe1501cf7d1bfa4441a1a4d50b7dae9341eb6"),
                ("test_sparse", "id", table_import_revision,
                 "267938573b5a38405785b18f705b83f21d1c15e5122267e238f77c135c818e39"),
            )

            def verify_snapshot(reader, table, key, read, original):
                before = read(reader, table)
                if reader.read_only:
                    assert before == original
                execute = reader.execute
                calls = 0

                def change_between_queries(sql, *args, **kwargs):
                    nonlocal calls
                    if "string_agg(" in sql:
                        calls += 1
                        if calls == 2:
                            writer.execute(f"UPDATE {table} SET amount=amount+1 "
                                           f"WHERE {key}=(SELECT MAX({key}) FROM {table})")
                            writer.commit()
                    return execute(sql, *args, **kwargs)

                with patch.object(reader, "execute", change_between_queries):
                    assert read(reader, table) == before
                assert calls == 2 and not reader.in_transaction
                assert read(reader, table) != before

            with patch("import_dashboard_data._DIGEST_CHUNKS_PER_QUERY", 2):
                for read_only in (True, False):
                    with workspace_database(descriptor, project_root=ROOT, read_only=read_only) as reader:
                        for case in cases:
                            verify_snapshot(reader, *case)

            writer.execute(f"UPDATE {stage} SET __row_no=4 WHERE __row_no=5")
            with TestCase().assertRaises(ImportRuntimeConflict):
                calculate_staging_table_digest(writer, stage)
            assert writer.in_transaction
            writer.rollback()


def test_merge_shop_identity() -> None:
    """A mutable label cannot hide a conflicting ID or block an explicitly identified rename."""
    from import_dashboard_data import ImportValidationError, merge_staged_table, preview_staged_merge_plan
    from import_job_schema import import_staging_table_name
    from import_merge_review import merge_review_rows
    from unittest import TestCase

    with tempfile.TemporaryDirectory(prefix="merge-id-", dir=TMP_ROOT) as temporary:
        database = Path(temporary) / "orders.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "user-main", "main")
        stage = import_staging_table_name("identity-test")
        fields = ["店铺标记", "店铺编号", "订单号", "金额", "备注"]
        combined = ["店铺编号", "订单号"]
        with workspace_database(descriptor, project_root=ROOT) as db:
            db.execute("CREATE TABLE 应用导航 AS SELECT 'orders' 模块键, '订单' 模块名称, 'orders' 数据表键, 'table' 模块类型")
            db.execute("CREATE SEQUENCE order_seq")
            db.execute("CREATE TABLE orders (id BIGINT PRIMARY KEY DEFAULT nextval('order_seq'), "
                       "店铺标记 VARCHAR, 店铺编号 VARCHAR, 订单号 VARCHAR, 金额 VARCHAR, 备注 VARCHAR)")
            db.execute("INSERT INTO orders VALUES (DEFAULT,'直营','A','001','100','')")
            db.execute(f"CREATE TABLE {stage} AS SELECT id AS __row_no, * EXCLUDE(id) FROM orders")

            def apply(keys, rule="overwrite"):
                return merge_staged_table(db, "orders", "orders.csv", stage, operation="merge",
                                          unique_fields=keys, conflict_rule=rule, merge_recovery_ready=True)

            def verify_pause(keys, rule, *, file_only=False):
                for preview in (True, False):
                    _, plan, _ = preview_staged_merge_plan(db, stage, "orders", keys, rule, compute_target_revision=preview)
                    check = plan["review"]["shopCheck"]
                    assert plan["willAbort"] and check["blocked"] and check["collisionGroups"] == 1
                    assert check["identityFields"] == ["店铺编号"] and check["labelFields"] == ["店铺标记"]
                    assert check["affectedTargetRows"] == (0 if file_only else 1)
                    if file_only:
                        assert check["fileCollisionGroups"] == 1 and check["affectedFileRows"] == 2
                    samples = merge_review_rows(db, stage, "orders", dict(
                        mergePlan=plan, uniqueFields=keys, conflictRule=rule), fields)
                    assert samples and all(row["action"] == "abort" for row in samples)
                with TestCase().assertRaises(ImportValidationError) as refused:
                    apply(keys, rule)
                assert refused.exception.details["code"] == "IMPORT_MERGE_SHOP_CONFLICT"
                assert [tuple(row) for row in db.execute("SELECT 店铺编号,金额,备注 FROM orders")] == [("A", "100", "")]
                return check

            for rule in ("overwrite", "fillEmpty"):
                for label in ("直营", ""):
                    db.execute("UPDATE orders SET 店铺标记=?", (label,))
                    db.execute(f"UPDATE {stage} SET 店铺标记=?, 店铺编号='B', 金额='250', 备注='乙店'", (label,))
                    for keys in (["订单号"], ["店铺标记", "订单号"]):
                        check = verify_pause(keys, rule)
                        assert check["suggestedFields"] == combined and check["conflictFields"] == ["店铺编号"]
                db.execute(f"UPDATE {stage} SET 店铺编号=''")
                assert not verify_pause(["订单号"], rule)["suggestedFields"]
                db.execute(f"UPDATE {stage} SET 订单号='009', 店铺编号='B'")
                db.execute(f"INSERT INTO {stage} VALUES (2,'','A','009','100','')")
                verify_pause(["店铺标记", "订单号"], rule, file_only=True)
                for placeholder in ("", "-", "--", "/", " 0 "):
                    db.execute(f"UPDATE {stage} SET 店铺编号=?", (placeholder,))
                    check = verify_pause(combined, rule, file_only=True)
                    assert check["missingFileRows"] == 2 and not check["suggestedFields"]
                db.execute(f"UPDATE {stage} SET 店铺编号='A'")
                _, same, _ = preview_staged_merge_plan(db, stage, "orders", combined, rule)
                assert not same["willAbort"] and same["review"]["shopCheck"] is None
                db.execute(f"DELETE FROM {stage} WHERE __row_no=2")
                db.execute(f"UPDATE {stage} SET 订单号='001'")
            db.execute("UPDATE orders SET 店铺标记='直营'")
            db.execute(f"UPDATE {stage} SET 店铺标记='改名', 店铺编号='A', 金额='120'")
            assert verify_pause(["订单号"], "overwrite")["suggestedFields"] == combined
            assert apply(combined)["overwrittenRows"] == 1
            db.execute(f"UPDATE {stage} SET 店铺编号='B', 金额='250'")
            assert apply(combined)["insertedRows"] == 1
            assert [tuple(r) for r in db.execute("SELECT 店铺编号,店铺标记,金额 FROM orders ORDER BY id")] == [
                ("A", "改名", "120"), ("B", "改名", "250")]
            db.execute("ALTER TABLE orders ADD COLUMN store_id VARCHAR DEFAULT '001'")
            db.execute(f"ALTER TABLE {stage} ADD COLUMN store_id VARCHAR DEFAULT '002'")
            _, plan, _ = preview_staged_merge_plan(db, stage, "orders", combined, "overwrite")
            assert plan["willAbort"] and plan["review"]["shopCheck"]["conflictFields"] == ["store_id"]
            # The two files now agree column by column, but each row still
            # identifies two different shops. No longer unique by adding both.
            db.execute(f"UPDATE {stage} SET store_id='001', 金额='900', 备注='待核'")
            for rule in ("overwrite", "fillEmpty"):
                _, plan, _ = preview_staged_merge_plan(db, stage, "orders", combined, rule)
                check = plan["review"]["shopCheck"]
                assert plan["willAbort"] and check["conflictingIds"] and not check["suggestedFields"]
                samples = merge_review_rows(db, stage, "orders", dict(
                    mergePlan=plan, uniqueFields=combined, conflictRule=rule), [*fields, "store_id"])
                assert {c["field"]: c["after"] for c in samples[0]["changes"]} == {"店铺编号": "B", "store_id": "001"}
                with TestCase().assertRaises(ImportValidationError) as refused:
                    apply(combined, rule)
                assert refused.exception.details["code"] == "IMPORT_MERGE_SHOP_CONFLICT"
                assert "同一行" in str(refused.exception)
            assert db.execute("SELECT 金额 FROM orders WHERE 店铺编号='B'").fetchone()[0] == "250"
            db.execute(f"UPDATE {stage} SET 订单号='009'")
            db.execute(f"INSERT INTO {stage} SELECT 2, * EXCLUDE(__row_no) FROM {stage}")
            _, plan, _ = preview_staged_merge_plan(db, stage, "orders", combined, "overwrite")
            assert plan["willAbort"] and plan["review"]["shopCheck"]["fileCollisionGroups"] == 1
            for table in ("orders", stage):
                db.execute(f"UPDATE {table} SET store_id=店铺编号")
            _, plan, _ = preview_staged_merge_plan(db, stage, "orders", combined, "overwrite")
            assert not plan["willAbort"] and plan["insertedRows"] == 1

            # An order number can be reused on a different platform, even if
            # neither file contains a shop column.
            db.execute("CREATE OR REPLACE TABLE orders AS SELECT 1 id, 'P1' 平台编号, '1' 订单号, '' 金额")
            db.execute(f"CREATE OR REPLACE TABLE {stage} AS SELECT 1 __row_no, 'P2' 平台编号, '1' 订单号, '20' 金额")
            for rule in ("overwrite", "fillEmpty"):
                _, plan, _ = preview_staged_merge_plan(db, stage, "orders", ["订单号"], rule)
                check = plan["review"]["shopCheck"]
                assert plan["willAbort"] and check["platformOnly"] and check["blocked"]
                assert check["suggestedFields"] == ["平台编号", "订单号"]
                with TestCase().assertRaises(ImportValidationError) as refused:
                    apply(["订单号"], rule)
                assert "平台编号待核" in str(refused.exception)
                assert db.execute("SELECT 平台编号, 金额 FROM orders").fetchone()[:] == ("P1", "")
            db.execute(f"UPDATE {stage} SET 平台编号='P1'")
            assert apply(["订单号"])["overwrittenRows"] == 1
            assert db.execute("SELECT 金额 FROM orders").fetchone()[0] == "20"


def test_merge_shop_http() -> None:
    """The browser's direct and preview paths must converge on the same guarded staging plan."""
    import dashboard_server
    from import_job_runtime import merge_recovery_ready
    from workspace_registry import resolve_workspace_store
    from workspace_snapshot import list_workspace_snapshots
    from workspace_snapshot_artifacts import load_verified_snapshot

    scope = DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY
    with tempfile.TemporaryDirectory(prefix="abcd-merge-shop-", dir=TMP_ROOT) as temporary:
        project = Path(temporary)
        database = project / "main.sqlite"
        with temporary_dashboard_server(project, database) as base:
            def upload(name, row):
                path = project / f"{name}.csv"
                path.write_text(f"店铺,单号,金额,备注\n{row}\n", encoding="utf-8")
                return request_import_upload(base, path, 15, request_key=f"shop-upload-{name}")["upload"]["uploadToken"]

            def settle(key, expected):
                result = wait_import_job(base, key, {"preview-ready", "succeeded", "failed", "preview-stale"}, 20)
                assert result["job"]["status"] == expected, result
                if expected == "succeeded":
                    result = wait_import_postprocess(base, key, 20)
                return result

            def plan(name, token, execution="preview", rule="overwrite", keys=("单号",), expected="preview-ready"):
                spec = {"requestKey": f"shop-{name}", "uploadToken": token, "execution": execution,
                        "action": "merge", "tableKey": table, "uniqueFields": list(keys), "conflictRule": rule}
                job = request_json(base, "/api/import-jobs", spec, 15)["job"]
                return settle(job["jobKey"], expected)

            def commit(job):
                return request_json_error(base, f"/api/import-jobs/{job['jobKey']}/commit",
                                          {"planDigest": job["planDigest"]}, 15)

            def rows(connection):
                return [tuple(row) for row in connection.execute(
                    f'SELECT "店铺","单号","金额","备注" FROM {quote_identifier(table)} ORDER BY "id"'
                ).fetchall()]

            created = request_json(base, "/api/import-jobs", {
                "requestKey": "shop-seed", "uploadToken": upload("seed", "甲店,001,100,"),
                "action": "create", "execution": "direct",
            }, 15)
            table = settle(created["job"]["jobKey"], "succeeded")["importResult"]["tableKey"]
            _, store = resolve_workspace_store(project, database, scope[1], expected_user_workspace_key=scope[0])
            incoming = upload("incoming", "乙店,001,250,乙店备注")
            with store.connect(read_only=True, purpose="merge-original") as connection:
                original = rows(connection)
            assert len(original) == 1 and original[0][:3] == ("甲店", "001", "100")
            for execution, rule in (("direct", "overwrite"), ("preview", "fillEmpty")):
                paused = plan(execution, incoming, execution, rule)
                job = paused["job"]
                merge = paused["preview"]["customRulePreview"]["mergePlan"]
                assert paused["preview"]["requiresChoice"] and job["uploadToken"] == incoming
                assert merge["willAbort"] and not merge["recoveryRequired"] and not paused.get("importResult")
                check = merge["review"]["shopCheck"]
                assert check["blocked"] and check["suggestedFields"] == ["店铺", "单号"]
                assert (check["collisionGroups"], check["affectedFileRows"], check["affectedTargetRows"]) == (1, 1, 1)
                assert "乙店备注" not in json.dumps(paused, ensure_ascii=False)
                sample = request_get_json(base, f"/api/import-jobs/{job['jobKey']}?mergeReview={job['planDigest']}", 15)
                assert sample["rows"][0]["changes"] == [{"field": "店铺", "before": "甲店", "after": "乙店"}]
                status, refused = commit(job)
                assert status == 409 and refused["code"] == "IMPORT_MERGE_SHOP_CONFLICT" and not refused["committed"], refused
                assert plan(execution, incoming, execution, rule)["job"]["planDigest"] == job["planDigest"]
            with store.connect(read_only=True, purpose="merge-blocked") as connection:
                assert rows(connection) == original
            with patch("import_job_plan.stage_import_job_upload", side_effect=AssertionError("parsed file twice")):
                safe = plan("composite", incoming, keys=("店铺", "单号"))
                job = safe["job"]
                assert not safe["preview"]["customRulePreview"]["mergePlan"]["recoveryRequired"]
                assert commit(job)[0] == 202
                inserted = settle(job["jobKey"], "succeeded")
                assert inserted["importResult"]["insertedRows"] == 1 and not inserted.get("recoverySnapshot")
            with store.connect(read_only=True, purpose="merge-composite") as connection:
                both = rows(connection)
            assert both == [*original, ("乙店", "001", "250", "乙店备注")], both
            same = upload("same", "甲店,001,400,已补齐")
            keys = ("店铺", "单号")
            fill = plan("fill", same, rule="fillEmpty", keys=keys)["job"]
            assert list_workspace_snapshots(project, database, *scope) == []
            with ThreadPoolExecutor(max_workers=2) as executor:
                for status, receipt in executor.map(commit, (fill, fill)):
                    assert status in (200, 202), receipt
            done = settle(fill["jobKey"], "succeeded")
            snapshot = done["recoverySnapshot"]
            assert snapshot["status"] == "ready" and snapshot["reason"] == "before-import-merge"
            assert merge_recovery_ready(fill, snapshot)
            assert not merge_recovery_ready(fill, snapshot, request_key="another-merge-in-the-same-workspace")
            for field, other in (("userWorkspaceKey", "other"), ("sourceWorkspaceKey", "other"),
                                 ("status", "invalid"), ("manifestSha256", ""), ("reason", "before-connector-merge")):
                assert not merge_recovery_ready(fill, {**snapshot, field: other})
            replayed = commit(fill)[1]["job"]
            assert replayed["status"] == "succeeded" and replayed["result"]["recoverySnapshot"] == snapshot
            assert request_get_json(base, f"/api/import-jobs/{fill['jobKey']}", 15)["recoverySnapshot"] == snapshot
            no_changes = plan("unchanged", same, "direct", "fillEmpty", keys, expected="succeeded")
            assert not no_changes.get("recoverySnapshot") and no_changes["importResult"]["updatedRows"] == 0
            stale = plan("stale", upload("race", "甲店,001,400,新备注"), keys=keys)["job"]
            schedule = dashboard_server.schedule_persistent_import_job

            def change_after_confirmation(*args, **kwargs):
                # The HTTP handler has committed the user's confirmation. A competing
                # writer wins the workspace lock just before the worker starts.
                with store.connect(purpose="merge-race") as other:
                    other.execute(f"UPDATE {quote_identifier(table)} SET 金额='101' WHERE 店铺='甲店'")
                    other.commit()
                return schedule(*args, **kwargs)

            with patch.object(dashboard_server, "schedule_persistent_import_job", new=change_after_confirmation):
                status, accepted = commit(stale)
                assert status == 202 and accepted["job"]["status"] == "committing", accepted
            settle(stale["jobKey"], "preview-stale")
            assert len(list_workspace_snapshots(project, database, *scope)) == 1
            _, path, digest = load_verified_snapshot(project, *scope, snapshot["snapshotKey"])
            assert digest == snapshot["manifestSha256"]
            with closing(load_duckdb(ROOT).connect(str(path), read_only=True)) as before:
                assert rows(before) == both
            with workspace_database(store.descriptor, read_only=True, purpose="merge-verified", project_root=ROOT) as connection:
                assert rows(connection) == [("甲店", "001", "101", "已补齐"), both[1]]
                events = list_audit_events(connection, user_workspace_key=scope[0], workspace_key=scope[1])
                relevant = [event for event in events if event["requestKey"] in
                            {"shop-direct", "shop-preview", "shop-stale", "shop-fill"}]
                assert len(relevant) == 1 and relevant[0]["requestKey"] == "shop-fill", relevant
                assert relevant[0]["details"]["recoverySnapshotKey"] == snapshot["snapshotKey"]
                assert relevant[0]["details"]["recoverySnapshotDigest"] == digest
            corrected = plan("correction", upload("correction", "甲店,001,150,更正"), "direct", keys=keys, expected="succeeded")
            assert corrected["importResult"]["overwrittenRows"] == 1 and corrected["importResult"]["insertedRows"] == 0
            assert corrected["recoverySnapshot"]["snapshotKey"] != snapshot["snapshotKey"]
            with store.connect(read_only=True, purpose="merge-corrected") as connection:
                assert rows(connection) == [("甲店", "001", "150", "更正"), both[1]]


def test_persistent_import_runtime_contracts() -> None:
    from storage_engine import DuckDBImportEngine, workspace_store
    from import_dashboard_data import (
        ImportValidationError,
        build_staged_import_preview,
        insert_import_job,
        load_import_commit_receipts,
        merge_staged_table,
        preview_staged_merge_plan,
        stage_uploaded_table,
        staged_unique_key_quality,
        staging_columns,
        table_import_revision,
    )
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_UPLOAD_TABLE
    from import_job_runtime import (
        ImportRuntimeConflict,
        ImportRuntimeError,
        ImportRuntimeNotFound,
        ImportRuntimeQuotaExceeded,
        cleanup_expired_import_runtime,
        cleanup_job_artifacts,
        create_import_job,
        ensure_import_runtime_tables,
        find_import_job_for_request,
        get_import_job,
        get_upload,
        list_import_job_summaries,
        list_import_runtime_jobs_for_summary,
        parse_json_object,
        persist_upload_stream,
        read_import_job_recovery_page,
        reusable_import_staging,
        seal_import_staging,
        stage_table_for_upload,
        update_import_job,
    )

    temp_base = ROOT / "tmp"
    temp_base.mkdir(parents=True, exist_ok=True)
    for diagnostic, code in (
        ("Invalid Input Error: arrow_scan: get_next failed(): IOError: INTERNAL Error: negative offset", "DUCKDB_CSV_INTERNAL_ERROR"),
        ("Out of Memory Error: failed to allocate block", "DUCKDB_CSV_OUT_OF_MEMORY"),
    ):
        mapped = DuckDBImportEngine._duckdb_csv_error(RuntimeError(diagnostic))
        assert_true(mapped.details.get("code") == code, "engine errors must not be reported as malformed CSV")
    with closing(sqlite3.connect(":memory:")) as unsupported_connection:
        try:
            ensure_import_runtime_tables(unsupported_connection)
            raise AssertionError("ordinary import runtime must reject SQLite connections")
        except ImportRuntimeError:
            pass
        for callback in (
            lambda: stage_uploaded_table(
                unsupported_connection,
                "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa",
                "unsupported.csv",
                b"k\n1\n",
            ),
            lambda: table_import_revision(unsupported_connection, ""),
            lambda: preview_staged_merge_plan(
                unsupported_connection,
                "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa",
                "target",
                ["k"],
                "overwrite",
            ),
            lambda: merge_staged_table(
                unsupported_connection,
                "target",
                "unsupported.csv",
                "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa",
                operation="merge",
                unique_fields=["k"],
                conflict_rule="overwrite",
            ),
        ):
            try:
                callback()
                raise AssertionError("ordinary import helpers must reject SQLite connections")
            except ImportValidationError:
                pass
    temporary = tempfile.TemporaryDirectory(prefix="abcd-import-runtime-", dir=temp_base)
    runtime_root = Path(temporary.name)
    database = runtime_root / "runtime.duckdb"
    load_duckdb(ROOT).connect(str(database)).close()
    descriptor = WorkspaceStorageDescriptor("duckdb", database, "user-main", "main")
    connection = connect_workspace_database(
        descriptor,
        purpose="persistent-import-runtime-regression",
        project_root=ROOT,
    )
    try:
        # The bad row is beyond DuckDB's CSV sample and aborts the transaction
        # during staging. Cleanup must leave the first validation error intact.
        late_csv = runtime_root / "late-invalid.csv"
        late_csv.write_bytes(b"order_no,amount\n" + b"A,10\n" * 240000 + b"B,20,EXTRA\n")
        try:
            with connection:
                stage_uploaded_table(
                    connection,
                    "__abcd_import_stage_0123456789abcdef01234567",
                    late_csv.name,
                    late_csv,
                    import_engine=workspace_store(descriptor, project_root=ROOT).import_engine(),
                    allowed_root=runtime_root,
                )
            raise AssertionError("malformed records after the CSV sample must fail staging")
        except ImportValidationError as error:
            assert_true(error.details.get("sourceRow") == 240002, "preserve the failing CSV row after rollback")
            assert_true(error.details.get("actualColumns") == 3, "preserve the CSV shape diagnostic")
        assert_true(connection.execute("SELECT 1").fetchone()[0] == 1, "failed staging must leave no aborted transaction")

        with connection:
            token = "upload_0123456789abcdef0123456789abcdef"
            connection.execute('CREATE TABLE "导入上传暂存" ("上传令牌" TEXT PRIMARY KEY)')
            connection.execute('INSERT INTO "导入上传暂存" VALUES (?)', (token,))
            connection.execute('CREATE TABLE "导入执行任务" ("任务键" TEXT PRIMARY KEY)')
            ensure_import_runtime_tables(connection)
            row = connection.execute('SELECT "上传请求键", "暂存表名" FROM "导入上传暂存"').fetchone()
            assert_true(tuple(row) == (f"legacy-{token}", stage_table_for_upload(token)), "legacy staging migration")
            connection.execute('CREATE INDEX idx_abcd_import_job_scope ON "导入执行任务" ("任务键")')
            ensure_import_runtime_tables(connection)
            assert_true(
                not connection.execute("SELECT 1 FROM duckdb_indexes() WHERE index_name = 'idx_abcd_import_job_scope'").fetchone(),
                "remove obsolete import indexes on repeated checks",
            )
            connection.rollback()

        try:
            persist_upload_stream(
                connection,
                runtime_root,
                "user-main",
                "main",
                "quota.csv",
                io.BytesIO(b"a\n123\n"),
                6,
                request_key="quota-1",
                max_body_bytes=100,
                scope_quota_bytes=5,
                user_quota_bytes=100,
            )
            raise AssertionError("scope quota must reject before writing a file")
        except ImportRuntimeQuotaExceeded:
            pass
        runtime_files = list((runtime_root / "workspaces" / ".import-runtime").rglob("*"))
        assert_true(not [path for path in runtime_files if path.is_file()], "quota rejection must not retain a partial upload")

        shared_content = b"k,v\nA,1\n"
        upload = persist_upload_stream(
            connection,
            runtime_root,
            "user-main",
            "main",
            "shared.csv",
            io.BytesIO(shared_content),
            len(shared_content),
            request_key="shared-1",
            max_body_bytes=100,
        )
        replay = persist_upload_stream(
            connection,
            runtime_root,
            "user-main",
            "main",
            "shared.csv",
            io.BytesIO(shared_content),
            len(shared_content),
            request_key="shared-1",
            max_body_bytes=100,
        )
        assert_true(replay["uploadToken"] == upload["uploadToken"], "upload retry must replay the scoped token")
        first_job, _ = create_import_job(
            connection,
            upload_token=upload["uploadToken"],
            user_workspace_key="user-main",
            workspace_key="main",
            execution="preview",
            action="create",
            request_key="shared-job-1",
            project_root=runtime_root,
            actor="finance-editor",
            role="editor",
            source="frontend",
        )
        second_job, _ = create_import_job(
            connection,
            upload_token=upload["uploadToken"],
            user_workspace_key="user-main",
            workspace_key="main",
            execution="direct",
            action="create",
            request_key="shared-job-2",
            project_root=runtime_root,
            actor="finance-editor",
            role="editor",
            source="frontend",
        )
        assert_true(first_job["stagingTable"] == second_job["stagingTable"], "one upload must own one reusable staging table")
        assert_true(
            (first_job["actor"], first_job["role"], first_job["source"]) == ("finance-editor", "editor", "frontend"),
            "durable jobs must retain the original audit identity",
        )
        historical_row = {"jobKey": "synthetic-business-history", "status": "failed"}
        with patch.object(connection, "execute", wraps=connection.execute) as queries:
            summaries = list_import_job_summaries(
                connection, runtime_root, "user-main", "main", legacy_jobs=[historical_row],
            )
        uploads_read = [
            call for call in queries.call_args_list
            if f'"{IMPORT_UPLOAD_TABLE}"' in call.args[0] and '"上传令牌"' in call.args[0]
            and "SELECT" in call.args[0]
        ]
        assert len(uploads_read) == 1
        assert tuple(uploads_read[0].args[1][-2:]) == ("user-main", "main")
        assert_true(
            {row["jobKey"]: row.get("requestScope") for row in summaries[:-1]} == {
                job["jobKey"]: {"userWorkspaceKey": job["userWorkspaceKey"], "workspaceKey": job["workspaceKey"]}
                for job in (first_job, second_job)
            },
            "durable task summaries must carry their persisted scope without a dashboard wrapper",
        )
        assert_true(summaries[-1] == historical_row, "historical business rows must not invent a durable scope")

        connection.execute(
            f'CREATE TEMP TABLE "{IMPORT_UPLOAD_TABLE}" AS '
            'SELECT * REPLACE (upper("上传令牌") COLLATE NOCASE AS "上传令牌") '
            f'FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
            (upload["uploadToken"],),
        )
        try:
            legacy_upload = get_upload(connection, upload["uploadToken"], "user-main", "main", project_root=runtime_root)
            assert legacy_upload["uploadToken"] == upload["uploadToken"].upper()
            legacy_summary, = list_import_job_summaries(
                connection, runtime_root, "user-main", "main", durable_jobs=[first_job],
            )
            assert legacy_summary["filename"] == legacy_upload["filename"]

            token = upload["uploadToken"]
            upload_table = f'"{IMPORT_UPLOAD_TABLE}"'
            point_query = f'SELECT * FROM (SELECT * FROM {upload_table} WHERE "上传令牌" = ? LIMIT 1) AS candidate '
            template = f'FROM {upload_table} WHERE "上传令牌" COLLATE "binary" = ?'
            connection.executemany(
                f'INSERT INTO {upload_table} SELECT * REPLACE ('
                '? AS "上传令牌", ? AS "用户工作区键", ? AS "沙盒工作区键") ' + template,
                [
                    (token, "other-user", "main", token.upper()),
                    (token.capitalize(), "user-main", "other-sandbox", token.upper()),
                ],
            )
            padding_jobs = [
                {**second_job, "uploadToken": f"fixture_{index:032d}"} for index in range(499)
            ]
            connection.executemany(
                f'INSERT INTO {upload_table} SELECT * REPLACE (? AS "上传令牌") ' + template,
                [(job["uploadToken"], token.upper()) for job in padding_jobs],
            )
            try:
                expected = get_upload(connection, token, "user-main", "main", project_root=runtime_root)
            except ImportRuntimeNotFound as error:
                expected = error
            with patch.object(connection, "execute", wraps=connection.execute) as queries:
                try:
                    actual = list_import_job_summaries(
                        connection, runtime_root, "user-main", "main", durable_jobs=[first_job, *padding_jobs],
                    )
                except ImportRuntimeNotFound as error:
                    actual = error
            if isinstance(expected, ImportRuntimeNotFound):
                assert isinstance(actual, ImportRuntimeNotFound) and str(actual) == str(expected)
            else:
                assert len(actual) == 500 and actual[0]["filename"] == expected["filename"]
            assert [call.args[1] for call in queries.call_args_list if call.args[0].startswith(point_query)] == [
                (token, "user-main", "main"),
            ]
        finally:
            connection.execute(f'DROP TABLE temp.main."{IMPORT_UPLOAD_TABLE}"')

        for wrong_scope in (("other-user", "main"), ("user-main", "other-sandbox")):
            try:
                list_import_job_summaries(connection, runtime_root, *wrong_scope, durable_jobs=[first_job])
                raise AssertionError("a summary must not publish uploads from a different scope")
            except ImportRuntimeNotFound as error:
                assert str(error) == "上传暂存不存在或已过期"

        staging_select = f'SELECT "暂存JSON" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?'
        staging_update = f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "暂存JSON" = ? WHERE "上传令牌" = ?'
        preview_select = f'SELECT "预演JSON" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?'
        preview_update = f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "预演JSON" = ? WHERE "任务键" = ?'
        staging_key = (upload["uploadToken"],)
        preview_key = (first_job["jobKey"],)
        original_staging = connection.execute(staging_select, staging_key).fetchone()[0]
        original_preview = connection.execute(preview_select, preview_key).fetchone()[0]
        fixture_staging = '{"unusedSchema":"summary-staging-marker"}'
        fixture_preview = '{"sample":"summary-preview-marker"}'
        connection.execute(staging_update, (fixture_staging, *staging_key))
        connection.execute(preview_update, (fixture_preview, *preview_key))
        try:
            assert get_upload(connection, upload["uploadToken"], "user-main", "main", project_root=runtime_root)["staging"] == {
                "unusedSchema": "summary-staging-marker",
            }
            assert get_import_job(connection, first_job["jobKey"], "user-main", "main")["preview"] == {
                "sample": "summary-preview-marker",
            }
            with patch("import_job_runtime.parse_json_object", wraps=parse_json_object) as decode:
                projection = list_import_job_summaries(
                    connection, runtime_root, "user-main", "main", legacy_jobs=[historical_row],
                )
            assert projection == summaries
            decoded_details = {call.args[0] for call in decode.call_args_list} & {fixture_staging, fixture_preview}
            assert not decoded_details, f"import summaries decoded detail JSON: {sorted(decoded_details)}"
        finally:
            connection.execute(staging_update, (original_staging, *staging_key))
            connection.execute(preview_update, (original_preview, *preview_key))

        original_upload = get_upload(connection, upload["uploadToken"], "user-main", "main", project_root=runtime_root)
        missing_file = Path(original_upload["path"]).with_name("summary-file-no-longer-present.csv")
        upload_settings = '"状态" = ?, "过期时间" = ?, "存储路径" = ?'
        update_upload = f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET {upload_settings} WHERE "上传令牌" = ?'
        connection.execute(update_upload, ("expired", "2000-01-01T00:00:00", str(missing_file), upload["uploadToken"]))
        try:
            missing_summary, = list_import_job_summaries(
                connection, runtime_root, "user-main", "main", durable_jobs=[first_job],
            )
            assert missing_summary["filename"] == "shared.csv"
            connection.execute(update_upload, (
                "expired", "2000-01-01T00:00:00", str(runtime_root / "other-path.csv"), upload["uploadToken"],
            ))
            try:
                list_import_job_summaries(
                    connection, runtime_root, "user-main", "main", durable_jobs=[
                        first_job, {**second_job, "uploadToken": "invalid"},
                    ],
                )
                raise AssertionError("summary upload validation must reject a path outside the scoped directory")
            except ImportRuntimeConflict as error:
                assert str(error) == "上传暂存文件路径不安全"
        finally:
            connection.execute(update_upload, (
                original_upload["status"], original_upload["expiresAt"], original_upload["path"], upload["uploadToken"],
            ))
        preloaded_receipt = insert_import_job(connection, {"tableKey": "orders", "status": "success"})
        older_receipt = insert_import_job(connection, {"tableKey": "orders", "status": "success"})
        durable_copies = [
            {**job, "status": status, "tableKey": "orders", "result": {"importResult": {"jobKey": receipt["jobKey"]}}}
            for job, status, receipt in (
                (first_job, "failed", preloaded_receipt),
                (second_job, "succeeded", older_receipt),
            )
        ]
        with patch("import_dashboard_data.load_import_commit_receipts", wraps=load_import_commit_receipts) as load_commits:
            linked = list_import_job_summaries(
                connection, runtime_root, "user-main", "main",
                legacy_jobs=[preloaded_receipt, historical_row], durable_jobs=durable_copies,
            )
            load_commits.assert_called_once_with(connection, {older_receipt["jobKey"]})
        assert linked[0]["committedAt"] == preloaded_receipt["createdAt"]
        assert linked[1]["committedAt"] == older_receipt["createdAt"]
        assert linked[0]["status"] == "failed" and linked[0]["createdAt"] == first_job["createdAt"]
        assert linked[2:] == [historical_row]

        durable_copies[1]["tableKey"] = "another-source"
        mismatched, = list_import_job_summaries(
            connection, runtime_root, "user-main", "main", durable_jobs=durable_copies[1:],
        )
        assert "committedAt" not in mismatched
        staging_table = first_job["stagingTable"]
        connection.execute(
            f'CREATE TABLE "{staging_table}" ("__row_no" BIGINT PRIMARY KEY, "k" TEXT, "v" TEXT)'
        )
        connection.execute(f'INSERT INTO "{staging_table}" VALUES (1, ?, ?)', ("A", "1"))
        staged = seal_import_staging(
            connection, upload["uploadToken"], "user-main", "main", staging_table, {"rowCount": 1}, upload["sha256"],
        )
        persisted_upload = get_upload(connection, upload["uploadToken"], "user-main", "main", project_root=runtime_root)
        assert reusable_import_staging(connection, persisted_upload, staging_table) == staged
        assert reusable_import_staging(connection, {**persisted_upload, "sha256": "different"}, staging_table) is None
        for field in ("uploadDigest", "stagingDigest"):
            legacy_receipt = {**persisted_upload, "staging": {**staged, field: "历史无效摘要"}}
            assert reusable_import_staging(connection, legacy_receipt, staging_table) is None
            try:
                reusable_import_staging(connection, legacy_receipt, staging_table, sealed=True)
            except ImportRuntimeConflict as error:
                assert error.details["code"] == "IMPORT_STAGING_DIGEST_MISMATCH"
            else:
                raise AssertionError("confirmed staging must reject malformed digest text")
        connection.execute(f'UPDATE "{staging_table}" SET "v" = ?', ("2",))
        assert reusable_import_staging(connection, persisted_upload, staging_table) is None
        cleanup_job_artifacts(connection, first_job, delete_upload=True, project_root=runtime_root)
        assert_true(
            database_table_exists(connection, first_job["stagingTable"]),
            "cleaning one job must preserve a staging table shared by another job",
        )
        update_import_job(connection, first_job["jobKey"], "user-main", "main", status="failed")
        update_import_job(connection, second_job["jobKey"], "user-main", "main", status="failed")
        cleanup_job_artifacts(connection, first_job, delete_upload=True, project_root=runtime_root)
        assert_true(
            not database_table_exists(connection, first_job["stagingTable"]),
            "shared staging must be reclaimable after every referencing job is terminal",
        )
        assert_true(
            connection.execute(
                'SELECT "状态" FROM "导入上传暂存" WHERE "上传令牌" = ?',
                (upload["uploadToken"],),
            ).fetchone()[0] == "consumed",
            "terminal shared upload cleanup must mark the upload consumed",
        )
        expired_upload = persist_upload_stream(
            connection,
            runtime_root,
            "user-main",
            "main",
            "expired.csv",
            io.BytesIO(b"a\n1\n"),
            4,
            request_key="expired-1",
            max_body_bytes=100,
        )
        connection.execute(
            'UPDATE "导入上传暂存" SET "过期时间" = ? WHERE "上传令牌" = ?',
            ("2000-01-01T00:00:00", expired_upload["uploadToken"]),
        )
        cleaned = cleanup_expired_import_runtime(connection, runtime_root, "user-main", "main")
        assert_true(cleaned["expiredUploads"] == 1, "expired inactive uploads must be reclaimed")
        connection.commit()

        outside = runtime_root / "outside.csv"
        outside.write_bytes(b"secret")
        bounded_upload = persist_upload_stream(
            connection,
            runtime_root,
            "user-main",
            "main",
            "bounded.csv",
            io.BytesIO(b"a\n1\n"),
            4,
            request_key="bounded-1",
            max_body_bytes=100,
        )
        connection.execute(
            'UPDATE "导入上传暂存" SET "存储路径" = ? WHERE "上传令牌" = ?',
            (str(outside), bounded_upload["uploadToken"]),
        )
        try:
            get_upload(
                connection,
                bounded_upload["uploadToken"],
                "user-main",
                "main",
                project_root=runtime_root,
            )
            raise AssertionError("out-of-scope upload paths must be rejected")
        except ImportRuntimeConflict:
            pass
        connection.rollback()

        ensure_import_runtime_tables(connection)
        table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)
        connection.execute(
            f'CREATE TEMP TABLE {table} AS SELECT * REPLACE ('
            '"任务键" COLLATE NOCASE AS "任务键", '
            '"用户工作区键" COLLATE NOCASE AS "用户工作区键", '
            '"沙盒工作区键" COLLATE NOCASE AS "沙盒工作区键", '
            '"请求幂等键" COLLATE NOCASE AS "请求幂等键") '
            f'FROM {table} LIMIT 0'
        )
        connection.executemany(
            f'INSERT INTO {table} ("任务键", "用户工作区键", "沙盒工作区键", "请求幂等键") VALUES (?, ?, ?, ?)',
            [
                ("IMPORTJOB_legacyReceipt", "user-main", "main", "original-request"),
                (" importjob_legacyreceipt ", "user-main", "main", "replayed-request"),
                ("importjob_foreignreceipt", "user-other", "main", "replayed-request"),
                ("IMPORTJOB_ambiguousReceipt", "user-main", "main", "duplicate-main"),
                ("importjob_ambiguousreceipt", "user-other", "main", "duplicate-foreign"),
            ],
        )
        original = get_import_job(connection, "IMPORTJOB_legacyReceipt", "user-main", "main", ensure_tables=False)
        assert original["requestKey"] == "original-request"
        assert find_import_job_for_request(connection, "replayed-request", "user-main", "main") == original
        assert find_import_job_for_request(connection, "replayed-request", "user-main", "sibling") is None
        assert find_import_job_for_request(connection, " replayed-request ", "user-main", "main") is None
        foreign = find_import_job_for_request(connection, "replayed-request", "user-other", "main")
        assert foreign is not None and foreign["jobKey"] == "importjob_foreignreceipt"
        for wrong_scope in (("USER-MAIN", "main"), ("user-main", "MAIN")):
            with patch("import_job_runtime._job_from_row", side_effect=AssertionError("out-of-scope row decoded")):
                try:
                    get_import_job(connection, original["jobKey"], *wrong_scope, ensure_tables=False)
                except ImportRuntimeNotFound:
                    pass
                else:
                    raise AssertionError("a task lookup must match both exact workspace keys")
            try:
                update_import_job(connection, original["jobKey"], *wrong_scope, message="must not be stored")
            except ImportRuntimeNotFound:
                pass
            else:
                raise AssertionError("a task write must match both exact workspace keys")
        assert get_import_job(connection, original["jobKey"], "user-main", "main", ensure_tables=False) == original
        update_import_job(connection, original["jobKey"], "user-main", "main", message="scope verified")
        updated = get_import_job(connection, original["jobKey"], "user-main", "main", ensure_tables=False)
        assert updated["jobKey"] == original["jobKey"] and updated["message"] == "scope verified"
        ambiguous_key = "importjob_ambiguousreceipt"
        try:
            update_import_job(connection, ambiguous_key, "user-main", "main", message="ambiguous write")
        except ImportRuntimeNotFound:
            pass
        else:
            raise AssertionError("an ambiguous legacy key must not update a task")
        assert [row[0] for row in connection.execute(
            f'SELECT "消息" FROM {table} WHERE "任务键" = ?', (ambiguous_key,),
        ).fetchall()] == [None, None]

        local_scope = ("user-main", "main")
        first_key, second_key = "importjob_scoped_first", "importjob_scoped_second"
        created_at = "2000-01-01T00:00:00"
        connection.executemany(
            f'INSERT INTO {table} ("任务键", "用户工作区键", "沙盒工作区键", "请求幂等键", '
            '"状态", "创建时间", "更新时间", "预演JSON") VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [
                ("importjob_case_owner", "USER-MAIN", "main", "case-owner", "planning", created_at, "2100-01-01", "{}"),
                ("importjob_case_sandbox", "user-main", "MAIN", "case-sandbox", "planning", created_at, "2100-01-01", "{}"),
                (first_key, *local_scope, "scoped-first", "planning", created_at, "2099-01-02", '{}'),
                (second_key, *local_scope, "scoped-second", "committing", created_at, "2099-01-01", '{"columns":["a"]}'),
            ],
        )
        # Filtering before LIMIT prevents newer foreign rows from crowding out local tasks.
        summaries = list_import_runtime_jobs_for_summary(connection, *local_scope, limit=2)
        assert [job["jobKey"] for job in summaries] == [first_key, second_key]
        assert [job["preview"] for job in summaries] == [{}, {}]
        for request_key in ("case-owner", "case-sandbox"):
            assert find_import_job_for_request(connection, request_key, *local_scope) is None
        local = find_import_job_for_request(connection, "scoped-second", *local_scope)
        assert local["jobKey"] == second_key and local["preview"] == {"columns": ["a"]}
        assert find_import_job_for_request(connection, "SCOPED-SECOND", *local_scope) == local

        first_page, cursor = read_import_job_recovery_page(connection, *local_scope, excluded_job_keys=(), after=None, limit=1)
        assert [job["jobKey"] for job in first_page] == [first_key]
        assert cursor == (created_at, first_key)
        next_page, end = read_import_job_recovery_page(connection, *local_scope, excluded_job_keys=(), after=cursor, limit=2)
        assert [job["jobKey"] for job in next_page] == [second_key] and end is None
    finally:
        connection.close()
        temporary.cleanup()

    with tempfile.TemporaryDirectory(prefix="abcd-merge-runtime-", dir=temp_base) as merge_temporary:
        merge_database = Path(merge_temporary) / "merge.duckdb"
        load_duckdb(ROOT).connect(str(merge_database)).close()
        merge_descriptor = WorkspaceStorageDescriptor("duckdb", merge_database, "user-main", "main")
        merge_connection = connect_workspace_database(
            merge_descriptor,
            purpose="persistent-import-merge-regression",
            project_root=ROOT,
        )
        stage = "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa"
        merge_connection.execute(
            f'CREATE TABLE "{stage}" ("__row_no" BIGINT PRIMARY KEY, "k" VARCHAR, "v" VARCHAR, "extra" VARCHAR)'
        )
        merge_connection.execute(
            f"INSERT INTO \"{stage}\" (\"__row_no\", \"k\", \"v\") VALUES (1, '', 'empty'), (2, 'x', 'old'), (3, 'x', 'new')"
        )
        merge_connection.execute('CREATE SEQUENCE "target_id_seq" START 1')
        merge_connection.execute(
            'CREATE TABLE "target" ('
            '"id" BIGINT PRIMARY KEY DEFAULT nextval(\'target_id_seq\'), "k" VARCHAR, "v" VARCHAR, "extra" VARCHAR)'
        )
        merge_connection.execute(
            'CREATE TABLE "应用导航" ('
            '"id" BIGINT PRIMARY KEY, "模块键" VARCHAR, "模块名称" VARCHAR, '
            '"模块类型" VARCHAR, "数据表键" VARCHAR, "排序" BIGINT, '
            '"创建时间" VARCHAR, "更新时间" VARCHAR)'
        )
        merge_connection.execute(
            "INSERT INTO \"应用导航\" VALUES (1, 'target', 'target', 'table', 'target', 10, '', '')"
        )
        try:
            preview, _ = build_staged_import_preview(merge_connection, stage, "empty-key.csv", action="create")
            match, = preview["matches"]
            assert_true(
                match["policyQuality"] is None and match["policyMergePlan"] is None,
                "matching a table without a saved unique key must leave both policy projections null",
            )
            quality, plan, _ = preview_staged_merge_plan(
                merge_connection, stage, "target", ["k"], "overwrite"
            )
            assert_true(
                quality["emptyKeyRows"] == 1 and plan["insertedRows"] == 2,
                "empty unique keys must remain passthrough inserts",
            )
            merged = merge_staged_table(
                merge_connection,
                "target",
                "empty-key.csv",
                stage,
                operation="merge",
                unique_fields=["k"],
                conflict_rule="overwrite",
            )
            rows = [
                tuple(row)
                for row in merge_connection.execute('SELECT "k", "v" FROM "target" ORDER BY "id"')
            ]
            assert_true(
                merged["insertedRows"] == 2 and rows == [("", "empty"), ("x", "new")],
                "set merge must match its empty-key preview",
            )

            preview, _ = build_staged_import_preview(merge_connection, stage, "empty-key.csv", action="create")
            match, = preview["matches"]
            assert_true(
                match["policyQuality"] == {
                    "totalRows": 0,
                    "uniqueFields": ["k"],
                    "validKeyRows": 0,
                    "emptyKeyRows": 0,
                    "partialEmptyKeyRows": 0,
                    "distinctKeys": 0,
                    "duplicateKeyCount": 0,
                    "duplicateRowsInFile": 0,
                } and match["policyMergePlan"] is None,
                "matching a table with a saved unique key must retain zero counts and a null merge plan",
            )

            merge_connection.execute(f'DELETE FROM "{stage}"')
            merge_connection.executemany(
                f'INSERT INTO "{stage}" VALUES (?, ?, ?, ?)',
                [(1, " x ", "  first  ", "  second  "), (2, "y", "   ", "replacement")],
            )
            merge_connection.execute('UPDATE "target" SET "v" = NULL, "extra" = \' \' WHERE "k" = \'x\'')
            merge_connection.execute('INSERT INTO "target" ("k", "v", "extra") VALUES (?, ?, ?)', ("y", " ", "kept"))
            _, fill_plan, _ = preview_staged_merge_plan(merge_connection, stage, "target", ["k"], "fillEmpty")
            filled = merge_staged_table(
                merge_connection, "target", "fill-empty.csv", stage,
                operation="merge", unique_fields=["k"], conflict_rule="fillEmpty", merge_recovery_ready=True,
            )
            fill_counts = {
                "updatedRows": 1, "skippedRows": 1, "insertedRows": 0,
                "overwrittenRows": 0, "existingConflictRows": 2,
            }
            assert_true(
                {key: fill_plan[key] for key in fill_counts} == {key: filled[key] for key in fill_counts} == fill_counts,
                "filling two fields must count as one updated row in the preview and result",
            )
            rows = [tuple(row) for row in merge_connection.execute('SELECT "k", "v", "extra" FROM "target" ORDER BY "k"')]
            assert_true(
                rows == [("", "empty", None), ("x", "  first  ", "  second  "), ("y", " ", "kept")],
                "fill-empty merge must copy raw nonblank values and preserve other fields",
            )

            merge_connection.execute(f'DELETE FROM "{stage}"')
            merge_connection.executemany(
                f'INSERT INTO "{stage}" VALUES (?, ?, ?, ?)',
                [(1, None, " ", None), (2, " ", "\u3000", None), (3, " A ", None, None),
                 (4, "A", "  ", None), (5, "A", "B", None), (6, " A ", "B", None),
                 (7, "a", "B", None), (8, "", "B", None)],
            )
            columns = staging_columns(merge_connection, stage)
            with (
                patch("import_dashboard_data.staging_columns", return_value=columns),
                patch.object(merge_connection, "execute", wraps=merge_connection.execute) as statements,
            ):
                quality = staged_unique_key_quality(merge_connection, stage, ["k", "v"])
            assert_true(quality == {
                "totalRows": 8, "uniqueFields": ["k", "v"], "validKeyRows": 6,
                "emptyKeyRows": 2, "partialEmptyKeyRows": 3, "distinctKeys": 4,
                "duplicateKeyCount": 2, "duplicateRowsInFile": 2,
            }, "normalization must keep all-empty and partially empty composite groups distinct")
            assert_true(statements.call_count == 1, "staged key quality must use one aggregate query")
        finally:
            merge_connection.close()


def test_import_runtime_point_queries_use_index() -> None:
    from import_job_runtime import get_import_job, get_upload, mark_upload_consumed, update_import_job
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="abcd-indexed-import-jobs-", dir=TMP_ROOT) as temporary:
        database = Path(temporary) / "jobs.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "user-main", "main")
        with workspace_database(descriptor, project_root=ROOT) as connection:
            tables = {
                quote_identifier(IMPORT_EXECUTION_JOB_TABLE): '"任务键"',
                quote_identifier(IMPORT_UPLOAD_TABLE): '"上传令牌"',
            }
            for table, key_column in tables.items():
                connection.execute(
                    f'CREATE TABLE {table} ({key_column} VARCHAR PRIMARY KEY, "用户工作区键" VARCHAR, '
                    '"沙盒工作区键" VARCHAR, "更新时间" VARCHAR, "状态" VARCHAR)'
                )
                connection.execute(
                    f"INSERT INTO {table} SELECT 'fixture_' || lpad(cast(id AS VARCHAR), 16, '0'), "
                    "'user-main', 'main', '', '' FROM range(100000) rows(id) ORDER BY hash(id)"
                )
            connection.commit()
            key = f"fixture_{50000:016d}"
            execute = connection.execute
            plans = []

            def capture_plan(sql, parameters=None):
                if any(table in sql for table in tables) and sql.startswith(("SELECT * FROM", "UPDATE ")):
                    plans.append(execute(f"EXPLAIN ANALYZE {sql}", parameters).fetchone()[1])
                return execute(sql, parameters)

            with (
                patch.object(connection, "execute", side_effect=capture_plan),
                patch("import_job_runtime.ensure_import_runtime_tables"),
                patch("import_job_runtime._job_from_row", side_effect=lambda row: {"jobKey": row["任务键"]}),
                patch("import_job_runtime._validated_upload_row", side_effect=lambda row, *args, **kwargs: row["上传令牌"]),
            ):
                assert get_import_job(connection, key, "user-main", "main", ensure_tables=False) == {"jobKey": key}
                update_import_job(connection, key, "user-main", "main")
                assert get_upload(connection, key, "user-main", "main") == key
                mark_upload_consumed(connection, key, "user-main", "main")
            assert len(plans) == 4
            for plan in plans:
                assert "Index Scan" in plan and "Sequential Scan" not in plan, plan


def test_import_upload_legacy_stage_backfill() -> None:
    from hashlib import sha256

    from import_job_runtime import persist_upload_stream, stage_table_for_upload
    from import_job_schema import IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="legacy-upload-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "legacy.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        owner_scope = ("user-main", "main")
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *owner_scope)
        table = quote_identifier(IMPORT_UPLOAD_TABLE)
        token = "upload_legacy_stage_fixture"
        receipts = [
            (token, owner_scope, "", "ready", "{}"),
            (token.upper(), ("USER-MAIN", "main"), stage_table_for_upload("upload_archive_owner"), "consumed", '{"owner":true}'),
            (token.title(), ("user-main", "MAIN"), stage_table_for_upload("upload_archive_sandbox"), "consumed", '{"sandbox":true}'),
            ("UPLOAD_OTHER_LEGACY_STAGE", owner_scope, "", "ready", "{}"),
        ]
        contents = b"code,amount\na,1\n"
        digest = sha256(contents).hexdigest()

        with workspace_database(descriptor, project_root=ROOT) as connection:
            connection.execute(
                f'CREATE TABLE {table} ("上传令牌" TEXT COLLATE NOCASE PRIMARY KEY, '
                '"用户工作区键" TEXT COLLATE NOCASE NOT NULL, "沙盒工作区键" TEXT COLLATE NOCASE NOT NULL, '
                '"文件名" TEXT NOT NULL, "扩展名" TEXT NOT NULL, "文件大小" INTEGER NOT NULL, "文件摘要" TEXT NOT NULL, '
                '"存储路径" TEXT NOT NULL DEFAULT \'\', "状态" TEXT NOT NULL, "认领任务键" TEXT NOT NULL DEFAULT \'\', '
                '"暂存表名" TEXT NOT NULL, "暂存JSON" TEXT NOT NULL, '
                '"创建时间" TEXT NOT NULL DEFAULT \'created\', "更新时间" TEXT NOT NULL DEFAULT \'unchanged\', '
                '"过期时间" TEXT NOT NULL DEFAULT \'expired\')'
            )
            connection.executemany(
                f'INSERT INTO {table} ("上传令牌", "用户工作区键", "沙盒工作区键", "文件名", "扩展名", '
                '"文件大小", "文件摘要", "状态", "暂存表名", "暂存JSON") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [(key, *scope, "fixture.csv", ".csv", len(contents), digest, status, stage, staging)
                 for key, scope, stage, status, staging in receipts],
            )
            connection.execute("CREATE TABLE upload_transaction_probe (value INT)")
            connection.execute("INSERT INTO upload_transaction_probe VALUES (1)")
            connection.commit()
            select_legacy_rows = f'SELECT * FROM {table} ORDER BY "上传令牌" COLLATE "binary"'
            original_rows = [tuple(row) for row in connection.execute(select_legacy_rows).fetchall()]

        with workspace_database(descriptor, project_root=ROOT) as connection:
            assert not connection.in_transaction
            failure = RuntimeError("interrupted legacy stage backfill")
            with patch("import_job_runtime.stage_table_for_upload", side_effect=failure):
                try:
                    persist_upload_stream(
                        connection, root, *owner_scope, "fixture.csv", io.BytesIO(contents), len(contents),
                        request_key="legacy-" + token, max_body_bytes=1024,
                    )
                except RuntimeError as error:
                    assert error is failure
                else:
                    raise AssertionError("expected interruption during legacy backfill")
            assert [tuple(row) for row in connection.execute(select_legacy_rows).fetchall()] == original_rows
            assert not connection.in_transaction

            connection.execute("UPDATE upload_transaction_probe SET value = 2")
            replay = persist_upload_stream(
                connection, root, *owner_scope, "fixture.csv", io.BytesIO(contents), len(contents),
                request_key="legacy-" + token, max_body_bytes=1024,
            )
            assert replay["uploadToken"] == token and connection.in_transaction
            connection.rollback()
            assert [tuple(row) for row in connection.execute(select_legacy_rows).fetchall()] == original_rows
            assert connection.execute("SELECT value FROM upload_transaction_probe").fetchone()[0] == 1

        expected = {
            key: (*scope, "legacy-" + key, stage or stage_table_for_upload(key), status, staging, "unchanged")
            for key, scope, stage, status, staging in receipts
        }
        for replay_rows in (receipts[:1], receipts):
            with workspace_database(descriptor, project_root=ROOT) as connection:
                for key, scope, _, status, _ in replay_rows:
                    replay = persist_upload_stream(
                        connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                        request_key="legacy-" + key, max_body_bytes=1024,
                    )
                    assert (replay["uploadToken"], replay["status"], replay["sha256"]) == (key, status, digest)
                rows = connection.execute(
                    f'SELECT "上传令牌", "用户工作区键", "沙盒工作区键", "上传请求键", '
                    f'"暂存表名", "状态", "暂存JSON", "更新时间" FROM {table}'
                ).fetchall()
                stored = {
                    key: (user, workspace, request, stage, status, staging, updated)
                    for key, user, workspace, request, stage, status, staging, updated in rows
                }
                assert stored == expected
                connection.commit()


def test_interrupted_import_upload_backfill() -> None:
    from hashlib import sha256

    from import_job_runtime import get_upload, import_runtime_root, persist_upload_stream, stage_table_for_upload
    from import_job_schema import IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="ubr-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "interrupted.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        table = quote_identifier(IMPORT_UPLOAD_TABLE)
        token = "upload_interrupted_restore"
        contents = b"code,amount\na,1\n"
        path = import_runtime_root(root, *scope) / f"{token}.csv"
        path.write_bytes(contents)
        conflicting = "upload_conflicting_legacy"
        retained = [
            ("UPLOAD_INTERRUPTED_RESTORE", "USER-MAIN", "main", "", "", str(path), "ready"),
            ("Upload_Interrupted_Restore", "user-main", "MAIN", "", "", str(path), "ready"),
            ("upload_sanitized_receipt", *scope, "", "", "", "consumed"),
            ("upload_missing_source_path", *scope, "preserved", "", "", "ready"),
            ("upload_existing_request_key", *scope, "legacy-" + conflicting, "", "", "consumed"),
            ("bad!", *scope, "", "", str(path), "ready"),
        ]
        partial = "UPLOAD_STAGE_ONLY_REPAIR"
        archived = "upload_archived_interruption"
        with workspace_database(descriptor, project_root=ROOT) as connection:
            connection.execute(
                f'CREATE TABLE {table} ("上传令牌" TEXT COLLATE NOCASE PRIMARY KEY, '
                '"用户工作区键" TEXT COLLATE NOCASE NOT NULL, "沙盒工作区键" TEXT COLLATE NOCASE NOT NULL, '
                '"上传请求键" TEXT NOT NULL DEFAULT \'\', "暂存表名" TEXT NOT NULL DEFAULT \'\', '
                '"存储路径" TEXT NOT NULL, "状态" TEXT COLLATE NOCASE NOT NULL, '
                '"文件名" TEXT NOT NULL DEFAULT \'fixture.csv\', "扩展名" TEXT NOT NULL DEFAULT \'.csv\', '
                '"文件大小" INTEGER NOT NULL, "文件摘要" TEXT NOT NULL, "认领任务键" TEXT NOT NULL DEFAULT \'\', '
                '"暂存JSON" TEXT NOT NULL DEFAULT \'{}\', "创建时间" TEXT NOT NULL DEFAULT \'created\', '
                '"更新时间" TEXT NOT NULL DEFAULT \'unchanged\', "过期时间" TEXT NOT NULL DEFAULT \'2999\')'
            )
            connection.executemany(
                f'INSERT INTO {table} ("上传令牌", "用户工作区键", "沙盒工作区键", "上传请求键", '
                '"暂存表名", "存储路径", "状态", "文件大小", "文件摘要") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [(*row, len(contents), sha256(contents).hexdigest()) for row in [
                    (token, *scope, "", "", str(path), "ready"),
                    (partial, *scope, "existing-request", "", str(path), "staged"),
                    (archived, *scope, "", "", str(path), "consumed"),
                    (conflicting, *scope, "", "", str(path), "ready"),
                    *retained,
                ]],
            )
            connection.commit()
            untouched = {row[0] for row in retained}

            def rows() -> dict[str, tuple]:
                return {row[0]: tuple(row) for row in connection.execute(f'SELECT * FROM {table}').fetchall()}

            original = rows()
            failure = RuntimeError("interrupted repair before stage names were written")
            with patch("import_job_runtime.stage_table_for_upload", side_effect=failure):
                try:
                    persist_upload_stream(
                        connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                        request_key="legacy-" + token, max_body_bytes=1024,
                    )
                except RuntimeError as error:
                    assert error is failure
                else:
                    raise AssertionError("expected supported repair to reach stage-name generation")
            assert rows() == original and not connection.in_transaction

            replay = persist_upload_stream(
                connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                request_key="legacy-" + token, max_body_bytes=1024,
            )
            assert replay["uploadToken"] == token
            assert get_upload(connection, token, *scope, project_root=root)["stagingTable"] == stage_table_for_upload(token)
            repaired = rows()
            for key in untouched:
                assert repaired[key] == original[key]
            assert repaired[token][3:5] == ("legacy-" + token, stage_table_for_upload(token))
            assert repaired[partial][3:5] == ("existing-request", stage_table_for_upload(partial))
            assert repaired[archived][3:5] == ("legacy-" + archived, "")
            assert repaired[conflicting][3:5] == ("", stage_table_for_upload(conflicting))
            assert len(repaired) == len(original)
            connection.commit()
            replay = persist_upload_stream(
                connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                request_key="legacy-" + token, max_body_bytes=1024,
            )
            assert replay["uploadToken"] == token and rows() == repaired and not connection.in_transaction


def test_import_upload_scope() -> None:
    from import_job_runtime import (
        ImportRuntimeNotFound,
        cleanup_expired_import_runtime,
        cleanup_job_artifacts,
        get_upload,
        import_runtime_root,
        mark_upload_consumed,
        persist_upload_stream,
        update_upload_staging,
    )
    from import_job_schema import IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="abcd-scoped-upload-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "uploads.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        with workspace_database(descriptor, project_root=ROOT) as connection:
            source = b"code,amount\na,1\n"

            def upload(request_key, **options):
                return persist_upload_stream(
                    connection, root, *scope, "fixture.csv", io.BytesIO(source), len(source),
                    request_key=request_key, max_body_bytes=1024, **options,
                )

            token = upload("own-upload")["uploadToken"]
            staging_table = get_upload(connection, token, *scope, project_root=root)["stagingTable"]
            connection.execute(f'CREATE TABLE {quote_identifier(staging_table)} ("fixture" BIGINT)')
            table = quote_identifier(IMPORT_UPLOAD_TABLE)
            connection.execute(
                f'CREATE TEMP TABLE {table} AS SELECT * REPLACE ("上传令牌" COLLATE NOCASE AS "上传令牌", '
                '"用户工作区键" COLLATE NOCASE AS "用户工作区键", "沙盒工作区键" COLLATE NOCASE AS "沙盒工作区键", '
                f'"上传请求键" COLLATE NOCASE AS "上传请求键") FROM {table}'
            )

            def copy_receipt(alias, receipt_scope, request_key):
                connection.execute(
                    f'INSERT INTO {table} SELECT * REPLACE (? AS "上传令牌", ? AS "用户工作区键", '
                    f'? AS "沙盒工作区键", ? AS "上传请求键") FROM {table} WHERE "上传令牌" COLLATE "binary" = ?',
                    (alias, *receipt_scope, request_key, token),
                )

            foreign_scopes = (("USER-MAIN", "main"), ("user-main", "MAIN"))
            for alias, alien_scope, request in zip(
                (token.upper(), token.replace("upload_", "Upload_")), foreign_scopes, ("foreign-owner", "foreign-sandbox"),
            ):
                copy_receipt(alias, alien_scope, request)
                local = upload(request)
                assert local["uploadToken"] != alias
                assert upload(request.upper()) == local

            def late_foreign_receipt(received, total):
                assert received == total
                copy_receipt("upload_lateforeignfixture", foreign_scopes[1], "late-foreign")

            local = upload("late-foreign", on_progress=late_foreign_receipt)
            assert local["uploadToken"] != "upload_lateforeignfixture"
            assert upload("late-foreign") == local

            runtime_directory = import_runtime_root(root, *scope)
            initial_files = set(runtime_directory.iterdir())

            def late_local_receipt(received, total):
                assert received == total
                copy_receipt("upload_latelocalfixture", scope, "late-local")

            replay = upload("late-local", on_progress=late_local_receipt)
            assert replay["uploadToken"] == "upload_latelocalfixture"
            assert set(runtime_directory.iterdir()) == initial_files

            with patch("import_job_runtime._upload_from_row", side_effect=AssertionError("foreign receipt projected")):
                try:
                    get_upload(connection, "upload_lateforeignfixture", *scope, require_file=False, project_root=root)
                except ImportRuntimeNotFound:
                    pass
                else:
                    raise AssertionError("a point lookup must reject foreign rows before projection")

            for update in (
                lambda: update_upload_staging(connection, token, *scope, {"fixture": True}),
                lambda: mark_upload_consumed(connection, token, *scope),
            ):
                try:
                    update()
                except ImportRuntimeNotFound:
                    pass
                else:
                    raise AssertionError("a write must reject an ambiguous legacy upload token")

            original_file = runtime_directory / f"{token}.csv"
            cleanup_job_artifacts(
                connection,
                {"uploadToken": token, "userWorkspaceKey": scope[0], "workspaceKey": scope[1],
                 "stagingTable": staging_table},
                delete_upload=True, project_root=root,
            )
            assert original_file.is_file() and database_table_exists(connection, staging_table)

            unique = local["uploadToken"]
            for wrong_scope in foreign_scopes:
                try:
                    mark_upload_consumed(connection, unique, *wrong_scope)
                except ImportRuntimeNotFound:
                    pass
                else:
                    raise AssertionError("a unique upload still requires both exact workspace keys")
            update_upload_staging(connection, unique, *scope, {"fixture": True})
            assert get_upload(connection, unique, *scope, project_root=root)["staging"] == {"fixture": True}
            connection.execute(
                f'UPDATE {table} SET "过期时间" = ? WHERE "上传令牌" IN (?, ?)', ("2000-01-01", token, unique),
            )
            cleanup = cleanup_expired_import_runtime(connection, root, *scope)
            assert cleanup["expiredUploads"] == 1
            connection.commit()
            aliases = connection.execute(f'SELECT "状态", "暂存JSON" FROM {table} WHERE "上传令牌" = ?', (token,))
            assert [tuple(row) for row in aliases] == [("ready", "{}")] * 3
            assert original_file.is_file() and database_table_exists(connection, staging_table)
            assert not (runtime_directory / f"{unique}.csv").exists()


def test_terminal_upload_cleanup_follows_scope_and_commit() -> None:
    from import_job_runtime import (
        cleanup_expired_import_runtime,
        cleanup_job_artifacts,
        create_import_job,
        get_upload,
        persist_upload_stream,
    )
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="term-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "uploads.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        job_table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)
        upload_table = quote_identifier(IMPORT_UPLOAD_TABLE)
        with workspace_database(descriptor, project_root=ROOT) as connection:
            contents = b"code,amount\na,1\n"
            fixtures = []
            for label, other_scope, other_status in (
                ("other-user", ("USER-MAIN", "main"), "preview-ready"),
                ("other-sandbox", ("user-main", "MAIN"), "preview-ready"),
                ("own-preview", scope, "preview-ready"),
                ("own-noncanonical-terminal", scope, "SUCCEEDED"),
            ):
                token = persist_upload_stream(
                    connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                    request_key=label, max_body_bytes=1024,
                )["uploadToken"]
                job, _ = create_import_job(
                    connection, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                    execution="direct", action="create", request_key=f"{label}-job", project_root=root,
                )
                other_job, _ = create_import_job(
                    connection, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                    execution="preview", action="create", request_key=f"{label}-preview", project_root=root,
                )
                connection.execute(
                    f'UPDATE {job_table} SET "状态" = \'canceled\' WHERE "任务键" = ?', (job["jobKey"],),
                )
                connection.execute(
                    f'UPDATE {job_table} SET "用户工作区键" = ?, "沙盒工作区键" = ?, '
                    '"状态" = ? WHERE "任务键" = ?',
                    (*other_scope, other_status, other_job["jobKey"]),
                )
                connection.execute(f'CREATE TABLE {quote_identifier(job["stagingTable"])} (fixture INTEGER)')
                path = Path(get_upload(connection, token, *scope, project_root=root)["path"])
                fixtures.append((job, path, other_scope == scope))

            connection.execute(
                f'CREATE TEMP TABLE {job_table} AS SELECT * REPLACE ('
                '"用户工作区键" COLLATE NOCASE AS "用户工作区键", '
                '"沙盒工作区键" COLLATE NOCASE AS "沙盒工作区键", '
                f'"状态" COLLATE NOCASE AS "状态") FROM {job_table}'
            )
            connection.commit()
            select_jobs = f'SELECT * FROM {job_table} ORDER BY "任务键"'
            original_jobs = [tuple(row) for row in connection.execute(select_jobs).fetchall()]
            for job, path, held in fixtures:
                stage = job["stagingTable"]
                cleanup_job_artifacts(connection, job, delete_upload=True, project_root=root)
                assert database_table_exists(connection, stage) is held
                assert path.read_bytes() == contents
                if not held:
                    connection.rollback()
                    assert database_table_exists(connection, stage)
                    assert path.read_bytes() == contents
                    cleanup_job_artifacts(connection, job, delete_upload=True, project_root=root)
                    assert path.is_file()
                connection.commit()
                assert path.is_file() is held
                status = connection.execute(
                    f'SELECT "状态" FROM {upload_table} WHERE "上传令牌" = ?', (job["uploadToken"],),
                ).fetchone()[0]
                assert status == ("ready" if held else "consumed")
            assert [tuple(row) for row in connection.execute(select_jobs).fetchall()] == original_jobs

            job = fixtures[0][0]
            connection.execute("CREATE TABLE business_rows (fixture INTEGER)")
            connection.execute("INSERT INTO business_rows VALUES (7)")
            connection.execute(
                f'UPDATE {upload_table} SET "暂存表名" = \'business_rows\' WHERE "上传令牌" = ?',
                (job["uploadToken"],),
            )
            cleanup_job_artifacts(connection, job, delete_upload=True, project_root=root)
            connection.commit()
            assert connection.execute("SELECT fixture FROM business_rows").fetchone()[0] == 7
            connection.execute(
                f'UPDATE {upload_table} SET "状态" = \'ready\', "过期时间" = \'2000-01-01T00:00:00\' '
                'WHERE "上传令牌" = ?',
                (job["uploadToken"],),
            )
            assert cleanup_expired_import_runtime(connection, root, *scope)["expiredUploads"] == 1
            connection.commit()
            assert connection.execute("SELECT fixture FROM business_rows").fetchone()[0] == 7


def test_import_stage_cleanup_checks_ownership() -> None:
    from import_job_runtime import (
        cleanup_expired_import_runtime,
        cleanup_job_artifacts,
        create_import_job,
        get_upload,
        persist_upload_stream,
        stage_table_for_upload,
    )
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="stage-owner-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "stage-ownership.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        job_table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)
        upload_table = quote_identifier(IMPORT_UPLOAD_TABLE)
        with workspace_database(descriptor, project_root=ROOT) as connection:
            contents = b"code,amount\na,1\n"

            def fixture(label):
                token = persist_upload_stream(
                    connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                    request_key=label, max_body_bytes=1024,
                )["uploadToken"]
                receipt = get_upload(connection, token, *scope, project_root=root)
                job, created = create_import_job(
                    connection, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                    execution="preview", action="create", request_key=f"{label}-job", project_root=root,
                )
                assert created
                stage = quote_identifier(receipt["stagingTable"])
                connection.execute(f"CREATE TABLE {stage} (probe INTEGER)")
                connection.execute(f"INSERT INTO {stage} VALUES (7)")
                connection.execute(
                    f'UPDATE {job_table} SET "状态" = \'canceled\' WHERE "任务键" = ?', (job["jobKey"],),
                )
                return receipt, job

            targets = []
            for action, other_scope in (
                ("expiry-local", scope),
                ("expiry-other-user", ("USER-MAIN", "main")),
                ("terminal-other-sandbox", ("user-main", "MAIN")),
            ):
                due, canceled = fixture(action)
                live, preview = fixture(action + "-live")
                connection.execute(
                    f'UPDATE {upload_table} SET "用户工作区键" = ?, "沙盒工作区键" = ? WHERE "上传令牌" = ?',
                    (*other_scope, live["uploadToken"]),
                )
                connection.execute(
                    f'UPDATE {job_table} SET "用户工作区键" = ?, "沙盒工作区键" = ?, "状态" = \'preview-ready\' '
                    'WHERE "任务键" = ?',
                    (*other_scope, preview["jobKey"]),
                )
                connection.execute(
                    f'UPDATE {upload_table} SET "暂存表名" = ? WHERE "上传令牌" = ?',
                    (live["stagingTable"], due["uploadToken"]),
                )
                targets.append((action, due, canceled, live, preview))

            by_name, _ = fixture("shared-physical-stage")
            by_alias, _ = fixture("ambiguous-physical-stage")
            unowned, _ = fixture("uncorroborated-stage")
            unclaimed_stage = stage_table_for_upload("upload_unclaimed_stage_fixture")
            connection.execute(f"CREATE TABLE {quote_identifier(unclaimed_stage)} (probe INTEGER)")
            connection.execute(
                f'INSERT INTO {upload_table} SELECT * REPLACE (? AS "上传令牌", \'USER-MAIN\' AS "用户工作区键", '
                f'\'alias-live-upload\' AS "上传请求键") FROM {upload_table} WHERE "上传令牌" = ?',
                ("upload_independent_stage_reference", by_name["uploadToken"]),
            )
            connection.execute(
                f'INSERT INTO {upload_table} SELECT * REPLACE (? AS "上传令牌", \'MAIN\' AS "沙盒工作区键", '
                f'\'alias-unbound-upload\' AS "上传请求键", \'\' AS "暂存表名") FROM {upload_table} WHERE "上传令牌" = ?',
                (by_alias["uploadToken"].upper(), by_alias["uploadToken"]),
            )
            connection.execute(
                f'UPDATE {upload_table} SET "暂存表名" = ? WHERE "上传令牌" = ?',
                (unclaimed_stage, unowned["uploadToken"]),
            )
            ordinary, _ = fixture("ordinary-due")
            expiry_targets = [ordinary, by_name, by_alias, unowned]
            expiry_targets.extend(due for action, due, _, _, _ in targets if action.startswith("expiry"))
            for due in expiry_targets:
                connection.execute(
                    f'UPDATE {upload_table} SET "过期时间" = \'2000-01-01T00:00:00\' WHERE "上传令牌" = ?',
                    (due["uploadToken"],),
                )
            orphan, orphan_job = fixture("upload-receipt-removed")
            connection.execute(
                f'DELETE FROM {upload_table} WHERE "上传令牌" = ?', (orphan["uploadToken"],),
            )
            connection.commit()
            live_before = {
                live["uploadToken"]: tuple(connection.execute(
                    f'SELECT * FROM {upload_table} WHERE "上传令牌" = ?', (live["uploadToken"],),
                ).fetchone())
                for _, _, _, live, _ in targets
            }
            jobs_before = [tuple(row) for row in connection.execute(f'SELECT * FROM {job_table} ORDER BY "任务键"')]

            assert cleanup_expired_import_runtime(connection, root, *scope)["expiredUploads"] == len(expiry_targets)
            for action, due, canceled, live, _ in targets:
                if action.startswith("terminal"):
                    cleanup_job_artifacts(connection, canceled, delete_upload=True, project_root=root)
                stage = quote_identifier(live["stagingTable"])
                assert connection.execute(f"SELECT probe FROM {stage}").fetchone()[0] == 7
            for receipt in (by_name, by_alias):
                assert connection.execute(
                    f'SELECT probe FROM {quote_identifier(receipt["stagingTable"])}',
                ).fetchone()[0] == 7
            assert database_table_exists(connection, unclaimed_stage)
            cleanup_job_artifacts(connection, orphan_job, delete_upload=True, project_root=root)
            assert not database_table_exists(connection, ordinary["stagingTable"])
            assert not database_table_exists(connection, orphan["stagingTable"])
            connection.commit()

            for action, due, _, live, _ in targets:
                live_key = live["uploadToken"]
                assert tuple(connection.execute(
                    f'SELECT * FROM {upload_table} WHERE "上传令牌" = ?', (live_key,),
                ).fetchone()) == live_before[live_key]
                assert Path(live["path"]).read_bytes() == contents
                assert not Path(due["path"]).exists()
                assert database_table_exists(connection, due["stagingTable"])
                assert connection.execute(
                    f'SELECT "状态" FROM {upload_table} WHERE "上传令牌" = ?', (due["uploadToken"],),
                ).fetchone()[0] == ("expired" if action.startswith("expiry") else "consumed")
            assert [tuple(row) for row in connection.execute(f'SELECT * FROM {job_table} ORDER BY "任务键"')] == jobs_before


def test_import_job_state_transitions() -> None:
    from import_job_runtime import (
        ImportRuntimeConflict, ImportRuntimeNotFound, create_import_job, get_import_job,
        persist_upload_stream, read_cli_import_progress, update_import_job,
    )
    from import_job_schema import IMPORT_JOB_STATUSES, IMPORT_TERMINAL_STATUSES

    scope = ("user-main", "main")
    with tempfile.TemporaryDirectory(prefix="job-transitions-", dir=TMP_ROOT) as directory:
        root = Path(directory)
        database = root / "transitions.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        contents = b"id,value\n1,2\n"
        with workspace_database(descriptor, project_root=ROOT) as connection:
            for final in sorted(IMPORT_TERMINAL_STATUSES):
                token = persist_upload_stream(
                    connection, root, *scope, "test.csv", io.BytesIO(contents), len(contents),
                    request_key=final, max_body_bytes=1024,
                )["uploadToken"]
                job, _ = create_import_job(
                    connection, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                    execution="preview", action="create", request_key=f"{final}-job", project_root=root,
                    actor="local-owner", role="owner", source="cli",
                )
                key = job["jobKey"]
                for step in ("planning", "preview-ready", "committing", final):
                    if step == "committing":
                        update_import_job(connection, key, *scope, operation_key="fixture", worker_instance="fixture")
                    update_import_job(connection, key, *scope, status=step, stage=step)
                # Enrichment stays possible after commit. A stale worker cannot change the outcome.
                update_import_job(connection, key, *scope, result={"fixture": final})
                connection.commit()
                before = get_import_job(connection, key, *scope, ensure_tables=False)
                progress = read_cli_import_progress(connection, *scope, job_key=key)
                assert progress["terminal"] and progress["nextStep"] == {
                    "failed": "inspect-error", "succeeded": "reconcile",
                    "preview-stale": "preview-again", "canceled": "stop",
                }[final]
                for patch in (
                    {"stage": "staging", "progress": 2, "message": "stale worker"},
                    {"cancel_requested": True}, {"operation_key": "late"},
                ):
                    try:
                        update_import_job(connection, key, *scope, **patch)
                    except ImportRuntimeConflict as error:
                        assert error.details["code"] == "IMPORT_JOB_STATE_CONFLICT"
                    else:
                        raise AssertionError(f"stale progress changed a {final} receipt")
                for late in sorted(IMPORT_JOB_STATUSES):
                    try:
                        update_import_job(connection, key, *scope, status=late, stage=late, result={})
                    except ImportRuntimeConflict as error:
                        assert error.details["code"] == "IMPORT_JOB_STATE_CONFLICT"
                    else:
                        raise AssertionError(f"late {late} overwrote {final}")
                assert get_import_job(connection, key, *scope, ensure_tables=False) == before
                for other in ((scope[0], "other"), ("other", scope[1])):
                    try:
                        update_import_job(connection, key, *other, status="planning")
                    except ImportRuntimeNotFound:
                        pass
                    else:
                        raise AssertionError("state guard disclosed a different workspace's job")


def test_preview_cancel_retries_artifact_cleanup() -> None:
    from import_job_runtime import (
        create_import_job,
        finalize_canceled_preview_artifacts,
        get_import_job,
        get_upload,
        persist_upload_stream,
        record_import_job_cancel_request,
        update_import_job,
    )
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN

    with tempfile.TemporaryDirectory(prefix="pcr-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "cancel.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        contents = b"code,amount\na,1\n"
        with workspace_database(descriptor, project_root=ROOT) as connection:
            jobs = []
            for state in ("preview-ready", "committing"):
                token = persist_upload_stream(
                    connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                    request_key=state, max_body_bytes=1024,
                )["uploadToken"]
                job, _ = create_import_job(
                    connection, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                    execution="preview", action="create", request_key=f"{state}-job", project_root=root,
                )
                key, stage = job["jobKey"], job["stagingTable"]
                update_import_job(
                    connection, key, *scope, status=state, stage=state,
                    preview={"fixture": True}, plan_digest="a" * 64,
                )
                connection.execute(f'CREATE TABLE {quote_identifier(stage)} (fixture INTEGER)')
                path = Path(get_upload(connection, token, *scope, project_root=root)["path"])
                jobs.append((key, stage, path))
            connection.commit()
            connection.execute(
                f'ALTER TABLE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
                f'DROP COLUMN {quote_identifier(IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN)}'
            )

            with connection:
                active = get_import_job(connection, jobs[1][0], *scope, ensure_tables=False)
                assert record_import_job_cancel_request(connection, active, None) == "canceled"
                older_cancel = get_import_job(connection, jobs[1][0], *scope, ensure_tables=False)
                assert record_import_job_cancel_request(connection, older_cancel, None) == "canceled"

            key, stage, path = jobs[0]
            with connection:
                original = get_import_job(connection, key, *scope, ensure_tables=False)
                assert record_import_job_cancel_request(connection, original, None) == "canceled-preview"

        with workspace_database(descriptor, project_root=ROOT) as connection:
            with connection:
                canceled = get_import_job(connection, key, *scope, ensure_tables=False)
                assert set(canceled) == set(original)
                assert record_import_job_cancel_request(connection, canceled, None) == "canceled-preview"
                active_canceled = get_import_job(connection, jobs[1][0], *scope, ensure_tables=False)
                assert record_import_job_cancel_request(connection, active_canceled, None) == "canceled"
            abort = RuntimeError("synthetic failure after preview cleanup writes")
            try:
                with connection:
                    finalize_canceled_preview_artifacts(connection, canceled, project_root=root)
                    assert path.is_file() and not database_table_exists(connection, stage)
                    raise abort
            except RuntimeError as error:
                assert error is abort
            assert path.read_bytes() == contents and database_table_exists(connection, stage)
            with connection:
                assert record_import_job_cancel_request(connection, canceled, None) == "canceled-preview"
                finalize_canceled_preview_artifacts(connection, canceled, project_root=root)
                assert path.is_file()
            assert not path.exists() and not database_table_exists(connection, stage)
            with connection:
                final = get_import_job(connection, key, *scope, ensure_tables=False)
                assert final == canceled
                assert record_import_job_cancel_request(connection, final, None) == "canceled"
                finalize_canceled_preview_artifacts(connection, final, project_root=root)
            _, active_stage, active_path = jobs[1]
            assert database_table_exists(connection, active_stage) and active_path.read_bytes() == contents


def test_expired_upload_active_job_scope() -> None:
    from import_job_runtime import (
        cleanup_expired_import_runtime,
        create_import_job,
        import_runtime_root,
        persist_upload_stream,
    )
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="exp-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "uploads.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        job_table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)
        upload_table = quote_identifier(IMPORT_UPLOAD_TABLE)
        receipts = {}
        with workspace_database(descriptor, project_root=ROOT) as connection:
            contents = b"code,amount\na,1\n"
            expired_at = "2000-01-01T00:00:00"
            for request_key, job_scope, job_status, upload_status in (
                ("other-user", ("USER-MAIN", "main"), "staging", "ready"),
                ("other-sandbox", ("user-main", "MAIN"), "committing", "ready"),
                ("own-active", scope, "planning", "ready"),
                ("own-terminal", scope, "failed", "ready"),
                ("own-noncanonical-active", scope, "PLANNING", "ready"),
                ("own-preview", scope, "preview-ready", "ready"),
                ("own-noncanonical-preview", scope, "PREVIEW-READY", "ReAdY"),
            ):
                upload = persist_upload_stream(
                    connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                    request_key=request_key, max_body_bytes=1024,
                )
                token = upload["uploadToken"]
                job, created = create_import_job(
                    connection, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                    execution="direct", action="create", request_key=request_key, project_root=root,
                )
                assert created
                connection.execute(
                    f'UPDATE {job_table} SET "用户工作区键" = ?, "沙盒工作区键" = ?, '
                    '"状态" = ?, "上传令牌" = ?, "过期时间" = ? WHERE "任务键" = ?',
                    (*job_scope, job_status, token.upper(), expired_at, job["jobKey"]),
                )
                connection.execute(
                    f'UPDATE {upload_table} SET "状态" = ?, "过期时间" = ? WHERE "上传令牌" = ?',
                    (upload_status, expired_at, token),
                )
                stage = job["stagingTable"]
                connection.execute(f'CREATE TABLE {quote_identifier(stage)} (fixture INTEGER)')
                receipts[request_key] = (token, stage, job["jobKey"])

            connection.execute(
                f'CREATE TEMP TABLE {job_table} AS SELECT * REPLACE ('
                '"用户工作区键" COLLATE NOCASE AS "用户工作区键", '
                '"沙盒工作区键" COLLATE NOCASE AS "沙盒工作区键", '
                '"状态" COLLATE NOCASE AS "状态", '
                f'"上传令牌" COLLATE NOCASE AS "上传令牌") FROM {job_table}'
            )
            connection.execute(
                f'CREATE TEMP TABLE {upload_table} AS SELECT * REPLACE ('
                f'"状态" COLLATE NOCASE AS "状态") FROM {upload_table}'
            )
            expired_preview_key = receipts["own-preview"][2]
            select_jobs = f'SELECT * FROM {job_table} WHERE "任务键" <> ? ORDER BY "任务键"'
            previous_jobs = [tuple(row) for row in connection.execute(select_jobs, (expired_preview_key,)).fetchall()]
            with patch.object(connection, "execute", wraps=connection.execute) as executed:
                report = cleanup_expired_import_runtime(connection, root, *scope)
            assert report["stalePreviews"] == 1
            assert report["expiredUploads"] == 5
            job_reads = [
                call for call in executed.call_args_list
                if call.args[0].lstrip().startswith("SELECT") and f"FROM {job_table}" in call.args[0]
            ]
            assert len(job_reads) == 1
            assert [tuple(row) for row in connection.execute(select_jobs, (expired_preview_key,)).fetchall()] == previous_jobs
            assert connection.execute(
                f'SELECT "状态" FROM {job_table} WHERE "任务键" = ?', (expired_preview_key,),
            ).fetchone()[0] == "preview-stale"
            connection.commit()
            directory = import_runtime_root(root, *scope)
            statuses = dict(connection.execute(f'SELECT "上传令牌", "状态" FROM {upload_table}').fetchall())
            retained = {"own-active": "ready", "own-noncanonical-preview": "ReAdY"}
            for key, (token, stage, _) in receipts.items():
                assert statuses[token] == retained.get(key, "expired")
                assert database_table_exists(connection, stage) is (key in retained)
                assert (directory / f"{token}.csv").is_file() is (key in retained)
            assert cleanup_expired_import_runtime(connection, root, *scope)["expiredUploads"] == 0


def test_legacy_active_upload_is_not_an_orphan() -> None:
    from datetime import datetime, timedelta

    from import_job_runtime import (
        IMPORT_UPLOAD_TTL_SECONDS,
        cleanup_expired_import_runtime,
        create_import_job,
        get_upload,
        persist_upload_stream,
        stage_table_for_upload,
    )
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_UPLOAD_TABLE

    with tempfile.TemporaryDirectory(prefix="orph-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "uploads.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        job_table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)
        upload_table = quote_identifier(IMPORT_UPLOAD_TABLE)
        with workspace_database(descriptor, project_root=ROOT) as connection:
            contents = b"code,amount\na,1\n"
            uploaded = persist_upload_stream(
                connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                request_key="legacy-upload", max_body_bytes=1024,
            )
            token = uploaded["uploadToken"]
            job, created = create_import_job(
                connection, upload_token=token, user_workspace_key=scope[0], workspace_key=scope[1],
                execution="direct", action="create", request_key="legacy-active", project_root=root,
            )
            assert created
            stage = job["stagingTable"]
            connection.execute(f'CREATE TABLE {quote_identifier(stage)} (fixture INTEGER)')
            connection.execute(
                f'CREATE TEMP TABLE {job_table} AS SELECT * REPLACE ('
                f'"上传令牌" COLLATE NOCASE AS "上传令牌") FROM {job_table}'
            )
            connection.execute(
                f'CREATE TEMP TABLE {upload_table} AS SELECT * REPLACE ('
                'upper("上传令牌") COLLATE NOCASE AS "上传令牌", upper("扩展名") AS "扩展名", '
                '"状态" COLLATE NOCASE AS "状态") '
                f'FROM {upload_table}'
            )
            active = get_upload(connection, token, *scope, project_root=root)
            assert active["uploadToken"] == token.upper()
            active_path = Path(active["path"])
            directory = active_path.parent
            orphan_token = "upload_" + "a" * 32
            orphan_path = directory / f"{orphan_token}.csv"
            outside_path = root / orphan_path.name
            outside_path.write_bytes(contents)
            orphan_path.write_bytes(contents)
            connection.execute(
                f'INSERT INTO {upload_table} SELECT * REPLACE (? AS "上传令牌", ? AS "存储路径", '
                f'? AS "暂存表名", \'2099-01-01T00:00:00\' AS "过期时间") FROM {upload_table} WHERE "上传令牌" = ?',
                (orphan_token.upper(), str(outside_path), stage_table_for_upload(orphan_token), token),
            )
            noncanonical_token = "upload_" + "c" * 32
            noncanonical_path = directory / f"{noncanonical_token}.csv"
            noncanonical_path.write_bytes(contents)
            connection.execute(
                f'INSERT INTO {upload_table} SELECT * REPLACE (? AS "上传令牌", ? AS "存储路径", '
                f'? AS "暂存表名", \'2099-01-01T00:00:00\' AS "过期时间", \'READY\' AS "状态") '
                f'FROM {upload_table} WHERE "上传令牌" = ?',
                (noncanonical_token.upper(), str(noncanonical_path), stage_table_for_upload(noncanonical_token), token),
            )
            sealed_orphan = directory / f".{token}.{'b' * 32}.staging.csv"
            sealed_orphan.write_bytes(contents)
            cutoff_clock = datetime.now() + timedelta(seconds=2 * IMPORT_UPLOAD_TTL_SECONDS)
            with patch("import_job_runtime.datetime") as clock:
                clock.now.return_value = cutoff_clock
                first = cleanup_expired_import_runtime(connection, root, *scope)
                assert active_path.read_bytes() == contents
                assert database_table_exists(connection, stage)
                assert orphan_path.is_file() and sealed_orphan.is_file()
                connection.commit()
                assert first == {"stalePreviews": 0, "expiredUploads": 0, "orphanUploads": 2, "orphanSealedUploads": 1}
                assert outside_path.read_bytes() == contents
                assert not orphan_path.exists() and not sealed_orphan.exists() and not noncanonical_path.exists()

                connection.execute(f'UPDATE {job_table} SET "状态" = \'failed\' WHERE "任务键" = ?', (job["jobKey"],))
                second = cleanup_expired_import_runtime(connection, root, *scope)
                assert second == {"stalePreviews": 0, "expiredUploads": 1, "orphanUploads": 0, "orphanSealedUploads": 0}
                connection.commit()
            assert not active_path.exists() and not database_table_exists(connection, stage)


def test_expired_uploads_skip_damaged_receipts() -> None:
    from datetime import datetime, timedelta

    from import_job_runtime import cleanup_expired_import_runtime, get_upload, persist_upload_stream
    from import_job_schema import IMPORT_UPLOAD_TABLE
    from safe_file_runtime import TrustedDirectory, TrustedPathError

    with tempfile.TemporaryDirectory(prefix="damaged-upload-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "uploads.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        table = quote_identifier(IMPORT_UPLOAD_TABLE)
        contents = b"code,amount\na,1\n"
        outside_root = root / "outside"
        outside_root.mkdir()
        expired_at = "2000-01-01T00:00:00"
        with workspace_database(descriptor, project_root=ROOT) as connection:
            receipts = {}
            for label in ("expires", "malformed-token", "outside-path", "malformed-path", "live-lowercase"):
                uploaded = persist_upload_stream(
                    connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                    request_key=label, max_body_bytes=1024,
                )
                receipt = get_upload(connection, uploaded["uploadToken"], *scope, project_root=root)
                connection.execute(f'CREATE TABLE {quote_identifier(receipt["stagingTable"])} (fixture INTEGER)')
                receipts[label] = receipt
            for label, receipt in receipts.items():
                connection.execute(
                    f'UPDATE {table} SET "过期时间" = ? WHERE "上传令牌" = ?',
                    ("2099" if label == "live-lowercase" else expired_at, receipt["uploadToken"]),
                )
            bad = receipts["malformed-token"]["uploadToken"]
            connection.execute(f'UPDATE {table} SET "上传令牌" = \'bad!\' WHERE "上传令牌" = ?', (bad,))
            outside_path = outside_root / Path(receipts["outside-path"]["path"]).name
            outside_path.write_bytes(b"foreign sentinel")
            connection.execute(
                f'UPDATE {table} SET "存储路径" = ? WHERE "上传令牌" = ?',
                (str(outside_path), receipts["outside-path"]["uploadToken"]),
            )
            connection.execute(
                f'UPDATE {table} SET "存储路径" = ? WHERE "上传令牌" = ?',
                (str(receipts["malformed-path"]["path"]) + "\x00", receipts["malformed-path"]["uploadToken"]),
            )
            live_key = receipts["live-lowercase"]["uploadToken"]
            connection.execute(
                f'INSERT INTO {table} SELECT * REPLACE (? AS "上传令牌", ? AS "上传请求键", ? AS "过期时间") '
                f'FROM {table} WHERE "上传令牌" = ?',
                (live_key.upper(), "expired-case-alias", expired_at, live_key),
            )
            connection.commit()
            selects = f'SELECT * FROM {table} ORDER BY "上传令牌" COLLATE "binary"'
            before = {row["上传令牌"]: tuple(row) for row in connection.execute(selects)}
            expiry_time = datetime.now() + timedelta(days=1)

            with patch("import_job_runtime.datetime") as clock:
                clock.now.return_value = expiry_time
                failure = RuntimeError("failed to persist expiry")
                execute = connection.execute

                def fail_expiry(sql, parameters=None):
                    if sql.startswith(f"UPDATE {table}"):
                        raise failure
                    return execute(sql, parameters)

                with patch.object(connection, "execute", side_effect=fail_expiry):
                    try:
                        with connection:
                            cleanup_expired_import_runtime(connection, root, *scope)
                    except RuntimeError as error:
                        assert error is failure
                    else:
                        raise AssertionError("expiry must propagate a database write failure")
                assert {row["上传令牌"]: tuple(row) for row in connection.execute(selects)} == before
                assert all(Path(receipt["path"]).read_bytes() == contents for receipt in receipts.values())

                directory_failure = TrustedPathError("failed to enumerate the workspace directory")
                with patch.object(TrustedDirectory, "list_names", side_effect=directory_failure):
                    try:
                        with connection:
                            cleanup_expired_import_runtime(connection, root, *scope)
                    except TrustedPathError as error:
                        assert error is directory_failure
                    else:
                        raise AssertionError("expiry must propagate a workspace directory failure")
                assert {row["上传令牌"]: tuple(row) for row in connection.execute(selects)} == before
                assert all(Path(receipt["path"]).read_bytes() == contents for receipt in receipts.values())

                with patch.object(connection, "execute", wraps=connection.execute) as statements:
                    report = cleanup_expired_import_runtime(connection, root, *scope)
                assert report["expiredUploads"] == 1
                assert sum(f'SELECT "上传令牌", "扩展名", "存储路径"' in call.args[0]
                           for call in statements.call_args_list) == 2
                connection.commit()
            healthy = receipts["expires"]
            assert not Path(healthy["path"]).exists()
            assert not database_table_exists(connection, healthy["stagingTable"])
            assert all(
                Path(receipt["path"]).read_bytes() == contents
                and database_table_exists(connection, receipt["stagingTable"])
                for label, receipt in receipts.items()
                if label != "expires"
            )
            assert outside_path.read_bytes() == b"foreign sentinel"
            assert report["orphanUploads"] == 0
            after = {row["上传令牌"]: (row["状态"], tuple(row)) for row in connection.execute(selects)}
            assert after[healthy["uploadToken"]][0] == "expired"
            assert {key: value[1] for key, value in after.items() if key != healthy["uploadToken"]} == {
                key: value for key, value in before.items() if key != healthy["uploadToken"]
            }


def test_expired_upload_cleanup_follows_transaction() -> None:
    import os

    from import_job_runtime import (
        ImportRuntimeError,
        cleanup_expired_import_runtime,
        get_upload,
        persist_upload_stream,
    )
    from import_job_schema import IMPORT_UPLOAD_TABLE
    from safe_file_runtime import TrustedDirectory

    with tempfile.TemporaryDirectory(prefix="gc-", dir=TMP_ROOT) as temporary:
        root = Path(temporary)
        database = root / "uploads.duckdb"
        scope = ("user-main", "main")
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, *scope)
        table = quote_identifier(IMPORT_UPLOAD_TABLE)
        contents = b"code,amount\na,1\n"
        with workspace_database(descriptor, project_root=ROOT) as connection:
            upload = persist_upload_stream(
                connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                request_key="existing", max_body_bytes=1024,
            )
            token = upload["uploadToken"]
            receipt = get_upload(connection, token, *scope, project_root=root)
            file_path = Path(receipt["path"])
            stage = receipt["stagingTable"]
            connection.execute(f'CREATE TABLE {quote_identifier(stage)} (fixture INTEGER)')
            connection.execute(f'UPDATE {table} SET "过期时间" = \'2000-01-01T00:00:00\' WHERE "上传令牌" = ?', (token,))
            connection.commit()
            try:
                with connection:
                    report = cleanup_expired_import_runtime(connection, root, *scope)
                    assert report["expiredUploads"] == 1
                    persist_upload_stream(
                        connection, root, *scope, "unsupported.txt", io.BytesIO(contents), len(contents),
                        request_key="invalid-next-upload", max_body_bytes=1024,
                    )
            except ImportRuntimeError as error:
                assert "CSV" in str(error)
            else:
                raise AssertionError("unsupported suffix must abort the request transaction")

            assert file_path.read_bytes() == contents
            assert database_table_exists(connection, stage)
            assert connection.execute(f'SELECT "状态" FROM {table}').fetchone()[0] == "ready"
            report = cleanup_expired_import_runtime(connection, root, *scope)
            assert report["expiredUploads"] == 1 and file_path.is_file()
            connection.commit()
            assert not file_path.exists() and not database_table_exists(connection, stage)
            assert connection.execute(f'SELECT "状态" FROM {table}').fetchone()[0] == "expired"

            other = persist_upload_stream(
                connection, root, *scope, "fixture.csv", io.BytesIO(contents), len(contents),
                request_key="changed-after-scan", max_body_bytes=1024,
            )["uploadToken"]
            file_path = Path(get_upload(connection, other, *scope, project_root=root)["path"])
            connection.execute(f'UPDATE {table} SET "过期时间" = \'2000-01-01T00:00:00\' WHERE "上传令牌" = ?', (other,))
            connection.commit()
            assert cleanup_expired_import_runtime(connection, root, *scope)["expiredUploads"] == 1
            changed = contents + b"b,2\n"
            file_path.write_bytes(changed)
            connection.commit()
            assert file_path.read_bytes() == changed

            orphan_path = file_path.with_name("upload_" + "f" * 32 + ".csv")
            orphan_path.write_bytes(contents)
            discard = TrustedDirectory.discard_file

            def fail_after_consuming_descriptor(directory, descriptor, name):
                if name == file_path.name:
                    os.close(descriptor)
                    raise OSError("synthetic deletion blocked after consuming the descriptor")
                discard(directory, descriptor, name)

            with (
                patch("import_job_runtime.IMPORT_UPLOAD_TTL_SECONDS", -60),
                patch.object(TrustedDirectory, "list_names", return_value=[file_path.name, orphan_path.name]),
                patch.object(TrustedDirectory, "discard_file", fail_after_consuming_descriptor),
            ):
                report = cleanup_expired_import_runtime(connection, root, *scope)
                connection.commit()
            assert report["orphanUploads"] == 1
            assert file_path.read_bytes() == changed and not orphan_path.exists()


def test_import_preview_cleanup_scope() -> None:
    from import_job_runtime import cleanup_expired_import_runtime, ensure_import_runtime_tables
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE

    with tempfile.TemporaryDirectory(prefix="abcd-scoped-preview-cleanup-", dir=TMP_ROOT) as temporary:
        project_root = Path(temporary)
        database = project_root / "jobs.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "user-main", "main")
        with workspace_database(descriptor, project_root=ROOT) as connection:
            ensure_import_runtime_tables(connection)
            table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)
            connection.execute(
                f'CREATE TEMP TABLE {table} AS SELECT * REPLACE ('
                '"用户工作区键" COLLATE NOCASE AS "用户工作区键", '
                '"沙盒工作区键" COLLATE NOCASE AS "沙盒工作区键") '
                f'FROM {table} LIMIT 0'
            )
            past, now, future = "2000-01-01T00:00:00", "2026-12-10T00:00:00", "2099-01-01T00:00:00"
            connection.executemany(
                f'INSERT INTO {table} ("任务键", "用户工作区键", "沙盒工作区键", "状态", "过期时间") '
                'VALUES (?, ?, ?, ?, ?)',
                [
                    ("expired", "user-main", "main", "preview-ready", past),
                    ("cutoff", "user-main", "main", "preview-ready", now),
                    ("future", "user-main", "main", "preview-ready", future),
                    ("malformed", "user-main", "main", "preview-ready", "not-a-date"),
                    ("already-canceled", "user-main", "main", "canceled", past),
                    ("different-owner", "USER-MAIN", "main", "preview-ready", past),
                    ("different-sandbox", "user-main", "MAIN", "preview-ready", past),
                ],
            )
            with (
                patch("import_job_runtime.now_text", return_value=now),
                patch.object(connection, "execute", wraps=connection.execute) as statements,
            ):
                receipt = cleanup_expired_import_runtime(connection, project_root, "user-main", "main")
                replay = cleanup_expired_import_runtime(connection, project_root, "user-main", "main")

            assert (receipt["stalePreviews"], replay["stalePreviews"]) == (2, 0)
            queries = (call.args[0] for call in statements.call_args_list)
            expiry_statements = [sql for sql in queries if table in sql and '"过期时间" <= ?' in sql]
            assert len(expiry_statements) == 2 and all(sql.startswith("UPDATE ") for sql in expiry_statements)
            rows = connection.execute(
                f'SELECT "任务键", "状态", "阶段", "进度", "消息", "错误JSON", "更新时间" FROM {table}'
            ).fetchall()
            message = "预演已过期，请重新预演"
            state = {key: status for key, status, *_ in rows}
            assert state == {
                "expired": "preview-stale", "cutoff": "preview-stale", "future": "preview-ready",
                "malformed": "preview-ready", "already-canceled": "canceled", "different-owner": "preview-ready",
                "different-sandbox": "preview-ready",
            }
            error_receipt = {"code": "IMPORT_PREVIEW_EXPIRED", "message": message}
            for _, status, stage, progress, text, error, updated in rows:
                if status == "preview-stale":
                    assert (stage, progress, text, json.loads(error), updated) == (
                        "preview-stale", 100, message, error_receipt, now,
                    )


def test_workspace_operation_lock_http_timeout() -> None:
    import socket

    import dashboard_server as server
    from process_file_lock import exclusive_file_lock
    from workspace_operation_lock import _operation_lock_path, workspace_operation_lifecycle
    from workspace_registry import create_user_workspace, create_workspace

    scope = (DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY)
    with tempfile.TemporaryDirectory(prefix="abcd-http-write-lock-", dir=TMP_ROOT) as temporary:
        project_root = Path(temporary)
        control_database = project_root / "control.sqlite"
        with (
            patch("bi_metadata.LLM_PROJECT_ROOT", project_root),
            temporary_dashboard_server(project_root, control_database) as origin,
        ):
            user, workspace = create_user_workspace(
                project_root, control_database, "Protected fixture", password="synthetic-owner-password",
            )
            protected_scope = user["key"], workspace["key"]
            port = urlsplit(origin).port

            def request(path, method="GET", *, request_scope=scope, payload=None):
                headers = {} if request_scope is None else {
                    "X-BI-User-Workspace-Key": request_scope[0],
                    "X-BI-Workspace-Key": request_scope[1],
                }
                if payload is not None:
                    headers["Content-Type"] = "application/json"
                with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=4)) as client:
                    client.request(method, path, body=payload, headers=headers)
                    response = client.getresponse()
                    return response.status, json.loads(response.read())

            with patch.object(server, "workspace_operation_lifecycle", side_effect=partial(
                workspace_operation_lifecycle, timeout_seconds=0.05,
            )):
                assert request("/api/dashboard-data")[0] == 200
                with workspace_operation_lifecycle(project_root, *protected_scope):
                    status, body = request("/api/dashboard-data", request_scope=protected_scope)
                    assert status == 401 and body["code"] == "USER_WORKSPACE_AUTH_REQUIRED"
                with workspace_operation_lifecycle(project_root, *scope):
                    status, body = request("/api/dashboard-data")
                    assert status == 503 and body["code"] == "WORKSPACE_OPERATION_LOCK_TIMEOUT"
                lock_path = _operation_lock_path(project_root, *scope)
                with lock_path.open("a+b") as stream, exclusive_file_lock(
                    stream, timeout_seconds=1, timeout_error=TimeoutError("test fixture lock was already held"),
                ):
                    status, body = request(
                        "/api/table-query", "POST",
                        payload=b'{"tableKey":"fixture","mode":"detail","operationKey":"blocked-query"}',
                    )
                    assert status == 503 and body == {
                        "code": "WORKSPACE_OPERATION_LOCK_TIMEOUT",
                        "error": "等待该工作区的写入生命周期锁超时",
                    }
                status, result = request("/api/operations/blocked-query")
                assert status == 200 and not result.get("pendingRegistration")
                receipt = result["operation"]
                assert receipt["status"] == "timed-out" and receipt["error"]["code"] == "OPERATION_TIMED_OUT"
                assert receipt["message"] == body["error"] and receipt["error"]["retryable"]
                assert not receipt["startedAt"] and receipt["durationMs"] == 0
                assert receipt["queueMs"] == receipt["totalMs"] >= 49
                assert request("/api/operations/blocked-query/cancel", "POST", payload=b'{}')[1]["operation"] == receipt
                assert request("/api/dashboard-data")[0] == 200

            fallback_key = create_workspace(
                project_root, control_database, "Bootstrap fallback", mode="blank",
                user_workspace_key=scope[0], source_workspace_key=scope[1],
            )["key"]
            original_selected = threading.Event()
            continue_bootstrap = threading.Event()

            @contextmanager
            def pause_after_selection(root, user_key, workspace_key):
                if workspace_key == scope[1]:
                    original_selected.set()
                    assert continue_bootstrap.wait(4)
                with workspace_operation_lifecycle(root, user_key, workspace_key, timeout_seconds=0.05):
                    yield

            def raw_bootstrap_response():
                with socket.create_connection(("127.0.0.1", port), timeout=4) as client:
                    client.sendall(
                        f"GET /api/app-bootstrap HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode()
                    )
                    with client.makefile("rb") as stream:
                        return stream.read()

            with (
                patch.object(server, "workspace_operation_lifecycle", new=pause_after_selection),
                ThreadPoolExecutor(max_workers=1) as executor,
            ):
                pending = executor.submit(raw_bootstrap_response)
                try:
                    assert original_selected.wait(4)
                    status, archive = request(
                        f"/api/workspaces/{scope[1]}", "POST", request_scope=(scope[0], fallback_key),
                        payload=b'{"action":"archive","requestKey":"bootstrap-archive-fixture"}',
                    )
                    assert status == 200 and archive["workspace"]["status"] == "archived"
                    with workspace_operation_lifecycle(project_root, scope[0], fallback_key):
                        continue_bootstrap.set()
                        response = pending.result(timeout=4)
                finally:
                    continue_bootstrap.set()
            headers, _, body = response.partition(b"\r\n\r\n")
            assert headers.startswith(b"HTTP/1.1 400 ")
            rejected = json.loads(body)
            assert rejected["workspaceKey"] == scope[1] and "工作区已归档" in rejected["error"]
            status, bootstrap = request("/api/app-bootstrap", request_scope=None)
            assert status == 200 and bootstrap["workspaceRegistry"]["activeWorkspaceKey"] == fallback_key


def test_persistent_import_preview_schedule_handoff() -> None:
    import dashboard_server
    from benchmark_large_data import request_import_upload
    from workspace_registry import resolve_workspace_store

    with tempfile.TemporaryDirectory(prefix="iq-", dir=TMP_ROOT) as temporary:
        project_root = Path(temporary)
        database = project_root / "control.sqlite"
        source = project_root / "fixture.csv"
        source.write_text("code,metric\nx,11\ny,22\n", encoding="utf-8")
        with temporary_dashboard_server(project_root, database) as base_url:
            _, store = resolve_workspace_store(
                project_root, database, DEFAULT_WORKSPACE_KEY,
                expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            )
            scope = (str(store.database_path.resolve()), DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY)
            preview_returned = threading.Event()
            release_preview = threading.Event()
            commit_entered = threading.Event()
            release_commit = threading.Event()
            calls = []
            release_preview_schedule = None
            run_worker = dashboard_server._run_persistent_import_job

            def pause_worker(*args, **kwargs):
                nonlocal release_preview_schedule
                calls.append(args[3])
                if len(calls) == 1:
                    release_preview_schedule = kwargs.get("release_schedule")
                    run_worker(*args, **kwargs)
                    preview_returned.set()
                    assert release_preview.wait(15), "preview drain was not released"
                    return
                if len(calls) == 2:
                    commit_entered.set()
                    assert release_commit.wait(15), "commit worker was not released"
                run_worker(*args, **kwargs)

            def wait_for_drain(job_key: str) -> None:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                        if scope not in dashboard_server.IMPORT_WORKSPACE_ACTIVE_OWNERS:
                            assert scope not in dashboard_server.IMPORT_WORKSPACE_JOB_QUEUES
                            assert (scope[0], scope[2], job_key) not in dashboard_server.IMPORT_JOB_SCHEDULED
                            return
                    time.sleep(0.02)
                raise AssertionError("workspace import queue did not drain")

            def start_import(request_key: str, execution: str) -> str:
                upload = request_import_upload(base_url, source, 10, request_key=f"{request_key}-upload")["upload"]
                status, created = request_json_error(base_url, "/api/import-jobs", {
                    "uploadToken": upload["uploadToken"], "execution": execution, "action": "create",
                    "requestKey": request_key,
                }, 10)
                assert status == 202, created
                return created["job"]["jobKey"]

            with patch.object(dashboard_server, "_run_persistent_import_job", pause_worker):
                try:
                    job_key = start_import("import-schedule-handoff", "preview")
                    job_path = f"/api/import-jobs/{job_key}"
                    assert preview_returned.wait(10), "preview worker did not finish"
                    ready = request_get_json(base_url, job_path, 5)
                    assert ready["job"]["status"] == "preview-ready", ready
                    status, receipt = request_json_error(base_url, f"{job_path}/commit", {
                        "planDigest": ready["job"]["planDigest"],
                    }, 10)
                    assert status == 202 and receipt["job"]["status"] == "committing", receipt
                    release_preview.set()
                    assert commit_entered.wait(5), "confirmation did not schedule commit before polling"
                    if release_preview_schedule is not None:
                        release_preview_schedule()
                    with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                        commit_tracked = (scope[0], scope[2], job_key) in dashboard_server.IMPORT_JOB_SCHEDULED
                    assert request_get_json(base_url, job_path, 5)["job"]["status"] == "committing"
                    with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                        waiting_after_poll = len(dashboard_server.IMPORT_WORKSPACE_JOB_QUEUES.get(scope, ()))
                finally:
                    release_preview.set()
                    release_commit.set()
                wait_for_drain(job_key)

            finished = request_get_json(base_url, job_path, 5)
            assert finished["job"]["status"] == "succeeded", finished
            table_key = quote_identifier(finished["importResult"]["tableKey"])
            with workspace_database(store.descriptor, read_only=True, project_root=project_root) as connection:
                assert connection.execute(f"SELECT COUNT(*) FROM {table_key}").fetchone()[0] == 2
                audit_events = list_audit_events(connection, user_workspace_key=scope[1], workspace_key=scope[2])
                assert sum(event["requestKey"] == "import-schedule-handoff" for event in audit_events) == 1

            with patch.object(dashboard_server, "_run_persistent_import_job", side_effect=RuntimeError("fixture worker setup failed")):
                failed_key = start_import("import-schedule-failure", "direct")
                wait_for_drain(failed_key)
            failed = request_get_json(base_url, f"/api/import-jobs/{failed_key}", 5)["job"]
            assert failed["status"] == "failed" and failed["error"]["code"] == "IMPORT_JOB_FAILED", failed

            observed = (commit_tracked, waiting_after_poll, calls)
            assert observed == (True, 0, [job_key, job_key]), observed


def test_persistent_import_recovers_outside_summary_window() -> None:
    import dashboard_server
    from benchmark_large_data import request_import_upload
    from import_job_runtime import get_import_job
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE
    from workspace_registry import resolve_workspace_store

    with tempfile.TemporaryDirectory(prefix="ir-", dir=TMP_ROOT) as temporary:
        project = Path(temporary)
        control = project / "control.sqlite"
        with temporary_dashboard_server(project, control) as base_url:
            keys = (DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY)
            _, store = resolve_workspace_store(project, control, keys[1], expected_user_workspace_key=keys[0])
            scope = (str(store.database_path.resolve()), *keys)

            def create_job(request_key: str) -> str:
                source = project / f"{request_key}.csv"
                source.write_text("code,metric\nx,11\ny,22\n", encoding="utf-8")
                upload = request_import_upload(base_url, source, 10, request_key=f"{request_key}-upload")["upload"]
                status, created = request_json_error(base_url, "/api/import-jobs", {
                    "uploadToken": upload["uploadToken"], "execution": "direct", "action": "create",
                    "requestKey": request_key,
                }, 10)
                assert status == 202, created
                return created["job"]["jobKey"]

            def wait_for_drain() -> None:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                        recovery_sweeps = getattr(dashboard_server, "IMPORT_WORKSPACE_RECOVERY_SWEEPS", {})
                        if scope not in dashboard_server.IMPORT_WORKSPACE_ACTIVE_OWNERS and scope not in recovery_sweeps:
                            return
                    time.sleep(0.02)
                raise AssertionError("workspace import queue did not drain")

            with patch.object(dashboard_server, "_run_import_postprocess", return_value=None):
                committed_key = create_job("recover-derived")
                wait_for_drain()
            with patch.object(dashboard_server, "schedule_persistent_import_job", return_value=True):
                active_key = create_job("recover-staging")

            table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)
            with workspace_database(store.descriptor, project_root=project) as connection:
                committed = get_import_job(connection, committed_key, *keys, ensure_tables=False)
                assert committed["status"] == "succeeded"
                assert committed["result"]["postprocess"]["status"] == "pending"
                assert get_import_job(connection, active_key, *keys, ensure_tables=False)["status"] == "staging"
                # Historical duplicate properties retain Python's last-value behavior during recovery.
                connection.execute(
                    f'UPDATE {table} SET "结果JSON" = ? || replace(substr("结果JSON", 2), ?, ?) WHERE "任务键" = ?',
                    (
                        '{"postprocess":{"status":"completed"},',
                        '"postprocess":{"status":"pending"',
                        r'"postproce\u0073s":{"status":"pen\u0064ing"',
                        committed_key,
                    ),
                )
                connection.execute(
                    f'UPDATE {table} SET "创建时间" = \'2000-01-01\', "更新时间" = \'2000-01-01\' '
                    'WHERE "任务键" IN (?, ?)', (active_key, committed_key),
                )
                connection.execute(f'''
                    INSERT INTO {table} SELECT job.* REPLACE (
                        'importjob_summary_fixture_' || history.index AS "任务键",
                        'summary-fixture-' || history.index AS "请求幂等键",
                        'failed' AS "状态", 'failed' AS "阶段",
                        '2001-01-01' AS "创建时间", '2001-01-01' AS "更新时间"
                    ) FROM {table} AS job CROSS JOIN range(100) AS history(index) WHERE job."任务键" = ?
                ''', (active_key,))
                connection.execute(f'''
                    INSERT INTO {table} SELECT job.* REPLACE (
                        'importjob_nested_pending_' || history.index AS "任务键",
                        'nested-pending-' || history.index AS "请求幂等键",
                        ? AS "结果JSON",
                        '1999-01-01' AS "创建时间", '1999-01-01' AS "更新时间"
                    ) FROM {table} AS job CROSS JOIN range(6) AS history(index) WHERE job."任务键" = ?
                ''', ('{"postprocess":{"status":"completed"},"related":{"status":"pending"}}', committed_key))
                connection.commit()

            with (
                patch.object(dashboard_server, "IMPORT_WORKSPACE_RECOVERY_PAGE_SIZE", 1),
                patch.object(dashboard_server, "read_import_job_recovery_page",
                             wraps=dashboard_server.read_import_job_recovery_page) as recovery_pages,
            ):
                visible = request_get_json(base_url, "/api/app-bootstrap", 15)["dashboardData"]["config"]["importJobs"]
                assert sum(job["jobKey"].startswith("importjob_summary_fixture_") for job in visible) == 100
                assert {active_key, committed_key}.isdisjoint(job["jobKey"] for job in visible)
                wait_for_drain()
            assert recovery_pages.call_count == 3, recovery_pages.call_count
            with workspace_database(store.descriptor, read_only=True, project_root=project) as connection:
                jobs = [get_import_job(connection, key, *keys, ensure_tables=False) for key in (committed_key, active_key)]
                status = [(job["status"], job["result"].get("postprocess", {}).get("status")) for job in jobs]
                assert status == [("succeeded", "completed"), ("succeeded", "completed")], status
                for job in jobs:
                    data_table = quote_identifier(job["result"]["importResult"]["tableKey"])
                    assert connection.execute(f"SELECT COUNT(*) FROM {data_table}").fetchone()[0] == 2
                    if job["jobKey"] == committed_key:
                        assert job["result"]["audit"] == committed["result"]["audit"]
                audit = list_audit_events(connection, user_workspace_key=keys[0], workspace_key=keys[1])
                assert sum(event["requestKey"] in {"recover-derived", "recover-staging"} for event in audit) == 2


def test_persistent_import_detail_recovers_unowned_queue() -> None:
    import dashboard_server
    from benchmark_large_data import request_import_upload
    from import_job_runtime import get_import_job
    from import_job_schema import IMPORT_EXECUTION_JOB_TABLE
    from workspace_registry import resolve_workspace_store

    with tempfile.TemporaryDirectory(prefix="iqclaim-", dir=TMP_ROOT) as location:
        project = Path(location)
        database = project / "control.sqlite"
        with (
            ThreadPoolExecutor(max_workers=2, thread_name_prefix="fixture-import-owner") as import_executor,
            temporary_dashboard_server(project, database) as base_url,
            patch.object(dashboard_server, "IMPORT_JOB_EXECUTOR", import_executor),
        ):
            keys = (DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY)
            _, store = resolve_workspace_store(project, database, keys[1], expected_user_workspace_key=keys[0])
            scope = (str(store.database_path.resolve()), *keys)
            table = quote_identifier(IMPORT_EXECUTION_JOB_TABLE)

            def import_body(request_key: str) -> dict:
                csv = project / f"{request_key}.csv"
                csv.write_text("code,metric\nx,11\ny,22\n", encoding="utf-8")
                upload = request_import_upload(base_url, csv, 10, request_key=f"{request_key}-upload")["upload"]
                return {"uploadToken": upload["uploadToken"], "execution": "direct", "action": "create", "requestKey": request_key}

            first = import_body("queue-owner-fault")
            follower = import_body("queue-accepted-follower")
            submit_entered = threading.Event()
            release_submit = threading.Event()
            platform_start = threading.Thread.start
            failed_starts = []

            def fail_initial_thread_starts(thread):
                if thread.name.startswith("fixture-import-owner_") and len(failed_starts) < 2:
                    failed_starts.append(thread.name)
                    if len(failed_starts) == 1:
                        submit_entered.set()
                        assert release_submit.wait(15)
                    # CPython has already queued the WorkItem at this point.
                    raise RuntimeError("fixture thread start failed")
                return platform_start(thread)

            with patch.object(threading.Thread, "start", fail_initial_thread_starts), ThreadPoolExecutor(max_workers=1) as requests:
                inflight = requests.submit(request_json_error, base_url, "/api/import-jobs", first, 20)
                try:
                    assert submit_entered.wait(6)
                    status, queued = request_json_error(base_url, "/api/import-jobs", follower, 10)
                    assert status == 202, queued
                    follower_key = queued["job"]["jobKey"]
                finally:
                    release_submit.set()
                status, failed = inflight.result(timeout=12)
                assert status == 500 and failed["code"] == "IMPORT_JOB_FAILED", failed

            with workspace_database(store.descriptor, read_only=True, project_root=project) as connection:
                first_key = connection.execute(
                    f'SELECT "任务键" FROM {table} WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ?',
                    (*keys, first["requestKey"]),
                ).fetchone()[0]
            status, canceled = request_json_error(base_url, f"/api/import-jobs/{first_key}/cancel", {}, 10)
            assert status == 200 and canceled["job"]["cancelRequested"], canceled

            detail = request_get_json(base_url, f"/api/import-jobs/{follower_key}", 10)
            assert detail["job"]["jobKey"] == follower_key
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                    if scope not in dashboard_server.IMPORT_WORKSPACE_ACTIVE_OWNERS:
                        break
                time.sleep(0.02)
            else:
                raise AssertionError("the re-armed import owner did not drain")

            with workspace_database(store.descriptor, read_only=True, project_root=project) as connection:
                finished = get_import_job(connection, follower_key, *keys, ensure_tables=False)
                assert (finished["status"], len(failed_starts)) == ("succeeded", 2), (finished["status"], len(failed_starts))
                assert finished["result"]["importResult"]["importedRows"] == 2
                audit = list_audit_events(connection, user_workspace_key=keys[0], workspace_key=keys[1])
                assert [record["requestKey"] for record in audit] == [follower["requestKey"]]


def test_persistent_import_http_lifecycle() -> float:
    import dashboard_server
    from workspace_registry import resolve_workspace_store

    storage_engine = "duckdb"
    persistent_cancel_ms = 0.0

    def raw_request(base_url: str, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None):
        target = urlsplit(base_url)
        client = http.client.HTTPConnection(target.hostname, target.port, timeout=30)
        try:
            client.request(method, path, body=body, headers={**DEFAULT_SCOPE_HEADERS, **(headers or {})})
            response = client.getresponse()
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
        finally:
            client.close()

    def wait_job(base_url: str, job_key: str, terminal: set[str], timeout: float = 15) -> dict:
        deadline = time.monotonic() + timeout
        latest: dict = {}
        while time.monotonic() < deadline:
            status, latest = raw_request(base_url, "GET", f"/api/import-jobs/{job_key}")
            assert_true(status == 200, f"import job GET failed: {latest}")
            if latest["job"]["status"] in terminal:
                return latest
            time.sleep(0.03)
        raise AssertionError(f"persistent import did not converge: {latest}")

    def wait_postprocess(base_url: str, job_key: str, timeout: float = 15) -> dict:
        deadline = time.monotonic() + timeout
        latest: dict = {}
        while time.monotonic() < deadline:
            status, latest = raw_request(base_url, "GET", f"/api/import-jobs/{job_key}")
            assert_true(status == 200, f"postprocess job GET failed: {latest}")
            postprocess = (latest["job"].get("result") or {}).get("postprocess") or {}
            if latest["job"]["status"] == "succeeded" and postprocess.get("status") in {"completed", "failed"}:
                return latest
            time.sleep(0.03)
        raise AssertionError(f"persistent import postprocess did not converge: {latest}")

    temp_base = ROOT / "tmp"
    temp_base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-persistent-import-", dir=temp_base) as temporary:
        project_root = Path(temporary)
        database = project_root / "main.sqlite"
        owner_a_started = threading.Event()
        owner_b_started = threading.Event()
        owner_c_started = threading.Event()
        release_owner_scheduler = threading.Event()
        original_import_worker = dashboard_server._run_persistent_import_job

        def fake_import_worker(
            _database_path: Path,
            _user_workspace_key: str,
            _workspace_key: str,
            job_key: str,
            _actor: str,
            _role: str,
            _source: str,
            *,
            release_schedule=None,
        ) -> None:
            if job_key == "owner-job-a":
                owner_a_started.set()
                release_owner_scheduler.wait(2)
            elif job_key == "owner-job-b":
                owner_b_started.set()
            elif job_key == "owner-job-c":
                owner_c_started.set()
                release_owner_scheduler.wait(2)

        dashboard_server._run_persistent_import_job = fake_import_worker
        try:
            assert_true(
                dashboard_server.schedule_persistent_import_job(
                    database,
                    DEFAULT_USER_WORKSPACE_KEY,
                    "queue-main",
                    "owner-job-a",
                    "regression",
                    "owner",
                    "regression",
                ),
                "first workspace owner was not scheduled",
            )
            assert_true(owner_a_started.wait(1), "first workspace owner did not start")
            assert_true(
                dashboard_server.schedule_persistent_import_job(
                    database,
                    DEFAULT_USER_WORKSPACE_KEY,
                    "queue-main",
                    "owner-job-b",
                    "regression",
                    "owner",
                    "regression",
                ),
                "same-workspace sibling was not queued",
            )
            assert_true(
                dashboard_server.schedule_persistent_import_job(
                    database,
                    DEFAULT_USER_WORKSPACE_KEY,
                    "queue-other",
                    "owner-job-c",
                    "regression",
                    "owner",
                    "regression",
                ),
                "different workspace owner was not scheduled",
            )
            assert_true(
                owner_c_started.wait(1) and not owner_b_started.is_set(),
                "a queued sibling must not occupy the executor slot needed by another workspace",
            )
        finally:
            release_owner_scheduler.set()
            owner_b_started.wait(2)
            dashboard_server._run_persistent_import_job = original_import_worker
        assert_true(owner_b_started.wait(2), "same-workspace sibling did not run after its owner released")
        scheduler_idle_deadline = time.monotonic() + 3
        while time.monotonic() < scheduler_idle_deadline:
            with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                if not dashboard_server.IMPORT_JOB_SCHEDULED:
                    break
            time.sleep(0.02)
        assert_true(not dashboard_server.IMPORT_JOB_SCHEDULED, "owner scheduler did not drain every queued job")

        parallel_owner_lock = threading.Lock()
        parallel_owner_release = threading.Event()
        parallel_owner_entered = threading.Event()
        parallel_owner_count = 0
        parallel_owner_errors: list[BaseException] = []

        def hold_distinct_workspace_owner(workspace_key: str) -> None:
            nonlocal parallel_owner_count
            try:
                owner = dashboard_server.import_workspace_owner_lock(
                    database,
                    DEFAULT_USER_WORKSPACE_KEY,
                    workspace_key,
                )
                with owner:
                    with parallel_owner_lock:
                        parallel_owner_count += 1
                        if parallel_owner_count == 2:
                            parallel_owner_entered.set()
                    parallel_owner_release.wait(2)
            except BaseException as error:
                parallel_owner_errors.append(error)

        distinct_owner_threads = [
            threading.Thread(target=hold_distinct_workspace_owner, args=(key,), daemon=True)
            for key in ("parallel-a", "parallel-b")
        ]
        for owner_thread in distinct_owner_threads:
            owner_thread.start()
        try:
            assert_true(
                parallel_owner_entered.wait(1),
                "different workspaces must be able to own import writers concurrently",
            )
        finally:
            parallel_owner_release.set()
            for owner_thread in distinct_owner_threads:
                owner_thread.join(timeout=3)
        assert_true(not parallel_owner_errors, f"distinct workspace owner queue failed: {parallel_owner_errors}")
        with isolated_temp_root(project_root / "temp"), temporary_dashboard_server(
            project_root,
            database,
            storage_engine=storage_engine,
        ) as base_url:
            _, runtime_store = resolve_workspace_store(
                project_root,
                database,
                DEFAULT_WORKSPACE_KEY,
                expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            )
            bootstrap_status, bootstrap_payload = raw_request(
                base_url,
                "GET",
                "/api/app-bootstrap",
            )
            assert_true(
                bootstrap_status == 200 and "dashboardData" in bootstrap_payload,
                f"app bootstrap failed before system status: {bootstrap_payload}",
            )
            system_status_code, system_status_payload = raw_request(
                base_url,
                "GET",
                "/api/system-status",
            )
            assert_true(
                system_status_code == 200 and system_status_payload.get("ok") is True,
                f"system status schema preparation failed after bootstrap: {system_status_payload}",
            )
            for legacy_endpoint in ("/api/import-data", "/api/module-import"):
                legacy_body = b"legacy multipart body must not be parsed"
                legacy_status, legacy_payload = raw_request(
                    base_url,
                    "POST",
                    legacy_endpoint,
                    legacy_body,
                    {
                        "Content-Type": "multipart/form-data; boundary=obsolete",
                        "Content-Length": str(len(legacy_body)),
                    },
                )
                assert_true(legacy_status == 410, f"legacy import endpoint remained active: {legacy_payload}")
                assert_true(
                    legacy_payload == {
                        "error": "该同步导入端点已移除，请使用持久导入任务接口",
                        "code": "LEGACY_IMPORT_ENDPOINT_REMOVED",
                        "replacement": {
                            "upload": "POST /api/import-uploads",
                            "createJob": "POST /api/import-jobs",
                            "status": "GET /api/import-jobs/{jobKey}",
                        },
                    },
                    f"legacy import replacement receipt drifted: {legacy_payload}",
                )
            content = b"key,value\nA,old\nB,two\nC,three\n"
            status, uploaded = raw_request(base_url, "POST", "/api/import-uploads", content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(content)),
                "X-BI-Filename": "persistent.csv",
                "X-BI-Request-Key": "persistent-upload-1",
            })
            assert_true(status == 201, f"upload endpoint failed: {uploaded}")
            upload_token = uploaded["upload"]["uploadToken"]
            preview_body = json.dumps({
                "uploadToken": upload_token,
                "execution": "preview",
                "action": "create",
                "requestKey": "persistent-preview-1",
            }).encode()
            status, created = raw_request(base_url, "POST", "/api/import-jobs", preview_body, {
                "Content-Type": "application/json",
                "Content-Length": str(len(preview_body)),
            })
            assert_true(status == 202, f"preview job creation failed: {created}")
            preview = wait_job(base_url, created["job"]["jobKey"], {"preview-ready", "failed"})
            assert_true(preview["job"]["status"] == "preview-ready", f"preview failed: {preview}")
            preview_key = preview["job"]["jobKey"]
            sibling_body = json.dumps({
                "name": "导入预演作用域隔离",
                "mode": "blank",
                "sourceWorkspaceKey": DEFAULT_WORKSPACE_KEY,
            }).encode()
            status, sibling = raw_request(base_url, "POST", "/api/workspaces", sibling_body, {
                "Content-Type": "application/json",
                "X-BI-Request-Key": "persistent-preview-scope-sibling",
            })
            assert_true(status == 201, f"preview scope fixture creation failed: {sibling}")
            sibling_scope = {"X-BI-Workspace-Key": sibling["workspace"]["key"]}
            status, sibling_upload = raw_request(base_url, "POST", "/api/import-uploads", b"key,value\nA,sibling\n", {
                **sibling_scope,
                "Content-Type": "application/octet-stream",
                "X-BI-Filename": "preview-scope-sibling.csv",
                "X-BI-Request-Key": "persistent-preview-scope-sibling-upload",
            })
            assert_true(status == 201, f"preview scope sibling upload failed: {sibling_upload}")
            for scope, expected_status, expected_code in (
                (sibling_scope, 404, "IMPORT_RUNTIME_NOT_FOUND"),
                ({"X-BI-User-Workspace-Key": "preview-other-user"}, 400, "WORKSPACE_SCOPE_INVALID"),
            ):
                status, rejected = raw_request(base_url, "GET", f"/api/import-jobs/{preview_key}", headers=scope)
                assert_true(
                    status == expected_status and rejected.get("code") == expected_code and "preview" not in rejected,
                    f"preview must be visible only to its user workspace and sandbox: {rejected}",
                )
            with dashboard_server.workspace_operation_lifecycle(project_root, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY):
                dashboard_server._persist_import_job_failure(
                    runtime_store.database_path, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
                    preview_key, RuntimeError("late synthetic worker failure"), None,
                )
            status, preview_retry = raw_request(
                base_url, "POST", "/api/import-jobs", preview_body, {"Content-Type": "application/json"},
            )
            assert_true(
                status == 200 and preview_retry["created"] is False
                and preview_retry["job"] == preview["job"],
                f"late failure or retry changed the ready preview: {preview_retry}",
            )
            commit_body = json.dumps({"planDigest": preview["job"]["planDigest"]}).encode()
            with patch.object(dashboard_server, "_run_import_postprocess", return_value=None):
                status, committed = raw_request(
                    base_url, "POST", f"/api/import-jobs/{preview_key}/commit", commit_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(commit_body))},
                )
                assert_true(status == 202, f"preview commit failed: {committed}")
                succeeded = wait_job(base_url, preview_key, {"succeeded", "failed", "canceled", "preview-stale"})
                assert_true(
                    succeeded["job"]["status"] == "succeeded"
                    and succeeded["job"]["result"]["postprocess"]["status"] == "pending",
                    f"preview commit did not persist pending post-processing: {succeeded}",
                )
            postprocessed = wait_postprocess(base_url, preview_key)
            assert_true(
                postprocessed["job"]["result"]["postprocess"]["status"] == "completed"
                and postprocessed["audit"] == succeeded["audit"],
                f"succeeded job did not resume post-processing with its original audit: {postprocessed}",
            )
            assert_true(succeeded["importResult"]["importedRows"] == 3, "GET must replay the full committed import result")
            assert_true("dashboardData" in succeeded, "successful GET must include refreshable dashboard data")
            status, terminal_create_replay = raw_request(base_url, "POST", "/api/import-jobs", preview_body, {
                "Content-Type": "application/json",
                "Content-Length": str(len(preview_body)),
            })
            assert_true(status == 200, f"terminal create replay failed: {terminal_create_replay}")
            assert_true(
                terminal_create_replay["created"] is False
                and terminal_create_replay["job"]["jobKey"] == preview["job"]["jobKey"]
                and terminal_create_replay["job"]["status"] == "succeeded",
                f"terminal create replay changed the durable job identity: {terminal_create_replay}",
            )
            replayed_detail = wait_job(base_url, preview["job"]["jobKey"], {"succeeded"})
            assert_true(
                replayed_detail["importResult"]["importedRows"] == 3
                and "dashboardData" in replayed_detail,
                f"GET must reconcile a terminal create replay to its full receipt: {replayed_detail}",
            )
            status, terminal_commit_replay = raw_request(
                base_url,
                "POST",
                f"/api/import-jobs/{preview['job']['jobKey']}/commit",
                commit_body,
                {"Content-Type": "application/json", "Content-Length": str(len(commit_body))},
            )
            assert_true(
                status == 202
                and terminal_commit_replay["job"]["jobKey"] == preview["job"]["jobKey"]
                and terminal_commit_replay["job"]["status"] == "succeeded",
                f"terminal commit replay changed the durable job identity: {terminal_commit_replay}",
            )
            commit_replayed_detail = wait_job(base_url, preview["job"]["jobKey"], {"succeeded"})
            assert_true(
                commit_replayed_detail["importResult"]["importedRows"] == 3
                and "dashboardData" in commit_replayed_detail,
                f"GET must reconcile a terminal commit replay to its full receipt: {commit_replayed_detail}",
            )
            # A direct job plans and commits under one continuous workspace
            # lifecycle, so it must not hash the unchanged target twice.  A
            # preview is confirmed by a later request and must revalidate once.
            import import_dashboard_data as import_dashboard_data_module
            target_table_key = str(succeeded["importResult"]["tableKey"])
            original_table_revision = import_dashboard_data_module.table_import_revision
            revision_calls: list[str] = []

            def tracked_table_revision(connection, table_key, *args, **kwargs):
                revision_calls.append(str(table_key))
                return original_table_revision(connection, table_key, *args, **kwargs)

            import_dashboard_data_module.table_import_revision = tracked_table_revision
            try:
                direct_revision_content = b"key,value\nDIRECT-REVISION,one-scan\n"
                status, direct_revision_upload = raw_request(
                    base_url,
                    "POST",
                    "/api/import-uploads",
                    direct_revision_content,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(direct_revision_content)),
                        "X-BI-Filename": "direct-revision.csv",
                        "X-BI-Request-Key": f"persistent-{storage_engine}-direct-revision-upload",
                    },
                )
                assert_true(status == 201, f"direct revision upload failed: {direct_revision_upload}")
                direct_revision_body = json.dumps({
                    "uploadToken": direct_revision_upload["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": "append",
                    "tableKey": target_table_key,
                    "requestKey": f"persistent-{storage_engine}-direct-revision-job",
                }).encode()
                status, direct_revision_job = raw_request(
                    base_url,
                    "POST",
                    "/api/import-jobs",
                    direct_revision_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(direct_revision_body))},
                )
                assert_true(status == 202, f"direct revision job failed: {direct_revision_job}")
                direct_revision_done = wait_job(
                    base_url,
                    direct_revision_job["job"]["jobKey"],
                    {"succeeded", "failed", "preview-stale"},
                )
                assert_true(direct_revision_done["job"]["status"] == "succeeded", f"direct revision import failed: {direct_revision_done}")
                wait_postprocess(base_url, direct_revision_job["job"]["jobKey"])
                assert_true(
                    revision_calls == [],
                    f"direct import under one continuous lock must not hash target revision: {revision_calls}",
                )

                revision_calls.clear()
                preview_revision_content = b"key,value\nPREVIEW-REVISION,two-scans\n"
                status, preview_revision_upload = raw_request(
                    base_url,
                    "POST",
                    "/api/import-uploads",
                    preview_revision_content,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(preview_revision_content)),
                        "X-BI-Filename": "preview-revision.csv",
                        "X-BI-Request-Key": f"persistent-{storage_engine}-preview-revision-upload",
                    },
                )
                assert_true(status == 201, f"preview revision upload failed: {preview_revision_upload}")
                preview_revision_body = json.dumps({
                    "uploadToken": preview_revision_upload["upload"]["uploadToken"],
                    "execution": "preview",
                    "action": "merge",
                    "tableKey": target_table_key,
                    "uniqueFields": ["key"],
                    "conflictRule": "overwrite",
                    "requestKey": f"persistent-{storage_engine}-preview-revision-job",
                }).encode()
                status, preview_revision_job = raw_request(
                    base_url,
                    "POST",
                    "/api/import-jobs",
                    preview_revision_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(preview_revision_body))},
                )
                assert_true(status == 202, f"preview revision job failed: {preview_revision_job}")
                preview_revision_ready = wait_job(
                    base_url,
                    preview_revision_job["job"]["jobKey"],
                    {"preview-ready", "failed"},
                )
                assert_true(preview_revision_ready["job"]["status"] == "preview-ready", f"preview revision plan failed: {preview_revision_ready}")
                revision_preview = preview_revision_ready["preview"]
                matching_table, = [item for item in revision_preview["matches"] if item["tableKey"] == target_table_key]
                rule_preview = revision_preview["customRulePreview"]
                assert_true(
                    revision_preview["headers"] == ["key", "value"]
                    and revision_preview["rowCount"] == 1
                    and revision_preview["rowCountExact"] is True
                    and matching_table["matchType"] == "exactOrder"
                    and rule_preview["tableKey"] == target_table_key
                    and rule_preview["uniqueFields"] == ["key"] and rule_preview["conflictRule"] == "overwrite"
                    and rule_preview["quality"]["validKeyRows"] == 1
                    and rule_preview["mergePlan"]["insertedRows"] == 1,
                    f"staged merge preview changed its public projection: {revision_preview}",
                )
                assert "two-scans" not in json.dumps(preview_revision_ready)
                review_path = f"/api/import-jobs/{preview_revision_ready['job']['jobKey']}?mergeReview="
                assert raw_request(base_url, "GET", review_path + "wrong")[0] == 409
                assert revision_calls == [target_table_key], "Polls and rejected reads must not rehash the target"
                review_url = review_path + preview_revision_ready["job"]["planDigest"]
                status, sample = raw_request(base_url, "GET", review_url)
                assert status == 200 and sample["rows"][0]["changes"] == [
                    {"field": "value", "before": None, "after": "two-scans"}
                ], sample
                assert revision_calls == [target_table_key] * 2, "Opening the sample must verify the target once"
                preview_revision_commit = json.dumps({"planDigest": preview_revision_ready["job"]["planDigest"]}).encode()
                status, preview_revision_committed = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-jobs/{preview_revision_job['job']['jobKey']}/commit",
                    preview_revision_commit,
                    {"Content-Type": "application/json", "Content-Length": str(len(preview_revision_commit))},
                )
                assert_true(status == 202, f"preview revision commit failed: {preview_revision_committed}")
                preview_revision_done = wait_job(
                    base_url,
                    preview_revision_job["job"]["jobKey"],
                    {"succeeded", "failed", "preview-stale"},
                )
                assert_true(preview_revision_done["job"]["status"] == "succeeded", f"preview revision import failed: {preview_revision_done}")
                wait_postprocess(base_url, preview_revision_job["job"]["jobKey"])
                assert raw_request(base_url, "GET", review_url)[0] == 409
                assert_true(
                    revision_calls == [target_table_key] * 3,
                    f"preview, explicit sample and worker-held commit must each hash the target once: {revision_calls}",
                )
            finally:
                import_dashboard_data_module.table_import_revision = original_table_revision

            for malformed_index, (malformed_content, actual_columns, source_row) in enumerate((
                (b"key,value\nA,1,extra\n", 3, 2),
                (b"key,value\nA\n", 1, 2),
                (b"key,value\n" + b"A,10\n" * 240000 + b"B,20,EXTRA\n", 3, 240002),
            )):
                malformed_upload_key = f"persistent-{storage_engine}-malformed-upload-{malformed_index}"
                status, malformed_upload = raw_request(
                    base_url,
                    "POST",
                    "/api/import-uploads",
                    malformed_content,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(malformed_content)),
                        "X-BI-Filename": f"malformed-{malformed_index}.csv",
                        "X-BI-Request-Key": malformed_upload_key,
                    },
                )
                assert_true(status == 201, f"malformed upload receipt failed: {malformed_upload}")
                malformed_body = json.dumps({
                    "uploadToken": malformed_upload["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": "create",
                    "requestKey": f"persistent-{storage_engine}-malformed-job-{malformed_index}",
                }).encode()
                status, malformed_job = raw_request(
                    base_url,
                    "POST",
                    "/api/import-jobs",
                    malformed_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(malformed_body))},
                )
                assert_true(status == 202, f"malformed job creation failed: {malformed_job}")
                malformed_terminal = wait_job(
                    base_url,
                    malformed_job["job"]["jobKey"],
                    {"failed", "succeeded"},
                )
                assert_true(malformed_terminal["job"]["status"] == "failed", "malformed CSV must fail atomically")
                assert_true(
                    malformed_terminal["job"]["error"]["details"] == {
                        "sourceRow": source_row,
                        "expectedColumns": 2,
                        "actualColumns": actual_columns,
                        "rejectedRows": 0,
                    },
                    f"malformed CSV receipt drifted: {malformed_terminal}",
                )

            # Concurrent terminal polling may refresh derived profile/WebAgent
            # metadata.  It must use the same workspace -> user WebAgent ->
            # workspace WebAgent order as the background payload refresh.
            original_build_payload = dashboard_server.build_payload
            refresh_state_lock = threading.Lock()
            active_refreshes = 0
            max_active_refreshes = 0

            def tracked_build_payload(*args, **kwargs):
                nonlocal active_refreshes, max_active_refreshes
                with refresh_state_lock:
                    active_refreshes += 1
                    max_active_refreshes = max(max_active_refreshes, active_refreshes)
                try:
                    time.sleep(0.04)
                    return original_build_payload(*args, **kwargs)
                finally:
                    with refresh_state_lock:
                        active_refreshes -= 1

            dashboard_server.build_payload = tracked_build_payload
            try:
                with ThreadPoolExecutor(max_workers=4) as executor:
                    concurrent_terminal_responses = list(executor.map(
                        lambda _index: raw_request(
                            base_url,
                            "GET",
                            f"/api/import-jobs/{preview['job']['jobKey']}",
                        ),
                        range(4),
                    ))
            finally:
                dashboard_server.build_payload = original_build_payload
            assert_true(
                max_active_refreshes == 1,
                f"terminal payload refreshes must be serialized, observed {max_active_refreshes}",
            )
            for terminal_status, terminal_response in concurrent_terminal_responses:
                assert_true(
                    terminal_status == 200
                    and terminal_response["job"]["status"] == "succeeded"
                    and "dashboardData" in terminal_response,
                    f"concurrent terminal refresh failed: {terminal_response}",
                )
                warning_text = " ".join(str(item) for item in terminal_response.get("warnings") or []).lower()
                assert_true(
                    "duplicate" not in warning_text and "constraint" not in warning_text,
                    f"terminal refresh exposed duplicate metadata: {terminal_response.get('warnings')}",
                )
            # Roll back after the payload was assembled. The original import
            # remains committed, but this refresh cannot supply dashboard data.
            open_db = dashboard_server.open_connection

            @contextmanager
            def rolled_back_refresh(**options):
                with open_db(**options) as db:
                    yield db
                    raise RuntimeError("synthetic terminal refresh rollback")

            def rollback_after_build(**options):
                if options.get("purpose") == "import-terminal-refresh":
                    return rolled_back_refresh(**options)
                return open_db(**options)

            with patch.object(dashboard_server, "open_connection", rollback_after_build):
                status, receipt = raw_request(base_url, "GET", f"/api/import-jobs/{preview_key}")
            assert status == 200 and receipt["committed"] and receipt["job"]["status"] == "succeeded"
            assert receipt["audit"] == succeeded["audit"] and "dashboardData" not in receipt
            assert "synthetic terminal refresh rollback" in str(receipt.get("warnings"))

            with runtime_store.connect(read_only=True, purpose="regression-terminal-refresh") as verification:
                duplicate_profiles = verification.execute(
                    'SELECT "数据表键", "字段名", COUNT(*) '
                    'FROM "字段画像缓存" GROUP BY "数据表键", "字段名" HAVING COUNT(*) > 1'
                ).fetchall()
            assert_true(not duplicate_profiles, f"terminal refresh duplicated field metadata: {duplicate_profiles}")

            direct_body = json.dumps({
                "uploadToken": upload_token,
                "execution": "direct",
                "action": "create",
                "requestKey": "persistent-direct-2",
            }).encode()
            status, direct = raw_request(base_url, "POST", "/api/import-jobs", direct_body, {
                "Content-Type": "application/json",
                "Content-Length": str(len(direct_body)),
            })
            assert_true(status == 202, f"second intent creation failed: {direct}")
            assert_true(direct["job"]["stagingTable"] == preview["job"]["stagingTable"], "second intent must reuse parsed staging")
            direct_done = wait_job(base_url, direct["job"]["jobKey"], {"succeeded", "failed"})
            assert_true(direct_done["job"]["status"] == "succeeded", f"direct import failed: {direct_done}")
            wait_postprocess(base_url, direct["job"]["jobKey"])

            # One workspace owns one persistent-import writer.  Two intents may
            # share one upload staging table while another upload is queued;
            # all must complete without overlapping catalog writes.  The global
            # executor still permits a different workspace to run in parallel.
            queue_shared_content = b"key,value\nQ1,shared\n"
            status, queue_shared_upload = raw_request(base_url, "POST", "/api/import-uploads", queue_shared_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(queue_shared_content)),
                "X-BI-Filename": "queue-shared.csv",
                "X-BI-Request-Key": f"persistent-{storage_engine}-queue-shared-upload",
            })
            assert_true(status == 201, f"queue shared upload failed: {queue_shared_upload}")
            queue_other_content = b"key,value\nQ2,other\n"
            status, queue_other_upload = raw_request(base_url, "POST", "/api/import-uploads", queue_other_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(queue_other_content)),
                "X-BI-Filename": "queue-other.csv",
                "X-BI-Request-Key": f"persistent-{storage_engine}-queue-other-upload",
            })
            assert_true(status == 201, f"queue other upload failed: {queue_other_upload}")

            queue_stage_lock = threading.Lock()
            queue_active_stages = 0
            queue_max_active_stages = 0
            queue_stage_calls = 0
            original_stage_for_queue = import_dashboard_data_module.stage_uploaded_table

            def tracked_queue_stage(*args, **kwargs):
                nonlocal queue_active_stages, queue_max_active_stages, queue_stage_calls
                with queue_stage_lock:
                    queue_active_stages += 1
                    queue_stage_calls += 1
                    queue_max_active_stages = max(queue_max_active_stages, queue_active_stages)
                try:
                    time.sleep(0.05)
                    return original_stage_for_queue(*args, **kwargs)
                finally:
                    with queue_stage_lock:
                        queue_active_stages -= 1

            def create_queued_job(index: int, upload_token: str) -> tuple[int, dict]:
                body = json.dumps({
                    "uploadToken": upload_token,
                    "execution": "direct",
                    "action": "create",
                    "requestKey": f"persistent-{storage_engine}-queue-job-{index}",
                }).encode()
                return raw_request(
                    base_url,
                    "POST",
                    "/api/import-jobs",
                    body,
                    {"Content-Type": "application/json", "Content-Length": str(len(body))},
                )

            import_dashboard_data_module.stage_uploaded_table = tracked_queue_stage
            try:
                with ThreadPoolExecutor(max_workers=3) as executor:
                    queued_created = list(executor.map(
                        lambda item: create_queued_job(*item),
                        (
                            (1, queue_shared_upload["upload"]["uploadToken"]),
                            (2, queue_shared_upload["upload"]["uploadToken"]),
                            (3, queue_other_upload["upload"]["uploadToken"]),
                        ),
                    ))
                for queued_status, queued_job in queued_created:
                    assert_true(queued_status == 202, f"queued import creation failed: {queued_job}")
                queued_done = [
                    wait_job(base_url, queued_job["job"]["jobKey"], {"succeeded", "failed", "canceled"}, timeout=30)
                    for _queued_status, queued_job in queued_created
                ]
                for completed_queue_job in queued_done:
                    assert_true(
                        completed_queue_job["job"]["status"] == "succeeded",
                        f"serialized import queue failed: {completed_queue_job}",
                    )
                    warning_text = " ".join(str(item) for item in completed_queue_job.get("warnings") or []).lower()
                    assert_true(
                        "catalog" not in warning_text and "conflict" not in warning_text,
                        f"serialized queue exposed a catalog conflict: {completed_queue_job.get('warnings')}",
                    )
            finally:
                import_dashboard_data_module.stage_uploaded_table = original_stage_for_queue
            assert_true(queue_max_active_stages == 1, f"one workspace must have one staging writer: {queue_max_active_stages}")
            assert_true(queue_stage_calls == 2, f"shared upload must stage once while the other upload stages once: {queue_stage_calls}")
            assert_true(
                queued_created[0][1]["job"]["stagingTable"] == queued_created[1][1]["job"]["stagingTable"],
                "same-upload intents must share one durable staging table",
            )

            target_table_key = str(succeeded["importResult"]["tableKey"])
            status, initial_derived_payload = raw_request(base_url, "GET", "/api/dashboard-data")
            assert_true(status == 200, f"derived payload GET failed: {initial_derived_payload}")
            assert_true(
                initial_derived_payload["config"]["relationshipRecommendations"] == [],
                f"{storage_engine} payload must not auto-recommend relationships",
            )
            profile_body = json.dumps({"tableKey": target_table_key, "fields": ["key"]}).encode()
            status, profile_analysis = raw_request(base_url, "POST", "/api/field-profiles/analyze", profile_body, {
                "Content-Type": "application/json",
                "Content-Length": str(len(profile_body)),
                "X-BI-Operation-Key": f"persistent-{storage_engine}-manual-profile",
            })
            assert_true(
                status == 200
                and profile_analysis["operation"]["status"] == "succeeded"
                and profile_analysis["analyzedFields"] == ["key"],
                f"{storage_engine} manual field analysis failed: {profile_analysis}",
            )
            recommendation_body = json.dumps({"limit": 40}).encode()
            status, relationship_recommendation = raw_request(
                base_url,
                "POST",
                "/api/relationship-recommendations",
                recommendation_body,
                {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(recommendation_body)),
                    "X-BI-Operation-Key": f"persistent-{storage_engine}-manual-relationships",
                },
            )
            assert_true(
                status == 200
                and relationship_recommendation["operation"]["status"] == "succeeded"
                and relationship_recommendation["excludedSavedRelationships"] is True,
                f"{storage_engine} manual relationship recommendation failed: {relationship_recommendation}",
            )

            stale_content = b"key,value\nZ,pending\n"
            status, stale_upload = raw_request(base_url, "POST", "/api/import-uploads", stale_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(stale_content)),
                "X-BI-Filename": "same-length-stale.csv",
                "X-BI-Request-Key": f"persistent-{storage_engine}-stale-upload",
            })
            assert_true(status == 201, f"stale-check upload failed: {stale_upload}")
            stale_spec = json.dumps({
                "uploadToken": stale_upload["upload"]["uploadToken"],
                "execution": "preview",
                "action": "append",
                "tableKey": target_table_key,
                "requestKey": f"persistent-{storage_engine}-stale-job",
            }).encode()
            status, stale_created = raw_request(base_url, "POST", "/api/import-jobs", stale_spec, {
                "Content-Type": "application/json",
                "Content-Length": str(len(stale_spec)),
            })
            assert_true(status == 202, f"stale-check preview creation failed: {stale_created}")
            stale_preview = wait_job(
                base_url,
                stale_created["job"]["jobKey"],
                {"preview-ready", "failed"},
            )
            assert_true(stale_preview["job"]["status"] == "preview-ready", f"stale-check preview failed: {stale_preview}")
            with runtime_store.connect(purpose="regression-preview-stale") as mutation:
                before = mutation.execute(
                    f'SELECT "value" FROM "{target_table_key}" WHERE "key" = ?',
                    ("B",),
                ).fetchone()
                assert_true(before is not None and before[0] == "two", f"stale-check fixture is invalid: {before}")
                mutation.execute(
                    f'UPDATE "{target_table_key}" SET "value" = ? WHERE "key" = ?',
                    ("six", "B"),
                )
                mutation.commit()
            stale_commit_body = json.dumps({"planDigest": stale_preview["job"]["planDigest"]}).encode()
            status, stale_commit = raw_request(
                base_url,
                "POST",
                f"/api/import-jobs/{stale_preview['job']['jobKey']}/commit",
                stale_commit_body,
                {"Content-Type": "application/json", "Content-Length": str(len(stale_commit_body))},
            )
            assert_true(
                status == 202 and stale_commit["job"]["status"] == "committing",
                f"preview confirmation should enqueue worker-held stale validation: {stale_commit}",
            )
            stale_done = wait_job(base_url, stale_preview["job"]["jobKey"], {"preview-stale"})
            assert_true(
                stale_done["job"]["status"] == "preview-stale"
                and (stale_done["job"].get("error") or {}).get("code") == "IMPORT_PREVIEW_STALE",
                f"same-length target mutation must persist preview-stale: {stale_done}",
            )

            expired_content = b"key,value\nEXPIRED,never-commit\n"
            status, expired_upload = raw_request(base_url, "POST", "/api/import-uploads", expired_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(expired_content)),
                "X-BI-Filename": "expired-preview.csv",
                "X-BI-Request-Key": f"persistent-{storage_engine}-expired-upload",
            })
            assert_true(status == 201, f"expired-preview upload failed: {expired_upload}")
            expired_spec = json.dumps({
                "uploadToken": expired_upload["upload"]["uploadToken"],
                "execution": "preview",
                "action": "append",
                "tableKey": target_table_key,
                "requestKey": f"persistent-{storage_engine}-expired-job",
            }).encode()
            status, expired_created = raw_request(base_url, "POST", "/api/import-jobs", expired_spec, {
                "Content-Type": "application/json",
                "Content-Length": str(len(expired_spec)),
            })
            assert_true(status == 202, f"expired-preview job creation failed: {expired_created}")
            expired_preview = wait_job(
                base_url,
                expired_created["job"]["jobKey"],
                {"preview-ready", "failed"},
            )
            assert_true(expired_preview["job"]["status"] == "preview-ready", f"expired-preview setup failed: {expired_preview}")
            with runtime_store.connect(purpose="regression-expired-preview") as expiration_connection:
                expiration_connection.execute(
                    'UPDATE "导入执行任务" SET "过期时间" = ? WHERE "任务键" = ?',
                    ("2000-01-01T00:00:00", expired_created["job"]["jobKey"]),
                )
                expiration_connection.commit()
            expired_commit_body = json.dumps({"planDigest": expired_preview["job"]["planDigest"]}).encode()
            status, expired_commit = raw_request(
                base_url,
                "POST",
                f"/api/import-jobs/{expired_created['job']['jobKey']}/commit",
                expired_commit_body,
                {"Content-Type": "application/json", "Content-Length": str(len(expired_commit_body))},
            )
            expired_message = "导入预演已过期，请重新预演"
            assert (status, expired_commit) == (409, {
                "code": "IMPORT_PREVIEW_EXPIRED", "error": expired_message, "committed": False,
            })
            expired_done = wait_job(
                base_url,
                expired_created["job"]["jobKey"],
                {"preview-stale"},
            )
            expired_job = expired_done["job"]
            assert (
                expired_job["status"], expired_job["stage"], expired_job["progress"], expired_job["message"], expired_job["error"],
            ) == (
                "preview-stale", "preview-stale", 100, expired_message,
                {"code": "IMPORT_PREVIEW_EXPIRED", "message": expired_message},
            )

            def upload_and_run_mode(
                mode: str,
                mode_content: bytes,
                *,
                unique_fields: list[str] | None = None,
            ) -> dict:
                request_prefix = f"persistent-{storage_engine}-{mode}"
                status, mode_upload = raw_request(base_url, "POST", "/api/import-uploads", mode_content, {
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(mode_content)),
                    "X-BI-Filename": f"{mode}.csv",
                    "X-BI-Request-Key": f"{request_prefix}-upload",
                })
                assert_true(status == 201, f"{mode} upload failed: {mode_upload}")
                mode_spec = {
                    "uploadToken": mode_upload["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": mode,
                    "tableKey": target_table_key,
                    "requestKey": f"{request_prefix}-job",
                }
                if unique_fields:
                    mode_spec["uniqueFields"] = unique_fields
                    mode_spec["conflictRule"] = "overwrite"
                mode_body = json.dumps(mode_spec).encode()
                status, mode_job = raw_request(base_url, "POST", "/api/import-jobs", mode_body, {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(mode_body)),
                })
                assert_true(status == 202, f"{mode} job creation failed: {mode_job}")
                completed = wait_job(
                    base_url,
                    mode_job["job"]["jobKey"],
                    {"succeeded", "failed", "canceled", "preview-stale"},
                )
                assert_true(completed["job"]["status"] == "succeeded", f"{mode} import failed: {completed}")
                wait_postprocess(base_url, mode_job["job"]["jobKey"])
                worker_deadline = time.monotonic() + 5
                database_identity = str(runtime_store.database_path.resolve())
                active_mode_worker = True
                while time.monotonic() < worker_deadline:
                    with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                        active_mode_worker = any(
                            item[0] == database_identity and item[2] == mode_job["job"]["jobKey"]
                            for item in dashboard_server.IMPORT_JOB_SCHEDULED
                        )
                    if not active_mode_worker:
                        break
                    time.sleep(0.01)
                assert_true(not active_mode_worker, f"{mode} worker did not release DuckDB before the next job")
                return completed

            appended = upload_and_run_mode("append", b"key,value\nD,append\n")
            assert_true(appended["importResult"]["importedRows"] == 1, "append must import exactly one row")
            merged = upload_and_run_mode(
                "merge",
                b"key,value\nD,updated\n,empty-pass-through\n",
                unique_fields=["key"],
            )
            assert_true(
                merged["importResult"]["insertedRows"] == 1
                and merged["importResult"]["overwrittenRows"] == 1,
                f"merge result must match preview semantics: {merged['importResult']}",
            )
            assert merged["recoverySnapshot"]["reason"] == "before-import-merge"
            replaced = upload_and_run_mode("replace", b"key,value\nR,replaced\n")
            assert_true(replaced["importResult"]["importedRows"] == 1, "replace must import exactly one row")
            assert_true(bool(replaced.get("recoverySnapshot")), "replace must return its durable recovery snapshot")
            with runtime_store.connect(read_only=True, purpose="regression-four-modes") as verification:
                final_rows = verification.execute(
                    f'SELECT "key", "value" FROM "{target_table_key}" ORDER BY "id"'
                ).fetchall()
            assert_true(
                [tuple(row) for row in final_rows] == [("R", "replaced")],
                f"replace must atomically leave only the replacement rows: {final_rows}",
            )

            stage_started = threading.Event()
            original_stage = import_dashboard_data_module.stage_uploaded_table
            def slow_stage(*args, **kwargs):
                operation = args[-1]
                stage_started.set()
                for _ in range(200):
                    operation.check_canceled()
                    time.sleep(0.005)
                return original_stage(*args, **kwargs)
            import_dashboard_data_module.stage_uploaded_table = slow_stage
            try:
                cancel_content = ("key,value\n" + "\n".join(f"K{i},V{i}" for i in range(500))).encode()
                status, cancel_upload = raw_request(base_url, "POST", "/api/import-uploads", cancel_content, {
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(cancel_content)),
                    "X-BI-Filename": "cancel.csv",
                    "X-BI-Request-Key": "persistent-cancel-upload",
                })
                assert_true(status == 201, f"cancel upload failed: {cancel_upload}")
                cancel_body = json.dumps({
                    "uploadToken": cancel_upload["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": "create",
                    "requestKey": "persistent-cancel-job",
                }).encode()
                status, cancel_job = raw_request(base_url, "POST", "/api/import-jobs", cancel_body, {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(cancel_body)),
                })
                assert_true(status == 202 and stage_started.wait(3), f"cancelable staging did not start: {cancel_job}")
                # The long staging worker itself owns the canonical workspace
                # lifecycle.  Polling must use the dedicated control plane and
                # remain fast while that real writer lock is held.
                poll_started = time.monotonic()
                status, active_job = raw_request(
                    base_url,
                    "GET",
                    f"/api/import-jobs/{cancel_job['job']['jobKey']}",
                )
                poll_duration = time.monotonic() - poll_started
                assert_true(status == 200, f"active import control-plane GET failed: {active_job}")
                assert_true(
                    poll_duration < 0.5,
                    "active import polling must not wait for the workspace write lifecycle",
                )
                cancel_started = time.monotonic()
                original_registry_cancel = dashboard_server.OPERATION_REGISTRY.cancel
                durable_before_interrupt: list[bool] = []

                def verify_durable_cancel_before_interrupt(*args, **kwargs):
                    with dashboard_server.connect_workspace_database(
                        runtime_store.descriptor,
                        read_only=True,
                        purpose="regression-cancel-order",
                        project_root=project_root,
                        close_on_context_exit=True,
                    ) as verification:
                        persisted_job = dashboard_server.get_import_job(
                            verification,
                            cancel_job["job"]["jobKey"],
                            DEFAULT_USER_WORKSPACE_KEY,
                            DEFAULT_WORKSPACE_KEY,
                            ensure_tables=False,
                        )
                    durable_before_interrupt.append(bool(persisted_job.get("cancelRequested")))
                    return original_registry_cancel(*args, **kwargs)

                dashboard_server.OPERATION_REGISTRY.cancel = verify_durable_cancel_before_interrupt
                try:
                    status, canceled = raw_request(
                        base_url,
                        "POST",
                        f"/api/import-jobs/{cancel_job['job']['jobKey']}/cancel",
                        b"{}",
                        {"Content-Type": "application/json", "Content-Length": "2"},
                    )
                finally:
                    dashboard_server.OPERATION_REGISTRY.cancel = original_registry_cancel
                assert_true(status == 200 and canceled["cancelAccepted"], f"cancel was not accepted: {canceled}")
                assert_true(durable_before_interrupt == [True], f"cancel must persist before interrupt: {durable_before_interrupt}")
                cancel_elapsed = time.monotonic() - cancel_started
                persistent_cancel_ms = cancel_elapsed * 1000
                assert_true(cancel_elapsed < 1, "cancel control-plane request must not wait for the workspace lock")
                canceled_done = wait_job(base_url, cancel_job["job"]["jobKey"], {"canceled", "failed", "succeeded"})
                assert_true(canceled_done["job"]["status"] == "canceled", f"cancel did not converge safely: {canceled_done}")
            finally:
                import_dashboard_data_module.stage_uploaded_table = original_stage

            # Crash-window recovery: cancelRequested is already durable, but
            # the process-local operation/worker disappeared before it could
            # persist terminal canceled.  GET must settle the row directly,
            # must not reschedule business work, and must not create staging.
            crash_content = b"key,value\nCRASH,never-commit\n"
            status, crash_upload = raw_request(base_url, "POST", "/api/import-uploads", crash_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(crash_content)),
                "X-BI-Filename": "cancel-crash.csv",
                "X-BI-Request-Key": f"persistent-{storage_engine}-cancel-crash-upload",
            })
            assert_true(status == 201, f"cancel-crash upload failed: {crash_upload}")
            original_schedule = dashboard_server.schedule_persistent_import_job
            dashboard_server.schedule_persistent_import_job = lambda *args, **kwargs: False
            try:
                crash_body = json.dumps({
                    "uploadToken": crash_upload["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": "create",
                    "requestKey": f"persistent-{storage_engine}-cancel-crash-job",
                }).encode()
                status, crash_job = raw_request(base_url, "POST", "/api/import-jobs", crash_body, {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(crash_body)),
                })
            finally:
                dashboard_server.schedule_persistent_import_job = original_schedule
            assert_true(status == 202, f"cancel-crash job creation failed: {crash_job}")
            crash_job_key = str(crash_job["job"]["jobKey"])
            crash_stage_table = str(crash_job["job"]["stagingTable"])
            with runtime_store.connect(purpose="regression-cancel-crash") as crash_connection:
                dashboard_server.update_import_job(
                    crash_connection,
                    crash_job_key,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    message="正在取消导入",
                    cancel_requested=True,
                )
                crash_connection.commit()
            dashboard_server.OPERATION_REGISTRY.clear()
            resumed_schedule_calls: list[str] = []

            def record_restart_schedule(*args, **kwargs):
                resumed_schedule_calls.append(str(args[3]))
                return False

            dashboard_server.schedule_persistent_import_job = record_restart_schedule
            try:
                status, crash_recovered = raw_request(
                    base_url,
                    "GET",
                    f"/api/import-jobs/{crash_job_key}",
                )
            finally:
                dashboard_server.schedule_persistent_import_job = original_schedule
            assert_true(
                status == 200
                and crash_recovered["job"]["status"] == "canceled"
                and crash_recovered["job"]["cancelRequested"] is True,
                f"durable cancel did not converge after restart: {crash_recovered}",
            )
            assert_true(not resumed_schedule_calls, f"restart must not reschedule canceled import: {resumed_schedule_calls}")
            with dashboard_server.connect_workspace_database(
                runtime_store.descriptor,
                read_only=True,
                purpose="regression-cancel-crash-verification",
                project_root=project_root,
                close_on_context_exit=True,
            ) as verification:
                staged_after_crash = dashboard_server.table_exists(verification, crash_stage_table)
                committed_audit = verification.execute(
                    'SELECT COUNT(*) FROM "操作审计" WHERE "作用域幂等键" = ?',
                    (f"persistent-{storage_engine}-cancel-crash-job",),
                ).fetchone()[0]
            assert_true(not staged_after_crash and int(committed_audit) == 0, "crash-recovered cancel must not stage or commit business data")

            race_content = b"key,value\nR,1\n"
            status, race_upload = raw_request(base_url, "POST", "/api/import-uploads", race_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(race_content)),
                "X-BI-Filename": "commit-race.csv",
                "X-BI-Request-Key": "persistent-race-upload",
            })
            assert_true(status == 201, f"commit-race upload failed: {race_upload}")
            race_body = json.dumps({
                "uploadToken": race_upload["upload"]["uploadToken"],
                "execution": "preview",
                "action": "create",
                "requestKey": "persistent-race-job",
            }).encode()
            status, race_created = raw_request(base_url, "POST", "/api/import-jobs", race_body, {
                "Content-Type": "application/json",
                "Content-Length": str(len(race_body)),
            })
            assert_true(status == 202, f"commit-race job creation failed: {race_created}")
            race_preview = wait_job(base_url, race_created["job"]["jobKey"], {"preview-ready", "failed"})
            assert_true(race_preview["job"]["status"] == "preview-ready", f"commit-race preview failed: {race_preview}")
            commit_started = threading.Event()
            release_commit = threading.Event()
            original_audited_mutation = dashboard_server.run_audited_mutation

            def blocked_audited_mutation(*args, **kwargs):
                commit_started.set()
                assert_true(release_commit.wait(3), "commit-race test did not release the write boundary")
                return original_audited_mutation(*args, **kwargs)

            dashboard_server.run_audited_mutation = blocked_audited_mutation
            try:
                race_commit_body = json.dumps({"planDigest": race_preview["job"]["planDigest"]}).encode()
                status, race_commit = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-jobs/{race_preview['job']['jobKey']}/commit",
                    race_commit_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(race_commit_body))},
                )
                assert_true(status == 202 and commit_started.wait(3), f"commit-race write did not start: {race_commit}")
                status, rejected_cancel = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-jobs/{race_preview['job']['jobKey']}/cancel",
                    b"{}",
                    {"Content-Type": "application/json", "Content-Length": "2"},
                )
                assert_true(
                    status == 200 and rejected_cancel["cancelAccepted"] is False,
                    f"cancel must not overwrite a non-cancelable commit: {rejected_cancel}",
                )
            finally:
                release_commit.set()
                dashboard_server.run_audited_mutation = original_audited_mutation
            race_done = wait_job(base_url, race_preview["job"]["jobKey"], {"succeeded", "failed", "canceled"})
            assert_true(race_done["job"]["status"] == "succeeded", f"commit-race job must retain success: {race_done}")
            wait_postprocess(base_url, race_preview["job"]["jobKey"])

            restart_content = b"key,value\nS,1\n"
            status, restart_upload = raw_request(base_url, "POST", "/api/import-uploads", restart_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(restart_content)),
                "X-BI-Filename": "restart.csv",
                "X-BI-Request-Key": "persistent-restart-upload",
            })
            assert_true(status == 201, f"restart upload failed: {restart_upload}")
            original_schedule = dashboard_server.schedule_persistent_import_job
            dashboard_server.schedule_persistent_import_job = lambda *args, **kwargs: False
            try:
                restart_body = json.dumps({
                    "uploadToken": restart_upload["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": "create",
                    "requestKey": "persistent-restart-job",
                }).encode()
                status, restart_job = raw_request(base_url, "POST", "/api/import-jobs", restart_body, {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(restart_body)),
                })
                assert_true(status == 202, f"restart job create failed: {restart_job}")
            finally:
                dashboard_server.schedule_persistent_import_job = original_schedule
            dashboard_server.OPERATION_REGISTRY.clear()
            with runtime_store.connect(purpose="regression-restart") as restart_connection:
                restart_connection.execute(
                    'UPDATE "导入执行任务" SET "运行实例键" = ? WHERE "任务键" = ?',
                    ("old-process", restart_job["job"]["jobKey"]),
                )
                restart_connection.commit()
            status, resumed = raw_request(base_url, "GET", f"/api/import-jobs/{restart_job['job']['jobKey']}")
            assert_true(status == 200, f"restart recovery GET failed: {resumed}")
            restart_done = wait_job(base_url, restart_job["job"]["jobKey"], {"succeeded", "failed"})
            assert_true(restart_done["job"]["status"] == "succeeded", f"interrupted job did not resume: {restart_done}")
            wait_postprocess(base_url, restart_job["job"]["jobKey"])

            schema_base_content = b"schema_key,amount,old_field\nOLD,100,legacy\n"
            status, schema_base_upload = raw_request(base_url, "POST", "/api/import-uploads", schema_base_content, {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(schema_base_content)),
                "X-BI-Filename": "schema-base.csv",
                "X-BI-Request-Key": f"persistent-{storage_engine}-schema-base-upload",
            })
            assert_true(status == 201, f"schema base upload failed: {schema_base_upload}")
            schema_base_body = json.dumps({
                "uploadToken": schema_base_upload["upload"]["uploadToken"],
                "execution": "direct",
                "action": "create",
                "requestKey": f"persistent-{storage_engine}-schema-base-job",
            }).encode()
            status, schema_base_job = raw_request(base_url, "POST", "/api/import-jobs", schema_base_body, {
                "Content-Type": "application/json",
                "Content-Length": str(len(schema_base_body)),
            })
            assert_true(status == 202, f"schema base job failed: {schema_base_job}")
            schema_base_done = wait_job(
                base_url,
                schema_base_job["job"]["jobKey"],
                {"succeeded", "failed"},
            )
            assert_true(schema_base_done["job"]["status"] == "succeeded", f"schema base import failed: {schema_base_done}")
            wait_postprocess(base_url, schema_base_job["job"]["jobKey"])
            schema_target_key = str(schema_base_done["importResult"]["tableKey"])

            original_import_stage = import_dashboard_data_module.stage_uploaded_table
            original_import_revision = import_dashboard_data_module.table_import_revision
            schema_stage_calls: list[str] = []
            schema_revision_calls: list[str] = []

            def tracked_schema_stage(*args, **kwargs):
                schema_stage_calls.append(str(args[1] if len(args) > 1 else kwargs.get("staging_table") or ""))
                return original_import_stage(*args, **kwargs)

            def forbidden_schema_content_revision(_connection, table_key, *args, **kwargs):
                schema_revision_calls.append(str(table_key))
                raise AssertionError("schema-only replace planning must not hash target contents")

            import_dashboard_data_module.stage_uploaded_table = tracked_schema_stage
            import_dashboard_data_module.table_import_revision = forbidden_schema_content_revision
            try:
                schema_replace_content = b"schema_key,amount,new_field\nNEW,200,current\n"
                status, schema_replace_upload = raw_request(
                    base_url,
                    "POST",
                    "/api/import-uploads",
                    schema_replace_content,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(schema_replace_content)),
                        "X-BI-Filename": "schema-replace.csv",
                        "X-BI-Request-Key": f"persistent-{storage_engine}-schema-replace-upload",
                    },
                )
                assert_true(status == 201, f"schema replace upload failed: {schema_replace_upload}")
                schema_replace_body = json.dumps({
                    "uploadToken": schema_replace_upload["upload"]["uploadToken"],
                    "execution": "direct",
                    "action": "replace",
                    "tableKey": schema_target_key,
                    "requestKey": f"persistent-{storage_engine}-schema-replace-job",
                }).encode()
                status, schema_replace_job = raw_request(
                    base_url,
                    "POST",
                    "/api/import-jobs",
                    schema_replace_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(schema_replace_body))},
                )
                assert_true(status == 202, f"schema replace direct job failed: {schema_replace_job}")
                schema_ready = wait_job(
                    base_url,
                    schema_replace_job["job"]["jobKey"],
                    {"preview-ready", "failed", "succeeded"},
                )
                assert_true(schema_ready["job"]["status"] == "preview-ready", f"direct schema mismatch must pause: {schema_ready}")
                schema_change = schema_ready["job"]["preview"]["schemaChange"]
                assert_true(
                    schema_change["kind"] == "replace-schema"
                    and schema_change["confirmationRequired"] is True
                    and schema_change["targetTableKey"] == schema_target_key
                    and schema_change["addedFields"] == ["new_field"]
                    and schema_change["removedFields"] == ["old_field"]
                    and schema_change["retainedFields"] == ["schema_key", "amount"],
                    f"schema change report drifted: {schema_change}",
                )
                assert_true(
                    len(schema_stage_calls) == 1 and schema_revision_calls == [],
                    f"schema preview must use one staging parse and no content hash: {schema_stage_calls}, {schema_revision_calls}",
                )
                with runtime_store.connect(read_only=True, purpose="regression-schema-before-confirm") as schema_readback:
                    before_schema = [str(row[1]) for row in schema_readback.execute(
                        f"PRAGMA table_info({quote_identifier(schema_target_key)})"
                    ).fetchall()]
                    before_values = schema_readback.execute(
                        f'SELECT "schema_key", "old_field" FROM {quote_identifier(schema_target_key)}'
                    ).fetchall()
                assert_true(
                    before_schema == ["id", "schema_key", "amount", "old_field"] and [tuple(row) for row in before_values] == [("OLD", "legacy")],
                    f"schema mismatch changed target before confirmation: {before_schema}, {before_values}",
                )

                unconfirmed_body = json.dumps({"planDigest": schema_ready["job"]["planDigest"]}).encode()
                status, unconfirmed = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-jobs/{schema_ready['job']['jobKey']}/commit",
                    unconfirmed_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(unconfirmed_body))},
                )
                assert_true(
                    status == 409
                    and unconfirmed.get("code") == "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"
                    and unconfirmed.get("schemaChange", {}).get("removedFields") == ["old_field"],
                    f"unconfirmed schema replace did not return actionable 409: {unconfirmed}",
                )
                unconfirmed_readback = wait_job(base_url, schema_ready["job"]["jobKey"], {"preview-ready"})
                assert_true(unconfirmed_readback["job"]["status"] == "preview-ready", f"409 changed paused job: {unconfirmed_readback}")

                confirmed_body = json.dumps({
                    "planDigest": schema_ready["job"]["planDigest"],
                    "confirmReplaceSchema": True,
                }).encode()
                status, accepted_schema_commit = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-jobs/{schema_ready['job']['jobKey']}/commit",
                    confirmed_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(confirmed_body))},
                )
                assert_true(status == 202, f"confirmed schema replace was not accepted: {accepted_schema_commit}")
                schema_done = wait_job(
                    base_url,
                    schema_ready["job"]["jobKey"],
                    {"succeeded", "failed", "preview-stale"},
                )
                assert_true(schema_done["job"]["status"] == "succeeded", f"confirmed schema replace failed: {schema_done}")
                schema_done = wait_postprocess(base_url, schema_ready["job"]["jobKey"])
                assert_true(
                    (schema_done["job"].get("result") or {}).get("postprocess", {}).get("status") == "completed",
                    f"schema replace postprocess must upsert retained automatic metrics without duplicate keys: {schema_done}",
                )
                confirmation = (schema_done["job"].get("result") or {}).get("schemaConfirmation") or {}
                assert_true(
                    confirmation.get("confirmed") is True
                    and confirmation.get("planDigest") == schema_ready["job"]["planDigest"],
                    f"schema confirmation was not durably bound to the plan: {confirmation}",
                )
                assert_true(
                    len(schema_stage_calls) == 1 and schema_revision_calls == [],
                    f"confirmed schema replace reparsed or content-hashed: {schema_stage_calls}, {schema_revision_calls}",
                )
                assert_true(
                    schema_done.get("recoverySnapshot", {}).get("status") == "ready",
                    f"confirmed schema replace lacks recovery point: {schema_done}",
                )
                with runtime_store.connect(read_only=True, purpose="regression-schema-after-confirm") as schema_readback:
                    after_schema = [str(row[1]) for row in schema_readback.execute(
                        f"PRAGMA table_info({quote_identifier(schema_target_key)})"
                    ).fetchall()]
                    after_values = schema_readback.execute(
                        f'SELECT "schema_key", "new_field" FROM {quote_identifier(schema_target_key)}'
                    ).fetchall()
                    audit_row = schema_readback.execute(
                        'SELECT "详情JSON" FROM "操作审计" WHERE "请求幂等键" = ?',
                        (f"persistent-{storage_engine}-schema-replace-job",),
                    ).fetchone()
                audit_details = json.loads(str(audit_row[0])) if audit_row else {}
                assert_true(
                    after_schema == ["id", "schema_key", "amount", "new_field"] and [tuple(row) for row in after_values] == [("NEW", "current")],
                    f"confirmed schema replace did not rebuild the target: {after_schema}, {after_values}",
                )
                assert_true(
                    audit_details.get("schemaChange", {}).get("confirmation") is True
                    and audit_details.get("schemaChange", {}).get("addedFields") == ["new_field"]
                    and audit_details.get("schemaChange", {}).get("removedFields") == ["old_field"],
                    f"schema-changing replace audit is incomplete: {audit_details}",
                )
                terminal_replay_body = json.dumps({"planDigest": schema_ready["job"]["planDigest"]}).encode()
                status, terminal_schema_replay = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-jobs/{schema_ready['job']['jobKey']}/commit",
                    terminal_replay_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(terminal_replay_body))},
                )
                assert_true(
                    status == 202 and terminal_schema_replay["job"]["status"] == "succeeded",
                    f"terminal schema commit replay was not idempotent: {terminal_schema_replay}",
                )
            finally:
                import_dashboard_data_module.stage_uploaded_table = original_import_stage
                import_dashboard_data_module.table_import_revision = original_import_revision

            connector_schema_path = (
                project_root / "workspaces" / CONNECTOR_FILE_ROOT_NAME
                / DEFAULT_USER_WORKSPACE_KEY / DEFAULT_WORKSPACE_KEY / "connector-schema-replace.csv"
            )
            connector_schema_path.parent.mkdir(parents=True, exist_ok=True)
            connector_schema_path.write_text("schema_key,connector_field\nCONNECTOR,blocked\n", encoding="utf-8")
            connector_key = f"connector-{storage_engine}-schema-replace"
            connector_save_body = json.dumps({
                "connectorKey": connector_key,
                "name": "字段变化连接器门禁",
                "type": "file",
                "status": "active",
                "config": {
                    "filePath": str(connector_schema_path),
                    "importMode": "replace",
                    "targetTableKey": schema_target_key,
                },
                "schedule": {},
                "requestKey": f"persistent-{storage_engine}-connector-schema-save",
            }, ensure_ascii=False).encode()
            status, connector_saved = raw_request(base_url, "POST", "/api/connectors", connector_save_body, {
                "Content-Type": "application/json",
                "Content-Length": str(len(connector_save_body)),
            })
            assert_true(status == 200, f"schema mismatch connector save failed: {connector_saved}")
            snapshot_calls: list[str] = []
            original_automatic_snapshot = dashboard_server.DashboardHandler.automatic_workspace_snapshot

            def tracked_automatic_snapshot(self, *args, **kwargs):
                snapshot_calls.append(str(kwargs.get("reason") or ""))
                return original_automatic_snapshot(self, *args, **kwargs)

            dashboard_server.DashboardHandler.automatic_workspace_snapshot = tracked_automatic_snapshot
            try:
                connector_sync_body = json.dumps({
                    "requestKey": f"persistent-{storage_engine}-connector-schema-sync",
                }).encode()
                status, connector_schema_blocked = raw_request(
                    base_url,
                    "POST",
                    f"/api/connectors/{connector_key}/sync",
                    connector_sync_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(connector_sync_body))},
                )
            finally:
                dashboard_server.DashboardHandler.automatic_workspace_snapshot = original_automatic_snapshot
            assert_true(
                status == 409
                and connector_schema_blocked.get("code") == "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"
                and connector_schema_blocked.get("schemaChange", {}).get("addedFields") == ["connector_field"]
                and connector_schema_blocked.get("schemaChange", {}).get("removedFields") == ["amount", "new_field"],
                f"connector schema mismatch must return actionable 409: {connector_schema_blocked}",
            )
            assert_true(snapshot_calls == [], f"connector schema mismatch created a snapshot before confirmation: {snapshot_calls}")
            connector_paused = wait_job(base_url, connector_schema_blocked["jobKey"], {"preview-ready"})
            assert_true(
                connector_paused["job"]["status"] == "preview-ready",
                f"connector schema mismatch did not remain safely paused: {connector_paused}",
            )

            # The first-workspace multi-file UI deliberately composes the
            # existing durable import protocol instead of adding a second
            # parser or a bespoke batch write endpoint.  Inspect every upload
            # once, group by the complete order-insensitive header set, create
            # the first file in each group, then append the remaining files.
            # An overlapping row is intentional: batch append must not infer a
            # unique key or silently deduplicate it.
            batch_sources = (
                ("batch-january.csv", b"account,amount\nA,10\nDUP,99\n", "旗舰店/资金账单/batch-january.csv"),
                ("batch-february.csv", b"amount,account\n99,DUP\n20,B\n", "旗舰店/资金账单/batch-february.csv"),
                ("batch-inventory.csv", b"sku,stock,warehouse\nSKU-1,3,NORTH\nSKU-2,5,SOUTH\n", "旗舰店/库存/batch-inventory.csv"),
            ) + tuple(
                (
                    f"batch-extra-{extra_index:02d}.csv",
                    f"account,amount\nEXTRA-{extra_index:02d},{extra_index}\n".encode(),
                    f"旗舰店/资金账单/batch-extra-{extra_index:02d}.csv",
                )
                for extra_index in range(1, 21)
            )
            folder_note = b"selected folder copy keeps non-import files too\n"
            concurrent_folder_files = (
                ("旗舰店/并发校验/a.txt", b"manifest-a"),
                ("旗舰店/并发校验/b.txt", b"manifest-b"),
            )
            folder_copy_body = json.dumps({
                "rootName": "旗舰店",
                "expectedFiles": len(batch_sources) + 1 + len(concurrent_folder_files),
                "expectedBytes": (
                    sum(len(content) for _, content, _ in batch_sources)
                    + len(folder_note)
                    + sum(len(content) for _, content in concurrent_folder_files)
                ),
                "requestKey": f"persistent-{storage_engine}-folder-copy",
            }, ensure_ascii=False).encode()
            with patch("import_job_runtime._write_folder_copy_manifest", side_effect=OSError("synthetic initial manifest fault")):
                status, folder_copy_create_error = raw_request(
                    base_url,
                    "POST",
                    "/api/import-folder-copies",
                    folder_copy_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(folder_copy_body))},
                )
            assert_true(
                status == 500 and "synthetic initial manifest fault" in folder_copy_create_error.get("error", ""),
                f"initial manifest fault was not reported: {folder_copy_create_error}",
            )
            status, folder_copy_created = raw_request(
                base_url,
                "POST",
                "/api/import-folder-copies",
                folder_copy_body,
                {"Content-Type": "application/json", "Content-Length": str(len(folder_copy_body))},
            )
            assert_true(status == 201, f"folder copy session creation failed: {folder_copy_created}")
            folder_copy_key = folder_copy_created["folderCopy"]["copyKey"]
            status, folder_copy_replay = raw_request(
                base_url,
                "POST",
                "/api/import-folder-copies",
                folder_copy_body,
                {"Content-Type": "application/json", "Content-Length": str(len(folder_copy_body))},
            )
            assert_true(
                status == 201 and folder_copy_replay["folderCopy"]["copyKey"] == folder_copy_key,
                f"folder copy create replay drifted: {folder_copy_replay}",
            )
            quota_reservation_bytes = 5 * 1024 * 1024 * 1024
            quota_copy_bodies = [
                json.dumps({
                    "rootName": f"配额预留{suffix}",
                    "expectedFiles": 1,
                    "expectedBytes": quota_reservation_bytes,
                    "requestKey": f"persistent-{storage_engine}-folder-quota-{suffix}",
                }, ensure_ascii=False).encode()
                for suffix in ("A", "B", "过期")
            ]
            status, quota_first = raw_request(
                base_url,
                "POST",
                "/api/import-folder-copies",
                quota_copy_bodies[0],
                {"Content-Type": "application/json", "Content-Length": str(len(quota_copy_bodies[0]))},
            )
            assert_true(status == 201, f"folder copy quota reservation failed: {quota_first}")
            quota_received = b"partial quota payload"
            quota_key = quota_first["folderCopy"]["copyKey"]
            status, partial_copy = raw_request(
                base_url, "POST", f"/api/import-folder-copies/{quota_key}/files", quota_received,
                {
                    "Content-Type": "application/octet-stream",
                    "X-BI-Relative-Path": quote("配额预留A/计数.txt", safe=""),
                },
            )
            assert status == 200 and partial_copy["folderCopy"]["copiedBytes"] == len(quota_received), partial_copy
            partial_receipt = partial_copy["folderCopy"]
            main_receipt = folder_copy_created["folderCopy"]
            used = sum(
                receipt["expectedBytes"] + (project_root / receipt["manifestPath"]).stat().st_size
                for receipt in (partial_receipt, main_receipt)
            )
            payload_directory = (project_root / partial_receipt["projectPath"]).parent
            original_iterdir = Path.iterdir
            payload_walks = 0

            def count_payload_walks(directory):
                nonlocal payload_walks
                if directory == payload_directory:
                    payload_walks += 1
                return original_iterdir(directory)

            edge_copy = {"rootName": "配额临界", "expectedFiles": 1, "expectedBytes": 1,
                         "requestKey": f"persistent-{storage_engine}-folder-quota-edge"}
            with patch.object(Path, "iterdir", count_payload_walks):
                with patch.object(dashboard_server, "IMPORT_USER_QUOTA_BYTES", used):
                    status, over_limit = request_json_error(base_url, "/api/import-folder-copies", edge_copy, 10)
                    assert status == 413 and over_limit["code"] == "IMPORT_UPLOAD_QUOTA_EXCEEDED", over_limit
                    assert (over_limit["userBytes"], over_limit["incomingBytes"], over_limit["quotaBytes"]) == (used, 1, used)
                with patch.object(dashboard_server, "IMPORT_USER_QUOTA_BYTES", used + 1):
                    status, at_limit = request_json_error(base_url, "/api/import-folder-copies", edge_copy, 10)
                    assert status == 201, at_limit
            quota_edge_key = at_limit["folderCopy"]["copyKey"]
            status, _ = request_json_error(
                base_url, f"/api/import-folder-copies/{quota_edge_key}/cancel",
                {"requestKey": f"persistent-{storage_engine}-folder-quota-edge-cancel"}, 10,
            )
            assert status == 200
            assert payload_walks == 2, "Each quota check must enumerate the canonical payload directory once"
            status, quota_second_rejected = raw_request(
                base_url,
                "POST",
                "/api/import-folder-copies",
                quota_copy_bodies[1],
                {"Content-Type": "application/json", "Content-Length": str(len(quota_copy_bodies[1]))},
            )
            assert_true(
                status == 413 and quota_second_rejected.get("code") == "IMPORT_UPLOAD_QUOTA_EXCEEDED",
                f"folder copy quota did not reserve pending expected bytes: {quota_second_rejected}",
            )
            quota_cancel_body = json.dumps({
                "requestKey": f"persistent-{storage_engine}-folder-quota-cancel-A",
            }).encode()
            quota_first_key = quota_first["folderCopy"]["copyKey"]
            status, quota_canceled = raw_request(
                base_url,
                "POST",
                f"/api/import-folder-copies/{quota_first_key}/cancel",
                quota_cancel_body,
                {"Content-Type": "application/json", "Content-Length": str(len(quota_cancel_body))},
            )
            assert_true(
                status == 200
                and quota_canceled.get("folderCopy", {}).get("status") == "canceled"
                and quota_canceled.get("folderCopy", {}).get("deleted") is True,
                f"folder copy cancellation did not release reservation: {quota_canceled}",
            )
            status, quota_cancel_replay = raw_request(
                base_url,
                "POST",
                f"/api/import-folder-copies/{quota_first_key}/cancel",
                quota_cancel_body,
                {"Content-Type": "application/json", "Content-Length": str(len(quota_cancel_body))},
            )
            assert_true(
                status == 200
                and quota_cancel_replay.get("folderCopy", {}).get("status") == "canceled"
                and quota_cancel_replay.get("folderCopy", {}).get("deleted") is False,
                f"folder copy cancellation replay drifted: {quota_cancel_replay}",
            )
            status, quota_expiring = raw_request(
                base_url,
                "POST",
                "/api/import-folder-copies",
                quota_copy_bodies[2],
                {"Content-Type": "application/json", "Content-Length": str(len(quota_copy_bodies[2]))},
            )
            assert_true(status == 201, f"expiring folder copy reservation failed: {quota_expiring}")
            expired_manifest = (project_root / quota_expiring["folderCopy"]["manifestPath"]).resolve(strict=True)
            assert project_root.resolve() in expired_manifest.parents
            manifest = json.loads(expired_manifest.read_text(encoding="utf-8"))
            manifest["expiresAt"] = "2000-01-01T00:00:00+09:00"
            expired_manifest.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            status, quota_second_created = raw_request(
                base_url,
                "POST",
                "/api/import-folder-copies",
                quota_copy_bodies[1],
                {"Content-Type": "application/json", "Content-Length": str(len(quota_copy_bodies[1]))},
            )
            assert_true(status == 201, f"released folder copy reservation remained charged: {quota_second_created}")
            assert not expired_manifest.exists(), "Expired folder copy must release its reservation before creating another"
            quota_second_key = quota_second_created["folderCopy"]["copyKey"]
            quota_second_cancel_body = json.dumps({
                "requestKey": f"persistent-{storage_engine}-folder-quota-cancel-B",
            }).encode()
            status, quota_second_canceled = raw_request(
                base_url,
                "POST",
                f"/api/import-folder-copies/{quota_second_key}/cancel",
                quota_second_cancel_body,
                {"Content-Type": "application/json", "Content-Length": str(len(quota_second_cancel_body))},
            )
            assert_true(status == 200, f"second folder reservation cleanup failed: {quota_second_canceled}")
            batch_previews: list[dict] = []
            for batch_index, (batch_filename, batch_content, batch_relative_path) in enumerate(batch_sources):
                status, batch_upload = raw_request(
                    base_url,
                    "POST",
                    "/api/import-uploads",
                    batch_content,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(batch_content)),
                        "X-BI-Filename": batch_filename,
                        "X-BI-Request-Key": f"persistent-{storage_engine}-batch-upload-{batch_index}",
                    },
                )
                assert_true(status == 201, f"batch upload failed for {batch_filename}: {batch_upload}")
                folder_copy_upload_body = json.dumps({
                    "uploadToken": batch_upload["upload"]["uploadToken"],
                    "relativePath": batch_relative_path,
                }, ensure_ascii=False).encode()
                status, folder_copy_progress = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-folder-copies/{folder_copy_key}/from-upload",
                    folder_copy_upload_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(folder_copy_upload_body))},
                )
                assert_true(
                    status == 200 and folder_copy_progress["folderCopy"]["copiedFiles"] == batch_index + 1,
                    f"folder copy did not reuse import upload {batch_filename}: {folder_copy_progress}",
                )
                batch_preview_body = json.dumps({
                    "uploadToken": batch_upload["upload"]["uploadToken"],
                    "execution": "preview",
                    "action": "create",
                    "requestKey": f"persistent-{storage_engine}-batch-inspect-{batch_index}",
                }).encode()
                status, batch_created = raw_request(
                    base_url,
                    "POST",
                    "/api/import-jobs",
                    batch_preview_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(batch_preview_body))},
                )
                assert_true(status == 202, f"batch inspection job failed for {batch_filename}: {batch_created}")
                batch_ready = wait_job(
                    base_url,
                    batch_created["job"]["jobKey"],
                    {"preview-ready", "failed"},
                )
                assert_true(batch_ready["job"]["status"] == "preview-ready", f"batch inspection failed: {batch_ready}")
                batch_preview = batch_ready.get("preview") or batch_ready["job"].get("preview") or {}
                batch_headers = [str(header) for header in batch_preview.get("headers") or []]
                assert_true(batch_headers, f"batch inspection returned no headers: {batch_ready}")
                batch_previews.append({
                    "index": batch_index,
                    "filename": batch_filename,
                    "relativePath": batch_relative_path,
                    "uploadToken": batch_upload["upload"]["uploadToken"],
                    "jobKey": batch_ready["job"]["jobKey"],
                    "planDigest": batch_ready["job"]["planDigest"],
                    "stagingTable": batch_ready["job"].get("stagingTable"),
                    "headers": batch_headers,
                })

            def upload_concurrent_folder_file(item: tuple[str, bytes]):
                relative_path, content = item
                return raw_request(
                    base_url,
                    "POST",
                    f"/api/import-folder-copies/{folder_copy_key}/files",
                    content,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(content)),
                        "X-BI-Relative-Path": quote(relative_path, safe=""),
                    },
                )

            with ThreadPoolExecutor(max_workers=2) as executor:
                concurrent_copy_results = list(executor.map(
                    upload_concurrent_folder_file,
                    concurrent_folder_files,
                ))
            assert_true(
                all(status == 200 for status, _ in concurrent_copy_results)
                and max(
                    response.get("folderCopy", {}).get("copiedFiles", 0)
                    for _, response in concurrent_copy_results
                ) == len(batch_sources) + len(concurrent_folder_files),
                f"concurrent folder copy manifest lost an entry: {concurrent_copy_results}",
            )

            with runtime_store.connect(read_only=True, purpose="regression-import-control-indexes") as index_connection:
                import_control_indexes = {
                    str(row[0])
                    for row in index_connection.execute(
                        "SELECT index_name FROM duckdb_indexes() "
                        "WHERE index_name LIKE 'idx_abcd_import_%'"
                    ).fetchall()
                }
                assert_true(
                    "idx_abcd_import_upload_scope" not in import_control_indexes
                    and "idx_abcd_import_job_scope" not in import_control_indexes
                    and "idx_abcd_import_upload_request" not in import_control_indexes,
                    f"DuckDB retained redundant import control indexes: {import_control_indexes}",
                )

            traversal_relative_path = quote("旗舰店/../outside.txt", safe="")
            status, traversal_rejected = raw_request(
                base_url,
                "POST",
                f"/api/import-folder-copies/{folder_copy_key}/files",
                b"x",
                {
                    "Content-Type": "application/octet-stream",
                    "Content-Length": "1",
                    "X-BI-Relative-Path": traversal_relative_path,
                },
            )
            assert_true(
                status == 400 and not (project_root / "outside.txt").exists(),
                f"folder copy traversal was not rejected: {traversal_rejected}",
            )
            note_relative_path = "旗舰店/导入说明.txt"

            def upload_folder_note() -> tuple[int, dict]:
                return raw_request(
                    base_url,
                    "POST",
                    f"/api/import-folder-copies/{folder_copy_key}/files",
                    folder_note,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(folder_note)),
                        "X-BI-Relative-Path": quote(note_relative_path, safe=""),
                    },
                )

            note_target = project_root / folder_copy_created["folderCopy"]["projectPath"] / "导入说明.txt"
            with patch("import_job_runtime._write_folder_copy_manifest", side_effect=OSError("synthetic manifest fault")):
                status, folder_copy_note = upload_folder_note()
            assert_true(status == 500 and "synthetic manifest fault" in folder_copy_note.get("error", ""), folder_copy_note)
            assert_true(not note_target.exists(), "a failed manifest write must leave the folder copy retryable")

            unlisted_content = b"unlisted fixture content"
            note_target.write_bytes(unlisted_content)
            status, folder_copy_note = upload_folder_note()
            assert_true(status == 409, f"folder copy should reject an unlisted file: {folder_copy_note}")
            assert_true(note_target.is_file() and note_target.read_bytes() == unlisted_content,
                        "a conflict must preserve a file the current upload never published")
            note_target.unlink()

            status, folder_copy_note = upload_folder_note()
            assert_true(status == 200, f"folder copy non-import file failed: {folder_copy_note}")
            complete_copy_body = b"{}"
            status, folder_copy_completed = raw_request(
                base_url,
                "POST",
                f"/api/import-folder-copies/{folder_copy_key}/complete",
                complete_copy_body,
                {"Content-Type": "application/json", "Content-Length": str(len(complete_copy_body))},
            )
            folder_copy_receipt = folder_copy_completed.get("folderCopy", {})
            assert_true(
                status == 200
                and folder_copy_receipt.get("status") == "ready"
                and folder_copy_receipt.get("copiedFiles") == len(batch_sources) + 1 + len(concurrent_folder_files),
                f"folder copy did not finalize: {folder_copy_completed}",
            )
            copied_root = project_root / str(folder_copy_receipt["projectPath"])
            assert_true(
                (copied_root / "资金账单" / "batch-january.csv").read_bytes() == batch_sources[0][1]
                and (copied_root / "库存" / "batch-inventory.csv").read_bytes() == batch_sources[2][1]
                and (copied_root / "导入说明.txt").read_bytes() == folder_note,
                f"folder copy did not preserve its selected hierarchy: {copied_root}",
            )
            assert_true(
                all(
                    (copied_root / Path(*Path(relative_path).parts[1:])).read_bytes() == content
                    for relative_path, content in concurrent_folder_files
                ),
                f"concurrent folder copy files were not both durable: {copied_root}",
            )

            batch_groups: dict[tuple[str, ...], list[dict]] = {}
            for batch_preview in batch_previews:
                batch_signature = tuple(sorted(header.strip() for header in batch_preview["headers"]))
                batch_groups.setdefault(batch_signature, []).append(batch_preview)
            assert_true(
                sorted(len(items) for items in batch_groups.values()) == [1, 22],
                f"batch headers were not grouped into one shared and one distinct source: {batch_groups}",
            )

            batch_results: dict[tuple[str, ...], dict] = {}
            for batch_group_index, (batch_signature, batch_items) in enumerate(batch_groups.items()):
                first_batch_item = batch_items[0]
                batch_commit_body = json.dumps({
                    "planDigest": first_batch_item["planDigest"],
                    "requestKey": f"persistent-{storage_engine}-batch-create-{batch_group_index}",
                }).encode()
                status, batch_committed = raw_request(
                    base_url,
                    "POST",
                    f"/api/import-jobs/{first_batch_item['jobKey']}/commit",
                    batch_commit_body,
                    {"Content-Type": "application/json", "Content-Length": str(len(batch_commit_body))},
                )
                assert_true(status == 202, f"batch group create was not accepted: {batch_committed}")
                batch_created_done = wait_job(
                    base_url,
                    first_batch_item["jobKey"],
                    {"succeeded", "failed", "preview-stale"},
                )
                assert_true(batch_created_done["job"]["status"] == "succeeded", f"batch group create failed: {batch_created_done}")
                batch_table_key = str(batch_created_done["importResult"]["tableKey"])
                batch_results[batch_signature] = {
                    "tableKey": batch_table_key,
                    "importedRows": int(batch_created_done["importResult"]["importedRows"]),
                }

                for sibling in batch_items[1:]:
                    batch_append_body = json.dumps({
                        "uploadToken": sibling["uploadToken"],
                        "execution": "direct",
                        "action": "append",
                        "tableKey": batch_table_key,
                        "requestKey": f"persistent-{storage_engine}-batch-append-{sibling['index']}",
                    }).encode()
                    status, batch_append_created = raw_request(
                        base_url,
                        "POST",
                        "/api/import-jobs",
                        batch_append_body,
                        {"Content-Type": "application/json", "Content-Length": str(len(batch_append_body))},
                    )
                    assert_true(status == 202, f"batch append was not accepted: {batch_append_created}")
                    batch_append_done = wait_job(
                        base_url,
                        batch_append_created["job"]["jobKey"],
                        {"succeeded", "failed", "preview-stale"},
                    )
                    assert_true(batch_append_done["job"]["status"] == "succeeded", f"batch append failed: {batch_append_done}")
                    assert_true(
                        batch_append_done["job"].get("stagingTable") == sibling["stagingTable"],
                        f"batch append did not reuse the inspected staging table: {batch_append_done['job']}, {sibling}",
                    )
                    batch_results[batch_signature]["importedRows"] += int(batch_append_done["importResult"]["importedRows"])

                    cleanup_body = b"{}"
                    status, batch_cleanup = raw_request(
                        base_url,
                        "POST",
                        f"/api/import-jobs/{sibling['jobKey']}/cancel",
                        cleanup_body,
                        {
                            "Content-Type": "application/json",
                            "Content-Length": str(len(cleanup_body)),
                            "Operation-Key": f"persistent-{storage_engine}-batch-cleanup-{sibling['index']}",
                        },
                    )
                    assert_true(status == 200, f"redundant batch preview cleanup failed: {batch_cleanup}")

            finance_signature = tuple(sorted(("account", "amount")))
            inventory_signature = tuple(sorted(("sku", "stock", "warehouse")))
            assert_true(
                set(batch_results) == {finance_signature, inventory_signature}
                and batch_results[finance_signature]["importedRows"] == 24
                and batch_results[inventory_signature]["importedRows"] == 2,
                f"batch import receipts did not preserve the two header groups: {batch_results}",
            )
            with runtime_store.connect(read_only=True, purpose="regression-batch-import") as batch_readback:
                finance_table = quote_identifier(batch_results[finance_signature]["tableKey"])
                inventory_table = quote_identifier(batch_results[inventory_signature]["tableKey"])
                finance_rows = [tuple(row) for row in batch_readback.execute(
                    f'SELECT "account", "amount" FROM {finance_table} ORDER BY "account", "amount"'
                ).fetchall()]
                inventory_rows = [tuple(row) for row in batch_readback.execute(
                    f'SELECT "sku", "stock", "warehouse" FROM {inventory_table} ORDER BY "sku"'
                ).fetchall()]
            assert_true(
                finance_rows == sorted(
                    [("A", "10"), ("B", "20"), ("DUP", "99"), ("DUP", "99")]
                    + [(f"EXTRA-{extra_index:02d}", str(extra_index)) for extra_index in range(1, 21)]
                ),
                f"batch append must retain overlaps instead of deduplicating: {finance_rows}",
            )
            assert_true(
                inventory_rows == [("SKU-1", "3", "NORTH"), ("SKU-2", "5", "SOUTH")],
                f"distinct batch headers did not create an independent data source: {inventory_rows}",
            )
            completed_copy_replay_body = json.dumps({
                "uploadToken": batch_previews[0]["uploadToken"],
                "relativePath": batch_previews[0]["relativePath"],
            }, ensure_ascii=False).encode()
            status, completed_copy_replay = raw_request(
                base_url,
                "POST",
                f"/api/import-folder-copies/{folder_copy_key}/from-upload",
                completed_copy_replay_body,
                {"Content-Type": "application/json", "Content-Length": str(len(completed_copy_replay_body))},
            )
            assert_true(
                status == 200 and completed_copy_replay.get("folderCopy", {}).get("status") == "ready",
                f"completed folder copy could not replay after its import upload was consumed: {completed_copy_replay}",
            )

            # A destructive source delete must close its lookup connection
            # before creating the DuckDB recovery point.  Keeping that handle
            # open is a deterministic WinError 32 on Windows, not a transient
            # reader handoff.  The same request key must then replay without a
            # second delete or a different recovery point.
            source_delete_table_key = batch_results[inventory_signature]["tableKey"]
            source_delete_body = json.dumps({
                "action": "delete",
                "requestKey": f"persistent-{storage_engine}-source-delete",
            }).encode()
            status, source_deleted = raw_request(
                base_url,
                "POST",
                f"/api/navigation/{source_delete_table_key}",
                source_delete_body,
                {"Content-Type": "application/json", "Content-Length": str(len(source_delete_body))},
            )
            assert_true(status == 200, f"source delete with recovery point failed: {source_deleted}")
            assert_true(
                source_deleted.get("recoverySnapshot", {}).get("status") == "ready"
                and source_deleted.get("navigationAction") == "delete"
                and source_deleted.get("committed") is True,
                f"source delete did not return a committed recovery receipt: {source_deleted}",
            )
            status, source_delete_replay = raw_request(
                base_url,
                "POST",
                f"/api/navigation/{source_delete_table_key}",
                source_delete_body,
                {"Content-Type": "application/json", "Content-Length": str(len(source_delete_body))},
            )
            assert_true(
                status == 200
                and source_delete_replay.get("audit", {}).get("replayed") is True
                and source_delete_replay.get("recoverySnapshot", {}).get("snapshotKey")
                == source_deleted.get("recoverySnapshot", {}).get("snapshotKey"),
                f"source delete replay changed its committed recovery receipt: {source_delete_replay}",
            )
            verification_deadline = time.monotonic() + 2
            while True:
                try:
                    with runtime_store.connect(read_only=True, purpose="regression-source-delete") as verification:
                        source_still_exists = (
                            source_delete_table_key in runtime_store.query_engine().table_names(verification)
                        )
                        identity = verification.execute(
                            'SELECT "操作者", "角色", "来源" FROM "导入执行任务" WHERE "任务键" = ?',
                            (created["job"]["jobKey"],),
                        ).fetchone()
                        audit = verification.execute(
                            'SELECT "操作者", "角色", "来源" FROM "操作审计" WHERE "请求幂等键" = ?',
                            ("persistent-preview-1",),
                        ).fetchone()
                    break
                except Exception as error:
                    if (
                        "Cannot open file" not in str(error)
                        or time.monotonic() >= verification_deadline
                    ):
                        raise
                    time.sleep(0.02)
            assert_true(not source_still_exists, "source delete left the physical table behind")
            assert_true(tuple(identity) == tuple(audit) == ("local-owner", "owner", "frontend"), "restart-safe audit identity must remain exact")
            idle_deadline = time.monotonic() + 5
            database_identity = str(runtime_store.database_path.resolve())
            while time.monotonic() < idle_deadline:
                with dashboard_server.IMPORT_JOB_SCHEDULE_LOCK:
                    active_imports = [
                        item for item in dashboard_server.IMPORT_JOB_SCHEDULED
                        if item[0] == database_identity
                    ]
                if not active_imports:
                    break
                time.sleep(0.03)
            assert_true(not active_imports, f"persistent import workers did not release the database: {active_imports}")
    return persistent_cancel_ms


def test_server_integration_contract() -> None:
    server_text = (ROOT / "dashboard_server.py").read_text(encoding="utf-8")
    import_runtime_text = (ROOT / "import_job_runtime.py").read_text(encoding="utf-8")
    export_text = (ROOT / "export_dashboard_data.py").read_text(encoding="utf-8")
    import_get_branch = server_text.index('if route.startswith("/api/import-jobs/"):', server_text.index("def do_GET"))
    generic_get_lifecycle = server_text.index("if workspace_get_requires_write_lifecycle(route):", import_get_branch)
    assert_true(
        import_get_branch < generic_get_lifecycle,
        "import GET must use its dedicated lock-free control-plane branch",
    )
    assert_true(
        not __import__("dashboard_server").workspace_get_requires_write_lifecycle("/api/import-jobs/job-1"),
        "active import polling must not be classified as a workspace-mutating GET",
    )
    serialized_lifecycle = server_text[
        server_text.index("def serialized_workspace_web_agent_lifecycle"):
        server_text.index("class WebAgentWorkspaceScheduler")
    ]
    assert_true(
        serialized_lifecycle.index("with web_agent_workspace_operation_lifecycle(")
        < serialized_lifecycle.index("with web_agent_lifecycle_stack("),
        "terminal refresh lock order must be workspace operation then WebAgent locks",
    )
    terminal_get = server_text[
        server_text.index("def send_persistent_import_job"):
        server_text.index("def commit_persistent_import_job")
    ]
    assert_true(
        "with serialized_workspace_web_agent_lifecycle(" in terminal_get
        and terminal_get.index("job = read_scoped_job(connection)", terminal_get.index("with serialized_workspace_web_agent_lifecycle("))
        < terminal_get.index('response["dashboardData"] = build_payload(connection)'),
        "successful import GET must re-read the scoped job before terminal payload refresh",
    )
    owned_worker = server_text[
        server_text.index("def _run_persistent_import_job("):
        server_text.index("def schedule_persistent_import_job(")
    ]
    assert_true(
        "with import_workspace_owner_lock(" in owned_worker
        and "_run_persistent_import_job_owned(" in owned_worker
        and "with workspace_operation_lifecycle(ROOT, user_workspace_key, workspace_key):" in owned_worker,
        "persistent imports must have a per-workspace single-writer owner queue",
    )
    cancel_handler = server_text[
        server_text.index("def cancel_persistent_import_job"):
        server_text.index("def request_actor", server_text.index("def cancel_persistent_import_job"))
    ]
    cancel_writer = import_runtime_text[
        import_runtime_text.index("def record_import_job_cancel_request("):
        import_runtime_text.index("def calculate_plan_digest(")
    ]
    assert_true(
        cancel_handler.index("record_import_job_cancel_request(")
        < cancel_handler.index("connection.commit()")
        < cancel_handler.index("OPERATION_REGISTRY.cancel(")
        and "cancel_requested=True" in cancel_writer,
        "cancel intent must be durable before the in-memory worker interrupt",
    )
    commit_handler = server_text[
        server_text.index("def commit_persistent_import_job"):
        server_text.index("def cancel_persistent_import_job")
    ]
    assert_true(
        commit_handler.index("import_job_preview_is_expired(job)")
        < commit_handler.index("mark_import_job_preview_expired(connection, job)")
        < commit_handler.index("connection.commit()")
        < commit_handler.index("raise expiration"),
        "the import runtime must record expiry before the HTTP handler commits and reports the conflict",
    )
    first_batch_create = import_runtime_text[
        import_runtime_text.index("def create_import_job("):
        import_runtime_text.index("def update_upload_staging(")
    ]
    assert_true(
        first_batch_create.index("assert_first_import_batch_job_allowed(")
        < first_batch_create.index("upload = get_upload("),
        "job creation must enforce the durable first-batch reservation before claiming an upload",
    )
    assert_true(
        owned_worker.count("assert_first_import_batch_job_allowed(connection, job)") >= 2,
        "the worker must revalidate first-batch ownership during planning and again under the commit lock",
    )
    unread_binary_handler = server_text[
        server_text.index("def upload_import_folder_copy_file"):
        server_text.index("def complete_import_folder_copy_entry")
    ]
    assert_true(
        "self.close_connection_with_unread_body()" in unread_binary_handler
        and 'if route.startswith("/api/import-folder-copies/"):' in server_text
        and 'if route.startswith("/api/import-batches/"):' in server_text,
        "binary folder-copy failures and unknown subroutes must close HTTP/1.1 connections with unread request bodies",
    )
    assert_true(
        '"source": str(job.get("source") or "web")' in import_runtime_text
        and "list_import_job_summaries(" in server_text,
        "durable import jobs must preserve CLI, connector, and Web source identity in task-center payloads",
    )
    assert_true('TABLE_QUERY_CACHE.lookup(' in server_text, "aggregate query should read the bounded cache")
    table_query_text = server_text[
        server_text.index("def table_query_response("):
        server_text.index("def query_error_response(")
    ]
    assert_true(
        'TABLE_QUERY_CACHE.publish(cache_key, result)' in table_query_text
        and 'renew_query=cache_key' in table_query_text,
        "cache misses publish their snapshot and success telemetry renews the accessed snapshot",
    )
    miss_cache_index = table_query_text.index('TABLE_QUERY_CACHE.publish(cache_key, result)')
    table_encoding_index = table_query_text.index('query_json = _encode_response_json(')
    admission_release_index = table_query_text.index('admission.close()')
    table_settlement_index = table_query_text.index('operation.succeed(')
    telemetry_index = table_query_text.index('write_system_event_safely(')
    assert_true(
        table_encoding_index < miss_cache_index < admission_release_index < table_settlement_index < telemetry_index,
        "encode before cache publication, release admission before settlement, and settle before success telemetry",
    )
    relationship_query_text = server_text[
        server_text.index("def query_relationship("):
        server_text.index("def update_relationship(")
    ]
    assert_true(
        relationship_query_text.index('query_json = _encode_response_json(')
        < relationship_query_text.index('operation.succeed(') < relationship_query_text.index('write_system_event_safely('),
        "relationship queries must also encode before settling and writing successful diagnostics",
    )
    assert_true(
        'if query_key is not None:' in table_query_text,
        "detail queries must bypass aggregate cache",
    )
    assert_true('payload.get("dryRun") is True' in server_text, "index API should support dry-run planning")
    assert_true('/api/operations/' in server_text, "long operations should expose scoped receipt and cancel routes")
    assert_true(
        'operation.database_connection(connection)' in server_text,
        "queries should attach cancellation to DuckDB",
    )
    assert_true('operation_context=operation' in server_text, "imports should receive the server operation context")
    assert_true('build_query_receipt(' in server_text and 'build_query_shape(' in server_text, "query endpoints should emit redacted receipts")
    assert_true("TABLE_SAMPLE_LIMIT = 80" in export_text, "dashboard bootstrap samples should stay metadata-first and bounded")


if __name__ == "__main__":
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    test_bounded_ttl_cache()
    test_cache_copy_does_not_hold_lock()
    test_cache_publication_does_not_hold_lock()
    test_cache_rekey()
    test_table_query_cache_scope()
    test_table_query_cache_rejects_stale_publications()
    test_table_query_cache_invalidation_racing_publication()
    test_table_query_cache_fingerprint_publication()
    test_table_query_cache_canceled_fingerprint_publication()
    test_query_cache_handler()
    test_table_query_batch()
    test_calculated_expression_dependencies()
    test_json_response_transport()
    test_temporary_server_drains_requests()
    test_workspace_native_json_payload()
    test_table_query_unsupported_wire_value()
    test_benchmark_temporary_project()
    test_benchmark_summary()
    test_index_dry_run_plan()
    test_operation_registry_scope_and_terminal_states()
    test_unified_operation_lifecycle_protocol()
    duckdb_query_cancel_ms = test_duckdb_cancel_and_import_rollback()
    test_duckdb_interrupt_stays_with_the_attached_query()
    test_operation_http_cancel_route()
    test_operation_cancelable_updates()
    test_query_receipt_and_targeted_import_invalidation()
    test_connector_configuration_static_refresh()
    test_first_import_batch_http_transitions()
    test_merge_review()
    test_bounded_import_digests()
    test_merge_shop_identity()
    test_merge_shop_http()
    test_import_update_batches()
    test_persistent_import_runtime_contracts()
    test_import_runtime_point_queries_use_index()
    test_import_upload_legacy_stage_backfill()
    test_interrupted_import_upload_backfill()
    test_import_upload_scope()
    test_terminal_upload_cleanup_follows_scope_and_commit()
    test_import_stage_cleanup_checks_ownership()
    test_import_job_state_transitions()
    test_preview_cancel_retries_artifact_cleanup()
    test_expired_upload_active_job_scope()
    test_legacy_active_upload_is_not_an_orphan()
    test_expired_uploads_skip_damaged_receipts()
    test_expired_upload_cleanup_follows_transaction()
    test_import_preview_cleanup_scope()
    test_workspace_operation_lock_http_timeout()
    streaming_cancel_ms = test_persistent_import_http_lifecycle()
    test_persistent_import_preview_schedule_handoff()
    test_persistent_import_recovers_outside_summary_window()
    test_persistent_import_detail_recovers_unowned_queue()
    test_server_integration_contract()
    print(json.dumps({
        "ok": True,
        "duckdbQueryCancelMs": round(duckdb_query_cancel_ms, 2),
        "streamingImportCancelMs": round(streaming_cancel_ms, 2),
    }))

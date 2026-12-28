"""Concurrency, cancellation and overload checks using disposable synthetic work."""
from __future__ import annotations

import http.client
import json
import socket
import sys
import threading
import time
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dashboard_server import DashboardHttpServer
from operation_runtime import OperationCanceled, OperationRegistry, OperationTimedOut
from query_admission import QueryAdmission, QueryOverloaded
from lib.read_queue_checks import check_http_read_queue


def wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("synthetic work did not reach expected state")
        time.sleep(0.005)


def test_admission():
    gate = QueryAdmission(concurrent=4, per_scope=2, waiting=64)
    active, peak, per_scope, order = [0], [0], {}, []
    lock = threading.Lock()

    def query(index):
        scope = (f"user-{index % 3}", "same-workspace-key")
        with gate.slot(scope, lambda: None):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
                per_scope[scope] = per_scope.get(scope, 0) + 1
                assert per_scope[scope] <= 2
            time.sleep(0.005)
            with lock:
                active[0] -= 1
                per_scope[scope] -= 1
                order.append(index)
    with ThreadPoolExecutor(max_workers=32) as pool:
        list(pool.map(query, range(100)))
    assert peak[0] == 4 and len(order) == 100
    assert not gate._pending and not gate._active

    # A saturated scope must not obstruct available capacity for another scope.
    gate = QueryAdmission(concurrent=2, per_scope=1, waiting=2)
    registry = OperationRegistry()
    operation = registry.begin("cancel-wait", "user", "workspace", "table-query", timeout_seconds=5, actor="fixture", role="owner")
    entered = threading.Event()
    def blocked():
        with gate.slot(("user", "workspace"), operation.check_canceled):
            entered.set()
    with ThreadPoolExecutor(max_workers=2) as pool, gate.slot(("user", "workspace"), lambda: None):
        future = pool.submit(blocked)
        wait_for(lambda: len(gate._pending) == 1)
        with gate.slot(("another-user", "workspace"), lambda: None):
            assert not future.done()
        before = time.perf_counter()
        operation.cancel()
        try: future.result(timeout=1)
        except OperationCanceled: pass
        else: raise AssertionError("waiting cancellation did not stop work")
        cancel_ms = (time.perf_counter() - before) * 1000
        assert not entered.is_set()
        timed = registry.begin("timeout-wait", "user", "workspace", "table-query", timeout_seconds=0.01, actor="fixture", role="owner")
        try:
            with gate.slot(("user", "workspace"), timed.check_canceled):
                raise AssertionError("expired work ran")
        except OperationTimedOut: pass
    assert not gate._pending and not gate._active

    gate = QueryAdmission(concurrent=1, waiting=1)
    def waiting():
        with gate.slot("scope", lambda: None): pass
    with ThreadPoolExecutor(max_workers=1) as pool:
        with gate.slot("scope", lambda: None):
            future = pool.submit(waiting)
            wait_for(lambda: len(gate._pending) == 1)
            try:
                with gate.slot("scope", lambda: None):
                    raise AssertionError("overload should be rejected")
            except QueryOverloaded as error:
                assert error.http_status == 503 and error.retryable
        future.result(timeout=1)
    try:
        with gate.slot("scope", lambda: None): raise ValueError("synthetic failure")
    except ValueError: pass
    with gate.slot("scope", lambda: None): pass
    assert not gate._active and not gate._pending
    return {"queries": 100, "peakComputations": peak[0], "queuedCancelMs": round(cancel_ms, 2)}


def test_identical_queries():
    import dashboard_server as server
    from query_cache import TableQueryCache
    from runtime_dependencies import load_duckdb
    from storage_engine import WorkspaceStorageDescriptor

    with tempfile.TemporaryDirectory(prefix='query-concurrency-', dir=ROOT / 'tmp') as temporary, ExitStack() as stack:
        descriptors = []
        for index in range(2):
            path = Path(temporary) / f'{index}.duckdb'
            connection = load_duckdb(ROOT).connect(str(path))
            connection.execute('CREATE TABLE fixture (amount DOUBLE)')
            connection.execute('INSERT INTO fixture VALUES (?)', [index + 1])
            connection.close()
            descriptors.append(WorkspaceStorageDescriptor('duckdb', path, f'user-{index}', 'shared-name'))
        for name, value in {
            'QUERY_ADMISSION': QueryAdmission(concurrent=4, per_scope=2),
            'TABLE_QUERY_CACHE': TableQueryCache(),
            'OPERATION_REGISTRY': OperationRegistry(),
            'database_cache_fingerprint': lambda: ((0, 0), (0, 0)),
            'write_system_event_safely': lambda *args, **kwargs: None,
        }.items(): stack.enter_context(patch.object(server, name, value))
        calls, opens = [], []
        first_pair = threading.Barrier(2)
        real_builder = server.build_table_query
        real_open = server.open_connection
        def open_query(**kwargs):
            opens.append(server.active_user_workspace_key())
            return real_open(**kwargs)
        stack.enter_context(patch.object(server, 'open_connection', open_query))
        def build(*args):
            calls.append(server.active_user_workspace_key())
            first_pair.wait(timeout=5)
            return real_builder(*args)
        stack.enter_context(patch.object(server, 'build_table_query', build))
        class Handler:
            headers = {}
            begin_request_operation = server.DashboardHandler.begin_request_operation
            def request_actor(self): return 'synthetic-owner'
            def request_role(self): return 'owner'
            def resolve_query_table_key(self, connection, ref): return ref
        def run(index):
            descriptor = descriptors[index % 2]
            tokens = [(context, context.set(value)) for context, value in (
                (server.ACTIVE_USER_WORKSPACE_KEY, descriptor.user_workspace_key),
                (server.ACTIVE_WORKSPACE_KEY, descriptor.workspace_key),
                (server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR, descriptor),
            )]
            try:
                parts, status = server.DashboardHandler.table_query_response(Handler(), {
                    'operationKey': f'query-{index}', 'mode': 'aggregate', 'tableKey': 'fixture',
                    'measure': 'amount', 'aggregation': 'sum', 'limit': 1,
                })
                return json.loads(b"".join(parts)), status
            finally:
                for context, token in reversed(tokens): context.reset(token)
        with ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(run, range(32)))
        assert sorted(calls) == ['user-0', 'user-1'], 'identical queries compute once per scope while cache remains valid'
        for index, (body, status) in enumerate(results):
            assert status == 200, body
            assert body['tableQuery']['rows'] == [{'sum_amount': float(index % 2 + 1)}]
            assert body['operation']['operationKey'] == f'query-{index}'
            assert body['operation']['userWorkspaceKey'] == f'user-{index % 2}'
        results[0][0]['tableQuery']['rows'][0]['sum_amount'] = 999
        assert run(32)[0]['tableQuery']['rows'] == [{'sum_amount': 1.0}], 'callers must not mutate shared cache snapshots'
        assert sorted(opens) == ['user-0', 'user-1'], 'valid cache hits must not open query connections'
        assert not server.QUERY_ADMISSION._keys and not server.QUERY_ADMISSION._pending


def test_http_bound():
    release = threading.Event()
    started = [0]
    lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            with lock: started[0] += 1
            if self.path == '/slow': assert release.wait(5)
            self.send_response(200)
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'OK')
        def log_message(self, *args): pass
    class LimitedServer(DashboardHttpServer):
        max_request_threads = 2
    server = LimitedServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    def send(route, *, body=None, delay=0):
        client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            if delay:
                client.connect()
                time.sleep(delay)
            client.request('GET' if body is None else 'POST', route, body=body)
            response = client.getresponse()
            return response.status, response.getheader('Retry-After'), response.getheader('Connection'), response.read()
        finally: client.close()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(send, '/slow') for _ in range(2)]
            wait_for(lambda: started[0] == 2)
            try:
                # A busy listener can send the response before the client has
                # finished sending its headers. Neither request should be reset.
                for i in range(12):
                    assert send('/overflow', body=b'{}' if i % 2 else None,
                                delay=0.001 if i % 3 == 0 else 0) == (503, '1', 'close', b'')
                # On Windows a client can resume several scheduler ticks after connect.
                for body in (None, b'{}'):
                    assert send('/overflow', body=body, delay=0.04) == (503, '1', 'close', b'')
                assert started[0] == 2
            finally: release.set()
            assert all(f.result(timeout=5)[0] == 200 for f in futures)
        wait_for(lambda: server._request_slots._value == 2)
        assert send('/health')[0] == 200
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def test_http_overload_close_bounds():
    class LimitedServer(DashboardHttpServer):
        max_request_threads = 1
        max_overload_closing_connections = 2
        max_overload_drain_bytes = 8
        overload_close_timeout_seconds = 1.0

    class AcceptedRequest:
        def __init__(self, pending=b"", *, peer_closed=False):
            self.pending = pending
            self.peer_closed = peer_closed
            self.nonblocking = False
            self.write_closed = False
            self.close_count = 0

        def settimeout(self, timeout):
            assert 0 < timeout <= 0.1

        def sendall(self, response):
            assert response.startswith(b"HTTP/1.1 503 ")
            assert not self.write_closed and not self.close_count

        def shutdown(self, direction):
            assert direction == socket.SHUT_WR
            assert not self.write_closed
            self.write_closed = True

        def setblocking(self, blocking):
            assert not blocking and self.write_closed
            self.nonblocking = True

        def recv(self, size):
            assert self.nonblocking and self.write_closed and not self.close_count
            if not self.pending and not self.peer_closed:
                raise BlockingIOError
            data, self.pending = self.pending[:size], self.pending[size:]
            return data

        def close(self):
            self.close_count += 1

    readable = AcceptedRequest(b"abc", peer_closed=True)
    idle = AcceptedRequest()
    excess = AcceptedRequest()
    address = ("127.0.0.1", 0)
    with LimitedServer(address, BaseHTTPRequestHandler, bind_and_activate=False) as server, patch(
        "dashboard_server.time.monotonic", return_value=10.0,
    ) as clock, server._request_slots:
        server.process_request(readable, address)
        server.process_request(idle, address)
        server.process_request(excess, address)
        assert readable.write_closed and not readable.close_count
        assert idle.write_closed and not idle.close_count
        assert excess.write_closed and excess.close_count == 1

        server.service_actions()
        assert not readable.pending and not idle.close_count
        server.service_actions()
        assert readable.close_count == 1 and not idle.close_count

        too_much = AcceptedRequest(b"123456789")
        server.process_request(too_much, address)
        server.service_actions()
        assert too_much.pending == b"9" and too_much.close_count == 1

        clock.return_value = 11.1
        server.service_actions()
        assert idle.close_count == 1
        pending_at_shutdown = AcceptedRequest()
        server.process_request(pending_at_shutdown, address)
        assert not pending_at_shutdown.close_count
    assert pending_at_shutdown.close_count == 1


if __name__ == '__main__':
    test_http_overload_close_bounds()
    result = test_admission()
    test_identical_queries()
    test_http_bound()
    print(json.dumps({"ok": True, **result, "httpOverload": "503 and recovered",
                      "readQueue": check_http_read_queue()}))

"""Exercise registration, cancellation and execution through an isolated HTTP server."""
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

import dashboard_server as server
from benchmark_large_data import (
    execute_persistent_import, request_get_json, request_json, request_json_error,
    temporary_benchmark_project, temporary_dashboard_server, wait_import_postprocess,
)
from workspace_operation_lock import workspace_operation_lifecycle
from workspace_registry import create_workspace


@contextmanager
def process_lock(root):
    """Hold only the OS file lock, independent of the server's in-process RLock."""
    child = """
import sys
from pathlib import Path
from workspace_operation_lock import workspace_operation_lifecycle
with workspace_operation_lifecycle(Path(sys.argv[1]), "user-main", "main"):
    print("held", flush=True)
    sys.stdin.readline()
"""
    with subprocess.Popen([sys.executable, "-c", child, str(root)], cwd=Path(__file__).resolve().parents[2],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        try:
            assert process.stdout.readline().strip() == b"held"
            yield
        finally:
            process.stdin.close()
            assert process.wait(10) == 0


def check_http_read_queue(*, hold_after_cancel: float = 0) -> dict:
    with (
        temporary_benchmark_project("read-queue-") as root,
        temporary_dashboard_server(root, root / "main.sqlite") as url,
        ThreadPoolExecutor(max_workers=4) as pool,
    ):
        source = root / "orders.csv"
        source.write_text("order_id,amount\nA,10\n", encoding="utf-8-sig")
        result = execute_persistent_import(url, source, 60, request_prefix="queue-fixture",
                                           execution="direct", action="create")
        wait_import_postprocess(url, result["job"]["jobKey"], 60)
        clone = create_workspace(root, root / "main.sqlite", "另一个沙盒", source_workspace_key="main",
                                 user_workspace_key="user-main", mode="clone", request_key="queue-clone")["key"]
        table = result["importResult"]["tableKey"]
        route = "/api/import-jobs/" + result["job"]["jobKey"] + "/receipt"
        with (patch.object(server, "schedule_persistent_import_job") as schedule,
              patch.object(server, "build_payload") as refresh):
            receipt = request_get_json(url, route, 5)
            assert receipt["status"] == "succeeded" and receipt["tableKey"] == table, receipt
            assert set(receipt) == {"jobKey", "tableKey", "userWorkspaceKey", "workspaceKey", "action",
                                    "createdAt", "updatedAt", "message", "status"}
            for field, changed in (("request_role", "viewer"), ("request_actor", "another-member")):
                with patch.object(server.DashboardHandler, field, return_value=changed):
                    try:
                        request_get_json(url, route, 5)
                    except RuntimeError as error:
                        assert "returned 404" in str(error), error
                    else:
                        raise AssertionError("receipt visible to a different member or role")
            assert not schedule.called and not refresh.called

        def query(key):
            return dict(operationKey=key, tableKey=table, mode="aggregate", measure="amount", aggregation="sum")

        def send(*keys):
            body = query(keys[0]) if len(keys) == 1 else {"queries": [query(key) for key in keys]}
            return pool.submit(request_json_error, url, "/api/table-query", body, 60)

        def await_queued(key):
            deadline = monotonic() + 6
            while monotonic() < deadline:
                op = request_get_json(url, f"/api/operations/{key}", 5)["operation"]
                if op:
                    assert op["status"] == "queued" and not op["startedAt"], op
                    return
                sleep(0.01)
            raise AssertionError(f"{key} not visible during wait")

        def cancel(key, workspace="main"):
            return request_json(url, f"/api/operations/{key}/cancel", {}, 5, {"X-BI-Workspace-Key": workspace})

        def assert_stopped(reply, status):
            code, body = reply
            assert code == status and "tableQuery" not in body, reply
            receipt = body["operation"]
            assert receipt["status"] == ("timed-out" if status == 408 else "canceled")
            assert not receipt["startedAt"] and receipt["durationMs"] == 0, receipt
            assert receipt["queueMs"] == receipt["totalMs"], receipt
            return receipt["totalMs"]

        def hold():
            return workspace_operation_lifecycle(root, "user-main", "main")

        missing = cancel("before-arrival")
        assert missing["cancelAccepted"] and missing["pendingRegistration"] and not missing["operation"]
        assert_stopped(send("before-arrival").result(), 409)
        deadline_ms = None
        with patch.object(server, "build_table_query", wraps=server.build_table_query) as build:
            with hold():
                one = send("one")
                await_queued("one")
                assert cancel("one", clone)["pendingRegistration"]
                await_queued("one")
                assert send("one").result(5)[0] == 409
                canceled = cancel("one")["operation"]
                assert canceled["status"] == "canceled" and cancel("one")["operation"] == canceled
                elapsed = assert_stopped(one.result(5), 409)
                batch = send("two", "three")
                await_queued("three")
                for key in ("two", "three"):
                    assert cancel(key)["operation"]["status"] == "canceled"
                status, envelope = batch.result(5)
                assert status == 200 and len(envelope["queries"]) == 2
                for entry in envelope["queries"]:
                    assert_stopped((entry["status"], entry["body"]), 409)
                with patch.object(server, "TABLE_QUERY_TIMEOUT_SECONDS", 0.3):
                    expired = assert_stopped(send("expire").result(5), 408)
                    assert expired >= 299
                if hold_after_cancel:
                    stop = monotonic() + hold_after_cancel
                    if hold_after_cancel > server.TABLE_QUERY_TIMEOUT_SECONDS:
                        deadline_ms = assert_stopped(send("real-deadline").result(hold_after_cancel), 408)
                        assert deadline_ms >= server.TABLE_QUERY_TIMEOUT_SECONDS * 1000 - 1
                    sleep(max(0, stop - monotonic()))
            with process_lock(root):
                child_waiter = send("other-process")
                await_queued("other-process")
                assert cancel("other-process")["operation"]["status"] == "canceled"
                assert_stopped(child_waiter.result(5), 409)
            assert not build.called, "a stopped query must never execute"

        with server.web_agent_user_workspace_lifecycle_lock("user-main"):
            blocked = send("user-lock")
            await_queued("user-lock")
            cancel("user-lock")
            assert_stopped(blocked.result(5), 409)
        with hold():
            partial = send("first", "second")
            await_queued("second")
            cancel("first")
        status, envelope = partial.result(10)
        first, second = envelope["queries"]
        assert status == 200 and first["status"] == 409 and second["status"] == 200, envelope
        receipt = second["body"]["operation"]
        assert receipt["queueMs"] > 0 and abs(receipt["totalMs"] - receipt["queueMs"] - receipt["durationMs"]) < 0.02
        assert cancel("second")["operation"]["status"] == "succeeded"

        with patch.object(server.DashboardHandler, "request_role", autospec=True, return_value="owner") as role:
            with hold():
                pending = send("role-change")
                await_queued("role-change")
                role.return_value = "viewer"
            code, body = pending.result(5)
            assert code == 409 and body["code"] == "OPERATION_CONTEXT_CHANGED", body
        changed = request_get_json(url, "/api/operations/role-change", 5)["operation"]
        assert changed["status"] == "failed" and changed["error"]["code"] == "OPERATION_CONTEXT_CHANGED"
        assert not changed["startedAt"] and changed["durationMs"] == 0

        entered, release = Event(), Event()
        original = server.build_table_query

        def pause(*args, **kwargs):
            entered.set()
            assert release.wait(8)
            return original(*args, **kwargs)

        for keys in (("active",), ("active-first", "live-second")):
            server.TABLE_QUERY_CACHE.clear()
            entered.clear()
            release.clear()
            with patch.object(server, "build_table_query", pause):
                active = send(*keys)
                try:
                    assert entered.wait(6)
                    assert cancel(keys[0])["operation"]["cancelRequested"]
                finally:
                    release.set()
                code, body = active.result(10)
                if len(keys) == 1:
                    assert code == 409 and body["operation"]["status"] == "canceled", body
                else:
                    assert code == 200 and [item["status"] for item in body["queries"]] == [409, 200], body
        check_parallel_scopes(pool, url, clone, query)
        return dict(cancelMs=elapsed, timeoutMs=expired, holdAfterCancel=hold_after_cancel,
                    defaultTimeoutMs=deadline_ms, otherProcess=True,
                    partialBatch=[409, 200], lateExecutions=0, roleChange=409, archiveRestore=True)


def check_parallel_scopes(pool, url, clone, query):
    original = server.build_table_query
    entered, release = Event(), Event()

    def pause_main(*args, **kwargs):
        if server.active_workspace_key() == "main":
            entered.set()
            assert release.wait(12)
        return original(*args, **kwargs)

    gate = server.WEB_AGENT_USER_WORKSPACE_LIFECYCLE_LOCKS["user-main"]
    with gate.hold(), gate.hold(), gate.hold(shared=True):
        assert gate.writing
    with gate.hold(shared=True), gate.hold(shared=True):
        assert gate.readers == 1
    with patch.object(server, "build_table_query", pause_main):
        for action in ("archive", "restore"):
            server.TABLE_QUERY_CACHE.clear()
            entered.clear()
            release.clear()
            active = pool.submit(request_json, url, "/api/table-query", query("parent-" + action), 20)
            try:
                assert entered.wait(6)
                if action == "archive":
                    other = request_json(url, "/api/table-query", query("other"), 5, {"X-BI-Workspace-Key": clone})
                    assert other["operation"]["workspaceKey"] == clone
                change = pool.submit(request_json_error, url, "/api/workspaces/" + clone, {"action": action},
                                     15, {"X-BI-Request-Key": "queue-" + action})
                deadline = monotonic() + 5
                while not gate.waiting_writers and not change.done() and monotonic() < deadline:
                    sleep(0.01)
                assert not change.done() and gate.waiting_writers, "lifecycle owner must wait for the shared reader"
            finally:
                release.set()
            result = active.result(8)
            assert result["operation"]["workspaceKey"] == "main"
            if action == "archive":
                assert result["tableQuery"]["rows"] == other["tableQuery"]["rows"]
            status, receipt = change.result(10)
            assert status == 200 and receipt["workspace"]["status"] == (
                "archived" if action == "archive" else "active"), receipt
    current = request_json(url, "/api/table-query", query("restored"), 5, {"X-BI-Workspace-Key": clone})
    assert current["tableQuery"]["rows"] == other["tableQuery"]["rows"]

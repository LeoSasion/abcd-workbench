"""Read and write scenarios used only by benchmark_daily_review's disposable HTTP server."""
from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from statistics import median
from threading import Barrier, Event, local
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from benchmark_large_data import (MemorySampler, execute_persistent_import, request_json,
                                  request_json_error, timed_step, wait_import_postprocess)
from workspace_registry import create_workspace

TABLE = "/api/table-query"
REVIEW = "/api/apparel-metrics"


def distribution(values):
    result = {"count": len(values), "median": round(median(values), 2)}
    if len(values) >= 20:
        # Nearest-rank p95. A single write is not a latency distribution.
        result["p95"] = sorted(values)[(95 * len(values) + 99) // 100 - 1]
    return result


def _pair(first, second):
    start = Barrier(2, timeout=30)

    def together(fn):
        start.wait()
        return fn()

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(together, fn) for fn in (first, second)]
        return [job.result() for job in requests]


@contextmanager
def _before_admission(server):
    """Measure the handler's existing gates without bypassing them or changing lock order."""
    thread = local()
    handler = server.DashboardHandler
    post, activate = handler.do_POST, handler.activate_workspace_context

    def timed_post(request):
        key = request.headers.get("X-BI-Operation-Key", "")
        if not key.startswith("timing-"):
            return post(request)
        thread.start = perf_counter()
        thread.point = dict(contextMs=0., sandboxWaitMs=0., userWaitMs=0.)
        try:
            return post(request)
        finally:
            thread.point = None

    def timed_activate(*args, **kwargs):
        start = perf_counter()
        result = activate(*args, **kwargs)
        if (point := getattr(thread, "point", None)) is not None:
            point["contextMs"] += (perf_counter() - start) * 1000
        return result

    def timed_gate(original, key):
        @contextmanager
        def gate(*args, **kwargs):
            start = perf_counter()
            with original(*args, **kwargs) as result:
                if (point := getattr(thread, "point", None)) is not None:
                    point[key] += (perf_counter() - start) * 1000
                yield result
        return gate

    def take(start):
        point, thread.point = thread.point, None
        point["beforeSlotMs"] = (start - thread.start) * 1000
        return {key: round(value, 2) for key, value in point.items()}

    with ExitStack() as stack:
        stack.enter_context(patch.object(handler, "do_POST", timed_post))
        stack.enter_context(patch.object(handler, "activate_workspace_context", timed_activate))
        for name, metric in (("workspace_operation_lifecycle", "sandboxWaitMs"),
                             ("web_agent_lifecycle_stack", "userWaitMs")):
            stack.enter_context(patch.object(server, name, timed_gate(getattr(server, name), metric)))
        yield take


def exercise(root, url, inputs, bindings, counts, repeats, timeout):
    """One main and one cloned sandbox. No reads from other projects or configured servers."""
    import dashboard_server

    size = sum(counts)
    clone = create_workspace(root, root / "main.sqlite", "并发对照", source_workspace_key="main",
                             user_workspace_key="user-main", mode="clone", request_key="benchmark-clone")["key"]
    columns = ["店铺标记", "子订单编号", "商品ID", "订单提交时间"]
    detail = dict(tableKey=bindings["orders"], mode="detail", columns=columns, versioned=True, limit=50)
    daily = dict(bindings=bindings, review="latest")
    route_stats, admission = {}, {}
    admitted, release = Event(), Event()
    cancel_key = "interrupt-" + uuid4().hex
    original = dashboard_server.QUERY_ADMISSION.slot

    @contextmanager
    def measure_slot(scope, check_canceled, **kwargs):
        # Time the real admission boundary. Only the cancellation probe is held,
        # and that request is excluded from every read distribution.
        operation_key = check_canceled.__self__.operation_key
        start = perf_counter()
        before = take(start) if operation_key.startswith("timing-") else {}
        with original(scope, check_canceled, **kwargs):
            entered = perf_counter()
            if operation_key == cancel_key:
                admitted.set()
                if not release.wait(30):
                    raise TimeoutError("Cancellation was not delivered")
                check_canceled()
            yield
            admission[operation_key] = dict(**before, admissionMs=round((entered-start)*1000, 2),
                                            inSlotMs=round((perf_counter()-entered)*1000, 2))

    def read(label, body, sandbox="main"):
        op = "timing-" + uuid4().hex
        headers = {"X-BI-Workspace-Key": sandbox, "X-BI-Operation-Key": op}
        route = TABLE if body.get("mode") else REVIEW
        timing, result = timed_step(label, lambda: request_json(url, route, body, timeout, headers))
        receipt = result["operation"]
        if (receipt["userWorkspaceKey"], receipt["workspaceKey"], receipt["operationKey"]) != ("user-main", sandbox, op):
            raise AssertionError("Concurrent read returned another request's result")
        assert abs(receipt["queueMs"] + receipt["durationMs"] - receipt["totalMs"]) < 0.02
        values = dict(httpMs=timing["durationMs"], **admission.pop(op), operationMs=receipt["durationMs"],
                      queueMs=receipt["queueMs"], totalMs=receipt["totalMs"])
        route_stats.setdefault(label, []).append(values)
        if route == TABLE:
            result = result["tableQuery"]
            if result["filteredRows"] != size or len(result["rows"]) != min(size, body["limit"]):
                raise AssertionError("Concurrent detail count changed")
            if result["queryVersion"] != body.get("expectedQueryVersion", result["queryVersion"]):
                raise AssertionError("Unverified export")
        elif body.get("action") == "records":
            if result["total"] != counts[0] or result["value"] != counts[0]:
                raise AssertionError("Unreconciled evidence")
        elif result["rowCounts"]["orders"] != size or result["metrics"]["orderLines"] != counts[0]:
            raise AssertionError("Unreconciled review")
        return result

    def cancellation():
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(request_json_error, url, TABLE, dict(detail, operationKey=cancel_key), timeout)
            try:
                if not admitted.wait(30):
                    raise TimeoutError("No active request for cancellation")
                stopped = request_json(url, "/api/operations/" + cancel_key + "/cancel", {}, 20)
                assert stopped["operation"]["cancelRequested"]
            finally:
                release.set()
            status, error = future.result()
            assert status == 409 and error["code"] == "OPERATION_CANCELED" and "tableQuery" not in error, error

    def correct_one():
        source = inputs["initial", "orders"]
        path = root / "correction.csv"
        with source.open(encoding="utf-8-sig", newline="") as inp, path.open("x", encoding="utf-8-sig", newline="") as out:
            rows = csv.reader(inp)
            fields, row = next(rows), next(rows)
            row[fields.index("商品ID")] = "校正商品"
            csv.writer(out).writerows((fields, row))
        result = execute_persistent_import(url, path, timeout, execution="preview", action="merge",
                                           request_prefix="correct-one", table_key=bindings["orders"],
                                           unique_fields=["店铺标记", "子订单编号"], conflict_rule="overwrite")
        finished = wait_import_postprocess(url, result["job"]["jobKey"], timeout)
        assert finished["job"]["result"]["postprocess"]["status"] == "completed"

    with (_before_admission(dashboard_server) as take,
          patch.object(dashboard_server.QUERY_ADMISSION, "slot", measure_slot), MemorySampler() as sampler):
        versions = {}
        for sandbox in ("main", clone):
            versions[sandbox] = read("setup.preview", detail, sandbox)["queryVersion"]
        assert versions["main"] != versions[clone]
        for name, sandbox in (("same", "main"), ("separate", clone)):
            export = dict(detail, limit=10000, offset=0, expectedQueryVersion=versions[sandbox])
            for _ in range(repeats):
                preview, report = _pair(lambda: read(name+".preview", detail, sandbox),
                                        lambda: read(name+".review", daily))
                assert preview["queryVersion"] == versions[sandbox]
                base = dict(bindings=bindings, evidence=report["decision"]["evidence"], action="records",
                            metric="orderLines", period="current", page=1, path=[])
                records, delivered = _pair(lambda: read(name+".records", base),
                                           lambda: read(name+".export", export, sandbox))
                assert records["rows"] and delivered["rows"][:50] == preview["rows"]
        cancellation()
        # A controlled same-size correction overlaps an independent read. A
        # subsequent export based on the old preview must stop, even beyond row 50.
        timing, overlaps = _pair(lambda: timed_step("correction", correct_one),
                                 lambda: read("interleaved.preview", detail))
        latest = read("after.preview", detail)
        assert latest["queryVersion"] != versions["main"]
        assert overlaps["queryVersion"] in {latest["queryVersion"], versions["main"]}
        assert read("after.clone", detail, clone)["queryVersion"] == versions[clone]
        old_export = dict(detail, limit=10000, expectedQueryVersion=versions["main"])
        for sandbox in ("main", clone):
            status, error = request_json_error(url, TABLE, old_export, timeout, {"X-BI-Workspace-Key": sandbox})
            assert status == 409 and error["code"] == "QUERY_VERSION_CHANGED" and "tableQuery" not in error, error
        assert request_json_error(url, TABLE, detail, timeout, {"X-BI-User-Workspace-Key": "absent-user"})[0] in (
            400, 401, 403, 404)
    summary = {label: {k: distribution([point[k] for point in series]) for k in series[0]}
               for label, series in route_stats.items()}
    return dict(parallelClients=2, successfulReads=sum(map(len, route_stats.values())), unexpectedFailures=0,
                canceledReads=1, rejectedVersions=2, rejectedUserScopes=1, correctionMs=timing[0]["durationMs"],
                peakProcessMiB=sampler.peak_mb, samples=route_stats, summary=summary)

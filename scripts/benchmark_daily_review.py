"""Verify and time a synthetic 60-day review, from CSV upload to first-page evidence."""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import statistics
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from benchmark_large_data import (
    TMP_ROOT, MemorySampler, execute_persistent_import, request_json, require_tmp_path, temporary_benchmark_project,
    temporary_dashboard_server, timed_step, wait_import_postprocess,
)
from runtime_dependencies import load_duckdb
from scripts.lib.review_concurrency import distribution, exercise

# The generated row layout is fixed. A later change in the product's field order
# must not silently swap identifiers, units or dates in this comparison.
HEADERS = {
    "orders": "店铺标记 主订单编号 子订单编号 商品ID 商家编码 达人ID 达人昵称 订单提交时间",
    "sales": "店铺标记 售后单号 订单号 商品单号 商品ID 商家编码 售后状态 退商品金额（元） 售后申请时间",
    "funds": "店铺标记 售后编号 订单号 子订单号 商品ID 动账方向 动账金额 达人ID 达人名称",
}

SHANGHAI = timezone(timedelta(hours=8))
ROUTE = "/api/apparel-metrics"
TIMEOUT = 180


def generate(root: Path, size: int):
    yesterday = datetime.now(SHANGHAI).date() - timedelta(days=1)
    days, extra = divmod(size - size // 25, 59)
    counts = [size // 25, *(days + int(day < extra) for day in range(59))]
    inputs = {}
    with ExitStack() as stack:
        writers = {}
        for batch in ("initial", "update"):
            folder = root / batch
            folder.mkdir()
            for role, header in HEADERS.items():
                key = batch, role
                path = folder / (role + ".csv")
                stream = stack.enter_context(path.open("x", encoding="utf-8-sig", newline=""))
                writers[key] = csv.writer(stream)
                writers[key].writerow(header.split())
                inputs[key] = path
        for day, count in enumerate(counts):
            date = str(yesterday - timedelta(days=day))
            batch = "initial" if day else "update"
            for i in range(count):
                order = f"{day:02}-{i}"
                main, line, refund = "M" + order, "L" + order, "S" + order
                shop, sku, host = f"shop{i%4}", f"P{i%2000}", str(i % 37 + 1)
                writers[batch, "orders"].writerow([shop, main, line, sku, sku, host, "主播" + host, date + " 09:00:00"])
                if i % 40 < 4:
                    writers[batch, "sales"].writerow([shop, refund, main, line, sku, sku, "退款成功", 10, date + " 12:00:00"])
                    writers[batch, "funds"].writerow([shop, refund, main, line, sku, "出账", 10, host, "主播" + host])
    return inputs, counts


def measure(size: int, repeats: int, *, concurrent: bool = False):
    samples: dict[str, list[float]] = {}

    def run(label, fn):
        step, result = timed_step(label, fn)
        samples.setdefault(label, []).append(step["durationMs"])
        return result

    with temporary_benchmark_project("daily-review-") as root:
        inputs, counts = generate(root, size)
        with temporary_dashboard_server(root, root / "main.sqlite") as url:
            bindings = {}

            def load_tables(batch: str):
                for role in HEADERS:
                    update = batch == "update"
                    result = execute_persistent_import(
                        url, inputs[batch, role], TIMEOUT, request_prefix=f"daily-{size}-{batch}-{role}",
                        action=("merge" if role == "orders" else "append") if update else "create",
                        table_key=bindings.get(role, ""), execution="preview" if update else "direct",
                        unique_fields=["店铺标记", "子订单编号"] if update and role == "orders" else None,
                        conflict_rule="abort",
                    )
                    imported = result["importResult"]
                    if update and imported["tableKey"] != bindings[role]:
                        raise AssertionError("Update changed table identity")
                    bindings[role] = imported["tableKey"]
                    completed = wait_import_postprocess(url, result["job"]["jobKey"], TIMEOUT)
                    if completed["job"]["result"]["postprocess"]["status"] != "completed":
                        raise AssertionError("Import postprocessing failed")

            run("import", lambda: load_tables("initial"))
            run("update", lambda: load_tables("update"))

            def query(**body):
                return request_json(url, ROUTE, dict(bindings=bindings, **body), TIMEOUT)

            for _ in range(repeats):
                report = run("review", lambda: query(review="latest"))
                if (report["rowCounts"]["orders"] != size or report["metrics"]["orderLines"] != counts[0]
                        or report["previous"]["metrics"]["orderLines"] != counts[1]
                        or report["metrics"]["refundAmount"] != (counts[0] // 40 * 4 + min(4, counts[0] % 40)) * 10):
                    raise AssertionError("Unexpected review totals")
                base = dict(evidence=report["decision"]["evidence"], metric="orderLines")
                detail = run("records", lambda: query(**base, action="records", period="current", page=1, path=[]))
                if (detail["total"] != counts[0] or detail["value"] != counts[0]
                        or len(detail["rows"]) != min(counts[0], detail["pageSize"])):
                    raise AssertionError("Detail does not reconcile")
                shops = run("shops", lambda: query(**base, action="split", page=1, path=[]))
                if (len(shops["rows"]) != 4 or sum(row["current"] for row in shops["rows"]) != counts[0]
                        or shops["movement"] + shops["gap"] != counts[0] - counts[1]):
                    raise AssertionError("Shop totals do not reconcile")
                trend = run("trend30", lambda: query(**base, action="trend", days=30))
                if (len(trend["points"]) != 30 or trend["current"] != sum(counts[:30])
                        or trend["prior"] != sum(counts[30:])):
                    raise AssertionError("Trend totals do not reconcile")
            stress = exercise(root, url, inputs, bindings, counts, repeats, TIMEOUT) if concurrent else None
    return {
        "orderRows": size, "initialOrderRows": size - counts[0], "addedOrderRows": counts[0],
        "tableRows": report["rowCounts"], "samplesMs": samples,
        "medianMs": {k: statistics.median(v) for k, v in samples.items()},
        "distributionMs": {k: distribution(v) for k, v in samples.items()},
        "concurrency": stress,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="1000,10000,100000")
    parser.add_argument("--repeats", type=int, default=3, help="Review and evidence reads per imported size")
    parser.add_argument("--concurrent", action="store_true", help="Exercise both sandbox pairs, cancellation and a controlled correction")
    parser.add_argument("--exclusive-parent", action="store_true",
                        help="Control arm for the local concurrent benchmark. Keep user-level reads exclusive.")
    args = parser.parse_args()
    if args.exclusive_parent and not args.concurrent:
        parser.error("--exclusive-parent requires --concurrent")
    try:
        sizes = [int(n) for n in args.sizes.split(",")]
    except ValueError:
        parser.error("Supply comma-separated integer sizes")
    if not (1 <= len(sizes) <= 8 and all(1000 <= n <= 1000000 for n in sizes) and 1 <= args.repeats <= 20):
        parser.error("Use 1–8 sizes in [1000,1000000] and 1–20 repeats")
    # Initialize both arms before generating data or changing the temporary
    # directory. Only the parent read policy should differ between processes.
    import dashboard_server

    reads = frozenset() if args.exclusive_parent else dashboard_server.SHARED_SANDBOX_READS
    now = datetime.now(SHANGHAI)
    results = []
    for size in sizes:
        with MemorySampler() as sampler, patch.object(dashboard_server, "SHARED_SANDBOX_READS", reads):
            result = measure(size, args.repeats, concurrent=args.concurrent)
        # The two 20 ms samplers run at different phases. The process peak
        # includes any shorter spike seen only during the concurrent workload.
        result["processPeakMiB"] = max(sampler.peak_mb, (result["concurrency"] or {}).get("peakProcessMiB", 0))
        results.append(result)
        print(size, result["medianMs"], flush=True)
    output = require_tmp_path(TMP_ROOT / "performance" / ("daily-review-" + now.strftime("%Y%m%d-%H%M%S-%f") + ".json"))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(dict(started=now.isoformat(), platform=sys.platform, python=platform.python_version(),
                       osVersion=platform.version(), machine=platform.machine(), cpuCount=os.cpu_count(),
                       distribution="60 days, 4 shops, up to 2000 SKUs and 37 hosts, 4% final update",
                       engine="DuckDB", engineVersion=load_duckdb().__version__, repeats=args.repeats,
                       exclusiveParent=args.exclusive_parent, sharedSandboxReads=sorted(reads),
                       synthetic=True, results=results), stream, ensure_ascii=False, indent=2)
    print(output)


if __name__ == "__main__":
    main()

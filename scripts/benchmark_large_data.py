from __future__ import annotations

import argparse
import csv
import ctypes
import gc
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import zipfile
from contextlib import closing, contextmanager
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.lib.regression_fixtures import TMP_ROOT, create_regression_database, require_tmp_path


EXCEL_MAX_WORKSHEET_ROWS = 1_048_576
EXCEL_HEADER_ROWS = 1
EXCEL_MAX_DATA_ROWS = EXCEL_MAX_WORKSHEET_ROWS - EXCEL_HEADER_ROWS
MINIMUM_END_TO_END_BUDGET_SECONDS = 20
DEFAULT_SCOPE_HEADERS = {
    "X-BI-User-Workspace-Key": "user-main",
    "X-BI-Workspace-Key": "main",
}


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


if os.name == "nt":
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _PSAPI = ctypes.WinDLL("psapi", use_last_error=True)
    _KERNEL32.GetCurrentProcess.restype = wintypes.HANDLE
    _PSAPI.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_ProcessMemoryCounters),
        wintypes.DWORD,
    ]
    _PSAPI.GetProcessMemoryInfo.restype = wintypes.BOOL


def current_rss_bytes() -> int:
    if os.name == "nt":
        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        process = _KERNEL32.GetCurrentProcess()
        if _PSAPI.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(usage * (1024 if sys.platform != "darwin" else 1))
    except (ImportError, AttributeError):
        return 0


class MemorySampler:
    def __init__(self, interval_seconds: float = 0.02) -> None:
        self.interval_seconds = interval_seconds
        self.started_bytes = 0
        self.peak_bytes = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "MemorySampler":
        self.started_bytes = current_rss_bytes()
        self.peak_bytes = self.started_bytes

        def sample() -> None:
            while not self._stop.wait(self.interval_seconds):
                self.peak_bytes = max(self.peak_bytes, current_rss_bytes())

        self._thread = threading.Thread(target=sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.peak_bytes = max(self.peak_bytes, current_rss_bytes())
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)

    @property
    def peak_mb(self) -> float:
        return round(self.peak_bytes / 1024 / 1024, 2)

    @property
    def growth_mb(self) -> float:
        return round(max(0, self.peak_bytes - self.started_bytes) / 1024 / 1024, 2)


class WorkspaceDiskSampler:
    """Track workspace database and spill/auxiliary peaks while a benchmark runs."""

    def __init__(self, project_root: Path, source_paths: list[Path], interval_seconds: float = 0.05) -> None:
        self.project_root = project_root
        self.source_paths = source_paths
        self.interval_seconds = interval_seconds
        self.peak_database_bytes = 0
        self.peak_temporary_bytes = 0
        self.peak_project_bytes = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _sample(self) -> None:
        sizes = workspace_size_breakdown(self.project_root, self.source_paths)
        self.peak_database_bytes = max(self.peak_database_bytes, sizes["databaseBytes"])
        self.peak_temporary_bytes = max(self.peak_temporary_bytes, sizes["temporaryBytes"])
        self.peak_project_bytes = max(self.peak_project_bytes, sizes["projectBytes"])

    def __enter__(self) -> "WorkspaceDiskSampler":
        self._sample()

        def sample() -> None:
            while not self._stop.wait(self.interval_seconds):
                self._sample()

        self._thread = threading.Thread(target=sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._sample()
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)

    def as_megabytes(self) -> dict[str, float]:
        return {
            "peakDatabaseMB": round(self.peak_database_bytes / 1024 / 1024, 2),
            "peakTemporaryWorkspaceMB": round(self.peak_temporary_bytes / 1024 / 1024, 2),
            "peakProjectWorkspaceMB": round(self.peak_project_bytes / 1024 / 1024, 2),
        }


def timed_sql(connection: sqlite3.Connection, name: str, sql: str) -> dict[str, Any]:
    started = time.perf_counter()
    rows = connection.execute(sql).fetchall()
    elapsed = (time.perf_counter() - started) * 1000
    plan = [
        " | ".join(str(value) for value in row)
        for row in connection.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    ]
    return {"name": name, "durationMs": round(elapsed, 2), "resultRows": len(rows), "plan": plan}


@contextmanager
def temporary_benchmark_project(prefix: str) -> Iterator[Path]:
    temp_root = require_tmp_path(TMP_ROOT / prefix).parent
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=prefix, dir=temp_root) as temporary:
        previous_temp_root = tempfile.tempdir
        tempfile.tempdir = temporary
        try:
            yield Path(temporary)
        finally:
            tempfile.tempdir = previous_temp_root


def benchmark_sql(size: int, budget_seconds: float) -> dict[str, Any]:
    started = time.perf_counter()
    with MemorySampler() as memory, temporary_benchmark_project(f"abcd-sql-{size}-") as project_root:
        database = project_root / "benchmark.sqlite"
        connection = sqlite3.connect(database)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA temp_store=MEMORY")
        load_started = time.perf_counter()
        connection.executescript(
            f'''
            CREATE TABLE orders (order_id TEXT NOT NULL, sku TEXT NOT NULL, merchant_code TEXT NOT NULL, amount REAL NOT NULL, channel TEXT NOT NULL);
            CREATE TABLE refunds (order_id TEXT NOT NULL, sku TEXT NOT NULL, merchant_code TEXT NOT NULL, status TEXT NOT NULL, refund_amount REAL NOT NULL);
            WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n < {size})
            INSERT INTO orders SELECT printf('O%09d', n), printf('SKU%05d', n % 10000), printf('M%03d', n % 100), 50 + (n % 500), 'channel-' || (n % 8) FROM seq;
            INSERT INTO refunds SELECT order_id, sku, merchant_code, CASE WHEN rowid % 4 = 0 THEN '同意退款，退款成功' ELSE '退款关闭' END, CASE WHEN rowid % 4 = 0 THEN amount * .2 ELSE 0 END FROM orders WHERE rowid % 3 = 0;
            CREATE INDEX idx_orders_composite ON orders(order_id, sku, merchant_code);
            CREATE INDEX idx_refunds_composite_status ON refunds(order_id, sku, merchant_code, status);
            CREATE INDEX idx_refunds_status_amount ON refunds(status, refund_amount);
            '''
        )
        connection.commit()
        load_ms = (time.perf_counter() - load_started) * 1000
        queries = [
            timed_sql(
                connection,
                "filter",
                "SELECT count(*) FROM refunds WHERE status = '同意退款，退款成功' AND refund_amount > 0",
            ),
            timed_sql(
                connection,
                "aggregate",
                "SELECT sku, sum(refund_amount) AS amount FROM refunds WHERE status = '同意退款，退款成功' GROUP BY sku ORDER BY amount DESC LIMIT 10",
            ),
            timed_sql(
                connection,
                "composite-relationship",
                "WITH r AS (SELECT order_id, sku, merchant_code, sum(refund_amount) refund_amount FROM refunds WHERE status = '同意退款，退款成功' GROUP BY order_id, sku, merchant_code) SELECT o.channel, sum(coalesce(r.refund_amount,0)) FROM orders o LEFT JOIN r ON o.order_id=r.order_id AND o.sku=r.sku AND o.merchant_code=r.merchant_code GROUP BY o.channel",
            ),
        ]
        connection.close()
        database_bytes = sum(path.stat().st_size for path in project_root.glob("benchmark.sqlite*"))
    total_seconds = time.perf_counter() - started
    return {
        "chain": "sql-baseline",
        "rows": size,
        "loadMs": round(load_ms, 2),
        "totalSeconds": round(total_seconds, 3),
        "peakWorkingSetMB": memory.peak_mb,
        "workingSetGrowthMB": memory.growth_mb,
        "databaseMB": round(database_bytes / 1024 / 1024, 2),
        "budgetSeconds": budget_seconds,
        "withinBudget": total_seconds <= budget_seconds,
        "queries": queries,
    }


def timed_step(name: str, action: Callable[[], Any]) -> tuple[dict[str, Any], Any]:
    started = time.perf_counter()
    result = action()
    return {"name": name, "durationMs": round((time.perf_counter() - started) * 1000, 2)}, result


def request_json(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    timeout_seconds: float,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    target = urlsplit(base_url)
    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=timeout_seconds)
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        request_headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
            **DEFAULT_SCOPE_HEADERS,
            **(headers or {}),
        }
        connection.request(
            "POST",
            path,
            body=body,
            headers=request_headers,
        )
        response = connection.getresponse()
        raw = response.read()
    finally:
        connection.close()
    data = json.loads(raw.decode("utf-8") or "{}")
    if response.status >= 400:
        raise RuntimeError(f"{path} returned {response.status}: {data}")
    return data


def request_json_error(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    timeout_seconds: float,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    target = urlsplit(base_url)
    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=timeout_seconds)
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        connection.request(
            "POST",
            path,
            body=body,
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(body)),
                **DEFAULT_SCOPE_HEADERS,
                **(headers or {}),
            },
        )
        response = connection.getresponse()
        raw = response.read()
    finally:
        connection.close()
    return response.status, json.loads(raw.decode("utf-8") or "{}")


def request_get_json(
    base_url: str,
    path: str,
    timeout_seconds: float,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    target = urlsplit(base_url)
    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=timeout_seconds)
    try:
        connection.request("GET", path, headers={**DEFAULT_SCOPE_HEADERS, **(headers or {})})
        response = connection.getresponse()
        raw = response.read()
    finally:
        connection.close()
    data = json.loads(raw.decode("utf-8") or "{}")
    if response.status >= 400:
        raise RuntimeError(f"{path} returned {response.status}: {data}")
    return data


def request_import_upload(
    base_url: str,
    file_path: Path,
    timeout_seconds: float,
    *,
    request_key: str,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    target = urlsplit(base_url)
    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=timeout_seconds)
    request_headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": str(file_path.stat().st_size),
        "X-BI-Filename": file_path.name,
        "X-BI-Request-Key": request_key,
        "X-BI-Operation-Key": request_key,
        **DEFAULT_SCOPE_HEADERS,
        **(headers or {}),
    }
    try:
        connection.putrequest("POST", "/api/import-uploads")
        for name, value in request_headers.items():
            connection.putheader(name, value)
        connection.endheaders()
        with file_path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                connection.send(chunk)
        response = connection.getresponse()
        raw = response.read()
    finally:
        connection.close()
    data = json.loads(raw.decode("utf-8") or "{}")
    if response.status >= 400:
        raise RuntimeError(f"/api/import-uploads returned {response.status}: {data}")
    return data


def wait_import_job(
    base_url: str,
    job_key: str,
    terminal_statuses: set[str],
    timeout_seconds: float,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    latest: dict[str, Any] = {}
    while time.monotonic() < deadline:
        latest = request_get_json(
            base_url,
            f"/api/import-jobs/{job_key}",
            min(30, timeout_seconds),
            headers,
        )
        status = str((latest.get("job") or {}).get("status") or "")
        if status in terminal_statuses:
            return latest
        time.sleep(0.05)
    raise TimeoutError(f"import job {job_key} did not converge: {latest}")


def wait_import_postprocess(
    base_url: str,
    job_key: str,
    timeout_seconds: float,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    latest: dict[str, Any] = {}
    while time.monotonic() < deadline:
        latest = request_get_json(
            base_url,
            f"/api/import-jobs/{job_key}",
            min(30, timeout_seconds),
            headers,
        )
        job = latest.get("job") if isinstance(latest.get("job"), dict) else {}
        result = job.get("result") if isinstance(job.get("result"), dict) else {}
        postprocess = result.get("postprocess") if isinstance(result.get("postprocess"), dict) else {}
        if job.get("status") == "succeeded" and postprocess.get("status") in {"completed", "failed"}:
            return latest
        time.sleep(0.05)
    raise TimeoutError(f"import job postprocess {job_key} did not converge: {latest}")


def execute_persistent_import(
    base_url: str,
    file_path: Path,
    timeout_seconds: float,
    *,
    execution: str,
    action: str,
    request_prefix: str,
    table_key: str = "",
    unique_fields: list[str] | None = None,
    conflict_rule: str = "overwrite",
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    upload = request_import_upload(
        base_url,
        file_path,
        timeout_seconds,
        request_key=f"{request_prefix}-upload",
        headers=headers,
    )["upload"]
    job_payload: dict[str, Any] = {
        "uploadToken": upload["uploadToken"],
        "execution": execution,
        "action": action,
        "requestKey": f"{request_prefix}-job",
    }
    if table_key:
        job_payload["tableKey"] = table_key
    if unique_fields:
        job_payload["uniqueFields"] = unique_fields
        job_payload["conflictRule"] = conflict_rule
    created = request_json(
        base_url,
        "/api/import-jobs",
        job_payload,
        timeout_seconds,
        headers,
    )
    job_key = str(created["job"]["jobKey"])
    if execution == "preview":
        preview = wait_import_job(
            base_url,
            job_key,
            {"preview-ready", "failed", "canceled", "preview-stale"},
            timeout_seconds,
            headers=headers,
        )
        if preview["job"]["status"] != "preview-ready":
            raise RuntimeError(f"import preview failed: {preview}")
        request_json(
            base_url,
            f"/api/import-jobs/{job_key}/commit",
            {
                "planDigest": preview["job"]["planDigest"],
                "requestKey": f"{request_prefix}-commit",
            },
            timeout_seconds,
            headers,
        )
    terminal = wait_import_job(
        base_url,
        job_key,
        {"succeeded", "failed", "canceled", "preview-stale"},
        timeout_seconds,
        headers=headers,
    )
    if terminal["job"]["status"] != "succeeded":
        raise RuntimeError(f"persistent import failed: {terminal}")
    terminal["upload"] = upload
    return terminal


def generate_product_csv(directory: Path, size: int) -> dict[str, Any]:
    orders_path = directory / "benchmark_orders.csv"
    append_path = directory / "benchmark_orders_append.csv"
    merge_path = directory / "benchmark_orders_merge.csv"
    refunds_path = directory / "benchmark_refunds.csv"
    order_amount_total = 0.0
    refund_amount_total = 0.0
    refund_rows = 0
    channel_counts = {f"channel-{index}": 0 for index in range(8)}
    channel_refunds = {f"channel-{index}": 0.0 for index in range(8)}
    order_headers = ["order_no", "product_id", "merchant_code", "amount", "channel"]
    with (
        orders_path.open("w", encoding="utf-8-sig", newline="") as source_handle,
        append_path.open("w", encoding="utf-8-sig", newline="") as append_handle,
        merge_path.open("w", encoding="utf-8-sig", newline="") as merge_handle,
    ):
        source_writer = csv.writer(source_handle)
        append_writer = csv.writer(append_handle)
        merge_writer = csv.writer(merge_handle)
        source_writer.writerow(order_headers)
        append_writer.writerow(order_headers)
        merge_writer.writerow(order_headers)
        for number in range(1, size + 1):
            amount = 50 + (number % 500)
            channel = f"channel-{number % 8}"
            source_writer.writerow(
                [
                    f"O{number:09d}",
                    f"SKU{number % 10000:05d}",
                    f"M{number % 100:03d}",
                    amount,
                    channel,
                ]
            )
            appended_number = size + number
            append_writer.writerow(
                [
                    f"O{appended_number:09d}",
                    f"SKU{appended_number % 10000:05d}",
                    f"M{appended_number % 100:03d}",
                    50 + (appended_number % 500),
                    f"channel-{appended_number % 8}",
                ]
            )
            merge_writer.writerow(
                [
                    f"O{number:09d}",
                    f"SKU{number % 10000:05d}",
                    f"M{number % 100:03d}",
                    amount + 1,
                    channel,
                ]
            )
            order_amount_total += amount
            channel_counts[channel] += 1
    with refunds_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "order_no",
                "product_id",
                "merchant_code",
                "status",
                "product_refund",
                "freight_refund",
                "tax_refund",
            ]
        )
        for number in range(3, size + 1, 3):
            amount = 50 + (number % 500)
            success = number % 4 == 0
            product_refund = round(amount * 0.2, 2) if success else 0.0
            channel = f"channel-{number % 8}"
            writer.writerow(
                [
                    f"O{number:09d}",
                    f"SKU{number % 10000:05d}",
                    f"M{number % 100:03d}",
                    "同意退款，退款成功" if success else "退款关闭",
                    f"{product_refund:.2f}",
                    "1.00" if success else "0.00",
                    "0.00",
                ]
            )
            refund_rows += 1
            if success:
                refund_amount_total += product_refund
                channel_refunds[channel] += product_refund
            if success and number % 60 == 0:
                duplicate_refund = round(amount * 0.05, 2)
                writer.writerow(
                    [
                        f"O{number:09d}",
                        f"SKU{number % 10000:05d}",
                        f"M{number % 100:03d}",
                        "同意退款，退款成功",
                        f"{duplicate_refund:.2f}",
                        "0.00",
                        "0.00",
                    ]
                )
                refund_rows += 1
                refund_amount_total += duplicate_refund
                channel_refunds[channel] += duplicate_refund
    return {
        "ordersPath": orders_path,
        "appendPath": append_path,
        "mergePath": merge_path,
        "refundsPath": refunds_path,
        "orderRows": size,
        "refundRows": refund_rows,
        "orderAmountTotal": round(order_amount_total, 2),
        "refundAmountTotal": round(refund_amount_total, 2),
        "channelCounts": channel_counts,
        "channelRefunds": {key: round(value, 2) for key, value in channel_refunds.items()},
        "sourceBytes": sum(
            path.stat().st_size
            for path in (orders_path, append_path, merge_path, refunds_path)
        ),
    }


def _excel_inline_cell(reference: str, value: str) -> str:
    return f'<c r="{reference}" t="inlineStr"><is><t>{value}</t></is></c>'


def _excel_numeric_cell(reference: str, value: int | float) -> str:
    return f'<c r="{reference}"><v>{value}</v></c>'


def _excel_payload(number: int) -> str:
    mask = (1 << 64) - 1
    first = (number * 11_400_714_819_323_198_485) & mask
    second = (number * 7_046_029_254_386_353_131 + 17) & mask
    third = (number * 1_606_958_111_989_848_121 + 97) & mask
    return f"{first:016x}{second:016x}{third:016x}"


def generate_product_excel(
    directory: Path,
    rows: int,
    extension: str,
    *,
    filename_stem: str = "benchmark_orders_excel",
) -> dict[str, Any]:
    normalized_extension = extension.strip().lower().lstrip(".")
    if normalized_extension not in {"xlsx", "xlsm"}:
        raise ValueError("Excel 基准格式只支持 xlsx,xlsm")
    if rows < 1 or rows > EXCEL_MAX_DATA_ROWS:
        raise ValueError(
            f"Excel 数据行必须在 1..{EXCEL_MAX_DATA_ROWS:,} 之间；"
            f"加上表头后不能超过单工作表 {EXCEL_MAX_WORKSHEET_ROWS:,} 行"
        )
    target = directory / f"{filename_stem}.{normalized_extension}"
    amount_total = 0
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>"""
    root_relationships = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
    workbook = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets>
</workbook>"""
    workbook_relationships = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>"""
    with zipfile.ZipFile(
        target,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
        allowZip64=True,
    ) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_relationships)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_relationships)
        with archive.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as sheet:
            sheet.write(
                (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    f'<dimension ref="A1:E{rows + EXCEL_HEADER_ROWS}"/><sheetData>'
                    '<row r="1">'
                    f'{_excel_inline_cell("A1", "order_no")}'
                    f'{_excel_inline_cell("B1", "product_id")}'
                    f'{_excel_inline_cell("C1", "merchant_code")}'
                    f'{_excel_inline_cell("D1", "amount")}'
                    f'{_excel_inline_cell("E1", "payload")}'
                    '</row>'
                ).encode("utf-8")
            )
            buffered_rows: list[str] = []
            for number in range(1, rows + 1):
                worksheet_row = number + EXCEL_HEADER_ROWS
                amount = 50 + (number % 500)
                amount_total += amount
                buffered_rows.append(
                    f'<row r="{worksheet_row}">'
                    f'{_excel_inline_cell(f"A{worksheet_row}", f"O{number:09d}")}'
                    f'{_excel_inline_cell(f"B{worksheet_row}", f"SKU{number % 10000:05d}")}'
                    f'{_excel_inline_cell(f"C{worksheet_row}", f"M{number % 100:03d}")}'
                    f'{_excel_numeric_cell(f"D{worksheet_row}", amount)}'
                    f'{_excel_inline_cell(f"E{worksheet_row}", _excel_payload(number))}'
                    '</row>'
                )
                if len(buffered_rows) >= 2_048:
                    sheet.write("".join(buffered_rows).encode("utf-8"))
                    buffered_rows.clear()
            if buffered_rows:
                sheet.write("".join(buffered_rows).encode("utf-8"))
            sheet.write(b"</sheetData></worksheet>")
    return {
        "path": target,
        "rows": rows,
        "amountTotal": float(amount_total),
        "sourceBytes": target.stat().st_size,
        "format": normalized_extension,
        "macroFreeExtensionCompatibility": normalized_extension == "xlsm",
    }


def estimate_excel_rows_for_target(directory: Path, target_mb: float, extension: str) -> dict[str, Any]:
    if target_mb <= 0:
        raise ValueError("--xlsx-target-mb 必须是正数")
    calibration_rows = 10_000
    calibration = generate_product_excel(
        directory,
        calibration_rows,
        extension,
        filename_stem="benchmark_excel_calibration",
    )
    calibration_path = Path(calibration["path"])
    try:
        bytes_per_row = max(1.0, float(calibration["sourceBytes"]) / calibration_rows)
        requested_bytes = target_mb * 1024 * 1024
        estimated_rows = max(1, min(EXCEL_MAX_DATA_ROWS, int(requested_bytes / bytes_per_row)))
        return {
            "rows": estimated_rows,
            "requestedMB": target_mb,
            "calibrationRows": calibration_rows,
            "calibrationBytesPerRow": round(bytes_per_row, 3),
            "limitedByWorksheetMaximum": estimated_rows == EXCEL_MAX_DATA_ROWS,
        }
    finally:
        calibration_path.unlink(missing_ok=True)


@contextmanager
def temporary_dashboard_server(
    project_root: Path,
    database: Path,
    storage_engine: str = "duckdb",
) -> Iterator[str]:
    import dashboard_server
    import runtime_dependencies
    from workspace_registry import DEFAULT_WORKSPACE_DATABASE_PATH, load_workspace_registry

    if storage_engine != "duckdb":
        raise ValueError("产品 API 性能基准只支持 DuckDB")

    project_root = require_tmp_path(project_root)
    database = require_tmp_path(database)
    if project_root not in database.parents:
        raise ValueError("Benchmark control database must reside under the synthetic project root")

    previous_root = dashboard_server.ROOT
    previous_db = dashboard_server.DB_PATH

    create_regression_database(project_root / DEFAULT_WORKSPACE_DATABASE_PATH)
    load_workspace_registry(project_root, database)
    repository_dependency_loader = runtime_dependencies.load_runtime_dependency

    def load_repository_runtime_dependency(name: str, project_root: Path | None = None):
        # Benchmark projects isolate data and registries; they are not standalone
        # application deployments.  Keep dependencies bound to this repository's
        # controlled runtime root instead of treating the temporary data root as
        # an alternate trusted installation.
        del project_root
        return repository_dependency_loader(name, ROOT)

    runtime_dependencies.load_runtime_dependency = load_repository_runtime_dependency
    server: dashboard_server.DashboardHttpServer | None = None
    thread: threading.Thread | None = None
    try:
        class QuietDashboardHandler(dashboard_server.DashboardHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

        dashboard_server.ROOT = project_root
        dashboard_server.DB_PATH = database
        dashboard_server.USER_WORKSPACE_SESSIONS.clear()
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
        dashboard_server.TABLE_QUERY_CACHE.clear()
        dashboard_server.OPERATION_REGISTRY.clear()
        server = dashboard_server.DashboardHttpServer(("127.0.0.1", 0), QuietDashboardHandler)
        # server_close() must join request handlers before we restore the roots
        # and release the fixture. A closed browser can leave a write lock in use.
        server.daemon_threads = False
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        try:
            if server is not None:
                try:
                    server.shutdown()
                finally:
                    server.server_close()
        finally:
            try:
                if thread is not None:
                    thread.join(timeout=5)
            finally:
                runtime_dependencies.load_runtime_dependency = repository_dependency_loader
                dashboard_server.ROOT = previous_root
                dashboard_server.DB_PATH = previous_db
                dashboard_server.USER_WORKSPACE_SESSIONS.clear()
                dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
                dashboard_server.TABLE_QUERY_CACHE.clear()
                dashboard_server.OPERATION_REGISTRY.clear()
                gc.collect()


def query_step(
    steps: list[dict[str, Any]],
    base_url: str,
    name: str,
    path: str,
    payload: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    step, response = timed_step(name, lambda: request_json(base_url, path, payload, timeout_seconds))
    result = response.get("tableQuery") or response.get("relationshipQuery") or {}
    receipt = result.get("queryReceipt") if isinstance(result.get("queryReceipt"), dict) else {}
    if not receipt.get("requestId"):
        raise AssertionError(f"{name} did not return a queryReceipt")
    step.update(
        {
            "resultRows": len(result.get("rows") or []),
            "totalRows": result.get("totalRows"),
            "filteredRows": result.get("filteredRows"),
            "cacheHit": (result.get("cache") or {}).get("hit"),
            "requestId": receipt.get("requestId"),
            "serverDurationMs": receipt.get("serverDurationMs"),
        }
    )
    steps.append(step)
    return response


def add_rows_per_second(step: dict[str, Any], rows: int) -> None:
    duration_ms = float(step.get("durationMs") or 0)
    if rows > 0 and duration_ms > 0:
        step["rowsPerSecond"] = round(rows * 1000 / duration_ms, 2)


def capture_duckdb_product_query_plans(
    project_root: Path,
    default_database: Path,
    orders_key: str,
    refunds_key: str,
) -> list[dict[str, Any]]:
    """Persist representative plans from the same registered DuckDB workspace."""
    from sqlite_helpers import quote_identifier
    from workspace_registry import resolve_workspace_store

    _, store = resolve_workspace_store(
        project_root,
        default_database,
        "main",
        expected_user_workspace_key="user-main",
    )
    orders = quote_identifier(orders_key)
    refunds = quote_identifier(refunds_key)
    statements = [
        (
            "aggregate-product-query",
            f"SELECT channel, SUM(try_cast(amount AS DOUBLE)) AS amount "
            f"FROM {orders} GROUP BY channel ORDER BY channel",
        ),
        (
            "composite-relationship-product-query",
            f"WITH r AS ("
            f"SELECT order_no, product_id, merchant_code, "
            f"SUM(try_cast(product_refund AS DOUBLE)) AS refund_amount "
            f"FROM {refunds} WHERE status LIKE '%退款成功%' "
            f"GROUP BY order_no, product_id, merchant_code) "
            f"SELECT o.channel, SUM(COALESCE(r.refund_amount, 0)) AS refund_amount "
            f"FROM {orders} o LEFT JOIN r "
            f"ON o.order_no = r.order_no AND o.product_id = r.product_id "
            f"AND o.merchant_code = r.merchant_code GROUP BY o.channel ORDER BY o.channel",
        ),
    ]
    plans: list[dict[str, Any]] = []
    with store.connect(read_only=True, purpose="query") as connection:
        for name, sql in statements:
            rows = connection.execute(f"EXPLAIN {sql}").fetchall()
            plan_text = "\n".join(str(row[-1]) for row in rows)
            plans.append({
                "name": name,
                "plan": plan_text,
                "usesHashJoin": "HASH_JOIN" in plan_text,
            })
    return plans


def benchmark_api(
    size: int,
    budget_seconds: float,
    timeout_seconds: float,
    import_batch_rows: int,
    run: int,
    storage_engine: str,
) -> dict[str, Any]:
    started = time.perf_counter()
    with MemorySampler() as memory, temporary_benchmark_project(f"abcd-api-{size}-") as project_root:
        database = project_root / "main.sqlite"
        steps: list[dict[str, Any]] = []
        query_plans: list[dict[str, Any]] = []
        generation_step, generated = timed_step("generate-csv", lambda: generate_product_csv(project_root, size))
        generation_step.update(
            {
                "inputRows": generated["orderRows"] + generated["refundRows"],
                "sourceMB": round(generated["sourceBytes"] / 1024 / 1024, 2),
            }
        )
        add_rows_per_second(generation_step, int(generation_step["inputRows"]))
        steps.append(generation_step)
        source_paths = [
            Path(generated[key])
            for key in ("ordersPath", "appendPath", "mergePath", "refundsPath")
        ]
        with WorkspaceDiskSampler(project_root, source_paths) as disk, temporary_dashboard_server(
            project_root,
            database,
            storage_engine=storage_engine,
        ) as base_url:
            orders_step, orders_import = timed_step(
                "import-orders-direct",
                lambda: execute_persistent_import(
                    base_url,
                    generated["ordersPath"],
                    timeout_seconds,
                    execution="direct",
                    action="create",
                    request_prefix=f"benchmark-{storage_engine}-{size}-{run}-orders",
                    unique_fields=["order_no", "product_id", "merchant_code"],
                ),
            )
            orders_result = orders_import["importResult"]
            orders_step["importedRows"] = orders_result.get("importedRows")
            add_rows_per_second(orders_step, int(orders_step["importedRows"] or 0))
            steps.append(orders_step)
            orders_key = str(orders_result["tableKey"])

            append_step, append_import = timed_step(
                "import-orders-append",
                lambda: execute_persistent_import(
                    base_url,
                    generated["appendPath"],
                    timeout_seconds,
                    execution="direct",
                    action="append",
                    table_key=orders_key,
                    request_prefix=f"benchmark-{storage_engine}-{size}-{run}-append",
                    unique_fields=["order_no", "product_id", "merchant_code"],
                ),
            )
            append_result = append_import["importResult"]
            append_step["importedRows"] = append_result.get("importedRows")
            add_rows_per_second(append_step, int(append_step["importedRows"] or 0))
            steps.append(append_step)

            merge_step, merge_import = timed_step(
                "import-orders-merge",
                lambda: execute_persistent_import(
                    base_url,
                    generated["mergePath"],
                    timeout_seconds,
                    execution="direct",
                    action="merge",
                    table_key=orders_key,
                    request_prefix=f"benchmark-{storage_engine}-{size}-{run}-merge",
                    unique_fields=["order_no", "product_id", "merchant_code"],
                    conflict_rule="overwrite",
                ),
            )
            merge_result = merge_import["importResult"]
            merge_step["processedRows"] = int(merge_result.get("insertedRows") or 0) + int(
                merge_result.get("updatedRows") or merge_result.get("overwrittenRows") or 0
            )
            add_rows_per_second(merge_step, int(merge_step["processedRows"] or 0))
            steps.append(merge_step)

            replace_step, replace_import = timed_step(
                "import-orders-replace",
                lambda: execute_persistent_import(
                    base_url,
                    generated["ordersPath"],
                    timeout_seconds,
                    execution="direct",
                    action="replace",
                    table_key=orders_key,
                    request_prefix=f"benchmark-{storage_engine}-{size}-{run}-replace",
                    unique_fields=["order_no", "product_id", "merchant_code"],
                ),
            )
            replace_result = replace_import["importResult"]
            replace_step["importedRows"] = replace_result.get("importedRows")
            replace_step["recoverySnapshot"] = bool(replace_import.get("recoverySnapshot"))
            add_rows_per_second(replace_step, int(replace_step["importedRows"] or 0))
            steps.append(replace_step)

            refunds_step, refunds_import = timed_step(
                "import-refunds-preview-commit",
                lambda: execute_persistent_import(
                    base_url,
                    generated["refundsPath"],
                    timeout_seconds,
                    execution="preview",
                    action="create",
                    request_prefix=f"benchmark-{storage_engine}-{size}-{run}-refunds",
                    unique_fields=["order_no", "product_id", "merchant_code"],
                ),
            )
            refunds_result = refunds_import["importResult"]
            refunds_step["importedRows"] = refunds_result.get("importedRows")
            add_rows_per_second(refunds_step, int(refunds_step["importedRows"] or 0))
            steps.append(refunds_step)
            refunds_key = str(refunds_result["tableKey"])
            # Import success is the durable business commit boundary; derived
            # recommendations and relationship revalidation intentionally finish
            # afterward.  Wait for that background write before measuring a
            # steady-state cache hit, otherwise the valid metadata write changes
            # the database fingerprint between the two identical queries.
            wait_import_postprocess(
                base_url,
                str(refunds_import["job"]["jobKey"]),
                timeout_seconds,
            )

            aggregate_payload = {
                "mode": "aggregate",
                "tableKey": orders_key,
                "groupFields": [{"field": "channel"}],
                "measure": "amount",
                "aggregation": "sum",
                "limit": 50,
            }
            first = query_step(
                steps, base_url, "aggregate-first", "/api/table-query", aggregate_payload, timeout_seconds
            )["tableQuery"]
            second = query_step(
                steps, base_url, "aggregate-cache-hit", "/api/table-query", aggregate_payload, timeout_seconds
            )["tableQuery"]
            filtered = query_step(
                steps,
                base_url,
                "filtered-detail",
                "/api/table-query",
                {
                    "mode": "detail",
                    "tableKey": orders_key,
                    "columns": ["order_no", "channel", "amount"],
                    "filters": [{"field": "channel", "operator": "equals", "value": "channel-3"}],
                    "sort": [{"field": "order_no", "direction": "asc"}],
                    "limit": 50,
                    "offset": 0,
                },
                timeout_seconds,
            )["tableQuery"]
            deep_page = query_step(
                steps,
                base_url,
                "deep-page",
                "/api/table-query",
                {
                    "mode": "detail",
                    "tableKey": orders_key,
                    "columns": ["order_no", "channel", "amount"],
                    "sort": [{"field": "order_no", "direction": "asc"}],
                    "limit": 50,
                    "offset": max(0, size - 50),
                },
                timeout_seconds,
            )["tableQuery"]
            drilldown = query_step(
                steps,
                base_url,
                "drilldown-detail",
                "/api/table-query",
                {
                    "mode": "detail",
                    "tableKey": orders_key,
                    "columns": ["order_no", "product_id", "merchant_code", "amount"],
                    "filters": [{"field": "channel", "operator": "equals", "value": "channel-5"}],
                    "sort": [{"field": "amount", "direction": "desc"}],
                    "limit": 50,
                    "offset": 0,
                },
                timeout_seconds,
            )["tableQuery"]
            exported = query_step(
                steps,
                base_url,
                "bounded-export",
                "/api/table-query",
                {
                    "mode": "detail",
                    "tableKey": orders_key,
                    "columns": ["order_no", "product_id", "merchant_code", "amount", "channel"],
                    "sort": [{"field": "order_no", "direction": "asc"}],
                    "limit": 10000,
                    "offset": 0,
                },
                timeout_seconds,
            )["tableQuery"]
            relationship = query_step(
                steps,
                base_url,
                "composite-relationship",
                "/api/relationship-query",
                {
                    "name": "benchmark composite relationship",
                    "leftTableKey": orders_key,
                    "rightTableKey": refunds_key,
                    "fieldMappings": [
                        {"leftField": "order_no", "rightField": "order_no"},
                        {"leftField": "product_id", "rightField": "product_id"},
                        {"leftField": "merchant_code", "rightField": "merchant_code"},
                    ],
                    "relationFilters": [
                        {
                            "side": "right",
                            "field": "status",
                            "operator": "contains",
                            "value": "退款成功",
                            "enabled": True,
                        }
                    ],
                    "preAggregation": {
                        "enabled": True,
                        "side": "right",
                        "groupFields": ["order_no", "product_id", "merchant_code"],
                        "measures": [
                            {"field": "product_refund", "aggregation": "sum", "outputField": "product_refund"}
                        ],
                        "fillUnmatchedWith": 0,
                    },
                    "joinType": "left",
                    "enabled": True,
                    "groupFields": [{"side": "left", "field": "channel"}],
                    "measure": {"side": "right", "field": "product_refund"},
                    "aggregation": "sum",
                    "sortBy": "dimension",
                    "sortDirection": "asc",
                    "limit": 50,
                },
                timeout_seconds,
            )["relationshipQuery"]
            left_duplicate_right_unique = query_step(
                steps,
                base_url,
                "left-duplicate-right-unique",
                "/api/relationship-query",
                {
                    "name": "benchmark left duplicate right unique",
                    "leftTableKey": refunds_key,
                    "rightTableKey": orders_key,
                    "fieldMappings": [
                        {"leftField": "order_no", "rightField": "order_no"},
                        {"leftField": "product_id", "rightField": "product_id"},
                        {"leftField": "merchant_code", "rightField": "merchant_code"},
                    ],
                    "joinType": "left",
                    "enabled": True,
                    "groupFields": [{"side": "left", "field": "status"}],
                    "measure": {"side": "left", "field": "product_refund"},
                    "aggregation": "sum",
                    "sortBy": "dimension",
                    "sortDirection": "asc",
                    "limit": 20,
                },
                timeout_seconds,
            )["relationshipQuery"]
            many_to_many_started = time.perf_counter()
            many_to_many_status, many_to_many_response = request_json_error(
                base_url,
                "/api/relationship-query",
                {
                    "name": "benchmark many to many guard",
                    "leftTableKey": refunds_key,
                    "rightTableKey": refunds_key,
                    "fieldMappings": [{"leftField": "merchant_code", "rightField": "merchant_code"}],
                    "joinType": "left",
                    "enabled": True,
                    "groupFields": [{"side": "left", "field": "status"}],
                    "aggregation": "count",
                    "limit": 20,
                },
                timeout_seconds,
            )
            many_to_many_step = {
                "name": "many-to-many-block",
                "durationMs": round((time.perf_counter() - many_to_many_started) * 1000, 2),
                "status": many_to_many_status,
                "code": many_to_many_response.get("code"),
            }
            steps.append(many_to_many_step)
            widget_step, dashboard_saved = timed_step(
                "save-agent-widget",
                lambda: request_json(
                    base_url,
                    "/api/dashboard-modules",
                    {
                        "dashboardKey": "benchmark-dashboard",
                        "dashboardName": "大数据基准看板",
                        "changeSource": "ai",
                        "widgets": [
                            {
                                "id": "benchmark-agent-widget",
                                "type": "bar",
                                "title": "渠道订单数",
                                "tableKey": orders_key,
                                "dataMode": "table",
                                "dimension": "channel",
                                "aggregation": "count",
                                "valueFormat": "plain",
                                "filters": [],
                            }
                        ],
                        "layout": [{"i": "benchmark-agent-widget", "x": 0, "y": 0, "w": 6, "h": 5}],
                        "filters": [],
                    },
                    timeout_seconds,
                ),
            )
            widget_step["savedWidgets"] = len(dashboard_saved["config"]["dashboardModules"])
            steps.append(widget_step)
            agent_widget = query_step(
                steps,
                base_url,
                "agent-widget-query",
                "/api/table-query",
                {
                    "mode": "aggregate",
                    "tableKey": orders_key,
                    "groupFields": [{"field": "channel"}],
                    "aggregation": "count",
                    "limit": 50,
                },
                timeout_seconds,
            )["tableQuery"]

            first_metric = str(first["metricName"])
            relationship_metric = str(relationship["metricName"])
            left_duplicate_metric = str(left_duplicate_right_unique["metricName"])
            agent_metric = str(agent_widget["metricName"])
            aggregate_total = round(sum(float(row[first_metric] or 0) for row in first["rows"]), 2)
            relationship_total = round(
                sum(float(row[relationship_metric] or 0) for row in relationship["rows"]), 2
            )
            left_duplicate_total = round(
                sum(float(row[left_duplicate_metric] or 0) for row in left_duplicate_right_unique["rows"]), 2
            )
            agent_total = int(sum(int(row[agent_metric] or 0) for row in agent_widget["rows"]))
            correctness = {
                "ordersImported": int(orders_result.get("importedRows") or 0) == size,
                "appendImported": int(append_result.get("importedRows") or 0) == size,
                "mergeProcessed": int(merge_step.get("processedRows") or 0) == size,
                "replaceImported": int(replace_result.get("importedRows") or 0) == size,
                "replaceProtected": bool(replace_import.get("recoverySnapshot")),
                "refundsImported": int(refunds_result.get("importedRows") or 0) == generated["refundRows"],
                "aggregateTotalMatches": abs(aggregate_total - generated["orderAmountTotal"]) < 0.01,
                "cacheResultMatches": first["rows"] == second["rows"] and (second.get("cache") or {}).get("hit") is True,
                "filterCountMatches": int(filtered["filteredRows"]) == generated["channelCounts"]["channel-3"],
                "deepPageBounded": len(deep_page["rows"]) == min(50, size),
                "drilldownCountMatches": int(drilldown["filteredRows"]) == generated["channelCounts"]["channel-5"],
                "exportBounded": len(exported["rows"]) == min(10000, size),
                "relationshipTotalMatches": abs(relationship_total - generated["refundAmountTotal"]) < 0.01,
                "leftDuplicateRightUniqueMatches": abs(left_duplicate_total - generated["refundAmountTotal"]) < 0.01,
                "manyToManyBlocked": many_to_many_status in {400, 409},
                "agentWidgetTotalMatches": agent_total == size,
            }
            if storage_engine == "duckdb":
                query_plans = capture_duckdb_product_query_plans(
                    project_root,
                    database,
                    orders_key,
                    refunds_key,
                )
                correctness["duckdbHashJoinPlan"] = any(
                    item["name"] == "composite-relationship-product-query"
                    and item["usesHashJoin"]
                    for item in query_plans
                )
            if not all(correctness.values()):
                raise AssertionError(f"API benchmark reconciliation failed: {correctness}")
        sizes = workspace_size_breakdown(project_root, source_paths)
        disk_peaks = disk.as_megabytes()
    total_seconds = time.perf_counter() - started
    return {
        "chain": f"product-api-{storage_engine}",
        "storageEngine": storage_engine,
        "rows": size,
        "batchRows": import_batch_rows,
        "run": run,
        "sourceRows": generated["orderRows"] + generated["refundRows"],
        "sourceMB": round(generated["sourceBytes"] / 1024 / 1024, 2),
        "totalSeconds": round(total_seconds, 3),
        "peakWorkingSetMB": memory.peak_mb,
        "workingSetGrowthMB": memory.growth_mb,
        "databaseMB": round(sizes["databaseBytes"] / 1024 / 1024, 2),
        "temporaryWorkspaceMB": round(sizes["temporaryBytes"] / 1024 / 1024, 2),
        "projectWorkspaceMB": round(sizes["projectBytes"] / 1024 / 1024, 2),
        **disk_peaks,
        "budgetSeconds": budget_seconds,
        "withinBudget": total_seconds <= budget_seconds,
        "correctness": correctness,
        "queryPlans": query_plans,
        "steps": steps,
    }


def workspace_size_breakdown(project_root: Path, source_path: Path | list[Path]) -> dict[str, int]:
    # DuckDB spill files are created and unlinked continuously.  Treat a file
    # that disappears between enumeration and stat as a completed temporary,
    # not as a sampler failure that silently freezes the recorded peak.
    files: list[tuple[Path, int]] = []
    for path in project_root.rglob("*"):
        try:
            if path.is_file():
                files.append((path, path.stat().st_size))
        except OSError:
            continue
    total_bytes = sum(size for _path, size in files)
    database_bytes = sum(
        size
        for path, size in files
        if path.suffix.lower() in {".sqlite", ".duckdb"}
        or path.name.endswith((".sqlite-wal", ".sqlite-shm", ".duckdb.wal"))
    )
    source_paths = [source_path] if isinstance(source_path, Path) else list(source_path)
    source_bytes = 0
    for path in source_paths:
        try:
            if path.is_file():
                source_bytes += path.stat().st_size
        except OSError:
            continue
    return {
        "projectBytes": total_bytes,
        "databaseBytes": database_bytes,
        "temporaryBytes": max(0, total_bytes - database_bytes - source_bytes),
    }


def benchmark_excel_api(
    rows: int,
    budget_seconds: float,
    timeout_seconds: float,
    import_batch_rows: int,
    run: int,
    storage_engine: str,
    extension: str,
    target_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    with MemorySampler() as memory, temporary_benchmark_project(f"abcd-xlsx-{rows}-") as project_root:
        database = project_root / "main.sqlite"
        steps: list[dict[str, Any]] = []
        generation_step, generated = timed_step(
            f"generate-{extension}",
            lambda: generate_product_excel(project_root, rows, extension),
        )
        source_path = Path(generated["path"])
        source_mb_exact = int(generated["sourceBytes"]) / 1024 / 1024
        source_mb = round(source_mb_exact, 2)
        generation_step.update({"inputRows": rows, "sourceMB": source_mb})
        add_rows_per_second(generation_step, rows)
        steps.append(generation_step)

        with WorkspaceDiskSampler(project_root, [source_path]) as disk, temporary_dashboard_server(
            project_root,
            database,
            storage_engine=storage_engine,
        ) as base_url:
            with MemorySampler() as import_memory:
                import_step, imported = timed_step(
                    f"import-{extension}-direct",
                    lambda: execute_persistent_import(
                        base_url,
                        source_path,
                        timeout_seconds,
                        execution="direct",
                        action="create",
                        request_prefix=f"benchmark-{storage_engine}-{extension}-{rows}-{run}",
                        unique_fields=["order_no", "product_id", "merchant_code"],
                    ),
                )
            import_result = imported["importResult"]
            imported_rows = int(import_result.get("importedRows") or 0)
            import_step.update(
                {
                    "importedRows": imported_rows,
                    "peakWorkingSetMB": import_memory.peak_mb,
                    "workingSetGrowthMB": import_memory.growth_mb,
                    "uploadBytes": int((imported.get("upload") or {}).get("sizeBytes") or 0),
                }
            )
            add_rows_per_second(import_step, imported_rows)
            steps.append(import_step)
            table_key = str(import_result["tableKey"])

            postprocess_step, _ = timed_step(
                "wait-import-postprocess",
                lambda: wait_import_postprocess(
                    base_url,
                    str(imported["job"]["jobKey"]),
                    timeout_seconds,
                ),
            )
            steps.append(postprocess_step)
            detail = query_step(
                steps,
                base_url,
                "excel-detail-verification",
                "/api/table-query",
                {
                    "mode": "detail",
                    "tableKey": table_key,
                    "columns": ["order_no", "payload"],
                    "sort": [{"field": "order_no", "direction": "asc"}],
                    "limit": 1,
                    "offset": 0,
                },
                timeout_seconds,
            )["tableQuery"]
            aggregate = query_step(
                steps,
                base_url,
                "excel-aggregate-verification",
                "/api/table-query",
                {
                    "mode": "aggregate",
                    "tableKey": table_key,
                    "groupFields": [{"field": "merchant_code"}],
                    "measure": "amount",
                    "aggregation": "sum",
                    "sortBy": "dimension",
                    "sortDirection": "asc",
                    "limit": 200,
                },
                timeout_seconds,
            )["tableQuery"]
            metric_name = str(aggregate["metricName"])
            aggregate_total = round(sum(float(row[metric_name] or 0) for row in aggregate["rows"]), 2)
            first_row = (detail.get("rows") or [{}])[0]
            upload = imported.get("upload") if isinstance(imported.get("upload"), dict) else {}
            correctness = {
                "durableJobSucceeded": str((imported.get("job") or {}).get("status")) == "succeeded",
                "rowsImported": imported_rows == rows,
                "queryRowCountMatches": int(detail.get("totalRows") or 0) == rows,
                "firstRawTextMatches": first_row.get("order_no") == "O000000001"
                and first_row.get("payload") == _excel_payload(1),
                "aggregateTotalMatches": abs(aggregate_total - float(generated["amountTotal"])) < 0.01,
                "singleUploadSizeMatches": int(upload.get("sizeBytes") or 0) == int(generated["sourceBytes"]),
                "uploadDigestPresent": len(str(upload.get("sha256") or "")) == 64,
            }
            if not all(correctness.values()):
                raise AssertionError(f"Excel API benchmark reconciliation failed: {correctness}")
        sizes = workspace_size_breakdown(project_root, source_path)
        disk_peaks = disk.as_megabytes()
    total_seconds = time.perf_counter() - started
    target_mb = float((target_plan or {}).get("requestedMB") or 0)
    return {
        "chain": f"product-api-{storage_engine}-{extension}",
        "storageEngine": storage_engine,
        "fileFormat": extension,
        "macroFreeExtensionCompatibility": bool(generated["macroFreeExtensionCompatibility"]),
        "rows": rows,
        "batchRows": import_batch_rows,
        "run": run,
        "sourceRows": rows,
        "sourceMB": source_mb,
        "requestedSourceMB": target_mb or None,
        "sourceTargetAccuracyPercent": (
            round(source_mb_exact * 100 / target_mb, 2) if target_mb > 0 else None
        ),
        "totalSeconds": round(total_seconds, 3),
        "importSeconds": round(float(import_step["durationMs"]) / 1000, 3),
        "importRowsPerSecond": import_step.get("rowsPerSecond"),
        "peakWorkingSetMB": max(memory.peak_mb, float(import_step["peakWorkingSetMB"])),
        "workingSetGrowthMB": memory.growth_mb,
        "peakImportWorkingSetMB": import_step["peakWorkingSetMB"],
        "importWorkingSetGrowthMB": import_step["workingSetGrowthMB"],
        "databaseMB": round(sizes["databaseBytes"] / 1024 / 1024, 2),
        "temporaryWorkspaceMB": round(sizes["temporaryBytes"] / 1024 / 1024, 2),
        "projectWorkspaceMB": round(sizes["projectBytes"] / 1024 / 1024, 2),
        **disk_peaks,
        "budgetSeconds": budget_seconds,
        "withinBudget": total_seconds <= budget_seconds,
        "targetPlan": dict(target_plan or {}),
        "correctness": correctness,
        "steps": steps,
    }


def summarize_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, int, int | None], list[dict[str, Any]]] = {}
    for item in results:
        key = (str(item["chain"]), int(item["rows"]), item.get("batchRows"))
        grouped.setdefault(key, []).append(item)

    summaries = []
    for (chain, rows, batch_rows), items in grouped.items():
        total_seconds = [float(item["totalSeconds"]) for item in items]
        peak_memory = [float(item["peakWorkingSetMB"]) for item in items]
        correctness_values = [
            all(bool(value) for value in item["correctness"].values())
            for item in items
            if isinstance(item.get("correctness"), dict)
        ]
        steps_by_name: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            for step in item.get("steps") or []:
                steps_by_name.setdefault(str(step["name"]), []).append(step)
        step_summaries = []
        for name, steps in steps_by_name.items():
            durations = [float(step["durationMs"]) for step in steps]
            throughputs = [float(step["rowsPerSecond"]) for step in steps if step.get("rowsPerSecond") is not None]
            step_summaries.append({
                "name": name,
                "durationMedianMs": round(float(median(durations)), 2),
                "durationMinMs": round(min(durations), 2),
                "durationMaxMs": round(max(durations), 2),
                "rowsPerSecondMedian": round(float(median(throughputs)), 2) if throughputs else None,
            })
        summaries.append({
            "chain": chain,
            "rows": rows,
            "batchRows": batch_rows,
            "runs": len(items),
            "totalMedianSeconds": round(float(median(total_seconds)), 3),
            "totalMinSeconds": round(min(total_seconds), 3),
            "totalMaxSeconds": round(max(total_seconds), 3),
            "peakWorkingSetMedianMB": round(float(median(peak_memory)), 2),
            "peakWorkingSetMaxMB": round(max(peak_memory), 2),
            "withinBudget": all(bool(item["withinBudget"]) for item in items),
            "correctnessPassed": all(correctness_values) if correctness_values else None,
            "steps": step_summaries,
        })
    return summaries


def write_reports(payload: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (output_dir / f"large-data-{stamp}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# ABCD 大数据性能基准",
        "",
        f"生成时间：{payload['generatedAt']}",
        "",
        "## 重复结果汇总",
        "",
        "| 链路 | 行数 | 批大小 | 轮次 | 中位数 s | 最小 s | 最大 s | 峰值内存上限 MB | 正确性 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|:---:|",
    ]
    for item in payload["summaries"]:
        correctness = item["correctnessPassed"]
        lines.append(
            f"| {item['chain']} | {item['rows']:,} | {item.get('batchRows') or '-'} | {item['runs']} | "
            f"{item['totalMedianSeconds']:.3f} | {item['totalMinSeconds']:.3f} | {item['totalMaxSeconds']:.3f} | "
            f"{item['peakWorkingSetMaxMB']:.2f} | {'通过' if correctness is True else '-' if correctness is None else '失败'} |"
        )
    lines.extend([
        "",
        "## 原始轮次",
        "",
        "| 链路 | 格式 | 行数 | 批大小 | 轮次 | 源文件 MB | 总耗时 s | 峰值工作集 MB | 工作集增长 MB | 峰值临时空间 MB | 数据库 MB | 预算内 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|",
    ])
    for item in payload["results"]:
        lines.append(
            f"| {item['chain']} | {item.get('fileFormat', '-')} | {item['rows']:,} | "
            f"{item.get('batchRows', '-')} | {item.get('run', '-')} | {item.get('sourceMB', '-')} | "
            f"{item['totalSeconds']:.3f} | "
            f"{item['peakWorkingSetMB']:.2f} | {item['workingSetGrowthMB']:.2f} | "
            f"{item.get('peakTemporaryWorkspaceMB', item.get('temporaryWorkspaceMB', '-'))} | {item['databaseMB']:.2f} | "
            f"{'是' if item['withinBudget'] else '否'} |"
        )
    (output_dir / f"large-data-{stamp}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_sizes(value: str) -> list[int]:
    sizes = [int(item.strip()) for item in value.split(",") if item.strip()]
    if not sizes or any(item < 1 for item in sizes):
        raise ValueError("--sizes 必须包含正整数")
    return sizes


def parse_batch_rows(value: str) -> list[int]:
    batch_rows = [int(item.strip()) for item in value.split(",") if item.strip()]
    if not batch_rows or any(item < 1 for item in batch_rows):
        raise ValueError("--import-batch-rows 必须包含正整数")
    return list(dict.fromkeys(batch_rows))


def parse_storage_engines(value: str) -> list[str]:
    engines = [item.strip().lower() for item in value.split(",") if item.strip()]
    if not engines or any(item != "duckdb" for item in engines):
        raise ValueError("--storage-engines 只支持 duckdb")
    return list(dict.fromkeys(engines))


def main() -> int:
    parser = argparse.ArgumentParser(description="ABCD repeatable DuckDB product API performance benchmark")
    parser.add_argument("--sizes", default="100000,1000000,5000000")
    parser.add_argument("--mode", choices=("sql", "api", "both", "xlsx"), default="both")
    parser.add_argument("--storage-engines", default="duckdb")
    parser.add_argument("--budget-seconds-per-million", type=float, default=90)
    parser.add_argument("--request-timeout-seconds", type=float, default=180)
    parser.add_argument(
        "--import-batch-rows",
        default="5000",
        help="保留历史报告的批大小分组值。暂存导入使用 DuckDB 集合写入。",
    )
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output-dir", default=str(ROOT / "tmp" / "performance"))
    parser.add_argument(
        "--xlsx-rows",
        type=int,
        default=0,
        help="显式启用 Excel 产品导入基准的数据行数；0 表示不运行",
    )
    parser.add_argument(
        "--xlsx-target-mb",
        type=float,
        default=0,
        help="按压缩后近似文件大小估算 Excel 数据行；与 --xlsx-rows 互斥",
    )
    parser.add_argument(
        "--xlsx-format",
        choices=("xlsx", "xlsm"),
        default="xlsx",
        help="xlsm 使用不含宏的扩展名兼容夹具，不伪造 VBA 项目",
    )
    args = parser.parse_args()
    fixture_root = ROOT / "tmp"
    if fixture_root.resolve() != fixture_root:
        raise ValueError("基准夹具目录不能指向仓库外部")
    fixture_root.mkdir(exist_ok=True)
    tempfile.tempdir = str(fixture_root)
    sizes = parse_sizes(args.sizes)
    batch_rows_values = parse_batch_rows(args.import_batch_rows)
    storage_engines = parse_storage_engines(args.storage_engines)
    if args.repeats < 1:
        raise ValueError("--repeats 必须是正整数")
    if args.xlsx_rows < 0 or args.xlsx_target_mb < 0:
        raise ValueError("--xlsx-rows 和 --xlsx-target-mb 不能为负数")
    if args.xlsx_rows and args.xlsx_target_mb:
        raise ValueError("--xlsx-rows 与 --xlsx-target-mb 只能选择一个")
    xlsx_enabled = args.xlsx_rows > 0 or args.xlsx_target_mb > 0
    if args.mode == "xlsx" and not xlsx_enabled:
        raise ValueError("--mode xlsx 必须显式提供 --xlsx-rows 或 --xlsx-target-mb")
    if xlsx_enabled and args.mode == "sql":
        raise ValueError("Excel 基准必须走产品 API；请使用 --mode xlsx、api 或 both")
    xlsx_target_plan: dict[str, Any] = {}
    xlsx_rows = int(args.xlsx_rows or 0)
    if args.xlsx_target_mb > 0:
        with temporary_benchmark_project("abcd-xlsx-calibration-") as calibration_directory:
            xlsx_target_plan = estimate_excel_rows_for_target(
                calibration_directory,
                float(args.xlsx_target_mb),
                args.xlsx_format,
            )
        xlsx_rows = int(xlsx_target_plan["rows"])
    if xlsx_rows > EXCEL_MAX_DATA_ROWS:
        raise ValueError(
            f"--xlsx-rows 最大为 {EXCEL_MAX_DATA_ROWS:,}；表头占用 1 行，"
            f"单工作表上限为 {EXCEL_MAX_WORKSHEET_ROWS:,} 行"
        )
    results: list[dict[str, Any]] = []
    for size in sizes:
        budget = max(
            MINIMUM_END_TO_END_BUDGET_SECONDS,
            args.budget_seconds_per_million * size / 1_000_000,
        )
        if args.mode in {"sql", "both"}:
            results.append(benchmark_sql(size, budget))
        if args.mode in {"api", "both"}:
            for storage_engine in storage_engines:
                for batch_rows in batch_rows_values:
                    for run in range(1, args.repeats + 1):
                        results.append(
                            benchmark_api(
                                size,
                                budget,
                                args.request_timeout_seconds,
                                batch_rows,
                                run,
                                storage_engine,
                            )
                        )
    if xlsx_enabled and args.mode in {"api", "both", "xlsx"}:
        xlsx_budget = max(
            MINIMUM_END_TO_END_BUDGET_SECONDS,
            args.budget_seconds_per_million * xlsx_rows / 1_000_000,
        )
        for storage_engine in storage_engines:
            for batch_rows in batch_rows_values:
                for run in range(1, args.repeats + 1):
                    results.append(
                        benchmark_excel_api(
                            xlsx_rows,
                            xlsx_budget,
                            args.request_timeout_seconds,
                            batch_rows,
                            run,
                            storage_engine,
                            args.xlsx_format,
                            xlsx_target_plan,
                        )
                    )
    payload = {
        "ok": all(item["withinBudget"] for item in results),
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mode": args.mode,
        "storageEngines": storage_engines,
        "xlsx": {
            "enabled": xlsx_enabled,
            "format": args.xlsx_format,
            "rows": xlsx_rows,
            "targetPlan": xlsx_target_plan,
            "worksheetRowLimit": EXCEL_MAX_WORKSHEET_ROWS,
        },
        "repeats": args.repeats,
        "summaries": summarize_results(results),
        "results": results,
    }
    write_reports(payload, Path(args.output_dir))
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Exercise the operating-metrics contract against seven local synthetic exports."""
import json
import math
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import apparel_metrics as apparel
import apparel_followup
import apparel_tracking
import dashboard_server as server
import decision_review
from apparel_metrics import REQUIRED_COLUMNS, build_apparel_metrics, build_apparel_review, read_snapshot_dates
from bi_cli import validate_config
from scripts.lib.regression_fixtures import create_module_table_from_upload, iter_fastexcel_rows
from operation_runtime import OperationRegistry
from runtime_dependencies import load_duckdb
from sqlite_helpers import quote_identifier, table_columns
from storage_engine import WorkspaceStorageDescriptor
from workspace_bootstrap import create_empty_workspace_database
from workspace_database import workspace_database

FIXTURE = ROOT / "scripts/fixtures/apparel_metrics.json"
FILES = {
    "skuMaster": "skus",
    "salesOutboundHeader": "outbound_headers",
    "salesOutboundItem": "outbound_items",
    "aftersalesHeader": "aftersales_headers",
    "aftersalesItem": "aftersales_items",
    "inventoryMovement": "inventory_movements",
    "inventorySnapshot": "inventory_snapshots",
}


def write_synthetic_workbook(directory: Path, stem: str) -> Path:
    from openpyxl import Workbook

    rows = json.loads(FIXTURE.read_text("utf-8"))["tables"][stem]
    workbook = Workbook()
    for row in rows:
        workbook.active.append([
            datetime.fromisoformat(x) if isinstance(x, str) and len(x) == 19 and x[10] == "T" and x[:4].isdigit() else x
            for x in row
        ])
    path = directory / f"jushuitan_metric_{stem}_synthetic.xlsx"
    workbook.save(path)
    return path


def make_fixture(directory):
    db = directory / "analysis.duckdb"
    load_duckdb(ROOT).connect(str(db)).close()
    descriptor = WorkspaceStorageDescriptor("duckdb", db, "apparel-owner", "analysis")
    bindings = {}
    with workspace_database(descriptor, purpose="apparel-fixture", project_root=ROOT) as conn:
        conn.execute('CREATE TABLE "应用导航" ("模块类型" VARCHAR, "数据表键" VARCHAR)')
        for role, stem in FILES.items():
            copy = write_synthetic_workbook(directory, stem)
            rows = [item for _, item in iter_fastexcel_rows(Path(copy))]
            key = f"test_{stem}"
            bindings[role] = key
            columns = ", ".join(f"{quote_identifier(k)} VARCHAR" for k in rows[0])
            conn.execute(f'CREATE TABLE "{key}" ({columns})')
            params = ", ".join("?" for _ in rows[0])
            conn.executemany(f'INSERT INTO "{key}" VALUES ({params})', [tuple(item.values()) for item in rows])
            conn.execute('INSERT INTO "应用导航" VALUES (?, ?)', ("table", key))
        conn.commit()
    return descriptor, bindings


def check(actual, expected, path=""):
    if isinstance(expected, dict):
        for key, value in expected.items():
            assert key in actual, (path, key)
            check(actual[key], value, f"{path}.{key}")
    elif isinstance(expected, (int, float)):
        tolerance = 0.0001 if path.endswith(("Rate", "Ratio")) else 0.01 if path.endswith(("Cost", "Amount")) else 0
        assert type(actual) in (int, float) and math.isclose(actual, expected, abs_tol=tolerance, rel_tol=0), (path, actual, expected)
    else:
        assert actual == expected, (path, actual, expected)


def expect_error(run, reason):
    try:
        run()
    except ValueError as error:
        assert reason in str(error), str(error)
    else:
        raise AssertionError(f"应阻止计算，预期提示 {reason}")


def check_snapshot_dates(db, key):
    for invalid in ("应用导航", "not_registered", f"main.{key}", [key], None):
        expect_error(lambda: read_snapshot_dates(db, invalid), "业务表")
    expect_error(lambda: read_snapshot_dates(db, "test_skus"), "snapshot_date")
    db.execute("BEGIN TRANSACTION")
    db.execute("CREATE TABLE hidden_snapshots AS SELECT * FROM test_inventory_snapshots")
    expect_error(lambda: read_snapshot_dates(db, "hidden_snapshots"), "业务表")
    db.execute("ALTER TABLE test_inventory_snapshots DROP COLUMN currency")
    expect_error(lambda: read_snapshot_dates(db, key), "currency")
    db.rollback()

    # The picker reports actual dates, including gaps, and never suggests a
    # complete period just because both endpoints exist.
    db.execute("""UPDATE test_inventory_snapshots SET snapshot_date =
        CASE row_no WHEN 1 THEN '2026-06-30 16:00:00+00'
                    WHEN 2 THEN '2026-07-01 00:00:00+08:00'
                    WHEN 3 THEN '2026-06-10'
                    WHEN 4 THEN NULL
                    WHEN 5 THEN 'infinity'
                    WHEN 6 THEN '0000-01-01'
                    ELSE 'invalid' END
        FROM (SELECT snapshot_id, row_number() OVER (ORDER BY snapshot_id) AS row_no FROM test_inventory_snapshots) s
        WHERE test_inventory_snapshots.snapshot_id = s.snapshot_id""")
    size = db.execute("SELECT COUNT(*) FROM test_inventory_snapshots").fetchone()[0]
    assert read_snapshot_dates(db, key) == {
        "dates": ["2026-06-10", "2026-07-01"], "totalDays": 2, "invalidRows": size - 3,
    }
    db.execute("UPDATE test_inventory_snapshots SET snapshot_date = NULL")
    assert read_snapshot_dates(db, key) == {"dates": [], "totalDays": 0, "invalidRows": size}
    db.execute("""INSERT INTO test_inventory_snapshots
        SELECT s.* REPLACE ('day' || i AS snapshot_id, CAST(DATE '2024-01-01' + i::INT AS VARCHAR) AS snapshot_date)
        FROM (SELECT * FROM test_inventory_snapshots LIMIT 1) s CROSS JOIN range(405) AS days(i)""")
    assert read_snapshot_dates(db, key) == {
        "dates": [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(5, 405)],
        "totalDays": 405, "invalidRows": size,
    }
    db.execute("DELETE FROM test_inventory_snapshots")
    assert read_snapshot_dates(db, key) == {"dates": [], "totalDays": 0, "invalidRows": 0}
    db.rollback()


def check_excluded_values(db, calculate, expected):
    # Keep exact business predicates. Similar spellings must not silently
    # remove eligible-looking rows or promote them into a completed status.
    refund_id, amount = db.execute("""SELECT h.as_id, SUM(i.actual_refund::DOUBLE)
        FROM test_aftersales_headers h JOIN test_aftersales_items i USING (as_id)
        WHERE h.status = 'Confirmed' AND h.type = '退货退款' AND i.actual_refund::DOUBLE > 0
        GROUP BY h.as_id ORDER BY h.as_id LIMIT 1""").fetchone()
    db.execute("UPDATE test_aftersales_headers SET status='CONFIRMED' WHERE as_id=?", [refund_id])
    result = calculate()
    assert result["metrics"]["netSalesAmount"] == expected["netSalesAmount"] + amount
    assert len(result["diagnostics"]) == 1
    assert all(term in result["diagnostics"][0] for term in ("售后单头", "1 行", "status", "Confirmed", "未计入"))
    db.rollback()

    db.execute("""UPDATE test_outbound_headers SET status='CONFIRMED' WHERE io_id IN (
        SELECT o.io_id FROM test_outbound_items o JOIN test_aftersales_items a USING (outer_oi_id, sku_id)
        WHERE a.as_id=?)""", [refund_id])
    expect_error(calculate, "销售出库单头有 1 行 status")
    db.rollback()

    for table in ("test_outbound_headers", "test_aftersales_headers"):
        db.execute(f"UPDATE {table} SET status='已确认' WHERE status='Confirmed'")
    result = calculate()
    assert result["metrics"]["validCompletedSalesLines"] == 0
    assert result["metrics"]["successfulReturnLines"] == 0
    assert any("销售出库单头" in hint and "已确认" in hint for hint in result["diagnostics"])
    db.rollback()

    db.execute("UPDATE test_skus SET item_type='Normal' WHERE item_type='normal' AND enabled='1'")
    result = calculate()
    assert result["metrics"]["dynamicSalesRate"] is None
    assert any("SKU 主数据" in hint and "item_type" in hint for hint in result["diagnostics"])
    db.rollback()

    for change, field, target in [
        ("SET type='PurchaseInBound' WHERE type='PurchaseInbound'", "type", "PurchaseInbound"),
        ("SET status='confirmed' WHERE type='PurchaseInbound'", "status", "Confirmed"),
        ("SET type='transferout' WHERE type='TransferOut'", "type", "TransferOut"),
        ("SET type='openingavailable' WHERE type='OpeningAvailable'", "type", "OpeningAvailable"),
    ]:
        db.execute("UPDATE test_inventory_movements " + change)
        result = calculate()
        assert any(all(text in hint for text in ("库存变动", field, target, "行", "未计入")) for hint in result["diagnostics"])
        if "PurchaseInbound" in change:
            assert result["metrics"]["companyExternalValidInboundQty"] == 0
            assert result["metrics"]["companySellThroughDenominator"] == expected["companyOpeningAvailableQty"]
        db.rollback()

    # Disabled, canceled, pending, invalid-for-external and out-of-window
    # records can legitimately be absent from the operating totals.
    db.execute("UPDATE test_skus SET item_type='Normal' WHERE enabled='0'")
    db.execute("UPDATE test_outbound_headers SET status='CANCELLED' WHERE status='Cancelled'")
    db.execute("UPDATE test_inventory_movements SET is_external_valid='0', type='PurchaseInBound' WHERE type='PurchaseInbound'")
    db.execute("UPDATE test_inventory_movements SET status='WaitConfirm' WHERE type='TransferOut'")
    db.execute("UPDATE test_aftersales_headers SET status='confirmed', modified='2010-01-01' WHERE status='Confirmed'")
    assert not calculate()["diagnostics"]
    db.rollback()


def check_inventory_evidence(db, calculate, expected, start, end):
    warehouse, other = sorted(expected["warehouseDrilldown"])
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    arrival = first + timedelta(days=9)

    def add_sku():
        db.execute("""INSERT INTO test_skus SELECT * REPLACE ('late-sku' AS sku_id)
                      FROM test_skus LIMIT 1""")

    def receive(key):
        add_sku()
        db.execute("""INSERT INTO test_inventory_movements
            SELECT * REPLACE ('late-receipt' AS ioi_id, 'late-sku' AS sku_id, ? AS wms_co_id,
                              ? AS modified, '30' AS qty)
            FROM test_inventory_movements
            WHERE type='PurchaseInbound' AND status='Confirmed' AND is_external_valid='1' LIMIT 1""",
                   [key, arrival.isoformat()])

    def check_gap(key):
        report = calculate()
        metrics = report["metrics"]
        for field in ("stockSalesRatio", "inventoryTurnoverRate", "endingAvailableInventoryQty", "averageInventoryCost"):
            assert metrics[field] is None, field
        assert metrics["warehouseDrilldown"][key]["endingAvailableInventoryQty"] is None
        check(metrics["warehouseDrilldown"][other], expected["warehouseDrilldown"][other])
        assert any("库存快照缺失" in text for text in report["diagnostics"])
        return metrics

    # The purchase is still counted once at company level, even when the entire
    # warehouse or just the purchased SKU is absent from the snapshot feed.
    for key in ("late-warehouse", warehouse):
        receive(key)
        missing = check_gap(key)
        assert missing["companyExternalValidInboundQty"] == expected["companyExternalValidInboundQty"] + 30
        assert missing["netSalesQty"] == expected["netSalesQty"]
        db.execute("""INSERT INTO test_inventory_snapshots
            SELECT * REPLACE ('late-ending' AS snapshot_id, 'late-sku' AS sku_id, ? AS wms_co_id,
                              'Available' AS status, '30' AS qty, '60' AS cost_amount)
            FROM test_inventory_snapshots WHERE snapshot_date::DATE = ? LIMIT 1""", [key, last])
        restored = calculate()["metrics"]
        assert restored["endingAvailableInventoryQty"] == expected["endingAvailableInventoryQty"] + 30
        if key != warehouse:
            assert restored["openingInventoryCost"] is None and restored["averageInventoryCost"] is None
            db.rollback()

    # For an existing warehouse only post-arrival days need this SKU. A missing
    # day after arrival falls back to the two complete boundaries, never to zero.
    assert restored["openingInventoryCost"] == expected["openingInventoryCost"]
    assert restored["averageInventoryCost"] == expected["averageInventoryCost"] + 30
    db.execute("""INSERT INTO test_inventory_snapshots
        SELECT s.* REPLACE (s.snapshot_id || d::VARCHAR AS snapshot_id, d::VARCHAR AS snapshot_date)
        FROM test_inventory_snapshots s CROSS JOIN generate_series(?::DATE, ?::DATE - 1, INTERVAL 1 DAY) AS days(d)
        WHERE s.snapshot_date::DATE = ? AND (s.sku_id <> 'late-sku' OR d::DATE >= ?)""", [first, last, last, arrival])
    complete = calculate()
    assert complete["definition"]["averageInventoryMethod"] == "逐日平均"
    extra = 60 * ((last - arrival).days + 1) / ((last - first).days + 1)
    assert math.isclose(complete["metrics"]["averageInventoryCost"], expected["endingInventoryCost"] + extra)
    db.execute("DELETE FROM test_inventory_snapshots WHERE sku_id='late-sku' AND snapshot_date::DATE=?", [arrival])
    assert calculate()["definition"]["averageInventoryMethod"] == "期初与期末均值"
    db.rollback()

    receive(warehouse)
    for update in ("status='WaitConfirm'", "status='Confirmed', is_external_valid='0'",
                   "is_external_valid='1', qty='0'", "qty='30', modified='2999-01-01'"):
        db.execute(f"UPDATE test_inventory_movements SET {update} WHERE ioi_id='late-receipt'")
        assert calculate()["metrics"]["endingAvailableInventoryQty"] == expected["endingAvailableInventoryQty"]
    db.rollback()

    add_sku()
    db.execute("""INSERT INTO test_outbound_items
        SELECT i.* REPLACE ('late-line' AS ioi_id, 'late-order' AS outer_oi_id, 'late-sku' AS sku_id)
        FROM test_outbound_items i JOIN test_outbound_headers h USING (io_id)
        WHERE h.wms_co_id=? AND h.type='销售出库' AND h.status='Confirmed' AND h.is_delivery='1' LIMIT 1""", [warehouse])
    assert check_gap(warehouse)["netSalesQty"] > expected["netSalesQty"]
    db.rollback()


def check_daily_cost(db, bindings, start, end, expected):
    day = "2026-06-28"  # A day with a confirmed return.
    db.execute("UPDATE test_inventory_snapshots SET snapshot_date=? WHERE snapshot_date::DATE=?::DATE", [day, end])
    report = build_apparel_metrics(db, bindings, day, day)
    m = report["metrics"]
    assert m["netSalesCost"] == -210 and m["endingInventoryCost"] == expected["endingInventoryCost"]
    assert m["openingInventoryCost"] is None and m["averageInventoryCost"] is None
    assert m["inventoryTurnoverRate"] is None and any("库存成本" in msg for msg in report["diagnostics"])
    db.execute("""UPDATE test_inventory_snapshots SET snapshot_date='2026-06-27'
                  WHERE snapshot_date::DATE=?::DATE - 1""", [start])
    report = build_apparel_metrics(db, bindings, day, day)
    assert report["definition"]["averageInventoryMethod"] == "期初与期末均值"
    assert report["metrics"]["averageInventoryCost"] == expected["averageInventoryCost"]
    assert report["metrics"]["inventoryTurnoverRate"] == -210 / expected["averageInventoryCost"]
    db.rollback()


def check_product_import(directory, baseline):
    descriptor = WorkspaceStorageDescriptor("duckdb", directory / "imported.duckdb", "apparel-owner", "imported")
    create_empty_workspace_database(descriptor)
    bindings = {}
    with (
        patch("bi_metadata.LLM_PROJECT_ROOT", directory),
        patch("llm_config_registry.environment_api_key", return_value=("", "")),
        workspace_database(descriptor, purpose="apparel-upload", project_root=ROOT) as db,
    ):
        for role, stem in FILES.items():
            path = directory / f"jushuitan_metric_{stem}_synthetic.xlsx"
            receipt = create_module_table_from_upload(
                path.name, path, connection=db, user_workspace_key=descriptor.user_workspace_key,
                workspace_key=descriptor.workspace_key, request_key=f"apparel-import-{role}",
            )
            bindings[role] = receipt["tableKey"]
            assert receipt["importedRows"] == baseline["rowCounts"][role]
            assert "id" in table_columns(db, bindings[role])
        errors, _ = validate_config(db)
        assert not errors, errors
        db.commit()
    with workspace_database(descriptor, read_only=True, purpose="apparel-recheck", project_root=ROOT) as db:
        period = baseline["analysisWindow"]
        imported = build_apparel_metrics(db, bindings, period["start"], period["end"])
        assert not imported["diagnostics"] and imported["rowCounts"] == baseline["rowCounts"]
        check(imported["metrics"], baseline["expected"])
    check_handler(descriptor, bindings, baseline)


def check_handler(descriptor, bindings, baseline):
    class Handler:
        begin_request_operation = server.DashboardHandler.begin_request_operation
        send_operation_error = server.DashboardHandler.send_operation_error

        def request_actor(self):
            return "fixture-viewer"

        def request_role(self):
            return "viewer"

        def read_json_body(self):
            return self.body

        def send_json(self, body, status=200):
            self.response = (body, status)

    def request(body, key):
        handler = Handler()
        handler.headers = {"X-BI-Operation-Key": key}
        handler.body = body
        server.DashboardHandler.query_apparel_metrics(handler)
        return handler.response

    def during_update(db, **kwargs):
        assert db.read_only and db.in_transaction and db.descriptor == descriptor
        table = quote_identifier(bindings["salesOutboundItem"])
        db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        with workspace_database(descriptor, purpose="apparel-concurrent-write", project_root=ROOT) as writer:
            writer.execute(f"UPDATE {table} SET amount = CAST(amount AS DECIMAL(20,2)) + 1")
            writer.commit()
        return build_apparel_metrics(db, **kwargs)

    tokens = [(ctx, ctx.set(value)) for ctx, value in (
        (server.ACTIVE_USER_WORKSPACE_KEY, descriptor.user_workspace_key),
        (server.ACTIVE_WORKSPACE_KEY, descriptor.workspace_key),
        (server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR, descriptor),
    )]
    try:
        with patch.object(server, "OPERATION_REGISTRY", OperationRegistry()):
            roles, status = request({"describe": True}, "describe")
            assert status == 200 and {r["key"]: tuple(r["fields"]) for r in roles["roles"]} == REQUIRED_COLUMNS
            period = baseline["analysisWindow"]
            payload = {"bindings": bindings, "start": period["start"], "end": period["end"]}
            selection = {"snapshotTable": bindings["inventorySnapshot"]}
            calendar, status = request(selection, "snapshot-days")
            assert status == 200, calendar
            assert calendar["operation"]["userWorkspaceKey"] == descriptor.user_workspace_key
            assert calendar["operation"]["workspaceKey"] == descriptor.workspace_key
            assert calendar["dates"] == [
                (date.fromisoformat(period["start"]) - timedelta(days=1)).isoformat(), period["end"],
            ]
            assert calendar["totalDays"] == 2 and calendar["invalidRows"] == 0
            assert request({"snapshotTable": "应用导航"}, "invalid-calendar")[1] == 400
            assert request({"snapshotTable": bindings["skuMaster"]}, "wrong-role")[1] == 400
            assert request({**selection, **payload}, "mixed-calendar")[1] == 400
            assert request({**selection, "workspaceKey": "other"}, "other-calendar")[1] == 400
            with patch.object(server, "build_apparel_metrics", during_update):
                report, status = request(payload, "before-update")
            assert status == 200, report
            check(report["metrics"], baseline["expected"])
            assert report["operation"]["userWorkspaceKey"] == descriptor.user_workspace_key
            assert report["operation"]["workspaceKey"] == descriptor.workspace_key
            after, status = request(payload, "after-update")
            assert status == 200 and after["metrics"]["grossSalesAmount"] == (
                report["metrics"]["grossSalesAmount"] + report["metrics"]["validCompletedSalesLines"]
            )
            assert request({**payload, "workspaceKey": "other"}, "invalid-scope")[1] == 400
            assert request({**payload, "bindings": {}}, "missing-roles")[1] == 400
            with patch.object(apparel, "_shanghai_today", return_value=date(2026, 7, 1)):
                check_review_handler(request, descriptor, payload, selection)
            assert not server.OPERATION_REGISTRY.has_active_work()
    finally:
        for ctx, token in reversed(tokens):
            ctx.reset(token)


def check_review_handler(request, descriptor, manual, selection):
    bindings = manual["bindings"]
    payload = {"bindings": bindings, "review": "latest"}
    for i, invalid in enumerate([
        {**payload, "review": mode} for mode in (None, [], True, "month")
    ] + [
        {**payload, "asOf": value} for value in (None, 1, "", "20260630", "2026-06-31", "2026-07-01", "2026-07-02",
                                                 "2026-06-29")
    ] + [
        {**payload, "reviewRevision": revision} for revision in (None, 1, " ", "stale")
    ] + [
        {**payload, "review": "yesterday", "asOf": manual["end"]},
        {**payload, "review": "last7", "asOf": manual["end"]},
        {**payload, "bindings": {}}, {**payload, "bindings": {**bindings, "inventorySnapshot": "应用导航"}},
        {**payload, "bindings": {**bindings, "skuMaster": bindings["inventorySnapshot"]}},
        {**payload, "workspaceKey": "other"}, {**payload, "userWorkspaceKey": "other"},
        {**selection, "reviewRevision": "stale"}, {**manual, "reviewRevision": "stale"},
        {**payload, **selection}, {**payload, **manual}, {"review": "latest"}, {"asOf": manual["end"]},
    ]):
        error, status = request(invalid, f"bad-review-{i}")
        assert status == 400 and "error" in error, (invalid, error)

    exact, status = request({**payload, "asOf": manual["end"]}, "exact-review")
    assert status == 200 and exact["review"]["asOf"] == manual["end"]
    assert exact["operation"]["result"]["previousWindow"] == exact["previous"]["analysisWindow"]
    assert exact["operation"]["result"]["review"] == exact["review"]
    assert exact["operation"]["userWorkspaceKey"] == descriptor.user_workspace_key
    assert exact["operation"]["workspaceKey"] == descriptor.workspace_key
    assert "operation" not in exact["previous"] and "review" not in exact["previous"]

    evidence = dict(bindings=bindings, evidence=exact["decision"]["evidence"], metric="netSalesAmount")
    for metric, amount in (("refundAmount", 1200), ("netSalesQty", 81)):
        trend, status = request({**evidence, "metric": metric, "action": "trend", "days": 30}, "trend-" + metric)
        assert status == 200 and trend["current"] == amount and trend["prior"] is None, trend
        assert trend["currentDays"] == 12 and trend["reason"] == "日期覆盖不足" and trend["delta"] is None
        assert len(trend["points"]) == 30 and trend["points"][-1]["day"] == "2026-06-30"
    day = dict(**evidence, action="records", period="day", day="2026-06-28", path=[], page=1)
    page, status = request(day, "return-lines")
    assert status == 200 and page["total"] == 1 and page["value"] == -420, page
    assert page["rows"][0]["detail"] == "JST-ASI-005" and page["rows"][0]["original"] == "DOUYIN-OI-0016"
    assert "rows" not in page["operation"]["result"] and "evidence" not in page["operation"]["result"]
    assert request({**day, "day": "2026-07-01"}, "future-day")[1] == 400
    assert request({**day, "day": "2026-05-01"}, "outside-trend")[1] == 400
    assert request({**day, "path": [None, None, "missing"]}, "not-a-host-source")[1] == 400

    # A concurrent update between periods must not leak into the comparison.
    weekly = {**payload, "review": "last7"}
    before, status = request(weekly, "week-before")
    assert status == 200, before
    period_report = apparel._period_report
    reads = []

    def update_after_first(db, *args, **kwargs):
        assert db.read_only and db.in_transaction and db.descriptor == descriptor
        reads.append(db)
        result = period_report(db, *args, **kwargs)
        if len(reads) == 1:
            table = quote_identifier(bindings["salesOutboundItem"])
            with workspace_database(descriptor, purpose="review-concurrent-write", project_root=ROOT) as writer:
                writer.execute(f"UPDATE {table} SET amount = CAST(amount AS DECIMAL(20,2)) + 10")
                writer.commit()
        return result

    with patch.object(apparel, "_period_report", update_after_first):
        during, status = request(weekly, "week-during")
    assert status == 200 and len(reads) == 2 and reads[0] is reads[1], during
    after, status = request(weekly, "week-after")
    assert status == 200, after
    assert request(day, "changed-even-if-date-has-no-edit")[1] == 400
    split = dict(bindings=bindings, evidence=after["decision"]["evidence"], metric="netSalesAmount",
                 action="split", path=[], page=1)
    shops, status = request(split, "week-by-shop")
    assert status == 200 and shops["current"] == after["metrics"]["netSalesAmount"], shops
    assert all(row["delta"] is None for row in shops["rows"]) and shops["gap"] is None
    sku, status = request({**split, "path": [shops["rows"][0]["key"]]}, "week-by-sku")
    assert status == 200 and sku["dimension"] == "商品" and sku["next"] is None
    for original, concurrent, updated in [(before, during, after),
                                          (before["previous"], during["previous"], after["previous"])]:
        assert concurrent["metrics"] == original["metrics"]
        delta = 10 * original["metrics"]["validCompletedSalesLines"]
        assert delta > 0 and updated["metrics"]["grossSalesAmount"] == original["metrics"]["grossSalesAmount"] + delta

    def cancel_after_first(db, *args, **kwargs):
        result = period_report(db, *args, **kwargs)
        server.OPERATION_REGISTRY.cancel(descriptor.user_workspace_key, descriptor.workspace_key, "cancel-review",
                                         actor="fixture-viewer", role="viewer")
        return result

    with patch.object(apparel, "_period_report", side_effect=cancel_after_first) as calculate:
        canceled, status = request(weekly, "cancel-review")
    assert status == 409 and canceled["code"] == "OPERATION_CANCELED" and calculate.call_count == 1, canceled
    assert "metrics" not in canceled and "previous" not in canceled


def check_review_dates(db, bindings):
    with patch.object(apparel, "_shanghai_today", return_value=date(2026, 7, 4)):
        latest = build_apparel_review(db, bindings, "latest")
        assert latest["review"] == {
            "mode": "latest", "today": "2026-07-04", "asOf": "2026-06-30", "days": 1, "lagDays": 3,
            "latestSnapshot": "2026-06-30", "hasActivity": False, "previousHasActivity": False,
        }
        assert "落后" in latest["diagnostics"][0] and "3 天" in latest["diagnostics"][0]
        assert latest["previous"]["analysisWindow"] == {"start": "2026-06-29", "end": "2026-06-29", "inclusive": True}
        for mode in ("yesterday", "last7"):
            current = build_apparel_review(db, bindings, mode)
            assert current["review"]["asOf"] == "2026-07-03" and current["review"]["lagDays"] == 0
            assert current["metrics"]["endingAvailableInventoryQty"] is None
            assert current["diagnostics"][0] == latest["diagnostics"][0]
        replay = build_apparel_review(db, bindings, "latest", as_of="2026-05-31")
        assert replay["review"]["asOf"] == "2026-05-31" and replay["review"]["lagDays"] == 33
        assert replay["review"]["latestSnapshot"] == "2026-06-30"
        assert replay["metrics"]["last30NetSalesQty"] is None and replay["metrics"]["stockSalesRatio"] is None
        assert replay["metrics"]["warehouseDrilldown"] and all(
            row["netSalesQty"] is None and row["stockSalesRatio"] is None
            for row in replay["metrics"]["warehouseDrilldown"].values()
        )

    # A UTC timestamp at 16:00 is already today in Shanghai. More than 400
    # later days must not displace the real last completed day.
    with patch.object(apparel, "_shanghai_today", return_value=date(2026, 7, 1)):
        db.execute("""INSERT INTO test_inventory_snapshots
            SELECT s.* REPLACE ('future' || i AS snapshot_id, (DATE '2026-07-01' + i::INT)::VARCHAR AS snapshot_date)
            FROM (SELECT * FROM test_inventory_snapshots LIMIT 1) s CROSS JOIN range(1, 405) AS days(i)""")
        db.execute("""UPDATE test_inventory_snapshots SET snapshot_date = '2026-06-30T16:00:00Z'
                      WHERE snapshot_date::DATE = '2026-06-30'""")
        assert build_apparel_review(db, bindings, "latest")["review"]["asOf"] == "2026-05-31"
        expect_error(lambda: build_apparel_review(db, bindings, "latest", as_of="2026-06-30"), "没有库存快照")
        db.execute("DELETE FROM test_inventory_snapshots WHERE snapshot_date::DATE = '2026-05-31'")
        expect_error(lambda: build_apparel_review(db, bindings, "latest"), "没有已结束日期的库存快照")
        yesterday = build_apparel_review(db, bindings, "yesterday")
        assert yesterday["review"]["latestSnapshot"] is None and "没有库存快照" in yesterday["diagnostics"][0]
        db.rollback()

        db.execute("UPDATE test_inventory_movements SET status='CONFIRMED' WHERE modified::DATE='2026-06-17'")
        weekly = build_apparel_review(db, bindings, "last7")
        assert not any("大小写不同" in msg for msg in weekly["diagnostics"])
        assert any("大小写不同" in msg for msg in weekly["previous"]["diagnostics"])
        db.rollback()
        db.execute("UPDATE test_outbound_items SET amount='invalid'")
        expect_error(lambda: build_apparel_review(db, bindings, "latest"), "数值")
        db.rollback()


def check_shop_periods(db, bindings):
    # Identical totals, different coverage. B covers both weeks and must not
    # lend its transaction dates to A. The unassigned balance stays visible.
    for complete in (False, True):
        db.execute("BEGIN TRANSACTION")
        db.execute("DELETE FROM test_aftersales_items")
        db.execute("DELETE FROM test_aftersales_headers")
        db.execute("CREATE TEMP TABLE one_header AS SELECT * FROM test_outbound_headers WHERE io_id='JST-IO-SALE-001'")
        db.execute("CREATE TEMP TABLE one_item AS SELECT * FROM test_outbound_items WHERE io_id='JST-IO-SALE-001'")
        db.execute("DELETE FROM test_outbound_items")
        db.execute("DELETE FROM test_outbound_headers")
        for shop in ("A", "B"):
            amounts = [10] * 7 if shop == "B" else [2, 2, 2, 1, 1, 1, 1] if complete else [None] * 6 + [10]
            for i, qty in enumerate([10] * 7 + amounts):
                if qty is None:
                    continue
                key, day = shop + str(i), str(date(2026, 6, 17) + timedelta(days=i))
                db.execute("""INSERT INTO test_outbound_headers SELECT * REPLACE
                    (? AS io_id, ? AS shop_id, ? AS shop_name, ? AS modified) FROM one_header""", [key, shop, shop, day])
                db.execute("""INSERT INTO test_outbound_items SELECT * REPLACE
                    (? AS ioi_id, ? AS io_id, ? AS outer_oi_id, ? AS qty, ? AS amount) FROM one_item""",
                           [key, key, key, str(qty), str(qty * 120)])
        def calculate():
            with patch.object(apparel, "_shanghai_today", return_value=date(2026, 7, 1)):
                return build_apparel_review(db, bindings, "last7", add_decision_brief=decision_review.apparel_brief)

        report = calculate()
        card = next(c for c in report["decision"]["cards"] if c["key"] == "netSalesQty")
        assert card["comparable"] == complete and (card["previous"], card["value"]) == (140, 80)
        assert card["delta"] == (-60 if complete else None)
        assert card["breakdown"]["店铺"]["gap"] == (0 if complete else -60)
        for metric in report["decision"]["cards"]:
            scope = metric["shopScope"]
            assert scope["change"] + scope["gap"] == scope["observed"] == metric["value"]-metric["previous"]
            sku = next(r for r in metric["items"] if r["dimension"] == "商品")
            assert sku["comparable"] == complete
            if not complete:
                assert sku["reason"] == "部分店铺日期覆盖不全"
        sales = next(c for c in report["decision"]["cards"] if c["key"] == "netSalesAmount")
        assert (sales["previous"], sales["value"]) == (16800, 9600)
        assert sales["shopScope"]["gap"] == (0 if complete else -7200)
        report["tracking"] = apparel_tracking.evaluate(report, {"shopDropPct": 20, "salesDropPct": 20,
                                                               "dailyNetSales": 2500, "dailyNetQty": 15})
        total = report["tracking"]["salesAlert"]
        assert total["triggered"] is (True if complete else None)
        assert [t["goal"] for t in report["tracking"]["targets"]] == [17500, 105]
        assert all(t["met"] is (False if complete else None) for t in report["tracking"]["targets"])
        alerts = report["tracking"]["shopAlerts"]
        assert alerts["comparable"] == (2 if complete else 1), alerts
        assert [r["id"] for r in alerts["items"]] == (["A"] if complete else [])
        rows = {r["id"]: r for r in report["shopComparisons"]}
        assert rows["B"]["comparable"] and rows["B"]["delta"] == 0
        a = rows["A"]
        assert (a["current"], a["prior"], a["currentDays"], a["priorDays"]) == (10, 70, 7 if complete else 1, 7)
        assert a["comparable"] == complete
        if complete:
            assert round(total["dropPct"], 2) == 42.86
            assert round(alerts["items"][0]["dropPct"], 2) == 85.71 and a["delta"] == -60
            assert "shopNotice" not in report
            # Alerts show five stores, but the card only ranks four. Dropping a
            # ranked entry must not drop the proven baseline from the alert.
            card["items"] = [r for r in card["items"] if r.get("name") != "A"]
            offered, = [fields for kind, shop, _, _, fields, _ in apparel_followup._baselines(report)
                        if kind == "shop" and shop == "A"]
            assert offered["objectCoverageDigest"] == a["objectCoverageDigest"]
            # The original seven-table event window is rechecked independently
            # of rank and the current follow-up date.
            from review_baselines import recalculate
            basis = dict(key="alert", kind="shop", shop="A", days=7, clean=True, source="apparel",
                         shopCoverageDigest=card["shopCoverageDigest"], **offered, **report["analysisWindow"])
            assert float(recalculate(db, report, [basis])["alert"]) == 10
            assert not recalculate(db, report, [{**basis, "source": "platform"}])
            assert not recalculate(db, report, [{**basis, "objectCoverageDigest": "foreign"}])
        else:
            assert total["dropPct"] is None and not apparel_followup.candidates(report)
            assert sales["shopScope"]["previous"] == sales["shopScope"]["current"] == 8400
            assert sales["shopScope"]["rate"] == 0
            assert not any(not shop and fields.get("objectType") != "shop"
                           for _, shop, _, _, fields, _ in apparel_followup._baselines(report))
            assert a["reason"] == "日期覆盖不全" and a["delta"] is a["rate"] is a["soldChange"] is None
            assert "待核差额 -60" in report["shopNotice"] and report["shopNotice"] in report["decision"]["issues"]
            assert not any(shop == "A" for _, shop, *_ in apparel_followup._baselines(report))
            # Complete B rises in value while the raw aggregate falls. Its quantity drop
            # reaches the exact shop threshold. Neither change authorizes a global action.
            db.execute("""UPDATE test_outbound_items SET amount='1320', qty='8'
                          WHERE io_id IN ('B7','B8','B9','B10','B11','B12','B13')""")
            opposite = calculate()
            opposite["tracking"] = apparel_tracking.evaluate(opposite, {"shopDropPct": 20, "salesDropPct": 20})
            scope = next(c["shopScope"] for c in opposite["decision"]["cards"] if c["key"] == "netSalesAmount")
            assert scope == dict(previous=8400, current=9240, count=1, excluded=1, change=840, rate=0.1,
                                 gap=-7200, observed=-6360)
            assert opposite["tracking"]["salesAlert"]["triggered"] is None
            alert, = opposite["tracking"]["shopAlerts"]["items"]
            assert alert["id"] == "B" and alert["dropPct"] == 20
            assert {shop for _, shop, *_ in apparel_followup._baselines(opposite)} == {"B"}
            db.execute("""UPDATE test_outbound_items SET amount='0'
                          WHERE io_id IN ('B0','B1','B2','B3','B4','B5','B6')""")
            zero = next(c["shopScope"] for c in calculate()["decision"]["cards"] if c["key"] == "netSalesAmount")
            assert zero["previous"] == 0 and zero["rate"] is None and zero["change"] == 9240
            assert zero["change"] + zero["gap"] == zero["observed"] == 2040
        db.rollback()


def check_review_activity(db, bindings, expected):
    check_shop_periods(db, bindings)
    # June 19 has sales at A and B. June 20 has a return at A. Both dates
    # have valid transactions, but the observed shops differ.
    with patch.object(apparel, "_shanghai_today", return_value=date(2026, 6, 21)):
        report = build_apparel_review(db, bindings, "yesterday", add_decision_brief=decision_review.apparel_brief)
        assert report["review"]["shopCoverageChanged"] and not report["review"]["partial"]
        for card in report["decision"]["cards"]:
            assert card["currentDays"] == card["priorDays"] == card["priorOnlyShops"] == 1
            assert card["value"] is not None and card["previous"] is not None and card["delta"] is None
            assert not card["comparable"] and not card["clean"] and not card["adverse"]
        tracking = report["tracking"] = apparel_tracking.evaluate(
            report, {"dailyNetSales": 1, "dailyNetQty": 1, "salesDropPct": 1, "shopDropPct": 1})
        for target in tracking["targets"]:
            assert target["actual"] == report["metrics"][target["metric"]]
            assert target["difference"] is target["attainment"] is target["met"] is None
        alert = tracking["salesAlert"]
        assert alert["actual"] < 0 < alert["previous"] and alert["triggered"] is alert["dropPct"] is None
        assert tracking["shopAlerts"]["comparable"] == 0 and not tracking["shopAlerts"]["items"]
        assert not apparel_followup.candidates(report)
        baseline = dict(kind="shop", shop="JST-SHOP-A", days=1, recorded="2026-06-18",
                        unit="原表单位", base="2", clean=True)
        assert "来源覆盖" in apparel_followup.compare(baseline, report)["outcome"]

    with patch.object(apparel, "_shanghai_today", return_value=date(2026, 7, 1)):
        weekly = build_apparel_review(db, bindings, "last7")
        json.dumps(weekly, allow_nan=False)
        assert weekly["review"]["days"] == 7 and weekly["review"]["hasActivity"] and weekly["review"]["previousHasActivity"]
        for report, start, end, net in [(weekly, "2026-06-24", "2026-06-30", 4),
                                        (weekly["previous"], "2026-06-17", "2026-06-23", 17)]:
            assert report["analysisWindow"] == {"start": start, "end": end, "inclusive": True}
            reference = build_apparel_metrics(db, bindings, start, end)["metrics"]
            assert report["metrics"]["netSalesQty"] == net
            for key in ("netSalesQty", "netSalesAmount", "netSalesCost", "eligibleSkuCount", "movingSkuCount",
                        "dynamicSalesRate", "last30NetSalesQty", "stockSalesRatio", "averageInventoryCost"):
                assert report["metrics"][key] == reference[key], key
        daily = build_apparel_review(db, bindings, "latest")
        assert not daily["review"]["hasActivity"] and not daily["review"]["previousHasActivity"]
        for report in (daily, daily["previous"]):
            metrics = report["metrics"]
            assert metrics["validCompletedSalesLines"] == metrics["successfulReturnLines"] == 0
            for key in ("grossSalesQty", "returnedQty", "netSalesQty", "grossSalesAmount", "refundAmount",
                        "netSalesAmount", "grossSalesCost", "reversedSalesCost", "netSalesCost", "movingSkuCount",
                        "dynamicSalesRate", "companySellThroughRate", "inventoryTurnoverRate"):
                assert metrics[key] is None, key
            assert all(value is None for row in metrics["windows"].values() for value in row.values())
            assert any("未发现有效成交或成功退货" in msg for msg in report["diagnostics"])
        assert daily["metrics"]["last30NetSalesQty"] == expected["netSalesQty"]
        for key in ("eligibleSkuCount", "endingAvailableInventoryQty", "stockSalesRatio", "warehouseDrilldown"):
            check(daily["metrics"][key], expected[key], key)
        assert build_apparel_metrics(db, bindings, "2026-06-30", "2026-06-30")["metrics"]["netSalesQty"] == 0

    # Returns alone are activity. A true zero after offsetting sales and
    # returns remains distinguishable from a missing comparison period.
    with patch.object(apparel, "_shanghai_today", return_value=date(2026, 6, 29)):
        refund = build_apparel_review(db, bindings, "yesterday")
        assert refund["review"]["hasActivity"] and not refund["review"]["previousHasActivity"]
        assert refund["metrics"]["netSalesQty"] == -2 and refund["metrics"]["netSalesCost"] == -210
        db.execute("""UPDATE test_outbound_headers SET modified = '2026-06-28'
            WHERE modified::DATE = '2026-06-26' AND io_id IN (SELECT io_id FROM test_outbound_items WHERE qty::INT=2)""")
        balanced = build_apparel_review(db, bindings, "yesterday")
        assert balanced["review"]["hasActivity"] and balanced["metrics"]["netSalesQty"] == 0
        assert balanced["metrics"]["grossSalesQty"] == balanced["metrics"]["returnedQty"] == 2
        db.rollback()

    with patch.object(apparel, "_shanghai_today", return_value=date(2026, 6, 8)):
        db.execute("UPDATE test_outbound_headers SET status='Cancelled'")
        db.execute("UPDATE test_aftersales_headers SET status='Cancelled'")
        quiet = build_apparel_review(db, bindings, "last7")
        assert not quiet["review"]["hasActivity"] and quiet["metrics"]["cancelledSalesLines"] > 0
        assert quiet["metrics"]["companySellThroughDenominator"] > 0 and quiet["metrics"]["companySellThroughRate"] is None
        assert quiet["metrics"]["channelSellThrough"] and all(
            shop[key] is None for shop in quiet["metrics"]["channelSellThrough"].values()
            for key in ("grossSalesQty", "returnedQty", "netSalesQty", "sellThroughRate")
        )
        db.rollback()


def check_experience(descriptor):
    from review_experience import summarize
    table = apparel_followup.TABLE
    revision = "one"
    scope = ("apparel-owner", "analysis")
    with workspace_database(descriptor, project_root=ROOT) as db:
        apparel_followup.ensure_table(db)
        def add(key, outcome="改善", owner=scope[0], workspace=scope[1], version=revision, **patch):
            record = dict(kind="orderLines", source="platform", method="listing", objectType="product",
                          days=1, unit="单", comparable=True, outcome=outcome, checked="2026-12-01",
                          objectName="样本名", objectKey="internal-only", base="158673", basisVerified=True)
            record.update(patch)
            db.execute(f'INSERT INTO "{table}" VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,?,CURRENT_TIMESTAMP)',
                       [owner, workspace, version, str(key), "{}", "2026-11-29", json.dumps(record)])
        for i in range(8):
            add(i)
        add(8, "持平")
        add(9, "恶化", checked="2026-12-02", objectKey="second-object")
        add(10, "等待完整期间", comparable=False)
        add(11, method=None)
        add(12, method="not-supported")
        add(13, owner="other")
        add(14, workspace="other")
        add(15, version="other")
        add(16, objectType="host")
        add(17, days=7)
        add(18, objectType=None)
        add(19, objectType=None, kind="shop", method="stock", unit="件", source="apparel")
        add(20, basisVerified=None)
        add(21, basisVerified=False)
        db.commit()
    with workspace_database(descriptor, read_only=True, project_root=ROOT) as db:
        records = summarize(db, table, scope, revision, apparel_followup.METHODS)
        assert len(records) == 5 and sum(x["total"] for x in records) == 17, records
        assert {x["objectType"] for x in records} == {"all", "product", "host", "shop"}
        assert records[0] == dict(kind="orderLines", source="platform", method="listing", objectType="product",
                                  task="调整商品上架时段", unit="单", days=1, total=13, improved=8,
                                  objects=2, stable=1, worsened=1, unavailable=3, latest="2026-12-02")
        assert all(x["total"] == x["improved"] + x["stable"] + x["worsened"] + x["unavailable"] for x in records)
        assert next(x for x in records if x["kind"] == "shop")["objects"] is None
        assert not summarize(db, table, scope, None, apparel_followup.METHODS)


def run_cases(directory):
    baseline = json.loads(FIXTURE.read_text("utf-8"))
    start, end = (baseline["analysisWindow"][key] for key in ("start", "end"))
    descriptor, bindings = make_fixture(directory)
    check_experience(descriptor)
    check_product_import(directory, baseline)
    with workspace_database(descriptor, read_only=True, purpose="apparel-readonly", project_root=ROOT) as db:
        result = build_apparel_metrics(db, bindings, start, end)
        json.dumps(result, allow_nan=False)
        assert not result["diagnostics"], result["diagnostics"]
        for key in ("rowCounts", "analysisWindow", "timezone"):
            assert result[key] == baseline[key]
        expected = baseline["expected"]
        metrics = result["metrics"]
        check(metrics, expected)
        for key in ("channelSellThrough", "windows", "warehouseDrilldown"):
            assert metrics[key].keys() == expected[key].keys()
        for window, values in expected["windows"].items():
            partial = build_apparel_metrics(db, bindings, *window.split("/"))
            check(partial["metrics"], values, window)
        assert partial["metrics"]["companySellThroughRate"] is None
        assert partial["metrics"]["inventoryTurnoverRate"] is None
        assert partial["metrics"]["last30NetSalesQty"] == expected["netSalesQty"]
        assert partial["metrics"]["stockSalesRatio"] == metrics["stockSalesRatio"]
        assert partial["diagnostics"]
        bad_binding = {**bindings, "skuMaster": "应用导航"}
        expect_error(lambda: build_apparel_metrics(db, bad_binding, start, end), "业务表")
        expect_error(lambda: build_apparel_metrics(db, bindings, end, start), "日期范围")
        expect_error(lambda: build_apparel_metrics(db, bindings, "", end), "日期")

    with workspace_database(descriptor, purpose="apparel-variants", project_root=ROOT) as db:
        def calculate():
            return build_apparel_metrics(db, bindings, start, end)

        check_snapshot_dates(db, bindings["inventorySnapshot"])
        check_daily_cost(db, bindings, start, end, expected)
        check_review_dates(db, bindings)
        check_review_activity(db, bindings, expected)
        check_excluded_values(db, calculate, expected)
        check_inventory_evidence(db, calculate, expected, start, end)
        # Numeric-looking SKU codes are identifiers. Preserve meaningful zeros
        # while ignoring spreadsheet padding at the edges of a key.
        first_sku, second_sku = [row[0] for row in db.execute("SELECT sku_id FROM test_skus ORDER BY sku_id LIMIT 2")]
        for role, columns in REQUIRED_COLUMNS.items():
            if "sku_id" in columns:
                first_code = "0001" if role == "skuMaster" else "\t0001\u3000"
                db.execute(f"""UPDATE {quote_identifier(bindings[role])}
                    SET sku_id = CASE sku_id WHEN ? THEN ? WHEN ? THEN '1' ELSE sku_id END""",
                    [first_sku, first_code, second_sku])
        check(calculate()["metrics"], expected)
        db.rollback()

        for change, reason in [
            ("INSERT INTO test_skus SELECT * FROM test_skus LIMIT 1", "sku_id"),
            ("ALTER TABLE test_outbound_items DROP COLUMN cost_amount", "cost_amount"),
            ("UPDATE test_outbound_items SET amount='invalid'", "数值"),
            ("""UPDATE test_outbound_items SET ioi_id = CHR(9) || CHR(8195) || CHR(10)
                WHERE ioi_id = (SELECT MIN(ioi_id) FROM test_outbound_items)""", "ioi_id（1 行）"),
            ("UPDATE test_outbound_headers SET is_delivery='0.9999999' WHERE is_delivery='1'", "is_delivery"),
            ("UPDATE test_outbound_items SET qty='-0.0000001'", "qty"),
            ("UPDATE test_aftersales_headers SET modified='infinity'", "modified"),
            ("UPDATE test_inventory_snapshots SET snapshot_date='0000-01-01'", "snapshot_date"),
            ("ALTER TABLE test_outbound_items ADD COLUMN tax_included VARCHAR DEFAULT '1'", "不含税"),
            ("UPDATE test_inventory_snapshots SET currency='USD' WHERE wms_co_id = (SELECT MIN(wms_co_id) FROM test_inventory_snapshots)", "币种"),
            ("UPDATE test_inventory_snapshots SET snapshot_date = (SELECT MIN(snapshot_date) FROM test_inventory_snapshots)", "组合重复"),
            ("UPDATE test_inventory_movements SET target_shop_id='' WHERE type='TransferOut'", "target_shop_id"),
            ("UPDATE test_inventory_movements SET io=1 WHERE type='TransferOut'", "方向"),
            ("UPDATE test_aftersales_items SET outer_oi_id='unknown'", "原销售"),
            ("UPDATE test_aftersales_items SET qty='99999'", "退货数量"),
        ]:
            db.execute("BEGIN TRANSACTION")
            db.execute(change)
            expect_error(calculate, reason)
            db.rollback()
        db.execute("BEGIN TRANSACTION")
        db.execute("ALTER TABLE test_outbound_items ADD COLUMN qty_unit VARCHAR DEFAULT 'piece'")
        db.execute("ALTER TABLE test_inventory_movements ADD COLUMN unit VARCHAR DEFAULT 'box'")
        expect_error(calculate, "数量单位")
        db.rollback()

        # Offsetting errors between warehouses must not survive reconciliation.
        db.execute("""UPDATE test_inventory_movements SET qty = qty::INT + IF(wms_co_id = (
            SELECT MIN(wms_co_id) FROM test_inventory_movements), 1, -1)
            WHERE type = 'OpeningAvailable'""")
        shifted = calculate()
        assert shifted["metrics"]["companySellThroughRate"] is None
        assert all(shop["sellThroughRate"] is None for shop in shifted["metrics"]["channelSellThrough"].values())
        assert any("仓库和 SKU" in message for message in shifted["diagnostics"])
        assert shifted["metrics"]["stockSalesRatio"] == metrics["stockSalesRatio"]
        db.rollback()

        db.execute("""DELETE FROM test_inventory_snapshots WHERE snapshot_id = (
            SELECT snapshot_id FROM test_inventory_snapshots ORDER BY snapshot_date DESC LIMIT 1)""")
        incomplete = calculate()["metrics"]
        assert incomplete["stockSalesRatio"] is None and incomplete["inventoryTurnoverRate"] is None
        assert sum(v["stockSalesRatio"] is None for v in incomplete["warehouseDrilldown"].values()) == 1
        assert incomplete["companySellThroughRate"] == metrics["companySellThroughRate"]
        db.rollback()

        # Missing the same SKU at both boundaries cannot be detected by looking
        # only at the distinct SKUs that remain in the snapshot feed.
        warehouse, other = sorted(expected["warehouseDrilldown"])
        db.execute("""DELETE FROM test_inventory_snapshots WHERE wms_co_id = ?
            AND sku_id = (SELECT MIN(sku_id) FROM test_inventory_movements
                          WHERE wms_co_id = ? AND type = 'OpeningAvailable' AND qty::INT > 0)""", [warehouse, warehouse])
        gap = calculate()
        for key in ("stockSalesRatio", "inventoryTurnoverRate", "endingAvailableInventoryQty", "averageInventoryCost"):
            assert gap["metrics"][key] is None
        assert any("库存快照缺失" in text for text in gap["diagnostics"])
        assert gap["metrics"]["warehouseDrilldown"][warehouse]["endingAvailableInventoryQty"] is None
        check(gap["metrics"]["warehouseDrilldown"][other], expected["warehouseDrilldown"][other])
        assert gap["metrics"]["netSalesAmount"] == expected["netSalesAmount"]
        db.rollback()

        db.execute("""UPDATE test_inventory_snapshots SET status = 'Locked'
            WHERE wms_co_id = ? AND snapshot_date::DATE = ?::DATE""", [warehouse, end])
        locked = calculate()
        assert any("status" in text and "Available" in text for text in locked["diagnostics"])
        assert locked["metrics"]["warehouseDrilldown"][warehouse]["endingAvailableInventoryQty"] == 0
        assert locked["metrics"]["averageInventoryCost"] == expected["averageInventoryCost"]
        db.rollback()

        # At 16:00 UTC the next Shanghai business day has already begun.
        for time, returned in [("15:59:59Z", expected["returnedQty"]), ("16:00:00Z", 0),
                               ("16:00:00+00", 0), ("16:00:00+00:00", 0), ("16:00:00+0000", 0), ("16:00:00 utc", 0)]:
            db.execute("UPDATE test_aftersales_headers SET modified = ?", [f"{end}T{time}"])
            adjusted = calculate()["metrics"]
            assert adjusted["returnedQty"] == returned and adjusted["grossSalesQty"] == expected["grossSalesQty"]
            db.rollback()

        db.execute("UPDATE test_skus SET enabled='0'")
        db.execute("UPDATE test_outbound_headers SET status='Cancelled'")
        db.execute("UPDATE test_aftersales_headers SET status='Cancelled'")
        db.execute("UPDATE test_inventory_snapshots SET cost_amount='0', qty='0'")
        db.execute("UPDATE test_inventory_movements SET qty='0'")
        empty = calculate()
        for key in ("dynamicSalesRate", "stockSalesRatio", "inventoryTurnoverRate", "companySellThroughRate"):
            assert empty["metrics"][key] is None, key
        assert all(shop["sellThroughRate"] is None for shop in empty["metrics"]["channelSellThrough"].values())
        assert all(warehouse["stockSalesRatio"] is None for warehouse in empty["metrics"]["warehouseDrilldown"].values())
        assert all("分母为零" in message for message in empty["diagnostics"]) and empty["diagnostics"]
        db.rollback()

        # Fractional movements net to exactly zero, even though their binary
        # floating-point representations would leave a tiny positive residue.
        shop, warehouse, sku, opening = db.execute("""SELECT shop_id, wms_co_id, sku_id, ioi_id
            FROM test_inventory_movements WHERE type='OpeningAvailable' ORDER BY shop_id, sku_id LIMIT 1""").fetchone()
        db.execute("UPDATE test_inventory_movements SET qty=IF(ioi_id=?, '0.1', '0')", [opening])
        db.execute("""UPDATE test_inventory_snapshots SET qty=IF(wms_co_id=? AND sku_id=?, '0.1', '0')
            WHERE snapshot_date::DATE < ?::DATE""", [warehouse, sku, start])
        db.execute("""UPDATE test_inventory_movements SET qty='0.2' WHERE ioi_id = (
            SELECT MIN(ioi_id) FROM test_inventory_movements WHERE type='TransferOut' AND target_shop_id=?)""", [shop])
        db.execute("""UPDATE test_inventory_movements SET qty='0.3' WHERE ioi_id = (
            SELECT MIN(ioi_id) FROM test_inventory_movements WHERE type='TransferOut' AND source_shop_id=?)""", [shop])
        balances = calculate()
        channel = balances["metrics"]["channelSellThrough"][shop]
        assert channel["sellThroughDenominator"] == 0 and channel["sellThroughRate"] is None
        assert any(shop in text and "分母为零" in text for text in balances["diagnostics"])
        assert balances["metrics"]["companySellThroughDenominator"] == 0.1
        db.rollback()

        # The 30-day stock/sales lookback must not supply the shop label for
        # the selected reporting window after a shop has changed its name.
        last = list(expected["windows"])[-1]
        second_start, second_end = last.split("/")
        db.execute("""UPDATE test_outbound_headers
            SET shop_name = IF(modified::DATE < ?::DATE, 'Z-Old', 'A-New')""", [second_start])
        renamed = build_apparel_metrics(db, bindings, second_start, second_end)["metrics"]
        assert {s["shopName"] for s in renamed["channelSellThrough"].values()} == {"A-New"}
        assert renamed["last30NetSalesQty"] == expected["netSalesQty"]
        check(renamed, expected["windows"][last])
        assert {s["shopName"] for s in calculate()["metrics"]["channelSellThrough"].values()} == {"A-New"}
        db.rollback()

        # Several successful returns can refer to one item. Shifting only the
        # completion date moves its reversal across windows without reselling it.
        line = db.execute("""SELECT h.as_id, i.actual_refund::DOUBLE / i.qty::DOUBLE AS unit_refund,
                i.asi_id, o.ioi_id, o.amount::DOUBLE - i.actual_refund::DOUBLE AS original_net
            FROM test_aftersales_headers h JOIN test_aftersales_items i USING (as_id)
            JOIN test_outbound_items o USING (outer_oi_id, sku_id)
            WHERE h.status = 'Confirmed' AND i.qty::INT > 1 ORDER BY h.modified LIMIT 1""").fetchone()
        # A positive line on the same day must not hide an invalid zero-quantity refund.
        db.execute("""INSERT INTO test_aftersales_items SELECT * REPLACE ('bad' AS asi_id, '0' AS qty,
                      '250.50' AS actual_refund) FROM test_aftersales_items WHERE asi_id = ?""", [line["asi_id"]])
        expect_error(calculate, "售后明细 qty")
        db.rollback()

        # The small net balance must survive even when each operand would lose
        # its cents if converted to a binary floating-point number before subtraction.
        db.execute("UPDATE test_outbound_items SET amount='10000000000000000.10' WHERE ioi_id=?", [line["ioi_id"]])
        db.execute("UPDATE test_aftersales_items SET actual_refund='10000000000000000.00' WHERE asi_id=?", [line["asi_id"]])
        exact = calculate()["metrics"]
        assert exact["netSalesAmount"] == expected["netSalesAmount"] - line["original_net"] + 0.10
        db.rollback()

        db.execute("""INSERT INTO test_aftersales_headers SELECT * REPLACE ('split' AS as_id, ? AS modified)
                      FROM test_aftersales_headers WHERE as_id = ?""", [end, line["as_id"]])
        db.execute("""INSERT INTO test_aftersales_items SELECT * REPLACE ('split' AS asi_id, 'split' AS as_id,
                      '1' AS qty, ? AS actual_refund) FROM test_aftersales_items WHERE asi_id = ?""",
                   [line["unit_refund"], line["asi_id"]])
        split = calculate()["metrics"]
        assert split["grossSalesQty"] == expected["grossSalesQty"]
        assert split["netSalesQty"] == expected["netSalesQty"] - 1
        assert split["netSalesAmount"] == expected["netSalesAmount"] - line["unit_refund"]
        first, last = expected["windows"]
        assert split["windows"][first] == metrics["windows"][first]
        assert split["windows"][last]["returnedQty"] == metrics["windows"][last]["returnedQty"] + 1
        # All three units have now been returned in two different periods.
        # A fully reversed line must contribute exactly zero, regardless of cost.
        db.execute("UPDATE test_outbound_items SET qty='3', cost_amount='0' WHERE ioi_id=?", [line["ioi_id"]])
        without_cost = calculate()["metrics"]["netSalesCost"]
        for cost in ("30.10", "1000000.10", "10000000000000000.10"):
            db.execute("UPDATE test_outbound_items SET cost_amount=? WHERE ioi_id=?", [cost, line["ioi_id"]])
            reversed_sale = calculate()["metrics"]
            assert reversed_sale["netSalesCost"] == without_cost, (cost, reversed_sale["netSalesCost"])
            period = build_apparel_metrics(db, bindings, second_start, second_end)["metrics"]
            assert reversed_sale["windows"][last]["netSalesCost"] == period["netSalesCost"]
        db.rollback()

        # A complete daily series must take precedence over the boundary mean.
        db.execute("""INSERT INTO test_inventory_snapshots
            SELECT s.* REPLACE (s.snapshot_id || d::VARCHAR AS snapshot_id, d::VARCHAR AS snapshot_date)
            FROM test_inventory_snapshots s CROSS JOIN generate_series(?::DATE, ?::DATE - 1, INTERVAL 1 DAY) AS days(d)
            WHERE s.snapshot_date::DATE = ?::DATE""", [start, end, end])
        daily = calculate()
        assert daily["definition"]["averageInventoryMethod"] == "逐日平均"
        assert daily["metrics"]["averageInventoryCost"] == expected["endingInventoryCost"]
        db.rollback()


def main():
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="apparel-metrics-") as directory:
        run_cases(Path(directory))
    print("服装经营七表指标、快照日期、同周期复盘、并发读取与取消、店仓明细、日均成本与异常输入检查通过")


if __name__ == "__main__":
    main()

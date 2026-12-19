"""Exercise a shared daily review plan through authenticated, isolated HTTP."""
import http.client
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import apparel_review_plan
import apparel_followup
import apparel_tracking
import workspace_registry as registry
from scripts.lib.regression_fixtures import create_module_table_from_upload
from product_hardening import record_audit_event
from scripts.benchmark_large_data import temporary_dashboard_server
from scripts.dashboard_edit_checks import exercise_relationship_edits, exercise_templates, exercise_view_edits
from scripts.regression_apparel_metrics import FILES, write_synthetic_workbook
from sqlite_helpers import quote_identifier, table_exists
from workspace_database import workspace_database

ROUTE = "/api/apparel-review-plan"


def exercise_followups(request, scope, review, viewer):
    metrics = "/api/apparel-metrics"
    route = "/api/apparel-followup"
    def fetch(**options):
        return request(review, route=metrics, **options)["followup"]

    assert viewer["saved"] and not viewer["active"] and viewer["suggestions"], viewer
    assert all(row["ticket"] is None for row in viewer["suggestions"])
    editor = fetch()
    ticket = editor["suggestions"][0]["ticket"]
    assert ticket["action"] == "start"
    start = {**scope, "requestKey": "follow-1", "confirm": True, "ticket": ticket}
    request(start, role="viewer", route=route, expected=403)
    request(start, role="owner", route=route, key="different-actor", expected=400)
    request(start, route=route, key="web-action-unauthorized-followup", expected=403)
    for changes in ({"confirm": False}, {"workspaceKey": "wrong"}, {"userWorkspaceKey": "wrong"},
                    {"requestKey": ""}, {"ticket": {**ticket, "token": "0.bad"}},
                    {"ticket": {**ticket, "item": {**ticket["item"], "base": "9999999"}}}):
        request({**start, **changes}, route=route, expected=400)
    with patch("product_hardening._insert_audit_event", side_effect=RuntimeError("审计不可用")):
        request(start, route=route, expected=500)
    assert not fetch()["active"]
    first = request(start, route=route)
    assert first["committed"] and not first["replayed"] and first["audit"]["requestKey"] == "follow-1"
    assert request(start, route=route)["replayed"]
    request({**start, "requestKey": "another"}, route=route, expected=400)
    active = fetch()["active"]
    assert len(active) == 1 and active[0]["ticket"]["action"] == "close"
    assert not active[0]["comparable"] and not fetch(role="viewer")["active"][0]["ticket"]
    close = {**start, "ticket": active[0]["ticket"]}
    request(close, route=route, expected=409)
    close["requestKey"] = "finish-1"
    assert request(close, route=route)["committed"]
    assert request(close, route=route)["replayed"]
    history = fetch()
    assert not history["active"] and history["history"][0]["key"] == active[0]["key"]
    assert all("ticket" not in row for row in history["history"])
    request({**start, "requestKey": "re-open"}, route=route, expected=400)
    assert not any(row["label"] == ticket["item"]["label"] for row in history["suggestions"])
    return {**start, "requestKey": "after-plan-change"}


def exercise_comparison():
    item = dict(kind="refundAmount", shop="", days=7, recorded="2026-11-01", unit="元", base="10.01")
    report = {"review": {"days": 7, "hasActivity": True, "lagDays": 0},
              "analysisWindow": {"start": "2026-11-02"}, "definition": {"units": {"currency": "元"}},
              "metrics": {"refundAmount": 9.99}}
    def check(**changes):
        return apparel_followup.compare({**item, **changes}, report)

    assert check()["outcome"] == "改善" and check()["change"] == "-0.02"
    assert not check(lagDays=3)["comparable"] and not check(clean=False)["comparable"]
    assert not check(unit="美元")["comparable"] and not check(days=1)["comparable"]
    assert not check(recorded="2026-11-02")["comparable"]
    assert check(base="9.99")["outcome"] == "持平" and check(base="8")["outcome"] == "恶化"
    for lag in (None, 2):
        report["review"]["lagDays"] = lag
        assert not check()["comparable"]
    report["review"].update(hasActivity=False, lagDays=0)
    assert not check()["comparable"]


def exercise_tracking():
    exercise_comparison()
    rules = {"dailyNetSales": 0.1, "dailyNetQty": 2, "salesDropPct": 12.5, "shopDropPct": 20}
    report = {
        "review": {"days": 7, "hasActivity": True, "previousHasActivity": True},
        "metrics": {"netSalesAmount": 0.7, "netSalesQty": 0, "channelSellThrough": {
            "A": {"netSalesQty": 8, "grossSalesQty": 9, "returnedQty": 1, "shopName": "改名"}, "B": {"netSalesQty": -3},
            "C": {"netSalesQty": 0}, "D": {"netSalesQty": 0}, "E": {"netSalesQty": 10},
            "F": {"netSalesQty": -3}, "G": {"netSalesQty": None}, "H": {"netSalesQty": 9}}},
        "previous": {"metrics": {"netSalesAmount": 0.8, "channelSellThrough": {
            "A": {"netSalesQty": 10, "grossSalesQty": 10, "returnedQty": 0, "shopName": "旧名"}, "B": {"netSalesQty": 2},
            "C": {"netSalesQty": 0}, "D": {"netSalesQty": -1}, "F": {"netSalesQty": 2},
            "X": {"netSalesQty": 8}, "G": {"netSalesQty": 3}, "H": {"netSalesQty": 10}}}},
    }
    summary = apparel_tracking.evaluate(report, rules)
    sales, qty = summary["targets"]
    assert sales["goal"] == 0.7 and sales["difference"] == 0 and sales["attainment"] == 100 and sales["met"]
    assert qty["difference"] == -14 and qty["attainment"] == 0 and qty["met"] is False
    assert summary["salesAlert"]["dropPct"] == 12.5 and summary["salesAlert"]["triggered"]
    shops = summary["shopAlerts"]
    assert shops["comparable"] == 4 and shops["excluded"] == 5
    assert [x["id"] for x in shops["items"]] == ["B", "F", "A"]
    assert shops["items"][0]["dropPct"] == 250 and shops["items"][-1]["name"] == "改名"
    assert shops["items"][-1]["soldChange"] == -1 and shops["items"][-1]["returnChange"] == 1
    assert shops["items"][0]["soldChange"] is None
    assert apparel_tracking.evaluate(report, {"salesDropPct": 12.51})["salesAlert"]["triggered"] is False
    for base in (None, 0, -5):
        report["previous"]["metrics"]["netSalesAmount"] = base
        assert apparel_tracking.evaluate(report, rules)["salesAlert"]["triggered"] is None
    report["review"]["hasActivity"] = False
    missing = apparel_tracking.evaluate(report, rules)
    assert all(row["met"] is None and row["difference"] is None for row in missing["targets"])
    assert missing["shopAlerts"]["comparable"] == 0 and not missing["shopAlerts"]["items"]


def exercise(root, control, url):
    user, workspace = registry.create_user_workspace(root, control, "合成复盘", password="fixture-owner")
    owner, sandbox = user["key"], workspace["key"]
    scope = {"userWorkspaceKey": owner, "workspaceKey": sandbox}
    _, store = registry.resolve_workspace_store(root, control, sandbox, expected_user_workspace_key=owner)
    tokens = {}

    def request(body=None, *, role="editor", route=ROUTE, key="", target=sandbox, expected=200):
        headers = {"Content-Type": "application/json", "X-BI-User-Workspace-Key": owner}
        if target:
            headers["X-BI-Workspace-Key"] = target
        if role in tokens:
            headers["X-BI-User-Workspace-Token"] = tokens[role]
        if key:
            headers["X-BI-Request-Key"] = key
        client = http.client.HTTPConnection("127.0.0.1", urlsplit(url).port, timeout=20)
        try:
            data = None if body is None else json.dumps(body).encode()
            client.request("GET" if data is None else "POST", route, body=data, headers=headers)
            response = client.getresponse()
            result = json.loads(response.read())
            if expected is None:
                return response.status, result
            assert response.status == expected, (response.status, result)
            return result
        finally:
            client.close()

    for role in ("viewer", "editor", "owner"):
        member = "local-owner" if role == "owner" else f"test-{role}"
        if role != "owner":
            registry.set_user_workspace_member(root, owner, member, member, role, password=f"fixture-{role}")
        tokens[role] = request(
            {"memberKey": member, "password": f"fixture-{role}"},
            route=f"/api/user-workspaces/{owner}/verify", role="",
        )["token"]

    request(role="", expected=401)
    request(target="", expected=400)
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-legacy") as db:
        assert table_exists(db, apparel_review_plan.TABLE)
        db.execute(f'DROP TABLE "{apparel_review_plan.TABLE}"')
        db.commit()
    initial = request(role="viewer")
    assert initial["plan"] is None and initial["revision"]
    bindings = {}
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-fixture") as db:
        assert not table_exists(db, apparel_review_plan.TABLE)
        for role, stem in FILES.items():
            path = write_synthetic_workbook(root, stem)
            receipt = create_module_table_from_upload(
                path.name, path, connection=db, user_workspace_key=owner, workspace_key=sandbox,
                request_key=f"review-import-{role}",
            )
            bindings[role] = receipt["tableKey"]
        db.commit()

    exercise_templates(request, scope, bindings["salesOutboundItem"], store.descriptor)
    exercise_view_edits(request, bindings["salesOutboundItem"])
    exercise_relationship_edits(request, bindings)
    plan = {"bindings": bindings, "review": "latest"}
    create = {**scope, "plan": plan, "revision": initial["revision"]}
    request(create, role="viewer", expected=403)
    request(create, key="web-action-unauthorized-review", expected=403)
    for invalid in (
        {**create, "workspaceKey": "other"}, {**create, "userWorkspaceKey": "other"},
        {**create, "revision": None}, {**create, "extra": True}, {**scope, "plan": plan},
        {**create, "plan": {}}, {**create, "plan": {**plan, "review": "forever"}},
        {**create, "plan": {**plan, "bindings": {}}},
        {**create, "plan": {**plan, "bindings": {**bindings, "skuMaster": bindings["inventorySnapshot"]}}},
        {**create, "plan": {**plan, "bindings": {**bindings, "skuMaster": "应用导航"}}},
    ):
        request(invalid, expected=400)
    assert request() == initial
    with patch("product_hardening._insert_audit_event", side_effect=RuntimeError("模拟审计失败")):
        request(create, expected=500)
    assert request() == initial
    first = request(create, key="save-review")
    assert first["plan"] == plan and first["revision"] != initial["revision"]
    assert request(role="viewer") == request(create, key="save-review") == first
    request({**create, "plan": None}, key="save-review", expected=409)
    review = {**plan, "reviewRevision": first["revision"]}
    report = request(review, route="/api/apparel-metrics", role="viewer")
    assert report["review"]["mode"] == "latest" and report["previous"]["analysisWindow"]
    assert "tracking" not in report
    assert report["followup"]["saved"] and not report["followup"]["suggestions"]
    # The last snapshot is deliberately quiet. Move the synthetic returns to that day.
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-followup-fixture") as db:
        db.execute(f'UPDATE {quote_identifier(bindings["aftersalesHeader"])} SET modified=?',
                   [report["review"]["asOf"]])
        db.commit()
    active_report = request(review, route="/api/apparel-metrics", role="viewer")
    for card in active_report["decision"]["cards"]:
        assert card["value"] == card["current"] == active_report["metrics"][card["key"]]
        assert card["items"] and card["currentDays"] == 1
    stale = exercise_followups(request, scope, review, active_report["followup"])
    replay = request({**review, "asOf": report["review"]["asOf"]}, route="/api/apparel-metrics")
    assert not replay["followup"]["saved"] and not replay["followup"]["history"]
    for bad in (None, False, [], {"invalid": 10}, {"salesDropPct": True}, {"salesDropPct": 100.01},
                {"shopDropPct": 0}, {"dailyNetQty": -1}, {"dailyNetSales": "12"}, {"dailyNetSales": 1e12},
                {"dailyNetSales": 1.234}, {"dailyNetQty": 0.009}):
        request({**create, "plan": {**plan, "rules": bad}}, expected=400)
        request({**review, "rules": bad}, route="/api/apparel-metrics", role="viewer", expected=400)
    rules = {"dailyNetSales": 100, "dailyNetQty": 10.5, "salesDropPct": 20, "shopDropPct": 5}
    trial = request({**review, "rules": rules}, route="/api/apparel-metrics", role="viewer")
    assert not trial["followup"]["saved"] and not trial["followup"]["history"]
    assert trial["tracking"]["targets"][1]["daily"] == 10.5 and request() == first
    request({**review, "bindings": {}}, route="/api/apparel-metrics", expected=400)

    clone = registry.create_workspace(root, control, "相同数据不同沙盒", mode="clone",
                                      user_workspace_key=owner, source_workspace_key=sandbox)
    request({**stale, "workspaceKey": clone["key"]}, route="/api/apparel-followup", target=clone["key"], expected=400)
    other = request(target=clone["key"])
    assert other["plan"] is None and other["revision"] != initial["revision"]
    request(create, target=clone["key"], expected=400)
    request({**create, "workspaceKey": clone["key"]}, target=clone["key"], expected=409)

    def competing(period):
        return request({**create, "revision": first["revision"], "plan": {**plan, "review": period}}, expected=None)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(competing, ("yesterday", "last7")))
    assert sorted(status for status, _ in responses) == [200, 409], responses
    assert dict(responses)[409]["code"] == "APPAREL_REVIEW_PLAN_CONFLICT"
    current = request()
    request(stale, route="/api/apparel-followup", expected=409)
    assert current == dict(responses)[200]
    request(create, key="save-review", expected=409)
    request(review, route="/api/apparel-metrics", expected=400)
    assert request() == current

    sku = bindings["skuMaster"]
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-rename") as db:
        db.execute('UPDATE "应用导航" SET "模块名称"=? WHERE "数据表键"=?', ("改名后", sku))
        db.commit()
    assert request() == current
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-field") as db:
        db.execute(f'ALTER TABLE {quote_identifier(sku)} RENAME COLUMN sku_id TO old_sku_id')
        db.commit()
    assert "sku_id" in request()["invalidReason"]
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-drop") as db:
        db.execute(f'ALTER TABLE {quote_identifier(sku)} RENAME COLUMN old_sku_id TO sku_id')
        db.execute(f'ALTER TABLE {quote_identifier(sku)} RENAME TO prior_sku')
        db.commit()
    invalid = request()
    assert invalid["invalidReason"] and invalid["plan"] == current["plan"]
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-reuse") as db:
        db.execute(f'CREATE TABLE {quote_identifier(sku)} AS SELECT * FROM prior_sku')
        db.execute('UPDATE "应用导航" SET "id"="id"+100 WHERE "数据表键"=?', (sku,))
        db.commit()
    reused = request()
    assert reused["invalidReason"] and reused["plan"] == current["plan"]
    request({**review, "reviewRevision": current["revision"]}, route="/api/apparel-metrics", expected=400)
    request({**create, "revision": current["revision"]}, expected=409)
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-reused-id") as db:
        db.execute('UPDATE "应用导航" SET "id"="id"-100 WHERE "数据表键"=?', (sku,))
        record_audit_event(db, request_key="review-source-delete", user_workspace_key=owner, workspace_key=sandbox,
                           actor="local-owner", role="owner", source="frontend", object_type="source",
                           object_key=sku, action="delete")
        db.commit()
    replaced = request()
    assert replaced["invalidReason"] and replaced["revision"] != reused["revision"]
    request({**create, "revision": reused["revision"]}, expected=409)
    repaired = request({**create, "revision": replaced["revision"]})
    assert request() == repaired and "invalidReason" not in repaired
    tracked = {**create, "revision": repaired["revision"], "plan": {**plan, "rules": rules}}
    request(tracked, role="viewer", expected=403)
    saved = request(tracked, key="save-tracking")
    assert saved == request(role="viewer") == request(tracked, key="save-tracking")
    assert saved["plan"]["rules"] == rules
    assert request(target=clone["key"]) == other
    request({**create, "revision": saved["revision"]}, expected=400)
    historic = {**review, "reviewRevision": saved["revision"]}
    result = request(historic, route="/api/apparel-metrics", role="viewer")
    assert result["tracking"] == trial["tracking"]
    assert "tracking" not in request({**historic, "rules": {}}, route="/api/apparel-metrics")
    assert request() == saved
    removed = request({**create, "plan": {**plan, "rules": {}}, "revision": saved["revision"]})
    assert removed["plan"]["rules"] == {} and removed["revision"] != saved["revision"]
    request(historic, route="/api/apparel-metrics", expected=400)
    cleared = request({**scope, "revision": removed["revision"], "plan": None}, role="owner")
    assert cleared["plan"] is None and cleared != initial and request() == cleared
    request(create, expected=409)
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-audits", read_only=True) as db:
        audit = db.execute('''SELECT "操作者", "角色", "动作" FROM "操作审计" WHERE "对象类型"='apparel-review-plan'
            AND "用户工作区键"=? AND "沙盒工作区键"=? ORDER BY "id"''', (owner, sandbox)).fetchall()
        assert [tuple(row) for row in audit] == [
            ("test-editor", "editor", "save"), ("test-editor", "editor", "save"),
            ("test-editor", "editor", "save"), ("test-editor", "editor", "save"),
            ("test-editor", "editor", "save"), ("local-owner", "owner", "clear"),
        ]

    from datetime import date, timedelta
    from scripts.regression_trade_reconciliation import daily_fixture
    with workspace_database(store.descriptor, project_root=ROOT, purpose="trade-fixture") as db:
        bindings = daily_fixture(db)
        db.commit()
    trade = dict(bindings=bindings, review="latest")
    route = "/api/apparel-metrics"
    draft = {**scope, "plan": trade, "revision": cleared["revision"]}
    request({**draft, "plan": {**trade, "rules": rules}}, expected=400)
    request({**trade, "asOf": "2026-12-01"}, route=route, expected=400)
    request(draft, role="viewer", expected=403)
    final = request(draft)
    query = dict(**trade, reviewRevision=final["revision"])
    request(query, route=route, target=clone["key"], expected=400)
    previous = date.fromisoformat(request(query, route=route)["review"]["today"]) - timedelta(days=2)
    with (patch("apparel_metrics._shanghai_today", return_value=previous),
          patch("apparel_followup._shanghai_today", return_value=previous)):
        earlier = request(query, route=route)
        option = earlier["followup"]["suggestions"][0]["options"][0]
        ticket = option["ticket"]
        assert ticket["item"]["kind"] == "orderLines" and ticket["item"]["base"] in ("1", "1.0")
        register = dict(**scope, ticket=ticket, requestKey="platform-method", confirm=True)
        tampered = {**ticket, "item": {**ticket["item"], "method":"unknown"}}
        request({**register, "ticket": tampered}, route="/api/apparel-followup", expected=400)
        assert request(register, route="/api/apparel-followup")["committed"]
    report = request(query, route=route)
    orders, refunds = report["decision"]["cards"]
    assert orders["adverse"] and orders["delta"] == -1 and orders["currentDays"] == 1
    assert report["decision"]["empty"] == {"orders": 0, "sales": 1}
    assert report["rowCounts"]["sales"] == 9 and refunds["invalidDates"] == 0
    assert refunds["comparable"] and refunds["delta"] == -2.55
    active = report["followup"]["active"][0]
    assert active["outcome"] == "改善" and active["task"] == option["task"]
    assert request({**register, "ticket":active["ticket"], "requestKey":"platform-close"},
                   route="/api/apparel-followup")["committed"]
    closed = request(query, route=route)["followup"]["history"][0]
    assert closed["method"] == option["code"] and closed["comparable"] and closed["source"] == "platform"
    weekly = request({**query,"review":"last7"}, route=route)
    assert all(not c["comparable"] and c["delta"] is None for c in weekly["decision"]["cards"])
    with workspace_database(store.descriptor, project_root=ROOT, purpose="trade-fixture") as db:
        orders = quote_identifier(bindings["orders"])
        sales = quote_identifier(bindings["sales"])
        db.execute(f"""UPDATE {orders} SET "子订单编号"='11' WHERE id=6""")
        db.execute(f"""UPDATE {sales} SET "退商品金额（元）"='1.234' WHERE id=1""")
        db.execute(f"""UPDATE {sales} SET "售后申请时间"='无日期' WHERE id=5""")
        db.commit()
    bad = request(query, route=route)
    a,b = bad["decision"]["cards"]
    assert a["rejected"] == 1 and a["value"] == 1 and not a["comparable"]
    assert b["invalidDates"] == b["rejected"] == 1 and b["value"] == 4.1
    assert not b["comparable"] and not bad["followup"]["suggestions"]


def main():
    exercise_tracking()
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="apparel-plan-", dir=ROOT / "tmp") as directory:
        root = Path(directory)
        control = root / "main.sqlite"
        with (
            patch("bi_metadata.LLM_PROJECT_ROOT", root),
            patch("llm_config_registry.environment_api_key", return_value=("", "")),
            temporary_dashboard_server(root, control) as url,
        ):
            exercise(root, control, url)
    print("日常复盘方案权限、七表绑定、双键隔离、并发版本与审计回归通过")


if __name__ == "__main__":
    main()

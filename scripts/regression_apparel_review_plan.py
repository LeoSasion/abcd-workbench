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
import review_observations
import workspace_registry as registry
from scripts.lib.regression_fixtures import create_module_table_from_upload
from scripts.lib.review_history_checks import IMPACT, check_current_pages, check_receipts, check_archives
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
    item = dict(kind="refundAmount", shop="", days=7, recorded="2026-11-01", unit="元", base="10.01",
                shopCoverageDigest="shops-A-B")
    report = {"review": {"days": 7, "hasActivity": True, "lagDays": 0},
              "analysisWindow": {"start": "2026-11-02"}, "definition": {"units": {"currency": "元"}},
              "decision": {"cards": [dict(key="refundAmount", clean=True, comparable=True,
                                          shopCoverageDigest="shops-A-B")]},
              "metrics": {"refundAmount": 9.99}}
    def check(**changes):
        return apparel_followup.compare({**item, **changes}, report)

    assert check()["outcome"] == "改善" and check()["change"] == "-0.02"
    assert not check(shopCoverageDigest=None)["comparable"] and not check(shopCoverageDigest="shops-A")["comparable"]
    assert not check(lagDays=3)["comparable"] and not check(clean=False)["comparable"]
    assert not check(unit="美元")["comparable"] and not check(days=1)["comparable"]
    assert not check(recorded="2026-11-02")["comparable"]
    assert check(base="9.99")["outcome"] == "持平" and check(base="8")["outcome"] == "恶化"
    for lag in (None, 2):
        report["review"]["lagDays"] = lag
        assert not check()["comparable"]
    report["review"].update(hasActivity=False, lagDays=0)
    assert not check()["comparable"]

    # No card total or same-label row is a substitute for the selected object.
    item.update(objectType="host", objectKey="a", objectName="同名", objectCoverageDigest="only-A",
                source="platform", start="2026-10-25", end="2026-10-31", clean=True, lagDays=0)
    report["analysisWindow"]["end"] = "2026-11-08"
    report["review"].update(hasActivity=True, today="2026-11-09")
    report["decision"]["source"] = "platform"
    card = report["decision"]["cards"][0]
    target = dict(objectType="host", objectKey="a", name="新名", current=0, prior=10, comparable=True,
                  clean=True, currentDays=7, priorDays=7, shopCoverageDigest="only-A")
    card["items"] = [{**target, "objectKey": "b", "name": "同名"}]
    assert not check()["comparable"]
    card["trackedItems"] = [target]
    assert check()["currentObjectName"] == "新名" and check()["change"] == "-10.01"
    basis = apparel_followup._execution_basis(item, report)
    assert basis["base"] == "0" and basis["objectName"] == "新名" and basis["due"] == "2026-11-17"
    for mismatch in (dict(shopCoverageDigest="A"), dict(objectCoverageDigest="B"),
                     dict(unit="美元"), dict(days=1), dict(objectKey="missing"), dict(method="listing")):
        assert not apparel_followup._execution_basis({**item, **mismatch}, report)
    for changes in ({"objectCoverageDigest": "only-B"}, {"objectKey": ""}, {"objectType": "shop"},
                    {"start": "2026-10-26"}, {"end": "2026-10-30"}, {"source": "apparel"}, {"unit": "美元"}):
        assert not check(**changes)["comparable"]
    for changes in ({"clean": False}, {"comparable": False}, {"current": None}, {"shopCoverageDigest": None},
                    {"prior": None}, {"currentDays": 6}, {"priorDays": 6}):
        card["trackedItems"] = [{**target, **changes}]
        assert not check()["comparable"] and check()["change"] is None
    card["trackedItems"] = [target]
    report["analysisWindow"]["end"] = "2026-11-07"
    assert not check()["comparable"]

    # A pre-object shop alert has an exact ID, but no proof of daily coverage for a week.
    from decision_review import shop_object_key
    legacy = dict(kind="shop", shop="A", days=1, unit="件", start="2026-10-31", end="2026-10-31",
                  recorded="2026-11-01", source="apparel", clean=True, base="5", lagDays=0, shopCoverageDigest="shops-A-B")
    report["definition"]["units"]["unit"] = "件"
    report["review"]["days"] = 1
    report["analysisWindow"] = dict(start="2026-11-08", end="2026-11-08")
    report["decision"]["source"] = "apparel"
    shop = {**target, "objectType": "shop", "objectKey": shop_object_key("A"), "name": "A",
            "current": 8, "currentDays": 1, "priorDays": 1}
    card.update(key="netSalesQty", trackedItems=[shop])
    assert apparel_followup.compare(legacy, report)["outcome"] == "改善"
    assert apparel_followup._identity(legacy) == apparel_followup._identity(
        dict(kind="netSalesQty", shop="A", objectType="shop", objectKey=shop["objectKey"]))
    shop.update(currentDays=7, priorDays=7)
    report["review"]["days"] = 7
    report["analysisWindow"]["start"] = "2026-11-02"
    legacy.update(days=7, start="2026-10-25")
    assert not apparel_followup.compare(legacy, report)["comparable"]
    legacy.update(objectCoverageDigest="only-A")
    assert apparel_followup.compare(legacy, report)["change"] == "3"
    shop.update(currentDays=6)
    assert not apparel_followup.compare(legacy, report)["comparable"]


def exercise_tracking():
    exercise_comparison()
    exercise_observations()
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
    # A pair of non-null totals alone cannot prove that the same shop has
    # activity for all seven days. Supply the per-object evidence explicitly.
    assert not apparel_tracking.evaluate(report, rules)["shopAlerts"]["items"]
    evidence = {key: dict(current=row["netSalesQty"], prior=report["previous"]["metrics"]["channelSellThrough"][key]["netSalesQty"],
                          comparable=True, currentDays=7, priorDays=7)
                for key, row in report["metrics"]["channelSellThrough"].items()
                if key in report["previous"]["metrics"]["channelSellThrough"]}
    report["shopComparisons"] = apparel_tracking.shop_comparisons(report, evidence, True)
    rates = {row["id"]: row["rateReason"] for row in report["shopComparisons"]}
    assert rates["C"] == "前期净销量为零" and rates["D"] == "前期净销量为负"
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


def exercise_observations():
    weekly = dict(method="listing", days=7, clean=True, lagDays=0, shopCoverageDigest="AB",
                  recorded="2026-12-24", start="2026-12-17", end="2026-12-23", due="2027-01-01")
    today = dict(checked="2027-01-01", startDate="2026-12-25", endDate="2026-12-31", comparable=True,
                 current="100", change="20", outcome="改善")
    assert review_observations.can_observe(weekly, today)
    later = {**weekly, "execution": dict(recorded="2026-12-25", start="2026-12-18", end="2026-12-24",
                                       due="2027-01-02", reviewDate="2027-01-02")}
    assert review_observations.next_review(later) == "2027-01-02"
    assert not review_observations.can_observe(later, today)
    assert review_observations.can_observe(later, {**today, "checked": "2027-01-02",
                                                  "startDate": "2026-12-26", "endDate": "2027-01-01"})
    assert not review_observations.can_observe({**weekly, "method": None}, today)
    assert not review_observations.can_observe({**weekly, "end": "2026-12-22"}, today)
    saved = review_observations.update(weekly, review_observations.signable(weekly, today), observe=True)
    assert review_observations.next_review(saved) == "2027-01-08"
    assert review_observations.scheduled_result(saved, today) == today
    overlap = {**today, "checked": "2027-01-07", "startDate": "2026-12-31", "endDate": "2027-01-06"}
    assert not review_observations.can_observe(saved, overlap)
    not_yet = review_observations.scheduled_result(saved, overlap)
    assert not_yet["awaitingReview"] and not not_yet["comparable"] and not_yet["change"] is None
    full = {**today, "checked": "2027-01-08", "startDate": "2027-01-01", "endDate": "2027-01-07"}
    assert review_observations.can_observe(saved, full)
    unverified = {**full, "current": None, "change": None, "comparable": False, "outcome": "本期缺少同一对象"}
    failed = review_observations.update(saved, review_observations.signable(saved, unverified), observe=True)
    assert failed["observations"][0] == saved["observations"][0]
    assert failed["observations"][1]["current"] is None and not failed["observations"][1]["comparable"]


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
    def access():
        return request(role="viewer", route=ROUTE + "?access=1")

    before = access()
    assert report["freshness"] == before["freshness"] and before["revision"] == first["revision"]
    assert before["freshness"] != request(route=ROUTE + "?access=1")["freshness"]
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-independent-events") as db:
        for index, (who, where, status) in enumerate((
            ("other", sandbox, "success"), (owner, "other", "success"), (owner, sandbox, "failed"),
        )):
            record_audit_event(db, request_key=f"independent-event-{index}", user_workspace_key=who,
                               workspace_key=where, actor="fixture", role="editor", source="frontend",
                               object_type="data-source-import", object_key=bindings["aftersalesHeader"],
                               action="replace", status=status)
        db.commit()
    assert before == access()
    for mapping in ("talent-map", "talent"):
        with workspace_database(store.descriptor, project_root=ROOT, purpose="review-host-change") as db:
            record_audit_event(db, request_key="host-change-" + mapping, user_workspace_key=owner,
                               workspace_key=sandbox, actor="fixture", role="editor", source="frontend",
                               object_type=mapping, object_key="host", action="update")
            db.commit()
        changed = access()
        assert changed["freshness"] != before["freshness"] and changed["revision"] == before["revision"]
        before = changed
    # The last snapshot is deliberately quiet. Move the synthetic returns to that day.
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-followup-fixture") as db:
        db.execute(f'UPDATE {quote_identifier(bindings["aftersalesHeader"])} SET modified=?',
                   [report["review"]["asOf"]])
        record_audit_event(db, request_key="same-count-update", user_workspace_key=owner, workspace_key=sandbox,
                           actor="fixture", role="editor", source="frontend", object_type="data-source-import",
                           object_key=bindings["aftersalesHeader"], action="replace")
        db.commit()
    updated = access()
    assert updated["freshness"] != before["freshness"] and updated["revision"] == first["revision"]
    active_report = request(review, route="/api/apparel-metrics", role="viewer")
    assert active_report["freshness"] == updated["freshness"] and active_report["rowCounts"] == report["rowCounts"]
    for card in active_report["decision"]["cards"]:
        assert card["value"] == card["current"] == active_report["metrics"][card["key"]]
        assert card["items"] and card["currentDays"] == 1
    stale = exercise_followups(request, scope, review, active_report["followup"])
    after = access()
    assert after["freshness"] != updated["freshness"] and after["revision"] == updated["revision"]
    # Legacy rows can still be closed. Recalculation never rewrites older outcomes.
    old_closed = request(review, route="/api/apparel-metrics")["followup"]["history"][0]
    legacy = dict(kind="shop", shop="archived", key="legacy-shop", label="店铺净销量 · archived", base="2", unit="件",
                  recorded="2000-01-02", start="2000-01-01", end="2000-01-01", days=1, task="原跟进", reason="原预警")
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-legacy-shop") as db:
        db.execute(f'INSERT INTO "{apparel_followup.TABLE}" VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,NULL,NULL)',
                   (owner, sandbox, first["revision"], legacy["key"], json.dumps(legacy), legacy["recorded"]))
        db.commit()
    old, = request(review, route="/api/apparel-metrics")["followup"]["active"]
    assert not old["comparable"] and old["ticket"]["action"] == "close"
    assert request({**scope, "requestKey": "legacy-close", "ticket": old["ticket"], "confirm": True},
                   route="/api/apparel-followup")["committed"]
    after = request(review, route="/api/apparel-metrics")["followup"]
    assert not after["active"] and old_closed in after["history"]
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

    impact = check_receipts(request, scope, first, clone["key"])

    def competing(period):
        return request({**create, "revision": first["revision"], "plan": {**plan, "review": period},
                        "impactKey": impact["impactKey"]}, expected=None)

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
    catalog = request({"describe": True}, role="viewer", route=route)
    assert [r["key"] for r in catalog["quickRoles"]] == ["orders", "sales"]
    for roles in (("orders",), ("sales",), ("orders", "sales")):
        preview = dict(review="latest", bindings={k: bindings[k] for k in roles})
        answer = request(preview, role="viewer", route=route)
        assert set(answer["rowCounts"]) == set(roles) and not answer["followup"]["saved"]
        drill = dict(bindings=preview["bindings"], metric=answer["decision"]["cards"][0]["key"],
                     evidence=answer["decision"]["evidence"], action="records", period="current", page=1, path=[])
        page = request(drill, role="viewer", route=route)
        assert page["value"] == answer["decision"]["cards"][0]["value"] and "followup" not in page
        assert not any(row["host"] for row in page["rows"])
        request(drill, role="", route=route, expected=401)
        request(drill, role="owner", route=route, expected=400)
        request(drill, role="viewer", target=clone["key"], route=route, expected=400)
        request({**drill, "bindings": bindings}, role="viewer", route=route, expected=400)
        assert all(not item["ticket"] and not item["options"] for item in answer["followup"]["suggestions"])
        request(preview, role="", route=route, expected=401)
        request(preview, target=clone["key"], route=route, expected=400)
        request({**preview, "reviewRevision": final["revision"]}, route=route, expected=400)
        request({**preview, "rules": rules}, route=route, expected=400)
        request({**scope, "plan": preview, "revision": final["revision"]}, expected=400)
    assert request() == final
    orders, sales = (quote_identifier(bindings[k]) for k in ("orders", "sales"))
    previous = date.fromisoformat(request(query, route=route)["review"]["today"]) - timedelta(days=2)
    with (patch("apparel_metrics._shanghai_today", return_value=previous),
          patch("apparel_followup._shanghai_today", return_value=previous)):
        earlier = request(query, route=route)
        baseline = earlier["decision"]["cards"][0]
        assert baseline["clean"] and not baseline["comparable"] and baseline["previous"] is baseline["delta"] is None
        option = earlier["followup"]["suggestions"][0]["options"][0]
        ticket = option["ticket"]
        assert ticket["item"]["kind"] == "orderLines" and ticket["item"]["base"] in ("1", "1.0")
        assert ticket["item"]["shopCoverageDigest"] == baseline["shopCoverageDigest"]
        register = dict(**scope, ticket=ticket, requestKey="platform-method", confirm=True)
        tampered = {**ticket, "item": {**ticket["item"], "method":"unknown"}}
        request({**register, "ticket": tampered}, route="/api/apparel-followup", expected=400)
        # Even without a physical row change the start of a dependent update invalidates a prior offer.
        item = dict(tableKey=bindings["orders"], jobKey="pending-job", status="failed")
        with patch("import_update_batch.update_batches", return_value=[dict(started=True, items=[item])]):
            blocked = request(query, route=route)
            assert not blocked["followup"]["suggestions"]
            assert all(not card["clean"] and card["updatePause"] for card in blocked["decision"]["cards"])
            request({**register, "requestKey": "platform-mixed-start"}, route="/api/apparel-followup", expected=409)
        # A changed row with the same table identity and count invalidates a pending confirmation.
        with workspace_database(store.descriptor, project_root=ROOT, purpose="trade-stale") as db:
            db.execute(f"""UPDATE {orders} SET "店铺标记"='B' WHERE id=2""")
            db.commit()
        rejected = request({**register, "requestKey": "platform-stale-start"}, route="/api/apparel-followup", expected=409)
        assert rejected["committed"] is False and rejected["code"] == "APPAREL_REVIEW_PLAN_CONFLICT"
        assert not request(query, route=route)["followup"]["active"]
        with workspace_database(store.descriptor, project_root=ROOT, purpose="trade-original") as db:
            db.execute(f"""UPDATE {orders} SET "店铺标记"='A' WHERE id=2""")
            db.commit()
        assert request(register, route="/api/apparel-followup")["committed"]
    # Reproduce a new single-period shop and an unsettled refund while a real
    # follow-up is open. Neither card may issue new action/method tickets.
    with workspace_database(store.descriptor, project_root=ROOT, purpose="trade-partial") as db:
        db.execute(f"""UPDATE {orders} SET "店铺标记"='B' WHERE id=2""")
        db.execute(f"""UPDATE {sales} SET "售后状态"='处理中' WHERE id=3""")
        db.commit()
    limited = request(query, route=route)
    a, b = limited["decision"]["cards"]
    assert a["currentOnlyShops"] == b["pendingRefunds"] == 1
    assert a["delta"] is b["delta"] is None and not limited["followup"]["suggestions"]
    active = limited["followup"]["active"][0]
    assert not active["comparable"] and "来源覆盖" in active["outcome"] and active["change"] is None
    with workspace_database(store.descriptor, project_root=ROOT, purpose="trade-complete") as db:
        db.execute(f"""UPDATE {orders} SET "店铺标记"='A' WHERE id=2""")
        db.execute(f"""UPDATE {sales} SET "售后状态"='退款成功' WHERE id=3""")
        db.commit()
    assert request(register, route="/api/apparel-followup")["replayed"]
    for ticket_key in ("ticket", "observeTicket"):
        failed = request({**scope, "ticket": active[ticket_key], "requestKey": "platform-stale-" + ticket_key,
                          "confirm": True}, route="/api/apparel-followup", expected=409)
        assert failed["committed"] is False
    report = request(query, route=route)
    submissions, refunds = report["decision"]["cards"]
    assert submissions["adverse"] and submissions["delta"] == -1 and submissions["currentDays"] == 1
    assert report["decision"]["empty"] == {"orders": 0, "sales": 1}
    assert report["rowCounts"]["sales"] == 9 and refunds["invalidDates"] == 0
    assert refunds["comparable"] and refunds["delta"] == -2.55
    active = report["followup"]["active"][0]
    assert "sourceVersion" not in active and not active.get("observations")
    assert active["outcome"] == "改善" and active["task"] == option["task"]
    assert request({**register, "ticket":active["ticket"], "requestKey":"platform-close"},
                   route="/api/apparel-followup")["committed"]
    closed = request(query, route=route)["followup"]["history"][0]
    assert closed["method"] == option["code"] and closed["comparable"] and closed["source"] == "platform"
    weekly = request({**query,"review":"last7"}, route=route)
    assert all(not c["comparable"] and c["delta"] is None for c in weekly["decision"]["cards"])
    with workspace_database(store.descriptor, project_root=ROOT, purpose="trade-fixture") as db:
        db.execute(f"""UPDATE {orders} SET "子订单编号"='11' WHERE id=6""")
        db.execute(f"""UPDATE {sales} SET "退商品金额（元）"='1.234' WHERE id=1""")
        db.execute(f"""UPDATE {sales} SET "售后申请时间"='无日期' WHERE id=5""")
        db.commit()
    bad = request(query, route=route)
    a,b = bad["decision"]["cards"]
    assert a["rejected"] == 1 and a["value"] == 1 and not a["comparable"]
    assert b["invalidDates"] == b["rejected"] == 1 and b["value"] == 4.1
    assert not b["comparable"] and not bad["followup"]["suggestions"]
    assert bad["followup"]["history"][0] == closed
    exercise_object_followups(request, scope, query, store.descriptor, previous)
    exercise_execution(request, scope, query, store.descriptor, previous + timedelta(days=5))
    with workspace_database(store.descriptor, project_root=ROOT, purpose="review-closed-pages") as db:
        check_current_pages(db, final["revision"])
    check_archives(request, root, control, scope, first, final, stale, clone["key"])
    from scripts.lib.review_basis_checks import check_basis
    check_basis(request, scope, root, store.descriptor)


def exercise_execution(request, scope, query, descriptor, today):
    """Keep the original task when recording actual execution, including after a day boundary."""
    from contextlib import contextmanager
    from datetime import timedelta

    @contextmanager
    def day(offset):
        value = today + timedelta(days=offset)
        with (patch("apparel_metrics._shanghai_today", return_value=value),
              patch("apparel_followup._shanghai_today", return_value=value)):
            yield value

    def row(name, group="active", role="editor"):
        data = request(query, role=role, route="/api/apparel-metrics")["followup"]
        return next(x for x in data[group] if x.get("objectName") == name and x["kind"] == "orderLines")

    def send(ticket, key, **options):
        return request(dict(**scope, requestKey=key, confirm=True, ticket=ticket),
                       route="/api/apparel-followup", **options)

    orders = quote_identifier(query["bindings"]["orders"])
    rows = [("执行店", f"{name}-{offset}-{i}", name, str(today + timedelta(days=offset)))
            for name in ("当日", "隔日", "取消") for offset, n in enumerate([7, 2, 4, 7, 5], -2)
            for i in range(n)]
    with workspace_database(descriptor, project_root=ROOT, purpose="task-execution") as db:
        db.execute(f"DELETE FROM {orders}")
        db.executemany(f'''INSERT INTO {orders} ("店铺标记","子订单编号","商品ID","订单提交时间")
                           VALUES (?,?,?,?)''', rows)
        db.commit()
    with day(0):
        for name in ("当日", "隔日", "取消"):
            assert send(row(name, "suggestions")["ticket"], "task-" + name)["committed"]
        same = row("当日")
        assert not same.get("method") and not row("当日", role="viewer").get("options")
        ticket = same["options"][0]["ticket"]
        assert ticket["action"] == "execute"
        send(ticket, "execute-viewer", role="viewer", expected=403)
        send(ticket, "execute-owner", role="owner", expected=400)
        edited = {**ticket["item"], "execution": {**ticket["item"]["execution"], "base": "99"}}
        send({**ticket, "item": edited}, "execute-edited", expected=400)
        with patch("product_hardening._insert_audit_event", side_effect=RuntimeError("审计不可用")):
            send(ticket, "execute-failure", expected=500)
        assert not row("当日").get("method")
        before = request(route=IMPACT)
        with ThreadPoolExecutor(2) as pool:
            attempts = list(pool.map(lambda n: send(ticket, "execute-" + str(n), expected=None), (1, 2)))
        assert sorted(status for status, _ in attempts) == [200, 400], attempts
        # Executing a task changes its meaning even though all three counts stay the same.
        after = request(route=IMPACT)
        assert all(before[k] == after[k] for k in ("pending", "closed", "samples", "revision"))
        assert before["impactKey"] != after["impactKey"]
        request(dict(**scope, plan=None, revision=before["revision"], impactKey=before["impactKey"]), expected=409)
        assert request(route=IMPACT) == after
        key = dict(attempts)[200]["audit"]["requestKey"]
        receipt = request(route="/api/apparel-followup?action=execute&requestKey=" + key)
        assert receipt["status"] == "committed" and receipt["eventKey"] == dict(attempts)[200]["audit"]["eventKey"]
        assert send(ticket, key)["replayed"]
        send(same["ticket"], "execute-old-close", expected=400)
        executed = row("当日")
        assert executed["key"] == same["key"] and executed["recorded"] == executed["execution"]["recorded"]
        assert executed["nextReview"] == str(today + timedelta(days=2)) and not executed.get("options")
        assert send(row("取消")["ticket"], "pure-close")["committed"]
        assert not row("取消", "history").get("method")
        expired = row("隔日")["options"][0]["ticket"]
    with day(1) as second:
        send(expired, "execute-expired", expected=409)
        pending = row("隔日")
        ticket = pending["options"][0]["ticket"]
        item = dict(tableKey=query["bindings"]["orders"], jobKey="job", status="unknown")
        with patch("import_update_batch.update_batches", return_value=[dict(started=True, items=[item])]):
            held = row("隔日")
            assert held["updatePause"] and not held["ticket"] and not held["options"]
            send(ticket, "execute-while-updating", expected=409)
        with workspace_database(descriptor, project_root=ROOT, purpose="task-baseline") as db:
            db.execute(f'''UPDATE {orders} SET "商品ID"='更正' WHERE "子订单编号"='隔日--1-1' ''')
            db.commit()
        changed = row("隔日")
        assert float(changed["base"]) == 2 and float(changed["changedBase"]) == 1
        assert "changedBase" not in changed["ticket"]["item"]
        with workspace_database(descriptor, project_root=ROOT, purpose="task-refill") as db:
            db.execute(f'''UPDATE {orders} SET "商品ID"='隔日' WHERE "子订单编号"='隔日--1-1' ''')
            db.execute(f'''UPDATE {orders} SET "商品ID"='已改' WHERE "商品ID"='隔日' AND "订单提交时间"=?''', [str(today)])
            db.commit()
        send(ticket, "execute-stale", expected=409)
        assert not row("隔日").get("options")
        with workspace_database(descriptor, project_root=ROOT, purpose="task-refill") as db:
            db.execute(f'''UPDATE {orders} SET "商品ID"='隔日' WHERE "商品ID"='已改' ''')
            db.commit()
        assert send(row("隔日")["options"][0]["ticket"], "execute-next")["committed"]
        active = row("隔日")
        assert active["recorded"] == str(today) and float(active["base"]) == 2
        assert active["execution"]["recorded"] == str(second) and float(active["execution"]["base"]) == 4
        assert active["nextReview"] == str(today + timedelta(days=3))
    with day(2):
        assert row("当日")["observeTicket"] and not row("隔日")["observeTicket"]
        assert row("隔日")["awaitingReview"]
    with day(3):
        final = row("隔日")
        assert float(final["current"]) == 5 and float(final["change"]) == 1
        assert send(final["observeTicket"], "execute-observe")["committed"]
        with workspace_database(descriptor, project_root=ROOT, purpose="same-day-correction") as db:
            db.execute(f'''UPDATE {orders} SET "商品ID"='补正'
                        WHERE "子订单编号" LIKE '隔日-2-%' AND "子订单编号"!='隔日-2-0' ''')
            db.commit()
        corrected = row("隔日")
        assert float(corrected["current"]) == 5 and corrected["outcome"] == "改善"
        assert float(corrected["remeasured"]["current"]) == 1 and corrected["remeasured"]["outcome"] == "恶化"
        assert not corrected["observeTicket"] and corrected["observations"][0]["current"] == corrected["current"]
        assert send(row("隔日")["ticket"], "execute-finish")["committed"]
        stored = row("隔日", "history")
        assert stored["outcome"] == "改善" and "remeasured" not in stored and float(stored["current"]) == 5
        assert stored["execution"] == active["execution"] and stored["base"] == pending["base"]
        assert len(stored["observations"]) == 1 and float(stored["observations"][0]["change"]) == 1
    with workspace_database(descriptor, read_only=True, project_root=ROOT, purpose="task-audit") as db:
        count = db.execute('''SELECT count(*) FROM "操作审计" WHERE "对象类型"='apparel-followup' AND "动作"='execute'
                        AND "用户工作区键"=? AND "沙盒工作区键"=?''', (scope["userWorkspaceKey"], scope["workspaceKey"])).fetchone()[0]
        assert count == 2


def exercise_object_followups(request, scope, query, descriptor, recorded):
    """Three active objects fall below the display limit while an unrelated shop grows."""
    from datetime import timedelta

    def fetch(**options):
        return request(query, route="/api/apparel-metrics", **options)

    def save(ticket, key, entry=None, **options):
        return request({**scope, "ticket": ticket, "confirm": True, "requestKey": key,
                        **({"entry": entry} if entry is not None else {})},
                       route="/api/apparel-followup", **options)

    orders = quote_identifier(query["bindings"]["orders"])
    rows = []
    def sales(shop, product, host, counts):
        for offset, n in zip((-2, -1, 0, 1), counts):
            day = str(recorded + timedelta(days=offset))
            for _ in range(n):
                rows.append((shop, f"L{len(rows)}", product, host, "同名", day))

    sales("A", "P1", "10001234", [6, 2, 2, 5])
    sales("A", "P2", "20001234", [3, 3, 1, 1])
    sales("B", "P2", "10001234", [1, 1, 1, 30])
    for n in range(6):
        sales(f"C{n}", f"X{n}", f"H{n}", [1, 1, 4, 1])
    with workspace_database(descriptor, project_root=ROOT, purpose="review-objects") as db:
        db.execute(f"DELETE FROM {orders}")
        db.executemany(f'''INSERT INTO {orders} ("店铺标记","子订单编号","商品ID","达人ID","达人昵称","订单提交时间")
                            VALUES (?,?,?,?,?,?)''', rows)
        db.commit()
    with (patch("apparel_metrics._shanghai_today", return_value=recorded),
          patch("apparel_followup._shanghai_today", return_value=recorded)):
        original = fetch()
        choices = [x for x in original["followup"]["suggestions"] if x["kind"] == "orderLines" and x.get("objectKey")]
        by_type = {kind: next(x for x in choices if x["objectType"] == kind and float(x["base"]) == value)
                   for kind, value in (("host", 2), ("product", 2), ("shop", 5))}
        keys = {x["objectKey"] for x in by_type.values()}
        assert len(keys) == 3 and all(len(key) == 64 for key in keys)
        assert "10001234" not in json.dumps(choices)
        host = by_type["host"]["options"][0]["ticket"]
        altered = {**host, "item": {**host["item"], "objectKey": by_type["product"]["objectKey"]}}
        save(altered, "object-alter", expected=400)
        save(host, "object-other-role", role="owner", expected=400)
        save(host, "object-viewer", role="viewer", expected=403)
        with patch("apparel_followup.MAX_ACTIVE", 1):
            assert save(host, "object-host")["committed"] and save(host, "object-host")["replayed"]
            save(by_type["shop"]["ticket"], "object-over-limit", expected=400)
            assert all(not x["ticket"] and not x["options"] for x in fetch()["followup"]["suggestions"])
        save(by_type["host"]["ticket"], "object-duplicate", expected=400)
        product = by_type["product"]["options"][0]["ticket"]
        entry = {"note": "内部说明甲", "goal": "保持 4 单", "reviewDate": str(recorded + timedelta(days=2))}
        for bad in (False, [], {}, {"note": "a" * 241}, {"goal": "b" * 101}, {"reviewDate": str(recorded)},
                    {"reviewDate": "2026-02-30"}, {"reviewDate": 12}, {"note": " \n"}, {"goal": "x\u202ey"},
                    {"method": "listing"}, {"base": "9999"}, {"due": "2026-01-12"}, {"observations": []}):
            invalid = save(product, "invalid-entry", bad, expected=400)
            assert invalid["code"] == "APPAREL_FOLLOWUP_ENTRY_INVALID" and invalid["committed"] is False
        assert save(product, "object-product", entry)["committed"]
        assert save(product, "object-product", entry)["replayed"]
        save(product, "object-product", {**entry, "goal": "不同目标"}, expected=409)
        assert save(by_type["shop"]["options"][0]["ticket"], "object-shop")["committed"]
        view = fetch(role="viewer")["followup"]
        assert len(view["active"]) == 3 and all(not x["ticket"] and not x["comparable"] for x in view["active"])
        assert all(not x["observeTicket"] for x in fetch()["followup"]["active"])
        assert not any(x.get("objectKey") in keys for x in view["suggestions"])
        temporary = request({**query, "review": "yesterday"}, route="/api/apparel-metrics")["followup"]
        assert not temporary["saved"] and not temporary["active"] and not temporary["experience"]
        assert all(not x["ticket"] and not x["options"] for x in temporary["suggestions"])
        pending, delayed = [x for x in choices if x["objectType"] == "shop" and x["objectKey"] not in keys][:2]
        assert save(pending["ticket"], "object-pending")["committed"]
        future = {"reviewDate": str(recorded + timedelta(days=3))}
        assert save(delayed["options"][0]["ticket"], "object-delayed", future)["committed"]

    def change_host(identifier, name):
        with workspace_database(descriptor, project_root=ROOT, purpose="review-rename-host") as db:
            db.execute(f'''UPDATE {orders} SET "达人ID"=?, "达人昵称"=? WHERE "店铺标记"='A' AND "商品ID"='P1' ''',
                       (identifier, name))
            db.commit()

    change_host("", "同名")
    missing = next(x for x in fetch()["followup"]["active"] if x["objectType"] == "host")
    assert not missing["comparable"] and missing["current"] is missing["change"] is None
    change_host("10001234", "改名")
    result = fetch()
    card = result["decision"]["cards"][0]
    assert keys | {x["objectKey"] for x in (pending, delayed)} == {row["objectKey"] for row in card["trackedItems"]}
    assert keys.isdisjoint(row.get("objectKey") for row in card["items"])
    rows = result["followup"]["active"]
    task = next(x for x in rows if x["objectKey"] == pending["objectKey"])
    assert not task["observeTicket"] and "未记录行动" in task["outcome"] and task["current"] is not None
    assert save(task["ticket"], "object-pending-close")["committed"]
    scheduled = next(x for x in rows if x["objectKey"] == delayed["objectKey"])
    assert scheduled["awaitingReview"] and scheduled["current"] is scheduled["change"] is None
    assert scheduled["nextReview"] == future["reviewDate"] and not scheduled["observeTicket"]
    active = {x["objectType"]: x for x in rows if x["objectKey"] in keys}
    for kind, change in (("host", 3), ("product", 3), ("shop", 1)):
        row = active[kind]
        assert row["outcome"] == "改善" and float(row["change"]) == change
        assert row["startDate"] == row["endDate"] == str(recorded + timedelta(days=1))
    host = active["host"]
    assert "改名" in host["currentObjectName"] and host["objectKey"] == by_type["host"]["objectKey"]
    close = host["ticket"]
    save({**close, "item": {**close["item"], "change": "9999"}}, "object-change", expected=400)
    assert save(close, "object-close")["committed"] and save(close, "object-close")["replayed"]
    done = fetch()["followup"]
    assert done["history"][0]["objectKey"] == host["objectKey"]
    experience, = [x for x in done["experience"] if x["objectType"] == "host"]
    assert experience["improved"] == experience["total"] == 1 and experience["method"] == host["method"]
    assert host["objectKey"] not in str(experience) and "ticket" not in experience
    assert any(x.get("objectType") == "host" and x["kind"] == experience["kind"]
               and any(o["code"] == experience["method"] and o["ticket"]["item"]["objectKey"] == x["objectKey"]
                       for o in x["options"]) for x in done["suggestions"])

    # Only explicit observations are persisted. Changing a note cannot reuse a request ID,
    # and an earlier close ticket cannot erase another tab's newer observation.
    def current(**options):
        return next(x for x in fetch(**options)["followup"]["active"] if x["objectType"] == "product")

    row = active["product"]
    assert all(row[k] == v for k, v in entry.items())
    assert not current(role="viewer")["observeTicket"] and active["shop"]["observeTicket"]
    observe = row["observeTicket"]
    assert not any(k in observe["item"] for k in ("note", "goal", "observations"))
    save(observe, "observe-denied", role="viewer", expected=403)
    save(observe, "observe-wrong-actor", role="owner", expected=400)
    save(observe, "observe-modify", entry, expected=400)
    save({**observe, "action": "close"}, "observe-swapped", expected=400)
    for field in ("endDate", "checked", "recordDigest", "current"):
        save({**observe, "item": {**observe["item"], field: "changed"}}, "observe-alter", expected=400)
    with patch("product_hardening._insert_audit_event", side_effect=RuntimeError("审计不可用")):
        save(observe, "observe-audit", expected=500)
    assert "observations" not in current()
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(lambda key: save(observe, key, expected=None), ("observe-first", "observe-race")))
    assert sorted(status for status, _ in outcomes) == [200, 400], outcomes
    saved_key = dict(outcomes)[200]["audit"]["requestKey"]
    assert save(observe, saved_key)["replayed"]
    save(row["ticket"], "stale-close", expected=400)
    point, = current()["observations"]
    assert point["outcome"] == "改善" and float(point["change"]) == 3 and not current()["observeTicket"]
    next_day = recorded + timedelta(days=3)
    assert point["nextReview"] == str(next_day)
    with workspace_database(descriptor, project_root=ROOT, purpose="review-next-day") as db:
        # Same coverage, different direction. Compare with the original two orders, never the last five.
        db.execute(f'''INSERT INTO {orders} ("店铺标记","子订单编号","商品ID","达人ID","达人昵称","订单提交时间")
                    SELECT "店铺标记",concat('next-',MIN("子订单编号")),"商品ID","达人ID","达人昵称",?
                    FROM {orders} GROUP BY ALL''', [str(next_day - timedelta(days=1))])
        db.commit()
    with (patch("apparel_metrics._shanghai_today", return_value=next_day),
          patch("apparel_followup._shanghai_today", return_value=next_day)):
        save(observe, "observe-backdate", expected=409)
        scheduled = next(x for x in fetch()["followup"]["active"] if x["objectKey"] == delayed["objectKey"])
        assert scheduled["observeTicket"] and scheduled["checked"] == future["reviewDate"]
        second = current()
        assert second["outcome"] == "恶化" and float(second["change"]) == -1
        assert save(second["observeTicket"], "observe-second")["committed"]
        final = current()
        assert final["observations"][0] == point and final["observations"][1]["outcome"] == "恶化"
        assert not final["observeTicket"] and "observations" not in final["ticket"]["item"]
        assert save(final["ticket"], "observe-close")["committed"]
        closed = fetch()["followup"]
        last = next(x for x in closed["history"] if x["key"] == row["key"])
        assert last["observations"] == final["observations"] and last["base"] == row["base"]
        assert last["note"] == entry["note"] and last["goal"] == entry["goal"]
        stats, = [x for x in closed["experience"] if x["objectType"] == "product"]
        assert stats["total"] == stats["worsened"] == 1 and entry["note"] not in str(closed["experience"])
    with workspace_database(descriptor, project_root=ROOT, read_only=True, purpose="review-action-audit") as db:
        audit = db.execute('''SELECT "动作", "详情JSON" FROM "操作审计" WHERE "对象类型"='apparel-followup'
            AND "用户工作区键"=? AND "沙盒工作区键"=?''', (scope["userWorkspaceKey"], scope["workspaceKey"])).fetchall()
        assert sum(action == "observe" for action, _ in audit) == 2
        assert all(entry["note"] not in text and entry["goal"] not in text for _, text in audit)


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

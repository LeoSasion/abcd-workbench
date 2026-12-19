"""Dashboard save and two-tab HTTP checks for the isolated, authenticated review fixture."""
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from dashboard_save import DashboardAppendConflict, prepare_dashboard_save
from workspace_database import workspace_database

ROOT = Path(__file__).resolve().parents[1]


def exercise_dashboard_save():
    """Exercise the save proposal independently of HTTP, storage and grant issuance."""
    chart_fields = {
        "secondaryDimension": "region", "secondaryMeasure": "units",
        "secondaryAggregation": "sum", "histogramBins": 25,
    }
    payload = {
        "widgets": [
            {"id": "note", "title": "说明", "type": "text", "tableKey": "sales", "dataMode": "relationship",
             "measure": "amount", "filters": [{"field": "sku"}], "textContent": "测试", "crossFilter": True},
            {"id": "chart", "title": "图表", "type": "bar", "dataMode": "relationship", **chart_fields,
             "relationship": {"aggregation": "count"}, "analysisDefinition": {"status": "ready"},
             "analysisDefinitionDigest": "stale", "analysisReceipt": {"receiptKey": "receipt"}},
        ],
        "layout": [{"i": "chart", "x": 1}, {"i": "note", "x": 2}],
        "filters": [{"id": "f", "field": " sku ", "targetMode": "selected",
                     "sourceWidgetId": "missing", "targetWidgetIds": ["old", " chart ", "missing", "old"]}],
    }
    original = deepcopy(payload)
    save = prepare_dashboard_save(
        payload, dashboard_key="demo", change_source="ai", timestamp="2026-01-01T00:00:00", retained_ids=["old"],
    )

    def normalize(raw, key):
        assert not key and raw == {"aggregation": "count"}
        return {"relationKey": "temporary", "joinType": "left"}

    rows = save.widget_rows(normalize)
    note, chart = (json.loads(row[5]) for row in rows)
    assert {key: chart[key] for key in chart_fields} == chart_fields
    assert rows[0][4] == "" and note["dataMode"] == "table" and note["measure"] == ""
    assert not note["crossFilter"] and note["filters"] == [] and note["textContent"] == "测试"
    assert note["layout"]["x"] == 2 and chart["layout"]["x"] == 1
    assert chart["relationship"] == {"aggregation": "count", "joinType": "left"}
    assert chart["analysisDefinition"]["status"] == "blocked" and chart["analysisReceipt"]["status"] == "failed"
    assert chart["analysisReceiptKey"] == "receipt"
    rule = save.filters[0]
    assert rule["field"] == "sku" and rule["targetWidgetIds"] == ["old", "chart"]
    saved = [{"模块键": "old", "排序": 10, "启用": 1}, {"模块键": "hidden", "排序": 40, "启用": 0}]
    current = {"config": {"name": "原看板", "sort": 30, "filters": [{}]}}
    adjusted, proposal = save.grant_proposal(rows, current, saved)
    assert [row[7] for row in adjusted] == [50, 60] and proposal["widgets"][:2] == saved
    assert proposal["config"]["name"] == "原看板" and proposal["config"]["sort"] == 30
    assert "canvasWidthMode" not in proposal["config"] and "sourceWidgetId" not in proposal["config"]["filters"][0]
    assert save.grant_proposal(rows, current, proposal["widgets"]) == (adjusted, proposal)
    assert payload == original and rule["sourceWidgetId"] == "" and rows[0][7] == 10
    try:
        save.grant_proposal(rows, current, [saved[0], *proposal["widgets"][2:], saved[1]])
    except DashboardAppendConflict as error:
        assert str(error) == "追加组件顺序已变化，请重新确认"
    else:
        raise AssertionError("an append replay must still match the stored tail")


def exercise_templates(request, scope, table, descriptor):
    exercise_dashboard_save()
    route = "/api/dashboard-modules"
    key = "dashboard-review-fixture"
    data = request(route="/api/dashboard-data")
    nav = next(t for t in data["config"]["navigation"] if t["tableKey"] == table)
    source = {k: nav[k] for k in ("tableKey", "name", "id", "moduleKey")}
    source["columns"] = data["tableColumns"][table]
    intent = {**scope, "mode": "create", "revision": "", "sources": [source]}
    card = {"id": "sales", "title": "销售合计", "type": "metric", "measure": "amount",
            "aggregation": "sum", "tableKey": table}
    create = {"dashboardKey": key, "dashboardName": "销售趋势", "templateIntent": intent,
              "widgets": [card], "filters": [], "layout": [{"i": "sales", "x": 0, "y": 0, "w": 4, "h": 3}]}

    def page(payload):
        return next((d for d in payload["config"]["dashboards"] if d["key"] == key), None)

    request(create, route=route, role="viewer", expected=403)
    for patch_body, status, message in (
        ({"preserveWidgetIds": None}, 400, "保留组件必须是组件键数组"),
        ({"preserveWidgetIds": [], "widgets": None}, 403, "保留原组件的追加操作必须对应已确认的看板动作"),
        ({"layout": [None]}, 400, "layout 每一项必须是对象"),
        ({"widgets": [card, {}]}, 400, "widgets[1] 缺少 id、title 或 type"),
        ({"widgets": [{**card, "analysisDefinition": {"metrics": [None]}}]},
         400, "组件 sales 的 analysisDefinition.metrics 必须是对象数组"),
        ({"widgets": [{**card, "analysisDefinition": {"metrics": [{"unitValidation": "invalid"}]}}]},
         400, "组件 sales 的指标 unitValidation 必须是对象"),
        ({"widgets": [{**card, "analysisDefinitionDigest": "stale", "analysisDefinition": {"blockingReasons": 1}}]},
         400, "组件 sales 的 analysisDefinition.blockingReasons 必须是数组"),
        ({"filters": [{}]}, 400, "filters[0] 缺少 field"),
        ({"filters": [{"field": "modified", "operator": "between", "rollingDays": 1,
                       "sourceTableKey": table, "value": '["2000-01-01","2000-01-01"]'}]},
         400, "滚动筛选须在筛选中心选择来源表、日期字段和“介于”条件"),
    ):
        assert request({**create, **patch_body}, route=route, expected=status)["error"] == message
    for patch_intent in ({"workspaceKey": "other"}, {"userWorkspaceKey": "other"}, {"sources": []},
                         {"sources": [{**source, "id": -1}]}, {"sources": [{**source, "columns": []}]}):
        request({**create, "templateIntent": {**intent, **patch_intent}}, route=route, expected=409)
    request({**create, "widgets": [{**card, "measure": "missing"}]}, route=route, expected=409)
    expired = {"operator": "between", "field": "modified", "origin": "filter-center", "sourceTableKey": table,
               "value": '["2000-01-01","2000-01-07"]', "rollingDays": 7}
    request({**create, "filters": [expired]}, route=route, expected=409)
    with patch("product_hardening._insert_audit_event", side_effect=RuntimeError("模拟审计失败")):
        request(create, route=route, expected=500)
    assert page(request(route="/api/dashboard-data")) is None, "failed create left an empty dashboard"
    result = request(create, route=route, key="template-create")
    assert result["savedDashboardKey"] == key and result["savedDashboardModules"] == 1
    first = page(result)["templateRevision"]
    assert page(result)["templateWidgetCount"] == 1
    assert first and page(request(route="/api/dashboard-data"))["templateRevision"] == first
    replay = request(create, route=route, key="template-create")
    assert page(replay)["templateRevision"] == first
    assert replay["audit"]["replayed"] and replay["dashboardVersion"] == {**result["dashboardVersion"], "created": False}
    original_event = result["audit"]["eventKey"]

    def check_superseded_save():
        stale = request(create, route=route, key="template-create", expected=409)
        assert stale["code"] == "DASHBOARD_SAVE_SUPERSEDED" and stale["committed"] is True
        assert stale["audit"]["replayed"] and stale["audit"]["eventKey"] == original_event
        assert "dashboardVersion" not in stale and "config" not in stale

    request(create, route=route, expected=409)
    replace = {**create, "widgets": [{**card, "title": "新合计"}],
               "templateIntent": {**intent, "mode": "overwrite", "revision": first}}
    second = page(request(replace, route=route))["templateRevision"]
    assert first != second
    check_superseded_save()
    assert page(request(route="/api/dashboard-data"))["templateRevision"] == second
    conflict = request(replace, route=route, key="template-create", expected=409)
    assert conflict["code"] == "AUDIT_REQUEST_CONFLICT" and conflict["committed"] is False
    request(replace, route=route, expected=409)
    revert = {**create, "templateIntent": {**intent, "mode": "overwrite", "revision": second}}
    third = page(request(revert, route=route))["templateRevision"]
    assert third not in (first, second)
    check_superseded_save()  # Same content as the original request, but a new saved version.
    request(replace, route=route, expected=409)
    assert page(request(route="/api/dashboard-data"))["templateRevision"] == third

    # Two browser tabs opened the same revision. A stale write must create neither
    # an extra version nor a dashboard resurrected after deletion.
    update = {k: v for k, v in create.items() if k != "templateIntent"}
    update["expectedDashboardRevision"] = third
    request(update, route=route, role="viewer", expected=403)
    for invalid in (False, None, "", " ", first, "0" * 64, third[:63]):
        conflict = request({**update, "expectedDashboardRevision": invalid}, route=route, expected=409)
        assert conflict["code"] == "DASHBOARD_EDIT_CONFLICT" and conflict["committed"] is False

    def write_tab(tab):
        body = {**update, "widgets": [{**card, "title": tab}]}
        return request(body, route=route, expected=None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = list(pool.map(write_tab, ["经典版", "新版"]))
    assert sorted(code for code, _ in writes) == [200, 409], writes
    saved = next(result for code, result in writes if code == 200)
    current = page(saved)["templateRevision"]
    assert current != third
    # The editor never receives disabled cards. Simulate an existing archived card
    # and make sure an unrelated ordinary save cannot erase or re-enable it.
    with workspace_database(descriptor, project_root=ROOT, purpose="review-disabled") as db:
        db.execute('UPDATE "仪表盘模块" SET "启用"=0 WHERE "仪表盘键"=? AND "模块键"=?', (key, "sales"))
        db.commit()
    after_disable = request(route="/api/dashboard-data")
    assert not any(w["dashboardKey"] == key for w in after_disable["config"]["dashboardModules"])
    disabled_revision = page(after_disable)["templateRevision"]
    assert current != disabled_revision
    request({**update, "expectedDashboardRevision": current}, route=route, expected=409)
    collision = request({**update, "expectedDashboardRevision": disabled_revision}, route=route, expected=409)
    assert collision["code"] == "DASHBOARD_EDIT_CONFLICT" and not collision["committed"]
    kept = request({**update, "expectedDashboardRevision": disabled_revision,
                    "widgets": [{**card, "id": "visible"}],
                    "layout": [{**create["layout"][0], "i": "visible"}]}, route=route)
    assert page(kept)["templateWidgetCount"] == 2, "ordinary save erased a disabled card"
    assert [w["moduleKey"] for w in kept["config"]["dashboardModules"] if w["dashboardKey"] == key] == ["visible"]
    with workspace_database(descriptor, project_root=ROOT, purpose="review-disabled-check", read_only=True) as db:
        assert int(db.execute('SELECT "启用" FROM "仪表盘模块" WHERE "仪表盘键"=? AND "模块键"=?',
                              (key, "sales")).fetchone()[0]) == 0
    current = page(kept)["templateRevision"]
    target = "/api/dashboards/" + key
    request({"action": "update", "name": "过期改名", "expectedDashboardRevision": third}, route=target, expected=409)
    assert page(request(route="/api/dashboard-data"))["templateRevision"] == current

    copied_key = "dashboard-saved-copy"
    copy_intent = {**scope, "mode": "saved", "sourceKey": key, "revision": current}
    copy = {"dashboardKey": copied_key, "dashboardName": "销售副本", "copyIntent": copy_intent,
            "widgets": [{**card, "id": "copy-sales"}], "filters": [],
            "layout": [{**create["layout"][0], "i": "copy-sales"}]}
    for invalid in ({"userWorkspaceKey": "other"}, {"workspaceKey": "other"}, {"revision": third},
                    {"mode": "draft"}, {"revision": ""}, {"sourceKey": "missing"}):
        request({**copy, "copyIntent": {**copy_intent, **invalid}}, route=route, expected=409)
    request(copy, route=route, role="viewer", expected=403)
    with patch("product_hardening._insert_audit_event", side_effect=RuntimeError("模拟审计失败")):
        request(copy, route=route, expected=500)
    assert all(d["key"] != copied_key for d in request(route="/api/dashboard-data")["config"]["dashboards"])
    result = request(copy, route=route, key="save-copy-once")
    assert result["savedDashboardKey"] == copied_key and page(result)["templateRevision"] == current
    assert request(copy, route=route, key="save-copy-once")["audit"]["replayed"]
    request(copy, route=route, expected=409)
    request({"action": "delete", "expectedDashboardRevision": third}, route=target, expected=409)
    renamed = request({"action": "update", "name": "新名", "expectedDashboardRevision": current}, route=target)
    renamed_revision = page(renamed)["templateRevision"]
    assert renamed_revision != current
    request({"action": "delete", "expectedDashboardRevision": renamed_revision}, route=target)
    request({**update, "expectedDashboardRevision": renamed_revision}, route=route, expected=409)
    check_superseded_save()
    assert page(request(route="/api/dashboard-data")) is None
    recovered = request({**copy, "dashboardKey": "dashboard-draft-copy",
                         "copyIntent": {**copy_intent, "mode": "draft", "revision": ""},
                         "widgets": [{**card, "id": "local-draft"}],
                         "layout": [{**create["layout"][0], "i": "local-draft"}]}, route=route)
    assert recovered["savedDashboardKey"] == "dashboard-draft-copy" and page(recovered) is None


def _exercise_search_intersection(request, table):
    route = "/api/table-query"
    scope = {"tableKey": table, "mode": "detail", "columns": ["outer_oi_id", "sku_id", "amount"],
             "search": "JST-SKU-001", "searchColumns": ["outer_oi_id", "sku_id"]}
    initial = request(scope, route=route)["tableQuery"]["rows"]
    expected = [row for row in initial if "TMALL-OI" in row["outer_oi_id"]]
    assert 0 < len(expected) < len(initial)
    query = {**scope, "searchTerms": [" TMALL-OI ", "", "TMALL-OI"]}
    detail = request(query, route=route)["tableQuery"]
    assert detail["rows"] == expected and detail["filteredRows"] == len(expected)
    assert request({**query, "searchColumns": ["sku_id"]}, route=route)["tableQuery"]["filteredRows"] == 0
    assert request({**scope, "search": "TMALL-OI JST-SKU-001"}, route=route)["tableQuery"]["filteredRows"] == 0
    aggregate = {**query, "mode": "aggregate", "measure": "amount", "aggregation": "sum"}
    result = request(aggregate, route=route)["tableQuery"]
    assert result["filteredRows"] == len(expected)
    assert float(result["rows"][0][result["metricName"]]) == sum(float(row["amount"]) for row in expected)
    histogram = request({**aggregate, "histogram": {"field": "amount", "bins": 5}}, route=route)["tableQuery"]
    assert histogram["filteredRows"] == sum(row["记录数"] for row in histogram["rows"]) == len(expected)
    for invalid in ("TMALL-OI", ["valid", {}]):
        request({**scope, "searchTerms": invalid}, route=route, expected=400)


def exercise_view_edits(request, table):
    _exercise_search_intersection(request, table)
    data = request(route="/api/dashboard-data")
    module = next(m for m in data["config"]["navigation"] if m["tableKey"] == table)
    source_revision = module["sourceRevision"]
    config = {"columns": ["amount"], "search": "100", "searchTerms": ["SKU"], "searchColumns": ["amount", "sku_id"],
              "sort": {"field": "amount", "direction": "desc"},
              "filters": [{"field": "amount", "operator": "empty", "enabled": True, "value": ""}]}
    route = "/api/table-views"
    create = {"moduleKey": module["moduleKey"], "tableKey": table, "name": "明细筛选", "config": config,
              "expectedSourceRevision": source_revision}
    for bad in ({"expectedSourceRevision": False}, {"expectedSourceRevision": ""}, {"moduleKey": "renamed"},
                {"expectedSourceRevision": "f" * 64}, {"tableKey": "no_table"}):
        error = request({**create, **bad}, route=route, expected=409)
        assert error["code"] == "VIEW_SOURCE_CHANGED" and error["committed"] is False
    result = request(create, route=route, key="create-filtered")
    key = result["createdViewKey"]
    assert len(result["config"]["tableViews"]) == len(data["config"]["tableViews"]) + 1

    def view(payload):
        return next((v for v in payload["config"]["tableViews"] if v["viewKey"] == key), None)

    saved = view(result)
    assert saved["config"] == config
    first = saved["viewRevision"]
    assert first and first == view(request(route="/api/dashboard-data"))["viewRevision"]
    replay = request(create, route=route, key="create-filtered")
    assert replay["createdViewKey"] == key and replay["audit"]["replayed"]
    target = route + "/" + key

    def write_tab(term):
        return request({"action": "update", "config": {**config, "search": term}, "expectedViewRevision": first},
                       route=target, expected=None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = list(pool.map(write_tab, ["1000", "2000"]))
    assert sorted(status for status, _ in writes) == [200, 409], writes
    current = view(next(body for status, body in writes if status == 200))
    assert current["viewRevision"] != first
    for bad in ({"action": "update", "name": "旧改名"}, {"action": "delete"},
                {"config": config}, {"config": config, "expectedViewRevision": None}):
        conflict = request({"expectedViewRevision": first, **bad}, route=target, expected=409)
        assert conflict["code"] == "VIEW_EDIT_CONFLICT" and conflict["committed"] is False
    assert view(request(route="/api/dashboard-data")) == current
    renamed = view(request({"expectedViewRevision": current["viewRevision"], "name": "改名后"}, route=target))
    assert renamed["viewRevision"] != current["viewRevision"] and renamed["config"] == current["config"]
    deleted = request({"action": "delete", "expectedViewRevision": renamed["viewRevision"]}, route=target)
    assert view(deleted) is None
    assert write_tab("after-delete")[0] == 409
    assert view(request(route="/api/dashboard-data")) is None

def exercise_relationship_edits(request, bindings):
    route = "/api/relationships"
    initial = {"name": "合成出库关联", "leftTableKey": bindings["salesOutboundItem"],
               "rightTableKey": bindings["salesOutboundHeader"], "joinType": "left", "enabled": True,
               "fieldMappings": [{"leftField": "io_id", "rightField": "io_id"}], "validation": {"status": "draft"}}
    created = request(initial, route=route, key="relationship-creation")
    key = created["savedRelationship"]

    def get(payload):
        return next((r for r in payload["config"]["relationships"] if r["relationKey"] == key), None)

    replayed = request(initial, route=route, key="relationship-creation")
    assert replayed["audit"]["replayed"] and replayed["savedRelationship"] == key
    expected = get(created)["relationshipRevision"]
    assert expected and expected == get(request(route="/api/dashboard-data"))["relationshipRevision"]
    target = {"relationKey": key, "expectedRelationshipRevision": expected}
    preview = "/api/relationship-preview"
    effect = request({**target, "effectGroup": "multiple"}, route=preview)["effect"]
    assert "candidateRows" in effect and "maxMatches" in effect
    request({**target, "additionalMapping": initial["fieldMappings"][0]}, route=preview, expected=400)
    request({**target, "name": "viewer"}, role="viewer", route=route, expected=403)

    def rename(name):
        return request({**initial, **target, "name": name}, route=route, expected=None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = list(pool.map(rename, ["A 出库", "B 出库"]))
    assert sorted(status for status, _ in writes) == [200, 409], writes
    current = get(next(body for status, body in writes if status == 200))
    assert current["relationshipRevision"] != expected
    delete = route + "/" + key
    for path, body in ((route, {"name": "旧名称"}), (route, {"expectedRelationshipRevision": None}),
                       (delete, {"action": "delete"}), (preview, {"effectGroup": "unique"}),
                       (preview, {"additionalMapping": initial["fieldMappings"][0]})):
        failure = request({**target, **body}, route=path, expected=409)
        assert failure["code"] == "RELATIONSHIP_EDIT_CONFLICT" and failure["committed"] is False
    current = exercise_relationship_widgets(request, current)
    remove = {"action": "delete", "expectedRelationshipRevision": current["relationshipRevision"]}
    request({**remove, "confirmedWidgets": [{"dashboardKey": "other"}]}, route=delete, expected=409)
    assert get(request(route="/api/dashboard-data")) == current
    assert get(request(remove, route=delete)) is None
    assert rename("已删除的关系")[0] == 409
    assert get(request(route="/api/dashboard-data")) is None
    exercise_view_impacts(request, initial)


def exercise_view_impacts(request, initial):
    field = "补充店铺"
    source = initial["leftTableKey"]
    model = {**initial, "preAggregation": {"enabled": True, "side": "right", "measures": [
        {"field": "shop_id", "aggregation": "none", "outputField": field}]}}
    saved = request(model, route="/api/relationships")
    key = saved["savedRelationship"]
    assert saved["detailFieldSources"][source][field] == key
    nav = next(m for m in saved["config"]["navigation"] if m["tableKey"] == source)
    views = "/api/table-views"

    def create(name, config):
        return request({"moduleKey": nav["moduleKey"], "tableKey": source, "name": name,
                        "expectedSourceRevision": nav["sourceRevision"], "config": config}, route=views)

    create("不受影响", {"columns": ["amount"], "search": "A", "searchColumns": ["amount"]})
    create("隐藏列搜索", {"columns": ["amount"], "searchTerms": ["A"]})
    create("隐藏列筛选", {"columns": ["amount"], "filters": [{"field": field, "operator": "empty"}]})
    data = create("显示补入列", {"columns": [field, "amount"]})

    def current(payload):
        return next(m for m in payload["config"]["relationships"] if m["relationKey"] == key)

    affected = current(data)["dependentViews"]
    assert {i["name"] for i in affected} == {"隐藏列筛选", "隐藏列搜索", "显示补入列"}
    assert all(i["fields"] == [field] and i["revision"] for i in affected)
    expected = {"expectedRelationshipRevision": current(data)["relationshipRevision"]}
    disable = {**model, **expected, "relationKey": key, "enabled": False}
    deletion = "/api/relationships/" + key
    for target, body in (("/api/relationships", disable), (deletion, {"action": "delete", **expected})):
        conflict = request(body, route=target, expected=409)
        assert conflict["committed"] is False and conflict["code"] == "RELATIONSHIP_EDIT_CONFLICT"
    item = affected[0]
    changed = request({"action": "update", "name": "另一页更新", "expectedViewRevision": item["revision"]},
                      route=views + "/" + item["viewKey"])
    error = request({**disable, "confirmedViews": affected}, route="/api/relationships", expected=409)
    assert error["committed"] is False
    assert current(request(route="/api/dashboard-data"))["enabled"]
    removed = request({"action": "delete", **expected, "confirmedViews": current(changed)["dependentViews"]},
                      route=deletion)
    assert not removed["detailFieldSources"].get(source, {}).get(field)
    assert len(removed["config"]["tableViews"]) == len(saved["config"]["tableViews"]) + 4


def exercise_relationship_widgets(request, relation):
    """Two saved rules can share a definition. Migrate only the confirmed card."""
    route = "/api/relationships"
    duplicate = request({**relation, "relationKey": None, "name": "相同条件的副本"}, route=route)
    other_key = duplicate["savedRelationship"]
    key = relation["relationKey"]
    assert other_key != key
    dashboard = "dashboard-relationship-fixture"
    versions = "/api/dashboard-versions?dashboardKey=" + dashboard
    query = {**relation, "groupFields": [{"side": "left", "field": "sku_id"}],
             "measure": {"side": "left", "field": "amount"}, "aggregation": "sum", "minimumGroupCount": 1}
    original = request(query, route="/api/relationship-query")["relationshipQuery"]
    assert original["rows"]

    def card(index, rel_key):
        return {"id": f"sale-{index}", "title": f"合计 {index}", "type": "bar", "dataMode": "relationship",
                "tableKey": relation["leftTableKey"], "relationship": {**query, "relationKey": rel_key}}

    form = {"dashboardKey": dashboard, "dashboardName": "合成跨表", "filters": [],
            "widgets": [card(1, key), card(2, other_key)],
            "layout": [{"i": f"sale-{i}", "x": (i-1)*6, "y": 0, "w": 6, "h": 4} for i in (1, 2)]}
    saved = request(form, route="/api/dashboard-modules")

    def page(data):
        return next(d for d in data["config"]["dashboards"] if d["key"] == dashboard)

    def cards(data):
        return {w["config"]["relationship"]["relationKey"]: w for w in data["config"]["dashboardModules"]
                if w["dashboardKey"] == dashboard}

    def check_chart(data):
        chart = cards(data)[key]["config"]["relationship"]
        for field in ("groupFields", "measure", "aggregation", "minimumGroupCount"):
            assert chart[field] == query[field]
        return chart

    restored = check_chart(request(route="/api/dashboard-data"))
    assert request(restored, route="/api/relationship-query")["relationshipQuery"]["rows"] == original["rows"]
    old = page(saved)["templateRevision"]
    first = cards(saved)[key]["moduleKey"]
    confirmation = {"dashboardKey": dashboard, "moduleKey": first, "revision": old}
    change = {**relation, "expectedRelationshipRevision": relation["relationshipRevision"], "joinType": "inner",
              "force": True, "migrateWidgets": True, "validation": {
                  "status": "validated", "validatedAt": "2026-12-13T00:00:00", "metrics": {}}}
    before = request(route=versions)["versions"]
    for wrong in ([], [{**confirmation, "moduleKey": "other"}], [{**confirmation, "revision": "old"}]):
        failure = request({**change, "confirmedWidgets": wrong}, route=route, expected=409)
        assert failure["code"] == "RELATIONSHIP_EDIT_CONFLICT"
    assert request(route=versions)["versions"] == before
    proposal = {**change, "confirmedWidgets": [confirmation]}
    migrated = request(proposal, route=route, key="migrate-confirmed")
    assert migrated["relationshipMigrationReceipt"]["migratedCount"] == 1
    assert check_chart(migrated)["joinType"] == "inner"
    assert cards(migrated)[other_key] == cards(saved)[other_key]
    revision = page(migrated)["templateRevision"]
    assert revision != old
    request({**form, "expectedDashboardRevision": old}, route="/api/dashboard-modules", expected=409)
    assert request(proposal, route=route, key="migrate-confirmed")["audit"]["replayed"]
    after = request(route=versions)["versions"]
    assert len(after) == len(before) + 1 and "迁移关联组件" in after[0]["summary"]
    request({"action": "delete", "expectedDashboardRevision": revision}, route="/api/dashboards/" + dashboard)
    current = {r["relationKey"]: r for r in migrated["config"]["relationships"]}
    request({"action": "delete", "expectedRelationshipRevision": current[other_key]["relationshipRevision"]},
            route=route + "/" + other_key)
    return current[key]

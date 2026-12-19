"""Synthetic sibling template regression. No registry or live workspaces."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import business_templates as bt
from calculated_fields import calculated_field_expression
from scripts.lib.regression_fixtures import create_fixture_table
from storage_engine import WorkspaceStorageDescriptor
from workspace_bootstrap import create_empty_workspace_database
from workspace_database import workspace_database

ACTOR = ("tester", "owner")


def must_reject(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("Expected rejection")


def expect_stale_review(fn):
    from unittest.mock import Mock
    from dashboard_server import DashboardHandler
    from field_equivalence_actions import ReviewChanged

    try:
        fn()
    except ReviewChanged as error:
        handler = Mock()
        DashboardHandler.send_audited_mutation_error(handler, error, "未应用：")
        handler.send_json.assert_called_once_with(
            {"error": str(error), "code": "REVIEW_CHANGED", "committed": False}, status=409,
        )
        return
    raise AssertionError("A stale preview must fail with a conflict")


def run(db):
    order, goods = [create_fixture_table(db, name + ".csv", [field, measure, "店铺标记"],
                    [{field: str(i), measure: str(i + 1), "店铺标记": "相同"} for i in range(12)])["tableKey"]
                    for name, field, measure in [("订单", "商品编号", "金额"), ("商品", "商品ID", "库存")]]
    src = bt.assets(db)
    original_count = len(src["views"])
    src["formulas"] = [dict(tableKey=order, name="翻倍", label="翻倍", enabled=True, valueType="number",
                            formulaType="expression", formulaText="[金额]*2", format={})]
    src["relations"] = [dict(leftTableKey=order, rightTableKey=goods, relationKey=key, name=key,
        joinType="left", enabled=True, fieldMappings=[dict(leftField=l, rightField=r)], sort=1,
        relationFilters=[], preAggregation=None) for key, l, r in
        [("可用", "商品编号", "商品ID"), ("常量放大", "店铺标记", "店铺标记")]]
    src["views"] = [dict(视图键=name, 数据表键=order, 视图名称=name, 标签名=name, 排序=1,
        配置JSON=bt.encode(dict(columns=["商品编号", "翻倍", "不存在"], filters=filters)))
        for name, filters in [("可用视图", []), ("依赖缺失", [dict(field="不存在")])]]
    selected = dict(sourceTableKey=order, sourceWidgetId="w", field="商品编号", operator="equals", value="2",
                    targetMode="selected", targetWidgetIds=["w"])
    src["boards"] = [dict(配置键="b", 配置JSON=bt.encode(dict(name="复盘", filters=[])))]
    src["widgets"] = [dict(仪表盘键="b", 模块键="w", 图表类型="bar", 数据源键=order, 标题="金额",
        配置JSON=bt.encode(dict(schemaVersion=1, dimension="商品编号", measure="翻倍", layout={"i": "w"})), 启用=1, 排序=1)]
    intent = dict(source="source", mode="copy", version=0)
    filtered = dict(配置键="b", 配置JSON=bt.encode(dict(name="复盘", filters=[selected])))
    _, (_, _, _, boards) = bt.plan(db, {**src, "boards": [filtered]}, intent)
    _, settings, widgets = boards[0]
    widget_key = widgets[0][1]
    assert widget_key != "w"
    assert settings["filters"] == [{**selected, "sourceWidgetId": widget_key, "targetWidgetIds": [widget_key]}]
    # Search terms and their scope belong to the source sandbox. A missing
    # filter dependency, in either persisted format, must skip the entire view.
    configs = [
        dict(columns=["商品编号"], searchTerms=["旧单"], searchColumns=["旧来源"]),
        dict(columns=["商品编号"], filters={"金额": {"operator": "gte", "value": "3"}}),
        dict(columns=["商品编号"], filters={"不可用": "条件"}),
        dict(columns=["商品编号"], analysisType="pivot", pivot={}),
    ]
    views = [{**src["views"][0], "视图键": str(i), "视图名称": str(i), "配置JSON": bt.encode(cfg)}
             for i, cfg in enumerate(configs)]
    report, (_, _, planned_views, _) = bt.plan(db, {**src, "views": views}, intent)
    assert [v[2] for v in planned_views] == ["0", "1"]
    assert json.loads(planned_views[0][5]) == {"columns": ["商品编号"]}
    assert json.loads(planned_views[1][5]) == configs[1]
    assert any(e["name"] == "0" and e.get("partial") for e in report["entries"])

    unsupported = {**src, "widgets": [{**src["widgets"][0], "配置JSON": "{}"}]}
    assert bt.review(db, unsupported, intent, ACTOR)["counts"]["boards"] == 0
    preview = bt.review(db, src, intent, ACTOR)
    assert preview["counts"] == dict(formulas=1, relations=1, views=1, boards=1, widgets=1), preview["entries"]
    assert any(v.get("partial") for v in preview["entries"])
    coverage = preview["coverage"]
    assert coverage["matched"] == coverage["tables"] == 2
    assert coverage["components"] == 1 and not coverage["missing"]
    by_kind = {row["kind"]: row for row in coverage["rows"]}
    assert by_kind["视图"]["partial"] == by_kind["视图"]["skipped"] == 1
    assert by_kind["关系"]["complete"] == by_kind["关系"]["skipped"] == 1
    assert all(row["total"] == sum(row[k] for k in ("complete", "partial", "kept", "skipped"))
               for row in coverage["rows"])
    assert len(bt.assets(db)["views"]) == original_count
    token = preview["token"]
    must_reject(lambda: bt.review(db, src, intent, ("other", "owner"), token=token))
    must_reject(lambda: bt.review(db, {**src, "boards": []}, intent, ACTOR, token=token))
    # A change in match counts alone can change the installable definitions,
    # even when table schemas, saved assets and the import log are unchanged.
    db.execute(f"""UPDATE "{goods}" SET "商品ID"='other' WHERE "商品ID"='0'""")
    expect_stale_review(lambda: bt.review(db, src, intent, ACTOR, token=token, request_key="stale"))
    db.execute(f"""UPDATE "{goods}" SET "商品ID"='0' WHERE "商品ID"='other'""")
    bt.review(db, src, intent, ACTOR, token=token, request_key="copy1")
    must_reject(lambda: bt.review(db, src, intent, ACTOR, token=token))
    model = bt.assets(db)
    assert len(model["views"]) == original_count + 1
    renamed = dict(配置键="b", 配置JSON=bt.encode(dict(name="复盘改名", filters=[selected])))
    assert bt.review(db, {**src, "boards": [renamed]}, intent, ACTOR)["counts"]["boards"] == 0
    again = bt.review(db, src, intent, ACTOR)
    assert not any(again["counts"].values())
    assert sum(x["kept"] for x in again["coverage"]["rows"]) == 4
    publish = dict(source="test", mode="publish", version=0)
    report = bt.review(db, model, publish, ACTOR)
    assert report["version"] == 1 and report["aliases"] == 1, report
    bt.review(db, model, publish, ACTOR, token=report["token"], request_key="pub1")
    saved = bt.read_source(db, 1)
    assert len(saved["relations"]) == 1 and len(saved["formulas"]) == 1
    assert not saved["views"] and not saved["boards"]
    experience = bt.review(db, saved, {**intent, "version": 1}, ACTOR)
    assert experience["counts"]["relations"] == 0
    assert experience["coverage"]["components"] is None and len(experience["coverage"]["rows"]) == 2
    must_reject(lambda: bt.read_source(db, 2))
    must_reject(lambda: bt.review(db, model, publish, ACTOR))
    bt.upsert_expression_calculated_field(db, order, name="附加金额", label="附加金额",
                                         formula_text="[金额]+1", value_type="number", fmt={})
    updated = bt.assets(db)
    second = bt.review(db, updated, publish, ACTOR)
    assert second["version"] == 2
    bt.review(db, updated, publish, ACTOR, token=second["token"], request_key="pub2")
    assert bt.read_source(db, 1) == saved and len(bt.read_source(db, 2)["formulas"]) == 2
    return saved


def reuse(db, saved):
    create_fixture_table(db, "其他.csv", ["其他列"], [{"其他列": "无关"}])
    for name, field, measure in [("新商品", "商品ID", "库存"), ("新订单", "商品编号", "金额")]:
        create_fixture_table(db, name + ".csv", [field, measure, "店铺标记"],
                            [{field: str(i), measure: "2", "店铺标记": "新"} for i in range(16)])
    intent = dict(source="test", mode="copy", version=1)
    preview = bt.review(db, saved, intent, ACTOR)
    assert preview["counts"] == dict(formulas=1, relations=1, views=0, boards=0, widgets=0)
    assert bt.revisions(db) == 0
    bt.review(db, saved, intent, ACTOR, token=preview["token"], request_key="install1")
    model = bt.assets(db)
    assert len(model["relations"]) == 1 and len(model["formulas"]) == 1
    assert model["relations"][0]["validation"]["metrics"]["matchedLeftRows"] == 16
    left = model["relations"][0]["leftTableKey"]
    assert model["tables"][left]["name"] == "新订单" and left == model["formulas"][0]["tableKey"]
    identical = {"name": "到货", "columns": ["甲", "乙"]}
    assert not bt.match_tables({"a": identical}, {"b": identical, "c": identical})[0]
    assert not bt.match_tables({"b": identical, "c": identical}, {"a": identical})[0]
    print("Business template regression passed")


def check_field_ownership(db):
    orders = create_fixture_table(db, "订单.csv", ["单号", "金额", "方向", "日期"],
                                 [{"单号": "1", "金额": "12", "方向": "出账", "日期": "不详"}])["tableKey"]
    goods = create_fixture_table(db, "分组.csv", ["订单编号", "分类"],
                                [{"订单编号": "1", "分类": "甲"}])["tableKey"]
    intent = dict(source="source", mode="copy", version=0)
    model = bt.assets(db)

    def formula(name, text):
        return dict(tableKey=orders, name=name, label=name, enabled=True, valueType="number",
                    formulaType="expression", formulaText=text, format={})

    signed = dict(formula("净额", "[金额]"), formulaType="signed_amount",
                  dependencies=dict(directionField="方向", amountField="金额"))
    model["formulas"] = [formula("翻倍", "[金额]*2"), formula("跟随", "[翻倍]+1"), signed]
    model["views"] = [dict(视图键="v", 模块键="m", 数据表键=orders, 视图名称="核对", 标签名="核对", 排序=1,
                           配置JSON=bt.encode(dict(columns=["单号"], filters={"跟随": "1"})))]
    model["boards"] = [dict(配置键="b", 配置JSON=bt.encode(dict(name="分析", filters=[])))]
    model["widgets"] = [dict(仪表盘键="b", 模块键="w", 图表类型="bar", 数据源键=orders, 标题="翻倍",
                             配置JSON=bt.encode(dict(schemaVersion=1, dimension="单号", measure="翻倍")), 启用=1, 排序=1)]
    before, compiled = bt.plan(db, model, intent)
    assert before["counts"]["formulas"] == 3 and before["counts"]["boards"] == 1
    rolling = dict(sourceTableKey=orders, field="日期", rollingDays=1, operator="between",
                   origin="filter-center", value='["2026-01-01","2026-01-01"]')
    board = dict(配置键="b", 配置JSON=bt.encode(dict(name="分析", filters=[rolling])))
    assert not bt.plan(db, {**model, "boards": [board]}, intent)[0]["counts"]["boards"]
    assert not bt.plan(db, {**model, "formulas": [formula("坏公式", "ABS([金额],1)")]}, intent)[0]["counts"]["formulas"]
    # Editing a formula keeps the key created from its original name and text.
    initial = bt.upsert_expression_calculated_field(db, orders, name="翻倍", formula_text="[金额]*2")
    bt.upsert_expression_calculated_field(db, orders, name="利润", formula_text="[金额]-1", field_key=initial["fieldKey"])
    must_reject(lambda: bt.install(db, compiled, "2026-01-01", "tester", "old-plan"))
    preview = bt.review(db, model, intent, ACTOR)
    assert preview["counts"] == dict(formulas=1, relations=0, views=0, boards=0, widgets=0), preview
    assert any(item["name"] == "翻倍" and item.get("kept") for item in preview["entries"])
    bt.review(db, model, intent, ACTOR, token=preview["token"], request_key="rename")
    fields = {f["name"]: f for f in bt.assets(db)["formulas"]}
    assert fields["利润"]["fieldKey"] == initial["fieldKey"] and set(fields) == {"利润", "净额"}
    sql = [calculated_field_expression(db, orders, name) for name in ("利润", "净额")]
    assert tuple(db.execute(f'SELECT {", ".join(sql)} FROM "{orders}"').fetchone()) == (11, -12)
    # Publishing a built-in retains its real input fields, not just its display text.
    published = bt.plan(db, bt.assets(db), dict(mode="publish", source="test", version=0))[1]["model"]
    assert next(f for f in published["formulas"] if f["name"] == "净额")["dependencies"] == signed["dependencies"]
    # A target-only formula cannot substitute for an absent source column.
    extra = {**model, "formulas": [formula("错误引用", "[利润]+1")]}
    original = model["tables"][orders]
    extra["tables"] = {**model["tables"], orders: {**original, "columns": [*original["columns"], "利润"]}}
    result = bt.plan(db, extra, intent)[0]
    assert result["coverage"]["matched"] == 2 and result["counts"]["formulas"] == 0

    def relation(name, output, sort):
        return dict(leftTableKey=orders, rightTableKey=goods, relationKey=name, name=name,
                    joinType="left", enabled=True, fieldMappings=[dict(leftField="单号", rightField="订单编号")],
                    sort=sort, relationFilters=[], preAggregation=dict(side="right", groupFields=["订单编号"],
                    measures=[dict(field="分类", aggregation="none", outputField=output)], fillUnmatchedWith=0))
    model["formulas"] = []
    model["relations"] = [relation("已有规则", "GroupName", 20)]
    model["views"][0]["配置JSON"] = bt.encode(dict(columns=["单号", "GroupName"]))
    model["widgets"][0]["配置JSON"] = bt.encode(dict(schemaVersion=1, dimension="GroupName", measure="金额"))
    preview = bt.review(db, model, intent, ACTOR)
    assert preview["counts"] == dict(formulas=0, relations=1, views=1, boards=0, widgets=0), preview
    bt.review(db, model, intent, ACTOR, token=preview["token"], request_key="projection")
    # An earlier sort position must not take the existing view's field ownership.
    model["relations"] = [relation("更早的规则", "GROUPNAME", 1)]
    model["formulas"] = [formula("groupname", "[金额]+1")]
    assert not any(bt.review(db, model, intent, ACTOR)["counts"].values())
    print("Renamed field keys, formula dependencies, signed values and detail field ownership OK")


def check_edited_dependencies(db):
    table = create_fixture_table(db, "prices.csv", ["price"], [{"price": "5"}])["tableKey"]
    other = create_fixture_table(db, "other.csv", ["qty"], [{"qty": "1"}])["tableKey"]
    add = bt.upsert_expression_calculated_field
    initial = add(db, table, name="A", formula_text="[price]+1")
    add(db, table, name="B", formula_text="[price]*2")
    add(db, table, name="A", formula_text="[B]+1", field_key=initial["fieldKey"])
    source = bt.assets(db)
    assert [f["name"] for f in source["formulas"]] == ["A", "B"]
    publish = dict(mode="publish", source="edited", version=0)
    recipe = bt.plan(db, source, publish)[1]["model"]
    assert [f["name"] for f in recipe["formulas"]] == ["B", "A"]
    db.rollback()
    target = create_fixture_table(db, "prices.csv", ["price"], [{"price": "5"}])["tableKey"]
    create_fixture_table(db, "other.csv", ["qty"], [{"qty": "1"}])
    copy = dict(mode="copy", source="original", version=0)
    a, b = source["formulas"]
    invalid = [a, dict(b, formulaText="[A]"), dict(b, tableKey=other, formulaText="[qty]*2"),
               dict(a, name="C", formulaText="[missing]"), dict(a, name="D", formulaText="[A]")]
    report, compiled = bt.plan(db, {**source, "formulas": invalid}, copy)
    assert [f["name"] for f in compiled[0]] == ["B"]
    assert sum(bool(e["reason"]) for e in report["entries"] if e["kind"] == "计算字段") == 4
    preview = bt.review(db, source, copy, ACTOR)
    assert preview["counts"]["formulas"] == 2
    bt.review(db, source, copy, ACTOR, token=preview["token"], request_key="edited")
    expression = calculated_field_expression(db, target, "A")
    assert db.execute(f'SELECT {expression} FROM "{target}"').fetchone()[0] == 11
    print("Edited forward dependencies, cross-table names and cycles OK")


def copy_auxiliaries(root):
    import business_auxiliaries as aux
    from dashboard_server import initialize_auxiliary_talents, sync_talent_sources
    from workspace_database import connect_workspace_database

    old = WorkspaceStorageDescriptor("duckdb", root / "source.duckdb", "fixture-owner", "original")
    new = WorkspaceStorageDescriptor("duckdb", root / "fresh.duckdb", "fixture-owner", "fresh")
    create_empty_workspace_database(old)
    create_empty_workspace_database(new)
    with workspace_database(old, project_root=ROOT) as db:
        fields = ["达人ID", "达人昵称", "视频账号"]
        t = create_fixture_table(db, "账号.csv", fields, [dict(zip(fields, [str(i), "店员", "甲"])) for i in range(8)])
        db.commit()
    intent = dict(source="original", tables=[t["tableKey"]], talent=t["tableKey"])
    scope = ("fixture-owner", "fresh")
    with workspace_database(new, project_root=ROOT) as db:
        with workspace_database(old, project_root=ROOT) as original:
            edit_id = f"""UPDATE "{t['tableKey']}" SET "达人ID"=? WHERE "达人ID"=?"""
            original.execute(edit_id, ("\t4\t", "2"))
            original.commit()
        with connect_workspace_database(old, project_root=ROOT, read_only=True, close_on_context_exit=True) as source, source.read_snapshot():
            must_reject(lambda: aux.review(source, db, scope, intent, ACTOR))
            assert aux.review(source, db, scope, {**intent, "talent": ""}, ACTOR)["items"][0]["rows"] == 8
        with workspace_database(old, project_root=ROOT) as original:
            original.execute(edit_id, ("\t002\t", "\t4\t"))
            original.commit()
        with connect_workspace_database(old, project_root=ROOT, read_only=True, close_on_context_exit=True) as source, source.read_snapshot():
            preview = aux.review(source, db, scope, intent, ACTOR)
            assert preview["items"][0]["rows"] == 8 and not aux.tables(db)
            must_reject(lambda: aux.review(source, db, ("other", "fresh"), intent, ACTOR))
            must_reject(lambda: aux.review(source, db, scope, {**intent, "talent": ""}, ACTOR, token=preview["token"]))
        with workspace_database(old, project_root=ROOT) as original:
            original.execute(f"""UPDATE "{t['tableKey']}" SET "视频账号"='乙' WHERE "达人ID"='4'""")
            original.commit()
        with connect_workspace_database(old, project_root=ROOT, read_only=True, close_on_context_exit=True) as source, source.read_snapshot():
            expect_stale_review(lambda: aux.review(source, db, scope, intent, ACTOR, token=preview["token"]))
            preview = aux.review(source, db, scope, intent, ACTOR)
            receipt = aux.review(source, db, scope, intent, ACTOR, token=preview["token"], request_key="copy",
                                 sync=initialize_auxiliary_talents)
            assert receipt["mapped"] == 8 and not aux.options(source, db)
        assert db.execute("""SELECT COUNT(*) FROM "达人映射" WHERE "视频账号"='乙'""").fetchone()[0] == 1
        model = bt.assets(db)
        key = receipt["copied"][0]["key"]
        assert tuple(db.execute('SELECT "达人昵称", "视频账号" FROM "达人映射" WHERE "达人ID" = ?', ["002"]).fetchone()) == ("店员", "甲")
        assert db.execute(f'SELECT COUNT(*) FROM "{key}" WHERE "达人ID" = ?', ["\t002\t"]).fetchone()[0] == 1
        model["formulas"] = [dict(tableKey=key, name="主播名称", label="主播名称", enabled=True,
            formulaType="talent_nickname_lookup", formulaText="主播名称", format={}, dependencies=dict(talentIdField="达人ID"))]
        model["relations"] = [dict(leftTableKey=key, rightTableKey="达人映射", relationKey="talent", name="映射",
            joinType="left", enabled=True, fieldMappings=[dict(leftField="达人ID", rightField="达人ID")],
            talentSync=dict(fieldBindings=[dict(targetField="达人昵称", sourceField="达人昵称")], timeField=""),
            sort=1, relationFilters=[], preAggregation=None)]
        template = dict(source="original", mode="copy", version=0)
        preview = bt.review(db, model, template, ACTOR)
        assert preview["counts"]["relations"] == preview["counts"]["formulas"] == 1, preview["entries"]
        bt.review(db, model, template, ACTOR, token=preview["token"], request_key="reuse")
        assert bt.assets(db)["relations"][0]["talentSync"]
        lookup = calculated_field_expression(db, key, "主播名称")
        assert db.execute(f'SELECT {lookup} FROM "{key}" WHERE "达人ID" = ?', ["\t002\t"]).fetchone()[0] == "店员"
        # An older sync may already have stored the padded key. Never create a second mapping.
        db.execute('UPDATE "达人映射" SET "达人ID" = ? WHERE "达人ID" = ?', ["\t002\t", "002"])
        source = dict(tableKey=key, tableName="账号", talentIdField="达人ID", nicknameField="达人昵称")
        must_reject(lambda: sync_talent_sources(db, [source], "2026-01-01T00:00:00"))
        assert db.execute('SELECT count(*) FROM "达人映射"').fetchone()[0] == 8
    print("Scoped auxiliary snapshot, stale review, talent dictionary and lookup OK")


if __name__ == "__main__":
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="business-", dir=ROOT / "tmp") as root:
        desc = WorkspaceStorageDescriptor("duckdb", Path(root) / "test.duckdb", "fixture-owner", "test")
        create_empty_workspace_database(desc)
        with workspace_database(desc, project_root=ROOT, purpose="regression") as connection:
            snapshot = run(connection)
        peer = WorkspaceStorageDescriptor("duckdb", Path(root) / "peer.duckdb", "fixture-owner", "peer")
        create_empty_workspace_database(peer)
        with workspace_database(peer, project_root=ROOT, purpose="regression") as connection:
            reuse(connection, snapshot)
        ownership = WorkspaceStorageDescriptor("duckdb", Path(root) / "fields.duckdb", "fixture-owner", "fields")
        create_empty_workspace_database(ownership)
        with workspace_database(ownership, project_root=ROOT, purpose="regression") as connection:
            check_field_ownership(connection)
        edited = WorkspaceStorageDescriptor("duckdb", Path(root) / "edited.duckdb", "fixture-owner", "edited")
        create_empty_workspace_database(edited)
        with workspace_database(edited, project_root=ROOT, purpose="regression") as connection:
            check_edited_dependencies(connection)
        copy_auxiliaries(Path(root))

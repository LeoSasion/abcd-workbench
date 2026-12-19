"""Isolated DuckDB regression for discovery, checkpoints, mutations and portable templates."""
import json
import sys
import threading
import time
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import field_equivalence as engine
import field_equivalence_actions as api
from bi_metadata import recommend_relationships, sample_field_values, upsert_semantics
from field_equivalence_worker import IdleWorker
from field_equivalence_store import EquivalenceStore, source_changed
from storage_engine import WorkspaceStorageDescriptor, load_duckdb
from web_agent.domain_packs import DirectoryWebAgentDomainPackProvider, WebAgentDomainPackScope
from workspace_database import connect_workspace_database


def make_tables(db):
    db.execute('CREATE TABLE "应用导航" (id INTEGER, "模块名称" TEXT, "模块键" TEXT, "数据表键" TEXT, "模块类型" TEXT, "排序" INTEGER)')
    for i, name in enumerate(["资金", "订单", "售后"]):
        db.execute('INSERT INTO "应用导航" VALUES (?, ?, ?, ?, ?, ?)', (i, name, name, name, "table", i))
        field = "子订单编号" if i else "子订单号"
        db.execute(f'CREATE TABLE "{name}" (id INTEGER PRIMARY KEY, "{field}" TEXT, "商品ID" TEXT, "订单状态" TEXT, "另一键" TEXT, "分组" TEXT)')
        db.execute(f'''INSERT INTO "{name}" SELECT i, '00' || CAST(i AS TEXT), 'P' || CAST(i AS TEXT),
                       CASE WHEN i%2=0 THEN '完成' ELSE '处理中' END, CAST(i AS TEXT), CAST(i % {16 if i == 0 else 80} AS TEXT)
                       FROM range(80) t(i)''')


def recommendations(db):
    rows = recommend_relationships(db, limit=100)
    assert all(r["requiresPreview"] and not r["autoPlannable"] for r in rows)
    assert [r["confidence"] for r in rows] == sorted((r["confidence"] for r in rows), reverse=True)
    assert all(r["score"] == r["relevanceScore"] == round(r["confidence"] * 150) for r in rows)
    return {(r["fieldMappings"][0]["leftField"], r["fieldMappings"][0]["rightField"]): r
            for r in rows if (r["leftTableKey"], r["rightTableKey"]) == ("资金", "订单")}


def check_recommendations(db, *, completed):
    with patch("bi_metadata.sample_field_values", wraps=sample_field_values) as sample:
        rows = recommendations(db)
    sampled_fields = [call.args[1:] for call in sample.call_args_list]
    assert len(sampled_fields) == len(set(sampled_fields)), "每个字段每次推荐至多采样一次"
    status = rows["订单状态", "订单状态"]
    group = rows["分组", "分组"]
    product = rows["商品ID", "商品ID"]
    assert status["confidence"] <= .58 and status["distinct"] == [2, 2]
    assert status["shared"] == 2 and status["coverage"] == [1, 1]
    assert "非空不同值过少" in status["reasons"]
    assert group["distinct"] == [16, 80] and group["coverage"] == [1, .2], group
    assert group["shared"] == 16 and group["overlapRatio"] == .2
    if completed:
        assert status["evidenceStatus"] == group["evidenceStatus"] == "review-required"
        assert product["evidenceStatus"] == "strong" and product["confidence"] >= .9
        assert not any(field == "分组" for _, field in sampled_fields)
        assert all(r["evidenceSource"] == "field-equivalence" and not r["sampled"] for r in (status, group, product))
    else:
        assert all(r["evidenceStatus"] == "unverified" and r["confidence"] <= .55 for r in rows.values())
        assert all(r["evidenceSource"] == "sample" and r["sampled"] for r in rows.values())


def test_asymmetric_score():
    # With 40/60 distinct values the geometric mean alone would round to 90%.
    endpoint = {"tableKey": "a", "table": "订单", "field": "订单号", "kind": "标识", "grain": "订单"}
    pair = {"left": endpoint, "right": {**endpoint, "tableKey": "b"}, "key": "key", "revision": "v", "similarity": 1}
    def sample(n):
        return {"hashes": [f"{i:032x}" for i in range(n)], "rows": n, "nonempty": n, "truncated": False}
    result = engine.score_pair(pair, sample(40), sample(60))
    assert result["coverage"] == [1, 2 / 3] and result["confidence"] < 90, result


def run_to_completion(open_db):
    for _ in range(180):
        with open_db() as db:
            if engine.scan_batch(db):
                return api.state(db)
    raise AssertionError("未从断点完成扫描")


def test_alias_and_field_edits(database):
    import bi_cli
    from scripts.lib.regression_fixtures import create_module_table_from_upload
    from workspace_bootstrap import create_empty_workspace_database

    desc = WorkspaceStorageDescriptor("duckdb", database, "fixture-owner", "alias-review")
    create_empty_workspace_database(desc)

    def open_db():
        return connect_workspace_database(desc, close_on_context_exit=True, project_root=ROOT, purpose="alias-review")

    fields = ["订单号", "平台订单号"]
    with open_db() as db:
        for field in fields:
            csv = field + "\n" + "".join(f"X{i}\n" for i in range(80))
            create_module_table_from_upload(field + ".csv", csv.encode(), connection=db,
                user_workspace_key=desc.user_workspace_key, workspace_key=desc.workspace_key)
    pair, = run_to_completion(open_db)["pairs"]
    assert pair["nameScore"] < 100 and pair["eligible"]
    with open_db() as db:
        # Simulate an existing plan whose fingerprint included name similarity.
        store = EquivalenceStore(db)
        old, = store.get("scan", "plan")
        old["definition"] = engine.digest([old["left"]["epoch"], old["right"]["epoch"], old["similarity"]])
        store.put("scan", "plan", [old])
        store.put("result", old["key"], {**store.get("result", old["key"]), "definition": old["definition"]})
        rule = {"platform": "合成", "meaning": "订单号", "grain": "订单", "kind": "标识",
                "roles": ["订单", "资金"], "aliases": fields}
        intent = {"action": "publish", "key": pair["key"], "revision": pair["revision"], "rule": rule}
        api.apply(db, intent, api.preview(db, intent)["token"])
    published, = run_to_completion(open_db)["pairs"]
    assert published["nameScore"] == 100 and published["status"] == "模板白名单" and published["eligible"], published

    def edit(*options):
        side = published["left"]
        args = bi_cli.build_parser().parse_args(["--db", str(database), "set-field-config", side["tableKey"],
                                                 "--field", side["field"], *options])
        args.workspace_info = {"userWorkspaceKey": desc.user_workspace_key, "key": desc.workspace_key}
        with patch.object(bi_cli, "cli_workspace_storage_descriptor", return_value=desc), patch.object(bi_cli, "print_payload"):
            args.func(args)

    edit("--width", "200")
    with open_db() as db:
        assert api.state(db)["pairs"] == [published]
    edit("--label", "销售单据编号")
    with open_db() as db:
        pending = api.state(db)
        assert pending["progress"]["dirty"] and not pending["pairs"]
    changed, = run_to_completion(open_db)["pairs"]
    assert changed["status"] == "需复核" and not changed["eligible"], changed
    with open_db() as db:
        intent["revision"] = changed["revision"]
        api.apply(db, intent, api.preview(db, intent)["token"])
        assert api.state(db)["pairs"][0]["eligible"]
        side = changed["left"]
        db.execute(f'''INSERT INTO "{side["tableKey"]}" ("{side["field"]}")
                       SELECT 'Y' || CAST(i AS TEXT) FROM range(800) t(i)''')
        source_changed(db, {"tableKey": side["tableKey"], "action": "append", "jobKey": "more", "insertedRows": 800})
    conflict, = run_to_completion(open_db)["pairs"]
    assert conflict["confidence"] < 70 and conflict["status"] == "需复核" and not conflict["eligible"], conflict


def test_idle_scheduling():
    worker = IdleWorker()
    scope = ("fixture-owner", "fixture-idle")
    worker.register(scope, recovery=True)
    stop, idle, busy, stepped = (threading.Event() for _ in range(4))
    ticks = [0, 0]
    def cpu():
        ticks[0] += 90 if idle.is_set() else 5
        ticks[1] += 100
        return tuple(ticks)
    def step(received, recovery, refresh):
        assert received == scope and recovery and refresh
        stepped.set()
        return "已完成"
    def until(expected):
        deadline = time.monotonic() + 5
        while worker.status(scope) != expected and time.monotonic() < deadline:
            stop.wait(.025)
        assert worker.status(scope) == expected
    with patch("field_equivalence_worker.cpu_times", side_effect=cpu):
        thread = threading.Thread(target=worker.run, args=(stop, busy.is_set, step))
        thread.start()
        try:
            until("等待 CPU 空闲")
            busy.set()
            idle.set()
            until("已让位给业务任务")
            assert not stepped.is_set()
            busy.clear()
            assert stepped.wait(5)
        finally:
            stop.set()
            thread.join(5)


def main():
    test_asymmetric_score()
    test_idle_scheduling()
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="equivalence-") as temp:
        test_alias_and_field_edits(Path(temp) / "alias.duckdb")
        database = Path(temp) / "test.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        desc = WorkspaceStorageDescriptor("duckdb", database, "fixture-owner", "equivalence")
        def open_db(descriptor=desc):
            return connect_workspace_database(descriptor, close_on_context_exit=True, project_root=ROOT, purpose="field-equivalence-regression")
        with open_db() as db:
            make_tables(db)
            check_recommendations(db, completed=False)
            with patch.object(engine, "BATCH", 12):
                assert not engine.scan_batch(db)
            first = EquivalenceStore(db).get("scan", "checkpoint")
            assert first["rows"] == 12
        with open_db() as db:
            assert EquivalenceStore(db).get("scan", "checkpoint") == first
            check_recommendations(db, completed=False)
        state = run_to_completion(open_db)
        def order_pair(p):
            return {p["left"]["table"], p["right"]["table"]} == {"资金", "订单"} and p["left"]["field"].startswith("子订单") and p["right"]["field"].startswith("子订单")
        pair = next(p for p in state["pairs"] if order_pair(p))
        assert pair["eligible"] and pair["shared"] == 80 and pair["coverage"] == [1, 1], pair
        assert all(p["confidence"] < 70 for p in state["pairs"] if p["left"]["field"] == "订单状态")
        with open_db() as db:
            check_recommendations(db, completed=True)
            before = EquivalenceStore(db).records("sample")
            old = {"action": "reject", "key": pair["key"], "revision": pair["revision"]}
            token = api.preview(db, old)["token"]
            rename = 'UPDATE "应用导航" SET "模块名称" = ? WHERE "数据表键" = ?'
            db.execute(rename, ("退款流水", "资金"))
            renamed = next(p for p in api.state(db)["pairs"] if p["key"] == pair["key"])
            assert {renamed[s]["table"] for s in ("left", "right")} == {"退款流水", "订单"}
            assert renamed["revision"] != old["revision"]
            matches = api.suggestions(db, "资金", "订单")["matches"]
            assert matches and all(m["left"]["table"] == "退款流水" for m in matches)
            try:
                api.apply(db, old, token)
                raise AssertionError("改名前的确认不得用于显示名称已改变的字段对")
            except api.ReviewChanged:
                pass
            with patch.object(engine, "sample_batch", side_effect=AssertionError("重复分析")):
                assert engine.scan_batch(db, refresh=True)
                assert renamed in api.state(db)["pairs"]
                db.execute(rename, ("资金", "资金"))
                assert engine.scan_batch(db, refresh=True)
            assert before == EquivalenceStore(db).records("sample")
            db.execute('INSERT INTO "资金" VALUES (80, ?, ?, ?, ?, ?)', ("0080", "P80", "完成", "80", "0"))
            source_changed(db, {"tableKey": "资金", "action": "append", "jobKey": "append-1", "insertedRows": 1})
            assert not any(order_pair(p) for p in api.state(db)["pairs"])
            assert recommendations(db)["商品ID", "商品ID"]["evidenceStatus"] == "unverified"
        state = run_to_completion(open_db)
        pair = next(p for p in state["pairs"] if order_pair(p))
        assert sorted(pair["distinct"]) == [80, 81] and pair["shared"] == 80
        with open_db() as db:
            after = EquivalenceStore(db).records("sample")
            assert all(s["batches"] == before[k]["batches"] + (s["rows"] == 81) for k, s in after.items())
            key = pair["key"]
            def perform(intent):
                check = api.preview(db, intent)
                api.apply(db, intent, check["token"])
            rule = {"platform": "合成电商", "meaning": "子单标识", "grain": "子订单", "kind": "标识",
                    "roles": ["订单明细", "资金流水"], "aliases": ["子订单编号", "子订单号"]}
            publish = {"action": "publish", "key": key, "revision": pair["revision"], "rule": rule}
            check = api.preview(db, publish, actor="owner-a")
            try:
                api.apply(db, publish, check["token"], actor="editor-b")
                raise AssertionError("确认不能跨操作者复用")
            except api.ReviewChanged:
                pass
            perform(publish)
            files = api.export(db)
            payload = json.dumps(files, ensure_ascii=False)
            assert all(term not in payload for term in ("fixture-owner", "0080", "workspaceKey", "confidence", "tableKey"))
            pack_dir = Path(temp) / "packs" / files["manifest.json"]["packKey"]
            pack_dir.mkdir(parents=True)
            for name, content in files.items():
                (pack_dir / name).write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
            provider = DirectoryWebAgentDomainPackProvider(pack_dir.parent, "fixture")
            snapshot = provider.resolve_snapshot(pack_dir.name, WebAgentDomainPackScope("fixture-owner", "equivalence"))
            assert snapshot["vocabulary"]["fieldEquivalences"] == [rule]
            perform({"action": "reject", "key": key, "revision": pair["revision"]})
            assert ("子订单号", "子订单编号") not in recommendations(db)
            current = api.state(db)
            assert next(p for p in current["pairs"] if order_pair(p))["status"] == "不等价"
            perform({"action": "undo", "key": current["history"][0]["key"]})
            assert recommendations(db)["子订单号", "子订单编号"]["confidence"] == pair["confidence"] / 100
            assert next(p for p in api.state(db)["pairs"] if order_pair(p))["status"] == "模板白名单"
            perform({"action": "remap", "key": key, "revision": pair["revision"], "fields": [
                {"tableKey": "订单", "field": "子订单编号"}, {"tableKey": "资金", "field": "另一键"}]})
        state = run_to_completion(open_db)
        assert any(p["status"] == "人工改配" for p in state["pairs"])
        with open_db() as db:
            db.execute('UPDATE "资金" SET "子订单号" = ? || CAST(id AS TEXT)', ("X",))
            source_changed(db, {"tableKey": "资金", "jobKey": "replace-1", "action": "replace"})
        assert next(p for p in run_to_completion(open_db)["pairs"] if order_pair(p))["shared"] == 0
        with open_db() as db:
            unchanged = next(p for p in api.state(db)["pairs"] if order_pair(p))
            item = {"tableKey": "资金", "field": "商品ID", "role": "identifier", "source": "manual"}
            assert upsert_semantics(db, [item]) == 1
            pending = api.state(db)
            assert pending["progress"]["dirty"] and unchanged in pending["pairs"]
            assert not any(e["tableKey"] == "资金" and e["field"] == "商品ID"
                           for p in pending["pairs"] for e in (p["left"], p["right"]))
        run_to_completion(open_db)
        with open_db() as db:
            assert upsert_semantics(db, [item], overwrite_manual=True) == 1
            assert not api.state(db)["progress"]["dirty"]
            assert recommendations(db)["商品ID", "商品ID"]["evidenceStatus"] == "review-required"
            # A CLI deletion must invalidate evidence before the idle worker runs.
            from bi_cli import delete_source_from_connection
            def involves_deleted(pair):
                return any(pair[side]["tableKey"] == "售后" for side in ("left", "right"))
            assert any(map(involves_deleted, api.state(db)["pairs"]))
            delete_source_from_connection(db, {"tableKey": "售后", "moduleKey": "售后", "name": "售后"})
            remaining = api.state(db)
            assert remaining["progress"]["dirty"] and remaining["pairs"]
            assert not any(map(involves_deleted, remaining["pairs"]))
            db.execute('CREATE TABLE "数据源关系" ("左数据表键" TEXT, "右数据表键" TEXT, "字段映射JSON" TEXT)')
            db.execute('INSERT INTO "数据源关系" VALUES (?, ?, ?)', (
                "订单", "资金", json.dumps([{"leftField": "商品ID", "rightField": "商品ID"}])))
            assert ("商品ID", "商品ID") not in recommendations(db)
        other = WorkspaceStorageDescriptor("duckdb", database, "other-owner", "second")
        with open_db(other) as db:
            assert api.state(db)["template"]["revision"] == 0 and not api.state(db)["pairs"]
            intent = {"action": "import", "files": files}
            check = api.preview(db, intent)
            api.apply(db, intent, check["token"])
            assert api.export(db) == files
            assert not EquivalenceStore(db).records("binding")
            bind = {"action": "bind", "rule": rule, "fields": [{"tableKey": "资金", "field": "子订单号"}, {"tableKey": "订单", "field": "子订单编号"}]}
            api.apply(db, bind, api.preview(db, bind)["token"])
            assert len(EquivalenceStore(db).records("binding")) == 1
    print("字段等价 · 断点、增量、排序、纠错、模板合同和双键隔离通过")


if __name__ == "__main__":
    main()

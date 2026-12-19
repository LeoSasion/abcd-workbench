"""Offline planning costs and correctness. All inputs are synthetic."""
from __future__ import annotations

import json
from pathlib import Path
import statistics
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import analysis_planner as planner
import semantic_vocabulary as vocab
from analysis_efficiency import PlanningMeter, plain_field_request
from dashboard_schema import ensure_dashboard_tables
from field_profiles import RequestValueProfiles, sample_field_value_profiles
from storage_engine import load_duckdb, WorkspaceStorageDescriptor
from web_agent.context import activate_web_agent_context
from workspace_database import database_table_columns, database_table_exists, workspace_database

SCOPE = {"key": "fixture", "userWorkspaceKey": "test-user", "storageEngine": "duckdb"}
QUESTIONS = [
    ("在抖音订单按城市汇总销售金额生成柱状图", []),
    ("抖音订单中支付状态为已支付的销售金额求和", [("支付状态", "已支付")]),
    ("统计抖音订单中上海的销售金额", [("城市", "上海")]),
    ("统计抖音订单中新增的销售金额", [("客户类型", "新增")]),
    ("在抖音订单按城市汇总新增的销售金额生成柱状图", [("客户类型", "新增")]),
]


def seed(path: Path, rows: int):
    load_duckdb(ROOT).connect(str(path)).close()
    descriptor = WorkspaceStorageDescriptor("duckdb", path, SCOPE["userWorkspaceKey"], SCOPE["key"])
    with workspace_database(descriptor, purpose="planning-test", project_root=ROOT) as db:
        ensure_dashboard_tables(db)
        db.execute('CREATE TABLE "应用导航" ("id" BIGINT, "模块键" TEXT, "模块名称" TEXT, '
                   '"模块类型" TEXT, "数据表键" TEXT, "排序" INTEGER)')
        for index in range(7):
            name = "抖音订单" if not index else f"样例报表{index}"
            table = f"table_{index+1}"
            db.execute('INSERT INTO "应用导航" VALUES (?,?,?,?,?,?)',
                       [index + 1, f"demo{index}", name, "table", table, index + 1])
            fields = ['i%23 AS "销售金额"', """CASE WHEN i%2=0 THEN '上海' ELSE '北京' END AS "城市" """,
                      """CASE WHEN i%2=0 THEN '已支付' ELSE '待支付' END AS "支付状态" """]
            fields.append("""CASE WHEN i%2=0 THEN '新增' ELSE '存量' END AS "客户类型" """)
            fields += [f'i%{100+j} AS "参考字段{j}"' for j in range(36)]
            db.execute(f'CREATE TABLE "{table}" AS SELECT {", ".join(fields)} FROM range({rows}) AS t(i)')
        db.execute("""CREATE TABLE "late" AS SELECT CASE WHEN i < 150 THEN '常见' ELSE '迟到' END AS "时间",
            CASE WHEN i<120 THEN '相同' ELSE CAST(i AS VARCHAR) END AS "多值", i AS "编号" FROM range(170) t(i)""")
        db.commit()


def check(path: Path, repeats: int):
    with planner.open_connection(path, workspace_info=SCOPE) as conn, conn.read_snapshot(preload_columns=True):
        assert database_table_exists(conn, "late") and not database_table_exists(conn, "missing")
        cols = database_table_columns(conn, "late")
        assert cols == ["时间", "多值", "编号"]
        cols.clear()
        assert len(database_table_columns(conn, "late")) == 3
        values = RequestValueProfiles(conn, "late")
        fields = ["时间", "多值", "编号"]
        expected = [p for p in sample_field_value_profiles(conn, "late", fields) if p["groupable"]]
        assert values.read("table_1", fields) == []
        assert values.read("late", fields) == expected and values.grouped == 2
        assert values.read("late", fields) == expected and values.grouped == 2
        assert expected[0]["values"][-1] == {"value": "迟到", "count": 20}
    for prompt, expected in QUESTIONS:
        elapsed = []
        for _ in range(repeats):
            result = planner.build_analysis_plan(prompt, path, workspace_key=SCOPE["key"], workspace_info=SCOPE)
            match = result["matched"]
            assert match["table"]["name"] == "抖音订单"
            assert [(p["field"], p["value"]) for p in match["profileMatches"]] == expected
            meter = result["efficiency"]
            assert meter["route"] == "local" and not meter["calls"]
            assert meter["groupedColumns"] == (3 if expected else 0)
            assert "上海" not in json.dumps(meter, ensure_ascii=False)
            elapsed.append(meter["elapsedMs"])
        print("Planning", prompt, "groups", meter["groupedColumns"], "median ms", statistics.median(elapsed))


def routing():
    assert not plain_field_request("在订单按城市统计上海的销量", {"name": "订单"}, ["城市", "销量"])
    assert not plain_field_request("订单金额>0", {"name": "订单"}, ["金额"])
    with vocab.planning_vocabulary_snapshot():
        with patch.object(vocab, "_trusted_resource_signature", wraps=vocab._trusted_resource_signature) as probe:
            for _ in range(100):
                vocab.semantic_keywords("time")
            assert probe.call_count == 0
        with activate_web_agent_context(user_workspace_key="other", workspace_key="fixture"):
            assert vocab.load_semantic_vocabulary()["activeProfiles"] == []
        assert vocab.load_semantic_vocabulary()["activeProfiles"] == ["apparel-ecommerce"]
    meter = PlanningMeter()
    responses = [{"content": "", "usage": {}},
                 {"content": '{"summary":"合成结果"}', "usage": {"prompt_tokens": 5, "completion_tokens": 2}}]
    with (patch.object(planner, "load_llm_status", return_value={"configured": True}),
          patch.object(planner, "build_llm_ask_context", return_value={"synthetic": True}),
          patch.object(planner, "chat_llm", side_effect=responses) as llm):
        outcome = planner.build_llm_ask_plan(None, "测试", {}, {}, {}, [], meter=meter, simple=True)
        assert outcome["ok"] and llm.call_count == 2
        assert llm.call_args_list[0].kwargs["thinking_override"] is False
        assert "thinking_override" not in llm.call_args_list[1].kwargs
        assert [c["stage"] for c in meter.calls] == ["brief", "plan"]
        assert not meter.calls[0]["ok"] and meter.calls[1]["inputTokens"] == 5
        assert "合成结果" not in str(meter.report())
        for invalid in ('["unexpected"]', '{"summary":true}', '{"safeCommands":["unrelated"]}'):
            llm.side_effect = [{"content": invalid}, {"content": '{"summary":"OK","safeCommands":"unrelated"}'}]
            attempt = PlanningMeter()
            out = planner.build_llm_ask_plan(None, "测试", {}, {}, {}, [], meter=attempt, simple=True)
            assert out["plan"]["safeCommands"] == [] and [c["ok"] for c in attempt.calls] == [False, True]
        llm.side_effect = [{"content": "[]"}]
        out = planner.build_llm_ask_plan(None, "测试", {}, {}, {}, [], simple=False)
        assert not out["ok"]


if __name__ == "__main__":
    benchmark = "--benchmark" in sys.argv
    (ROOT / "tmp").mkdir(exist_ok=True)
    with (
        tempfile.TemporaryDirectory(prefix="planner-", dir=ROOT / "tmp") as tmp,
        activate_web_agent_context("apparel-ecommerce", user_workspace_key=SCOPE["userWorkspaceKey"], workspace_key=SCOPE["key"]),
        patch.object(planner, "chat_llm", side_effect=AssertionError("No external model permitted")) as external,
        patch.object(planner, "load_llm_status", return_value={"configured": False}),
    ):
        database = Path(tmp) / "sample.duckdb"
        seed(database, 50000 if benchmark else 1000)
        routing()
        check(database, 5 if benchmark else 1)
        external.assert_not_called()
    print("Planner cost, sample rejection, scope isolation and model fallback OK")

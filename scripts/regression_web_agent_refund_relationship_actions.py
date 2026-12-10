import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis_planner import (
    build_analysis_plan,
    build_refund_relationship_commands,
    refund_composite_relationship_match,
)
from bi_cli import cli_workspace_storage_descriptor
from dashboard_schema import ensure_dashboard_tables
from domain_recipe_compiler import compile_relationship_binding
from relationship_tools import ensure_relationship_table
from runtime_dependencies import load_duckdb
from sqlite_helpers import quote_identifier
from web_agent.application_service import build_confirmation_prompt
from web_agent.context import activate_web_agent_context
from web_agent.domain_packs import WebAgentDomainPackScope, require_web_agent_domain_pack
from workspace_database import workspace_database
from workspace_schema import DASHBOARD_CONFIG_TABLE


PROMPT = (
    "请建立订单和售后单的退款成功复合关系：订单.主订单编号=售后单.订单号、"
    "订单.商品ID=售后单.商品ID、订单.商家编码=售后单.商家编码，三字段同时满足（AND）；"
    "售后状态包含退款成功，售后侧先按三字段预聚合退商品金额（元）、退运费金额（元）、退税费金额（元）。"
    "然后在新建仪表盘中创建三张退款指标卡和按订单.流量体裁统计退商品金额的条形图。"
)
WEB_AGENT_SCOPE = {
    "user_workspace_key": "regression-user",
    "workspace_key": "regression-refund-relationship",
}
TMP_ROOT = ROOT / "tmp"


def ask(prompt: str, db_path: Path) -> dict:
    workspace_info = {
        "storageEngine": "duckdb",
        "userWorkspaceKey": WEB_AGENT_SCOPE["user_workspace_key"],
        "key": WEB_AGENT_SCOPE["workspace_key"],
    }
    with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE):
        return build_analysis_plan(
            prompt,
            db_path,
            workspace_key=WEB_AGENT_SCOPE["workspace_key"],
            workspace_info=workspace_info,
        )


def main() -> None:
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-web-agent-refund-", dir=TMP_ROOT) as temp_dir:
        db_path = Path(temp_dir) / "financial_reports.duckdb"
        load_duckdb(ROOT).connect(str(db_path)).close()
        create_fixture_database(db_path)
        run_assertions(db_path)
        run_dynamic_table_assertions(db_path)


def create_fixture_database(db_path: Path) -> None:
    timestamp = "2026-07-13T00:00:00"
    dashboards = [
        ("default", "默认仪表盘", 10),
        ("dashboard_cost_fixture", "费用监控看板", 20),
        ("dashboard_after_sales_fixture", "售后状态分析看板", 30),
        ("dashboard_a316bd4534", "订单退款口径验收看板", 40),
    ]
    with workspace_database(
        cli_workspace_storage_descriptor(db_path),
        purpose="refund-relationship-fixture-regression",
        project_root=ROOT,
    ) as connection:
        connection.execute(
            '''
            CREATE TABLE "应用导航" (
                "id" BIGINT,
                "模块键" TEXT NOT NULL UNIQUE,
                "模块名称" TEXT NOT NULL,
                "模块类型" TEXT NOT NULL,
                "数据表键" TEXT NOT NULL DEFAULT '',
                "排序" INTEGER NOT NULL DEFAULT 0,
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL,
                "创建来源" TEXT NOT NULL DEFAULT 'manual',
                "Agent可管理" INTEGER NOT NULL DEFAULT 0,
                "领域增强来源JSON" TEXT NOT NULL DEFAULT '{}'
            )
            '''
        )
        connection.execute(
            '''
            CREATE TABLE "fixture_orders" (
                "主订单编号" TEXT,
                "商品ID" TEXT,
                "商家编码" TEXT,
                "流量体裁" TEXT
            )
            '''
        )
        connection.execute(
            '''
            CREATE TABLE "fixture_refunds" (
                "订单号" TEXT,
                "商品ID" TEXT,
                "商家编码" TEXT,
                "售后状态" TEXT,
                "退商品金额（元）" REAL,
                "退运费金额（元）" REAL,
                "退税费金额（元）" REAL
            )
            '''
        )
        connection.execute(
            '''INSERT INTO "fixture_orders" VALUES ('order-1', 'product-1', 'sku-1', '短视频')'''
        )
        connection.execute(
            '''INSERT INTO "fixture_refunds" VALUES ('order-1', 'product-1', 'sku-1', '退款成功', 100, 10, 2)'''
        )
        connection.executemany(
            '''INSERT INTO "应用导航"
               ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间", "创建来源", "Agent可管理")
               VALUES (?, ?, 'table', ?, ?, ?, ?, 'manual', 0)''',
            [
                ("source-fixture-orders", "订单", "fixture_orders", 10, timestamp, timestamp),
                ("source-fixture-refunds", "售后单", "fixture_refunds", 20, timestamp, timestamp),
            ],
        )
        ensure_dashboard_tables(connection)
        ensure_relationship_table(connection)
        connection.executemany(
            f'''INSERT INTO {quote_identifier(DASHBOARD_CONFIG_TABLE)}
                ("配置键", "配置JSON", "创建时间", "更新时间")
                VALUES (?, ?, ?, ?)''',
            [
                (
                    key,
                    json.dumps(
                        {"schemaVersion": 1, "name": name, "sort": sort, "filters": []},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    timestamp,
                    timestamp,
                )
                for key, name, sort in dashboards
            ],
        )
        connection.commit()


def run_assertions(db_path: Path) -> None:
    pack = require_web_agent_domain_pack(
        "apparel-ecommerce",
        scope=WebAgentDomainPackScope(**WEB_AGENT_SCOPE),
    ) or {}
    relationship_recipe = next(
        item
        for item in pack["relationshipRecipes"]["relationshipRecipes"]
        if item["recipeKey"] == "order-refund-success"
    )
    analysis_recipe = next(
        item
        for item in pack["analysisRecipes"]["analysisRecipes"]
        if item["analysisKey"] == "refund-reconciliation"
    )
    partial_binding = compile_relationship_binding(
        [
            {
                "tableKey": "orders",
                "name": "订单",
                "columns": ["主订单编号", "商品ID", "商家编码", "流量体裁"],
            },
            {
                "tableKey": "refunds",
                "name": "售后",
                "columns": ["订单号", "商品ID", "商家编码", "售后状态", "退商品金额（元）"],
            },
        ],
        PROMPT,
        relationship_recipe,
        analysis_recipe,
        pack["entities"],
    )
    assert partial_binding == {}

    initial = ask(PROMPT, db_path)
    match = initial["matched"]["relationshipMatch"]
    assert initial["recommendedCommands"] == []
    assert initial["llmPlan"]["plan"]["needsClarification"] is True
    assert match["combinator"] == "AND"
    assert match["relationshipRecipeKey"] == "order-refund-success"
    assert match["analysisRecipeKey"] == "refund-reconciliation"
    assert match["domainEnhancementSource"]["resourceType"] == "analysisRecipes"
    assert len(match["fieldMappings"]) == 3
    assert match["relationFilters"] == [{"side": "right", "field": "售后状态", "operator": "contains", "value": "退款成功", "enabled": True}]
    assert [item["field"] for item in match["preAggregation"]["measures"]] == ["退商品金额（元）", "退运费金额（元）", "退税费金额（元）"]

    confirmed_prompt = PROMPT + "；关系口径确认：订单与售后单三字段同时满足（AND），售后状态包含退款成功；目标仪表盘：默认仪表盘"
    confirmed = ask(confirmed_prompt, db_path)
    actions = [item["action"] for item in confirmed["recommendedCommands"]]
    assert confirmed["requiresConfirmation"] is True
    semantic_plan = confirmed["semanticQueryPlan"]
    assert semantic_plan["status"] == "needs-relationship"
    assert semantic_plan["autoExecutable"] is False
    assert semantic_plan["executionGate"] == {
        "blockedActionCount": 4,
        "blockedActionKinds": ["insert-widget"],
        "resumeAfterActionKinds": ["save-relationship"],
    }
    assert len(actions) == 1
    relation_action = actions[0]
    assert relation_action["kind"] == "save-relationship"
    assert len(relation_action["fieldMappings"]) == 3
    assert relation_action["relationFilters"][0]["value"] == "退款成功"
    assert len(relation_action["preAggregation"]["measures"]) == 3
    assert relation_action["domainEnhancementSource"]["recipeKey"] == "order-refund-success"
    assert relation_action["domainEnhancementSource"]["capability"] == "refund-analysis"
    assert relation_action["domainEnhancementSource"]["packDigest"].startswith("sha256:")
    assert all(item["action"].get("kind") != "insert-widget" for item in confirmed["recommendedCommands"])
    planned_actions = [item["action"] for item in build_refund_relationship_commands(None, match, "default")]
    assert [action["title"] for action in planned_actions[1:4]] == ["退款成功商品退款额", "退款成功运费退款额", "退款成功税费退款额"]
    assert all(action["filters"][0]["field"] == "售后状态" for action in planned_actions[1:4])
    assert planned_actions[4]["relationship"]["groupFields"] == [{"side": "left", "field": "流量体裁"}]
    validated_relationship = {
        "relationKey": "rel_order_refund_success",
        "name": "订单-退款成功售后复合关系",
        "leftTableKey": match["leftTable"]["tableKey"],
        "rightTableKey": match["rightTable"]["tableKey"],
        "fieldMappings": match["fieldMappings"],
        "relationFilters": match["relationFilters"],
        "preAggregation": match["preAggregation"],
        "validation": {"status": "validated"},
        "joinType": "left",
        "enabled": True,
    }
    resumed_actions = [item["action"] for item in build_refund_relationship_commands(None, match, "default", [validated_relationship])]
    assert len(resumed_actions) == 4
    assert all(action["kind"] == "insert-widget" for action in resumed_actions)
    with workspace_database(
        cli_workspace_storage_descriptor(db_path),
        purpose="refund-relationship-validation-regression",
        project_root=ROOT,
    ) as connection:
        connection.execute(
            '''INSERT INTO "数据源关系"
               ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
               VALUES (?, ?, ?, ?, ?, ?, 'left', 1, 30, ?, ?)''',
            (
                validated_relationship["relationKey"], validated_relationship["name"],
                validated_relationship["leftTableKey"], validated_relationship["rightTableKey"],
                json.dumps(validated_relationship["fieldMappings"], ensure_ascii=False),
                json.dumps({
                    "relationFilters": validated_relationship["relationFilters"],
                    "preAggregation": validated_relationship["preAggregation"],
                    "validation": {"status": "validated", "validatedAt": "2026-07-13T00:00:00", "metrics": {"rowInflationRate": 1, "refundReconciliation": []}},
                }, ensure_ascii=False),
                "2026-07-13T00:00:00", "2026-07-13T00:00:00",
            ),
        )
        connection.commit()
    resumed = ask(confirmed_prompt, db_path)
    assert resumed["semanticQueryPlan"]["status"] == "ready"
    assert resumed["semanticQueryPlan"]["autoExecutable"] is True
    assert resumed["semanticQueryPlan"]["joinPlan"]["rootTable"] == match["leftTable"]["tableKey"]
    resumed_command_actions = [item["action"] for item in resumed["recommendedCommands"]]
    assert len(resumed_command_actions) == 4
    assert all(action["kind"] == "insert-widget" for action in resumed_command_actions)
    assert all(action["domainEnhancementSource"]["recipeKey"] == "refund-reconciliation" for action in resumed_command_actions)
    assert resumed["analysisDefinition"]["provenance"]["recipeKey"] == "refund-reconciliation"
    assert resumed["analysisReceipt"]["provenance"] == resumed["analysisDefinition"]["provenance"]

    sku_prompt = "按照SKU分类，列出退款率前十名的SKU排行榜 到看板04"
    sku_initial = ask(sku_prompt, db_path)
    sku_match = sku_initial["matched"]["relationshipMatch"]
    assert sku_initial["recommendedCommands"] == []
    assert sku_initial["matched"]["profileMatches"] == []
    assert sku_initial["matched"]["dashboard"]["name"] == "订单退款口径验收看板"
    assert sku_match["analysisKind"] == "sku-refund-ranking"
    assert sku_match["domainEnhancementSource"]["recipeKey"] == "sku-refund-ranking"
    assert sku_match["combinator"] == "AND"
    assert len(sku_match["fieldMappings"]) == 3

    sku_confirmed = ask(sku_prompt + "；关系口径确认：订单与售后单三字段同时满足（AND），售后状态包含退款成功", db_path)
    sku_actions = [item["action"] for item in sku_confirmed["recommendedCommands"]]
    assert len(sku_actions) == 1
    assert sku_actions[0]["kind"] == "insert-widget"
    assert sku_confirmed["semanticQueryPlan"]["executionGate"] == {
        "blockedActionCount": 0,
        "blockedActionKinds": [],
        "resumeAfterActionKinds": [],
    }
    planned_sku_actions = [item["action"] for item in build_refund_relationship_commands(None, sku_match, "dashboard_a316bd4534")]
    assert [action["kind"] for action in planned_sku_actions] == ["save-relationship", "insert-widget"]
    sku_action = planned_sku_actions[1]
    assert sku_action["dashboardKey"] == "dashboard_a316bd4534"
    assert sku_action["title"] == "SKU退款率前十名"
    assert sku_action["dimension"] == "商家编码"
    assert sku_action["topN"] == 10
    assert sku_action["valueFormat"] == "percent"
    assert sku_action["relationship"]["aggregation"] == "match-rate"
    assert sku_action["relationship"]["groupFields"] == [{"side": "left", "field": "商家编码"}]
    assert sku_action["domainEnhancementSource"]["recipeKey"] == "sku-refund-ranking"
    assert sku_confirmed["analysisReceipt"]["provenance"]["recipeKey"] == "sku-refund-ranking"
    print("WebAgent refund relationship actions regression: ok")


def run_dynamic_table_assertions(db_path: Path) -> None:
    prompt = (
        "请为北区订单明细和北区售后明细建立三字段复合关系，同时满足订单编号、商品编号、SKU编码，"
        "退款状态包含退款成功，右表预聚合退款金额和运费退款金额。"
    )
    with workspace_database(
        cli_workspace_storage_descriptor(db_path),
        purpose="refund-relationship-dynamic-table-regression",
        project_root=ROOT,
    ) as connection:
        connection.execute(
            '''
            CREATE TABLE "aaa_orders" (
                "订单编号" TEXT, "商品编号" TEXT, "SKU编码" TEXT, "渠道" TEXT
            )
            '''
        )
        connection.execute(
            '''
            CREATE TABLE "aaa_refunds" (
                "主订单编号" TEXT, "商品编号" TEXT, "SKU编码" TEXT, "退款状态" TEXT,
                "退款金额" REAL, "运费退款金额" REAL
            )
            '''
        )
        timestamp = "2026-07-15T00:00:00"
        connection.execute(
            '''INSERT INTO "应用导航"
               ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间", "创建来源", "Agent可管理")
               VALUES (?, ?, 'table', ?, 1, ?, ?, 'manual', 0)''',
            ("source-aaa-orders", "北区订单明细", "aaa_orders", timestamp, timestamp),
        )
        connection.execute(
            '''INSERT INTO "应用导航"
               ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间", "创建来源", "Agent可管理")
               VALUES (?, ?, 'table', ?, 2, ?, ?, 'manual', 0)''',
            ("source-aaa-refunds", "北区售后明细", "aaa_refunds", timestamp, timestamp),
        )
        connection.commit()
        with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE):
            match = refund_composite_relationship_match(connection, prompt)

    assert match is not None
    assert match["leftTable"]["tableKey"] == "aaa_orders"
    assert match["rightTable"]["tableKey"] == "aaa_refunds"
    assert match["fieldMappings"] == [
        {"leftField": "订单编号", "rightField": "主订单编号"},
        {"leftField": "商品编号", "rightField": "商品编号"},
        {"leftField": "SKU编码", "rightField": "SKU编码"},
    ]
    assert match["statusField"] == "退款状态"
    assert [item["field"] for item in match["refundMeasures"]] == ["退款金额", "运费退款金额"]
    assert match["attributionDimension"] == "渠道"
    actions = [item["action"] for item in build_refund_relationship_commands(None, match, "dashboard-x")]
    assert actions[0]["leftTableKey"] == "aaa_orders"
    assert actions[0]["rightTableKey"] == "aaa_refunds"
    assert actions[0]["relationKey"] != "rel_order_refund_success"
    assert [action["title"] for action in actions[1:3]] == ["退款成功商品退款额", "退款成功运费退款额"]
    assert actions[3]["relationship"]["groupFields"] == [{"side": "left", "field": "渠道"}]

    confirmation = build_confirmation_prompt(
        prompt,
        {"matched": {"relationshipMatch": match}},
        {"relationship": {
            "leftTableKey": "aaa_orders",
            "rightTableKey": "aaa_refunds",
            "fieldMappings": match["fieldMappings"],
            "relationFilters": match["relationFilters"],
            "preAggregation": match["preAggregation"],
        }},
    )
    assert "北区订单明细.订单编号=北区售后明细.主订单编号" in confirmation
    assert "退款状态包含退款成功" in confirmation
    assert "订单与售后单三字段" not in confirmation


if __name__ == "__main__":
    main()

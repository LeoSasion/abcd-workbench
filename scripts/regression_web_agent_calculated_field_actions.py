import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analysis_matching
import analysis_planner
import field_profiles
from analysis_matching import match_field_candidates
from analysis_planner import (
    build_analysis_plan,
    build_agent_business_context,
    build_llm_ask_context,
    build_refund_ratio_calculated_field_target,
)
from calculated_fields import recommend_table_calculated_fields, upsert_expression_calculated_field
from dashboard_schema import insert_dashboard_config
from formula_engine import parse_and_validate_formula
from scripts.lib.regression_fixtures import create_regression_database
from semantic_vocabulary import load_semantic_vocabulary
from storage_engine import WorkspaceStorageDescriptor, load_duckdb
from web_agent.context import activate_web_agent_context
from workspace_database import workspace_database


ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = ROOT / "tmp"
PROMPT = "给售后表增加一个口径（新字段），这个字段名为“退款比例”，它取值于计算（退款金额/应付金额）x100%"
CONFIRMED_PROMPT = PROMPT + "；数据口径：售后单-退商品金额（元）、应付金额（元）"
EXPECTED_FORMULA = "SAFE_DIVIDE([退商品金额（元）],[应付金额（元）])"
WEB_AGENT_SCOPE = {
    "user_workspace_key": "regression-user",
    "workspace_key": "regression-calculated-fields",
}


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
    semantic_config = json.loads(
        (
            ROOT
            / ".agents"
            / "skills"
            / "web-agent"
            / "assets"
            / "core"
            / "semantic_vocabulary.json"
        ).read_text(encoding="utf-8")
    )
    pack_vocabulary = json.loads(
        (
            ROOT
            / ".agents"
            / "skills"
            / "web-agent"
            / "assets"
            / "domain-packs"
            / "apparel-ecommerce"
            / "vocabulary.json"
        ).read_text(encoding="utf-8")
    )
    assert semantic_config["version"] == 1
    assert set(semantic_config) == {"version", "base"}
    assert "calculatedFieldRecommendations" not in semantic_config["base"]
    assert "signed-net-amount" not in json.dumps(semantic_config, ensure_ascii=False)
    loaded_vocabulary = load_semantic_vocabulary()
    assert loaded_vocabulary["activeProfiles"] == []
    assert "calculatedFieldRecommendations" not in loaded_vocabulary
    with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE):
        loaded_pack_vocabulary = load_semantic_vocabulary()
        assert loaded_pack_vocabulary["activeProfiles"] == ["apparel-ecommerce"]
        assert "calculatedFieldRecommendations" not in loaded_pack_vocabulary
        for group, values in pack_vocabulary["keywordGroups"].items():
            assert set(values) <= set(loaded_pack_vocabulary["keywordGroups"][group])
        for rule in pack_vocabulary["tagRules"]:
            assert rule in loaded_pack_vocabulary["tagRules"]
        assert (
            loaded_pack_vocabulary["relationNameReplacements"]
            | pack_vocabulary["relationNameReplacements"]
            == loaded_pack_vocabulary["relationNameReplacements"]
        )
        assert set(pack_vocabulary["relationshipKeywords"]) <= set(
            loaded_pack_vocabulary["relationshipKeywords"]
        )
        assert set(pack_vocabulary["relationshipCandidateTags"]) <= set(
            loaded_pack_vocabulary["relationshipCandidateTags"]
        )
        for rule in pack_vocabulary["relationshipAffinityRules"]:
            assert rule in loaded_pack_vocabulary["relationshipAffinityRules"]

    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-calculated-recommendations-", dir=TMP_ROOT) as temporary:
        fixture_path = Path(temporary) / "recommendations.duckdb"
        load_duckdb(ROOT).connect(str(fixture_path)).close()
        fixture_descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            fixture_path,
            WEB_AGENT_SCOPE["user_workspace_key"],
            WEB_AGENT_SCOPE["workspace_key"],
        )
        with workspace_database(
            fixture_descriptor,
            purpose="calculated-field-recommendations-regression",
            project_root=ROOT,
        ) as connection:
            connection.execute('CREATE TABLE "table_imported" ("动账方向" TEXT, "动账金额" DOUBLE)')
            drafts = recommend_table_calculated_fields(connection, "table_imported")
            assert drafts == []
            with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE):
                pack_drafts = recommend_table_calculated_fields(connection, "table_imported")
            assert len(pack_drafts) == 1
            assert pack_drafts[0]["name"] == "动账净额"
            assert pack_drafts[0]["dependencies"] == ["动账方向", "动账金额"]
            assert pack_drafts[0]["domainEnhancementSource"]["packKey"] == "apparel-ecommerce"
            assert connection.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = '计算字段'"
            ).fetchone()[0] == 0
            connection.execute('CREATE TABLE "table_aliases" ("收支方向" TEXT, "流水金额" DOUBLE)')
            assert recommend_table_calculated_fields(connection, "table_aliases") == []
            with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE):
                alias_pack_drafts = recommend_table_calculated_fields(connection, "table_aliases")
            assert len(alias_pack_drafts) == 1
            assert alias_pack_drafts[0]["dependencies"] == ["收支方向", "流水金额"]
            previous_profiles = os.environ.get("BI_SEMANTIC_PROFILES")
            try:
                os.environ["BI_SEMANTIC_PROFILES"] = "ecommerce,apparel-ecommerce"
                assert load_semantic_vocabulary()["activeProfiles"] == []
                assert recommend_table_calculated_fields(connection, "table_imported") == []
                os.environ["BI_SEMANTIC_PROFILES"] = ""
                assert recommend_table_calculated_fields(connection, "table_imported") == []
            finally:
                if previous_profiles is None:
                    os.environ.pop("BI_SEMANTIC_PROFILES", None)
                else:
                    os.environ["BI_SEMANTIC_PROFILES"] = previous_profiles
    import_source = (ROOT / "import_dashboard_data.py").read_text(encoding="utf-8")
    server_source = (ROOT / "dashboard_server.py").read_text(encoding="utf-8")
    assert "ensure_table_default_calculated_fields" not in import_source
    assert "ensure_default_calculated_fields" not in server_source
    assert "ensure-calculated-fields" not in (ROOT / "bi_cli.py").read_text(encoding="utf-8")

    test_directory = tempfile.TemporaryDirectory(prefix="abcd-web-agent-calculated-", dir=TMP_ROOT)
    db_path = Path(test_directory.name) / "financial_reports.duckdb"
    create_regression_database(db_path)
    analysis_descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        db_path,
        WEB_AGENT_SCOPE["user_workspace_key"],
        WEB_AGENT_SCOPE["workspace_key"],
    )
    with workspace_database(
        analysis_descriptor,
        purpose="calculated-field-analysis-fixture",
        project_root=ROOT,
    ) as connection:
        connection.execute(
            'CREATE TABLE "table_31" ('
            '"id" BIGINT PRIMARY KEY, "售后单号" TEXT, "应付金额（元）" DOUBLE, '
            '"退商品金额（元）" DOUBLE, "退运费金额（元）" DOUBLE)'
        )
        connection.executemany(
            'INSERT INTO "table_31" VALUES (?, ?, ?, ?, ?)',
            [(1, "after-1", 100, 10, 0), (2, "after-2", 200, 50, 5)],
        )
        connection.execute(
            'INSERT INTO "应用导航" '
            '("id", "模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间") '
            "VALUES (31001, 'module_31', '售后单', 'table', 'table_31', 10, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )
        insert_dashboard_config(
            connection, "after_sale", json.dumps({"name": "售后分析", "filters": []}, ensure_ascii=False),
            "2026-11-01", created_by="manual", agent_managed=0,
        )
        upsert_expression_calculated_field(
            connection,
            "table_31",
            name="退款金额比例",
            formula_text=EXPECTED_FORMULA,
            fmt={"type": "percent"},
            source="manual",
        )
        connection.commit()

    columns = ["售后单号", "应付金额（元）", "退商品金额（元）", "退运费金额（元）"]
    with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE):
        target = build_refund_ratio_calculated_field_target(columns, PROMPT)
        assert target["name"] == "退款比例"
        assert target["formulaText"] == EXPECTED_FORMULA
        assert target["dependencies"] == ["退商品金额（元）", "应付金额（元）"]
        assert target["domainEnhancementSource"]["recipeKey"] == "refund-amount-ratio"
    with activate_web_agent_context("none", **WEB_AGENT_SCOPE):
        assert build_refund_ratio_calculated_field_target(columns, PROMPT) == {}
    parse_and_validate_formula(EXPECTED_FORMULA, mode="row", available_fields=set(columns))

    with (
        patch.object(analysis_planner, "load_llm_status", return_value={"configured": False}),
        patch.object(
            analysis_planner, "semantic_field_candidate_pool", wraps=analysis_planner.semantic_field_candidate_pool,
        ) as field_pool,
        patch.object(
            field_profiles, "sample_field_value_profiles", wraps=field_profiles.sample_field_value_profiles,
        ) as value_samples,
    ):
        status = ask("检查系统状态", db_path)
        assert status["intent"] == "status" and status["semanticQueryPlan"] is None
        field_pool.assert_not_called()
        value_samples.reset_mock()
        ranked_chart = ask(
            "在售后分析看板新增售后单条形图，按售后单号排名，汇总退款金额比例；业务口径确认：指定售后单（售后单号=after-1）",
            db_path,
        )
        assert ranked_chart["semanticQueryPlan"], ranked_chart["notes"]
        assert ranked_chart["matched"]["selectedBusinessScope"]["filters"][0]["value"] == "after-1"
        field_pool.assert_called_once()
        assert [call.args[1] for call in value_samples.call_args_list] == ["table_31"]

    with (
        workspace_database(analysis_descriptor, project_root=ROOT) as connection,
        patch.object(
            analysis_matching, "configured_field_types", wraps=analysis_matching.configured_field_types,
        ) as field_types,
        patch.object(
            analysis_matching, "sample_numeric_columns", wraps=analysis_matching.sample_numeric_columns,
        ) as sample,
        patch.object(
            analysis_matching, "calculated_field_names", wraps=analysis_matching.calculated_field_names,
        ) as names,
    ):
        context = analysis_matching.table_field_context(connection, "table_31", "按售后单号统计退款金额比例")
        field_types.assert_called_once_with(connection, "table_31")
        sample.assert_called_once_with(connection, "table_31", columns)
        names.assert_called_once_with(connection, "table_31")
        assert context["dimension"] == "售后单号"
        assert context["measure"] == "退款金额比例"

    initial = ask(PROMPT, db_path)
    assert initial["intent"] == "calculated-field"
    assert initial["matched"]["table"]["tableKey"] == "table_31"
    assert initial["matched"]["dashboard"] == {}
    assert initial["matched"]["referencedFields"] == ["退商品金额（元）", "应付金额（元）"]
    assert initial["recommendedCommands"] == []
    assert initial["llmPlan"]["plan"]["needsClarification"] is True

    confirmed = ask(CONFIRMED_PROMPT, db_path)
    assert confirmed["intent"] == "calculated-field"
    assert confirmed["requiresConfirmation"] is True
    assert len(confirmed["recommendedCommands"]) == 1
    action = confirmed["recommendedCommands"][0]["action"]
    assert action["kind"] == "save-calculated-field"
    assert action["tableKey"] == "table_31"
    assert action["name"] == "退款比例"
    assert action["formulaText"] == EXPECTED_FORMULA
    assert action["format"] == {"type": "percent"}
    assert action["agentManaged"] is True
    source = action["domainEnhancementSource"]
    assert source["packKey"] == "apparel-ecommerce"
    assert source["packVersion"] == "1.2.0"
    assert source["resourceType"] == "metrics"
    assert source["recipeKey"] == "refund-amount-ratio"
    assert source["capability"] == "refund-analysis"
    assert source["packDigest"].startswith("sha256:")
    assert source["resourceDigest"].startswith("sha256:")
    assert confirmed["analysisDefinition"]["provenance"] == source
    assert confirmed["analysisReceipt"]["provenance"] == source

    analysis_prompt = "在售后表统计退款金额比例低于20%的记录条数"
    with workspace_database(
        analysis_descriptor,
        purpose="calculated-field-analysis-regression",
        project_root=ROOT,
    ) as connection:
        candidates = match_field_candidates(connection, analysis_prompt)
        assert candidates
        assert candidates[0]["field"] == "退款金额比例"
        assert candidates[0]["source"] == "calculated"
        assert candidates[0]["valueFormat"] == "percent"
        table_context = {
            "selectedTable": {"tableKey": "table_31", "name": "售后单"},
            "tables": [{"tableKey": "table_31", "name": "售后单", "rows": 1393, "columns": 51}],
        }
        field_context = {
            "referencedFields": ["退款金额比例"],
            "filters": [],
            "measures": ["退款金额比例"],
            "dimensions": [],
        }
        business_context = build_agent_business_context(
            connection,
            analysis_prompt,
            table_context,
            {},
            field_context,
        )
        calculated_entry = next(
            item for item in business_context["entries"] if item.get("assetType") == "calculated-field"
        )
        assert "SAFE_DIVIDE" in calculated_entry["text"]
        assert "percent" in calculated_entry["text"]
        llm_context = build_llm_ask_context(
            connection,
            analysis_prompt,
            table_context,
            {},
            field_context,
            [],
            business_context=business_context,
        )
        assert llm_context["calculatedFields"][0]["name"] == "退款金额比例"
        assert llm_context["calculatedFields"][0]["format"] == {"type": "percent"}
    test_directory.cleanup()
    print("WebAgent calculated field actions regression: ok")


if __name__ == "__main__":
    main()

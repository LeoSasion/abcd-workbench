"""Shared Agent analysis contract across WebAgent planning and AI Assistant consumption."""

from __future__ import annotations

import json
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis_planner import (
    add_business_scope_evidence,
    build_conditional_metric_widget_targets,
    build_chart_widget_target,
    build_unconfirmed_analysis_llm_plan,
    build_refund_relationship_commands,
    confirmed_business_scope_from_prompt,
    detect_analysis_intent,
    derive_business_scope_alternatives,
    extract_ratio_formula_condition,
    normalize_business_scope_candidates,
    normalize_semantic_metric_requests,
    refine_business_scope_candidates,
    refund_composite_relationship_match,
)
from analysis_definition import (
    ANALYSIS_DEFINITION_SCHEMA,
    ANALYSIS_RECEIPT_SCHEMA,
    build_analysis_receipt,
    build_definition_digest,
    compile_analysis_definition,
    attach_analysis_context_to_commands,
)
from table_query_tools import reconcile_analysis_widget
from relationship_tools import build_relationship_query
from semantic_query_planner import build_semantic_query_plan
from storage_engine import WorkspaceStorageDescriptor, load_duckdb
from web_agent.context import activate_web_agent_context
from workspace_database import WorkspaceDatabaseConnection, workspace_database


CASES_PATH = ROOT / "tests" / "agent_golden_cases.json"
COLUMNS = ["售后状态", "退商品金额（元）", "应付金额（元）", "退款金额比例"]
WEB_AGENT_SCOPE = {
    "user_workspace_key": "regression-user",
    "workspace_key": "regression-golden-cases",
}


def create_golden_fixture(connection: WorkspaceDatabaseConnection) -> None:
    connection.execute(
        '''
        CREATE TABLE "应用导航" (
            "id" BIGINT,
            "模块键" TEXT,
            "模块名称" TEXT,
            "模块类型" TEXT,
            "数据表键" TEXT,
            "排序" INTEGER
        )
        '''
    )
    connection.executemany(
        'INSERT INTO "应用导航" VALUES (?, ?, ?, ?, ?, ?)',
        [
            (1, "module-orders", "订单", "table", "table_32", 10),
            (2, "module-refunds", "售后单", "table", "table_31", 20),
        ],
    )
    connection.execute(
        '''
        CREATE TABLE "table_32" (
            "主订单编号" TEXT,
            "商品ID" TEXT,
            "商家编码" TEXT,
            "流量体裁" TEXT
        )
        '''
    )
    connection.execute(
        '''
        CREATE TABLE "table_31" (
            "订单号" TEXT,
            "商品ID" TEXT,
            "商家编码" TEXT,
            "售后状态" TEXT,
            "退商品金额（元）" DOUBLE,
            "退运费金额（元）" DOUBLE,
            "退税费金额（元）" DOUBLE,
            "应付金额（元）" DOUBLE,
            "退款金额比例" DOUBLE,
            "售后类型" TEXT,
            "商品发货状态" TEXT,
            "售后原因" TEXT
        )
        '''
    )

    orders: list[tuple[object, ...]] = []
    refunds: list[tuple[object, ...]] = []
    for sku_index in range(1, 13):
        sku = f"SKU-{sku_index:02d}"
        matched_orders = min(sku_index, 10)
        for order_index in range(1, 11):
            order_id = f"order-{sku_index:02d}-{order_index:02d}"
            product_id = f"product-{sku_index:02d}-{order_index:02d}"
            orders.append((order_id, product_id, sku, "直播" if order_index % 2 else "商城"))
            if order_index <= matched_orders:
                refunds.append(
                    (
                        order_id,
                        product_id,
                        sku,
                        "同意退款，退款成功",
                        10.0,
                        1.0,
                        0.5,
                        20.0,
                        0.1,
                        "未发货退款",
                        "未发货",
                        "尺码不合",
                    )
                )

    extra_index = 1
    while len(refunds) < 751:
        refunds.append(
            (
                f"refund-only-{extra_index:04d}",
                f"refund-product-{extra_index:04d}",
                f"REFUND-SKU-{extra_index:04d}",
                "同意退款，退款成功",
                10.0,
                1.0,
                0.5,
                20.0,
                0.1,
                "未发货退款",
                "未发货",
                "尺码不合",
            )
        )
        extra_index += 1

    connection.executemany('INSERT INTO "table_32" VALUES (?, ?, ?, ?)', orders)
    connection.executemany(
        'INSERT INTO "table_31" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        refunds,
    )
    connection.commit()


def fail(case: dict, detail: str) -> None:
    raise AssertionError(f"[{case['stage']}/{case['id']}] {detail}")


def run_case(case: dict, connection: WorkspaceDatabaseConnection) -> None:
    kind = case["kind"]
    expected = case.get("expected") or {}
    if kind == "ratio-condition":
        result = extract_ratio_formula_condition(COLUMNS, case["prompt"])
        for key, value in expected.items():
            if result.get(key) != value:
                fail(case, f"{key} expected={value!r} actual={result.get(key)!r}; result={result}")
        formula = str(result.get("condition") or "")
        for forbidden in case.get("forbidden") or []:
            if forbidden in formula:
                fail(case, f"forbidden formula fragment: {forbidden}; formula={formula}")
        return
    if kind == "conditional-metrics":
        targets = build_conditional_metric_widget_targets({"columns": COLUMNS}, case["prompt"])
        if len(targets) != int(expected["count"]):
            fail(case, f"expected {expected['count']} actions, actual={len(targets)}; targets={targets}")
        formulas = "\n".join(str(item.get("metricFormulaText") or "") for item in targets)
        for fragment in expected.get("formulaContains") or []:
            if fragment not in formulas:
                fail(case, f"missing formula fragment: {fragment}; formulas={formulas}")
        return
    if kind == "analysis-gate":
        detected = detect_analysis_intent(
            semantic_plan_applicable=False,
            semantic_metric_requests=case.get("metricRequests") or [],
            metric_widget_request=bool(case.get("metricWidget")),
            chart_widget_request=bool(case.get("chartWidget")),
        )
        gate = build_unconfirmed_analysis_llm_plan()
        plan = gate.get("plan") or {}
        if not detected or gate.get("model") != expected["model"]:
            fail(case, f"analysis intent gate mismatch: detected={detected}; gate={gate}")
        if plan.get("analysisPlan") or plan.get("suggestedCharts") or not plan.get("needsClarification"):
            fail(case, f"unconfirmed gate leaked final plan: {gate}")
        return
    if kind == "chart-target":
        dimension = str(expected["dimension"])
        measure = str(expected.get("measure") or "")
        chart_columns = [dimension, *([measure] if measure else []), "退款金额比例"]
        field_context = {
            "dimension": dimension,
            "dimensions": [dimension],
            "measure": measure,
            "measures": [field for field in [measure, "退款金额比例"] if field],
            "referencedFields": [field for field in [dimension, measure] if field],
            "filters": [],
        }
        selected = {
            "tableKey": "table_31", "field": dimension, "aggregation": "count",
            "source": "golden", "confidence": 1,
        }
        candidates = [selected]
        if measure:
            candidates.append({
                "tableKey": "table_31", "field": measure, "aggregation": "sum",
                "valueFormat": "currency", "source": "golden", "confidence": 1,
            })
        else:
            candidates.append({
                "tableKey": "table_31", "field": "退款金额比例", "aggregation": "sum",
                "valueFormat": "percent", "source": "golden", "confidence": 0.99,
            })
        target = build_chart_widget_target(
            "table_31", chart_columns, field_context, candidates, selected,
            expected["widgetType"], case["prompt"], connection=connection,
        )
        for key in ("widgetType", "dimension", "aggregation", "valueFormat"):
            if target.get(key) != expected.get(key):
                fail(case, f"chart {key} mismatch: expected={expected.get(key)!r}; target={target}")
        if target.get("measure", "") != measure:
            fail(case, f"chart measure mismatch: expected={measure!r}; target={target}")
        return
    if kind == "conditional-reconciliation":
        targets = build_conditional_metric_widget_targets({"columns": COLUMNS}, case["prompt"])
        if len(targets) != int(expected["metricCount"]):
            fail(case, f"conditional metric count mismatch: {targets}")
        filters = [{
            "field": "售后状态", "operator": "equals", "value": "同意退款，退款成功", "enabled": True,
        }]
        for target in targets:
            formula = str(target.get("metricFormulaText") or "")
            for fragment in expected.get("formulaContains") or []:
                if fragment not in formula:
                    fail(case, f"missing AND condition {fragment}: {formula}")
            action = {
                "kind": "insert-widget", "tableKey": "table_31", "dashboardKey": "default",
                "widgetType": "metric", "filters": filters, **target,
            }
            condition = extract_ratio_formula_condition(COLUMNS, case["prompt"])
            definition = compile_analysis_definition(
                question=f"{case['prompt']}；数据口径：售后单-售后状态、售后单-退商品金额（元）、售后单-退款金额比例；目标仪表盘：默认仪表盘",
                commands=[{"action": action}],
                semantic_query_plan={"status": "ready", "autoExecutable": True},
                selected_table={"tableKey": "table_31", "name": "售后单"},
                selected_dashboard={"key": "default", "name": "默认仪表盘"},
                condition_match=condition,
            )
            condition_fields = {str(item.get("field") or "") for item in definition.get("conditions") or []}
            if not set(expected["conditionFields"]).issubset(condition_fields):
                fail(case, f"analysis definition lost conditions: {definition}")
            positive_amount_condition = next(
                (item for item in definition.get("conditions") or [] if item.get("operator") == "gt"),
                {},
            )
            if str(positive_amount_condition.get("displayValue") or "").lstrip().startswith(">"):
                fail(case, f"condition display duplicated its operator: {positive_amount_condition}")
            widget = {**action, "type": "metric", "analysisDefinition": definition}
            with patch.object(connection, "execute", wraps=connection.execute) as reads:
                reconciliation = reconcile_analysis_widget(connection, "table_31", widget)
            independent_queries = [call.args[0] for call in reads.call_args_list
                                   if 'FROM "table_31" WHERE' in call.args[0]
                                   and call.args[0].startswith(("SELECT COUNT(*)", "SELECT COALESCE(SUM("))]
            if len(independent_queries) != 1:
                fail(case, "independent reconciliation must count and sum in one filtered query")
            if reconciliation.get("status") != "passed" or reconciliation.get("difference") != 0:
                fail(case, f"numeric reconciliation failed: {reconciliation}")
        return
    if kind == "analysis-definition":
        targets = build_conditional_metric_widget_targets({"columns": COLUMNS}, case["prompt"])
        commands = [
            {
                "action": {
                    "kind": "insert-widget",
                    "tableKey": "table_31",
                    "dashboardKey": "default",
                    "widgetType": "metric",
                    **target,
                }
            }
            for target in targets
        ]
        condition = extract_ratio_formula_condition(COLUMNS, case["prompt"])
        definition = compile_analysis_definition(
            question=f"{case['prompt']}；数据口径：售后单-退款金额比例；目标仪表盘：默认仪表盘",
            commands=commands,
            semantic_query_plan={"status": "ready", "autoExecutable": True},
            selected_table={"tableKey": "table_31", "name": "售后单"},
            selected_dashboard={"key": "default", "name": "默认仪表盘"},
            condition_match=condition,
        )
        if definition.get("schema") != ANALYSIS_DEFINITION_SCHEMA or definition.get("status") != expected["status"]:
            fail(case, f"analysis definition contract mismatch: {definition}")
        definition_condition = (definition.get("conditions") or [{}])[0]
        if definition_condition.get("normalizedValue") != expected["normalizedValue"]:
            fail(case, f"normalized threshold mismatch: {definition_condition}")
        if any("<20" in str(metric.get("normalizedFormula") or "") for metric in definition.get("metrics") or []):
            fail(case, f"unsafe percent threshold leaked into formula: {definition.get('metrics')}")
        clone = deepcopy(definition)
        clone["definitionKey"] = "definition_display_only_change"
        clone["metrics"] = list(reversed(clone.get("metrics") or []))
        if build_definition_digest(clone) != definition.get("definitionDigest"):
            fail(case, "definition digest changed for non-semantic key or display order")
        changed = deepcopy(definition)
        changed["conditions"][0]["normalizedValue"] = 0.25
        if build_definition_digest(changed) == definition.get("definitionDigest"):
            fail(case, "definition digest did not change after semantic threshold change")
        receipt = build_analysis_receipt(definition)
        if receipt.get("schema") != ANALYSIS_RECEIPT_SCHEMA or receipt.get("status") != "validated":
            fail(case, f"analysis receipt contract mismatch: {receipt}")
        if receipt.get("reconciliation", {}).get("status") != "not-run" or receipt.get("verificationLevel") != "definition-validated":
            fail(case, f"receipt falsely claimed numeric reconciliation: {receipt}")
        duplicate_commands = [{"action": {"kind": "open-dashboard", "duplicateAction": commands[0]["action"]}}]
        duplicate_definition = compile_analysis_definition(
            question=case["prompt"], commands=duplicate_commands,
            semantic_query_plan={"status": "ready", "autoExecutable": True},
            selected_table={"tableKey": "table_31", "name": "售后单"}, confirmed=True,
        )
        if not duplicate_definition.get("metrics"):
            fail(case, f"duplicate widget wrapper lost analysis metrics: {duplicate_definition}")
        attached = attach_analysis_context_to_commands(duplicate_commands, duplicate_definition, build_analysis_receipt(duplicate_definition))
        attached_action = attached[0]["action"]
        if not attached_action.get("analysisDefinition") or not attached_action.get("duplicateAction", {}).get("analysisDefinition"):
            fail(case, f"duplicate wrapper lost attached analysis context: {attached_action}")
        widget = {
            **commands[0]["action"],
            "type": "metric",
            "analysisDefinition": definition,
        }
        reconciliation = reconcile_analysis_widget(connection, "table_31", widget)
        if reconciliation.get("status") != "passed" or reconciliation.get("difference") != 0:
            fail(case, f"independent reconciliation failed: {reconciliation}")
        return
    if kind == "refund-relationship":
        match = refund_composite_relationship_match(connection, case["prompt"])
        if not match:
            fail(case, "composite relationship was not matched")
        if len(match["fieldMappings"]) != expected["mappingCount"] or match.get("combinator") != expected["combinator"]:
            fail(case, f"mapping/combinator mismatch: {match}")
        relation_filter = match["relationFilters"][0]
        if relation_filter.get("field") != expected["filterField"] or relation_filter.get("value") != expected["filterValue"]:
            fail(case, f"relationship filter mismatch: {relation_filter}")
        if bool(match.get("preAggregation", {}).get("enabled")) is not bool(expected["preAggregation"]):
            fail(case, f"pre-aggregation mismatch: {match.get('preAggregation')}")
        return
    if kind == "refund-relationship-actions":
        match = refund_composite_relationship_match(connection, case["prompt"])
        if not match:
            fail(case, "relationship match missing before action generation")
        # Golden action generation is deterministic: model the first run before
        # any compatible validated relationship exists in the live workspace.
        actions = build_refund_relationship_commands(
            connection,
            match,
            expected["dashboardKey"],
            saved_relationships=[],
        )
        save_action = next((item.get("action") for item in actions if (item.get("action") or {}).get("kind") == "save-relationship"), None)
        if not save_action:
            fail(case, f"save-relationship action missing: {actions}")
        if len(save_action.get("fieldMappings") or []) != expected["fieldMappingCount"]:
            fail(case, f"fieldMappings lost: {save_action}")
        return
    if kind == "sku-refund-ranking":
        match = refund_composite_relationship_match(connection, case["prompt"])
        if not match or match.get("analysisKind") != "sku-refund-ranking":
            fail(case, f"SKU refund ranking relationship mismatch: {match}")
        actions = [
            item.get("action") or {}
            for item in build_refund_relationship_commands(connection, match, expected["dashboardKey"], saved_relationships=[])
        ]
        action = next((item for item in actions if item.get("kind") == "insert-widget"), {})
        relationship = action.get("relationship") or {}
        if action.get("topN") != 10 or relationship.get("minimumGroupCount") != expected["minimumGroupCount"]:
            fail(case, f"SKU ranking safeguards missing: {action}")
        query = build_relationship_query(
            connection,
            match["leftTable"]["tableKey"], match["rightTable"]["tableKey"], match["fieldMappings"],
            group_fields=relationship["groupFields"], aggregation="match-rate", join_type="left",
            filters=[{"side": "left", "field": "商家编码", "operator": "notEmpty", "value": ""}],
            limit=10, sort_by="metric", sort_direction="desc",
            relation_filters=match["relationFilters"], pre_aggregation=match["preAggregation"],
            minimum_group_count=relationship["minimumGroupCount"],
        )
        rates = [float(row[query["metricName"]]) for row in query["rows"]]
        if len(rates) != 10 or all(abs(rate - 1) < 1e-12 for rate in rates):
            fail(case, f"SKU ranking remains misleading: {query['rows']}")
        return
    if kind == "missing-relationship":
        fields = [
            {"id": "table_32:商家编码", "tableKey": "table_32", "tableName": "订单", "field": "商家编码", "role": "dimension", "score": 1},
            {"id": "table_31:退商品金额（元）", "tableKey": "table_31", "tableName": "售后单", "field": "退商品金额（元）", "role": "measure", "score": 1},
        ]
        plan = build_semantic_query_plan(
            case["prompt"], fields, fields, [], [], selected_table_key="table_32", explicit_bindings=fields,
        )
        if plan.get("status") != expected["status"] or plan.get("autoExecutable") is not False:
            fail(case, f"missing relationship did not block execution: {plan}")
        return
    if kind == "business-scope":
        field_specs = {
            "table_31:售后类型": ("售后类型", [("未发货退款", 751)]),
            "table_31:商品发货状态": ("商品发货状态", [("未发货", 751)]),
            "table_31:售后状态": ("售后状态", [("同意退款，退款成功", 1364)]),
            "table_31:退商品金额（元）": ("退商品金额（元）", []),
        }
        fields_by_id = {
            field_id: {
                "id": field_id,
                "tableKey": "table_31",
                "field": field,
                "valueProfile": {"values": [{"value": value, "count": count} for value, count in values]},
            }
            for field_id, (field, values) in field_specs.items()
        }
        raw_scopes = [
            {"key": "direct", "label": "直接分类", "confidence": 0.85, "filters": [
                {"fieldId": "table_31:售后类型", "operator": "equals", "value": "未发货退款"},
                {"fieldId": "table_31:售后状态", "operator": "equals", "value": "同意退款，退款成功"},
            ]},
            {"key": "invented", "label": "编造值", "confidence": 1, "filters": [
                {"fieldId": "table_31:售后类型", "operator": "equals", "value": "不存在"},
            ]},
        ]
        scopes = normalize_business_scope_candidates(raw_scopes, fields_by_id)
        scopes = refine_business_scope_candidates(connection, add_business_scope_evidence(connection, scopes))
        scopes = derive_business_scope_alternatives(scopes, [{
            "tableKey": "table_31",
            "fields": ["商品发货状态", "售后类型", "售后状态"],
            "rows": [{"商品发货状态": "未发货", "售后类型": "未发货退款", "售后状态": "同意退款，退款成功", "记录数": 751}],
        }], fields_by_id)
        scopes = add_business_scope_evidence(connection, scopes)
        if len(scopes) != 2 or scopes[0]["filters"][0]["field"] != expected["preferredField"]:
            fail(case, f"business scope ranking mismatch: {scopes}")
        if len(scopes[0]["filters"]) != 1 or {item.get("matchedRows") for item in scopes} != {expected["matchedRows"]}:
            fail(case, f"business scope evidence mismatch: {scopes}")
        metrics = normalize_semantic_metric_requests([
            {"title": "空退商品件数", "aggregation": "count", "confidence": 0.9},
            {"title": "空退商品的退款金额求和", "fieldId": "table_31:退商品金额（元）", "aggregation": "sum", "valueFormat": "currency", "confidence": 0.9},
        ], fields_by_id)
        if len(metrics) != expected["metricCount"] or [item["aggregation"] for item in metrics] != ["count", "sum"]:
            fail(case, f"metric request normalization mismatch: {metrics}")
        confirmed = confirmed_business_scope_from_prompt(
            "需求；业务口径确认：状态组合（商品发货状态=未发货 AND 售后状态=同意退款，退款成功）；目标仪表盘：售后状态分析看板",
            list(fields_by_id.values()),
            "table_31",
        )
        if len(confirmed.get("filters") or []) != 2:
            fail(case, f"confirmed scope was not preserved: {confirmed}")
        return
    if kind == "frontend-contract":
        source_file = ROOT / "frontend" / "src" / str(expected.get("file") or "App.tsx")
        source = source_file.read_text(encoding="utf-8")
        if expected["pattern"] not in source:
            fail(case, f"frontend contract pattern missing in {source_file.name}: {expected['pattern']}")
        return
    fail(case, f"unsupported golden case kind: {kind}")


payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
temp_root = ROOT / "tmp"
temp_root.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix="abcd-agent-golden-cases-", dir=temp_root) as temporary:
    database = Path(temporary) / "golden-cases.duckdb"
    load_duckdb(ROOT).connect(str(database)).close()
    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        database,
        WEB_AGENT_SCOPE["user_workspace_key"],
        WEB_AGENT_SCOPE["workspace_key"],
    )
    with workspace_database(
        descriptor,
        purpose="agent-golden-cases-regression",
        project_root=ROOT,
    ) as connection:
        create_golden_fixture(connection)
        for item in payload["cases"]:
            pack_key = str(item.get("domainEnhancementPackKey") or "").strip()
            if pack_key:
                with activate_web_agent_context(pack_key, **WEB_AGENT_SCOPE):
                    run_case(item, connection)
            else:
                run_case(item, connection)

print(
    json.dumps(
        {"ok": True, "caseCount": len(payload["cases"]), "cases": [item["id"] for item in payload["cases"]]},
        ensure_ascii=False,
    )
)

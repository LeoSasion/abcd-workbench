from __future__ import annotations

import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from semantic_query_planner import (  # noqa: E402
    build_semantic_query_plan,
    find_relationship_paths,
    relationship_candidate_evidence,
    resolve_field_bindings,
)
from analysis_matching import coherent_prompt_field_table  # noqa: E402
from analysis_planner import (  # noqa: E402
    apply_semantic_action_gate,
    build_chart_widget_target,
)
import bi_metadata as bi_metadata_module  # noqa: E402
from bi_metadata import infer_field_semantic, infer_table_semantics  # noqa: E402
import semantic_vocabulary as semantic_vocabulary_module  # noqa: E402
from semantic_vocabulary import (  # noqa: E402
    load_semantic_vocabulary,
    relationship_shared_keywords,
)
from runtime_dependencies import load_duckdb  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor  # noqa: E402
from web_agent.context import activate_web_agent_context  # noqa: E402
from workspace_database import workspace_database  # noqa: E402


def require(condition: bool, label: str, detail: object) -> None:
    if not condition:
        raise AssertionError(f"{label}: {detail}")


@contextmanager
def duckdb_fixture(name: str):
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"abcd-{name}-duckdb-", dir=temp_root) as temporary:
        database = Path(temporary) / f"{name}.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "user-a", "sandbox-a")
        with workspace_database(
            descriptor,
            purpose=f"{name}-regression",
            project_root=ROOT,
        ) as connection:
            yield connection


def field(candidate_id: str, table_key: str, table_name: str, name: str, role: str) -> dict:
    return {
        "id": candidate_id,
        "tableKey": table_key,
        "tableName": table_name,
        "field": name,
        "role": role,
        "metrics": [],
        "semanticConfidence": 1,
        "semanticSource": "manual",
    }


def relationship(key: str, left: str, right: str, *, inflation: float = 1, validated: bool = True, join_type: str = "left") -> dict:
    return {
        "relationKey": key,
        "leftTableKey": left,
        "rightTableKey": right,
        "fieldMappings": [{"leftField": "id", "rightField": "id"}],
        "joinType": join_type,
        "enabled": True,
        "validation": {
            "status": "validated" if validated else "draft",
            "metrics": {"rowInflationRate": inflation},
            "issues": [],
        },
    }


checks: list[str] = []
WEB_AGENT_SCOPE = {
    "user_workspace_key": "regression-user",
    "workspace_key": "regression-semantic-query",
}

zero_overlap = relationship_candidate_evidence(169, 0, samples_available=True)
require(zero_overlap["confidence"] <= 0.18 and zero_overlap["evidenceStatus"] == "no-overlap", "zero-overlap-is-not-trusted", zero_overlap)
checks.append("zero-overlap-is-not-trusted")

weak_overlap = relationship_candidate_evidence(169, 0.06, samples_available=True)
require(weak_overlap["confidence"] <= 0.35 and weak_overlap["evidenceStatus"] == "weak-overlap", "weak-overlap-is-capped", weak_overlap)
checks.append("weak-overlap-is-capped")

strong_overlap = relationship_candidate_evidence(130, 0.82, samples_available=True)
require(strong_overlap["confidence"] >= 0.8 and strong_overlap["evidenceStatus"] == "strong", "strong-overlap-remains-visible", strong_overlap)
checks.append("strong-overlap-remains-visible")

ambiguous_pool = [
    field("orders:金额", "orders", "订单", "金额", "measure"),
    field("refunds:金额", "refunds", "退款", "金额", "measure"),
]
ambiguous = resolve_field_bindings(
    "分析金额",
    ambiguous_pool,
    [{"id": "orders:金额", "confidence": 0.91}, {"id": "refunds:金额", "confidence": 0.89}],
)
require(ambiguous["status"] == "needs-clarification" and ambiguous["unresolved"], "same-name-field-needs-clarification", ambiguous)
checks.append("same-name-field-needs-clarification")

preferred_table = resolve_field_bindings(
    "分析金额",
    ambiguous_pool,
    [{"id": "orders:金额", "confidence": 0.80}, {"id": "refunds:金额", "confidence": 0.80}],
    preferred_table_key="orders",
)
require(
    preferred_table["status"] == "resolved" and preferred_table["selected"][0]["tableKey"] == "orders",
    "selected-table-resolves-same-name-field",
    preferred_table,
)
checks.append("selected-table-resolves-same-name-field")

resolved = resolve_field_bindings(
    "分析退款表的金额",
    ambiguous_pool,
    [{"id": "orders:金额", "confidence": 0.80}, {"id": "refunds:金额", "confidence": 0.80}],
)
require(resolved["status"] == "resolved" and resolved["selected"][0]["tableKey"] == "refunds", "explicit-table-resolves-field", resolved)
checks.append("explicit-table-resolves-field")

unit_alias_pool = [
    field("refunds:退商品金额（元）", "refunds", "售后单", "退商品金额（元）", "measure"),
    field("refunds:售后原因", "refunds", "售后单", "售后原因", "dimension"),
]
unit_alias_resolved = resolve_field_bindings(
    "按照售后原因分类汇总售后单退商品金额（元）",
    unit_alias_pool,
    [
        {"id": "refunds:退商品金额（元）", "confidence": 0.95},
        {"id": "refunds:售后原因", "confidence": 0.95},
    ],
)
require(
    unit_alias_resolved["status"] == "resolved"
    and len(unit_alias_resolved["bindings"]) == 2
    and len(unit_alias_resolved["selected"]) == 2,
    "unit-alias-does-not-duplicate-binding",
    unit_alias_resolved,
)
checks.append("unit-alias-does-not-duplicate-binding")

ranking_pool = [
    field("orders:达人ID", "orders", "订单", "达人ID", "dimension"),
    field("orders:商品数量", "orders", "订单", "商品数量", "measure"),
    field("orders:售后状态", "orders", "订单", "售后状态", "status"),
    field("content:达人ID", "content", "视频", "达人ID", "dimension"),
]
ranking_match = coherent_prompt_field_table(
    "按达人ID分组的排行榜，排行榜比较的是退款成功的商品数",
    ranking_pool,
)
require(
    ranking_match.get("tableKey") == "orders"
    and [item.get("field") for item in ranking_match.get("selected", [])] == ["达人ID", "商品数量"],
    "group-and-measure-select-coherent-table",
    ranking_match,
)
checks.append("group-and-measure-select-coherent-table")

confirmed_ranking_match = coherent_prompt_field_table(
    "按达人ID分组做排行榜；业务口径确认：退款成功订单（售后状态=退款成功）；数据口径：订单-达人ID、订单-商品数量",
    ranking_pool,
)
require(
    confirmed_ranking_match.get("tableKey") == "orders"
    and confirmed_ranking_match.get("selected", [])[0].get("field") == "达人ID",
    "confirmed-filter-field-does-not-replace-grouping-dimension",
    confirmed_ranking_match,
)
checks.append("confirmed-filter-field-does-not-replace-grouping-dimension")

ranking_target = build_chart_widget_target(
    "orders",
    ["达人ID", "商品数量", "售后状态"],
    {
        "dimension": "达人ID",
        "dimensions": ["达人ID", "售后状态"],
        "measure": "商品数量",
        "measures": ["商品数量"],
        "referencedFields": ["达人ID", "商品数量", "售后状态"],
        "filters": [{"field": "售后状态", "operator": "equals", "value": "退款成功", "enabled": True}],
    },
    [
        {**ranking_pool[0], "aggregation": "count", "source": "field"},
        {**ranking_pool[1], "aggregation": "sum", "source": "metric", "confidence": 1},
    ],
    {**ranking_pool[0], "aggregation": "count", "source": "field"},
    "bar",
    "按达人ID分组做退款成功商品数排行榜",
)
require(
    ranking_target.get("dimension") == "达人ID"
    and ranking_target.get("measure") == "商品数量"
    and ranking_target.get("aggregation") == "sum"
    and ranking_target.get("filters") == [
        {"field": "售后状态", "operator": "equals", "value": "退款成功", "enabled": True}
    ]
    and ranking_target.get("barOrientation") == "horizontal"
    and ranking_target.get("rankingMode") == "ranked",
    "ranking-chart-keeps-filter-and-ranking-config",
    ranking_target,
)
checks.append("ranking-chart-keeps-filter-and-ranking-config")

safe_relationships = [
    relationship("orders-items", "orders", "items"),
    relationship("items-refunds", "items", "refunds"),
]
safe_paths = find_relationship_paths(safe_relationships, "orders", "refunds")
require(safe_paths and safe_paths[0]["safe"] and len(safe_paths[0]["hops"]) == 2, "validated-two-hop-path", safe_paths)
checks.append("validated-two-hop-path")

unsafe_paths = find_relationship_paths([
    relationship("orders-items", "orders", "items"),
    relationship("items-refunds", "items", "refunds", validated=False),
], "orders", "refunds")
require(unsafe_paths and not unsafe_paths[0]["safe"] and "relationship-not-validated" in unsafe_paths[0]["risks"], "unvalidated-hop-blocked", unsafe_paths)
checks.append("unvalidated-hop-blocked")

for inflation in (1.6, 1.000001):
    fanout_paths = find_relationship_paths([
        relationship("orders-items", "orders", "items", inflation=inflation),
    ], "orders", "items")
    require(fanout_paths and not fanout_paths[0]["safe"] and "row-inflation" in fanout_paths[0]["risks"], "fanout-path-blocked", fanout_paths)
    require(fanout_paths[0]["hops"][0]["risk"]["rowInflationRate"] == inflation, "fanout-rate-precision", fanout_paths)
checks.append("fanout-path-blocked")

for evidence, safe in (
    ({"ok": False}, False),
    ({"preAggregationDifference": -0.02}, False),
    ({"joinedDifference": 0.01}, False),
    ({"duplicateAttributionGroups": 2, "duplicateAttributionTotal": 0}, False),
    ({"joinedDifference": float("nan")}, False),
    ({"preAggregationDifference": 0.000001, "joinedDifference": -0.000001}, True),
):
    edge = relationship("orders-refunds", "orders", "refunds")
    edge["validation"]["metrics"]["refundReconciliation"] = [{"field": "退款", **evidence}]
    path = find_relationship_paths([edge], "orders", "refunds")[0]
    require(path["safe"] is safe and ("metric-reconciliation-failed" in path["risks"]) == (not safe),
            "reconciliation-path-evidence", (evidence, path))
checks.append("reconciliation-path-evidence")

for metric, value, risk in (
    ("passthroughDuplicateMatchedKeyGroups", 1, "passthrough-duplicate-matches"),
    ("matchedLeftRows", 0, "no-matched-rows"),
    ("leftRows", 0, "no-matched-rows"),
    ("rowInflationRate", float("inf"), "invalid-row-inflation"),
):
    edge = relationship("orders-refunds", "orders", "refunds")
    edge["validation"]["metrics"][metric] = value
    path = find_relationship_paths([edge], "orders", "refunds")[0]
    require(not path["safe"] and risk in path["risks"], "unsafe-path-metrics", (metric, path))
    json.dumps(path, allow_nan=False)
checks.append("unsafe-path-metrics")

reverse_paths = find_relationship_paths([
    relationship("orders-refunds", "orders", "refunds", join_type="left"),
], "refunds", "orders")
require(reverse_paths and not reverse_paths[0]["safe"] and "reverse-join-direction" in reverse_paths[0]["risks"], "reverse-left-join-blocked", reverse_paths)
checks.append("reverse-left-join-blocked")

planning_fields = [
    field("orders:渠道", "orders", "订单", "渠道", "dimension"),
    field("refunds:退款金额", "refunds", "退款", "退款金额", "measure"),
]
two_hop_plan = build_semantic_query_plan(
    "按订单渠道分析退款金额",
    planning_fields,
    [{"id": "orders:渠道", "confidence": 0.9}, {"id": "refunds:退款金额", "confidence": 0.9}],
    safe_relationships,
    [],
    selected_table_key="orders",
)
require(
    two_hop_plan["status"] == "needs-executor"
    and not two_hop_plan["autoExecutable"]
    and two_hop_plan["joinPlan"]["maxExecutableHops"] == 1,
    "two-hop-plan-is-planning-only",
    two_hop_plan,
)
checks.append("two-hop-plan-is-planning-only")

one_hop_plan = build_semantic_query_plan(
    "按订单渠道分析退款金额",
    planning_fields,
    [{"id": "orders:渠道", "confidence": 0.9}, {"id": "refunds:退款金额", "confidence": 0.9}],
    [relationship("orders-refunds", "orders", "refunds")],
    [],
    selected_table_key="orders",
)
require(one_hop_plan["status"] == "ready" and one_hop_plan["autoExecutable"], "one-hop-plan-ready", one_hop_plan)
checks.append("one-hop-plan-ready")

missing_plan = build_semantic_query_plan(
    "按订单渠道分析退款金额",
    planning_fields,
    [{"id": "orders:渠道", "confidence": 0.9}, {"id": "refunds:退款金额", "confidence": 0.9}],
    [],
    [{"leftTableKey": "orders", "rightTableKey": "refunds", "confidence": 0.3, "evidenceStatus": "review-required"}],
    selected_table_key="orders",
)
require(missing_plan["status"] == "needs-relationship" and not missing_plan["autoExecutable"], "recommendation-is-not-execution-path", missing_plan)
checks.append("recommendation-is-not-execution-path")

explicit_mapping_plan = build_semantic_query_plan(
    "订单与退款按 id=id 关联",
    planning_fields,
    [],
    [relationship("orders-refunds", "orders", "refunds", validated=False)],
    [],
    selected_table_key="orders",
    explicit_bindings=planning_fields,
)
require(
    explicit_mapping_plan["status"] == "needs-validation"
    and explicit_mapping_plan["fieldResolution"]["status"] == "resolved",
    "explicit-mapping-skips-duplicate-field-question",
    explicit_mapping_plan,
)
checks.append("explicit-mapping-skips-duplicate-field-question")

blocked_plan = {"status": "needs-clarification", "autoExecutable": False}
gated_commands, blocked_commands = apply_semantic_action_gate(
    [
        {"purpose": "插入指标卡", "command": "python bi_cli.py add-widget --type metric", "action": {"kind": "insert-widget"}},
        {"purpose": "保存关系", "command": "python bi_cli.py add-relationship", "action": {"kind": "save-relationship"}},
        {"purpose": "打开看板", "command": "python bi_cli.py list-dashboards", "action": {"kind": "open-dashboard"}},
    ],
    blocked_plan,
)
require(
    len(blocked_commands) == 1
    and blocked_commands[0]["action"]["kind"] == "insert-widget"
    and [item["action"]["kind"] for item in gated_commands] == ["save-relationship", "open-dashboard"],
    "semantic-gate-blocks-only-data-actions",
    {"retained": gated_commands, "blocked": blocked_commands},
)
require(
    blocked_plan["executionGate"]["resumeAfterActionKinds"] == ["save-relationship"],
    "semantic-gate-exposes-resume-action",
    blocked_plan["executionGate"],
)
checks.append("semantic-gate-blocks-only-data-actions")
checks.append("semantic-gate-exposes-resume-action")

with duckdb_fixture("semantic-vocabulary") as connection:
    connection.execute('CREATE TABLE "semantic_demo" ("达人ID" TEXT, "客单价" TEXT, "自定义状态" TEXT)')
    default_talent = infer_field_semantic(connection, "semantic_demo", "达人ID")
    default_price = infer_field_semantic(connection, "semantic_demo", "客单价")
    require("talent" not in default_talent["tags"], "default-profile-excludes-commerce-tags", default_talent)
    require(default_price["role"] == "text", "default-profile-excludes-commerce-measures", default_price)
    require(
        not relationship_shared_keywords(),
        "default-profile-excludes-commerce-relationship-keywords",
        relationship_shared_keywords(),
    )
    require(load_semantic_vocabulary()["activeProfiles"] == [], "default-profile-is-domain-neutral", load_semantic_vocabulary())

    with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE):
        apparel_talent = infer_field_semantic(connection, "semantic_demo", "达人ID")
        apparel_price = infer_field_semantic(connection, "semantic_demo", "客单价")
        require("talent" in apparel_talent["tags"], "apparel-pack-talent-tag", apparel_talent)
        require(apparel_price["role"] == "measure", "apparel-pack-price-measure", apparel_price)
        require(
            "订单" in relationship_shared_keywords(),
            "apparel-pack-relationship-keywords",
            relationship_shared_keywords(),
        )
        require(
            load_semantic_vocabulary()["activeProfiles"] == ["apparel-ecommerce"],
            "apparel-pack-explicitly-active",
            load_semantic_vocabulary(),
        )
checks.append("configurable-semantic-vocabulary-domain-packs")

mutable_copy = load_semantic_vocabulary()
mutable_copy["keywordGroups"]["time"].append("__caller_mutation__")
require(
    "__caller_mutation__" not in load_semantic_vocabulary()["keywordGroups"]["time"],
    "semantic-vocabulary-cache-is-not-mutable-through-public-api",
    load_semantic_vocabulary()["keywordGroups"]["time"],
)
checks.append("semantic-vocabulary-cache-is-not-mutable-through-public-api")

with duckdb_fixture("semantic-cache") as connection:
    connection.execute(
        'CREATE TABLE "semantic_cache_demo" ('
        '"日期" TEXT, "商品" TEXT, "金额" TEXT, "状态" TEXT, "订单编号" TEXT)'
    )
    with patch.object(
        bi_metadata_module,
        "load_semantic_vocabulary",
        wraps=load_semantic_vocabulary,
    ) as metadata_loader_mock:
        semantics = infer_table_semantics(connection, "semantic_cache_demo")
    require(len(semantics) == 5, "semantic-table-inference-covers-all-fields", semantics)
    require(
        metadata_loader_mock.call_count == 1,
        "semantic-table-inference-loads-vocabulary-once",
        metadata_loader_mock.call_count,
    )
checks.append("semantic-table-inference-loads-vocabulary-once")

original_loader = semantic_vocabulary_module.load_web_agent_core_semantic_vocabulary
cache_token = semantic_vocabulary_module._SEMANTIC_VOCABULARY_CACHE.set(None)
semantic_vocabulary_module._load_core_vocabulary_snapshot.cache_clear()
try:
    with (
        patch.object(
            semantic_vocabulary_module,
            "load_web_agent_core_semantic_vocabulary",
            wraps=original_loader,
        ) as loader_mock,
        patch.object(
            semantic_vocabulary_module,
            "_merge_vocabulary_layers",
            wraps=semantic_vocabulary_module._merge_vocabulary_layers,
        ) as merge_mock,
    ):
        for _ in range(12):
            load_semantic_vocabulary()
            relationship_shared_keywords()
    require(loader_mock.call_count == 1, "semantic-vocabulary-core-load-is-cached", loader_mock.call_count)
    require(merge_mock.call_count == 1, "semantic-vocabulary-merge-is-cached", merge_mock.call_count)
finally:
    semantic_vocabulary_module._load_core_vocabulary_snapshot.cache_clear()
    semantic_vocabulary_module._SEMANTIC_VOCABULARY_CACHE.reset(cache_token)
checks.append("semantic-vocabulary-core-load-is-cached")
checks.append("semantic-vocabulary-merge-is-cached")

cache_token = semantic_vocabulary_module._SEMANTIC_VOCABULARY_CACHE.set(None)
try:
    with patch.object(
        semantic_vocabulary_module,
        "_merge_vocabulary_layers",
        wraps=semantic_vocabulary_module._merge_vocabulary_layers,
    ) as merge_mock:
        with activate_web_agent_context(
            "apparel-ecommerce",
            user_workspace_key="regression-user-a",
            workspace_key="regression-semantic-query",
        ):
            workspace_a = load_semantic_vocabulary()
            workspace_a["tagRules"].append({"keyword": "串包", "tag": "invalid"})
            require(
                not any(rule.get("keyword") == "串包" for rule in load_semantic_vocabulary()["tagRules"]),
                "semantic-vocabulary-workspace-a-copy-isolated",
                load_semantic_vocabulary()["tagRules"],
            )
        with activate_web_agent_context(
            "apparel-ecommerce",
            user_workspace_key="regression-user-b",
            workspace_key="regression-semantic-query",
        ):
            require(
                not any(rule.get("keyword") == "串包" for rule in load_semantic_vocabulary()["tagRules"]),
                "semantic-vocabulary-does-not-cross-user-workspaces",
                load_semantic_vocabulary()["tagRules"],
            )
            load_semantic_vocabulary()
    require(merge_mock.call_count == 2, "semantic-vocabulary-cache-is-scope-keyed", merge_mock.call_count)
finally:
    semantic_vocabulary_module._SEMANTIC_VOCABULARY_CACHE.reset(cache_token)
checks.append("semantic-vocabulary-cache-is-scope-keyed")
checks.append("semantic-vocabulary-does-not-cross-user-workspaces")

with tempfile.TemporaryDirectory(prefix="abcd-semantic-vocabulary-") as temp_dir:
    temp_path = Path(temp_dir) / "semantic_vocabulary.json"
    first_payload = original_loader()
    first_payload["base"]["keywordGroups"]["time"].append("__cache_version_one__")
    temp_path.write_text(json.dumps(first_payload, ensure_ascii=False), encoding="utf-8")

    def load_temp_vocabulary() -> dict:
        return json.loads(temp_path.read_text(encoding="utf-8"))

    cache_token = semantic_vocabulary_module._SEMANTIC_VOCABULARY_CACHE.set(None)
    semantic_vocabulary_module._load_core_vocabulary_snapshot.cache_clear()
    try:
        with (
            patch.object(semantic_vocabulary_module, "VOCABULARY_PATH", temp_path),
            patch.object(
                semantic_vocabulary_module,
                "load_web_agent_core_semantic_vocabulary",
                wraps=load_temp_vocabulary,
            ) as temp_loader_mock,
        ):
            first = load_semantic_vocabulary()
            second_payload = original_loader()
            second_payload["base"]["keywordGroups"]["time"].append("__cache_version_two__")
            previous_stat = temp_path.stat()
            temp_path.write_text(json.dumps(second_payload, ensure_ascii=False), encoding="utf-8")
            os.utime(
                temp_path,
                ns=(previous_stat.st_atime_ns, previous_stat.st_mtime_ns + 1_000_000_000),
            )
            second = load_semantic_vocabulary()
        require(
            "__cache_version_one__" in first["keywordGroups"]["time"]
            and "__cache_version_two__" in second["keywordGroups"]["time"]
            and "__cache_version_one__" not in second["keywordGroups"]["time"],
            "semantic-vocabulary-cache-invalidates-on-trusted-resource-change",
            {"first": first["keywordGroups"]["time"], "second": second["keywordGroups"]["time"]},
        )
        require(
            temp_loader_mock.call_count == 2,
            "semantic-vocabulary-resource-change-reloads-once",
            temp_loader_mock.call_count,
        )
    finally:
        semantic_vocabulary_module._load_core_vocabulary_snapshot.cache_clear()
        semantic_vocabulary_module._SEMANTIC_VOCABULARY_CACHE.reset(cache_token)
checks.append("semantic-vocabulary-cache-invalidates-on-trusted-resource-change")

print(json.dumps({"ok": True, "schema": "abcd-semantic-query-planner-regression/v1", "checks": checks}, ensure_ascii=False, indent=2))

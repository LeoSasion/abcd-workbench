import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis_planner import best_prompt_metric_candidate, build_chart_widget_target, build_deterministic_widget_plan


PROMPT = "按照售后原因分类做退款金额合计，做个条形图表"
COLUMNS = ["售后原因", "退商品金额（元）", "退运费金额（元）", "退税费金额（元）", "售后状态"]
FIELD_CANDIDATES = [
    {
        "tableKey": "table_31",
        "field": "售后原因",
        "aggregation": "count",
        "confidence": 0.95,
        "source": "llm-semantic",
    },
    {
        "tableKey": "table_31",
        "field": "退商品金额（元）",
        "metricName": "退商品金额（元）合计",
        "aggregation": "sum",
        "valueFormat": "currency",
        "confidence": 0.9,
        "source": "llm-semantic",
    },
    {
        "tableKey": "table_31",
        "field": "退运费金额（元）",
        "aggregation": "sum",
        "valueFormat": "currency",
        "confidence": 0.6,
        "source": "llm-semantic",
    },
]


def fail(rule: str, detail: object) -> None:
    print(json.dumps({"ok": False, "rule": rule, "detail": detail}, ensure_ascii=True, indent=2))
    sys.exit(1)


def main() -> None:
    metric = best_prompt_metric_candidate(FIELD_CANDIDATES, "table_31", COLUMNS, PROMPT, ["售后原因"])
    if metric.get("field") != "退商品金额（元）":
        fail("web-agent-chart-semantic-metric-mismatch", metric)

    target = build_chart_widget_target(
        "table_31",
        COLUMNS,
        {
            "dimension": "售后原因",
            "measure": "退商品金额（元）",
            "dimensions": ["售后原因", "售后状态"],
            "referencedFields": ["售后原因", "退商品金额（元）"],
        },
        FIELD_CANDIDATES,
        FIELD_CANDIDATES[0],
        "bar",
        PROMPT,
    )
    expected = {
        "title": "售后原因退款金额合计",
        "dimension": "售后原因",
        "measure": "退商品金额（元）",
        "aggregation": "sum",
        "valueFormat": "currency",
        "barOrientation": "horizontal",
    }
    for key, value in expected.items():
        if target.get(key) != value:
            fail("web-agent-chart-metric-action-mismatch", {"expected": expected, "actual": target})

    count_target = build_chart_widget_target(
        "table_31",
        COLUMNS,
        {
            "dimension": "售后状态",
            "measure": "",
            "dimensions": ["售后状态"],
            "referencedFields": ["售后状态"],
        },
        [{
            "tableKey": "table_31",
            "field": "售后状态",
            "aggregation": "count",
            "confidence": 0.95,
            "source": "llm-semantic",
        }],
        {
            "tableKey": "table_31",
            "field": "售后状态",
            "aggregation": "count",
            "confidence": 0.95,
            "source": "llm-semantic",
        },
        "pie",
        "帮我把售后状态的分布比例做个饼状图",
    )
    if count_target.get("aggregation") != "count" or count_target.get("measure"):
        fail("web-agent-chart-count-fallback-regression", count_target)

    deterministic_plan = build_deterministic_widget_plan([
        {
            "action": {
                "kind": "open-dashboard",
                "dashboardKey": "default",
                "duplicateCount": 1,
                "duplicateAction": {
                    "kind": "insert-widget",
                    **target,
                },
            },
        },
    ])
    if deterministic_plan.get("summary") != "看板中已有 1 个相同口径组件，本次不重复创建":
        fail("web-agent-chart-deterministic-plan-summary", deterministic_plan)
    if deterministic_plan.get("suggestedCharts") != [{
        "title": "售后原因退款金额合计",
        "why": "按售后原因分组统计退商品金额（元）合计",
    }]:
        fail("web-agent-chart-deterministic-plan-chart", deterministic_plan)
    risk_text = " ".join(deterministic_plan.get("risks") or [])
    if "仍要再建一个" not in risk_text or "无法直接" in risk_text:
        fail("web-agent-chart-deterministic-plan-risk", deterministic_plan)
    formula_plan = build_deterministic_widget_plan([{"action": {
        "kind": "insert-widget", "title": "条件金额", "widgetType": "metric",
        "metricFormulaText": "SUM(IF([退款金额比例]<0.2,[退商品金额（元）],0))", "valueFormat": "currency",
    }}])
    if formula_plan.get("suggestedCharts", [{}])[0].get("why") != "条件金额合计":
        fail("web-agent-conditional-amount-plan-description", formula_plan)

    print(json.dumps({"ok": True, "checked": "WebAgent dimension plus metric chart actions", "target": target}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()

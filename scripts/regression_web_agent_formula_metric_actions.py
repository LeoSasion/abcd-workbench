import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis_matching import explicit_dashboard_reference_terms
from analysis_planner import build_conditional_metric_widget_targets, extract_ratio_formula_condition
from formula_engine import parse_and_validate_formula
from table_query_tools import numeric_filter_parameter


PROMPT = "帮我把 【应付金额（元）/退商品金额（元）=2】符合这个条件的记录做个统计，我需要记录条数，推商品金额的求和 这两个指标卡"
COLUMNS = ["售后单号", "应付金额（元）", "退商品金额（元）", "售后状态"]
EXPECTED_COUNT_FORMULA = "SUM(IF([退商品金额（元）]>0,IF(ROUND(SAFE_DIVIDE([应付金额（元）],[退商品金额（元）]),1)=2,1,0),0))"
EXPECTED_SUM_FORMULA = "SUM(IF([退商品金额（元）]>0,IF(ROUND(SAFE_DIVIDE([应付金额（元）],[退商品金额（元）]),1)=2,[退商品金额（元）],0),0))"
DIRECT_PROMPT = "在第三个仪表盘新增2个指标卡：售后单.退款金额比例<20% 的计数 以及 售后单.退款金额比例<20% 条目的退商品金额 的求和"
DIRECT_COLUMNS = [*COLUMNS, "退款金额比例", "退运费金额（元）"]
PERCENT_RATIO_PROMPT = "帮我把 【退商品金额（元）/应付金额（元）<20%】符合这个条件的记录做个统计，我需要记录条数"
EXPECTED_PERCENT_RATIO_COUNT_FORMULA = "SUM(IF([退商品金额（元）]>0,IF(SAFE_DIVIDE([退商品金额（元）],[应付金额（元）])<0.2,1,0),0))"


def fail(rule: str, detail: str) -> None:
    print(json.dumps({"ok": False, "rule": rule, "detail": detail}, ensure_ascii=True, indent=2))
    sys.exit(1)


def main() -> None:
    if explicit_dashboard_reference_terms("在第三个仪表盘新增指标卡") != ["看板3"]:
        fail("web-agent-chinese-dashboard-ordinal-mismatch", str(explicit_dashboard_reference_terms("在第三个仪表盘新增指标卡")))
    if numeric_filter_parameter("0.2") != 0.2:
        fail("numeric-filter-parameter-mismatch", repr(numeric_filter_parameter("0.2")))

    condition = extract_ratio_formula_condition(COLUMNS, PROMPT)
    if condition.get("label") != "应付金额（元）/退商品金额（元）=2":
        fail("web-agent-ratio-condition-mismatch", f"Unexpected condition: {condition}")

    targets = build_conditional_metric_widget_targets({"columns": COLUMNS}, PROMPT)
    if len(targets) != 2:
        fail("web-agent-conditional-metric-target-count", f"Expected 2 targets, got {len(targets)}: {targets}")

    by_title = {target.get("title"): target for target in targets}
    count_target = by_title.get("符合条件记录数")
    sum_target = by_title.get("退商品金额合计")
    if not count_target:
        fail("web-agent-count-metric-target-missing", f"Targets: {targets}")
    if not sum_target:
        fail("web-agent-sum-metric-target-missing", f"Targets: {targets}")

    if count_target.get("metricFormulaText") != EXPECTED_COUNT_FORMULA:
        fail("web-agent-count-formula-mismatch", str(count_target))
    if count_target.get("valueFormat") != "plain" or count_target.get("decimalPlaces") != 0:
        fail("web-agent-count-format-mismatch", str(count_target))

    if sum_target.get("metricFormulaText") != EXPECTED_SUM_FORMULA:
        fail("web-agent-sum-formula-mismatch", str(sum_target))
    if sum_target.get("valueFormat") != "currency" or sum_target.get("decimalPlaces") != 2:
        fail("web-agent-sum-format-mismatch", str(sum_target))

    available_fields = set(COLUMNS)
    for target in targets:
        parse_and_validate_formula(str(target["metricFormulaText"]), mode="aggregate", available_fields=available_fields)

    direct_targets = build_conditional_metric_widget_targets({"columns": DIRECT_COLUMNS}, DIRECT_PROMPT)
    if [target.get("metricFormulaText") for target in direct_targets] != [
        "SUM(IF([退商品金额（元）]>0,IF([退款金额比例]<0.2,1,0),0))",
        "SUM(IF([退商品金额（元）]>0,IF([退款金额比例]<0.2,[退商品金额（元）],0),0))",
    ]:
        fail("web-agent-direct-percent-condition-mismatch", str(direct_targets))
    if [target.get("title") for target in direct_targets] != [
        "退款金额比例低于20%记录数",
        "退款金额比例低于20%退商品金额合计",
    ]:
        fail("web-agent-direct-percent-title-mismatch", str(direct_targets))

    percent_condition = extract_ratio_formula_condition(COLUMNS, PERCENT_RATIO_PROMPT)
    if percent_condition.get("value") != "0.2" or percent_condition.get("condition") != "SAFE_DIVIDE([退商品金额（元）],[应付金额（元）])<0.2":
        fail("web-agent-percent-threshold-normalization-mismatch", str(percent_condition))
    if percent_condition.get("label") != "退商品金额（元）/应付金额（元）<20%":
        fail("web-agent-percent-threshold-label-mismatch", str(percent_condition))
    percent_targets = build_conditional_metric_widget_targets({"columns": COLUMNS}, PERCENT_RATIO_PROMPT)
    if len(percent_targets) != 1 or percent_targets[0].get("metricFormulaText") != EXPECTED_PERCENT_RATIO_COUNT_FORMULA:
        fail("web-agent-percent-threshold-formula-mismatch", str(percent_targets))
    parse_and_validate_formula(EXPECTED_PERCENT_RATIO_COUNT_FORMULA, mode="aggregate", available_fields=set(COLUMNS))

    print(
        json.dumps(
            {
                "ok": True,
                "checked": "WebAgent conditional formula metric actions",
                "targetTitles": [target["title"] for target in targets],
            },
            ensure_ascii=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

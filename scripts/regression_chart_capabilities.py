from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chart_capabilities import (  # noqa: E402
    chart_capability,
    load_chart_capabilities,
    recommend_charts,
    validate_chart_request,
)


registry = load_chart_capabilities()
expected_types = {
    "metric", "bar", "line", "pie", "table", "pivot", "text", "slicer",
    "stacked-bar", "scatter", "heatmap", "waterfall", "treemap", "histogram",
}
actual_types = {item["type"] for item in registry["capabilities"]}
assert actual_types == expected_types
assert all(item["fallbackType"] in actual_types for item in registry["capabilities"])

pie = validate_chart_request("pie", dimension_count=1, measure_count=1, category_count=20, registry=registry)
assert pie["ok"] is False and pie["fallbackType"] == "bar"
assert any(item["code"] == "category-limit" for item in pie["issues"])

trend = recommend_charts(
    intent="trend",
    dimension_count=1,
    measure_count=1,
    category_count=12,
    registry=registry,
)
assert trend["recommendations"][0]["chartType"] == "line"

composition = recommend_charts(
    intent="composition",
    dimension_count=1,
    measure_count=1,
    category_count=20,
    preferred_type="pie",
    registry=registry,
)
assert composition["preferredTypeRejection"]["chartType"] == "pie"
assert composition["preferredTypeRejection"]["fallbackType"] == "bar"

assert validate_chart_request("scatter", dimension_count=1, measure_count=2, category_count=100, registry=registry)["ok"]
assert validate_chart_request("heatmap", dimension_count=2, measure_count=1, category_count=300, registry=registry)["ok"]
assert chart_capability("histogram", registry)["constraints"]["maxBins"] == 50
assert chart_capability("pivot", registry)["constraints"]["savedViewOnly"] is True
assert any(item["chartType"] == "pivot" and "已保存" in item["reasons"][0] for item in trend["rejected"])

print("chart capabilities regression: ok")

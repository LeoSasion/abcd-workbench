import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis_matching import (
    compact_lookup_text,
    explicit_dashboard_reference_terms,
    requested_chart_widget_type,
)
from analysis_planner import (
    build_chart_widget_target,
    has_explicit_local_asset_match,
)
from storage_engine import WorkspaceStorageDescriptor, load_duckdb
from workspace_database import connect_workspace_database


def temporary_duckdb_connection():
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(prefix="abcd-chart-capabilities-", dir=temp_root)
    database = Path(temporary.name) / "chart-capabilities.duckdb"
    load_duckdb(ROOT).connect(str(database)).close()
    connection = connect_workspace_database(
        WorkspaceStorageDescriptor("duckdb", database, "regression-user", "chart-capabilities"),
        purpose="web-agent-chart-capability-regression",
        project_root=ROOT,
    )
    return temporary, connection


assert requested_chart_widget_type("做一个堆叠柱状图") == "stacked-bar"
assert requested_chart_widget_type("查看两个指标的散点图") == "scatter"
assert requested_chart_widget_type("做区域热力图") == "heatmap"
assert requested_chart_widget_type("用瀑布图解释增减贡献") == "waterfall"
assert requested_chart_widget_type("做矩形树图") == "treemap"
assert requested_chart_widget_type("查看金额直方图") == "histogram"
assert compact_lookup_text("xlsx_cost-monitor_20260609") == "xlsxcostmonitor20260609"
assert "xlsxcostmonitor20260609" in explicit_dashboard_reference_terms(
    "帮我在 xlsx_cost_monitor_20260609 仪表盘新增指标卡"
)
assert "售后状态分析" in explicit_dashboard_reference_terms(
    "在售后状态分析看板新增两个指标卡"
)
assert has_explicit_local_asset_match(
    {"selectionConfidence": "explicit"},
    {"referencedFields": ["动账净额"]},
)
assert not has_explicit_local_asset_match(
    {"selectionConfidence": "semantic-field"},
    {"referencedFields": ["动账净额"]},
)

temporary, connection = temporary_duckdb_connection()
connection.execute(
    '''
    CREATE TABLE "table_chart_agent" (
        "品类" TEXT,
        "区域" TEXT,
        "销售额" REAL,
        "成本" REAL,
        "变化额" REAL
    )
    '''
)
connection.executemany(
    'INSERT INTO "table_chart_agent" VALUES (?, ?, ?, ?, ?)',
    [
        (f"品类{index:02d}", "东区" if index % 2 else "西区", index * 10.0, index * 6.0, (-1 if index % 3 == 0 else 1) * index)
        for index in range(1, 13)
    ],
)

columns = ["品类", "区域", "销售额", "成本", "变化额"]
field_context = {
    "columns": columns,
    "referencedFields": ["品类", "区域", "销售额", "成本"],
    "dimension": "品类",
    "measure": "销售额",
    "dimensions": ["品类", "区域"],
    "measures": ["销售额", "成本", "变化额"],
}
field_candidates = [
    {"tableKey": "table_chart_agent", "field": "品类", "aggregation": "count", "source": "field", "score": 100},
    {"tableKey": "table_chart_agent", "field": "区域", "aggregation": "count", "source": "field", "score": 95},
    {"tableKey": "table_chart_agent", "field": "销售额", "aggregation": "sum", "source": "field", "score": 98, "valueFormat": "currency"},
    {"tableKey": "table_chart_agent", "field": "成本", "aggregation": "sum", "source": "field", "score": 97, "valueFormat": "currency"},
    {"tableKey": "table_chart_agent", "field": "变化额", "aggregation": "sum", "source": "field", "score": 96, "valueFormat": "plain"},
]
selected_dimension = field_candidates[0]
single_measure_context = {
    **field_context,
    "referencedFields": ["品类", "区域", "销售额"],
}

pie = build_chart_widget_target(
    "table_chart_agent", columns, single_measure_context, field_candidates, selected_dimension,
    "pie", "按品类统计销售额占比饼图", connection=connection,
)
assert pie["widgetType"] == "bar"
assert pie["capabilityFallback"]["from"] == "pie"
assert pie["capabilityFallback"]["to"] == "bar"
assert any("分类数 12" in reason for reason in pie["capabilityFallback"]["reasons"])

stacked = build_chart_widget_target(
    "table_chart_agent", columns, single_measure_context, field_candidates, selected_dimension,
    "stacked-bar", "按品类和区域统计销售额堆叠图", connection=connection,
)
assert stacked["widgetType"] == "stacked-bar"
assert stacked["dimension"] == "品类"
assert stacked["secondaryDimension"] == "区域"
assert stacked["measure"] == "销售额"

heatmap = build_chart_widget_target(
    "table_chart_agent", columns, single_measure_context, field_candidates, selected_dimension,
    "heatmap", "按品类和区域统计销售额热力图", connection=connection,
)
assert heatmap["widgetType"] == "heatmap"
assert heatmap["secondaryDimension"] == "区域"

scatter = build_chart_widget_target(
    "table_chart_agent", columns, field_context, field_candidates, selected_dimension,
    "scatter", "按品类查看销售额和成本的散点图", connection=connection,
)
assert scatter["widgetType"] == "scatter"
assert scatter["measure"] == "销售额"
assert scatter["secondaryMeasure"] == "成本"

histogram = build_chart_widget_target(
    "table_chart_agent", columns, single_measure_context, field_candidates, selected_dimension,
    "histogram", "查看销售额的直方图", connection=connection,
)
assert histogram["widgetType"] == "histogram"
assert histogram["measure"] == "销售额"
assert histogram["histogramBins"] == 12
assert "dimension" not in histogram

negative_treemap_context = {
    **field_context,
    "referencedFields": ["品类", "变化额"],
    "dimension": "品类",
    "measure": "变化额",
}
treemap_fallback = build_chart_widget_target(
    "table_chart_agent", columns, negative_treemap_context, field_candidates, selected_dimension,
    "treemap", "按品类统计变化额的矩形树图", connection=connection,
)
assert treemap_fallback["widgetType"] == "bar"
assert treemap_fallback["capabilityFallback"]["from"] == "treemap"
assert treemap_fallback["capabilityFallback"]["to"] == "bar"
assert treemap_fallback["barOrientation"] == "vertical"

connection.close()
temporary.cleanup()
print("WebAgent chart capability actions regression: ok")

import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import calculated_fields
from bi_metadata import add_metric_definition
from query_observability import build_query_shape
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from table_query_tools import build_table_query
from workspace_database import workspace_database


resources = ExitStack()
temporary = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="abcd-chart-query-shapes-")))
database = temporary / "workspace.duckdb"
load_duckdb(ROOT).connect(str(database)).close()
connection = resources.enter_context(workspace_database(
    WorkspaceStorageDescriptor("duckdb", database, "regression-user", "regression-workspace"),
    read_only=False,
    purpose="regression-chart-query-shapes",
    project_root=ROOT,
))
connection.execute(
    '''
    CREATE TABLE "table_chart" (
        "分类" TEXT,
        "区域" TEXT,
        "销售额" REAL,
        "成本" REAL,
        "变化额" REAL,
        "发生时间" TEXT
    )
    '''
)
connection.executemany(
    'INSERT INTO "table_chart" VALUES (?, ?, ?, ?, ?, ?)',
    [
        ("A", "东区", 10.0, 4.0, 6.0, "2026-05-01 08:30:00"),
        ("A", "西区", 20.0, 8.0, 12.0, "2026-05-31 23:59:59"),
        ("B", "东区", 30.0, 18.0, -3.0, "2026-06-01 00:00:00"),
        ("B", "西区", 40.0, 22.0, 5.0, "2026-04-30 23:59:59"),
        ("C", "东区", 50.0, 31.0, -7.0, "2026-05-15 12:00:00"),
        ("C", "西区", 60.0, 37.0, 9.0, "2026-06-30 18:00:00"),
        ("空值", "东区", None, None, 0.0, "2026-05-20 09:00:00"),
    ],
)

matrix = build_table_query(
    connection,
    "table_chart",
    {
        "mode": "aggregate",
        "groupFields": ["分类", "区域"],
        "measures": [
            {"field": "销售额", "aggregation": "sum", "alias": "销售额合计"},
            {"field": "成本", "aggregation": "avg", "alias": "平均成本"},
        ],
        "sort": [{"field": "销售额合计", "direction": "desc"}],
        "limit": 100,
    },
)
assert matrix["mode"] == "aggregate"
assert [item["outputName"] for item in matrix["groups"]] == ["分类", "区域"]
assert matrix["metricNames"] == ["销售额合计", "平均成本"]
assert len(matrix["rows"]) == 7
assert sum(float(row["销售额合计"] or 0) for row in matrix["rows"]) == 210.0
assert all(set(row) == {"分类", "区域", "销售额合计", "平均成本"} for row in matrix["rows"])

# Two roots reuse a persisted dependency and each is referenced twice by one metric.
for name, formula in (("衍生底值", "[销售额]*2"), ("衍生一", "[衍生底值]+1"), ("衍生二", "[衍生底值]+2")):
    calculated_fields.upsert_expression_calculated_field(connection, "table_chart", name=name, formula_text=formula)
derived_metric = {
    "mode": "aggregate",
    "metricFormulaText": "SUM([衍生一])+SUM([衍生二])+SUM([衍生一])+SUM([衍生二])",
    "metricFormulaName": "共享依赖",
}
with patch.object(calculated_fields, "table_columns", wraps=calculated_fields.table_columns) as read_columns:
    assert connection.in_transaction
    derived_result = build_table_query(connection, "table_chart", derived_metric)
assert derived_result["rows"] == [{"共享依赖": 1716.0}]
table_column_reads = [call for call in read_columns.call_args_list if call.args[1] == "table_chart"]
assert len(table_column_reads) <= 2, len(table_column_reads)


pivot_row_totals = build_table_query(
    connection,
    "table_chart",
    {
        "mode": "aggregate",
        "groupFields": [{"field": "分类", "alias": "__pivot_row_0"}],
        "measures": [
            {"field": "销售额", "aggregation": "sum", "alias": "__pivot_value_0"},
            {"field": "成本", "aggregation": "avg", "alias": "__pivot_value_1"},
        ],
        "sort": [{"field": "__pivot_value_0", "direction": "desc"}],
        "limit": 1000,
    },
)
pivot_column_totals = build_table_query(
    connection,
    "table_chart",
    {
        "mode": "aggregate",
        "groupFields": [{"field": "区域", "alias": "__pivot_column_0"}],
        "measures": [
            {"field": "销售额", "aggregation": "sum", "alias": "__pivot_value_0"},
            {"field": "成本", "aggregation": "avg", "alias": "__pivot_value_1"},
        ],
        "limit": 1000,
    },
)
pivot_grand_total = build_table_query(
    connection,
    "table_chart",
    {
        "mode": "aggregate",
        "groupFields": [],
        "measures": [
            {"field": "销售额", "aggregation": "sum", "alias": "__pivot_value_0"},
            {"field": "成本", "aggregation": "avg", "alias": "__pivot_value_1"},
        ],
        "limit": 1,
    },
)
category_a_total = next(row for row in pivot_row_totals["rows"] if row["__pivot_row_0"] == "A")
east_total = next(row for row in pivot_column_totals["rows"] if row["__pivot_column_0"] == "东区")
assert category_a_total["__pivot_value_0"] == 30.0
assert category_a_total["__pivot_value_1"] == 6.0
assert east_total["__pivot_value_0"] == 90.0
assert pivot_grand_total["rows"][0]["__pivot_value_0"] == 210.0
assert pivot_grand_total["rows"][0]["__pivot_value_1"] == 20.0

may_drilldown = build_table_query(
    connection,
    "table_chart",
    {
        "mode": "detail",
        "columns": ["分类", "区域", "发生时间"],
        "filters": [
            {"field": "发生时间", "operator": "gte", "value": "2026-05-01", "enabled": True},
            {"field": "发生时间", "operator": "lt", "value": "2026-06-01", "enabled": True},
            {"field": "区域", "operator": "equals", "value": "东区", "enabled": True},
        ],
        "limit": 50,
    },
)
assert may_drilldown["filteredRows"] == 3
assert {row["分类"] for row in may_drilldown["rows"]} == {"A", "C", "空值"}
assert all(str(row["发生时间"]).startswith("2026-05-") for row in may_drilldown["rows"])

scatter = build_table_query(
    connection,
    "table_chart",
    {
        "mode": "aggregate",
        "groupFields": ["分类"],
        "measures": [
            {"field": "销售额", "aggregation": "sum", "alias": "X"},
            {"field": "成本", "aggregation": "sum", "alias": "Y"},
        ],
        "limit": 1000,
    },
)
assert scatter["metricNames"] == ["X", "Y"]
assert len(scatter["rows"]) == 4
assert next(row for row in scatter["rows"] if row["分类"] == "A") == {"分类": "A", "X": 30.0, "Y": 12.0}
assert scatter["limit"] <= 1000

histogram = build_table_query(
    connection,
    "table_chart",
    {
        "mode": "aggregate",
        "histogram": {"field": "销售额", "bins": 4},
        "measure": "成本",
        "filters": [{"field": "区域", "operator": "equals", "value": "东区", "enabled": True}],
    },
)
assert histogram["histogram"]["field"] == "销售额"
assert histogram["histogram"]["bins"] == 4
assert histogram["histogram"]["minimum"] == 10.0
assert histogram["histogram"]["maximum"] == 50.0
assert histogram["filteredRows"] == 3
assert len(histogram["rows"]) == 4
assert sum(int(row["记录数"]) for row in histogram["rows"]) == 3
assert all(set(row) == {"区间", "区间起点", "区间终点", "记录数"} for row in histogram["rows"])

assert build_table_query(connection, "table_chart", {
    "mode": "aggregate",
    "histogram": {"bins": 4},
    "measure": "销售额",
    "filters": [{"field": "区域", "operator": "equals", "value": "东区", "enabled": True}],
}) == histogram

saved_metric = add_metric_definition(
    connection, name="保存的销售额", table_key="table_chart", field="销售额", aggregation="sum",
)
for request, expected in (
    ({"metricKey": saved_metric["metricKey"]}, 210.0),
    ({"metricFormulaText": "SUM([销售额]) * 2", "metricFormulaName": "自定义双倍"}, 420.0),
):
    query = {"mode": "aggregate", "measure": "无关字段", **request}
    computed = build_table_query(connection, "table_chart", query)
    assert computed["rows"] == [{computed["metricName"]: expected}]
    assert build_query_shape(query)["measureCount"] == 1

try:
    build_table_query(
        connection,
        "table_chart",
        {
            "mode": "aggregate",
            "measures": [
                {"field": "销售额", "aggregation": "sum"},
                {"field": "成本", "aggregation": "sum"},
                {"field": "变化额", "aggregation": "sum"},
                {"field": "销售额", "aggregation": "avg"},
            ],
        },
    )
except ValueError as error:
    assert "2 至 3" in str(error)
else:
    raise AssertionError("多指标查询必须拒绝超过 3 个指标")

for extra in ({"measure": "销售额", "aggregation": "sum"}, {"measures": [
    {"field": "销售额", "aggregation": "sum", "alias": "sum_销售额"},
    {"field": "成本", "aggregation": "avg", "alias": "avg_成本"},
]}):
    for grouped in (False, True):
        request = {"mode": "aggregate", **extra, "filters": [{"field": "分类", "operator": "equals", "value": "不存在"}]}
        if grouped:
            request["groupFields"] = ["分类"]
        result = build_table_query(connection, "table_chart", request)
        assert result["totalRows"] == 7 and result["filteredRows"] == 0
        assert result["rows"] == ([] if grouped else [dict.fromkeys(result.get("metricNames", [result["metricName"]]), "")])
    for limit in (None, 20000):
        result = build_table_query(connection, "table_chart", {"mode": "aggregate", **extra, "limit": limit})
        assert result["limit"] == ((200 if limit is None else 1000) if "measures" in extra else (100 if limit is None else 10000))
    try:
        build_table_query(connection, "table_chart", {"mode": "aggregate", **extra, "sort": [{"field": "invalid", "direction": "asc"}]})
    except ValueError as error:
        expected = "多指标排序字段只能是分组字段或指标名" if "measures" in extra else "聚合排序字段只能是分组字段或指标名：invalid"
        assert str(error) == expected
    else:
        raise AssertionError("invalid aggregate sort must be rejected")

resources.close()
print("chart query shapes regression: ok")

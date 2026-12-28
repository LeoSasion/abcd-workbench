import json
import sys
import tempfile
from contextlib import ExitStack
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import calculated_fields
from bi_metadata import add_metric_definition, upsert_metric_formula_definition
from calculated_fields import upsert_expression_calculated_field
from query_observability import build_query_shape
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from table_query_tools import build_table_query, reconcile_analysis_widget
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

connection.execute('CREATE TABLE periods ("月份" TEXT, "账期" TEXT, "销售额" REAL)')
connection.executemany('INSERT INTO periods VALUES (?, ?, ?)', [
    (value, value, index) for index, value in enumerate([
        "2026-05", "2026/05", "2026-05-01", "2026/05/31 23:59:59.999999",
        "2026-06-01", "2026-05-32", "2026-13", "", None, "\t\n",
    ])
])
upsert_expression_calculated_field(connection, "periods", name="period_text", value_type="text", formula_text="[账期]")
for field in ("月份", "账期", "period_text"):
    grouped = build_table_query(connection, "periods", {
        "mode": "aggregate", "aggregation": "count",
        "groupFields": [{"field": field, "timeGrain": "month", "alias": "period"}],
    })
    may = next(row for row in grouped["rows"] if row["period"] == "2026-05")
    assert may["记录数"] == 4, grouped
    assert [row["记录数"] for row in grouped["rows"] if row["period"] == ""] == [3], grouped
    for filters in [
        [{"field": field, "operator": "between", "value": '["2026-05-01","2026-05-31"]'}],
        [{"field": field, "operator": "gte", "value": "2026-05-01"},
         {"field": field, "operator": "lt", "value": "2026-06-01"}],
    ]:
        detail = build_table_query(connection, "periods", {"mode": "detail", "filters": filters})
        assert {row["销售额"] for row in detail["rows"]} == {0, 1, 2, 3}, detail
        count = build_table_query(connection, "periods", {
            "mode": "aggregate", "aggregation": "count", "filters": filters,
        })
        assert count["filteredRows"] == detail["filteredRows"] == may["记录数"]
numeric = build_table_query(connection, "periods", {
    "mode": "detail", "filters": [{"field": "销售额", "operator": "between", "value": ["0", "2"]}],
})
assert numeric["filteredRows"] == 3

connection.execute("CREATE TABLE years AS SELECT * FROM (VALUES ('2025'), ('2025'), ('2026')) t(y)")
upsert_expression_calculated_field(connection, "years", name="year_numeric", value_type="number", formula_text="[y]")
by_year = build_table_query(connection, "years", {
    "mode": "aggregate", "aggregation": "count",
    "groupFields": [{"field": "year_numeric", "timeGrain": "year", "alias": "period"}],
})
year_rows = build_table_query(connection, "years", {"mode": "detail", "filters": [
    {"field": "year_numeric", "operator": "between", "value": ["2025-01-01", "2025-12-31"]},
]})
assert by_year["rows"][0] == {"period": "2025", "记录数": 2}
assert year_rows["filteredRows"] == 2

connection.execute("""CREATE TABLE mixed_periods AS SELECT * FROM (VALUES
    ('2025'), ('2025-Q1'), ('2025-03-01'), ('2025-03-02'), ('2025-Q5'), ('2026-Q1')
) AS t(period)""")
for grain, label, start, last, stop, expected in [
    ("quarter", "2025-Q1", "2025-01-01", "2025-03-31", "2025-04-01", 3),
    ("year", "2025", "2025-01-01", "2025-12-31", "2026-01-01", 4),
    ("day", "2025-03-01", "2025-03-01", "2025-03-01", "2025-03-02", 1),
]:
    result = build_table_query(connection, "mixed_periods", {
        "mode": "aggregate", "aggregation": "count", "groupFields": [{"field": "period", "timeGrain": grain, "alias": "period"}],
    })
    assert [r["记录数"] for r in result["rows"] if r["period"] == label] == [expected], result
    for filters in [
        [{"field": "period", "operator": "between", "value": [start, last]}],
        [{"field": "period", "operator": "gte", "value": start}, {"field": "period", "operator": "lt", "value": stop}],
    ]:
        rows = build_table_query(connection, "mixed_periods", {"mode": "detail", "filters": filters})
        assert rows["filteredRows"] == expected, (grain, rows)
for last in ("2025-01-01", "2025-01-31"):
    rows = build_table_query(connection, "mixed_periods", {"mode": "detail", "filters": [
        {"field": "period", "operator": "between", "value": ["2025-01-01", last]}]})
    assert not rows["filteredRows"], "a whole quarter or year cannot be assigned to January"

connection.execute("""CREATE TABLE calendar_days AS
    SELECT DATE '2026-03-31' AS booked, TIMESTAMP '2026-03-31 23:59:59.999999' AS paid
    UNION ALL SELECT DATE '2026-04-01', TIMESTAMP '2026-04-01 00:00:00'""")
for field in ("booked", "paid"):
    for grain, expected in [("day", "2026-03-31"), ("quarter", "2026-Q1"), ("year", "2026")]:
        dates = build_table_query(connection, "calendar_days", {
            "mode": "aggregate", "aggregation": "count",
            "groupFields": [{"field": field, "timeGrain": grain, "alias": "period"}],
            "filters": [{"field": field, "operator": "between", "value": ["2026-03-01", "2026-03-31"]}],
        })
        assert dates["rows"] == [{"period": expected, "记录数": 1}], (field, dates)

typed = build_table_query(connection, "calendar_days", {
    "mode": "aggregate", "aggregation": "count", "groupFields": ["booked", "paid"],
})
assert typed["rows"][0]["booked"] == date(2026, 3, 31)
assert typed["rows"][0]["paid"] == datetime(2026, 3, 31, 23, 59, 59, 999999)

connection.execute("""CREATE TABLE categories AS SELECT * FROM (VALUES
    (NULL, 'a', 2), ('', 'b', 6), ('   ', 'a', 10), (' A ', 'c', 4), ('A', 'c', 3),
    (chr(9), 'a', 5), (chr(10), 'b', 7), (chr(9) || 'A' || chr(10), 'b', 8)
) t(category, sku, amount)""")
categories = build_table_query(connection, "categories", {
    "mode": "aggregate", "groupFields": [{"field": "category", "alias": "__pivot_row_0"}],
    "measures": [
        {"field": "amount", "aggregation": "avg", "alias": "average"},
        {"field": "sku", "aggregation": "count-distinct", "alias": "unique_skus"},
        {"aggregation": "count", "alias": "records"},
    ],
})
assert sorted(row["__pivot_row_0"] for row in categories["rows"]) == ["", "\tA\n", " A ", "A"], categories
blank = next(row for row in categories["rows"] if row["__pivot_row_0"] == "")
assert blank == {"__pivot_row_0": "", "average": 6, "unique_skus": 2, "records": 5}
blank_details = build_table_query(connection, "categories", {
    "mode": "detail", "filters": [{"field": "category", "operator": "empty"}],
})
assert blank_details["filteredRows"] == blank["records"]
assert {row["amount"] for row in blank_details["rows"]} == {2, 5, 6, 7, 10}
filled_details = build_table_query(connection, "categories", {
    "mode": "detail", "filters": [{"field": "category", "operator": "notEmpty"}],
})
assert filled_details["filteredRows"] + blank_details["filteredRows"] == categories["totalRows"]
assert {row["category"] for row in filled_details["rows"]} == {"A", " A ", "\tA\n"}
amounts = build_table_query(connection, "categories", {
    "mode": "aggregate", "aggregation": "count", "groupFields": ["amount"],
})
assert [row["amount"] for row in amounts["rows"]] == [2, 3, 4, 5, 6, 7, 8, 10]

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
# DuckDB rounds rather than truncates a DOUBLE cast to INTEGER. Values near a
# bin's upper edge must stay in that bin, including those just below the max.
connection.execute('CREATE TABLE histogram_input AS SELECT i AS amount FROM range(-10, 10) t(i)')
even = build_table_query(connection, "histogram_input", {
    "mode": "aggregate", "histogram": {"field": "amount", "bins": 2},
})
assert even["filteredRows"] == 20
assert [row["记录数"] for row in even["rows"]] == [10, 10]

# Date-like names do not turn numeric histogram bounds into timestamps.
connection.execute("CREATE TABLE durations AS SELECT * FROM (VALUES ('1'), ('2'), ('3')) t(runtime)")
durations = build_table_query(connection, "durations", {
    "mode": "aggregate", "histogram": {"field": "runtime", "bins": 2},
})
assert [row["记录数"] for row in durations["rows"]] == [1, 2]
for i, row in enumerate(durations["rows"]):
    details = build_table_query(connection, "durations", {
        "mode": "detail", "columns": ["runtime"], "filters": [
            {"field": "runtime", "operator": "gte", "value": str(row["区间起点"])},
            {"field": "runtime", "operator": "lte" if i else "lt", "value": str(row["区间终点"])},
        ],
    })
    assert details["filteredRows"] == row["记录数"], details

for amounts, expected in [
    (["0.2", "0.5", "0.8"], [1, 2]),
    (["0.00001", "0.00002", "0.00003"], [1, 2]),
    (["0", "0", "-1", "-0.5", ""], [1, 3]),
    (["-100000", "-0.000000000001", "0"], [1, 0, 0, 2]),
    (["0", "0.49999999999999994", "0.5", "0.5000000000000001", "1"], [2, 3]),
    (["0", "0.02", "1"], [1, 1, *([0] * 47), 1]),
]:
    connection.execute("CREATE OR REPLACE TABLE edges (amount VARCHAR)")
    connection.executemany("INSERT INTO edges VALUES (?)", [(amount,) for amount in amounts])
    binned = build_table_query(connection, "edges", {
        "mode": "aggregate", "histogram": {"field": "amount", "bins": len(expected)},
    })
    assert binned["filteredRows"] == len([a for a in amounts if a]) == sum(expected)
    assert [row["记录数"] for row in binned["rows"]] == expected
    for left, right in zip(binned["rows"], binned["rows"][1:]):
        assert left["区间终点"] == right["区间起点"]
    assert len({row["区间"] for row in binned["rows"]}) == len(expected)
    for i, row in enumerate(binned["rows"]):
        last = i == len(expected) - 1
        assert row["区间"].endswith("]" if last else ")")
        bounds = [
            {"field": "amount", "operator": "gte", "value": str(row["区间起点"])},
            {"field": "amount", "operator": "lte" if last else "lt", "value": str(row["区间终点"])},
        ]
        matches = build_table_query(connection, "edges", {"mode": "detail", "filters": bounds, "columns": ["amount"]})
        assert matches["filteredRows"] == expected[i], (i, bounds, matches)
    if amounts[0] == "0.2":
        assert binned["rows"][1]["区间起点"] == .5

for invalid in ("NaN", "Infinity", "-Infinity"):
    connection.execute("CREATE OR REPLACE TABLE edges AS SELECT * FROM (VALUES ('1'), (?)) t(amount)", (invalid,))
    try:
        build_table_query(connection, "edges", {"mode": "aggregate", "histogram": {"field": "amount", "bins": 2}})
    except ValueError as error:
        assert "有限数值" in str(error)
    else:
        raise AssertionError("non-finite histogram edges cannot be represented in JSON")

for first, second in [("Ä", "ä"), ("ß", "ss")]:
    separate = build_table_query(connection, "table_chart", {
        "mode": "aggregate", "measures": [
            {"field": "销售额", "alias": first}, {"field": "成本", "alias": second},
        ],
    })
    assert separate["rows"] == [{first: 210, second: 120}]
for collision in [
    {"measures": [{"field": "销售额", "alias": "退款Sum"}, {"field": "成本", "alias": "退款SUM"}]},
    {"groupFields": [{"field": "分类", "alias": "sum_销售额"}], "measure": "销售额", "aggregation": "sum"},
    {"groupFields": [{"field": "分类", "alias": "kind"}, {"field": "区域", "alias": "KIND"}]},
]:
    try:
        build_table_query(connection, "table_chart", {"mode": "aggregate", **collision})
    except ValueError as error:
        assert "名称重复" in str(error)
    else:
        raise AssertionError(f"Conflicting column names must not share values: {collision}")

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

connection.execute("""CREATE TABLE amounts AS SELECT * FROM (VALUES
    (1, 'a', '0', '2026-01-02'), (2, 'b', '10', '2026-01-31 23:59:59.125'),
    (3, 'c', '20', '2026-02-01'), (4, 'd', NULL, NULL), (5, 'e', '  ', '')
) t(id, item, amount, shipped_date)""")
for field, bounds, expected in (
    ("amount", '["","10"]', ["a", "b"]),
    ("amount", [None, 0], ["a"]),
    ("amount", ",10", ["a", "b"]),
    ("amount", ["10", ""], ["b", "c"]),
    ("shipped_date", ["", "2026-01-31"], ["a", "b"]),
    ("shipped_date", '["","2026-01"]', ["a", "b"]),
):
    filters = [{"field": field, "operator": "between", "value": bounds}]
    detail = {"mode": "detail", "columns": ["item"], "filters": filters, "sort": [{"field": "item", "direction": "asc"}]}
    exported = build_table_query(connection, "amounts", {**detail, "limit": 10000})
    paged = [build_table_query(connection, "amounts", {**detail, "limit": 1, "offset": index})
             for index in range(len(expected))]
    assert all(page["filteredRows"] == exported["filteredRows"] == len(expected) for page in paged)
    assert [page["rows"][0] for page in paged] == exported["rows"] == [{"item": item} for item in expected]
    total = build_table_query(connection, "amounts", {"mode": "aggregate", "aggregation": "count", "filters": filters})
    assert total["rows"][0][total["metricName"]] == len(expected)

for formula, expected in (
    ("AVG([amount])", 10), ("AVG(COALESCE([amount], 0))", 6),
    ("SUM([amount])", 30), ("SAFE_DIVIDE(SUM([amount]), 0)", ""),
):
    result = build_table_query(connection, "amounts", {"mode": "aggregate", "metricFormulaText": formula})
    assert result["rows"][0][result["metricName"]] == expected

connection.execute("""CREATE TABLE formula_values AS SELECT * FROM (VALUES
    ('0', '00', DATE '2026-01-01', true), ('0.2', '0.2', NULL, false),
    ('1,000', '1000', NULL, NULL), ('', NULL, NULL, NULL),
    (chr(9) || chr(10), NULL, NULL, NULL), (NULL, NULL, NULL, NULL)
) t(amount, code, day_key, active)""")
sorted_amounts = build_table_query(connection, "formula_values", {
    "mode": "detail", "columns": ["amount"], "sort": [{"field": "amount", "direction": "asc"}],
})
assert [row["amount"] for row in sorted_amounts["rows"][:3]] == ["0", "0.2", "1,000"]
amount_bins = build_table_query(connection, "formula_values", {
    "mode": "aggregate", "histogram": {"field": "amount", "bins": 2},
})
assert amount_bins["filteredRows"] == 3
assert [row["记录数"] for row in amount_bins["rows"]] == [2, 1]
upsert_expression_calculated_field(connection, "formula_values", name="amount_alias",
                                   formula_text="[amount]", value_type="number")
alias_bins = build_table_query(connection, "formula_values", {
    "mode": "aggregate", "histogram": {"field": "amount_alias", "bins": 2},
})
assert alias_bins["rows"] == amount_bins["rows"]
alias_rows = build_table_query(connection, "formula_values", {
    "mode": "detail", "columns": ["amount"],
    "filters": [{"field": "amount_alias", "operator": "gte", "value": "0.2"}],
    "sort": [{"field": "amount_alias", "direction": "asc"}],
})
assert [row["amount"] for row in alias_rows["rows"]] == ["0.2", "1,000"]
connection.execute("""CREATE TABLE exact_numbers AS SELECT * FROM (VALUES
    ('9007199254740992'), ('9007199254740993'), ('+009,007,199,254,740,993.000'),
    ('1234567891234567890'), ('1234567891234567891'),
    ('-9007199254740992'), ('-9007199254740993'),
    ('0.100000000000000000'), ('.100000000000000001'), ('1e-1'),
    ('9999999999999999999'), ('10000000000000000000'),
    ('9999999999999999999.00000000000000000001'),
    ('-0.000'), ('+.00'), ('0.'), (''), (NULL)
) t(value_text)""")
for name, source in (("mirror", "value_text"), ("second_alias", "mirror")):
    upsert_expression_calculated_field(connection, "exact_numbers", name=name,
                                       formula_text=f"[{source}]", value_type="text")
for test, expected in (
    ("[mirror] = 0", 3),
    ("9007199254740993 = [second_alias]", 2),
    ("[second_alias] != 0.100000000000000001", 15),
    ("[value_text] = 9007199254740993", 2),
    ("1234567891234567890 = [value_text]", 1),
    ("[value_text] = -9007199254740993", 1),
    ("[value_text] != 9007199254740993", 14),
    ("[value_text] = 9999999999999999999", 1),
    ("[value_text] = 0.100000000000000001", 1),
    ("[value_text] = 0.10", 2),
    ("[value_text] = 0", 3),
):
    query = {"mode": "aggregate", "metricFormulaText": f"SUM(IF({test}, 1, 0))"}
    result = build_table_query(connection, "exact_numbers", query)
    assert result["rows"][0][result["metricName"]] == expected, (test, result["rows"])
for formula, expected in (
    ("SUM(IF([amount] = 0, 1, 0))", 1),
    ("SUM(IF(0 != [amount], 1, 0))", 2),
    ("SUM(IF([amount] = 1000, 1, 0))", 1),
    ("SUM(IF([amount] = 0.2, 1, 0))", 1),
    ("SUM(IF([amount] != -1, 1, 0))", 3),
    ("SUM(IF([amount] = [code], 1, 0))", 1),
    ('SUM(IF([code] = "00", 1, 0))', 1),
    ('SUM(IF([day_key] = "2026-01-01", 1, 0))', 1),
    ("SUM(IF([active] = 1, 1, 0))", 1),
    ("SUM(IF(([amount] > 0) = 1, 1, 0))", 2),
    ("COUNT([amount] + 0)", 3),
    ("COUNT(COALESCE([amount], 0))", 6),
    ("SUM(IF(COALESCE([amount], -1) = -1, 1, 0))", 3),
):
    result = build_table_query(connection, "formula_values", {"mode": "aggregate", "metricFormulaText": formula})
    assert result["rows"][0][result["metricName"]] == expected, (formula, result)

connection.commit()
for invalid_query in (
    {"metricFormulaText": "SUM(IF([amount] = 0, 1, 0))"},
    {"metricFormulaText": "SUM(COALESCE([amount], 0))"},
    {"histogram": {"field": "amount", "bins": 2}},
):
    connection.execute("INSERT INTO formula_values (amount) VALUES ('bad-number')")
    try:
        build_table_query(connection, "formula_values", {"mode": "aggregate", **invalid_query})
    except load_duckdb(ROOT).ConversionException:
        connection.rollback()
    else:
        raise AssertionError(f"非空非法数值必须报错：{invalid_query}")

for item, expected in (("a", "passed"), ("d", "not-run"), ("e", "not-run")):
    condition = {"field": "item", "operator": "equals"}
    widget = {
        "title": "销售额", "type": "metric", "aggregation": "sum", "measure": "amount",
        "filters": [{**condition, "value": item}],
        "analysisDefinition": {
            "status": "ready", "metrics": [{"label": "销售额", "aggregation": "sum", "unit": "currency"}],
            "conditions": [{**condition, "stage": "row-filter", "normalizedValue": item}],
        },
    }
    receipt = reconcile_analysis_widget(connection, "amounts", widget)
    assert receipt["status"] == expected, receipt
    assert receipt.get("actual") == (0 if expected == "passed" else None)

saved_metric = upsert_metric_formula_definition(
    connection, table_key="amounts", name="选定金额", formula_text="SUM([amount])",
    filters=[{"field": "item", "operator": "in", "value": ["a", "b", "d"]}],
)
scope = {"metricKey": saved_metric["metricKey"], "filters": [{"field": "amount", "operator": "notEmpty"}]}
summary = build_table_query(connection, "amounts", {**scope, "mode": "aggregate"})
details = {**scope, "mode": "detail", "columns": ["item", "amount"], "sort": [{"field": "item", "direction": "asc"}]}
page = build_table_query(connection, "amounts", {**details, "limit": 1})
exported = build_table_query(connection, "amounts", {**details, "limit": 10000})
assert page["filteredRows"] == summary["filteredRows"] == exported["filteredRows"] == 2
assert page["rows"] == exported["rows"][:1]
assert sum(float(row["amount"]) for row in exported["rows"]) == summary["rows"][0]["选定金额"] == 10
try:
    build_table_query(connection, "table_chart", {**scope, "mode": "detail", "filters": []})
except ValueError as error:
    assert "不存在或未启用" in str(error)
else:
    raise AssertionError("a foreign metric must not silently export unrelated rows")

connection.execute("CREATE TABLE revised AS SELECT 1 AS item, 10 AS cost")
basic = add_metric_definition(connection, table_key="revised", name="成本", field="cost", aggregation="sum")
connection.execute("ALTER TABLE revised RENAME COLUMN cost TO price")
for mode in ("detail", "aggregate"):
    try:
        build_table_query(connection, "revised", {"mode": mode, "metricKey": basic["metricKey"], "limit": 10000})
    except ValueError as error:
        assert "指标字段不存在" in str(error) and "cost" in str(error)
    else:
        raise AssertionError("a stale basic metric cannot be used for a chart or its exported details")

for name, kind, formula, lower, upper, expected, minimum in [
    ("结算日期", "date", "[发生时间]", "2026-05", "2026-05", 4, 6),
    ("账期", "date", "[发生时间]", "2026-05", "2026-05", 4, 6),
    ("time_count", "number", "[销售额] + 1", 21, 41, 3, 5),
]:
    upsert_expression_calculated_field(connection, "table_chart", name=name, value_type=kind, formula_text=formula)
    for operator, value, count in [("between", [lower, upper], expected), ("gte", lower, minimum)]:
        conditions = [{"field": name, "operator": operator, "value": value}]
        summary = build_table_query(connection, "table_chart", {
            "filters": conditions, "mode": "aggregate", "aggregation": "count",
        })
        # Do not project the calculated field. It has no physical column or SELECT alias in this query.
        details = build_table_query(connection, "table_chart", {
            "filters": conditions, "mode": "detail", "columns": ["分类"],
        })
        assert summary["rows"] == [{"记录数": count}], (name, operator, summary)
        assert summary["filteredRows"] == details["filteredRows"] == len(details["rows"]) == count

def check_query_snapshots():
    """Interleave real DuckDB commits with the request handler, without starting a server."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    import dashboard_server as server
    import query_snapshot
    from operation_runtime import OperationRegistry
    from query_cache import TableQueryCache
    from relationship_tools import RELATION_TABLE, ensure_relationship_table
    from workspace_database import connect_workspace_database

    workspace = WorkspaceStorageDescriptor("duckdb", temporary / "versions.duckdb", "synthetic", "alpha")
    load_duckdb(ROOT).connect(str(workspace.database_path)).close()
    subject = ["analyst", "viewer"]
    scope = [workspace.user_workspace_key, workspace.workspace_key]
    registry = OperationRegistry()
    serial = 0

    class Request:
        headers = {}
        begin_request_operation = server.DashboardHandler.begin_request_operation
        def request_actor(self): return subject[0]
        def request_role(self): return subject[1]
        def resolve_query_table_key(self, db, key): return key
        def read_json_body(self): return self.payload
        def send_json(self, data, status=200): self.response, self.status = data, status

    def post(body, expected=200):
        nonlocal serial
        serial += 1
        req = Request()
        req.payload = body if "queries" in body else {**body, "operationKey": f"check-{serial}"}
        server.DashboardHandler.query_table(req)
        assert req.status == expected, (req.status, req.response.get("error"))
        if expected == 409:
            assert req.response["code"] == "QUERY_VERSION_CHANGED"
            assert "tableQuery" not in req.response and req.response["operation"]["status"] == "failed"
        if "queries" in body:
            return req.response["queries"]
        return req.response.get("tableQuery", req.response)

    def capture(req, body, status=200):
        req.response, req.status = json.loads(body), status

    with ExitStack() as stack:
        for name, value in {
            "OPERATION_REGISTRY": registry, "TABLE_QUERY_CACHE": TableQueryCache(),
            "_send_encoded_json": capture, "write_system_event_safely": lambda *a, **kw: None,
            "active_user_workspace_key": lambda: scope[0], "active_workspace_key": lambda: scope[1],
            "database_cache_fingerprint": lambda: ((1, 1), (1, 1)),  # Even a stale file stamp must not allow reuse.
            "open_connection": lambda **kw: connect_workspace_database(workspace, project_root=ROOT, **kw),
        }.items():
            stack.enter_context(patch.object(server, name, value))
        db = stack.enter_context(workspace_database(workspace, project_root=ROOT))

        def change(sql):
            db.execute(sql)
            db.commit()

        change("""CREATE TABLE sales AS SELECT 1 AS id, 'A' AS shop, 'x' AS item, 10 AS amount
            UNION ALL SELECT 2, 'B', 'y', 20""")
        aggregate = dict(mode="aggregate", tableKey="sales", versioned=True, measures=[
            {"field": "amount", "aggregation": "sum", "alias": "total"},
            {"field": "amount", "aggregation": "avg", "alias": "mean"},
            {"field": "shop", "aggregation": "count-distinct", "alias": "shops"},
        ])
        def batch(name):
            return {"queries": [dict(aggregate, groupFields=fields, operationKey=f"{name}-{i}")
                                for i, fields in enumerate((["shop", "item"], ["shop"], ["item"], []))]}

        accepted = {}

        def check_group(name, expected, hit):
            entries = post(batch(name))
            assert [entry["status"] for entry in entries] == [200] * 4, entries
            assert [item["body"]["operation"]["operationKey"] for item in entries] == [f"{name}-{i}" for i in range(4)]
            matrices = [entry["body"]["tableQuery"] for entry in entries]
            for result in matrices:
                assert sum(row["total"] for row in result["rows"]) == expected, matrices
                assert result["cache"]["hit"] is hit
            assert matrices[-1]["rows"] == [{"total": expected, "mean": expected / 2, "shops": 2}]
            assert len({item["sourceVersion"] for item in matrices}) == 1
            assert len({item["aggregateVersion"] for item in matrices}) == 1
            assert len({item["rangeVersion"] for item in matrices}) == 1
            assert len({item["queryVersion"] for item in matrices}) == 4
            accepted[name] = matrices[0]
            return matrices[0]["sourceVersion"]

        original = server.build_table_query
        def interleave(*args):
            result = original(*args)
            if len(args[-1]["groupFields"]) == 2:
                change("UPDATE sales SET amount = amount * 10")
            return result

        with patch.object(server, "build_table_query", side_effect=interleave), patch.object(
                query_snapshot, "_table_stamp", wraps=query_snapshot._table_stamp) as stamp:
            first = check_group("before", 30, False)
            assert stamp.call_count == 1, "one source fingerprint per successful batch"
        current = check_group("after", 300, False)
        assert first != current and current == check_group("repeat", 300, True)
        check = {"versioned": True, "tableKey": "sales", "mode": "detail", "columns": ["shop", "amount"]}
        post(dict(check, expectedSourceVersion=first), 409)
        detail = post(dict(check, expectedSourceVersion=current))
        assert detail["sourceVersion"] == current
        main = dict(aggregate, groupFields=["shop", "item"])
        post(dict(main, expectedQueryVersion=accepted["before"]["queryVersion"]), 409)
        checked = post(dict(main, expectedQueryVersion=accepted["after"]["queryVersion"], expectedSourceVersion=current))
        assert checked["rangeVersion"] == detail["rangeVersion"] != accepted["before"]["rangeVersion"]
        assert checked["queryVersion"] != detail["queryVersion"]
        assert sum(row["amount"] for row in detail["rows"]) == sum(row["total"] for row in checked["rows"]) == 300
        rule = {"field": "shop", "operator": "equals", "value": "A"}
        filtered = post(dict(main, filters=[dict(rule, id="matrix")]))
        assert filtered["rangeVersion"] == post(dict(check, filters=[dict(rule, id="detail"), dict(rule, enabled=False)]))["rangeVersion"]
        assert filtered["rangeVersion"] != post(dict(check, filters=[dict(rule, value="B")]))["rangeVersion"]
        assert post(dict(main, search="A"))["rangeVersion"] == post(dict(check, searchTerms=["A"]))["rangeVersion"]
        assert post(dict(main, search="A", searchColumns=["shop"]))["rangeVersion"] != post(dict(check, search="A"))["rangeVersion"]
        assert post(dict(check, search=None))["rangeVersion"] == detail["rangeVersion"]
        assert post(dict(check, search="None"))["rangeVersion"] != detail["rangeVersion"]
        change("CREATE TABLE sparse AS SELECT * FROM (VALUES (1, 8, NULL), (2, NULL, 8)) t(id, x, y)")
        sparse = dict(tableKey="sparse", versioned=True)
        x, y = [post(dict(sparse, mode="aggregate", histogram={"field": field})) for field in ("x", "y")]
        assert x["filteredRows"] == y["filteredRows"] == 1 and x["rangeVersion"] != y["rangeVersion"]
        nonblank = post(dict(sparse, mode="detail", filters=[{"field": "x", "operator": "notEmpty"}]))
        assert x["rangeVersion"] == nonblank["rangeVersion"]
        mixed = batch("partial")
        mixed["queries"][0]["groupFields"] = ["gone"]
        assert [entry["status"] for entry in post(mixed)] == [400, 200, 200, 200]
        # Populate *newer* subtotal cache entries while the first matrix is open.
        # The file fingerprint stays frozen even as the second connection commits.
        def warm_newer(*args):
            result = original(*args)
            if len(args[-1]["groupFields"]) == 2:
                change("UPDATE sales SET amount = amount * 2")
                newer = post(dict(aggregate, groupFields=["shop"]))
                assert sum(row["total"] for row in newer["rows"]) == 600
            return result

        concurrent = batch("concurrent")
        concurrent["queries"][0]["limit"] = 91
        with patch.object(server, "build_table_query", side_effect=warm_newer):
            old = post(concurrent)
        assert [item["status"] for item in old] == [200] * 4, old
        assert [sum(row["total"] for row in item["body"]["tableQuery"]["rows"]) for item in old] == [300] * 4
        assert all(item["body"]["tableQuery"]["sourceVersion"] == current for item in old)
        assert post(dict(aggregate, groupFields=["shop"]))["cache"]["hit"]

        # Abort real DuckDB work inside the transaction. One pending item also
        # receives its own cancellation; the next item must remain runnable.
        started = threading.Event()

        def cancel(index):
            registry.cancel(*scope, f"interrupt-{index}", actor=subject[0], role=subject[1])

        def interrupt(*args):
            if len(args[-1]["groupFields"]) == 2:
                cancel(1)
                started.set()
                args[0].execute("SELECT SUM(SIN(i)) FROM range(100000000) t(i)").fetchone()
                raise AssertionError("slow query did not receive cancellation")
            return original(*args)

        def cancel_running():
            assert started.wait(5)
            time.sleep(0.02)
            cancel(0)

        with patch.object(server, "build_table_query", side_effect=interrupt), ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(cancel_running)
            interrupted = post(batch("interrupt"))
            worker.result(timeout=5)
        assert [item["body"].get("code") for item in interrupted] == ["OPERATION_CANCELED"] * 2 + [None, None]
        assert [item["body"]["operation"]["status"] for item in interrupted] == ["canceled"] * 2 + ["succeeded"] * 2
        # Move D001 beyond the page break. Mixing versions used to lose D051.
        change("""CREATE TABLE invoices AS SELECT i AS id, 'D' || lpad(i::VARCHAR,3,'0') AS shop, i AS amount
                  FROM range(1,101) rows(i)""")
        invoices = dict(check, tableKey="invoices", limit=50, sort=[{"field":"amount", "direction":"asc"}])
        page = post(invoices)
        next_page = dict(invoices, expectedQueryVersion=page["queryVersion"], offset=50)
        second = post(next_page)
        assert second["rows"][0]["shop"] == "D051"
        assert len({row["shop"] for row in page["rows"] + second["rows"]}) == 100
        change("UPDATE invoices SET amount=101 WHERE id=1")
        post(next_page, 409)
        latest = post(invoices)
        refreshed = post(dict(next_page, expectedQueryVersion=latest["queryVersion"]))
        assert refreshed["rows"][0]["shop"] == "D052" and refreshed["rows"][-1]["shop"] == "D001"
        assert len({row["shop"] for row in latest["rows"] + refreshed["rows"]}) == 100
        change("INSERT INTO invoices VALUES (101,'D101',102)")
        post(dict(next_page, expectedQueryVersion=latest["queryVersion"]), 409)
        for size in (9999, 10000, 10001):
            change(f"""CREATE OR REPLACE TABLE sales AS SELECT i AS id, 'shop' AS shop, i::INTEGER AS amount
                FROM range(1, {size + 1}) rows(i)""")
            preview = post(dict(check, limit=50, previewColumns=["amount"]))
            assert preview["columns"] == ["amount"] and len(preview["rows"]) == 50
            request = dict(check, expectedQueryVersion=preview["queryVersion"], limit=10000, offset=0)
            exported = post(request)
            assert len(exported["rows"]) == min(size, 10000) and exported["filteredRows"] == size
            assert exported["rows"][50] == {"shop": "shop", "amount": 51}
            assert post(dict(request, offset=50, limit=1))["rows"][0]["amount"] == 51
            for field, value in (("sort", [{"field": "amount", "direction": "asc"}]),
                                 ("filters", [{"field": "shop", "operator": "equals", "value": "shop"}]),
                                 ("columns", ["amount", "shop"]), ("searchColumns", ["shop"])):
                post({**request, field: value}, 409)
            for index in (1, 51, size):
                change(f"UPDATE sales SET amount = amount + 1 WHERE id = {index}")
                post(request, 409)
                change(f"UPDATE sales SET amount = amount - 1 WHERE id = {index}")
            change("UPDATE sales SET amount = 103 - amount WHERE id IN (51,52)")
            post(request, 409)  # Swapping two values leaves both total and row count unchanged.

        for target in (subject, scope):
            for index in range(2):
                old = target[index]
                verified = post(check)
                target[index] = "editor" if target is subject and index else "other"
                post(dict(check, expectedQueryVersion=verified["queryVersion"]), 409)
                target[index] = old
        for factor in (1, 2):
            upsert_expression_calculated_field(db, "sales", field_key="gross-field", name="gross", formula_text=f"[amount]*{factor}")
            db.commit()
            if factor == 1:
                calculated = post(dict(check, columns=["gross"]))
        post(dict(check, columns=["gross"], expectedQueryVersion=calculated["queryVersion"]), 409)

        change("CREATE TABLE refunds AS SELECT 1 AS id, 'shop' AS shop, 7 AS paid")
        ensure_relationship_table(db)
        mappings = [{"leftField": "shop", "rightField": "shop"}]
        projection = {"enabled": True, "side": "right", "groupFields": ["shop"], "fillUnmatchedWith": 0,
                      "measures": [{"field": "paid", "outputField": "refund", "aggregation": "sum"}]}
        db.execute(f'''INSERT INTO "{RELATION_TABLE}"
            ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
            VALUES ('refund', '退款', 'sales', 'refunds', ?, ?, 'left', 1, 10, '2026-01-01', '2026-01-01')''',
            (json.dumps(mappings), json.dumps({"preAggregation": projection})))
        db.commit()
        ordinary = post(check)
        joined = dict(check, columns=["shop", "refund"])
        narrow = post(dict(joined, previewColumns=["shop"], limit=1))
        def relationship(serial):
            request = Request()
            request.payload = dict(relationKey="refund", versioned=True, operationKey=f"relationship-{serial}")
            with patch("relationship_tools.relationship_table_keys", return_value={"sales", "refunds"}):
                server.DashboardHandler.query_relationship(request)
            assert request.status == 200, request.response
            return request.response["relationshipQuery"]["sourceVersions"]

        def refund_version():
            return post(dict(check, tableKey="refunds", columns=["paid"]))["sourceVersion"]
        assert relationship("first") == narrow["sourceVersions"] == {
            "sales": ordinary["sourceVersion"], "refunds": refund_version(),
        }
        export = dict(joined, expectedQueryVersion=narrow["queryVersion"])
        assert post(export)["rows"][0]["refund"] == 7
        change("UPDATE refunds SET paid = 9")
        changed = relationship("changed")
        assert changed == post(joined)["sourceVersions"]
        assert changed["refunds"] == refund_version() != narrow["sourceVersions"]["refunds"]
        assert changed["sales"] == narrow["sourceVersions"]["sales"]
        post(export, 409)
        post(dict(export, offset=50, limit=50), 409)
        assert post(joined)["rangeVersion"] != narrow["rangeVersion"]
        assert post(joined)["rows"][0]["refund"] == 9
        assert post(check)["queryVersion"] == ordinary["queryVersion"], "unused relationships must not affect the preview"
        projection["measures"][0]["aggregation"] = "avg"
        last = post(joined)["queryVersion"]
        db.execute(f'UPDATE "{RELATION_TABLE}" SET "关系作用域JSON" = ?', (json.dumps({"preAggregation": projection}),))
        db.commit()
        post(dict(joined, expectedQueryVersion=last), 409)

        # Without a physical id the digest is independent of row insertion
        # order. Tied sorts must therefore yield the same ordered export.
        bare = dict(check, tableKey="bare", sort=[{"field": "shop", "direction": "asc"}])
        change("CREATE TABLE bare AS SELECT * FROM (VALUES ('a', 2), ('a', 1)) t(shop, amount)")
        prior = post(dict(bare, limit=1))
        assert prior["rows"] == [{"shop": "a", "amount": 1}]
        change("CREATE OR REPLACE TABLE bare AS SELECT * FROM (VALUES ('a', 1), ('a', 2)) t(shop, amount)")
        after = post(dict(bare, versioned=False, expectedQueryVersion=prior["queryVersion"], limit=10000))
        assert [row["amount"] for row in after["rows"]] == [1, 2]


check_query_snapshots()
resources.close()
print("chart query shapes regression: ok")

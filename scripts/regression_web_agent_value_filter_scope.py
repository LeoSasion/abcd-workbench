from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from field_profiles import RequestValueProfiles, load_or_refresh_field_profiles, match_value_filter_candidates
from runtime_dependencies import load_duckdb
from sqlite_helpers import table_data_columns
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import connect_workspace_database


temp_root = ROOT / "tmp"
temp_root.mkdir(parents=True, exist_ok=True)
runtime = tempfile.TemporaryDirectory(prefix="abcd-value-filter-", dir=temp_root)
database_path = Path(runtime.name) / "value-filter.duckdb"
load_duckdb(ROOT).connect(str(database_path)).close()
connection = connect_workspace_database(
    WorkspaceStorageDescriptor("duckdb", database_path, "user-main", "main"),
    purpose="web-agent-value-filter-regression",
    project_root=ROOT,
)
connection.execute('CREATE TABLE "table_1" ("运费" REAL, "平台优惠" REAL)')
connection.executemany('INSERT INTO "table_1" VALUES (?, ?)', [(0, 0), (0, 5), (8, 0)])
connection.execute(
    'CREATE TABLE "table_2" ("退商品金额" REAL, "售后状态" TEXT, "是否极速退款" TEXT, "是否拒签后退款" TEXT)'
)
connection.executemany(
    'INSERT INTO "table_2" VALUES (?, ?, ?, ?)',
    [
        (0, "拒绝退款", "否", "否"),
        (10, "同意退款，退款成功", "是", "否"),
        (20, "同意退款，退款成功", "否", "是"),
    ],
)

tables = [
    {"tableKey": "table_1", "name": "抖音订单", "columnsList": ["运费", "平台优惠"]},
    {
        "tableKey": "table_2",
        "name": "抖音售后",
        "columnsList": ["退商品金额", "售后状态", "是否极速退款", "是否拒签后退款"],
    },
]

candidates = match_value_filter_candidates(
    connection,
    "只统计售后状态包含退款成功且退商品金额大于0的售后",
    tables,
)
numeric_candidates = [candidate for candidate in candidates if str(candidate["value"]) in {"0", "0.0"}]
assert len(numeric_candidates) == 1
assert numeric_candidates[0]["tableKey"] == "table_2"
assert numeric_candidates[0]["field"] == "退商品金额"
assert numeric_candidates[0]["operator"] == "gt"
assert not any(
    candidate["tableKey"] == "table_1" and str(candidate["value"]) in {"0", "0.0"}
    for candidate in candidates
)
assert any(
    candidate["tableKey"] == "table_2"
    and candidate["field"] == "售后状态"
    and "退款成功" in candidate["value"]
    for candidate in candidates
)
assert all("重复取值" not in str(candidate.get("reason") or "") for candidate in candidates)

connection.execute("CREATE TABLE whitespace AS SELECT unnest(?) AS amount",
                   [["0", "", None, " ", "\t", "\n", "22.5", "1,000"]])
profile = load_or_refresh_field_profiles(connection, "whitespace", ["amount"], 8)[0]
assert profile["emptyCount"] == 5 and profile["nonEmptyCount"] == 3
assert profile["valueType"] == "number" and profile["numericRatio"] == 1
assert {item["value"] for item in profile["values"]} == {"0", "22.5", "1,000"}
assert RequestValueProfiles(connection).read("whitespace", ["amount"])[0]["values"] == profile["values"]

calculated_profiles = load_or_refresh_field_profiles(
    connection,
    "table_2",
    ["退款额两倍"],
    3,
    field_expressions={"退款额两倍": '"退商品金额" * 2'},
    field_value_types={"退款额两倍": "number"},
)
calculated_profile = calculated_profiles[0]
assert calculated_profile["nonEmptyCount"] == 3
assert calculated_profile["emptyCount"] == 0
assert calculated_profile["numericRatio"] == 1
assert calculated_profile["valueType"] == "number"
assert set(calculated_profile["samples"]) == {"0.0", "20.0", "40.0"}

refreshed_profiles = load_or_refresh_field_profiles(
    connection,
    "table_2",
    ["退款额两倍"],
    3,
    field_expressions={"退款额两倍": '"退商品金额" + 1'},
    field_value_types={"退款额两倍": "number"},
)
assert set(refreshed_profiles[0]["samples"]) == {"1.0", "11.0", "21.0"}
assert refreshed_profiles[0]["sourceFingerprint"] != calculated_profile["sourceFingerprint"]

connection.execute('UPDATE "table_2" SET "退商品金额" = "退商品金额" + 5')
same_formula_profiles = load_or_refresh_field_profiles(
    connection,
    "table_2",
    ["退款额两倍"],
    3,
    field_expressions={"退款额两倍": '"退商品金额" + 1'},
    field_value_types={"退款额两倍": "number"},
)
assert set(same_formula_profiles[0]["samples"]) == {"6.0", "16.0", "26.0"}
assert same_formula_profiles[0]["sourceFingerprint"] != refreshed_profiles[0]["sourceFingerprint"]

connection.execute('CREATE TABLE "状态映射" ("状态" TEXT PRIMARY KEY, "标签" TEXT)')
connection.executemany(
    'INSERT INTO "状态映射" VALUES (?, ?)',
    [("拒绝退款", "未成功"), ("同意退款，退款成功", "已成功")],
)
lookup_expression = (
    '(SELECT "标签" FROM "状态映射" '
    'WHERE "状态映射"."状态" = "table_2"."售后状态" LIMIT 1)'
)
lookup_profiles = load_or_refresh_field_profiles(
    connection,
    "table_2",
    ["状态标签"],
    3,
    field_expressions={"状态标签": lookup_expression},
    field_value_types={"状态标签": "text"},
)
connection.execute(
    'UPDATE "状态映射" SET "标签" = ? WHERE "状态" = ?',
    ("成功", "同意退款，退款成功"),
)
refreshed_lookup_profiles = load_or_refresh_field_profiles(
    connection,
    "table_2",
    ["状态标签"],
    3,
    field_expressions={"状态标签": lookup_expression},
    field_value_types={"状态标签": "text"},
)
assert "成功" in refreshed_lookup_profiles[0]["samples"]
assert refreshed_lookup_profiles[0]["sourceFingerprint"] != lookup_profiles[0]["sourceFingerprint"]

ranking_candidates = match_value_filter_candidates(
    connection,
    "按达人ID分组的排行榜，排行榜比较的是退款成功的商品数",
    tables,
)
assert not any(candidate["value"] == "是" for candidate in ranking_candidates), ranking_candidates

explicit_boolean_candidates = match_value_filter_candidates(
    connection,
    "筛选是否极速退款=是",
    tables,
)
assert any(
    candidate["field"] == "是否极速退款"
    and candidate["value"] == "是"
    and candidate["operator"] == "equals"
    for candidate in explicit_boolean_candidates
), explicit_boolean_candidates

alias_tables = [
    {"tableKey": "table_1", "name": "其他来源", "columns": 2},
    {"tableKey": "table_2", "name": "显式范围", "columnsList": ["是否极速退款"], "columns": ["售后状态"]},
    {"tableKey": "table_2", "name": "首个物理列别名", "columns": 4},
    {"tableKey": "table_2", "name": "随后物理列别名"},
    {"tableKey": "table_2", "name": "随后旧列别名", "columns": ["售后状态", None]},
]
with patch("field_profiles.table_data_columns", wraps=table_data_columns) as read_columns:
    explicit_candidates = match_value_filter_candidates(
        connection, "售后状态包含退款成功", alias_tables[-1:], table_key="table_2",
    )
    assert [item["tableName"] for item in explicit_candidates] == ["随后旧列别名"]
    read_columns.assert_not_called()
    alias_candidates = match_value_filter_candidates(
        connection, "售后状态包含退款成功", alias_tables, table_key="table_2",
    )
    assert [(item["tableName"], item["field"], item["operator"]) for item in alias_candidates] == [
        ("首个物理列别名", "售后状态", "contains"),
    ]
    assert read_columns.call_args_list == [call(connection, "table_2")]
    connection.execute('ALTER TABLE "table_2" ADD COLUMN "新渠道" TEXT')
    connection.execute(
        'UPDATE "table_2" SET "新渠道" = CASE WHEN "退商品金额" > 10 THEN ? ELSE ? END',
        ("新字段样本", "其他渠道"),
    )
    connection.commit()
    refreshed_alias_candidates = match_value_filter_candidates(
        connection, "新渠道等于新字段样本", alias_tables, table_key="table_2",
    )
    assert [(item["tableName"], item["field"], item["value"]) for item in refreshed_alias_candidates] == [
        ("首个物理列别名", "新渠道", "新字段样本"),
    ]
    assert read_columns.call_args_list == [call(connection, "table_2")] * 2

connection.close()
runtime.cleanup()
print("WebAgent value filter scope regression passed")

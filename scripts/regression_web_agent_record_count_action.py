import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis_planner import build_query_suggestion_parts, match_metric_widget_target
from storage_engine import WorkspaceStorageDescriptor, load_duckdb
from workspace_database import workspace_database


PROMPT = (
    "在验收看板中，基于售后表，只统计售后状态包含退款成功且退商品金额大于0的记录，"
    "新增一张记录数指标卡。"
)


def main() -> None:
    field_context = {
        "measure": "退商品金额",
        "filters": [
            {"field": "售后状态", "operator": "contains", "value": "同意退款，退款成功", "enabled": True},
            {"field": "退商品金额", "operator": "gt", "value": "0", "enabled": True},
        ],
    }
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-record-count-action-", dir=temp_root) as temporary:
        database = Path(temporary) / "record-count-action.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "regression-user", "record-count-action")
        with workspace_database(
            descriptor,
            purpose="web-agent-record-count-action-regression",
            project_root=ROOT,
        ) as connection:
            target = match_metric_widget_target(connection, "table_2", field_context, PROMPT)

    assert target["aggregation"] == "count"
    assert target["field"] == ""
    assert target["valueFormat"] == "plain"
    assert target["filters"] == field_context["filters"]
    assert target["title"].endswith("记录数")

    query = build_query_suggestion_parts("table_2", field_context, PROMPT)
    assert ["--agg", "count"] == query[query.index("--agg"):query.index("--agg") + 2]
    assert "--measure" not in query
    assert "售后状态:contains:同意退款，退款成功" in query
    assert "退商品金额:gt:0" in query
    print("WebAgent record count action regression passed")


if __name__ == "__main__":
    main()

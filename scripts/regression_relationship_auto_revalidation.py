import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import product_hardening
from product_hardening import auto_revalidate_relationships, list_relationship_validation_history, system_event_summary
from relationship_tools import ensure_relationship_table
from storage_engine import WorkspaceStorageDescriptor, load_duckdb
from workspace_database import workspace_database


def main() -> None:
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-relationship-auto-revalidation-", dir=temp_root) as temporary:
        database = Path(temporary) / "workspace.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", database, "regression-user", "relationship-auto-revalidation")
        with workspace_database(
            descriptor,
            purpose="relationship-auto-revalidation-regression",
            project_root=ROOT,
        ) as connection:
            connection.execute(
                'CREATE TABLE table_32 ("主订单编号" TEXT, "商品ID" TEXT, "商家编码" TEXT, "流量体裁" TEXT)'
            )
            connection.execute(
                'CREATE TABLE table_31 ("订单号" TEXT, "商品ID" TEXT, "商家编码" TEXT, "售后状态" TEXT, '
                '"退商品金额（元）" DOUBLE, "退运费金额（元）" DOUBLE, "退税费金额（元）" DOUBLE)'
            )
            connection.executemany(
                'INSERT INTO table_32 VALUES (?, ?, ?, ?)',
                [("o1", "p1", "m1", "直播"), ("o2", "p2", "m1", "商城"), ("o3", "p3", "m2", "直播")],
            )
            connection.executemany(
                'INSERT INTO table_31 VALUES (?, ?, ?, ?, ?, ?, ?)',
                [
                    ("o1", "p1", "m1", "同意退款，退款成功", 10, 2, 1),
                    ("o1", "p1", "m1", "同意退款，退款成功", 5, 1, 0),
                    ("o2", "p2", "wrong", "退款关闭", 99, 0, 0),
                    ("o3", "p3", "m2", "退款关闭", 88, 0, 0),
                ],
            )
            ensure_relationship_table(connection)
            mappings = [
                {"leftField": "主订单编号", "rightField": "订单号"},
                {"leftField": "商品ID", "rightField": "商品ID"},
                {"leftField": "商家编码", "rightField": "商家编码"},
            ]
            scope = {
                "relationFilters": [
                    {
                        "side": "right",
                        "field": "售后状态",
                        "operator": "contains",
                        "value": "退款成功",
                        "enabled": True,
                    }
                ],
                "preAggregation": {
                    "enabled": True,
                    "side": "right",
                    "groupFields": ["订单号", "商品ID", "商家编码"],
                    "measures": [
                        {"field": field, "aggregation": "sum", "outputField": field}
                        for field in ["退商品金额（元）", "退运费金额（元）", "退税费金额（元）"]
                    ],
                    "fillUnmatchedWith": 0,
                },
                "validation": {"status": "draft"},
            }
            connection.executemany(
                'INSERT INTO "数据源关系" '
                '("关系键","关系名称","左数据表键","右数据表键","字段映射JSON","关系作用域JSON",'
                '"连接类型","启用","排序","创建时间","更新时间") VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                [
                    (
                        relation_key, name, "table_32", "table_31", json.dumps(mappings, ensure_ascii=False),
                        json.dumps(scope, ensure_ascii=False), "left", 1, sort, "t0", "t0",
                    )
                    for relation_key, name, sort in (("r-safe", "退款关系", 1), ("r-same-mapping", "同字段关系", 2))
                ],
            )
            with patch.object(
                product_hardening, "ensure_product_hardening_tables", wraps=product_hardening.ensure_product_hardening_tables,
            ) as prepare:
                assert auto_revalidate_relationships(connection, "unrelated-source", "unmatched-job") == []
                prepare.assert_not_called()
                receipts = auto_revalidate_relationships(connection, "table_31", "job-refresh")
                prepare.assert_called_once()
            assert [(item["relationKey"], item["status"]) for item in receipts] == [
                ("r-safe", "validated"), ("r-same-mapping", "validated"),
            ]
            assert [event["objectKey"] for event in system_event_summary(connection)["recent"]] == ["r-same-mapping", "r-safe"]
            history = list_relationship_validation_history(connection, "r-safe")
            metrics = history[0]["validation"]["metrics"]
            assert metrics["joinedRows"] == metrics["leftRows"] == 3
            assert metrics["rowInflationRate"] == 1
            assert all(abs(item["joinedDifference"]) < 1e-9 for item in metrics["refundReconciliation"])
            assert history[0]["sourceJobKey"] == "job-refresh" and history[0]["trigger"] == "import"

    print("relationship auto revalidation regression: ok")


if __name__ == "__main__":
    main()

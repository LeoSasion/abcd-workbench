import copy
import gc
import io
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, redirect_stdout
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = ROOT / "tmp"
sys.path.insert(0, str(ROOT))

from portable_config import CONFIG_TABLES
import product_hardening
import relationship_service
from scripts.lib.regression_fixtures import create_regression_database
from bi_metadata import upsert_metric_formula_definition  # noqa: E402
from calculated_fields import (  # noqa: E402
    CALCULATED_FIELD_TABLE,
    TALENT_NICKNAME_LOOKUP_FORMULA,
    ensure_calculated_field_table,
)
import bi_cli  # noqa: E402
import dashboard_server  # noqa: E402
import dashboard_widget_catalog  # noqa: E402
import runtime_dependencies  # noqa: E402
from dashboard_schema import ensure_dashboard_tables, insert_dashboard_widget, upsert_dashboard_config  # noqa: E402
from dashboard_widget_catalog import (  # noqa: E402
    build_relationship_widget_migration_plan,
    find_relationship_widget_usage,
    find_relationship_widget_usage_by_key,
    migrate_relationship_widgets,
)
from bi_cli import (  # noqa: E402
    parse_pre_aggregation_measure,
    validate_config as validate_cli_config,
)
from relationship_tools import (  # noqa: E402
    RELATION_TABLE,
    build_relationship_preview,
    build_relationship_query,
    ensure_relationship_table,
    load_relationship,
    load_relationships,
    normalize_relationship_filter,
    persist_relationship,
    relationship_field_calculation_capability,
    relationship_field_calculation_capabilities,
    pre_aggregation_field_type_error,
    relationship_reference_contract_error,
    relationship_scope_contract_error,
    relationship_validation_issues,
    table_has_unique_key,
)
from query_observability import build_query_receipt, build_query_shape, query_diagnostic_summary  # noqa: E402
from runtime_dependencies import load_duckdb  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor  # noqa: E402
from table_query_tools import build_table_query  # noqa: E402
from system_status_service import validate_system_config  # noqa: E402
from workspace_database import (  # noqa: E402
    WorkspaceDatabaseConnection,
    connect_workspace_database,
    workspace_database,
)
from workspace_registry import (  # noqa: E402
    DEFAULT_USER_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_DATABASE_PATH,
    DEFAULT_WORKSPACE_KEY,
    load_workspace_registry,
)
from workspace_schema import DASHBOARD_WIDGET_TABLE  # noqa: E402


SUCCESS_FILTER = [{
    "side": "right",
    "field": "status",
    "operator": "contains",
    "value": "退款成功",
    "enabled": True,
}]
COMPOSITE_MAPPINGS = [
    {"leftField": "order_no", "rightField": "order_no"},
    {"leftField": "product_id", "rightField": "product_id"},
    {"leftField": "merchant_code", "rightField": "merchant_code"},
]
REFUND_MEASURES = [
    {"field": "product_refund", "aggregation": "sum", "outputField": "product_refund"},
    {"field": "freight_refund", "aggregation": "sum", "outputField": "freight_refund"},
    {"field": "tax_refund", "aggregation": "sum", "outputField": "tax_refund"},
]


def temporary_directory(prefix: str) -> tempfile.TemporaryDirectory[str]:
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=TMP_ROOT)


def duckdb_descriptor(database: Path) -> WorkspaceStorageDescriptor:
    return WorkspaceStorageDescriptor(
        "duckdb",
        database,
        DEFAULT_USER_WORKSPACE_KEY,
        DEFAULT_WORKSPACE_KEY,
    )


def temporary_duckdb_connection() -> WorkspaceDatabaseConnection:
    temporary = temporary_directory("abcd-relation-connection-")
    database = Path(temporary.name) / "workspace.duckdb"
    load_duckdb(ROOT).connect(str(database)).close()
    connection = connect_workspace_database(
        duckdb_descriptor(database),
        purpose="relationship-composite-scope-regression",
        project_root=ROOT,
    )
    # Keep the TemporaryDirectory alive for the lifetime of the controlled
    # connection.  Every case already closes its connection explicitly.
    connection._regression_temporary_directory = temporary
    return connection


def run_source_bound_filter_case() -> dict[str, object]:
    left_columns = ["status", "order_id"]
    right_columns = ["status", "fund_id"]
    assert normalize_relationship_filter(
        {"sourceTableKey": "orders", "field": "status", "operator": "equals", "value": "done"},
        left_columns,
        right_columns,
    ) is None
    left_filter = normalize_relationship_filter(
        {"sourceTableKey": "orders", "side": "left", "field": "status", "operator": "equals", "value": "done"},
        left_columns,
        right_columns,
    )
    right_filter = normalize_relationship_filter(
        {"sourceTableKey": "funds", "side": "right", "field": "status", "operator": "equals", "value": "done"},
        left_columns,
        right_columns,
    )
    assert left_filter and left_filter["side"] == "left"
    assert right_filter and right_filter["side"] == "right"
    return {"case": "source-bound-filter", "left": left_filter["side"], "right": right_filter["side"]}


def register_navigation_tables(
    connection: WorkspaceDatabaseConnection,
    tables: list[tuple[str, str, str]],
) -> None:
    timestamp = datetime.now().isoformat(timespec="seconds")
    connection.executemany(
        '''
        INSERT INTO "应用导航"
        ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间")
        VALUES (?, ?, 'table', ?, ?, ?, ?)
        ''',
        [
            (module_key, name, table_key, index * 10, timestamp, timestamp)
            for index, (module_key, name, table_key) in enumerate(tables, start=1)
        ],
    )


def create_talent_workspace_database(database: Path) -> None:
    create_regression_database(database)
    with workspace_database(
        duckdb_descriptor(database),
        purpose="relationship-talent-fixture",
        project_root=ROOT,
    ) as connection:
        connection.execute('DROP TABLE IF EXISTS "table_1"')
        connection.execute('DROP TABLE IF EXISTS "达人映射"')
        connection.execute('CREATE TABLE "table_1" ("达人ID" TEXT, "达人昵称" TEXT, "金额" REAL)')
        connection.execute('CREATE TABLE "达人映射" ("达人ID" TEXT PRIMARY KEY, "达人昵称" TEXT)')
        register_navigation_tables(connection, [("module_1", "业务表", "table_1")])
        ensure_relationship_table(connection)
        connection.commit()


def config_snapshot(database: Path) -> dict[str, list[tuple]]:
    with workspace_database(
        duckdb_descriptor(database),
        read_only=True,
        purpose="relationship-config-snapshot",
        project_root=ROOT,
    ) as connection:
        return {
            table_name: [tuple(row) for row in connection.execute(
                f'SELECT * FROM "{table_name}" ORDER BY ALL'
            ).fetchall()]
            for table_name in CONFIG_TABLES
        }


def request_json(base_url: str, path: str, payload: dict) -> tuple[int, dict]:
    request = Request(
        f"{base_url}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-BI-User-Workspace-Key": "user-main",
            "X-BI-Workspace-Key": "main",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


class QuietDashboardHandler(dashboard_server.DashboardHandler):
    def log_message(self, _format: str, *_args) -> None:
        return


@contextmanager
def temporary_dashboard_http_server(project_root: Path, database: Path):
    load_workspace_registry(project_root, database)
    workspace_database_path = project_root / DEFAULT_WORKSPACE_DATABASE_PATH
    with workspace_database(
        duckdb_descriptor(workspace_database_path),
        purpose="relationship-http-startup",
        project_root=ROOT,
    ) as metadata_connection:
        dashboard_server.ensure_web_agent_tables(metadata_connection)
    dashboard_dir = project_root / "dashboard"
    dashboard_dir.mkdir(parents=True, exist_ok=True)
    previous_root = dashboard_server.ROOT
    previous_db = dashboard_server.DB_PATH
    previous_dashboard_dir = dashboard_server.DASHBOARD_DIR
    previous_write_payload_files = dashboard_server.write_payload_files
    repository_dependency_loader = runtime_dependencies.load_runtime_dependency

    def load_repository_runtime_dependency(name: str, project_root: Path | None = None):
        del project_root
        return repository_dependency_loader(name, ROOT)

    runtime_dependencies.load_runtime_dependency = load_repository_runtime_dependency
    dashboard_server.ROOT = project_root
    dashboard_server.DB_PATH = database
    dashboard_server.DASHBOARD_DIR = dashboard_dir
    dashboard_server.write_payload_files = lambda *_args, **_kwargs: []
    dashboard_server.USER_WORKSPACE_SESSIONS.clear()
    dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
    dashboard_server.TABLE_QUERY_CACHE.clear()
    dashboard_server.OPERATION_REGISTRY.clear()
    server = dashboard_server.DashboardHttpServer(("127.0.0.1", 0), QuietDashboardHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        runtime_dependencies.load_runtime_dependency = repository_dependency_loader
        dashboard_server.ROOT = previous_root
        dashboard_server.DB_PATH = previous_db
        dashboard_server.DASHBOARD_DIR = previous_dashboard_dir
        dashboard_server.write_payload_files = previous_write_payload_files
        dashboard_server.USER_WORKSPACE_SESSIONS.clear()
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
        dashboard_server.TABLE_QUERY_CACHE.clear()
        dashboard_server.OPERATION_REGISTRY.clear()
        gc.collect()
        time.sleep(0.2)


def pre_aggregation(group_fields: list[str], measures: list[dict] | None = None) -> dict:
    return {
        "enabled": True,
        "side": "right",
        "groupFields": group_fields,
        "measures": measures or REFUND_MEASURES,
        "fillUnmatchedWith": 0,
    }


def talent_relationship_config_row(
    relation_key: str,
    scope_json: str,
    *,
    enabled: int = 1,
) -> dict[str, object]:
    timestamp = datetime.now().isoformat(timespec="seconds")
    return {
        "关系键": relation_key,
        "关系名称": relation_key,
        "左数据表键": "table_1",
        "右数据表键": "达人映射",
        "字段映射JSON": json.dumps(
            [{"leftField": "达人ID", "rightField": "达人ID"}],
            ensure_ascii=False,
        ),
        "关系作用域JSON": scope_json,
        "连接类型": "lookup",
        "启用": enabled,
        "排序": 10,
        "创建时间": timestamp,
        "更新时间": timestamp,
    }


def assert_safe_reconciliation(metrics: dict, expected: dict[str, float]) -> None:
    reconciliation = {item["field"]: item for item in metrics["refundReconciliation"]}
    assert set(reconciliation) == {"product_refund", "freight_refund", "tax_refund"}
    product = reconciliation["product_refund"]
    for key, value in expected.items():
        assert product[key] == value, (key, product[key], value)
    for item in reconciliation.values():
        assert item["preAggregationDifference"] == 0
        assert item["joinedDifference"] == 0
        assert item["duplicateAttributionGroups"] == item["duplicateAttributionTotal"] == 0


def run_order_line_grain_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE orders_line ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "channel" TEXT, "paid" TEXT)')
    connection.execute('CREATE TABLE refunds_line ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "status" TEXT, "product_refund" TEXT, "freight_refund" TEXT, "tax_refund" TEXT)')
    connection.executemany(
        'INSERT INTO orders_line VALUES (?, ?, ?, ?, ?)',
        [
            ("o1", "p1", "m1", "live", "100"),
            ("o2", "p2", "m1", "store", "200"),
            ("o3", "p3", "m1", "live", "300"),
            (None, "p4", "m1", "store", "400"),
        ],
    )
    connection.executemany(
        'INSERT INTO refunds_line VALUES (?, ?, ?, ?, ?, ?, ?)',
        [
            ("o1", "p1", "m1", "同意退款，退款成功", "10", "2", "0"),
            ("o1", "p1", "m1", "同意退款，退款成功", "5", "1", "0"),
            ("o2", "p2", "m1", "同意退款", "99", "0", "0"),
            ("o9", "p9", "m9", "退款成功", "7", "0", "0"),
            (None, "p8", "m8", "退款成功", "3", "0", "0"),
        ],
    )
    scope = pre_aggregation(["order_no", "product_id", "merchant_code"])
    preview = build_relationship_preview(
        connection,
        "orders_line",
        "refunds_line",
        COMPOSITE_MAPPINGS,
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
    )
    expected_preview_columns = [
        "左表.order_no", "左表.product_id", "左表.merchant_code",
        "右表.order_no", "右表.product_id", "右表.merchant_code",
        "右表.product_refund", "右表.freight_refund", "右表.tax_refund",
    ]
    assert preview["columns"] == expected_preview_columns
    assert all(list(row) == expected_preview_columns for row in preview["rows"])
    with patch.object(connection, "execute", wraps=connection.execute) as preview_reads:
        mapping_only_preview = build_relationship_preview(
            connection,
            "orders_line",
            "refunds_line",
            COMPOSITE_MAPPINGS,
        )
    count_queries = [
        call.args[0] for call in preview_reads.call_args_list
        if re.search(r"\bSELECT\s+COUNT\(\*\)", call.args[0], re.IGNORECASE)
    ]
    assert len(count_queries) <= 4, "preview must reuse each scoped key scan"
    unfiltered_metrics = mapping_only_preview["metrics"]
    assert unfiltered_metrics["rightRows"] == unfiltered_metrics["scopedRightRows"] == 5
    assert unfiltered_metrics["preAggregatedRightRows"] == 4
    expected_mapping_columns = [
        "左表.order_no", "左表.product_id", "左表.merchant_code",
        "右表.order_no", "右表.product_id", "右表.merchant_code",
    ]
    assert mapping_only_preview["columns"] == expected_mapping_columns
    assert all(list(row) == expected_mapping_columns for row in mapping_only_preview["rows"])
    metrics = preview["metrics"]
    assert metrics["leftRows"] == 4
    assert metrics["rightRows"] == 5
    assert metrics["scopedRightRows"] == 4
    assert metrics["preAggregatedRightRows"] == 2
    assert metrics["matchedLeftRows"] == 1
    assert metrics["joinedRows"] == metrics["leftRows"]
    assert metrics["rowInflationRate"] == 1
    assert metrics["leftEmptyKeyRows"] == 1
    assert metrics["rightEmptyKeyRows"] == 1
    assert metrics["rightDuplicateKeyGroups"] == 1
    assert_safe_reconciliation(metrics, {
        "sourceTotal": 25,
        "matchableSourceTotal": 22,
        "preAggregatedTotal": 22,
        "matchedRightTotal": 15,
        "joinedTotal": 15,
        "excludedEmptyKeyTotal": 3,
        "unmatchedRightTotal": 7,
    })
    result = build_relationship_query(
        connection,
        "orders_line",
        "refunds_line",
        COMPOSITE_MAPPINGS,
        group_fields=[{"side": "left", "field": "channel"}],
        measure={"side": "right", "field": "product_refund"},
        aggregation="sum",
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
    )
    values = {row["左表.channel"]: row[result["metricName"]] for row in result["rows"]}
    assert values == {"live": 15.0, "store": 0.0}
    assert result["inputRows"] == 4
    assert result["filteredRows"] == 4

    scoped_query = build_relationship_query(
        connection,
        "orders_line",
        "refunds_line",
        COMPOSITE_MAPPINGS,
        group_fields=[{"side": "left", "field": "channel"}],
        measure={"side": "right", "field": "product_refund"},
        aggregation="sum",
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
        filters=[
            {"side": "left", "field": "channel", "operator": "in", "value": []},
            {"side": "left", "field": "paid", "operator": "between", "value": ["100", "250"]},
            {"side": "left", "field": "channel", "operator": "between", "value": ""},
            {"side": "left", "field": "channel", "operator": "!=", "value": "store"},
        ],
    )
    assert scoped_query["filteredRows"] == 1
    assert scoped_query["rows"] == [{"左表.channel": "live", scoped_query["metricName"]: 15.0}]
    assert scoped_query["filters"] == [
        {"side": "left", "field": "paid", "operator": "between", "value": ["100", "250"]},
        {"side": "left", "field": "channel", "operator": "notEquals", "value": "store"},
    ]

    receipt = build_query_receipt(
        request_id="relationship-query-regression",
        duration_ms=1,
        cache_hit=False,
        result=result,
        query_shape=build_query_shape({
            "groupFields": [{"side": "left", "field": "channel"}],
            "aggregation": "sum",
        }, kind="relationship"),
    )
    assert receipt["inputRows"] == 4
    assert receipt["filteredRows"] == 4
    assert receipt["outputRows"] == 2
    return {"case": "order-line-grain", "joinedRows": metrics["joinedRows"], "matchedRefund": 15}


def run_order_grain_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE orders_order ("order_no" TEXT, "channel" TEXT, "paid" TEXT)')
    connection.execute('CREATE TABLE refunds_sku ("order_no" TEXT, "sku" TEXT, "status" TEXT, "product_refund" TEXT, "freight_refund" TEXT, "tax_refund" TEXT)')
    connection.executemany(
        'INSERT INTO orders_order VALUES (?, ?, ?)',
        [("o1", "live", "100"), ("o2", "store", "200"), ("o3", "live", "300"), ("o4", "store", "400")],
    )
    connection.executemany(
        'INSERT INTO refunds_sku VALUES (?, ?, ?, ?, ?, ?)',
        [
            ("o1", "sku1", "同意退款，退款成功", "10", "2", "1"),
            ("o1", "sku2", "同意退款，退款成功", "5", "1", "0"),
            ("o1", "sku3", "拒绝退款", "90", "0", "0"),
            ("o2", "sku1", "退款成功", "20", "0", "2"),
            ("o9", "sku9", "退款成功", "7", "1", "0"),
            (None, "sku0", "退款成功", "3", "0", "0"),
        ],
    )
    mappings = [{"leftField": "order_no", "rightField": "order_no"}]
    scope = pre_aggregation(["order_no"])
    preview = build_relationship_preview(
        connection,
        "orders_order",
        "refunds_sku",
        mappings,
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
    )
    metrics = preview["metrics"]
    assert metrics["rightRows"] == 6
    assert metrics["scopedRightRows"] == 5
    assert metrics["preAggregatedRightRows"] == 3
    assert metrics["matchedLeftRows"] == 2
    assert metrics["unmatchedLeftRows"] == 2
    assert metrics["joinedRows"] == metrics["leftRows"] == 4
    assert metrics["rowInflationRate"] == 1
    assert_safe_reconciliation(metrics, {
        "sourceTotal": 45,
        "matchableSourceTotal": 42,
        "preAggregatedTotal": 42,
        "matchedRightTotal": 35,
        "joinedTotal": 35,
        "excludedEmptyKeyTotal": 3,
        "unmatchedRightTotal": 7,
    })
    result = build_relationship_query(
        connection,
        "orders_order",
        "refunds_sku",
        mappings,
        group_fields=[{"side": "left", "field": "channel"}],
        measure={"side": "right", "field": "product_refund"},
        aggregation="sum",
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
    )
    values = {row["左表.channel"]: row[result["metricName"]] for row in result["rows"]}
    assert values == {"live": 15.0, "store": 20.0}
    numeric_aggregations = (
        ("sum", "sum", 35.0),
        ("min", "sum", 25.0),
        ("max", "sum", 30.0),
        ("avg", "sum", 27.5),
        ("sum", "min", 15.0),
        ("sum", "max", 20.0),
        ("sum", "avg", 17.5),
    )
    for pre_method, aggregation, expected in numeric_aggregations:
        measure = {"field": "product_refund", "aggregation": pre_method, "outputField": "refund"}
        result = build_relationship_query(
            connection, "orders_order", "refunds_sku", mappings,
            measure={"side": "right", "field": "product_refund"}, aggregation=aggregation,
            join_type="inner", relation_filters=SUCCESS_FILTER, pre_aggregation={**scope, "measures": [measure]},
        )
        assert [row[result["metricName"]] for row in result["rows"]] == [expected], (pre_method, aggregation)
    return {"case": "order-grain", "joinedRows": metrics["joinedRows"], "matchedRefund": 35}


def run_composite_and_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE orders_composite ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "channel" TEXT)')
    connection.execute('CREATE TABLE refunds_composite ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "status" TEXT, "product_refund" TEXT, "freight_refund" TEXT, "tax_refund" TEXT)')
    connection.executemany(
        'INSERT INTO orders_composite VALUES (?, ?, ?, ?)',
        [
            ("o1", "p1", "m1", "live"),
            ("o1", "p1", "m2", "store"),
            ("o1", "p2", "m1", "live"),
            ("o2", "p1", "m1", "store"),
            ("o3", "p3", "m3", "store"),
        ],
    )
    connection.executemany(
        'INSERT INTO refunds_composite VALUES (?, ?, ?, ?, ?, ?, ?)',
        [
            ("o1", "p1", "m1", "退款成功", "10", "1", "0"),
            ("o1", "p1", "m1", "退款成功", "5", "1", "1"),
            ("o1", "p1", "m2", "退款成功", "20", "2", "0"),
            ("o1", "p2", "m9", "退款成功", "30", "3", "0"),
            ("o2", "p9", "m1", "退款成功", "40", "4", "0"),
            ("o2", "p1", "m1", "拒绝退款", "100", "0", "0"),
            ("o2", "p1", "m1", "退款成功", "6", "1", "0"),
            ("o3", "p3", "m3", "待处理", "50", "0", "0"),
        ],
    )
    scope = pre_aggregation(["order_no", "product_id", "merchant_code"])
    preview = build_relationship_preview(
        connection,
        "orders_composite",
        "refunds_composite",
        COMPOSITE_MAPPINGS,
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
    )
    metrics = preview["metrics"]
    assert metrics["rightRows"] == 8
    assert metrics["scopedRightRows"] == 6
    assert metrics["preAggregatedRightRows"] == 5
    assert metrics["matchedLeftRows"] == 3
    assert metrics["unmatchedLeftRows"] == 2
    assert metrics["rightDuplicateKeyGroups"] == 1
    assert metrics["joinedRows"] == metrics["leftRows"] == 5
    assert metrics["rowInflationRate"] == 1
    assert_safe_reconciliation(metrics, {
        "sourceTotal": 111,
        "matchableSourceTotal": 111,
        "preAggregatedTotal": 111,
        "matchedRightTotal": 41,
        "joinedTotal": 41,
        "excludedEmptyKeyTotal": 0,
        "unmatchedRightTotal": 70,
    })
    result = build_relationship_query(
        connection,
        "orders_composite",
        "refunds_composite",
        COMPOSITE_MAPPINGS,
        group_fields=[{"side": "left", "field": "merchant_code"}],
        measure={"side": "right", "field": "product_refund"},
        aggregation="sum",
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
    )
    values = {row["左表.merchant_code"]: row[result["metricName"]] for row in result["rows"]}
    assert values == {"m1": 21.0, "m2": 20.0, "m3": 0.0}
    rate_result = build_relationship_query(
        connection,
        "orders_composite",
        "refunds_composite",
        COMPOSITE_MAPPINGS,
        group_fields=[{"side": "left", "field": "merchant_code"}],
        aggregation="match-rate",
        relation_filters=SUCCESS_FILTER,
        pre_aggregation=scope,
        minimum_group_count=2,
    )
    assert rate_result["minimumGroupCount"] == 2
    assert [row["左表.merchant_code"] for row in rate_result["rows"]] == ["m1"]
    assert abs(rate_result["rows"][0][rate_result["metricName"]] - (2 / 3)) < 1e-12
    assert rate_result["rows"][0]["匹配行数"] == 2 and rate_result["rows"][0]["分母行数"] == 3
    connection.execute('CREATE TABLE preview_key_types (code VARCHAR COLLATE NOCASE, position BIGINT)')
    connection.executemany('INSERT INTO preview_key_types VALUES (?, ?)', [
        ("abc", 1), ("ABC", 1), ("abc", 2), ("  ", 1), ("  ", 1), ("abc", None),
    ])
    typed_metrics = build_relationship_preview(
        connection, "preview_key_types", "preview_key_types",
        [{"leftField": field, "rightField": field} for field in ("code", "position")],
    )["metrics"]
    assert typed_metrics["leftRows"] == typed_metrics["rightRows"] == 6
    assert typed_metrics["leftEmptyKeyRows"] == typed_metrics["rightEmptyKeyRows"] == 3
    assert typed_metrics["leftDuplicateKeyGroups"] == typed_metrics["rightDuplicateKeyGroups"] == 1
    return {"case": "composite-and", "joinedRows": metrics["joinedRows"], "matchedRefund": 41}


def run_match_rate_scope_case() -> dict:
    expanded = {"leftRows": 1_000_000, "matchedLeftRows": 1_000_000, "joinedRows": 1_000_001, "rowInflationRate": 1.000001}
    assert any("1.000001" in issue for issue in relationship_validation_issues(expanded))
    with temporary_duckdb_connection() as connection:
        connection.execute("CREATE TABLE sales AS SELECT * FROM (VALUES (1), (2)) t(k)")
        connection.execute("CREATE TABLE refunds AS SELECT 1 AS k, 'ok' AS status")
        rule = [{"side": "right", "field": "status", "operator": "equals", "value": "ok"}]
        def rate(**kwargs):
            return build_relationship_query(connection, "sales", "refunds",
                [{"leftField": "k", "rightField": "k"}], aggregation="match-rate", **kwargs)
        before, after = rate(relation_filters=rule), rate(filters=rule)
        assert before["rows"] == [{"匹配率": .5, "匹配行数": 1, "分母行数": 2}]
        assert after["rows"] == [{"匹配率": 1., "匹配行数": 1, "分母行数": 1}]
        assert not before["sqlShape"]["rightFilterAfterJoin"] and after["sqlShape"]["rightFilterAfterJoin"]
        assert rate(filters=[{**rule[0], "value": "missing"}])["rows"][0] == {"匹配率": "", "匹配行数": 0, "分母行数": 0}
        connection.execute("INSERT INTO refunds VALUES (1, 'ok')")
        try:
            rate()
        except ValueError as error:
            assert "重复匹配" in str(error)
        else:
            raise AssertionError("多条右表明细不能放大匹配率分母")
    return {"case": "match-rate-filter-stage"}


def run_shared_filter_case() -> dict:
    with temporary_duckdb_connection() as connection:
        connection.execute("""CREATE TABLE sales AS SELECT * FROM (VALUES
            (1, '2025-03', '2025-03-02', CHR(9)),
            (2, '2025/3', '2025-03-31 23:59:59.999999', ' '),
            (3, '2025-04-01', '2025-04-01', 'web'),
            (4, 'invalid', NULL, NULL), (5, NULL, NULL, ''), (6, NULL, NULL, ' web ')
        ) t(k, order_date, period, channel)""")
        connection.execute("CREATE TABLE partners AS SELECT * FROM sales")
        mappings = [{"leftField": "k", "rightField": "k"}]
        march = ["2025-03-01", "2025-03-31"]
        for field, operator, value, expected in [
            ("order_date", "between", march, 2), ("order_date", "gt", march[1], 1),
            ("period", "between", march, 2), ("period", "lte", march[1], 2),
            ("period", "between", ["", march[1]], 2),
            ("channel", "empty", "", 4), ("channel", "notEmpty", "", 2),
        ]:
            rule = {"field": field, "operator": operator, "value": value}
            ordinary = build_table_query(connection, "sales", {
                "mode": "aggregate", "aggregation": "count", "filters": [rule],
            })
            assert ordinary["filteredRows"] == expected, rule
            for side in ("left", "right"):
                joined = build_relationship_query(
                    connection, "sales", "partners", mappings, filters=[{**rule, "side": side}],
                )
                assert joined["filteredRows"] == expected, (side, rule, joined)
        for side in ("left", "right"):
            grouped = build_relationship_query(
                connection, "sales", "partners", mappings, group_fields=[{"side": side, "field": "channel"}],
            )
            column = grouped["groups"][0]["outputName"]
            assert sorted((row[column], row["记录数"]) for row in grouped["rows"]) == [
                ("", 4), (" web ", 1), ("web", 1),
            ]
    return {"case": "table-and-relationship-date-blank-filters"}


def run_relationship_numeric_scope_case() -> dict:
    with temporary_duckdb_connection() as connection:
        connection.execute("""CREATE TABLE sales AS SELECT * FROM (VALUES
            (1, 'a', '0'), (2, 'b', '10'), (3, 'c', '20'), (4, 'd', NULL), (5, 'e', '  ')
        ) t(id, k, amount)""")
        connection.execute("""CREATE TABLE refunds AS SELECT * FROM (VALUES
            ('a', '0'), ('b', '10'), ('c', NULL), ('d', '  ')
        ) t(k, refund)""")
        mappings = [{"leftField": "k", "rightField": "k"}]
        total = pre_aggregation(["k"], [{"field": "refund", "outputField": "paid", "aggregation": "sum"}])
        passthrough = pre_aggregation(["k"], [{"field": "refund", "outputField": "paid", "aggregation": "none"}])

        def metric(aggregation, side="right", field="refund", **options):
            query = build_relationship_query(
                connection, "sales", "refunds", mappings, aggregation=aggregation,
                measure={"side": side, "field": field}, **options,
            )
            return query["rows"][0][query["metricName"]]

        assert metric("avg", "left", "amount") == 10
        assert metric("avg") == metric("avg", pre_aggregation=passthrough) == 5
        assert metric("avg", pre_aggregation=total) == 10 / 3
        assert metric("sum", pre_aggregation=total) == metric("sum") == 10
        assert metric("match-rate", pre_aggregation=total) == 4 / 5
        assert metric("count", filters=[{"field": "amount", "operator": "lte", "value": 0}]) == 1
        rule = {"field": "refund", "operator": "between", "value": ["", 0], "side": "right"}
        assert metric("match-rate", relation_filters=[rule]) == .2
        assert metric("count", filters=[rule]) == metric("count", pre_aggregation=passthrough, filters=[rule]) == 1
        alias_rule = {**rule, "field": "paid"}
        for projected in (rule, alias_rule):
            assert metric("count", pre_aggregation=total, filters=[projected]) == 2
            assert metric("sum", pre_aggregation=total, filters=[projected]) == 0
        grouped = build_relationship_query(
            connection, "sales", "refunds", mappings, aggregation="count", pre_aggregation=total,
            filters=[alias_rule], group_fields=[{"side": "right", "field": "paid"}],
        )
        assert grouped["rows"] == [{"右表.paid": 0, "记录数": 2}]
        assert metric("count", pre_aggregation=total, filters=[{**alias_rule, "operator": "empty"}]) == 2
        assert metric("count", pre_aggregation=passthrough, filters=[{**alias_rule, "operator": "empty"}]) == 3

        ensure_relationship_table(connection)
        connection.execute(
            f'''INSERT INTO "{RELATION_TABLE}"
            ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
            VALUES ('refunds', '退款', 'sales', 'refunds', ?, ?, 'left', 1, 10, '2026-01-01', '2026-01-01')''',
            (json.dumps(mappings), json.dumps({"preAggregation": total})),
        )
        detail = {"mode": "detail", "columns": ["k", "paid"], "sort": [{"field": "k", "direction": "asc"}]}
        exported = build_table_query(connection, "sales", {**detail, "limit": 10000})
        assert [row["paid"] for row in exported["rows"]] == [0, 10, "", "", 0]
        detail["filters"] = [alias_rule]
        page = build_table_query(connection, "sales", {**detail, "limit": 1})
        export = build_table_query(connection, "sales", {**detail, "limit": 10000})
        assert page["filteredRows"] == export["filteredRows"] == 2
        assert page["rows"] == export["rows"][:1]
        assert [row["k"] for row in export["rows"]] == ["a", "e"]
        detail["filters"] = [{"field": "paid", "operator": "contains", "value": "10"}]
        assert build_table_query(connection, "sales", detail)["rows"] == [{"k": "b", "paid": 10}]

        saved = upsert_metric_formula_definition(
            connection, table_key="sales", name="销售额", formula_text="SUM([amount])",
        )
        # The synthetic right-only alias matches "10.0" but the source amount is "10".
        search = {"search": "10.0", "columns": ["k"]}
        assert build_table_query(connection, "sales", {**search, "mode": "detail"})["filteredRows"] == 1
        for mode in ("detail", "aggregate"):
            scoped = build_table_query(connection, "sales", {**search, "metricKey": saved["metricKey"], "mode": mode})
            assert scoped["filteredRows"] == 0
    return {"case": "relationship-null-zero-and-range-boundaries"}


def run_projected_measure_case() -> dict:
    from relationship_effect import relationship_effect_page

    with temporary_duckdb_connection() as connection:
        connection.execute("""CREATE TABLE sales AS SELECT * FROM (VALUES
            (101, 100), (102, 200), (103, 300)
        ) t(k, amount)""")
        connection.execute("""CREATE TABLE refunds AS SELECT * FROM (VALUES
            (101, 10, 99, '2026-01-10'), (103, NULL, NULL, '2026-02-27')
        ) t(k, paid, cost, refund_date)""")
        connection.execute("ALTER TABLE refunds ADD COLUMN period VARCHAR")
        connection.execute("UPDATE refunds SET period = refund_date")
        connection.execute("ALTER TABLE refunds ADD COLUMN runtime INTEGER")
        connection.execute("UPDATE refunds SET runtime = CASE WHEN k = 101 THEN 2 ELSE 8 END")
        mappings = [{"leftField": "k", "rightField": "k"}]
        def measure(field, output, aggregation="sum"):
            return {"field": field, "outputField": output, "aggregation": aggregation}

        pre = pre_aggregation(["k"], [
            measure("paid", "value"), measure("paid", "refund_times", "count"),
            measure("paid", "min_date", "min"), measure("cost", "max_time", "max"), measure("cost", "average", "avg"),
            measure("refund_date", "refunded", "none"), measure("paid", "raw_paid", "none"),
            measure("period", "event_date", "none"), measure("period", "event_period", "none"),
            measure("paid", "paid_date", "none"),
            measure("runtime", "duration", "none"),
            measure("paid", "Amount"), measure("paid", "Ä"), measure("cost", "ä"),
        ])
        def metric(field, aggregation="count-distinct", rules=None, projection=pre):
            result = build_relationship_query(
                connection, "sales", "refunds", mappings, aggregation=aggregation,
                measure={"side": "right", "field": field}, filters=rules, pre_aggregation=projection,
            )
            return result["rows"][0][result["metricName"]]

        for outputs in [("refund", "REFUND"), ("refund", "K")]:
            conflict = pre_aggregation(["k"], [measure("paid", outputs[0]), measure("cost", outputs[1])])
            try:
                metric(outputs[1], "sum", projection=conflict)
            except ValueError as error:
                assert "预聚合输出字段重复" in str(error)
            else:
                raise AssertionError(f"Conflicting output or join key: {outputs}")

        ensure_relationship_table(connection)
        connection.execute(
            f'''INSERT INTO "{RELATION_TABLE}"
            ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
            VALUES ('refunds', '退款', 'sales', 'refunds', ?, ?, 'left', 1, 10, '2026-01-01', '2026-01-01')''',
            (json.dumps(mappings), json.dumps({"preAggregation": pre})),
        )
        def detail(columns, filters=None, sort="k"):
            return build_table_query(connection, "sales", {
                "mode": "detail", "columns": ["k", *columns], "filters": filters,
                "sort": [{"field": sort, "direction": "asc"}], "limit": 10000,
            })["rows"]

        rows = detail(["amount", "value", "refund_times", "Ä", "ä"])
        assert [row["value"] for row in rows] == [10, 0, ""]
        assert [row["refund_times"] for row in rows] == [1, 0, 1]
        assert [row["amount"] for row in rows] == [100, 200, 300]
        assert (rows[0]["Ä"], rows[0]["ä"]) == (10, 99)
        sample = build_relationship_preview(connection, "sales", "refunds", mappings, pre_aggregation=pre)
        sample_by_key = {row["左表.k"]: row for row in sample["rows"]}
        outputs = ["value", "refund_times", "min_date", "max_time", "average", "raw_paid", "refunded"]
        for row in detail(outputs):
            assert [sample_by_key[row["k"]]["右表." + field] for field in outputs] == [row[field] for field in outputs]
        relation = {"leftTableKey": "sales", "rightTableKey": "refunds", "fieldMappings": mappings,
                    "relationFilters": [], "preAggregation": pre}
        for group, expected in [("unique", [10, None]), ("missing", [0])]:
            preview = relationship_effect_page(connection, relation, group)
            index = preview["columns"].index({"side": "aggregate", "field": "value"})
            values = [row["values"][index] for row in preview["rows"]]
            assert [float(value) if value is not None else None for value in values] == expected
        try:
            detail(["Amount"])
        except ValueError as error:
            assert "字段不存在" in str(error)
        else:
            raise AssertionError("An external alias cannot read the existing left column")

        assert metric("value") == 2 and metric("raw_paid") == 1
        for field, operator, value, keys in [
            ("value", "equals", 0, [102]), ("value", "empty", "", [103]),
            ("refund_times", "gt", 0, [101, 103]), ("refund_times", "between", ["", 0], [102]),
            ("min_date", "gte", 10, [101]), ("max_time", "between", [90, 100], [101]),
            ("refunded", "lte", "2026-01", [101]), ("refunded", "between", ["2026-02", ""], [103]),
            ("event_date", "between", ["2026-01-01", "2026-01-31"], [101]),
            ("event_period", "gte", "2026-02-01", [103]),
            ("paid_date", "between", ["9", "11"], [101]),
            ("duration", "gte", "5", [103]),
        ]:
            rules = [{"side": "right", "field": field, "operator": operator, "value": value}]
            rows = detail([field], rules, sort=field)
            assert [row["k"] for row in rows] == keys
            assert metric(field, "count", rules) == len(rows)
            assert metric(field, "count-distinct", rules) == len({row[field] for row in rows if row[field] != ""})
    return {"case": "projected-values-names-and-filters"}


def run_batched_field_capability_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE capability_probe AS SELECT CAST(i AS TEXT) AS amount, CAST(i AS TEXT) AS quantity, NULL::TEXT AS empty, CASE WHEN i = 1000 THEN \'NaN\' ELSE CAST(i AS TEXT) END AS mixed FROM range(1001) t(i)')
    connection.execute('CREATE TABLE "表格字段配置" ("数据表键" TEXT, "字段名" TEXT, "字段类型" TEXT)')
    connection.execute('CREATE TABLE "字段语义配置" ("数据表键" TEXT, "字段名" TEXT, "字段角色" TEXT, "分析用途JSON" TEXT)')
    connection.execute('INSERT INTO "表格字段配置" VALUES (\'capability_probe\', \'amount\', \'number\'), (\'capability_probe\', \'amount\', \'text\')')
    fields = ['amount', 'quantity', 'empty', 'mixed', 'unknown']
    expected = {field: relationship_field_calculation_capability(connection, 'capability_probe', field) for field in fields}
    with patch.object(connection, 'execute', wraps=connection.execute) as execute:
        actual = relationship_field_calculation_capabilities(connection, 'capability_probe', fields + ['amount'])
        scans = [call.args[0] for call in execute.call_args_list if 'FROM "capability_probe"' in call.args[0]]
        assert len(scans) == 1, scans
    assert actual == expected
    assert actual['amount']['numeric'] and actual['quantity']['numeric']
    assert actual['empty']['typeLabel'] == '空字段'
    assert '1 条' in actual['mixed']['reason'], 'invalid values beyond samples must still fail'
    assert actual['unknown']['typeLabel'] == '未知字段'
    with patch.object(connection, 'execute', wraps=connection.execute) as execute:
        assert pre_aggregation_field_type_error(connection, 'capability_probe', {'measures': [{'field': 'mixed', 'aggregation': 'none'}]}) == ''
        assert not execute.called, 'passthrough fields do not request numeric validation'
    for fields, first_error in [(['mixed', 'unknown'], 'mixed'), (['unknown', 'mixed'], 'unknown')]:
        error = pre_aggregation_field_type_error(connection, 'capability_probe', {'measures': [{'field': field, 'aggregation': 'sum'} for field in fields]})
        assert f'“{first_error}”' in error, error
    with patch.object(connection, 'execute', wraps=connection.execute) as execute:
        pre_aggregation_field_type_error(connection, 'capability_probe', {'measures': [{'field': 'unknown', 'aggregation': 'sum'}, {'field': 'amount', 'aggregation': 'sum'}]})
        assert not any('FROM "capability_probe"' in call.args[0] for call in execute.call_args_list), 'metadata rejection must not scan later fields'
    connection.execute('INSERT INTO "字段语义配置" VALUES (\'capability_probe\', \'quantity\', \'measure\', \'{"aggregatable":false}\')')
    assert not relationship_field_calculation_capabilities(connection, 'capability_probe', ['quantity'])['quantity']['numeric'], 'metadata changes must be visible immediately'
    connection.execute('UPDATE capability_probe SET quantity = \'invalid\' WHERE quantity = \'1000\'')
    connection.execute('DELETE FROM "字段语义配置"')
    assert '1 条' in relationship_field_calculation_capabilities(connection, 'capability_probe', ['quantity'])['quantity']['reason'], 'data changes must be visible immediately'
    isolated = temporary_duckdb_connection()
    isolated.execute("CREATE TABLE capability_probe AS SELECT 'invalid' AS amount")
    assert not relationship_field_calculation_capability(isolated, 'capability_probe', 'amount')['numeric'], 'same-named tables in another database must not reuse results'
    assert relationship_field_calculation_capability(connection, 'capability_probe', 'amount')['numeric']
    isolated.close()
    connection.close()
    return {'case': 'batched-field-capabilities', 'dataScans': 1, 'checkedRows': 1001}


def run_batched_reconciliation_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE reconcile_left (key TEXT)')
    connection.execute('CREATE TABLE reconcile_right (key TEXT, amount REAL, quantity REAL)')
    connection.executemany('INSERT INTO reconcile_left VALUES (?)', [('k1',), ('k1',), ('k2',), ('missing',), (None,)])
    connection.executemany('INSERT INTO reconcile_right VALUES (?, ?, ?)', [('k1', 10, 1), ('k1', 20, 2), ('k2', 3, 3), ('k3', 7, 4), ('', 11, 5), (None, 13, 6)])
    scope = {'enabled': True, 'measures': [
        {'field': 'amount', 'aggregation': 'sum', 'outputField': 'total_amount'},
        {'field': 'amount', 'aggregation': 'count', 'outputField': 'row_count'},
        {'field': 'quantity', 'aggregation': 'avg', 'outputField': 'avg_quantity'},
        {'field': 'quantity', 'aggregation': 'sum', 'outputField': 'total_quantity'},
    ]}
    mapping = [{'leftField': 'key', 'rightField': 'key'}]
    with patch.object(connection, 'execute', wraps=connection.execute) as execute:
        preview = build_relationship_preview(connection, 'reconcile_left', 'reconcile_right', mapping, pre_aggregation=scope)
        totals_queries = [call.args[0] for call in execute.call_args_list if re.search(r'SELECT COALESCE\(SUM\(CAST\(REPLACE\(NULLIF\(TRIM\(CAST\((?:rs|rr|r)\.', call.args[0])]
        assert len(totals_queries) == 5, totals_queries
    expected = [(64, 40, 40, 33, 63), (6, 4, 4, 3, 5), (21, 10, 10, 6, 9)]
    totals_keys = ['sourceTotal', 'matchableSourceTotal', 'preAggregatedTotal', 'matchedRightTotal', 'joinedTotal']
    reconciliation = preview['metrics']['refundReconciliation']
    assert len(reconciliation) == len(expected), 'average measures must not become sum reconciliation items'
    for item, totals in zip(reconciliation, expected):
        assert tuple(item[key] for key in totals_keys) == totals, item
        source, matchable, aggregated, matched, joined = totals
        assert item['excludedEmptyKeyTotal'] == source - matchable
        assert item['unmatchedRightTotal'] == aggregated - matched
        assert item['preAggregationDifference'] == aggregated - matchable
        assert item['joinedDifference'] == joined - matched
        assert item['duplicateAttributionGroups'] == 1
        assert item['duplicateAttributionTotal'] == joined - matched
    empty_preview = build_relationship_preview(connection, 'reconcile_left', 'reconcile_right', mapping, pre_aggregation=scope,
        relation_filters=[{'side': 'right', 'field': 'key', 'operator': 'equals', 'value': 'absent'}])
    assert all(item[key] == 0 for item in empty_preview['metrics']['refundReconciliation'] for key in totals_keys)
    assert all(item['duplicateAttributionGroups'] == item['duplicateAttributionTotal'] == 0
               for item in empty_preview['metrics']['refundReconciliation'])
    connection.close()
    return {'case': 'batched-reconciliation', 'totalsQueries': 5, 'measures': 4}


def run_left_measure_fanout_case() -> dict:
    with temporary_duckdb_connection() as connection:
        connection.execute("CREATE TABLE sales (order_no TEXT, sku TEXT, paid INT, __SOURCE_ROW INT)")
        connection.execute("INSERT INTO sales VALUES ('A', 'x', 100, 1)")
        connection.execute("CREATE TABLE refunds (order_no TEXT, product TEXT, refund INT, state TEXT)")
        connection.execute("""INSERT INTO refunds VALUES
            ('A','x',10,'ok'), ('A','x',5,'void'), ('A','y',7,'ok'), ('A','z',8,'ok'), ('A','z',8,'ok')""")
        mappings = [{"leftField": "order_no", "rightField": "order_no"}, {"leftField": "sku", "rightField": "product"}]
        scope = [{"side": "right", "field": "state", "operator": "equals", "value": "ok"}]
        args = (connection, "sales", "refunds", mappings)

        def query(aggregation="sum", **options):
            measure = {"side": "left", "field": "paid"} if aggregation in {"sum", "avg"} else None
            return build_relationship_query(*args, measure=measure, aggregation=aggregation, relation_filters=scope, **options)

        def reject(aggregation="sum", **options):
            try:
                query(aggregation, **options)
            except ValueError as error:
                assert "重复匹配" in str(error) and "预聚合" in str(error), error
            else:
                raise AssertionError(f"左表记录不能重复参与 {aggregation} 计算")

        initial = query()
        assert initial["rows"] == [{initial["metricName"]: 100}]
        connection.execute("INSERT INTO refunds VALUES ('A','x',20,'ok')")
        for aggregation in ("sum", "avg", "count", "match-rate"):
            reject(aggregation)
        reject(group_fields=[{"side": "right", "field": "refund"}], minimum_group_count=2, limit=1)
        right = build_relationship_query(*args, aggregation="sum", measure={"side": "right", "field": "refund"},
                                         relation_filters=scope)
        assert right["rows"] == [{right["metricName"]: 30}]

        # Two identical sales are independent. The unmatched B offsets A's extra match in an inner join.
        connection.execute("INSERT INTO sales VALUES ('A','y',50,1), ('A','y',50,1), ('B','x',25,1)")
        reject(join_type="inner")
        reject(filters=[{"side": "left", "field": "sku", "operator": "equals", "value": "x"}])
        same = query(filters=[{"side": "left", "field": "sku", "operator": "equals", "value": "y"}])
        assert same["filteredRows"] == 2 and same["rows"] == [{same["metricName"]: 100}]
        rules = [{"side": "right", "field": "refund", "operator": "lte", "value": 10}]
        filtered = query(filters=rules)
        assert filtered["filteredRows"] == 3 and filtered["rows"] == [{filtered["metricName"]: 200}]
        assert query("match-rate", filters=rules)["rows"] == [{"匹配率": 1., "匹配行数": 3, "分母行数": 3}]
        grouped = query(pre_aggregation=pre_aggregation(["order_no", "product"], [
            {"field": "refund", "aggregation": "sum", "outputField": "total"},
        ]))
        assert grouped["filteredRows"] == 4 and grouped["rows"] == [{grouped["metricName"]: 225}]
    return {"case": "left-measure-fanout", "filteredPaid": 200, "preAggregatedPaid": 225}


def run_duplicate_attribution_case() -> dict:
    connection = temporary_duckdb_connection()
    try:
        connection.execute("CREATE TABLE targets (order_no TEXT, sku TEXT, channel TEXT, paid INT)")
        connection.execute("CREATE TABLE payments (order_no TEXT, product TEXT, amount INT, state TEXT, __source_row INT)")
        connection.execute("""INSERT INTO targets VALUES
            ('A','x','first',1), ('A','y','first',2), ('A','z','first',3),
            ('A','z','second',4), ('B','x','first',5), ('B','x','second',6)""")
        connection.execute("""INSERT INTO payments VALUES
            ('A','x',100,'ok',1), ('A','y',-100,'ok',1), ('A','z',0,'ok',1), ('B','x',50,'void',1)""")
        mappings = [{"leftField": "order_no", "rightField": "order_no"}, {"leftField": "sku", "rightField": "product"}]
        args = (connection, "targets", "payments", mappings)
        relation_filters = [{"side": "right", "field": "state", "operator": "equals", "value": "ok"}]
        scope = pre_aggregation(["order_no", "product"], [
            {"field": "amount", "aggregation": "sum", "outputField": "net"},
        ])

        def preview():
            return build_relationship_preview(*args, relation_filters=relation_filters, pre_aggregation=scope)["metrics"]

        def query(pre=scope, field="amount", **kwargs):
            return build_relationship_query(*args, relation_filters=relation_filters, pre_aggregation=pre,
                                            aggregation="sum", measure={"side": "right", "field": field}, **kwargs)

        initial = preview()
        assert not relationship_validation_issues(initial)
        assert query()["filteredRows"] == 6
        # The saved definition is unchanged, but an append reuses both signed amounts.
        connection.execute("INSERT INTO targets VALUES ('A','x','second',7), ('A','y','second',8)")
        metrics = preview()
        item = metrics["refundReconciliation"][0]
        assert metrics["rowInflationRate"] == 1 and item["joinedDifference"] == 0
        assert item["duplicateAttributionGroups"] == 2 and item["duplicateAttributionTotal"] == 200
        assert any("重复归因" in issue for issue in relationship_validation_issues(metrics))
        count_scope = pre_aggregation(["order_no", "product"], [
            {"field": "amount", "aggregation": "count", "outputField": "payment_count"},
        ])
        passthrough = pre_aggregation(["order_no", "product"], [{"field": "amount", "aggregation": "none"}])
        for pre, field in ((scope, "amount"), (count_scope, "payment_count"), (passthrough, "amount"), (None, "amount")):
            try:
                query(pre, field, group_fields=[{"side": "left", "field": "channel"}], limit=1, minimum_group_count=10)
            except ValueError as error:
                assert "重复归因" in str(error), error
            else:
                raise AssertionError("分组、最低样本数或排名不能隐藏重复归因")
        first = [{"side": "left", "field": "channel", "operator": "equals", "value": "first"}]
        result = query(filters=first, join_type="inner")
        assert result["filteredRows"] == 3 and result["rows"][0][result["metricName"]] == 0
        result = query(filters=[{"side": "right", "field": "product", "operator": "equals", "value": "z"}])
        assert result["filteredRows"] == 2 and result["rows"][0][result["metricName"]] == 0
        left = build_relationship_query(*args, pre_aggregation=scope, relation_filters=relation_filters,
                                        aggregation="sum", measure={"side": "left", "field": "paid"})
        assert left["rows"][0][left["metricName"]] == 36
        rate = build_relationship_query(*args, pre_aggregation=scope, relation_filters=relation_filters, aggregation="match-rate")
        assert rate["rows"][0][rate["metricName"]] == .75
        # Two independent raw payments of the same amount should still be summed.
        connection.execute("INSERT INTO payments VALUES ('A','x',100,'ok',1)")
        raw = query(None, filters=first)
        assert raw["filteredRows"] == 5 and raw["rows"][0][raw["metricName"]] == 100

        # A previously safe dashboard definition must be checked again on every query.
        connection.execute("INSERT INTO targets VALUES ('C','x','first',0), ('C','y','first',0)")
        connection.execute("INSERT INTO payments VALUES ('C','x',10,'ok',1), ('C','y',20,'ok',1)")
        current = [{"side": "left", "field": "order_no", "operator": "equals", "value": "C"}]
        before = query(filters=current)
        assert before["rows"][0][before["metricName"]] == 30
        connection.execute("INSERT INTO targets VALUES ('C','x','second',0)")
        try:
            query(filters=current)
        except ValueError as error:
            assert "重复归因" in str(error)
        else:
            raise AssertionError("追加后不能将同一笔 10 重复累计成 40")
        assert query(filters=current + first)["rows"] == before["rows"]

        def contract_error(check):
            validation = {"status": "validated", "validatedAt": "2026-01-01", "metrics": check}
            return relationship_scope_contract_error(mappings, relation_filters, scope, validation,
                                                     {"order_no", "sku"}, {"order_no", "product", "amount", "state"})

        assert not contract_error(initial)
        legacy = copy.deepcopy(initial)
        legacy_item = legacy["refundReconciliation"][0]
        legacy_item.pop("duplicateAttributionGroups")
        legacy_item.pop("duplicateAttributionTotal")
        assert not contract_error(legacy) and not relationship_validation_issues(legacy)
        for invalid_rate in (float("nan"), float("inf")):
            malformed = {**initial, "rowInflationRate": invalid_rate}
            assert "rowInflationRate" in contract_error(malformed) and relationship_validation_issues(malformed)
        for key, bad_values in (("preAggregationDifference", [float("nan"), float("inf")]),
                                ("joinedDifference", [float("nan"), float("inf")]),
                                ("duplicateAttributionGroups", [True, -1, 1.5, "1"]),
                                ("duplicateAttributionTotal", [False, -1, float("nan"), float("inf"), "1"])):
            for value in bad_values:
                malformed = copy.deepcopy(initial)
                malformed["refundReconciliation"][0][key] = value
                assert key in contract_error(malformed)
        return {"case": "duplicate-attribution", "duplicateGroups": 2, "duplicateTotal": 200}
    finally:
        connection.close()


def run_passthrough_unique_match_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE lookup_left ("row_id" TEXT, "lookup_key" TEXT)')
    connection.execute('CREATE TABLE lookup_right ("lookup_key" TEXT, "label" TEXT, "amount" REAL, "event_date" TEXT)')
    connection.execute('CREATE TABLE numeric_probe ("amount" TEXT)')
    connection.execute('CREATE TABLE numeric_formats ("amount" TEXT)')
    connection.execute('CREATE TABLE "表格字段配置" ("数据表键" TEXT, "字段名" TEXT, "字段类型" TEXT)')
    connection.execute('CREATE TABLE "字段语义配置" ("数据表键" TEXT, "字段名" TEXT, "字段角色" TEXT, "分析用途JSON" TEXT)')
    connection.executemany(
        'INSERT INTO lookup_left VALUES (?, ?)',
        [("a1", "k1"), ("a2", "k1"), ("a3", "k2"), ("a4", "missing")],
    )
    connection.executemany(
        'INSERT INTO lookup_right VALUES (?, ?, ?, ?)',
        [
            ("k1", "标签甲", 10, "2026-07-01"),
            ("k2", "标签乙", 20, "2026-07-02"),
            ("unused", "未匹配重复", 1, "2026-07-03"),
            ("unused", "未匹配重复", 2, "2026-07-04"),
            ("unused-2", "未匹配二", 3, "2026-07-05"),
            ("unused-3", "未匹配三", 4, "2026-07-06"),
        ],
    )
    connection.executemany(
        'INSERT INTO numeric_probe VALUES (?)',
        [(str(value),) for value in range(500)] + [("not-a-number",)],
    )
    connection.executemany(
        'INSERT INTO numeric_formats VALUES (?)',
        [(value,) for value in ("+12.5", ".5", "01.25", "1.", "-3.2e+2", "1,234.56")],
    )
    connection.executemany(
        'INSERT INTO "表格字段配置" VALUES (?, ?, ?)',
        [
            ("lookup_right", "label", "text"),
            ("lookup_right", "amount", "currency"),
            ("lookup_right", "event_date", "date"),
            ("numeric_probe", "amount", "number"),
            ("numeric_formats", "amount", "number"),
        ],
    )
    connection.executemany(
        'INSERT INTO "字段语义配置" VALUES (?, ?, ?, ?)',
        [
            ("lookup_right", "label", "dimension", '{"aggregatable":false}'),
            ("lookup_right", "amount", "measure", '{"aggregatable":true}'),
            ("lookup_right", "event_date", "time", '{"aggregatable":false}'),
        ],
    )
    mappings = [{"leftField": "lookup_key", "rightField": "lookup_key"}]
    passthrough_scope = pre_aggregation(
        ["lookup_key"],
        [{"field": "label", "aggregation": "none", "outputField": "label"}],
    )
    assert parse_pre_aggregation_measure("label:none") == {
        "field": "label",
        "aggregation": "none",
        "outputField": "label",
    }
    assert not relationship_field_calculation_capability(connection, "lookup_right", "label")["numeric"]
    assert not relationship_field_calculation_capability(connection, "lookup_right", "event_date")["numeric"]
    for configured_type in ("number", "numeric", "currency", "percent"):
        connection.execute(
            'UPDATE "表格字段配置" SET "字段类型" = ? WHERE "数据表键" = ? AND "字段名" = ?',
            (configured_type, "lookup_right", "amount"),
        )
        assert relationship_field_calculation_capability(connection, "lookup_right", "amount")["numeric"]
    late_mixed_capability = relationship_field_calculation_capability(connection, "numeric_probe", "amount")
    assert not late_mixed_capability["numeric"]
    assert "1 条" in late_mixed_capability["reason"]
    assert relationship_field_calculation_capability(connection, "numeric_formats", "amount")["numeric"]
    for field, aggregation in (("label", "sum"), ("event_date", "avg")):
        try:
            build_relationship_preview(
                connection,
                "lookup_left",
                "lookup_right",
                mappings,
                join_type="lookup",
                pre_aggregation=pre_aggregation(
                    ["lookup_key"],
                    [{"field": field, "aggregation": aggregation, "outputField": field}],
                ),
            )
        except ValueError as error:
            assert "只能选择“不计算（唯一匹配）”" in str(error)
        else:
            raise AssertionError(f"非数值字段 {field} 不得执行 {aggregation}")
    numeric_preview = build_relationship_preview(
        connection,
        "lookup_left",
        "lookup_right",
        mappings,
        join_type="lookup",
        pre_aggregation=pre_aggregation(
            ["lookup_key"],
            [{"field": "amount", "aggregation": "sum", "outputField": "amount"}],
        ),
    )
    assert numeric_preview["metrics"]["refundReconciliation"][0]["preAggregationDifference"] == 0

    preview = build_relationship_preview(
        connection,
        "lookup_left",
        "lookup_right",
        mappings,
        join_type="lookup",
        pre_aggregation=passthrough_scope,
    )
    metrics = preview["metrics"]
    assert metrics["rightRows"] > metrics["leftRows"] == 4
    assert metrics["leftDuplicateKeyGroups"] == 1
    assert metrics["rightDuplicateKeyGroups"] == 1
    assert metrics["passthroughMeasureCount"] == 1
    assert metrics["passthroughDuplicateMatchedKeyGroups"] == 0
    assert metrics["matchedLeftRows"] == 3
    assert metrics["joinedRows"] == metrics["leftRows"]
    assert metrics["rowInflationRate"] == 1
    assert relationship_validation_issues(metrics) == []
    zero_match_metrics = {**metrics, "matchedLeftRows": 0, "unmatchedLeftRows": metrics["leftRows"], "matchRate": 0}
    assert any("没有匹配到任何左表记录" in issue for issue in relationship_validation_issues(zero_match_metrics))
    empty_left_metrics = {**metrics, "leftRows": 0, "matchedLeftRows": 0, "unmatchedLeftRows": 0}
    assert any("左表暂无可验证记录" in issue for issue in relationship_validation_issues(empty_left_metrics))

    grouped = build_relationship_query(
        connection,
        "lookup_left",
        "lookup_right",
        mappings,
        group_fields=[{"side": "right", "field": "label"}],
        aggregation="count",
        join_type="lookup",
        pre_aggregation=passthrough_scope,
    )
    grouped_values = {row["右表.label"]: row[grouped["metricName"]] for row in grouped["rows"]}
    assert grouped_values == {"标签甲": 2, "标签乙": 1, "": 1}
    distinct_labels = build_relationship_query(
        connection,
        "lookup_left",
        "lookup_right",
        mappings,
        measure={"side": "right", "field": "label"},
        aggregation="count-distinct",
        join_type="lookup",
        pre_aggregation=passthrough_scope,
    )
    assert distinct_labels["rows"][0][distinct_labels["metricName"]] == 2
    try:
        build_relationship_query(
            connection,
            "lookup_left",
            "lookup_right",
            mappings,
            measure={"side": "right", "field": "label"},
            aggregation="sum",
            join_type="lookup",
            pre_aggregation=passthrough_scope,
        )
    except ValueError as error:
        assert "不能执行 sum" in str(error)
    else:
        raise AssertionError("文本透传字段不得再次执行数值聚合")

    ensure_relationship_table(connection)
    ensure_calculated_field_table(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    connection.execute(
        f'''INSERT INTO "{RELATION_TABLE}"
        ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, 'lookup', 1, 10, ?, ?)''',
        (
            "rel_passthrough_unique",
            "唯一匹配原值透传",
            "lookup_left",
            "lookup_right",
            json.dumps(mappings, ensure_ascii=False),
            json.dumps({"preAggregation": passthrough_scope}, ensure_ascii=False),
            timestamp,
            timestamp,
        ),
    )
    invalid_scope = pre_aggregation(
        ["lookup_key"],
        [{"field": "event_date", "aggregation": "sum", "outputField": "bad_date"}],
    )
    connection.execute(
        f'''INSERT INTO "{RELATION_TABLE}"
        ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, 'lookup', 1, 20, ?, ?)''',
        (
            "rel_legacy_invalid_text_aggregate",
            "旧文本错误聚合",
            "lookup_left",
            "lookup_right",
            json.dumps(mappings, ensure_ascii=False),
            json.dumps({"preAggregation": invalid_scope}, ensure_ascii=False),
            timestamp,
            timestamp,
        ),
    )
    default_detail = build_table_query(connection, "lookup_left", {"mode": "detail", "limit": 20})
    assert default_detail["columns"] == ["row_id", "lookup_key"]
    try:
        build_table_query(connection, "lookup_left", {
            "mode": "detail",
            "columns": ["row_id", "bad_date"],
            "limit": 20,
        })
    except ValueError as error:
        assert "只能选择“不计算（唯一匹配）”" in str(error)
    else:
        raise AssertionError("显式读取旧文本聚合字段时必须返回类型错误")
    detail_scope = pre_aggregation(["lookup_key"], [
        *passthrough_scope["measures"],
        {"field": "amount", "aggregation": "none", "outputField": "lookup_amount"},
        {"field": "event_date", "aggregation": "none", "outputField": "lookup_date"},
    ])
    connection.execute(f'UPDATE "{RELATION_TABLE}" SET "关系作用域JSON" = ? WHERE "关系键" = ?',
                       (json.dumps({"preAggregation": detail_scope}), "rel_passthrough_unique"))
    with patch.object(connection, "execute", wraps=connection.execute) as reads:
        detail = build_table_query(connection, "lookup_left", {
            "mode": "detail",
            "columns": ["row_id", "label", "lookup_amount", "lookup_date"],
            "sort": [{"field": "lookup_amount", "direction": "desc"}],
            "limit": 20,
        })
    capability_reads = [call for call in reads.call_args_list if 'SELECT "字段名", "字段类型"' in call.args[0]]
    assert len(capability_reads) == 1, "external passthrough fields must share the capability metadata read"
    assert detail["totalRows"] == metrics["leftRows"]
    assert detail["externalFields"] == ["label", "lookup_amount", "lookup_date"]
    assert detail["rows"][0] == {"row_id": "a3", "label": "标签乙", "lookup_amount": 20, "lookup_date": "2026-07-02"}
    detail_values = {row["row_id"]: row["label"] for row in detail["rows"]}
    assert detail_values == {"a1": "标签甲", "a2": "标签甲", "a3": "标签乙", "a4": ""}

    connection.execute('INSERT INTO lookup_right VALUES (?, ?, ?, ?)', ("k2", "标签乙", 5, "2026-07-07"))
    conflicted_preview = build_relationship_preview(
        connection,
        "lookup_left",
        "lookup_right",
        mappings,
        join_type="lookup",
        pre_aggregation=passthrough_scope,
    )
    conflicted_metrics = conflicted_preview["metrics"]
    assert conflicted_metrics["passthroughDuplicateMatchedKeyGroups"] == 1
    assert conflicted_metrics["joinedRows"] == 5
    assert conflicted_metrics["rowInflationRate"] == 1.25
    assert any("唯一匹配" in issue for issue in relationship_validation_issues(conflicted_metrics))

    try:
        build_relationship_query(
            connection,
            "lookup_left",
            "lookup_right",
            mappings,
            group_fields=[{"side": "right", "field": "label"}],
            aggregation="count",
            join_type="lookup",
            pre_aggregation=passthrough_scope,
        )
    except ValueError as error:
        assert "唯一匹配" in str(error)
    else:
        raise AssertionError("存在匹配右键重复时，关系查询必须拒绝原值透传")

    try:
        build_table_query(connection, "lookup_left", {
            "mode": "detail",
            "columns": ["row_id", "label"],
            "limit": 20,
        })
    except ValueError as error:
        assert "唯一匹配" in str(error)
    else:
        raise AssertionError("存在匹配右键重复时，明细补字段必须拒绝原值透传")
    connection.close()
    return {
        "case": "passthrough-unique-match",
        "leftRows": metrics["leftRows"],
        "rightRows": metrics["rightRows"],
        "conflictGroups": conflicted_metrics["passthroughDuplicateMatchedKeyGroups"],
    }


def run_widget_migration_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE orders ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "channel" TEXT)')
    connection.execute('CREATE TABLE refunds ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "status" TEXT, "product_refund" TEXT, "freight_refund" TEXT, "tax_refund" TEXT)')
    ensure_dashboard_tables(connection)
    current = {
        "relationKey": "rel_composite",
        "leftTableKey": "orders",
        "rightTableKey": "refunds",
        "fieldMappings": COMPOSITE_MAPPINGS,
        "relationFilters": [],
        "preAggregation": pre_aggregation(["order_no", "product_id", "merchant_code"]),
        "joinType": "left",
    }
    widget_config = {
        "dataMode": "relationship",
        "relationship": {
            **current,
            "groupFields": [{"side": "left", "field": "channel"}],
            "measure": {"side": "right", "field": "product_refund"},
            "aggregation": "sum",
        },
        "filters": [],
    }
    timestamp = datetime.now().isoformat(timespec="seconds")
    connection.execute(
        f'''
        INSERT INTO "{DASHBOARD_WIDGET_TABLE}"
        ("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?, ?)
        ''',
        ("default", "widget_relation", "渠道退款额", "bar", "orders", json.dumps(widget_config, ensure_ascii=False), timestamp, timestamp),
    )
    next_relationship = {**current, "relationFilters": SUCCESS_FILTER}
    plan = build_relationship_widget_migration_plan(connection, current, next_relationship)
    assert len(plan) == 1 and plan[0]["compatible"] is True
    migrated = migrate_relationship_widgets(connection, plan, next_relationship, timestamp)
    assert len(migrated) == 1
    saved_config = json.loads(connection.execute(
        f'SELECT "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?',
        ("widget_relation",),
    ).fetchone()[0])
    assert saved_config["relationship"]["relationFilters"] == SUCCESS_FILTER

    incompatible_relationship = {
        **next_relationship,
        "preAggregation": pre_aggregation(
            ["order_no", "product_id", "merchant_code"],
            [{"field": "freight_refund", "aggregation": "sum", "outputField": "freight_refund"}],
        ),
    }
    incompatible_plan = build_relationship_widget_migration_plan(connection, next_relationship, incompatible_relationship)
    assert len(incompatible_plan) == 1 and incompatible_plan[0]["compatible"] is False
    assert "指标字段“product_refund”未包含在新的右表预聚合输出中" in incompatible_plan[0]["issues"]
    before = connection.execute(
        f'SELECT "数据源键", "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?',
        ("widget_relation",),
    ).fetchone()
    try:
        migrate_relationship_widgets(connection, incompatible_plan, incompatible_relationship, timestamp)
        raise AssertionError("incompatible migration should be rejected")
    except ValueError as error:
        assert "不兼容" in str(error)
    after = connection.execute(
        f'SELECT "数据源键", "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?',
        ("widget_relation",),
    ).fetchone()
    assert tuple(before) == tuple(after)

    legacy_relationships = (
        ("legacy-same-scope", {**next_relationship, "relationKey": ""}, 1),
        ("legacy-different-filters", {**current, "relationKey": ""}, 1),
        ("legacy-different-preaggregation", {**incompatible_relationship, "relationKey": ""}, 1),
        ("disabled-legacy", {**next_relationship, "relationKey": ""}, 0),
        ("legacy-numeric-key", {**current, "relationKey": 1.0, "leftTableKey": "different"}, 1),
    )
    connection.executemany(
        f'INSERT INTO "{DASHBOARD_WIDGET_TABLE}" '
        '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间") '
        "VALUES ('default', ?, ?, 'bar', 'orders', ?, ?, ?, ?, ?)",
        [
            (
                key,
                key,
                json.dumps({**widget_config, "relationship": relationship}, ensure_ascii=False),
                enabled,
                index,
                timestamp,
                timestamp,
            )
            for index, (key, relationship, enabled) in enumerate(legacy_relationships, start=1)
        ],
    )
    scope_aware = find_relationship_widget_usage(connection, next_relationship, include_scope=True)
    mapping_only = find_relationship_widget_usage(connection, next_relationship, include_scope=False)
    assert [item["moduleKey"] for item in scope_aware] == ["widget_relation", "legacy-same-scope"]
    assert [item["moduleKey"] for item in mapping_only] == [
        "widget_relation", "legacy-same-scope", "legacy-different-filters", "legacy-different-preaggregation",
    ]
    assert all(item["dashboardName"] == "默认仪表盘" for item in mapping_only)
    other_scope = {**incompatible_relationship, "relationKey": "另一个关系"}
    batch_usage = find_relationship_widget_usage_by_key(
        connection, [current, other_scope, next_relationship], include_scope=True,
    )
    assert batch_usage[next_relationship["relationKey"]] == scope_aware
    assert [item["moduleKey"] for item in batch_usage["另一个关系"]] == ["legacy-different-preaggregation"]
    batch_usage = find_relationship_widget_usage_by_key(connection, [other_scope, next_relationship], include_scope=False)
    assert batch_usage[other_scope["relationKey"]] == batch_usage[next_relationship["relationKey"]] == mapping_only
    numeric_keys = [{**current, "relationKey": 1}, {**current, "relationKey": 1.0}]
    batch_usage = find_relationship_widget_usage_by_key(connection, numeric_keys, include_scope=True)
    assert batch_usage[1] == find_relationship_widget_usage(connection, numeric_keys[1], include_scope=True)
    assert any(item["moduleKey"] == "legacy-numeric-key" for item in batch_usage[1])

    changed_relationship = {**next_relationship, "relationKey": "rel_retargeted"}
    stale_plan = build_relationship_widget_migration_plan(connection, next_relationship, changed_relationship)
    assert [item["moduleKey"] for item in stale_plan] == ["widget_relation", "legacy-same-scope"]
    assert all(item["compatible"] for item in stale_plan), stale_plan
    connection.commit()
    widget_query = f'SELECT "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?'
    widget_state = connection.execute(widget_query, ("widget_relation",)).fetchone()[0]
    disappeared_widget = "legacy-same-scope"
    connection.execute(
        f'DELETE FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?', (disappeared_widget,),
    )
    try:
        migrate_relationship_widgets(connection, stale_plan, changed_relationship, timestamp)
        raise AssertionError("migration plan should reject a missing widget")
    except ValueError as error:
        assert str(error) == f"待迁移组件不存在：{disappeared_widget}", str(error)
    changed_state = connection.execute(widget_query, ("widget_relation",)).fetchone()[0]
    assert json.loads(changed_state)["relationship"]["relationKey"] == "rel_retargeted"
    connection.rollback()
    assert connection.execute(widget_query, ("widget_relation",)).fetchone()[0] == widget_state
    assert connection.execute(widget_query, (disappeared_widget,)).fetchone() is not None
    # A stored widget uses the projected column names, even when the raw
    # table does not have columns with those names.
    projection = pre_aggregation(["order_no", "product_id", "merchant_code"], [
        {"field": "product_refund", "aggregation": "sum", "outputField": "total"},
        {"field": "freight_refund", "aggregation": "sum", "outputField": "freight"},
    ])
    projected = {**next_relationship, "preAggregation": projection}
    saved_config["relationship"].update(preAggregation=projection,
        groupFields=[{"side": "right", "field": "freight"}], measure={"side": "right", "field": "total"})
    def can_migrate(group, metric):
        saved_config["relationship"]["groupFields"][0]["field"] = group
        saved_config["relationship"]["measure"]["field"] = metric
        connection.execute(f'UPDATE "{DASHBOARD_WIDGET_TABLE}" SET "配置JSON" = ? WHERE "模块键" = ?',
                           (json.dumps(saved_config), "widget_relation"))
        return build_relationship_widget_migration_plan(connection, projected, projected)[0]["compatible"]

    assert can_migrate("freight", "total")
    assert can_migrate("freight", "product_refund")
    connection.execute("INSERT INTO refunds VALUES ('a', 'b', 'c', 'done', '4', '2', '1')")
    # Editing a field keeps its custom output name, even for a text passthrough.
    replacement = copy.deepcopy(projected)
    output = replacement["preAggregation"]["measures"][0]
    output.update(field="status", aggregation="none")
    for aggregation in ("sum", "avg", "min", "max", "count-distinct", "count"):
        saved_config["relationship"].update(aggregation=aggregation, measure={"side": "right", "field": "total"})
        connection.execute(f'UPDATE "{DASHBOARD_WIDGET_TABLE}" SET "配置JSON" = ? WHERE "模块键" = ?',
                           (json.dumps(saved_config), "widget_relation"))
        check = build_relationship_widget_migration_plan(connection, projected, replacement)[0]
        assert check["compatible"] == (aggregation in ("count-distinct", "count")), check
        if not check["compatible"]:
            assert "status" in check["issues"][0] and "total" in check["issues"][0]
    saved_config["relationship"]["aggregation"] = "sum"
    assert can_migrate("freight", "total")
    output.update(field="product_refund")
    assert build_relationship_widget_migration_plan(connection, projected, replacement)[0]["compatible"]
    assert not can_migrate("freight_refund", "total")
    projection["measures"].append({"field": "product_refund", "aggregation": "avg", "outputField": "average"})
    assert not can_migrate("freight", "product_refund")
    saved_config["relationship"].update(aggregation="match-rate", measure=None)
    connection.execute(f'UPDATE "{DASHBOARD_WIDGET_TABLE}" SET "配置JSON" = ? WHERE "模块键" = ?',
                       (json.dumps(saved_config), "widget_relation"))
    for join in ("left", "inner", "lookup"):
        proposal = {**projected, "joinType": join}
        assert build_relationship_widget_migration_plan(connection, projected, proposal)[0]["compatible"] == (join == "left")
    connection.close()
    return {"case": "widget-migration", "migrated": len(migrated), "rejected": 1}


def run_external_detail_fields_case() -> dict:
    from relationship_tools import load_relationships
    from view_edits import annotate_view_targets

    connection = temporary_duckdb_connection()
    connection.execute('CREATE TABLE orders_detail ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "channel" TEXT, "达人ID" TEXT)')
    connection.execute('CREATE TABLE refunds_detail ("order_no" TEXT, "product_id" TEXT, "merchant_code" TEXT, "status" TEXT, "product_refund" TEXT, "freight_refund" TEXT, "tax_refund" TEXT)')
    connection.execute('CREATE TABLE "达人映射" ("达人ID" TEXT, "达人昵称" TEXT)')
    connection.executemany(
        'INSERT INTO orders_detail VALUES (?, ?, ?, ?, ?)',
        [
            ("o1", "p1", "m1", "live", "talent-1"),
            ("o2", "p2", "m1", "store", "talent-2"),
            ("o3", "p3", "m1", "live", "talent-1"),
            ("o4", "p4", "m1", "store", "talent-missing"),
        ],
    )
    connection.executemany(
        'INSERT INTO "达人映射" VALUES (?, ?)',
        [("talent-1", "主播甲"), ("talent-2", "主播乙")],
    )
    connection.executemany(
        'INSERT INTO refunds_detail VALUES (?, ?, ?, ?, ?, ?, ?)',
        [
            ("o1", "p1", "m1", "退款成功", "10", "2", "1"),
            ("o1", "p1", "m1", "退款成功", "5", "1", "0"),
            ("o2", "p2", "m1", "待退款", "20", "4", "2"),
            ("o3", "p3", "m1", "退款成功", "7", "0", "0"),
        ],
    )
    ensure_relationship_table(connection)
    ensure_calculated_field_table(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    connection.execute(
        f'''INSERT INTO "{CALCULATED_FIELD_TABLE}"
        ("字段键", "数据表键", "字段名", "显示名", "公式类型", "值类型", "依赖字段JSON", "启用", "来源", "Agent可管理", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, 'text', ?, 1, 'agent', 1, ?, ?)''',
        (
            "orders_detail_talent_nickname",
            "orders_detail",
            "主播名称",
            "主播名称",
            TALENT_NICKNAME_LOOKUP_FORMULA,
            json.dumps({"talentIdField": "达人ID"}, ensure_ascii=False),
            timestamp,
            timestamp,
        ),
    )
    scope = {
        "relationFilters": SUCCESS_FILTER,
        "preAggregation": pre_aggregation(["order_no", "product_id", "merchant_code"]),
    }
    connection.execute(
        f'''INSERT INTO "{RELATION_TABLE}"
        ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, 'left', 1, 10, ?, ?)''',
        (
            "rel_external_detail",
            "订单退款外部字段",
            "orders_detail",
            "refunds_detail",
            json.dumps(COMPOSITE_MAPPINGS, ensure_ascii=False),
            json.dumps(scope, ensure_ascii=False),
            timestamp,
            timestamp,
        ),
    )
    result = build_table_query(connection, "orders_detail", {
        "mode": "detail",
        "columns": ["order_no", "channel", "product_refund", "freight_refund", "tax_refund", "主播名称"],
        "sort": [{"field": "product_refund", "direction": "desc"}],
        "limit": 20,
    })
    assert result["totalRows"] == 4
    assert result["filteredRows"] == 4
    assert result["externalFields"] == ["product_refund", "freight_refund", "tax_refund"]
    values = {row["order_no"]: row for row in result["rows"]}
    assert values["o1"]["product_refund"] == 15.0
    assert values["o1"]["freight_refund"] == 3.0
    assert values["o1"]["tax_refund"] == 1.0
    assert values["o1"]["主播名称"] == "主播甲"
    assert values["o2"]["主播名称"] == "主播乙"
    assert values["o4"]["主播名称"] == ""
    assert values["o2"]["product_refund"] == 0
    assert values["o3"]["product_refund"] == 7.0
    filtered = build_table_query(connection, "orders_detail", {
        "mode": "detail",
        "columns": ["order_no", "product_refund"],
        "filters": [{"field": "product_refund", "operator": "gt", "value": 0, "enabled": True}],
        "sort": [{"field": "product_refund", "direction": "desc"}],
    })
    assert filtered["filteredRows"] == 2
    assert [row["order_no"] for row in filtered["rows"]] == ["o1", "o3"]
    # Legacy dictionary filters turn 0 and false into nonempty search strings.
    # An enabled filter or sort can depend on a field hidden from the view.
    configs = {
        "zero": {"filters": {"product_refund": 0}},
        "false": {"filters": {"freight_refund": False}},
        "disabled": {"filters": {"product_refund": {"enabled": False}}},
        "blank": {"filters": {"tax_refund": "  "}},
        "filter": {"filters": [{"field": " tax_refund ", "operator": "empty"}]},
        "sort": {"sort": {"key": " freight_refund "}},
    }
    views = [{"id": i, "viewKey": key, "name": key, "tagName": "", "sort": i,
              "moduleKey": "orders", "tableKey": "orders_detail", "config": {"columns": ["order_no"], **args}}
             for i, (key, args) in enumerate(configs.items())]
    models = load_relationships(connection)
    payload = {"config": {"tableViews": views, "navigation": [], "relationships": models},
               "tableColumns": {"orders_detail": ["order_no", "product_id", "merchant_code", "channel", "达人ID"],
                                "refunds_detail": ["order_no", "product_id", "merchant_code", "status", *result["externalFields"]]}}
    annotate_view_targets(connection, payload)
    assert {v["viewKey"]: v["fields"] for v in models[0]["dependentViews"]} == {
        "zero": ["product_refund"], "false": ["freight_refund"], "filter": ["tax_refund"], "sort": ["freight_refund"],
    }
    connection.close()
    return {"case": "external-detail-fields", "rows": result["totalRows"], "matched": filtered["filteredRows"], "calculated": "主播名称"}


def run_cli_relationship_widget_update_case() -> dict:
    root = Path(__file__).resolve().parents[1]
    with temporary_directory("abcd-relation-widget-cli-") as temporary:
        database = Path(temporary) / "workspace.duckdb"
        create_regression_database(database)
        with workspace_database(
            duckdb_descriptor(database),
            purpose="relationship-widget-cli-fixture",
            project_root=ROOT,
        ) as connection:
            connection.execute('CREATE TABLE "cli_left" ("order_no" TEXT)')
            connection.execute('CREATE TABLE "cli_right" ("order_no" TEXT)')
            register_navigation_tables(
                connection,
                [
                    ("module_cli_left", "CLI 左表", "cli_left"),
                    ("module_cli_right", "CLI 右表", "cli_right"),
                ],
            )
            ensure_dashboard_tables(connection)
            config = {
                "schemaVersion": 1,
                "dataMode": "relationship",
                "relationship": {
                    "leftTableKey": "cli_left",
                    "rightTableKey": "cli_right",
                    "fieldMappings": [{"leftField": "order_no", "rightField": "order_no"}],
                    "joinType": "left",
                    "groupFields": [],
                    "measure": None,
                    "aggregation": "count",
                },
            }
            timestamp = datetime.now().isoformat(timespec="seconds")
            connection.execute(
                f'''
                INSERT INTO "{DASHBOARD_WIDGET_TABLE}"
                ("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间")
                VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?, ?)
                ''',
                ("default", "widget_relation_cli", "匹配率", "metric", "cli_left", json.dumps(config, ensure_ascii=False), timestamp, timestamp),
            )
            connection.commit()
        subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(root / "bi_cli.py"),
                "--db",
                str(database),
                "--json",
                "set-widget",
                "widget_relation_cli",
                "--agg",
                "match-rate",
            ],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        with workspace_database(
            duckdb_descriptor(database),
            read_only=True,
            purpose="relationship-widget-cli-assertion",
            project_root=ROOT,
        ) as connection:
            saved = json.loads(connection.execute(
                f'SELECT "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?',
                ("widget_relation_cli",),
            ).fetchone()[0])
        assert saved["relationship"]["aggregation"] == "match-rate"
        assert "aggregation" not in saved
    return {"case": "cli-relationship-widget-update", "aggregation": "match-rate"}


def run_cli_relationship_minimum_case() -> dict:
    with temporary_directory("abcd-relation-minimum-") as temporary:
        project = Path(temporary)
        database = project / DEFAULT_WORKSPACE_DATABASE_PATH
        control = project / "control.sqlite"
        create_talent_workspace_database(database)
        load_workspace_registry(project, control)
        with workspace_database(duckdb_descriptor(database), project_root=ROOT) as connection:
            upsert_dashboard_config(connection, "default", '{"name":"默认看板"}', "2026-01-01T00:00:00")
            connection.execute("""INSERT INTO "table_1" VALUES ('1','甲',1), ('2','乙',2), ('2','乙',3)""")
            connection.execute("""INSERT INTO "达人映射" VALUES ('1','甲'), ('2','乙')""")
            connection.commit()
        argv = ["bi_cli.py", "--workspace", "main", "--json", "add-relationship-widget",
                "--left-table", "table_1", "--right-table", "达人映射", "--map", "达人ID",
                "--group", "left:达人ID", "--agg", "match-rate", "--minimum-group-count", "2",
                "--id", "threshold", "--request-key", "cli-group-minimum"]
        output = io.StringIO()
        loader = runtime_dependencies.load_runtime_dependency
        with (
            patch.object(bi_cli, "ROOT", project), patch.object(bi_cli, "DB_PATH", control),
            patch.object(runtime_dependencies, "load_runtime_dependency", side_effect=lambda name, project_root=None: loader(name, ROOT)),
            patch.object(sys, "argv", argv), redirect_stdout(output),
        ):
            bi_cli.main()
        rows = json.loads(output.getvalue())["rows"]
        assert len(rows) == 1 and rows[0]["分母行数"] == 2, rows
        with workspace_database(duckdb_descriptor(database), project_root=ROOT, read_only=True) as connection:
            config, = connection.execute(
                f'SELECT "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?', ("threshold",)
            ).fetchone()
            assert json.loads(config)["relationship"]["minimumGroupCount"] == 2
    return {"case": "cli-relationship-minimum"}


def run_cli_relationship_widget_link_case() -> dict:
    with temporary_directory("abcd-relation-link-cli-") as temporary:
        project = Path(temporary)
        database = project / DEFAULT_WORKSPACE_DATABASE_PATH
        control = project / "control.sqlite"
        create_talent_workspace_database(database)
        load_workspace_registry(project, control)
        timestamp = "2026-01-01T00:00:00"
        relation = {
            "relationKey": "rel_legacy", "name": "达人关联", "leftTableKey": "table_1", "rightTableKey": "达人映射",
            "joinType": "lookup", "fieldMappings": [{"leftField": "达人ID", "rightField": "达人ID"}],
            "relationFilters": [], "preAggregation": None, "validation": None, "enabled": True,
        }
        legacy_filters = [{"side": "right", "field": "达人昵称", "operator": "equals", "value": "旧昵称"}]
        raw_config = json.dumps({"dataMode": "relationship", "relationship": {
            **relation, "relationKey": "", "relationFilters": legacy_filters,
        }}, ensure_ascii=False)
        with workspace_database(duckdb_descriptor(database), project_root=ROOT) as connection:
            persist_relationship(connection, relation, sort=10, created_at=timestamp, timestamp=timestamp)
            upsert_dashboard_config(connection, "default", '{"name":"默认看板"}', timestamp)
            upsert_dashboard_config(connection, "", '{"name":"旧看板名称"}', timestamp)
            for key in ("other", "third", "idle"):
                upsert_dashboard_config(connection, key, json.dumps({"name": key}), timestamp)
            connection.execute(f'ALTER TABLE "{DASHBOARD_WIDGET_TABLE}" ALTER COLUMN "启用" DROP NOT NULL')
            for dashboard, widget, enabled in (
                ("default", "legacy", None), ("default", "disabled", 0),
                ("other", "outside", 1), ("other", "second", 1), ("third", "last", 1),
            ):
                insert_dashboard_widget(connection, (
                    dashboard, widget, widget, "metric", "table_1", raw_config, enabled, 10, timestamp, timestamp,
                ))
            connection.commit()

        def run_link(*options: str) -> dict:
            output = io.StringIO()
            argv = ["bi_cli.py", "--workspace", "main", "--json", "link-relationship-widgets", *options]
            with patch.object(sys, "argv", argv), redirect_stdout(output):
                bi_cli.main()
            return json.loads(output.getvalue())

        before = config_snapshot(database)
        reader_name = "_read_enabled_relationship_widget_configs"
        reader = getattr(dashboard_widget_catalog, reader_name, None)
        repository_loader = runtime_dependencies.load_runtime_dependency
        with (
            patch.object(bi_cli, "ROOT", project),
            patch.object(bi_cli, "DB_PATH", control),
            patch.object(runtime_dependencies, "load_runtime_dependency", side_effect=lambda name, project_root=None: repository_loader(name, ROOT)),
            patch.object(dashboard_widget_catalog, reader_name, create=True, wraps=reader) as widget_reads,
        ):
            single = ("--dashboard", "default", "--relationship", "rel_legacy")
            preview = run_link(*single)
            assert preview["dryRun"] and preview["scannedRelationshipWidgets"] == 1 and preview["updatedWidgets"] == 0
            assert [(item["moduleKey"], item["dashboardName"], item["nextRelationKey"]) for item in preview["matches"]] == [
                ("legacy", "旧看板名称", "rel_legacy"),
            ]
            assert config_snapshot(database) == before
            widget_reads.assert_called_once()
            assert widget_reads.call_args.args[1] == "default"
            applied = run_link(*single, "--yes", "--request-key", "cli-link-legacy-widget")
            replay = run_link(*single, "--yes", "--request-key", "cli-link-legacy-widget")
            with workspace_database(duckdb_descriptor(database), project_root=ROOT, read_only=True) as connection:
                saved = dict(connection.execute(f'SELECT "模块键", "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}"').fetchall())
            batch = run_link("--yes", "--request-key", "cli-link-all")
            repeated = run_link("--yes", "--request-key", "cli-link-all")
            empty = run_link("--dashboard", "idle", "--yes", "--request-key", "cli-link-none")
        assert applied["updatedWidgets"] == 1 and not applied["audit"]["replayed"]
        assert replay["updatedWidgets"] == 0 and replay["audit"]["replayed"]
        assert replay["audit"]["eventKey"] == applied["audit"]["eventKey"]
        assert saved["disabled"] == saved["outside"] == raw_config
        assert json.loads(saved["legacy"])["relationship"] == {
            **relation, "relationName": "达人关联", "relationFilters": legacy_filters,
        }
        assert batch["updatedWidgets"] == 3 and not batch["audit"]["replayed"]
        assert repeated["updatedWidgets"] == 0 and repeated["audit"]["replayed"]
        assert repeated["audit"]["eventKey"] == batch["audit"]["eventKey"]
        assert empty["updatedWidgets"] == 0 and not empty["audit"]["replayed"]
        with workspace_database(duckdb_descriptor(database), project_root=ROOT, read_only=True) as connection:
            versions = connection.execute(
                f'SELECT "仪表盘键", "操作记录键", "配置快照JSON" FROM "{product_hardening.DASHBOARD_VERSION_TABLE}" '
                'WHERE "来源" = \'cli\' ORDER BY "仪表盘键"'
            ).fetchall()
            assert [(key, request) for key, request, _ in versions] == [
                ("default", "cli-link-legacy-widget"), ("other", "cli-link-all"), ("third", "cli-link-all"),
            ]
            for key, _, snapshot in versions:
                assert json.loads(snapshot) == product_hardening.dashboard_snapshot(connection, key)
    return {"case": "cli-relationship-widget-link", "updated": applied["updatedWidgets"], "replayed": True}


def run_cli_relationship_preview_case() -> dict:
    root = Path(__file__).resolve().parents[1]
    with temporary_directory("abcd-relation-preview-cli-") as temporary:
        database = Path(temporary) / "workspace.duckdb"
        create_regression_database(database)
        with workspace_database(
            duckdb_descriptor(database),
            purpose="relationship-preview-cli-fixture",
            project_root=ROOT,
        ) as connection:
            connection.execute('CREATE TABLE "cli_left" ("order_no" TEXT, "modified" TEXT)')
            connection.execute('CREATE TABLE "cli_right" ("order_no" TEXT)')
            register_navigation_tables(
                connection,
                [
                    ("module_cli_left", "CLI 左表", "cli_left"),
                    ("module_cli_right", "CLI 右表", "cli_right"),
                ],
            )
            connection.executemany(
                'INSERT INTO "cli_left" VALUES (?, ?)',
                [
                    ("o1", "2026-06-10 12:00:00"),
                    ("o2", "2026-06-15 23:59:59"),
                    ("o3", "2026-07-01 00:00:00"),
                ],
            )
            connection.executemany('INSERT INTO "cli_right" VALUES (?)', [("o1",), ("o1",), ("o2",), ("o9",)])
            connection.commit()
        completed = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(root / "bi_cli.py"),
                "--db",
                str(database),
                "--json",
                "preview-relationship",
                "--left-table",
                "cli_left",
                "--right-table",
                "cli_right",
                "--map",
                "order_no:order_no",
                "--limit",
                "10",
            ],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        payload = json.loads(completed.stdout)
        metrics = payload["metrics"]
        assert metrics["leftRows"] == 3
        assert metrics["rightRows"] == 4
        assert metrics["matchedLeftRows"] == 2
        assert metrics["joinedRows"] == 4
        assert metrics["rowInflationRate"] == 4 / 3

        equals_completed = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(root / "bi_cli.py"),
                "--db",
                str(database),
                "--json",
                "query",
                "--table",
                "cli_left",
                "--measure",
                "order_no",
                "--agg",
                "count-distinct",
                "--filter",
                "order_no:equals:o1",
            ],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        equals_payload = json.loads(equals_completed.stdout)
        assert equals_payload["rows"][0][equals_payload["metricName"]] == 1

        date_completed = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(root / "bi_cli.py"),
                "--db",
                str(database),
                "--json",
                "query-relationship",
                "--left-table",
                "cli_left",
                "--right-table",
                "cli_right",
                "--map",
                "order_no:order_no",
                "--measure",
                "right:order_no",
                "--agg",
                "count-distinct",
                "--filter",
                "left:modified:between:2026-06-01,2026-06-15",
            ],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        date_payload = json.loads(date_completed.stdout)
        assert date_payload["rows"][0][date_payload["metricName"]] == 2

        table_date_completed = subprocess.run(
            [
                sys.executable, "-X", "utf8", str(root / "bi_cli.py"), "--db", str(database), "--json",
                "query-table", "--table", "cli_left", "--column", "order_no", "--sort", "order_no:asc",
                "--filter", "modified:between:2026-06-01,2026-06-15",
            ],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        table_rows = json.loads(table_date_completed.stdout)["tableQuery"]["rows"]
        assert table_rows == [{"order_no": "o1"}, {"order_no": "o2"}], table_rows
    return {
        "case": "cli-relationship-preview",
        "joinedRows": metrics["joinedRows"],
        "equalsFilter": 1,
        "dateRangeFilter": 2,
    }


def run_cli_talent_relationship_add_case() -> dict:
    root = Path(__file__).resolve().parents[1]
    with temporary_directory("abcd-talent-relation-cli-") as temporary:
        database = Path(temporary) / "workspace.duckdb"
        create_talent_workspace_database(database)
        provenance_default = '{"packKey":"fixture-default","appliedAt":"fixture-origin"}'
        with workspace_database(
            duckdb_descriptor(database), purpose="talent-relationship-cli-provenance-default", project_root=ROOT,
        ) as connection:
            connection.execute(
                f"""ALTER TABLE "{RELATION_TABLE}" ALTER COLUMN "领域增强来源JSON" SET DEFAULT '{provenance_default}'"""
            )
            connection.commit()
        base_command = [
            sys.executable,
            "-X",
            "utf8",
            str(root / "bi_cli.py"),
            "--db",
            str(database),
            "--json",
            "add-relationship",
            "--left-table",
            "table_1",
            "--right-table",
            "达人映射",
            "--join-type",
            "lookup",
        ]
        rejected = subprocess.run(
            [*base_command, "--id", "rel_cli_talent_bad", "--map", "达人ID:达人昵称"],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert rejected.returncode == 2, (rejected.stdout, rejected.stderr)
        assert "只能使用 达人ID" in rejected.stderr, rejected.stderr
        with workspace_database(
            duckdb_descriptor(database),
            read_only=True,
            purpose="talent-relationship-cli-rejected-assertion",
            project_root=ROOT,
        ) as connection:
            rejected_count = connection.execute(
                f'SELECT COUNT(*) FROM "{RELATION_TABLE}" WHERE "关系键" = ?',
                ("rel_cli_talent_bad",),
            ).fetchone()[0]
        assert rejected_count == 0

        accepted = subprocess.run(
            [*base_command, "--id", "rel_cli_talent_ok", "--map", "达人ID:达人ID"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        accepted_payload = json.loads(accepted.stdout)
        assert accepted_payload["addedRelationship"] == "rel_cli_talent_ok"
        with workspace_database(
            duckdb_descriptor(database),
            read_only=True,
            purpose="talent-relationship-cli-accepted-assertion",
            project_root=ROOT,
        ) as connection:
            saved = connection.execute(
                f'SELECT "字段映射JSON", "关系作用域JSON", "领域增强来源JSON" FROM "{RELATION_TABLE}" WHERE "关系键" = ?',
                ("rel_cli_talent_ok",),
            ).fetchone()
        assert saved is not None
        assert json.loads(saved[0]) == [{"leftField": "达人ID", "rightField": "达人ID"}]
        assert saved[1] == '{"relationFilters":[],"preAggregation":null,"validation":null}'
        assert saved[2] == provenance_default

        # A legacy widget can use the same mapping with a different right-side filter.
        # CLI deletion must still require confirmation and preserve that widget's config.
        raw_config = json.dumps({"dataMode": "relationship", "relationship": {
            "leftTableKey": "table_1", "rightTableKey": "达人映射", "joinType": "lookup",
            "fieldMappings": json.loads(saved[0]),
            "relationFilters": [{"side": "right", "field": "达人昵称", "operator": "equals", "value": "合成昵称"}],
        }}, ensure_ascii=False)
        timestamp = "2026-01-01T00:00:00"
        with workspace_database(duckdb_descriptor(database), project_root=ROOT) as connection:
            insert_dashboard_widget(connection, (
                "default", "legacy", "达人统计", "metric", "table_1", raw_config, 1, 10, timestamp, timestamp,
            ))
            connection.commit()

        def remove(*options: str) -> subprocess.CompletedProcess:
            return subprocess.run(
                [sys.executable, "-X", "utf8", str(root / "bi_cli.py"), "--db", str(database), "--json",
                 "remove-relationship", "rel_cli_talent_ok", "--yes", *options],
                cwd=root, capture_output=True, text=True, encoding="utf-8",
            )

        blocked = remove()
        assert blocked.returncode == 2 and "达人统计" in blocked.stderr and "--force" in blocked.stderr, blocked
        forced = ("--force", "--request-key", "remove-talent-fixture")
        result = remove(*forced)
        assert result.returncode == 0, result
        removed = json.loads(result.stdout)
        assert [w["moduleKey"] for w in removed["affectedWidgets"]] == ["legacy"]
        replay = json.loads(remove(*forced).stdout)
        assert replay["audit"]["replayed"] and replay["audit"]["eventKey"] == removed["audit"]["eventKey"]
        with workspace_database(duckdb_descriptor(database), read_only=True, project_root=ROOT) as connection:
            assert load_relationship(connection, "rel_cli_talent_ok") is None
            assert connection.execute(
                f'SELECT "配置JSON" FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "模块键" = ?', ("legacy",),
            ).fetchone()[0] == raw_config
    return {
        "case": "cli-talent-relationship-add",
        "rejected": "达人ID:达人昵称",
        "accepted": "达人ID:达人ID",
    }


def run_relationship_reference_uniqueness_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute(
        '''
        CREATE TABLE "应用导航" (
            "id" INTEGER PRIMARY KEY,
            "模块键" TEXT,
            "模块名称" TEXT,
            "模块类型" TEXT,
            "数据表键" TEXT,
            "排序" INTEGER
        )
        '''
    )
    connection.execute('CREATE TABLE "table_1" ("达人ID" TEXT)')
    connection.execute('CREATE TABLE "达人映射" ("达人ID" TEXT, "达人昵称" TEXT)')
    connection.execute(
        'INSERT INTO "应用导航" VALUES (1, ?, ?, ?, ?, 10)',
        ("module_1", "业务表", "table", "table_1"),
    )
    mappings = [{"leftField": "达人ID", "rightField": "达人ID"}]

    assert table_has_unique_key(connection, "达人映射", ("达人ID",)) is False
    no_constraint_error = relationship_reference_contract_error(
        connection,
        "table_1",
        "达人映射",
        mappings,
    )
    assert "缺少唯一约束" in no_constraint_error, no_constraint_error

    connection.execute('CREATE UNIQUE INDEX "idx_talent_id_exact" ON "达人映射" ("达人ID")')
    assert table_has_unique_key(connection, "达人映射", ("达人ID",)) is True
    exact_constraint_error = relationship_reference_contract_error(
        connection,
        "table_1",
        "达人映射",
        mappings,
    )
    assert exact_constraint_error == "", exact_constraint_error
    connection.close()
    return {
        "case": "relationship-reference-uniqueness",
        "rejected": ["missing"],
        "accepted": "exact",
    }


def run_cli_apply_config_rollback_case() -> dict:
    root = Path(__file__).resolve().parents[1]
    with temporary_directory("abcd-relation-config-apply-") as temporary:
        temporary_path = Path(temporary)
        database = temporary_path / "workspace.duckdb"
        config_path = temporary_path / "metadata-config.json"
        create_talent_workspace_database(database)
        subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(root / "bi_cli.py"),
                "--db",
                str(database),
                "--json",
                "export-config",
                str(config_path),
            ],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        before = config_snapshot(database)
        config = json.loads(config_path.read_text(encoding="utf-8"))
        navigation_rows = config["tables"]["应用导航"]
        assert len(navigation_rows) == 1, navigation_rows
        navigation_rows[0]["模块名称"] = "ROLLBACK_SENTINEL"
        timestamp = datetime.now().isoformat(timespec="seconds")
        config["tables"][RELATION_TABLE] = [{
            "关系键": "rel_apply_bad_key",
            "关系名称": "配置导入非法达人关系",
            "左数据表键": "table_1",
            "右数据表键": "达人映射",
            "字段映射JSON": json.dumps(
                [{"leftField": "达人ID", "rightField": "达人昵称"}],
                ensure_ascii=False,
            ),
            "关系作用域JSON": "{}",
            "连接类型": "lookup",
            "启用": 1,
            "排序": 10,
            "创建时间": timestamp,
            "更新时间": timestamp,
        }]
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        applied = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(root / "bi_cli.py"),
                "--db",
                str(database),
                "--json",
                "apply-config",
                str(config_path),
                "--yes",
            ],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert applied.returncode == 2, (applied.stdout, applied.stderr)
        assert "只能使用 达人ID" in applied.stderr, applied.stderr
        after = config_snapshot(database)
        assert after == before
        with workspace_database(
            duckdb_descriptor(database),
            read_only=True,
            purpose="relationship-config-rollback-assertion",
            project_root=ROOT,
        ) as connection:
            sentinel_count = connection.execute(
                'SELECT COUNT(*) FROM "应用导航" WHERE "模块名称" = ?',
                ("ROLLBACK_SENTINEL",),
            ).fetchone()[0]
            rejected_relation_count = connection.execute(
                f'SELECT COUNT(*) FROM "{RELATION_TABLE}" WHERE "关系键" = ?',
                ("rel_apply_bad_key",),
            ).fetchone()[0]
        assert sentinel_count == 0
        assert rejected_relation_count == 0
        backups = [
            path for path in temporary_path.glob("workspace.duckdb.bak_cli_*")
            if not path.name.endswith(".manifest.json")
        ]
        assert len(backups) == 1, backups
        manifests = list(temporary_path.glob("workspace.duckdb.bak_cli_*.manifest.json"))
        assert len(manifests) == 1, manifests
        manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
        assert manifest["status"] == "ready"
        assert manifest["database"]["engine"] == "duckdb"
        assert manifest["database"]["integrityCheck"] == "readable"
    return {
        "case": "cli-apply-config-rollback",
        "rolledBack": True,
        "verifiedRecoveryBackupCreated": True,
    }


def run_http_relationship_query_receipt_case() -> dict:
    with temporary_directory("abcd-relation-receipts-") as temporary:
        project = Path(temporary)
        database = project / DEFAULT_WORKSPACE_DATABASE_PATH
        create_talent_workspace_database(database)
        with workspace_database(duckdb_descriptor(database), project_root=ROOT) as connection:
            connection.execute('INSERT INTO "table_1" VALUES (?, ?, ?)', ("fixture-id", "fixture-name", 12.0))
            connection.execute('INSERT INTO "达人映射" VALUES (?, ?)', ("fixture-id", "fixture-name"))
            connection.execute("""ALTER TABLE "table_1" ADD COLUMN "native_day" DATE DEFAULT DATE '2026-03-01'""")
            connection.execute('ALTER TABLE "table_1" ADD COLUMN "native_amount" DECIMAL(12,2) DEFAULT 12.34')
            connection.execute('ALTER TABLE "table_1" ADD COLUMN "native_bytes" BLOB DEFAULT from_hex(\'41\')')
            connection.commit()

        common = {
            "leftTableKey": "table_1",
            "rightTableKey": "达人映射",
            "joinType": "left",
            "fieldMappings": [{"leftField": "达人ID", "rightField": "达人ID"}],
        }
        field = {"side": "left", "field": "金额"}
        cases = [
            ({}, "count", 0, 0, 1),
            ({"mode": "detail", "measure": field, "measures": [field]}, "count", 0, 0, 1),
            ({"mode": "detail", "aggregation": "sum", "measure": field, "measures": [field],
              "groupFields": [{"side": "left", "field": "达人ID"}]}, "sum", 1, 1, 12.0),
        ]
        receipts = {}
        with temporary_dashboard_http_server(project, database) as base_url:
            for options, aggregation, groups, measures, total in cases:
                status, response = request_json(base_url, "/api/relationship-query", {**common, **options})
                assert status == 200, response
                result = response["relationshipQuery"]
                assert result["rows"][0][result["metricName"]] == total, result
                receipt = result["queryReceipt"]
                shape = receipt["queryShape"]
                assert receipt == response["operation"]["result"], response
                assert shape["mode"] == "aggregate" and shape["aggregation"] == aggregation, shape
                assert shape["groupCount"] == groups and shape["measureCount"] == measures, shape
                assert all(value not in json.dumps(shape, ensure_ascii=False)
                           for value in ("table_1", "达人映射", "达人ID", "金额", "fixture-id")), shape
                receipts[receipt["requestId"]] = ("ok", receipt)
            for field_name, expected in (("native_day", "2026-03-01"), ("native_amount", "12.34")):
                status, response = request_json(base_url, "/api/relationship-query", {
                    **common, "groupFields": [{"side": "left", "field": field_name}],
                })
                assert status == 200, response
                result = response["relationshipQuery"]
                assert result["rows"][0][result["groups"][0]["outputName"]] == expected, result
                assert response["operation"]["status"] == "succeeded", response
                receipt = result["queryReceipt"]
                assert receipt == response["operation"]["result"], response
                receipts[receipt["requestId"]] = ("ok", receipt)
            status, response = request_json(base_url, "/api/relationship-query", {
                **common, "groupFields": [{"side": "left", "field": "native_bytes"}],
            })
            assert status == 500 and "Object of type bytes is not JSON serializable" in response["error"], response
            operation = response["operation"]
            assert operation["status"] == "failed", operation
            receipt = operation["result"]
            receipts[receipt["requestId"]] = ("failed", receipt)
        with workspace_database(duckdb_descriptor(database), project_root=ROOT) as connection:
            diagnostics = query_diagnostic_summary(connection, slow_threshold_ms=0)
            events = [event for event in diagnostics["recent"] if event["type"] == "relationship-query"]
            stored = {event["details"]["requestId"]: (event["status"], event["details"]) for event in events}
            assert len(events) == len(receipts) and stored == receipts, events
    return {"case": "http-relationship-query-receipt", "queries": len(receipts)}


def run_http_dashboard_widget_contract_case() -> dict:
    root = Path(__file__).resolve().parents[1]
    with temporary_directory("abcd-relation-widget-http-") as temporary:
        project_root = Path(temporary)
        database = project_root / DEFAULT_WORKSPACE_DATABASE_PATH
        create_talent_workspace_database(database)
        with workspace_database(
            duckdb_descriptor(database),
            purpose="relationship-dashboard-widget-http-fixture",
            project_root=ROOT,
        ) as connection:
            connection.execute('CREATE TABLE "内部隐藏表" ("达人ID" TEXT)')
            connection.execute('CREATE TABLE table_reconciliation_errors (category TEXT, amount TEXT)')
            connection.executemany('INSERT INTO table_reconciliation_errors VALUES (?, ?)',
                                   [("safe", "15.25"), ("dirty", "malformed test value")])
            ensure_dashboard_tables(connection)
            timestamp = datetime.now().isoformat(timespec="seconds")
            seed_config = json.dumps(
                {"schemaVersion": 1, "dataMode": "table", "aggregation": "count"},
                ensure_ascii=False,
            )
            connection.executemany(
                f'''
                INSERT INTO "{DASHBOARD_WIDGET_TABLE}"
                ("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间")
                VALUES (?, ?, ?, 'metric', 'table_1', ?, 1, 10, ?, ?)
                ''',
                [
                    ("default", "widget_seed_default", "默认看板种子", seed_config, timestamp, timestamp),
                    ("other", "widget_seed_other", "其他看板种子", seed_config, timestamp, timestamp),
                ],
            )
            connection.commit()

        invalid_widgets = [
            (
                "bad-validation-status",
                "widget_invalid_validation",
                "达人映射",
                [{"leftField": "达人ID", "rightField": "达人ID"}],
                {"validation": {"status": ["validated"]}},
            ),
            (
                "hidden-table",
                "widget_invalid_hidden",
                "内部隐藏表",
                [{"leftField": "达人ID", "rightField": "达人ID"}],
                {},
            ),
            (
                "bad-talent-key",
                "widget_invalid_talent_key",
                "达人映射",
                [{"leftField": "达人ID", "rightField": "达人昵称"}],
                {},
            ),
            (
                "bad-talent-binding",
                "widget_invalid_talent_binding",
                "达人映射",
                [{"leftField": "达人ID", "rightField": "达人ID"}],
                {"talentSync": {"fieldBindings": [{"targetField": "达人昵称", "sourceField": "达人ID"}]}},
            ),
        ]
        expected_errors = {
            "bad-validation-status": "关系验证状态格式错误",
            "hidden-table": "右侧数据源不存在或不是可关联来源：内部隐藏表",
            "bad-talent-key": "达人映射 只能使用 达人ID 作为唯一关联键",
            "bad-talent-binding": "达人同步来源字段不能复用关联键：达人ID",
        }
        outcomes: list[dict[str, object]] = []
        with temporary_dashboard_http_server(project_root, database) as base_url:
            for label, module_key, right_table_key, mappings, scope in invalid_widgets:
                before_widgets = config_snapshot(database)[DASHBOARD_WIDGET_TABLE]
                status, response = request_json(base_url, "/api/dashboard-modules", {
                    "dashboardKey": "default",
                    "dashboardName": "默认仪表盘",
                    "widgets": [{
                        "id": module_key,
                        "title": label,
                        "type": "metric",
                        "tableKey": "table_1",
                        "dataMode": "relationship",
                        "relationship": {
                            "leftTableKey": "table_1",
                            "rightTableKey": right_table_key,
                            "fieldMappings": mappings,
                            "joinType": "lookup",
                            "groupFields": [],
                            "measure": None,
                            "aggregation": "count",
                            **scope,
                        },
                    }],
                    "layout": [],
                    "filters": [],
                })
                after_widgets = config_snapshot(database)[DASHBOARD_WIDGET_TABLE]
                outcomes.append({
                    "case": label,
                    "status": status,
                    "unchanged": after_widgets == before_widgets,
                    "error": str(response.get("error") or ""),
                })

            before = config_snapshot(database)
            for label, category, field in (
                ("dirty-amount", "dirty", "category"),
                ("missing-filter", "safe", "missing_filter_field"),
            ):
                status, response = request_json(base_url, "/api/dashboard-modules", {
                    "dashboardKey": "default",
                    "actionLogKey": label,
                    "widgets": [{
                        "id": label, "title": label, "type": "metric",
                        "tableKey": "table_reconciliation_errors", "measure": "amount", "aggregation": "sum",
                        "filters": [{"field": "category", "operator": "equals", "value": category}],
                        "analysisDefinition": {
                            "status": "ready",
                            "metrics": [{"label": label, "unit": "currency", "aggregation": "sum"}],
                            "conditions": [{"field": field, "operator": "equals", "normalizedValue": category,
                                            "stage": "row-filter"}],
                        },
                    }],
                    "layout": [],
                    "filters": [],
                })
                assert status == 500 and response == {
                    "error": "保存看板失败：无法完成分析对账",
                    "code": "AUDIT_TRANSACTION_FAILED",
                    "committed": False,
                }, (label, status, response)
                assert config_snapshot(database) == before, label

        failures = [
            outcome
            for outcome in outcomes
            if (
                outcome["status"] != 400
                or outcome["unchanged"] is not True
                or expected_errors[str(outcome["case"])] not in str(outcome["error"])
            )
        ]
        assert not failures, failures
    return {"case": "http-dashboard-widget-contract", "outcomes": outcomes}


def run_http_config_scope_rollback_case() -> dict:
    root = Path(__file__).resolve().parents[1]
    with temporary_directory("abcd-relation-config-http-") as temporary:
        project_root = Path(temporary)
        database = project_root / DEFAULT_WORKSPACE_DATABASE_PATH
        create_talent_workspace_database(database)
        with workspace_database(
            duckdb_descriptor(database),
            purpose="relationship-config-http-fixture",
            project_root=ROOT,
        ) as connection:
            baseline_config = dashboard_server.export_metadata_config(connection)
            connection.commit()

        timestamp = datetime.now().isoformat(timespec="seconds")
        invalid_scopes = [
            ("malformed-json", "{"),
            ("invalid-status", json.dumps({"validation": {"status": {"value": "validated"}}})),
            (
                "relation-filters-not-array",
                json.dumps({"relationFilters": {"field": "金额"}}, ensure_ascii=False),
            ),
            (
                "validated-missing-metrics",
                json.dumps(
                    {"validation": {"status": "validated", "validatedAt": timestamp}},
                    ensure_ascii=False,
                ),
            ),
        ]
        expected_errors = {
            "malformed-json": "数据源关系作用域 JSON 无效：rel_scope_malformed-json",
            "invalid-status": "关系验证状态格式错误",
            "relation-filters-not-array": "关系限定条件必须是数组",
            "validated-missing-metrics": "已验证关系必须包含验证时间和预览指标",
        }
        outcomes: list[dict[str, object]] = []
        with temporary_dashboard_http_server(project_root, database) as base_url:
            for label, scope_json in invalid_scopes:
                config = copy.deepcopy(baseline_config)
                navigation_rows = config["tables"]["应用导航"]
                assert len(navigation_rows) == 1, navigation_rows
                navigation_rows[0]["模块名称"] = f"ROLLBACK_SENTINEL_{label}"
                config["tables"][RELATION_TABLE] = [
                    talent_relationship_config_row(f"rel_scope_{label}", scope_json)
                ]
                before = config_snapshot(database)
                status, response = request_json(base_url, "/api/config-apply", {
                    "confirm": True,
                    "config": config,
                })
                after = config_snapshot(database)
                outcomes.append({
                    "case": label,
                    "status": status,
                    "unchanged": after == before,
                    "error": str(response.get("error") or ""),
                })

        failures = [
            outcome
            for outcome in outcomes
            if (
                outcome["status"] != 400
                or outcome["unchanged"] is not True
                or expected_errors[str(outcome["case"])] not in str(outcome["error"])
            )
        ]
        assert not failures, failures
    return {"case": "http-config-scope-rollback", "outcomes": outcomes}


def run_relationship_reference_validation_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute(
        '''
        CREATE TABLE "应用导航" (
            "id" INTEGER PRIMARY KEY,
            "模块键" TEXT,
            "模块名称" TEXT,
            "模块类型" TEXT,
            "数据表键" TEXT,
            "排序" INTEGER
        )
        '''
    )
    connection.execute('CREATE TABLE "table_1" ("达人ID" TEXT, "金额" REAL)')
    connection.execute('CREATE TABLE "达人映射" ("达人ID" TEXT PRIMARY KEY, "达人昵称" TEXT)')
    connection.execute('CREATE TABLE "内部隐藏表" ("达人ID" TEXT)')
    connection.execute(
        'INSERT INTO "应用导航" VALUES (1, ?, ?, ?, ?, 10)',
        ("table_1", "业务表", "table", "table_1"),
    )
    ensure_relationship_table(connection)
    ensure_dashboard_tables(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    talent_sync_reusing_join = {
        "fieldBindings": [{"targetField": "达人昵称", "sourceField": "达人ID"}],
        "timeField": "",
    }
    relationships = [
        ("rel_talent", "达人关系", "table_1", "达人映射", [{"leftField": "达人ID", "rightField": "达人ID"}], None),
        ("rel_hidden", "非法隐藏关系", "table_1", "内部隐藏表", [{"leftField": "达人ID", "rightField": "达人ID"}], None),
        ("rel_bad_field", "字段错误关系", "table_1", "达人映射", [{"leftField": "达人ID", "rightField": "不存在字段"}], None),
        ("rel_bad_key", "引用键错误关系", "table_1", "达人映射", [{"leftField": "达人ID", "rightField": "达人昵称"}], None),
        (
            "rel_bad_talent_sync",
            "达人同步复用关联键",
            "table_1",
            "达人映射",
            [{"leftField": "达人ID", "rightField": "达人ID"}],
            talent_sync_reusing_join,
        ),
    ]
    connection.executemany(
        f'''
        INSERT INTO "{RELATION_TABLE}"
        ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, 'lookup', 1, 10, ?, ?)
        ''',
        [
            (
                key,
                name,
                left,
                right,
                json.dumps(mappings, ensure_ascii=False),
                json.dumps({"talentSync": talent_sync} if talent_sync else {}, ensure_ascii=False),
                timestamp,
                timestamp,
            )
            for key, name, left, right, mappings, talent_sync in relationships
        ],
    )
    valid_widget_config = {
        "schemaVersion": 1,
        "dataMode": "relationship",
        "relationship": {
            "leftTableKey": "table_1",
            "rightTableKey": "达人映射",
            "fieldMappings": [{"leftField": "达人ID", "rightField": "达人ID"}],
            "joinType": "lookup",
            "groupFields": [],
            "measure": None,
            "aggregation": "count",
        },
    }
    bad_widget_config = {
        **valid_widget_config,
        "relationship": {
            **valid_widget_config["relationship"],
            "fieldMappings": [{"leftField": "达人ID", "rightField": "达人昵称"}],
        },
    }
    connection.executemany(
        f'''
        INSERT INTO "{DASHBOARD_WIDGET_TABLE}"
        ("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间")
        VALUES ('default', ?, ?, 'metric', 'table_1', ?, ?, ?, ?, ?)
        ''',
        [
            ("widget_talent_valid", "合法达人关系组件", json.dumps(valid_widget_config, ensure_ascii=False), 1, 10, timestamp, timestamp),
            ("widget_talent_bad", "非法达人关系组件", json.dumps(bad_widget_config, ensure_ascii=False), 1, 20, timestamp, timestamp),
            (
                "widget_talent_disabled_bad",
                "已禁用非法达人关系组件",
                json.dumps(bad_widget_config, ensure_ascii=False),
                0,
                30,
                timestamp,
                timestamp,
            ),
        ],
    )
    connection.commit()

    cli_errors, cli_warnings = validate_cli_config(connection)
    assert not any("rel_talent" in error for error in cli_errors), cli_errors
    assert any("rel_hidden" in error and "内部隐藏表" in error for error in cli_errors), cli_errors
    assert any("rel_bad_field.不存在字段" in error for error in cli_errors), cli_errors
    assert any("rel_bad_key" in error and "只能使用 达人ID" in error for error in cli_errors), cli_errors
    assert any("rel_bad_talent_sync" in error and "不能复用关联键" in error for error in cli_errors), cli_errors
    assert not any("widget_talent_valid" in error for error in cli_errors), cli_errors
    assert not any("widget_talent_bad" in error for error in cli_errors), cli_errors
    assert any("widget_talent_bad" in warning and "只能使用 达人ID" in warning for warning in cli_warnings), cli_warnings

    system_config = {
        "navigation": [{"type": "table", "tableKey": "table_1", "name": "业务表"}],
        "tableViews": [],
        "relationships": [
            {
                "relationKey": key,
                "leftTableKey": left,
                "rightTableKey": right,
                "fieldMappings": mappings,
                "joinType": "lookup",
                "enabled": True,
                "talentSync": talent_sync,
            }
            for key, _name, left, right, mappings, talent_sync in relationships
        ],
        "dashboardModules": [
            {
                "moduleKey": "widget_talent_valid",
                "title": "合法达人关系组件",
                "sourceKey": "table_1",
                "config": valid_widget_config,
            },
            {
                "moduleKey": "widget_talent_bad",
                "title": "非法达人关系组件",
                "sourceKey": "table_1",
                "config": bad_widget_config,
            },
            {
                "moduleKey": "widget_talent_disabled_bad",
                "title": "已禁用非法达人关系组件",
                "sourceKey": "table_1",
                "enabled": False,
                "config": bad_widget_config,
            },
        ],
    }
    system_errors, _ = validate_system_config(connection, system_config)
    assert not any("rel_talent" in error for error in system_errors), system_errors
    assert any("rel_hidden" in error and "内部隐藏表" in error for error in system_errors), system_errors
    assert any("rel_bad_field.不存在字段" in error for error in system_errors), system_errors
    assert any("rel_bad_key" in error and "只能使用 达人ID" in error for error in system_errors), system_errors
    assert any("rel_bad_talent_sync" in error and "不能复用关联键" in error for error in system_errors), system_errors
    assert not any("widget_talent_valid" in error for error in system_errors), system_errors
    assert any("widget_talent_bad" in error and "只能使用 达人ID" in error for error in system_errors), system_errors
    disabled_widget_reported = {
        "cliWarning": any(
            "widget_talent_disabled_bad" in warning and "只能使用 达人ID" in warning
            for warning in cli_warnings
        ),
        "systemError": any(
            "widget_talent_disabled_bad" in error and "只能使用 达人ID" in error
            for error in system_errors
        ),
    }
    assert all(disabled_widget_reported.values()), {
        "reported": disabled_widget_reported,
        "cliErrors": cli_errors,
        "cliWarnings": cli_warnings,
        "systemErrors": system_errors,
    }
    connection.close()
    return {
        "case": "relationship-reference-validation",
        "cliRejected": [
            "rel_hidden",
            "rel_bad_field",
            "rel_bad_key",
            "rel_bad_talent_sync",
        ],
        "cliWarnings": [
            "widget_talent_bad",
            "widget_talent_disabled_bad",
        ],
        "systemRejected": [
            "rel_hidden",
            "rel_bad_field",
            "rel_bad_key",
            "rel_bad_talent_sync",
            "widget_talent_bad",
            "widget_talent_disabled_bad",
        ],
    }


def run_stored_relationship_diagnostic_order_case() -> dict:
    with temporary_directory("abcd-relation-diagnostics-") as temporary:
        database = Path(temporary) / "workspace.duckdb"
        create_talent_workspace_database(database)
        with workspace_database(
            duckdb_descriptor(database),
            purpose="stored-relationship-diagnostics-regression",
            project_root=ROOT,
        ) as connection:
            valid_mappings = json.dumps([{"leftField": "达人ID", "rightField": "达人ID"}], ensure_ascii=False)
            connection.executemany(
                f'''
                INSERT INTO "{RELATION_TABLE}"
                ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON",
                 "关系作用域JSON", "连接类型", "创建时间", "更新时间")
                VALUES (?, ?, ?, '达人映射', ?, ?, ?, '', '')
                ''',
                [
                    ("malformed", "损坏的关系", "not_navigated", "{", "[", "outer"),
                    ("empty", "空字段映射", "table_1", "[]", "false", "lookup"),
                    ("valid", "有效引用关系", "table_1", valid_mappings, "{}", "lookup"),
                ],
            )
            system_config = {
                "navigation": [{"type": "table", "tableKey": "table_1", "name": "业务表"}],
                "relationships": [{
                    "relationKey": "fallback-only",
                    "leftTableKey": "not_navigated",
                    "rightTableKey": "达人映射",
                    "fieldMappings": [],
                    "joinType": "lookup",
                }],
                "tableViews": [],
            }
            cli_errors, _ = validate_cli_config(connection, initialize_schema=False)
            status_errors, _ = validate_system_config(connection, system_config)
            missing_table = "数据源关系左表不存在或未导航：malformed -> not_navigated"
            invalid_join = "数据源关系连接类型无效：malformed -> outer"
            invalid_mappings = "数据源关系字段映射 JSON 无效：malformed"
            invalid_scope = "数据源关系作用域 JSON 无效：malformed"
            invalid_contract = "数据源关系合同无效：malformed -> 左侧数据源不存在或不是可关联来源：not_navigated"
            assert [error for error in cli_errors if "malformed" in error] == [
                missing_table, invalid_join, invalid_mappings, invalid_scope, invalid_contract,
            ], cli_errors
            assert [error for error in status_errors if "malformed" in error] == [
                invalid_mappings, invalid_scope, missing_table, invalid_join, invalid_mappings, invalid_contract,
            ], status_errors
            empty_mappings = "数据源关系字段映射 JSON 无效：empty"
            scalar_scope = "数据源关系作用域 JSON 无效：empty"
            empty_contract = "数据源关系合同无效：empty -> 至少需要一组关联字段"
            assert [error for error in cli_errors if "：empty" in error] == [
                empty_mappings, scalar_scope, empty_contract,
            ], cli_errors
            assert [error for error in status_errors if "：empty" in error] == [
                empty_mappings, scalar_scope, empty_mappings, empty_contract,
            ], status_errors
            assert status_errors.index(scalar_scope) < status_errors.index(missing_table), status_errors
            assert not any("：valid" in error or "fallback-only" in error for error in cli_errors + status_errors)

            for key, mappings, join_type, aggregation in (
                ("widget-empty", [], "lookup", "count"),
                ("widget-spaces", [{"leftField": " 达人ID ", "rightField": "达人ID"}], "lookup", "count"),
                ("widget-types", json.loads(valid_mappings), ["lookup"], {"op": "count"}),
            ):
                config = {"dataMode": "relationship", "relationship": {
                    "leftTableKey": "table_1", "rightTableKey": "达人映射",
                    "joinType": join_type, "aggregation": aggregation, "fieldMappings": mappings,
                }}
                insert_dashboard_widget(connection, ("default", key, key, "bar", "table_1", json.dumps(config), 1, 10, "", ""))
            cli_errors, cli_warnings = validate_cli_config(connection, initialize_schema=False)
            status_errors, status_warnings = validate_system_config(connection, system_config)
            widget_contract = "跨表组件关系合同无效：widget-empty -> 至少需要一组关联字段"
            widget_mapping = "跨表组件字段映射无效：widget-empty"
            assert [w for w in cli_warnings if "widget-empty" in w] == [widget_contract, widget_mapping]
            assert [e for e in status_errors if "widget-empty" in e] == [widget_mapping, widget_contract]
            assert not any("widget-empty" in item for item in cli_errors + status_warnings)
            assert not any("widget-spaces" in item for item in cli_errors + cli_warnings)
            assert [e for e in status_errors if "widget-spaces" in e] == ["跨表组件左字段不存在：widget-spaces. 达人ID "]
            for diagnostics in (cli_warnings, status_errors):
                assert any(e.startswith("跨表组件关系类型无效：widget-types") for e in diagnostics)
            assert any(w.startswith("跨表组件聚合方式无效：widget-types") for w in cli_warnings)

            connection.execute('ALTER TABLE "达人映射" ADD COLUMN amount_text VARCHAR')
            connection.execute('INSERT INTO "达人映射" VALUES (?, ?, ?)', ("fixture-talent", "Fixture", "42"))
            pre_aggregation = {"side": "right", "groupFields": ["达人ID"], "fillUnmatchedWith": 0,
                               "measures": [{"field": "amount_text", "aggregation": "sum", "outputField": "amount_text"}]}
            connection.execute(f'UPDATE "{RELATION_TABLE}" SET "关系作用域JSON" = ? WHERE "关系键" = ?',
                               (json.dumps({"preAggregation": pre_aggregation}), "valid"))
            widget = {"dataMode": "relationship", "relationship": {
                "leftTableKey": "table_1", "rightTableKey": "达人映射", "fieldMappings": json.loads(valid_mappings),
                "joinType": "lookup", "preAggregation": pre_aggregation,
            }}
            insert_dashboard_widget(connection, ("default", "preagg-fixture", "Pre-aggregation fixture", "bar",
                                                  "table_1", json.dumps(widget), 1, 20, "", ""))
            assert connection.in_transaction
            with patch.object(connection, "execute", wraps=connection.execute) as executed:
                status_errors, _ = validate_system_config(connection, system_config)
            native_scans = [call for call in executed.call_args_list
                            if 'FROM "达人映射"' in call.args[0] and "COUNT(*) FILTER (WHERE" in call.args[0]]
            assert len(native_scans) == 1, "the saved relation and widget must share the same numeric data scan"
            assert not any("：valid" in error or "preagg-fixture" in error for error in status_errors)

            connection.execute('UPDATE "达人映射" SET amount_text = ?', ("invalid",))
            connection.commit()
            with connection:
                status_errors, _ = validate_system_config(connection, system_config)
            assert any("valid -> 右表字段“amount_text”" in error for error in status_errors)
            assert any("preagg-fixture -> 右表字段“amount_text”" in error for error in status_errors)

            connection.execute(f'DROP TABLE "{RELATION_TABLE}"')
            cli_missing, _ = validate_cli_config(connection, initialize_schema=False)
            status_missing, _ = validate_system_config(connection, system_config)
            assert not any("fallback-only" in error for error in cli_missing), cli_missing
            assert any("fallback-only" in error for error in status_missing), status_missing
    return {"case": "stored-relationship-diagnostic-order", "validated": True}


def run_relationship_validation_replay_case() -> dict:
    with temporary_directory("abcd-relation-replay-") as temporary:
        project_root = Path(temporary)
        database = project_root / DEFAULT_WORKSPACE_DATABASE_PATH
        create_regression_database(database)
        descriptor = duckdb_descriptor(database)
        history_table = product_hardening.RELATIONSHIP_VALIDATION_HISTORY_TABLE
        with workspace_database(descriptor, purpose="relationship-replay-fixture", project_root=ROOT) as connection:
            connection.execute('CREATE TABLE "table_1" ("order_key" TEXT)')
            connection.execute('CREATE TABLE "table_2" ("order_key" TEXT)')
            connection.execute("INSERT INTO table_1 VALUES ('match')")
            connection.execute("INSERT INTO table_2 VALUES ('match')")
            register_navigation_tables(connection, [("replay_left", "左表", "table_1"), ("replay_right", "右表", "table_2")])
            connection.execute('DROP INDEX "idx_relation_validation_key_time"')
            connection.execute(f'ALTER TABLE "{history_table}" DROP COLUMN "来源审计事件键"')
            connection.execute(f'CREATE INDEX "idx_relation_validation_key_time" ON "{history_table}" ("关系键", "创建时间" DESC)')
            connection.execute(
                f'INSERT INTO "{history_table}" ("关系键", "状态", "验证JSON", "创建时间") VALUES (?, ?, ?, ?)',
                ("pre-upgrade-history", "draft", '{"status":"draft"}', "2026-01-01T00:00:00"),
            )
            connection.commit()

        route = "/api/relationships"
        relationship = {
            "name": "合成回执测试",
            "leftTableKey": "table_1",
            "rightTableKey": "table_2",
            "fieldMappings": [{"leftField": "order_key", "rightField": "order_key"}],
            "joinType": "left",
            "sourceJobKey": "manual-fixture-job",
        }
        legacy = {**relationship, "relationKey": "legacy-replay", "requestKey": "legacy-replay-save"}
        linked = {**relationship, "relationKey": "linked-replay", "requestKey": "linked-replay-save"}
        write_history = relationship_service.record_relationship_validation

        def write_legacy_history(connection, relation_key, validation, *, trigger, source_job_key, source_audit_event_key):
            return write_history(connection, relation_key, validation, trigger=trigger, source_job_key=source_job_key)

        cache = dashboard_server.TABLE_QUERY_CACHE
        expected_invalidation = (DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY), ("table_1", "table_2")
        with (
            temporary_dashboard_http_server(project_root, database) as base_url,
            patch.object(cache, "invalidate", wraps=cache.invalidate) as invalidated,
        ):
            with patch.object(relationship_service, "record_relationship_validation", side_effect=write_legacy_history):
                status, legacy_saved = request_json(base_url, route, legacy)
            assert status == 200, legacy_saved
            status, linked_saved = request_json(base_url, route, linked)
            assert status == 200, linked_saved
            assert [call.args for call in invalidated.call_args_list] == [expected_invalidation] * 2
            with workspace_database(descriptor, purpose="relationship-replay-import", project_root=ROOT) as connection:
                imported = {
                    receipt["relationKey"]: receipt
                    for receipt in product_hardening.auto_revalidate_relationships(connection, "table_1", "import-fixture-job")
                }
                connection.commit()
                persisted_validation_scope = {
                    row["关系键"]: json.loads(row["关系作用域JSON"])
                    for row in connection.execute(
                        f'SELECT "关系键", "关系作用域JSON" FROM "{RELATION_TABLE}"'
                    ).fetchall()
                }
            assert linked_saved["relationshipValidationReceipt"]["status"] == "draft"
            assert "talentSync" in persisted_validation_scope[linked["relationKey"]]
            assert persisted_validation_scope[linked["relationKey"]]["talentSync"] is None
            assert imported[linked["relationKey"]]["status"] == "validated"

            dashboard_request = Request(
                f"{base_url}/api/dashboard-data",
                headers={"X-BI-User-Workspace-Key": DEFAULT_USER_WORKSPACE_KEY, "X-BI-Workspace-Key": DEFAULT_WORKSPACE_KEY},
            )
            with urlopen(dashboard_request, timeout=10) as response:
                relationships = json.load(response)["config"]["relationships"]
            validation_by_key = {item["relationKey"]: item.get("validation") for item in relationships}
            for relation_key in imported:
                assert validation_by_key[relation_key] == persisted_validation_scope[relation_key]["validation"], validation_by_key

            status, linked_replay = request_json(base_url, route, linked)
            assert status == 200 and linked_replay["audit"]["replayed"], linked_replay
            assert linked_replay["audit"]["eventKey"] == linked_saved["audit"]["eventKey"]
            assert linked_replay["relationshipValidationReceipt"] == linked_saved["relationshipValidationReceipt"]
            status, legacy_replay = request_json(base_url, route, legacy)
            assert status == 200 and legacy_replay["audit"]["replayed"], legacy_replay
            assert legacy_replay["audit"]["eventKey"] == legacy_saved["audit"]["eventKey"]
            assert legacy_replay["relationshipValidationReceipt"]["id"] == imported[legacy["relationKey"]]["id"]
            assert legacy_replay["relationshipValidationReceipt"]["status"] == "validated"
            assert [call.args for call in invalidated.call_args_list] == [expected_invalidation] * 4
            invalidated.reset_mock()

            with patch.object(product_hardening, "_insert_audit_event", side_effect=RuntimeError("合成审计失败")):
                status, failed = request_json(
                    base_url, route, {**linked, "name": "回滚哨兵", "requestKey": "failed-replay-save"},
                )
            assert status == 500, failed
            assert failed == {
                "error": "保存关系失败：合成审计失败",
                "code": "AUDIT_TRANSACTION_FAILED",
                "committed": False,
            }, failed
            status, conflict = request_json(base_url, route, {**linked, "name": "幂等冲突哨兵"})
            assert status == 409 and conflict == {
                "error": "requestKey 已用于不同的审计意图",
                "code": "AUDIT_REQUEST_CONFLICT",
                "committed": False,
            }, conflict
            invalidated.assert_not_called()

            history_request = Request(
                f"{base_url}/api/relationship-validation-history?relationKey=linked-replay",
                headers={"X-BI-User-Workspace-Key": DEFAULT_USER_WORKSPACE_KEY, "X-BI-Workspace-Key": DEFAULT_WORKSPACE_KEY},
            )
            with urlopen(history_request, timeout=10) as response:
                history = json.load(response)["history"]
            assert [item["sourceJobKey"] for item in history] == ["import-fixture-job", "manual-fixture-job"], history
            assert set(history[0]) == {"id", "relationKey", "status", "trigger", "sourceJobKey", "validation", "createdAt"}

            def fail_relationship_delete_export(response):
                assert (dashboard_server.active_user_workspace_key(), dashboard_server.active_workspace_key()) == (
                    DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
                )
                assert not ({"deletedRelationship", "affectedWidgets", "audit", "warnings"} & response.keys())
                raise OSError("合成关系删除写出失败")

            delete_route = f"{route}/{legacy['relationKey']}"
            delete_payload = {"action": "delete", "requestKey": "legacy-delete-static-failure"}
            with patch.object(dashboard_server, "write_payload_files", side_effect=fail_relationship_delete_export) as exported:
                status, deleted = request_json(base_url, delete_route, delete_payload)
                assert status == 200 and deleted["deletedRelationship"] == legacy["relationKey"], deleted
                assert deleted["warnings"] == ["关系删除已提交，但运行时载荷文件刷新失败：合成关系删除写出失败"], deleted
                assert not deleted["audit"]["replayed"] and "committed" not in deleted, deleted
                assert [item["relationKey"] for item in deleted["config"]["relationships"]] == [linked["relationKey"]]
                status, absent = request_json(base_url, delete_route, delete_payload)
                assert status == 404, absent
                exported.assert_called_once()
            invalidated.assert_called_once_with(*expected_invalidation)

        with workspace_database(descriptor, read_only=True, purpose="relationship-replay-assert", project_root=ROOT) as connection:
            legacy_row = connection.execute(
                f'SELECT "验证JSON", "来源审计事件键" FROM "{history_table}" WHERE "关系键" = ?', ("pre-upgrade-history",),
            ).fetchone()
            assert tuple(legacy_row) == ('{"status":"draft"}', None)
            history_keys = connection.execute(
                f'SELECT "来源审计事件键" FROM "{history_table}" WHERE "关系键" = ? ORDER BY "id"',
                (linked["relationKey"],),
            ).fetchall()
            assert [row[0] for row in history_keys] == [linked_saved["audit"]["eventKey"], None]
            saved_name = connection.execute(
                f'SELECT "关系名称" FROM "{RELATION_TABLE}" WHERE "关系键" = ?', (linked["relationKey"],),
            ).fetchone()[0]
            assert saved_name == relationship["name"]
            audit_requests = connection.execute(
                f'SELECT "请求幂等键", "事件键", "用户工作区键", "沙盒工作区键" '
                f'FROM "{product_hardening.AUDIT_EVENT_TABLE}" WHERE "对象类型" = ? ORDER BY "请求幂等键"',
                ("relationship",),
            ).fetchall()
            expected_audit = (
                (legacy["requestKey"], legacy_saved["audit"]["eventKey"]),
                (linked["requestKey"], linked_saved["audit"]["eventKey"]),
                (delete_payload["requestKey"], deleted["audit"]["eventKey"]),
            )
            assert [tuple(row) for row in audit_requests] == [
                (*item, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY) for item in sorted(expected_audit)
            ]
    return {"case": "relationship-validation-replay", "linkedAndLegacy": True}


def run_calculated_view_validation_case() -> dict:
    connection = temporary_duckdb_connection()
    connection.execute(
        'CREATE TABLE "table_view_validation" ("amount" REAL, "lookup_key" TEXT)'
    )
    connection.execute(
        'CREATE TABLE "table_view_lookup" ("lookup_key" TEXT, "external_label" TEXT)'
    )
    connection.execute(
        '''CREATE TABLE "应用导航" (
            "id" BIGINT,
            "模块键" TEXT,
            "模块名称" TEXT,
            "模块类型" TEXT,
            "数据表键" TEXT,
            "排序" INTEGER,
            "创建时间" TEXT,
            "更新时间" TEXT
        )'''
    )
    connection.execute(
        'CREATE TABLE "表格视图" ("视图键" TEXT, "数据表键" TEXT, "配置JSON" TEXT)'
    )
    register_navigation_tables(
        connection,
        [
            ("module_view_validation", "附加字段视图验证", "table_view_validation"),
            ("module_view_lookup", "外部字段来源", "table_view_lookup"),
        ],
    )
    ensure_calculated_field_table(connection)
    ensure_relationship_table(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    connection.execute(
        f'''
        INSERT INTO "{CALCULATED_FIELD_TABLE}"
        ("字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本",
         "公式ASTJSON", "值类型", "依赖字段JSON", "格式JSON", "启用", "来源",
         "Agent可管理", "领域增强来源JSON", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, 'expression', ?, '{{}}', 'number', ?, '{{}}', 1, 'manual', 0, '{{}}', ?, ?)
        ''',
        (
            "calculated_view_amount",
            "table_view_validation",
            "derived_amount",
            "附加金额",
            "[amount] * 2",
            json.dumps({"fields": ["amount"]}, ensure_ascii=False),
            timestamp,
            timestamp,
        ),
    )
    relationship_scope = {
        "preAggregation": {
            "enabled": True,
            "side": "right",
            "groupFields": ["lookup_key"],
            "measures": [{
                "field": "external_label",
                "aggregation": "none",
                "outputField": "external_label",
            }],
            "fillUnmatchedWith": 0,
        },
    }
    connection.execute(
        f'''INSERT INTO "{RELATION_TABLE}"
        ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON",
         "连接类型", "启用", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, 'lookup', 1, 10, ?, ?)''',
        (
            "rel_view_external_field",
            "视图外部字段",
            "table_view_validation",
            "table_view_lookup",
            json.dumps([{"leftField": "lookup_key", "rightField": "lookup_key"}], ensure_ascii=False),
            json.dumps(relationship_scope, ensure_ascii=False),
            timestamp,
            timestamp,
        ),
    )
    view_config = {"columns": ["amount", "derived_amount", "external_label", "missing_field"]}
    connection.execute(
        'INSERT INTO "表格视图" ("视图键", "数据表键", "配置JSON") VALUES (?, ?, ?)',
        ("view_calculated", "table_view_validation", json.dumps(view_config, ensure_ascii=False)),
    )

    cli_errors, _ = validate_cli_config(connection, initialize_schema=False)
    assert not any("view_calculated.derived_amount" in error for error in cli_errors), cli_errors
    assert not any("view_calculated.external_label" in error for error in cli_errors), cli_errors
    assert any("view_calculated.missing_field" in error for error in cli_errors), cli_errors

    system_config = {
        "navigation": [{
            "moduleKey": "module_view_validation",
            "name": "附加字段视图验证",
            "type": "table",
            "tableKey": "table_view_validation",
        }, {
            "moduleKey": "module_view_lookup",
            "name": "外部字段来源",
            "type": "table",
            "tableKey": "table_view_lookup",
        }],
        "tableFields": [],
        "tableViews": [{
            "viewKey": "view_calculated",
            "tableKey": "table_view_validation",
            "config": view_config,
        }],
        "relationships": [{
            "relationKey": "rel_view_external_field",
            "leftTableKey": "table_view_validation",
            "rightTableKey": "table_view_lookup",
            "fieldMappings": [{"leftField": "lookup_key", "rightField": "lookup_key"}],
            "preAggregation": relationship_scope["preAggregation"],
            "joinType": "lookup",
            "enabled": True,
        }],
        "dashboardModules": [],
    }
    system_errors, _ = validate_system_config(connection, system_config)
    assert not any("view_calculated.derived_amount" in error for error in system_errors), system_errors
    assert not any("view_calculated.external_label" in error for error in system_errors), system_errors
    assert any("view_calculated.missing_field" in error for error in system_errors), system_errors
    connection.close()
    return {
        "case": "calculated-view-validation",
        "accepted": ["derived_amount", "external_label"],
        "rejected": "missing_field",
    }


def run_saved_relationship_lookup_case() -> dict:
    connection = temporary_duckdb_connection()
    try:
        assert load_relationships(connection, relation_key="fixture") == []
        assert load_relationship(connection, "fixture") is None
        assert load_relationships(connection, for_dashboard_payload=True) == []
        connection.execute(
            f'''
            CREATE TABLE "{RELATION_TABLE}" (
                "id" INTEGER, "关系键" TEXT COLLATE NOCASE, "关系名称" TEXT,
                "左数据表键" TEXT, "右数据表键" TEXT, "字段映射JSON" TEXT,
                "连接类型" TEXT, "启用" INTEGER, "排序" INTEGER, "创建时间" TEXT, "更新时间" TEXT
            )
            '''
        )
        connection.executemany(
            f'INSERT INTO "{RELATION_TABLE}" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [
                (3, "fixture", "second", "table_1", "table_2", "[]", "left", 1, 1, "created", "updated"),
                (2, "fixture", "first", "table_1", "table_2", "broken", "left", 0, 1, "created", "updated"),
                (1, "Fixture", "case variant", "table_1", "table_2", "[]", "left", 1, 0, "created", "updated"),
                (4, "42", "text key", "table_1", "table_2", "[]", "left", 1, 2, "created", "updated"),
                (5, None, "null key", "table_1", "table_2", "[]", "left", 1, 3, "created", "updated"),
            ],
        )
        expected = [row for row in load_relationships(connection) if row["relationKey"] == "fixture"]
        matches = load_relationships(connection, relation_key="fixture")
        assert matches == expected and [row["name"] for row in matches] == ["first", "second"]
        assert load_relationship(connection, "fixture") == matches[0]
        assert matches[0]["enabled"] is False and matches[0]["fieldMappings"] == []
        assert matches[0]["relationFilters"] == [] and matches[0]["domainEnhancementSource"] == {}
        assert load_relationship(connection, "Fixture")["name"] == "case variant"
        assert load_relationship(connection, "FIXTURE") is None
        assert load_relationship(connection, "absent") is None
        assert load_relationship(connection, "42")["relationKey"] == "42"
        try:
            load_relationships(connection, for_dashboard_payload=True)
        except load_duckdb(ROOT).BinderException as error:
            assert '关系作用域JSON' in str(error), error
        else:
            raise AssertionError("Dashboard relationships must require the prepared scope column")
        connection.execute(f'ALTER TABLE "{RELATION_TABLE}" ADD COLUMN "关系作用域JSON" TEXT')
        connection.execute(f'ALTER TABLE "{RELATION_TABLE}" ADD COLUMN "领域增强来源JSON" TEXT')
        connection.execute(
            f'UPDATE "{RELATION_TABLE}" SET "关系作用域JSON" = ? WHERE "id" = ?',
            (json.dumps({"validation": {"status": "stale"}}), 3),
        )
        dashboard_rows = load_relationships(connection, for_dashboard_payload=True)
        assert dashboard_rows == load_relationships(connection)
        assert dashboard_rows[2]["validation"] == {"status": "stale"}
        connection.execute(
            f'ALTER TABLE "{RELATION_TABLE}" ALTER "关系键" TYPE BIGINT USING TRY_CAST("关系键" AS BIGINT)'
        )
        assert [row["relationKey"] for row in load_relationships(connection)] == [None, None, None, 42, None]
        assert load_relationship(connection, "42") is None
        assert load_relationship(connection, "absent") is None
        assert load_relationships(connection, relation_key="42") == []
        assert load_relationships(connection, relation_key="absent") == []
    finally:
        connection.close()
    return {"case": "saved-relationship-lookup", "duplicates": len(matches)}


def run_relationship_effect_case():
    from relationship_effect import compare_relationship_mapping, relationship_effect_page
    from relationship_tools import normalize_pre_aggregation
    connection = temporary_duckdb_connection()
    try:
        connection.execute('CREATE TABLE "资金"(id INT, "子单" TEXT, "商品" TEXT, "达人ID" TEXT)')
        connection.execute('CREATE TABLE "订单"(id INT, "子单" TEXT, "商品" TEXT, "达人ID" TEXT, "有效" TEXT, "金额" INT)')
        connection.executemany('INSERT INTO "资金" VALUES (?, ?, ?, ?)', [
            (1, "A", "x", "L1"), (2, "A", "x", "L2"), (3, "B", "x", "L3"),
            (4, "C", "x", "L4"), (5, "", "x", "L5"), (6, "A", "y", "L6")])
        connection.executemany('INSERT INTO "订单" VALUES (?, ?, ?, ?, ?, ?)', [
            (1, "A", "x", "R1", "Y", 5), (2, "C", "x", "R2", "N", 5),
            *[(10+i, "B", "x", f"R{i}", "Y", 1) for i in range(22)]])
        mappings = [{"leftField": field, "rightField": field} for field in ("子单", "商品")]
        relation = {"leftTableKey": "资金", "rightTableKey": "订单", "fieldMappings": mappings,
                    "relationFilters": [{"side": "right", "field": "有效", "operator": "equals", "value": "Y"}],
                    "preAggregation": normalize_pre_aggregation({"measures": [
                        {"field": "达人ID", "aggregation": "none", "outputField": "订单达人ID"},
                        {"field": "金额", "aggregation": "sum", "outputField": "总额"}]}, mappings, ["子单", "商品", "达人ID", "金额"])}
        unique = relationship_effect_page(connection, relation)
        assert unique["counts"] == {"unique": 2, "missing": 3, "multiple": 1}, unique
        assert unique["candidateRows"] == unique["maxMatches"] == 22
        assert [r["values"][:2] for r in unique["rows"]] == [["L1", "R1"], ["L2", "R1"]]
        missing = relationship_effect_page(connection, relation, "missing")
        assert [row["values"][0] for row in missing["rows"]] == [
            "来源行被筛选条件排除", "匹配字段为空", "首个匹配字段相同，其余条件未同时满足"]
        assert all(row["values"][2] is None for row in missing["rows"])
        first = relationship_effect_page(connection, relation, "multiple")
        second = relationship_effect_page(connection, relation, "multiple", first["pageSize"])
        assert first["hasMore"] and not second["hasMore"]
        rows = first["rows"] + second["rows"]
        assert len(rows) == len({row["values"][-1] for row in rows}) == 22
        assert all(row["matches"] == 22 and row["values"][3] in {"22", "22.0"} for row in rows)
        # A common code alone admits several source records. Extra equality
        # must never hide a record that used to have a unique match.
        comparison = compare_relationship_mapping(connection, relation, {"leftField": "达人ID", "rightField": "达人ID"})
        assert comparison["before"] == unique["counts"]
        assert comparison["after"] == {"missing": 6, "unique": 0, "multiple": 0}, comparison
        assert {(v["before"], v["after"], v["count"]) for v in comparison["changes"]} == {
            ("unique", "missing", 2), ("multiple", "missing", 1)}
        connection.execute('UPDATE "订单" SET "达人ID"=? WHERE "id"=?', ("L3", 11))
        connection.execute('UPDATE "订单" SET "达人ID"=? WHERE "id"=?', ("L1", 1))
        pair = {"leftField": "达人ID", "rightField": "达人ID"}
        changed = compare_relationship_mapping(connection, relation, pair)
        assert changed["after"] == {"missing": 4, "unique": 2, "multiple": 0}
        improved = next(v for v in changed["changes"] if v["after"] == "unique")
        assert improved["examples"] == [{"id": "3", "oldMatches": 22, "newMatches": 1, "values": ["B", "x", "L3"]}]
        proposed = [*mappings, pair]
        draft = {**relation, "fieldMappings": proposed, "preAggregation": normalize_pre_aggregation(
            relation["preAggregation"], proposed, ["子单", "商品", "达人ID", "金额"])}
        preview = relationship_effect_page(connection, draft)
        assert changed["after"] == preview["counts"]
        assert preview["candidateRows"] == 0 and preview["maxMatches"] == 1
        for name in ("商品", "id", "", "不存在", None):
            try:
                compare_relationship_mapping(connection, relation, {**pair, "leftField": name})
            except ValueError:
                continue
            raise AssertionError("invalid or reused field accepted")
        return {"case": "relationship-effect", "counts": unique["counts"]}
    finally:
        connection.close()


def main() -> None:
    cases = [
        run_source_bound_filter_case(),
        run_order_line_grain_case(),
        run_order_grain_case(),
        run_composite_and_case(),
        run_match_rate_scope_case(),
        run_shared_filter_case(),
        run_relationship_numeric_scope_case(),
        run_projected_measure_case(),
        run_relationship_effect_case(),
        run_batched_field_capability_case(),
        run_batched_reconciliation_case(),
        run_left_measure_fanout_case(),
        run_duplicate_attribution_case(),
        run_passthrough_unique_match_case(),
        run_widget_migration_case(),
        run_external_detail_fields_case(),
        run_cli_relationship_widget_update_case(),
        run_cli_relationship_widget_link_case(),
        run_cli_relationship_minimum_case(),
        run_cli_relationship_preview_case(),
        run_saved_relationship_lookup_case(),
        run_cli_talent_relationship_add_case(),
        run_relationship_reference_uniqueness_case(),
        run_cli_apply_config_rollback_case(),
        run_http_relationship_query_receipt_case(),
        run_http_dashboard_widget_contract_case(),
        run_http_config_scope_rollback_case(),
        run_relationship_reference_validation_case(),
        run_stored_relationship_diagnostic_order_case(),
        run_relationship_validation_replay_case(),
        run_calculated_view_validation_case(),
    ]
    print(json.dumps({"ok": True, "cases": cases}, ensure_ascii=False))


if __name__ == "__main__":
    main()

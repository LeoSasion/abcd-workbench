import ast
import json
import re
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bi_metadata
from analysis_matching import dashboard_reference_context
from analysis_planner import build_analysis_plan, open_connection as open_analysis_connection
from bi_cli import CONFIG_TABLES as CLI_CONFIG_TABLES, validated_config_tables as cli_config_tables
from bi_metadata import list_metrics, load_navigation, read_metric
from calculated_fields import list_calculated_fields
from connector_sync import CONNECTOR_TABLE, ensure_connector_table
from dashboard_schema import (
    dashboard_exists,
    ensure_dashboard_tables,
    insert_dashboard_config,
    insert_dashboard_widget,
    insert_dashboard_widgets,
    migrate_dashboard_component_source_config,
    read_dashboard_catalog,
    read_dashboard_config_catalog_rows,
    read_dashboard_config_row,
    read_dashboard_snapshot_widget_rows,
    read_dashboard_widget_catalog_rows,
    read_dashboard_widget_row,
    update_dashboard_config_json,
    upsert_dashboard_config,
)
from dashboard_server import validated_config_tables as http_config_tables
from export_dashboard_data import load_app_config
from portable_config import (
    CONFIG_TABLES,
    InvalidConfigPayload,
    MissingConfigTableError,
    export_config_tables,
    restore_config_table,
)
from relationship_tools import ensure_relationship_table, load_relationships
from runtime_dependencies import load_duckdb
from security_utils import REDACTED_SECRET_VALUE
from sqlite_helpers import quote_identifier, table_columns
from storage_engine import WorkspaceStorageDescriptor
from stored_json import (
    contains_any_json_string,
    decode_coerced_json_object_or_empty,
    decode_coerced_json_or_default,
    decode_json_array_or_empty,
    decode_json_object_or_empty,
    decode_json_or_default,
    decode_nonnull_json_or_default,
    decode_stored_json,
)
from config_validation import CONFIG_TABLES as VALIDATION_CONFIG_TABLES, missing_config_tables
from system_status_service import missing_config_tables as status_missing_config_tables
from web_agent.context import activate_web_agent_context
from workspace_database import connect_workspace_database
import workspace_schema
from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE, RELATION_TABLE


USER_WORKSPACE_KEY = "regression-user"
WORKSPACE_KEY = "regression-shared-schema"


def assert_stored_json_read_policies() -> None:
    fallback = {"fallback": True}
    assert decode_json_or_default("null", fallback) is None
    assert decode_nonnull_json_or_default("null", fallback) is fallback
    assert decode_json_or_default({"raw": True}, fallback) is fallback
    assert decode_json_or_default("invalid", fallback) is fallback
    assert decode_nonnull_json_or_default("false", fallback) is False
    assert decode_json_object_or_empty(b'{"name": "value"}') == {"name": "value"}
    assert decode_json_object_or_empty("[1]") == {}
    assert decode_json_array_or_empty('{"name": "value"}') == []
    assert decode_json_array_or_empty(bytearray(b"[1, null]")) == [1, None]
    assert decode_stored_json("null") is None
    assert decode_coerced_json_or_default("null", fallback) is None
    assert decode_coerced_json_or_default("0", fallback) == 0
    assert decode_coerced_json_or_default(0, fallback) is fallback
    assert decode_coerced_json_or_default(7, fallback) == 7
    assert decode_coerced_json_or_default(b"null", fallback) is fallback
    assert decode_json_or_default(b"null", fallback) is None
    assert decode_coerced_json_or_default("{", fallback) is fallback
    assert decode_coerced_json_object_or_empty('{"name": "value"}') == {"name": "value"}
    for value in (None, "", "null", "[1]", "{", b'{"name": "value"}'):
        assert decode_coerced_json_object_or_empty(value) == {}
    assert decode_coerced_json_object_or_empty(None) is not decode_coerced_json_object_or_empty(None)

    class UnreadableText:
        def __init__(self, error: Exception) -> None:
            self.error = error

        def __str__(self) -> str:
            raise self.error

    for error in (TypeError("cannot convert"), ValueError("cannot convert")):
        assert decode_coerced_json_or_default(UnreadableText(error), fallback) is fallback
        assert decode_coerced_json_object_or_empty(UnreadableText(error)) == {}
    unexpected_error = RuntimeError("unexpected conversion failure")
    try:
        decode_coerced_json_or_default(UnreadableText(unexpected_error), fallback)
    except RuntimeError as error:
        assert error is unexpected_error
    else:
        raise AssertionError("Unexpected string conversion failures must still propagate")
    try:
        decode_stored_json({"already": "decoded"})
    except TypeError as error:
        assert str(error) == "持久化 JSON 必须是字符串"
    else:
        raise AssertionError("严格 JSON 解析必须拒绝未编码的值")

    config = {"key-only": [1, True, None, {"nested": "精确引用"}], "partial": "非精确引用后缀"}
    assert contains_any_json_string(config, {"unused", "精确引用"})
    assert not contains_any_json_string(config, {"key-only", "nested", "1", "True", "None", "引用"})
    assert not contains_any_json_string(config, set())


def assert_shared_table_name_owner() -> None:
    physical_names = {
        "CALCULATED_FIELD_TABLE": "计算字段",
        "DASHBOARD_CONFIG_TABLE": "仪表盘配置",
        "DASHBOARD_WIDGET_TABLE": "仪表盘模块",
        "IMPORT_POLICY_TABLE": "数据表导入策略",
        "LOCAL_SECRET_TABLE": "本地凭据",
        "METRIC_TABLE": "指标定义",
        "NAV_TABLE": "应用导航",
        "RELATION_TABLE": "数据源关系",
        "SEMANTIC_FIELD_TABLE": "字段语义配置",
        "TABLE_FIELD_TABLE": "表格字段配置",
        "TABLE_VIEW_TABLE": "表格视图",
        "TALENT_MAP_TABLE": "达人映射",
    }
    assert {name: getattr(workspace_schema, name) for name in physical_names} == physical_names
    table_names = frozenset(physical_names.values())
    quoted_table_reference = re.compile(r'\b(?:from|join|into|update|table)\s+"([^"]+)"', re.IGNORECASE)
    for path in (*ROOT.glob("*.py"), *(ROOT / "web_agent").rglob("*.py")):
        if path == ROOT / "workspace_schema.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.ImportFrom) and node.module != "workspace_schema":
                assert not physical_names.keys() & {alias.name for alias in node.names}, path
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id.isupper() and "TABLE" in target.id:
                        assert node.value.value not in table_names, f"{path}:{node.lineno} redeclares a table name"
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not table_names.intersection(quoted_table_reference.findall(node.value)), (
                    f"{path}:{node.lineno} embeds a shared table name in SQL"
                )
            if path.name != "bi_metadata.py":
                continue
            if isinstance(node, ast.ImportFrom):
                assert node.module != "dashboard_schema"
            elif isinstance(node, ast.Import):
                assert all(alias.name != "dashboard_schema" for alias in node.names)


def open_fixture(database: Path, workspace_key: str = WORKSPACE_KEY):
    if not database.exists():
        load_duckdb(ROOT).connect(str(database)).close()
    return connect_workspace_database(
        WorkspaceStorageDescriptor("duckdb", database, USER_WORKSPACE_KEY, workspace_key),
        purpose="shared-schema-owner-regression",
        project_root=ROOT,
    )


def workspace_info(workspace_key: str = WORKSPACE_KEY) -> dict[str, str]:
    return {
        "storageEngine": "duckdb",
        "key": workspace_key,
        "userWorkspaceKey": USER_WORKSPACE_KEY,
    }


def assert_portable_config_contract(connection) -> None:
    assert CLI_CONFIG_TABLES is VALIDATION_CONFIG_TABLES is CONFIG_TABLES
    assert status_missing_config_tables is missing_config_tables
    assert cli_config_tables is http_config_tables
    sample = cli_config_tables({"tables": {workspace_schema.NAV_TABLE: [{"id": 7}], "unknown": "ignored"}})
    assert tuple(sample) == CONFIG_TABLES
    assert sample[workspace_schema.NAV_TABLE] == [{"id": 7}]
    assert sample[workspace_schema.TABLE_FIELD_TABLE] == []
    nav, view = CONFIG_TABLES[:2]
    for config, table_name, message in (
        ({"tables": []}, None, "配置文件格式错误：缺少 tables"),
        ({"tables": {view: [None], nav: {}}}, nav, f"配置表内容必须是数组：{nav}"),
        ({"tables": {nav: [None]}}, nav, f"配置表每一行必须是对象：{nav}"),
    ):
        try:
            cli_config_tables(config)
        except InvalidConfigPayload as error:
            assert (error.table_name, str(error)) == (table_name, message)
        else:
            raise AssertionError("invalid portable configuration was accepted")
    assert len(CONFIG_TABLES) == 13
    ensure_connector_table(connection)
    connection.execute(
        f'INSERT INTO {quote_identifier(CONNECTOR_TABLE)} '
        '("连接器键", "连接器名称", "连接器类型", "配置JSON", "调度JSON", "创建时间", "更新时间") '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        ("fixture", "fixture", "file", '{"token":"synthetic-secret"}', "{}", "t0", "t0"),
    )

    exported = export_config_tables(connection)
    assert tuple(exported) == CONFIG_TABLES and exported[workspace_schema.NAV_TABLE] == []
    rows = exported[CONNECTOR_TABLE]
    assert json.loads(rows[0]["配置JSON"]) == {"token": REDACTED_SECRET_VALUE}
    rows[0]["调度JSON"] = " null "
    for normalize_nulls, expected in ((False, " null "), (True, "null")):
        assert restore_config_table(
            connection, CONNECTOR_TABLE, rows, normalize_connector_json_nulls=normalize_nulls,
        ) == 1
        stored = connection.execute(
            f'SELECT "id", "配置JSON", "调度JSON" FROM {quote_identifier(CONNECTOR_TABLE)}'
        ).fetchone()
        assert stored["id"] == rows[0]["id"]
        assert json.loads(stored["配置JSON"]) == {"token": "synthetic-secret"}
        assert stored["调度JSON"] == expected

    try:
        restore_config_table(connection, workspace_schema.NAV_TABLE, [], normalize_connector_json_nulls=True)
    except MissingConfigTableError as error:
        assert error.table_name == workspace_schema.NAV_TABLE
        assert str(error) == f"配置表不存在：{workspace_schema.NAV_TABLE}"
    else:
        raise AssertionError("missing portable table was accepted")


def schema_snapshot(connection) -> list[tuple]:
    return [
        tuple(row)
        for row in connection.execute(
            """
            SELECT table_name, sql
            FROM duckdb_tables()
            WHERE database_name = current_database()
              AND schema_name = current_schema()
              AND internal = false
              AND temporary = false
            ORDER BY table_name
            """
        ).fetchall()
    ]


def assert_planner_read_boundary() -> None:
    temp_root = ROOT / "tmp"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="planner-readonly-duckdb-", dir=temp_root) as temporary:
        db_path = Path(temporary) / "planner-readonly.duckdb"
        with closing(open_fixture(db_path)) as connection:
            for statement in (
                'CREATE TABLE "legacy_orders" ("id" BIGINT, "订单编号" TEXT, "金额" REAL)',
                "INSERT INTO \"legacy_orders\" VALUES (1, 'A-1', 12.5), (2, 'A-2', 20)",
                'CREATE TABLE "legacy_customers" ("id" BIGINT, "订单编号" TEXT)',
                "INSERT INTO \"legacy_customers\" VALUES (1, 'A-1')",
                '''CREATE TABLE "应用导航" (
                    "id" BIGINT,
                    "模块键" TEXT NOT NULL,
                    "模块名称" TEXT NOT NULL,
                    "模块类型" TEXT NOT NULL,
                    "数据表键" TEXT NOT NULL,
                    "排序" INTEGER NOT NULL DEFAULT 0
                )''',
                '''INSERT INTO "应用导航" ("模块键", "模块名称", "模块类型", "数据表键", "排序")
                   VALUES ('legacy-orders', '旧订单', 'table', 'legacy_orders', 10),
                          ('legacy-customers', '旧客户', 'table', 'legacy_customers', 20)''',
                f'''CREATE TABLE {quote_identifier(RELATION_TABLE)} (
                    "id" BIGINT,
                    "关系键" TEXT NOT NULL UNIQUE,
                    "关系名称" TEXT NOT NULL,
                    "左数据表键" TEXT NOT NULL,
                    "右数据表键" TEXT NOT NULL,
                    "字段映射JSON" TEXT NOT NULL,
                    "连接类型" TEXT NOT NULL DEFAULT 'left',
                    "启用" INTEGER NOT NULL DEFAULT 1,
                    "排序" INTEGER NOT NULL DEFAULT 0,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                )''',
                f'''INSERT INTO {quote_identifier(RELATION_TABLE)}
                    ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "创建时间", "更新时间")
                   VALUES ('legacy-relation', '旧订单客户', 'legacy_orders', 'legacy_customers',
                           '[{{"leftField":"订单编号","rightField":"订单编号"}}]', 'now', 'now')''',
                '''CREATE TABLE "字段语义配置" (
                    "id" BIGINT,
                    "数据表键" TEXT NOT NULL,
                    "字段名" TEXT NOT NULL,
                    "字段角色" TEXT NOT NULL,
                    "语义标签JSON" TEXT NOT NULL,
                    "分析用途JSON" TEXT NOT NULL,
                    "置信度" REAL NOT NULL,
                    "来源" TEXT NOT NULL,
                    "备注" TEXT NOT NULL,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                )''',
                '''INSERT INTO "字段语义配置"
                    ("数据表键", "字段名", "字段角色", "语义标签JSON", "分析用途JSON", "置信度", "来源", "备注", "创建时间", "更新时间")
                   VALUES ('legacy_orders', '金额', 'measure', '["amount"]', '{"aggregatable":true}', 1, 'manual', '', 'now', 'now')''',
                '''CREATE TABLE "指标定义" (
                    "id" BIGINT,
                    "指标键" TEXT COLLATE NOCASE NOT NULL UNIQUE,
                    "指标名称" TEXT NOT NULL,
                    "数据表键" TEXT NOT NULL,
                    "指标字段" TEXT NOT NULL,
                    "聚合方式" TEXT NOT NULL,
                    "时间字段" TEXT NOT NULL,
                    "筛选JSON" TEXT NOT NULL,
                    "格式JSON" TEXT NOT NULL,
                    "描述" TEXT NOT NULL,
                    "启用" INTEGER NOT NULL,
                    "来源" TEXT NOT NULL,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                )''',
                '''INSERT INTO "指标定义"
                    ("指标键", "指标名称", "数据表键", "指标字段", "聚合方式", "时间字段", "筛选JSON", "格式JSON", "描述", "启用", "来源", "创建时间", "更新时间")
                   VALUES ('legacy-amount', '金额合计', 'legacy_orders', '金额', 'sum', '', '[]', '{}', '', 1, 'manual', 'now', 'now')''',
                '''CREATE TABLE "计算字段" (
                    "id" BIGINT,
                    "字段键" TEXT NOT NULL UNIQUE,
                    "数据表键" TEXT NOT NULL,
                    "字段名" TEXT NOT NULL,
                    "显示名" TEXT NOT NULL,
                    "公式类型" TEXT NOT NULL,
                    "依赖字段JSON" TEXT NOT NULL,
                    "格式JSON" TEXT NOT NULL,
                    "启用" INTEGER NOT NULL,
                    "来源" TEXT NOT NULL,
                    "Agent可管理" INTEGER NOT NULL,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                )''',
                '''INSERT INTO "计算字段"
                    ("字段键", "数据表键", "字段名", "显示名", "公式类型", "依赖字段JSON", "格式JSON", "启用", "来源", "Agent可管理", "创建时间", "更新时间")
                   VALUES ('legacy-tax', 'legacy_orders', '含税金额', '含税金额', 'expression', '{}', '{}', 1, 'manual', 0, 'now', 'now'),
                          ('legacy-disabled', 'legacy_orders', '停用附加字段', '停用附加字段', 'expression', '{}', '{}', 0, 'manual', 0, 'now', 'now')''',
                f'''CREATE TABLE {quote_identifier(DASHBOARD_CONFIG_TABLE)} (
                    "id" BIGINT,
                    "配置键" TEXT NOT NULL UNIQUE,
                    "配置JSON" TEXT NOT NULL,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                )''',
                f'''INSERT INTO {quote_identifier(DASHBOARD_CONFIG_TABLE)}
                    ("配置键", "配置JSON", "创建时间", "更新时间")
                   VALUES ('legacy-dashboard', '{{"name":"旧看板"}}', 'now', 'now')''',
            ):
                connection.execute(statement)
            connection.commit()
            schema_before = schema_snapshot(connection)

        info = workspace_info()
        with closing(open_analysis_connection(
            db_path,
            workspace_key=WORKSPACE_KEY,
            workspace_info=info,
        )) as readonly:
            assert readonly.read_only is True
            assert load_navigation(readonly)[0]["createdBy"] == "manual"
            assert load_relationships(readonly)[0]["relationFilters"] == []
            legacy_metrics = list_metrics(readonly, "legacy_orders")
            assert legacy_metrics[0]["metricType"] == "basic"
            assert read_metric(readonly, "legacy-amount", "legacy_orders") == legacy_metrics[0]
            assert read_metric(readonly, "LEGACY-AMOUNT", "legacy_orders") is None
            assert read_metric(readonly, "legacy-amount", "other_orders") is None
            assert list_calculated_fields(readonly, "legacy_orders")[0]["valueType"] == "number"
            assert dashboard_exists(readonly, "legacy-dashboard")
            assert not dashboard_exists(readonly, "LEGACY-DASHBOARD")
            dashboard_context = dashboard_reference_context(readonly, "默认仪表盘")
            assert dashboard_context["selectedDashboard"] == {}
            assert dashboard_context["dashboards"] == [{"key": "legacy-dashboard", "name": "旧看板"}]
            try:
                readonly.execute('CREATE TABLE "must_not_write" ("id" INTEGER)')
            except Exception as error:
                message = str(error).lower()
                assert "readonly" in message or "read-only" in message or "只读" in message
            else:
                raise AssertionError("Planner connection accepted a schema write")

        with activate_web_agent_context(
            "none",
            user_workspace_key=USER_WORKSPACE_KEY,
            workspace_key=WORKSPACE_KEY,
        ):
            plan = build_analysis_plan(
                "统计旧订单的金额合计",
                db_path,
                workspace_key=WORKSPACE_KEY,
                workspace_info=info,
            )
            table_summary = build_analysis_plan(
                "旧订单有多少行和字段",
                db_path,
                workspace_key=WORKSPACE_KEY,
                workspace_info=info,
            )
        assert plan["matched"]["table"]["tableKey"] == "legacy_orders"
        assert table_summary["intent"] == "table-summary"
        assert table_summary["matched"]["table"]["columns"] == 3
        assert table_summary["llmPlan"]["plan"]["summary"] == "旧订单当前有 2 行、3 个业务字段。"

        with closing(open_fixture(db_path)) as connection:
            assert schema_snapshot(connection) == schema_before
            connection.execute(
                "INSERT INTO \"应用导航\" VALUES (3, 'legacy-orders-alias', '旧订单别名', 'table', 'legacy_orders', 30)"
            )
            tied_metrics = list_metrics(connection, "legacy_orders")
            assert {item["tableName"] for item in tied_metrics} == {"旧订单", "旧订单别名"}
            with patch.object(connection, "execute", wraps=connection.execute) as execute:
                assert read_metric(connection, "legacy-amount", "legacy_orders") == tied_metrics[0]
            catalog_reads = [call for call in execute.call_args_list if 'FROM "指标定义" m' in call.args[0]]
            assert len(catalog_reads) == 2, "tied legacy joins keep the existing catalog order"


def main() -> None:
    assert_stored_json_read_policies()
    assert_shared_table_name_owner()
    temp_root = ROOT / "tmp"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="shared-schema-owner-duckdb-", dir=temp_root) as temporary:
        temporary_path = Path(temporary)
        database = temporary_path / "schema-owner.duckdb"
        with closing(open_fixture(database, "schema-owner")) as connection:
            ensure_connector_table(connection)
            ensure_connector_table(connection)
            assert {"连接器键", "配置JSON", "调度JSON", "最近同步时间"}.issubset(
                table_columns(connection, CONNECTOR_TABLE)
            )

            connection.execute(
                f'''CREATE TABLE {quote_identifier(RELATION_TABLE)} (
                    "id" BIGINT,
                    "关系键" TEXT NOT NULL UNIQUE,
                    "关系名称" TEXT NOT NULL,
                    "左数据表键" TEXT NOT NULL,
                    "右数据表键" TEXT NOT NULL,
                    "字段映射JSON" TEXT NOT NULL,
                    "连接类型" TEXT NOT NULL DEFAULT 'left',
                    "启用" INTEGER NOT NULL DEFAULT 1,
                    "排序" INTEGER NOT NULL DEFAULT 0,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                )'''
            )
            ensure_relationship_table(connection)
            ensure_relationship_table(connection)
            assert "关系作用域JSON" in table_columns(connection, RELATION_TABLE)

            connection.execute(
                f'''CREATE TABLE {quote_identifier(DASHBOARD_CONFIG_TABLE)} (
                    "id" BIGINT,
                    "配置键" TEXT NOT NULL UNIQUE,
                    "配置JSON" TEXT NOT NULL,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                )'''
            )
            connection.execute(
                f'INSERT INTO {quote_identifier(DASHBOARD_CONFIG_TABLE)} '
                '("配置键", "配置JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?)',
                (
                    "dashboard-test",
                    json.dumps({"defaultTableKey": "table_29", "filters": [{"field": "状态"}]}, ensure_ascii=False),
                    "now",
                    "now",
                ),
            )
            assert migrate_dashboard_component_source_config(connection) == 1
            assert migrate_dashboard_component_source_config(connection) == 0
            dashboard_state = json.loads(connection.execute(
                f'SELECT "配置JSON" FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} WHERE "配置键" = ?',
                ("dashboard-test",),
            ).fetchone()[0])
            assert "defaultTableKey" not in dashboard_state
            assert dashboard_state["filters"] == [{"field": "状态"}]
            ensure_dashboard_tables(connection)
            ensure_dashboard_tables(connection)
            assert {"仪表盘键", "领域增强来源JSON"}.issubset(table_columns(connection, DASHBOARD_WIDGET_TABLE))
            assert "领域增强来源JSON" in table_columns(connection, DASHBOARD_CONFIG_TABLE)
            assert connection.execute(
                f'SELECT COUNT(*) FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} WHERE "配置键" = ?',
                ("default",),
            ).fetchone()[0] == 0
            provenance = '{"z": 1, "a": "原始来源"}'
            insert_dashboard_widget(connection, (
                "dashboard-test", "single", "单条", "text", "", "{\"raw\": 1}", 0, 20, "created", "updated",
            ))
            insert_dashboard_widgets(connection, [(
                "dashboard-test", "batch", "批量", "text", "", "{\"raw\": 2}", 1, 10, "created", "updated",
            )])
            insert_dashboard_widgets(connection, [(
                "dashboard-test", "provenance", "来源", "text", "", "{\"raw\": 3}", 1, 30,
                provenance, "created", "updated",
            )], with_provenance=True)
            widget_rows = connection.execute(
                f'SELECT "模块键", "配置JSON", "启用", "排序", "领域增强来源JSON", "创建时间", "更新时间" '
                f'FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} ORDER BY "id"'
            ).fetchall()
            assert [tuple(widget) for widget in widget_rows] == [
                ("single", '{"raw": 1}', 0, 20, "{}", "created", "updated"),
                ("batch", '{"raw": 2}', 1, 10, "{}", "created", "updated"),
                ("provenance", '{"raw": 3}', 1, 30, provenance, "created", "updated"),
            ]
            insert_dashboard_widgets(connection, [
                ("dashboard-test", "tied", "并列", "text", "", "{bad", 0, 10, "created", "updated"),
                ("a-first", "other", "其他", "text", "", "null", 1, 999, "created", "updated"),
            ])
            expected_widgets = [
                ("a-first", "other", "其他", "text", "", "null", 1, 999),
                ("dashboard-test", "batch", "批量", "text", "", '{"raw": 2}', 1, 10),
                ("dashboard-test", "tied", "并列", "text", "", "{bad", 0, 10),
                ("dashboard-test", "single", "单条", "text", "", '{"raw": 1}', 0, 20),
                ("dashboard-test", "provenance", "来源", "text", "", '{"raw": 3}', 1, 30),
            ]
            assert [tuple(row) for row in read_dashboard_widget_catalog_rows(connection)] == expected_widgets
            assert [tuple(row) for row in read_dashboard_widget_catalog_rows(connection, for_dashboard_payload=True)] == [
                (*expected_widgets[0], "{}"), (*expected_widgets[1], "{}"), (*expected_widgets[4], provenance),
            ]
            assert [tuple(row) for row in read_dashboard_snapshot_widget_rows(connection, "dashboard-test")] == [
                row[1:] for row in expected_widgets[1:]
            ]
            assert tuple(read_dashboard_widget_row(connection, "tied")) == expected_widgets[2]
            assert read_dashboard_widget_row(connection, "TIED") is None
            raw_config = '{"z": 1,"a": "原始配置"}'
            update_dashboard_config_json(connection, "dashboard-test", raw_config, "updated")
            update_dashboard_config_json(connection, "DASHBOARD-TEST", "{}", "missing")
            row = connection.execute(
                f'SELECT "配置JSON", "更新时间" FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} WHERE "配置键" = ?',
                ("dashboard-test",),
            ).fetchone()
            assert (row[0], row[1]) == (raw_config, "updated")
            assert not dashboard_exists(connection, "DASHBOARD-TEST")
            connection.execute(
                f'UPDATE {quote_identifier(DASHBOARD_CONFIG_TABLE)} SET "id" = 40 WHERE "配置键" = ?',
                ("dashboard-test",),
            )
            connection.execute(
                f'INSERT INTO {quote_identifier(DASHBOARD_CONFIG_TABLE)} '
                '("id", "配置键", "配置JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?, ?)',
                (10, "z-legacy-malformed", "{bad", "now", "now"),
            )
            assert [(row["配置键"], row["配置JSON"]) for row in read_dashboard_config_catalog_rows(connection)] == [
                ("z-legacy-malformed", "{bad"),
                ("dashboard-test", raw_config),
            ]
            update_dashboard_config_json(
                connection, "dashboard-test", raw_config, "updated",
                provenance_json='{"packKey":"fixture-pack","appliedAt":"fixture-date"}',
            )
            cli_catalog = list(read_dashboard_catalog(connection))
            dashboard_catalog = list(read_dashboard_catalog(connection, for_dashboard_payload=True))
            assert [(item["key"], item["sort"], state) for item, state in cli_catalog] == [
                ("z-legacy-malformed", 10, {}), ("dashboard-test", 20, {"z": 1, "a": "原始配置"}),
            ]
            assert cli_catalog[1][0]["domainEnhancementSource"] == {}
            assert dashboard_catalog[1][0]["domainEnhancementSource"]["packKey"] == "fixture-pack"
            stored_order = connection.execute(
                f'SELECT "配置键", "配置JSON" FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)}'
            ).fetchall()
            assert [tuple(row) for row in read_dashboard_config_catalog_rows(connection, order_by_id=False)] == [
                tuple(row) for row in stored_order
            ]
            connection.commit()

        blank_database = temporary_path / "blank.duckdb"
        with closing(open_fixture(blank_database, "blank")) as blank_connection:
            assert_portable_config_contract(blank_connection)
            ensure_dashboard_tables(blank_connection)
            ensure_dashboard_tables(blank_connection)
            blank_config = load_app_config(blank_connection)
            assert blank_config["dashboards"] == []
            assert blank_config["dashboardModules"] == []
            assert blank_config["dashboardState"] == {}

            insert_dashboard_config(
                blank_connection, "test-config", '{"name":"配置"}', "created", created_by="agent", agent_managed=1,
            )
            row = read_dashboard_config_row(blank_connection, "test-config", with_provenance=True)
            assert tuple(row) == ('{"name":"配置"}', "{}")
            upsert_dashboard_config(blank_connection, "test-config", "{}", "first", provenance_json="null")
            upsert_dashboard_config(blank_connection, "test-config", '{"raw": 1}', "edited")
            row = read_dashboard_config_row(blank_connection, "test-config", with_provenance=True)
            assert tuple(row) == ('{"raw": 1}', "null")
            metadata = blank_connection.execute(
                f'SELECT "创建来源", "Agent可管理", "创建时间", "更新时间" FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} '
                'WHERE "配置键" = ?',
                ("test-config",),
            ).fetchone()
            assert tuple(metadata) == ("agent", 1, "created", "edited")
            for key, sort in (("z-later", 20), ("b-first", 1), ("a-first", 1)):
                insert_dashboard_config(
                    blank_connection, key, json.dumps({"sort": sort}), "created", created_by="manual", agent_managed=0,
                )
            with patch.object(bi_metadata, "LLM_PROJECT_ROOT", temporary_path):
                dashboard_rows = load_app_config(blank_connection)["dashboards"]
            assert [(dashboard["key"], dashboard["sort"]) for dashboard in dashboard_rows] == [
                ("a-first", 1), ("b-first", 1), ("test-config", 10), ("z-later", 20),
            ]
            blank_connection.commit()

    assert_planner_read_boundary()
    print(json.dumps({
        "ok": True,
        "schemas": [CONNECTOR_TABLE, RELATION_TABLE, DASHBOARD_CONFIG_TABLE],
        "plannerReadOnly": True,
        "engine": "duckdb",
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

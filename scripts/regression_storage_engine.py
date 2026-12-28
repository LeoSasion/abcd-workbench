from __future__ import annotations

import json
import hashlib
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import openpyxl


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from settings_registry import ensure_settings_migrated
from dashboard_schema import ensure_dashboard_tables
import runtime_dependencies
import storage_migration as storage_migration_module
import workspace_registry as workspace_registry_module
from runtime_dependencies import RUNTIME_DEPENDENCIES, load_duckdb
import import_dashboard_data as import_dashboard_data_module
from export_dashboard_data import build_payload
from field_profiles import ensure_field_profile_cache_table
from import_dashboard_data import save_import_policy, stage_uploaded_table
from import_job_schema import (
    IMPORT_EXECUTION_JOB_TABLE,
    IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN,
    IMPORT_UPLOAD_TABLE,
    import_staging_table_name,
)
from import_job_runtime import (
    ImportRuntimeConflict,
    commit_synchronous_import_job,
    create_import_job,
    get_import_job,
    get_upload,
    mark_upload_consumed,
    persist_upload_stream,
    prepare_synchronous_import_job,
    update_import_job,
    update_upload_staging,
)
from storage_engine import (
    DuckDBSnapshotAdapter,
    StorageEngineError,
    StorageMigrationError,
    WorkspaceStore,
    WorkspaceStorageDescriptor,
    create_blank_duckdb_database,
    duckdb_runtime_limits,
    workspace_store,
)
from storage_migration import migrate_sqlite_database_to_duckdb
import scripts.coding_agent_migrate_workspace_storage as coding_agent_storage_migration
from scripts.coding_agent_migrate_workspace_storage import (
    CodingAgentStorageMigrationError,
    inspect_workspace_storage_migration,
    prepare_workspace_storage_migration,
    switch_workspace_storage_migration,
)
from workspace_paths import registry_path
from workspace_recovery import recover_pending_workspace_mutations
from workspace_registry import (
    DEFAULT_USER_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_KEY,
    activate_workspace_duckdb_candidate,
    create_workspace,
    create_user_workspace,
    delete_workspace,
    find_workspace,
    list_workspace_mutation_intents,
    load_workspace_registry,
    prepare_workspace_duckdb_candidate,
    resolve_workspace_storage_path,
    resolve_workspace_store,
    rollback_workspace_duckdb_activation,
    set_workspace_status,
    verify_workspace_snapshot,
)
from workspace_snapshot import (
    _sanitize_snapshot_database,
    create_workspace_snapshot,
    restore_workspace_snapshot,
)
from workspace_database import connect_workspace_database, engine_identity_column_sql
from web_agent.context import activate_web_agent_context
from web_agent.domain_packs import NO_DOMAIN_PACK
from web_agent.operation_handlers import _metadata_rows_digest, build_web_agent_operation_context_digest
from regression_performance_safety import test_persistent_import_http_lifecycle
from tabular_file_utils import detect_csv_encoding, iter_csv_rows, read_csv_header
from web_agent.application_service import execute_web_agent_workflow_step
from web_agent.workflow import new_workflow
from analysis_planner import build_analysis_plan
from operation_runtime import TaskHandlerDefinition, TaskSpec
import dashboard_server
import talent_map_service
from product_hardening import AUDIT_EVENT_TABLE, AuditEventSpec, ensure_product_hardening_tables
from product_hardening import record_audit_event
from relationship_tools import ensure_relationship_table
from calculated_fields import signed_amount_expression
from formula_engine import ast_to_sql, parse_and_validate_formula
from sqlite_helpers import quote_identifier, table_columns
from source_lifecycle import build_source_cleanup_plan, cleanup_source
from talent_map_service import (
    apply_talent_map_import,
    ensure_talent_map_table,
    preview_talent_map_import,
)


class _DuckDBWebAgentContext:
    def __init__(self) -> None:
        self.progress_events: list[tuple[str, int | None, str]] = []

    def check_canceled(self) -> None:
        return None

    def progress(
        self,
        stage: str,
        progress: int | None,
        message: str,
        data: dict[str, object] | None = None,
    ) -> None:
        self.progress_events.append((stage, progress, message))


def _verify_duckdb_numeric_precision() -> None:
    expression = signed_amount_expression("direction", "amount")
    assert " AS DOUBLE)" in expression and " AS REAL)" not in expression
    metric_ast = parse_and_validate_formula(
        "SUM(IF(ROUND(SAFE_DIVIDE([due],[refund]),1)=2,[refund],0))",
        mode="aggregate",
        available_fields={"due", "refund"},
    )
    metric_expression = ast_to_sql(metric_ast, mode="aggregate", resolve_field=quote_identifier)
    duckdb = load_duckdb(ROOT)
    duckdb_connection = duckdb.connect(
        ":memory:",
        config={
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
            "allow_unsigned_extensions": "false",
            "enable_external_access": "false",
        },
    )
    try:
        duckdb_connection.execute(
            'CREATE TABLE sample ("direction" VARCHAR, "amount" VARCHAR, "due" VARCHAR, "refund" VARCHAR)'
        )
        duckdb_connection.execute('INSERT INTO sample VALUES (?, ?, ?, ?)', ["出账", "9.77", "20", "10"])
        duckdb_value = duckdb_connection.execute(f"SELECT {expression} FROM sample").fetchone()[0]
        duckdb_metric = duckdb_connection.execute(f"SELECT {metric_expression} FROM sample").fetchone()[0]
    finally:
        duckdb_connection.close()
    assert duckdb_value == -9.77, duckdb_value
    assert duckdb_metric == 10, duckdb_metric


def _http_json(
    base_url: str,
    method: str,
    route: str,
    payload: dict[str, object] | None = None,
) -> tuple[int, dict[str, object]]:
    request = Request(
        f"{base_url}{route}",
        data=json.dumps(payload or {}).encode("utf-8") if method != "GET" else None,
        headers={
            "Content-Type": "application/json",
            "X-BI-User-Workspace-Key": DEFAULT_USER_WORKSPACE_KEY,
            "X-BI-Workspace-Key": DEFAULT_WORKSPACE_KEY,
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


def _verify_duckdb_web_agent_http(project_root: Path, registry_database: Path) -> None:
    _, registered_store = resolve_workspace_store(
        project_root,
        registry_database,
        DEFAULT_WORKSPACE_KEY,
        expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
    )
    duckdb_path = registered_store.database_path.resolve()
    previous_root = dashboard_server.ROOT
    previous_database = dashboard_server.DB_PATH
    dashboard_server.ROOT = project_root
    dashboard_server.DB_PATH = registry_database
    dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
    dashboard_server.WEB_AGENT_SCHEDULERS.clear()
    dashboard_server.TABLE_QUERY_CACHE.clear()
    server = dashboard_server.DashboardHttpServer(("127.0.0.1", 0), dashboard_server.DashboardHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"

    def wait_terminal(run_key: str, *, timeout: float = 10) -> dict[str, object]:
        deadline = time.time() + timeout
        terminal: dict[str, object] = {}
        while time.time() < deadline:
            status, run_payload = _http_json(base_url, "GET", f"/api/web-agent/runs/{run_key}")
            assert status == 200, run_payload
            terminal = dict(run_payload["agentRun"])
            if terminal.get("status") in {"succeeded", "failed", "canceled", "timed-out"}:
                return terminal
            time.sleep(0.05)
        return terminal

    try:
        status, created = _http_json(
            base_url,
            "POST",
            "/api/web-agent/runs",
            {
                "eventType": "start-request",
                "prompt": "订单有多少行和字段",
                "requestId": "storage-regression-duckdb-http-ask",
            },
        )
        assert status == 202, created
        run_key = str(dict(created["agentRun"])["runKey"])
        terminal = wait_terminal(run_key, timeout=30)
        assert terminal.get("status") == "succeeded", terminal
        assert terminal.get("userWorkspaceKey") == DEFAULT_USER_WORKSPACE_KEY
        assert terminal.get("workspaceKey") == DEFAULT_WORKSPACE_KEY
        task_scope = dict(dict(terminal.get("taskSpec") or {}).get("scope") or {})
        assert task_scope.get("actor") == "local-owner"
        assert task_scope.get("role") == "owner"
        result = terminal.get("result") if isinstance(terminal.get("result"), dict) else {}
        agent_ask = result.get("agentAsk") if isinstance(result.get("agentAsk"), dict) else {}
        assert agent_ask.get("matched", {}).get("table", {}).get("tableKey") == "订单"
        assert terminal.get("finishedAt") and int(terminal.get("lastSequence") or 0) >= 2

        scheduler = dashboard_server.web_agent_scheduler(
            duckdb_path,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        backend = scheduler.backends.get("thread")
        assert backend is not None and backend.policy == "thread"
        original_handler = scheduler.handler_registry.get("web-agent.ask")

        def cooperative_slow_handler(context, _payload):
            while True:
                context.check_canceled()
                time.sleep(0.01)

        scheduler.handler_registry._handlers["web-agent.ask"] = TaskHandlerDefinition(
            kind="web-agent.ask",
            execute=cooperative_slow_handler,
            allowed_backends=frozenset({"thread"}),
        )
        try:
            status, cancel_created = _http_json(
                base_url,
                "POST",
                "/api/web-agent/runs",
                {
                    "eventType": "start-request",
                    "prompt": "取消中的 DuckDB 分析",
                    "requestId": "storage-regression-duckdb-http-cancel",
                },
            )
            assert status == 202, cancel_created
            cancel_key = str(dict(cancel_created["agentRun"])["runKey"])
            status, cancel_receipt = _http_json(
                base_url,
                "POST",
                f"/api/web-agent/runs/{cancel_key}/cancel",
                {},
            )
            assert status == 200, cancel_receipt
            canceled = wait_terminal(cancel_key)
            assert canceled.get("status") == "canceled", canceled

            timeout_workflow = new_workflow(prompt="超时中的 DuckDB 分析")
            timeout_spec = TaskSpec.create(
                operation_key="run_storage_duckdb_timeout",
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
                kind="web-agent.ask",
                payload={
                    "_agentRun": {
                        "sessionKey": "session_storage_duckdb_timeout",
                        "workflowKey": timeout_workflow["workflowKey"],
                        "title": "DuckDB 超时回归",
                        "stage": timeout_workflow["stage"],
                    },
                    "request": {"workflowState": timeout_workflow},
                },
                timeout_seconds=0.05,
                backend_policy="thread",
                persistence_policy="durable",
                context_digest=dashboard_server.web_agent_operation_context_digest(
                    duckdb_path,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                ),
                actor="local-owner",
                role="owner",
            )
            scheduler.submit(timeout_spec, dispatch=True)
            timed_out = wait_terminal(timeout_spec.operation_key)
            assert timed_out.get("status") == "timed-out", timed_out
            assert dict(timed_out.get("error") or {}).get("code") == "OPERATION_TIMED_OUT"
        finally:
            scheduler.handler_registry._handlers["web-agent.ask"] = original_handler

        interrupted_workflow = new_workflow(prompt="重启恢复中的 DuckDB 分析")
        interrupted_spec = TaskSpec.create(
            operation_key="run_storage_duckdb_restart",
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            workspace_key=DEFAULT_WORKSPACE_KEY,
            kind="web-agent.ask",
            payload={
                "_agentRun": {
                    "sessionKey": "session_storage_duckdb_restart",
                    "workflowKey": interrupted_workflow["workflowKey"],
                    "title": "DuckDB 重启恢复回归",
                    "stage": interrupted_workflow["stage"],
                },
                "request": {"workflowState": interrupted_workflow},
            },
            timeout_seconds=120,
            backend_policy="thread",
            persistence_policy="durable",
            actor="local-owner",
            role="owner",
        )
        scheduler.submit(interrupted_spec, dispatch=False)
        scheduler.start(
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            interrupted_spec.operation_key,
            actor="local-owner",
            role="owner",
        )
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        dashboard_server.shutdown_web_agent_schedulers()
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
        recovered = dashboard_server.initialize_web_agent_service(
            duckdb_path,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        assert any(item["operationKey"] == interrupted_spec.operation_key for item in recovered)
        server = dashboard_server.DashboardHttpServer(("127.0.0.1", 0), dashboard_server.DashboardHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"
        recovered_run = wait_terminal(interrupted_spec.operation_key)
        assert recovered_run.get("status") == "failed", recovered_run
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        dashboard_server.shutdown_web_agent_schedulers()
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
        dashboard_server.TABLE_QUERY_CACHE.clear()
        dashboard_server.ROOT = previous_root
        dashboard_server.DB_PATH = previous_database


def _create_sqlite_fixture(path: Path, *, with_partial_index: bool = False) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(
            """
            CREATE TABLE "订单" (
                "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                "订单号" TEXT NOT NULL,
                "金额" REAL DEFAULT 0,
                "原始编码" TEXT,
                "内容" BLOB
            );
            CREATE UNIQUE INDEX "idx_order_number" ON "订单" ("订单号");
            INSERT INTO "订单" ("订单号", "金额", "原始编码", "内容")
            VALUES ('A-001', 12.5, '00123', X'00FF'), ('A-002', NULL, NULL, NULL);
            """
        )
        if with_partial_index:
            connection.execute(
                'CREATE UNIQUE INDEX "idx_partial" ON "订单" ("原始编码") '
                'WHERE "原始编码" IS NOT NULL'
            )
        connection.commit()


def _register_legacy_sqlite_default(project: Path, source: Path) -> None:
    """Register an explicit historical SQLite workspace for offline migration tests."""

    load_workspace_registry(project, source)
    payload = json.loads(registry_path(project).read_text(encoding="utf-8"))
    workspace = next(
        item for item in payload["workspaces"]
        if item["userWorkspaceKey"] == DEFAULT_USER_WORKSPACE_KEY
        and item["key"] == DEFAULT_WORKSPACE_KEY
    )
    workspace["storageEngine"] = "sqlite"
    workspace["databasePath"] = source.resolve().relative_to(project.resolve()).as_posix()
    registry_path(project).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    load_workspace_registry(project, source)


def _write_import_files(root: Path) -> tuple[Path, Path]:
    upload_root = root / "uploads"
    upload_root.mkdir()
    csv_path = upload_root / "orders.csv"
    csv_path.write_text("订单号,原始编码\nA-003,00007\nA-004,00008\n", encoding="utf-8")

    xlsx_path = upload_root / "orders.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["订单号", "原始编码"])
    sheet.append(["A-005", "00009"])
    sheet.append(["A-006", "00010"])
    sheet["Z100"].font = openpyxl.styles.Font(size=72)
    workbook.save(xlsx_path)
    workbook.close()
    return csv_path, xlsx_path


def _verify_duckdb_effective_excel_staging(path: Path, store: WorkspaceStore) -> None:
    """Formatting-only worksheet cells must not become fields or rows."""

    staging_table = "__abcd_import_stage_abcdef0123456789abcdef01"
    with connect_workspace_database(
        store.descriptor,
        purpose="import",
        project_root=store.project_root,
        close_on_context_exit=True,
    ) as connection:
        try:
            staged = stage_uploaded_table(
                connection,
                staging_table,
                path.name,
                path,
                import_engine=store.import_engine(),
                allowed_root=path.parent,
            )
            assert staged["parser"] == "fastexcel-arrow", staged
            assert staged["headers"] == ["订单号", "原始编码"], staged
            assert staged["rowCount"] == 2, staged
            empty_path = path.with_name("headers-only.xlsx")
            workbook = openpyxl.Workbook()
            workbook.active.append(staged["headers"])
            workbook.save(empty_path)
            workbook.close()
            try:
                stage_uploaded_table(
                    connection, staging_table, empty_path.name, empty_path,
                    import_engine=store.import_engine(), allowed_root=empty_path.parent,
                )
            except import_dashboard_data_module.ImportValidationError as error:
                assert "没有可写入的数据行" in str(error), error
            else:
                raise AssertionError("Excel 只有表头时必须按空数据文件拒绝导入")
            assert not connection.execute(f'SELECT "__row_no" FROM "{staging_table}"').fetchall()
        finally:
            connection.execute(f'DROP TABLE IF EXISTS "{staging_table}"')


def _verify_duckdb_windowed_excel_staging(root: Path, store: WorkspaceStore) -> None:
    """Keep fastexcel paging exact beyond three complete 65,536-row windows."""

    total_rows = 65_536 * 3 + 17
    path = root / "uploads" / "windowed-orders.xlsx"
    workbook = openpyxl.Workbook(write_only=True)
    sheet = workbook.create_sheet("Data")
    sheet.append(["row_key", "payload"])
    for row_number in range(1, total_rows + 1):
        sheet.append([f"row-{row_number:06d}", f"value-{row_number}"])
    workbook.save(path)
    workbook.close()

    staging_table = "__abcd_import_stage_0123456789abcdef01234567"
    with connect_workspace_database(
        store.descriptor,
        purpose="import",
        project_root=store.project_root,
        close_on_context_exit=True,
    ) as connection:
        try:
            staged = stage_uploaded_table(
                connection,
                staging_table,
                path.name,
                path,
                import_engine=store.import_engine(),
                allowed_root=path.parent,
            )
            assert staged["parser"] == "fastexcel-arrow", staged
            assert staged["rowCount"] == total_rows, staged
            positions = (65_536, 65_537, total_rows)
            expected = {
                number: (f"row-{number:06d}", f"value-{number}") for number in positions
            }
            staged_rows = connection.execute(
                f'SELECT "__row_no", "row_key", "payload" FROM "{staging_table}" '
                'WHERE "__row_no" IN (?, ?, ?)',
                positions,
            ).fetchall()
            assert {number: (key, value) for number, key, value in staged_rows} == expected

            row_count = 0
            fallback_samples = {}
            fastexcel = runtime_dependencies.load_fastexcel(ROOT)
            with patch.object(fastexcel, "read_excel", wraps=fastexcel.read_excel) as open_workbook:
                with import_dashboard_data_module.open_fastexcel_table(path) as (header, rows):
                    assert header == ["row_key", "payload"]
                    for sheet_row, row in rows:
                        row_count += 1
                        assert sheet_row == row_count + 1, (sheet_row, row_count)
                        if row_count in expected:
                            fallback_samples[row_count] = (row["row_key"], row["payload"])
                assert open_workbook.call_count == 1
            assert row_count == total_rows
            assert fallback_samples == expected
        finally:
            connection.execute(f'DROP TABLE IF EXISTS "{staging_table}"')


def _write_csv_equivalence_files(root: Path) -> list[Path]:
    upload_root = root / "uploads"
    files = [
        ("clean-utf8.csv", "键,空白,BOM值,单引号,长数字,键\n A-1 , \t ,\ufeff\t value ,'文本,'00123456789012345678901234567890,重复字段\n", "utf-8-sig"),
        ("clean-gb18030.csv", "订单号,名称,长数字\n A-2 ,'简体中文,'00123456789012345678901234567891\n", "gb18030"),
        ("clean-big5.csv", "訂單號,名稱,長數字\n A-3 ,'繁體中文,'00123456789012345678901234567892\n", "big5"),
    ]
    paths: list[Path] = []
    for filename, content, encoding in files:
        path = upload_root / filename
        path.write_bytes(content.encode(encoding))
        paths.append(path)
    return paths


def _write_full_order_preview_file(root: Path) -> Path:
    preview_path = root / "uploads" / "orders-full.csv"
    preview_path.write_text(
        "订单号,金额,原始编码,内容\nA-008,18.5,00012,preview\n",
        encoding="utf-8",
    )
    return preview_path


def _add_cli_fixture_metadata(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(
            """
            CREATE TABLE "应用导航" (
                "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                "模块键" TEXT NOT NULL UNIQUE,
                "模块名称" TEXT NOT NULL,
                "模块类型" TEXT NOT NULL,
                "数据表键" TEXT NOT NULL,
                "排序" INTEGER NOT NULL DEFAULT 0,
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL
            );
            INSERT INTO "应用导航"
            ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间")
            VALUES ('module_orders', '订单', 'table', '订单', 10, '2026-08-13T00:00:00', '2026-08-13T00:00:00');
            CREATE TABLE "表格字段配置" (
                "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                "数据表键" TEXT NOT NULL,
                "字段名" TEXT NOT NULL,
                "显示名" TEXT NOT NULL,
                "字段类型" TEXT NOT NULL,
                "可筛选" INTEGER NOT NULL DEFAULT 1,
                "可排序" INTEGER NOT NULL DEFAULT 1,
                "默认显示" INTEGER NOT NULL DEFAULT 1,
                "宽度" INTEGER NOT NULL DEFAULT 160,
                "排序" INTEGER NOT NULL DEFAULT 0,
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL,
                UNIQUE("数据表键", "字段名")
            );
            """
        )
        connection.commit()


def _add_product_validation_assets(path: Path, *, storage_engine: str = "sqlite") -> None:
    if storage_engine == "duckdb":
        connection_context = connect_workspace_database(
            WorkspaceStorageDescriptor(
                "duckdb",
                path,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
            ),
            purpose="regression-product-validation-assets",
            project_root=ROOT,
            close_on_context_exit=True,
        )
    else:
        connection_context = closing(sqlite3.connect(path))
    with connection_context as connection:
        if storage_engine == "sqlite":
            connection.row_factory = sqlite3.Row
        view_identity = (
            engine_identity_column_sql(connection, "表格视图")
            if storage_engine == "duckdb"
            else "INTEGER PRIMARY KEY AUTOINCREMENT"
        )
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS "表格视图" (
                "id" {view_identity},
                "视图键" TEXT NOT NULL UNIQUE,
                "模块键" TEXT NOT NULL,
                "视图名称" TEXT NOT NULL,
                "标签名" TEXT NOT NULL DEFAULT '',
                "数据表键" TEXT NOT NULL,
                "配置JSON" TEXT NOT NULL DEFAULT '{{}}',
                "排序" INTEGER NOT NULL DEFAULT 0,
                "创建来源" TEXT NOT NULL DEFAULT 'manual',
                "Agent可管理" INTEGER NOT NULL DEFAULT 0,
                "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL
            )
            """
        )
        if storage_engine == "duckdb":
            ensure_relationship_table(connection)
            ensure_dashboard_tables(connection)
            ensure_product_hardening_tables(connection)
        else:
            # Historical SQLite is constructed only as inert migration input.
            # Normal schema initialization is intentionally DuckDB-only.
            connection.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS "数据源关系" (
                    "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                    "关系键" TEXT NOT NULL UNIQUE,
                    "关系名称" TEXT NOT NULL,
                    "左数据表键" TEXT NOT NULL,
                    "右数据表键" TEXT NOT NULL,
                    "字段映射JSON" TEXT NOT NULL,
                    "关系作用域JSON" TEXT NOT NULL DEFAULT '{{}}',
                    "连接类型" TEXT NOT NULL DEFAULT 'left',
                    "启用" INTEGER NOT NULL DEFAULT 1,
                    "排序" INTEGER NOT NULL DEFAULT 0,
                    "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS "仪表盘模块" (
                    "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                    "仪表盘键" TEXT NOT NULL DEFAULT 'default',
                    "模块键" TEXT NOT NULL UNIQUE,
                    "标题" TEXT NOT NULL,
                    "图表类型" TEXT NOT NULL,
                    "数据源键" TEXT NOT NULL,
                    "配置JSON" TEXT NOT NULL,
                    "启用" INTEGER NOT NULL DEFAULT 1,
                    "排序" INTEGER NOT NULL DEFAULT 0,
                    "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS "仪表盘配置" (
                    "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                    "配置键" TEXT NOT NULL UNIQUE,
                    "配置JSON" TEXT NOT NULL,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS {quote_identifier(AUDIT_EVENT_TABLE)} (
                    "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                    "事件键" TEXT NOT NULL DEFAULT '',
                    "请求幂等键" TEXT NOT NULL DEFAULT '',
                    "作用域幂等键" TEXT,
                    "用户工作区键" TEXT NOT NULL,
                    "沙盒工作区键" TEXT NOT NULL,
                    "操作者" TEXT NOT NULL,
                    "角色" TEXT NOT NULL,
                    "来源" TEXT NOT NULL,
                    "对象类型" TEXT NOT NULL,
                    "对象键" TEXT NOT NULL,
                    "动作" TEXT NOT NULL,
                    "状态" TEXT NOT NULL,
                    "详情JSON" TEXT NOT NULL DEFAULT '{{}}',
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL DEFAULT ''
                );
                CREATE UNIQUE INDEX IF NOT EXISTS "idx_legacy_audit_event_key"
                    ON {quote_identifier(AUDIT_EVENT_TABLE)} ("事件键");
                CREATE UNIQUE INDEX IF NOT EXISTS "idx_legacy_audit_scope_request"
                    ON {quote_identifier(AUDIT_EVENT_TABLE)}
                    ("用户工作区键", "沙盒工作区键", "作用域幂等键");
                """
            )
        timestamp = "2026-08-13T00:00:00"
        connection.execute(
            'INSERT INTO "表格视图" '
            '("视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON", "排序", '
            '"创建来源", "Agent可管理", "领域增强来源JSON", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                "view_storage_validation",
                "module_orders",
                "迁移验证视图",
                "",
                "订单",
                json.dumps({
                    "columns": ["订单号", "金额"],
                    "filters": [{"field": "金额", "operator": "gte", "value": "10", "enabled": True}],
                    "sort": {"field": "订单号", "direction": "asc"},
                }, ensure_ascii=False, separators=(",", ":")),
                10,
                "manual",
                0,
                "{}",
                timestamp,
                timestamp,
            ),
        )
        valid_scope = {
            "validation": {
                "status": "validated",
                "metrics": {"leftRows": 2, "matchedLeftRows": 2, "rowInflationRate": 1},
                "issues": [],
            }
        }
        connection.execute(
            'INSERT INTO "数据源关系" '
            '("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", '
            '"连接类型", "启用", "排序", "领域增强来源JSON", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                "rel_storage_validation",
                "订单自关联验证",
                "订单",
                "订单",
                '[{"leftField":"订单号","rightField":"订单号"}]',
                json.dumps(valid_scope, ensure_ascii=False, separators=(",", ":")),
                "left",
                1,
                10,
                "{}",
                timestamp,
                timestamp,
            ),
        )
        connection.execute(
            'INSERT INTO "数据源关系" '
            '("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", '
            '"连接类型", "启用", "排序", "领域增强来源JSON", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                "rel_storage_validation_invalid",
                "预存无效关系",
                "订单",
                "订单",
                '[{"leftField":"已删除字段","rightField":"订单号"}]',
                "{}",
                "left",
                1,
                20,
                "{}",
                timestamp,
                timestamp,
            ),
        )
        connection.execute(
            'INSERT INTO "仪表盘配置" ("配置键", "配置JSON", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?)',
            (
                "dashboard_storage_validation",
                json.dumps({"name": "迁移验证看板", "filters": []}, ensure_ascii=False, separators=(",", ":")),
                timestamp,
                timestamp,
            ),
        )
        connection.execute(
            'INSERT INTO "仪表盘模块" '
            '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", '
            '"领域增强来源JSON", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                "dashboard_storage_validation",
                "widget_storage_metric",
                "订单金额",
                "metric",
                "订单",
                json.dumps({
                    "dataMode": "table", "measure": "金额", "aggregation": "sum", "filters": [],
                }, ensure_ascii=False, separators=(",", ":")),
                1,
                10,
                "{}",
                timestamp,
                timestamp,
            ),
        )
        connection.execute(
            'INSERT INTO "仪表盘模块" '
            '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", '
            '"领域增强来源JSON", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                "dashboard_storage_validation",
                "widget_storage_relationship",
                "订单关联行数",
                "metric",
                "订单",
                json.dumps({
                    "dataMode": "relationship",
                    "relationship": {
                        "relationKey": "rel_storage_validation",
                        "leftTableKey": "订单",
                        "rightTableKey": "订单",
                        "fieldMappings": [{"leftField": "订单号", "rightField": "订单号"}],
                        "joinType": "left",
                        "groupFields": [],
                        "aggregation": "count",
                    },
                    "topN": 12,
                    "sortBy": "metric",
                    "sortDirection": "desc",
                }, ensure_ascii=False, separators=(",", ":")),
                1,
                20,
                "{}",
                timestamp,
                timestamp,
            ),
        )
        if storage_engine == "duckdb":
            record_audit_event(
                connection,
                event_key="audit-storage-product-validation",
                request_key="audit-storage-product-validation",
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
                actor="regression",
                role="owner",
                source="regression",
                object_type="storage-migration",
                object_key=DEFAULT_WORKSPACE_KEY,
                action="validate",
                status="success",
                details={"fixture": True},
                created_at=timestamp,
                updated_at=timestamp,
            )
        else:
            connection.execute(
                f'INSERT INTO {quote_identifier(AUDIT_EVENT_TABLE)} '
                '("事件键", "请求幂等键", "作用域幂等键", "用户工作区键", "沙盒工作区键", '
                '"操作者", "角色", "来源", "对象类型", "对象键", "动作", "状态", "详情JSON", '
                '"创建时间", "更新时间") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    "audit-storage-product-validation",
                    "audit-storage-product-validation",
                    "audit-storage-product-validation",
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    "regression",
                    "owner",
                    "regression",
                    "storage-migration",
                    DEFAULT_WORKSPACE_KEY,
                    "validate",
                    "success",
                    '{"fixture":true}',
                    timestamp,
                    timestamp,
                ),
            )
        connection.commit()


def _verify_duckdb_product_lifecycle_transactions(project: Path) -> None:
    from field_equivalence_store import EquivalenceStore
    import trade_history_store

    database_path = project / "product-lifecycle.duckdb"
    load_duckdb(ROOT).connect(str(database_path)).close()
    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        database_path,
        DEFAULT_USER_WORKSPACE_KEY,
        DEFAULT_WORKSPACE_KEY,
    )

    class _AdapterStore:
        @staticmethod
        def connect():
            return connect_workspace_database(
                descriptor,
                purpose="query",
                project_root=ROOT,
                close_on_context_exit=True,
            )

    store = _AdapterStore()
    source_module_key = "module_talent_import_source"
    source_table_key = "达人账号导入源"
    cleanup_request_key = "storage-regression-duckdb-source-cleanup"

    with store.connect() as connection:
        connection.execute(
            """
            CREATE TABLE "应用导航" (
                "id" BIGINT PRIMARY KEY,
                "模块键" VARCHAR NOT NULL UNIQUE,
                "模块名称" VARCHAR NOT NULL,
                "模块类型" VARCHAR NOT NULL,
                "数据表键" VARCHAR NOT NULL,
                "排序" BIGINT NOT NULL DEFAULT 0,
                "创建时间" VARCHAR NOT NULL,
                "更新时间" VARCHAR NOT NULL
            )
            """
        )
        connection.execute(
            'INSERT INTO "应用导航" '
            '("id", "模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间") '
            "VALUES (1, ?, '达人账号导入源', 'table', ?, 1, '2026-08-13T00:00:00', '2026-08-13T00:00:00')",
            (source_module_key, source_table_key),
        )
        connection.execute(
            f'CREATE TABLE "{source_table_key}" ("达人ID" VARCHAR PRIMARY KEY, "达人昵称" VARCHAR NOT NULL)'
        )
        connection.execute(
            f'INSERT INTO "{source_table_key}" VALUES (?, ?)',
            ("talent-source-1", "待清理达人"),
        )
        ensure_product_hardening_tables(connection)
        evidence = EquivalenceStore(connection)
        evidence.ensure()
        evidence.put("scan", "dirty", False)
        trade_history_store.advance(connection, source_table_key)

    cleanup_plan_digest = ""
    try:
        with store.connect() as connection:
            cleanup_plan = build_source_cleanup_plan(connection, source_module_key)
            cleanup_plan_digest = str(cleanup_plan["planDigest"])
            rolled_back_result = cleanup_source(
                connection,
                source_module_key,
                cleanup_plan_digest,
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
                actor="storage-regression",
                role="owner",
                source="regression",
                request_key=cleanup_request_key,
            )
            assert rolled_back_result["deletedSource"]["tableKey"] == source_table_key
            assert EquivalenceStore(connection).get("scan", "dirty")
            assert trade_history_store.revision(connection, source_table_key) == 0
            assert connection.execute(
                "SELECT COUNT(*) FROM duckdb_tables() WHERE table_name = ?",
                (source_table_key,),
            ).fetchone()[0] == 0
            assert connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                (cleanup_request_key,),
            ).fetchone()[0] == 1
            raise RuntimeError("force outer context rollback after source cleanup")
    except RuntimeError as error:
        assert str(error) == "force outer context rollback after source cleanup"
    else:
        raise AssertionError("数据源清理事务回滚探针未触发")

    with store.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM duckdb_tables() WHERE table_name = ?",
            (source_table_key,),
        ).fetchone()[0] == 1
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            (cleanup_request_key,),
        ).fetchone()[0] == 0

    with store.connect() as connection:
        assert not EquivalenceStore(connection).get("scan", "dirty")
        assert trade_history_store.revision(connection, source_table_key) == 1
        committed_plan = build_source_cleanup_plan(connection, source_module_key)
        assert committed_plan["planDigest"] == cleanup_plan_digest
        committed_result = cleanup_source(
            connection,
            source_module_key,
            cleanup_plan_digest,
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            workspace_key=DEFAULT_WORKSPACE_KEY,
            actor="storage-regression",
            role="owner",
            source="regression",
            request_key=cleanup_request_key,
        )
        assert committed_result.get("replayed") is not True
        assert EquivalenceStore(connection).get("scan", "dirty")
        assert trade_history_store.revision(connection, source_table_key) == 0
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            (cleanup_request_key,),
        ).fetchone()[0] == 1

    with store.connect() as connection:
        replayed_result = cleanup_source(
            connection,
            source_module_key,
            cleanup_plan_digest,
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            workspace_key=DEFAULT_WORKSPACE_KEY,
            actor="storage-regression",
            role="owner",
            source="regression",
            request_key=cleanup_request_key,
        )
        assert replayed_result["replayed"] is True
        assert replayed_result["deletedSource"]["tableKey"] == source_table_key
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            (cleanup_request_key,),
        ).fetchone()[0] == 1

    upload_root = project / "product-lifecycle-uploads"
    upload_root.mkdir()
    success_file = upload_root / "talent-success.csv"
    success_file.write_text(
        "达人ID,达人昵称,视频账号\ntalent-1,达人一,video-1\n",
        encoding="utf-8",
    )
    success_request_key = "storage-regression-duckdb-talent-success"
    with store.connect() as connection:
        ensure_talent_map_table(connection)
        success_preview = preview_talent_map_import(
            connection,
            success_file.name,
            success_file,
            None,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        success_result = apply_talent_map_import(
            connection,
            success_file.name,
            success_file,
            str(success_preview["previewToken"]),
            None,
            "keep",
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            workspace_key=DEFAULT_WORKSPACE_KEY,
            actor="storage-regression",
            role="owner",
            source="regression",
            request_key=success_request_key,
        )
        assert success_result["importResult"]["insertedRows"] == 1
        assert tuple(connection.execute(
            'SELECT "达人昵称", "视频账号" FROM "达人映射" WHERE "达人ID" = ?',
            ("talent-1",),
        ).fetchone()) == ("达人一", "video-1")

    with store.connect() as connection:
        assert tuple(connection.execute(
            'SELECT "达人昵称", "视频账号" FROM "达人映射" WHERE "达人ID" = ?',
            ("talent-1",),
        ).fetchone()) == ("达人一", "video-1")
        assert connection.execute(
            'SELECT COUNT(*) FROM "导入任务日志" WHERE "结果JSON" LIKE ?',
            (f'%"requestKey":"{success_request_key}"%',),
        ).fetchone()[0] == 1
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            (success_request_key,),
        ).fetchone()[0] == 1

    failure_file = upload_root / "talent-failure.csv"
    failure_file.write_text(
        "达人ID,达人昵称,视频账号\ntalent-2,达人二,video-2\n",
        encoding="utf-8",
    )
    failure_request_key = "storage-regression-duckdb-talent-rollback"
    preview_token = ""
    original_record_audit_event = talent_map_service.record_audit_event

    def reject_talent_audit(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("force talent audit failure")

    try:
        with store.connect() as connection:
            failure_preview = preview_talent_map_import(
                connection,
                failure_file.name,
                failure_file,
                None,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
            )
            preview_token = str(failure_preview["previewToken"])
            talent_map_service.record_audit_event = reject_talent_audit
            apply_talent_map_import(
                connection,
                failure_file.name,
                failure_file,
                preview_token,
                None,
                "keep",
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
                actor="storage-regression",
                role="owner",
                source="regression",
                request_key=failure_request_key,
            )
    except RuntimeError as error:
        assert str(error) == "force talent audit failure"
    else:
        raise AssertionError("达人导入事务回滚探针未触发")
    finally:
        talent_map_service.record_audit_event = original_record_audit_event

    with store.connect() as connection:
        assert connection.execute(
            'SELECT COUNT(*) FROM "达人映射" WHERE "达人ID" = ?',
            ("talent-2",),
        ).fetchone()[0] == 0
        assert connection.execute(
            'SELECT COUNT(*) FROM "导入任务日志" WHERE "结果JSON" LIKE ?',
            (f'%"requestKey":"{failure_request_key}"%',),
        ).fetchone()[0] == 0
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            (failure_request_key,),
        ).fetchone()[0] == 0

    with store.connect() as connection:
        retry_result = apply_talent_map_import(
            connection,
            failure_file.name,
            failure_file,
            preview_token,
            None,
            "keep",
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            workspace_key=DEFAULT_WORKSPACE_KEY,
            actor="storage-regression",
            role="owner",
            source="regression",
            request_key=failure_request_key,
        )
        assert retry_result["importResult"]["insertedRows"] == 1
        assert connection.execute(
            'SELECT COUNT(*) FROM "导入任务日志" WHERE "结果JSON" LIKE ?',
            (f'%"requestKey":"{failure_request_key}"%',),
        ).fetchone()[0] == 1
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            (failure_request_key,),
        ).fetchone()[0] == 1

    with store.connect() as connection:
        assert tuple(connection.execute(
            'SELECT "达人昵称", "视频账号" FROM "达人映射" WHERE "达人ID" = ?',
            ("talent-2",),
        ).fetchone()) == ("达人二", "video-2")
        assert connection.execute(
            'SELECT COUNT(*) FROM "导入任务日志" WHERE "结果JSON" LIKE ?',
            (f'%"requestKey":"{failure_request_key}"%',),
        ).fetchone()[0] == 1
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            (failure_request_key,),
        ).fetchone()[0] == 1


def _verify_blank_duckdb_from_open_canonical_connection(temp_parent: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="blank-duckdb-open-source-", dir=temp_parent) as temporary:
        root = Path(temporary)
        source = root / "source.duckdb"
        target = root / "blank.duckdb"
        duckdb = load_duckdb(ROOT)
        with closing(duckdb.connect(str(source))) as connection:
            connection.execute(
                'CREATE TABLE "模板元数据" ("键" VARCHAR PRIMARY KEY, "值" VARCHAR NOT NULL)'
            )
            connection.execute('CREATE INDEX "idx_template_value" ON "模板元数据" ("值")')
            connection.execute('INSERT INTO "模板元数据" VALUES (?, ?)', ("source-key", "source-value"))
            connection.execute("CHECKPOINT")

        source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
        source_store = workspace_store(
            WorkspaceStorageDescriptor("duckdb", source, "regression-user", "source-workspace"),
            project_root=ROOT,
        )
        with source_store.connect(purpose="regression-blank-template-open") as source_connection:
            before_rows = source_connection.execute('SELECT * FROM "模板元数据" ORDER BY "键"').fetchall()
            created = create_blank_duckdb_database(
                source,
                target,
                ["模板元数据"],
                project_root=ROOT,
            )
            after_rows = source_connection.execute('SELECT * FROM "模板元数据" ORDER BY "键"').fetchall()
            assert after_rows == before_rows == [("source-key", "source-value")]

        assert hashlib.sha256(source.read_bytes()).hexdigest() == source_digest
        assert created["tables"] == ["模板元数据"]
        target_store = workspace_store(
            WorkspaceStorageDescriptor("duckdb", target, "regression-user", "blank-workspace"),
            project_root=ROOT,
        )
        with target_store.connect(read_only=True, purpose="regression-blank-template-verify") as target_connection:
            assert target_connection.execute('SELECT COUNT(*) FROM "模板元数据"').fetchone()[0] == 0
            assert target_connection.execute(
                "SELECT COUNT(*) FROM duckdb_indexes() WHERE index_name = 'idx_template_value'"
            ).fetchone()[0] == 1


def _verify_duckdb_only_runtime_contract(temp_parent: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="duckdb-only-runtime-", dir=temp_parent) as temporary:
        project = Path(temporary)
        control_default = project / "financial_reports.sqlite"
        sqlite3.connect(control_default).close()
        duckdb_path = (
            project
            / "workspaces"
            / DEFAULT_USER_WORKSPACE_KEY
            / DEFAULT_WORKSPACE_KEY
            / "workspace.duckdb"
        )
        duckdb_path.parent.mkdir(parents=True)
        load_duckdb(ROOT).connect(str(duckdb_path)).close()

        registry = load_workspace_registry(project, control_default)
        main = registry["workspaces"][0]
        assert main["storageEngine"] == "duckdb"
        assert main["databasePath"] == "workspaces/user-main/main/workspace.duckdb"
        _, store = resolve_workspace_store(project, control_default, DEFAULT_WORKSPACE_KEY)
        assert store.engine == "duckdb" and store.database_path == duckdb_path.resolve()

        legacy_path = control_default
        legacy_registry = json.loads(registry_path(project).read_text(encoding="utf-8"))
        legacy_registry["workspaces"][0]["databasePath"] = legacy_path.name
        legacy_registry["workspaces"][0]["storageEngine"] = "sqlite"
        registry_path(project).write_text(
            json.dumps(legacy_registry, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        load_workspace_registry(project, control_default)
        try:
            resolve_workspace_store(project, control_default, DEFAULT_WORKSPACE_KEY)
        except ValueError as error:
            assert "DuckDB" in str(error)
        else:
            raise AssertionError("SQLite 注册不得进入普通运行时")
        legacy_workspace, resolved_legacy = resolve_workspace_storage_path(
            project,
            control_default,
            DEFAULT_WORKSPACE_KEY,
            allow_legacy_sqlite=True,
        )
        assert legacy_workspace["storageEngine"] == "sqlite"
        assert resolved_legacy == legacy_path.resolve()
        try:
            workspace_store(
                WorkspaceStorageDescriptor("sqlite", legacy_path),
                project_root=ROOT,
            )
        except StorageEngineError as error:
            assert "DuckDB" in str(error)
        else:
            raise AssertionError("SQLite WorkspaceStore 必须失败关闭")

        missing_engine = json.loads(registry_path(project).read_text(encoding="utf-8"))
        missing_engine["workspaces"][0].pop("storageEngine", None)
        registry_path(project).write_text(
            json.dumps(missing_engine, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        try:
            load_workspace_registry(project, control_default)
        except ValueError as error:
            assert "存储引擎" in str(error)
        else:
            raise AssertionError("缺失 storageEngine 必须失败关闭")


def _verify_candidate_startup_schema_failure_is_unpublished(temp_parent: Path) -> None:
    with tempfile.TemporaryDirectory(
        prefix="candidate-startup-schema-failure-",
        dir=temp_parent,
    ) as temporary:
        project = Path(temporary)
        source = project / "financial_reports.sqlite"
        _create_sqlite_fixture(source)
        _add_cli_fixture_metadata(source)
        _register_legacy_sqlite_default(project, source)
        ensure_settings_migrated(project, source)
        original_migrators = storage_migration_module._candidate_workspace_startup_schema_migrators
        writable_probe: list[str] = []

        def write_probe(connection: object) -> None:
            assert getattr(connection, "engine", "") == "duckdb"
            connection.execute('CREATE TABLE "候选启动迁移写探针" ("值" INTEGER)')
            writable_probe.append("writable")

        def fail_after_write(_connection: object) -> None:
            raise RuntimeError("regression: candidate startup schema failure")

        storage_migration_module._candidate_workspace_startup_schema_migrators = lambda: (
            ("regression.write_probe", write_probe),
            ("regression.fail_after_write", fail_after_write),
        )
        try:
            prepare_workspace_duckdb_candidate(
                project,
                source,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
            )
        except StorageMigrationError as error:
            assert "启动 schema" in str(error)
            assert error.details["migrator"] == "regression.fail_after_write"
        else:
            raise AssertionError("候选启动 schema 迁移失败时 prepare 必须失败关闭")
        finally:
            storage_migration_module._candidate_workspace_startup_schema_migrators = original_migrators

        workspace_directory = (
            project
            / "workspaces"
            / DEFAULT_USER_WORKSPACE_KEY
            / DEFAULT_WORKSPACE_KEY
        )
        assert writable_probe == ["writable"]
        assert source.is_file()
        assert not (workspace_directory / "workspace.duckdb").exists()
        assert not (workspace_directory / storage_migration_module.MIGRATION_MANIFEST_NAME).exists()
        assert not list(workspace_directory.glob(".workspace.*.migration.duckdb"))


def _verify_startup_skips_settled_storage_switch(
    project: Path, source: Path, switch, first_action: str, second_action: str,
) -> None:
    first_key = f"stale-startup-first-{first_action}"
    second_key = f"stale-startup-second-{second_action}"
    with patch.object(
        workspace_registry_module,
        "_publish_workspace_storage_switch",
        side_effect=workspace_registry_module.WorkspaceMutationRepairRequired("regression: interrupted before publication"),
    ):
        try:
            switch(first_action, first_key)
        except workspace_registry_module.WorkspaceMutationRepairRequired as error:
            pending = error.intent
        else:
            raise AssertionError("interrupted storage switch should leave a recovery intent")
    assert pending["status"] == "pending_repair" and pending["sideEffectsStarted"]

    completed = {}

    def settle_after_scan(*args, **kwargs):
        scanned = list_workspace_mutation_intents(*args, **kwargs)
        assert [intent["intentKey"] for intent in scanned] == [pending["intentKey"]]
        switch(first_action, first_key)
        switch(second_action, second_key)
        completed["registry"] = registry_path(project).read_bytes()
        completed["intents"] = list_workspace_mutation_intents(project)
        return scanned

    with patch.object(workspace_registry_module, "list_workspace_mutation_intents", side_effect=settle_after_scan):
        report = recover_pending_workspace_mutations(project, source)
    assert report == {"pending": 1, "recovered": 0, "recoveredIntentKeys": [], "failures": []}, report
    expected_engine = "sqlite" if second_action == "rollback" else "duckdb"
    assert find_workspace(project, source, DEFAULT_WORKSPACE_KEY)["storageEngine"] == expected_engine
    assert registry_path(project).read_bytes() == completed["registry"]
    assert list_workspace_mutation_intents(project) == completed["intents"]


def _verify_coding_agent_storage_migration_entrypoint(temp_parent: Path) -> None:
    offline_probe = lambda: ("connection-refused", "regression: 8765 stopped")
    online_probe = lambda: ("current-repository", "regression: 8765 running")
    with tempfile.TemporaryDirectory(
        prefix="coding-agent-storage-migration-",
        dir=temp_parent,
    ) as temporary:
        project = Path(temporary)
        source = project / "financial_reports.sqlite"
        _create_sqlite_fixture(source)
        _add_cli_fixture_metadata(source)
        _register_legacy_sqlite_default(project, source)
        ensure_settings_migrated(project, source)
        _add_product_validation_assets(source)
        with closing(sqlite3.connect(source)) as connection:
            connection.execute(
                'UPDATE "仪表盘模块" SET "配置JSON" = ? WHERE "模块键" = ?',
                (
                    json.dumps({"dataMode": "table", "metricFormulaText": "SUM([金额]) * 2"}, ensure_ascii=False),
                    "widget_storage_metric",
                ),
            )
            connection.commit()

        try:
            inspect_workspace_storage_migration(
                project,
                source,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                service_probe=online_probe,
            )
        except CodingAgentStorageMigrationError as error:
            assert "8765" in str(error)
        else:
            raise AssertionError("CodingAgent 存储维护必须在 8765 停止后执行")

        inspected = inspect_workspace_storage_migration(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY.upper(),
            DEFAULT_WORKSPACE_KEY.upper(),
            service_probe=offline_probe,
        )
        assert inspected["dryRun"] is True
        assert inspected["scope"] == {
            "userWorkspaceKey": DEFAULT_USER_WORKSPACE_KEY,
            "workspaceKey": DEFAULT_WORKSPACE_KEY,
        }
        assert inspected["storage"]["engine"] == "sqlite"
        assert inspected["storage"]["candidateExists"] is False
        assert inspected["storage"]["manifestExists"] is False
        assert inspected["storage"]["activationKey"] is None
        assert inspected["storage"]["productValidation"] is None
        legacy_manifest = project / inspected["storage"]["manifestPath"]
        legacy_manifest.parent.mkdir(parents=True, exist_ok=True)
        try:
            for content in (b"{}", b"[]", b'{"productValidation":null}'):
                legacy_manifest.write_bytes(content)
                legacy = inspect_workspace_storage_migration(
                    project,
                    source,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    service_probe=offline_probe,
                )["storage"]
                assert legacy["manifestExists"] is True
                assert legacy["activationKey"] == hashlib.sha256(content).hexdigest()
                assert legacy["productValidation"] is None
        finally:
            legacy_manifest.unlink()
        source_digest = hashlib.sha256(source.read_bytes()).hexdigest()

        prepared = prepare_workspace_storage_migration(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            request_key="coding-agent-storage-regression-prepare",
            service_probe=offline_probe,
        )
        snapshot = prepared["recoverySnapshot"]
        assert snapshot["status"] == "ready"
        assert snapshot["reason"] == "before-storage-migration"
        assert snapshot["scope"] == {
            "userWorkspaceKey": DEFAULT_USER_WORKSPACE_KEY,
            "workspaceKey": DEFAULT_WORKSPACE_KEY,
            "workspaceName": "工作区 1",
        }
        assert snapshot["database"]["engine"] == "sqlite"
        assert prepared["migration"]["activationKey"]
        product_validation = prepared["migration"]["productValidation"]
        assert product_validation["status"] == "passed"
        assert product_validation["source"]["sha256"] == prepared["migration"]["sourceSha256"]
        assert product_validation["baseline"] == {
            "engine": "duckdb",
            "sha256": prepared["migration"]["validation"]["targetSha256"],
        }
        assert product_validation["candidate"]["sha256"] == prepared["migration"]["candidateSha256"]
        startup_schema = product_validation["startupSchema"]
        assert startup_schema["status"] == "passed"
        assert startup_schema["candidate"] == product_validation["candidate"]
        assert startup_schema["receiptSha256"]
        assert {
            "dashboard_schema.ensure_dashboard_tables",
            "import_job_runtime.ensure_import_runtime_tables",
            "web_agent.runs.ensure_web_agent_run_tables",
            "web_agent.sessions.ensure_web_agent_session_table",
            "business_knowledge.ensure_business_knowledge_table",
        }.issubset(set(startup_schema["migrators"]))
        assert product_validation["summary"]["equivalentFailures"] >= 1
        check_kinds = {item["kind"] for item in product_validation["checks"]}
        assert {
            "table-detail",
            "table-aggregate",
            "table-view",
            "relationship",
            "dashboard",
            "dashboard-widget",
            "audit-read",
        }.issubset(check_kinds)
        assert any(
            item["kind"] == "dashboard-widget"
            and item["key"] == "dashboard_storage_validation/widget_storage_metric"
            and item["status"] == "matched"
            for item in product_validation["checks"]
        )
        manifest_path = project / prepared["migration"]["manifestPath"]
        original_open = Path.open
        manifest_reads = 0

        def open_manifest_revision(path: Path, mode: str = "r", *args, **kwargs):
            nonlocal manifest_reads
            if path == manifest_path and mode in {"r", "rb"}:
                manifest_reads += 1
                if manifest_reads > 1:
                    changed = '{"productValidation":{"receiptSha256":"other-revision"}}'
                    return io.BytesIO(changed.encode("utf-8")) if mode == "rb" else io.StringIO(changed)
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, "open", open_manifest_revision):
            prepared_inspection = inspect_workspace_storage_migration(
                project,
                source,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                service_probe=offline_probe,
            )
        assert prepared_inspection["storage"]["manifestExists"] is True
        assert prepared_inspection["storage"]["activationKey"] == prepared["migration"]["activationKey"]
        assert prepared_inspection["storage"]["productValidation"]["receiptSha256"] == product_validation["receiptSha256"]
        assert manifest_reads == 1
        assert hashlib.sha256(source.read_bytes()).hexdigest() == source_digest
        candidate_path = project / prepared["migration"]["candidatePath"]
        assert manifest_path.is_file() and candidate_path.is_file() and source.is_file()
        candidate_descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            candidate_path,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        with connect_workspace_database(
            candidate_descriptor,
            read_only=True,
            purpose="regression-candidate-startup-schema",
            project_root=ROOT,
            close_on_context_exit=True,
        ) as candidate_connection:
            startup_tables = {
                str(row[0])
                for row in candidate_connection.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = current_schema()"
                ).fetchall()
            }
        assert {"Agent运行", "Agent运行事件", "WebAgent会话", "业务知识"}.issubset(startup_tables)

        startup_receipt = product_validation["startupSchema"]
        original_read_bytes = Path.read_bytes

        for dependency in ("deterministic_json.py", "stored_json.py"):
            def read_changed_json_codec(path: Path) -> bytes:
                content = original_read_bytes(path)
                return content + b"\n" if path.name == dependency else content

            with patch.object(Path, "read_bytes", read_changed_json_codec):
                try:
                    storage_migration_module._validate_bound_startup_schema_receipt(
                        startup_receipt, candidate_sha256=startup_receipt["candidate"]["sha256"],
                    )
                except StorageMigrationError as error:
                    assert "启动 schema 迁移实现摘要已变化，请重新 prepare" in str(error)
                else:
                    raise AssertionError("共享 JSON 实现变化后必须重新准备启动 schema 回执")

        activation_key = str(prepared["migration"]["activationKey"])
        registry_before_drift = registry_path(project).read_bytes()
        for dependency in ("table_query_tools.py", "formula_engine.py"):
            changed_path = ROOT / dependency

            def read_changed_product_source(path: Path) -> bytes:
                content = original_read_bytes(path)
                return content + b"\n" if path == changed_path else content

            with patch.object(Path, "read_bytes", read_changed_product_source):
                try:
                    switch_workspace_storage_migration(
                        project,
                        source,
                        DEFAULT_USER_WORKSPACE_KEY,
                        DEFAULT_WORKSPACE_KEY,
                        action="activate",
                        activation_key=activation_key,
                        request_key=f"coding-agent-storage-regression-drift-{dependency}",
                        confirmed=True,
                        service_probe=offline_probe,
                    )
                except StorageMigrationError as error:
                    assert "产品级等价验证实现摘要已变化，请重新 prepare" in str(error)
                else:
                    raise AssertionError(f"{dependency} 变化后必须重新准备产品验证回执")
            assert registry_path(project).read_bytes() == registry_before_drift

        original_manifest = manifest_path.read_bytes()
        stale_manifest = json.loads(original_manifest.decode("utf-8"))
        stale_manifest["productValidation"]["implementationVersion"] = "stale-regression-version"
        manifest_path.write_text(
            json.dumps(stale_manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        try:
            activate_workspace_duckdb_candidate(
                project,
                source,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                manifest_path,
                expected_activation_key=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                request_key="coding-agent-storage-regression-stale-product-receipt",
            )
        except StorageMigrationError as error:
            assert "实现版本" in str(error)
        else:
            raise AssertionError("产品级验证实现版本漂移后必须拒绝激活")
        finally:
            manifest_path.write_bytes(original_manifest)
        assert find_workspace(project, source, DEFAULT_WORKSPACE_KEY)["storageEngine"] == "sqlite"
        stale_startup_manifest = json.loads(original_manifest.decode("utf-8"))
        stale_startup_manifest["productValidation"]["startupSchema"]["implementationVersion"] = (
            "stale-startup-schema-regression-version"
        )
        manifest_path.write_text(
            json.dumps(stale_startup_manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        try:
            activate_workspace_duckdb_candidate(
                project,
                source,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                manifest_path,
                expected_activation_key=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                request_key="coding-agent-storage-regression-stale-startup-schema-receipt",
            )
        except StorageMigrationError as error:
            assert "启动 schema" in str(error)
        else:
            raise AssertionError("启动 schema 实现版本漂移后必须拒绝激活")
        finally:
            manifest_path.write_bytes(original_manifest)
        assert find_workspace(project, source, DEFAULT_WORKSPACE_KEY)["storageEngine"] == "sqlite"
        for missing_name, candidate_activation_key, candidate_request_key in (
            ("--activation-key", "", "coding-agent-storage-regression-activate-missing-key"),
            ("--request-key", activation_key, ""),
        ):
            try:
                switch_workspace_storage_migration(
                    project,
                    source,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    action="activate",
                    activation_key=candidate_activation_key,
                    request_key=candidate_request_key,
                    confirmed=True,
                    service_probe=offline_probe,
                )
            except CodingAgentStorageMigrationError as error:
                assert missing_name in str(error)
            else:
                raise AssertionError(f"CodingAgent 存储激活缺少 {missing_name} 时必须失败关闭")
        try:
            switch_workspace_storage_migration(
                project,
                source,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                action="activate",
                activation_key=activation_key,
                request_key="coding-agent-storage-regression-activate",
                confirmed=False,
                service_probe=offline_probe,
            )
        except CodingAgentStorageMigrationError as error:
            assert "--yes" in str(error)
        else:
            raise AssertionError("CodingAgent 存储激活缺少 --yes 时必须失败关闭")
        assert find_workspace(project, source, DEFAULT_WORKSPACE_KEY)["storageEngine"] == "sqlite"

        def assert_unconfirmed_switch_rejected(action: str, request_key: str) -> None:
            registry_before = registry_path(project).read_bytes()
            intents_before = list_workspace_mutation_intents(
                project,
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
            )
            different_key = ("1" if activation_key[0] == "0" else "0") + activation_key[1:]
            # The CLI saw an earlier receipt. The registry still reads the current fixture manifest.
            with patch.object(coding_agent_storage_migration, "_manifest_activation_key", return_value=different_key):
                try:
                    switch_workspace_storage_migration(
                        project,
                        source,
                        DEFAULT_USER_WORKSPACE_KEY,
                        DEFAULT_WORKSPACE_KEY,
                        action=action,
                        activation_key=different_key,
                        request_key=request_key,
                        confirmed=True,
                        service_probe=offline_probe,
                    )
                except CodingAgentStorageMigrationError as error:
                    assert str(error) == "activationKey 与当前迁移清单摘要不一致"
                else:
                    raise AssertionError("工作区注册表不能用未经确认的迁移清单创建切换意图")
            assert registry_path(project).read_bytes() == registry_before
            assert list_workspace_mutation_intents(
                project,
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
            ) == intents_before

        assert_unconfirmed_switch_rejected(
            "activate", "coding-agent-storage-regression-activate"
        )
        activated = switch_workspace_storage_migration(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            action="activate",
            activation_key=activation_key,
            request_key="coding-agent-storage-regression-activate",
            confirmed=True,
            service_probe=offline_probe,
        )
        assert activated["authority"] == "coding-agent"
        assert activated["migration"]["workspace"]["storageEngine"] == "duckdb"
        assert activated["migration"]["productValidation"]["status"] == "passed"
        activation_intent = next(
            item
            for item in list_workspace_mutation_intents(
                project,
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
            )
            if item["action"] == "workspace.storage.activate"
            and item["status"] == "success"
            and isinstance(item.get("payload"), dict)
            and item["payload"].get("businessRequestKey")
            == "coding-agent-storage-regression-activate"
        )
        assert activation_intent["actor"] == "coding-agent"
        assert activation_intent["role"] == "owner"
        assert activation_intent["source"] == "coding-agent"
        assert activation_intent["payload"]["activationKey"] == activation_key

        assert_unconfirmed_switch_rejected(
            "rollback", "coding-agent-storage-regression-rollback"
        )
        rolled_back = switch_workspace_storage_migration(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            action="rollback",
            activation_key=activation_key,
            request_key="coding-agent-storage-regression-rollback",
            confirmed=True,
            service_probe=offline_probe,
        )
        assert rolled_back["migration"]["workspace"]["storageEngine"] == "sqlite"
        assert source.is_file() and candidate_path.is_file() and manifest_path.is_file()

        def confirmed_switch(action: str, request_key: str) -> dict:
            return switch_workspace_storage_migration(
                project, source, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
                action=action, activation_key=activation_key, request_key=request_key,
                confirmed=True, service_probe=offline_probe,
            )

        _verify_startup_skips_settled_storage_switch(project, source, confirmed_switch, "activate", "rollback")
        confirmed_switch("activate", "stale-startup-reverse-setup")
        _verify_startup_skips_settled_storage_switch(project, source, confirmed_switch, "rollback", "activate")
        confirmed_switch("rollback", "stale-startup-reverse-teardown")

        interrupted_request = "coding-agent-storage-regression-interrupted-activate"
        with patch.object(
            workspace_registry_module,
            "_finalize_workspace_mutation_intent",
            side_effect=OSError("regression: storage activation receipt interrupted"),
        ):
            try:
                switch_workspace_storage_migration(
                    project,
                    source,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    action="activate",
                    activation_key=activation_key,
                    request_key=interrupted_request,
                    confirmed=True,
                    service_probe=offline_probe,
                )
            except workspace_registry_module.WorkspaceMutationPendingRepair as error:
                pending_intent = error.intent
            else:
                raise AssertionError("存储已切换但回执写入失败时应保留待修复意图")
        assert pending_intent["status"] == "pending_repair" and pending_intent["sideEffectsStarted"]
        assert pending_intent["payload"]["businessRequestKey"] == interrupted_request
        assert find_workspace(project, source, DEFAULT_WORKSPACE_KEY)["storageEngine"] == "duckdb"
        published_registry = registry_path(project).read_bytes()

        startup_recovery = recover_pending_workspace_mutations(project, source)
        assert startup_recovery == {
            "pending": 1,
            "recovered": 1,
            "recoveredIntentKeys": [pending_intent["intentKey"]],
            "failures": [],
        }
        replayed_activation = activate_workspace_duckdb_candidate(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            manifest_path,
            expected_activation_key=activation_key,
            request_key=interrupted_request,
            actor="coding-agent",
            role="owner",
            source="coding-agent",
        )
        assert replayed_activation["workspace"]["storageEngine"] == "duckdb"
        assert replayed_activation["activationKey"] == activation_key
        assert registry_path(project).read_bytes() == published_registry


def _run_scoped_cli(
    project: Path,
    workspace_key: str,
    *arguments: str,
    expect_success: bool = True,
) -> tuple[int, dict[str, object], str]:
    cli_runner = (
        "import sys; from pathlib import Path; import runtime_dependencies; "
        "runtime_root = Path(sys.argv.pop(1)).resolve(); "
        "runtime_loader = runtime_dependencies.load_runtime_dependency; "
        "runtime_dependencies.load_runtime_dependency = "
        "lambda name, project_root=None: runtime_loader(name, runtime_root); "
        "import bi_cli; bi_cli.ROOT = Path(sys.argv.pop(1)).resolve(); "
        "bi_cli.DB_PATH = bi_cli.ROOT / 'financial_reports.sqlite'; bi_cli.main()"
    )
    command = [
        sys.executable,
        "-c",
        cli_runner,
        str(ROOT),
        str(project),
        "--workspace",
        workspace_key,
        "--json",
        *arguments,
    ]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        },
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if expect_success and result.returncode != 0:
        raise AssertionError(
            f"{project.name} CLIAgent 回归失败 ({result.returncode})\n"
            f"command={arguments}\nstdout={result.stdout}\nstderr={result.stderr}"
        )
    if not expect_success and result.returncode == 0:
        raise AssertionError(f"CLIAgent 命令应失败但成功：{arguments}\n{result.stdout}")
    payload = json.loads(result.stdout) if result.stdout.strip() else {}
    return result.returncode, payload, result.stderr


def _verify_replace_schema_confirmation_contract(temp_parent: Path, storage_engine: str) -> None:
    with tempfile.TemporaryDirectory(
        prefix=f"replace-schema-{storage_engine}-",
        dir=temp_parent,
    ) as temporary:
        project = Path(temporary)
        registry_database = project / "financial_reports.sqlite"
        _create_sqlite_fixture(registry_database)
        _add_cli_fixture_metadata(registry_database)
        _register_legacy_sqlite_default(project, registry_database)
        ensure_settings_migrated(project, registry_database)
        assert storage_engine == "duckdb"
        prepared = prepare_workspace_duckdb_candidate(
            project,
            registry_database,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        activate_workspace_duckdb_candidate(
            project,
            registry_database,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            project / str(prepared["manifestPath"]),
            expected_activation_key=prepared["activationKey"],
            request_key="replace-schema-duckdb-activate",
        )
        _, active_store = resolve_workspace_store(
            project,
            registry_database,
            DEFAULT_WORKSPACE_KEY,
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
        )
        assert active_store.engine == storage_engine
        _add_product_validation_assets(active_store.database_path, storage_engine="duckdb")

        timestamp = "2026-08-13T00:00:00"
        with connect_workspace_database(
            active_store.descriptor,
            purpose="regression-replace-schema-seed",
            project_root=project,
            close_on_context_exit=True,
        ) as connection:
            ensure_dashboard_tables(connection)
            ensure_relationship_table(connection)
            ensure_field_profile_cache_table(connection)
            connection.executemany(
                'INSERT INTO "表格字段配置" '
                '("数据表键", "字段名", "显示名", "字段类型", "可筛选", "可排序", '
                '"默认显示", "宽度", "排序", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, 1, 1, 1, 160, ?, ?, ?) '
                'ON CONFLICT("数据表键", "字段名") DO UPDATE SET "显示名" = excluded."显示名"',
                [
                    ("订单", field, field, "number" if field == "金额" else "text", index * 10, timestamp, timestamp)
                    for index, field in enumerate(("订单号", "金额", "原始编码", "内容"), start=1)
                ],
            )
            connection.execute(
                'INSERT INTO "字段语义配置" '
                '("数据表键", "字段名", "字段角色", "语义标签JSON", "分析用途JSON", "置信度", '
                '"来源", "备注", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT("数据表键", "字段名") DO UPDATE SET "字段角色" = excluded."字段角色"',
                ("订单", "原始编码", "identifier", "[]", "{}", 1, "manual", "", timestamp, timestamp),
            )
            connection.execute(
                'INSERT INTO "字段画像缓存" ("数据表键", "字段名", "行数", "画像JSON", "更新时间") '
                'VALUES (?, ?, ?, ?, ?) '
                'ON CONFLICT("数据表键", "字段名") DO UPDATE SET "画像JSON" = excluded."画像JSON"',
                ("订单", "原始编码", 2, '{"field":"原始编码"}', timestamp),
            )
            save_import_policy(connection, "订单", ["原始编码"], "overwrite")
            connection.executemany(
                'INSERT INTO "计算字段" '
                '("字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本", "公式ASTJSON", '
                '"值类型", "依赖字段JSON", "格式JSON", "启用", "来源", "Agent可管理", '
                '"领域增强来源JSON", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0, ?, ?, ?)',
                [
                    (
                        "calc_removed_schema", "订单", "移除字段副本", "移除字段副本", "expression",
                        "[原始编码]", '{"type":"field","name":"原始编码"}', "text",
                        '{"fields":["原始编码"]}', "{}", "manual", "{}", timestamp, timestamp,
                    ),
                    (
                        "calc_transitive_schema", "订单", "传递字段", "传递字段", "expression",
                        "[移除字段副本]", '{"type":"field","name":"移除字段副本"}', "text",
                        '{"fields":["移除字段副本"]}', "{}", "manual", "{}", timestamp, timestamp,
                    ),
                    (
                        "calc_retained_schema", "订单", "保留字段副本", "保留字段副本", "expression",
                        "[金额]", '{"type":"field","name":"金额"}', "number",
                        '{"fields":["金额"]}', "{}", "manual", "{}", timestamp, timestamp,
                    ),
                ],
            )
            connection.execute(
                'INSERT INTO "指标定义" '
                '("指标键", "指标名称", "数据表键", "指标类型", "指标字段", "聚合方式", "时间字段", '
                '"公式文本", "公式ASTJSON", "依赖JSON", "筛选JSON", "格式JSON", "描述", "启用", '
                '"来源", "Agent可管理", "领域增强来源JSON", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0, ?, ?, ?)',
                (
                    "metric_removed_schema", "传递字段计数", "订单", "basic", "传递字段", "count-distinct", "",
                    "", "{}", '{"fields":["传递字段"]}', "[]", "{}", "", "manual", "{}", timestamp, timestamp,
                ),
            )
            connection.execute(
                'INSERT INTO "数据源关系" '
                '("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", '
                '"连接类型", "启用", "排序", "领域增强来源JSON", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)',
                (
                    "rel_removed_schema", "移除字段关系", "订单", "订单",
                    '[{"leftField":"原始编码","rightField":"订单号"}]', "{}", "left", 90, "{}", timestamp, timestamp,
                ),
            )
            connection.execute(
                'INSERT INTO "表格视图" '
                '("视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON", "排序", '
                '"创建来源", "Agent可管理", "领域增强来源JSON", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)',
                (
                    "view_removed_schema", "module_orders", "传递字段视图", "", "订单",
                    '{"columns":["订单号","传递字段"],"sort":{"fieldName":"传递字段","direction":"asc"},'
                    '"calculatedFieldKey":"calc_transitive_schema"}',
                    90, "manual", "{}", timestamp, timestamp,
                ),
            )
            connection.executemany(
                'INSERT INTO "仪表盘模块" '
                '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", '
                '"领域增强来源JSON", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)',
                [
                    (
                        "dashboard_replace_schema", "widget_removed_relation", "移除字段关系组件", "table",
                        "rel_removed_schema", '{"relationship":{"relationKey":"rel_removed_schema"}}',
                        10, "{}", timestamp, timestamp,
                    ),
                    (
                        "dashboard_replace_schema", "widget_removed_metric", "传递字段指标组件", "metric",
                        "metric_removed_schema", '{"metricKey":"metric_removed_schema"}',
                        15, "{}", timestamp, timestamp,
                    ),
                    (
                        "dashboard_replace_schema", "widget_retained_table", "保留字段组件", "metric",
                        "订单", '{"field":"金额"}', 20, "{}", timestamp, timestamp,
                    ),
                ],
            )
            connection.execute(
                'INSERT INTO "仪表盘配置" ("配置键", "配置JSON", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?) ON CONFLICT("配置键") DO UPDATE SET "配置JSON" = excluded."配置JSON"',
                (
                    "dashboard_replace_schema",
                    '{"layout":[{"i":"widget_removed_relation","field":"原始编码"},'
                    '{"i":"widget_removed_metric","fieldName":"传递字段",'
                    '"calculatedFieldKey":"calc_transitive_schema","metricKey":"metric_removed_schema"},'
                    '{"i":"widget_retained_table"}]}',
                    timestamp,
                    timestamp,
                ),
            )
            connection.commit()

        source_path = project / "replace-schema.csv"
        source_path.write_text("订单号,金额,新增字段\nN-001,9,新值\n", encoding="utf-8")
        counters = {"stage": 0, "revision": 0}
        original_stage = import_dashboard_data_module.stage_uploaded_table
        original_revision = import_dashboard_data_module.table_import_revision

        def counted_stage(*args, **kwargs):
            counters["stage"] += 1
            return original_stage(*args, **kwargs)

        def forbidden_content_revision(*args, **kwargs):
            counters["revision"] += 1
            raise AssertionError("schema-changing replace must not hash target rows")

        import_dashboard_data_module.stage_uploaded_table = counted_stage
        import_dashboard_data_module.table_import_revision = forbidden_content_revision
        try:
            with connect_workspace_database(
                active_store.descriptor,
                purpose="regression-replace-schema-contract",
                project_root=project,
                close_on_context_exit=True,
            ) as connection:
                original_columns = table_columns(connection, "订单")
                original_rows = [tuple(row) for row in connection.execute(
                    'SELECT "订单号", "金额", "原始编码", "内容" FROM "订单" ORDER BY "id"'
                ).fetchall()]
                conflict = None
                try:
                    prepare_synchronous_import_job(
                        connection,
                        project_root=project,
                        user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                        workspace_key=DEFAULT_WORKSPACE_KEY,
                        source_path=source_path,
                        action="replace",
                        table_key="订单",
                        request_key=f"replace-schema-{storage_engine}",
                        import_engine=active_store.import_engine(),
                        execution="direct",
                    )
                except ImportRuntimeConflict as error:
                    conflict = error
                assert conflict is not None
                assert conflict.details["code"] == "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"
                job_key = str(conflict.details["jobKey"])
                job = get_import_job(
                    connection,
                    job_key,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                )
                assert job["status"] == "preview-ready"
                schema_change = dict(job["preview"]["schemaChange"])
                assert schema_change["kind"] == "replace-schema"
                assert schema_change["confirmationRequired"] is True
                assert schema_change["targetTableKey"] == "订单"
                assert schema_change["addedFields"] == ["新增字段"]
                assert schema_change["removedFields"] == ["原始编码", "内容"]
                assert schema_change["retainedFields"] == ["订单号", "金额"]
                impact = dict(schema_change["impact"])
                assert {item["relationKey"] for item in impact["relationships"]} == {"rel_removed_schema"}
                assert {item["moduleKey"] for item in impact["widgets"]} == {
                    "widget_removed_metric", "widget_removed_relation",
                }
                assert {item["fieldKey"] for item in impact["calculatedFields"]} == {
                    "calc_removed_schema", "calc_transitive_schema",
                }
                assert {item["metricKey"] for item in impact["metrics"]} == {"metric_removed_schema"}
                assert {item["viewKey"] for item in impact["views"]} == {"view_removed_schema"}
                assert {item["dashboardKey"] for item in impact["dashboardConfigs"]} == {"dashboard_replace_schema"}
                assert counters == {"stage": 1, "revision": 0}

                staging_table = str(job["stagingTable"])
                try:
                    import_dashboard_data_module.merge_staged_table(
                        connection,
                        "订单",
                        source_path.name,
                        staging_table,
                        operation="replace",
                    )
                except import_dashboard_data_module.ImportValidationError as error:
                    assert error.details["code"] == "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"
                else:
                    raise AssertionError("low-level schema replace bypassed explicit confirmation")
                assert table_columns(connection, "订单") == original_columns
                assert [tuple(row) for row in connection.execute(
                    'SELECT "订单号", "金额", "原始编码", "内容" FROM "订单" ORDER BY "id"'
                ).fetchall()] == original_rows

                try:
                    commit_synchronous_import_job(
                        connection,
                        project_root=project,
                        user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                        workspace_key=DEFAULT_WORKSPACE_KEY,
                        job_key=job_key,
                        plan_digest=str(job["planDigest"]),
                        request_key=f"replace-schema-{storage_engine}-unconfirmed",
                        source="regression",
                    )
                except ImportRuntimeConflict as error:
                    assert error.details["code"] == "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"
                else:
                    raise AssertionError("unconfirmed schema replace was committed")
                connection.rollback()
                assert counters == {"stage": 1, "revision": 0}

                connection.execute('ALTER TABLE "订单" ADD COLUMN "漂移字段" TEXT')
                update_import_job(
                    connection,
                    job_key,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    status="committing",
                    stage="committing",
                    progress=55,
                    message="regression stale check",
                )
                try:
                    commit_synchronous_import_job(
                        connection,
                        project_root=project,
                        user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                        workspace_key=DEFAULT_WORKSPACE_KEY,
                        job_key=job_key,
                        plan_digest=str(job["planDigest"]),
                        request_key=f"replace-schema-{storage_engine}-stale",
                        source="regression",
                        validate_target_revision=True,
                        confirm_replace_schema=True,
                    )
                except ImportRuntimeConflict as error:
                    assert error.details["code"] == "IMPORT_PREVIEW_STALE"
                else:
                    raise AssertionError("stale schema replace plan was committed")
                connection.rollback()
                job = get_import_job(
                    connection,
                    job_key,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                )
                assert job["status"] == "preview-ready"

                update_import_job(
                    connection,
                    job_key,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    status="committing",
                    stage="committing",
                    progress=55,
                    message="regression confirmed commit",
                )
                result, replayed = commit_synchronous_import_job(
                    connection,
                    project_root=project,
                    user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                    workspace_key=DEFAULT_WORKSPACE_KEY,
                    job_key=job_key,
                    plan_digest=str(job["planDigest"]),
                    request_key=f"replace-schema-{storage_engine}-confirmed",
                    source="regression",
                    audit={"eventKey": "audit-replace-schema", "requestKey": "replace-schema", "replayed": False},
                    validate_target_revision=True,
                    confirm_replace_schema=True,
                )
                assert replayed is False
                connection.commit()
                assert result["schemaChange"]["confirmed"] is True
                assert table_columns(connection, "订单") == ["id", "订单号", "金额", "新增字段"]
                assert [tuple(row) for row in connection.execute(
                    'SELECT "订单号", "金额", "新增字段" FROM "订单" ORDER BY "id"'
                ).fetchall()] == [("N-001", "9", "新值")]
                assert connection.execute(
                    'SELECT "模块键" FROM "应用导航" WHERE "数据表键" = ?', ("订单",)
                ).fetchone()[0] == "module_orders"
                assert connection.execute(
                    'SELECT COUNT(*) FROM "数据源关系" WHERE "关系键" = ?', ("rel_removed_schema",)
                ).fetchone()[0] == 0
                assert connection.execute(
                    'SELECT COUNT(*) FROM "仪表盘模块" WHERE "模块键" = ?', ("widget_removed_relation",)
                ).fetchone()[0] == 0
                assert connection.execute(
                    'SELECT COUNT(*) FROM "仪表盘模块" WHERE "模块键" = ?', ("widget_removed_metric",)
                ).fetchone()[0] == 0
                assert connection.execute(
                    'SELECT COUNT(*) FROM "仪表盘模块" WHERE "模块键" = ?', ("widget_retained_table",)
                ).fetchone()[0] == 1
                assert connection.execute(
                    'SELECT COUNT(*) FROM "计算字段" WHERE "字段键" = ?', ("calc_removed_schema",)
                ).fetchone()[0] == 0
                assert connection.execute(
                    'SELECT COUNT(*) FROM "计算字段" WHERE "字段键" = ?', ("calc_transitive_schema",)
                ).fetchone()[0] == 0
                assert connection.execute(
                    'SELECT COUNT(*) FROM "计算字段" WHERE "字段键" = ?', ("calc_retained_schema",)
                ).fetchone()[0] == 1
                assert connection.execute(
                    'SELECT COUNT(*) FROM "指标定义" WHERE "指标键" = ?', ("metric_removed_schema",)
                ).fetchone()[0] == 0
                assert connection.execute(
                    'SELECT COUNT(*) FROM "字段语义配置" WHERE "数据表键" = ? AND "字段名" = ?',
                    ("订单", "原始编码"),
                ).fetchone()[0] == 0
                assert connection.execute(
                    'SELECT COUNT(*) FROM "字段画像缓存" WHERE "数据表键" = ?', ("订单",)
                ).fetchone()[0] == 0
                configured_fields = {
                    str(row[0]) for row in connection.execute(
                        'SELECT "字段名" FROM "表格字段配置" WHERE "数据表键" = ?', ("订单",)
                    ).fetchall()
                }
                assert configured_fields == {"订单号", "金额", "新增字段"}
                policy = connection.execute(
                    'SELECT "唯一键JSON" FROM "数据表导入策略" WHERE "数据表键" = ?', ("订单",)
                ).fetchone()
                assert json.loads(str(policy[0])) == []
                view_config = str(connection.execute(
                    'SELECT "配置JSON" FROM "表格视图" WHERE "视图键" = ?', ("view_removed_schema",)
                ).fetchone()[0])
                assert all(target not in view_config for target in (
                    "原始编码", "移除字段副本", "传递字段", "calc_removed_schema", "calc_transitive_schema",
                ))
                dashboard_config = str(connection.execute(
                    'SELECT "配置JSON" FROM "仪表盘配置" WHERE "配置键" = ?', ("dashboard_replace_schema",)
                ).fetchone()[0])
                assert all(target not in dashboard_config for target in (
                    "原始编码", "移除字段副本", "传递字段", "calc_removed_schema", "calc_transitive_schema",
                    "metric_removed_schema", "widget_removed_metric", "widget_removed_relation",
                ))
                payload = build_payload(connection)
                assert payload["tableColumns"]["订单"] == ["订单号", "金额", "新增字段"]

                succeeded_job = get_import_job(
                    connection,
                    job_key,
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                )
                confirmation = dict(succeeded_job["result"]["schemaConfirmation"])
                assert confirmation["confirmed"] is True
                assert confirmation["planDigest"] == str(job["planDigest"])
                replay_result, replayed = commit_synchronous_import_job(
                    connection,
                    project_root=project,
                    user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                    workspace_key=DEFAULT_WORKSPACE_KEY,
                    job_key=job_key,
                    plan_digest=str(job["planDigest"]),
                    request_key=f"replace-schema-{storage_engine}-replay",
                    source="regression",
                )
                assert replayed is True and replay_result["afterRows"] == 1
                assert counters == {"stage": 1, "revision": 0}
        finally:
            import_dashboard_data_module.stage_uploaded_table = original_stage
            import_dashboard_data_module.table_import_revision = original_revision


def _verify_cli_import_and_connector_contracts(temp_parent: Path, storage_engine: str) -> None:
    with tempfile.TemporaryDirectory(
        prefix=f"cli-{storage_engine}-import-connector-",
        dir=temp_parent,
    ) as temporary:
        project = Path(temporary)
        registry_database = project / "financial_reports.sqlite"
        _create_sqlite_fixture(registry_database)
        _add_cli_fixture_metadata(registry_database)
        _register_legacy_sqlite_default(project, registry_database)
        ensure_settings_migrated(project, registry_database)
        assert storage_engine == "duckdb"
        prepared = prepare_workspace_duckdb_candidate(
            project,
            registry_database,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        activate_workspace_duckdb_candidate(
            project,
            registry_database,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            project / str(prepared["manifestPath"]),
            expected_activation_key=prepared["activationKey"],
            request_key="cli-duckdb-contract-activate",
        )
        workspace_key = DEFAULT_WORKSPACE_KEY
        _, active_store = resolve_workspace_store(
            project,
            registry_database,
            workspace_key,
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
        )
        assert active_store.engine == storage_engine
        _, foreign_workspace = create_user_workspace(
            project,
            registry_database,
            f"{storage_engine} 导入隔离边界",
            source_workspace_key=DEFAULT_WORKSPACE_KEY,
            request_key=f"cli-{storage_engine}-foreign-user",
        )
        sibling_workspace = create_workspace(
            project,
            registry_database,
            f"{storage_engine} 同用户隔离沙盒",
            mode="blank",
            source_workspace_key=workspace_key,
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            request_key=f"cli-{storage_engine}-sibling-workspace",
        )

        def run_cli(*arguments: str) -> dict[str, object]:
            return _run_scoped_cli(
                project,
                workspace_key,
                *arguments,
            )[1]

        prefix = f"cli-{storage_engine}"
        direct_path = project / f"{prefix}-direct.csv"
        direct_path.write_text("record_key,value\nA,1\nB,2\n", encoding="utf-8")
        direct = run_cli(
            "import-file", str(direct_path), "--mode", "create",
            "--request-key", f"{prefix}-direct",
        )
        target_table_key = str(dict(direct["importResult"])["tableKey"])
        assert dict(direct["importResult"])["afterRows"] == 2
        original_direct_payload = direct_path.read_bytes()
        changed_direct_payload = original_direct_payload.replace(b"A,1", b"A,9")
        assert len(changed_direct_payload) == len(original_direct_payload)
        direct_path.write_bytes(changed_direct_payload)
        _, changed_replay_error, _ = _run_scoped_cli(
            project,
            workspace_key,
            "import-file", str(direct_path), "--mode", "create",
            "--request-key", f"{prefix}-direct",
            expect_success=False,
        )
        assert changed_replay_error["error"] == "requestKey 已用于另一项导入任务"
        direct_path.unlink()
        direct_replay = run_cli(
            "import-file", str(direct_path), "--mode", "create",
            "--request-key", f"{prefix}-direct",
        )
        assert dict(direct_replay["audit"])["replayed"] is True
        assert dict(direct_replay["importResult"])["afterRows"] == 2

        shops = project / f"{prefix}-shops.csv"
        shops.write_text("店铺标记,订单号,金额,备注\n甲店,001,100,\n", encoding="utf-8-sig")
        initial = run_cli("import-file", str(shops), "--request-key", f"{prefix}-shops")
        shop_table = str(initial["importResult"]["tableKey"])
        shops.write_text("店铺标记,订单号,金额,备注\n乙店,001,250,样本\n", encoding="utf-8-sig")
        single = [str(shops), "--mode", "merge", "--table", shop_table, "--unique-field", "订单号"]
        _, paused, _ = _run_scoped_cli(
            project, workspace_key, "import-file", *single, "--conflict-rule", "fillEmpty",
            "--request-key", f"{prefix}-cross-store", expect_success=False,
        )
        assert paused["code"] == "IMPORT_MERGE_SHOP_CONFLICT" and not paused["committed"]
        assert paused["shopCheck"]["suggestedFields"] == ["店铺标记", "订单号"]
        assert "乙店" not in str(paused)
        progress, = run_cli("list-import-jobs", "--persistent-job", paused["jobKey"])["importJobs"]
        assert progress["status"] == "preview-ready" and progress["nextStep"] == "preview-again"
        blocked = run_cli("preview-import", *single, "--conflict-rule", "overwrite",
                          "--request-key", f"{prefix}-shops-preview")
        assert blocked["customRulePreview"]["mergePlan"]["willAbort"]
        for outside in (sibling_workspace, foreign_workspace):
            _, other_scope, _ = _run_scoped_cli(
                project, str(outside["key"]), "import-file", "--preview-job", blocked["jobKey"],
                "--plan-digest", blocked["planDigest"], "--request-key", f"{prefix}-outside-merge",
                expect_success=False,
            )
            assert not other_scope.get("committed") and "shopCheck" not in other_scope and "乙店" not in str(other_scope)
        _, denied, _ = _run_scoped_cli(
            project, workspace_key, "import-file", "--preview-job", blocked["jobKey"],
            "--plan-digest", blocked["planDigest"], "--request-key", f"{prefix}-shops-confirm",
            expect_success=False,
        )
        assert denied["code"] == "IMPORT_MERGE_SHOP_CONFLICT" and not denied["committed"]
        with active_store.connect(read_only=True, purpose="regression-cli-merge-paused") as readback:
            original, = readback.execute(f'SELECT 店铺标记,订单号,金额,备注 FROM "{shop_table}"').fetchall()
            assert list(original)[:3] == ["甲店", "001", "100"] and not original[3]

        tamper_path = project / f"{prefix}-stage-tamper.csv"
        tamper_path.write_text("record_key,value\nA,999\nC,3\n", encoding="utf-8")
        tamper_preview = run_cli(
            "preview-import", str(tamper_path), "--mode", "merge",
            "--table", target_table_key, "--unique-field", "record_key",
            "--conflict-rule", "overwrite", "--request-key", f"{prefix}-stage-tamper-preview",
        )
        with active_store.connect(purpose="regression-cli-stage-tamper") as tamper_connection:
            tamper_stage_row = tamper_connection.execute(
                f'SELECT "暂存表名" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (str(tamper_preview["jobKey"]),),
            ).fetchone()
            tamper_stage = str(tamper_stage_row[0])
            tamper_connection.execute(
                f'UPDATE {quote_identifier(tamper_stage)} SET "value" = ? WHERE "__row_no" = ?',
                ("tampered-after-preview", 1),
            )
            tamper_connection.commit()
        _, tamper_error, _ = _run_scoped_cli(
            project,
            workspace_key,
            "import-file", "--preview-job", str(tamper_preview["jobKey"]),
            "--plan-digest", str(tamper_preview["planDigest"]),
            "--request-key", f"{prefix}-stage-tamper-commit",
            expect_success=False,
        )
        assert tamper_error["code"] == "IMPORT_STAGING_DIGEST_MISMATCH"
        with active_store.connect(read_only=True, purpose="regression-cli-stage-tamper-readback") as readback:
            unchanged_rows = readback.execute(
                f'SELECT "record_key", "value" FROM {quote_identifier(target_table_key)} ORDER BY "record_key"'
            ).fetchall()
            tamper_job_status = readback.execute(
                f'SELECT "状态" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (str(tamper_preview["jobKey"]),),
            ).fetchone()[0]
        assert [tuple(row) for row in unchanged_rows] == [("A", "1"), ("B", "2")]
        assert tamper_job_status != "succeeded"

        preview_path = project / f"{prefix}-preview.csv"
        preview_path.write_text("record_key,value\nA,7\nC,3\n", encoding="utf-8")
        preview = run_cli(
            "preview-import", str(preview_path), "--mode", "merge",
            "--table", target_table_key, "--unique-field", "record_key",
            "--conflict-rule", "overwrite", "--request-key", f"{prefix}-preview",
        )
        assert preview["status"] == "preview-ready"
        assert str(preview["jobKey"]).startswith("importjob_")
        assert len(str(preview["planDigest"])) == 64
        assert dict(preview["staging"])["rowCount"] == 2
        preview_path.unlink()
        by_job = run_cli("list-import-jobs", "--persistent-job", str(preview["jobKey"]))
        assert by_job == run_cli("list-import-jobs", "--import-request-key", f"{prefix}-preview")
        progress, = by_job["importJobs"]
        assert by_job["count"] == 1 and progress["status"] == "preview-ready"
        assert progress["nextStep"] == "review-preview" and progress["terminal"] is False
        assert set(progress) == {
            "jobKey", "requestScope", "status", "terminal", "cancelRequested", "progress",
            "nextStep", "postprocessPending", "updatedAt",
        }
        for outside in (sibling_workspace, foreign_workspace):
            _, missing, _ = _run_scoped_cli(
                project, str(outside["key"]), "list-import-jobs", "--persistent-job",
                str(preview["jobKey"]), expect_success=False,
            )
            assert missing["code"] == "IMPORT_RUNTIME_NOT_FOUND" and missing["nextStep"] == "reconcile"
            assert "importJobs" not in missing
        preview_commit = run_cli(
            "import-file", "--preview-job", str(preview["jobKey"]),
            "--plan-digest", str(preview["planDigest"]),
            "--request-key", f"{prefix}-preview-commit",
        )
        committed_result = dict(preview_commit["importResult"])
        assert committed_result["afterRows"] == 3
        assert committed_result["insertedRows"] == 1
        assert committed_result["overwrittenRows"] == 1
        assert preview_commit["recoverySnapshot"]["status"] == "ready"
        assert preview_commit["recoverySnapshot"]["reason"] == "before-import-merge"
        assert preview_commit["recoverySnapshot"]["userWorkspaceKey"] == DEFAULT_USER_WORKSPACE_KEY
        assert preview_commit["recoverySnapshot"]["sourceWorkspaceKey"] == workspace_key
        replay_args = ["import-file", "--preview-job", preview["jobKey"], "--plan-digest", preview["planDigest"]]
        replay_merge = run_cli(*replay_args, "--request-key", f"{prefix}-preview-commit")
        assert replay_merge["recoverySnapshot"] == preview_commit["recoverySnapshot"] and replay_merge["audit"]["replayed"]
        _, duplicate_commit, _ = _run_scoped_cli(
            project, workspace_key, *replay_args, "--request-key", f"{prefix}-different-commit", expect_success=False,
        )
        assert duplicate_commit["code"] == "IMPORT_ALREADY_COMMITTED" and duplicate_commit["committed"]
        settled, = run_cli("list-import-jobs", "--persistent-job", str(preview["jobKey"]))["importJobs"]
        assert settled["status"] == "succeeded" and settled["terminal"] is True
        assert settled["nextStep"] == "inspect-result" and not settled["postprocessPending"]

        isolated_path = project / f"{prefix}-isolated.csv"
        isolated_path.write_text("record_key,value\nS,8\n", encoding="utf-8")
        isolated_preview = run_cli(
            "preview-import", str(isolated_path), "--mode", "create",
            "--request-key", f"{prefix}-isolated-preview",
        )
        _, duplicate_source_payload, duplicate_source_stderr = _run_scoped_cli(
            project,
            workspace_key,
            "import-file", str(isolated_path),
            "--preview-job", str(isolated_preview["jobKey"]),
            "--plan-digest", str(isolated_preview["planDigest"]),
            "--request-key", f"{prefix}-duplicate-source-commit",
            expect_success=False,
        )
        assert duplicate_source_payload == {}
        assert "不得再次提供文件" in duplicate_source_stderr
        _, isolated_error, _ = _run_scoped_cli(
            project,
            str(foreign_workspace["key"]),
            "import-file", "--preview-job", str(isolated_preview["jobKey"]),
            "--plan-digest", str(isolated_preview["planDigest"]),
            "--request-key", f"{prefix}-isolated-commit",
            expect_success=False,
        )
        assert isolated_error["error"] == "未找到导入任务"
        _, sibling_error, _ = _run_scoped_cli(
            project,
            str(sibling_workspace["key"]),
            "import-file", "--preview-job", str(isolated_preview["jobKey"]),
            "--plan-digest", str(isolated_preview["planDigest"]),
            "--request-key", f"{prefix}-sibling-isolated-commit",
            expect_success=False,
        )
        assert sibling_error["error"] == "未找到导入任务"

        expired_path = project / f"{prefix}-expired.csv"
        expired_path.write_text("record_key,value\nE,8\n", encoding="utf-8")
        expired_preview = run_cli(
            "preview-import", str(expired_path), "--mode", "create",
            "--request-key", f"{prefix}-expired-preview",
        )
        with active_store.connect(purpose="regression-cli-expired-preview") as expiration_connection:
            expiration_connection.execute(
                'UPDATE "导入执行任务" SET "过期时间" = ? WHERE "任务键" = ?',
                ("2000-01-01T00:00:00", str(expired_preview["jobKey"])),
            )
            expiration_connection.commit()
        _, expired_error, _ = _run_scoped_cli(
            project,
            workspace_key,
            "import-file", "--preview-job", str(expired_preview["jobKey"]),
            "--plan-digest", str(expired_preview["planDigest"]),
            "--request-key", f"{prefix}-expired-commit",
            expect_success=False,
        )
        expired_message = "导入预演已过期，请重新预演"
        assert (expired_error["code"], expired_error["error"], expired_error["jobKey"]) == (
            "IMPORT_PREVIEW_EXPIRED", expired_message, expired_preview["jobKey"],
        )
        with active_store.connect(read_only=True, purpose="regression-cli-expired-readback") as readback:
            expired_row = readback.execute(
                'SELECT "状态", "阶段", "进度", "消息", "错误JSON" FROM "导入执行任务" WHERE "任务键" = ?',
                (str(expired_preview["jobKey"]),),
            ).fetchone()
        assert tuple(expired_row)[:4] == ("preview-stale", "preview-stale", 100, expired_message)
        assert json.loads(expired_row[4]) == {"code": "IMPORT_PREVIEW_EXPIRED", "message": expired_message}

        stale_path = project / f"{prefix}-stale.csv"
        stale_path.write_text("record_key,value\nB,20\n", encoding="utf-8")
        stale_preview = run_cli(
            "preview-import", str(stale_path), "--mode", "merge",
            "--table", target_table_key, "--unique-field", "record_key",
            "--conflict-rule", "overwrite", "--request-key", f"{prefix}-stale-preview",
        )
        revision_path = project / f"{prefix}-revision.csv"
        revision_path.write_text("record_key,value\nR,9\n", encoding="utf-8")
        run_cli(
            "import-file", str(revision_path), "--mode", "append",
            "--table", target_table_key, "--request-key", f"{prefix}-revision",
        )
        _, stale_error, _ = _run_scoped_cli(
            project,
            workspace_key,
            "import-file", "--preview-job", str(stale_preview["jobKey"]),
            "--plan-digest", str(stale_preview["planDigest"]),
            "--request-key", f"{prefix}-stale-commit",
            expect_success=False,
        )
        assert stale_error["code"] == "IMPORT_PREVIEW_STALE"

        connector_scope_root = (
            project / "workspaces" / ".connector-files"
            / DEFAULT_USER_WORKSPACE_KEY / workspace_key
        )
        connector_scope_root.mkdir(parents=True, exist_ok=True)
        connector_create_path = connector_scope_root / f"{prefix}-connector-create.csv"
        connector_append_path = connector_scope_root / f"{prefix}-connector-append.csv"
        connector_merge_path = connector_scope_root / f"{prefix}-connector-merge.csv"
        connector_replace_path = connector_scope_root / f"{prefix}-connector-replace.csv"
        connector_create_path.write_text("record_key,value\nK1,1\nK2,2\n", encoding="utf-8")
        connector_append_path.write_text("record_key,value\nK3,3\n", encoding="utf-8")
        connector_merge_path.write_text("record_key,value\nK1,10\nK4,4\n", encoding="utf-8")
        connector_replace_path.write_text("record_key,value\nK9,9\n", encoding="utf-8")
        connector_key = f"file_{storage_engine}_contract"

        def save_connector(mode: str, path: Path, *, table_key: str = "") -> None:
            arguments = [
                "save-connector", "--id", connector_key,
                "--name", f"{storage_engine} file connector contract",
                "--type", "file", "--status", "active",
                "--endpoint", str(path), "--import-mode", mode,
                "--request-key", f"{prefix}-connector-save-{mode}",
            ]
            if table_key:
                arguments.extend(["--table", table_key])
            if mode == "merge":
                arguments.extend(["--unique-field", "record_key", "--conflict-rule", "overwrite"])
            run_cli(*arguments)

        def sync_connector(
            mode: str,
            *,
            remove_source_before_replay: Path | None = None,
        ) -> tuple[dict[str, object], dict[str, object]]:
            request_key = f"{prefix}-connector-sync-{mode}"
            first = run_cli(
                "sync-connector", connector_key, "--yes", "--request-key", request_key,
            )
            if remove_source_before_replay is not None:
                remove_source_before_replay.unlink()
            replay = run_cli(
                "sync-connector", connector_key, "--yes", "--request-key", request_key,
            )
            assert dict(replay["audit"])["replayed"] is True
            first_sync = dict(first["connectorSync"])
            replay_sync = dict(replay["connectorSync"])
            assert replay_sync["persistentImportJobKey"] == first_sync["persistentImportJobKey"]
            assert replay_sync["importResult"] == first_sync["importResult"]
            return first, replay

        save_connector("create", connector_create_path)
        connector_create, _ = sync_connector(
            "create",
            remove_source_before_replay=connector_create_path,
        )
        connector_table_key = str(dict(dict(connector_create["connectorSync"])["importResult"])["tableKey"])
        assert dict(dict(connector_create["connectorSync"])["importResult"])["afterRows"] == 2
        save_connector("append", connector_append_path, table_key=connector_table_key)
        connector_append, _ = sync_connector(
            "append",
            remove_source_before_replay=connector_append_path,
        )
        assert dict(dict(connector_append["connectorSync"])["importResult"])["afterRows"] == 3
        save_connector("merge", connector_merge_path, table_key=connector_table_key)
        connector_merge, connector_merge_replay = sync_connector(
            "merge",
            remove_source_before_replay=connector_merge_path,
        )
        merge_result = dict(dict(connector_merge["connectorSync"])["importResult"])
        assert merge_result["afterRows"] == 4
        assert merge_result["insertedRows"] == 1 and merge_result["overwrittenRows"] == 1
        assert connector_merge["recoverySnapshot"]["reason"] == "before-connector-merge"
        assert connector_merge_replay["recoverySnapshot"] == connector_merge["recoverySnapshot"]
        assert connector_merge["recoverySnapshot"]["userWorkspaceKey"] == DEFAULT_USER_WORKSPACE_KEY
        assert connector_merge["recoverySnapshot"]["sourceWorkspaceKey"] == workspace_key
        store_file = connector_scope_root / "shops.csv"
        store_file.write_bytes(shops.read_bytes())
        store_connector = f"file_{storage_engine}_shops"
        for single_key in (True, False):
            run_cli(
                "save-connector", "--id", store_connector, "--name", "shops",
                "--type", "file", "--status", "active", "--endpoint", str(store_file),
                "--import-mode", "merge", "--table", shop_table,
                "--unique-field", "订单号", *([] if single_key else ["--unique-field", "店铺标记"]),
                "--conflict-rule", "fillEmpty", "--request-key", f"{prefix}-shop-connector-save-{single_key}",
            )
            _, sync, _ = _run_scoped_cli(
                project, workspace_key, "sync-connector", store_connector, "--yes",
                "--request-key", f"{prefix}-shop-connector-run-{single_key}", expect_success=not single_key,
            )
            assert not sync.get("recoverySnapshot")
            if single_key:
                assert sync["code"] == "IMPORT_MERGE_SHOP_CONFLICT" and not sync["committed"], sync
            else:
                assert sync["connectorSync"]["importResult"]["insertedRows"] == 1
        with active_store.connect(read_only=True, purpose="regression-cli-connector-shops") as readback:
            assert [tuple(row) for row in readback.execute(
                f'SELECT 店铺标记,订单号,金额 FROM "{shop_table}" ORDER BY id'
            ).fetchall()] == [("甲店", "001", "100"), ("乙店", "001", "250")]
        save_connector("replace", connector_replace_path, table_key=connector_table_key)
        connector_replace, connector_replace_replay = sync_connector(
            "replace",
            remove_source_before_replay=connector_replace_path,
        )
        assert dict(dict(connector_replace["connectorSync"])["importResult"])["afterRows"] == 1
        assert dict(connector_replace["recoverySnapshot"])["status"] == "ready"
        assert (
            dict(connector_replace_replay["recoverySnapshot"])["snapshotKey"]
            == dict(connector_replace["recoverySnapshot"])["snapshotKey"]
        )

        cli_schema_path = project / f"{prefix}-schema-replace.csv"
        cli_schema_path.write_text("record_key,new_value\nCLI-SCHEMA,confirmed\n", encoding="utf-8")
        _, schema_paused, _ = _run_scoped_cli(
            project,
            workspace_key,
            "import-file", str(cli_schema_path), "--mode", "replace",
            "--table", target_table_key,
            "--request-key", f"{prefix}-schema-direct",
            expect_success=False,
        )
        assert schema_paused["code"] == "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"
        assert schema_paused["schemaChange"]["addedFields"] == ["new_value"]
        assert schema_paused["schemaChange"]["removedFields"] == ["value"]
        schema_job_key = str(schema_paused["jobKey"])
        schema_plan_digest = str(schema_paused["planDigest"])
        cli_schema_path.unlink()
        _, schema_unconfirmed, _ = _run_scoped_cli(
            project,
            workspace_key,
            "import-file", "--preview-job", schema_job_key,
            "--plan-digest", schema_plan_digest,
            "--request-key", f"{prefix}-schema-unconfirmed",
            expect_success=False,
        )
        assert schema_unconfirmed["code"] == "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"
        with active_store.connect(read_only=True, purpose="regression-cli-schema-paused") as paused_readback:
            paused_job = paused_readback.execute(
                'SELECT "状态" FROM "导入执行任务" WHERE "任务键" = ?', (schema_job_key,)
            ).fetchone()
            paused_columns = [str(row[1]) for row in paused_readback.execute(
                f"PRAGMA table_info({quote_identifier(target_table_key)})"
            ).fetchall()]
        assert paused_job[0] == "preview-ready"
        assert paused_columns == ["id", "record_key", "value"]

        schema_committed = run_cli(
            "import-file", "--preview-job", schema_job_key,
            "--plan-digest", schema_plan_digest,
            "--confirm-replace-schema",
            "--request-key", f"{prefix}-schema-confirmed",
        )
        assert dict(schema_committed["importResult"])["afterRows"] == 1
        assert dict(schema_committed["recoverySnapshot"])["status"] == "ready"
        with active_store.connect(read_only=True, purpose="regression-cli-schema-confirmed") as confirmed_readback:
            confirmed_columns = [str(row[1]) for row in confirmed_readback.execute(
                f"PRAGMA table_info({quote_identifier(target_table_key)})"
            ).fetchall()]
            confirmed_values = confirmed_readback.execute(
                f'SELECT "record_key", "new_value" FROM {quote_identifier(target_table_key)}'
            ).fetchall()
            confirmed_job = confirmed_readback.execute(
                'SELECT "结果JSON" FROM "导入执行任务" WHERE "任务键" = ?', (schema_job_key,)
            ).fetchone()
            schema_audit = confirmed_readback.execute(
                'SELECT "详情JSON" FROM "操作审计" WHERE "请求幂等键" = ?',
                (f"{prefix}-schema-confirmed",),
            ).fetchone()
        assert confirmed_columns == ["id", "record_key", "new_value"]
        assert [tuple(row) for row in confirmed_values] == [("CLI-SCHEMA", "confirmed")]
        persisted_confirmation = json.loads(str(confirmed_job[0]))["schemaConfirmation"]
        assert persisted_confirmation["confirmed"] is True
        assert persisted_confirmation["planDigest"] == schema_plan_digest
        schema_audit_details = json.loads(str(schema_audit[0]))
        assert schema_audit_details["schemaChange"]["confirmation"] is True
        assert schema_audit_details["schemaChange"]["addedFields"] == ["new_value"]
        assert schema_audit_details["schemaChange"]["removedFields"] == ["value"]


def _verify_runtime_dependency_junction_guard(temp_parent: Path) -> None:
    def directory_fingerprint(directory: Path) -> tuple[tuple[str, str, int, str], ...]:
        entries: list[tuple[str, str, int, str]] = []
        for item in sorted(directory.rglob("*"), key=lambda candidate: candidate.as_posix()):
            relative = item.relative_to(directory).as_posix()
            if item.is_dir():
                entries.append((relative, "directory", 0, ""))
                continue
            payload = item.read_bytes()
            entries.append((relative, "file", len(payload), hashlib.sha256(payload).hexdigest()))
        return tuple(entries)

    with tempfile.TemporaryDirectory(prefix="runtime-junction-guard-", dir=temp_parent) as temporary:
        test_root = Path(temporary)
        project = test_root / "project"
        scripts_directory = project / "scripts"
        requirements_directory = project / "requirements"
        outside_vendor = test_root / "outside-vendor"
        outside_python = outside_vendor / "python"
        fake_duckdb = outside_python / "duckdb"
        scripts_directory.mkdir(parents=True)
        requirements_directory.mkdir(parents=True)
        fake_duckdb.mkdir(parents=True)
        (scripts_directory / "bootstrap_runtime_dependencies.ps1").write_bytes(
            (ROOT / "scripts" / "bootstrap_runtime_dependencies.ps1").read_bytes()
        )
        (requirements_directory / "runtime.txt").write_bytes(
            (ROOT / "requirements" / "runtime.txt").read_bytes()
        )
        (fake_duckdb / "__init__.py").write_text("__version__ = '1.5.4'\n", encoding="utf-8")
        (outside_vendor / "sentinel.txt").write_text("must remain unchanged\n", encoding="utf-8")
        invocation_marker = outside_vendor / "python-was-invoked.txt"
        fake_python = project / "fake-python.cmd"
        fake_python.write_text(
            "@echo off\r\n"
            f"> \"{invocation_marker}\" echo invoked\r\n"
            "exit /b 91\r\n",
            encoding="utf-8",
        )

        vendor_link = project / ".vendor"
        if os.name == "nt":
            junction = subprocess.run(
                ["cmd", "/d", "/c", "mklink", "/J", str(vendor_link), str(outside_vendor)],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            if junction.returncode != 0:
                raise AssertionError(
                    "Unable to create the runtime dependency junction regression fixture: "
                    f"stdout={junction.stdout!r}, stderr={junction.stderr!r}"
                )
        else:
            vendor_link.symlink_to(outside_vendor, target_is_directory=True)

        outside_before = directory_fingerprint(outside_vendor)
        try:
            probe_code = (
                "import json,sys; from pathlib import Path; "
                "from runtime_dependencies import RuntimeDependencyError,probe_runtime_dependency; "
                "\ntry:\n capability=probe_runtime_dependency('duckdb', Path(sys.argv[1]))\n"
                "except RuntimeDependencyError as error:\n"
                " print(json.dumps({'rejected': True, 'code': error.code, 'details': error.details}))\n"
                "else:\n"
                " print(json.dumps({'rejected': False, 'capability': capability.to_dict()})); "
                "raise SystemExit(9)"
            )
            probe_environment = dict(os.environ)
            probe_environment.pop("ABCD_PYTHON_VENDOR", None)
            probe_environment["PYTHONPATH"] = os.pathsep.join(
                [str(ROOT), str(outside_python), probe_environment.get("PYTHONPATH", "")]
            )
            probe = subprocess.run(
                [sys.executable, "-c", probe_code, str(project)],
                cwd=ROOT,
                env=probe_environment,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert probe.returncode == 0, probe.stdout + probe.stderr
            probe_receipt = json.loads(probe.stdout)
            assert probe_receipt == {
                "rejected": True,
                "code": "RUNTIME_DEPENDENCY_UNAVAILABLE",
                "details": {
                    "projectRoot": str(project.resolve()),
                    "vendorRoot": str(outside_python.resolve()),
                },
            }

            bootstrap = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(scripts_directory / "bootstrap_runtime_dependencies.ps1"),
                    "-PythonPath",
                    str(fake_python),
                ],
                cwd=project,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert bootstrap.returncode != 0, bootstrap.stdout
            assert "linked .vendor path" in (bootstrap.stdout + bootstrap.stderr)
            assert not invocation_marker.exists(), "bootstrap must reject the junction before invoking pip/Python"
            assert directory_fingerprint(outside_vendor) == outside_before
        finally:
            if vendor_link.exists():
                vendor_link.rmdir()
        assert outside_vendor.is_dir(), "removing the junction must preserve its external target"


def _verify_workspace_database_link_guard(temp_parent: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="workspace-db-link-guard-", dir=temp_parent) as temporary:
        test_root = Path(temporary)
        target_directory = test_root / "target"
        target_directory.mkdir()
        target_database = target_directory / "workspace.duckdb"
        duckdb = load_duckdb(ROOT)
        duckdb.connect(str(target_database)).close()
        link_directory = test_root / "linked"
        if os.name == "nt":
            junction = subprocess.run(
                ["cmd", "/d", "/c", "mklink", "/J", str(link_directory), str(target_directory)],
                check=False,
                capture_output=True,
                text=True,
            )
            if junction.returncode != 0:
                raise AssertionError(
                    "Unable to create workspace database junction fixture: "
                    f"stdout={junction.stdout!r}, stderr={junction.stderr!r}"
                )
        else:
            link_directory.symlink_to(target_directory, target_is_directory=True)
        try:
            linked_store = workspace_store(
                WorkspaceStorageDescriptor("duckdb", link_directory / "workspace.duckdb"),
                project_root=test_root,
            )
            try:
                with linked_store.connect(read_only=True):
                    pass
            except StorageEngineError as error:
                assert "链接或目录联接" in str(error)
            else:
                raise AssertionError("workspace storage must reject a database below a linked ancestor")
        finally:
            if os.name == "nt":
                link_directory.rmdir()
            else:
                link_directory.unlink()
        assert target_database.is_file(), "removing the database link must preserve its target"


def _verify_web_agent_metadata_rows_digest() -> None:
    first = (b"\x00\xff", {"ß": [3, None, True], "a": {"k", "😀"}}, float("inf"), Decimal("12.3400"), date(2026, 1, 1))
    second = ('逗号,引号"和方括号[]', {"order": False}, float("nan"), -0.0, datetime(2026, 1, 1, 9, 8, 7))
    expected = (3, "sha256:cfae385c653ad5290f40c748cac38ffc3228a0f6bdb26f5ff3c1f5f0fe86f551")
    assert _metadata_rows_digest(iter([first, second, first])) == expected
    assert _metadata_rows_digest(iter([second, first, first])) == expected
    assert _metadata_rows_digest(()) == (0, "sha256:4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945")


def _verify_snapshot_receipt_collations(temp_parent: Path, engine: str) -> None:
    connect = load_duckdb(ROOT).connect if engine == "duckdb" else sqlite3.connect
    jobs = f'"{IMPORT_EXECUTION_JOB_TABLE}"'
    uploads = f'"{IMPORT_UPLOAD_TABLE}"'
    raw_job_key = "importjob_collation_fixture"
    terminal_stage_key = "importjob_stage_fixture"
    pending_preview_key = "importjob_pending_preview_cleanup"
    pending_column = f'"{IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN}"'
    raw_upload_key = "upload_collation_fixture"
    stage = import_staging_table_name(raw_upload_key)
    terminal_result = '{"importResult":{"tableKey":"orders","insertedRows":2},"audit":{"requestKey":"keep"}}'
    intact_result = '{"importResult":{"tableKey":"history"}}'
    extra_jobs = {
        f"importjob_stage_batch_{index:03d}": import_staging_table_name(f"archived-upload-{index}")
        for index in range(501)
    }
    # DuckDB's keys already enforce byte identity. SQLite needs an explicitly binary constraint.
    physical_key_collation = ' COLLATE "binary"' if engine == "sqlite" else ""

    with tempfile.TemporaryDirectory(prefix="snapshot-collation-", dir=temp_parent) as temporary:
        root = Path(temporary)
        source = root / f"source.{engine}"
        artifact = root / f"snapshot.{engine}"
        with closing(connect(str(source))) as connection:
            connection.execute("BEGIN TRANSACTION")
            connection.execute(
                f'CREATE TABLE {jobs} ("任务键" TEXT COLLATE NOCASE NOT NULL, "上传令牌" TEXT, '
                '"状态" TEXT COLLATE NOCASE, "暂存表名" TEXT COLLATE NOCASE, "结果JSON" TEXT, '
                '"阶段" TEXT DEFAULT \'original\', "进度" INTEGER DEFAULT 0, "消息" TEXT DEFAULT \'receipt\', '
                '"计划摘要" TEXT, "目标版本" TEXT, "预演JSON" TEXT, "错误JSON" TEXT DEFAULT \'{}\', '
                '"运行实例键" TEXT, "取消请求" INTEGER DEFAULT 0, "更新时间" TEXT DEFAULT \'2000\', '
                f'{pending_column} INTEGER NOT NULL DEFAULT 0, '
                f'PRIMARY KEY ("任务键"{physical_key_collation}))'
            )
            connection.executemany(
                f'INSERT INTO {jobs} ("任务键", "上传令牌", "状态", "暂存表名", "结果JSON") VALUES (?, ?, ?, ?, ?)',
                [
                    (raw_job_key, raw_upload_key, "preview-ready", stage, '{"preview":true}'),
                    (raw_job_key.upper(), raw_upload_key.upper(), "succeeded", stage, terminal_result),
                    (terminal_stage_key, "", "succeeded", stage, terminal_result),
                    (terminal_stage_key.upper(), "", "failed", stage.upper(), intact_result),
                    ("importjob_missing_status", "", None, "", "{}"),
                    (pending_preview_key, "", "canceled", "", terminal_result),
                ],
            )
            connection.executemany(
                f'INSERT INTO {jobs} ("任务键", "状态", "暂存表名", "结果JSON") VALUES (?, \'succeeded\', ?, ?)',
                [(key, stage_ref, terminal_result) for key, stage_ref in extra_jobs.items()],
            )
            connection.execute(
                f'UPDATE {jobs} SET {pending_column} = 1 WHERE "任务键" = ?', (pending_preview_key,),
            )
            connection.execute(
                f'CREATE TABLE {uploads} ("上传令牌" TEXT COLLATE NOCASE NOT NULL, "状态" TEXT COLLATE NOCASE, '
                '"暂存表名" TEXT, "存储路径" TEXT, "认领任务键" TEXT, "暂存JSON" TEXT, "更新时间" TEXT, '
                f'PRIMARY KEY ("上传令牌"{physical_key_collation}))'
            )
            connection.executemany(
                f'INSERT INTO {uploads} VALUES (?, ?, ?, ?, ?, ?, ?)',
                [
                    (raw_upload_key, "ready", stage, "synthetic/source.csv", raw_job_key, "{}", "2000"),
                    (raw_upload_key.upper(), "READY", "", "synthetic/tear.csv", "", '{"temporary":true}', "2000"),
                    ("upload_history_fixture", "expired", "", "synthetic/history.csv", "", "{}", "2000"),
                ],
            )
            connection.execute(f'CREATE TABLE "{stage}" ("item" TEXT)')
            connection.execute(f'INSERT INTO "{stage}" VALUES (\'discard\')')
            connection.commit()

        source_bytes = source.read_bytes()
        artifact.write_bytes(source_bytes)
        sanitizer = _sanitize_snapshot_database(ROOT, engine, artifact)
        assert sanitizer["sanitizerVersion"] == "abcd.snapshot-runtime-sanitizer.v1"
        assert sanitizer["counts"] == {
            "matchedStageReferences": 1 + len(extra_jobs),
            "removedStageTables": 1,
            "terminatedImportJobs": 2,
            "consumedImportUploads": 1,
            "cleanedJobStageReferences": 3 + len(extra_jobs),
            "cleanedUploadArtifacts": 3,
        }
        with closing(connect(str(artifact))) as connection:
            receipts = {
                key: (status, stage_ref, result, message, error)
                for key, status, stage_ref, result, message, error in connection.execute(
                    f'SELECT "任务键", "状态", "暂存表名", "结果JSON", "消息", "错误JSON" FROM {jobs}'
                ).fetchall()
            }
            for key in (raw_job_key, "importjob_missing_status"):
                canceled = receipts[key]
                assert canceled[:3] == ("canceled", "", "{}")
                assert json.loads(canceled[-1])["code"] == "SNAPSHOT_TRANSIENT_IMPORT_REMOVED"
            assert receipts[raw_job_key.upper()] == ("succeeded", "", terminal_result, "receipt", "{}")
            assert receipts[terminal_stage_key] == ("succeeded", "", terminal_result, "receipt", "{}")
            assert receipts[terminal_stage_key.upper()] == ("failed", stage.upper(), intact_result, "receipt", "{}")
            assert receipts[pending_preview_key] == ("canceled", "", terminal_result, "receipt", "{}")
            assert connection.execute(f"SELECT SUM({pending_column}) FROM {jobs}").fetchone()[0] == 0
            assert all(receipts[key] == ("succeeded", "", terminal_result, "receipt", "{}") for key in extra_jobs)

            upload_rows = connection.execute(
                f'SELECT "上传令牌", "状态", "暂存表名", "存储路径", "认领任务键", "暂存JSON" FROM {uploads}'
            ).fetchall()
            assert {key: status for key, status, *_ in upload_rows} == {
                raw_upload_key: "consumed", raw_upload_key.upper(): "READY", "upload_history_fixture": "expired",
            }
            assert all(row[2:] == ("", "", "", "{}") for row in upload_rows)
        assert source.read_bytes() == source_bytes


def _verify_workspace_open_handoff(store: WorkspaceStore) -> None:
    duckdb = load_duckdb(ROOT)
    connect = duckdb.connect
    path = str(store.database_path.resolve())
    denial = f'Permission Error: Cannot access file "{path}.wal" - file system operations are disabled by configuration'
    name = Path(path).stem
    conflict = (
        f'Binder Error: Unique file handle conflict: Cannot attach "{name}"'
        f' - the database file "{path}" is already attached by database "{name}"'
    )
    attempts = 0

    def transient(database, *, read_only, config):
        nonlocal attempts
        attempts += 1
        assert database == path and not read_only and config["enable_external_access"] == "false"
        if attempts == 1:
            raise duckdb.PermissionException(denial)
        if attempts == 2:
            raise duckdb.BinderException(conflict)
        return connect(database, read_only=read_only, config=config)

    with patch.object(duckdb, "connect", side_effect=transient):
        with store.connect(read_only=True, purpose="import-control") as connection:
            assert connection.execute("SELECT current_setting('enable_external_access')").fetchone()[0] is False
    assert attempts == 3

    for error, attempts_expected in (
        (duckdb.PermissionException(denial), 2),
        (duckdb.PermissionException(denial.replace(".wal", ".other.wal")), 1),
        (duckdb.PermissionException(denial.replace(".wal", "")), 1),
        (duckdb.PermissionException(denial + " (other reason)"), 1),
        (duckdb.PermissionException("Cannot open file: permission denied"), 1),
        (duckdb.BinderException(conflict), 2),
        (duckdb.BinderException(conflict.replace(path, path + ".other")), 1),
        (duckdb.BinderException(conflict.replace(f'by database "{name}"', 'by database "other"')), 1),
        (duckdb.BinderException("Ambiguous reference to column name"), 1),
        (RuntimeError(conflict), 1),
        (RuntimeError(denial), 1),
        (RuntimeError("Connection configuration mismatch"), 1),
    ):
        with patch.object(duckdb, "connect", side_effect=error) as opened, patch("storage_engine.time") as clock:
            # Persistent handoff errors must still escape at the original deadline.
            clock.monotonic.side_effect = [0.0, 0.1, 0.5]
            try:
                with store.connect(read_only=True, purpose="import-control"):
                    raise AssertionError("An unsuccessful open must not yield a connection")
            except Exception as raised:
                assert raised is error, raised
            assert opened.call_count == attempts_expected
            assert clock.sleep.call_count == attempts_expected - 1


def main() -> None:
    temp_parent = ROOT / "tmp"
    temp_parent.mkdir(exist_ok=True)
    _verify_web_agent_metadata_rows_digest()
    _verify_runtime_dependency_junction_guard(temp_parent)
    _verify_workspace_database_link_guard(temp_parent)
    for engine in ("duckdb", "sqlite"):
        _verify_snapshot_receipt_collations(temp_parent, engine)
    with tempfile.TemporaryDirectory(prefix="runtime-priority-", dir=temp_parent) as temporary:
        priority_root = Path(temporary)
        explicit_root = priority_root / "explicit"
        project_vendor = priority_root / ".vendor" / "python"
        for vendor_root in (explicit_root, project_vendor):
            package_root = vendor_root / "duckdb"
            package_root.mkdir(parents=True)
            (package_root / "__init__.py").write_text("__version__ = '1.5.4'\n", encoding="utf-8")
        probe_code = (
            "import json,sys; from pathlib import Path; "
            "from runtime_dependencies import probe_runtime_dependency; "
            "print(json.dumps(probe_runtime_dependency('duckdb', Path(sys.argv[1])).to_dict()))"
        )
        base_environment = dict(os.environ)
        explicit_environment = dict(base_environment, ABCD_PYTHON_VENDOR=str(explicit_root))
        explicit_probe = json.loads(subprocess.check_output(
            [sys.executable, "-c", probe_code, str(priority_root)],
            cwd=ROOT,
            env=explicit_environment,
            text=True,
        ))
        assert Path(explicit_probe["origin"]).resolve().is_relative_to(explicit_root.resolve())
        vendor_environment = dict(base_environment)
        vendor_environment.pop("ABCD_PYTHON_VENDOR", None)
        vendor_probe = json.loads(subprocess.check_output(
            [sys.executable, "-c", probe_code, str(priority_root)],
            cwd=ROOT,
            env=vendor_environment,
            text=True,
        ))
        assert Path(vendor_probe["origin"]).resolve().is_relative_to(project_vendor.resolve())

        strict_scope_code = (
            "import json,sys; from pathlib import Path; "
            "from runtime_dependencies import RuntimeDependencyError,load_duckdb; "
            "load_duckdb(Path(sys.argv[1])); "
            "\ntry:\n load_duckdb(Path(sys.argv[2]))\n"
            "except RuntimeDependencyError as error:\n print(json.dumps({'code': error.code}))\n"
            "else:\n raise SystemExit('cross-project loaded dependency was accepted')"
        )
        strict_scope = json.loads(subprocess.check_output(
            [sys.executable, "-c", strict_scope_code, str(ROOT), str(priority_root)],
            cwd=ROOT,
            env=vendor_environment,
            text=True,
        ))
        assert strict_scope["code"] == "RUNTIME_DEPENDENCY_UNAVAILABLE"

    # Temporary regression projects isolate data and registries; they are not
    # independent application deployments. Keep their runtime dependency root
    # bound to this repository without weakening the production resolver's
    # cross-project origin check (verified above in a fresh process).
    repository_dependency_loader = runtime_dependencies.load_runtime_dependency

    def load_repository_runtime_dependency(name: str, project_root: Path | None = None):
        del project_root
        return repository_dependency_loader(name, ROOT)

    runtime_dependencies.load_runtime_dependency = load_repository_runtime_dependency
    _verify_duckdb_numeric_precision()
    _verify_blank_duckdb_from_open_canonical_connection(temp_parent)

    original_temp_quota = os.environ.get("ABCD_DUCKDB_MAX_TEMP_DIRECTORY_SIZE")
    os.environ.pop("ABCD_DUCKDB_MAX_TEMP_DIRECTORY_SIZE", None)
    limits = duckdb_runtime_limits()
    assert limits["maxTempDirectorySize"] == "4GB"
    os.environ["ABCD_DUCKDB_MAX_TEMP_DIRECTORY_SIZE"] = "17GB"
    try:
        try:
            duckdb_runtime_limits()
        except StorageEngineError:
            pass
        else:
            raise AssertionError("DuckDB spill 配额超过 16GB 必须 fail-closed")
    finally:
        if original_temp_quota is None:
            os.environ.pop("ABCD_DUCKDB_MAX_TEMP_DIRECTORY_SIZE", None)
        else:
            os.environ["ABCD_DUCKDB_MAX_TEMP_DIRECTORY_SIZE"] = original_temp_quota
    requirements = {
        line.strip()
        for line in (ROOT / "requirements" / "runtime.txt").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    assert requirements == {f"{name}=={version}" for name, version in RUNTIME_DEPENDENCIES.items()}
    _verify_replace_schema_confirmation_contract(temp_parent, "duckdb")
    test_persistent_import_http_lifecycle()

    _verify_duckdb_only_runtime_contract(temp_parent)
    _verify_candidate_startup_schema_failure_is_unpublished(temp_parent)
    _verify_coding_agent_storage_migration_entrypoint(temp_parent)
    _verify_cli_import_and_connector_contracts(temp_parent, "duckdb")
    with tempfile.TemporaryDirectory(prefix="storage-regression-", dir=temp_parent) as temporary:
        project = Path(temporary)
        _verify_duckdb_product_lifecycle_transactions(project)
        source = project / "workspace.sqlite"
        target = project / "workspace.duckdb"
        _create_sqlite_fixture(source)

        migration = migrate_sqlite_database_to_duckdb(source, target, project_root=ROOT, batch_size=1)
        assert migration["validation"]["ok"] is True
        assert migration["tableCount"] == 1
        assert migration["rowCount"] == 2

        descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            target,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        store = workspace_store(descriptor, project_root=ROOT)
        _verify_workspace_open_handoff(store)
        with store.connect(read_only=True) as connection:
            result = store.query_engine().fetch_all(
                connection,
                'SELECT "订单号", "原始编码" FROM "订单" ORDER BY "订单号"',
            )
        assert result.columns == ("订单号", "原始编码")
        assert result.rows[0]["原始编码"] == "00123"

        # Logical query/import modes must share one physical DuckDB config;
        # otherwise 1.5.x rejects the second connection before any SQL runs.
        with store.connect(read_only=True, purpose="query") as query_connection, store.connect(
            purpose="import"
        ) as import_connection:
            assert query_connection.execute("SELECT COUNT(*) FROM \"订单\"").fetchone()[0] == 2
            assert import_connection.execute("SELECT COUNT(*) FROM \"订单\"").fetchone()[0] == 2

        csv_path, xlsx_path = _write_import_files(project)
        _verify_duckdb_effective_excel_staging(xlsx_path, store)
        _verify_duckdb_windowed_excel_staging(project, store)
        equivalence_paths = _write_csv_equivalence_files(project)
        preview_path = _write_full_order_preview_file(project)
        with store.connect(purpose="import") as connection:
            assert connection.execute(
                "SELECT current_setting('autoinstall_known_extensions'), "
                "current_setting('autoload_known_extensions'), "
                "current_setting('allow_unsigned_extensions'), "
                "current_setting('enable_external_access')"
            ).fetchone() == (False, False, False, False)
            assert connection.execute(
                "SELECT current_setting('max_temp_directory_size')"
            ).fetchone()[0]
            csv_staging = store.import_engine().create_csv_staging(
                connection,
                csv_path,
                csv_path.parent,
                "csv_staging",
            )
            assert csv_staging.row_count == 2
            assert connection.execute(
                'SELECT "原始编码" FROM "csv_staging" ORDER BY "订单号" LIMIT 1'
            ).fetchone()[0] == "00007"
            for index, equivalence_path in enumerate(equivalence_paths):
                detected_encoding = detect_csv_encoding(equivalence_path)
                expected_columns = read_csv_header(equivalence_path, encoding=detected_encoding)
                expected_rows = [
                    tuple(row[column] for column in expected_columns)
                    for _, row in iter_csv_rows(equivalence_path, encoding=detected_encoding)
                ]
                staging_name = f"csv_equivalence_{index}"
                result = store.import_engine().create_csv_staging(
                    connection,
                    equivalence_path,
                    equivalence_path.parent,
                    staging_name,
                    encoding=detected_encoding,
                )
                assert list(result.columns) == expected_columns
                actual_rows = connection.execute(
                    f'SELECT {", ".join(chr(34) + column + chr(34) for column in expected_columns)} '
                    f'FROM "{staging_name}"'
                ).fetchall()
                assert actual_rows == expected_rows, (equivalence_path.name, actual_rows, expected_rows)

            incomplete_big5 = csv_path.parent / "incomplete-big5.csv"
            incomplete_big5.write_bytes("名稱\n".encode("big5") + b"\xff")
            temporary_before = set(csv_path.parent.glob("abcd-csv-*.utf8.csv"))
            try:
                store.import_engine().create_csv_staging(
                    connection,
                    incomplete_big5,
                    incomplete_big5.parent,
                    "invalid_csv_staging",
                    encoding="big5",
                )
            except StorageEngineError:
                pass
            else:
                raise AssertionError("DuckDB 非 UTF-8 转码必须严格拒绝损坏字节")
            assert set(csv_path.parent.glob("abcd-csv-*.utf8.csv")) == temporary_before
            for malformed_name, malformed_text, actual_columns in (
                ("extra-column.csv", "a,b\n1,2,3\n", 3),
                ("missing-column.csv", "a,b\n1\n", 1),
            ):
                malformed_path = csv_path.parent / malformed_name
                malformed_path.write_text(malformed_text, encoding="utf-8")
                try:
                    store.import_engine().create_csv_staging(
                        connection,
                        malformed_path,
                        malformed_path.parent,
                        "malformed_csv_staging",
                        encoding="utf-8",
                    )
                except StorageEngineError as error:
                    assert error.details == {
                        "sourceRow": 2,
                        "expectedColumns": 2,
                        "actualColumns": actual_columns,
                        "rejectedRows": 0,
                    }
                else:
                    raise AssertionError("DuckDB 必须整批拒绝字段数不一致的 CSV")
            xlsx_staging = store.import_engine().create_excel_staging(
                connection,
                xlsx_path,
                xlsx_path.parent,
                "xlsx_staging",
            )
            assert xlsx_staging.row_count == 2
            assert xlsx_staging.columns == ("订单号", "原始编码")
            assert connection.execute(
                'SELECT "原始编码" FROM "xlsx_staging" ORDER BY "订单号" LIMIT 1'
            ).fetchone()[0] == "00009"

        snapshot_copy = project / "snapshot.duckdb"
        restored_copy = project / "restored.duckdb"
        snapshot_adapter = DuckDBSnapshotAdapter(project_root=ROOT)
        original_snapshot_connect = snapshot_adapter._connect
        snapshot_handoff_attempts = 0

        def transient_snapshot_connect(path: Path, *, read_only: bool):
            nonlocal snapshot_handoff_attempts
            if Path(path).resolve() == target.resolve() and not read_only:
                snapshot_handoff_attempts += 1
                if snapshot_handoff_attempts < 3:
                    raise RuntimeError("IO Error: Cannot open file during Windows reader handoff")
            return original_snapshot_connect(path, read_only=read_only)

        snapshot_adapter._connect = transient_snapshot_connect  # type: ignore[method-assign]
        snapshot_adapter.create_consistent_copy(target, snapshot_copy)
        assert snapshot_handoff_attempts == 3
        snapshot_adapter.restore_copy(snapshot_copy, restored_copy)
        assert snapshot_adapter.validate_database(restored_copy)["tableCount"] == 1

        partial_source = project / "partial.sqlite"
        partial_target = project / "partial.duckdb"
        _create_sqlite_fixture(partial_source, with_partial_index=True)
        try:
            migrate_sqlite_database_to_duckdb(partial_source, partial_target, project_root=ROOT)
        except StorageMigrationError as error:
            assert error.details["index"] == "idx_partial"
        else:
            raise AssertionError("partial index 必须 fail-closed")
        assert not partial_target.exists()

        _add_cli_fixture_metadata(source)
        _register_legacy_sqlite_default(project, source)
        ensure_settings_migrated(project, source)
        _add_product_validation_assets(source)
        prepared = prepare_workspace_duckdb_candidate(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        manifest_path = project / prepared["manifestPath"]
        activated = activate_workspace_duckdb_candidate(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            manifest_path,
            expected_activation_key=prepared["activationKey"],
            request_key="storage-regression-activate",
        )
        assert activated["workspace"]["storageEngine"] == "duckdb"

        _, registered_store = resolve_workspace_store(
            project,
            source,
            DEFAULT_WORKSPACE_KEY,
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
        )
        assert registered_store.engine == "duckdb"
        rolled_back = rollback_workspace_duckdb_activation(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            manifest_path,
            expected_activation_key=prepared["activationKey"],
            request_key="storage-regression-rollback",
        )
        assert rolled_back["workspace"]["storageEngine"] == "sqlite"
        reactivated = activate_workspace_duckdb_candidate(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            manifest_path,
            expected_activation_key=prepared["activationKey"],
            request_key="storage-regression-reactivate",
        )
        assert reactivated["workspace"]["storageEngine"] == "duckdb"
        with activate_web_agent_context(
            NO_DOMAIN_PACK,
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            workspace_key=DEFAULT_WORKSPACE_KEY,
        ) as web_agent_receipt:
            duckdb_context_digest = build_web_agent_operation_context_digest(
                registered_store.database_path,
                settings={"effective": {}},
                web_agent_context_receipt=web_agent_receipt,
            )
        assert duckdb_context_digest.startswith("sha256:") and len(duckdb_context_digest) == 71
        planner_result = build_analysis_plan(
            "订单有多少行和字段",
            registered_store.database_path,
            workspace_key=DEFAULT_WORKSPACE_KEY,
            workspace_info=reactivated["workspace"],
        )
        assert planner_result["matched"]["table"]["tableKey"] == "订单"
        assert planner_result["llmPlan"]["model"] == "deterministic-table-summary"
        duckdb_web_agent_context = _DuckDBWebAgentContext()
        workflow = new_workflow(prompt="订单有多少行和字段")
        ask_result = execute_web_agent_workflow_step(
            duckdb_web_agent_context,
            {
                "_agentRun": {"sessionKey": "session_duckdb_ask"},
                "request": {
                    "eventType": "start-request",
                    "prompt": "订单有多少行和字段",
                    "workflowState": workflow,
                },
            },
            database_path=registered_store.database_path,
            workspace_key=DEFAULT_WORKSPACE_KEY,
            workspace_info=reactivated["workspace"],
            web_agent_context_receipt=web_agent_receipt,
        )
        assert ask_result["agentAsk"]["matched"]["table"]["tableKey"] == "订单"
        assert ask_result["webAgentContextReceipt"]["scope"] == {
            "userWorkspaceKey": DEFAULT_USER_WORKSPACE_KEY,
            "workspaceKey": DEFAULT_WORKSPACE_KEY,
        }
        assert duckdb_web_agent_context.progress_events
        _verify_duckdb_web_agent_http(project, source)
        cli_runner = (
            "import sys; from pathlib import Path; import runtime_dependencies; "
            "runtime_root = Path(sys.argv.pop(1)).resolve(); "
            "runtime_loader = runtime_dependencies.load_runtime_dependency; "
            "runtime_dependencies.load_runtime_dependency = "
            "lambda name, project_root=None: runtime_loader(name, runtime_root); "
            "import bi_cli; bi_cli.ROOT = Path(sys.argv.pop(1)).resolve(); "
            "bi_cli.DB_PATH = bi_cli.ROOT / 'financial_reports.sqlite'; bi_cli.main()"
        )
        cli_base = [
            sys.executable,
            "-c",
            cli_runner,
            str(ROOT),
            str(project),
            "--workspace",
            DEFAULT_WORKSPACE_KEY,
            "--json",
        ]
        cli_environment = {
            **os.environ,
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }

        def run_cli(*arguments: str) -> dict[str, object]:
            result = subprocess.run(
                [*cli_base, *arguments],
                cwd=ROOT,
                env=cli_environment,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            if result.returncode != 0:
                raise AssertionError(
                    f"DuckDB CLIAgent 回归失败 ({result.returncode})\nstdout={result.stdout}\nstderr={result.stderr}"
                )
            return json.loads(result.stdout)

        # The subprocess uses this repository's CLI code while registry/data
        # paths remain confined to the temporary project root via the explicit
        # test-only root override.
        list_receipt = run_cli("list-tables")
        assert any(item["tableKey"] == "订单" and item["rows"] == 2 for item in list_receipt)
        alias_result = subprocess.run(
            [
                sys.executable,
                "-c",
                cli_runner,
                str(ROOT),
                str(project),
                "--db",
                str(registered_store.database_path),
                "--json",
                "list-tables",
            ],
            cwd=ROOT,
            env=cli_environment,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert alias_result.returncode == 0, alias_result.stderr
        assert any(
            item["tableKey"] == "订单" and item["rows"] == 2
            for item in json.loads(alias_result.stdout)
        )
        query_receipt = run_cli(
            "query-table",
            "--table",
            "订单",
            "--mode",
            "detail",
            "--column",
            "订单号",
            "--column",
            "原始编码",
            "--limit",
            "2",
        )
        assert len(query_receipt["tableQuery"]["rows"]) == 2
        preview_receipt = run_cli(
            "preview-import",
            str(preview_path),
            "--table",
            "订单",
            "--unique-field",
            "订单号",
            "--conflict-rule",
            "overwrite",
        )
        assert preview_receipt["customRulePreview"]["tableKey"] == "订单"
        cli_create_path = project / "cli-persistent-create.csv"
        cli_append_path = project / "cli-persistent-append.csv"
        cli_merge_path = project / "cli-persistent-merge.csv"
        cli_replace_path = project / "cli-persistent-replace.csv"
        cli_create_path.write_text("record_key,value\nA,1\nB,2\n", encoding="utf-8")
        cli_append_path.write_text("record_key,value\nC,3\n", encoding="utf-8")
        cli_merge_path.write_text("record_key,value\nA,9\nD,4\n", encoding="utf-8")
        cli_replace_path.write_text("record_key,value\nZ,5\n", encoding="utf-8")
        cli_created = run_cli(
            "import-file", str(cli_create_path), "--mode", "create",
            "--request-key", "storage-cli-import-create",
        )
        cli_table_key = str(cli_created["importResult"]["tableKey"])
        assert cli_created["importResult"]["afterRows"] == 2
        assert str(cli_created["persistentImportJobKey"]).startswith("importjob_")
        cli_appended = run_cli(
            "import-file", str(cli_append_path), "--mode", "append", "--table", cli_table_key,
            "--request-key", "storage-cli-import-append",
        )
        assert cli_appended["importResult"]["afterRows"] == 3
        cli_merged = run_cli(
            "import-file", str(cli_merge_path), "--mode", "merge", "--table", cli_table_key,
            "--unique-field", "record_key", "--conflict-rule", "overwrite",
            "--request-key", "storage-cli-import-merge",
        )
        assert cli_merged["importResult"]["insertedRows"] == 1
        assert cli_merged["importResult"]["overwrittenRows"] == 1
        cli_replaced = run_cli(
            "import-file", str(cli_replace_path), "--mode", "replace", "--table", cli_table_key,
            "--request-key", "storage-cli-import-replace",
        )
        assert cli_replaced["importResult"]["afterRows"] == 1
        assert cli_replaced["recoverySnapshot"]["status"] == "ready"
        cli_replay = run_cli(
            "import-file", str(cli_replace_path), "--mode", "replace", "--table", cli_table_key,
            "--request-key", "storage-cli-import-replace",
        )
        assert cli_replay["audit"]["replayed"] is True
        assert cli_replay["importResult"]["afterRows"] == 1
        export_path = project / "cli-export-config.json"
        export_receipt = run_cli("export-config", str(export_path))
        assert export_receipt["exported"] == str(export_path)
        assert export_path.is_file()
        numeric_query_receipt = run_cli(
            "query",
            "--table",
            "订单",
            "--measure",
            "金额",
            "--agg",
            "sum",
            "--filter",
            "金额:gte:10",
        )
        assert list(numeric_query_receipt["rows"][0].values()) == [12.5]
        write_receipt = run_cli(
            "set-field-config",
            "订单",
            "--field",
            "订单号",
            "--label",
            "订单唯一号",
            "--request-key",
            "storage-regression-cli-audit-write",
        )
        assert write_receipt["audit"]["requestKey"] == "storage-regression-cli-audit-write"
        with registered_store.connect() as connection:
            assert connection.execute(
                'SELECT "显示名" FROM "表格字段配置" WHERE "数据表键" = ? AND "字段名" = ?',
                ("订单", "订单号"),
            ).fetchone()[0] == "订单唯一号"
            assert connection.execute(
                'SELECT COUNT(*) FROM "操作审计" WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ?',
                (DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY, "storage-regression-cli-audit-write"),
            ).fetchone()[0] == 1
        blank_workspace = create_workspace(
            project,
            source,
            "DuckDB 空白沙盒",
            mode="blank",
            source_workspace_key=DEFAULT_WORKSPACE_KEY,
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            request_key="storage-regression-blank",
        )
        clone_workspace = create_workspace(
            project,
            source,
            "DuckDB 克隆沙盒",
            mode="clone",
            source_workspace_key=DEFAULT_WORKSPACE_KEY,
            user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            request_key="storage-regression-clone",
        )
        assert blank_workspace["storageEngine"] == "duckdb"
        assert clone_workspace["storageEngine"] == "duckdb"
        assert Path(blank_workspace["databasePath"]).suffix == ".duckdb"
        assert Path(clone_workspace["databasePath"]).suffix == ".duckdb"
        _, clone_store = resolve_workspace_store(
            project,
            source,
            clone_workspace["key"],
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
        )
        with clone_store.connect() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS deletion_probe(id BIGINT)")
        clone_directory = (project / clone_workspace["databasePath"]).parent
        assert (clone_directory / "temp").is_dir()
        set_workspace_status(
            project,
            source,
            clone_workspace["key"],
            "archived",
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            request_key="storage-regression-archive-clone",
        )
        delete_workspace(
            project,
            source,
            clone_workspace["key"],
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            request_key="storage-regression-delete-clone",
        )
        assert not clone_directory.exists()
        _, new_user_primary = create_user_workspace(
            project,
            source,
            "DuckDB 新用户工作区",
            password=None,
            source_workspace_key=DEFAULT_WORKSPACE_KEY,
            request_key="storage-regression-new-user",
        )
        assert new_user_primary["storageEngine"] == "duckdb"
        assert Path(new_user_primary["databasePath"]).suffix == ".duckdb"
        with registered_store.connect() as connection:
            connection.execute(
                'INSERT INTO "订单" ("订单号", "金额", "原始编码") VALUES (?, ?, ?)',
                ["A-007", 7.0, "00011"],
            )
        try:
            rollback_workspace_duckdb_activation(
                project,
                source,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                manifest_path,
                expected_activation_key=prepared["activationKey"],
                request_key="storage-regression-lossy-rollback",
            )
        except StorageMigrationError as error:
            assert "已有写入" in str(error)
        else:
            raise AssertionError("DuckDB 已写入后必须拒绝无损回滚")
        assert find_workspace(project, source, DEFAULT_WORKSPACE_KEY)["storageEngine"] == "duckdb"

        active_payload = b"id,value\nactive-1,pending\n"
        completed_payload = b"id,value\ncomplete-1,done\n"
        source_database = project / find_workspace(project, source, DEFAULT_WORKSPACE_KEY)["databasePath"]
        source_descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            source_database,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
        )
        runtime_connection = connect_workspace_database(
            source_descriptor,
            purpose="write",
            project_root=ROOT,
            close_on_context_exit=True,
        )
        with runtime_connection as connection:
            active_upload_receipt = persist_upload_stream(
                connection,
                project,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                "active-replace.csv",
                io.BytesIO(active_payload),
                len(active_payload),
                request_key="duckdb-snapshot-active-upload",
                max_body_bytes=1024 * 1024,
            )
            active_job, _ = create_import_job(
                connection,
                upload_token=active_upload_receipt["uploadToken"],
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
                execution="direct",
                action="replace",
                table_key="订单",
                request_key="duckdb-snapshot-active-import",
                project_root=project,
            )
            active_stage = str(active_job["stagingTable"])
            active_stage_payload = os.urandom(8 * 1024 * 1024)
            connection.execute(f'CREATE TABLE "{active_stage}" ("id" VARCHAR, "payload" BLOB)')
            connection.execute(f'INSERT INTO "{active_stage}" VALUES (?, ?)', ("active-1", active_stage_payload))
            update_upload_staging(
                connection,
                active_upload_receipt["uploadToken"],
                active_job["userWorkspaceKey"],
                active_job["workspaceKey"],
                {"status": "ready", "rowCount": 1},
            )

            completed_upload_receipt = persist_upload_stream(
                connection,
                project,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                "completed-append.csv",
                io.BytesIO(completed_payload),
                len(completed_payload),
                request_key="duckdb-snapshot-completed-upload",
                max_body_bytes=1024 * 1024,
            )
            completed_job, _ = create_import_job(
                connection,
                upload_token=completed_upload_receipt["uploadToken"],
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
                execution="direct",
                action="append",
                table_key="订单",
                request_key="duckdb-snapshot-completed-import",
                project_root=project,
            )
            completed_stage = str(completed_job["stagingTable"])
            connection.execute(f'CREATE TABLE "{completed_stage}" ("id" VARCHAR, "value" VARCHAR)')
            connection.execute(f'INSERT INTO "{completed_stage}" VALUES (?, ?)', ("complete-1", "done"))
            update_upload_staging(
                connection,
                completed_upload_receipt["uploadToken"],
                completed_job["userWorkspaceKey"],
                completed_job["workspaceKey"],
                {"status": "ready", "rowCount": 1},
            )
            update_import_job(
                connection,
                completed_job["jobKey"],
                completed_job["userWorkspaceKey"],
                completed_job["workspaceKey"],
                status="succeeded",
                stage="completed",
                progress=100,
                message="导入完成",
                result={"importResult": {"insertedRows": 1}},
            )
            mark_upload_consumed(
                connection, completed_upload_receipt["uploadToken"], completed_job["userWorkspaceKey"], completed_job["workspaceKey"],
            )
            connection.execute(
                f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "暂存表名" = \'\' WHERE "任务键" = ?',
                (completed_job["jobKey"],),
            )
            connection.execute(
                f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "暂存表名" = \'\' WHERE "上传令牌" = ?',
                (completed_upload_receipt["uploadToken"],),
            )

            no_stage_payload = b"id,value\nno-stage-1,pending\n"
            no_stage_upload_receipt = persist_upload_stream(
                connection,
                project,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                "no-stage.csv",
                io.BytesIO(no_stage_payload),
                len(no_stage_payload),
                request_key="duckdb-snapshot-no-stage-upload",
                max_body_bytes=1024 * 1024,
            )
            no_stage_job, _ = create_import_job(
                connection,
                upload_token=no_stage_upload_receipt["uploadToken"],
                user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                workspace_key=DEFAULT_WORKSPACE_KEY,
                execution="direct",
                action="replace",
                table_key="订单",
                request_key="duckdb-snapshot-no-stage-import",
                project_root=project,
            )
            connection.execute(
                f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "暂存表名" = \'\' WHERE "任务键" = ?',
                (no_stage_job["jobKey"],),
            )
            connection.execute(
                f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "暂存表名" = \'\' WHERE "上传令牌" = ?',
                (no_stage_upload_receipt["uploadToken"],),
            )

            fresh_payload = b"id,value\nfresh-1,waiting\n"
            fresh_upload_receipt = persist_upload_stream(
                connection,
                project,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                "fresh-upload.csv",
                io.BytesIO(fresh_payload),
                len(fresh_payload),
                request_key="duckdb-snapshot-fresh-upload",
                max_body_bytes=1024 * 1024,
            )
            connection.execute(
                f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "暂存表名" = \'\' WHERE "上传令牌" = ?',
                (fresh_upload_receipt["uploadToken"],),
            )
            ensure_product_hardening_tables(connection)
            record_audit_event(
                connection,
                spec=AuditEventSpec(
                    user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
                    workspace_key=DEFAULT_WORKSPACE_KEY,
                    actor="storage-regression",
                    role="owner",
                    source="regression",
                    object_type="import-job",
                    object_key=completed_job["jobKey"],
                    action="complete",
                    request_key="duckdb-snapshot-completed-import-audit",
                    details={"insertedRows": 1},
                ),
            )
            active_upload = get_upload(
                connection,
                active_upload_receipt["uploadToken"],
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                project_root=project,
            )
            active_upload_path = Path(active_upload["path"])
            no_stage_upload_path = Path(get_upload(
                connection,
                no_stage_upload_receipt["uploadToken"],
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                project_root=project,
            )["path"])
            fresh_upload_path = Path(get_upload(
                connection,
                fresh_upload_receipt["uploadToken"],
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
                project_root=project,
            )["path"])
            completed_upload_path = Path(connection.execute(
                f'SELECT "存储路径" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
                (completed_upload_receipt["uploadToken"],),
            ).fetchone()[0])
            connection.execute(
                f'INSERT INTO "{IMPORT_UPLOAD_TABLE}" '
                '("上传令牌", "用户工作区键", "沙盒工作区键", "上传请求键", "文件名", "扩展名", '
                '"文件大小", "文件摘要", "存储路径", "状态", "认领任务键", "暂存表名", "暂存JSON", '
                '"创建时间", "更新时间", "过期时间") '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 'consumed', '', '', '{}', ?, ?, ?)",
                (
                    "upload_cleared_history_000000000001",
                    DEFAULT_USER_WORKSPACE_KEY,
                    DEFAULT_WORKSPACE_KEY,
                    "duckdb-snapshot-cleared-history-upload",
                    "cleared-history.csv",
                    ".csv",
                    0,
                    "0" * 64,
                    "2026-08-13T00:00:00",
                    "2026-08-13T00:00:00",
                    "2099-01-01T00:00:00",
                ),
            )
        assert active_upload_path.read_bytes() == active_payload
        assert no_stage_upload_path.read_bytes() == no_stage_payload
        assert fresh_upload_path.read_bytes() == fresh_payload
        assert completed_upload_path.read_bytes() == completed_payload

        snapshot = create_workspace_snapshot(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            label="DuckDB 快照",
            request_key="storage-regression-snapshot",
        )
        assert snapshot["schemaVersion"] == 2
        assert snapshot["database"]["engine"] == "duckdb"
        assert snapshot["runtimeSanitizer"]["sanitizerVersion"] == "abcd.snapshot-runtime-sanitizer.v1"
        sanitizer_counts = snapshot["runtimeSanitizer"]["counts"]
        assert sanitizer_counts["matchedStageReferences"] >= 2
        assert sanitizer_counts["removedStageTables"] >= 2
        assert sanitizer_counts["terminatedImportJobs"] >= 2
        assert sanitizer_counts["consumedImportUploads"] >= 3
        assert sanitizer_counts["cleanedJobStageReferences"] >= 1
        assert sanitizer_counts["cleanedUploadArtifacts"] >= 4
        snapshot_database = (
            project
            / "workspaces"
            / ".snapshots"
            / DEFAULT_USER_WORKSPACE_KEY
            / DEFAULT_WORKSPACE_KEY
            / snapshot["snapshotKey"]
            / "workspace.duckdb"
        )
        snapshot_connection = connect_workspace_database(
            WorkspaceStorageDescriptor(
                "duckdb",
                snapshot_database,
                DEFAULT_USER_WORKSPACE_KEY,
                DEFAULT_WORKSPACE_KEY,
            ),
            read_only=True,
            purpose="query",
            project_root=ROOT,
            close_on_context_exit=True,
        )
        with snapshot_connection as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = current_schema() AND table_name LIKE '__abcd_import_stage_%'"
            ).fetchone()[0] == 0
            sanitized_job = connection.execute(
                f'SELECT "状态", "暂存表名", "错误JSON" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (active_job["jobKey"],),
            ).fetchone()
            assert tuple(sanitized_job[0:2]) == ("canceled", "")
            assert json.loads(str(sanitized_job[2]))["code"] == "SNAPSHOT_TRANSIENT_IMPORT_REMOVED"
            assert tuple(connection.execute(
                f'SELECT "状态", "存储路径", "暂存表名", "暂存JSON" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
                (active_upload_receipt["uploadToken"],),
            ).fetchone()) == ("consumed", "", "", "{}")
            completed_history = connection.execute(
                f'SELECT "状态", "结果JSON", "暂存表名" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (completed_job["jobKey"],),
            ).fetchone()
            assert completed_history[0] == "succeeded"
            assert json.loads(str(completed_history[1]))["importResult"]["insertedRows"] == 1
            assert completed_history[2] == ""
            assert connection.execute(
                f'SELECT "状态" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (no_stage_job["jobKey"],),
            ).fetchone()[0] == "canceled"
            assert tuple(connection.execute(
                f'SELECT "状态", "存储路径" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
                (fresh_upload_receipt["uploadToken"],),
            ).fetchone()) == ("consumed", "")
            assert connection.execute(
                f'SELECT COUNT(*) FROM "{IMPORT_UPLOAD_TABLE}" '
                'WHERE "存储路径" <> \'\' OR "认领任务键" <> \'\' OR "暂存表名" <> \'\' OR "暂存JSON" <> \'{}\''
            ).fetchone()[0] == 0
            assert connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                ("duckdb-snapshot-completed-import-audit",),
            ).fetchone()[0] == 1

        source_verification = connect_workspace_database(
            source_descriptor,
            read_only=True,
            purpose="query",
            project_root=ROOT,
            close_on_context_exit=True,
        )
        with source_verification as connection:
            assert connection.execute(f'SELECT COUNT(*) FROM "{active_stage}"').fetchone()[0] == 1
            assert connection.execute(f'SELECT COUNT(*) FROM "{completed_stage}"').fetchone()[0] == 1
            assert tuple(connection.execute(
                f'SELECT "状态", "暂存表名" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (active_job["jobKey"],),
            ).fetchone()) == ("staging", active_stage)
            assert tuple(connection.execute(
                f'SELECT "状态", "存储路径" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
                (active_upload_receipt["uploadToken"],),
            ).fetchone()) == ("staged", str(active_upload_path))
        assert active_upload_path.read_bytes() == active_payload
        assert no_stage_upload_path.read_bytes() == no_stage_payload
        assert fresh_upload_path.read_bytes() == fresh_payload
        assert completed_upload_path.read_bytes() == completed_payload
        verified = verify_workspace_snapshot(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            snapshot["snapshotKey"],
        )
        assert verified["sha256"] == snapshot["sha256"]
        restored = restore_workspace_snapshot(
            project,
            source,
            DEFAULT_USER_WORKSPACE_KEY,
            DEFAULT_WORKSPACE_KEY,
            snapshot["snapshotKey"],
            "DuckDB 恢复副本",
            request_key="storage-regression-restore",
        )
        assert restored["workspace"]["storageEngine"] == "duckdb"
        assert Path(restored["workspace"]["databasePath"]).suffix == ".duckdb"
        restored_database = project / restored["workspace"]["databasePath"]
        restored_connection = connect_workspace_database(
            WorkspaceStorageDescriptor(
                "duckdb",
                restored_database,
                DEFAULT_USER_WORKSPACE_KEY,
                restored["workspace"]["key"],
            ),
            read_only=True,
            purpose="query",
            project_root=ROOT,
            close_on_context_exit=True,
        )
        with restored_connection as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = current_schema() AND table_name LIKE '__abcd_import_stage_%'"
            ).fetchone()[0] == 0
            assert tuple(connection.execute(
                f'SELECT "状态", "暂存表名" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (active_job["jobKey"],),
            ).fetchone()) == ("canceled", "")
            assert connection.execute(
                f'SELECT "状态" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (completed_job["jobKey"],),
            ).fetchone()[0] == "succeeded"
            assert connection.execute(
                f'SELECT "状态" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (no_stage_job["jobKey"],),
            ).fetchone()[0] == "canceled"
            assert connection.execute(
                f'SELECT COUNT(*) FROM "{IMPORT_UPLOAD_TABLE}" '
                'WHERE "存储路径" <> \'\' OR "认领任务键" <> \'\' OR "暂存表名" <> \'\' OR "暂存JSON" <> \'{}\''
            ).fetchone()[0] == 0
            assert connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                ("duckdb-snapshot-completed-import-audit",),
            ).fetchone()[0] == 1
        migrated_main_database = project / reactivated["workspace"]["databasePath"]
        set_workspace_status(
            project,
            source,
            DEFAULT_WORKSPACE_KEY,
            "archived",
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            request_key="storage-regression-archive-main",
        )
        delete_workspace(
            project,
            source,
            DEFAULT_WORKSPACE_KEY,
            expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
            request_key="storage-regression-delete-main",
        )
        assert not source.exists()
        assert not migrated_main_database.exists()
        assert not manifest_path.exists()

    root_probe_code = (
        "import json,sys; from pathlib import Path; "
        "from runtime_dependencies import probe_runtime_dependencies; "
        "print(json.dumps(probe_runtime_dependencies(Path(sys.argv[1]))))"
    )
    root_environment = dict(os.environ)
    root_environment.pop("ABCD_PYTHON_VENDOR", None)
    capability = json.loads(subprocess.check_output(
        [sys.executable, "-c", root_probe_code, str(ROOT)],
        cwd=ROOT,
        env=root_environment,
        text=True,
    ))
    assert capability["ok"] is True, capability
    assert {
        name: item["version"]
        for name, item in capability["dependencies"].items()
    } == RUNTIME_DEPENDENCIES
    assert all(item["controlled"] for item in capability["dependencies"].values())
    project_vendor = (ROOT / ".vendor" / "python").resolve()
    if project_vendor.is_dir():
        assert all(
            Path(item["origin"]).resolve().is_relative_to(project_vendor)
            for item in capability["dependencies"].values()
        ), capability

    print(json.dumps({
        "status": "ok",
        "dependencies": RUNTIME_DEPENDENCIES,
        "migration": "sqlite-to-duckdb",
        "snapshot": "duckdb-create-verify-restore",
        "persistentImport": "duckdb-four-modes-preview-cancel-restart",
        "cliImportConnector": "duckdb-sealed-preview-scope-ttl-four-modes-replay",
        "runtimeLimits": limits,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

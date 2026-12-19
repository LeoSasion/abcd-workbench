"""Disposable, synthetic fixtures for the regression scripts."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from contextlib import closing
from pathlib import Path

import apparel_followup
import apparel_review_plan
from bi_metadata import (
    ensure_local_secret_table,
    ensure_theme_palette_table,
    ensure_user_preferences_table,
)
from business_knowledge import ensure_business_knowledge_table
from calculated_fields import ensure_calculated_field_table
from connector_sync import ensure_connector_table
from dashboard_schema import ensure_dashboard_tables
from field_equivalence_store import EquivalenceStore
from field_profiles import ensure_field_profile_cache_table
from import_dashboard_data import ensure_import_job_table, ensure_import_policy_table
from product_hardening import ensure_product_hardening_tables
from relationship_tools import ensure_relationship_table
from runtime_dependencies import PROJECT_VENDOR_RELATIVE_PATH, load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from talent_map_service import ensure_talent_map_table
from web_agent.runs import ensure_web_agent_run_tables
from web_agent.sessions import ensure_web_agent_session_table
from workspace_database import (
    WorkspaceDatabaseConnection,
    connect_workspace_database,
    engine_identity_column_sql,
)
from workspace_registry import DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_DATABASE_PATH, DEFAULT_WORKSPACE_KEY
from workspace_schema import NAV_TABLE, TABLE_FIELD_TABLE, TABLE_VIEW_TABLE

ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = ROOT / "tmp"
CONTROL_DATABASE_NAME = "financial_reports.sqlite"
FIXTURE_MARKER = ".abcd-regression-fixture"


def require_tmp_path(path: Path) -> Path:
    path = path.resolve()
    if TMP_ROOT.resolve() != TMP_ROOT or TMP_ROOT not in path.parents:
        raise ValueError(f"Regression fixtures must reside under {TMP_ROOT}: {path}")
    return path


def require_fixture_database(path: Path) -> None:
    # The visual suite serves a disposable installation from tmp/reg-*/.
    if (
        os.environ.get("ABCD_ISOLATED_REGRESSION_ROOT") == str(ROOT)
        and ROOT.parent.name == "tmp"
        and re.fullmatch(r"reg-[a-z0-9_]{8}", ROOT.name)
        and path.resolve() == path
        and path.parent.parent == ROOT / "workspaces/user-main"
        and re.fullmatch(r"main|workspace-[a-f0-9]{8}", path.parent.name)
        and path.name == "workspace.duckdb"
    ):
        return
    require_tmp_path(path)


def require_fixture_project(path: Path) -> Path:
    project = require_tmp_path(path)
    if (
        path.absolute() != project
        or project.parent != TMP_ROOT
        or not re.fullmatch(r"r-[0-9a-f]{16}", project.name)
        or not (project / FIXTURE_MARKER).is_file()
    ):
        raise ValueError(f"Unexpected regression fixture directory: {path}")
    return project


def ensure_fixture_catalog_tables(connection: WorkspaceDatabaseConnection) -> None:
    nav_identity = engine_identity_column_sql(connection, NAV_TABLE)
    connection.execute(
        f'''
        CREATE TABLE IF NOT EXISTS "{NAV_TABLE}" (
            "id" {nav_identity},
            "模块键" TEXT NOT NULL UNIQUE,
            "模块名称" TEXT NOT NULL,
            "模块类型" TEXT NOT NULL,
            "数据表键" TEXT NOT NULL,
            "排序" INTEGER NOT NULL DEFAULT 0,
            "创建来源" TEXT NOT NULL DEFAULT 'manual',
            "Agent可管理" INTEGER NOT NULL DEFAULT 0,
            "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        '''
    )
    view_identity = engine_identity_column_sql(connection, TABLE_VIEW_TABLE)
    connection.execute(
        f'''
        CREATE TABLE IF NOT EXISTS "{TABLE_VIEW_TABLE}" (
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
        '''
    )
    field_identity = engine_identity_column_sql(connection, TABLE_FIELD_TABLE)
    connection.execute(
        f'''
        CREATE TABLE IF NOT EXISTS "{TABLE_FIELD_TABLE}" (
            "id" {field_identity},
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
        )
        '''
    )


def create_regression_database(database: Path) -> Path:
    """Create a blank DuckDB with the product metadata needed by regression cases."""
    database = require_tmp_path(database)
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise FileExistsError(database)
    # Only the child CLI loads the runtime copied into a disposable project.
    load_duckdb(ROOT).connect(str(database)).close()
    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        database,
        DEFAULT_USER_WORKSPACE_KEY,
        DEFAULT_WORKSPACE_KEY,
    )
    with closing(connect_workspace_database(
        descriptor,
        purpose="regression-workspace-fixture",
        project_root=ROOT,
    )) as connection:
        ensure_web_agent_run_tables(connection)
        ensure_web_agent_session_table(connection)
        ensure_fixture_catalog_tables(connection)
        for initialize in (
            ensure_dashboard_tables,
            ensure_relationship_table,
            ensure_connector_table,
            ensure_user_preferences_table,
            ensure_theme_palette_table,
            ensure_local_secret_table,
            ensure_calculated_field_table,
            ensure_field_profile_cache_table,
            ensure_import_policy_table,
            ensure_import_job_table,
            ensure_product_hardening_tables,
            ensure_talent_map_table,
            ensure_business_knowledge_table,
            apparel_review_plan.ensure_table,
            apparel_followup.ensure_table,
        ):
            initialize(connection)
        EquivalenceStore(connection).ensure()
        connection.commit()
    return database


def create_fixture_table(connection, filename, fields, rows):
    from import_dashboard_data import create_custom_table
    from import_job_schema import import_staging_table_name
    from sqlite_helpers import quote_identifier
    from storage_engine import workspace_store

    require_fixture_database(connection.descriptor.database_path)
    stage = import_staging_table_name(uuid.uuid4().hex)
    engine = workspace_store(connection.descriptor, project_root=ROOT).import_engine()
    engine.create_staging_from_rows(
        connection, stage, ["__row_no", *fields],
        ([str(i).zfill(12), *(row.get(key, "") for key in fields)] for i, row in enumerate(rows, 1)),
    )
    result = create_custom_table(connection, filename, fields, rows[:100], staging_table=stage, total_records=len(rows))
    connection.execute(f"DROP TABLE {quote_identifier(stage)}")
    return result


def iter_fastexcel_rows(path: Path):
    from import_dashboard_data import open_fastexcel_table

    with open_fastexcel_table(require_tmp_path(path)) as (_, rows):
        yield from rows


def create_module_table_from_upload(
    filename: str, content: Path | bytes, *, connection: WorkspaceDatabaseConnection,
    user_workspace_key: str, workspace_key: str, request_key: str = "",
) -> dict:
    """Import a disposable file via the real staging and execution paths."""
    from import_dashboard_data import execute_staged_import, stage_uploaded_table
    from import_job_schema import import_staging_table_name
    from sqlite_helpers import quote_identifier
    from storage_engine import workspace_store

    descriptor = connection.descriptor
    require_fixture_database(descriptor.database_path)
    if (descriptor.user_workspace_key, descriptor.workspace_key) != (user_workspace_key, workspace_key):
        raise ValueError("Synthetic upload scope does not match the fixture database")
    stage = import_staging_table_name(uuid.uuid4().hex)
    with tempfile.TemporaryDirectory(dir=TMP_ROOT, prefix="fixture-upload-") as temporary:
        source = content
        if isinstance(content, bytes):
            source = Path(temporary) / ("fixture" + Path(filename).suffix)
            source.write_bytes(content)
        stage_uploaded_table(
            connection, stage, filename, require_tmp_path(source),
            import_engine=workspace_store(descriptor, project_root=ROOT).import_engine(),
        )
        result = execute_staged_import(
            connection, staging_table=stage, filename=filename, action="create", request_key=request_key,
        )
        connection.execute(f"DROP TABLE {quote_identifier(stage)}")
        return result


def write_import_workbook(path: Path) -> None:
    from openpyxl import Workbook

    headers = [f"备用字段{index:02}" for index in range(41)]
    fields = {
        0: "售后单号",
        1: "店铺",
        2: "可选物流单号",
        3: "售后状态",
        4: "退款金额",
        5: "原商品金额",
        6: "商品件数",
        7: "申请日期",
        21: "渠道",
        23: "服务分类",
        37: "订单来源",
        38: "收货地区",
        39: "退款类型",
        40: "币种",
    }
    for index, name in fields.items():
        headers[index] = name

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet()
    sheet.append(headers)
    for number in range(1, 402):
        row = ["保留"] * len(headers)
        row[0] = f"test-{number:04}"
        row[1] = "示例店铺"
        row[2] = None if number <= 244 else f"parcel-{number:04}"
        row[3:8] = [
            "退款完成" if number % 2 else "处理中",
            number * 2.5,
            number * 4.5,
            number % 8 + 1,
            f"2026-01-{number % 28 + 1:02}",
        ]
        row[21], row[23] = "线上", "标准"
        row[37:41] = ["回归样本", "华东", "退货退款", "CNY"]
        sheet.append(row)
    workbook.save(path)


def bootstrap(project: Path) -> dict[str, str]:
    project = require_tmp_path(project)
    project.mkdir()
    (project / FIXTURE_MARKER).touch()
    # Runtime dependency checks and bundled resources also resolve paths from __file__.
    # Execute the CLI from this copy so they agree with the fixture's data root.
    for source in ROOT.glob("*.py"):
        shutil.copy2(source, project / source.name)
    for relative in ("config", "requirements", "web_agent", ".agents/skills/web-agent"):
        shutil.copytree(
            ROOT / relative,
            project / relative,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    vendor = ROOT / PROJECT_VENDOR_RELATIVE_PATH
    if vendor.is_dir():
        shutil.copytree(vendor, project / PROJECT_VENDOR_RELATIVE_PATH)
    (project / CONTROL_DATABASE_NAME).touch()
    create_regression_database(project / DEFAULT_WORKSPACE_DATABASE_PATH)
    import_database = create_regression_database(project / "import.duckdb")
    workbook = project / "synthetic-aftersales.xlsx"
    write_import_workbook(workbook)
    return {"database": str(import_database), "workbook": str(workbook)}


def validate_synthetic_config() -> int:
    from bi_cli import validate_config

    temp_root = require_tmp_path(TMP_ROOT / "preflight").parent
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-preflight-", dir=temp_root) as temporary:
        database = create_regression_database(Path(temporary) / "workspace.duckdb")
        descriptor = WorkspaceStorageDescriptor("duckdb", database, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY)
        with closing(connect_workspace_database(descriptor, purpose="preflight-config", project_root=ROOT)) as connection:
            errors, warnings = validate_config(connection)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
    return int(bool(errors))


def main() -> int:
    if sys.argv[1:] == ["validate-config"]:
        return validate_synthetic_config()
    mode, path = sys.argv[1:]
    project = require_tmp_path(Path(path))
    if mode == "cleanup":
        shutil.rmtree(require_fixture_project(Path(path)))
    elif mode == "bootstrap":
        print(json.dumps(bootstrap(project)))
    else:
        raise ValueError(f"Unknown regression fixture command: {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Construct a clean ABCD installation without a template or an existing workspace."""
from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import apparel_review_plan
import apparel_followup
import workspace_registry as registry
from field_equivalence_store import EquivalenceStore
from runtime_dependencies import load_duckdb
from settings_registry import initialize_user_workspace_settings
from storage_engine import WorkspaceStorageDescriptor
from storage_migration import _candidate_workspace_startup_schema_migrators
from workspace_database import database_table_names, engine_identity_column_sql, workspace_database
from workspace_schema import NAV_TABLE, TABLE_FIELD_TABLE, TABLE_VIEW_TABLE


CODE_ROOT = Path(__file__).resolve().parent
SCHEMA = "abcd-workspace-bootstrap/v1"
CONTROL_FILE = "financial_reports.sqlite"
USER = registry.DEFAULT_USER_WORKSPACE_KEY
WORKSPACE = registry.DEFAULT_WORKSPACE_KEY


def _create_catalog(connection) -> None:
    # These three original catalogs previously came only from the installed template.
    connection.execute(f'''CREATE TABLE "{NAV_TABLE}" (
        "id" {engine_identity_column_sql(connection, NAV_TABLE)},
        "模块键" TEXT NOT NULL UNIQUE, "模块名称" TEXT NOT NULL, "模块类型" TEXT NOT NULL,
        "数据表键" TEXT NOT NULL, "排序" INTEGER NOT NULL DEFAULT 0,
        "创建时间" TEXT NOT NULL, "更新时间" TEXT NOT NULL
    )''')
    connection.execute(f'''CREATE TABLE "{TABLE_FIELD_TABLE}" (
        "id" {engine_identity_column_sql(connection, TABLE_FIELD_TABLE)},
        "数据表键" TEXT NOT NULL, "字段名" TEXT NOT NULL, "显示名" TEXT NOT NULL, "字段类型" TEXT NOT NULL,
        "可筛选" INTEGER NOT NULL DEFAULT 1, "可排序" INTEGER NOT NULL DEFAULT 1,
        "默认显示" INTEGER NOT NULL DEFAULT 1, "宽度" INTEGER NOT NULL DEFAULT 160,
        "排序" INTEGER NOT NULL DEFAULT 0, "创建时间" TEXT NOT NULL, "更新时间" TEXT NOT NULL,
        UNIQUE ("数据表键", "字段名")
    )''')
    connection.execute(f'''CREATE TABLE "{TABLE_VIEW_TABLE}" (
        "id" {engine_identity_column_sql(connection, TABLE_VIEW_TABLE)},
        "视图键" TEXT NOT NULL UNIQUE, "模块键" TEXT NOT NULL, "视图名称" TEXT NOT NULL,
        "标签名" TEXT NOT NULL DEFAULT '', "数据表键" TEXT NOT NULL, "配置JSON" TEXT NOT NULL DEFAULT '{{}}',
        "排序" INTEGER NOT NULL DEFAULT 0, "创建时间" TEXT NOT NULL, "更新时间" TEXT NOT NULL
    )''')


def create_empty_workspace_database(descriptor: WorkspaceStorageDescriptor) -> None:
    """Publish only fully initialized, explicitly scoped, new DuckDB files."""
    if descriptor.engine != "duckdb" or not all(
        registry.WORKSPACE_KEY_PATTERN.fullmatch(key)
        for key in (descriptor.user_workspace_key, descriptor.workspace_key)
    ):
        raise ValueError("空库初始化需要 DuckDB 和有效的用户工作区与沙盒双键")
    path = descriptor.raw_database_path
    if path.suffix.lower() != ".duckdb" or os.path.lexists(path) or path != descriptor.database_path:
        raise ValueError("空库目标必须为全新的独立 .duckdb 路径")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".empty-", dir=path.parent) as staging:
        candidate = WorkspaceStorageDescriptor(
            "duckdb", Path(staging) / path.name, descriptor.user_workspace_key, descriptor.workspace_key,
        )
        load_duckdb(CODE_ROOT).connect(str(candidate.database_path)).close()
        with workspace_database(candidate, project_root=CODE_ROOT, purpose="workspace-bootstrap") as connection:
            _create_catalog(connection)
            connection.commit()
            for _, ensure in _candidate_workspace_startup_schema_migrators():
                ensure(connection)
                connection.commit()
            EquivalenceStore(connection).ensure()
            apparel_review_plan.ensure_table(connection)
            apparel_followup.ensure_table(connection)
            connection.commit()
            missing = registry.PRODUCT_METADATA_TABLES.difference(database_table_names(connection))
            if missing:
                raise RuntimeError(f"空库缺少元数据表：{'、'.join(sorted(missing))}")
        # Exclusive publication. The private temporary name disappears on context exit.
        os.link(candidate.database_path, path)


def workspace_initialization_plan(root: Path) -> dict:
    target = Path(os.path.abspath(Path(root).expanduser()))
    if target != target.resolve() or target.is_relative_to(CODE_ROOT / "workspaces"):
        raise ValueError("初始化目标不能经过链接或位于已注册工作区目录")
    if target.exists() and (not target.is_dir() or (target != CODE_ROOT and any(target.iterdir()))):
        raise ValueError("仅允许在空目录或本程序的全新安装目录中初始化")
    if (os.path.lexists(target / "workspaces") or any(target.glob(f"{CONTROL_FILE}*"))
            or any(target.glob(".abcd-init-*"))):
        raise ValueError("已有工作区或不完整的安装，拒绝重新初始化。请检查并按备份恢复流程处理")
    return {
        "schema": SCHEMA, "root": str(target), "dryRun": True,
        "userWorkspaceKey": USER, "workspaceKey": WORKSPACE, "storageEngine": "duckdb",
        "databasePath": registry.DEFAULT_WORKSPACE_DATABASE_PATH,
        "controlFile": CONTROL_FILE,
    }


def initialize_workspace_root(root: Path, *, password: str | None) -> dict:
    """Create the first user and sandbox in an unpublished, empty staging directory."""
    plan = workspace_initialization_plan(root)
    target = Path(plan["root"])
    credential = registry._password_record(password) if password is not None else None
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".abcd-init-", dir=target) as staging:
        stage = Path(staging)
        control = stage / CONTROL_FILE

        def initialize():
            with closing(sqlite3.connect(control)) as connection:
                connection.execute("PRAGMA user_version = 1")
            registry.load_workspace_registry(stage, control)
            if credential is not None:
                registry._write_credential(stage, USER, credential)
            registry.list_user_workspace_members(stage, USER)
            initialize_user_workspace_settings(stage, control, USER, WORKSPACE)
            create_empty_workspace_database(WorkspaceStorageDescriptor(
                "duckdb", stage / registry.DEFAULT_WORKSPACE_DATABASE_PATH, USER, WORKSPACE,
            ))
            registry.resolve_workspace_storage_path(stage, control, WORKSPACE, expected_user_workspace_key=USER)
            return {"schema": SCHEMA, "storageEngine": "duckdb"}

        registry.run_workspace_registry_mutation(
            stage, action="workspace.initialize", actor="local-owner", role="owner", source="bootstrap",
            request_key="initial-workspace", user_workspace_key=USER, workspace_key=WORKSPACE,
            payload={"schema": SCHEMA, "passwordProvided": credential is not None}, mutation=initialize,
        )
        # Publish the complete workspace tree before the server's startup prerequisite.
        if os.path.lexists(target / "workspaces") or any(target.glob(f"{CONTROL_FILE}*")):
            raise ValueError("初始化期间目标已发生变化，拒绝覆盖")
        (stage / "workspaces").rename(target / "workspaces")
        try:
            os.link(control, target / CONTROL_FILE)
        except OSError:
            (target / "workspaces").rename(stage / "workspaces")
            raise
    return {**plan, "dryRun": False, "passwordRequired": credential is not None}

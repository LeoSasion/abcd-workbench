from __future__ import annotations

import json
import io
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime_dependencies import load_duckdb
from import_job_schema import IMPORT_EXECUTION_JOB_TABLE
from import_job_runtime import (
    IMPORT_FIRST_BATCH_TABLE,
    ImportRuntimeConflict,
    ImportRuntimeNotFound,
    _set_first_import_batch_status,
    assert_first_import_batch_job_allowed,
    cancel_first_import_batch,
    complete_first_import_batch,
    create_import_job,
    ensure_import_runtime_tables,
    pending_first_import_batch,
    persist_upload_stream,
    reserve_first_import_batch,
    update_import_job,
)
import dashboard_server as dashboard_server_module
from dashboard_schema import ensure_dashboard_tables
from export_dashboard_data import build_payload as build_database_payload
from bi_metadata import (
    recommend_indexes,
    recommend_relationships,
    replace_table_field_configs,
    sample_distinct_ratio,
)
from field_profiles import load_cached_field_profiles, load_or_refresh_field_profiles
from relationship_tools import (
    RELATION_TABLE,
    build_relationship_query,
    ensure_relationship_table,
    load_relationships,
    relationship_field_calculation_capability,
)
from semantic_query_planner import build_semantic_query_plan
from storage_engine import (
    DuckDBSnapshotAdapter,
    StorageEngineError,
    StorageReadOnlyViolation,
    WorkspaceStorageDescriptor,
    workspace_store,
)
from storage_migration import migrate_sqlite_database_to_duckdb
from table_query_tools import build_table_duplicate_report, build_table_query
from workspace_database import (
    WorkspaceDatabaseContractError,
    WorkspaceDatabaseUnsupported,
    add_database_column,
    connect_workspace_database,
    database_index_exists,
    database_table_columns,
    database_table_exists,
    database_table_info,
    database_table_names,
    engine_identity_column_sql,
    execute_insert_returning_id,
    list_database_indexes,
    workspace_database,
)
from workspace_schema import DASHBOARD_CONFIG_TABLE, TABLE_VIEW_TABLE


def create_database(engine: str, path: Path) -> WorkspaceStorageDescriptor:
    assert engine == "duckdb"
    load_duckdb(ROOT).connect(str(path)).close()
    return WorkspaceStorageDescriptor(engine, path, "test-user", f"test-{engine}")


def exercise_table_column_projection(path: Path) -> None:
    from unittest.mock import patch

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="column-projection-regression", project_root=ROOT) as connection:
        connection.execute(
            '''CREATE TABLE "Case.表" (id INTEGER, "第二 列" TEXT, "默认值" INTEGER NOT NULL DEFAULT 7,
               PRIMARY KEY (id, "第二 列"))'''
        )
        connection.execute('CREATE VIEW names_view AS SELECT id FROM "Case.表"')
        connection.execute('CREATE TEMP TABLE cached_names (cached INTEGER)')
        connection.execute('CREATE SCHEMA another_schema')
        connection.execute('CREATE TABLE another_schema."Case.表" (separate INTEGER)')
        expected = {"Case.表": ["id", "第二 列", "默认值"], "case.表": [],
                    "names_view": [], "cached_names": [], "missing": []}
        execute = connection.execute
        projections = []

        def observe_projection(*args):
            cursor = execute(*args)
            projections.append([field[0] for field in cursor.description or ()])
            return cursor

        with patch.object(connection, "execute", side_effect=observe_projection):
            assert {key: database_table_columns(connection, key) for key in expected} == expected
        assert projections == [["column_name"]] * len(expected)
        for key, names in expected.items():
            assert [item.name for item in database_table_info(connection, key)] == names

        columns = database_table_info(connection, "Case.表")
        assert [column.ordinal for column in columns] == [0, 1, 2]
        assert [column.primary_key for column in columns] == [True, True, False]
        assert (columns[-1].data_type, columns[-1].not_null, columns[-1].default_value) == ("INTEGER", True, "7")
        connection.execute("SET schema = 'another_schema'")
        assert database_table_columns(connection, "Case.表") == ["separate"]
        assert [item.name for item in database_table_info(connection, "Case.表")] == ["separate"]


def exercise_sqlite_runtime_rejection(path: Path) -> dict[str, object]:
    sqlite3.connect(path).close()
    descriptor = WorkspaceStorageDescriptor("sqlite", path, "test-user", "legacy-sqlite")
    for callback in (
        lambda: workspace_store(descriptor, project_root=ROOT),
        lambda: connect_workspace_database(descriptor, project_root=ROOT),
    ):
        try:
            callback()
        except (StorageEngineError, WorkspaceDatabaseUnsupported) as error:
            assert "DuckDB" in str(error)
        else:
            raise AssertionError("SQLite 不得进入普通工作区运行时")
    try:
        WorkspaceStorageDescriptor("", path)
    except Exception as error:
        assert "空" in str(error)
    else:
        raise AssertionError("缺失 storageEngine 必须失败关闭")
    return {"engine": "sqlite", "runtime": "rejected", "offlineFilePreserved": path.is_file()}


def exercise_import_postprocess_rollback(project: Path) -> None:
    from unittest.mock import patch

    import bi_metadata
    import import_dashboard_data
    from import_job_runtime import (
        commit_synchronous_import_job,
        complete_synchronous_import_postprocess,
        get_import_job,
        prepare_synchronous_import_job,
    )
    from lib.regression_fixtures import create_regression_database
    from workspace_registry import (
        DEFAULT_USER_WORKSPACE_KEY,
        DEFAULT_WORKSPACE_DATABASE_PATH,
        DEFAULT_WORKSPACE_KEY,
        resolve_workspace_store,
    )

    user_key = DEFAULT_USER_WORKSPACE_KEY
    workspace_key = DEFAULT_WORKSPACE_KEY
    default_database = project / "financial_reports.sqlite"
    database = create_regression_database(project / DEFAULT_WORKSPACE_DATABASE_PATH)
    _, store = resolve_workspace_store(
        project, default_database, workspace_key, expected_user_workspace_key=user_key,
    )
    assert store.database_path == database
    with workspace_database(store.descriptor, project_root=ROOT) as connection:
        connection.execute("CREATE TABLE postprocess_active_probe (id INTEGER PRIMARY KEY)")

    def open_fixture_connection(descriptor, *, purpose, project_root):
        assert project_root == project
        return workspace_database(descriptor, purpose=purpose, project_root=ROOT)

    message = "synthetic unavailable core vocabulary"

    def fail_after_active_write(connection, _table_key):
        connection.execute("INSERT INTO postprocess_active_probe VALUES (1)")
        assert connection.in_transaction
        raise FileNotFoundError(message)

    def collide_at_commit(connection, _table_key):
        connection.execute("INSERT INTO postprocess_commit_probe VALUES (1), (2)")
        with workspace_database(store.descriptor, project_root=ROOT) as competitor:
            competitor.execute("INSERT INTO postprocess_commit_probe VALUES (1)")
            competitor.commit()
        return {"synthetic": True}

    phases = (
        ("cli", "read"), ("cli", "write"), ("cli", "commit"),
        ("frontend", "read"), ("frontend", "write"), ("frontend", "commit"),
    )
    for surface, phase in phases:
        source = project / f"{surface}-{phase}.csv"
        source.write_text("account,amount\nA,10\n", encoding="utf-8")
        request_key = f"postprocess-{surface}-{phase}"
        scope = {"user_workspace_key": user_key, "workspace_key": workspace_key}
        with workspace_database(store.descriptor, project_root=ROOT) as connection:
            job, _, _, _ = prepare_synchronous_import_job(
                connection, project_root=project, source_path=source, action="create",
                request_key=request_key, import_engine=store.import_engine(), source=surface, **scope,
            )
            job_key = str(job["jobKey"])
            with connection:
                imported, replayed = commit_synchronous_import_job(
                    connection, project_root=project, job_key=job_key, plan_digest=job["planDigest"],
                    request_key=request_key, source=surface, **scope,
                )
                assert not replayed
            if phase == "commit":
                connection.execute("CREATE TABLE postprocess_commit_probe (id INTEGER PRIMARY KEY)")

        recommendations = dashboard_server_module.build_post_import_recommendations
        if phase == "write":
            recommendations = fail_after_active_write
        elif phase == "commit":
            recommendations = collide_at_commit
        with (
            patch.object(bi_metadata, "load_semantic_vocabulary", side_effect=FileNotFoundError(message)),
            patch.object(import_dashboard_data, "build_post_import_recommendations", new=recommendations),
            patch.object(dashboard_server_module, "build_post_import_recommendations", new=recommendations),
            patch.object(dashboard_server_module, "ROOT", project),
            patch.object(dashboard_server_module, "DB_PATH", default_database),
            patch.object(dashboard_server_module, "workspace_database", new=open_fixture_connection),
        ):
            if surface == "cli":
                with workspace_database(store.descriptor, project_root=ROOT) as connection:
                    effective_result, warnings = complete_synchronous_import_postprocess(
                        connection, job_key=job_key, **scope,
                    )
                assert effective_result == imported
                assert len(warnings) == 1
                assert warnings[0].startswith("数据已导入，但派生语义与推荐刷新失败：")
            else:
                dashboard_server_module._run_import_postprocess(database, user_key, workspace_key, job_key)

        with workspace_database(store.descriptor, project_root=ROOT) as connection:
            settled = get_import_job(connection, job_key, user_key, workspace_key, ensure_tables=False)
            saved = settled["result"]
            assert settled["status"] == "succeeded" and saved["committed"] is True
            assert saved["importResult"] == imported and saved["postprocess"]["status"] == "failed"
            assert connection.execute("SELECT COUNT(*) FROM postprocess_active_probe").fetchone()[0] == 0
            failure = saved["postprocess"]
            if surface == "cli":
                detail = failure["message"]
                assert saved["warnings"] == warnings == [f"数据已导入，但派生语义与推荐刷新失败：{detail}"]
            else:
                assert "relationshipValidationReceipts" not in saved
                assert failure["error"]["code"] == "IMPORT_POSTPROCESS_FAILED"
                detail = failure["error"]["message"]
                assert saved["warnings"] == [f"数据已导入，但派生建议或关系重验失败：{detail}"]
            if phase == "commit":
                assert "Failed to commit" in detail and "duplicate key" in detail
                assert [row[0] for row in connection.execute("SELECT id FROM postprocess_commit_probe")] == [1]
                connection.execute("DROP TABLE postprocess_commit_probe")
            else:
                assert detail == message
            table_key = imported["tableKey"]
            assert connection.execute(f'SELECT COUNT(*) FROM "{table_key}"').fetchone()[0] == 1
            views = connection.execute(
                f'SELECT "视图键", "模块键", "标签名", "排序", "配置JSON" '
                f'FROM "{TABLE_VIEW_TABLE}" WHERE "数据表键" = ?',
                (table_key,),
            ).fetchall()
            assert len(views) == 1 and tuple(views[0])[:4] == (f"{table_key}-default", table_key, "", 10)
            assert json.loads(views[0]["配置JSON"])["columns"] == ["account", "amount"]
            assert "是否默认" not in database_table_columns(connection, TABLE_VIEW_TABLE)


def exercise_import_recommendation_semantics(path: Path) -> None:
    from unittest.mock import patch

    import bi_metadata
    import import_dashboard_data

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, project_root=ROOT) as connection:
        connection.execute('CREATE TABLE semantic_source AS SELECT i AS order_id, i::DOUBLE AS amount FROM range(10001) t(i)')
        bi_metadata.upsert_semantics(connection, [
            {"tableKey": "semantic_source", "field": "order_id", "role": "identifier", "source": "manual",
             "usage": {"uniqueKeyCandidate": True}},
            {"tableKey": "semantic_source", "field": "amount", "role": "dimension", "source": "manual"},
        ])
        with (
            patch.object(bi_metadata, "list_semantics", wraps=bi_metadata.list_semantics) as read_semantics,
            patch.object(import_dashboard_data, "list_semantics", read_semantics),
        ):
            recommendations = import_dashboard_data.build_post_import_recommendations(connection, "semantic_source")
        assert read_semantics.call_count == 1, "one import must share its saved semantic projection"
        assert recommendations["semanticFieldsUpdated"] == 0 and recommendations["semanticFields"] == 2
        assert recommendations["metricsUpdated"] == recommendations["metrics"] == 2
        assert [item["field"] for item in recommendations["indexRecommendations"]] == ["order_id"]


def exercise_first_import_batch_contract(engine: str, path: Path) -> dict[str, object]:
    descriptor = create_database(engine, path)
    runtime_root = path.parent
    batch_key = "batch-import-0123456789abcdef01234567"
    replacement_key = "batch-import-89abcdef0123456701234567"
    with workspace_database(descriptor, purpose="import", project_root=ROOT) as connection:
        connection.execute(
            'CREATE TABLE "应用导航" ('
            '"模块键" TEXT PRIMARY KEY, "模块名称" TEXT NOT NULL, '
            '"模块类型" TEXT NOT NULL, "数据表键" TEXT NOT NULL)'
        )
        ensure_import_runtime_tables(connection)
        reserved = reserve_first_import_batch(
            connection,
            user_workspace_key="test-user",
            workspace_key=f"test-{engine}",
            batch_key=batch_key,
            request_key="first-batch-reserve",
        )
        replayed = reserve_first_import_batch(
            connection,
            user_workspace_key="test-user",
            workspace_key=f"test-{engine}",
            batch_key=batch_key,
            request_key="first-batch-reserve",
        )
        assert reserved["batchKey"] == replayed["batchKey"] == batch_key
        for wrong_scope in (("other-user", f"test-{engine}"), ("test-user", "other-sandbox")):
            try:
                _set_first_import_batch_status(connection, *wrong_scope, batch_key, "canceled")
            except ImportRuntimeNotFound:
                pass
            else:
                raise AssertionError("a known batch key must still match both workspace keys on update")
        try:
            reserve_first_import_batch(
                connection,
                user_workspace_key="test-user",
                workspace_key=f"test-{engine}",
                batch_key=replacement_key,
                request_key="competing-first-batch",
            )
        except ImportRuntimeConflict:
            pass
        else:
            raise AssertionError("a competing first-import batch must not share one workspace")

        canceled = cancel_first_import_batch(
            connection,
            "test-user",
            f"test-{engine}",
            batch_key,
        )
        assert canceled["status"] == "canceled"
        reserved = reserve_first_import_batch(
            connection,
            user_workspace_key="test-user",
            workspace_key=f"test-{engine}",
            batch_key=replacement_key,
            request_key="replacement-first-batch",
        )
        assert reserved["status"] == "reserved"

        source = b"account,amount\nA,10\n"
        upload = persist_upload_stream(
            connection,
            runtime_root,
            "test-user",
            f"test-{engine}",
            "batch.csv",
            io.BytesIO(source),
            len(source),
            request_key="first-batch-upload",
            max_body_bytes=1024,
        )
        try:
            create_import_job(
                connection,
                upload_token=upload["uploadToken"],
                user_workspace_key="test-user",
                workspace_key=f"test-{engine}",
                execution="preview",
                action="create",
                request_key="ordinary-import-during-first-batch",
                project_root=runtime_root,
            )
        except ImportRuntimeConflict:
            pass
        else:
            raise AssertionError("ordinary imports must not bypass a reserved first-import batch")

        job, created = create_import_job(
            connection,
            upload_token=upload["uploadToken"],
            user_workspace_key="test-user",
            workspace_key=f"test-{engine}",
            execution="preview",
            action="create",
            batch_key=replacement_key,
            request_key="first-batch-create",
            project_root=runtime_root,
        )
        assert created and job["batchKey"] == replacement_key
        try:
            complete_first_import_batch(
                connection,
                "test-user",
                f"test-{engine}",
                replacement_key,
            )
        except ImportRuntimeConflict as error:
            assert error.details.get("code") == "IMPORT_FIRST_BATCH_STILL_RUNNING"
        else:
            raise AssertionError("an active batch job must prevent premature completion")

        connection.execute(
            'INSERT INTO "应用导航" ("模块键", "模块名称", "模块类型", "数据表键") '
            "VALUES ('module_batch', '批量数据', 'table', 'table_batch')"
        )
        update_import_job(
            connection,
            job["jobKey"],
            job["userWorkspaceKey"],
            job["workspaceKey"],
            status="succeeded",
            stage="succeeded",
            result={"importResult": {"tableKey": "table_batch", "tableName": "批量数据"}},
        )
        table = f'"{IMPORT_EXECUTION_JOB_TABLE}"'
        connection.execute(
            f'CREATE TEMP TABLE {table} AS SELECT * REPLACE ('
            '"用户工作区键" COLLATE NOCASE AS "用户工作区键", '
            '"沙盒工作区键" COLLATE NOCASE AS "沙盒工作区键", '
            f'"状态" COLLATE NOCASE AS "状态") FROM {table}'
        )
        connection.executemany(
            f'INSERT INTO {table} ("任务键", "用户工作区键", "沙盒工作区键", "首次批次键", "状态", "结果JSON") '
            'VALUES (?, ?, ?, ?, ?, ?)',
            [
                ("importjob_case_owner_batch", "TEST-USER", f"test-{engine}", replacement_key, "succeeded",
                 '{"importResult":{"tableKey":"another_table"}}'),
                ("importjob_case_sandbox_batch", "test-user", f"test-{engine}".upper(), replacement_key, "planning", "{}"),
            ],
        )
        own = dict(actor="local-owner", role="owner", source="frontend")
        pending = pending_first_import_batch(connection, "test-user", f"test-{engine}", **own)
        assert pending["succeededFiles"] == 1 and pending["activeJobs"] == 0
        assert pending_first_import_batch(connection, "another-user", f"test-{engine}", **own) is None
        assert pending_first_import_batch(connection, "test-user", "another-sandbox", **own) is None
        assert_first_import_batch_job_allowed(connection, {
            "userWorkspaceKey": "test-user",
            "workspaceKey": f"test-{engine}",
            "batchKey": replacement_key,
            "action": "append",
            "tableKey": "table_batch",
        })
        try:
            assert_first_import_batch_job_allowed(connection, {
                "userWorkspaceKey": "test-user",
                "workspaceKey": f"test-{engine}",
                "batchKey": replacement_key,
                "action": "append",
                "tableKey": "another_table",
            })
        except ImportRuntimeConflict:
            pass
        else:
            raise AssertionError("a batch append must target a table created by the same batch and exact workspace")

        connection.execute(
            f'UPDATE {table} SET "状态" = \'SUCCEEDED\' WHERE "任务键" = ?', (job["jobKey"],),
        )
        try:
            assert_first_import_batch_job_allowed(connection, {
                "userWorkspaceKey": "test-user",
                "workspaceKey": f"test-{engine}",
                "batchKey": replacement_key,
                "action": "append",
                "tableKey": "table_batch",
            })
        except ImportRuntimeConflict as error:
            assert error.details.get("code") == "IMPORT_FIRST_BATCH_WORKSPACE_CHANGED"
            assert error.details.get("unexpectedTableKeys") == ["table_batch"]
        else:
            raise AssertionError("a noncanonical status must not authorize a first-batch append")
        connection.execute(
            f'UPDATE {table} SET "状态" = \'succeeded\' WHERE "任务键" = ?', (job["jobKey"],),
        )
        completed = complete_first_import_batch(
            connection,
            "test-user",
            f"test-{engine}",
            replacement_key,
        )
        assert completed["status"] == "completed"
        assert pending_first_import_batch(connection, "test-user", f"test-{engine}", **own) is None
        assert complete_first_import_batch(connection, "test-user", f"test-{engine}", replacement_key) == completed
        assert cancel_first_import_batch(
            connection, "test-user", f"test-{engine}", replacement_key, expected_revision=pending["revision"],
        ) == completed
        assert_first_import_batch_job_allowed(connection, {
            "userWorkspaceKey": "test-user",
            "workspaceKey": f"test-{engine}",
            "batchKey": "",
            "action": "create",
            "tableKey": "",
        })
        try:
            assert_first_import_batch_job_allowed(connection, {
                "userWorkspaceKey": "test-user",
                "workspaceKey": f"test-{engine}",
                "batchKey": replacement_key,
                "action": "create",
                "tableKey": "",
            })
        except ImportRuntimeConflict:
            pass
        else:
            raise AssertionError("a completed batch key must not authorize later writes")
    return {"engine": engine, "status": "reserved-active-completed", "tableKey": "table_batch"}


def exercise_first_import_batch_scope(path: Path) -> None:
    descriptor = create_database("duckdb", path)
    scope = ("user-main", "main")
    user_alias = ("USER-MAIN", "main")
    sandbox_alias = ("user-main", "MAIN")
    table = f'"{IMPORT_FIRST_BATCH_TABLE}"'
    local_key = "batch-scope-local-000001"
    foreign_owner_key = "batch-scope-owner-000001"
    foreign_sandbox_key = "batch-scope-sandbox-000001"
    foreign_collision_key = "batch-scope-collision-000001"
    with workspace_database(descriptor, purpose="import", project_root=ROOT) as connection:
        connection.execute(
            'CREATE TABLE "应用导航" ("模块键" TEXT PRIMARY KEY, "模块名称" TEXT NOT NULL, '
            '"模块类型" TEXT NOT NULL, "数据表键" TEXT NOT NULL)'
        )
        connection.execute(
            f'CREATE TABLE {table} ("批次键" TEXT COLLATE NOCASE PRIMARY KEY, '
            '"用户工作区键" TEXT COLLATE NOCASE NOT NULL, "沙盒工作区键" TEXT COLLATE NOCASE NOT NULL, '
            '"请求幂等键" TEXT NOT NULL, "状态" TEXT NOT NULL, "操作者" TEXT NOT NULL, "角色" TEXT NOT NULL, '
            '"来源" TEXT NOT NULL, "创建时间" TEXT NOT NULL, "更新时间" TEXT NOT NULL, '
            'UNIQUE ("用户工作区键", "沙盒工作区键"))'
        )

        def seed(key, batch_scope, status="reserved"):
            connection.execute(
                f'INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (key, *batch_scope, "shared-request", status, "foreign-actor", "editor", "frontend", "2000", "2000"),
            )

        def snapshot():
            return {
                (row[1], row[2]): tuple(row) for row in connection.execute(f"SELECT * FROM {table}")
            }

        def reserve(key, request="shared-request"):
            return reserve_first_import_batch(
                connection, user_workspace_key=scope[0], workspace_key=scope[1],
                batch_key=key, request_key=request, actor="local-actor",
            )

        with connection:
            seed(foreign_owner_key, user_alias)
            seed(foreign_sandbox_key, sandbox_alias)
            seed(foreign_collision_key, ("other-user", "main"))
        original = snapshot()
        for key in (foreign_owner_key, foreign_sandbox_key):
            try:
                with connection:
                    cancel_first_import_batch(connection, *scope, key)
            except ImportRuntimeNotFound:
                pass
            else:
                raise AssertionError("cancel must reject a batch key from either foreign scope")
            try:
                with connection:
                    reserve(key)
            except ImportRuntimeConflict as error:
                assert not error.details and str(error) == "批量首次导入预留发生冲突，请重试"
            else:
                raise AssertionError("replay must not return either foreign receipt")
        assert snapshot() == original

        with connection:
            local = reserve(local_key)
            assert (local["userWorkspaceKey"], local["workspaceKey"], local["actor"]) == (*scope, "local-actor")
            assert reserve(local_key) == local
            for key, alias, status in ((local_key.upper(), user_alias, "reserved"), (local_key.capitalize(), sandbox_alias, "canceled")):
                connection.execute(
                    f'DELETE FROM {table} WHERE "用户工作区键" COLLATE "binary" = ? AND "沙盒工作区键" COLLATE "binary" = ?',
                    alias,
                )
                seed(key, alias, status)
        expected = snapshot()
        with connection:
            assert cancel_first_import_batch(connection, *scope, local_key, actor="local-actor")["status"] == "canceled"
        canceled = snapshot()
        assert canceled[scope][4] == "canceled"
        assert {key: row for key, row in canceled.items() if key != scope} == {
            key: row for key, row in expected.items() if key != scope
        }

        try:
            with connection:
                reserve(foreign_collision_key, "replacement-collision")
        except ImportRuntimeConflict as error:
            assert not error.details and str(error) == "批量首次导入预留发生冲突，请重试"
        else:
            raise AssertionError("a replacement must not reuse a foreign batch key")
        assert snapshot() == canceled

        with connection:
            replacement = reserve("batch-scope-replacement-000001", "new-request")
            assert replacement["status"] == "reserved"
            assert reserve(replacement["batchKey"], "new-request") == replacement
        after = snapshot()
        assert after[scope][0] == replacement["batchKey"]
        assert {key: row for key, row in after.items() if key != scope} == {
            key: row for key, row in canceled.items() if key != scope
        }


def exercise_engine(engine: str, path: Path) -> dict[str, object]:
    assert engine == "duckdb"
    descriptor = create_database(engine, path)
    with workspace_database(descriptor, purpose="query", project_root=ROOT) as connection:
        assert database_table_names(connection) == []
        connection.execute("ATTACH ':memory:' AS other")
        connection.execute('CREATE TABLE other."other_items" ("hidden" INTEGER)')
        connection.execute('CREATE INDEX "other_index" ON other."other_items" ("hidden")')
        assert database_table_names(connection) == []
        assert not database_table_exists(connection, "other_items")
        assert database_table_columns(connection, "other_items") == []
        assert not database_index_exists(connection, "other_index")
    with workspace_database(descriptor, purpose="query", project_root=ROOT) as connection:
        connection.execute("CREATE SEQUENCE item_id_sequence START 1")
        identity = "INTEGER PRIMARY KEY DEFAULT nextval('item_id_sequence')"
        connection.execute(f'CREATE TABLE "items" ("id" {identity}, "name" TEXT, "score" INTEGER)')
        connection.execute('CREATE UNIQUE INDEX "idx_items_name" ON "items" ("name")')

        first_id = execute_insert_returning_id(
            connection,
            'INSERT INTO "items" ("name", "score") VALUES (?, ?)',
            ("Alpha", 10),
        )
        assert int(first_id) == 1
        before_changes = connection.total_changes
        update_cursor = connection.execute('UPDATE "items" SET "score" = ? WHERE "id" = ?', (11, first_id))
        assert update_cursor.rowcount == 1
        assert connection.execute('UPDATE "items" SET "score" = ? WHERE "id" = ?', (0, -1)).rowcount == 0
        assert connection.total_changes - before_changes == 1

        insert_cursor = connection.executemany(
            'INSERT INTO "items" ("name", "score") VALUES (?, ?)',
            [("Beta", 20), ("Gamma", 30)],
        )
        assert insert_cursor.rowcount == 2
        assert connection.executemany(
            'INSERT INTO "items" ("name", "score") VALUES (?, ?)',
            [],
        ).rowcount == 0
        assert connection.total_changes - before_changes == 3

        row = connection.execute(
            'SELECT "id", "name", "score" FROM "items" WHERE "name" = ?',
            ("Alpha",),
        ).fetchone()
        assert row is not None
        assert row[0] == row["id"] == row["ID"] == first_id
        assert list(row) == [first_id, "Alpha", 11]
        assert row.keys() == ["id", "name", "score"]
        assert dict(row) == {"id": first_id, "name": "Alpha", "score": 11}

        bound_cursor = connection.cursor()
        bound_cursor.execute('SELECT "name" FROM "items" ORDER BY "id"')
        assert [item[0] for item in bound_cursor.fetchmany(2)] == ["Alpha", "Beta"]
        assert bound_cursor.fetchone()[0] == "Gamma"
        assert bound_cursor.fetchone() is None

        assert database_table_exists(connection, "items")
        assert "items" in database_table_names(connection)
        assert database_table_columns(connection, "items") == ["id", "name", "score"]
        connection.execute('CREATE TEMP TABLE "temporary_items" ("id" INTEGER)')
        connection.execute('CREATE TEMP TABLE "items" ("shadow" INTEGER)')
        assert database_table_columns(connection, "items") == ["id", "name", "score"]
        connection.execute('DROP TABLE temp."items"')
        connection.execute('CREATE VIEW "items_view" AS SELECT "name" FROM "items"')
        for non_table in ("missing_items", "temporary_items", "items_view"):
            assert not database_table_exists(connection, non_table)
            assert database_table_columns(connection, non_table) == []
        connection.execute('DROP VIEW "items_view"')
        indexes = list_database_indexes(connection, "items")
        named_index = next(item for item in indexes if item.name == "idx_items_name")
        assert named_index.unique and named_index.columns == ("name",)
        assert database_index_exists(connection, "idx_items_name", table_name="items")
        assert database_index_exists(connection, "idx_items_name")

        field_identity = engine_identity_column_sql(connection, "表格字段配置")
        connection.execute(
            f'''
            CREATE TABLE "表格字段配置" (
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
        created_at = "2026-08-13T00:00:00"
        replace_table_field_configs(connection, "items", [
            ("items", "name", "名称", "text", 1, 1, 1, 160, 10, created_at, created_at),
            ("items", "score", "分数", "number", 1, 1, 1, 120, 20, created_at, created_at),
            ("items", "source", "来源", "text", 1, 0, 0, 140, 30, created_at, created_at),
        ])
        replace_table_field_configs(connection, "items", [
            ("items", "name", "商品名称", "text", 1, 1, 1, 220, 10, created_at, "2026-08-13T00:01:00"),
            ("items", "score", "评分", "number", 0, 1, 1, 100, 20, created_at, "2026-08-13T00:01:00"),
        ])
        field_rows = connection.execute(
            'SELECT "字段名", "显示名", "宽度" FROM "表格字段配置" WHERE "数据表键" = ? ORDER BY "排序"',
            ("items",),
        ).fetchall()
        assert [(row[0], row[1], row[2]) for row in field_rows] == [
            ("name", "商品名称", 220),
            ("score", "评分", 100),
        ]

        add_database_column(connection, "items", "source", "TEXT NOT NULL DEFAULT 'manual'")
        assert database_table_columns(connection, "items") == ["id", "name", "score", "source"]
        assert connection.execute(
            'SELECT COUNT(*) FROM "items" WHERE "source" = ?',
            ("manual",),
        ).fetchone()[0] == 3
        connection.execute('INSERT INTO "items" ("name", "score") VALUES (?, ?)', ("Delta", 35))
        assert connection.execute(
            'SELECT "source" FROM "items" WHERE "name" = ?',
            ("Delta",),
        ).fetchone()[0] == "manual"
        connection.execute('INSERT INTO "items" ("name", "score") VALUES (?, ?)', ("Echo", 35))
        duplicate_report = build_table_duplicate_report(connection, "items", ["score"])
        assert duplicate_report["totalRows"] == 5
        assert duplicate_report["distinctKeyCount"] == 4
        assert duplicate_report["duplicateGroupCount"] == 1
        assert duplicate_report["duplicateRowCount"] == 2
        assert duplicate_report["excessDuplicateRows"] == 1
        assert duplicate_report["sampledGroups"] == [{"values": {"score": "35"}, "duplicateCount": 2}]
        exact_row_report = build_table_duplicate_report(connection, "items", ["name", "score", "source"])
        assert exact_row_report["duplicateGroupCount"] == 0
        for invalid_fields in ([], ["id"], ["missing"]):
            try:
                build_table_duplicate_report(connection, "items", invalid_fields)
            except ValueError:
                pass
            else:
                raise AssertionError(f"duplicate report accepted invalid fields: {invalid_fields}")

        try:
            with connection:
                connection.execute(
                    'INSERT INTO "items" ("name", "score") VALUES (?, ?)',
                    ("Rollback", 99),
                )
                raise RuntimeError("rollback sentinel")
        except RuntimeError:
            pass
        assert connection.execute('SELECT COUNT(*) FROM "items" WHERE "name" = ?', ("Rollback",)).fetchone()[0] == 0

        with connection:
            connection.execute(
                'INSERT INTO "items" ("name", "score") VALUES (?, ?)',
                ("Committed", 40),
            )
        assert connection.execute('SELECT COUNT(*) FROM "items" WHERE "name" = ?', ("Committed",)).fetchone()[0] == 1

        connection.interrupt()

        numeric_capability = relationship_field_calculation_capability(connection, "items", "score")
        text_capability = relationship_field_calculation_capability(connection, "items", "name")
        assert numeric_capability["numeric"] is True
        assert text_capability["numeric"] is False

        assert connection.execute(
            "SELECT COUNT(*) FROM duckdb_functions() "
            "WHERE function_name = 'datetime' AND function_type = 'macro'"
        ).fetchone()[0] == 0
        plain_insert = connection.execute(
            'INSERT INTO "items" ("name", "score") VALUES (?, ?)',
            ("NoImplicitId", 50),
        )
        try:
            _ = plain_insert.lastrowid
        except WorkspaceDatabaseContractError:
            pass
        else:
            raise AssertionError("DuckDB must reject implicit lastrowid")
        connection.rollback()
        returning_cursor = connection.execute(
            'INSERT INTO "items" ("name", "score") VALUES (?, ?) RETURNING "id"',
            ("ExplicitReturning", 60),
        )
        assert returning_cursor.lastrowid == returning_cursor.fetchone()[0]
        connection.rollback()
        for unsupported in (
            'SELECT last_insert_rowid()',
            'SAVEPOINT "nested"',
            'PRAGMA index_list("items")',
            'PRAGMA integrity_check',
        ):
            try:
                connection.execute(unsupported)
            except WorkspaceDatabaseUnsupported:
                pass
            else:
                raise AssertionError(f"DuckDB compatibility guard missed: {unsupported}")
        try:
            connection.executescript("SELECT 1; SELECT 2;")
        except WorkspaceDatabaseUnsupported:
            pass
        else:
            raise AssertionError("DuckDB executescript contract must be explicit")
        try:
            connection.set_progress_handler(lambda: 0, 100)
        except WorkspaceDatabaseUnsupported:
            pass
        else:
            raise AssertionError("DuckDB progress handler must be explicit")
        try:
            connection.create_function("abcd_test_udf", 1, lambda value: value)
        except WorkspaceDatabaseUnsupported:
            pass
        else:
            raise AssertionError("DuckDB sqlite3.create_function compatibility must fail closed")

        return {
            "engine": engine,
            "rows": int(connection.execute('SELECT COUNT(*) FROM "items"').fetchone()[0]),
            "totalChanges": connection.total_changes,
            "indexes": [item.name for item in indexes],
        }


def exercise_duckdb_close_handoff(root: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from unittest.mock import Mock, patch

    path = root / "closing.duckdb"
    source = create_database("duckdb", path)
    other = replace(create_database("duckdb", root / "independent.duckdb"), workspace_key="test-other")
    duckdb = load_duckdb(ROOT)
    native = duckdb.connect
    closing = threading.Event()
    release = threading.Event()
    attempted = threading.Event()
    overlap = threading.Event()

    def observe(database, **options):
        if database == str(path) and closing.is_set():
            overlap.set()
        db = native(database, **options)
        if database != str(path) or closing.is_set() or release.is_set():
            return db

        def slow_close():
            closing.set()
            try:
                assert release.wait(10)
            finally:
                db.close()
                closing.clear()

        first = Mock(wraps=db)
        first.close.side_effect = slow_close
        return first

    def read(descriptor):
        if descriptor == source and closing.is_set():
            attempted.set()
        with workspace_store(descriptor, project_root=ROOT).connect() as db:
            return db.execute("SELECT 1").fetchone()[0]

    with ThreadPoolExecutor(max_workers=3) as pool:
        # The lock covers native handle changes only, never the query lifetime.
        with workspace_store(source, project_root=ROOT).connect():
            assert pool.submit(read, source).result(5) == 1
        with patch.object(duckdb, "connect", new=observe):
            try:
                owner = pool.submit(read, source)
                assert closing.wait(5)
                pending = pool.submit(read, source)
                assert attempted.wait(5)
                assert pool.submit(read, other).result(5) == 1
                assert not overlap.wait(0.15), "same-file open raced the pending close"
            finally:
                release.set()
            assert owner.result(5) == pending.result(5) == 1
            assert not overlap.is_set()


def exercise_duckdb_reader_handoff(path: Path) -> None:
    from contextlib import closing
    from types import SimpleNamespace
    from unittest.mock import Mock, call, patch

    import storage_engine

    descriptor = create_database("duckdb", path)
    duckdb = load_duckdb(ROOT)
    store = workspace_store(descriptor, project_root=ROOT)
    snapshot = DuckDBSnapshotAdapter(project_root=ROOT)
    native_connect = duckdb.connect

    def attach_conflict(database_path: Path) -> str:
        return (
            'Binder Error: Unique file handle conflict: Cannot attach "workspace" - '
            f'the database file "{database_path}" is already attached by database "workspace"'
        )

    native_conflict = duckdb.BinderException(attach_conflict(path))
    conflicts = (
        (native_conflict, True),
        (duckdb.IOException(f'IO Error: Cannot open file "{path}"'), True),
        (duckdb.BinderException(attach_conflict(path.with_name("other.duckdb"))), False),
        (duckdb.BinderException("Binder Error: unrelated binder failure"), False),
        (duckdb.ConnectionException("Cannot open a connection with a different configuration"), False),
        (type("BinderException", (RuntimeError,), {})(attach_conflict(path)), False),
    )
    for open_scope, timeout, delay in (
        (lambda: store.connect(read_only=True), 0.5, 0.01),
        (lambda: closing(snapshot._connect_after_reader_handoff(path)), 30.0, 0.02),
    ):
        for error, retry in conflicts:
            clock = SimpleNamespace(monotonic=Mock(return_value=0.0), sleep=Mock())
            attempts = Mock(side_effect=[error, native_connect])

            def open_native(*args, **kwargs):
                return attempts()(*args, **kwargs)

            with (
                patch.object(duckdb, "connect", new=open_native),
                patch.object(storage_engine, "time", clock),
            ):
                try:
                    with open_scope() as connection:
                        assert connection.execute("SELECT 1").fetchone()[0] == 1
                except Exception as failure:
                    assert not retry and failure is error, failure
                else:
                    assert retry
            assert attempts.call_count == (2 if retry else 1)
            assert clock.sleep.call_args_list == ([call(delay)] if retry else [])

        clock = SimpleNamespace(monotonic=Mock(side_effect=(0.0, 0.0, timeout)), sleep=Mock())
        with (
            patch.object(duckdb, "connect", side_effect=native_conflict) as attempts,
            patch.object(storage_engine, "time", clock),
        ):
            try:
                with open_scope():
                    raise AssertionError("expired DuckDB reader handoff unexpectedly opened")
            except duckdb.BinderException as failure:
                assert failure is native_conflict
        assert attempts.call_count == 2
        clock.sleep.assert_called_once_with(delay)

    with patch.object(duckdb, "connect", side_effect=native_conflict) as attempts:
        try:
            snapshot.validate_database(path)
        except StorageEngineError as error:
            assert error.__cause__ is native_conflict
        else:
            raise AssertionError("snapshot validation unexpectedly retried a failed open")
    assert attempts.call_count == 1


def exercise_duckdb_commit_failure(path: Path) -> None:
    descriptor = create_database("duckdb", path)
    duckdb = load_duckdb(ROOT)
    with (
        workspace_database(descriptor, project_root=ROOT) as winner,
        workspace_database(descriptor, project_root=ROOT) as contender,
    ):
        winner.execute('CREATE TABLE "commit_probe" ("id" INTEGER PRIMARY KEY)')
        actions: list[int] = []
        for key, mode in enumerate(("method", "COMMIT", "END", "context"), start=1):
            winner.execute('INSERT INTO "commit_probe" VALUES (?)', (key,))
            try:
                if mode == "context":
                    with contender:
                        contender.execute('INSERT INTO "commit_probe" VALUES (?)', (key,))
                        contender.after_commit(lambda key=key: actions.append(-key))
                        winner.commit()
                else:
                    contender.execute('INSERT INTO "commit_probe" VALUES (?)', (key,))
                    contender.after_commit(lambda key=key: actions.append(-key))
                    winner.commit()
                    if mode == "method":
                        contender.commit()
                    else:
                        contender.execute(f"/* native transaction SQL */ {mode} TRANSACTION")
            except duckdb.TransactionException as error:
                assert "Failed to commit" in str(error) and "duplicate key" in str(error), error
            else:
                raise AssertionError(f"{mode} unexpectedly committed a duplicate key")
            assert not contender.in_transaction, mode
            contender.execute('INSERT INTO "commit_probe" VALUES (?)', (100 + key,))
            contender.after_commit(lambda key=key: actions.append(key))
            contender.commit()
            assert actions == list(range(1, key + 1))
            assert winner.execute(
                'SELECT COUNT(*) FROM "commit_probe" WHERE "id" IN (?, ?)', (key, 100 + key),
            ).fetchone()[0] == 2

        contender.execute("BEGIN TRANSACTION")
        contender.after_commit(lambda: actions.append(-100))
        try:
            contender.execute("COMMIT INVALID")
        except duckdb.ParserException:
            pass
        else:
            raise AssertionError("invalid SQL commit syntax unexpectedly succeeded")
        assert contender.in_transaction
        contender.execute("ROLLBACK")
        contender.execute("BEGIN TRANSACTION")
        contender.after_commit(lambda: actions.append(100))
        contender.execute("END TRANSACTION")
        assert actions == [1, 2, 3, 4, 100]


def exercise_duckdb_read_only_contract(path: Path) -> dict[str, object]:
    descriptor = WorkspaceStorageDescriptor("duckdb", path, "test-user", "test-duckdb")
    store = workspace_store(descriptor, project_root=ROOT)

    def reject_storage(action: Callable[[], object], label: str) -> None:
        try:
            action()
        except StorageReadOnlyViolation:
            return
        raise AssertionError(f"DuckDB raw read-only guard missed: {label}")

    def reject_contract(action: Callable[[], object], label: str) -> None:
        try:
            action()
        except (StorageReadOnlyViolation, WorkspaceDatabaseUnsupported):
            return
        raise AssertionError(f"DuckDB workspace read-only guard missed: {label}")

    with store.connect(read_only=True, purpose="query") as raw_connection:
        assert raw_connection.execute("SELECT COUNT(*) FROM items").fetchone()[0] >= 1
        assert raw_connection.execute("/* INSERT ignored */ WITH value AS (SELECT 1 AS id) SELECT id FROM value").fetchone()[0] == 1
        assert raw_connection.execute("SELECT 'nextval(' AS literal").fetchone()[0] == "nextval("
        assert raw_connection.execute("PRAGMA table_info('items')").fetchall()
        assert raw_connection.execute("EXPLAIN SELECT * FROM items").fetchall()
        reject_storage(lambda: raw_connection.execute("INSERT INTO items(name, score) VALUES ('raw-write', 1)"), "INSERT")
        reject_storage(lambda: raw_connection.executemany("DELETE FROM items WHERE id = ?", [(1,)]), "executemany DELETE")
        reject_storage(lambda: raw_connection.executemany("INSERT INTO items(name, score) VALUES (?, ?)", []), "empty executemany INSERT")
        reject_storage(lambda: raw_connection.execute("CREATE TABLE raw_write(id INTEGER)"), "DDL")
        reject_storage(lambda: raw_connection.execute("ATTACH ':memory:' AS other"), "ATTACH")
        reject_storage(lambda: raw_connection.execute("COPY items TO 'raw-write.csv'"), "COPY")
        reject_storage(lambda: raw_connection.execute("PRAGMA enable_profiling"), "write PRAGMA")
        reject_storage(lambda: raw_connection.execute("PRAGMA threads=1"), "setting PRAGMA")
        reject_storage(lambda: raw_connection.execute("SELECT nextval('item_id_sequence')"), "mutating SELECT")
        reject_storage(
            lambda: raw_connection.execute(
                "WITH value AS (SELECT nextval('item_id_sequence') AS id) SELECT id FROM value"
            ),
            "mutating CTE",
        )
        reject_storage(
            lambda: raw_connection.execute(
                "EXPLAIN ANALYZE INSERT INTO items(name, score) VALUES ('explained-write', 2)"
            ),
            "EXPLAIN ANALYZE DML",
        )
        reject_storage(lambda: raw_connection.execute("SELECT 1; DELETE FROM items"), "multiple statements")
        reject_storage(lambda: raw_connection.execute("VACUUM"), "unknown write-capable statement")
        reject_storage(raw_connection.commit, "commit")
        reject_storage(lambda: raw_connection.sql("INSERT INTO items VALUES (999, 'bypass', 1)"), "unlisted API")

    connection = connect_workspace_database(
        descriptor,
        read_only=True,
        purpose="query",
        project_root=ROOT,
    )
    try:
        assert connection.read_only is True
        assert connection.execute("-- INSERT ignored\nSELECT COUNT(*) FROM items").fetchone()[0] >= 1
        assert connection.execute("WITH value AS (SELECT 1 AS id) SELECT id FROM value").fetchone()[0] == 1
        assert connection.execute("EXPLAIN SELECT * FROM items").fetchall()
        assert connection.execute("PRAGMA table_info('items')").fetchall()
        reject_contract(lambda: connection.execute("UPDATE items SET score = 0"), "UPDATE")
        reject_contract(
            lambda: connection.executemany("INSERT INTO items(name, score) VALUES (?, ?)", [("wrapper-write", 1)]),
            "executemany INSERT",
        )
        reject_contract(
            lambda: connection.executemany("DELETE FROM items", []),
            "empty executemany DELETE",
        )
        reject_contract(lambda: connection.cursor().execute("DROP TABLE items"), "cursor DDL")
        reject_contract(lambda: connection.raw_connection.execute("DELETE FROM items"), "raw connection escape")
        reject_contract(connection.commit, "commit")
        with connection:
            assert connection.execute("SELECT 1").fetchone()[0] == 1
        assert connection.in_transaction is False
    finally:
        connection.close()

    with store.connect(read_only=True, purpose="query") as verification:
        assert verification.execute("SELECT COUNT(*) FROM items WHERE name IN ('raw-write', 'wrapper-write', 'explained-write')").fetchone()[0] == 0
        assert not verification.execute(
            "SELECT 1 FROM duckdb_tables() WHERE table_name = 'raw_write'"
        ).fetchall()
    return {"readQueries": 8, "blockedWrites": 20, "databaseUnchanged": True}


def exercise_duckdb_snapshot_connection_contract(path: Path, snapshot_path: Path) -> dict[str, object]:
    descriptor = WorkspaceStorageDescriptor("duckdb", path, "test-user", "test-duckdb")
    store = workspace_store(descriptor, project_root=ROOT)
    adapter = DuckDBSnapshotAdapter(project_root=ROOT)
    snapshot_results: list[dict[str, object]] = []
    snapshot_errors: list[BaseException] = []

    def create_snapshot() -> None:
        try:
            snapshot_results.append(adapter.create_consistent_copy(path, snapshot_path))
        except BaseException as error:
            snapshot_errors.append(error)

    with store.connect(read_only=True, purpose="query") as active_connection:
        before = int(active_connection.execute("SELECT COUNT(*) FROM items").fetchone()[0])
        worker = threading.Thread(target=create_snapshot, daemon=True)
        worker.start()
        time.sleep(0.1)
        assert worker.is_alive(), "snapshot should wait for the short-lived active reader on Windows"
        after = int(active_connection.execute("SELECT COUNT(*) FROM items").fetchone()[0])
    worker.join(timeout=10)
    assert not worker.is_alive() and not snapshot_errors and len(snapshot_results) == 1
    receipt = snapshot_results[0]
    assert before == after
    assert receipt["engine"] == "duckdb" and receipt["sha256"]
    with workspace_store(
        WorkspaceStorageDescriptor("duckdb", snapshot_path, "test-user", "snapshot"),
        project_root=ROOT,
    ).connect(read_only=True, purpose="query") as snapshot_connection:
        assert int(snapshot_connection.execute("SELECT COUNT(*) FROM items").fetchone()[0]) == before
    return {"activeRows": before, "snapshotSha256": receipt["sha256"]}


def exercise_duckdb_product_query_chain(root: Path) -> dict[str, object]:
    source = root / "product-source.sqlite"
    candidate = root / "product-candidate.duckdb"
    with sqlite3.connect(source) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute(
            '''
            CREATE TABLE "应用导航" (
                "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                "模块键" TEXT NOT NULL UNIQUE,
                "模块名称" TEXT NOT NULL,
                "模块类型" TEXT NOT NULL,
                "数据表键" TEXT NOT NULL,
                "排序" INTEGER NOT NULL DEFAULT 0,
                "创建来源" TEXT NOT NULL DEFAULT 'manual',
                "Agent可管理" INTEGER NOT NULL DEFAULT 0,
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL
            )
            '''
        )
        connection.executemany(
            '''
            INSERT INTO "应用导航"
            ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间")
            VALUES (?, ?, 'table', ?, ?, '2026-08-13T00:00:00', '2026-08-13T00:00:00')
            ''',
            [
                ("orders", "订单", "orders", 10),
                ("refunds", "退款", "refunds", 20),
            ],
        )
        connection.execute(
            'CREATE TABLE "orders" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "订单号" TEXT, "金额" REAL)'
        )
        connection.execute('CREATE UNIQUE INDEX "idx_orders_number" ON "orders" ("订单号")')
        connection.executemany(
            'INSERT INTO "orders" ("订单号", "金额") VALUES (?, ?)',
            [("o-1", 100.0), ("o-2", 200.0)],
        )
        connection.execute(
            'CREATE TABLE "refunds" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "订单号" TEXT, "退款额" REAL)'
        )
        connection.executemany(
            'INSERT INTO "refunds" ("订单号", "退款额") VALUES (?, ?)',
            [("o-1", 30.0), ("o-2", 50.0)],
        )
        connection.commit()

    migration = migrate_sqlite_database_to_duckdb(source, candidate, project_root=ROOT)
    descriptor = WorkspaceStorageDescriptor("duckdb", candidate, "test-user", "test-product")
    with workspace_database(descriptor, purpose="query", project_root=ROOT) as connection:
        exact_name_recommendations = recommend_relationships(connection, limit=40)
        assert any(
            recommendation["leftTableKey"] == "orders"
            and recommendation["rightTableKey"] == "refunds"
            and recommendation["fieldMappings"] == [{"leftField": "订单号", "rightField": "订单号"}]
            for recommendation in exact_name_recommendations
        ), "manual recommendations must include an exact shared business field even without saved semantics"
        ensure_relationship_table(connection)
        connection.execute(
            f'''
            INSERT INTO "{RELATION_TABLE}"
            ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON",
             "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
            VALUES ('orders-refunds', '订单-退款', 'orders', 'refunds',
                    '[{{"leftField":"订单号","rightField":"订单号"}}]',
                    '{{"validation":{{"status":"validated","validatedAt":"2026-08-13T00:00:01","metrics":{{"rowInflationRate":1,"refundReconciliation":[]}},"issues":[]}}}}',
                    'left', 1, 10,
                    '2026-08-13T00:00:00', '2026-08-13T00:00:00')
            '''
        )
        ensure_dashboard_tables(connection)
        connection.execute(
            f'''
            INSERT INTO "{DASHBOARD_CONFIG_TABLE}"
            ("配置键", "配置JSON", "创建时间", "更新时间")
            VALUES ('default', '{{"schemaVersion":1,"name":"回归看板","sort":10,"filters":[]}}',
                    '2026-08-13T00:00:00', '2026-08-13T00:00:00')
            ON CONFLICT("配置键") DO NOTHING
            '''
        )
        initial_payload = build_database_payload(connection)
        assert initial_payload["fieldProfiles"]["orders"] == []
        assert initial_payload["config"]["relationshipRecommendations"] == []
        assert initial_payload["summary"]["relationshipRecommendations"] == 0
        analyzed_profiles = load_or_refresh_field_profiles(
            connection,
            "orders",
            ["订单号"],
            2,
            force_refresh=True,
        )
        assert [profile["field"] for profile in analyzed_profiles] == ["订单号"]
        cached_payload = build_database_payload(connection)
        assert [profile["field"] for profile in cached_payload["fieldProfiles"]["orders"]] == ["订单号"]
        manual_recommendations = recommend_relationships(connection, limit=40)
        assert not any(
            recommendation["leftTableKey"] == "orders"
            and recommendation["rightTableKey"] == "refunds"
            and recommendation["fieldMappings"] == [{"leftField": "订单号", "rightField": "订单号"}]
            for recommendation in manual_recommendations
        ), "manual recommendations must exclude an already saved field mapping"
        connection.execute(
            f'''UPDATE "{RELATION_TABLE}" SET "左数据表键" = 'refunds', "右数据表键" = 'orders',
                "连接类型" = 'inner', "启用" = 0 WHERE "关系键" = 'orders-refunds' '''
        )
        assert not any(
            item["fieldMappings"] == [{"leftField": "订单号", "rightField": "订单号"}]
            for item in recommend_relationships(connection, limit=40)
        ), "reverse saved mappings must stay excluded even when disabled or using a different join type"
        connection.execute(
            f'''UPDATE "{RELATION_TABLE}" SET "左数据表键" = 'orders', "右数据表键" = 'refunds',
                "连接类型" = 'left', "启用" = 1 WHERE "关系键" = 'orders-refunds' '''
        )
        migrated_sequences = {
            str(row[0])
            for row in connection.execute(
                "SELECT sequence_name FROM duckdb_sequences() WHERE schema_name = current_schema()"
            ).fetchall()
        }
        ensure_relationship_table(connection)
        ensure_dashboard_tables(connection)
        reused_sequences = {
            str(row[0])
            for row in connection.execute(
                "SELECT sequence_name FROM duckdb_sequences() WHERE schema_name = current_schema()"
            ).fetchall()
        }
        assert reused_sequences == migrated_sequences
        connection.execute('ALTER TABLE "orders" ADD COLUMN "__ABCD_FILTERED_ROWS" TEXT')
        connection.execute(
            'UPDATE "orders" SET "__ABCD_FILTERED_ROWS" = "订单号"'
        )
        connection.commit()
        payload = build_database_payload(connection)
        detail = build_table_query(connection, "orders", {"mode": "detail", "limit": 10})
        filtered_collision_detail = build_table_query(
            connection,
            "orders",
            {
                "mode": "detail",
                "columns": ["订单号", "__ABCD_FILTERED_ROWS"],
                "filters": [{"field": "金额", "operator": "gt", "value": 0}],
                "limit": 1,
            },
        )
        aggregate_collision = build_table_query(
            connection,
            "orders",
            {
                "mode": "aggregate",
                "metricFormulaText": "SUM([金额])",
                "metricFormulaName": "__ABCD_FILTERED_ROWS",
                "limit": 10,
            },
        )
        multi_measure_collision = build_table_query(
            connection,
            "orders",
            {
                "mode": "aggregate",
                "measures": [
                    {"field": "金额", "aggregation": "sum", "alias": "__ABCD_FILTERED_ROWS"},
                    {"field": "", "aggregation": "count", "alias": "记录数"},
                ],
                "limit": 10,
            },
        )
        aggregate = build_table_query(
            connection,
            "orders",
            {
                "mode": "aggregate",
                "groupFields": [{"field": "订单号"}],
                "measure": "金额",
                "aggregation": "sum",
                "limit": 10,
            },
        )
        relationship = load_relationships(connection)[0]
        semantic_relation_plan = build_semantic_query_plan(
            "按订单金额分析退款额",
            [
                {"id": "orders:金额", "tableKey": "orders", "tableName": "订单", "field": "金额", "role": "measure"},
                {"id": "refunds:退款额", "tableKey": "refunds", "tableName": "退款", "field": "退款额", "role": "measure"},
            ],
            [],
            [relationship],
            [],
            selected_table_key="orders",
            explicit_bindings=[
                {"id": "orders:金额", "tableKey": "orders", "tableName": "订单", "field": "金额", "role": "measure"},
                {"id": "refunds:退款额", "tableKey": "refunds", "tableName": "退款", "field": "退款额", "role": "measure"},
            ],
        )
        assert semantic_relation_plan["status"] == "ready" and semantic_relation_plan["autoExecutable"] is True
        relation_result = build_relationship_query(
            connection,
            relationship["leftTableKey"],
            relationship["rightTableKey"],
            relationship["fieldMappings"],
            join_type=relationship["joinType"],
            relation_filters=relationship["relationFilters"],
            pre_aggregation=relationship["preAggregation"],
            limit=10,
        )
        numeric_relation_result = build_relationship_query(
            connection,
            relationship["leftTableKey"],
            relationship["rightTableKey"],
            relationship["fieldMappings"],
            group_fields=[{"side": "left", "field": "订单号"}],
            measure={"side": "right", "field": "退款额"},
            aggregation="sum",
            join_type=relationship["joinType"],
            relation_filters=relationship["relationFilters"],
            pre_aggregation=relationship["preAggregation"],
            limit=10,
        )
        assert payload["summary"]["tableCounts"] == {"orders": 2, "refunds": 2}
        assert detail["totalRows"] == detail["filteredRows"] == 2
        assert [row["__ABCD_FILTERED_ROWS"] for row in detail["rows"]] == ["o-1", "o-2"]
        assert filtered_collision_detail["filteredRows"] == 2
        assert filtered_collision_detail["rows"][0]["__ABCD_FILTERED_ROWS"] == "o-1"
        assert aggregate_collision["filteredRows"] == 2
        assert aggregate_collision["rows"][0]["__ABCD_FILTERED_ROWS"] == 300
        assert multi_measure_collision["filteredRows"] == 2
        assert multi_measure_collision["rows"][0]["__ABCD_FILTERED_ROWS"] == 300
        assert len(payload["config"]["dashboards"]) == 1
        assert len(payload["config"]["relationships"]) == 1
        assert payload["config"]["relationshipRecommendations"] == []
        assert [profile["field"] for profile in payload["fieldProfiles"]["orders"]] == ["订单号"]
        assert database_index_exists(connection, "idx_orders_number", table_name="orders")
        assert detail["totalRows"] == 2 and len(detail["rows"]) == 2
        assert [row["sum_金额"] for row in aggregate["rows"]] == [200.0, 100.0]
        assert relation_result["inputRows"] == 2 and len(relation_result["rows"]) == 1
        numeric_metric_name = numeric_relation_result["metricName"]
        assert [row[numeric_metric_name] for row in numeric_relation_result["rows"]] == [50.0, 30.0]
        connection.execute(
            'CREATE TABLE "quarter_boundaries" ("发生日期" TEXT, "金额" INTEGER)'
        )
        connection.executemany(
            'INSERT INTO "quarter_boundaries" ("发生日期", "金额") VALUES (?, ?)',
            [
                ("2026-03-31", 1),
                ("2026-06-30", 2),
                ("2026-09-30", 3),
                ("2026-12-31", 4),
            ],
        )
        quarter_boundaries = build_table_query(
            connection,
            "quarter_boundaries",
            {
                "mode": "aggregate",
                "groupFields": [{"field": "发生日期", "timeGrain": "quarter"}],
                "measure": "金额",
                "aggregation": "sum",
                "sort": [{"field": "发生日期_quarter", "direction": "asc"}],
                "limit": 10,
            },
        )
        assert [row["发生日期_quarter"] for row in quarter_boundaries["rows"]] == [
            "2026-Q1",
            "2026-Q2",
            "2026-Q3",
            "2026-Q4",
        ]
        connection.execute(
            '''
            CREATE TABLE "ordered_half_selectivity" AS
            SELECT i AS "id",
                   CASE WHEN i < 1000 THEN 'unique-' || CAST(i AS VARCHAR) ELSE 'shared' END AS "订单号"
            FROM range(2000) AS source(i)
            '''
        )
        half_selectivity = sample_distinct_ratio(
            connection,
            "ordered_half_selectivity",
            "订单号",
        )
        assert 0.4 <= half_selectivity <= 0.6, half_selectivity
        connection.execute(
            '''
            CREATE TABLE "ordered_low_selectivity" AS
            SELECT i AS "id",
                   CASE WHEN i < 1000 THEN 'unique-' || CAST(i AS VARCHAR) ELSE 'shared' END AS "订单号"
            FROM range(10000) AS source(i)
            '''
        )
        assert recommend_indexes(connection, "ordered_low_selectivity") == []
        connection.commit()

    assert not hasattr(dashboard_server_module.DashboardHandler, "load_initial_theme_payload")
    assert not hasattr(dashboard_server_module.DashboardHandler, "inject_initial_theme_html_attributes")
    return {
        "tables": migration["tableCount"],
        "rows": migration["rowCount"],
        "payloadTables": len(payload["tableColumns"]),
        "detailRows": len(detail["rows"]),
        "aggregateRows": len(aggregate["rows"]),
        "relationshipRows": len(relation_result["rows"]),
        "numericRelationshipRows": len(numeric_relation_result["rows"]),
        "genericIndexLoadsWorkspaceTheme": False,
        "indexes": ["idx_orders_number"],
        "identitySequencesReused": len(reused_sequences),
        "orderedHalfSelectivity": round(half_selectivity, 4),
    }


def exercise_system_status_aliases(path: Path) -> None:
    from unittest.mock import patch

    import import_dashboard_data as import_history
    import system_status_service
    from dashboard_schema import insert_dashboard_widget
    from lib.regression_fixtures import create_regression_database
    from talent_map_service import ensure_talent_map_table
    from workspace_schema import NAV_TABLE, TALENT_MAP_TABLE

    create_regression_database(path)
    descriptor = WorkspaceStorageDescriptor("duckdb", path, "test-user", "test-status")
    with workspace_database(descriptor, purpose="status-alias-regression", project_root=ROOT) as connection:
        connection.execute("CREATE TABLE status_source AS SELECT 1 AS id, 'Category' AS value")
        connection.executemany(
            f'''INSERT INTO "{NAV_TABLE}" ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间")
                VALUES (?, ?, 'table', ?, ?, '', '')''',
            [
                ("first", "First", "status_source", 10), ("absent-a", "Missing A", "absent", 20),
                ("second", "Second", "status_source", 30), ("absent-b", "Missing B", "absent", 40),
            ],
        )
        ensure_talent_map_table(connection)
        ensure_relationship_table(connection)
        mapping = [{"leftField": "value", "rightField": "达人ID"}]
        connection.executemany(f'''INSERT INTO "{RELATION_TABLE}"
            ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "连接类型", "创建时间", "更新时间")
            VALUES (?, ?, 'status_source', ?, ?, 'lookup', '', '')''', [
            ("valid", "Valid relationship", TALENT_MAP_TABLE, json.dumps(mapping)),
            ("invalid", "Invalid relationship", TALENT_MAP_TABLE,
             json.dumps([{"leftField": "absent", "rightField": "达人ID"}])),
        ])
        widget = {"dataMode": "relationship", "relationship": {
            "leftTableKey": "status_source", "rightTableKey": TALENT_MAP_TABLE,
            "fieldMappings": mapping, "joinType": "lookup",
        }}
        insert_dashboard_widget(connection, ("default", "status-widget", "Relationship widget", "table",
                                              "status_source", json.dumps(widget), 1, 10, "", ""))
        import_history.insert_import_job(connection, {
            "jobKey": "status-legacy-failure", "status": "failed", "importedRows": 2,
            "errorMessage": "legacy import fixture", "result": {"partialEmptyKeyRows": 1},
        })
        connection.commit()
        with (
            patch.object(connection, "execute", wraps=connection.execute) as executed,
            patch.object(import_history, "decode_json_object_or_empty", side_effect=AssertionError(
                "status must not read full import receipt details",
            )),
        ):
            report = system_status_service.build_system_status(
                connection, path, user_workspace_key="test-user", workspace_key="test-status", project_root=path.parent,
            )
        source_count_sql = 'SELECT COUNT(*) FROM "status_source"'
        source_counts = sum(call.args[0] == source_count_sql for call in executed.call_args_list)
        assert source_counts == 1, "status must reuse the count already read for index recommendations"
        source_columns = sum(call.args[1][0] == "status_source" for call in executed.call_args_list
                             if "information_schema.columns" in call.args[0] and len(call.args) > 1 and call.args[1])
        assert source_columns == 1, "saved and dashboard relationships must reuse the status source columns"
        assert report["imports"]["byStatus"] == {"failed": 1}
        assert report["imports"]["latest"]["jobKey"] == "status-legacy-failure"
        assert report["imports"]["latest"]["importedRows"] == 2
        assert report["imports"]["latest"]["errorMessage"] == "legacy import fixture"
        assert (report["summary"]["savedRelationships"], report["summary"]["relationshipWidgets"]) == (2, 1)
        assert [(item["moduleKey"], item["exists"], item["rows"], item["columns"]) for item in report["tables"]] == [
            ("first", True, 1, 1), ("absent-a", False, 0, 0),
            ("second", True, 1, 1), ("absent-b", False, 0, 0),
        ]
        assert (report["summary"]["totalRows"], report["summary"]["totalColumns"]) == (2, 2)
        assert report["health"]["errors"] == [
            "导航指向的物理表不存在：Missing A -> absent",
            "导航指向的物理表不存在：Missing B -> absent",
            "数据源关系合同无效：invalid -> 左侧关联字段不存在：absent",
            "数据源关系左字段不存在：invalid.absent",
        ]

        connection.execute("INSERT INTO status_source VALUES (2, 'Other category')")
        connection.commit()
        refreshed = system_status_service.build_system_status(
            connection, path, user_workspace_key="test-user", workspace_key="test-status", project_root=path.parent,
        )
        assert refreshed["summary"]["totalRows"] == 4


def exercise_index_recommendation_aliases(path: Path) -> None:
    from unittest.mock import patch

    import bi_metadata
    from workspace_schema import NAV_TABLE

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="index-alias-regression", project_root=ROOT) as connection:
        connection.execute("CREATE TABLE source AS SELECT i AS id, i::TEXT AS order_key FROM range(12000) AS source(i)")
        connection.execute(f'''CREATE TABLE "{NAV_TABLE}" AS SELECT * FROM (VALUES
            (1, 'alias-a', 'Alias A', 'table', 'source', 10),
            (2, 'alias-b', 'Alias B', 'table', 'source', 20),
            (3, 'other-kind', 'Other kind', 'dashboard', 'source', 30),
            (4, 'missing', 'Missing source', 'table', 'absent', 40),
            (5, 'case-mismatch', 'Case mismatch', 'table', 'Source', 50),
            (6, 'view', 'View source', 'table', 'view_source', 60)
        ) nav("id", "模块键", "模块名称", "模块类型", "数据表键", "排序")''')
        connection.execute("CREATE VIEW view_source AS SELECT * FROM source")
        with patch.object(connection, "execute", wraps=connection.execute) as reads:
            modules = bi_metadata.get_table_modules(connection)
        assert [module["moduleKey"] for module in modules] == ["alias-a", "alias-b"]
        catalog_reads = [call for call in reads.call_args_list if "information_schema.tables" in call.args[0]]
        assert len(catalog_reads) == 1, "registered table modules must read one physical table catalog"
        bi_metadata.upsert_semantics(connection, [{
            "tableKey": "source", "field": "order_key", "role": "identifier", "source": "manual",
            "usage": {"uniqueKeyCandidate": True, "joinable": True},
        }])
        with patch.object(connection, "execute", wraps=connection.execute) as execute:
            recommendations = recommend_indexes(connection)
        samples = [call.args[0] for call in execute.call_args_list if "USING SAMPLE RESERVOIR" in call.args[0]]
        assert len(samples) == 1 and samples[0].count("COUNT(DISTINCT") == 1
        assert len(recommendations) == 6 and recommendations == [recommendations[0]] * 6
        assert all(item is not recommendations[0] for item in recommendations[1:])
        recommendations[0]["reasons"].append("fixture mutation")
        assert all("fixture mutation" not in item["reasons"] for item in recommendations[1:])


def exercise_profile_batches(path: Path) -> None:
    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="profile-batches", project_root=ROOT) as connection:
        connection.execute("""CREATE TABLE "明细" AS
            SELECT i AS id, IF(i % 5 = 0, NULL, CAST(i AS VARCHAR)) AS "编号",
                   IF(i % 2 = 0, 'A', 'B') AS "状态", '   ' AS "空白", (-15)::BIGINT AS "负值"
            FROM range(400000) t(i)""")
        connection.commit()
        fields = ["编号", "状态", "空白", "负值"]
        args = (connection, "明细", fields, 400000)

        def cancel(index, field):
            if index == 2:
                raise InterruptedError(field)

        try:
            load_or_refresh_field_profiles(*args, force_refresh=True, before_field=cancel)
        except InterruptedError:
            pass
        else:
            raise AssertionError("profile cancellation was ignored")
        assert not load_cached_field_profiles(*args), "cancelled runs must not publish partial profiles"
        for _ in range(2):
            profiles = load_or_refresh_field_profiles(*args, force_refresh=True)
            ids, status, blanks, signed = profiles
            assert ids["truncated"] and ids["nonEmptyCount"] == 320000 and ids["emptyCount"] == 80000
            assert status["values"] == [{"value": "A", "count": 200000}, {"value": "B", "count": 200000}]
            assert not blanks["values"] and blanks["emptyCount"] == 400000
            assert signed["values"] == [{"value": "-15", "count": 400000}]
            assert load_cached_field_profiles(*args) == profiles


def exercise_metadata_query_caches(path: Path) -> dict[str, object]:
    from unittest.mock import patch
    import analysis_matching
    import bi_cli
    import config_validation
    import bi_metadata
    import dashboard_widget_catalog as usage
    import system_status_service
    from dashboard_schema import insert_dashboard_widget
    from analysis_planner import build_llm_ask_context
    from import_dashboard_data import configured_table_matches

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="metadata-cache-regression", project_root=ROOT) as connection:
        connection.execute('''CREATE TABLE "应用导航" (
            "id" INTEGER, "模块键" TEXT, "模块名称" TEXT, "模块类型" TEXT,
            "数据表键" TEXT, "排序" INTEGER)''')
        for index in range(6):
            table = f"table_{index}"
            connection.execute(f'CREATE TABLE "{table}" ("订单号" TEXT)')
            if index < 5:
                connection.execute(f'INSERT INTO "{table}" VALUES (\'A\'), (\'B\')')
            connection.execute('INSERT INTO "应用导航" VALUES (?, ?, ?, ?, ?, ?)',
                               (index, table, table, "table", table, index))
        with (
            patch.object(bi_metadata, "sample_field_values", wraps=bi_metadata.sample_field_values) as sample,
            patch.object(bi_metadata, "relationship_name_score", wraps=bi_metadata.relationship_name_score) as score,
        ):
            before = recommend_relationships(connection, limit=100)
            assert len(before) == 10, "only the five nonempty tables can share a key"
            assert all("table_5" not in (item["leftTableKey"], item["rightTableKey"]) for item in before)
            assert sample.call_count == 6, "six fields need six samples, including the empty field"
            assert len({tuple(call.args[1:]) for call in sample.call_args_list}) == 6
            assert score.call_count == 1, "identical field-name pairs need only one score per request"
            assert len({id(item["reasons"]) for item in before}) == len(before)
            assert all(len(item["reasons"]) == len(set(item["reasons"])) for item in before)
        connection.execute('INSERT INTO "table_5" VALUES (\'A\'), (\'B\')')
        with (
            patch.object(bi_metadata, "sample_field_values", wraps=bi_metadata.sample_field_values) as sample,
            patch.object(bi_metadata, "relationship_name_score", wraps=bi_metadata.relationship_name_score) as score,
        ):
            after = recommend_relationships(connection, limit=100)
            assert sample.call_count == 6, "samples must refresh on the next request"
            assert score.call_count == 1, "name scores must refresh on the next request"
            assert len(after) == 15 and all(item["overlapRatio"] == 1 for item in after)
            assert all(item["overlapRatio"] > 0 for item in before)
        for records in ("('A'), ('A')", "('C'), ('D')"):
            connection.execute('DELETE FROM "table_5"')
            connection.execute(f'INSERT INTO "table_5" VALUES {records}')
            assert len(recommend_relationships(connection, limit=100)) == 10, "skip constants and disjoint keys"

        # Restore the six matching tables for the independent navigation-alias check.
        connection.execute('DELETE FROM "table_5"')
        connection.execute('INSERT INTO "table_5" VALUES (\'A\'), (\'B\')')
        connection.execute('INSERT INTO "应用导航" VALUES (?, ?, ?, ?, ?, ?)',
                           (6, "table-zero-alias", "Last name for table zero", "table", "table_0", 6))
        with patch.object(bi_metadata, "relationship_candidate_fields",
                          wraps=bi_metadata.relationship_candidate_fields) as candidates:
            with_alias = recommend_relationships(connection, limit=100)
        pairs = {(item["leftTableKey"], item["rightTableKey"]) for item in with_alias}
        assert len(with_alias) == len(pairs) == 21
        assert {("table_0", "table_1"), ("table_1", "table_0"), ("table_0", "table_0")} <= pairs
        for item in with_alias:
            for side in ("left", "right"):
                if item[f"{side}TableKey"] == "table_0":
                    assert item[f"{side}TableName"] == "Last name for table zero"
        assert candidates.call_count == 6, "navigation aliases must share relationship candidate fields"

        with patch.object(analysis_matching, "table_count", wraps=analysis_matching.table_count) as counts:
            reference = analysis_matching.table_reference_context(connection, "Last name for table zero")
        assert sum(call.args[1] == "table_0" for call in counts.call_args_list) == 1
        assert [(item["name"], item["rows"]) for item in reference["tables"] if item["tableKey"] == "table_0"] == [
            ("table_0", 2), ("Last name for table zero", 2),
        ]
        assert reference["selectedTable"]["moduleKey"] == "table-zero-alias"
        with patch.object(analysis_matching, "infer_measure_columns", wraps=analysis_matching.infer_measure_columns) as measures:
            pool = analysis_matching.semantic_field_candidate_pool(connection)
        assert sum(call.args[1] == "table_0" for call in measures.call_args_list) == 1
        assert [item["tableName"] for item in pool if item["tableKey"] == "table_0"] == [
            "table_0", "Last name for table zero",
        ]

        connection.execute('DELETE FROM "应用导航" WHERE "模块键" = ?', ("table-zero-alias",))

        with patch.object(bi_metadata, "recommend_relationships", side_effect=AssertionError("recommendation must be manual")):
            context = build_llm_ask_context(connection, "查看表格", {}, {}, {}, [])
            assert context["relationshipRecommendations"] == []

        connection.execute('CREATE TABLE "表格字段配置" ("数据表键" TEXT, "字段名" TEXT)')
        connection.execute('CREATE TABLE "表格视图" ("视图键" TEXT, "数据表键" TEXT, "配置JSON" TEXT)')
        for index in range(80):
            connection.execute(f'ALTER TABLE "table_0" ADD COLUMN "field_{index}" TEXT')
        with patch.object(connection, "execute", wraps=connection.execute) as execute:
            matches = configured_table_matches(connection, ["订单号"])
        assert len(matches) == 5
        policy_inserts = [call for call in execute.call_args_list if 'INSERT INTO "数据表导入策略"' in call.args[0]]
        assert len(policy_inserts) == 1 + len(matches), "seed existing defaults with one write per policy initialization"
        bi_metadata.ensure_user_preferences_table(connection)
        bi_metadata.ensure_theme_palette_table(connection)
        bi_cli.ensure_config_schema(connection)
        with patch.object(config_validation, "table_columns", wraps=config_validation.table_columns) as columns:
            errors, _ = bi_cli.validate_config(connection)
            assert not errors, errors
            baseline_reads = sum(call.args[1] == "table_0" for call in columns.call_args_list)
        connection.executemany('INSERT INTO "表格字段配置" VALUES (?, ?)',
                               [("table_0", f"field_{index}") for index in range(80)])
        with patch.object(config_validation, "table_columns", wraps=config_validation.table_columns) as columns:
            errors, warnings = bi_cli.validate_config(connection)
            assert not errors, (errors, warnings)
            table_reads = sum(call.args[1] == "table_0" for call in columns.call_args_list)
            assert table_reads == baseline_reads == 1, "field checks and import policies must share their schema lookup"
        config = {
            "navigation": [{"type": "table", "tableKey": f"table_{i}"} for i in range(6)],
            "tableFields": [{"tableKey": "table_0", "name": f"field_{i}"} for i in range(80)],
            "tableViews": [{"viewKey": f"view-{i}", "tableKey": "table_0", "config": {"columns": ["field_0"]}} for i in range(10)],
        }
        with patch.object(system_status_service, "table_columns", wraps=system_status_service.table_columns) as columns, \
             patch.object(system_status_service, "queryable_analysis_field_names", wraps=system_status_service.queryable_analysis_field_names) as query_fields:
            errors, warnings = system_status_service.validate_system_config(connection, config)
            assert not errors, (errors, warnings)
            assert sum(call.args[1] == "table_0" for call in columns.call_args_list) == 1
            assert query_fields.call_count == 1, "views of one table must share their available field resolution"
        connection.executemany('INSERT INTO "表格视图" ("视图键", "数据表键", "配置JSON") VALUES (?, ?, ?)',
                               [(f"view-{i}", "table_0", json.dumps({"columns": ["field_0"]})) for i in range(10)])
        connection.executemany('''INSERT INTO "仪表盘模块"
            ("模块键", "标题", "图表类型", "数据源键", "配置JSON", "创建时间", "更新时间")
            VALUES (?, ?, 'table', 'table_0', ?, '', '')''',
            [(f"widget-{i}", f"widget-{i}", json.dumps({"dimension": "订单号", "aggregation": "count"})) for i in range(8)])
        with patch.object(config_validation, "queryable_analysis_field_names", wraps=config_validation.queryable_analysis_field_names) as query_fields:
            errors, warnings = bi_cli.validate_config(connection)
            assert not errors, (errors, warnings)
            assert query_fields.call_count == 1, "views and widgets must share the same table field resolution"
        connection.execute('ALTER TABLE "table_0" DROP COLUMN "field_0"')
        errors, _ = system_status_service.validate_system_config(connection, config)
        assert any("field_0" in error for error in errors), "schema changes must be visible on the next validation"
        connection.execute('INSERT INTO "表格字段配置" VALUES (?, ?)', ("table_0", "missing_field"))
        errors, _ = bi_cli.validate_config(connection)
        assert any("missing_field" in error for error in errors), "invalid fields must still fail validation"
        assert any("field_0" in error and "view-" in error for error in errors), "view caches must not survive a validation"

        for index in range(2):
            config = json.dumps({"metricFormulaText": "COUNT([订单号])", "nestedOptions": ["field_1", {"field_2": 1}]})
            insert_dashboard_widget(connection, ("default", f"usage-{index}", f"Usage {index}", "metric", "table_0", config, 1, index, "", ""))
        insert_dashboard_widget(connection, ("default", "usage-legacy", "Fallback", "metric", "",
            json.dumps({"tableKey": "table_0", "metricFormulaText": "INVALID([field_1])"}), 1, 2, "", ""))

        with patch.object(usage, "analysis_field_names", wraps=usage.analysis_field_names) as fields:
            assert usage.calculated_field_usage(connection, "table_0", "field_1") == ["组件：Usage 0", "组件：Usage 1", "组件：Fallback"]
        assert fields.call_count == 1, "a single report shares one analysis field catalog"

        with (patch.object(usage, "_load_widget_configs", wraps=usage._load_widget_configs) as widgets,
              patch.object(usage, "iter_matching_json_strings", wraps=usage.iter_matching_json_strings) as walk):
            references = usage.calculated_field_usage_by_name(connection, "table_0", ["field_1", "field_2", "订单号"])
        assert widgets.call_count == 1 and walk.call_count == 11, "scan the widget catalog and each JSON once"
        assert references["field_1"] == ["组件：Usage 0", "组件：Usage 1", "组件：Fallback"]
        assert references["field_2"] == [], "JSON object keys are not references"
        assert references["订单号"] == [*(f"组件：widget-{index}" for index in range(8)), "组件：Usage 0", "组件：Usage 1"]
        connection.commit()
    return {"recommendations": 15, "samplesPerRequest": 6, "configuredFields": 80, "schemaReads": 1,
            "views": 10, "widgets": 8, "queryFieldResolutions": 1}


def exercise_ai_metadata_validation_cache(path: Path) -> dict[str, object]:
    from unittest.mock import patch
    import bi_metadata as metadata
    import calculated_fields as calculated

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="ai-metadata-validation-regression", project_root=ROOT) as connection:
        connection.execute('''CREATE TABLE "应用导航" (
            "id" INTEGER, "模块键" TEXT, "模块名称" TEXT, "模块类型" TEXT,
            "数据表键" TEXT, "排序" INTEGER)''')
        connection.execute('CREATE TABLE source (amount DOUBLE, happened TEXT)')
        connection.execute('CREATE TABLE other_source (other_amount DOUBLE)')
        connection.executemany('INSERT INTO "应用导航" VALUES (?, ?, ?, ?, ?, ?)',
                               [(i, table, table, "table", table, i) for i, table in enumerate(["source", "other_source"])])
        metadata.ensure_ai_metadata_tables(connection)
        connection.execute('''INSERT INTO "计算字段"
            ("字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本", "创建时间", "更新时间")
            VALUES ('computed', 'source', 'computed', 'computed', 'expression', '[amount]*2', '', '')''')
        connection.executemany('''INSERT INTO "字段语义配置"
            ("数据表键", "字段名", "字段角色", "创建时间", "更新时间") VALUES (?, ?, ?, '', '')''',
            [("source", "amount", "measure"), ("source", "happened", "time")])
        connection.executemany('''INSERT INTO "指标定义"
            ("指标键", "指标名称", "数据表键", "指标类型", "指标字段", "聚合方式", "时间字段", "公式文本", "创建时间", "更新时间")
            VALUES (?, ?, 'source', ?, 'amount', 'sum', 'happened', 'SUM([computed])', '', '')''',
            [(f"metric-{i}", f"metric-{i}", "formula" if i % 2 else "basic") for i in range(10)])
        with patch.object(metadata, "table_columns", wraps=metadata.table_columns) as columns, \
             patch.object(calculated, "table_columns", wraps=calculated.table_columns) as formula_columns, \
             patch.object(metadata, "analysis_field_names", wraps=metadata.analysis_field_names) as fields:
            assert connection.in_transaction
            assert metadata.validate_ai_metadata(connection) == ([], [])
            source_reads = sum(
                call.args[1] == "source" for call in (*columns.call_args_list, *formula_columns.call_args_list)
            )
            assert source_reads == 1, "formula, semantic and metric validation must share one column snapshot"
            assert fields.call_count == 1, "metrics share their field resolution within one validation"
        with patch.object(metadata, "analysis_field_names", wraps=metadata.analysis_field_names) as fields:
            preview = metadata.prune_stale_ai_metadata(connection, apply=False)
            assert preview["deletedMetrics"] == preview["deletedSemanticFields"] == 0
            assert fields.call_count == 1

        connection.execute('UPDATE "计算字段" SET "启用" = 0')
        errors, warnings = metadata.validate_ai_metadata(connection)
        metric_errors = [error for error in errors if "指标公式无效" in error]
        assert not warnings and len(metric_errors) == 5 and all("computed" in error for error in metric_errors), errors
        preview = metadata.prune_stale_ai_metadata(connection, apply=False)
        assert preview["metricReasons"] == {"invalid_formula": 5}, "disabled calculations must be seen on the next request"
        connection.execute('UPDATE "计算字段" SET "启用" = 1')
        assert metadata.validate_ai_metadata(connection) == ([], [])

        connection.execute('ALTER TABLE source DROP COLUMN happened')
        errors, _ = metadata.validate_ai_metadata(connection)
        assert len(errors) == 11 and sum("指标时间字段不存在" in error for error in errors) == 10
        connection.execute('ALTER TABLE source ADD COLUMN happened TEXT')
        connection.executemany('''INSERT INTO "字段语义配置"
            ("数据表键", "字段名", "字段角色", "创建时间", "更新时间") VALUES (?, 'amount', 'measure', '', '')''',
            [("other_source",), ("missing",)])
        connection.execute('''INSERT INTO "指标定义"
            ("指标键", "指标名称", "数据表键", "指标字段", "聚合方式", "创建时间", "更新时间")
            VALUES ('wrong-table', 'wrong-table', 'other_source', 'amount', 'sum', '', ''),
                   ('missing-table', 'missing-table', 'missing', 'amount', 'sum', '', '')''')
        connection.execute('UPDATE "指标定义" SET "启用" = 0 WHERE "指标键" = ?', ["missing-table"])
        errors, warnings = metadata.validate_ai_metadata(connection)
        assert errors == ["字段语义引用不存在字段：other_source.amount", "指标字段不存在：wrong-table -> other_source.amount"]
        assert warnings == ["字段语义引用未导航的数据表：missing"]
        preview = metadata.prune_stale_ai_metadata(connection, apply=False)
        assert preview["semanticReasons"] == {"missing_field": 1, "not_in_navigation": 1}
        assert preview["metricReasons"] == {"missing_metric_field": 1, "not_in_navigation": 1}
        assert connection.execute('SELECT COUNT(*) FROM "指标定义"').fetchone()[0] == 12, "preview must preserve metadata"
        applied = metadata.prune_stale_ai_metadata(connection, apply=True)
        assert applied == {**preview, "applied": True}
        assert connection.execute('SELECT COUNT(*) FROM "指标定义"').fetchone()[0] == 10
        assert connection.execute('SELECT COUNT(*) FROM "字段语义配置"').fetchone()[0] == 2
        assert metadata.validate_ai_metadata(connection) == ([], [])

        definitions = [
            {"metricKey": "metric-batch", "name": "first", "field": "amount", "aggregation": "sum"},
            {"metricKey": "metric-batch", "name": "last", "field": "computed", "aggregation": "sum"},
        ]
        with (
            patch.object(metadata, "ensure_ai_metadata_tables", wraps=metadata.ensure_ai_metadata_tables) as schema,
            patch.object(metadata, "analysis_field_names", wraps=metadata.analysis_field_names) as fields,
        ):
            assert metadata.save_inferred_metric_definitions(connection, "missing", []) == []
            assert schema.call_count == fields.call_count == 0
            saved = metadata.save_inferred_metric_definitions(connection, "source", definitions)
            assert [(item["name"], item["field"]) for item in saved] == [("first", "amount"), ("last", "computed")]
            assert schema.call_count == fields.call_count == 1, "one write batch must share its field catalog"
        assert metadata.read_metric(connection, "metric-batch")["name"] == "last"
        connection.execute('UPDATE "计算字段" SET "启用" = 0')
        connection.commit()
        try:
            with connection:
                metadata.save_inferred_metric_definitions(connection, "source", definitions)
        except ValueError as error:
            assert str(error) == "指标字段不存在：source.computed"
        else:
            raise AssertionError("each metric batch must validate against current fields")
        assert metadata.read_metric(connection, "metric-batch")["name"] == "last", "caller rollback restores the first update"
    return {"metrics": 10, "schemaReadsPerTable": 1, "fieldResolutionsPerTable": 1,
            "schemaAndCalculationRefresh": True, "prunePreviewAndApply": True}


def exercise_field_checks(path: Path) -> dict[str, object]:
    from unittest.mock import patch
    from field_checks import field_check_stats

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="selected-field-regression", project_root=ROOT) as db:
        db.execute('CREATE TABLE sample ("原始字段" TEXT, "其他字段" TEXT)')

        def inspect(values, *checks):
            db.execute("DELETE FROM sample")
            if values:
                db.executemany("INSERT INTO sample VALUES (?, 'never read')", [(value,) for value in values])
            with patch.object(db, "execute", wraps=db.execute) as query:
                result = field_check_stats(db, "sample", "原始字段", list(checks))
            assert query.call_count == 1
            sql = query.call_args.args[0].lower()
            assert "其他字段" not in sql
            if checks == ("blank",):
                assert all(phrase not in sql for phrase in ("distinct", "order by", "group by", "median(", "try_cast", "limit "))
            if "median" not in checks:
                assert "median(" not in sql
            return result

        assert inspect([None, "", "\t", "\r\n", "\u3000 ", "\u00a0", " 3 "], "blank") == {"rows": 7, "blank": 6}
        assert inspect(["0001", "1", " 1 ", "", None], "blank", "duplicates") == {"rows": 5, "blank": 2, "duplicates": 1}
        assert inspect(["A", "B", " B ", " "], "top") == {"rows": 4, "nonEmpty": 3,
            "top": [{"value": "B", "count": 2}, {"value": "A", "count": 1}]}
        assert inspect([], "top", "blank", "distinct") == {"rows": 0, "nonEmpty": 0, "blank": 0, "distinct": 0, "top": []}
        assert inspect([None, " "], "top", "duplicates") == {"rows": 2, "nonEmpty": 0, "duplicates": 0, "top": []}
        values = [" - ", "", " ", "0", "￥1,000", "20%", "n/a", "1,2"]
        assert inspect(values, "zeroDash", "blank") == {"rows": 8, "blank": 2, "dash": 1, "zero": 1}
        assert inspect(values, "zeroDash", "numberFormat", "median") == {
            "rows": 8, "dash": 1, "zero": 1, "numbers": 3, "invalidNumbers": 2, "median": .2}
        zeros = ["0000,000", "0000", "0,000", "¥00,000.00", "-.0%", "0,0", "-"]
        assert inspect(zeros, "zeroDash") == {"rows": 7, "zero": 4, "dash": 1}
        assert inspect(zeros, "zeroDash", "numberFormat") == {
            "rows": 7, "zero": 4, "dash": 1, "numbers": 4, "invalidNumbers": 2}
        assert inspect(["2024/2/29", "2025-02-29", "2026-04-30 18:20", "-", ""], "dateFormat", "dateRange") == {
            "rows": 5, "dash": 1, "dates": 2, "invalidDates": 1, "earliest": "2024-02-29 00:00:00", "latest": "2026-04-30 18:20:00"}
        assert inspect(["", "　测 试 ", "😄"], "spaces", "length") == {"rows": 3, "spaces": 1, "shortest": 1, "longest": 3}
        assert inspect(["-1", "0", ".5", "1", "10", "100", "1000", "10000"], "distribution") == {"rows": 8, "distribution": [1] * 8}
        assert field_check_stats(db, "sample", "计算列", ["range"], value_expression='cast("原始字段" as double) * 2') == {
            "rows": 8, "minimum": -2, "maximum": 20000}
        for invalid in ([], [None], ["Unknown"], ["top", "median"]):
            try:
                field_check_stats(db, "sample", "原始字段", invalid)
                raise AssertionError("invalid checks accepted")
            except ValueError:
                pass
        assert not database_table_exists(db, "字段画像缓存")
    return {"oneStatement": True, "noProfileWrite": True}


def exercise_typed_field_analysis(path: Path) -> dict[str, object]:
    from unittest.mock import patch
    import field_profiles

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="typed-profile-regression", project_root=ROOT) as connection:
        connection.execute('CREATE TABLE typed ("订单号" TEXT, amount TEXT, status TEXT, happened TEXT, note TEXT, blank TEXT)')
        connection.executemany('INSERT INTO typed VALUES (?, ?, ?, ?, ?, ?)', [
            (f"{i % 19:04}", str([0, -5, 10, 20][i % 4]), str(i % 2),
             ["2026-01-01", "2026-02-01", "bad-date", None][i % 4],
             ["长文本内容", "  首尾空白  ", "分行\n记录", "短"][i % 4], None)
            for i in range(20)
        ])
        connection.execute('CREATE TABLE "字段语义配置" ("数据表键" TEXT, "字段名" TEXT, "字段角色" TEXT)')
        connection.executemany('INSERT INTO "字段语义配置" VALUES (?, ?, ?)',
                               [("typed", field, role) for field, role in [("amount", "measure"), ("status", "status"), ("happened", "time"), ("note", "text")]])
        profiles = field_profiles.load_or_refresh_field_profiles(connection, "typed",
                    ["订单号", "amount", "status", "happened", "note", "blank"], 20, force_refresh=True)
        analysis = {item["field"]: item["analysis"] for item in profiles}
        stats = lambda field: {item["label"]: item["value"] for item in analysis[field]["stats"]}
        details = lambda field: {item["label"]: item["value"] for item in analysis[field]["details"]["items"]}
        assert analysis["订单号"]["kind"] == "identifier"
        assert stats("订单号")["唯一值"] == "19" and stats("订单号")["额外重复行"] == "1"
        assert analysis["订单号"]["distribution"]["items"] == [{"label": "0000", "count": 2}]
        assert "均值" not in stats("订单号")
        assert stats("amount")["均值"] == "6.25" and stats("amount")["中位数"] == "5"
        assert details("amount")["最小值"] == "-5" and details("amount")["最大值"] == "20"
        assert sum(item["count"] for item in analysis["amount"]["distribution"]["items"]) == 20
        assert analysis["status"]["kind"] == "category" and stats("status")["首位类别占比"] == "50.00%"
        assert "均值" not in stats("status")
        assert analysis["happened"]["kind"] == "time" and details("happened")["无法解析"] == "5"
        assert stats("happened")["日期解析成功率"] == "66.67%"
        assert len(analysis["happened"]["distribution"]["items"]) == 2
        assert analysis["note"]["kind"] == "text" and details("note")["首尾含空白"] == "5"
        assert details("note")["包含换行"] == "5"
        assert not analysis["blank"]["distribution"]["items"] and "全为空" in analysis["blank"]["advice"][0]
        with patch.object(field_profiles, "compute_field_profile", side_effect=AssertionError("cached reads must not calculate")):
            cached = field_profiles.load_cached_field_profiles(connection, "typed", list(analysis), 20)
            assert cached == profiles
        from field_profile_analysis import analyze_profile, date_value
        assert date_value("2026-02-30") is None and date_value("12345") is None
        for declared, expected in [("date", "time"), ("boolean", "category"), ("text", "text")]:
            assert analyze_profile(profiles[-1], [], 0, declared_type=declared)["kind"] == expected
        for values in [["nan", "inf", "bad", "￥1,234.50"], ["-1.7e308", "1.7e308"], ["0", "5e-324"]]:
            result = analyze_profile(profiles[1], values, len(values), role="measure")
            json.dumps(result, allow_nan=False)
            assert result["kind"] == "number"
        assert analyze_profile(profiles[0], ["1", "2"], 2, role="identifier", declared_type="number")["kind"] == "identifier"
        connection.execute('CREATE TABLE bounded AS SELECT i AS amount FROM range(600) t(i)')
        bounded = field_profiles.load_or_refresh_field_profiles(connection, "bounded", ["amount"], 600)[0]["analysis"]
        bounded_stats = {item["label"]: item for item in bounded["stats"]}
        assert bounded_stats["唯一值"]["value"] == "600"
        assert bounded_stats["均值"]["value"] == "249.5" and "500" in bounded_stats["均值"]["hint"]
        assert sum(item["count"] for item in bounded["distribution"]["items"]) == 500
    return {"kinds": 5, "cachedReadRecomputations": 0, "emptyAndInvalidValues": "passed"}


def exercise_field_profile_cache_scope(path: Path) -> dict[str, object]:
    from unittest.mock import patch
    import field_profiles as profiles

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="profile-cache-scope", project_root=ROOT) as connection:
        assert profiles.load_cached_field_profiles(connection, "source", ["a"], 2) == []
        assert not database_table_exists(connection, profiles.FIELD_PROFILE_CACHE_TABLE)
        connection.execute('CREATE TABLE source (a TEXT, b TEXT, "quote\'field" TEXT)')
        connection.execute("INSERT INTO source VALUES ('1', 'first', 'yes'), ('2', 'second', 'no')")
        connection.execute('CREATE TABLE empty_source (a TEXT)')
        initial = profiles.load_or_refresh_field_profiles(connection, "source", ["a", "b", "quote'field"], 2)
        with patch.object(profiles, "compute_field_profile", side_effect=AssertionError("cached reads must not scan")), \
             patch.object(profiles, "json_loads_dict", wraps=profiles.json_loads_dict) as decoding:
            assert profiles.load_cached_field_profiles(connection, "source", ["b", "b"], 2) == [initial[1], initial[1]]
            assert decoding.call_count == 1, "only requested fields should be decoded"
            decoding.reset_mock()
            assert profiles.load_or_refresh_field_profiles(connection, "source", ["a"], 2) == [initial[0]]
            assert decoding.call_count == 1
            assert profiles.load_cached_field_profiles(connection, "source", ["a"], 3) == []
            assert profiles.load_cached_field_profiles(connection, "other", ["a"], 2) == []
            assert profiles.load_cached_field_profiles(connection, "source", [], 2) == []
            assert profiles.load_cached_field_profiles(connection, "source", ["quote'field"], 2) == [initial[2]]
        for invalid in ("not json", "[]", "{}", "null"):
            connection.execute('UPDATE "字段画像缓存" SET "画像JSON" = ? WHERE "字段名" = ?', [invalid, "b"])
            assert profiles.load_cached_field_profiles(connection, "source", ["b"], 2) == []
        connection.execute("UPDATE source SET a = '7'")
        with patch.object(profiles, "json_loads_dict", side_effect=AssertionError("forced refresh must skip old JSON")):
            refreshed = profiles.load_or_refresh_field_profiles(connection, "source", ["a"], 2, force_refresh=True)
        assert refreshed[0]["values"] == [{"value": "7", "count": 2}]
        empty = profiles.load_or_refresh_field_profiles(connection, "empty_source", ["a"], 0)
        with patch.object(profiles, "compute_field_profile", side_effect=AssertionError("empty profiles remain reusable")):
            assert profiles.load_or_refresh_field_profiles(connection, "empty_source", ["a"], 0) == empty
            assert profiles.load_cached_field_profiles(connection, "empty_source", ["a"], 0) == empty

        # Only requested calculated fields may trigger source-fingerprint scans.
        with patch.object(profiles, "_calculated_field_source_fingerprint", wraps=profiles._calculated_field_source_fingerprint) as fingerprint:
            calculated = profiles.load_or_refresh_field_profiles(connection, "source", ["computed"], 2,
                field_expressions={"computed": 'CAST(a AS DOUBLE) * 2', "unused": 'unknown_column'},
                field_value_types={"computed": "number"})
            assert fingerprint.call_count == 1 and calculated[0]["values"] == [{"value": "14.0", "count": 2}]
        connection.execute('CREATE TABLE "字段语义配置" ("数据表键" TEXT, "字段名" TEXT, "字段角色" TEXT)')
        connection.execute('CREATE TABLE "表格字段配置" ("数据表键" TEXT, "字段名" TEXT, "字段类型" TEXT)')
        connection.execute('''INSERT INTO "字段语义配置" VALUES ('source', 'a', 'status'), ('source', 'a', 'measure'), ('other', 'a', 'time')''')
        connection.execute('''INSERT INTO "表格字段配置" VALUES ('source', 'a', 'text'), ('other', 'a', 'date')''')
        typed = profiles.load_or_refresh_field_profiles(connection, "source", ["a"], 2, force_refresh=True)
        assert typed[0]["analysis"]["kind"] == "category", "first matching semantic role remains authoritative"
        assert profiles.invalidate_field_profiles(connection, "empty_source") >= 0
        assert profiles.load_cached_field_profiles(connection, "empty_source", ["a"], 0) == []
        assert profiles.load_cached_field_profiles(connection, "source", ["a"], 2) == typed
        restored_empty = profiles.load_or_refresh_field_profiles(connection, "empty_source", ["a"], 0)
        requested = {"source": ["a", "computed", "a", "b"], "empty_source": ["a"], "missing": ["a"]}
        counts = {"source": 2, "empty_source": 0, "missing": 100}
        with patch.object(profiles, "compute_field_profile", side_effect=AssertionError("batch reads must remain passive")), \
             patch.object(profiles, "_calculated_field_source_fingerprint", side_effect=AssertionError("batch reads must not evaluate formulas")), \
             patch.object(profiles, "_cached_profile_map", wraps=profiles._cached_profile_map) as reads, \
             patch.object(profiles, "json_loads_dict", wraps=profiles.json_loads_dict) as decoding:
            batch = profiles.load_cached_field_profiles_for_tables(connection, requested, counts)
            assert batch == {"source": [typed[0], calculated[0], typed[0]], "empty_source": restored_empty, "missing": []}
            assert reads.call_count == 1 and decoding.call_count == 4, "same-named fields remain table-scoped; repeated fields decode once"
        assert profiles.load_cached_field_profiles_for_tables(connection, {}, {}) == {}
        assert profiles.load_cached_field_profiles(connection, "source", None, 2) == []
        connection.execute('UPDATE "字段画像缓存" SET "行数" = 1 WHERE "字段名" = ?', ["a"])
        assert profiles.load_cached_field_profiles_for_tables(connection, {"source": ["a"]}, {"source": 2}) == {"source": []}
    return {"requestedCacheDecodes": 1, "forcedCacheDecodes": 0, "emptyProfilesReusable": True, "multiTableCacheReads": 1}


def exercise_payload_metadata_reads(path: Path) -> dict[str, object]:
    from unittest.mock import patch
    import bi_metadata
    import calculated_fields
    import export_dashboard_data as export
    import field_profiles
    from scripts.lib.regression_fixtures import ensure_fixture_catalog_tables
    from workspace_schema import NAV_TABLE

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="payload-metadata-regression", project_root=ROOT) as connection:
        connection.execute('CREATE TABLE source (id INTEGER, amount INTEGER)')
        connection.execute('INSERT INTO source VALUES (1, 10), (2, 20)')
        connection.execute('CREATE TABLE empty_source (amount INTEGER)')
        calculated_fields.ensure_calculated_field_table(connection)
        connection.executemany('''INSERT INTO "计算字段"
            ("字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本", "启用", "创建时间", "更新时间")
            VALUES (?, ?, ?, ?, 'expression', '[amount]*2', ?, '', '')''',
            [(name, table, name, name, enabled) for table, name, enabled in [
                ("source", "enabled", 1), ("source", "disabled", 0), ("source", "invalid_flag", 2),
                ("empty_source", "empty_calc", 1), ("not_navigated", "hidden_calc", 1)]])
        config = {"navigation": [{"type": "table", "tableKey": key} for key in
                                 ["source", "empty_source", "source", "missing"]]
                                + [{"type": "dashboard", "tableKey": "ignored"}, {"type": "table", "tableKey": ""}]}
        with (
            patch.object(export, "load_app_config", return_value=config),
            patch.object(export, "enabled_calculated_field_names_by_table", wraps=export.enabled_calculated_field_names_by_table) as fields,
            patch.object(calculated_fields, "normalize_calculated_field_row", side_effect=AssertionError("only calculated field names are needed")),
            patch.object(export, "_select_rows", wraps=export._select_rows) as samples,
            patch.object(export, "table_columns", wraps=export.table_columns) as columns,
        ):
            payload = export.build_payload(connection)
            assert fields.call_count == 1, "all source tables share one calculated field names read"
            assert samples.call_count == 3, "duplicate navigation entries must not reload a source"
            assert columns.call_count == 3, "sample reads must reuse each source's already resolved columns"
            assert payload["config"] is config and len(config["navigation"]) == 6
            assert list(payload["tableData"]) == ["source", "empty_source", "missing"]
            assert payload["summary"]["tableCounts"] == {"source": 2, "empty_source": 0, "missing": 0}
            assert payload["tableColumns"]["source"] == ["amount"]
            assert payload["tableData"]["source"] == [{"id": 1, "amount": 10}, {"id": 2, "amount": 20}]
            assert payload["calculatedFields"] == {"source": ["enabled"], "empty_source": ["empty_calc"], "missing": []}
            assert all(not value for value in payload["fieldProfiles"].values())
            source_profiles = field_profiles.load_or_refresh_field_profiles(connection, "source", ["amount"], 2)
            empty_profiles = field_profiles.load_or_refresh_field_profiles(connection, "empty_source", ["amount"], 0)
            with patch.object(field_profiles, "compute_field_profile", side_effect=AssertionError("payload reads must not analyze")):
                refreshed_payload = export.build_payload(connection)
            assert refreshed_payload["fieldProfiles"] == {"source": source_profiles, "empty_source": empty_profiles, "missing": []}
            connection.execute('UPDATE "计算字段" SET "启用" = 0 WHERE "字段名" = ?', ["enabled"])
            assert export.build_payload(connection)["calculatedFields"]["source"] == []
        with patch.object(export, "load_app_config", return_value={"navigation": []}), \
             patch.object(export, "enabled_calculated_field_names_by_table", side_effect=AssertionError("empty navigation needs no extra metadata read")):
            assert export.build_payload(connection)["calculatedFields"] == {}
        ensure_fixture_catalog_tables(connection)
        connection.executemany(f'''INSERT INTO "{NAV_TABLE}"
            ("模块键", "模块名称", "模块类型", "数据表键", "创建时间", "更新时间")
            VALUES (?, ?, 'table', ?, '', '')''', [
            ("source-first", "Source", "source"),
            ("source-alias", "Other name for source", "source"),
            ("missing", "Missing source", "missing"),
        ])
        with (
            patch.object(bi_metadata, "LLM_PROJECT_ROOT", path.parent),
            patch.object(bi_metadata, "table_columns", wraps=bi_metadata.table_columns) as index_columns,
            patch.object(bi_metadata, "table_count", wraps=bi_metadata.table_count) as index_counts,
            patch.object(export, "table_columns", wraps=export.table_columns) as payload_columns,
            patch.object(export, "table_count", wraps=export.table_count) as payload_counts,
        ):
            loaded = export.build_payload(connection)
        assert [call.args[1] for call in index_columns.call_args_list].count("source") == 1
        assert [call.args[1] for call in index_counts.call_args_list].count("source") == 1
        assert [call.args[1] for call in payload_columns.call_args_list] == ["missing"]
        assert [call.args[1] for call in payload_counts.call_args_list] == ["missing"]
        assert loaded["summary"]["tableCounts"] == {"source": 2, "missing": 0}
        assert loaded["fieldProfiles"] == {"source": source_profiles, "missing": []}

        amount_config = ("source", "amount", "Amount", "number", 1, 1, 1, 160, 10, "", "")
        bi_metadata.upsert_table_field_configs(connection, [amount_config])
        before_change = field_profiles.load_or_refresh_field_profiles(connection, "source", ["amount"], 2)
        renamed = (*amount_config[:2], "Amount renamed", *amount_config[3:])
        bi_metadata.upsert_table_field_configs(connection, [renamed])
        assert field_profiles.load_cached_field_profiles(connection, "source", ["amount"], 2) == before_change
        changed_type = (*renamed[:3], "date", *renamed[4:])
        bi_metadata.replace_table_field_configs(connection, "source", [changed_type])
        assert field_profiles.load_cached_field_profiles(connection, "source", ["amount"], 2) == []
        assert field_profiles.load_cached_field_profiles(connection, "empty_source", ["amount"], 0) == empty_profiles
        reanalyzed = field_profiles.load_or_refresh_field_profiles(connection, "source", ["amount"], 2)
        assert reanalyzed[0]["analysis"]["kind"] == "time"
        bi_metadata.upsert_semantics(connection, [{"tableKey": "source", "field": "amount", "role": "status"}])
        assert field_profiles.load_cached_field_profiles(connection, "source", ["amount"], 2) == []
    return {"uniqueSources": 3, "calculatedMetadataReads": 1, "duplicateSourceReads": 0}


def exercise_saved_table_view_profiles(path: Path) -> None:
    from argparse import Namespace
    from contextlib import nullcontext
    from unittest.mock import patch

    import bi_cli
    from bi_cli import load_table_views
    from export_dashboard_data import load_app_config
    from workspace_schema import TABLE_VIEW_TABLE

    descriptor = create_database("duckdb", path)
    with workspace_database(descriptor, purpose="table-view-read-profiles", project_root=ROOT) as connection:
        assert load_table_views(connection) == []
        connection.execute(f'''
            CREATE TABLE "{TABLE_VIEW_TABLE}" (
                "id" INTEGER PRIMARY KEY, "视图键" TEXT, "模块键" TEXT, "视图名称" TEXT, "标签名" TEXT,
                "数据表键" TEXT, "配置JSON" TEXT, "排序" INTEGER
            )
        ''')
        connection.executemany(f'INSERT INTO "{TABLE_VIEW_TABLE}" VALUES (?, ?, ?, ?, ?, ?, ?, ?)', [
            (1, "late-a", "module-a", "后置", "", "source-a", "[]", 20),
            (2, "early-z", "module-z", "先读", "", "source-z", "null", 10),
            (3, "invalid-a", "module-a", "坏配置", "", "source-a", "{", 10),
            (4, "valid-a", "module-a", "保留字段", "合成标签", "source-a", '{"columns":["值"]}', 10),
        ])
        assert [view["viewKey"] for view in load_table_views(connection)] == ["early-z", "invalid-a", "valid-a", "late-a"]
        provenance = {"schemaVersion": 1, "packKey": "synthetic-pack", "state": "active", "appliedAt": "2026-01-01"}
        connection.execute(f'''
            UPDATE "{TABLE_VIEW_TABLE}"
            SET "创建来源" = 'agent', "Agent可管理" = 1, "领域增强来源JSON" = ?
            WHERE "视图键" = 'valid-a'
        ''', [json.dumps(provenance)])
        cli_views = load_table_views(connection, "source-a")
        with patch.object(connection, "execute", wraps=connection.execute) as catalog_reads:
            payload_views = load_app_config(connection)["tableViews"]
        view_column_reads = [
            call.args[0] for call in catalog_reads.call_args_list
            if "information_schema.columns" in call.args[0]
            and len(call.args) > 1 and call.args[1][0] == TABLE_VIEW_TABLE
        ]
        assert len(view_column_reads) == 1, "payload should prepare view asset provenance with one column read"
        preference_reads = [
            call.args[0] for call in catalog_reads.call_args_list
            if call.args[0].startswith('SELECT "偏好JSON" FROM "用户偏好"')
        ]
        assert len(preference_reads) == 1, "payload should use the normalized preference row it prepared"
        assert [view["viewKey"] for view in cli_views] == ["invalid-a", "valid-a", "late-a"]
        assert [view["viewKey"] for view in payload_views] == ["invalid-a", "valid-a", "late-a", "early-z"]
        assert [view["config"] for view in payload_views] == [{}, {"columns": ["值"]}, {}, {}]
        assert cli_views[1]["createdBy"] == "agent" and cli_views[1]["agentManaged"] is True
        assert cli_views[1]["domainEnhancementSource"] == {}
        assert payload_views[1]["domainEnhancementSource"] == provenance
        assert cli_views == [{**view, "domainEnhancementSource": {}} for view in payload_views[:3]]

        with (
            patch.object(bi_cli, "open_connection", return_value=nullcontext(connection)),
            patch.object(bi_cli, "load_navigation", wraps=bi_cli.load_navigation) as load_navigation,
            patch.object(bi_cli, "print_payload") as print_payload,
        ):
            bi_cli.command_list_views(Namespace(db=path, table="", json=True))
        load_navigation.assert_called_once_with(connection)
        assert [item["tableName"] for item in print_payload.call_args.args[0]] == [
            "source-z", "source-a", "source-a", "source-a",
        ]


def main() -> None:
    root = ROOT / "tmp" / f"regression-workspace-database-{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=False)
    try:
        sqlite_runtime = exercise_sqlite_runtime_rejection(root / "legacy-workspace.sqlite")
        results = [exercise_engine("duckdb", root / "workspace.duckdb")]
        exercise_table_column_projection(root / "column-projection.duckdb")
        exercise_duckdb_commit_failure(root / "commit-failure.duckdb")
        exercise_duckdb_reader_handoff(root / "reader-handoff.duckdb")
        exercise_duckdb_close_handoff(root)
        first_import_batches = [
            exercise_first_import_batch_contract("duckdb", root / "first-batch.duckdb"),
        ]
        exercise_first_import_batch_scope(root / "first-batch-scope.duckdb")
        # The staged upload adds a long trusted path suffix on Windows.
        fixture_root = root.parent
        assert fixture_root.resolve(strict=True) == fixture_root
        with tempfile.TemporaryDirectory(prefix="ip-", dir=fixture_root) as temporary:
            exercise_import_postprocess_rollback(Path(temporary))
        exercise_import_recommendation_semantics(root / "import-semantics.duckdb")
        read_only_contract = exercise_duckdb_read_only_contract(root / "workspace.duckdb")
        snapshot_connection_contract = exercise_duckdb_snapshot_connection_contract(
            root / "workspace.duckdb",
            root / "workspace-snapshot.duckdb",
        )
        product_query_chain = exercise_duckdb_product_query_chain(root)
        exercise_profile_batches(root / "profile-batches.duckdb")
        metadata_query_caches = exercise_metadata_query_caches(root / "metadata-caches.duckdb")
        ai_metadata_validation_cache = exercise_ai_metadata_validation_cache(root / "ai-metadata-validation.duckdb")
        field_checks = exercise_field_checks(root / "selected-fields.duckdb")
        typed_field_analysis = exercise_typed_field_analysis(root / "typed-profiles.duckdb")
        field_profile_cache_scope = exercise_field_profile_cache_scope(root / "profile-cache-scope.duckdb")
        payload_metadata_reads = exercise_payload_metadata_reads(root / "payload-metadata.duckdb")
        exercise_system_status_aliases(root / "system-status-aliases.duckdb")
        exercise_index_recommendation_aliases(root / "index-recommendation-aliases.duckdb")
        exercise_saved_table_view_profiles(root / "table-view-profiles.duckdb")
        duckdb_descriptor = WorkspaceStorageDescriptor("duckdb", root / "workspace.duckdb")
        read_only = connect_workspace_database(
            duckdb_descriptor,
            read_only=True,
            purpose="query",
            project_root=ROOT,
        )
        try:
            assert read_only.execute(
                "SELECT COUNT(*) FROM duckdb_functions() "
                "WHERE function_name = 'datetime' AND function_type = 'macro'"
            ).fetchone()[0] == 0
        finally:
            read_only.close()
        auto_closing = connect_workspace_database(
            duckdb_descriptor,
            read_only=True,
            purpose="query",
            project_root=ROOT,
            close_on_context_exit=True,
        )
        with auto_closing:
            assert auto_closing.execute("SELECT 1").fetchone()[0] == 1
        try:
            auto_closing.execute("SELECT 1")
        except WorkspaceDatabaseContractError:
            pass
        else:
            raise AssertionError("close_on_context_exit must close at the outermost context boundary")
        print(json.dumps({
            "ok": True,
            "sqliteRuntime": sqlite_runtime,
            "engines": results,
            "firstImportBatches": first_import_batches,
            "duckdbReadOnly": read_only_contract,
            "duckdbSnapshotConnection": snapshot_connection_contract,
            "productQueryChain": product_query_chain,
            "metadataQueryCaches": metadata_query_caches,
            "aiMetadataValidationCache": ai_metadata_validation_cache,
            "fieldChecks": field_checks,
            "typedFieldAnalysis": typed_field_analysis,
            "fieldProfileCacheScope": field_profile_cache_scope,
            "payloadMetadataReads": payload_metadata_reads,
        }, ensure_ascii=False))
    finally:
        resolved_root = root.resolve()
        if ROOT.resolve() not in resolved_root.parents or resolved_root.parent != (ROOT / "tmp").resolve():
            raise RuntimeError(f"拒绝清理预期目录之外的回归产物：{resolved_root}")
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()

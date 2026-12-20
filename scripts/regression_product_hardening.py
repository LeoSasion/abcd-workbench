import argparse
import ast
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing, redirect_stdout
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bi_cli
from asset_provenance import ensure_domain_enhancement_source_column
import calculated_fields
import product_hardening
from calculated_fields import CALCULATED_FIELD_TABLE
from import_dashboard_data import IMPORT_JOB_TABLE, execute_staged_import, stage_uploaded_table
from product_hardening import (
    AUDIT_EVENT_TABLE,
    SYSTEM_EVENT_TABLE,
    AuditRequestConflict,
    AuditEventSpec,
    ensure_product_hardening_tables,
    dashboard_diff_summary,
    dashboard_restore_preview,
    dashboard_snapshot,
    list_audit_events,
    list_control_plane_audit_events,
    list_dashboard_versions,
    list_relationship_validation_history,
    record_audit_event,
    record_dashboard_version,
    record_relationship_validation,
    record_system_event,
    restore_dashboard_version,
    run_audited_mutation,
    run_control_plane_audited_mutation,
    system_event_summary,
)
from deterministic_json import compact_sorted_json
from query_observability import query_diagnostic_summary
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor, workspace_store
from workspace_bootstrap import create_empty_workspace_database
from workspace_database import (
    WorkspaceDatabaseConnection,
    WorkspaceDatabaseCursor,
    database_table_columns,
    list_database_indexes,
    workspace_database,
)
from scripts.lib.regression_fixtures import create_module_table_from_upload, create_regression_database
from workspace_schema import NAV_TABLE

project_root = Path(__file__).resolve().parents[1]
temporary_root = project_root / "tmp"
temporary_root.mkdir(parents=True, exist_ok=True)
duckdb = load_duckdb(project_root)


def seed_legacy_audit_table(
    connection: sqlite3.Connection | WorkspaceDatabaseConnection,
    identity_sql: str,
) -> None:
    connection.execute(
        f'CREATE TABLE "{AUDIT_EVENT_TABLE}" ('
        f'"id" {identity_sql}, '
        '"用户工作区键" VARCHAR NOT NULL, '
        '"沙盒工作区键" VARCHAR NOT NULL, '
        '"操作者" VARCHAR NOT NULL, '
        '"角色" VARCHAR NOT NULL, '
        '"来源" VARCHAR NOT NULL, '
        '"对象类型" VARCHAR NOT NULL, '
        '"对象键" VARCHAR NOT NULL, '
        '"动作" VARCHAR NOT NULL, '
        '"状态" VARCHAR NOT NULL, '
        '"详情JSON" VARCHAR NOT NULL DEFAULT \'{}\', '
        '"创建时间" VARCHAR NOT NULL)'
    )
    connection.execute(
        f'INSERT INTO "{AUDIT_EVENT_TABLE}" '
        '("id", "用户工作区键", "沙盒工作区键", "操作者", "角色", "来源", '
        '"对象类型", "对象键", "动作", "状态", "详情JSON", "创建时间") '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            1,
            "legacy-user",
            "legacy-workspace",
            "owner",
            "owner",
            "legacy",
            "dashboard",
            "d1",
            "save",
            "success",
            "{}",
            "2026-01-01T00:00:00",
        ),
    )


def check_version_recovery(path: Path) -> None:
    descriptor = WorkspaceStorageDescriptor("duckdb", path, "u-recovery", "sandbox-recovery")
    create_empty_workspace_database(descriptor)
    with workspace_database(descriptor, purpose="dashboard-recovery", project_root=project_root) as db:
        source_a = compact_sorted_json({"schemaVersion": 1, "packKey": "pack-one", "state": "active"})
        source_b = compact_sorted_json({"schemaVersion": 1, "packKey": "pack-two", "state": "modified"})
        state = compact_sorted_json({"name": "核对", "filters": [{"sourceWidgetId": "w", "targetWidgetIds": ["w"]}]})
        config = compact_sorted_json({"layout": {"i": "w", "x": 4}, "relationship": {"relationKey": "r"}})
        insert_dashboard = (
            'INSERT INTO "仪表盘配置" ("配置键","配置JSON","领域增强来源JSON","创建时间","更新时间") '
            'VALUES (?, ?, ?, ?, ?)'
        )
        born = "2000-01-01T00:00:00"
        db.execute(insert_dashboard, ("d", state, source_a, born, born))
        db.execute(
            'INSERT INTO "仪表盘模块" ("仪表盘键","模块键","标题","图表类型","数据源键","配置JSON",'
            '"启用","排序","领域增强来源JSON","创建时间","更新时间") VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            ("d", "w", "旧卡", "metric", "orders", config, 1, 30, source_b, born, born),
        )

        def sources():
            return (
                db.execute('SELECT "领域增强来源JSON" FROM "仪表盘配置" WHERE "配置键" = ?', ("d",)).fetchone()[0],
                *db.execute('SELECT "领域增强来源JSON", "创建时间" FROM "仪表盘模块" WHERE "模块键" = ?', ("w",)).fetchone(),
            )

        def must_reject(version_id):
            before = dashboard_snapshot(db, "d"), list_dashboard_versions(db, "d")
            for action in (dashboard_restore_preview, restore_dashboard_version):
                try:
                    action(db, "d", version_id)
                except ValueError:
                    pass
                else:
                    raise AssertionError("无效看板版本不得预览或恢复")
            assert (dashboard_snapshot(db, "d"), list_dashboard_versions(db, "d")) == before

        original = dashboard_snapshot(db, "d")
        first = record_dashboard_version(db, "d")
        first_id = list_dashboard_versions(db, "d")[0]["id"]
        assert "领域增强来源JSON" not in compact_sorted_json(original)
        assert first["signature"] == hashlib.sha256(compact_sorted_json(original).encode("utf-8")).hexdigest()
        preview = dashboard_restore_preview(db, "d", first_id)
        assert preview["hasRecoveryMetadata"] and not preview["changed"] and not preview["layoutChanged"]
        assert preview["currentSignature"] != first["signature"]
        assert preview["currentName"] == preview["targetName"] == "核对"
        assert not preview["sourceChanged"] and not preview["settingsChanged"]
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', (compact_sorted_json({**json.loads(state), "name": "改名后"}),))
        renamed = dashboard_restore_preview(db, "d", first_id)
        assert (renamed["currentName"], renamed["targetName"]) == ("改名后", "核对")
        assert not renamed["settingsChanged"] and not renamed["sourceChanged"] and not renamed["changed"]
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', (compact_sorted_json({**json.loads(state), "sort": 20}),))
        assert dashboard_restore_preview(db, "d", first_id)["settingsChanged"]
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', (state,))
        db.execute('UPDATE "仪表盘配置" SET "领域增强来源JSON" = ?', (source_b,))
        dashboard_only = dashboard_restore_preview(db, "d", first_id)
        assert dashboard_only["currentSignature"] != preview["currentSignature"]
        assert dashboard_only["sourceChanged"] and not dashboard_only["settingsChanged"] and not dashboard_only["changed"]
        db.execute('UPDATE "仪表盘模块" SET "领域增强来源JSON" = ?', (source_a,))
        both = dashboard_restore_preview(db, "d", first_id)
        assert both["currentSignature"] != dashboard_only["currentSignature"]
        assert both["changed"] == ["旧卡"] and not both["layoutChanged"]
        db.commit()
        stale_spec = AuditEventSpec(
            user_workspace_key=descriptor.user_workspace_key, workspace_key=descriptor.workspace_key,
            actor="owner", role="owner", source="frontend", object_type="dashboard", object_key="d",
            action="restore-version", request_key="outdated", details={"versionId": first_id},
        )
        try:
            run_audited_mutation(db, stale_spec, lambda target: restore_dashboard_version(
                target, "d", first_id, expected_current_signature=dashboard_only["currentSignature"],
            ))
        except ValueError as error:
            assert "看板已更新" in str(error)
        else:
            raise AssertionError("预览后仅来源变化也必须重新查看")
        assert not db.in_transaction
        assert sources() == (source_b, source_a, born)
        assert db.execute('SELECT COUNT(*) FROM "操作审计" WHERE "请求幂等键" = ?', ("outdated",)).fetchone()[0] == 0
        assert len(list_dashboard_versions(db, "d")) == 1
        second = record_dashboard_version(db, "d")
        assert second["created"] and second["signature"] == first["signature"]
        assert not record_dashboard_version(db, "d")["created"]
        second_id = list_dashboard_versions(db, "d")[0]["id"]
        # Their signed dashboard content is identical, but the sources differ.
        first_plan = dashboard_restore_preview(db, "d", first_id)
        second_plan = dashboard_restore_preview(db, "d", second_id)
        assert first_plan["currentSignature"] != second_plan["currentSignature"]
        assert not first_plan["matchesCurrent"] and second_plan["matchesCurrent"]
        try:
            restore_dashboard_version(db, "d", first_id, expected_current_signature=second_plan["currentSignature"])
        except ValueError as error:
            assert "预览" in str(error)
        else:
            raise AssertionError("同配置、不同来源的两个版本不能共用预览确认")
        assert sources() == (source_b, source_a, born) and len(list_dashboard_versions(db, "d")) == 2
        db.execute('DELETE FROM "仪表盘模块" WHERE "模块键" = ?', ("w",))
        must_reject(second_id + 1)  # A pre-restore snapshot must not manufacture a requested version.
        missing = dashboard_restore_preview(db, "d", first_id)
        assert missing["added"] == ["旧卡"] and missing["removed"] == [] and not missing["changed"]
        restore_dashboard_version(db, "d", first_id, expected_current_signature=missing["currentSignature"])
        assert dashboard_snapshot(db, "d") == original and sources() == (source_a, source_b, born)
        restore_dashboard_version(db, "d", second_id)
        assert dashboard_snapshot(db, "d") == original and sources() == (source_b, source_a, born)
        damaged, preceding = list_dashboard_versions(db, "d", limit=2)
        damaged_id = damaged["id"]
        db.execute('UPDATE "仪表盘版本" SET "恢复元数据JSON" = ? WHERE "id" = ?', ("{}", damaged_id))
        must_reject(damaged_id)
        assert record_dashboard_version(db, "d")["created"]
        assert list_dashboard_versions(db, "d", limit=2)[1] == preceding  # Filter before applying the limit.
        db.execute('UPDATE "仪表盘版本" SET "配置快照JSON" = ? WHERE "id" = ?', ("{}", first_id))
        must_reject(first_id)

        # Recreate a populated version table from before the nullable column existed.
        db.commit()
        db.execute("DROP INDEX idx_dashboard_version_key_time")
        db.execute('ALTER TABLE "仪表盘版本" DROP COLUMN "恢复元数据JSON"')
        db.execute('CREATE INDEX idx_dashboard_version_key_time ON "仪表盘版本" ("仪表盘键", "创建时间" DESC)')
        db.commit()
        legacy = dashboard_restore_preview(db, "d", second_id)
        assert not legacy["hasRecoveryMetadata"] and not legacy["sourceChanged"] and legacy["changed"] == []
        assert "恢复元数据JSON" not in database_table_columns(db, "仪表盘版本")
        historic = list_dashboard_versions(db, "d")
        ensure_product_hardening_tables(db)
        assert historic == list_dashboard_versions(db, "d")
        assert db.execute('SELECT COUNT("恢复元数据JSON") FROM "仪表盘版本"').fetchone()[0] == 0
        assert not record_dashboard_version(
            db, "d", source="ai", action_log_key="web-action-legacy", summary="保存前快照", snapshot=original,
        )["created"]
        restore_dashboard_version(db, "d", second_id)
        assert sources() == (source_b, source_a, born)
        db.execute('UPDATE "仪表盘模块" SET "标题" = ?', ("不同内容",))
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', ('{"name":"不同看板配置"}',))
        restore_dashboard_version(db, "d", second_id)
        assert dashboard_snapshot(db, "d") == original and sources()[:2] == ("{}", "{}")
        saved = list_dashboard_versions(db, "d")[0]
        saved_id = saved["id"]
        db.execute('UPDATE "仪表盘模块" SET "仪表盘键" = ?', ("foreign",))
        must_reject(saved_id)
        db.execute('DELETE FROM "仪表盘模块" WHERE "模块键" = ?', ("w",))
        db.execute('DELETE FROM "仪表盘配置" WHERE "配置键" = ?', ("d",))
        must_reject(saved_id)
        assert list_dashboard_versions(db, "d") == []
        db.execute(insert_dashboard, ("d", state, source_b, born, born))
        must_reject(saved_id)  # Recreated with the same key and same timestamp, but a new row identity.
        for owner, sandbox, status in (
            ("other-owner", "sandbox-recovery", "success"),
            ("u-recovery", "other-sandbox", "success"),
            ("u-recovery", "sandbox-recovery", "failed"),
        ):
            record_audit_event(
                db, user_workspace_key=owner, workspace_key=sandbox, actor="local-owner", role="owner",
                source="cli", object_type="dashboard", object_key="d", action="delete", status=status,
            )
        # Unknown legacy identity stays compatible unless a scoped deletion or later birth proves reuse.
        assert list_dashboard_versions(db, "d") == historic
        db.execute('UPDATE "仪表盘配置" SET "创建时间" = ?', ("2999-01-01T00:00:00",))
        assert list_dashboard_versions(db, "d") == []
        must_reject(second_id)
        db.execute('UPDATE "仪表盘配置" SET "创建时间" = ?', (born,))
        record_audit_event(
            db, user_workspace_key="u-recovery", workspace_key="sandbox-recovery", actor="local-owner",
            role="owner", source="cli", object_type="dashboard", object_key="d", action="delete", status="success",
        )
        must_reject(second_id)
        assert list_dashboard_versions(db, "d") == []
        # Reusing a key continues its version sequence without exposing, rewriting or renumbering old rows.
        fresh = record_dashboard_version(db, "d")
        assert fresh["version"] == saved["version"] + 1
        current, = list_dashboard_versions(db, "d", limit=3)
        assert current["version"] == fresh["version"] and current["signature"] == fresh["signature"]
        for name in ["一", "二"]:
            db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', (compact_sorted_json({"name": name}),))
            record_dashboard_version(db, "d")
        page = list_dashboard_versions(db, "d", limit=2)
        assert [row["version"] for row in page] == [fresh["version"] + 2, fresh["version"] + 1]
        assert list_dashboard_versions(db, "d", limit=0) == page[:1]
        receipt = restore_dashboard_version(db, "d", current["id"])
        assert receipt == {"restoredVersion": fresh["version"], "newVersion": fresh["version"] + 3, "dashboardKey": "d"}
        assert list_dashboard_versions(db, "d")[0]["version"] == receipt["newVersion"]
        assert db.execute('SELECT COUNT(*) FROM "仪表盘版本"').fetchone()[0] == receipt["newVersion"]
        must_reject(saved_id)


def check_damaged_latest_snapshot(path: Path) -> None:
    descriptor = WorkspaceStorageDescriptor("duckdb", path, "u-recovery", "sandbox-recovery")
    create_empty_workspace_database(descriptor)
    with workspace_database(descriptor, purpose="damaged-latest-snapshot", project_root=project_root) as db:
        db.execute('INSERT INTO "仪表盘配置" ("配置键","配置JSON","创建时间","更新时间") VALUES (?,?,?,?)',
                   ("d", compact_sorted_json({"name": "A"}), "t0", "t0"))
        record_dashboard_version(db, "d")
        target = list_dashboard_versions(db, "d")[0]
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ? WHERE "配置键" = ?', (compact_sorted_json({"name": "C"}), "d"))
        record_dashboard_version(db, "d")
        damaged = list_dashboard_versions(db, "d")[0]
        # A stale stored signature alone cannot prove this is a usable backup.
        db.execute('UPDATE "仪表盘版本" SET "配置快照JSON" = ? WHERE "id" = ?', ("{}", damaged["id"]))
        plan = dashboard_restore_preview(db, "d", target["id"])
        restore_dashboard_version(db, "d", target["id"], expected_current_signature=plan["currentSignature"])
        restored, backup, old, original = list_dashboard_versions(db, "d")
        assert old == damaged and original == target
        assert restored["signature"] == target["signature"] and backup["signature"] == damaged["signature"]
        assert backup["summary"] == "恢复前自动快照"
        plan = dashboard_restore_preview(db, "d", backup["id"])
        assert plan["targetName"] == "C"
        restore_dashboard_version(db, "d", backup["id"], expected_current_signature=plan["currentSignature"])
        assert dashboard_snapshot(db, "d")["config"] == {"name": "C"}
        # A later save of the original content is still a different dashboard revision.
        earlier = dashboard_restore_preview(db, "d", target["id"])["currentSignature"]
        assert not record_dashboard_version(db, "d")["created"]
        assert dashboard_restore_preview(db, "d", target["id"])["currentSignature"] == earlier
        for name in ("D", "C"):
            db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ? WHERE "配置键" = ?', (compact_sorted_json({"name": name}), "d"))
            assert record_dashboard_version(db, "d")["created"]
        assert dashboard_restore_preview(db, "d", target["id"])["currentSignature"] != earlier
        history = list_dashboard_versions(db, "d")
        try:
            restore_dashboard_version(db, "d", target["id"], expected_current_signature=earlier)
        except ValueError as error:
            assert "重新查看恢复预览" in str(error)
        else:
            raise AssertionError("保存 C→D→C 后不得使用首次 C 的预览")
        assert dashboard_snapshot(db, "d")["config"] == {"name": "C"}
        assert list_dashboard_versions(db, "d") == history


def check_restore_preview(path: Path) -> None:
    descriptor = WorkspaceStorageDescriptor("duckdb", path, "u-preview", "sandbox-preview")
    create_empty_workspace_database(descriptor)
    with workspace_database(descriptor, purpose="dashboard-preview", project_root=project_root) as db:
        state = {"canvasWidthMode": "stretch", "filters": [{"sourceWidgetId": "shared0"}]}
        db.execute(
            'INSERT INTO "仪表盘配置" ("配置键","配置JSON","创建时间","更新时间") VALUES (?,?,?,?)',
            ("d", compact_sorted_json(state), "t0", "t0"),
        )

        def insert_cards(prefix, title, count):
            db.executemany(
                'INSERT INTO "仪表盘模块" ("仪表盘键","模块键","标题","图表类型","数据源键","配置JSON",'
                '"启用","排序","创建时间","更新时间") VALUES (?,?,?,?,?,?,?,?,?,?)',
                [
                    ("d", f"{prefix}{i}", f"{title}{i}", "metric", "orders", '{"layout":{"x":0}}', 1, i, "t0", "t0")
                    for i in range(count)
                ],
            )

        insert_cards("shared", "原卡", 21)
        insert_cards("old", "找回", 22)
        record_dashboard_version(db, "d")
        target, = list_dashboard_versions(db, "d")
        version_id = target["id"]
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', (compact_sorted_json({**state, "canvasWidthMode": "center"}),))
        width = dashboard_restore_preview(db, "d", version_id)
        assert width["layoutChanged"] and not width["changed"] and not width["filtersChanged"] and not width["settingsChanged"]
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', (compact_sorted_json(state),))
        db.execute('UPDATE "仪表盘模块" SET "配置JSON" = ? WHERE "模块键" = ?', ('{"layout":{"x":2}}', "shared0"))
        moved = dashboard_restore_preview(db, "d", version_id)
        assert moved["layoutChanged"] and moved["changed"] == ["原卡0"]
        db.execute('UPDATE "仪表盘配置" SET "配置JSON" = ?', (compact_sorted_json({**state, "filters": []}),))
        db.execute('DELETE FROM "仪表盘模块" WHERE "模块键" LIKE ?', ("old%",))
        db.execute('UPDATE "仪表盘模块" SET "标题" = ?', ("当前值",))
        insert_cards("new", "移除", 23)
        changes = db.total_changes
        preview = dashboard_restore_preview(db, "d", version_id)
        assert db.in_transaction and db.total_changes == changes
        assert list_dashboard_versions(db, "d") == [target]
        assert preview["dashboardKey"] == "d" and preview["versionId"] == version_id and preview["version"] == 1
        assert (preview["currentCount"], preview["targetCount"]) == (44, 43)
        assert (preview["currentFilterCount"], preview["targetFilterCount"]) == (0, 1) and preview["filtersChanged"]
        assert preview["currentName"] == preview["targetName"] == "" and not preview["settingsChanged"]
        for field, title, count in [("added", "找回", 22), ("removed", "移除", 23), ("changed", "原卡", 21)]:
            assert preview[field] == [f"{title}{i}" for i in range(20)] and preview[field + "Count"] == count
        db.commit()
    with workspace_database(descriptor, read_only=True, purpose="dashboard-preview-reader", project_root=project_root) as db:
        assert dashboard_restore_preview(db, "d", version_id) == preview
        assert not db.in_transaction and not db.total_changes
        with db.read_snapshot():
            assert dashboard_restore_preview(db, "d", version_id) == preview and db.in_transaction


def check_rolling_dashboard_filters(root):
    from calculated_fields import upsert_expression_calculated_field
    from dashboard_schema import _validate_rolling_source, rolling_filter_value
    from scripts.benchmark_large_data import request_json_error, temporary_dashboard_server
    from workspace_registry import resolve_workspace_store

    assert json.loads(rolling_filter_value(1, date(2024, 3, 1))) == ["2024-02-29"] * 2
    assert json.loads(rolling_filter_value(7, date(2026, 1, 3))) == ["2025-12-27", "2026-01-02"]
    assert json.loads(rolling_filter_value(30, date(2026, 1, 1))) == ["2025-12-02", "2025-12-31"]
    control = root / "main.sqlite"
    with (
        patch("bi_metadata.LLM_PROJECT_ROOT", root),
        patch("llm_config_registry.environment_api_key", return_value=("", "")),
        temporary_dashboard_server(root, control) as url,
        patch.multiple(bi_cli, ROOT=root, DB_PATH=control),
    ):
        workspace, store = resolve_workspace_store(root, control, "main", expected_user_workspace_key="user-main")

        def database():
            return workspace_database(store.descriptor, project_root=project_root, purpose="rolling-dashboard")

        def cli(*command):
            args = bi_cli.build_parser().parse_args(["--db", str(store.descriptor.database_path), "--json", *command])
            args.workspace_info = workspace
            output = io.StringIO()
            with redirect_stdout(output):
                args.func(args)
            return json.loads(output.getvalue())

        with database() as db:
            table = create_module_table_from_upload(
                "rolling.csv", b"modified,refund_times,amount\n2026-04-30 23:59:59,3,40\n",
                connection=db, user_workspace_key="user-main", workspace_key="main", request_key="rolling-csv",
            )["tableKey"]
            for name, kind in (("day", "date"), ("hidden_date", "date"), ("text_date", "text")):
                upsert_expression_calculated_field(db, table, name=name, formula_text="[modified]", value_type=kind)
            db.execute('UPDATE "计算字段" SET "启用"=0 WHERE "数据表键"=? AND "字段名"=?', (table, "hidden_date"))
            db.commit()
        widget = {"id": "sales", "title": "销售", "type": "metric", "tableKey": table, "aggregation": "count"}
        rule = {"id": "rolling", "origin": "filter-center", "sourceTableKey": table, "field": "modified",
                "operator": "between", "rollingDays": 7, "value": '["2026-04-24","2026-04-30"]',
                "targetMode": "selected", "targetWidgetIds": ["sales"]}
        fixed = {**rule, "id": "fixed", "origin": "interactive-filter", "sourceWidgetId": "sales"}
        fixed.pop("rollingDays")

        def save(filters, expected=200, card=widget):
            status, response = request_json_error(url, "/api/dashboard-modules",
                {"dashboardKey": "rolling", "widgets": [card], "filters": filters}, 20)
            assert status == expected, (status, response)
            return response

        for days in (True, None, "7", 7.0, 2, 0):
            save([{**rule, "rollingDays": days}], 400)
        for invalid in (
            {"operator": "equals"}, {"origin": "interactive-filter"}, {"origin": ""}, {"sourceTableKey": ""},
            {"sourceTableKey": "应用导航"}, {"sourceTableKey": "unknown"}, {"field": "amount"},
            {"field": "missing_date"}, {"field": "hidden_date"}, {"field": "text_date"}, {"field": "refund_times"},
            {"value": "bad"}, {"value": '["2026-04-27","2026-04-30"]'}, {"value": '["2026-02-30","2026-03-08"]'},
        ):
            save([{**rule, **invalid}], 400)
        save([], 400, {**widget, "filters": [rule]})
        with patch("dashboard_schema._validate_rolling_source", wraps=_validate_rolling_source) as validate_source:
            save([{**rule, "id": f"window-{days}", "rollingDays": days,
                   "value": rolling_filter_value(days, date(2026, 5, 1))} for days in (1, 7, 30)])
            validate_source.assert_called_once()
        save([rule, {**rule, "id": "calc", "field": "day"}, fixed])
        with database() as db:
            original = dashboard_snapshot(db, "rolling")
            version_id = list_dashboard_versions(db, "rolling")[0]["id"]
            assert original["config"]["filters"][0]["value"] == rule["value"]
            assert [item.get("rollingDays") for item in original["config"]["filters"]] == [7, 7, None]
        save([])
        with database() as db:
            restore_dashboard_version(db, "rolling", version_id)
            assert dashboard_snapshot(db, "rolling") == original
            today = db.execute("SELECT CAST(timezone('Asia/Shanghai', CURRENT_TIMESTAMP) AS DATE)").fetchone()[0]
            db.commit()
        status = cli("list-filters", "--dashboard", "rolling")
        dynamic, calculated, static = status["applicableFilters"]
        assert dynamic["rollingDays"] == 7 and dynamic["value"] == calculated["value"]
        assert json.loads(dynamic["value"]) == [str(today - timedelta(days=7)), str(today - timedelta(days=1))]
        assert static["value"] == rule["value"] and "rollingDays" not in static
        cli("copy-dashboard", "rolling", "--id", "other", "--name", "复本")
        with database() as db:
            assert dashboard_snapshot(db, "rolling") == original
            copied = dashboard_snapshot(db, "other")
            new_id = copied["widgets"][0]["模块键"]
            rules = copied["config"]["filters"]
            assert rules[0]["rollingDays"] == 7 and rules[0]["value"] == rule["value"]
            assert all(item["targetWidgetIds"] == [new_id] for item in rules) and rules[-1]["sourceWidgetId"] == new_id
        edit = ("set-filter", "rolling", "--dashboard", "rolling")
        assert cli(*edit, "--disable")["filter"]["rollingDays"] == 7
        assert cli(*edit, "--enable")["filter"]["value"] == dynamic["value"]
        with database() as db:
            assert dashboard_snapshot(db, "rolling") == original
        try:
            cli(*edit, "--field", "amount")
        except bi_cli.CliError as error:
            assert "--value" in str(error)
        else:
            raise AssertionError("不能把滚动条件隐式改到金额字段")
        assert "rollingDays" not in cli(*edit, "--value", "2026-04-01,2026-04-07")["filter"]


with tempfile.TemporaryDirectory(prefix="abcd-product-hardening-", dir=temporary_root) as temporary:
    check_rolling_dashboard_filters(Path(temporary) / "rolling")
    check_version_recovery(Path(temporary) / "version-recovery.duckdb")
    check_damaged_latest_snapshot(Path(temporary) / "damaged-latest.duckdb")
    check_restore_preview(Path(temporary) / "dashboard-preview.duckdb")
    path = Path(temporary) / "test.duckdb"
    duckdb.connect(str(path)).close()
    descriptor = WorkspaceStorageDescriptor("duckdb", path, "u1", "w1")
    with workspace_database(descriptor, purpose="regression-product-hardening", project_root=project_root) as connection:
        connection.execute(
            'CREATE TABLE "仪表盘配置" ('
            '"配置键" VARCHAR PRIMARY KEY, "名称" VARCHAR, "配置JSON" VARCHAR, '
            '"排序" BIGINT, "创建时间" VARCHAR, "更新时间" VARCHAR)'
        )
        connection.execute(
            'CREATE SEQUENCE "dashboard_widget_id_seq" START 1'
        )
        connection.execute(
            'CREATE TABLE "仪表盘模块" ('
            '"id" BIGINT PRIMARY KEY DEFAULT nextval(\'dashboard_widget_id_seq\'), '
            '"仪表盘键" VARCHAR, "模块键" VARCHAR, "标题" VARCHAR, "图表类型" VARCHAR, '
            '"数据源键" VARCHAR, "配置JSON" VARCHAR, "启用" BIGINT, "排序" BIGINT, '
            '"创建时间" VARCHAR, "更新时间" VARCHAR)'
        )
        connection.execute(
            'INSERT INTO "仪表盘配置" VALUES (?, ?, ?, ?, ?, ?)',
            ("d1", "测试看板", '{"filters":[]}', 1, "t0", "t0"),
        )
        connection.execute(
            'INSERT INTO "仪表盘模块" '
            '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ("d1", "w1", "原始标题", "metric", "table_1", "{}", 1, 1, "t0", "t0"),
        )
        ensure_product_hardening_tables(connection)
        first = record_dashboard_version(connection, "d1", source="human", summary="首次保存")
        assert first["created"] is True
        persisted_version = connection.execute(
            'SELECT "配置签名", "配置快照JSON" FROM "仪表盘版本" WHERE "仪表盘键" = ? AND "版本号" = ?',
            ("d1", first["version"]),
        ).fetchone()
        assert first["signature"] == persisted_version["配置签名"]
        assert persisted_version["配置签名"] == hashlib.sha256(
            persisted_version["配置快照JSON"].encode("utf-8")
        ).hexdigest()
        assert record_dashboard_version(connection, "d1", source="human")["created"] is False
        connection.execute('UPDATE "仪表盘模块" SET "标题" = ? WHERE "模块键" = ?', ("修改标题", "w1"))
        before = {"config": {"filters": []}, "widgets": [{"模块键": "w1", "标题": "原始标题"}]}
        after = {"config": {"filters": []}, "widgets": [{"模块键": "w1", "标题": "修改标题"}]}
        assert dashboard_diff_summary(before, after) == "修改 1 个组件"
        second = record_dashboard_version(connection, "d1", source="ai", summary="AI 修改")
        assert second["version"] == 2
        version_one_id = next(item["id"] for item in list_dashboard_versions(connection, "d1") if item["version"] == 1)
        restored = restore_dashboard_version(connection, "d1", version_one_id)
        assert restored["restoredVersion"] == 1
        assert connection.execute(
            'SELECT "标题" FROM "仪表盘模块" WHERE "模块键" = ?',
            ("w1",),
        ).fetchone()[0] == "原始标题"
        assert len(list_dashboard_versions(connection, "d1")) >= 3

        # Recorded absence (pre-source columns) must not inherit a later domain package.
        connection.commit()
        for table in ("仪表盘配置", "仪表盘模块"):
            ensure_domain_enhancement_source_column(connection, table)
        connection.commit()
        for table in ("仪表盘配置", "仪表盘模块"):
            connection.execute(f'UPDATE "{table}" SET "领域增强来源JSON" = ?', ('{"packKey":"later"}',))
        old = dashboard_restore_preview(connection, "d1", version_one_id)
        assert old["hasRecoveryMetadata"] and old["sourceChanged"] and old["changed"] == ["原始标题"]
        restore_dashboard_version(connection, "d1", version_one_id, expected_current_signature=old["currentSignature"])
        for table in ("仪表盘配置", "仪表盘模块"):
            assert connection.execute(f'SELECT "领域增强来源JSON" FROM "{table}"').fetchone()[0] == "{}"

        validation = {"status": "validated", "metrics": {"matchRate": 1, "rowInflationRate": 1, "refundReconciliation": []}}
        record_relationship_validation(connection, "r1", validation, trigger="import", source_job_key="job-1")
        history = list_relationship_validation_history(connection, "r1")
        assert history[0]["sourceJobKey"] == "job-1"

        record_system_event(connection, "table-query", "ok", duration_ms=12, details={"password": "secret"})
        summary = system_event_summary(connection)
        assert summary["total"] == 1 and summary["recent"][0]["details"]["password"] == "***"
        record_system_event(
            connection,
            "table-query",
            "ok",
            duration_ms=1500,
            object_key="private-table",
            details={
                "requestId": "request-1",
                "inputRows": 100,
                "queryShape": {"mode": "aggregate", "filterCount": 1, "field": "private-field"},
                "sql": "SELECT private_value",
            },
        )
        record_system_event(connection, "relationship-query", "canceled", duration_ms=100, details={"canceled": True})
        diagnostics = query_diagnostic_summary(connection)
        assert diagnostics["total"] == 3 and diagnostics["slow"] == 1 and diagnostics["canceled"] == 1
        assert len(diagnostics["recent"]) == 2 and diagnostics["recent"][0]["objectKey"] == ""
        diagnostic_text = str(diagnostics)
        assert "private-table" not in diagnostic_text and "private-field" not in diagnostic_text and "SELECT private_value" not in diagnostic_text
        connection.execute(
            f'UPDATE "{SYSTEM_EVENT_TABLE}" SET "详情JSON" = ? WHERE "耗时毫秒" IN (12, 1500)',
            ("malformed historical details",),
        )
        historical = query_diagnostic_summary(connection)
        assert historical["total"] == 3 and historical["slow"] == 1 and historical["canceled"] == 1
        assert [event["details"] for event in historical["recent"]] == [{"canceled": True}, {}]
        nesting = sys.getrecursionlimit() + 10
        connection.execute(
            f'UPDATE "{SYSTEM_EVENT_TABLE}" SET "详情JSON" = ? WHERE "状态" = ?',
            ('{"nested":' + '[' * nesting + '0' + ']' * nesting + '}', "canceled"),
        )
        assert [event["details"] for event in query_diagnostic_summary(connection)["recent"]] == [{}, {}]

        fast_id = record_system_event(connection, "table-query", "ok", duration_ms=12, details={"requestId": "fast"})
        historical_id = record_system_event(connection, "table-query", "OK", duration_ms=12, details={"requestId": "legacy-case"})
        sampled_details = {}
        fetchall = WorkspaceDatabaseCursor.fetchall

        def capture_query_details(cursor):
            rows = fetchall(cursor)
            if rows and "详情JSON" in rows[0].keys() and "事件类型" in rows[0].keys():
                sampled_details.update((row["id"], row["详情JSON"]) for row in rows)
            return rows

        connection.execute("SET default_collation = 'nocase'")
        try:
            with patch.object(WorkspaceDatabaseCursor, "fetchall", capture_query_details):
                sample = query_diagnostic_summary(connection, limit=1, sample_size=2)
        finally:
            connection.execute("RESET default_collation")
        assert sample["total"] == 2 and sample["failed"] == 1
        assert sample["recent"][0]["details"] == {"requestId": "legacy-case"}
        assert sampled_details == {historical_id: '{"requestId":"legacy-case"}', fast_id: None}
        record_audit_event(connection, user_workspace_key="u1", workspace_key="w1", actor="owner", role="owner", source="test", object_type="dashboard", object_key="d1", action="restore", status="success")
        direct_event = list_audit_events(connection)[0]
        assert direct_event["action"] == "restore" and direct_event["eventKey"].startswith("audit-")
        assert direct_event["requestKey"] == "" and direct_event["updatedAt"] == direct_event["createdAt"]
        record_audit_event(
            connection,
            user_workspace_key="u2",
            workspace_key="w2",
            actor="other-owner",
            role="owner",
            source="test",
            object_type="dashboard",
            object_key="other-dashboard",
            action="save",
            status="success",
        )
        scoped_events = list_audit_events(
            connection,
            user_workspace_key="u1",
            workspace_key="w1",
        )
        assert scoped_events and all(
            item["userWorkspaceKey"] == "u1" and item["workspaceKey"] == "w1"
            for item in scoped_events
        )
        try:
            record_audit_event(
                connection,
                user_workspace_key="u1",
                workspace_key="w1",
                actor="owner",
                role="owner",
                source="test",
                object_type="dashboard",
                object_key="",
                action="save",
            )
            raise AssertionError("audit contract must require objectKey")
        except ValueError as error:
            assert "objectKey" in str(error)

        connection.execute('CREATE TABLE "业务状态" ("键" VARCHAR PRIMARY KEY, "值" BIGINT NOT NULL)')
        connection.execute('INSERT INTO "业务状态" VALUES (?, ?)', ("counter", 0))
        connection.commit()

        def increment(target: WorkspaceDatabaseConnection) -> int:
            target.execute('UPDATE "业务状态" SET "值" = "值" + 1 WHERE "键" = ?', ("counter",))
            return int(target.execute('SELECT "值" FROM "业务状态" WHERE "键" = ?', ("counter",)).fetchone()[0])

        first_spec = AuditEventSpec(
            event_key="audit-mutation-1",
            request_key="request-mutation-1",
            user_workspace_key="u1",
            workspace_key="w1",
            actor="owner",
            role="owner",
            source="regression",
            object_type="business-state",
            object_key="counter",
            action="increment",
            details={"password": "must-redact", "nested": {"api_token": "must-redact"}},
        )
        with patch.object(
            product_hardening, "ensure_product_hardening_tables", wraps=ensure_product_hardening_tables,
        ) as prepare_audit:
            first_result = run_audited_mutation(connection, first_spec, increment)
        prepare_audit.assert_called_once_with(connection)
        assert first_result.value == 1 and first_result.replayed is False
        connection.commit()

        def must_not_run(_target: WorkspaceDatabaseConnection) -> int:
            raise AssertionError("duplicate request executed the mutation")

        replay_result = run_audited_mutation(connection, first_spec, must_not_run)
        assert replay_result.replayed is True and replay_result.value is None
        assert replay_result.audit_event_id == first_result.audit_event_id
        connection.commit()
        assert connection.execute('SELECT "值" FROM "业务状态" WHERE "键" = ?', ("counter",)).fetchone()[0] == 1
        mutation_events = [item for item in list_audit_events(connection) if item["requestKey"] == "request-mutation-1"]
        assert len(mutation_events) == 1
        assert mutation_events[0]["details"] == {"nested": {"api_token": "***"}, "password": "***"}

        record_audit_event(
            connection,
            user_workspace_key="u1",
            workspace_key="w1",
            actor="owner",
            role="owner",
            source="regression",
            object_type="data-source",
            object_key="orders",
            action="inspect",
            details={
                "rawRows": [{"customer": "Alice", "amount": 10}],
                "summary": {"rows": 1},
                "cookie": "must-not-persist",
            },
        )
        sanitized_event = list_audit_events(connection)[0]
        sanitized_text = json.dumps(sanitized_event["details"], ensure_ascii=False)
        assert "Alice" not in sanitized_text and "must-not-persist" not in sanitized_text
        assert sanitized_event["details"]["rawRows"]["redacted"] == "raw-business-rows"

        conflicting_spec = AuditEventSpec(
            event_key="audit-mutation-conflict",
            request_key="request-mutation-1",
            user_workspace_key="u1",
            workspace_key="w1",
            actor="owner",
            role="owner",
            source="regression",
            object_type="business-state",
            object_key="counter",
            action="decrement",
            details=first_spec.details,
        )
        try:
            run_audited_mutation(connection, conflicting_spec, must_not_run)
            raise AssertionError("reused request key with a different intent should fail")
        except AuditRequestConflict:
            pass
        assert connection.execute('SELECT "值" FROM "业务状态" WHERE "键" = ?', ("counter",)).fetchone()[0] == 1

        failure_spec = AuditEventSpec(
            event_key="audit-business-failure",
            request_key="request-business-failure",
            user_workspace_key="u1",
            workspace_key="w1",
            actor="owner",
            role="owner",
            source="regression",
            object_type="business-state",
            object_key="counter",
            action="fail-after-write",
        )

        def fail_after_write(target: WorkspaceDatabaseConnection) -> None:
            target.execute('UPDATE "业务状态" SET "值" = 99 WHERE "键" = ?', ("counter",))
            raise RuntimeError("injected business failure")

        try:
            run_audited_mutation(connection, failure_spec, fail_after_write)
            raise AssertionError("business failure should escape the transaction")
        except RuntimeError as error:
            assert str(error) == "injected business failure"
        assert connection.execute('SELECT "值" FROM "业务状态" WHERE "键" = ?', ("counter",)).fetchone()[0] == 1
        assert not [item for item in list_audit_events(connection) if item["requestKey"] == "request-business-failure"]

        record_audit_event(
            connection,
            event_key="audit-insert-failure",
            request_key="request-audit-failure-seed",
            user_workspace_key="u1",
            workspace_key="w1",
            actor="regression",
            role="owner",
            source="regression",
            object_type="failure-injection",
            object_key="audit-insert-failure",
            action="seed-conflict",
        )
        connection.commit()
        audit_failure_spec = AuditEventSpec(
            event_key="audit-insert-failure",
            request_key="request-audit-failure",
            user_workspace_key="u1",
            workspace_key="w1",
            actor="owner",
            role="owner",
            source="regression",
            object_type="business-state",
            object_key="counter",
            action="increment",
        )
        try:
            run_audited_mutation(connection, audit_failure_spec, increment)
            raise AssertionError("audit failure should roll back the transaction")
        except duckdb.ConstraintException as error:
            assert "audit-insert-failure" in str(error)
        assert connection.execute('SELECT "值" FROM "业务状态" WHERE "键" = ?', ("counter",)).fetchone()[0] == 1
        assert not [item for item in list_audit_events(connection) if item["requestKey"] == "request-audit-failure"]
        connection.execute("BEGIN TRANSACTION")
        nested_spec = AuditEventSpec(
            event_key="audit-nested-rollback",
            request_key="request-nested-rollback",
            user_workspace_key="u1",
            workspace_key="w1",
            actor="owner",
            role="owner",
            source="regression",
            object_type="business-state",
            object_key="counter",
            action="increment",
        )
        assert run_audited_mutation(connection, nested_spec, increment).value == 2
        connection.rollback()
        assert connection.execute('SELECT "值" FROM "业务状态" WHERE "键" = ?', ("counter",)).fetchone()[0] == 1
        assert not [item for item in list_audit_events(connection) if item["requestKey"] == "request-nested-rollback"]

    with workspace_database(
        descriptor,
        read_only=True,
        purpose="regression-product-hardening-audit-read-only",
        project_root=project_root,
    ) as read_only_connection:
        assert read_only_connection.in_transaction is False
        read_only_events = list_audit_events(
            read_only_connection,
            user_workspace_key="u1",
            workspace_key="w1",
        )
        assert read_only_events and all(
            item["userWorkspaceKey"] == "u1" and item["workspaceKey"] == "w1"
            for item in read_only_events
        )
        assert read_only_connection.in_transaction is False

    empty_control_path = Path(temporary) / "empty-control.sqlite"
    with closing(sqlite3.connect(empty_control_path)) as empty_control:
        empty_control.row_factory = sqlite3.Row
        empty_trace: list[str] = []
        empty_control.set_trace_callback(empty_trace.append)
        assert list_control_plane_audit_events(empty_control) == []
        empty_control.set_trace_callback(None)
        assert empty_control.in_transaction is False
        assert empty_trace and all(statement.lstrip().upper().startswith("SELECT") for statement in empty_trace)
        assert empty_control.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?",
            (AUDIT_EVENT_TABLE,),
        ).fetchone() is None

    control_path = Path(temporary) / "control-audit.sqlite"
    with closing(sqlite3.connect(control_path)) as control_connection:
        control_connection.row_factory = sqlite3.Row
        seed_legacy_audit_table(control_connection, "INTEGER PRIMARY KEY AUTOINCREMENT")
        control_connection.execute(
            f'CREATE INDEX idx_audit_event_request_scope_unique ON "{AUDIT_EVENT_TABLE}" ("用户工作区键")'
        )
        control_connection.commit()
        control_spec = AuditEventSpec(
            event_key="audit-control-read-only",
            request_key="request-control-read-only",
            user_workspace_key="user-control",
            workspace_key="registry",
            actor="owner",
            role="owner",
            source="regression",
            object_type="settings",
            object_key="global",
            action="save",
            details={"apiToken": "original", "规则": "保留"},
        )
        control_result = run_control_plane_audited_mutation(
            control_connection,
            control_spec,
            lambda _connection: "saved",
        )
        assert control_result.value == "saved" and control_result.replayed is False
        assert control_connection.in_transaction is False
        legacy_control_event, = list_control_plane_audit_events(
            control_connection, user_workspace_key="legacy-user", workspace_key="legacy-workspace",
        )
        assert legacy_control_event["eventKey"] == "legacy-1" and legacy_control_event["requestKey"] == ""
        assert legacy_control_event["createdAt"] == legacy_control_event["updatedAt"] == "2026-01-01T00:00:00"
        scope_index = control_connection.execute('PRAGMA index_info("idx_audit_event_request_scope_unique")').fetchall()
        assert [row[2] for row in scope_index] == ["用户工作区键", "沙盒工作区键", "作用域幂等键"]
        control_indexes = control_connection.execute(f'PRAGMA index_list("{AUDIT_EVENT_TABLE}")').fetchall()
        assert any(row[1] == "idx_audit_event_request_scope_unique" and row[2] for row in control_indexes)

        control_replay = run_control_plane_audited_mutation(
            control_connection,
            replace(control_spec, details={"规则": "保留", "apiToken": "redacted-on-replay"}),
            must_not_run,
        )
        assert control_replay.receipt() == {**control_result.receipt(), "replayed": True}
        assert control_replay.audit_event_id == control_result.audit_event_id
        assert control_replay.value is None
        try:
            run_control_plane_audited_mutation(
                control_connection, replace(control_spec, action="other"), must_not_run
            )
            raise AssertionError("control-plane request replay must compare the stored intent")
        except AuditRequestConflict:
            pass
        assert control_connection.in_transaction is False

        control_trace: list[str] = []
        control_connection.set_trace_callback(control_trace.append)
        control_events = list_control_plane_audit_events(
            control_connection,
            user_workspace_key="user-control",
            workspace_key="registry",
        )
        control_connection.set_trace_callback(None)
        assert len(control_events) == 1 and control_events[0]["requestKey"] == "request-control-read-only"
        assert control_events[0]["details"] == {"apiToken": "***", "规则": "保留"}
        assert control_connection.in_transaction is False
        assert control_trace and all(statement.lstrip().upper().startswith("SELECT") for statement in control_trace)

    legacy_path = Path(temporary) / "legacy.duckdb"
    duckdb.connect(str(legacy_path)).close()
    legacy_descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        legacy_path,
        "legacy-user",
        "legacy-workspace",
    )
    with workspace_database(
        legacy_descriptor,
        purpose="regression-product-hardening-legacy-schema",
        project_root=project_root,
    ) as legacy_connection:
        seed_legacy_audit_table(legacy_connection, "BIGINT PRIMARY KEY")
        ensure_product_hardening_tables(legacy_connection)
        ensure_product_hardening_tables(legacy_connection)
        columns = set(database_table_columns(legacy_connection, AUDIT_EVENT_TABLE))
        assert {"事件键", "请求幂等键", "作用域幂等键", "更新时间"}.issubset(columns)
        indexes = {item.name for item in list_database_indexes(legacy_connection, AUDIT_EVENT_TABLE)}
        assert {"idx_audit_event_event_key_unique", "idx_audit_event_request_scope_unique"}.issubset(indexes)
        legacy_event = list_audit_events(legacy_connection)[0]
        assert legacy_event["eventKey"] == "legacy-1" and legacy_event["requestKey"] == ""
        assert legacy_event["createdAt"] == legacy_event["updatedAt"] == "2026-01-01T00:00:00"

    cli_path = Path(temporary) / "cli-audited-mutations.duckdb"
    create_regression_database(cli_path)
    cli_descriptor = bi_cli.cli_workspace_storage_descriptor(cli_path)
    import_engine = workspace_store(cli_descriptor, project_root=project_root).import_engine()
    staging_table = "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa"
    with closing(bi_cli.open_connection(cli_path)) as connection:
        def stage_csv(filename: str, data: bytes) -> None:
            upload_path = Path(temporary) / filename
            upload_path.write_bytes(data)
            stage_uploaded_table(connection, staging_table, filename, upload_path, import_engine=import_engine)

        stage_csv("orders.csv", b"order_id,amount\nA-1,10\n")
        orders = execute_staged_import(
            connection,
            staging_table=staging_table,
            filename="orders.csv",
            action="create",
            source="regression",
            request_key="regression-orders-create",
        )
        stage_csv("refunds.csv", b"order_id,refund_amount\nA-1,2\n")
        refunds = execute_staged_import(
            connection,
            staging_table=staging_table,
            filename="refunds.csv",
            action="create",
            source="regression",
            request_key="regression-refunds-create",
        )
        stage_csv("http-audit-rollback.csv", b"order_id,note\nR-1,HTTP_AUDIT_CSV_SECRET\n")
        ensure_product_hardening_tables(connection)
        connection.commit()
        tables_before = {
            row[0] for row in connection.execute(
                "SELECT table_name FROM duckdb_tables() WHERE internal = false AND temporary = false"
            )
        }
        nav_count_before = connection.execute(f'SELECT COUNT(*) FROM "{NAV_TABLE}"').fetchone()[0]
        job_count_before = connection.execute(f'SELECT COUNT(*) FROM "{IMPORT_JOB_TABLE}"').fetchone()[0]
        record_audit_event(
            connection,
            event_key="audit-http-import-failure",
            request_key="http-import-audit-failure-seed",
            user_workspace_key=cli_descriptor.user_workspace_key,
            workspace_key=cli_descriptor.workspace_key,
            actor="regression",
            role="owner",
            source="regression",
            object_type="failure-injection",
            object_key="audit-http-import-failure",
            action="seed-conflict",
        )
        connection.commit()
        import_spec = AuditEventSpec(
            event_key="audit-http-import-failure",
            request_key="http-import-audit-failure",
            user_workspace_key=cli_descriptor.user_workspace_key,
            workspace_key=cli_descriptor.workspace_key,
            actor="local-owner",
            role="owner",
            source="frontend",
            object_type="data-source-import",
            object_key="upload-regression",
            action="create",
            details={"fileDigest": "digest-only", "mode": "create"},
        )
        try:
            run_audited_mutation(
                connection,
                import_spec,
                lambda target: execute_staged_import(
                    target,
                    staging_table=staging_table,
                    filename="http-audit-rollback.csv",
                    action="create",
                    source="web",
                    request_key=import_spec.request_key,
                ),
            )
            raise AssertionError("HTTP import must roll back when audit insertion fails")
        except duckdb.ConstraintException as error:
            assert "audit-http-import-failure" in str(error)
        tables_after = {
            row[0] for row in connection.execute(
                "SELECT table_name FROM duckdb_tables() WHERE internal = false AND temporary = false"
            )
        }
        assert tables_after == tables_before
        assert connection.execute(f'SELECT COUNT(*) FROM "{NAV_TABLE}"').fetchone()[0] == nav_count_before
        assert connection.execute(f'SELECT COUNT(*) FROM "{IMPORT_JOB_TABLE}"').fetchone()[0] == job_count_before
        assert not [
            item for item in list_audit_events(connection)
            if item["requestKey"] == import_spec.request_key
        ]
        connection.execute(f'DROP TABLE "{staging_table}"')
        connection.commit()

    def run_cli(function, args: argparse.Namespace) -> dict:
        output = io.StringIO()
        with redirect_stdout(output):
            function(args)
        return json.loads(output.getvalue())

    original_cli_audited_mutation = bi_cli.cli_audited_mutation
    forced_audit_event_keys: dict[str, str] = {}
    failure_request_keys: dict[str, str] = {}

    def cli_audited_mutation_with_forced_event(
        args: argparse.Namespace,
        *positional,
        **keywords,
    ):
        request_key = str(getattr(args, "request_key", "") or "").strip()
        if request_key in forced_audit_event_keys:
            keywords["event_key"] = forced_audit_event_keys[request_key]
        return original_cli_audited_mutation(args, *positional, **keywords)

    def install_audit_failure(failure_name: str, request_key: str) -> None:
        if not failure_name.replace("_", "").isalnum() or not request_key.replace("-", "").isalnum():
            raise AssertionError("regression audit failure inputs must be identifier-safe")
        event_key = f"audit-{failure_name}"
        with closing(bi_cli.open_connection(cli_path)) as connection:
            record_audit_event(
                connection,
                event_key=event_key,
                request_key=f"seed-{request_key}",
                user_workspace_key=cli_descriptor.user_workspace_key,
                workspace_key=cli_descriptor.workspace_key,
                actor="regression",
                role="owner",
                source="regression",
                object_type="failure-injection",
                object_key=failure_name,
                action="seed-conflict",
            )
            connection.commit()
        forced_audit_event_keys[request_key] = event_key
        failure_request_keys[failure_name] = request_key
        bi_cli.cli_audited_mutation = cli_audited_mutation_with_forced_event

    def remove_audit_failure(failure_name: str) -> None:
        request_key = failure_request_keys.pop(failure_name)
        forced_audit_event_keys.pop(request_key)
        if not forced_audit_event_keys:
            bi_cli.cli_audited_mutation = original_cli_audited_mutation

    field_args = argparse.Namespace(
        db=cli_path,
        json=True,
        table=orders["tableKey"],
        field="order_id",
        label="REGRESSION_FIELD_SECRET",
        visible=False,
        hidden=False,
        filterable=False,
        not_filterable=False,
        sortable=False,
        not_sortable=False,
        width=180,
        request_key="cli-field-success",
    )
    field_result = run_cli(bi_cli.command_set_field_config, field_args)
    audit = field_result["audit"]
    assert audit["eventKey"].startswith("audit-")
    assert audit == {"eventKey": audit["eventKey"], "requestKey": "cli-field-success", "replayed": False}
    assert run_cli(bi_cli.command_set_field_config, field_args)["audit"] == {**audit, "replayed": True}
    with closing(bi_cli.open_connection(cli_path)) as connection:
        details = connection.execute(
            f'SELECT "详情JSON" FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            ("cli-field-success",),
        ).fetchone()[0]
        assert "REGRESSION_FIELD_SECRET" not in details
    install_audit_failure("fail_cli_field_audit", "cli-field-audit-failure")
    failed_field_args = argparse.Namespace(**{
        **vars(field_args),
        "label": "SHOULD_ROLL_BACK",
        "request_key": "cli-field-audit-failure",
    })
    try:
        run_cli(bi_cli.command_set_field_config, failed_field_args)
        raise AssertionError("CLI field mutation must fail when audit insert fails")
    except duckdb.ConstraintException as error:
        assert "audit-fail_cli_field_audit" in str(error)
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute(
            'SELECT "显示名" FROM "表格字段配置" WHERE "数据表键" = ? AND "字段名" = ?',
            (orders["tableKey"], "order_id"),
        ).fetchone()[0] == "REGRESSION_FIELD_SECRET"
    remove_audit_failure("fail_cli_field_audit")

    metric_args = argparse.Namespace(
        db=cli_path,
        json=True,
        id="",
        name="CLI 审计指标",
        table=orders["tableKey"],
        field="amount",
        agg="sum",
        time_field="",
        filter=[],
        value_format="number",
        description="REGRESSION_METRIC_SECRET",
        request_key="cli-metric-success",
    )
    metric_result = run_cli(bi_cli.command_add_metric, metric_args)
    metric_key = metric_result["savedMetric"]["metricKey"]
    assert run_cli(bi_cli.command_add_metric, metric_args)["audit"]["replayed"] is True
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute(
            'SELECT COUNT(*) FROM "指标定义" WHERE "指标键" = ?',
            (metric_key,),
        ).fetchone()[0] == 1
        metric_audit = connection.execute(
            f'SELECT "详情JSON" FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            ("cli-metric-success",),
        ).fetchone()[0]
        assert "REGRESSION_METRIC_SECRET" not in metric_audit

    relationship_args = argparse.Namespace(
        db=cli_path,
        json=True,
        id="",
        name="CLI 审计关系",
        left_table=orders["tableKey"],
        right_table=refunds["tableKey"],
        map=["order_id:order_id"],
        relation_filter=[],
        pre_aggregate=[],
        join_type="left",
        disabled=False,
        request_key="cli-relationship-success",
    )
    relationship_result = run_cli(bi_cli.command_add_relationship, relationship_args)
    relationship_key = relationship_result["addedRelationship"]
    assert run_cli(bi_cli.command_add_relationship, relationship_args)["audit"]["replayed"] is True
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute(
            'SELECT COUNT(*) FROM "数据源关系" WHERE "关系键" = ?',
            (relationship_key,),
        ).fetchone()[0] == 1

    connector_allowed_base = Path(temporary) / "connector-files"
    sync_file = connector_allowed_base / "local-db" / bi_cli.cli_local_database_key(cli_path) / "connector-sync.csv"
    sync_file.parent.mkdir(parents=True, exist_ok=True)
    sync_file.write_text("sync_id,sync_value\nS-1,42\n", encoding="utf-8")
    previous_connector_allowed_dirs = os.environ.get("BI_CONNECTOR_ALLOWED_DIRS")
    os.environ["BI_CONNECTOR_ALLOWED_DIRS"] = str(connector_allowed_base)
    connector_args = argparse.Namespace(
        db=cli_path,
        json=True,
        id="cli-audit-connector",
        name="CLI audit connector",
        type="file",
        provider="regression",
        status="active",
        config=json.dumps({
            "filePath": str(sync_file),
            "importMode": "create",
            "apiKey": "REGRESSION_CONNECTOR_SECRET",
        }),
        schedule=json.dumps({"mode": "manual"}),
        endpoint="",
        import_mode="",
        table="",
        unique_field=[],
        conflict_rule="",
        sort=None,
        request_key="cli-connector-save",
    )
    connector_result = run_cli(bi_cli.command_save_connector, connector_args)
    connector_key = connector_result["savedConnector"]
    with closing(bi_cli.open_connection(cli_path)) as connection:
        connector_audit = connection.execute(
            f'SELECT "详情JSON" FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            ("cli-connector-save",),
        ).fetchone()[0]
        assert "REGRESSION_CONNECTOR_SECRET" not in connector_audit
        before_sources = connection.execute(
            'SELECT COUNT(*) FROM "应用导航" WHERE "模块类型" = ?',
            ("table",),
        ).fetchone()[0]
    install_audit_failure("fail_cli_sync_audit", "cli-connector-sync")
    sync_args = argparse.Namespace(
        db=cli_path,
        json=True,
        connector=connector_key,
        yes=True,
        request_key="cli-connector-sync",
    )
    try:
        run_cli(bi_cli.command_sync_connector, sync_args)
        raise AssertionError("connector sync must roll back when audit insert fails")
    except duckdb.ConstraintException as error:
        assert "audit-fail_cli_sync_audit" in str(error)
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute(
            'SELECT COUNT(*) FROM "应用导航" WHERE "模块类型" = ?',
            ("table",),
        ).fetchone()[0] == before_sources
        assert connection.execute(
            'SELECT "最近同步时间" FROM "数据连接器" WHERE "连接器键" = ?',
            (connector_key,),
        ).fetchone()[0] == ""
    remove_audit_failure("fail_cli_sync_audit")
    sync_result = run_cli(bi_cli.command_sync_connector, sync_args)
    assert sync_result["audit"]["requestKey"] == "cli-connector-sync"
    replayed_sync = run_cli(bi_cli.command_sync_connector, sync_args)
    assert replayed_sync["audit"]["replayed"] is True
    assert replayed_sync["connectorSync"]["importResult"]["jobKey"] == sync_result["connectorSync"]["importResult"]["jobKey"]
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute(
            'SELECT COUNT(*) FROM "导入任务日志" WHERE "结果JSON" LIKE ?',
            ('%"requestKey":"cli-connector-sync"%',),
        ).fetchone()[0] == 1
    if previous_connector_allowed_dirs is None:
        os.environ.pop("BI_CONNECTOR_ALLOWED_DIRS", None)
    else:
        os.environ["BI_CONNECTOR_ALLOWED_DIRS"] = previous_connector_allowed_dirs

    def parse_cli(*parts: str) -> argparse.Namespace:
        return bi_cli.build_parser().parse_args([
            "--db",
            str(cli_path),
            "--json",
            *parts,
        ])

    def run_parsed_cli(*parts: str) -> dict:
        parsed = parse_cli(*parts)
        return run_cli(parsed.func, parsed)

    def read_dashboard_filters(target_dashboard_key: str) -> list[dict]:
        with closing(bi_cli.open_connection(cli_path)) as connection:
            return list(bi_cli.load_dashboard_state(connection, target_dashboard_key).get("filters", []))

    def append_dashboard_filter_fixtures(target_dashboard_key: str, *filters: dict) -> None:
        with closing(bi_cli.open_connection(cli_path)) as connection:
            state = bi_cli.load_dashboard_state(connection, target_dashboard_key)
            state["filters"] = [
                *[item for item in state.get("filters", []) if isinstance(item, dict)],
                *filters,
            ]
            bi_cli.save_dashboard_state(connection, state, target_dashboard_key)
            connection.commit()

    # Table-view class: first write, replay, conflicting intent, and audit failure rollback.
    with closing(bi_cli.open_connection(cli_path)) as connection:
        module_key = connection.execute(
            'SELECT "模块键" FROM "应用导航" WHERE "数据表键" = ? AND "模块类型" = ?',
            (orders["tableKey"], "table"),
        ).fetchone()[0]
        other_module_key = connection.execute(
            'SELECT "模块键" FROM "应用导航" WHERE "数据表键" = ? AND "模块类型" = ?',
            (refunds["tableKey"], "table"),
        ).fetchone()[0]
        timestamp = "2026-07-17T00:00:00"
        connection.executemany(
            '''INSERT INTO "表格视图"
            ("视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON", "排序",
             "创建来源", "Agent可管理", "创建时间", "更新时间")
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            [
                ("cli-audit-source-view", module_key, "CLI 审计源视图", "", orders["tableKey"], "{}", 9990, "manual", 0, timestamp, timestamp),
                ("cli-other-module-view", other_module_key, "另一模块视图", "", refunds["tableKey"], "{}", 19990, "manual", 0, timestamp, timestamp),
            ],
        )
        connection.commit()
    view_result = run_parsed_cli(
        "copy-view", "cli-audit-source-view", "--name", "CLI 审计视图副本",
        "--request-key", "cli-view-copy",
    )
    copied_view_key = view_result["copiedViewKey"]
    assert view_result["view"]["sort"] == 10000
    assert view_result["audit"]["replayed"] is False and view_result["payloadRefreshed"] is False
    assert run_parsed_cli(
        "copy-view", "cli-audit-source-view", "--name", "CLI 审计视图副本",
        "--request-key", "cli-view-copy",
    )["audit"]["replayed"] is True
    try:
        run_parsed_cli(
            "copy-view", "cli-audit-source-view", "--name", "冲突视图名称",
            "--request-key", "cli-view-copy",
        )
        raise AssertionError("copy-view must reject a reused request key with different intent")
    except bi_cli.CliError as error:
        assert "requestKey" in str(error)
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute('SELECT COUNT(*) FROM "表格视图" WHERE "视图键" = ?', (copied_view_key,)).fetchone()[0] == 1
    install_audit_failure("fail_cli_view_audit", "cli-view-audit-failure")
    failed_view_key = bi_cli.cli_request_derived_key("cli-view-audit-failure", "view-copy-", digest_length=16)
    try:
        run_parsed_cli(
            "copy-view", "cli-audit-source-view", "--name", "应回滚视图",
            "--request-key", "cli-view-audit-failure",
        )
        raise AssertionError("copy-view must roll back when audit insertion fails")
    except duckdb.ConstraintException:
        pass
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute('SELECT COUNT(*) FROM "表格视图" WHERE "视图键" = ?', (failed_view_key,)).fetchone()[0] == 0
    remove_audit_failure("fail_cli_view_audit")

    # Dashboard class: deterministic creation, replay/conflict, and rollback with no orphan dashboard.
    dashboard_result = run_parsed_cli(
        "add-dashboard", "--name", "CLI 审计看板", "--request-key", "cli-dashboard-create",
    )
    dashboard_key = dashboard_result["addedDashboard"]
    assert dashboard_result["audit"]["replayed"] is False
    assert run_parsed_cli(
        "add-dashboard", "--name", "CLI 审计看板", "--request-key", "cli-dashboard-create",
    )["audit"]["replayed"] is True
    try:
        run_parsed_cli(
            "add-dashboard", "--name", "冲突看板名称", "--request-key", "cli-dashboard-create",
        )
        raise AssertionError("add-dashboard must reject a reused request key with different intent")
    except bi_cli.CliError as error:
        assert "requestKey" in str(error)
    install_audit_failure("fail_cli_dashboard_audit", "cli-dashboard-audit-failure")
    failed_dashboard_key = bi_cli.cli_request_derived_key("cli-dashboard-audit-failure", "dashboard_", digest_length=12)
    try:
        run_parsed_cli(
            "add-dashboard", "--name", "应回滚看板", "--request-key", "cli-dashboard-audit-failure",
        )
        raise AssertionError("add-dashboard must roll back when audit insertion fails")
    except duckdb.ConstraintException:
        pass
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute('SELECT COUNT(*) FROM "仪表盘配置" WHERE "配置键" = ?', (failed_dashboard_key,)).fetchone()[0] == 0
    remove_audit_failure("fail_cli_dashboard_audit")

    # Dashboard-filter class: source scope, calculated fields, idempotency and audit rollback.
    run_parsed_cli(
        "add-widget", "--dashboard", dashboard_key, "--type", "metric", "--table", orders["tableKey"],
        "--title", "筛选作用域订单夹具", "--measure", "amount", "--agg", "sum",
        "--request-key", "cli-filter-widget-orders",
    )
    run_parsed_cli(
        "add-widget", "--dashboard", dashboard_key, "--type", "metric", "--table", refunds["tableKey"],
        "--title", "筛选作用域退款夹具", "--measure", "refund_amount", "--agg", "sum",
        "--request-key", "cli-filter-widget-refunds",
    )
    calculated_result = run_parsed_cli(
        "add-calculated-field", "--table", orders["tableKey"], "--name", "double_amount",
        "--formula", "[amount] * 2", "--request-key", "cli-filter-calculated-field",
    )
    calculated_field_key = calculated_result["savedCalculatedField"]["fieldKey"]
    run_parsed_cli(
        "add-calculated-field", "--table", orders["tableKey"], "--name", "stored_optional_amount",
        "--formula", "[amount] + 1", "--disabled", "--request-key", "cli-filter-disabled-companion",
    )
    with patch.object(
        calculated_fields, "normalize_calculated_field_row", wraps=calculated_fields.normalize_calculated_field_row,
    ) as projected_fields:
        replayed_field = run_parsed_cli(
            "add-calculated-field", "--table", orders["tableKey"], "--name", "double_amount",
            "--formula", "[amount] * 2", "--request-key", "cli-filter-calculated-field",
        )
    assert replayed_field["audit"]["replayed"] is True
    assert replayed_field["savedCalculatedField"] == calculated_result["savedCalculatedField"]
    assert projected_fields.call_count == 1, "replay must project just the saved calculated field"
    filter_result = run_parsed_cli(
        "add-filter", "--dashboard", dashboard_key, "--table", orders["tableKey"],
        "--field", "order_id", "--operator", "equals", "--value", "A-1",
        "--request-key", "cli-filter-create",
    )
    filter_id = filter_result["addedFilter"]
    assert filter_result["sourceTableKey"] == orders["tableKey"]
    refunds_filter_result = run_parsed_cli(
        "add-filter", "--dashboard", dashboard_key, "--table", refunds["tableKey"],
        "--field", "refund_amount", "--operator", "gt", "--value", "0",
        "--request-key", "cli-filter-refunds",
    )
    refunds_filter_id = refunds_filter_result["addedFilter"]
    calculated_filter_result = run_parsed_cli(
        "add-filter", "--dashboard", dashboard_key, "--table", orders["tableKey"],
        "--field", "double_amount", "--operator", "gte", "--value", "10",
        "--request-key", "cli-filter-calculated",
    )
    calculated_filter_id = calculated_filter_result["addedFilter"]
    assert calculated_filter_result["sourceTableKey"] == orders["tableKey"]
    assert run_parsed_cli(
        "add-filter", "--dashboard", dashboard_key, "--table", orders["tableKey"],
        "--field", "order_id", "--operator", "equals", "--value", "A-1",
        "--request-key", "cli-filter-create",
    )["audit"]["replayed"] is True
    try:
        run_parsed_cli(
            "add-filter", "--dashboard", dashboard_key, "--table", orders["tableKey"],
            "--field", "order_id", "--operator", "equals", "--value", "A-2",
            "--request-key", "cli-filter-create",
        )
        raise AssertionError("add-filter must reject a reused request key with different intent")
    except bi_cli.CliError as error:
        assert "requestKey" in str(error)
    install_audit_failure("fail_cli_filter_audit", "cli-filter-audit-failure")
    failed_filter_id = bi_cli.cli_request_derived_key("cli-filter-audit-failure", "filter-", digest_length=16)
    try:
        run_parsed_cli(
            "add-filter", "--dashboard", dashboard_key, "--table", orders["tableKey"],
            "--field", "order_id", "--operator", "equals", "--value", "ROLLBACK",
            "--request-key", "cli-filter-audit-failure",
        )
        raise AssertionError("add-filter must roll back when audit insertion fails")
    except duckdb.ConstraintException:
        pass
    with closing(bi_cli.open_connection(cli_path)) as connection:
        state = json.loads(connection.execute(
            'SELECT "配置JSON" FROM "仪表盘配置" WHERE "配置键" = ?',
            (dashboard_key,),
        ).fetchone()[0])
        filter_ids = [str(item.get("id", "")) for item in state.get("filters", []) if isinstance(item, dict)]
        assert filter_ids.count(filter_id) == 1 and failed_filter_id not in filter_ids
        saved_filter = next(item for item in state["filters"] if str(item.get("id", "")) == filter_id)
        assert saved_filter["sourceTableKey"] == orders["tableKey"]
        assert saved_filter["origin"] == "filter-center" and saved_filter["targetMode"] == "compatible"
    remove_audit_failure("fail_cli_filter_audit")

    invalid_orders_filter_id = "filter-invalid-orders-field"
    unresolved_legacy_filter_id = "filter-unresolved-legacy-source"
    append_dashboard_filter_fixtures(
        dashboard_key,
        {
            "id": invalid_orders_filter_id,
            "field": "removed_amount",
            "operator": "equals",
            "value": "10",
            "enabled": True,
            "sourceTableKey": orders["tableKey"],
        },
        {
            "id": unresolved_legacy_filter_id,
            "field": "order_id",
            "operator": "equals",
            "value": "A-1",
            "enabled": True,
        },
    )
    scoped_status = run_parsed_cli(
        "list-filters", "--dashboard", dashboard_key, "--table", orders["tableKey"],
    )
    scoped_filter_ids = {item["id"] for item in scoped_status["filters"]}
    scoped_applicable_ids = {item["id"] for item in scoped_status["applicableFilters"]}
    scoped_stale_ids = {item["id"] for item in scoped_status["staleFilters"]}
    assert {
        filter_id,
        refunds_filter_id,
        calculated_filter_id,
        invalid_orders_filter_id,
        unresolved_legacy_filter_id,
    }.issubset(scoped_filter_ids)
    assert filter_id in scoped_applicable_ids and calculated_filter_id in scoped_applicable_ids
    assert scoped_stale_ids == {invalid_orders_filter_id}
    assert refunds_filter_id not in scoped_applicable_ids | scoped_stale_ids
    assert unresolved_legacy_filter_id not in scoped_applicable_ids | scoped_stale_ids

    filters_before_unconfirmed_remove = read_dashboard_filters(dashboard_key)
    try:
        run_parsed_cli(
            "remove-stale-filters", "--dashboard", dashboard_key, "--table", orders["tableKey"],
        )
        raise AssertionError("remove-stale-filters must require --yes")
    except bi_cli.CliError as error:
        assert "--yes" in str(error)
    assert read_dashboard_filters(dashboard_key) == filters_before_unconfirmed_remove
    remove_stale_result = run_parsed_cli(
        "remove-stale-filters", "--dashboard", dashboard_key, "--table", orders["tableKey"],
        "--request-key", "cli-filter-remove-stale-scoped", "--yes",
    )
    assert remove_stale_result["removedCount"] == 1
    assert {item["id"] for item in remove_stale_result["removedFilters"]} == {invalid_orders_filter_id}
    remaining_after_remove = {str(item.get("id", "")) for item in read_dashboard_filters(dashboard_key)}
    assert refunds_filter_id in remaining_after_remove
    assert calculated_filter_id in remaining_after_remove
    assert unresolved_legacy_filter_id in remaining_after_remove

    invalid_orders_clear_filter_id = "filter-invalid-orders-clear"
    append_dashboard_filter_fixtures(
        dashboard_key,
        {
            "id": invalid_orders_clear_filter_id,
            "field": "removed_amount_again",
            "operator": "equals",
            "value": "20",
            "enabled": True,
            "sourceTableKey": orders["tableKey"],
        },
    )
    filters_before_unconfirmed_clear = read_dashboard_filters(dashboard_key)
    try:
        run_parsed_cli(
            "clear-filters", "--dashboard", dashboard_key, "--table", orders["tableKey"], "--scope", "stale",
        )
        raise AssertionError("clear-filters must require --yes")
    except bi_cli.CliError as error:
        assert "--yes" in str(error)
    assert read_dashboard_filters(dashboard_key) == filters_before_unconfirmed_clear
    clear_stale_result = run_parsed_cli(
        "clear-filters", "--dashboard", dashboard_key, "--table", orders["tableKey"], "--scope", "stale",
        "--request-key", "cli-filter-clear-stale-scoped", "--yes",
    )
    assert clear_stale_result["removedCount"] == 1
    assert {item["id"] for item in clear_stale_result["removedFilters"]} == {invalid_orders_clear_filter_id}
    remaining_after_clear = {str(item.get("id", "")) for item in read_dashboard_filters(dashboard_key)}
    assert refunds_filter_id in remaining_after_clear
    assert calculated_filter_id in remaining_after_clear
    assert unresolved_legacy_filter_id in remaining_after_clear

    global_status = run_parsed_cli("list-filters", "--dashboard", dashboard_key)
    global_applicable_ids = {item["id"] for item in global_status["applicableFilters"]}
    global_stale_ids = {item["id"] for item in global_status["staleFilters"]}
    assert {filter_id, refunds_filter_id, calculated_filter_id}.issubset(global_applicable_ids)
    assert unresolved_legacy_filter_id in global_stale_ids

    with closing(bi_cli.open_connection(cli_path)) as connection:
        connection.execute(
            f'UPDATE {bi_cli.quote_identifier(CALCULATED_FIELD_TABLE)} SET "启用" = 0 WHERE "字段键" = ?',
            (calculated_field_key,),
        )
        connection.commit()
    disabled_calculated_status = run_parsed_cli(
        "list-filters", "--dashboard", dashboard_key, "--table", orders["tableKey"],
    )
    assert calculated_filter_id in {item["id"] for item in disabled_calculated_status["staleFilters"]}
    with closing(bi_cli.open_connection(cli_path)) as connection:
        connection.execute(
            f'UPDATE {bi_cli.quote_identifier(CALCULATED_FIELD_TABLE)} SET "启用" = 1 WHERE "字段键" = ?',
            (calculated_field_key,),
        )
        connection.commit()

    # Widget class: generated ID, semantic write and audit are one transaction.
    widget_result = run_parsed_cli(
        "add-widget", "--dashboard", dashboard_key, "--type", "metric", "--table", orders["tableKey"],
        "--title", "CLI 审计组件", "--agg", "count", "--request-key", "cli-widget-create",
    )
    widget_key = widget_result["addedWidget"]
    assert run_parsed_cli(
        "add-widget", "--dashboard", dashboard_key, "--type", "metric", "--table", orders["tableKey"],
        "--title", "CLI 审计组件", "--agg", "count", "--request-key", "cli-widget-create",
    )["audit"]["replayed"] is True
    try:
        run_parsed_cli(
            "add-widget", "--dashboard", dashboard_key, "--type", "metric", "--table", orders["tableKey"],
            "--title", "冲突组件标题", "--agg", "count", "--request-key", "cli-widget-create",
        )
        raise AssertionError("add-widget must reject a reused request key with different intent")
    except bi_cli.CliError as error:
        assert "requestKey" in str(error)
    install_audit_failure("fail_cli_widget_audit", "cli-widget-audit-failure")
    failed_widget_key = bi_cli.cli_request_derived_key("cli-widget-audit-failure", "metric-", digest_length=16)
    try:
        run_parsed_cli(
            "add-widget", "--dashboard", dashboard_key, "--type", "metric", "--table", orders["tableKey"],
            "--title", "应回滚组件", "--agg", "count", "--allow-duplicates",
            "--request-key", "cli-widget-audit-failure",
        )
        raise AssertionError("add-widget must roll back when audit insertion fails")
    except duckdb.ConstraintException:
        pass
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute('SELECT COUNT(*) FROM "仪表盘模块" WHERE "模块键" = ?', (widget_key,)).fetchone()[0] == 1
        assert connection.execute('SELECT COUNT(*) FROM "仪表盘模块" WHERE "模块键" = ?', (failed_widget_key,)).fetchone()[0] == 0
    remove_audit_failure("fail_cli_widget_audit")

    # Dashboard-version restore class: snapshot/config/widgets/audit share the transaction.
    with closing(bi_cli.open_connection(cli_path)) as connection:
        version_one = record_dashboard_version(connection, dashboard_key, source="regression", summary="CLI restore v1")
        connection.execute('UPDATE "仪表盘模块" SET "标题" = ? WHERE "模块键" = ?', ("CLI 审计组件 v2", widget_key))
        version_two = record_dashboard_version(connection, dashboard_key, source="regression", summary="CLI restore v2")
        connection.commit()
        version_one_id = next(item["id"] for item in list_dashboard_versions(connection, dashboard_key) if item["version"] == version_one["version"])
        version_two_id = next(item["id"] for item in list_dashboard_versions(connection, dashboard_key) if item["version"] == version_two["version"])
    with patch.object(product_hardening, "ensure_product_hardening_tables", wraps=ensure_product_hardening_tables) as prepared:
        restore_result = run_parsed_cli(
            "restore-dashboard-version", "--dashboard", dashboard_key, "--version-id", str(version_one_id),
            "--request-key", "cli-dashboard-restore", "--yes",
        )
    assert restore_result["audit"]["replayed"] is False
    assert prepared.call_count == 2  # Once for the audit and once for the restore use case.
    duplicate_restore = run_parsed_cli(
        "restore-dashboard-version", "--dashboard", dashboard_key, "--version-id", str(version_one_id),
        "--request-key", "cli-dashboard-restore-deduplicated", "--yes",
    )
    assert duplicate_restore["newVersion"] == restore_result["newVersion"]
    assert duplicate_restore["audit"]["eventKey"] != restore_result["audit"]["eventKey"]
    with closing(bi_cli.open_connection(cli_path)) as connection:
        connection.execute('UPDATE "仪表盘模块" SET "标题" = ? WHERE "模块键" = ?', ("CLI 后续编辑", widget_key))
        later_version = record_dashboard_version(connection, dashboard_key, source="regression", summary="CLI edit after restore")
        assert later_version["version"] > restore_result["newVersion"]
        connection.commit()
    for original in (restore_result, duplicate_restore):
        replay = run_parsed_cli(
            "restore-dashboard-version", "--dashboard", dashboard_key, "--version-id", str(version_one_id),
            "--request-key", original["audit"]["requestKey"], "--yes",
        )
        assert replay["newVersion"] == original["newVersion"]
        assert replay["audit"] == {**original["audit"], "replayed": True}
    with closing(bi_cli.open_connection(cli_path)) as connection:
        latest = list_dashboard_versions(connection, dashboard_key, limit=1)[0]
        assert latest["version"] == later_version["version"]
    try:
        run_parsed_cli(
            "restore-dashboard-version", "--dashboard", dashboard_key, "--version-id", str(version_two_id),
            "--request-key", "cli-dashboard-restore", "--yes",
        )
        raise AssertionError("restore-dashboard-version must reject a reused request key with different intent")
    except bi_cli.CliError as error:
        assert "requestKey" in str(error)
    with closing(bi_cli.open_connection(cli_path)) as connection:
        title_before_failed_restore = connection.execute(
            'SELECT "标题" FROM "仪表盘模块" WHERE "模块键" = ?', (widget_key,),
        ).fetchone()[0]
        version_count_before_failure = len(list_dashboard_versions(connection, dashboard_key))
    install_audit_failure("fail_cli_restore_audit", "cli-restore-audit-failure")
    try:
        run_parsed_cli(
            "restore-dashboard-version", "--dashboard", dashboard_key, "--version-id", str(version_two_id),
            "--request-key", "cli-restore-audit-failure", "--yes",
        )
        raise AssertionError("restore-dashboard-version must roll back when audit insertion fails")
    except duckdb.ConstraintException:
        pass
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute(
            'SELECT "标题" FROM "仪表盘模块" WHERE "模块键" = ?', (widget_key,),
        ).fetchone()[0] == title_before_failed_restore
        assert len(list_dashboard_versions(connection, dashboard_key)) == version_count_before_failure
    remove_audit_failure("fail_cli_restore_audit")

    disposable_dashboard = "cli-verified-dashboard-delete"
    copied = run_parsed_cli(
        "copy-dashboard", dashboard_key, "--id", disposable_dashboard, "--name", "待删除副本",
        "--request-key", "cli-dashboard-delete-fixture",
    )
    assert copied["widgets"] > 0
    replay_copy = run_parsed_cli(
        "copy-dashboard", dashboard_key, "--id", disposable_dashboard, "--name", "待删除副本",
        "--request-key", "cli-dashboard-delete-fixture",
    )
    assert replay_copy == {**copied, "audit": {**copied["audit"], "replayed": True}}

    # A legacy rule without an ID is visible as stale but cannot be removed by ID.
    orphan = {"sourceTableKey": orders["tableKey"], "field": "legacy_missing_column", "value": "raw"}
    append_dashboard_filter_fixtures(disposable_dashboard, orphan)
    scope_args = ("--dashboard", disposable_dashboard, "--table", orders["tableKey"], "--yes")
    stale = run_parsed_cli("remove-stale-filters", *scope_args, "--request-key", "cli-orphan-stale")
    assert any(item["id"] == "" and item["field"] == orphan["field"] for item in stale["removedFilters"])
    cleared = run_parsed_cli("clear-filters", *scope_args, "--scope", "stale", "--request-key", "cli-orphan-clear")
    assert cleared["removedFilters"] == []
    assert orphan in read_dashboard_filters(disposable_dashboard)
    with closing(bi_cli.open_connection(cli_path)) as connection:
        record_dashboard_version(connection, disposable_dashboard, source="regression")
        retained_history = list_dashboard_versions(connection, disposable_dashboard)
        assert retained_history
        connection.commit()
    remove_options = ("remove-dashboard", disposable_dashboard, "--yes", "--request-key", "cli-dashboard-delete")
    deleted = run_parsed_cli(*remove_options)
    assert deleted["removedDashboard"] == disposable_dashboard and deleted["name"] == "待删除副本"
    assert run_parsed_cli(*remove_options)["audit"] == {**deleted["audit"], "replayed": True}
    with closing(bi_cli.open_connection(cli_path)) as connection:
        assert connection.execute(
            'SELECT 1 FROM "仪表盘配置" WHERE "配置键" = ?', (disposable_dashboard,),
        ).fetchone() is None
        assert connection.execute(
            'SELECT 1 FROM "仪表盘模块" WHERE "仪表盘键" = ?', (disposable_dashboard,),
        ).fetchone() is None
        assert connection.execute('SELECT 1 FROM "仪表盘模块" WHERE "模块键" = ?', (widget_key,)).fetchone()
        # Deletion retains the original signed rows but detaches them from active history.
        rows = connection.execute(
            'SELECT "id", "版本号", "配置签名" FROM "仪表盘版本" WHERE "仪表盘键" = ? ORDER BY "版本号" DESC',
            (disposable_dashboard,),
        ).fetchall()
        assert [tuple(row) for row in rows] == [(v["id"], v["version"], v["signature"]) for v in retained_history]
        assert list_dashboard_versions(connection, disposable_dashboard) == []

    audited_cli_commands = {
        "command_rename_source",
        "command_delete_source",
        "command_set_field_config",
        "command_infer_semantics",
        "command_set_semantic",
        "command_infer_metrics",
        "command_add_calculated_field",
        "command_prune_ai_metadata",
        "command_add_metric",
        "command_recommend_indexes",
        "command_create_index",
        "command_save_connector",
        "command_remove_connector",
        "command_sync_connector",
        "command_add_relationship",
        "command_remove_relationship",
        "command_apply_config",
        "command_set_import_policy",
        "command_remove_import_job",
        "command_import_file",
        "command_copy_view",
        "command_add_dashboard",
        "command_copy_dashboard",
        "command_rename_dashboard",
        "command_retarget_dashboard_widgets",
        "command_remove_dashboard",
        "command_add_filter",
        "command_set_filter",
        "command_remove_filter",
        "command_remove_stale_filters",
        "command_clear_filters",
        "command_link_relationship_widgets",
        "command_add_recommended_widgets",
        "command_add_widget",
        "command_add_relationship_widget",
        "command_set_widget",
        "command_copy_widget",
        "command_remove_widget",
        "command_restore_dashboard_version",
    }
    cli_tree = ast.parse((project_root / "bi_cli.py").read_text(encoding="utf-8"))
    command_nodes = {
        node.name: node
        for node in ast.walk(cli_tree)
        if isinstance(node, ast.FunctionDef) and node.name in audited_cli_commands
    }
    assert set(command_nodes) == audited_cli_commands
    for name, node in command_nodes.items():
        calls = [item for item in ast.walk(node) if isinstance(item, ast.Call)]
        assert any(isinstance(call.func, ast.Name) and call.func.id == "cli_audited_mutation" for call in calls), name
        assert not any(isinstance(call.func, ast.Attribute) and call.func.attr == "commit" for call in calls), name

    # Check the effective command bindings, including both audit-key spellings.
    dashboard_commands = {
        "copy-view": bi_cli.command_copy_view,
        "restore-dashboard-version": bi_cli.command_restore_dashboard_version,
        "add-dashboard": bi_cli.command_add_dashboard,
        "copy-dashboard": bi_cli.command_copy_dashboard,
        "rename-dashboard": bi_cli.command_rename_dashboard,
        "retarget-dashboard-widgets": bi_cli.command_retarget_dashboard_widgets,
        "remove-dashboard": bi_cli.command_remove_dashboard,
        "add-filter": bi_cli.command_add_filter,
        "set-filter": bi_cli.command_set_filter,
        "remove-filter": bi_cli.command_remove_filter,
        "remove-stale-filters": bi_cli.command_remove_stale_filters,
        "clear-filters": bi_cli.command_clear_filters,
        "link-relationship-widgets": bi_cli.command_link_relationship_widgets,
        "add-recommended-widgets": bi_cli.command_add_recommended_widgets,
        "add-widget": bi_cli.command_add_widget,
        "add-relationship-widget": bi_cli.command_add_relationship_widget,
        "set-widget": bi_cli.command_set_widget,
        "copy-widget": bi_cli.command_copy_widget,
        "remove-widget": bi_cli.command_remove_widget,
    }
    commands = bi_cli.build_parser()._subparsers._group_actions[0].choices
    for name, handler in dashboard_commands.items():
        command = commands[name]
        assert command.get_default("func") is handler, name
        key = command._option_string_actions["--request-key"]
        assert key is command._option_string_actions["--request-id"], name
        assert key.dest == "request_key" and key.default == "", name

    audited_http_handlers = {
        "apply_config_export",
        "update_douyin_auth",
        "delete_import_job_log",
        "sync_douyin_talent_map",
        "sync_connector",
    }
    server_tree = ast.parse((project_root / "dashboard_server.py").read_text(encoding="utf-8"))
    server_nodes = list(ast.walk(server_tree))
    direct_static_export_owners = {
        "refresh_committed_workspace_payload",
        "_run_persistent_import_job_owned",  # Persists refresh warnings in the durable import job.
        "send_committed_settings_receipt",  # Can send a partial response with redacted warnings.
        "update_theme_palette",  # A write failure still participates in the transaction.
        "apply_config_export",  # Exports its complete receipt before invalidating the workspace cache.
    }
    allowed_export_references = {
        reference
        for node in server_nodes
        if isinstance(node, ast.FunctionDef) and node.name in direct_static_export_owners
        for reference in ast.walk(node)
    }
    writer_names = {"write_payload_files"} | {
        alias.asname
        for node in server_nodes if isinstance(node, ast.ImportFrom)
        for alias in node.names if alias.name == "write_payload_files" and alias.asname
    }
    unexpected_static_exports = [
        node.lineno for node in server_nodes if node not in allowed_export_references and (
            (isinstance(node, ast.Name) and node.id in writer_names)
            or (isinstance(node, ast.Attribute) and node.attr == "write_payload_files")
        )
    ]
    assert not unexpected_static_exports, (
        "Use refresh_committed_workspace_payload for optional export after commit. "
        f"Direct static writer references: {sorted(unexpected_static_exports)}"
    )
    handler_nodes = {
        node.name: node
        for node in server_nodes
        if isinstance(node, ast.FunctionDef) and node.name in audited_http_handlers
    }
    assert set(handler_nodes) == audited_http_handlers
    for name, node in handler_nodes.items():
        calls = [item for item in ast.walk(node) if isinstance(item, ast.Call)]
        assert any(
            isinstance(call.func, ast.Attribute) and call.func.attr == "audit_event_spec"
            for call in calls
        ), name
        assert any(
            (isinstance(call.func, ast.Name) and call.func.id == "run_audited_mutation")
            or (isinstance(call.func, ast.Attribute) and call.func.attr == "commit_audited_mutation")
            for call in calls
        ), name

    import_worker = next(
        node for node in server_tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_run_persistent_import_job_owned"
    )
    worker_calls = {
        call.func.id: call
        for call in ast.walk(import_worker)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        and call.func.id in {"AuditEventSpec", "execute_staged_import", "run_audited_mutation"}
    }
    audit_arguments = {keyword.arg for keyword in worker_calls["AuditEventSpec"].keywords}
    assert {"user_workspace_key", "workspace_key", "request_key"}.issubset(audit_arguments)
    assert [ast.unparse(arg) for arg in worker_calls["run_audited_mutation"].args] == [
        "connection", "audit_spec", "mutation",
    ]
    staged_import = worker_calls["execute_staged_import"]
    assert ast.unparse(staged_import.args[0]) == "target"
    assert ast.unparse(next(keyword.value for keyword in staged_import.keywords if keyword.arg == "request_key")) == (
        "audit_spec.request_key"
    )

    bridge_tree = ast.parse((project_root / "douyin_bridge.py").read_text(encoding="utf-8"))
    save_cookie_node = next(
        node for node in bridge_tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "save_douyin_cookie"
    )
    assert not any(
        isinstance(call.func, ast.Attribute) and call.func.attr == "commit"
        for call in ast.walk(save_cookie_node)
        if isinstance(call, ast.Call)
    )

with tempfile.TemporaryDirectory(prefix="abcd-product-hardening-duckdb-", dir=temporary_root) as temporary:
    duckdb_path = Path(temporary) / "workspace.duckdb"
    load_duckdb(project_root).connect(str(duckdb_path)).close()
    descriptor = WorkspaceStorageDescriptor("duckdb", duckdb_path, "user-main", "duckdb-audit")
    with workspace_database(descriptor, purpose="write", project_root=project_root) as connection:
        connection.execute('CREATE TABLE "业务写入" ("值" VARCHAR)')
        connection.commit()
        spec = AuditEventSpec(
            request_key="duckdb-audit-success",
            user_workspace_key="user-main",
            workspace_key="duckdb-audit",
            actor="regression-owner",
            role="owner",
            source="regression",
            object_type="table",
            object_key="业务写入",
            action="insert",
            details={"rows": 1},
        )
        outcome = run_audited_mutation(
            connection,
            spec,
            lambda target: target.execute('INSERT INTO "业务写入" VALUES (?)', ("ok",)).rowcount,
        )
        connection.commit()
        assert outcome.replayed is False
        assert connection.execute('SELECT COUNT(*) FROM "业务写入"').fetchone()[0] == 1
        replay = run_audited_mutation(connection, spec, lambda _target: (_ for _ in ()).throw(AssertionError()))
        connection.commit()
        assert replay.replayed is True

        failed_spec = AuditEventSpec(
            request_key="duckdb-audit-failure",
            user_workspace_key="user-main",
            workspace_key="duckdb-audit",
            actor="regression-owner",
            role="owner",
            source="regression",
            object_type="table",
            object_key="业务写入",
            action="insert",
            details={"rows": 1},
        )
        try:
            def fail_after_write(target):
                target.execute('INSERT INTO "业务写入" VALUES (?)', ("rollback",))
                raise RuntimeError("regression rollback")
            run_audited_mutation(connection, failed_spec, fail_after_write)
            raise AssertionError("DuckDB audited mutation failure must propagate")
        except RuntimeError as error:
            assert str(error) == "regression rollback"
        assert connection.execute('SELECT COUNT(*) FROM "业务写入"').fetchone()[0] == 1
        assert not any(event["requestKey"] == "duckdb-audit-failure" for event in list_audit_events(connection))

print("product hardening storage regression: ok")

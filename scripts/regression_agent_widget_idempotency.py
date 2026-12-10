"""Shared Agent Action contract: WebAgent proposals and CLIAgent execution must stay idempotent."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bi_cli  # noqa: E402
from analysis_planner import is_semantic_data_action, replace_duplicate_agent_widget_actions  # noqa: E402
from dashboard_schema import ensure_dashboard_tables, insert_dashboard_config, insert_dashboard_widget  # noqa: E402
from dashboard_widget_catalog import existing_dashboard_widgets, normalize_widget_filters  # noqa: E402
from sqlite_helpers import quote_identifier  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor, load_duckdb  # noqa: E402
from workspace_database import connect_workspace_database  # noqa: E402
from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE  # noqa: E402


def assert_retarget_source_reads(directory: Path) -> None:
    from argparse import Namespace
    from unittest.mock import patch

    for name, target, expected_measures, role_reads in (
        ("stable", "retarget_source", ["amount", "amount"], 1),
        ("widget-table", DASHBOARD_WIDGET_TABLE, ["标题", "启用"], 2),
    ):
        path = directory / f"retarget-{name}.duckdb"
        load_duckdb(ROOT).connect(str(path)).close()
        descriptor = WorkspaceStorageDescriptor("duckdb", path, "local-db", bi_cli.cli_local_database_key(path))

        def open_fixture(db_path: Path):
            assert db_path == path
            return connect_workspace_database(descriptor, project_root=ROOT, purpose="regression-retarget-widgets")

        with closing(open_fixture(path)) as connection:
            ensure_dashboard_tables(connection)
            connection.execute('CREATE TABLE retarget_source (id BIGINT, amount BIGINT)')
            connection.execute('INSERT INTO retarget_source VALUES (1, 25), (2, 16)')
            insert_dashboard_config(connection, "retarget", "{}", "", created_by="manual", agent_managed=0)
            for index in (0, 1):
                config = json.dumps({"aggregation": "sum", "measure": "old_measure"})
                insert_dashboard_widget(connection, ("retarget", f"retarget-{index}", str(100 + index), "metric",
                                                     "old_source", config, 1, index, "", ""))
            connection.commit()

        with (
            patch.object(bi_cli, "open_connection", side_effect=open_fixture),
            patch.object(bi_cli, "print_payload") as emit,
            patch.object(bi_cli, "table_data_columns", wraps=bi_cli.table_data_columns) as raw_columns,
            patch.object(bi_cli, "analysis_field_names", wraps=bi_cli.analysis_field_names) as analysis_columns,
            patch.object(bi_cli, "infer_table_field_roles", wraps=bi_cli.infer_table_field_roles) as roles,
        ):
            bi_cli.command_retarget_dashboard_widgets(Namespace(
                db=path, dashboard_id="retarget", table=target, request_key="fixture-retarget", json=True,
            ))
        result = emit.call_args.args[0]
        assert [item["fieldChanges"]["measureAfter"] for item in result["retargetedWidgets"]] == expected_measures
        assert raw_columns.call_count == 1 and analysis_columns.call_count == roles.call_count == role_reads


def main() -> None:
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-widget-idempotency-", dir=temp_root) as temp_dir:
        db_path = Path(temp_dir) / "test.duckdb"
        load_duckdb(ROOT).connect(str(db_path)).close()

        with closing(bi_cli.open_connection(db_path)) as connection:
            # The regression owns its fixture. A user's current default dashboard may
            # legitimately be empty, so never require production metadata to contain
            # a particular chart merely to exercise duplicate-action idempotency.
            timestamp = datetime.now().isoformat(timespec="seconds")
            fixture_table = "agent_widget_idempotency_fixture"
            fixture_widget = "agent_widget_idempotency_baseline"
            ensure_dashboard_tables(connection)
            connection.execute(
                'CREATE TABLE recommendation_dates ("日期" DATE, "类别" VARCHAR, "数量" BIGINT)'
            )
            connection.execute(
                "INSERT INTO recommendation_dates VALUES "
                "(DATE '2026-11-01', ' ', 0), (DATE '2026-11-01', '', 1), "
                "(DATE '2026-11-02', '甲', 1), (NULL, NULL, NULL)"
            )
            recommended = bi_cli.build_widget_recommendation_payload(connection, "recommendation_dates", 8)
            summaries = {
                item["field"]: item["distinctCountCapped"]
                for item in recommended["fields"]["dimensionSummaries"]
            }
            assert summaries == {"日期": 2, "类别": 2}
            assert recommended["fields"]["dateDimensions"] == ["日期"]
            assert bi_cli.capped_distinct_count(connection, "recommendation_dates", "数量") == 2
            assert bi_cli.capped_distinct_count(connection, "recommendation_dates", "类别", 1) == 1
            connection.execute(
                f'CREATE TABLE IF NOT EXISTS {quote_identifier(fixture_table)} '
                '("category" TEXT, "amount" REAL)'
            )
            connection.execute(
                f'INSERT INTO {quote_identifier(DASHBOARD_CONFIG_TABLE)} '
                '("配置键", "配置JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?) '
                'ON CONFLICT("配置键") DO UPDATE SET "配置JSON" = excluded."配置JSON", '
                '"更新时间" = excluded."更新时间"',
                ("default", json.dumps({"schemaVersion": 1, "name": "幂等回归看板", "sort": 10, "filters": []}), timestamp, timestamp),
            )
            connection.execute(
                f'DELETE FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
                (fixture_widget,),
            )
            connection.execute(
                f'INSERT INTO {quote_identifier(DASHBOARD_WIDGET_TABLE)} '
                '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间") '
                'VALUES (?, ?, ?, ?, ?, ?, 1, 10, ?, ?)',
                (
                    "default",
                    fixture_widget,
                    "幂等回归饼图",
                    "pie",
                    fixture_table,
                    json.dumps({"dimension": "category", "aggregation": "count", "filters": []}),
                    timestamp,
                    timestamp,
                ),
            )
            connection.commit()
            widgets = existing_dashboard_widgets(connection, "default")
            baseline = next((widget for widget in widgets if widget["widgetId"] == fixture_widget), None)
            if not baseline:
                raise AssertionError("Failed to create the isolated baseline widget fixture")
            row = connection.execute(
                f'SELECT "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" = ?',
                (baseline["widgetId"],),
            ).fetchone()
            config = json.loads(row["配置JSON"] or "{}")
            before_count = bi_cli.dashboard_widget_count(connection, "default")

            commands = [{
                "purpose": "insert duplicate",
                "command": "python bi_cli.py --json add-widget",
                "writes": True,
                "destructive": False,
                "requiresConfirmation": True,
                "action": {
                    "kind": "insert-widget",
                    "dashboardKey": "default",
                    "widgetType": baseline["type"],
                    "tableKey": baseline["tableKey"],
                    "dimension": config.get("dimension", ""),
                    "measure": config.get("measure", ""),
                    "aggregation": config.get("aggregation", "count"),
                    "metricFormulaText": config.get("metricFormulaText", ""),
                    "filters": config.get("filters", []),
                },
            }]
            notes: list[str] = []
            replace_duplicate_agent_widget_actions(connection, commands, notes)
            action = commands[0].get("action", {})
            assert action.get("kind") == "open-dashboard", commands
            assert action.get("widgetId") == baseline["widgetId"], commands
            assert action.get("duplicateAction", {}).get("allowDuplicates") is True, commands
            assert is_semantic_data_action(commands[0]), commands
            assert notes and "不重复创建" in notes[0], notes

        args = [
            sys.executable,
            str(ROOT / "bi_cli.py"),
            "--db",
            str(db_path),
            "--json",
            "add-widget",
            "--dashboard",
            "default",
            "--type",
            baseline["type"],
            "--table",
            baseline["tableKey"],
            "--title",
            "semantic duplicate test",
            "--dimension",
            str(config.get("dimension", "")),
            "--agg",
            str(config.get("aggregation", "count")),
        ]
        if config.get("measure") and config.get("aggregation") != "count":
            args.extend(["--measure", str(config["measure"])])
        for item in normalize_widget_filters(config.get("filters")):
            args.extend(["--filter", f"{item['field']}:{item['operator']}:{item['value']}"])

        subprocess_env = {
            **os.environ,
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
        blocked = subprocess.run(
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=subprocess_env,
        )
        assert blocked.returncode != 0, blocked.stdout
        assert "--allow-duplicates" in blocked.stderr, blocked.stderr

        allowed = subprocess.run(
            [*args, "--allow-duplicates"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=subprocess_env,
        )
        assert allowed.returncode == 0, allowed.stderr
        with closing(bi_cli.open_connection(db_path)) as connection:
            after_count = bi_cli.dashboard_widget_count(connection, "default")
        assert after_count == before_count + 1, (before_count, after_count)
        assert_retarget_source_reads(Path(temp_dir))

        print(json.dumps({
            "ok": True,
            "baselineWidgetId": baseline["widgetId"],
            "blockedDuplicate": True,
            "explicitDuplicateAdded": True,
            "aiAction": "open-dashboard",
        }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

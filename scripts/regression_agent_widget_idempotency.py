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
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bi_cli  # noqa: E402
from analysis_planner import is_semantic_data_action, replace_duplicate_agent_widget_actions  # noqa: E402
from dashboard_schema import ensure_dashboard_tables, insert_dashboard_config, insert_dashboard_widget  # noqa: E402
from dashboard_widget_catalog import existing_dashboard_widgets, normalize_widget_filters  # noqa: E402
from product_hardening import DASHBOARD_VERSION_TABLE, dashboard_snapshot  # noqa: E402
from sqlite_helpers import quote_identifier  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor, load_duckdb  # noqa: E402
from web_agent.application_service import capture_web_agent_confirmation_high_water  # noqa: E402
from workspace_bootstrap import create_empty_workspace_database  # noqa: E402
from workspace_database import connect_workspace_database  # noqa: E402
from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE  # noqa: E402


def assert_recommendation_reads(database: Path) -> None:
    args = bi_cli.build_parser().parse_args([
        "add-recommended-widgets", "--table", "recommendation_dates", "--limit", "8",
    ])
    args.db = database
    with (
        patch.object(bi_cli, "print_payload") as emit,
        patch.object(bi_cli, "table_data_columns", wraps=bi_cli.table_data_columns) as columns,
        patch.object(bi_cli, "analysis_field_names", wraps=bi_cli.analysis_field_names) as metric_columns,
        patch.object(bi_cli, "infer_table_field_roles", wraps=bi_cli.infer_table_field_roles) as roles,
        patch.object(bi_cli, "load_navigation", wraps=bi_cli.load_navigation) as navigation,
    ):
        bi_cli.command_add_recommended_widgets(args)
    result = emit.call_args.args[0]
    assert result["dryRun"]
    assert [item["title"] for item in result["plannedWidgets"]] == [
        "记录数", "数量 汇总", "日期 数量趋势", "类别 数量排行", "类别 数量构成", "类别 筛选器",
        "recommendation_dates 明细",
    ]
    assert columns.call_count == metric_columns.call_count == roles.call_count == navigation.call_count == 1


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


def check_dashboard_versions(database: Path, table: str, env: dict[str, str]) -> None:
    key = "cli-versions"

    def cli(*command):
        result = subprocess.run(
            [sys.executable, str(ROOT / "bi_cli.py"), "--db", str(database), "--json", *command],
            cwd=ROOT, capture_output=True, encoding="utf-8", env=env, timeout=45,
        )
        assert result.returncode == 0, (command, result.stderr)
        return json.loads(result.stdout)

    def check_version(number, request_key, dashboard=key):
        with closing(bi_cli.open_connection(database)) as connection:
            versions = connection.execute(
                f'SELECT * FROM "{DASHBOARD_VERSION_TABLE}" WHERE "仪表盘键" = ? ORDER BY "版本号"', (dashboard,),
            ).fetchall()
            assert len(versions) == number, (number, len(versions), request_key)
            latest = versions[-1]
            assert latest["来源"] == "cli" and latest["操作记录键"] == request_key
            snapshot = dashboard_snapshot(connection, dashboard)
            assert json.loads(latest["配置快照JSON"]) == snapshot
            assert snapshot["config"]["canvasWidthMode"] == "stretch"
            return snapshot

    create = ["add-dashboard", "--id", key, "--name", "CLI 版本基线", "--request-key", "cli-create"]
    args = bi_cli.build_parser().parse_args(create)
    args.db = database
    with patch.object(bi_cli, "record_dashboard_version", side_effect=RuntimeError("模拟版本保存失败")):
        try:
            bi_cli.command_add_dashboard(args)
        except RuntimeError as error:
            assert str(error) == "模拟版本保存失败"
        else:
            raise AssertionError("保存版本失败必须一并撤销看板与审计")
    with closing(bi_cli.open_connection(database)) as connection:
        assert not bi_cli.dashboard_exists(connection, key)
    assert not cli(*create)["audit"]["replayed"]
    assert check_version(1, "cli-create")["widgets"] == []
    append = ["add-recommended-widgets", "--dashboard", key, "--table", table, "--limit", "2"]
    assert cli(*append, "--request-key", "cli-append")["dryRun"]
    check_version(1, "cli-create")
    assert cli(*append, "--request-key", "cli-append", "--yes")["addedCount"] == 2
    baseline = check_version(2, "cli-append")
    assert len(baseline["widgets"]) == 2
    with closing(bi_cli.open_connection(database)) as connection:
        binding = capture_web_agent_confirmation_high_water(
            connection, {
                "id": "web-action-cli-baseline", "kind": "insert-widget", "dashboardKey": key, "tableKey": table,
                "widgetType": "metric", "title": "订单数", "aggregation": "count",
            },
            action_key="cli-baseline", user_workspace_key="local-db",
            workspace_key=bi_cli.cli_local_database_key(database), actor="local-owner", role="owner",
        )
        assert binding["dashboardBaseline"]["version"] == 2
        assert len(binding["dashboardEffectBaseline"]["widgets"]) == 2
    assert cli(*append, "--request-key", "cli-append", "--yes")["audit"]["replayed"]
    assert check_version(2, "cli-append") == baseline
    assert cli(*append, "--request-key", "cli-duplicate", "--yes")["addedCount"] == 0
    assert check_version(2, "cli-append") == baseline

    widget = baseline["widgets"][0]["模块键"]
    cli("set-widget", widget, "--title", "改名", "--request-key", "cli-edit")
    assert check_version(3, "cli-edit")["widgets"][0]["标题"] == "改名"
    cli("add-filter", "--dashboard", key, "--id", "category", "--table", table,
        "--field", "category", "--value", "A", "--request-key", "cli-filter")
    assert check_version(4, "cli-filter")["config"]["filters"][0]["value"] == "A"
    cli("remove-filter", "category", "--dashboard", key, "--yes", "--request-key", "cli-clear")
    assert check_version(5, "cli-clear")["config"]["filters"] == []

    target = "cli-target"
    cli("add-dashboard", "--id", target, "--name", "目标看板", "--request-key", "cli-target")
    cli("copy-widget", widget, "--dashboard", target, "--id", "cli-copy", "--request-key", "cli-copy")
    assert check_version(2, "cli-copy", target)["widgets"][0]["模块键"] == "cli-copy"
    cli("remove-widget", "cli-copy", "--yes", "--request-key", "cli-delete")
    assert check_version(3, "cli-delete", target)["widgets"] == []
    check_version(5, "cli-clear")

    # 单组件换源保留自定义标题和旧筛选，整页改绑清理失效字段并重新生成标题。
    cli("add-widget", "--dashboard", target, "--id", "category-bar", "--type", "bar", "--table", table,
        "--dimension", "category", "--agg", "count", "--filter", "category:equals:A", "--request-key", "cli-bar")
    assert check_version(4, "cli-bar", target)["widgets"][0]["标题"] == "category 分布"
    cli("set-widget", "category-bar", "--table", "recommendation_dates", "--measure", "数量", "--agg", "sum",
        "--title", "自定义排行", "--request-key", "cli-switch")
    changed = check_version(5, "cli-switch", target)["widgets"][0]
    config = json.loads(changed["配置JSON"])
    assert changed["标题"] == "自定义排行" and config["filters"][0]["field"] == "category"
    assert (config["dimension"], config["measure"], config["aggregation"]) == ("类别", "数量", "sum")
    result = cli("retarget-dashboard-widgets", target, "--table", "recommendation_dates", "--request-key", "cli-bulk")
    assert result["retargetedWidgets"][0]["fieldChanges"]["removedFilters"] == ["category"]
    rebound = check_version(6, "cli-bulk", target)["widgets"][0]
    assert rebound["标题"] == "类别 数量排行" and json.loads(rebound["配置JSON"])["filters"] == []


def main() -> None:
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-widget-idempotency-", dir=temp_root) as temp_dir:
        db_path = Path(temp_dir) / "test.duckdb"
        create_empty_workspace_database(WorkspaceStorageDescriptor(
            "duckdb", db_path, "local-db", bi_cli.cli_local_database_key(db_path),
        ))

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
            metric, line = recommended["recommendations"][1:3]
            assert metric["valueFormat"] == line["valueFormat"] == "auto"
            assert metric["command"].endswith("--value-format auto") and "--value-format" not in line["command"]
            assert bi_cli.capped_distinct_count(connection, "recommendation_dates", "数量") == 2
            assert bi_cli.capped_distinct_count(connection, "recommendation_dates", "类别", 1) == 1
            connection.execute(
                f'CREATE TABLE IF NOT EXISTS {quote_identifier(fixture_table)} '
                '("category" TEXT, "amount" REAL)'
            )
            connection.execute(f"INSERT INTO {quote_identifier(fixture_table)} VALUES ('A', 10), ('B', 20), ('A', 30)")
            connection.execute(
                'INSERT INTO "应用导航" ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间") '
                "VALUES ('fixture', '订单', 'table', ?, 10, ?, ?)", (fixture_table, timestamp, timestamp),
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
        assert_recommendation_reads(db_path)
        assert_retarget_source_reads(Path(temp_dir))
        check_dashboard_versions(db_path, fixture_table, subprocess_env)

        print(json.dumps({
            "ok": True,
            "baselineWidgetId": baseline["widgetId"],
            "blockedDuplicate": True,
            "explicitDuplicateAdded": True,
            "cliDashboardVersions": True,
            "aiAction": "open-dashboard",
        }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

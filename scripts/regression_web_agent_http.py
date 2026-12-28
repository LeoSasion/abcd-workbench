from __future__ import annotations

import gc
import json
import sys
import tempfile
import threading
import time
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.lib.regression_fixtures import create_regression_database

import bi_cli  # noqa: E402
import dashboard_server  # noqa: E402
import product_hardening as product_hardening_module  # noqa: E402
import storage_engine as storage_engine_module  # noqa: E402
import workspace_registry as workspace_registry_module  # noqa: E402
from runtime_dependencies import load_duckdb  # noqa: E402
from web_agent.application_service import (  # noqa: E402
    ACTION_VERIFICATION_SCHEMA,
    _recommendation_set_digest,
    build_confirmation_prompt,
    capture_web_agent_confirmation_high_water,
    execute_web_agent_workflow_step,
    persist_web_agent_execution_grant,
    verify_web_agent_action_result,
)
from web_agent.runs import WebAgentRunStore, create_run  # noqa: E402
from operation_runtime import (  # noqa: E402
    OperationTimedOut,
    TaskHandlerDefinition,
    TaskHandlerRegistry,
    TaskSpec,
    ThreadBackend,
)
from product_hardening import AUDIT_EVENT_TABLE, DASHBOARD_VERSION_TABLE, record_audit_event, record_dashboard_version  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor  # noqa: E402
from workspace_database import connect_workspace_database, database_index_exists  # noqa: E402
from workspace_operation_lock import workspace_operation_lifecycle  # noqa: E402
from workspace_registry import (  # noqa: E402
    DEFAULT_USER_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_KEY,
    load_workspace_registry,
)
from analysis_definition import attach_analysis_context_to_commands, build_analysis_receipt, compile_analysis_definition  # noqa: E402
from dashboard_schema import ensure_dashboard_tables  # noqa: E402
from web_agent.action_catalog import normalize_recommended_commands, validate_web_agent_action  # noqa: E402
from web_agent.context import build_web_agent_context_receipt  # noqa: E402
from web_agent.domain_packs import WebAgentDomainPackScope, require_web_agent_domain_pack  # noqa: E402
from web_agent.workflow import apply_web_agent_result, confirm_match, new_workflow  # noqa: E402
from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE, TABLE_VIEW_TABLE  # noqa: E402


AGENT_RUN_FIELDS = {
    "runKey", "sessionKey", "workflowKey", "requestId", "kind", "status", "stage", "progress",
    "title", "currentStep", "request", "result", "error", "cancelRequested", "lastSequence",
    "createdAt", "startedAt", "updatedAt", "finishedAt",
}
AGENT_COMMAND_FIELDS = {
    "purpose", "command", "writes", "destructive", "requiresConfirmation",
    "risk", "executable", "executionMode",
}


CONTROLLED_DUCKDB = load_duckdb(ROOT)
dashboard_server.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
storage_engine_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
workspace_registry_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB


def open_business_database(database_path: Path):
    return connect_workspace_database(
        WorkspaceStorageDescriptor("duckdb", database_path, "user-main", "main"),
        purpose="web-agent-http-regression",
        project_root=ROOT,
    )


def assert_agent_run_contract(run: dict) -> None:
    assert AGENT_RUN_FIELDS.issubset(run), run


def assert_agent_command_contract(command: dict) -> None:
    assert AGENT_COMMAND_FIELDS.issubset(command), command
    if command["executable"]:
        assert isinstance(command.get("action"), dict) and command["action"].get("kind"), command
        policy = validate_web_agent_action(command["action"])
        assert command["risk"] == policy.risk, command
        assert command["writes"] is policy.writes, command
        assert command["destructive"] is policy.destructive, command
        assert command["requiresConfirmation"] is policy.requires_confirmation, command
    else:
        assert not command.get("action"), command


scope_confirmation_prompt = build_confirmation_prompt(
    "在售后状态分析看板做退款成功商品数排行榜",
    {
        "matched": {
            "businessScopeCandidates": [{
                "key": "refund_success_scope",
                "label": "退款成功订单",
                "filters": [{"field": "售后状态", "operator": "equals", "value": "退款成功"}],
            }],
        },
    },
    {"businessScopeKey": "refund_success_scope"},
)
assert "业务口径确认：退款成功订单（售后状态=退款成功）" in scope_confirmation_prompt


def request_json(
    base_url: str,
    method: str,
    path: str,
    payload: dict | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    request_headers = {
        "Content-Type": "application/json",
        "X-BI-User-Workspace-Key": "user-main",
        "X-BI-Workspace-Key": "main",
    }
    request_headers.update(headers or {})
    request = Request(
        f"{base_url}{path}",
        data=json.dumps(payload or {}).encode("utf-8") if method != "GET" else None,
        headers=request_headers,
        method=method,
    )
    try:
        with urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


def assert_metric_formula_edits(base_url: str) -> None:
    """Two editors, stable defaults, deletion/recreation and exact audit replays."""
    def submit(body, *, key="", expected=200, table="table_1"):
        status, result = request_json(
            base_url, "POST", f"/api/metric-formulas/{table}", body,
            headers={"X-BI-Request-Key": key} if key else {},
        )
        assert status == expected, (status, result.get("error"))
        if expected == 409:
            assert result["committed"] is False and result["code"] == "METRIC_EDIT_CONFLICT", result
        return result

    definition = {
        "name": "并发金额", "formulaText": "SUM([金额])", "timeField": "状态",
        "format": {"type": "number", "digits": 3}, "description": "保留说明",
        "filters": [{"field": "状态", "operator": "equals", "value": "有效"}],
    }
    created = submit({"metric": definition})
    key = created["savedMetricFormula"]["metricKey"]
    original = next(item for item in created["config"]["metricDefinitions"] if item["metricKey"] == key)
    first = original["metricRevision"]
    assert first and created["savedMetricFormula"]["metricRevision"] == first
    submit({"metric": {**definition, "filters": []}}, expected=409)
    other = submit({"metric": {**definition, "name": "并发金额 副本"}})["savedMetricFormula"]
    assert other["metricKey"] != key
    item = {"metricKey": key, "formulaText": definition["formulaText"], "name": definition["name"]}
    edit = {"metric": {**item, "filters": []}, "expectedMetricRevision": first}
    delete = {"action": "delete", "metricKey": key}
    for request in ({"metric": item}, delete):
        submit(request, expected=409)
        for revision in (None, "", other["metricRevision"]):
            submit({**request, "expectedMetricRevision": revision}, expected=409)
    submit(edit, expected=409, table="table_2")
    result = submit(edit, key="formula-edit-a")
    changed = result["savedMetricFormula"]
    current = changed["metricRevision"]
    assert current != first and changed["filters"] == []
    assert all(changed[field] == definition[field] for field in ("description", "timeField", "format"))
    again = submit(edit, key="formula-edit-a")
    assert again["audit"]["replayed"] and again["audit"]["eventKey"] == result["audit"]["eventKey"]
    assert again["unitValidation"] == result["unitValidation"]
    assert again["savedMetricFormula"]["metricRevision"] == current
    stale = {"metric": {**item, "name": "另一页修改"}, "expectedMetricRevision": first}
    status, collision = request_json(base_url, "POST", "/api/metric-formulas/table_1", stale,
                                     headers={"X-BI-Request-Key": "formula-edit-a"})
    assert status == 409 and collision["code"] == "AUDIT_REQUEST_CONFLICT" and not collision["committed"]
    submit(stale, expected=409)
    submit({**delete, "expectedMetricRevision": first}, expected=409)
    remove = {**delete, "expectedMetricRevision": current}
    submit(remove, key="formula-delete-a")
    assert submit(remove, key="formula-delete-a")["audit"]["replayed"]
    submit({**stale, "expectedMetricRevision": current}, expected=409)
    recreated = submit({"metric": definition})["savedMetricFormula"]
    assert recreated["metricKey"] == key and recreated["metricRevision"] != first
    submit(stale, expected=409)
    submit({**delete, "expectedMetricRevision": first}, expected=409)
    for target in (recreated, other):
        submit({"action": "delete", "metricKey": target["metricKey"], "expectedMetricRevision": target["metricRevision"]})


def assert_session_clear_commits_before_reply(
    base_url: str, project_root: Path, business_db: Path, session_key: str,
) -> None:
    route = "/api/web-agent/session"
    session_url = f"{route}?{urlencode({'sessionKey': session_key})}"
    status, before = request_json(base_url, "GET", session_url)
    assert status == 200 and before["agentSession"]["sessionKey"] == session_key, before

    with closing(open_business_database(business_db)) as setup:
        setup.execute("CREATE TABLE synthetic_session_clear_commit (id INTEGER PRIMARY KEY)")
        setup.commit()

    clear_session = dashboard_server.clear_web_agent_session
    send_json = dashboard_server._send_encoded_json
    sent_statuses = []

    def clear_with_commit_conflict(connection, key, **scope):
        assert key == session_key
        assert (scope["user_workspace_key"], scope["workspace_key"]) == ("user-main", "main")
        deleted = clear_session(connection, key, **scope)
        assert deleted == 1 and connection.in_transaction
        # DuckDB admits the inserts in separate transactions and rejects the later commit.
        connection.execute("INSERT INTO synthetic_session_clear_commit VALUES (1), (2)")
        with closing(open_business_database(business_db)) as competitor:
            competitor.execute("INSERT INTO synthetic_session_clear_commit VALUES (1)")
            competitor.commit()
        return deleted

    def observe_send(handler, data, status=200):
        if handler.command == "POST" and handler.path == route:
            sent_statuses.append(status)
        return send_json(handler, data, status)

    clear = {"action": "clear", "sessionKey": session_key}
    with (
        patch.object(dashboard_server, "clear_web_agent_session", clear_with_commit_conflict),
        patch.object(dashboard_server, "_send_encoded_json", observe_send),
    ):
        status, failure = request_json(base_url, "POST", route, clear)
        # The client can receive the first response before the request releases its operation lock.
        with workspace_operation_lifecycle(project_root, "user-main", "main"):
            pass
    assert (status, sent_statuses, failure.get("code")) == (500, [500], "WEB_AGENT_FAILED"), (
        status, sent_statuses, failure,
    )
    assert "duplicate key" in failure["error"].lower(), failure
    status, retained = request_json(base_url, "GET", session_url)
    assert status == 200 and retained["agentSession"] == before["agentSession"], retained
    status, cleared = request_json(base_url, "POST", route, clear)
    assert status == 200 and cleared == {"agentSession": None, "cleared": 1}, cleared
    status, after = request_json(base_url, "GET", session_url)
    assert status == 404 and after.get("code") == "SESSION_NOT_FOUND", after


def check_widget_relationship_effect(db) -> None:
    from web_agent.application_service import _confirmed_widget_effect, _persisted_widget_effect

    relationship = {
        "leftTableKey": "table_1", "rightTableKey": "table_2",
        "fieldMappings": [{"leftField": "id", "rightField": "id"}],
        "groupFields": [{"side": "left", "field": "状态"}],
        "measure": {"side": "left", "field": "金额"}, "aggregation": "sum", "minimumGroupCount": 2,
    }
    confirmed = _confirmed_widget_effect(db, {"widgetType": "bar", "relationship": relationship})

    def saved(**changes):
        row = {"配置JSON": json.dumps({"relationship": {**relationship, **changes}})}
        return _persisted_widget_effect(db, row)["config"]["relationship"]

    expected = confirmed["config"]["relationship"]
    assert saved() == expected
    assert saved(minimumGroupCount=1) != expected
    assert saved(groupFields=[{"side": "right", "field": "状态"}]) != expected
    assert saved(measure={"side": "left", "field": "id"}) != expected
    assert saved(aggregation="avg") != expected
    relationship.pop("aggregation")
    relationship["measure"] = None
    count = _confirmed_widget_effect(db, {
        "widgetType": "bar", "aggregation": "count", "relationship": relationship,
    })["config"]["relationship"]
    assert saved(aggregation="count") == count
    assert saved() != count


def check_preserved_cli_widget(base_url: str, database: Path, dashboard: str, grant) -> None:
    old_id, new_id = "cli-original", "web-appended"
    # CLI ordering is global, so the first card in one dashboard can start above 10.
    args = bi_cli.build_parser().parse_args([
        "add-widget", "--dashboard", dashboard, "--table", "table_1", "--id", old_id,
        "--type", "metric", "--title", "原始金额", "--measure", "金额", "--agg", "sum",
    ])
    with closing(open_business_database(database)) as db:
        title, source, config = bi_cli.build_widget_config(db, args.type, args.table, old_id, 0, args)
        db.execute(
            f'INSERT INTO "{DASHBOARD_WIDGET_TABLE}" '
            '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, 1, 30, ?, ?)',
            (dashboard, old_id, title, args.type, source, json.dumps(config, ensure_ascii=False, separators=(",", ":")),
             "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
        )
        db.execute(
            f'INSERT INTO "{DASHBOARD_WIDGET_TABLE}" '
            '("仪表盘键", "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序", "创建时间", "更新时间") '
            'VALUES (?, ?, ?, ?, ?, ?, 0, 50, ?, ?)',
            (dashboard, "cli-disabled", title, args.type, source, json.dumps({**config, "id": "cli-disabled"}),
             "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
        )
        record_dashboard_version(db, dashboard, source="cli")
        db.commit()

    cli_filter = bi_cli.build_parser().parse_args([
        "add-filter", "--dashboard", dashboard, "--table", "table_1", "--field", "金额",
        "--operator", "equals", "--value", "10", "--id", "cli-rule",
    ])
    cli_filter.db = database
    cli_filter.workspace_info = {"userWorkspaceKey": "user-main", "key": "main"}
    with (
        patch.object(bi_cli, "open_connection", open_business_database),
        patch.object(bi_cli, "refresh_payload_files", return_value=False),
        patch.object(bi_cli, "print_payload"),
    ):
        bi_cli.command_add_filter(cli_filter)
    with closing(open_business_database(database)) as db:
        legacy = bi_cli.load_dashboard_state(db, dashboard)
        filters = legacy["filters"]
        assert filters[0].pop("sourceWidgetId") == ""
        # Simulate the published CLI's omitted defaults. An append must not
        # rewrite the stored config or allow a different canvas or filter.
        legacy.pop("canvasWidthMode", None)
        bi_cli.save_dashboard_state(db, legacy, dashboard)
        record_dashboard_version(db, dashboard, source="cli")
        db.commit()

    def state():
        with closing(open_business_database(database)) as db:
            rows = db.execute(
                f'SELECT * FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "仪表盘键" = ? ORDER BY "排序", "id"', (dashboard,),
            ).fetchall()
            versions = db.execute(
                f'SELECT COUNT(*) FROM "{DASHBOARD_VERSION_TABLE}" WHERE "仪表盘键" = ?', (dashboard,),
            ).fetchone()[0]
            settings = db.execute(
                f'SELECT * FROM "{DASHBOARD_CONFIG_TABLE}" WHERE "配置键" = ?', (dashboard,),
            ).fetchone()
            return [{column: row[column] for column in row.keys()} for row in rows], versions, tuple(settings)

    before, version, settings = state()
    assert [row["模块键"] for row in before] == [old_id, "cli-disabled"]
    action = {
        "kind": "insert-widget", "id": "web-action-append-to-cli", "dashboardKey": dashboard,
        "widgetType": "metric", "tableKey": "table_1", "title": "记录数", "aggregation": "count", "valueFormat": "plain",
    }
    high_water = grant(action, "append-to-cli")
    payload = {
        "dashboardKey": dashboard, "changeSource": "ai", "preserveWidgetIds": [old_id],
        "widgets": [{"id": new_id, "type": "metric", "title": action["title"], "subtitle": "测试表", "tableKey": "table_1",
                     "dataMode": "table", "aggregation": "count", "valueFormat": "plain", "filters": []}],
        "layout": [{"i": new_id, "x": 3, "y": 0, "w": 3, "h": 4, "minW": 2, "minH": 4}],
        "filters": filters,
    }

    def submit(key, *, headers=None, **changes):
        return request_json(base_url, "POST", "/api/dashboard-modules",
                            {**payload, "actionLogKey": key, **changes},
                            headers={"X-BI-Operation-Key": key, **(headers or {})})

    for header in ("X-BI-User-Workspace-Key", "X-BI-Workspace-Key"):
        status, denied = submit(action["id"], headers={header: "other-scope"})
        assert status == 400 and denied["code"] == "WORKSPACE_SCOPE_INVALID", denied
    status, denied = submit("web-action-unconfirmed-append")
    assert status == 403 and denied["code"] == "WEB_AGENT_GRANT_REQUIRED", denied
    status, denied = submit("manual-append", changeSource="human")
    assert status == 403, denied
    other = {**action, "dashboardKey": "default", "id": "web-action-append-other-dashboard"}
    grant(other, "append-other-dashboard")
    status, denied = submit(other["id"])
    assert status == 409 and denied["code"] == "WEB_AGENT_GRANT_INTENT_MISMATCH", denied
    status, denied = submit(action["id"], preserveWidgetIds=["unknown-original"])
    assert status == 409, denied
    status, denied = submit(action["id"], layout=[*payload["layout"], {"i": old_id, "x": 7, "y": 6}])
    assert status == 400, denied
    assert state() == (before, version, settings)

    status, denied = submit(action["id"], filters=[])
    assert status == 409 and denied["code"] == "WEB_AGENT_GRANT_INTENT_MISMATCH", denied
    status, denied = submit(action["id"], canvasWidthMode="center")
    assert status == 409 and denied["code"] == "WEB_AGENT_GRANT_INTENT_MISMATCH", denied
    status, saved = submit(action["id"])
    assert status == 200 and not saved["audit"]["replayed"], saved
    after, next_version, current_settings = state()
    assert after[:2] == before and next_version == version + 1 and current_settings == settings
    assert [(row["模块键"], row["排序"]) for row in after] == [(old_id, 30), ("cli-disabled", 50), (new_id, 60)]
    status, replay = submit(action["id"])
    assert status == 200 and replay["audit"]["replayed"], replay
    status, altered = submit(action["id"], widgets=[{**payload["widgets"][0], "title": "同键改写"}])
    assert status == 409 and altered["committed"] is False, altered
    assert state() == (after, next_version, settings)
    with closing(open_business_database(database)) as db:
        result = verify_web_agent_action_result(
            db, action, {"success": True, "result": {"dashboardKey": dashboard, "widgetId": new_id}},
            confirmed_after=high_water["confirmedAt"], confirmation_high_water=high_water,
            user_workspace_key="user-main", workspace_key="main", actor="local-owner", role="owner",
        )
    assert result["success"] and result["result"]["widgetIds"] == [new_id], result
    audit = result["verificationReceipt"]["audit"]
    assert (audit["userWorkspaceKey"], audit["workspaceKey"], audit["requestKey"]) == ("user-main", "main", action["id"])


def wait_run(base_url: str, run_key: str, expected: set[str] | None = None, timeout: float = 5) -> dict:
    deadline = time.time() + timeout
    latest: dict = {}
    while time.time() < deadline:
        status, payload = request_json(base_url, "GET", f"/api/web-agent/runs/{run_key}")
        assert status == 200, payload
        latest = payload["agentRun"]
        assert_agent_run_contract(latest)
        if latest["status"] in (expected or {"succeeded", "failed", "canceled", "timed-out"}):
            return payload
        time.sleep(0.03)
    raise AssertionError(f"run timeout: {latest}")


def fake_analysis_plan(prompt: str, _database_path: Path, **_kwargs) -> dict:
    confirmed = "数据口径：" in prompt
    commands = ([{
        "purpose": "新增指标卡",
        "command": "add-widget",
        "writes": True,
        "destructive": False,
        "requiresConfirmation": True,
        "action": {
            "kind": "insert-widget", "tableKey": "table_1", "dashboardKey": "default",
            "widgetType": "metric", "title": "金额", "aggregation": "count", "valueFormat": "plain",
        },
    }, {
        "purpose": "新增趋势图",
        "command": "add-widget",
        "writes": True,
        "destructive": False,
        "requiresConfirmation": True,
        "action": {
            "kind": "insert-widget", "tableKey": "table_1", "dashboardKey": "default",
            "widgetType": "metric", "title": "金额趋势", "aggregation": "count", "valueFormat": "plain",
        },
    }] if confirmed else [{
        "purpose": "不应提前出现",
        "command": "add-widget",
        "writes": True,
        "destructive": False,
        "requiresConfirmation": True,
        "action": {"kind": "insert-widget"},
    }])
    analysis_definition = None
    analysis_receipt = None
    if confirmed:
        analysis_definition = compile_analysis_definition(
            question=prompt,
            commands=commands,
            semantic_query_plan={"status": "ready", "autoExecutable": True},
            selected_table={"tableKey": "table_1", "name": "测试表"},
            selected_dashboard={"key": "default", "name": "测试看板"},
            confirmed=True,
        )
        analysis_receipt = build_analysis_receipt(analysis_definition)
        commands = attach_analysis_context_to_commands(commands, analysis_definition, analysis_receipt)
        commands = normalize_recommended_commands(commands)
    return {
        "question": prompt,
        "intent": "dashboard-widget",
        "matched": {
            "table": {"tableKey": "table_1", "name": "测试表"},
            "dashboard": {"key": "default", "name": "测试看板"},
            "selectionConfidence": "high",
            "referencedFields": ["金额"],
            "tableCandidates": [{"tableKey": "table_1", "name": "测试表"}],
            "fieldCandidates": [{"id": "table_1:金额", "field": "金额", "label": "测试表-金额"}],
            "dashboardCandidates": [{"key": "default", "name": "测试看板"}],
        },
        "recommendedCommands": commands,
        "notes": [],
        "requiresConfirmation": confirmed,
        "semanticQueryPlan": {"status": "ready", "autoExecutable": True} if confirmed else None,
        "analysisDefinition": analysis_definition,
        "analysisReceipt": analysis_receipt,
        "llmPlan": {
            "enabled": True,
            "ok": True,
            "plan": {
                "summary": "已确认" if confirmed else "请确认字段",
                "analysisPlan": ["提前计划"] if not confirmed else ["创建指标卡"],
                "suggestedCharts": [{"title": "指标卡"}] if confirmed else [{"title": "不应提前出现"}],
                "safeCommands": [],
                "needsClarification": not confirmed,
            },
        },
    }


temp_root = ROOT / "tmp"
temp_root.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix="abcd-web-agent-http-", dir=temp_root) as temporary:
    project_root = Path(temporary)
    main_db = project_root / "main.sqlite"
    main_db.touch()
    business_db = project_root / "workspaces" / "user-main" / "main" / "workspace.duckdb"
    business_db.parent.mkdir(parents=True, exist_ok=True)
    create_regression_database(business_db)
    connection = open_business_database(business_db)
    try:
        ensure_dashboard_tables(connection)
        timestamp = datetime.now().isoformat(timespec="seconds")
        connection.execute(
            f'INSERT INTO "{DASHBOARD_CONFIG_TABLE}" '
            '("配置键", "配置JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?) '
            'ON CONFLICT("配置键") DO UPDATE SET "配置JSON" = excluded."配置JSON", '
            '"更新时间" = excluded."更新时间"',
            (
                "default",
                json.dumps({"schemaVersion": 1, "name": "测试看板", "sort": 10, "filters": []}),
                timestamp,
                timestamp,
            ),
        )
        connection.execute('DROP TABLE IF EXISTS "table_1"')
        connection.execute('CREATE TABLE "table_1" ("id" BIGINT PRIMARY KEY, "金额" DOUBLE, "状态" TEXT)')
        connection.executemany(
            'INSERT INTO "table_1" ("id", "金额", "状态") VALUES (?, ?, ?)',
            [(1, 10, "有效"), (2, 20, ""), (3, 30, None)],
        )
        connection.execute('DROP TABLE IF EXISTS "table_2"')
        connection.execute('CREATE TABLE "table_2" ("id" BIGINT PRIMARY KEY, "状态" TEXT, "说明" TEXT)')
        connection.executemany(
            'INSERT INTO "table_2" ("id", "状态", "说明") VALUES (?, ?, ?)',
            [(1, "有效", "匹配"), (2, "", "空值")],
        )
        connection.execute(
            'DELETE FROM "应用导航" '
            "WHERE \"模块键\" IN ('module_1', 'module_2') OR \"数据表键\" IN ('table_1', 'table_2')"
        )
        connection.executemany(
            'INSERT INTO "应用导航" '
            '("id", "模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间") '
            "VALUES (?, ?, ?, 'table', ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            [
                (100001, "module_1", "测试表", "table_1", 10),
                (100002, "module_2", "关联测试表", "table_2", 20),
            ],
        )
        connection.commit()
        check_widget_relationship_effect(connection)
    finally:
        connection.close()
    load_workspace_registry(project_root, main_db)

    previous_root = dashboard_server.ROOT
    previous_db = dashboard_server.DB_PATH
    previous_scheduler_factory = dashboard_server.web_agent_scheduler
    dashboard_server.ROOT = project_root
    dashboard_server.DB_PATH = main_db
    # The real server completes schema startup before accepting concurrent
    # requests.  This direct handler regression must exercise that same boundary
    # instead of racing first-use DuckDB DDL from three request threads.
    with closing(open_business_database(business_db)) as schema_connection:
        dashboard_server.ensure_web_agent_tables(schema_connection)
        schema_connection.commit()
        initial_system_status = dashboard_server.build_system_status(
            schema_connection,
            business_db,
            user_workspace_key="user-main",
            workspace_key="main",
            project_root=project_root,
        )
    assert initial_system_status["health"]["ok"], initial_system_status
    web_agent_context_receipt_state = {
        "value": build_web_agent_context_receipt(
            "apparel-ecommerce",
            user_workspace_key="user-main",
            workspace_key="main",
        ),
    }
    test_backend = ThreadBackend(
        max_workers=2,
        context_digest_provider=lambda _task_spec: dashboard_server.web_agent_operation_context_digest(
            business_db,
            "user-main",
            "main",
        ),
    )

    def execute_fake_agent_task(context, task_payload):
        request_payload = task_payload.get("request") if isinstance(task_payload.get("request"), dict) else {}
        if "超时任务" in str(request_payload.get("prompt") or ""):
            raise OperationTimedOut("模拟 WebAgent 任务超时")
        if "慢任务" in str(request_payload.get("prompt") or ""):
            for _ in range(100):
                time.sleep(0.01)
                context.check_canceled()
            raise AssertionError("slow run should have been canceled")
        return execute_web_agent_workflow_step(
            context,
            task_payload,
            database_path=business_db,
            workspace_key="main",
            workspace_info={"userWorkspaceKey": "user-main", "key": "main"},
            web_agent_context_receipt=web_agent_context_receipt_state["value"],
            planner=fake_analysis_plan,
        )

    test_scheduler = dashboard_server.WebAgentWorkspaceScheduler(
        lifecycle_lock=dashboard_server.web_agent_lifecycle_lock(business_db, "user-main", "main"),
        user_workspace_key="user-main",
        workspace_key="main",
        durable_store=WebAgentRunStore(business_db, "user-main", "main"),
        handler_registry=TaskHandlerRegistry(iter([
            *[
                TaskHandlerDefinition(
                    kind=kind,
                    execute=execute_fake_agent_task,
                    allowed_backends=frozenset({"thread"}),
                )
                for kind in (
                    "web-agent.ask",
                    "web-agent.plan",
                    "web-agent.match-update",
                    "web-agent.action-confirmation",
                    "web-agent.action-result",
                )
            ],
        ])),
        backends={"thread": test_backend},
    )

    def test_scheduler_factory(
        _database_path,
        _user_workspace_key=None,
        _workspace_key=None,
        *,
        context_receipt=None,
    ):
        return test_scheduler

    dashboard_server.web_agent_scheduler = test_scheduler_factory
    dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
    dashboard_server.USER_WORKSPACE_SESSIONS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard_server.DashboardHandler)
    server.daemon_threads = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        with ThreadPoolExecutor(max_workers=3) as executor:
            system_status_results = list(executor.map(
                lambda _: request_json(base_url, "GET", "/api/system-status"),
                range(3),
            ))
        assert all(status == 200 and payload.get("health", {}).get("ok") for status, payload in system_status_results)

        pack = require_web_agent_domain_pack(
            "apparel-ecommerce",
            scope=WebAgentDomainPackScope(
                user_workspace_key="user-main",
                workspace_key="main",
            ),
        )
        assert pack is not None
        source_context_receipt = build_web_agent_context_receipt(
            "apparel-ecommerce",
            user_workspace_key="user-main",
            workspace_key="main",
        )

        def pack_source(resource_type: str, recipe_key: str) -> dict:
            return {
                "schemaVersion": 1,
                "packKey": pack["packKey"],
                "packName": pack["name"],
                "packVersion": pack["version"],
                "providerKey": pack["providerKey"],
                "sourceType": pack["sourceType"],
                "contextDigest": source_context_receipt["contextDigest"],
                "packDigest": pack["packDigest"],
                "resourceDigest": pack["resourceDigests"][resource_type],
                "resourceType": resource_type,
                "recipeKey": recipe_key,
                "capability": "metric-recipes",
            }

        metric_source = pack_source("metrics", "domain-pack-provenance")
        relation_source = pack_source("relationshipRecipes", "domain-pack-provenance")
        analysis_source = pack_source("analysisRecipes", "domain-pack-provenance")
        status, calculated_saved = request_json(base_url, "POST", "/api/calculated-fields/table_1", {
            "action": "upsert",
            "field": {
                "name": "绝对金额",
                "label": "绝对金额",
                "formulaText": "ABS([金额])",
                "valueType": "number",
                "createdBy": "agent",
                "agentManaged": True,
                "domainEnhancementSource": metric_source,
            },
        }, headers={"X-BI-Operation-Key": "audit-calculated-upsert-1"})
        assert status == 200, calculated_saved
        calculated_field = calculated_saved["savedCalculatedField"]
        assert calculated_field["domainEnhancementSource"]["state"] == "active"

        formula = {"name": "有效金额", "formulaText": "SUM([金额])"}
        conditions = [{"field": "状态", "operator": "equals", "value": "有效"}]
        preview_request = {**formula, "scope": "metric", "tableKey": "table_1", "groupField": "状态", "filters": conditions}
        status, calculated = request_json(base_url, "POST", "/api/formula-preview", preview_request)
        assert status == 200 and calculated["formulaPreview"]["rows"] == [{"有效金额": 10}], calculated
        assert calculated["formulaPreview"]["groupRows"] == [{"状态": "有效", "有效金额": 10}]
        status, _ = request_json(base_url, "POST", "/api/formula-preview", {**preview_request, "groupAlias": "有效金额"})
        assert status == 400
        # Preview and the chart must rank the combined NULL/empty category identically.
        status, preview = request_json(base_url, "POST", "/api/formula-preview", {**preview_request, "filters": []})
        assert status == 200, preview
        status, chart = request_json(base_url, "POST", "/api/table-query", {
            "mode": "aggregate", "tableKey": "table_1", "groupFields": ["状态"],
            "metricFormulaText": formula["formulaText"], "metricFormulaName": formula["name"],
        })
        assert status == 200, chart
        assert preview["formulaPreview"]["groupRows"] == chart["tableQuery"]["rows"] == [
            {"状态": "", "有效金额": 50}, {"状态": "有效", "有效金额": 10},
        ]
        formula_url = "/api/metric-formulas/table_1"
        assert_metric_formula_edits(base_url)
        for invalid in ("invalid", [{"field": "不存在"}], [{"field": "状态", "operator": "unknown"}]):
            status, result = request_json(base_url, "POST", formula_url, {"metric": {**formula, "filters": invalid}})
            assert status == 400, result.get("error")
        status, result = request_json(base_url, "POST", formula_url, {"metric": {**formula, "filters": conditions}})
        assert status == 200, result.get("error")
        formula_key = result["savedMetricFormula"]["metricKey"]
        status, result = request_json(base_url, "POST", formula_url, {
            "expectedMetricRevision": result["savedMetricFormula"]["metricRevision"],
            "metric": {**formula, "metricKey": formula_key, "name": "有效金额改名"},
        })
        assert status == 200 and result["savedMetricFormula"]["filters"] == conditions, result.get("error")
        for mode in ("aggregate", "detail"):
            status, data = request_json(base_url, "POST", "/api/table-query", {
                "mode": mode, "tableKey": "table_1", "metricKey": formula_key,
            })
            assert status == 200 and data["tableQuery"]["filteredRows"] == 1, data
            assert data["tableQuery"]["rows"][0]["金额" if mode == "detail" else "有效金额改名"] == 10
        status, _ = request_json(base_url, "POST", formula_url, {
            "action": "delete", "metricKey": formula_key, "expectedMetricRevision": result["savedMetricFormula"]["metricRevision"],
        })
        assert status == 200

        status, metric_saved = request_json(base_url, "POST", "/api/metric-formulas/table_1", {
            "action": "upsert",
            "metric": {
                "name": "金额合计测试",
                "formulaText": "SUM([金额])",
                "source": "agent",
                "agentManaged": True,
                "domainEnhancementSource": metric_source,
            },
        }, headers={"X-BI-Operation-Key": "audit-metric-upsert-1"})
        assert status == 200, metric_saved
        assert metric_saved["savedMetricFormula"]["domainEnhancementSource"]["packKey"] == "apparel-ecommerce"

        status, relation_saved = request_json(base_url, "POST", "/api/relationships", {
            "relationKey": "rel_domain_pack_provenance",
            "name": "运行时来源关系",
            "leftTableKey": "table_1",
            "rightTableKey": "table_2",
            "fieldMappings": [{"leftField": "状态", "rightField": "状态"}],
            "relationFilters": [],
            "preAggregation": None,
            "validation": None,
            "joinType": "left",
            "enabled": True,
            "createdBy": "agent",
            "domainEnhancementSource": relation_source,
        }, headers={"X-BI-Operation-Key": "audit-relationship-save-1"})
        assert status == 200, relation_saved
        saved_relation = next(item for item in relation_saved["config"]["relationships"] if item["relationKey"] == "rel_domain_pack_provenance")
        assert saved_relation["domainEnhancementSource"]["recipeKey"] == "domain-pack-provenance"

        view_request = {
            "moduleKey": "module_1",
            "tableKey": "table_1",
            "name": "来源测试视图",
            "tagName": "AI创建",
            "config": {"fields": ["金额", "状态"]},
            "createdBy": "agent",
            "agentManaged": True,
            "domainEnhancementSource": analysis_source,
        }
        status, view_saved = request_json(
            base_url,
            "POST",
            "/api/table-views",
            view_request,
            headers={"X-BI-Operation-Key": "audit-table-view-create-1"},
        )
        assert status == 200, view_saved
        status, view_replayed = request_json(
            base_url,
            "POST",
            "/api/table-views",
            view_request,
            headers={"X-BI-Operation-Key": "audit-table-view-create-1"},
        )
        assert status == 200, view_replayed
        assert view_replayed["createdViewKey"] == view_saved["createdViewKey"]
        assert view_replayed["audit"]["replayed"] is True
        saved_view = next(item for item in view_saved["config"]["tableViews"] if item["viewKey"] == view_saved["createdViewKey"])
        assert saved_view["sort"] == 10
        assert saved_view["domainEnhancementSource"]["state"] == "active"

        status, dashboard_created = request_json(base_url, "POST", "/api/dashboards", {
            "name": "来源测试看板",
            "createdBy": "agent",
            "agentManaged": True,
            "domainEnhancementSource": analysis_source,
        }, headers={"X-BI-Operation-Key": "audit-dashboard-create-1"})
        assert status == 200, dashboard_created
        created_dashboard = next(item for item in dashboard_created["config"]["dashboards"] if item["key"] == dashboard_created["createdDashboardKey"])
        assert created_dashboard["domainEnhancementSource"]["packVersion"] == pack["version"]

        # A later save must not change the version carried by either original audit event.
        status, save_target = request_json(
            base_url, "POST", "/api/dashboards", {"name": "保存回执测试"},
            headers={"X-BI-Request-Key": "audit-dashboard-replay-fixture"},
        )
        assert status == 200, save_target
        dashboard_key = save_target["createdDashboardKey"]
        save_a = {"dashboardKey": dashboard_key, "dashboardName": "首次保存", "widgets": []}
        save_b = {**save_a, "dashboardName": "后续保存"}

        def save_dashboard(payload: dict, request_key: str) -> tuple[int, dict]:
            return request_json(base_url, "POST", "/api/dashboard-modules", payload,
                                headers={"X-BI-Request-Key": request_key})

        exported_dashboard_receipts = []

        def fail_dashboard_export(response):
            assert (dashboard_server.active_user_workspace_key(), dashboard_server.active_workspace_key()) == (
                DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
            )
            assert response["committed"] is True and response["savedDashboardKey"] == dashboard_key
            assert "warnings" not in response
            exported_dashboard_receipts.append((response["dashboardVersion"], response["audit"]))
            raise OSError("合成看板载荷写出失败")

        dashboard_export_warning = "看板已提交，但运行时载荷文件刷新失败：合成看板载荷写出失败"
        save_keys = ("audit-dashboard-save-first", "audit-dashboard-save-no-op")
        with patch.object(dashboard_server, "write_payload_files", side_effect=fail_dashboard_export):
            status, first_save = save_dashboard(save_a, save_keys[0])
        assert status == 200 and first_save["dashboardVersion"]["created"], first_save
        assert first_save["warnings"] == [dashboard_export_warning], first_save
        assert exported_dashboard_receipts == [(first_save["dashboardVersion"], first_save["audit"])], exported_dashboard_receipts
        status, no_op_save = save_dashboard(save_a, save_keys[1])
        first_receipt = {**first_save["dashboardVersion"], "created": False}
        assert status == 200 and no_op_save["dashboardVersion"] == first_receipt, no_op_save
        status, later_save = save_dashboard(save_b, "audit-dashboard-save-later")
        assert status == 200 and later_save["dashboardVersion"]["version"] > first_receipt["version"]
        with patch.object(dashboard_server, "write_payload_files", side_effect=fail_dashboard_export):
            for request_key, original in zip(save_keys, (first_save, no_op_save)):
                status, replay = save_dashboard(save_a, request_key)
                assert status == 200 and replay["audit"] == {**original["audit"], "replayed": True}, replay
                assert replay["dashboardVersion"] == first_receipt, replay["dashboardVersion"]
                assert replay["warnings"] == [dashboard_export_warning], replay
                assert exported_dashboard_receipts[-1] == (replay["dashboardVersion"], replay["audit"])
        assert len(exported_dashboard_receipts) == 3
        status, save_conflict = save_dashboard(save_b, save_keys[0])
        assert status == 409 and save_conflict["code"] == "AUDIT_REQUEST_CONFLICT", save_conflict

        status, saved_versions = request_json(base_url, "GET", f"/api/dashboard-versions?dashboardKey={dashboard_key}")
        assert status == 200, saved_versions
        restore_source = next(item for item in saved_versions["versions"] if item["version"] == first_receipt["version"])
        restore_payload = {"dashboardKey": dashboard_key, "versionId": restore_source["id"]}
        restore_headers = {"X-BI-Request-Key": "audit-dashboard-restore-file-failure"}
        restore_route = "/api/dashboard-versions/restore"

        def fail_dashboard_restore_export(response):
            assert (dashboard_server.active_user_workspace_key(), dashboard_server.active_workspace_key()) == (
                DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
            )
            assert not ({"dashboardVersionRestore", "audit", "warnings"} & response.keys())
            raise OSError("合成看板版本恢复写出失败")

        restore_warning = "看板版本恢复已提交，但运行时载荷文件刷新失败：合成看板版本恢复写出失败"
        with patch.object(dashboard_server, "write_payload_files", side_effect=fail_dashboard_restore_export) as attempted:
            status, restored = request_json(base_url, "POST", restore_route, restore_payload, headers=restore_headers)
        assert status == 200 and restored["dashboardVersionRestore"]["restoredVersion"] == restore_source["version"], restored
        assert restored["warnings"] == [restore_warning] and not restored["audit"]["replayed"], restored
        attempted.assert_called_once()
        status, after_restore = save_dashboard(save_b, "audit-dashboard-save-after-restore")
        assert status == 200 and after_restore["dashboardVersion"]["version"] > restored["dashboardVersionRestore"]["newVersion"]
        with patch.object(dashboard_server, "write_payload_files", side_effect=fail_dashboard_restore_export) as attempted:
            status, restore_replayed = request_json(base_url, "POST", restore_route, restore_payload, headers=restore_headers)
        assert status == 200 and restore_replayed["dashboardVersionRestore"] == restored["dashboardVersionRestore"], restore_replayed
        assert restore_replayed["audit"] == {**restored["audit"], "replayed": True}, restore_replayed
        assert restore_replayed["warnings"] == [restore_warning], restore_replayed
        attempted.assert_called_once()

        audited_request_keys = {
            "audit-calculated-upsert-1",
            "audit-metric-upsert-1",
            "audit-relationship-save-1",
            "audit-table-view-create-1",
            "audit-dashboard-create-1",
        }
        with closing(open_business_database(business_db)) as audit_connection:
            audit_rows = audit_connection.execute(
                'SELECT "请求幂等键", "来源" FROM "操作审计" '
                f'WHERE "请求幂等键" IN ({", ".join("?" for _ in audited_request_keys)})',
                tuple(sorted(audited_request_keys)),
            ).fetchall()
        assert {row[0] for row in audit_rows} == audited_request_keys, audit_rows
        assert all(row[1] == "frontend" for row in audit_rows), audit_rows

        with closing(open_business_database(business_db)) as audit_connection:
            before_fields = audit_connection.execute(
                'SELECT "字段名", "显示名", "字段类型", "宽度" FROM "表格字段配置" '
                'WHERE "数据表键" = ? ORDER BY "字段名"',
                ("table_1",),
            ).fetchall()
        original_insert_audit_event = product_hardening_module._insert_audit_event

        def insert_audit_event_with_failure(connection, *args, **kwargs):
            spec = kwargs.get("spec")
            if getattr(spec, "request_key", "") == "audit-field-failure-1":
                raise RuntimeError("injected HTTP audit failure")
            return original_insert_audit_event(connection, *args, **kwargs)

        product_hardening_module._insert_audit_event = insert_audit_event_with_failure
        try:
            status, audit_failed = request_json(
                base_url,
                "POST",
                "/api/table-fields/table_1",
                {"fields": [{"name": "金额", "label": "不应提交", "type": "number", "width": 260}]},
                headers={"X-BI-Operation-Key": "audit-field-failure-1"},
            )
        finally:
            product_hardening_module._insert_audit_event = original_insert_audit_event
        assert status == 500, audit_failed
        assert audit_failed["code"] == "AUDIT_TRANSACTION_FAILED", audit_failed
        assert audit_failed["committed"] is False
        with closing(open_business_database(business_db)) as audit_connection:
            after_fields = audit_connection.execute(
                'SELECT "字段名", "显示名", "字段类型", "宽度" FROM "表格字段配置" '
                'WHERE "数据表键" = ? ORDER BY "字段名"',
                ("table_1",),
            ).fetchall()
            failed_audit_count = audit_connection.execute(
                'SELECT COUNT(*) FROM "操作审计" WHERE "请求幂等键" = ?',
                ("audit-field-failure-1",),
            ).fetchone()[0]
        assert after_fields == before_fields
        assert failed_audit_count == 0

        status, provenance_widget_saved = request_json(base_url, "POST", "/api/dashboard-modules", {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "widgets": [{
                "id": "w-domain-provenance",
                "type": "metric",
                "title": "来源测试组件",
                "tableKey": "table_1",
                "dataMode": "table",
                "aggregation": "count",
                "valueFormat": "plain",
                "filters": [],
                "domainEnhancementSource": analysis_source,
            }],
            "layout": [{"i": "w-domain-provenance", "x": 0, "y": 0, "w": 3, "h": 4}],
            "filters": [],
        })
        assert status == 200, provenance_widget_saved
        saved_domain_widget = next(item for item in provenance_widget_saved["config"]["dashboardModules"] if item["moduleKey"] == "w-domain-provenance")
        assert saved_domain_widget["domainEnhancementSource"]["recipeKey"] == "domain-pack-provenance"

        status, impact_payload = request_json(
            base_url,
            "GET",
            "/api/domain-enhancement-impact?packKey=apparel-ecommerce&targetPackKey=apparel-ecommerce",
        )
        assert status == 200, impact_payload
        impact = impact_payload["domainEnhancementImpact"]
        assert impact["summary"]["total"] == 6, impact
        assert set(impact["summary"]["byAssetType"]) == {
            "relationship", "calculated-field", "metric", "table-view", "dashboard", "dashboard-widget",
        }
        assert impact["summary"]["byStatus"] == {"current": 6}

        status, calculated_modified = request_json(base_url, "POST", "/api/calculated-fields/table_1", {
            "action": "upsert",
            "field": {
                "fieldKey": calculated_field["fieldKey"],
                "name": "绝对金额",
                "label": "绝对金额（人工确认）",
                "formulaText": "ABS([金额])",
                "valueType": "number",
                "createdBy": "manual",
            },
        })
        assert status == 200, calculated_modified
        assert calculated_modified["savedCalculatedField"]["domainEnhancementSource"]["state"] == "modified"
        status, disabled_impact_payload = request_json(
            base_url,
            "GET",
            "/api/domain-enhancement-impact?packKey=apparel-ecommerce&targetPackKey=none",
        )
        assert status == 200, disabled_impact_payload
        disabled_impact = disabled_impact_payload["domainEnhancementImpact"]
        assert disabled_impact["transition"] == "disable"
        assert disabled_impact["summary"]["modified"] == 1
        assert disabled_impact["summary"]["byStatus"] == {"inactive": 6}

        created_key = created_dashboard["key"]
        versions_url = f"/api/dashboard-versions?dashboardKey={created_key}"
        status, versions = request_json(base_url, "GET", versions_url)
        assert status == 200 and versions["count"] == 1
        assert versions["canRestore"] is True
        restore_id = versions["versions"][0]["id"]
        preview_url = f"{versions_url}&previewVersionId={restore_id}"
        status, first_preview = request_json(base_url, "GET", preview_url)
        assert status == 200 and first_preview["version"] == 1 and first_preview["versionId"] == restore_id, first_preview
        assert first_preview["dashboardKey"] == created_key and first_preview["hasRecoveryMetadata"]
        assert not ({"widgets", "config", "widgetSources"} & first_preview.keys())
        for invalid in ("0", "-1", "a", "9999999999999999999999", "1&previewVersionId=2"):
            status, _ = request_json(base_url, "GET", f"{versions_url}&previewVersionId={invalid}")
            assert status == 400, invalid
        for _ in range(2):
            status, updated = request_json(base_url, "POST", f"/api/dashboards/{created_key}", {
                "name": "已更新的来源测试看板",
            }, headers={"X-BI-Operation-Key": "audit-dashboard-update-1"})
            assert status == 200, updated
        status, versions = request_json(base_url, "GET", versions_url)
        assert status == 200 and [v["version"] for v in versions["versions"]] == [2, 1]
        status, preview = request_json(base_url, "GET", preview_url)
        assert status == 200 and preview["currentSignature"] != first_preview["currentSignature"], preview
        restore = {"dashboardKey": created_key, "versionId": restore_id}
        restore_url = "/api/dashboard-versions/restore"
        signed = {**restore, "expectedCurrentSignature": preview["currentSignature"]}
        signed_headers = {"X-BI-Operation-Key": "audit-dashboard-restore-preview"}
        for invalid in (True, False, None, 0, -1, restore_id + .9, f"0{restore_id}", "1e1", "9" * 19):
            status, rejected = request_json(base_url, "POST", restore_url, {**restore, "versionId": invalid})
            assert status == 400 and "有效的看板版本" in rejected["error"], (invalid, rejected)
        status, rejected = request_json(base_url, "POST", restore_url, {
            **signed, "versionId": versions["versions"][0]["id"],
        }, headers=signed_headers)
        assert status == 400 and "预览" in rejected["error"], rejected
        for invalid in (None, "", 7, first_preview["currentSignature"]):
            status, rejected = request_json(base_url, "POST", restore_url, {
                **restore, "expectedCurrentSignature": invalid,
            })
            assert status == 400 and "预览" in rejected["error"], rejected
        assert request_json(base_url, "GET", versions_url)[1] == versions
        with patch.object(dashboard_server, "build_payload", side_effect=RuntimeError("模拟配置读取失败")):
            status, failed = request_json(base_url, "POST", restore_url, signed, headers=signed_headers)
        assert status == 500 and failed["committed"] is False, failed
        assert request_json(base_url, "GET", versions_url)[1] == versions
        for replayed in (False, True):
            with patch.object(dashboard_server, "write_payload_files", side_effect=OSError("模拟文件写入失败")):
                status, restored = request_json(base_url, "POST", restore_url, signed, headers=signed_headers)
            assert status == 200 and restored["audit"]["replayed"] is replayed, restored.get("error")
            assert restored["committed"] and any("模拟文件写入失败" in warning for warning in restored["warnings"])
            assert restored["dashboardVersionRestore"]["restoredVersion"] == 1
            assert restored["dashboardVersionRestore"]["newVersion"] == 3
        with patch.object(dashboard_server, "build_payload", side_effect=RuntimeError("模拟回放读取失败")):
            status, failed = request_json(base_url, "POST", restore_url, signed, headers=signed_headers)
        assert status == 500 and failed["committed"] and failed["code"] == "DASHBOARD_RESTORE_REFRESH_FAILED", failed
        assert failed["audit"] == restored["audit"]
        for different in (restore, {**signed, "expectedCurrentSignature": "0" * 64}):
            status, conflict = request_json(base_url, "POST", restore_url, different, headers=signed_headers)
            assert status == 409 and conflict["code"] == "AUDIT_REQUEST_CONFLICT", conflict
        # Legacy unsigned callers may restore an identical snapshot and retry without creating a version.
        legacy = {**restore, "versionId": str(restore_id)}
        legacy_headers = {"X-BI-Operation-Key": "audit-dashboard-restore-legacy"}
        for replayed in (False, True):
            status, same = request_json(base_url, "POST", restore_url, legacy, headers=legacy_headers)
            assert status == 200 and same["audit"]["replayed"] is replayed, same.get("error")
            assert same["dashboardVersionRestore"] == restored["dashboardVersionRestore"]
        current = request_json(base_url, "GET", versions_url)[1]
        assert current["count"] == 3
        latest_url = f"{versions_url}&previewVersionId={current['versions'][0]['id']}"
        assert request_json(base_url, "GET", latest_url)[1]["currentSignature"] != request_json(base_url, "GET", preview_url)[1]["currentSignature"]
        status, _ = request_json(base_url, "POST", f"/api/dashboards/{created_key}", {"name": "恢复后再编辑"})
        assert status == 200
        for version in (4, 5):
            # Neither another edit nor a later restore of the same content belongs to the original receipt.
            before = request_json(base_url, "GET", versions_url)[1]
            assert before["versions"][0]["version"] == version
            for body, headers in ((signed, signed_headers), (legacy, legacy_headers)):
                status, superseded = request_json(base_url, "POST", restore_url, body, headers=headers)
                assert status == 409 and superseded["code"] == "DASHBOARD_RESTORE_SUPERSEDED", superseded
                assert superseded["committed"] and superseded["audit"]["replayed"]
            assert request_json(base_url, "GET", versions_url)[1] == before
            if version == 4:
                renewed = request_json(base_url, "GET", preview_url)[1]
                status, _ = request_json(base_url, "POST", restore_url, {
                    **restore, "expectedCurrentSignature": renewed["currentSignature"],
                }, headers={"X-BI-Operation-Key": "audit-dashboard-restore-renewed"})
                assert status == 200

        status, created = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "start-request",
            "prompt": "统计金额",
            "requestId": "request_1",
        })
        assert status == 202, created
        session_key = created["session"]["sessionKey"]
        first_run_key = created["agentRun"]["runKey"]
        assert status == 202 and {"agentRun", "workflow", "session", "created"}.issubset(created), created
        assert_agent_run_contract(created["agentRun"])
        first = wait_run(base_url, first_run_key)
        assert first["agentRun"]["status"] == "succeeded", first
        first_result = first["agentRun"]["result"]
        assert first_result["workflow"]["stage"] == "awaiting_match_confirmation"
        assert first_result["agentAsk"]["recommendedCommands"] == []
        assert first_result["agentAsk"]["llmPlan"]["plan"]["analysisPlan"] == []
        assert first_result["webAgentContextReceipt"] == web_agent_context_receipt_state["value"]
        assert (
            first_result["agentAsk"]["webAgentContextReceipt"]
            == web_agent_context_receipt_state["value"]
        )
        sequences = [item["sequence"] for item in first["events"]]
        assert sequences == list(range(1, len(sequences) + 1))

        status, context_created = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "start-request",
            "prompt": "验证 WebAgent 上下文闭锁",
            "requestId": "request_context_start",
        })
        assert status == 202, context_created
        context_first = wait_run(base_url, context_created["agentRun"]["runKey"])
        assert context_first["agentRun"]["status"] == "succeeded", context_first
        previous_context_receipt = context_first["agentRun"]["result"]["webAgentContextReceipt"]
        try:
            web_agent_context_receipt_state["value"] = build_web_agent_context_receipt(
                "none",
                user_workspace_key="user-main",
                workspace_key="main",
            )
            status, context_changed = request_json(base_url, "POST", "/api/web-agent/runs", {
                "eventType": "confirm-match",
                "sessionKey": context_created["session"]["sessionKey"],
                "previousRunKey": context_created["agentRun"]["runKey"],
                "requestId": "request_context_changed",
                "selection": {
                    "tableKey": "table_1",
                    "fieldIds": ["table_1:金额"],
                    "dashboardKey": "default",
                },
            })
            assert status == 202, context_changed
            context_failed = wait_run(base_url, context_changed["agentRun"]["runKey"])
            assert context_failed["agentRun"]["status"] == "failed", context_failed
            assert context_failed["agentRun"]["error"]["code"] == "OPERATION_CONTEXT_CHANGED"
            assert (
                context_failed["agentRun"]["error"]["details"]["boundary"]
                == "web-agent-workflow"
            )
        finally:
            web_agent_context_receipt_state["value"] = previous_context_receipt

        status, duplicate = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "start-request",
            "prompt": "统计金额",
            "requestId": "request_1",
        })
        assert status == 200 and duplicate["created"] is False
        assert duplicate["agentRun"]["runKey"] == first_run_key

        status, request_conflict = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "confirm-match",
            "sessionKey": session_key,
            "previousRunKey": first_run_key,
            "requestId": "request_1",
            "selection": {
                "tableKey": "table_1",
                "fieldIds": ["table_1:金额"],
                "dashboardKey": "default",
            },
        })
        assert status == 409 and request_conflict["code"] == "OPERATION_CONFLICT", request_conflict

        copy_source_request = {
            "moduleKey": "module_1",
            "tableKey": "table_1",
            "name": "确认回放来源视图",
            "tagName": "幂等回放",
            "config": {"columns": ["金额"], "filters": [], "sort": {}},
        }
        status, copy_source_saved = request_json(
            base_url,
            "POST",
            "/api/table-views",
            copy_source_request,
            headers={"X-BI-Operation-Key": "setup-confirm-copy-replay-source"},
        )
        assert status == 200, copy_source_saved
        copy_action = {
            "kind": "copy-view",
            "id": "web-action-confirm-copy-replay",
            "sourceViewKey": copy_source_saved["createdViewKey"],
            "name": "确认回放复制视图",
            "createdBy": "agent",
            "agentManaged": True,
        }
        copy_selection = {
            "tableKey": "table_1",
            "fieldIds": ["table_1:金额"],
            "dashboardKey": "default",
        }
        copy_workflow = new_workflow(
            prompt="复制确认回放来源视图",
            selection=copy_selection,
            workflow_key="wf_confirm_copy_replay",
        )
        copy_workflow = apply_web_agent_result(copy_workflow, {"recommendedCommands": []})
        copy_workflow = confirm_match(
            copy_workflow,
            expected_selection_digest=copy_workflow["selectionDigest"],
        )
        copy_commands = [{"purpose": "复制视图", "command": "copy-view", "action": copy_action}]
        copy_workflow = apply_web_agent_result(
            copy_workflow,
            {"recommendedCommands": copy_commands, "llmPlan": {"plan": {"needsClarification": False}}},
        )
        copy_session_key = "session_confirm_copy_replay"
        copy_previous_run_key = "run_confirm_copy_replay_previous"
        copy_store = WebAgentRunStore(business_db, "user-main", "main")
        copy_previous_context, copy_previous_created = copy_store.submit(TaskSpec.create(
            operation_key=copy_previous_run_key,
            user_workspace_key="user-main",
            workspace_key="main",
            kind="web-agent.plan",
            payload={
                "_agentRun": {
                    "sessionKey": copy_session_key,
                    "workflowKey": copy_workflow["workflowKey"],
                    "title": "生成复制视图计划",
                    "stage": copy_workflow["stage"],
                },
                "request": {
                    "eventType": "confirm-match",
                    "prompt": "复制确认回放来源视图",
                    "workflowState": copy_workflow,
                },
            },
            persistence_policy="durable",
            actor="local-owner",
            role="owner",
        ))
        assert copy_previous_created is True
        copy_previous_context.start()
        copy_previous_context.succeed({
            "agentAsk": {
                "question": "复制确认回放来源视图",
                "recommendedCommands": copy_commands,
                "webAgentContextReceipt": web_agent_context_receipt_state["value"],
            },
            "workflow": copy_workflow,
            "workflowState": copy_workflow,
            "webAgentContextReceipt": web_agent_context_receipt_state["value"],
        })
        copy_confirm_payload = {
            "eventType": "confirm-action",
            "sessionKey": copy_session_key,
            "previousRunKey": copy_previous_run_key,
            "requestId": "request_confirm_copy_replay",
            "planDigest": copy_workflow["planDigest"],
            "actionKey": "confirm-copy-replay-action",
            "action": copy_action,
        }
        status, copy_confirmed = request_json(
            base_url,
            "POST",
            "/api/web-agent/runs",
            copy_confirm_payload,
        )
        assert status == 202, copy_confirmed
        copy_confirmed_result = wait_run(base_url, copy_confirmed["agentRun"]["runKey"])
        assert copy_confirmed_result["agentRun"]["status"] == "succeeded", copy_confirmed_result
        status, copy_source_deleted = request_json(
            base_url,
            "POST",
            f"/api/table-views/{quote(copy_source_saved['createdViewKey'], safe='')}",
            {"action": "delete"},
            headers={"X-BI-Operation-Key": "delete-confirm-copy-replay-source"},
        )
        assert status == 200, copy_source_deleted
        status, copy_confirm_replayed = request_json(
            base_url,
            "POST",
            "/api/web-agent/runs",
            copy_confirm_payload,
        )
        assert status == 200 and copy_confirm_replayed["created"] is False, copy_confirm_replayed
        assert copy_confirm_replayed["agentRun"]["runKey"] == copy_confirmed["agentRun"]["runKey"]
        assert copy_confirm_replayed["workflow"] == copy_confirmed_result["agentRun"]["result"]["workflow"]
        status, copy_confirm_conflict = request_json(
            base_url,
            "POST",
            "/api/web-agent/runs",
            {
                **copy_confirm_payload,
                "action": {**copy_action, "name": "被篡改的复制名称"},
            },
        )
        assert status == 409 and copy_confirm_conflict["code"] == "OPERATION_CONFLICT", copy_confirm_conflict

        status, confirmed = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "confirm-match",
            "sessionKey": session_key,
            "previousRunKey": first_run_key,
            "requestId": "request_2",
            "selection": {
                "tableKey": "table_1",
                "fieldIds": ["table_1:金额"],
                "dashboardKey": "default"
            },
        })
        assert status == 202, confirmed
        second = wait_run(base_url, confirmed["agentRun"]["runKey"])
        assert second["agentRun"]["status"] == "succeeded", second
        second_result = second["agentRun"]["result"]
        assert second_result["workflow"]["stage"] == "awaiting_action_confirmation"
        assert second_result["workflow"]["analysisDefinitionDigest"] == second_result["agentAsk"]["analysisDefinition"]["definitionDigest"]
        assert len(second_result["agentAsk"]["recommendedCommands"]) == 2
        assert "数据口径：测试表-金额" in second_result["agentAsk"]["question"]

        commands = second_result["agentAsk"]["recommendedCommands"]
        assert all(AGENT_COMMAND_FIELDS.issubset(command) for command in commands), commands
        for command in commands:
            assert_agent_command_contract(command)
        first_action = commands[0]["action"]
        second_action = commands[1]["action"]
        assert first_action["id"].startswith("web-action-")
        assert second_action["id"].startswith("web-action-")
        assert first_action["id"] != second_action["id"]
        assert "operationKey" not in first_action and "operationKey" not in second_action
        plan_digest = second_result["workflow"]["planDigest"]
        status, preconfirm_dashboard_reset = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {
                "dashboardKey": "default", "dashboardName": "测试看板", "changeSource": "manual",
                "widgets": [], "layout": [], "filters": [], "actionLogKey": "pre-confirm-dashboard-reset",
            },
            headers={"X-BI-Operation-Key": "pre-confirm-dashboard-reset"},
        )
        assert status == 200, preconfirm_dashboard_reset
        status, action_confirmed = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "confirm-action",
            "sessionKey": session_key,
            "previousRunKey": second["agentRun"]["runKey"],
            "requestId": "request_action_1_confirm",
            "planDigest": plan_digest,
            "actionKey": "action-1",
            "action": first_action,
        })
        assert status == 202, action_confirmed
        action_confirmed_result = wait_run(base_url, action_confirmed["agentRun"]["runKey"])
        assert action_confirmed_result["agentRun"]["result"]["workflow"]["stage"] == "executing"
        first_confirmation_high_water = action_confirmed_result["agentRun"]["result"]["workflowState"][
            "confirmationHighWater"
        ]
        assert first_confirmation_high_water["actionRequestKey"] == first_action["id"]

        first_dashboard_payload = {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "actionLogKey": first_action["id"],
            "widgets": [{
                "id": "w1",
                "type": first_action["widgetType"],
                "title": first_action["title"],
                "subtitle": "测试表",
                "tableKey": first_action["tableKey"],
                "dataMode": "table",
                "aggregation": first_action["aggregation"],
                "valueFormat": first_action["valueFormat"],
                "filters": [],
                "analysisDefinition": first_action["analysisDefinition"],
                "analysisDefinitionDigest": first_action["analysisDefinitionDigest"],
                "analysisReceipt": {
                    **first_action["analysisReceipt"],
                    "status": "failed",
                    "rowCounts": {"input": 999999, "matched": 999999, "output": 999999},
                    "reconciliation": {"status": "passed", "difference": 0},
                    "error": "客户端伪造失败回执",
                },
                "analysisReceiptKey": first_action["analysisReceiptKey"],
                "analysisSemanticKey": first_action["analysisSemanticKey"],
            }],
            "layout": [{"i": "w1", "x": 0, "y": 0, "w": 3, "h": 4, "minW": 2, "minH": 4}],
            "filters": [],
        }
        status, first_widget_saved = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            first_dashboard_payload,
            headers={"X-BI-Operation-Key": first_action["id"]},
        )
        assert status == 200, first_widget_saved
        first_server_receipt = next(
            item for item in first_widget_saved["config"]["dashboardModules"] if item["moduleKey"] == "w1"
        )["config"]["analysisReceipt"]
        assert first_server_receipt["origin"] == "abcd.dashboard-server.analysis-reconciliation/v1"
        assert first_server_receipt["status"] == "executed"
        assert first_server_receipt["rowCounts"] == {"input": 3, "matched": 3, "output": 1}
        assert first_server_receipt["rowCounts"]["input"] != 999999
        confirmed_dashboard_payload = deepcopy(first_dashboard_payload)

        preconfirmation_write_actions = [
            {
                "kind": "insert-widget", "id": "preconfirm-insert-widget", "dashboardKey": "default",
                "tableKey": "table_1", "widgetType": "metric", "title": "预确认组件",
            },
            {
                "kind": "copy-view", "id": "preconfirm-copy-view",
                "sourceViewKey": view_saved["createdViewKey"],
            },
            {
                "kind": "save-calculated-field", "id": "preconfirm-calculated-field",
                "tableKey": "table_1", "name": "预确认字段", "formulaText": "[金额]",
            },
            {
                "kind": "save-relationship", "id": "preconfirm-relationship",
                "leftTableKey": "table_1", "rightTableKey": "table_2",
                "fieldMappings": [{"leftField": "状态", "rightField": "状态"}],
            },
            {"kind": "create-index", "id": "preconfirm-index", "tableKey": "table_1", "field": "金额"},
            {"kind": "delete-dashboard", "id": "preconfirm-delete-dashboard", "dashboardKey": "default"},
        ]
        with closing(open_business_database(business_db)) as verification_connection:
            for preconfirmation_action in preconfirmation_write_actions:
                request_key = preconfirmation_action["id"]
                same_second = datetime.now().isoformat(timespec="seconds")
                record_audit_event(
                    verification_connection,
                    event_key=f"audit-{request_key}",
                    request_key=request_key,
                    user_workspace_key="user-main",
                    workspace_key="main",
                    actor="local-owner",
                    role="owner",
                    source="frontend",
                    object_type="preconfirmation-regression",
                    object_key=preconfirmation_action["kind"],
                    action="write",
                    status="success",
                    details={},
                    created_at=same_second,
                )
                verification_connection.commit()
                preconfirmation_high_water = capture_web_agent_confirmation_high_water(
                    verification_connection,
                    preconfirmation_action,
                    action_key=f"action-{preconfirmation_action['kind']}",
                    user_workspace_key="user-main",
                    workspace_key="main",
                    actor="local-owner",
                    role="owner",
                )
                preconfirmation_verification = verify_web_agent_action_result(
                    verification_connection,
                    preconfirmation_action,
                    {"success": True, "result": {}},
                    confirmed_after=same_second,
                    confirmation_high_water=preconfirmation_high_water,
                    user_workspace_key="user-main",
                    workspace_key="main",
                    actor="local-owner",
                    role="owner",
                )
                assert preconfirmation_verification["success"] is False, preconfirmation_verification
                assert "确认高水位之后" in preconfirmation_verification["reason"], preconfirmation_verification

        with closing(open_business_database(business_db)) as verification_connection:
            forged_verification = verify_web_agent_action_result(
                verification_connection,
                first_action,
                {
                    "success": True,
                    "result": {
                        "widgetId": "w-forged-missing",
                        "analysisReceipt": {
                            "status": "executed",
                            "rowCounts": {"input": 999999},
                        },
                    },
                },
            )
        assert forged_verification["success"] is False, forged_verification
        assert forged_verification["verificationReceipt"]["status"] == "failed"

        confirmed_after = action_confirmed_result["agentRun"]["result"]["workflow"]["updatedAt"]
        empty_dashboard_payload = {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "widgets": [],
            "layout": [],
            "filters": [],
        }
        status, baseline_reset = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {**empty_dashboard_payload, "actionLogKey": "verification-baseline-reset"},
            headers={"X-BI-Operation-Key": "verification-baseline-reset"},
        )
        assert status == 200, baseline_reset

        stale_audit_key = "stale-action-audit-key"
        stale_action = {**first_action, "id": stale_audit_key}
        first_dashboard_payload = {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "actionLogKey": stale_audit_key,
            "widgets": [{
                "id": "w1",
                "type": first_action["widgetType"],
                "title": first_action["title"],
                "tableKey": first_action["tableKey"],
                "dataMode": "table",
                "aggregation": first_action["aggregation"],
                "valueFormat": first_action["valueFormat"],
                "filters": [],
                "analysisDefinition": first_action["analysisDefinition"],
                "analysisDefinitionDigest": first_action["analysisDefinitionDigest"],
                "analysisReceipt": first_action["analysisReceipt"],
                "analysisReceiptKey": first_action["analysisReceiptKey"],
            }],
            "layout": [{"i": "w1", "x": 0, "y": 0, "w": 3, "h": 4}],
            "filters": [],
        }
        with closing(open_business_database(business_db)) as verification_connection:
            stale_confirmation_high_water = capture_web_agent_confirmation_high_water(
                verification_connection,
                stale_action,
                action_key="stale-action",
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
        first_dashboard_payload["actionLogKey"] = stale_audit_key
        status, first_widget_saved = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            first_dashboard_payload,
            headers={"X-BI-Operation-Key": stale_audit_key},
        )
        assert status == 200, first_widget_saved

        with closing(open_business_database(business_db)) as verification_connection:
            verification_connection.execute(
                'UPDATE "操作审计" SET "创建时间" = ? WHERE "请求幂等键" = ?',
                ("2000-01-01T00:00:00", stale_audit_key),
            )
            verification_connection.commit()
            stale_verification = verify_web_agent_action_result(
                verification_connection,
                stale_action,
                {"success": True, "result": {"widgetId": "w1", "dashboardKey": "default"}},
                confirmed_after=confirmed_after,
                confirmation_high_water=stale_confirmation_high_water,
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
            wrong_key_action = dict(first_action)
            wrong_key_action["id"] = "web-action-wrong-key"
            wrong_key_verification = verify_web_agent_action_result(
                verification_connection,
                wrong_key_action,
                {
                    "success": True,
                    "result": {
                        "widgetId": "w1",
                        "dashboardKey": "default",
                        "verificationReceipt": {
                            "audit": {"requestKey": first_action["id"]},
                        },
                    },
                },
                confirmed_after=confirmed_after,
                confirmation_high_water=first_confirmation_high_water,
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
            action_without_audit_key = dict(first_action)
            action_without_audit_key.pop("id")
            missing_key_verification = verify_web_agent_action_result(
                verification_connection,
                action_without_audit_key,
                {"success": True, "result": {"widgetId": "w1", "dashboardKey": "default"}},
                confirmed_after=confirmed_after,
                user_workspace_key="user-main",
                workspace_key="main",
            )
        assert stale_verification["success"] is False, stale_verification
        assert wrong_key_verification["success"] is False, wrong_key_verification
        assert wrong_key_verification["verificationReceipt"]["status"] == "failed"
        assert missing_key_verification["success"] is False, missing_key_verification
        assert "operationKey 或 id" in missing_key_verification["reason"]

        status, reset_after_stale = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {**empty_dashboard_payload, "actionLogKey": "reset-after-stale-verification"},
            headers={"X-BI-Operation-Key": "reset-after-stale-verification"},
        )
        assert status == 200, reset_after_stale

        preexisting_payload = {
            **first_dashboard_payload,
            "actionLogKey": "setup-preexisting-widget",
        }
        status, preexisting_saved = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            preexisting_payload,
            headers={"X-BI-Operation-Key": "setup-preexisting-widget"},
        )
        assert status == 200, preexisting_saved
        no_op_action = {**first_action, "id": "no-op-preexisting-action"}
        with closing(open_business_database(business_db)) as verification_connection:
            no_op_confirmation_high_water = capture_web_agent_confirmation_high_water(
                verification_connection,
                no_op_action,
                action_key="no-op-action",
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
        status, no_op_saved = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {**first_dashboard_payload, "actionLogKey": no_op_action["id"]},
            headers={"X-BI-Operation-Key": no_op_action["id"]},
        )
        assert status == 200, no_op_saved
        with closing(open_business_database(business_db)) as verification_connection:
            no_op_verification = verify_web_agent_action_result(
                verification_connection,
                no_op_action,
                {"success": True, "result": {"widgetId": "w1", "dashboardKey": "default"}},
                confirmed_after=confirmed_after,
                confirmation_high_water=no_op_confirmation_high_water,
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
        assert no_op_verification["success"] is False, no_op_verification
        assert "动作键对应" in no_op_verification["reason"]

        status, reset_after_no_op = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {**empty_dashboard_payload, "actionLogKey": "reset-after-no-op-verification"},
            headers={"X-BI-Operation-Key": "reset-after-no-op-verification"},
        )
        assert status == 200, reset_after_no_op

        config_mutation_action = {**first_action, "id": "insert-widget-config-mutation"}
        with closing(open_business_database(business_db)) as verification_connection:
            config_mutation_high_water = capture_web_agent_confirmation_high_water(
                verification_connection,
                config_mutation_action,
                action_key="config-mutation-action",
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
        status, config_mutation_saved = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {
                **first_dashboard_payload,
                "dashboardName": "被组件动作越权修改的看板名称",
                "filters": [{
                    "id": "config-mutation-filter",
                    "field": "状态",
                    "operator": "equals",
                    "value": "有效",
                    "enabled": True,
                    "sourceTableKey": "table_1",
                    "targetMode": "compatible",
                }],
                "actionLogKey": config_mutation_action["id"],
            },
            headers={"X-BI-Operation-Key": config_mutation_action["id"]},
        )
        assert status == 200, config_mutation_saved
        with closing(open_business_database(business_db)) as verification_connection:
            config_mutation_verification = verify_web_agent_action_result(
                verification_connection,
                config_mutation_action,
                {"success": True, "result": {"widgetId": "w1", "dashboardKey": "default"}},
                confirmed_after=confirmed_after,
                confirmation_high_water=config_mutation_high_water,
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
        assert config_mutation_verification["success"] is False, config_mutation_verification
        assert "仪表盘名称、筛选或画布配置" in config_mutation_verification["reason"]

        status, reset_after_config_mutation = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {**empty_dashboard_payload, "actionLogKey": "reset-after-config-mutation"},
            headers={"X-BI-Operation-Key": "reset-after-config-mutation"},
        )
        assert status == 200, reset_after_config_mutation
        batch_action = {
            "kind": "insert-recommended-widgets",
            "dashboardKey": "default",
            "tableKey": "table_1",
            "limit": 2,
            "id": "batch-incomplete-action",
        }
        batch_action["recommendedWidgets"] = [
            {
                "widgetType": "metric", "title": "有效批量组件", "tableKey": "table_1",
                "aggregation": "count", "valueFormat": "plain", "filters": [],
            },
            {
                "widgetType": "metric", "title": "第二个有效批量组件", "tableKey": "table_1",
                "aggregation": "count", "valueFormat": "plain", "filters": [],
            },
        ]
        batch_action["recommendationSetDigest"] = _recommendation_set_digest(
            "default", "table_1", batch_action["recommendedWidgets"],
        )
        with closing(open_business_database(business_db)) as verification_connection:
            batch_confirmation_high_water = capture_web_agent_confirmation_high_water(
                verification_connection,
                batch_action,
                action_key="batch-incomplete-action",
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
        batch_payload = {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "actionLogKey": batch_action["id"],
            "widgets": [
                {
                    "id": "w-batch-valid",
                    "type": "metric",
                    "title": "有效批量组件",
                    "tableKey": "table_1",
                    "dataMode": "table",
                    "aggregation": "count",
                    "valueFormat": "plain",
                    "filters": [],
                },
                {
                    "id": "w-batch-wrong-source",
                    "type": "metric",
                    "title": "错误数据源组件",
                    "tableKey": "table_2",
                    "dataMode": "table",
                    "aggregation": "count",
                    "valueFormat": "plain",
                    "filters": [],
                },
            ],
            "layout": [
                {"i": "w-batch-valid", "x": 0, "y": 0, "w": 3, "h": 4},
                {"i": "w-batch-wrong-source", "x": 3, "y": 0, "w": 3, "h": 4},
            ],
            "filters": [],
        }
        status, batch_saved = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            batch_payload,
            headers={"X-BI-Operation-Key": batch_action["id"]},
        )
        assert status == 200, batch_saved
        with closing(open_business_database(business_db)) as verification_connection:
            incomplete_batch_verification = verify_web_agent_action_result(
                verification_connection,
                batch_action,
                {"success": True, "result": {"widgetId": "w-batch-valid", "dashboardKey": "default"}},
                confirmed_after=confirmed_after,
                confirmation_high_water=batch_confirmation_high_water,
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
        assert incomplete_batch_verification["success"] is False, incomplete_batch_verification
        assert incomplete_batch_verification["verificationReceipt"]["status"] == "failed"

        status, reset_after_batch = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {**empty_dashboard_payload, "actionLogKey": "reset-after-batch-verification"},
            headers={"X-BI-Operation-Key": "reset-after-batch-verification"},
        )
        assert status == 200, reset_after_batch

        status, action_reported = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "action-result",
            "sessionKey": session_key,
            "previousRunKey": action_confirmed_result["agentRun"]["runKey"],
            "requestId": "request_action_1_result",
            "actionKey": "action-1",
            "action": first_action,
            "execution": {
                "success": False,
                "message": "业务写入响应丢失",
                "result": {
                    "widgetId": "w1",
                    "dashboardKey": "default",
                    "title": "客户端伪造标题",
                    "analysisReceipt": {
                        "status": "executed",
                        "definitionDigest": first_action["analysisDefinitionDigest"],
                        "rowCounts": {"input": 999999, "matched": 999999, "output": 999999},
                        "reconciliation": {"status": "passed", "difference": 0},
                    },
                },
            },
        })
        assert status == 202, action_reported
        first_action_result = wait_run(base_url, action_reported["agentRun"]["runKey"])
        first_action_workflow = first_action_result["agentRun"]["result"]["workflow"]
        assert first_action_workflow["stage"] == "awaiting_action_confirmation"
        assert first_action_workflow["completedActionCount"] == 1
        first_execution = first_action_result["agentRun"]["result"]["actionExecutions"]["action-1"]
        assert first_execution["status"] == "completed"
        assert first_execution["verificationReceipt"]["schema"] == ACTION_VERIFICATION_SCHEMA
        assert first_execution["verificationReceipt"]["status"] == "verified"
        assert first_execution["verificationReceipt"]["evidenceMode"] == "persisted-state+version-delta+scoped-audit"
        assert first_execution["verificationReceipt"]["audit"]["userWorkspaceKey"] == "user-main"
        assert first_execution["verificationReceipt"]["audit"]["workspaceKey"] == "main"
        assert first_execution["verificationReceipt"]["audit"]["objectKey"] == "default"
        assert first_execution["verificationReceipt"]["audit"]["requestKey"] == first_action["id"]
        assert set(first_execution["result"]) == {
            "dashboardKey", "widgetId", "widgetIds", "widgetCount", "dashboardVersion", "currentStateChanged",
            "verificationReceipt",
        }
        assert first_execution["result"]["widgetId"] == "w1"
        assert first_execution["result"]["widgetIds"] == ["w1"]
        assert first_execution["result"]["widgetCount"] == 1
        assert first_execution["result"]["dashboardVersion"]["actionLogKey"] == first_action["id"]
        assert first_execution["result"]["currentStateChanged"] is True
        action_receipt = first_execution["analysisReceipt"]
        assert action_receipt["status"] == "executed"
        assert action_receipt["definitionDigest"] == first_action["analysisDefinitionDigest"]
        assert action_receipt["rowCounts"] == {"input": 3, "matched": 3, "output": 1}

        status, replayed_widget_write = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            confirmed_dashboard_payload,
            headers={"X-BI-Operation-Key": first_action["id"]},
        )
        assert status == 200, replayed_widget_write
        assert replayed_widget_write["audit"]["replayed"] is True
        assert all(
            item["moduleKey"] != "w1"
            for item in replayed_widget_write["config"]["dashboardModules"]
        ), replayed_widget_write
        status, altered_widget_replay = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {
                **confirmed_dashboard_payload,
                "widgets": [
                    {**confirmed_dashboard_payload["widgets"][0], "title": "篡改的同键重放"},
                ],
            },
            headers={"X-BI-Operation-Key": first_action["id"]},
        )
        assert status == 409, altered_widget_replay
        assert altered_widget_replay["committed"] is False

        status, dashboard_saved = request_json(base_url, "POST", "/api/dashboard-modules", {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "widgets": [{
                "id": "w-reconciled",
                "type": "metric",
                "title": "金额",
                "tableKey": "table_1",
                "dataMode": "table",
                "aggregation": "count",
                "valueFormat": "plain",
                "filters": [],
                "analysisDefinition": first_action["analysisDefinition"],
                "analysisDefinitionDigest": first_action["analysisDefinitionDigest"],
                "analysisReceipt": first_action["analysisReceipt"],
                "analysisReceiptKey": first_action["analysisReceiptKey"],
            }],
            "layout": [{"i": "w-reconciled", "x": 0, "y": 0, "w": 3, "h": 4}],
            "filters": [],
        })
        assert status == 200, dashboard_saved
        saved_module = next(item for item in dashboard_saved["config"]["dashboardModules"] if item["moduleKey"] == "w-reconciled")
        saved_receipt = saved_module["config"]["analysisReceipt"]
        assert saved_receipt["status"] == "executed"
        assert saved_receipt["verificationLevel"] == "numeric-reconciled"
        assert saved_receipt["reconciliation"]["status"] == "passed"
        assert saved_receipt["reconciliation"]["difference"] == 0
        assert saved_receipt["rowCounts"] == {"input": 3, "matched": 3, "output": 1}

        filter_cases = [
            ("in", [10, 20], "金额", 2),
            ("between", [15, 30], "金额", 2),
            ("empty", "", "状态", 2),
            ("notEmpty", "", "状态", 1),
        ]
        filtered_widgets = []
        for index, (operator, value, field, expected) in enumerate(filter_cases, start=1):
            action = {
                "kind": "insert-widget",
                "tableKey": "table_1",
                "dashboardKey": "default",
                "widgetType": "metric",
                "title": f"筛选记录数 {operator}",
                "aggregation": "count",
                "valueFormat": "plain",
                "filters": [{"field": field, "operator": operator, "value": value}],
            }
            definition = compile_analysis_definition(
                question=f"统计 {field} {operator} 的记录数",
                commands=[{"action": action}],
                semantic_query_plan={"status": "ready", "autoExecutable": True},
                selected_table={"tableKey": "table_1", "name": "测试表"},
                selected_dashboard={"key": "default", "name": "测试看板"},
                confirmed=True,
            )
            receipt = build_analysis_receipt(definition)
            filtered_widgets.append({
                "id": f"w-filter-{index}",
                "type": "metric",
                "title": action["title"],
                "tableKey": "table_1",
                "dataMode": "table",
                "aggregation": "count",
                "valueFormat": "plain",
                "filters": action["filters"],
                "analysisDefinition": definition,
                "analysisDefinitionDigest": definition["definitionDigest"],
                "analysisReceipt": receipt,
                "analysisReceiptKey": receipt["receiptKey"],
                "expected": expected,
            })
        status, filtered_saved = request_json(base_url, "POST", "/api/dashboard-modules", {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "widgets": [{key: value for key, value in widget.items() if key != "expected"} for widget in filtered_widgets],
            "layout": [
                {"i": widget["id"], "x": (index - 1) * 3, "y": 0, "w": 3, "h": 4}
                for index, widget in enumerate(filtered_widgets, start=1)
            ],
            "filters": [],
        })
        assert status == 200, filtered_saved
        saved_by_key = {item["moduleKey"]: item for item in filtered_saved["config"]["dashboardModules"]}
        for widget in filtered_widgets:
            receipt = saved_by_key[widget["id"]]["config"]["analysisReceipt"]
            assert receipt["status"] == "executed", receipt
            assert receipt["verificationLevel"] == "numeric-reconciled", receipt
            assert receipt["reconciliation"]["status"] == "passed", receipt
            assert receipt["reconciliation"]["expected"] == widget["expected"], receipt
            assert receipt["reconciliation"]["difference"] == 0, receipt

        status, reset_before_second_action = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {**empty_dashboard_payload, "actionLogKey": "reset-before-second-action"},
            headers={"X-BI-Operation-Key": "reset-before-second-action"},
        )
        assert status == 200, reset_before_second_action

        status, second_confirmed = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "confirm-action",
            "sessionKey": session_key,
            "previousRunKey": first_action_result["agentRun"]["runKey"],
            "requestId": "request_action_2_confirm",
            "planDigest": plan_digest,
            "actionKey": "action-2",
            "action": second_action,
        })
        assert status == 202, second_confirmed
        second_confirmed_result = wait_run(base_url, second_confirmed["agentRun"]["runKey"])
        status, second_widget_saved = request_json(base_url, "POST", "/api/dashboard-modules", {
            "dashboardKey": "default",
            "dashboardName": "测试看板",
            "changeSource": "ai",
            "actionLogKey": second_action["id"],
            "widgets": [{
                "id": "w2",
                "type": second_action["widgetType"],
                "title": second_action["title"],
                "subtitle": "测试表",
                "tableKey": second_action["tableKey"],
                "dataMode": "table",
                "aggregation": second_action["aggregation"],
                "valueFormat": second_action["valueFormat"],
                "filters": [],
                "analysisDefinition": second_action["analysisDefinition"],
                "analysisDefinitionDigest": second_action["analysisDefinitionDigest"],
                "analysisReceipt": {
                    **second_action["analysisReceipt"],
                    "status": "stale",
                    "rowCounts": {"input": 888888, "matched": 888888, "output": 888888},
                    "reconciliation": {"status": "passed", "difference": 0},
                    "error": "客户端伪造过期回执",
                },
                "analysisReceiptKey": second_action["analysisReceiptKey"],
                "analysisSemanticKey": second_action["analysisSemanticKey"],
            }],
            "layout": [{"i": "w2", "x": 0, "y": 0, "w": 3, "h": 4, "minW": 2, "minH": 4}],
            "filters": [],
        }, headers={"X-BI-Operation-Key": second_action["id"]})
        assert status == 200, second_widget_saved
        second_server_receipt = next(
            item for item in second_widget_saved["config"]["dashboardModules"] if item["moduleKey"] == "w2"
        )["config"]["analysisReceipt"]
        assert second_server_receipt["origin"] == "abcd.dashboard-server.analysis-reconciliation/v1"
        assert second_server_receipt["status"] == "executed"
        assert second_server_receipt["rowCounts"]["input"] != 888888
        status, second_reported = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "action-result",
            "sessionKey": session_key,
            "previousRunKey": second_confirmed_result["agentRun"]["runKey"],
            "requestId": "request_action_2_result",
            "actionKey": "action-2",
            "action": second_action,
            "execution": {
                "success": True,
                "message": "第二张图已插入",
                "result": {"widgetId": "w2", "dashboardKey": "default"},
            },
        })
        assert status == 202, second_reported
        all_actions_result = wait_run(base_url, second_reported["agentRun"]["runKey"])
        all_actions = all_actions_result["agentRun"]["result"]
        assert all_actions["workflow"]["stage"] == "completed"
        assert all_actions["workflow"]["completedActionCount"] == 2
        assert set(all_actions["actionExecutions"]) == {"action-1", "action-2"}
        assert all_actions["actionExecutions"]["action-2"]["verificationReceipt"]["status"] == "verified"
        assert all_actions["actionExecutions"]["action-2"]["verificationReceipt"]["audit"]["requestKey"] == second_action["id"]

        status, metric_guard_dashboard = request_json(
            base_url,
            "POST",
            "/api/dashboards",
            {"name": "指标定义冻结回归看板"},
            headers={"X-BI-Operation-Key": "setup-metric-precondition-dashboard"},
        )
        assert status == 200, metric_guard_dashboard
        metric_dashboard_key = metric_guard_dashboard["createdDashboardKey"]
        status, metric_guard_initialized = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {
                "dashboardKey": metric_dashboard_key,
                "dashboardName": "指标定义冻结回归看板",
                "changeSource": "manual",
                "widgets": [],
                "layout": [],
                "filters": [],
                "actionLogKey": "initialize-metric-precondition-dashboard",
            },
            headers={"X-BI-Operation-Key": "initialize-metric-precondition-dashboard"},
        )
        assert status == 200, metric_guard_initialized
        metric_definition = metric_saved["savedMetricFormula"]
        metric_guard_action = {
            "kind": "insert-widget",
            "id": "web-action-metric-definition-precondition",
            "dashboardKey": metric_dashboard_key,
            "tableKey": "table_1",
            "widgetType": "metric",
            "title": "金额合计冻结",
            "metricKey": metric_definition["metricKey"],
            "metricName": metric_definition["name"],
            "aggregation": "sum",
            "valueFormat": "plain",
        }
        with closing(open_business_database(business_db)) as metric_guard_connection:
            metric_guard_high_water = capture_web_agent_confirmation_high_water(
                metric_guard_connection,
                metric_guard_action,
                action_key="metric-definition-precondition",
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
            assert metric_guard_high_water["widgetSemanticPrecondition"]["metricDefinitions"]
            persist_web_agent_execution_grant(
                metric_guard_connection,
                metric_guard_action,
                metric_guard_high_water,
            )
            metric_guard_connection.commit()
            metric_guard_before = {
                "widgets": metric_guard_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "versions": metric_guard_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_VERSION_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "audits": metric_guard_connection.execute(
                    f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                    (metric_guard_action["id"],),
                ).fetchone()[0],
            }
        status, metric_changed_after_confirmation = request_json(
            base_url,
            "POST",
            "/api/metric-formulas/table_1",
            {
                "action": "upsert",
                "expectedMetricRevision": metric_definition["metricRevision"],
                "metric": {
                    "metricKey": metric_definition["metricKey"],
                    "name": metric_definition["name"],
                    "formulaText": "SUM([金额]) * 2",
                    "source": "manual",
                    "enabled": True,
                },
            },
            headers={"X-BI-Operation-Key": "mutate-metric-after-agent-confirmation"},
        )
        assert status == 200, metric_changed_after_confirmation
        metric_guard_payload = {
            "dashboardKey": metric_dashboard_key,
            "dashboardName": "指标定义冻结回归看板",
            "changeSource": "ai",
            "actionLogKey": metric_guard_action["id"],
            "widgets": [{
                "id": "w-metric-definition-precondition",
                "type": "metric",
                "title": metric_guard_action["title"],
                "tableKey": "table_1",
                "dataMode": "table",
                "metricKey": metric_definition["metricKey"],
                "metricName": metric_definition["name"],
                "aggregation": "sum",
                "valueFormat": "plain",
                "filters": [],
            }],
            "layout": [{"i": "w-metric-definition-precondition", "x": 0, "y": 0, "w": 3, "h": 4}],
            "filters": [],
        }
        status, metric_guard_rejected = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            metric_guard_payload,
            headers={"X-BI-Operation-Key": metric_guard_action["id"]},
        )
        assert status == 409 and metric_guard_rejected["code"] == "WEB_AGENT_GRANT_BASELINE_CHANGED", metric_guard_rejected
        assert metric_guard_rejected["committed"] is False
        with closing(open_business_database(business_db)) as metric_guard_connection:
            metric_guard_after = {
                "widgets": metric_guard_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "versions": metric_guard_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_VERSION_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "audits": metric_guard_connection.execute(
                    f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                    (metric_guard_action["id"],),
                ).fetchone()[0],
            }
        assert metric_guard_after == metric_guard_before
        status, metric_restored = request_json(
            base_url,
            "POST",
            "/api/metric-formulas/table_1",
            {"action": "upsert", "metric": metric_definition,
             "expectedMetricRevision": metric_changed_after_confirmation["savedMetricFormula"]["metricRevision"]},
            headers={"X-BI-Operation-Key": "restore-metric-after-agent-precondition-test"},
        )
        assert status == 200, metric_restored

        reconciliation_definition_action = {
            "kind": "insert-widget",
            "tableKey": "table_1",
            "dashboardKey": metric_dashboard_key,
            "widgetType": "metric",
            "title": "服务端对账失败冻结",
            "aggregation": "count",
            "valueFormat": "plain",
            "filters": [{"field": "金额", "operator": "in", "value": [10, 20]}],
        }
        reconciliation_definition = compile_analysis_definition(
            question="统计金额为 10 或 20 的记录数",
            commands=[{"action": reconciliation_definition_action}],
            semantic_query_plan={"status": "ready", "autoExecutable": True},
            selected_table={"tableKey": "table_1", "name": "测试表"},
            selected_dashboard={"key": metric_dashboard_key, "name": "指标定义冻结回归看板"},
            confirmed=True,
        )
        reconciliation_failure_action = {
            **reconciliation_definition_action,
            "id": "web-action-analysis-reconciliation-failure",
            # Freeze a business mutation whose unfiltered result deliberately disagrees
            # with the independently compiled, filtered analysis definition.
            "filters": [],
            "analysisDefinition": reconciliation_definition,
            "analysisDefinitionDigest": reconciliation_definition["definitionDigest"],
        }
        with closing(open_business_database(business_db)) as reconciliation_connection:
            reconciliation_high_water = capture_web_agent_confirmation_high_water(
                reconciliation_connection,
                reconciliation_failure_action,
                action_key="analysis-reconciliation-failure",
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
            persist_web_agent_execution_grant(
                reconciliation_connection,
                reconciliation_failure_action,
                reconciliation_high_water,
            )
            reconciliation_connection.commit()
            reconciliation_before = {
                "widgets": reconciliation_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "versions": reconciliation_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_VERSION_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "audits": reconciliation_connection.execute(
                    f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                    (reconciliation_failure_action["id"],),
                ).fetchone()[0],
            }
        status, reconciliation_rejected = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {
                "dashboardKey": metric_dashboard_key,
                "dashboardName": "指标定义冻结回归看板",
                "changeSource": "ai",
                "actionLogKey": reconciliation_failure_action["id"],
                "widgets": [{
                    "id": "w-analysis-reconciliation-failure",
                    "type": "metric",
                    "title": reconciliation_failure_action["title"],
                    "tableKey": "table_1",
                    "dataMode": "table",
                    "aggregation": "count",
                    "valueFormat": "plain",
                    "filters": [],
                    "analysisDefinition": reconciliation_definition,
                    "analysisDefinitionDigest": reconciliation_definition["definitionDigest"],
                    "analysisReceipt": {
                        "status": "stale",
                        "rowCounts": {"input": 999999, "matched": 2, "output": 1},
                        "reconciliation": {"status": "passed", "difference": 0},
                    },
                }],
                "layout": [{"i": "w-analysis-reconciliation-failure", "x": 0, "y": 0, "w": 3, "h": 4}],
                "filters": [],
            },
            headers={"X-BI-Operation-Key": reconciliation_failure_action["id"]},
        )
        assert status == 409, reconciliation_rejected
        assert reconciliation_rejected["code"] == "WEB_AGENT_ANALYSIS_RECONCILIATION_FAILED", reconciliation_rejected
        assert reconciliation_rejected["committed"] is False
        with closing(open_business_database(business_db)) as reconciliation_connection:
            reconciliation_after = {
                "widgets": reconciliation_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "versions": reconciliation_connection.execute(
                    f'SELECT COUNT(*) FROM "{DASHBOARD_VERSION_TABLE}" WHERE "仪表盘键" = ?',
                    (metric_dashboard_key,),
                ).fetchone()[0],
                "audits": reconciliation_connection.execute(
                    f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                    (reconciliation_failure_action["id"],),
                ).fetchone()[0],
            }
        assert reconciliation_after == reconciliation_before

        def persist_direct_execution_grant(action: dict, action_key: str) -> dict:
            with closing(open_business_database(business_db)) as grant_connection:
                high_water = capture_web_agent_confirmation_high_water(
                    grant_connection,
                    action,
                    action_key=action_key,
                    user_workspace_key="user-main",
                    workspace_key="main",
                    actor="local-owner",
                    role="owner",
                )
                persist_web_agent_execution_grant(grant_connection, action, high_water)
                grant_connection.commit()
                return high_water

        check_preserved_cli_widget(base_url, business_db, metric_dashboard_key, persist_direct_execution_grant)

        calculated_injection_action = {
            "kind": "save-calculated-field",
            "id": "web-action-calculated-target-injection",
            "tableKey": "table_1",
            "name": "AI 隔离新字段",
            "label": "AI 隔离新字段",
            "formulaText": "[金额] + 1",
            "valueType": "number",
            "createdBy": "agent",
            "agentManaged": True,
        }
        calculated_injection_high_water = persist_direct_execution_grant(
            calculated_injection_action,
            "calculated-target-injection",
        )
        calculated_injection_target = calculated_injection_high_water["assetContract"]["targetKey"]
        calculated_victim_key = calculated_field["fieldKey"]
        with closing(open_business_database(business_db)) as calculated_connection:
            calculated_victim_before = tuple(calculated_connection.execute(
                f'SELECT * FROM "{dashboard_server.CALCULATED_FIELD_TABLE}" WHERE "字段键" = ?',
                (calculated_victim_key,),
            ).fetchone())
            assert calculated_victim_before is not None
        status, calculated_injection_rejected = request_json(
            base_url,
            "POST",
            "/api/calculated-fields/table_1",
            {
                "action": "upsert",
                "field": {
                    **{key: value for key, value in calculated_injection_action.items() if key not in {"kind", "id", "tableKey"}},
                    "fieldKey": calculated_victim_key,
                },
            },
            headers={"X-BI-Operation-Key": calculated_injection_action["id"]},
        )
        assert status == 409, calculated_injection_rejected
        assert calculated_injection_rejected["code"] == "WEB_AGENT_GRANT_INTENT_MISMATCH", calculated_injection_rejected
        assert calculated_injection_rejected["committed"] is False
        with closing(open_business_database(business_db)) as calculated_connection:
            assert tuple(calculated_connection.execute(
                f'SELECT * FROM "{dashboard_server.CALCULATED_FIELD_TABLE}" WHERE "字段键" = ?',
                (calculated_victim_key,),
            ).fetchone()) == calculated_victim_before
            assert calculated_connection.execute(
                f'SELECT COUNT(*) FROM "{dashboard_server.CALCULATED_FIELD_TABLE}" WHERE "字段键" = ?',
                (calculated_injection_target,),
            ).fetchone()[0] == 0
            assert calculated_connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                (calculated_injection_action["id"],),
            ).fetchone()[0] == 0

        calculated_dependency_action = {
            "kind": "save-calculated-field",
            "id": "web-action-calculated-dependency-drift",
            "tableKey": "table_1",
            "name": "AI 依赖冻结字段",
            "label": "AI 依赖冻结字段",
            "formulaText": "[绝对金额] + 1",
            "valueType": "number",
            "createdBy": "agent",
            "agentManaged": True,
        }
        calculated_dependency_high_water = persist_direct_execution_grant(
            calculated_dependency_action,
            "calculated-dependency-drift",
        )
        calculated_dependency_target = calculated_dependency_high_water["assetContract"]["targetKey"]
        status, calculated_dependency_changed = request_json(
            base_url,
            "POST",
            "/api/calculated-fields/table_1",
            {
                "action": "upsert",
                "field": {
                    **calculated_field,
                    "formulaText": "ABS([金额]) + 1",
                },
            },
            headers={"X-BI-Operation-Key": "mutate-calculated-dependency-after-confirmation"},
        )
        assert status == 200, calculated_dependency_changed
        status, calculated_dependency_rejected = request_json(
            base_url,
            "POST",
            "/api/calculated-fields/table_1",
            {
                "action": "upsert",
                "field": {
                    **{key: value for key, value in calculated_dependency_action.items() if key not in {"kind", "id", "tableKey"}},
                    "fieldKey": calculated_dependency_target,
                },
            },
            headers={"X-BI-Operation-Key": calculated_dependency_action["id"]},
        )
        assert status == 409, calculated_dependency_rejected
        assert calculated_dependency_rejected["code"] == "WEB_AGENT_GRANT_BASELINE_CHANGED", calculated_dependency_rejected
        with closing(open_business_database(business_db)) as calculated_connection:
            assert calculated_connection.execute(
                f'SELECT COUNT(*) FROM "{dashboard_server.CALCULATED_FIELD_TABLE}" WHERE "字段键" = ?',
                (calculated_dependency_target,),
            ).fetchone()[0] == 0
            assert calculated_connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                (calculated_dependency_action["id"],),
            ).fetchone()[0] == 0

        copy_drift_action = {
            "kind": "copy-view",
            "id": "web-action-copy-view-source-drift",
            "sourceViewKey": view_saved["createdViewKey"],
            "name": "AI 冻结来源复制视图",
            "tagName": "AI 冻结复制",
            "createdBy": "agent",
            "agentManaged": True,
        }
        copy_drift_high_water = persist_direct_execution_grant(copy_drift_action, "copy-view-source-drift")
        copy_drift_contract = copy_drift_high_water["assetContract"]
        copy_drift_source = copy_drift_contract["source"]
        copy_drift_target = copy_drift_contract["objectKey"]
        status, copy_source_changed = request_json(
            base_url,
            "POST",
            f"/api/table-views/{quote(view_saved['createdViewKey'], safe='')}",
            {"action": "update", "config": {"fields": ["状态"], "filters": []}},
            headers={"X-BI-Operation-Key": "mutate-copy-source-after-confirmation"},
        )
        assert status == 200, copy_source_changed
        status, copy_drift_rejected = request_json(
            base_url,
            "POST",
            "/api/table-views",
            {
                "moduleKey": copy_drift_source["模块键"],
                "tableKey": copy_drift_source["数据表键"],
                "name": copy_drift_action["name"],
                "tagName": copy_drift_action["tagName"],
                "config": json.loads(copy_drift_source["配置JSON"] or "{}"),
                "createdBy": "agent",
                "agentManaged": True,
            },
            headers={"X-BI-Operation-Key": copy_drift_action["id"]},
        )
        assert status == 409, copy_drift_rejected
        assert copy_drift_rejected["code"] == "WEB_AGENT_GRANT_BASELINE_CHANGED", copy_drift_rejected
        with closing(open_business_database(business_db)) as copy_connection:
            assert copy_connection.execute(
                f'SELECT COUNT(*) FROM "{TABLE_VIEW_TABLE}" WHERE "视图键" = ?',
                (copy_drift_target,),
            ).fetchone()[0] == 0
            assert copy_connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                (copy_drift_action["id"],),
            ).fetchone()[0] == 0

        relationship_preview_request = {
            "leftTableKey": "table_1",
            "rightTableKey": "table_2",
            "fieldMappings": [{"leftField": "状态", "rightField": "状态"}],
            "relationFilters": [],
            "preAggregation": None,
            "joinType": "left",
        }
        status, relationship_preview = request_json(
            base_url,
            "POST",
            "/api/relationship-preview",
            relationship_preview_request,
        )
        assert status == 200, relationship_preview
        relationship_action = {
            "kind": "save-relationship",
            "id": "web-action-relationship-contract",
            "name": "AI 受控新关系",
            **relationship_preview_request,
            "enabled": True,
            "createdBy": "agent",
        }
        relationship_high_water = persist_direct_execution_grant(relationship_action, "relationship-contract")
        relationship_target = relationship_high_water["assetContract"]["targetKey"]
        relationship_payload = {
            **{key: value for key, value in relationship_action.items() if key not in {"kind", "id"}},
            "relationKey": relationship_target,
            "validation": {
                "status": "validated",
                "validatedAt": datetime.now().isoformat(timespec="seconds"),
                "metrics": relationship_preview["relationshipPreview"]["metrics"],
            },
        }
        with closing(open_business_database(business_db)) as relationship_connection:
            relationship_victim_before = tuple(relationship_connection.execute(
                f'SELECT * FROM "{dashboard_server.RELATION_TABLE}" WHERE "关系键" = ?',
                (saved_relation["relationKey"],),
            ).fetchone())
            relationship_versions_before = relationship_connection.execute(
                f'SELECT COUNT(*) FROM "{DASHBOARD_VERSION_TABLE}"',
            ).fetchone()[0]
        status, relationship_key_rejected = request_json(
            base_url,
            "POST",
            "/api/relationships",
            {**relationship_payload, "relationKey": saved_relation["relationKey"]},
            headers={"X-BI-Operation-Key": relationship_action["id"]},
        )
        assert status == 409, relationship_key_rejected
        assert relationship_key_rejected["code"] == "WEB_AGENT_GRANT_INTENT_MISMATCH", relationship_key_rejected
        status, relationship_force_rejected = request_json(
            base_url,
            "POST",
            "/api/relationships",
            {
                **relationship_payload,
                "force": True,
                "migrateWidgets": True,
                "talentSync": None,
                "validationTrigger": "manual",
            },
            headers={"X-BI-Operation-Key": relationship_action["id"]},
        )
        assert status == 409, relationship_force_rejected
        assert relationship_force_rejected["code"] == "WEB_AGENT_GRANT_INTENT_MISMATCH", relationship_force_rejected
        with closing(open_business_database(business_db)) as relationship_connection:
            assert tuple(relationship_connection.execute(
                f'SELECT * FROM "{dashboard_server.RELATION_TABLE}" WHERE "关系键" = ?',
                (saved_relation["relationKey"],),
            ).fetchone()) == relationship_victim_before
            assert relationship_connection.execute(
                f'SELECT COUNT(*) FROM "{dashboard_server.RELATION_TABLE}" WHERE "关系键" = ?',
                (relationship_target,),
            ).fetchone()[0] == 0
            assert relationship_connection.execute(
                f'SELECT COUNT(*) FROM "{DASHBOARD_VERSION_TABLE}"',
            ).fetchone()[0] == relationship_versions_before
            assert relationship_connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                (relationship_action["id"],),
            ).fetchone()[0] == 0

        index_action = {
            "kind": "create-index",
            "id": "web-action-index-precreated-after-confirmation",
            "tableKey": "table_1",
            "field": "状态",
        }
        index_high_water = persist_direct_execution_grant(index_action, "index-precreated-after-confirmation")
        index_name = index_high_water["assetContract"]["targetKey"]
        index_input = {"tableKey": "table_1", "field": "状态"}
        index_headers = {"X-BI-Operation-Key": "precreate-index-after-agent-confirmation"}

        def fail_index_export(response):
            assert (dashboard_server.active_user_workspace_key(), dashboard_server.active_workspace_key()) == (
                DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
            )
            assert not ({"createdIndex", "audit", "warnings"} & response.keys())
            raise OSError("合成索引写出失败")

        index_warning = "索引创建已提交，但运行时载荷文件刷新失败：合成索引写出失败"
        with patch.object(dashboard_server, "write_payload_files", side_effect=fail_index_export) as attempted:
            status, index_preview = request_json(base_url, "POST", "/api/indexes", {**index_input, "dryRun": True},
                                                 headers=index_headers)
            assert status == 200 and index_preview["dryRun"] is True and index_preview["indexPlan"]["willCreate"], index_preview
            attempted.assert_not_called()
            status, index_precreated = request_json(base_url, "POST", "/api/indexes", index_input, headers=index_headers)
            assert status == 200 and index_precreated["createdIndex"] == {**index_input, "indexName": index_name, "created": True}, index_precreated
            assert index_precreated["warnings"] == [index_warning] and not index_precreated["audit"]["replayed"], index_precreated
            status, index_replayed = request_json(base_url, "POST", "/api/indexes", index_input, headers=index_headers)
            assert status == 200 and index_replayed["createdIndex"] == {**index_precreated["createdIndex"], "created": False}, index_replayed
            assert index_replayed["audit"] == {**index_precreated["audit"], "replayed": True}, index_replayed
            assert index_replayed["warnings"] == [index_warning], index_replayed
            assert attempted.call_count == 2
        with closing(open_business_database(business_db)) as index_connection:
            assert database_index_exists(index_connection, index_name)
        status, index_rejected = request_json(
            base_url,
            "POST",
            "/api/indexes",
            {"tableKey": "table_1", "field": "状态"},
            headers={"X-BI-Operation-Key": index_action["id"]},
        )
        assert status == 409, index_rejected
        assert index_rejected["code"] == "WEB_AGENT_GRANT_BASELINE_CHANGED", index_rejected
        with closing(open_business_database(business_db)) as index_connection:
            assert database_index_exists(index_connection, index_name)
            assert index_connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                (index_action["id"],),
            ).fetchone()[0] == 0

        status, deletion_history_dashboard = request_json(
            base_url,
            "POST",
            "/api/dashboards",
            {"name": "删除历史回放看板"},
            headers={"X-BI-Operation-Key": "setup-delete-history-dashboard"},
        )
        assert status == 200, deletion_history_dashboard
        deletion_history_dashboard_key = deletion_history_dashboard["createdDashboardKey"]
        deletion_history_action = {
            "kind": "delete-dashboard",
            "id": "web-action-delete-dashboard-history",
            "dashboardKey": deletion_history_dashboard_key,
        }
        deletion_history_high_water = persist_direct_execution_grant(
            deletion_history_action,
            "delete-dashboard-history",
        )
        status, deletion_history_deleted = request_json(
            base_url,
            "POST",
            f"/api/dashboards/{quote(deletion_history_dashboard_key, safe='')}",
            {"action": "delete"},
            headers={"X-BI-Operation-Key": deletion_history_action["id"]},
        )
        assert status == 200, deletion_history_deleted
        with closing(open_business_database(business_db)) as deletion_connection:
            first_delete_verification = verify_web_agent_action_result(
                deletion_connection,
                deletion_history_action,
                {"success": False, "message": "删除响应丢失"},
                confirmation_high_water=deletion_history_high_water,
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
            assert first_delete_verification["success"] is True, first_delete_verification
            delete_audit_event_id = first_delete_verification["result"]["deleteAuditEventId"]
            deletion_connection.execute(
                f'INSERT INTO "{DASHBOARD_CONFIG_TABLE}" '
                '("配置键", "配置JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?)',
                (
                    deletion_history_dashboard_key,
                    json.dumps({"schemaVersion": 1, "name": "同键合法重建看板", "sort": 99, "filters": []}),
                    datetime.now().isoformat(timespec="seconds"),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            deletion_connection.commit()
            recreated_delete_verification = verify_web_agent_action_result(
                deletion_connection,
                deletion_history_action,
                {"success": False, "message": "迟到的 action-result"},
                confirmation_high_water=deletion_history_high_water,
                user_workspace_key="user-main",
                workspace_key="main",
                actor="local-owner",
                role="owner",
            )
            assert recreated_delete_verification["success"] is True, recreated_delete_verification
            assert recreated_delete_verification["result"]["currentStateChanged"] is True
            assert recreated_delete_verification["result"]["deleteAuditEventId"] == delete_audit_event_id
            assert recreated_delete_verification["verificationReceipt"]["audit"]["requestKey"] == deletion_history_action["id"]

        status, slow = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "start-request",
            "prompt": "慢任务",
            "sessionKey": session_key,
            "requestId": "request_slow",
        })
        assert status == 202
        slow_key = slow["agentRun"]["runKey"]
        wait_run(base_url, slow_key, expected={"running"})
        status, cancel = request_json(base_url, "POST", f"/api/web-agent/runs/{slow_key}/cancel", {})
        assert status == 200 and cancel["agentRun"]["cancelRequested"] is True
        canceled = wait_run(base_url, slow_key)
        assert canceled["agentRun"]["status"] == "canceled"
        assert canceled["agentRun"]["result"]["workflow"]["stage"] == "canceled"

        status, timed_out = request_json(base_url, "POST", "/api/web-agent/runs", {
            "eventType": "start-request",
            "prompt": "超时任务",
            "sessionKey": session_key,
            "requestId": "request_timeout",
        })
        assert status == 202, timed_out
        timed_out_result = wait_run(base_url, timed_out["agentRun"]["runKey"])
        assert timed_out_result["agentRun"]["status"] == "timed-out", timed_out_result
        result_before_cancel = timed_out_result["agentRun"]["result"]
        status, timeout_cancel = request_json(
            base_url,
            "POST",
            f"/api/web-agent/runs/{timed_out['agentRun']['runKey']}/cancel",
            {},
        )
        assert status == 200 and timeout_cancel["agentRun"]["status"] == "timed-out", timeout_cancel
        assert timeout_cancel["agentRun"]["result"] == result_before_cancel

        status, session_saved = request_json(base_url, "POST", "/api/web-agent/session", {
            "sessionKey": session_key,
            "keep": True,
            "expectedVersion": 0,
            "workflowKey": second_result["workflow"]["workflowKey"],
            "snapshot": {
                "prompt": "统计金额",
                "workflow": second_result["workflow"],
                "agentAsk": second_result["agentAsk"],
            },
        })
        assert status == 200 and session_saved["agentSession"]["version"] == 1
        status, session_read = request_json(base_url, "GET", f"/api/web-agent/session?{urlencode({'sessionKey': session_key})}")
        assert status == 200 and session_read["agentSession"]["sessionKey"] == session_key
        assert session_read["agentSession"]["currentRunKey"] == ""
        assert "restoreAnchorRunKey" not in session_read["agentSession"]

        restore_session_key = "session_long_restore"
        restore_workflow_key = "workflow_long_restore"
        previous_restore_run_key = ""
        with closing(open_business_database(business_db)) as restore_connection:
            with restore_connection:
                for index in range(24):
                    restore_run_key = f"run_long_restore_{index:02d}"
                    restore_request = {
                        "eventType": "start-request" if index == 0 else "confirm-action",
                        "workflowState": {"workflowKey": restore_workflow_key},
                    }
                    if previous_restore_run_key:
                        restore_request["previousRunKey"] = previous_restore_run_key
                    create_run(
                        restore_connection,
                        run_key=restore_run_key,
                        session_key=restore_session_key,
                        workflow_key=restore_workflow_key,
                        kind="web-agent.ask",
                        title="长会话恢复",
                        request=restore_request,
                        request_id=f"request_long_restore_{index:02d}",
                        timestamp=f"2026-08-27T11:{index:02d}:00",
                        user_workspace_key="user-main",
                        workspace_key="main",
                        actor="local-owner",
                        role="owner",
                    )
                    previous_restore_run_key = restore_run_key
                orphan_run_key = "run_long_restore_orphan"
                create_run(
                    restore_connection,
                    run_key=orphan_run_key,
                    session_key=restore_session_key,
                    workflow_key=restore_workflow_key,
                    kind="web-agent.ask",
                    title="父运行缺失的历史记录",
                    request={"eventType": "confirm-action", "previousRunKey": "run_missing_restore_parent"},
                    timestamp="2026-08-27T10:59:00",
                    user_workspace_key="user-main",
                    workspace_key="main",
                    actor="local-owner",
                    role="owner",
                )

        recent_restore_keys = [f"run_long_restore_{index:02d}" for index in range(23, 3, -1)]
        for version, (current_key, session_workflow_key, expected_anchor) in enumerate((
            (previous_restore_run_key, restore_workflow_key, previous_restore_run_key),
            ("run_long_restore_00", restore_workflow_key, "run_long_restore_00"),
            (orphan_run_key, restore_workflow_key, None),
            ("run_long_restore_00", "replaced_workflow", None),
            ("run_long_restore_00", "", "run_long_restore_00"),
        )):
            status, restore_session_saved = request_json(base_url, "POST", "/api/web-agent/session", {
                "sessionKey": restore_session_key,
                "keep": True,
                "expectedVersion": version,
                "workflowKey": session_workflow_key,
                "currentRunKey": current_key,
                "snapshot": {"workflow": {"workflowKey": restore_workflow_key}},
            })
            assert status == 200 and restore_session_saved["agentSession"]["version"] == version + 1
            status, restore_session_read = request_json(
                base_url,
                "GET",
                f"/api/web-agent/session?{urlencode({'sessionKey': restore_session_key})}",
            )
            assert status == 200, restore_session_read
            assert restore_session_read["agentSession"]["currentRunKey"] == current_key
            if expected_anchor is None:
                assert "restoreAnchorRunKey" not in restore_session_read["agentSession"]
            else:
                assert restore_session_read["agentSession"]["restoreAnchorRunKey"] == expected_anchor
            expected_keys = recent_restore_keys if current_key in recent_restore_keys else [*recent_restore_keys, current_key]
            assert [item["runKey"] for item in restore_session_read["recentRuns"]] == expected_keys

        status, knowledge = request_json(base_url, "POST", "/api/business-knowledge", {
            "knowledgeKey": "rule_percent",
            "kind": "business-rule",
            "name": "百分比内部值",
            "body": "20% 等于 0.2",
            "bindings": {"tables": ["table_1"], "fields": [{"tableKey": "table_1", "field": "金额"}]},
            "priority": 100,
        })
        assert status == 201 and knowledge["businessKnowledgeEntry"]["version"] == 1
        status, context = request_json(base_url, "POST", "/api/business-context/preview", {
            "prompt": "统计20%以下",
            "tableKeys": ["table_1"],
            "fields": [{"tableKey": "table_1", "field": "金额"}],
        })
        assert status == 200 and context["businessContext"]["receipt"]["knowledgeKeys"] == ["rule_percent"]

        status, capabilities = request_json(base_url, "GET", "/api/chart-capabilities")
        assert status == 200 and capabilities["chartCapabilities"]["schema"] == "chart-capabilities/v1"

        assert_session_clear_commits_before_reply(base_url, project_root, business_db, session_key)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        test_scheduler.shutdown()
        dashboard_server.web_agent_scheduler = previous_scheduler_factory
        dashboard_server.ROOT = previous_root
        dashboard_server.DB_PATH = previous_db
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
        dashboard_server.TABLE_QUERY_CACHE.clear()
        gc.collect()
        time.sleep(0.2)

def assert_cancel_once_across_context_schedulers() -> None:
    from benchmark_large_data import request_get_json, request_json_error, temporary_dashboard_server
    from web_agent import runs as run_store

    entered = threading.Event()
    release = threading.Event()

    def parked_handler(context, _payload):
        entered.set()
        assert release.wait(15)
        context.check_canceled()
        return {}

    def handler_registry():
        return TaskHandlerRegistry(iter([
            TaskHandlerDefinition("web-agent.ask", parked_handler, allowed_backends=frozenset({"thread"})),
        ]))

    with tempfile.TemporaryDirectory(prefix="agent-cancel-", dir=ROOT / "tmp") as temporary:
        project = Path(temporary)
        with (
            patch.object(dashboard_server, "build_operation_handler_registry", handler_registry),
            temporary_dashboard_server(project, project / "control.sqlite") as base_url,
        ):
            try:
                def save_pack(key: str) -> None:
                    status, saved = request_json_error(base_url, "/api/preferences", {
                        "scope": "workspace", "preferences": {"domainEnhancementPackKey": key},
                        "requestKey": f"cancel-context-{key}",
                    }, 10)
                    assert status == 200 and saved["savedPreferences"]["domainEnhancementPackKey"] == key, saved

                save_pack("none")
                status, created = request_json_error(base_url, "/api/web-agent/runs", {
                    "eventType": "start-request", "prompt": "synthetic cancel wait", "requestId": "cancel-context-fixture",
                }, 10)
                assert status == 202, created
                assert entered.wait(7), "the old context worker never started"
                run_key = created["agentRun"]["runKey"]
                run_path = f"/api/web-agent/runs/{run_key}"
                before_cancel = request_get_json(base_url, run_path, 8)
                assert before_cancel["agentRun"]["status"] == "running"
                append_event = run_store._append_event_locked

                def duplicate_cancel_event(connection, key, **event):
                    saved = append_event(connection, key, **event)
                    if key == run_key and event["event_type"] == "cancel-requested":
                        connection.execute(
                            f'INSERT INTO "{run_store.EVENT_TABLE}" SELECT * FROM "{run_store.EVENT_TABLE}" '
                            'WHERE "运行键" = ? AND "序号" = ?',
                            (key, saved["sequence"]),
                        )
                    return saved

                with patch.object(run_store, "_append_event_locked", duplicate_cancel_event):
                    status, failed = request_json_error(base_url, f"{run_path}/cancel", {}, 10)
                assert status == 500 and failed["code"] == "WEB_AGENT_FAILED", failed
                assert "duplicate key" in failed["error"].lower(), failed
                assert request_get_json(base_url, run_path, 8) == before_cancel

                save_pack("apparel-ecommerce")
                status, canceled = request_json_error(base_url, f"{run_path}/cancel", {}, 10)
                assert status == 200 and canceled["agentRun"]["status"] == "canceled", canceled
                assert canceled["agentRun"]["result"]["workflow"]["stage"] == "canceled", canceled
                events = [event["type"] for event in request_get_json(base_url, run_path, 8)["events"]]
                assert events.count("cancel-requested") == events.count("canceled") == 1, events
            finally:
                release.set()
                dashboard_server.shutdown_web_agent_schedulers(wait=True)


assert_cancel_once_across_context_schedulers()
print("WebAgent HTTP regression: ok")

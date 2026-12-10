from __future__ import annotations

import gc
import json
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import dashboard_server  # noqa: E402
import storage_engine as storage_engine_module  # noqa: E402
import workspace_registry as workspace_registry_module  # noqa: E402
from runtime_dependencies import load_duckdb  # noqa: E402
from web_agent.application_service import execute_web_agent_workflow_step  # noqa: E402
from web_agent.context import build_web_agent_context_receipt  # noqa: E402
from web_agent.runs import WebAgentRunStore  # noqa: E402
from operation_runtime import (  # noqa: E402
    OperationScheduler,
    TaskHandlerDefinition,
    TaskHandlerRegistry,
    ThreadBackend,
)
from workspace_registry import (  # noqa: E402
    create_user_workspace,
    create_workspace,
    load_workspace_registry,
    resolve_workspace_storage_path,
    set_user_workspace_member,
)


CONTROLLED_DUCKDB = load_duckdb(ROOT)
dashboard_server.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
storage_engine_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
workspace_registry_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB


def request_json(
    base_url: str,
    method: str,
    path: str,
    payload: dict | None = None,
    *,
    user_key: str,
    workspace_key: str,
    token: str,
) -> tuple[int, dict]:
    headers = {
        "Content-Type": "application/json",
        "X-BI-User-Workspace-Key": user_key,
        "X-BI-Workspace-Key": workspace_key,
        "X-BI-User-Workspace-Token": token,
    }
    request = Request(
        f"{base_url}{path}",
        data=json.dumps(payload or {}).encode("utf-8") if method != "GET" else None,
        headers=headers,
        method=method,
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


def login(base_url: str, user_key: str, member_key: str, password: str) -> dict:
    request = Request(
        f"{base_url}/api/user-workspaces/{user_key}/verify",
        data=json.dumps({"memberKey": member_key, "password": password}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        payload = json.loads(response.read().decode("utf-8"))
    assert payload["memberKey"] == member_key
    return payload


def wait_run(base_url: str, run_key: str, *, user_key: str, workspace_key: str, token: str) -> dict:
    deadline = time.time() + 5
    latest: dict = {}
    while time.time() < deadline:
        status, payload = request_json(
            base_url,
            "GET",
            f"/api/web-agent/runs/{run_key}",
            user_key=user_key,
            workspace_key=workspace_key,
            token=token,
        )
        assert status == 200, payload
        latest = payload["agentRun"]
        if latest["status"] in {"succeeded", "failed", "canceled"}:
            return latest
        time.sleep(0.03)
    raise AssertionError(f"agent run timeout: {latest}")


def fake_analysis_plan(prompt: str, _database_path: Path, **_kwargs) -> dict:
    return {
        "question": prompt,
        "intent": "analysis",
        "matched": {
            "table": None,
            "dashboard": None,
            "referencedFields": [],
            "tableCandidates": [],
            "fieldCandidates": [],
            "dashboardCandidates": [],
        },
        "recommendedCommands": [],
        "notes": [],
        "requiresConfirmation": False,
        "llmPlan": {
            "enabled": True,
            "ok": True,
            "plan": {
                "summary": "只读分析需要先确认对象",
                "analysisPlan": [],
                "suggestedCharts": [],
                "safeCommands": [],
                "needsClarification": True,
            },
        },
    }


with tempfile.TemporaryDirectory(prefix="abcd-web-agent-isolation-") as temporary:
    project_root = Path(temporary)
    main_db = project_root / "main.sqlite"
    main_db.touch()
    default_database = project_root / "workspaces" / "user-main" / "main" / "workspace.duckdb"
    default_database.parent.mkdir(parents=True, exist_ok=True)
    CONTROLLED_DUCKDB.connect(str(default_database)).close()
    load_workspace_registry(project_root, main_db)
    user_a, workspace_a1 = create_user_workspace(
        project_root, main_db, "用户 A", password="owner-a", source_workspace_key="main"
    )
    workspace_a2 = create_workspace(
        project_root,
        main_db,
        "用户 A 第二沙盒",
        mode="blank",
        source_workspace_key=workspace_a1["key"],
        user_workspace_key=user_a["key"],
    )
    user_b, workspace_b1 = create_user_workspace(
        project_root, main_db, "用户 B", password="owner-b", source_workspace_key="main"
    )
    set_user_workspace_member(
        project_root, user_a["key"], "viewer-a", "查看者 A", "viewer", password="viewer-a"
    )
    set_user_workspace_member(
        project_root, user_a["key"], "editor-a", "编辑者 A", "editor", password="editor-a"
    )

    previous_root = dashboard_server.ROOT
    previous_db = dashboard_server.DB_PATH
    previous_scheduler_factory = dashboard_server.web_agent_scheduler
    dashboard_server.ROOT = project_root
    dashboard_server.DB_PATH = main_db
    _, missing_workspace_db = resolve_workspace_storage_path(
        project_root,
        main_db,
        workspace_a2["key"],
        expected_user_workspace_key=user_a["key"],
    )
    missing_workspace_backup = missing_workspace_db.with_suffix(".missing-regression-backup")
    missing_workspace_db.replace(missing_workspace_backup)
    try:
        assert dashboard_server.registered_web_agent_targets(
            user_a["key"],
            workspace_a2["key"],
        ) == [(missing_workspace_db, user_a["key"], workspace_a2["key"])]
    finally:
        missing_workspace_backup.replace(missing_workspace_db)
    test_schedulers: dict[tuple[str, str, str], OperationScheduler] = {}

    def test_scheduler_factory(
        database_path,
        user_workspace_key=None,
        workspace_key=None,
        *,
        context_receipt=None,
    ):
        resolved_path = Path(database_path).resolve()
        resolved_user_key = str(user_workspace_key or dashboard_server.active_user_workspace_key())
        resolved_workspace_key = str(workspace_key or dashboard_server.active_workspace_key())
        identity = (str(resolved_path), resolved_user_key, resolved_workspace_key)
        if identity in test_schedulers:
            return test_schedulers[identity]

        def execute_fake_agent_task(context, task_payload):
            return execute_web_agent_workflow_step(
                context,
                task_payload,
                database_path=resolved_path,
                workspace_key=resolved_workspace_key,
                workspace_info={
                    "userWorkspaceKey": resolved_user_key,
                    "key": resolved_workspace_key,
                },
                web_agent_context_receipt=build_web_agent_context_receipt(
                    "none",
                    user_workspace_key=resolved_user_key,
                    workspace_key=resolved_workspace_key,
                ),
                planner=fake_analysis_plan,
            )

        scheduler = OperationScheduler(
            durable_store=WebAgentRunStore(resolved_path, resolved_user_key, resolved_workspace_key),
            handler_registry=TaskHandlerRegistry(iter([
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
            ])),
            backends={
                "thread": ThreadBackend(
                    max_workers=1,
                    context_digest_provider=lambda _task_spec: dashboard_server.web_agent_operation_context_digest(
                        resolved_path,
                        resolved_user_key,
                        resolved_workspace_key,
                    ),
                ),
            },
        )
        test_schedulers[identity] = scheduler
        return scheduler

    dashboard_server.web_agent_scheduler = test_scheduler_factory
    dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
    dashboard_server.USER_WORKSPACE_SESSIONS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard_server.DashboardHandler)
    server.daemon_threads = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        owner_a = login(base_url, user_a["key"], "local-owner", "owner-a")
        viewer_a = login(base_url, user_a["key"], "viewer-a", "viewer-a")
        editor_a = login(base_url, user_a["key"], "editor-a", "editor-a")
        owner_b = login(base_url, user_b["key"], "local-owner", "owner-b")

        common_a1 = {
            "user_key": user_a["key"],
            "workspace_key": workspace_a1["key"],
        }
        status, capabilities = request_json(
            base_url, "GET", "/api/chart-capabilities", token=viewer_a["token"], **common_a1
        )
        assert status == 200 and capabilities["chartCapabilities"]["schema"] == "chart-capabilities/v1"

        status, context = request_json(
            base_url,
            "POST",
            "/api/business-context/preview",
            {"prompt": "读取当前业务规则"},
            token=viewer_a["token"],
            **common_a1,
        )
        assert status == 200 and "businessContext" in context

        knowledge_request = {
            "kind": "business-rule",
            "name": "退款比例规则",
            "body": "20% 在内部比例口径中等于 0.2。",
            "bindings": {"tables": ["table_31"]},
            "status": "active",
            "enabled": True,
            "priority": 100,
        }
        status, _ = request_json(
            base_url,
            "POST",
            "/api/business-knowledge",
            knowledge_request,
            token=viewer_a["token"],
            **common_a1,
        )
        assert status == 403, "viewer must not create business knowledge"

        status, created = request_json(
            base_url,
            "POST",
            "/api/business-knowledge",
            knowledge_request,
            token=editor_a["token"],
            **common_a1,
        )
        assert status == 201, created
        knowledge_key = created["businessKnowledgeEntry"]["knowledgeKey"]

        status, knowledge = request_json(
            base_url, "GET", "/api/business-knowledge", token=viewer_a["token"], **common_a1
        )
        assert status == 200 and [item["knowledgeKey"] for item in knowledge["businessKnowledge"]] == [knowledge_key]

        status, _ = request_json(
            base_url,
            "POST",
            f"/api/business-knowledge/{knowledge_key}",
            {"action": "delete"},
            token=editor_a["token"],
            **common_a1,
        )
        assert status == 403, "editor must not permanently delete business knowledge"

        session_key = "session_workspace_isolation"
        status, saved_session = request_json(
            base_url,
            "POST",
            "/api/web-agent/session",
            {"sessionKey": session_key, "keep": True, "expectedVersion": 0, "snapshot": {"prompt": "A1"}},
            token=viewer_a["token"],
            **common_a1,
        )
        assert status == 200 and saved_session["agentSession"]["version"] == 1

        status, conflict = request_json(
            base_url,
            "POST",
            "/api/web-agent/session",
            {"sessionKey": session_key, "keep": True, "expectedVersion": 0, "snapshot": {"prompt": "stale"}},
            token=viewer_a["token"],
            **common_a1,
        )
        assert status == 409 and conflict.get("code") == "SESSION_VERSION_CONFLICT", conflict

        status, created_run = request_json(
            base_url,
            "POST",
            "/api/web-agent/runs",
            {
                "eventType": "start-request",
                "prompt": "只读分析",
                "sessionKey": session_key,
                "requestId": "viewer-read-only-run",
                "keepSession": True,
            },
            token=viewer_a["token"],
            **common_a1,
        )
        assert status == 202, created_run
        completed_run = wait_run(
            base_url,
            created_run["agentRun"]["runKey"],
            token=viewer_a["token"],
            **common_a1,
        )
        assert completed_run["status"] == "succeeded"

        status, _ = request_json(
            base_url,
            "POST",
            "/api/dashboard-modules",
            {"dashboardKey": "default", "modules": []},
            token=viewer_a["token"],
            **common_a1,
        )
        assert status == 403, "viewer agent access must not bypass dashboard write protection"

        common_a2 = {
            "user_key": user_a["key"],
            "workspace_key": workspace_a2["key"],
            "token": viewer_a["token"],
        }
        status, isolated_knowledge = request_json(base_url, "GET", "/api/business-knowledge", **common_a2)
        assert status == 200 and isolated_knowledge["businessKnowledge"] == []
        status, isolated_session = request_json(
            base_url, "GET", f"/api/web-agent/session?sessionKey={session_key}", **common_a2
        )
        assert status == 404 and isolated_session.get("code") == "SESSION_NOT_FOUND"
        status, isolated_runs = request_json(
            base_url, "GET", f"/api/web-agent/runs?sessionKey={session_key}", **common_a2
        )
        assert status == 200 and isolated_runs["agentRuns"] == []

        status, _ = request_json(
            base_url,
            "GET",
            "/api/business-knowledge",
            user_key=user_b["key"],
            workspace_key=workspace_a1["key"],
            token=owner_b["token"],
        )
        assert status == 400, "a user workspace must not address another user's sandbox"

        knowledge_route = f"/api/business-knowledge/{knowledge_key}"
        confirmed_version = created["businessKnowledgeEntry"]["version"]
        status, edited = request_json(
            base_url, "POST", knowledge_route,
            {"body": "说明已经更新。", "expectedVersion": confirmed_version},
            token=editor_a["token"], **common_a1,
        )
        assert status == 200 and edited["businessKnowledgeEntry"]["version"] == confirmed_version + 1, edited
        deletion = {"action": "delete", "expectedVersion": confirmed_version, "requestKey": "owner-delete-knowledge"}
        status, stale = request_json(base_url, "POST", knowledge_route, deletion, token=owner_a["token"], **common_a1)
        assert status == 409 and stale["code"] == "KNOWLEDGE_VERSION_CONFLICT", stale
        status, current = request_json(base_url, "GET", "/api/business-knowledge", token=owner_a["token"], **common_a1)
        assert status == 200 and current["businessKnowledge"] == [edited["businessKnowledgeEntry"]], current

        deletion["expectedVersion"] = edited["businessKnowledgeEntry"]["version"]
        status, deleted = request_json(base_url, "POST", knowledge_route, deletion, token=owner_a["token"], **common_a1)
        assert status == 200 and deleted["deleted"] is True and not deleted["audit"]["replayed"], deleted
        status, replay = request_json(base_url, "POST", knowledge_route, deletion, token=owner_a["token"], **common_a1)
        assert status == 200 and replay["deleted"] is True and replay["audit"]["replayed"], replay
        assert replay["audit"]["eventKey"] == deleted["audit"]["eventKey"], replay

        status, b_knowledge = request_json(
            base_url,
            "GET",
            "/api/business-knowledge",
            user_key=user_b["key"],
            workspace_key=workspace_b1["key"],
            token=owner_b["token"],
        )
        assert status == 200 and b_knowledge["businessKnowledge"] == []

        registry_file = project_root / "workspaces" / "registry.json"
        registry_baseline = registry_file.read_text(encoding="utf-8")
        corruption_cases = (
            ("blank database path", "databasePath", "", "缺少数据库路径"),
            (
                "out-of-root database path",
                "databasePath",
                str(project_root.parent / "outside-workspace.duckdb"),
                "数据库路径越界",
            ),
            ("empty workspace key", "key", "", "工作区键格式错误"),
            ("invalid workspace key", "key", "invalid workspace key!", "工作区键格式错误"),
        )
        try:
            for label, field, value, expected_error in corruption_cases:
                corrupted_registry = json.loads(registry_baseline)
                corrupted_workspace = next(
                    item
                    for item in corrupted_registry["workspaces"]
                    if item.get("key") == workspace_a2["key"]
                )
                corrupted_workspace[field] = value
                registry_file.write_text(
                    json.dumps(corrupted_registry, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                status, rejected = request_json(
                    base_url,
                    "POST",
                    f"/api/workspaces/{workspace_a2['key']}",
                    {"action": "archive"},
                    user_key=user_a["key"],
                    workspace_key=workspace_a1["key"],
                    token=owner_a["token"],
                )
                assert status == 400, (label, rejected)
                assert expected_error in rejected["error"], (label, rejected)
                persisted_registry = json.loads(registry_file.read_text(encoding="utf-8"))
                persisted_workspace = next(
                    item
                    for item in persisted_registry["workspaces"]
                    if item.get("name") == workspace_a2["name"]
                )
                assert persisted_workspace["status"] == "active", (
                    label,
                    persisted_workspace,
                )
        finally:
            registry_file.write_text(registry_baseline, encoding="utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        dashboard_server.ROOT = previous_root
        dashboard_server.DB_PATH = previous_db
        for scheduler in test_schedulers.values():
            scheduler.shutdown()
        dashboard_server.web_agent_scheduler = previous_scheduler_factory
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
        dashboard_server.USER_WORKSPACE_SESSIONS.clear()
        dashboard_server.TABLE_QUERY_CACHE.clear()
        gc.collect()
        time.sleep(0.2)

print("WebAgent workspace HTTP regression: ok")

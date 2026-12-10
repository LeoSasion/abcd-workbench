from __future__ import annotations

import sys
import tempfile
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import dashboard_server  # noqa: E402
import runtime_dependencies  # noqa: E402
from runtime_dependencies import load_duckdb  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor  # noqa: E402
from web_agent.runs import (  # noqa: E402
    EVENT_TABLE,
    RUN_CANCELED,
    RUN_CANCELING,
    RUN_FAILED,
    RUN_TABLE,
    create_run,
    get_run,
    mark_running,
    request_cancel,
)
from workspace_database import connect_workspace_database  # noqa: E402
from workspace_registry import create_workspace, load_workspace_registry, resolve_workspace_storage_path  # noqa: E402


def open_db(path: Path, workspace_key: str):
    return connect_workspace_database(
        WorkspaceStorageDescriptor("duckdb", path, "user-main", workspace_key),
        purpose="web-agent-startup-regression",
        project_root=path.parents[3],
    )


repository_dependency_loader = runtime_dependencies.load_runtime_dependency
runtime_dependencies.load_runtime_dependency = lambda name, project_root=None: repository_dependency_loader(
    name,
    ROOT,
)

with tempfile.TemporaryDirectory(prefix="abcd-web-agent-startup-") as temporary:
    project_root = Path(temporary)
    main_db = project_root / "main.sqlite"
    main_workspace_db = project_root / "workspaces" / "user-main" / "main" / "workspace.duckdb"
    main_workspace_db.parent.mkdir(parents=True, exist_ok=True)
    load_duckdb(ROOT).connect(str(main_workspace_db)).close()
    registry = load_workspace_registry(project_root, main_db)
    main_workspace = next(item for item in registry["workspaces"] if item["key"] == "main")
    secondary = create_workspace(
        project_root,
        main_db,
        "恢复测试沙盒",
        mode="blank",
        source_workspace_key="main",
        user_workspace_key=main_workspace["userWorkspaceKey"],
    )
    _, secondary_db = resolve_workspace_storage_path(
        project_root,
        main_db,
        secondary["key"],
        expected_user_workspace_key=main_workspace["userWorkspaceKey"],
    )

    with closing(open_db(main_workspace_db, "main")) as connection:
        running, _ = create_run(
            connection,
            session_key="startup-main",
            workflow_key="wf-main",
            kind="web-agent.ask",
            title="主沙盒中断只读任务",
            user_workspace_key=main_workspace["userWorkspaceKey"],
            workspace_key="main",
        )
        mark_running(connection, running["runKey"], stage="planning")

    with closing(open_db(secondary_db, secondary["key"])) as connection:
        canceling, _ = create_run(
            connection,
            session_key="startup-secondary",
            workflow_key="wf-secondary",
            kind="web-agent.action-confirmation",
            title="第二沙盒取消中任务",
            user_workspace_key=main_workspace["userWorkspaceKey"],
            workspace_key=secondary["key"],
        )
        started = mark_running(connection, canceling["runKey"], stage="executing")
        legacy_result = '{ "workflowState": { "stage": "executing" }, "legacy": true }'
        with connection:
            connection.execute(
                f'UPDATE "{RUN_TABLE}" SET "结果JSON" = ? WHERE "运行键" = ?',
                (legacy_result, canceling["runKey"]),
            )
        pending_cancel = request_cancel(connection, canceling["runKey"])
        assert pending_cancel["status"] == RUN_CANCELING and pending_cancel["finishedAt"] == ""
        assert pending_cancel["result"] == {"workflowState": {"stage": "executing"}, "legacy": True}

    previous_root = dashboard_server.ROOT
    previous_db = dashboard_server.DB_PATH
    dashboard_server.ROOT = project_root
    dashboard_server.DB_PATH = main_db
    dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()
    try:
        summary = dashboard_server.initialize_registered_web_agent_services()
        assert summary == {"initialized": 2, "recovered": 2, "failures": []}
        with closing(open_db(main_workspace_db, "main")) as connection:
            recovered_main = get_run(connection, running["runKey"])
        with closing(open_db(secondary_db, secondary["key"])) as connection:
            recovered_secondary = get_run(connection, canceling["runKey"])
            stored_result = connection.execute(
                f'SELECT "结果JSON" AS result FROM "{RUN_TABLE}" WHERE "运行键" = ?',
                (canceling["runKey"],),
            ).fetchone()["result"]
            terminal_event = connection.execute(
                f'SELECT "创建时间" AS created_at FROM "{EVENT_TABLE}" WHERE "运行键" = ? AND "事件类型" = ?',
                (canceling["runKey"], "canceled"),
            ).fetchone()
        assert recovered_main and recovered_main["status"] == RUN_FAILED
        assert recovered_main["error"]["code"] == "RUN_INTERRUPTED_BY_RESTART"
        assert recovered_main["error"]["retryable"] is True
        assert recovered_secondary and recovered_secondary["status"] == RUN_CANCELED
        assert stored_result == legacy_result
        assert recovered_secondary["startedAt"] == started["startedAt"]
        assert recovered_secondary["finishedAt"] == recovered_secondary["updatedAt"] == terminal_event["created_at"]
        assert dashboard_server.initialize_registered_web_agent_services()["recovered"] == 0
    finally:
        dashboard_server.ROOT = previous_root
        dashboard_server.DB_PATH = previous_db
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.clear()

runtime_dependencies.load_runtime_dependency = repository_dependency_loader
print("WebAgent startup recovery regression: ok")

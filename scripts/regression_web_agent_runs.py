from __future__ import annotations

import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from web_agent.run_submission import RunSubmission  # noqa: E402
from web_agent.runs import (  # noqa: E402
    WebAgentRunError,
    WebAgentRunStore,
    RUN_CANCELED,
    RUN_FAILED,
    RUN_SUCCEEDED,
    RUN_TIMED_OUT,
    append_event,
    connect as connect_run_store,
    create_run,
    ensure_web_agent_run_tables,
    get_run,
    get_scoped_request_run,
    get_scoped_run,
    list_events,
    list_scoped_runs,
    mark_running,
    read_scoped_run_update,
    read_scoped_session_run,
    recover_interrupted_runs,
    request_cancel,
    summarize_runs,
)
from runtime_dependencies import load_duckdb  # noqa: E402
from workspace_database import WorkspaceDatabaseCursor  # noqa: E402
from operation_runtime import (  # noqa: E402
    OperationCanceled,
    OperationConflict,
    OperationNotFound,
    OperationScheduler,
    OperationTimedOut,
    TaskSpec,
)


WEB_AGENT_RUN_FIELDS = {
    "runKey", "userWorkspaceKey", "workspaceKey", "actor", "role", "sessionKey", "workflowKey",
    "requestId", "kind", "status", "stage", "progress",
    "title", "currentStep", "request", "result", "error", "cancelRequested", "lastSequence",
    "createdAt", "startedAt", "updatedAt", "finishedAt",
}
WEB_AGENT_EVENT_FIELDS = {
    "runKey", "sequence", "type", "level", "stage", "progress", "message", "data", "createdAt",
}


def check_submission_receipts() -> None:
    submission = RunSubmission(
        {"prompt": "订单", "requestId": "repeat-order", "sessionKey": "session-new"},
        user_workspace_key="user-main", workspace_key="main", actor="analyst", role="viewer",
    )
    submitted = {"workflowState": {"workflowKey": "candidate"}}
    stored = {
        "sessionKey": "session-original",
        "request": {"workflowState": {"workflowKey": "original"}, "keepSession": True},
        "result": {},
    }
    with patch("web_agent.run_submission.get_scoped_run", return_value=stored) as lookup:
        # A concurrent submission won after the replay lookup and has no result yet.
        response = submission.receipt(None, "run_original", created=False, request=submitted)
        lookup.assert_called_once_with(
            None, "run_original", user_workspace_key="user-main", workspace_key="main", actor="analyst", role="viewer",
        )
        assert not response["created"] and response["workflow"]["workflowKey"] == "original"
        assert response["session"] == {"sessionKey": "session-original", "keep": True}
        for field in ("workflow", "workflowState"):
            stored["result"][field] = {"workflowKey": field}
            response = submission.receipt(None, "run_original", created=False, request=submitted)
            assert response["workflow"]["workflowKey"] == field
        stored["request"] = stored["result"] = {}
        response = submission.receipt(None, "run_original", created=True, request=submitted)
        assert response["workflow"]["workflowKey"] == "candidate"


check_submission_receipts()


def create_legacy_duckdb_run_schema_missing_column_with_fk(connection) -> None:
    connection.execute(
        """
        CREATE TABLE "Agent运行" (
            "运行键" TEXT PRIMARY KEY,
            "用户工作区键" TEXT NOT NULL DEFAULT '',
            "工作区键" TEXT NOT NULL DEFAULT '',
            "会话键" TEXT NOT NULL,
            "工作流键" TEXT NOT NULL,
            "请求幂等键" TEXT,
            "作用域幂等键" TEXT,
            "任务类型" TEXT NOT NULL,
            "状态" TEXT NOT NULL,
            "阶段" TEXT NOT NULL DEFAULT '',
            "进度" INTEGER,
            "标题" TEXT NOT NULL DEFAULT '',
            "当前步骤" TEXT NOT NULL DEFAULT '',
            "请求JSON" TEXT NOT NULL DEFAULT '{}',
            "超时秒数" REAL NOT NULL DEFAULT 120,
            "结果JSON" TEXT NOT NULL DEFAULT '{}',
            "错误JSON" TEXT NOT NULL DEFAULT '{}',
            "取消请求" INTEGER NOT NULL DEFAULT 0,
            "事件序号" INTEGER NOT NULL DEFAULT 0,
            "创建时间" TEXT NOT NULL,
            "开始时间" TEXT NOT NULL DEFAULT '',
            "更新时间" TEXT NOT NULL,
            "完成时间" TEXT NOT NULL DEFAULT ''
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE "Agent运行事件" (
            "运行键" TEXT NOT NULL,
            "序号" INTEGER NOT NULL,
            "事件类型" TEXT NOT NULL,
            "级别" TEXT NOT NULL DEFAULT 'info',
            "阶段" TEXT NOT NULL DEFAULT '',
            "进度" INTEGER,
            "消息" TEXT NOT NULL DEFAULT '',
            "数据JSON" TEXT NOT NULL DEFAULT '{}',
            "创建时间" TEXT NOT NULL,
            PRIMARY KEY ("运行键", "序号"),
            FOREIGN KEY ("运行键") REFERENCES "Agent运行" ("运行键")
        )
        """
    )
    connection.execute(
        """
        INSERT INTO "Agent运行"
        ("运行键", "用户工作区键", "工作区键", "会话键", "工作流键",
         "任务类型", "状态", "事件序号", "创建时间", "更新时间")
        VALUES ('run_duckdb_legacy_fk', 'user-duck', 'sandbox-duck', 'session_legacy',
                'wf_legacy', 'web-agent.ask', 'succeeded', 1,
                '2020-01-01T00:00:00', '2020-01-01T00:00:01')
        """
    )
    connection.execute(
        """
        INSERT INTO "Agent运行事件"
        ("运行键", "序号", "事件类型", "消息", "创建时间")
        VALUES ('run_duckdb_legacy_fk', 1, 'succeeded', 'legacy', '2020-01-01T00:00:01')
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX "idx_web_agent_run_scope_idempotency"
        ON "Agent运行" ("用户工作区键", "工作区键", "请求幂等键")
        """
    )

with tempfile.TemporaryDirectory(prefix="abcd-web-agent-runs-") as temp_dir:
    rejected_sqlite_path = Path(temp_dir) / "rejected.sqlite"
    rejected_sqlite_path.touch()
    try:
        connect_run_store(rejected_sqlite_path)
        raise AssertionError("WebAgent 正常运行必须拒绝 SQLite 业务路径")
    except WebAgentRunError as error:
        assert error.code == "RUN_STORAGE_ENGINE_UNSUPPORTED"

    database_path = Path(temp_dir) / "runs.duckdb"
    load_duckdb(ROOT).connect(str(database_path)).close()
    with closing(connect_run_store(database_path)) as connection:
        ensure_web_agent_run_tables(connection)
        run, created = create_run(
            connection,
            session_key="session_1",
            workflow_key="wf_1",
            kind="web-agent.ask",
            title="分析退款",
            request={"prompt": "分析退款"},
            request_id="request_1",
            user_workspace_key="user-main",
            workspace_key="main",
        )
        duplicate, duplicate_created = create_run(
            connection,
            session_key="session_1",
            workflow_key="wf_1",
            kind="web-agent.ask",
            title="重复提交",
            request_id="request_1",
            user_workspace_key="user-main",
            workspace_key="main",
        )
        assert created is True
        assert duplicate_created is False
        assert duplicate["runKey"] == run["runKey"]
        assert WEB_AGENT_RUN_FIELDS.issubset(run), run
        assert run["status"] == "queued" and run["error"] == {}
        mark_running(connection, run["runKey"], stage="understanding")
        append_event(connection, run["runKey"], event_type="progress", progress=25, message="正在匹配字段")
        events = list_events(connection, run["runKey"])
        assert events and all(WEB_AGENT_EVENT_FIELDS.issubset(item) for item in events), events
        assert [item["sequence"] for item in events] == list(range(1, len(events) + 1))
        assert list_events(connection, run["runKey"], after_sequence=events[-2]["sequence"])[0]["sequence"] == events[-1]["sequence"]
        scoped_run = {
            "user_workspace_key": "user-main", "workspace_key": "main", "actor": "system", "role": "system",
        }
        with patch("web_agent.runs.ensure_web_agent_run_tables", wraps=ensure_web_agent_run_tables) as prepare:
            polled, page = read_scoped_run_update(
                connection, run["runKey"], **scoped_run, after_sequence=events[0]["sequence"], limit=1,
            )
        assert prepare.call_count == 1
        assert polled == get_scoped_run(connection, run["runKey"], **scoped_run)
        assert page == events[1:2] and polled["lastSequence"] == events[-1]["sequence"]
        same_run, empty_page = read_scoped_run_update(
            connection, run["runKey"], **scoped_run, after_sequence=polled["lastSequence"],
        )
        assert same_run == polled and empty_page == []
        for field in scoped_run:
            try:
                read_scoped_run_update(connection, run["runKey"], **{**scoped_run, field: "synthetic-other"})
            except WebAgentRunError as error:
                assert (error.code, error.status) == ("RUN_NOT_FOUND", 404)
            else:
                raise AssertionError(f"run poll returned data outside {field}")
        request_cancel(connection, run["runKey"])

    with closing(connect_run_store(database_path)) as connection:
        interrupted, _ = create_run(
            connection,
            session_key="session_1",
            workflow_key="wf_interrupted",
            kind="web-agent.ask",
            title="重启测试",
            request_id="request_interrupted",
            user_workspace_key="user-main",
            workspace_key="main",
        )
        mark_running(connection, interrupted["runKey"])
        other_scope, _ = create_run(
            connection,
            session_key="session_1",
            workflow_key="wf_other_scope",
            kind="web-agent.ask",
            title="其他工作区",
            request_id="request_interrupted",
            user_workspace_key="user-main",
            workspace_key="other",
        )
        mark_running(connection, other_scope["runKey"])
        recovered = recover_interrupted_runs(
            connection,
            user_workspace_key="user-main",
            workspace_key="main",
        )
        assert any(item["runKey"] == interrupted["runKey"] and item["status"] == RUN_FAILED for item in recovered)
        assert get_run(connection, other_scope["runKey"])["status"] == "running"
        assert get_scoped_run(
            connection,
            interrupted["runKey"],
            user_workspace_key="user-main",
            workspace_key="other",
            actor="system",
            role="system",
        ) is None
        assert len(list_scoped_runs(
            connection,
            "session_1",
            user_workspace_key="user-main",
            workspace_key="main",
            actor="system",
            role="system",
        )) >= 2
        with connection:
            connection.execute('UPDATE "Agent运行" SET "开始时间" = ? WHERE "运行键" = ?',
                               ("invalid legacy start", interrupted["runKey"]))
            connection.executemany('''INSERT INTO "Agent运行" (
                "运行键", "用户工作区键", "工作区键", "会话键", "工作流键", "任务类型", "状态",
                "创建时间", "更新时间", "错误JSON"
            ) VALUES (?, 'user-main', 'main', 'session_1', 'wf_history', 'web-agent.ask', ?,
                      '2000-01-01T00:00:00', '2000-01-01T00:00:01', '{"code":"NOT_RECENT"}')''',
                [("old-summary-failure", RUN_FAILED), ("old-summary-success", RUN_SUCCEEDED)],
            )

        error_cells = []
        native_fetchall = WorkspaceDatabaseCursor.fetchall

        def observe_error_cells(cursor):
            rows = native_fetchall(cursor)
            if any(column[0] == "错误JSON" for column in cursor.description or ()):
                error_cells.extend(row["错误JSON"] for row in rows if row["错误JSON"] is not None)
            return rows

        with (patch("web_agent.runs._row_to_run", side_effect=AssertionError("run summaries must not decode full runs")),
              patch.object(WorkspaceDatabaseCursor, "fetchall", observe_error_cells)):
            summary = summarize_runs(
                connection,
                user_workspace_key="user-main",
                workspace_key="main",
                failure_limit=1,
            )
        assert summary["total"] >= 2
        assert summary["active"] == 0
        assert summary["failed"] >= 1
        assert summary["recentFailedStage"] == get_run(connection, interrupted["runKey"])["stage"]
        assert [item["runKey"] for item in summary["recentFailures"]] == [interrupted["runKey"]]
        assert len(error_cells) == 1 and "NOT_RECENT" not in error_cells[0], error_cells
        assert summary["longestRun"] and summary["longestRun"]["durationMs"] >= 0
        try:
            mark_running(connection, "missing-run")
            raise AssertionError("missing WebAgent runs must fail closed")
        except WebAgentRunError as error:
            assert error.code == "RUN_NOT_FOUND" and error.status == 404

        previous_run_key = ""
        for index in range(24):
            run_key = f"run_restore_{index:02d}"
            request = {
                "eventType": "start-request" if index == 0 else "confirm-action",
                "workflowState": {"workflowKey": "workflow-restore"},
            }
            if previous_run_key:
                request["previousRunKey"] = previous_run_key
            create_run(
                connection,
                run_key=run_key,
                session_key="session-restore",
                workflow_key="workflow-restore",
                kind="web-agent.ask",
                title="长会话恢复锚点",
                request=request,
                request_id=f"request_restore_{index:02d}",
                timestamp=f"2026-08-27T10:{index:02d}:00",
                user_workspace_key="user-restore",
                workspace_key="main",
                actor="owner-restore",
                role="owner",
            )
            previous_run_key = run_key
        recent_runs = list_scoped_runs(
            connection,
            "session-restore",
            user_workspace_key="user-restore",
            workspace_key="main",
            actor="owner-restore",
            role="owner",
            limit=20,
        )
        assert len(recent_runs) == 20
        assert "run_restore_00" not in {item["runKey"] for item in recent_runs}
        current_run, restore_anchor = read_scoped_session_run(
            connection,
            previous_run_key,
            session_key="session-restore",
            user_workspace_key="user-restore",
            workspace_key="main",
            actor="owner-restore",
            role="owner",
        )
        assert current_run["runKey"] == previous_run_key
        assert restore_anchor == {
            "schema": "abcd-web-agent-run-restore-anchor/v1",
            "sessionKey": "session-restore",
            "workflowKey": "workflow-restore",
            "runKey": previous_run_key,
        }
        current_run, restore_anchor = read_scoped_session_run(
            connection,
            previous_run_key,
            session_key="session-restore",
            user_workspace_key="user-restore",
            workspace_key="main",
            actor="other-owner",
            role="owner",
        )
        assert current_run is None and restore_anchor is None
        orphan_run, _ = create_run(
            connection,
            run_key="run_restore_orphan",
            session_key="session-restore",
            workflow_key="workflow-restore",
            kind="web-agent.ask",
            title="缺失父运行",
            request={"eventType": "confirm-action", "previousRunKey": "missing-parent"},
            request_id="request_restore_orphan",
            user_workspace_key="user-restore",
            workspace_key="main",
            actor="owner-restore",
            role="owner",
        )
        current_run, restore_anchor = read_scoped_session_run(
            connection,
            orphan_run["runKey"],
            session_key="session-restore",
            user_workspace_key="user-restore",
            workspace_key="main",
            actor="owner-restore",
            role="owner",
        )
        assert current_run["runKey"] == orphan_run["runKey"] and restore_anchor is None

    durable_path = Path(temp_dir) / "durable-runs.duckdb"
    load_duckdb(ROOT).connect(str(durable_path)).close()
    store = WebAgentRunStore(durable_path, "user-a", "sandbox-a")
    scheduler = OperationScheduler(durable_store=store)
    task = TaskSpec.create(
        operation_key="run_unified_store",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.ask",
        payload={
            "_agentRun": {
                "sessionKey": "session_unified",
                "workflowKey": "wf_unified",
                "title": "统一 Store",
                "stage": "understanding",
            },
            "request": {"prompt": "分析退款"},
        },
        timeout_seconds=5,
        backend_policy="thread",
        persistence_policy="durable",
        request_id="request_unified",
        context_digest="sha256:unified",
        actor="owner-a",
        role="owner",
    )
    submitted, created = scheduler.submit(task)
    duplicate, duplicate_created = scheduler.submit(TaskSpec.create(
        operation_key="run_unified_retry",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.ask",
        payload=task.payload,
        timeout_seconds=5,
        backend_policy="thread",
        persistence_policy="durable",
        request_id="request_unified",
        context_digest="sha256:changed-after-submit",
        actor="owner-a",
        role="owner",
    ))
    assert created is True and duplicate_created is False
    assert submitted["operationKey"] == duplicate["operationKey"] == "run_unified_store"
    assert submitted["status"] == "queued" and submitted["runKey"] == submitted["operationKey"]
    assert submitted["scope"] == {
        "userWorkspaceKey": "user-a",
        "workspaceKey": "sandbox-a",
        "actor": "owner-a",
        "role": "owner",
    }
    editor_task = TaskSpec.create(
        operation_key="run_unified_cross_actor",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.ask",
        payload=task.payload,
        persistence_policy="durable",
        request_id="request_unified",
        actor="editor-b",
        role="editor",
    )
    editor_submitted, editor_created = scheduler.submit(editor_task)
    assert editor_created is True
    assert editor_submitted["operationKey"] == "run_unified_cross_actor"
    assert editor_submitted["operationKey"] != submitted["operationKey"]
    with closing(connect_run_store(durable_path)) as subject_connection:
        changed_role_scope = {
            "user_workspace_key": "user-a", "workspace_key": "sandbox-a", "actor": "owner-a", "role": "viewer",
        }
        assert get_scoped_run(subject_connection, submitted["operationKey"], **changed_role_scope) is None
        existing = get_scoped_request_run(subject_connection, " request_unified ", **changed_role_scope)
        assert existing is not None
        assert (existing["runKey"], existing["role"]) == (submitted["operationKey"], "owner")
        assert get_scoped_request_run(
            subject_connection, "request_unified", **{**changed_role_scope, "workspace_key": "sandbox-b"},
        ) is None
        assert get_scoped_request_run(
            subject_connection, "request_unified", **{**changed_role_scope, "user_workspace_key": "user-b"},
        ) is None
        assert get_scoped_run(
            subject_connection,
            submitted["operationKey"],
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            actor="editor-b",
            role="editor",
        ) is None
        assert get_scoped_run(
            subject_connection,
            editor_submitted["operationKey"],
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            actor="owner-a",
            role="owner",
        ) is None
        assert [item["operationKey"] for item in list_scoped_runs(
            subject_connection,
            "session_unified",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            actor="owner-a",
            role="owner",
        )] == [submitted["operationKey"]]
        assert [item["operationKey"] for item in list_scoped_runs(
            subject_connection,
            "session_unified",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            actor="editor-b",
            role="editor",
        )] == [editor_submitted["operationKey"]]
    conflicting_replays = (
        TaskSpec.create(
            operation_key="run_unified_downgraded_role",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="web-agent.ask",
            payload=task.payload,
            persistence_policy="durable",
            request_id="request_unified",
            actor="owner-a",
            role="viewer",
        ),
        TaskSpec.create(
            operation_key="run_unified_cross_session",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="web-agent.ask",
            payload={
                **task.payload,
                "_agentRun": {**task.payload["_agentRun"], "sessionKey": "session-other"},
            },
            persistence_policy="durable",
            request_id="request_unified",
            actor="owner-a",
            role="owner",
        ),
        TaskSpec.create(
            operation_key="run_unified_cross_action",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="web-agent.ask",
            payload={**task.payload, "request": {"prompt": "different"}},
            persistence_policy="durable",
            request_id="request_unified",
            actor="owner-a",
            role="owner",
        ),
    )
    for conflicting_replay in conflicting_replays:
        try:
            scheduler.submit(conflicting_replay)
            raise AssertionError("durable requestId must not cross role, session, workflow, or payload intents")
        except OperationConflict:
            pass
    try:
        scheduler.get(
            "user-b", "sandbox-a", "run_unified_store", actor="owner-a", role="owner",
        )
        raise AssertionError("durable operations must not cross user workspaces")
    except OperationNotFound:
        pass

    context = scheduler.context(
        "user-a", "sandbox-a", "run_unified_store", actor="owner-a", role="owner",
    )
    with patch("web_agent.runs.connect", wraps=connect_run_store) as native_connect:
        context.start()
        # Load the stored task metadata and use one connection through the start mutation.
        assert native_connect.call_count == 2
        native_connect.reset_mock()
        context.progress("planning", 45, "正在规划", {"candidateCount": 2})
        # Keep the pre-lock cancellation check and use one connection for the locked progress.
        assert native_connect.call_count == 2
        native_connect.reset_mock()
        context.succeed({"ok": True})
        native_connect.assert_called_once_with(
            durable_path.resolve(), user_workspace_key="user-a", workspace_key="sandbox-a",
        )
    terminal = scheduler.wait(
        "user-a", "sandbox-a", "run_unified_store", timeout=1, actor="owner-a", role="owner",
    )
    assert terminal["status"] == RUN_SUCCEEDED and terminal["result"] == {"ok": True}
    events = scheduler.events(
        "user-a", "sandbox-a", "run_unified_store", actor="owner-a", role="owner",
    )
    assert [item["sequence"] for item in events] == list(range(1, len(events) + 1))
    assert {item["type"] for item in events}.issuperset({"queued", "progress", "succeeded"})

    cancel_task = TaskSpec.create(
        operation_key="run_unified_cancel",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.ask",
        payload={
            "_agentRun": {"sessionKey": "session_unified", "workflowKey": "wf_cancel"},
        },
        timeout_seconds=5,
        persistence_policy="durable",
        request_id="request_unified_cancel",
        actor="owner-a",
        role="owner",
    )
    scheduler.submit(cancel_task)
    waiting = Event()
    wait_for_change = store._settled.wait

    def observe_wait(timeout):
        waiting.set()
        return wait_for_change(timeout)

    with (
        ThreadPoolExecutor(max_workers=1) as executor,
        patch.object(store._settled, "wait", side_effect=observe_wait),
        patch.object(store._settled, "notify_all", wraps=store._settled.notify_all) as notified,
    ):
        waiter = executor.submit(
            scheduler.wait, "user-a", "sandbox-a", cancel_task.operation_key, actor="owner-a", role="owner", timeout=5,
        )
        assert waiting.wait(4)
        canceled = scheduler.cancel(
            "user-a", "sandbox-a", cancel_task.operation_key, actor="owner-a", role="owner",
        )
        notified.assert_called_once()
        assert waiter.result(timeout=5) == canceled
    assert canceled["status"] == RUN_CANCELED and canceled["cancelRequested"] is True
    assert scheduler.cancel(
        "user-a", "sandbox-a", "run_unified_cancel", actor="owner-a", role="owner",
    )["status"] == RUN_CANCELED
    try:
        store.progress("run_unified_cancel", stage="planning", progress=10, message="迟到的进度")
    except OperationCanceled as error:
        assert str(error) == "任务已取消"
    else:
        raise AssertionError("a canceled run must still reject progress with the cancellation signal")

    # A different store cannot notify the waiting instance. Its committed
    # receipt must still be found by re-reading the scoped row.
    peer_task = replace(cancel_task, operation_key="peer_cancel", request_id="peer_cancel")
    peer_context, _ = store.submit(peer_task)
    peer_store = WebAgentRunStore(durable_path, "user-a", "sandbox-a")
    waiting.clear()
    with (
        ThreadPoolExecutor(max_workers=1) as executor,
        patch.object(store._settled, "wait", side_effect=observe_wait),
        patch.object(store._settled, "notify_all", wraps=store._settled.notify_all) as notified,
    ):
        waiter = executor.submit(peer_context.wait, timeout=5)
        assert waiting.wait(4)
        peer_result = peer_store.cancel(peer_task.operation_key)
        assert waiter.result(timeout=5) == peer_result and peer_result["status"] == RUN_CANCELED
        notified.assert_not_called()

    timeout_task = TaskSpec.create(
        operation_key="run_unified_timeout",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="web-agent.ask",
        payload={
            "_agentRun": {"sessionKey": "session_unified", "workflowKey": "wf_timeout"},
        },
        timeout_seconds=5,
        persistence_policy="durable",
        request_id="request_unified_timeout",
        actor="owner-a",
        role="owner",
    )
    scheduler.submit(timeout_task)
    timeout_context = scheduler.context(
        "user-a", "sandbox-a", "run_unified_timeout", actor="owner-a", role="owner",
    )
    timeout_context.start()
    created_at = datetime.fromisoformat(timeout_context.public()["queuedAt"])

    class RunClock(datetime):
        current = created_at

        @classmethod
        def now(cls):
            return cls.current

    @contextmanager
    def wait_past_deadline():
        RunClock.current = created_at + timedelta(seconds=timeout_task.timeout_seconds)
        yield

    with patch("web_agent.runs.datetime", RunClock):
        try:
            timeout_context.wait(timeout=0)
        except OperationTimedOut as error:
            assert error.details["waitTimeoutSeconds"] == 0
        else:
            raise AssertionError("waiting must not itself finish an active run")
        assert timeout_context.public()["status"] == "running"
        with patch.object(store, "_write_lifecycle", new=wait_past_deadline):
            try:
                timeout_context.progress("planning", 10, "超时后的进度")
            except OperationTimedOut:
                assert [event["type"] for event in timeout_context.events()] == ["queued", "started"]
            else:
                raise AssertionError("progress must recheck the deadline after acquiring the write lifecycle")
            RunClock.current = created_at
            try:
                timeout_context.succeed({"lateResult": True})
            except OperationTimedOut as error:
                timed_out = timeout_context.fail(error)
            else:
                raise AssertionError("success must recheck the deadline after acquiring the write lifecycle")
    RunClock.current = created_at
    with patch("web_agent.runs.datetime", RunClock):
        try:
            timeout_context.progress("planning", 10, "计时器之后的进度")
        except OperationTimedOut:
            pass
        else:
            raise AssertionError("persisted timeout must reject progress even before the wall-clock deadline")
    assert timeout_context.public() == timed_out
    assert timed_out["status"] == RUN_TIMED_OUT
    assert timed_out["error"]["code"] == "OPERATION_TIMED_OUT" and timed_out["error"]["retryable"] is True
    assert timed_out["result"] == {}
    assert timeout_context.fail(OperationTimedOut("迟到的计时器")) == timed_out
    assert timeout_context.wait(timeout=0) == timed_out
    assert [event["type"] for event in timeout_context.events()] == ["queued", "started", "timed-out"]

    queued_task = replace(
        timeout_task, operation_key="run_unified_queued_timeout", request_id="request_unified_queued_timeout",
    )
    # A run queued near the end of a second must still get its full budget.
    submitted_at = created_at.replace(microsecond=987654)
    RunClock.current = submitted_at
    with patch("web_agent.runs.datetime", RunClock):
        scheduler.submit(queued_task)
    queued_context = scheduler.context(
        "user-a", "sandbox-a", queued_task.operation_key, actor="owner-a", role="owner",
    )
    deadline = submitted_at + timedelta(seconds=queued_task.timeout_seconds)
    with patch("web_agent.runs.datetime", RunClock):
        RunClock.current = deadline - timedelta(microseconds=1)
        queued_context.check_canceled()
        assert datetime.fromisoformat(queued_context.public()["queuedAt"]) == submitted_at
        RunClock.current = deadline
        try:
            queued_context.start()
        except OperationTimedOut as error:
            queued_timeout = queued_context.fail(error)
        else:
            raise AssertionError("an expired queued run must not publish a started event")
        try:
            queued_context.start()
        except WebAgentRunError as error:
            assert error.code == "RUN_STATE_INVALID"
        else:
            raise AssertionError("starting a terminal run must remain an invalid transition")
    assert queued_timeout["status"] == RUN_TIMED_OUT and not queued_timeout["startedAt"]
    assert queued_timeout["progress"] == 0
    assert queued_context.wait(timeout=0) == queued_timeout
    assert [event["type"] for event in queued_context.events()] == ["queued", "timed-out"]

    interrupted_task = TaskSpec.create(
        operation_key="run_unified_interrupted_write",
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
        kind="write-action",
        payload={
            "_agentRun": {"sessionKey": "session_unified", "workflowKey": "wf_interrupted_write"},
        },
        timeout_seconds=5,
        persistence_policy="durable",
        request_id="request_unified_interrupted_write",
        actor="owner-a",
        role="owner",
    )
    scheduler.submit(interrupted_task)
    scheduler.start(
        "user-a",
        "sandbox-a",
        "run_unified_interrupted_write",
        actor="owner-a",
        role="owner",
    )
    recovered = scheduler.recover()
    recovered_write = next(item for item in recovered if item["operationKey"] == "run_unified_interrupted_write")
    assert recovered_write["status"] == RUN_FAILED
    assert recovered_write["error"]["requiresReview"] is True

    legacy_duckdb_path = Path(temp_dir) / "legacy-runs-fk.duckdb"
    with closing(load_duckdb(ROOT).connect(str(legacy_duckdb_path))) as legacy_duckdb_connection:
        create_legacy_duckdb_run_schema_missing_column_with_fk(legacy_duckdb_connection)
        assert "任务信封JSON" not in {
            str(row[1])
            for row in legacy_duckdb_connection.execute('PRAGMA table_info("Agent运行")').fetchall()
        }
    with closing(connect_run_store(
        legacy_duckdb_path,
        user_workspace_key="user-duck",
        workspace_key="sandbox-duck",
    )) as connection:
        ensure_web_agent_run_tables(connection)
        migrated_run = connection.execute(
            'SELECT "运行键", "会话键", "状态", "任务信封JSON", "事件序号" '
            'FROM "Agent运行" WHERE "运行键" = ?',
            ("run_duckdb_legacy_fk",),
        ).fetchone()
        assert tuple(migrated_run) == (
            "run_duckdb_legacy_fk", "session_legacy", "succeeded", "{}", 1,
        )
        migrated_event = connection.execute(
            'SELECT "运行键", "序号", "事件类型", "消息", "创建时间" '
            'FROM "Agent运行事件" WHERE "运行键" = ? AND "序号" = 1',
            ("run_duckdb_legacy_fk",),
        ).fetchone()
        assert tuple(migrated_event) == (
            "run_duckdb_legacy_fk", 1, "succeeded", "legacy", "2020-01-01T00:00:01",
        )
        assert connection.execute(
            """
            SELECT COUNT(*) FROM duckdb_constraints()
            WHERE schema_name = current_schema() AND table_name = 'Agent运行事件'
              AND constraint_type = 'FOREIGN KEY'
            """
        ).fetchone()[0] == 0
        assert connection.execute(
            """
            SELECT COUNT(*) FROM duckdb_constraints()
            WHERE schema_name = current_schema() AND table_name = 'Agent运行事件'
              AND constraint_type = 'PRIMARY KEY'
            """
        ).fetchone()[0] == 1
        duckdb_indexes = {
            str(row[0]): (bool(row[1]), str(row[2]))
            for row in connection.execute(
                """
                SELECT index_name, is_unique, expressions
                FROM duckdb_indexes()
                WHERE table_name = 'Agent运行'
                """
            ).fetchall()
        }
        assert "idx_web_agent_run_scope_idempotency" not in duckdb_indexes
        subject_scope_index = duckdb_indexes["idx_web_agent_run_subject_scope_idempotency"]
        assert subject_scope_index[0] is True
        assert all(
            column in subject_scope_index[1]
            for column in ("用户工作区键", "工作区键", "操作者", "作用域幂等键")
        )

    legacy_named_subject_index_path = Path(temp_dir) / "legacy-named-subject-index.duckdb"
    load_duckdb(ROOT).connect(str(legacy_named_subject_index_path)).close()
    with closing(connect_run_store(
        legacy_named_subject_index_path,
        user_workspace_key="user-duck",
        workspace_key="sandbox-duck",
    )) as connection:
        ensure_web_agent_run_tables(connection)
        created, was_created = create_run(
            connection,
            run_key="run_duckdb_legacy_named_subject_index",
            user_workspace_key="user-duck",
            workspace_key="sandbox-duck",
            actor="owner-duck",
            role="owner",
            session_key="session_legacy_named_subject_index",
            workflow_key="wf_legacy_named_subject_index",
            kind="web-agent.ask",
            title="Legacy-named DuckDB subject index",
            request_id="request_legacy_named_subject_index",
            timestamp="2020-01-01T00:00:00",
        )
        assert was_created is True
        assert created["runKey"] == "run_duckdb_legacy_named_subject_index"
        independent_actor, independent_actor_created = create_run(
            connection,
            run_key="run_duckdb_legacy_named_subject_index_other_actor",
            user_workspace_key="user-duck",
            workspace_key="sandbox-duck",
            actor="editor-duck",
            role="editor",
            session_key="session_legacy_named_subject_index_other_actor",
            workflow_key="wf_legacy_named_subject_index",
            kind="web-agent.ask",
            title="Legacy-named DuckDB subject index, other actor",
            request_id="request_legacy_named_subject_index",
            timestamp="2020-01-01T00:00:01",
        )
        assert independent_actor_created is True
        assert independent_actor["runKey"] == "run_duckdb_legacy_named_subject_index_other_actor"
        connection.commit()
    with closing(load_duckdb(ROOT).connect(str(legacy_named_subject_index_path))) as raw_connection:
        raw_connection.execute('DROP INDEX "idx_web_agent_run_subject_scope_idempotency"')
        raw_connection.execute(
            'CREATE UNIQUE INDEX "idx_web_agent_run_scope_idempotency" '
            'ON "Agent运行" ("用户工作区键", "工作区键", "操作者", "作用域幂等键")'
        )
    with closing(connect_run_store(
        legacy_named_subject_index_path,
        user_workspace_key="user-duck",
        workspace_key="sandbox-duck",
    )) as connection:
        before = [tuple(row) for row in connection.execute(
            'SELECT "运行键", "用户工作区键", "工作区键", "操作者", '
            '"请求幂等键", "作用域幂等键" FROM "Agent运行" ORDER BY "运行键"'
        ).fetchall()]
        ensure_web_agent_run_tables(connection)
        ensure_web_agent_run_tables(connection)
        after = [tuple(row) for row in connection.execute(
            'SELECT "运行键", "用户工作区键", "工作区键", "操作者", '
            '"请求幂等键", "作用域幂等键" FROM "Agent运行" ORDER BY "运行键"'
        ).fetchall()]
        assert after == before == [
            (
                "run_duckdb_legacy_named_subject_index",
                "user-duck",
                "sandbox-duck",
                "owner-duck",
                "request_legacy_named_subject_index",
                "request_legacy_named_subject_index",
            ),
            (
                "run_duckdb_legacy_named_subject_index_other_actor",
                "user-duck",
                "sandbox-duck",
                "editor-duck",
                "request_legacy_named_subject_index",
                "request_legacy_named_subject_index",
            ),
        ]
        legacy_subject_index = connection.execute(
            """
            SELECT is_unique, expressions FROM duckdb_indexes()
            WHERE table_name = 'Agent运行'
              AND index_name = 'idx_web_agent_run_scope_idempotency'
            """
        ).fetchone()
        assert legacy_subject_index is not None and bool(legacy_subject_index[0]) is True
        assert all(
            column in str(legacy_subject_index[1])
            for column in ("用户工作区键", "工作区键", "操作者", "作用域幂等键")
        )
        assert connection.execute(
            "SELECT COUNT(*) FROM \"Agent运行\""
        ).fetchone()[0] == 2

    duckdb_path = Path(temp_dir) / "durable-runs.duckdb"
    load_duckdb(ROOT).connect(str(duckdb_path)).close()
    duckdb_store = WebAgentRunStore(duckdb_path, "user-duck", "sandbox-duck")
    duckdb_task = TaskSpec.create(
        operation_key="run_duckdb_store",
        user_workspace_key="user-duck",
        workspace_key="sandbox-duck",
        kind="web-agent.ask",
        payload={
            "_agentRun": {"sessionKey": "session_duck", "workflowKey": "wf_duck"},
            "request": {"prompt": "DuckDB 运行记录"},
        },
        timeout_seconds=5,
        persistence_policy="durable",
        request_id="request_duckdb_store",
        context_digest="sha256:duckdb-store",
        actor="owner-duck",
        role="owner",
    )
    duckdb_context, duckdb_created = duckdb_store.submit(duckdb_task)
    duckdb_replay, duckdb_replay_created = duckdb_store.submit(TaskSpec.create(
        operation_key="run_duckdb_replay",
        user_workspace_key="user-duck",
        workspace_key="sandbox-duck",
        kind="web-agent.ask",
        payload=duckdb_task.payload,
        timeout_seconds=5,
        persistence_policy="durable",
        request_id="request_duckdb_store",
        context_digest="sha256:duckdb-store",
        actor="owner-duck",
        role="owner",
    ))
    assert duckdb_created is True and duckdb_replay_created is False
    assert duckdb_context.operation_key == duckdb_replay.operation_key == "run_duckdb_store"
    duckdb_context.start()
    duckdb_context.succeed({"engine": "duckdb"})
    assert duckdb_context.public()["status"] == RUN_SUCCEEDED

    with closing(connect_run_store(
        duckdb_path,
        user_workspace_key="user-duck",
        workspace_key="sandbox-duck",
    )) as connection:
        with connection:
            for index in range(52):
                run_key = f"run_duckdb_prune_{index:02d}"
                create_run(
                    connection,
                    run_key=run_key,
                    user_workspace_key="user-duck",
                    workspace_key="sandbox-duck",
                    session_key="session_duck_prune",
                    workflow_key="wf_duck_prune",
                    kind="web-agent.ask",
                    request_id=f"request_duckdb_prune_{index:02d}",
                    timestamp=f"2020-01-01T00:{index:02d}:00",
                    title="DuckDB prune",
                )
            connection.execute(
                'UPDATE "Agent运行" SET "状态" = ?, "更新时间" = ?, "完成时间" = ? '
                'WHERE "会话键" = ?',
                (RUN_SUCCEEDED, "2020-01-02T00:00:00", "2020-01-02T00:00:00", "session_duck_prune"),
            )
    assert duckdb_store.prune() == 2
    with closing(connect_run_store(
        duckdb_path,
        user_workspace_key="user-duck",
        workspace_key="sandbox-duck",
    )) as connection:
        assert connection.execute(
            'SELECT COUNT(*) FROM "Agent运行" WHERE "会话键" = ?',
            ("session_duck_prune",),
        ).fetchone()[0] == 50
        assert connection.execute(
            'SELECT COUNT(*) FROM "Agent运行事件" e LEFT JOIN "Agent运行" r ON r."运行键" = e."运行键" '
            'WHERE r."运行键" IS NULL'
        ).fetchone()[0] == 0

print("web agent runs regression: ok")

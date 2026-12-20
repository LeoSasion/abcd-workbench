from __future__ import annotations

import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from web_agent import sessions as session_store  # noqa: E402
from web_agent.sessions import (  # noqa: E402
    WebAgentSessionError,
    clear_session,
    get_latest_session,
    get_session,
    save_session,
)
from runtime_dependencies import load_duckdb  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor  # noqa: E402
from workspace_database import connect_workspace_database, workspace_database  # noqa: E402

SCOPE = {
    "user_workspace_key": "user-main",
    "workspace_key": "main",
    "actor": "owner-user",
    "role": "owner",
}
OTHER_SCOPE = {**SCOPE, "workspace_key": "sandbox"}
EDITOR_SCOPE = {**SCOPE, "actor": "editor-user", "role": "editor"}
DOWNGRADED_SCOPE = {**SCOPE, "role": "viewer"}

TEMP_ROOT = ROOT / "tmp"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)
session_runtime = tempfile.TemporaryDirectory(prefix="abcd-web-agent-sessions-", dir=TEMP_ROOT)


def open_regression_connection(name: str):
    database_path = Path(session_runtime.name) / f"{name}.duckdb"
    if not database_path.exists():
        load_duckdb(ROOT).connect(str(database_path)).close()
    descriptor = WorkspaceStorageDescriptor("duckdb", database_path, "user-main", "main")
    return connect_workspace_database(
        descriptor,
        purpose="web-agent-session-regression",
        project_root=ROOT,
    )


connection = open_regression_connection("sessions")

snapshot = {
    "prompt": "统计退款金额比例低于20%的记录",
    "recordedDate": date(2026, 12, 4),
    "workflow": {
        "workflowKey": "wf_1",
        "stage": "awaiting_action_confirmation",
        "selectionDigest": "sha256:selection",
        "planRevision": 1,
        "planDigest": "sha256:plan",
        "analysisDefinitionDigest": "sha256:definition",
    },
    "selection": {
        "tableKey": "table_31",
        "fieldIds": ["table_31:退款金额比例"],
        "dashboardKey": "default",
    },
    "agentAsk": {
        "question": "统计退款金额比例低于20%的记录",
        "availableTables": [{"tableKey": f"table_{index}", "rows": ["x" * 5000]} for index in range(50)],
        "matched": {
            "table": {"tableKey": "table_31", "name": "售后单"},
            "dashboard": {"key": "default", "name": "默认仪表盘"},
            "referencedFields": ["退款金额比例"],
            "fieldCandidates": [{"id": f"field_{index}", "samples": ["x" * 1000]} for index in range(50)],
        },
        "recommendedCommands": [{"action": {"kind": "insert-widget"}}],
        "analysisDefinition": {
            "schema": "abcd-analysis-definition/v1",
            "status": "ready",
            "definitionDigest": "sha256:definition",
        },
        "analysisReceipt": {
            "schema": "abcd-analysis-receipt/v1",
            "receiptKey": "receipt_1",
            "status": "validated",
            "definitionDigest": "sha256:definition",
        },
        "llmPlan": {
            "plan": {"summary": "创建指标卡", "analysisPlan": ["应用20%条件"], "needsClarification": False},
            "usage": {"tokens": 999},
        },
    },
    "actionStates": {"action_1": {"result": {"title": "已插入"}}},
}

saved = save_session(
    connection,
    snapshot=snapshot,
    keep=True,
    **SCOPE,
    session_key="session_1",
    expected_version=0,
    workflow_key="wf_1",
)
assert saved and saved["version"] == 1
assert saved["scope"] == {
    "userWorkspaceKey": "user-main",
    "workspaceKey": "main",
    "actor": "owner-user",
    "role": "owner",
}
assert saved["originalSize"] > saved["compactSize"]
compact_json = connection.execute(
    'SELECT "快照JSON" FROM "WebAgent会话" WHERE "会话键" = ?', ("session_1",),
).fetchone()[0]
assert compact_json.startswith('{"prompt":"统计退款金额比例低于20%的记录","recordedDate":"2026-12-04","workflow":{')
assert saved["snapshot"]["recordedDate"] == "2026-12-04"
assert saved["compactSize"] == len(compact_json.encode("utf-8"))
assert "availableTables" not in saved["snapshot"]["agentAsk"]
assert saved["contextSummary"]["matched"]["referencedFields"] == ["退款金额比例"]
assert saved["contextSummary"]["completedActionKeys"] == ["action_1"]
assert saved["contextSummary"]["analysis"] == {
    "definitionDigest": "sha256:definition",
    "definitionStatus": "ready",
    "receiptKey": "receipt_1",
    "receiptStatus": "validated",
}
assert get_latest_session(connection, **SCOPE)["sessionKey"] == "session_1"
assert get_session(connection, "session_1", **OTHER_SCOPE) is None
assert get_latest_session(connection, **OTHER_SCOPE) is None
assert get_session(connection, "session_1", **EDITOR_SCOPE) is None
assert get_session(connection, "session_1", **DOWNGRADED_SCOPE) is None

updated = save_session(
    connection,
    snapshot={**saved["snapshot"], "prompt": "更新后的问题"},
    keep=True,
    **SCOPE,
    session_key="session_1",
    expected_version=1,
)
assert updated and updated["version"] == 2 and updated["snapshot"]["prompt"] == "更新后的问题"

for older in (0, 1):
    try:
        save_session(connection, snapshot=snapshot, keep=True, session_key="session_1", expected_version=older, **SCOPE)
    except WebAgentSessionError as error:
        assert error.code == "SESSION_VERSION_CONFLICT" and error.status == 409
    else:
        raise AssertionError("expected session version conflict")
    assert get_session(connection, "session_1", **SCOPE)["snapshot"]["prompt"] == "更新后的问题"

# Force the other writer into the gap between validation and persistence.
other_tab = open_regression_connection("sessions")
try:
    for expected in (1, 0):
        race_key = f"race_{expected}"
        if expected:
            save_session(connection, snapshot={}, keep=True, session_key=race_key, **SCOPE)
        compact = session_store.compact_session_snapshot

        def concurrent_write(value):
            with patch.object(session_store, "compact_session_snapshot", compact):
                save_session(
                    other_tab, snapshot={"prompt": "较新快照"}, keep=True,
                    session_key=race_key, expected_version=expected, **SCOPE,
                )
            return compact(value)

        with patch.object(session_store, "compact_session_snapshot", concurrent_write):
            try:
                save_session(
                    connection, snapshot={"prompt": "旧快照"}, keep=True,
                    session_key=race_key, expected_version=expected, **SCOPE,
                )
            except WebAgentSessionError as error:
                assert error.code == "SESSION_VERSION_CONFLICT" and error.status == 409
            else:
                raise AssertionError("A stale save replaced a newer session during snapshot compaction")
        winner = get_session(connection, race_key, **SCOPE)
        assert winner["version"] == expected + 1 and winner["snapshot"]["prompt"] == "较新快照"
        assert clear_session(connection, race_key, **SCOPE) == 1
finally:
    other_tab.close()

assert save_session(connection, snapshot={}, keep=False, session_key="session_1", **SCOPE) is None
assert get_session(connection, "session_1", **SCOPE) is None

save_session(connection, snapshot={"prompt": "清空"}, keep=True, session_key="session_2", **SCOPE)
save_session(connection, snapshot={"prompt": "保留"}, keep=True, session_key="session_2", **OTHER_SCOPE)
save_session(connection, snapshot={"prompt": "编辑者保留"}, keep=True, session_key="session_2", **EDITOR_SCOPE)
save_session(connection, snapshot={"prompt": "降级主体隔离"}, keep=True, session_key="session_2", **DOWNGRADED_SCOPE)
assert clear_session(connection, **SCOPE) == 1
assert get_latest_session(connection, **SCOPE) is None
assert get_latest_session(connection, **OTHER_SCOPE)["snapshot"]["prompt"] == "保留"
assert get_latest_session(connection, **EDITOR_SCOPE)["snapshot"]["prompt"] == "编辑者保留"
assert get_latest_session(connection, **DOWNGRADED_SCOPE)["snapshot"]["prompt"] == "降级主体隔离"
assert clear_session(connection, "session_2", **DOWNGRADED_SCOPE) == 1
assert get_session(connection, "session_2", **EDITOR_SCOPE)["snapshot"]["prompt"] == "编辑者保留"

try:
    save_session(
        connection,
        snapshot={"prompt": "x", "uncompressible": "x" * (300 * 1024)},
        keep=True,
        session_key="too_large",
        **SCOPE,
    )
except WebAgentSessionError as error:
    assert error.code == "SESSION_SNAPSHOT_TOO_LARGE"
else:
    raise AssertionError("expected snapshot too large")

connection.close()

legacy_connection = open_regression_connection("legacy-sessions")
legacy_connection.execute(
    """
    CREATE TABLE "WebAgent会话" (
        "会话键" TEXT NOT NULL, "用户工作区键" TEXT NOT NULL, "工作区键" TEXT NOT NULL,
        "保持" INTEGER NOT NULL, "版本" INTEGER NOT NULL, "工作流键" TEXT NOT NULL,
        "当前运行键" TEXT NOT NULL, "快照JSON" TEXT NOT NULL, "上下文摘要JSON" TEXT NOT NULL,
        "原始大小" INTEGER NOT NULL, "压缩大小" INTEGER NOT NULL,
        "创建时间" TEXT NOT NULL, "更新时间" TEXT NOT NULL,
        PRIMARY KEY ("用户工作区键", "工作区键", "会话键")
    )
    """
)
legacy_connection.execute(
    """
    INSERT INTO "WebAgent会话" VALUES
    ('legacy-session', 'user-main', 'main', 1, 1, '', '', '{"prompt":"legacy"}', '{}', 0, 0,
     '2026-01-01T00:00:00', '2026-01-01T00:00:00')
    """
)
legacy_connection.commit()
assert get_session(legacy_connection, "legacy-session", **SCOPE) is None
legacy_owner = save_session(
    legacy_connection,
    snapshot={"prompt": "owner"},
    keep=True,
    session_key="legacy-session",
    **SCOPE,
)
legacy_editor = save_session(
    legacy_connection,
    snapshot={"prompt": "editor"},
    keep=True,
    session_key="legacy-session",
    **EDITOR_SCOPE,
)
assert legacy_owner and legacy_owner["snapshot"]["prompt"] == "owner"
assert legacy_editor and legacy_editor["snapshot"]["prompt"] == "editor"
assert legacy_connection.execute(
    'SELECT "操作者", "角色" FROM "WebAgent会话" WHERE "操作者" = \'\''
).fetchone()["角色"] == ""
legacy_connection.close()

with tempfile.TemporaryDirectory(prefix="abcd-web-agent-sessions-duckdb-", dir=TEMP_ROOT) as temporary:
    duckdb_path = Path(temporary) / "sessions.duckdb"
    load_duckdb(ROOT).connect(str(duckdb_path)).close()
    descriptor = WorkspaceStorageDescriptor("duckdb", duckdb_path, "user-main", "duckdb-session")
    duckdb_scope = {
        "user_workspace_key": "user-main",
        "workspace_key": "duckdb-session",
        "actor": "owner-user",
        "role": "owner",
    }
    with workspace_database(descriptor, purpose="write", project_root=ROOT) as duckdb_connection:
        duckdb_saved = save_session(
            duckdb_connection,
            snapshot={"prompt": "DuckDB 会话", "workflow": {"workflowKey": "wf_duckdb"}},
            keep=True,
            session_key="session_duckdb",
            expected_version=0,
            workflow_key="wf_duckdb",
            **duckdb_scope,
        )
        assert duckdb_saved and duckdb_saved["version"] == 1
        assert get_latest_session(duckdb_connection, **duckdb_scope)["sessionKey"] == "session_duckdb"
        with (
            duckdb_connection,
            patch.object(
                session_store, "ensure_web_agent_session_table", wraps=session_store.ensure_web_agent_session_table,
            ) as prepare_schema,
        ):
            duckdb_updated = save_session(
                duckdb_connection,
                snapshot={"prompt": "DuckDB 会话已更新"},
                keep=True,
                session_key="session_duckdb",
                expected_version=1,
                **duckdb_scope,
            )
            assert prepare_schema.call_count == 1
        assert duckdb_updated and duckdb_updated["version"] == 2
        assert clear_session(duckdb_connection, "session_duckdb", **duckdb_scope) == 1
        assert get_session(duckdb_connection, "session_duckdb", **duckdb_scope) is None

session_runtime.cleanup()
print("WebAgent sessions regression: ok")

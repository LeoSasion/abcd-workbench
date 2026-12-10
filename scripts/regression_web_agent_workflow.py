from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from web_agent.workflow import (  # noqa: E402
    WebAgentWorkflowError,
    STAGE_AWAITING_ACTION,
    STAGE_AWAITING_MATCH,
    STAGE_CANCELED,
    STAGE_COMPLETED,
    STAGE_EXECUTING,
    STAGE_PLANNING,
    STAGE_VERIFYING,
    apply_web_agent_result,
    begin_verification,
    cancel_workflow,
    complete_verification,
    confirm_action,
    confirm_match,
    new_workflow,
    stable_digest,
    update_selection,
)
from analysis_definition import build_definition_digest  # noqa: E402
from runtime_dependencies import load_duckdb  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor  # noqa: E402
from web_agent.application_service import bind_web_agent_action_ids  # noqa: E402
from web_agent.action_catalog import (  # noqa: E402
    WEB_AGENT_ACTION_CATALOG,
    action_from_cli_parts,
    normalize_recommended_command,
)
from workspace_database import connect_workspace_database  # noqa: E402


definition_digest_fixture = {
    "status": "ready",
    "createdAt": "ignored",
    "items": [{"z": 1.0, "a": "中"}, {"z": 0}],
}
assert build_definition_digest(definition_digest_fixture) == (
    "sha256:ccc347f45e678533fb26654ccd92a0a5c0b35bfcf7a7d86efe371eca6126e2c2"
)
assert stable_digest(definition_digest_fixture) == (
    "sha256:37e223706eb8be6abdc384745d599d7af8c07de33c0db4449df7494424228286"
)


def expect_error(code: str, callback) -> None:
    try:
        callback()
    except WebAgentWorkflowError as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"expected {code}")


selection = {
    "tableKey": "table_31",
    "fieldIds": ["table_31:退商品金额（元）", "table_31:售后状态"],
    "dashboardKey": "default",
}
workflow = new_workflow(prompt="统计退款成功金额", selection=selection, workflow_key="wf_test", timestamp="2026-07-14T00:00:00")

workflow = apply_web_agent_result(workflow, {
    "recommendedCommands": [],
    "llmPlan": {"plan": {"needsClarification": True}},
}, timestamp="2026-07-14T00:00:01")
assert workflow["stage"] == STAGE_AWAITING_MATCH

direct_workflow = new_workflow(
    prompt="订单有多少行和字段",
    selection={"tableKey": "table_31"},
    workflow_key="wf_table_summary",
)
direct_workflow = apply_web_agent_result(direct_workflow, {
    "intent": "table-summary",
    "matchConfirmationRequired": False,
    "requiresConfirmation": False,
    "recommendedCommands": [],
    "semanticQueryPlan": None,
    "analysisDefinition": None,
    "llmPlan": {"plan": {"needsClarification": False}},
})
assert direct_workflow["stage"] == STAGE_COMPLETED

guarded_workflow = new_workflow(
    prompt="新增一张记录数指标卡",
    selection={"tableKey": "table_31"},
    workflow_key="wf_guarded_summary",
)
guarded_workflow = apply_web_agent_result(guarded_workflow, {
    "intent": "table-summary",
    "matchConfirmationRequired": False,
    "requiresConfirmation": True,
    "recommendedCommands": [{"purpose": "必须确认的操作"}],
    "llmPlan": {"plan": {"needsClarification": False}},
})
assert guarded_workflow["stage"] == STAGE_AWAITING_MATCH

expect_error("WORKFLOW_SELECTION_CHANGED", lambda: confirm_match(workflow, expected_selection_digest="sha256:stale"))

changed = update_selection(workflow, {**selection, "dashboardKey": "dashboard_1"})
assert changed["selectionDigest"] != workflow["selectionDigest"]
workflow = confirm_match(changed, expected_selection_digest=changed["selectionDigest"])
assert workflow["stage"] == STAGE_PLANNING

definition_digest = "sha256:definition"
unbound_action = {
    "kind": "insert-widget",
    "tableKey": "table_31",
    "dashboardKey": "dashboard_1",
    "widgetType": "metric",
    "title": "退款金额",
    "analysisDefinitionDigest": definition_digest,
    "analysisDefinition": {"confidence": {"score": 1.0}},
}
response = {
    "recommendedCommands": [{"purpose": "新增指标", "action": unbound_action}],
    "semanticQueryPlan": {"status": "ready", "autoExecutable": True},
    "analysisDefinition": {"status": "ready", "definitionDigest": definition_digest},
    "llmPlan": {"plan": {"needsClarification": False}},
}
temp_root = ROOT / "tmp"
temp_root.mkdir(parents=True, exist_ok=True)
contract_temporary = tempfile.TemporaryDirectory(
    prefix="abcd-web-agent-workflow-duckdb-",
    dir=temp_root,
)
contract_database = Path(contract_temporary.name) / "workflow.duckdb"
load_duckdb(ROOT).connect(str(contract_database)).close()
contract_connection = connect_workspace_database(
    WorkspaceStorageDescriptor("duckdb", contract_database, "user-a", "sandbox-a"),
    purpose="web-agent-workflow-regression",
    project_root=ROOT,
)
response = bind_web_agent_action_ids(response, workflow, connection=contract_connection)
repeat_response = bind_web_agent_action_ids(
    {
        **response,
        "recommendedCommands": [{
            "purpose": "新增指标",
            "action": {**unbound_action, "id": "model-selected", "operationKey": "model-selected"},
        }],
    },
    workflow,
    connection=contract_connection,
)
action = response["recommendedCommands"][0]["action"]
assert action["id"] == "web-action-31ec82002d9e8a37269bf3175997a71b408fdb7e"
assert "operationKey" not in action
assert repeat_response["recommendedCommands"][0]["action"]["id"] == action["id"]
assert "id" not in unbound_action
other_workflow_response = bind_web_agent_action_ids(
    {"recommendedCommands": [{"purpose": "新增指标", "action": unbound_action}]},
    {**workflow, "workflowKey": "wf_other"},
    connection=contract_connection,
)
next_revision_response = bind_web_agent_action_ids(
    {"recommendedCommands": [{"purpose": "新增指标", "action": unbound_action}]},
    {**workflow, "planRevision": int(workflow["planRevision"]) + 1},
    connection=contract_connection,
)
assert other_workflow_response["recommendedCommands"][0]["action"]["id"] != action["id"]
assert next_revision_response["recommendedCommands"][0]["action"]["id"] != action["id"]
workflow = apply_web_agent_result(workflow, response)
assert workflow["stage"] == STAGE_AWAITING_ACTION
assert workflow["analysisDefinitionDigest"] == definition_digest
plan_digest = workflow["planDigest"]
browser_roundtrip_action = json.loads(json.dumps(action))
assert build_definition_digest(action["analysisDefinition"]) == build_definition_digest(
    browser_roundtrip_action["analysisDefinition"]
)

expect_error(
    "WORKFLOW_PLAN_CHANGED",
    lambda: confirm_action(workflow, expected_plan_digest="sha256:stale", action_key="insert-1", action=action),
)
expect_error(
    "WORKFLOW_ACTION_INVALID",
    lambda: confirm_action(
        workflow,
        expected_plan_digest=plan_digest,
        action_key="insert-invalid",
        action={"kind": "insert-widget"},
    ),
)
expect_error(
    "WORKFLOW_DEFINITION_CHANGED",
    lambda: confirm_action(
        workflow,
        expected_plan_digest=plan_digest,
        action_key="insert-1",
        action={**action, "analysisDefinitionDigest": "sha256:changed"},
    ),
)
workflow = confirm_action(
    workflow,
    expected_plan_digest=plan_digest,
    action_key="insert-1",
    action=browser_roundtrip_action,
)
assert workflow["stage"] == STAGE_EXECUTING
confirmed_at = datetime.now()
workflow["confirmationHighWater"] = {
    "confirmedAt": confirmed_at.isoformat(timespec="microseconds"),
    "expiresAt": (confirmed_at + timedelta(minutes=10)).isoformat(timespec="microseconds"),
}

expect_error(
    "WORKFLOW_ACTION_CHANGED",
    lambda: begin_verification(workflow, action_key="insert-1", action={**action, "title": "changed"}),
)
workflow = begin_verification(workflow, action_key="insert-1", action=browser_roundtrip_action)
assert workflow["stage"] == STAGE_VERIFYING
workflow = complete_verification(workflow, success=True)
assert workflow["stage"] == STAGE_COMPLETED

cancelable = new_workflow(prompt="取消测试", workflow_key="wf_cancel")
canceled = cancel_workflow(cancelable)
assert canceled["stage"] == STAGE_CANCELED
expect_error("RUN_ALREADY_TERMINAL", lambda: cancel_workflow(canceled))

navigation_action = action_from_cli_parts(["inspect-table", "table_31"])
navigation_command = normalize_recommended_command({
    "purpose": "查看数据源",
    "command": "python bi_cli.py --json inspect-table table_31",
    "writes": True,
    "destructive": True,
    "requiresConfirmation": True,
    "action": navigation_action,
})
assert navigation_command["action"] == {"kind": "open-source", "tableKey": "table_31"}
assert navigation_command["risk"] == "normal"
assert navigation_command["writes"] is False
assert navigation_command["requiresConfirmation"] is False
assert navigation_command["executable"] is True

relationship_action = action_from_cli_parts([
    "add-relationship",
    "--left-table", "table_30",
    "--right-table", "table_31",
    "--map", "订单号:订单编号",
    "--relation-filter", "right:售后状态:contains:退款成功",
    "--pre-aggregate", "退款金额:sum",
])
assert relationship_action["relationFilters"] == [{
    "side": "right", "field": "售后状态", "operator": "contains", "value": "退款成功", "enabled": True,
}]
assert relationship_action["preAggregation"] == {
    "side": "right", "measures": [{"field": "退款金额", "aggregation": "sum"}], "enabled": True,
}

command_only = new_workflow(prompt="执行预检", workflow_key="wf_command_only")
command_only = apply_web_agent_result(command_only, {"recommendedCommands": []})
command_only = confirm_match(command_only, expected_selection_digest=command_only["selectionDigest"])
command_only = apply_web_agent_result(command_only, {
    "recommendedCommands": [normalize_recommended_command({
        "purpose": "执行预检",
        "command": "powershell -File scripts/run_preflight_checks.ps1",
        "writes": True,
        "destructive": False,
    })],
    "llmPlan": {"plan": {"needsClarification": False}},
})
assert command_only["stage"] == STAGE_COMPLETED
assert command_only["actionDigests"] == []

invalid = new_workflow(prompt="非法动作", workflow_key="wf_invalid")
invalid = apply_web_agent_result(invalid, {"recommendedCommands": []})
invalid = confirm_match(invalid, expected_selection_digest=invalid["selectionDigest"])
expect_error(
    "WORKFLOW_ACTION_INVALID",
    lambda: apply_web_agent_result(invalid, {
        "recommendedCommands": [{"purpose": "非法", "action": {"kind": "run-python"}}],
        "llmPlan": {"plan": {"needsClarification": False}},
    }),
)

assert not any(
    token in action_kind
    for action_kind in WEB_AGENT_ACTION_CATALOG
    for token in ("password", "credential")
), "WebAgent action catalog must not expose credential management"
assert action_from_cli_parts(["reset-user-workspace-password", "user-main"]) is None

contract_connection.close()
contract_temporary.cleanup()
print("WebAgent workflow regression: ok")

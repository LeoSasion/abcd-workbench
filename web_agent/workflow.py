from __future__ import annotations

import math
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from deterministic_json import sha256_compact_sorted_json
from web_agent.action_catalog import WebAgentActionCatalogError, validate_web_agent_action


WORKFLOW_VERSION = 1
WEB_AGENT_CONFIRMATION_TTL_SECONDS = 10 * 60

STAGE_UNDERSTANDING = "understanding"
STAGE_AWAITING_MATCH = "awaiting_match_confirmation"
STAGE_PLANNING = "planning"
STAGE_AWAITING_ACTION = "awaiting_action_confirmation"
STAGE_EXECUTING = "executing"
STAGE_VERIFYING = "verifying"
STAGE_COMPLETED = "completed"
STAGE_FAILED = "failed"
STAGE_CANCELED = "canceled"

TERMINAL_STAGES = frozenset({STAGE_COMPLETED, STAGE_FAILED, STAGE_CANCELED})

STAGE_LABELS = {
    STAGE_UNDERSTANDING: "正在理解需求",
    STAGE_AWAITING_MATCH: "等待确认匹配",
    STAGE_PLANNING: "正在生成分析计划",
    STAGE_AWAITING_ACTION: "等待确认操作",
    STAGE_EXECUTING: "正在执行操作",
    STAGE_VERIFYING: "正在验证结果",
    STAGE_COMPLETED: "分析已完成",
    STAGE_FAILED: "分析失败",
    STAGE_CANCELED: "分析已取消",
}

STAGE_CAPABILITIES = {
    STAGE_UNDERSTANDING: ("cancel",),
    STAGE_AWAITING_MATCH: ("confirm-match", "edit-match", "cancel"),
    STAGE_PLANNING: ("cancel",),
    STAGE_AWAITING_ACTION: ("confirm-action", "edit-match", "cancel"),
    STAGE_EXECUTING: ("cancel",),
    STAGE_VERIFYING: ("cancel",),
    STAGE_COMPLETED: ("start-request",),
    STAGE_FAILED: ("start-request", "retry"),
    STAGE_CANCELED: ("start-request", "retry"),
}


class WebAgentWorkflowError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def require_active_confirmation_window(
    confirmation_high_water: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
    allow_expired: bool = False,
) -> tuple[datetime, datetime]:
    value = confirmation_high_water if isinstance(confirmation_high_water, Mapping) else {}
    confirmed_text = str(value.get("confirmedAt") or "").strip()
    expires_text = str(value.get("expiresAt") or "").strip()
    try:
        confirmed_at = datetime.fromisoformat(confirmed_text)
        expires_at = datetime.fromisoformat(expires_text)
    except (TypeError, ValueError) as error:
        raise WebAgentWorkflowError(
            "WORKFLOW_CONFIRMATION_INVALID",
            "操作确认时间无效，请重新确认",
        ) from error
    if confirmed_at.tzinfo is not None or expires_at.tzinfo is not None:
        raise WebAgentWorkflowError(
            "WORKFLOW_CONFIRMATION_INVALID",
            "操作确认时钟格式无效，请重新确认",
        )
    if expires_at != confirmed_at + timedelta(seconds=WEB_AGENT_CONFIRMATION_TTL_SECONDS):
        raise WebAgentWorkflowError(
            "WORKFLOW_CONFIRMATION_INVALID",
            "操作确认有效期无效，请重新确认",
        )
    server_now = now or datetime.now()
    if server_now.tzinfo is not None:
        raise WebAgentWorkflowError(
            "WORKFLOW_CONFIRMATION_INVALID",
            "服务端确认时钟格式无效",
        )
    if confirmed_at > server_now:
        raise WebAgentWorkflowError(
            "WORKFLOW_CONFIRMATION_INVALID",
            "操作确认时间晚于服务端时间，请重新确认",
        )
    if not allow_expired and server_now >= expires_at:
        raise WebAgentWorkflowError(
            "WORKFLOW_CONFIRMATION_EXPIRED",
            "操作确认已过期，请重新确认",
        )
    return confirmed_at, expires_at


def _canonical_digest_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _canonical_digest_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical_digest_value(item) for item in value]
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def stable_digest(value: Any) -> str:
    digest = sha256_compact_sorted_json(_canonical_digest_value(value), default=str)
    return f"sha256:{digest}"


def normalize_selection(selection: Mapping[str, Any] | None) -> dict[str, Any]:
    source = selection if isinstance(selection, Mapping) else {}
    field_ids = source.get("fieldIds")
    normalized_fields = sorted({str(item).strip() for item in field_ids or [] if str(item).strip()})
    result: dict[str, Any] = {
        "tableKey": str(source.get("tableKey") or "").strip(),
        "fieldIds": normalized_fields,
        "businessScopeKey": str(source.get("businessScopeKey") or "").strip(),
        "dashboardKey": str(source.get("dashboardKey") or "").strip(),
    }
    relationship = source.get("relationship")
    if isinstance(relationship, Mapping):
        mappings = relationship.get("fieldMappings")
        result["relationship"] = {
            "relationKey": str(relationship.get("relationKey") or "").strip(),
            "leftTableKey": str(relationship.get("leftTableKey") or "").strip(),
            "rightTableKey": str(relationship.get("rightTableKey") or "").strip(),
            "fieldMappings": [
                {
                    "leftField": str(item.get("leftField") or "").strip(),
                    "rightField": str(item.get("rightField") or "").strip(),
                }
                for item in mappings or []
                if isinstance(item, Mapping) and item.get("leftField") and item.get("rightField")
            ],
            "relationFilters": deepcopy(relationship.get("relationFilters") or []),
            "preAggregation": deepcopy(relationship.get("preAggregation") or None),
        }
    return result


def selection_digest(selection: Mapping[str, Any] | None) -> str:
    return stable_digest(normalize_selection(selection))


def action_digest(action: Mapping[str, Any] | None) -> str:
    return stable_digest(action if isinstance(action, Mapping) else {})


def plan_digest(
    commands: Iterable[Mapping[str, Any]] | None,
    semantic_plan: Mapping[str, Any] | None = None,
    analysis_definition: Mapping[str, Any] | None = None,
) -> str:
    return stable_digest({
        "commands": list(commands or []),
        "semanticQueryPlan": dict(semantic_plan or {}),
        "analysisDefinitionDigest": str((analysis_definition or {}).get("definitionDigest") or ""),
    })


def _workflow_key() -> str:
    return f"wf_{uuid.uuid4().hex}"


def _allowed(stage: str) -> list[str]:
    return list(STAGE_CAPABILITIES.get(stage, ()))


def _requires_user_input(stage: str) -> bool:
    return stage in {STAGE_AWAITING_MATCH, STAGE_AWAITING_ACTION}


def new_workflow(
    *,
    prompt: str,
    selection: Mapping[str, Any] | None = None,
    workflow_key: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    created_at = timestamp or now_text()
    normalized_selection = normalize_selection(selection)
    return {
        "workflowKey": workflow_key or _workflow_key(),
        "workflowVersion": WORKFLOW_VERSION,
        "stage": STAGE_UNDERSTANDING,
        "stageLabel": STAGE_LABELS[STAGE_UNDERSTANDING],
        "requiresUserInput": False,
        "allowedCapabilities": _allowed(STAGE_UNDERSTANDING),
        "prompt": str(prompt or "").strip(),
        "selection": normalized_selection,
        "selectionDigest": selection_digest(normalized_selection),
        "planRevision": 0,
        "planDigest": "",
        "analysisDefinitionDigest": "",
        "actionDigests": [],
        "completedActionDigests": [],
        "confirmedActionKey": "",
        "confirmedActionDigest": "",
        "transitionReason": "已接收分析需求，开始理解意图和匹配对象",
        "createdAt": created_at,
        "updatedAt": created_at,
    }


def _set_stage(workflow: Mapping[str, Any], stage: str, reason: str, *, timestamp: str | None = None) -> dict[str, Any]:
    if stage not in STAGE_LABELS:
        raise WebAgentWorkflowError("WORKFLOW_STAGE_INVALID", f"未知工作流阶段：{stage}")
    result = deepcopy(dict(workflow))
    result.update({
        "stage": stage,
        "stageLabel": STAGE_LABELS[stage],
        "requiresUserInput": _requires_user_input(stage),
        "allowedCapabilities": _allowed(stage),
        "transitionReason": reason,
        "updatedAt": timestamp or now_text(),
    })
    return result


def require_capability(workflow: Mapping[str, Any], capability: str) -> None:
    allowed = {str(item) for item in workflow.get("allowedCapabilities") or []}
    if capability not in allowed:
        raise WebAgentWorkflowError(
            "AGENT_CAPABILITY_FORBIDDEN",
            f"当前阶段“{STAGE_LABELS.get(str(workflow.get('stage') or ''), '未知')}”不允许执行 {capability}",
            status=403,
        )


def update_selection(
    workflow: Mapping[str, Any],
    selection: Mapping[str, Any] | None,
    *,
    timestamp: str | None = None,
) -> dict[str, Any]:
    stage = str(workflow.get("stage") or "")
    if stage not in {STAGE_AWAITING_MATCH, STAGE_AWAITING_ACTION}:
        raise WebAgentWorkflowError("WORKFLOW_TRANSITION_INVALID", "当前阶段不能修改匹配对象")
    normalized = normalize_selection(selection)
    result = deepcopy(dict(workflow))
    result["selection"] = normalized
    result["selectionDigest"] = selection_digest(normalized)
    result["planDigest"] = ""
    result["analysisDefinitionDigest"] = ""
    result["actionDigests"] = []
    result["completedActionDigests"] = []
    result["confirmedActionKey"] = ""
    result["confirmedActionDigest"] = ""
    result["planRevision"] = int(result.get("planRevision") or 0) + (1 if stage == STAGE_AWAITING_ACTION else 0)
    return _set_stage(result, STAGE_AWAITING_MATCH, "匹配对象已修改，需要重新确认", timestamp=timestamp)


def confirm_match(
    workflow: Mapping[str, Any],
    *,
    expected_selection_digest: str,
    timestamp: str | None = None,
) -> dict[str, Any]:
    require_capability(workflow, "confirm-match")
    current_digest = str(workflow.get("selectionDigest") or "")
    if not expected_selection_digest or expected_selection_digest != current_digest:
        raise WebAgentWorkflowError("WORKFLOW_SELECTION_CHANGED", "匹配对象已经变化，请重新检查后确认")
    result = deepcopy(dict(workflow))
    result["planRevision"] = int(result.get("planRevision") or 0) + 1
    result["planDigest"] = ""
    result["analysisDefinitionDigest"] = ""
    result["actionDigests"] = []
    result["completedActionDigests"] = []
    result["confirmedActionKey"] = ""
    result["confirmedActionDigest"] = ""
    return _set_stage(result, STAGE_PLANNING, "匹配对象已确认，开始生成受控分析计划", timestamp=timestamp)


def apply_web_agent_result(
    workflow: Mapping[str, Any],
    response: Mapping[str, Any],
    *,
    timestamp: str | None = None,
) -> dict[str, Any]:
    stage = str(workflow.get("stage") or "")
    if stage not in {STAGE_UNDERSTANDING, STAGE_PLANNING, STAGE_VERIFYING}:
        raise WebAgentWorkflowError("WORKFLOW_TRANSITION_INVALID", "当前阶段不能接收分析规划结果")
    commands = [item for item in response.get("recommendedCommands") or [] if isinstance(item, Mapping)]
    llm_plan = response.get("llmPlan") if isinstance(response.get("llmPlan"), Mapping) else {}
    plan = llm_plan.get("plan") if isinstance(llm_plan.get("plan"), Mapping) else {}
    needs_clarification = bool(plan.get("needsClarification"))
    result = deepcopy(dict(workflow))
    analysis_definition = response.get("analysisDefinition") if isinstance(response.get("analysisDefinition"), Mapping) else {}
    result["analysisDefinitionDigest"] = str(analysis_definition.get("definitionDigest") or "")
    result["planDigest"] = plan_digest(
        commands,
        response.get("semanticQueryPlan") if isinstance(response.get("semanticQueryPlan"), Mapping) else None,
        analysis_definition,
    )
    result["actionDigests"] = []
    result["completedActionDigests"] = []
    result["confirmedActionKey"] = ""
    result["confirmedActionDigest"] = ""
    if stage == STAGE_UNDERSTANDING:
        direct_read_only_result = (
            response.get("intent") == "table-summary"
            and response.get("matchConfirmationRequired") is False
            and not commands
            and not bool(response.get("requiresConfirmation"))
            and not needs_clarification
            and not isinstance(response.get("semanticQueryPlan"), Mapping)
            and not isinstance(response.get("analysisDefinition"), Mapping)
        )
        if direct_read_only_result:
            result["planDigest"] = ""
            result["analysisDefinitionDigest"] = ""
            result["actionDigests"] = []
            return _set_stage(result, STAGE_COMPLETED, "只读数据源概况已返回，无需确认匹配", timestamp=timestamp)
        result["planDigest"] = ""
        result["analysisDefinitionDigest"] = ""
        result["actionDigests"] = []
        return _set_stage(result, STAGE_AWAITING_MATCH, "已完成意图理解，请确认匹配对象后再生成计划", timestamp=timestamp)
    if needs_clarification:
        result["planDigest"] = ""
        return _set_stage(result, STAGE_AWAITING_MATCH, "分析对象仍有歧义，需要确认匹配", timestamp=timestamp)
    actions = [
        item.get("action")
        for item in commands
        if isinstance(item.get("action"), Mapping) and item.get("action", {}).get("kind")
    ]
    try:
        for action in actions:
            validate_web_agent_action(action)
    except WebAgentActionCatalogError as error:
        raise WebAgentWorkflowError("WORKFLOW_ACTION_INVALID", str(error)) from error
    result["actionDigests"] = [action_digest(action) for action in actions]
    if actions:
        return _set_stage(result, STAGE_AWAITING_ACTION, "分析计划已生成，等待确认具体操作", timestamp=timestamp)
    return _set_stage(result, STAGE_COMPLETED, "分析已完成，没有需要确认的结构化动作", timestamp=timestamp)


def confirm_action(
    workflow: Mapping[str, Any],
    *,
    expected_plan_digest: str,
    action_key: str,
    action: Mapping[str, Any],
    timestamp: str | None = None,
) -> dict[str, Any]:
    require_capability(workflow, "confirm-action")
    try:
        validate_web_agent_action(action)
    except WebAgentActionCatalogError as error:
        raise WebAgentWorkflowError("WORKFLOW_ACTION_INVALID", str(error)) from error
    current_plan_digest = str(workflow.get("planDigest") or "")
    if not expected_plan_digest or expected_plan_digest != current_plan_digest:
        raise WebAgentWorkflowError("WORKFLOW_PLAN_CHANGED", "分析计划已经变化，请重新检查操作草案")
    if not action_key:
        raise WebAgentWorkflowError("WORKFLOW_ACTION_INVALID", "缺少稳定动作键")
    next_action_digest = action_digest(action)
    expected_definition_digest = str(workflow.get("analysisDefinitionDigest") or "")
    action_definition_digest = str(action.get("analysisDefinitionDigest") or "")
    if expected_definition_digest and action_definition_digest != expected_definition_digest:
        raise WebAgentWorkflowError("WORKFLOW_DEFINITION_CHANGED", "分析口径已经变化，请重新检查操作草案")
    action_digests = [str(item) for item in workflow.get("actionDigests") or [] if str(item)]
    if next_action_digest not in action_digests:
        raise WebAgentWorkflowError("WORKFLOW_ACTION_CHANGED", "当前操作不属于已确认的分析计划")
    if next_action_digest in {str(item) for item in workflow.get("completedActionDigests") or []}:
        raise WebAgentWorkflowError("WORKFLOW_ACTION_COMPLETED", "当前操作已经执行完成")
    result = deepcopy(dict(workflow))
    result["confirmedActionKey"] = action_key
    result["confirmedActionDigest"] = next_action_digest
    return _set_stage(result, STAGE_EXECUTING, "已确认当前操作，开始执行", timestamp=timestamp)


def begin_verification(
    workflow: Mapping[str, Any],
    *,
    action_key: str,
    action: Mapping[str, Any],
    timestamp: str | None = None,
    allow_expired: bool = False,
) -> dict[str, Any]:
    if str(workflow.get("stage") or "") != STAGE_EXECUTING:
        raise WebAgentWorkflowError("WORKFLOW_TRANSITION_INVALID", "当前没有正在执行的操作")
    if action_key != str(workflow.get("confirmedActionKey") or ""):
        raise WebAgentWorkflowError("WORKFLOW_ACTION_CHANGED", "执行结果与已确认操作不一致")
    if action_digest(action) != str(workflow.get("confirmedActionDigest") or ""):
        raise WebAgentWorkflowError("WORKFLOW_ACTION_CHANGED", "操作内容已经变化，需要重新确认")
    require_active_confirmation_window(
        workflow.get("confirmationHighWater")
        if isinstance(workflow.get("confirmationHighWater"), Mapping)
        else None,
        allow_expired=allow_expired,
    )
    return _set_stage(workflow, STAGE_VERIFYING, "操作已执行，正在验证结果", timestamp=timestamp)


def complete_verification(
    workflow: Mapping[str, Any],
    *,
    success: bool,
    resume_planning: bool = False,
    reason: str = "",
    timestamp: str | None = None,
) -> dict[str, Any]:
    if str(workflow.get("stage") or "") != STAGE_VERIFYING:
        raise WebAgentWorkflowError("WORKFLOW_TRANSITION_INVALID", "当前阶段不能提交验证结果")
    result = deepcopy(dict(workflow))
    completed_action_digests = [
        str(item) for item in result.get("completedActionDigests") or [] if str(item)
    ]
    confirmed_digest = str(result.get("confirmedActionDigest") or "")
    if success and confirmed_digest and confirmed_digest not in completed_action_digests:
        completed_action_digests.append(confirmed_digest)
    result["completedActionDigests"] = completed_action_digests
    result["confirmedActionKey"] = ""
    result["confirmedActionDigest"] = ""
    if not success:
        return _set_stage(result, STAGE_FAILED, reason or "操作结果验证失败", timestamp=timestamp)
    if resume_planning:
        result["planRevision"] = int(result.get("planRevision") or 0) + 1
        result["planDigest"] = ""
        result["analysisDefinitionDigest"] = ""
        return _set_stage(result, STAGE_PLANNING, reason or "前置条件已完成，重新生成分析计划", timestamp=timestamp)
    remaining_actions = [
        item for item in result.get("actionDigests") or []
        if str(item) not in set(completed_action_digests)
    ]
    if remaining_actions:
        return _set_stage(result, STAGE_AWAITING_ACTION, reason or "当前操作验证通过，可继续执行其他操作", timestamp=timestamp)
    return _set_stage(result, STAGE_COMPLETED, reason or "操作结果验证通过", timestamp=timestamp)


def fail_workflow(workflow: Mapping[str, Any], reason: str, *, timestamp: str | None = None) -> dict[str, Any]:
    if str(workflow.get("stage") or "") in TERMINAL_STAGES:
        raise WebAgentWorkflowError("RUN_ALREADY_TERMINAL", "工作流已经结束")
    return _set_stage(workflow, STAGE_FAILED, reason or "分析失败", timestamp=timestamp)


def cancel_workflow(workflow: Mapping[str, Any], reason: str = "用户取消分析", *, timestamp: str | None = None) -> dict[str, Any]:
    if str(workflow.get("stage") or "") in TERMINAL_STAGES:
        raise WebAgentWorkflowError("RUN_ALREADY_TERMINAL", "工作流已经结束")
    return _set_stage(workflow, STAGE_CANCELED, reason, timestamp=timestamp)


def public_workflow(workflow: Mapping[str, Any]) -> dict[str, Any]:
    result = {
        key: deepcopy(workflow.get(key))
        for key in (
            "workflowKey", "workflowVersion", "stage", "stageLabel", "requiresUserInput",
            "allowedCapabilities", "selectionDigest", "planRevision", "planDigest",
            "analysisDefinitionDigest",
            "actionDigests", "completedActionDigests",
            "transitionReason", "createdAt", "updatedAt",
        )
    }
    result["actionCount"] = len(result.get("actionDigests") or [])
    result["completedActionCount"] = len(result.get("completedActionDigests") or [])
    return result

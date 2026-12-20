"""将已认证的网页请求转换为工作流任务，并统一首次提交和重放的回执。"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from operation_runtime import (
    OperationConflict,
    TaskSpec,
    operation_idempotency_intent_digest,
    same_task_idempotency_intent,
)
from web_agent.application_service import build_confirmation_prompt, capture_web_agent_confirmation_high_water
from web_agent.runs import WebAgentRunError, get_scoped_request_run, get_scoped_run
from web_agent.workflow import (
    WebAgentWorkflowError,
    begin_verification,
    confirm_action,
    confirm_match,
    new_workflow,
    normalize_selection,
    public_workflow,
    update_selection,
)
from workspace_database import WorkspaceDatabaseConnection


_EVENTS = {
    "start-request": ("web-agent.ask", "理解分析需求"),
    "update-selection": ("web-agent.match-update", "更新匹配对象"),
    "confirm-match": ("web-agent.plan", "生成分析计划"),
    "confirm-action": ("web-agent.action-confirmation", "确认执行操作"),
    "action-result": ("web-agent.action-result", "验证操作结果"),
}
OpenConnection = Callable[[], AbstractContextManager[WorkspaceDatabaseConnection]]


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _result_workflow(result: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    # 旧记录使用 workflow。空对象也是显式结果，不能用请求中的状态替换。
    for key in ("workflowState", "workflow"):
        if isinstance(result.get(key), dict):
            return result[key]
    return fallback


class RunSubmission:
    """绑定单次请求的可信主体，不从请求体提取工作区、操作者或角色。"""

    def __init__(
        self, payload: dict[str, Any], *, user_workspace_key: str, workspace_key: str, actor: str, role: str,
    ) -> None:
        self.payload = payload
        self.event = str(payload.get("eventType") or "start-request").strip()
        self.session_key = str(payload.get("sessionKey") or "").strip() or f"session_{uuid.uuid4().hex}"
        self.request_id = str(payload.get("requestId") or "").strip()
        if self.event not in _EVENTS:
            raise WebAgentWorkflowError("WORKFLOW_EVENT_INVALID", f"不支持的工作流事件：{self.event}")
        self.kind, self.title = _EVENTS[self.event]
        self._scope = {
            "user_workspace_key": user_workspace_key,
            "workspace_key": workspace_key,
            "actor": actor,
            "role": role,
        }
        # 摘要使用原始请求，不包含服务端生成的会话键和后续规范化结果。
        self.intent_digest = operation_idempotency_intent_digest({
            "schema": "abcd.web-agent.run-idempotency-intent.v1",
            "kind": self.kind,
            "scope": {
                "userWorkspaceKey": user_workspace_key,
                "workspaceKey": workspace_key,
                "actor": actor,
                "role": role,
            },
            "request": payload,
        }) if self.request_id else ""

    def _task_spec(self, operation_key: str, *, payload: dict | None = None, context_digest: str = "") -> TaskSpec:
        return TaskSpec.create(
            operation_key=operation_key,
            **self._scope,
            kind=self.kind,
            persistence_policy="durable",
            request_id=self.request_id,
            idempotency_digest=self.intent_digest,
            payload=payload,
            timeout_seconds=120,
            backend_policy="thread" if payload is not None else "inline",
            context_digest=context_digest,
        )

    def replay(self, connection: WorkspaceDatabaseConnection) -> dict[str, Any] | None:
        run = get_scoped_request_run(connection, self.request_id, **self._scope)
        if not run:
            return None
        try:
            stored = TaskSpec.from_mapping(_object(run.get("taskSpec")))
            requested = self._task_spec("run_idempotency_probe")
        except Exception as error:
            raise OperationConflict("requestId 的既有幂等意图无效") from error
        if not same_task_idempotency_intent(stored, requested):
            raise OperationConflict("requestId 已用于不同幂等意图")
        return self._response(run, created=False)

    def _previous(self, open_connection: OpenConnection) -> tuple[dict, dict, dict]:
        key = str(self.payload.get("previousRunKey") or "").strip()
        if not key:
            raise WebAgentRunError("RUN_PREVIOUS_REQUIRED", "缺少上一阶段任务", status=400)
        with open_connection() as connection:
            run = get_scoped_run(connection, key, **self._scope)
        if not run or run.get("sessionKey") != self.session_key:
            raise WebAgentRunError("RUN_NOT_FOUND", "未找到当前会话的上一阶段任务", status=404)
        scope = _object(_object(run.get("taskSpec")).get("scope"))
        if (
            str(scope.get("actor") or "").strip() != self._scope["actor"]
            or str(scope.get("role") or "").strip().lower() != self._scope["role"]
        ):
            raise WebAgentRunError(
                "RUN_SUBJECT_CHANGED", "WebAgent 工作流操作者或角色已变化，请由当前主体重新发起", status=409,
            )
        result = _object(run.get("result"))
        ask = _object(result.get("agentAsk"))
        workflow = _result_workflow(result, {})
        if not ask or not workflow:
            raise WebAgentRunError("RUN_RESULT_INCOMPLETE", "上一阶段结果不完整，请重新分析", status=409)
        return run, ask, workflow

    def prepare(self, open_connection: OpenConnection) -> dict[str, Any]:
        payload = self.payload
        selection = normalize_selection(_object(payload.get("selection")))
        previous_key = ""
        action, execution = {}, {}
        action_key = ""
        if self.event == "start-request":
            prompt = str(payload.get("prompt") or "").strip()
            if not prompt:
                raise WebAgentRunError("AGENT_PROMPT_REQUIRED", "请输入分析需求", status=400)
            if len(prompt) > 2000:
                raise WebAgentRunError("AGENT_PROMPT_TOO_LONG", "分析需求过长，请控制在 2000 字以内", status=400)
            workflow = new_workflow(prompt=prompt, selection=selection)
        else:
            previous, ask, workflow = self._previous(open_connection)
            previous_key = previous.get("runKey")
            if self.event in {"update-selection", "confirm-match"}:
                workflow = update_selection(workflow, selection)
                if self.event == "confirm-match":
                    digest = str(payload.get("selectionDigest") or "").strip() or str(workflow.get("selectionDigest") or "")
                    workflow = confirm_match(workflow, expected_selection_digest=digest)
            else:
                action = _object(payload.get("action"))
                action_key = str(payload.get("actionKey") or "").strip()
                if self.event == "confirm-action":
                    if self._scope["role"] not in {"owner", "editor"}:
                        raise WebAgentRunError("WORKSPACE_ROLE_FORBIDDEN", "查看者不能确认 WebAgent 操作", status=403)
                    workflow = confirm_action(
                        workflow, expected_plan_digest=str(payload.get("planDigest") or "").strip(),
                        action_key=action_key, action=action,
                    )
                    with open_connection() as connection:
                        workflow["confirmationHighWater"] = capture_web_agent_confirmation_high_water(
                            connection, action, action_key=action_key, **self._scope,
                        )
                elif self.event == "action-result":
                    execution = _object(payload.get("execution"))
                    # 仅核验已审计写入的结果，不授予新的写入权限。
                    workflow = begin_verification(workflow, action_key=action_key, action=action, allow_expired=True)
            prompt = str(ask.get("question") or previous.get("request", {}).get("prompt") or "")
            if self.event == "confirm-match":
                prompt = build_confirmation_prompt(prompt, ask, selection)

        return {
            "eventType": self.event,
            "prompt": prompt,
            "selection": selection,
            "keepSession": bool(payload.get("keepSession")),
            "previousRunKey": previous_key,
            "actionKey": action_key,
            "action": action,
            "execution": execution,
            "workflowState": workflow,
        }

    def task(self, operation_key: str, request: dict[str, Any], context_digest: str) -> TaskSpec:
        workflow = request["workflowState"]
        return self._task_spec(operation_key, context_digest=context_digest, payload={
            "_agentRun": {
                "sessionKey": self.session_key,
                "workflowKey": str(workflow["workflowKey"]),
                "title": self.title,
                "stage": str(workflow["stage"]),
                "startMessage": "正在启动 AI 分析",
            },
            "request": request,
        })

    def receipt(
        self, connection: WorkspaceDatabaseConnection, operation_key: str, *, created: bool, request: dict,
    ) -> dict[str, Any]:
        run = get_scoped_run(connection, operation_key, **self._scope)
        if not run:
            raise WebAgentRunError("RUN_NOT_FOUND", "任务提交后未找到持久记录", status=500)
        return self._response(run, created=created, submitted=request["workflowState"])

    def _response(self, run: dict, *, created: bool, submitted: dict | None = None) -> dict[str, Any]:
        stored = _object(run.get("request"))
        # 并发重试可能在预查后命中另一请求已入队的任务，必须优先使用持久化状态。
        fallback = stored.get("workflowState")
        if not isinstance(fallback, dict):
            fallback = submitted if submitted is not None else {}
        workflow = _result_workflow(_object(run.get("result")), fallback)
        if submitted is None and not workflow:
            raise OperationConflict("requestId 的既有 WebAgent 工作流回执不完整")
        return {
            "agentRun": run,
            "workflow": public_workflow(workflow),
            "session": {
                "sessionKey": str(run.get("sessionKey") or self.session_key),
                "keep": bool(stored.get("keepSession")),
            },
            "created": created,
        }

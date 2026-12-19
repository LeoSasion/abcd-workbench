from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from web_agent.runs import WebAgentRunError, connection_scope, get_scoped_run
from web_agent.workflow import (
    STAGE_AWAITING_MATCH,
    WEB_AGENT_CONFIRMATION_TTL_SECONDS,
    WebAgentWorkflowError,
    action_digest,
    apply_web_agent_result,
    complete_verification,
    public_workflow,
    require_active_confirmation_window,
)
from analysis_definition import (
    ANALYSIS_RECEIPT_SCHEMA,
    SERVER_ANALYSIS_RECEIPT_ORIGIN,
    build_analysis_receipt,
    build_definition_digest,
)
from analysis_planner import build_analysis_plan
from asset_provenance import parse_domain_enhancement_source, resolve_domain_enhancement_source
from bi_metadata import get_table_modules, safe_index_name
from business_knowledge import build_business_context
from calculated_fields import normalize_calculated_field_key
from chart_capabilities import recommend_charts
from dashboard_schema import dashboard_exists, read_dashboard_config_row
from operation_runtime import OperationContextChanged, OperationValidationError
from product_hardening import AuditEventSpec, AUDIT_EVENT_TABLE, DASHBOARD_VERSION_TABLE
from relationship_tools import (
    normalize_pre_aggregation,
    normalize_relation_filters,
    normalize_relationship_mappings,
    relationship_widget_analysis,
)
from sqlite_helpers import quote_identifier, table_columns, table_exists
from stored_json import decode_coerced_json_or_default
from web_agent.action_catalog import WebAgentActionCatalogError, validate_web_agent_action
from web_agent.context import (
    WebAgentContextReceipt,
    activate_web_agent_context_receipt,
)
from workspace_database import database_index_exists, database_table_info
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    METRIC_TABLE,
    NAV_TABLE,
    RELATION_TABLE,
    TABLE_VIEW_TABLE,
)


class WebAgentTaskContext(Protocol):
    def check_canceled(self) -> None: ...

    def progress(
        self,
        stage: str,
        progress: int | None,
        message: str,
        data: Mapping[str, Any] | None = None,
    ) -> None: ...


AnalysisPlanner = Callable[..., dict[str, Any]]


RECOMMENDATION_SET_SCHEMA = "abcd.web-agent.dashboard-recommendation-set.v1"


def _recommendation_set_digest(
    dashboard_key: str,
    table_key: str,
    widgets: list[dict[str, Any]],
) -> str:
    payload = {
        "schema": RECOMMENDATION_SET_SCHEMA,
        "dashboardKey": dashboard_key,
        "tableKey": table_key,
        "widgets": widgets,
    }
    digest = sha256_compact_sorted_json(payload, default=str)
    return f"sha256:{digest}"


def _server_recommended_widgets(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
) -> list[dict[str, Any]]:
    dashboard_key = str(action.get("dashboardKey") or "").strip()
    table_key = str(action.get("tableKey") or "").strip()
    if not dashboard_key or not table_key or not table_exists(connection, table_key):
        raise OperationValidationError("批量推荐动作的目标看板或数据表不可用")
    try:
        limit = max(1, min(12, int(action.get("limit") or 4)))
    except (TypeError, ValueError) as error:
        raise OperationValidationError("批量推荐动作的 limit 必须是 1-12 的整数") from error
    module = next(
        (item for item in get_table_modules(connection) if item.get("tableKey") == table_key),
        {},
    )
    table_name = str(module.get("name") or table_key)
    info_columns = database_table_info(connection, table_key)
    columns = [column.name for column in info_columns if column.name.strip()]
    numeric_columns = [
        column.name
        for column in info_columns
        if any(token in column.data_type.upper() for token in ("INT", "REAL", "NUM", "DEC", "DOUBLE", "FLOAT"))
    ]
    dimension_columns = [column for column in columns if column not in set(numeric_columns)]
    candidates: list[dict[str, Any]] = [{
        "widgetType": "metric",
        "title": f"{table_name}记录数",
        "tableKey": table_key,
        "aggregation": "count",
        "valueFormat": "plain",
        "filters": [],
    }]
    if numeric_columns:
        candidates.append({
            "widgetType": "metric",
            "title": f"{numeric_columns[0]}合计",
            "tableKey": table_key,
            "measure": numeric_columns[0],
            "aggregation": "sum",
            "valueFormat": "auto",
            "filters": [],
        })
    if dimension_columns:
        grouped: dict[str, Any] = {
            "widgetType": "bar",
            "title": f"按{dimension_columns[0]}统计",
            "tableKey": table_key,
            "dimension": dimension_columns[0],
            "aggregation": "count",
            "valueFormat": "plain",
            "filters": [],
        }
        if numeric_columns:
            grouped.update({"measure": numeric_columns[0], "aggregation": "sum", "valueFormat": "auto"})
        candidates.append(grouped)
    candidates.append({
        "widgetType": "table",
        "title": f"{table_name}明细",
        "tableKey": table_key,
        "aggregation": "count",
        "valueFormat": "plain",
        "filters": [],
    })
    existing: set[tuple[str, str, str]] = set()
    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        rows = connection.execute(
            f"""
            SELECT "图表类型", "标题", "数据源键"
            FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
            WHERE "仪表盘键" = ?
            """,
            (dashboard_key,),
        ).fetchall()
        existing = {(str(row[0]), str(row[1]), str(row[2])) for row in rows}
    frozen = [
        candidate
        for candidate in candidates
        if (
            str(candidate["widgetType"]),
            str(candidate["title"]),
            str(candidate["tableKey"]),
        ) not in existing
    ][:limit]
    if not frozen:
        raise OperationValidationError("当前数据源没有可冻结的新推荐组件")
    return frozen


def bind_web_agent_action_ids(
    response: Mapping[str, Any],
    workflow: Mapping[str, Any],
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Bind each planned write action to a server-generated, workflow-local audit key."""
    result = dict(response)
    raw_commands = response.get("recommendedCommands")
    if not isinstance(raw_commands, list):
        return result
    workflow_key = str(workflow.get("workflowKey") or "").strip()
    if not workflow_key:
        raise OperationValidationError("WebAgent 工作流缺少稳定 workflowKey，无法绑定写动作审计")
    plan_revision = str(workflow.get("planRevision") or 0)
    commands: list[Any] = []
    for index, raw_command in enumerate(raw_commands):
        if not isinstance(raw_command, Mapping):
            commands.append(raw_command)
            continue
        command = dict(raw_command)
        raw_action = command.get("action")
        if not isinstance(raw_action, Mapping) or not raw_action.get("kind"):
            commands.append(command)
            continue
        action = dict(raw_action)
        try:
            policy = validate_web_agent_action(action)
        except WebAgentActionCatalogError:
            # Workflow validation remains the single source of the public catalog error.
            commands.append(command)
            continue
        if policy.writes:
            if policy.kind == "insert-recommended-widgets":
                if connection is None:
                    raise OperationValidationError("批量推荐动作必须在受信任工作区连接中冻结推荐集合")
                frozen_widgets = _server_recommended_widgets(connection, action)
                action["recommendedWidgets"] = frozen_widgets
                action["recommendationSetDigest"] = _recommendation_set_digest(
                    str(action.get("dashboardKey") or "").strip(),
                    str(action.get("tableKey") or "").strip(),
                    frozen_widgets,
                )
            if policy.kind in {"insert-widget", "insert-recommended-widgets"}:
                if connection is None:
                    raise OperationValidationError("看板组件动作必须在受信任工作区连接中规范化")
                if policy.kind == "insert-widget" and isinstance(action.get("analysisDefinition"), Mapping):
                    effect = _confirmed_widget_effect(connection, action)
                    action["analysisSemanticKey"] = _widget_semantic_key(effect)
            unbound_action = {
                str(key): value
                for key, value in action.items()
                if str(key) not in {"id", "operationKey"}
            }
            canonical_action = compact_sorted_json(unbound_action, default=str)
            seed = "\x00".join((workflow_key, plan_revision, str(index), canonical_action))
            action.pop("operationKey", None)
            action["id"] = f"web-action-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:40]}"
            command["action"] = action
        commands.append(command)
    result["recommendedCommands"] = commands
    return result


def _candidate_by_key(candidates: Any, key: str, key_names: tuple[str, ...]) -> dict[str, Any]:
    if not key:
        return {}
    for candidate in candidates or []:
        if not isinstance(candidate, dict):
            continue
        if any(str(candidate.get(name) or "") == key for name in key_names):
            return candidate
    return {}


def _business_scope_confirmation_label(scope: dict[str, Any], fallback: str) -> str:
    label = str(scope.get("label") or scope.get("name") or fallback).strip()
    clauses: list[str] = []
    for rule in scope.get("filters", []) if isinstance(scope.get("filters"), list) else []:
        if not isinstance(rule, dict):
            continue
        field = str(rule.get("field") or "").strip()
        value = str(rule.get("value") or "").strip()
        if not field or not value:
            continue
        operator = "包含" if str(rule.get("operator") or "equals").lower() == "contains" else "="
        clauses.append(f"{field}{operator}{value}")
    expression = " AND ".join(clauses)
    return f"{label}（{expression}）" if expression and expression not in label else label


def _relationship_confirmation_label(relationship: dict[str, Any]) -> str:
    left = relationship.get("leftTable") if isinstance(relationship.get("leftTable"), dict) else {}
    right = relationship.get("rightTable") if isinstance(relationship.get("rightTable"), dict) else {}
    left_name = str(left.get("name") or relationship.get("leftTableName") or relationship.get("leftTableKey") or "左表")
    right_name = str(right.get("name") or relationship.get("rightTableName") or relationship.get("rightTableKey") or "右表")
    mappings = relationship.get("fieldMappings") if isinstance(relationship.get("fieldMappings"), list) else []
    mapping_labels = [
        f"{left_name}.{str(item.get('leftField') or '').strip()}={right_name}.{str(item.get('rightField') or '').strip()}"
        for item in mappings
        if isinstance(item, dict) and str(item.get("leftField") or "").strip() and str(item.get("rightField") or "").strip()
    ]
    parts = [" AND ".join(mapping_labels)] if mapping_labels else [f"{left_name}与{right_name}"]
    filters = relationship.get("relationFilters") if isinstance(relationship.get("relationFilters"), list) else []
    filter_labels: list[str] = []
    for rule in filters:
        if not isinstance(rule, dict) or rule.get("enabled") is False:
            continue
        field = str(rule.get("field") or "").strip()
        value = str(rule.get("value") or "").strip()
        if not field:
            continue
        side = left_name if str(rule.get("side") or "right").lower() == "left" else right_name
        operator = {
            "contains": "包含",
            "equals": "等于",
            "notEquals": "不等于",
            "notEmpty": "非空",
        }.get(str(rule.get("operator") or "equals"), str(rule.get("operator") or "等于"))
        filter_labels.append(f"{side}.{field}{operator}{value}".rstrip())
    if filter_labels:
        parts.append(f"限定 {' AND '.join(filter_labels)}")
    pre_aggregation = relationship.get("preAggregation") if isinstance(relationship.get("preAggregation"), dict) else {}
    if pre_aggregation.get("enabled"):
        side_name = left_name if str(pre_aggregation.get("side") or "right").lower() == "left" else right_name
        group_fields = [str(field).strip() for field in pre_aggregation.get("groupFields") or [] if str(field).strip()]
        measures = []
        for item in pre_aggregation.get("measures") or []:
            if not isinstance(item, dict) or not str(item.get("field") or "").strip():
                continue
            field = str(item.get("field") or "").strip()
            aggregation = str(item.get("aggregation") or "sum")
            measures.append(f"原值透传({field})" if aggregation == "none" else f"{aggregation}({field})")
        detail = "、".join(filter(None, [" + ".join(group_fields), "、".join(measures)]))
        parts.append(f"{side_name}连接前处理{f'（{detail}）' if detail else ''}")
    return "；".join(parts)


def build_confirmation_prompt(
    base_prompt: str,
    previous_agent_ask: dict[str, Any],
    selection: dict[str, Any],
) -> str:
    prompt = re.sub(
        r"；(目标仪表盘|数据口径|目标数据表|关系口径确认|业务口径确认)：[^；]+",
        "",
        str(base_prompt or ""),
    ).strip()
    matched = previous_agent_ask.get("matched") if isinstance(previous_agent_ask.get("matched"), dict) else {}
    extras: list[str] = []
    relationship = selection.get("relationship") if isinstance(selection.get("relationship"), dict) else {}
    relationship_match = matched.get("relationshipMatch") if isinstance(matched.get("relationshipMatch"), dict) else {}
    if relationship or relationship_match:
        selected_relationship = dict(relationship_match)
        selected_relationship.update(relationship)
        extras.append(f"关系口径确认：{_relationship_confirmation_label(selected_relationship)}")
    else:
        scope_key = str(selection.get("businessScopeKey") or "")
        scope = _candidate_by_key(
            matched.get("businessScopeCandidates"), scope_key, ("key", "id", "scopeKey", "label")
        )
        if scope:
            extras.append(f"业务口径确认：{_business_scope_confirmation_label(scope, scope_key)}")
        field_ids = [str(item) for item in selection.get("fieldIds") or [] if str(item)]
        fields = [
            _candidate_by_key(matched.get("fieldCandidates"), field_id, ("id", "field", "label"))
            for field_id in field_ids
        ]
        field_labels = [
            str(item.get("label") or item.get("field") or "").strip()
            for item in fields if item
        ]
        if field_labels:
            extras.append(f"数据口径：{'、'.join(field_labels)}")
        elif selection.get("tableKey"):
            table = _candidate_by_key(
                matched.get("tableCandidates"), str(selection["tableKey"]), ("tableKey", "key")
            ) or (matched.get("table") if isinstance(matched.get("table"), dict) else {})
            extras.append(f"目标数据表：{str(table.get('name') or table.get('tableName') or selection['tableKey'])}")
    dashboard_key = str(selection.get("dashboardKey") or "")
    if dashboard_key:
        dashboard = _candidate_by_key(
            matched.get("dashboardCandidates"), dashboard_key, ("key", "dashboardKey", "name")
        ) or (matched.get("dashboard") if isinstance(matched.get("dashboard"), dict) else {})
        extras.append(f"目标仪表盘：{str(dashboard.get('name') or dashboard.get('key') or dashboard_key)}")
    return f"{prompt}；{'；'.join(extras)}" if extras else prompt


def enforce_web_agent_workflow_result(response: dict[str, Any], workflow: dict[str, Any]) -> dict[str, Any]:
    result = dict(response)
    if workflow.get("stage") == STAGE_AWAITING_MATCH:
        result["recommendedCommands"] = []
        result["requiresConfirmation"] = False
        llm_plan = result.get("llmPlan") if isinstance(result.get("llmPlan"), dict) else {}
        plan = llm_plan.get("plan") if isinstance(llm_plan.get("plan"), dict) else {}
        if plan:
            plan["analysisPlan"] = []
            plan["suggestedCharts"] = []
            plan["safeCommands"] = []
            plan["needsClarification"] = True
    result["workflow"] = public_workflow(workflow)
    return result


def web_agent_response_business_context(connection: sqlite3.Connection, response: dict[str, Any]) -> dict[str, Any]:
    matched = response.get("matched") if isinstance(response.get("matched"), dict) else {}
    table = matched.get("table") if isinstance(matched.get("table"), dict) else {}
    dashboard = matched.get("dashboard") if isinstance(matched.get("dashboard"), dict) else {}
    relationship = matched.get("relationshipMatch") if isinstance(matched.get("relationshipMatch"), dict) else {}
    table_key = str(table.get("tableKey") or table.get("key") or "")
    fields = [
        {"tableKey": table_key, "field": str(field)}
        for field in matched.get("referencedFields") or []
        if table_key and str(field)
    ]
    relationship_keys = [str(relationship.get("relationKey") or "")] if relationship else []
    return build_business_context(
        connection,
        prompt=str(response.get("question") or ""),
        table_keys=[table_key] if table_key else [],
        fields=fields,
        relationship_keys=relationship_keys,
        dashboard_key=str(dashboard.get("key") or dashboard.get("dashboardKey") or ""),
    )


def web_agent_response_chart_receipt(connection: sqlite3.Connection, response: dict[str, Any]) -> dict[str, Any]:
    matched = response.get("matched") if isinstance(response.get("matched"), dict) else {}
    referenced_fields = [str(item) for item in matched.get("referencedFields") or [] if str(item)]
    llm_plan = response.get("llmPlan") if isinstance(response.get("llmPlan"), dict) else {}
    plan = llm_plan.get("plan") if isinstance(llm_plan.get("plan"), dict) else {}
    suggested = plan.get("suggestedCharts") if isinstance(plan.get("suggestedCharts"), list) else []
    commands = response.get("recommendedCommands") if isinstance(response.get("recommendedCommands"), list) else []
    chart_action = next((
        command.get("action")
        for command in commands
        if isinstance(command, dict)
        and isinstance(command.get("action"), dict)
        and command["action"].get("kind") in {"insert-widget", "insert-dashboard-widget"}
    ), {})
    intent = "comparison"
    question = str(response.get("question") or "")
    if any(term in question for term in ("相关", "散点")):
        intent = "correlation"
    elif any(term in question for term in ("热力", "矩阵")):
        intent = "matrix"
    elif any(term in question for term in ("瀑布", "增减", "贡献")):
        intent = "contribution"
    elif any(term in question for term in ("直方", "频数", "区间分布")):
        intent = "numeric-distribution"
    elif any(term in question for term in ("层级", "矩形树", "树图")):
        intent = "hierarchy"
    elif any(term in question for term in ("堆叠", "分组构成")):
        intent = "stacked-comparison"
    elif any(term in question for term in ("趋势", "按月", "按日", "时间")):
        intent = "trend"
    elif any(term in question for term in ("占比", "比例", "构成")):
        intent = "composition"
    elif any(term in question for term in ("排行", "前十", "Top")):
        intent = "ranking"
    preferred_type = str(chart_action.get("widgetType") or "")
    fallback = chart_action.get("capabilityFallback") if isinstance(chart_action.get("capabilityFallback"), dict) else {}
    if fallback.get("from"):
        preferred_type = str(fallback["from"])
    chart_text = " ".join(str(item.get("title") or "") for item in suggested if isinstance(item, dict))
    for keyword, chart_type in (
        ("堆叠", "stacked-bar"), ("散点", "scatter"), ("热力", "heatmap"),
        ("瀑布", "waterfall"), ("矩形树", "treemap"), ("直方", "histogram"),
        ("饼", "pie"), ("折线", "line"), ("条形", "bar"), ("柱", "bar"),
    ):
        if not preferred_type and (keyword in question or keyword in chart_text):
            preferred_type = chart_type
            break
    dimensions = [
        str(field) for field in (chart_action.get("dimension"), chart_action.get("secondaryDimension"))
        if field is not None and str(field).strip()
    ]
    measures = [
        str(field) for field in (chart_action.get("measure"), chart_action.get("secondaryMeasure"))
        if field is not None and str(field).strip()
    ]
    dimension_count = len(dimensions) if chart_action else (1 if referenced_fields else 0)
    if preferred_type == "histogram":
        dimension_count = 0
    measure_count = len(measures) if chart_action else (1 if referenced_fields or suggested else 0)
    if chart_action and not measure_count and preferred_type not in {"slicer", "text", "table"}:
        measure_count = 1
    category_count = None
    series_count = None
    table = matched.get("table") if isinstance(matched.get("table"), dict) else {}
    table_key = str(chart_action.get("tableKey") or table.get("tableKey") or table.get("key") or "")
    if table_key and table_exists(connection, table_key) and dimensions:
        available_columns = set(table_columns(connection, table_key))
        if dimensions[0] in available_columns:
            category_count = int(connection.execute(
                f"SELECT COUNT(DISTINCT CAST({quote_identifier(dimensions[0])} AS TEXT)) "
                f"FROM {quote_identifier(table_key)} WHERE {quote_identifier(dimensions[0])} IS NOT NULL",
            ).fetchone()[0] or 0)
        if len(dimensions) > 1 and dimensions[1] in available_columns:
            series_count = int(connection.execute(
                f"SELECT COUNT(DISTINCT CAST({quote_identifier(dimensions[1])} AS TEXT)) "
                f"FROM {quote_identifier(table_key)} WHERE {quote_identifier(dimensions[1])} IS NOT NULL",
            ).fetchone()[0] or 0)
    receipt = recommend_charts(
        intent=intent,
        dimension_count=dimension_count,
        measure_count=measure_count,
        category_count=category_count,
        series_count=series_count,
        preferred_type=preferred_type,
        limit=3,
    )
    receipt["action"] = {
        "requestedType": str(fallback.get("from") or preferred_type),
        "effectiveType": str(chart_action.get("widgetType") or ""),
        "fallback": fallback,
        "categoryCount": category_count,
        "seriesCount": series_count,
    }
    return receipt


ACTION_VERIFICATION_SCHEMA = "abcd.web-agent.action-verification.v1"
ACTION_CONFIRMATION_HIGH_WATER_SCHEMA = "abcd.web-agent.action-confirmation-high-water.v2"
WEB_AGENT_EXECUTION_GRANT_TABLE = "Agent执行授权"


class WebAgentExecutionGrantError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _parse_json_value(value: Any, fallback: Any) -> Any:
    payload = decode_coerced_json_or_default(value, fallback)
    return payload if isinstance(payload, type(fallback)) else fallback


def _canonical_json(value: Any) -> str:
    return compact_sorted_json(value, default=str)


def _ensure_web_agent_execution_grant_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(WEB_AGENT_EXECUTION_GRANT_TABLE)} (
            "用户工作区键" TEXT NOT NULL,
            "沙盒工作区键" TEXT NOT NULL,
            "请求幂等键" TEXT NOT NULL,
            "动作键" TEXT NOT NULL,
            "动作类型" TEXT NOT NULL,
            "动作摘要" TEXT NOT NULL,
            "动作JSON" TEXT NOT NULL,
            "操作者" TEXT NOT NULL,
            "角色" TEXT NOT NULL,
            "确认时间" TEXT NOT NULL,
            "过期时间" TEXT NOT NULL,
            "高水位JSON" TEXT NOT NULL,
            "创建时间" TEXT NOT NULL,
            PRIMARY KEY ("用户工作区键", "沙盒工作区键", "请求幂等键")
        )
        """
    )


def _latest_dashboard_version_baseline(
    connection: sqlite3.Connection,
    dashboard_key: str,
) -> dict[str, Any]:
    if not dashboard_key or not table_exists(connection, DASHBOARD_VERSION_TABLE):
        return {}
    row = connection.execute(
        f"""
        SELECT "id", "版本号", "配置签名"
        FROM {quote_identifier(DASHBOARD_VERSION_TABLE)}
        WHERE "仪表盘键" = ?
        ORDER BY "版本号" DESC, "id" DESC
        LIMIT 1
        """,
        (dashboard_key,),
    ).fetchone()
    if not row:
        return {}
    return {
        "dashboardKey": dashboard_key,
        "id": int(row[0]),
        "version": int(row[1]),
        "signature": str(row[2] or ""),
    }


def _dashboard_effect_snapshot(
    connection: sqlite3.Connection,
    dashboard_key: str,
) -> dict[str, Any]:
    config_row = read_dashboard_config_row(connection, dashboard_key)
    raw_config = (
        config_row["配置JSON"]
        if config_row is not None and hasattr(config_row, "keys")
        else config_row[0] if config_row is not None else None
    )
    snapshot = {
        "dashboardKey": dashboard_key,
        "config": _parse_json_value(raw_config, {}),
        "widgets": [],
    }
    rows = connection.execute(
        f"""
        SELECT "模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序",
               "领域增强来源JSON"
        FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
        WHERE "仪表盘键" = ?
        ORDER BY "排序", "id"
        """,
        (dashboard_key,),
    ).fetchall()
    snapshot["widgets"] = [
        {key: row[key] for key in row.keys()}
        if hasattr(row, "keys")
        else {
            "模块键": row[0],
            "标题": row[1],
            "图表类型": row[2],
            "数据源键": row[3],
            "配置JSON": row[4],
            "启用": row[5],
            "排序": row[6],
            "领域增强来源JSON": row[7],
        }
        for row in rows
    ]
    return snapshot


def _dashboard_standard_snapshot(
    connection: sqlite3.Connection,
    dashboard_key: str,
) -> dict[str, Any]:
    snapshot = _dashboard_effect_snapshot(connection, dashboard_key)
    snapshot["widgets"] = [
        {
            key: value
            for key, value in widget.items()
            if key != "领域增强来源JSON"
        }
        for widget in snapshot["widgets"]
    ]
    return snapshot


def _snapshot_digest(snapshot: Mapping[str, Any]) -> str:
    return sha256_compact_sorted_json(snapshot, default=str)


def _query_contract_rows(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[Any, ...] = (),
) -> list[dict[str, Any]]:
    cursor = connection.execute(sql, parameters)
    names = [str(item[0]) for item in (cursor.description or [])]
    return [
        {name: row[index] for index, name in enumerate(names)}
        for row in cursor.fetchall()
    ]


def _table_schema_contract(connection: sqlite3.Connection, table_key: str) -> dict[str, Any]:
    normalized = str(table_key or "").strip()
    if not normalized or not table_exists(connection, normalized):
        return {"tableKey": normalized, "exists": False, "columns": []}
    rows = [
        {
            "cid": column.ordinal,
            "name": column.name,
            "type": column.data_type,
            "notnull": column.not_null,
            "dflt_value": column.default_value,
            "pk": column.primary_key,
        }
        for column in database_table_info(connection, normalized)
    ]
    return {"tableKey": normalized, "exists": True, "columns": rows}


def _asset_row_contract(
    connection: sqlite3.Connection,
    table_name: str,
    key_column: str,
    object_key: str,
) -> dict[str, Any]:
    if not object_key or not table_exists(connection, table_name):
        return {"exists": False, "row": {}}
    rows = _query_contract_rows(
        connection,
        f"SELECT * FROM {quote_identifier(table_name)} WHERE {quote_identifier(key_column)} = ? LIMIT 2",
        (object_key,),
    )
    if len(rows) > 1:
        raise OperationValidationError("确认目标资产键不唯一")
    return {"exists": bool(rows), "row": rows[0] if rows else {}}


def _grant_index_exists(
    connection: sqlite3.Connection,
    index_name: str,
    table_key: str,
) -> bool:
    return database_index_exists(connection, index_name, table_name=table_key)


def _calculated_environment_contract(
    connection: sqlite3.Connection,
    table_keys: list[str],
) -> dict[str, Any]:
    normalized = sorted({str(item or "").strip() for item in table_keys if str(item or "").strip()})
    calculated_rows: list[dict[str, Any]] = []
    if normalized and table_exists(connection, CALCULATED_FIELD_TABLE):
        placeholders = ", ".join("?" for _ in normalized)
        calculated_rows = _query_contract_rows(
            connection,
            f"SELECT * FROM {quote_identifier(CALCULATED_FIELD_TABLE)} "
            f'WHERE "数据表键" IN ({placeholders}) ORDER BY "数据表键", "字段键"',
            tuple(normalized),
        )
    return {
        "schemas": [_table_schema_contract(connection, table_key) for table_key in normalized],
        "calculatedFields": calculated_rows,
    }


def _widget_semantic_precondition(
    connection: sqlite3.Connection,
    specs: list[Mapping[str, Any]],
) -> dict[str, Any]:
    table_keys: set[str] = set()
    view_keys: set[str] = set()
    relation_keys: set[str] = set()
    for spec in specs:
        table_key = str(spec.get("tableKey") or "").strip()
        if table_key:
            table_keys.add(table_key)
        view_key = str(spec.get("viewKey") or "").strip()
        if view_key:
            view_keys.add(view_key)
        relationship = spec.get("relationship") if isinstance(spec.get("relationship"), Mapping) else {}
        for field in ("leftTableKey", "rightTableKey"):
            related_table = str(relationship.get(field) or "").strip()
            if related_table:
                table_keys.add(related_table)
        relation_key = str(relationship.get("relationKey") or "").strip()
        if relation_key:
            relation_keys.add(relation_key)
    result = _calculated_environment_contract(connection, sorted(table_keys))
    result["metricDefinitions"] = (
        _query_contract_rows(
            connection,
            f"SELECT * FROM {quote_identifier(METRIC_TABLE)} "
            f'WHERE "数据表键" IN ({",".join("?" for _ in table_keys)}) ORDER BY "数据表键", "指标键"',
            tuple(sorted(table_keys)),
        )
        if table_keys and table_exists(connection, METRIC_TABLE)
        else []
    )
    result["views"] = [
        {"viewKey": key, **_asset_row_contract(connection, TABLE_VIEW_TABLE, "视图键", key)}
        for key in sorted(view_keys)
    ]
    result["relationships"] = [
        {"relationKey": key, **_asset_row_contract(connection, RELATION_TABLE, "关系键", key)}
        for key in sorted(relation_keys)
    ]
    return result


def _non_dashboard_asset_contract(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    *,
    request_key: str,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    if kind == "copy-view":
        source_ref = str(action.get("sourceViewKey") or "").strip()
        if not table_exists(connection, TABLE_VIEW_TABLE):
            raise OperationValidationError("已确认动作的源视图不存在")
        matches = _query_contract_rows(
            connection,
            f"SELECT * FROM {quote_identifier(TABLE_VIEW_TABLE)} "
            'WHERE "视图键" = ? OR "视图名称" = ? ORDER BY CASE WHEN "视图键" = ? THEN 0 ELSE 1 END',
            (source_ref, source_ref, source_ref),
        )
        if not matches or (str(matches[0].get("视图键") or "") != source_ref and len(matches) != 1):
            raise OperationValidationError("已确认动作的源视图不唯一或不存在")
        source = matches[0]
        target_key = (
            f'{str(source.get("模块键") or "").strip()}-'
            f'{hashlib.sha256(f"{user_workspace_key}|{workspace_key}|{request_key}".encode("utf-8")).hexdigest()[:10]}'
        )
        target = _asset_row_contract(connection, TABLE_VIEW_TABLE, "视图键", target_key)
        if target["exists"]:
            raise OperationValidationError("视图复制目标已存在，请重新规划")
        return {
            "kind": kind,
            "objectType": "table-view",
            "objectKey": target_key,
            "mode": "create",
            "baseline": target,
            "source": source,
            "sourceDigest": _snapshot_digest(source),
        }
    if kind == "save-calculated-field":
        table_key = str(action.get("tableKey") or "").strip()
        field_key = str(action.get("fieldKey") or "").strip()
        name = str(action.get("name") or "").strip()
        if not field_key and table_exists(connection, CALCULATED_FIELD_TABLE):
            matching = _query_contract_rows(
                connection,
                f'SELECT * FROM {quote_identifier(CALCULATED_FIELD_TABLE)} WHERE "数据表键" = ? AND "字段名" = ?',
                (table_key, name),
            )
            if len(matching) > 1:
                raise OperationValidationError("附加字段目标不唯一")
            if matching:
                field_key = str(matching[0].get("字段键") or "").strip()
        field_key = field_key or normalize_calculated_field_key(
            table_key,
            name,
            str(action.get("formulaText") or "").strip(),
        )
        target = _asset_row_contract(connection, CALCULATED_FIELD_TABLE, "字段键", field_key)
        return {
            "kind": kind,
            "objectType": "calculated-field",
            "objectKey": f"{table_key}:{field_key}",
            "targetKey": field_key,
            "mode": "update" if target["exists"] else "create",
            "baseline": target,
            "environment": _calculated_environment_contract(connection, [table_key]),
        }
    if kind == "save-relationship":
        relation_key = str(action.get("relationKey") or "").strip()
        if not relation_key:
            digest = hashlib.sha256(
                f"{user_workspace_key}|{workspace_key}|{request_key}".encode("utf-8")
            ).hexdigest()[:12]
            relation_key = f"rel_{digest}"
        target = _asset_row_contract(connection, RELATION_TABLE, "关系键", relation_key)
        expected_effect = _normalized_relationship_effect(connection, action) or {}
        expected_effect["name"] = str(action.get("name") or "").strip() or (
            f"{_grant_table_module_name(connection, str(action.get('leftTableKey') or '').strip())}-"
            f"{_grant_table_module_name(connection, str(action.get('rightTableKey') or '').strip())}关系"
        )
        return {
            "kind": kind,
            "objectType": "relationship",
            "objectKey": relation_key,
            "targetKey": relation_key,
            "mode": "update" if target["exists"] else "create",
            "baseline": target,
            "environment": _calculated_environment_contract(connection, [
                str(action.get("leftTableKey") or "").strip(),
                str(action.get("rightTableKey") or "").strip(),
            ]),
            "expectedEffect": expected_effect,
        }
    if kind == "create-index":
        table_key = str(action.get("tableKey") or "").strip()
        field = str(action.get("field") or "").strip()
        index_name = safe_index_name(table_key, field)
        exists = _grant_index_exists(connection, index_name, table_key)
        if exists:
            raise OperationValidationError("推荐索引在确认前已经存在")
        return {
            "kind": kind,
            "objectType": "index",
            "objectKey": f"{table_key}:{field}",
            "targetKey": index_name,
            "mode": "create",
            "baseline": {"exists": False, "row": {}},
            "environment": _calculated_environment_contract(connection, [table_key]),
        }
    return {}


def _current_environment_from_contract(
    connection: sqlite3.Connection,
    environment: Mapping[str, Any],
) -> dict[str, Any]:
    schemas = environment.get("schemas") if isinstance(environment.get("schemas"), list) else []
    table_keys = [
        str(item.get("tableKey") or "").strip()
        for item in schemas
        if isinstance(item, Mapping) and str(item.get("tableKey") or "").strip()
    ]
    return _calculated_environment_contract(connection, table_keys)


def _assert_asset_contract_precondition(
    connection: sqlite3.Connection,
    contract: Mapping[str, Any],
    *,
    replayed: bool,
) -> None:
    if replayed:
        return
    mode = str(contract.get("mode") or "")
    kind = str(contract.get("kind") or "")
    target_key = str(contract.get("targetKey") or contract.get("objectKey") or "").strip()
    baseline = contract.get("baseline") if isinstance(contract.get("baseline"), Mapping) else {}
    if kind == "copy-view":
        source = contract.get("source") if isinstance(contract.get("source"), Mapping) else {}
        source_key = str(source.get("视图键") or "").strip()
        current_source = _asset_row_contract(connection, TABLE_VIEW_TABLE, "视图键", source_key)
        current_target = _asset_row_contract(connection, TABLE_VIEW_TABLE, "视图键", str(contract.get("objectKey") or ""))
        if (
            not current_source.get("exists")
            or _snapshot_digest(current_source.get("row") or {}) != str(contract.get("sourceDigest") or "")
            or current_target.get("exists")
        ):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_BASELINE_CHANGED",
                "源视图或复制目标在确认后发生变化",
            )
        return
    if kind == "save-calculated-field":
        current_target = _asset_row_contract(connection, CALCULATED_FIELD_TABLE, "字段键", target_key)
    elif kind == "save-relationship":
        current_target = _asset_row_contract(connection, RELATION_TABLE, "关系键", target_key)
    elif kind == "create-index":
        environment = contract.get("environment") if isinstance(contract.get("environment"), Mapping) else {}
        schemas = environment.get("schemas") if isinstance(environment.get("schemas"), list) else []
        table_key = str((schemas[0] if schemas and isinstance(schemas[0], Mapping) else {}).get("tableKey") or "")
        current_target = {
            "exists": _grant_index_exists(connection, target_key, table_key),
            "row": {},
        }
    else:
        return
    environment = contract.get("environment") if isinstance(contract.get("environment"), Mapping) else {}
    if (
        _canonical_json(current_target) != _canonical_json(baseline)
        or (mode == "create" and current_target.get("exists"))
        or (environment and _canonical_json(_current_environment_from_contract(connection, environment)) != _canonical_json(environment))
    ):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_BASELINE_CHANGED",
            "写入目标或依赖结构在确认后发生变化",
        )


def capture_web_agent_confirmation_high_water(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    *,
    action_key: str,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any]:
    try:
        policy = validate_web_agent_action(action)
    except WebAgentActionCatalogError as error:
        raise OperationValidationError(str(error)) from error
    normalized_actor = str(actor or "").strip()
    normalized_role = str(role or "").strip().lower()
    if not normalized_actor or normalized_role not in {"owner", "editor"}:
        raise OperationValidationError("只有当前工作区的所有者或编辑者可以确认 WebAgent 操作")
    request_key = str(action.get("operationKey") or action.get("id") or "").strip()
    if policy.writes and not request_key:
        raise OperationValidationError("写入动作缺少服务端绑定的 operationKey 或 id")
    confirmed_at = datetime.now()
    confirmed_text = confirmed_at.isoformat(timespec="microseconds")
    expires_text = (
        confirmed_at + timedelta(seconds=WEB_AGENT_CONFIRMATION_TTL_SECONDS)
    ).isoformat(timespec="microseconds")
    audit_event_id = 0
    if table_exists(connection, AUDIT_EVENT_TABLE):
        row = connection.execute(
            f"""
            SELECT COALESCE(MAX("id"), 0)
            FROM {quote_identifier(AUDIT_EVENT_TABLE)}
            WHERE "用户工作区键" = ? AND "沙盒工作区键" = ?
            """,
            (user_workspace_key, workspace_key),
        ).fetchone()
        audit_event_id = int(row[0] or 0) if row else 0
    dashboard_version_id = 0
    if table_exists(connection, DASHBOARD_VERSION_TABLE):
        row = connection.execute(
            f'SELECT COALESCE(MAX("id"), 0) FROM {quote_identifier(DASHBOARD_VERSION_TABLE)}',
        ).fetchone()
        dashboard_version_id = int(row[0] or 0) if row else 0
    dashboard_baseline = (
        _latest_dashboard_version_baseline(connection, str(action.get("dashboardKey") or "").strip())
        if policy.kind in {"insert-widget", "insert-recommended-widgets"}
        else {}
    )
    if policy.kind in {"insert-widget", "insert-recommended-widgets"} and not dashboard_baseline:
        raise OperationValidationError("目标仪表盘尚无可核验版本，请先保存看板配置，再重新生成并确认操作")
    dashboard_effect_baseline = (
        _dashboard_effect_snapshot(connection, str(action.get("dashboardKey") or "").strip())
        if policy.kind in {"insert-widget", "insert-recommended-widgets"}
        else {}
    )
    if dashboard_baseline and not isinstance(dashboard_effect_baseline.get("config"), Mapping):
        raise OperationValidationError("目标仪表盘缺少可绑定的完整组件基线")
    if policy.kind == "insert-recommended-widgets":
        widgets = action.get("recommendedWidgets")
        if not isinstance(widgets, list) or not widgets or any(not isinstance(item, Mapping) for item in widgets):
            raise OperationValidationError("批量推荐动作缺少服务端确认前冻结的组件集合")
        frozen_widgets = [dict(item) for item in widgets]
        expected_recommendation_digest = _recommendation_set_digest(
            str(action.get("dashboardKey") or "").strip(),
            str(action.get("tableKey") or "").strip(),
            frozen_widgets,
        )
        if str(action.get("recommendationSetDigest") or "") != expected_recommendation_digest:
            raise OperationValidationError("批量推荐组件集合摘要与服务端冻结集合不一致")
    else:
        frozen_widgets = []
        expected_recommendation_digest = ""
    widget_specs = (
        frozen_widgets
        if policy.kind == "insert-recommended-widgets"
        else [dict(action)] if policy.kind == "insert-widget" else []
    )
    widget_precondition = (
        _widget_semantic_precondition(connection, widget_specs)
        if widget_specs else {}
    )
    widget_effects = [
        _confirmed_widget_effect(
            connection,
            spec,
            fallback_table_key=str(action.get("tableKey") or "").strip(),
            fallback_provenance=(
                action.get("domainEnhancementSource")
                if isinstance(action.get("domainEnhancementSource"), Mapping)
                else None
            ),
        )
        for spec in widget_specs
    ]
    asset_contract = _non_dashboard_asset_contract(
        connection,
        action,
        request_key=request_key,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
    ) if policy.writes and not widget_specs and policy.kind != "delete-dashboard" else {}
    return {
        "schema": ACTION_CONFIRMATION_HIGH_WATER_SCHEMA,
        "actionKey": str(action_key or ""),
        "actionRequestKey": request_key,
        "actionKind": policy.kind,
        "actionDigest": action_digest(action),
        "userWorkspaceKey": str(user_workspace_key or ""),
        "workspaceKey": str(workspace_key or ""),
        "actor": normalized_actor,
        "role": normalized_role,
        "confirmedAt": confirmed_text,
        "expiresAt": expires_text,
        "auditEventId": audit_event_id,
        "dashboardVersionId": dashboard_version_id,
        "dashboardBaseline": dashboard_baseline,
        "dashboardEffectBaseline": dashboard_effect_baseline,
        "dashboardEffectBaselineDigest": (
            _snapshot_digest(dashboard_effect_baseline) if dashboard_effect_baseline else ""
        ),
        "recommendedWidgets": frozen_widgets,
        "recommendationSetDigest": expected_recommendation_digest,
        "widgetEffects": widget_effects,
        "widgetSemanticPrecondition": widget_precondition,
        "widgetSemanticPreconditionDigest": (
            _snapshot_digest(widget_precondition) if widget_precondition else ""
        ),
        "assetContract": asset_contract,
        "assetContractDigest": _snapshot_digest(asset_contract) if asset_contract else "",
    }


def persist_web_agent_execution_grant(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    confirmation_high_water: Mapping[str, Any],
) -> dict[str, Any]:
    high_water = dict(confirmation_high_water)
    request_key = str(high_water.get("actionRequestKey") or "").strip()
    if not request_key:
        return high_water
    _ensure_web_agent_execution_grant_table(connection)
    scope = (
        str(high_water.get("userWorkspaceKey") or ""),
        str(high_water.get("workspaceKey") or ""),
        request_key,
    )
    intent = {
        "actionKey": str(high_water.get("actionKey") or ""),
        "actionKind": str(high_water.get("actionKind") or ""),
        "actionDigest": str(high_water.get("actionDigest") or ""),
        "action": deepcopy(dict(action)),
        "actor": str(high_water.get("actor") or ""),
        "role": str(high_water.get("role") or ""),
        "confirmedAt": str(high_water.get("confirmedAt") or ""),
        "expiresAt": str(high_water.get("expiresAt") or ""),
    }
    existing = connection.execute(
        f"""
        SELECT "动作键", "动作类型", "动作摘要", "动作JSON", "操作者", "角色",
               "确认时间", "过期时间", "高水位JSON"
        FROM {quote_identifier(WEB_AGENT_EXECUTION_GRANT_TABLE)}
        WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ?
        """,
        scope,
    ).fetchone()
    expected = (
        intent["actionKey"], intent["actionKind"], intent["actionDigest"],
        _canonical_json(intent["action"]), intent["actor"], intent["role"],
        intent["confirmedAt"], intent["expiresAt"], _canonical_json(high_water),
    )
    if existing:
        stored = tuple(str(existing[index] or "") for index in range(9))
        if stored != expected:
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_CONFLICT",
                "operationKey 已绑定其他 WebAgent 确认意图",
            )
        return high_water
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(WEB_AGENT_EXECUTION_GRANT_TABLE)} (
            "用户工作区键", "沙盒工作区键", "请求幂等键", "动作键", "动作类型",
            "动作摘要", "动作JSON", "操作者", "角色", "确认时间", "过期时间",
            "高水位JSON", "创建时间"
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (*scope, *expected[:8], expected[8], datetime.now().isoformat(timespec="seconds")),
    )
    return high_water


def _grant_table_module_name(connection: sqlite3.Connection, table_key: str) -> str:
    if not table_exists(connection, NAV_TABLE):
        return str(table_key or "")
    row = connection.execute(
        f'SELECT "模块名称" FROM {quote_identifier(NAV_TABLE)} WHERE "数据表键" = ? ORDER BY "排序", "id" LIMIT 1',
        (table_key,),
    ).fetchone()
    return str(row[0] or table_key) if row else str(table_key or "")


def _exact_success_audit_replay(
    connection: sqlite3.Connection,
    audit_spec: AuditEventSpec,
) -> bool:
    if not table_exists(connection, AUDIT_EVENT_TABLE):
        return False
    row = connection.execute(
        f"""
        SELECT "操作者", "角色", "来源", "对象类型", "对象键", "动作", "状态", "详情JSON"
        FROM {quote_identifier(AUDIT_EVENT_TABLE)}
        WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ?
        LIMIT 1
        """,
        (audit_spec.user_workspace_key, audit_spec.workspace_key, audit_spec.request_key),
    ).fetchone()
    if not row:
        return False
    stored = (
        str(row[0] or ""), str(row[1] or ""), str(row[2] or ""), str(row[3] or ""),
        str(row[4] or ""), str(row[5] or ""), str(row[6] or ""),
        _canonical_json(_parse_json_value(row[7], {})),
    )
    expected = (
        str(audit_spec.actor or ""), str(audit_spec.role or ""), str(audit_spec.source or ""),
        str(audit_spec.object_type or ""), str(audit_spec.object_key or ""),
        str(audit_spec.action or ""), str(audit_spec.status or ""),
        _canonical_json(dict(audit_spec.details or {})),
    )
    if stored != expected or stored[6] not in {"ok", "success"}:
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_REPLAY_CONFLICT",
            "operationKey 已有成功审计，但当前请求不是原写入意图的精确重放",
        )
    return True


def _assert_web_agent_grant_mutation_contract(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    high_water: Mapping[str, Any],
    audit_spec: AuditEventSpec,
    payload: Mapping[str, Any],
    *,
    replayed: bool = False,
) -> None:
    kind = str(action.get("kind") or "")
    expected_object_type = ""
    expected_action = ""
    expected_object_key = ""
    asset_contract = high_water.get("assetContract") if isinstance(high_water.get("assetContract"), Mapping) else {}
    if asset_contract:
        _assert_asset_contract_precondition(connection, asset_contract, replayed=replayed)
    if kind in {"insert-widget", "insert-recommended-widgets"}:
        expected_object_type, expected_action = "dashboard", "save"
        expected_object_key = str(action.get("dashboardKey") or "").strip()
        if (
            str(payload.get("dashboardKey") or "").strip() != expected_object_key
            or str(payload.get("changeSource") or "") != "ai"
        ):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "看板写入请求与已确认 WebAgent 动作不一致",
            )
        _assert_dashboard_grant_payload(
            connection,
            action,
            high_water,
            payload,
            replayed=replayed,
            actor=audit_spec.actor,
        )
    elif kind == "delete-dashboard":
        expected_object_type, expected_action = "dashboard", "delete"
        expected_object_key = str(action.get("dashboardKey") or "").strip()
        if str(payload.get("action") or "") != "delete":
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "看板删除请求与已确认 WebAgent 动作不一致",
            )
    elif kind == "copy-view":
        expected_object_type, expected_action = "table-view", "create"
        source = asset_contract.get("source") if isinstance(asset_contract.get("source"), Mapping) else {}
        expected_object_key = str(asset_contract.get("objectKey") or "").strip()
        expected_name = str(action.get("name") or "").strip() or f'{source.get("视图名称")} - AI副本'
        expected_tag = str(action.get("tagName") or "").strip() or str(source.get("标签名") or "") or "AI 生成视图"
        expected_origin = "manual" if str(action.get("createdBy") or "agent") == "manual" else "agent"
        checks = (
            str(payload.get("moduleKey") or "") == str(source.get("模块键") or ""),
            str(payload.get("tableKey") or "") == str(source.get("数据表键") or ""),
            str(payload.get("name") or "") == expected_name,
            str(payload.get("tagName") or "") == expected_tag,
            _canonical_json(payload.get("config") if isinstance(payload.get("config"), Mapping) else {})
                == _canonical_json(_parse_json_value(source.get("配置JSON"), {})),
            str(payload.get("createdBy") or "agent") == expected_origin,
            bool(payload.get("agentManaged", True)) is (action.get("agentManaged") is not False),
            _canonical_json(
                payload.get("domainEnhancementSource")
                if isinstance(payload.get("domainEnhancementSource"), Mapping) else {}
            ) == _canonical_json(
                action.get("domainEnhancementSource")
                if isinstance(action.get("domainEnhancementSource"), Mapping) else {}
            ),
        )
        if not all(checks):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "视图复制请求与已确认 WebAgent 动作不一致",
            )
    elif kind == "save-calculated-field":
        expected_object_type, expected_action = "calculated-field", "upsert"
        item = payload.get("field") if isinstance(payload.get("field"), Mapping) else payload
        table_key = str(action.get("tableKey") or "").strip()
        expected_field_key = str(asset_contract.get("targetKey") or "").strip()
        expected_object_key = str(asset_contract.get("objectKey") or "").strip()
        actual_field_key = str(item.get("fieldKey") or "").strip()
        key_matches = (
            actual_field_key == expected_field_key
            if asset_contract.get("mode") == "update"
            else actual_field_key in {"", expected_field_key}
        )
        checks = (
            str(item.get("name") or "").strip() == str(action.get("name") or "").strip(),
            str(item.get("label") or item.get("name") or "").strip()
                == (str(action.get("label") or action.get("name") or "").strip()),
            str(item.get("formulaText") or "").strip() == str(action.get("formulaText") or "").strip(),
            str(item.get("valueType") or "number").strip().lower()
                == str(action.get("valueType") or "number").strip().lower(),
            _canonical_json(item.get("format") if isinstance(item.get("format"), Mapping) else {})
                == _canonical_json(action.get("format") if isinstance(action.get("format"), Mapping) else {}),
            (item.get("enabled") is not False) is (action.get("enabled") is not False),
            str(item.get("createdBy") or "agent")
                == ("manual" if str(action.get("createdBy") or "agent") == "manual" else "agent"),
            bool(item.get("agentManaged", True)) is (action.get("agentManaged") is not False),
            key_matches,
            _canonical_json(
                item.get("domainEnhancementSource")
                if isinstance(item.get("domainEnhancementSource"), Mapping) else {}
            ) == _canonical_json(
                action.get("domainEnhancementSource")
                if isinstance(action.get("domainEnhancementSource"), Mapping) else {}
            ),
        )
        if not all(checks):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "附加字段请求与已确认 WebAgent 动作不一致",
            )
    elif kind == "save-relationship":
        expected_object_type, expected_action = "relationship", "save"
        left_table_key = str(action.get("leftTableKey") or "").strip()
        right_table_key = str(action.get("rightTableKey") or "").strip()
        expected_object_key = str(asset_contract.get("objectKey") or "").strip()
        left_columns = table_columns(connection, left_table_key)
        right_columns = table_columns(connection, right_table_key)
        expected_effect = dict(asset_contract.get("expectedEffect")) if isinstance(asset_contract.get("expectedEffect"), Mapping) else {}
        actual_effect = dict(_normalized_relationship_effect(connection, payload) or {})
        for item in (expected_effect, actual_effect):
            item.pop("validation", None)
            item.pop("talentSync", None)
        validation = payload.get("validation") if isinstance(payload.get("validation"), Mapping) else {}
        checks = (
            str(payload.get("relationKey") or "").strip() == expected_object_key,
            _canonical_json(actual_effect) == _canonical_json(expected_effect),
            validation.get("status") == "validated",
            payload.get("talentSync") in (None, {}),
            payload.get("force") is not True,
            payload.get("migrateWidgets") is not True,
            str(payload.get("validationTrigger") or "manual") == "manual",
            not str(payload.get("sourceJobKey") or "").strip(),
            str(payload.get("createdBy") or "agent") == "agent",
            _canonical_json(
                payload.get("domainEnhancementSource")
                if isinstance(payload.get("domainEnhancementSource"), Mapping) else {}
            ) == _canonical_json(
                action.get("domainEnhancementSource")
                if isinstance(action.get("domainEnhancementSource"), Mapping) else {}
            ),
        )
        if not all(checks):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "关系保存请求与已确认 WebAgent 动作不一致",
            )
    elif kind == "create-index":
        expected_object_type, expected_action = "index", "create"
        expected_object_key = str(asset_contract.get("objectKey") or "").strip()
        if (
            str(payload.get("tableKey") or "").strip() != str(action.get("tableKey") or "").strip()
            or str(payload.get("field") or "").strip() != str(action.get("field") or "").strip()
            or payload.get("dryRun") is True
        ):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "索引创建请求与已确认 WebAgent 动作不一致",
            )
    else:
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_ACTION_UNSUPPORTED",
            "当前 WebAgent 写入动作没有受控执行授权合同",
        )
    if (
        audit_spec.object_type != expected_object_type
        or audit_spec.action != expected_action
        or (expected_object_key and audit_spec.object_key != expected_object_key)
    ):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_INTENT_MISMATCH",
            "业务写入目标与已确认 WebAgent 动作不一致",
        )


def authorize_web_agent_execution_grant(
    connection: sqlite3.Connection,
    audit_spec: AuditEventSpec,
    mutation_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    request_key = str(audit_spec.request_key or "").strip()
    if not request_key.startswith("web-action-"):
        return {}
    _ensure_web_agent_execution_grant_table(connection)
    row = connection.execute(
        f"""
        SELECT "动作类型", "动作摘要", "动作JSON", "操作者", "角色", "确认时间",
               "过期时间", "高水位JSON"
        FROM {quote_identifier(WEB_AGENT_EXECUTION_GRANT_TABLE)}
        WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ?
        """,
        (audit_spec.user_workspace_key, audit_spec.workspace_key, request_key),
    ).fetchone()
    if not row:
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_REQUIRED",
            "WebAgent 写入缺少当前确认产生的执行授权",
            status=403,
        )
    action = _parse_json_value(row[2], {})
    high_water = _parse_json_value(row[7], {})
    if (
        str(row[0] or "") != str(action.get("kind") or "")
        or str(row[1] or "") != action_digest(action)
        or str(row[3] or "") != audit_spec.actor
        or str(row[4] or "") != audit_spec.role
        or high_water.get("actor") != audit_spec.actor
        or high_water.get("role") != audit_spec.role
    ):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_SUBJECT_MISMATCH",
            "WebAgent 执行授权不属于当前操作者及角色",
            status=403,
        )
    replayed = _exact_success_audit_replay(connection, audit_spec)
    _assert_web_agent_grant_mutation_contract(
        connection,
        action,
        high_water,
        audit_spec,
        mutation_payload if isinstance(mutation_payload, Mapping) else {},
        replayed=replayed,
    )
    try:
        require_active_confirmation_window({
            "confirmedAt": str(row[5] or ""),
            "expiresAt": str(row[6] or ""),
        })
    except WebAgentWorkflowError as error:
        if error.code == "WORKFLOW_CONFIRMATION_EXPIRED" and replayed:
            pass
        else:
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_EXPIRED" if error.code == "WORKFLOW_CONFIRMATION_EXPIRED" else "WEB_AGENT_GRANT_INVALID",
                str(error),
            ) from error
    return {
        "requestKey": request_key,
        "actionKind": str(action.get("kind") or ""),
        "actionDigest": str(row[1] or ""),
        "confirmedAt": str(row[5] or ""),
        "expiresAt": str(row[6] or ""),
        "replayed": replayed,
    }


def _validated_confirmation_high_water(
    value: Mapping[str, Any] | None,
    *,
    action: Mapping[str, Any],
    request_key: str,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any]:
    high_water = dict(value or {})
    if (
        high_water.get("schema") != ACTION_CONFIRMATION_HIGH_WATER_SCHEMA
        or high_water.get("actionRequestKey") != request_key
        or high_water.get("actionKind") != str(action.get("kind") or "")
        or high_water.get("actionDigest") != action_digest(action)
        or high_water.get("userWorkspaceKey") != user_workspace_key
        or high_water.get("workspaceKey") != workspace_key
        or high_water.get("actor") != actor
        or high_water.get("role") != role
    ):
        return {}
    try:
        # Result verification may happen after the execution grant expires. The
        # confirmation clock must still be well formed and not be in the future;
        # causality is proven by post-confirmation audit/version high-water IDs.
        require_active_confirmation_window(high_water, allow_expired=True)
    except WebAgentWorkflowError:
        return {}
    try:
        audit_event_id = int(high_water.get("auditEventId"))
        dashboard_version_id = int(high_water.get("dashboardVersionId"))
    except (TypeError, ValueError):
        return {}
    if audit_event_id < 0 or dashboard_version_id < 0:
        return {}
    high_water["auditEventId"] = audit_event_id
    high_water["dashboardVersionId"] = dashboard_version_id
    action_kind = str(action.get("kind") or "")
    if action_kind in {"insert-widget", "insert-recommended-widgets"}:
        baseline = high_water.get("dashboardBaseline")
        effect_baseline = high_water.get("dashboardEffectBaseline")
        widget_effects = high_water.get("widgetEffects")
        semantic_precondition = high_water.get("widgetSemanticPrecondition")
        if not isinstance(baseline, Mapping) or not isinstance(effect_baseline, Mapping):
            return {}
        try:
            baseline_id = int(baseline.get("id"))
        except (TypeError, ValueError):
            return {}
        if (
            baseline.get("dashboardKey") != str(action.get("dashboardKey") or "").strip()
            or baseline_id <= 0
            or baseline_id > dashboard_version_id
            or not re.fullmatch(r"[0-9a-f]{64}", str(baseline.get("signature") or ""))
            or high_water.get("dashboardEffectBaselineDigest") != _snapshot_digest(effect_baseline)
            or not isinstance(widget_effects, list)
            or not widget_effects
            or any(not isinstance(item, Mapping) for item in widget_effects)
            or not isinstance(semantic_precondition, Mapping)
            or high_water.get("widgetSemanticPreconditionDigest")
            != _snapshot_digest(semantic_precondition)
        ):
            return {}
    if action_kind == "insert-recommended-widgets":
        widgets = high_water.get("recommendedWidgets")
        if not isinstance(widgets, list) or not widgets or any(not isinstance(item, Mapping) for item in widgets):
            return {}
        expected_digest = _recommendation_set_digest(
            str(action.get("dashboardKey") or "").strip(),
            str(action.get("tableKey") or "").strip(),
            [dict(item) for item in widgets],
        )
        if (
            high_water.get("recommendationSetDigest") != expected_digest
            or action.get("recommendationSetDigest") != expected_digest
        ):
            return {}
    if action_kind not in {"insert-widget", "insert-recommended-widgets", "delete-dashboard"}:
        asset_contract = high_water.get("assetContract")
        if (
            not isinstance(asset_contract, Mapping)
            or not asset_contract
            or high_water.get("assetContractDigest") != _snapshot_digest(asset_contract)
            or asset_contract.get("kind") != action_kind
        ):
            return {}
    return high_water


def _action_verification(
    kind: str,
    *,
    success: bool,
    reason: str,
    evidence_mode: str,
    result: Mapping[str, Any] | None = None,
    assets: list[dict[str, Any]] | None = None,
    persisted_analysis_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    trusted_assets = [dict(item) for item in assets or []]
    receipt = {
        "schema": ACTION_VERIFICATION_SCHEMA,
        "status": "verified" if success else "failed",
        "actionKind": kind,
        "evidenceMode": evidence_mode,
        "assets": trusted_assets,
        "reason": reason,
        "verifiedAt": datetime.now().isoformat(timespec="seconds"),
    }
    trusted_result = dict(result or {}) if success else {}
    trusted_result["verificationReceipt"] = receipt
    return {
        "success": success,
        "reason": reason,
        "result": trusted_result,
        "assets": trusted_assets,
        "verificationReceipt": receipt,
        "persistedAnalysisReceipt": (
            dict(persisted_analysis_receipt)
            if isinstance(persisted_analysis_receipt, Mapping)
            else {}
        ),
    }


def _failed_action_verification(kind: str, reason: str) -> dict[str, Any]:
    return _action_verification(
        kind,
        success=False,
        reason=reason,
        evidence_mode="persisted-state",
    )


def _dashboard_action_version_delta(
    connection: sqlite3.Connection,
    *,
    dashboard_key: str,
    request_key: str,
    confirmed_after_id: int,
    actor: str,
) -> dict[str, Any]:
    if (
        not dashboard_key
        or not request_key
        or not actor
        or not table_exists(connection, DASHBOARD_VERSION_TABLE)
    ):
        return {}
    row = connection.execute(
        f"""
        SELECT "id", "版本号", "配置签名", "配置快照JSON", "来源", "操作者",
               "操作记录键", "摘要", "创建时间"
        FROM {quote_identifier(DASHBOARD_VERSION_TABLE)}
        WHERE "仪表盘键" = ? AND "操作记录键" = ? AND "来源" = 'ai'
          AND "操作者" = ?
          AND "id" > ?
          AND "摘要" <> '保存前快照'
        ORDER BY "版本号" DESC, "id" DESC
        LIMIT 1
        """,
        (dashboard_key, request_key, actor, confirmed_after_id),
    ).fetchone()
    if not row:
        return {}
    version = int(row[1])
    previous = connection.execute(
        f"""
        SELECT "id", "版本号", "配置签名", "配置快照JSON"
        FROM {quote_identifier(DASHBOARD_VERSION_TABLE)}
        WHERE "仪表盘键" = ? AND "版本号" < ?
        ORDER BY "版本号" DESC, "id" DESC
        LIMIT 1
        """,
        (dashboard_key, version),
    ).fetchone()
    return {
        "id": int(row[0]),
        "version": version,
        "signature": str(row[2] or ""),
        "after": _parse_json_value(row[3], {}),
        "source": str(row[4] or ""),
        "actor": str(row[5] or ""),
        "actionLogKey": str(row[6] or ""),
        "summary": str(row[7] or ""),
        "createdAt": str(row[8] or ""),
        "beforeId": int(previous[0]) if previous else 0,
        "beforeVersion": int(previous[1]) if previous else 0,
        "beforeSignature": str(previous[2] or "") if previous else "",
        "before": _parse_json_value(previous[3], {}) if previous else {
            "dashboardKey": dashboard_key,
            "config": {},
            "widgets": [],
        },
    }


def _snapshot_widget_map(snapshot: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    widgets = snapshot.get("widgets") if isinstance(snapshot.get("widgets"), list) else []
    mapped: dict[str, dict[str, Any]] = {}
    for item in widgets:
        if not isinstance(item, Mapping):
            continue
        widget_id = str(item.get("模块键") or "").strip()
        if widget_id:
            mapped[widget_id] = dict(item)
    return mapped


def _dashboard_sort_base(widgets: Mapping[str, Mapping[str, Any]]) -> int:
    # CLI-created cards may use a global sequence with gaps between dashboards.
    return max((int(row.get("排序") or 0) for row in widgets.values()), default=0)


def _canonical_snapshot_widget(row: Mapping[str, Any]) -> str:
    normalized = dict(row)
    normalized["配置JSON"] = _parse_json_value(normalized.get("配置JSON"), {})
    if "领域增强来源JSON" in normalized:
        normalized["领域增强来源JSON"] = parse_domain_enhancement_source(
            normalized.get("领域增强来源JSON")
        )
    return _canonical_json(normalized)


_WEB_AGENT_WIDGET_TYPES = frozenset({
    "metric", "bar", "line", "pie", "table", "pivot", "text", "slicer",
    "stacked-bar", "scatter", "heatmap", "waterfall", "treemap", "histogram",
})
_WEB_AGENT_AGGREGATIONS = frozenset({"count", "count-distinct", "sum", "avg", "max", "min"})
_WEB_AGENT_VALUE_FORMATS = frozenset({"auto", "plain", "compact", "currency", "percent"})
_WEB_AGENT_FILTER_OPERATORS = frozenset({
    "contains", "equals", "in", "between", "notEquals", "gt", "gte", "lt", "lte", "empty", "notEmpty",
})


def _normalized_widget_type(value: Any) -> str:
    widget_type = str(value or "metric")
    return widget_type if widget_type in _WEB_AGENT_WIDGET_TYPES else "metric"


def _normalized_widget_aggregation(value: Any) -> str:
    aggregation = str(value or "sum").replace("_", "-")
    return aggregation if aggregation in _WEB_AGENT_AGGREGATIONS else "sum"


def _normalized_widget_filters(value: Any, columns: list[str]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    allowed_columns = set(columns)
    filters: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        field = str(item.get("field") or "").strip()
        if not field or (allowed_columns and field not in allowed_columns):
            continue
        operator = str(item.get("operator") or "equals")
        filters.append({
            "field": field,
            "operator": operator if operator in _WEB_AGENT_FILTER_OPERATORS else "equals",
            "value": str(item.get("value") if item.get("value") is not None else ""),
            "enabled": item.get("enabled") is not False,
        })
    return filters


def _normalized_relationship_effect(
    connection: sqlite3.Connection,
    value: Any,
) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    left_table_key = str(value.get("leftTableKey") or "").strip()
    right_table_key = str(value.get("rightTableKey") or "").strip()
    left_columns = table_columns(connection, left_table_key) if left_table_key and table_exists(connection, left_table_key) else []
    right_columns = table_columns(connection, right_table_key) if right_table_key and table_exists(connection, right_table_key) else []
    mappings = normalize_relationship_mappings(
        list(value.get("fieldMappings") or []), left_columns, right_columns,
    )
    filters = normalize_relation_filters(
        list(value.get("relationFilters") or []), left_columns, right_columns,
    )
    pre_aggregation = normalize_pre_aggregation(
        value.get("preAggregation") if isinstance(value.get("preAggregation"), Mapping) else None,
        mappings,
        right_columns,
    )
    result: dict[str, Any] = {
        "name": str(value.get("name") or f"{left_table_key} -> {right_table_key}"),
        "leftTableKey": left_table_key,
        "rightTableKey": right_table_key,
        "fieldMappings": mappings,
        "relationFilters": filters,
        "preAggregation": pre_aggregation,
        "validation": (
            dict(value.get("validation"))
            if isinstance(value.get("validation"), Mapping)
            else None
        ),
        "talentSync": (
            dict(value.get("talentSync"))
            if isinstance(value.get("talentSync"), Mapping)
            else None
        ),
        "joinType": str(value.get("joinType") or "left"),
        "enabled": value.get("enabled") is not False,
    }
    relation_key = str(value.get("relationKey") or "").strip()
    if relation_key:
        result["relationKey"] = relation_key
    return result


def _widget_relationship_effect(
    connection: sqlite3.Connection, value: Any, *, default_aggregation: str | None = None,
) -> dict[str, Any] | None:
    model = _normalized_relationship_effect(connection, value)
    if model is None:
        return None
    # The join definition alone does not describe the chart being confirmed.
    # Only the action builder supplies an aggregation default. A stored card
    # missing its aggregation requires repair and cannot match a confirmed query.
    return {
        **model, "groupFields": [], "measure": None, "aggregation": default_aggregation,
        "minimumGroupCount": 0, **relationship_widget_analysis(dict(value)),
    }


def _confirmed_widget_effect(
    connection: sqlite3.Connection,
    spec: Mapping[str, Any],
    *,
    fallback_table_key: str = "",
    fallback_provenance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    widget_type = _normalized_widget_type(spec.get("widgetType") or spec.get("type"))
    raw_relationship = spec.get("relationship") if isinstance(spec.get("relationship"), Mapping) else None
    relationship = _widget_relationship_effect(
        connection, raw_relationship, default_aggregation=_normalized_widget_aggregation(spec.get("aggregation")),
    )
    table_key = str(
        (raw_relationship or {}).get("leftTableKey")
        or spec.get("tableKey")
        or fallback_table_key
        or ""
    ).strip()
    persisted_table_key = "" if widget_type == "text" else table_key
    columns = table_columns(connection, table_key) if table_key and table_exists(connection, table_key) else []
    value_format = str(spec.get("valueFormat") or "auto")
    if value_format not in _WEB_AGENT_VALUE_FORMATS:
        value_format = "auto"
    try:
        decimal_places = int(float(spec.get("decimalPlaces")))
        decimal_places = max(0, min(6, decimal_places))
    except (TypeError, ValueError):
        decimal_places = 2
    try:
        top_n = int(float(spec.get("topN")))
        top_n = max(1, min(500, top_n)) if top_n > 0 else 12
    except (TypeError, ValueError):
        top_n = 12
    try:
        bins = int(float(spec.get("histogramBins", spec.get("bins"))))
        bins = max(2, min(50, bins))
    except (TypeError, ValueError):
        bins = 12
    try:
        table_column_limit = max(1, min(50, int(float(spec.get("tableColumnLimit", 6)))))
    except (TypeError, ValueError):
        table_column_limit = 6
    sort_by = str(spec.get("sortBy") or "")
    sort_direction = str(spec.get("sortDirection") or "")
    pie_shape = str(spec.get("pieShape") or "")
    bar_orientation = str(spec.get("barOrientation") or "")
    metric_formula_text = str(spec.get("metricFormulaText") or "").strip()
    relationship_aggregation = str((raw_relationship or {}).get("aggregation") or "")
    aggregation = (
        "avg"
        if relationship and relationship_aggregation == "match-rate"
        else _normalized_widget_aggregation(spec.get("aggregation"))
    )
    table_name = _grant_table_module_name(connection, table_key) if table_key else ""
    title = str(spec.get("title") or "").strip()
    analysis_definition = (
        dict(spec.get("analysisDefinition"))
        if isinstance(spec.get("analysisDefinition"), Mapping)
        else None
    )
    analysis_definition_digest = (
        build_definition_digest(analysis_definition)
        if analysis_definition
        else str(spec.get("analysisDefinitionDigest") or "")
    )
    raw_provenance = (
        spec.get("domainEnhancementSource")
        if isinstance(spec.get("domainEnhancementSource"), Mapping)
        else fallback_provenance if isinstance(fallback_provenance, Mapping) else {}
    )
    provenance = resolve_domain_enhancement_source(
        None if raw_provenance.get("state") == "modified" else raw_provenance,
        raw_provenance if raw_provenance.get("state") == "modified" else None,
        actor="ai",
        timestamp="1970-01-01T00:00:00",
    )
    provenance.pop("appliedAt", None)
    provenance.pop("modifiedAt", None)
    config = {
        "schemaVersion": 1,
        "subtitle": str(spec.get("subtitle") or "").strip() or table_name,
        "textContent": str(spec.get("textContent") or ""),
        "dataMode": "table" if widget_type == "text" else "relationship" if relationship else str(spec.get("dataMode") or "table"),
        "viewKey": "" if widget_type == "text" else str(spec.get("viewKey") or ""),
        "relationship": None if widget_type == "text" else relationship,
        "dimension": "" if widget_type == "text" else str(spec.get("dimension") or "").strip(),
        "secondaryDimension": "" if widget_type == "text" else str(spec.get("secondaryDimension") or spec.get("seriesDimension") or "").strip(),
        "timeGrain": "" if widget_type == "text" else str(spec.get("timeGrain") or ""),
        "measure": "" if widget_type == "text" or metric_formula_text else str(spec.get("measure") or "").strip(),
        "secondaryMeasure": "" if widget_type == "text" else str(spec.get("secondaryMeasure") or spec.get("yMeasure") or "").strip(),
        "secondaryAggregation": "" if widget_type == "text" else str(spec.get("secondaryAggregation") or ""),
        "histogramBins": 12 if widget_type == "text" else bins,
        "metricKey": "" if widget_type == "text" else str(spec.get("metricKey") or ""),
        "metricName": "" if widget_type == "text" else str(spec.get("metricName") or ""),
        "metricFormulaText": "" if widget_type == "text" else metric_formula_text,
        "metricFormulaName": "" if widget_type == "text" else (
            str(spec.get("metricFormulaName") or title).strip() if metric_formula_text else ""
        ),
        "metricFormulaDraftPrompt": "" if widget_type == "text" else (
            str(spec.get("metricFormulaDraftPrompt") or title).strip() if metric_formula_text else ""
        ),
        "aggregation": "count" if widget_type == "text" else aggregation,
        "sortBy": sort_by if sort_by in {"dimension", "metric"} else "metric",
        "sortDirection": sort_direction if sort_direction in {"asc", "desc"} else "desc",
        "topN": top_n,
        "valueFormat": value_format,
        "decimalPlaces": decimal_places,
        "tableColumnLimit": table_column_limit,
        "slicerDisplay": str(spec.get("slicerDisplay") or "list"),
        "slicerMultiSelect": spec.get("slicerMultiSelect") is True,
        "slicerSearchable": spec.get("slicerSearchable") is not False,
        "filters": [] if widget_type == "text" else _normalized_widget_filters(spec.get("filters"), columns),
        "showLegend": spec.get("showLegend") is not False,
        "showAxis": spec.get("showAxis") is not False,
        "showDataLabel": spec.get("showDataLabel") is True,
        "rankingMode": "ranked" if spec.get("rankingMode") == "ranked" else "standard",
        "xAxisTitle": str(spec.get("xAxisTitle") or ""),
        "yAxisTitle": str(spec.get("yAxisTitle") or ""),
        "legendTitle": str(spec.get("legendTitle") or ""),
        "colorPalette": str(spec.get("colorPalette") or "default"),
        "barOrientation": bar_orientation if bar_orientation in {"horizontal", "vertical"} else "vertical",
        "lineSmooth": spec.get("lineSmooth") is not False,
        "areaFill": spec.get("areaFill") is True,
        "pieShape": pie_shape if pie_shape in {"pie", "donut"} else "donut",
        "crossFilter": False if widget_type == "text" else spec.get("crossFilter") is not False,
        "drillDown": False if widget_type == "text" else spec.get("drillDown") is not False,
        "globalFilterTarget": False if widget_type == "text" else spec.get("globalFilterTarget") is True,
        "analysisDefinition": analysis_definition,
        "analysisDefinitionDigest": analysis_definition_digest,
        "analysisSemanticKey": str(spec.get("analysisSemanticKey") or ""),
    }
    return {
        "title": title,
        "widgetType": widget_type,
        "tableKey": persisted_table_key,
        "enabled": True,
        "config": config,
        "domainEnhancementSource": provenance,
    }


def _persisted_widget_effect(
    connection: sqlite3.Connection,
    row: Mapping[str, Any],
) -> dict[str, Any]:
    config = _parse_json_value(row.get("配置JSON"), {})
    provenance = parse_domain_enhancement_source(row.get("领域增强来源JSON"))
    provenance.pop("appliedAt", None)
    provenance.pop("modifiedAt", None)
    return {
        "title": str(row.get("标题") or ""),
        "widgetType": str(row.get("图表类型") or ""),
        "tableKey": str(row.get("数据源键") or ""),
        "enabled": bool(row.get("启用")),
        "config": {
            "schemaVersion": int(config.get("schemaVersion") or 1),
            "subtitle": str(config.get("subtitle") or ""),
            "textContent": str(config.get("textContent") or ""),
            "dataMode": str(config.get("dataMode") or "table"),
            "viewKey": str(config.get("viewKey") or ""),
            "relationship": _widget_relationship_effect(connection, config.get("relationship")),
            "dimension": str(config.get("dimension") or ""),
            "secondaryDimension": str(config.get("secondaryDimension") or ""),
            "timeGrain": str(config.get("timeGrain") or ""),
            "measure": str(config.get("measure") or ""),
            "secondaryMeasure": str(config.get("secondaryMeasure") or ""),
            "secondaryAggregation": str(config.get("secondaryAggregation") or ""),
            "histogramBins": int(config.get("histogramBins") or 12),
            "metricKey": str(config.get("metricKey") or ""),
            "metricName": str(config.get("metricName") or ""),
            "metricFormulaText": str(config.get("metricFormulaText") or ""),
            "metricFormulaName": str(config.get("metricFormulaName") or ""),
            "metricFormulaDraftPrompt": str(config.get("metricFormulaDraftPrompt") or ""),
            "aggregation": str(config.get("aggregation") or ""),
            "sortBy": str(config.get("sortBy") or "metric"),
            "sortDirection": str(config.get("sortDirection") or "desc"),
            "topN": int(config.get("topN") or 12),
            "valueFormat": str(config.get("valueFormat") or "auto"),
            "decimalPlaces": int(config.get("decimalPlaces") if config.get("decimalPlaces") is not None else 2),
            "tableColumnLimit": int(config.get("tableColumnLimit") or 6),
            "slicerDisplay": str(config.get("slicerDisplay") or "list"),
            "slicerMultiSelect": bool(config.get("slicerMultiSelect", False)),
            "slicerSearchable": bool(config.get("slicerSearchable", True)),
            "filters": _normalized_widget_filters(config.get("filters"), []),
            "showLegend": bool(config.get("showLegend", True)),
            "showAxis": bool(config.get("showAxis", True)),
            "showDataLabel": bool(config.get("showDataLabel", False)),
            "rankingMode": str(config.get("rankingMode") or "standard"),
            "xAxisTitle": str(config.get("xAxisTitle") or ""),
            "yAxisTitle": str(config.get("yAxisTitle") or ""),
            "legendTitle": str(config.get("legendTitle") or ""),
            "colorPalette": str(config.get("colorPalette") or "default"),
            "barOrientation": str(config.get("barOrientation") or "vertical"),
            "lineSmooth": bool(config.get("lineSmooth", True)),
            "areaFill": bool(config.get("areaFill", False)),
            "pieShape": str(config.get("pieShape") or "donut"),
            "crossFilter": bool(config.get("crossFilter", True)),
            "drillDown": bool(config.get("drillDown", True)),
            "globalFilterTarget": bool(config.get("globalFilterTarget", False)),
            "analysisDefinition": (
                dict(config.get("analysisDefinition"))
                if isinstance(config.get("analysisDefinition"), Mapping)
                else None
            ),
            "analysisDefinitionDigest": str(config.get("analysisDefinitionDigest") or ""),
            "analysisSemanticKey": str(config.get("analysisSemanticKey") or ""),
        },
        "domainEnhancementSource": provenance,
    }


def _widget_semantic_key(effect: Mapping[str, Any]) -> str:
    config = effect.get("config") if isinstance(effect.get("config"), Mapping) else {}
    filters = [
        {
            "field": str(item.get("field") or "").strip(),
            "operator": str(item.get("operator") or "equals").strip(),
            "value": str(item.get("value") or "").strip(),
        }
        for item in config.get("filters") or []
        if isinstance(item, Mapping) and str(item.get("field") or "").strip()
    ]
    filters.sort(key=lambda item: f"{item['field']}|{item['operator']}|{item['value']}")
    metric_formula_text = re.sub(r"\s+", "", str(config.get("metricFormulaText") or ""))
    aggregation = str(config.get("aggregation") or "count")
    payload = {
        "type": str(effect.get("widgetType") or ""),
        "source": str(effect.get("tableKey") or ""),
        "dataMode": str(config.get("dataMode") or "table"),
        "viewKey": str(config.get("viewKey") or ""),
        "dimension": str(config.get("dimension") or ""),
        "secondaryDimension": str(config.get("secondaryDimension") or ""),
        "timeGrain": str(config.get("timeGrain") or ""),
        "measure": "" if metric_formula_text or aggregation == "count" else str(config.get("measure") or ""),
        "secondaryMeasure": str(config.get("secondaryMeasure") or ""),
        "secondaryAggregation": str(config.get("secondaryAggregation") or ""),
        "metricKey": str(config.get("metricKey") or ""),
        "metricFormulaText": metric_formula_text,
        "aggregation": aggregation,
        "histogramBins": config.get("histogramBins"),
        "topN": config.get("topN"),
        "filters": filters,
        "relationship": config.get("relationship") or {},
        "textContent": str(config.get("textContent") or "").strip()
        if str(effect.get("widgetType") or "") == "text" else "",
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def _default_dashboard_layout(widget_type: str, widget_id: str, index: int) -> dict[str, Any]:
    fallback_y = (index // 2) * 6
    if widget_type == "metric":
        return {"i": widget_id, "x": (index * 3) % 12, "y": fallback_y, "w": 3, "h": 4, "minW": 2, "minH": 4}
    if widget_type == "slicer":
        return {"i": widget_id, "x": (index * 4) % 12, "y": fallback_y, "w": 4, "h": 5, "minW": 3, "minH": 4}
    if widget_type == "table":
        return {"i": widget_id, "x": 0, "y": fallback_y + 3, "w": 8, "h": 8, "minW": 5, "minH": 6}
    if widget_type == "pivot":
        return {"i": widget_id, "x": 0, "y": fallback_y + 3, "w": 12, "h": 9, "minW": 6, "minH": 7}
    if widget_type == "text":
        return {"i": widget_id, "x": (index * 4) % 12, "y": fallback_y, "w": 4, "h": 4, "minW": 3, "minH": 3}
    return {"i": widget_id, "x": (index * 6) % 12, "y": fallback_y, "w": 6, "h": 7, "minW": 4, "minH": 5}


def _layout_items_collide(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return (
        int(left["x"]) < int(right["x"]) + int(right["w"])
        and int(left["x"]) + int(left["w"]) > int(right["x"])
        and int(left["y"]) < int(right["y"]) + int(right["h"])
        and int(left["y"]) + int(left["h"]) > int(right["y"])
    )


def _visible_dashboard_layout(widgets: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    # Disabled cards still participate in the signed baseline and ordering,
    # but only enabled cards occupy the canvas rendered by the client.
    occupied: list[dict[str, Any]] = []
    for row in widgets.values():
        if row.get("启用") != 1:
            continue
        config = _parse_json_value(row.get("配置JSON"), {})
        layout = config.get("layout") if isinstance(config.get("layout"), Mapping) else {}
        occupied.append(dict(layout) if layout else _default_dashboard_layout(
            str(row.get("图表类型") or "metric"), str(row.get("模块键") or ""), len(occupied),
        ))
    return occupied


def _append_dashboard_layout(occupied: list[dict[str, Any]], candidate: Mapping[str, Any]) -> dict[str, Any]:
    item = dict(candidate)
    item["w"] = max(1, min(12, int(item.get("w") or 1)))
    item["h"] = max(1, int(item.get("h") or 1))
    max_x = max(0, 12 - item["w"])
    preferred_x = max(0, min(max_x, int(item.get("x") or 0)))
    preferred_y = max(0, int(item.get("y") or 0))
    def fits(x: int, y: int) -> bool:
        return not any(_layout_items_collide({**item, "x": x, "y": y}, other) for other in occupied)
    if fits(preferred_x, preferred_y):
        position = {"x": preferred_x, "y": preferred_y}
    else:
        occupied_bottom = max((int(other["y"]) + int(other["h"]) for other in occupied), default=0)
        position = {}
        for y in range(occupied_bottom + 1):
            for x in range(max_x + 1):
                if fits(x, y):
                    position = {"x": x, "y": y}
                    break
            if position:
                break
        if not position:
            position = {"x": 0, "y": max(0, occupied_bottom)}
    result = {**item, **position}
    occupied.append(result)
    return result


def _assert_dashboard_grant_payload(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    high_water: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    replayed: bool = False,
    actor: str = "",
) -> None:
    proposed = payload.get("_webAgentDashboardSnapshot")
    if not isinstance(proposed, Mapping):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_INTENT_MISMATCH",
            "看板写入缺少服务端规范化的变更快照",
        )
    dashboard_key = str(action.get("dashboardKey") or "").strip()
    baseline = high_water.get("dashboardBaseline") if isinstance(high_water.get("dashboardBaseline"), Mapping) else {}
    effect_baseline = (
        high_water.get("dashboardEffectBaseline")
        if isinstance(high_water.get("dashboardEffectBaseline"), Mapping)
        else {}
    )
    latest = _latest_dashboard_version_baseline(connection, dashboard_key)
    current_version_snapshot = _dashboard_standard_snapshot(connection, dashboard_key)
    live_effect_snapshot = _dashboard_effect_snapshot(connection, dashboard_key)
    current_signature = _snapshot_digest(current_version_snapshot)
    baseline_valid = (
        bool(baseline)
        and bool(effect_baseline)
        and high_water.get("dashboardEffectBaselineDigest") == _snapshot_digest(effect_baseline)
    )
    expected_specs = (
        [dict(item) for item in high_water.get("recommendedWidgets") or [] if isinstance(item, Mapping)]
        if str(action.get("kind") or "") == "insert-recommended-widgets"
        else [dict(action)]
    )
    expected_effects = [
        dict(item) for item in high_water.get("widgetEffects") or [] if isinstance(item, Mapping)
    ]
    semantic_precondition = (
        high_water.get("widgetSemanticPrecondition")
        if isinstance(high_water.get("widgetSemanticPrecondition"), Mapping)
        else {}
    )
    if (
        len(expected_effects) != len(expected_specs)
        or high_water.get("widgetSemanticPreconditionDigest") != _snapshot_digest(semantic_precondition)
    ):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_CONFLICT",
            "看板组件授权缺少确认时冻结的完整语义合同",
        )
    if not replayed and _canonical_json(
        _widget_semantic_precondition(connection, expected_specs)
    ) != _canonical_json(semantic_precondition):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_BASELINE_CHANGED",
            "组件依赖的数据源或语义资产在确认后发生变化",
        )
    if replayed:
        version_row = connection.execute(
            f"""
            SELECT "配置签名", "配置快照JSON"
            FROM {quote_identifier(DASHBOARD_VERSION_TABLE)}
            WHERE "仪表盘键" = ? AND "操作记录键" = ? AND "来源" = 'ai'
              AND "操作者" = ? AND "id" > ? AND "摘要" <> '保存前快照'
            ORDER BY "版本号" DESC, "id" DESC
            LIMIT 1
            """,
            (
                dashboard_key,
                str(action.get("operationKey") or action.get("id") or ""),
                actor,
                int(high_water.get("dashboardVersionId") or 0),
            ),
        ).fetchone()
        proposed_version_snapshot = {
            "dashboardKey": dashboard_key,
            "config": proposed.get("config") if isinstance(proposed.get("config"), Mapping) else {},
            "widgets": [
                {key: value for key, value in item.items() if key != "领域增强来源JSON"}
                for item in proposed.get("widgets") or []
                if isinstance(item, Mapping)
            ],
        }
        if (
            not baseline_valid
            or not version_row
            or _canonical_json(_parse_json_value(version_row[1], {}))
            != _canonical_json(proposed_version_snapshot)
            or str(version_row[0] or "") != _snapshot_digest(proposed_version_snapshot)
        ):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_REPLAY_CONFLICT",
                "看板写入重放与原持久化版本或当前状态不一致",
            )
        current = effect_baseline
    else:
        current = live_effect_snapshot
    if not replayed and (
        not baseline_valid
        or latest.get("id") != baseline.get("id")
        or latest.get("signature") != baseline.get("signature")
        or current_signature != baseline.get("signature")
        or _canonical_json(current) != _canonical_json(effect_baseline)
    ):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_BASELINE_CHANGED",
            "目标仪表盘已在确认后变化，请重新生成并确认操作",
        )
    if _canonical_json(proposed.get("config")) != _canonical_json(current.get("config")):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_INTENT_MISMATCH",
            "组件写入不得同时修改仪表盘名称、筛选或画布配置",
        )
    current_widgets = _snapshot_widget_map(current)
    proposed_widgets = _snapshot_widget_map(proposed)
    if any(
        widget_id not in proposed_widgets
        or _canonical_snapshot_widget(row) != _canonical_snapshot_widget(proposed_widgets[widget_id])
        for widget_id, row in current_widgets.items()
    ):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_INTENT_MISMATCH",
            "组件写入不得删除或修改已有组件",
        )
    added_ids = [widget_id for widget_id in proposed_widgets if widget_id not in current_widgets]
    if len(added_ids) != len(expected_specs):
        raise WebAgentExecutionGrantError(
            "WEB_AGENT_GRANT_INTENT_MISMATCH",
            "新增组件数量与已确认的完整集合不一致",
        )
    occupied = _visible_dashboard_layout(current_widgets)
    sort_base = _dashboard_sort_base(current_widgets)
    for index, (widget_id, expected_effect) in enumerate(zip(added_ids, expected_effects)):
        row = proposed_widgets[widget_id]
        if _canonical_json(_persisted_widget_effect(connection, row)) != _canonical_json(expected_effect):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "新增组件效果与已确认的完整语义不一致",
            )
        expected_sort = sort_base + (index + 1) * 10
        if int(row.get("排序") or 0) != expected_sort:
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "新增组件顺序与已确认集合不一致",
            )
        expected_layout = _append_dashboard_layout(
            occupied,
            _default_dashboard_layout(str(row.get("图表类型") or "metric"), widget_id, len(occupied)),
        )
        config = _parse_json_value(row.get("配置JSON"), {})
        actual_layout = config.get("layout") if isinstance(config.get("layout"), Mapping) else {}
        if _canonical_json(actual_layout) != _canonical_json(expected_layout):
            raise WebAgentExecutionGrantError(
                "WEB_AGENT_GRANT_INTENT_MISMATCH",
                "新增组件布局与确认时基线推导结果不一致",
            )


def _server_analysis_receipt_error(
    receipt: Mapping[str, Any],
    expected_digest: str,
) -> str:
    reconciliation = (
        receipt.get("reconciliation")
        if isinstance(receipt.get("reconciliation"), Mapping)
        else {}
    )
    checks = [item for item in receipt.get("checks") or [] if isinstance(item, Mapping)]
    check_statuses = {str(item.get("name") or ""): str(item.get("status") or "") for item in checks}
    if (
        receipt.get("schema") != ANALYSIS_RECEIPT_SCHEMA
        or receipt.get("origin") != SERVER_ANALYSIS_RECEIPT_ORIGIN
        or str(receipt.get("definitionDigest") or "") != expected_digest
    ):
        return "持久化组件缺少与已确认口径一致的服务端来源分析回执"
    if (
        receipt.get("status") != "executed"
        or receipt.get("verificationLevel") != "numeric-reconciled"
        or reconciliation.get("status") != "passed"
        or check_statuses.get("numeric-reconciliation") != "passed"
        or any(status == "failed" for status in check_statuses.values())
        or str(receipt.get("error") or "").strip()
    ):
        return "服务端分析回执未通过完整数值对账"
    return ""


def _verify_dashboard_widget(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    *,
    request_key: str,
    confirmed_after_version_id: int,
    actor: str,
    dashboard_baseline: Mapping[str, Any],
    dashboard_effect_baseline: Mapping[str, Any],
    recommended_widgets: list[dict[str, Any]],
    widget_effects: list[dict[str, Any]],
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    dashboard_key = str(action.get("dashboardKey") or "").strip()
    if not table_exists(connection, DASHBOARD_WIDGET_TABLE):
        return _failed_action_verification(kind, "当前工作区缺少仪表盘组件表")
    version_delta = _dashboard_action_version_delta(
        connection,
        dashboard_key=dashboard_key,
        request_key=request_key,
        confirmed_after_id=confirmed_after_version_id,
        actor=actor,
    )
    if not version_delta:
        return _failed_action_verification(kind, "未找到本次动作键对应的 AI 看板持久化版本")
    baseline_signature = str(dashboard_baseline.get("signature") or "")
    before_signature = _snapshot_digest(version_delta["before"])
    if (
        not baseline_signature
        or version_delta.get("beforeSignature") != baseline_signature
        or before_signature != baseline_signature
    ):
        return _failed_action_verification(kind, "本次看板写入不是从用户确认时冻结的基线开始")
    latest = _latest_dashboard_version_baseline(connection, dashboard_key)
    current_state_changed = (
        int(latest.get("id") or 0) != int(version_delta.get("id") or 0)
        or str(latest.get("signature") or "") != str(version_delta.get("signature") or "")
    )
    before_config = version_delta["before"].get("config") if isinstance(version_delta["before"], Mapping) else None
    after_config = version_delta["after"].get("config") if isinstance(version_delta["after"], Mapping) else None
    if (
        not isinstance(before_config, Mapping)
        or not before_config
        or not isinstance(after_config, Mapping)
        or _canonical_json(before_config) != _canonical_json(after_config)
    ):
        return _failed_action_verification(kind, "组件插入动作同时修改了仪表盘名称、筛选或画布配置")
    before_widgets = _snapshot_widget_map(version_delta["before"])
    after_widgets = _snapshot_widget_map(version_delta["after"])
    baseline_effect_widgets = _snapshot_widget_map(dashboard_effect_baseline)
    added_widget_ids = [widget_key for widget_key in after_widgets if widget_key not in before_widgets]
    removed_widget_ids = [widget_key for widget_key in before_widgets if widget_key not in after_widgets]
    changed_existing_ids = [
        widget_key
        for widget_key in before_widgets.keys() & after_widgets.keys()
        if _canonical_snapshot_widget(before_widgets[widget_key])
        != _canonical_snapshot_widget(after_widgets[widget_key])
    ]
    if removed_widget_ids or changed_existing_ids:
        return _failed_action_verification(kind, "组件插入动作同时删除或修改了已有组件")
    if (
        set(baseline_effect_widgets) != set(before_widgets)
        or any(
            widget_id not in before_widgets
            or _canonical_snapshot_widget({
                key: value for key, value in row.items() if key != "领域增强来源JSON"
            }) != _canonical_snapshot_widget(before_widgets[widget_id])
            for widget_id, row in baseline_effect_widgets.items()
        )
    ):
        return _failed_action_verification(kind, "确认时完整组件基线或其来源证据已发生变化")
    expected_specs = recommended_widgets if kind == "insert-recommended-widgets" else [dict(action)]
    if (
        not expected_specs
        or len(added_widget_ids) != len(expected_specs)
        or len(widget_effects) != len(expected_specs)
    ):
        return _failed_action_verification(kind, "新增组件数量与确认时冻结的完整集合不一致")

    occupied = _visible_dashboard_layout(baseline_effect_widgets)
    sort_base = _dashboard_sort_base(before_widgets)
    persisted_receipts: list[dict[str, Any]] = []
    for index, (widget_id, expected_effect, expected_spec) in enumerate(
        zip(added_widget_ids, widget_effects, expected_specs)
    ):
        row = after_widgets.get(widget_id)
        if not row:
            return _failed_action_verification(kind, "本次持久化版本缺少确认动作新增的组件")
        historical_row = dict(row)
        historical_row["领域增强来源JSON"] = compact_sorted_json(expected_effect.get("domainEnhancementSource") or {})
        if _canonical_json(_persisted_widget_effect(connection, historical_row)) != _canonical_json(expected_effect):
            return _failed_action_verification(kind, "持久化组件效果与确认时冻结的完整语义不一致")
        if int(row.get("排序") or 0) != sort_base + (index + 1) * 10:
            return _failed_action_verification(kind, "持久化组件顺序与确认时冻结的集合不一致")
        expected_layout = _append_dashboard_layout(
            occupied,
            _default_dashboard_layout(
                str(row.get("图表类型") or "metric"),
                widget_id,
                len(occupied),
            ),
        )
        config = _parse_json_value(row.get("配置JSON"), {})
        actual_layout = config.get("layout") if isinstance(config.get("layout"), Mapping) else {}
        if _canonical_json(actual_layout) != _canonical_json(expected_layout):
            return _failed_action_verification(kind, "持久化组件布局与确认时基线推导结果不一致")
        definition = (
            expected_spec.get("analysisDefinition")
            if isinstance(expected_spec.get("analysisDefinition"), Mapping)
            else {}
        )
        if definition:
            expected_digest = str(
                expected_spec.get("analysisDefinitionDigest")
                or definition.get("definitionDigest")
                or build_definition_digest(definition)
            )
            persisted_receipt = (
                config.get("analysisReceipt")
                if isinstance(config.get("analysisReceipt"), Mapping)
                else {}
            )
            receipt_error = _server_analysis_receipt_error(persisted_receipt, expected_digest)
            if receipt_error:
                return _failed_action_verification(kind, receipt_error)
            persisted_receipts.append(dict(persisted_receipt))

    first_widget_id = added_widget_ids[0]
    persisted_receipt = persisted_receipts[0] if persisted_receipts else {}
    assets = [
        {"type": "dashboard-widget", "key": added_widget_id, "dashboardKey": dashboard_key}
        for added_widget_id in added_widget_ids
    ]
    assets.append({
        "type": "dashboard-version",
        "key": str(version_delta["id"]),
        "dashboardKey": dashboard_key,
        "version": version_delta["version"],
        "signature": version_delta["signature"],
        "actionLogKey": version_delta["actionLogKey"],
    })
    return _action_verification(
        kind,
        success=True,
        reason=(
            "已核验动作绑定的历史看板版本和完整新增组件集合；当前看板已有后续变更"
            if current_state_changed
            else "已核验动作绑定的看板版本和完整新增组件集合"
        ),
        evidence_mode="persisted-state+version-delta",
        result={
            "dashboardKey": dashboard_key,
            "widgetId": first_widget_id,
            "widgetIds": added_widget_ids,
            "widgetCount": len(added_widget_ids),
            "dashboardVersion": {
                "id": version_delta["id"],
                "version": version_delta["version"],
                "signature": version_delta["signature"],
                "actionLogKey": version_delta["actionLogKey"],
            },
            "currentStateChanged": current_state_changed,
        },
        assets=assets,
        persisted_analysis_receipt=persisted_receipt,
    )


def _verify_deleted_dashboard(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    *,
    deletion_audit: Mapping[str, Any],
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    dashboard_key = str(action.get("dashboardKey") or "").strip()
    if not deletion_audit:
        return _failed_action_verification(kind, "未找到确认后精确绑定的仪表盘删除审计")
    current_exists = table_exists(connection, DASHBOARD_CONFIG_TABLE) and dashboard_exists(connection, dashboard_key)
    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        current_exists = current_exists or bool(connection.execute(
            f'SELECT 1 FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键" = ? LIMIT 1',
            (dashboard_key,),
        ).fetchone())
    asset = {
        "type": "dashboard",
        "key": dashboard_key,
        "state": "historically-deleted",
        "auditEventId": int(deletion_audit.get("id") or 0),
    }
    return _action_verification(
        kind,
        success=True,
        reason=(
            "已核验确认后的精确删除审计；同键仪表盘随后已被重新创建"
            if current_exists
            else "已核验确认后的精确删除审计及当前删除状态"
        ),
        evidence_mode="post-confirmation-audit-history",
        result={
            "deletedDashboardKey": dashboard_key,
            "currentStateChanged": current_exists,
            "deleteAuditEventId": int(deletion_audit.get("id") or 0),
        },
        assets=[asset],
    )


def _verify_copied_view(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    if not table_exists(connection, TABLE_VIEW_TABLE):
        return _failed_action_verification(kind, "当前工作区缺少表格视图目录")
    required_columns = {
        "视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON", "创建来源", "Agent可管理",
    }
    if not required_columns.issubset(set(table_columns(connection, TABLE_VIEW_TABLE))):
        return _failed_action_verification(kind, "表格视图目录缺少可信归属字段")
    source_ref = str(action.get("sourceViewKey") or "").strip()
    source_rows = connection.execute(
        f"""
        SELECT "视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON"
        FROM {quote_identifier(TABLE_VIEW_TABLE)}
        WHERE "视图键" = ? OR "视图名称" = ?
        ORDER BY CASE WHEN "视图键" = ? THEN 0 ELSE 1 END
        """,
        (source_ref, source_ref, source_ref),
    ).fetchall()
    if not source_rows or (str(source_rows[0][0]) != source_ref and len(source_rows) != 1):
        return _failed_action_verification(kind, "无法唯一确定源视图")
    source = source_rows[0]
    target_name = str(action.get("name") or "").strip() or f"{source[2]} - AI副本"
    target_tag = str(action.get("tagName") or "").strip() or str(source[3] or "") or "AI 生成视图"
    expected_origin = "manual" if str(action.get("createdBy") or "agent") == "manual" else "agent"
    expected_agent_managed = action.get("agentManaged") is not False
    target_rows = connection.execute(
        f"""
        SELECT "视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON", "创建来源", "Agent可管理"
        FROM {quote_identifier(TABLE_VIEW_TABLE)}
        WHERE "模块键" = ? AND "数据表键" = ? AND "视图名称" = ? AND "视图键" <> ?
        """,
        (source[1], source[4], target_name, source[0]),
    ).fetchall()
    matches = [
        row for row in target_rows
        if str(row[3] or "") == target_tag
        and _canonical_json(_parse_json_value(row[5], {})) == _canonical_json(_parse_json_value(source[5], {}))
        and str(row[6] or "") == expected_origin
        and bool(row[7]) is expected_agent_managed
    ]
    if len(matches) != 1:
        return _failed_action_verification(kind, "未找到唯一且与源视图配置一致的持久化副本")
    view_key = str(matches[0][0])
    asset = {"type": "table-view", "key": view_key, "tableKey": str(source[4])}
    return _action_verification(
        kind,
        success=True,
        reason="已核验当前工作区中的持久化视图副本",
        evidence_mode="persisted-state",
        result={"viewKey": view_key, "tableKey": str(source[4])},
        assets=[asset],
    )


def _verify_calculated_field(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    if not table_exists(connection, CALCULATED_FIELD_TABLE):
        return _failed_action_verification(kind, "当前工作区缺少附加字段目录")
    field_key = str(action.get("fieldKey") or "").strip()
    table_key = str(action.get("tableKey") or "").strip()
    name = str(action.get("name") or "").strip()
    if field_key:
        rows = connection.execute(
            f"""
            SELECT "字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本",
                   "值类型", "格式JSON", "启用", "来源", "Agent可管理"
            FROM {quote_identifier(CALCULATED_FIELD_TABLE)} WHERE "字段键" = ?
            """,
            (field_key,),
        ).fetchall()
    else:
        rows = connection.execute(
            f"""
            SELECT "字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本",
                   "值类型", "格式JSON", "启用", "来源", "Agent可管理"
            FROM {quote_identifier(CALCULATED_FIELD_TABLE)} WHERE "数据表键" = ? AND "字段名" = ?
            """,
            (table_key, name),
        ).fetchall()
    if len(rows) != 1:
        return _failed_action_verification(kind, "未找到唯一的持久化附加字段")
    row = rows[0]
    expected_origin = "manual" if str(action.get("createdBy") or "agent") == "manual" else "agent"
    expected_agent_managed = action.get("agentManaged") is not False
    expected_format = action.get("format") if isinstance(action.get("format"), Mapping) else {}
    expected_value_type = str(action.get("valueType") or "number").strip().lower()
    if expected_value_type not in {"number", "text", "date", "boolean"}:
        expected_value_type = "number"
    checks = (
        str(row[1]) == table_key,
        str(row[2]) == name,
        str(row[3]) == (str(action.get("label") or name).strip() or name),
        str(row[4]) == "expression",
        str(row[5]).strip() == str(action.get("formulaText") or "").strip(),
        str(row[6] or "number") == expected_value_type,
        _canonical_json(_parse_json_value(row[7], {})) == _canonical_json(dict(expected_format)),
        bool(row[8]) is (action.get("enabled") is not False),
        str(row[9] or "") == expected_origin,
        bool(row[10]) is expected_agent_managed,
    )
    if not all(checks):
        return _failed_action_verification(kind, "持久化附加字段与已确认动作不一致")
    trusted_field_key = str(row[0])
    asset = {"type": "calculated-field", "key": trusted_field_key, "tableKey": table_key}
    return _action_verification(
        kind,
        success=True,
        reason="已核验当前工作区中的持久化附加字段",
        evidence_mode="persisted-state",
        result={"fieldKey": trusted_field_key, "tableKey": table_key},
        assets=[asset],
    )


def _verify_relationship(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    if not table_exists(connection, RELATION_TABLE):
        return _failed_action_verification(kind, "当前工作区缺少关系目录")
    left_table_key = str(action.get("leftTableKey") or "").strip()
    right_table_key = str(action.get("rightTableKey") or "").strip()
    mappings = normalize_relationship_mappings(
        list(action.get("fieldMappings") or []),
        table_columns(connection, left_table_key),
        table_columns(connection, right_table_key),
    )
    relation_filters = normalize_relation_filters(
        list(action.get("relationFilters") or []),
        table_columns(connection, left_table_key),
        table_columns(connection, right_table_key),
    )
    pre_aggregation = normalize_pre_aggregation(
        action.get("preAggregation") if isinstance(action.get("preAggregation"), dict) else None,
        mappings,
        table_columns(connection, right_table_key),
    )
    relation_key = str(action.get("relationKey") or "").strip()
    query = (
        f"""
        SELECT "关系键", "关系名称", "字段映射JSON", "关系作用域JSON", "连接类型", "启用"
        FROM {quote_identifier(RELATION_TABLE)}
        WHERE "关系键" = ?
        """
        if relation_key
        else f"""
        SELECT "关系键", "关系名称", "字段映射JSON", "关系作用域JSON", "连接类型", "启用"
        FROM {quote_identifier(RELATION_TABLE)}
        WHERE "左数据表键" = ? AND "右数据表键" = ?
        """
    )
    params = (relation_key,) if relation_key else (left_table_key, right_table_key)
    rows = connection.execute(query, params).fetchall()
    expected_name = str(action.get("name") or "").strip()
    expected_join = str(action.get("joinType") or "left").strip() or "left"
    expected_talent_sync = action.get("talentSync") if isinstance(action.get("talentSync"), Mapping) else None
    matches = []
    for row in rows:
        scope = _parse_json_value(row[3], {})
        validation = scope.get("validation") if isinstance(scope.get("validation"), dict) else {}
        if (
            (not expected_name or str(row[1]) == expected_name)
            and _canonical_json(_parse_json_value(row[2], [])) == _canonical_json(mappings)
            and _canonical_json(scope.get("relationFilters") or []) == _canonical_json(relation_filters)
            and _canonical_json(scope.get("preAggregation")) == _canonical_json(pre_aggregation)
            and _canonical_json(scope.get("talentSync")) == _canonical_json(expected_talent_sync)
            and validation.get("status") == "validated"
            and bool(validation.get("validatedAt"))
            and isinstance(validation.get("metrics"), dict)
            and str(row[4]) == expected_join
            and bool(row[5]) is (action.get("enabled") is not False)
        ):
            matches.append(row)
    if len(matches) != 1:
        return _failed_action_verification(kind, "未找到唯一且已通过预览验证的持久化关系")
    trusted_relation_key = str(matches[0][0])
    asset = {"type": "relationship", "key": trusted_relation_key}
    return _action_verification(
        kind,
        success=True,
        reason="已核验当前工作区中的持久化关系及预览验证证据",
        evidence_mode="persisted-state",
        result={"relationKey": trusted_relation_key},
        assets=[asset],
    )


def _resolve_index_table_key(connection: sqlite3.Connection, raw_table_key: str) -> str:
    if table_exists(connection, raw_table_key):
        return raw_table_key
    if not table_exists(connection, NAV_TABLE):
        return ""
    rows = connection.execute(
        f"""
        SELECT "数据表键" FROM {quote_identifier(NAV_TABLE)}
        WHERE "模块键" = ? OR "模块名称" = ?
        """,
        (raw_table_key, raw_table_key),
    ).fetchall()
    keys = list(dict.fromkeys(str(row[0] or "") for row in rows if str(row[0] or "")))
    return keys[0] if len(keys) == 1 else ""


def _verify_index(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    raw_table_key = str(action.get("tableKey") or "").strip()
    table_key = _resolve_index_table_key(connection, raw_table_key)
    field = str(action.get("field") or "").strip()
    if not table_key or field not in table_columns(connection, table_key):
        return _failed_action_verification(kind, "索引目标数据表或字段不存在")
    index_name = safe_index_name(table_key, field)
    if not database_index_exists(connection, index_name, table_name=table_key):
        return _failed_action_verification(kind, "当前工作区未找到已确认动作对应的持久化索引")
    asset = {"type": "database-index", "key": index_name, "tableKey": table_key, "field": field}
    return _action_verification(
        kind,
        success=True,
        reason="已核验当前工作区中的持久化索引",
        evidence_mode="persisted-state",
        result={"tableKey": table_key, "field": field, "indexName": index_name},
        assets=[asset],
    )


def _action_audit_target(
    kind: str,
    action: Mapping[str, Any],
    trusted_result: Mapping[str, Any],
) -> tuple[str, str, str]:
    if kind in {"insert-widget", "insert-recommended-widgets"}:
        return "dashboard", str(trusted_result.get("dashboardKey") or ""), "save"
    if kind == "delete-dashboard":
        return "dashboard", str(trusted_result.get("deletedDashboardKey") or ""), "delete"
    if kind == "copy-view":
        return "table-view", str(trusted_result.get("viewKey") or ""), "create"
    if kind == "save-calculated-field":
        return (
            "calculated-field",
            f"{trusted_result.get('tableKey') or ''}:{trusted_result.get('fieldKey') or ''}",
            "upsert",
        )
    if kind == "save-relationship":
        return "relationship", str(trusted_result.get("relationKey") or ""), "save"
    if kind == "create-index":
        return (
            "index",
            f"{trusted_result.get('tableKey') or action.get('tableKey') or ''}:"
            f"{trusted_result.get('field') or action.get('field') or ''}",
            "create",
        )
    return "", "", ""


def _find_scoped_action_audit(
    connection: sqlite3.Connection,
    *,
    request_key: str,
    object_type: str,
    object_key: str,
    action: str,
    confirmed_after: str,
    confirmed_after_id: int,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> dict[str, Any]:
    if (
        not request_key
        or not object_type
        or not object_key
        or not action
        or not confirmed_after
        or not user_workspace_key
        or not workspace_key
        or not actor
        or not role
        or not table_exists(connection, AUDIT_EVENT_TABLE)
    ):
        return {}
    row = connection.execute(
        f"""
        SELECT "id", "事件键", "请求幂等键", "用户工作区键", "沙盒工作区键",
               "操作者", "角色", "来源", "对象类型", "对象键", "动作", "状态", "创建时间"
        FROM {quote_identifier(AUDIT_EVENT_TABLE)}
        WHERE "用户工作区键" = ? AND "沙盒工作区键" = ?
          AND "操作者" = ? AND "角色" = ?
          AND "请求幂等键" = ?
          AND "id" > ?
          AND "对象类型" = ? AND "对象键" = ? AND "动作" = ?
          AND "状态" = 'success' AND "来源" = 'frontend'
        ORDER BY "id" DESC
        LIMIT 1
        """,
        (
            user_workspace_key,
            workspace_key,
            actor,
            role,
            request_key,
            confirmed_after_id,
            object_type,
            object_key,
            action,
        ),
    ).fetchone()
    if not row:
        return {}
    return {
        "id": int(row[0]),
        "eventKey": str(row[1]),
        "requestKey": str(row[2] or ""),
        "userWorkspaceKey": str(row[3]),
        "workspaceKey": str(row[4]),
        "actor": str(row[5]),
        "role": str(row[6]),
        "source": str(row[7]),
        "objectType": str(row[8]),
        "objectKey": str(row[9]),
        "action": str(row[10]),
        "status": str(row[11]),
        "createdAt": str(row[12]),
    }


def _find_post_confirmation_request_audit(
    connection: sqlite3.Connection,
    *,
    request_key: str,
    confirmed_after: str,
    confirmed_after_id: int,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> bool:
    if (
        not request_key
        or not confirmed_after
        or not user_workspace_key
        or not workspace_key
        or not actor
        or not role
        or not table_exists(connection, AUDIT_EVENT_TABLE)
    ):
        return False
    row = connection.execute(
        f"""
        SELECT 1
        FROM {quote_identifier(AUDIT_EVENT_TABLE)}
        WHERE "用户工作区键" = ? AND "沙盒工作区键" = ?
          AND "操作者" = ? AND "角色" = ?
          AND "请求幂等键" = ? AND "id" > ?
          AND "状态" = 'success' AND "来源" = 'frontend'
        LIMIT 1
        """,
        (
            user_workspace_key,
            workspace_key,
            actor,
            role,
            request_key,
            confirmed_after_id,
        ),
    ).fetchone()
    return row is not None


def _attach_action_audit(
    verification: Mapping[str, Any],
    audit: Mapping[str, Any],
) -> dict[str, Any]:
    result = dict(verification)
    receipt = dict(verification.get("verificationReceipt") or {})
    evidence_mode = str(receipt.get("evidenceMode") or "persisted-state")
    receipt["evidenceMode"] = f"{evidence_mode}+scoped-audit"
    receipt["audit"] = dict(audit)
    trusted_result = dict(verification.get("result") or {})
    trusted_result["verificationReceipt"] = receipt
    result["verificationReceipt"] = receipt
    result["result"] = trusted_result
    return result


def verify_web_agent_action_result(
    connection: sqlite3.Connection,
    action: Mapping[str, Any],
    execution: Mapping[str, Any],
    *,
    confirmed_after: str = "",
    confirmation_high_water: Mapping[str, Any] | None = None,
    user_workspace_key: str = "",
    workspace_key: str = "",
    actor: str = "",
    role: str = "",
) -> dict[str, Any]:
    kind = str(action.get("kind") or "")
    try:
        policy = validate_web_agent_action(action)
    except WebAgentActionCatalogError as error:
        return _failed_action_verification(kind, str(error))
    if not policy.writes:
        if not bool(execution.get("success")):
            message = str(execution.get("message") or "").strip()
            return _failed_action_verification(kind, message or "客户端报告非写入操作执行失败")
        return _action_verification(
            kind,
            success=True,
            reason="非写入动作无需持久化状态证明",
            evidence_mode="non-mutating-client-observation",
            result={"actionKind": kind},
        )
    request_key = str(action.get("operationKey") or action.get("id") or "").strip()
    if not request_key:
        return _failed_action_verification(kind, "写入动作缺少可绑定审计的 operationKey 或 id")
    high_water = _validated_confirmation_high_water(
        confirmation_high_water,
        action=action,
        request_key=request_key,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        actor=actor,
        role=role,
    )
    if not high_water:
        return _failed_action_verification(kind, "写入动作缺少与当前作用域及动作键绑定的确认后高水位")
    trusted_confirmed_after = str(high_water.get("confirmedAt") or "")
    if not _find_post_confirmation_request_audit(
        connection,
        request_key=request_key,
        confirmed_after=trusted_confirmed_after,
        confirmed_after_id=high_water["auditEventId"],
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        actor=actor,
        role=role,
    ):
        return _failed_action_verification(
            kind,
            "未找到确认高水位之后、当前双工作区作用域及请求幂等键精确匹配的成功审计事件",
        )
    preverified_audit: dict[str, Any] = {}
    try:
        if kind in {"insert-widget", "insert-recommended-widgets"}:
            verification = _verify_dashboard_widget(
                connection,
                action,
                request_key=request_key,
                confirmed_after_version_id=high_water["dashboardVersionId"],
                actor=actor,
                dashboard_baseline=(
                    high_water.get("dashboardBaseline")
                    if isinstance(high_water.get("dashboardBaseline"), Mapping)
                    else {}
                ),
                dashboard_effect_baseline=(
                    high_water.get("dashboardEffectBaseline")
                    if isinstance(high_water.get("dashboardEffectBaseline"), Mapping)
                    else {}
                ),
                recommended_widgets=[
                    dict(item)
                    for item in high_water.get("recommendedWidgets") or []
                    if isinstance(item, Mapping)
                ],
                widget_effects=[
                    dict(item)
                    for item in high_water.get("widgetEffects") or []
                    if isinstance(item, Mapping)
                ],
            )
        elif kind == "delete-dashboard":
            preverified_audit = _find_scoped_action_audit(
                connection,
                request_key=request_key,
                object_type="dashboard",
                object_key=str(action.get("dashboardKey") or "").strip(),
                action="delete",
                confirmed_after=trusted_confirmed_after,
                confirmed_after_id=high_water["auditEventId"],
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
                actor=actor,
                role=role,
            )
            verification = _verify_deleted_dashboard(
                connection,
                action,
                deletion_audit=preverified_audit,
            )
        elif kind == "copy-view":
            verification = _verify_copied_view(connection, action)
        elif kind == "save-calculated-field":
            verification = _verify_calculated_field(connection, action)
        elif kind == "save-relationship":
            verification = _verify_relationship(connection, action)
        elif kind == "create-index":
            verification = _verify_index(connection, action)
        else:
            verification = _failed_action_verification(kind, "当前写入动作尚无服务端可信核验合同")
    except Exception as error:
        return _failed_action_verification(kind, f"持久化结果核验失败：{error}")
    if not verification.get("success"):
        return verification
    trusted_result = verification.get("result") if isinstance(verification.get("result"), Mapping) else {}
    object_type, object_key, audit_action = _action_audit_target(kind, action, trusted_result)
    audit = preverified_audit or _find_scoped_action_audit(
        connection,
        request_key=request_key,
        object_type=object_type,
        object_key=object_key,
        action=audit_action,
        confirmed_after=trusted_confirmed_after,
        confirmed_after_id=high_water["auditEventId"],
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        actor=actor,
        role=role,
    )
    if not audit:
        return _failed_action_verification(
            kind,
            "未找到动作确认之后、当前双工作区作用域及请求幂等键精确匹配的成功审计事件",
        )
    return _attach_action_audit(verification, audit)


def build_web_agent_action_analysis_receipt(
    action: Mapping[str, Any],
    verification: Mapping[str, Any],
) -> dict[str, Any]:
    definition = action.get("analysisDefinition") if isinstance(action.get("analysisDefinition"), Mapping) else {}
    if not definition:
        return {}
    persisted_receipt = (
        verification.get("persistedAnalysisReceipt")
        if isinstance(verification.get("persistedAnalysisReceipt"), Mapping)
        else {}
    )
    expected_digest = str(
        action.get("analysisDefinitionDigest")
        or definition.get("definitionDigest")
        or build_definition_digest(definition)
    )
    receipt_error = _server_analysis_receipt_error(persisted_receipt, expected_digest)
    if bool(verification.get("success")) and not receipt_error:
        return dict(persisted_receipt)
    return build_analysis_receipt(
        definition,
        status="failed",
        assets=verification.get("assets") if isinstance(verification.get("assets"), list) else [],
        error=receipt_error or str(verification.get("reason") or "操作结果服务端核验失败"),
        origin="abcd.web-agent.action-verification/v1",
    )


def _previous_run_result(
    database_path: Path,
    previous_run_key: str,
    session_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    if not previous_run_key:
        return {}, {}, {}, {}
    with connection_scope(
        database_path,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
    ) as connection:
        previous_run = get_scoped_run(
            connection,
            previous_run_key,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            actor=actor,
            role=role,
        )
    if not previous_run or (session_key and str(previous_run.get("sessionKey") or "") != session_key):
        raise WebAgentRunError("RUN_NOT_FOUND", "未找到当前会话的上一阶段任务", status=404)
    result = previous_run.get("result") if isinstance(previous_run.get("result"), dict) else {}
    agent_ask = result.get("agentAsk") if isinstance(result.get("agentAsk"), dict) else {}
    workflow = (
        result.get("workflowState")
        if isinstance(result.get("workflowState"), dict)
        else result.get("workflow") if isinstance(result.get("workflow"), dict) else {}
    )
    if not agent_ask or not workflow:
        raise WebAgentRunError("RUN_RESULT_INCOMPLETE", "上一阶段结果不完整，请重新分析", status=409)
    return previous_run, result, agent_ask, workflow


def _task_context_subject(context: WebAgentTaskContext) -> tuple[str, str]:
    task_spec = getattr(context, "task_spec", None)
    scope = getattr(task_spec, "scope", None)
    return (
        str(getattr(scope, "actor", "") or "").strip(),
        str(getattr(scope, "role", "") or "").strip().lower(),
    )


def _assert_web_agent_subject_continuity(
    previous_run: Mapping[str, Any],
    *,
    actor: str,
    role: str,
    event_type: str,
) -> None:
    if event_type == "start-request":
        return
    task_spec = previous_run.get("taskSpec") if isinstance(previous_run.get("taskSpec"), Mapping) else {}
    previous_scope = task_spec.get("scope") if isinstance(task_spec.get("scope"), Mapping) else {}
    previous_actor = str(previous_scope.get("actor") or "").strip()
    previous_role = str(previous_scope.get("role") or "").strip().lower()
    if not actor or not role or previous_actor != actor or previous_role != role:
        raise WebAgentRunError(
            "RUN_SUBJECT_CHANGED",
            "WebAgent 工作流操作者或角色已变化，请由当前主体重新发起",
            status=409,
        )


def _assert_web_agent_context_continuity(
    previous_result: Mapping[str, Any],
    current_receipt: WebAgentContextReceipt,
    *,
    event_type: str,
) -> None:
    if event_type == "start-request":
        return
    previous_receipt = previous_result.get("webAgentContextReceipt")
    previous_digest = (
        str(previous_receipt.get("contextDigest") or "")
        if isinstance(previous_receipt, Mapping)
        else ""
    )
    current_digest = current_receipt["contextDigest"]
    if not previous_digest or previous_digest != current_digest:
        raise OperationContextChanged(
            "WebAgent 上下文已变化，请从当前工作区重新生成分析计划",
            retryable=True,
            requires_review=True,
            details={
                "boundary": "web-agent-workflow",
                "eventType": event_type,
                "previousContextDigest": previous_digest,
                "currentContextDigest": current_digest,
                "scope": dict(current_receipt["scope"]),
            },
        )


def execute_web_agent_workflow_step(
    context: WebAgentTaskContext,
    payload: Mapping[str, Any],
    *,
    database_path: Path | str,
    workspace_key: str,
    workspace_info: Mapping[str, Any] | None = None,
    web_agent_context_receipt: Mapping[str, Any],
    planner: AnalysisPlanner = build_analysis_plan,
) -> dict[str, Any]:
    request = payload.get("request") if isinstance(payload.get("request"), Mapping) else {}
    metadata = payload.get("_agentRun") if isinstance(payload.get("_agentRun"), Mapping) else {}
    event_type = str(request.get("eventType") or "start-request")
    prompt = str(request.get("prompt") or "")
    workflow = request.get("workflowState") if isinstance(request.get("workflowState"), dict) else {}
    if not workflow:
        raise OperationValidationError("WebAgent 任务缺少 workflowState")
    path = Path(database_path).resolve()
    session_key = str(metadata.get("sessionKey") or "")

    with activate_web_agent_context_receipt(web_agent_context_receipt) as current_receipt:
        current_scope = current_receipt["scope"]
        current_actor, current_role = _task_context_subject(context)
        previous_run, previous_result, previous_agent_ask, previous_workflow = _previous_run_result(
            path,
            str(request.get("previousRunKey") or ""),
            session_key,
            user_workspace_key=str(current_scope["userWorkspaceKey"]),
            workspace_key=str(current_scope["workspaceKey"]),
            actor=current_actor,
            role=current_role,
        )
        prior_executions = (
            dict(previous_result.get("actionExecutions"))
            if isinstance(previous_result.get("actionExecutions"), dict) else {}
        )
        _assert_web_agent_subject_continuity(
            previous_run,
            actor=current_actor,
            role=current_role,
            event_type=event_type,
        )
        _assert_web_agent_context_continuity(
            previous_result,
            current_receipt,
            event_type=event_type,
        )
        if event_type in {"update-selection", "confirm-action"}:
            if event_type == "confirm-action":
                action = request.get("action") if isinstance(request.get("action"), Mapping) else {}
                high_water = (
                    workflow.get("confirmationHighWater")
                    if isinstance(workflow.get("confirmationHighWater"), Mapping)
                    else {}
                )
                if high_water.get("actor") != current_actor or high_water.get("role") != current_role:
                    raise WebAgentRunError(
                        "RUN_SUBJECT_CHANGED",
                        "WebAgent 确认授权不属于当前操作者及角色",
                        status=409,
                    )
                with connection_scope(
                    path,
                    user_workspace_key=str(current_scope["userWorkspaceKey"]),
                    workspace_key=str(current_scope["workspaceKey"]),
                ) as connection:
                    persist_web_agent_execution_grant(connection, action, high_water)
                    connection.commit()
            context.progress(str(workflow["stage"]), 80, "正在保存工作流状态")
            response = enforce_web_agent_workflow_result(dict(previous_agent_ask), workflow)
            response["webAgentContextReceipt"] = current_receipt
            return {
                "agentAsk": response,
                "workflow": public_workflow(workflow),
                "workflowState": workflow,
                "actionExecutions": prior_executions,
                "analysisReceipt": previous_result.get("analysisReceipt") or previous_agent_ask.get("analysisReceipt") or {},
                "businessContextReceipt": previous_result.get("businessContextReceipt") or {},
                "chartRecommendationReceipt": previous_result.get("chartRecommendationReceipt") or {},
                "webAgentContextReceipt": current_receipt,
            }

        if event_type == "action-result":
            action = request.get("action") if isinstance(request.get("action"), dict) else {}
            action_key = str(request.get("actionKey") or "")
            execution = request.get("execution") if isinstance(request.get("execution"), dict) else {}
            context.progress(str(workflow["stage"]), 35, "正在核验白名单操作结果")
            with connection_scope(
                path,
                user_workspace_key=str(current_scope["userWorkspaceKey"]),
                workspace_key=str(current_scope["workspaceKey"]),
            ) as connection:
                verification = verify_web_agent_action_result(
                    connection,
                    action,
                    execution,
                    confirmed_after=str(previous_workflow.get("updatedAt") or ""),
                    confirmation_high_water=(
                        previous_workflow.get("confirmationHighWater")
                        if isinstance(previous_workflow.get("confirmationHighWater"), Mapping)
                        else None
                    ),
                    user_workspace_key=str(current_scope["userWorkspaceKey"]),
                    workspace_key=str(current_scope["workspaceKey"]),
                    actor=current_actor,
                    role=current_role,
                )
            analysis_receipt = build_web_agent_action_analysis_receipt(action, verification)
            verification_success = bool(verification.get("success")) and (
                not analysis_receipt or analysis_receipt.get("status") != "failed"
            )
            resume_planning = verification_success and bool(execution.get("resumePlanning"))
            reason = str(verification.get("reason") or ("操作结果验证通过" if verification_success else "操作结果验证失败"))
            if verification.get("success") and not verification_success:
                reason = str(analysis_receipt.get("error") or "分析口径回执校验失败")
            next_workflow = complete_verification(
                workflow,
                success=verification_success,
                resume_planning=resume_planning,
                reason=reason,
            )
            response = dict(previous_agent_ask)
            if resume_planning:
                context.progress(str(next_workflow["stage"]), 48, "前置条件已完成，正在重新生成分析计划")
                resume_prompt = build_confirmation_prompt(
                    prompt,
                    previous_agent_ask,
                    next_workflow.get("selection") if isinstance(next_workflow.get("selection"), dict) else {},
                )
                response = planner(
                    resume_prompt,
                    path,
                    workspace_key=workspace_key,
                    workspace_info=dict(workspace_info or {}),
                )
                with connection_scope(
                    path,
                    user_workspace_key=str(current_scope["userWorkspaceKey"]),
                    workspace_key=str(current_scope["workspaceKey"]),
                ) as connection:
                    response = bind_web_agent_action_ids(
                        response,
                        next_workflow,
                        connection=connection,
                    )
                context.check_canceled()
                context.progress(str(next_workflow["stage"]), 78, "正在校验续跑计划和操作边界")
                next_workflow = apply_web_agent_result(next_workflow, response)
            response = enforce_web_agent_workflow_result(response, next_workflow)
            prior_executions[action_key] = {
                "status": "completed" if verification_success else "failed",
                "actionKind": str(action.get("kind") or ""),
                "result": verification.get("result") if isinstance(verification.get("result"), dict) else {},
                "message": reason,
                "analysisReceipt": analysis_receipt,
                "verificationReceipt": verification.get("verificationReceipt") or {},
                "updatedAt": datetime.now().isoformat(timespec="seconds"),
            }
            response["actionExecutions"] = prior_executions
            response["actionVerificationReceipt"] = verification.get("verificationReceipt") or {}
            if analysis_receipt:
                response["analysisReceipt"] = analysis_receipt
            with connection_scope(
                path,
                user_workspace_key=str(current_scope["userWorkspaceKey"]),
                workspace_key=str(current_scope["workspaceKey"]),
            ) as connection:
                context_bundle = web_agent_response_business_context(connection, response)
                chart_receipt = web_agent_response_chart_receipt(connection, response)
            response["businessContextReceipt"] = context_bundle["receipt"]
            response["chartRecommendationReceipt"] = chart_receipt
            response["webAgentContextReceipt"] = current_receipt
            context.progress(str(next_workflow["stage"]), 92, "正在保存验证结果")
            return {
                "agentAsk": response,
                "workflow": public_workflow(next_workflow),
                "workflowState": next_workflow,
                "actionExecutions": prior_executions,
                "analysisReceipt": response.get("analysisReceipt") or {},
                "actionVerificationReceipt": response.get("actionVerificationReceipt") or {},
                "businessContextReceipt": context_bundle["receipt"],
                "chartRecommendationReceipt": response["chartRecommendationReceipt"],
                "webAgentContextReceipt": current_receipt,
            }

        if event_type not in {"start-request", "confirm-match"}:
            raise OperationValidationError(f"不支持的 WebAgent 任务事件：{event_type}")
        context.progress(str(workflow["stage"]), 10, "正在读取当前沙盒的语义配置")
        response = planner(
            prompt,
            path,
            workspace_key=workspace_key,
            workspace_info=dict(workspace_info or {}),
        )
        with connection_scope(
            path,
            user_workspace_key=str(current_scope["userWorkspaceKey"]),
            workspace_key=str(current_scope["workspaceKey"]),
        ) as connection:
            response = bind_web_agent_action_ids(
                response,
                workflow,
                connection=connection,
            )
        context.check_canceled()
        context.progress(str(workflow["stage"]), 78, "正在校验分析计划和操作边界")
        next_workflow = apply_web_agent_result(workflow, response)
        response = enforce_web_agent_workflow_result(response, next_workflow)
        with connection_scope(
            path,
            user_workspace_key=str(current_scope["userWorkspaceKey"]),
            workspace_key=str(current_scope["workspaceKey"]),
        ) as connection:
            context_bundle = web_agent_response_business_context(connection, response)
            chart_receipt = web_agent_response_chart_receipt(connection, response)
        response["businessContextReceipt"] = context_bundle["receipt"]
        response["chartRecommendationReceipt"] = chart_receipt
        response["webAgentContextReceipt"] = current_receipt
        context.progress(str(next_workflow["stage"]), 92, "正在保存分析结果")
        return {
            "agentAsk": response,
            "workflow": public_workflow(next_workflow),
            "workflowState": next_workflow,
            "actionExecutions": prior_executions,
            "analysisReceipt": response.get("analysisReceipt") or {},
            "businessContextReceipt": context_bundle["receipt"],
            "chartRecommendationReceipt": response["chartRecommendationReceipt"],
            "webAgentContextReceipt": current_receipt,
        }

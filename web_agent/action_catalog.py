"""WebAgent 结构化白名单动作目录。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence


class WebAgentActionCatalogError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class WebAgentActionPolicy:
    kind: str
    risk: str
    writes: bool
    destructive: bool
    requires_confirmation: bool
    execution_mode: str
    required_fields: tuple[str, ...] = ()


def _policy(
    kind: str,
    *,
    risk: str = "normal",
    writes: bool = False,
    destructive: bool = False,
    requires_confirmation: bool = False,
    execution_mode: str = "client-navigation",
    required_fields: tuple[str, ...] = (),
) -> WebAgentActionPolicy:
    return WebAgentActionPolicy(
        kind=kind,
        risk=risk,
        writes=writes,
        destructive=destructive,
        requires_confirmation=requires_confirmation,
        execution_mode=execution_mode,
        required_fields=required_fields,
    )


WEB_AGENT_ACTION_CATALOG: dict[str, WebAgentActionPolicy] = {
    "open-source": _policy("open-source", required_fields=("tableKey",)),
    "open-sources": _policy("open-sources"),
    "open-views": _policy("open-views"),
    "open-jobs": _policy("open-jobs"),
    "open-connectors": _policy("open-connectors"),
    "open-system-status": _policy("open-system-status"),
    "open-dashboard": _policy("open-dashboard", required_fields=("dashboardKey",)),
    "show-recommendations": _policy("show-recommendations", required_fields=("tableKey",)),
    "insert-widget": _policy(
        "insert-widget",
        risk="warning",
        writes=True,
        requires_confirmation=True,
        execution_mode="controlled-api",
        required_fields=("dashboardKey", "tableKey", "widgetType", "title"),
    ),
    "insert-recommended-widgets": _policy(
        "insert-recommended-widgets",
        risk="warning",
        writes=True,
        requires_confirmation=True,
        execution_mode="controlled-api",
        required_fields=("dashboardKey", "tableKey"),
    ),
    "copy-view": _policy(
        "copy-view",
        risk="warning",
        writes=True,
        requires_confirmation=True,
        execution_mode="controlled-api",
        required_fields=("sourceViewKey",),
    ),
    "save-calculated-field": _policy(
        "save-calculated-field",
        risk="warning",
        writes=True,
        requires_confirmation=True,
        execution_mode="controlled-api",
        required_fields=("tableKey", "name", "formulaText"),
    ),
    "save-relationship": _policy(
        "save-relationship",
        risk="warning",
        writes=True,
        requires_confirmation=True,
        execution_mode="controlled-api",
        required_fields=("leftTableKey", "rightTableKey", "fieldMappings"),
    ),
    "create-index": _policy(
        "create-index",
        risk="warning",
        writes=True,
        requires_confirmation=True,
        execution_mode="controlled-api",
        required_fields=("tableKey", "field"),
    ),
    "delete-dashboard": _policy(
        "delete-dashboard",
        risk="danger",
        writes=True,
        destructive=True,
        requires_confirmation=True,
        execution_mode="controlled-api",
        required_fields=("dashboardKey",),
    ),
    "open-config-code": _policy(
        "open-config-code",
        risk="danger",
        requires_confirmation=True,
        execution_mode="guarded-navigation",
        required_fields=("configPath",),
    ),
}


def action_policy(kind: str) -> WebAgentActionPolicy:
    normalized = str(kind or "").strip()
    policy = WEB_AGENT_ACTION_CATALOG.get(normalized)
    if policy is None:
        raise WebAgentActionCatalogError("ACTION_KIND_UNSUPPORTED", f"不支持的 AI 助手动作：{normalized or '未指定'}")
    return policy


def _has_required_value(action: Mapping[str, Any], field: str) -> bool:
    value = action.get(field)
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return value is not None


def validate_web_agent_action(action: Mapping[str, Any]) -> WebAgentActionPolicy:
    if not isinstance(action, Mapping):
        raise WebAgentActionCatalogError("ACTION_INVALID", "AI 助手动作必须是结构化对象")
    policy = action_policy(str(action.get("kind") or ""))
    missing = [field for field in policy.required_fields if not _has_required_value(action, field)]
    if missing:
        raise WebAgentActionCatalogError(
            "ACTION_FIELDS_MISSING",
            f"AI 助手动作 {policy.kind} 缺少参数：{', '.join(missing)}",
        )
    if policy.kind == "save-relationship":
        mappings = action.get("fieldMappings") if isinstance(action.get("fieldMappings"), list) else []
        if not mappings or any(
            not isinstance(mapping, Mapping)
            or not str(mapping.get("leftField") or "").strip()
            or not str(mapping.get("rightField") or "").strip()
            for mapping in mappings
        ):
            raise WebAgentActionCatalogError("ACTION_FIELDS_INVALID", "关系动作的字段映射不完整")
    return policy


def normalize_recommended_command(command: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(command, Mapping):
        raise WebAgentActionCatalogError("COMMAND_INVALID", "AI 助手推荐命令必须是结构化对象")
    item = dict(command)
    item["purpose"] = str(item.get("purpose") or "").strip()
    item["command"] = str(item.get("command") or "").strip()
    action = item.get("action") if isinstance(item.get("action"), Mapping) else None
    if action and action.get("kind"):
        policy = validate_web_agent_action(action)
        item["action"] = dict(action)
        item.update({
            "writes": policy.writes,
            "destructive": policy.destructive,
            "requiresConfirmation": policy.requires_confirmation,
            "risk": policy.risk,
            "executable": True,
            "executionMode": policy.execution_mode,
        })
        return item
    item.pop("action", None)
    writes = bool(item.get("writes"))
    destructive = bool(item.get("destructive"))
    item.update({
        "writes": writes,
        "destructive": destructive,
        "requiresConfirmation": bool(item.get("requiresConfirmation") or writes or destructive),
        "risk": "danger" if destructive else "warning" if writes else "normal",
        "executable": False,
        "executionMode": "manual-command",
    })
    return item


def normalize_recommended_commands(commands: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [normalize_recommended_command(command) for command in commands]


def _text_parts(parts: Sequence[Any]) -> list[str]:
    return [str(part) for part in parts]


def _option(parts: Sequence[str], name: str, default: str = "") -> str:
    for index, part in enumerate(parts):
        if part == name and index + 1 < len(parts) and not parts[index + 1].startswith("--"):
            return parts[index + 1].strip()
    return default


def _option_values(parts: Sequence[str], name: str) -> list[str]:
    values: list[str] = []
    for index, part in enumerate(parts):
        if part == name and index + 1 < len(parts) and not parts[index + 1].startswith("--"):
            value = parts[index + 1].strip()
            if value:
                values.append(value)
    return values


def _flag(parts: Sequence[str], name: str) -> bool:
    return name in parts


def _positional(parts: Sequence[str], index: int) -> str:
    if index >= len(parts):
        return ""
    value = parts[index].strip()
    return "" if value.startswith("--") else value


def _integer(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _relation_mapping(value: str) -> dict[str, str] | None:
    left_field, separator, right_field = value.partition(":")
    left_field = left_field.strip()
    right_field = (right_field if separator else left_field).strip()
    if not left_field or not right_field:
        return None
    return {"leftField": left_field, "rightField": right_field}


def _relation_filter(value: str) -> dict[str, Any] | None:
    parts = value.split(":", 3)
    if len(parts) == 4:
        side, field, operator, filter_value = parts
    elif len(parts) == 3:
        side, (field, operator, filter_value) = "right", parts
    else:
        return None
    if not field.strip():
        return None
    return {
        "side": side.strip() or "right",
        "field": field.strip(),
        "operator": operator.strip() or "equals",
        "value": filter_value,
        "enabled": True,
    }


def _pre_aggregation_measure(value: str) -> dict[str, str] | None:
    field, separator, aggregation = value.rpartition(":")
    if not separator:
        field, aggregation = value, "sum"
    if not field.strip():
        return None
    return {"field": field.strip(), "aggregation": aggregation.strip() or "sum"}


def action_from_cli_parts(raw_parts: Sequence[Any]) -> dict[str, Any] | None:
    parts = _text_parts(raw_parts)
    if not parts:
        return None
    verb = parts[0]
    if verb == "inspect-table":
        table_key = _positional(parts, 1) or _option(parts, "--table")
        return {"kind": "open-source", "tableKey": table_key} if table_key else None
    if verb == "list-views":
        return {"kind": "open-views", "tableKey": _option(parts, "--table")}
    if verb == "list-import-jobs":
        return {"kind": "open-jobs", "tableKey": _option(parts, "--table")}
    if verb in {"list-tables", "list-semantics", "list-metrics", "list-calculated-fields"}:
        return {"kind": "open-sources"}
    if verb in {"list-relationships", "recommend-relationships", "preview-relationship"}:
        return {"kind": "open-connectors"}
    if verb in {"validate-config", "status"}:
        return {"kind": "open-system-status"}
    if verb == "list-dashboards":
        dashboard_key = _option(parts, "--dashboard")
        return {"kind": "open-dashboard", "dashboardKey": dashboard_key} if dashboard_key else None
    if verb == "recommend-widgets":
        table_key = _option(parts, "--table")
        return {"kind": "show-recommendations", "tableKey": table_key} if table_key else None
    if verb == "add-recommended-widgets":
        dashboard_key = _option(parts, "--dashboard")
        table_key = _option(parts, "--table")
        if not dashboard_key or not table_key:
            return None
        limit = _integer(_option(parts, "--limit"), 4)
        if _flag(parts, "--yes"):
            return {
                "kind": "insert-recommended-widgets",
                "dashboardKey": dashboard_key,
                "tableKey": table_key,
                "limit": limit,
            }
        return {
            "kind": "show-recommendations",
            "dashboardKey": dashboard_key,
            "tableKey": table_key,
            "limit": limit,
        }
    if verb == "copy-view":
        source_view_key = _positional(parts, 1)
        if not source_view_key:
            return None
        origin = _option(parts, "--origin", "agent")
        return {
            "kind": "copy-view",
            "sourceViewKey": source_view_key,
            "name": _option(parts, "--name"),
            "tagName": _option(parts, "--tag"),
            "createdBy": origin,
            "agentManaged": _flag(parts, "--agent-managed") or origin == "agent",
        }
    if verb == "add-calculated-field":
        table_key = _option(parts, "--table")
        name = _option(parts, "--name")
        formula_text = _option(parts, "--formula")
        if not table_key or not name or not formula_text:
            return None
        value_format = _option(parts, "--value-format", "auto")
        return {
            "kind": "save-calculated-field",
            "fieldKey": _option(parts, "--id"),
            "tableKey": table_key,
            "name": name,
            "label": _option(parts, "--label", name),
            "formulaText": formula_text,
            "valueType": _option(parts, "--value-type", "number"),
            "format": {} if value_format == "auto" else {"type": value_format},
            "createdBy": _option(parts, "--origin", "agent"),
            "agentManaged": _flag(parts, "--agent-managed"),
            "enabled": not _flag(parts, "--disabled"),
        }
    if verb == "add-relationship":
        left_table_key = _option(parts, "--left-table")
        right_table_key = _option(parts, "--right-table")
        mappings = [
            mapping for mapping in (_relation_mapping(value) for value in _option_values(parts, "--map"))
            if mapping
        ]
        if not left_table_key or not right_table_key or not mappings:
            return None
        relation_filters = [
            rule for rule in (_relation_filter(value) for value in _option_values(parts, "--relation-filter"))
            if rule
        ]
        measures = [
            measure
            for measure in (_pre_aggregation_measure(value) for value in _option_values(parts, "--pre-aggregate"))
            if measure
        ]
        action: dict[str, Any] = {
            "kind": "save-relationship",
            "relationKey": _option(parts, "--id"),
            "name": _option(parts, "--name"),
            "leftTableKey": left_table_key,
            "rightTableKey": right_table_key,
            "fieldMappings": mappings,
            "relationFilters": relation_filters,
            "joinType": _option(parts, "--join-type", "left"),
            "enabled": not _flag(parts, "--disabled"),
        }
        if measures:
            action["preAggregation"] = {"side": "right", "measures": measures, "enabled": True}
        return action
    if verb == "create-index":
        table_key = _positional(parts, 1)
        field = _positional(parts, 2)
        return {"kind": "create-index", "tableKey": table_key, "field": field} if table_key and field else None
    if verb == "remove-dashboard":
        dashboard_key = _positional(parts, 1)
        return {"kind": "delete-dashboard", "dashboardKey": dashboard_key} if dashboard_key else None
    if verb == "apply-config":
        config_path = _positional(parts, 1)
        return {"kind": "open-config-code", "configPath": config_path} if config_path else None
    return None

from __future__ import annotations

import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

from sqlite_helpers import quote_identifier, table_columns, table_data_columns
from bi_metadata import (
    list_metrics,
    list_semantics,
    load_llm_status,
    load_navigation,
    recommend_indexes,
)
from calculated_fields import (
    analysis_field_names,
    list_calculated_fields,
    numeric_field_expression,
)
from field_profiles import RequestValueProfiles, match_value_filter_candidates
from analysis_efficiency import PlanningMeter, plain_field_request
from semantic_vocabulary import planning_vocabulary_snapshot
from relationship_tools import load_relationships
from web_agent.context import (
    build_web_agent_prompt_context,
    current_web_agent_domain_pack,
    web_agent_domain_provenance,
    web_agent_has_capability,
)
from domain_recipe_compiler import (
    compile_calculated_field_metric,
    compile_relationship_binding,
    match_analysis_recipe,
)
from semantic_units import extract_normalized_threshold, infer_field_unit, normalize_ratio_threshold
from semantic_query_planner import build_semantic_query_plan
from business_knowledge import build_business_context
from chart_capabilities import load_chart_capabilities, validate_chart_request
from analysis_definition import (
    analysis_definition_confirmed,
    attach_analysis_context_to_commands,
    build_analysis_receipt,
    compile_analysis_definition,
)
from workspace_registry import DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import WorkspaceDatabaseConnection, connect_workspace_database
from llm_client import parse_json_content
from llm_service import chat_llm
from web_agent.action_catalog import (
    action_from_cli_parts,
    normalize_recommended_command,
    normalize_recommended_commands,
)
from analysis_matching import (
    add_business_scope_evidence,
    coherent_prompt_field_table,
    confidence_number,
    confirmed_business_scope_from_prompt,
    constrain_dashboard_context_to_explicit_terms,
    dashboard_reference_context,
    derive_business_scope_alternatives,
    explicit_dashboard_reference_terms,
    extract_dashboard_copy_name,
    extract_file_reference,
    extract_import_search_keyword,
    extract_rename_name,
    match_field_candidates,
    normalize_business_scope_candidates,
    normalize_match_text,
    normalize_semantic_metric_requests,
    prompt_explicitly_mentions_measure,
    prompt_prefers_dimension_distribution,
    refine_business_scope_candidates,
    requested_chart_widget_type,
    semantic_categorical_patterns,
    semantic_field_candidate_pool,
    table_field_candidate_label,
    table_field_context,
    table_reference_context,
    table_reference_item_by_key,
    text_has_any,
)
from dashboard_widget_catalog import find_semantic_duplicate_widgets
from domain_analysis_actions import compile_relationship_recipe_action_specs

CHART_CAPABILITY_REGISTRY = load_chart_capabilities()
SEMANTIC_DATA_ACTION_KINDS = frozenset({"insert-widget", "save-calculated-field"})
SEMANTIC_DATA_COMMAND_MARKERS = (" add-widget ", " add-recommended-widgets ")


class AnalysisPlannerError(ValueError):
    pass


def analysis_storage_descriptor(
    db_path: Path,
    *,
    workspace_key: str = "",
    workspace_info: dict[str, Any] | None = None,
) -> WorkspaceStorageDescriptor:
    path = Path(db_path).resolve()
    if not path.is_file():
        raise AnalysisPlannerError(f"未找到数据库：{path}")
    info = workspace_info if isinstance(workspace_info, dict) else {}
    engine = str(info.get("storageEngine") or "").strip().lower()
    info_workspace_key = str(info.get("key") or "").strip()
    info_user_workspace_key = str(info.get("userWorkspaceKey") or "").strip()
    expected_workspace_key = str(workspace_key or "").strip()
    if engine != "duckdb":
        raise AnalysisPlannerError("分析任务只接受注册为 DuckDB 的受信任工作区存储描述")
    if not info_workspace_key or not info_user_workspace_key:
        raise AnalysisPlannerError("分析任务的注册工作区描述缺少 userWorkspaceKey 或 workspaceKey")
    if expected_workspace_key and info_workspace_key != expected_workspace_key:
        raise AnalysisPlannerError("分析任务的数据库描述与 workspaceKey 不一致")
    if path.suffix.lower() != ".duckdb":
        raise AnalysisPlannerError("分析任务的 DuckDB 注册描述与数据库文件不一致")
    return WorkspaceStorageDescriptor(
        engine="duckdb",
        database_path=path,
        user_workspace_key=info_user_workspace_key,
        workspace_key=info_workspace_key,
    )


def open_connection(
    db_path: Path,
    *,
    workspace_key: str = "",
    workspace_info: dict[str, Any] | None = None,
) -> WorkspaceDatabaseConnection:
    descriptor = analysis_storage_descriptor(
        db_path,
        workspace_key=workspace_key,
        workspace_info=workspace_info,
    )
    return connect_workspace_database(
        descriptor,
        read_only=True,
        purpose="query",
        project_root=Path(__file__).resolve().parent,
    )


def has_column(connection: sqlite3.Connection, table_name: str, column_name: str) -> bool:
    return column_name in table_columns(connection, table_name)


def powershell_quote(value: Any) -> str:
    text = str(value)
    if re.fullmatch(r"[0-9A-Za-z_./:\\-]+", text):
        return text
    return "'" + text.replace("'", "''") + "'"


def cli_command(*parts: Any) -> str:
    return " ".join(["python", "bi_cli.py", "--json", *[powershell_quote(part) for part in parts]])


def append_suggested_command(
    commands: list[dict[str, Any]],
    purpose: str,
    parts: list[Any],
    writes: bool = False,
    destructive: bool = False,
    action: dict[str, Any] | None = None,
) -> None:
    structured_action = action or action_from_cli_parts(parts)
    item = {
        "purpose": purpose,
        "command": cli_command(*parts),
        "writes": writes,
        "destructive": destructive,
        "requiresConfirmation": bool(writes or destructive),
    }
    if structured_action:
        item["action"] = structured_action
    commands.append(normalize_recommended_command(item))


def append_external_command(
    commands: list[dict[str, Any]],
    purpose: str,
    command: str,
    writes: bool = False,
    destructive: bool = False,
) -> None:
    commands.append(normalize_recommended_command({
        "purpose": purpose,
        "command": command,
        "writes": writes,
        "destructive": destructive,
        "requiresConfirmation": bool(writes or destructive),
    }))


def agent_widget_action_config(action: dict[str, Any]) -> dict[str, Any]:
    return {
        "dataMode": str(action.get("dataMode", "table") or "table"),
        "viewKey": str(action.get("viewKey", "") or ""),
        "dimension": str(action.get("dimension", "") or ""),
        "timeGrain": str(action.get("timeGrain", "") or ""),
        "measure": str(action.get("measure", "") or ""),
        "metricKey": str(action.get("metricKey", "") or ""),
        "metricFormulaText": str(action.get("metricFormulaText", "") or ""),
        "aggregation": str(action.get("aggregation", "count") or "count"),
        "filters": action.get("filters") if isinstance(action.get("filters"), list) else [],
        "relationship": action.get("relationship") if isinstance(action.get("relationship"), dict) else {},
        "textContent": str(action.get("textContent", "") or ""),
    }


def replace_duplicate_agent_widget_actions(
    connection: sqlite3.Connection,
    commands: list[dict[str, Any]],
    notes: list[str],
) -> None:
    replacements: list[dict[str, Any]] = []
    for command in commands:
        action = command.get("action") if isinstance(command.get("action"), dict) else {}
        if action.get("kind") != "insert-widget":
            replacements.append(command)
            continue
        dashboard_key = str(action.get("dashboardKey", "") or "").strip()
        widget_type = str(action.get("widgetType", "") or "").strip()
        table_key = str(action.get("tableKey", "") or "").strip()
        if not dashboard_key or not widget_type:
            replacements.append(command)
            continue
        duplicates = find_semantic_duplicate_widgets(
            connection,
            dashboard_key,
            widget_type,
            table_key,
            agent_widget_action_config(action),
        )
        if not duplicates:
            replacements.append(command)
            continue
        duplicate = duplicates[0]
        duplicate_count = len(duplicates)
        title = str(duplicate.get("title", "") or action.get("title", "") or "已有组件")
        replacements.append(
            {
                "purpose": f"定位已有组件：{title}",
                "command": cli_command("list-dashboards", "--dashboard", dashboard_key),
                "writes": False,
                "destructive": False,
                "requiresConfirmation": False,
                "action": {
                    "kind": "open-dashboard",
                    "dashboardKey": dashboard_key,
                    "widgetId": duplicate.get("widgetId", ""),
                    "duplicateCount": duplicate_count,
                    "existingWidgetTitle": title,
                    "duplicateAction": {
                        **action,
                        "allowDuplicates": True,
                    },
                },
            }
        )
        notes.append(
            f"目标仪表盘已有 {duplicate_count} 个相同口径组件“{title}”；本次不重复创建，改为定位已有组件。"
        )
    commands[:] = replacements


def extract_metric_widget_title(text: str, field: str, metric_name: str) -> str:
    for pattern in [
        r"(?:显示|展示|统计|查看)\s*([^，。,.;；\s]+)",
        r"(?:标题|命名为|名称为|叫做|叫)\s*([^，。,.;；\s]+)",
    ]:
        match = re.search(pattern, text)
        if match:
            candidate = match.group(1).strip()
            if candidate and candidate not in {"一个", "新的", "指标卡", "卡片"}:
                return candidate
    if field and f"总{field}" in text:
        return f"总{field}"
    if metric_name:
        return metric_name.removesuffix("合计") if metric_name.endswith("合计") else metric_name
    return field or "指标卡"


def prompt_requests_record_count(text: str) -> bool:
    return text_has_any(text, ["记录条数", "记录数量", "记录数", "条目数", "条数", "计数", "count"])


def record_count_metric_title(text: str) -> str:
    title = extract_metric_widget_title(text, "", "")
    if title == "指标卡":
        return "记录数"
    if title.endswith(("记录数", "条数", "计数")):
        return title
    if title.endswith("记录"):
        return f"{title}数"
    return f"{title}记录数"


def match_metric_widget_target(
    connection: sqlite3.Connection,
    table_key: str,
    field_context: dict[str, Any],
    prompt: str,
) -> dict[str, Any]:
    if not table_key:
        return {}
    if prompt_requests_record_count(prompt):
        return {
            "field": "",
            "aggregation": "count",
            "title": record_count_metric_title(prompt),
            "valueFormat": "plain",
            "metricName": "",
            "filters": field_context.get("filters", []),
        }
    normalized_prompt = normalize_match_text(prompt)
    metrics = list_metrics(connection, table_key, enabled_only=True)
    candidates: list[tuple[int, dict[str, Any]]] = []
    for metric in metrics:
        field = str(metric.get("field") or "")
        name = str(metric.get("name") or "")
        aggregation = str(metric.get("aggregation") or "")
        if not field or aggregation == "formula":
            continue
        score = 0
        normalized_field = normalize_match_text(field)
        normalized_name = normalize_match_text(name)
        if normalized_name and normalized_name in normalized_prompt:
            score += 120
        if normalized_field and normalized_field in normalized_prompt:
            score += 100
        if normalized_field and f"总{normalized_field}" in normalized_prompt:
            score += 30
        if name.endswith("合计") and normalize_match_text(name.removesuffix("合计")) in normalized_prompt:
            score += 20
        if score:
            candidates.append((score, metric))
    if candidates:
        metric = sorted(candidates, key=lambda item: (-item[0], str(item[1].get("name") or "")))[0][1]
        field = str(metric.get("field") or "")
        format_type = str((metric.get("format") or {}).get("type") or "")
        return {
            "field": field,
            "aggregation": str(metric.get("aggregation") or "sum"),
            "title": extract_metric_widget_title(prompt, field, str(metric.get("name") or "")),
            "valueFormat": "currency" if format_type == "currency" else "auto",
            "metricName": str(metric.get("name") or ""),
            "filters": field_context.get("filters", []),
        }
    measure = str(field_context.get("measure") or "")
    if measure:
        return {
            "field": measure,
            "aggregation": "sum",
            "title": extract_metric_widget_title(prompt, measure, ""),
            "valueFormat": "auto",
            "metricName": "",
            "filters": field_context.get("filters", []),
        }
    return {}


def formula_field_ref(field: str) -> str:
    return f"[{field}]"


def active_recipe_pack() -> dict[str, Any] | None:
    return current_web_agent_domain_pack()


def domain_recipe_source(
    pack: dict[str, Any],
    resource_type: str,
    recipe_key: str,
    capability: str = "",
) -> dict[str, str]:
    active_source = web_agent_domain_provenance(resource_type, recipe_key, capability)
    if active_source:
        return active_source
    resource_digests = pack.get("resourceDigests") if isinstance(pack.get("resourceDigests"), dict) else {}
    source = {
        "packKey": str(pack.get("packKey") or ""),
        "packName": str(pack.get("name") or ""),
        "packVersion": str(pack.get("version") or ""),
        "resourceType": resource_type,
        "resourceDigest": str(resource_digests.get(resource_type) or pack.get("resourceDigest") or ""),
        "recipeKey": recipe_key,
    }
    if capability:
        source["capability"] = capability
    return source


def is_calculated_field_create_request(prompt: str) -> bool:
    return (
        text_has_any(prompt, ["创建", "新增", "添加", "增加", "生成", "建立", "定义", "做一个"])
        and (
            text_has_any(prompt, ["附加字段", "行级字段", "计算字段", "新字段", "字段名", "字段名称"])
            or ("字段" in prompt and "口径" in prompt)
        )
        and not text_has_any(prompt, ["指标卡", "图表", "看板组件"])
    )


def extract_calculated_field_name(prompt: str, fallback: str) -> str:
    for pattern in [
        r"(?:字段名为|字段名称为|命名为|名为|叫做)\s*[“\"']([^”\"']{1,40})[”\"']",
        r"(?:字段名为|字段名称为|命名为|名为|叫做)\s*([^，。,；;\s]{1,40})",
    ]:
        match = re.search(pattern, prompt)
        if match:
            return match.group(1).strip()
    return fallback


def build_refund_ratio_calculated_field_target(columns: list[str], prompt: str) -> dict[str, Any]:
    if not is_calculated_field_create_request(prompt):
        return {}
    pack = active_recipe_pack()
    if not pack:
        return {}
    metrics_resource = pack.get("metrics") if isinstance(pack.get("metrics"), dict) else {}
    entities_resource = pack.get("entities") if isinstance(pack.get("entities"), dict) else {}
    for metric in metrics_resource.get("metrics", []):
        if not isinstance(metric, dict) or metric.get("recipeKind") != "safe-ratio":
            continue
        compiled = compile_calculated_field_metric(columns, prompt, metric, entities_resource)
        if not compiled:
            continue
        name = extract_calculated_field_name(prompt, str(compiled.get("name") or "退款比例"))
        bindings = compiled.get("bindings") if isinstance(compiled.get("bindings"), dict) else {}
        return {
            **compiled,
            "name": name,
            "label": name,
            "numerator": str(bindings.get("numeratorRole") or ""),
            "denominator": str(bindings.get("denominatorRole") or ""),
            "domainEnhancementSource": domain_recipe_source(
                pack,
                "metrics",
                str(metric.get("metricKey") or ""),
                str(metric.get("capability") or ""),
            ),
        }
    return {}


def formula_metric_name_from_field(field: str) -> str:
    clean = re.sub(r"[（(]\s*元\s*[）)]", "", str(field or "")).strip()
    return f"{clean or field}合计"


def extract_ratio_formula_condition(columns: list[str], prompt: str) -> dict[str, Any]:
    text = (
        str(prompt or "")
        .replace("小于等于", "<=")
        .replace("大于等于", ">=")
        .replace("不小于", ">=")
        .replace("不大于", "<=")
        .replace("不低于", ">=")
        .replace("不高于", "<=")
        .replace("小于", "<")
        .replace("大于", ">")
        .replace("低于", "<")
        .replace("高于", ">")
        .replace("等于", "=")
        .replace("／", "/")
        .replace("＝", "=")
        .replace("＞", ">")
        .replace("＜", "<")
    )
    phrase_threshold = extract_normalized_threshold(text)
    if phrase_threshold and "百分之" in text:
        text = re.sub(
            r"百分之\s*[零一二两三四五六七八九十\d.]+",
            phrase_threshold["displayValue"],
            text,
            count=1,
        )
    operators = r"(>=|<=|==|=|>|<)"
    for field in sorted(
        columns,
        key=lambda candidate: (infer_field_unit(candidate) != "ratio", -len(candidate)),
    ):
        if "/" in text:
            break
        if not field or field not in text:
            continue
        match = next(
            (
                candidate
                for candidate in re.finditer(
                    re.escape(field) + r"\s*" + operators + r"\s*(-?\d+(?:\.\d+)?)\s*(%)?",
                    text,
                )
                if not text[:candidate.start()].rstrip().endswith("/")
            ),
            None,
        )
        if not match:
            continue
        raw_operator = match.group(1)
        operator = "=" if raw_operator in {"=", "=="} else raw_operator
        raw_value = match.group(2)
        is_percent = bool(match.group(3))
        field_unit = infer_field_unit(field)
        normalization_error = ""
        normalized = None
        if is_percent or field_unit == "ratio":
            try:
                normalized = normalize_ratio_threshold(raw_value, explicit_percent=is_percent)
            except ValueError as error:
                normalization_error = str(error)
        numeric_value = normalized["internalValue"] if normalized else float(raw_value)
        value = f"{numeric_value:.12g}"
        sum_field = next(
            (
                candidate
                for candidate in sorted(columns, key=len, reverse=True)
                if (
                    candidate != field
                    and "金额" in candidate
                    and (
                        candidate in text
                        or re.sub(r"[（(]\s*元\s*[）)]", "", candidate) in text
                    )
                )
            ),
            "",
        )
        positive_amount_field = sum_field or next(
            (
                candidate
                for candidate in columns
                if candidate == "退商品金额（元）" or ("退商品金额" in candidate and "金额" in candidate)
            ),
            "",
        )
        result = {
            "conditionField": field,
            "sumField": sum_field,
            "positiveAmountField": positive_amount_field,
            "operator": operator,
            "value": value,
            "label": f"{field}{operator}{raw_value}{'%' if is_percent else ''}",
            "inputValue": f"{raw_value}{'%' if is_percent else ''}",
            "normalizedValue": normalized["internalValue"] if normalized else numeric_value,
            "displayValue": normalized["displayValue"] if normalized else raw_value,
            "unit": "ratio" if field_unit == "ratio" else field_unit,
        }
        if normalization_error:
            result["normalizationError"] = normalization_error
        else:
            result["condition"] = f"{formula_field_ref(field)}{operator}{value}"
        return result
    for left_field in sorted(columns, key=len, reverse=True):
        if not left_field or left_field not in text:
            continue
        for right_field in sorted(columns, key=len, reverse=True):
            if not right_field or right_field == left_field or right_field not in text:
                continue
            pattern = (
                re.escape(left_field)
                + r"\s*/\s*"
                + re.escape(right_field)
                + r"\s*"
                + operators
                + r"\s*(-?\d+(?:\.\d+)?)(\s*%)?"
            )
            match = re.search(pattern, text)
            if not match:
                continue
            raw_operator = match.group(1)
            operator = "=" if raw_operator in {"=", "=="} else raw_operator
            raw_value = match.group(2)
            is_percent = bool(match.group(3))
            normalized = normalize_ratio_threshold(raw_value, explicit_percent=is_percent) if is_percent else None
            numeric_value = normalized["internalValue"] if normalized else float(raw_value)
            value = f"{numeric_value:.12g}" if is_percent else raw_value
            left_ref = formula_field_ref(left_field)
            right_ref = formula_field_ref(right_field)
            ratio_expression = (
                f"SAFE_DIVIDE({left_ref},{right_ref})"
                if is_percent
                else f"ROUND(SAFE_DIVIDE({left_ref},{right_ref}),1)"
            )
            positive_amount_field = next(
                (
                    field
                    for field in [left_field, right_field]
                    if field == "退商品金额（元）" or ("退商品金额" in field and "金额" in field)
                ),
                "",
            )
            condition = f"{ratio_expression}{operator}{value}"
            return {
                "leftField": left_field,
                "rightField": right_field,
                "positiveAmountField": positive_amount_field,
                "operator": operator,
                "value": value,
                "condition": condition,
                "label": f"{left_field}/{right_field}{operator}{raw_value}{'%' if is_percent else ''}",
                "inputValue": f"{raw_value}{'%' if is_percent else ''}",
                "normalizedValue": numeric_value,
                "displayValue": normalized["displayValue"] if normalized else raw_value,
                "unit": "ratio",
                "thresholdKind": "percent" if is_percent else "multiplier",
            }
    return {}


def build_conditional_metric_widget_targets(field_context: dict[str, Any], prompt: str) -> list[dict[str, Any]]:
    columns = [str(column) for column in field_context.get("columns", []) if column]
    condition = extract_ratio_formula_condition(columns, prompt)
    if not condition or condition.get("normalizationError"):
        return []
    prompt_text = str(prompt or "")
    targets: list[dict[str, Any]] = []
    wants_count = text_has_any(prompt_text, ["记录条数", "记录数", "条数", "数量", "计数", "count"])
    wants_sum = text_has_any(prompt_text, ["求和", "合计", "总和", "汇总", "sum"])
    positive_amount_field = str(condition.get("positiveAmountField") or condition.get("sumField") or condition.get("rightField") or "")
    requires_positive_refund = bool(positive_amount_field and "退" in positive_amount_field and "金额" in positive_amount_field)
    positive_refund_condition = f"{formula_field_ref(positive_amount_field)}>0" if requires_positive_refund else ""
    if wants_count or not wants_sum:
        condition_field = str(condition.get("conditionField") or "")
        count_title = f"{condition_field}低于20%记录数" if condition_field and condition.get("label", "").endswith("<20%") else "符合条件记录数"
        targets.append(
            {
                "title": count_title,
                "metricFormulaName": count_title,
                "metricFormulaText": (
                    f"SUM(IF({positive_refund_condition},IF({condition['condition']},1,0),0))"
                    if positive_refund_condition
                    else f"SUM(IF({condition['condition']},1,0))"
                ),
                "valueFormat": "plain",
                "decimalPlaces": 0,
                "conditionLabel": condition["label"],
            }
        )
    if wants_sum:
        sum_field = str(condition.get("sumField") or condition.get("rightField") or "")
        if sum_field:
            condition_field = str(condition.get("conditionField") or "")
            sum_title = (
                f"{condition_field}低于20%{formula_metric_name_from_field(sum_field)}"
                if condition_field and condition.get("label", "").endswith("<20%")
                else formula_metric_name_from_field(sum_field)
            )
            targets.append(
                {
                    "title": sum_title,
                    "metricFormulaName": sum_title,
                    "metricFormulaText": (
                        f"SUM(IF({positive_refund_condition},IF({condition['condition']},{formula_field_ref(sum_field)},0),0))"
                        if positive_refund_condition
                        else f"SUM(IF({condition['condition']},{formula_field_ref(sum_field)},0))"
                    ),
                    "valueFormat": "currency" if "金额" in sum_field else "auto",
                    "decimalPlaces": 2 if "金额" in sum_field else 0,
                    "conditionLabel": condition["label"],
                }
            )
    return targets


def append_semantic_metric_widget_commands(
    commands: list[dict[str, Any]],
    metric_requests: list[dict[str, Any]],
    dashboard_key: str,
    table_key: str,
    filters: list[dict[str, Any]],
) -> int:
    filter_parts = [part for rule in filters for part in ["--filter", filter_cli_arg(rule)]]
    added = 0
    for request in metric_requests:
        if str(request.get("tableKey") or table_key) != table_key:
            continue
        title = str(request.get("title") or "").strip()
        field = str(request.get("field") or "").strip()
        aggregation = str(request.get("aggregation") or "count")
        value_format = str(request.get("valueFormat") or "auto")
        parts: list[Any] = [
            "add-widget", "--dashboard", dashboard_key, "--type", "metric", "--table", table_key,
            "--title", title,
        ]
        if field:
            parts.extend(["--measure", field])
        parts.extend(["--agg", aggregation, "--value-format", value_format, *filter_parts])
        action: dict[str, Any] = {
            "kind": "insert-widget",
            "dashboardKey": dashboard_key,
            "widgetType": "metric",
            "tableKey": table_key,
            "title": title,
            "aggregation": aggregation,
            "valueFormat": value_format,
            "decimalPlaces": int(request.get("decimalPlaces") or 0),
            "filters": filters,
        }
        if field:
            action["measure"] = field
        append_suggested_command(commands, f"新增指标卡：{title}", parts, writes=True, action=action)
        added += 1
    return added


def best_metric_candidate_for_table(candidates: list[dict[str, Any]], table_key: str) -> dict[str, Any]:
    for candidate in candidates:
        if (
            candidate.get("source") != "value"
            and str(candidate.get("tableKey") or "") == table_key
            and candidate.get("field")
        ):
            return candidate
    return {}


def best_prompt_metric_candidate(
    candidates: list[dict[str, Any]],
    table_key: str,
    columns: list[str],
    prompt: str,
    referenced_fields: list[str] | None = None,
) -> dict[str, Any]:
    if not table_key or not prompt_explicitly_mentions_measure(prompt):
        return {}
    available_fields = set(columns)
    referenced = set(referenced_fields or [])
    scored: list[tuple[float, dict[str, Any]]] = []
    for candidate in candidates:
        field = str(candidate.get("field") or "")
        aggregation = str(candidate.get("aggregation") or "").lower()
        if (
            candidate.get("source") == "value"
            or str(candidate.get("tableKey") or "") != table_key
            or not field
            or field not in available_fields
            or aggregation in {"", "count", "count_distinct"}
        ):
            continue
        confidence = float(candidate.get("confidence") or 0)
        metric_name = str(candidate.get("metricName") or "")
        explicitly_referenced = field in prompt or (metric_name and metric_name in prompt) or field in referenced
        if not explicitly_referenced and confidence < 0.75:
            continue
        score = confidence * 100
        if explicitly_referenced:
            score += 1000
        scored.append((score, candidate))
    return sorted(scored, key=lambda item: (-item[0], str(item[1].get("field") or "")))[0][1] if scored else {}


def finalize_chart_widget_target(
    connection: sqlite3.Connection | None,
    target: dict[str, Any],
    requested_chart_type: str,
) -> dict[str, Any]:
    table_key = str(target.get("tableKey") or "")
    dimensions = [
        str(field) for field in (target.get("dimension"), target.get("secondaryDimension"))
        if field is not None and str(field).strip()
    ]
    measures = [
        str(field) for field in (target.get("measure"), target.get("secondaryMeasure"))
        if field is not None and str(field).strip()
    ]
    dimension_count = 0 if requested_chart_type == "histogram" else len(dimensions)
    measure_count = len(measures)
    if not measure_count and requested_chart_type not in {"slicer", "text", "table"}:
        measure_count = 1
    category_count = None
    series_count = None
    if connection is not None and table_key and dimensions:
        table_sql = quote_identifier(table_key)
        category_count = int(connection.execute(
            f"SELECT COUNT(DISTINCT CAST({quote_identifier(dimensions[0])} AS TEXT)) FROM {table_sql} "
            f"WHERE {quote_identifier(dimensions[0])} IS NOT NULL",
        ).fetchone()[0] or 0)
        if len(dimensions) > 1:
            series_count = int(connection.execute(
                f"SELECT COUNT(DISTINCT CAST({quote_identifier(dimensions[1])} AS TEXT)) FROM {table_sql} "
                f"WHERE {quote_identifier(dimensions[1])} IS NOT NULL",
            ).fetchone()[0] or 0)
    has_negative = False
    if connection is not None and table_key and measures:
        minimum = connection.execute(
            f"SELECT MIN({numeric_field_expression(connection, table_key, measures[0])}) "
            f"FROM {quote_identifier(table_key)}",
        ).fetchone()[0]
        has_negative = minimum is not None and float(minimum) < 0
    validation = validate_chart_request(
        requested_chart_type,
        dimension_count=dimension_count,
        measure_count=measure_count,
        category_count=category_count,
        series_count=series_count,
        has_negative=has_negative,
        registry=CHART_CAPABILITY_REGISTRY,
    )
    target["capabilityVersion"] = CHART_CAPABILITY_REGISTRY.get("version", 1)
    if validation["ok"]:
        return target
    fallback_type = str(validation.get("fallbackType") or "table")
    reasons = [str(issue.get("message") or "") for issue in validation.get("issues") or [] if issue.get("message")]
    target["widgetType"] = fallback_type
    target["capabilityFallback"] = {
        "from": requested_chart_type,
        "to": fallback_type,
        "reasons": reasons,
    }
    if requested_chart_type == "pie" and fallback_type == "bar":
        target["title"] = str(target.get("title") or "").replace("分布比例", "分布").replace("构成比例", "构成")
    if fallback_type in {"bar", "stacked-bar"}:
        target["barOrientation"] = str(target.get("barOrientation") or "vertical")
    else:
        target.pop("barOrientation", None)
    if fallback_type not in {"stacked-bar", "heatmap", "treemap"}:
        target.pop("secondaryDimension", None)
    if fallback_type != "scatter":
        target.pop("secondaryMeasure", None)
        target.pop("secondaryAggregation", None)
    if fallback_type != "histogram":
        target.pop("histogramBins", None)
    return target


def build_chart_widget_target(
    table_key: str,
    chart_columns: list[str],
    field_context: dict[str, Any],
    field_candidates: list[dict[str, Any]],
    selected_field_candidate: dict[str, Any],
    requested_chart_type: str,
    prompt: str,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    if not table_key or not requested_chart_type:
        return {}
    available_fields = set(chart_columns)
    selected_field = str(selected_field_candidate.get("field") or "")
    selected_aggregation = str(selected_field_candidate.get("aggregation") or "").lower()
    chart_dimension = ""
    if (
        str(selected_field_candidate.get("tableKey") or "") == table_key
        and selected_field in available_fields
        and selected_field_candidate.get("source") != "value"
        and selected_aggregation in {"", "count", "count_distinct"}
    ):
        chart_dimension = selected_field
    if not chart_dimension:
        context_dimension = str(field_context.get("dimension") or "")
        if context_dimension in available_fields:
            chart_dimension = context_dimension
    if not chart_dimension:
        dimension_fields = set(str(field) for field in field_context.get("dimensions", []) if field)
        chart_dimension = next(
            (
                str(candidate.get("field") or "")
                for candidate in field_candidates
                if str(candidate.get("tableKey") or "") == table_key
                and str(candidate.get("field") or "") in available_fields
                and str(candidate.get("field") or "") in dimension_fields
            ),
            "",
        )
    if not chart_dimension and requested_chart_type not in {"scatter", "histogram"}:
        return {}

    referenced_fields = [str(field) for field in field_context.get("referencedFields", []) if field]
    distribution_without_measure = (
        prompt_prefers_dimension_distribution(prompt)
        and not prompt_explicitly_mentions_measure(prompt)
    )
    metric_candidate = {} if distribution_without_measure else best_prompt_metric_candidate(
        field_candidates,
        table_key,
        chart_columns,
        prompt,
        referenced_fields,
    )
    chart_measure = str(metric_candidate.get("field") or "")
    if not chart_measure and prompt_explicitly_mentions_measure(prompt):
        context_measure = str(field_context.get("measure") or "")
        if context_measure in available_fields and context_measure in referenced_fields and context_measure != chart_dimension:
            chart_measure = context_measure
    available_measures = [
        str(field)
        for field in field_context.get("measures", [])
        if str(field) in available_fields
    ]
    referenced_measure_fields = [
        field for field in referenced_fields if field in available_measures
    ]
    if not chart_measure and prompt_explicitly_mentions_measure(prompt):
        chart_measure = next(iter(referenced_measure_fields or available_measures), "")
    capability = next(
        (item for item in CHART_CAPABILITY_REGISTRY.get("capabilities", []) if item.get("type") == requested_chart_type),
        {},
    )
    defaults = capability.get("defaults") if isinstance(capability.get("defaults"), dict) else {}
    if requested_chart_type == "histogram":
        if not chart_measure:
            return {}
        return finalize_chart_widget_target(connection, {
            "widgetType": requested_chart_type,
            "tableKey": table_key,
            "title": f"{chart_measure}分布",
            "measure": chart_measure,
            "aggregation": "count",
            "histogramBins": int(defaults.get("bins") or 12),
            "valueFormat": "plain",
            "topN": int(defaults.get("topN") or 50),
            "sortBy": "dimension",
            "sortDirection": "asc",
        }, requested_chart_type)
    if requested_chart_type == "scatter":
        scatter_measures = list(dict.fromkeys([
            *referenced_measure_fields,
            chart_measure,
            *available_measures,
        ]))
        scatter_measures = [field for field in scatter_measures if field]
        if len(scatter_measures) < 2:
            return {}
        return finalize_chart_widget_target(connection, {
            "widgetType": requested_chart_type,
            "tableKey": table_key,
            "title": f"{scatter_measures[0]}与{scatter_measures[1]}关系",
            "dimension": chart_dimension,
            "measure": scatter_measures[0],
            "secondaryMeasure": scatter_measures[1],
            "aggregation": "sum",
            "secondaryAggregation": "sum",
            "valueFormat": "auto",
            "topN": int(defaults.get("topN") or 1000),
            "sortBy": "metric",
            "sortDirection": "desc",
        }, requested_chart_type)
    chart_aggregation = str(metric_candidate.get("aggregation") or "sum") if chart_measure else "count"
    chart_value_format = str(metric_candidate.get("valueFormat") or "") if chart_measure else "plain"
    if chart_measure and not chart_value_format:
        chart_value_format = "currency" if "金额" in chart_measure else "auto"
    if chart_measure:
        metric_label = "退款金额合计" if "退款金额" in prompt else formula_metric_name_from_field(chart_measure)
        chart_title = f"{chart_dimension}{metric_label}"
    else:
        chart_title = f"{chart_dimension}分布比例" if requested_chart_type == "pie" else f"{chart_dimension}分布"
    target = {
        "widgetType": requested_chart_type,
        "tableKey": table_key,
        "title": chart_title,
        "dimension": chart_dimension,
        "aggregation": chart_aggregation,
        "valueFormat": chart_value_format,
        "topN": int(defaults.get("topN") or 12),
        "sortBy": "metric",
        "sortDirection": "desc",
        "filters": [
            dict(rule)
            for rule in field_context.get("filters", [])
            if isinstance(rule, dict) and rule.get("enabled", True)
        ],
    }
    if chart_measure:
        target["measure"] = chart_measure
    if requested_chart_type in {"stacked-bar", "heatmap", "treemap"}:
        dimension_candidates = [
            str(field)
            for field in field_context.get("dimensions", [])
            if str(field) in available_fields and str(field) != chart_dimension
        ]
        explicit_secondary = next((field for field in referenced_fields if field in dimension_candidates), "")
        secondary_dimension = explicit_secondary or (
            next(iter(dimension_candidates), "")
            if requested_chart_type in {"stacked-bar", "heatmap"}
            else ""
        )
        if requested_chart_type in {"stacked-bar", "heatmap"} and not secondary_dimension:
            return {}
        if secondary_dimension:
            target["secondaryDimension"] = secondary_dimension
    if requested_chart_type in {"bar", "stacked-bar"}:
        is_ranking = text_has_any(prompt, ["排行", "排名", "榜单", "排行榜", "top", "前十", "前 10", "前10"])
        target["barOrientation"] = "horizontal" if "条形图" in prompt or is_ranking else "vertical"
        target["rankingMode"] = "ranked" if is_ranking else "standard"
    if requested_chart_type == "pie":
        target.update({"showDataLabel": True, "pieShape": "pie"})
    return finalize_chart_widget_target(connection, target, requested_chart_type)


def filter_cli_arg(filter_rule: dict[str, Any]) -> str:
    field = str(filter_rule.get("field") or "").strip()
    operator = str(filter_rule.get("operator") or "equals").strip()
    value = str(filter_rule.get("value") or "").strip()
    cli_operator = "=" if operator == "equals" else operator
    return f"{field}:{cli_operator}:{value}"


def asset_semantic_match(
    connection: sqlite3.Connection,
    prompt: str,
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    *,
    candidates=None,
    meter: PlanningMeter | None = None,
) -> dict[str, Any]:
    status = load_llm_status(connection)
    if not status.get("configured"):
        return {"enabled": False, "ok": False, "reason": "LLM 未配置，使用离线匹配兜底。"}
    field_pool = candidates() if candidates else semantic_field_candidate_pool(connection)
    # Keep ambiguity across tables unless the question identifies one table.
    if table_context.get("selectionConfidence") == "explicit":
        selected_key = (table_context.get("selectedTable") or {}).get("tableKey")
        local = [item for item in field_pool if item["tableKey"] == selected_key]
        if local and not text_has_any(prompt, ["关联", "跨表", "其他表", "所有表", "全部表", "对照"]):
            field_pool = local
    categorical_patterns = semantic_categorical_patterns(connection, table_context, dashboard_context, field_pool)
    context = {
        "question": prompt,
        "dashboards": [
            {
                "key": item.get("key"),
                "name": item.get("name"),
            }
            for item in dashboard_context.get("dashboards", [])
        ],
        "tables": [
            {
                "tableKey": item.get("tableKey"),
                "name": item.get("name"),
                "rows": item.get("rows"),
                "columns": item.get("columns"),
            }
            for item in table_context.get("tables", [])
        ],
        "fields": [
            {
                "id": item["id"],
                "label": item["label"],
                "tableKey": item["tableKey"],
                "tableName": item["tableName"],
                "field": item["field"],
                "role": item.get("role"),
                "tags": item.get("tags", []),
                "metrics": item.get("metrics", []),
                "values": [
                    {
                        "value": option.get("value"),
                        "count": option.get("count"),
                    }
                    for option in (item.get("valueProfile", {}).get("values", []) if isinstance(item.get("valueProfile"), dict) else [])[:8]
                ],
                "valueCount": item.get("valueProfile", {}).get("distinctCount", 0) if isinstance(item.get("valueProfile"), dict) else 0,
            }
            for item in field_pool
        ],
        "categoricalPatterns": categorical_patterns,
    }
    domain_enhancement = build_web_agent_prompt_context()
    if domain_enhancement:
        context["domainEnhancement"] = domain_enhancement
    messages = [
        {
            "role": "system",
            "content": (
                "你是 BI 元数据语义匹配器，只做候选匹配，不做分析规划。"
                "用户提到“看板、图表、仪表盘、分析图”时优先判断 dashboard。"
                "你只能从输入候选里选择 key/tableKey/field id，禁止编造不存在的资产。"
                "字段匹配要结合字段名称、字段角色、真实样本值以及输入中明确提供的领域增强资料。"
                "输入没有 domainEnhancement 时不得预设行业、渠道、实体或业务口径。"
                "如果用户词命中某字段 values 里的候选取值，例如“权益保险”命中“动账场景”的取值，"
                "应把该字段理解为筛选/分组字段，不要把取值词误判成要聚合的指标字段。"
                "如果用户使用了需要解释的业务概念，应基于字段 values 提出最多三种可验证的业务口径。"
                "先拆分业务词的限定语与核心动作；候选必须同时覆盖两者，不能把含有未发生、无、空、已完成、成功或失败等限定含义的词简化成只有核心动作。"
                "每个口径只能引用真实 field id 和真实样本值；单字段取值直接命名业务概念时给高置信度，"
                "并优先于等价的多字段推导。categoricalPatterns 是真实字段联合分布，"
                "只有联合样本支持时才返回多字段备选；如果同一联合样本既有直接类型字段，也有可独立表达相同含义的状态字段组合，"
                "应返回直接类型作为首选，并返回不含该类型字段的状态组合作为备选。"
                "用户要求多个指标卡时，metricRequests 必须逐项返回标题、字段、聚合、置信度和原因；count 可以不填 fieldId。"
                "如果候选唯一且可信，填 selectedDashboardKey、selectedTableKey、selectedFieldId；"
                "如果有多个相近候选，selected 留空并返回候选列表。"
                "输出严格 JSON："
                "{\"selectedDashboardKey\":\"\",\"dashboardCandidates\":[{\"key\":\"\",\"confidence\":0.0,\"reason\":\"\"}],"
                "\"selectedTableKey\":\"\",\"tableCandidates\":[{\"tableKey\":\"\",\"confidence\":0.0,\"reason\":\"\"}],"
                "\"selectedFieldId\":\"\",\"fieldCandidates\":[{\"id\":\"\",\"confidence\":0.0,\"reason\":\"\"}],"
                "\"selectedBusinessScopeKey\":\"\",\"businessScopeCandidates\":[{\"key\":\"\",\"label\":\"\",\"confidence\":0.0,\"reason\":\"\",\"filters\":[{\"fieldId\":\"\",\"operator\":\"equals\",\"value\":\"\"}]}],"
                "\"metricRequests\":[{\"title\":\"\",\"fieldId\":\"\",\"aggregation\":\"count|count-distinct|sum|avg|min|max\",\"valueFormat\":\"auto|plain|currency|percent\",\"confidence\":0.0,\"reason\":\"\"}],"
                "\"notes\":[\"\"]}。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(context, ensure_ascii=False, separators=(",", ":")),
        },
    ]
    match_model = str(status.get("matchModel") or "deepseek-v4-flash")
    attempts = [
        {"model": match_model, "thinking": False, "reasoning": "low"},
    ]
    if match_model and match_model != status.get("model"):
        attempts.append({"model": "", "thinking": False, "reasoning": "low"})
    last_error = ""
    for attempt in attempts:
        try:
            result = (meter or PlanningMeter()).invoke(
                "match", chat_llm, connection,
                messages,
                max_tokens=1800,
                temperature=0.0,
                timeout=30,
                model_override=str(attempt["model"] or ""),
                thinking_override=bool(attempt["thinking"]),
                reasoning_effort_override=str(attempt["reasoning"] or "low"),
            )
            parsed = parse_json_content(result.get("content", ""))
            if not isinstance(parsed, dict) or not parsed:
                if meter:
                    meter.calls[-1]["ok"] = False
                raise ValueError("未返回有效候选，改用本地匹配")
            parsed.update(
                {
                    "enabled": True,
                    "ok": True,
                    "provider": result.get("provider"),
                    "model": result.get("model"),
                    "usage": result.get("usage", {}),
                }
            )
            return normalize_asset_semantic_match(parsed, table_context, dashboard_context, field_pool, connection, categorical_patterns)
        except Exception as error:
            last_error = str(error)
    return {
        "enabled": True,
        "ok": False,
        "provider": status.get("provider"),
        "model": match_model,
        "error": last_error,
    }


def normalize_asset_semantic_match(
    parsed: dict[str, Any],
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    field_pool: list[dict[str, Any]],
    connection: sqlite3.Connection | None = None,
    categorical_patterns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    dashboards_by_key = {str(item.get("key") or ""): item for item in dashboard_context.get("dashboards", [])}
    tables_by_key = {str(item.get("tableKey") or ""): item for item in table_context.get("tables", [])}
    fields_by_id = {str(item.get("id") or ""): item for item in field_pool}

    def normalize_dashboard_candidates(raw_items: Any) -> list[dict[str, Any]]:
        rows = raw_items if isinstance(raw_items, list) else []
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = str(row.get("key") or "")
            item = dashboards_by_key.get(key)
            if not item or key in seen:
                continue
            confidence = confidence_number(row.get("confidence"), 0.5)
            if confidence < 0.45 and key != str(parsed.get("selectedDashboardKey") or ""):
                continue
            seen.add(key)
            candidates.append(
                {
                    **item,
                    "confidence": confidence,
                    "reason": str(row.get("reason") or ""),
                    "source": "llm-semantic",
                }
            )
        return sorted(candidates, key=lambda item: (-float(item.get("confidence") or 0), str(item.get("name") or "")))[:8]

    def normalize_table_candidates(raw_items: Any) -> list[dict[str, Any]]:
        rows = raw_items if isinstance(raw_items, list) else []
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            table_key = str(row.get("tableKey") or "")
            item = tables_by_key.get(table_key)
            if not item or table_key in seen:
                continue
            confidence = confidence_number(row.get("confidence"), 0.5)
            if confidence < 0.45 and table_key != str(parsed.get("selectedTableKey") or ""):
                continue
            seen.add(table_key)
            candidates.append(
                {
                    **item,
                    "confidence": confidence,
                    "reason": str(row.get("reason") or ""),
                    "source": "llm-semantic",
                }
            )
        return sorted(candidates, key=lambda item: (-float(item.get("confidence") or 0), str(item.get("name") or "")))[:8]

    def normalize_field_candidates(raw_items: Any) -> list[dict[str, Any]]:
        rows = raw_items if isinstance(raw_items, list) else []
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            field_id = str(row.get("id") or "")
            item = fields_by_id.get(field_id)
            if not item or field_id in seen:
                continue
            confidence = confidence_number(row.get("confidence"), 0.5)
            if confidence < 0.35 and field_id != str(parsed.get("selectedFieldId") or ""):
                continue
            seen.add(field_id)
            candidates.append(
                {
                    "id": item["id"],
                    "label": item["label"],
                    "tableKey": item["tableKey"],
                    "tableName": item["tableName"],
                    "field": item["field"],
                    "metricName": "、".join(item.get("metrics", [])[:2]),
                    "aggregation": item.get("aggregation") or "sum",
                    "valueFormat": item.get("valueFormat") or "auto",
                    "source": "llm-semantic",
                    "score": int(confidence * 1000),
                    "confidence": confidence,
                    "reason": str(row.get("reason") or ""),
                }
            )
        return sorted(candidates, key=lambda item: (-float(item.get("confidence") or 0), str(item.get("label") or "")))[:12]

    dashboard_candidates = normalize_dashboard_candidates(parsed.get("dashboardCandidates"))
    table_candidates = normalize_table_candidates(parsed.get("tableCandidates"))
    field_candidates = normalize_field_candidates(parsed.get("fieldCandidates"))
    business_scope_candidates = normalize_business_scope_candidates(parsed.get("businessScopeCandidates"), fields_by_id)
    if connection:
        add_business_scope_evidence(connection, business_scope_candidates)
        business_scope_candidates = refine_business_scope_candidates(connection, business_scope_candidates)
        business_scope_candidates = derive_business_scope_alternatives(
            business_scope_candidates,
            categorical_patterns or [],
            fields_by_id,
        )
        add_business_scope_evidence(connection, business_scope_candidates)
    metric_requests = normalize_semantic_metric_requests(parsed.get("metricRequests"), fields_by_id)
    for request in metric_requests:
        field_id = str(request.get("fieldId") or "")
        field = fields_by_id.get(field_id)
        if not field or any(str(candidate.get("id") or "") == field_id for candidate in field_candidates):
            continue
        field_candidates.append({
            "id": field_id,
            "label": field["label"],
            "tableKey": field["tableKey"],
            "tableName": field["tableName"],
            "field": field["field"],
            "metricName": str(request.get("title") or ""),
            "aggregation": request["aggregation"],
            "valueFormat": request["valueFormat"],
            "source": "llm-semantic",
            "score": int(float(request["confidence"]) * 1000),
            "confidence": request["confidence"],
            "reason": request["reason"],
        })
    field_candidates = sorted(
        field_candidates,
        key=lambda item: (-float(item.get("confidence") or 0), str(item.get("label") or "")),
    )[:12]
    selected_dashboard_key = str(parsed.get("selectedDashboardKey") or "")
    selected_table_key = str(parsed.get("selectedTableKey") or "")
    selected_field_id = str(parsed.get("selectedFieldId") or "")
    selected_business_scope_key = str(parsed.get("selectedBusinessScopeKey") or "")
    selected_dashboard = dashboards_by_key.get(selected_dashboard_key) if selected_dashboard_key else {}
    selected_table = tables_by_key.get(selected_table_key) if selected_table_key else {}
    selected_field = fields_by_id.get(selected_field_id) if selected_field_id else {}
    if selected_dashboard and all(item["key"] != selected_dashboard_key for item in dashboard_candidates):
        dashboard_candidates.insert(0, {**selected_dashboard, "confidence": 1.0, "reason": "LLM 选中", "source": "llm-semantic"})
    if selected_table and all(item["tableKey"] != selected_table_key for item in table_candidates):
        table_candidates.insert(0, {**selected_table, "confidence": 1.0, "reason": "LLM 选中", "source": "llm-semantic"})
    if selected_field and all(item["id"] != selected_field_id for item in field_candidates):
        field_candidates.insert(
            0,
            {
                "id": selected_field["id"],
                "label": selected_field["label"],
                "tableKey": selected_field["tableKey"],
                "tableName": selected_field["tableName"],
                "field": selected_field["field"],
                "metricName": "、".join(selected_field.get("metrics", [])[:2]),
                "aggregation": selected_field.get("aggregation") or "sum",
                "valueFormat": selected_field.get("valueFormat") or "auto",
                "source": "llm-semantic",
                "score": 1000,
                "confidence": 1.0,
                "reason": "LLM 选中",
            },
        )
    return {
        **parsed,
        "selectedDashboard": selected_dashboard or {},
        "selectedTable": selected_table or {},
        "selectedFieldCandidate": field_candidates[0] if field_candidates else {},
        "dashboardCandidates": dashboard_candidates[:8],
        "tableCandidates": table_candidates[:8],
        "fieldCandidates": field_candidates[:12],
        "selectedBusinessScope": next(
            (candidate for candidate in business_scope_candidates if candidate["key"] == selected_business_scope_key),
            business_scope_candidates[0] if business_scope_candidates else {},
        ),
        "businessScopeCandidates": business_scope_candidates,
        "metricRequests": metric_requests,
        "notes": parsed.get("notes", []) if isinstance(parsed.get("notes"), list) else [],
    }


def apply_semantic_asset_match(
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    semantic_match: dict[str, Any],
) -> None:
    if not semantic_match.get("ok"):
        return
    selected_dashboard = semantic_match.get("selectedDashboard") if isinstance(semantic_match.get("selectedDashboard"), dict) else {}
    dashboard_candidates = semantic_match.get("dashboardCandidates") if isinstance(semantic_match.get("dashboardCandidates"), list) else []
    if selected_dashboard:
        dashboard_context["selectedDashboard"] = selected_dashboard
        dashboard_context["matchedDashboards"] = dashboard_candidates or [selected_dashboard]
        dashboard_context["selectionConfidence"] = "semantic"
    elif dashboard_candidates:
        dashboard_context["matchedDashboards"] = dashboard_candidates
        dashboard_context["selectionConfidence"] = "semantic-ambiguous" if len(dashboard_candidates) > 1 else "semantic"
        if len(dashboard_candidates) == 1:
            dashboard_context["selectedDashboard"] = dashboard_candidates[0]

    selected_table = semantic_match.get("selectedTable") if isinstance(semantic_match.get("selectedTable"), dict) else {}
    table_candidates = semantic_match.get("tableCandidates") if isinstance(semantic_match.get("tableCandidates"), list) else []
    if selected_table:
        table_context["selectedTable"] = selected_table
        table_context["matchedTables"] = table_candidates or [selected_table]
        table_context["selectionConfidence"] = "semantic"
    elif table_candidates:
        table_context["matchedTables"] = table_candidates
        table_context["selectionConfidence"] = "semantic-ambiguous" if len(table_candidates) > 1 else "semantic"
        if len(table_candidates) == 1:
            table_context["selectedTable"] = table_candidates[0]


def build_query_suggestion_parts(table_key: str, fields: dict[str, Any], prompt: str) -> list[Any]:
    parts: list[Any] = ["query-table", "--table", table_key, "--mode", "aggregate", "--limit", "100"]
    wants_time = text_has_any(prompt, ["趋势", "按月", "月度", "月份", "时间", "日期"])
    is_ranking = text_has_any(prompt, ["排行", "排名", "榜单", "排行榜", "top", "前十", "前 10", "前10"])
    if wants_time and fields.get("dateField"):
        parts.extend(["--group", f"{fields['dateField']}:month:月份", "--sort", "月份:asc"])
    elif fields.get("dimension"):
        sort_field = f"sum_{fields['measure']}" if is_ranking and fields.get("measure") else fields["dimension"]
        sort_direction = "desc" if is_ranking and fields.get("measure") else "asc"
        parts.extend(["--group", fields["dimension"], "--sort", f"{sort_field}:{sort_direction}"])
    if prompt_requests_record_count(prompt):
        parts.extend(["--agg", "count"])
    elif fields.get("measure"):
        parts.extend(["--measure", fields["measure"], "--agg", "sum"])
    else:
        parts.extend(["--agg", "count"])
    for filter_rule in fields.get("filters", []):
        if isinstance(filter_rule, dict) and filter_rule.get("enabled", True):
            parts.extend(["--filter", filter_cli_arg(filter_rule)])
    return parts


def _refund_relationship_candidate_tables(
    connection: sqlite3.Connection,
    prompt: str,
) -> dict[str, Any] | None:
    pack = active_recipe_pack()
    if not pack:
        return None
    analysis_resource = pack.get("analysisRecipes") if isinstance(pack.get("analysisRecipes"), dict) else {}
    relationship_resource = (
        pack.get("relationshipRecipes") if isinstance(pack.get("relationshipRecipes"), dict) else {}
    )
    entities_resource = pack.get("entities") if isinstance(pack.get("entities"), dict) else {}
    analysis_recipe = match_analysis_recipe(prompt, analysis_resource)
    if not analysis_recipe:
        return None
    capability = str(analysis_recipe.get("capability") or "")
    if capability and capability not in pack.get("capabilities", []):
        return None
    relationship_key = str(analysis_recipe.get("relationshipRecipeKey") or "")
    relationship_recipe = next(
        (
            dict(item)
            for item in relationship_resource.get("relationshipRecipes", [])
            if isinstance(item, dict) and item.get("recipeKey") == relationship_key
        ),
        {},
    )
    if not relationship_recipe or relationship_recipe.get("capability") not in pack.get("capabilities", []):
        return None
    navigation = [item for item in load_navigation(connection) if str(item.get("tableKey") or "")]
    tables: list[dict[str, Any]] = []
    for item in navigation:
        table_key = str(item.get("tableKey") or "")
        tables.append({**item, "tableKey": table_key, "columns": table_columns(connection, table_key)})
    binding = compile_relationship_binding(
        tables,
        prompt,
        relationship_recipe,
        analysis_recipe,
        entities_resource,
    )
    if not binding:
        return None
    return {
        **binding,
        "domainEnhancementSource": domain_recipe_source(
            pack,
            "analysisRecipes",
            str(analysis_recipe["analysisKey"]),
            str(analysis_recipe.get("capability") or ""),
        ),
        "relationshipRecipeSource": domain_recipe_source(
            pack,
            "relationshipRecipes",
            relationship_key,
            str(relationship_recipe.get("capability") or ""),
        ),
    }


def refund_composite_relationship_match(connection: sqlite3.Connection, prompt: str) -> dict[str, Any] | None:
    candidate = _refund_relationship_candidate_tables(connection, prompt)
    if not candidate:
        return None
    left_table = candidate["leftTable"]
    right_table = candidate["rightTable"]
    mappings = candidate["fieldMappings"]
    left_table_key = str(left_table["tableKey"])
    right_table_key = str(right_table["tableKey"])
    analysis_recipe = candidate["analysisRecipe"]
    relationship_recipe = candidate["relationshipRecipe"]
    analysis_kind = str(analysis_recipe.get("analysisKey") or "")
    dimension_field = str(candidate.get("dimensionField") or "")
    return {
        "leftTable": {
            "tableKey": left_table_key,
            "name": str(left_table.get("name") or left_table.get("tableName") or left_table_key),
        },
        "rightTable": {
            "tableKey": right_table_key,
            "name": str(right_table.get("name") or right_table.get("tableName") or right_table_key),
        },
        "fieldMappings": mappings,
        "joinType": str(relationship_recipe.get("joinType") or "left"),
        "combinator": str(relationship_recipe.get("combinator") or "AND"),
        "relationFilters": candidate["relationFilters"],
        "preAggregation": candidate["preAggregation"],
        "refundMeasures": candidate["measures"],
        "statusField": str(candidate.get("filterField") or ""),
        "skuField": dimension_field if analysis_kind == "sku-refund-ranking" else mappings[-1]["leftField"],
        "attributionDimension": dimension_field if analysis_kind != "sku-refund-ranking" else "",
        "confidence": 0.99,
        "analysisKind": analysis_kind,
        "recipeKind": str(analysis_recipe.get("kind") or ""),
        "analysisRecipeKey": analysis_kind,
        "relationshipRecipeKey": str(relationship_recipe.get("recipeKey") or ""),
        "confirmationMarker": str(analysis_recipe.get("confirmationMarker") or "关系口径确认："),
        "presentation": dict(analysis_recipe.get("presentation") or {}),
        "recipeNotes": list(analysis_recipe.get("notes") or []),
        "domainEnhancementSource": candidate["domainEnhancementSource"],
        "relationshipRecipeSource": candidate["relationshipRecipeSource"],
        "reason": str(analysis_recipe.get("description") or analysis_recipe.get("name") or ""),
    }


def build_domain_relationship_commands(
    connection: sqlite3.Connection | None,
    relationship_match: dict[str, Any],
    dashboard_key: str,
    saved_relationships: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    relationship_catalog = (
        saved_relationships
        if saved_relationships is not None
        else load_relationships(connection) if connection else []
    )
    specs = compile_relationship_recipe_action_specs(
        relationship_match,
        dashboard_key,
        relationship_catalog,
    )
    commands: list[dict[str, Any]] = []
    for spec in specs:
        append_suggested_command(
            commands,
            str(spec.get("purpose") or ""),
            list(spec.get("parts") or []),
            writes=bool(spec.get("writes")),
            destructive=bool(spec.get("destructive")),
            action=spec.get("action") if isinstance(spec.get("action"), dict) else None,
        )
    return commands


def build_refund_relationship_commands(
    connection: sqlite3.Connection | None,
    relationship_match: dict[str, Any],
    dashboard_key: str,
    saved_relationships: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    return build_domain_relationship_commands(
        connection,
        relationship_match,
        dashboard_key,
        saved_relationships,
    )

def compact_command_strings(commands: list[dict[str, Any]]) -> list[str]:
    return [str(command.get("command") or "") for command in commands if command.get("command")]


def is_semantic_data_action(command: dict[str, Any]) -> bool:
    action = command.get("action") if isinstance(command.get("action"), dict) else {}
    nested = action.get("duplicateAction") if isinstance(action.get("duplicateAction"), dict) else {}
    if any(str(candidate.get("kind") or "") in SEMANTIC_DATA_ACTION_KINDS for candidate in (action, nested)):
        return True
    command_text = f" {str(command.get('command') or '').strip()} "
    return any(marker in command_text for marker in SEMANTIC_DATA_COMMAND_MARKERS)


def apply_semantic_action_gate(
    commands: list[dict[str, Any]],
    semantic_query_plan: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not semantic_query_plan:
        return commands, []
    if semantic_query_plan.get("autoExecutable"):
        semantic_query_plan["executionGate"] = {"blockedActionCount": 0, "blockedActionKinds": [], "resumeAfterActionKinds": []}
        return commands, []
    retained: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for command in commands:
        (blocked if is_semantic_data_action(command) else retained).append(command)
    blocked_kinds = list(dict.fromkeys(
        str((command.get("action") or {}).get("kind") or "data-command")
        for command in blocked
    ))
    semantic_query_plan["executionGate"] = {
        "blockedActionCount": len(blocked),
        "blockedActionKinds": blocked_kinds,
        "resumeAfterActionKinds": list(dict.fromkeys(
            str((command.get("action") or {}).get("kind") or "")
            for command in retained
            if str((command.get("action") or {}).get("kind") or "") == "save-relationship"
        )),
    }
    return retained, blocked


def build_semantic_gate_llm_plan(semantic_query_plan: dict[str, Any]) -> dict[str, Any]:
    status = str(semantic_query_plan.get("status") or "needs-clarification")
    summary, next_step = {
        "needs-clarification": ("字段口径尚未确认，已暂停生成数据组件动作", "重新选择明确的数据表和字段后生成计划"),
        "needs-relationship": ("缺少可执行的数据关系，已暂停生成跨表组件动作", "先建立并预览关系，再重新生成计划"),
        "needs-validation": ("关系尚未通过安全验证，已暂停生成跨表组件动作", "先核对匹配率、膨胀率和金额对账"),
        "needs-executor": ("已找到多跳关系路径，但当前版本不能直接执行", "改用一跳已验证关系，或把分析拆成多个步骤"),
    }.get(status, ("数据口径尚未通过执行校验", "核对字段与关系后重新生成计划"))
    return {
        "enabled": True,
        "ok": True,
        "provider": "local",
        "model": "semantic-action-gate",
        "plan": {
            "summary": summary,
            "analysisPlan": [],
            "suggestedCharts": [],
            "safeCommands": [],
            "needsClarification": True,
            "risks": [next_step],
        },
        "usage": {},
    }


def build_unconfirmed_analysis_llm_plan() -> dict[str, Any]:
    return {
        "enabled": True,
        "ok": True,
        "provider": "local",
        "model": "analysis-confirmation-gate",
        "plan": {
            "summary": "已识别分析意图，请先确认匹配的数据表、字段和目标看板",
            "analysisPlan": [],
            "suggestedCharts": [],
            "safeCommands": [],
            "needsClarification": True,
            "risks": ["确认前不会生成最终分析口径或数据分析写入动作。"],
        },
        "usage": {},
    }


def detect_analysis_intent(
    *,
    semantic_plan_applicable: bool,
    semantic_metric_requests: list[dict[str, Any]],
    metric_widget_request: bool,
    chart_widget_request: bool,
) -> bool:
    return bool(
        semantic_plan_applicable
        or semantic_metric_requests
        or metric_widget_request
        or chart_widget_request
    )


def parse_llm_json_content(content: str) -> Any:
    return parse_json_content(content, fallback="summary")


def build_agent_business_context(
    connection: sqlite3.Connection,
    prompt: str,
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    field_context: dict[str, Any],
) -> dict[str, Any]:
    selected_table = table_context.get("selectedTable") or {}
    table_key = str(selected_table.get("tableKey") or "")
    referenced_fields = [str(item) for item in field_context.get("referencedFields", []) if str(item)]
    metrics = list_metrics(connection, table_key, enabled_only=True)[:24] if table_key else []
    semantics = list_semantics(connection, table_key)[:60] if table_key else []
    calculated_fields = list_calculated_fields(connection, table_key, enabled_only=True) if table_key else []
    semantic_assets: list[dict[str, Any]] = []
    for item in calculated_fields:
        field = str(item.get("name") or "")
        if not field or (referenced_fields and field not in referenced_fields):
            continue
        fmt = item.get("format") if isinstance(item.get("format"), dict) else {}
        semantic_assets.append({
            "assetType": "calculated-field",
            "assetKey": str(item.get("fieldKey") or f"{table_key}:{field}"),
            "name": field,
            "text": (
                f"附加字段 {field}：公式 {item.get('formulaText') or item.get('formulaType') or '未定义'}；"
                f"值类型 {item.get('valueType') or 'number'}；格式 {fmt.get('type') or 'auto'}。"
            ),
            "priority": 100,
        })
    for item in metrics:
        semantic_assets.append({
            "assetType": "metric",
            "assetKey": str(item.get("metricKey") or ""),
            "name": str(item.get("name") or ""),
            "text": (
                f"指标 {item.get('name') or item.get('metricKey')}："
                f"{item.get('aggregation') or ''}({item.get('field') or '*'})"
            ),
            "priority": 90,
        })
    for item in semantics:
        field = str(item.get("field") or "")
        if referenced_fields and field not in referenced_fields:
            continue
        semantic_assets.append({
            "assetType": "field-semantic",
            "assetKey": f"{table_key}:{field}",
            "name": field,
            "text": f"字段 {field} 的语义角色是 {item.get('role') or '未识别'}。",
            "priority": 80,
        })
    selected_dashboard = dashboard_context.get("selectedDashboard") or {}
    return build_business_context(
        connection,
        prompt=prompt,
        table_keys=[table_key] if table_key else [],
        fields=[{"tableKey": table_key, "field": field} for field in referenced_fields if table_key],
        metric_keys=[str(item.get("metricKey") or "") for item in metrics if item.get("metricKey")],
        dashboard_key=str(selected_dashboard.get("key") or selected_dashboard.get("dashboardKey") or ""),
        semantic_assets=semantic_assets,
    )


def build_llm_ask_context(
    connection: sqlite3.Connection,
    prompt: str,
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    field_context: dict[str, Any],
    commands: list[dict[str, Any]],
    semantic_query_plan: dict[str, Any] | None = None,
    business_context: dict[str, Any] | None = None,
    analysis_definition: dict[str, Any] | None = None,
) -> dict[str, Any]:
    selected_table = table_context.get("selectedTable") or {}
    table_key = str(selected_table.get("tableKey") or "")
    semantic_rows = list_semantics(connection, table_key)[:60] if table_key else list_semantics(connection)[:80]
    metrics = list_metrics(connection, table_key, enabled_only=True)[:24] if table_key else list_metrics(connection, enabled_only=True)[:32]
    referenced_fields = {str(field) for field in field_context.get("referencedFields", []) if str(field)}
    calculated_fields = [
        item
        for item in (list_calculated_fields(connection, table_key, enabled_only=True) if table_key else [])
        if not referenced_fields or str(item.get("name") or "") in referenced_fields
    ]
    index_candidates = recommend_indexes(connection, table_key)[:8]
    table_summaries = [
        {
            "name": table.get("name"),
            "tableKey": table.get("tableKey"),
            "rows": table.get("rows"),
            "columns": table.get("columns"),
        }
        for table in table_context.get("tables", [])
    ]
    context = {
        "question": prompt,
        "selectedTable": selected_table,
        "selectedDashboard": dashboard_context.get("selectedDashboard") or {},
        "tables": table_summaries,
        "referencedFields": field_context.get("referencedFields", []),
        "candidateFilters": field_context.get("filters", []),
        "fieldProfileMatches": [
            {
                "table": item.get("tableName"),
                "tableKey": item.get("tableKey"),
                "field": item.get("field"),
                "value": item.get("value"),
                "count": item.get("count"),
                "distinctCount": item.get("distinctCount"),
                "reason": item.get("reason"),
            }
            for item in field_context.get("profileMatches", [])
            if isinstance(item, dict)
        ],
        "candidateMeasures": field_context.get("measures", []),
        "candidateDimensions": field_context.get("dimensions", []),
        "calculatedFields": [
            {
                "fieldKey": item.get("fieldKey"),
                "name": item.get("name"),
                "formulaText": item.get("formulaText"),
                "formulaType": item.get("formulaType"),
                "valueType": item.get("valueType"),
                "format": item.get("format", {}),
                "dependencies": item.get("dependencies", {}),
            }
            for item in calculated_fields
        ],
        "semantics": [
            {
                "table": item.get("tableName"),
                "field": item.get("field"),
                "role": item.get("role"),
                "tags": item.get("tags", []),
            }
            for item in semantic_rows
        ],
        "metrics": [
            {
                "metricKey": item.get("metricKey"),
                "name": item.get("name"),
                "table": item.get("tableName"),
                "field": item.get("field"),
                "aggregation": item.get("aggregation"),
                "timeField": item.get("timeField"),
            }
            for item in metrics
        ],
        "relationshipRecommendations": [],
        "indexRecommendations": [
            {
                "tableKey": item.get("tableKey"),
                "field": item.get("field"),
                "score": item.get("score"),
                "reasons": item.get("reasons", []),
            }
            for item in index_candidates
        ],
        "deterministicCommands": compact_command_strings(commands),
        "semanticQueryPlan": semantic_query_plan or {},
        "analysisDefinition": analysis_definition or {},
        "businessContext": (business_context or {}).get("entries", []),
        "businessContextReceipt": (business_context or {}).get("receipt", {}),
    }
    domain_enhancement = build_web_agent_prompt_context()
    if domain_enhancement:
        context["domainEnhancement"] = domain_enhancement
    return context


def build_llm_ask_plan(
    connection: sqlite3.Connection,
    prompt: str,
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    field_context: dict[str, Any],
    commands: list[dict[str, Any]],
    semantic_query_plan: dict[str, Any] | None = None,
    business_context: dict[str, Any] | None = None,
    analysis_definition: dict[str, Any] | None = None,
    *,
    meter: PlanningMeter | None = None,
    simple: bool = False,
) -> dict[str, Any]:
    status = load_llm_status(connection)
    if not status.get("configured"):
        return {"enabled": False, "ok": False, "reason": "LLM 未配置"}
    deterministic_plan = build_deterministic_widget_plan(commands)
    if deterministic_plan:
        return {
            "enabled": True,
            "ok": True,
            "provider": "local",
            "model": "deterministic",
            "plan": deterministic_plan,
            "usage": {},
        }
    context = build_llm_ask_context(
        connection,
        prompt,
        table_context,
        dashboard_context,
        field_context,
        commands,
        semantic_query_plan,
        business_context,
        analysis_definition,
    )
    messages = [
        {
            "role": "system",
            "content": (
                "你是 ABCD WebAgent 的安全分析规划器。"
                "只基于给定元数据和 deterministicCommands 规划下一步，不要编造数据库字段。"
                "semanticQueryPlan 是本地确定性语义规划回执；字段未决、路径缺失、关系未验证或扇出风险存在时，"
                "必须保留其阻塞状态，禁止自行补字段、补 join 或声称可执行。"
                "analysisDefinition 是用户确认后由本地编译器生成的权威分析口径；"
                "不得改写其中的 normalizedFormula、normalizedValue、单位、过滤阶段、关系或策略。"
                "analysisDefinition 为空表示匹配尚未确认，此时不得提前给出最终分析步骤或写入动作。"
                "businessContext 包含当前范围内的指标定义、字段语义、业务规则和分析备注。"
                "domainEnhancement 只在当前层级选中领域增强包时出现；可将其中资料用于解释候选，"
                "但仍必须由真实字段和样本验证。该字段不存在时不得自行预设行业口径。"
                "calculatedFields 是已保存且可查询的权威附加字段定义，不得声称其中字段不存在；"
                "format=percent 时内部值是 0 到 1 的比例，20% 应按 0.2 解释。"
                "业务规则可约束单位、过滤和口径，但不能绕过 semanticQueryPlan、公式解析器或动作白名单。"
                "fieldProfileMatches 表示用户提到的词命中了字段中已验证存在的取值；这类词应解释为局部筛选条件，再对指标字段做聚合，不要误当成字段名。"
                "deterministicCommands 里可能包含待确认写入草案；你可以说明这些草案能创建看板组件或保存配置，但不要声称已经执行。"
                "如果 deterministicCommands 已提供 add-widget、copy-dashboard、save-connector 等写入草案，不要说系统没有创建能力。"
                "不要要求用户复制密钥，不要输出密钥。不要执行写入。"
                "输出严格 JSON，格式为："
                "{\"summary\":\"一句话结论\",\"analysisPlan\":[\"步骤\"],"
                "\"suggestedCharts\":[{\"title\":\"图表名\",\"why\":\"用途\"}],"
                "\"safeCommands\":[\"只能从 deterministicCommands 中挑选非写入命令或为空\"],"
                "\"needsClarification\":false,\"risks\":[\"风险\"]}。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(context, ensure_ascii=False, separators=(",", ":")),
        },
    ]
    try:
        accounting = meter or PlanningMeter()
        options = {"thinking_override": False, "reasoning_effort_override": "low"} if simple else {}
        result = accounting.invoke("brief" if simple else "plan", chat_llm, connection, messages,
                                   max_tokens=2400, temperature=0.2, timeout=60, **options)
        brief = parse_json_content(result.get("content") or "") if simple else None
        if simple and (not isinstance(brief, dict) or not isinstance(brief.get("summary"), str)
                       or not brief["summary"].strip()):
            accounting.calls[-1]["ok"] = False
            result = accounting.invoke("plan", chat_llm, connection, messages,
                                       max_tokens=2400, temperature=0.2, timeout=60)
        if not str(result.get("content") or "").strip():
            return {
                "enabled": True,
                "ok": False,
                "provider": result.get("provider"),
                "model": result.get("model"),
                "error": "LLM 返回内容为空，通常是输出 token 不足或模型仍在思考阶段。",
                "usage": result.get("usage", {}),
            }
        parsed = parse_llm_json_content(result.get("content", ""))
        if not isinstance(parsed, dict) or not parsed:
            accounting.calls[-1]["ok"] = False
            return {"enabled": True, "ok": False, "error": "未取得有效的分析方案，请核对本地匹配。",
                    "usage": result.get("usage", {})}
        allowed_commands = {
            str(command.get("command") or "")
            for command in commands
            if not command.get("writes") and not command.get("destructive") and not command.get("requiresConfirmation")
        }
        if "safeCommands" in parsed:
            safe_commands = parsed["safeCommands"]
            parsed["safeCommands"] = [cmd for cmd in safe_commands if isinstance(cmd, str) and cmd in allowed_commands
                                     ] if isinstance(safe_commands, list) else []
        return {
            "enabled": True,
            "ok": True,
            "provider": result.get("provider"),
            "model": result.get("model"),
            "plan": parsed,
            "usage": result.get("usage", {}),
        }
    except Exception as error:
        return {
            "enabled": True,
            "ok": False,
            "provider": status.get("provider"),
            "model": status.get("model"),
            "error": str(error),
        }


def build_deterministic_widget_plan(commands: list[dict[str, Any]]) -> dict[str, Any]:
    widget_actions: list[dict[str, Any]] = []
    duplicate_count = 0
    for command in commands:
        action = command.get("action") if isinstance(command.get("action"), dict) else {}
        widget_action = action
        if action.get("kind") == "open-dashboard" and isinstance(action.get("duplicateAction"), dict):
            duplicate_count += max(1, int(action.get("duplicateCount") or 1))
            widget_action = action["duplicateAction"]
        if widget_action.get("kind") == "insert-widget":
            widget_actions.append(widget_action)
    if not widget_actions:
        return {}

    charts = [
        {
            "title": str(action.get("title") or "新增分析组件"),
            "why": agent_widget_plan_description(action),
        }
        for action in widget_actions
    ]
    if duplicate_count:
        summary = f"看板中已有 {duplicate_count} 个相同口径组件，本次不重复创建"
        risks = ["默认避免重复创建；只有明确选择“仍要再建一个”后，才会进入写入确认。"]
    else:
        summary = f"已生成 {len(widget_actions)} 个看板组件草案，确认后可插入目标看板"
        risks = ["该操作只新增看板组件，不修改业务明细数据；执行前仍需确认。"]
    analysis_plan = ["使用已确认的数据表、字段和目标仪表盘生成组件口径"]
    analysis_plan.extend(
        f"{'定位' if duplicate_count else '创建'}组件：{chart['title']}（{chart['why']}）"
        for chart in charts
    )
    analysis_plan.append("完成后打开目标看板并定位对应组件")
    return {
        "summary": summary,
        "analysisPlan": analysis_plan,
        "suggestedCharts": charts,
        "safeCommands": [],
        "needsClarification": False,
        "risks": risks,
    }


def agent_widget_plan_description(action: dict[str, Any]) -> str:
    dimension = str(action.get("dimension") or "").strip()
    measure = str(action.get("measure") or "").strip()
    aggregation = str(action.get("aggregation") or "count").strip().lower()
    if str(action.get("metricFormulaText") or "").strip():
        return "条件金额合计" if action.get("valueFormat") == "currency" else "条件记录计数"
    if measure:
        aggregation_label = {
            "sum": "合计",
            "avg": "平均值",
            "min": "最小值",
            "max": "最大值",
            "count_distinct": "去重计数",
            "count-distinct": "去重计数",
        }.get(aggregation, aggregation)
        metric_label = f"{measure}{aggregation_label}"
    else:
        metric_label = "记录计数"
    return f"按{dimension}分组统计{metric_label}" if dimension else f"统计{metric_label}"


def has_explicit_local_asset_match(table_context: dict[str, Any], field_context: dict[str, Any]) -> bool:
    return (
        table_context.get("selectionConfidence") == "explicit"
        and bool(field_context.get("referencedFields"))
    )


def is_table_metadata_summary_request(prompt: str) -> bool:
    normalized = re.sub(r"\s+", "", str(prompt or ""))
    if not normalized or text_has_any(
        normalized,
        [
            "新增",
            "创建",
            "生成",
            "保存",
            "修改",
            "删除",
            "同步",
            "导入",
            "导出",
            "指标卡",
            "图表",
            "看板",
            "组件",
            "分组",
            "排行",
            "排名",
            "求和",
            "平均",
        ],
    ):
        return False
    asks_field_count = bool(
        re.search(r"(?:多少|几)(?:个)?(?:字段|列)", normalized)
        or re.search(r"(?:字段|列)(?:总)?数(?:量)?(?!值)", normalized)
    )
    asks_row_count = bool(
        re.search(r"(?:多少|几)(?:条|个)?(?:记录|数据|行)", normalized)
        or re.search(r"(?:记录|数据|行)(?:总)?数(?:量)?(?!值)", normalized)
    )
    return asks_field_count or asks_row_count


def build_table_metadata_summary_plan(
    connection: sqlite3.Connection,
    prompt: str,
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    field_context: dict[str, Any],
) -> dict[str, Any] | None:
    if not is_table_metadata_summary_request(prompt):
        return None
    if table_context.get("selectionConfidence") not in {"explicit", "only-table"}:
        return None
    selected = table_context.get("selectedTable") if isinstance(table_context.get("selectedTable"), dict) else {}
    table_key = str(selected.get("tableKey") or "")
    table = table_reference_item_by_key(connection, table_key)
    if not table:
        return None
    field_count = len(analysis_field_names(connection, table_key))
    table = {**table, "columns": field_count}
    table_context["tables"] = [
        {**item, "columns": field_count} if str(item.get("tableKey") or "") == table_key else item
        for item in table_context.get("tables", [])
    ]
    table_context["selectedTable"] = table
    table_context["matchedTables"] = [
        table,
        *[
            item
            for item in table_context.get("matchedTables", [])
            if str(item.get("tableKey") or "") != table_key
        ],
    ]
    table_name = str(table.get("name") or table_key)
    rows = int(table.get("rows") or 0)
    summary = f"{table_name}当前有 {rows:,} 行、{field_count} 个业务字段。"
    business_context = build_agent_business_context(
        connection,
        prompt,
        table_context,
        dashboard_context,
        field_context,
    )
    return {
        "question": prompt,
        "intent": "table-summary",
        "matched": {
            "table": table,
            "dashboard": {},
            "selectionConfidence": table_context["selectionConfidence"],
            "tableSelectionConfidence": table_context["selectionConfidence"],
            "dashboardSelectionConfidence": dashboard_context.get("selectionConfidence", "unspecified"),
            "allTables": False,
            "referencedFields": [],
            "dashboardCandidates": [],
            "tableCandidates": table_context.get("matchedTables", []),
            "fieldCandidates": [],
            "profileMatches": [],
            "selectedBusinessScope": {},
            "businessScopeCandidates": [],
            "metricRequests": [],
            "semanticMatch": {
                "enabled": False,
                "ok": True,
                "model": "deterministic-table-summary",
                "error": "",
            },
            "relationshipMatch": None,
        },
        "recommendedCommands": [],
        "notes": [summary],
        "requiresConfirmation": False,
        "matchConfirmationRequired": False,
        "availableTables": table_context["tables"],
        "semanticQueryPlan": None,
        "analysisDefinition": None,
        "analysisReceipt": None,
        "businessContext": business_context,
        "businessContextReceipt": business_context["receipt"],
        "llmPlan": {
            "enabled": True,
            "ok": True,
            "provider": "local",
            "model": "deterministic-table-summary",
            "plan": {
                "summary": summary,
                "analysisPlan": [],
                "suggestedCharts": [],
                "safeCommands": [],
                "needsClarification": False,
                "risks": [],
            },
            "usage": {},
        },
    }


def build_analysis_plan(
    prompt: str,
    db_path: Path,
    *,
    workspace_key: str = "",
    workspace_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prompt = str(prompt or "").strip()
    if not prompt:
        raise AnalysisPlannerError("请输入自然语言需求，例如：ask 帮我给商品分析推荐看板组件")

    meter = PlanningMeter()
    with closing(open_connection(
        db_path,
        workspace_key=workspace_key,
        workspace_info=workspace_info,
    )) as connection, connection.read_snapshot(preload_columns=True), planning_vocabulary_snapshot():
        refund_analysis_enabled = web_agent_has_capability("refund-analysis")
        relationship_match = refund_composite_relationship_match(connection, prompt) if refund_analysis_enabled else None
        relationship_match_confirmed = bool(
            relationship_match
            and str(relationship_match.get("confirmationMarker") or "关系口径确认：") in prompt
        )
        calculated_field_request = is_calculated_field_create_request(prompt)
        table_context = table_reference_context(connection, prompt)
        dashboard_context = dashboard_reference_context(connection, prompt)
        explicit_dashboard_terms = explicit_dashboard_reference_terms(prompt)
        initial_table = table_context.get("selectedTable") or {}
        initial_table_key = str(initial_table.get("tableKey") or "")
        initial_field_context = table_field_context(connection, initial_table_key, prompt) if initial_table_key else {}
        metadata_summary = build_table_metadata_summary_plan(
            connection,
            prompt,
            table_context,
            dashboard_context,
            initial_field_context,
        )
        if metadata_summary:
            metadata_summary["efficiency"] = meter.report()
            return metadata_summary
        explicit_local_match = has_explicit_local_asset_match(table_context, initial_field_context)
        plain_request = (explicit_local_match and not relationship_match and not calculated_field_request
                         and plain_field_request(prompt, initial_table, initial_field_context["referencedFields"]))
        only_table = initial_table_key if plain_request else ""
        confirmed_scope_requested = "业务口径确认：" in prompt
        value_scope = initial_table_key if (
            table_context.get("selectionConfidence") == "explicit" and not relationship_match
            and not text_has_any(prompt, ["关联", "跨表", "其他表", "所有表", "全部表", "对照"])
        ) else ""
        profiles = RequestValueProfiles(connection, value_scope)
        pool = None

        def candidates():
            nonlocal pool
            if pool is None:
                pool = semantic_field_candidate_pool(
                    connection, only_table=only_table, profiles_for_request=profiles,
                    with_values=confirmed_scope_requested or not (
                        explicit_local_match or calculated_field_request or relationship_match),
                )
            return pool

        semantic_match = (
            {
                "enabled": False,
                "ok": False,
                "model": "",
                "error": "",
                "reason": "已通过明确的数据表和字段完成本地匹配。" if explicit_local_match else "使用确定性专项匹配。",
            }
            if relationship_match or calculated_field_request or explicit_local_match
            else asset_semantic_match(connection, prompt, table_context, dashboard_context,
                                      candidates=candidates, meter=meter)
        )

        apply_semantic_asset_match(table_context, dashboard_context, semantic_match)
        explicit_dashboard_missing = constrain_dashboard_context_to_explicit_terms(dashboard_context, explicit_dashboard_terms)
        if not explicit_dashboard_terms and (dashboard_context.get("selectedDashboard") or dashboard_context.get("matchedDashboards")):
            dashboard_context["selectedDashboard"] = {}
            dashboard_context["matchedDashboards"] = dashboard_context.get("dashboards", [])
            dashboard_context["selectionConfidence"] = "unspecified"
        selected_table = table_context["selectedTable"]
        table_key = selected_table.get("tableKey", "")
        selected_dashboard = dashboard_context.get("selectedDashboard") or {}
        field_context = (
            initial_field_context
            if initial_field_context and table_key == initial_table_key
            else table_field_context(connection, table_key, prompt)
        )
        semantic_field_candidates = semantic_match.get("fieldCandidates") if isinstance(semantic_match.get("fieldCandidates"), list) else []
        business_scope_candidates = (
            semantic_match.get("businessScopeCandidates")
            if isinstance(semantic_match.get("businessScopeCandidates"), list)
            else []
        )
        selected_business_scope = (
            semantic_match.get("selectedBusinessScope")
            if isinstance(semantic_match.get("selectedBusinessScope"), dict)
            else {}
        )
        semantic_metric_requests = (
            semantic_match.get("metricRequests")
            if isinstance(semantic_match.get("metricRequests"), list)
            else []
        )
        coherent_field_match: dict[str, Any] = {}
        if requested_chart_widget_type(prompt) and text_has_any(prompt, ["按", "分组", "排行", "排名"]):
            semantic_pool = candidates()
            coherent_field_match = coherent_prompt_field_table(prompt, semantic_pool, semantic_field_candidates)
            coherent_table_key = str(coherent_field_match.get("tableKey") or "")
            can_use_coherent_table = bool(coherent_table_key) and (
                table_context.get("selectionConfidence") != "explicit" or coherent_table_key == table_key
            )
            if can_use_coherent_table:
                coherent_table = table_reference_item_by_key(connection, coherent_table_key)
                if coherent_table:
                    selected_table = coherent_table
                    table_key = coherent_table_key
                    table_context["selectedTable"] = coherent_table
                    table_context["matchedTables"] = [
                        coherent_table,
                        *[
                            item
                            for item in table_context.get("matchedTables", [])
                            if str(item.get("tableKey") or "") != coherent_table_key
                        ],
                    ]
                    table_context["selectionConfidence"] = "semantic-field-set"
                    field_context = table_field_context(connection, table_key, prompt)
                    pool_by_id = {str(item.get("id") or ""): item for item in semantic_pool}
                    coherent_field_candidates: list[dict[str, Any]] = []
                    for selected in coherent_field_match.get("selected", []):
                        item = pool_by_id.get(str(selected.get("id") or ""), {})
                        if not item:
                            continue
                        coherent_field_candidates.append({
                            "id": item["id"],
                            "label": item["label"],
                            "tableKey": item["tableKey"],
                            "tableName": item["tableName"],
                            "field": item["field"],
                            "metricName": "、".join(item.get("metrics", [])[:2]),
                            "aggregation": item.get("aggregation") or "sum",
                            "valueFormat": item.get("valueFormat") or "auto",
                            "role": item.get("role") or "",
                            "source": "deterministic-field-set",
                            "score": 999,
                            "confidence": 0.999,
                            "reason": "同一数据表同时覆盖问题明确要求的分组字段和聚合字段。",
                        })
                    semantic_field_candidates = coherent_field_candidates[:12]
                    business_scope_candidates = [
                        item
                        for item in business_scope_candidates
                        if str(item.get("tableKey") or "") == coherent_table_key
                    ]
                    if str(selected_business_scope.get("tableKey") or "") != coherent_table_key:
                        selected_business_scope = {}
                    semantic_metric_requests = [
                        item
                        for item in semantic_metric_requests
                        if str(item.get("tableKey") or coherent_table_key) == coherent_table_key
                    ]
                    dimension_candidate = next(
                        (item for item in coherent_field_candidates if item.get("role") != "measure"),
                        coherent_field_candidates[0] if coherent_field_candidates else {},
                    )
                    if dimension_candidate:
                        semantic_match["selectedFieldCandidate"] = dimension_candidate
                    coherent_fields = [str(item.get("field") or "") for item in coherent_field_candidates if item.get("field")]
                    field_context["referencedFields"] = list(dict.fromkeys([
                        *[str(field) for field in field_context.get("referencedFields", []) if field],
                        *coherent_fields,
                    ]))
                    coherent_dimension = next(
                        (str(item.get("field") or "") for item in coherent_field_candidates if item.get("role") != "measure"),
                        "",
                    )
                    coherent_measure = next(
                        (str(item.get("field") or "") for item in coherent_field_candidates if item.get("role") == "measure"),
                        "",
                    )
                    if coherent_dimension:
                        field_context["dimension"] = coherent_dimension
                    if coherent_measure:
                        field_context["measure"] = coherent_measure
        business_scope_confirmed = confirmed_scope_requested
        if business_scope_confirmed:
            confirmed_scope = confirmed_business_scope_from_prompt(prompt, candidates(), table_key)
            if confirmed_scope:
                add_business_scope_evidence(connection, [confirmed_scope])
                selected_business_scope = confirmed_scope
        value_filter_candidates_all = [] if plain_request else match_value_filter_candidates(
            connection, prompt, table_context.get("tables", []),
            table_key=value_scope if table_key == value_scope else "",
            profiles_for_request=profiles,
        )
        if value_filter_candidates_all:
            preferred_value_filter = value_filter_candidates_all[0]
            preferred_table_key = str(preferred_value_filter.get("tableKey") or "")
            should_use_value_table = bool(preferred_table_key) and (
                not table_key
                or table_context.get("selectionConfidence") in {"missing", "only-table", "semantic-field"}
            )
            if should_use_value_table and preferred_table_key != table_key:
                value_table = table_reference_item_by_key(connection, preferred_table_key)
                if value_table:
                    selected_table = value_table
                    table_key = preferred_table_key
                    table_context["selectedTable"] = value_table
                    table_context["selectionConfidence"] = "value-filter"
                    field_context = table_field_context(connection, table_key, prompt)
        value_filter_candidates = [
            candidate for candidate in value_filter_candidates_all if not table_key or candidate.get("tableKey") == table_key
        ]
        if value_filter_candidates:
            field_context["profileMatches"] = value_filter_candidates[:5]
            field_context["filters"] = [
                {
                    "field": str(candidate.get("field") or ""),
                    "operator": str(candidate.get("operator") or "equals"),
                    "value": str(candidate.get("value") or ""),
                    "enabled": True,
                }
                for candidate in value_filter_candidates[:3]
                if candidate.get("field") and candidate.get("value")
            ]
        calculated_field_target = (
            build_refund_ratio_calculated_field_target(
                [str(column) for column in field_context.get("columns", []) if column],
                prompt,
            )
            if refund_analysis_enabled
            else {}
        )
        field_candidates = semantic_field_candidates or match_field_candidates(connection, prompt, only_table=only_table)
        if value_filter_candidates:
            seen_candidate_ids = {str(candidate.get("id") or "") for candidate in value_filter_candidates}
            field_candidates = [
                *[candidate for candidate in field_candidates if str(candidate.get("id") or "") not in seen_candidate_ids],
                *value_filter_candidates,
            ][:12]
        selected_field_candidate = (
            semantic_match.get("selectedFieldCandidate")
            if isinstance(semantic_match.get("selectedFieldCandidate"), dict)
            else {}
        )
        if not selected_field_candidate and field_candidates:
            selected_field_candidate = field_candidates[0]
        if not table_key and selected_field_candidate.get("tableKey"):
            selected_table = table_reference_item_by_key(connection, str(selected_field_candidate["tableKey"]))
            if selected_table:
                table_key = str(selected_table["tableKey"])
                table_context["selectedTable"] = selected_table
                table_context["selectionConfidence"] = "semantic-field"
                field_context = table_field_context(connection, table_key, prompt)
                calculated_field_target = (
                    build_refund_ratio_calculated_field_target(
                        [str(column) for column in field_context.get("columns", []) if column],
                        prompt,
                    )
                    if refund_analysis_enabled
                    else {}
                )
        if (
            table_key
            and selected_field_candidate.get("source") == "value"
            and not field_context.get("measure")
        ):
            metric_candidate = best_metric_candidate_for_table(field_candidates, table_key)
            if metric_candidate:
                field_context["measure"] = str(metric_candidate.get("field") or "")
                field_context["measureCandidate"] = metric_candidate
        if (
            table_key
            and selected_field_candidate.get("tableKey") == table_key
            and selected_field_candidate.get("field")
            and selected_field_candidate.get("source") != "value"
        ):
            selected_field_name = str(selected_field_candidate["field"])
            selected_metric_name = str(selected_field_candidate.get("metricName") or "")
            selected_aggregation = str(selected_field_candidate.get("aggregation") or "").lower()
            explicit_measure_reference = selected_field_name in prompt or (selected_metric_name and selected_metric_name in prompt)
            if selected_aggregation in {"", "count", "count_distinct"}:
                field_context["dimension"] = selected_field_name
                if field_context.get("measure") == selected_field_name:
                    field_context["measure"] = ""
                referenced_fields = list(field_context.get("referencedFields") or [])
                if selected_field_name not in referenced_fields:
                    referenced_fields.append(selected_field_name)
                field_context["referencedFields"] = referenced_fields
            elif explicit_measure_reference or not field_context.get("filters"):
                field_context["measure"] = selected_field_name
                referenced_fields = list(field_context.get("referencedFields") or [])
                if selected_field_name not in referenced_fields:
                    referenced_fields.append(selected_field_name)
                field_context["referencedFields"] = referenced_fields
            else:
                referenced_fields = list(field_context.get("referencedFields") or [])
                for filter_rule in field_context.get("filters", []):
                    field = str(filter_rule.get("field") or "")
                    if field and field not in referenced_fields:
                        referenced_fields.append(field)
                field_context["referencedFields"] = referenced_fields
        elif field_context.get("filters"):
            referenced_fields = list(field_context.get("referencedFields") or [])
            for filter_rule in field_context.get("filters", []):
                field = str(filter_rule.get("field") or "")
                if field and field not in referenced_fields:
                    referenced_fields.append(field)
            field_context["referencedFields"] = referenced_fields
        semantic_metric_candidate = best_prompt_metric_candidate(
            field_candidates,
            table_key,
            [str(column) for column in field_context.get("columns", []) if column],
            prompt,
            [str(field) for field in field_context.get("referencedFields", []) if field],
        )
        if semantic_metric_candidate:
            semantic_metric_field = str(semantic_metric_candidate.get("field") or "")
            field_context["measure"] = semantic_metric_field
            referenced_fields = list(field_context.get("referencedFields") or [])
            if semantic_metric_field and semantic_metric_field not in referenced_fields:
                referenced_fields.append(semantic_metric_field)
            field_context["referencedFields"] = referenced_fields
        if prompt_prefers_dimension_distribution(prompt) and not prompt_explicitly_mentions_measure(prompt):
            field_context["measure"] = ""
        if calculated_field_target and table_key:
            table_name = str(selected_table.get("name") or selected_table.get("tableName") or table_key)
            deterministic_field_candidates = []
            for index, field in enumerate(calculated_field_target["dependencies"]):
                deterministic_field_candidates.append(
                    {
                        "id": f"{table_key}:{field}",
                        "label": table_field_candidate_label(table_name, field),
                        "tableKey": table_key,
                        "tableName": table_name,
                        "field": field,
                        "metricName": "",
                        "aggregation": "sum",
                        "valueFormat": "currency",
                        "source": "deterministic-calculated-field",
                        "score": 995 - index,
                        "confidence": 0.995 - (index * 0.001),
                        "reason": "退款比例公式明确依赖退款金额和应付金额。",
                    }
                )
            deterministic_ids = {candidate["id"] for candidate in deterministic_field_candidates}
            field_candidates = [
                *deterministic_field_candidates,
                *[candidate for candidate in field_candidates if str(candidate.get("id") or "") not in deterministic_ids],
            ][:12]
            selected_field_candidate = deterministic_field_candidates[0]
            field_context["referencedFields"] = list(calculated_field_target["dependencies"])

        conditional_match = extract_ratio_formula_condition(
            [str(column) for column in field_context.get("columns", []) if column],
            prompt,
        )
        if conditional_match and table_key:
            retained_value_filters = [
                candidate
                for candidate in value_filter_candidates
                if (
                    str(candidate.get("tableKey") or "") == table_key
                    and str(candidate.get("field") or "") in prompt
                    and str(candidate.get("value") or "") in prompt
                    and not re.fullmatch(r"-?\d+(?:\.\d+)?", str(candidate.get("value") or "").strip())
                )
            ]
            field_context["filters"] = [
                {
                    "field": str(candidate.get("field") or ""),
                    "operator": str(candidate.get("operator") or "equals"),
                    "value": str(candidate.get("value") or ""),
                    "enabled": True,
                }
                for candidate in retained_value_filters
            ]
            if retained_value_filters:
                field_context["profileMatches"] = retained_value_filters
            else:
                field_context.pop("profileMatches", None)
            value_filter_candidates = retained_value_filters
            field_candidates = [candidate for candidate in field_candidates if candidate.get("source") != "value"]
            table_name = str(selected_table.get("name") or selected_table.get("tableName") or table_key)
            matched_fields = [
                field
                for field in [
                    str(conditional_match.get("conditionField") or ""),
                    str(conditional_match.get("leftField") or ""),
                    str(conditional_match.get("sumField") or ""),
                    str(conditional_match.get("rightField") or ""),
                    *[str(candidate.get("field") or "") for candidate in retained_value_filters],
                ]
                if field
            ]
            matched_fields = list(dict.fromkeys(matched_fields))
            deterministic_field_candidates = [
                {
                    "id": f"{table_key}:{field}",
                    "label": table_field_candidate_label(table_name, field),
                    "tableKey": table_key,
                    "tableName": table_name,
                    "field": field,
                    "metricName": "",
                    "aggregation": "count" if index == 0 else "sum",
                    "valueFormat": "percent" if "比例" in field or "率" in field else "currency" if "金额" in field else "auto",
                    "source": "deterministic-conditional-metric",
                    "score": 998 - index,
                    "confidence": 0.998 - (index * 0.001),
                    "reason": "问题明确指定了条件字段和求和字段。",
                }
                for index, field in enumerate(matched_fields)
            ]
            deterministic_ids = {candidate["id"] for candidate in deterministic_field_candidates}
            field_candidates = [
                *deterministic_field_candidates,
                *[candidate for candidate in field_candidates if str(candidate.get("id") or "") not in deterministic_ids],
            ][:12]
            if deterministic_field_candidates:
                selected_field_candidate = deterministic_field_candidates[0]
            field_context["referencedFields"] = matched_fields

        if business_scope_confirmed and selected_business_scope.get("filters"):
            confirmed_scope_filters = [
                {
                    "field": str(rule.get("field") or ""),
                    "operator": str(rule.get("operator") or "equals"),
                    "value": str(rule.get("value") or ""),
                    "enabled": True,
                }
                for rule in selected_business_scope["filters"]
                if isinstance(rule, dict) and rule.get("field") and rule.get("value")
            ]
            field_context["filters"] = confirmed_scope_filters
            field_context["profileMatches"] = [
                {
                    **rule,
                    "tableKey": str(selected_business_scope.get("tableKey") or table_key),
                    "tableName": str(selected_table.get("name") or selected_table.get("tableName") or table_key),
                    "count": int(rule.get("profileCount") or selected_business_scope.get("matchedRows") or 0),
                    "reason": "用户已在匹配对象阶段确认该业务口径。",
                }
                for rule in selected_business_scope["filters"]
                if isinstance(rule, dict) and rule.get("field") and rule.get("value")
            ]
            field_context["referencedFields"] = [rule["field"] for rule in confirmed_scope_filters]

        semantic_metric_fields = [
            str(request.get("field") or "")
            for request in semantic_metric_requests
            if str(request.get("tableKey") or table_key) == table_key and request.get("field")
        ]
        if semantic_metric_fields:
            field_context["referencedFields"] = list(dict.fromkeys([
                *[str(field) for field in field_context.get("referencedFields", []) if field],
                *semantic_metric_fields,
            ]))

        commands: list[dict[str, Any]] = []
        notes: list[str] = []
        intent = "general"
        is_dashboard_copy_request = text_has_any(prompt, ["复制", "副本", "拷贝", "copy"]) and text_has_any(prompt, ["仪表盘", "看板"])
        is_widget_copy_request = text_has_any(prompt, ["复制", "副本", "拷贝", "copy"]) and text_has_any(prompt, ["组件", "图表", "指标卡"])
        is_stale_filter_cleanup_request = text_has_any(prompt, ["失效筛选", "失效的筛选", "清除失效", "移除失效"])
        is_metric_widget_create_request = (
            text_has_any(prompt, ["创建", "新增", "添加", "增加", "生成", "制作", "做"])
            and text_has_any(prompt, ["指标卡", "指标卡片"])
        )
        requested_chart_type = requested_chart_widget_type(prompt)
        is_chart_widget_create_request = not bool(calculated_field_target) and bool(requested_chart_type) and text_has_any(
            prompt,
            ["创建", "新增", "添加", "增加", "生成", "制作", "做", "画", "绘制", "插入", "加入"],
        )
        is_dashboard_filter_clear_request = (
            text_has_any(prompt, ["清空", "清除", "移除", "删除"])
            and text_has_any(prompt, ["筛选"])
            and text_has_any(prompt, ["当前", "全局", "仪表盘", "看板", "全部", "所有"])
        )
        is_import_request = text_has_any(prompt, ["导入", "上传", "合并", "覆盖", "追加", "替换", "任务", "失败日志", "历史"])
        is_source_rename_request = text_has_any(prompt, ["重命名", "改名", "改为", "改成", "命名为"]) and text_has_any(prompt, ["数据源", "表", "数据表"])
        is_source_delete_request = text_has_any(prompt, ["删除", "移除", "删掉", "删表"]) and text_has_any(prompt, ["数据源", "数据表", "源表", "删表"])
        is_dashboard_inspect_request = text_has_any(prompt, ["检查", "查看", "看看", "有什么", "有哪些", "配置", "状态", "列表"])
        is_all_tables_request = text_has_any(prompt, ["全部数据源", "所有数据源", "全部数据表", "所有数据表", "全部表", "所有表", "每张表"])
        needs_table_context_for_dashboard = (
            text_has_any(prompt, ["推荐", "新增", "添加", "增加", "创建", "生成", "做", "制作", "可视化", "图表", "组件", "指标"])
            or is_chart_widget_create_request
        ) and not (
            is_dashboard_copy_request
            or is_widget_copy_request
            or is_dashboard_filter_clear_request
            or is_stale_filter_cleanup_request
            or is_dashboard_inspect_request
        )

        destructive = text_has_any(prompt, ["删除", "清空", "替换", "覆盖", "恢复配置", "apply-config", "remove", "replace"]) and not (
            is_stale_filter_cleanup_request or is_dashboard_filter_clear_request
        )
        if destructive:
            notes.append("需求里包含删除、替换、覆盖或恢复等高风险动作；ask 只给建议，真正执行前需要显式确认。")
            notes.append("元数据配置备份不包含业务明细数据；删除数据源或替换整表前，应先备份当前工作区业务数据库。")
            append_suggested_command(commands, "高风险操作前先校验当前配置", ["validate-config"])
            append_suggested_command(commands, "高风险操作前导出元数据配置备份", ["export-config", "exports\\abcd_config_snapshot.json"])
        if semantic_match.get("ok"):
            notes.append(f"已用 {semantic_match.get('model') or 'LLM'} 做表、字段和仪表盘语义匹配；本地规则仅作为离线兜底。")
        elif semantic_match.get("enabled"):
            notes.append(f"LLM 语义匹配暂不可用，已使用离线兜底：{semantic_match.get('error') or semantic_match.get('reason') or '未知原因'}")
        if explicit_dashboard_missing:
            notes.append(f"未找到名称包含“{'、'.join(explicit_dashboard_terms)}”的仪表盘；请先新建/重命名目标仪表盘，或从现有仪表盘中重新选择。")
        if value_filter_candidates:
            profile = value_filter_candidates[0]
            count_text = f"{profile.get('count')} 行" if profile.get("count") is not None else "多条记录"
            distinct_text = f"，该字段约 {profile.get('distinctCount')} 组取值" if profile.get("distinctCount") else ""
            notes.append(
                f"字段画像命中：{profile.get('tableName')}.{profile.get('field')} 中存在“{profile.get('value')}”（{count_text}{distinct_text}），已作为局部筛选；指标字段仍按语义或默认口径选择。"
            )
        if business_scope_candidates and not business_scope_confirmed:
            recommended_scope = business_scope_candidates[0]
            notes.append(
                f"识别到 {len(business_scope_candidates)} 个可验证的业务口径；"
                f"默认推荐“{recommended_scope.get('label')}”（置信度 {float(recommended_scope.get('confidence') or 0):.0%}），确认前不生成组件动作。"
            )
        if semantic_metric_requests:
            notes.append(f"识别到 {len(semantic_metric_requests)} 个独立指标需求，将分别生成指标卡。")

        if is_import_request:
            intent = "import"
            file_ref = extract_file_reference(prompt)
            import_search_keyword = extract_import_search_keyword(prompt, selected_table)
            if file_ref:
                append_suggested_command(commands, "先预检文件字段和已有数据表是否匹配", ["preview-import", file_ref])
            else:
                notes.append("如果要导入文件，请在下一步提供 CSV 或 Excel 工作簿路径，先运行 preview-import。")
            if table_key:
                append_suggested_command(
                    commands,
                    "查看目标表最近导入结果和失败原因",
                    ["list-import-jobs", "--table", table_key, "--limit", "20"],
                )
                append_suggested_command(
                    commands,
                    "只看目标表失败导入任务",
                    ["list-import-jobs", "--table", table_key, "--status", "failed", "--limit", "20"],
                )
                append_suggested_command(
                    commands,
                    "按关键词筛选目标表导入任务",
                    ["list-import-jobs", "--table", table_key, "--search", import_search_keyword or "<文件名/错误原因/关键词>", "--limit", "20"],
                )
                append_suggested_command(commands, "查看目标表字段和默认导入策略", ["inspect-table", table_key])
                if file_ref and text_has_any(prompt, ["合并", "覆盖"]):
                    append_suggested_command(
                        commands,
                        "确认唯一键后再执行覆盖合并",
                        ["import-file", file_ref, "--mode", "merge", "--table", table_key, "--unique-field", "<唯一键字段>", "--conflict-rule", "overwrite"],
                        writes=True,
                    )
            else:
                append_suggested_command(commands, "查看最近导入结果和失败原因", ["list-import-jobs", "--limit", "20"])
                append_suggested_command(commands, "只看失败导入任务", ["list-import-jobs", "--status", "failed", "--limit", "20"])
                append_suggested_command(commands, "按关键词筛选导入任务", ["list-import-jobs", "--search", import_search_keyword or "<文件名/错误原因/关键词>", "--limit", "20"])

        if is_source_rename_request:
            intent = "source" if intent == "general" else f"{intent}+source"
            source_ref = table_key or "<数据源名称或tableKey>"
            next_name = extract_rename_name(prompt, "<新数据源名称>")
            append_suggested_command(commands, "查看当前数据源列表", ["list-tables"])
            append_suggested_command(
                commands,
                "重命名数据源显示名",
                ["rename-source", source_ref, "--name", next_name],
                writes=True,
            )
            if not table_key:
                notes.append("没有明确识别要重命名的数据源；执行 rename-source 前请先用 list-tables 确认名称或 tableKey。")
        if is_source_delete_request:
            intent = "source" if intent == "general" else f"{intent}+source"
            source_ref = table_key or "<数据源名称或tableKey>"
            append_suggested_command(commands, "查看当前数据源列表", ["list-tables"])
            append_suggested_command(
                commands,
                "预检删除数据源会影响哪些视图、关系和组件",
                ["delete-source", source_ref],
            )
            append_suggested_command(
                commands,
                "确认后删除数据源及相关配置",
                ["delete-source", source_ref, "--yes"],
                writes=True,
                destructive=True,
            )
            if not table_key:
                notes.append("没有明确识别要删除的数据源；执行 delete-source 前请先用 list-tables 确认名称或 tableKey。")

        if (
            text_has_any(prompt, ["仪表盘", "看板", "图表", "分析图", "组件", "指标卡", "指标卡片", "推荐", "可视化"])
            or is_chart_widget_create_request
            or is_stale_filter_cleanup_request
            or is_dashboard_filter_clear_request
        ) and not is_source_delete_request:
            intent = "dashboard" if intent == "general" else f"{intent}+dashboard"
            selected_dashboard = dashboard_context.get("selectedDashboard") or {}
            if selected_dashboard:
                append_suggested_command(commands, "查看目标仪表盘和组件", ["list-dashboards", "--dashboard", selected_dashboard["key"]])
            else:
                append_suggested_command(commands, "查看现有仪表盘和组件", ["list-dashboards"])
            if is_metric_widget_create_request and not is_dashboard_copy_request and not is_widget_copy_request:
                target_dashboard = selected_dashboard.get("key") or ""
                if explicit_dashboard_missing:
                    notes.append("已识别为新增指标卡需求，但目标仪表盘不存在；不会默认写入其他看板。")
                elif table_key:
                    target_dashboard = target_dashboard or "default"
                    conditional_metric_targets = build_conditional_metric_widget_targets(field_context, prompt)
                    if conditional_match.get("normalizationError"):
                        notes.append(
                            f"比例阈值需要确认：{conditional_match['normalizationError']}；"
                            "系统未生成指标卡动作，请用 20% 或 0.2 明确输入。"
                        )
                    elif business_scope_candidates and not business_scope_confirmed:
                        notes.append("业务口径仍待选择；确认具体筛选方案后再生成指标卡草案。")
                    elif semantic_metric_requests and not conditional_metric_targets:
                        semantic_filters = [
                            rule for rule in field_context.get("filters", [])
                            if isinstance(rule, dict) and rule.get("field") and rule.get("value")
                        ]
                        added = append_semantic_metric_widget_commands(
                            commands,
                            semantic_metric_requests,
                            target_dashboard,
                            table_key,
                            semantic_filters,
                        )
                        if added:
                            notes.append(f"已按确认口径生成 {added} 张独立指标卡草案，并保留相同筛选范围。")
                    elif conditional_metric_targets:
                        conditional_filters = [
                            filter_rule
                            for filter_rule in field_context.get("filters", [])
                            if isinstance(filter_rule, dict) and filter_rule.get("field") and filter_rule.get("value")
                        ]
                        conditional_filter_parts = [
                            part
                            for filter_rule in conditional_filters
                            for part in ["--filter", filter_cli_arg(filter_rule)]
                        ]
                        for metric_target in conditional_metric_targets:
                            metric_title = str(metric_target["title"])
                            metric_formula_text = str(metric_target["metricFormulaText"])
                            metric_formula_name = str(metric_target["metricFormulaName"])
                            append_suggested_command(
                                commands,
                                f"新增指标卡：{metric_title}",
                                [
                                    "add-widget",
                                    "--dashboard",
                                    target_dashboard,
                                    "--type",
                                    "metric",
                                    "--table",
                                    table_key,
                                    "--title",
                                    metric_title,
                                    "--metric-formula",
                                    metric_formula_text,
                                    "--metric-name",
                                    metric_formula_name,
                                    "--value-format",
                                    metric_target["valueFormat"],
                                    "--decimal-places",
                                    metric_target.get("decimalPlaces", 0),
                                    *conditional_filter_parts,
                                ],
                                writes=True,
                                action={
                                    "kind": "insert-widget",
                                    "dashboardKey": target_dashboard,
                                    "widgetType": "metric",
                                    "tableKey": table_key,
                                    "title": metric_title,
                                    "aggregation": "count",
                                    "valueFormat": metric_target["valueFormat"],
                                    "decimalPlaces": metric_target.get("decimalPlaces", 0),
                                    "metricFormulaText": metric_formula_text,
                                    "metricFormulaName": metric_formula_name,
                                    "metricFormulaDraftPrompt": prompt,
                                    "filters": conditional_filters,
                                },
                            )
                        notes.append(
                            f"已识别字段间公式条件：{conditional_metric_targets[0].get('conditionLabel')}；指标卡将使用自定义聚合公式，并保存问题中的明确筛选条件。"
                        )
                    else:
                        metric_target = match_metric_widget_target(connection, table_key, field_context, prompt)
                        if metric_target:
                            metric_title = str(metric_target["title"])
                            metric_field = str(metric_target.get("field") or "")
                            metric_filters = [
                                filter_rule
                                for filter_rule in metric_target.get("filters", [])
                                if isinstance(filter_rule, dict) and filter_rule.get("field") and filter_rule.get("value")
                            ]
                            metric_filter_parts = [
                                part
                                for filter_rule in metric_filters
                                for part in ["--filter", filter_cli_arg(filter_rule)]
                            ]
                            metric_parts: list[Any] = [
                                "add-widget",
                                "--dashboard",
                                target_dashboard,
                                "--type",
                                "metric",
                                "--table",
                                table_key,
                                "--title",
                                metric_title,
                            ]
                            if metric_field:
                                metric_parts.extend(["--measure", metric_field])
                            metric_parts.extend(
                                [
                                    "--agg",
                                    metric_target["aggregation"],
                                    "--value-format",
                                    metric_target["valueFormat"],
                                    *metric_filter_parts,
                                ]
                            )
                            metric_action = {
                                "kind": "insert-widget",
                                "dashboardKey": target_dashboard,
                                "widgetType": "metric",
                                "tableKey": table_key,
                                "title": metric_title,
                                "aggregation": metric_target["aggregation"],
                                "valueFormat": metric_target["valueFormat"],
                                "filters": metric_filters,
                            }
                            if metric_field:
                                metric_action["measure"] = metric_field
                            append_suggested_command(
                                commands,
                                f"新增指标卡：{metric_title}",
                                metric_parts,
                                writes=True,
                                action=metric_action,
                            )
                        else:
                            notes.append("已识别为新增指标卡需求，但没有从文字中匹配到明确字段或指标口径；请补充要显示的字段名。")
                else:
                    notes.append("已识别为新增指标卡需求，但没有明确数据源；请在匹配对象里选择数据表。")
            if (
                is_chart_widget_create_request
                and not is_metric_widget_create_request
                and not is_dashboard_copy_request
                and not is_widget_copy_request
            ):
                target_dashboard = selected_dashboard.get("key") or ""
                if explicit_dashboard_missing:
                    notes.append("已识别为新增图表需求，但目标仪表盘不存在；不会默认写入其他看板。")
                elif not target_dashboard:
                    notes.append("已识别为新增图表需求，但还没有明确目标仪表盘；请先在匹配对象里选择仪表盘。")
                elif not table_key:
                    notes.append("已识别为新增图表需求，但没有明确数据源；请在匹配对象里选择数据表。")
                else:
                    chart_columns = [
                        str(column)
                        for column in field_context.get("columns", [])
                        if column and str(column) != "id"
                    ]
                    if not chart_columns:
                        chart_columns = table_data_columns(connection, table_key)
                    chart_target = build_chart_widget_target(
                        table_key,
                        chart_columns,
                        field_context,
                        field_candidates,
                        selected_field_candidate,
                        requested_chart_type,
                        prompt,
                        connection=connection,
                    )
                    if not chart_target:
                        notes.append("已识别为新增图表需求，但没有匹配到该图表需要的维度或指标字段；请补充字段口径。")
                    else:
                        effective_chart_type = str(chart_target.get("widgetType") or requested_chart_type)
                        capability_fallback = chart_target.get("capabilityFallback") if isinstance(chart_target.get("capabilityFallback"), dict) else {}
                        if capability_fallback:
                            notes.append(
                                f"图表能力降级：{capability_fallback.get('from')} -> {capability_fallback.get('to')}；"
                                f"{'；'.join(str(reason) for reason in capability_fallback.get('reasons') or [])}。"
                            )
                        chart_title = str(chart_target["title"])
                        chart_parts = [
                            "add-widget",
                            "--dashboard",
                            target_dashboard,
                            "--type",
                            effective_chart_type,
                            "--table",
                            table_key,
                            "--title",
                            chart_title,
                            "--agg",
                            chart_target["aggregation"],
                            "--value-format",
                            chart_target["valueFormat"],
                        ]
                        if chart_target.get("dimension"):
                            chart_parts.extend(["--dimension", chart_target["dimension"]])
                        if chart_target.get("secondaryDimension"):
                            chart_parts.extend(["--secondary-dimension", chart_target["secondaryDimension"]])
                        if chart_target.get("measure"):
                            chart_parts.extend(["--measure", chart_target["measure"]])
                        if chart_target.get("secondaryMeasure"):
                            chart_parts.extend([
                                "--secondary-measure", chart_target["secondaryMeasure"],
                                "--secondary-agg", chart_target.get("secondaryAggregation", "sum"),
                            ])
                        if effective_chart_type == "histogram":
                            chart_parts.extend(["--histogram-bins", str(chart_target.get("histogramBins", 12))])
                        if effective_chart_type in {"bar", "stacked-bar"}:
                            chart_parts.extend([
                                "--bar-orientation",
                                str(chart_target.get("barOrientation") or "vertical"),
                                "--ranking-mode",
                                str(chart_target.get("rankingMode") or "standard"),
                            ])
                        for filter_rule in chart_target.get("filters", []):
                            if isinstance(filter_rule, dict) and filter_rule.get("enabled", True):
                                chart_parts.extend(["--filter", filter_cli_arg(filter_rule)])
                        chart_action: dict[str, Any] = {
                            "kind": "insert-widget",
                            "dashboardKey": target_dashboard,
                            **chart_target,
                        }
                        if effective_chart_type == "pie":
                            chart_parts.extend(["--show-data-label", "--pie-shape", "pie"])
                        append_suggested_command(
                            commands,
                            f"插入图表组件：{chart_title}",
                            chart_parts,
                            writes=True,
                            action=chart_action,
                        )
            if is_dashboard_filter_clear_request and not is_stale_filter_cleanup_request:
                source_dashboard = selected_dashboard.get("key") or "default"
                scope = "all" if text_has_any(prompt, ["全部", "所有"]) else "applicable"
                append_suggested_command(commands, "先查看全局筛选当前有效/失效状态", ["list-filters", "--dashboard", source_dashboard])
                append_suggested_command(
                    commands,
                    "清空仪表盘全局筛选",
                    ["clear-filters", "--dashboard", source_dashboard, "--scope", scope, "--yes"],
                    writes=True,
                )
                if not selected_dashboard:
                    notes.append("没有明确识别仪表盘；默认建议处理 default 仪表盘，执行前可用 list-dashboards 确认。")
            if is_stale_filter_cleanup_request:
                source_dashboard = selected_dashboard.get("key") or "default"
                append_suggested_command(commands, "先查看全局筛选当前有效/失效状态", ["list-filters", "--dashboard", source_dashboard])
                append_suggested_command(
                    commands,
                    "清除当前看板组件数据源范围内已经失效的全局筛选",
                    ["remove-stale-filters", "--dashboard", source_dashboard, "--yes"],
                    writes=True,
                )
                if not selected_dashboard:
                    notes.append("没有明确识别仪表盘；默认建议处理 default 仪表盘，执行前可用 list-dashboards 确认。")
            if is_dashboard_copy_request:
                source_dashboard = selected_dashboard.get("key") or "<源仪表盘ID>"
                copied_name = extract_dashboard_copy_name(prompt, selected_dashboard.get("name", ""))
                append_suggested_command(
                    commands,
                    "复制现有仪表盘作为新看板",
                    ["copy-dashboard", source_dashboard, "--name", copied_name],
                    writes=True,
                )
                if not selected_dashboard:
                    notes.append("没有明确识别源仪表盘；执行 copy-dashboard 前请先用 list-dashboards 确认源仪表盘 ID。")
            if is_widget_copy_request and not is_dashboard_copy_request:
                append_suggested_command(
                    commands,
                    "复制一个现有仪表盘组件",
                    ["copy-widget", "<组件ID>", "--title", "<新组件标题>"],
                    writes=True,
                )
                notes.append("复制组件前请先用 list-dashboards 找到源组件 ID；如果不想带原组件局部筛选，加 --clear-filters。")
            if is_all_tables_request and needs_table_context_for_dashboard:
                append_suggested_command(commands, "先列出全部可用数据源", ["list-tables"])
                append_suggested_command(commands, "一次性推荐全部数据源的看板组件", ["recommend-widgets", "--all", "--limit", "4"])
            elif table_key and not is_dashboard_filter_clear_request and (needs_table_context_for_dashboard or text_has_any(prompt, ["推荐"])):
                append_suggested_command(commands, "根据当前表字段推荐适合的看板组件", ["recommend-widgets", "--table", table_key, "--limit", "8"])
                if explicit_dashboard_missing:
                    pass
                elif (
                    not is_chart_widget_create_request
                    and not is_metric_widget_create_request
                    and text_has_any(prompt, ["生成", "创建", "新增", "添加", "增加", "制作", "做"])
                ):
                    target_dashboard = selected_dashboard.get("key") or "default"
                    append_suggested_command(
                        commands,
                        "预览批量加入推荐组件计划",
                        ["add-recommended-widgets", "--dashboard", target_dashboard, "--table", table_key, "--limit", "4"],
                    )
                    append_suggested_command(
                        commands,
                        "确认后批量加入推荐组件",
                        ["add-recommended-widgets", "--dashboard", target_dashboard, "--table", table_key, "--limit", "4", "--yes"],
                        writes=True,
                    )
            elif needs_table_context_for_dashboard:
                append_suggested_command(commands, "先列出可用数据源，选择要做看板的表", ["list-tables"])

        if (
            text_has_any(prompt, ["分析", "统计", "汇总", "排行", "趋势", "筛选", "查询"])
            and not is_stale_filter_cleanup_request
            and not is_dashboard_filter_clear_request
            and not is_source_delete_request
            and not is_import_request
            and not is_all_tables_request
        ):
            intent = "analysis" if intent == "general" else f"{intent}+analysis"
            if table_key:
                append_suggested_command(commands, "确认字段、视图和导入策略", ["inspect-table", table_key])
                if text_has_any(prompt, ["趋势", "按月", "月度", "月份", "时间", "日期"]) and not field_context.get("dateField"):
                    notes.append("需求像是要按时间趋势分析，但目标表没有识别到日期/时间字段；请先确认字段或导入包含日期字段的数据。")
                else:
                    conditional_metric_targets = build_conditional_metric_widget_targets(field_context, prompt)
                    if conditional_metric_targets:
                        conditional_query_filter_parts = [
                            part
                            for filter_rule in field_context.get("filters", [])
                            if isinstance(filter_rule, dict) and filter_rule.get("field") and filter_rule.get("value")
                            for part in ["--filter", filter_cli_arg(filter_rule)]
                        ]
                        for metric_target in conditional_metric_targets:
                            append_suggested_command(
                                commands,
                                f"预览指标口径：{metric_target['title']}",
                                [
                                    "query-table",
                                    "--table",
                                    table_key,
                                    "--mode",
                                    "aggregate",
                                    "--metric-formula",
                                    metric_target["metricFormulaText"],
                                    "--metric-name",
                                    metric_target["metricFormulaName"],
                                    *conditional_query_filter_parts,
                                ],
                            )
                    else:
                        append_suggested_command(commands, "执行一条安全聚合查询草案", build_query_suggestion_parts(table_key, field_context, prompt))
            else:
                append_suggested_command(commands, "先列出数据表，再指定要分析的表名", ["list-tables"])

        if text_has_any(prompt, ["关系", "关联", "连线", "join", "lookup", "跨表"]):
            intent = "relationship" if intent == "general" else f"{intent}+relationship"
            append_suggested_command(commands, "查看已配置的数据源关系", ["list-relationships"])
            append_suggested_command(commands, "根据字段语义和样本值推荐可关联的表字段", ["recommend-relationships", "--limit", "20"])
            append_suggested_command(commands, "先列出数据表，确认左右表", ["list-tables"])
            notes.append("跨表关系需要明确左右表和字段映射，例如：--map 子订单号:子订单编号。")

        if text_has_any(prompt, ["连接器", "聚水潭", "erp", "api", "接口", "外部数据源"]) or (
            text_has_any(prompt, ["同步"]) and not text_has_any(prompt, ["看板", "仪表盘"])
        ):
            intent = "connector" if intent == "general" else f"{intent}+connector"
            append_suggested_command(commands, "查看已配置的外部连接器", ["list-connectors"])
            append_suggested_command(commands, "执行已配置的文件连接器同步", ["sync-connector", "<连接器ID>", "--yes"], writes=True)
            if text_has_any(prompt, ["文件", "csv", "xlsx", "本地"]):
                append_suggested_command(
                    commands,
                    "创建一个本地文件连接器草稿",
                    [
                        "save-connector",
                        "--id",
                        "local_file_sync",
                        "--name",
                        "本地文件同步",
                        "--type",
                        "file",
                        "--provider",
                        "local",
                        "--status",
                        "draft",
                        "--endpoint",
                        "<CSV或XLSX路径>",
                        "--import-mode",
                        "auto",
                        "--schedule",
                        '{"mode":"manual"}',
                    ],
                    writes=True,
                )
            if text_has_any(prompt, ["聚水潭", "erp"]):
                append_suggested_command(
                    commands,
                    "创建一个聚水潭 ERP 连接器草稿",
                    [
                        "save-connector",
                        "--id",
                        "jushuitan_erp",
                        "--name",
                        "聚水潭 ERP",
                        "--type",
                        "erp",
                        "--provider",
                        "jushuitan",
                        "--status",
                        "draft",
                        "--config",
                        '{"endpoint":"","appKey":"","secretRef":""}',
                        "--schedule",
                        '{"mode":"manual"}',
                    ],
                    writes=True,
                )
            notes.append("当前已支持 file 文件连接器同步；ERP/API/database 真实同步执行器仍需要后续按提供方 API 接入。")

        if text_has_any(prompt, ["状态", "巡检", "体检", "健康", "进度", "完成", "还缺", "缺什么"]):
            intent = "status" if intent == "general" else f"{intent}+status"
            append_suggested_command(commands, "一键巡检当前数据源、视图、仪表盘、导入任务和配置健康", ["status"])

        if text_has_any(prompt, ["质量检查", "上线前", "上线检查", "发版", "交付", "验收", "预检", "回归", "视觉检查"]):
            intent = "quality" if intent == "general" else f"{intent}+quality"
            append_external_command(
                commands,
                "预览本轮应该执行的质量检查层级",
                "powershell -ExecutionPolicy Bypass -File .\\scripts\\run_preflight_checks.ps1 -PlanOnly",
            )
            append_external_command(
                commands,
                "执行本轮自动预检",
                "powershell -ExecutionPolicy Bypass -File .\\scripts\\run_preflight_checks.ps1",
                writes=True,
            )
            notes.append("上线前或交付前建议先跑预检脚本；它会根据当前改动选择只读、前端、固定回归、视觉或完整检查层级。")

        if text_has_any(prompt, ["配置", "备份", "恢复", "配置代码", "元数据", "校验", "健康"]):
            intent = "config" if intent == "general" else f"{intent}+config"
            append_suggested_command(commands, "校验当前配置引用是否完整", ["validate-config"])
            append_suggested_command(commands, "导出一份元数据配置备份", ["export-config", "exports\\abcd_config_snapshot.json"])

        explicitly_allows_duplicate_widget = is_widget_copy_request or text_has_any(
            prompt,
            ["再建一个", "再做一个", "再加一个", "重复创建", "重复新增", "保留重复"],
        )
        if not explicitly_allows_duplicate_widget:
            replace_duplicate_agent_widget_actions(connection, commands, notes)

        if not commands:
            append_suggested_command(commands, "列出当前数据源", ["list-tables"])
            append_suggested_command(commands, "查看现有仪表盘和组件", ["list-dashboards"])
            append_suggested_command(commands, "查看最近导入任务", ["list-import-jobs", "--limit", "10"])
            notes.append("没有识别到明确动作，先从数据源、仪表盘和导入任务三类资产开始检查。")

        if table_context["selectionConfidence"] == "ambiguous":
            notes.append("需求里匹配到多张表，请用表名或 table_xx 明确目标数据源。")
        if dashboard_context["selectionConfidence"] == "ambiguous":
            notes.append("需求里匹配到多个仪表盘候选，请在匹配对象里选择目标看板后重新生成计划。")
        elif (
            table_context["selectionConfidence"] == "missing"
            and len(table_context["tables"]) > 1
            and not is_dashboard_copy_request
            and not is_dashboard_inspect_request
            and not is_stale_filter_cleanup_request
            and not is_dashboard_filter_clear_request
            and not is_source_delete_request
            and not is_widget_copy_request
            and not is_all_tables_request
            and not dashboard_context.get("selectedDashboard")
        ):
            notes.append("当前有多张数据表，ask 没有自动选择目标表；建议在需求里写清表名。")
        elif table_context["selectionConfidence"] == "only-table":
            notes.append("当前只有一张可用表，ask 已把它作为默认目标。")

        selected_dashboard = dashboard_context.get("selectedDashboard", {})
        is_sku_refund_rate_match = bool(relationship_match and relationship_match.get("analysisKind") == "sku-refund-ranking")
        calculated_field_match_confirmed = bool(
            calculated_field_target
            and ("数据口径：" in prompt or "目标数据表：" in prompt)
        )
        if calculated_field_target:
            intent = "calculated-field"
            commands = []
            if calculated_field_match_confirmed:
                existing_field = next(
                    (
                        field
                        for field in list_calculated_fields(connection, table_key, enabled_only=False)
                        if str(field.get("name") or "") == str(calculated_field_target["name"])
                    ),
                    {},
                )
                append_suggested_command(
                    commands,
                    f"保存附加字段：{calculated_field_target['name']}",
                    [
                        "add-calculated-field",
                        "--table",
                        table_key,
                        "--name",
                        calculated_field_target["name"],
                        "--formula",
                        calculated_field_target["formulaText"],
                        "--value-type",
                        calculated_field_target["valueType"],
                        "--value-format",
                        "percent",
                        "--origin",
                        "agent",
                        "--agent-managed",
                    ],
                    writes=True,
                    action={
                        "kind": "save-calculated-field",
                        "fieldKey": str(existing_field.get("fieldKey") or ""),
                        "tableKey": table_key,
                        "name": calculated_field_target["name"],
                        "label": calculated_field_target["label"],
                        "formulaText": calculated_field_target["formulaText"],
                        "valueType": calculated_field_target["valueType"],
                        "format": calculated_field_target["format"],
                        "dependencies": calculated_field_target["dependencies"],
                        "createdBy": "agent",
                        "agentManaged": True,
                        "enabled": True,
                        "domainEnhancementSource": calculated_field_target.get("domainEnhancementSource", {}),
                    },
                )
                notes = [
                    f"退款比例按 {calculated_field_target['numerator']} / {calculated_field_target['denominator']} 计算。",
                    "底层保存 0 到 1 的比例值，前端按百分比显示；应付金额为 0 时返回空值。",
                    "只新增附加字段元数据，不向售后单物理表写入新列。",
                ]
            else:
                notes = [
                    "已识别为售后单附加字段；确认前不会生成写入动作。",
                    f"公式依赖：{calculated_field_target['numerator']}、{calculated_field_target['denominator']}。",
                    "请确认两个字段后再保存，原始售后单不会被修改。",
                ]
        elif relationship_match:
            intent = "relationship+dashboard+analysis"
            if relationship_match_confirmed:
                target_dashboard_key = str(selected_dashboard.get("key") or "").strip()
                commands = build_domain_relationship_commands(connection, relationship_match, target_dashboard_key or "default")
                notes = (
                    [
                        "退款率口径：退款成功且三字段匹配的订单行数 / 该 SKU 全部订单行数。",
                        "SKU 使用订单.商家编码，空 SKU 不进入排行榜；结果按退款率降序取前 10。",
                        "售后状态包含退款成功的限定在右表预聚合之前执行，订单原始表不会被修改。",
                    ]
                    if is_sku_refund_rate_match
                    else [
                        "三组字段必须同时相等；任一字段为空或不同都不会匹配。",
                        "售后状态包含退款成功的限定在右表预聚合之前执行，订单原始表不会被回填或修改。",
                        "三张退款总额卡直接查询售后单，以保留无法映射到订单的退款；跨表条形图只展示可归因到订单流量体裁的部分。",
                    ]
                )
            else:
                commands = []
                notes = (
                    [
                        "已识别 SKU 退款率需要复用订单与退款成功售后的三字段复合关系；确认前不会生成组件动作。",
                        "默认 SKU 口径为订单.商家编码，退款率分母为该 SKU 全部订单行数。",
                    ]
                    if is_sku_refund_rate_match
                    else [
                        "已识别三字段复合关系草案；确认匹配对象后才会生成保存关系和看板组件动作。",
                        "订单为左表，售后单为右表；空键不匹配，未匹配退款按 0。",
                    ]
                )
        primary_selection_confidence = (
            dashboard_context["selectionConfidence"]
            if selected_dashboard and not selected_table
            else table_context["selectionConfidence"]
        )
        semantic_plan_applicable = bool(
            relationship_match
            or calculated_field_target
            or any(is_semantic_data_action(command) for command in commands)
        )
        semantic_plan_field_pool = candidates() if semantic_plan_applicable else []
        semantic_plan_explicit_bindings: list[dict[str, Any]] = []
        semantic_plan_root_table_key = table_key
        if relationship_match:
            left_table_key = str(relationship_match.get("leftTable", {}).get("tableKey") or "")
            right_table_key = str(relationship_match.get("rightTable", {}).get("tableKey") or "")
            semantic_plan_root_table_key = left_table_key or table_key
            explicit_ids = {
                (left_table_key, str(mapping.get("leftField") or ""))
                for mapping in relationship_match.get("fieldMappings", [])
                if isinstance(mapping, dict)
            } | {
                (right_table_key, str(mapping.get("rightField") or ""))
                for mapping in relationship_match.get("fieldMappings", [])
                if isinstance(mapping, dict)
            }
            semantic_plan_explicit_bindings = [
                candidate
                for candidate in semantic_plan_field_pool
                if (str(candidate.get("tableKey") or ""), str(candidate.get("field") or "")) in explicit_ids
            ]
        elif calculated_field_target:
            dependency_fields = set(calculated_field_target.get("dependencies") or [])
            semantic_plan_explicit_bindings = [
                candidate
                for candidate in semantic_plan_field_pool
                if str(candidate.get("tableKey") or "") == table_key
                and str(candidate.get("field") or "") in dependency_fields
            ]
        elif business_scope_confirmed and semantic_metric_requests:
            confirmed_fields = set(semantic_metric_fields) | {
                str(rule.get("field") or "")
                for rule in field_context.get("filters", [])
                if isinstance(rule, dict) and rule.get("field")
            }
            semantic_plan_explicit_bindings = [
                candidate
                for candidate in semantic_plan_field_pool
                if str(candidate.get("tableKey") or "") == table_key
                and str(candidate.get("field") or "") in confirmed_fields
            ]
        analysis_intent_detected = detect_analysis_intent(
            semantic_plan_applicable=semantic_plan_applicable,
            semantic_metric_requests=semantic_metric_requests,
            metric_widget_request=is_metric_widget_create_request,
            chart_widget_request=is_chart_widget_create_request,
        )
        semantic_query_plan = (
            build_semantic_query_plan(
                prompt,
                semantic_plan_field_pool,
                [candidate for candidate in field_candidates if isinstance(candidate, dict)],
                load_relationships(connection),
                [],
                selected_table_key=semantic_plan_root_table_key,
                explicit_bindings=semantic_plan_explicit_bindings,
            )
            if semantic_plan_applicable
            else None
        )
        commands, blocked_semantic_actions = apply_semantic_action_gate(commands, semantic_query_plan)
        if blocked_semantic_actions:
            notes.append(
                f"语义校验未通过，已暂停 {len(blocked_semantic_actions)} 个数据分析动作；"
                "系统检查、页面导航和关系修复动作不受影响。"
            )
        analysis_confirmed = analysis_definition_confirmed(prompt)
        if semantic_plan_applicable and not analysis_confirmed:
            deferred_semantic_actions = [command for command in commands if is_semantic_data_action(command)]
            commands = [command for command in commands if not is_semantic_data_action(command)]
            if deferred_semantic_actions:
                notes.append(
                    f"匹配对象尚未确认，已暂缓 {len(deferred_semantic_actions)} 个数据分析写入动作；"
                    "确认数据表、字段和目标看板后再生成最终口径。"
                )
        analysis_definition: dict[str, Any] | None = None
        analysis_receipt: dict[str, Any] | None = None
        if semantic_plan_applicable and analysis_confirmed:
            workspace_info = workspace_info or {}
            if not isinstance(workspace_info, dict):
                workspace_info = {}
            domain_recipe_provenance = (
                calculated_field_target.get("domainEnhancementSource")
                if isinstance(calculated_field_target.get("domainEnhancementSource"), dict)
                else relationship_match.get("domainEnhancementSource")
                if isinstance(relationship_match, dict) and isinstance(relationship_match.get("domainEnhancementSource"), dict)
                else {}
            )
            analysis_definition = compile_analysis_definition(
                question=prompt,
                commands=commands,
                semantic_query_plan=semantic_query_plan,
                selected_table=selected_table,
                selected_dashboard=selected_dashboard,
                relationship_match=relationship_match,
                condition_match=conditional_match,
                confirmed=True,
                user_workspace_key=str(workspace_info.get("userWorkspaceKey") or DEFAULT_USER_WORKSPACE_KEY),
                workspace_key=str(workspace_info.get("key") or workspace_info.get("workspaceKey") or workspace_key or DEFAULT_WORKSPACE_KEY),
                provenance=domain_recipe_provenance,
            )
            if analysis_definition.get("status") == "ready":
                analysis_receipt = build_analysis_receipt(analysis_definition, status="validated")
            commands = attach_analysis_context_to_commands(commands, analysis_definition, analysis_receipt)
        commands = normalize_recommended_commands(commands)
        business_context = build_agent_business_context(
            connection,
            prompt,
            table_context,
            dashboard_context,
            field_context,
        )
        payload = {
            "question": prompt,
            "intent": intent,
            "matched": {
                "table": selected_table,
                "dashboard": selected_dashboard,
                "selectionConfidence": primary_selection_confidence,
                "tableSelectionConfidence": table_context["selectionConfidence"],
                "dashboardSelectionConfidence": dashboard_context["selectionConfidence"],
                "allTables": is_all_tables_request,
                "referencedFields": field_context.get("referencedFields", []),
                "dashboardCandidates": dashboard_context.get("matchedDashboards", []),
                "tableCandidates": table_context.get("matchedTables", []),
                "fieldCandidates": field_candidates,
                "profileMatches": field_context.get("profileMatches", []),
                "selectedBusinessScope": selected_business_scope,
                "businessScopeCandidates": business_scope_candidates,
                "metricRequests": semantic_metric_requests,
                "semanticMatch": {
                    "enabled": bool(semantic_match.get("enabled")),
                    "ok": bool(semantic_match.get("ok")),
                    "model": semantic_match.get("model", ""),
                    "error": semantic_match.get("error", ""),
                },
                "relationshipMatch": relationship_match,
            },
            "recommendedCommands": commands,
            "notes": notes,
            "requiresConfirmation": (
                any(command["requiresConfirmation"] for command in commands)
                or destructive
                or (analysis_intent_detected and not analysis_confirmed)
            ),
            "availableTables": table_context["tables"],
            "semanticQueryPlan": semantic_query_plan,
            "analysisDefinition": analysis_definition,
            "analysisReceipt": analysis_receipt,
            "businessContext": business_context,
            "businessContextReceipt": business_context["receipt"],
            "llmPlan": (
                build_unconfirmed_analysis_llm_plan()
                if analysis_intent_detected and not analysis_confirmed
                else build_semantic_gate_llm_plan(semantic_query_plan)
                if semantic_query_plan and not semantic_query_plan.get("autoExecutable")
                else
                {
                    "enabled": True,
                    "ok": True,
                    "provider": "local",
                    "model": "deterministic-calculated-field",
                    "plan": {
                        "summary": (
                            f"已生成附加字段“{calculated_field_target['name']}”草案，确认后可保存"
                            if calculated_field_match_confirmed
                            else "已识别附加字段，请先确认数据表和两个依赖字段"
                        ),
                        "analysisPlan": (
                            [
                                f"读取 {calculated_field_target['numerator']} 作为分子",
                                f"读取 {calculated_field_target['denominator']} 作为分母，并安全处理 0 值",
                                f"保存附加字段“{calculated_field_target['name']}”，按百分比显示",
                            ]
                            if calculated_field_match_confirmed
                            else []
                        ),
                        "suggestedCharts": [],
                        "safeCommands": [],
                        "needsClarification": not calculated_field_match_confirmed,
                        "risks": ["附加字段只写入元数据，不修改售后单原始明细；分母为 0 时结果为空。"],
                    },
                    "usage": {},
                }
                if calculated_field_target
                else
                {
                    "enabled": True,
                    "ok": True,
                    "provider": "local",
                    "model": "deterministic-composite-relationship",
                    "plan": {
                        "summary": (
                            "SKU 退款率口径已确认，已生成 Top 10 排行榜草案"
                            if is_sku_refund_rate_match and relationship_match_confirmed
                            else "已识别 SKU 退款率复合口径，请先确认匹配对象"
                            if is_sku_refund_rate_match
                            else "复合关系对象已确认，已生成安全执行草案"
                            if relationship_match_confirmed
                            else "已识别复合关系，请先确认两张表、三组映射和退款成功限定"
                        ),
                        "analysisPlan": (
                            [
                                "按订单.商家编码作为 SKU 分组",
                                "用退款成功匹配订单行数除以全部订单行数",
                                "按退款率降序创建前十名横向排行榜",
                            ]
                            if is_sku_refund_rate_match and relationship_match_confirmed
                            else [
                                "保存三字段 AND 关系及右表限定",
                                "按复合键预聚合三项退款金额",
                                "创建三张售后直查指标卡和一张订单维度归因图",
                            ] if relationship_match_confirmed else []
                        ),
                        "suggestedCharts": (
                            [{"title": "SKU退款率前十名", "why": "按退款成功订单行占比识别高退款 SKU"}]
                            if is_sku_refund_rate_match and relationship_match_confirmed
                            else [] if not relationship_match_confirmed else [
                                {"title": "三项退款成功金额", "why": "与售后单直接口径对账"},
                                {"title": "按流量体裁统计退款成功商品退款额", "why": "验证订单维度可以分析退款"},
                            ]
                        ),
                        "safeCommands": [],
                        "needsClarification": not relationship_match_confirmed,
                        "risks": (
                            ["无法按三字段映射到订单的退款不会进入 SKU 退款率分子。"]
                            if is_sku_refund_rate_match
                            else ["无法映射到订单的售后不会进入跨表归因图，但仍保留在三张售后直查指标卡中。"]
                        ),
                    },
                    "usage": {},
                }
                if relationship_match
                else build_llm_ask_plan(
                    connection,
                    prompt,
                    table_context,
                    dashboard_context,
                    field_context,
                    commands,
                    semantic_query_plan,
                    business_context,
                    analysis_definition,
                    meter=meter, simple=plain_request,
                )
            ),
        }
        payload["efficiency"] = meter.report(profiles)
    return payload


__all__ = [
    "AnalysisPlannerError",
    "build_analysis_plan",
]

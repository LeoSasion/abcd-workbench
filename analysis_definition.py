from __future__ import annotations

import math
import re
import uuid
from copy import deepcopy
from typing import Any, Iterable, Mapping

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from semantic_units import UNIT_LABELS, infer_field_unit, infer_formula_unit, validate_formula_units


ANALYSIS_DEFINITION_SCHEMA = "abcd-analysis-definition/v1"
ANALYSIS_RECEIPT_SCHEMA = "abcd-analysis-receipt/v1"
SERVER_ANALYSIS_RECEIPT_ORIGIN = "abcd.dashboard-server.analysis-reconciliation/v1"
CONFIRMATION_MARKERS = ("数据口径：", "目标数据表：", "关系口径确认：", "业务口径确认：")

_NON_SEMANTIC_DEFINITION_KEYS = frozenset(
    {
        "definitionKey",
        "definitionDigest",
        "createdAt",
        "updatedAt",
        "receiptKey",
        "analysisReceipt",
        "analysisReceiptKey",
    }
)
_ACTION_KINDS = frozenset({"insert-widget", "save-calculated-field", "save-relationship"})
_OPERATOR_NAMES = {
    "<": "lt",
    "<=": "lte",
    ">": "gt",
    ">=": "gte",
    "=": "equals",
    "==": "equals",
    "eq": "equals",
    "not_equals": "not-equals",
    "notEquals": "not-equals",
}


def analysis_definition_confirmed(question: str) -> bool:
    return any(marker in str(question or "") for marker in CONFIRMATION_MARKERS)


def original_question(question: str) -> str:
    return re.split(r"；(?:目标仪表盘|数据口径|目标数据表|关系口径确认|业务口径确认)：", str(question or ""), 1)[0].strip()


def _canonicalize(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _canonicalize(item)
            for key, item in sorted(value.items(), key=lambda entry: str(entry[0]))
            if str(key) not in _NON_SEMANTIC_DEFINITION_KEYS
        }
    if isinstance(value, list):
        normalized = [_canonicalize(item) for item in value]
        if all(isinstance(item, Mapping) for item in normalized):
            return sorted(
                normalized,
                key=lambda item: compact_sorted_json(item, default=str),
            )
        return normalized
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def canonical_definition_payload(definition: Mapping[str, Any]) -> dict[str, Any]:
    return _canonicalize(definition)


def build_definition_digest(definition: Mapping[str, Any]) -> str:
    digest = sha256_compact_sorted_json(canonical_definition_payload(definition), default=str)
    return f"sha256:{digest}"


def _field_reference(table_key: str, field: str, *, source: str = "physical-field") -> dict[str, str]:
    return {"tableKey": str(table_key or ""), "field": str(field or ""), "source": source}


def _dedupe_records(records: Iterable[Mapping[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    for record in records:
        item = dict(record)
        signature = tuple(str(item.get(key) or "") for key in keys)
        if not any(signature) or signature in seen:
            continue
        seen.add(signature)
        result.append(item)
    return result


def _formula_fields(formula: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\[([^\]]+)\]", str(formula or ""))))


def _metric_formula(action: Mapping[str, Any]) -> str:
    formula = str(action.get("metricFormulaText") or action.get("formulaText") or "").strip()
    if formula:
        return formula
    aggregation = str(action.get("aggregation") or "count").lower().replace("-", "_")
    measure = str(action.get("measure") or "").strip()
    if aggregation in {"count", "record_count"} and not measure:
        return "COUNT(*)"
    if measure:
        function_name = {
            "count_distinct": "COUNT_DISTINCT",
            "avg": "AVG",
            "min": "MIN",
            "max": "MAX",
            "count": "COUNT",
        }.get(aggregation, "SUM")
        return f"{function_name}([{measure}])"
    relationship = action.get("relationship") if isinstance(action.get("relationship"), Mapping) else {}
    if relationship:
        return f"RELATIONSHIP_{str(relationship.get('aggregation') or aggregation).upper().replace('-', '_')}"
    return ""


def _metric_unit(action: Mapping[str, Any], formula: str) -> str:
    value_format = str(action.get("valueFormat") or "").lower()
    aggregation = str(action.get("aggregation") or "").lower().replace("-", "_")
    if value_format == "percent":
        return "ratio"
    if value_format == "currency":
        return "currency"
    if aggregation in {"count", "count_distinct", "record_count"} or "SUM(IF(" in formula.upper() and re.search(r",\s*1\s*,\s*0\s*\)\s*\)?$", formula):
        return "count"
    formula_unit = infer_formula_unit(formula)
    if formula_unit != "unknown":
        return formula_unit
    return infer_field_unit(str(action.get("measure") or ""), value_format)


def _metric_source_fields(action: Mapping[str, Any], formula: str) -> list[dict[str, str]]:
    table_key = str(action.get("tableKey") or "")
    records = [_field_reference(table_key, field) for field in _formula_fields(formula)]
    for key in ("dimension", "secondaryDimension", "measure", "secondaryMeasure"):
        field = str(action.get(key) or "").strip()
        if field:
            records.append(_field_reference(table_key, field))
    for rule in action.get("filters") or []:
        if isinstance(rule, Mapping) and rule.get("field"):
            records.append(_field_reference(table_key, str(rule["field"])))
    relationship = action.get("relationship") if isinstance(action.get("relationship"), Mapping) else {}
    if relationship:
        left_table_key = str(relationship.get("leftTableKey") or table_key)
        right_table_key = str(relationship.get("rightTableKey") or "")
        for group in relationship.get("groupFields") or []:
            if not isinstance(group, Mapping) or not group.get("field"):
                continue
            side = str(group.get("side") or "left")
            records.append(_field_reference(right_table_key if side == "right" else left_table_key, str(group["field"])))
        measure = relationship.get("measure") if isinstance(relationship.get("measure"), Mapping) else {}
        if measure.get("field"):
            records.append(
                _field_reference(
                    right_table_key if str(measure.get("side") or "right") == "right" else left_table_key,
                    str(measure["field"]),
                )
            )
    return _dedupe_records(records, ("tableKey", "field", "source"))


def _metric_from_action(action: Mapping[str, Any]) -> dict[str, Any] | None:
    kind = str(action.get("kind") or "")
    if kind not in {"insert-widget", "save-calculated-field"}:
        return None
    formula = _metric_formula(action)
    unit = _metric_unit(action, formula)
    # Conditional aggregates contain a ratio predicate but return the unit of
    # their value branch. Validate the predicate thresholds without treating
    # SAFE_DIVIDE as the unit of the outer SUM.
    unit_validation = validate_formula_units(
        formula,
        expected_unit=None if "IF(" in formula.upper() else unit,
    ) if formula else {
        "ok": False,
        "unit": "unknown",
        "unitLabel": UNIT_LABELS["unknown"],
        "errors": ["缺少可校验的规范化公式"],
    }
    if formula and "IF(" in formula.upper():
        unit_validation = {
            **unit_validation,
            "unit": unit,
            "unitLabel": UNIT_LABELS.get(unit, UNIT_LABELS["unknown"]),
        }
    aggregation = str(action.get("aggregation") or ("row-formula" if kind == "save-calculated-field" else "count"))
    if "IF(" in formula.upper():
        aggregation = "conditional-count" if unit == "count" else "conditional-sum" if unit == "currency" else aggregation
    return {
        "label": str(action.get("title") or action.get("name") or "未命名指标"),
        "aggregation": aggregation,
        "readableFormula": str(action.get("conditionLabel") or action.get("subtitle") or formula),
        "normalizedFormula": formula,
        "unit": unit,
        "unitLabel": UNIT_LABELS.get(unit, UNIT_LABELS["unknown"]),
        "valueFormat": str(action.get("valueFormat") or action.get("format", {}).get("type") or "auto"),
        "sourceFields": _metric_source_fields(action, formula),
        "unitValidation": unit_validation,
    }


def _semantic_action(action: Mapping[str, Any]) -> Mapping[str, Any] | None:
    if str(action.get("kind") or "") in _ACTION_KINDS:
        return action
    nested = action.get("duplicateAction")
    if isinstance(nested, Mapping) and str(nested.get("kind") or "") in _ACTION_KINDS:
        return nested
    return None


def _normalize_operator(value: Any) -> str:
    text = str(value or "equals")
    return _OPERATOR_NAMES.get(text, text.replace("_", "-"))


def _filter_condition(rule: Mapping[str, Any], table_key: str, *, stage: str = "row-filter") -> dict[str, Any] | None:
    field = str(rule.get("field") or "").strip()
    if not field:
        return None
    value = rule.get("value")
    return {
        "tableKey": table_key,
        "field": field,
        "operator": _normalize_operator(rule.get("operator")),
        "inputValue": value,
        "normalizedValue": value,
        "displayValue": str(value if value is not None else ""),
        "unit": infer_field_unit(field),
        "stage": stage,
    }


def _ratio_condition(condition_match: Mapping[str, Any], table_key: str) -> dict[str, Any] | None:
    if not condition_match:
        return None
    field = str(condition_match.get("conditionField") or "").strip()
    left_field = str(condition_match.get("leftField") or "").strip()
    right_field = str(condition_match.get("rightField") or "").strip()
    if not field and not (left_field and right_field):
        return None
    return {
        "tableKey": table_key,
        "field": field,
        "leftField": left_field,
        "rightField": right_field,
        "operator": _normalize_operator(condition_match.get("operator")),
        "inputValue": condition_match.get("inputValue", condition_match.get("value")),
        "normalizedValue": condition_match.get("normalizedValue", condition_match.get("value")),
        "displayValue": str(condition_match.get("displayValue") or condition_match.get("inputValue") or condition_match.get("value") or ""),
        "unit": "ratio",
        "stage": "row-filter",
    }


def _relationship_definition(source: Mapping[str, Any]) -> dict[str, Any] | None:
    if not source:
        return None
    left_table_key = str(source.get("leftTableKey") or (source.get("leftTable") or {}).get("tableKey") or "")
    right_table_key = str(source.get("rightTableKey") or (source.get("rightTable") or {}).get("tableKey") or "")
    mappings = [
        {
            "leftField": str(item.get("leftField") or ""),
            "rightField": str(item.get("rightField") or ""),
        }
        for item in source.get("fieldMappings") or []
        if isinstance(item, Mapping) and item.get("leftField") and item.get("rightField")
    ]
    if not left_table_key or not right_table_key or not mappings:
        return None
    filters = []
    for rule in source.get("relationFilters") or []:
        if not isinstance(rule, Mapping) or not rule.get("field"):
            continue
        filters.append({
            "side": str(rule.get("side") or "right"),
            "field": str(rule.get("field") or ""),
            "operator": _normalize_operator(rule.get("operator")),
            "value": rule.get("value"),
            "stage": "pre-aggregation-filter",
        })
    validation = source.get("validation") if isinstance(source.get("validation"), Mapping) else {}
    return {
        "relationKey": str(source.get("relationKey") or ""),
        "name": str(source.get("relationName") or source.get("name") or ""),
        "leftTableKey": left_table_key,
        "rightTableKey": right_table_key,
        "joinType": str(source.get("joinType") or "left"),
        "combinator": str(source.get("combinator") or "AND").upper(),
        "fieldMappings": mappings,
        "filters": filters,
        "preAggregation": deepcopy(source.get("preAggregation") or None),
        "validationStatus": str(validation.get("status") or source.get("validationStatus") or "unverified"),
    }


def _table_scope(
    selected_table: Mapping[str, Any] | None,
    commands: Iterable[Mapping[str, Any]],
    relationship: Mapping[str, Any] | None,
) -> list[dict[str, str]]:
    names: dict[str, str] = {}
    selected = selected_table if isinstance(selected_table, Mapping) else {}
    selected_key = str(selected.get("tableKey") or selected.get("key") or "")
    if selected_key:
        names[selected_key] = str(selected.get("name") or selected.get("tableName") or selected_key)
    if relationship:
        for side in ("left", "right"):
            key = str(relationship.get(f"{side}TableKey") or "")
            if key:
                names.setdefault(key, key)
    for command in commands:
        action = command.get("action") if isinstance(command.get("action"), Mapping) else {}
        key = str(action.get("tableKey") or "")
        if key:
            names.setdefault(key, key)
    return [{"tableKey": key, "name": name} for key, name in sorted(names.items())]


def _confidence(confirmed: bool, metrics: list[dict[str, Any]], relationships: list[dict[str, Any]], blockers: list[str]) -> dict[str, Any]:
    reasons: list[str] = []
    score = 0.45
    if confirmed:
        score += 0.2
        reasons.append("用户已确认匹配对象")
    if metrics and all(metric.get("sourceFields") for metric in metrics):
        score += 0.18
        reasons.append("指标字段来源明确")
    if metrics and all((metric.get("unitValidation") or {}).get("ok") for metric in metrics):
        score += 0.12
        reasons.append("指标单位校验通过")
    if relationships and all(item.get("validationStatus") == "validated" for item in relationships):
        score += 0.05
        reasons.append("关系已经验证")
    score = max(0.0, min(1.0, score - min(0.4, len(blockers) * 0.15)))
    return {
        "level": "high" if score >= 0.85 else "medium" if score >= 0.65 else "low",
        "score": round(score, 3),
        "reasons": reasons or ["等待确认匹配对象"],
    }


def compile_analysis_definition(
    *,
    question: str,
    commands: Iterable[Mapping[str, Any]] | None = None,
    semantic_query_plan: Mapping[str, Any] | None = None,
    selected_table: Mapping[str, Any] | None = None,
    selected_dashboard: Mapping[str, Any] | None = None,
    relationship_match: Mapping[str, Any] | None = None,
    condition_match: Mapping[str, Any] | None = None,
    confirmed: bool | None = None,
    user_workspace_key: str = "",
    workspace_key: str = "",
    provenance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    command_list = [dict(item) for item in commands or [] if isinstance(item, Mapping)]
    is_confirmed = analysis_definition_confirmed(question) if confirmed is None else bool(confirmed)
    actions = [
        semantic
        for item in command_list
        if isinstance(item.get("action"), Mapping)
        and (semantic := _semantic_action(item["action"])) is not None
    ]
    metrics = [metric for action in actions if (metric := _metric_from_action(action))]
    relationship_source = relationship_match if isinstance(relationship_match, Mapping) else {}
    if not relationship_source:
        relationship_source = next(
            (
                action.get("relationship") if isinstance(action.get("relationship"), Mapping) else action
                for action in actions
                if isinstance(action.get("relationship"), Mapping) or str(action.get("kind") or "") == "save-relationship"
            ),
            {},
        )
    relationship = _relationship_definition(relationship_source)
    table_key = str((selected_table or {}).get("tableKey") or (selected_table or {}).get("key") or "")
    conditions: list[dict[str, Any]] = []
    ratio = _ratio_condition(condition_match or {}, table_key)
    if ratio:
        conditions.append(ratio)
        positive_amount_field = str((condition_match or {}).get("positiveAmountField") or "").strip()
        if positive_amount_field:
            conditions.append({
                "tableKey": table_key,
                "field": positive_amount_field,
                "operator": "gt",
                "inputValue": 0,
                "normalizedValue": 0,
                "displayValue": "0",
                "unit": infer_field_unit(positive_amount_field),
                "stage": "row-filter",
            })
    for action in actions:
        action_table_key = str(action.get("tableKey") or table_key)
        for rule in action.get("filters") or []:
            if isinstance(rule, Mapping) and rule.get("enabled", True):
                item = _filter_condition(rule, action_table_key)
                if item:
                    conditions.append(item)
    conditions = _dedupe_records(
        conditions,
        ("tableKey", "field", "leftField", "rightField", "operator", "normalizedValue", "stage"),
    )
    semantic_plan = dict(semantic_query_plan or {})
    if relationship and semantic_plan.get("autoExecutable") and str(semantic_plan.get("status") or "ready") == "ready":
        relationship["validationStatus"] = "validated"
    blockers = [str(item) for item in semantic_plan.get("blockingReasons") or [] if str(item)]
    if semantic_plan and not semantic_plan.get("autoExecutable"):
        status = str(semantic_plan.get("status") or "needs-clarification")
        blockers.append(f"语义计划状态为 {status}，当前不能执行数据分析动作")
    for metric in metrics:
        blockers.extend(str(error) for error in (metric.get("unitValidation") or {}).get("errors") or [] if str(error))
    blockers = list(dict.fromkeys(blockers))
    status = "candidate" if not is_confirmed else "blocked" if blockers or not metrics else "ready"
    scope_tables = _table_scope(selected_table, command_list, relationship)
    selected_dashboard_item = selected_dashboard if isinstance(selected_dashboard, Mapping) else {}
    relationship_pre_aggregation = (
        relationship.get("preAggregation")
        if isinstance(relationship, Mapping) and isinstance(relationship.get("preAggregation"), Mapping)
        else None
    )
    pre_aggregation_measures = (
        relationship_pre_aggregation.get("measures")
        if isinstance(relationship_pre_aggregation, Mapping)
        and isinstance(relationship_pre_aggregation.get("measures"), list)
        else []
    )
    has_passthrough = any(
        isinstance(item, Mapping) and str(item.get("aggregation") or "") == "none"
        for item in pre_aggregation_measures
    )
    has_aggregates = any(
        isinstance(item, Mapping) and str(item.get("aggregation") or "") != "none"
        for item in pre_aggregation_measures
    )
    duplicate_policy = (
        "require-unique-right-match-before-join"
        if has_passthrough
        else "pre-aggregate-right-before-join"
        if relationship_pre_aggregation
        else "preserve-source-grain"
    )
    keeps_unmatched_left = bool(relationship) and str(relationship.get("joinType") or "left") in {"left", "lookup"}
    unmatched_policy = (
        "null-passthrough-zero-aggregates"
        if keeps_unmatched_left and has_passthrough and has_aggregates
        else "null-right-passthrough"
        if keeps_unmatched_left and has_passthrough
        else "zero-right-measures"
        if keeps_unmatched_left and relationship_pre_aggregation
        else "not-applicable"
    )
    definition: dict[str, Any] = {
        "schema": ANALYSIS_DEFINITION_SCHEMA,
        "definitionKey": f"definition_{uuid.uuid4().hex[:16]}",
        "question": original_question(question),
        "status": status,
        "scope": {
            "userWorkspaceKey": str(user_workspace_key or ""),
            "workspaceKey": str(workspace_key or ""),
            "tables": scope_tables,
            "dashboard": {
                "key": str(selected_dashboard_item.get("key") or selected_dashboard_item.get("dashboardKey") or ""),
                "name": str(selected_dashboard_item.get("name") or ""),
            },
            "grain": f"{scope_tables[0]['name']}记录" if len(scope_tables) == 1 else "关系左表记录" if relationship else "待确认",
        },
        "metrics": metrics,
        "conditions": conditions,
        "relationships": [relationship] if relationship else [],
        "policies": {
            "null": "exclude-condition-miss",
            "zeroDenominator": "safe-divide-null" if any("SAFE_DIVIDE(" in str(item.get("normalizedFormula") or "") for item in metrics) else "not-applicable",
            "duplicate": duplicate_policy,
            "unmatched": unmatched_policy,
        },
        "provenance": dict(provenance or {}),
        "confidence": {},
        "blockingReasons": blockers,
    }
    definition["confidence"] = _confidence(is_confirmed, metrics, definition["relationships"], blockers)
    definition["definitionDigest"] = build_definition_digest(definition)
    return definition


def summarize_analysis_definition(definition: Mapping[str, Any]) -> str:
    metrics = [str(item.get("label") or "") for item in definition.get("metrics") or [] if isinstance(item, Mapping)]
    condition_count = len(definition.get("conditions") or [])
    relation_count = len(definition.get("relationships") or [])
    metric_text = "、".join(metrics[:2]) or "待确认指标"
    suffix = f"，{condition_count} 个筛选" if condition_count else ""
    suffix += f"，{relation_count} 条关系" if relation_count else ""
    return f"{metric_text}{suffix}"


def build_analysis_receipt(
    definition: Mapping[str, Any],
    *,
    status: str = "validated",
    assets: Iterable[Mapping[str, Any]] | None = None,
    row_counts: Mapping[str, Any] | None = None,
    reconciliation: Mapping[str, Any] | None = None,
    error: str = "",
    receipt_key: str = "",
    origin: str = "",
) -> dict[str, Any]:
    definition_status = str(definition.get("status") or "")
    unit_ok = all((item.get("unitValidation") or {}).get("ok") for item in definition.get("metrics") or [])
    relationship_required = bool(definition.get("relationships"))
    relationship_ok = not relationship_required or all(
        str(item.get("validationStatus") or "") == "validated" for item in definition.get("relationships") or []
    )
    reconciliation_payload = dict(reconciliation or {})
    if not reconciliation_payload:
        reconciliation_payload = {"status": "not-run", "difference": None}
    checks = [
        {"name": "definition-ready", "status": "passed" if definition_status == "ready" else "failed"},
        {"name": "unit-compatible", "status": "passed" if unit_ok else "failed"},
        {"name": "filter-stage", "status": "passed" if all(item.get("stage") for item in definition.get("conditions") or []) else "failed"},
        {"name": "relationship-validated", "status": "passed" if relationship_ok else "not-applicable" if not relationship_required else "failed"},
        {"name": "numeric-reconciliation", "status": str(reconciliation_payload.get("status") or "not-run")},
    ]
    effective_status = status
    if error or any(item["status"] == "failed" for item in checks):
        effective_status = "failed"
    receipt = {
        "schema": ANALYSIS_RECEIPT_SCHEMA,
        "receiptKey": str(receipt_key or "") or f"receipt_{uuid.uuid4().hex[:16]}",
        "definitionDigest": str(definition.get("definitionDigest") or build_definition_digest(definition)),
        "status": effective_status,
        "verificationLevel": "numeric-reconciled" if reconciliation_payload.get("status") == "passed" else "definition-validated",
        "queryShape": "relationship-aggregate" if relationship_required else "single-table-aggregate",
        "checks": checks,
        "rowCounts": dict(row_counts or {}),
        "reconciliation": reconciliation_payload,
        "assets": [dict(item) for item in assets or [] if isinstance(item, Mapping)],
        "provenance": dict(definition.get("provenance") or {}),
        "error": str(error or ""),
    }
    if origin:
        receipt["origin"] = str(origin)
    return receipt


def attach_analysis_context_to_commands(
    commands: Iterable[Mapping[str, Any]],
    definition: Mapping[str, Any],
    receipt: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for command in commands:
        item = deepcopy(dict(command))
        action = item.get("action") if isinstance(item.get("action"), Mapping) else None
        semantic = _semantic_action(action) if action else None
        if action and semantic:
            semantic_is_nested = semantic is not action
            action = dict(action)
            decorated = dict(semantic)
            for target in (action, decorated):
                target["analysisDefinition"] = deepcopy(dict(definition))
                target["analysisDefinitionDigest"] = str(definition.get("definitionDigest") or "")
                if receipt:
                    target["analysisReceipt"] = deepcopy(dict(receipt))
                    target["analysisReceiptKey"] = str(receipt.get("receiptKey") or "")
            if semantic_is_nested:
                action["duplicateAction"] = decorated
            item["action"] = action
        result.append(item)
    return result

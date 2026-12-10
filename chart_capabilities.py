from __future__ import annotations

import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping


DEFAULT_CAPABILITIES_PATH = Path(__file__).resolve().parent / "config" / "chart_capabilities.json"


class ChartCapabilityError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _read_count_rule(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"{label}角色约束缺失")
    try:
        minimum = int(value.get("min", 0))
        maximum = int(value.get("max", 0))
    except (TypeError, ValueError):
        raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"{label}数量约束必须是整数")
    if minimum < 0 or maximum < minimum:
        raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"{label}数量约束无效")
    accepted = value.get("accepted")
    if not isinstance(accepted, list) or any(not isinstance(item, str) or not item for item in accepted):
        raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"{label}字段角色列表无效")
    return {"min": minimum, "max": maximum, "accepted": list(dict.fromkeys(accepted))}


def validate_chart_capabilities(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping) or payload.get("schema") != "chart-capabilities/v1":
        raise ChartCapabilityError("CHART_CAPABILITY_INVALID", "图表能力注册表 schema 无效")
    capabilities = payload.get("capabilities")
    if not isinstance(capabilities, list) or not capabilities:
        raise ChartCapabilityError("CHART_CAPABILITY_INVALID", "图表能力注册表不能为空")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in capabilities:
        if not isinstance(raw, Mapping):
            raise ChartCapabilityError("CHART_CAPABILITY_INVALID", "图表能力项必须是对象")
        chart_type = str(raw.get("type") or "").strip()
        if not chart_type or chart_type in seen:
            raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"图表类型为空或重复：{chart_type or '-'}")
        seen.add(chart_type)
        roles = raw.get("roles")
        if not isinstance(roles, Mapping):
            raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"{chart_type} 缺少字段角色约束")
        constraints = raw.get("constraints")
        defaults = raw.get("defaults")
        intents = raw.get("intents")
        if not isinstance(constraints, Mapping) or not isinstance(defaults, Mapping):
            raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"{chart_type} 缺少约束或默认值")
        if not isinstance(intents, list) or not intents:
            raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"{chart_type} 缺少分析意图")
        normalized.append({
            "type": chart_type,
            "label": str(raw.get("label") or chart_type),
            "roles": {
                "dimensions": _read_count_rule(roles.get("dimensions"), f"{chart_type} 维度"),
                "measures": _read_count_rule(roles.get("measures"), f"{chart_type} 指标"),
            },
            "constraints": deepcopy(dict(constraints)),
            "defaults": deepcopy(dict(defaults)),
            "intents": list(dict.fromkeys(str(item) for item in intents if str(item))),
            "fallbackType": str(raw.get("fallbackType") or "table"),
        })
    for capability in normalized:
        if capability["fallbackType"] not in seen:
            raise ChartCapabilityError(
                "CHART_CAPABILITY_INVALID",
                f"{capability['type']} 的降级类型不存在：{capability['fallbackType']}",
            )
    try:
        version = int(payload.get("version", 1))
    except (TypeError, ValueError):
        raise ChartCapabilityError("CHART_CAPABILITY_INVALID", "注册表版本必须是整数")
    return {"schema": "chart-capabilities/v1", "version": version, "capabilities": normalized}


@lru_cache(maxsize=8)
def _load_cached(path_text: str, modified_ns: int) -> dict[str, Any]:
    del modified_ns
    path = Path(path_text)
    with path.open("r", encoding="utf-8") as handle:
        return validate_chart_capabilities(json.load(handle))


def load_chart_capabilities(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path or DEFAULT_CAPABILITIES_PATH).resolve()
    if not target.exists():
        raise ChartCapabilityError("CHART_CAPABILITY_NOT_FOUND", f"未找到图表能力注册表：{target}", status=500)
    return deepcopy(_load_cached(str(target), target.stat().st_mtime_ns))


def chart_capability(chart_type: str, registry: Mapping[str, Any] | None = None) -> dict[str, Any]:
    source = registry or load_chart_capabilities()
    for item in source.get("capabilities") or []:
        if isinstance(item, Mapping) and item.get("type") == chart_type:
            return deepcopy(dict(item))
    raise ChartCapabilityError("CHART_CAPABILITY_INVALID", f"不支持的图表类型：{chart_type}")


def validate_chart_request(
    chart_type: str,
    *,
    dimension_count: int,
    measure_count: int,
    category_count: int | None = None,
    series_count: int | None = None,
    has_negative: bool = False,
    registry: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    capability = chart_capability(chart_type, registry)
    issues: list[dict[str, str]] = []
    dimensions = capability["roles"]["dimensions"]
    measures = capability["roles"]["measures"]
    if not dimensions["min"] <= dimension_count <= dimensions["max"]:
        issues.append({"code": "dimension-count", "message": f"需要 {dimensions['min']}-{dimensions['max']} 个维度，当前为 {dimension_count} 个"})
    if not measures["min"] <= measure_count <= measures["max"]:
        issues.append({"code": "measure-count", "message": f"需要 {measures['min']}-{measures['max']} 个指标，当前为 {measure_count} 个"})
    constraints = capability["constraints"]
    max_categories = int(constraints.get("maxCategories", 0) or 0)
    if category_count is not None and max_categories >= 0 and category_count > max_categories:
        issues.append({"code": "category-limit", "message": f"分类数 {category_count} 超过 {max_categories} 的可读上限"})
    max_series = int(constraints.get("maxSeries", 0) or 0)
    if series_count is not None and max_series and series_count > max_series:
        issues.append({"code": "series-limit", "message": f"系列数 {series_count} 超过 {max_series} 的可读上限"})
    if has_negative and constraints.get("supportsNegative") is False:
        issues.append({"code": "negative-values", "message": "该图表不支持负值"})
    return {
        "ok": not issues,
        "chartType": chart_type,
        "capabilityVersion": int((registry or load_chart_capabilities()).get("version", 1)),
        "issues": issues,
        "fallbackType": capability["fallbackType"] if issues else "",
        "defaults": deepcopy(capability["defaults"]),
    }


def recommend_charts(
    *,
    intent: str,
    dimension_count: int,
    measure_count: int,
    category_count: int | None = None,
    series_count: int | None = None,
    has_negative: bool = False,
    preferred_type: str = "",
    registry: Mapping[str, Any] | None = None,
    limit: int = 3,
) -> dict[str, Any]:
    source = dict(registry or load_chart_capabilities())
    normalized_intent = str(intent or "").strip().lower()
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for capability in source["capabilities"]:
        if capability["constraints"].get("savedViewOnly") is True:
            rejected.append({
                "chartType": capability["type"],
                "label": capability["label"],
                "reasons": ["该类型只能从已保存的分析视图创建"],
                "fallbackType": capability["fallbackType"],
            })
            continue
        result = validate_chart_request(
            capability["type"],
            dimension_count=dimension_count,
            measure_count=measure_count,
            category_count=category_count,
            series_count=series_count,
            has_negative=has_negative,
            registry=source,
        )
        intent_match = normalized_intent in {str(item).lower() for item in capability["intents"]}
        score = (100 if capability["type"] == preferred_type else 0) + (60 if intent_match else 0)
        score += max(0, 20 - abs(dimension_count - capability["roles"]["dimensions"]["min"]) * 5)
        score += max(0, 20 - abs(measure_count - capability["roles"]["measures"]["min"]) * 5)
        if result["ok"]:
            accepted.append({
                "chartType": capability["type"],
                "label": capability["label"],
                "score": score,
                "confidence": min(0.99, max(0.25, score / 200)),
                "reasons": [
                    f"字段数量符合 {capability['label']} 要求",
                    *([f"适合“{intent}”分析意图"] if intent_match else []),
                ],
                "defaults": result["defaults"],
                "capabilityVersion": source["version"],
            })
        else:
            rejected.append({
                "chartType": capability["type"],
                "label": capability["label"],
                "reasons": [issue["message"] for issue in result["issues"]],
                "fallbackType": result["fallbackType"],
            })
    accepted.sort(key=lambda item: (-item["score"], item["chartType"]))
    rejected.sort(key=lambda item: item["chartType"])
    preferred_rejection = next((item for item in rejected if item["chartType"] == preferred_type), None)
    return {
        "schema": "chart-recommendation/v1",
        "capabilityVersion": source["version"],
        "recommendations": accepted[:max(1, min(int(limit), 10))],
        "rejected": rejected,
        "preferredTypeRejection": preferred_rejection,
    }

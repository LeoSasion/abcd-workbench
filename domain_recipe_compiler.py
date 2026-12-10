from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence


RESOURCE_SCHEMA_VERSION = 1
KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
ENTITY_KINDS = {"fact", "dimension", "reference"}
DATA_KINDS = {"text", "number", "date", "datetime", "boolean"}
METRIC_RECIPE_KINDS = {"safe-ratio", "signed-amount", "aggregate", "metric-ratio"}
RELATIONSHIP_ANALYSIS_KINDS = {"relationship-reconciliation", "relationship-ranking"}
FILTER_OPERATORS = {"equals", "not-equals", "contains", "not-contains", "empty", "not-empty"}
AGGREGATIONS = {"sum", "avg", "min", "max", "count", "count-distinct"}
VALUE_FORMATS = {"auto", "plain", "number", "currency", "percent"}
WIDGET_TYPES = {"metric", "bar", "line", "pie", "table"}


class DomainRecipeError(ValueError):
    pass


def _strict_object(value: Any, *, allowed: set[str], context: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DomainRecipeError(f"{context} 必须是对象")
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise DomainRecipeError(f"{context} 包含未知字段：{', '.join(unknown)}")
    return value


def _required_text(value: Any, *, context: str, maximum: int = 160) -> str:
    text = str(value or "").strip()
    if not text:
        raise DomainRecipeError(f"{context} 不能为空")
    if len(text) > maximum:
        raise DomainRecipeError(f"{context} 过长")
    return text


def _optional_text(value: Any, *, context: str, maximum: int = 500) -> str:
    text = str(value or "").strip()
    if len(text) > maximum:
        raise DomainRecipeError(f"{context} 过长")
    return text


def _integer(value: Any, *, context: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or value < minimum or value > maximum:
        raise DomainRecipeError(f"{context} 必须是 {minimum} 到 {maximum} 的整数")
    return value


def _finite_number(value: Any, *, context: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DomainRecipeError(f"{context} 必须是有限数值")
    number = float(value)
    if not math.isfinite(number):
        raise DomainRecipeError(f"{context} 必须是有限数值")
    return number


def _validate_schema_version(payload: Mapping[str, Any], *, context: str) -> None:
    _integer(
        payload.get("schemaVersion"),
        context=f"{context}.schemaVersion",
        minimum=RESOURCE_SCHEMA_VERSION,
        maximum=RESOURCE_SCHEMA_VERSION,
    )


def _stable_key(value: Any, *, context: str) -> str:
    key = _required_text(value, context=context, maximum=64).lower()
    if not KEY_PATTERN.fullmatch(key):
        raise DomainRecipeError(f"{context} 格式无效：{key}")
    return key


def _string_list(
    value: Any,
    *,
    context: str,
    required: bool = False,
    maximum_items: int = 80,
    maximum_length: int = 120,
) -> list[str]:
    if not isinstance(value, list):
        raise DomainRecipeError(f"{context} 必须是数组")
    result: list[str] = []
    for item in value:
        text = _required_text(item, context=context, maximum=maximum_length)
        if text not in result:
            result.append(text)
    if required and not result:
        raise DomainRecipeError(f"{context} 不能为空")
    if len(result) > maximum_items:
        raise DomainRecipeError(f"{context} 条目过多")
    return result


def _validate_intent(value: Any, *, context: str) -> dict[str, Any]:
    payload = _strict_object(
        value or {},
        allowed={"allGroups", "any", "not", "anyThresholds"},
        context=context,
    )
    all_groups_value = payload.get("allGroups", [])
    if not isinstance(all_groups_value, list):
        raise DomainRecipeError(f"{context}.allGroups 必须是数组")
    all_groups = [
        _string_list(group, context=f"{context}.allGroups", required=True, maximum_items=40)
        for group in all_groups_value
    ]
    thresholds_value = payload.get("anyThresholds", [])
    if not isinstance(thresholds_value, list):
        raise DomainRecipeError(f"{context}.anyThresholds 必须是数组")
    thresholds: list[dict[str, Any]] = []
    for index, item in enumerate(thresholds_value):
        threshold = _strict_object(
            item,
            allowed={"terms", "minimum"},
            context=f"{context}.anyThresholds[{index}]",
        )
        terms = _string_list(
            threshold.get("terms", []),
            context=f"{context}.anyThresholds[{index}].terms",
            required=True,
        )
        minimum = _integer(
            threshold.get("minimum"),
            context=f"{context}.anyThresholds[{index}].minimum",
            minimum=1,
            maximum=len(terms),
        )
        thresholds.append({"terms": terms, "minimum": minimum})
    return {
        "allGroups": all_groups,
        "any": _string_list(payload.get("any", []), context=f"{context}.any"),
        "not": _string_list(payload.get("not", []), context=f"{context}.not"),
        "anyThresholds": thresholds,
    }


def _validate_format(value: Any, *, context: str) -> dict[str, str]:
    payload = _strict_object(value or {}, allowed={"type", "semantic"}, context=context)
    format_type = str(payload.get("type") or "auto").strip().lower()
    if format_type not in VALUE_FORMATS:
        raise DomainRecipeError(f"{context}.type 无效：{format_type}")
    result = {"type": format_type}
    semantic = _optional_text(payload.get("semantic"), context=f"{context}.semantic", maximum=80)
    if semantic:
        result["semantic"] = semantic
    return result


def validate_entities_resource(payload: Any) -> dict[str, Any]:
    root = _strict_object(payload, allowed={"schemaVersion", "entities"}, context="entities 资源")
    _validate_schema_version(root, context="entities 资源")
    values = root.get("entities")
    if not isinstance(values, list):
        raise DomainRecipeError("entities 资源 entities 必须是数组")
    entities: list[dict[str, Any]] = []
    seen_entities: set[str] = set()
    for index, item in enumerate(values):
        context = f"entities[{index}]"
        entity = _strict_object(
            item,
            allowed={"entityKey", "name", "description", "kind", "grain", "tableTerms", "roles"},
            context=context,
        )
        entity_key = _stable_key(entity.get("entityKey"), context=f"{context}.entityKey")
        if entity_key in seen_entities:
            raise DomainRecipeError(f"entities 资源存在重复 entityKey：{entity_key}")
        seen_entities.add(entity_key)
        kind = str(entity.get("kind") or "").strip().lower()
        if kind not in ENTITY_KINDS:
            raise DomainRecipeError(f"{context}.kind 无效：{kind}")
        roles_value = entity.get("roles")
        if not isinstance(roles_value, list) or not roles_value:
            raise DomainRecipeError(f"{context}.roles 必须是非空数组")
        roles: list[dict[str, Any]] = []
        seen_roles: set[str] = set()
        for role_index, role_item in enumerate(roles_value):
            role_context = f"{context}.roles[{role_index}]"
            role = _strict_object(
                role_item,
                allowed={"roleKey", "name", "aliases", "required", "dataKinds"},
                context=role_context,
            )
            role_key = _stable_key(role.get("roleKey"), context=f"{role_context}.roleKey")
            if role_key in seen_roles:
                raise DomainRecipeError(f"{context} 存在重复 roleKey：{role_key}")
            seen_roles.add(role_key)
            required_value = role.get("required", False)
            if type(required_value) is not bool:
                raise DomainRecipeError(f"{role_context}.required 必须是布尔值")
            data_kinds = [item.lower() for item in _string_list(
                role.get("dataKinds", []),
                context=f"{role_context}.dataKinds",
                required=True,
            )]
            invalid_data_kinds = sorted(set(data_kinds) - DATA_KINDS)
            if invalid_data_kinds:
                raise DomainRecipeError(f"{role_context}.dataKinds 无效：{', '.join(invalid_data_kinds)}")
            roles.append({
                "roleKey": role_key,
                "name": _required_text(role.get("name"), context=f"{role_context}.name"),
                "aliases": _string_list(
                    role.get("aliases", []),
                    context=f"{role_context}.aliases",
                    required=True,
                ),
                "required": required_value,
                "dataKinds": data_kinds,
            })
        entities.append({
            "entityKey": entity_key,
            "name": _required_text(entity.get("name"), context=f"{context}.name"),
            "description": _optional_text(entity.get("description"), context=f"{context}.description"),
            "kind": kind,
            "grain": _required_text(entity.get("grain"), context=f"{context}.grain", maximum=240),
            "tableTerms": _string_list(
                entity.get("tableTerms", []),
                context=f"{context}.tableTerms",
                required=True,
            ),
            "roles": roles,
        })
    return {"schemaVersion": RESOURCE_SCHEMA_VERSION, "entities": entities}


def _entity_index(entities_resource: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("entityKey") or ""): dict(item)
        for item in entities_resource.get("entities", [])
        if isinstance(item, Mapping) and item.get("entityKey")
    }


def _role_index(entity: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("roleKey") or ""): dict(item)
        for item in entity.get("roles", [])
        if isinstance(item, Mapping) and item.get("roleKey")
    }


def validate_metrics_resource(payload: Any, entities_resource: Mapping[str, Any]) -> dict[str, Any]:
    root = _strict_object(payload, allowed={"schemaVersion", "metrics"}, context="metrics 资源")
    _validate_schema_version(root, context="metrics 资源")
    values = root.get("metrics")
    if not isinstance(values, list):
        raise DomainRecipeError("metrics 资源 metrics 必须是数组")
    entities = _entity_index(entities_resource)
    metrics: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(values):
        context = f"metrics[{index}]"
        metric = _strict_object(
            item,
            allowed={
                "metricKey", "name", "description", "entityKey", "recipeKind", "aliases",
                "capability", "intent", "inputs", "options", "format", "reason",
            },
            context=context,
        )
        metric_key = _stable_key(metric.get("metricKey"), context=f"{context}.metricKey")
        if metric_key in seen:
            raise DomainRecipeError(f"metrics 资源存在重复 metricKey：{metric_key}")
        seen.add(metric_key)
        entity_key = _stable_key(metric.get("entityKey"), context=f"{context}.entityKey")
        entity = entities.get(entity_key)
        if not entity:
            raise DomainRecipeError(f"{context}.entityKey 引用不存在实体：{entity_key}")
        roles = _role_index(entity)
        recipe_kind = str(metric.get("recipeKind") or "").strip().lower()
        if recipe_kind not in METRIC_RECIPE_KINDS:
            raise DomainRecipeError(f"{context}.recipeKind 无效：{recipe_kind}")
        input_order = {
            "safe-ratio": ("numeratorRole", "denominatorRole"),
            "signed-amount": ("directionRole", "amountRole"),
            "aggregate": ("measureRole",),
            "metric-ratio": ("numeratorMetric", "denominatorMetric"),
        }[recipe_kind]
        inputs_payload = _strict_object(metric.get("inputs") or {}, allowed=set(input_order), context=f"{context}.inputs")
        inputs: dict[str, str] = {}
        for key in input_order:
            reference = _stable_key(inputs_payload.get(key), context=f"{context}.inputs.{key}")
            if key.endswith("Role") and reference not in roles:
                raise DomainRecipeError(f"{context}.inputs.{key} 引用不存在角色：{reference}")
            inputs[key] = reference
        options_allowed = {
            "safe-ratio": set(),
            "signed-amount": {"positiveValues", "negativeValues"},
            "aggregate": {"aggregation"},
            "metric-ratio": set(),
        }[recipe_kind]
        options_payload = _strict_object(metric.get("options") or {}, allowed=options_allowed, context=f"{context}.options")
        options: dict[str, Any] = {}
        if recipe_kind == "signed-amount":
            options["positiveValues"] = _string_list(
                options_payload.get("positiveValues", []),
                context=f"{context}.options.positiveValues",
                required=True,
            )
            options["negativeValues"] = _string_list(
                options_payload.get("negativeValues", []),
                context=f"{context}.options.negativeValues",
                required=True,
            )
            positive_values = {item.casefold() for item in options["positiveValues"]}
            negative_values = {item.casefold() for item in options["negativeValues"]}
            if positive_values & negative_values:
                raise DomainRecipeError(f"{context}.options 正负方向值不能重叠")
        elif recipe_kind == "aggregate":
            aggregation = str(options_payload.get("aggregation") or "").strip().lower()
            if aggregation not in AGGREGATIONS:
                raise DomainRecipeError(f"{context}.options.aggregation 无效：{aggregation}")
            options["aggregation"] = aggregation
        metrics.append({
            "metricKey": metric_key,
            "name": _required_text(metric.get("name"), context=f"{context}.name"),
            "description": _optional_text(metric.get("description"), context=f"{context}.description"),
            "entityKey": entity_key,
            "recipeKind": recipe_kind,
            "capability": _stable_key(metric.get("capability"), context=f"{context}.capability"),
            "aliases": _string_list(metric.get("aliases", []), context=f"{context}.aliases"),
            "intent": _validate_intent(metric.get("intent"), context=f"{context}.intent"),
            "inputs": inputs,
            "options": options,
            "format": _validate_format(metric.get("format"), context=f"{context}.format"),
            "reason": _optional_text(metric.get("reason"), context=f"{context}.reason"),
        })
    metric_keys = {item["metricKey"] for item in metrics}
    for metric in metrics:
        if metric["recipeKind"] != "metric-ratio":
            continue
        for reference in metric["inputs"].values():
            if reference not in metric_keys or reference == metric["metricKey"]:
                raise DomainRecipeError(f"指标 {metric['metricKey']} 引用不存在或循环指标：{reference}")
    ratio_graph = {
        metric["metricKey"]: list(metric["inputs"].values())
        for metric in metrics
        if metric["recipeKind"] == "metric-ratio"
    }
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(metric_key: str) -> None:
        if metric_key in visiting:
            raise DomainRecipeError(f"指标配方存在循环引用：{metric_key}")
        if metric_key in visited:
            return
        visiting.add(metric_key)
        for reference in ratio_graph.get(metric_key, []):
            if reference in ratio_graph:
                visit(reference)
        visiting.remove(metric_key)
        visited.add(metric_key)

    for metric_key in ratio_graph:
        visit(metric_key)
    return {"schemaVersion": RESOURCE_SCHEMA_VERSION, "metrics": metrics}


def validate_relationship_recipes_resource(payload: Any, entities_resource: Mapping[str, Any]) -> dict[str, Any]:
    root = _strict_object(
        payload,
        allowed={"schemaVersion", "relationshipRecipes"},
        context="relationshipRecipes 资源",
    )
    _validate_schema_version(root, context="relationshipRecipes 资源")
    values = root.get("relationshipRecipes")
    if not isinstance(values, list):
        raise DomainRecipeError("relationshipRecipes 必须是数组")
    entities = _entity_index(entities_resource)
    recipes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(values):
        context = f"relationshipRecipes[{index}]"
        recipe = _strict_object(
            item,
            allowed={
                "recipeKey", "name", "description", "capability", "leftEntityKey", "rightEntityKey",
                "mappings", "rightFilter", "preAggregation", "attributionRole", "joinType", "combinator",
            },
            context=context,
        )
        recipe_key = _stable_key(recipe.get("recipeKey"), context=f"{context}.recipeKey")
        if recipe_key in seen:
            raise DomainRecipeError(f"relationshipRecipes 存在重复 recipeKey：{recipe_key}")
        seen.add(recipe_key)
        left_key = _stable_key(recipe.get("leftEntityKey"), context=f"{context}.leftEntityKey")
        right_key = _stable_key(recipe.get("rightEntityKey"), context=f"{context}.rightEntityKey")
        left_entity = entities.get(left_key)
        right_entity = entities.get(right_key)
        if not left_entity or not right_entity or left_key == right_key:
            raise DomainRecipeError(f"{context} 左右实体引用无效")
        left_roles = _role_index(left_entity)
        right_roles = _role_index(right_entity)
        mappings_value = recipe.get("mappings")
        if not isinstance(mappings_value, list) or not mappings_value:
            raise DomainRecipeError(f"{context}.mappings 必须是非空数组")
        mappings: list[dict[str, str]] = []
        mapped_left_roles: set[str] = set()
        mapped_right_roles: set[str] = set()
        for mapping_index, mapping_item in enumerate(mappings_value):
            mapping_context = f"{context}.mappings[{mapping_index}]"
            mapping = _strict_object(
                mapping_item,
                allowed={"leftRole", "rightRole"},
                context=mapping_context,
            )
            left_role = _stable_key(mapping.get("leftRole"), context=f"{mapping_context}.leftRole")
            right_role = _stable_key(mapping.get("rightRole"), context=f"{mapping_context}.rightRole")
            if left_role not in left_roles or right_role not in right_roles:
                raise DomainRecipeError(f"{mapping_context} 引用不存在角色")
            if left_role in mapped_left_roles or right_role in mapped_right_roles:
                raise DomainRecipeError(f"{mapping_context} 不能重复映射同一左右角色")
            mapped_left_roles.add(left_role)
            mapped_right_roles.add(right_role)
            mappings.append({"leftRole": left_role, "rightRole": right_role})
        filter_payload = _strict_object(
            recipe.get("rightFilter") or {},
            allowed={"role", "operator", "value"},
            context=f"{context}.rightFilter",
        )
        filter_role = _stable_key(filter_payload.get("role"), context=f"{context}.rightFilter.role")
        if filter_role not in right_roles:
            raise DomainRecipeError(f"{context}.rightFilter.role 引用不存在角色：{filter_role}")
        filter_operator = str(filter_payload.get("operator") or "").strip().lower()
        if filter_operator not in FILTER_OPERATORS:
            raise DomainRecipeError(f"{context}.rightFilter.operator 无效：{filter_operator}")
        filter_value = _optional_text(
            filter_payload.get("value"),
            context=f"{context}.rightFilter.value",
        )
        if filter_operator not in {"empty", "not-empty"} and not filter_value:
            raise DomainRecipeError(f"{context}.rightFilter.value 不能为空")
        pre_payload = _strict_object(
            recipe.get("preAggregation") or {},
            allowed={"measures", "fillUnmatchedWith"},
            context=f"{context}.preAggregation",
        )
        measure_values = pre_payload.get("measures")
        if not isinstance(measure_values, list) or not measure_values:
            raise DomainRecipeError(f"{context}.preAggregation.measures 必须是非空数组")
        measures: list[dict[str, Any]] = []
        measure_roles: set[str] = set()
        for measure_index, measure_item in enumerate(measure_values):
            measure_context = f"{context}.preAggregation.measures[{measure_index}]"
            measure = _strict_object(
                measure_item,
                allowed={"role", "label", "aggregation", "required"},
                context=measure_context,
            )
            role = _stable_key(measure.get("role"), context=f"{measure_context}.role")
            if role not in right_roles:
                raise DomainRecipeError(f"{measure_context}.role 引用不存在角色：{role}")
            if role in measure_roles:
                raise DomainRecipeError(f"{measure_context}.role 不能重复：{role}")
            measure_roles.add(role)
            aggregation = str(measure.get("aggregation") or "").strip().lower()
            if aggregation not in AGGREGATIONS:
                raise DomainRecipeError(f"{measure_context}.aggregation 无效：{aggregation}")
            required_value = measure.get("required", True)
            if type(required_value) is not bool:
                raise DomainRecipeError(f"{measure_context}.required 必须是布尔值")
            measures.append({
                "role": role,
                "label": _required_text(measure.get("label"), context=f"{measure_context}.label"),
                "aggregation": aggregation,
                "required": required_value,
            })
        attribution_role = str(recipe.get("attributionRole") or "").strip().lower()
        if attribution_role and attribution_role not in left_roles:
            raise DomainRecipeError(f"{context}.attributionRole 引用不存在角色：{attribution_role}")
        join_type = str(recipe.get("joinType") or "left").strip().lower()
        if join_type not in {"left", "inner"}:
            raise DomainRecipeError(f"{context}.joinType 无效：{join_type}")
        combinator = str(recipe.get("combinator") or "AND").strip().upper()
        if combinator != "AND":
            raise DomainRecipeError(f"{context}.combinator 首版只允许 AND")
        recipes.append({
            "recipeKey": recipe_key,
            "name": _required_text(recipe.get("name"), context=f"{context}.name"),
            "description": _optional_text(recipe.get("description"), context=f"{context}.description"),
            "capability": _stable_key(recipe.get("capability"), context=f"{context}.capability"),
            "leftEntityKey": left_key,
            "rightEntityKey": right_key,
            "mappings": mappings,
            "rightFilter": {
                "role": filter_role,
                "operator": filter_operator,
                "value": filter_value,
            },
            "preAggregation": {
                "measures": measures,
                "fillUnmatchedWith": _finite_number(
                    pre_payload.get("fillUnmatchedWith", 0),
                    context=f"{context}.preAggregation.fillUnmatchedWith",
                ),
            },
            "attributionRole": attribution_role,
            "joinType": join_type,
            "combinator": combinator,
        })
    return {"schemaVersion": RESOURCE_SCHEMA_VERSION, "relationshipRecipes": recipes}


def validate_analysis_recipes_resource(
    payload: Any,
    entities_resource: Mapping[str, Any],
    relationship_resource: Mapping[str, Any],
) -> dict[str, Any]:
    root = _strict_object(
        payload,
        allowed={"schemaVersion", "analysisRecipes"},
        context="analysisRecipes 资源",
    )
    _validate_schema_version(root, context="analysisRecipes 资源")
    values = root.get("analysisRecipes")
    if not isinstance(values, list):
        raise DomainRecipeError("analysisRecipes 必须是数组")
    entities = _entity_index(entities_resource)
    relationships = {
        str(item.get("recipeKey") or ""): dict(item)
        for item in relationship_resource.get("relationshipRecipes", [])
        if isinstance(item, Mapping) and item.get("recipeKey")
    }
    recipes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(values):
        context = f"analysisRecipes[{index}]"
        recipe = _strict_object(
            item,
            allowed={
                "analysisKey", "name", "description", "kind", "capability", "relationshipRecipeKey",
                "intent", "confirmationMarker", "dimensionRole", "presentation", "notes",
            },
            context=context,
        )
        analysis_key = _stable_key(recipe.get("analysisKey"), context=f"{context}.analysisKey")
        if analysis_key in seen:
            raise DomainRecipeError(f"analysisRecipes 存在重复 analysisKey：{analysis_key}")
        seen.add(analysis_key)
        kind = str(recipe.get("kind") or "").strip().lower()
        if kind not in RELATIONSHIP_ANALYSIS_KINDS:
            raise DomainRecipeError(f"{context}.kind 无效：{kind}")
        relationship_key = _stable_key(
            recipe.get("relationshipRecipeKey"),
            context=f"{context}.relationshipRecipeKey",
        )
        relationship = relationships.get(relationship_key)
        if not relationship:
            raise DomainRecipeError(f"{context} 引用不存在关系配方：{relationship_key}")
        left_entity = entities[relationship["leftEntityKey"]]
        left_roles = _role_index(left_entity)
        dimension_role = str(recipe.get("dimensionRole") or "").strip().lower()
        if dimension_role and dimension_role not in left_roles:
            raise DomainRecipeError(f"{context}.dimensionRole 引用不存在角色：{dimension_role}")
        presentation_allowed = (
            {"metricTitlePrefix", "attributionTitle", "widgetType", "valueFormat"}
            if kind == "relationship-reconciliation"
            else {"title", "subtitle", "widgetType", "orientation", "aggregation", "topN", "minSampleSize", "valueFormat", "sort"}
        )
        presentation_payload = _strict_object(
            recipe.get("presentation") or {},
            allowed=presentation_allowed,
            context=f"{context}.presentation",
        )
        widget_type = str(presentation_payload.get("widgetType") or "bar").strip().lower()
        if widget_type not in WIDGET_TYPES:
            raise DomainRecipeError(f"{context}.presentation.widgetType 无效：{widget_type}")
        value_format = str(presentation_payload.get("valueFormat") or "auto").strip().lower()
        if value_format not in VALUE_FORMATS:
            raise DomainRecipeError(f"{context}.presentation.valueFormat 无效：{value_format}")
        if kind == "relationship-reconciliation":
            presentation = {
                "metricTitlePrefix": _required_text(
                    presentation_payload.get("metricTitlePrefix"),
                    context=f"{context}.presentation.metricTitlePrefix",
                ),
                "attributionTitle": _required_text(
                    presentation_payload.get("attributionTitle"),
                    context=f"{context}.presentation.attributionTitle",
                ),
                "widgetType": widget_type,
                "valueFormat": value_format,
            }
        else:
            orientation = str(presentation_payload.get("orientation") or "horizontal").strip().lower()
            aggregation = str(presentation_payload.get("aggregation") or "match-rate").strip().lower()
            sort = str(presentation_payload.get("sort") or "desc").strip().lower()
            top_n = _integer(
                presentation_payload.get("topN"),
                context=f"{context}.presentation.topN",
                minimum=1,
                maximum=100,
            )
            minimum_sample = _integer(
                presentation_payload.get("minSampleSize"),
                context=f"{context}.presentation.minSampleSize",
                minimum=0,
                maximum=1_000_000,
            )
            if orientation not in {"horizontal", "vertical"}:
                raise DomainRecipeError(f"{context}.presentation.orientation 无效：{orientation}")
            if aggregation != "match-rate":
                raise DomainRecipeError(f"{context}.presentation.aggregation 首版只允许 match-rate")
            if sort not in {"asc", "desc"}:
                raise DomainRecipeError(f"{context}.presentation.sort 无效：{sort}")
            presentation = {
                "title": _required_text(presentation_payload.get("title"), context=f"{context}.presentation.title"),
                "subtitle": _required_text(
                    presentation_payload.get("subtitle"),
                    context=f"{context}.presentation.subtitle",
                    maximum=240,
                ),
                "widgetType": widget_type,
                "orientation": orientation,
                "aggregation": aggregation,
                "topN": top_n,
                "minSampleSize": minimum_sample,
                "valueFormat": value_format,
                "sort": sort,
            }
        intent = _validate_intent(recipe.get("intent"), context=f"{context}.intent")
        if not any(intent.values()):
            raise DomainRecipeError(f"{context}.intent 不能为空")
        recipes.append({
            "analysisKey": analysis_key,
            "name": _required_text(recipe.get("name"), context=f"{context}.name"),
            "description": _optional_text(recipe.get("description"), context=f"{context}.description"),
            "kind": kind,
            "capability": _stable_key(recipe.get("capability"), context=f"{context}.capability"),
            "relationshipRecipeKey": relationship_key,
            "intent": intent,
            "confirmationMarker": _required_text(
                recipe.get("confirmationMarker"),
                context=f"{context}.confirmationMarker",
                maximum=80,
            ),
            "dimensionRole": dimension_role,
            "presentation": presentation,
            "notes": _string_list(recipe.get("notes", []), context=f"{context}.notes", maximum_items=20, maximum_length=300),
        })
    return {"schemaVersion": RESOURCE_SCHEMA_VERSION, "analysisRecipes": recipes}


def validate_recipe_resources(resources: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    entities = validate_entities_resource(resources.get("entities", {}))
    metrics = validate_metrics_resource(resources.get("metrics", {}), entities)
    relationships = validate_relationship_recipes_resource(resources.get("relationshipRecipes", {}), entities)
    analyses = validate_analysis_recipes_resource(resources.get("analysisRecipes", {}), entities, relationships)
    return {
        "entities": entities,
        "metrics": metrics,
        "relationshipRecipes": relationships,
        "analysisRecipes": analyses,
    }


def intent_matches(prompt: str, intent: Mapping[str, Any]) -> bool:
    text = str(prompt or "").casefold()
    if any(str(term).casefold() in text for term in intent.get("not", [])):
        return False
    for group in intent.get("allGroups", []):
        if not any(str(term).casefold() in text for term in group):
            return False
    any_terms = [str(term).casefold() for term in intent.get("any", [])]
    if any_terms and not any(term in text for term in any_terms):
        return False
    thresholds = intent.get("anyThresholds", [])
    if thresholds and not any(
        sum(1 for term in threshold.get("terms", []) if str(term).casefold() in text)
        >= int(threshold.get("minimum") or 0)
        for threshold in thresholds
    ):
        return False
    return bool(intent.get("allGroups") or any_terms or thresholds)


def _entity_by_key(entities_resource: Mapping[str, Any], entity_key: str) -> dict[str, Any]:
    return next(
        (dict(item) for item in entities_resource.get("entities", []) if item.get("entityKey") == entity_key),
        {},
    )


def _role_by_key(entity: Mapping[str, Any], role_key: str) -> dict[str, Any]:
    return next((dict(item) for item in entity.get("roles", []) if item.get("roleKey") == role_key), {})


def match_role_field(
    columns: Sequence[str],
    role: Mapping[str, Any],
    *,
    prompt: str = "",
    excluded: set[str] | None = None,
) -> str:
    excluded_fields = excluded or set()
    available = {str(column).strip().casefold(): str(column) for column in columns if str(column).strip()}
    aliases = [str(alias) for alias in role.get("aliases", []) if str(alias).strip()]
    explicitly_referenced = [alias for alias in aliases if alias.casefold() in str(prompt or "").casefold()]
    for alias in [*explicitly_referenced, *aliases]:
        matched = available.get(alias.strip().casefold())
        if matched and matched not in excluded_fields:
            return matched
    return ""


def bind_entity_roles(
    columns: Sequence[str],
    entity: Mapping[str, Any],
    *,
    prompt: str = "",
) -> dict[str, Any]:
    bindings: dict[str, str] = {}
    missing_required: list[str] = []
    used: set[str] = set()
    for role in entity.get("roles", []):
        if not isinstance(role, Mapping):
            continue
        role_key = str(role.get("roleKey") or "")
        if not role_key:
            continue
        field = match_role_field(columns, role, prompt=prompt, excluded=used)
        if field:
            bindings[role_key] = field
            used.add(field)
        elif role.get("required") is True:
            missing_required.append(role_key)
    return {
        "entityKey": str(entity.get("entityKey") or ""),
        "entityName": str(entity.get("name") or ""),
        "grain": str(entity.get("grain") or ""),
        "bindings": bindings,
        "missingRequiredRoles": missing_required,
        "matched": not missing_required,
    }


def _field_ref(field: str) -> str:
    if "]" in field:
        raise DomainRecipeError("字段名包含不受支持的右方括号")
    return f"[{field}]"


def compile_calculated_field_metric(
    columns: Sequence[str],
    prompt: str,
    metric: Mapping[str, Any],
    entities_resource: Mapping[str, Any],
    *,
    require_intent: bool = True,
) -> dict[str, Any]:
    if require_intent and not intent_matches(prompt, metric.get("intent", {})):
        return {}
    entity = _entity_by_key(entities_resource, str(metric.get("entityKey") or ""))
    if not entity:
        return {}
    recipe_kind = str(metric.get("recipeKind") or "")
    inputs = metric.get("inputs") if isinstance(metric.get("inputs"), Mapping) else {}
    options = metric.get("options") if isinstance(metric.get("options"), Mapping) else {}
    used: set[str] = set()
    dependencies: list[str] = []
    bindings: dict[str, str] = {}
    for input_key, role_key in inputs.items():
        if not str(input_key).endswith("Role"):
            continue
        role = _role_by_key(entity, str(role_key))
        field = match_role_field(columns, role, prompt=prompt, excluded=used)
        if not field:
            return {}
        used.add(field)
        dependencies.append(field)
        bindings[str(input_key)] = field
    if recipe_kind == "safe-ratio":
        numerator = bindings.get("numeratorRole", "")
        denominator = bindings.get("denominatorRole", "")
        formula = f"SAFE_DIVIDE({_field_ref(numerator)},{_field_ref(denominator)})"
    elif recipe_kind == "signed-amount":
        direction = bindings.get("directionRole", "")
        amount = bindings.get("amountRole", "")
        positive = list(options.get("positiveValues") or [])
        negative = list(options.get("negativeValues") or [])
        if len(positive) != 1 or len(negative) != 1:
            return {}
        positive_value = str(positive[0]).replace('"', '""')
        negative_value = str(negative[0]).replace('"', '""')
        formula = (
            f'IF({_field_ref(direction)}="{negative_value}",-ABS({_field_ref(amount)}),'
            f'IF({_field_ref(direction)}="{positive_value}",ABS({_field_ref(amount)}),{_field_ref(amount)}))'
        )
    else:
        return {}
    return {
        "metricKey": str(metric.get("metricKey") or ""),
        "name": str(metric.get("name") or ""),
        "label": str(metric.get("name") or ""),
        "formulaText": formula,
        "valueType": "number",
        "format": dict(metric.get("format") or {}),
        "dependencies": dependencies,
        "bindings": bindings,
        "recipeKind": recipe_kind,
        "reason": str(metric.get("reason") or ""),
    }


def match_analysis_recipe(prompt: str, analysis_resource: Mapping[str, Any]) -> dict[str, Any]:
    return next(
        (
            dict(recipe)
            for recipe in analysis_resource.get("analysisRecipes", [])
            if isinstance(recipe, Mapping) and intent_matches(prompt, recipe.get("intent", {}))
        ),
        {},
    )


def compile_relationship_binding(
    tables: Sequence[Mapping[str, Any]],
    prompt: str,
    relationship_recipe: Mapping[str, Any],
    analysis_recipe: Mapping[str, Any],
    entities_resource: Mapping[str, Any],
) -> dict[str, Any]:
    left_entity = _entity_by_key(entities_resource, str(relationship_recipe.get("leftEntityKey") or ""))
    right_entity = _entity_by_key(entities_resource, str(relationship_recipe.get("rightEntityKey") or ""))
    if not left_entity or not right_entity or not analysis_recipe:
        return {}
    left_roles = _role_index(left_entity)
    right_roles = _role_index(right_entity)
    mappings = list(relationship_recipe.get("mappings") or [])
    right_filter = relationship_recipe.get("rightFilter") if isinstance(relationship_recipe.get("rightFilter"), Mapping) else {}
    pre_aggregation = relationship_recipe.get("preAggregation") if isinstance(relationship_recipe.get("preAggregation"), Mapping) else {}
    right_candidates: list[tuple[int, Mapping[str, Any], dict[str, Any]]] = []
    for table in tables:
        columns = [str(column) for column in table.get("columns", []) if str(column)]
        used: set[str] = set()
        right_mapping_fields: list[str] = []
        for mapping in mappings:
            field = match_role_field(columns, right_roles.get(str(mapping.get("rightRole") or ""), {}), prompt=prompt, excluded=used)
            if field:
                used.add(field)
            right_mapping_fields.append(field)
        filter_field = match_role_field(columns, right_roles.get(str(right_filter.get("role") or ""), {}), prompt=prompt)
        measures: list[dict[str, Any]] = []
        missing_requested_measure = False
        for measure in pre_aggregation.get("measures", []):
            role = right_roles.get(str(measure.get("role") or ""), {})
            field = match_role_field(columns, role, prompt=prompt)
            if field:
                measures.append({
                    "label": str(measure.get("label") or field),
                    "field": field,
                    "aggregation": str(measure.get("aggregation") or "sum"),
                    "outputField": field,
                    "required": bool(measure.get("required", True)),
                })
            elif bool(measure.get("required", True)) or any(
                str(alias).casefold() in prompt.casefold()
                for alias in role.get("aliases", [])
                if str(alias).strip()
            ):
                missing_requested_measure = True
        if (
            not all(right_mapping_fields)
            or not filter_field
            or not measures
            or missing_requested_measure
        ):
            continue
        table_name = str(table.get("name") or table.get("tableName") or table.get("tableKey") or "")
        score = 20 + len(measures) * 4
        if table_name and table_name.casefold() in prompt.casefold():
            score += 20
        if any(term.casefold() in table_name.casefold() for term in right_entity.get("tableTerms", [])):
            score += 8
        right_candidates.append((score, table, {
            "mappingFields": right_mapping_fields,
            "filterField": filter_field,
            "measures": measures,
        }))
    candidates: list[tuple[int, Mapping[str, Any], Mapping[str, Any], list[dict[str, str]], dict[str, Any]]] = []
    for right_score, right_table, right_meta in right_candidates:
        for left_table in tables:
            if str(left_table.get("tableKey") or "") == str(right_table.get("tableKey") or ""):
                continue
            columns = [str(column) for column in left_table.get("columns", []) if str(column)]
            used: set[str] = set()
            field_mappings: list[dict[str, str]] = []
            for index, mapping in enumerate(mappings):
                left_field = match_role_field(
                    columns,
                    left_roles.get(str(mapping.get("leftRole") or ""), {}),
                    prompt=prompt,
                    excluded=used,
                )
                if left_field:
                    used.add(left_field)
                field_mappings.append({"leftField": left_field, "rightField": right_meta["mappingFields"][index]})
            if not all(item["leftField"] and item["rightField"] for item in field_mappings):
                continue
            table_name = str(left_table.get("name") or left_table.get("tableName") or left_table.get("tableKey") or "")
            score = right_score + 20
            if table_name and table_name.casefold() in prompt.casefold():
                score += 20
            if any(term.casefold() in table_name.casefold() for term in left_entity.get("tableTerms", [])):
                score += 8
            candidates.append((score, left_table, right_table, field_mappings, right_meta))
    if not candidates:
        return {}
    candidates.sort(
        key=lambda item: (-item[0], str(item[1].get("tableKey") or ""), str(item[2].get("tableKey") or "")),
    )
    _, left_table, right_table, field_mappings, right_meta = candidates[0]
    left_columns = [str(column) for column in left_table.get("columns", []) if str(column)]
    dimension_role = str(analysis_recipe.get("dimensionRole") or relationship_recipe.get("attributionRole") or "")
    dimension_field = match_role_field(left_columns, left_roles.get(dimension_role, {}), prompt=prompt) if dimension_role else ""
    return {
        "leftTable": dict(left_table),
        "rightTable": dict(right_table),
        "fieldMappings": field_mappings,
        "relationFilters": [{
            "side": "right",
            "field": right_meta["filterField"],
            "operator": str(right_filter.get("operator") or "contains"),
            "value": str(right_filter.get("value") or ""),
            "enabled": True,
        }],
        "preAggregation": {
            "enabled": True,
            "side": "right",
            "groupFields": [item["rightField"] for item in field_mappings],
            "measures": [
                {key: value for key, value in measure.items() if key not in {"label", "required"}}
                for measure in right_meta["measures"]
            ],
            "fillUnmatchedWith": relationship_recipe.get("preAggregation", {}).get("fillUnmatchedWith", 0),
        },
        "measures": right_meta["measures"],
        "filterField": right_meta["filterField"],
        "dimensionField": dimension_field,
        "dimensionRole": dimension_role,
        "relationshipRecipe": dict(relationship_recipe),
        "analysisRecipe": dict(analysis_recipe),
    }

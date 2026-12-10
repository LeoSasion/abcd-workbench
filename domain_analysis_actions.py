from __future__ import annotations

import json
import uuid
from typing import Any

from relationship_tools import relationship_signature


SUPPORTED_RELATIONSHIP_RECIPE_KINDS = frozenset({
    "relationship-ranking",
    "relationship-reconciliation",
})


def find_reusable_relationship_for_match(
    relationships: list[dict[str, Any]],
    relationship_match: dict[str, Any],
) -> dict[str, Any] | None:
    expected = relationship_signature({
        "leftTableKey": relationship_match["leftTable"]["tableKey"],
        "rightTableKey": relationship_match["rightTable"]["tableKey"],
        "fieldMappings": relationship_match["fieldMappings"],
        "joinType": relationship_match.get("joinType") or "left",
    })
    return next((relationship for relationship in relationships if (
        relationship.get("enabled") is not False
        and relationship_signature(relationship) == expected
        and relationship.get("relationFilters") == relationship_match.get("relationFilters")
        and relationship.get("preAggregation") == relationship_match.get("preAggregation")
        and (relationship.get("validation") or {}).get("status") == "validated"
    )), None)


def _relationship_identity(
    relationship_match: dict[str, Any],
    reusable_relationship: dict[str, Any] | None,
) -> tuple[str, str]:
    left_table = relationship_match["leftTable"]
    right_table = relationship_match["rightTable"]
    relation_seed = json.dumps({
        "leftTableKey": left_table["tableKey"],
        "rightTableKey": right_table["tableKey"],
        "fieldMappings": relationship_match["fieldMappings"],
        "relationFilters": relationship_match["relationFilters"],
        "preAggregation": relationship_match["preAggregation"],
    }, ensure_ascii=False, sort_keys=True)
    generated_key = f"rel_scoped_{uuid.uuid5(uuid.NAMESPACE_URL, relation_seed).hex[:12]}"
    relation_key = str((reusable_relationship or {}).get("relationKey") or generated_key)
    left_name = str(left_table.get("name") or left_table["tableKey"])
    right_name = str(right_table.get("name") or right_table["tableKey"])
    relation_name = str((reusable_relationship or {}).get("name") or f"{left_name}-{right_name}限定复合关系")
    return relation_key, relation_name


def _save_relationship_spec(
    relationship_match: dict[str, Any],
    relation_key: str,
    relation_name: str,
) -> dict[str, Any]:
    left_table = relationship_match["leftTable"]
    right_table = relationship_match["rightTable"]
    mappings = relationship_match["fieldMappings"]
    relation_filters = relationship_match["relationFilters"]
    pre_aggregation = relationship_match["preAggregation"]
    join_type = str(relationship_match.get("joinType") or "left")
    relationship_source = relationship_match.get("relationshipRecipeSource")
    if not isinstance(relationship_source, dict):
        relationship_source = relationship_match.get("domainEnhancementSource")
    if not isinstance(relationship_source, dict):
        relationship_source = {}
    parts: list[Any] = [
        "add-relationship", "--id", relation_key, "--name", relation_name,
        "--left-table", left_table["tableKey"], "--right-table", right_table["tableKey"],
    ]
    for mapping in mappings:
        parts.extend(["--map", f"{mapping['leftField']}:{mapping['rightField']}"])
    for relation_filter in relation_filters:
        if not isinstance(relation_filter, dict) or relation_filter.get("enabled") is False:
            continue
        parts.extend(["--relation-filter", ":".join([
            str(relation_filter.get("side") or "right"),
            str(relation_filter.get("field") or ""),
            str(relation_filter.get("operator") or "equals"),
            str(relation_filter.get("value") or ""),
        ])])
    for measure in pre_aggregation.get("measures", []):
        parts.extend(["--pre-aggregate", f"{measure['field']}:{measure['aggregation']}"])
    return {
        "purpose": f"保存{left_table.get('name') or left_table['tableKey']}与{right_table.get('name') or right_table['tableKey']}的限定复合关系",
        "parts": parts,
        "writes": True,
        "action": {
            "kind": "save-relationship",
            "relationKey": relation_key,
            "name": relation_name,
            "leftTableKey": left_table["tableKey"],
            "rightTableKey": right_table["tableKey"],
            "fieldMappings": mappings,
            "relationFilters": relation_filters,
            "preAggregation": pre_aggregation,
            "joinType": join_type,
            "enabled": True,
            "domainEnhancementSource": relationship_source,
        },
    }


def _ranking_spec(
    relationship_match: dict[str, Any],
    dashboard_key: str,
    relation_key: str,
    relation_name: str,
) -> dict[str, Any]:
    left_table_key = str(relationship_match["leftTable"]["tableKey"])
    right_table_key = str(relationship_match["rightTable"]["tableKey"])
    mappings = relationship_match["fieldMappings"]
    relation_filters = relationship_match["relationFilters"]
    pre_aggregation = relationship_match["preAggregation"]
    presentation = relationship_match.get("presentation") if isinstance(relationship_match.get("presentation"), dict) else {}
    domain_source = relationship_match.get("domainEnhancementSource")
    if not isinstance(domain_source, dict):
        domain_source = {}
    sku_field = str(relationship_match.get("skuField") or mappings[-1]["leftField"])
    title = str(presentation.get("title") or "SKU退款率前十名")
    subtitle = str(presentation.get("subtitle") or "退款成功订单行数 / SKU全部订单行数")
    widget_type = str(presentation.get("widgetType") or "bar")
    aggregation = str(presentation.get("aggregation") or "match-rate")
    minimum_group_count = int(presentation.get("minSampleSize") or 0)
    top_n = int(presentation.get("topN") or 10)
    sort_direction = str(presentation.get("sort") or "desc")
    value_format = str(presentation.get("valueFormat") or "percent")
    orientation = str(presentation.get("orientation") or "horizontal")
    return {
        "purpose": f"新增排行榜：{title}",
        "parts": [
            "add-relationship-widget", "--dashboard", dashboard_key, "--type", widget_type,
            "--relationship", relation_key, "--group", f"left:{sku_field}",
            "--agg", aggregation, "--minimum-group-count", str(minimum_group_count), "--top-n", str(top_n),
            "--sort-by", "metric", "--sort-direction", sort_direction, "--value-format", value_format,
            "--decimal-places", "1", "--bar-orientation", orientation, "--ranking-mode", "ranked",
            "--title", title,
        ],
        "writes": True,
        "action": {
            "kind": "insert-widget",
            "dashboardKey": dashboard_key,
            "tableKey": left_table_key,
            "widgetType": widget_type,
            "title": title,
            "subtitle": subtitle,
            "dimension": sku_field,
            "aggregation": "avg",
            "filters": [{"field": sku_field, "operator": "notEmpty", "value": "", "enabled": True}],
            "valueFormat": value_format,
            "decimalPlaces": 1,
            "barOrientation": orientation,
            "rankingMode": "ranked",
            "sortBy": "metric",
            "sortDirection": sort_direction,
            "showDataLabel": True,
            "topN": top_n,
            "domainEnhancementSource": domain_source,
            "relationship": {
                "relationKey": relation_key,
                "relationName": relation_name,
                "leftTableKey": left_table_key,
                "rightTableKey": right_table_key,
                "fieldMappings": mappings,
                "relationFilters": relation_filters,
                "preAggregation": pre_aggregation,
                "joinType": str(relationship_match.get("joinType") or "left"),
                "groupFields": [{"side": "left", "field": sku_field}],
                "measure": None,
                "aggregation": aggregation,
                "minimumGroupCount": minimum_group_count,
            },
        },
    }


def _reconciliation_specs(
    relationship_match: dict[str, Any],
    dashboard_key: str,
    relation_key: str,
    relation_name: str,
) -> list[dict[str, Any]]:
    left_table_key = str(relationship_match["leftTable"]["tableKey"])
    right_table_key = str(relationship_match["rightTable"]["tableKey"])
    left_table_name = str(relationship_match["leftTable"].get("name") or left_table_key)
    mappings = relationship_match["fieldMappings"]
    relation_filters = relationship_match["relationFilters"]
    pre_aggregation = relationship_match["preAggregation"]
    presentation = relationship_match.get("presentation") if isinstance(relationship_match.get("presentation"), dict) else {}
    domain_source = relationship_match.get("domainEnhancementSource")
    if not isinstance(domain_source, dict):
        domain_source = {}
    refund_measures = [
        item for item in relationship_match.get("refundMeasures") or []
        if isinstance(item, dict) and str(item.get("field") or "")
    ]
    filter_rule = next((item for item in relation_filters if isinstance(item, dict) and item.get("enabled", True)), {})
    filter_operator = str(filter_rule.get("operator") or "contains")
    filter_value = str(filter_rule.get("value") or "")
    status_field = str(relationship_match.get("statusField") or "")
    value_format = str(presentation.get("valueFormat") or "currency")
    metric_title_prefix = str(presentation.get("metricTitlePrefix") or "退款成功")
    specs: list[dict[str, Any]] = []
    for item in refund_measures:
        field = str(item["field"])
        title = f"{metric_title_prefix}{str(item.get('label') or field)}"
        specs.append({
            "purpose": f"新增指标卡：{title}",
            "parts": [
                "add-widget", "--dashboard", dashboard_key, "--table", right_table_key,
                "--type", "metric", "--title", title, "--measure", field, "--agg", "sum",
                "--filter", f"{status_field}:{filter_operator}:{filter_value}", "--value-format", value_format, "--yes",
            ],
            "writes": True,
            "action": {
                "kind": "insert-widget",
                "dashboardKey": dashboard_key,
                "tableKey": right_table_key,
                "widgetType": "metric",
                "title": title,
                "measure": field,
                "aggregation": "sum",
                "filters": [{"field": status_field, "operator": filter_operator, "value": filter_value, "enabled": True}],
                "valueFormat": value_format,
                "decimalPlaces": 2,
                "domainEnhancementSource": domain_source,
            },
        })
    attribution_dimension = str(relationship_match.get("attributionDimension") or "")
    attribution_measure = str(refund_measures[0]["field"]) if refund_measures else ""
    if attribution_dimension and attribution_measure:
        title = f"按{attribution_dimension}{str(presentation.get('attributionTitle') or '统计退款成功金额')}"
        specs.append({
            "purpose": f"新增条形图：按{left_table_name}.{attribution_dimension}归因商品退款额",
            "parts": [
                "add-relationship-widget", "--dashboard", dashboard_key, "--type", "bar",
                "--relationship", relation_key, "--group", f"left:{attribution_dimension}",
                "--measure", f"right:{attribution_measure}", "--agg", "sum",
            ],
            "writes": True,
            "action": {
                "kind": "insert-widget",
                "dashboardKey": dashboard_key,
                "tableKey": left_table_key,
                "widgetType": "bar",
                "title": title,
                "dimension": attribution_dimension,
                "measure": attribution_measure,
                "aggregation": "sum",
                "valueFormat": value_format,
                "decimalPlaces": 2,
                "barOrientation": "horizontal",
                "topN": 12,
                "relationship": {
                    "relationKey": relation_key,
                    "relationName": relation_name,
                    "leftTableKey": left_table_key,
                    "rightTableKey": right_table_key,
                    "fieldMappings": mappings,
                    "relationFilters": relation_filters,
                    "preAggregation": pre_aggregation,
                    "joinType": str(relationship_match.get("joinType") or "left"),
                    "groupFields": [{"side": "left", "field": attribution_dimension}],
                    "measure": {"side": "right", "field": attribution_measure},
                    "aggregation": "sum",
                },
                "domainEnhancementSource": domain_source,
            },
        })
    return specs


def compile_relationship_recipe_action_specs(
    relationship_match: dict[str, Any],
    dashboard_key: str,
    saved_relationships: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    recipe_kind = str(relationship_match.get("recipeKind") or "")
    if not recipe_kind:
        recipe_kind = (
            "relationship-ranking"
            if relationship_match.get("analysisKind") == "sku-refund-ranking"
            else "relationship-reconciliation"
        )
    if recipe_kind not in SUPPORTED_RELATIONSHIP_RECIPE_KINDS:
        return []
    reusable = find_reusable_relationship_for_match(saved_relationships or [], relationship_match)
    relation_key, relation_name = _relationship_identity(relationship_match, reusable)
    specs = [] if reusable else [_save_relationship_spec(relationship_match, relation_key, relation_name)]
    if recipe_kind == "relationship-ranking":
        specs.append(_ranking_spec(relationship_match, dashboard_key, relation_key, relation_name))
    else:
        specs.extend(_reconciliation_specs(relationship_match, dashboard_key, relation_key, relation_name))
    return specs

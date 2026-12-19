"""Parse dashboard saves and derive widget rows and grant snapshots without writing data."""
from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from analysis_definition import build_analysis_receipt, build_definition_digest
from asset_provenance import dump_domain_enhancement_source, resolve_domain_enhancement_source
from relationship_tools import relationship_widget_analysis


class DashboardSaveError(ValueError):
    """The submitted dashboard structure is invalid."""


class DashboardAppendConflict(ValueError):
    """The saved cards no longer match the requested append or its replay."""


@dataclass(frozen=True)
class _Widget:
    key: str
    title: str
    chart_type: str
    source_key: str
    config: dict[str, Any]
    provenance: str


def _widget_analysis(widget: dict, dashboard_key: str, module_key: str, change_source: str) -> dict:
    # These client-side receipts remain subject to mandatory server reconciliation.
    analysis_definition = widget.get("analysisDefinition") if isinstance(widget.get("analysisDefinition"), dict) else None
    analysis_definition_digest = str(widget.get("analysisDefinitionDigest") or "").strip()
    analysis_receipt = widget.get("analysisReceipt") if isinstance(widget.get("analysisReceipt"), dict) else None
    if analysis_definition:
        # Both digest mismatch handling and server reconciliation build receipts from these fields.
        for name in ("metrics", "relationships", "conditions"):
            items = analysis_definition.get(name)
            if items is not None and (not isinstance(items, list) or any(not isinstance(item, dict) for item in items)):
                raise DashboardSaveError(f"组件 {module_key} 的 analysisDefinition.{name} 必须是对象数组")
        for metric in analysis_definition.get("metrics") or []:
            if metric.get("unitValidation") is not None and not isinstance(metric["unitValidation"], dict):
                raise DashboardSaveError(f"组件 {module_key} 的指标 unitValidation 必须是对象")
        reasons = analysis_definition.get("blockingReasons")
        if reasons is not None and not isinstance(reasons, list):
            raise DashboardSaveError(f"组件 {module_key} 的 analysisDefinition.blockingReasons 必须是数组")
        calculated_definition_digest = build_definition_digest(analysis_definition)
        if analysis_definition_digest and analysis_definition_digest != calculated_definition_digest:
            analysis_definition = {
                **analysis_definition,
                "status": "blocked",
                "blockingReasons": [
                    *[str(item) for item in analysis_definition.get("blockingReasons") or [] if str(item)],
                    "组件携带的分析口径摘要与定义内容不一致",
                ],
            }
            analysis_definition_digest = build_definition_digest(analysis_definition)
            analysis_definition["definitionDigest"] = analysis_definition_digest
            analysis_receipt = build_analysis_receipt(
                analysis_definition,
                status="failed",
                error="组件携带的分析口径摘要与定义内容不一致",
                receipt_key=str((analysis_receipt or {}).get("receiptKey") or ""),
            )
        else:
            analysis_definition_digest = calculated_definition_digest
    if analysis_receipt and analysis_definition_digest:
        if str(analysis_receipt.get("definitionDigest") or "") != analysis_definition_digest:
            analysis_receipt = {
                **analysis_receipt,
                "status": "failed",
                "error": "执行回执与分析口径摘要不一致",
            }
        elif change_source == "ai" and analysis_receipt.get("status") == "validated":
            analysis_receipt = {
                **analysis_receipt,
                "status": "executed",
                "assets": [{"type": "dashboard-widget", "key": module_key, "dashboardKey": dashboard_key}],
            }
    return {
        "analysisDefinition": analysis_definition,
        "analysisDefinitionDigest": analysis_definition_digest,
        "analysisReceipt": analysis_receipt,
        "analysisReceiptKey": str(widget.get("analysisReceiptKey") or (analysis_receipt or {}).get("receiptKey") or ""),
        "analysisSemanticKey": str(widget.get("analysisSemanticKey") or ""),
    }


def _prepare_widget(
    index: int, widget: dict, layout_by_id: dict, dashboard_key: str, change_source: str, timestamp: str,
) -> _Widget:
    if not isinstance(widget, dict):
        raise DashboardSaveError(f"widgets[{index}] 必须是对象")
    if isinstance(widget.get("filters"), list) and any(
        isinstance(rule, dict) and "rollingDays" in rule for rule in widget["filters"]
    ):
        raise DashboardSaveError("滚动日期仅支持看板全局筛选，请在筛选中心设置")
    module_key = str(widget.get("id", "")).strip()
    title = str(widget.get("title", "")).strip()
    chart_type = str(widget.get("type", "")).strip()
    if not module_key or not title or not chart_type:
        raise DashboardSaveError(f"widgets[{index}] 缺少 id、title 或 type")

    analysis = _widget_analysis(widget, dashboard_key, module_key, change_source)
    source = widget.get("domainEnhancementSource")
    if not isinstance(source, dict):
        source = {}
    if change_source == "human" or source.get("state") == "modified":
        provenance = resolve_domain_enhancement_source(None, source, actor=change_source, timestamp=timestamp)
    else:
        provenance = resolve_domain_enhancement_source(source, actor=change_source, timestamp=timestamp)

    # A text card can retain presentation settings but has no linked data.
    is_text_widget = chart_type == "text"
    data = {} if is_text_widget else widget
    source_key = str(data.get("tableKey") or "").strip()
    config = {
        "schemaVersion": 1,
        "subtitle": widget.get("subtitle", ""),
        "textContent": widget.get("textContent", ""),
        "dataMode": data.get("dataMode", "table"),
        "viewKey": data.get("viewKey", ""),
        "relationship": data.get("relationship"),
        "dimension": data.get("dimension", ""),
        "secondaryDimension": data.get("secondaryDimension", ""),
        "timeGrain": data.get("timeGrain", ""),
        "measure": data.get("measure", ""),
        "secondaryMeasure": data.get("secondaryMeasure", ""),
        "secondaryAggregation": data.get("secondaryAggregation", ""),
        "histogramBins": data.get("histogramBins", 12),
        "metricKey": data.get("metricKey", ""),
        "metricName": data.get("metricName", ""),
        "metricFormulaText": data.get("metricFormulaText", ""),
        "metricFormulaName": data.get("metricFormulaName", ""),
        "metricFormulaDraftPrompt": data.get("metricFormulaDraftPrompt", ""),
        "aggregation": "count" if is_text_widget else widget.get("aggregation", ""),
        "sortBy": widget.get("sortBy", "metric"),
        "sortDirection": widget.get("sortDirection", "desc"),
        "topN": widget.get("topN", 12),
        "valueFormat": widget.get("valueFormat", "auto"),
        "decimalPlaces": widget.get("decimalPlaces", 2),
        "tableColumnLimit": widget.get("tableColumnLimit", 6),
        "slicerDisplay": widget.get("slicerDisplay", "list"),
        "slicerMultiSelect": widget.get("slicerMultiSelect", False),
        "slicerSearchable": widget.get("slicerSearchable", True),
        "filters": data.get("filters", []),
        "showLegend": widget.get("showLegend", True),
        "showAxis": widget.get("showAxis", True),
        "showDataLabel": widget.get("showDataLabel", False),
        "rankingMode": widget.get("rankingMode", "standard"),
        "xAxisTitle": widget.get("xAxisTitle", ""),
        "yAxisTitle": widget.get("yAxisTitle", ""),
        "legendTitle": widget.get("legendTitle", ""),
        "colorPalette": widget.get("colorPalette", "default"),
        "barOrientation": widget.get("barOrientation", "vertical"),
        "lineSmooth": widget.get("lineSmooth", True),
        "areaFill": widget.get("areaFill", False),
        "pieShape": widget.get("pieShape", "donut"),
        "crossFilter": False if is_text_widget else widget.get("crossFilter", True),
        "drillDown": False if is_text_widget else widget.get("drillDown", True),
        "globalFilterTarget": data.get("globalFilterTarget", False),
        **analysis,
        "layout": layout_by_id.get(module_key, {}),
    }
    return _Widget(module_key, title, chart_type, source_key, config, dump_domain_enhancement_source(provenance))


def _prepare_filter(index: int, item: dict, widget_ids: set[str]) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise DashboardSaveError(f"filters[{index}] 必须是对象")
    field = str(item.get("field", "")).strip()
    if not field:
        raise DashboardSaveError(f"filters[{index}] 缺少 field")
    target_mode = "selected" if str(item.get("targetMode", "")).strip() == "selected" else "compatible"
    origin = str(item.get("origin", "")).strip()
    if origin not in {"filter-center", "interactive-filter"}:
        origin = "filter-center"
    source_id = str(item.get("sourceWidgetId", "")).strip()
    rule = {
        "id": str(item.get("id", "") or uuid.uuid4().hex[:10]),
        "field": field,
        "operator": str(item.get("operator", "contains")).strip(),
        "value": str(item.get("value", "")),
        "enabled": bool(item.get("enabled", True)),
        "sourceTableKey": str(item.get("sourceTableKey", "")).strip(),
        "sourceWidgetId": source_id if source_id in widget_ids else "",
        "origin": origin,
        "targetMode": target_mode,
    }
    if target_mode == "selected":
        targets = item.get("targetWidgetIds")
        ids = (str(key).strip() for key in targets) if isinstance(targets, list) else ()
        rule["targetWidgetIds"] = list(dict.fromkeys(key for key in ids if key in widget_ids))
    if "rollingDays" in item:
        rule["rollingDays"] = item["rollingDays"]
    return rule


WidgetRows = list[tuple[Any, ...]]


@dataclass(frozen=True)
class DashboardSave:
    dashboard_key: str
    name: str
    canvas_width_mode: str
    widgets: list[_Widget]
    filters: list[dict[str, Any]]
    retained_ids: list[str] | None
    timestamp: str

    def config(self, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Apply the same name and sort defaults for the proposal and the committed save."""
        fallback = "默认仪表盘" if self.dashboard_key == "default" else self.dashboard_key
        return {
            "schemaVersion": 1,
            "name": self.name or previous.get("name") or fallback,
            "canvasWidthMode": self.canvas_width_mode,
            "filters": self.filters,
            "sort": previous.get("sort", 10),
        }

    def widget_rows(self, normalize_relationship: Callable[[dict, str], dict]) -> WidgetRows:
        """Resolve relationships in the caller's workspace before encoding the rows."""
        rows = []
        for index, widget in enumerate(self.widgets, 1):
            config = widget.config
            if config["dataMode"] == "relationship":
                raw = config["relationship"]
                if not isinstance(raw, dict):
                    raise ValueError(f"关系组件 {widget.key} 缺少有效 relationship 配置")
                relation_key = str(raw.get("relationKey") or "").strip()
                relationship = normalize_relationship(deepcopy(raw), relation_key)
                if not relation_key:
                    relationship.pop("relationKey", None)
                relationship.update(relationship_widget_analysis(raw))
                config = {**config, "relationship": relationship}
            rows.append((
                self.dashboard_key, widget.key, widget.title, widget.chart_type, widget.source_key,
                json.dumps(config, ensure_ascii=False, separators=(",", ":")),
                1, index * 10, widget.provenance, self.timestamp, self.timestamp,
            ))
        return rows

    def grant_proposal(
        self, rows: WidgetRows, current: Mapping[str, Any], saved: list[dict],
    ) -> tuple[WidgetRows, dict[str, Any]]:
        """Build the proposed snapshot from reconciled rows. Authorization stays with the caller."""
        previous = current.get("config")
        if not isinstance(previous, Mapping):
            previous = {}
        state = deepcopy(self.config(previous))
        retained = []
        if self.retained_ids is not None:
            retained = _retained_widgets(saved, self.retained_ids, rows)
            last_sort = max((int(item["排序"] or 0) for item in retained), default=0)
            rows = [(*row[:7], last_sort + row[7], *row[8:]) for row in rows]

            # Older CLI snapshots omit defaults supplied by the catalog. Match their
            # exact shape without changing the submitted filters or stored config.
            if "canvasWidthMode" not in previous and self.canvas_width_mode == "stretch":
                state.pop("canvasWidthMode")
            existing_filters = previous.get("filters")
            if isinstance(existing_filters, list):
                for proposed, original in zip(state["filters"], existing_filters):
                    if (isinstance(original, dict) and "sourceWidgetId" not in original
                            and proposed["sourceWidgetId"] == "" and proposed["origin"] == "filter-center"):
                        proposed.pop("sourceWidgetId")

        return rows, {
            "dashboardKey": self.dashboard_key,
            "config": state,
            "widgets": retained + [
                {
                    "模块键": str(row[1]),
                    "标题": str(row[2]),
                    "图表类型": str(row[3]),
                    "数据源键": str(row[4]),
                    "配置JSON": str(row[5]),
                    "启用": row[6],
                    "排序": row[7],
                    "领域增强来源JSON": str(row[8]),
                }
                for row in rows
            ],
        }


def _retained_widgets(saved: list[dict], retained_ids: list[str], rows: WidgetRows) -> list[dict]:
    # The client sees only enabled cards, but the grant covers the entire baseline.
    saved_ids = [item["模块键"] for item in saved if item["启用"] == 1]
    if saved_ids == retained_ids:
        return saved
    # An exact replay may already have the appended cards at the tail. The caller
    # still checks the original grant, request digest and persisted version.
    appended_ids = [row[1] for row in rows]
    if saved_ids != retained_ids + appended_ids:
        raise DashboardAppendConflict("已保存组件发生变化，请刷新看板后重新确认")
    if [item["模块键"] for item in saved[-len(rows):]] != appended_ids:
        raise DashboardAppendConflict("追加组件顺序已变化，请重新确认")
    return saved[:-len(rows)]


def normalize_canvas_width_mode(value: Any) -> str:
    mode = str(value or "stretch").strip()
    return mode if mode in {"stretch", "center"} else "stretch"


def prepare_dashboard_save(
    payload: dict, *, dashboard_key: str, change_source: str, timestamp: str, retained_ids: list[str] | None,
) -> DashboardSave:
    """Parse the submitted cards after the append-mode check. An empty retained list still means append."""
    widgets = payload.get("widgets", [])
    layout = payload.get("layout", [])
    filters = payload.get("filters", [])
    if not isinstance(widgets, list):
        raise DashboardSaveError("widgets 必须是数组")
    if not isinstance(layout, list):
        raise DashboardSaveError("layout 必须是数组")
    if not isinstance(filters, list):
        raise DashboardSaveError("filters 必须是数组")
    if any(not isinstance(item, dict) for item in layout):
        raise DashboardSaveError("layout 每一项必须是对象")

    layout_by_id = {str(item.get("i", "")): item for item in layout if str(item.get("i", "")).strip()}
    cards = [
        _prepare_widget(index, widget, layout_by_id, dashboard_key, change_source, timestamp)
        for index, widget in enumerate(widgets)
    ]
    widget_ids = {card.key for card in cards}
    if retained_ids is not None:
        if (not cards or len(set(retained_ids)) != len(retained_ids)
                or widget_ids.intersection(retained_ids) or set(layout_by_id) != widget_ids):
            raise DashboardSaveError("追加请求只能提交新增组件及其布局")
        widget_ids.update(retained_ids)

    return DashboardSave(
        dashboard_key=dashboard_key,
        name=str(payload.get("dashboardName") or "").strip(),
        canvas_width_mode=normalize_canvas_width_mode(payload.get("canvasWidthMode")),
        widgets=cards,
        filters=[_prepare_filter(index, item, widget_ids) for index, item in enumerate(filters)],
        retained_ids=retained_ids,
        timestamp=timestamp,
    )

"""看板组件的字段选择、改绑和推荐规则，独立于命令行参数和数据读取。"""
from __future__ import annotations

from typing import Any

from analysis_matching import is_business_dimension_id, is_date_like_column
from chart_capabilities import load_chart_capabilities, validate_chart_request
from formula_engine import FormulaError, parse_and_validate_formula


CHART_CAPABILITY_REGISTRY = load_chart_capabilities()
VALID_WIDGET_TYPES = {
    str(item.get("type") or "")
    for item in CHART_CAPABILITY_REGISTRY.get("capabilities") or []
    if isinstance(item, dict)
    and item.get("type")
    and not (isinstance(item.get("constraints"), dict) and item["constraints"].get("savedViewOnly") is True)
}
VALID_RELATIONSHIP_WIDGET_TYPES = {
    str(item.get("type") or "")
    for item in CHART_CAPABILITY_REGISTRY.get("capabilities") or []
    if isinstance(item, dict)
    and isinstance(item.get("constraints"), dict)
    and item["constraints"].get("supportsRelationship") is True
}
VALID_WIDGET_AGGREGATIONS = {"count", "count-distinct", "sum", "avg", "max", "min"}
VALID_TIME_GRAINS = {"day", "month", "quarter", "year"}


class WidgetConfigError(ValueError):
    """组件字段、公式或图表能力约束不满足。"""


def default_widget_layout(widget_type: str, widget_id: str, index: int) -> dict[str, int | str]:
    fallback_y = (index // 2) * 6
    if widget_type == "metric":
        return {"i": widget_id, "x": (index * 3) % 12, "y": fallback_y, "w": 3, "h": 4, "minW": 2, "minH": 4}
    if widget_type == "slicer":
        return {"i": widget_id, "x": (index * 4) % 12, "y": fallback_y, "w": 4, "h": 5, "minW": 3, "minH": 4}
    if widget_type == "table":
        return {"i": widget_id, "x": 0, "y": fallback_y + 3, "w": 8, "h": 8, "minW": 5, "minH": 6}
    if widget_type == "text":
        return {"i": widget_id, "x": (index * 4) % 12, "y": fallback_y, "w": 4, "h": 4, "minW": 3, "minH": 3}
    return {"i": widget_id, "x": (index * 6) % 12, "y": fallback_y, "w": 6, "h": 7, "minW": 4, "minH": 5}


def infer_widget_dimension(widget_type: str, columns: list[str], dimensions: list[str]) -> str:
    fallback = (dimensions or columns or [""])[0]
    if widget_type == "line":
        return next((column for column in columns if is_date_like_column(column)), fallback)
    if widget_type in {"bar", "pie", "slicer"}:
        return next((field for field in dimensions if not is_date_like_column(field)), fallback)
    return fallback


def validate_widget_fields(
    fields: dict[str, Any],
    *,
    columns: list[str],
    metric_columns: list[str],
    current: dict[str, Any] | None = None,
) -> None:
    """编辑时只校验传入的字段，次字段与本次选定或保留的主字段比较。"""
    current = current or {}
    dimension = fields.get("dimension")
    secondary_dimension = fields.get("secondaryDimension")
    measure = fields.get("measure")
    secondary_measure = fields.get("secondaryMeasure")
    if dimension and dimension not in columns:
        raise WidgetConfigError(f"维度字段不存在：{dimension}")
    if secondary_dimension:
        if secondary_dimension not in columns:
            raise WidgetConfigError(f"系列/层级维度字段不存在：{secondary_dimension}")
        if secondary_dimension == fields.get("dimension", current.get("dimension")):
            raise WidgetConfigError("主维度和系列/层级维度不能相同")
    if measure and measure not in metric_columns:
        raise WidgetConfigError(f"指标字段不存在：{measure}")
    if secondary_measure:
        if secondary_measure not in metric_columns:
            raise WidgetConfigError(f"第二指标字段不存在：{secondary_measure}")
        if secondary_measure == fields.get("measure", current.get("measure")):
            raise WidgetConfigError("散点图 X/Y 指标不能相同")


def resolve_widget_fields(
    widget_type: str,
    *,
    has_source: bool,
    columns: list[str],
    metric_columns: list[str],
    measures: list[str],
    dimensions: list[str],
    dimension: str,
    secondary_dimension: str,
    measure: str,
    secondary_measure: str,
    aggregation: str,
    metric_formula_text: str,
    time_grain: str | None,
) -> dict[str, Any]:
    """为新组件选择默认字段并按图表能力核对最终口径。"""
    explicit_dimension = bool(dimension)
    explicit_measure = bool(measure)
    if widget_type in {"metric", "histogram"}:
        dimension = ""
    elif not dimension:
        dimension = infer_widget_dimension(widget_type, columns, dimensions)
    if not measure and widget_type != "slicer" and measures:
        measure = measures[0]
    if not aggregation:
        use_count = widget_type in {"slicer", "table", "text", "histogram"} or not measure
        aggregation = "count" if use_count else "sum"
    if aggregation not in VALID_WIDGET_AGGREGATIONS:
        raise WidgetConfigError(f"不支持的组件聚合方式：{aggregation}")
    if aggregation == "count" and widget_type != "histogram":
        measure = ""
    if has_source:
        validate_widget_fields(
            {"dimension": dimension, "secondaryDimension": secondary_dimension,
             "measure": measure, "secondaryMeasure": secondary_measure},
            columns=columns, metric_columns=metric_columns,
        )
        if widget_type in {"stacked-bar", "heatmap"} and not secondary_dimension:
            secondary_dimension = next((field for field in dimensions if field != dimension), "")
            if not secondary_dimension:
                raise WidgetConfigError("堆叠条形图和热力图需要两个不同维度")
        if widget_type == "scatter" and not secondary_measure:
            secondary_measure = next((field for field in measures if field != measure), "")
            if not measure or not secondary_measure:
                raise WidgetConfigError("散点图需要两个不同数值指标")
        if widget_type == "histogram" and not measure:
            raise WidgetConfigError("直方图需要一个数值字段")
        if metric_formula_text:
            if widget_type in {"text", "table", "slicer", "scatter", "histogram"}:
                raise WidgetConfigError("文本、明细表、切片器、散点图和直方图不支持公式计算")
            try:
                parse_and_validate_formula(metric_formula_text, mode="aggregate", available_fields=set(metric_columns))
            except FormulaError as error:
                raise WidgetConfigError(f"公式计算无效：{error}") from error
            measure = ""
    if widget_type in {"text", "table"} and not explicit_dimension:
        dimension = ""
    if widget_type in {"slicer", "text", "table"} and not explicit_measure:
        measure = ""
    if time_grain is None:
        time_grain = "month" if widget_type == "line" and dimension and is_date_like_column(dimension) else ""
    if time_grain and time_grain not in VALID_TIME_GRAINS:
        raise WidgetConfigError("时间粒度只支持 day/month/quarter/year")
    dimension_count = len([field for field in (dimension, secondary_dimension) if field])
    if widget_type in {"metric", "histogram"}:
        dimension_count = 0
    if widget_type == "metric":
        measure_count = 1
    elif widget_type == "histogram":
        measure_count = 1 if measure else 0
    else:
        measure_count = len([field for field in (metric_formula_text or measure, secondary_measure) if field])
        if not measure_count and widget_type not in {"slicer", "text", "table"}:
            measure_count = 1
    capability_check = validate_chart_request(
        widget_type,
        dimension_count=dimension_count,
        measure_count=measure_count,
        registry=CHART_CAPABILITY_REGISTRY,
    )
    if not capability_check["ok"]:
        raise WidgetConfigError("；".join(issue["message"] for issue in capability_check["issues"]))
    return {
        "dimension": dimension,
        "secondaryDimension": secondary_dimension,
        "timeGrain": time_grain,
        "measure": measure,
        "secondaryMeasure": secondary_measure,
        "aggregation": aggregation,
    }


def build_widget_title_from_config(widget_type: str, config: dict[str, Any], *, detailed: bool = True) -> str:
    dimension = str(config.get("dimension", "") or "")
    secondary_dimension = str(config.get("secondaryDimension", "") or "")
    measure = str(config.get("measure", "") or "")
    secondary_measure = str(config.get("secondaryMeasure", "") or "")
    aggregation = str(config.get("aggregation", "") or "")
    if widget_type == "metric":
        return "记录数" if aggregation == "count" or not measure else f"{measure} 汇总"
    if widget_type == "line":
        if detailed and dimension and measure:
            return f"{dimension} {measure}趋势"
        if not dimension:
            return "折线图"
        return f"{dimension} 记录趋势" if detailed else f"{dimension} 趋势"
    if widget_type == "bar":
        if detailed and dimension and measure:
            return f"{dimension} {measure}排行"
        return f"{dimension} 分布" if dimension else "柱状图"
    if widget_type == "pie":
        if detailed and dimension and measure:
            return f"{dimension} {measure}构成"
        return f"{dimension} 构成" if dimension else "饼图"
    if widget_type == "stacked-bar":
        return f"{dimension}按{secondary_dimension}构成" if dimension and secondary_dimension else "堆叠条形图"
    if widget_type == "scatter":
        return f"{measure}与{secondary_measure}关系" if measure and secondary_measure else "散点图"
    if widget_type == "heatmap":
        return f"{dimension}与{secondary_dimension}热力" if dimension and secondary_dimension else "热力图"
    if widget_type == "waterfall":
        return f"{dimension}增减贡献" if dimension else "瀑布图"
    if widget_type == "treemap":
        return f"{dimension}层级构成" if dimension else "矩形树图"
    if widget_type == "histogram":
        return f"{measure}分布" if measure else "直方图"
    if widget_type == "slicer":
        return f"{dimension} 筛选器" if dimension else "切片器"
    if widget_type == "table":
        return "明细表"
    if widget_type == "text":
        return "文本"
    return widget_type or "组件"


def retarget_widget_fields(
    widget_type: str,
    config: dict[str, Any],
    *,
    columns: list[str],
    metric_columns: list[str],
    measures: list[str],
    dimensions: list[str],
    has_measure_override: bool = False,
) -> dict[str, Any]:
    """更换数据源时保留兼容字段，在单组件显式覆盖指标前按原指标推断第二指标。"""
    next_config = dict(config)
    if widget_type in {"metric", "histogram", "text", "table"}:
        next_config["dimension"] = ""
    else:
        current_dimension = str(next_config.get("dimension", "") or "")
        if not current_dimension or current_dimension not in columns:
            next_config["dimension"] = infer_widget_dimension(widget_type, columns, dimensions)

    current_aggregation = str(next_config.get("aggregation", "") or "")
    current_measure = str(next_config.get("measure", "") or "")
    if widget_type in {"slicer", "text", "table"}:
        if not has_measure_override:
            next_config["measure"] = ""
        next_config.setdefault("aggregation", "count")
    elif current_aggregation == "count" and widget_type != "histogram":
        if not has_measure_override:
            next_config["measure"] = ""
        next_config["aggregation"] = "count"
    elif not current_measure or current_measure not in metric_columns:
        next_measure = measures[0] if measures else ""
        next_config["measure"] = next_measure
        next_config["aggregation"] = (
            current_aggregation
            if current_aggregation in VALID_WIDGET_AGGREGATIONS and current_aggregation != "count" and next_measure
            else "sum" if next_measure else "count"
        )

    if widget_type in {"stacked-bar", "heatmap", "treemap"}:
        current_secondary_dimension = str(next_config.get("secondaryDimension", "") or "")
        if current_secondary_dimension not in columns or current_secondary_dimension == next_config.get("dimension"):
            next_config["secondaryDimension"] = next(
                (field for field in dimensions if field != next_config.get("dimension")),
                "",
            )
    else:
        next_config["secondaryDimension"] = ""
    if widget_type == "scatter":
        current_secondary_measure = str(next_config.get("secondaryMeasure", "") or "")
        if current_secondary_measure not in metric_columns or current_secondary_measure == next_config.get("measure"):
            next_config["secondaryMeasure"] = next(
                (field for field in measures if field != next_config.get("measure")),
                "",
            )
    else:
        next_config["secondaryMeasure"] = ""
    return next_config


def retarget_widget_config_to_table(
    widget_type: str,
    config: dict[str, Any],
    *,
    columns: list[str],
    metric_columns: list[str],
    measures: list[str],
    dimensions: list[str],
    subtitle: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    next_config = dict(config)
    next_config["schemaVersion"] = 1
    next_config["dataMode"] = "table"
    next_config["viewKey"] = ""
    next_config.pop("relationship", None)
    changes: dict[str, Any] = {
        "removedFilters": [],
        "dimensionBefore": str(next_config.get("dimension", "") or ""),
        "measureBefore": str(next_config.get("measure", "") or ""),
        "aggregationBefore": str(next_config.get("aggregation", "") or ""),
    }
    next_config = retarget_widget_fields(
        widget_type, next_config, columns=columns, metric_columns=metric_columns,
        measures=measures, dimensions=dimensions,
    )
    retained_filters = []
    for item in next_config.get("filters") if isinstance(next_config.get("filters"), list) else []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field", "") or "")
        if field and field in columns:
            retained_filters.append(item)
        else:
            changes["removedFilters"].append(field or "<空字段>")
    next_config["filters"] = retained_filters
    next_config["subtitle"] = subtitle
    changes["dimensionAfter"] = str(next_config.get("dimension", "") or "")
    changes["measureAfter"] = str(next_config.get("measure", "") or "")
    changes["aggregationAfter"] = str(next_config.get("aggregation", "") or "")
    changes["titleAfter"] = build_widget_title_from_config(widget_type, next_config)
    return next_config, changes


def recommend_widget_configs(
    table_name: str,
    measures: list[str],
    date_dimensions: list[str],
    dimension_summaries: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    """按原始字段顺序生成建议。未指定的数值格式留空，供调用方区分显式 auto。"""
    recommendations: list[dict[str, Any]] = []

    def add(
        widget_type: str,
        reason: str,
        *,
        title: str = "",
        dimension: str = "",
        measure: str = "",
        aggregation: str = "count",
        top_n: int | None = 12,
        value_format: str = "",
    ) -> None:
        if len(recommendations) >= limit:
            return
        candidate = {
            "type": widget_type,
            "title": title,
            "dimension": dimension,
            "measure": measure,
            "aggregation": aggregation,
            "topN": top_n,
            "valueFormat": value_format,
            "reason": reason,
        }
        if not title:
            candidate["title"] = build_widget_title_from_config(widget_type, candidate)
        recommendations.append(candidate)

    add("metric", "先放一个总记录数，方便确认当前看板筛选后还剩多少明细。", top_n=None, value_format="plain")
    for measure in measures[:3]:
        add(
            "metric", "数值字段适合做指标卡，快速查看总额或总量。",
            measure=measure, aggregation="sum", top_n=None, value_format="auto",
        )

    eligible = [
        item for item in dimension_summaries
        if int(item["distinctCountCapped"]) > 1
        and (not item["isIdentifier"] or is_business_dimension_id(str(item["field"])))
    ]
    categories = [item for item in eligible if not item["isDateLike"]]
    broad_dimensions = [item["field"] for item in (categories or eligible)]
    low_cardinality = [item["field"] for item in categories if int(item["distinctCountCapped"]) <= 30]

    primary_measure = measures[0] if measures else ""
    if primary_measure:
        if date_dimensions:
            add(
                "line", "时间字段适合做趋势图，用来观察金额或数量随时间变化。",
                dimension=date_dimensions[0], measure=primary_measure, aggregation="sum", top_n=30,
            )
        for dimension in broad_dimensions[:3]:
            add(
                "bar", "分类字段加数值字段适合做排行图，用来发现贡献最高的类别。",
                dimension=dimension, measure=primary_measure, aggregation="sum",
            )
        for dimension in low_cardinality[:2]:
            add(
                "pie", "分类数量不多时适合做构成图，看各类别占比。",
                dimension=dimension, measure=primary_measure, aggregation="sum", top_n=10,
            )
    else:
        for dimension in broad_dimensions[:3]:
            add(
                "bar", "没有可靠数值指标时，先按分类统计记录数。",
                title=f"{dimension} 记录数排行", dimension=dimension, value_format="plain",
            )
    for dimension in low_cardinality[:2]:
        add(
            "slicer", "常用分类字段适合作为切片器，方便查看时快速筛选其他图表。",
            dimension=dimension, top_n=8, value_format="plain",
        )
    add("table", "明细表方便从汇总结果下钻回原始记录。", title=f"{table_name} 明细", top_n=None)
    return recommendations

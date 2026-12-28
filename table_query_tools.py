import json
import math
import re
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Any, Iterator, Mapping

from calculated_fields import (
    analysis_field_names,
    calculated_field_query_cache,
    field_expression,
    list_calculated_fields,
    numeric_field_expression,
)
from bi_metadata import read_metric
from formula_engine import FormulaError, ast_dependencies, ast_to_sql, parse_and_validate_formula
from relationship_tools import (
    FILTER_OPERATOR_ALIASES,
    build_relation_condition,
    build_right_relation_cte_definitions,
    datetime_parameter_expr,
    group_value_sql,
    is_date_filter,
    relationship_field_calculation_capabilities,
    normalize_pre_aggregation,
    normalize_filter_operator,
    normalize_date_boundary,
    normalize_relation_filters,
    normalize_relationship_mappings,
    numeric_filter_parameter,
    parse_filter_values,
    parse_range_values,
    passthrough_unique_match_conflicts,
    period_timestamp_sql,
    projected_measure_is_date,
    qualified,
    require_pre_aggregation_field_types,
    right_measure_sql,
)
from sqlite_helpers import quote_identifier, stripped_text_sql, row_to_dict, table_columns, table_exists
from workspace_schema import RELATION_TABLE
from workspace_database import duckdb_identifier_key


VALID_TABLE_AGGREGATIONS = {"count", "count-distinct", "sum", "avg", "min", "max"}
_QUERY_NUMERIC_CACHE: ContextVar[
    dict[tuple[int, str, str], bool] | None
] = ContextVar("table-query-numeric-cache", default=None)


@contextmanager
def table_query_plan_cache() -> Iterator[None]:
    """Scope metadata and field-type inference caches to one query plan."""

    existing = _QUERY_NUMERIC_CACHE.get()
    if existing is not None:
        with calculated_field_query_cache():
            yield
        return
    token = _QUERY_NUMERIC_CACHE.set({})
    try:
        with calculated_field_query_cache():
            yield
    finally:
        _QUERY_NUMERIC_CACHE.reset(token)
VALID_TIME_GRAINS = {"day", "month", "quarter", "year"}


def _detail_projection(mappings, scope, left_columns, right_columns, claimed):
    if not isinstance(mappings, list) or not isinstance(scope, dict):
        return None
    try:
        mappings = normalize_relationship_mappings(mappings, left_columns, right_columns)
        filters = normalize_relation_filters(scope.get("relationFilters"), left_columns, right_columns)
        if any(item["side"] != "right" for item in filters):
            return None
        aggregation = normalize_pre_aggregation(scope.get("preAggregation"), mappings, right_columns)
    except (TypeError, ValueError):
        return None
    if not aggregation:
        return None
    measures = []
    for measure in aggregation["measures"]:
        key = duckdb_identifier_key(measure["outputField"])
        if key not in claimed:
            claimed.add(key)
            measures.append(measure)
    if measures:
        return {"mappings": mappings, "relationFilters": filters,
                "preAggregation": {**aggregation, "measures": measures}}
    return None


def detail_field_sources(payload):
    """Use the query planner's field ownership rules on the already loaded schema."""
    sources, claimed = {}, {}
    tables = dict(payload["tableColumns"])
    tables.update({item["tableKey"]: item["columns"] for item in payload["config"].get("referenceSources", [])
                   if item.get("exists")})
    for model in payload["config"]["relationships"]:
        left, right = model["leftTableKey"], model["rightTableKey"]
        if (not model["enabled"] or not model.get("preAggregation")
                or str(model["joinType"] or "left").strip().lower() not in {"left", "lookup"}
                or left not in tables or right not in tables):
            continue
        if left not in claimed:
            native = ["id", *tables[left], *payload.get("calculatedFields", {}).get(left, [])]
            claimed[left] = {duckdb_identifier_key(field) for field in native}
        projection = _detail_projection(model["fieldMappings"], model, tables[left], tables[right], claimed[left])
        if projection:
            for item in projection["preAggregation"]["measures"]:
                sources.setdefault(left, {})[item["outputField"]] = model["relationKey"]
    return sources


def external_detail_relationships(
    connection: sqlite3.Connection,
    table_key: str,
    native_analysis_fields: list[str],
) -> list[dict[str, Any]]:
    if not table_exists(connection, RELATION_TABLE):
        return []
    left_columns = table_columns(connection, table_key)
    claimed_fields = {duckdb_identifier_key(field) for field in [*left_columns, *native_analysis_fields]}
    relationships: list[dict[str, Any]] = []
    rows = connection.execute(
        f"""
        SELECT "关系键", "关系名称", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型"
        FROM {quote_identifier(RELATION_TABLE)}
        WHERE "左数据表键" = ? AND "启用" = 1
        ORDER BY "排序", "id"
        """,
        (table_key,),
    ).fetchall()
    for row in rows:
        join_type = str(row["连接类型"] or "left").strip().lower()
        if join_type not in {"left", "lookup"}:
            continue
        right_table_key = str(row["右数据表键"] or "").strip()
        if not right_table_key or not table_exists(connection, right_table_key):
            continue
        try:
            raw_mappings = json.loads(row["字段映射JSON"] or "[]")
            scope = json.loads(row["关系作用域JSON"] or "{}")
        except (TypeError, ValueError):
            continue
        projection = _detail_projection(raw_mappings, scope, left_columns, table_columns(connection, right_table_key), claimed_fields)
        if not projection:
            continue
        relationships.append({
            "relationKey": str(row["关系键"] or ""),
            "name": str(row["关系名称"] or ""),
            "rightTableKey": right_table_key,
            **projection,
        })
    return relationships


def queryable_analysis_field_names(
    connection: sqlite3.Connection,
    table_key: str,
    raw_columns: list[str] | None = None,
) -> list[str]:
    names = analysis_field_names(connection, table_key, raw_columns)
    relationships = external_detail_relationships(connection, table_key, names)
    for relationship in relationships:
        for measure in relationship["preAggregation"]["measures"]:
            output_field = measure["outputField"]
            if output_field not in names:
                names.append(output_field)
    return names


def build_external_detail_source(
    connection: sqlite3.Connection,
    table_key: str,
    relationships: list[dict[str, Any]],
    required_fields: set[str],
) -> tuple[str, list[Any], str, set[str], set[str]]:
    active_relationships = []
    for relationship in relationships:
        measures = [
            measure
            for measure in relationship["preAggregation"]["measures"]
            if measure["outputField"] in required_fields
        ]
        if measures:
            active_relationships.append({
                **relationship,
                "preAggregation": {**relationship["preAggregation"], "measures": measures},
            })
    if not active_relationships:
        return "", [], quote_identifier(table_key), set(), set()

    definitions: list[str] = []
    definition_params: list[Any] = []
    select_parts = ["l.*"]
    join_parts: list[str] = []
    external_fields: set[str] = set()
    numeric_external_fields: set[str] = set()
    for index, relationship in enumerate(active_relationships):
        require_pre_aggregation_field_types(
            connection,
            relationship["rightTableKey"],
            relationship["preAggregation"],
        )
        passthrough_conflicts = passthrough_unique_match_conflicts(
            connection,
            table_key,
            relationship["rightTableKey"],
            relationship["mappings"],
            relationship["relationFilters"],
            relationship["preAggregation"],
        )
        if passthrough_conflicts:
            raise ValueError(
                f"关系“{relationship['name']}”的“不计算（唯一匹配）”发现 "
                f"{passthrough_conflicts} 组右表关联键匹配多行；请先修正关系"
            )
        prefix = f"external_{index}"
        relation_alias = f"er{index}"
        relation_name = f"{prefix}_relation"
        cte_definitions, cte_params, _ = build_right_relation_cte_definitions(
            relationship["rightTableKey"],
            relationship["mappings"],
            relationship["relationFilters"],
            relationship["preAggregation"],
            cte_prefix=prefix,
        )
        definitions.extend(cte_definitions)
        definition_params.extend(cte_params)
        join_parts.append(
            f"LEFT JOIN {relation_name} AS {relation_alias} ON "
            f"{build_relation_condition(relationship['mappings'], 'l', relation_alias, right_keys_non_empty=True)}"
        )
        match_field = relationship["mappings"][0]["rightField"]
        passthrough_fields = [
            measure["field"]
            for measure in relationship["preAggregation"]["measures"]
            if measure["aggregation"] == "none"
        ]
        passthrough_capabilities = relationship_field_calculation_capabilities(
            connection, relationship["rightTableKey"], passthrough_fields,
        )
        for measure in relationship["preAggregation"]["measures"]:
            output_field = measure["outputField"]
            external_fields.add(output_field)
            select_parts.append(
                f"{right_measure_sql(relation_alias, match_field, measure)} AS {quote_identifier(output_field)}"
            )
            if measure["aggregation"] != "none" or passthrough_capabilities[measure["field"]]["numeric"]:
                numeric_external_fields.add(output_field)

    source_name = "external_enriched"
    definitions.append(
        f"{source_name} AS (SELECT {', '.join(select_parts)} "
        f"FROM {quote_identifier(table_key)} AS l {' '.join(join_parts)})"
    )
    return (
        f"WITH {', '.join(definitions)} ",
        definition_params,
        f"{source_name} AS {quote_identifier(table_key)}",
        external_fields,
        numeric_external_fields,
    )


def rows_with_window_count(
    rows: list[Any],
    count_field: str,
) -> tuple[list[dict[str, Any]], int | None]:
    """Strip an internal window-count column and return its shared value."""

    if not rows:
        return [], None
    count = int(rows[0][count_field] or 0)
    payload_rows: list[dict[str, Any]] = []
    for row in rows:
        payload = row_to_dict(row)
        payload.pop(count_field, None)
        payload_rows.append(payload)
    return payload_rows, count


def internal_count_field(public_fields: list[str] | set[str]) -> str:
    """Choose a count alias that cannot shadow a public DuckDB column.

    A field such as ``__ABCD_FILTERED_ROWS`` cannot capture the internal count.
    """

    used = {duckdb_identifier_key(field) for field in public_fields}
    candidate = "__abcd_filtered_rows"
    while candidate in used:
        candidate = f"_{candidate}"
    return candidate


def datetime_sql(column_sql: str) -> str:
    return f"TRY_CAST(NULLIF(TRIM(CAST({column_sql} AS VARCHAR)), '') AS TIMESTAMP)"


def is_numeric_like_column(connection: sqlite3.Connection, table_key: str, field: str) -> bool:
    rows = connection.execute(
        f"""
        SELECT {quote_identifier(field)} AS value
        FROM {quote_identifier(table_key)}
        WHERE {quote_identifier(field)} IS NOT NULL
          AND {stripped_text_sql(quote_identifier(field))} <> ''
        LIMIT 80
        """
    ).fetchall()
    if not rows:
        return False
    numeric_count = 0
    for row in rows:
        text = str(row["value"]).strip().replace(",", "").replace("%", "")
        try:
            float(text)
        except ValueError:
            continue
        numeric_count += 1
    return numeric_count == len(rows)


def is_numeric_analysis_field(connection: sqlite3.Connection, table_key: str, field: str) -> bool:
    cache = _QUERY_NUMERIC_CACHE.get()
    cache_key = (id(connection), table_key, field)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    for item in list_calculated_fields(connection, table_key, enabled_only=True):
        if item["name"] == field:
            result = str(item.get("valueType") or "number").lower() == "number"
            if cache is not None:
                cache[cache_key] = result
            return result
    result = is_numeric_like_column(connection, table_key, field)
    if cache is not None:
        cache[cache_key] = result
    return result


def normalize_filters(columns: list[str], raw_filters: Any) -> list[dict[str, Any]]:
    if raw_filters is None:
        return []
    if not isinstance(raw_filters, list):
        raise ValueError("筛选条件必须是数组")
    normalized = []
    for item in raw_filters:
        if not isinstance(item, dict):
            raise ValueError("筛选条件格式错误")
        if item.get("enabled", True) is False:
            continue
        field = str(item.get("field", "")).strip()
        if not field:
            continue
        if field not in columns:
            raise ValueError(f"筛选字段不存在：{field}")
        operator = normalize_filter_operator(str(item.get("operator", "contains")))
        normalized.append({"field": field, "operator": operator, "value": item.get("value", "")})
    return normalized


def build_where_sql(
    filters: list[dict[str, Any]],
    connection: sqlite3.Connection,
    table_key: str,
    external_measures: dict[str, dict[str, str]] | None = None,
) -> tuple[str, list[Any]]:
    clauses = []
    params: list[Any] = []
    calculated_types = {
        item["name"]: item["valueType"]
        for item in list_calculated_fields(connection, table_key, enabled_only=True)
    } if any(item["operator"] in {"between", "gt", "gte", "lt", "lte"} for item in filters) else {}
    for item in filters:
        field = str(item["field"])
        operator = str(item["operator"])
        value = item.get("value", "")
        column_sql = field_expression(connection, table_key, field)
        kind = calculated_types.get(field)
        declared_date = True if kind == "date" else None
        if external_measures and field in external_measures:
            declared_date = projected_measure_is_date(external_measures[field], operator, value)
        # Formulas can pass through periods such as 2025. Infer ranges from
        # explicit ISO drilldown bounds, never from a calculated field's name.
        date_hint = "" if kind else field
        if operator == "equals":
            clauses.append(f"{column_sql} = ?")
            params.append(str(value))
        elif operator == "notEquals":
            clauses.append(f"{column_sql} <> ?")
            params.append(str(value))
        elif operator == "contains":
            clauses.append(f"CAST({column_sql} AS TEXT) LIKE ?")
            params.append(f"%{value}%")
        elif operator == "in":
            values = parse_filter_values(value)
            if not values:
                continue
            placeholders = ", ".join("?" for _ in values)
            clauses.append(f"{column_sql} IN ({placeholders})")
            params.extend(values)
        elif operator == "between":
            start, end = parse_range_values(value)
            if is_date_filter(date_hint, declared_date, start, end):
                start_value = normalize_date_boundary(start)
                end_value = normalize_date_boundary(end, end_of_range=True)
                if start_value:
                    clauses.append(f"{period_timestamp_sql(column_sql, edge='start')} >= {datetime_parameter_expr()}")
                    params.append(start_value)
                if end_value:
                    clauses.append(f"{period_timestamp_sql(column_sql, edge='end')} <= {datetime_parameter_expr()}")
                    params.append(end_value)
                continue
            if start and end:
                clauses.append(f"{numeric_field_expression(connection, table_key, field)} BETWEEN ? AND ?")
                params.extend([numeric_filter_parameter(start), numeric_filter_parameter(end)])
            elif start:
                clauses.append(f"{numeric_field_expression(connection, table_key, field)} >= ?")
                params.append(numeric_filter_parameter(start))
            elif end:
                clauses.append(f"{numeric_field_expression(connection, table_key, field)} <= ?")
                params.append(numeric_filter_parameter(end))
        elif operator in {"gt", "gte", "lt", "lte"}:
            sql_operator = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[operator]
            if is_date_filter(date_hint, declared_date, value):
                boundary = normalize_date_boundary(value, end_of_range=operator in {"gt", "lte"})
                edge = "end" if operator in {"lt", "lte"} else "start"
                clauses.append(f"{period_timestamp_sql(column_sql, edge=edge)} {sql_operator} {datetime_parameter_expr()}")
                params.append(boundary)
            else:
                clauses.append(f"{numeric_field_expression(connection, table_key, field)} {sql_operator} ?")
                params.append(numeric_filter_parameter(value))
        elif operator == "empty":
            clauses.append(f"NULLIF({stripped_text_sql(column_sql)}, '') IS NULL")
        elif operator == "notEmpty":
            clauses.append(f"{stripped_text_sql(column_sql)} <> ''")
    return (f" WHERE {' AND '.join(clauses)}" if clauses else "", params)


def search_keywords(search: Any, search_terms: Any) -> list[str]:
    if search_terms is not None and (not isinstance(search_terms, list)
                                     or any(not isinstance(t, str) for t in search_terms)):
        raise ValueError("叠加搜索条件必须是文字列表")
    return list(dict.fromkeys(t.strip() for t in [*(search_terms or []), str(search or "")] if t.strip()))


def build_search_sql(
    columns: list[str],
    search: Any,
    search_columns: Any = None,
    connection: sqlite3.Connection | None = None,
    table_key: str = "",
    search_terms: Any = None,
) -> tuple[str, list[Any]]:
    # Each keyword must match at least one column. Keep phrases containing spaces intact.
    keywords = search_keywords(search, search_terms)
    if not keywords:
        return "", []
    usable_columns = [column for column in columns if column != "id"]
    if isinstance(search_columns, list) and search_columns:
        target_columns = []
        for item in search_columns:
            column = str(item).strip()
            if column not in usable_columns:
                raise ValueError(f"搜索字段不存在：{column}")
            if column not in target_columns:
                target_columns.append(column)
    else:
        target_columns = usable_columns
    if not target_columns:
        return "", []
    clauses = []
    for column in target_columns:
        if connection is not None and table_key:
            clauses.append(f"CAST({field_expression(connection, table_key, column)} AS TEXT) LIKE ?")
        else:
            clauses.append(f"CAST({quote_identifier(column)} AS TEXT) LIKE ?")
    unit = f"({' OR '.join(clauses)})"
    return " AND ".join([unit] * len(keywords)), [f"%{word}%" for word in keywords for _ in target_columns]


def combine_where_parts(parts: list[tuple[str, list[Any]]]) -> tuple[str, list[Any]]:
    clauses = []
    params: list[Any] = []
    for clause, clause_params in parts:
        normalized = clause.strip()
        if not normalized:
            continue
        if normalized.upper().startswith("WHERE "):
            normalized = normalized[6:].strip()
        clauses.append(normalized)
        params.extend(clause_params)
    return (f" WHERE {' AND '.join(clauses)}" if clauses else "", params)


def normalize_limit(value: Any, default: int = 100, maximum: int = 10000) -> int:
    try:
        limit = int(value if value is not None else default)
    except (TypeError, ValueError):
        limit = default
    return max(1, min(limit, maximum))


def normalize_offset(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def normalize_columns(columns: list[str], raw_columns: Any, default_limit: int = 50) -> list[str]:
    usable_columns = [column for column in columns if column != "id"]
    if raw_columns is None:
        return usable_columns[:default_limit]
    if not isinstance(raw_columns, list):
        raise ValueError("字段列表必须是数组")
    selected = []
    for item in raw_columns:
        field = str(item).strip()
        if not field:
            continue
        if field not in usable_columns:
            raise ValueError(f"字段不存在：{field}")
        if field not in selected:
            selected.append(field)
    return selected or usable_columns[:default_limit]


def normalize_view_direction(value: Any) -> str:
    return "desc" if str(value or "").strip().lower() == "desc" else "asc"


def view_columns_from_config(view: dict[str, Any], all_columns: list[str]) -> list[str]:
    raw_columns = view.get("config", {}).get("columns") if isinstance(view.get("config"), dict) else None
    configured = []
    if isinstance(raw_columns, list):
        configured = [str(column) for column in raw_columns if str(column) in all_columns and str(column) != "id"]
    return configured or [column for column in all_columns if column != "id"]


def view_sort_from_config(view: dict[str, Any], all_columns: list[str]) -> list[dict[str, str]]:
    config = view.get("config") if isinstance(view.get("config"), dict) else {}
    raw_sort = config.get("sort") if isinstance(config, dict) else None
    if not isinstance(raw_sort, dict):
        return []
    field = str(raw_sort.get("field") or raw_sort.get("key") or "").strip()
    if not field or field not in all_columns or field == "id":
        return []
    return [{"field": field, "direction": normalize_view_direction(raw_sort.get("direction") or raw_sort.get("dir"))}]


def view_search_from_config(view: dict[str, Any]) -> str:
    config = view.get("config") if isinstance(view.get("config"), dict) else {}
    return str(config.get("search") or "").strip() if isinstance(config, dict) else ""


def view_filters_from_config(view: dict[str, Any], all_columns: list[str]) -> list[dict[str, Any]]:
    config = view.get("config") if isinstance(view.get("config"), dict) else {}
    raw_filters = config.get("filters") if isinstance(config, dict) else None
    normalized: list[dict[str, Any]] = []

    def append_filter(field: str, operator: Any = "contains", value: Any = "", enabled: bool = True) -> None:
        field = str(field or "").strip()
        if not field or field not in all_columns or field == "id" or enabled is False:
            return
        try:
            normalized_operator = normalize_filter_operator(str(operator or "contains"))
        except ValueError:
            normalized_operator = "contains"
        normalized.append(
            {
                "field": field,
                "operator": normalized_operator,
                "value": value,
                "enabled": True,
            }
        )

    if isinstance(raw_filters, list):
        for item in raw_filters:
            if isinstance(item, dict):
                append_filter(item.get("field", ""), item.get("operator", "contains"), item.get("value", ""), item.get("enabled", True))
        return normalized

    if isinstance(raw_filters, dict):
        for field, raw_value in raw_filters.items():
            if isinstance(raw_value, dict):
                append_filter(field, raw_value.get("operator", "contains"), raw_value.get("value", ""), raw_value.get("enabled", True))
            else:
                value = str(raw_value or "").strip()
                if value:
                    append_filter(field, "contains", value, True)
    return normalized


def normalize_direction(value: Any) -> str:
    direction = str(value or "asc").strip().lower()
    if direction not in {"asc", "desc"}:
        raise ValueError(f"排序方向只支持 asc 或 desc：{direction}")
    return direction


def normalize_sort(raw_sort: Any) -> list[dict[str, str]]:
    if raw_sort is None or raw_sort == "":
        return []
    if isinstance(raw_sort, dict):
        raw_sort = [raw_sort]
    if isinstance(raw_sort, str):
        field, _, direction = raw_sort.partition(":")
        raw_sort = [{"field": field, "direction": direction or "asc"}]
    if not isinstance(raw_sort, list):
        raise ValueError("排序配置必须是数组")
    normalized = []
    for item in raw_sort:
        if not isinstance(item, dict):
            raise ValueError("排序配置格式错误")
        field = str(item.get("field", "")).strip()
        if not field:
            continue
        normalized.append({"field": field, "direction": normalize_direction(item.get("direction", "asc"))})
    return normalized


def date_part_sql(expression: str, grain: str) -> str:
    timestamp = period_timestamp_sql(expression, edge="start" if grain == "year" else "")
    if grain == "quarter":
        bucket = f"STRFTIME({timestamp}, '%Y-Q') || CAST(QUARTER({timestamp}) AS VARCHAR)"
    else:
        pattern = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}[grain]
        bucket = f"STRFTIME({timestamp}, '{pattern}')"
    # Keep malformed dates visible without counting e.g. May 32 in May.
    return f"COALESCE({bucket}, CAST({group_value_sql(expression)} AS VARCHAR))"


def table_query_group_field(item: Any) -> str:
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        return str(item.get("field", "")).strip()
    return ""


def normalize_group_fields(columns: list[str], raw_group_fields: Any) -> list[dict[str, str]]:
    if raw_group_fields is None:
        return []
    if not isinstance(raw_group_fields, list):
        raise ValueError("分组字段必须是数组")
    groups = []
    for item in raw_group_fields:
        if not isinstance(item, (str, dict)):
            raise ValueError("分组字段格式错误")
        field = table_query_group_field(item)
        if isinstance(item, str):
            time_grain = ""
            alias = field
        else:
            time_grain = str(item.get("timeGrain", "") or "").strip()
            alias = str(item.get("alias", "") or "").strip()
        if not field:
            continue
        if field not in columns or field == "id":
            raise ValueError(f"分组字段不存在：{field}")
        if time_grain and time_grain not in VALID_TIME_GRAINS:
            raise ValueError(f"时间粒度只支持 day/month/quarter/year：{time_grain}")
        output_name = alias or (f"{field}_{time_grain}" if time_grain else field)
        groups.append({"field": field, "timeGrain": time_grain, "outputName": output_name})
    return groups


def metric_sql(connection: sqlite3.Connection, table_key: str, aggregation: str, measure: str) -> tuple[str, str]:
    if aggregation == "count":
        return "COUNT(*)", "记录数"
    if not measure:
        raise ValueError(f"{aggregation} 聚合需要指定指标字段")
    if aggregation == "count-distinct":
        return f"COUNT(DISTINCT {field_expression(connection, table_key, measure)})", f"去重计数_{measure}"
    if aggregation == "sum":
        return f"SUM({numeric_field_expression(connection, table_key, measure)})", f"sum_{measure}"
    if aggregation == "avg":
        return f"AVG({numeric_field_expression(connection, table_key, measure)})", f"avg_{measure}"
    if aggregation == "min":
        return f"MIN({numeric_field_expression(connection, table_key, measure)})", f"min_{measure}"
    return f"MAX({numeric_field_expression(connection, table_key, measure)})", f"max_{measure}"


def metric_definition_sql(
    connection: sqlite3.Connection,
    table_key: str,
    metric_key: str,
) -> tuple[str, str, dict[str, Any]]:
    metric = read_metric(connection, metric_key, table_key)
    if metric is None:
        raise ValueError(f"指标不存在或未启用：{metric_key}")
    if str(metric.get("tableKey") or "") != table_key:
        raise ValueError(f"指标不属于当前数据表：{metric_key}")
    metric_type = str(metric.get("metricType") or "basic")
    analysis_fields = set(analysis_field_names(connection, table_key))
    if metric_type == "formula":
        expression_text = str(metric.get("formulaText") or "").strip()
        try:
            ast = parse_and_validate_formula(expression_text, mode="aggregate", available_fields=analysis_fields)
            expression = ast_to_sql(
                ast,
                mode="aggregate",
                resolve_field=lambda field: field_expression(connection, table_key, field),
            )
        except FormulaError as error:
            raise ValueError(f"指标公式无效：{metric_key} -> {error}") from error
        return expression, str(metric.get("name") or metric_key), metric
    aggregation = str(metric.get("aggregation") or "count")
    measure = str(metric.get("field") or "")
    # A drilldown uses the filters without executing the aggregate expression,
    # so a missing metric field must be rejected before generating SQL.
    if aggregation not in VALID_TABLE_AGGREGATIONS:
        raise ValueError(f"不支持的指标聚合方式：{aggregation}")
    if measure and measure not in analysis_fields:
        raise ValueError(f"指标字段不存在：{table_key}.{measure}")
    expression, default_name = metric_sql(connection, table_key, aggregation, measure)
    return expression, str(metric.get("name") or default_name), metric


def custom_metric_formula_sql(
    connection: sqlite3.Connection,
    table_key: str,
    formula_text: str,
    metric_name: str,
) -> tuple[str, str, dict[str, Any]]:
    expression_text = str(formula_text or "").strip()
    if not expression_text:
        raise ValueError("自定义公式不能为空")
    output_name = str(metric_name or "").strip() or "自定义公式"
    if len(output_name) > 80:
        raise ValueError("自定义公式名称过长")
    analysis_fields = set(analysis_field_names(connection, table_key))
    try:
        ast = parse_and_validate_formula(expression_text, mode="aggregate", available_fields=analysis_fields)
        expression = ast_to_sql(
            ast,
            mode="aggregate",
            resolve_field=lambda field: field_expression(connection, table_key, field),
        )
    except FormulaError as error:
        raise ValueError(f"自定义公式无效：{error}") from error
    return expression, output_name, {
        "metricType": "customFormula",
        "name": output_name,
        "tableKey": table_key,
        "formulaText": expression_text,
        "formulaAst": ast,
        "dependencies": {"fields": ast_dependencies(ast)},
        "filters": [],
        "format": {},
        "enabled": True,
        "source": "widget",
    }


def build_detail_query(connection: sqlite3.Connection, table_key: str, columns: list[str], payload: dict[str, Any]) -> dict[str, Any]:
    native_analysis_columns = analysis_field_names(connection, table_key, columns)
    relationships = external_detail_relationships(connection, table_key, native_analysis_columns)
    external_columns = {
        measure["outputField"]: measure
        for relationship in relationships
        for measure in relationship["preAggregation"]["measures"]
    }
    analysis_columns = [*native_analysis_columns, *external_columns]
    raw_columns = payload.get("columns")
    selected_columns = (
        normalize_columns(native_analysis_columns, None)
        if raw_columns is None
        else normalize_columns(analysis_columns, raw_columns)
    )
    filters = normalize_filters(analysis_columns, payload.get("filters", []))
    search_columns = payload.get("searchColumns")
    if str(payload.get("metricKey") or "").strip():
        # Drilldown and export must resolve the same enabled, table-scoped
        # definition as the aggregate, including any saved row filters.
        _, metric_filters, _ = _single_measure_definition(connection, table_key, native_analysis_columns, payload)
        filters = [*metric_filters, *filters]
        # The aggregate searches native and calculated fields only.
        search_columns = search_columns or native_analysis_columns
    filter_sql, filter_params = build_where_sql(filters, connection, table_key, external_columns)
    search_sql, search_params = build_search_sql(
        analysis_columns, payload.get("search", ""), search_columns, connection, table_key, payload.get("searchTerms"),
    )
    where_sql, params = combine_where_parts([(filter_sql, filter_params), (search_sql, search_params)])
    limit = normalize_limit(payload.get("limit"), default=100, maximum=10000)
    offset = normalize_offset(payload.get("offset"))
    sort_rules = normalize_sort(payload.get("sort", []))
    required_external_fields = {
        field
        for field in [
            *selected_columns,
            *(item["field"] for item in filters),
            *(item["field"] for item in sort_rules),
        ]
        if field in external_columns
    }
    if search_sql:
        if isinstance(search_columns, list) and search_columns:
            required_external_fields.update(
                str(field).strip() for field in search_columns if str(field).strip() in external_columns
            )
        else:
            required_external_fields.update(external_columns)
    cte_sql, cte_params, table_sql, joined_external_fields, numeric_external_fields = build_external_detail_source(
        connection,
        table_key,
        relationships,
        required_external_fields,
    )
    order_parts = []
    for item in sort_rules:
        if item["field"] not in analysis_columns or item["field"] == "id":
            raise ValueError(f"排序字段不存在：{item['field']}")
        field = item["field"]
        numeric = (field in numeric_external_fields if field in joined_external_fields
                   else is_numeric_analysis_field(connection, table_key, field))
        sort_expression = (numeric_field_expression if numeric else field_expression)(connection, table_key, field)
        order_parts.append(f"{sort_expression} {item['direction'].upper()}")
    if "id" in columns and (order_parts or payload.get("versioned") is True):
        order_parts.append(f"{qualified(table_key, 'id')} ASC")
    elif "id" not in columns and payload.get("versioned") is True:
        # Imported tables have a stable id. For an id-less relation, make
        # ties deterministic across pages even if the physical order changes.
        order_parts.extend(f"{qualified(table_key, field)} ASC" for field in columns)
    order_sql = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""
    # The count and relationship checks above use the export projection.
    # A compact preview may return only its visible subset to the browser.
    if "previewColumns" in payload:
        preview = payload["previewColumns"]
        if not isinstance(preview, list) or not preview or any(field not in selected_columns for field in preview):
            raise ValueError("预览字段必须包含在查询字段中")
        selected_columns = normalize_columns(selected_columns, preview)
    select_sql = ", ".join(
        f"{field_expression(connection, table_key, column)} AS {quote_identifier(column)}"
        for column in selected_columns
    )
    if not cte_sql and not where_sql:
        # Keep LIMIT/TopN eligible for pushdown on the overwhelmingly common
        # unfiltered detail page. DuckDB answers the separate table count from
        # column metadata without forcing every row through a window operator.
        total_rows = int(connection.execute(
            f"SELECT COUNT(*) FROM {table_sql}"
        ).fetchone()[0] or 0)
        rows = connection.execute(
            f"SELECT {select_sql} FROM {table_sql}{order_sql} LIMIT ? OFFSET ?",
            [limit, offset],
        ).fetchall()
        public_rows = [row_to_dict(row) for row in rows]
        filtered_rows = total_rows
    else:
        count_field = internal_count_field(analysis_columns)
        rows = connection.execute(
            f"{cte_sql}SELECT {select_sql}, COUNT(*) OVER () AS {quote_identifier(count_field)} "
            f"FROM {table_sql}{where_sql}{order_sql} LIMIT ? OFFSET ?",
            [*cte_params, *params, limit, offset],
        ).fetchall()
        public_rows, filtered_rows = rows_with_window_count(rows, count_field)
        if filtered_rows is None:
            filtered_rows = int(connection.execute(
                f"{cte_sql}SELECT COUNT(*) FROM {table_sql}{where_sql}",
                [*cte_params, *params],
            ).fetchone()[0] or 0)
        total_rows = filtered_rows if not where_sql else int(connection.execute(
            f"{cte_sql}SELECT COUNT(*) FROM {table_sql}",
            cte_params,
        ).fetchone()[0] or 0)
    return {
        "mode": "detail",
        "tableKey": table_key,
        "columns": selected_columns,
        "rows": public_rows,
        "totalRows": total_rows,
        "filteredRows": filtered_rows,
        "limit": limit,
        "offset": offset,
        "filters": filters,
        "search": str(payload.get("search", "") or "").strip(),
        **({"searchTerms": payload["searchTerms"]} if payload.get("searchTerms") else {}),
        "sort": sort_rules,
        "externalFields": [field for field in external_columns if field in joined_external_fields],
    }


def table_aggregate_form(payload: Mapping[str, Any]) -> str:
    if isinstance(payload.get("histogram"), dict):
        return "histogram"
    measures = payload.get("measures")
    if isinstance(measures, list) and measures:
        return "multiple"
    return "single"


def table_measure_field(payload: Mapping[str, Any]) -> str:
    histogram = payload.get("histogram")
    field = histogram.get("field") if isinstance(histogram, dict) else ""
    return str(field or payload.get("measure") or "").strip()


def build_aggregate_query(connection: sqlite3.Connection, table_key: str, columns: list[str], payload: dict[str, Any]) -> dict[str, Any]:
    """Resolve metric definitions, then execute one shared grouped-query pipeline."""
    analysis_columns = analysis_field_names(connection, table_key, columns)
    aggregate_form = table_aggregate_form(payload)
    if aggregate_form == "histogram":
        return build_histogram_query(connection, table_key, analysis_columns, payload)
    multiple = aggregate_form == "multiple"
    if multiple:
        measures = _multi_measure_definitions(connection, table_key, analysis_columns, payload)
        metric_filters = []
        metric_metadata = {"measures": [
            {key: item[key] for key in ("field", "aggregation", "outputName")} for item in measures
        ], "metricNames": [item["outputName"] for item in measures]}
    else:
        measures, metric_filters, metric_metadata = _single_measure_definition(connection, table_key, analysis_columns, payload)
    metric_names = [item["outputName"] for item in measures]
    metric_name = metric_names[0]
    groups = normalize_group_fields(analysis_columns, payload.get("groupFields", []))
    filters = [*metric_filters, *normalize_filters(analysis_columns, payload.get("filters", []))]
    filter_sql, filter_params = build_where_sql(filters, connection, table_key)
    search_sql, search_params = build_search_sql(
        analysis_columns, payload.get("search", ""), payload.get("searchColumns"), connection, table_key, payload.get("searchTerms"),
    )
    where_sql, params = combine_where_parts([(filter_sql, filter_params), (search_sql, search_params)])
    select_parts = []
    group_parts = []
    group_output_names = []
    for group in groups:
        group_base_expression = field_expression(connection, table_key, group["field"])
        expression = (date_part_sql(group_base_expression, group["timeGrain"]) if group["timeGrain"]
                      else group_value_sql(group_base_expression))
        select_parts.append(f"{expression} AS {quote_identifier(group['outputName'])}")
        group_parts.append(expression)
        group_output_names.append(group["outputName"])
    select_parts.extend(f"{item['expression']} AS {quote_identifier(item['outputName'])}" for item in measures)
    group_sql = f" GROUP BY {', '.join(group_parts)}" if group_parts else ""
    sort_rules = normalize_sort(payload.get("sort", []))
    allowed_sort_fields = set(group_output_names) | set(metric_names)
    if len({duckdb_identifier_key(name) for name in allowed_sort_fields}) != len(groups) + len(measures):
        raise ValueError("分组字段和指标输出名称重复")
    order_parts = []
    for item in sort_rules:
        if item["field"] not in allowed_sort_fields:
            raise ValueError("多指标排序字段只能是分组字段或指标名" if multiple else f"聚合排序字段只能是分组字段或指标名：{item['field']}")
        order_parts.append(f"{quote_identifier(item['field'])} {item['direction'].upper()}")
    if not order_parts and groups:
        order_parts.append(f"{quote_identifier(metric_name)} DESC")
    if not multiple:
        sorted_fields = {item["field"] for item in sort_rules}
        for group_output_name in group_output_names:
            if group_output_name not in sorted_fields:
                order_parts.append(f"{quote_identifier(group_output_name)} ASC")
    order_sql = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""
    limit = normalize_limit(payload.get("limit"), default=200 if multiple else 100, maximum=1000 if multiple else 10000)
    table_sql = quote_identifier(table_key)
    count_field = internal_count_field([*group_output_names, *metric_names])
    rows = connection.execute(
        f"SELECT {', '.join(select_parts)}, SUM(COUNT(*)) OVER () AS {quote_identifier(count_field)} "
        f"FROM {table_sql}{where_sql}{group_sql}{order_sql} LIMIT ?",
        [*params, limit],
    ).fetchall()
    public_rows, filtered_rows = rows_with_window_count(rows, count_field)
    if filtered_rows is None:
        filtered_rows = int(connection.execute(
            f"SELECT COUNT(*) FROM {table_sql}{where_sql}", params
        ).fetchone()[0] or 0)
    total_rows = filtered_rows if not where_sql else int(
        connection.execute(f"SELECT COUNT(*) FROM {table_sql}").fetchone()[0] or 0
    )
    return {
        "mode": "aggregate",
        "tableKey": table_key,
        "rows": public_rows,
        "totalRows": total_rows,
        "filteredRows": filtered_rows,
        "limit": limit,
        "groups": groups,
        "metricName": metric_name,
        "filters": filters,
        "search": str(payload.get("search", "") or "").strip(),
        **({"searchTerms": payload["searchTerms"]} if payload.get("searchTerms") else {}),
        "sort": sort_rules,
        **metric_metadata,
    }


def _single_measure_definition(
    connection: sqlite3.Connection, table_key: str, analysis_columns: list[str], payload: dict[str, Any],
) -> tuple[list[dict[str, str]], list[dict[str, Any]], dict[str, Any]]:
    metric_key = str(payload.get("metricKey", "") or "").strip()
    metric_formula_text = str(payload.get("metricFormulaText", "") or "").strip()
    metric_formula_name = str(payload.get("metricFormulaName") or payload.get("metricName") or "自定义公式").strip()
    metric_definition: dict[str, Any] | None = None
    if metric_key and metric_formula_text:
        raise ValueError("指标定义和自定义公式不能同时使用")
    if metric_formula_text:
        metric_expression, metric_name, metric_definition = custom_metric_formula_sql(
            connection,
            table_key,
            metric_formula_text,
            metric_formula_name,
        )
        aggregation = "formula"
        measure = ""
        metric_filters = []
    elif metric_key:
        metric_expression, metric_name, metric_definition = metric_definition_sql(connection, table_key, metric_key)
        aggregation = str(metric_definition.get("aggregation") or "formula")
        measure = str(metric_definition.get("field") or "")
        metric_filters = normalize_filters(analysis_columns, metric_definition.get("filters", []))
    else:
        aggregation = str(payload.get("aggregation", "count") or "count").strip()
        if aggregation not in VALID_TABLE_AGGREGATIONS:
            raise ValueError(f"不支持的聚合方式：{aggregation}")
        measure = table_measure_field(payload)
        if measure:
            if measure not in analysis_columns or measure == "id":
                raise ValueError(f"指标字段不存在：{measure}")
        metric_expression, metric_name = metric_sql(connection, table_key, aggregation, measure)
        metric_filters = []
    return [{"expression": metric_expression, "outputName": metric_name}], metric_filters, {
        "measure": measure,
        "aggregation": aggregation,
        "metricKey": metric_key,
        "metricFormulaText": metric_formula_text,
        "metricFormulaName": metric_formula_name if metric_formula_text else "",
        "metricDefinition": metric_definition,
    }


def _multi_measure_definitions(
    connection: sqlite3.Connection,
    table_key: str,
    analysis_columns: list[str],
    payload: dict[str, Any],
) -> list[dict[str, str]]:
    raw_measures = payload.get("measures") or []
    if not 2 <= len(raw_measures) <= 3:
        raise ValueError("多指标查询只支持 2 至 3 个指标")
    measures: list[dict[str, str]] = []
    used_names: set[str] = set()
    for index, item in enumerate(raw_measures):
        if not isinstance(item, dict):
            raise ValueError("多指标查询配置无效")
        field = str(item.get("field") or "").strip()
        aggregation = str(item.get("aggregation") or ("sum" if field else "count")).strip()
        if aggregation not in VALID_TABLE_AGGREGATIONS:
            raise ValueError(f"不支持的聚合方式：{aggregation}")
        if field and (field not in analysis_columns or field == "id"):
            raise ValueError(f"指标字段不存在：{field}")
        expression, default_name = metric_sql(connection, table_key, aggregation, field)
        output_name = str(item.get("alias") or item.get("outputName") or default_name or f"指标{index + 1}").strip()
        if output_name in used_names:
            output_name = f"{output_name}_{index + 1}"
        used_names.add(output_name)
        measures.append({
            "field": field,
            "aggregation": aggregation,
            "outputName": output_name,
            "expression": expression,
        })

    return measures


def build_histogram_query(
    connection: sqlite3.Connection,
    table_key: str,
    analysis_columns: list[str],
    payload: dict[str, Any],
) -> dict[str, Any]:
    histogram = payload.get("histogram") if isinstance(payload.get("histogram"), dict) else {}
    field = table_measure_field(payload)
    if not field or field not in analysis_columns or field == "id":
        raise ValueError("直方图需要一个有效数值字段")
    bins = max(2, min(50, int(histogram.get("bins") or 12)))
    filters = normalize_filters(analysis_columns, payload.get("filters", []))
    filter_sql, filter_params = build_where_sql(filters, connection, table_key)
    search_sql, search_params = build_search_sql(
        analysis_columns, payload.get("search", ""), payload.get("searchColumns"), connection, table_key, payload.get("searchTerms"),
    )
    raw_expression = field_expression(connection, table_key, field)
    numeric_expression = numeric_field_expression(connection, table_key, field)
    value_guard = f"{stripped_text_sql(raw_expression)} <> ''"
    base_where, params = combine_where_parts([
        (filter_sql, filter_params),
        (search_sql, search_params),
        (value_guard, []),
    ])
    table_sql = quote_identifier(table_key)
    total_rows = int(connection.execute(f"SELECT COUNT(*) FROM {table_sql}").fetchone()[0] or 0)
    summary = connection.execute(
        f"SELECT MIN({numeric_expression}), MAX({numeric_expression}), COUNT(*) FROM {table_sql}{base_where}",
        params,
    ).fetchone()
    minimum = float(summary[0] or 0) if summary else 0.0
    maximum = float(summary[1] or 0) if summary else 0.0
    filtered_rows = int(summary[2] or 0) if summary else 0
    if not math.isfinite(minimum) or not math.isfinite(maximum):
        raise ValueError(f"直方图字段“{field}”包含非有限数值，请检查数据或筛选范围")
    effective_bins = 1 if filtered_rows and maximum == minimum else bins
    # Compare directly against the displayed edges. Dividing a rounded
    # difference by a width can misplace a boundary or lose the last bin.
    low, high = Decimal(str(minimum)), Decimal(str(maximum))
    edges = [minimum, *(
        float(low + (high - low) * index / effective_bins) for index in range(1, effective_bins)
    ), maximum]
    if not filtered_rows:
        counts: dict[int, int] = {}
    elif maximum == minimum:
        counts = {0: filtered_rows}
    else:
        cases = " ".join(f"WHEN value < ? THEN {index}" for index in range(effective_bins - 1))
        rows = connection.execute(
            f"""
            WITH filtered_values AS (
                SELECT {numeric_expression} AS value FROM {table_sql}{base_where}
            )
            SELECT CASE {cases} ELSE {effective_bins - 1} END AS bin_index,
                   COUNT(*) AS row_count
            FROM filtered_values
            GROUP BY bin_index
            ORDER BY bin_index
            """,
            [*params, *edges[1:-1]],
        ).fetchall()
        counts = {int(row[0]): int(row[1]) for row in rows}
    # Round-trip precision keeps neighboring tiny bins distinguishable, even below 0.01.
    labels = [str(edge).removesuffix(".0") for edge in edges]
    histogram_rows = []
    for index in range(effective_bins):
        start, end = edges[index], edges[index + 1]
        label = labels[index]
        if effective_bins > 1:
            bracket = "]" if index == effective_bins - 1 else ")"
            label = f"[{label}, {labels[index + 1]}{bracket}"
            if start == end:
                label = f"{index + 1} · {label}"
        histogram_rows.append({
            "区间": label,
            "区间起点": start,
            "区间终点": end,
            "记录数": counts.get(index, 0),
        })
    return {
        "mode": "aggregate",
        "tableKey": table_key,
        "rows": histogram_rows,
        "totalRows": total_rows,
        "filteredRows": filtered_rows,
        "limit": effective_bins,
        "groups": [{"field": field, "timeGrain": None, "alias": "区间", "outputName": "区间"}],
        "measure": field,
        "aggregation": "count",
        "metricName": "记录数",
        "histogram": {"field": field, "bins": effective_bins, "minimum": minimum, "maximum": maximum},
        "filters": filters,
        "search": str(payload.get("search", "") or "").strip(),
        **({"searchTerms": payload["searchTerms"]} if payload.get("searchTerms") else {}),
        "sort": [],
    }


def table_query_mode(payload: Mapping[str, Any], *, reject_invalid: bool = True) -> str:
    requested = str(payload.get("mode", "") or "").strip().lower()
    if requested in {"detail", "aggregate"}:
        return requested
    if requested and reject_invalid:
        raise ValueError(f"查询模式只支持 detail 或 aggregate：{requested}")
    return "aggregate" if payload.get("groupFields") or payload.get("aggregation") else "detail"


def build_table_query(connection: sqlite3.Connection, table_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    with table_query_plan_cache():
        if not table_exists(connection, table_key):
            raise ValueError(f"数据表不存在：{table_key}")
        columns = table_columns(connection, table_key)
        if not columns:
            raise ValueError(f"数据表没有字段：{table_key}")
        if table_query_mode(payload) == "detail":
            return build_detail_query(connection, table_key, columns, payload)
        return build_aggregate_query(connection, table_key, columns, payload)


def build_table_duplicate_report(
    connection: sqlite3.Connection,
    table_key: str,
    fields: list[str],
    *,
    sample_limit: int = 30,
) -> dict[str, Any]:
    """Return a read-only duplicate-key health report in one grouped query."""
    if not table_exists(connection, table_key):
        raise ValueError(f"数据表不存在：{table_key}")
    available_fields = [field for field in table_columns(connection, table_key) if field != "id"]
    selected_fields = list(dict.fromkeys(str(field or "").strip() for field in fields if str(field or "").strip()))
    if not selected_fields:
        raise ValueError("请至少选择一个唯一键字段")
    unknown_fields = [field for field in selected_fields if field not in available_fields]
    if unknown_fields:
        raise ValueError(f"字段不存在或不可用于查重：{'、'.join(unknown_fields[:5])}")

    effective_limit = max(1, min(int(sample_limit or 30), 100))
    grouped_fields = ", ".join(quote_identifier(field) for field in selected_fields)
    grouped_columns = ", ".join(
        f"{quote_identifier(field)} AS {quote_identifier(f'__abcd_key_{index}')}"
        for index, field in enumerate(selected_fields)
    )
    sample_columns = ",\n                   ".join(
        f"CAST({quote_identifier(f'__abcd_key_{index}')} AS TEXT) AS {quote_identifier(f'__abcd_key_{index}')}"
        for index in range(len(selected_fields))
    )
    empty_columns = ",\n                   ".join(
        f"CAST(NULL AS TEXT) AS {quote_identifier(f'__abcd_key_{index}')}"
        for index in range(len(selected_fields))
    )
    sample_aliases = ", ".join(
        quote_identifier(f"__abcd_key_{index}")
        for index in range(len(selected_fields))
    )
    query = f"""
        WITH "__abcd_duplicate_groups" AS (
            SELECT {grouped_columns}, COUNT(*) AS "__abcd_duplicate_count"
            FROM {quote_identifier(table_key)}
            GROUP BY {grouped_fields}
        ),
        "__abcd_duplicate_stats" AS (
            SELECT
                COALESCE(SUM("__abcd_duplicate_count"), 0) AS "__abcd_total_rows",
                COUNT(*) AS "__abcd_distinct_key_count",
                COALESCE(SUM(CASE WHEN "__abcd_duplicate_count" > 1 THEN 1 ELSE 0 END), 0) AS "__abcd_duplicate_group_count",
                COALESCE(SUM(CASE WHEN "__abcd_duplicate_count" > 1 THEN "__abcd_duplicate_count" ELSE 0 END), 0) AS "__abcd_duplicate_row_count",
                COALESCE(SUM(CASE WHEN "__abcd_duplicate_count" > 1 THEN "__abcd_duplicate_count" - 1 ELSE 0 END), 0) AS "__abcd_excess_duplicate_rows"
            FROM "__abcd_duplicate_groups"
        ),
        "__abcd_duplicate_samples" AS (
            SELECT {sample_columns}, "__abcd_duplicate_count"
            FROM "__abcd_duplicate_groups"
            WHERE "__abcd_duplicate_count" > 1
            ORDER BY "__abcd_duplicate_count" DESC
            LIMIT ?
        )
        SELECT
            0 AS "__abcd_row_kind",
            {empty_columns},
            0 AS "__abcd_duplicate_count",
            "__abcd_total_rows",
            "__abcd_distinct_key_count",
            "__abcd_duplicate_group_count",
            "__abcd_duplicate_row_count",
            "__abcd_excess_duplicate_rows"
        FROM "__abcd_duplicate_stats"
        UNION ALL
        SELECT
            1 AS "__abcd_row_kind",
            {sample_aliases},
            "__abcd_duplicate_count",
            "__abcd_total_rows",
            "__abcd_distinct_key_count",
            "__abcd_duplicate_group_count",
            "__abcd_duplicate_row_count",
            "__abcd_excess_duplicate_rows"
        FROM "__abcd_duplicate_samples"
        CROSS JOIN "__abcd_duplicate_stats"
        ORDER BY "__abcd_row_kind", "__abcd_duplicate_count" DESC
    """
    rows = connection.execute(query, (effective_limit,)).fetchall()
    if not rows:
        raise RuntimeError("查重统计未返回结果")
    field_count = len(selected_fields)
    stats_offset = field_count + 2
    stats_row = rows[0]
    samples = [{
        "values": {
            field: row[index + 1]
            for index, field in enumerate(selected_fields)
        },
        "duplicateCount": int(row[field_count + 1] or 0),
    } for row in rows[1:]]
    return {
        "tableKey": table_key,
        "fields": selected_fields,
        "totalRows": int(stats_row[stats_offset] or 0),
        "distinctKeyCount": int(stats_row[stats_offset + 1] or 0),
        "duplicateGroupCount": int(stats_row[stats_offset + 2] or 0),
        "duplicateRowCount": int(stats_row[stats_offset + 3] or 0),
        "excessDuplicateRows": int(stats_row[stats_offset + 4] or 0),
        "sampleLimit": effective_limit,
        "sampledGroups": samples,
    }


def _analysis_condition_sql(
    connection: sqlite3.Connection,
    table_key: str,
    condition: dict[str, Any],
) -> tuple[str, list[Any]]:
    operator = str(condition.get("operator") or "equals")
    sql_operator = {
        "lt": "<", "lte": "<=", "gt": ">", "gte": ">=", "equals": "=", "not-equals": "<>",
    }.get(operator)
    if not sql_operator:
        if operator in {"in", "between", "empty", "notEmpty", "not-empty"} and condition.get("field"):
            columns = analysis_field_names(connection, table_key, table_columns(connection, table_key))
            filters = normalize_filters(columns, [{
                "field": str(condition["field"]),
                "operator": operator,
                "value": condition.get("normalizedValue"),
            }])
            where_sql, params = build_where_sql(filters, connection, table_key)
            return where_sql.removeprefix(" WHERE ") or "1 = 1", params
        if operator == "contains" and condition.get("field"):
            return f"{field_expression(connection, table_key, str(condition['field']))} LIKE ?", [f"%{condition.get('normalizedValue', '')}%"]
        raise ValueError(f"分析回执暂不支持条件操作符：{operator}")
    left_field = str(condition.get("leftField") or "").strip()
    right_field = str(condition.get("rightField") or "").strip()
    field = str(condition.get("field") or "").strip()
    if left_field and right_field:
        left_sql = numeric_field_expression(connection, table_key, left_field)
        right_sql = numeric_field_expression(connection, table_key, right_field)
        expression = f"({left_sql} / NULLIF({right_sql}, 0))"
    elif field:
        expression = (
            numeric_field_expression(connection, table_key, field)
            if operator in {"lt", "lte", "gt", "gte"} or condition.get("unit") in {"ratio", "currency", "count"}
            else field_expression(connection, table_key, field)
        )
    else:
        raise ValueError("分析回执条件缺少字段")
    value = condition.get("normalizedValue")
    return f"{expression} {sql_operator} ?", [numeric_filter_parameter(value) if operator in {"lt", "lte", "gt", "gte"} else str(value)]


def reconcile_analysis_widget(
    connection: sqlite3.Connection,
    table_key: str,
    widget: dict[str, Any],
) -> dict[str, Any]:
    definition = widget.get("analysisDefinition") if isinstance(widget.get("analysisDefinition"), dict) else {}
    if not definition or definition.get("status") != "ready":
        return {"status": "not-run", "reason": "分析定义尚未就绪"}
    if widget.get("dataMode") == "relationship" or definition.get("relationships"):
        return {"status": "not-run", "reason": "跨表组件使用关系校验回执"}
    if str(widget.get("type") or "") != "metric":
        return {"status": "not-run", "reason": "当前仅对单值指标执行独立数值对账"}
    if not table_key or not table_exists(connection, table_key):
        return {"status": "failed", "reason": "分析数据源不存在"}
    metrics = [item for item in definition.get("metrics") or [] if isinstance(item, dict)]
    metric = next((item for item in metrics if str(item.get("label") or "") == str(widget.get("title") or "")), metrics[0] if metrics else {})
    if not metric:
        return {"status": "failed", "reason": "分析定义中缺少组件指标"}
    query_payload = {
        "mode": "aggregate",
        "aggregation": str(widget.get("aggregation") or "count"),
        "measure": str(widget.get("measure") or ""),
        "metricKey": str(widget.get("metricKey") or ""),
        "metricFormulaText": str(widget.get("metricFormulaText") or ""),
        "metricFormulaName": str(widget.get("metricFormulaName") or widget.get("title") or "自定义公式"),
        "filters": widget.get("filters") if isinstance(widget.get("filters"), list) else [],
        "groupFields": [],
        "limit": 1,
    }
    try:
        actual_query = build_table_query(connection, table_key, query_payload)
        actual_rows = actual_query.get("rows") or []
        actual_name = str(actual_query.get("metricName") or query_payload["metricFormulaName"])
        actual = (actual_rows[0] if actual_rows else {}).get(actual_name)
        if actual is None or not str(actual).strip():
            return {"status": "not-run", "reason": "指标结果为空，无法执行数值对账"}
        actual_value = float(actual)
        clauses: list[str] = []
        parameters: list[Any] = []
        for condition in definition.get("conditions") or []:
            if not isinstance(condition, dict) or condition.get("stage") != "row-filter":
                continue
            condition_table_key = str(condition.get("tableKey") or table_key)
            if condition_table_key != table_key:
                continue
            clause, params = _analysis_condition_sql(connection, table_key, condition)
            clauses.append(clause)
            parameters.extend(params)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        formula = str(metric.get("normalizedFormula") or widget.get("metricFormulaText") or "")
        unit = str(metric.get("unit") or "")
        aggregation = str(metric.get("aggregation") or widget.get("aggregation") or "")
        count_metric = unit == "count" or aggregation in {"count", "conditional-count"}
        sum_metric = not count_metric and (unit == "currency" or aggregation == "sum")
        expected_source_sql = f"FROM {quote_identifier(table_key)}{where_sql}"
        sum_sql = ""
        if sum_metric:
            measure_field = str(widget.get("measure") or "")
            if not measure_field:
                branches = re.findall(r",\s*\[([^\]]+)\]\s*,\s*0\s*\)", formula)
                measure_field = branches[-1] if branches else ""
            if measure_field:
                try:
                    measure_sql = numeric_field_expression(connection, table_key, measure_field)
                except (ValueError, FormulaError, sqlite3.Error):
                    # A broken measure must not replace an earlier filter query failure.
                    connection.execute(f"SELECT COUNT(*) {expected_source_sql}", parameters).fetchone()
                    raise
                sum_sql = f", COALESCE(SUM({measure_sql}), 0)"
        matched = connection.execute(
            f"SELECT COUNT(*){sum_sql} {expected_source_sql}",
            parameters,
        ).fetchone()
        matched_rows = int(matched[0] or 0)
        if count_metric:
            expected_value = float(matched_rows)
        elif sum_sql:
            expected_value = float(matched[1] or 0)
        elif sum_metric:
            return {"status": "not-run", "reason": "无法独立确定求和字段"}
        else:
            return {"status": "not-run", "reason": f"暂不支持独立对账的指标单位：{unit or 'unknown'}"}
        difference = actual_value - expected_value
        tolerance = max(1e-8, abs(expected_value) * 1e-9)
        status = "passed" if abs(difference) <= tolerance else "failed"
        return {
            "status": status,
            "expected": expected_value,
            "actual": actual_value,
            "difference": difference,
            "rowCounts": {
                "input": int(actual_query.get("totalRows") or 0),
                "matched": matched_rows,
                "output": len(actual_rows),
            },
        }
    except (ValueError, FormulaError, sqlite3.Error) as error:
        return {"status": "failed", "reason": str(error)}

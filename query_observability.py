from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from product_hardening import SYSTEM_EVENT_TABLE, ensure_product_hardening_tables
from relationship_tools import FILTER_OPERATOR_ALIASES, VALID_RELATION_AGGREGATIONS
from sqlite_helpers import quote_identifier
from stored_json import decode_json_object_or_empty
from table_query_tools import table_aggregate_form, table_measure_field, table_query_group_field, table_query_mode
from workspace_database import WorkspaceDatabaseConnection, WorkspaceRow


_DIAGNOSTIC_OPERATOR_ALIASES = {
    "notequals": "notEquals",
    "not_equals": "notEquals",
    "notempty": "notEmpty",
    "not_empty": "notEmpty",
}
AGGREGATIONS = frozenset({"avg", "count", "count-distinct", "formula", "match-rate", "max", "min", "sum"})


def _items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _filter_operator(value: Any) -> str:
    normalized = str(value or "").strip()
    return (
        FILTER_OPERATOR_ALIASES.get(normalized)
        or FILTER_OPERATOR_ALIASES.get(normalized.lower())
        or _DIAGNOSTIC_OPERATOR_ALIASES.get(normalized.lower(), "other")
    )


def build_query_shape(payload: Mapping[str, Any], *, kind: str = "table") -> dict[str, Any]:
    """Describe query complexity without retaining fields, values, search text, or SQL."""
    is_relationship = kind == "relationship"
    groups = payload.get("groupFields")
    measures = _items(payload.get("measures"))
    if is_relationship:
        group_count = len(_items(groups))
        measure_count = len(measures) + int(isinstance(payload.get("measure"), dict))
        requested_mode = str(payload.get("mode") or "").strip().lower()
        mode = requested_mode if requested_mode in {"detail", "aggregate"} else (
            "aggregate" if group_count or payload.get("aggregation") else "detail"
        )
    else:
        mode = table_query_mode(payload, reject_invalid=False)
        group_count = measure_count = 0
        if mode == "aggregate":
            form = table_aggregate_form(payload)
            if form != "histogram" and isinstance(groups, list):
                group_count = sum(1 for group in groups if table_query_group_field(group))
            if form == "multiple":
                measure_count = len(measures)
            else:
                explicit_metric = form == "single" and bool(
                    str(payload.get("metricKey") or "").strip() or str(payload.get("metricFormulaText") or "").strip()
                )
                measure_count = int(explicit_metric or bool(table_measure_field(payload)))

    filters = _items(payload.get("filters"))
    operators = Counter(_filter_operator(item.get("operator")) for item in filters)
    shape: dict[str, Any] = {
        "kind": "relationship" if is_relationship else "table",
        "mode": mode,
        "filterCount": len(filters),
        "filterOperators": dict(sorted(operators.items())),
        "groupCount": group_count,
        "sortCount": len(_items(payload.get("sort"))),
        "measureCount": measure_count,
        "hasSearch": bool(str(payload.get("search") or "").strip() or payload.get("searchTerms")),
    }
    aggregation = str(payload.get("aggregation") or "").strip().lower()
    if aggregation in AGGREGATIONS:
        shape["aggregation"] = aggregation
    if is_relationship:
        mappings = _items(payload.get("fieldMappings"))
        shape["mappingCount"] = len(mappings)
        shape["relationFilterCount"] = len(_items(payload.get("relationFilters")))
        shape["hasPreAggregation"] = bool(payload.get("preAggregation")) and isinstance(payload.get("preAggregation"), dict)
    return shape


def build_query_receipt(
    *,
    request_id: str,
    duration_ms: float,
    cache_hit: bool,
    result: Mapping[str, Any] | None,
    query_shape: Mapping[str, Any],
    canceled: bool = False,
    timed_out: bool = False,
) -> dict[str, Any]:
    payload = result or {}
    public_shape = dict(query_shape)
    aggregation = payload.get("aggregation")
    if public_shape.get("kind") == "relationship" and isinstance(aggregation, str) and aggregation in VALID_RELATION_AGGREGATIONS:
        # Relationship execution always aggregates and supports at most one field measure.
        public_shape.update(
            mode="aggregate",
            aggregation=aggregation,
            groupCount=len(_items(payload.get("groups"))),
            measureCount=int(isinstance(payload.get("measure"), dict)),
        )
    rows = payload.get("rows")
    output_rows = len(rows) if isinstance(rows, list) else int(payload.get("outputRows") or 0)
    return {
        "requestId": str(request_id),
        "serverDurationMs": round(max(0.0, float(duration_ms)), 2),
        "cacheHit": bool(cache_hit),
        "inputRows": int(payload.get("totalRows") or payload.get("inputRows") or 0),
        "filteredRows": int(payload.get("filteredRows") or 0),
        "outputRows": output_rows,
        "canceled": bool(canceled),
        "timedOut": bool(timed_out),
        "queryShape": public_shape,
    }


_QUERY_EVENT_TYPES = ("table-query", "relationship-query")
QUERY_SUCCESS_STATUSES = frozenset({"ok", "success"})
QUERY_CANCELED_STATUSES = frozenset({"canceled", "cancelled"})
QUERY_TIMEOUT_STATUSES = frozenset({"timed-out", "timeout"})
_QUERY_NON_FAILURE_STATUSES = QUERY_SUCCESS_STATUSES | QUERY_CANCELED_STATUSES | QUERY_TIMEOUT_STATUSES
PUBLIC_QUERY_DETAIL_KEYS = frozenset({
    "requestId", "serverDurationMs", "cacheHit", "inputRows", "filteredRows", "outputRows",
    "canceled", "timedOut", "queryShape",
})
PUBLIC_QUERY_SHAPE_KEYS = frozenset({
    "kind", "mode", "filterCount", "filterOperators", "groupCount", "sortCount", "measureCount",
    "hasSearch", "aggregation", "mappingCount", "relationFilterCount", "hasPreAggregation",
})


def _public_query_details(value: Any) -> dict[str, Any]:
    details = value if isinstance(value, dict) else {}
    public = {key: details[key] for key in PUBLIC_QUERY_DETAIL_KEYS if key in details and key != "queryShape"}
    shape = details.get("queryShape")
    if isinstance(shape, dict):
        public["queryShape"] = {key: shape[key] for key in PUBLIC_QUERY_SHAPE_KEYS if key in shape}
    return public


def query_diagnostic_summary(
    connection: WorkspaceDatabaseConnection,
    limit: int = 50,
    *,
    slow_threshold_ms: float = 1000,
    sample_size: int = 500,
) -> dict[str, Any]:
    """Summarize query events and publish details only for the requested anomalies."""
    ensure_product_hardening_tables(connection)
    sample_sql = (
        f'SELECT "id", "事件类型", "状态", "耗时毫秒", "对象类型", "详情JSON", "创建时间" '
        f'FROM {quote_identifier(SYSTEM_EVENT_TABLE)} WHERE "事件类型" IN (?, ?) '
        f'ORDER BY "创建时间" DESC, "id" DESC LIMIT ?'
    )
    parameters = (*_QUERY_EVENT_TYPES, max(1, min(int(sample_size), 2000)))
    if type(slow_threshold_ms) in (int, float) and -(2 ** 53) <= slow_threshold_ms <= 2 ** 53:
        # Keep the capped sample order and mask only rows known to be non-anomalous.
        # Compare status bytes so NOCASE history still uses Python's exact classification.
        sample_sql = f"""
            SELECT * REPLACE (
                CASE WHEN typeof("状态") = 'VARCHAR'
                    AND encode(TRY_CAST("状态" AS VARCHAR)) IN (?, ?)
                    AND typeof("耗时毫秒") IN ('FLOAT', 'DOUBLE')
                    AND COALESCE(TRY_CAST("耗时毫秒" AS DOUBLE), 0) < CAST(? AS DOUBLE)
                THEN NULL ELSE "详情JSON" END AS "详情JSON"
            )
            FROM ({sample_sql}) AS sampled
        """
        statuses = tuple(status.encode("utf-8") for status in sorted(QUERY_SUCCESS_STATUSES))
        parameters = (*statuses, slow_threshold_ms, *parameters)
    rows = connection.execute(sample_sql, parameters).fetchall()

    failed = slow = canceled = timed_out = 0
    anomalies: list[tuple[WorkspaceRow, float]] = []
    anomalous_types: Counter[str] = Counter()
    for row in rows:
        status = row["状态"]
        duration = float(row["耗时毫秒"] or 0)
        is_slow = duration >= slow_threshold_ms
        slow += is_slow
        canceled += status in QUERY_CANCELED_STATUSES
        timed_out += status in QUERY_TIMEOUT_STATUSES
        failed += status not in _QUERY_NON_FAILURE_STATUSES
        if is_slow or status not in QUERY_SUCCESS_STATUSES:
            anomalies.append((row, duration))
            anomalous_types[row["事件类型"]] += 1

    recent = []
    for row, duration in anomalies[:max(1, min(int(limit), 200))]:
        try:
            details = decode_json_object_or_empty(row["详情JSON"])
        except (TypeError, ValueError, RecursionError):
            details = {}
        recent.append({
            "id": row["id"],
            "type": row["事件类型"],
            "status": row["状态"],
            "durationMs": duration,
            "objectType": row["对象类型"],
            "objectKey": "",
            "details": _public_query_details(details),
            "createdAt": row["创建时间"],
        })
    return {
        "total": len(rows),
        "failed": failed,
        "slow": slow,
        "canceled": canceled,
        "timedOut": timed_out,
        "byType": dict(sorted(anomalous_types.items())),
        "recent": recent,
    }

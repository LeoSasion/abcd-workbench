import hashlib
import re
from datetime import datetime
from functools import cache, partial
from typing import Any, Callable, Mapping

from calculated_fields import calculated_field_expression, list_calculated_fields
from field_profile_analysis import analyze_profile

from sqlite_helpers import quote_identifier, stripped_text_sql, table_columns, table_data_columns
from workspace_database import WorkspaceDatabaseConnection, engine_identity_column_sql
from workspace_schema import SEMANTIC_FIELD_TABLE, TABLE_FIELD_TABLE

FIELD_PROFILE_CACHE_TABLE = "字段画像缓存"
FIELD_PROFILE_MAX_DISTINCT = 15
FIELD_PROFILE_VALUE_LIMIT = 8
FIELD_PROFILE_SAMPLE_LIMIT = 6
FIELD_PROFILE_NUMERIC_SAMPLE_LIMIT = 500


def ensure_field_profile_cache_table(connection: WorkspaceDatabaseConnection) -> None:
    identity = engine_identity_column_sql(connection, FIELD_PROFILE_CACHE_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(FIELD_PROFILE_CACHE_TABLE)} (
            "id" {identity},
            "数据表键" TEXT NOT NULL,
            "字段名" TEXT NOT NULL,
            "行数" INTEGER NOT NULL DEFAULT 0,
            "画像JSON" TEXT NOT NULL DEFAULT '{{}}',
            "更新时间" TEXT NOT NULL,
            UNIQUE("数据表键", "字段名")
        )
        """
    )


def _is_numeric_text(value: str) -> bool:
    text = str(value or "").replace(",", "").strip()
    if not text:
        return False
    try:
        float(text)
        return True
    except ValueError:
        return False


def _query_non_empty_condition(column_sql: str) -> str:
    return f"{column_sql} IS NOT NULL AND {stripped_text_sql(column_sql)} <> ''"


def _calculated_field_source_fingerprint(
    connection: WorkspaceDatabaseConnection,
    table_key: str,
    field: str,
    value_expression: str,
    declared_value_type: str,
) -> str:
    """Hash the evaluated value distribution so source and lookup changes invalidate the cache."""
    digest = hashlib.sha256()
    digest.update(
        f"field-profile-v2\0{table_key}\0{field}\0{value_expression}\0{declared_value_type}".encode("utf-8")
    )
    value_sql = f"({value_expression})"
    rows = connection.execute(
        f"""
        SELECT TYPEOF({value_sql}) AS value_type,
               CAST({value_sql} AS TEXT) AS value,
               COUNT(*) AS value_count
        FROM {quote_identifier(table_key)}
        GROUP BY TYPEOF({value_sql}), CAST({value_sql} AS TEXT)
        ORDER BY value_type, value
        """
    )
    for row in rows:
        value_type = str(row["value_type"] or "null")
        value = row["value"]
        value_count = int(row["value_count"] or 0)
        encoded = b"" if value is None else str(value).encode("utf-8")
        digest.update(value_type.encode("utf-8"))
        digest.update(b"\0")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        digest.update(value_count.to_bytes(8, "big"))
    return digest.hexdigest()


def compute_field_profile(
    connection: WorkspaceDatabaseConnection,
    table_key: str,
    field: str,
    row_count: int,
    *,
    max_distinct: int = FIELD_PROFILE_MAX_DISTINCT,
    value_limit: int = FIELD_PROFILE_VALUE_LIMIT,
    value_expression: str = "",
    declared_value_type: str = "",
    source_fingerprint: str = "",
    semantic_role: str = "",
) -> dict[str, Any]:
    table_sql = quote_identifier(table_key)
    column_sql = f"({value_expression})" if value_expression else quote_identifier(field)
    non_empty_condition = _query_non_empty_condition(column_sql)
    now = datetime.now().isoformat(timespec="seconds")

    profile_rows = connection.execute(
        f"""
        WITH value_counts AS MATERIALIZED (
            SELECT CAST({column_sql} AS TEXT) AS value, COUNT(*) AS value_count
            FROM {table_sql}
            WHERE {non_empty_condition}
            GROUP BY CAST({column_sql} AS TEXT)
        ), totals AS (
            SELECT SUM(value_count) AS non_empty_count, COUNT(*) AS exact_distinct_count
            FROM value_counts
        ), top_values AS (
            SELECT * FROM value_counts ORDER BY value_count DESC, value LIMIT ?
        )
        SELECT value, value_count, non_empty_count, exact_distinct_count
        FROM top_values CROSS JOIN totals
        ORDER BY value_count DESC, value
        """,
        (max(1, int(value_limit)),),
    ).fetchall()
    if profile_rows:
        non_empty_count = int(profile_rows[0]["non_empty_count"] or 0)
        exact_distinct_count = int(profile_rows[0]["exact_distinct_count"] or 0)
    else:
        non_empty_count = 0
        exact_distinct_count = 0
    truncated = exact_distinct_count > max_distinct
    distinct_count = max_distinct + 1 if truncated else exact_distinct_count
    top_rows = profile_rows[:max(0, int(value_limit))]
    values = [
        {
            "value": str(row["value"]),
            "count": int(row["value_count"] or 0),
        }
        for row in top_rows
    ]

    sample_rows = connection.execute(
        f"""
        SELECT CAST({column_sql} AS TEXT) AS value
        FROM {table_sql}
        WHERE {non_empty_condition}
        LIMIT ?
        """,
        (FIELD_PROFILE_NUMERIC_SAMPLE_LIMIT,),
    ).fetchall()
    sample_values = [str(row["value"]) for row in sample_rows]
    numeric_count = sum(1 for value in sample_values if _is_numeric_text(value))
    numeric_ratio = (numeric_count / len(sample_values)) if sample_values else 0.0
    sample_preview: list[str] = []
    for value in sample_values:
        if value not in sample_preview:
            sample_preview.append(value)
        if len(sample_preview) >= FIELD_PROFILE_SAMPLE_LIMIT:
            break

    empty_count = max(int(row_count) - non_empty_count, 0)
    empty_rate = (empty_count / int(row_count)) if row_count else 0.0
    groupable = 1 < distinct_count <= max_distinct and not truncated
    inferred_value_type = "number" if numeric_ratio >= 0.75 else "text"
    normalized_declared_type = str(declared_value_type or "").strip().lower()
    if not sample_values and normalized_declared_type:
        inferred_value_type = normalized_declared_type
    profile = {
        "tableKey": table_key,
        "field": field,
        "rowCount": int(row_count),
        "nonEmptyCount": non_empty_count,
        "emptyCount": empty_count,
        "emptyRate": round(empty_rate, 6),
        "distinctCount": distinct_count,
        "truncated": truncated,
        "groupable": groupable,
        "numericRatio": round(numeric_ratio, 6),
        "valueType": inferred_value_type,
        "values": values,
        "samples": sample_preview,
        "updatedAt": now,
    }
    if source_fingerprint:
        profile["sourceFingerprint"] = source_fingerprint
    profile["analysis"] = analyze_profile(profile, sample_values, exact_distinct_count, semantic_role, declared_value_type)
    return profile


def load_or_refresh_field_profiles(
    connection: WorkspaceDatabaseConnection,
    table_key: str,
    columns: list[str],
    row_count: int,
    *,
    max_distinct: int = FIELD_PROFILE_MAX_DISTINCT,
    value_limit: int = FIELD_PROFILE_VALUE_LIMIT,
    field_expressions: dict[str, str] | None = None,
    field_value_types: dict[str, str] | None = None,
    force_refresh: bool = False,
    before_field: Callable[[int, str], None] | None = None,
) -> list[dict[str, Any]]:
    if not table_key or not columns:
        return []
    ensure_field_profile_cache_table(connection)
    cached = {} if force_refresh else _cached_profile_map(connection, {table_key: (columns, row_count)}).get(table_key, {})
    requested = set(columns)

    expressions = field_expressions or {}
    value_types = dict(field_value_types or {})
    roles: dict[str, str] = {}
    for metadata_table, column, target in (
        (SEMANTIC_FIELD_TABLE, "字段角色", roles),
        (TABLE_FIELD_TABLE, "字段类型", value_types),
    ):
        if column in table_columns(connection, metadata_table):
            for row in connection.execute(
                f'SELECT "字段名", {quote_identifier(column)} FROM {quote_identifier(metadata_table)} '
                'WHERE "数据表键" = ? AND "字段名" IN (SELECT UNNEST(?))',
                (table_key, list(requested)),
            ).fetchall():
                target.setdefault(str(row["字段名"]), str(row[column] or ""))
    fingerprints = {
        field: _calculated_field_source_fingerprint(
            connection,
            table_key,
            field,
            expression,
            value_types.get(field, ""),
        )
        for field, expression in expressions.items()
        if field in requested
    }
    profiles: list[dict[str, Any]] = []
    pending = {}
    for index, field in enumerate(columns):
        if before_field:
            before_field(index, field)
        profile = cached.get(field)
        expected_fingerprint = fingerprints.get(field, "")
        if expected_fingerprint and profile and profile.get("sourceFingerprint") != expected_fingerprint:
            profile = None
        if not profile:
            profile = compute_field_profile(
                connection,
                table_key,
                field,
                int(row_count),
                max_distinct=max_distinct,
                value_limit=value_limit,
                value_expression=expressions.get(field, ""),
                declared_value_type=value_types.get(field, ""),
                source_fingerprint=expected_fingerprint,
                semantic_role=roles.get(field, ""),
            )
            pending[field] = (json_dumps_compact(profile),
                              profile.get("updatedAt") or datetime.now().isoformat(timespec="seconds"))
        profiles.append(profile)

    if pending:
        # Send one cache update for a completed analysis, never commit a cancelled prefix.
        connection.execute(
            f"""
            INSERT INTO {quote_identifier(FIELD_PROFILE_CACHE_TABLE)}
                ("数据表键", "字段名", "行数", "画像JSON", "更新时间")
            SELECT ?, UNNEST(?), ?, UNNEST(?), UNNEST(?)
            ON CONFLICT("数据表键", "字段名")
            DO UPDATE SET
                "行数" = excluded."行数",
                "画像JSON" = excluded."画像JSON",
                "更新时间" = excluded."更新时间"
            """,
            (table_key, list(pending), int(row_count), [p[0] for p in pending.values()],
             [p[1] for p in pending.values()]),
        )
        connection.commit()
    return profiles


def _cached_profile_map(
    connection: WorkspaceDatabaseConnection,
    requests: dict[str, tuple[list[str], int]],
) -> dict[str, dict[str, dict[str, Any]]]:
    requested = [(table, field, int(count)) for table, (fields, count) in requests.items()
                 if table for field in dict.fromkeys(fields)]
    if not requested:
        return {}
    rows = connection.execute(
        f"""
        SELECT "数据表键", "字段名", "画像JSON"
        FROM {quote_identifier(FIELD_PROFILE_CACHE_TABLE)}
        WHERE ("数据表键", "字段名", "行数") IN (SELECT UNNEST(?), UNNEST(?), UNNEST(?))
        """,
        [list(values) for values in zip(*requested)],
    ).fetchall()
    cached: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        try:
            profile = json_loads_dict(str(row["画像JSON"] or "{}"))
        except ValueError:
            continue
        if profile:
            cached.setdefault(str(row["数据表键"]), {})[str(row["字段名"])] = profile
    return cached


def load_cached_field_profiles(
    connection: WorkspaceDatabaseConnection,
    table_key: str,
    columns: list[str],
    row_count: int,
) -> list[dict[str, Any]]:
    """Return valid cached profiles without creating schema or scanning source data."""
    if not table_key or not columns:
        return []
    return load_cached_field_profiles_for_tables(connection, {table_key: columns}, {table_key: row_count})[table_key]


def load_cached_field_profiles_for_tables(
    connection: WorkspaceDatabaseConnection,
    table_fields: dict[str, list[str]],
    row_counts: dict[str, int],
) -> dict[str, list[dict[str, Any]]]:
    """Read requested historical profiles together, without evaluating any source fields."""
    requests = {table: (fields, row_counts[table]) for table, fields in table_fields.items() if table and fields}
    cached = _cached_profile_map(connection, requests) if requests and table_columns(connection, FIELD_PROFILE_CACHE_TABLE) else {}
    result = {}
    for table, fields in table_fields.items():
        profiles = cached.get(table, {})
        result[table] = [profiles[field] for field in fields if field in profiles]
    return result


def analyze_table_fields(
    connection: WorkspaceDatabaseConnection,
    table_key: str,
    requested: list[Any] | None,
    *,
    on_analyzing: Callable[[int], None],
    before_field: Callable[[int, str, int], None] | None = None,
    requested_only: bool = False,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Refresh the requested fields and return the available saved profiles in schema order."""
    raw_fields = table_data_columns(connection, table_key)
    calculated_by_name = {
        str(item.get("name") or ""): item
        for item in list_calculated_fields(connection, table_key, enabled_only=True)
        if str(item.get("name") or "")
    }
    all_fields = [*raw_fields, *[field for field in calculated_by_name if field not in raw_fields]]
    requested_fields = list(dict.fromkeys(
        str(field or "").strip() for field in (all_fields if requested is None else requested) if str(field or "").strip()
    ))
    unknown_fields = [field for field in requested_fields if field not in all_fields]
    if unknown_fields:
        raise ValueError(f"字段不存在或不可分析：{'、'.join(unknown_fields[:5])}")
    if not requested_fields:
        raise ValueError("当前数据源没有可分析字段")

    row_count = int(connection.execute(
        f"SELECT COUNT(*) FROM {quote_identifier(table_key)}"
    ).fetchone()[0] or 0)
    expressions = {}
    value_types = {}
    for field in requested_fields:
        calculated = calculated_by_name.get(field)
        if calculated:
            expressions[field] = calculated_field_expression(connection, table_key, field)
            value_types[field] = str(calculated.get("valueType") or "")
    on_analyzing(len(requested_fields))
    profiles = load_or_refresh_field_profiles(
        connection,
        table_key,
        requested_fields,
        row_count,
        field_expressions=expressions,
        field_value_types=value_types,
        force_refresh=True,
        before_field=(lambda index, field: before_field(index, field, len(requested_fields))) if before_field else None,
    )
    if requested_only or requested_fields == all_fields:
        return requested_fields, profiles
    return requested_fields, load_cached_field_profiles(connection, table_key, all_fields, row_count)


def invalidate_field_profile_keys(
    connection: WorkspaceDatabaseConnection,
    fields: list[tuple[str, str]],
) -> None:
    """Invalidate exact fields without affecting other saved analysis."""
    if fields and table_columns(connection, FIELD_PROFILE_CACHE_TABLE):
        connection.execute(
            f'DELETE FROM {quote_identifier(FIELD_PROFILE_CACHE_TABLE)} '
            'WHERE ("数据表键", "字段名") IN (SELECT UNNEST(?), UNNEST(?))',
            [list(values) for values in zip(*fields)],
        )


def invalidate_profiles_for_field_config_changes(
    connection: WorkspaceDatabaseConnection,
    incoming_types: Mapping[tuple[str, str], str],
    *,
    replaced_table: str | None = None,
) -> None:
    """Forget saved analysis when its declared field type is changed or removed."""
    if not table_columns(connection, FIELD_PROFILE_CACHE_TABLE):
        return
    table_keys = {key[0] for key in incoming_types}
    if replaced_table is not None:
        table_keys.add(replaced_table)
    if not table_keys:
        return
    rows = connection.execute(
        f'SELECT p."数据表键", p."字段名", f."字段类型" FROM {quote_identifier(FIELD_PROFILE_CACHE_TABLE)} AS p '
        f'LEFT JOIN {quote_identifier(TABLE_FIELD_TABLE)} AS f '
        'ON f."数据表键" = p."数据表键" AND f."字段名" = p."字段名" '
        'WHERE p."数据表键" IN (SELECT UNNEST(?))',
        (list(table_keys),),
    ).fetchall()
    changed = []
    for row in rows:
        key = (str(row["数据表键"]), str(row["字段名"]))
        if (key in incoming_types or key[0] == replaced_table) and str(row["字段类型"] or "") != incoming_types.get(key, ""):
            changed.append(key)
    invalidate_field_profile_keys(connection, changed)


def invalidate_field_profiles(connection: WorkspaceDatabaseConnection, table_key: str = "") -> int:
    """Invalidate derived profiles in the caller's transaction without recomputing them."""
    if not table_columns(connection, FIELD_PROFILE_CACHE_TABLE):
        return 0
    if table_key:
        cursor = connection.execute(
            f'DELETE FROM {quote_identifier(FIELD_PROFILE_CACHE_TABLE)} WHERE "数据表键" = ?',
            (table_key,),
        )
    else:
        cursor = connection.execute(f"DELETE FROM {quote_identifier(FIELD_PROFILE_CACHE_TABLE)}")
    return max(0, int(getattr(cursor, "rowcount", 0) or 0))


def json_loads_dict(value: str) -> dict[str, Any]:
    import json

    payload = json.loads(value or "{}")
    if not isinstance(payload, dict):
        raise ValueError("profile JSON must be an object")
    return payload


def json_dumps_compact(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def normalize_profile_text(value: Any) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"[\s_\-—–/\\|:：,，.。;；()（）\[\]【】]+", "", text)


class FieldValueProfileSampler:
    """Reuse value distributions within one read phase of a single connection."""

    def __init__(self, connection: WorkspaceDatabaseConnection) -> None:
        self._connection = connection
        self._profiles: dict[tuple[str, tuple[str, ...], int], list[dict[str, Any]]] = {}

    def sample(
        self,
        table_key: str,
        columns: list[str],
        *,
        max_distinct: int = FIELD_PROFILE_MAX_DISTINCT,
    ) -> list[dict[str, Any]]:
        key = table_key, tuple(columns), max_distinct
        if key not in self._profiles:
            self._profiles[key] = sample_field_value_profiles(
                self._connection, table_key, columns, max_distinct=max_distinct,
            )
        return self._profiles[key]


class RequestValueProfiles:
    """Reuse only within a single read-only planning call, including empty results."""

    def __init__(self, connection: WorkspaceDatabaseConnection, table_key: str = ""):
        self.connection = connection
        self.table_key = table_key
        self._profiles: dict[str, dict[str, dict | None]] = {}
        self.considered = self.grouped = 0

    def read(self, table: str, columns: list[str]) -> list[dict]:
        if self.table_key and self.table_key != table:
            return []
        store = self._profiles.setdefault(table, {})
        missing = list(dict.fromkeys(c for c in columns if c not in store))
        for i in range(0, len(missing), 48):
            batch = missing[i:i + 48]
            self.considered += len(batch)
            # More than 15 *observed* SQL values rules out eligibility. A small
            # sample never establishes eligibility or supplies counts to the UI.
            names = ", ".join(f"CAST({quote_identifier(c)} AS TEXT)" for c in batch)
            sample = self.connection.execute(
                f"SELECT {names} FROM {quote_identifier(table)} LIMIT 96"
            ).fetchall()
            remaining = []
            for j, field in enumerate(batch):
                distinct = {row[j] for row in sample if row[j] is not None and row[j].strip()}
                if len(distinct) <= FIELD_PROFILE_MAX_DISTINCT:
                    remaining.append(field)
            self.grouped += len(remaining)
            profiles = sample_field_value_profiles(self.connection, table, remaining)
            store.update(dict.fromkeys(batch))
            store.update({p["field"]: p for p in profiles if p.get("groupable")})
        return [p for c in columns if (p := store.get(c)) is not None]


def sample_field_value_profiles(
    connection: WorkspaceDatabaseConnection,
    table_key: str,
    columns: list[str],
    *,
    max_distinct: int = FIELD_PROFILE_MAX_DISTINCT,
    value_limit: int = FIELD_PROFILE_VALUE_LIMIT,
) -> list[dict[str, Any]]:
    if not table_key or not columns:
        return []
    profiles: list[dict[str, Any]] = []
    table_sql = quote_identifier(table_key)
    for column in columns:
        column_sql = quote_identifier(column)
        rows = connection.execute(
            f"""
            SELECT CAST({column_sql} AS TEXT) AS value, COUNT(*) AS count
            FROM {table_sql}
            WHERE {_query_non_empty_condition(column_sql)}
            GROUP BY CAST({column_sql} AS TEXT)
            ORDER BY count DESC, value
            LIMIT ?
            """,
            (max_distinct + 1,),
        ).fetchall()
        if len(rows) <= 1:
            continue
        truncated = len(rows) > max_distinct
        values = [
            {
                "value": str(row["value"]),
                "count": int(row["count"] or 0),
            }
            for row in rows[:value_limit]
        ]
        profiles.append(
            {
                "field": column,
                "distinctCount": len(rows) if not truncated else max_distinct + 1,
                "truncated": truncated,
                "groupable": not truncated,
                "values": values,
            }
        )
    return profiles


def prompt_value_terms(prompt: str) -> list[str]:
    terms: list[str] = []
    for quoted in re.findall(r"[“\"']([^”\"']{1,30})[”\"']", prompt):
        terms.append(quoted)
    for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9_]{2,30}", prompt):
        terms.append(token)
    stop_words = {
        "生成",
        "新增",
        "添加",
        "增加",
        "创建",
        "制作",
        "指标",
        "指标卡",
        "图表",
        "看板",
        "仪表盘",
        "求和",
        "汇总",
        "统计",
        "能不能",
        "可以",
        "一个",
        "新的",
        "显示",
        "查看",
        "帮我",
    }
    normalized: list[str] = []
    for term in terms:
        value = normalize_profile_text(term)
        if len(value) < 2 or value in stop_words:
            continue
        if value not in normalized:
            normalized.append(value)
    return normalized


NUMERIC_COMPARISON_OPERATORS = {
    ">": "gt",
    "大于": "gt",
    ">=": "gte",
    "大于等于": "gte",
    "<": "lt",
    "小于": "lt",
    "<=": "lte",
    "小于等于": "lte",
    "!=": "notEquals",
    "不等于": "notEquals",
    "=": "equals",
    "==": "equals",
    "等于": "equals",
    "为": "equals",
}


def prompt_numeric_field_operator(prompt: str, field: str, value: str) -> str:
    if not field or not value:
        return ""
    comparison_pattern = re.compile(
        rf"{re.escape(field)}\s*(大于等于|小于等于|不等于|>=|<=|!=|==|>|<|=|大于|小于|等于|为)\s*(-?\d+(?:\.\d+)?)"
    )
    for match in comparison_pattern.finditer(prompt):
        if float(match.group(2)) == float(value):
            return NUMERIC_COMPARISON_OPERATORS.get(match.group(1), "")
    return ""


def numeric_term_matches(value: str, terms: set[str]) -> bool:
    try:
        numeric_value = float(value)
    except ValueError:
        return False
    return any(float(term) == numeric_value for term in terms)


def prompt_text_field_operator(prompt: str, field: str, value: str) -> str:
    if not field or not value:
        return ""
    constraint_pattern = re.compile(rf"{re.escape(field)}\s*(包含|等于|为|=)\s*([^且，并和。;；]+)")
    normalized_value = normalize_profile_text(value)
    for match in constraint_pattern.finditer(prompt):
        requested_value = normalize_profile_text(match.group(2))
        if requested_value and (requested_value in normalized_value or normalized_value in requested_value):
            return "contains" if match.group(1) == "包含" else "equals"
    return ""


def match_value_filter_candidates(
    connection: WorkspaceDatabaseConnection,
    prompt: str,
    table_items: list[dict[str, Any]],
    *,
    table_key: str = "",
    max_distinct: int = FIELD_PROFILE_MAX_DISTINCT,
    limit: int = 8,
    value_profiles: FieldValueProfileSampler | None = None,
    profiles_for_request: RequestValueProfiles | None = None,
) -> list[dict[str, Any]]:
    normalized_prompt = normalize_profile_text(prompt)
    terms = prompt_value_terms(prompt)
    numeric_filter_terms = {
        normalize_profile_text(value)
        for value in re.findall(r"(?:==|>=|<=|=|>|<|等于|不等于|大于|小于|为)\s*(-?\d+(?:\.\d+)?)", prompt)
    }
    numeric_filter_terms.update(
        normalize_profile_text(value)
        for value in re.findall(r"[“\"'](-?\d+(?:\.\d+)?)[”\"']", prompt)
    )
    if not normalized_prompt or (not terms and not numeric_filter_terms):
        return []
    value_profiles = value_profiles or FieldValueProfileSampler(connection)
    fallback_columns = cache(partial(table_data_columns, connection))
    scored: list[tuple[int, dict[str, Any]]] = []
    for table in table_items:
        current_table_key = str(table.get("tableKey") or "")
        if table_key and current_table_key != table_key:
            continue
        columns = [str(column) for column in table.get("columnsList", [])]
        if not columns:
            raw_columns = table.get("columns", [])
            columns = [str(column) for column in raw_columns if isinstance(column, str)] if isinstance(raw_columns, list) else []
        if not columns and current_table_key:
            columns = fallback_columns(current_table_key)
        if not columns or not current_table_key:
            continue
        profiles = (profiles_for_request.read(current_table_key, columns)
                    if profiles_for_request is not None and max_distinct == FIELD_PROFILE_MAX_DISTINCT
                    else value_profiles.sample(current_table_key, columns, max_distinct=max_distinct))
        for profile in profiles:
            if not profile.get("groupable"):
                continue
            field = str(profile.get("field") or "")
            normalized_field = normalize_profile_text(field)
            for option in profile.get("values", []):
                value = str(option.get("value") or "").strip()
                normalized_value = normalize_profile_text(value)
                if not normalized_value:
                    continue
                score = 0
                value_matched = False
                candidate_operator = "equals"
                numeric_value = bool(re.fullmatch(r"-?\d+(?:\.\d+)?", normalized_value))
                numeric_operator = prompt_numeric_field_operator(prompt, field, value) if numeric_value else ""
                text_operator = prompt_text_field_operator(prompt, field, value) if not numeric_value else ""
                if (
                    numeric_value
                    and numeric_term_matches(normalized_value, numeric_filter_terms)
                    and normalized_field in normalized_prompt
                    and numeric_operator
                ):
                    score += 180 + min(len(normalized_value), 24)
                    value_matched = True
                    candidate_operator = numeric_operator
                elif text_operator:
                    score += 210 + min(len(normalized_value), 24)
                    value_matched = True
                    candidate_operator = text_operator
                elif (
                    not numeric_value
                    and len(normalized_value) >= 2
                    and normalized_value in normalized_prompt
                ):
                    score += 180 + min(len(normalized_value), 24)
                    value_matched = True
                elif (
                    not numeric_value
                    and len(normalized_value) >= 2
                    and any(term and term in normalized_value for term in terms)
                ):
                    score += 120
                    value_matched = True
                if not value_matched:
                    continue
                if normalized_field and normalized_field in normalized_prompt:
                    score += 30
                if table_key and current_table_key == table_key:
                    score += 24
                scored.append(
                    (
                        score + min(int(option.get("count") or 0), 50),
                        {
                            "id": f"{current_table_key}:{field}:{value}",
                            "label": f"{table.get('name') or current_table_key}-{field}{candidate_operator}:{value}",
                            "tableKey": current_table_key,
                            "tableName": str(table.get("name") or current_table_key),
                            "field": field,
                            "value": value,
                            "operator": candidate_operator,
                            "count": int(option.get("count") or 0),
                            "distinctCount": int(profile.get("distinctCount") or 0),
                            "source": "value",
                            "score": score,
                            "reason": (
                                f"问题明确要求字段“{field}”按 {candidate_operator} {value} 筛选。"
                                if numeric_value
                                else f"“{value}”是字段“{field}”中已验证存在的取值，适合作为局部筛选。"
                            ),
                        },
                    )
                )
    dedup: dict[tuple[str, str, str], tuple[int, dict[str, Any]]] = {}
    for score, candidate in scored:
        key = (candidate["tableKey"], candidate["field"], candidate["value"])
        if key not in dedup or score > dedup[key][0]:
            dedup[key] = (score, candidate)
    return [
        candidate
        for _, candidate in sorted(dedup.values(), key=lambda item: (-item[0], str(item[1]["label"])))[:limit]
    ]

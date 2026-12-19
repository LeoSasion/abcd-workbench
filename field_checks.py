"""Read-only, opt-in checks for a single resolved column. Never update field profiles."""
from __future__ import annotations

import math
from typing import Any

from sqlite_helpers import quote_identifier
from workspace_database import WorkspaceDatabaseConnection

COUNT_CHECKS = {"blank", "distinct", "duplicates", "top"}
NUMERIC_CHECKS = {"zeroDash", "numberFormat", "range", "median", "distribution"}
DATE_CHECKS = {"dateFormat", "dateRange"}
CHECKS = COUNT_CHECKS | NUMERIC_CHECKS | DATE_CHECKS | {"length", "spaces"}
# Keep parsing and the eight distribution intervals aligned with frontend/src/fieldChecks.ts.
NUMBER_PATTERN = r"[￥¥$]?[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?%?"
ZERO_PATTERN = r"[￥¥$]?[+-]?(?:(?:0+|0{1,3}(?:,000)+)(?:\.0*)?|\.0+)(?:[eE][+-]?[0-9]+)?%?"
SPACES = " \t\n\r\f\v\u00a0\u3000"
DATE_PATTERN = r"[1-9][0-9]{3}-[0-9]{1,2}-[0-9]{1,2}(?:[ T](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?)?"
HISTOGRAM = ("n < 0", "n = 0", "n > 0 AND n < 1", "n >= 1 AND n < 10",
             "n >= 10 AND n < 100", "n >= 100 AND n < 1000", "n >= 1000 AND n < 10000", "n >= 10000")


def validate_field_checks(checks: Any) -> list[str]:
    if not isinstance(checks, list) or not checks:
        raise ValueError("请至少选择一项检查")
    if len(checks) > len(CHECKS) or any(not isinstance(c, str) or c not in CHECKS for c in checks):
        raise ValueError("包含不支持的检查项")
    selected = set(checks)
    if "top" in selected and not selected <= COUNT_CHECKS:
        raise ValueError("常见值只可与空白、不同取值和重复检查一起执行")
    return sorted(selected)


def field_check_stats(
    connection: WorkspaceDatabaseConnection, table_key: str, field: str, checks: list[str],
    *, value_expression: str = "",
) -> dict[str, Any]:
    """The optional expression is compiled from a saved calculated field, never request text."""
    selected = set(validate_field_checks(checks))
    column = f"({value_expression})" if value_expression else quote_identifier(field)
    # Use explicit whitespace on both clients. Keep leading zeroes for identifiers.
    source = (
        f"SELECT CAST({column} AS VARCHAR) AS original FROM {quote_identifier(table_key)}"
    )
    if selected <= {"blank", "zeroDash"}:
        # Count directly. An ordinary non-space ASCII prefix rules out a blank,
        # and a leading 1–9 rules out zero. No general numeric cast on this path.
        white = f"[{SPACES}]*"
        counts = ["count(*) AS total"]
        if "blank" in selected:
            counts.append("count(*) FILTER (WHERE CASE WHEN ascii(original) BETWEEN 33 AND 126 THEN false "
                          f"ELSE original IS NULL OR regexp_full_match(original, '{white}') END) AS blank")
        if "zeroDash" in selected:
            counts.extend((
                "count(*) FILTER (WHERE CASE WHEN ascii(original) BETWEEN 49 AND 57 THEN false "
                f"ELSE regexp_full_match(original, '{white}{ZERO_PATTERN}{white}') END) AS zero",
                "count(*) FILTER (WHERE CASE WHEN ascii(original) BETWEEN 48 AND 57 THEN false "
                f"ELSE regexp_full_match(original, '{white}-{white}') END) AS dash",
            ))
        row = connection.execute(f"SELECT {', '.join(counts)} FROM ({source}) raw_values").fetchone()
        return {("rows" if name == "total" else name): row[name] for name in row.keys()}

    cleaned = (f"CASE WHEN original = '' THEN NULL WHEN regexp_matches(original, '^[{SPACES}]|[{SPACES}]$') "
               f"THEN NULLIF(trim(original, '{SPACES}'), '') ELSE original END")
    if "top" in selected:
        # Normalize once per original category, then merge equivalent spellings.
        # Keep the blank group in the denominator but never among displayed values.
        unique = ", count(v) OVER () AS kinds" if selected & {"distinct", "duplicates"} else ""
        groups = connection.execute(f"""
            WITH raw_groups AS (
                SELECT original, count(*) AS occurrences FROM ({source}) raw_values GROUP BY original
            ), grouped AS (
                SELECT {cleaned} AS v, sum(occurrences) AS freq FROM raw_groups GROUP BY v
            )
            SELECT v, freq, sum(freq) OVER () AS rows_total,
                   sum(freq) FILTER (WHERE v IS NOT NULL) OVER () AS filled {unique}
            FROM grouped
            ORDER BY v IS NULL, freq DESC, v LIMIT 8
        """).fetchall()
        total = int(groups[0]["rows_total"]) if groups else 0
        filled = int(groups[0]["filled"] or 0) if groups else 0
        stats = {"rows": total, "nonEmpty": filled,
                 "top": [{"value": row["v"], "count": row["freq"]} for row in groups if row["v"] is not None]}
        if "blank" in selected:
            stats["blank"] = total - filled
        if "distinct" in selected:
            stats["distinct"] = groups[0]["kinds"] if groups else 0
        if "duplicates" in selected:
            stats["duplicates"] = filled - (groups[0]["kinds"] if groups else 0)
        return stats

    normalized = f"SELECT original, {cleaned} AS v FROM ({source}) raw_values"
    projections = ["count(*) AS rows_total"]
    if "blank" in selected:
        projections.append("count(*) - count(v) AS blank")
    if "distinct" in selected:
        projections.append('count(DISTINCT v) AS "distinct"')
    if "duplicates" in selected:
        projections.append("count(v) - count(DISTINCT v) AS duplicates")
    if "spaces" in selected:
        projections.append("count(*) FILTER (WHERE original <> v) AS spaces")
    if "length" in selected:
        projections.extend(("min(length(v)) AS shortest", "max(length(v)) AS longest"))
    if selected & NUMERIC_CHECKS:
        converted = (
            f"SELECT *, CASE WHEN regexp_full_match(v, '{NUMBER_PATTERN}') "
            "THEN try_cast(CASE WHEN regexp_matches(v, '[￥¥$,%]') THEN translate(v, '￥¥$,%', '') ELSE v END AS DOUBLE) END AS parsed "
            f"FROM ({normalized}) cleaned"
        )
        normalized = (
            "SELECT *, CASE WHEN isfinite(parsed) THEN "
            "CASE WHEN ends_with(v, '%') THEN parsed / 100 ELSE parsed END END AS n "
            f"FROM ({converted}) converted"
        )
        if "zeroDash" in selected:
            projections.extend((f"count(*) FILTER (WHERE n = 0 AND regexp_full_match(v, '{ZERO_PATTERN}')) AS zero",
                                "count(*) FILTER (WHERE v = '-') AS dash"))
        if "numberFormat" in selected:
            projections.extend(("count(n) AS numbers", 'count(*) FILTER (WHERE n IS NULL AND v <> \'-\') AS "invalidNumbers"'))
            if "zeroDash" not in selected:
                projections.append("count(*) FILTER (WHERE v = '-') AS dash")
        if "range" in selected:
            projections.extend(("min(n) AS minimum", "max(n) AS maximum"))
        if "median" in selected:
            projections.append("median(n) AS median")
        if "distribution" in selected:
            projections.extend(f"count(*) FILTER (WHERE {condition}) AS bin{i}" for i, condition in enumerate(HISTOGRAM))
    if selected & DATE_CHECKS:
        normalized = (
            f"SELECT *, CASE WHEN regexp_full_match(d, '{DATE_PATTERN}') "
            "THEN try_cast(d AS TIMESTAMP) END AS stamp "
            f"FROM (SELECT *, replace(v, '/', '-') AS d FROM ({normalized}) values_for_dates) dates"
        )
        if "dateFormat" in selected:
            projections.extend(("count(stamp) AS dates", 'count(*) FILTER (WHERE stamp IS NULL AND v <> \'-\') AS "invalidDates"'))
            if not selected & {"zeroDash", "numberFormat"}:
                projections.append("count(*) FILTER (WHERE v = '-') AS dash")
        if "dateRange" in selected:
            projections.extend(("CAST(min(stamp) AS VARCHAR) AS earliest", "CAST(max(stamp) AS VARCHAR) AS latest"))

    row = connection.execute(f"SELECT {', '.join(projections)} FROM ({normalized}) checked").fetchone()
    stats = {name: row[name] for name in row.keys()}
    stats["rows"] = stats.pop("rows_total")
    if "distribution" in selected:
        stats["distribution"] = [stats.pop(f"bin{i}") for i in range(len(HISTOGRAM))]
    if "median" in selected and stats["median"] is not None and not math.isfinite(stats["median"]):
        raise ValueError("中位数超出数值范围，请核对原始数据")
    return stats

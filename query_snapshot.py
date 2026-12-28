"""Version table results inside the same DuckDB read transaction that produced them."""
from calculated_fields import TALENT_NICKNAME_LOOKUP_FORMULA, analysis_field_names, list_calculated_fields
from deterministic_json import sha256_compact_sorted_json as digest
from operation_runtime import OperationConflict
from relationship_tools import normalize_filter_operator
from sqlite_helpers import quote_identifier as q, table_columns, table_exists
from table_query_tools import (
    external_detail_relationships, search_keywords, table_aggregate_form, table_measure_field, table_query_mode,
)
from workspace_schema import (
    METRIC_TABLE, NAV_TABLE, SEMANTIC_FIELD_TABLE, TABLE_FIELD_TABLE, TALENT_MAP_TABLE,
)


class QueryVersionChanged(OperationConflict):
    code = "QUERY_VERSION_CHANGED"

    def __init__(self):
        super().__init__("来源或查询条件已变化，请刷新原结果，核对后重试")


def version_requested(payload):
    return payload.get("versioned") is True or "expectedQueryVersion" in payload or "expectedSourceVersion" in payload


def _range_version(source, shape, dependencies):
    """Cross-check populations, independently of grouping, paging and display columns.

    Retain metric and external dependencies conservatively. A matching version
    never substitutes for checking the exact query version on a later read.
    """
    raw = shape.get("filters")
    filters = set()
    for rule in raw if isinstance(raw, list) else ():
        if isinstance(rule, dict) and rule.get("enabled", True) is not False:
            field = str(rule.get("field", "")).strip()
            if field:
                operator = normalize_filter_operator(str(rule.get("operator", "contains")))
                value = "" if operator in {"empty", "notEmpty"} else rule.get("value", "")
                filters.add(digest([field, operator, value]))
    form = table_aggregate_form(shape) if table_query_mode(shape) == "aggregate" else "detail"
    if form == "histogram":
        # Histogram bins exclude blank measures even without an explicit filter.
        filters.add(digest([table_measure_field(shape), "notEmpty", ""]))
    metric = str(shape.get("metricKey") or "").strip() if form in {"detail", "single"} else ""
    formula = str(shape.get("metricFormulaText") or "").strip() if form == "single" else ""
    keywords = search_keywords(shape.get("search"), shape.get("searchTerms"))
    columns = shape.get("searchColumns")
    search_fields = sorted({str(col).strip() for col in columns}) if keywords and isinstance(columns, list) else []
    return digest(["table-range-v1", source, dependencies, sorted(filters), sorted(keywords), search_fields,
                   metric, formula])


def _metadata(db, name, table):
    fields = table_columns(db, name)
    if "数据表键" not in fields:
        return []
    rows = db.execute(f'SELECT * FROM main.{q(name)} WHERE "数据表键" = ? ORDER BY ALL', (table,))
    return [tuple(row) for row in rows.fetchall()]


def _table_stamp(db, table):
    fields = table_columns(db, table)
    if not fields:
        raise QueryVersionChanged()
    # Use the stable registered identity, not DuckDB's connection-local table_oid.
    # Include the physical id in each row hash: swapping two amounts must not
    # preserve the digest. Only constant-sized aggregates leave DuckDB.
    columns = ", ".join(map(q, fields))
    stamp = db.execute(f"""
        SELECT count(*), sum(h), bit_xor(hash(h::VARCHAR))
        FROM (SELECT hash({columns}) AS h FROM main.{q(table)})
    """).fetchone()
    schema = db.execute(f"SELECT * FROM main.{q(table)} LIMIT 0").description
    return table, _metadata(db, NAV_TABLE, table), [(col[0], str(col[1])) for col in schema], tuple(stamp)


class QuerySnapshot:
    """Memoization lasts exactly one read_snapshot, including all pivot subtotals."""

    def __init__(self, db):
        self.db = db
        self.sources = {}

    def _source(self, table):
        if table not in self.sources:
            db = self.db
            formulas = list_calculated_fields(db, table)
            lookup = any(field["formulaType"] == TALENT_NICKNAME_LOOKUP_FORMULA for field in formulas)
            self.sources[table] = digest([
                _table_stamp(db, table), formulas,
                _metadata(db, METRIC_TABLE, table),
                _metadata(db, SEMANTIC_FIELD_TABLE, table),
                _metadata(db, TABLE_FIELD_TABLE, table),
                _table_stamp(db, TALENT_MAP_TABLE) if lookup and table_exists(db, TALENT_MAP_TABLE) else None,
            ], default=str)
        return self.sources[table]

    def _dependencies(self, table, result):
        # The detail planner resolves duplicate output names, implicit search
        # columns and metric filters. Fingerprint just the relationships it used.
        fields = set(result.get("externalFields", ()))
        if not fields:
            return []
        models = external_detail_relationships(self.db, table, analysis_field_names(self.db, table))
        used = [model for model in models if any(
            item["outputField"] in fields for item in model["preAggregation"]["measures"]
        )]
        return [used, {right: self._source(right) for right in {r["rightTableKey"] for r in used}}]

    def source_versions(self, scope, subject, tables):
        """Compare shared input tables independently of filters and grouping."""
        return {table: digest(["table-query-v1", scope, subject, self._source(table)]) for table in tables}

    def versions(self, scope, subject, table, payload, detail=None):
        source = self.source_versions(scope, subject, [table])[table]
        if payload.get("expectedSourceVersion", source) != source:
            raise QueryVersionChanged()
        omit = {"versioned", "expectedQueryVersion", "expectedSourceVersion", "operationKey"}
        if detail is not None:
            omit.update({"offset", "limit", "previewColumns"})
        shape = {k: v for k, v in payload.items() if k not in omit}
        dependencies = self._dependencies(table, detail) if detail is not None else []
        query = digest([source, shape, dependencies])
        if payload.get("expectedQueryVersion", query) != query:
            raise QueryVersionChanged()
        versions = {"sourceVersion": source, "queryVersion": query,
                    "rangeVersion": _range_version(source, shape, dependencies)}
        if dependencies:
            versions["sourceVersions"] = self.source_versions(scope, subject, [table, *dependencies[1]])
        if detail is None:
            # A pivot changes grouping and presentation order between cells and
            # totals. Everything that determines the measure population is fixed.
            versions["aggregateVersion"] = digest([source, {
                k: v for k, v in shape.items() if k not in {"groupFields", "sort", "limit"}
            }])
        return versions

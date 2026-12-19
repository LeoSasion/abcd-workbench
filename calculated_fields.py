import json
import sqlite3
import hashlib
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from datetime import datetime
from functools import cache
from typing import Any, Callable, Iterator

from formula_engine import (
    FormulaError,
    ast_dependencies,
    ast_to_sql,
    dump_ast,
    numeric_sql,
    parse_formula,
    parse_and_validate_formula,
)
from web_agent.context import (
    current_web_agent_domain_pack,
    web_agent_domain_provenance,
)
from domain_recipe_compiler import compile_calculated_field_metric
from asset_provenance import (
    DOMAIN_ENHANCEMENT_SOURCE_COLUMN,
    domain_enhancement_source_from_row,
    dump_domain_enhancement_source,
    ensure_domain_enhancement_source_column,
    resolve_domain_enhancement_source,
)
from stored_json import decode_nonnull_json_or_default
from sqlite_helpers import quote_identifier, stripped_text_sql, table_columns, table_exists
from workspace_database import add_database_column, engine_identity_column_sql
from workspace_schema import CALCULATED_FIELD_TABLE, TALENT_MAP_TABLE



class _CalculatedFieldQueryCache:
    def __init__(self, resources: ExitStack) -> None:
        self.resources = resources
        self.rows: dict[tuple[int, str, bool], list[dict[str, Any]]] = {}
        self.compilers: dict[tuple[int, str], Callable[[str, dict[str, Any] | None], str]] = {}


_QUERY_FIELD_CACHE: ContextVar[_CalculatedFieldQueryCache | None] = ContextVar(
    "calculated-field-query-cache", default=None,
)


class CalculatedFieldDisableError(ValueError):
    pass


@contextmanager
def calculated_field_query_cache() -> Iterator[None]:
    """Reuse calculated metadata and compiled dependencies in one read plan."""

    if _QUERY_FIELD_CACHE.get() is not None:
        yield
        return
    with ExitStack() as resources:
        token = _QUERY_FIELD_CACHE.set(_CalculatedFieldQueryCache(resources))
        try:
            yield
        finally:
            _QUERY_FIELD_CACHE.reset(token)
SIGNED_AMOUNT_FORMULA = "signed_amount"
TALENT_NICKNAME_LOOKUP_FORMULA = "talent_nickname_lookup"
EXPRESSION_FORMULA = "expression"
SIGNED_AMOUNT_DIRECTION_FIELD = "动账方向"
SIGNED_AMOUNT_SOURCE_FIELD = "动账金额"
TALENT_ID_FIELD = "达人ID"
TALENT_MAP_ID_FIELD = "达人ID"
TALENT_MAP_NICKNAME_FIELD = "达人昵称"
VALID_FORMULA_TYPES = {SIGNED_AMOUNT_FORMULA, TALENT_NICKNAME_LOOKUP_FORMULA, EXPRESSION_FORMULA}


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def ensure_calculated_field_table(connection: sqlite3.Connection) -> None:
    identity = engine_identity_column_sql(connection, CALCULATED_FIELD_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(CALCULATED_FIELD_TABLE)} (
            "id" {identity},
            "字段键" TEXT NOT NULL UNIQUE,
            "数据表键" TEXT NOT NULL,
            "字段名" TEXT NOT NULL,
            "显示名" TEXT NOT NULL,
            "公式类型" TEXT NOT NULL,
            "公式文本" TEXT NOT NULL DEFAULT '',
            "公式ASTJSON" TEXT NOT NULL DEFAULT '{{}}',
            "值类型" TEXT NOT NULL DEFAULT 'number',
            "依赖字段JSON" TEXT NOT NULL DEFAULT '{{}}',
            "格式JSON" TEXT NOT NULL DEFAULT '{{}}',
            "启用" INTEGER NOT NULL DEFAULT 1,
            "来源" TEXT NOT NULL DEFAULT 'manual',
            "Agent可管理" INTEGER NOT NULL DEFAULT 0,
            "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL,
            UNIQUE("数据表键", "字段名")
        )
        """
    )
    columns = set(table_columns(connection, CALCULATED_FIELD_TABLE))
    migrations = {
        "公式文本": "TEXT NOT NULL DEFAULT ''",
        "公式ASTJSON": "TEXT NOT NULL DEFAULT '{}'",
        "值类型": "TEXT NOT NULL DEFAULT 'number'",
    }
    for column, definition in migrations.items():
        if column not in columns:
            add_database_column(connection, CALCULATED_FIELD_TABLE, column, definition)
    ensure_domain_enhancement_source_column(connection, CALCULATED_FIELD_TABLE, columns=columns)


def normalize_calculated_field_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "fieldKey": row["字段键"],
        "tableKey": row["数据表键"],
        "name": row["字段名"],
        "label": row["显示名"],
        "formulaType": row["公式类型"],
        "formulaText": row["公式文本"],
        "formulaAst": decode_nonnull_json_or_default(row["公式ASTJSON"], {}),
        "valueType": row["值类型"] or "number",
        "dependencies": decode_nonnull_json_or_default(row["依赖字段JSON"], {}),
        "format": decode_nonnull_json_or_default(row["格式JSON"], {}),
        "enabled": bool(row["启用"]),
        "createdBy": row["来源"],
        "agentManaged": bool(row["Agent可管理"]),
        "domainEnhancementSource": domain_enhancement_source_from_row(row),
        "createdAt": row["创建时间"],
        "updatedAt": row["更新时间"],
    }


_ENABLED_CALCULATED_FIELDS_SQL = '"启用" = 1'
_CALCULATED_FIELDS_ORDER_SQL = 'ORDER BY "数据表键", "id"'


def _read_calculated_field_rows(
    connection: sqlite3.Connection,
    table_key: str,
    enabled_only: bool,
    field_key: str | None = None,
) -> list[sqlite3.Row]:
    if not table_exists(connection, CALCULATED_FIELD_TABLE):
        return []
    columns = set(table_columns(connection, CALCULATED_FIELD_TABLE))

    def selected_column(name: str, fallback_sql: str) -> str:
        return quote_identifier(name) if name in columns else f"{fallback_sql} AS {quote_identifier(name)}"

    clauses = []
    params: list[Any] = []
    if table_key:
        clauses.append('"数据表键" = ?')
        params.append(table_key)
    if enabled_only:
        clauses.append(_ENABLED_CALCULATED_FIELDS_SQL)
    select_sql = f"""
        SELECT "字段键", "数据表键", "字段名", "显示名", "公式类型",
               {selected_column("公式文本", "''")}, {selected_column("公式ASTJSON", "'{}'")},
               {selected_column("值类型", "'number'")}, "依赖字段JSON",
               "格式JSON", "启用", "来源", "Agent可管理",
               {selected_column(DOMAIN_ENHANCEMENT_SOURCE_COLUMN, "'{}'")},
               "创建时间", "更新时间"
        FROM {quote_identifier(CALCULATED_FIELD_TABLE)}
        """

    def read_rows(filters: list[str], values: list[Any]) -> list[sqlite3.Row]:
        where_sql = f"WHERE {' AND '.join(filters)}" if filters else ""
        return connection.execute(
            f"{select_sql} {where_sql} {_CALCULATED_FIELDS_ORDER_SQL}", values,
        ).fetchall()

    if field_key is None:
        return read_rows(clauses, params)
    rows = [
        row for row in read_rows(
            [*clauses, 'TRY_CAST("字段键" AS VARCHAR) = ?'], [*params, field_key],
        )
        if row["字段键"] == field_key
    ]
    if len(rows) > 1:
        # Old catalogs can contain tied IDs. Keep the first row from the ordinary catalog order.
        rows = [row for row in read_rows(clauses, params) if row["字段键"] == field_key]
    return rows


def list_calculated_fields(
    connection: sqlite3.Connection,
    table_key: str = "",
    enabled_only: bool = True,
) -> list[dict[str, Any]]:
    query_cache = _QUERY_FIELD_CACHE.get()
    cache_key = (id(connection), str(table_key or ""), bool(enabled_only))
    if query_cache is not None and cache_key in query_cache.rows:
        return query_cache.rows[cache_key]
    result = [
        normalize_calculated_field_row(row)
        for row in _read_calculated_field_rows(connection, table_key, enabled_only)
    ]
    if query_cache is not None:
        query_cache.rows[cache_key] = result
    return result


def read_calculated_field(
    connection: sqlite3.Connection, table_key: str, field_key: str,
) -> dict[str, Any] | None:
    """Read the first exact saved field, including disabled definitions."""
    rows = _read_calculated_field_rows(connection, table_key, False, field_key)
    return normalize_calculated_field_row(rows[0]) if rows else None


def enabled_calculated_field_names_by_table(connection: sqlite3.Connection) -> dict[str, list[str]]:
    """Read the active names without loading stored formula definitions again."""
    names: dict[str, list[str]] = {}
    if not table_exists(connection, CALCULATED_FIELD_TABLE):
        return names
    rows = connection.execute(
        f'SELECT "数据表键", "字段名" FROM {quote_identifier(CALCULATED_FIELD_TABLE)} '
        f'WHERE {_ENABLED_CALCULATED_FIELDS_SQL} {_CALCULATED_FIELDS_ORDER_SQL}'
    ).fetchall()
    for table_key, field_name in rows:
        names.setdefault(table_key, []).append(field_name)
    return names


def calculated_field_names(connection: sqlite3.Connection, table_key: str) -> list[str]:
    return [item["name"] for item in list_calculated_fields(connection, table_key, enabled_only=True)]


def analysis_field_names(connection: sqlite3.Connection, table_key: str, raw_columns: list[str] | None = None) -> list[str]:
    raw = list(raw_columns if raw_columns is not None else table_columns(connection, table_key))
    names = [column for column in raw if column != "id"]
    for field in calculated_field_names(connection, table_key):
        if field not in names:
            names.append(field)
    return names


def qualified_identifier(table_name: str, column_name: str) -> str:
    return f"{quote_identifier(table_name)}.{quote_identifier(column_name)}"


def signed_amount_expression(direction_field: str, amount_field: str) -> str:
    amount_sql = numeric_sql(quote_identifier(amount_field))
    return (
        "CASE "
        f"WHEN TRIM(COALESCE(CAST({quote_identifier(amount_field)} AS TEXT), '')) = '' THEN NULL "
        f"WHEN TRIM(CAST({quote_identifier(direction_field)} AS TEXT)) = '出账' THEN -ABS({amount_sql}) "
        f"WHEN TRIM(CAST({quote_identifier(direction_field)} AS TEXT)) = '入账' THEN ABS({amount_sql}) "
        f"ELSE {amount_sql} END"
    )


def has_talent_map_table(connection: sqlite3.Connection) -> bool:
    columns = set(table_columns(connection, TALENT_MAP_TABLE))
    return TALENT_MAP_ID_FIELD in columns and TALENT_MAP_NICKNAME_FIELD in columns


def talent_nickname_lookup_expression(
    connection: sqlite3.Connection,
    table_key: str,
    talent_id_field: str,
) -> str:
    columns = set(table_columns(connection, TALENT_MAP_TABLE))
    order_fields = [
        field
        for field in ("更新时间", "最近出现月份", "创建时间", TALENT_MAP_ID_FIELD)
        if field in columns
    ]
    order_sql = ", ".join(f"tm.{quote_identifier(field)} DESC" for field in order_fields)
    if order_sql:
        order_sql = f" ORDER BY {order_sql}"
    outer_id = stripped_text_sql(qualified_identifier(table_key, talent_id_field))
    mapped_id = stripped_text_sql(qualified_identifier("tm", TALENT_MAP_ID_FIELD))
    return (
        "COALESCE(("
        f"SELECT NULLIF(TRIM(CAST(tm.{quote_identifier(TALENT_MAP_NICKNAME_FIELD)} AS TEXT)), '') "
        f"FROM {quote_identifier(TALENT_MAP_TABLE)} AS tm "
        f"WHERE {mapped_id} = {outer_id} "
        f"AND NULLIF(TRIM(CAST(tm.{quote_identifier(TALENT_MAP_NICKNAME_FIELD)} AS TEXT)), '') IS NOT NULL"
        f"{order_sql} LIMIT 1"
        "), '')"
    )


def calculated_field_expression(connection: sqlite3.Connection, table_key: str, field: str) -> str:
    """Compile against one field snapshot inside an existing query transaction."""
    query_cache = _QUERY_FIELD_CACHE.get()
    if query_cache is None or not connection.in_transaction:
        with _calculated_field_compiler(connection, table_key) as compile_root:
            return compile_root(field, None)
    cache_key = (id(connection), table_key)
    compile_root = query_cache.compilers.get(cache_key)
    if compile_root is None:
        compile_root = query_cache.resources.enter_context(_calculated_field_compiler(connection, table_key))
        query_cache.compilers[cache_key] = compile_root
    return compile_root(field, None)


@contextmanager
def _calculated_field_compiler(
    connection: sqlite3.Connection,
    table_key: str,
    raw_columns: set[str] | None = None,
    *,
    replaced_field_key: str = "",
) -> Iterator[Callable[[str, dict[str, Any] | None], str]]:
    field_map = {
        item["name"]: item
        for item in list_calculated_fields(connection, table_key, enabled_only=True)
        if not replaced_field_key or item["fieldKey"] != replaced_field_key
    }
    visiting: set[str] = set()

    @cache
    def columns() -> set[str]:
        return raw_columns if raw_columns is not None else set(table_columns(connection, table_key))

    @cache
    def compile_field(name: str) -> str:
        if name in visiting:
            raise ValueError(f"附加字段存在循环依赖：{table_key}.{name}")
        item = field_map.get(name)
        if not item:
            raise ValueError(f"附加字段不存在：{table_key}.{name}")
        return compile_definition(name, item)

    def compile_definition(name: str, item: dict[str, Any]) -> str:
        visiting.add(name)
        formula_type = str(item.get("formulaType") or "")
        dependencies = item.get("dependencies") if isinstance(item.get("dependencies"), dict) else {}
        try:
            if formula_type == SIGNED_AMOUNT_FORMULA:
                direction = str(dependencies.get("directionField") or SIGNED_AMOUNT_DIRECTION_FIELD)
                amount = str(dependencies.get("amountField") or SIGNED_AMOUNT_SOURCE_FIELD)
                if direction not in columns() or amount not in columns():
                    raise ValueError(f"附加字段依赖缺失：{table_key}.{name}")
                return signed_amount_expression(direction, amount)
            if formula_type == TALENT_NICKNAME_LOOKUP_FORMULA:
                talent_id = str(dependencies.get("talentIdField") or TALENT_ID_FIELD)
                if talent_id not in columns():
                    raise ValueError(f"附加字段依赖缺失：{table_key}.{name} -> {talent_id}")
                if not has_talent_map_table(connection):
                    raise ValueError(f"附加字段依赖缺失：{TALENT_MAP_TABLE}.{TALENT_MAP_ID_FIELD}/{TALENT_MAP_NICKNAME_FIELD}")
                return talent_nickname_lookup_expression(connection, table_key, talent_id)
            if formula_type != EXPRESSION_FORMULA:
                raise ValueError(f"不支持的附加字段公式：{formula_type}")
            raw_fields = columns() - {"id"}
            try:
                ast = parse_and_validate_formula(str(item.get("formulaText") or "").strip(), mode="row",
                                                 available_fields=raw_fields | field_map.keys())
            except FormulaError as error:
                raise ValueError(f"附加字段公式无效：{table_key}.{name} -> {error}") from error

            def resolve_field(ref: str) -> str:
                if ref == name:
                    raise ValueError(f"附加字段存在循环依赖：{table_key}.{name}")
                if ref in raw_fields:
                    return quote_identifier(ref)
                return f"({compile_field(ref)})"

            return ast_to_sql(ast, mode="row", resolve_field=resolve_field)
        finally:
            visiting.remove(name)

    def compile_root(name: str, validation_root: dict[str, Any] | None) -> str:
        if validation_root is None:
            return compile_field(name)
        return compile_definition(name, validation_root)

    try:
        yield compile_root
    finally:
        compile_field.cache_clear()


def field_expression(connection: sqlite3.Connection, table_key: str, field: str) -> str:
    if field in calculated_field_names(connection, table_key):
        return f"({calculated_field_expression(connection, table_key, field)})"
    return quote_identifier(field)


def numeric_field_expression(connection: sqlite3.Connection, table_key: str, field: str) -> str:
    for item in list_calculated_fields(connection, table_key, enabled_only=True):
        if item["name"] == field:
            # A number formula may pass through a VARCHAR from an imported file.
            expression = f"({calculated_field_expression(connection, table_key, field)})"
            return numeric_sql(expression) if item["valueType"] == "number" else expression
    return numeric_sql(quote_identifier(field))




def normalize_calculated_field_key(table_key: str, name: str, formula_text: str = "") -> str:
    seed = f"{table_key}|{name}|{formula_text}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
    return f"{table_key}_calc_{digest}"


def _active_expression_dependents(
    connection: sqlite3.Connection, table_key: str, field_key: str, field_name: str,
) -> list[str]:
    dependents = []
    for peer in list_calculated_fields(connection, table_key, enabled_only=True):
        if peer["fieldKey"] == field_key or peer["formulaType"] != EXPRESSION_FORMULA:
            continue
        try:
            dependencies = ast_dependencies(parse_formula(str(peer["formulaText"] or "")))
        except FormulaError:
            continue
        if field_name in dependencies:
            dependents.append(str(peer["name"]))
    return dependents


def upsert_expression_calculated_field(
    connection: sqlite3.Connection,
    table_key: str,
    *,
    name: str,
    formula_text: str,
    label: str = "",
    value_type: str = "number",
    fmt: dict[str, Any] | None = None,
    field_key: str = "",
    source: str = "manual",
    agent_managed: bool = False,
    enabled: bool = True,
    domain_enhancement_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ensure_calculated_field_table(connection)
    field_name = str(name or "").strip()
    if not field_name:
        raise ValueError("附加字段名称不能为空")
    if len(field_name) > 80:
        raise ValueError("附加字段名称过长")
    expression_text = str(formula_text or "").strip()
    if not expression_text:
        raise ValueError("附加字段公式不能为空")
    columns = table_columns(connection, table_key)
    if not columns:
        raise ValueError(f"数据表不存在：{table_key}")
    if field_name in columns:
        raise ValueError(f"附加字段名称不能与原始字段重名：{field_name}")

    existing_fields = list_calculated_fields(connection, table_key, enabled_only=False)
    existing_by_name = {item["name"]: item for item in existing_fields}
    if field_name in existing_by_name and existing_by_name[field_name]["fieldKey"] != field_key:
        raise ValueError(f"附加字段名称已存在：{field_name}")

    raw_fields = {column for column in columns if column != "id"}
    calc_fields = {
        item["name"]
        for item in existing_fields
        if item["name"] != field_name
        and item.get("enabled", True)
        and (enabled or not field_key or item["fieldKey"] != field_key)
    }
    ast = parse_and_validate_formula(expression_text, mode="row", available_fields=raw_fields | calc_fields)
    dependencies = {"fields": ast_dependencies(ast)}
    timestamp = datetime.now().isoformat(timespec="seconds")
    field_key = field_key or normalize_calculated_field_key(table_key, field_name, expression_text)
    existing = connection.execute(
        f'SELECT "创建时间", {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}, "数据表键", "字段名", "启用" '
        f'FROM {quote_identifier(CALCULATED_FIELD_TABLE)} WHERE "字段键" = ?',
        (field_key,),
    ).fetchone()
    if not enabled:
        if existing and existing["数据表键"] != table_key:
            raise CalculatedFieldDisableError(f"附加字段键属于其他数据表：{field_key}")
        if existing and existing["启用"] == 1:
            dependents = _active_expression_dependents(connection, table_key, field_key, existing["字段名"])
            if dependents:
                raise CalculatedFieldDisableError(f"附加字段正在被其他附加字段使用，不能停用：{'、'.join(dependents)}")
        with _calculated_field_compiler(
            connection, table_key, set(columns), replaced_field_key=field_key,
        ) as compile_root:
            compile_root(field_name, {"formulaType": EXPRESSION_FORMULA, "formulaText": expression_text})
    created_at = existing["创建时间"] if existing else timestamp
    provenance = resolve_domain_enhancement_source(
        domain_enhancement_source,
        existing[DOMAIN_ENHANCEMENT_SOURCE_COLUMN] if existing else None,
        actor=source,
        timestamp=timestamp,
    )
    normalized_value_type = str(value_type or "number").strip().lower()
    if normalized_value_type not in {"number", "text", "date", "boolean"}:
        normalized_value_type = "number"
    normalized_format = fmt if isinstance(fmt, dict) else {}
    display_name = str(label or field_name).strip() or field_name
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(CALCULATED_FIELD_TABLE)}
            ("字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本",
             "公式ASTJSON", "值类型", "依赖字段JSON", "格式JSON", "启用",
             "来源", "Agent可管理", "领域增强来源JSON", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT("字段键") DO UPDATE SET
            "数据表键" = excluded."数据表键",
            "字段名" = excluded."字段名",
            "显示名" = excluded."显示名",
            "公式类型" = excluded."公式类型",
            "公式文本" = excluded."公式文本",
            "公式ASTJSON" = excluded."公式ASTJSON",
            "值类型" = excluded."值类型",
            "依赖字段JSON" = excluded."依赖字段JSON",
            "格式JSON" = excluded."格式JSON",
            "启用" = excluded."启用",
            "来源" = excluded."来源",
            "Agent可管理" = excluded."Agent可管理",
            "领域增强来源JSON" = excluded."领域增强来源JSON",
            "更新时间" = excluded."更新时间"
        """,
        (
            field_key,
            table_key,
            field_name,
            display_name,
            EXPRESSION_FORMULA,
            expression_text,
            dump_ast(ast),
            normalized_value_type,
            dump_json(dependencies),
            dump_json(normalized_format),
            1 if enabled else 0,
            source,
            1 if agent_managed else 0,
            dump_domain_enhancement_source(provenance),
            created_at,
            timestamp,
        ),
    )
    if enabled:
        calculated_field_expression(connection, table_key, field_name)
    return {
        "fieldKey": field_key,
        "tableKey": table_key,
        "name": field_name,
        "label": display_name,
        "formulaType": EXPRESSION_FORMULA,
        "formulaText": expression_text,
        "formulaAst": ast,
        "valueType": normalized_value_type,
        "dependencies": dependencies,
        "format": normalized_format,
        "enabled": bool(enabled),
        "createdBy": source,
        "agentManaged": bool(agent_managed),
        "domainEnhancementSource": provenance,
        "createdAt": created_at,
        "updatedAt": timestamp,
    }


def recommend_table_calculated_fields(connection: sqlite3.Connection, table_key: str) -> list[dict[str, Any]]:
    columns = table_columns(connection, table_key)
    existing_names = set(columns) | set(calculated_field_names(connection, table_key))
    recommendations: list[dict[str, Any]] = []
    active_pack = current_web_agent_domain_pack()
    packs = [(active_pack, False)] if active_pack else []
    for pack, default_profile in packs:
        metric_resource = pack.get("metrics") if isinstance(pack.get("metrics"), dict) else {}
        entity_resource = pack.get("entities") if isinstance(pack.get("entities"), dict) else {}
        metric_recipes = [
            item
            for item in metric_resource.get("metrics", [])
            if isinstance(item, dict) and item.get("recipeKind") == "signed-amount"
        ]
        for recipe in metric_recipes:
            compile_columns = columns
            if default_profile:
                entity_key = str(recipe.get("entityKey") or "")
                entity = next(
                    (
                        item
                        for item in entity_resource.get("entities", [])
                        if isinstance(item, dict) and item.get("entityKey") == entity_key
                    ),
                    {},
                )
                roles = {
                    str(item.get("roleKey") or ""): str(item.get("name") or "")
                    for item in entity.get("roles", [])
                    if isinstance(item, dict)
                }
                canonical_fields = {
                    roles.get(str(role_key or ""), "")
                    for role_key in recipe.get("inputs", {}).values()
                }
                compile_columns = [column for column in columns if column in canonical_fields]
            compiled = compile_calculated_field_metric(
                compile_columns,
                "",
                recipe,
                entity_resource,
                require_intent=False,
            )
            name = str(compiled.get("name") or "").strip()
            formula_text = str(compiled.get("formulaText") or "").strip()
            required_fields = [str(field) for field in compiled.get("dependencies", []) if str(field)]
            if not name or name in existing_names or not formula_text or not required_fields:
                continue
            recipe_key = str(recipe.get("metricKey") or name).strip()
            recommendation = {
                "kind": "calculated-field",
                "fieldKey": normalize_calculated_field_key(table_key, recipe_key, formula_text),
                "tableKey": table_key,
                "name": name,
                "label": str(compiled.get("label") or name).strip() or name,
                "formulaText": formula_text,
                "valueType": str(compiled.get("valueType") or "number"),
                "dependencies": required_fields,
                "format": dict(compiled.get("format") or {}),
                "reason": str(compiled.get("reason") or "检测到所需字段，可在用户确认后创建附加字段。"),
            }
            provenance = web_agent_domain_provenance(
                "metrics",
                recipe_key,
                str(recipe.get("capability") or ""),
            )
            if provenance:
                recommendation["domainEnhancementSource"] = provenance
            recommendations.append(recommendation)
    return recommendations


def validate_calculated_fields(
    connection: sqlite3.Connection,
    active_table_keys: set[str] | None = None,
    *,
    physical_columns_for: Callable[[str], list[str]] | None = None,
) -> tuple[list[str], list[str]]:
    """Validate formulas, optionally sharing physical columns in the current transaction."""
    errors: list[str] = []
    warnings: list[str] = []
    ensure_calculated_field_table(connection)
    rows = list_calculated_fields(connection, enabled_only=False)
    get_columns = cache(lambda key: set(
        physical_columns_for(key) if physical_columns_for is not None else table_columns(connection, key)
    ))
    get_peer_fields = cache(lambda key: {peer["name"] for peer in rows
                                        if peer.get("tableKey") == key and peer.get("enabled", True)})
    with ExitStack() as compilers:
        @cache
        def get_compiler(key: str) -> Callable[[str, dict[str, Any] | None], str]:
            return compilers.enter_context(_calculated_field_compiler(connection, key, get_columns(key)))

        for item in rows:
            table_key = str(item.get("tableKey") or "")
            field = str(item.get("name") or "")
            formula_type = str(item.get("formulaType") or "")
            if active_table_keys is not None and table_key not in active_table_keys:
                warnings.append(f"附加字段引用未导航的数据表：{table_key}.{field}")
                continue
            columns = get_columns(table_key)
            if not columns:
                errors.append(f"附加字段引用不存在数据表：{table_key}.{field}")
                continue
            if formula_type not in VALID_FORMULA_TYPES:
                errors.append(f"附加字段公式类型无效：{table_key}.{field} -> {formula_type}")
                continue
            dependencies = item.get("dependencies") if isinstance(item.get("dependencies"), dict) else {}
            if formula_type == SIGNED_AMOUNT_FORMULA:
                direction_field = str(dependencies.get("directionField") or SIGNED_AMOUNT_DIRECTION_FIELD)
                amount_field = str(dependencies.get("amountField") or SIGNED_AMOUNT_SOURCE_FIELD)
                if direction_field not in columns:
                    errors.append(f"附加字段依赖字段不存在：{table_key}.{field} -> {direction_field}")
                if amount_field not in columns:
                    errors.append(f"附加字段依赖字段不存在：{table_key}.{field} -> {amount_field}")
            elif formula_type == TALENT_NICKNAME_LOOKUP_FORMULA:
                talent_id_field = str(dependencies.get("talentIdField") or TALENT_ID_FIELD)
                if talent_id_field not in columns:
                    errors.append(f"附加字段依赖字段不存在：{table_key}.{field} -> {talent_id_field}")
                if not has_talent_map_table(connection):
                    errors.append(f"附加字段依赖映射表不存在或字段不完整：{TALENT_MAP_TABLE}")
            elif formula_type == EXPRESSION_FORMULA:
                raw_fields = columns - {"id"}
                peer_fields = get_peer_fields(table_key) - {field}
                try:
                    parse_and_validate_formula(str(item.get("formulaText") or ""), mode="row", available_fields=raw_fields | peer_fields)
                    validation_root = item if item["enabled"] is False else None
                    get_compiler(table_key)(field, validation_root)
                except Exception as error:
                    errors.append(f"附加字段公式无效：{table_key}.{field} -> {error}")
            if field in columns:
                warnings.append(f"附加字段与物理字段同名，建议迁移为公式计算：{table_key}.{field}")
    return errors, warnings

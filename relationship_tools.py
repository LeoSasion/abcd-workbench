import calendar
import json
import math
import re
import sqlite3
from collections.abc import Callable, Iterator, Set
from dataclasses import dataclass
from typing import Any

from formula_engine import numeric_sql
from deterministic_json import compact_sorted_json
from stored_json import decode_json_array_or_empty, decode_json_object_or_empty, decode_json_or_default
from sqlite_helpers import quote_identifier, stripped_text_sql, row_to_dict, table_columns, table_count, table_exists
from workspace_database import (
    WorkspaceDatabaseConnection,
    WorkspaceRow,
    add_database_column,
    database_table_info,
    duckdb_identifier_key,
    engine_identity_column_sql,
    list_database_indexes,
)
from asset_provenance import (
    DOMAIN_ENHANCEMENT_SOURCE_COLUMN,
    domain_enhancement_source_from_row,
    dump_domain_enhancement_source,
    ensure_domain_enhancement_source_column,
)
from workspace_schema import NAV_TABLE, RELATION_TABLE, SEMANTIC_FIELD_TABLE, TABLE_FIELD_TABLE, TALENT_MAP_TABLE


RELATIONSHIP_REFERENCE_SOURCES = {
    TALENT_MAP_TABLE: {
        "keyFields": ("达人ID",),
        "talentSyncTargets": ("达人昵称", "视频账号"),
    },
}
RELATIONSHIP_REFERENCE_TABLES = frozenset(RELATIONSHIP_REFERENCE_SOURCES)
VALID_RELATION_JOIN_TYPES = {"left", "inner", "lookup"}
VALID_RELATION_VALIDATION_STATUSES = ("draft", "validated")
_NUMERIC_AGGREGATE_SQL_FUNCTIONS = {"sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX"}
VALID_RELATION_AGGREGATIONS = {"count", "count-distinct", "match-rate", *_NUMERIC_AGGREGATE_SQL_FUNCTIONS}
VALID_PRE_AGGREGATIONS = {"none", "count", *_NUMERIC_AGGREGATE_SQL_FUNCTIONS}
NUMERIC_RELATIONSHIP_FIELD_TYPES = {"number", "numeric", "currency", "percent"}
NON_NUMERIC_RELATIONSHIP_ROLES = {
    "time": "日期字段", "dimension": "分类字段", "identifier": "编号字段", "status": "状态字段", "text": "文本字段",
}
FILTER_OPERATOR_ALIASES = {
    "=": "equals",
    "equals": "equals",
    "!=": "notEquals",
    "notEquals": "notEquals",
    "not-equals": "notEquals",
    "contains": "contains",
    "in": "in",
    "between": "between",
    "gt": "gt",
    "gte": "gte",
    "lt": "lt",
    "lte": "lte",
    "empty": "empty",
    "notEmpty": "notEmpty",
    "not-empty": "notEmpty",
}
SIDE_ALIASES = {
    "left": "left",
    "l": "left",
    "左": "left",
    "左表": "left",
    "right": "right",
    "r": "right",
    "右": "right",
    "右表": "right",
}


def is_finite_relationship_metric(value: Any) -> bool:
    return type(value) is int or (isinstance(value, float) and math.isfinite(value))


def relationship_table_keys(
    connection: sqlite3.Connection,
    navigation_table_keys: set[str] | None = None,
) -> set[str]:
    """Return the physical tables that are allowed to participate in relationships."""
    if navigation_table_keys is None:
        navigation_table_keys = set()
        if table_exists(connection, NAV_TABLE):
            rows = connection.execute(
                f"""
                SELECT "数据表键"
                FROM {quote_identifier(NAV_TABLE)}
                WHERE "模块类型" = 'table'
                  AND COALESCE("数据表键", '') <> ''
                """
            ).fetchall()
            navigation_table_keys = {
                str(row[0]).strip()
                for row in rows
                if str(row[0] or "").strip() and table_exists(connection, str(row[0]).strip())
            }
    return set(navigation_table_keys) | {
        table_key
        for table_key in RELATIONSHIP_REFERENCE_TABLES
        if table_exists(connection, table_key)
    }


def relationship_reference_mapping_error(
    left_table_key: str,
    right_table_key: str,
    mappings: list[dict[str, Any]],
) -> str:
    for table_key, side in ((left_table_key, "leftField"), (right_table_key, "rightField")):
        definition = RELATIONSHIP_REFERENCE_SOURCES.get(table_key)
        if not definition:
            continue
        expected = [str(field) for field in definition["keyFields"]]
        actual = [
            str(mapping.get(side) or "").strip()
            for mapping in mappings
            if isinstance(mapping, dict)
        ]
        if len(actual) != len(mappings) or actual != expected:
            return f"{table_key} 只能使用 {' + '.join(expected)} 作为唯一关联键"
    return ""


def table_has_unique_key(
    connection: sqlite3.Connection,
    table_key: str,
    key_fields: tuple[str, ...],
) -> bool:
    primary_key = tuple(
        column.name
        for column in database_table_info(connection, table_key)
        if column.primary_key
    )
    if primary_key == key_fields:
        return True
    return any(
        index.unique and not index.partial and index.columns == key_fields
        for index in list_database_indexes(connection, table_key)
    )


def relationship_reference_contract_error(
    connection: sqlite3.Connection,
    left_table_key: str,
    right_table_key: str,
    mappings: list[dict[str, Any]],
) -> str:
    mapping_error = relationship_reference_mapping_error(left_table_key, right_table_key, mappings)
    if mapping_error:
        return mapping_error
    for table_key in (left_table_key, right_table_key):
        definition = RELATIONSHIP_REFERENCE_SOURCES.get(table_key)
        if not definition or not table_exists(connection, table_key):
            continue
        key_fields = tuple(str(field) for field in definition["keyFields"])
        if not table_has_unique_key(connection, table_key, key_fields):
            return f"{table_key} 的 {' + '.join(key_fields)} 缺少唯一约束"
    return ""


def normalize_talent_sync_config(
    value: Any,
    source_columns: set[str],
    *,
    join_fields: set[str] | None = None,
    allowed_target_fields: set[str] | None = None,
) -> dict[str, Any] | None:
    if value in (None, {}):
        return None
    if not isinstance(value, dict):
        raise ValueError("达人同步字段绑定格式错误")
    raw_bindings = value.get("fieldBindings", [])
    if not isinstance(raw_bindings, list):
        raise ValueError("达人同步字段绑定必须是数组")
    allowed_targets = allowed_target_fields or {"达人昵称", "视频账号"}
    forbidden_sources = join_fields or set()
    bindings: list[dict[str, str]] = []
    seen_targets: set[str] = set()
    for item in raw_bindings:
        if not isinstance(item, dict):
            raise ValueError("达人同步字段绑定格式错误")
        target_field = str(item.get("targetField") or "").strip()
        source_field = str(item.get("sourceField") or "").strip()
        if target_field not in allowed_targets:
            raise ValueError(f"不支持的达人同步目标字段：{target_field or '未填写'}")
        if not source_field or source_field not in source_columns:
            raise ValueError(f"达人同步来源字段不存在：{source_field or '未填写'}")
        if source_field in forbidden_sources:
            raise ValueError(f"达人同步来源字段不能复用关联键：{source_field}")
        if target_field in seen_targets:
            raise ValueError(f"达人同步目标字段重复：{target_field}")
        seen_targets.add(target_field)
        bindings.append({"targetField": target_field, "sourceField": source_field})
    time_field = str(value.get("timeField") or "").strip()
    if time_field and time_field not in source_columns:
        raise ValueError(f"达人同步时间字段不存在：{time_field}")
    if not bindings and not time_field:
        return None
    return {"fieldBindings": bindings, "timeField": time_field}


def normalize_relationship_talent_sync(
    left_table_key: str,
    right_table_key: str,
    mappings: list[dict[str, Any]],
    talent_sync: Any,
    left_columns: Set[str],
    right_columns: Set[str],
) -> dict[str, Any] | None:
    if talent_sync in (None, {}):
        return None
    if right_table_key in RELATIONSHIP_REFERENCE_SOURCES:
        definition = RELATIONSHIP_REFERENCE_SOURCES[right_table_key]
        source_columns = left_columns
        join_fields = {str(item.get("leftField") or "").strip() for item in mappings if isinstance(item, dict)}
    elif left_table_key in RELATIONSHIP_REFERENCE_SOURCES:
        definition = RELATIONSHIP_REFERENCE_SOURCES[left_table_key]
        source_columns = right_columns
        join_fields = {str(item.get("rightField") or "").strip() for item in mappings if isinstance(item, dict)}
    else:
        raise ValueError("达人同步字段绑定只能用于达人映射关系")
    allowed_targets = {str(field) for field in definition.get("talentSyncTargets", ())}
    if not allowed_targets:
        raise ValueError("当前关系引用源不支持达人同步字段绑定")
    return normalize_talent_sync_config(
        talent_sync,
        source_columns,
        join_fields=join_fields,
        allowed_target_fields=allowed_targets,
    )


_RELATIONSHIP_SCOPE_UNSET = object()


def relationship_scope_contract_error(
    mappings: list[dict[str, Any]],
    relation_filters: Any,
    pre_aggregation: Any,
    validation: Any,
    left_columns: set[str],
    right_columns: set[str],
) -> str:
    if relation_filters is not _RELATIONSHIP_SCOPE_UNSET:
        if not isinstance(relation_filters, list):
            return "关系限定条件必须是数组"
        for item in relation_filters:
            if not isinstance(item, dict):
                return "关系限定条件格式错误"
            if "enabled" in item and not isinstance(item.get("enabled"), bool):
                return "关系限定条件 enabled 必须是布尔值"
            if not isinstance(item.get("side"), str) or str(item.get("side") or "").strip() != "right":
                return "关系级限定条件当前只支持右表"
            field = item.get("field")
            if not isinstance(field, str) or not field.strip():
                return "关系限定条件字段不能为空"
            if field.strip() not in right_columns:
                return f"筛选字段不存在：右表.{field.strip()}"
            operator = item.get("operator")
            if not isinstance(operator, str) or not operator.strip():
                return "关系限定条件操作符不能为空"
            try:
                normalize_filter_operator(operator)
            except ValueError as error:
                return str(error)
            if not isinstance(item.get("value"), str):
                return "关系限定条件值必须是字符串"

    if pre_aggregation is not _RELATIONSHIP_SCOPE_UNSET and pre_aggregation is not None:
        if not isinstance(pre_aggregation, dict):
            return "关系预聚合配置必须是对象"
        if "enabled" in pre_aggregation and not isinstance(pre_aggregation.get("enabled"), bool):
            return "关系预聚合 enabled 必须是布尔值"
        if pre_aggregation.get("enabled", True) is not False:
            if pre_aggregation.get("side") != "right":
                return "关系预聚合当前只支持右表"
            expected_groups = list(dict.fromkeys(str(item["rightField"]) for item in mappings))
            group_fields = pre_aggregation.get("groupFields")
            if (
                not isinstance(group_fields, list)
                or any(not isinstance(field, str) or not field.strip() for field in group_fields)
                or group_fields != expected_groups
            ):
                return "关系预聚合分组字段必须与右表关联键一致"
            raw_measures = pre_aggregation.get("measures")
            if not isinstance(raw_measures, list) or not raw_measures:
                return "右表预聚合至少需要一个字段"
            for item in raw_measures:
                if not isinstance(item, dict):
                    return "预聚合字段格式错误"
                for key, label in (
                    ("field", "预聚合字段"),
                    ("aggregation", "预聚合方式"),
                    ("outputField", "预聚合输出字段"),
                ):
                    if not isinstance(item.get(key), str) or not str(item.get(key) or "").strip():
                        return f"{label}不能为空"
            fill_value = pre_aggregation.get("fillUnmatchedWith")
            if isinstance(fill_value, bool) or not isinstance(fill_value, (int, float)) or fill_value != 0:
                return "关系预聚合未匹配值当前只支持 0"
            try:
                normalize_pre_aggregation(pre_aggregation, mappings, list(right_columns))
            except ValueError as error:
                return str(error)

    if validation is not _RELATIONSHIP_SCOPE_UNSET and validation is not None:
        if not isinstance(validation, dict):
            return "关系验证状态格式错误"
        status = validation.get("status")
        if status not in VALID_RELATION_VALIDATION_STATUSES:
            return "关系验证状态格式错误"
        if "validatedAt" in validation and not isinstance(validation.get("validatedAt"), str):
            return "关系验证时间格式错误"
        if "metrics" in validation and not isinstance(validation.get("metrics"), dict):
            return "关系验证指标格式错误"
        if status == "validated":
            if not str(validation.get("validatedAt") or "").strip() or not isinstance(validation.get("metrics"), dict):
                return "已验证关系必须包含验证时间和预览指标"
            metrics = validation["metrics"]
            inflation_rate = metrics.get("rowInflationRate")
            if not is_finite_relationship_metric(inflation_rate):
                return "关系验证指标 rowInflationRate 必须是有限数值"
            reconciliation = metrics.get("refundReconciliation")
            if not isinstance(reconciliation, list):
                return "关系验证指标 refundReconciliation 必须是数组"
            for item in reconciliation:
                if not isinstance(item, dict):
                    return "关系验证对账项格式错误"
                if not isinstance(item.get("field"), str) or not str(item.get("field") or "").strip():
                    return "关系验证对账字段不能为空"
                for key in ("preAggregationDifference", "joinedDifference"):
                    value = item.get(key)
                    if not is_finite_relationship_metric(value):
                        return f"关系验证对账指标 {key} 必须是有限数值"
                groups = item.get("duplicateAttributionGroups", 0)
                if type(groups) is not int or groups < 0:
                    return "关系验证对账指标 duplicateAttributionGroups 必须是非负整数"
                total = item.get("duplicateAttributionTotal", 0)
                if not is_finite_relationship_metric(total) or total < 0:
                    return "关系验证对账指标 duplicateAttributionTotal 必须是非负有限数值"
    return ""


def relationship_endpoints_error(
    connection: sqlite3.Connection,
    left_table_key: str,
    right_table_key: str,
    allowed_table_keys: Set[str] | None = None,
) -> str:
    if not left_table_key or not right_table_key:
        return "请选择关系两端的数据源"
    if left_table_key == right_table_key:
        return "关系两端不能是同一张数据源"
    if allowed_table_keys is None:
        allowed_table_keys = relationship_table_keys(connection)
    if left_table_key not in allowed_table_keys:
        return f"左侧数据源不存在或不是可关联来源：{left_table_key}"
    if right_table_key not in allowed_table_keys:
        return f"右侧数据源不存在或不是可关联来源：{right_table_key}"
    return ""


def relationship_contract_error(
    connection: sqlite3.Connection,
    left_table_key: str,
    right_table_key: str,
    mappings: Any,
    *,
    join_type: str | None = None,
    talent_sync: Any = None,
    relation_filters: Any = _RELATIONSHIP_SCOPE_UNSET,
    pre_aggregation: Any = _RELATIONSHIP_SCOPE_UNSET,
    validation: Any = _RELATIONSHIP_SCOPE_UNSET,
    allowed_table_keys: Set[str] | None = None,
    columns_for: Callable[[str], Set[str]] | None = None,
    pre_aggregation_errors: dict[tuple[str, tuple[str, ...]], str] | None = None,
) -> str:
    endpoints_error = relationship_endpoints_error(connection, left_table_key, right_table_key, allowed_table_keys)
    if endpoints_error:
        return endpoints_error
    if join_type is not None and join_type not in VALID_RELATION_JOIN_TYPES:
        return f"不支持的关系类型：{join_type}"
    if not isinstance(mappings, list) or not mappings:
        return "至少需要一组关联字段"
    if columns_for is None:
        left_columns = set(table_columns(connection, left_table_key))
        right_columns = set(table_columns(connection, right_table_key))
    else:
        left_columns = columns_for(left_table_key)
        right_columns = columns_for(right_table_key)
    normalized_mappings: list[dict[str, Any]] = []
    for item in mappings:
        if not isinstance(item, dict):
            return "字段映射格式错误"
        left_field = str(item.get("leftField") or "").strip()
        right_field = str(item.get("rightField") or "").strip()
        if left_field not in left_columns:
            return f"左侧关联字段不存在：{left_field}"
        if right_field not in right_columns:
            return f"右侧关联字段不存在：{right_field}"
        normalized_mappings.append({"leftField": left_field, "rightField": right_field})
    reference_error = relationship_reference_contract_error(
        connection,
        left_table_key,
        right_table_key,
        normalized_mappings,
    )
    if reference_error:
        return reference_error
    scope_error = relationship_scope_contract_error(
        normalized_mappings,
        relation_filters,
        pre_aggregation,
        validation,
        left_columns,
        right_columns,
    )
    if scope_error:
        return scope_error
    if (
        pre_aggregation is not _RELATIONSHIP_SCOPE_UNSET
        and isinstance(pre_aggregation, dict)
        and pre_aggregation.get("enabled", True) is not False
    ):
        try:
            normalized_pre_aggregation = normalize_pre_aggregation(
                pre_aggregation,
                normalized_mappings,
                list(right_columns),
            )
        except ValueError as error:
            return str(error)
        field_type_error = pre_aggregation_field_type_error(
            connection,
            right_table_key,
            normalized_pre_aggregation,
            field_errors=pre_aggregation_errors,
        )
        if field_type_error:
            return field_type_error
    try:
        normalize_relationship_talent_sync(
            left_table_key,
            right_table_key,
            normalized_mappings,
            talent_sync,
            left_columns,
            right_columns,
        )
    except ValueError as error:
        return str(error)
    return ""


def ensure_relationship_table(connection: sqlite3.Connection) -> None:
    identity = engine_identity_column_sql(connection, RELATION_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(RELATION_TABLE)} (
            "id" {identity},
            "关系键" TEXT NOT NULL UNIQUE,
            "关系名称" TEXT NOT NULL,
            "左数据表键" TEXT NOT NULL,
            "右数据表键" TEXT NOT NULL,
            "字段映射JSON" TEXT NOT NULL,
            "关系作用域JSON" TEXT NOT NULL DEFAULT '{{}}',
            "连接类型" TEXT NOT NULL DEFAULT 'left',
            "启用" INTEGER NOT NULL DEFAULT 1,
            "排序" INTEGER NOT NULL DEFAULT 0,
            "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    columns = table_columns(connection, RELATION_TABLE)
    if "关系作用域JSON" not in columns:
        add_database_column(
            connection,
            RELATION_TABLE,
            "关系作用域JSON",
            "TEXT NOT NULL DEFAULT '{}'",
        )
    ensure_domain_enhancement_source_column(connection, RELATION_TABLE, columns=columns)


_RELATIONSHIP_MUTATION_COLUMNS = (
    '"关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型", "启用"'
)


def read_relationship_mutation_row(
    connection: sqlite3.Connection, relation_key: str, *, with_save_metadata: bool = False,
) -> sqlite3.Row | None:
    columns = _RELATIONSHIP_MUTATION_COLUMNS
    if with_save_metadata:
        columns += f', "排序", {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}, "创建时间"'
    return connection.execute(
        f'SELECT {columns} FROM {quote_identifier(RELATION_TABLE)} WHERE "关系键" = ?',
        (relation_key,),
    ).fetchone()


def project_relationship_mutation_row(
    row: sqlite3.Row, *, preserve_mapping_shape: bool = False,
) -> dict[str, Any]:
    try:
        mappings = json.loads(row["字段映射JSON"] or "[]")
    except json.JSONDecodeError:
        mappings = []
    if not preserve_mapping_shape and not isinstance(mappings, list):
        mappings = []
    try:
        scope = json.loads(row["关系作用域JSON"] or "{}")
    except json.JSONDecodeError:
        scope = {}
    return {
        "relationKey": row["关系键"],
        "name": row["关系名称"],
        "leftTableKey": row["左数据表键"],
        "rightTableKey": row["右数据表键"],
        "fieldMappings": mappings,
        "relationFilters": scope.get("relationFilters", []),
        "preAggregation": scope.get("preAggregation"),
        "validation": scope.get("validation"),
        "talentSync": scope.get("talentSync"),
        "joinType": row["连接类型"],
        "enabled": bool(row["启用"]),
    }


def relationship_key_exists(connection: sqlite3.Connection, relation_key: str) -> bool:
    row = connection.execute(
        f'SELECT 1 FROM {quote_identifier(RELATION_TABLE)} WHERE "关系键" = ?', (relation_key,),
    ).fetchone()
    return row is not None


def persist_relationship(
    connection: sqlite3.Connection,
    relation: dict[str, Any],
    *,
    sort: int,
    created_at: str,
    timestamp: str,
    provenance: dict[str, Any] | None = None,
) -> None:
    """Insert a relationship with database defaults, or upsert with explicit provenance."""
    scope = {
        "relationFilters": relation["relationFilters"],
        "preAggregation": relation["preAggregation"],
        "validation": relation["validation"],
    }
    if "talentSync" in relation:
        scope["talentSync"] = relation["talentSync"]
    columns = f'{_RELATIONSHIP_MUTATION_COLUMNS}, "排序"'
    values = (
        relation["relationKey"],
        relation["name"],
        relation["leftTableKey"],
        relation["rightTableKey"],
        json.dumps(relation["fieldMappings"], ensure_ascii=False, separators=(",", ":")),
        json.dumps(scope, ensure_ascii=False, separators=(",", ":")),
        relation["joinType"],
        int(bool(relation["enabled"])),
        sort,
    )
    conflict_sql = ""
    if provenance is not None:
        provenance_column = quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)
        columns += f", {provenance_column}"
        values += (dump_domain_enhancement_source(provenance),)
        conflict_sql = f"""
            ON CONFLICT("关系键") DO UPDATE SET
                "关系名称" = excluded."关系名称",
                "左数据表键" = excluded."左数据表键",
                "右数据表键" = excluded."右数据表键",
                "字段映射JSON" = excluded."字段映射JSON",
                "关系作用域JSON" = excluded."关系作用域JSON",
                "连接类型" = excluded."连接类型",
                "启用" = excluded."启用",
                {provenance_column} = excluded.{provenance_column},
                "更新时间" = excluded."更新时间"
        """
    values += (created_at, timestamp)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f'INSERT INTO {quote_identifier(RELATION_TABLE)} ({columns}, "创建时间", "更新时间") '
        f'VALUES ({placeholders}) {conflict_sql}',
        values,
    )


def delete_relationship(connection: sqlite3.Connection, relation_key: str) -> int:
    return connection.execute(
        f'DELETE FROM {quote_identifier(RELATION_TABLE)} WHERE "关系键" = ?', (relation_key,),
    ).rowcount


def read_relationship_validation_rows(connection: WorkspaceDatabaseConnection) -> list[WorkspaceRow]:
    return connection.execute(
        f'''
        SELECT "关系键", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON", "连接类型"
        FROM {quote_identifier(RELATION_TABLE)}
        '''
    ).fetchall()


def decode_stored_relationship_fields(
    row: WorkspaceRow,
    relation_key: str,
    errors: list[str],
) -> tuple[Any, dict[str, Any]]:
    """Decode persisted fields and append their diagnostics at the caller's current step."""
    try:
        mappings = json.loads(row["字段映射JSON"])
    except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
        mappings = None
    if not isinstance(mappings, list) or not mappings:
        errors.append(f"数据源关系字段映射 JSON 无效：{relation_key}")

    try:
        scope = json.loads(row["关系作用域JSON"])
    except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
        scope = None
    if not isinstance(scope, dict):
        errors.append(f"数据源关系作用域 JSON 无效：{relation_key}")
        scope = {}
    return mappings, scope


@dataclass(frozen=True)
class RelationshipConfigCheck:
    """按调用方的 JSON 解码顺序，分两步报告关系两端和字段映射问题。"""

    key: str
    left: str
    right: str
    join_type: object
    widget: bool = False

    def check_sources(
        self,
        table_keys: Set[str],
        columns_for: Callable[[str], Set[str]],
        errors: list[str],
    ) -> tuple[Set[str], Set[str]]:
        def columns(key: str, side: str) -> Set[str]:
            if key in table_keys:
                return columns_for(key)
            message = f"跨表组件{side}表不存在" if self.widget else f"数据源关系{side}表不存在或未导航"
            errors.append(f"{message}：{self.key} -> {key}")
            return set()

        left_columns = columns(self.left, "左")
        right_columns = columns(self.right, "右")
        if not isinstance(self.join_type, str) or self.join_type not in VALID_RELATION_JOIN_TYPES:
            message = "跨表组件关系类型无效" if self.widget else "数据源关系连接类型无效"
            errors.append(f"{message}：{self.key} -> {self.join_type}")
        return left_columns, right_columns

    def check_mappings(
        self,
        connection: sqlite3.Connection,
        mappings: Any,
        scope: dict[str, Any],
        columns: tuple[Set[str], Set[str]],
        errors: list[str],
        *,
        strip_fields: bool,
        allowed_table_keys: Set[str] | None = None,
        columns_for: Callable[[str], Set[str]] | None = None,
        pre_aggregation_errors: dict[tuple[str, tuple[str, ...]], str] | None = None,
    ) -> None:
        contract_error = relationship_contract_error(
            connection, self.left, self.right, mappings,
            join_type=str(self.join_type or ""),
            talent_sync=scope.get("talentSync"),
            relation_filters=scope.get("relationFilters", []),
            pre_aggregation=scope.get("preAggregation"),
            validation=scope.get("validation"),
            allowed_table_keys=allowed_table_keys,
            columns_for=columns_for,
            pre_aggregation_errors=pre_aggregation_errors,
        )
        if contract_error:
            message = "跨表组件关系合同无效" if self.widget else "数据源关系合同无效"
            errors.append(f"{message}：{self.key} -> {contract_error}")

        prefix = "跨表组件" if self.widget else "数据源关系"
        for mapping in mappings if isinstance(mappings, list) else []:
            if not isinstance(mapping, dict):
                errors.append(f"{prefix}字段映射项无效：{self.key}")
                continue
            for name, side, fields in (("leftField", "左", columns[0]), ("rightField", "右", columns[1])):
                field = str(mapping.get(name, "")).strip() if strip_fields else str(mapping.get(name) or "")
                if fields and field not in fields:
                    errors.append(f"{prefix}{side}字段不存在：{self.key}.{field}")


def _iter_relationships(
    connection: sqlite3.Connection,
    relation_key: str | None,
    *,
    for_dashboard_payload: bool = False,
) -> Iterator[dict[str, Any]]:
    if not table_exists(connection, RELATION_TABLE):
        return
    scope_sql = quote_identifier("关系作用域JSON")
    provenance_sql = quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)
    if not for_dashboard_payload:
        columns = set(table_columns(connection, RELATION_TABLE))
        if "关系作用域JSON" not in columns:
            scope_sql = f"'{{}}' AS {scope_sql}"
        if DOMAIN_ENHANCEMENT_SOURCE_COLUMN not in columns:
            provenance_sql = f"'{{}}' AS {provenance_sql}"
    # Compare as text so legacy numeric columns cannot coerce a CLI key to a number.
    key_filter = 'WHERE TRY_CAST("关系键" AS VARCHAR) = ?' if relation_key is not None else ""
    params = (relation_key,) if relation_key is not None else ()
    rows = connection.execute(
        f"""
        SELECT "关系键", "关系名称", "左数据表键", "右数据表键",
               "字段映射JSON", {scope_sql}, "连接类型", "启用", "排序", {provenance_sql}, "创建时间", "更新时间"
        FROM {quote_identifier(RELATION_TABLE)} {key_filter}
        ORDER BY "排序", "id"
        """,
        params,
    ).fetchall()
    for row in rows:
        # Keep Python's exact comparison for historical case-insensitive key columns.
        if relation_key is not None and row["关系键"] != relation_key:
            continue
        raw_scope = row["关系作用域JSON"]
        raw_mappings = row["字段映射JSON"]
        if for_dashboard_payload:
            scope = decode_json_object_or_empty(raw_scope)
            mappings = decode_json_array_or_empty(raw_mappings)
        else:
            scope = decode_json_or_default(raw_scope, {})
            mappings = decode_json_or_default(raw_mappings, [])
        yield _relationship_row_to_dict(row, scope=scope, mappings=mappings)


def load_relationships(
    connection: sqlite3.Connection,
    *,
    relation_key: str | None = None,
    for_dashboard_payload: bool = False,
) -> list[dict[str, Any]]:
    """Read ordered saved relationships with the caller's existing projection policy."""
    return list(_iter_relationships(connection, relation_key, for_dashboard_payload=for_dashboard_payload))


def load_relationship(connection: sqlite3.Connection, relation_key: str) -> dict[str, Any] | None:
    return next(_iter_relationships(connection, relation_key), None)


def _relationship_row_to_dict(row: sqlite3.Row, *, scope: Any, mappings: Any) -> dict[str, Any]:
    scope = scope if isinstance(scope, dict) else {}
    return {
        "relationKey": row["关系键"],
        "name": row["关系名称"],
        "leftTableKey": row["左数据表键"],
        "rightTableKey": row["右数据表键"],
        "fieldMappings": mappings if isinstance(mappings, list) else [],
        "relationFilters": scope.get("relationFilters", []),
        "preAggregation": scope.get("preAggregation"),
        "validation": scope.get("validation"),
        "talentSync": scope.get("talentSync"),
        "joinType": row["连接类型"],
        "enabled": bool(row["启用"]),
        "sort": row["排序"],
        "domainEnhancementSource": domain_enhancement_source_from_row(row),
        "createdAt": row["创建时间"],
        "updatedAt": row["更新时间"],
    }


def relationship_signature(
    relationship: dict[str, Any],
) -> tuple[str, str, str, tuple[tuple[str, str], ...]]:
    raw_mappings = relationship.get("fieldMappings", [])
    mappings = raw_mappings if isinstance(raw_mappings, list) else []
    return (
        str(relationship.get("leftTableKey", "") or "").strip(),
        str(relationship.get("rightTableKey", "") or "").strip(),
        str(relationship.get("joinType", "left") or "left").strip() or "left",
        tuple(
            (
                str(mapping.get("leftField", "") or "").strip(),
                str(mapping.get("rightField", "") or "").strip(),
            )
            for mapping in mappings
            if isinstance(mapping, dict)
        ),
    )


def scoped_relationship_signature(relationship: dict[str, Any]) -> tuple[Any, ...]:
    scope = {
        "relationFilters": relationship.get("relationFilters", []),
        "preAggregation": relationship.get("preAggregation"),
    }
    return (*relationship_signature(relationship), compact_sorted_json(scope))


def normalize_relationship_mappings(
    raw_mappings: list[dict[str, Any]],
    left_columns: list[str],
    right_columns: list[str],
) -> list[dict[str, str]]:
    if not raw_mappings:
        raise ValueError("至少需要一组关联字段")
    mappings: list[dict[str, str]] = []
    for item in raw_mappings:
        if not isinstance(item, dict):
            raise ValueError("字段映射格式错误")
        left_field = str(item.get("leftField", "")).strip()
        right_field = str(item.get("rightField", "")).strip()
        if left_field not in left_columns:
            raise ValueError(f"左侧关联字段不存在：{left_field}")
        if right_field not in right_columns:
            raise ValueError(f"右侧关联字段不存在：{right_field}")
        mappings.append({"leftField": left_field, "rightField": right_field})
    return mappings


def qualified(alias: str, column: str) -> str:
    return f"{alias}.{quote_identifier(column)}"


def side_to_alias(side: str) -> str:
    normalized = SIDE_ALIASES.get(str(side).strip().lower())
    if normalized == "left":
        return "l"
    if normalized == "right":
        return "r"
    raise ValueError(f"字段来源必须是 left/right 或 左表/右表：{side}")


def side_label(alias: str) -> str:
    return "左表" if alias == "l" else "右表"


def parse_relationship_field_ref(raw: str) -> dict[str, str]:
    text = str(raw).strip()
    if not text:
        raise ValueError("字段引用不能为空")
    for separator in (":", ".", "："):
        if separator in text:
            side, field = [part.strip() for part in text.split(separator, 1)]
            return {"side": SIDE_ALIASES.get(side.lower(), side), "field": field}
    raise ValueError(f"字段引用格式错误：{raw}，应为 left:字段 或 right:字段")


def build_relation_condition(
    mappings: list[dict[str, str]],
    left_alias: str = "l",
    right_alias: str = "r",
    *,
    right_keys_non_empty: bool = False,
) -> str:
    if right_keys_non_empty:
        # right_relation CTEs already exclude NULL/blank keys.  Keeping TRIM
        # predicates inside ON makes DuckDB fall back to BLOCKWISE_NL_JOIN;
        # pure equalities preserve the same matches and allow a hash join.
        return " AND ".join(
            f"{qualified(left_alias, item['leftField'])} = {qualified(right_alias, item['rightField'])}"
            for item in mappings
        )
    return " AND ".join(
        (
            f"{qualified(left_alias, item['leftField'])} IS NOT NULL"
            f" AND TRIM(CAST({qualified(left_alias, item['leftField'])} AS TEXT)) <> ''"
            f" AND {qualified(right_alias, item['rightField'])} IS NOT NULL"
            f" AND TRIM(CAST({qualified(right_alias, item['rightField'])} AS TEXT)) <> ''"
            f" AND {qualified(left_alias, item['leftField'])} = {qualified(right_alias, item['rightField'])}"
        )
        for item in mappings
    )


def non_empty_key_condition(alias: str, fields: list[str]) -> str:
    return " AND ".join(
        f"{qualified(alias, field)} IS NOT NULL AND TRIM(CAST({qualified(alias, field)} AS TEXT)) <> ''"
        for field in fields
    ) or "1 = 1"


def relationship_widget_analysis(raw: dict[str, Any]) -> dict[str, Any]:
    """Keep only the chart's analysis fields. Model normalization handles the join separately.

    Missing legacy choices must stay missing, and renamed fields must stay identifiable
    until an editor can repair them. Query execution validates current table availability.
    """
    def field_ref(item):
        if not isinstance(item, dict) or not isinstance(item.get("field"), str) or not item["field"].strip():
            raise ValueError("跨表组件分组或指标字段格式错误")
        return {"side": "left" if side_to_alias(item.get("side", "")) == "l" else "right",
                "field": item["field"].strip()}

    fields = {}
    if "groupFields" in raw:
        if not isinstance(raw["groupFields"], list):
            raise ValueError("跨表组件分组字段必须是列表")
        fields["groupFields"] = [field_ref(item) for item in raw["groupFields"]]
    if "measure" in raw:
        fields["measure"] = field_ref(raw["measure"]) if raw["measure"] is not None else None
    if "aggregation" in raw:
        aggregation = str(raw["aggregation"]).strip()
        if aggregation not in VALID_RELATION_AGGREGATIONS:
            raise ValueError("不支持的跨表组件聚合方式")
        fields["aggregation"] = aggregation
    if "minimumGroupCount" in raw:
        count = raw["minimumGroupCount"]
        if type(count) is not int or not 0 <= count <= 1_000_000:
            raise ValueError("跨表组件最小分组行数需为 0 至 1000000 的整数")
        fields["minimumGroupCount"] = count
    return fields


def normalize_query_field(
    field_ref: dict[str, Any],
    left_columns: list[str],
    right_columns: list[str],
    label: str,
) -> dict[str, str]:
    if not isinstance(field_ref, dict):
        raise ValueError(f"{label}格式错误")
    alias = side_to_alias(str(field_ref.get("side", "")))
    field = str(field_ref.get("field", "")).strip()
    columns = left_columns if alias == "l" else right_columns
    if field not in columns:
        raise ValueError(f"{label}不存在：{side_label(alias)}.{field}")
    return {
        "side": "left" if alias == "l" else "right",
        "alias": alias,
        "field": field,
        "outputName": f"{side_label(alias)}.{field}",
    }


def numeric_expr(alias: str, field: str) -> str:
    return numeric_sql(qualified(alias, field))


def _numeric_aggregate_sql(aggregation: str, alias: str, field: str) -> str:
    return f"{_NUMERIC_AGGREGATE_SQL_FUNCTIONS[aggregation]}({numeric_expr(alias, field)})"


def is_date_like_field(field: str) -> bool:
    normalized = str(field or "").strip().lower()
    return any(keyword in normalized for keyword in (
        "日期", "时间", "月份", "date", "time", "created", "updated", "modified",
    ))


def is_identifier_like_field(field: str) -> bool:
    normalized = str(field or "").strip().lower()
    if not normalized:
        return False
    if normalized in {"id", "uuid", "sku", "spu"} or normalized.endswith(("_id", "-id", " id")):
        return True
    if normalized.endswith("id") and re.search(r"[\u4e00-\u9fff]", normalized):
        return True
    return bool(re.search(r"编号|编码|号码|单号", normalized))


def relationship_field_calculation_capabilities(
    connection: sqlite3.Connection,
    table_key: str,
    fields: list[str],
    *,
    stop_at_blocked: bool = False,
) -> dict[str, dict[str, Any]]:
    """Validate fields with shared metadata and one full-table scan.

    stop_at_blocked checks the prefix through the first metadata rejection;
    earlier candidates still need value validation to preserve error order.
    """
    fields = list(dict.fromkeys(str(field or "").strip() for field in fields))
    if not fields:
        return {}
    columns = set(table_columns(connection, table_key))
    requested = [field for field in fields if field in columns]
    placeholders = ", ".join("?" for _ in requested)

    def metadata(table, selected_columns):
        rows = {}
        if requested and table_exists(connection, table):
            selected = ", ".join(quote_identifier(column) for column in ["字段名", *selected_columns])
            for row in connection.execute(
                f'SELECT {selected} FROM {quote_identifier(table)} WHERE "数据表键" = ? AND "字段名" IN ({placeholders})',
                (table_key, *requested),
            ):
                rows.setdefault(row[0], row)
        return rows

    configured_fields = metadata(TABLE_FIELD_TABLE, ["字段类型"])
    semantic_fields = metadata(SEMANTIC_FIELD_TABLE, ["字段角色", "分析用途JSON"])

    def blocked_type(field):
        if not field or field not in columns:
            return "未知字段", "字段不存在或尚未完成字段识别"
        configured = configured_fields.get(field)
        configured_type = str(configured[1] or "").strip().lower() if configured else ""
        if configured_type and configured_type not in NUMERIC_RELATIONSHIP_FIELD_TYPES:
            return ("日期字段" if configured_type in {"date", "datetime", "time"} else "文本字段",
                    f"字段配置类型为 {configured_type}，不支持数值计算")
        semantic = semantic_fields.get(field)
        semantic_role = str(semantic[1] or "").strip().lower() if semantic else ""
        if semantic_role in NON_NUMERIC_RELATIONSHIP_ROLES:
            label = NON_NUMERIC_RELATIONSHIP_ROLES[semantic_role]
            return label, f"{label}不支持数值计算"
        try:
            usage = json.loads(semantic[2] or "{}") if semantic else {}
        except (TypeError, json.JSONDecodeError):
            usage = {}
        if isinstance(usage, dict) and usage.get("aggregatable") is False:
            return "非计算字段", "字段语义明确标记为不可聚合"
        if is_date_like_field(field):
            return "日期字段", "字段名称表明它是日期或时间"
        if is_identifier_like_field(field):
            return "编号字段", "编号或 ID 只用于匹配，不应参与数值计算"
        return None

    capabilities = {}
    pending, aggregates = [], []
    for field in fields:
        blocked = blocked_type(field)
        if blocked:
            capabilities[field] = {"numeric": False, "typeLabel": blocked[0], "reason": blocked[1]}
            if stop_at_blocked:
                break
            continue
        pending.append(field)
        text = f"NULLIF(TRIM(CAST({quote_identifier(field)} AS VARCHAR)), '')"
        numeric = f"try_cast(REPLACE({text}, ',', '') AS DOUBLE)"
        aggregates.extend((f"COUNT({text})", f"COUNT(*) FILTER (WHERE {text} IS NOT NULL AND ({numeric} IS NULL OR NOT isfinite({numeric})))"))
    if pending:
        stats = connection.execute(f"SELECT {', '.join(aggregates)} FROM {quote_identifier(table_key)}").fetchone()
        for index, field in enumerate(pending):
            non_empty_count, invalid_count = int(stats[index * 2]), int(stats[index * 2 + 1])
            if not non_empty_count:
                label, reason = "空字段", "没有非空值可证明该字段可安全计算"
            elif invalid_count:
                label, reason = "文本或混合字段", f"全部非空值中有 {invalid_count} 条不可安全转换为有限数值"
            else:
                label, reason = "数值字段", "字段配置、语义和全部非空值均支持数值计算"
            capabilities[field] = {"numeric": bool(non_empty_count and not invalid_count), "typeLabel": label, "reason": reason}
    return capabilities


def relationship_field_calculation_capability(
    connection: sqlite3.Connection,
    table_key: str,
    field: str,
) -> dict[str, Any]:
    field = str(field or "").strip()
    return relationship_field_calculation_capabilities(connection, table_key, [field])[field]


def pre_aggregation_field_type_error(
    connection: sqlite3.Connection,
    right_table_key: str,
    pre_aggregation: dict[str, Any] | None,
    *,
    field_errors: dict[tuple[str, tuple[str, ...]], str] | None = None,
) -> str:
    if not pre_aggregation:
        return ""
    fields = [str(measure.get("field") or "").strip() for measure in pre_aggregation.get("measures", [])
              if measure.get("aggregation") != "none"]
    # Field order controls which invalid measure is reported first.
    cache_key = (right_table_key, tuple(fields))
    if field_errors is not None and cache_key in field_errors:
        return field_errors[cache_key]
    capabilities = relationship_field_calculation_capabilities(connection, right_table_key, fields, stop_at_blocked=True)
    error = ""
    for field in fields:
        capability = capabilities[field]
        if not capability["numeric"]:
            error = (
                f"右表字段“{field}”是{capability['typeLabel']}，{capability['reason']}；"
                "只能选择“不计算（唯一匹配）”"
            )
            break
    if field_errors is not None:
        field_errors[cache_key] = error
    return error


def require_pre_aggregation_field_types(
    connection: sqlite3.Connection,
    right_table_key: str,
    pre_aggregation: dict[str, Any] | None,
) -> None:
    error = pre_aggregation_field_type_error(connection, right_table_key, pre_aggregation)
    if error:
        raise ValueError(error)


def datetime_expr(field: str, *, alias: str | None = None) -> str:
    column = qualified(alias, field) if alias is not None else quote_identifier(field)
    return f"TRY_CAST(NULLIF(TRIM(CAST({column} AS VARCHAR)), '') AS TIMESTAMP)"


def group_value_sql(expression: str) -> str:
    # The wire format maps NULL to "". Match the empty drilldown predicate
    # before aggregating, retaining the original type and all nonblank text.
    return (f"CASE WHEN TYPEOF({expression}) = 'VARCHAR' AND {stripped_text_sql(expression)} = '' "
            f"THEN NULL ELSE {expression} END")


def period_timestamp_sql(expression: str, *, edge: str = "") -> str:
    # Trends accept YYYY-MM and YYYY/MM. Use the first day for grouping and
    # drilldown only. Rolling-date validation still requires a complete date.
    text = f"REPLACE(TRIM(CAST({expression} AS VARCHAR)), '/', '-')"
    stamp = f"REGEXP_REPLACE({text}, '^([0-9]{{4}}-[0-9]{{1,2}})$', '\\1-01')"
    if edge:
        # A year or quarter belongs in a range only when fully contained.
        # Keep it out of daily/monthly buckets instead of inventing a day.
        raw = f"CAST({expression} AS VARCHAR)"
        year = f"LEFT({raw}, 4)"
        end = edge == "end"
        suffix = " 23:59:59.999999" if end else ""
        dates = ("03-31", "06-30", "09-30", "12-31") if end else ("01-01", "04-01", "07-01", "10-01")
        quarter = " ".join(f"WHEN '{i}' THEN '-{day}{suffix}'" for i, day in enumerate(dates, 1))
        stamp = (
            f"CASE WHEN REGEXP_FULL_MATCH({raw}, '[0-9]{{4}}') THEN {year} || '-{dates[-1] if end else dates[0]}{suffix}' "
            f"WHEN REGEXP_FULL_MATCH({raw}, '[0-9]{{4}}-Q[1-4]') THEN {year} || CASE RIGHT({raw}, 1) {quarter} END "
            f"ELSE {stamp} END"
        )
    return f"TRY_CAST({stamp} AS TIMESTAMP)"


def _numeric_bounds(values: tuple[Any, ...]) -> bool:
    # Numeric limits override name hints (e.g. runtime), but not an explicit date type.
    return all(v in ("", None) or isinstance(numeric_filter_parameter(v), (int, float)) for v in values)


def is_date_filter(field: str, declared_date: bool | None, *values: Any) -> bool:
    if declared_date is not None:
        return declared_date
    if is_date_like_field(field):
        return not _numeric_bounds(values)
    # A trend's source column can have an arbitrary name. Only infer from
    # explicit ISO calendar bounds, never from numeric limits or row samples.
    bounds = [str(v).strip() for v in values if v is not None and str(v).strip()]
    return bool(bounds) and all(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v) for v in bounds)


def datetime_parameter_expr() -> str:
    return "TRY_CAST(? AS TIMESTAMP)"


def normalize_date_boundary(value: Any, end_of_range: bool = False) -> str:
    text = str(value or "").strip().replace("/", "-")
    if not text:
        return ""
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if match:
        year, month, day = match.groups()
        return f"{year}-{month.zfill(2)}-{day.zfill(2)} {'23:59:59.999999' if end_of_range else '00:00:00'}"
    month_match = re.fullmatch(r"(\d{4})-(\d{1,2})", text)
    if month_match:
        year = int(month_match.group(1))
        month = int(month_match.group(2))
        if 1 <= month <= 12:
            if end_of_range:
                last_day = calendar.monthrange(year, month)[1]
                return f"{year}-{month:02d}-{last_day:02d} 23:59:59.999999"
            return f"{year}-{month:02d}-01 00:00:00"
    return text.replace("T", " ")


def parse_filter_values(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    text = str(value if value is not None else "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item) for item in parsed if str(item).strip()]
        except json.JSONDecodeError:
            pass
    return [item.strip() for item in text.replace("，", ",").split(",") if item.strip()]


def parse_range_values(value: Any) -> tuple[str, str]:
    # Unlike an IN list, range endpoints are positional. ["", "10"] is <= 10.
    values = value
    if not isinstance(values, list):
        text = str(value if value is not None else "").strip()
        if text.startswith("["):
            try:
                values = json.loads(text)
            except json.JSONDecodeError:
                pass
        if not isinstance(values, list):
            values = text.replace("，", ",").split(",")
    start, end = (values + [None, None])[:2]
    return ("" if start is None else str(start).strip(), "" if end is None else str(end).strip())


def numeric_filter_parameter(value: Any) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = str(value or "").strip().replace(",", "")
    if not text:
        return value
    try:
        return float(text)
    except ValueError:
        return value


def normalize_filter_operator(operator: str) -> str:
    normalized = FILTER_OPERATOR_ALIASES.get(str(operator or "").strip())
    if not normalized:
        raise ValueError(f"不支持的筛选操作符：{operator}")
    return normalized


def normalize_relationship_filter(
    filter_rule: dict[str, Any],
    left_columns: list[str],
    right_columns: list[str],
) -> dict[str, Any] | None:
    if not isinstance(filter_rule, dict):
        raise ValueError("筛选条件格式错误")
    if filter_rule.get("enabled", True) is False:
        return None
    field = str(filter_rule.get("field", "")).strip()
    if not field:
        return None
    operator = normalize_filter_operator(str(filter_rule.get("operator", "contains")))
    raw_side = str(filter_rule.get("side", "")).strip()
    source_table_key = str(filter_rule.get("sourceTableKey", "")).strip()
    if source_table_key and not raw_side:
        return None
    if raw_side:
        alias = side_to_alias(raw_side)
        columns = left_columns if alias == "l" else right_columns
        if field not in columns:
            raise ValueError(f"筛选字段不存在：{side_label(alias)}.{field}")
    elif field in left_columns:
        alias = "l"
    elif field in right_columns:
        alias = "r"
    else:
        return None
    return {
        "alias": alias,
        "side": "left" if alias == "l" else "right",
        "field": field,
        "operator": operator,
        "value": filter_rule.get("value", ""),
    }


def _projected_measure(pre_aggregation: dict[str, Any], field: str) -> dict[str, str] | None:
    if field in pre_aggregation["groupFields"]:
        return None
    measures = pre_aggregation["measures"]
    output = next((item for item in measures if item["outputField"] == field), None)
    if output:
        return output
    candidates = [item for item in measures if item["field"] == field]
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        raise ValueError(f"右表字段“{field}”有多个预聚合结果，请使用输出字段名")
    raise ValueError(f"右表预聚合后不存在字段：{field}")


def right_measure_sql(alias: str, match_field: str, measure: dict[str, str]) -> str:
    column = qualified(alias, measure["outputField"])
    if measure["aggregation"] == "none":
        return column
    # Valid right keys are nonempty. Only a missing match receives the
    # configured zero fill. A matched group of NULL values remains NULL.
    return f"(CASE WHEN {qualified(alias, match_field)} IS NULL THEN 0 ELSE {column} END)"


def projected_measure_is_date(measure: dict[str, str], operator: str, value: Any) -> bool | None:
    # Only a passthrough can retain the source date type. All aggregates
    # supported by build_right_relation_cte_definitions emit numbers.
    if measure["aggregation"] != "none":
        return False
    if operator in {"between", "gt", "gte", "lt", "lte"}:
        bounds = parse_range_values(value) if operator == "between" else (value,)
        if _numeric_bounds(bounds):
            return False
    return True if is_date_like_field(measure["field"]) else None


def build_relationship_filter_sql(
    filters: list[dict[str, Any]] | None,
    left_columns: list[str],
    right_columns: list[str],
    pre_aggregation: dict[str, Any] | None = None,
) -> tuple[str, list[Any], list[dict[str, Any]]]:
    clauses: list[str] = []
    params: list[Any] = []
    applied_filters: list[dict[str, Any]] = []
    for filter_rule in filters or []:
        normalized = normalize_relationship_filter(filter_rule, left_columns, right_columns)
        if normalized is None:
            continue
        clause, values = build_normalized_filter_clause(normalized, normalized["alias"], pre_aggregation)
        if clause:
            clauses.append(clause)
            params.extend(values)
            applied_filters.append({key: normalized[key] for key in ("side", "field", "operator", "value")})
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), params, applied_filters


def build_normalized_filter_clause(
    normalized: dict[str, Any],
    alias: str,
    pre_aggregation: dict[str, Any] | None = None,
) -> tuple[str, list[Any]]:
    field = normalized["field"]
    operator = normalized["operator"]
    value = normalized["value"]
    column_sql = qualified(alias, field)
    declared_date = None
    if pre_aggregation and alias == "r":
        measure = _projected_measure(pre_aggregation, field)
        if measure:
            column_sql = right_measure_sql(alias, pre_aggregation["groupFields"][0], measure)
            declared_date = projected_measure_is_date(measure, operator, value)
    if operator == "empty":
        return f"NULLIF({stripped_text_sql(column_sql)}, '') IS NULL", []
    if operator == "notEmpty":
        return f"{stripped_text_sql(column_sql)} <> ''", []
    if operator == "equals":
        return f"{column_sql} = ?", [str(value)]
    if operator == "notEquals":
        return f"{column_sql} <> ?", [str(value)]
    if operator == "contains":
        return f"CAST({column_sql} AS VARCHAR) LIKE ?", [f"%{value}%"]
    if operator == "in":
        values = parse_filter_values(value)
        if not values:
            return "", []
        return f"{column_sql} IN ({', '.join('?' for _ in values)})", values
    bounds = parse_range_values(value) if operator == "between" else (value,)
    is_date = is_date_filter(field, declared_date, *bounds)

    def expression(upper: bool) -> str:
        return period_timestamp_sql(column_sql, edge="end" if upper else "start") if is_date else numeric_sql(column_sql)

    placeholder = datetime_parameter_expr() if is_date else "?"
    if operator == "between":
        start, end = bounds
        clauses: list[str] = []
        params: list[Any] = []
        if start:
            clauses.append(f"{expression(False)} >= {placeholder}")
            params.append(normalize_date_boundary(start) if is_date else numeric_filter_parameter(start))
        if end:
            clauses.append(f"{expression(True)} <= {placeholder}")
            params.append(normalize_date_boundary(end, end_of_range=True) if is_date else numeric_filter_parameter(end))
        return " AND ".join(clauses), params
    compare = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[operator]
    boundary = normalize_date_boundary(value, end_of_range=operator in {"gt", "lte"}) if is_date else numeric_filter_parameter(value)
    return f"{expression(operator in {'lt', 'lte'})} {compare} {placeholder}", [boundary]


def normalize_relation_filters(
    filters: list[dict[str, Any]] | None,
    left_columns: list[str],
    right_columns: list[str],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for rule in filters or []:
        item = normalize_relationship_filter(rule, left_columns, right_columns)
        if item is not None:
            normalized.append({
                "side": item["side"],
                "field": item["field"],
                "operator": item["operator"],
                "value": item["value"],
                "enabled": True,
            })
    return normalized


def normalize_pre_aggregation(
    pre_aggregation: dict[str, Any] | None,
    mappings: list[dict[str, str]],
    right_columns: list[str],
) -> dict[str, Any] | None:
    if not isinstance(pre_aggregation, dict) or pre_aggregation.get("enabled", True) is False:
        return None
    if str(pre_aggregation.get("side", "right")).strip().lower() not in {"right", "r", "右", "右表"}:
        raise ValueError("关系预聚合当前只支持右表")
    group_fields = list(dict.fromkeys(item["rightField"] for item in mappings))
    raw_measures = pre_aggregation.get("measures", [])
    if not isinstance(raw_measures, list) or not raw_measures:
        raise ValueError("右表预聚合至少需要一个字段")
    measures: list[dict[str, str]] = []
    output_names = {duckdb_identifier_key(name) for name in group_fields}
    for raw in raw_measures:
        if not isinstance(raw, dict):
            raise ValueError("预聚合字段格式错误")
        field = str(raw.get("field", "")).strip()
        aggregation = str(raw.get("aggregation", "sum")).strip().lower() or "sum"
        output_field = str(raw.get("outputField", field)).strip() or field
        if field not in right_columns:
            raise ValueError(f"右表预聚合字段不存在：{field}")
        if aggregation not in VALID_PRE_AGGREGATIONS:
            raise ValueError(f"不支持的预聚合方式：{aggregation}")
        output_key = duckdb_identifier_key(output_field)
        if output_key in output_names:
            raise ValueError(f"预聚合输出字段重复：{output_field}")
        output_names.add(output_key)
        measures.append({"field": field, "aggregation": aggregation, "outputField": output_field})
    return {
        "enabled": True,
        "side": "right",
        "groupFields": group_fields,
        "measures": measures,
        "fillUnmatchedWith": 0,
    }


def build_right_relation_cte_definitions(
    right_table_key: str,
    mappings: list[dict[str, str]],
    relation_filters: list[dict[str, Any]],
    pre_aggregation: dict[str, Any] | None,
    cte_prefix: str = "right",
) -> tuple[list[str], list[Any], list[str]]:
    if not cte_prefix or not cte_prefix.replace("_", "").isalnum():
        raise ValueError("关系查询 CTE 前缀无效")
    scoped_name = f"{cte_prefix}_scoped"
    relation_name = f"{cte_prefix}_relation"
    filter_clauses: list[str] = []
    params: list[Any] = []
    for rule in relation_filters:
        if rule["side"] != "right":
            continue
        clause, clause_params = build_normalized_filter_clause(rule, "r0")
        if clause:
            filter_clauses.append(clause)
            params.extend(clause_params)
    scoped_where = " WHERE " + " AND ".join(filter_clauses) if filter_clauses else ""
    right_fields = list(dict.fromkeys(item["rightField"] for item in mappings))
    valid_keys = non_empty_key_condition("rs", right_fields)
    if not pre_aggregation:
        return [
            f"{scoped_name} AS (SELECT * FROM {quote_identifier(right_table_key)} AS r0{scoped_where})",
            f"{relation_name} AS (SELECT * FROM {scoped_name} AS rs WHERE {valid_keys})",
        ], params, []
    select_parts = [qualified("rs", field) for field in pre_aggregation["groupFields"]]
    for measure in pre_aggregation["measures"]:
        field = measure["field"]
        output = quote_identifier(measure["outputField"])
        aggregation = measure["aggregation"]
        if aggregation == "none":
            # Validation guarantees one matched right row per key before this
            # grouped CTE is allowed to serve a query. MAX only preserves that
            # single value and lets passthrough fields coexist with aggregates.
            expression = f"MAX({qualified('rs', field)})"
        elif aggregation == "count":
            expression = "COUNT(*)"
        elif aggregation in _NUMERIC_AGGREGATE_SQL_FUNCTIONS:
            expression = _numeric_aggregate_sql(aggregation, "rs", field)
        else:
            raise ValueError(f"不支持的预聚合方式：{aggregation}")
        select_parts.append(f"{expression} AS {output}")
    group_sql = ", ".join(qualified("rs", field) for field in pre_aggregation["groupFields"])
    return [
        f"{scoped_name} AS (SELECT * FROM {quote_identifier(right_table_key)} AS r0{scoped_where})",
        f"{relation_name} AS (SELECT {', '.join(select_parts)} FROM {scoped_name} AS rs "
        f"WHERE {valid_keys} GROUP BY {group_sql})",
    ], params, [item["outputField"] for item in pre_aggregation["measures"]]


def build_right_relation_cte(
    right_table_key: str,
    mappings: list[dict[str, str]],
    relation_filters: list[dict[str, Any]],
    pre_aggregation: dict[str, Any] | None,
) -> tuple[str, list[Any], list[str]]:
    definitions, params, output_fields = build_right_relation_cte_definitions(
        right_table_key,
        mappings,
        relation_filters,
        pre_aggregation,
    )
    return f"WITH {', '.join(definitions)} ", params, output_fields


def scoped_key_metrics(
    connection: sqlite3.Connection,
    table_key: str,
    fields: list[str],
    alias: str,
    cte_sql: str = "",
    params: list[Any] | None = None,
    source_sql: str = "",
) -> tuple[int, int, int]:
    source = source_sql or quote_identifier(table_key)
    valid = non_empty_key_condition(alias, fields)
    key_columns = [f"key_{index}" for index in range(len(fields))]
    keys = ", ".join(
        f"{qualified(alias, field)} AS {column}" for field, column in zip(fields, key_columns)
    )
    # Collapse incomplete keys into a single group while preserving native types for valid keys.
    groups = ", ".join(f"CASE WHEN valid_key THEN {column} END" for column in key_columns)
    counts = connection.execute(
        f"""{cte_sql}SELECT COALESCE(SUM(group_rows), 0),
               COALESCE(SUM(group_rows) FILTER (WHERE NOT valid_key), 0),
               COUNT(*) FILTER (WHERE valid_key AND group_rows > 1)
        FROM (
            SELECT valid_key, COUNT(*) AS group_rows
            FROM (SELECT {valid} AS valid_key, {keys} FROM {source} AS {alias}) AS key_rows
            GROUP BY valid_key, {groups}
        ) AS key_groups
        """,
        params or [],
    ).fetchone()
    return int(counts[0]), int(counts[1]), int(counts[2])


def passthrough_measure_count(pre_aggregation: dict[str, Any] | None) -> int:
    return sum(
        1
        for measure in (pre_aggregation or {}).get("measures", [])
        if measure.get("aggregation") == "none"
    )


def matched_right_duplicate_key_group_count(
    connection: sqlite3.Connection,
    left_table_key: str,
    mappings: list[dict[str, str]],
    cte_sql: str,
    cte_params: list[Any] | None = None,
) -> int:
    left_fields = list(dict.fromkeys(item["leftField"] for item in mappings))
    right_fields = list(dict.fromkeys(item["rightField"] for item in mappings))
    valid_left_keys = non_empty_key_condition("l", left_fields)
    valid_right_keys = non_empty_key_condition("rs", right_fields)
    group_sql = ", ".join(qualified("rs", field) for field in right_fields)
    left_key_select = ", ".join(
        f"{qualified('l', item['leftField'])} AS {quote_identifier(f'key_{index}')}"
        for index, item in enumerate(mappings)
    )
    match_condition = " AND ".join(
        f"{qualified('lk', f'key_{index}')} = {qualified('rs', item['rightField'])}"
        for index, item in enumerate(mappings)
    )
    return int(connection.execute(
        f"""{cte_sql.rstrip()},
        left_keys AS (
            SELECT DISTINCT {left_key_select}
            FROM {quote_identifier(left_table_key)} AS l
            WHERE {valid_left_keys}
        )
        SELECT COUNT(*)
        FROM (
            SELECT 1
            FROM right_scoped AS rs
            INNER JOIN left_keys AS lk ON {match_condition}
            WHERE {valid_right_keys}
            GROUP BY {group_sql}
            HAVING COUNT(*) > 1
        )
        """,
        cte_params or [],
    ).fetchone()[0] or 0)


def passthrough_unique_match_conflicts(
    connection: sqlite3.Connection,
    left_table_key: str,
    right_table_key: str,
    mappings: list[dict[str, str]],
    relation_filters: list[dict[str, Any]],
    pre_aggregation: dict[str, Any] | None,
    *,
    cte_sql: str | None = None,
    cte_params: list[Any] | None = None,
) -> int:
    if not passthrough_measure_count(pre_aggregation):
        return 0
    if cte_sql is None:
        cte_sql, cte_params, _ = build_right_relation_cte(
            right_table_key,
            mappings,
            relation_filters,
            pre_aggregation,
        )
    return matched_right_duplicate_key_group_count(
        connection,
        left_table_key,
        mappings,
        cte_sql,
        cte_params,
    )


def duplicate_key_group_count(
    connection: sqlite3.Connection,
    table_key: str,
    fields: list[str],
) -> int:
    if not fields:
        return 0
    group_sql = ", ".join(quote_identifier(field) for field in fields)
    rows = connection.execute(
        f"""
        SELECT 1
        FROM {quote_identifier(table_key)}
        GROUP BY {group_sql}
        HAVING COUNT(*) > 1
        LIMIT 100000
        """
    ).fetchall()
    return len(rows)


def _numbered_source(source_sql: str, columns: list[str]) -> tuple[str, str]:
    """Give each input row a distinct identity before joining, even for identical records."""
    ordinal = "__source_row"
    existing = {duckdb_identifier_key(name) for name in columns}
    while ordinal in existing:
        ordinal += "_"
    return f"(SELECT *, ROW_NUMBER() OVER () AS {ordinal} FROM {source_sql})", ordinal


def _right_attribution_stats(
    connection: sqlite3.Connection,
    cte_sql: str,
    params: list[Any],
    left_table_key: str,
    mappings: list[dict[str, str]],
    fields: list[str],
    sql_join_type: str,
    *,
    where_sql: str = "",
    raw_right_columns: list[str] | None = None,
) -> tuple[int, list[tuple[float, int, float]]]:
    """Count filtered rows and reconcile each source value before display grouping."""
    right_source = "right_relation"
    if raw_right_columns is None:
        # Pre-aggregation emits exactly one value per complete right key.
        keys = list(dict.fromkeys(item["rightField"] for item in mappings))
    else:
        # Two raw payments on one order are distinct even if their amounts are equal.
        # Only reusing the same payment across target rows is double attribution.
        right_source, ordinal = _numbered_source(right_source, raw_right_columns)
        keys = [ordinal]
    group_sql = ", ".join(qualified("r", key) for key in keys)
    values, aggregates = [], []
    for index, field in enumerate(fields):
        alias = f"v{index}"
        values.append(f"MAX({qualified('r', field)}) AS {alias}")
        value = numeric_expr("r", alias)
        aggregates.extend([
            f"COALESCE(SUM({value} * r.copies), 0)",
            f"COUNT(*) FILTER (WHERE r.copies > 1 AND {value} <> 0)",
            f"COALESCE(SUM(ABS({value}) * (r.copies - 1)), 0)",
        ])
    row = connection.execute(f"""{cte_sql}SELECT {', '.join(aggregates)}, COALESCE(SUM(r.copies), 0)
        FROM (
            SELECT COUNT(*) AS copies, {', '.join(values)}
            FROM {quote_identifier(left_table_key)} AS l
            {sql_join_type} {right_source} AS r ON {build_relation_condition(mappings, right_keys_non_empty=True)}
            {where_sql} GROUP BY {group_sql}
        ) AS r""", params).fetchone()
    stats = [(float(row[i]), int(row[i + 1]), float(row[i + 2])) for i in range(0, len(aggregates), 3)]
    return int(row[len(aggregates)]), stats


def build_relationship_preview(
    connection: sqlite3.Connection,
    left_table_key: str,
    right_table_key: str,
    field_mappings: list[dict[str, Any]],
    join_type: str = "left",
    sample_limit: int = 20,
    relation_filters: list[dict[str, Any]] | None = None,
    pre_aggregation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if join_type not in VALID_RELATION_JOIN_TYPES:
        raise ValueError(f"不支持的关系类型：{join_type}")
    if not table_exists(connection, left_table_key):
        raise ValueError(f"左侧数据源不存在：{left_table_key}")
    if not table_exists(connection, right_table_key):
        raise ValueError(f"右侧数据源不存在：{right_table_key}")

    left_columns = table_columns(connection, left_table_key)
    right_columns = table_columns(connection, right_table_key)
    mappings = normalize_relationship_mappings(field_mappings, left_columns, right_columns)
    normalized_filters = normalize_relation_filters(relation_filters, left_columns, right_columns)
    if any(item["side"] != "right" for item in normalized_filters):
        raise ValueError("关系级限定条件当前只支持右表")
    normalized_pre_aggregation = normalize_pre_aggregation(pre_aggregation, mappings, right_columns)
    require_pre_aggregation_field_types(connection, right_table_key, normalized_pre_aggregation)
    cte_sql, cte_params, aggregated_output_fields = build_right_relation_cte(
        right_table_key, mappings, normalized_filters, normalized_pre_aggregation,
    )
    passthrough_measures = passthrough_measure_count(normalized_pre_aggregation)
    passthrough_conflicts = passthrough_unique_match_conflicts(
        connection,
        left_table_key,
        right_table_key,
        mappings,
        normalized_filters,
        normalized_pre_aggregation,
        cte_sql=cte_sql,
        cte_params=cte_params,
    )
    relation_condition_sql = build_relation_condition(mappings, right_keys_non_empty=True)
    sql_join_type = "JOIN" if join_type == "inner" else "LEFT JOIN"
    limit = max(1, min(int(sample_limit or 20), 200))

    raw_right_rows = table_count(connection, right_table_key) if normalized_filters else None
    left_mapping_fields = [item["leftField"] for item in mappings]
    right_mapping_fields = [item["rightField"] for item in mappings]
    left_rows, left_empty_key_rows, left_duplicate_groups = scoped_key_metrics(
        connection, left_table_key, left_mapping_fields, "lk",
    )
    scoped_right_rows, right_empty_key_rows, right_duplicate_groups = scoped_key_metrics(
        connection, right_table_key, right_mapping_fields, "rk",
        cte_sql=cte_sql, params=cte_params, source_sql="right_scoped",
    )
    if normalized_pre_aggregation:
        pre_aggregated_right_rows = int(connection.execute(
            f"{cte_sql}SELECT COUNT(*) FROM right_relation", cte_params,
        ).fetchone()[0] or 0)
    else:
        # Without pre-aggregation, right_relation only excludes empty keys.
        pre_aggregated_right_rows = scoped_right_rows - right_empty_key_rows
    # Count key frequencies before joining. Keeping the blank check on the
    # right input preserves unmatched left rows and permits an equality hash
    # join even for passthrough validation (which must count raw duplicates).
    key_fields = list(dict.fromkeys(right_mapping_fields))
    source = "right_scoped" if passthrough_measures else "right_relation"
    projected = ", ".join(qualified("v", name) for name in key_fields)
    valid = non_empty_key_condition("v", key_fields)
    count_column = "__matches"
    while count_column.lower() in {name.lower() for name in key_fields}:
        count_column += "_"
    frequencies = qualified("r", count_column)
    counts = connection.execute(
        f"""{cte_sql}
        SELECT COUNT({frequencies}), COALESCE(SUM({frequencies}), 0)
        FROM {quote_identifier(left_table_key)} AS l
        LEFT JOIN (SELECT {projected}, COUNT(*) AS {quote_identifier(count_column)}
                   FROM {source} AS v WHERE {valid} GROUP BY {projected}) AS r
          ON {relation_condition_sql}
        """, cte_params,
    ).fetchone()
    matched_left_rows = int(counts[0])
    joined_rows = int(counts[1]) + (0 if join_type == "inner" else left_rows - matched_left_rows)

    left_sample_columns = list(dict.fromkeys(left_mapping_fields))
    right_sample_columns = list(dict.fromkeys([*right_mapping_fields, *aggregated_output_fields]))
    select_parts = [
        f"{qualified('l', column)} AS {quote_identifier('左表.' + column)}"
        for column in left_sample_columns
    ]
    projected_measures = {m["outputField"]: m for m in (normalized_pre_aggregation or {}).get("measures", [])}
    for column in right_sample_columns:
        measure = projected_measures.get(column)
        expression = right_measure_sql("r", key_fields[0], measure) if measure else qualified("r", column)
        select_parts.append(f"{expression} AS {quote_identifier('右表.' + column)}")
    rows = connection.execute(
        f"""{cte_sql}
        SELECT {", ".join(select_parts)}
        FROM {quote_identifier(left_table_key)} AS l
        {sql_join_type} right_relation AS r
          ON {relation_condition_sql}
        LIMIT ?
        """,
        (*cte_params, limit),
    ).fetchall()

    baseline_rows = left_rows if join_type != "inner" else matched_left_rows
    reconciliation: list[dict[str, Any]] = []
    measures = [item for item in (normalized_pre_aggregation or {}).get("measures", []) if item["aggregation"] in {"sum", "count"}]
    totals_by_scope = []
    if measures:
        def totals(alias, source_sql, raw=False):
            expressions = [
                "COUNT(*)" if raw and item["aggregation"] == "count"
                else f"COALESCE(SUM({numeric_expr(alias, item['field'] if raw else item['outputField'])}), 0)"
                for item in measures
            ]
            return [float(value or 0) for value in connection.execute(
                f"{cte_sql}SELECT {', '.join(expressions)} {source_sql}", cte_params,
            ).fetchone()]

        totals_by_scope = [
            totals("rs", "FROM right_scoped AS rs", raw=True),
            totals("rs", f"FROM right_scoped AS rs WHERE {non_empty_key_condition('rs', right_mapping_fields)}", raw=True),
            totals("rr", "FROM right_relation AS rr"),
            totals("rr", f"FROM right_relation AS rr WHERE EXISTS (SELECT 1 FROM {quote_identifier(left_table_key)} AS l "
                   f"WHERE {build_relation_condition(mappings, 'l', 'rr', right_keys_non_empty=True)})"),
        ]
        _, attribution = _right_attribution_stats(
            connection, cte_sql, cte_params, left_table_key, mappings,
            [item["outputField"] for item in measures], sql_join_type,
        )
        totals_by_scope.append(attribution)
    for measure, source_total, matchable_source_total, pre_aggregated_total, matched_right_total, joined in zip(measures, *totals_by_scope):
        joined_total, duplicate_groups, duplicate_total = joined
        reconciliation.append({
            "field": measure["field"],
            "aggregation": measure["aggregation"],
            "sourceTotal": source_total,
            "matchableSourceTotal": matchable_source_total,
            "preAggregatedTotal": pre_aggregated_total,
            "matchedRightTotal": matched_right_total,
            "joinedTotal": joined_total,
            "excludedEmptyKeyTotal": round(source_total - matchable_source_total, 6),
            "unmatchedRightTotal": round(pre_aggregated_total - matched_right_total, 6),
            "preAggregationDifference": round(pre_aggregated_total - matchable_source_total, 6),
            "joinedDifference": round(joined_total - matched_right_total, 6),
            "duplicateAttributionGroups": duplicate_groups,
            "duplicateAttributionTotal": duplicate_total,
        })

    return {
        "leftTableKey": left_table_key,
        "rightTableKey": right_table_key,
        "joinType": join_type,
        "fieldMappings": mappings,
        "metrics": {
            "leftRows": left_rows,
            "rightRows": scoped_right_rows if raw_right_rows is None else raw_right_rows,
            "scopedRightRows": scoped_right_rows,
            "preAggregatedRightRows": pre_aggregated_right_rows,
            "matchedLeftRows": matched_left_rows,
            "unmatchedLeftRows": max(0, left_rows - matched_left_rows),
            "joinedRows": joined_rows,
            "matchRate": matched_left_rows / left_rows if left_rows else 0,
            "leftEmptyKeyRows": left_empty_key_rows,
            "rightEmptyKeyRows": right_empty_key_rows,
            "leftDuplicateKeyGroups": left_duplicate_groups,
            "rightDuplicateKeyGroups": right_duplicate_groups,
            "passthroughMeasureCount": passthrough_measures,
            "passthroughDuplicateMatchedKeyGroups": passthrough_conflicts,
            "rowInflationRate": joined_rows / baseline_rows if baseline_rows else 0,
            "refundReconciliation": reconciliation,
        },
        "columns": [*["左表." + column for column in left_sample_columns], *["右表." + column for column in right_sample_columns]],
        "rows": [row_to_dict(row) for row in rows],
        "sqlShape": {
            "leftTableKey": left_table_key,
            "rightTableKey": right_table_key,
            "joinType": join_type,
            "relationFilters": normalized_filters,
            "preAggregation": normalized_pre_aggregation,
            "limit": limit,
        },
    }


def relationship_validation_issues(metrics: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    left_rows = int(metrics.get("leftRows", 0) or 0)
    matched_left_rows = int(metrics.get("matchedLeftRows", 0) or 0)
    if left_rows <= 0:
        issues.append("左表暂无可验证记录，不能将关系标记为已验证")
    elif matched_left_rows <= 0:
        issues.append("关联字段没有匹配到任何左表记录，请检查字段类型、格式或关联键")
    passthrough_conflicts = int(metrics.get("passthroughDuplicateMatchedKeyGroups", 0) or 0)
    if passthrough_conflicts:
        issues.append(
            f"“不计算（唯一匹配）”发现 {passthrough_conflicts} 组右表关联键匹配多行，"
            "请补充关联键或改用聚合"
        )
    inflation_rate = metrics.get("rowInflationRate", 1)
    # A ratio of integer counts needs no monetary tolerance. One extra row
    # among a million still means that a target row received multiple matches.
    if not is_finite_relationship_metric(inflation_rate):
        issues.append("关系验证指标 rowInflationRate 必须是有限数值")
    elif not passthrough_conflicts and inflation_rate > 1:
        issues.append(f"关联后行数膨胀率为 {inflation_rate}")
    issues.extend(relationship_reconciliation_issues(metrics))
    return issues


def relationship_reconciliation_issues(metrics: dict[str, Any]) -> list[str]:
    """Validate both persisted reconciliation formats, including offsetting duplicate groups."""
    rows = metrics.get("refundReconciliation", [])
    if not isinstance(rows, list):
        return ["关系验证对账项格式错误"]
    issues: list[str] = []
    reconciliation_failures = []
    duplicates = []
    for item in rows:
        if not isinstance(item, dict):
            return ["关系验证对账项格式错误"]
        field = str(item.get("field") or "")
        differences = (item.get("preAggregationDifference", 0), item.get("joinedDifference", 0))
        if item.get("ok") is False or any(
            not is_finite_relationship_metric(value) or abs(value) > 0.000001 for value in differences
        ):
            reconciliation_failures.append(field)
        groups = item.get("duplicateAttributionGroups", 0)
        if type(groups) is not int or groups < 0:
            return ["关系验证对账重复归因组数错误"]
        if groups:
            duplicates.append(f"{field}（{groups} 组键）")
    if reconciliation_failures:
        issues.append("指标安全对账存在差额：" + "、".join(reconciliation_failures))
    if duplicates:
        issues.append("右表指标重复归因：" + "、".join(duplicates) + "，请补充关联键或先汇总左表")
    return issues


def build_relationship_query(
    connection: sqlite3.Connection,
    left_table_key: str,
    right_table_key: str,
    field_mappings: list[dict[str, Any]],
    group_fields: list[dict[str, Any]] | None = None,
    measure: dict[str, Any] | None = None,
    aggregation: str = "count",
    join_type: str = "left",
    filters: list[dict[str, Any]] | None = None,
    limit: int = 50,
    sort_by: str = "metric",
    sort_direction: str = "desc",
    relation_filters: list[dict[str, Any]] | None = None,
    pre_aggregation: dict[str, Any] | None = None,
    minimum_group_count: int = 0,
) -> dict[str, Any]:
    if join_type not in VALID_RELATION_JOIN_TYPES:
        raise ValueError(f"不支持的关系类型：{join_type}")
    if aggregation not in VALID_RELATION_AGGREGATIONS:
        raise ValueError(f"不支持的聚合方式：{aggregation}")
    if sort_by not in {"metric", "dimension"}:
        raise ValueError(f"不支持的排序依据：{sort_by}")
    if sort_direction not in {"asc", "desc"}:
        raise ValueError(f"不支持的排序方向：{sort_direction}")
    if not table_exists(connection, left_table_key):
        raise ValueError(f"左侧数据源不存在：{left_table_key}")
    if not table_exists(connection, right_table_key):
        raise ValueError(f"右侧数据源不存在：{right_table_key}")

    left_columns = table_columns(connection, left_table_key)
    right_columns = table_columns(connection, right_table_key)
    mappings = normalize_relationship_mappings(field_mappings, left_columns, right_columns)
    normalized_relation_filters = normalize_relation_filters(relation_filters, left_columns, right_columns)
    if any(item["side"] != "right" for item in normalized_relation_filters):
        raise ValueError("关系级限定条件当前只支持右表")
    normalized_pre_aggregation = normalize_pre_aggregation(pre_aggregation, mappings, right_columns)
    require_pre_aggregation_field_types(connection, right_table_key, normalized_pre_aggregation)
    cte_sql, cte_params, aggregated_output_fields = build_right_relation_cte(
        right_table_key, mappings, normalized_relation_filters, normalized_pre_aggregation,
    )
    passthrough_conflicts = passthrough_unique_match_conflicts(
        connection,
        left_table_key,
        right_table_key,
        mappings,
        normalized_relation_filters,
        normalized_pre_aggregation,
        cte_sql=cte_sql,
        cte_params=cte_params,
    )
    if passthrough_conflicts:
        raise ValueError(
            f"“不计算（唯一匹配）”发现 {passthrough_conflicts} 组右表关联键匹配多行，"
            "连接会使左表行数膨胀；请补充关联键或改用聚合"
        )
    condition_sql = build_relation_condition(mappings, right_keys_non_empty=True)
    sql_join_type = "JOIN" if join_type == "inner" else "LEFT JOIN"
    safe_limit = max(1, min(int(limit or 50), 10000))
    safe_minimum_group_count = max(0, min(int(minimum_group_count or 0), 1_000_000))

    query_right_columns = right_columns + aggregated_output_fields
    normalized_groups = [
        normalize_query_field(item, left_columns, query_right_columns, "分组字段")
        for item in (group_fields or [])
    ]
    if normalized_pre_aggregation:
        right_available = set(normalized_pre_aggregation["groupFields"]) | set(aggregated_output_fields)
        unavailable_groups = [item["field"] for item in normalized_groups if item["side"] == "right" and item["field"] not in right_available]
        if unavailable_groups:
            raise ValueError(f"右表预聚合后不可按这些字段分组：{'、'.join(unavailable_groups)}")
    select_parts = []
    group_expressions = []
    for item in normalized_groups:
        expression = qualified(item["alias"], item["field"])
        if normalized_pre_aggregation and item["side"] == "right":
            projection = _projected_measure(normalized_pre_aggregation, item["field"])
            if projection:
                expression = right_measure_sql("r", mappings[0]["rightField"], projection)
        expression = group_value_sql(expression)
        group_expressions.append(expression)
        select_parts.append(f"{expression} AS {quote_identifier(item['outputName'])}")
    group_sql = " GROUP BY " + ", ".join(group_expressions) if group_expressions else ""
    if safe_minimum_group_count and not normalized_groups:
        raise ValueError("最小分组样本数只能用于带分组字段的查询")
    having_sql = " HAVING COUNT(*) >= ?" if safe_minimum_group_count else ""
    where_sql, filter_params, applied_filters = build_relationship_filter_sql(
        filters, left_columns, query_right_columns, normalized_pre_aggregation,
    )
    join_scope = f"{sql_join_type} right_relation AS r ON {condition_sql}{where_sql}"
    input_rows = table_count(connection, left_table_key)

    normalized_measure = None
    if aggregation == "match-rate":
        if join_type != "left":
            raise ValueError("匹配率只能使用左连接，以当前筛选范围的左表记录为分母")
        match_field = mappings[0]["rightField"]
        match_expression = qualified("r", match_field)
        metric_sql = f"CAST(COUNT({match_expression}) AS DOUBLE) / NULLIF(COUNT(*), 0)"
        metric_name = "匹配率"
    elif aggregation == "count":
        metric_sql = "COUNT(*)"
        metric_name = "记录数"
    else:
        if not measure:
            raise ValueError(f"{aggregation} 聚合需要指定指标字段")
        normalized_measure = normalize_query_field(measure, left_columns, query_right_columns, "指标字段")
        measure_spec = None
        if normalized_pre_aggregation and normalized_measure["side"] == "right":
            measure_spec = _projected_measure(normalized_pre_aggregation, normalized_measure["field"])
            if not measure_spec:
                raise ValueError(f"右表指标未包含在关系预聚合中：{normalized_measure['field']}")
            normalized_measure["sqlField"] = measure_spec["outputField"]
        if aggregation in _NUMERIC_AGGREGATE_SQL_FUNCTIONS and not (
            measure_spec and measure_spec["aggregation"] != "none"
        ):
            measure_table_key = left_table_key if normalized_measure["side"] == "left" else right_table_key
            source_field = measure_spec["field"] if measure_spec else normalized_measure["field"]
            capability = relationship_field_calculation_capability(
                connection,
                measure_table_key,
                source_field,
            )
            if not capability["numeric"]:
                raise ValueError(
                    f"指标字段“{source_field}”是{capability['typeLabel']}，{capability['reason']}；"
                    f"不能执行 {aggregation}，可改用计数、去重计数或作为分组字段"
                )
        metric_name = f"{aggregation}_{normalized_measure['outputName']}"
        metric_column = (
            right_measure_sql("r", mappings[0]["rightField"], measure_spec) if measure_spec
            else qualified(normalized_measure["alias"], normalized_measure["field"])
        )
        if aggregation == "count-distinct":
            metric_sql = f"COUNT(DISTINCT {metric_column})"
        else:
            metric_sql = f"{_NUMERIC_AGGREGATE_SQL_FUNCTIONS[aggregation]}({numeric_sql(metric_column)})"
    if aggregation == "sum" and normalized_measure and normalized_measure["side"] == "right":
        field = normalized_measure.get("sqlField", normalized_measure["field"])
        filtered_rows, attribution = _right_attribution_stats(
            connection, cte_sql, [*cte_params, *filter_params], left_table_key, mappings, [field],
            sql_join_type, where_sql=where_sql,
            raw_right_columns=right_columns if not normalized_pre_aggregation else None,
        )
        _, duplicate_groups, _ = attribution[0]
        if duplicate_groups:
            raise ValueError(
                f"右表指标“{field}”重复归因，{duplicate_groups} 个来源值被多次累计；"
                "请补充关联键、调整筛选或先汇总左表"
            )
    else:
        check_left_rows = aggregation in {"count", "match-rate"} or (
            aggregation in {"sum", "avg"} and normalized_measure is not None and normalized_measure["side"] == "left"
        )
        # An unfiltered left join retains every input row. Inner joins and post-join
        # filters can hide extra matches by dropping other rows, so count survivors.
        left_source = quote_identifier(left_table_key)
        distinct_sql = ""
        if check_left_rows and (join_type == "inner" or where_sql):
            left_source, ordinal = _numbered_source(left_source, left_columns)
            distinct_sql = f", COUNT(DISTINCT {qualified('l', ordinal)})"
        counts = connection.execute(
            f"{cte_sql}SELECT COUNT(*){distinct_sql} FROM {left_source} AS l {join_scope}",
            (*cte_params, *filter_params),
        ).fetchone()
        filtered_rows = int(counts[0])
        left_rows = int(counts[1]) if distinct_sql else input_rows
        if check_left_rows and filtered_rows > left_rows:
            label = f"左表指标“{normalized_measure['field']}”" if normalized_measure else metric_name
            raise ValueError(
                f"当前筛选下，右表重复匹配导致左表多计 {filtered_rows - left_rows} 行，无法计算{label}。"
                "请补齐关联键、调整筛选或按完整关联键预聚合右表。"
            )
    select_parts.append(f"{metric_sql} AS {quote_identifier(metric_name)}")
    if aggregation == "match-rate":
        select_parts.extend([f'COUNT({match_expression}) AS "匹配行数"', 'COUNT(*) AS "分母行数"'])
    order_field = normalized_groups[0]["outputName"] if sort_by == "dimension" and normalized_groups else metric_name
    order_sql = f" ORDER BY {quote_identifier(order_field)} {sort_direction.upper()}"
    sql = (
        f"{cte_sql}SELECT {', '.join(select_parts)} "
        f"FROM {quote_identifier(left_table_key)} AS l "
        f"{join_scope}{group_sql}{having_sql}{order_sql} LIMIT ?"
    )
    having_params = (safe_minimum_group_count,) if safe_minimum_group_count else ()
    rows = connection.execute(sql, (*cte_params, *filter_params, *having_params, safe_limit)).fetchall()
    columns = [item["outputName"] for item in normalized_groups] + [metric_name]
    if aggregation == "match-rate":
        columns.extend(["匹配行数", "分母行数"])
    return {
        "leftTableKey": left_table_key,
        "rightTableKey": right_table_key,
        "joinType": join_type,
        "fieldMappings": mappings,
        "groups": [{"side": item["side"], "field": item["field"], "outputName": item["outputName"]} for item in normalized_groups],
        "measure": (
            {
                "side": normalized_measure["side"],
                "field": normalized_measure["field"],
                "outputName": normalized_measure["outputName"],
            }
            if normalized_measure
            else None
        ),
        "aggregation": aggregation,
        "minimumGroupCount": safe_minimum_group_count,
        "filters": applied_filters,
        "relationFilters": normalized_relation_filters,
        "preAggregation": normalized_pre_aggregation,
        "sortBy": sort_by,
        "sortDirection": sort_direction,
        "metricName": metric_name,
        "columns": columns,
        "rows": [row_to_dict(row) for row in rows],
        "inputRows": input_rows,
        "filteredRows": filtered_rows,
        "sqlShape": {
            "leftTableKey": left_table_key,
            "rightTableKey": right_table_key,
            "joinType": join_type,
            "groups": [item["outputName"] for item in normalized_groups],
            **({"denominatorScope": "post-join-filtered-left" if applied_filters else "all-left",
                "rightFilterAfterJoin": any(item["side"] == "right" for item in applied_filters)}
               if aggregation == "match-rate" else {}),
            "measure": normalized_measure["outputName"] if normalized_measure else "",
            "aggregation": aggregation,
            "filters": applied_filters,
            "relationFilters": normalized_relation_filters,
            "preAggregation": normalized_pre_aggregation,
            "minimumGroupCount": safe_minimum_group_count,
            "limit": safe_limit,
        },
    }

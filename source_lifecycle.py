from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from functools import cached_property
from typing import Any, Literal, Mapping

from dashboard_schema import read_dashboard_config_catalog_rows, read_dashboard_config_row, update_dashboard_config_json
from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from bi_metadata import dump_json, prune_stale_ai_metadata
from connector_sync import CONNECTOR_TABLE
from product_hardening import AUDIT_EVENT_TABLE, AuditRequestConflict, record_audit_event
from relationship_tools import RELATIONSHIP_REFERENCE_TABLES
from stored_json import (
    contains_any_json_string,
    decode_coerced_json_or_default,
    decode_json_object_or_empty,
    decode_json_or_default,
    decode_nonnull_json_or_default,
)
from sqlite_helpers import quote_identifier, table_count, table_exists
from field_equivalence_store import source_changed as equivalence_source_changed
from trade_history_store import source_deleted as delete_trade_evidence
from workspace_database import database_table_info
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    IMPORT_POLICY_TABLE,
    METRIC_TABLE,
    NAV_TABLE,
    RELATION_TABLE,
    SEMANTIC_FIELD_TABLE,
    TABLE_FIELD_TABLE,
    TABLE_VIEW_TABLE,
    TALENT_MAP_TABLE,
)


class SourceLifecycleError(Exception):
    code = "SOURCE_LIFECYCLE_ERROR"
    http_status = 400

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = dict(details or {})


class SystemReferenceSourceDeleteForbidden(SourceLifecycleError):
    code = "SYSTEM_REFERENCE_SOURCE_DELETE_FORBIDDEN"
    http_status = 409


class SourceCleanupNotFound(SourceLifecycleError):
    code = "SOURCE_CLEANUP_NOT_FOUND"
    http_status = 404


class SourceCleanupBlocked(SourceLifecycleError):
    code = "SOURCE_CLEANUP_BLOCKED"
    http_status = 409


class SourceCleanupPlanStale(SourceLifecycleError):
    code = "SOURCE_CLEANUP_PLAN_STALE"
    http_status = 409


class SourceCleanupTransactionActive(SourceLifecycleError):
    code = "SOURCE_CLEANUP_TRANSACTION_ACTIVE"
    http_status = 409


class SourceCleanupRequestConflict(SourceLifecycleError):
    code = "SOURCE_CLEANUP_REQUEST_CONFLICT"
    http_status = 409


def _source_data_facts(connection: sqlite3.Connection, table_key: str) -> tuple[int, int, str]:
    table_info = database_table_info(connection, table_key)
    columns = [column.name for column in table_info]
    digest = hashlib.sha256()
    digest.update(compact_sorted_json(columns).encode("utf-8"))
    if not columns:
        # An attached catalog can resolve the table without supplying local columns.
        return table_count(connection, table_key), 0, digest.hexdigest()
    primary_keys = [column.name for column in table_info if column.primary_key]
    order_sql = ", ".join(quote_identifier(column) for column in primary_keys) if primary_keys else "rowid"
    selected = ", ".join(quote_identifier(column) for column in columns)
    cursor = connection.execute(
        f"SELECT {selected} FROM {quote_identifier(table_key)} ORDER BY {order_sql}"
    )
    row_count = 0
    while rows := cursor.fetchmany(1000):
        row_count += len(rows)
        for row in rows:
            values = [
                {"blob": bytes(value).hex()} if isinstance(value, (bytes, bytearray, memoryview)) else value
                for value in row
            ]
            digest.update(compact_sorted_json(values).encode("utf-8"))
            digest.update(b"\n")
    return row_count, sum(column != "id" for column in columns), digest.hexdigest()


def assert_source_not_system_reference(table_key: str) -> None:
    if str(table_key or "") in RELATIONSHIP_REFERENCE_TABLES:
        raise SystemReferenceSourceDeleteForbidden(
            f"系统引用表不能通过普通数据源删除：{table_key}",
            {"tableKey": table_key},
        )


def _save_dashboard_without_default(
    connection: sqlite3.Connection, dashboard_key: str, state: dict[str, Any], timestamp: str,
) -> None:
    state.pop("defaultTableKey", None)
    update_dashboard_config_json(connection, dashboard_key, dump_json(state), timestamp)


def _clear_legacy_dashboard_defaults(
    connection: sqlite3.Connection, dashboard_keys: list[str] | None, timestamp: str,
) -> None:
    if dashboard_keys is None:
        for row in read_dashboard_config_catalog_rows(connection, order_by_id=False):
            try:
                state = json.loads(row["配置JSON"] or "{}")
            except json.JSONDecodeError:
                continue
            if isinstance(state, dict) and "defaultTableKey" in state:
                state.setdefault("schemaVersion", 1)
                _save_dashboard_without_default(connection, row["配置键"], state, timestamp)
        return

    for dashboard_key in dashboard_keys:
        row = read_dashboard_config_row(connection, dashboard_key)
        if not row:
            continue
        state = decode_nonnull_json_or_default(row["配置JSON"], {})
        if not isinstance(state, dict):
            state = {}
        state["schemaVersion"] = 1
        _save_dashboard_without_default(connection, dashboard_key, state, timestamp)


def delete_table_source(
    connection: sqlite3.Connection,
    module_key: str,
    table_key: str,
    *,
    planned_dashboard_keys: list[str] | None,
) -> None:
    """Delete a table source and its references under the caller's audited transaction.

    A CLI plan supplies the affected dashboard keys. For the existing HTTP
    action, None clears every legacy default while preserving stored versions.
    """
    assert_source_not_system_reference(table_key)
    timestamp = datetime.now().isoformat(timespec="seconds")

    connection.execute(f'DROP TABLE IF EXISTS {quote_identifier(table_key)}')
    if table_exists(connection, TABLE_VIEW_TABLE):
        connection.execute(
            f'DELETE FROM {quote_identifier(TABLE_VIEW_TABLE)} WHERE "模块键" = ? OR "数据表键" = ?',
            (module_key, table_key),
        )
    if table_exists(connection, TABLE_FIELD_TABLE):
        connection.execute(
            f'DELETE FROM {quote_identifier(TABLE_FIELD_TABLE)} WHERE "数据表键" = ?',
            (table_key,),
        )
    if table_exists(connection, IMPORT_POLICY_TABLE):
        connection.execute(
            f'DELETE FROM {quote_identifier(IMPORT_POLICY_TABLE)} WHERE "数据表键" = ?',
            (table_key,),
        )
    if table_exists(connection, RELATION_TABLE):
        connection.execute(
            f'DELETE FROM {quote_identifier(RELATION_TABLE)} WHERE "左数据表键" = ? OR "右数据表键" = ?',
            (table_key, table_key),
        )
    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        connection.execute(
            f'DELETE FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "数据源键" = ?',
            (table_key,),
        )
    if table_exists(connection, DASHBOARD_CONFIG_TABLE):
        _clear_legacy_dashboard_defaults(connection, planned_dashboard_keys, timestamp)
    connection.execute(
        f'DELETE FROM {quote_identifier(NAV_TABLE)} WHERE "模块键" = ? AND "模块类型" = ?',
        (module_key, "table"),
    )
    prune_stale_ai_metadata(connection)
    invalidate_deleted_source_evidence(connection, table_key)


def read_source_delete_audit_replay(
    connection: sqlite3.Connection,
    *,
    request_key: str,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
    source: Literal["cli", "frontend"],
    source_ref: str,
) -> dict[str, str] | None:
    """Read the committed receipt when the source is gone and the audit table exists."""
    row = connection.execute(
        f'''
        SELECT "事件键", "操作者", "角色", "来源", "对象类型", "对象键", "动作", "状态", "详情JSON"
        FROM {quote_identifier(AUDIT_EVENT_TABLE)}
        WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ?
        LIMIT 1
        ''',
        (user_workspace_key, workspace_key, request_key),
    ).fetchone()
    if row is None:
        return None

    raw_details = str(row["详情JSON"] or "{}")
    details = (
        decode_json_or_default(raw_details, {}) if source == "cli"
        else decode_json_object_or_empty(raw_details)
    )
    object_key = str(row["对象键"] or "")
    source_matches = isinstance(details, dict) and (
        str(details.get("sourceRef") or "") == source_ref == object_key
        if source == "cli"
        else str(details.get("moduleKey") or "") == source_ref and str(details.get("tableKey") or "") == object_key
    )
    stored_intent = tuple(str(row[key] or "") for key in ("操作者", "角色", "来源", "对象类型", "动作"))
    if (
        stored_intent != (actor, role, source, "source", "delete")
        or str(row["状态"] or "") not in {"ok", "success"}
        or not source_matches
    ):
        raise AuditRequestConflict("requestKey 已用于不同的审计意图")
    return {
        "eventKey": str(row["事件键"] or ""),
        "objectKey": object_key,
        "recoverySnapshotKey": str(details.get("recoverySnapshotKey") or ""),
        "recoverySnapshotDigest": str(details.get("recoverySnapshotDigest") or ""),
    }


def invalidate_deleted_source_evidence(connection: sqlite3.Connection, table_key: str) -> None:
    """Run in the deletion transaction before the source key can be reused."""
    equivalence_source_changed(connection, {"tableKey": table_key, "action": "delete", "jobKey": uuid.uuid4().hex})
    delete_trade_evidence(connection, table_key)


def _source_module(connection: sqlite3.Connection, module_ref: str) -> dict[str, Any]:
    if not table_exists(connection, NAV_TABLE):
        raise SourceCleanupNotFound(f"未找到数据源：{module_ref}", {"moduleKey": module_ref})
    row = connection.execute(
        f"""
        SELECT "模块键", "模块名称", "模块类型", "数据表键"
        FROM {quote_identifier(NAV_TABLE)}
        WHERE "模块类型" = 'table'
          AND ("模块键" = ? OR "数据表键" = ?)
        ORDER BY "id" LIMIT 1
        """,
        (module_ref, module_ref),
    ).fetchone()
    if not row or not str(row["数据表键"] or ""):
        raise SourceCleanupNotFound(f"未找到数据源：{module_ref}", {"moduleKey": module_ref})
    return {
        "moduleKey": str(row["模块键"]),
        "name": str(row["模块名称"]),
        "tableKey": str(row["数据表键"]),
    }


def _relationship_rows(connection: sqlite3.Connection, table_key: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    disposable: list[dict[str, Any]] = []
    blockers: list[dict[str, Any]] = []
    if not table_exists(connection, RELATION_TABLE):
        return disposable, blockers
    rows = connection.execute(
        f"""
        SELECT "关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON"
        FROM {quote_identifier(RELATION_TABLE)}
        WHERE "左数据表键" = ? OR "右数据表键" = ?
        ORDER BY "排序", "id"
        """,
        (table_key, table_key),
    ).fetchall()
    for row in rows:
        left = str(row["左数据表键"] or "")
        right = str(row["右数据表键"] or "")
        mappings = decode_coerced_json_or_default(row["字段映射JSON"], [])
        is_talent = False
        if isinstance(mappings, list) and len(mappings) == 1 and isinstance(mappings[0], dict):
            mapping = mappings[0]
            is_talent = (
                left == table_key
                and right == TALENT_MAP_TABLE
                and str(mapping.get("rightField") or "") == "达人ID"
            ) or (
                right == table_key
                and left == TALENT_MAP_TABLE
                and str(mapping.get("leftField") or "") == "达人ID"
            )
        item = {
            "relationKey": str(row["关系键"] or ""),
            "name": str(row["关系名称"] or ""),
            "leftTableKey": left,
            "rightTableKey": right,
        }
        (disposable if is_talent else blockers).append(item)
    return disposable, blockers


def _simple_rows(
    connection: sqlite3.Connection,
    table_name: str,
    select_sql: str,
    where_sql: str,
    params: tuple[Any, ...],
) -> list[dict[str, Any]]:
    if not table_exists(connection, table_name):
        return []
    return [dict(row) for row in connection.execute(
        f"SELECT {select_sql} FROM {quote_identifier(table_name)} WHERE {where_sql}",
        params,
    ).fetchall()]


class _CleanupReferences:
    """Reuse the source-independent references while building a batch of plans."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    @cached_property
    def widgets(self) -> list[tuple[str, str, str, str, Any]]:
        if not table_exists(self.connection, DASHBOARD_WIDGET_TABLE):
            return []
        rows = self.connection.execute(
            f'SELECT "仪表盘键", "模块键", "标题", "数据源键", "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}'
        ).fetchall()
        return [
            (str(row["仪表盘键"] or "default"), str(row["模块键"] or ""), str(row["标题"] or ""),
             str(row["数据源键"] or ""), decode_coerced_json_or_default(row["配置JSON"], {}))
            for row in rows
        ]

    @cached_property
    def connectors(self) -> list[tuple[str, str, Any, Any]]:
        if not table_exists(self.connection, CONNECTOR_TABLE):
            return []
        rows = self.connection.execute(
            f'SELECT "连接器键", "连接器名称", "配置JSON", "调度JSON" FROM {quote_identifier(CONNECTOR_TABLE)}'
        ).fetchall()
        return [
            (str(row["连接器键"] or ""), str(row["连接器名称"] or ""),
             decode_coerced_json_or_default(row["配置JSON"], {}), decode_coerced_json_or_default(row["调度JSON"], {}))
            for row in rows
        ]

    @cached_property
    def dashboard_configs(self) -> list[tuple[str, Any]]:
        if not table_exists(self.connection, DASHBOARD_CONFIG_TABLE):
            return []
        return [(str(row["配置键"] or "default"), decode_coerced_json_or_default(row["配置JSON"], {}))
                for row in read_dashboard_config_catalog_rows(self.connection, order_by_id=False)]


def build_source_cleanup_plan(connection: sqlite3.Connection, module_ref: str) -> dict[str, Any]:
    return _build_source_cleanup_plan(connection, module_ref, _CleanupReferences(connection))


def _build_source_cleanup_plan(
    connection: sqlite3.Connection,
    module_ref: str,
    references: _CleanupReferences,
) -> dict[str, Any]:
    module = _source_module(connection, module_ref)
    table_key = module["tableKey"]
    assert_source_not_system_reference(table_key)
    views = _simple_rows(
        connection,
        TABLE_VIEW_TABLE,
        '"视图键" AS "viewKey", "视图名称" AS "name"',
        '"模块键" = ? OR "数据表键" = ?',
        (module["moduleKey"], table_key),
    )
    disposable_relations, blocking_relations = _relationship_rows(connection, table_key)
    calculated_fields = _simple_rows(
        connection,
        CALCULATED_FIELD_TABLE,
        '"字段键" AS "fieldKey", "字段名" AS "name", "公式文本" AS "formulaText"',
        '"数据表键" = ?',
        (table_key,),
    )
    metrics = _simple_rows(
        connection,
        METRIC_TABLE,
        '"指标键" AS "metricKey", "指标名称" AS "name", "指标类型" AS "metricType"',
        '"数据表键" = ?',
        (table_key,),
    )
    widget_targets = {
        table_key,
        *(str(item.get("viewKey") or "") for item in views),
        *(str(item.get("relationKey") or "") for item in disposable_relations + blocking_relations),
    }
    table_target = {table_key}
    widgets = [
        {"dashboardKey": dashboard_key, "moduleKey": module_key, "title": title}
        for dashboard_key, module_key, title, source_key, config in references.widgets
        if source_key == table_key or contains_any_json_string(config, widget_targets)
    ]
    dashboard_configs = [
        {"dashboardKey": dashboard_key}
        for dashboard_key, config in references.dashboard_configs if contains_any_json_string(config, table_target)
    ]
    blockers = {
        "views": views,
        "relationships": blocking_relations,
        "widgets": widgets,
        "dashboardConfigs": dashboard_configs,
        "calculatedFields": calculated_fields,
        "metrics": metrics,
        "connectors": [
            {"connectorKey": connector_key, "name": name}
            for connector_key, name, config, schedule in references.connectors
            if contains_any_json_string(config, table_target) or contains_any_json_string(schedule, table_target)
        ],
    }
    owned_metadata = {
        "fieldConfigs": len(_simple_rows(connection, TABLE_FIELD_TABLE, '"id"', '"数据表键" = ?', (table_key,))),
        "importPolicies": len(_simple_rows(connection, IMPORT_POLICY_TABLE, '"id"', '"数据表键" = ?', (table_key,))),
        "semantics": len(_simple_rows(connection, SEMANTIC_FIELD_TABLE, '"id"', '"数据表键" = ?', (table_key,))),
    }
    row_count, column_count, source_digest = _source_data_facts(connection, table_key)
    plan = {
        "source": {
            **module,
            "rows": row_count,
            "columns": column_count,
            "sourceDataDigest": source_digest,
        },
        "allowed": not any(blockers.values()),
        "blockers": blockers,
        "disposable": {"talentRelationships": disposable_relations},
        "ownedMetadata": owned_metadata,
    }
    plan["planDigest"] = sha256_compact_sorted_json(plan)
    return plan


def build_source_cleanup_candidates(
    connection: sqlite3.Connection,
    sources: list[str | Mapping[str, Any]],
) -> list[dict[str, Any]]:
    candidates = []
    seen: set[str] = set()
    references = _CleanupReferences(connection)
    for source in sources:
        module_ref = str(source if isinstance(source, str) else source.get("moduleKey") or source.get("tableKey") or "").strip()
        if not module_ref or module_ref in seen:
            continue
        seen.add(module_ref)
        try:
            plan = _build_source_cleanup_plan(connection, module_ref, references)
        except SourceLifecycleError:
            continue
        blocker_labels = {
            "views": "保存视图",
            "relationships": "其他关联关系",
            "widgets": "看板组件",
            "dashboardConfigs": "看板配置",
            "calculatedFields": "计算字段",
            "metrics": "指标定义",
            "connectors": "数据连接器",
        }
        public_blockers = [
            {
                "type": blocker_type,
                "label": blocker_labels.get(blocker_type, blocker_type),
                "detail": str(
                    item.get("name")
                    or item.get("title")
                    or item.get("moduleKey")
                    or item.get("dashboardKey")
                    or item.get("relationKey")
                    or item.get("fieldKey")
                    or item.get("metricKey")
                    or item.get("connectorKey")
                    or "存在依赖"
                ),
            }
            for blocker_type, items in plan["blockers"].items()
            for item in items
        ]
        candidates.append({
            "moduleKey": plan["source"]["moduleKey"],
            "tableKey": plan["source"]["tableKey"],
            "name": plan["source"]["name"],
            "planDigest": plan["planDigest"],
            "allowed": plan["allowed"],
            "blockers": public_blockers,
            "disposable": bool(plan["disposable"]["talentRelationships"]),
        })
    return candidates


def cleanup_source(
    connection: sqlite3.Connection,
    module_ref: str,
    expected_plan_digest: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
    source: str = "frontend",
    request_key: str = "",
    recovery_snapshot_key: str = "",
    recovery_snapshot_digest: str = "",
) -> dict[str, Any]:
    managed_context_transaction = bool(connection.managed_context_transaction)
    if connection.in_transaction and not managed_context_transaction:
        raise SourceCleanupTransactionActive("调用方已有未完成事务，数据源清理未执行")
    normalized_request_key = str(request_key or expected_plan_digest).strip()
    owns_transaction = not connection.in_transaction
    if owns_transaction:
        connection.execute("BEGIN TRANSACTION")
    try:
        existing_audit = None
        if normalized_request_key and table_exists(connection, AUDIT_EVENT_TABLE):
            existing_audit = connection.execute(
                f'SELECT "对象类型", "对象键", "动作", "详情JSON" FROM {quote_identifier(AUDIT_EVENT_TABLE)} '
                'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ? LIMIT 1',
                (user_workspace_key, workspace_key, normalized_request_key),
            ).fetchone()
        if existing_audit:
            details = decode_coerced_json_or_default(existing_audit["详情JSON"], {})
            same_intent = (
                str(existing_audit["对象类型"] or "") == "data-source"
                and str(existing_audit["动作"] or "") == "talent-sync-cleanup"
                and str(details.get("moduleKey") or "") == str(module_ref)
                and str(details.get("planDigest") or "") == str(expected_plan_digest)
            )
            if not same_intent:
                raise SourceCleanupRequestConflict("requestKey 已用于另一项数据源清理或审计操作")
            stored_snapshot = details.get("sourceSnapshot") if isinstance(details.get("sourceSnapshot"), dict) else {}
            deleted_source = dict(stored_snapshot) or {
                "moduleKey": str(details.get("moduleKey") or ""),
                "tableKey": str(details.get("tableKey") or existing_audit["对象键"] or ""),
                "name": str(details.get("name") or ""),
                "rows": int(details.get("rows") or 0),
            }
            if owns_transaction:
                connection.commit()
            return {
                "deletedSource": deleted_source,
                "sourceCleanup": {
                    "planDigest": str(details.get("planDigest") or ""),
                    "recoverySnapshotKey": str(details.get("recoverySnapshotKey") or ""),
                    "recoverySnapshotDigest": str(details.get("recoverySnapshotDigest") or ""),
                    "replayed": True,
                },
                "replayed": True,
            }
        plan = build_source_cleanup_plan(connection, module_ref)
        if not expected_plan_digest or plan["planDigest"] != expected_plan_digest:
            raise SourceCleanupPlanStale("数据源依赖已变化，请重新确认删除影响", {"deletePlan": plan})
        if not plan["allowed"]:
            raise SourceCleanupBlocked("数据源仍有下游依赖，不能安全删除", {"deletePlan": plan})
        module = plan["source"]
        table_key = module["tableKey"]
        module_key = module["moduleKey"]
        relation_keys = [item["relationKey"] for item in plan["disposable"]["talentRelationships"] if item["relationKey"]]
        if relation_keys and table_exists(connection, RELATION_TABLE):
            placeholders = ",".join("?" for _ in relation_keys)
            connection.execute(
                f'DELETE FROM {quote_identifier(RELATION_TABLE)} WHERE "关系键" IN ({placeholders})',
                relation_keys,
            )
        for table_name, where_sql, params in (
            (TABLE_FIELD_TABLE, '"数据表键" = ?', (table_key,)),
            (IMPORT_POLICY_TABLE, '"数据表键" = ?', (table_key,)),
            (SEMANTIC_FIELD_TABLE, '"数据表键" = ?', (table_key,)),
        ):
            if table_exists(connection, table_name):
                connection.execute(f"DELETE FROM {quote_identifier(table_name)} WHERE {where_sql}", params)
        invalidate_deleted_source_evidence(connection, table_key)
        connection.execute(f"DROP TABLE IF EXISTS {quote_identifier(table_key)}")
        connection.execute(
            f'DELETE FROM {quote_identifier(NAV_TABLE)} WHERE "模块键" = ? AND "模块类型" = ?',
            (module_key, "table"),
        )
        record_audit_event(
            connection,
            request_key=normalized_request_key,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            actor=actor,
            role=role,
            source=source,
            object_type="data-source",
            object_key=table_key,
            action="talent-sync-cleanup",
            status="success",
            details={
                "moduleKey": module_key,
                "tableKey": table_key,
                "name": module["name"],
                "rows": module["rows"],
                "sourceSnapshot": module,
                "disposedTalentRelationships": relation_keys,
                "planDigest": plan["planDigest"],
                **({"recoverySnapshotKey": recovery_snapshot_key} if recovery_snapshot_key else {}),
                **({"recoverySnapshotDigest": recovery_snapshot_digest} if recovery_snapshot_digest else {}),
            },
        )
        response = {
            "deletedSource": module,
            "sourceCleanup": {
                **plan,
                "recoverySnapshotKey": str(recovery_snapshot_key or ""),
                "recoverySnapshotDigest": str(recovery_snapshot_digest or ""),
            },
        }
        if owns_transaction:
            connection.commit()
    except Exception:
        if owns_transaction and connection.in_transaction:
            connection.rollback()
        raise
    return response

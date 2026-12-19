from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Generic, Mapping, TypeVar

from dashboard_schema import (
    delete_dashboard_widgets,
    insert_dashboard_widgets,
    read_dashboard_config_row,
    read_dashboard_snapshot_widget_rows,
    update_dashboard_config_json,
)
from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from llm_config_registry import GLOBAL_LLM_CONFIG_KEY, save_global_llm_config
from relationship_tools import (
    build_relationship_preview,
    ensure_relationship_table,
    load_relationships,
    relationship_validation_issues,
)
from asset_provenance import DOMAIN_ENHANCEMENT_SOURCE_COLUMN
from sqlite_helpers import quote_identifier
from workspace_database import (
    WorkspaceDatabaseConnection,
    add_database_column,
    database_table_columns,
    database_table_exists,
    engine_identity_column_sql,
    execute_insert_returning_id,
    list_database_indexes,
)

from workspace_paths import credential_database_path
from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE, RELATION_TABLE


DASHBOARD_VERSION_TABLE = "仪表盘版本"
RELATIONSHIP_VALIDATION_HISTORY_TABLE = "关系验证历史"
SYSTEM_EVENT_TABLE = "运行事件"
AUDIT_EVENT_TABLE = "操作审计"
DASHBOARD_RESTORE_AUDIT_VERSION_COLUMN = "看板恢复结果版本号"
DASHBOARD_SAVE_AUDIT_VERSION_COLUMN = "看板保存结果版本号"
_CONTROL_PLANE_SETTINGS_INTENT_COLUMN = "设置请求值摘要"
_AUDIT_UPGRADE_COLUMNS = {
    "事件键": "TEXT NOT NULL DEFAULT ''",
    "请求幂等键": "TEXT NOT NULL DEFAULT ''",
    "作用域幂等键": "TEXT",
    "更新时间": "TEXT NOT NULL DEFAULT ''",
}
_AUDIT_SCOPE_KEY_SQL = """CASE WHEN "请求幂等键" = '' THEN NULL ELSE "请求幂等键" END"""
_AUDIT_SCOPE_INDEX_COLUMNS = ("用户工作区键", "沙盒工作区键", "作用域幂等键")
_AUDIT_SCOPE_INDEX_NAME = "idx_audit_event_request_scope_unique"
_AUDIT_SCOPE_INDEX_TARGET = (
    f"ON {quote_identifier(AUDIT_EVENT_TABLE)} "
    f"({', '.join(quote_identifier(column) for column in _AUDIT_SCOPE_INDEX_COLUMNS)})"
)


_T = TypeVar("_T")


@dataclass(frozen=True)
class AuditEventSpec:
    user_workspace_key: str
    workspace_key: str
    actor: str
    role: str
    source: str
    object_type: str
    object_key: str
    action: str
    event_key: str = field(default_factory=lambda: f"audit-{uuid.uuid4().hex}")
    request_key: str = ""
    status: str = "success"
    details: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class AuditedMutationResult(Generic[_T]):
    value: _T | None
    audit_event_id: int
    event_key: str
    request_key: str
    replayed: bool
    result_version: int | None = None

    def receipt(self) -> dict[str, Any]:
        return public_audit_receipt(
            event_key=self.event_key,
            request_key=self.request_key,
            replayed=self.replayed,
        )


def public_audit_receipt(*, event_key: str, request_key: str, replayed: bool) -> dict[str, Any]:
    return {"eventKey": event_key, "requestKey": request_key, "replayed": replayed}


class AuditRequestConflict(ValueError):
    pass


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    return set(database_table_columns(connection, table_name))


def _ensure_columns(connection: sqlite3.Connection, table_name: str, columns: Mapping[str, str]) -> None:
    existing = _table_columns(connection, table_name)
    for column_name, definition in columns.items():
        if column_name not in existing:
            add_database_column(connection, table_name, column_name, definition)


def _audit_request_scope_index_ready(connection: sqlite3.Connection) -> bool:
    index = next(
        (
            item
            for item in list_database_indexes(connection, AUDIT_EVENT_TABLE)
            if item.name == _AUDIT_SCOPE_INDEX_NAME
        ),
        None,
    )
    return bool(index and index.unique and index.columns == _AUDIT_SCOPE_INDEX_COLUMNS)


def _audit_event_table_exists(connection: Any) -> bool:
    """Check audit readability without creating schema or opening a write transaction."""

    if isinstance(connection, sqlite3.Connection):
        return connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ? LIMIT 1",
            (AUDIT_EVENT_TABLE,),
        ).fetchone() is not None
    return database_table_exists(connection, AUDIT_EVENT_TABLE)


def _create_audit_event_table(
    connection: sqlite3.Connection | WorkspaceDatabaseConnection,
    identity_sql: str,
    *,
    include_scope_key: bool,
) -> None:
    scope_column = f'\n            "作用域幂等键" {_AUDIT_UPGRADE_COLUMNS["作用域幂等键"]},' if include_scope_key else ""
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(AUDIT_EVENT_TABLE)} (
            "id" {identity_sql},
            "事件键" {_AUDIT_UPGRADE_COLUMNS["事件键"]},
            "请求幂等键" {_AUDIT_UPGRADE_COLUMNS["请求幂等键"]},{scope_column}
            "用户工作区键" TEXT NOT NULL,
            "沙盒工作区键" TEXT NOT NULL,
            "操作者" TEXT NOT NULL,
            "角色" TEXT NOT NULL,
            "来源" TEXT NOT NULL,
            "对象类型" TEXT NOT NULL,
            "对象键" TEXT NOT NULL,
            "动作" TEXT NOT NULL,
            "状态" TEXT NOT NULL,
            "详情JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" {_AUDIT_UPGRADE_COLUMNS["更新时间"]}
        )
        """
    )


def _repair_legacy_audit_event_fields(connection: sqlite3.Connection | WorkspaceDatabaseConnection) -> None:
    missing_event_key = connection.execute(
        f'SELECT 1 FROM {quote_identifier(AUDIT_EVENT_TABLE)} WHERE "事件键" = \'\' LIMIT 1'
    ).fetchone()
    if missing_event_key:
        connection.execute(
            f"UPDATE {quote_identifier(AUDIT_EVENT_TABLE)} "
            'SET "事件键" = ? || CAST("id" AS TEXT) WHERE "事件键" = \'\'',
            ("legacy-",),
        )
    missing_updated_at = connection.execute(
        f'SELECT 1 FROM {quote_identifier(AUDIT_EVENT_TABLE)} WHERE "更新时间" = \'\' LIMIT 1'
    ).fetchone()
    if missing_updated_at:
        connection.execute(
            f"UPDATE {quote_identifier(AUDIT_EVENT_TABLE)} "
            'SET "更新时间" = "创建时间" WHERE "更新时间" = \'\''
        )


def _ensure_audit_lookup_indexes(connection: sqlite3.Connection | WorkspaceDatabaseConnection) -> None:
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_audit_event_scope_time ON "
        f"{quote_identifier(AUDIT_EVENT_TABLE)} (\"用户工作区键\", \"沙盒工作区键\", \"创建时间\" DESC)"
    )
    connection.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_event_event_key_unique ON "
        f"{quote_identifier(AUDIT_EVENT_TABLE)} (\"事件键\")"
    )


def ensure_product_hardening_tables(connection: sqlite3.Connection) -> None:
    dashboard_identity = engine_identity_column_sql(connection, DASHBOARD_VERSION_TABLE)
    relationship_identity = engine_identity_column_sql(connection, RELATIONSHIP_VALIDATION_HISTORY_TABLE)
    system_event_identity = engine_identity_column_sql(connection, SYSTEM_EVENT_TABLE)
    audit_identity = engine_identity_column_sql(connection, AUDIT_EVENT_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(DASHBOARD_VERSION_TABLE)} (
            "id" {dashboard_identity},
            "仪表盘键" TEXT NOT NULL,
            "版本号" INTEGER NOT NULL,
            "配置签名" TEXT NOT NULL,
            "配置快照JSON" TEXT NOT NULL,
            "来源" TEXT NOT NULL DEFAULT 'human',
            "操作者" TEXT NOT NULL DEFAULT 'local-owner',
            "操作记录键" TEXT NOT NULL DEFAULT '',
            "摘要" TEXT NOT NULL DEFAULT '',
            "创建时间" TEXT NOT NULL,
            "恢复元数据JSON" TEXT,
            UNIQUE("仪表盘键", "版本号")
        )
        """
    )
    # A NULL value means that provenance was never captured for this historical version.
    _ensure_columns(connection, DASHBOARD_VERSION_TABLE, {"恢复元数据JSON": "TEXT"})
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_dashboard_version_key_time ON {quote_identifier(DASHBOARD_VERSION_TABLE)} (\"仪表盘键\", \"创建时间\" DESC)"
    )
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(RELATIONSHIP_VALIDATION_HISTORY_TABLE)} (
            "id" {relationship_identity},
            "关系键" TEXT NOT NULL,
            "状态" TEXT NOT NULL,
            "触发方式" TEXT NOT NULL DEFAULT 'manual',
            "来源任务键" TEXT NOT NULL DEFAULT '',
            "验证JSON" TEXT NOT NULL,
            "创建时间" TEXT NOT NULL,
            "来源审计事件键" TEXT
        )
        """
    )
    _ensure_columns(connection, RELATIONSHIP_VALIDATION_HISTORY_TABLE, {"来源审计事件键": "TEXT"})
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_relation_validation_key_time ON {quote_identifier(RELATIONSHIP_VALIDATION_HISTORY_TABLE)} (\"关系键\", \"创建时间\" DESC)"
    )
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(SYSTEM_EVENT_TABLE)} (
            "id" {system_event_identity},
            "事件类型" TEXT NOT NULL,
            "状态" TEXT NOT NULL,
            "耗时毫秒" REAL NOT NULL DEFAULT 0,
            "对象类型" TEXT NOT NULL DEFAULT '',
            "对象键" TEXT NOT NULL DEFAULT '',
            "详情JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL
        )
        """
    )
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_runtime_event_type_time ON {quote_identifier(SYSTEM_EVENT_TABLE)} (\"事件类型\", \"创建时间\" DESC)"
    )
    _create_audit_event_table(connection, audit_identity, include_scope_key=False)
    _ensure_columns(
        connection,
        AUDIT_EVENT_TABLE,
        {
            **_AUDIT_UPGRADE_COLUMNS,
            DASHBOARD_RESTORE_AUDIT_VERSION_COLUMN: "BIGINT",
            DASHBOARD_SAVE_AUDIT_VERSION_COLUMN: "BIGINT",
        },
    )
    _repair_legacy_audit_event_fields(connection)
    _ensure_audit_lookup_indexes(connection)
    # SQLite partial indexes cannot be represented by DuckDB.  Keep the
    # public request key for receipts, while a nullable scope key carries the
    # cross-engine uniqueness contract: NULL means "no idempotency key" and
    # therefore permits multiple ordinary audit rows in both engines.
    request_scope_index_ready = _audit_request_scope_index_ready(connection)
    scope_key_mismatch = connection.execute(
        f"SELECT 1 FROM {quote_identifier(AUDIT_EVENT_TABLE)} "
        'WHERE "作用域幂等键" IS DISTINCT FROM '
        f'{_AUDIT_SCOPE_KEY_SQL} LIMIT 1'
    ).fetchone()
    if not request_scope_index_ready or scope_key_mismatch:
        connection.execute(f'DROP INDEX IF EXISTS "{_AUDIT_SCOPE_INDEX_NAME}"')
        connection.execute(
            f'UPDATE {quote_identifier(AUDIT_EVENT_TABLE)} '
            f'SET "作用域幂等键" = {_AUDIT_SCOPE_KEY_SQL} '
            'WHERE "作用域幂等键" IS DISTINCT FROM '
            f'{_AUDIT_SCOPE_KEY_SQL}'
        )
        connection.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_AUDIT_SCOPE_INDEX_NAME} {_AUDIT_SCOPE_INDEX_TARGET}"
        )


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): "***" if any(token in str(key).lower() for token in ("password", "token", "secret", "apikey", "api_key")) else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _sanitize_audit_details(value: Any, *, key_hint: str = "", depth: int = 0) -> Any:
    """Keep audit details reviewable without persisting secrets or raw business rows."""
    normalized_key = key_hint.lower().replace("_", "").replace("-", "")
    if any(token in normalized_key for token in ("password", "token", "secret", "apikey", "cookie", "authorization")):
        return "***"
    raw_row_key = any(token in normalized_key for token in (
        "rawrow", "businessrow", "records", "rowdata", "原始行", "业务行", "记录明细",
    ))
    if raw_row_key and isinstance(value, (dict, list, tuple)):
        return {
            "redacted": "raw-business-rows",
            "itemCount": len(value),
            "contentDigest": sha256_compact_sorted_json(_redact(value)),
        }
    if isinstance(value, Mapping):
        if depth >= 4:
            return {
                "redacted": "nested-details",
                "fieldCount": len(value),
                "contentDigest": sha256_compact_sorted_json(_redact(value)),
            }
        return {
            str(key): _sanitize_audit_details(item, key_hint=str(key), depth=depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        if any(isinstance(item, (Mapping, list, tuple)) for item in value):
            return {
                "redacted": "structured-list",
                "itemCount": len(value),
                "contentDigest": sha256_compact_sorted_json(_redact(value)),
            }
        return [_sanitize_audit_details(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, (bytes, bytearray, memoryview)):
        payload = bytes(value)
        return {
            "redacted": "binary",
            "bytes": len(payload),
            "contentDigest": hashlib.sha256(payload).hexdigest(),
        }
    if isinstance(value, str) and len(value) > 1000:
        return {
            "redacted": "long-text",
            "characters": len(value),
            "contentDigest": hashlib.sha256(value.encode("utf-8")).hexdigest(),
        }
    return value


def dashboard_snapshot(connection: sqlite3.Connection, dashboard_key: str) -> dict[str, Any]:
    config_row = read_dashboard_config_row(connection, dashboard_key)
    widgets = read_dashboard_snapshot_widget_rows(connection, dashboard_key)
    return {
        "dashboardKey": dashboard_key,
        "config": json.loads(config_row["配置JSON"] or "{}") if config_row else {},
        "widgets": [{key: row[key] for key in row.keys()} for row in widgets],
    }


def dashboard_diff_summary(before: dict[str, Any], after: dict[str, Any]) -> str:
    before_widgets = {str(item.get("模块键") or ""): item for item in before.get("widgets") or []}
    after_widgets = {str(item.get("模块键") or ""): item for item in after.get("widgets") or []}
    added = len(after_widgets.keys() - before_widgets.keys())
    removed = len(before_widgets.keys() - after_widgets.keys())
    changed = sum(1 for key in before_widgets.keys() & after_widgets.keys() if compact_sorted_json(before_widgets[key]) != compact_sorted_json(after_widgets[key]))
    before_filters = (before.get("config") or {}).get("filters") or []
    after_filters = (after.get("config") or {}).get("filters") or []
    parts = []
    if added: parts.append(f"新增 {added} 个组件")
    if removed: parts.append(f"删除 {removed} 个组件")
    if changed: parts.append(f"修改 {changed} 个组件")
    if compact_sorted_json(before_filters) != compact_sorted_json(after_filters): parts.append(f"筛选 {len(before_filters)}→{len(after_filters)} 条")
    return "、".join(parts) or "看板配置更新"


def _dashboard_identity(connection: sqlite3.Connection, dashboard_key: str) -> dict[str, Any] | None:
    dashboard = connection.execute(
        f'SELECT * FROM "{DASHBOARD_CONFIG_TABLE}" WHERE "配置键" = ?', (dashboard_key,),
    ).fetchone()
    if not dashboard:
        return None
    return {
        "dashboardId": dashboard["id"] if "id" in dashboard.keys() else None,
        "createdAt": dashboard["创建时间"],
        "dashboardSource": dashboard[DOMAIN_ENHANCEMENT_SOURCE_COLUMN]
        if DOMAIN_ENHANCEMENT_SOURCE_COLUMN in dashboard.keys() else None,
    }


def _dashboard_recovery_data(connection: sqlite3.Connection, dashboard_key: str) -> dict[str, Any]:
    # Keep the signed dashboard_snapshot shape unchanged for WebAgent confirmations and replay.
    identity = _dashboard_identity(connection, dashboard_key)
    if not identity:
        raise ValueError("目标看板不存在，无法保存或恢复版本")
    columns = _table_columns(connection, DASHBOARD_WIDGET_TABLE)
    source = quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN) if DOMAIN_ENHANCEMENT_SOURCE_COLUMN in columns else "NULL"
    widgets = connection.execute(
        f'SELECT "模块键", "创建时间", {source} FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "仪表盘键" = ?', (dashboard_key,),
    ).fetchall()
    return {
        "schemaVersion": 1,
        **identity,
        "widgetSources": {row[0]: row[2] for row in widgets},
        "widgetCreatedAt": {row[0]: row[1] for row in widgets},
    }


def _recovery_digest(data: dict[str, Any], signature: str, version: int) -> str:
    return hashlib.sha256(compact_sorted_json([signature, version, data]).encode("utf-8")).hexdigest()


def _read_dashboard_recovery(row: sqlite3.Row) -> dict[str, Any] | None:
    if row["恢复元数据JSON"] is None:
        return None
    envelope = json.loads(row["恢复元数据JSON"])
    data = envelope.get("data") if isinstance(envelope, dict) else None
    if (not isinstance(data, dict) or data.get("schemaVersion") != 1
            or not isinstance(data.get("widgetSources"), dict)
            or not isinstance(data.get("widgetCreatedAt"), dict)
            or envelope.get("digest") != _recovery_digest(data, row["配置签名"], row["版本号"])):
        raise ValueError("看板版本恢复元数据校验失败")
    return data


def record_dashboard_version(
    connection: sqlite3.Connection,
    dashboard_key: str,
    *,
    source: str = "human",
    actor: str = "local-owner",
    action_log_key: str = "",
    summary: str = "",
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ensure_product_hardening_tables(connection)
    return _persist_dashboard_version_snapshot(
        connection, dashboard_key, snapshot or dashboard_snapshot(connection, dashboard_key),
        source=source, actor=actor, action_log_key=action_log_key, summary=summary,
    )


def _persist_dashboard_version_snapshot(
    connection: sqlite3.Connection,
    dashboard_key: str,
    snapshot: dict[str, Any],
    *,
    source: str,
    actor: str,
    action_log_key: str = "",
    summary: str = "",
) -> dict[str, Any]:
    recovery = _dashboard_recovery_data(connection, dashboard_key)
    if snapshot.get("dashboardKey") != dashboard_key or set(recovery["widgetSources"]) != {
        item["模块键"] for item in snapshot["widgets"]
    }:
        raise ValueError("看板快照与当前组件不一致")
    serialized = compact_sorted_json(snapshot)
    signature = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    previous = connection.execute(
        f'SELECT "版本号", "配置签名", "配置快照JSON", "恢复元数据JSON" FROM {quote_identifier(DASHBOARD_VERSION_TABLE)} '
        'WHERE "仪表盘键" = ? ORDER BY "版本号" DESC LIMIT 1',
        (dashboard_key,),
    ).fetchone()
    if previous and previous["配置签名"] == signature:
        try:
            stored = previous["配置快照JSON"]
            if stored != serialized and compact_sorted_json(json.loads(stored)) != serialized:
                raise ValueError("看板快照与签名不一致")
            existing = _read_dashboard_recovery(previous)
        except (TypeError, ValueError):
            # A damaged prior record must not prevent capturing a fresh, valid recovery point.
            existing = {}
        # An old confirmed baseline is already a version. Metadata adoption must
        # not add an extra AI version between that baseline and its widget delta.
        legacy_baseline = existing is None and source == "ai" and summary == "保存前快照"
        # A normal full save can recreate widget rows. Their timestamps alone are not edits.
        if legacy_baseline or (existing and all(
            existing.get(key) == value for key, value in recovery.items() if key != "widgetCreatedAt"
        )):
            return {"created": False, "dashboardKey": dashboard_key, "version": int(previous["版本号"]), "signature": signature}
    version = int(previous["版本号"] if previous else 0) + 1
    metadata = compact_sorted_json({"data": recovery, "digest": _recovery_digest(recovery, signature, version)})
    connection.execute(
        f'INSERT INTO {quote_identifier(DASHBOARD_VERSION_TABLE)} '
        '("仪表盘键", "版本号", "配置签名", "配置快照JSON", "恢复元数据JSON", "来源", "操作者", "操作记录键", "摘要", "创建时间") '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (dashboard_key, version, signature, serialized, metadata, source, actor, action_log_key, summary, now_text()),
    )
    return {"created": True, "dashboardKey": dashboard_key, "version": version, "signature": signature}


# Apply the same dashboard-instance test before limiting the history and before
# restoring by explicit id. Never renumber versions or alter their signed payloads.
_DASHBOARD_VERSION_SCOPE = """
    CASE WHEN "恢复元数据JSON" IS NULL THEN
        COALESCE(TRY_CAST("创建时间" AS TIMESTAMP) >= TRY_CAST(? AS TIMESTAMP), TRUE)
        AND (? IS NULL OR TRY_CAST("创建时间" AS TIMESTAMP) > ?)
    ELSE
        json_extract_string(TRY_CAST("恢复元数据JSON" AS JSON), '$.data.dashboardId') IS NOT DISTINCT FROM ?
        AND json_extract_string(TRY_CAST("恢复元数据JSON" AS JSON), '$.data.createdAt') IS NOT DISTINCT FROM ?
    END
"""


def _dashboard_version_scope_args(
    connection: sqlite3.Connection, dashboard_key: str, identity: dict[str, Any],
) -> tuple[Any, ...]:
    # Legacy snapshots have no row identity. A later creation or a scoped
    # successful deletion can still prove reuse, even within one second.
    scope = connection.descriptor
    deleted = None
    if _audit_event_table_exists(connection):
        deleted = connection.execute(
            f'SELECT MAX(TRY_CAST("创建时间" AS TIMESTAMP)) FROM {quote_identifier(AUDIT_EVENT_TABLE)} '
            'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "对象类型" = ? AND "对象键" = ? '
            'AND "动作" = ? AND "状态" IN (\'success\', \'ok\')',
            (scope.user_workspace_key, scope.workspace_key, "dashboard", dashboard_key, "delete"),
        ).fetchone()[0]
    row_id = identity["dashboardId"]
    return identity["createdAt"], deleted, deleted, str(row_id) if row_id is not None else None, identity["createdAt"]


def list_dashboard_versions(connection: sqlite3.Connection, dashboard_key: str, limit: int = 50) -> list[dict[str, Any]]:
    ensure_product_hardening_tables(connection)
    if not database_table_exists(connection, DASHBOARD_CONFIG_TABLE):
        return []
    identity = _dashboard_identity(connection, dashboard_key)
    if not identity:
        return []
    scope = _dashboard_version_scope_args(connection, dashboard_key, identity)
    rows = connection.execute(
        f'SELECT "id", "版本号", "配置签名", "来源", "操作者", "操作记录键", "摘要", "创建时间" '
        f'FROM {quote_identifier(DASHBOARD_VERSION_TABLE)} WHERE "仪表盘键" = ? AND ({_DASHBOARD_VERSION_SCOPE}) '
        'ORDER BY "版本号" DESC LIMIT ?',
        (dashboard_key, *scope, max(1, min(int(limit), 200))),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "version": row["版本号"],
            "signature": row["配置签名"],
            "source": row["来源"],
            "actor": row["操作者"],
            "actionLogKey": row["操作记录键"],
            "summary": row["摘要"],
            "createdAt": row["创建时间"],
        }
        for row in rows
    ]


def _validate_dashboard_restore(
    connection: sqlite3.Connection, dashboard_key: str, row: sqlite3.Row,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    if not row["当前看板"]:
        raise ValueError("该版本缺少有效的当前看板标识或属于已删除的同名看板，无法恢复")
    snapshot = json.loads(row["配置快照JSON"])
    if (not isinstance(snapshot, dict) or snapshot.get("dashboardKey") != dashboard_key
            or not isinstance(snapshot.get("config"), dict) or not isinstance(snapshot.get("widgets"), list)
            or hashlib.sha256(compact_sorted_json(snapshot).encode("utf-8")).hexdigest() != row["配置签名"]):
        raise ValueError("看板版本配置校验失败")
    widget_ids = set()
    for widget in snapshot["widgets"]:
        if (not isinstance(widget, dict) or not isinstance(widget.get("模块键"), str)
                or not widget["模块键"] or widget["模块键"] in widget_ids
                or not isinstance(widget.get("标题"), str) or not isinstance(widget.get("图表类型"), str)
                or not isinstance(widget.get("配置JSON"), str) or not isinstance(json.loads(widget["配置JSON"]), dict)):
            raise ValueError("看板版本的组件配置无效")
        widget_ids.add(widget["模块键"])
    if widget_ids:
        placeholders = ", ".join("?" for _ in widget_ids)
        conflict = connection.execute(
            f'SELECT 1 FROM "{DASHBOARD_WIDGET_TABLE}" WHERE "仪表盘键" <> ? AND "模块键" IN ({placeholders}) LIMIT 1',
            (dashboard_key, *widget_ids),
        ).fetchone()
        if conflict:
            raise ValueError("版本中的组件键已被其他看板使用，无法恢复")

    recovery = _read_dashboard_recovery(row)
    if recovery:
        if set(recovery["widgetSources"]) != widget_ids or set(recovery["widgetCreatedAt"]) != widget_ids:
            raise ValueError("看板版本与组件恢复元数据不一致")
    return snapshot, recovery


@dataclass(frozen=True)
class _DashboardRestorePlan:
    current: dict[str, Any]
    current_signature: str
    target: dict[str, Any]
    target_signature: str
    version: int
    has_recovery_metadata: bool
    dashboard_source: str | None
    dashboard_source_changed: bool
    has_widget_source: bool
    changed_sources: set[str]
    timestamp: str
    rows: list[tuple[Any, ...]]


def _prepare_dashboard_restore(
    connection: WorkspaceDatabaseConnection, dashboard_key: str, version_id: int,
) -> _DashboardRestorePlan:
    # Preview and execution share all validation, including databases that have
    # not yet opened a write connection to upgrade their history table.
    if type(version_id) is not int or version_id <= 0:
        raise ValueError("请选择一个有效的看板版本")
    columns = _table_columns(connection, DASHBOARD_VERSION_TABLE)
    if not columns:
        raise ValueError("未找到该看板版本")
    metadata = '"恢复元数据JSON"' if "恢复元数据JSON" in columns else 'NULL AS "恢复元数据JSON"'
    live = _dashboard_recovery_data(connection, dashboard_key)
    scope = _dashboard_version_scope_args(connection, dashboard_key, live)
    row = connection.execute(
        f'SELECT *, ({_DASHBOARD_VERSION_SCOPE}) AS "当前看板", '
        f'(SELECT MAX("版本号") FROM {quote_identifier(DASHBOARD_VERSION_TABLE)} WHERE "仪表盘键" = ?) AS "最新版本号" FROM ('
        f'SELECT "配置快照JSON", "配置签名", "版本号", "创建时间", {metadata} FROM {quote_identifier(DASHBOARD_VERSION_TABLE)} '
        'WHERE "id" = ? AND "仪表盘键" = ?) AS target',
        (*scope, dashboard_key, version_id, dashboard_key),
    ).fetchone()
    if not row:
        raise ValueError("未找到该看板版本")
    snapshot, recovery = _validate_dashboard_restore(connection, dashboard_key, row)
    current = dashboard_snapshot(connection, dashboard_key)
    descriptor = connection.descriptor
    # Bind confirmation to both sides of this exact restore. Identical dashboard
    # snapshots can still represent different versions and different provenance.
    current_signature = hashlib.sha256(compact_sorted_json([
        descriptor.user_workspace_key, descriptor.workspace_key, current, live, row["最新版本号"],
        version_id, row["版本号"], row["配置签名"], recovery,
    ]).encode("utf-8")).hexdigest()
    current_widgets = {item["模块键"]: item for item in current["widgets"]}
    # For older versions, retain only provenance of an unchanged object. A
    # replacement card must not inherit a different card's enhancement package.
    dashboard_source = recovery["dashboardSource"] if recovery else None
    if recovery is None and current["config"] == snapshot["config"]:
        dashboard_source = live["dashboardSource"]
    has_source = DOMAIN_ENHANCEMENT_SOURCE_COLUMN in _table_columns(connection, DASHBOARD_CONFIG_TABLE)
    has_widget_source = DOMAIN_ENHANCEMENT_SOURCE_COLUMN in _table_columns(connection, DASHBOARD_WIDGET_TABLE)
    if not has_source and dashboard_source not in (None, "", "{}"):
        raise ValueError("当前看板缺少领域增强来源列，无法完整恢复")
    timestamp = now_text()
    rows = []
    changed_sources = set()
    for widget in snapshot["widgets"]:
        key = widget["模块键"]
        source = recovery["widgetSources"][key] if recovery else None
        created = recovery["widgetCreatedAt"][key] if recovery else None
        if current_widgets.get(key) == widget:
            if recovery is None:
                source = live["widgetSources"][key]
            created = created or live["widgetCreatedAt"][key]
        if not has_widget_source and source not in (None, "", "{}"):
            raise ValueError("当前组件缺少领域增强来源列，无法完整恢复")
        if key in current_widgets and (source or "{}") != (live["widgetSources"][key] or "{}"):
            changed_sources.add(key)
        values = (
            dashboard_key, key, widget["标题"], widget["图表类型"], widget.get("数据源键") or "",
            widget["配置JSON"], int(widget.get("启用", 1)), int(widget.get("排序", 0)),
            created or timestamp, timestamp,
        )
        rows.append((*values[:-2], source or "{}", *values[-2:]) if has_widget_source else values)
    return _DashboardRestorePlan(
        current=current, current_signature=current_signature, target=snapshot, target_signature=row["配置签名"],
        version=int(row["版本号"]), has_recovery_metadata=recovery is not None,
        dashboard_source=(dashboard_source or "{}") if has_source else None, has_widget_source=has_widget_source,
        dashboard_source_changed=(dashboard_source or "{}") != (live["dashboardSource"] or "{}"),
        changed_sources=changed_sources, timestamp=timestamp, rows=rows,
    )


def _dashboard_layout(snapshot: dict[str, Any]) -> tuple[Any, ...]:
    config = snapshot["config"]
    return (
        config.get("canvasWidthMode") or "stretch",
        config.get("layout"),
        [(item["模块键"], item["排序"], json.loads(item["配置JSON"]).get("layout")) for item in snapshot["widgets"]],
    )


def dashboard_restore_preview(
    connection: WorkspaceDatabaseConnection, dashboard_key: str, version_id: int,
) -> dict[str, Any]:
    """Compare the saved dashboard to the requested version without writing or migrating anything."""
    with connection.read_snapshot() if connection.read_only and not connection.in_transaction else nullcontext():
        plan = _prepare_dashboard_restore(connection, dashboard_key, version_id)
    before = {item["模块键"]: item for item in plan.current["widgets"]}
    after = {item["模块键"]: item for item in plan.target["widgets"]}
    added = [row["标题"] or key for key, row in after.items() if key not in before]
    removed = [row["标题"] or key for key, row in before.items() if key not in after]
    changed = [
        row["标题"] or key for key, row in after.items()
        if key in before and (row != before[key] or key in plan.changed_sources)
    ]
    current_config, target_config = plan.current["config"], plan.target["config"]
    current_filters = current_config.get("filters") or []
    target_filters = target_config.get("filters") or []
    shown = {"name", "filters", "layout", "canvasWidthMode"}
    current_settings = {key: value for key, value in current_config.items() if key not in shown}
    target_settings = {key: value for key, value in target_config.items() if key not in shown}
    return {
        "dashboardKey": dashboard_key, "versionId": int(version_id), "version": plan.version,
        "currentSignature": plan.current_signature,
        "matchesCurrent": (not plan.changed_sources and not plan.dashboard_source_changed
                           and compact_sorted_json(plan.current) == compact_sorted_json(plan.target)),
        "currentName": str(current_config.get("name") or ""), "targetName": str(target_config.get("name") or ""),
        "sourceChanged": plan.dashboard_source_changed, "settingsChanged": current_settings != target_settings,
        "added": added[:20], "removed": removed[:20], "changed": changed[:20],
        "addedCount": len(added), "removedCount": len(removed), "changedCount": len(changed),
        "currentCount": len(before), "targetCount": len(after),
        "currentFilterCount": len(current_filters), "targetFilterCount": len(target_filters),
        "filtersChanged": current_filters != target_filters,
        "layoutChanged": _dashboard_layout(plan.current) != _dashboard_layout(plan.target),
        "hasRecoveryMetadata": plan.has_recovery_metadata,
    }


def restore_dashboard_version(
    connection: WorkspaceDatabaseConnection, dashboard_key: str, version_id: int, *,
    actor: str = "local-owner", expected_current_signature: str | None = None,
) -> dict[str, Any]:
    plan = _prepare_dashboard_restore(connection, dashboard_key, version_id)
    if expected_current_signature is not None and expected_current_signature != plan.current_signature:
        raise ValueError("看板已更新，请重新查看恢复预览后再确认")
    ensure_product_hardening_tables(connection)
    _persist_dashboard_version_snapshot(
        connection, dashboard_key, plan.current, source="system", actor=actor, summary="恢复前自动快照",
    )
    delete_dashboard_widgets(connection, dashboard_key)
    if plan.rows:
        insert_dashboard_widgets(connection, plan.rows, with_provenance=plan.has_widget_source)
    update_dashboard_config_json(
        connection, dashboard_key, compact_sorted_json(plan.target["config"]), plan.timestamp,
        provenance_json=plan.dashboard_source,
    )
    restored = _persist_dashboard_version_snapshot(
        connection, dashboard_key, dashboard_snapshot(connection, dashboard_key),
        source="system", actor=actor, summary=f"恢复版本 v{plan.version}",
    )
    if restored["signature"] != plan.target_signature:
        raise ValueError("恢复后的看板与目标版本不一致")
    return {"restoredVersion": plan.version, "newVersion": restored.get("version"), "dashboardKey": dashboard_key}


def record_relationship_validation(
    connection: sqlite3.Connection,
    relation_key: str,
    validation: dict[str, Any],
    *,
    trigger: str = "manual",
    source_job_key: str = "",
    source_audit_event_key: str | None = None,
) -> dict[str, Any]:
    ensure_product_hardening_tables(connection)
    return _insert_relationship_validation(
        connection, relation_key, validation, trigger=trigger, source_job_key=source_job_key,
        source_audit_event_key=source_audit_event_key,
    )


def _insert_relationship_validation(
    connection: sqlite3.Connection,
    relation_key: str,
    validation: dict[str, Any],
    *,
    trigger: str,
    source_job_key: str,
    source_audit_event_key: str | None = None,
) -> dict[str, Any]:
    status = str(validation.get("status") or "draft")
    event_id = execute_insert_returning_id(
        connection,
        f'INSERT INTO {quote_identifier(RELATIONSHIP_VALIDATION_HISTORY_TABLE)} '
        '("关系键", "状态", "触发方式", "来源任务键", "验证JSON", "创建时间", "来源审计事件键") VALUES (?, ?, ?, ?, ?, ?, ?)',
        (relation_key, status, trigger, source_job_key, compact_sorted_json(validation), now_text(), source_audit_event_key),
    )
    return {"id": event_id, "relationKey": relation_key, "status": status}


def relationship_validation_receipt_for_audit(
    connection: sqlite3.Connection,
    relation_key: str,
    audit_event_key: str,
) -> dict[str, Any] | None:
    row = connection.execute(
        f'SELECT "id", "状态" FROM {quote_identifier(RELATIONSHIP_VALIDATION_HISTORY_TABLE)} '
        'WHERE "关系键" = ? AND "来源审计事件键" = ?',
        (relation_key, audit_event_key),
    ).fetchone()
    if row is not None:
        validation_id, status = row["id"], row["状态"]
    else:
        # Older saves did not bind the validation history row to their audit event.
        history = list_relationship_validation_history(connection, relation_key, limit=1)
        if not history:
            return None
        validation_id, status = history[0]["id"], history[0]["status"]
    return {"id": validation_id, "relationKey": relation_key, "status": status}


def list_relationship_validation_history(connection: sqlite3.Connection, relation_key: str = "", limit: int = 50) -> list[dict[str, Any]]:
    ensure_product_hardening_tables(connection)
    params: list[Any] = []
    where = ""
    if relation_key:
        where = 'WHERE "关系键" = ?'
        params.append(relation_key)
    params.append(max(1, min(int(limit), 200)))
    rows = connection.execute(
        f'SELECT "id", "关系键", "状态", "触发方式", "来源任务键", "验证JSON", "创建时间" '
        f'FROM {quote_identifier(RELATIONSHIP_VALIDATION_HISTORY_TABLE)} {where} ORDER BY "创建时间" DESC, "id" DESC LIMIT ?',
        tuple(params),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "relationKey": row["关系键"],
            "status": row["状态"],
            "trigger": row["触发方式"],
            "sourceJobKey": row["来源任务键"],
            "validation": json.loads(row["验证JSON"] or "{}"),
            "createdAt": row["创建时间"],
        }
        for row in rows
    ]


def record_system_event(
    connection: sqlite3.Connection,
    event_type: str,
    status: str,
    *,
    duration_ms: float = 0,
    object_type: str = "",
    object_key: str = "",
    details: dict[str, Any] | None = None,
) -> int:
    ensure_product_hardening_tables(connection)
    return _insert_system_event(
        connection, event_type, status, duration_ms=duration_ms, object_type=object_type,
        object_key=object_key, details=details,
    )


def _insert_system_event(
    connection: sqlite3.Connection,
    event_type: str,
    status: str,
    *,
    duration_ms: float = 0,
    object_type: str = "",
    object_key: str = "",
    details: dict[str, Any] | None = None,
) -> int:
    event_id = execute_insert_returning_id(
        connection,
        f'INSERT INTO {quote_identifier(SYSTEM_EVENT_TABLE)} '
        '("事件类型", "状态", "耗时毫秒", "对象类型", "对象键", "详情JSON", "创建时间") VALUES (?, ?, ?, ?, ?, ?, ?)',
        (event_type, status, float(duration_ms), object_type, object_key, compact_sorted_json(_redact(details or {})), now_text()),
    )
    return int(event_id)


def auto_revalidate_relationships(
    connection: sqlite3.Connection, table_key: str, source_job_key: str = "",
) -> list[dict[str, Any]]:
    """Refresh the saved scope, history, and event in the caller's import postprocess transaction."""
    receipts: list[dict[str, Any]] = []
    if not table_key:
        return receipts
    ensure_relationship_table(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    for relation in load_relationships(connection):
        if table_key not in {relation.get("leftTableKey"), relation.get("rightTableKey")}:
            continue
        try:
            preview = build_relationship_preview(
                connection,
                relation["leftTableKey"],
                relation["rightTableKey"],
                relation["fieldMappings"],
                join_type=relation["joinType"],
                sample_limit=5,
                relation_filters=relation.get("relationFilters") or [],
                pre_aggregation=relation.get("preAggregation"),
            )
            metrics = preview["metrics"]
            issues = relationship_validation_issues(metrics)
            validation = {
                "status": "draft" if issues else "validated",
                "validatedAt": timestamp,
                "metrics": metrics,
                "issues": issues,
                "trigger": "import",
            }
        except Exception as error:
            validation = {"status": "draft", "validatedAt": timestamp, "issues": [str(error)], "trigger": "import"}
        scope = {
            "relationFilters": relation.get("relationFilters") or [],
            "preAggregation": relation.get("preAggregation"),
            "validation": validation,
            "talentSync": relation.get("talentSync"),
        }
        connection.execute(
            f'UPDATE {quote_identifier(RELATION_TABLE)} SET "关系作用域JSON" = ?, "更新时间" = ? WHERE "关系键" = ?',
            (json.dumps(scope, ensure_ascii=False, separators=(",", ":")), timestamp, relation["relationKey"]),
        )
        if not receipts:
            ensure_product_hardening_tables(connection)
        receipt = _insert_relationship_validation(
            connection,
            relation["relationKey"],
            validation,
            trigger="import",
            source_job_key=source_job_key,
        )
        _insert_system_event(
            connection,
            "relationship-auto-validation",
            "success" if validation["status"] == "validated" else "failed",
            object_type="relationship",
            object_key=relation["relationKey"],
            details={"sourceTableKey": table_key, "issues": validation.get("issues") or []},
        )
        receipts.append({**receipt, "issues": validation.get("issues") or []})
    return receipts


def system_event_summary(connection: sqlite3.Connection, limit: int = 50) -> dict[str, Any]:
    ensure_product_hardening_tables(connection)
    rows = connection.execute(
        f'SELECT "id", "事件类型", "状态", "耗时毫秒", "对象类型", "对象键", "详情JSON", "创建时间" '
        f'FROM {quote_identifier(SYSTEM_EVENT_TABLE)} ORDER BY "创建时间" DESC, "id" DESC LIMIT ?',
        (max(1, min(int(limit), 200)),),
    ).fetchall()
    events = [
        {
            "id": row["id"],
            "type": row["事件类型"],
            "status": row["状态"],
            "durationMs": row["耗时毫秒"],
            "objectType": row["对象类型"],
            "objectKey": row["对象键"],
            "details": json.loads(row["详情JSON"] or "{}"),
            "createdAt": row["创建时间"],
        }
        for row in rows
    ]
    return {
        "total": len(events),
        "failed": sum(1 for event in events if event["status"] not in {"ok", "success"}),
        "slow": sum(1 for event in events if float(event["durationMs"] or 0) >= 1000),
        "byType": {
            event_type: sum(1 for event in events if event["type"] == event_type)
            for event_type in sorted({event["type"] for event in events})
        },
        "recent": events,
    }


def _normalize_audit_spec(spec: AuditEventSpec) -> AuditEventSpec:
    timestamp = str(spec.created_at or now_text())
    normalized = replace(
        spec,
        event_key=str(spec.event_key or f"audit-{uuid.uuid4().hex}").strip(),
        request_key=str(spec.request_key or "").strip(),
        user_workspace_key=str(spec.user_workspace_key or "").strip(),
        workspace_key=str(spec.workspace_key or "").strip(),
        actor=str(spec.actor or "").strip(),
        role=str(spec.role or "").strip(),
        source=str(spec.source or "").strip(),
        object_type=str(spec.object_type or "").strip(),
        object_key=str(spec.object_key or "").strip(),
        action=str(spec.action or "").strip(),
        status=str(spec.status or "").strip(),
        details=dict(spec.details or {}),
        created_at=timestamp,
        updated_at=str(spec.updated_at or timestamp),
    )
    required = {
        "eventKey": normalized.event_key,
        "userWorkspaceKey": normalized.user_workspace_key,
        "workspaceKey": normalized.workspace_key,
        "actor": normalized.actor,
        "role": normalized.role,
        "source": normalized.source,
        "objectType": normalized.object_type,
        "objectKey": normalized.object_key,
        "action": normalized.action,
        "status": normalized.status,
    }
    missing = [key for key, value in required.items() if not value]
    if missing:
        raise ValueError(f"审计事件缺少必填字段：{', '.join(missing)}")
    return normalized


_AUDIT_INTENT_COLUMNS = ("操作者", "角色", "来源", "对象类型", "对象键", "动作", "状态", "详情JSON")
_AUDIT_INTENT_SQL = ", ".join(quote_identifier(column) for column in _AUDIT_INTENT_COLUMNS)
_AUDIT_REQUEST_SQL = (
    f'SELECT "id", "事件键", {_AUDIT_INTENT_SQL} FROM {quote_identifier(AUDIT_EVENT_TABLE)} '
    'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "作用域幂等键" = ? LIMIT 1'
)


def _audit_insert_sql(*additional_columns: str) -> str:
    columns = (
        "事件键", "请求幂等键", "作用域幂等键", "用户工作区键", "沙盒工作区键", *_AUDIT_INTENT_COLUMNS,
        "创建时间", "更新时间", *additional_columns,
    )
    names = ", ".join(quote_identifier(column) for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    return f"INSERT INTO {quote_identifier(AUDIT_EVENT_TABLE)} ({names}) VALUES ({placeholders})"


_AUDIT_INSERT_SQL = _audit_insert_sql()
_CONTROL_PLANE_SETTINGS_AUDIT_INSERT_SQL = _audit_insert_sql(_CONTROL_PLANE_SETTINGS_INTENT_COLUMN)


def _audit_intent_values(spec: AuditEventSpec) -> tuple[str, ...]:
    return (
        spec.actor,
        spec.role,
        spec.source,
        spec.object_type,
        spec.object_key,
        spec.action,
        spec.status,
        compact_sorted_json(_sanitize_audit_details(dict(spec.details))),
    )


def _audit_insert_values(spec: AuditEventSpec) -> tuple[str | None, ...]:
    return (
        spec.event_key,
        spec.request_key,
        spec.request_key or None,
        spec.user_workspace_key,
        spec.workspace_key,
        *_audit_intent_values(spec),
        spec.created_at,
        spec.updated_at,
    )


def record_audit_event(
    connection: sqlite3.Connection,
    *,
    spec: AuditEventSpec | None = None,
    event_key: str = "",
    request_key: str = "",
    user_workspace_key: str = "",
    workspace_key: str = "",
    actor: str = "",
    role: str = "",
    source: str = "",
    object_type: str = "",
    object_key: str = "",
    action: str = "",
    status: str = "success",
    details: dict[str, Any] | None = None,
    created_at: str = "",
    updated_at: str = "",
) -> int:
    audit_spec = _normalize_audit_spec(spec or AuditEventSpec(
        event_key=event_key or f"audit-{uuid.uuid4().hex}",
        request_key=request_key,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        actor=actor,
        role=role,
        source=source,
        object_type=object_type,
        object_key=object_key,
        action=action,
        status=status,
        details=details or {},
        created_at=created_at,
        updated_at=updated_at,
    ))
    ensure_product_hardening_tables(connection)
    return _insert_audit_event(connection, spec=audit_spec)


def _insert_audit_event(connection: sqlite3.Connection, *, spec: AuditEventSpec) -> int:
    return int(execute_insert_returning_id(connection, _AUDIT_INSERT_SQL, _audit_insert_values(spec)))


def _ensure_control_plane_audit_table(connection: sqlite3.Connection) -> bool:
    """Ensure the SQLite audit schema and report whether it records settings intent."""

    if not isinstance(connection, sqlite3.Connection):
        raise TypeError("控制面审计只接受 workspace_registry.sqlite 的 SQLite 连接")
    _create_audit_event_table(connection, "INTEGER PRIMARY KEY AUTOINCREMENT", include_scope_key=True)
    existing_columns = {
        str(row[1])
        for row in connection.execute(
            f"PRAGMA table_info({quote_identifier(AUDIT_EVENT_TABLE)})"
        ).fetchall()
    }
    for column_name, declaration in _AUDIT_UPGRADE_COLUMNS.items():
        if column_name not in existing_columns:
            connection.execute(
                f"ALTER TABLE {quote_identifier(AUDIT_EVENT_TABLE)} "
                f"ADD COLUMN {quote_identifier(column_name)} {declaration}"
            )
    _repair_legacy_audit_event_fields(connection)
    scope_key_mismatch = connection.execute(
        f'SELECT 1 FROM {quote_identifier(AUDIT_EVENT_TABLE)} '
        'WHERE "作用域幂等键" IS NOT '
        f'({_AUDIT_SCOPE_KEY_SQL}) LIMIT 1'
    ).fetchone()
    if scope_key_mismatch:
        connection.execute(
            f'UPDATE {quote_identifier(AUDIT_EVENT_TABLE)} '
            f'SET "作用域幂等键" = {_AUDIT_SCOPE_KEY_SQL} '
            'WHERE "作用域幂等键" IS NOT '
            f'({_AUDIT_SCOPE_KEY_SQL})'
        )
    _ensure_audit_lookup_indexes(connection)
    scope_index = next(
        (
            row
            for row in connection.execute(
                f"PRAGMA index_list({quote_identifier(AUDIT_EVENT_TABLE)})"
            ).fetchall()
            if str(row[1]) == _AUDIT_SCOPE_INDEX_NAME
        ),
        None,
    )
    if scope_index is not None:
        scope_columns = tuple(
            str(row[2])
            for row in connection.execute(
                f'PRAGMA index_info("{_AUDIT_SCOPE_INDEX_NAME}")'
            ).fetchall()
        )
        if not bool(scope_index[2]) or scope_columns != _AUDIT_SCOPE_INDEX_COLUMNS:
            connection.execute(f'DROP INDEX "{_AUDIT_SCOPE_INDEX_NAME}"')
            scope_index = None
    if scope_index is None:
        connection.execute(
            f"CREATE UNIQUE INDEX {_AUDIT_SCOPE_INDEX_NAME} {_AUDIT_SCOPE_INDEX_TARGET}"
        )
    return _CONTROL_PLANE_SETTINGS_INTENT_COLUMN in existing_columns


def run_control_plane_audited_mutation(
    connection: sqlite3.Connection,
    spec: AuditEventSpec,
    mutation: Callable[[sqlite3.Connection], _T],
    *,
    settings_intent_digest: str | None = None,
) -> AuditedMutationResult[_T]:
    """Atomically mutate the SQLite control plane and append its scoped audit."""

    audit_spec = _normalize_audit_spec(spec)
    if not audit_spec.request_key:
        raise ValueError("控制面审计写入必须提供 requestKey")
    if audit_spec.status not in {"ok", "success"}:
        raise ValueError("控制面审计写入只在业务成功后记录 ok/success 状态")
    if not isinstance(connection, sqlite3.Connection):
        raise TypeError("控制面审计只接受 workspace_registry.sqlite 的 SQLite 连接")

    savepoint = f"control_plane_audit_{uuid.uuid4().hex}"
    connection.execute(f'SAVEPOINT "{savepoint}"')
    try:
        has_settings_intent = _ensure_control_plane_audit_table(connection)
        existing = connection.execute(
            _AUDIT_REQUEST_SQL,
            (audit_spec.user_workspace_key, audit_spec.workspace_key, audit_spec.request_key),
        ).fetchone()
        if existing:
            stored_intent = tuple(existing[index] for index in range(2, 2 + len(_AUDIT_INTENT_COLUMNS)))
            expected_intent = _audit_intent_values(audit_spec)
            if stored_intent != expected_intent:
                raise AuditRequestConflict("requestKey 已用于不同的审计意图")
            if settings_intent_digest is not None and has_settings_intent:
                stored_digest = connection.execute(
                    f'SELECT {quote_identifier(_CONTROL_PLANE_SETTINGS_INTENT_COLUMN)} '
                    f'FROM {quote_identifier(AUDIT_EVENT_TABLE)} WHERE "id" = ?',
                    (existing[0],),
                ).fetchone()[0]
                # Older rows have no recoverable setting values and keep their original replay rule.
                if stored_digest is not None and stored_digest != settings_intent_digest:
                    raise AuditRequestConflict("requestKey 已用于不同的审计意图")
            outcome = AuditedMutationResult(
                value=None,
                audit_event_id=int(existing[0]),
                event_key=str(existing[1]),
                request_key=audit_spec.request_key,
                replayed=True,
            )
        else:
            value = mutation(connection)
            if not connection.in_transaction:
                raise RuntimeError("控制面审计事务回调提前结束了事务")
            values = _audit_insert_values(audit_spec)
            if settings_intent_digest is None:
                cursor = connection.execute(_AUDIT_INSERT_SQL, values)
            else:
                if not has_settings_intent:
                    connection.execute(
                        f"ALTER TABLE {quote_identifier(AUDIT_EVENT_TABLE)} "
                        f"ADD COLUMN {quote_identifier(_CONTROL_PLANE_SETTINGS_INTENT_COLUMN)} TEXT"
                    )
                cursor = connection.execute(
                    _CONTROL_PLANE_SETTINGS_AUDIT_INSERT_SQL,
                    (*values, settings_intent_digest),
                )
            outcome = AuditedMutationResult(
                value=value,
                audit_event_id=int(cursor.lastrowid),
                event_key=audit_spec.event_key,
                request_key=audit_spec.request_key,
                replayed=False,
            )
        connection.execute(f'RELEASE SAVEPOINT "{savepoint}"')
        return outcome
    except BaseException:
        if connection.in_transaction:
            connection.execute(f'ROLLBACK TO SAVEPOINT "{savepoint}"')
            connection.execute(f'RELEASE SAVEPOINT "{savepoint}"')
        raise


def commit_audited_global_llm_config(
    project_root: Path,
    *,
    request_key: str,
    actor: str,
    role: str,
    source: str,
    api_key: str,
    model_variant: str,
    candidate: Mapping[str, Any],
    bind_tested_values: bool,
    connection_test_passed: bool,
) -> AuditedMutationResult[dict[str, Any]]:
    "Commit the registry model and its redacted, globally scoped audit."
    spec = AuditEventSpec(
        request_key=request_key,
        user_workspace_key="global",
        workspace_key="registry",
        actor=actor,
        role=role,
        source=source,
        object_type="llm-config",
        object_key=GLOBAL_LLM_CONFIG_KEY,
        action="save",
        details={
            "modelVariant": candidate["modelVariant"],
            "apiKeyUpdated": bool(api_key),
            "connectionTest": "passed" if connection_test_passed else "not-requested",
        },
    )
    with closing(sqlite3.connect(credential_database_path(project_root), timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        outcome = run_control_plane_audited_mutation(
            connection,
            spec,
            lambda target: save_global_llm_config(
                project_root, api_key=api_key, model_variant=model_variant,
                connection=target, tested_config=candidate if bind_tested_values else None,
            ),
        )
        connection.commit()
    return outcome


def run_audited_mutation(
    connection: sqlite3.Connection,
    spec: AuditEventSpec,
    mutation: Callable[[sqlite3.Connection], _T],
) -> AuditedMutationResult[_T]:
    """Run a mutation and success audit atomically; the callback must not manage transactions."""
    audit_spec = _normalize_audit_spec(spec)
    if not audit_spec.request_key:
        raise ValueError("同库审计写入必须提供 requestKey")
    if audit_spec.status not in {"ok", "success"}:
        raise ValueError("同库审计写入只在业务成功后记录 ok/success 状态")

    def execute_body() -> AuditedMutationResult[_T]:
        ensure_product_hardening_tables(connection)
        existing = connection.execute(
            _AUDIT_REQUEST_SQL,
            (audit_spec.user_workspace_key, audit_spec.workspace_key, audit_spec.request_key),
        ).fetchone()
        if existing:
            event_id = int(existing["id"])
            event_key = str(existing["事件键"])
            stored_intent = tuple(existing[key] for key in _AUDIT_INTENT_COLUMNS)
            expected_intent = _audit_intent_values(audit_spec)
            version = None
            # Older dashboard receipts stored a result version in details instead of a dedicated column.
            if stored_intent != expected_intent and audit_spec.object_type == "dashboard":
                details = json.loads(existing["详情JSON"])
                if isinstance(details, dict) and "resultVersion" in details and "resultVersion" not in audit_spec.details:
                    version = details.pop("resultVersion")
                    if type(version) is int and version > 0:
                        stored_intent = (*stored_intent[:-1], compact_sorted_json(details))
            if stored_intent != expected_intent:
                raise AuditRequestConflict("requestKey 已用于不同的审计意图")
            return AuditedMutationResult(
                value=None,
                audit_event_id=event_id,
                event_key=event_key,
                request_key=audit_spec.request_key,
                replayed=True,
                result_version=version,
            )

        value = mutation(connection)
        if not connection.in_transaction:
            raise RuntimeError("审计事务回调提前结束了事务；业务写入未提交审计")
        event_id = _insert_audit_event(connection, spec=audit_spec)
        return AuditedMutationResult(
            value=value,
            audit_event_id=event_id,
            event_key=audit_spec.event_key,
            request_key=audit_spec.request_key,
            replayed=False,
        )

    # DuckDB has no SAVEPOINT support. Keep business data and its success audit
    # in one explicit outer transaction and roll back that entire unit on error.
    if not connection.in_transaction:
        connection.execute("BEGIN TRANSACTION")
    try:
        return execute_body()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise


def dashboard_version_restore_receipt(
    connection: sqlite3.Connection,
    dashboard_key: str,
    version_id: int,
    *,
    new_version: int | None = None,
) -> dict[str, Any]:
    restored_row = connection.execute(
        f'SELECT "版本号" FROM {quote_identifier(DASHBOARD_VERSION_TABLE)} '
        'WHERE "id" = ? AND "仪表盘键" = ?',
        (version_id, dashboard_key),
    ).fetchone()
    if new_version is None:
        latest = list_dashboard_versions(connection, dashboard_key, limit=1)
        new_version = latest[0]["version"] if latest else None
    return {
        "restoredVersion": int(restored_row["版本号"]) if restored_row else None,
        "newVersion": new_version,
        "dashboardKey": dashboard_key,
    }


def dashboard_version_save_receipt(
    connection: sqlite3.Connection, dashboard_key: str, *, version: int | None = None,
) -> dict[str, Any] | None:
    if version is None:
        # Historical audit rows carry no version binding.
        latest = list_dashboard_versions(connection, dashboard_key, limit=1)
        row = latest[0] if latest else None
        if row is None:
            return None
        version, signature = row["version"], row["signature"]
    else:
        row = connection.execute(
            f'SELECT "配置签名" FROM {quote_identifier(DASHBOARD_VERSION_TABLE)} '
            'WHERE "仪表盘键" = ? AND "版本号" = ?',
            (dashboard_key, version),
        ).fetchone()
        if row is None:
            raise RuntimeError("看板保存幂等重放后无法恢复版本")
        signature = row["配置签名"]
    return {"created": False, "dashboardKey": dashboard_key, "version": int(version), "signature": str(signature)}


def _run_audited_dashboard_version(
    connection: sqlite3.Connection,
    spec: AuditEventSpec,
    mutation: Callable[[sqlite3.Connection], dict[str, Any]],
    *,
    version_column: str,
    result_key: str,
    replay_receipt: Callable[[AuditEventSpec, int], dict[str, Any] | None],
) -> AuditedMutationResult[dict[str, Any]]:
    normalized = _normalize_audit_spec(spec)
    outcome = run_audited_mutation(connection, normalized, mutation)
    table = quote_identifier(AUDIT_EVENT_TABLE)
    column = quote_identifier(version_column)
    audit_row_filter = 'WHERE "id" = ? AND "事件键" = ? AND "用户工作区键" = ? AND "沙盒工作区键" = ?'
    audit_row_parameters = (
        outcome.audit_event_id, outcome.event_key, normalized.user_workspace_key, normalized.workspace_key,
    )
    try:
        if outcome.value is None:
            row = connection.execute(
                f"SELECT {column} FROM {table} {audit_row_filter}", audit_row_parameters,
            ).fetchone()
        else:
            row = connection.execute(
                f"UPDATE {table} SET {column} = ? {audit_row_filter} RETURNING {column}",
                (outcome.value[result_key], *audit_row_parameters),
            ).fetchone()
        if row is None:
            action = "恢复" if version_column == DASHBOARD_RESTORE_AUDIT_VERSION_COLUMN else "保存"
            raise RuntimeError(f"未找到看板{action}的审计事件")
        version = row[version_column] if row[version_column] is not None else outcome.result_version
        if not outcome.replayed or version is None:
            return outcome
        return replace(outcome, value=replay_receipt(normalized, int(version)))
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise


def run_audited_dashboard_restore(
    connection: sqlite3.Connection,
    spec: AuditEventSpec,
    mutation: Callable[[sqlite3.Connection], dict[str, Any]],
) -> AuditedMutationResult[dict[str, Any]]:
    def replay(normalized: AuditEventSpec, version: int) -> dict[str, Any]:
        # The CLI can resolve a historical stored key by display name.
        return dashboard_version_restore_receipt(
            connection, spec.object_key, int(normalized.details["versionId"]), new_version=version,
        )

    return _run_audited_dashboard_version(
        connection, spec, mutation, version_column=DASHBOARD_RESTORE_AUDIT_VERSION_COLUMN,
        result_key="newVersion", replay_receipt=replay,
    )


def run_audited_dashboard_save(
    connection: sqlite3.Connection,
    spec: AuditEventSpec,
    mutation: Callable[[sqlite3.Connection], dict[str, Any]],
) -> AuditedMutationResult[dict[str, Any]]:
    return _run_audited_dashboard_version(
        connection, spec, mutation, version_column=DASHBOARD_SAVE_AUDIT_VERSION_COLUMN,
        result_key="version", replay_receipt=lambda normalized, version: dashboard_version_save_receipt(
            connection, normalized.object_key, version=version,
        ),
    )


def list_audit_events(
    connection: sqlite3.Connection,
    limit: int = 100,
    *,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
    include_registry_scope: bool = False,
    include_global_scope: bool = False,
    sort_by_event_key: bool = False,
) -> list[dict[str, Any]]:
    return _list_audit_events_from_ready_table(
        connection,
        limit,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        include_registry_scope=include_registry_scope,
        include_global_scope=include_global_scope,
        sort_by_event_key=sort_by_event_key,
    )


def list_control_plane_audit_events(
    connection: sqlite3.Connection,
    limit: int = 100,
    *,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
    include_registry_scope: bool = False,
    include_global_scope: bool = False,
    sort_by_event_key: bool = False,
) -> list[dict[str, Any]]:
    """Read audits from the SQLite credential/settings control plane only."""

    return _list_audit_events_from_ready_table(
        connection,
        limit,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        include_registry_scope=include_registry_scope,
        include_global_scope=include_global_scope,
        sort_by_event_key=sort_by_event_key,
    )


def _list_audit_events_from_ready_table(
    connection: Any,
    limit: int,
    *,
    user_workspace_key: str | None,
    workspace_key: str | None,
    include_registry_scope: bool,
    include_global_scope: bool,
    sort_by_event_key: bool,
) -> list[dict[str, Any]]:
    if not _audit_event_table_exists(connection):
        return []
    conditions: list[str] = []
    parameters: list[Any] = []
    if user_workspace_key is not None:
        if include_global_scope:
            conditions.append('("用户工作区键" = ? OR "用户工作区键" = \'global\')')
        else:
            conditions.append('"用户工作区键" = ?')
        parameters.append(str(user_workspace_key))
    if workspace_key is not None:
        if include_registry_scope:
            conditions.append('("沙盒工作区键" = ? OR "沙盒工作区键" = \'registry\')')
        else:
            conditions.append('"沙盒工作区键" = ?')
        parameters.append(str(workspace_key))
    where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    parameters.append(max(1, min(int(limit), 500)))
    # Order each bounded source as the CLI will merge it, using the indexed TEXT timestamp.
    order = (
        """"创建时间" COLLATE "binary" DESC,
              COALESCE(CAST("事件键" AS TEXT), '') COLLATE "binary" DESC, "id" DESC"""
        if sort_by_event_key else '"创建时间" DESC, "id" DESC'
    )
    rows = connection.execute(
        f'SELECT * FROM {quote_identifier(AUDIT_EVENT_TABLE)}{where_clause} ORDER BY {order} LIMIT ?',
        tuple(parameters),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "eventKey": row["事件键"],
            "requestKey": row["请求幂等键"],
            "userWorkspaceKey": row["用户工作区键"],
            "workspaceKey": row["沙盒工作区键"],
            "actor": row["操作者"],
            "role": row["角色"],
            "source": row["来源"],
            "objectType": row["对象类型"],
            "objectKey": row["对象键"],
            "action": row["动作"],
            "status": row["状态"],
            "details": json.loads(row["详情JSON"] or "{}"),
            "createdAt": row["创建时间"],
            "updatedAt": row["更新时间"],
        }
        for row in rows
    ]

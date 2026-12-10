"""Stored rows shared by portable workspace configuration exports and restores."""

from __future__ import annotations

import json
from typing import Any

from bi_metadata import (
    THEME_PALETTE_TABLE,
    USER_PREFERENCES_TABLE,
    ensure_asset_metadata_columns,
    ensure_theme_palette_table,
    ensure_user_preferences_table,
)
from calculated_fields import ensure_calculated_field_table
from connector_sync import CONNECTOR_TABLE, assert_connector_restore_allowed, ensure_connector_table
from dashboard_schema import ensure_dashboard_tables
from field_profiles import invalidate_field_profiles
from relationship_tools import ensure_relationship_table
from security_utils import redact_json_text, restore_redacted_config_values
from sqlite_helpers import quote_identifier, row_to_dict, table_columns, table_exists
from workspace_database import WorkspaceDatabaseConnection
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
)


CONFIG_SCHEMA_VERSION = 1
CONFIG_TABLES = (
    NAV_TABLE,
    TABLE_VIEW_TABLE,
    TABLE_FIELD_TABLE,
    IMPORT_POLICY_TABLE,
    CONNECTOR_TABLE,
    DASHBOARD_WIDGET_TABLE,
    DASHBOARD_CONFIG_TABLE,
    RELATION_TABLE,
    SEMANTIC_FIELD_TABLE,
    METRIC_TABLE,
    CALCULATED_FIELD_TABLE,
    USER_PREFERENCES_TABLE,
    THEME_PALETTE_TABLE,
)
_CONNECTOR_JSON_COLUMNS = ("配置JSON", "调度JSON")


class InvalidConfigPayload(ValueError):
    def __init__(self, message: str, table_name: str | None = None) -> None:
        super().__init__(message)
        self.table_name = table_name


class MissingConfigTableError(ValueError):
    def __init__(self, table_name: str) -> None:
        super().__init__(f"配置表不存在：{table_name}")
        self.table_name = table_name


def prepare_config_schema(connection: WorkspaceDatabaseConnection, *, ensure_dashboard_defaults: bool) -> None:
    """Prepare the shared tables and the dashboard entry point's additional defaults."""
    if ensure_dashboard_defaults:
        ensure_dashboard_tables(connection)
    ensure_relationship_table(connection)
    ensure_connector_table(connection)
    ensure_asset_metadata_columns(connection)
    ensure_user_preferences_table(connection)
    if ensure_dashboard_defaults:
        ensure_theme_palette_table(connection)
        ensure_calculated_field_table(connection)


def validated_config_tables(config: Any) -> dict[str, list[dict[str, Any]]]:
    tables = config.get("tables") if isinstance(config, dict) else None
    if not isinstance(tables, dict):
        raise InvalidConfigPayload("配置文件格式错误：缺少 tables")
    result: dict[str, list[dict[str, Any]]] = {}
    for table_name in CONFIG_TABLES:
        rows = tables.get(table_name, [])
        if not isinstance(rows, list):
            raise InvalidConfigPayload(f"配置表内容必须是数组：{table_name}", table_name)
        if not all(isinstance(row, dict) for row in rows):
            raise InvalidConfigPayload(f"配置表每一行必须是对象：{table_name}", table_name)
        result[table_name] = rows
    return result


def export_config_tables(connection: WorkspaceDatabaseConnection) -> dict[str, list[dict[str, Any]]]:
    tables: dict[str, list[dict[str, Any]]] = {}
    for table_name in CONFIG_TABLES:
        rows = (
            connection.execute(f"SELECT * FROM {quote_identifier(table_name)}").fetchall()
            if table_exists(connection, table_name)
            else []
        )
        payload = [row_to_dict(row) for row in rows]
        if table_name == CONNECTOR_TABLE:
            for row in payload:
                for column in _CONNECTOR_JSON_COLUMNS:
                    row[column] = redact_json_text(row.get(column))
        tables[table_name] = payload
    return tables


def _restore_connector_secrets(
    connection: WorkspaceDatabaseConnection,
    rows: list[dict[str, Any]],
    *,
    normalize_json_nulls: bool,
) -> list[dict[str, Any]]:
    if not rows:
        return rows
    existing_rows = connection.execute(
        f'SELECT "连接器键", "配置JSON", "调度JSON" FROM {quote_identifier(CONNECTOR_TABLE)}'
    ).fetchall()
    existing_by_key = {str(row["连接器键"] or ""): row_to_dict(row) for row in existing_rows}
    prepared: list[dict[str, Any]] = []
    for row in rows:
        next_row = dict(row)
        existing = existing_by_key.get(str(next_row.get("连接器键") or ""), {})
        for column in _CONNECTOR_JSON_COLUMNS:
            try:
                imported_payload = json.loads(str(next_row.get(column) or ""))
                existing_payload = json.loads(str(existing.get(column) or ""))
            except json.JSONDecodeError:
                continue
            if not normalize_json_nulls and (imported_payload is None or existing_payload is None):
                continue
            restored = restore_redacted_config_values(imported_payload, existing_payload)
            next_row[column] = json.dumps(restored, ensure_ascii=False, separators=(",", ":"))
        prepared.append(next_row)
    return prepared


def restore_config_table(
    connection: WorkspaceDatabaseConnection,
    table_name: str,
    rows: list[dict[str, Any]],
    *,
    normalize_connector_json_nulls: bool,
) -> int:
    """Replace a portable table within the caller's audited transaction.

    The CLI keeps the input JSON text when either side decodes to null.
    The HTTP restore serializes that JSON again.
    """
    if not table_exists(connection, table_name):
        raise MissingConfigTableError(table_name)
    if table_name == CONNECTOR_TABLE:
        rows = _restore_connector_secrets(connection, rows, normalize_json_nulls=normalize_connector_json_nulls)
        assert_connector_restore_allowed(connection, rows)
    connection.execute(f"DELETE FROM {quote_identifier(table_name)}")
    if not rows:
        return 0
    columns = table_columns(connection, table_name)
    insert_columns = [column for column in columns if any(column in row for row in rows)]
    if not insert_columns:
        return 0
    sql = (
        f"INSERT INTO {quote_identifier(table_name)} "
        f"({', '.join(quote_identifier(column) for column in insert_columns)}) "
        f"VALUES ({', '.join('?' for _ in insert_columns)})"
    )
    values = [[row.get(column) for column in insert_columns] for row in rows]
    connection.executemany(sql, values)
    return len(values)


def restore_config_tables(
    connection: WorkspaceDatabaseConnection,
    tables: dict[str, list[dict[str, Any]]],
    *,
    normalize_connector_json_nulls: bool,
) -> dict[str, int]:
    """Restore the allowlisted tables in schema order within the caller's transaction."""
    counts = {
        table_name: restore_config_table(
            connection, table_name, tables[table_name], normalize_connector_json_nulls=normalize_connector_json_nulls,
        )
        for table_name in CONFIG_TABLES
    }
    invalidate_field_profiles(connection)
    return counts

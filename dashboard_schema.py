from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from asset_provenance import DOMAIN_ENHANCEMENT_SOURCE_COLUMN, ensure_domain_enhancement_source_column
from bi_metadata import (
    asset_metadata_from_row,
    dump_json,
    ensure_ai_metadata_tables,
    ensure_asset_metadata_columns,
)
from stored_json import (
    decode_coerced_json_object_or_empty,
    decode_json_object_or_empty,
    decode_json_or_default,
    decode_nonnull_json_or_default,
)
from sqlite_helpers import quote_identifier, table_columns, table_exists
from workspace_database import add_database_column, engine_identity_column_sql
from workspace_schema import (
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    NAV_TABLE,
    PRODUCT_METADATA_TABLES,
)


_WIDGET_CONTENT_COLUMNS = ("模块键", "标题", "图表类型", "数据源键", "配置JSON", "启用", "排序")
_WIDGET_CONTENT_PROJECTION = ", ".join(quote_identifier(column) for column in _WIDGET_CONTENT_COLUMNS)


def _dashboard_widget_insert_sql(*extra_columns: str) -> str:
    columns = ("仪表盘键", *_WIDGET_CONTENT_COLUMNS, *extra_columns, "创建时间", "更新时间")
    column_sql = ", ".join(quote_identifier(column) for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    return f'INSERT INTO {quote_identifier(DASHBOARD_WIDGET_TABLE)} ({column_sql}) VALUES ({placeholders})'


_INSERT_WIDGET = _dashboard_widget_insert_sql()
_INSERT_WIDGET_WITH_PROVENANCE = _dashboard_widget_insert_sql(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)


def migrate_dashboard_component_source_config(connection: sqlite3.Connection) -> int:
    """Remove the retired dashboard-level source while preserving widget-owned sources."""
    if not table_exists(connection, DASHBOARD_CONFIG_TABLE):
        return 0
    rows = connection.execute(
        f'SELECT "配置键", "配置JSON" FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} '
        'WHERE "配置JSON" LIKE ?',
        ('%"defaultTableKey"%',),
    ).fetchall()
    timestamp = datetime.now().isoformat(timespec="seconds")
    updated = 0
    for row in rows:
        state = decode_nonnull_json_or_default(row[1], {})
        if not isinstance(state, dict) or "defaultTableKey" not in state:
            continue
        state.pop("defaultTableKey", None)
        update_dashboard_config_json(connection, row[0], dump_json(state), timestamp)
        updated += 1
    return updated


def _validate_rolling_days(days: int) -> None:
    if type(days) is not int or days not in (1, 7, 30):
        raise ValueError("滚动筛选只支持昨天、近 7 天或近 30 天")


def rolling_filter_value(days: int, today: date) -> str:
    _validate_rolling_days(days)
    return json.dumps([(today - timedelta(days=days)).isoformat(), (today - timedelta(days=1)).isoformat()],
                      separators=(",", ":"))


def validate_rolling_filters(connection, filters: list[dict]) -> None:
    # Existing versions keep their original concrete range. Its length must
    # match the rule, but it need not end on the day before this save.
    checked = set()
    for rule in filters:
        if "rollingDays" not in rule:
            continue
        table, field = rule.get("sourceTableKey"), rule.get("field")
        if (rule.get("origin") != "filter-center" or rule.get("operator") != "between"
                or not isinstance(table, str) or not table.strip() or not isinstance(field, str)):
            raise ValueError("滚动筛选须在筛选中心选择来源表、日期字段和“介于”条件")
        days = rule["rollingDays"]
        _validate_rolling_days(days)
        try:
            bounds = json.loads(rule.get("value"))
            if not isinstance(bounds, list) or len(bounds) != 2:
                raise ValueError
            start, end = map(date.fromisoformat, bounds)
            if bounds != [start.isoformat(), end.isoformat()] or (end - start).days != days - 1:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"请用 YYYY-MM-DD 选择连续 {days} 天的滚动日期区间") from None
        source = (table.strip(), field.strip())
        if source not in checked:
            _validate_rolling_source(connection, *source)
            checked.add(source)


def _validate_rolling_source(connection, table: str, field: str) -> None:
    # Match the table query engine's date dispatch, including explicit types on
    # calculated fields. An amount named refund_times must not become a date.
    from calculated_fields import list_calculated_fields
    from relationship_tools import is_date_like_field
    from table_query_tools import datetime_sql

    if (table in PRODUCT_METADATA_TABLES or not table_exists(connection, NAV_TABLE)
            or not connection.execute(
                f"""SELECT 1 FROM "{NAV_TABLE}" WHERE "模块类型"='table' AND "数据表键"=? LIMIT 1""", (table,),
            ).fetchone() or not table_exists(connection, table)):
        raise ValueError("滚动日期筛选的来源表已失效，请重新选择当前沙盒中的数据表")
    calculated = {item["name"]: item["valueType"] for item in list_calculated_fields(connection, table)}
    if calculated.get(field) == "date":
        return
    if field in calculated or not is_date_like_field(field) or field not in table_columns(connection, table):
        raise ValueError(f"“{field}”不是可用的日期字段，请选择日期列或已启用的日期附加字段")
    # Bound the input before filtering blanks so an empty table costs at most one sample.
    nonempty, valid = connection.execute(f"""
        SELECT COUNT(NULLIF(TRIM(CAST(v AS VARCHAR)), '')), COUNT({datetime_sql("v")})
        FROM (SELECT {quote_identifier(field)} AS v FROM main.{quote_identifier(table)} LIMIT 80) sample_rows
    """).fetchone()
    if nonempty and not valid:
        raise ValueError(f"“{field}”的非空样本无法解析为日期，请改选包含完整年月日的字段")


def ensure_dashboard_tables(connection: sqlite3.Connection) -> None:
    timestamp = datetime.now().isoformat(timespec="seconds")
    widget_identity = engine_identity_column_sql(connection, DASHBOARD_WIDGET_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(DASHBOARD_WIDGET_TABLE)} (
            "id" {widget_identity},
            "仪表盘键" TEXT NOT NULL DEFAULT 'default',
            "模块键" TEXT NOT NULL UNIQUE,
            "标题" TEXT NOT NULL,
            "图表类型" TEXT NOT NULL,
            "数据源键" TEXT NOT NULL,
            "配置JSON" TEXT NOT NULL,
            "启用" INTEGER NOT NULL DEFAULT 1,
            "排序" INTEGER NOT NULL DEFAULT 0,
            "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    columns = table_columns(connection, DASHBOARD_WIDGET_TABLE)
    if "仪表盘键" not in columns:
        add_database_column(
            connection,
            DASHBOARD_WIDGET_TABLE,
            "仪表盘键",
            "TEXT NOT NULL DEFAULT 'default'",
        )
    ensure_domain_enhancement_source_column(connection, DASHBOARD_WIDGET_TABLE, columns=columns)
    config_identity = engine_identity_column_sql(connection, DASHBOARD_CONFIG_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(DASHBOARD_CONFIG_TABLE)} (
            "id" {config_identity},
            "配置键" TEXT NOT NULL UNIQUE,
            "配置JSON" TEXT NOT NULL,
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    migrate_dashboard_component_source_config(connection)
    ensure_asset_metadata_columns(connection)
    row = read_dashboard_config_row(connection, "default")
    legacy_default_widgets_exist = bool(
        connection.execute(
            f"""
            SELECT 1
            FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}
            WHERE COALESCE("仪表盘键", 'default') = 'default'
            LIMIT 1
            """
        ).fetchone()
    )
    if row or legacy_default_widgets_exist:
        default_state = decode_coerced_json_object_or_empty(row[0]) if row else {}
        default_state.setdefault("schemaVersion", 1)
        default_state.setdefault("name", "默认仪表盘")
        default_state.setdefault("sort", 10)
        default_state.setdefault("filters", [])
        connection.execute(
            f"""
            INSERT INTO {quote_identifier(DASHBOARD_CONFIG_TABLE)}
            ("配置键", "配置JSON", "创建时间", "更新时间")
            VALUES ('default', ?, ?, ?)
            ON CONFLICT("配置键") DO UPDATE SET
                "配置JSON" = excluded."配置JSON"
            """,
            (json.dumps(default_state, ensure_ascii=False, separators=(",", ":")), timestamp, timestamp),
        )
    ensure_ai_metadata_tables(connection)


def dashboard_exists(connection: sqlite3.Connection, dashboard_key: str) -> bool:
    """Check the exact key without changing an existing dashboard config table."""
    return connection.execute(
        f'SELECT 1 FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} WHERE "配置键" = ?',
        (dashboard_key,),
    ).fetchone() is not None


def read_dashboard_config_row(
    connection: sqlite3.Connection, dashboard_key: str, *, with_provenance: bool = False,
) -> sqlite3.Row | None:
    """Read the exact stored JSON without decoding it or preparing the schema."""
    columns = '"配置JSON"'
    if with_provenance:
        columns += f', {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}'
    return connection.execute(
        f'SELECT {columns} FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} WHERE "配置键" = ?',
        (dashboard_key,),
    ).fetchone()


_DASHBOARD_CONFIG_CATALOG_SELECT = (
    f'SELECT "配置键", "配置JSON" FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)}'
)


def read_dashboard_config_catalog_rows(
    connection: sqlite3.Connection, *, order_by_id: bool = True,
) -> list[sqlite3.Row]:
    """Read raw configuration rows without preparing the schema."""
    order = ' ORDER BY "id"' if order_by_id else ""
    return connection.execute(_DASHBOARD_CONFIG_CATALOG_SELECT + order).fetchall()


def read_dashboard_config_catalog_rows_by_key(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    """Read raw rows in database key order, including from storage without an ID column."""
    if not table_exists(connection, DASHBOARD_CONFIG_TABLE):
        return []
    return connection.execute(_DASHBOARD_CONFIG_CATALOG_SELECT + ' ORDER BY "配置键"').fetchall()


def read_dashboard_catalog(
    connection: sqlite3.Connection, *, for_dashboard_payload: bool = False,
) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Project each stored board with its parsed state in persistent ID order."""
    columns = '"配置键", "配置JSON", "创建时间", "更新时间", "创建来源", "Agent可管理"'
    if for_dashboard_payload:
        columns += f', {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}'
    rows = connection.execute(
        f'SELECT {columns} FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} ORDER BY "id"',
    ).fetchall()
    for index, row in enumerate(rows):
        state = (
            decode_json_object_or_empty(row["配置JSON"]) if for_dashboard_payload
            else decode_json_or_default(row["配置JSON"], {})
        )
        if not isinstance(state, dict):
            state = {}
        dashboard_key = row["配置键"]
        if for_dashboard_payload:
            dashboard_key = dashboard_key or "default"
        item = {
            "key": dashboard_key,
            "name": state.get("name") or ("默认仪表盘" if dashboard_key == "default" else dashboard_key),
            "sort": int(state.get("sort") or ((index + 1) * 10)),
        }
        if for_dashboard_payload:
            canvas_mode = state.get("canvasWidthMode")
            item["canvasWidthMode"] = canvas_mode if canvas_mode in {"stretch", "center"} else "stretch"
        item.update({
            "filters": state["filters"] if isinstance(state.get("filters"), list) else [],
            "createdAt": row["创建时间"],
            "updatedAt": row["更新时间"],
            **asset_metadata_from_row(row),
        })
        yield item, state


def _dashboard_config_insert_sql(*metadata_columns: str) -> str:
    columns = ("配置键", "配置JSON", *metadata_columns, "创建时间", "更新时间")
    column_sql = ", ".join(quote_identifier(column) for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    return f'INSERT INTO {quote_identifier(DASHBOARD_CONFIG_TABLE)} ({column_sql}) VALUES ({placeholders})'


def insert_dashboard_config(
    connection: sqlite3.Connection,
    dashboard_key: str,
    config_json: str,
    timestamp: str,
    *,
    created_by: str,
    agent_managed: int,
    provenance_json: str | None = None,
) -> None:
    """Create a new dashboard. Omitted provenance uses the storage default."""
    columns = ("创建来源", "Agent可管理")
    metadata: tuple[Any, ...] = (created_by, agent_managed)
    if provenance_json is not None:
        columns += (DOMAIN_ENHANCEMENT_SOURCE_COLUMN,)
        metadata += (provenance_json,)
    connection.execute(
        _dashboard_config_insert_sql(*columns),
        (dashboard_key, config_json, *metadata, timestamp, timestamp),
    )


def upsert_dashboard_config(
    connection: sqlite3.Connection,
    dashboard_key: str,
    config_json: str,
    timestamp: str,
    *,
    provenance_json: str | None = None,
) -> None:
    """Save dashboard JSON, keeping the existing creation metadata on conflict."""
    metadata_columns: tuple[str, ...] = ()
    metadata_values: tuple[str, ...] = ()
    update_sql = '"配置JSON" = excluded."配置JSON"'
    if provenance_json is not None:
        metadata_columns = (DOMAIN_ENHANCEMENT_SOURCE_COLUMN,)
        metadata_values = (provenance_json,)
        provenance_column = quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)
        update_sql += f', {provenance_column} = excluded.{provenance_column}'
    connection.execute(
        _dashboard_config_insert_sql(*metadata_columns)
        + f' ON CONFLICT("配置键") DO UPDATE SET {update_sql}, "更新时间" = excluded."更新时间"',
        (dashboard_key, config_json, *metadata_values, timestamp, timestamp),
    )


def update_dashboard_config_json(
    connection: sqlite3.Connection,
    dashboard_key: str,
    config_json: str,
    timestamp: str,
    *,
    provenance_json: str | None = None,
) -> None:
    """Write encoded configuration to an existing dashboard in the caller's transaction."""
    update_sql = '"配置JSON" = ?'
    values = (config_json,)
    if provenance_json is not None:
        update_sql += f', {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)} = ?'
        values += (provenance_json,)
    connection.execute(
        f'UPDATE {quote_identifier(DASHBOARD_CONFIG_TABLE)} SET {update_sql}, "更新时间" = ? WHERE "配置键" = ?',
        (*values, timestamp, dashboard_key),
    )


def can_delete_dashboard(connection: sqlite3.Connection) -> bool:
    """Keep at least one configured dashboard in the workspace."""
    row = connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)}").fetchone()
    return int(row[0] or 0) > 1


def delete_dashboard_widgets(
    connection: sqlite3.Connection, dashboard_key: str, *, visible_only: bool = False,
) -> None:
    connection.execute(
        f'DELETE FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键" = ?'
        + (' AND "启用" = 1' if visible_only else ''),
        (dashboard_key,),
    )


def delete_dashboard_and_widgets(connection: sqlite3.Connection, dashboard_key: str) -> None:
    """Remove the active records while retaining version history."""
    delete_dashboard_widgets(connection, dashboard_key)
    connection.execute(
        f'DELETE FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} WHERE "配置键" = ?',
        (dashboard_key,),
    )


def insert_dashboard_widget(connection: sqlite3.Connection, values: Sequence[Any]) -> None:
    """Insert a widget with the table's default provenance in the caller's transaction."""
    connection.execute(_INSERT_WIDGET, values)


def insert_dashboard_widgets(
    connection: sqlite3.Connection,
    rows: Iterable[Sequence[Any]],
    *,
    with_provenance: bool = False,
) -> None:
    """Insert stored rows, with an optional raw provenance field after sort."""
    connection.executemany(_INSERT_WIDGET_WITH_PROVENANCE if with_provenance else _INSERT_WIDGET, rows)


def read_dashboard_snapshot_widget_rows(
    connection: sqlite3.Connection, dashboard_key: str, *, with_provenance: bool = False,
) -> list[sqlite3.Row]:
    """Keep the version snapshot shape by default. Append checks also need raw provenance."""
    content = _WIDGET_CONTENT_PROJECTION
    if with_provenance:
        content += f", {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}"
    return connection.execute(
        f'SELECT {content} '
        f'FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键" = ? ORDER BY "排序", "id"',
        (dashboard_key,),
    ).fetchall()


def read_dashboard_widget_catalog_rows(
    connection: sqlite3.Connection, *, for_dashboard_payload: bool = False,
) -> list[sqlite3.Row]:
    """Read the ordered widget rows used by the complete catalog or active dashboard view."""
    dashboard_key = '"仪表盘键"'
    content = _WIDGET_CONTENT_PROJECTION
    where = ""
    if for_dashboard_payload:
        if "仪表盘键" not in table_columns(connection, DASHBOARD_WIDGET_TABLE):
            dashboard_key = "'default' AS " + dashboard_key
        content += f", {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}"
        where = 'WHERE "启用" = 1 '
    return connection.execute(
        f'SELECT {dashboard_key}, {content} FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} '
        f'{where}ORDER BY "仪表盘键", "排序", "id"',
    ).fetchall()


def read_dashboard_widget_row(connection: sqlite3.Connection, module_key: str) -> sqlite3.Row | None:
    """Read stored widget content by its exact module key."""
    return connection.execute(
        f'SELECT "仪表盘键", {_WIDGET_CONTENT_PROJECTION} FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} '
        'WHERE "模块键" = ?',
        (module_key,),
    ).fetchone()

import hashlib
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from functools import cache, partial
from pathlib import Path
from typing import Any

from calculated_fields import (
    analysis_field_names,
    ensure_calculated_field_table,
    validate_calculated_fields,
)
from asset_provenance import (
    DOMAIN_ENHANCEMENT_SOURCE_COLUMN,
    domain_enhancement_source_from_row,
    dump_domain_enhancement_source,
    ensure_domain_enhancement_source_column,
    resolve_domain_enhancement_source,
)
from deterministic_json import sha256_compact_sorted_json
from field_profiles import invalidate_field_profile_keys, invalidate_profiles_for_field_config_changes
from formula_engine import (
    FormulaError,
    ast_dependencies,
    dump_ast,
    parse_and_validate_formula,
)
from stored_json import decode_json_object_or_empty, decode_json_or_default, decode_nonnull_json_or_default
from sqlite_helpers import quote_identifier, table_columns, table_data_columns, table_count, table_exists
from workspace_database import (
    add_database_column,
    database_index_exists,
    database_table_names,
    engine_identity_column_sql,
    list_database_indexes,
)
from field_equivalence_store import TABLE as EQUIVALENCE_TABLE, EquivalenceStore, definitions_changed, field_pair_key
from semantic_query_planner import relationship_candidate_evidence
from semantic_vocabulary import (
    load_semantic_vocabulary,
    relation_name_replacements,
    relationship_affinity_rules,
    relationship_candidate_tags,
    relationship_shared_keywords,
    semantic_keywords,
)
from llm_client import (
    DEEPSEEK_BASE_URL,
    DEEPSEEK_PROVIDER,
    DEFAULT_DEEPSEEK_REASONING_EFFORT,
    DEFAULT_DEEPSEEK_THINKING,
)
from llm_config_registry import (
    DEFAULT_DEEPSEEK_MODEL,
    DEFAULT_DEEPSEEK_MODEL_VARIANT,
    LEGACY_DEEPSEEK_MATCH_MODEL,
    connection_uses_global_llm_config,
    initialize_global_llm_config,
    normalize_model_variant,
    save_global_llm_config,
)
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    LOCAL_SECRET_TABLE,
    METRIC_TABLE,
    NAV_TABLE,
    RELATION_TABLE,
    SEMANTIC_FIELD_TABLE,
    TABLE_FIELD_TABLE,
    TABLE_VIEW_TABLE,
)


USER_PREFERENCES_TABLE = "用户偏好"
THEME_PALETTE_TABLE = "主题配色"
LLM_CREDENTIAL_KEY = "llm_deepseek"

VALID_ASSET_ORIGINS = {"manual", "agent"}
VALID_FIELD_ROLES = {"time", "measure", "dimension", "identifier", "status", "text"}
VALID_METRIC_AGGREGATIONS = {"count", "count-distinct", "sum", "avg", "min", "max"}
VALID_METRIC_TYPES = {"basic", "formula"}
VALID_LLM_PROVIDERS = {DEEPSEEK_PROVIDER}
LLM_PROJECT_ROOT = Path(__file__).resolve().parent
LLM_DEFAULT_DB_PATH = LLM_PROJECT_ROOT / "financial_reports.sqlite"
DEFAULT_USER_PREFERENCES: dict[str, bool | str] = json.loads(
    (Path(__file__).resolve().parent / "config" / "user_preferences_defaults.json").read_text(encoding="utf-8")
)

REQUIRED_THEME_TOKENS = {
    "railTop",
    "railMid",
    "railBottom",
    "railActive",
    "primary",
    "primaryHover",
    "selected",
    "soft",
    "bg",
    "surface",
    "panel",
    "border",
    "text",
    "muted",
}

DEFAULT_THEME_PALETTES: list[dict[str, Any]] = json.loads(
    (Path(__file__).resolve().parent / "config" / "theme_palettes.json").read_text(encoding="utf-8")
)
DEFAULT_THEME_PALETTE = next(
    palette for palette in DEFAULT_THEME_PALETTES if palette["themeKey"] == DEFAULT_USER_PREFERENCES["themeKey"]
)


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def normalize_asset_origin(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in VALID_ASSET_ORIGINS else "manual"


def asset_creation_metadata(origin: Any, agent_managed: Any) -> tuple[str, int]:
    created_by = normalize_asset_origin(origin)
    return created_by, int(bool(agent_managed) or created_by == "agent")


def ensure_asset_metadata_columns(connection: sqlite3.Connection) -> set[str]:
    """Normalize asset metadata and return the tables whose provenance is ready."""
    prepared_tables: set[str] = set()
    for table_name in (NAV_TABLE, TABLE_VIEW_TABLE, DASHBOARD_CONFIG_TABLE):
        if not table_exists(connection, table_name):
            continue
        columns = set(table_columns(connection, table_name))
        if "创建来源" not in columns:
            add_database_column(connection, table_name, "创建来源", "TEXT NOT NULL DEFAULT 'manual'")
        if "Agent可管理" not in columns:
            add_database_column(connection, table_name, "Agent可管理", "INTEGER NOT NULL DEFAULT 0")
        ensure_domain_enhancement_source_column(connection, table_name, columns=columns)
        connection.execute(
            f"""
            UPDATE {quote_identifier(table_name)}
            SET "创建来源" = 'manual'
            WHERE COALESCE(TRIM("创建来源"), '') = ''
               OR LOWER(TRIM("创建来源")) NOT IN ('manual', 'agent')
            """
        )
        connection.execute(
            f"""
            UPDATE {quote_identifier(table_name)}
            SET "Agent可管理" = CASE WHEN "创建来源" = 'agent' THEN COALESCE("Agent可管理", 1) ELSE COALESCE("Agent可管理", 0) END
            WHERE "Agent可管理" IS NULL
            """
        )
        prepared_tables.add(table_name)
    return prepared_tables


def asset_metadata_from_row(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    origin = normalize_asset_origin(row["创建来源"] if "创建来源" in keys else "manual")
    agent_managed = bool(row["Agent可管理"]) if "Agent可管理" in keys else origin == "agent"
    return {
        "createdBy": origin,
        "agentManaged": bool(agent_managed),
        "domainEnhancementSource": domain_enhancement_source_from_row(row),
    }


def read_registered_table_keys(connection: sqlite3.Connection) -> list[Any]:
    """Read registered source keys, retaining their stored values and duplicates."""
    if not table_exists(connection, NAV_TABLE):
        return []
    rows = connection.execute(
        f'SELECT "数据表键" FROM {quote_identifier(NAV_TABLE)} '
        "WHERE \"模块类型\" = 'table' AND \"数据表键\" <> ''"
    ).fetchall()
    return [row["数据表键"] for row in rows]


def read_navigation_module_identity(connection: sqlite3.Connection, module_key: str) -> dict[str, str] | None:
    """Read one navigation entry by exact module key without resolving aliases."""
    row = connection.execute(
        f'SELECT "模块键", "模块名称", "模块类型", "数据表键" FROM {quote_identifier(NAV_TABLE)} '
        'WHERE "模块键" = ?',
        (module_key,),
    ).fetchone()
    if row is None:
        return None
    return {
        "moduleKey": str(row["模块键"] or ""),
        "name": str(row["模块名称"] or ""),
        "type": str(row["模块类型"] or ""),
        "tableKey": str(row["数据表键"] or ""),
    }


def load_navigation(
    connection: sqlite3.Connection,
    *,
    for_dashboard_payload: bool = False,
) -> list[dict[str, Any]]:
    """Read ordered navigation using the caller's existing metadata projection."""
    if not table_exists(connection, NAV_TABLE):
        return []
    if for_dashboard_payload:
        metadata_columns = '"创建来源", "Agent可管理"'
    else:
        columns = set(table_columns(connection, NAV_TABLE))
        origin_sql = '"创建来源"' if "创建来源" in columns else "'manual' AS \"创建来源\""
        agent_managed_sql = '"Agent可管理"' if "Agent可管理" in columns else '0 AS "Agent可管理"'
        provenance_sql = (
            quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)
            if DOMAIN_ENHANCEMENT_SOURCE_COLUMN in columns
            else f"'{{}}' AS {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}"
        )
        metadata_columns = f"{origin_sql}, {agent_managed_sql}, {provenance_sql}"
    rows = connection.execute(
        f"""
        SELECT "id", "模块键", "模块名称", "模块类型", "数据表键", "排序",
               {metadata_columns}
        FROM {quote_identifier(NAV_TABLE)}
        ORDER BY "排序", "id"
        """
    ).fetchall()
    return [
        {
            "id": row["id"],
            "moduleKey": row["模块键"],
            "name": row["模块名称"],
            "type": row["模块类型"],
            "tableKey": row["数据表键"],
            "sort": row["排序"],
            **asset_metadata_from_row(row),
        }
        for row in rows
    ]


def load_table_views(
    connection: sqlite3.Connection,
    table_key: str = "",
    *,
    for_dashboard_payload: bool = False,
) -> list[dict[str, Any]]:
    """Read saved source views using the dashboard or CLI projection contract."""
    if not table_exists(connection, TABLE_VIEW_TABLE):
        return []
    if not for_dashboard_payload:
        ensure_asset_metadata_columns(connection)
    where_sql = 'WHERE "数据表键" = ?' if table_key else ""
    params = (table_key,) if table_key else ()
    module_order = '"模块键", ' if for_dashboard_payload else ""
    provenance_column = ', "领域增强来源JSON"' if for_dashboard_payload else ""
    rows = connection.execute(
        f"""
        SELECT "id", "视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON", "排序",
               "创建来源", "Agent可管理"{provenance_column}
        FROM {quote_identifier(TABLE_VIEW_TABLE)}
        {where_sql}
        ORDER BY {module_order}"排序", "id"
        """,
        params,
    ).fetchall()
    views = []
    for row in rows:
        raw_config = row["配置JSON"]
        config = decode_json_object_or_empty(raw_config) if for_dashboard_payload else decode_json_or_default(raw_config, {})
        views.append({
            "id": row["id"],
            "viewKey": row["视图键"],
            "moduleKey": row["模块键"],
            "name": row["视图名称"],
            "tagName": row["标签名"],
            "tableKey": row["数据表键"],
            "config": config if isinstance(config, dict) else {},
            "sort": row["排序"],
            **asset_metadata_from_row(row),
        })
    return views


def next_table_view_sort(connection: sqlite3.Connection, module_key: str) -> int:
    """Append a table view within its navigation module's display order."""
    return connection.execute(
        f'SELECT COALESCE(MAX("排序"), 0) + 10 FROM {quote_identifier(TABLE_VIEW_TABLE)} WHERE "模块键" = ?',
        (module_key,),
    ).fetchone()[0]


def read_table_view_module_row(
    connection: sqlite3.Connection, view_key: str, *, with_provenance: bool = False,
) -> sqlite3.Row | None:
    """Read an exact view's module key and optional raw provenance without changing the schema."""
    columns = '"模块键"'
    if with_provenance:
        columns += f', {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)}'
    return connection.execute(
        f'SELECT {columns} FROM {quote_identifier(TABLE_VIEW_TABLE)} WHERE "视图键" = ?',
        (view_key,),
    ).fetchone()


def insert_table_view(
    connection: sqlite3.Connection,
    view_key: str,
    *,
    module_key: str | None,
    name: str,
    tag_name: str | None,
    table_key: str,
    config_json: str,
    sort: int,
    created_by: str,
    agent_managed: int,
    timestamp: str,
    provenance_json: str | None = None,
) -> None:
    """Insert raw view configuration. Omitted provenance uses the storage default."""
    columns = (
        "视图键", "模块键", "视图名称", "标签名", "数据表键", "配置JSON", "排序", "创建来源", "Agent可管理",
    )
    values: tuple[str | int | None, ...] = (
        view_key, module_key, name, tag_name, table_key, config_json, sort, created_by, agent_managed,
    )
    if provenance_json is not None:
        columns += (DOMAIN_ENHANCEMENT_SOURCE_COLUMN,)
        values += (provenance_json,)
    columns += ("创建时间", "更新时间")
    column_sql = ", ".join(quote_identifier(column) for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    connection.execute(
        f'INSERT INTO {quote_identifier(TABLE_VIEW_TABLE)} ({column_sql}) VALUES ({placeholders})',
        (*values, timestamp, timestamp),
    )


def update_table_view_row(
    connection: sqlite3.Connection,
    view_key: str,
    timestamp: str,
    *,
    name: str | None = None,
    tag_name: str | None = None,
    table_key: str | None = None,
    sort: int | None = None,
    config_json: str | None = None,
    provenance_json: str | None = None,
) -> int:
    """Apply supplied mutable fields to an existing view in the caller's transaction."""
    columns = (
        ("视图名称", name), ("标签名", tag_name), ("数据表键", table_key), ("排序", sort),
        ("配置JSON", config_json), (DOMAIN_ENHANCEMENT_SOURCE_COLUMN, provenance_json), ("更新时间", timestamp),
    )
    changes = [(column, value) for column, value in columns if value is not None]
    assignments = ", ".join(f'{quote_identifier(column)} = ?' for column, _ in changes)
    return connection.execute(
        f'UPDATE {quote_identifier(TABLE_VIEW_TABLE)} SET {assignments} WHERE "视图键" = ?',
        (*[value for _, value in changes], view_key),
    ).rowcount


def delete_table_view_row(connection: sqlite3.Connection, view_key: str) -> int:
    return connection.execute(
        f'DELETE FROM {quote_identifier(TABLE_VIEW_TABLE)} WHERE "视图键" = ?',
        (view_key,),
    ).rowcount


def ensure_user_preferences_table(connection: sqlite3.Connection) -> dict[str, Any]:
    """Prepare the legacy preference row and return its normalized values."""
    timestamp = datetime.now().isoformat(timespec="seconds")
    identity = engine_identity_column_sql(connection, USER_PREFERENCES_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(USER_PREFERENCES_TABLE)} (
            "id" {identity},
            "偏好键" TEXT NOT NULL UNIQUE,
            "偏好JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(USER_PREFERENCES_TABLE)}
        ("偏好键", "偏好JSON", "创建时间", "更新时间")
        VALUES ('default', ?, ?, ?)
        ON CONFLICT("偏好键") DO NOTHING
        """,
        (dump_json(DEFAULT_USER_PREFERENCES), timestamp, timestamp),
    )
    row = connection.execute(
        f"SELECT \"偏好JSON\" FROM {quote_identifier(USER_PREFERENCES_TABLE)} WHERE \"偏好键\" = 'default'"
    ).fetchone()
    if row is None:
        return normalize_user_preferences({})
    current = decode_nonnull_json_or_default(row["偏好JSON"], {})
    normalized = normalize_user_preferences(current)
    if current != normalized:
        connection.execute(
            f"""
            UPDATE {quote_identifier(USER_PREFERENCES_TABLE)}
            SET "偏好JSON" = ?, "更新时间" = ?
            WHERE "偏好键" = 'default'
            """,
            (dump_json(normalized), timestamp),
        )
    return normalized


def normalize_user_preferences(value: Any) -> dict[str, Any]:
    payload = value if isinstance(value, dict) else {}
    theme_key = str(payload.get("themeKey", DEFAULT_USER_PREFERENCES["themeKey"]) or "").strip()
    domain_enhancement_pack_key = str(
        payload.get("domainEnhancementPackKey", DEFAULT_USER_PREFERENCES["domainEnhancementPackKey"]) or ""
    ).strip().lower()
    return {
        "requireDeleteNameConfirmation": bool(
            payload.get("requireDeleteNameConfirmation", DEFAULT_USER_PREFERENCES["requireDeleteNameConfirmation"])
        ),
        "autoSaveDashboardOnSwitch": bool(
            payload.get("autoSaveDashboardOnSwitch", DEFAULT_USER_PREFERENCES["autoSaveDashboardOnSwitch"])
        ),
        "agentCanManageGeneratedAssets": bool(
            payload.get("agentCanManageGeneratedAssets", DEFAULT_USER_PREFERENCES["agentCanManageGeneratedAssets"])
        ),
        "agentCanManageManualAssets": bool(
            payload.get("agentCanManageManualAssets", DEFAULT_USER_PREFERENCES["agentCanManageManualAssets"])
        ),
        "talentPluginEnabled": bool(
            payload.get("talentPluginEnabled", DEFAULT_USER_PREFERENCES["talentPluginEnabled"])
        ),
        "domainEnhancementPackKey": (
            domain_enhancement_pack_key or DEFAULT_USER_PREFERENCES["domainEnhancementPackKey"]
        ),
        "themeKey": theme_key or DEFAULT_USER_PREFERENCES["themeKey"],
    }


def save_user_preferences(connection: sqlite3.Connection, preferences: dict[str, Any]) -> dict[str, Any]:
    timestamp = datetime.now().isoformat(timespec="seconds")
    ensure_user_preferences_table(connection)
    normalized = normalize_user_preferences(preferences)
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(USER_PREFERENCES_TABLE)}
        ("偏好键", "偏好JSON", "创建时间", "更新时间")
        VALUES ('default', ?, ?, ?)
        ON CONFLICT("偏好键") DO UPDATE SET
            "偏好JSON" = excluded."偏好JSON",
            "更新时间" = excluded."更新时间"
        """,
        (dump_json(normalized), timestamp, timestamp),
    )
    return normalized


def normalize_theme_tokens(value: Any) -> dict[str, str]:
    payload = value if isinstance(value, dict) else {}
    tokens: dict[str, str] = {}
    for key in REQUIRED_THEME_TOKENS:
        color = str(payload.get(key, "") or "").strip()
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            continue
        tokens[key] = color.upper()
    return tokens


def normalize_theme_palette(value: dict[str, Any]) -> dict[str, Any]:
    theme_key = str(value.get("themeKey") or value.get("主题键") or "").strip()
    name = str(value.get("name") or value.get("主题名称") or theme_key).strip()
    mode = str(value.get("mode") or value.get("模式") or "light").strip().lower()
    tokens = normalize_theme_tokens(value.get("tokens") or value.get("TokenJSON") or value.get("tokensJSON") or {})
    if mode not in {"light", "dark"}:
        mode = "light"
    return {
        "themeKey": theme_key,
        "name": name or theme_key,
        "mode": mode,
        "tokens": tokens,
        "enabled": bool(value.get("enabled", value.get("启用", True))),
        "sort": int(value.get("sort", value.get("排序", 0)) or 0),
    }


def validate_theme_palette_payload(value: dict[str, Any]) -> dict[str, Any]:
    palette = normalize_theme_palette(value)
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,40}", palette["themeKey"]):
        raise ValueError("主题键只能包含字母、数字、下划线或短横线，长度 2-40")
    if not palette["name"]:
        raise ValueError("主题名称不能为空")
    missing = sorted(REQUIRED_THEME_TOKENS - set(palette["tokens"]))
    if missing:
        raise ValueError(f"主题色值不完整：{', '.join(missing)}")
    return palette


def ensure_theme_palette_table(connection: sqlite3.Connection) -> None:
    timestamp = datetime.now().isoformat(timespec="seconds")
    identity = engine_identity_column_sql(connection, THEME_PALETTE_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(THEME_PALETTE_TABLE)} (
            "id" {identity},
            "主题键" TEXT NOT NULL UNIQUE,
            "主题名称" TEXT NOT NULL,
            "模式" TEXT NOT NULL DEFAULT 'light',
            "TokenJSON" TEXT NOT NULL,
            "启用" INTEGER NOT NULL DEFAULT 1,
            "排序" INTEGER NOT NULL DEFAULT 0,
            "创建来源" TEXT NOT NULL DEFAULT 'system',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    columns = set(table_columns(connection, THEME_PALETTE_TABLE))
    if "创建来源" not in columns:
        add_database_column(connection, THEME_PALETTE_TABLE, "创建来源", "TEXT NOT NULL DEFAULT 'system'")
    for palette in DEFAULT_THEME_PALETTES:
        connection.execute(
            f"""
            INSERT INTO {quote_identifier(THEME_PALETTE_TABLE)}
            ("主题键", "主题名称", "模式", "TokenJSON", "启用", "排序", "创建来源", "创建时间", "更新时间")
            VALUES (?, ?, ?, ?, 1, ?, 'system', ?, ?)
            ON CONFLICT("主题键") DO UPDATE SET
                "主题名称" = excluded."主题名称",
                "模式" = excluded."模式",
                "TokenJSON" = excluded."TokenJSON",
                "启用" = 1,
                "排序" = excluded."排序",
                "创建来源" = 'system',
                "更新时间" = excluded."更新时间"
            WHERE {quote_identifier(THEME_PALETTE_TABLE)}."创建来源" = 'system'
            """,
            (
                palette["themeKey"],
                palette["name"],
                palette["mode"],
                dump_json(palette["tokens"]),
                palette["sort"],
                timestamp,
                timestamp,
            ),
        )


_THEME_PALETTE_ROW_COLUMNS = (
    '"主题键", "主题名称", "模式", "TokenJSON", "启用", "排序", "创建来源", "创建时间", "更新时间"'
)


def _theme_palette_from_row(row: sqlite3.Row) -> dict[str, Any] | None:
    tokens = normalize_theme_tokens(decode_nonnull_json_or_default(row["TokenJSON"], {}))
    if REQUIRED_THEME_TOKENS - set(tokens):
        return None
    return {
        "themeKey": row["主题键"],
        "name": row["主题名称"],
        "mode": row["模式"] if row["模式"] in {"light", "dark"} else "light",
        "tokens": tokens,
        "enabled": bool(row["启用"]),
        "sort": row["排序"],
        "createdBy": row["创建来源"] or "system",
        "createdAt": row["创建时间"],
        "updatedAt": row["更新时间"],
    }


def _read_theme_palette_rows(
    connection: sqlite3.Connection, where_sql: str, params: tuple[str, ...] = (),
) -> list[sqlite3.Row]:
    return connection.execute(
        f"""
        SELECT {_THEME_PALETTE_ROW_COLUMNS}
        FROM {quote_identifier(THEME_PALETTE_TABLE)}
        {where_sql}
        ORDER BY "排序", "id"
        """,
        params,
    ).fetchall()


def list_theme_palettes(
    connection: sqlite3.Connection,
    enabled_only: bool = True,
    *,
    initialize: bool = True,
) -> list[dict[str, Any]]:
    if initialize:
        ensure_theme_palette_table(connection)
    elif not table_exists(connection, THEME_PALETTE_TABLE):
        return []
    where_sql = 'WHERE "启用" = 1' if enabled_only else ""
    rows = _read_theme_palette_rows(connection, where_sql)
    return [palette for row in rows if (palette := _theme_palette_from_row(row)) is not None]


def read_theme_palette(connection: sqlite3.Connection, theme_key: str) -> dict[str, Any] | None:
    """Prepare legacy defaults and read the exact saved palette, even when disabled."""
    ensure_theme_palette_table(connection)
    rows = _read_theme_palette_rows(connection, 'WHERE "主题键" = ?', (theme_key,))
    return next((
        palette for row in rows if row["主题键"] == theme_key
        and (palette := _theme_palette_from_row(row)) is not None
    ), None)

def upsert_theme_palette(connection: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    ensure_theme_palette_table(connection)
    palette = validate_theme_palette_payload(payload)
    row = connection.execute(
        f"""
        SELECT "创建来源", "创建时间"
        FROM {quote_identifier(THEME_PALETTE_TABLE)}
        WHERE "主题键" = ?
        """,
        (palette["themeKey"],),
    ).fetchone()
    if row and (row["创建来源"] or "system") == "system":
        raise ValueError("系统内置主题不能直接修改，请先复制为自定义主题")
    timestamp = datetime.now().isoformat(timespec="seconds")
    sort = int(palette.get("sort") or 0)
    if sort <= 0:
        sort_row = connection.execute(
            f"SELECT COALESCE(MAX(\"排序\"), 0) AS max_sort FROM {quote_identifier(THEME_PALETTE_TABLE)}"
        ).fetchone()
        sort = int(sort_row["max_sort"] or 0) + 10
    created_at = row["创建时间"] if row and row["创建时间"] else timestamp
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(THEME_PALETTE_TABLE)}
        ("主题键", "主题名称", "模式", "TokenJSON", "启用", "排序", "创建来源", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, 1, ?, 'manual', ?, ?)
        ON CONFLICT("主题键") DO UPDATE SET
            "主题名称" = excluded."主题名称",
            "模式" = excluded."模式",
            "TokenJSON" = excluded."TokenJSON",
            "启用" = 1,
            "排序" = excluded."排序",
            "更新时间" = excluded."更新时间"
        """,
        (
            palette["themeKey"],
            palette["name"],
            palette["mode"],
            dump_json(palette["tokens"]),
            sort,
            created_at,
            timestamp,
        ),
    )
    saved = read_theme_palette(connection, palette["themeKey"])
    if saved is None:
        raise StopIteration
    return saved


def delete_theme_palette(connection: sqlite3.Connection, theme_key: str) -> dict[str, Any]:
    ensure_theme_palette_table(connection)
    key = str(theme_key or "").strip()
    row = connection.execute(
        f"""
        SELECT "主题键", "主题名称", "创建来源"
        FROM {quote_identifier(THEME_PALETTE_TABLE)}
        WHERE "主题键" = ?
        """,
        (key,),
    ).fetchone()
    if not row:
        raise ValueError("主题不存在")
    if (row["创建来源"] or "system") == "system":
        raise ValueError("系统内置主题不能删除")
    preferences = ensure_user_preferences_table(connection)
    if preferences.get("themeKey") == key:
        raise ValueError("当前正在使用这个主题，请先切换到其他主题再删除")
    timestamp = datetime.now().isoformat(timespec="seconds")
    connection.execute(
        f"""
        UPDATE {quote_identifier(THEME_PALETTE_TABLE)}
        SET "启用" = 0, "更新时间" = ?
        WHERE "主题键" = ?
        """,
        (timestamp, key),
    )
    return {"themeKey": row["主题键"], "name": row["主题名称"]}


def ensure_ai_metadata_tables(connection: sqlite3.Connection) -> None:
    semantic_identity = engine_identity_column_sql(connection, SEMANTIC_FIELD_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(SEMANTIC_FIELD_TABLE)} (
            "id" {semantic_identity},
            "数据表键" TEXT NOT NULL,
            "字段名" TEXT NOT NULL,
            "字段角色" TEXT NOT NULL DEFAULT 'text',
            "语义标签JSON" TEXT NOT NULL DEFAULT '[]',
            "分析用途JSON" TEXT NOT NULL DEFAULT '{{}}',
            "置信度" REAL NOT NULL DEFAULT 0,
            "来源" TEXT NOT NULL DEFAULT 'manual',
            "备注" TEXT NOT NULL DEFAULT '',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL,
            UNIQUE("数据表键", "字段名")
        )
        """
    )
    metric_identity = engine_identity_column_sql(connection, METRIC_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(METRIC_TABLE)} (
            "id" {metric_identity},
            "指标键" TEXT NOT NULL UNIQUE,
            "指标名称" TEXT NOT NULL,
            "数据表键" TEXT NOT NULL,
            "指标类型" TEXT NOT NULL DEFAULT 'basic',
            "指标字段" TEXT NOT NULL DEFAULT '',
            "聚合方式" TEXT NOT NULL DEFAULT 'count',
            "时间字段" TEXT NOT NULL DEFAULT '',
            "公式文本" TEXT NOT NULL DEFAULT '',
            "公式ASTJSON" TEXT NOT NULL DEFAULT '{{}}',
            "依赖JSON" TEXT NOT NULL DEFAULT '{{}}',
            "筛选JSON" TEXT NOT NULL DEFAULT '[]',
            "格式JSON" TEXT NOT NULL DEFAULT '{{}}',
            "描述" TEXT NOT NULL DEFAULT '',
            "启用" INTEGER NOT NULL DEFAULT 1,
            "来源" TEXT NOT NULL DEFAULT 'manual',
            "Agent可管理" INTEGER NOT NULL DEFAULT 0,
            "领域增强来源JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    metric_columns = set(table_columns(connection, METRIC_TABLE))
    metric_migrations = {
        "指标类型": "TEXT NOT NULL DEFAULT 'basic'",
        "公式文本": "TEXT NOT NULL DEFAULT ''",
        "公式ASTJSON": "TEXT NOT NULL DEFAULT '{}'",
        "依赖JSON": "TEXT NOT NULL DEFAULT '{}'",
        "Agent可管理": "INTEGER NOT NULL DEFAULT 0",
        "领域增强来源JSON": "TEXT NOT NULL DEFAULT '{}'",
    }
    for column, definition in metric_migrations.items():
        if column not in metric_columns:
            add_database_column(connection, METRIC_TABLE, column, definition)
    ensure_calculated_field_table(connection)
    ensure_local_secret_table(connection)


def ensure_local_secret_table(connection: sqlite3.Connection) -> None:
    identity = engine_identity_column_sql(connection, LOCAL_SECRET_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(LOCAL_SECRET_TABLE)} (
            "id" {identity},
            "凭据键" TEXT NOT NULL UNIQUE,
            "凭据JSON" TEXT NOT NULL,
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )


def read_local_secret_row(connection: sqlite3.Connection, credential_key: str) -> sqlite3.Row | None:
    if not table_exists(connection, LOCAL_SECRET_TABLE):
        return None
    return connection.execute(
        f'SELECT "凭据JSON", "更新时间" FROM {quote_identifier(LOCAL_SECRET_TABLE)} WHERE "凭据键" = ?',
        (credential_key,),
    ).fetchone()


def upsert_local_secret_row(
    connection: sqlite3.Connection, credential_key: str, credential_json: str, created_at: str, updated_at: str,
) -> None:
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(LOCAL_SECRET_TABLE)}
        ("凭据键", "凭据JSON", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?)
        ON CONFLICT("凭据键") DO UPDATE SET
            "凭据JSON" = excluded."凭据JSON",
            "更新时间" = excluded."更新时间"
        """,
        (credential_key, credential_json, created_at, updated_at),
    )


def delete_local_secret_row(connection: sqlite3.Connection, credential_key: str) -> None:
    connection.execute(
        f'DELETE FROM {quote_identifier(LOCAL_SECRET_TABLE)} WHERE "凭据键" = ?',
        (credential_key,),
    )


def get_table_modules(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    existing_tables = set(database_table_names(connection))
    if NAV_TABLE not in existing_tables:
        return []
    rows = connection.execute(
        f"""
        SELECT "模块名称", "模块键", "数据表键", "排序", "id"
        FROM {quote_identifier(NAV_TABLE)}
        WHERE "模块类型" = 'table'
          AND COALESCE("数据表键", '') <> ''
        ORDER BY "排序", "id"
        """
    ).fetchall()
    modules = []
    for row in rows:
        table_key = str(row["数据表键"] or "")
        if table_key in existing_tables:
            modules.append(
                {
                    "name": str(row["模块名称"] or table_key),
                    "moduleKey": str(row["模块键"] or table_key),
                    "tableKey": table_key,
                }
            )
    return modules


_FIELD_CONFIG_COLUMNS = '"字段名", "显示名", "字段类型", "可筛选", "可排序", "默认显示"'
_FIELD_CONFIG_WITH_WIDTH = f'{_FIELD_CONFIG_COLUMNS}, "宽度", "排序"'


def read_table_field_config_rows(
    connection: sqlite3.Connection, *, table_key: str | None = None,
) -> list[sqlite3.Row]:
    """Read raw field presentation metadata in configured display order."""
    if not table_exists(connection, TABLE_FIELD_TABLE):
        return []
    where = 'WHERE "数据表键" = ?' if table_key is not None else ""
    params = (table_key,) if table_key is not None else ()
    table_order = '"数据表键", ' if table_key is None else ""
    return connection.execute(
        f'SELECT "数据表键", {_FIELD_CONFIG_WITH_WIDTH} FROM {quote_identifier(TABLE_FIELD_TABLE)} '
        f'{where} ORDER BY {table_order}"排序", "id"',
        params,
    ).fetchall()


def read_latest_table_field_config_row(
    connection: sqlite3.Connection, table_key: str, field_name: str,
) -> sqlite3.Row | None:
    """Read the newest stored row for edits, including on legacy tables with duplicates."""
    if not table_exists(connection, TABLE_FIELD_TABLE):
        return None
    return connection.execute(
        f'SELECT {_FIELD_CONFIG_WITH_WIDTH} FROM {quote_identifier(TABLE_FIELD_TABLE)} '
        'WHERE "数据表键" = ? AND "字段名" = ? ORDER BY "id" DESC LIMIT 1',
        (table_key, field_name),
    ).fetchone()


def load_field_config_map(connection: sqlite3.Connection, table_key: str) -> dict[str, dict[str, Any]]:
    if not table_exists(connection, TABLE_FIELD_TABLE):
        return {}
    rows = connection.execute(
        f"""
        SELECT {_FIELD_CONFIG_COLUMNS}, "排序"
        FROM {quote_identifier(TABLE_FIELD_TABLE)}
        WHERE "数据表键" = ?
        ORDER BY "排序", "id"
        """,
        (table_key,),
    ).fetchall()
    return {
        str(row["字段名"]): {
            "label": str(row["显示名"] or row["字段名"]),
            "type": str(row["字段类型"] or "text"),
            "filterable": bool(row["可筛选"]),
            "sortable": bool(row["可排序"]),
            "defaultVisible": bool(row["默认显示"]),
            "sort": int(row["排序"] or 0),
        }
        for row in rows
    }


def upsert_table_field_configs(connection: sqlite3.Connection, rows: list[tuple[Any, ...]]) -> int:
    """Persist field presentation metadata without delete/reinsert constraint races."""
    return _write_table_field_config_rows(connection, rows)


def _write_table_field_config_rows(
    connection: sqlite3.Connection,
    rows: list[tuple[Any, ...]],
    *,
    replaced_table: str | None = None,
) -> int:
    if rows or replaced_table is not None:
        incoming_types = {(str(row[0]), str(row[1])): str(row[3] or "") for row in rows}
        invalidate_profiles_for_field_config_changes(connection, incoming_types, replaced_table=replaced_table)
    if not rows:
        return 0
    connection.executemany(
        f"""
        INSERT INTO {quote_identifier(TABLE_FIELD_TABLE)}
        ("数据表键", "字段名", "显示名", "字段类型", "可筛选", "可排序",
         "默认显示", "宽度", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT("数据表键", "字段名") DO UPDATE SET
            "显示名" = excluded."显示名",
            "字段类型" = excluded."字段类型",
            "可筛选" = excluded."可筛选",
            "可排序" = excluded."可排序",
            "默认显示" = excluded."默认显示",
            "宽度" = excluded."宽度",
            "排序" = excluded."排序",
            "更新时间" = excluded."更新时间"
        """,
        rows,
    )
    return len(rows)


def replace_table_field_configs(
    connection: sqlite3.Connection,
    table_key: str,
    rows: list[tuple[Any, ...]],
) -> int:
    """Replace one table's field metadata while retaining stable rows and ids."""
    if table_exists(connection, EQUIVALENCE_TABLE):
        old = {key: (value["label"], value["type"]) for key, value in load_field_config_map(connection, table_key).items()}
        new = {str(row[1]): (row[2], row[3]) for row in rows}
        definitions_changed(connection, table_key, {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)})
    _write_table_field_config_rows(connection, rows, replaced_table=table_key)
    field_names = [str(row[1]) for row in rows if len(row) > 1]
    if field_names:
        placeholders = ", ".join("?" for _ in field_names)
        connection.execute(
            f'DELETE FROM {quote_identifier(TABLE_FIELD_TABLE)} '
            f'WHERE "数据表键" = ? AND "字段名" NOT IN ({placeholders})',
            (table_key, *field_names),
        )
    else:
        connection.execute(
            f'DELETE FROM {quote_identifier(TABLE_FIELD_TABLE)} WHERE "数据表键" = ?',
            (table_key,),
        )
    return len(rows)


def sample_numeric_ratio(connection: sqlite3.Connection, table_key: str, field: str, limit: int = 80) -> float:
    rows = connection.execute(
        f"""
        SELECT {quote_identifier(field)} AS value
        FROM {quote_identifier(table_key)}
        WHERE {quote_identifier(field)} IS NOT NULL
          AND TRIM(CAST({quote_identifier(field)} AS TEXT)) <> ''
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    if not rows:
        return 0.0
    numeric = 0
    for row in rows:
        text = str(row["value"]).strip().replace(",", "").replace("%", "")
        try:
            float(text)
        except ValueError:
            continue
        numeric += 1
    return numeric / len(rows)


def sample_distinct_ratio(
    connection: sqlite3.Connection,
    table_key: str,
    field: str,
    limit: int = 1000,
) -> float:
    """Estimate selectivity from a deterministic bounded reservoir sample."""

    sample_limit = max(1, min(int(limit), 10_000))
    row = connection.execute(
        f"SELECT COUNT(*) AS {quote_identifier('__sample_rows')}, "
        "COUNT(DISTINCT NULLIF(TRIM(CAST(value AS VARCHAR)), '')) "
        f"AS {quote_identifier('__distinct_values')} "
        f"FROM (SELECT {quote_identifier(field)} AS value "
        f"FROM {quote_identifier(table_key)} "
        f"USING SAMPLE RESERVOIR ({sample_limit} ROWS) REPEATABLE (42))"
    ).fetchone()
    sample_rows = int(row["__sample_rows"] or 0)
    if sample_rows < 1:
        return 0.0
    return min(1.0, float(row["__distinct_values"] or 0) / sample_rows)


def infer_field_semantic(
    connection: sqlite3.Connection,
    table_key: str,
    field: str,
    field_config: dict[str, Any] | None = None,
    *,
    semantic_vocabulary: dict[str, Any] | None = None,
    sampled_distinct_ratio: float | None = None,
) -> dict[str, Any]:
    field_config = field_config or {}
    vocabulary = (
        semantic_vocabulary
        if semantic_vocabulary is not None
        else load_semantic_vocabulary()
    )
    keyword_groups = (
        vocabulary.get("keywordGroups")
        if isinstance(vocabulary.get("keywordGroups"), dict)
        else {}
    )
    keywords = {
        str(group): tuple(
            str(item).strip()
            for item in values
            if str(item).strip()
        )
        for group, values in keyword_groups.items()
        if isinstance(values, (list, tuple))
    }
    tag_rules = (
        vocabulary.get("tagRules")
        if isinstance(vocabulary.get("tagRules"), list)
        else []
    )
    label = str(field_config.get("label") or field)
    field_type = str(field_config.get("type") or "text").lower()
    text = f"{field} {label}".lower()
    tags: list[str] = []
    confidence = 0.55
    role = "text"
    usage = {
        "filterable": bool(field_config.get("filterable", True)),
        "sortable": bool(field_config.get("sortable", True)),
        "groupable": False,
        "aggregatable": False,
        "joinable": False,
        "uniqueKeyCandidate": False,
        "defaultAnalysisField": bool(field_config.get("defaultVisible", False)),
    }

    time_keywords = keywords.get("time", ())
    amount_keywords = keywords.get("amount", ())
    quantity_keywords = keywords.get("quantity", ())
    id_keywords = keywords.get("identifier", ())
    dimension_keywords = keywords.get("dimension", ())
    status_keywords = keywords.get("status", ())
    pii_keywords = keywords.get("pii", ())

    numeric_ratio = sample_numeric_ratio(connection, table_key, field)
    distinct_ratio = (
        sample_distinct_ratio(connection, table_key, field)
        if sampled_distinct_ratio is None
        else max(0.0, min(1.0, float(sampled_distinct_ratio)))
    )

    has_time = any(keyword in text for keyword in time_keywords)
    has_amount = any(keyword in text for keyword in amount_keywords)
    has_quantity = any(keyword in text for keyword in quantity_keywords)
    has_identifier = any(keyword in text for keyword in id_keywords)
    has_dimension = any(keyword in text for keyword in dimension_keywords)
    has_status = any(keyword in text for keyword in status_keywords)

    if any(keyword in text for keyword in pii_keywords):
        role = "text"
        tags.append("pii")
        usage.update({"groupable": False, "aggregatable": False, "joinable": False, "uniqueKeyCandidate": False})
        confidence = 0.88
    elif has_time:
        role = "time"
        tags.append("time")
        usage.update({"groupable": True, "sortable": True, "defaultAnalysisField": True})
        confidence = 0.9
    elif has_identifier:
        role = "identifier"
        tags.append("identifier")
        usage.update({"joinable": True, "groupable": True})
        confidence = 0.84
        if any(keyword in text for keyword in keywords.get("uniqueIdentifier", ())) or distinct_ratio >= 0.88:
            usage["uniqueKeyCandidate"] = True
            confidence = max(confidence, 0.9)
    elif has_status:
        role = "status"
        tags.append("status")
        usage.update({"groupable": True})
        confidence = 0.82
    elif has_dimension and not (
        has_amount
        and not any(keyword in text for keyword in keywords.get("dimensionMeasureExceptions", ()))
    ):
        role = "dimension"
        tags.append("category")
        usage.update({"groupable": True})
        confidence = 0.76
    elif has_quantity:
        role = "measure"
        tags.append("quantity")
        usage.update({"aggregatable": True, "sortable": True})
        confidence = 0.78
    elif has_amount or numeric_ratio >= 0.92:
        role = "measure"
        tags.append("amount" if has_amount else "numeric")
        usage.update({"aggregatable": True, "sortable": True})
        confidence = 0.86 if numeric_ratio >= 0.75 or has_amount else 0.7
    elif field_type in {"number", "numeric", "currency", "percent"} or numeric_ratio >= 0.7:
        role = "measure"
        tags.append("numeric")
        usage.update({"aggregatable": True, "sortable": True})
        confidence = 0.7

    for rule in tag_rules:
        if str(rule.get("keyword") or "") not in text:
            continue
        tags.append(str(rule["tag"]))
        if rule.get("defaultAnalysisField"):
            usage["defaultAnalysisField"] = True
        if rule.get("promoteTextToDimension") and role == "text":
            role = "dimension"
            usage["groupable"] = True

    if role in {"dimension", "status"} and distinct_ratio > 0.75:
        usage["groupable"] = False
        confidence = min(confidence, 0.68)
        tags.append("high-cardinality")
    if field == "id":
        role = "identifier"
        usage.update({"joinable": False, "groupable": False, "uniqueKeyCandidate": False})
        tags.append("internal")

    return {
        "tableKey": table_key,
        "field": field,
        "role": role,
        "tags": sorted(set(tags)),
        "usage": usage,
        "confidence": round(confidence, 2),
        "source": "auto",
        "note": "",
    }


def infer_table_semantics(connection: sqlite3.Connection, table_key: str) -> list[dict[str, Any]]:
    columns = table_data_columns(connection, table_key)
    field_configs = load_field_config_map(connection, table_key)
    vocabulary = load_semantic_vocabulary()
    distinct_ratios = _sample_distinct_ratios(connection, table_key, columns)
    return [
        infer_field_semantic(
            connection,
            table_key,
            field,
            field_configs.get(field, {}),
            semantic_vocabulary=vocabulary,
            sampled_distinct_ratio=distinct_ratios.get(field, 0.0),
        )
        for field in columns
    ]


def upsert_semantics(connection: sqlite3.Connection, semantics: list[dict[str, Any]], overwrite_manual: bool = False) -> int:
    ensure_ai_metadata_tables(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    redefined = {}
    changed = 0
    profile_changes: list[tuple[str, str]] = []
    previous = {}
    for item in semantics:
        table_key = str(item.get("tableKey") or "").strip()
        field = str(item.get("field") or "").strip()
        role = str(item.get("role") or "text").strip()
        if not table_key or not field or role not in VALID_FIELD_ROLES:
            continue
        if table_key not in previous:
            previous[table_key] = {row["字段名"]: row for row in connection.execute(
                f'SELECT * FROM {quote_identifier(SEMANTIC_FIELD_TABLE)} WHERE "数据表键" = ?', (table_key,)
            ).fetchall()}
        existing = previous[table_key].get(field)
        if existing and str(existing["来源"] or "") == "manual" and not overwrite_manual:
            continue
        created_at = existing["创建时间"] if existing else timestamp
        attrs = {"字段角色": role, "语义标签JSON": dump_json(item.get("tags") if isinstance(item.get("tags"), list) else []),
                 "分析用途JSON": dump_json(item.get("usage") if isinstance(item.get("usage"), dict) else {}),
                 "置信度": float(item.get("confidence") or 0), "来源": str(item.get("source") or "auto"),
                 "备注": str(item.get("note") or "")}
        if existing and all(existing[key] == value for key, value in attrs.items()):
            # The receipt counts accepted inputs, including idempotent overwrites.
            changed += 1
            continue
        previous[table_key][field] = {**attrs, "创建时间": created_at}
        connection.execute(
            f"""
            INSERT INTO {quote_identifier(SEMANTIC_FIELD_TABLE)}
                ("数据表键", "字段名", "字段角色", "语义标签JSON", "分析用途JSON",
                 "置信度", "来源", "备注", "创建时间", "更新时间")
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT("数据表键", "字段名") DO UPDATE SET
                "字段角色" = excluded."字段角色",
                "语义标签JSON" = excluded."语义标签JSON",
                "分析用途JSON" = excluded."分析用途JSON",
                "置信度" = excluded."置信度",
                "来源" = excluded."来源",
                "备注" = excluded."备注",
                "更新时间" = excluded."更新时间"
            """,
            (table_key, field, *attrs.values(), created_at, timestamp),
        )
        if not existing or str(existing["字段角色"] or "") != role:
            profile_changes.append((table_key, field))
            redefined.setdefault(table_key, set()).add(field)
        changed += 1
    invalidate_field_profile_keys(connection, profile_changes)
    for table_key, fields in redefined.items():
        definitions_changed(connection, table_key, fields)
    return changed


def list_semantics(connection: sqlite3.Connection, table_key: str = "") -> list[dict[str, Any]]:
    if not table_exists(connection, SEMANTIC_FIELD_TABLE):
        return []
    params: list[Any] = []
    where_sql = ""
    if table_key:
        where_sql = "WHERE s.\"数据表键\" = ?"
        params.append(table_key)
    navigation_join = (
        f"LEFT JOIN {quote_identifier(NAV_TABLE)} n ON n.\"数据表键\" = s.\"数据表键\""
        if table_exists(connection, NAV_TABLE)
        else ""
    )
    field_join = (
        f"LEFT JOIN {quote_identifier(TABLE_FIELD_TABLE)} f "
        'ON f."数据表键" = s."数据表键" AND f."字段名" = s."字段名"'
        if table_exists(connection, TABLE_FIELD_TABLE)
        else ""
    )
    table_name_sql = 'COALESCE(n."模块名称", s."数据表键")' if navigation_join else 's."数据表键"'
    label_sql = 'COALESCE(f."显示名", s."字段名")' if field_join else 's."字段名"'
    field_order_sql = 'COALESCE(f."排序", 999999)' if field_join else 's."字段名"'
    rows = connection.execute(
        f"""
        SELECT s."数据表键", {table_name_sql} AS "数据表名称",
               s."字段名", {label_sql} AS "显示名",
               s."字段角色", s."语义标签JSON", s."分析用途JSON", s."置信度",
               s."来源", s."备注", s."更新时间"
        FROM {quote_identifier(SEMANTIC_FIELD_TABLE)} s
        {navigation_join}
        {field_join}
        {where_sql}
        ORDER BY s."数据表键", {field_order_sql}, s."字段名"
        """,
        params,
    ).fetchall()
    return [
        {
            "tableKey": row["数据表键"],
            "tableName": row["数据表名称"],
            "field": row["字段名"],
            "label": row["显示名"],
            "role": row["字段角色"],
            "tags": decode_nonnull_json_or_default(row["语义标签JSON"], []),
            "usage": decode_nonnull_json_or_default(row["分析用途JSON"], {}),
            "confidence": float(row["置信度"] or 0),
            "source": row["来源"],
            "note": row["备注"],
            "updatedAt": row["更新时间"],
        }
        for row in rows
    ]


def normalize_metric_key(name: str, table_key: str, field: str, aggregation: str) -> str:
    seed = f"{name}|{table_key}|{field}|{aggregation}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
    return f"metric_{digest}"


@dataclass
class _BasicMetricTableWriter:
    """Reuse validation fields while writing basic metrics to one table."""

    connection: sqlite3.Connection
    table_key: str
    fields: tuple[list[str], list[str]] | None = None

    def save(
        self,
        *,
        name: str,
        field: str = "",
        aggregation: str = "count",
        time_field: str = "",
        filters: list[dict[str, Any]] | None = None,
        fmt: dict[str, Any] | None = None,
        description: str = "",
        metric_key: str = "",
        source: str = "manual",
        domain_enhancement_source: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        connection = self.connection
        table_key = self.table_key
        if self.fields is None:
            ensure_ai_metadata_tables(connection)
        if aggregation not in VALID_METRIC_AGGREGATIONS:
            raise ValueError(f"不支持的指标聚合方式：{aggregation}")
        if self.fields is None:
            columns = table_columns(connection, table_key)
            if not columns:
                raise ValueError(f"数据表不存在：{table_key}")
            self.fields = (columns, analysis_field_names(connection, table_key, columns))
        columns, analysis_fields = self.fields
        if field and field not in analysis_fields:
            raise ValueError(f"指标字段不存在：{table_key}.{field}")
        if time_field and time_field not in columns:
            raise ValueError(f"时间字段不存在：{table_key}.{time_field}")
        if aggregation != "count" and not field:
            raise ValueError(f"{aggregation} 指标需要指定字段")
        metric_key = metric_key or normalize_metric_key(name, table_key, field, aggregation)
        timestamp = datetime.now().isoformat(timespec="seconds")
        existing = connection.execute(
            f"SELECT \"创建时间\", {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)} "
            f"FROM {quote_identifier(METRIC_TABLE)} WHERE \"指标键\" = ?",
            (metric_key,),
        ).fetchone()
        created_at = existing["创建时间"] if existing else timestamp
        provenance = resolve_domain_enhancement_source(
            domain_enhancement_source,
            existing[DOMAIN_ENHANCEMENT_SOURCE_COLUMN] if existing else None,
            actor=source,
            timestamp=timestamp,
        )
        connection.execute(
            f"""
            INSERT INTO {quote_identifier(METRIC_TABLE)}
                ("指标键", "指标名称", "数据表键", "指标类型", "指标字段", "聚合方式", "时间字段",
                 "公式文本", "公式ASTJSON", "依赖JSON", "筛选JSON", "格式JSON",
                 "描述", "启用", "来源", "Agent可管理", "领域增强来源JSON", "创建时间", "更新时间")
            VALUES (?, ?, ?, 'basic', ?, ?, ?, '', '{{}}', '{{}}', ?, ?, ?, 1, ?, 0, ?, ?, ?)
            ON CONFLICT("指标键") DO UPDATE SET
                "指标名称" = excluded."指标名称",
                "数据表键" = excluded."数据表键",
                "指标类型" = excluded."指标类型",
                "指标字段" = excluded."指标字段",
                "聚合方式" = excluded."聚合方式",
                "时间字段" = excluded."时间字段",
                "公式文本" = excluded."公式文本",
                "公式ASTJSON" = excluded."公式ASTJSON",
                "依赖JSON" = excluded."依赖JSON",
                "筛选JSON" = excluded."筛选JSON",
                "格式JSON" = excluded."格式JSON",
                "描述" = excluded."描述",
                "启用" = excluded."启用",
                "来源" = excluded."来源",
                "Agent可管理" = excluded."Agent可管理",
                "领域增强来源JSON" = excluded."领域增强来源JSON",
                "更新时间" = excluded."更新时间"
            """,
            (
                metric_key,
                name,
                table_key,
                field,
                aggregation,
                time_field,
                dump_json(filters or []),
                dump_json(fmt or {}),
                description,
                source,
                dump_domain_enhancement_source(provenance),
                created_at,
                timestamp,
            ),
        )
        return {
            "metricKey": metric_key,
            "name": name,
            "tableKey": table_key,
            "field": field,
            "aggregation": aggregation,
            "timeField": time_field,
            "filters": filters or [],
            "format": fmt or {},
            "description": description,
            "source": source,
            "domainEnhancementSource": provenance,
            "updatedAt": timestamp,
        }

def add_metric_definition(
    connection: sqlite3.Connection,
    *,
    name: str,
    table_key: str,
    field: str = "",
    aggregation: str = "count",
    time_field: str = "",
    filters: list[dict[str, Any]] | None = None,
    fmt: dict[str, Any] | None = None,
    description: str = "",
    metric_key: str = "",
    source: str = "manual",
    domain_enhancement_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _BasicMetricTableWriter(connection, table_key).save(
        name=name,
        field=field,
        aggregation=aggregation,
        time_field=time_field,
        filters=filters,
        fmt=fmt,
        description=description,
        metric_key=metric_key,
        source=source,
        domain_enhancement_source=domain_enhancement_source,
    )


def normalize_metric_formula_key(name: str, table_key: str, formula_text: str) -> str:
    seed = f"formula|{name}|{table_key}|{formula_text}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
    return f"metric_formula_{digest}"


def upsert_metric_formula_definition(
    connection: sqlite3.Connection,
    *,
    name: str,
    table_key: str,
    formula_text: str,
    time_field: str = "",
    filters: list[dict[str, Any]] | None = None,
    fmt: dict[str, Any] | None = None,
    description: str = "",
    metric_key: str = "",
    source: str = "manual",
    agent_managed: bool = False,
    enabled: bool = True,
    domain_enhancement_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ensure_ai_metadata_tables(connection)
    metric_name = str(name or "").strip()
    if not metric_name:
        raise ValueError("指标名称不能为空")
    if len(metric_name) > 80:
        raise ValueError("指标名称过长")
    expression_text = str(formula_text or "").strip()
    if not expression_text:
        raise ValueError("指标公式不能为空")
    columns = table_columns(connection, table_key)
    if not columns:
        raise ValueError(f"数据表不存在：{table_key}")
    if time_field and time_field not in columns:
        raise ValueError(f"时间字段不存在：{table_key}.{time_field}")
    analysis_fields = set(analysis_field_names(connection, table_key, columns))
    ast = parse_and_validate_formula(expression_text, mode="aggregate", available_fields=analysis_fields)
    dependencies = {"fields": ast_dependencies(ast)}
    metric_key = metric_key or normalize_metric_formula_key(metric_name, table_key, expression_text)
    timestamp = datetime.now().isoformat(timespec="seconds")
    existing = connection.execute(
        f"SELECT \"创建时间\", {quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)} "
        f"FROM {quote_identifier(METRIC_TABLE)} WHERE \"指标键\" = ?",
        (metric_key,),
    ).fetchone()
    created_at = existing["创建时间"] if existing else timestamp
    provenance = resolve_domain_enhancement_source(
        domain_enhancement_source,
        existing[DOMAIN_ENHANCEMENT_SOURCE_COLUMN] if existing else None,
        actor=source,
        timestamp=timestamp,
    )
    normalized_format = fmt if isinstance(fmt, dict) else {}
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(METRIC_TABLE)}
            ("指标键", "指标名称", "数据表键", "指标类型", "指标字段", "聚合方式", "时间字段",
             "公式文本", "公式ASTJSON", "依赖JSON", "筛选JSON", "格式JSON",
             "描述", "启用", "来源", "Agent可管理", "领域增强来源JSON", "创建时间", "更新时间")
        VALUES (?, ?, ?, 'formula', '', 'formula', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT("指标键") DO UPDATE SET
            "指标名称" = excluded."指标名称",
            "数据表键" = excluded."数据表键",
            "指标类型" = excluded."指标类型",
            "指标字段" = excluded."指标字段",
            "聚合方式" = excluded."聚合方式",
            "时间字段" = excluded."时间字段",
            "公式文本" = excluded."公式文本",
            "公式ASTJSON" = excluded."公式ASTJSON",
            "依赖JSON" = excluded."依赖JSON",
            "筛选JSON" = excluded."筛选JSON",
            "格式JSON" = excluded."格式JSON",
            "描述" = excluded."描述",
            "启用" = excluded."启用",
            "来源" = excluded."来源",
            "Agent可管理" = excluded."Agent可管理",
            "领域增强来源JSON" = excluded."领域增强来源JSON",
            "更新时间" = excluded."更新时间"
        """,
        (
            metric_key,
            metric_name,
            table_key,
            time_field,
            expression_text,
            dump_ast(ast),
            dump_json(dependencies),
            dump_json(filters or []),
            dump_json(normalized_format),
            description,
            1 if enabled else 0,
            source,
            1 if agent_managed else 0,
            dump_domain_enhancement_source(provenance),
            created_at,
            timestamp,
        ),
    )
    return {
        "metricKey": metric_key,
        "name": metric_name,
        "tableKey": table_key,
        "field": "",
        "aggregation": "formula",
        "metricType": "formula",
        "formulaText": expression_text,
        "formulaAst": ast,
        "dependencies": dependencies,
        "timeField": time_field,
        "filters": filters or [],
        "format": normalized_format,
        "description": description,
        "enabled": bool(enabled),
        "source": source,
        "agentManaged": bool(agent_managed),
        "domainEnhancementSource": provenance,
        "updatedAt": timestamp,
    }


def _metric_revision(connection, row) -> str:
    # Use the same row as the editor. Its identity distinguishes a delete/recreate
    # even when every editable field and the second-resolution timestamp match.
    scope = connection.descriptor
    if not scope.user_workspace_key or not scope.workspace_key:
        return ""
    definition = {key: row[key] for key in row.keys() if key != "数据表名称"}
    return sha256_compact_sorted_json([scope.user_workspace_key, scope.workspace_key, "metric-formula", definition])


def list_metrics(
    connection: sqlite3.Connection, table_key: str = "", enabled_only: bool = True, *, metric_key: str | None = None,
    for_dashboard_payload: bool = False,
) -> list[dict[str, Any]]:
    if not table_exists(connection, METRIC_TABLE):
        return []
    columns = set(table_columns(connection, METRIC_TABLE))

    def selected_column(name: str, fallback_sql: str) -> str:
        qualified = f"m.{quote_identifier(name)}"
        return qualified if name in columns else f"{fallback_sql} AS {quote_identifier(name)}"

    clauses = []
    params: list[Any] = []
    if table_key:
        clauses.append('m."数据表键" = ?')
        params.append(table_key)
    if enabled_only:
        clauses.append('m."启用" = 1')
    navigation_join = (
        f"LEFT JOIN {quote_identifier(NAV_TABLE)} n ON n.\"数据表键\" = m.\"数据表键\""
        if table_exists(connection, NAV_TABLE)
        else ""
    )
    table_name_sql = 'COALESCE(n."模块名称", m."数据表键")' if navigation_join else 'm."数据表键"'
    select_sql = f"""
        SELECT m."id", m."指标键", m."指标名称", m."数据表键", {table_name_sql} AS "数据表名称",
               {selected_column("指标类型", "'basic'")}, m."指标字段", m."聚合方式", m."时间字段",
               {selected_column("公式文本", "''")}, {selected_column("公式ASTJSON", "'{}'")},
               {selected_column("依赖JSON", "'{}'")}, m."筛选JSON", m."格式JSON",
               m."描述", m."启用", m."来源", {selected_column("Agent可管理", "0")},
               {selected_column(DOMAIN_ENHANCEMENT_SOURCE_COLUMN, "'{}'")}, m."更新时间"
        FROM {quote_identifier(METRIC_TABLE)} m
        {navigation_join}
    """

    def select_rows(filters: list[str], values: list[Any]) -> list[sqlite3.Row]:
        where_sql = f"WHERE {' AND '.join(filters)}" if filters else ""
        return connection.execute(
            f'{select_sql} {where_sql} ORDER BY m."数据表键", m."指标名称", m."id"', values,
        ).fetchall()

    if metric_key is None:
        rows = select_rows(clauses, params)
    else:
        rows = select_rows([*clauses, 'TRY_CAST(m."指标键" AS VARCHAR) = ?'], [*params, metric_key])
        if sum(row["指标键"] == metric_key for row in rows) > 1:
            # A reordered join can choose a different first row when old records or navigation labels tie.
            rows = select_rows(clauses, params)
    return [
        {
            "metricKey": row["指标键"],
            **({"metricRevision": _metric_revision(connection, row)}
               if for_dashboard_payload and row["指标类型"] == "formula" else {}),
            "name": row["指标名称"],
            "tableKey": row["数据表键"],
            "tableName": row["数据表名称"],
            "metricType": row["指标类型"] or "basic",
            "field": row["指标字段"],
            "aggregation": row["聚合方式"],
            "timeField": row["时间字段"],
            "formulaText": row["公式文本"],
            "formulaAst": decode_nonnull_json_or_default(row["公式ASTJSON"], {}),
            "dependencies": decode_nonnull_json_or_default(row["依赖JSON"], {}),
            "filters": decode_nonnull_json_or_default(row["筛选JSON"], []),
            "format": decode_nonnull_json_or_default(row["格式JSON"], {}),
            "description": row["描述"],
            "enabled": bool(row["启用"]),
            "source": row["来源"],
            "agentManaged": bool(row["Agent可管理"]),
            "domainEnhancementSource": domain_enhancement_source_from_row(row),
            "updatedAt": row["更新时间"],
        }
        for row in rows
        # Legacy insensitive collations and native non-text keys still require exact Python equality.
        if metric_key is None or row["指标键"] == metric_key
    ]


def read_metric(
    connection: sqlite3.Connection, metric_key: str, table_key: str = "", *, enabled_only: bool = True,
    for_dashboard_payload: bool = False,
) -> dict[str, Any] | None:
    """Read the first exact-key metric using the catalog's existing order and projection."""
    return next(iter(list_metrics(
        connection, table_key, enabled_only, metric_key=metric_key, for_dashboard_payload=for_dashboard_payload,
    )), None)


class MetricEditConflict(ValueError):
    code = "METRIC_EDIT_CONFLICT"


def metric_formula_edit_target(
    connection, table_key: str, metric_key: str, *, creating: bool, expected_revision: object,
) -> dict[str, Any] | None:
    # The unique key applies to the entire catalog, including disabled entries.
    current = read_metric(connection, metric_key, enabled_only=False, for_dashboard_payload=True)
    if creating:
        if current:
            raise MetricEditConflict("该公式指标已存在，未覆盖原指标。请更改名称后再预览并保存。")
        return None
    if not isinstance(expected_revision, str) or not expected_revision.strip():
        raise MetricEditConflict("缺少公式指标版本，本次操作未写入。请核对最新版本。")
    if (not current or current["tableKey"] != table_key
            or current.get("metricRevision") != expected_revision):
        raise MetricEditConflict("公式指标已在其他页面修改或删除，本次操作未写入。请核对最新版本。")
    return current


def infer_metric_definitions(
    connection: sqlite3.Connection,
    table_key: str,
    *,
    saved_semantics: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    semantics = list_semantics(connection, table_key) if saved_semantics is None else saved_semantics
    if not semantics:
        semantics = infer_table_semantics(connection, table_key)
    time_fields = [item for item in semantics if item["role"] == "time"]
    measures = [item for item in semantics if item["role"] == "measure" and item.get("usage", {}).get("aggregatable")]
    identifiers = [item for item in semantics if item["role"] == "identifier"]
    default_time = time_fields[0]["field"] if time_fields else ""
    proposals: list[dict[str, Any]] = [
        {
            "name": "记录数",
            "field": "",
            "aggregation": "count",
            "timeField": default_time,
            "format": {"type": "number"},
            "description": "当前数据源的明细行数量。",
        }
    ]
    for item in measures[:8]:
        field = item["field"]
        proposals.append(
            {
                "name": f"{item.get('label') or field}合计",
                "field": field,
                "aggregation": "sum",
                "timeField": default_time,
                "format": {"type": "currency" if "amount" in item.get("tags", []) else "number"},
                "description": f"对“{item.get('label') or field}”求和。",
            }
        )
    for item in identifiers[:4]:
        field = item["field"]
        if item.get("usage", {}).get("uniqueKeyCandidate") or any(tag in item.get("tags", []) for tag in ("talent", "product")):
            proposals.append(
                {
                    "name": f"{item.get('label') or field}去重数",
                    "field": field,
                    "aggregation": "count-distinct",
                    "timeField": default_time,
                    "format": {"type": "number"},
                    "description": f"统计“{item.get('label') or field}”的去重数量。",
                }
            )
    return [
        {
            "metricKey": normalize_metric_key(proposal["name"], table_key, proposal["field"], proposal["aggregation"]),
            "tableKey": table_key,
            **proposal,
            "filters": [],
            "source": "auto",
        }
        for proposal in proposals
    ]


def save_inferred_metric_definitions(
    connection: sqlite3.Connection, table_key: str, proposals: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    writer = _BasicMetricTableWriter(connection, table_key)
    return [
        writer.save(
            name=metric["name"],
            field=metric.get("field", ""),
            aggregation=metric.get("aggregation", "count"),
            time_field=metric.get("timeField", ""),
            filters=metric.get("filters", []),
            fmt=metric.get("format", {}),
            description=metric.get("description", ""),
            metric_key=metric.get("metricKey", ""),
            source="auto",
        )
        for metric in proposals
    ]


def prune_inferred_metric_definitions(
    connection: sqlite3.Connection, table_key: str, *, retained_metric_keys: Sequence[str] = (),
) -> None:
    """Delete automatic metrics for one table except the supplied keys."""
    sql = f'DELETE FROM {quote_identifier(METRIC_TABLE)} WHERE "数据表键" = ? AND "来源" = \'auto\''
    if retained_metric_keys:
        placeholders = ", ".join("?" for _ in retained_metric_keys)
        sql += f' AND "指标键" NOT IN ({placeholders})'
    connection.execute(sql, (table_key, *retained_metric_keys))


def save_llm_config(
    connection: sqlite3.Connection,
    *,
    provider: str = DEEPSEEK_PROVIDER,
    api_key: str = "",
    base_url: str = DEEPSEEK_BASE_URL,
    model: str = DEFAULT_DEEPSEEK_MODEL,
    match_model: str = LEGACY_DEEPSEEK_MATCH_MODEL,
    reasoning_effort: str = DEFAULT_DEEPSEEK_REASONING_EFFORT,
    thinking: bool = DEFAULT_DEEPSEEK_THINKING,
    project_root: Path | None = None,
    default_db_path: Path | None = None,
) -> dict[str, Any]:
    if provider not in VALID_LLM_PROVIDERS:
        raise ValueError(f"不支持的 LLM 提供方：{provider}")
    resolved_root = (project_root or LLM_PROJECT_ROOT).resolve()
    resolved_default_db = (default_db_path or resolved_root / LLM_DEFAULT_DB_PATH.name).resolve()
    if connection_uses_global_llm_config(connection, resolved_root, resolved_default_db):
        initialize_global_llm_config(resolved_root)
        payload = save_global_llm_config(
            resolved_root,
            api_key=api_key,
            model_variant=normalize_model_variant(model),
        )
        return public_llm_status(payload)

    ensure_local_secret_table(connection)
    existing = _load_legacy_llm_private_config(connection)
    key = api_key.strip() or str(existing.get("apiKey") or "")
    payload = {
        "provider": provider,
        "baseUrl": base_url.rstrip("/") or DEEPSEEK_BASE_URL,
        "model": model or DEFAULT_DEEPSEEK_MODEL,
        "matchModel": match_model or LEGACY_DEEPSEEK_MATCH_MODEL,
        "apiKey": key,
        "thinking": bool(thinking),
        "reasoningEffort": reasoning_effort or DEFAULT_DEEPSEEK_REASONING_EFFORT,
    }
    timestamp = datetime.now().isoformat(timespec="seconds")
    row = connection.execute(
        f"SELECT \"创建时间\" FROM {quote_identifier(LOCAL_SECRET_TABLE)} WHERE \"凭据键\" = ?",
        (LLM_CREDENTIAL_KEY,),
    ).fetchone()
    created_at = row["创建时间"] if row else timestamp
    upsert_local_secret_row(connection, LLM_CREDENTIAL_KEY, dump_json(payload), created_at, timestamp)
    return public_llm_status(payload, timestamp)


def _load_legacy_llm_private_config(connection: sqlite3.Connection) -> dict[str, Any]:
    row = read_local_secret_row(connection, LLM_CREDENTIAL_KEY)
    if not row:
        return {}
    payload = decode_nonnull_json_or_default(row["凭据JSON"], {})
    if not isinstance(payload, dict):
        return {}
    payload["updatedAt"] = row["更新时间"]
    return payload


def load_llm_private_config(
    connection: sqlite3.Connection,
    *,
    project_root: Path | None = None,
    default_db_path: Path | None = None,
) -> dict[str, Any]:
    resolved_root = (project_root or LLM_PROJECT_ROOT).resolve()
    resolved_default_db = (default_db_path or resolved_root / LLM_DEFAULT_DB_PATH.name).resolve()
    if connection_uses_global_llm_config(connection, resolved_root, resolved_default_db):
        return initialize_global_llm_config(resolved_root)["config"]
    return _load_legacy_llm_private_config(connection)


def public_llm_status(payload: dict[str, Any] | None = None, updated_at: str = "") -> dict[str, Any]:
    payload = payload or {}
    api_key = str(payload.get("apiKey") or "")
    model = str(payload.get("model") or DEFAULT_DEEPSEEK_MODEL)
    try:
        model_variant = normalize_model_variant(payload.get("modelVariant") or model)
    except ValueError:
        model_variant = DEFAULT_DEEPSEEK_MODEL_VARIANT
    return {
        "configured": bool(api_key),
        "provider": str(payload.get("provider") or DEEPSEEK_PROVIDER),
        "baseUrl": str(payload.get("baseUrl") or DEEPSEEK_BASE_URL),
        "model": model,
        "matchModel": str(payload.get("matchModel") or LEGACY_DEEPSEEK_MATCH_MODEL),
        "modelVariant": model_variant,
        "thinking": bool(payload.get("thinking", DEFAULT_DEEPSEEK_THINKING)),
        "reasoningEffort": str(payload.get("reasoningEffort") or DEFAULT_DEEPSEEK_REASONING_EFFORT),
        "apiKeyLength": len(api_key),
        "updatedAt": updated_at or str(payload.get("updatedAt") or ""),
    }


def load_llm_status(
    connection: sqlite3.Connection,
    *,
    project_root: Path | None = None,
    default_db_path: Path | None = None,
) -> dict[str, Any]:
    payload = load_llm_private_config(
        connection,
        project_root=project_root,
        default_db_path=default_db_path,
    )
    return public_llm_status(payload)


def existing_index_fields(connection: sqlite3.Connection, table_key: str) -> set[tuple[str, ...]]:
    if getattr(connection, "engine", "") != "duckdb":
        raise ValueError("业务索引管理仅支持 DuckDB 工作区")
    fields: set[tuple[str, ...]] = set()
    if not table_exists(connection, table_key):
        return fields
    return {
        index.columns
        for index in list_database_indexes(connection, table_key)
        if index.columns
    }


def _sample_distinct_ratios(
    connection: sqlite3.Connection,
    table_key: str,
    fields: list[str],
    *,
    limit: int = 1000,
) -> dict[str, float]:
    if not fields:
        return {}
    fields = list(dict.fromkeys(fields))
    aliases = [f"__distinct_{index}" for index in range(len(fields))]
    selected = ", ".join(quote_identifier(field) for field in fields)
    aggregates = ", ".join(
        "COUNT(DISTINCT NULLIF(TRIM(CAST("
        f"{quote_identifier(field)} AS VARCHAR)), '')) AS {quote_identifier(alias)}"
        for field, alias in zip(fields, aliases)
    )
    sample_limit = max(1, min(int(limit), 10_000))
    row = connection.execute(
        f"SELECT COUNT(*) AS {quote_identifier('__sample_rows')}, {aggregates} "
        f"FROM (SELECT {selected} FROM {quote_identifier(table_key)} "
        f"USING SAMPLE RESERVOIR ({sample_limit} ROWS) REPEATABLE (42))",
    ).fetchone()
    sample_rows = int(row["__sample_rows"] or 0)
    if sample_rows < 1:
        return {field: 0.0 for field in fields}
    return {
        field: min(1.0, float(row[alias] or 0) / sample_rows)
        for field, alias in zip(fields, aliases)
    }


def recommend_indexes(
    connection: sqlite3.Connection,
    table_key: str = "",
    *,
    table_facts: dict[str, tuple[list[str], int]] | None = None,
    saved_semantics: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Recommend indexes, sharing table facts and the explicit target's saved semantics when supplied."""
    if getattr(connection, "engine", "") != "duckdb":
        raise ValueError("业务索引推荐仅支持 DuckDB 工作区")
    targets = [module["tableKey"] for module in get_table_modules(connection)]
    if table_key:
        targets = [table_key]
    recommendations = []
    for target, occurrences in Counter(targets).items():
        columns = table_columns(connection, target)
        if not columns:
            continue
        estimated_rows = table_count(connection, target)
        if table_facts is not None:
            table_facts[target] = (columns, estimated_rows)
        if estimated_rows < 10_000:
            continue
        existing = existing_index_fields(connection, target)
        semantics = saved_semantics
        if semantics is None or target != table_key:
            semantics = list_semantics(connection, target)
        if not semantics:
            semantics = infer_table_semantics(connection, target)
        candidates = [
            item
            for item in semantics
            if item["field"] != "id"
            and item["field"] in columns
            and (item["field"],) not in existing
            and bool((item.get("usage") or {}).get("uniqueKeyCandidate"))
        ]
        distinct_ratios = _sample_distinct_ratios(
            connection,
            target,
            [str(item["field"]) for item in candidates],
        )
        first_recommendation = len(recommendations)
        for item in candidates:
            field = item["field"]
            usage = item.get("usage", {})
            distinct_ratio = distinct_ratios.get(field, 0.0)
            if distinct_ratio < 0.5:
                continue
            score = round(distinct_ratio * 100)
            reasons = [f"抽样高选择性 {distinct_ratio:.0%}"]
            if usage.get("joinable"):
                score += 40
                reasons.append("高选择性等值关联候选")
            recommendations.append(
                {
                    "tableKey": target,
                    "field": field,
                    "score": score,
                    "reasons": reasons,
                    "indexName": safe_index_name(target, field),
                    "strategy": "duckdb-art-equality",
                    "estimatedRows": estimated_rows,
                    "sampleDistinctRatio": round(distinct_ratio, 4),
                }
            )
        if occurrences > 1:
            # Keep published rows for each navigation alias without recomputing their shared table.
            table_recommendations = recommendations[first_recommendation:]
            for _ in range(occurrences - 1):
                recommendations.extend(deepcopy(table_recommendations))
    recommendations.sort(key=lambda item: (-item["score"], item["tableKey"], item["field"]))
    return recommendations


def safe_index_name(table_key: str, field: str) -> str:
    digest = hashlib.sha1(f"{table_key}:{field}".encode("utf-8")).hexdigest()[:8]
    slug = re.sub(r"[^0-9A-Za-z_]+", "_", field)[:24].strip("_") or "field"
    return f"idx_{table_key}_{slug}_{digest}"


@dataclass(frozen=True)
class RecommendedIndexPlan:
    table_key: str
    field: str
    index_name: str
    exists: bool

    def _identity(self) -> dict[str, Any]:
        return {"tableKey": self.table_key, "field": self.field, "indexName": self.index_name}

    def _sql(self) -> str:
        return (
            f"CREATE INDEX IF NOT EXISTS {quote_identifier(self.index_name)} "
            f"ON {quote_identifier(self.table_key)} ({quote_identifier(self.field)})"
        )

    def preview(self) -> dict[str, Any]:
        return {
            **self._identity(),
            "exists": self.exists,
            "willCreate": not self.exists,
            "strategy": "duckdb-art-equality",
            "sql": self._sql(),
        }

    def receipt(self, *, created: bool = False) -> dict[str, Any]:
        return {**self._identity(), "created": created}

    def apply(self, connection: sqlite3.Connection) -> dict[str, Any]:
        """Apply within the workspace transaction that read this plan."""
        if not self.exists:
            connection.execute(self._sql())
        return self.receipt(created=not self.exists)


def plan_recommended_index(
    connection: sqlite3.Connection, table_key: str, field: str,
) -> RecommendedIndexPlan:
    if getattr(connection, "engine", "") != "duckdb":
        raise ValueError("业务索引创建仅支持 DuckDB 工作区")
    if not table_exists(connection, table_key):
        raise ValueError(f"数据表不存在：{table_key}")
    if field not in table_columns(connection, table_key):
        raise ValueError(f"字段不存在：{table_key}.{field}")
    index_name = safe_index_name(table_key, field)
    return RecommendedIndexPlan(
        table_key, field, index_name, database_index_exists(connection, index_name, table_name=table_key),
    )


def normalize_relation_field_name(field: str) -> str:
    text = re.sub(r"[\s_\-./:：（）()]+", "", str(field or "").strip().lower())
    for old, new in relation_name_replacements().items():
        text = text.replace(old, new)
    return text


def sample_field_values(connection: sqlite3.Connection, table_key: str, field: str, limit: int = 160) -> set[str]:
    if not table_exists(connection, table_key) or field not in table_columns(connection, table_key):
        return set()
    rows = connection.execute(
        f"""
        SELECT DISTINCT {quote_identifier(field)} AS value
        FROM {quote_identifier(table_key)}
        WHERE {quote_identifier(field)} IS NOT NULL
          AND TRIM(CAST({quote_identifier(field)} AS TEXT)) <> ''
        LIMIT ?
        """,
        (max(1, int(limit)),),
    ).fetchall()
    return {str(row["value"]).strip() for row in rows if str(row["value"]).strip()}


MIN_MATCH_DISTINCT = 12
MIN_STRONG_COVERAGE = .70


def field_value_overlap(left: set[str], right: set[str]) -> dict[str, Any]:
    """Use the same two denominators for provisional samples and completed field scans."""
    shared = len(left & right)
    distinct = [len(left), len(right)]
    return {
        "shared": shared,
        "distinct": distinct,
        "coverage": [shared / count if count else 0.0 for count in distinct],
    }


def _relationship_evidence(
    values: dict[str, Any], relevance: int, *, verified: bool,
) -> dict[str, Any]:
    overlap = min(values["coverage"])
    evidence = relationship_candidate_evidence(relevance, overlap, samples_available=all(values["distinct"]))
    if verified:
        # A completed scan also measures type, grain and distinct support. Do not
        # interpret high coverage of a tiny code list as a strong relationship.
        confidence = values["confidence"] / 100
        if overlap < MIN_STRONG_COVERAGE:
            confidence = min(confidence, .89)
        evidence["confidence"] = confidence
        weak_support = min(values["distinct"]) < MIN_MATCH_DISTINCT or confidence < .70
        if values["review"] or (weak_support and evidence["evidenceStatus"] in ("strong", "supported")):
            evidence["evidenceStatus"] = "review-required"
        elif evidence["evidenceStatus"] == "strong" and confidence < .90:
            evidence["evidenceStatus"] = "supported"
    else:
        evidence["confidence"] = min(0.55, evidence["confidence"])
        evidence["evidenceStatus"] = "unverified"
    return {
        **evidence,
        "evidenceSource": "field-equivalence" if verified else "sample",
        "coverage": values["coverage"],
        "distinct": values["distinct"],
        "shared": values["shared"],
        "sampled": values.get("sampled", True),
        "overlapRatio": round(overlap, 4),
    }


def saved_relationship_signatures(connection: sqlite3.Connection) -> set[tuple[str, str, str, str]]:
    signatures: set[tuple[str, str, str, str]] = set()
    if not table_exists(connection, RELATION_TABLE):
        return signatures
    rows = connection.execute(
        f"""
        SELECT "左数据表键", "右数据表键", "字段映射JSON"
        FROM {quote_identifier(RELATION_TABLE)}
        """
    ).fetchall()
    for row in rows:
        left_table = str(row["左数据表键"] or "")
        right_table = str(row["右数据表键"] or "")
        mappings = decode_nonnull_json_or_default(row["字段映射JSON"], [])
        if not isinstance(mappings, list):
            continue
        for mapping in mappings:
            if not isinstance(mapping, dict):
                continue
            left_field = str(mapping.get("leftField") or "")
            right_field = str(mapping.get("rightField") or "")
            if left_table and right_table and left_field and right_field:
                signatures.add((left_table, right_table, left_field, right_field))
                signatures.add((right_table, left_table, right_field, left_field))
    return signatures


def relationship_candidate_fields(connection: sqlite3.Connection, table_key: str) -> list[dict[str, Any]]:
    semantics = list_semantics(connection, table_key)
    if not semantics:
        semantics = infer_table_semantics(connection, table_key)
    candidates = []
    for item in semantics:
        field = str(item.get("field") or "")
        if not field or field == "id":
            continue
        usage = item.get("usage") if isinstance(item.get("usage"), dict) else {}
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        role = str(item.get("role") or "")
        text = field.lower()
        if (
            role == "identifier"
            or usage.get("joinable")
            or usage.get("uniqueKeyCandidate")
            or any(keyword in text for keyword in semantic_keywords("relationshipCandidate"))
        ):
            candidates.append(item)
            continue
        if any(tag in tags for tag in relationship_candidate_tags()):
            candidates.append(item)
    return candidates


def relationship_name_score(left_field: str, right_field: str) -> tuple[int, list[str]]:
    left_name = normalize_relation_field_name(left_field)
    right_name = normalize_relation_field_name(right_field)
    reasons = []
    score = 0
    if left_name == right_name:
        score += 72
        reasons.append("字段名高度一致")
    elif left_name and right_name and (left_name in right_name or right_name in left_name):
        score += 42
        reasons.append("字段名包含关系")
    common_words = relationship_shared_keywords()
    shared = [word for word in common_words if word in left_name and word in right_name]
    if shared:
        score += min(30, 12 * len(shared))
        reasons.append(f"共同业务关键词：{'、'.join(shared)}")
    for rule in relationship_affinity_rules():
        keyword = str(rule.get("keyword") or "").strip()
        if keyword and keyword in left_name and keyword in right_name:
            score += int(rule.get("score") or 0)
            reason = str(rule.get("reason") or "").strip()
            if reason:
                reasons.append(reason)
            break
    return score, reasons


def recommend_relationships(connection: sqlite3.Connection, limit: int = 30) -> list[dict[str, Any]]:
    modules = get_table_modules(connection)
    module_by_table = {module["tableKey"]: module for module in modules}
    saved_signatures = saved_relationship_signatures(connection)
    table_keys = [module["tableKey"] for module in modules]
    first_position = {}
    for index, table_key in enumerate(table_keys):
        first_position.setdefault(table_key, index)
    evidence_by_tables = {}
    excluded = set()
    if table_exists(connection, EQUIVALENCE_TABLE):
        cache_store = EquivalenceStore(connection)
        excluded = {k for k, row in cache_store.records("decision").items() if row["status"] == "不等价"}
        order = {table: i for i, table in enumerate(module_by_table)}
        for row in cache_store.records("result").values():
            a, b = row["left"], row["right"]
            if a["tableKey"] not in order or b["tableKey"] not in order:
                continue
            if order[a["tableKey"]] > order[b["tableKey"]]:
                a, b = b, a
                row = {**row, "coverage": row["coverage"][::-1], "distinct": row["distinct"][::-1],
                           "nonempty": row.get("nonempty", [])[::-1]}
            evidence_by_tables.setdefault((a["tableKey"], b["tableKey"]), {})[(a["field"], b["field"])] = row

    candidates_by_table = {
        table_key: relationship_candidate_fields(connection, table_key)
        for table_key in first_position
    }
    columns_by_table = {
        table_key: [str(column) for column in table_columns(connection, table_key) if str(column) != "id"]
        for table_key in first_position
    }
    sampled_values = cache(partial(sample_field_values, connection))
    normalized_name = cache(normalize_relation_field_name)
    name_score = cache(relationship_name_score)
    recommendations: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()

    # The first occurrence of a left table already sees every later pair for
    # that table, including a self-pair when navigation includes an alias.
    for left_table, left_index in first_position.items():
        for right_table in dict.fromkeys(table_keys[left_index + 1:]):
            candidate_pairs = [
                (left_item, right_item)
                for left_item in candidates_by_table.get(left_table, [])
                for right_item in candidates_by_table.get(right_table, [])
            ]
            pair_fields = {
                (str(left_item.get("field") or ""), str(right_item.get("field") or ""))
                for left_item, right_item in candidate_pairs
            }
            right_columns_by_name: dict[str, list[str]] = {}
            for right_column in columns_by_table.get(right_table, []):
                normalized = normalized_name(right_column)
                if normalized:
                    right_columns_by_name.setdefault(normalized, []).append(right_column)
            for left_column in columns_by_table.get(left_table, []):
                normalized = normalized_name(left_column)
                for right_column in right_columns_by_name.get(normalized, []):
                    if (left_column, right_column) in pair_fields:
                        continue
                    candidate_pairs.append((
                        {"field": left_column, "usage": {"joinable": True}, "tags": ["exact-field-name"]},
                        {"field": right_column, "usage": {"joinable": True}, "tags": ["exact-field-name"]},
                    ))
                    pair_fields.add((left_column, right_column))
            known = evidence_by_tables.get((left_table, right_table), {})
            for a, b in sorted(known.keys() - pair_fields):
                candidate_pairs.append(({"field": a}, {"field": b}))
            for left_field_item, right_field_item in candidate_pairs:
                left_field = str(left_field_item.get("field") or "")
                right_field = str(right_field_item.get("field") or "")
                if not left_field or not right_field:
                    continue
                signature = (left_table, right_table, left_field, right_field)
                if signature in seen or signature in saved_signatures:
                    continue
                seen.add(signature)
                if excluded and field_pair_key(left_table, left_field, right_table, right_field) in excluded:
                    continue
                cached = known.get((left_field, right_field))
                score, name_reasons = name_score(left_field, right_field)
                reasons = list(name_reasons)
                left_usage = left_field_item.get("usage") if isinstance(left_field_item.get("usage"), dict) else {}
                right_usage = right_field_item.get("usage") if isinstance(right_field_item.get("usage"), dict) else {}
                left_tags = set(left_field_item.get("tags") if isinstance(left_field_item.get("tags"), list) else [])
                right_tags = set(right_field_item.get("tags") if isinstance(right_field_item.get("tags"), list) else [])

                if left_usage.get("uniqueKeyCandidate") or right_usage.get("uniqueKeyCandidate"):
                    score += 18
                    reasons.append("包含疑似唯一键")
                if left_usage.get("joinable") and right_usage.get("joinable"):
                    score += 18
                    reasons.append("两侧字段都适合关联")
                tag_overlap = sorted((left_tags & right_tags) - {"identifier"})
                if tag_overlap:
                    score += min(18, 8 * len(tag_overlap))
                    reasons.append(f"语义标签一致：{'、'.join(tag_overlap)}")
                if cached:
                    evidence = _relationship_evidence(cached, score, verified=True)
                    reasons = ["复用字段等价覆盖证据", *cached["reasons"]]
                    if cached["review"]:
                        reasons.append("请先复核字段等价结果")
                else:
                    if score < 55:
                        continue
                    values = field_value_overlap(
                        sampled_values(left_table, left_field), sampled_values(right_table, right_field),
                    )
                    score += round(min(values["coverage"]) * 38)
                    if score < 70:
                        continue
                    evidence = _relationship_evidence(values, score, verified=False)
                    reasons.insert(0, "字段等价待核验，当前仅有临时样本")
                    if min(values["distinct"]) < MIN_MATCH_DISTINCT:
                        reasons.append("非空不同值过少")
                support = min(evidence["distinct"])
                if support <= 1 or not evidence["shared"]:
                    # Constants and pairs without a common value cannot locate a record.
                    continue
                if support < MIN_MATCH_DISTINCT:
                    evidence["confidence"] = min(.09, evidence["confidence"])
                if cached and cached.get("nonempty") and not cached.get("sampled") and all(
                    n > distinct for n, distinct in zip(cached["nonempty"], cached["distinct"])
                ):
                    reasons.insert(0, "两侧都有重复值，请先核对组合条件或汇总后行数")
                    evidence["evidenceStatus"] = "review-required"
                    evidence["confidence"] = min(.59, evidence["confidence"])
                elif cached and cached.get("sampled"):
                    # A truncated set is coverage evidence, never a uniqueness proof.
                    reasons.insert(0, "仅能证明样本重合，请预览匹配键是否唯一、行数是否放大")
                    evidence["evidenceStatus"] = "review-required"
                    evidence["confidence"] = round(evidence["confidence"] * .69, 4)
                score = round(evidence["confidence"] * 150)
                left_name = module_by_table.get(left_table, {}).get("name", left_table)
                right_name = module_by_table.get(right_table, {}).get("name", right_table)
                map_arg = f"{left_field}:{right_field}"
                recommendations.append(
                    {
                        "leftTableKey": left_table,
                        "leftTableName": left_name,
                        "rightTableKey": right_table,
                        "rightTableName": right_name,
                        "fieldMappings": [{"leftField": left_field, "rightField": right_field}],
                        "joinType": "left",
                        "score": score,
                        "relevanceScore": score,
                        **evidence,
                        "existing": False,
                        "reasons": reasons,
                        "previewCommand": (
                            f"python bi_cli.py --json preview-relationship --left-table {left_table} "
                            f"--right-table {right_table} --map {map_arg}"
                        ),
                        "createCommand": (
                            f"python bi_cli.py add-relationship --name {left_name}-{right_name}关系 "
                            f"--left-table {left_table} --right-table {right_table} --map {map_arg}"
                        ),
                    }
                )

    recommendations.sort(
        key=lambda item: (
            bool(item["existing"]),
            -float(item["confidence"]),
            -float(item["overlapRatio"]),
            -min(item["distinct"]),
            item["leftTableKey"],
            item["rightTableKey"],
            item["fieldMappings"][0]["leftField"],
            item["fieldMappings"][0]["rightField"],
        )
    )
    return recommendations[: max(0, int(limit))]


def validate_ai_metadata(connection: sqlite3.Connection) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    ensure_ai_metadata_tables(connection)
    if not table_exists(connection, NAV_TABLE):
        return errors, warnings
    table_keys = {module["tableKey"] for module in get_table_modules(connection)}
    get_columns = cache(partial(table_columns, connection))
    calculated_errors, calculated_warnings = validate_calculated_fields(
        connection,
        table_keys,
        # A standalone read may see a newer catalog by the time metrics are checked.
        physical_columns_for=get_columns if connection.in_transaction else None,
    )
    errors.extend(calculated_errors)
    warnings.extend(calculated_warnings)
    get_analysis_fields = cache(lambda key: set(analysis_field_names(connection, key, get_columns(key))))
    if table_exists(connection, SEMANTIC_FIELD_TABLE):
        rows = connection.execute(
            f"SELECT \"数据表键\", \"字段名\", \"字段角色\" FROM {quote_identifier(SEMANTIC_FIELD_TABLE)}"
        ).fetchall()
        for row in rows:
            table_key = str(row["数据表键"] or "")
            field = str(row["字段名"] or "")
            if table_key not in table_keys:
                warnings.append(f"字段语义引用未导航的数据表：{table_key}")
                continue
            if field not in get_columns(table_key):
                errors.append(f"字段语义引用不存在字段：{table_key}.{field}")
            if str(row["字段角色"] or "") not in VALID_FIELD_ROLES:
                errors.append(f"字段语义角色无效：{table_key}.{field} -> {row['字段角色']}")
    if table_exists(connection, METRIC_TABLE):
        rows = connection.execute(
            f"""
            SELECT "指标键", "数据表键", "指标类型", "指标字段", "聚合方式",
                   "时间字段", "公式文本", "启用"
            FROM {quote_identifier(METRIC_TABLE)}
            """
        ).fetchall()
        for row in rows:
            if not bool(row["启用"]):
                continue
            metric_key = str(row["指标键"] or "")
            table_key = str(row["数据表键"] or "")
            metric_type = str(row["指标类型"] or "basic")
            columns = get_columns(table_key)
            if table_key not in table_keys or not columns:
                errors.append(f"指标定义引用不存在数据表：{metric_key} -> {table_key}")
                continue
            if metric_type not in VALID_METRIC_TYPES:
                errors.append(f"指标类型无效：{metric_key} -> {metric_type}")
                continue
            aggregation = str(row["聚合方式"] or "")
            field = str(row["指标字段"] or "")
            time_field = str(row["时间字段"] or "")
            analysis_fields = get_analysis_fields(table_key)
            if metric_type == "formula":
                try:
                    parse_and_validate_formula(
                        str(row["公式文本"] or ""),
                        mode="aggregate",
                        available_fields=analysis_fields,
                    )
                except FormulaError as error:
                    errors.append(f"指标公式无效：{metric_key} -> {error}")
            else:
                if aggregation not in VALID_METRIC_AGGREGATIONS:
                    errors.append(f"指标聚合方式无效：{metric_key} -> {aggregation}")
                if aggregation != "count" and not field:
                    errors.append(f"指标缺少字段：{metric_key}")
                if field and field not in analysis_fields:
                    errors.append(f"指标字段不存在：{metric_key} -> {table_key}.{field}")
            if time_field and time_field not in columns:
                errors.append(f"指标时间字段不存在：{metric_key} -> {table_key}.{time_field}")
    return errors, warnings


def prune_stale_ai_metadata(connection: sqlite3.Connection, apply: bool = True) -> dict[str, Any]:
    ensure_ai_metadata_tables(connection)
    active_table_keys = {module["tableKey"] for module in get_table_modules(connection) if module.get("tableKey")}
    get_columns = cache(partial(table_columns, connection))
    get_analysis_fields = cache(lambda key: set(analysis_field_names(connection, key, get_columns(key))))

    semantic_delete_ids: list[int] = []
    semantic_delete_fields: list[tuple[str, str]] = []
    metric_delete_ids: list[int] = []
    semantic_reasons: dict[str, int] = {}
    metric_reasons: dict[str, int] = {}

    def add_reason(bucket: dict[str, int], reason: str) -> None:
        bucket[reason] = bucket.get(reason, 0) + 1

    if table_exists(connection, SEMANTIC_FIELD_TABLE):
        rows = connection.execute(
            f"""
            SELECT "id", "数据表键", "字段名", "字段角色"
            FROM {quote_identifier(SEMANTIC_FIELD_TABLE)}
            """
        ).fetchall()
        for row in rows:
            table_key = str(row["数据表键"] or "")
            field = str(row["字段名"] or "")
            role = str(row["字段角色"] or "")
            reason = ""
            if table_key not in active_table_keys:
                reason = "not_in_navigation"
            else:
                columns = get_columns(table_key)
                if not columns:
                    reason = "missing_physical_table"
                elif field not in columns:
                    reason = "missing_field"
                elif role not in VALID_FIELD_ROLES:
                    reason = "invalid_role"
            if reason:
                semantic_delete_ids.append(int(row["id"]))
                semantic_delete_fields.append((table_key, field))
                add_reason(semantic_reasons, reason)

    if table_exists(connection, METRIC_TABLE):
        rows = connection.execute(
            f"""
            SELECT "id", "指标键", "数据表键", "指标类型", "指标字段", "聚合方式", "时间字段", "公式文本"
            FROM {quote_identifier(METRIC_TABLE)}
            """
        ).fetchall()
        for row in rows:
            table_key = str(row["数据表键"] or "")
            metric_type = str(row["指标类型"] or "basic")
            field = str(row["指标字段"] or "")
            aggregation = str(row["聚合方式"] or "")
            time_field = str(row["时间字段"] or "")
            reason = ""
            if table_key not in active_table_keys:
                reason = "not_in_navigation"
            else:
                columns = get_columns(table_key)
                analysis_fields = get_analysis_fields(table_key)
                if not columns:
                    reason = "missing_physical_table"
                elif metric_type not in VALID_METRIC_TYPES:
                    reason = "invalid_metric_type"
                elif metric_type == "formula":
                    try:
                        parse_and_validate_formula(
                            str(row["公式文本"] or ""),
                            mode="aggregate",
                            available_fields=analysis_fields,
                        )
                    except FormulaError:
                        reason = "invalid_formula"
                elif aggregation not in VALID_METRIC_AGGREGATIONS:
                    reason = "invalid_aggregation"
                elif aggregation != "count" and not field:
                    reason = "missing_metric_field"
                elif field and field not in analysis_fields:
                    reason = "missing_metric_field"
                elif time_field and time_field not in columns:
                    reason = "missing_time_field"
            if reason:
                metric_delete_ids.append(int(row["id"]))
                add_reason(metric_reasons, reason)

    if apply:
        if semantic_delete_ids:
            placeholders = ",".join("?" for _ in semantic_delete_ids)
            connection.execute(
                f"DELETE FROM {quote_identifier(SEMANTIC_FIELD_TABLE)} WHERE \"id\" IN ({placeholders})",
                semantic_delete_ids,
            )
            invalidate_field_profile_keys(connection, semantic_delete_fields)
        if metric_delete_ids:
            placeholders = ",".join("?" for _ in metric_delete_ids)
            connection.execute(
                f"DELETE FROM {quote_identifier(METRIC_TABLE)} WHERE \"id\" IN ({placeholders})",
                metric_delete_ids,
            )

    return {
        "applied": apply,
        "activeTables": sorted(active_table_keys),
        "deletedSemanticFields": len(semantic_delete_ids),
        "deletedMetrics": len(metric_delete_ids),
        "semanticReasons": semantic_reasons,
        "metricReasons": metric_reasons,
    }

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from bi_metadata import DEFAULT_USER_PREFERENCES, normalize_user_preferences
from deterministic_json import sha256_compact_sorted_json
from workspace_paths import credential_database_path


SETTING_SCOPES = ("global", "user", "workspace")
SETTING_KEYS = tuple(DEFAULT_USER_PREFERENCES)
GLOBAL_ONLY_SETTING_KEYS = frozenset({"talentPluginEnabled"})
GLOBAL_SCOPE_KEY = "global"
DOMAIN_DEFAULT_NONE_MIGRATION_KEY = "domain-enhancement-default-none-v1"
LEGACY_DOMAIN_ENHANCEMENT_PACK_KEY = "apparel-ecommerce"
_SETTINGS_LOCK = threading.RLock()


def _now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS setting_overrides (
            scope_type TEXT NOT NULL,
            scope_key TEXT NOT NULL,
            settings_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (scope_type, scope_key)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS settings_migrations (
            migration_key TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
        """
    )


def normalize_setting_overrides(value: Any) -> dict[str, Any]:
    payload = value if isinstance(value, dict) else {}
    normalized: dict[str, Any] = {}
    for key in SETTING_KEYS:
        if key not in payload:
            continue
        raw_value = payload[key]
        if key in {"themeKey", "domainEnhancementPackKey"}:
            text_value = str(raw_value or "").strip()
            if text_value:
                normalized[key] = text_value.lower() if key == "domainEnhancementPackKey" else text_value
            continue
        if isinstance(raw_value, bool):
            normalized[key] = raw_value
    return normalized


def _normalize_for_scope(scope: str, preferences: Any) -> dict[str, Any]:
    normalized = normalize_setting_overrides(preferences)
    if scope != "global":
        for global_key in GLOBAL_ONLY_SETTING_KEYS:
            normalized.pop(global_key, None)
    return normalized


def setting_overrides_intent_digest(scope: str, preferences: dict[str, Any]) -> str:
    """Bind a settings request to the values it can actually write at its scope."""
    return sha256_compact_sorted_json(_normalize_for_scope(scope, preferences))


def setting_scope_key(scope: str, user_workspace_key: str, workspace_key: str) -> str:
    if scope == "global":
        return GLOBAL_SCOPE_KEY
    if scope == "user":
        return user_workspace_key
    if scope == "workspace":
        return workspace_key
    raise ValueError(f"不支持的设置层级：{scope}")


def _write_overrides(
    connection: sqlite3.Connection,
    scope: str,
    scope_key: str,
    preferences: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO setting_overrides (scope_type, scope_key, settings_json, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(scope_type, scope_key) DO UPDATE SET
            settings_json = excluded.settings_json,
            updated_at = excluded.updated_at
        """,
        (scope, scope_key, json.dumps(preferences, ensure_ascii=False, separators=(",", ":")), _now_text()),
    )


def _count_settings_tables(connection: sqlite3.Connection) -> int:
    return int(connection.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ('setting_overrides', 'settings_migrations')"
    ).fetchone()[0])


def _domain_default_migration_applied(connection: sqlite3.Connection) -> bool:
    return connection.execute(
        "SELECT 1 FROM settings_migrations WHERE migration_key = ?",
        (DOMAIN_DEFAULT_NONE_MIGRATION_KEY,),
    ).fetchone() is not None


def _migrate_settings(connection: sqlite3.Connection) -> None:
    schema_table_count = _count_settings_tables(connection)
    if schema_table_count == 2 and _domain_default_migration_applied(connection):
        return
    if not connection.in_transaction:
        # Commit the fresh schema and its marker together so concurrent readers cannot mistake it for a legacy schema.
        connection.execute("BEGIN IMMEDIATE")
        schema_table_count = _count_settings_tables(connection)
    _ensure_schema(connection)
    if _domain_default_migration_applied(connection):
        return
    timestamp = _now_text()
    if schema_table_count:
        global_overrides = _read_overrides(connection, {"global": GLOBAL_SCOPE_KEY})["global"]
        if "domainEnhancementPackKey" not in global_overrides:
            global_overrides["domainEnhancementPackKey"] = LEGACY_DOMAIN_ENHANCEMENT_PACK_KEY
            _write_overrides(connection, "global", GLOBAL_SCOPE_KEY, global_overrides)
    connection.execute(
        "INSERT INTO settings_migrations (migration_key, applied_at) VALUES (?, ?)",
        (DOMAIN_DEFAULT_NONE_MIGRATION_KEY, timestamp),
    )


def ensure_settings_migrated(
    project_root: Path,
    default_db_path: Path,
    *,
    connection: sqlite3.Connection | None = None,
) -> None:
    target = credential_database_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _SETTINGS_LOCK:
        if connection is not None:
            _migrate_settings(connection)
            return
        with closing(sqlite3.connect(target, timeout=30)) as owned_connection:
            _migrate_settings(owned_connection)
            owned_connection.commit()


def initialize_user_workspace_settings(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> None:
    ensure_settings_migrated(project_root, default_db_path)
    target = credential_database_path(project_root)
    with _SETTINGS_LOCK, closing(sqlite3.connect(target, timeout=30)) as connection:
        preference = {"domainEnhancementPackKey": "none"}
        _write_overrides(connection, "user", user_workspace_key, preference)
        _write_overrides(connection, "workspace", workspace_key, preference)
        connection.commit()


def initialize_workspace_settings(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    mode: str,
    source_workspace_key: str,
) -> None:
    if mode == "clone":
        source_state = load_settings_state(project_root, default_db_path, user_workspace_key, source_workspace_key)
        pack_key = source_state["effective"]["domainEnhancementPackKey"]
    else:
        pack_key = "none"
    ensure_settings_migrated(project_root, default_db_path)
    target = credential_database_path(project_root)
    with _SETTINGS_LOCK, closing(sqlite3.connect(target, timeout=30)) as connection:
        _write_overrides(connection, "workspace", workspace_key, {"domainEnhancementPackKey": pack_key})
        connection.commit()


def clear_created_context_settings(
    project_root: Path,
    *,
    user_workspace_key: str | None = None,
    workspace_key: str | None = None,
) -> None:
    target = credential_database_path(project_root)
    if not target.exists():
        return
    with _SETTINGS_LOCK, closing(sqlite3.connect(target, timeout=30)) as connection:
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'setting_overrides' COLLATE NOCASE"
        ).fetchone() is None:
            return
        if user_workspace_key:
            connection.execute(
                "DELETE FROM setting_overrides WHERE scope_type = 'user' AND scope_key = ?",
                (user_workspace_key,),
            )
        if workspace_key:
            connection.execute(
                "DELETE FROM setting_overrides WHERE scope_type = 'workspace' AND scope_key = ?",
                (workspace_key,),
            )
        connection.commit()


def _decode_overrides(scope: str, value: Any) -> dict[str, Any]:
    try:
        return _normalize_for_scope(scope, json.loads(str(value or "{}")))
    except json.JSONDecodeError:
        return {}


def _read_overrides(
    connection: sqlite3.Connection,
    scope_keys: dict[str, str],
) -> dict[str, dict[str, Any]]:
    placeholders = ", ".join("(?, ?)" for _ in scope_keys)
    parameters = tuple(value for pair in scope_keys.items() for value in pair)
    # One SQLite statement gives every requested level the same read snapshot.
    stored = dict(connection.execute(
        f"""
        WITH requested(scope_type, scope_key) AS (VALUES {placeholders})
        SELECT requested.scope_type, (
            SELECT settings_json FROM setting_overrides AS saved
            WHERE saved.scope_type = requested.scope_type AND saved.scope_key = requested.scope_key
            LIMIT 1
        )
        FROM requested
        """,
        parameters,
    ).fetchall())
    return {scope: _decode_overrides(scope, stored[scope]) for scope in scope_keys}


def _settings_state_from_connection(
    connection: sqlite3.Connection,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    overrides = _read_overrides(connection, {
        scope: setting_scope_key(scope, user_workspace_key, workspace_key)
        for scope in SETTING_SCOPES
    })
    effective = dict(DEFAULT_USER_PREFERENCES)
    sources = {key: "default" for key in SETTING_KEYS}
    for scope in SETTING_SCOPES:
        for key, value in overrides[scope].items():
            effective[key] = value
            sources[key] = scope

    return {
        "effective": normalize_user_preferences(effective),
        "overrides": overrides,
        "sources": sources,
    }


def load_settings_state(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    target = credential_database_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _SETTINGS_LOCK, closing(sqlite3.connect(target, timeout=30)) as connection:
        ensure_settings_migrated(
            project_root,
            default_db_path,
            connection=connection,
        )
        state = _settings_state_from_connection(
            connection,
            user_workspace_key,
            workspace_key,
        )
        connection.commit()
    return state


def save_setting_overrides(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    scope: str,
    preferences: dict[str, Any],
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Save overrides, committing only when this function owns the connection."""
    if scope not in SETTING_SCOPES:
        raise ValueError(f"不支持的设置层级：{scope}")
    normalized = _normalize_for_scope(scope, preferences)
    target = credential_database_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    key = setting_scope_key(scope, user_workspace_key, workspace_key)

    def save(active_connection: sqlite3.Connection) -> dict[str, Any]:
        ensure_settings_migrated(
            project_root,
            default_db_path,
            connection=active_connection,
        )
        if normalized:
            _write_overrides(active_connection, scope, key, normalized)
        else:
            active_connection.execute(
                "DELETE FROM setting_overrides WHERE scope_type = ? AND scope_key = ?",
                (scope, key),
            )
        return _settings_state_from_connection(
            active_connection,
            user_workspace_key,
            workspace_key,
        )

    with _SETTINGS_LOCK:
        if connection is not None:
            return save(connection)
        with closing(sqlite3.connect(target, timeout=30)) as owned_connection:
            state = save(owned_connection)
            owned_connection.commit()
            return state


def clear_setting_overrides(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    scope: str,
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Clear overrides, committing only when this function owns the connection."""
    return save_setting_overrides(
        project_root,
        default_db_path,
        user_workspace_key,
        workspace_key,
        scope,
        {},
        connection=connection,
    )

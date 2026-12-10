from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from llm_client import DEEPSEEK_BASE_URL, DEEPSEEK_PROVIDER, DEFAULT_DEEPSEEK_REASONING_EFFORT, DEFAULT_DEEPSEEK_THINKING
from workspace_paths import credential_database_path, registry_path


GLOBAL_LLM_CONFIG_KEY = "deepseek-v4"
DEEPSEEK_MODEL_IDS = {
    "flash": "deepseek-v4-flash",
    "pro": "deepseek-v4-pro",
}
DEFAULT_DEEPSEEK_MODEL_VARIANT = "pro"
DEFAULT_DEEPSEEK_MODEL = DEEPSEEK_MODEL_IDS[DEFAULT_DEEPSEEK_MODEL_VARIANT]
LEGACY_DEEPSEEK_MATCH_MODEL = DEEPSEEK_MODEL_IDS["flash"]
DEEPSEEK_API_KEY_ENV_NAMES = ("DEEPSEEK_API_KEY", "DEEPSEEK_V4_API_KEY")
_LLM_CONFIG_LOCK = threading.RLock()


class GlobalLlmConfigChanged(ValueError):
    """The effective values differ from the configuration tested by the caller."""


def _now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def normalize_model_variant(value: Any, default: str = DEFAULT_DEEPSEEK_MODEL_VARIANT) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized:
        normalized = default
    for variant, model_id in DEEPSEEK_MODEL_IDS.items():
        if normalized in {variant, model_id}:
            return variant
    raise ValueError("DeepSeek V4 模型只支持 flash 或 pro")


def model_id_for_variant(value: Any) -> str:
    return DEEPSEEK_MODEL_IDS[normalize_model_variant(value)]


def _ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS global_llm_config (
            config_key TEXT PRIMARY KEY,
            api_key TEXT NOT NULL DEFAULT '',
            model_variant TEXT NOT NULL DEFAULT '{DEFAULT_DEEPSEEK_MODEL_VARIANT}',
            updated_at TEXT NOT NULL
        )
        """
    )


def _private_payload(api_key: str, model_variant: str, updated_at: str = "") -> dict[str, Any]:
    variant = normalize_model_variant(model_variant)
    model_id = DEEPSEEK_MODEL_IDS[variant]
    return {
        "provider": DEEPSEEK_PROVIDER,
        "baseUrl": DEEPSEEK_BASE_URL,
        "model": model_id,
        "matchModel": model_id,
        "modelVariant": variant,
        "apiKey": str(api_key or "").strip(),
        "thinking": DEFAULT_DEEPSEEK_THINKING,
        "reasoningEffort": DEFAULT_DEEPSEEK_REASONING_EFFORT,
        "updatedAt": str(updated_at or ""),
    }


def _load_global_llm_private_config(connection: sqlite3.Connection) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT api_key, model_variant, updated_at
        FROM global_llm_config
        WHERE config_key = ?
        """,
        (GLOBAL_LLM_CONFIG_KEY,),
    ).fetchone()
    if not row:
        return _private_payload("", DEFAULT_DEEPSEEK_MODEL_VARIANT)
    return _private_payload(str(row[0] or ""), str(row[1] or DEFAULT_DEEPSEEK_MODEL_VARIANT), str(row[2] or ""))


def load_global_llm_private_config(project_root: Path) -> dict[str, Any]:
    target = credential_database_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _LLM_CONFIG_LOCK, closing(sqlite3.connect(target, timeout=30)) as connection:
        _ensure_schema(connection)
        payload = _load_global_llm_private_config(connection)
        connection.commit()
    return payload


def environment_api_key() -> tuple[str, str]:
    for name in DEEPSEEK_API_KEY_ENV_NAMES:
        value = str(os.environ.get(name) or "").strip()
        if value:
            return value, name
    return "", ""


def _resolve_global_llm_config(
    existing: dict[str, Any],
    *,
    api_key: str,
    model_variant: str,
    updated_at: str,
) -> dict[str, Any]:
    environment_key, _ = environment_api_key()
    key = str(api_key or "").strip() or str(existing.get("apiKey") or "") or environment_key
    variant = model_variant or existing.get("modelVariant") or DEFAULT_DEEPSEEK_MODEL_VARIANT
    return _private_payload(key, variant, updated_at)


def build_global_llm_candidate(
    project_root: Path,
    *,
    api_key: str = "",
    model_variant: str = "",
) -> dict[str, Any]:
    existing = load_global_llm_private_config(project_root)
    return _resolve_global_llm_config(
        existing, api_key=api_key, model_variant=model_variant, updated_at=str(existing.get("updatedAt") or ""),
    )


def _persist_global_llm_config(connection: sqlite3.Connection, payload: Mapping[str, Any]) -> None:
    connection.execute(
        """
        INSERT INTO global_llm_config (config_key, api_key, model_variant, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(config_key) DO UPDATE SET
            api_key = excluded.api_key,
            model_variant = excluded.model_variant,
            updated_at = excluded.updated_at
        """,
        (
            GLOBAL_LLM_CONFIG_KEY,
            payload["apiKey"],
            payload["modelVariant"],
            payload["updatedAt"],
        ),
    )


def save_global_llm_config(
    project_root: Path,
    *,
    api_key: str = "",
    model_variant: str = "",
    connection: sqlite3.Connection | None = None,
    tested_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Save global LLM config, keeping any tested values and caller transaction together."""
    timestamp = _now_text()
    target = credential_database_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)

    def save(active_connection: sqlite3.Connection) -> dict[str, Any]:
        if tested_config is not None and not active_connection.in_transaction:
            active_connection.execute("BEGIN IMMEDIATE")
        _ensure_schema(active_connection)
        existing = _load_global_llm_private_config(active_connection)
        payload = _resolve_global_llm_config(
            existing, api_key=api_key, model_variant=model_variant, updated_at=timestamp,
        )
        if tested_config is not None and any(payload[key] != tested_config[key] for key in ("apiKey", "modelVariant")):
            raise GlobalLlmConfigChanged("全局模型配置已变化，请重新测试后保存")
        _persist_global_llm_config(active_connection, payload)
        return payload

    with _LLM_CONFIG_LOCK:
        if connection is not None:
            return save(connection)
        with closing(sqlite3.connect(target, timeout=30)) as owned_connection:
            payload = save(owned_connection)
            owned_connection.commit()
            return payload


def initialize_global_llm_config(
    project_root: Path,
) -> dict[str, Any]:
    existing = load_global_llm_private_config(project_root)
    if existing.get("apiKey"):
        return {"config": existing, "source": "global"}

    key, environment_name = environment_api_key()
    if not key:
        return {"config": existing, "source": "none"}

    target = credential_database_path(project_root)
    with _LLM_CONFIG_LOCK, closing(sqlite3.connect(target, timeout=30)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        _ensure_schema(connection)
        current = _load_global_llm_private_config(connection)
        if current.get("apiKey"):
            return {"config": current, "source": "global"}
        saved_variant = current.get("modelVariant") if current.get("updatedAt") else ""
        variant = normalize_model_variant(saved_variant or DEFAULT_DEEPSEEK_MODEL_VARIANT)
        saved = _resolve_global_llm_config(current, api_key=key, model_variant=variant, updated_at=_now_text())
        _persist_global_llm_config(connection, saved)
        connection.commit()
    return {
        "config": saved,
        "source": f"environment:{environment_name}",
    }


def _registered_database_paths(project_root: Path, default_db_path: Path) -> set[Path]:
    paths = {default_db_path.resolve()}
    target = registry_path(project_root)
    if not target.exists():
        return paths
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return paths
    for workspace in payload.get("workspaces", []):
        if not isinstance(workspace, dict):
            continue
        raw_path = str(workspace.get("databasePath") or "").strip()
        if not raw_path:
            continue
        database_path = Path(raw_path)
        if not database_path.is_absolute():
            database_path = project_root / database_path
        paths.add(database_path.resolve())
    return paths


def connection_database_path(connection: sqlite3.Connection) -> Path | None:
    row = connection.execute("PRAGMA database_list").fetchone()
    if not row:
        return None
    raw_path = str(row[2] or "").strip()
    return Path(raw_path).resolve() if raw_path else None


def connection_uses_global_llm_config(
    connection: sqlite3.Connection,
    project_root: Path,
    default_db_path: Path,
) -> bool:
    database_path = connection_database_path(connection)
    if database_path is None:
        return False
    return database_path in _registered_database_paths(project_root, default_db_path)

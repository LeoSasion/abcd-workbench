from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deterministic_json import sha256_compact_sorted_json
from workspace_paths import path_is_symlink_or_junction


ROOT = Path(__file__).resolve().parents[1]
WEB_AGENT_IDENTITY = "web-agent"
WEB_AGENT_CONTEXT_SCHEMA = "abcd-web-agent-context/v1"
WEB_AGENT_SKILL_ROOT = ROOT / ".agents" / "skills" / WEB_AGENT_IDENTITY
WEB_AGENT_ASSETS_ROOT = WEB_AGENT_SKILL_ROOT / "assets"
WEB_AGENT_CORE_VOCABULARY_PATH = WEB_AGENT_ASSETS_ROOT / "core" / "semantic_vocabulary.json"
WEB_AGENT_BUILTIN_DOMAIN_PACKS_ROOT = WEB_AGENT_ASSETS_ROOT / "domain-packs"
WEB_AGENT_BUILTIN_SOURCE_KEY = "builtin-web-agent-assets"
WEB_AGENT_CORE_SEMANTICS_SOURCE_KEY = "web-agent-core-semantics"
MAX_WEB_AGENT_CORE_SEMANTIC_BYTES = 512 * 1024


def canonical_resource_digest(value: Any) -> str:
    return f"sha256:{sha256_compact_sorted_json(value)}"


def _read_trusted_web_agent_asset(path: Path) -> str:
    if (
        path_is_symlink_or_junction(WEB_AGENT_SKILL_ROOT)
        or path_is_symlink_or_junction(WEB_AGENT_ASSETS_ROOT)
        or path_is_symlink_or_junction(path)
    ):
        raise ValueError("WebAgent 受信任资源不能经过链接或联接点")
    resolved_assets_root = WEB_AGENT_ASSETS_ROOT.resolve()
    resolved_path = path.resolve()
    if (
        not resolved_path.is_file()
        or resolved_assets_root not in resolved_path.parents
    ):
        raise ValueError("WebAgent 受信任资源路径无效")
    if resolved_path.stat().st_size > MAX_WEB_AGENT_CORE_SEMANTIC_BYTES:
        raise ValueError("WebAgent 公共语义资源超过大小上限")
    return resolved_path.read_text(encoding="utf-8")


def load_web_agent_core_semantic_vocabulary() -> dict[str, Any]:
    payload = json.loads(_read_trusted_web_agent_asset(WEB_AGENT_CORE_VOCABULARY_PATH))
    if (
        not isinstance(payload, dict)
        or set(payload) != {"version", "base"}
        or type(payload.get("version")) is not int
        or payload["version"] != 1
        or not isinstance(payload.get("base"), dict)
    ):
        raise ValueError("WebAgent 公共语义词汇版本无效")
    return payload


def web_agent_core_semantic_receipt() -> dict[str, Any]:
    payload = load_web_agent_core_semantic_vocabulary()
    return {
        "sourceKey": WEB_AGENT_CORE_SEMANTICS_SOURCE_KEY,
        "sourceType": "builtin",
        "readOnly": True,
        "version": int(payload["version"]),
        "resourceDigest": canonical_resource_digest(payload),
    }

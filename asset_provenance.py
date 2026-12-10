import json
import re
import sqlite3
from datetime import datetime
from typing import Any, Collection, Mapping

from sqlite_helpers import quote_identifier, table_columns, table_exists
from workspace_database import add_database_column
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    METRIC_TABLE,
    RELATION_TABLE,
    TABLE_VIEW_TABLE,
)


DOMAIN_ENHANCEMENT_SOURCE_COLUMN = "领域增强来源JSON"
DOMAIN_ENHANCEMENT_SOURCE_SCHEMA_VERSION = 1
PACK_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
SOURCE_STATES = {"active", "modified"}
SOURCE_ACTORS = {"manual", "agent", "system"}
SOURCE_TEXT_FIELDS = (
    "packKey",
    "packName",
    "packVersion",
    "providerKey",
    "sourceType",
    "contextDigest",
    "packDigest",
    "resourceDigest",
    "resourceType",
    "recipeKey",
    "capability",
)


class AssetProvenanceError(ValueError):
    pass


def _timestamp(value: str = "") -> str:
    return value or datetime.now().isoformat(timespec="seconds")


def _actor(value: Any) -> str:
    text = str(value or "manual").strip().lower()
    if text in {"human", "user"}:
        return "manual"
    if text in {"ai", "auto"}:
        return "agent"
    return text if text in SOURCE_ACTORS else "manual"


def parse_domain_enhancement_source(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except json.JSONDecodeError:
            return {}
    return dict(value) if isinstance(value, Mapping) else {}


def normalize_domain_enhancement_source(
    value: Any,
    *,
    timestamp: str = "",
) -> dict[str, Any]:
    payload = parse_domain_enhancement_source(value)
    if not payload:
        return {}
    schema_version = payload.get("schemaVersion", DOMAIN_ENHANCEMENT_SOURCE_SCHEMA_VERSION)
    if schema_version != DOMAIN_ENHANCEMENT_SOURCE_SCHEMA_VERSION:
        raise AssetProvenanceError(f"不支持的领域增强来源版本：{schema_version}")
    pack_key = str(payload.get("packKey") or "").strip().lower()
    if not PACK_KEY_PATTERN.fullmatch(pack_key):
        raise AssetProvenanceError("领域增强来源缺少有效 packKey")
    normalized: dict[str, Any] = {
        "schemaVersion": DOMAIN_ENHANCEMENT_SOURCE_SCHEMA_VERSION,
        "packKey": pack_key,
    }
    for key in SOURCE_TEXT_FIELDS[1:]:
        text = str(payload.get(key) or "").strip()
        if text:
            normalized[key] = text[:256]
    state = str(payload.get("state") or "active").strip().lower()
    normalized["state"] = state if state in SOURCE_STATES else "active"
    applied_at = str(payload.get("appliedAt") or "").strip()
    normalized["appliedAt"] = applied_at or _timestamp(timestamp)
    modified_at = str(payload.get("modifiedAt") or "").strip()
    if normalized["state"] == "modified" and modified_at:
        normalized["modifiedAt"] = modified_at
    last_modified_by = str(payload.get("lastModifiedBy") or "").strip().lower()
    if last_modified_by:
        normalized["lastModifiedBy"] = _actor(last_modified_by)
    return normalized


def resolve_domain_enhancement_source(
    incoming: Any,
    existing: Any = None,
    *,
    actor: Any = "manual",
    timestamp: str = "",
) -> dict[str, Any]:
    now = _timestamp(timestamp)
    normalized_existing = normalize_domain_enhancement_source(existing, timestamp=now)
    normalized_incoming = normalize_domain_enhancement_source(incoming, timestamp=now)
    normalized_actor = _actor(actor)
    if normalized_incoming:
        same_origin = normalized_existing and all(
            normalized_existing.get(key) == normalized_incoming.get(key)
            for key in ("providerKey", "packKey", "packVersion", "resourceType", "recipeKey")
        )
        if same_origin:
            normalized_incoming["appliedAt"] = normalized_existing.get("appliedAt") or normalized_incoming["appliedAt"]
            if normalized_existing.get("state") == "modified" or normalized_actor == "manual":
                normalized_incoming["state"] = "modified"
                normalized_incoming["modifiedAt"] = normalized_existing.get("modifiedAt") or normalized_incoming.get("modifiedAt") or now
                normalized_incoming["lastModifiedBy"] = (
                    "manual"
                    if normalized_actor == "manual"
                    else normalized_existing.get("lastModifiedBy") or normalized_actor
                )
                return normalized_incoming
        normalized_incoming["state"] = "active"
        normalized_incoming["lastModifiedBy"] = normalized_actor
        normalized_incoming.pop("modifiedAt", None)
        return normalized_incoming
    if not normalized_existing:
        return {}
    if normalized_actor == "manual":
        normalized_existing["state"] = "modified"
        normalized_existing["modifiedAt"] = now
        normalized_existing["lastModifiedBy"] = "manual"
    return normalized_existing


def dump_domain_enhancement_source(value: Any) -> str:
    normalized = normalize_domain_enhancement_source(value)
    return json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))


def ensure_domain_enhancement_source_column(
    connection: sqlite3.Connection, table_name: str, *, columns: Collection[str] | None = None,
) -> bool:
    """Prepare the provenance column, reusing the caller's columns for an existing table."""
    if columns is None:
        if not table_exists(connection, table_name):
            return False
        columns = table_columns(connection, table_name)
    if DOMAIN_ENHANCEMENT_SOURCE_COLUMN not in columns:
        add_database_column(
            connection,
            table_name,
            DOMAIN_ENHANCEMENT_SOURCE_COLUMN,
            "TEXT NOT NULL DEFAULT '{}'",
        )
    return True


def domain_enhancement_source_from_row(row: sqlite3.Row) -> dict[str, Any]:
    if DOMAIN_ENHANCEMENT_SOURCE_COLUMN not in row.keys():
        return {}
    return normalize_domain_enhancement_source(row[DOMAIN_ENHANCEMENT_SOURCE_COLUMN])


ASSET_SPECS = (
    ("relationship", RELATION_TABLE, "关系键", "关系名称", "左数据表键"),
    ("calculated-field", CALCULATED_FIELD_TABLE, "字段键", "显示名", "数据表键"),
    ("metric", METRIC_TABLE, "指标键", "指标名称", "数据表键"),
    ("table-view", TABLE_VIEW_TABLE, "视图键", "视图名称", "数据表键"),
    ("dashboard", DASHBOARD_CONFIG_TABLE, "配置键", "配置键", ""),
    ("dashboard-widget", DASHBOARD_WIDGET_TABLE, "模块键", "标题", "数据源键"),
)


def ensure_domain_enhancement_asset_columns(
    connection: sqlite3.Connection, *, prepared_tables: Collection[str] = (),
) -> set[str]:
    ready: set[str] = set()
    for _, table_name, _, _, _ in ASSET_SPECS:
        if table_name in prepared_tables or ensure_domain_enhancement_source_column(connection, table_name):
            ready.add(table_name)
    return ready


def _asset_status(
    source: Mapping[str, Any],
    installed_pack: Mapping[str, Any] | None,
    target_pack_key: str,
) -> str:
    if not installed_pack:
        return "missing"
    if target_pack_key != source.get("packKey"):
        return "inactive"
    expected_resource_digest = str(
        (installed_pack.get("resourceDigests") or {}).get(str(source.get("resourceType") or ""))
        or installed_pack.get("resourceDigest")
        or ""
    )
    if (
        str(source.get("packVersion") or "") != str(installed_pack.get("version") or "")
        or (source.get("packDigest") and source.get("packDigest") != installed_pack.get("packDigest"))
        or (source.get("resourceDigest") and expected_resource_digest and source.get("resourceDigest") != expected_resource_digest)
    ):
        return "upgrade-available"
    return "current"


def collect_domain_enhancement_impact(
    connection: sqlite3.Connection,
    pack_key: str,
    *,
    target_pack_key: str,
    installed_pack: Mapping[str, Any] | None,
) -> dict[str, Any]:
    prepared_tables = ensure_domain_enhancement_asset_columns(connection)
    source_column = quote_identifier(DOMAIN_ENHANCEMENT_SOURCE_COLUMN)
    source_pack_key = str(pack_key or "").strip().lower()
    target_key = str(target_pack_key or "none").strip().lower() or "none"
    assets: list[dict[str, Any]] = []
    for asset_type, table_name, key_column, name_column, table_key_column in ASSET_SPECS:
        if table_name not in prepared_tables:
            continue
        selected = [
            f"{quote_identifier(key_column)} AS asset_key",
            f"{quote_identifier(name_column)} AS asset_name",
            f"{source_column} AS source_json",
        ]
        if table_key_column:
            selected.append(f"{quote_identifier(table_key_column)} AS table_key")
        else:
            selected.append("'' AS table_key")
        # Other historical values still use the existing provenance parser.
        rows = connection.execute(
            f"SELECT {', '.join(selected)} FROM {quote_identifier(table_name)} "
            f"WHERE COALESCE(TRY_CAST({source_column} AS VARCHAR) NOT IN ('', '{{}}'), {source_column} IS NOT NULL)"
        ).fetchall()
        for row in rows:
            source = parse_domain_enhancement_source(row["source_json"])
            if not source or str(source.get("packKey") or "").lower() != source_pack_key:
                continue
            normalized = normalize_domain_enhancement_source(source)
            assets.append({
                "assetType": asset_type,
                "assetKey": str(row["asset_key"] or ""),
                "name": str(row["asset_name"] or row["asset_key"] or ""),
                "tableKey": str(row["table_key"] or ""),
                "status": _asset_status(normalized, installed_pack, target_key),
                "modified": normalized.get("state") == "modified",
                "source": normalized,
            })
    assets.sort(key=lambda item: (item["assetType"], item["name"], item["assetKey"]))
    statuses: dict[str, int] = {}
    asset_types: dict[str, int] = {}
    for asset in assets:
        statuses[asset["status"]] = statuses.get(asset["status"], 0) + 1
        asset_types[asset["assetType"]] = asset_types.get(asset["assetType"], 0) + 1
    transition = "unchanged"
    if source_pack_key and target_key != source_pack_key:
        transition = "disable" if target_key == "none" else "switch"
    elif statuses.get("upgrade-available"):
        transition = "upgrade"
    elif not installed_pack and source_pack_key:
        transition = "missing"
    warnings: list[str] = []
    if transition in {"disable", "switch"} and assets:
        warnings.append("已有资产会保留并继续可用，但后续不会再由原领域增强包定向维护。")
    if statuses.get("upgrade-available"):
        warnings.append("检测到资产来源版本或摘要与当前安装包不同；系统不会自动覆盖人工修改。")
    if statuses.get("missing"):
        warnings.append("来源包当前不可用；资产仍保留，但无法复现原配方或执行包级升级。")
    if any(asset["modified"] for asset in assets):
        warnings.append("部分资产已被人工修改；升级时必须逐项确认，不能批量静默覆盖。")
    return {
        "packKey": source_pack_key or "none",
        "targetPackKey": target_key,
        "transition": transition,
        "installedPack": {
            "packKey": str(installed_pack.get("packKey") or ""),
            "name": str(installed_pack.get("name") or ""),
            "version": str(installed_pack.get("version") or ""),
            "packDigest": str(installed_pack.get("packDigest") or ""),
            "resourceDigest": str(installed_pack.get("resourceDigest") or ""),
        } if installed_pack else None,
        "summary": {
            "total": len(assets),
            "modified": sum(1 for asset in assets if asset["modified"]),
            "byStatus": statuses,
            "byAssetType": asset_types,
        },
        "assets": assets,
        "warnings": warnings,
        "automaticMigration": False,
        "backupRequiredBeforeUpgrade": bool(assets and transition in {"upgrade", "switch"}),
    }

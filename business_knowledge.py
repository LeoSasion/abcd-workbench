from __future__ import annotations

import re
import sqlite3
import uuid
from copy import deepcopy
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

from sqlite_helpers import quote_identifier, table_exists
from stored_json import decode_coerced_json_or_default, encode_compact_stored_json


KNOWLEDGE_TABLE = "业务知识"
KNOWLEDGE_KINDS = frozenset({"business-rule", "analysis-note"})
KNOWLEDGE_STATUSES = frozenset({"draft", "active", "archived"})
KNOWLEDGE_SOURCES = frozenset({"manual", "agent", "imported"})


class BusinessKnowledgeError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def ensure_business_knowledge_table(connection: sqlite3.Connection) -> None:
    """Ensure the schema without changing the caller-owned transaction boundary."""
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(KNOWLEDGE_TABLE)} (
            "知识键" TEXT PRIMARY KEY,
            "类型" TEXT NOT NULL,
            "名称" TEXT NOT NULL,
            "正文" TEXT NOT NULL DEFAULT '',
            "结构JSON" TEXT NOT NULL DEFAULT '{{}}',
            "绑定对象JSON" TEXT NOT NULL DEFAULT '{{}}',
            "来源" TEXT NOT NULL DEFAULT 'manual',
            "状态" TEXT NOT NULL DEFAULT 'active',
            "启用" INTEGER NOT NULL DEFAULT 1,
            "优先级" INTEGER NOT NULL DEFAULT 50,
            "生效时间" TEXT NOT NULL DEFAULT '',
            "失效时间" TEXT NOT NULL DEFAULT '',
            "版本" INTEGER NOT NULL DEFAULT 1,
            "创建人" TEXT NOT NULL DEFAULT '',
            "更新人" TEXT NOT NULL DEFAULT '',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    connection.execute(
        f"""
        CREATE INDEX IF NOT EXISTS "idx_business_knowledge_active"
            ON {quote_identifier(KNOWLEDGE_TABLE)} ("状态", "启用", "优先级" DESC, "更新时间" DESC)
        """
    )
    connection.execute(
        f"""
        CREATE INDEX IF NOT EXISTS "idx_business_knowledge_kind"
            ON {quote_identifier(KNOWLEDGE_TABLE)} ("类型", "更新时间" DESC)
        """
    )


def _normalize_string_list(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def normalize_bindings(value: Mapping[str, Any] | None) -> dict[str, Any]:
    source = value if isinstance(value, Mapping) else {}
    fields: list[dict[str, str]] = []
    for item in source.get("fields") or []:
        if not isinstance(item, Mapping):
            continue
        table_key = str(item.get("tableKey") or "").strip()
        field = str(item.get("field") or "").strip()
        if table_key and field and {"tableKey": table_key, "field": field} not in fields:
            fields.append({"tableKey": table_key, "field": field})
    return {
        "tables": _normalize_string_list(source.get("tables")),
        "fields": fields,
        "metrics": _normalize_string_list(source.get("metrics")),
        "relationships": _normalize_string_list(source.get("relationships")),
        "dashboards": _normalize_string_list(source.get("dashboards")),
    }


def normalize_structure(value: Mapping[str, Any] | None) -> dict[str, Any]:
    source = deepcopy(dict(value)) if isinstance(value, Mapping) else {}
    if "aliases" in source:
        source["aliases"] = _normalize_string_list(source.get("aliases"))
    if "exceptions" in source:
        source["exceptions"] = _normalize_string_list(source.get("exceptions"))
    if "unit" in source:
        source["unit"] = str(source.get("unit") or "").strip()
    return source


def _validate_payload(payload: Mapping[str, Any], *, partial: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if not partial or "kind" in payload:
        kind = str(payload.get("kind") or "").strip()
        if kind not in KNOWLEDGE_KINDS:
            raise BusinessKnowledgeError("KNOWLEDGE_KIND_INVALID", "知识类型必须是业务规则或分析备注")
        result["kind"] = kind
    if not partial or "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise BusinessKnowledgeError("KNOWLEDGE_NAME_REQUIRED", "请输入知识名称")
        if len(name) > 120:
            raise BusinessKnowledgeError("KNOWLEDGE_NAME_TOO_LONG", "知识名称不能超过 120 字")
        result["name"] = name
    if not partial or "body" in payload:
        body = str(payload.get("body") or "").strip()
        if len(body) > 8000:
            raise BusinessKnowledgeError("KNOWLEDGE_BODY_TOO_LONG", "知识正文不能超过 8000 字")
        result["body"] = body
    if not partial or "structure" in payload:
        result["structure"] = normalize_structure(payload.get("structure") if isinstance(payload.get("structure"), Mapping) else {})
    if not partial or "bindings" in payload:
        result["bindings"] = normalize_bindings(payload.get("bindings") if isinstance(payload.get("bindings"), Mapping) else {})
    if not partial or "source" in payload:
        source = str(payload.get("source") or "manual").strip()
        if source not in KNOWLEDGE_SOURCES:
            raise BusinessKnowledgeError("KNOWLEDGE_SOURCE_INVALID", "知识来源无效")
        result["source"] = source
    if not partial or "status" in payload:
        status = str(payload.get("status") or "active").strip()
        if status not in KNOWLEDGE_STATUSES:
            raise BusinessKnowledgeError("KNOWLEDGE_STATUS_INVALID", "知识状态无效")
        result["status"] = status
    if not partial or "enabled" in payload:
        result["enabled"] = bool(payload.get("enabled", True))
    if not partial or "priority" in payload:
        try:
            priority = int(payload.get("priority", 50))
        except (TypeError, ValueError):
            raise BusinessKnowledgeError("KNOWLEDGE_PRIORITY_INVALID", "知识优先级必须是 0-100 的整数")
        if not 0 <= priority <= 100:
            raise BusinessKnowledgeError("KNOWLEDGE_PRIORITY_INVALID", "知识优先级必须是 0-100 的整数")
        result["priority"] = priority
    for api_key in ("effectiveAt", "expiresAt"):
        if not partial or api_key in payload:
            result[api_key] = str(payload.get(api_key) or "").strip()
    return result


def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "knowledgeKey": str(row["知识键"]),
        "kind": str(row["类型"]),
        "name": str(row["名称"]),
        "body": str(row["正文"] or ""),
        "structure": decode_coerced_json_or_default(row["结构JSON"], {}),
        "bindings": normalize_bindings(decode_coerced_json_or_default(row["绑定对象JSON"], {})),
        "source": str(row["来源"]),
        "status": str(row["状态"]),
        "enabled": bool(row["启用"]),
        "priority": int(row["优先级"]),
        "effectiveAt": str(row["生效时间"] or ""),
        "expiresAt": str(row["失效时间"] or ""),
        "version": int(row["版本"]),
        "createdBy": str(row["创建人"] or ""),
        "updatedBy": str(row["更新人"] or ""),
        "createdAt": str(row["创建时间"]),
        "updatedAt": str(row["更新时间"]),
    }


def get_knowledge(connection: sqlite3.Connection, knowledge_key: str) -> dict[str, Any] | None:
    if not table_exists(connection, KNOWLEDGE_TABLE):
        return None
    row = connection.execute(
        f"SELECT * FROM {quote_identifier(KNOWLEDGE_TABLE)} WHERE \"知识键\" = ?",
        (str(knowledge_key),),
    ).fetchone()
    return _row_to_item(row) if row else None


def list_knowledge(
    connection: sqlite3.Connection,
    *,
    kind: str = "",
    include_archived: bool = False,
    search: str = "",
) -> list[dict[str, Any]]:
    if not table_exists(connection, KNOWLEDGE_TABLE):
        return []
    where: list[str] = []
    values: list[Any] = []
    if kind:
        if kind not in KNOWLEDGE_KINDS:
            raise BusinessKnowledgeError("KNOWLEDGE_KIND_INVALID", "知识类型无效")
        where.append('"类型" = ?')
        values.append(kind)
    if not include_archived:
        where.append('"状态" <> ?')
        values.append("archived")
    normalized_search = search.strip()
    if normalized_search:
        where.append('(LOWER("名称") LIKE ? OR LOWER("正文") LIKE ?)')
        pattern = f"%{normalized_search.lower()}%"
        values.extend([pattern, pattern])
    sql = f"SELECT * FROM {quote_identifier(KNOWLEDGE_TABLE)}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += ' ORDER BY "状态" = \'active\' DESC, "优先级" DESC, "更新时间" DESC, "知识键"'
    return [_row_to_item(row) for row in connection.execute(sql, values).fetchall()]


def create_knowledge(
    connection: sqlite3.Connection,
    payload: Mapping[str, Any],
    *,
    actor: str = "",
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Create an entry; the caller owns commit and rollback."""
    ensure_business_knowledge_table(connection)
    values = _validate_payload(payload)
    knowledge_key = str(payload.get("knowledgeKey") or f"knowledge_{uuid.uuid4().hex}").strip()
    if get_knowledge(connection, knowledge_key):
        raise BusinessKnowledgeError("KNOWLEDGE_ALREADY_EXISTS", "知识键已经存在", status=409)
    created_at = timestamp or now_text()
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(KNOWLEDGE_TABLE)} (
            "知识键", "类型", "名称", "正文", "结构JSON", "绑定对象JSON", "来源", "状态",
            "启用", "优先级", "生效时间", "失效时间", "版本", "创建人", "更新人", "创建时间", "更新时间"
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
        """,
        (
            knowledge_key, values["kind"], values["name"], values["body"],
            encode_compact_stored_json(values["structure"]), encode_compact_stored_json(values["bindings"]),
            values["source"], values["status"], int(values["enabled"]),
            values["priority"], values["effectiveAt"], values["expiresAt"], actor, actor, created_at, created_at,
        ),
    )
    return get_knowledge(connection, knowledge_key) or {}


def _require_current_knowledge(
    connection: sqlite3.Connection,
    knowledge_key: str,
    expected_version: int | None,
) -> dict[str, Any]:
    current = get_knowledge(connection, knowledge_key)
    if not current:
        raise BusinessKnowledgeError("KNOWLEDGE_NOT_FOUND", "未找到业务知识", status=404)
    if expected_version is not None and int(expected_version) != current["version"]:
        raise BusinessKnowledgeError("KNOWLEDGE_VERSION_CONFLICT", "业务知识已被其他操作更新", status=409)
    return current


def update_knowledge(
    connection: sqlite3.Connection,
    knowledge_key: str,
    payload: Mapping[str, Any],
    *,
    actor: str = "",
    expected_version: int | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Update an entry; the caller owns commit and rollback."""
    current = _require_current_knowledge(connection, knowledge_key, expected_version)
    changes = _validate_payload(payload, partial=True)
    if not changes:
        return current
    merged = {**current, **changes}
    updated_at = timestamp or now_text()
    connection.execute(
        f"""
        UPDATE {quote_identifier(KNOWLEDGE_TABLE)}
        SET "类型" = ?, "名称" = ?, "正文" = ?, "结构JSON" = ?, "绑定对象JSON" = ?,
            "来源" = ?, "状态" = ?, "启用" = ?, "优先级" = ?, "生效时间" = ?, "失效时间" = ?,
            "版本" = "版本" + 1, "更新人" = ?, "更新时间" = ?
        WHERE "知识键" = ?
        """,
        (
            merged["kind"], merged["name"], merged["body"],
            encode_compact_stored_json(merged["structure"]), encode_compact_stored_json(merged["bindings"]),
            merged["source"], merged["status"], int(merged["enabled"]), merged["priority"],
            merged["effectiveAt"], merged["expiresAt"], actor, updated_at, knowledge_key,
        ),
    )
    return get_knowledge(connection, knowledge_key) or {}


def delete_knowledge(
    connection: sqlite3.Connection,
    knowledge_key: str,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Delete an entry; the caller owns commit and rollback."""
    current = _require_current_knowledge(connection, knowledge_key, expected_version)
    connection.execute(f"DELETE FROM {quote_identifier(KNOWLEDGE_TABLE)} WHERE \"知识键\" = ?", (knowledge_key,))
    return current


def _binding_scope(item: Mapping[str, Any]) -> tuple[set[str], set[tuple[str, str]], set[str], set[str], set[str]]:
    bindings = normalize_bindings(item.get("bindings") if isinstance(item.get("bindings"), Mapping) else {})
    return (
        set(bindings["tables"]),
        {(entry["tableKey"], entry["field"]) for entry in bindings["fields"]},
        set(bindings["metrics"]),
        set(bindings["relationships"]),
        set(bindings["dashboards"]),
    )


def _is_effective(item: Mapping[str, Any], timestamp: str) -> bool:
    if item.get("status") != "active" or not item.get("enabled"):
        return False
    effective_at = str(item.get("effectiveAt") or "")
    expires_at = str(item.get("expiresAt") or "")
    return (not effective_at or effective_at <= timestamp) and (not expires_at or expires_at > timestamp)


def _prompt_terms(prompt: str) -> set[str]:
    text = str(prompt or "").strip().lower()
    terms = {text} if text else set()
    terms.update(part for part in re.split(r"[\s,，。；;：:、/\\()（）<>《》\[\]【】]+", text) if len(part) >= 2)
    return terms


def _knowledge_score(
    item: Mapping[str, Any],
    *,
    prompt_terms: set[str],
    table_keys: set[str],
    fields: set[tuple[str, str]],
    metric_keys: set[str],
    relationship_keys: set[str],
    dashboard_key: str,
) -> tuple[int, list[str]] | None:
    bound_tables, bound_fields, bound_metrics, bound_relationships, bound_dashboards = _binding_scope(item)
    has_bindings = bool(bound_tables or bound_fields or bound_metrics or bound_relationships or bound_dashboards)
    direct_reasons: list[str] = []
    if bound_fields & fields:
        direct_reasons.append("字段范围一致")
    if bound_tables & table_keys:
        direct_reasons.append("数据表范围一致")
    if bound_metrics & metric_keys:
        direct_reasons.append("指标范围一致")
    if bound_relationships & relationship_keys:
        direct_reasons.append("关系范围一致")
    if dashboard_key and dashboard_key in bound_dashboards:
        direct_reasons.append("仪表盘范围一致")
    if has_bindings and not direct_reasons:
        return None
    searchable = " ".join([
        str(item.get("name") or ""),
        str(item.get("body") or ""),
        " ".join(_normalize_string_list((item.get("structure") or {}).get("aliases") if isinstance(item.get("structure"), Mapping) else [])),
    ]).lower()
    term_matches = sorted(term for term in prompt_terms if term and term in searchable)
    score = int(item.get("priority") or 0)
    score += len(direct_reasons) * 100
    score += min(len(term_matches), 5) * 20
    if item.get("kind") == "business-rule":
        score += 40
    if not has_bindings:
        score += 5
    reasons = [*direct_reasons, *([f"问题命中：{'、'.join(term_matches[:3])}"] if term_matches else [])]
    if not reasons and item.get("kind") == "analysis-note":
        return None
    if not reasons:
        reasons.append("当前沙盒全局规则")
    return score, reasons


def _context_entry_text(item: Mapping[str, Any]) -> str:
    structure = item.get("structure") if isinstance(item.get("structure"), Mapping) else {}
    details = [str(item.get("body") or "").strip()]
    if structure.get("unit"):
        details.append(f"单位：{structure['unit']}")
    if structure.get("formulaHint"):
        details.append(f"计算提示：{structure['formulaHint']}")
    if structure.get("exceptions"):
        details.append(f"例外：{'；'.join(_normalize_string_list(structure['exceptions']))}")
    return "；".join(part for part in details if part)


def build_business_context(
    connection: sqlite3.Connection,
    *,
    prompt: str,
    table_keys: Iterable[str] = (),
    fields: Iterable[Mapping[str, Any] | tuple[str, str]] = (),
    metric_keys: Iterable[str] = (),
    relationship_keys: Iterable[str] = (),
    dashboard_key: str = "",
    semantic_assets: Iterable[Mapping[str, Any]] = (),
    character_budget: int = 6000,
    timestamp: str | None = None,
) -> dict[str, Any]:
    at = timestamp or now_text()
    normalized_fields: set[tuple[str, str]] = set()
    for item in fields:
        if isinstance(item, Mapping):
            table_key = str(item.get("tableKey") or "")
            field = str(item.get("field") or "")
        else:
            table_key, field = item
        if table_key and field:
            normalized_fields.add((table_key, field))
    scope = {
        "tableKeys": {str(item) for item in table_keys if str(item)},
        "fields": normalized_fields,
        "metricKeys": {str(item) for item in metric_keys if str(item)},
        "relationshipKeys": {str(item) for item in relationship_keys if str(item)},
        "dashboardKey": str(dashboard_key or ""),
    }
    scored: list[tuple[int, dict[str, Any], list[str]]] = []
    for item in list_knowledge(connection, include_archived=False):
        if not _is_effective(item, at):
            continue
        score_result = _knowledge_score(
            item,
            prompt_terms=_prompt_terms(prompt),
            table_keys=scope["tableKeys"],
            fields=scope["fields"],
            metric_keys=scope["metricKeys"],
            relationship_keys=scope["relationshipKeys"],
            dashboard_key=scope["dashboardKey"],
        )
        if score_result:
            score, reasons = score_result
            scored.append((score, item, reasons))

    assets = [deepcopy(dict(item)) for item in semantic_assets if isinstance(item, Mapping)]
    assets.sort(key=lambda item: (int(item.get("priority") or 0), str(item.get("name") or "")), reverse=True)
    scored.sort(key=lambda entry: (entry[0], entry[1]["kind"] == "business-rule", entry[1]["updatedAt"]), reverse=True)

    entries: list[dict[str, Any]] = []
    used = 0
    omitted = 0
    for asset in assets:
        text = str(asset.get("text") or asset.get("body") or "").strip()
        size = len(text) + len(str(asset.get("name") or "")) + 20
        if used + size > character_budget:
            omitted += 1
            continue
        entries.append({**asset, "sourceType": "semantic-asset", "text": text})
        used += size
    for score, item, reasons in scored:
        text = _context_entry_text(item)
        size = len(text) + len(item["name"]) + 40
        if used + size > character_budget:
            omitted += 1
            continue
        entries.append({
            "sourceType": "business-knowledge",
            "knowledgeKey": item["knowledgeKey"],
            "kind": item["kind"],
            "name": item["name"],
            "text": text,
            "bindings": item["bindings"],
            "score": score,
            "reasons": reasons,
            "version": item["version"],
            "updatedAt": item["updatedAt"],
        })
        used += size
    return {
        "schema": "business-context/v1",
        "entries": entries,
        "receipt": {
            "matchedCount": len(entries),
            "omittedCount": omitted,
            "characterBudget": character_budget,
            "characterUsed": used,
            "knowledgeKeys": [item["knowledgeKey"] for item in entries if item.get("knowledgeKey")],
            "references": [
                {
                    "sourceType": str(item.get("sourceType") or ""),
                    "knowledgeKey": str(item.get("knowledgeKey") or ""),
                    "kind": str(item.get("kind") or ""),
                    "name": str(item.get("name") or ""),
                }
                for item in entries
                if item.get("name")
            ],
            "generatedAt": at,
        },
    }

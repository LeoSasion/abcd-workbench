from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from deterministic_json import sha256_compact_sorted_json
from import_dashboard_data import (
    IMPORT_JOB_TABLE,
    ImportValidationError,
    get_import_job_log,
    insert_import_job,
    read_uploaded_table,
)
from product_hardening import record_audit_event
from relationship_tools import RELATIONSHIP_REFERENCE_SOURCES, datetime_expr, load_relationships, table_has_unique_key
from semantic_vocabulary import semantic_keywords
from sqlite_helpers import quote_identifier, stripped_text_sql, row_to_dict, table_columns, table_count, table_exists
from storage_engine import sha256_file
from stored_json import contains_any_json_string, decode_coerced_json_object_or_empty
from workspace_database import add_database_column
from workspace_schema import DASHBOARD_WIDGET_TABLE, NAV_TABLE, RELATION_TABLE, TALENT_MAP_TABLE


TALENT_IMPORT_PREVIEW_TTL_SECONDS = 300.0
_TALENT_IMPORT_PREVIEW_LOCK = threading.Lock()
_TALENT_IMPORT_PREVIEWS: dict[str, dict[str, Any]] = {}
_TARGET_FIELDS = ("达人昵称", "视频账号")
_MAPPING_KEYS = ("talentId", "nickname", "videoAccount")
_AUTO_MAPPING_CANDIDATES = {
    "talentId": ("达人ID", "达人Id", "达人id", "作者ID", "作者Id", "创作者ID", "用户ID", "UID", "uid"),
    "nickname": ("达人昵称", "达人名称", "主播昵称", "作者昵称", "达人名", "昵称"),
    "videoAccount": ("视频账号", "抖音账号", "内容账号", "账号"),
}


class TalentImportError(Exception):
    code = "TALENT_IMPORT_INVALID"
    http_status = 400

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = dict(details or {})


class TalentImportPreviewExpired(TalentImportError):
    code = "TALENT_IMPORT_PREVIEW_EXPIRED"
    http_status = 409


class TalentImportPreviewScopeError(TalentImportError):
    code = "TALENT_IMPORT_PREVIEW_SCOPE"
    http_status = 409


class TalentImportPreviewMismatch(TalentImportError):
    code = "TALENT_IMPORT_PREVIEW_MISMATCH"
    http_status = 409


class TalentImportPreviewInUse(TalentImportError):
    code = "TALENT_IMPORT_PREVIEW_IN_USE"
    http_status = 409


class TalentImportTargetStale(TalentImportError):
    code = "TALENT_IMPORT_TARGET_STALE"
    http_status = 409


class TalentImportConflictAborted(TalentImportError):
    code = "TALENT_IMPORT_CONFLICT_ABORTED"
    http_status = 409


class TalentImportTransactionActive(TalentImportError):
    code = "TALENT_IMPORT_TRANSACTION_ACTIVE"
    http_status = 409


class TalentImportRequestConflict(TalentImportError):
    code = "TALENT_IMPORT_REQUEST_CONFLICT"
    http_status = 409


def _talent_import_job_key(user_workspace_key: str, workspace_key: str, request_key: str) -> str:
    value = f"{user_workspace_key}|{workspace_key}|{request_key}"
    return "talent_import_" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _talent_import_response_from_job(connection: sqlite3.Connection, job: dict[str, Any]) -> dict[str, Any]:
    details = job.get("result") if isinstance(job.get("result"), dict) else {}
    public_result = {
        "jobKey": str(job.get("jobKey") or ""),
        "filename": str(job.get("filename") or ""),
        "sourceRows": int(details.get("sourceRows") or job.get("importedRows") or 0),
        "validRows": int(details.get("validRows") or job.get("importedRows") or 0),
        "importedRows": int(job.get("importedRows") or 0),
        "insertedRows": int(job.get("insertedRows") or 0),
        "updatedRows": int(job.get("updatedRows") or 0),
        "overwrittenRows": int(job.get("overwrittenRows") or 0),
        "skippedRows": int(job.get("skippedRows") or 0),
        "duplicateRowsInFile": int(job.get("duplicateRowsInFile") or 0),
        "emptyKeyRows": int(job.get("emptyKeyRows") or 0),
        "conflicts": int(details.get("conflicts") or 0),
        "decision": str(details.get("decision") or job.get("conflictRule") or "keep"),
        "beforeRows": int(job.get("beforeRows") or 0),
        "afterRows": int(job.get("afterRows") or 0),
        "fileDigest": str(details.get("fileDigest") or ""),
    }
    return {
        "talentMap": load_talent_map_rows(connection),
        "importResult": public_result,
        "sourceCleanupCandidates": [],
    }


def ensure_talent_map_table(connection: sqlite3.Connection) -> None:
    if not table_exists(connection, TALENT_MAP_TABLE):
        connection.execute(
            f"""
            CREATE TABLE {quote_identifier(TALENT_MAP_TABLE)} (
                "达人ID" TEXT PRIMARY KEY,
                "达人昵称" TEXT NOT NULL DEFAULT '',
                "视频账号" TEXT NOT NULL DEFAULT '',
                "抖音昵称" TEXT NOT NULL DEFAULT '',
                "抖音同步状态" TEXT NOT NULL DEFAULT '',
                "抖音同步时间" TEXT NOT NULL DEFAULT '',
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL
            )
            """
        )
    columns = set(table_columns(connection, TALENT_MAP_TABLE))
    for column_name in ("视频账号", "抖音昵称", "抖音同步状态", "抖音同步时间"):
        if column_name not in columns:
            add_database_column(
                connection,
                TALENT_MAP_TABLE,
                column_name,
                "TEXT NOT NULL DEFAULT ''",
            )
    if not table_has_unique_key(connection, TALENT_MAP_TABLE, ("达人ID",)):
        raise ValueError("历史达人映射的达人ID缺少唯一约束；请先备份并完成去重迁移，再启用同步")


_TALENT_MAP_ROW_SQL = (
    'SELECT "达人ID", "达人昵称", "视频账号", "抖音昵称", "抖音同步状态", "抖音同步时间", "创建时间", "更新时间" '
    f'FROM {quote_identifier(TALENT_MAP_TABLE)}'
)


def load_talent_map_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    if not table_exists(connection, TALENT_MAP_TABLE):
        return []
    rows = connection.execute(f'{_TALENT_MAP_ROW_SQL} ORDER BY "更新时间" DESC, "达人ID"').fetchall()
    return [row_to_dict(row) for row in rows]


def load_talent_map_row(connection: sqlite3.Connection, talent_id: str) -> dict[str, Any]:
    row = connection.execute(f'{_TALENT_MAP_ROW_SQL} WHERE "达人ID" = ?', (talent_id,)).fetchone()
    return row_to_dict(row)


_TALENT_MAP_EDIT_SQL = f"""
    UPDATE {quote_identifier(TALENT_MAP_TABLE)}
    SET "达人昵称" = CASE WHEN ? = 1 THEN ? ELSE "达人昵称" END,
        "视频账号" = CASE WHEN ? = 1 THEN ? ELSE "视频账号" END,
        "更新时间" = ?
    WHERE "达人ID" = ?
"""


def normalize_talent_map_edit(values: Mapping[str, Any]) -> dict[str, str]:
    return {field: str(values[field]).strip() for field in ("达人昵称", "视频账号") if field in values}


def _talent_map_edit_parameters(
    talent_id: str, fields: Mapping[str, str], timestamp: str,
) -> tuple[int, str, int, str, str, str]:
    return (
        int("达人昵称" in fields), fields.get("达人昵称", ""),
        int("视频账号" in fields), fields.get("视频账号", ""),
        timestamp, talent_id,
    )


def persist_talent_map_edit(
    connection: sqlite3.Connection, talent_id: str, fields: Mapping[str, str], timestamp: str,
) -> int:
    return connection.execute(_TALENT_MAP_EDIT_SQL, _talent_map_edit_parameters(talent_id, fields, timestamp)).rowcount


def persist_talent_map_edits(
    connection: sqlite3.Connection, updates: list[tuple[str, dict[str, str]]], timestamp: str,
) -> int:
    connection.executemany(
        _TALENT_MAP_EDIT_SQL,
        [_talent_map_edit_parameters(talent_id, fields, timestamp) for talent_id, fields in updates],
    )
    return len(updates)


def _pick_first_existing_column(columns: list[str], candidates: list[str]) -> str:
    for candidate in candidates:
        if candidate in columns:
            return candidate
    return ""


def find_talent_sources_for_sync(connection: sqlite3.Connection) -> list[dict]:
    module_names: dict[str, str] = {}
    if table_exists(connection, NAV_TABLE):
        rows = connection.execute(
            f"""
            SELECT "模块名称", "数据表键"
            FROM {quote_identifier(NAV_TABLE)}
            WHERE "模块类型" = 'table'
              AND COALESCE("数据表键", '') <> ''
            ORDER BY "排序", "id"
            """
        ).fetchall()
        module_names = {
            str(row["数据表键"] or ""): str(row["模块名称"] or "")
            for row in rows
            if str(row["数据表键"] or "")
        }

    sources: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for relationship in load_relationships(connection):
        if not relationship.get("enabled", True):
            continue
        left_table = str(relationship.get("leftTableKey") or "")
        right_table = str(relationship.get("rightTableKey") or "")
        if TALENT_MAP_TABLE not in {left_table, right_table}:
            continue
        for mapping in relationship.get("fieldMappings") or []:
            if not isinstance(mapping, dict):
                continue
            if right_table == TALENT_MAP_TABLE and str(mapping.get("rightField") or "") == "达人ID":
                table_key = left_table
                talent_id_field = str(mapping.get("leftField") or "")
            elif left_table == TALENT_MAP_TABLE and str(mapping.get("leftField") or "") == "达人ID":
                table_key = right_table
                talent_id_field = str(mapping.get("rightField") or "")
            else:
                continue
            signature = (table_key, talent_id_field)
            if not table_key or not talent_id_field or signature in seen or not table_exists(connection, table_key):
                continue
            columns = table_columns(connection, table_key)
            if talent_id_field not in columns:
                continue
            seen.add(signature)
            talent_sync = relationship.get("talentSync") if isinstance(relationship.get("talentSync"), dict) else {}
            raw_bindings = talent_sync.get("fieldBindings") if isinstance(talent_sync.get("fieldBindings"), list) else []
            field_bindings = {
                str(binding.get("targetField") or "").strip(): str(binding.get("sourceField") or "").strip()
                for binding in raw_bindings
                if isinstance(binding, dict)
            }
            sources.append({
                "relationKey": str(relationship.get("relationKey") or ""),
                "relationName": str(relationship.get("name") or ""),
                "tableKey": table_key,
                "tableName": module_names.get(table_key) or table_key,
                "talentIdField": talent_id_field,
                "nicknameField": field_bindings.get("达人昵称") or _pick_first_existing_column(
                    columns,
                    ["达人昵称", "达人名称", "主播昵称", "作者昵称", "达人名"],
                ),
                "videoAccountField": field_bindings.get("视频账号", ""),
                "timeField": str(talent_sync.get("timeField") or "").strip() or _pick_first_existing_column(
                    columns,
                    ["更新时间", "创建时间"],
                ) or next(
                    (
                        column
                        for column in columns
                        if any(keyword.lower() in column.lower() for keyword in semantic_keywords("time"))
                    ),
                    "",
                ),
            })
    return sorted(sources, key=lambda item: (item["tableName"], item["tableKey"], item["talentIdField"]))


def _table_sync_source_time_sql(columns: list[str], time_field: str) -> tuple[str, str]:
    fallback_sort = f"{quote_identifier('id')} DESC" if "id" in columns else "rowid DESC"
    if not time_field:
        return "''", fallback_sort
    return f"CAST({quote_identifier(time_field)} AS TEXT)", f"{datetime_expr(time_field)} DESC, {fallback_sort}"


def load_talent_conflict_source_snapshot(
    connection: sqlite3.Connection,
    conflict: dict[str, Any],
) -> tuple[str, str]:
    talent_id = str(conflict.get("talentId") or "").strip()
    if str(conflict.get("source") or "") == "douyin":
        row = connection.execute(
            f'SELECT "抖音昵称" AS source_value, "抖音同步时间" AS source_time FROM {quote_identifier(TALENT_MAP_TABLE)} WHERE "达人ID" = ?',
            (talent_id,),
        ).fetchone()
        if not row:
            return "", ""
        return str(row["source_value"] or "").strip(), str(row["source_time"] or "").strip()

    table_key = str(conflict.get("sourceTableKey") or "").strip()
    talent_id_field = str(conflict.get("sourceTalentIdField") or "").strip()
    source_field = str(conflict.get("sourceField") or "").strip()
    time_field = str(conflict.get("sourceTimeField") or "").strip()
    if not table_key or not table_exists(connection, table_key):
        raise ValueError("同步来源表已不存在")
    columns = table_columns(connection, table_key)
    if talent_id_field not in columns or source_field not in columns or (time_field and time_field not in columns):
        raise ValueError("同步来源字段已发生变化")
    source_time_sql, order_clause = _table_sync_source_time_sql(columns, time_field)
    row = connection.execute(
        f"""
        SELECT TRIM(CAST({quote_identifier(source_field)} AS TEXT)) AS source_value,
               {source_time_sql} AS source_time
        FROM {quote_identifier(table_key)}
        WHERE {stripped_text_sql(quote_identifier(talent_id_field))} = ?
          AND TRIM(CAST({quote_identifier(source_field)} AS TEXT)) <> ''
        ORDER BY {order_clause}
        LIMIT 1
        """,
        (talent_id,),
    ).fetchone()
    if not row:
        return "", ""
    return str(row["source_value"] or "").strip(), str(row["source_time"] or "").strip()


def sync_talent_sources(
    connection: sqlite3.Connection,
    sources: list[dict],
    timestamp: str,
) -> dict:
    results: list[dict] = []
    conflicts: list[dict] = []
    scanned_rows = 0
    inserted_count = 0
    source_summaries: list[dict] = []
    # Previous versions could store a tab-padded primary key. Do not insert
    # another spelling or silently change the identity of an existing record.
    normalized_key = stripped_text_sql(quote_identifier("达人ID"))
    padded_ids = [row[0] for row in connection.execute(
        f'SELECT {normalized_key} FROM {quote_identifier(TALENT_MAP_TABLE)} WHERE "达人ID" <> {normalized_key} AND {normalized_key} <> \'\''
    )]
    if padded_ids:
        for source in sources:
            source_key = stripped_text_sql(quote_identifier(source["talentIdField"]))
            if connection.execute(
                f'SELECT 1 FROM {quote_identifier(source["tableKey"])} '
                f'WHERE {source_key} IN (SELECT unnest(?)) LIMIT 1', (padded_ids,),
            ).fetchone():
                raise ValueError("已有达人ID含首尾空白，与本次同步冲突，请先核对达人映射")
    for source in sources:
        table_key = str(source["tableKey"])
        talent_id_field = str(source["talentIdField"])
        id_field_sql = quote_identifier(talent_id_field)
        cursor = connection.execute(
            f"""
            INSERT OR IGNORE INTO {quote_identifier(TALENT_MAP_TABLE)} ("达人ID", "达人昵称", "创建时间", "更新时间")
            SELECT DISTINCT {stripped_text_sql(id_field_sql)}, '', ?, ?
            FROM {quote_identifier(table_key)}
            WHERE {id_field_sql} IS NOT NULL
              AND {stripped_text_sql(id_field_sql)} <> ''
            """,
            (timestamp, timestamp),
        )
        source_inserted = max(0, cursor.rowcount)
        inserted_count += source_inserted
        source_summaries.append({
            **source,
            "inserted": source_inserted,
            "scannedRows": 0,
            "filledBlankNicknames": 0,
            "filledBlankVideoAccounts": 0,
            "conflicts": 0,
        })

    current_by_id = {
        str(row.get("达人ID") or ""): {
            "达人昵称": str(row.get("达人昵称") or "").strip(),
            "视频账号": str(row.get("视频账号") or "").strip(),
        }
        for row in load_talent_map_rows(connection)
    }
    handled_targets: set[tuple[str, str]] = set()
    filled_by_field = {"达人昵称": 0, "视频账号": 0}
    for source, source_summary in zip(sources, source_summaries):
        table_key = str(source["tableKey"])
        columns = table_columns(connection, table_key)
        talent_id_field = str(source["talentIdField"])
        nickname_field = str(source.get("nicknameField") or "")
        video_account_field = str(source.get("videoAccountField") or "")
        time_field = str(source.get("timeField") or "")
        nickname_field = nickname_field if nickname_field in columns else ""
        video_account_field = video_account_field if video_account_field in columns else ""
        time_field = time_field if time_field in columns else ""
        bindings = [
            ("达人昵称", nickname_field, "nickname_value"),
            ("视频账号", video_account_field, "video_account_value"),
        ]
        bindings = [item for item in bindings if item[1]]
        if not bindings:
            continue
        id_field_sql = quote_identifier(talent_id_field)
        nickname_sql = f"TRIM(CAST({quote_identifier(nickname_field)} AS TEXT))" if nickname_field else "''"
        video_account_sql = f"TRIM(CAST({quote_identifier(video_account_field)} AS TEXT))" if video_account_field else "''"
        source_time_sql, order_clause = _table_sync_source_time_sql(columns, time_field)
        value_predicate = " OR ".join(f"TRIM(CAST({quote_identifier(field)} AS TEXT)) <> ''" for _, field, _ in bindings)
        source_rows = connection.execute(
            f"""
            SELECT {stripped_text_sql(id_field_sql)} AS talent_id,
                   {nickname_sql} AS nickname_value,
                   {video_account_sql} AS video_account_value,
                   {source_time_sql} AS source_time
            FROM {quote_identifier(table_key)}
            WHERE {stripped_text_sql(id_field_sql)} <> ''
              AND ({value_predicate})
            ORDER BY {order_clause}
            """
        ).fetchall()
        for row in source_rows:
            scanned_rows += 1
            source_summary["scannedRows"] += 1
            talent_id = str(row["talent_id"] or "").strip()
            if not talent_id:
                continue
            for target_field, source_field, alias in bindings:
                incoming_value = str(row[alias] or "").strip()
                target_key = (talent_id, target_field)
                if not incoming_value or target_key in handled_targets:
                    continue
                handled_targets.add(target_key)
                existing_value = current_by_id.get(talent_id, {}).get(target_field, "")
                source_time = "" if row["source_time"] is None else str(row["source_time"])
                if existing_value:
                    if existing_value != incoming_value:
                        conflicts.append({
                            "talentId": talent_id,
                            "field": target_field,
                            "existingValue": existing_value,
                            "incomingValue": incoming_value,
                            "source": "table",
                            "sourceTableKey": table_key,
                            "sourceTableName": source["tableName"],
                            "sourceTalentIdField": talent_id_field,
                            "sourceField": source_field,
                            "sourceTimeField": time_field,
                            "sourceTime": source_time,
                        })
                        source_summary["conflicts"] += 1
                    continue
                cursor = connection.execute(
                    f"""
                    UPDATE {quote_identifier(TALENT_MAP_TABLE)}
                    SET {quote_identifier(target_field)} = ?, "更新时间" = ?
                    WHERE "达人ID" = ?
                      AND TRIM(COALESCE({quote_identifier(target_field)}, '')) = ''
                    """,
                    (incoming_value, timestamp, talent_id),
                )
                if cursor.rowcount:
                    current_by_id.setdefault(talent_id, {})[target_field] = incoming_value
                    filled_by_field[target_field] += cursor.rowcount
                    summary_key = "filledBlankNicknames" if target_field == "达人昵称" else "filledBlankVideoAccounts"
                    source_summary[summary_key] += cursor.rowcount
                    results.append({
                        "talentId": talent_id,
                        "field": target_field,
                        "value": incoming_value,
                        "sourceTableName": source["tableName"],
                        "sourceField": source_field,
                        "sourceTime": source_time,
                    })

    talent_map = load_talent_map_rows(connection)
    remaining_blank_nicknames = sum(1 for row in talent_map if not str(row.get("达人昵称") or "").strip())
    remaining_blank_video_accounts = sum(1 for row in talent_map if not str(row.get("视频账号") or "").strip())
    return {
        "talentMap": talent_map,
        "syncSummary": {
            "source": "table",
            "sources": source_summaries,
            "sourceTableKey": sources[0]["tableKey"] if len(sources) == 1 else "",
            "sourceTableName": "、".join(source["tableName"] for source in sources),
            "talentIdField": sources[0]["talentIdField"] if len(sources) == 1 else "",
            "nicknameField": sources[0].get("nicknameField") if len(sources) == 1 else "",
            "videoAccountField": sources[0].get("videoAccountField") if len(sources) == 1 else "",
            "timeField": sources[0].get("timeField") if len(sources) == 1 else "",
            "requested": len(talent_map),
            "insertedTalentIds": inserted_count,
            "scannedRows": scanned_rows,
            "matched": len(results) + len(conflicts),
            "filledBlankNicknames": filled_by_field["达人昵称"],
            "filledBlankVideoAccounts": filled_by_field["视频账号"],
            "skippedFilledNicknames": max(0, len(talent_map) - remaining_blank_nicknames - filled_by_field["达人昵称"]),
            "remainingBlankNicknames": remaining_blank_nicknames,
            "remainingBlankVideoAccounts": remaining_blank_video_accounts,
            "conflicts": len(conflicts),
        },
        "results": results,
        "conflicts": conflicts,
    }


def build_reference_sources(connection: sqlite3.Connection, plugin_enabled: bool = True) -> list[dict[str, Any]]:
    exists = table_exists(connection, TALENT_MAP_TABLE)
    columns = table_columns(connection, TALENT_MAP_TABLE) if exists else []
    row_count = table_count(connection, TALENT_MAP_TABLE) if exists else 0
    relationship_count = 0
    if table_exists(connection, RELATION_TABLE):
        relationship_count = int(connection.execute(
            f"SELECT COUNT(*) FROM {quote_identifier(RELATION_TABLE)} "
            'WHERE "左数据表键" = ? OR "右数据表键" = ?',
            (TALENT_MAP_TABLE, TALENT_MAP_TABLE),
        ).fetchone()[0] or 0)
    widget_count = 0
    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        targets = {TALENT_MAP_TABLE}
        for row in connection.execute(
            f'SELECT "数据源键", "配置JSON" FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)}'
        ).fetchall():
            config = decode_coerced_json_object_or_empty(row["配置JSON"])
            if str(row["数据源键"] or "") == TALENT_MAP_TABLE or contains_any_json_string(config, targets):
                widget_count += 1
    usage_total = relationship_count + widget_count
    reasons = ["PLUGIN_MANAGED"]
    if row_count:
        reasons.append("HAS_DATA")
    if usage_total:
        reasons.append("IN_USE")
    return [{
        "sourceKey": "talent-map",
        "tableKey": TALENT_MAP_TABLE,
        "name": TALENT_MAP_TABLE,
        "kind": "system-reference",
        "pluginKey": "talent-management",
        "pluginEnabled": bool(plugin_enabled),
        "exists": exists,
        "columns": [column for column in columns if column != "id"],
        "relationshipKeyFields": list(RELATIONSHIP_REFERENCE_SOURCES[TALENT_MAP_TABLE]["keyFields"]),
        "rowCount": row_count,
        "hasData": row_count > 0,
        "usage": {"relationships": relationship_count, "widgets": widget_count, "total": usage_total},
        "deletionPolicy": {
            "mode": "plugin-managed",
            "allowed": False,
            "protected": bool(row_count or usage_total),
            "reasons": reasons,
        },
    }]


def _normalize_mapping(headers: list[str], value: Mapping[str, Any] | None) -> dict[str, str]:
    requested = dict(value or {})
    mapping: dict[str, str] = {}
    for key in _MAPPING_KEYS:
        selected = str(requested.get(key) or "").strip()
        if not selected:
            selected = next((candidate for candidate in _AUTO_MAPPING_CANDIDATES[key] if candidate in headers), "")
        if selected and selected not in headers:
            raise TalentImportError(f"导入字段不存在：{selected}", {"fieldMapping": requested, "headers": headers})
        mapping[key] = selected
    if not mapping["talentId"]:
        raise TalentImportError("无法自动识别达人ID字段，请手动选择", {"headers": headers})
    selected_values = [field for field in mapping.values() if field]
    if len(selected_values) != len(set(selected_values)):
        raise TalentImportError("同一文件字段不能映射到多个达人字段", {"fieldMapping": mapping})
    return mapping


def _normalize_rows(records: list[dict[str, str]], mapping: Mapping[str, str]) -> dict[str, Any]:
    rows_by_id: dict[str, dict[str, str]] = {}
    file_conflicts: list[dict[str, Any]] = []
    invalid_rows = 0
    duplicate_rows = 0
    field_sources = {"达人昵称": mapping.get("nickname", ""), "视频账号": mapping.get("videoAccount", "")}
    for source in records:
        talent_id = str(source.get(mapping["talentId"], "") or "").strip()
        if not talent_id:
            invalid_rows += 1
            continue
        incoming = {
            target: str(source.get(source_field, "") or "").strip() if source_field else ""
            for target, source_field in field_sources.items()
        }
        current = rows_by_id.get(talent_id)
        if current is None:
            rows_by_id[talent_id] = {"达人ID": talent_id, **incoming}
            continue
        duplicate_rows += 1
        for field in _TARGET_FIELDS:
            value = incoming[field]
            if not value:
                continue
            existing = current[field]
            if existing and existing != value:
                file_conflicts.append({
                    "talentId": talent_id,
                    "field": field,
                    "existingValue": existing,
                    "incomingValue": value,
                    "source": "file",
                })
            current[field] = value
    return {
        "rows": list(rows_by_id.values()),
        "invalidRows": invalid_rows,
        "fileDuplicateRows": duplicate_rows,
        "fileConflicts": file_conflicts,
    }


def _target_rows(connection: sqlite3.Connection, talent_ids: list[str]) -> dict[str, dict[str, str]]:
    if not talent_ids or not table_exists(connection, TALENT_MAP_TABLE):
        return {}
    result: dict[str, dict[str, str]] = {}
    for start in range(0, len(talent_ids), 400):
        batch = talent_ids[start:start + 400]
        placeholders = ",".join("?" for _ in batch)
        for row in connection.execute(
            f'SELECT "达人ID", "达人昵称", "视频账号" FROM {quote_identifier(TALENT_MAP_TABLE)} '
            f'WHERE "达人ID" IN ({placeholders})',
            batch,
        ).fetchall():
            result[str(row["达人ID"])] = {
                "达人昵称": str(row["达人昵称"] or "").strip(),
                "视频账号": str(row["视频账号"] or "").strip(),
            }
    return result


def _target_digest(connection: sqlite3.Connection, talent_ids: list[str]) -> str:
    rows = _target_rows(connection, talent_ids)
    return sha256_compact_sorted_json([[talent_id, rows[talent_id]] for talent_id in sorted(rows)])


def _preview_stats(connection: sqlite3.Connection, normalized: Mapping[str, Any], source_rows: int) -> tuple[dict[str, int], list[dict[str, Any]]]:
    rows = normalized["rows"]
    existing_by_id = _target_rows(connection, [row["达人ID"] for row in rows])
    conflicts = list(normalized["fileConflicts"])
    new_ids = unchanged = fill_empty = target_conflicts = 0
    for row in rows:
        existing = existing_by_id.get(row["达人ID"])
        if existing is None:
            new_ids += 1
            continue
        for field in _TARGET_FIELDS:
            incoming = row[field]
            if not incoming:
                continue
            current = existing[field]
            if current == incoming:
                unchanged += 1
            elif not current:
                fill_empty += 1
            else:
                target_conflicts += 1
                conflicts.append({
                    "talentId": row["达人ID"],
                    "field": field,
                    "existingValue": current,
                    "incomingValue": incoming,
                    "source": "target",
                })
    return ({
        "sourceRows": source_rows,
        "validRows": len(rows),
        "invalidRows": int(normalized["invalidRows"]),
        "uniqueTalentIds": len(rows),
        "newTalentIds": new_ids,
        "unchangedValues": unchanged,
        "fillEmptyValues": fill_empty,
        "conflicts": target_conflicts + len(normalized["fileConflicts"]),
        "fileDuplicateRows": int(normalized["fileDuplicateRows"]),
        "fileConflicts": len(normalized["fileConflicts"]),
    }, conflicts)


def _register_preview(state: Mapping[str, Any]) -> str:
    now = time.monotonic()
    token = secrets.token_urlsafe(24)
    with _TALENT_IMPORT_PREVIEW_LOCK:
        for key in [key for key, item in _TALENT_IMPORT_PREVIEWS.items() if float(item.get("expiresAt", 0)) <= now]:
            _TALENT_IMPORT_PREVIEWS.pop(key, None)
        _TALENT_IMPORT_PREVIEWS[token] = {**dict(state), "expiresAt": now + TALENT_IMPORT_PREVIEW_TTL_SECONDS}
    return token


def _get_preview(token: str, user_workspace_key: str, workspace_key: str, *, consume: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    with _TALENT_IMPORT_PREVIEW_LOCK:
        state = _TALENT_IMPORT_PREVIEWS.get(token)
        if not state or float(state.get("expiresAt", 0)) <= now:
            _TALENT_IMPORT_PREVIEWS.pop(token, None)
            raise TalentImportPreviewExpired("Excel 导入预览已过期，请重新预览")
        if state.get("userWorkspaceKey") != user_workspace_key or state.get("workspaceKey") != workspace_key:
            raise TalentImportPreviewScopeError("Excel 导入预览不属于当前工作区")
        if state.get("claimId"):
            raise TalentImportPreviewInUse("Excel 导入正在执行，请勿重复提交")
        result = dict(state)
        if consume:
            _TALENT_IMPORT_PREVIEWS.pop(token, None)
    return result


def take_talent_import_preview(token: str, user_workspace_key: str, workspace_key: str) -> dict[str, Any]:
    return _get_preview(token, user_workspace_key, workspace_key, consume=True)


def _claim_preview(token: str, user_workspace_key: str, workspace_key: str) -> tuple[str, dict[str, Any]]:
    now = time.monotonic()
    claim_id = secrets.token_urlsafe(18)
    with _TALENT_IMPORT_PREVIEW_LOCK:
        state = _TALENT_IMPORT_PREVIEWS.get(token)
        if not state or float(state.get("expiresAt", 0)) <= now:
            _TALENT_IMPORT_PREVIEWS.pop(token, None)
            raise TalentImportPreviewExpired("Excel 导入预览已过期，请重新预览")
        if state.get("userWorkspaceKey") != user_workspace_key or state.get("workspaceKey") != workspace_key:
            raise TalentImportPreviewScopeError("Excel 导入预览不属于当前工作区")
        if state.get("claimId"):
            raise TalentImportPreviewInUse("Excel 导入正在执行，请勿重复提交")
        state["claimId"] = claim_id
        return claim_id, dict(state)


def _release_preview_claim(token: str, claim_id: str) -> None:
    with _TALENT_IMPORT_PREVIEW_LOCK:
        state = _TALENT_IMPORT_PREVIEWS.get(token)
        if state and state.get("claimId") == claim_id:
            state.pop("claimId", None)


def _consume_preview_claim(token: str, claim_id: str) -> None:
    with _TALENT_IMPORT_PREVIEW_LOCK:
        state = _TALENT_IMPORT_PREVIEWS.get(token)
        if state and state.get("claimId") == claim_id:
            _TALENT_IMPORT_PREVIEWS.pop(token, None)


def preview_talent_map_import(
    connection: sqlite3.Connection,
    filename: str,
    content: Path,
    field_mapping: Mapping[str, Any] | None,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    headers, records = read_uploaded_table(filename, content)
    mapping = _normalize_mapping(headers, field_mapping)
    normalized = _normalize_rows(records, mapping)
    stats, conflicts = _preview_stats(connection, normalized, len(records))
    talent_ids = [row["达人ID"] for row in normalized["rows"]]
    state = {
        "userWorkspaceKey": user_workspace_key,
        "workspaceKey": workspace_key,
        "fileDigest": sha256_file(content),
        "mappingDigest": sha256_compact_sorted_json(mapping),
        "rowsDigest": sha256_compact_sorted_json(normalized),
        "targetDigest": _target_digest(connection, talent_ids),
    }
    token = _register_preview(state)
    return {
        "previewToken": token,
        "expiresInSeconds": int(TALENT_IMPORT_PREVIEW_TTL_SECONDS),
        "filename": filename,
        "headers": headers,
        "fieldMapping": mapping,
        "stats": stats,
        "conflicts": conflicts,
    }


def apply_talent_map_import(
    connection: sqlite3.Connection,
    filename: str,
    content: Path,
    preview_token: str,
    field_mapping: Mapping[str, Any] | None,
    default_decision: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    actor: str,
    role: str,
    source: str = "frontend",
    request_key: str = "",
) -> dict[str, Any]:
    decision = str(default_decision or "keep").strip().lower()
    if decision not in {"keep", "overwrite", "abort"}:
        raise TalentImportError("defaultDecision 只支持 keep、overwrite 或 abort")
    managed_context_transaction = bool(connection.managed_context_transaction)
    if connection.in_transaction and not managed_context_transaction:
        raise TalentImportTransactionActive("调用方已有未完成事务，达人导入未执行")
    owns_transaction = not connection.in_transaction
    normalized_request_key = str(request_key or preview_token).strip()
    job_key = _talent_import_job_key(user_workspace_key, workspace_key, normalized_request_key)
    existing_job = get_import_job_log(connection, job_key) if table_exists(connection, IMPORT_JOB_TABLE) else None
    if existing_job is not None:
        headers, records = read_uploaded_table(filename, content)
        mapping = _normalize_mapping(headers, field_mapping)
        normalized = _normalize_rows(records, mapping)
        actual = {
            "fileDigest": sha256_file(content),
            "mappingDigest": sha256_compact_sorted_json(mapping),
            "rowsDigest": sha256_compact_sorted_json(normalized),
        }
        request_intent_digest = sha256_compact_sorted_json({
            **actual,
            "decision": decision,
            "filename": filename,
            "previewToken": preview_token,
        })
        details = existing_job.get("result") if isinstance(existing_job.get("result"), dict) else {}
        if str(details.get("requestIntentDigest") or "") != request_intent_digest:
            raise TalentImportRequestConflict("requestKey 已用于另一项达人导入")
        return _talent_import_response_from_job(connection, existing_job)

    claim_id, preview = _claim_preview(preview_token, user_workspace_key, workspace_key)
    try:
        headers, records = read_uploaded_table(filename, content)
        mapping = _normalize_mapping(headers, field_mapping)
        normalized = _normalize_rows(records, mapping)
        actual = {
            "fileDigest": sha256_file(content),
            "mappingDigest": sha256_compact_sorted_json(mapping),
            "rowsDigest": sha256_compact_sorted_json(normalized),
        }
        request_intent_digest = sha256_compact_sorted_json({
            **actual,
            "decision": decision,
            "filename": filename,
            "previewToken": preview_token,
        })
        if normalized["fileConflicts"]:
            raise TalentImportConflictAborted(
                "文件内同一达人ID存在不同值，请修正文件后重新预览",
                {"fileConflicts": normalized["fileConflicts"]},
            )
        mismatches = [key for key, value in actual.items() if value != preview.get(key)]
        if mismatches:
            raise TalentImportPreviewMismatch("上传文件或字段映射与预览不一致", {"mismatches": mismatches})
        if owns_transaction:
            connection.execute("BEGIN TRANSACTION")
        ensure_talent_map_table(connection)
        rows = normalized["rows"]
        valid_rows = len(rows)
        talent_ids = [row["达人ID"] for row in rows]
        if _target_digest(connection, talent_ids) != preview.get("targetDigest"):
            raise TalentImportTargetStale("达人映射在预览后已变化，请重新预览")
        _, conflicts = _preview_stats(connection, normalized, len(records))
        if decision == "abort" and conflicts:
            raise TalentImportConflictAborted("检测到冲突，已按 abort 策略取消导入", {"conflicts": conflicts})
        before_rows = table_count(connection, TALENT_MAP_TABLE)
        timestamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
        existing_by_id = _target_rows(connection, talent_ids)
        inserted = updated = overwritten = skipped = 0
        for row in rows:
            talent_id = row["达人ID"]
            existing = existing_by_id.get(talent_id)
            if existing is None:
                connection.execute(
                    f'INSERT INTO {quote_identifier(TALENT_MAP_TABLE)} '
                    '("达人ID", "达人昵称", "视频账号", "创建时间", "更新时间") VALUES (?, ?, ?, ?, ?)',
                    (talent_id, row["达人昵称"], row["视频账号"], timestamp, timestamp),
                )
                inserted += 1
                continue
            values = dict(existing)
            filled = replaced = False
            for field in _TARGET_FIELDS:
                incoming = row[field]
                if not incoming or incoming == values[field]:
                    continue
                if not values[field]:
                    values[field] = incoming
                    filled = True
                elif decision == "overwrite":
                    values[field] = incoming
                    replaced = True
            if filled or replaced:
                connection.execute(
                    f'UPDATE {quote_identifier(TALENT_MAP_TABLE)} SET "达人昵称" = ?, "视频账号" = ?, "更新时间" = ? WHERE "达人ID" = ?',
                    (values["达人昵称"], values["视频账号"], timestamp, talent_id),
                )
            if replaced:
                overwritten += 1
            elif filled:
                updated += 1
            else:
                skipped += 1
        after_rows = table_count(connection, TALENT_MAP_TABLE)
        result = {
            "jobKey": job_key,
            "jobType": "talent-map-import",
            "source": source,
            "status": "success",
            "filename": filename,
            "action": "merge",
            "tableKey": TALENT_MAP_TABLE,
            "moduleKey": "talent-map",
            "tableName": TALENT_MAP_TABLE,
            "importedRows": valid_rows,
            "insertedRows": inserted,
            "updatedRows": updated,
            "overwrittenRows": overwritten,
            "skippedRows": skipped,
            "duplicateRowsInFile": normalized["fileDuplicateRows"],
            "emptyKeyRows": normalized["invalidRows"],
            "beforeRows": before_rows,
            "afterRows": after_rows,
            "uniqueFields": ["达人ID"],
            "conflictRule": decision,
            "result": {
                "fileDigest": actual["fileDigest"],
                "fieldMapping": mapping,
                "conflicts": len(conflicts),
                "decision": decision,
                "sourceRows": len(records),
                "validRows": valid_rows,
                "requestKey": normalized_request_key,
                "requestIntentDigest": request_intent_digest,
            },
        }
        receipt = insert_import_job(connection, result)
        record_audit_event(
            connection,
            request_key=normalized_request_key,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            actor=actor,
            role=role,
            source=source,
            object_type="talent-map",
            object_key=TALENT_MAP_TABLE,
            action="import",
            status="success",
            details={
                "jobKey": receipt["jobKey"],
                "fileDigest": actual["fileDigest"],
                "insertedRows": inserted,
                "updatedRows": updated,
                "overwrittenRows": overwritten,
                "decision": decision,
            },
        )
        public_result = {
            "jobKey": receipt["jobKey"],
            "filename": filename,
            "sourceRows": len(records),
            "validRows": valid_rows,
            "importedRows": valid_rows,
            "insertedRows": inserted,
            "updatedRows": updated,
            "overwrittenRows": overwritten,
            "skippedRows": skipped,
            "duplicateRowsInFile": int(normalized["fileDuplicateRows"]),
            "emptyKeyRows": int(normalized["invalidRows"]),
            "conflicts": len(conflicts),
            "decision": decision,
            "beforeRows": before_rows,
            "afterRows": after_rows,
            "fileDigest": actual["fileDigest"],
        }
        response = {
            "talentMap": load_talent_map_rows(connection),
            "importResult": public_result,
            "sourceCleanupCandidates": [],
        }
        if owns_transaction:
            connection.commit()
    except Exception:
        if owns_transaction and connection.in_transaction:
            connection.rollback()
        _release_preview_claim(preview_token, claim_id)
        raise
    _consume_preview_claim(preview_token, claim_id)
    return response

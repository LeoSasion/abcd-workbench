"""达人同步结果保存与冲突处理。调用方负责选择工作区连接、审计和提交事务。"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from import_dashboard_data import (
    TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL,
    TALENT_TABLE_SYNC_JOB_TYPE,
    get_import_job_log,
    insert_import_job,
)
from source_lifecycle import build_source_cleanup_candidates
from sqlite_helpers import quote_identifier
from stored_json import decode_json_object_or_empty
from talent_map_service import (
    ensure_talent_map_table,
    find_talent_sources_for_sync,
    load_talent_conflict_source_snapshot,
    load_talent_map_rows,
    sync_talent_sources,
)
from workspace_database import WorkspaceDatabaseConnection
from workspace_schema import TALENT_MAP_TABLE


TALENT_SYNC_CONFLICT_TTL_SECONDS = 300.0
TALENT_SYNC_CONFLICT_TABLE = "达人同步冲突状态"


class TalentSyncSourcesMissing(ValueError):
    pass


class TalentConflictStale(RuntimeError):
    def __init__(self, conflicts: list[dict[str, Any]]) -> None:
        super().__init__("达人映射或同步来源已发生变化，请重新同步后再确认覆盖")
        self.conflicts = conflicts


def ensure_talent_map_sync_columns(connection: WorkspaceDatabaseConnection) -> None:
    ensure_talent_map_table(connection)
    _ensure_conflict_table(connection)


def _ensure_conflict_table(connection: WorkspaceDatabaseConnection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} (
            "冲突令牌" TEXT PRIMARY KEY,
            "用户工作区键" TEXT NOT NULL,
            "工作区键" TEXT NOT NULL,
            "状态JSON" TEXT NOT NULL,
            "过期时间" REAL NOT NULL,
            "已占用" INTEGER NOT NULL DEFAULT 0,
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_talent_sync_conflict_scope "
        f"ON {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} (\"用户工作区键\", \"工作区键\", \"过期时间\")"
    )


def _cleanup_snapshots(sources: list[str | dict[str, Any]]) -> list[dict[str, Any]]:
    cleanup_snapshots: list[dict[str, Any]] = []
    for source in sources:
        if isinstance(source, dict):
            table_key = str(source.get("tableKey") or "").strip()
            if not table_key:
                continue
            cleanup_snapshots.append({
                "moduleKey": str(source.get("moduleKey") or ""),
                "tableKey": table_key,
                "name": str(source.get("name") or table_key),
                "planDigest": str(source.get("planDigest") or ""),
                "disposable": bool(source.get("disposable")),
            })
        else:
            table_key = str(source or "").strip()
            if table_key:
                cleanup_snapshots.append({"tableKey": table_key, "planDigest": ""})
    return cleanup_snapshots


def _refresh_cleanup_candidates(
    connection: WorkspaceDatabaseConnection,
    snapshots: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not snapshots:
        return []
    current_candidates = build_source_cleanup_candidates(
        connection,
        [str(item.get("tableKey") or "") for item in snapshots],
    )
    current_by_table = {
        str(item.get("tableKey") or ""): item
        for item in current_candidates
        if item.get("tableKey")
    }
    refreshed: list[dict[str, Any]] = []
    for snapshot in snapshots:
        table_key = str(snapshot.get("tableKey") or "")
        expected_digest = str(snapshot.get("planDigest") or "")
        current = current_by_table.get(table_key)
        if current and expected_digest and str(current.get("planDigest") or "") == expected_digest:
            refreshed.append(current)
            continue
        candidate = dict(current or {
            "moduleKey": str(snapshot.get("moduleKey") or ""),
            "tableKey": table_key,
            "name": str(snapshot.get("name") or table_key),
            "blockers": [],
            "disposable": bool(snapshot.get("disposable")),
        })
        candidate["planDigest"] = expected_digest
        candidate["allowed"] = False
        blockers = [dict(item) for item in candidate.get("blockers") or [] if isinstance(item, dict)]
        blockers.append({
            "type": "sourceChanged",
            "label": "来源已变化",
            "detail": "来源表在同步后已变化，请重新同步",
        })
        candidate["blockers"] = blockers
        refreshed.append(candidate)
    return refreshed


def _operation_receipt(job: dict[str, Any], details: dict[str, Any], *, replay: bool = False) -> dict[str, Any]:
    conflict_items = details.get("conflictItems") if isinstance(details.get("conflictItems"), list) else []
    raw_conflicts = details.get("conflicts")
    conflict_count = int(
        details.get("conflictCount")
        or len(conflict_items)
        or (raw_conflicts if not isinstance(raw_conflicts, list) else len(raw_conflicts))
        or 0
    )
    receipt = {
        **{field: job[field] for field in (
            "jobKey", "jobType", "status", "source", "action", "importedRows", "insertedRows",
            "updatedRows", "overwrittenRows", "skippedRows", "beforeRows", "afterRows", "conflictRule",
        )},
        "conflicts": conflict_count,
    }
    if not replay:
        return receipt
    cleanup_snapshots = details.get("sourceCleanupSnapshots") if isinstance(details.get("sourceCleanupSnapshots"), list) else []
    return {
        **receipt,
        "conflictItems": [dict(item) for item in conflict_items if isinstance(item, dict)],
        "conflictToken": str(details.get("conflictToken") or ""),
        "sourceCleanupSnapshots": [dict(item) for item in cleanup_snapshots if isinstance(item, dict)],
        "sourceTableKeys": [str(item) for item in details.get("sourceTableKeys") or [] if str(item)],
    }


def _record_operation(
    connection: WorkspaceDatabaseConnection,
    *,
    job_key: str,
    job_type: str,
    action: str,
    imported_rows: int,
    inserted_rows: int,
    updated_rows: int,
    overwritten_rows: int,
    skipped_rows: int,
    before_rows: int,
    after_rows: int,
    conflict_rule: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    receipt = insert_import_job(connection, {
        "jobKey": job_key,
        "jobType": job_type,
        "source": "frontend",
        "status": "success",
        "filename": "",
        "action": action,
        "tableKey": TALENT_MAP_TABLE,
        "moduleKey": "talent-map",
        "tableName": TALENT_MAP_TABLE,
        "importedRows": imported_rows,
        "insertedRows": inserted_rows,
        "updatedRows": updated_rows,
        "overwrittenRows": overwritten_rows,
        "skippedRows": skipped_rows,
        "beforeRows": before_rows,
        "afterRows": after_rows,
        "uniqueFields": ["达人ID"],
        "conflictRule": conflict_rule,
        "result": details,
    })
    return _operation_receipt(receipt, details)


def _load_operation_receipt(connection: WorkspaceDatabaseConnection, job_key: str) -> tuple[dict[str, Any], int]:
    receipt = get_import_job_log(connection, job_key, include_talent_sync_replay=True)
    if receipt is None:
        raise RuntimeError("达人操作幂等重放后无法恢复任务回执")
    details = receipt.get("result") if isinstance(receipt.get("result"), dict) else {}
    filled_video_accounts = (
        details.get(TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL) if receipt["jobType"] == TALENT_TABLE_SYNC_JOB_TYPE else None
    )
    # Historical table-sync receipts only stored the combined updatedRows count.
    if type(filled_video_accounts) is not int or not 0 <= filled_video_accounts <= receipt["updatedRows"]:
        filled_video_accounts = 0
    return _operation_receipt(receipt, details, replay=True), filled_video_accounts


def replay_table_sync(connection: WorkspaceDatabaseConnection, job_key: str) -> dict[str, Any]:
    receipt, filled_video_accounts = _load_operation_receipt(connection, job_key)
    return {
        "talentMap": load_talent_map_rows(connection),
        "syncSummary": {
            "scannedRows": receipt["importedRows"],
            "insertedTalentIds": receipt["insertedRows"],
            "filledBlankNicknames": receipt["updatedRows"] - filled_video_accounts,
            "filledBlankVideoAccounts": filled_video_accounts,
            "conflicts": receipt["conflicts"],
        },
        "results": [],
        "conflicts": receipt["conflictItems"],
        "requiresConflictResolution": bool(receipt["conflictItems"]),
        "conflictToken": receipt["conflictToken"],
        "sourceCleanupCandidates": [] if receipt["conflictItems"] else build_source_cleanup_candidates(
            connection, receipt["sourceTableKeys"],
        ),
        "syncReceipt": receipt,
    }


def _resolution_response(
    talent_map: list[dict[str, Any]],
    decision: str,
    receipt: dict[str, Any],
    cleanup_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "talentMap": talent_map,
        "resolution": {
            "decision": decision,
            "conflictCount": receipt["conflicts"],
            "overwrittenCount": receipt["overwrittenRows"],
        },
        "resolutionReceipt": receipt,
        "sourceCleanupCandidates": cleanup_candidates,
    }


def replay_conflict_resolution(
    connection: WorkspaceDatabaseConnection, job_key: str, decision: str,
) -> dict[str, Any]:
    receipt, _ = _load_operation_receipt(connection, job_key)
    return _resolution_response(load_talent_map_rows(connection), decision, receipt, [])


def persist_douyin_nickname(
    connection: WorkspaceDatabaseConnection, talent_id: str, nickname: str, timestamp: str,
) -> tuple[bool, dict[str, Any] | None]:
    """保存已取得的抖音昵称，返回是否补齐空值及待确认的差异。"""
    table = quote_identifier(TALENT_MAP_TABLE)

    def current_nickname() -> str:
        row = connection.execute(
            f'SELECT "达人昵称" FROM {table} WHERE "达人ID" = ?', (talent_id,),
        ).fetchone()
        return str(row["达人昵称"] or "").strip() if row else ""

    existing = current_nickname()
    if not existing:
        cursor = connection.execute(
            f"""
            UPDATE {table}
            SET "抖音昵称" = ?, "抖音同步状态" = ?, "抖音同步时间" = ?, "达人昵称" = ?, "更新时间" = ?
            WHERE "达人ID" = ? AND TRIM(COALESCE("达人昵称", '')) = ''
            """,
            (nickname, "success", timestamp, nickname, timestamp, talent_id),
        )
        if cursor.rowcount:
            return True, None
        existing = current_nickname()

    connection.execute(
        f"""
        UPDATE {table}
        SET "抖音昵称" = ?, "抖音同步状态" = ?, "抖音同步时间" = ?, "更新时间" = ?
        WHERE "达人ID" = ?
        """,
        (nickname, "success", timestamp, timestamp, talent_id),
    )
    if not existing or existing == nickname:
        return False, None
    return False, {
        "talentId": talent_id,
        "field": "达人昵称",
        "existingValue": existing,
        "incomingValue": nickname,
        "source": "douyin",
        "sourceTableKey": "",
        "sourceTableName": "抖音在线同步",
        "sourceField": "抖音昵称",
        "sourceTime": timestamp,
    }


def _stale_conflict(
    connection: WorkspaceDatabaseConnection, conflict: dict[str, Any],
) -> dict[str, Any] | None:
    talent_id = str(conflict.get("talentId") or "").strip()
    field = str(conflict.get("field") or "").strip()
    if not talent_id or field not in {"达人昵称", "视频账号"}:
        return {**conflict, "stalePart": "target"}
    row = connection.execute(
        f"SELECT {quote_identifier(field)} AS current_value FROM {quote_identifier(TALENT_MAP_TABLE)} WHERE \"达人ID\" = ?",
        (talent_id,),
    ).fetchone()
    current_value = "" if not row or row["current_value"] is None else str(row["current_value"]).strip()
    if current_value != str(conflict.get("existingValue") or "").strip():
        return {**conflict, "stalePart": "target", "currentValue": current_value}
    try:
        source_value, source_time = load_talent_conflict_source_snapshot(connection, conflict)
    except ValueError as error:
        return {**conflict, "stalePart": "source", "sourceError": str(error)}
    expected_source_value = str(conflict.get("incomingValue") or "").strip()
    expected_source_time = str(conflict.get("sourceTime") or "").strip()
    time_must_match = str(conflict.get("source") or "") == "douyin" or bool(conflict.get("sourceTimeField"))
    if source_value != expected_source_value or (time_must_match and source_time != expected_source_time):
        return {
            **conflict,
            "stalePart": "source",
            "currentSourceValue": source_value,
            "currentSourceTime": source_time,
        }
    return None


def _overwrite_conflicts(
    connection: WorkspaceDatabaseConnection, conflicts: list[dict[str, Any]], timestamp: str,
) -> int:
    # 先核对整批差异，再逐行比对旧值。写入期间发生变化时由外层审计事务整批回滚。
    stale = [item for conflict in conflicts if (item := _stale_conflict(connection, conflict))]
    if stale:
        raise TalentConflictStale(stale)
    for conflict in conflicts:
        field = str(conflict["field"])
        expected_value = str(conflict.get("existingValue") or "").strip()
        cursor = connection.execute(
            f"""
            UPDATE {quote_identifier(TALENT_MAP_TABLE)}
            SET {quote_identifier(field)} = ?, "更新时间" = ?
            WHERE "达人ID" = ?
              AND TRIM(COALESCE({quote_identifier(field)}, '')) = ?
            """,
            (
                str(conflict.get("incomingValue") or "").strip(),
                timestamp,
                str(conflict["talentId"]),
                expected_value,
            ),
        )
        if cursor.rowcount != 1:
            raise TalentConflictStale([{**conflict, "stalePart": "target"}])
    return len(conflicts)


@dataclass(frozen=True)
class TalentSyncService:
    user_workspace_key: str
    workspace_key: str

    def job_key(self, prefix: str, request_key: str) -> str:
        identity = f"{self.user_workspace_key}|{self.workspace_key}|{request_key}"
        return prefix + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]

    def register_conflicts(
        self,
        connection: WorkspaceDatabaseConnection,
        conflicts: list[dict[str, Any]],
        cleanup_sources: list[str | dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        expires_at = time.time() + TALENT_SYNC_CONFLICT_TTL_SECONDS
        token = secrets.token_urlsafe(24) if conflicts else ""
        response = {"requiresConflictResolution": bool(conflicts), "conflictToken": token}
        _ensure_conflict_table(connection)
        # 没有差异的新同步也要作废该工作区上次生成的令牌。
        connection.execute(
            f"DELETE FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} "
            'WHERE "用户工作区键" = ? AND "工作区键" = ?',
            (self.user_workspace_key, self.workspace_key),
        )
        if not conflicts:
            return response, []
        snapshots = _cleanup_snapshots(cleanup_sources or [])
        state = {
            "conflicts": [dict(item) for item in conflicts],
            "sourceCleanupTableKeys": [item["tableKey"] for item in snapshots],
            "sourceCleanupSnapshots": snapshots,
        }
        timestamp = datetime.now().isoformat(timespec="seconds")
        connection.execute(
            f"INSERT INTO {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} "
            '("冲突令牌", "用户工作区键", "工作区键", "状态JSON", "过期时间", "已占用", "创建时间", "更新时间") '
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (
                token,
                self.user_workspace_key,
                self.workspace_key,
                json.dumps(state, ensure_ascii=False, separators=(",", ":")),
                expires_at,
                timestamp,
                timestamp,
            ),
        )
        return response, snapshots

    def reserve_conflicts(self, connection: WorkspaceDatabaseConnection, token: str) -> dict[str, Any]:
        _ensure_conflict_table(connection)
        now = time.time()
        connection.execute(
            f"DELETE FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} "
            'WHERE "用户工作区键" = ? AND "工作区键" = ? AND "过期时间" <= ?',
            (self.user_workspace_key, self.workspace_key, now),
        )
        row = connection.execute(
            f'SELECT "已占用", "状态JSON" FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} '
            'WHERE "冲突令牌" = ? AND "用户工作区键" = ? AND "工作区键" = ?',
            (token, self.user_workspace_key, self.workspace_key),
        ).fetchone()
        if not row:
            # 只区分跨工作区与失效，不读取其他工作区的差异内容。
            foreign = connection.execute(
                f'SELECT 1 FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} '
                'WHERE "冲突令牌" = ? AND "过期时间" > ? AND ("用户工作区键" <> ? OR "工作区键" <> ?)',
                (token, now, self.user_workspace_key, self.workspace_key),
            ).fetchone()
            if foreign:
                raise PermissionError("同步差异确认不属于当前工作区")
            raise ValueError("同步差异确认已过期，请重新同步后再选择")
        if int(row["已占用"] or 0):
            raise ValueError("同步差异确认正在处理，请稍后重试")
        timestamp = datetime.now().isoformat(timespec="seconds")
        cursor = connection.execute(
            f"UPDATE {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} SET \"已占用\" = 1, \"更新时间\" = ? "
            'WHERE "冲突令牌" = ? AND "已占用" = 0 AND "用户工作区键" = ? AND "工作区键" = ?',
            (timestamp, token, self.user_workspace_key, self.workspace_key),
        )
        if cursor.rowcount != 1:
            raise ValueError("同步差异确认正在处理，请稍后重试")
        snapshot = decode_json_object_or_empty(str(row["状态JSON"] or "{}"))
        conflicts = snapshot.get("conflicts")
        return {
            "conflicts": [dict(item) for item in conflicts] if isinstance(conflicts, list) else [],
            "sourceCleanupTableKeys": [
                str(item) for item in snapshot.get("sourceCleanupTableKeys") or [] if str(item)
            ],
            "sourceCleanupSnapshots": [
                dict(item) for item in snapshot.get("sourceCleanupSnapshots") or [] if isinstance(item, dict)
            ],
        }

    def consume_conflicts(self, connection: WorkspaceDatabaseConnection, token: str) -> None:
        _ensure_conflict_table(connection)
        connection.execute(
            f"DELETE FROM {quote_identifier(TALENT_SYNC_CONFLICT_TABLE)} "
            'WHERE "冲突令牌" = ? AND "用户工作区键" = ? AND "工作区键" = ?',
            (token, self.user_workspace_key, self.workspace_key),
        )

    def sync_table(
        self, connection: WorkspaceDatabaseConnection, job_key: str, timestamp: str,
    ) -> dict[str, Any]:
        sources = find_talent_sources_for_sync(connection)
        if not sources:
            raise TalentSyncSourcesMissing
        cleanup_sources = [str(source.get("tableKey") or "") for source in sources if source.get("tableKey")]
        before_rows = len(load_talent_map_rows(connection))
        response = sync_talent_sources(connection, sources, timestamp)
        cleanup_candidates = build_source_cleanup_candidates(connection, cleanup_sources)
        conflicts = response.get("conflicts") or []
        registration, cleanup_snapshots = self.register_conflicts(connection, conflicts, cleanup_candidates)
        response.update(registration)
        response["sourceCleanupCandidates"] = [] if conflicts else cleanup_candidates
        summary = response.get("syncSummary") or {}
        filled_video_accounts = int(summary.get("filledBlankVideoAccounts") or 0)
        response["syncReceipt"] = _record_operation(
            connection,
            job_key=job_key,
            job_type=TALENT_TABLE_SYNC_JOB_TYPE,
            action="sync-table",
            imported_rows=int(summary.get("scannedRows") or 0),
            inserted_rows=int(summary.get("insertedTalentIds") or 0),
            updated_rows=int(summary.get("filledBlankNicknames") or 0) + filled_video_accounts,
            overwritten_rows=0,
            skipped_rows=len(conflicts),
            before_rows=before_rows,
            after_rows=len(response.get("talentMap") or []),
            conflict_rule="preserve-existing",
            details={
                "conflictCount": len(conflicts),
                "conflictItems": conflicts,
                "conflictToken": registration["conflictToken"],
                "sourceCleanupSnapshots": cleanup_snapshots,
                "sourceTableKeys": cleanup_sources,
                TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL: filled_video_accounts,
            },
        )
        return response

    def resolve_conflicts(
        self, connection: WorkspaceDatabaseConnection, job_key: str, token: str, decision: str, timestamp: str,
    ) -> dict[str, Any]:
        if decision not in {"keep", "overwrite"}:
            raise ValueError("请选择保留已有或覆盖已有")
        conflict_state = self.reserve_conflicts(connection, token)
        conflicts = conflict_state["conflicts"]
        ensure_talent_map_sync_columns(connection)
        before_rows = len(load_talent_map_rows(connection))
        overwritten_count = _overwrite_conflicts(connection, conflicts, timestamp) if decision == "overwrite" else 0
        talent_map = load_talent_map_rows(connection)
        cleanup_candidates = _refresh_cleanup_candidates(
            connection,
            conflict_state.get("sourceCleanupSnapshots") or [],
        )
        resolution_receipt = _record_operation(
            connection,
            job_key=job_key,
            job_type="talent-map-conflict-resolution",
            action="resolve-conflicts",
            imported_rows=len(conflicts),
            inserted_rows=0,
            updated_rows=0,
            overwritten_rows=overwritten_count,
            skipped_rows=len(conflicts) if decision == "keep" else 0,
            before_rows=before_rows,
            after_rows=len(talent_map),
            conflict_rule=decision,
            details={"conflicts": len(conflicts), "decision": decision},
        )
        self.consume_conflicts(connection, token)
        return _resolution_response(talent_map, decision, resolution_receipt, cleanup_candidates)

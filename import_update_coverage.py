"""Carry unresolved inputs, never import authority, to an unpublished DuckDB copy.

An owner may independently establish coverage using a newer batch of complete
replacements. Only the old input gap is settled. Original tasks retain their
subject, terminal state and audit history.
"""
from __future__ import annotations

import json
import re
from uuid import uuid4

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json as digest
from import_job_runtime import ImportRuntimeConflict, ImportRuntimeError, ImportRuntimeForbidden, ImportRuntimeNotFound
from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_TERMINAL_STATUSES, IMPORT_UPLOAD_TABLE
from import_update_batch import (
    BATCH, BATCH_KEY, COPIES, COVERAGE, MEMBER, SCOPE, TABLE, _scope, member_batches, update_batches, written_version,
)
from sqlite_helpers import table_exists

MISMATCH = "缺口、核对范围或数据版本已变化，请重新核对本沙盒的完整替换批次"
SHA = re.compile("[a-f0-9]{64}")


def _inputs(db, batch):
    """An exact file match covers the whole period and population, including undated funds."""
    scope = _scope(db)
    if batch.get("copied"):
        row = db.execute(f'SELECT evidence, created FROM "{COPIES}" WHERE {BATCH}',
                         [*scope, batch["batchKey"]]).fetchone()
        return json.loads(row[0]), row[1], {}
    if (any(i["status"] not in IMPORT_TERMINAL_STATUSES for i in batch["items"])
            or not table_exists(db, IMPORT_UPLOAD_TABLE)):
        return {}, None, {}
    keys = [i["jobKey"] for i in batch["items"]]
    rows = db.execute(f'''SELECT j."目标表键", u."文件摘要", u."扩展名", b.created,
        json_extract_string(TRY_CAST(j."结果JSON" AS JSON), '$.coverageVersion')
        FROM "{TABLE}" b JOIN "{IMPORT_EXECUTION_JOB_TABLE}" j
          ON b.owner_key=j."用户工作区键" COLLATE "binary" AND b.workspace_key=j."沙盒工作区键" COLLATE "binary"
          AND b.member_key=j."操作者" COLLATE "binary" AND b.member_role=j."角色" COLLATE "binary"
          AND b.batch_key=json_extract_string(TRY_CAST(j."更新批次JSON" AS JSON), '$.batchKey') COLLATE "binary"
        JOIN "{IMPORT_UPLOAD_TABLE}" u ON j."上传令牌"=u."上传令牌" COLLATE "binary"
          AND u."用户工作区键" COLLATE "binary"=b.owner_key AND u."沙盒工作区键" COLLATE "binary"=b.workspace_key
        WHERE {BATCH} AND j."导入动作" COLLATE "binary"='replace'
          AND (json_extract_string(TRY_CAST(j."错误JSON" AS JSON), '$.code') IS DISTINCT FROM 'SNAPSHOT_TRANSIENT_IMPORT_REMOVED'
               OR json_extract_string(TRY_CAST(j."错误JSON" AS JSON), '$.previewSealed')='true')
          AND j."任务键" COLLATE "binary" IN (SELECT unnest(?))''',
        [*scope, batch["batchKey"], keys]).fetchall()
    if len(rows) != len(keys) or any(not SHA.fullmatch(row[1]) for row in rows):
        return {}, None, {}
    files = {row[0]: [row[1], row[2]] for row in rows}
    return files, rows[0][3], {row[0]: row[4] for row in rows}


def bind_copy(project_root, copied_path, user, source, target):
    """Read only the *source scope in the verified copy*. Never follow a live source."""
    from storage_engine import WorkspaceStorageDescriptor
    from workspace_database import connect_workspace_database

    if not all((user, source, target)) or source == target:
        raise ValueError("更新缺口需要独立的同级目标沙盒")
    desc = WorkspaceStorageDescriptor("duckdb", copied_path, user, source)
    with connect_workspace_database(desc, project_root=project_root, purpose="write", close_on_context_exit=True) as db:
        if not table_exists(db, TABLE) and not table_exists(db, COPIES):
            return
        for table in (TABLE, COPIES, COVERAGE):
            if table_exists(db, table) and db.execute(
                    f'SELECT 1 FROM "{table}" WHERE {SCOPE} LIMIT 1', [user, target]).fetchone():
                raise ValueError("更新副本已有同名目标沙盒记录")
        pending = [batch for batch in update_batches(db) if batch["started"]]
        if not pending:
            return
        db.execute(f'''CREATE TABLE IF NOT EXISTS "{COPIES}" (
            owner_key TEXT NOT NULL, workspace_key TEXT NOT NULL, batch_key TEXT NOT NULL,
            items TEXT NOT NULL, evidence TEXT NOT NULL, created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (owner_key, workspace_key, batch_key))''')
        for batch in pending:
            files, _, _ = _inputs(db, batch)
            items = [dict(tableKey=i["tableKey"], status=i["status"], jobKey="") for i in batch["items"]]
            db.execute(f'''INSERT INTO "{COPIES}" (owner_key, workspace_key, batch_key, items, evidence)
                VALUES (?, ?, ?, ?, ?)''',
                [user, target, "gap_" + uuid4().hex, compact_sorted_json(items), compact_sorted_json(files)])


def _candidate(db, member, files, created):
    # A later, different replacement cannot silently fall back to an earlier matching upload.
    if not files or not table_exists(db, TABLE):
        return None
    row = db.execute(f'''SELECT batch_key FROM "{TABLE}" WHERE {SCOPE} AND {MEMBER}
        AND started AND closed_request IS NULL AND created > ?
        AND list_sort(json_keys(jobs))=? ORDER BY created DESC, batch_key LIMIT 1''',
        [*_scope(db), *member, created, sorted(files)]).fetchone()
    if row:
        batch = member_batches(db, member, row[0])[0]
        if batch["completed"] == len(files) and not batch.get("covered"):
            actual, _, stamps = _inputs(db, batch)
            if files == actual and all(SHA.fullmatch(s or "") for s in stamps.values()):
                return batch, stamps
    return None


def _owner(member):
    if member[1] != "owner":
        raise ImportRuntimeForbidden("仅当前所有者可独立核对更新缺口")


def _gaps(db, member):
    _owner(member)
    scope = _scope(db)
    for batch in update_batches(db):
        if not batch["started"]:
            continue
        key = batch["batchKey"]
        copied = bool(batch.get("copied"))
        if not copied and db.execute(
                f'SELECT 1 FROM "{TABLE}" WHERE {BATCH} AND {MEMBER}', [*scope, key, *member]).fetchone():
            continue
        files, created, _ = _inputs(db, batch)
        gap = dict(gapKey=digest(["update-gap", scope, key]), copied=copied,
                   tableKeys=[i["tableKey"] for i in batch["items"]],
                   pendingTables=[i["tableKey"] for i in batch["items"] if i["status"] != "succeeded"])
        candidate = _candidate(db, member, files, created)
        if candidate:
            gap["batchKey"] = candidate[0]["batchKey"]
        elif not files:
            gap["reason"] = ("原回执或完整替换依据不足，请核对原始文件和恢复点，暂时保留暂停。" if copied
                             else "请原成员先核实任务、结束未确认的预演。回执不全或非整表替换时继续暂停。")
        else:
            gap["reason"] = "请用相同原文件在此沙盒逐表完整替换，再刷新核对。文件、范围或期间不同将保持暂停。"
        yield key, gap, batch, files, candidate


def list_gaps(db, member):
    return [gap for _, gap, *_ in _gaps(db, member)]


def _verify(db, member, gap_key, batch_key):
    _owner(member)
    if not SHA.fullmatch(gap_key) or not BATCH_KEY.fullmatch(batch_key):
        raise ImportRuntimeError("请核对缺口和新批次号")
    for prior, gap, batch, files, candidate in _gaps(db, member):
        if gap["gapKey"] != gap_key:
            continue
        if not candidate or gap["batchKey"] != batch_key:
            break
        replacement, stamps = candidate
        if any(written_version(db, key) != stamp for key, stamp in stamps.items()):
            break
        proof = digest(["update-coverage-v1", _scope(db), member, batch, files, replacement, stamps])
        return prior, dict(gap, digest=proof)
    raise ImportRuntimeConflict(MISMATCH)


def preview(db, member, gap_key, batch_key):
    return _verify(db, member, gap_key, batch_key)[1]


def cover(db, member, body):
    prior, proof = _verify(db, member, body["gapKey"], body["batchKey"])
    if body["digest"] != proof["digest"]:
        raise ImportRuntimeConflict(MISMATCH)
    scope = _scope(db)
    if not proof["copied"]:
        # Serialize with the original member replacing a canceled preview on
        # the short import-control path. Never close, reassign or sign that job.
        locked = db.execute(f'''UPDATE "{TABLE}" SET started=TRUE
            WHERE {BATCH} AND started AND closed_request IS NULL RETURNING batch_key''', [*scope, prior]).fetchone()
        if not locked:
            raise ImportRuntimeConflict(MISMATCH)
    db.execute(f'''CREATE TABLE IF NOT EXISTS "{COVERAGE}" (
        owner_key TEXT NOT NULL, workspace_key TEXT NOT NULL, prior_key TEXT NOT NULL,
        member_key TEXT NOT NULL, member_role TEXT NOT NULL, request_key TEXT NOT NULL,
        receipt TEXT NOT NULL, created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (owner_key, workspace_key, prior_key), UNIQUE (owner_key, workspace_key, request_key))''')
    db.execute(f'''INSERT INTO "{COVERAGE}"
        (owner_key, workspace_key, prior_key, member_key, member_role, request_key, receipt)
        VALUES (?, ?, ?, ?, ?, ?, ?)''',
        [*scope, prior, *member, body["requestKey"], compact_sorted_json(dict(proof, requestKey=body["requestKey"]))])


def receipt(db, member, request_key):
    _owner(member)
    if table_exists(db, COVERAGE):
        row = db.execute(f'''SELECT receipt FROM "{COVERAGE}" WHERE {SCOPE} AND {MEMBER}
            AND request_key COLLATE "binary"=?''', [*_scope(db), *member, request_key]).fetchone()
        if row:
            return json.loads(row[0])
    raise ImportRuntimeNotFound("未找到当前所有者的核对回执，请按原请求号复查")

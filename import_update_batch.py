"""Durable membership for individually confirmed updates of existing tables."""
from __future__ import annotations

import json
import re
from collections import Counter
from copy import deepcopy

from bi_metadata import read_registered_table_keys
from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from field_equivalence_store import EquivalenceStore, TABLE as SOURCES
from import_job_runtime import (
    ImportRuntimeConflict, ImportRuntimeError, ImportRuntimeNotFound, import_job_preview_is_expired, update_import_job,
)
from import_job_schema import IMPORT_ACTIVE_STATUSES, IMPORT_EXECUTION_JOB_TABLE, IMPORT_JOB_STATUSES
from relationship_tools import RELATIONSHIP_REFERENCE_TABLES
from workspace_database import database_table_names


TABLE = "多表更新批次"
COPIES = "多表更新副本缺口"
COVERAGE = "多表更新核对回执"
BATCH_KEY = re.compile(r"update_[0-9a-f]{32}")
IN_FLIGHT = IMPORT_ACTIVE_STATUSES | {"unknown"}
SCOPE = 'owner_key COLLATE "binary"=? AND workspace_key COLLATE "binary"=?'
BATCH = SCOPE + ' AND batch_key COLLATE "binary"=?'
MEMBER = 'member_key COLLATE "binary"=? AND member_role COLLATE "binary"=?'
DRIFT = "本批已写入的表已变化或缺少版本依据。请返回文件导入，刷新未完成批次。核对后可结束本批，按现状重新预演，勿重复追加。"


def _scope(db):
    descriptor = db.descriptor
    keys = descriptor.user_workspace_key, descriptor.workspace_key
    if descriptor.engine != "duckdb" or not all(keys):
        raise ImportRuntimeError("多表更新需要明确的用户工作区和沙盒")
    return keys


def _ensure(db):
    # A source receipt changes transactionally on imports and source deletion.
    # Install its existing store even before the first field-equivalence scan.
    EquivalenceStore(db).ensure()
    db.execute(f'''CREATE TABLE IF NOT EXISTS "{TABLE}" (
        owner_key TEXT NOT NULL, workspace_key TEXT NOT NULL, batch_key TEXT NOT NULL,
        member_key TEXT NOT NULL, member_role TEXT NOT NULL, jobs TEXT NOT NULL,
        started BOOLEAN NOT NULL DEFAULT FALSE, closed_request TEXT, closed_digest TEXT,
        created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (owner_key, workspace_key, batch_key))''')


def _generations(db, tables, catalog):
    """Read only scoped change tokens, including no-op merges with no prior token."""
    if SOURCES not in catalog:
        return {}
    scope = _scope(db)
    rows = db.execute(f'''SELECT item_key, body FROM "{SOURCES}"
        WHERE {SCOPE} AND category='source' AND item_key COLLATE "binary" IN (SELECT unnest(?))''',
        [*scope, sorted(tables)]).fetchall()
    latest = dict(rows)
    return {key: sha256_compact_sorted_json([scope, key, latest.get(key)])
            for key in tables if key in catalog}


def written_version(db, key):
    from query_snapshot import QueryVersionChanged, _table_stamp

    try:
        return sha256_compact_sorted_json([_scope(db), _table_stamp(db, key)], default=str)
    except QueryVersionChanged:
        return None


def record_versions(db, table, result):
    stamp = written_version(db, table)
    if not stamp:
        raise ImportRuntimeConflict(DRIFT, {"committed": False})
    result["coverageVersion"] = stamp
    result["updateVersion"] = _generations(db, {table}, set(database_table_names(db)))[table]


def _check_peers(db, batches, catalog):
    """Inspect live unfinished batches only, never reinterpret completed history."""
    active = [b for b in batches if b["started"] and not b.get("closed") and not b.get("covered")
              and 0 < b["completed"] < len(b["items"])]
    if not active:
        return
    keys = [i["jobKey"] for b in active for i in b["items"] if i["status"] == "succeeded"]
    # Only read results for jobs already matched to their subject, batch and
    # table by _batches. Parsing every historical result scales with file count.
    rows = db.execute(f'''SELECT "任务键", json_extract_string(TRY_CAST("结果JSON" AS JSON),
            ['$.updateVersion', '$.coverageVersion'])
        FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "用户工作区键" COLLATE "binary"=?
        AND "沙盒工作区键" COLLATE "binary"=? AND "任务键" COLLATE "binary" IN (SELECT unnest(?))''',
        [*_scope(db), keys]).fetchall()
    saved = dict(rows)
    latest = _generations(db, {i["tableKey"] for b in active for i in b["items"]}, catalog)
    for batch in active:
        observed = {}
        stale = []
        last = batch["completed"] + 1 == len(batch["items"])
        for item in batch["items"]:
            table = item["tableKey"]
            token = latest.get(table)
            observed[table] = token
            if item["status"] != "succeeded":
                continue
            generation, stamp = saved.get(item["jobKey"]) or (None, None)
            if not re.fullmatch("[a-f0-9]{64}", stamp or "") or (generation and generation != token):
                stale.append(table)
            elif last or not generation:
                # Verify the actual data before the last write and for older
                # owner replacements that recorded only a physical stamp.
                current = written_version(db, table)
                observed[table] = [token, current]
                if current != stamp:
                    stale.append(table)
        if stale:
            batch["staleTables"] = stale
        batch["digest"] = sha256_compact_sorted_json([batch["digest"], observed, stale])


def _uncovered(scope, args, catalog):
    if COVERAGE not in catalog:
        return ""
    args.extend(scope)
    return f' AND batch_key COLLATE "binary" NOT IN (SELECT prior_key FROM "{COVERAGE}" WHERE {SCOPE})'


def _batches(db, *, member=None, batch_key=None, started_only=False, tables=None, catalog=None):
    """Read persisted control rows, including jobs outside the dashboard's recent history."""
    if catalog is None:
        catalog = set(database_table_names(db))
    if TABLE not in catalog:
        return []
    scope = _scope(db)
    if started_only and not db.execute(f'''SELECT 1 FROM "{TABLE}" WHERE {SCOPE}
            AND started AND closed_request IS NULL LIMIT 1''', scope).fetchone():
        return []
    where = SCOPE
    args = [*scope]
    if member is not None:
        where += " AND " + MEMBER
        args.extend(member)
    if batch_key is not None:
        where += ' AND batch_key COLLATE "binary"=?'
        args.append(batch_key)
    else:
        where += " AND closed_request IS NULL"
    if started_only:
        where += " AND started"
    if batch_key is None:
        where += _uncovered(scope, args, catalog)
    if tables is not None:
        where += " AND list_has_any(json_keys(jobs), ?)"
        args.append(sorted(tables))
    # Retain all siblings for any incomplete batch. In particular, a job
    # missing from the scoped LEFT JOIN is still an unresolved input.
    pending = "" if batch_key is not None else """
        QUALIFY bool_or(j."状态" COLLATE "binary" IS DISTINCT FROM 'succeeded')
                OVER (PARTITION BY e.batch_key)"""
    rows = db.execute(f'''WITH batches AS (SELECT * FROM "{TABLE}" WHERE {where}),
        members AS (SELECT b.*, unnest(map_entries(jobs::JSON::MAP(VARCHAR, VARCHAR))) AS k FROM batches b),
        entries AS (SELECT m.*, k.key AS target, k.value AS job FROM members m)
        SELECT e.batch_key, e.started, e.closed_request, e.closed_digest, e.target, e.job,
               j."状态", j."过期时间", e.member_key, e.member_role
        FROM entries e LEFT JOIN "{IMPORT_EXECUTION_JOB_TABLE}" j
          ON j."任务键" COLLATE "binary"=e.job AND j."目标表键" COLLATE "binary"=e.target
          AND j."用户工作区键" COLLATE "binary"=e.owner_key AND j."沙盒工作区键" COLLATE "binary"=e.workspace_key
          AND j."操作者" COLLATE "binary"=e.member_key AND j."角色" COLLATE "binary"=e.member_role
          AND j."来源" COLLATE "binary"='frontend' AND j."执行方式" COLLATE "binary"='preview'
          AND json_extract_string(TRY_CAST(j."更新批次JSON" AS JSON), '$.batchKey') COLLATE "binary"=e.batch_key
        {pending}
        ORDER BY e.created DESC, e.batch_key, e.target''', args).fetchall()
    grouped = {}
    for key, started, closed, digest, table, job, status, expiry, actor, role in rows:
        batch = grouped.setdefault(key, dict(batchKey=key, started=started, completed=0, items=[], member=(actor, role)))
        if closed:
            batch.update(closed=True, requestKey=closed, digest=digest)
        state = status if status in IMPORT_JOB_STATUSES else "unknown" if job else "unplanned"
        # A sealed preview can expire before the background cleanup persists
        # the transition. Apply the same effective state as the read-only receipt.
        if import_job_preview_is_expired({"status": state, "expiresAt": expiry}):
            state = "preview-stale"
        batch["items"].append(dict(tableKey=table, jobKey=job, status=state))
        batch["completed"] += int(state == "succeeded")
    for batch in grouped.values():
        subject = batch.pop("member")
        if not batch.get("closed"):
            batch["digest"] = sha256_compact_sorted_json([scope, subject, batch])
            batch["canClose"] = batch["completed"] < len(batch["items"]) and not any(
                i["status"] in IN_FLIGHT for i in batch["items"])
            if batch_key is not None and COVERAGE in catalog and db.execute(
                    f'SELECT 1 FROM "{COVERAGE}" WHERE {SCOPE} AND prior_key COLLATE "binary"=?',
                    [*scope, batch_key]).fetchone():
                batch.update(covered=True, canClose=False)
    return list(grouped.values())


def copied_gaps(db, catalog):
    if COPIES not in catalog:
        return []
    scope = _scope(db)
    args = list(scope)
    where = SCOPE + _uncovered(scope, args, catalog)
    return [dict(batchKey=key, started=True, items=json.loads(items), copied=True, canClose=False)
            for key, items in db.execute(f'SELECT batch_key, items FROM "{COPIES}" WHERE {where} ORDER BY batch_key',
                                         args).fetchall()]


def update_batches(db, bindings=None):
    """Only a started batch can pause decisions, and only for an unfinished input."""
    tables = set(bindings.values()) if bindings is not None else None
    if tables is not None and not tables:
        return []
    cache = getattr(db, "snapshot_cache", None)
    key = ("pending-updates", _scope(db), frozenset(tables) if tables else None)
    if cache is not None and key in cache:
        return deepcopy(cache[key])
    catalog = set(database_table_names(db))
    batches = _batches(db, started_only=tables is not None, tables=tables, catalog=catalog)
    result = [batch for batch in batches + copied_gaps(db, catalog)
              if any(item["status"] != "succeeded" and (tables is None or item["tableKey"] in tables)
                     for item in batch["items"])]
    if cache is not None:
        cache[key] = deepcopy(result)
    return result


def pending_digests(db):
    """Started batches only. Their digests include scoped job identities and status, never table contents."""
    return [batch["digest"] for batch in _batches(db, started_only=True)]


def pending_updates(db, bindings):
    """A preview alone never changes a decision or an existing confirmation."""
    tables = set(bindings.values())
    return [dict(tableKey=item["tableKey"], jobKey=item["jobKey"] or "", status=item["status"])
            for batch in update_batches(db, bindings) if batch["started"] for item in batch["items"]
            if item["status"] != "succeeded" and item["tableKey"] in tables]


def visible_pending_jobs(db, member, pending):
    """Resolve disclosure from batch membership, without reading any business rows."""
    tables = {item["tableKey"] for item in pending if item["jobKey"]}
    if not tables:
        return set()
    requested = {(item["tableKey"], item["jobKey"]) for item in pending if item["jobKey"]}
    batches = _batches(db, member=member, started_only=True, tables=tables)
    return {i["jobKey"] for b in batches for i in b["items"] if (i["tableKey"], i["jobKey"]) in requested}


def member_batches(db, member, batch_key=None):
    if batch_key is not None and (not isinstance(batch_key, str) or not BATCH_KEY.fullmatch(batch_key)):
        raise ImportRuntimeError("请提供原多表更新批次号")
    catalog = set(database_table_names(db))
    rows = _batches(db, member=member, batch_key=batch_key, catalog=catalog)
    _check_peers(db, rows, catalog)
    if batch_key is not None:
        if not rows:
            raise ImportRuntimeNotFound("未找到当前成员的多表更新批次")
        return rows
    return [row for row in rows if row["completed"] < len(row["items"])]


def validate_intent(value):
    if (not isinstance(value, dict) or value.keys() - {"batchKey", "tableKeys", "replacesJobKey"}
            or not isinstance(value.get("batchKey"), str) or not BATCH_KEY.fullmatch(value["batchKey"])):
        raise ImportRuntimeError("请核对多表更新批次号", {"committed": False})
    keys = value.get("tableKeys")
    if (not isinstance(keys, list) or not 2 <= len(keys) <= 200
            or any(not isinstance(k, str) or not k or k != k.strip() for k in keys)
            or len(set(keys)) != len(keys)):
        raise ImportRuntimeError("每批请选择 2 到 200 张不同的已有表", {"committed": False})
    if "replacesJobKey" in value and (not isinstance(value["replacesJobKey"], str)
            or not re.fullmatch("importjob_[0-9a-f]{32}", value["replacesJobKey"])):
        raise ImportRuntimeError("请核对准备替换的原预演任务号", {"committed": False})
    return {**value, "tableKeys": sorted(keys)}


def _supersede(db, item):
    if item["status"] != "preview-ready":
        return
    message = "多表更新已结束或已换用新预演，请核对原批次"
    update_import_job(db, item["jobKey"], *_scope(db), status="preview-stale", stage="preview-stale",
                      progress=100, message=message, error={"code": "IMPORT_BATCH_CHANGED", "message": message})


def _check_job(db, job):
    intent = job["updateBatch"]
    if (_scope(db) != (job["userWorkspaceKey"], job["workspaceKey"])
            or job["source"] != "frontend" or job["role"] not in {"owner", "editor"}
            or job["batchKey"] or job["execution"] != "preview" or job["action"] == "create"
            or job["tableKey"] not in intent["tableKeys"]):
        raise ImportRuntimeConflict("多表更新只关联本工作区内已选表的逐份预演", {"committed": False})
    return intent, (job["actor"], job["role"])


def _verified_items(db, member, key):
    batch = member_batches(db, member, key)[0]
    if batch.get("closed") or batch.get("covered") or any(item["status"] == "unknown" for item in batch["items"]):
        raise ImportRuntimeConflict("批次已结束或原回执缺失，请核对原任务", {"committed": False})
    if batch.get("staleTables"):
        raise ImportRuntimeConflict(DRIFT, {"committed": False, "code": "IMPORT_UPDATE_CHANGED",
                                           "staleTables": batch["staleTables"]})
    return batch["items"]


def verify_write(db, job):
    """A queue delay can place another import between confirmation and the write lock."""
    if not job.get("updateBatch"):
        return
    intent, member = _check_job(db, job)
    items = _verified_items(db, member, intent["batchKey"])
    if sorted(i["tableKey"] for i in items) != intent["tableKeys"] or not any(
            i["jobKey"] == job["jobKey"] and i["tableKey"] == job["tableKey"]
            and i["status"] == "committing" for i in items):
        raise ImportRuntimeConflict("原预演已被替换或批次已结束，请重新核对", {"committed": False})
    EquivalenceStore(db).ensure()


def attach(db, job):
    """Enlist the new preview in the same transaction as its durable job."""
    if not job.get("updateBatch"):
        return
    intent, member = _check_job(db, job)
    keys = intent["tableKeys"]
    registered = Counter(read_registered_table_keys(db))
    if any(registered[k] != 1 or k in RELATIONSHIP_REFERENCE_TABLES for k in keys):
        raise ImportRuntimeConflict("目标表已变化，请重新核对更新范围", {"committed": False})
    _ensure(db)
    identity = (*_scope(db), intent["batchKey"])
    row = db.execute(f'SELECT jobs, member_key, member_role, closed_request FROM "{TABLE}" WHERE {BATCH}',
                     identity).fetchone()
    target = job["tableKey"]
    previous = intent.get("replacesJobKey", "")
    jobs = json.loads(row[0]) if row else dict.fromkeys(keys, "")
    if ((row and ((row[1], row[2]) != member or row[3])) or sorted(jobs) != keys or jobs[target] != previous):
        raise ImportRuntimeConflict("多表更新范围或原任务已变化，请先核对原批次", {"committed": False})
    if row:
        items = _verified_items(db, member, intent["batchKey"])
        item = next(i for i in items if i["tableKey"] == target)
        if item["status"] in IN_FLIGHT or item["status"] == "succeeded":
            raise ImportRuntimeConflict("原任务已写入或结果待核实，不能更换预演", {"committed": False})
        _supersede(db, item)
    jobs[target] = job["jobKey"]
    if row:
        updated = db.execute(f'''UPDATE "{TABLE}" SET jobs=? WHERE {BATCH} AND {MEMBER}
            AND jobs=? AND closed_request IS NULL RETURNING batch_key''',
            [compact_sorted_json(jobs), *identity, *member, row[0]]).fetchone()
        if not updated:
            raise ImportRuntimeConflict("批次已变化，请重新核对", {"committed": False})
    else:
        db.execute(f'''INSERT INTO "{TABLE}" (owner_key, workspace_key, batch_key, member_key, member_role, jobs)
            VALUES (?, ?, ?, ?, ?, ?)''', [*identity, *member, compact_sorted_json(jobs)])


def start(db, job):
    """Keep the original membership even if the first write later fails or is canceled."""
    if not job.get("updateBatch"):
        return
    intent, member = _check_job(db, job)
    _verified_items(db, member, intent["batchKey"])
    row = db.execute(f'''UPDATE "{TABLE}" SET started=TRUE WHERE {BATCH} AND {MEMBER}
        AND closed_request IS NULL RETURNING jobs''', [*_scope(db), intent["batchKey"], *member]).fetchone()
    jobs = json.loads(row[0]) if row else {}
    if sorted(jobs) != intent["tableKeys"] or jobs.get(job["tableKey"]) != job["jobKey"]:
        raise ImportRuntimeConflict("原预演已被替换或批次已结束，请重新核对", {"committed": False})


def close(db, member, batch_key, digest, request_key):
    batch = member_batches(db, member, batch_key)[0]
    if not batch.get("canClose") or batch["digest"] != digest:
        raise ImportRuntimeConflict("原批次已变化或有任务结果待核实，请重新核对")
    for item in batch["items"]:
        _supersede(db, item)
    changed = db.execute(f'''UPDATE "{TABLE}" SET closed_request=?, closed_digest=?
        WHERE {BATCH} AND {MEMBER} AND closed_request IS NULL RETURNING batch_key''',
        [request_key, digest, *_scope(db), batch_key, *member]).fetchone()
    if not changed:
        raise ImportRuntimeConflict("原批次已变化，请重新核对")

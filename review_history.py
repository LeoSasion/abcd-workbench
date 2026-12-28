"""Read-only review history. Never import confirmations or activate plans in a copy."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date

from decision_review import validate_plan
from deterministic_json import compact_sorted_json
from product_hardening import AUDIT_EVENT_TABLE
from review_experience import summarize
from sqlite_helpers import table_exists
from workspace_schema import NAV_TABLE

PLAN = "服装经营复盘方案"
ITEMS = "经营复盘跟进"
HISTORY = "经营复盘方案历史"

# Codes, not free text or foreign identifiers, travel between stores.
METHODS = {
    "orderLines": {"listing": "调整商品上架时段", "schedule": "调整直播排期"},
    "netSalesAmount": {"mix": "调整主推商品组合", "schedule": "调整直播排期"},
    "netSalesQty": {"stock": "补齐断码库存", "listing": "调整商品上架时段"},
    "refundAmount": {"sizing": "补充商品尺码说明", "quality": "加强发货前质检"},
    "shop": {"stock": "补齐断码库存", "mix": "调整主推商品组合"},
}


def scope(db):
    desc = db.descriptor
    keys = (desc.user_workspace_key, desc.workspace_key)
    if desc.engine != "duckdb" or not all(keys):
        raise ValueError("日常复盘需要明确的用户工作区和沙盒")
    return keys


def _current(db):
    if table_exists(db, PLAN):
        row = db.execute(f'''SELECT revision FROM "{PLAN}"
            WHERE owner_key=? AND workspace_key=? AND body IS NOT NULL''', scope(db)).fetchone()
        if row:
            return row[0]
    return ""


def impact(db, revision):
    """Bind confirmation to every affected item, including edits that leave counts unchanged."""
    keys = scope(db)
    previous = _current(db)
    digest = hashlib.sha256(compact_sorted_json([*keys, revision, previous]).encode())
    pending = closed = samples = 0
    if previous and table_exists(db, ITEMS):
        for key, opened, fingerprint in db.execute(f'''SELECT item_key, closed IS NULL,
                sha256(coalesce(closed, body)) FROM "{ITEMS}"
                WHERE owner_key=? AND workspace_key=? AND revision=? ORDER BY item_key''', (*keys, previous)):
            digest.update(compact_sorted_json([key, opened, fingerprint]).encode())
            pending += int(opened)
            closed += int(not opened)
        if closed:
            samples = sum(x["total"] for x in summarize(db, ITEMS, keys, previous, METHODS))
    return dict(revision=revision, impactKey=digest.hexdigest(), pending=pending, closed=closed, samples=samples)


def ensure_table(db):
    db.execute(f'''CREATE TABLE IF NOT EXISTS "{HISTORY}" (
        owner_key TEXT NOT NULL, workspace_key TEXT NOT NULL, revision TEXT NOT NULL,
        body TEXT NOT NULL, reason TEXT NOT NULL, archived TIMESTAMP NOT NULL,
        PRIMARY KEY (owner_key, workspace_key, revision))''')


def retain(db, reason, *, copied_from=None):
    """Save the actual old definition in the same transaction as the revision change."""
    user, sandbox = scope(db)
    if not table_exists(db, PLAN):
        return
    ensure_table(db)
    db.execute(f'''INSERT INTO "{HISTORY}" (owner_key, workspace_key, revision, body, reason, archived)
        SELECT owner_key, ?, revision, body, ?, CURRENT_TIMESTAMP FROM "{PLAN}"
        WHERE owner_key=? AND workspace_key=? AND body IS NOT NULL''',
        (sandbox, reason, user, copied_from or sandbox))


def bind_restored_copy(project_root, copied_path, user, source, target):
    """Only the unpublished, verified same-parent restore copy may acquire historical rows."""
    from storage_engine import WorkspaceStorageDescriptor
    from workspace_database import connect_workspace_database

    if not all((user, source, target)) or source == target:
        raise ValueError("恢复复盘历史需要独立的目标沙盒")
    descriptor = WorkspaceStorageDescriptor("duckdb", copied_path, user, target)
    with connect_workspace_database(descriptor, project_root=project_root, purpose="write", close_on_context_exit=True) as db:
        for table in (PLAN, HISTORY, ITEMS):
            if not table_exists(db, table):
                continue
            if db.execute(f'SELECT 1 FROM "{table}" WHERE owner_key=? AND workspace_key=? LIMIT 1',
                          (user, target)).fetchone():
                raise ValueError("恢复副本已有同名沙盒复盘记录，已停止恢复")
            if table != PLAN:
                db.execute(f'UPDATE "{table}" SET workspace_key=? WHERE owner_key=? AND workspace_key=?',
                           (target, user, source))
        # No active plan, tickets or source audit events are rebound to the new scope.
        retain(db, "restore", copied_from=source)


def snapshot_inventory(project_root, verified_path, user, sandbox):
    """Read aggregate counts only, from the already verified DuckDB snapshot."""
    from storage_engine import WorkspaceStorageDescriptor
    from workspace_database import connect_workspace_database

    desc = WorkspaceStorageDescriptor("duckdb", verified_path, user, sandbox)
    with connect_workspace_database(desc, project_root=project_root, purpose="query",
                                    read_only=True, close_on_context_exit=True) as db, db.read_snapshot():
        keys = scope(db)
        tables = db.execute(f'''SELECT count(DISTINCT "数据表键") FROM "{NAV_TABLE}"
            WHERE "模块类型"='table' ''').fetchone()[0] if table_exists(db, NAV_TABLE) else 0
        revisions = {_current(db)} - {""}
        if table_exists(db, HISTORY):
            revisions.update(row[0] for row in db.execute(f'''SELECT revision FROM "{HISTORY}"
                WHERE owner_key=? AND workspace_key=?''', keys))
        pending = closed = samples = 0
        if table_exists(db, ITEMS):
            counts = db.execute(f'''SELECT revision, count(*) FILTER (WHERE closed IS NULL), count(closed)
                FROM "{ITEMS}" WHERE owner_key=? AND workspace_key=? GROUP BY revision''', keys).fetchall()
            for revision, opened, finished in counts:
                revisions.add(revision)
                pending += opened
                closed += finished
                if finished:
                    samples += sum(x["total"] for x in summarize(db, ITEMS, keys, revision, METHODS))
        return dict(tables=tables, versions=len(revisions), pending=pending, closed=closed, samples=samples)


def _page(query):
    offset = query.get("offset", "0")
    if not re.fullmatch(r"[0-9]{1,9}", offset):
        raise ValueError("复盘历史页码无效")
    return int(offset)


def closed_record(value):
    item = json.loads(value)
    if item.get("method") and item.get("comparable") and "basisVerified" not in item:
        item["basisIssue"] = "旧结案未留存原期复算依据，仅供查阅"
    return item


def _record(value):
    # History is evidence, not an offer to act. Do not return private notes or targets.
    item = closed_record(value)
    fields = ("recorded", "start", "end", "base", "unit", "due", "task", "method",
              "checked", "startDate", "endDate", "current", "change", "outcome", "comparable",
              "nextReview", "label", "objectType", "objectName", "shop", "kind", "days",
              "pendingTask", "reviewDate", "currentObjectName", "awaitingReview",
              "basisIssue", "changedBase", "basisVerified", "revisedComparison")
    def project(row):
        return {k: v for k, v in row.items() if k in fields and isinstance(v, (str, int, float, type(None)))}

    result = project(item)
    if isinstance(item.get("execution"), dict):
        result["execution"] = project(item["execution"])
    if isinstance(item.get("observations"), list):
        result["observations"] = [project(step) for step in item["observations"] if isinstance(step, dict)]
    return result


def _current_closed(db, query):
    """Search only finished items of this revision, including entries before the latest six."""
    revision = query["current"]
    if not revision or revision != _current(db) or set(query) - {"current", "object", "from", "to", "offset", "count"}:
        raise ValueError("请重新计算当前方案后查询结案记录")
    offset, size = _page(query), 20
    term = query.get("object", "").strip()
    if len(term) > 120 or re.search(r"[\x00-\x1f\x7f]", term):
        raise ValueError("对象关键词限 120 个字符")
    start, end = query.get("from", ""), query.get("to", "")
    try:
        if any(day and date.fromisoformat(day).isoformat() != day for day in (start, end)) or start and end and start > end:
            raise ValueError
    except ValueError as error:
        raise ValueError("请核对结案日期范围") from error
    params = (*scope(db), revision)
    where = "owner_key=? AND workspace_key=? AND revision=? AND closed IS NOT NULL"
    count = db.execute(f'SELECT count(*) FROM "{ITEMS}" WHERE {where}', params).fetchone()[0] if table_exists(db, ITEMS) else 0
    # Finished items are immutable. New closures shift page boundaries, so
    # stop a paged lookup rather than silently skipping or duplicating rows.
    if "count" in query and query["count"] != str(count):
        raise ValueError("结案记录已更新，请从首页重新查询")
    rows = db.execute(f"""
        WITH ranked AS (
            SELECT closed, row_number() OVER (ORDER BY finished DESC, item_key) pos,
                   json_extract_string(closed, '$.checked') checked,
                   concat_ws(' ', json_extract_string(closed, '$.label'), json_extract_string(closed, '$.shop'),
                             json_extract_string(closed, '$.objectName'), json_extract_string(closed, '$.currentObjectName')) AS search_text
            FROM "{ITEMS}" WHERE {where})
        SELECT closed, pos, count(*) OVER () FROM ranked
        WHERE contains(lower(search_text), lower(?)) AND (?='' OR checked>=?) AND (?='' OR checked<=?)
        ORDER BY pos LIMIT ? OFFSET ?
    """, (*params, term, start, start, end, end, size, offset)).fetchall() if count else []
    if offset and not rows:
        raise ValueError("页码超出结案范围，请从首页重新查询")
    total = rows[0][2] if rows else 0
    return dict(revision=revision, closed=count, total=total, offset=offset, more=offset+size < total,
                records=[dict(_record(value), closed=True, recent=pos <= 6) for value, pos, _ in rows])


def history(db, query):
    """Bounded read of old revisions, including items whose pre-upgrade plan was not retained."""
    if "current" in query:
        return _current_closed(db, query)
    if set(query) - {"offset", "revision"}:
        raise ValueError("请指定历史版本或页码")
    keys, active = scope(db), _current(db)
    offset, size = _page(query), 20
    has_items = table_exists(db, ITEMS)
    has_history = table_exists(db, HISTORY)
    revision = query.get("revision")
    if revision is None:
        parts = []
        if has_history:
            parts.append(f'''SELECT revision, archived AS stamp, reason FROM "{HISTORY}"
                             WHERE owner_key=? AND workspace_key=?''')
        if has_items:
            parts.append(f'''SELECT revision, max(coalesce(finished, created)), NULL FROM "{ITEMS}"
                             WHERE owner_key=? AND workspace_key=? GROUP BY revision''')
        if not parts:
            return dict(versions=[], more=False)
        rows = db.execute(f'''SELECT revision, max(stamp), max(reason) FROM ({" UNION ALL ".join(parts)})
            AS versions(revision, stamp, reason) WHERE revision<>? GROUP BY revision
            ORDER BY max(stamp) DESC, revision LIMIT ? OFFSET ?''',
            (*keys * len(parts), active, size + 1, offset)).fetchall()
        return dict(versions=[dict(revision=r, day=str(stamp)[:10], reason=why or "legacy")
                              for r, stamp, why in rows[:size]], more=len(rows) > size)
    if revision == active or not re.fullmatch(r"[0-9a-f]{64}", revision):
        raise ValueError("请选择已归档的方案版本")
    params = (*keys, revision)
    where = "owner_key=? AND workspace_key=? AND revision=?"
    row = db.execute(f'SELECT body FROM "{HISTORY}" WHERE {where}', params).fetchone() if has_history else None
    pending, closed = db.execute(f'''SELECT count(*) FILTER (WHERE closed IS NULL), count(closed)
        FROM "{ITEMS}" WHERE {where}''', params).fetchone() if has_items else (0, 0)
    if not row and not pending and not closed:
        raise ValueError("当前沙盒没有该历史版本")
    records = db.execute(f'''SELECT coalesce(closed, body), closed IS NOT NULL FROM "{ITEMS}" WHERE {where}
        ORDER BY closed IS NOT NULL, coalesce(finished, created) DESC, item_key LIMIT ? OFFSET ?''',
        (*params, size, offset)).fetchall() if has_items else []
    plan = None
    if row:
        # A malformed historic definition must not mask the surviving follow-ups,
        # leak arbitrary keys or require a live lookup of an obsolete source.
        try:
            plan = json.loads(row[0])
            validate_plan(plan)
        except (ValueError, TypeError):
            plan = None
    return dict(revision=revision, plan=plan, pending=pending, closed=closed,
                records=[dict(_record(value), closed=done) for value, done in records],
                more=offset+size < pending+closed,
                experience=summarize(db, ITEMS, keys, revision, METHODS) if closed else [])


def receipt(db, query, actor, role):
    """No matching successful event means unknown, including a request still in flight."""
    key, action = query.get("requestKey", ""), query.get("action")
    if (set(query) != {"action", "requestKey"} or action not in ("start", "execute", "observe", "close")
            or not key.strip() or key != key.strip() or len(key) > 120):
        raise ValueError("请提供原请求号和跟进动作")
    row = None
    if actor and role in ("editor", "owner") and table_exists(db, AUDIT_EVENT_TABLE):
        row = db.execute(f'''SELECT "事件键" FROM "{AUDIT_EVENT_TABLE}"
            WHERE "用户工作区键"=? AND "沙盒工作区键"=? AND "操作者"=? AND "角色"=?
              AND "来源"='frontend' AND "对象类型"='apparel-followup' AND "动作"=?
              AND "请求幂等键"=? AND "状态" IN ('success','ok')''',
            (*scope(db), actor, role, action, key)).fetchone()
    result = dict(requestKey=key, action=action, status="unknown")
    if row and row[0]:
        result.update(status="committed", eventKey=row[0])
    return result

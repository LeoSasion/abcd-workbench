"""One versioned operating review plan per authenticated workspace pair."""
import hashlib
import json

from apparel_metrics import ROLE_LABELS, _binding_fields
import decision_review
import import_update_batch
import review_history
from review_history import PLAN as TABLE, scope as _scope
from product_hardening import AUDIT_EVENT_TABLE, run_audited_mutation
from deterministic_json import compact_sorted_json
from sqlite_helpers import table_exists
from workspace_schema import NAV_TABLE


class PlanConflict(ValueError):
    def __init__(self):
        super().__init__("复盘方案或绑定的数据源已变化，请重新读取后再操作")


def _digest(value):
    return hashlib.sha256(compact_sorted_json(value).encode("utf-8")).hexdigest()


def freshness(connection, actor, role):
    """Invalidate visible review results without reading business rows or changing plan identity."""
    scope = _scope(connection)
    # A same-size correction or a closed follow-up does not change the saved
    # plan. Check committed events in this sandbox, never an unscoped MAX(id).
    last = connection.execute(f'''
        SELECT "id", "事件键" FROM "{AUDIT_EVENT_TABLE}"
        WHERE "用户工作区键"=? AND "沙盒工作区键"=? AND "状态" IN ('success','ok')
          AND ("对象类型" IN ('data-source-import','data-import','import-update-gap','import-update-batch',
                             'first-import-batch','apparel-followup','source','trade-review','talent','talent-map')
               OR ("对象类型"='data-source' AND "动作"='talent-sync-cleanup')
               OR ("对象类型"='connector' AND "动作"='sync'))
        ORDER BY "id" DESC LIMIT 1''', scope).fetchone() if table_exists(connection, AUDIT_EVENT_TABLE) else None
    # Confirmation starts a gap before a successful write is audited. Failed
    # writes and replacement previews can also change the pending jobs.
    return _digest([scope, actor, role, list(last) if last else None, import_update_batch.pending_digests(connection)])


def ensure_table(connection):
    review_history.ensure_table(connection)
    connection.execute(f'''CREATE TABLE IF NOT EXISTS "{TABLE}" (
        owner_key TEXT NOT NULL, workspace_key TEXT NOT NULL, revision TEXT NOT NULL,
        body TEXT, sources TEXT NOT NULL, PRIMARY KEY (owner_key, workspace_key))''')


def validate_request(payload, user_workspace_key, workspace_key):
    if not isinstance(payload, dict) or set(payload) - {"impactKey"} != {"plan", "revision", "userWorkspaceKey", "workspaceKey"}:
        raise ValueError("请提供当前工作区、沙盒、复盘方案和版本")
    if "impactKey" in payload and (not isinstance(payload["impactKey"], str) or len(payload["impactKey"]) != 64):
        raise ValueError("请重新核对方案影响")
    if (payload["userWorkspaceKey"], payload["workspaceKey"]) != (user_workspace_key, workspace_key):
        raise ValueError("复盘方案与当前工作区不一致")
    if not isinstance(payload["revision"], str) or not payload["revision"].strip():
        raise ValueError("请先读取当前复盘方案的版本")
    if payload["plan"] is not None:
        decision_review.validate_plan(payload["plan"])


def _sources(connection, bindings):
    # A navigation id survives renames and data refreshes. An audited deletion
    # also invalidates the binding if a catalog restore reuses the original id.
    if decision_review.platform(bindings):
        decision_review.tables(connection, bindings)
    else:
        _binding_fields(connection, bindings)
    keys = tuple(bindings.values())
    placeholders = ",".join("?" for _ in keys)
    rows = connection.execute(f'''
        SELECT "数据表键", "id", "模块键", "创建时间"
        FROM "{NAV_TABLE}" WHERE "模块类型"='table' AND "数据表键" IN ({placeholders})
    ''', keys).fetchall()
    identities = {key: (row_id, module, str(created)) for key, row_id, module, created in rows}
    if len(rows) != len(keys) or set(identities) != set(keys):
        raise ValueError("数据源登记缺失或重复，请重新核对数据源")
    deleted = dict(connection.execute(f'''
        SELECT "对象键", MAX("id") FROM "{AUDIT_EVENT_TABLE}"
        WHERE "用户工作区键"=? AND "沙盒工作区键"=? AND "状态" IN ('success', 'ok')
          AND (("对象类型"='source' AND "动作"='delete')
            OR ("对象类型"='data-source' AND "动作"='talent-sync-cleanup'))
          AND "对象键" IN ({placeholders}) GROUP BY "对象键"
    ''', (*_scope(connection), *keys)).fetchall())
    return {role: _digest([key, identities[key], deleted.get(key)]) for role, key in bindings.items()}


def read(connection):
    """Read the saved choice without creating metadata or selecting substitutes."""
    scope = _scope(connection)
    row = None
    if table_exists(connection, TABLE):
        row = connection.execute(
            f'SELECT revision, body, sources FROM "{TABLE}" WHERE owner_key=? AND workspace_key=?', scope,
        ).fetchone()
    if not row:
        return {"plan": None, "revision": _digest(scope)}
    revision, body, sources = row
    result = {"plan": None, "revision": revision}
    if body is not None:
        current = None
        try:
            plan = json.loads(body)
            decision_review.validate_plan(plan)
            result["plan"] = plan
            current = _sources(connection, plan["bindings"])
            previous = json.loads(sources)
            labels = decision_review.NAMES if decision_review.platform(plan["bindings"]) else ROLE_LABELS
            for role in plan["bindings"]:
                if not isinstance(previous, dict) or current[role] != previous.get(role):
                    raise ValueError(f"{labels[role]}已更换数据源，请重新核对后保存")
        except json.JSONDecodeError:
            result["invalidReason"] = "保存的方案无法读取，请重新核对数据源后保存"
        except ValueError as error:
            result["invalidReason"] = str(error)
        if "invalidReason" in result:
            # Two successive replacements can have the same display message.
            result["revision"] = _digest([revision, current, result["invalidReason"]])
    return result


def validate_review_revision(connection, bindings, revision):
    """Recheck the plan inside the exact read snapshot used for the report."""
    state = read(connection)
    if not state["plan"] or state.get("invalidReason") or revision != state["revision"]:
        raise PlanConflict()
    if bindings != state["plan"]["bindings"]:
        raise PlanConflict()
    return state["plan"]


def save(connection, payload, spec):
    scope = _scope(connection)
    validate_request(payload, *scope)
    if scope != (spec.user_workspace_key, spec.workspace_key) or spec.role not in ("owner", "editor"):
        raise ValueError("当前成员不能修改此复盘方案")
    plan = payload["plan"]

    def mutation(target):
        state = read(target)
        if state["revision"] != payload["revision"]:
            raise PlanConflict()
        # An older client cannot confirm removal of thresholds it never displayed.
        if plan and "rules" not in plan and (state["plan"] or {}).get("rules"):
            raise ValueError("方案已有目标与预警。请刷新页面后确认保留或清除规则")
        previous = review_history.impact(target, state["revision"])
        if (previous["pending"] or previous["closed"] or "impactKey" in payload) and (
                previous["impactKey"] != payload.get("impactKey")):
            raise PlanConflict()
        sources = _sources(target, plan["bindings"]) if plan else {}
        review_history.retain(target, "save" if plan else "clear")
        ensure_table(target)
        # Clearing retains a fresh revision so a pre-save tab cannot overwrite it.
        revision = _digest([*scope, spec.event_key])
        target.execute(f'''INSERT INTO "{TABLE}" (owner_key, workspace_key, revision, body, sources)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT (owner_key, workspace_key)
            DO UPDATE SET revision=excluded.revision, body=excluded.body, sources=excluded.sources''',
            (*scope, revision, compact_sorted_json(plan) if plan else None, compact_sorted_json(sources)))
        return {"plan": plan, "revision": revision}

    outcome = run_audited_mutation(connection, spec, mutation)
    if outcome.replayed:
        state = read(connection)
        if state["revision"] != _digest([*scope, outcome.event_key]):
            raise PlanConflict()
        return state
    return outcome.value

"""Review follow-ups belong to one saved plan. Only explicit acknowledgements write."""
from __future__ import annotations

from decimal import Decimal
from datetime import date, timedelta
import json
import time

from apparel_metrics import _shanghai_today
from apparel_review_plan import PlanConflict, _digest, _scope, read
from field_equivalence_actions import signed_review
from grouped_import import validate_token
from deterministic_json import compact_sorted_json
from sqlite_helpers import table_exists

TABLE = "经营复盘跟进"
METRICS = {
    "orderLines": ("提交子订单", "核对商品和直播场次"),
    "netSalesAmount": ("净销售额", "核对销售和退货变化"),
    "netSalesQty": ("净销量", "核对出库和退货数量"),
    "refundAmount": ("退款额", "排查退款商品和跨期退货"),
    "shop": ("店铺净销量", "核对店铺销售量和退货量"),
}


# Codes, not free text or foreign identifiers, travel between stores.
METHODS = {
    "orderLines": {"listing": "调整商品上架时段", "schedule": "调整直播排期"},
    "netSalesAmount": {"mix": "调整主推商品组合", "schedule": "调整直播排期"},
    "netSalesQty": {"stock": "补齐断码库存", "listing": "调整商品上架时段"},
    "refundAmount": {"sizing": "补充商品尺码说明", "quality": "加强发货前质检"},
    "shop": {"stock": "补齐断码库存", "mix": "调整主推商品组合"},
}


def _evidence(report, kind):
    key = "netSalesQty" if kind == "shop" else kind
    return next((c for c in report.get("decision", {}).get("cards", []) if c["key"] == key), {})


def _load(db, revision):
    if not table_exists(db, TABLE):
        return [], []
    params = (*_scope(db), revision)
    where = f'FROM "{TABLE}" WHERE owner_key=? AND workspace_key=? AND revision=?'
    active = [json.loads(row[0]) for row in db.execute(
        f"SELECT body {where} AND closed IS NULL ORDER BY created DESC, item_key", params)]
    history = [json.loads(row[0]) for row in db.execute(
        f"SELECT closed {where} AND closed IS NOT NULL ORDER BY finished DESC, item_key LIMIT 6", params)]
    return active, history


def _value(metrics, kind, shop):
    if kind == "shop":
        return metrics["channelSellThrough"].get(shop, {}).get("netSalesQty")
    return metrics.get(kind)


def _label(kind, shop):
    return METRICS[kind][0] + (" · " + shop if shop else "")


def _unit(report, kind):
    if kind == "orderLines":
        return "单"
    units = report["definition"]["units"]
    return units.get("unit" if kind in ("netSalesQty", "shop") else "currency") or "原表单位"


def compare(item, report):
    # A different day inside a rolling week is not a full post-action period.
    kind, shop = item["kind"], item["shop"]
    window = report["analysisWindow"]
    current = _value(report["metrics"], kind, shop)
    reason = ""
    if item["days"] != report["review"]["days"] or item["unit"] != _unit(report, kind):
        reason = "期间或单位已变化"
    elif item.get("lagDays") or item.get("clean") is False:
        reason = "登记时数据滞后或缺失，仅作记录"
    elif window["start"] <= item["recorded"]:
        reason = "等待登记后的完整统计期"
    elif current is None or not report["review"]["hasActivity"]:
        reason = "本期没有可比交易"
    elif _evidence(report, kind).get("clean") is False:
        reason = "本期覆盖不足或含异常记录"
    elif report["review"]["lagDays"] != 0:
        reason = "等待最新数据"
    if reason:
        return dict(outcome=reason, comparable=False, current=None, change=None)
    diff = Decimal(str(current)) - Decimal(item["base"])
    favorable = diff < 0 if kind == "refundAmount" else diff > 0
    return dict(outcome="持平" if not diff else "改善" if favorable else "恶化",
                comparable=True, current=str(current), change=str(diff))


def candidates(report):
    review = report["review"]
    tracking = report.get("tracking", {})
    current, prior = report["metrics"], report["previous"]["metrics"]
    if not review["hasActivity"]:
        return []
    selected = {}
    if review["previousHasActivity"]:
        for key in ("netSalesAmount", "orderLines", "refundAmount", "netSalesQty"):
            if _evidence(report, key).get("comparable") is False:
                continue
            for_this, old = current.get(key), prior.get(key)
            if for_this is not None and old is not None and (for_this > old if key == "refundAmount" else for_this < old):
                selected[key, ""] = "退款额上升" if key == "refundAmount" else METRICS[key][0] + "下降"
    if (tracking.get("salesAlert") or {}).get("triggered"):
        selected["netSalesAmount", ""] = "净销售额达到降幅预警"
    for row in tracking.get("targets", []):
        if row["met"] is False:
            selected[row["metric"], ""] = METRICS[row["metric"]][0] + "未达目标"
    for row in (tracking.get("shopAlerts") or {}).get("items", [])[:5]:
        selected["shop", row["id"]] = "店铺降幅预警"
    if not selected:
        for key in ("netSalesAmount", "orderLines", "refundAmount"):
            if current.get(key) is not None and _evidence(report, key).get("clean", True):
                selected[key, ""] = "观察" + METRICS[key][0] + "走势"
                break
    return [(kind, shop, why) for (kind, shop), why in selected.items()
            if _evidence(report, kind).get("clean", True)]


def _ticket(item, scope, actor, action, revision, now):
    data = dict(action=action, revision=revision, item=item)
    stamp = _digest(["followup-v1", scope, data])
    expiry = now + 600
    return dict(**data, token=f"{expiry}.{signed_review(stamp, actor, expiry)}")


def describe(db, report, actor, revision=None):
    scope = _scope(db)
    # Caller validated the saved plan, bindings, mode and rules in this read snapshot.
    active, history = _load(db, revision) if revision else ([], [])
    editable = bool(revision and actor[0] and actor[1] in ("owner", "editor"))
    now = int(time.time())
    occupied = {(x["kind"], x["shop"]) for x in active}
    period = report["analysisWindow"]
    day = report["review"]["today"]
    if revision and table_exists(db, TABLE):
        for row in db.execute(f'''SELECT closed FROM "{TABLE}" WHERE owner_key=? AND workspace_key=?
                                  AND revision=? AND closed IS NOT NULL AND recorded_day=?''',
                              (*scope, revision, day)):
            closed = json.loads(row[0])
            if closed["recorded"] == day and closed["end"] == period["end"]:
                occupied.add((closed["kind"], closed["shop"]))
    suggestions = []
    for kind, shop, why in candidates(report):
        value = _value(report["metrics"], kind, shop)
        if value is None or (kind, shop) in occupied:
            continue
        evidence = _evidence(report, kind)
        method_scope = report.get("decision", {}).get("source", "apparel")
        due = date.fromisoformat(day) + timedelta(days=report["review"]["days"]+1)
        item = dict(kind=kind, shop=shop, reason=why, recorded=day, base=str(value),
                    source=method_scope, clean=evidence.get("clean", True), due=str(due),
                    unit=_unit(report, kind), days=report["review"]["days"], lagDays=report["review"]["lagDays"],
                    start=period["start"], end=period["end"], label=_label(kind, shop),
                    task=METRICS[kind][1])
        available = editable and len(active) < 20
        options = []
        if available and not item["lagDays"]:
            for code, label in METHODS[kind].items():
                chosen = dict(item, method=code, task=label)
                options.append(dict(code=code, task=label, ticket=_ticket(chosen, scope, actor, "start", revision, now)))
        suggestions.append(dict(**item, options=options,
                                ticket=_ticket(item, scope, actor, "start", revision, now) if available else None))
    opened = []
    for item in active:
        impact = {**item, **compare(item, report), "endDate": period["end"], "checked": day}
        opened.append(dict(**impact, ticket=_ticket(impact, scope, actor, "close", revision, now)
                           if editable else None))
    return dict(saved=bool(revision), suggestions=suggestions, active=opened, history=history)


def validate(payload, scope):
    if (not isinstance(payload, dict) or set(payload) != {"userWorkspaceKey", "workspaceKey", "confirm", "requestKey", "ticket"}
            or (payload["userWorkspaceKey"], payload["workspaceKey"]) != scope or payload["confirm"] is not True
            or not isinstance(payload["requestKey"], str) or not 1 <= len(payload["requestKey"].strip()) <= 120):
        raise ValueError("请确认当前工作区和跟进对象")
    ticket = payload["ticket"]
    if (not isinstance(ticket, dict) or set(ticket) != {"action", "revision", "token", "item"}
            or ticket["action"] not in ("start", "close") or not isinstance(ticket["item"], dict)
            or not isinstance(ticket["revision"], str) or not isinstance(ticket["token"], str)
            or len(ticket["token"]) > 160):
        raise ValueError("请使用本次复盘返回的跟进操作")
    return ticket


def ensure_table(db):
    db.execute(f'''CREATE TABLE IF NOT EXISTS "{TABLE}" (
        owner_key TEXT NOT NULL, workspace_key TEXT NOT NULL, revision TEXT NOT NULL, item_key TEXT NOT NULL,
        body TEXT NOT NULL, recorded_day TEXT NOT NULL, created TIMESTAMP NOT NULL, closed TEXT, finished TIMESTAMP,
        PRIMARY KEY (owner_key, workspace_key, revision, item_key))''')


def save(db, ticket, actor):
    if not actor[0] or actor[1] not in ("owner", "editor"):
        raise ValueError("当前成员不能登记跟进")
    scope = _scope(db)
    data = {k: v for k, v in ticket.items() if k != "token"}
    stamp = _digest(["followup-v1", scope, data])
    validate_token(ticket["token"], lambda expiry: signed_review(stamp, actor, expiry))
    state = read(db)
    item, revision = data["item"], data["revision"]
    if (state["revision"] != revision or not state["plan"] or state.get("invalidReason")
            or item.get("checked", item["recorded"]) != _shanghai_today(db).isoformat()):
        raise PlanConflict()
    ensure_table(db)
    active, _ = _load(db, revision)
    if data["action"] == "start":
        # One baseline per metric/shop and review date. A second request key
        # cannot re-open a closed item with a still-valid old ticket.
        event_key = _digest([scope, revision, item["recorded"], item["kind"], item["shop"], item["end"]])
        if db.execute(f'SELECT 1 FROM "{TABLE}" WHERE owner_key=? AND workspace_key=? AND revision=? AND item_key=?',
                      (*scope, revision, event_key)).fetchone():
            raise ValueError("该统计期今天已登记，请等待下一期")
        if len(active) >= 20 or any((r["kind"], r["shop"]) == (item["kind"], item["shop"]) for r in active):
            raise ValueError("该指标已在跟进或已达 20 项，请重新计算")
        db.execute(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,NULL,NULL)',
                   (*scope, revision, event_key, compact_sorted_json(dict(**item, key=event_key)), item["recorded"]))
    else:
        if not any(x["key"] == item["key"] for x in active):
            raise ValueError("跟进记录已变化，请重新计算")
        db.execute(f'''UPDATE "{TABLE}" SET closed=?,finished=CURRENT_TIMESTAMP
            WHERE owner_key=? AND workspace_key=? AND revision=? AND item_key=? AND closed IS NULL''',
                   (compact_sorted_json(item), *scope, revision, item["key"]))
    return {"action": data["action"]}

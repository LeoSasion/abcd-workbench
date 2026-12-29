"""Review follow-ups belong to one saved plan. Only explicit acknowledgements write."""
from __future__ import annotations

from decimal import Decimal
from datetime import date, timedelta
import json
import time

import decision_review
import review_baselines
import review_evidence
import review_observations
from apparel_metrics import _shanghai_today
from apparel_review_plan import PlanConflict, _digest, _scope, read
from field_equivalence_actions import signed_review
from grouped_import import validate_token
from deterministic_json import compact_sorted_json
from review_experience import comparable_actions, summarize
from review_history import ITEMS as TABLE, METHODS, closed_record
from sqlite_helpers import table_exists

OBJECTS = {"product": "商品", "shop": "店铺", "host": "主播"}
MAX_ACTIVE = 20
METRICS = {
    "orderLines": ("提交子订单", "核对商品和直播场次"),
    "netSalesAmount": ("净销售额", "核对销售和退货变化"),
    "netSalesQty": ("净销量", "核对出库和退货数量"),
    "refundAmount": ("退款额", "排查退款商品和跨期退货"),
    "shop": ("店铺净销量", "核对店铺销售量和退货量"),
}


def _evidence(report, kind):
    key = "netSalesQty" if kind == "shop" else kind
    return next((c for c in report.get("decision", {}).get("cards", []) if c["key"] == key), {})


def _pause(card, item):
    if item.get("objectType") == "host" and card.get("hostPause"):
        return card["hostPause"]
    if card.get("objectsComparable") and (item["kind"] == "shop" or item.get("objectType")):
        return ""
    return card.get("pauseReason", "")


def _active(db, revision):
    return [json.loads(row[0]) for row in db.execute(f'''SELECT body FROM "{TABLE}"
        WHERE owner_key=? AND workspace_key=? AND revision=? AND closed IS NULL ORDER BY created DESC, item_key''',
        (*_scope(db), revision))]


def _identity(item):
    # Shop-alert records predate object tracking. Preserve their original idempotency key.
    if item["kind"] == "netSalesQty" and item.get("objectType") == "shop":
        return "shop", item["shop"]
    return item["kind"], item.get("objectKey") or item["shop"]


def tracked_keys(db, revision):
    """Fetch only open identities from this saved plan, before the ranking cut-off."""
    if not revision or not table_exists(db, TABLE):
        return ()
    keys = {row.get("objectKey") or (decision_review.shop_object_key(row["shop"]) if row["kind"] == "shop" else "")
            for row in _active(db, revision)}
    return tuple(sorted(filter(None, keys))[:MAX_ACTIVE])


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


def _complete_period(start, end, today, days):
    try:
        last = date.fromisoformat(today) - timedelta(days=1)
        return days in (1, 7) and end == str(last) and start == str(last - timedelta(days=days - 1))
    except (TypeError, ValueError, OverflowError):
        return False


def _same_object(item, evidence):
    dimension, key = item.get("objectType"), item.get("objectKey")
    if item["kind"] == "shop":
        dimension, key = "shop", decision_review.shop_object_key(item["shop"])
    if dimension not in OBJECTS or not key:
        return None
    # This lookup must never fall back to a display label, a different store or the card total.
    for row in evidence.get("trackedItems", []) + evidence.get("items", []):
        if row.get("objectKey") == key and row.get("objectType") == dimension:
            return row
    return None


def _comparable(row, days):
    return (row.get("clean") and row.get("comparable") and row.get("shopCoverageDigest")
            and row.get("current") is not None and row.get("prior") is not None
            and row.get("currentDays") == days and row.get("priorDays") == days)


def compare(item, report):
    # A different day inside a rolling week is not a full post-action period.
    item = review_observations.baseline(item)
    kind, shop = item["kind"], item["shop"]
    window = report["analysisWindow"]
    evidence = _evidence(report, kind)
    specific = kind == "shop" or "objectType" in item or "objectKey" in item
    target = _same_object(item, evidence) if specific else None
    current = (target or {}).get("current") if specific else _value(report["metrics"], kind, shop)
    name = {}
    if target and target.get("name") and target["name"] != (item.get("objectName") or shop):
        name["currentObjectName"] = target["name"]
    reason = ""
    if item["days"] != report["review"]["days"] or item["unit"] != _unit(report, kind):
        reason = "期间或单位已变化"
    elif item.get("lagDays") or item.get("clean") is False:
        reason = "登记时数据滞后或缺失，仅作记录"
    elif window["start"] <= item["recorded"]:
        reason = "等待登记后的完整统计期"
    elif pause := _pause(evidence, item):
        reason = pause
    elif evidence.get("pendingRefunds") or evidence.get("priorPendingRefunds"):
        reason = "售后尚未结束或状态不明，请核对处理进度"
    elif evidence.get("currentOnlyShops") or evidence.get("priorOnlyShops"):
        reason = "两期店铺范围不同，请核对来源覆盖"
    elif specific and (not target or current is None):
        reason = "本期缺少同一对象的记录，请核对稳定标识和来源覆盖"
    elif current is None or not report["review"]["hasActivity"]:
        reason = "本期没有可比交易"
    elif not (evidence.get("clean") or specific and evidence.get("objectsComparable")) or not evidence.get("shopCoverageDigest"):
        reason = "本期覆盖不足或含异常记录"
    elif not (evidence.get("comparable") or specific and evidence.get("objectsComparable")):
        reason = "前期记录不足或含异常，请核对来源覆盖"
    elif not item.get("shopCoverageDigest"):
        reason = "登记时缺少店铺覆盖依据"
    elif item["shopCoverageDigest"] != evidence["shopCoverageDigest"]:
        reason = "本期与登记时的店铺范围不同，请核对来源覆盖"
    elif report["review"]["lagDays"] != 0:
        reason = "等待最新数据"
    elif specific:
        if (not _complete_period(item.get("start"), item.get("end"), item["recorded"], item["days"])
                or not _complete_period(window["start"], window.get("end"), report["review"].get("today"), item["days"])):
            reason = "登记期或复查期不完整，请核对日期"
        elif (not item.get("clean") or item.get("lagDays") != 0 or item["unit"] == "原表单位"
              or item.get("source") != report["decision"].get("source")):
            reason = "登记时缺少可比依据或数据来源已变化"
        elif not _comparable(target, item["days"]):
            reason = target.get("reason") or "该对象记录不足或含异常，请核对来源覆盖"
        elif not item.get("objectCoverageDigest"):
            # Legacy alerts identify one shop and a non-empty daily baseline. They
            # cannot establish whether every day contributed to a weekly total.
            if kind != "shop" or item["days"] != 1:
                reason = "登记时缺少该对象的完整覆盖依据"
        elif item["objectCoverageDigest"] != target.get("shopCoverageDigest"):
            reason = "该对象与登记时的店铺范围不同，请核对来源覆盖"
    if reason:
        return dict(outcome=reason, comparable=False, current=None, change=None, **name)
    diff = Decimal(str(current)) - Decimal(item["base"])
    favorable = diff < 0 if kind == "refundAmount" else diff > 0
    return dict(outcome="持平" if not diff else "改善" if favorable else "恶化",
                comparable=True, current=str(current), change=str(diff), **name)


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
            if current.get(key) is not None and _evidence(report, key).get("clean"):
                selected[key, ""] = "观察" + METRICS[key][0] + "走势"
                break
    return [(kind, shop, why) for (kind, shop), why in selected.items()
            if _evidence(report, kind).get("clean") or kind == "shop" and _evidence(report, kind).get("objectsComparable")]


def _baselines(report):
    review, window = report["review"], report["analysisWindow"]
    comparisons = {row["id"]: row for row in report.get("shopComparisons", ())}
    for kind, shop, why in candidates(report):
        fields = {}
        if kind == "shop":
            # The fifth alert need not be among the four ranked card rows.
            row = comparisons.get(shop)
            if not row or not row["comparable"] or not row.get("objectCoverageDigest"):
                continue
            fields["objectCoverageDigest"] = row["objectCoverageDigest"]
        yield kind, shop, why, _value(report["metrics"], kind, shop), fields, _label(kind, shop)

    if (not review["hasActivity"] or review["lagDays"] != 0
            or not _complete_period(window["start"], window["end"], review["today"], review["days"])):
        return
    for card in report.get("decision", {}).get("cards", []):
        kind = card["key"]
        if (kind not in METRICS or not (card.get("clean") and card.get("comparable") or card.get("objectsComparable"))
                or not card.get("shopCoverageDigest") or _unit(report, kind) == "原表单位"):
            continue
        for row in card.get("items", []):
            dimension, key = row.get("objectType"), row.get("objectKey")
            if dimension not in OBJECTS or not key or not row.get("name") or not _comparable(row, review["days"]):
                continue
            name, value, prior = row["name"], row["current"], row["prior"]
            direction = "上升" if value > prior else "下降" if value < prior else "持平"
            metric = METRICS[kind][0]
            fields = dict(objectType=dimension, objectKey=key, objectName=name,
                          objectCoverageDigest=row["shopCoverageDigest"])
            label = f"{OBJECTS[dimension]} · {name} · {metric}"
            yield kind, name if dimension == "shop" else "", metric + direction, value, fields, label


def _execution_basis(item, report):
    """Only a fresh, complete observation for this exact task can become an execution baseline."""
    review, period = report["review"], report["analysisWindow"]
    day, days = review["today"], review["days"]
    kind = item["kind"]
    evidence = _evidence(report, kind)
    specific = kind == "shop" or item.get("objectType") or item.get("objectKey")
    if (item.get("method") or item.get("execution") or item.get("observations") or kind not in METHODS
            or item["recorded"] > day or item.get("days") != days or item.get("source") != report["decision"]["source"]
            or item["unit"] != _unit(report, kind) or review["lagDays"] or _pause(evidence, item)
            or not (evidence.get("clean") and evidence.get("comparable") or specific and evidence.get("objectsComparable"))
            or not evidence.get("shopCoverageDigest")
            or item.get("shopCoverageDigest") != evidence["shopCoverageDigest"]
            or not _complete_period(period["start"], period["end"], day, days)):
        return None
    value = _value(report["metrics"], kind, item.get("shop"))
    fields = {}
    if specific:
        target = _same_object(item, evidence)
        if (not target or not _comparable(target, days) or item["unit"] == "原表单位"
                or item.get("objectCoverageDigest") != target["shopCoverageDigest"]):
            return None
        value = target["current"]
        fields.update(objectCoverageDigest=target["shopCoverageDigest"], objectName=target["name"])
    if value is None:
        return None
    due = str(date.fromisoformat(day) + timedelta(days=days + 1))
    return dict(recorded=day, start=period["start"], end=period["end"], due=due,
                reviewDate=max(due, item.get("reviewDate") or due), base=str(value), unit=item["unit"],
                clean=True, lagDays=0, shopCoverageDigest=evidence["shopCoverageDigest"], **fields)


def describe(db, report, actor, revision=None):
    scope = _scope(db)
    expiry = int(time.time()) + 600

    def issue(item, action):
        # Reuse the report snapshot across every suggestion and action.
        signed_item = dict(item, sourceVersion=report["decision"]["evidence"]["version"])
        data = dict(action=action, revision=revision, item=signed_item)
        stamp = _digest(["followup-v2", scope, data])
        return dict(**data, token=f"{expiry}.{signed_review(stamp, actor, expiry)}")

    # Caller validated the saved plan, bindings, mode and rules in this read snapshot.
    stored = bool(revision and table_exists(db, TABLE))
    active = _active(db, revision) if stored else []
    history = []
    editable = bool(revision and actor[0] and actor[1] in ("owner", "editor"))
    occupied = {_identity(x) for x in active}
    period = report["analysisWindow"]
    day = report["review"]["today"]
    if stored:
        history = [closed_record(row[0]) for row in db.execute(f'''SELECT closed FROM "{TABLE}"
            WHERE owner_key=? AND workspace_key=? AND revision=? AND closed IS NOT NULL
            ORDER BY finished DESC, item_key LIMIT 6''', (*scope, revision))]
        for row in db.execute(f'''SELECT closed FROM "{TABLE}" WHERE owner_key=? AND workspace_key=?
                                  AND revision=? AND closed IS NOT NULL AND
                                  (recorded_day=? OR json_extract_string(closed,'$.execution.recorded')=?)''',
                              (*scope, revision, day, day)):
            closed = review_observations.baseline(json.loads(row[0]))
            if closed["recorded"] == day and closed["end"] == period["end"]:
                occupied.add(_identity(closed))
    suggestions = []
    for kind, shop, why, value, fields, label in _baselines(report):
        evidence = _evidence(report, kind)
        method_scope = report.get("decision", {}).get("source", "apparel")
        due = date.fromisoformat(day) + timedelta(days=report["review"]["days"]+1)
        item = dict(kind=kind, shop=shop, reason=why, recorded=day, base=str(value),
                    source=method_scope, clean=evidence["clean"] or bool(evidence.get("objectsComparable") and fields),
                    shopCoverageDigest=evidence["shopCoverageDigest"],
                    due=str(due),
                    unit=_unit(report, kind), days=report["review"]["days"], lagDays=report["review"]["lagDays"],
                    start=period["start"], end=period["end"], label=label,
                    task=METRICS[kind][1], **fields)
        identity = _identity(item)
        if value is None or identity in occupied:
            continue
        occupied.add(identity)
        available = editable and len(active) < MAX_ACTIVE
        options = []
        if available and not item["lagDays"]:
            for code, label in METHODS[kind].items():
                chosen = dict(item, method=code, task=label)
                options.append(dict(code=code, task=label, ticket=issue(chosen, "start")))
        suggestions.append(dict(**item, options=options,
                                ticket=issue(item, "start") if available else None))
    opened = []
    closed_actions = comparable_actions(db, TABLE, scope, revision) if history else {}
    baselines, recheck = review_baselines.verify_periods(db, report, active, closed_actions)
    for item in active:
        measured = dict(compare(item, report), startDate=period["start"], endDate=period["end"], checked=day)
        result = dict(review_observations.scheduled_result(item, measured))
        evidence = _evidence(report, item["kind"])
        hold = evidence.get("updatePause") or (item.get("objectType") == "host" and evidence.get("hostPause"))
        recorded = item.get("observations") and item["observations"][-1]["checked"] == day
        extra = {}
        if hold:
            extra["updatePause"] = hold
        else:
            basis = review_observations.baseline(item)
            value = baselines.get(item["key"]) if (not evidence.get("invalidDates")
                    and basis["unit"] == _unit(report, basis["kind"])) else None
            checks = review_baselines.check(item, value, measured, result)
            if recorded and result != measured:
                extra["remeasured"] = measured
            # A pending task has no action baseline. Only the execution
            # preview may establish one, using today's complete period.
            if item.get("method"):
                result.update(checks)
            else:
                extra.update(checks)
        impact = review_observations.signable(item, result)
        observable = (editable and not hold and report["review"]["lagDays"] == 0
                      and review_observations.can_observe(item, result))
        if observable:
            impact["afterReview"] = review_observations.following_review(item, result)
        options = []
        if editable and (basis := _execution_basis(item, report)):
            for code, label in METHODS[item["kind"]].items():
                execution = dict(**basis, method=code, task=label)
                options.append(dict(code=code, task=label, ticket=issue({**impact, "execution": execution}, "execute")))
        opened.append({**item, **impact, **extra, "options": options,
                       "ticket": issue(impact, "close") if editable and not hold else None,
                       "observeTicket": issue(impact, "observe") if observable else None})
    return dict(saved=bool(revision), suggestions=suggestions, active=opened, history=history,
                recheck={x["key"]: recheck[x["key"]] for x in history if x.get("key") in recheck},
                experience=summarize(db, TABLE, scope, revision, METHODS, checks=recheck,
                                     token=report["decision"].get("evidence", {}).get("token")) if history else [])


class EntryError(ValueError):
    """An editable field needs correction. The signed offer can still be used."""


def validate(payload, scope):
    if (not isinstance(payload, dict)
            or set(payload) - {"entry"} != {"userWorkspaceKey", "workspaceKey", "confirm", "requestKey", "ticket"}
            or (payload["userWorkspaceKey"], payload["workspaceKey"]) != scope or payload["confirm"] is not True
            or not isinstance(payload["requestKey"], str) or not 1 <= len(payload["requestKey"].strip()) <= 120):
        raise ValueError("请确认当前工作区和跟进对象")
    ticket = payload["ticket"]
    if (not isinstance(ticket, dict) or set(ticket) != {"action", "revision", "token", "item"}
            or ticket["action"] not in ("start", "observe", "close", "execute") or not isinstance(ticket["item"], dict)
            or not isinstance(ticket["revision"], str) or not isinstance(ticket["token"], str)
            or len(ticket["token"]) > 160):
        raise ValueError("请使用本次复盘返回的跟进操作")
    if "entry" in payload:
        if ticket["action"] != "start":
            raise ValueError("仅登记时可以填写行动与目标")
        # Include all user input in the audit intent digest, never the audit text.
        try:
            entry = review_observations.validate_entry(payload["entry"], ticket["item"].get("due"))
        except ValueError as error:
            raise EntryError(str(error)) from error
        return {**ticket, "entry": entry}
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
    data = {k: v for k, v in ticket.items() if k not in ("token", "entry")}
    stamp = _digest(["followup-v2", scope, data])
    validate_token(ticket["token"], lambda expiry: signed_review(stamp, actor, expiry))
    state = read(db)
    item, revision = dict(data["item"]), data["revision"]
    if (state["revision"] != revision or not state["plan"] or state.get("invalidReason")
            or item.get("checked", item["recorded"]) != _shanghai_today(db).isoformat()
            or item.pop("sourceVersion", None) != review_evidence.source_version(
                db, state["plan"]["bindings"], lambda: None)):
        raise PlanConflict()
    ensure_table(db)
    if data["action"] == "start":
        active = _active(db, revision)
        # One baseline per metric/object and review date. A second request key
        # cannot re-open a closed item with a still-valid old ticket.
        event_key = _digest([scope, revision, item["recorded"], *_identity(item), item["end"]])
        if db.execute(f'SELECT 1 FROM "{TABLE}" WHERE owner_key=? AND workspace_key=? AND revision=? AND item_key=?',
                      (*scope, revision, event_key)).fetchone():
            raise ValueError("该统计期今天已登记，请等待下一期")
        if len(active) >= MAX_ACTIVE or any(_identity(r) == _identity(item) for r in active):
            raise ValueError("该对象的指标已在跟进或已达 20 项，请重新计算")
        record = {**item, "key": event_key, **ticket.get("entry", {})}
        db.execute(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,NULL,NULL)',
                   (*scope, revision, event_key, compact_sorted_json(record), item["recorded"]))
    else:
        identity = (*scope, revision, item["key"])
        target = "owner_key=? AND workspace_key=? AND revision=? AND item_key=? AND closed IS NULL"
        row = db.execute(f'SELECT body FROM "{TABLE}" WHERE {target}', identity).fetchone()
        if not row:
            raise ValueError("跟进记录已变化，请重新计算")
        original = json.loads(row[0])
        if data["action"] == "execute":
            event = item["execution"]
            if (original.get("method") or original.get("execution") or original.get("observations")
                    or _digest(original) != item.get("recordDigest") or event["recorded"] != item["checked"]
                    or METHODS.get(original["kind"], {}).get(event["method"]) != event["task"]):
                raise ValueError("待办已变化，请重新计算")
            updated = {**original, "pendingTask": original["task"], "execution": event,
                       "method": event["method"], "task": event["task"]}
        else:
            updated = review_observations.update(original, item, observe=data["action"] == "observe")
        change = "closed=?,finished=CURRENT_TIMESTAMP" if data["action"] == "close" else "body=?"
        changed = db.execute(f'UPDATE "{TABLE}" SET {change} WHERE {target} AND body=?',
                             (compact_sorted_json(updated), *identity, row[0]))
        if changed.rowcount != 1:
            raise ValueError("跟进记录已变化，请重新计算")
    return {"action": data["action"]}

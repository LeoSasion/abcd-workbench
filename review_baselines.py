"""Recheck saved action baselines in the report's current read snapshot."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import apparel_metrics as apparel
import decision_review
import review_evidence
import review_observations


# All requests belong to one report, hence to one period length.
def _request(basis, report):
    try:
        first, last = (date.fromisoformat(basis[k]) for k in ("start", "end"))
        days = basis["days"]
        if (days not in (1, 7) or days != report["review"]["days"]
                or last - first != timedelta(days=days - 1) or not basis.get("clean")
                or basis.get("source") != report["decision"]["source"]):
            return
    except (KeyError, TypeError, ValueError):
        return
    dimension, key = basis.get("objectType") or "all", basis.get("objectKey")
    metric = basis["kind"]
    if metric == "shop":
        if not basis.get("shop"):
            return
        metric, dimension, key = "netSalesQty", "shop", decision_review.shop_object_key(basis["shop"])
    if dimension not in ("all", "shop", "product", "host") or bool(key) != (dimension != "all"):
        return
    return metric, first, dimension, key or ""


def _measure(db, report, requests):
    """Join events to distinct periods, never to the full set of actions.

    Each row contributes at most once per requested dimension in a period.
    Compute shop coverage before narrowing to the requested objects, including
    objects below the ranking cutoff. No business rows leave the database.
    """
    if not requests:
        return {}
    days = report["review"]["days"]
    source, params, _ = review_evidence._events(db, report["bindings"], next(iter(requests))[0])
    dimensions = {r[2] for r in requests}
    keys = dict(zip(("all", "shop", "product", "host"), ("''", *review_evidence.OBJECT_KEYS)))
    expressions = [(f"'{d}'", sql) for d, sql in keys.items() if d in dimensions]
    labels, values = (",".join(items) for items in zip(*expressions))
    rows = db.execute(f"""
        WITH {source},
        wanted AS (
            SELECT UNNEST(?::VARCHAR[]) metric, UNNEST(?::DATE[]) first_day,
                   UNNEST(?::VARCHAR[]) dimension, UNNEST(?::VARCHAR[]) object_key),
        calendar AS (
            SELECT metric,first_day,first_day + UNNEST(range(?))::INT event_day
            FROM (SELECT DISTINCT metric,first_day FROM wanted)),
        scoped AS (
            SELECT metric,first_day,shop,event_day,product,host_key,amount,pending
            FROM events JOIN calendar USING(metric,event_day)),
        stores AS (
            SELECT metric,first_day,shop, COUNT(DISTINCT event_day) coverage,
                BOOL_OR(amount IS NULL OR shop IS NULL OR pending) invalid,
                BOOL_OR(product IS NULL AND amount<>0) missing_product,
                BOOL_OR(host_key IS NULL AND amount<>0) missing_host
            FROM scoped GROUP BY ALL),
        periods AS (
            SELECT metric,first_day,sha256(string_agg(sha256(shop),'' ORDER BY shop)) shops,
                   BOOL_OR(invalid) invalid, BOOL_OR(missing_product) missing_product
            FROM stores GROUP BY ALL),
        members AS (
            SELECT metric,first_day,shop,event_day,amount,
                   UNNEST([{labels}]) dimension, UNNEST([{values}]) object_key FROM scoped),
        targets AS (
            SELECT metric,first_day,dimension,object_key,shop,
                   LIST(DISTINCT event_day) dates, SUM(amount) object_value
            FROM members JOIN wanted USING(metric,first_day,dimension,object_key) GROUP BY ALL),
        measured AS (
            SELECT metric,first_day,dimension,object_key, SUM(object_value) checked_value,
                   sha256(string_agg(sha256(shop),'' ORDER BY sha256(shop))) target_shops,
                   MIN(coverage) covered_days, len(list_distinct(flatten(list(dates)))) active_days,
                   BOOL_OR(missing_host) missing_host
            FROM targets JOIN stores USING(metric,first_day,shop) GROUP BY ALL)
        SELECT * FROM measured JOIN periods USING(metric,first_day)
    """, [*params, *map(list, zip(*requests)), days]).fetchall()
    return {(row["metric"], row["first_day"], row["dimension"], row["object_key"]): row for row in rows}


def _value(row, basis):
    kind = basis.get("objectType")
    if (not row or row["invalid"] or row["checked_value"] is None or row["covered_days"] != basis["days"]
            or row["active_days"] != basis["days"] or row["shops"] != basis.get("shopCoverageDigest")
            or kind == "host" and row["missing_host"] or kind == "product" and row["missing_product"]
            or (kind or basis["kind"] == "shop") and row["target_shops"] != basis.get("objectCoverageDigest")):
        return
    return row["checked_value"]


def _closed_periods(basis, report, cards):
    original = _request(basis, report)
    if not original:
        return "结案时段或来源待核对"
    metric, start, dimension, key = original
    card = cards.get(metric)
    if not card or not card["unit"] or card["unit"] != basis["unit"] or basis.get("lagDays") != 0:
        return "指标、单位或时效待核对"
    if card.get("updatePause") or dimension == "host" and card.get("hostPause"):
        return "相关来源更新未齐"
    if card.get("invalidDates"):
        return "来源日期异常"
    try:
        first, last, recorded, checked = (date.fromisoformat(basis[k])
                                          for k in ("startDate", "endDate", "recorded", "checked"))
        period = timedelta(days=basis["days"])
        if (recorded - start == period and first > recorded and checked - first == period
                and checked - last == timedelta(days=1) and str(checked) <= report["review"]["today"]):
            return original, (metric, first, dimension, key)
    except (KeyError, TypeError, ValueError):
        pass
    return "结案时段待核对"


def recalculate(db, report, items):
    """Read only the original baselines, without any completed-action history."""
    return verify_periods(db, report, items, {})[0]


def verify_periods(db, report, items, closed):
    """Verify active baselines and previously comparable closures in one read snapshot."""
    opened = {item["key"]: review_observations.baseline(item) for item in items}
    tasks = {key: req for key, basis in opened.items() if (req := _request(basis, report))}
    requests = set(tasks.values())
    cards = {card["key"]: card for card in report["decision"]["cards"]}
    checks, pending = {}, {}
    for key, item in closed.items():
        basis = review_observations.baseline(item)
        periods = _closed_periods(basis, report, cards)
        if isinstance(periods, str):
            checks[key] = periods
        else:
            pending[key] = (basis, periods)
            requests.update(periods)
    rows = _measure(db, report, requests)
    values = {}
    for key, req in tasks.items():
        if (value := _value(rows.get(req), opened[key])) is not None:
            values[key] = str(apparel._number(value))
    for key, (basis, periods) in pending.items():
        checks[key] = ""
        saved = (basis.get("changedBase") or basis["base"], basis["current"])
        for name, req, expected in zip(("基准期", "复核期"), periods, saved):
            value = _value(rows.get(req), basis)
            if value is None:
                checks[key] = name + "对象、覆盖或数据质量待核对"
                break
            try:
                same = Decimal(str(value)) == Decimal(expected)
            except (TypeError, InvalidOperation):
                same = False
            if not same:
                checks[key] = name + "数值已变化"
                break
    return values, checks


def check(item, value, measured, result):
    """Keep original figures immutable. A confirmed observation may still require review."""
    basis = review_observations.baseline(item)
    details = {}
    if value is not None and Decimal(value) != Decimal(str(basis["base"])):
        details["changedBase"] = value
    if not item.get("method"):
        return details
    issue = ""
    if value is None:
        issue = "原基准期、对象或店铺覆盖待核对"
    elif measured["comparable"] and "changedBase" in details:
        diff = Decimal(measured["current"]) - Decimal(value)
        favorable = diff < 0 if basis["kind"] == "refundAmount" else diff > 0
        direction = "持平" if not diff else "改善" if favorable else "恶化"
        details["revisedComparison"] = f"按修订基准 {value} → {measured['current']}，{direction}"
        if direction != measured["outcome"]:
            issue = "修订前后判断不同，待核对"
    if issue:
        for record in (measured, result):
            if record["comparable"]:
                record.update(comparable=False, current=None, change=None, outcome=issue)
    elif result["comparable"] and any(result.get(k) != measured.get(k) for k in ("comparable", "current", "outcome")):
        issue = "复核期数据已变化，已记录判断待核对"
    if issue:
        details["basisIssue"] = issue
    details["basisVerified"] = not issue
    return details

"""Read-only, bounded evidence for a specific operating review and member."""
from datetime import date, timedelta
import re
import time

import apparel_metrics as apparel
import decision_review as decision
import review_experience
import review_history
import trade_history_store as history
import trade_reconciliation as trade
from apparel_review_plan import _digest, _scope, validate_review_revision
from field_equivalence_actions import signed_review
from grouped_import import validate_token
from sqlite_helpers import quote_identifier as q, table_columns
from workspace_schema import NAV_TABLE, TALENT_MAP_TABLE


PAGE_SIZE = 20
DIMENSIONS = ("店铺", "商品", "主播")
OBJECT_KEYS = ("sha256('shop:' || shop)", "sha256('product:' || product)", "host_key")
BASE_KEYS = {"bindings", "evidence", "action", "metric"}
CHANGED = "复盘已过期或数据来源已变化，请重新计算复盘后再核对"


def source_version(db, bindings, check, *, full_trade=False):
    """Detect changed projections, including edits that preserve both row count and sum.

    Only data used by the review enter the per-table checksum. No raw rows
    leave the engine. The signature is bound separately to the authenticated
    member, sandbox, registered table identities and, if used, saved revision.
    """
    versions = {}
    nav = set(table_columns(db, NAV_TABLE))
    metadata = [field for field in ("数据表键", "id", "模块键", "创建时间", "更新时间") if field in nav]
    rows = db.execute(f"""SELECT {', '.join(map(q, metadata))} FROM "{NAV_TABLE}"
        WHERE "模块类型"='table' AND "数据表键" IN ({','.join('?' for _ in bindings)})""",
        tuple(bindings.values())).fetchall()
    identity = {row[0]: tuple(map(str, row)) for row in rows}
    if len(rows) != len(bindings) or set(identity) != set(bindings.values()):
        raise ValueError(CHANGED)

    def signature(table, fields):
        check()
        # No ordering dependency or unbounded serialization of input rows.
        return tuple(db.execute(f"""SELECT COUNT(*), SUM(hash({', '.join(map(q, fields))}))
            FROM main.{q(table)}""").fetchone())

    for role, table in bindings.items():
        columns = set(table_columns(db, table))
        if role in trade.NEEDED:
            fields = set(trade.NEEDED[role].split())
            ids, _, platforms, _ = trade.shop_fields(columns)
            fields.update(ids, platforms)
            if role in trade.DATES:
                fields.add(trade.DATES[role])
            if role == "funds" and full_trade:
                fields.add("动账场景")
        else:
            fields = set(apparel.REQUIRED_COLUMNS[role]) | {"unit", "qty_unit", "currency", "tax_basis", "tax_included"}
        selected = sorted((fields | {"id"}) & columns)
        if not selected:
            raise ValueError(CHANGED)
        versions[role] = (identity[table], selected, signature(table, selected))
    if "funds" in bindings:
        versions["aliases"] = history.revision(db, bindings["orders"])
        if trade.has_talent_map_table(db):
            versions["mapping"] = signature(TALENT_MAP_TABLE, ["达人ID", "达人昵称"])
    # A batch may have started since this page was opened even when its
    # first commit left both row counts and values unchanged.
    pending = decision.pending_updates(db, bindings)
    return _digest(["review-scope-v3", versions,
                    sorted((i["tableKey"], i["jobKey"], i["status"]) for i in pending)])


def _stamp(db, bindings, data):
    return _digest(["review-evidence-v1", _scope(db), bindings, data])


def capture(db, report, actor, revision, check):
    """Issued only after the ordinary report has checked all source contracts."""
    bindings, review = report["bindings"], report["review"]
    data = dict(today=review["today"], end=review["asOf"], days=review["days"], revision=revision,
                version=source_version(db, bindings, check),
                matchingPaused=bool(report["decision"].get("matchingPaused")),
                metrics={c["key"]: {"comparable": c["comparable"] or bool(c.get("objectsComparable")),
                                    "invalidDates": c["invalidDates"], "updatePause": c.get("updatePause"),
                                    "hostPause": c.get("hostPause")}
                         for c in report["decision"]["cards"]})
    expiry = int(time.time()) + 1800
    return dict(**data, token=f"{expiry}.{signed_review(_stamp(db, bindings, data), actor, expiry)}")


def validate_request(body):
    action = body.get("action")
    if action == "trend":
        if set(body) != BASE_KEYS | {"days"} or type(body["days"]) is not int or body["days"] not in (7, 14, 30):
            raise ValueError("趋势仅支持 7、14、30 天")
    elif action == "held":
        if (set(body) != BASE_KEYS | {"group", "page"} or type(body["page"]) is not int
                or not 1 <= body["page"] <= 2 ** 31 or not isinstance(body["group"], str)
                or not re.fullmatch("[a-f0-9]{64}", body["group"])):
            raise ValueError("请核对经验组和页码")
    elif action in ("records", "split"):
        needed = BASE_KEYS | {"path", "page"}
        if action == "records":
            needed.add("period")
            if body.get("period") not in ("current", "previous", "day"):
                raise ValueError("请选择本期、前期或趋势日期")
            if body["period"] == "day":
                needed.add("day")
        if set(body) != needed or type(body["page"]) is not int or not 1 <= body["page"] <= 2 ** 31:
            raise ValueError("请核对明细参数和页码")
        path = body["path"]
        if not isinstance(path, list) or len(path) > (2 if action == "split" else 3):
            raise ValueError("请按店铺、商品和主播逐级选择")
        for index, key in enumerate(path):
            # Leading wildcards allow opening a product or host directly from the initial breakdown.
            if key is None and action == "records" and index < len(path) - 1:
                continue
            if not isinstance(key, str) or not re.fullmatch("missing|[a-f0-9]{64}", key):
                raise ValueError("请选择本次复盘的核对对象")
    else:
        raise ValueError("请选择受支持的核对方式")
    context = body["evidence"]
    if (not isinstance(body["bindings"], dict) or not isinstance(body["metric"], str)
            or not isinstance(context, dict) or not isinstance(context.get("token"), str)
            or len(context["token"]) > 160):
        raise ValueError(CHANGED)


def _events(db, bindings, metric):
    """Use exactly the same casts, joins, status and uniqueness checks as the answer."""
    if decision.platform(bindings) or decision.quick_review(bindings):
        tables, columns, matching = decision.platform_sources(db, bindings)
        source, args = decision._platform_events(db, tables, bindings, columns, matching)
        role = "orders" if metric == "orderLines" else "sales"
        depth = 3 if "funds" in bindings else 2 if "商品ID" in columns[role] else 1
        return source, list(args), depth
    apparel._require_seven_tables(bindings)
    apparel._binding_fields(db, bindings)
    # A valid, unchanged review has already checked grain, currency, tax and unit.
    roles = ("salesOutboundHeader", "salesOutboundItem", "aftersalesHeader", "aftersalesItem")
    sources = ", ".join(f"{role} AS ({apparel._projection(bindings[role], apparel.REQUIRED_COLUMNS[role])})"
                        for role in roles)
    return decision.apparel_events(sources), [], 2


def query(db, body, actor, check):
    validate_request(body)
    bindings, evidence, metric = body["bindings"], body["evidence"], body["metric"]
    data = {k: v for k, v in evidence.items() if k != "token"}
    try:
        stamp = _stamp(db, bindings, data)
        validate_token(evidence["token"], lambda expiry: signed_review(stamp, actor, expiry))
    except ValueError as error:
        raise ValueError(CHANGED) from error
    if metric not in data["metrics"] or data["today"] != str(apparel._shanghai_today(db)):
        raise ValueError(CHANGED)
    if data["revision"] is not None:
        validate_review_revision(db, bindings, data["revision"])
    if data["version"] != source_version(db, bindings, check):
        raise ValueError(CHANGED)
    check()
    action, path = body["action"], body.get("path", [])
    if action == "held":
        return review_experience.held_page(db, review_history.ITEMS, _scope(db), data["revision"], body)
    source, args, depth = _events(db, bindings, metric)
    if len(path) + (action == "split") > depth:
        raise ValueError("当前来源不支持按此维度核对")
    end, days, quality = date.fromisoformat(data["end"]), data["days"], data["metrics"][metric]
    if action == "trend":
        result = _trend(db, source, args, metric, end, body["days"], quality["invalidDates"])
        if quality.get("updatePause"):
            for point in [result, *result["points"]]:
                point.update(delta=None, reason=quality["updatePause"])
    elif action == "split":
        pause = quality.get("updatePause") or (len(path) == 2 and quality.get("hostPause"))
        result = _split(db, source, args, metric, end, days, quality["comparable"] and not pause, path, body["page"], depth)
        if pause:
            for row in result["rows"]:
                row["reason"] = pause
    else:
        if body["period"] == "day":
            day = apparel._date(body["day"])
            if not 0 <= (end - day).days < 60:
                raise ValueError("日期超出本次趋势范围")
            end, days = day, 1
        elif body["period"] == "previous":
            end -= timedelta(days=days)
        result = _records(db, source, args, metric, end, days, path, body["page"])
        for row in result["rows"]:
            if data.get("matchingPaused"):
                row.update(unmatched=False, linked=False)
            if quality.get("updatePause") or quality.get("hostPause"):
                row["host"] = None
    return dict(action=action, metric=metric, **result)


def _filter(path, args):
    conditions = []
    for expression, key in zip(OBJECT_KEYS, path):
        if key is not None:
            conditions.append(f" AND COALESCE({expression},'missing')=?")
            args.append(key)
    return "".join(conditions)


def _page(rows, page):
    if not rows and page != 1:
        raise ValueError("页码超出核对结果范围，请返回首页")
    return dict(page=page, pageSize=PAGE_SIZE, total=rows[0]["n"] if rows else 0)


def _records(db, source, args, metric, end, days, path, page):
    start = end - timedelta(days=days - 1)
    args.extend([metric, start, end])
    where = _filter(path, args)
    rows = db.execute(f"""
        WITH {source}
        SELECT event_day, source_role, shop, product,
               CASE WHEN host_key IS NOT NULL THEN host || ' · ' || left(host_key, 6) ELSE host END host_label,
               document_id, detail_id, original_id,
               status, amount, exclusion, pending, unmatched, has_link, COUNT(*) OVER() n,
               COUNT(amount) OVER() included, SUM(amount) OVER() total_value
        FROM events WHERE metric=? AND event_day BETWEEN ? AND ? {where}
        ORDER BY event_day DESC, shop, product, source_role, document_id, detail_id, original_id,
                 status, amount, host_key, exclusion
        LIMIT ? OFFSET ?
    """, [*args, PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
    # Fixed audit projection only. Never forward arbitrary raw columns or unmasked host identifiers.
    return dict(**_page(rows, page), start=str(start), end=str(end),
                included=rows[0]["included"] if rows else 0,
                value=apparel._number(rows[0]["total_value"]) if rows else None,
                rows=[dict(day=str(r["event_day"]), role=r["source_role"], shop=r["shop"], product=r["product"],
                           host=r["host_label"], document=r["document_id"], detail=r["detail_id"], original=r["original_id"],
                           status=r["status"], amount=apparel._number(r["amount"]), exclusion=r["exclusion"],
                           pending=bool(r["pending"]), unmatched=bool(r["unmatched"]), linked=bool(r["has_link"])) for r in rows])


def _split(db, source, args, metric, end, days, comparable, path, page, depth):
    level = len(path)
    field = ("shop", "product", "host")[level]
    args.extend([end - timedelta(days=days - 1), metric, end - timedelta(days=2 * days - 1), end])
    shop_where = _filter(path[:1], args)
    item_where = _filter([None, *path[1:]], args)
    # Unattributed sales in this shop might belong to the selected product
    # or host. Check this before restricting to that product or taking a page.
    rows = db.execute(f"""
        WITH {source},
        scoped AS (SELECT *, event_day>=? AS recent FROM events
            WHERE metric=? AND event_day BETWEEN ? AND ? {shop_where}),
        gaps AS (SELECT BOOL_OR(product IS NULL AND amount<>0) missing_product,
                        BOOL_OR(host_key IS NULL AND amount<>0) missing_host FROM scoped),
        chosen AS (SELECT * FROM scoped WHERE TRUE {item_where}),
        coverage AS (SELECT COUNT(DISTINCT event_day) FILTER(WHERE recent) parent_now,
                            COUNT(DISTINCT event_day) FILTER(WHERE NOT recent) parent_before FROM chosen),
        members AS (
            SELECT {OBJECT_KEYS[level]} member_key, MIN({field}) member_name,
                   SUM(amount) FILTER(WHERE recent) now_value, SUM(amount) FILTER(WHERE NOT recent) prior_value,
                   COUNT(DISTINCT event_day) FILTER(WHERE recent) d1,
                   COUNT(DISTINCT event_day) FILTER(WHERE NOT recent) d0
            FROM chosen GROUP BY member_key),
        measured AS (
            SELECT *, CASE WHEN member_key IS NULL OR ? THEN '未归属'
                WHEN NOT ? THEN '指标暂不可比'
                WHEN now_value IS NULL OR prior_value IS NULL THEN '单期记录'
                WHEN ? AND missing_product THEN '店内部分商品未归属'
                WHEN ? AND missing_host THEN '店内部分主播未归属'
                WHEN d1<>? OR d0<>? THEN '日期覆盖不全' END issue,
                IF(issue IS NULL, now_value-prior_value, NULL) movement
            FROM members CROSS JOIN gaps CROSS JOIN coverage)
        SELECT *, COUNT(*) OVER() n, COUNT(movement) OVER() eligible,
               SUM(now_value) OVER() total_now, SUM(prior_value) OVER() total_before,
               SUM(movement) OVER() total_delta
        FROM measured
        ORDER BY issue IS NULL DESC, IF(?,movement>0,movement<0) DESC,
                 ABS(movement) DESC, ABS(movement) / IF(prior_value>0, prior_value, NULL) DESC,
                 member_name, member_key
        LIMIT ? OFFSET ?
    """, [*args, "missing" in path, comparable, level > 0, level > 1, days, days,
          metric == "refundAmount", PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
    result = dict(**_page(rows, page), dimension=DIMENSIONS[level],
                  next=DIMENSIONS[level + 1] if level + 1 < depth else None, rows=[])
    if rows:
        head = rows[0]
        current, prior = head["total_now"], head["total_before"]
        # A residual is meaningful only for a comparable parent. Do not turn
        # a missing side into zero, nor a changed scope into a ranked loss.
        compare = (comparable and "missing" not in path and current is not None and prior is not None
                   and head["parent_now"] == head["parent_before"] == days)
        if level > 1 and head["missing_product"]:
            compare = False
        result.update(current=apparel._number(current), prior=apparel._number(prior),
                      eligible=head["eligible"], movement=apparel._number(head["total_delta"]),
                      gap=apparel._number(current - prior - (head["total_delta"] or 0)) if compare else None)
    for row in rows:
        key, name = row["member_key"], row["member_name"] or "未归属"
        if level == 2 and key:
            name += " · " + key[:6]
        result["rows"].append(dict(key=key or "missing", name=name, current=apparel._number(row["now_value"]),
                                  prior=apparel._number(row["prior_value"]), delta=apparel._number(row["movement"]),
                                  reason=row["issue"], currentDays=row["d1"], priorDays=row["d0"]))
    return result


def _comparison(now, prior, days, invalid_dates):
    current = now["amount"] if now else None
    before = prior["amount"] if prior else None
    d1, d0 = (row["coverage"] if row else 0 for row in (now, prior))
    rejected, pending = (sum(row[field] for row in (now, prior) if row) for field in ("rejected", "pending"))
    reason = None
    if invalid_dates:
        reason = f"全表日期异常 {invalid_dates} 行"
    elif rejected:
        reason = f"排除异常 {rejected} 行"
    elif any(row and row["unidentified"] for row in (now, prior)):
        reason = "店铺编号或平台待核对"
    elif pending:
        reason = f"售后状态待核 {pending} 行"
    elif current is None or before is None or d1 < days or d0 < days:
        reason = "日期覆盖不足"
    elif now["shops"] != prior["shops"]:
        reason = "两期店铺范围不同"
    return dict(current=apparel._number(current), prior=apparel._number(before), reason=reason,
                currentDays=d1, priorDays=d0, delta=apparel._number(current - before) if not reason else None)


def _trend(db, source, args, metric, end, days, invalid_dates):
    if (end - date.min).days < days * 2 - 1:
        raise ValueError("日期过早，无法核对这一周期")
    step = timedelta(days=days)
    start = end - step + timedelta(days=1)
    rows = db.execute(f"""
        WITH {source}, windowed AS (
            SELECT event_day, shop, amount, pending, event_day>=? AS recent
            FROM events WHERE metric=? AND event_day BETWEEN ? AND ?)
        SELECT recent, event_day, SUM(amount) amount, COUNT(DISTINCT event_day) coverage,
               COUNT(*) FILTER(WHERE amount IS NULL) rejected, COUNT(*) FILTER(WHERE pending) pending,
               COUNT(*) FILTER(WHERE shop IS NULL AND amount IS NOT NULL) unidentified,
               sha256(string_agg(DISTINCT sha256(shop),'' ORDER BY sha256(shop))
                         FILTER(WHERE amount IS NOT NULL)) shops
        FROM windowed GROUP BY GROUPING SETS ((recent, event_day), (recent))
    """, [*args, start, metric, start - step, end]).fetchall()
    totals = {r["recent"]: r for r in rows if not r["event_day"]}
    dates = {r["event_day"]: r for r in rows if r["event_day"]}
    summary = _comparison(totals.get(True), totals.get(False), days, invalid_dates)
    if not summary["reason"] and any(row["shops"] != totals[row["recent"]]["shops"] for row in dates.values()):
        summary.update(delta=None, reason="部分店铺日期覆盖不全")
    points = []
    for i in range(days):
        day = start + timedelta(days=i)
        pair = _comparison(dates.get(day), dates.get(day - step), 1, invalid_dates)
        points.append(dict(day=str(day), priorDay=str(day - step), **pair))
    return dict(days=days, points=points, **summary)

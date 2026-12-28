"""Bounded, read-only operating review for authenticated source bindings."""
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256

import apparel_metrics as apparel
import apparel_tracking
from import_update_batch import pending_updates
import trade_reconciliation as trade
import trade_history_store as history
from sqlite_helpers import table_columns

NAMES = {"orders": "平台订单", "sales": "平台售后", "funds": "资金流水"}
ROLES = [dict(key=k, name=NAMES[k], fields=v.split() + ([trade.DATES[k]] if k != "funds" else []))
         for k, v in trade.NEEDED.items()]
QUICK_FIELDS = {"orders": "店铺标记 子订单编号 订单提交时间",
                "sales": "店铺标记 售后单号 售后申请时间 售后状态 退商品金额（元）"}
MATCH_KEYS = {"orders": ["商品ID", "主订单编号"], "sales": ["商品ID", "订单号", "商品单号"]}
QUICK_ROLES = [dict(key=k, name=NAMES[k], fields=v.split(), matchFields=MATCH_KEYS[k]) for k, v in QUICK_FIELDS.items()]
OBJECT_TYPES = {"店铺": "shop", "商品": "product", "主播": "host"}


def shop_object_key(shop_id):
    """Legacy shop follow-ups use the original shop ID. Match the SQL key below."""
    return sha256(("shop:" + shop_id).encode("utf-8")).hexdigest()


def platform(bindings):
    return isinstance(bindings, dict) and bindings.keys() == NAMES.keys()


def validate_plan(plan):
    """Validate saved and archived definitions without resolving live sources."""
    if not isinstance(plan, dict) or set(plan) - {"rules"} != {"bindings", "review"}:
        raise ValueError("请指定业务表和复盘期间")
    apparel_tracking.validate_rules(plan.get("rules", {}))
    if plan["review"] not in ("latest", "yesterday", "last7"):
        raise ValueError("请选择最近快照日、昨天或近七天")
    bindings = plan["bindings"]
    if platform(bindings):
        if plan.get("rules"):
            raise ValueError("平台订单方案不适用出库目标和预警")
    elif not isinstance(bindings, dict) or bindings.keys() != apparel.REQUIRED_COLUMNS.keys():
        raise ValueError("请完整选择出库七表或平台三表")
    if any(
        not isinstance(key, str) or not key.strip() for key in bindings.values()
    ):
        raise ValueError("请完整选择业务表")


def quick_review(bindings):
    # A subset can answer a temporary question, never stand in for a saved plan.
    return isinstance(bindings, dict) and bool(bindings) and bindings.keys() <= QUICK_FIELDS.keys()


def tables(db, bindings):
    result = trade._tables(db, bindings)
    for role in ("orders", "sales"):
        if trade.DATES[role] not in table_columns(db, bindings[role]):
            raise ValueError(f"{NAMES[role]}缺少{trade.DATES[role]}")
    return result


# Each observation enters exactly one member per dimension. Never sum the
# different dimensions together or treat one-sided observations as deltas.
def _aggregate(db, source, args, start, end, days, *, hosts, daily=False, tracked=()):
    host_group = ",(host_key)" if hosts else ""
    host_label = "WHEN GROUPING(host_key)=0 THEN '主播'" if hosts else ""
    host_value = ", CASE WHEN GROUPING(host_key)=0 THEN arg_max(host,event_day) END" if hosts else ""
    host_key = ", host_key" if hosts else ""
    uncovered = "recent AND host IS NULL AND amount IS NOT NULL" if hosts else "FALSE"
    host_gap = "host_key IS NULL AND amount<>0" if hosts else "FALSE"
    date_group = ",(event_day)" if daily else ""
    date_label = "WHEN GROUPING(event_day)=0 THEN '日期'" if daily else ""
    date_value = ", event_day::VARCHAR" if daily else ""
    wanted = "object_key IN (" + ",".join("?" for _ in tracked) + ")" if tracked else "FALSE"
    # A shop with a partial export can be hidden by another shop selling
    # the same product. Use the shop's coverage, not its sales of that SKU.
    product_gaps = """
        LEFT JOIN (
            SELECT DISTINCT e.metric,e.product FROM selected e
            JOIN grouped t ON t.dimension='店铺' AND t.metric=e.metric AND t.member_name=e.shop
            WHERE e.product IS NOT NULL AND (t.d1<>? OR t.d0<>?)
        ) missing_days ON g.dimension='商品' AND g.metric=missing_days.metric AND g.member_name=missing_days.product"""
    rows = db.execute(f"""
        WITH {source},
        bounds AS (SELECT ?::DATE oldest, ?::DATE cutoff, ?::DATE ending),
        selected AS (
            SELECT *, event_day >= cutoff AS recent
            FROM events CROSS JOIN bounds WHERE event_day BETWEEN oldest AND ending),
        grouped AS (
            SELECT metric,
                CASE WHEN GROUPING(shop)=0 THEN '店铺' WHEN GROUPING(product)=0 THEN '商品'
                     {host_label} {date_label} ELSE '全部' END dimension,
                COALESCE(shop,product{host_value}{date_value}) member_name,
                COALESCE(sha256('shop:' || shop),sha256('product:' || product){host_key}) object_key,
                sha256(string_agg(DISTINCT sha256(shop),'' ORDER BY sha256(shop))
                       FILTER(WHERE recent AND amount IS NOT NULL)) shops_now,
                sha256(string_agg(DISTINCT sha256(shop),'' ORDER BY sha256(shop))
                       FILTER(WHERE NOT recent AND amount IS NOT NULL)) shops_before,
                SUM(amount) FILTER(WHERE recent) this_value,
                SUM(amount) FILTER(WHERE NOT recent) base_value,
                COUNT(DISTINCT event_day) FILTER(WHERE recent) d1,
                COUNT(DISTINCT event_day) FILTER(WHERE NOT recent) d0,
                COUNT(*) FILTER(WHERE recent AND amount IS NULL) bad1,
                COUNT(*) FILTER(WHERE NOT recent AND amount IS NULL) bad0,
                COUNT(*) FILTER(WHERE shop IS NULL AND amount IS NOT NULL) unknown_shops,
                COUNT(*) FILTER(WHERE recent AND pending) pending1,
                COUNT(*) FILTER(WHERE NOT recent AND pending) pending0,
                COUNT(*) FILTER(WHERE {uncovered}) no_host,
                MIN(shop) member_shop,
                BOOL_OR({host_gap}) host_gap,
                BOOL_OR(product IS NULL AND amount<>0) product_gap,
                COUNT(*) FILTER(WHERE recent AND unmatched) missing,
                SUM(amount) FILTER(WHERE recent AND unmatched) unlinked,
                COUNT(*) FILTER(WHERE recent AND has_link) linked,
                MIN(object_ref) FILTER(WHERE recent AND unmatched) unmatched_ref,
                MIN(object_ref) FILTER(WHERE pending) pending_ref,
                MIN(object_ref) FILTER(WHERE amount IS NULL) rejected_ref
            FROM selected
            GROUP BY metric, GROUPING SETS ((), (shop), (product){host_group}{date_group})),
        coverage AS (
            -- Check every shop before ranking. Bind the current set to a follow-up
            -- without putting the full list of shop names into each ticket.
            SELECT metric,
                BOOL_OR(product_gap) any_product_gap,
                BOOL_OR(this_value IS NOT NULL AND d1<>?) partial_now,
                COUNT(*) FILTER(WHERE this_value IS NOT NULL AND base_value IS NULL) only_now,
                COUNT(*) FILTER(WHERE this_value IS NULL AND base_value IS NOT NULL) only_prior,
                sha256(string_agg(sha256(member_name), '' ORDER BY member_name)
                       FILTER(WHERE this_value IS NOT NULL)) shop_digest
            FROM grouped WHERE dimension='店铺' AND member_name IS NOT NULL GROUP BY metric),
        measured AS (
            -- A missing ID may belong to an otherwise identified object. Products
            -- span shops, while a missing presenter only affects that shop.
            SELECT g.*, c.only_now, c.only_prior, c.shop_digest, c.partial_now,
                CASE WHEN object_key IS NULL THEN '未归属'
                WHEN pending1+pending0>0 THEN '售后未结束或状态不明'
                WHEN bad1+bad0>0 THEN '有异常记录'
                WHEN this_value IS NULL OR base_value IS NULL THEN '单期记录'
                WHEN shops_now IS DISTINCT FROM shops_before THEN '店铺范围不同'
                WHEN dimension='商品' AND c.any_product_gap THEN '部分商品未归属'
                WHEN dimension='主播' AND s.unknown_host_shop IS NOT NULL THEN '同店部分主播未归属'
                WHEN d1<>? OR d0<>? THEN '日期覆盖不全'
                {"WHEN missing_days.product IS NOT NULL THEN '部分店铺日期覆盖不全'" if days > 1 else ""}
                END issue,
                IF(issue IS NULL,this_value-base_value,NULL) movement
            FROM grouped g LEFT JOIN coverage c USING(metric)
            {product_gaps if days > 1 else ""}
            LEFT JOIN (SELECT metric,member_name unknown_host_shop FROM grouped WHERE dimension='店铺' AND host_gap) s
              ON g.metric=s.metric AND g.member_shop=s.unknown_host_shop),
        sides AS (
            -- Keep the largest reverse movement visible even with many adverse rows.
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY metric,dimension,sign(movement)
                ORDER BY ABS(movement) DESC,IF(base_value>0, ABS(movement)/base_value,NULL) DESC,
                         ABS(COALESCE(this_value,base_value)) DESC,member_name,object_key) side_pos
            FROM measured),
        ranked AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY metric,dimension,movement IS NULL
                ORDER BY (side_pos=1 AND COALESCE(movement<>0,FALSE)) DESC,
                         IF(metric='refundAmount',movement>0,movement<0) DESC,
                         ABS(movement) DESC,side_pos) pos
            FROM sides),
        breakdown AS (
            -- Compute the residual over all objects, independently of display and tracking limits.
            SELECT metric,dimension, COUNT(movement) eligible,
                COUNT(*) FILTER(WHERE issue='单期记录' AND this_value IS NOT NULL) only_current,
                COUNT(*) FILTER(WHERE issue='单期记录' AND base_value IS NOT NULL) only_previous,
                COUNT(*) FILTER(WHERE issue<>'单期记录') excluded,
                SUM(this_value) FILTER(WHERE movement IS NOT NULL) eligible_now,
                SUM(base_value) FILTER(WHERE movement IS NOT NULL) eligible_prior,
                SUM(movement) FILTER(WHERE pos<=4 AND movement>0) increases,
                SUM(movement) FILTER(WHERE pos<=4 AND movement<0) decreases,
                SUM(movement) FILTER(WHERE pos>4) remaining,
                SUM(this_value)-SUM(base_value)-COALESCE(SUM(movement),0) gap
            FROM ranked WHERE dimension NOT IN ('全部','日期') GROUP BY metric,dimension)
        SELECT r.*, b.* EXCLUDE(metric,dimension)
        FROM ranked r LEFT JOIN breakdown b USING(metric,dimension)
        WHERE pos<=4 OR dimension='日期' OR {wanted} OR (metric='netSalesQty' AND dimension='店铺')
        ORDER BY metric,dimension,movement IS NULL,
                 IF(metric='refundAmount',movement>0,movement<0) DESC, ABS(movement) DESC,pos
    """, [*args, start - timedelta(days=days), start, end, days, days, days,
          *([days, days] if days > 1 else []), *tracked]).fetchall()
    totals, detail, by_day = {}, {}, {}
    for row in rows:
        metric, dimension, name = row["metric"], row["dimension"], row["member_name"]
        current, prior = row["this_value"], row["base_value"]
        d1, d0 = row["d1"], row["d0"]
        group = detail.setdefault(metric, dict(items=[], trackedItems=[], breakdown={}))
        pair = dict(current=apparel._number(current), prior=apparel._number(prior))
        if dimension == "全部":
            # An absent period has its own diagnostic. A complete single period
            # can still supply a baseline without implying growth or attrition.
            both = current is not None and prior is not None
            totals[metric] = dict(**pair, currentDays=d1, priorDays=d0, partialShopsNow=bool(row["partial_now"]),
                                  rejected=row["bad1"], priorRejected=row["bad0"], unknownShops=row["unknown_shops"],
                                  currentOnlyShops=row["only_now"] if both else 0, priorOnlyShops=row["only_prior"] if both else 0,
                                  shopCoverageDigest=row["shop_digest"], pendingRefunds=row["pending1"], priorPendingRefunds=row["pending0"],
                                  matched=row["linked"], unmatchedRef=row["unmatched_ref"], pendingRef=row["pending_ref"],
                                  rejectedRef=row["rejected_ref"], noHost=row["no_host"], unmatched=row["missing"],
                                  unlinked=apparel._number(row["unlinked"]))
        elif dimension == "日期":
            by_day.setdefault(metric, {})[name] = ((current, row["shops_now"]) if d1 else (prior, row["shops_before"]))
        else:
            reason = row["issue"] or ""
            item = dict(**pair, dimension=dimension, name=name or "未归属", currentDays=d1, priorDays=d0,
                        clean=not reason or (reason == "单期记录" and d1 == days and prior is None),
                        comparable=not reason, reason=reason, shopCoverageDigest=row["shops_now"],
                        delta=apparel._number(row["movement"]))
            if key := row["object_key"]:
                item.update(objectKey=key, objectType=OBJECT_TYPES[dimension])
                if dimension == "主播":
                    # Same shop, alias and masked suffix need not identify one account.
                    item["name"] += " · " + key[:6]
                if key in tracked:
                    group["trackedItems"].append(item)
            if row["pos"] <= 4:
                group["items"].append(item)
            # Keep the same judgment for shops outside the ranked suggestions.
            if metric == "netSalesQty" and dimension == "店铺":
                group.setdefault("byShop", {})[name] = item
            if dimension not in group["breakdown"]:
                if dimension == "店铺":
                    base, value = row["eligible_prior"], row["eligible_now"]
                    change = value - base if base is not None else 0
                    group["shopScope"] = dict(
                        count=row["eligible"], excluded=row["only_current"] + row["only_previous"] + row["excluded"],
                        previous=apparel._number(base), current=apparel._number(value), change=apparel._number(change),
                        rate=float(change / base) if base is not None and base > 0 else None,
                        gap=apparel._number(row["gap"]))
                group["breakdown"][dimension] = dict(
                    comparableCount=row["eligible"], currentOnly=row["only_current"], priorOnly=row["only_previous"],
                    excluded=row["excluded"],
                    **{k: apparel._number(row[k] or 0) for k in ("increases", "decreases", "remaining", "gap")})
    for metric, values in by_day.items():
        for offset in range(days):
            now, before = str(start + timedelta(days=offset)), str(start + timedelta(days=offset-days))
            current, shops = values.get(now, (None, None))
            prior, prior_shops = values.get(before, (None, None))
            reason = "当日店铺范围不同" if current is not None and prior is not None and shops != prior_shops else ""
            delta = current - prior if current is not None and prior is not None and not reason else None
            detail[metric]["items"].append(dict(dimension="日期", name=f"{now} / {before}",
                                              day=now, priorDay=before, reason=reason, delta=apparel._number(delta),
                                              current=apparel._number(current), prior=apparel._number(prior)))
    return totals, detail


def _cards(report, totals, detail, labels, invalid, source):
    cards, issues = [], []
    days = report["review"]["days"]
    for metric, (label, unit) in labels.items():
        x = totals.get(metric, dict(currentOnlyShops=0, priorOnlyShops=0, pendingRefunds=0, priorPendingRefunds=0))
        now = report["metrics"].get(metric)
        before = report["previous"]["metrics"].get(metric)
        unsettled = x["pendingRefunds"] or x["priorPendingRefunds"]
        different_shops = x["currentOnlyShops"] or x["priorOnlyShops"]
        valid = (now is not None and bool(x.get("shopCoverageDigest")) and not invalid.get(metric) and not x.get("rejected")
                 and not unsettled and not different_shops and not x.get("unknownShops"))
        clean = valid and x.get("currentDays") == days
        observed = (float(Decimal(str(now))-Decimal(str(before)))
                    if valid and before is not None and not x.get("priorRejected") else None)
        comparable = clean and observed is not None and x.get("priorDays") == days
        diff = observed if comparable else None
        adverse = comparable and (diff > 0 if metric == "refundAmount" else diff < 0)
        evidence = detail.get(metric, dict(items=[], trackedItems=[], breakdown={}))
        if not comparable:
            evidence["breakdown"].clear()
            for item in evidence["items"] + evidence["trackedItems"]:
                if item["dimension"] == "日期":
                    item["delta"] = None
                else:
                    item.update(clean=clean and item["clean"], comparable=False, delta=None,
                                reason=item["reason"] or "指标暂不可比")
        scope = evidence.pop("shopScope", None)
        card = dict(**x, key=metric, label=label, unit=unit, value=now, previous=before,
                    comparable=comparable, clean=clean and not x.get("partialShopsNow"), adverse=adverse, delta=diff,
                    invalidDates=invalid.get(metric, 0), **evidence)
        cards.append(card)
        if observed is not None and scope:
            card["shopScope"] = dict(**scope, observed=observed)
            if scope["excluded"]:
                # An observed delta is not a company-wide conclusion. Keep
                # complete shops and their independent objects inspectable.
                reason = "部分店铺日期覆盖不全，请核对各店交易日期和导出范围"
                card.update(comparable=False, clean=False, adverse=False, delta=None,
                            objectsComparable=comparable, pauseReason=reason)
                report["review"].setdefault("pauses", {})[metric] = reason
        elif x.get("partialShopsNow"):
            # An otherwise valid single-period baseline must cover every shop.
            report["review"].setdefault("pauses", {})[metric] = "本期部分店铺日期覆盖不全"
        if comparable:
            continue
        subject = label if source == "platform" else "交易"
        if x.get("unknownShops"):
            reason = f"{subject}两期有 {x['unknownShops']} 行店铺编号或平台缺失、冲突，保留实录，暂停比较"
            card.update(pauseReason=reason)
            report["review"].setdefault("pauses", {})[metric] = reason
            issues.append(reason)
        if different_shops:
            issues.append(f"{subject}涉及的店铺中，仅本期有 {x['currentOnlyShops']} 家，仅前期有 {x['priorOnlyShops']} 家，请核对导出范围")
        if unsettled:
            issues.append(f"本期 {x['pendingRefunds']} 笔、前期 {x['priorPendingRefunds']} 笔售后未结束或状态不明，金额仅含已成功退款")
            if x.get("pendingRef"):
                issues.append("待核对售后示例　" + x["pendingRef"])
        bad = x.get("rejected", 0) + x.get("priorRejected", 0)
        if bad or invalid.get(metric) or x.get("currentDays") != days or x.get("priorDays") != days:
            note = f"{subject}有记录 {x.get('currentDays', 0)}/{days} 天，前期 {x.get('priorDays', 0)}/{days} 天"
            if bad:
                note += f"，两期排除 {bad} 行重复、缺键或异常记录"
            if invalid.get(metric):
                note += f"，全表日期异常 {invalid[metric]} 行"
            issues.append(note)
            if x.get("rejectedRef"):
                issues.append("排除记录示例　" + x["rejectedRef"])
    report["decision"] = dict(source=source, cards=cards, issues=list(dict.fromkeys(issues)))


def _apply_updates(db, report):
    bindings, decision, review = report["bindings"], report["decision"], report["review"]
    pending = pending_updates(db, bindings)
    if not pending:
        return
    decision["pendingUpdates"] = pending
    tables = {item["tableKey"] for item in pending}
    missing = {key for key, table in bindings.items() if table in tables}
    platform_source = decision["source"] == "platform"
    names = NAMES if platform_source else apparel.ROLE_LABELS
    anchor = {"orders" if platform_source else "inventorySnapshot"} if review["mode"] == "latest" else set()
    transactions = {"salesOutboundHeader", "salesOutboundItem", "aftersalesHeader", "aftersalesItem"}

    def why(roles):
        return "同批" + "、".join(names[r] for r in sorted(roles)) + "更新未齐，请核对原导入任务"

    if not platform_source and (stock := missing & {"inventoryMovement", "inventorySnapshot", "skuMaster"}):
        review["stockPause"] = why(stock)
        decision["issues"].append(review["stockPause"])
    for card in decision["cards"]:
        metric = card["key"]
        required = ({"orders" if metric == "orderLines" else "sales"} if platform_source else transactions)
        affected = missing & (required | anchor)
        host = missing & {"orders", "funds"} if platform_source else set()
        if not affected and not host:
            continue
        reason = why(affected or host)
        if platform_source:
            # The readiness panel must not diagnose identity gaps from a partial batch.
            card.pop("noHost", None)
        if affected:
            review.setdefault("pauses", {})[metric] = reason
            card.update(comparable=False, clean=False, delta=None, adverse=False,
                        objectsComparable=False, pauseReason=reason, updatePause=reason)
            card.pop("shopScope", None)
            card["breakdown"].clear()
            if metric == "netSalesQty":
                review["shopPause"] = reason
        else:
            card["hostPause"] = reason
            card["breakdown"].pop("主播", None)
        note = reason + ("，暂停相关指标比较" if affected else "，暂停主播归因")
        if note not in decision["issues"]:
            decision["issues"].append(note)
        for item in card["items"] + card["trackedItems"]:
            if affected or item["dimension"] == "主播":
                item.update(clean=False, comparable=False, delta=None, reason=reason)


def apparel_events(sources):
    # Keep the original item ID even for several returns against one sale.
    # Summing these additive measures agrees with the cost report's grouped refunds.
    return f"""{sources}, {apparel._SALES},
        transactions AS (
            SELECT sold_on event_day, shop_id shop, sku_id product, amount net, 0 refunded, qty units,
                   'salesOutboundItem' source_role, io_id document_id, ioi_id detail_id,
                   outer_oi_id original_id, status
            FROM sales WHERE completed
            UNION ALL
            SELECT returned_on,shop_id,sku_id,-actual_refund,actual_refund,-qty,
                   'aftersalesItem',as_id,asi_id,outer_oi_id,status FROM return_lines),
        events AS (
            SELECT event_day,shop,product,metric,amount,FALSE unmatched,FALSE pending,
                   FALSE has_link,NULL::VARCHAR object_ref,NULL::VARCHAR host,NULL::VARCHAR host_key,
                   source_role,document_id,detail_id,original_id,status,NULL::VARCHAR exclusion
            FROM transactions UNPIVOT (amount FOR metric IN (net AS netSalesAmount,
                refunded AS refundAmount, units AS netSalesQty)))"""


def apparel_brief(db, report, sources, start, end, *, tracked=()):
    sql = apparel_events(sources)
    totals, detail = _aggregate(db, sql, (), start, end, report["review"]["days"], hosts=False, tracked=tracked)
    report["review"]["partial"] = any(
        0 < totals.get("netSalesAmount", {}).get(field, 0) < report["review"]["days"]
        for field in ("currentDays", "priorDays"))
    report["review"]["partialCurrent"] = (
        totals.get("netSalesAmount", {}).get("currentDays", 0) < report["review"]["days"])
    units = report["definition"]["units"]
    _cards(report, totals, detail, {
        "netSalesAmount": ("净销售额", units.get("currency")), "refundAmount": ("退款额", units.get("currency")),
        "netSalesQty": ("净销量", units.get("unit"))}, {}, "apparel")
    _apply_updates(db, report)
    report["review"]["shopCoverageChanged"] = any(
        card["currentOnlyShops"] or card["priorOnlyShops"] for card in report["decision"]["cards"])
    qty = next(c for c in report["decision"]["cards"] if c["key"] == "netSalesQty")
    report["shopComparisons"] = apparel_tracking.shop_comparisons(
        report, qty.pop("byShop", {}), qty["comparable"] or qty.get("objectsComparable"))
    breakdown = qty["breakdown"].get("店铺")
    if breakdown:
        unresolved = sum(breakdown[key] for key in ("currentOnly", "priorOnly", "excluded"))
        if unresolved:
            report["shopNotice"] = (
                f"净销量有 {unresolved} 家店铺暂不可比，待核差额 {breakdown['gap']:+} {qty['unit'] or '原表单位'}。"
                "请核对各店交易日期，未见交易不能推定漏导或按零计算。")
            report["decision"]["issues"].append(report["shopNotice"])


def _day(role):
    return trade.optional_date(trade.DATES[role])


def _optional(columns, name):
    return trade._key(name) if name in columns else "NULL::VARCHAR"


def _order_labels(db, t, bindings, columns):
    if "funds" not in t:
        return f"""labelled AS (
            SELECT *, COUNT(*) OVER (PARTITION BY shop,line_id) copies
            FROM (SELECT {trade._key('店铺标记')} shop, __keep_shop_fact, {trade._key('子订单编号')} line_id,
                         {_optional(columns, '主订单编号')} parent_id, {_optional(columns, '商品ID')} product,
                         {_optional(columns, '商家编码')} sku, {_day('orders')} business_day,
                         {trade.event_time(trade.DATES['orders'])} submitted_at, NULL::VARCHAR presenter, NULL::VARCHAR hid
                  FROM {t['orders']}))""", []
    aliases, args = history.aliases(db, bindings["orders"], bindings["funds"])
    hosts = trade.host_sources(db, t["orders"], t["funds"], dates=(
        f""", {_day('orders')} business_day, {trade.event_time(trade.DATES['orders'])} submitted_at,
            {trade._key('商家编码')} sku, __keep_shop_fact""", ", NULL::DATE business_day"))
    return f"""{hosts},
        decisions AS ({aliases}),
        confirmed AS (
            SELECT d.shop,d.hid,d.chosen FROM decisions d JOIN usable USING(shop,hid)
            GROUP BY d.shop,d.hid,d.chosen,d.signature HAVING {trade.NAME_SIGNATURE}=d.signature),
        labelled AS (
            SELECT o.*, CASE WHEN o.hid NOT IN ('-','--','/')
                THEN COALESCE(k.nick, CASE WHEN o.hid!='0' THEN COALESCE(c.chosen,
                     IF(a.variants=1,a.nick,NULL)) END) END presenter,
                COUNT(*) OVER (PARTITION BY o.shop,o.line_id) copies
            FROM o LEFT JOIN known k USING(hid)
            LEFT JOIN confirmed c USING(shop,hid) LEFT JOIN observed a USING(shop,hid))""", args


def _platform_events(db, t, bindings, columns, matching):
    parts, events, args = [], [], []
    if "orders" in t:
        labels, args = _order_labels(db, t, bindings, columns["orders"])
        parts.append(f"""{labels}, orders_checked AS (
            SELECT *, (shop IS NOT NULL OR __keep_shop_fact) AND line_id IS NOT NULL AND copies=1 valid_line,
                CASE WHEN presenter IS NOT NULL AND hid <> '0'
                    THEN shop || ' / ' || presenter || ' · 尾号' || right(hid,4) END host,
                CASE WHEN presenter IS NOT NULL AND hid <> '0' AND shop IS NOT NULL
                    THEN sha256('host:' || to_json([shop,hid])) END host_key
            FROM labelled)""")
        events.append("""SELECT business_day event_day, shop, product, host, host_key, 'orderLines' metric,
                   IF(valid_line,1,NULL)::DECIMAL(24,2) amount,FALSE unmatched,FALSE pending,FALSE has_link,
                   IF(valid_line,NULL,left(concat_ws(' · ',business_day,shop,'子单 ' || line_id,product),160)) object_ref,
                   'orders' source_role, parent_id document_id, line_id detail_id, NULL::VARCHAR original_id,
                   NULL::VARCHAR status, CASE WHEN (shop IS NULL AND NOT __keep_shop_fact) OR line_id IS NULL THEN '缺店铺或子单号'
                       WHEN copies<>1 THEN '店内子单号重复' END exclusion
                   FROM orders_checked""")
    if "sales" in t:
        fields = columns["sales"]
        # The joined side has at most one row per (shop, line_id). Check
        # dates and compatible SKU after an equality-only join.
        join = """LEFT JOIN (SELECT * FROM orders_checked WHERE valid_line) l
                  USING(shop,line_id,parent_id,product)""" if matching else ""
        link = f"""COALESCE(l.business_day<=s.event_day AND {trade._compatible('s','l')}
                   AND (l.submitted_at IS NULL OR s.applied_at IS NULL OR l.submitted_at<=s.applied_at),FALSE)
                   """ if matching else "NULL::BOOLEAN"
        parts.append(f"""applications AS (
            SELECT {trade._key('店铺标记')} shop, __keep_shop_fact, {trade._key('售后单号')} ticket,
                   {_optional(fields,'订单号')} parent_id, {_optional(fields,'商品单号')} line_id,
                   {_optional(fields,'商品ID')} product, {_optional(fields,'商家编码')} sku,
                   {_day('sales')} event_day, {trade.event_time(trade.DATES['sales'])} applied_at,
                   {trade._fen('退商品金额（元）')} fen,
                   NULLIF(TRIM("售后状态"),'') status, {trade.REFUND_SUCCESS_SQL} success
            FROM {t['sales']}),
        checked AS (
            SELECT s.*, {link} linked, {'l.host' if matching else 'NULL::VARCHAR'} host,
                   {'l.host_key' if matching else 'NULL::VARCHAR'} host_key,
                   COUNT(*) OVER (PARTITION BY s.shop,s.ticket) copies FROM applications s {join}),
        assessed AS (
            SELECT *, CASE WHEN (shop IS NULL AND NOT __keep_shop_fact) OR ticket IS NULL OR copies<>1 OR status IS NULL THEN NULL
                        WHEN NOT success THEN 0 WHEN fen>=0 THEN fen*0.01 END amount,
                   NOT COALESCE(success OR status IN (
                       '已取消','已撤销','已关闭','退款关闭','售后关闭','退款已关闭','售后已关闭',
                       '退款已取消','售后已取消','退款已撤销','售后已撤销'), FALSE) pending
            FROM checked)""")
        events.append("""SELECT event_day,shop,product,IF(linked,host,NULL) host,
                   IF(linked,host_key,NULL) host_key,'refundAmount' metric,amount,
                   success AND amount IS NOT NULL AND NOT linked unmatched,pending,
                   success AND amount IS NOT NULL AND linked has_link,
                   IF(amount IS NULL OR pending OR NOT linked,
                      left(concat_ws(' · ',event_day,shop,'售后单 ' || ticket,product),160), NULL) object_ref,
                   'sales' source_role,ticket document_id,line_id detail_id,parent_id original_id,status,
                   CASE WHEN (shop IS NULL AND NOT __keep_shop_fact) OR ticket IS NULL THEN '缺店铺或售后单号'
                       WHEN copies<>1 THEN '店内售后单号重复' WHEN status IS NULL THEN '缺少售后状态'
                       WHEN amount IS NULL THEN '退款金额异常' END exclusion
                   FROM assessed""")
    return ", ".join([*parts, "events AS (" + " UNION ALL ".join(events) + ")"]), args


def platform_sources(db, bindings):
    t = trade.review_tables(db, bindings, QUICK_FIELDS) if quick_review(bindings) else tables(db, bindings)
    columns = {k: set(table_columns(db, table)) for k, table in bindings.items()}
    matching = all(set(fields) <= columns.get(k, set()) for k, fields in MATCH_KEYS.items())
    return t, columns, matching


def build_platform(db, bindings, mode, check_canceled, *, tracked=()):
    t, columns, matching = platform_sources(db, bindings)
    if mode not in ("latest", "last7", "yesterday"):
        raise ValueError("请选择最近订单日、昨天或近七天")
    today = apparel._shanghai_today(db)
    yesterday = today - timedelta(days=1)
    counts, invalid, latest, empty, date_issues = {}, {}, {}, {}, []
    for role, key in (("orders", "orderLines"), ("sales", "refundAmount")):
        if role not in t:
            continue
        check_canceled()
        # Imported separator rows may carry a shop tag. Require every business
        # field (including the raw date) to be blank before waiving a date gap.
        fields = [*trade.NEEDED[role].split(), trade.DATES[role]]
        blank = " AND ".join(f"COALESCE(TRIM({trade.q(f)}),'')=''" for f in fields
                             if f != "店铺标记" and f in columns[role])
        identifier = "子订单编号" if role == "orders" else "售后单号"
        counts[role], undated, latest[role], empty[role], example = db.execute(f"""
            SELECT COUNT(*),COUNT(*)-COUNT(d),MAX(d) FILTER(WHERE d<=?),
                   COUNT(*) FILTER(WHERE d IS NULL AND is_blank),
                   MIN(left(concat_ws(' · ',shop,identifier),160)) FILTER(WHERE d IS NULL AND NOT is_blank)
            FROM (SELECT {_day(role)} AS d, ({blank}) AS is_blank, {trade._key('店铺标记')} shop,
                         {trade._key(identifier)} identifier FROM {t[role]})""", [yesterday]).fetchone()
        invalid[key] = undated - empty[role]
        if example:
            date_issues.append(f"{trade.DATES[role]}异常示例（店铺与{identifier}）　{example}")
    anchor = "orders" if "orders" in t else "sales"
    end = latest[anchor] if mode == "latest" else yesterday
    if not end or end < date(1, 1, 14):
        raise ValueError(f"缺少已结束的{trade.DATES[anchor]}，请核对日期或改选昨天")
    days = 7 if mode == "last7" else 1
    start = end - timedelta(days=days-1)
    check_canceled()
    invalid_funds = None
    if "funds" in t:
        counts["funds"], invalid_funds = db.execute(f"""
            SELECT COUNT(*),COUNT(*)-COUNT({trade._fen('动账金额')}) FROM {t['funds']}""").fetchone()
    check_canceled()
    source, args = _platform_events(db, t, bindings, columns, matching)
    totals, detail = _aggregate(db, source, args, start, end, days, hosts="funds" in t, daily=True, tracked=tracked)
    fields = {k: trade.shop_fields(v) for k, v in columns.items()}
    numbered = [NAMES[k] for k, spec in fields.items() if spec[0]]
    labels, notes = {}, []
    if numbered:
        notes.append("、".join(numbered) + "按店铺编号识别，编号与标记不混用")
    if len(numbered) != len(columns):
        notes.append("未提供店铺编号的表仅按店铺标记识别，请核对同名门店")
    if any(spec[2] for spec in fields.values()):
        notes.append("同店核对还要求平台一致，平台编号优先于平台名称")
    for role, key, label, unit in (("orders", "orderLines", "提交子订单", "单"),
                                   ("sales", "refundAmount", "成功退款商品额", "元")):
        if role not in t:
            continue
        labels[key] = (label, unit)
        if "商品ID" not in columns[role]:
            if group := detail.get(key):
                group["items"] = [item for item in group["items"] if item["dimension"] != "商品"]
                group["breakdown"].pop("商品", None)
            notes.append(f"{NAMES[role]}缺少商品ID，暂不能按商品核对{label}")

    def period(offset, field):
        delta = timedelta(days=offset)
        metrics = {k: totals.get(k, {}).get(field) for k in labels}
        return dict(analysisWindow=dict(start=str(start-delta), end=str(end-delta)),
                    metrics=metrics, diagnostics=[])

    result, prior = period(0, "current"), period(days, "prior")
    result.update(platform=True, bindings=bindings, previous=prior, rowCounts=counts, definition=dict(units=dict(currency="元")),
                  review=dict(mode=mode, today=str(today), asOf=str(end), days=days, lagDays=(yesterday-end).days,
                              latestSnapshot=None, hasActivity=any(v is not None for v in result["metrics"].values()),
                              previousHasActivity=any(v is not None for v in prior["metrics"].values())))
    _cards(result, totals, detail, labels, invalid, "platform")
    _apply_updates(db, result)
    result["decision"].update(empty=empty, invalidFunds=invalid_funds, notes=notes, matching=matching,
                              latest={k: str(v) if v else None for k,v in latest.items()})
    issues = result["decision"]["issues"]
    issues.extend(date_issues)
    if "orders" not in t:
        notes.append("补充订单表可核对同店原单和提交量")
    elif "sales" not in t:
        notes.append("补充售后表可核对退款商品和金额")
    elif "funds" not in t:
        notes.append("完整三表复盘可核对主播和资金流水")
    if latest.get("sales") and latest["sales"] < end:
        issues.append(f"最近售后申请日 {latest['sales']}，请核对售后导出范围")
    refund = totals.get("refundAmount", {})
    matching_paused = any(i["tableKey"] in (bindings.get("orders"), bindings.get("sales"))
                          for i in result["decision"].get("pendingUpdates", ()))
    if matching_paused:
        result["decision"].update(matching=False, matchingPaused=True)
        for card in result["decision"]["cards"]:
            if card["key"] == "refundAmount":
                for field in ("matched", "unmatched", "unlinked", "unmatchedRef"):
                    card.pop(field, None)
        notes.append("订单或售后更新未齐，暂不判断原单匹配情况")
    elif matching and refund.get("current") is not None:
        notes.append(f"本期成功退款中，{refund['matched']} 笔匹配同店唯一原单，{refund['unmatched']} 笔待核对")
    if not matching_paused and refund.get("unmatched"):
        issues.append(f"本期 {refund['unmatched']} 条成功退款缺少唯一匹配原单，已知金额 {refund['unlinked']:,.2f} 元")
        issues.append("待核对原单示例　" + refund["unmatchedRef"])
    if not matching and "sales" in t and "orders" in t:
        for key, needed in MATCH_KEYS.items():
            missing = [field for field in needed if field not in columns[key]]
            if missing:
                notes.append(f"{NAMES[key]}缺少{'、'.join(missing)}，暂不能匹配退款原单")
    if (missing_host := totals.get("orderLines", {}).get("noHost")) and not any(
            c.get("hostPause") or c.get("updatePause") for c in result["decision"]["cards"] if c["key"] == "orderLines"):
        issues.append(f"本期有 {missing_host} 条有效子订单未识别主播，请核对名称冲突和账号缺口")
    if "funds" in t and (not counts["funds"] or invalid_funds):
        reason = f"金额异常 {invalid_funds} 行" if counts["funds"] else "暂无流水"
        issues.append(f"资金表{reason}，请单独核对")
    return result

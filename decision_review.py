"""Bounded, read-only operating review for authenticated source bindings."""
from datetime import date, timedelta
from decimal import Decimal

import apparel_metrics as apparel
import trade_reconciliation as trade
import trade_history_store as history
from sqlite_helpers import table_columns

NAMES = {"orders": "平台订单", "sales": "平台售后", "funds": "资金流水"}
ROLES = [dict(key=k, name=NAMES[k], fields=v.split() + ([trade.DATES[k]] if k != "funds" else []))
         for k, v in trade.NEEDED.items()]


def platform(bindings):
    return isinstance(bindings, dict) and bindings.keys() == NAMES.keys()


def tables(db, bindings):
    result = trade._tables(db, bindings)
    for role in ("orders", "sales"):
        if trade.DATES[role] not in table_columns(db, bindings[role]):
            raise ValueError(f"{NAMES[role]}缺少{trade.DATES[role]}")
    return result


# Each observation enters exactly one member per dimension. Never sum the
# different dimensions together or treat one-sided observations as deltas.
def _aggregate(db, source, args, start, end, days, *, hosts):
    host_group = ",(host)" if hosts else ""
    host_label = "WHEN GROUPING(host)=0 THEN '主播'" if hosts else ""
    host_value = ", host" if hosts else ""
    uncovered = "recent AND host IS NULL AND amount IS NOT NULL" if hosts else "FALSE"
    rows = db.execute(f"""
        WITH {source},
        bounds AS (SELECT ?::DATE oldest, ?::DATE cutoff, ?::DATE ending),
        selected AS (
            SELECT *, event_day >= cutoff AS recent
            FROM events CROSS JOIN bounds WHERE event_day BETWEEN oldest AND ending),
        grouped AS (
            SELECT metric,
                CASE WHEN GROUPING(shop)=0 THEN '店铺' WHEN GROUPING(product)=0 THEN '商品'
                     {host_label} ELSE '全部' END dimension,
                COALESCE(shop,product{host_value}) member_name,
                SUM(amount) FILTER(WHERE recent) this_value,
                SUM(amount) FILTER(WHERE NOT recent) base_value,
                COUNT(DISTINCT event_day) FILTER(WHERE recent) d1,
                COUNT(DISTINCT event_day) FILTER(WHERE NOT recent) d0,
                COUNT(*) FILTER(WHERE recent AND amount IS NULL) bad1,
                COUNT(*) FILTER(WHERE NOT recent AND amount IS NULL) bad0,
                COUNT(*) FILTER(WHERE {uncovered}) no_host,
                COUNT(*) FILTER(WHERE recent AND unmatched) missing,
                SUM(amount) FILTER(WHERE recent AND unmatched) unlinked
            FROM selected
            GROUP BY metric, GROUPING SETS ((), (shop), (product){host_group})),
        ranked AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY metric,dimension,(this_value IS NULL OR base_value IS NULL)
                ORDER BY IF(metric='refundAmount',1,-1)*(this_value-base_value) DESC NULLS LAST,
                         ABS(COALESCE(this_value,base_value)) DESC,member_name) pos
            FROM grouped WHERE dimension='全部' OR this_value IS NOT NULL OR base_value IS NOT NULL)
        SELECT * FROM ranked WHERE pos<=4 ORDER BY metric,dimension,base_value IS NULL OR this_value IS NULL,pos
    """, [*args, start - timedelta(days=days), start, end]).fetchall()
    totals, detail = {}, {}
    for metric, dimension, name, current, prior, d1, d0, bad1, bad0, no_host, missed, unlinked, _ in rows:
        pair = dict(current=apparel._number(current), prior=apparel._number(prior))
        if dimension == "全部":
            totals[metric] = dict(**pair, currentDays=d1, priorDays=d0, rejected=bad1, priorRejected=bad0,
                                  noHost=no_host, unmatched=missed, unlinked=apparel._number(unlinked))
        else:
            if dimension == "主播" and name:
                label, _, hid = name.rpartition(" · ")
                name = label + " · 尾号" + hid[-4:]
            detail.setdefault(metric, []).append(dict(**pair, dimension=dimension, name=name or "未归属"))
    return totals, detail


def _cards(report, totals, detail, labels, invalid, source):
    cards = []
    for metric, (label, unit) in labels.items():
        x = totals.get(metric, {})
        now = report["metrics"].get(metric)
        before = report["previous"]["metrics"].get(metric)
        days = report["review"]["days"]
        clean = now is not None and not invalid.get(metric) and not x.get("rejected") and x.get("currentDays") == days
        comparable = bool(clean and before is not None and not x.get("priorRejected") and x.get("priorDays") == days)
        diff = float(Decimal(str(now))-Decimal(str(before))) if comparable else None
        adverse = comparable and (diff > 0 if metric == "refundAmount" else diff < 0)
        cards.append(dict(**x, key=metric, label=label, unit=unit, value=now, previous=before,
                          comparable=comparable, clean=clean, adverse=adverse, delta=diff,
                          invalidDates=invalid.get(metric, 0), items=detail.get(metric, [])))
    report["decision"] = dict(source=source, cards=cards)


def apparel_brief(db, report, sources, start, end):
    sql = f"""{sources}, {apparel._SALES},
        transactions AS (
            SELECT sold_on event_day, shop_id shop, sku_id product, amount net, 0 refunded, qty units
            FROM sales WHERE completed
            UNION ALL
            SELECT returned_on,shop_id,sku_id,-amount,amount,-qty FROM refunds),
        events AS (
            SELECT event_day,shop,product,metric,amount,FALSE unmatched
            FROM transactions UNPIVOT (amount FOR metric IN (net AS netSalesAmount,
                refunded AS refundAmount, units AS netSalesQty)))"""
    totals, detail = _aggregate(db, sql, (), start, end, report["review"]["days"], hosts=False)
    report["review"]["partial"] = any(
        0 < totals.get("netSalesAmount", {}).get(field, 0) < report["review"]["days"]
        for field in ("currentDays", "priorDays"))
    report["review"]["partialCurrent"] = (
        totals.get("netSalesAmount", {}).get("currentDays", 0) < report["review"]["days"])
    units = report["definition"]["units"]
    _cards(report, totals, detail, {
        "netSalesAmount": ("净销售额", units.get("currency")), "refundAmount": ("退款额", units.get("currency")),
        "netSalesQty": ("净销量", units.get("unit"))}, {}, "apparel")


def _day(role):
    return trade.optional_date(trade.DATES[role])


def _event_time(role):
    # A date-only export has no clock evidence. Do not assume midnight.
    value = f"TRIM({trade.q(trade.DATES[role])})"
    return f"CASE WHEN contains({value}, ':') THEN {apparel.shanghai_timestamp_sql(value)} END"


def _platform_events(db, t, bindings):
    aliases, args = history.aliases(db, bindings["orders"], bindings["funds"])
    hosts = trade.host_sources(db, t["orders"], t["funds"], dates=(
        f""", {_day('orders')} business_day, {_event_time('orders')} submitted_at,
            {trade._key('商家编码')} sku""", ", NULL::DATE business_day"))
    matched = f"""l.business_day<=s.event_day AND {trade._compatible('s','l')}
        AND (l.submitted_at IS NULL OR s.applied_at IS NULL OR l.submitted_at<=s.applied_at)"""
    # Keep only equality keys in the join. A date/nullable SKU predicate in
    # the ON clause can force a quadratic join. valid_line guarantees at most
    # one candidate, so checking compatibility after lookup is equivalent.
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
            LEFT JOIN confirmed c USING(shop,hid) LEFT JOIN observed a USING(shop,hid)),
        orders_checked AS (
            SELECT *, shop IS NOT NULL AND line_id IS NOT NULL AND copies=1 valid_line,
                CASE WHEN presenter IS NOT NULL THEN shop || ' / ' || presenter || ' · ' || hid END host
            FROM labelled),
        applications AS (
            SELECT {trade._flow_keys('sales')}, {trade._key('商家编码')} sku,
                   {_day('sales')} event_day, {_event_time('sales')} applied_at,
                   {trade._fen('退商品金额（元）')} fen,
                   contains("售后状态",'退款成功') success, NULLIF(TRIM("售后状态"),'') status
            FROM {t['sales']}),
        checked AS (
            SELECT *, COUNT(*) OVER (PARTITION BY shop,ticket) copies FROM applications),
        events AS (
            SELECT business_day event_day, shop, product, host, 'orderLines' metric,
                   IF(valid_line,1,NULL)::DECIMAL(24,2) amount,FALSE unmatched FROM orders_checked
            UNION ALL
            SELECT s.event_day,s.shop,s.product,
                   IF({matched},l.host,NULL),'refundAmount',
                   CASE WHEN s.shop IS NULL OR s.ticket IS NULL OR s.copies<>1 OR s.status IS NULL THEN NULL
                        WHEN NOT s.success THEN 0 WHEN s.fen>=0 THEN s.fen*0.01 END,
                   s.success AND s.ticket IS NOT NULL AND s.copies=1 AND s.shop IS NOT NULL AND s.fen>=0
                       AND NOT COALESCE({matched},FALSE)
            FROM checked s LEFT JOIN (SELECT * FROM orders_checked WHERE valid_line) l
            USING(shop,line_id,parent_id,product))""", args


def build_platform(db, bindings, mode, check_canceled):
    t = tables(db, bindings)
    if mode not in ("latest", "last7", "yesterday"):
        raise ValueError("请选择最近订单日、昨天或近七天")
    today = apparel._shanghai_today(db)
    yesterday = today - timedelta(days=1)
    counts, invalid, latest, empty = {}, {}, {}, {}
    for role, key in (("orders", "orderLines"), ("sales", "refundAmount")):
        check_canceled()
        # Imported separator rows may carry a shop tag. Require every business
        # field (including the raw date) to be blank before waiving a date gap.
        fields = [*trade.NEEDED[role].split(), trade.DATES[role]]
        blank = " AND ".join(f"COALESCE(TRIM({trade.q(f)}),'')=''" for f in fields if f != "店铺标记")
        counts[role], undated, latest[role], empty[role] = db.execute(f"""
            SELECT COUNT(*),COUNT(*)-COUNT(d),MAX(d) FILTER(WHERE d<=?),
                   COUNT(*) FILTER(WHERE d IS NULL AND is_blank)
            FROM (SELECT {_day(role)} AS d, ({blank}) AS is_blank FROM {t[role]})""", [yesterday]).fetchone()
        invalid[key] = undated - empty[role]
    end = latest["orders"] if mode == "latest" else yesterday
    if not end or end < date(1, 1, 14):
        raise ValueError("缺少已结束的订单提交日，请核对日期或改选昨天")
    days = 7 if mode == "last7" else 1
    start = end - timedelta(days=days-1)
    check_canceled()
    counts["funds"], invalid_funds = db.execute(f"""
        SELECT COUNT(*),COUNT(*)-COUNT({trade._fen('动账金额')}) FROM {t['funds']}""").fetchone()
    check_canceled()
    source, args = _platform_events(db, t, bindings)
    totals, detail = _aggregate(db, source, args, start, end, days, hosts=True)
    labels = {"orderLines": ("提交子订单", "单"), "refundAmount": ("成功退款商品额", "元")}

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
    result["decision"].update(empty=empty, invalidFunds=invalid_funds, latest={k: str(v) if v else None for k,v in latest.items()})
    return result

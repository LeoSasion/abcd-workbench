"""Read-only settlement review. Each amount is counted at its source grain, in fen."""
from collections import Counter
import trade_history_store as store
from apparel_metrics import _DATE_BOUNDS, shanghai_day_sql, shanghai_timestamp_sql
from bi_metadata import get_table_modules
from calculated_fields import has_talent_map_table
from import_merge_review import MISSING_ID_SQL, shop_fields
from import_update_batch import pending_updates
from sqlite_helpers import quote_identifier as q, table_columns
from workspace_schema import TALENT_MAP_TABLE

LINK = (("店铺标记", "店铺标记"), ("售后编号", "售后单号"), ("订单号", "订单号"),
        ("子订单号", "商品单号"), ("商品ID", "商品ID"))
NEEDED = {
    "orders": "店铺标记 主订单编号 子订单编号 商品ID 商家编码 达人ID 达人昵称",
    "sales": "店铺标记 售后单号 订单号 商品单号 商品ID 商家编码 售后状态 退商品金额（元）",
    "funds": "店铺标记 售后编号 订单号 子订单号 商品ID 动账方向 动账金额 达人ID 达人名称",
}
# Use the final status in both daily and full reviews. A substring also
# matches negations and provisional states such as “退款成功待确认”.
REFUND_SUCCESS_SQL = """regexp_matches(TRIM("售后状态"), '(^|[，,；;：:、|])[[:space:]]*退款成功$')"""


def _tables(db, selection):
    if not isinstance(selection, dict) or set(selection) != set(NEEDED):
        raise ValueError("请选择订单、售后和资金表")
    return review_tables(db, selection, NEEDED)


def review_tables(db, selection, required):
    """Validate only the roles selected by a trusted review mode."""
    valid = {m["tableKey"] for m in get_table_modules(db)} - {TALENT_MAP_TABLE}
    if (any(not isinstance(t, str) or t not in valid for t in selection.values())
            or len(set(selection.values())) != len(selection)):
        raise ValueError("请为每项选择本工作区内不同的业务表")
    columns = {kind: table_columns(db, table) for kind, table in selection.items()}
    for kind, fields in columns.items():
        missing = set(required[kind].split()) - set(fields)
        if shop_fields(fields)[0]:
            missing.discard("店铺标记")
        if missing:
            raise ValueError("所选原表缺少 " + "、".join(sorted(missing)))
    return shop_sources(selection, columns)


def _key(column):
    # Keep identifiers as text. Do not turn missing codes into a common join key.
    value = f'TRIM({q(column)})'
    return f"CASE WHEN {value} NOT IN {MISSING_ID_SQL} THEN {value} END"


def identity_fields(columns):
    """Canonical headers for the raw values behind an internal shop key."""
    ids, _, platforms, platform_id = shop_fields(columns)
    platform = ["平台编号" if platform_id else "平台名称"] if platforms else []
    return [*platform, "店铺编号" if ids else "店铺标记"]


def history_fields(db, selection):
    orders, sales = (identity_fields(table_columns(db, selection[k])) for k in ("orders", "sales"))
    return orders if orders == sales else []


def paused_sections(db, selection):
    """The full review and subsequent evidence requests share the daily batch boundary."""
    pending = {item["tableKey"] for item in pending_updates(db, selection)}
    if not pending:
        return {}
    names = {"orders": "订单", "sales": "售后", "funds": "资金"}
    missing = {k for k, table in selection.items() if table in pending}
    # Historical supplements also depend on fund dates. With no such pool
    # the current order/refund match can still be checked independently.
    needs = {"settlements": ("sales", "funds"), "hosts": ("orders", "funds"),
             "history": tuple(names), "refunds": ("orders", "sales")}
    if "funds" in missing and store.pool(db, selection["orders"])[1]:
        needs["refunds"] = needs["history"]
    return {section: "、".join(names[k] for k in keys if k in missing) + "更新未齐，请先核对原导入任务"
            for section, keys in needs.items() if missing.intersection(keys)}


def _agreed(fields):
    # No coalescing a missing identifier with a label, or choosing one
    # conflicting column by its physical position in the import.
    if not fields:
        return "NULL::VARCHAR"
    first, *rest = map(_key, fields)
    if not rest:
        return first
    return "CASE WHEN " + " AND ".join(f"({first})=({v})" for v in rest) + f" THEN {first} END"


def shop_sources(selection, columns):
    """Scope all joins, history, aliases and review dimensions to the same identity.

    Missing or contradictory IDs retain otherwise valid transaction amounts.
    A NULL shop cannot match another NULL, nor can a marker match an ID.
    """
    sources = {}
    for role, table in selection.items():
        ids, _, platforms, platform_id = shop_fields(columns[role])
        tagged = "店铺标记" in columns[role]
        marker = _key("店铺标记") if tagged else "NULL::VARCHAR"
        shop = _agreed(ids) if ids else marker
        platform = _agreed(platforms)
        parts = ""
        if role == "sales":
            # The downloadable workbook needs the original text components.
            # Never use a formatted key as a human-entered store marker.
            parts = f"[{platform + ',' if platforms else ''}{shop}] AS __shop_parts, "
        if platforms:
            label = ("平台编号" if platform_id else "平台名称") + ("与店号" if ids else "与标记")
            shop = (f"CASE WHEN ({platform}) IS NOT NULL AND ({shop}) IS NOT NULL "
                    f"THEN '{label} ' || to_json([{platform},{shop}])::VARCHAR END")
        elif ids:
            shop = f"'店铺编号 · ' || ({shop})"
        else:
            # Reserve the numbered and platform namespaces even for a legacy
            # marker that happens to look like one of the generated keys.
            shop = (f"CASE WHEN regexp_matches({marker}, '^(店铺编号 · |平台(编号|名称)与(店号|标记) |标记 · )') "
                    f"THEN '标记 · ' || ({marker}) ELSE {marker} END")
        columns_sql = '* EXCLUDE ("店铺标记")' if tagged else '*'
        keep = "TRUE" if ids or platforms else f"({marker}) IS NOT NULL"
        sources[role] = (f'(SELECT {shop} AS "店铺标记", {keep} AS __keep_shop_fact, '
                         f'{parts}{columns_sql} FROM {q(table)})')
    return sources


def settlement_link(left, right):
    """The persisted relationship must use the same keys as the verified hit count."""
    ids, _, platforms, is_id = shop_fields(left)
    other, _, scopes, other_id = shop_fields(right)
    if is_id != other_id or (not ids and "店铺标记" not in left.intersection(right)):
        return ()
    fields = []
    for a, b in ((ids, other), (platforms, scopes)):
        if len(a) != len(b) or len(a) > 1:
            return ()
        fields.extend(zip(a, b))
    return (*fields, *(LINK[1:] if ids else LINK))


def _fen(column):
    value = f'TRIM("{column}")'
    return (f"CASE WHEN regexp_full_match({value}, '[+-]?[0-9]+([.][0-9]{{1,2}}0*)?') "
            f"THEN CAST(TRY_CAST({value} AS DECIMAL(22,2))*100 AS HUGEINT) END")


def _order_keys():
    return f"""{_key('店铺标记')} shop, {_key('主订单编号')} parent_id,
            {_key('子订单编号')} line_id, {_key('商品ID')} product"""


def _flow_keys(kind):
    number, line = ("售后单号", "商品单号") if kind == "sales" else ("售后编号", "子订单号")
    return f"""{_key('店铺标记')} shop, {_key(number)} ticket, {_key('订单号')} parent_id,
            {_key(line)} line_id, {_key('商品ID')} product"""


def _ledger(rows):
    result = [dict(reason=r[0], rows=int(r[1]), fen=int(r[2]), invalid=int(r[3])) for r in rows]
    return dict(groups=result, rows=sum(r["rows"] for r in result), fen=sum(r["fen"] for r in result),
                invalid=sum(r["invalid"] for r in result))


def _history_index(sql):
    # A native parent always takes precedence, even when only part of it is present.
    # A child used by another native parent cannot identify a historical order.
    return f"""historical AS (
        SELECT h.* FROM ({sql}) h ANTI JOIN o USING(shop,line_id)
        QUALIFY COUNT(*) OVER (PARTITION BY h.shop,h.line_id)=1)"""


def _compatible(left, right):
    return f"({left}.sku IS NULL OR {right}.sku IS NULL OR {left}.sku={right}.sku)"


def event_time(field):
    # A date-only export has no clock evidence. Do not assume midnight.
    if not field:
        return "NULL::TIMESTAMP"
    value = f"TRIM({q(field)})"
    return f"CASE WHEN contains({value}, ':') THEN {shanghai_timestamp_sql(value)} END"


def _successful_refunds(sales, date_column=None, *, parts=False):
    # A second status for the same ticket must prevent both assignment and
    # supplementation. QUALIFY checks success after counting all statuses.
    return f"""SELECT *, COUNT(*) OVER (PARTITION BY shop,ticket) copies
        FROM (SELECT {_flow_keys('sales')}, {_key('商家编码')} sku,
                     {_fen('退商品金额（元）')} amount, {optional_date(date_column)} applied,
                     {event_time(date_column)} applied_at, {"__shop_parts," if parts else ""}
                     {REFUND_SUCCESS_SQL} success FROM {sales}) tickets
        QUALIFY success"""


def refunds(db, orders, sales, *, dates=None, same_scope=True):
    # Aggregate both indexes BEFORE joining. A second candidate cannot multiply a refund.
    submitted, applied = ((dates or {}).get(k) for k in ("orders", "sales"))
    rows = db.execute(f"""
        WITH o AS (SELECT {_order_keys()}, {_key('商家编码')} sku, {optional_date(submitted)} placed,
                         {event_time(submitted)} submitted_at FROM {orders}),
        by_sku AS (SELECT shop, parent_id, product, sku, COUNT(*) n, MIN(line_id) only_line,
                          MIN(placed) placed, MIN(submitted_at) submitted_at
                   FROM o GROUP BY ALL),
        by_line AS (SELECT shop, line_id, COUNT(*) n, MIN(parent_id) parent_id, MIN(product) product,
                           MIN(sku) sku, MIN(placed) placed, MIN(submitted_at) submitted_at
                    FROM o WHERE line_id IS NOT NULL GROUP BY ALL),
        parents AS (SELECT DISTINCT shop, parent_id FROM o),
        numbered AS ({_successful_refunds(sales, applied)}),
        scoped AS (
          SELECT s.amount, CASE
            WHEN s.shop IS NULL OR s.parent_id IS NULL OR s.product IS NULL THEN 'missing'
            WHEN s.ticket IS NULL THEN 'noTicket'
            WHEN s.copies > 1 THEN 'duplicate'
            WHEN NOT {same_scope} THEN 'scope'
            WHEN p.parent_id IS NULL THEN 'noParent'
            WHEN b.n>1 THEN 'ambiguous'
            WHEN (a.n=1 AND a.only_line<>s.line_id) OR (b.n=1 AND
                (b.parent_id IS DISTINCT FROM s.parent_id OR b.product IS DISTINCT FROM s.product)) THEN 'conflict'
            WHEN b.n=1 AND NOT {_compatible('s','b')} THEN 'sku'
            WHEN IF(a.n=1,a.placed,b.placed)>s.applied OR
                 IF(a.n=1,a.submitted_at,b.submitted_at)>s.applied_at THEN 'late'
            WHEN a.n=1 THEN 'primary'
            WHEN b.n=1 THEN IF(a.n>1,'resolved','line')
            WHEN a.n>1 THEN 'ambiguous'
            ELSE 'noItem' END AS reason
          FROM numbered s
          LEFT JOIN parents p USING(shop,parent_id)
          LEFT JOIN by_sku a USING(shop,parent_id,product,sku)
          LEFT JOIN by_line b ON b.shop=s.shop AND b.line_id=COALESCE(s.line_id,IF(a.n=1,a.only_line,NULL)))
        SELECT reason,COUNT(*),COALESCE(SUM(amount),0),COUNT(*)-COUNT(amount)
        FROM scoped GROUP BY reason ORDER BY reason
    """).fetchall()
    ledger = _ledger(rows)
    for key, reasons in (("assigned", {"primary","line","resolved"}), ("additional", {"line","resolved"})):
        ledger[key] = sum(r["fen"] for r in ledger["groups"] if r["reason"] in reasons)
    ledger["historical"] = 0
    ledger["unassigned"] = ledger["fen"] - ledger["assigned"]
    return ledger

def settlement_hits(db, funds, sales):
    """Validate the proposed join against unique tickets in the selected store."""
    tables = dict(funds=funds, sales=sales)
    t = shop_sources(tables, {k: table_columns(db, v) for k, v in tables.items()})
    return db.execute(f"""
        WITH f AS (SELECT {_flow_keys("funds")} FROM {t["funds"]}),
        s AS (SELECT {_flow_keys("sales")} FROM {t["sales"]}),
        unique_sales AS (SELECT * FROM s QUALIFY COUNT(*) OVER (PARTITION BY shop,ticket)=1)
        SELECT COUNT(*) FROM f JOIN unique_sales USING(shop,ticket,parent_id,line_id,product)
    """).fetchone()[0]


def settlements(db, funds, sales, *, with_scene=False):
    scene = """starts_with(TRIM("动账场景"),'退款')""" if with_scene else "FALSE"
    # Multiple money movements may reference one ticket. Count its refund only once.
    rows = db.execute(f"""
        WITH s AS (SELECT {_flow_keys('sales')}, {REFUND_SUCCESS_SQL} success,
                   {_fen('退商品金额（元）')} amount FROM {sales}),
        tickets AS (
            SELECT shop,ticket, COUNT(*) copies, MIN(parent_id) parent_id, MIN(line_id) line_id,
                   MIN(product) product, MIN(CASE WHEN success THEN amount ELSE 0 END) refund,
                   COUNT(*) FILTER (WHERE success AND amount IS NULL) invalid
            FROM s GROUP BY shop,ticket),
        f AS (SELECT {_flow_keys('funds')}, {scene} refund_scene, CASE TRIM("动账方向")
              WHEN '出账' THEN -ABS({_fen('动账金额')}) WHEN '入账' THEN ABS({_fen('动账金额')})
              ELSE {_fen('动账金额')} END amount FROM {funds}),
        scoped AS (
            SELECT f.shop,f.ticket,f.amount,f.refund_scene,t.refund,t.invalid, CASE
              WHEN f.ticket IS NULL THEN 'noTicket'
              WHEN f.shop IS NULL OR f.parent_id IS NULL OR f.product IS NULL OR f.line_id IS NULL THEN 'missing'
              WHEN t.ticket IS NULL AND f.ticket IN (f.parent_id, f.line_id) THEN 'orderCode'
              WHEN t.ticket IS NULL THEN 'notFound'
              WHEN t.copies>1 THEN 'duplicate'
              WHEN t.parent_id=f.parent_id AND t.product=f.product AND t.line_id=f.line_id THEN 'exact'
              ELSE 'conflict' END reason
            FROM f LEFT JOIN tickets t USING(shop,ticket)),
        per_ticket AS (
            SELECT reason,shop,ticket, COUNT(*) n, SUM(amount) net, COUNT(*)-COUNT(amount) bad,
                   COUNT(*) FILTER (WHERE refund_scene) refund_lines,
                   MIN(refund) refund, MIN(invalid) invalid
            FROM scoped GROUP BY reason,shop,ticket)
        SELECT reason,SUM(n),COALESCE(SUM(net),0),SUM(bad),COUNT(*),COUNT(*) FILTER(WHERE n>1),
               COALESCE(SUM(refund),0),COALESCE(SUM(invalid),0),SUM(refund_lines)
        FROM per_ticket GROUP BY reason ORDER BY reason
    """).fetchall()
    ledger = _ledger(rows)
    exact = next((r for r in rows if r[0] == 'exact'), None)
    if with_scene:
        ledger["refundFlows"] = dict(rows=sum(int(r[8]) for r in rows), matched=int(exact[8]) if exact else 0)
    ledger.update(matched=int(exact[1]) if exact else 0, tickets=int(exact[4]) if exact else 0,
                  multiple=int(exact[5]) if exact else 0, refund=int(exact[6]) if exact else 0,
                  badRefund=int(exact[7]) if exact else 0)
    return ledger


NAME_SIGNATURE = "sha256(to_json(list(DISTINCT nick ORDER BY nick)))"


def host_sources(db, orders, funds, *, dates=("", "")):
    """Common shop/ID evidence for both coverage and manual decisions."""
    # The maintained dictionary wins. Never write a guessed nickname to the dictionary.
    mapping = (f'SELECT TRIM("达人ID") hid, TRIM("达人昵称") nick FROM "{TALENT_MAP_TABLE}"'
               if has_talent_map_table(db) else
               'SELECT NULL::VARCHAR hid, NULL::VARCHAR nick WHERE FALSE')
    return f"""o AS (SELECT {_order_keys()}, NULLIF(TRIM("达人ID"),'') hid, TRIM("达人昵称") nick{dates[0]} FROM {orders}),
        f AS (SELECT {_flow_keys('funds')}, NULLIF(TRIM("达人ID"),'') hid, TRIM("达人名称") nick{dates[1]} FROM {funds}),
        lines AS (
            SELECT shop,parent_id,line_id,product,MIN(hid) hid FROM o
            GROUP BY shop,parent_id,line_id,product HAVING COUNT(*)=1),
        known AS (SELECT hid,MIN(nick) nick FROM ({mapping}) a WHERE nick<>'' GROUP BY hid HAVING COUNT(*)=1),
        origins AS (
            SELECT shop,hid,nick,'orders' origin{',business_day' if dates[0] else ''} FROM o
            UNION ALL SELECT shop,hid,nick,'funds'{',business_day' if dates[1] else ''} FROM f),
        usable AS (SELECT * FROM origins
            WHERE nick NOT IN ('','-','--','0','/','未知','无') AND hid IS NOT NULL
        ),
        observed AS (
            SELECT shop,hid,MIN(nick) nick,COUNT(DISTINCT nick) variants
            FROM usable GROUP BY shop,hid)"""


def hosts(db, orders, funds, *, aliases=(store.EMPTY_ALIASES, ())):
    rows = db.execute(f"""
        WITH {host_sources(db, orders, funds)},
        decisions AS ({aliases[0]}),
        verified AS (
            SELECT d.shop,d.hid,d.chosen FROM decisions d JOIN usable USING(shop,hid)
            GROUP BY d.shop,d.hid,d.chosen,d.signature
            HAVING {NAME_SIGNATURE}=d.signature),
        raw AS (
            SELECT 'orders' origin,shop,hid,hid original_id FROM o
            UNION ALL
            SELECT 'funds',f.shop,COALESCE(f.hid,l.hid),f.hid
            FROM f LEFT JOIN lines l USING(shop,parent_id,line_id,product)),
        classified AS (
            SELECT r.origin,r.shop,r.hid, COALESCE(k.nick,d.chosen,CASE WHEN a.variants=1 THEN a.nick END) display_name,
            CASE WHEN r.hid IS NULL OR r.hid IN ('-','--','/') THEN 'noID'
                 WHEN r.hid='0' THEN CASE WHEN k.nick IS NULL THEN 'noID'
                     WHEN r.original_id IS NULL THEN 'orderZero' ELSE 'zero' END
                 WHEN k.nick IS NOT NULL THEN CASE WHEN r.original_id IS NULL THEN 'orderMap' ELSE 'mapped' END
                 WHEN d.chosen IS NOT NULL THEN CASE WHEN r.original_id IS NULL THEN 'orderAlias' ELSE 'alias' END
                 WHEN a.variants=1 THEN CASE WHEN r.original_id IS NULL THEN 'orderRaw' ELSE 'observed' END
                 WHEN a.variants>1 THEN 'conflict' ELSE 'unnamed' END reason
            FROM raw r LEFT JOIN known k ON k.hid=r.hid
            LEFT JOIN observed a ON a.hid=r.hid AND a.shop=r.shop
            LEFT JOIN verified d ON d.hid=r.hid AND d.shop=r.shop)
        , grouped AS (
            SELECT origin,reason,shop,hid,display_name,COUNT(*) n FROM classified GROUP BY ALL),
        counts AS (
            SELECT origin,reason,SUM(n) n FROM grouped GROUP BY origin,reason),
        names AS (
            SELECT origin,shop,hid,display_name,SUM(n) n,
              SUM(n) FILTER(WHERE reason IN ('orderMap','orderRaw','orderAlias')) via_order,
              CASE WHEN BOOL_OR(reason IN ('mapped','orderMap')) THEN '映射'
                   WHEN BOOL_OR(reason IN ('alias','orderAlias')) THEN '别名' ELSE '原表' END kind
            FROM grouped WHERE reason IN ('mapped','orderMap','observed','orderRaw','alias','orderAlias')
            GROUP BY origin,shop,hid,display_name),
        top_names AS (
            SELECT *, COUNT(*) OVER(PARTITION BY origin) total,
              ROW_NUMBER() OVER(PARTITION BY origin ORDER BY n DESC,shop,hid) rank_no FROM names)
        SELECT origin,reason,n,NULL,NULL,NULL,NULL,NULL,NULL,NULL FROM counts
        UNION ALL SELECT origin,'leader',n,shop,RIGHT(hid,4),display_name,via_order,kind,total,rank_no
        FROM top_names WHERE rank_no <= 10 ORDER BY 1,10
    """, aliases[1]).fetchall()
    data = {}
    for source in ('orders','funds'):
        counts = Counter()
        leaders = []
        total = 0
        for origin, reason, n, shop, suffix, label, via, kind, groups, _ in rows:
            if origin != source:
                continue
            if reason != 'leader':
                counts[reason] = int(n)
            else:
                total = groups
                leaders.append(dict(shop=shop or '未标记',suffix=suffix,name=label,
                                    rows=int(n),viaOrder=int(via or 0),kind=kind))
        base = counts["mapped"] + counts["zero"]
        extra = counts["orderMap"] + counts["orderRaw"] + counts["observed"]
        extra += counts["orderZero"] + counts["alias"] + counts["orderAlias"]
        data[source] = dict(counts=dict(counts), rows=sum(counts.values()), base=base, added=extra,
                            named=base+extra, people=base+extra-counts["zero"]-counts["orderZero"],
                            groups=total, leaders=leaders)
    return data


DATES = {"orders": "订单提交时间", "sales": "售后申请时间", "funds": "下单时间"}


def optional_date(field):
    if not field:
        return 'NULL::DATE'
    value = shanghai_day_sql(f'TRIM({q(field)})')
    return f"CASE WHEN {value} {_DATE_BOUNDS} THEN {value} END"


def gap_sources(orders, sales, funds, dates, pool, *, same_scope=True, export=False):
    # Same grain and exclusion order as refunds. Preserve an unknown date as unknown.
    return f"""o AS (
            SELECT {_order_keys()}, {optional_date(dates.get('orders'))} placed FROM {orders}),
        {_history_index(pool[0])},
        spans AS (SELECT shop,MIN(placed) first_day, MAX(placed) last_day FROM o GROUP BY shop),
        numbered AS ({_successful_refunds(sales, dates.get('sales'), parts=export)}),
        missing AS (SELECT * FROM numbered ANTI JOIN o USING(shop,parent_id)
                   WHERE {same_scope} AND copies=1 AND shop IS NOT NULL AND ticket IS NOT NULL
                     AND parent_id IS NOT NULL AND product IS NOT NULL),
        f AS (SELECT {_flow_keys('funds')},{optional_date(dates.get('funds'))} day_hint FROM {funds}),
        clues AS (SELECT shop,parent_id,line_id,product,MIN(day_hint) day_hint
                  FROM f SEMI JOIN missing USING(shop,parent_id,line_id,product)
                  GROUP BY shop,parent_id,line_id,product HAVING MIN(day_hint)=MAX(day_hint)),
        evidence AS (
            SELECT m.*,day_hint,first_day,last_day,
                CASE WHEN {_compatible("m","h")} AND (h.placed IS NULL OR
                    ((m.applied IS NULL OR h.placed<=m.applied) AND (day_hint IS NULL OR h.placed=day_hint)))
                    AND (h.submitted_at IS NULL OR m.applied_at IS NULL OR h.submitted_at<=m.applied_at)
                    THEN h.batch END batch
            FROM missing m LEFT JOIN historical h USING(shop,parent_id,line_id,product)
            LEFT JOIN clues USING(shop,parent_id,line_id,product) LEFT JOIN spans USING(shop)),
        unmatched AS (SELECT * FROM evidence WHERE batch IS NULL)"""


def missing_orders(db, orders, sales, funds, *, pool, dates, ledger):
    # Split just the original missing-parent bucket. Counts, invalid rows and every
    # fen must reconcile before the historical share can enter assigned refunds.
    rows = db.execute(f"""
        WITH {gap_sources(orders, sales, funds, dates, pool)}
        SELECT COALESCE(strftime(applied,'%Y-%m'),'日期缺失') AS month_name,
               COUNT(*),COALESCE(SUM(amount),0), COUNT(*)-COUNT(amount),
               COUNT(*) FILTER(WHERE day_hint<first_day OR day_hint>last_day),
               COUNT(day_hint), MIN(day_hint), MAX(day_hint),MIN(first_day), MAX(last_day),
               COALESCE(SUM(amount) FILTER(WHERE day_hint<first_day OR day_hint>last_day),0),
               COUNT(*) FILTER(WHERE day_hint IS NULL AND applied<first_day),
               COALESCE(SUM(amount) FILTER(WHERE day_hint IS NULL AND applied<first_day),0),
               batch IS NOT NULL AS recovered
        FROM evidence GROUP BY month_name,recovered ORDER BY month_name
    """, pool[1]).fetchall()
    absent = next(g for g in ledger["groups"] if g["reason"] == "noParent")
    recovered = {"reason": "history"}
    for i, key in enumerate(("rows", "fen", "invalid"), 1):
        if sum(r[i] for r in rows) != absent[key]:
            raise ValueError("缺单分月统计与退款总额不一致")
        recovered[key] = sum(int(r[i]) for r in rows if r[-1])
        absent[key] -= recovered[key]
    if recovered["rows"]:
        if not absent["rows"]:
            ledger["groups"].remove(absent)
        ledger["groups"].append(recovered)
        ledger["historical"] = recovered["fen"]
        ledger["assigned"] += recovered["fen"]
        ledger["unassigned"] -= recovered["fen"]
    return [dict(month=r[0],rows=r[1],fen=int(r[2]),invalid=r[3],outside=r[4],dated=r[5],
                 dates=[str(v) if v else "" for v in r[6:10]],outsideFen=int(r[10]),
                 early=r[11],earlyFen=int(r[12])) for r in rows if not r[-1]]


def review(db, selection, op):
    t = _tables(db, selection)
    fields = history_fields(db, selection)
    paused = paused_sections(db, selection)
    dates = {k: v for k, v in DATES.items() if v in table_columns(db, selection[k])}
    pool = store.pool(db, selection["orders"])
    aliases = store.aliases(db, selection["orders"], selection["funds"])

    def step(percent, message, fn, *keys, **options):
        op.check_canceled()
        op.progress("querying", percent, message)
        return fn(db, *(t[key] for key in keys), **options)
    result = dict(shopFields=fields, paused=paused)
    if "settlements" not in paused:
        result["settlements"] = step(5, "按售后单核对资金流水", settlements, "funds", "sales",
                                     with_scene="动账场景" in table_columns(db, selection["funds"]))
    if "refunds" not in paused:
        result["refunds"] = step(35, "核对原口径与子订单补充归因", refunds, "orders", "sales",
                                 dates=dates, same_scope=bool(fields))
    if "hosts" not in paused:
        result["hosts"] = step(70, "复核主播映射和名称冲突", hosts, "orders", "funds", aliases=aliases)
    if ("history" not in paused and (pool[1] or dates)
            and any(g["reason"] == "noParent" for g in result["refunds"]["groups"])):
        result["missing"] = step(90, "按申请月份核对缺单和历史订单", missing_orders,
            "orders", "sales", "funds", pool=pool, dates=dates, ledger=result["refunds"])
    return result

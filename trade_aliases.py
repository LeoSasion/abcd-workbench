"""Resolve only attested nickname conflicts for the same shop and nonzero creator ID."""
from sqlite_helpers import table_columns
from trade_evidence import PAGE, filters
import trade_history_store as store
import trade_reconciliation as trade


def _query(db, selection, tables, options, *, target=None):
    page, search, month, priority = filters(options)
    if month or priority:
        raise ValueError("主播列表只支持搜索和分页")
    dates = []
    for key in ("orders", "funds"):
        column = trade.DATES[key] if trade.DATES[key] in table_columns(db, selection[key]) else ""
        dates.append("," + trade.optional_date(column) + " business_day")
    source = trade.host_sources(db, tables["orders"], tables["funds"], dates=dates)
    decisions, args = store.aliases(db, selection["orders"], selection["funds"])
    condition = "TRUE"
    if target:
        condition = "shop=? AND hid=?"
        args += target
    elif search:
        condition = """(contains(shop,?) OR contains(hid,?) OR contains(chosen,?) OR
            (shop,hid) IN (SELECT (shop,hid) FROM usable WHERE contains(nick,?)))"""
        args += (search,)*4
    rows = db.execute(f"""WITH {source},
        decisions AS ({decisions}),
        conflicted AS (
            SELECT shop,hid,d.chosen,d.signature former_sig,k.nick official
            FROM observed a FULL JOIN decisions d USING(shop,hid)
            LEFT JOIN known k USING(hid)
            WHERE shop IS NOT NULL AND hid NOT IN ('0','-','--','/')
            AND ((a.variants>1 AND k.nick IS NULL) OR d.chosen IS NOT NULL)),
        signatures AS (
            SELECT shop,hid,{trade.NAME_SIGNATURE} signature FROM usable
            SEMI JOIN conflicted USING(shop,hid) GROUP BY shop,hid),
        candidates AS (SELECT * FROM conflicted LEFT JOIN signatures USING(shop,hid)),
        selected AS (
            SELECT *,COUNT(*) OVER () total FROM candidates WHERE {condition}
            ORDER BY CASE WHEN chosen IS NULL OR former_sig IS DISTINCT FROM signature THEN 0 ELSE 1 END,shop,hid
            LIMIT {PAGE} OFFSET {(page-1)*PAGE}),
        breakdown AS (
            SELECT shop,hid,nick,COUNT(*) FILTER(WHERE origin='orders') orders,
                   COUNT(*) FILTER(WHERE origin='funds') funds,MIN(business_day) since,MAX(business_day) latest
            FROM usable SEMI JOIN selected USING(shop,hid) GROUP BY shop,hid,nick),
        involved AS (
            SELECT shop,hid,'orders' origin FROM o UNION ALL
            SELECT f.shop,COALESCE(f.hid,l.hid),'funds' FROM f LEFT JOIN lines l USING(shop,parent_id,line_id,product)),
        coverage AS (
            SELECT shop,hid,COUNT(*) FILTER(WHERE origin='orders') order_rows,
                   COUNT(*) FILTER(WHERE origin='funds') fund_rows
            FROM involved SEMI JOIN selected USING(shop,hid) GROUP BY shop,hid)
        SELECT shop,hid,chosen,signature,former_sig,official,total,order_rows,fund_rows,
               b.nick,b.orders,b.funds,b.since,b.latest
        FROM selected LEFT JOIN coverage USING(shop,hid) LEFT JOIN breakdown b USING(shop,hid)
        ORDER BY CASE WHEN chosen IS NULL OR former_sig IS DISTINCT FROM signature THEN 0 ELSE 1 END,
                 shop,hid,b.latest DESC NULLS LAST,b.nick""", args).fetchall()
    result = {}
    for r in rows:
        shop, hid, chosen, signature, former_sig, official = r[:6]
        entry = result.setdefault((shop,hid), dict(shop=shop, hid=hid, chosen=chosen or "",
            active=bool(chosen and signature==former_sig and not official), official=official or "",
            orders=r[7] or 0, funds=r[8] or 0, names=[]))
        if r[9]:
            entry["names"].append(dict(name=r[9], orders=r[10], funds=r[11],
                 first=str(r[12] or ""), last=str(r[13] or "")))
    data = dict(page=page, pageSize=PAGE, total=rows[0][6] if rows else 0, items=list(result.values()))
    return data, rows[0][3] if rows else None


def candidates(db, selection, tables, options):
    return _query(db, selection, tables, options)[0]


def plan(db, selection, tables, intent):
    shop, hid, name = (intent[k] for k in ("shop", "hid", "name"))
    data, signature = _query(db, selection, tables, {}, target=(shop, hid))
    if not data["items"]:
        raise ValueError("该主播没有待核别名，请刷新后重试")
    entry = data["items"][0]
    if name:
        if entry["official"] or len(entry["names"]) < 2 or name not in {x["name"] for x in entry["names"]}:
            raise ValueError("只能选择同店同 ID 的实际原名，已维护映射优先")
        if entry["active"] and entry["chosen"] == name:
            raise ValueError("该名称已经生效")
    elif not entry["chosen"]:
        raise ValueError("未找到需要撤销的别名")
    keys = (*store.scope(db), selection["orders"], selection["funds"], shop, hid)

    def save():
        store.ensure_aliases(db)
        if name:
            db.execute(f"""INSERT INTO "{store.ALIASES}" VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(user_key,workspace_key,orders_key,funds_key,shop,hid) DO UPDATE
                SET chosen=excluded.chosen,signature=excluded.signature""", (*keys, name, signature))
        else:
            db.execute(f'DELETE FROM "{store.ALIASES}" WHERE {store.ALIAS_BOUND} AND shop=? AND hid=?', keys)

    return dict(alias=entry, name=name, canApply=True), signature, save

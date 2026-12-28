"""On-demand missing-order evidence. No business data is written to disk by export."""
from decimal import Decimal
from io import BytesIO
from itertools import chain
import re
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

import trade_history_store as store
import trade_reconciliation as trade
from sqlite_helpers import table_columns

PAGE = 12
MAX_EXPORT = 100000
PRIORITIES = {"outside": "下单日期超出订单期", "early": "订单期前已申请", "unknown": "其余待查"}


def gap_query(db, selection, tables, *, export=False):
    dates = {k: v for k, v in trade.DATES.items() if v in table_columns(db, selection[k])}
    pool = store.pool(db, selection["orders"])
    return trade.gap_sources(**tables, dates=dates, pool=pool,
                             same_scope=bool(trade.history_fields(db, selection)), export=export), pool[1]


def filters(options):
    if not isinstance(options, dict) or set(options) - {"page", "search", "priority", "month"}:
        raise ValueError("清单筛选条件无效")
    page = options.get("page", 1)
    search, month, priority = (options.get(k, "") for k in ("search", "month", "priority"))
    if (type(page) is not int or not 1 <= page <= 10000000
            or not all(isinstance(v, str) and len(v) <= 200 for v in (search, month, priority))
            or (priority and priority not in PRIORITIES)
            or (month and not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])|日期缺失", month))):
        raise ValueError("页码、搜索词、申请月份或线索类型无效")
    return page, search.strip(), month, priority


def gap_report(db, selection, tables, options, op, *, export=False):
    page, search, month, priority = filters(options)
    fields = trade.history_fields(db, selection)
    if not fields:
        raise ValueError("订单与售后的平台或店铺识别字段不一致，请先核对原表")
    sql, args = gap_query(db, selection, tables, export=export)
    pred = ["TRUE"]
    if search:
        pred.append("(contains(shop, ?) OR contains(parent_id, ?))")
        args += (search, search)
    if month:
        pred.append("COALESCE(strftime(applied,'%Y-%m'),'日期缺失')=?")
        args += (month,)
    if priority:
        pred.append("priority=?")
        args += (priority,)
    base = f"""WITH {sql}, labeled AS (
        SELECT *,CASE WHEN day_hint<first_day OR day_hint>last_day THEN 'outside'
                      WHEN day_hint IS NULL AND applied<first_day THEN 'early'
                      ELSE 'unknown' END priority FROM unmatched),
        filtered AS (SELECT * FROM labeled WHERE {' AND '.join(pred)})"""
    if export:
        rows = db.execute(f"""{base}
            SELECT __shop_parts,parent_id,line_id,product,sku,ticket,amount,applied,day_hint,priority
            FROM filtered ORDER BY shop,parent_id,line_id,ticket LIMIT {MAX_EXPORT+1}""", args)
        return workbook(rows, op, fields)
    rows = db.execute(f"""{base},
        parents AS (
            SELECT shop,parent_id,COUNT(*) n,COALESCE(SUM(amount),0) fen,COUNT(*)-COUNT(amount) invalid,
                   MIN(applied) since,MAX(applied) until_day,MIN(day_hint) first_hint,MAX(day_hint) last_hint,
                   COUNT(*) FILTER (WHERE priority='outside') outside_count,
                   COUNT(*) FILTER (WHERE priority='early') early_count,COUNT(*)-COUNT(line_id) no_line
            FROM filtered GROUP BY shop,parent_id),
        totals AS (SELECT COUNT(*) orders,COALESCE(SUM(n),0) refunds,COALESCE(SUM(fen),0) amount,
                   COALESCE(SUM(invalid),0) bad,COALESCE(SUM(no_line),0) incomplete FROM parents),
        ranked AS (SELECT * FROM parents ORDER BY outside_count DESC,early_count DESC,fen DESC,shop,parent_id
                   LIMIT {PAGE} OFFSET {(page-1)*PAGE})
        SELECT * FROM totals LEFT JOIN ranked ON TRUE
        ORDER BY outside_count DESC,early_count DESC,fen DESC,shop,parent_id""", args).fetchall()
    items = [dict(shop=r[5], parent=r[6], rows=r[7], fen=int(r[8]), invalid=r[9],
                  dates=[str(v) if v else "" for v in r[10:14]], outside=r[14], early=r[15], noLine=r[16])
             for r in rows if r[5] is not None]
    total, n, fen, bad, incomplete = rows[0][:5]
    return dict(page=page, pageSize=PAGE, orders=total, rows=int(n), fen=int(fen), invalid=int(bad),
                noLine=int(incomplete), items=items)


def _money(fen):
    if fen is None:
        return ""
    return Decimal(fen).scaleb(-2)


def _cell(column, i, value):
    # Inline strings preserve leading zeroes and long IDs, and never evaluate formulas.
    address = f"{chr(65+column)}{i}"
    text = str(value) if value is not None else ""
    if isinstance(value, (int, Decimal)) and len(text.strip("-").replace(".", "")) <= 15:
        return f'<c r="{address}" t="n"><v>{text}</v></c>'
    if len(text) > 32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text):
        raise ValueError("编号含有 Excel 无法无损保存的字符或超长文本，请先核查原表")
    text = escape(re.sub(r"_(?=x[\da-fA-F]{4}_)", "_x005F_", text)).replace("\r", "&#13;")
    return f'<c r="{address}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


_SCHEMA = "http://schemas.openxmlformats.org"
_SHEET = _SCHEMA + "/spreadsheetml/2006/main"
_DOC = _SCHEMA + "/officeDocument/2006/relationships"
_REL = _SCHEMA + "/package/2006/relationships"
_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def _sheet(archive, index, headers, items, op):
    with archive.open(f"xl/worksheets/sheet{index}.xml", "w") as sheet:
        sheet.write((f'<worksheet xmlns="{_SHEET}"><sheetViews><sheetView workbookViewId="0">'
                     '<pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
                     '<sheetFormatPr defaultColWidth="24" defaultRowHeight="16"/><sheetData>').encode())
        i = 1
        for row in chain((headers,), items):
            if i % 512 == 0:
                op.check_canceled()
            if i > MAX_EXPORT+1:
                raise ValueError("导出超过 10 万笔，请按店铺、申请月份或线索类型分批导出")
            cells = "".join(_cell(c, i, v) for c, v in enumerate(row))
            sheet.write(f'<row r="{i}">{cells}</row>'.encode())
            i += 1
        last = chr(64+len(headers))
        sheet.write(f'</sheetData><autoFilter ref="A1:{last}{i-1}"/></worksheet>'.encode())


def workbook(rows, op, fields):
    """A two-sheet OOXML file without an extra server runtime dependency."""
    counts = {}

    def details():
        for shop, parent, line, product, sku, ticket, amount, applied, hint, priority in rows:
            stats = counts.setdefault((*shop, parent), [0, 0, 0])
            stats[0] += 1
            stats[1] += amount or 0
            stats[2] += int(amount is None)
            yield *shop, parent, line, product, sku, ticket, _money(amount), applied, hint, PRIORITIES[priority]

    content = BytesIO()
    with ZipFile(content, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr("[Content_Types].xml", f"""<Types xmlns="{_SCHEMA}/package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            <Override PartName="/xl/workbook.xml" ContentType="{_MIME}.sheet.main+xml"/>
            <Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_MIME}.worksheet+xml"/>
            <Override PartName="/xl/worksheets/sheet2.xml" ContentType="{_MIME}.worksheet+xml"/></Types>""")
        archive.writestr("_rels/.rels", f"""<Relationships xmlns="{_REL}">
            <Relationship Id="rId1" Type="{_DOC}/officeDocument" Target="xl/workbook.xml"/></Relationships>""")
        archive.writestr("xl/workbook.xml", f"""<workbook xmlns="{_SHEET}" xmlns:r="{_DOC}"><sheets>
            <sheet name="待补主单" sheetId="1" r:id="rId1"/>
            <sheet name="退款明细" sheetId="2" r:id="rId2"/></sheets></workbook>""")
        archive.writestr("xl/_rels/workbook.xml.rels", f"""<Relationships xmlns="{_REL}">
            <Relationship Id="rId1" Type="{_DOC}/worksheet" Target="worksheets/sheet1.xml"/>
            <Relationship Id="rId2" Type="{_DOC}/worksheet" Target="worksheets/sheet2.xml"/></Relationships>""")
        _sheet(archive, 2, fields + "订单号 商品单号 商品ID 商家编码 售后单号 退款金额（元） 售后申请日期 资金下单日期 线索".split(), details(), op)
        if not counts:
            raise ValueError("当前筛选下没有待补订单")
        parents = ((*key, n, _money(fen), bad) for key, (n, fen, bad) in counts.items())
        _sheet(archive, 1, fields + "主订单编号 退款笔数 有效退款合计（元） 金额无效笔数".split(), parents, op)
    return content.getvalue()

"""Preview and commit minimal order evidence, with no write to any imported table."""
import uuid

from grouped_import import BatchImportEngine
from import_dashboard_data import stage_uploaded_table
from import_job_runtime import (IMPORT_EXECUTION_JOB_TABLE, assert_first_import_batch_job_allowed,
                                get_upload, mark_upload_consumed, verified_upload_staging_source)
from sqlite_helpers import quote_identifier as q, table_exists
import trade_evidence as evidence
import trade_history_store as store
import trade_reconciliation as trade


def _load(db, root, upload_token, op):
    scope = store.scope(db)
    u = get_upload(db, upload_token, *scope, project_root=root)
    if u["status"] != "ready" or u["claimedJobKey"] or db.execute(
            f'SELECT 1 FROM {q(IMPORT_EXECUTION_JOB_TABLE)} WHERE "用户工作区键"=? AND '
            '"沙盒工作区键"=? AND "上传令牌"=? LIMIT 1', (*scope, upload_token)).fetchone():
        raise ValueError("上传文件已被使用，请重新选择")
    if u["suffix"] not in (".csv", ".xlsx"):
        raise ValueError("请使用 CSV 或 XLSX 原始订单文件")
    stage = "__abcd_import_stage_" + uuid.uuid4().hex[:24]
    op.progress("parsing", 10, "核对上传文件和订单字段")
    with verified_upload_staging_source(u, project_root=root) as (path, _):
        data = stage_uploaded_table(db, stage, u["filename"], path,
            import_engine=BatchImportEngine(), allowed_root=path.parent)
    fields = set(data["headers"])
    missing = {"店铺标记", "主订单编号", "子订单编号", "商品ID"} - fields
    if trade.shop_fields(fields)[0]:
        missing.discard("店铺标记")
    if missing:
        raise ValueError("请使用原始订单文件，缺少 " + "、".join(sorted(missing)))
    if "售后单号" in fields and "退款金额（元）" in fields:
        raise ValueError("退款清单不能代替原始订单，请上传平台导出的订单文件")
    return u, stage, fields


def _classify(db, stage, fields, selection, tables, current):
    stage = trade.shop_sources({"history": stage}, {"history": fields})["history"]
    sku = trade._key("商家编码") if "商家编码" in fields else "NULL::VARCHAR"
    date_text = """NULLIF(TRIM("订单提交时间"),'')""" if "订单提交时间" in fields else "NULL::VARCHAR"
    pool, args = store.pool(db, selection["orders"])
    output = q("history_decisions_" + uuid.uuid4().hex)
    db.execute(f"""CREATE TEMP TABLE {output} AS
        WITH raw AS (
            SELECT "__row_no" pos,{trade._order_keys()},{sku} sku,{date_text} day_text FROM {stage}),
        parsed AS (
            SELECT *,{trade.optional_date("day_text")} placed,{trade.event_time("day_text")} submitted_at,
                regexp_full_match(parent_id,'[0-9]+([.][0-9]+)?[eE][+-]?[0-9]+|[0-9]+[.]0+')
                OR regexp_full_match(line_id,'[0-9]+([.][0-9]+)?[eE][+-]?[0-9]+|[0-9]+[.]0+')
                OR regexp_full_match(product,'[0-9]+([.][0-9]+)?[eE][+-]?[0-9]+|[0-9]+[.]0+') lossy
            FROM raw),
        ranked AS (
            SELECT *, ROW_NUMBER() OVER(PARTITION BY shop,line_id ORDER BY pos) rn,
                COUNT(DISTINCT (parent_id,product,sku,placed,submitted_at)) OVER(PARTITION BY shop,line_id) versions
            FROM parsed),
        o AS (SELECT {trade._order_keys()} FROM {tables['orders']}),
        native AS (SELECT DISTINCT shop,parent_id FROM o),
        children AS (SELECT DISTINCT shop,line_id FROM o),
        active AS ({pool}),
        need AS (
            SELECT shop,parent_id,line_id,product,COUNT(DISTINCT sku) skus,MIN(sku) sku,
                   MIN(applied) applied,MIN(applied_at) applied_at,MIN(day_hint) hint
            FROM {current} WHERE batch IS NULL GROUP BY shop,parent_id,line_id,product),
        wanted AS (SELECT DISTINCT shop,line_id FROM need)
        SELECT i.pos,i.shop,i.parent_id,i.line_id,i.product,i.sku,i.placed,i.submitted_at,
            CASE WHEN i.shop IS NULL OR i.parent_id IS NULL OR i.line_id IS NULL OR i.product IS NULL
                    OR i.lossy OR (i.placed IS NULL AND i.day_text IS NOT NULL) THEN 'invalid'
                 WHEN i.versions>1 THEN 'versions'
                 WHEN i.rn>1 THEN 'duplicate'
                 WHEN n.parent_id IS NOT NULL THEN 'native'
                 WHEN c.line_id IS NOT NULL THEN 'child'
                 WHEN a.line_id IS NOT NULL THEN CASE
                     WHEN i.parent_id=a.parent_id AND i.product=a.product AND {trade._compatible("i","a")}
                         AND (i.placed IS NULL OR a.placed IS NULL OR i.placed=a.placed)
                         AND (i.submitted_at IS NULL OR a.submitted_at IS NULL OR i.submitted_at=a.submitted_at) THEN 'existing'
                     ELSE 'stored' END
                 WHEN w.line_id IS NULL THEN 'unrelated'
                 WHEN g.line_id IS NULL THEN 'identity'
                 WHEN g.skus>1 OR NOT {trade._compatible("i","g")} THEN 'sku'
                 WHEN i.placed>g.applied OR i.placed<>g.hint OR i.submitted_at>g.applied_at THEN 'date'
                 ELSE 'add' END reason
        FROM ranked i LEFT JOIN native n USING(shop,parent_id)
        LEFT JOIN children c USING(shop,line_id)
        LEFT JOIN active a USING(shop,line_id)
        LEFT JOIN wanted w ON w.shop=i.shop AND w.line_id=i.line_id
        LEFT JOIN need g ON g.shop=i.shop AND g.line_id=i.line_id
                        AND g.parent_id=i.parent_id AND g.product=i.product""", args)
    return output


def _metrics(db, current, matched, params=()):
    row = db.execute(f"""WITH scope AS (SELECT *,{matched} affected FROM {current} e)
        SELECT COUNT(*) FILTER(WHERE batch IS NULL),COALESCE(SUM(amount) FILTER(WHERE batch IS NULL),0),
            COUNT(*) FILTER(WHERE affected),COALESCE(SUM(amount) FILTER(WHERE affected),0),
            COUNT(*) FILTER(WHERE affected AND amount IS NULL),
            sha256(string_agg(sha256(to_json(s)),'' ORDER BY shop,ticket))
        FROM scope s""", params).fetchone()
    return dict(beforeRows=row[0], beforeFen=int(row[1]), rows=row[2], fen=int(row[3]), invalid=row[4]), row[5]


def records(db, selection, tables, options):
    """Search an active index, including rows superseded by a later native order."""
    page, search, month, priority = evidence.filters(options)
    if month or priority:
        raise ValueError("历史订单仅支持搜索和分页")
    pool, keys = store.pool(db, selection["orders"])
    if not keys:
        return dict(page=page, pageSize=evidence.PAGE, total=0, items=[])
    query, args = evidence.gap_query(db, selection, tables)
    rows = db.execute(f"""WITH {query}, active AS ({pool}), matches AS (
            SELECT batch,shop,line_id,COUNT(*) n,COALESCE(SUM(amount),0) fen,
                   COUNT(*)-COUNT(amount) invalid FROM evidence WHERE batch IS NOT NULL GROUP BY ALL),
        scoped AS (
            SELECT *,COUNT(*) OVER () total FROM active
            WHERE contains(shop,?) OR contains(parent_id,?) OR contains(line_id,?) OR starts_with(batch,?)
            ORDER BY shop,parent_id,line_id LIMIT {evidence.PAGE} OFFSET {(page-1)*evidence.PAGE}),
        native AS (SELECT DISTINCT shop,parent_id FROM o SEMI JOIN scoped USING(shop,parent_id))
        SELECT s.shop,s.parent_id,s.line_id,s.product,s.sku,
               COALESCE(s.submitted_at::VARCHAR,s.placed::VARCHAR),s.batch,s.total,
               m.n,m.fen,m.invalid,n.parent_id IS NOT NULL
        FROM scoped s LEFT JOIN matches m USING(batch,shop,line_id)
        LEFT JOIN native n USING(shop,parent_id) ORDER BY s.shop,s.parent_id,s.line_id""",
        (*args,*keys,search,search,search,search)).fetchall()
    return dict(page=page,pageSize=evidence.PAGE,total=rows[0][7] if rows else 0,
        items=[dict(shop=r[0],parent=r[1],line=r[2],product=r[3],sku=r[4] or "",date=str(r[5] or ""),
                    batch=r[6],rows=r[8] or 0,fen=int(r[9] or 0),invalid=r[10] or 0,native=r[11]) for r in rows])


def batches(db, selection, tables, options):
    page, search, month, priority = evidence.filters(options)
    if search or month or priority:
        raise ValueError("批次仅支持分页查看")
    if not table_exists(db, store.BATCHES):
        return dict(page=page, pageSize=evidence.PAGE, total=0, items=[])
    query, args = evidence.gap_query(db, selection, tables)
    rows = db.execute(f"""WITH {query}, hits AS (
            SELECT batch,COUNT(*) n,COALESCE(SUM(amount),0) fen FROM evidence
            WHERE batch IS NOT NULL GROUP BY batch),
        scoped AS (SELECT *,COUNT(*) OVER () total FROM "{store.BATCHES}" WHERE {store.BOUND})
        SELECT batch,filename,added,active,created_at,COALESCE(n,0),COALESCE(fen,0),total
        FROM scoped LEFT JOIN hits USING(batch) ORDER BY created_at DESC,batch
        LIMIT {evidence.PAGE} OFFSET {(page-1)*evidence.PAGE}""",
        (*args, *store.scope(db), selection["orders"])).fetchall()
    return dict(page=page, pageSize=evidence.PAGE, total=rows[0][7] if rows else 0,
                items=[dict(batch=r[0], filename=r[1], added=r[2], active=r[3],
                       created=str(r[4])[:19], rows=r[5], fen=int(r[6])) for r in rows])


def _retire(db, selection, current, batch):
    keys = (*store.scope(db), selection["orders"], batch)
    if not table_exists(db, store.BATCHES):
        raise ValueError("未找到历史批次")
    row = db.execute(f'SELECT filename,added FROM "{store.BATCHES}" WHERE {store.BOUND} AND batch=? AND active',
                     keys).fetchone()
    if not row:
        raise ValueError("该批次不存在或已经停用")
    impact, stamp = _metrics(db, current, "e.batch=?", (batch,))
    impact.update(filename=row[0], counts={"retire": row[1]}, examples=[], canApply=True)

    def save():
        db.execute(f'UPDATE "{store.BATCHES}" SET active=FALSE WHERE {store.BOUND} AND batch=? AND active', keys)

    return impact, stamp, save


def plan(db, root, selection, tables, intent, op):
    adding = intent["action"] == "supplement"
    if adding:
        required = trade.history_fields(db, selection)
        if not required:
            raise ValueError("订单与售后的平台或店铺识别字段不一致，请先核对原表")
        upload, stage, fields = _load(db, root, intent["uploadToken"], op)
        if trade.identity_fields(fields) != required:
            raise ValueError("补录文件与原表的店铺识别方式不同，请按模板提供" + "、".join(required))
    op.check_canceled()
    op.progress("querying", 35, "检查同店主单、子单与历史批次")
    current = q("trade_evidence_" + uuid.uuid4().hex)
    query, args = evidence.gap_query(db, selection, tables)
    db.execute(f"CREATE TEMP TABLE {current} AS WITH {query} SELECT * FROM evidence", args)
    if not adding:
        return _retire(db, selection, current, intent["batch"])
    op.check_canceled()
    decisions = _classify(db, stage, fields, selection, tables, current)
    counts = dict(tuple(r) for r in db.execute(f"SELECT reason,COUNT(*) FROM {decisions} GROUP BY reason"))
    conflict = sum(counts.pop(k,0) for k in ("versions","child","stored","identity","sku","date"))
    if conflict:
        counts["conflict"] = conflict
    examples = [dict(row=r[0], shop=r[1], parent=r[2], line=r[3], reason=r[4]) for r in db.execute(
        f"""SELECT pos,shop,parent_id,line_id,reason FROM {decisions}
            WHERE reason NOT IN ('add','duplicate','native','existing','unrelated') ORDER BY pos LIMIT 5""")]
    impact, stamp = _metrics(db, current, f"""e.batch IS NULL AND EXISTS (
        SELECT 1 FROM {decisions} d WHERE d.reason='add' AND d.shop=e.shop AND d.parent_id=e.parent_id
            AND d.line_id=e.line_id AND d.product=e.product AND {trade._compatible('d','e')})""")
    impact.update(filename=upload["filename"], counts=counts, examples=examples, canApply=bool(counts.get("add")))
    admitted = db.execute(f"""SELECT sha256(string_agg(sha256(to_json(d)),'' ORDER BY pos))
        FROM {decisions} d WHERE reason='add'""").fetchone()[0]

    def save():
        scope = store.scope(db)
        assert_first_import_batch_job_allowed(db, dict(userWorkspaceKey=scope[0], workspaceKey=scope[1]))
        store.ensure_history(db)
        keys = (*scope, selection["orders"], uuid.uuid4().hex)
        db.execute(f"""INSERT INTO "{store.BATCHES}"
            (user_key,workspace_key,orders_key,batch,filename,file_digest,added) VALUES (?,?,?,?,?,?,?)""",
            (*keys, upload["filename"], upload["sha256"], counts["add"]))
        db.execute(f"""INSERT INTO "{store.LINES}" (user_key,workspace_key,orders_key,batch,shop,parent_id,
            line_id,product,sku,placed,submitted_at)
            SELECT ?,?,?,?,shop,parent_id,line_id,product,sku,placed,submitted_at
            FROM {decisions} WHERE reason='add'""", keys)
        mark_upload_consumed(db, upload["uploadToken"], *scope)

    return impact, [stamp, admitted, upload["sha256"]], save

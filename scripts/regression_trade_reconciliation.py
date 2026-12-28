"""Synthetic review with repeated movements, ambiguous names and same IDs in other shops."""
from datetime import date
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import business_templates as bt
import apparel_followup as followup
import trade_reconciliation as trade
import decision_review as decision
import review_evidence as evidence
from scripts.lib.regression_fixtures import create_fixture_table
from scripts.lib.review_identity_checks import check_identity
from storage_engine import WorkspaceStorageDescriptor
from workspace_bootstrap import create_empty_workspace_database
from workspace_database import workspace_database


def fixture(db):
    rows = {
        "orders": [
            ["A","001","11","P","G","5","甲"], ["B","001","11","P","G","5","乙"],
            ["A","002","12","P","G","6","丙"], ["A","002","13","P","G","7","丁"],
            ["A","003","14","P","Y","8","戊"], ["A","004","15","P","Y","8","己"]],
        "sales": [
            ["A","S1","001","11","P","G","退款成功","12.35"],
            ["A","S2","001","11","P","","退款成功","3"],
            ["A","S3","002","13","P","G","退款成功","1.10"],
            ["B","S4","002","13","P","G","退款成功","10"],
            ["A","S5","001","99","P","G","退款成功","9"],
            ["A","S6","001","11","P","G","退款成功","8"],
            ["A","S6","001","11","P","G","退款成功","8"],
            ["A","S7","006","20","P","X","已取消","8"]],
        "funds": [
            ["A","S1","001","11","P","出账","12.35","",""],
            ["A","S1","001","11","P","入账","1","5","甲"],
            ["B","S1","001","11","P","入账","2","5","乙"],
            ["A","","002","13","P","入账","3","0",""],
            ["A","S5","001","11","P","出账","1.004","",""]]}
    dates = {"orders":"订单提交时间","sales":"售后申请时间","funds":"下单时间"}
    for key,values in rows.items():
        for v in values:
            v.append("2025-12-20" if key=="funds" else "2026-01-01")
    for record,scene in zip(rows["funds"],["退款-退货","货款","退款-分账","退货",""]):
        record.append(scene)
    return {kind:create_fixture_table(db,kind+".csv",fields,
        [dict(zip(fields, row)) for row in rows[kind]])["tableKey"]
        for kind,need in trade.NEEDED.items() for fields in [need.split()+[dates[kind]]+(["动账场景"] if kind=="funds" else [])]}


def daily_fixture(db):
    from apparel_metrics import _shanghai_today
    from datetime import timedelta
    tables = fixture(db)
    today = _shanghai_today(db)
    dates = [str(today - timedelta(days=n)) for n in (1, 2, 3)]
    for role, cases in (("orders", "WHEN id<=2 THEN ? WHEN id<=5 THEN ? ELSE ?"),
                        ("sales", "WHEN id<=3 THEN ? WHEN id<=5 THEN ? ELSE ?")):
        db.execute(f'UPDATE {trade.q(tables[role])} SET "{trade.DATES[role]}"=CASE {cases} END', dates)
    # The follow-up and method preview require the same shop on all three days.
    db.execute(f"""UPDATE {trade.q(tables['orders'])}
                   SET "店铺标记"='A',"子订单编号"='21',"达人ID"='9' WHERE id=2""")
    db.execute(f"""UPDATE {trade.q(tables['sales'])} SET "店铺标记"='A' WHERE id=4""")
    # A separator carrying only the shop tag must not block all refund trends.
    db.execute(f"""INSERT INTO {trade.q(tables['sales'])} ("店铺标记","售后状态") VALUES ('A',' ')""")
    return tables


def rejects(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("expected rejection")


def check_decision_coverage(db, selection):
    orders, sales = (trade.q(selection[k]) for k in ("orders", "sales"))
    db.execute(f"""INSERT INTO {orders} ("店铺标记","子订单编号","订单提交时间")
                   SELECT shop, shop || day || i, day FROM range(10) t(i) CROSS JOIN
                   (VALUES ('A','2026-02-01'),('B','2026-02-01'),('A','2026-02-02')) t2(shop,day)""")
    db.execute(f"""INSERT INTO {sales} ("店铺标记","售后单号","售后申请时间","售后状态","退商品金额（元）")
                   VALUES ('A','prior','2026-02-01','同意退款，退款成功','10'),
                          ('A','today','2026-02-02','已取消','20')""")

    def review():
        with patch.object(decision.apparel, "_shanghai_today", return_value=date(2026, 2, 3)):
            report = decision.build_platform(db, selection, "yesterday", lambda: None)
        return report, *report["decision"]["cards"]

    report, order, refund = review()
    assert (order["previous"], order["value"], order["priorOnlyShops"], order["currentOnlyShops"]) == (20,10,1,0)
    assert any("仅前期有 1 家" in s for s in report["decision"]["issues"])
    assert not order["comparable"] and not order["clean"] and not order["adverse"] and order["delta"] is None
    assert not order["breakdown"] and all(not row.get("comparable") and row.get("delta") is None
                                           for row in order["items"])
    single = decision.build_platform(db, {"orders": selection["orders"]}, "latest", lambda: None)
    assert single["decision"]["cards"][0]["priorOnlyShops"] == 1
    assert single["decision"]["cards"][0]["delta"] is None
    assert refund["comparable"] and not refund["adverse"] and refund["value"] == 0 and refund["delta"] == -10
    assert [k for k, _, _ in followup.candidates(report)] == ["refundAmount"]
    base = dict(kind="refundAmount", shop="", days=1, recorded="2026-01-31", unit="元",
                base="10", clean=True, shopCoverageDigest=refund["shopCoverageDigest"])
    assert followup.compare(base, report)["outcome"] == "改善"

    # Match scope by identity, including shops outside the top-four detail rows.
    db.execute(f"""UPDATE {orders} SET "店铺标记"='C' || right("子订单编号", 1)
                   WHERE "订单提交时间"='2026-02-01' AND "店铺标记"='B'""")
    _, order, _ = review()
    assert order["priorOnlyShops"] == 10 and order["delta"] is None
    db.execute(f"""UPDATE {orders} SET "店铺标记"='A' WHERE "订单提交时间"='2026-02-01'""")
    db.execute(f"""UPDATE {sales} SET "店铺标记"='B' WHERE "售后单号"='today'""")
    report, order, refund = review()
    assert order["adverse"] and order["delta"] == -10
    assert refund["currentOnlyShops"] == refund["priorOnlyShops"] == 1 and refund["delta"] is None
    assert "来源覆盖" in followup.compare(base, report)["outcome"]
    db.execute(f"""UPDATE {sales} SET "店铺标记"='B' WHERE "售后单号"='prior'""")
    report, _, refund = review()
    assert refund["comparable"] and "登记时" in followup.compare(base, report)["outcome"]
    db.execute(f"""UPDATE {sales} SET "店铺标记"='A' WHERE "售后单号" IN ('today','prior')""")

    for text in ("处理中", "未退款成功", "退款成功待确认", "未知"):
        db.execute(f"""UPDATE {sales} SET "售后状态"=? WHERE "售后单号"='today'""", [text])
        report, order, refund = review()
        assert order["adverse"] and order["comparable"]
        assert refund["value"] == 0 and refund["pendingRefunds"] == 1 and not refund["priorPendingRefunds"]
        assert any("本期 1 笔、前期 0 笔售后未结束" in s for s in report["decision"]["issues"])
        assert not refund["comparable"] and not refund["clean"] and refund["delta"] is None
        assert not refund["breakdown"] and all(not row.get("clean") for row in refund["items"])
        assert "处理进度" in followup.compare(base, report)["outcome"]
        assert [k for k, _, _ in followup.candidates(report)] == ["orderLines"]
    db.execute(f"""INSERT INTO {sales} ("店铺标记","售后单号","售后申请时间","售后状态","退商品金额（元）")
                   VALUES ('A','confirmed','2026-02-02','退款成功','3.30')""")
    _, _, refund = review()
    assert refund["value"] == 3.3 and refund["pendingRefunds"] == 1 and refund["delta"] is None
    db.execute(f"""UPDATE {sales} SET "售后状态"='退款关闭' WHERE "售后单号"='today'""")
    db.execute(f"""UPDATE {sales} SET "售后状态"='处理中' WHERE "售后单号"='prior'""")
    report, _, refund = review()
    assert refund["priorPendingRefunds"] == 1 and refund["pendingRefunds"] == 0
    assert any("前期 1 笔售后未结束" in s for s in report["decision"]["issues"])
    assert refund["value"] == 3.3 and not refund["adverse"] and refund["delta"] is None
    assert not followup.compare(base, report)["comparable"]
    single = decision.build_platform(db, {"sales": selection["sales"]}, "latest", lambda: None)
    assert single["decision"]["cards"][0]["priorPendingRefunds"] == 1
    assert any("售后单 prior" in issue for issue in single["decision"]["issues"])
    db.rollback()


def check_questions(db):
    def source(name, columns, rows):
        fields = columns.split()
        return create_fixture_table(db, name + ".csv", fields, [dict(zip(fields, row)) for row in rows])["tableKey"]

    orders = source("订单样本", "店铺标记 子订单编号 订单提交时间 商品ID 主订单编号", [
        ("A", str(day), f"2026-03-{day:02}", "P", "001") for day in range(1, 15)])
    sales = source("售后样本", "店铺标记 售后单号 售后申请时间 售后状态 退商品金额（元） 商品ID 订单号 商品单号", [
        ("A", "S1", "2026-03-13", "退款成功", "6", "P", "001", "13"),
        ("A", "S2", "2026-03-14", "退款成功", "10", "P", "001", "14"),
        ("A", "S3", "2026-03-14", "退款成功", "2", "X", "001", "14")])

    def review(mode="latest", **bindings):
        with patch.object(decision.apparel, "_shanghai_today", return_value=date(2026, 3, 15)):
            return decision.build_platform(db, bindings, mode, lambda: None)

    order = review("last7", orders=orders)
    assert order["metrics"] == {"orderLines": 7} and order["rowCounts"] == {"orders": 14}
    card, = order["decision"]["cards"]
    assert card["comparable"] and card["delta"] == 0
    assert {i["dimension"] for i in card["items"]} == {"商品", "店铺", "日期"}
    trend = [i for i in card["items"] if i["dimension"] == "日期"]
    assert len(trend) == 7 and trend[0]["name"] == "2026-03-08 / 2026-03-01"
    assert all(i["current"] == i["prior"] == 1 for i in trend)
    assert all("objectKey" not in i for i in trend)
    assert card["breakdown"]["商品"]["comparableCount"] == 1
    db.execute(f"""UPDATE {trade.q(orders)} SET "订单提交时间"='2026-03-10' WHERE "子订单编号"='9'""")
    single, = review("last7", orders=orders)["decision"]["cards"]
    assert not single["comparable"] and not single["objectsComparable"]
    assert single["shopScope"] == dict(count=0, excluded=1, previous=None, current=None,
                                       change=0, rate=None, gap=0, observed=0)
    db.execute(f"""UPDATE {trade.q(orders)} SET "订单提交时间"='2026-03-09' WHERE "子订单编号"='9'""")
    db.execute(f"""UPDATE {trade.q(orders)} SET "店铺标记"='B' WHERE "子订单编号" IN ('1','9')""")
    varied, = review("last7", orders=orders)["decision"]["cards"]
    days = [i for i in varied["items"] if i["dimension"] == "日期"]
    assert not varied["comparable"] and [i["delta"] for i in days] == [None, None, 0, 0, 0, 0, 0]
    assert varied["shopScope"] == dict(count=0, excluded=2, previous=None, current=None,
                                       change=0, rate=None, gap=0, observed=0)
    assert varied["delta"] is None and not varied["clean"] and not varied["adverse"]
    assert next(i for i in varied["items"] if i["name"] == "P")["reason"] == "部分店铺日期覆盖不全"
    assert all(i["reason"] == "当日店铺范围不同" for i in days[:2])
    db.execute(f"""UPDATE {trade.q(orders)} SET "店铺标记"='A' WHERE "子订单编号" IN ('1','9')""")
    db.execute(f"""UPDATE {trade.q(orders)} SET "商品ID"='Q' WHERE "子订单编号"='1'""")
    weekly, = review("last7", orders=orders)["decision"]["cards"]
    partial = next(i for i in weekly["items"] if i["name"] == "P")
    assert weekly["comparable"] and not partial["comparable"] and partial["reason"] == "日期覆盖不全"
    assert partial["delta"] is None and weekly["breakdown"]["商品"]["comparableCount"] == 0
    # Product P alternates between fully covered shops. Its intermittent sales
    # in either shop are not a missing day for the shop's own order data.
    alternating = source("轮流成交", "店铺标记 子订单编号 订单提交时间 商品ID 主订单编号", [
        (shop, shop + str(day), f"2026-03-{day:02}", "P" if day % 2 == i else "Q", "002")
        for i, shop in enumerate(("A", "B")) for day in range(1, 15)])
    interleaved, = review("last7", orders=alternating)["decision"]["cards"]
    assert interleaved["comparable"] and interleaved["shopScope"]["count"] == 2
    assert next(i for i in interleaved["items"] if i["name"] == "P")["comparable"]
    after = review(sales=sales)
    assert after["metrics"] == {"refundAmount": 12} and after["previous"]["metrics"] == {"refundAmount": 6}
    assert after["decision"]["cards"][0]["delta"] == 6 and after["decision"]["cards"][0]["adverse"]
    assert after["decision"]["cards"][0]["breakdown"]["商品"] == dict(
        comparableCount=1, currentOnly=1, priorOnly=0, excluded=0, increases=4, decreases=0, remaining=0, gap=2)
    assert {i["name"] for i in after["decision"]["cards"][0]["items"] if i["dimension"] == "商品"} == {"P","X"}
    both = review(orders=orders, sales=sales)
    assert both["metrics"] == {"orderLines": 1, "refundAmount": 12}
    refund = both["decision"]["cards"][1]
    assert (refund["matched"], refund["unmatched"], refund["unlinked"]) == (1, 1, 2)
    assert any("售后单 S3" in text and "X" in text for text in both["decision"]["issues"])
    assert not any("主播" in text or "资金" in text for text in both["decision"]["issues"])
    pending = dict(tableKey=sales, jobKey="job-one", status="previewed")
    success = dict(tableKey=orders, jobKey="order", status="succeeded")
    unrelated = dict(tableKey=alternating, jobKey="other", status="failed")
    batch = dict(started=False, items=[success, pending, unrelated])
    bindings = dict(orders=orders, sales=sales)
    version = evidence.source_version(db, bindings, lambda: None)
    with patch("import_update_batch.update_batches", return_value=[batch]):
        assert evidence.source_version(db, bindings, lambda: None) == version
        assert review(**bindings)["decision"]["cards"][1]["delta"] == 6
        batch.update(started=True)
        assert evidence.source_version(db, bindings, lambda: None) != version
        for state in ("previewed", "failed", "cancelled", "unknown", "unplanned"):
            pending["status"] = state
            blocked = review(**bindings)
            order_card, refund_card = blocked["decision"]["cards"]
            assert order_card["comparable"] and order_card["clean"] and refund_card["value"] == 12
            assert not refund_card["comparable"] and refund_card["delta"] is None and refund_card["updatePause"]
            assert not refund_card["breakdown"] and not any(r["comparable"] for r in refund_card["items"])
            assert blocked["decision"]["pendingUpdates"] == [pending]
            assert not any(kind == "refundAmount" for kind, *_ in followup._baselines(blocked))
        pending["status"] = "succeeded"
        assert review(**bindings)["decision"]["cards"][1]["delta"] == 6
        assert evidence.source_version(db, bindings, lambda: None) == version
        # Refund amounts remain observable. An incomplete order file cannot
        # establish which refunds lack an order, even for the readiness panel.
        success["status"] = "failed"
        waiting = review("yesterday", **bindings)["decision"]
        assert waiting["matchingPaused"] and waiting["cards"][1]["delta"] == 6
        assert not {"matched", "unmatched", "unlinked", "unmatchedRef"}.intersection(waiting["cards"][1])
        success["status"] = "succeeded"
        assert review(**bindings)["decision"]["cards"][1]["unmatched"] == 1
    first = dict(tableKey=sales, jobKey="earlier", status="failed")
    second = dict(tableKey=sales, jobKey="later", status="unknown")
    with patch("import_update_batch.update_batches", return_value=[dict(started=True, items=[i]) for i in (first, second)]):
        assert review(**bindings)["decision"]["pendingUpdates"] == [first, second]
    for invalid in ({"orders": "outside"}, {"orders": sales}, {"orders": orders, "sales": orders},
                    {"funds": sales}, {"orders": orders, "funds": sales}):
        rejects(lambda: review(**invalid))

    for table, fields in ((orders, ["商品ID", "主订单编号"]), (sales, ["商品ID", "订单号", "商品单号"])):
        for field in fields:
            db.execute(f'ALTER TABLE {trade.q(table)} DROP COLUMN {trade.q(field)}')
    limited = review(orders=orders, sales=sales)
    assert limited["metrics"] == both["metrics"]
    assert all({row["dimension"] for row in card["items"]} == {"店铺", "日期"}
               for card in limited["decision"]["cards"])
    assert all(set(card["breakdown"]) == {"店铺"} for card in limited["decision"]["cards"])
    assert any("商品单号" in line for line in limited["decision"]["notes"])
    assert not any("匹配同店唯一原单" in line for line in limited["decision"]["notes"])
    db.execute(f'ALTER TABLE {trade.q(orders)} DROP COLUMN "子订单编号"')
    rejects(lambda: review(orders=orders))
    db.rollback()


def check_object_attribution(db, selection):
    orders = trade.q(selection["orders"])
    db.execute(f"""INSERT INTO {orders} ("店铺标记","子订单编号","订单提交时间","商品ID","达人ID","达人昵称")
        SELECT shop,day || hid || n,day,product,hid,'同名'
        FROM (VALUES ('A','P','10001234'),('A','Q','20001234'),('B','P','10001234')) a(shop,product,hid)
        CROSS JOIN (VALUES ('2026-04-01'),('2026-04-02')) d(day) CROSS JOIN range(2) t(n)""")

    def get(*keys):
        with patch.object(decision.apparel, "_shanghai_today", return_value=date(2026, 4, 3)):
            report = decision.build_platform(db, selection, "yesterday", lambda: None, tracked=keys)
        return report["decision"]["cards"][0]

    original = get()
    hosts = [row for row in original["items"] if row.get("objectType") == "host"]
    assert len({row["name"] for row in hosts}) == len({row["objectKey"] for row in hosts}) == 3
    assert all(row["comparable"] and "10001234" not in row["name"] for row in hosts)
    funds = dict(tableKey=selection["funds"], jobKey="pending", status="unknown")
    with patch("import_update_batch.update_batches", return_value=[dict(started=True, items=[funds])]):
        partial = get()
        assert partial["comparable"] and partial["hostPause"] and "主播" not in partial["breakdown"]
        assert "noHost" not in partial
        assert any(i["comparable"] for i in partial["items"] if i.get("objectType") == "product")
        assert not any(i["comparable"] for i in partial["items"] if i.get("objectType") == "host")
    shop = next(row for row in original["items"] if row["name"] == "A")
    assert shop["objectKey"] == decision.shop_object_key("A")
    db.execute(f"""UPDATE {orders} SET "达人ID"=NULL,"商品ID"=NULL
                   WHERE "店铺标记"='A' AND "子订单编号"='2026-04-01100012340'""")
    changed = get(*(row["objectKey"] for row in hosts))
    assert changed["comparable"] and changed["delta"] == 0
    assert changed["breakdown"]["商品"]["comparableCount"] == 0
    assert changed["breakdown"]["主播"]["comparableCount"] == 1
    assert changed["breakdown"]["店铺"]["comparableCount"] == 2
    assert len(changed["trackedItems"]) == 3
    for row in changed["trackedItems"]:
        assert row["comparable"] == row["clean"] == row["name"].startswith("B /")
        if not row["comparable"]:
            assert row["delta"] is None and "未归属" in row["reason"]
    assert all("objectKey" not in row for row in changed["items"] if row["name"] == "未归属")
    db.rollback()


def check_contributions(db):
    # Signed net sales, opposite refund direction and store swaps under a stable total shop set.
    source = """samples(shop,product,old_net,new_net,old_refund,new_refund) AS (VALUES
        ('A','P1',10,-30,10,50),('A','P2',10,-10,10,30),('A','P3',10,-5,10,25),
        ('A','P4',10,0,10,20),('A','P5',10,5,10,15),('A','P6',-10,5,30,15),
        ('A','swap',4,NULL,0,NULL),('B','swap',NULL,12,NULL,0),
        ('A','single',NULL,3,NULL,0),('B','prior',7,NULL,0,NULL)),
        paired AS (SELECT shop,product,DATE '2026-04-01' event_day,old_net net,old_refund refund FROM samples
                   UNION ALL SELECT shop,product,DATE '2026-04-02',new_net,new_refund FROM samples),
        events AS (SELECT shop,product,event_day,metric,amount,FALSE pending,FALSE unmatched,
                    FALSE has_link,NULL::VARCHAR object_ref FROM paired
                    UNPIVOT (amount FOR metric IN (net AS netSalesAmount,refund AS refundAmount)))"""
    day = date(2026, 4, 2)
    hidden = sha256(b"product:P5").hexdigest()
    totals, detail = decision._aggregate(db, source, (), day, day, 1, hosts=False, tracked=(hidden,))
    report = dict(metrics={"netSalesAmount": -20, "refundAmount": 155},
                  previous=dict(metrics={"netSalesAmount": 51, "refundAmount": 80}), review=dict(days=1))
    decision._cards(report, totals, detail, {k: (k, "元") for k in report["metrics"]}, {}, "apparel")
    net, refunds = report["decision"]["cards"]
    assert net["delta"] == -71 and refunds["delta"] == 75
    for card, movement, reverse, remaining, gap in ((net,-75,15,-15,4), (refunds,75,-15,15,0)):
        assert card["adverse"] and card["value"] == card["current"] and card["prior"] == card["previous"]
        parts = card["breakdown"]["商品"]
        assert parts == dict(comparableCount=6, currentOnly=1, priorOnly=1, excluded=1, remaining=remaining,
                             gap=gap, increases=max(movement, reverse), decreases=min(movement, reverse))
        assert movement + reverse + remaining + gap == card["delta"]
        ranked = [row for row in card["items"] if row["dimension"] == "商品" and row["comparable"]]
        assert [row["name"] for row in ranked] == ["P1", "P2", "P3", "P6"]
        assert next(row for row in card["items"] if row["name"] == "P6")["delta"] == reverse
        skipped = next(row for row in card["items"] if row["name"] == "swap")
        assert skipped["reason"] == "店铺范围不同" and not skipped["clean"] and skipped["delta"] is None
        assert all(row.get("objectKey") != hidden for row in card["items"])
        tracked, = card["trackedItems"]
        assert tracked["name"] == "P5" and tracked["comparable"] and tracked["objectKey"] == hidden


def check_review_evidence(db, bindings):
    """The same product under two shops and two same-named hosts in one shop."""
    actor = ("fixture", "viewer")
    orders, sales = (trade.q(bindings[k]) for k in ("orders", "sales"))
    db.execute(f'''ALTER TABLE {orders} ADD COLUMN "无关字段" VARCHAR DEFAULT '只留原表' ''')
    db.execute(f'''INSERT INTO {orders} ("店铺标记","主订单编号","子订单编号","商品ID","达人ID","达人昵称","订单提交时间")
        SELECT shop,'main',concat('line',i,shop,hid),'P',hid,'同名',DATE '2026-04-30' - i::INT
        FROM (VALUES ('A','10001234'),('B','10001234'),('A','20001234')) t(shop,hid)
        CROSS JOIN range(60) d(i)''')
    db.execute(f'''INSERT INTO {orders} ("店铺标记","子订单编号","商品ID","达人ID","达人昵称","订单提交时间")
        SELECT 'A', 'extra' || i, IF(i<25,'Q'||i,'P'), IF(i<27,'20001234','10001234'), '同名',
            IF(i<27,'2026-04-30','2026-04-29') FROM range(35) t(i)''')
    db.execute(f'''INSERT INTO {sales} ("店铺标记","售后单号","订单号","商品单号","商品ID","售后申请时间","售后状态","退商品金额（元）")
        VALUES ('A','R1','main','line0A10001234','P','2026-04-30','退款成功','8.30'),
               ('A','R2','main','line1A10001234','P','2026-04-29','退款成功','5.10')''')

    def capture():
        report = decision.build_platform(db, bindings, "yesterday", lambda: None)
        return evidence.capture(db, report, actor, None, lambda: None)

    def get(action="split", *, path=None, metric="orderLines", page=1, member=actor, **params):
        payload = dict(bindings=bindings, evidence=snapshot, action=action, metric=metric)
        if action != "trend":
            payload.update(path=path or [], page=page)
        return evidence.query(db, {**payload, **params}, member, lambda: None)

    snapshot = capture()
    shops = get()
    assert (shops["total"], shops["current"], shops["prior"], shops["gap"]) == (2, 30, 11, 0)
    a = decision.shop_object_key("A")
    products, more = get(path=[a]), get(path=[a], page=2)
    assert products["total"] == more["total"] == 26
    assert len(products["rows"]) == products["pageSize"] == 20 and len(more["rows"]) == 6
    assert len({r["key"] for r in products["rows"] + more["rows"]}) == 26
    assert (more["eligible"], more["movement"], more["gap"]) == (1, -6, 25)
    p = products["rows"][0]
    assert p["name"] == "P" and p["delta"] == -6
    trail = [a, p["key"]]
    hosts = get(path=trail)
    assert hosts["dimension"] == "主播" and hosts["next"] is None
    assert [r["delta"] for r in hosts["rows"]] == [-8, 2]
    assert len({r["key"] for r in hosts["rows"]}) == 2 and "10001234" not in str(hosts)
    key = hosts["rows"][0]["key"]
    selection = [*trail, key]
    rows = get("records", period="current", path=selection)
    assert rows["value"] == 1 and rows["total"] == 1 and rows["rows"][0]["shop"] == "A"
    assert rows["rows"][0]["host"] == hosts["rows"][0]["name"]
    assert isinstance(rows["rows"][0]["linked"], bool)
    assert "只留原表" not in str(rows) and "无关字段" not in str(rows)
    assert get("records", period="previous", path=[None, None, key])["total"] == 9
    assert get("records", period="current", path=[None, p["key"]])["total"] == 5
    pages = [get("records", period="current", page=n) for n in (1, 2)]
    assert len({r["detail"] for page in pages for r in page["rows"]}) == 30
    assert all(page["total"] == page["included"] == page["value"] == 30 for page in pages)
    refund = get("records", period="current", path=selection, metric="refundAmount")
    assert refund["value"] == 8.3 and refund["rows"][0]["linked"] is True
    assert get(path=trail, metric="refundAmount")["movement"] == 3.2
    missing = dict(tableKey=bindings["orders"], jobKey="paused", status="unknown")
    with patch("import_update_batch.update_batches", return_value=[dict(started=True, items=[missing])]):
        rejects(get)
        snapshot = capture()
        held = get("trend", days=7)
        assert held["delta"] is None and all(point["delta"] is None for point in held["points"])
        assert all("更新未齐" in r["reason"] for r in get()["rows"])
        assert get(metric="refundAmount")["movement"] == 3.2
        assert get(path=trail, metric="refundAmount")["movement"] is None
        row = get("records", period="current", metric="refundAmount")["rows"][0]
        assert not row["linked"] and not row["unmatched"] and row["host"] is None
    snapshot = capture()
    for days in (7, 14, 30):
        trend = get("trend", days=days)
        assert len(trend["points"]) == days
        assert trend["delta"] == 35 and trend["current"] == days * 3 + 35 and trend["prior"] == days * 3
        assert trend["points"][-1]["delta"] == 27
    for options in ({"page": 0}, {"page": True}, {"page": 2}, {"path": ["A"]}, {"path": [None]},
                    {"path": selection}, {"metric": "netSalesAmount"}, {"fields": ["无关字段"]},
                    {"member": ("fixture", "editor")}, {"member": ("other", "viewer")},
                    {"evidence": {**snapshot, "end": "2026-04-28"}}):
        rejects(lambda: get(**options))
    for days in (6, 7.0, True, 31):
        rejects(lambda: get("trend", days=days))
    with patch("time.time", return_value=10 ** 11):
        rejects(get)
    # Same row count and amount, changed scope. Never pair a stale parent with fresh details.
    db.execute(f'''UPDATE {orders} SET "店铺标记"='C' WHERE "子订单编号"='line7B10001234' ''')
    rejects(get)
    snapshot = capture()
    trend = get("trend", days=7)
    assert trend["reason"] == trend["points"][-1]["reason"] == "两期店铺范围不同"
    assert trend["delta"] is trend["points"][-1]["delta"] is None
    db.execute(f'''UPDATE {sales} SET "售后状态"='处理中' WHERE "售后单号"='R1' ''')
    snapshot = capture()
    assert get("trend", days=7, metric="refundAmount")["reason"] == "售后状态待核 1 行"
    assert get(metric="refundAmount")["gap"] is None
    assert get("records", period="current", metric="refundAmount")["rows"][0]["pending"]
    # The two shops cancel for P. Four larger global movers push it past the visible list.
    db.execute(f'''INSERT INTO {orders} ("店铺标记","子订单编号","商品ID","达人ID","达人昵称","订单提交时间")
        SELECT 'B','offset' || i,'P','10001234','同名','2026-04-30' FROM range(6) t(i)
        UNION ALL SELECT 'A','bigger' || i,'Q' || (i%4),'20001234','同名','2026-04-29' FROM range(8) t(i)''')
    report = decision.build_platform(db, bindings, "yesterday", lambda: None, tracked=(p["key"],))
    card = report["decision"]["cards"][0]
    assert len([r for r in card["items"] if r["dimension"] == "商品" and r["comparable"]]) == 4
    assert all(r.get("objectKey") != p["key"] for r in card["items"])
    global_product, = card["trackedItems"]
    assert global_product["name"] == "P" and global_product["delta"] == 0
    snapshot = evidence.capture(db, report, actor, None, lambda: None)
    for shop, delta in (("A", -6), ("B", 6)):
        product = next(r for r in get(path=[decision.shop_object_key(shop)])["rows"] if r["key"] == p["key"])
        assert product["delta"] == delta
    db.rollback()


def check_refund_inputs(db, selection):
    sales, orders, funds = (trade.q(selection[k]) for k in ("sales", "orders", "funds"))
    for status, amount in (("未退款成功", 0), ("退款成功待确认", 0), ("同意退款，退款成功", 1235)):
        db.execute(f'UPDATE {sales} SET "售后状态"=? WHERE id=1', [status])
        assert trade.refunds(db, orders, sales)["fen"] == 3910 + amount
        assert trade.settlements(db, funds, sales)["refund"] == amount
    db.rollback()
    # Keep the refund on its application day, but never credit a later order.
    for submitted, applied, missing in (
        ("2026-01-02 22:00:00", "2026-01-02 09:00:00", 1),
        ("2026-01-01T17:00:00Z", "2026-01-02T00:59:59+08:00", 1),
        ("2026-01-01T17:00:00Z", "2026-01-02T01:00:00+08:00", 0),
        ("2026-01-02 22:00:00", "2026-01-02", 0),
        ("2026-01-02", "2026-01-02", 0),
    ):
        db.execute(f'UPDATE {orders} SET "订单提交时间"=? WHERE id=1', [submitted])
        db.execute(f'UPDATE {sales} SET "售后申请时间"=? WHERE id=1', [applied])
        report = decision.build_platform(db, selection, "latest", lambda: None)
        card = report["decision"]["cards"][1]
        assert report["review"]["asOf"] == "2026-01-02" and card["value"] == 12.35
        assert card["unmatched"] == card["noHost"] == missing, card
        assert card["unlinked"] == (12.35 if missing else None), card
        full = trade.review(db, selection, Mock())["refunds"]
        # S2 for the same order was filed the previous day in every variant.
        assert full["assigned"] == 110 + (0 if missing else 1235)
        assert full["assigned"] + full["unassigned"] == full["fen"] == 5145
        assert next(g for g in full["groups"] if g["reason"] == "late")["fen"] == 300 + 1235 * missing
    db.rollback()

    # A line-only fallback cannot override contradictory SKU or non-unique line evidence.
    for change, reason, cents in (
        (f"UPDATE {sales} SET 商家编码='other' WHERE id=1", "sku", 1235),
        (f"UPDATE {orders} SET 子订单编号='11' WHERE id=5", "ambiguous", 1535),
    ):
        db.execute(change)
        full = trade.review(db, selection, Mock())["refunds"]
        assert next(g for g in full["groups"] if g["reason"] == reason)["fen"] == cents
        assert full["assigned"] == 1645 - cents and full["fen"] == 5145
        db.rollback()

    # A canceled duplicate is outside the refund amount but invalidates the ticket.
    db.execute(f"""UPDATE {sales} SET "售后单号"='S1' WHERE id=8""")
    refunds = trade.review(db, selection, Mock())["refunds"]
    assert (refunds["rows"], refunds["fen"], refunds["assigned"]) == (7, 5145, 410)
    assert next(g for g in refunds["groups"] if g["reason"]=="duplicate")["fen"] == 2835
    db.rollback()

    # Shanghai dates apply to platform reports, including exports without fund dates.
    db.execute(f"""ALTER TABLE {funds} DROP COLUMN "下单时间" """)
    db.execute(f"""UPDATE {orders} SET "订单提交时间"='2026-01-31T16:00:00Z' WHERE id=2""")
    db.execute(f"""UPDATE {sales} SET "售后申请时间"='2026-01-31T16:01:00Z' WHERE id=4""")
    db.execute(f"""UPDATE {sales} SET "售后申请时间"='2026-01-011' WHERE id=5""")
    report = decision.build_platform(db, selection, "latest", lambda: None)
    assert report["review"]["asOf"] == "2026-02-01"
    assert report["metrics"] == {"orderLines": 1, "refundAmount": 10}
    assert report["decision"]["cards"][1]["invalidDates"] == 1
    gaps = trade.review(db, selection, Mock())["missing"]
    assert len(gaps) == 1 and gaps[0]["month"] == "2026-02" and gaps[0]["dated"] == 0
    db.rollback()


def run(desc):
    actor = ("maintainer","owner")
    with workspace_database(desc, project_root=ROOT) as db:
        selection = fixture(db)
        db.commit()
    with workspace_database(desc, project_root=ROOT,read_only=True) as db, db.read_snapshot():
        rejects(lambda:trade.review(db,{**selection,"sales":"outside"},Mock()))
        report = decision.build_platform(db, selection, "latest", lambda: None)
        orders, refunds = report["decision"]["cards"]
        assert orders["value"] == 6 and not orders["comparable"] and orders["noHost"] == 2, orders
        assert refunds["value"] == 35.45 and refunds["rejected"] == 2, refunds
        assert refunds["unmatched"] == 2 and refunds["unlinked"] == 19, refunds
        assert report["decision"]["invalidFunds"] == 1
        assert not any("戊" in item["name"] or "己" in item["name"] for item in orders["items"])
        rejects(lambda:decision.build_platform(db, {**selection, "orders":"outside"}, "latest", lambda: None))
        rejects(lambda:trade.review(db,{**selection,"sales":selection["funds"]},Mock()))
        r = trade.review(db, selection,Mock())
        s, f, h = r["settlements"],r["refunds"],r["hosts"]
        assert s["refundFlows"]==dict(rows=2,matched=1)
        assert (s["matched"],s["tickets"],s["multiple"],s["refund"],s["invalid"])==(2,1,1,1235,1),s
        assert (f["assigned"], f["additional"], f["unassigned"],f["rows"])==(1645,410,3500,7),f
        assert r["missing"][0]["fen"]==1000 and r["missing"][0]["month"]=="2026-01"
        assert h["funds"]["counts"]=={"orderRaw":2,"observed":2,"noID":1},h
        assert h["orders"]["counts"]["conflict"]==2 and h["orders"]["groups"]==4
        assert trade.settlement_hits(db,selection["funds"],selection["sales"])==2
    with workspace_database(desc, project_root=ROOT) as db:
        with patch.object(decision.apparel, "_shanghai_today", return_value=date(2026, 5, 1)):
            check_identity(db)
            check_review_evidence(db, selection)
        check_contributions(db)
        check_object_attribution(db, selection)
        check_questions(db)
        check_decision_coverage(db, selection)
        check_refund_inputs(db, selection)
        source=bt.assets(db)
        source["views"]=[]
        source["relations"]=[dict(name="旧关联",leftTableKey=selection["funds"],rightTableKey=selection["sales"],
            joinType="left",enabled=True,sort=1,relationKey="old",relationFilters=[],preAggregation=None,
            fieldMappings=[dict(leftField="商品ID",rightField="商品ID")])]
        intent=dict(mode="copy",source="other",version=0)
        assert bt.review(db,source,intent,actor)["counts"]["relations"]==0
        intent["repairSettlement"]=True
        # Duplicate sales keys anywhere in the right table prevent persisting the join.
        assert bt.review(db,source,intent,actor)["counts"]["relations"]==0
        db.execute(f"""UPDATE "{selection['sales']}" SET "售后单号"='S8' WHERE id=7""")
        preview=bt.review(db,source,intent,actor)
        assert preview["counts"]["relations"]==1,preview["entries"]
        assert not bt.assets(db)["relations"]
        rejects(lambda:bt.review(db,source,intent,("other","owner"),token=preview["token"]))
        bt.review(db,source,intent,actor,token=preview["token"],request_key="test-review")
        assert len(bt.assets(db)["relations"][0]["fieldMappings"])==5
        assert bt.review(db,source,intent,actor)["counts"]["relations"]==0
    print("Scoped trade review, fallback, duplicate safeguards and opt-in template OK")


if __name__=="__main__":
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="trade-",dir=ROOT/"tmp") as temp:
        desc=WorkspaceStorageDescriptor("duckdb",Path(temp)/"test.duckdb","synthetic","shop")
        create_empty_workspace_database(desc)
        run(desc)

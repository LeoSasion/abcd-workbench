"""Synthetic review with repeated movements, ambiguous names and same IDs in other shops."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import business_templates as bt
import trade_reconciliation as trade
import decision_review as decision
from scripts.lib.regression_fixtures import create_fixture_table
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
    # A separator carrying only the shop tag must not block all refund trends.
    db.execute(f"""INSERT INTO {trade.q(tables['sales'])} ("店铺标记","售后状态") VALUES ('A',' ')""")
    return tables


def rejects(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("expected rejection")


def check_refund_inputs(db, selection):
    sales, orders, funds = (trade.q(selection[k]) for k in ("sales", "orders", "funds"))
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

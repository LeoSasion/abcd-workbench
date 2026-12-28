"""Identity and rename controls shared by the platform and merge regressions."""
from unittest.mock import Mock

import apparel_followup
import decision_review
import import_merge_review
import review_evidence
import trade_reconciliation as trade
from scripts.lib.regression_fixtures import create_fixture_table


def check_import_identity(db):
    cols = ["平台编号", "平台名称", "店铺标记", "店铺编号", "订单号", "金额"]
    db.execute("""CREATE TEMP TABLE numbered_orders AS SELECT
        1 id,'P1' 平台编号,'原平台' 平台名称,'直营' 店铺标记,'A' 店铺编号,'123' 订单号,'10' 金额""")
    db.execute("""CREATE TEMP TABLE numbered_incoming AS SELECT id AS __row_no,
        'P2' 平台编号,'新平台' 平台名称,'新名称' 店铺标记,店铺编号,订单号,'100' 金额 FROM numbered_orders""")

    def review(keys):
        return import_merge_review.merge_review_summary(
            db, "numbered_incoming", "numbered_incoming", "numbered_orders", cols,
            keys, "overwrite", duplicate_rows=0, preview=True)[2]["shopCheck"]

    keys = ["店铺编号", "订单号"]
    conflict = review(keys)
    assert conflict["blocked"] and conflict["conflictFields"] == ["平台编号"]
    assert conflict["suggestedFields"] == ["平台编号", *keys]
    assert not review(conflict["suggestedFields"])
    db.execute("UPDATE numbered_incoming SET 平台编号='P1'")
    assert not review(keys)  # both names changed, both stable identifiers unchanged
    db.execute("UPDATE numbered_incoming SET 店铺编号='B'")
    assert review(["平台编号", "订单号"])["blocked"]
    db.execute("UPDATE numbered_incoming SET 店铺编号='A'")
    cols.append("platform_id")
    for table in ("numbered_orders", "numbered_incoming"):
        db.execute(f"ALTER TABLE {table} ADD COLUMN platform_id VARCHAR DEFAULT 'P2'")
    conflict = review(keys)
    assert conflict["conflictingIds"] and conflict["blocked"] and not conflict["suggestedFields"]
    for table in ("numbered_orders", "numbered_incoming"):
        db.execute(f"UPDATE {table} SET platform_id=平台编号")
    assert not review(keys)


def check_identity(db):
    check_import_identity(db)

    def source(role, rows):
        fields = [*trade.NEEDED[role].split(), "店铺编号", trade.DATES[role]]
        return create_fixture_table(db, "numbered-" + role + ".csv", fields,
                                    [dict(zip(fields, row, strict=True)) for row in rows])["tableKey"]

    first, last = "2026-03-13", "2026-03-14"
    orders = source("orders", [["直营", "M", str(i+1), "P", "X", "123", "小李", "A", first if i < 3 else last]
                               for i in range(5)])
    sales = source("sales", [["直营", "S"+str(i), "M", str(i), "P", "X", "退款成功", "10",
                              "A" if i < 3 else "B", first if i < 3 else last] for i in (1, 3, 4)])
    funds = source("funds", [["直营", "S3", "M", "3", "P", "出账", "10", "123", "小李", "A", last]])
    selection = dict(orders=orders, sales=sales, funds=funds)
    o, s, f = (trade.q(x) for x in selection.values())

    def report(bindings=selection):
        return decision_review.build_platform(db, bindings, "latest", lambda: None)

    def check(matches):
        result = report()
        card = result["decision"]["cards"][1]
        assert (card["value"], card["matched"], card["unmatched"]) == (20, matches, 2-matches)
        assert bool([r for r in card["items"] if r.get("objectType") == "host" and r["current"]]) == bool(matches)
        all_data = trade.review(db, selection, Mock())
        assert all_data["settlements"]["matched"] == trade.settlement_hits(db, funds, sales) == matches//2
        assert all_data["refunds"]["unassigned"] == 1000 * (2-matches)
        return result

    initial = check(0)
    assert not initial["decision"]["cards"][1]["comparable"]
    assert all(k != "refundAmount" for k, *_ in apparel_followup._baselines(initial))
    before = review_evidence.source_version(db, selection, lambda: None)
    db.execute(f"""UPDATE {s} SET 店铺编号='A'""")
    assert review_evidence.source_version(db, selection, lambda: None) != before
    db.execute(f"""UPDATE {s} SET 店铺标记='改名'""")
    assert check(2)["decision"]["cards"][1]["comparable"]
    db.execute(f"""UPDATE {o} SET 店铺编号='B' WHERE 订单提交时间=?""", (last,))
    for bindings in (dict(orders=orders), selection):
        result = report(bindings)
        card = result["decision"]["cards"][0]
        assert (card["previous"], card["value"], card["delta"]) == (3, 2, None)
        assert not card["comparable"] and not any(k == "orderLines" for k, *_ in apparel_followup._baselines(result))
    db.execute(f"""UPDATE {o} SET 店铺编号='A'""")
    db.execute(f"""ALTER TABLE {s} ADD COLUMN shop_id VARCHAR DEFAULT 'A'""")
    for value in ("", "B", "0"):
        db.execute(f"""UPDATE {s} SET shop_id=? WHERE 售后申请时间=?""", (value, last))
        unresolved = check(0)["decision"]["cards"][1]
        assert unresolved["unknownShops"] == 2 and not unresolved["clean"]
    db.execute(f"""UPDATE {s} SET shop_id='A'""")
    for table in (o, s, f):
        db.execute(f"""ALTER TABLE {table} DROP COLUMN 店铺标记""")
        db.execute(f"""ALTER TABLE {table} ADD COLUMN 平台编号 VARCHAR DEFAULT 'P1'""")
        db.execute(f"""ALTER TABLE {table} ADD COLUMN 平台名称 VARCHAR DEFAULT '某平台'""")
    db.execute(f"""UPDATE {s} SET 平台名称='平台新名称'""")
    check(2)
    db.execute(f"""UPDATE {s} SET 平台编号='P2' WHERE 售后申请时间=?""", (last,))
    check(0)
    db.execute(f"""UPDATE {s} SET 平台编号='P1'""")
    db.execute(f"""ALTER TABLE {f} ADD COLUMN 店铺标记 VARCHAR DEFAULT '直营'""")
    db.execute(f"""ALTER TABLE {f} DROP COLUMN 店铺编号""")
    assert report()["decision"]["cards"][1]["matched"] == 2
    assert not trade.review(db, selection, Mock())["settlements"]["matched"]
    db.rollback()

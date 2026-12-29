"""HTTP controls for corrected day/week baselines and old confirmation tickets."""
from contextlib import contextmanager
from datetime import date, timedelta
import json
from unittest.mock import patch

import apparel_followup
import review_baselines
import review_experience
from scripts.lib.regression_fixtures import create_fixture_table
from scripts.lib.review_history_checks import IMPACT
from sqlite_helpers import quote_identifier
from trade_reconciliation import DATES, NEEDED
from workspace_database import workspace_database


@contextmanager
def calendar(day):
    with (patch("apparel_metrics._shanghai_today", return_value=day),
          patch("apparel_followup._shanghai_today", return_value=day)):
        yield


def _check_older_actions(db, report, revision, closed):
    """The latest six are a readout, never the population used to recommend a method."""
    scope = apparel_followup._scope(db)
    table = apparel_followup.TABLE
    samples = [
        dict(base="12", changedBase="10"), dict(current="1"), dict(objectCoverageDigest="other"),
        dict(endDate="2026-03-15"), dict(basisVerified=None), dict(unit="USD"),
        *(dict() for _ in range(15)),
    ]
    rows = []
    for n, change in enumerate(samples):
        key = f"sample-{n:02d}"
        body = json.dumps({**closed, **change, "key": key, "note": "private", "goal": "private"})
        rows.append((*scope, revision, key, "{}", closed["recorded"], body, f"1999-03-{n+1:02d}"))
    try:
        others = [("other", *rows[-1][1:]), (scope[0], "other", *rows[-1][2:])]
        db.executemany(f'INSERT INTO "{table}" VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,?,?)', rows + others)
        selected = review_experience.comparable_actions(db, table, scope, revision)
        assert len(selected) == 21 and "sample-04" not in selected
        assert all(not ({"note", "goal", "observations"} & set(x)) for x in selected.values())
        with patch("review_baselines._measure", wraps=review_baselines._measure) as measure:
            result = apparel_followup.describe(db, report, ("member", "viewer"), revision)
            assert measure.call_count == 1 and len(measure.call_args.args[-1]) == 2
        assert len(result["history"]) == 6 and set(result["recheck"]) == {
            closed["key"], "sample-18", "sample-19", "sample-20"}
        assert result["experience"] and "private" not in str(result["experience"])
        local, foreign = (next(x for x in result["experience"] if x["objectType"] == "shop" and x["unit"] == u)
                          for u in ("元", "USD"))
        assert (local["total"], local["improved"], local["unavailable"]) == (21, 17, 4)
        assert "复核期数值已变化" in local["held"] and "覆盖" in local["held"] and "结案时段" in local["held"]
        assert "结案日 2026-03-17" in local["held"]
        assert foreign["unavailable"] == 1 and "单位" in foreign["held"]

        # More than one page of identical object/date labels, all outside the recent six.
        extra = []
        for n in range(21):
            key = f"older-{n:02d}"
            value = dict(closed, key=key, current="0", note="private", goal="private")
            extra.append((*scope, revision, key, "{}", closed["recorded"], json.dumps(value), "1998-01-01"))
        db.executemany(f'INSERT INTO "{table}" VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,?,?)', extra)
        with patch("review_baselines._measure", wraps=review_baselines._measure) as measure:
            result = apparel_followup.describe(db, report, ("member", "viewer"), revision)
            group = next(x for x in result["experience"] if x["objectType"] == "shop" and x["unit"] == "元")
            pages = [review_experience.held_page(db, table, scope, revision, dict(
                group=group["heldKey"], page=n, metric="refundAmount", evidence=report["decision"]["evidence"]
            )) for n in (1, 2)]
            assert measure.call_count == 1
        assert [len(p["rows"]) for p in pages] == [20, 4] and all(p["total"] == 24 for p in pages)
        items = pages[0]["rows"] + pages[1]["rows"]
        assert [x["key"] for x in items] == ["sample-03", "sample-02", "sample-01", *[r[3] for r in extra]]
        assert all(x["checked"] == closed["checked"] and x["outcome"] == "改善" and x["issue"] for x in items)
        assert "private" not in str(pages) and "observations" not in str(pages)
    finally:
        db.rollback()


def check_basis(request, scope, root, descriptor):
    registered = date(2026, 3, 15)
    with workspace_database(descriptor, project_root=root, purpose="baseline-fixture") as db:
        data = {role: [] for role in NEEDED}
        for n in range(23):
            dt, main, line = str(date(2026, 3, 1) + timedelta(days=n - 1)), f"M{n}", f"L{n}"
            amount = {12: 12, 13: 8}.get(n, 2 if n < 8 else 10 if n < 15 else 5)
            data["orders"].append(["直营", main, line, "P", "G", "5", "陈", "A", dt])
            data["sales"].append(["直营", f"S{n}", main, line, "P", "G", "退款成功", str(amount), "A", dt])
            data["funds"].append(["直营", f"S{n}", main, line, "P", "出账", str(amount), "5", "陈", "A", dt])
        bindings = {}
        for role, rows in data.items():
            fields = [*NEEDED[role].split(), "店铺编号", DATES[role]]
            bindings[role] = create_fixture_table(db, "basis-" + role + ".csv", fields,
                [dict(zip(fields, row, strict=True)) for row in rows])["tableKey"]
        db.commit()

    for days, mode in ((1, "yesterday"), (7, "last7")):
        plan = dict(bindings=bindings, review=mode, rules={})
        saved = request(dict(**scope, revision=request()["revision"], plan=plan,
                             impactKey=request(route=IMPACT)["impactKey"]), key="basis-" + mode)

        def fetch():
            return request(dict(**plan, reviewRevision=saved["revision"]), route="/api/apparel-metrics")

        def from_group(report, kind, group="active"):
            return next(x for x in report["followup"][group]
                        if x["kind"] == "refundAmount" and x.get("objectType") == kind)

        def act(ticket, key, expected=200):
            result = request(dict(**scope, requestKey=mode+"-"+key, confirm=True, ticket=ticket),
                             route="/api/apparel-followup", expected=expected)
            assert result["committed"] == (expected == 200)

        def edit(sql, *, review=False):
            start = registered + timedelta(days=1) if review else registered - timedelta(days=days)
            with workspace_database(descriptor, project_root=root, purpose="restatement") as db:
                db.execute(f"""UPDATE {quote_identifier(bindings['sales'])} SET {sql}
                            WHERE 售后申请时间 BETWEEN ? AND ?""",
                           (str(start), str(start + timedelta(days=days - 1))))
                db.commit()

        if days == 7:
            # The execution date, not the day the task was opened, anchors both checks.
            with calendar(registered - timedelta(days=1)):
                act(from_group(fetch(), "shop", "suggestions")["ticket"], "open-shop")
        with calendar(registered):
            initial = fetch()
            tickets = {}
            for kind in ("shop", "product", "host"):
                group = "active" if kind == "shop" and days == 7 else "suggestions"
                tickets[kind] = from_group(initial, kind, group)["options"][0]["ticket"]
            edit("店铺编号='B'")
            act(tickets["shop"], "wrong-shop", expected=409)
            mismatch = fetch()
            assert not mismatch["decision"]["cards"][1]["matched"]
            assert not any(row["kind"] == "refundAmount" for row in mismatch["followup"]["suggestions"])
            edit("店铺编号='A'")
            for kind, ticket in tickets.items():
                act(ticket, "register-" + kind)

        with calendar(registered + timedelta(days=days + 1)):
            due = fetch()
            normal = from_group(due, "shop")
            assert normal["basisVerified"] and normal["outcome"] == "改善"
            assert float(normal["current"]) == 5 * days and float(normal.get("execution", normal)["base"]) == 10 * days
            act(normal["observeTicket"], "shop-observation")
            act(from_group(fetch(), "shop")["ticket"], "normal-close")
            closed = from_group(fetch(), "shop", "history")
            assert closed["observations"][0]["outcome"] == closed["outcome"] == "改善"
            if days == 7:
                assert closed["execution"]["base"] != closed["base"]

            def assert_live(report, issue=""):
                data = report["followup"]
                assert from_group(report, "shop", "history") == closed
                reason = data["recheck"][closed["key"]]
                assert issue in reason if issue else not reason
                stat = next(x for x in data["experience"] if x["objectType"] == "shop")
                assert stat["improved"] == int(not issue) and stat["unavailable"] == int(bool(issue))
                assert stat["total"] == 1 and (issue in stat["held"] if issue else "held" not in stat)

            assert_live(fetch())
            act(from_group(due, "product")["observeTicket"], "prior-observation")
            stale = from_group(fetch(), "product")["ticket"]
            edit('"退商品金额（元）"=\'1\'')
            act(stale, "stale", expected=409)
            corrected = fetch()
            assert_live(corrected, "基准期数值已变化")
            route = "/api/apparel-metrics"
            query = dict(action="held", metric="refundAmount", bindings=bindings, page=1,
                         evidence=corrected["decision"]["evidence"],
                         group=corrected["followup"]["experience"][0]["heldKey"])
            page = request(query, route=route)
            assert page["total"] == 1 and page["group"] == query["group"]
            record, = page["rows"]
            assert record["key"] == closed["key"] and "基准期数值已变化" in record["issue"]
            assert record["start"] == closed.get("execution", closed)["start"]
            assert all(record[k] == closed[k] for k in ("label", "outcome", "checked", "startDate", "endDate"))
            request(query, route=route, role="viewer", expected=400)
            for invalid in (dict(group="a"*64), dict(metric="orderLines"), dict(page=2), dict(page=True)):
                request({**query, **invalid}, route=route, expected=400)
            observed, host = (from_group(corrected, kind) for kind in ("product", "host"))
            assert observed["observations"][0]["outcome"] == "改善" and not observed["observeTicket"]
            for row in (host, observed):
                assert not row["comparable"] and not row["basisVerified"] and row["basisIssue"]
                assert float(row["changedBase"]) == days and float(row["base"]) == 10 * days
                assert "恶化" in row["revisedComparison"] and "待核" in row["outcome"]
            act(observed["ticket"], "close-after-revision")
            request(query, route=route, expected=400)
            edit("售后状态='处理中'")
            missing = from_group(fetch(), "host")
            assert not missing["comparable"] and missing["basisIssue"] and missing["observeTicket"]
            edit("售后状态='退款成功'")
            act(from_group(fetch(), "host")["observeTicket"], "observe-conflict")
            saved_point = from_group(fetch(), "host")
            assert not saved_point["comparable"] and not saved_point.get("remeasured")
            act(saved_point["ticket"], "close-conflict")
            finished = fetch()
            assert_live(finished, "基准期数值已变化")
            for kind in ("host", "product"):
                disputed = from_group(finished, kind, "history")
                assert not disputed["basisVerified"] and float(disputed["changedBase"]) == days
                assert not disputed["comparable"] and disputed["basisIssue"]
            stats = {x["objectType"]: x for x in finished["followup"]["experience"]}
            assert all(stats[k]["improved"] == 0 and stats[k]["unavailable"] == 1 for k in ("product", "host"))
            edit('"退商品金额（元）"=\'10\'')
            assert_live(fetch())
            edit('"退商品金额（元）"=\'15\'', review=True)
            assert_live(fetch(), "复核期数值已变化")
            edit('"退商品金额（元）"=\'5\', 店铺编号=\'B\'', review=True)
            assert_live(fetch(), "复核期对象")
            edit("店铺编号='A'", review=True)
            for role in ("sales", "funds"):
                waiting = dict(tableKey=bindings[role], jobKey="pending-job", status="failed")
                with patch("import_update_batch.update_batches", return_value=[dict(started=True, items=[waiting])]):
                    assert_live(fetch(), "相关来源更新未齐" if role == "sales" else "")
            restored = fetch()
            assert_live(restored)
            assert set(restored["followup"]["recheck"]) == {closed["key"]}
            if days == 1:
                with workspace_database(descriptor, project_root=root, purpose="older-closures") as db:
                    _check_older_actions(db, restored, saved["revision"], closed)
    print("日、周原期更正，执行与复核，异店旧票，结案两期复算与还原，缺证与经验隔离通过")

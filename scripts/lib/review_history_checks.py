"""Extra checks run by regression_apparel_review_plan against its isolated HTTP fixture."""
import json
from unittest.mock import patch
from urllib.parse import urlencode

import review_history
from workspace_snapshot import create_workspace_snapshot, restore_workspace_snapshot

HISTORY = "/api/apparel-review-history"
IMPACT = HISTORY + "?impact=1"
STATUS = "/api/apparel-followup?requestKey=follow-1&action=start"


def check_current_pages(db, revision):
    """Synthetic history beyond the six visible entries and beyond one twenty-row page."""
    query = dict(current=revision)
    owner, workspace = review_history.scope(db)
    read = lambda **params: review_history.history(db, {**query, **params})
    before = read()
    try:
        rows = []
        for i in range(1, 22):
            body = json.dumps(dict(label=f"历史商品-{i:02}", currentObjectName=f"Alias-{i:02}",
                                   checked=f"2026-03-{i:02}", task="复核", note="private", goal="private",
                                   ticket={"token": "private"}, execution={"ticket": "private"},
                                   observations=[{"outcome": "改善", "token": "private"}]))
            rows.append((owner, workspace, revision, f"older-{i:02}", "{}", "2026-03-01", body, f"1999-03-{i:02}"))
        # Each key independently isolates the lookup even if object names and revision match.
        others = [("other", *rows[-1][1:]), (owner, "other", *rows[-1][2:])]
        db.executemany(f'''INSERT INTO "{review_history.ITEMS}" VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,?,?)''',
                       rows + others)
        full = read()
        assert full["closed"] == before["closed"] + 21 and sum(r["recent"] for r in full["records"]) == 6
        first = read(object="历史商品")
        assert first["total"] == 21 and first["more"] and len(first["records"]) == 20
        last = read(object="历史商品", offset="20", count=str(first["closed"]))
        assert len(last["records"]) == 1 and not last["more"] and not last["records"][0]["recent"]
        assert [r["label"] for r in first["records"]+last["records"]] == [f"历史商品-{i:02}" for i in range(21, 0, -1)]
        assert "private" not in str(first) + str(last)
        filtered = read(object="alias-01", **{"from": "2026-03-01", "to": "2026-03-01"})
        assert filtered["records"] == last["records"]
        assert read(object="alias-01", **{"from": "2026-03-02"})["total"] == 0
        assert not read(object="%")["records"]
    finally:
        db.rollback()
    assert read() == before


def check_receipts(request, scope, first, clone):
    request(route=STATUS, role="", expected=401)
    ok = request(route=STATUS)
    assert ok["status"] == "committed" and ok["eventKey"]
    assert set(ok) == {*scope, "action", "requestKey", "status", "eventKey"}
    for options in ({"role": "owner"}, {"role": "viewer"}, {"target": clone}):
        unknown = request(route=STATUS, **options)
        assert unknown["status"] == "unknown" and "eventKey" not in unknown
    for url in (STATUS.replace("start", "close"), STATUS.replace("follow-1", "missing")):
        assert request(route=url)["status"] == "unknown"
    for url in (STATUS + "&action=close", STATUS.replace("start", "bad"), STATUS + "&actor=someone"):
        request(route=url, expected=400)
    before = request(route=IMPACT)
    assert before["pending"] == 0 and before["closed"] >= 2 and before["samples"] == 0
    assert before["revision"] == first["revision"] and request(route=HISTORY)["versions"] == []
    current = HISTORY + "?current=" + first["revision"]
    request(route=current, role="", expected=401)
    request(route=current, target=clone, expected=400)
    page = request(route=current, role="viewer")
    assert page == request(route=current) and page["total"] == page["closed"] == before["closed"]
    assert all(r["closed"] and r["recent"] for r in page["records"])
    assert not any(field in str(page) for field in ("'ticket'", "'token'", "'note'", "'goal'", "'objectKey'"))
    for extra in ("&offset=-1", "&offset=20", "&count=0", "&from=2026-02-30", "&from=2026-01-02&to=2026-01-01",
                  "&revision=old", "&object=" + "a"*121, "&object=a&object=b"):
        request(route=current+extra, expected=400)
    draft = {**scope, "revision": first["revision"], "plan": None}
    request(draft, expected=409)
    request({**draft, "impactKey": "a"*64}, expected=409)
    with patch("product_hardening._insert_audit_event", side_effect=RuntimeError("rollback")):
        request({**draft, "impactKey": before["impactKey"]}, expected=500)
    assert request() == first and request(route=HISTORY)["versions"] == []
    return before


def check_archives(request, root, control, scope, first, current, stale, clone):
    def read(revision, **options):
        url = HISTORY + "?revision=" + revision
        result = request(route=url, **options)
        assert not any(field in str(result) for field in ("'ticket'", "'token'", "'note'", "'goal'"))
        return result

    versions = request(route=HISTORY, role="viewer")["versions"]
    assert {x["reason"] for x in versions} == {"save", "clear"}
    old = read(first["revision"])
    request(route=HISTORY + "?current=" + first["revision"], expected=400)
    assert old["plan"] == first["plan"] and old["closed"] >= 2
    assert not request(route=HISTORY, target=clone)["versions"]
    request(route=HISTORY + "?revision=" + first["revision"], target=clone, expected=400)
    request(route=HISTORY + "?revision=" + current["revision"], expected=400)
    request(route=HISTORY + "?offset=-1", expected=400)
    before = request(route=IMPACT)
    assert before["pending"] and before["closed"] and 0 < before["samples"] < before["closed"]
    page = HISTORY + "?current=" + current["revision"]
    assert request(route=page)["total"] == before["closed"]
    entry, = request(route=page + "&" + urlencode({"object": "隔日"}))["records"]
    assert entry["observations"] and entry["execution"] and entry["closed"]
    date = entry["checked"]
    assert request(route=page + "&" + urlencode({"object": "隔日", "from": date, "to": date}))["records"] == [entry]
    opts = dict(actor="local-owner", role="owner", source="regression")
    keys = (scope["userWorkspaceKey"], scope["workspaceKey"])
    point = create_workspace_snapshot(root, control, *keys, request_key="plan-point", **opts)
    verify = "/api/workspace-snapshots/" + point["snapshotKey"] + "/verify"
    preview = dict(sourceWorkspaceKey=keys[1], reviewCounts=True)
    request(preview, route=verify, role="editor", expected=403)
    counts = request(preview, route=verify, role="owner")["snapshot"]["reviewCounts"]
    assert counts["tables"] >= 7 and counts["versions"] == len(versions)+1
    assert counts["pending"] == before["pending"] and counts["closed"] >= before["closed"]+old["closed"]
    assert counts["samples"] >= before["samples"]
    copy = restore_workspace_snapshot(root, control, *keys, point["snapshotKey"], "复盘只读历史",
                                      request_key="plan-copy", **opts)["workspace"]["key"]
    assert request(target=copy)["plan"] is None and request(route=STATUS, target=copy)["status"] == "unknown"
    request(target=copy, route=page, expected=400)
    history = request(route=HISTORY, target=copy)["versions"]
    assert history[0]["reason"] == "restore" and len(history) == counts["versions"]
    details = [read(item["revision"], target=copy) for item in history]
    assert sum(x["pending"] for x in details) == counts["pending"]
    assert sum(x["closed"] for x in details) == counts["closed"]
    assert sum(g["total"] for x in details for g in x["experience"]) == counts["samples"]
    saved = read(current["revision"], target=copy)
    assert saved["plan"] == current["plan"] and saved["pending"] == before["pending"]
    assert saved["closed"] == before["closed"] and sum(x["total"] for x in saved["experience"]) == before["samples"]
    assert read(first["revision"], target=copy)["records"] == old["records"]
    request({**stale, "workspaceKey": copy}, route="/api/apparel-followup", target=copy, expected=400)
    assert request() == current and request(route=IMPACT) == before
    # Changing sources archives active actions without transferring any old permissions.
    draft = {**scope, "revision": current["revision"], "plan": first["plan"], "impactKey": before["impactKey"]}
    updated = request(draft, key="switch-reviews")
    assert request(draft, key="switch-reviews") == updated
    assert request(route=IMPACT)["pending"] == 0
    archived = read(current["revision"])
    assert archived["records"] == saved["records"] and archived["experience"] == saved["experience"]
    entry = next(x for x in archived["records"] if x.get("objectName") == "隔日" and x.get("execution"))
    assert entry["pendingTask"] != entry["task"] == entry["execution"]["task"]
    assert entry["recorded"] < entry["execution"]["recorded"] and entry["observations"]
    assert request(target=copy)["plan"] is None and request(route=HISTORY, target=clone)["versions"] == []
    print("原号回查、方案变更影响、复制与恢复到新沙盒只读历史通过")

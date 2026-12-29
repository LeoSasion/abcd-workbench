"""Synthetic HTTP coverage of independently committed updates to existing tables."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from benchmark_large_data import (
    request_get_json, request_import_upload, request_json, request_json_error,
    temporary_dashboard_server, wait_import_job, wait_import_postprocess,
)
from apparel_review_plan import freshness
from field_equivalence_store import EquivalenceStore
from import_job_schema import IMPORT_EXECUTION_JOB_TABLE
from import_job_runtime import ImportRuntimeConflict
from import_update_batch import member_batches, pending_updates, start, update_batches, visible_pending_jobs
from product_hardening import AUDIT_EVENT_TABLE
from scripts.lib.regression_fixtures import TMP_ROOT
from scripts.lib.update_coverage_checks import test_owner_coverage, verify_copies
from workspace_database import workspace_database
from workspace_registry import DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY, resolve_workspace_store


def _peer_receipts(db, written, next_job, tables):
    """Upgrade, isolation and read cost, using only rolled-back fixture edits."""
    member = written["actor"], written["role"]
    batch_key = written["updateBatch"]["batchKey"]
    with patch("import_update_batch.written_version", side_effect=AssertionError("decision read scanned a peer")):
        pending = pending_updates(db, dict(zip("abc", tables)))
        assert visible_pending_jobs(db, member, pending) == {i["jobKey"] for i in pending}
        assert not visible_pending_jobs(db, ("other", member[1]), pending)
        assert not visible_pending_jobs(db, (member[0], "editor"), pending)
        assert not visible_pending_jobs(db, member, [dict(pending[0], jobKey="")])
        assert not visible_pending_jobs(db, member, [dict(pending[0], tableKey=tables[0])])
        for field in ("user_workspace_key", "workspace_key"):
            with patch.object(db, "descriptor", replace(db.descriptor, **{field: "elsewhere"})):
                assert not visible_pending_jobs(db, member, pending)

    for keep_stamp, edit in ((True, False), (True, True), (False, False)):
        db.execute("BEGIN TRANSACTION")
        try:
            fields = '{"updateVersion":null}' if keep_stamp else '{"updateVersion":null,"coverageVersion":null}'
            db.execute(f'''UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "结果JSON"=json_merge_patch("结果JSON", ?)
                           WHERE "任务键"=?''', [fields, written["jobKey"]])
            if edit:
                db.execute(f'''UPDATE "{tables[0]}" SET "金额"='777' ''')
            batch, = member_batches(db, member, batch_key)
            assert batch["canClose"]
            if keep_stamp and not edit:
                assert not batch.get("staleTables")
                start(db, next_job)
            else:
                assert batch["staleTables"] == tables[:1]
                try:
                    start(db, next_job)
                except ImportRuntimeConflict as exc:
                    assert exc.details["code"] == "IMPORT_UPDATE_CHANGED"
                else:
                    raise AssertionError("A missing or changed peer stamp allowed an old confirmation.")
        finally:
            db.rollback()


def test_import_update_batches():
    scope = DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY
    route = "/api/import-update-batches"
    with TemporaryDirectory(prefix="abcd-multi-update-", dir=TMP_ROOT) as temp:
        root = Path(temp)
        database = root / "main.sqlite"
        with temporary_dashboard_server(root, database) as base:
            def upload(key):
                path = root / "same.csv"
                path.write_text(f"单号,金额\n{key},100\n", encoding="utf-8")
                return request_import_upload(base, path, 15, request_key=f"upload-{key}")["upload"]["uploadToken"]

            def submit(payload, expected):
                job = request_json(base, "/api/import-jobs", payload, 15)["job"]
                return settle(job["jobKey"], expected)

            def settle(key, expected):
                result = wait_import_job(base, key, {"preview-ready", "succeeded", "failed", "canceled", "preview-stale"}, 20)
                assert result["job"]["status"] == expected, result
                return wait_import_postprocess(base, key, 20) if expected == "succeeded" else result

            def commit(job, expected="succeeded"):
                status, data = request_json_error(base, f"/api/import-jobs/{job['jobKey']}/commit",
                                                  {"planDigest": job["planDigest"]}, 15)
                if expected == "refused":
                    assert status == 409, data
                    return
                assert status in (200, 202), data
                settle(job["jobKey"], expected)

            def current():
                result = request_get_json(base, route + "?batchKey=" + intent["batchKey"], 15)
                assert (result["userWorkspaceKey"], result["workspaceKey"]) == scope
                return result["batches"][0]

            def pending(*keys):
                with workspace_database(store.descriptor, project_root=root, read_only=True,
                                        purpose="multi-update-test") as db:
                    return update_batches(db, {f"role-{index}": key for index, key in enumerate(keys)})

            def plan(key, table, replaces=""):
                batch = dict(intent)
                if replaces:
                    batch["replacesJobKey"] = replaces
                return dict(requestKey=key, uploadToken=upload(key), action="append", execution="preview",
                            tableKey=table, updateBatch=batch)

            def close_body(batch, request_key):
                return dict(batchKey=batch["batchKey"], digest=batch["digest"], requestKey=request_key, confirm=True,
                            userWorkspaceKey=scope[0], workspaceKey=scope[1])

            def close(body, expected=200):
                status, result = request_json_error(base, route + "/close", body, 15)
                assert status == expected, result
                return result

            tables = [submit(dict(requestKey=f"seed-{i}", execution="direct", action="create",
                                  uploadToken=upload(f"seed-{i}")), "succeeded")["importResult"]["tableKey"]
                      for i in range(3)]
            _, store = resolve_workspace_store(root, database, scope[1], expected_user_workspace_key=scope[0])
            first, second, third = tables
            intent = dict(batchKey="update_" + "a" * 32, tableKeys=list(reversed(tables)))
            single = plan("single", third)
            single.pop("updateBatch")
            submit(single, "preview-ready")
            assert request_get_json(base, route, 15)["batches"] == [] and not pending(*tables)
            def marker():
                result = request_get_json(base, "/api/apparel-review-plan?access=1", 15)
                return result["freshness"]

            initial = marker()
            spec = plan("preview-1", first)
            for bad in (dict(spec, execution="direct"), dict(spec, action="create"),
                        dict(spec, updateBatch=dict(intent, tableKeys=[first, first])),
                        dict(spec, updateBatch=dict(intent, tableKeys=[first, "missing"]))):
                code, result = request_json_error(base, "/api/import-jobs", bad, 15)
                assert code in (400, 409) and result["committed"] is False, result
            job1 = submit(spec, "preview-ready")["job"]
            assert submit(spec, "preview-ready")["job"]["jobKey"] == job1["jobKey"]
            changed = dict(spec, updateBatch=dict(intent, tableKeys=[first, second]))
            assert request_json_error(base, "/api/import-jobs", changed, 15)[0] == 409
            assert sum(i["status"] == "unplanned" for i in current()["items"]) == 2
            job2 = submit(plan("preview-2", second), "preview-ready")["job"]
            job3 = submit(plan("preview-3", third), "preview-ready")["job"]
            before = current()
            assert before["completed"] == 0 and not before["started"] and not pending(*tables)
            assert marker() == initial, "An unconfirmed preview must not invalidate decisions"
            original = f"/api/import-jobs/{job2['jobKey']}/receipt"
            assert request_get_json(base, original, 15)["batchKey"] == intent["batchKey"]
            with workspace_database(store.descriptor, project_root=root, purpose="batch-before-audit") as db:
                db.execute("BEGIN TRANSACTION")
                try:
                    def version():
                        return freshness(db, job1["actor"], job1["role"])

                    saved = version()
                    start(db, job1)
                    with patch("import_update_batch.written_version", side_effect=AssertionError("table scan")):
                        started = version()
                        assert saved != started
                        db.execute(f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "状态"=? WHERE "任务键"=?',
                                   ["failed", job1["jobKey"]])
                        assert version() != started
                finally:
                    db.rollback()
            assert marker() == initial
            # Only the clock changes. The durable job still reads preview-ready.
            with patch("import_job_runtime.import_record_is_expired", return_value=True):
                assert request_get_json(base, original, 15)["status"] == "preview-stale"
                assert all(i["status"] == "preview-stale" for i in current()["items"])
            assert current() == before
            verify_copies(root, database, scope, tables, [])
            commit(job1)
            partial = current()
            summary, = pending(second, third)
            assert partial["started"] and partial["completed"] == 1
            # The actor's confirmation is bound to live table versions. A
            # decision's lightweight summary alone cannot authorize closing.
            assert summary == dict(partial, digest=summary["digest"])
            close(close_body(summary, "summary-only"), 409)
            assert not pending(first, "unrelated")
            close(close_body(before, "outdated"), 409)
            with workspace_database(store.descriptor, project_root=root, purpose="multi-update-isolation") as db:
                assert member_batches(db, ("other", "owner")) == []
                assert member_batches(db, (job1["actor"], "editor")) == []
                _peer_receipts(db, job1, job2, tables)
                for field in ("user_workspace_key", "workspace_key"):
                    with patch.object(db, "descriptor", replace(db.descriptor, **{field: "another"})):
                        assert not update_batches(db)
                # Simulate a missing original receipt without committing any fixture corruption.
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "目标表键"=? WHERE "任务键"=?',
                               ["missing", job2["jobKey"]])
                    missing = update_batches(db, {"refunds": second})[0]
                    assert not missing["canClose"] and any(i["status"] == "unknown" for i in missing["items"])
                    try:
                        start(db, job3)
                    except ImportRuntimeConflict as error:
                        assert not error.details["committed"]
                    else:
                        raise AssertionError("A batch with a missing receipt accepted a stale confirmation.")
                finally:
                    db.rollback()
            assert request_json_error(base, "/api/import-jobs", plan("unrelated", second), 15)[0] == 409
            request_json(base, f"/api/import-jobs/{job2['jobKey']}/cancel", {}, 15)
            settle(job2["jobKey"], "canceled")
            assert pending(second)[0]["completed"] == 1
            canceled = marker()
            replacement = submit(plan("retry-2", second, job2["jobKey"]), "preview-ready")["job"]
            assert marker() != canceled
            with patch("dashboard_server.execute_staged_import", side_effect=RuntimeError("synthetic write failure")):
                commit(replacement, "failed")
            assert any(i["status"] == "failed" for i in pending(second)[0]["items"])
            unstamped = submit(plan("missing-proof", second, replacement["jobKey"]), "preview-ready")["job"]
            # Failure after executing the append must roll back both the rows
            # and its change token, leaving an ordinary confirmed retry safe.
            def checkpoint():
                with workspace_database(store.descriptor, project_root=root, read_only=True,
                                        purpose="write-rollback") as db, db.read_snapshot():
                    assert db.execute(f'SELECT COUNT(*) FROM "{second}"').fetchone()[0] == 1
                    assert not db.execute(f'''SELECT 1 FROM "{AUDIT_EVENT_TABLE}" WHERE "用户工作区键"=?
                        AND "沙盒工作区键"=? AND "作用域幂等键"=?''', [*scope, "missing-proof"]).fetchone()
                    return EquivalenceStore(db).get("source", second)

            token = checkpoint()
            with patch("import_update_batch.record_versions", side_effect=RuntimeError("synthetic stamp failure")):
                commit(unstamped, "failed")
            assert checkpoint() == token
            redo = submit(plan("redo-2", second, unstamped["jobKey"]), "preview-ready")["job"]
            commit(redo)
            assert current()["completed"] == 2 and not pending(first, second) and pending(third)
            verify_copies(root, database, scope, tables, [third])
            new3 = submit(plan("redo-3", third, job3["jobKey"]), "preview-ready")["job"]
            commit(job3, "refused")
            commit(new3)
            assert current()["completed"] == 3 and not pending(*tables)
            assert not request_get_json(base, route, 15)["batches"]
            verify_copies(root, database, scope, tables, [])
            with workspace_database(store.descriptor, project_root=root, read_only=True,
                                    purpose="all-updates-finished") as db, db.read_snapshot():
                with patch("import_update_batch.sha256_compact_sorted_json", side_effect=AssertionError("completed digest")):
                    assert not update_batches(db, {"input": first})

            intent = dict(batchKey="update_" + "b" * 32, tableKeys=tables)
            write = submit(plan("write-more", first), "preview-ready")["job"]
            abandoned = submit(plan("abandon", second), "preview-ready")["job"]
            commit(write)
            body = close_body(current(), "confirm-close")
            close(dict(body, confirm=False), 400)
            close(dict(body, workspaceKey="another"), 400)
            close(dict(body, userWorkspaceKey="another"), 400)
            receipt = close(body)
            assert receipt["batch"]["closed"] and receipt["batch"]["completed"] == 1
            assert current() == receipt["batch"] and not pending(*tables)
            verify_copies(root, database, scope, tables, [])
            replay = close(body)
            assert replay["audit"]["replayed"] and replay["audit"]["eventKey"] == receipt["audit"]["eventKey"]
            close(dict(body, digest="other"), 409)
            close(dict(body, requestKey="another"), 409)
            commit(abandoned, "refused")
            late = plan("late", third)
            assert request_json_error(base, "/api/import-jobs", late, 15)[0] == 409
            with store.connect(read_only=True, purpose="multi-update-final") as db:
                assert [db.execute(f'SELECT COUNT(*) FROM "{key}"').fetchone()[0] for key in tables] == [3, 2, 2]

            # Confirm a sibling, hold its queue dispatch, then append to a
            # previously merged table. Resuming the original request must
            # recheck under the worker lock even before the very last table.
            intent = dict(batchKey="update_" + "c" * 32, tableKeys=tables)
            merged = dict(plan("merged", first), action="merge", uniqueFields=["单号"], conflictRule="overwrite")
            commit(submit(merged, "preview-ready")["job"])
            queued = submit(plan("queued", second), "preview-ready")["job"]
            pending_body = close_body(current(), "before-race")
            from dashboard_server import schedule_persistent_import_job

            def defer_sibling(*args):
                return True if args[3] == queued["jobKey"] else schedule_persistent_import_job(*args)

            with patch("dashboard_server.schedule_persistent_import_job", side_effect=defer_sibling):
                accepted = request_json(base, f"/api/import-jobs/{queued['jobKey']}/commit",
                                        {"planDigest": queued["planDigest"]}, 15)
                assert accepted["job"]["status"] == "committing"
                assert not current()["canClose"]
                solo = plan("other-writer", first)
                solo.pop("updateBatch")
                commit(submit(solo, "preview-ready")["job"])
                assert current()["staleTables"] == [first]
            failure = settle(queued["jobKey"], "failed")["job"]
            assert failure["error"]["details"]["code"] == "IMPORT_UPDATE_CHANGED", failure
            stop = current()
            assert stop["canClose"] and stop["completed"] == 1 and pending(second, third)
            close(pending_body, 409)
            retry = plan("stale-retry", second, queued["jobKey"])
            status, rejected = request_json_error(base, "/api/import-jobs", retry, 15)
            assert status == 409 and rejected["code"] == "IMPORT_UPDATE_CHANGED"
            close(close_body(stop, "after-race"))
            with workspace_database(store.descriptor, project_root=root, read_only=True,
                                    purpose="check-queued-peer") as db, db.read_snapshot():
                assert [db.execute(f'SELECT COUNT(*) FROM "{key}"').fetchone()[0] for key in tables] == [5, 2, 2]
                assert not pending_updates(db, dict(zip("abc", tables)))
            # The disposable original is intentionally made incomplete only after
            # all other checks. A previously successful job has lost its receipt.
            with workspace_database(store.descriptor, project_root=root, purpose="synthetic-missing-update") as db:
                db.execute(f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "目标表键"=? WHERE "任务键"=?',
                           ["missing", job1["jobKey"]])
                db.commit()
            assert pending(first)[0]["items"][0]["status"] == "unknown"
            verify_copies(root, database, scope, tables, [first])
    test_owner_coverage()

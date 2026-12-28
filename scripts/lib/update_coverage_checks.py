"""Local DuckDB copies and owner-only proof of later complete replacements."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from benchmark_large_data import (
    request_get_json, request_import_upload, request_json, request_json_error,
    temporary_dashboard_server, wait_import_job, wait_import_postprocess,
)
from decision_review import pending_updates
from import_job_runtime import ImportRuntimeConflict
from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_STAGING_TABLE_PATTERN, IMPORT_UPLOAD_TABLE
import import_update_batch as batches
import import_update_coverage as coverage
from scripts.lib.regression_fixtures import TMP_ROOT
from workspace_database import database_table_names, workspace_database
from workspace_registry import (
    create_user_workspace, create_workspace, resolve_workspace_store, set_user_workspace_member,
)
from workspace_snapshot import create_workspace_snapshot, restore_workspace_snapshot

ROUTE = "/api/import-update-batches"
COVERAGE = ROUTE + "/coverage"


def verify_copies(root, control, scope, tables, expected):
    user, origin = scope
    options = dict(actor="local-owner", role="owner", source="regression")
    suffix = uuid4().hex[:10]

    def clone(source, prefix):
        return create_workspace(root, control, prefix + suffix, mode="clone", source_workspace_key=source,
                                user_workspace_key=user, request_key=prefix + suffix, **options)["key"]

    copy = clone(origin, "copy")
    snapshot = create_workspace_snapshot(root, control, user, origin, label="copy-" + suffix,
                                         request_key="snap-" + suffix, **options)
    restored = restore_workspace_snapshot(root, control, user, origin, snapshot["snapshotKey"],
                                          "restore-" + suffix, request_key="restore-" + suffix, **options)["workspace"]["key"]
    for key in (copy, restored, clone(copy, "next")):
        _, store = resolve_workspace_store(root, control, key, expected_user_workspace_key=user)
        with workspace_database(store.descriptor, project_root=root, read_only=True,
                                purpose="verify-copied-inputs") as db, db.read_snapshot():
            assert not any(IMPORT_STAGING_TABLE_PATTERN.fullmatch(name) for name in database_table_names(db))
            assert not batches.member_batches(db, ("local-owner", "owner"))
            bindings = {str(i): table for i, table in enumerate(tables)}
            values = pending_updates(db, bindings)
            assert sorted(item["tableKey"] for item in values) == sorted(expected)
            assert not any(item["jobKey"] for item in values)
            assert not pending_updates(db, {"single": "unrelated"})
            assert not db.execute(f'SELECT 1 FROM "{batches.TABLE}" WHERE {batches.SCOPE}', (user, key)).fetchone()
            assert not db.execute(f'SELECT 1 FROM "{IMPORT_UPLOAD_TABLE}" WHERE "沙盒工作区键"=?', [key]).fetchone()
            # Cache is local to this read transaction. A caller cannot mutate later evidence.
            values.clear()
            with patch.object(batches, "_batches", side_effect=AssertionError("duplicate snapshot read")):
                assert len(pending_updates(db, bindings)) == len(expected)
    return copy


def _verify_guards(root, store, member, proof, old_job, new_job):
    with workspace_database(store.descriptor, project_root=root, purpose="synthetic-coverage-boundaries") as db:
        mutations = [
            (f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "状态"=? WHERE "任务键"=?', [status, old_job["jobKey"]])
            for status in ("planning", "committing", "unrecognized", "preview-ready")
        ] + [
            (f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "目标表键"=? WHERE "任务键"=?', ["moved", old_job["jobKey"]]),
            (f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "文件摘要"=? WHERE "上传令牌"=?', ["0" * 64, new_job["uploadToken"]]),
            (f'UPDATE "{new_job["tableKey"]}" SET "日期"=?', ["2026-03-17"]),
        ]
        for statement, params in mutations:
            db.execute("BEGIN TRANSACTION")
            try:
                db.execute(statement, params)
                try:
                    coverage.preview(db, member, proof["gapKey"], proof["batchKey"])
                except ImportRuntimeConflict:
                    pass
                else:
                    raise AssertionError("Changed evidence still accepted")
            finally:
                db.rollback()


def test_owner_coverage():
    with TemporaryDirectory(prefix="update-coverage-", dir=TMP_ROOT) as folder:
        root = Path(folder)
        control = root / "main.sqlite"
        with temporary_dashboard_server(root, control) as base:
            first, second = uuid4().hex, uuid4().hex
            user, workspace = create_user_workspace(root, control, "核对交接", password=first)
            key, source = user["key"], workspace["key"]
            set_user_workspace_member(root, key, "operator", "合成更新员", "editor", password=second)

            def login(actor, secret):
                h = {"X-BI-User-Workspace-Key": key, "X-BI-Workspace-Key": source}
                token = request_json(base, "/api/user-workspaces/" + key + "/verify",
                                     dict(memberKey=actor, password=secret), 20, h)["token"]
                return {**h, "X-BI-User-Workspace-Token": token}

            owner, worker = login("local-owner", first), login("operator", second)

            def get(path, headers):
                return request_get_json(base, path, 20, headers=headers)

            def wait(job, state, headers):
                result = wait_import_job(base, job["jobKey"], {"succeeded", "failed", "preview-ready", "canceled"},
                                         30, headers=headers)
                assert result["job"]["status"] == state
                return wait_import_postprocess(base, job["jobKey"], 30, headers=headers) if state == "succeeded" else result

            def submit(headers, index, prefix, intent=None, amount=4):
                name = prefix + str(index)
                path = root / (name + ".csv")
                path.write_text(f"日期,店铺标记,金额\n2026-03-15,门店{index},{amount if intent else 80}\n", encoding="utf-8-sig")
                token = request_import_upload(base, path, 20, request_key="send-" + name, headers=headers)["upload"]["uploadToken"]
                body = dict(requestKey=name, uploadToken=token, execution="direct", action="create")
                if intent:
                    body.update(execution="preview", action="replace", tableKey=tables[index], updateBatch=intent)
                job = request_json(base, "/api/import-jobs", body, 20, headers)["job"]
                return wait(job, "preview-ready" if intent else "succeeded", headers)

            def prepare(headers, prefix, indices=(0, 1, 2), amount=4):
                intent = dict(batchKey="update_" + uuid4().hex, tableKeys=[tables[i] for i in indices])
                return [submit(headers, i, prefix, intent, amount)["job"] for i in indices]

            def commit(headers, job):
                request_json(base, "/api/import-jobs/" + job["jobKey"] + "/commit",
                             dict(planDigest=job["planDigest"]), 20, headers)
                wait(job, "succeeded", headers)

            tables = [submit(owner, i, "create")["importResult"]["tableKey"] for i in range(3)]
            old = prepare(worker, "pending")
            commit(worker, old[0])
            original = get(ROUTE, worker)["batches"][0]
            copied_key = verify_copies(root, control, (key, source), tables, tables[1:])
            copied = {**owner, "X-BI-Workspace-Key": copied_key}
            assert not get(COVERAGE, owner)["gaps"][0].get("batchKey")
            assert request_json_error(base, COVERAGE, {}, 20, worker)[0] == 403
            for job in old[1:]:
                request_json(base, "/api/import-jobs/" + job["jobKey"] + "/cancel", {}, 20, worker)
                wait(job, "canceled", worker)
            set_user_workspace_member(root, key, "operator", "合成更新员", "viewer")
            original_body = dict(batchKey=original["batchKey"], digest=original["digest"], requestKey="owner-close",
                                 userWorkspaceKey=key, workspaceKey=source, confirm=True)
            assert request_json_error(base, ROUTE + "/close", original_body, 20, owner)[0] == 404
            assert not get(ROUTE, owner)["batches"]

            for title, headers in [("local", owner), ("copy", copied)]:
                target = headers["X-BI-Workspace-Key"]
                jobs = prepare(headers, title)
                for job in jobs:
                    commit(headers, job)
                gap, = get(COVERAGE, headers)["gaps"]
                assert gap["copied"] == (title == "copy") and gap["batchKey"] == jobs[0]["updateBatch"]["batchKey"]
                assert sorted(gap["pendingTables"]) == sorted(tables[1:]) and original["batchKey"] not in str(gap)
                proof = get(COVERAGE + "?gapKey=" + gap["gapKey"] + "&batchKey=" + gap["batchKey"], headers)["preview"]
                _, store = resolve_workspace_store(root, control, target, expected_user_workspace_key=key)
                if title == "local":
                    _verify_guards(root, store, ("local-owner", "owner"), proof, old[1], jobs[0])
                body = dict(userWorkspaceKey=key, workspaceKey=target, confirm=True, requestKey="proof-" + title,
                            gapKey=gap["gapKey"], batchKey=gap["batchKey"], digest=proof["digest"])

                def post(payload):
                    return request_json_error(base, COVERAGE, payload, 20, headers)

                assert post(dict(body, confirm=False))[0] == 400
                assert post(dict(body, workspaceKey="wrong"))[0] == 400
                assert post(dict(body, digest="invalid"))[0] == 409
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(post, [body, body]))
                assert {status for status, _ in results} == {200}, results
                assert len({reply["audit"]["eventKey"] for _, reply in results}) == 1
                assert sum(reply["audit"]["replayed"] for _, reply in results) == 1
                assert get(COVERAGE + "?requestKey=" + body["requestKey"], headers)["receipt"] == results[0][1]["receipt"]
                assert post(dict(body, requestKey="another"))[0] == 409
                assert get(COVERAGE, headers)["gaps"] == []
                with workspace_database(store.descriptor, project_root=root, read_only=True,
                                        purpose="verify-independent-coverage") as db:
                    assert not pending_updates(db, dict(zip("abc", tables)))
                    if title == "local":
                        check, = batches.member_batches(db, ("operator", "editor"), original["batchKey"])
                        assert check["covered"] and not check["canClose"] and not check.get("closed")
                        assert [item["status"] for item in check["items"]] == ["succeeded", "canceled", "canceled"]

            # Two members interleave AB and AC. The untouched B still has a
            # valid target seal, but is no longer paired with the original A.
            set_user_workspace_member(root, key, "operator", "合成更新员", "editor")
            worker = login("operator", second)
            pair = prepare(worker, "pair", (0, 1), 5)
            commit(worker, pair[0])
            before, = get(ROUTE, worker)["batches"]
            other = prepare(owner, "other", (0, 2), 9)
            commit(owner, other[1])
            assert get(ROUTE, worker)["batches"] == [before], "Writing unrelated C affected AB"
            commit(owner, other[0])
            stale, = get(ROUTE, worker)["batches"]
            assert stale["staleTables"] == tables[:1] and stale["canClose"] and stale["completed"] == 1
            denied, error = request_json_error(base, "/api/import-jobs/" + pair[1]["jobKey"] + "/commit",
                                               dict(planDigest=pair[1]["planDigest"]), 20, worker)
            assert denied == 409 and error["code"] == "IMPORT_UPDATE_CHANGED" and error["committed"] is False
            _, origin = resolve_workspace_store(root, control, source, expected_user_workspace_key=key)
            with workspace_database(origin.descriptor, project_root=root, read_only=True,
                                    purpose="check-interleaved-batches") as db, db.read_snapshot():
                assert [int(db.execute(f'SELECT "金额" FROM "{t}"').fetchone()[0]) for t in tables] == [9, 4, 9]
                assert [i["tableKey"] for i in pending_updates(db, dict(zip("abc", tables)))] == tables[1:2]
            close = dict(original_body, batchKey=before["batchKey"], digest=before["digest"], requestKey="pair-close")
            assert request_json_error(base, ROUTE + "/close", close, 20, worker)[0] == 409
            close.update(digest=stale["digest"], requestKey="pair-after-check")
            receipt = request_json(base, ROUTE + "/close", close, 20, worker)
            assert receipt["batch"]["closed"] and receipt["batch"]["completed"] == 1
            for job in prepare(worker, "fresh", (0, 1), 12):
                commit(worker, job)
            assert get(ROUTE, worker)["batches"] == []
            historical, = get(ROUTE + "?batchKey=" + other[0]["updateBatch"]["batchKey"], owner)["batches"]
            assert historical["completed"] == 2 and not historical.get("staleTables")
            with workspace_database(origin.descriptor, project_root=root, read_only=True,
                                    purpose="check-fresh-batches") as db, db.read_snapshot():
                assert [int(db.execute(f'SELECT "金额" FROM "{t}"').fetchone()[0]) for t in tables] == [12, 12, 9]
                assert not pending_updates(db, dict(zip("abc", tables)))

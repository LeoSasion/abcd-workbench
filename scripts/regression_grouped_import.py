"""Run the first-import contract against disposable files and a real DuckDB transaction."""
import io
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import grouped_import as batch
import grouped_import_worker as worker
import import_job_runtime
from import_job_runtime import ImportRuntimeConflict, cancel_first_import_batch, pending_first_import_batch, persist_upload_stream
from storage_engine import WorkspaceStorageDescriptor
from workspace_bootstrap import create_empty_workspace_database
from workspace_database import workspace_database
from product_hardening import AuditEventSpec, run_audited_mutation


def rejects(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("expected refusal")


def check_reservation_subject(db, root, scope, upload_token):
    owner = dict(actor="tester", role="editor", source="frontend")
    key = "batch-subject-check"
    reservation = dict(user_workspace_key=scope[0], workspace_key=scope[1], batch_key=key)
    job = dict(**reservation, upload_token=upload_token, execution="preview", action="create",
               project_root=root, request_key="job-1")
    def reserve(subject):
        return batch.reserve_first_import_batch(db, **reservation, **subject, request_key="reserve-1")

    assert reserve(owner)["status"] == "reserved"
    initial = pending_first_import_batch(db, *scope, **owner)
    assert initial["activeJobs"] == 0 and initial["succeededFiles"] == 0

    def refused_job(batch_key):
        try:
            batch.create_import_job(db, **{**job, "batch_key": batch_key, "request_key": "job-2"}, **owner)
        except ImportRuntimeConflict as exc:
            assert exc.http_status == 409 and exc.details.get("committed") is False
        else:
            raise AssertionError("a refused import must not create a durable job")

    refused_job("")  # A single file cannot claim an occupied workspace.
    first, created = batch.create_import_job(db, **job, **owner)
    assert created
    for change in (dict(actor="another"), dict(role="owner"), dict(source="cli")):
        other = {**owner, **change}
        assert pending_first_import_batch(db, *scope, **other) is None
        for attempt in (
            lambda: reserve(other),
            lambda: batch.create_import_job(db, **job, **other),
            lambda: batch.create_import_job(db, **{**job, "request_key": "job-2"}, **other),
            lambda: cancel_first_import_batch(db, *scope, key, **other),
            lambda: batch.complete_first_import_batch(db, *scope, key, **other),
        ):
            try:
                attempt()
            except ImportRuntimeConflict as exc:
                assert exc.details == {"code": "IMPORT_SUBJECT_MISMATCH", "committed": False}
            else:
                raise AssertionError("another subject must not reuse or close the original batch")
    assert reserve(owner)["status"] == "active"
    replay, created = batch.create_import_job(db, **job, **owner)
    assert not created and replay["jobKey"] == first["jobKey"]
    processing = pending_first_import_batch(db, *scope, **owner)
    assert processing["activeJobs"] == 1 and processing["revision"] != initial["revision"]
    def release(state):
        return cancel_first_import_batch(db, *scope, key, **owner, expected_revision=state["revision"])

    rejects(lambda: release(processing))
    batch.update_import_job(db, first["jobKey"], *scope, status="failed", stage="failed")
    failed = pending_first_import_batch(db, *scope, **owner)
    assert failed["activeJobs"] == 0 and failed["revision"] != processing["revision"]
    rejects(lambda: release(initial))
    rejects(lambda: release(processing))
    assert release(failed)["status"] == "canceled"
    assert pending_first_import_batch(db, *scope, **owner) is None
    # The original tab can finish uploading after another tab released the batch.
    refused_job(key)
    refused_job(key)
    replay, created = batch.create_import_job(db, **job, **owner)
    assert not created and replay["jobKey"] == first["jobKey"] and replay["status"] == "failed"
    rejects(lambda: reserve(owner))
    rejects(lambda: batch.reserve_first_import_batch(db, **reservation, **owner, request_key="reserve-2"))
    rejects(lambda: batch.reserve_first_import_batch(
        db, **{**reservation, "batch_key": key + "-2"}, **owner, request_key="reserve-1"))


def check_released_batch_replay(desc, scope):
    owner = dict(actor="tester", role="editor", source="frontend")
    a, b, c = ("batch-recovery-" + x for x in "abc")

    def reserve(key, request=None):
        return batch.reserve_first_import_batch(db, user_workspace_key=scope[0], workspace_key=scope[1],
            batch_key=key, request_key=request or key + ":reserve:0", **owner)

    def release(key):
        state = pending_first_import_batch(db, *scope, **owner)
        assert state["batchKey"] == key
        assert cancel_first_import_batch(db, *scope, key, expected_revision=state["revision"],
                                         **owner)["status"] == "canceled"

    with workspace_database(desc, project_root=ROOT, purpose="regression") as db:
        reserve(a)
        release(a)
        db.commit()
        # A rollback must leave the original single-row reservation intact.
        reserve(b)
        db.rollback()
        assert cancel_first_import_batch(db, *scope, a, **owner)["status"] == "canceled"
        reserve(b)
        release(b)
        db.commit()
    with workspace_database(desc, project_root=ROOT, purpose="regression") as db:
        # A stale tab lost A's first HTTP response. Neither key may resurrect it.
        rejects(lambda: reserve(a))
        rejects(lambda: reserve(a, "new-request"))
        rejects(lambda: reserve(c, a + ":reserve:0"))
        assert cancel_first_import_batch(db, *scope, b, **owner)["status"] == "canceled"
        assert reserve(c)["status"] == "reserved"
        rejects(lambda: reserve(b))
        assert reserve(c)["batchKey"] == c
        db.commit()
    print("Released reservation replay OK: rollback, reopen, both stale keys and fresh reservation")


def check_concurrent_release(desc, root, scope):
    owner = dict(actor="tester", role="editor", source="frontend")
    key = "batch-concurrent-release"
    reservation = dict(user_workspace_key=scope[0], workspace_key=scope[1], batch_key=key, **owner)

    def enqueue(db, index):
        job, created = batch.create_import_job(db, **reservation, upload_token=uploads[index],
            execution="preview", action="create", project_root=root, request_key=f"job-{index}")
        assert created
        return job

    def pending(db):
        return pending_first_import_batch(db, *scope, **owner)

    def expect_conflict(fn):
        try:
            fn()
        except ImportRuntimeConflict as exc:
            assert exc.details["code"] == "IMPORT_FIRST_BATCH_CHANGED"
            assert exc.details["committed"] is False
        else:
            raise AssertionError("a stale transaction must not release or enqueue")

    with (
        workspace_database(desc, project_root=ROOT, purpose="regression") as first,
        workspace_database(desc, project_root=ROOT, purpose="regression") as second,
        patch.object(import_job_runtime, "now_text", return_value=import_job_runtime.now_text()),
    ):
        data = b"item,amount\nA,10"
        uploads = [persist_upload_stream(first, root, *scope, f"file-{i}.csv", io.BytesIO(data), len(data),
            request_key=f"upload-{i}", max_body_bytes=4096)["uploadToken"] for i in range(3)]
        batch.reserve_first_import_batch(first, **reservation, request_key="reserve")
        job = enqueue(first, 0)
        batch.update_import_job(first, job["jobKey"], *scope, status="preview-ready", stage="preview-ready")
        first.commit()

        # An already active batch must conflict even if timestamps are identical.
        first.execute("BEGIN TRANSACTION")
        revision = pending(first)["revision"]
        job = enqueue(second, 1)
        second.commit()
        assert pending(second)["activeJobs"] == 1
        expect_conflict(lambda: cancel_first_import_batch(first, *scope, key, **owner, expected_revision=revision))
        first.rollback()
        assert pending(first)["activeJobs"] == 1

        # Conversely, a job opened before the release cannot enter afterwards.
        batch.update_import_job(first, job["jobKey"], *scope, status="preview-ready", stage="preview-ready")
        first.commit()
        second.execute("BEGIN TRANSACTION")
        revision = pending(second)["revision"]
        cancel_first_import_batch(first, *scope, key, **owner, expected_revision=revision)
        first.commit()
        expect_conflict(lambda: enqueue(second, 2))
        second.rollback()
        assert pending(second) is None
        assert second.execute(
            f'SELECT COUNT(*) FROM "{batch.IMPORT_EXECUTION_JOB_TABLE}" '
            'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "首次批次键" = ?', (*scope, key),
        ).fetchone()[0] == 2
    print("Concurrent batch release OK: both transaction orders")


def run(db, root, scope):
    items = []
    for i, data in enumerate(["编号,金额\n001,4\n002,5", "金额,编号\n6,001", "编号,账号\n001,小店"]):
        data = data.encode()
        u = persist_upload_stream(db, root, *scope, f"数据{i}.csv", io.BytesIO(data), len(data),
                                  request_key=f"up-{i}", max_body_bytes=4096)
        items.append(dict(uploadToken=u["uploadToken"], folder="订单" if i != 2 else "账号"))
    db.commit()
    db.execute("BEGIN TRANSACTION")
    check_reservation_subject(db, root, scope, items[0]["uploadToken"])
    db.rollback()
    op = Mock()
    actor = ("tester", "owner")
    intent = dict(batchKey="group-regression-001", files=items)
    p = batch.preview(db, root, scope, intent, actor, op)
    assert [g["indexes"] for g in p["plan"]] == [[0, 1], [2]]
    assert not batch.get_table_modules(db)
    rejects(lambda: batch.preview(db, root, (scope[0], "other"), intent, actor, op))
    rejects(lambda: batch.preview(db, root, ("other", scope[1]), intent, actor, op))
    rejects(lambda: batch.preview(db, root, scope, {**intent, "files": items*2}, actor, op))
    def execute(conn, plan=p["plan"], who=actor):
        return batch.apply(conn, root, scope, intent, who, op, batch.BatchImportEngine(), plan, p["token"])
    rejects(lambda: execute(db, plan=p["plan"][:1]))
    rejects(lambda: execute(db, who=("other", "owner")))
    with patch.object(batch.time, "time", return_value=int(p["token"].split(".")[0]) + 1):
        rejects(lambda: execute(db))
    db.commit()
    spec = AuditEventSpec(event_key="batch-event", request_key="batch-request", user_workspace_key=scope[0],
                          workspace_key=scope[1], actor=actor[0], role=actor[1], source="frontend",
                          object_type="import", object_key=intent["batchKey"], action="create")
    op.check_canceled.side_effect = [None, None, InterruptedError()]
    try:
        run_audited_mutation(db, spec, execute)
        raise AssertionError("expected cancellation")
    except InterruptedError:
        assert not db.in_transaction
    assert not batch.get_table_modules(db)
    op.check_canceled.side_effect = None
    rows = run_audited_mutation(db, spec, execute).value
    db.commit()
    assert run_audited_mutation(db, spec, execute).replayed
    assert len(rows) == 3 and [x["result"]["afterRows"] for x in rows] == [2, 3, 1]
    assert [x["result"]["action"] for x in rows] == ["created", "append", "created"]
    table = rows[0]["result"]["tableKey"]
    assert [tuple(r) for r in db.execute(f'SELECT "编号","金额" FROM "{table}" ORDER BY id')] == [
        ("001", "4"), ("002", "5"), ("001", "6")]
    rejects(lambda: batch.preview(db, root, scope, intent, actor, op))
    print("Grouped import OK: scope, tamper, rollback, duplicate preservation, reordered columns and replay")


def worker_check(desc, root, scope, stress=False):
    count = 23 if stress else 2
    with workspace_database(desc, project_root=ROOT, purpose="regression") as db:
        items = []
        for i in range(count):
            key = i // 6
            header = ",".join(f"字段{key}_{j}" for j in range(48))
            data = (header + "\n" + "".join(
                f"{i:02}{r:018}," + (f"{r%50000:05},")*46 + "2025-03-05 20:00:00\n"
                for r in range(54000 if stress else 2))).encode()
            upload = persist_upload_stream(db, root, *scope, f"测试{i}.csv", io.BytesIO(data), len(data),
                                           request_key=f"stress-up-{i}", max_body_bytes=80000000)
            items.append(dict(uploadToken=upload["uploadToken"], folder=f"测试{key}"))
        db.commit()
        op = Mock()
        intent = dict(batchKey="batch-worker-test", files=items)
        seal = batch.preview(db, root, scope, intent, ("tester", "owner"), op)
        if not stress:
            # A valid header can still fail validation during staging.
            empty = b"amount,code\n"
            upload = persist_upload_stream(db, root, *scope, "empty.csv", io.BytesIO(empty), len(empty),
                                           request_key="empty", max_body_bytes=4096)
            db.commit()
            invalid = dict(intent, files=[items[0], dict(uploadToken=upload["uploadToken"], folder="")])
            invalid_seal = batch.preview(db, root, scope, invalid, ("tester", "owner"), op)
    spec = AuditEventSpec(request_key="worker-request", user_workspace_key=scope[0], workspace_key=scope[1],
                          actor="tester", role="owner", source="frontend", object_type="first-import-batch",
                          object_key=intent["batchKey"], action="create")
    body = dict(intent=intent, confirm=True, **seal)
    lookup = {**body, "confirm": False, "replayOnly": True}
    if not stress:
        assert worker.replay_only_request(body) is False
        assert worker.replay_only_request(lookup) is True
        for flags in ({}, {"confirm": False}, {"confirm": 1}, {"confirm": True, "replayOnly": True},
                      {"confirm": True, "replayOnly": 0}, {"confirm": False, "replayOnly": 1}):
            rejects(lambda: worker.replay_only_request(flags))
        rejects(lambda: worker.execute(desc, root, spec, {**body, "plan": []}, op))
        rejects(lambda: worker.execute(desc, root, spec, dict(intent=invalid, confirm=True, **invalid_seal), op))
        op.set_cancelable.side_effect = InterruptedError()
        try:
            worker.execute(desc, root, spec, body, op)
            raise AssertionError("expected rollback on parent cancellation")
        except InterruptedError:
            pass
        # A dropped response can also mean the previous attempt rolled back.
        # Looking for a receipt must never authorize a fresh write.
        op.set_cancelable.side_effect = None
        rejects(lambda: worker.execute(desc, root, spec, lookup, op))
        with workspace_database(desc, project_root=ROOT, purpose="regression") as db:
            assert not batch.get_table_modules(db)
            assert not batch.receipts(db, scope, intent["batchKey"])
    result, rows = worker.execute(desc, root, spec, body, op)
    assert not result.replayed and len(rows) == count
    assert sum(r["result"]["importedRows"] for r in rows) == count * (54000 if stress else 2)
    replay, saved = worker.execute(desc, root, spec, body, op)
    assert replay.replayed and saved == rows
    replay, saved = worker.execute(desc, root, spec, lookup, op)
    assert replay.replayed and saved == rows
    if not stress:
        rejects(lambda: worker.execute(desc, root, replace(spec, actor="another"), lookup, op))
        rejects(lambda: worker.execute(desc, root, replace(spec, details={"manifest": "different"}), lookup, op))
    print("Isolated grouped writer OK", count, "files")


if __name__ == "__main__":
    scope = ("owner-test", "batch")
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="batch-", dir=ROOT / "tmp") as temp:
        path = Path(temp)
        recovery = WorkspaceStorageDescriptor("duckdb", path / "recovery.duckdb", *scope)
        create_empty_workspace_database(recovery)
        check_released_batch_replay(recovery, scope)
        race = WorkspaceStorageDescriptor("duckdb", path / "race.duckdb", *scope)
        create_empty_workspace_database(race)
        check_concurrent_release(race, path, scope)
        desc = WorkspaceStorageDescriptor("duckdb", path / "group.duckdb", *scope)
        create_empty_workspace_database(desc)
        with workspace_database(desc, project_root=ROOT, purpose="regression") as db:
            run(db, path, scope)
        desc = WorkspaceStorageDescriptor("duckdb", path / "worker.duckdb", *scope)
        create_empty_workspace_database(desc)
        worker_check(desc, path, scope, "--stress" in sys.argv)

"""Measure pending decisions and a batch-start transaction in a disposable DuckDB only."""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import decision_review
import import_job_runtime as jobs
import import_update_batch as batches
from scripts.lib.regression_fixtures import TMP_ROOT, create_regression_database
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import workspace_database

BINDINGS = dict(orders="a", sales="b", funds="c")
SCOPE = ("user-main", "main")


def seed(db, first, stop, *, preview=False):
    status = "preview-ready" if preview else "succeeded"
    db.execute(f'''INSERT INTO "{batches.TABLE}" (owner_key, workspace_key, batch_key, member_key, member_role, jobs, started)
        SELECT 'user-main', 'main', 'update_'||lpad(i::varchar,32,'0'), 'local-owner', 'owner',
        json_object('a','job-a-'||i,'b','job-b-'||i,'c','job-c-'||i), ? FROM range(?,?) AS ids(i)''',
        [not preview, first, stop])
    db.execute(f'''INSERT INTO "{jobs.IMPORT_EXECUTION_JOB_TABLE}" ("任务键","上传令牌","用户工作区键","沙盒工作区键",
        "请求幂等键","操作键","执行方式","导入动作","目标表键","意图摘要","暂存表名","更新批次JSON","状态","阶段",
        "运行实例键","创建时间","更新时间","过期时间")
        SELECT 'job-'||k||'-'||i,'synthetic','user-main','main','req-'||k||'-'||i,'op-'||k||'-'||i,
        'preview','replace',k,'intent','',json_object('batchKey','update_'||lpad(i::varchar,32,'0'),
        'tableKeys',json_array('a','b','c')), ?, ?, 'synthetic',now(),now(),now()
        FROM range(?,?) AS ids(i) CROSS JOIN (VALUES ('a'),('b'),('c')) AS keys(k)''',
        [status, status, first, stop])
    db.commit()


def measure(call, repetitions):
    samples = []
    for _ in range(repetitions):
        before = perf_counter()
        call()
        samples.append(round((perf_counter() - before) * 1000, 3))
    return dict(medianMs=statistics.median(samples), samplesMs=samples)


def sample(desc, count, repetitions):
    with workspace_database(desc, project_root=ROOT, purpose="update-history-read", read_only=True) as db:
        def pending():
            # A fresh snapshot per sample. Don't benchmark the per-snapshot memo.
            with db.read_snapshot():
                assert decision_review.pending_updates(db, BINDINGS) == []

        with patch.object(batches, "sha256_compact_sorted_json", wraps=batches.sha256_compact_sorted_json) as counter:
            pending()
            digests = counter.call_count
        read = measure(pending, repetitions)

    with workspace_database(desc, project_root=ROOT, purpose="update-history-write") as db:
        job = dict(userWorkspaceKey=SCOPE[0], workspaceKey=SCOPE[1], actor="local-owner", role="owner",
                   jobKey="job-a-99999", tableKey="a", source="frontend", action="replace", execution="preview",
                   batchKey="", updateBatch=dict(batchKey="update_" + str(99999).zfill(32), tableKeys=["a", "b", "c"]))

        def write():
            db.execute("BEGIN TRANSACTION")
            try:
                batches.start(db, job)
            finally:
                db.rollback()

        write()
        started = measure(write, repetitions)
    return dict(batches=count, digests=digests, read=read, startRollback=started)


def benchmark(rounds, repetitions):
    if TMP_ROOT.resolve() != TMP_ROOT or min(rounds, repetitions) < 1:
        raise ValueError("需要隔离目录和正数轮次")
    TMP_ROOT.mkdir(exist_ok=True)
    results = []
    with TemporaryDirectory(prefix="update-history-", dir=TMP_ROOT) as folder:
        path = create_regression_database(Path(folder) / "history.duckdb")
        desc = WorkspaceStorageDescriptor("duckdb", path, *SCOPE)
        with workspace_database(desc, project_root=ROOT, purpose="update-history-init") as db:
            jobs.ensure_import_runtime_tables(db)
            batches._ensure(db)
            seed(db, 99999, 100000, preview=True)
        previous = 0
        for count in (0, 100, 1000, 5000):
            if count:
                with workspace_database(desc, project_root=ROOT, purpose="update-history-seed") as db:
                    seed(db, previous, count)
            previous = count
            for index in range(rounds):
                results.append(dict(round=index + 1, **sample(desc, count, repetitions)))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--repetitions", type=int, default=20)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.rounds, args.repetitions), indent=2))

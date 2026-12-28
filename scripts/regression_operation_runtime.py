from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path
from queue import Queue
from threading import Event, Timer
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SUBJECT = {"actor": "owner-a", "role": "owner"}

from web_agent.runs import (  # noqa: E402
    ACTIVE_RUN_STATUSES,
    RUN_CANCELED,
    RUN_FAILED,
    RUN_SUCCEEDED,
    RUN_TIMED_OUT,
    TERMINAL_RUN_STATUSES,
    WebAgentRunStore,
    connect as connect_web_agent_database,
    mark_canceled,
)
from operation_runtime import (  # noqa: E402
    ACTIVE_STATUSES,
    MAX_WORKER_INPUT_BYTES,
    InlineBackend,
    OperationCanceled,
    OperationContext,
    OperationNotFound,
    OperationRegistry,
    OperationTimedOut,
    OperationScheduler,
    OperationValidationError,
    ProcessBackend,
    TaskHandlerDefinition,
    TaskHandlerRegistry,
    TaskSpec,
    TERMINAL_STATUSES,
    ThreadBackend,
    WORKER_ENVELOPE_SCHEMA,
    operation_idempotency_intent_digest,
)
from operation_handlers import operation_echo, operation_wait  # noqa: E402
from dashboard_server import validate_web_agent_task_membership  # noqa: E402
from runtime_dependencies import load_duckdb  # noqa: E402
from workspace_registry import set_user_workspace_member  # noqa: E402


assert ACTIVE_RUN_STATUSES is ACTIVE_STATUSES
assert TERMINAL_RUN_STATUSES is TERMINAL_STATUSES

assert operation_idempotency_intent_digest({"n": 2.0, "a": "样本"}) == (
    "sha256:70b67d19fd8d87e7ca00e3388cca32da7e54dcaeab68afe4e4268ed9c90481d4"
)
for unsupported_value in (float("nan"), Path("tmp")):
    try:
        operation_idempotency_intent_digest({"value": unsupported_value})
    except OperationValidationError as error:
        assert str(error) == "幂等意图必须可稳定序列化为 JSON"
    else:
        raise AssertionError(f"Invalid operation intent was digested: {unsupported_value!r}")


def assert_bounded_worker_output() -> None:
    class RecordingStream(BytesIO):
        def __init__(self, data: bytes) -> None:
            super().__init__(data)
            self.read_sizes: list[int] = []

        def readline(self, size: int = -1) -> bytes:
            self.read_sizes.append(size)
            return super().readline(size)

    for channel in ("stdout", "stderr"):
        for suffix, expected_events, expected_sizes in (
            (b"x", [(channel, b"x")], [6, 2, 1]),
            (b"x" * 64, [("overflow", channel.encode("ascii"))], [6, 2]),
        ):
            stream = RecordingStream(b"abc\n" + suffix)
            messages: Queue[tuple[str, bytes]] = Queue()
            ProcessBackend._read_stream(stream, channel, messages, byte_limit=5)
            expected = [(channel, b"abc\n"), *expected_events, (f"{channel}-closed", b"")]
            assert stream.closed
            assert [messages.get_nowait() for _ in expected] == expected
            assert messages.empty()
            assert stream.read_sizes == expected_sizes, stream.read_sizes


def assert_worker_input_boundary() -> None:
    backend = ProcessBackend(max_workers=1)
    registry = TaskHandlerRegistry(iter([
        TaskHandlerDefinition(kind="operation-echo", allowed_backends=frozenset({"process"})),
    ]))
    scheduler = OperationScheduler(handler_registry=registry, backends={"process": backend})

    def submit_at_size(operation_key: str, byte_count: int) -> dict:
        spec_arguments = {
            "operation_key": operation_key,
            "user_workspace_key": "user-boundary",
            "workspace_key": "sandbox-boundary",
            "kind": "operation-echo",
            "timeout_seconds": 20,
            "backend_policy": "process",
            **SUBJECT,
        }
        preview = TaskSpec.create(**spec_arguments, payload={"text": "界"})
        envelope_size = len(json.dumps({
            "schema": WORKER_ENVELOPE_SCHEMA,
            "task": preview.to_dict(),
            "trustedContext": {},
        }, ensure_ascii=False).encode("utf-8"))
        text = "界" + "x" * (byte_count - envelope_size)
        task = TaskSpec.create(**spec_arguments, payload={"text": text})
        _, created = scheduler.submit(task, dispatch=True)
        assert created
        return scheduler.wait("user-boundary", "sandbox-boundary", operation_key, timeout=10, **SUBJECT)

    try:
        with patch("operation_runtime.subprocess.Popen", wraps=subprocess.Popen) as launcher:
            oversized = submit_at_size("worker_input_oversized", MAX_WORKER_INPUT_BYTES + 1)
            assert oversized["status"] == RUN_FAILED and oversized["error"]["code"] == "OPERATION_INVALID"
            assert oversized["error"]["message"] == "TaskSpec 超过 Worker 输入上限"
            launcher.assert_not_called()

            at_limit = submit_at_size("worker_input_at_limit", MAX_WORKER_INPUT_BYTES)
            assert at_limit["status"] == RUN_SUCCEEDED
            assert at_limit["result"]["echo"]["text"].startswith("界")
            launcher.assert_called_once()
    finally:
        scheduler.shutdown()

    received = subprocess.run(
        [sys.executable, str(backend.worker_path)], cwd=ROOT,
        input=b"x" * (MAX_WORKER_INPUT_BYTES + 1), capture_output=True, timeout=10,
    )
    assert received.returncode == 1, received.stderr
    failure = json.loads(received.stdout)
    assert failure["type"] == "error" and failure["error"]["code"] == "OPERATION_INVALID"
    assert failure["error"]["message"] == "TaskSpec 超过 Worker 输入上限"


def assert_process_result_settlement() -> None:
    backend = ProcessBackend(max_workers=1)
    handlers = TaskHandlerRegistry(iter([
        TaskHandlerDefinition(kind="operation-echo", allowed_backends=frozenset({"process"}), writes=True),
    ]))
    scheduler = OperationScheduler(handler_registry=handlers, backends={"process": backend})
    original_succeed = OperationContext.succeed

    def settle_after_result(context, result):
        action = context.task_spec.payload["action"]
        assert result == {"echo": {"action": action}}
        assert not backend.is_active(context.identity)
        if action == RUN_TIMED_OUT:
            with context.registry._lock:
                state = context.registry._state(context.identity, context._generation)
                state.queued_monotonic = time.monotonic() - state.timeout_seconds
        else:
            assert scheduler.cancel(*context.identity, **SUBJECT)["status"] == "canceling"
        return original_succeed(context, result)

    try:
        with patch.object(OperationContext, "succeed", new=settle_after_result):
            for status, code in ((RUN_TIMED_OUT, "OPERATION_TIMED_OUT"), (RUN_CANCELED, "OPERATION_CANCELED")):
                task = TaskSpec.create(
                    operation_key=f"settlement-{status}",
                    user_workspace_key="user-a", workspace_key="sandbox-a", kind="operation-echo",
                    payload={"action": status}, timeout_seconds=20, backend_policy="process", **SUBJECT,
                )
                identity = (task.scope.user_workspace_key, task.scope.workspace_key, task.operation_key)
                scheduler.submit(task, dispatch=True)
                receipt = scheduler.wait(*identity, timeout=5, **SUBJECT)
                assert receipt["status"] == status and receipt["result"] == {}
                assert receipt["error"]["code"] == code
                assert receipt["error"]["requiresReview"] == (status == RUN_TIMED_OUT)
                assert receipt["cancelRequested"] == (status == RUN_CANCELED)
                assert [event["type"] for event in scheduler.events(*identity, **SUBJECT)] == [
                    "queued", "started", "progress", *(["cancel-requested"] if status == RUN_CANCELED else []), status,
                ]
    finally:
        scheduler.shutdown()


def assert_process_worker_input_lifecycle() -> None:
    native_popen = subprocess.Popen
    dispatched = []
    open_inputs = []
    pipe_errors = []

    class RecordedInput:
        def __init__(self, stream, child, case, before_write=None):
            self.stream = stream
            self.child = child
            self.case = case
            self.before_write = before_write

        @property
        def closed(self):
            return self.stream.closed

        def write(self, value):
            if self.before_write is not None:
                self.before_write()
            try:
                written = self.stream.write(value)
            except OSError:
                pipe_errors.append(self.case)
                raise
            dispatched.append(self.case)
            return written

        def close(self):
            self.stream.close()
            # On the old path, allow the actual worker to finish handling the input.
            self.child.wait(timeout=8)

    for case, status, error_code in (
        ("cancel", RUN_CANCELED, "OPERATION_CANCELED"),
        ("timeout", RUN_TIMED_OUT, "OPERATION_TIMED_OUT"),
        ("invalid", RUN_FAILED, "OPERATION_INVALID"),
        ("shutdown", RUN_CANCELED, "OPERATION_CANCELED"),
        ("broken-pipe", RUN_FAILED, "OPERATION_FAILED"),
        ("registered-cancel", RUN_CANCELED, "OPERATION_CANCELED"),
    ):
        after_registration = case in {"broken-pipe", "registered-cancel"}
        child_spawned = Event()
        reached_input_boundary = Event()
        release_worker = Event()
        shutdown_reached_executor = Event()
        children = []

        def validate_after_spawn(_task):
            if child_spawned.is_set():
                raise OperationValidationError("Synthetic worker validation failure")

        backend = ProcessBackend(max_workers=1, task_validator=validate_after_spawn if case == "invalid" else None)
        handlers = TaskHandlerRegistry(iter([
            TaskHandlerDefinition(kind="operation-echo", allowed_backends=frozenset({"process"}), writes=True),
        ]))
        scheduler = OperationScheduler(handler_registry=handlers, backends={"process": backend})
        executor_shutdown = backend._executor.shutdown

        def pause_before_input():
            reached_input_boundary.set()
            assert release_worker.wait(8), "The test did not release the started child"

        def spawn_worker(*args, **kwargs):
            child = native_popen(*args, **kwargs)
            children.append(child)
            child.stdin = RecordedInput(child.stdin, child, case, pause_before_input if after_registration else None)
            child_spawned.set()
            if not after_registration:
                pause_before_input()
            return child

        def observe_executor_shutdown(*args, **kwargs):
            shutdown_reached_executor.set()
            return executor_shutdown(*args, **kwargs)

        task = TaskSpec.create(
            operation_key=f"worker-input-{case}", user_workspace_key="user-a", workspace_key="sandbox-a",
            kind="operation-echo", payload={"text": "x" * 65536 if after_registration else "synthetic"},
            timeout_seconds=20, backend_policy="process", **SUBJECT,
        )
        identity = (task.scope.user_workspace_key, task.scope.workspace_key, task.operation_key)
        try:
            with (
                patch("operation_runtime.subprocess.Popen", side_effect=spawn_worker),
                patch.object(backend._executor, "shutdown", side_effect=observe_executor_shutdown),
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                scheduler.submit(task, dispatch=True)
                shutdown = None
                try:
                    assert reached_input_boundary.wait(5), "The native worker did not reach the input boundary"
                    assert backend.is_active(identity) is after_registration
                    if case == "shutdown":
                        shutdown = pool.submit(scheduler.shutdown)
                        assert shutdown_reached_executor.wait(5), "Shutdown never reached the blocked launcher"
                    elif status == RUN_CANCELED:
                        assert scheduler.cancel(*identity, **SUBJECT)["status"] == "canceling"
                    elif case == "broken-pipe":
                        child = children[0]
                        child.terminate()
                        child.wait(timeout=5)
                    elif status == RUN_TIMED_OUT:
                        context = scheduler.context(*identity, **SUBJECT)
                        with context.registry._lock:
                            state = context.registry._state(identity, context._generation)
                            state.queued_monotonic = time.monotonic() - state.timeout_seconds
                    if after_registration:
                        assert children[0].poll() is not None
                finally:
                    release_worker.set()
                if shutdown is None:
                    receipt = scheduler.wait(*identity, timeout=10, **SUBJECT)
                else:
                    shutdown.result(timeout=10)
                    receipt = scheduler.get(*identity, **SUBJECT)
            assert receipt["status"] == status and receipt["result"] == {}, (case, receipt["status"])
            assert receipt["error"]["code"] == error_code
            assert receipt["error"]["requiresReview"] == (status == RUN_TIMED_OUT)
            assert [event["type"] for event in scheduler.events(*identity, **SUBJECT)] == [
                "queued", "started", *(["cancel-requested"] if status == RUN_CANCELED else []), status,
            ]
            assert not backend.is_active(identity)
            [child] = children
            assert child.poll() is not None
            if not child.stdin.closed:
                open_inputs.append(case)
            drain_deadline = time.monotonic() + 2
            while (not child.stdout.closed or not child.stderr.closed) and time.monotonic() < drain_deadline:
                time.sleep(0.01)
            assert child.stdout.closed and child.stderr.closed
        finally:
            scheduler.shutdown()
            for child in children:
                for stream in (child.stdin.stream, child.stdout, child.stderr):
                    if not stream.closed:
                        stream.close()

    assert dispatched == [], f"A stopped operation reached the worker's input: {dispatched}"
    assert open_inputs == [], f"The parent did not close worker input after: {open_inputs}"
    assert pipe_errors == ["broken-pipe", "registered-cancel"], pipe_errors


assert_bounded_worker_output()
assert_worker_input_boundary()
assert_process_result_settlement()
assert_process_worker_input_lifecycle()


def assert_thread_queue_retirement(store: WebAgentRunStore | None) -> None:
    running = Event()
    release = Event()
    checks: list[str] = []
    policy = "durable" if store else "memory"

    def execute(context, payload):
        assert payload["block"], "retired queued work must never execute"
        running.set()
        assert release.wait(8)
        return {}

    backend = ThreadBackend(
        max_workers=1,
        task_validator=lambda spec: checks.append(spec.operation_key),
    )
    scheduler = OperationScheduler(
        durable_store=store,
        handler_registry=TaskHandlerRegistry(iter([
            TaskHandlerDefinition("thread-retirement", execute=execute, allowed_backends=frozenset({"thread"})),
        ])),
        backends={"thread": backend},
    )

    def submit(label: str, *, timeout: float = 10, block: bool = False) -> tuple[str, str, str]:
        key = f"thread_{policy}_{label}"
        _, created = scheduler.submit(TaskSpec.create(
            operation_key=key, user_workspace_key="user-a", workspace_key="sandbox-a",
            kind="thread-retirement", timeout_seconds=timeout, backend_policy="thread",
            persistence_policy=policy,
            payload={"block": block, "_agentRun": {"sessionKey": "session-retirement", "workflowKey": key}},
            **SUBJECT,
        ), dispatch=True)
        assert created
        return "user-a", "sandbox-a", key

    try:
        blocker = submit("first", block=True)
        assert running.wait(4)
        expired = submit("expired", timeout=0.05)
        timed_out = scheduler.wait(*expired, timeout=4, **SUBJECT)
        assert timed_out["status"] == RUN_TIMED_OUT
        assert timed_out["error"]["code"] == "OPERATION_TIMED_OUT"
        deadline = time.monotonic() + 2
        while backend.is_active(expired) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not backend.is_active(expired)
        canceled = submit("canceled")
        assert scheduler.cancel(*canceled, **SUBJECT)["status"] == RUN_CANCELED
        assert not backend.is_active(canceled)
        enqueued = Event()
        allow_publication = Event()
        original_submit = backend._executor.submit

        def delay_future_publication(execute):
            future = original_submit(execute)
            enqueued.set()
            assert allow_publication.wait(4)
            return future

        before_publication = "user-a", "sandbox-a", f"thread_{policy}_publication"
        with (
            patch.object(backend._executor, "submit", side_effect=delay_future_publication),
            ThreadPoolExecutor(max_workers=1) as submitter,
        ):
            publishing = submitter.submit(submit, "publication")
            try:
                assert enqueued.wait(4)
                assert scheduler.cancel(*before_publication, **SUBJECT)["status"] == RUN_CANCELED
            finally:
                allow_publication.set()
            assert publishing.result(timeout=4) == before_publication
        assert not backend.is_active(before_publication)
        stopped = submit("closed")
        scheduler.shutdown(wait=False)
        assert scheduler.get(*stopped, **SUBJECT)["status"] == RUN_CANCELED
        assert not backend.is_active(stopped)
        assert backend.is_active(blocker)
    finally:
        release.set()
        scheduler.shutdown(wait=True)
    assert scheduler.get(*blocker, **SUBJECT)["status"] == RUN_CANCELED
    assert not backend.is_active(blocker)
    assert all(checks.count(identity[2]) == 1 for identity in (expired, canceled, before_publication, stopped))


def assert_retired_timer_cannot_finish_reused_key(*, entered_store: bool) -> None:
    awake = Event()
    fire = Event()
    fired = Event()
    replacement_started = Event()
    release_replacement = Event()
    registry = OperationRegistry(max_entries=16)
    scope = "user-a", "sandbox-a"
    identity = *scope, "thread_reused"

    def await_retirement(action):
        awake.set()
        try:
            assert fire.wait(5)
            return action()
        finally:
            fired.set()

    def first_timer(interval, callback):
        if awake.is_set():
            return Timer(interval, callback)
        return Timer(0.001, callback if entered_store else lambda: await_retirement(callback))

    fail = OperationContext.fail

    def pause_timer_write(context, error, result=None):
        write = lambda: fail(context, error, result)
        if entered_store and isinstance(error, OperationTimedOut) and not awake.is_set():
            return await_retirement(write)
        return write()

    def execute(context, payload):
        if payload["replacement"]:
            replacement_started.set()
            assert release_replacement.wait(6)
        else:
            assert awake.wait(4)
        return payload

    backend = ThreadBackend(max_workers=1)
    scheduler = OperationScheduler(
        memory_store=registry,
        handler_registry=TaskHandlerRegistry(iter([
            TaskHandlerDefinition("thread-reuse", execute=execute, allowed_backends=frozenset({"thread"})),
        ])),
        backends={"thread": backend},
    )

    def submit(*, replacement: bool):
        _, created = scheduler.submit(TaskSpec.create(
            operation_key=identity[2], user_workspace_key=scope[0], workspace_key=scope[1],
            kind="thread-reuse", timeout_seconds=15, backend_policy="thread",
            payload={"replacement": replacement}, **SUBJECT,
        ), dispatch=True)
        assert created

    try:
        with (
            patch("operation_runtime.threading.Timer", new=first_timer),
            patch.object(OperationContext, "fail", new=pause_timer_write),
        ):
            submit(replacement=False)
            assert scheduler.wait(*identity, timeout=4, **SUBJECT)["status"] == RUN_SUCCEEDED
            deadline = time.monotonic() + 2
            while backend.is_active(identity) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert not backend.is_active(identity)
            for index in range(registry.max_entries - 1):
                context = registry.begin(f"thread_reuse_fill_{index}", *scope, "thread-reuse",
                                         timeout_seconds=3, **SUBJECT)
                context.succeed({})
            submit(replacement=True)
            assert replacement_started.wait(3)
            fire.set()
            assert fired.wait(3)
            assert scheduler.get(*identity, **SUBJECT)["status"] == "running"
            assert all(event["type"] != RUN_TIMED_OUT for event in scheduler.events(*identity, **SUBJECT))
        release_replacement.set()
        assert scheduler.wait(*identity, timeout=3, **SUBJECT)["result"] == {"replacement": True}
    finally:
        fire.set()
        release_replacement.set()
        scheduler.shutdown(wait=True)


assert_retired_timer_cannot_finish_reused_key(entered_store=False)
assert_retired_timer_cannot_finish_reused_key(entered_store=True)


def assert_retired_context_cannot_target_reused_key() -> None:
    class InterruptibleConnection:
        engine = "duckdb"

        def __init__(self) -> None:
            self.interrupts = 0

        def interrupt(self) -> None:
            self.interrupts += 1

    registry = OperationRegistry(max_entries=16)
    scope = "user-a", "sandbox-a"
    operation_key = "thread_context_reused"
    replacement_subject = {"actor": "viewer-b", "role": "viewer"}
    old = registry.begin(operation_key, *scope, "echo", timeout_seconds=10, **SUBJECT)
    original_connection = InterruptibleConnection()
    replacement_connection = InterruptibleConnection()
    with ExitStack() as old_attachment:
        old_attachment.enter_context(old.database_connection(original_connection))
        old.succeed({"old": True})
        for index in range(registry.max_entries - 1):
            filler = registry.begin(f"context_fill_{index}", *scope, "echo", timeout_seconds=10, **SUBJECT)
            filler.succeed({})
        replacement = registry.begin(operation_key, *scope, "echo", timeout_seconds=10, **replacement_subject)
        for stale_action in (
            lambda: old.task_spec, old.public, old.events, old.start, old.cancel, old.check_canceled,
            lambda: old.wait(timeout=0), lambda: old.progress("old", 30, "old progress"),
            lambda: old.set_cancelable(False), lambda: old.succeed({"old": True}),
            lambda: old.fail(OperationTimedOut("old timeout")),
        ):
            try:
                stale_action()
                raise AssertionError("a retired context must not act on a reused operation key")
            except OperationNotFound:
                pass
        assert registry.get(*scope, operation_key, **replacement_subject)["status"] == "running"
        assert [event["type"] for event in replacement.events()] == ["started"]
        process_backend = ProcessBackend(max_workers=1)
        process = object()
        try:
            with patch.dict(process_backend._active, {replacement.identity: (replacement, process)}), patch.object(
                process_backend, "_terminate",
            ) as terminate:
                process_backend.cancel(old)
                terminate.assert_not_called()
                fresh_context = registry.context(*replacement.identity, **replacement_subject)
                assert fresh_context is not replacement
                process_backend.cancel(fresh_context)
                terminate.assert_called_once_with(process)
        finally:
            process_backend.shutdown()
        with replacement.database_connection(replacement_connection):
            old_attachment.close()
            result = registry.cancel(*scope, operation_key, **replacement_subject)
            assert result["status"] == "canceling"
            assert original_connection.interrupts == 0 and replacement_connection.interrupts == 1


def assert_retired_thread_cancel_cannot_stop_replacement() -> None:
    backend = ThreadBackend(max_workers=1)
    registry = OperationRegistry(max_entries=16)
    scope = "user-a", "sandbox-a"
    release = Event()
    try:
        backend._executor.submit(release.wait, 4)
        old = registry.begin("thread_cancel_reused", *scope, "echo", timeout_seconds=10, **SUBJECT)
        old.succeed({})
        for index in range(registry.max_entries - 1):
            filler = registry.begin(f"cancel_fill_{index}", *scope, "echo", timeout_seconds=10, **SUBJECT)
            filler.succeed({})
        replacement, created = registry.submit(TaskSpec.create(
            operation_key=old.operation_key, user_workspace_key=scope[0], workspace_key=scope[1],
            kind="echo", backend_policy="thread", timeout_seconds=6, **SUBJECT,
        ))
        assert created
        backend.submit(replacement, TaskHandlerDefinition(
            kind="echo", execute=lambda context, payload: {"replacement": True},
            allowed_backends=frozenset({"thread"}),
        ))
        backend.cancel(old)
        release.set()
        assert replacement.wait(timeout=3)["result"] == {"replacement": True}
    finally:
        release.set()
        backend.shutdown()


assert_retired_context_cannot_target_reused_key()
assert_retired_thread_cancel_cannot_stop_replacement()


def assert_timeout_before_start() -> None:
    registry = OperationRegistry()
    queued, _ = registry.submit(TaskSpec.create(
        operation_key="expired-before-start", kind="echo", timeout_seconds=10,
        user_workspace_key="user-a", workspace_key="sandbox-a", **SUBJECT,
    ))
    with patch("operation_runtime.time.monotonic", return_value=time.monotonic() + 12):
        receipt = queued.start()
        assert receipt["status"] == RUN_TIMED_OUT
        assert not receipt["startedAt"] and receipt["durationMs"] == 0
        assert receipt["queueMs"] == receipt["totalMs"] >= 10_000
        assert [event["type"] for event in queued.events()] == ["queued", RUN_TIMED_OUT]


assert_timeout_before_start()


def assert_success_checks_cancellation_at_settlement() -> None:
    registry = OperationRegistry()
    scope = "user-a", "sandbox-a"
    operation = registry.begin("settlement_race", *scope, "echo", timeout_seconds=10, **SUBJECT)
    reached_store = Event()
    release = Event()
    finish = registry.finish

    def pause_success(*args, **kwargs):
        if args[1] == RUN_SUCCEEDED:
            reached_store.set()
            assert release.wait(5)
        return finish(*args, **kwargs)

    with patch.object(registry, "finish", side_effect=pause_success), ThreadPoolExecutor(max_workers=1) as executor:
        settlement = executor.submit(operation.succeed, {"stale": True})
        try:
            assert reached_store.wait(4)
            assert registry.cancel(*operation.identity, **SUBJECT)["status"] == "canceling"
        finally:
            release.set()
        try:
            settlement.result(timeout=4)
            raise AssertionError("accepted cancellation must prevent a later successful settlement")
        except OperationCanceled as error:
            assert operation.fail(error)["status"] == RUN_CANCELED
    assert all(event["type"] != RUN_SUCCEEDED for event in operation.events())

    committed = registry.begin("settlement_committing", *scope, "echo", timeout_seconds=10, **SUBJECT)
    committed.set_cancelable(False)
    assert registry.cancel(*committed.identity, **SUBJECT)["status"] == "running"
    assert committed.succeed({"committed": True})["status"] == RUN_SUCCEEDED


assert_success_checks_cancellation_at_settlement()


def open_db(path: Path):
    return connect_web_agent_database(
        path,
        user_workspace_key="user-a",
        workspace_key="sandbox-a",
    )


with tempfile.TemporaryDirectory(prefix="abcd-operation-runtime-") as temp_dir:
    durable_path = Path(temp_dir) / "operation-runtime.duckdb"
    load_duckdb(ROOT).connect(str(durable_path)).close()
    store = WebAgentRunStore(durable_path, "user-a", "sandbox-a")
    assert_thread_queue_retirement(None)
    assert_thread_queue_retirement(store)
    inline_backend = InlineBackend()
    thread_backend = ThreadBackend(max_workers=1)
    context_digest_state = {"value": "sha256:operation-context"}
    process_backend = ProcessBackend(
        max_workers=2,
        terminate_grace_seconds=0.2,
        context_digest_provider=lambda _task_spec: context_digest_state["value"],
    )
    handler_registry = TaskHandlerRegistry(iter([
        TaskHandlerDefinition(
            kind="operation-echo",
            execute=operation_echo,
            allowed_backends=frozenset({"inline", "process"}),
        ),
        TaskHandlerDefinition(
            kind="operation-wait",
            execute=operation_wait,
            allowed_backends=frozenset({"thread", "process"}),
            writes=True,
        ),
    ]))
    operation_scheduler = OperationScheduler(
        durable_store=store,
        handler_registry=handler_registry,
        backends={
            "inline": inline_backend,
            "thread": thread_backend,
            "process": process_backend,
        },
    )
    try:
        inline, inline_created = operation_scheduler.submit(TaskSpec.create(
            operation_key="operation_inline",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-echo",
            payload={"value": 7},
            timeout_seconds=2,
            backend_policy="inline",
            persistence_policy="memory",
            request_id="operation_inline_request",
            **SUBJECT,
        ), dispatch=True)
        assert inline_created and inline["status"] == RUN_SUCCEEDED
        assert inline["result"] == {"echo": {"value": 7}}

        # Immediate dispatch must use the context from the selected store. A
        # queued task with the same local key must not run as a side effect.
        same_key = dict(
            operation_key="operation_same_key",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-echo",
            timeout_seconds=10,
            backend_policy="inline",
            **SUBJECT,
        )
        pending, _ = operation_scheduler.memory_store.submit(TaskSpec.create(
            **same_key, payload={"value": 12}, persistence_policy="memory",
        ))
        durable, created = operation_scheduler.submit(TaskSpec.create(
            **same_key, persistence_policy="durable",
            payload={"_agentRun": {"sessionKey": "session_operation", "workflowKey": "wf_same_key"}, "value": 13},
        ), dispatch=True)
        assert created and durable["status"] == RUN_SUCCEEDED and durable["result"]["echo"]["value"] == 13
        assert pending.public()["status"] == "queued"
        resumed = operation_scheduler.dispatch(*pending.identity, **SUBJECT)
        assert resumed["status"] == RUN_SUCCEEDED and resumed["result"]["echo"]["value"] == 12

        threaded, threaded_created = operation_scheduler.submit(TaskSpec.create(
            operation_key="operation_thread",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-wait",
            payload={"seconds": 0.08},
            timeout_seconds=2,
            backend_policy="thread",
            persistence_policy="memory",
            request_id="operation_thread_request",
            **SUBJECT,
        ), dispatch=True)
        assert threaded_created and threaded["status"] in {"queued", "running", RUN_SUCCEEDED}
        threaded_result = operation_scheduler.wait(
            "user-a", "sandbox-a", "operation_thread", timeout=2, **SUBJECT,
        )
        assert threaded_result["status"] == RUN_SUCCEEDED

        process_echo, process_created = operation_scheduler.submit(TaskSpec.create(
            operation_key="operation_process_echo",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-echo",
            payload={
                "_agentRun": {"sessionKey": "session_operation", "workflowKey": "wf_process_echo"},
                "value": 11,
            },
            timeout_seconds=3,
            backend_policy="process",
            persistence_policy="durable",
            request_id="operation_process_echo_request",
            **SUBJECT,
        ), dispatch=True)
        assert process_created and process_echo["status"] in {"queued", "running", RUN_SUCCEEDED}
        process_result = operation_scheduler.wait(
            "user-a", "sandbox-a", "operation_process_echo", timeout=5, **SUBJECT,
        )
        assert process_result["status"] == RUN_SUCCEEDED, {
            key: process_result.get(key) for key in ("status", "stage", "queuedAt", "startedAt", "finishedAt", "timeoutSeconds")
        }
        assert process_result["result"]["echo"]["value"] == 11

        operation_scheduler.submit(TaskSpec.create(
            operation_key="operation_process_cancel",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-wait",
            payload={
                "_agentRun": {"sessionKey": "session_operation", "workflowKey": "wf_process_cancel"},
                "seconds": 5,
            },
            timeout_seconds=10,
            backend_policy="process",
            persistence_policy="durable",
            request_id="operation_process_cancel_request",
            **SUBJECT,
        ), dispatch=True)
        cancel_identity = ("user-a", "sandbox-a", "operation_process_cancel")
        cancel_deadline = time.monotonic() + 3
        while not process_backend.is_active(cancel_identity) and time.monotonic() < cancel_deadline:
            time.sleep(0.02)
        assert process_backend.is_active(cancel_identity)
        canceled_receipt = operation_scheduler.cancel(*cancel_identity, **SUBJECT)
        assert canceled_receipt["cancelRequested"] is True
        canceled_terminal = operation_scheduler.wait(
            "user-a", "sandbox-a", "operation_process_cancel", timeout=5, **SUBJECT,
        )
        assert canceled_terminal["status"] == RUN_CANCELED

        operation_scheduler.submit(TaskSpec.create(
            operation_key="operation_process_timeout",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-wait",
            payload={
                "_agentRun": {"sessionKey": "session_operation", "workflowKey": "wf_process_timeout"},
                "seconds": 2,
            },
            timeout_seconds=0.15,
            backend_policy="process",
            persistence_policy="durable",
            request_id="operation_process_timeout_request",
            **SUBJECT,
        ), dispatch=True)
        timeout_terminal = operation_scheduler.wait(
            "user-a", "sandbox-a", "operation_process_timeout", timeout=5, **SUBJECT,
        )
        assert timeout_terminal["status"] == RUN_TIMED_OUT
        assert timeout_terminal["error"]["requiresReview"] is True
        with closing(open_db(durable_path)) as connection:
            unchanged_timeout = mark_canceled(connection, "operation_process_timeout")
        assert unchanged_timeout["status"] == RUN_TIMED_OUT

        context_digest_state["value"] = "sha256:changed-context"
        operation_scheduler.submit(TaskSpec.create(
            operation_key="operation_process_context_changed",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-echo",
            payload={
                "_agentRun": {"sessionKey": "session_operation", "workflowKey": "wf_context_changed"},
                "value": 17,
            },
            timeout_seconds=3,
            backend_policy="process",
            persistence_policy="durable",
            request_id="operation_process_context_changed_request",
            context_digest="sha256:submitted-context",
            **SUBJECT,
        ), dispatch=True)
        context_changed = operation_scheduler.wait(
            "user-a", "sandbox-a", "operation_process_context_changed", timeout=5, **SUBJECT,
        )
        assert context_changed["status"] == RUN_FAILED
        assert context_changed["error"]["code"] == "OPERATION_CONTEXT_CHANGED"

        unknown, unknown_created = operation_scheduler.submit(TaskSpec.create(
            operation_key="operation_unknown",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-unknown",
            timeout_seconds=2,
            backend_policy="inline",
            persistence_policy="memory",
            **SUBJECT,
        ), dispatch=True)
        assert unknown_created and unknown["status"] == RUN_FAILED
        assert unknown["error"]["code"] == "OPERATION_INVALID"

        membership_state = {"enabled": True, "role": "owner"}
        validator_calls: list[str] = []

        def validate_process_subject(task_spec: TaskSpec) -> None:
            validator_calls.append(task_spec.operation_key)
            if not membership_state["enabled"] or membership_state["role"] != task_spec.scope.role:
                raise OperationValidationError("排队任务的成员身份或角色已经变化")

        membership_backend = ProcessBackend(
            max_workers=1,
            terminate_grace_seconds=0.2,
            task_validator=validate_process_subject,
        )
        membership_scheduler = OperationScheduler(
            handler_registry=TaskHandlerRegistry(iter([
                TaskHandlerDefinition(
                    kind="operation-echo",
                    execute=operation_echo,
                    allowed_backends=frozenset({"process"}),
                ),
                TaskHandlerDefinition(
                    kind="operation-wait",
                    execute=operation_wait,
                    allowed_backends=frozenset({"process"}),
                ),
            ])),
            backends={"process": membership_backend},
        )
        try:
            membership_scheduler.submit(TaskSpec.create(
                operation_key="operation_process_membership_blocker",
                user_workspace_key="user-a",
                workspace_key="sandbox-a",
                kind="operation-wait",
                payload={"seconds": 0.4},
                timeout_seconds=3,
                backend_policy="process",
                persistence_policy="memory",
                **SUBJECT,
            ), dispatch=True)
            progress_deadline = time.time() + 3
            while time.time() < progress_deadline:
                blocker_events = membership_scheduler.events(
                    "user-a",
                    "sandbox-a",
                    "operation_process_membership_blocker",
                    **SUBJECT,
                )
                if any(event.get("type") == "progress" for event in blocker_events):
                    break
                time.sleep(0.02)
            else:
                raise AssertionError("process membership blocker did not reach its worker handler")

            queued_after_parent_validation, queued_created = membership_scheduler.submit(TaskSpec.create(
                operation_key="operation_process_membership_revoked",
                user_workspace_key="user-a",
                workspace_key="sandbox-a",
                kind="operation-echo",
                payload={"wouldWrite": True},
                timeout_seconds=3,
                backend_policy="process",
                persistence_policy="memory",
                **SUBJECT,
            ), dispatch=True)
            assert queued_created and queued_after_parent_validation["status"] == "queued"
            assert validator_calls.count("operation_process_membership_revoked") == 1
            membership_state.update(enabled=False, role="viewer")

            blocker_terminal = membership_scheduler.wait(
                "user-a",
                "sandbox-a",
                "operation_process_membership_blocker",
                timeout=5,
                **SUBJECT,
            )
            assert blocker_terminal["status"] == RUN_SUCCEEDED
            revoked_terminal = membership_scheduler.wait(
                "user-a",
                "sandbox-a",
                "operation_process_membership_revoked",
                timeout=5,
                **SUBJECT,
            )
            assert revoked_terminal["status"] == RUN_FAILED
            assert revoked_terminal["error"]["code"] == "OPERATION_INVALID"
            assert not revoked_terminal["result"]
            revoked_events = membership_scheduler.events(
                "user-a",
                "sandbox-a",
                "operation_process_membership_revoked",
                **SUBJECT,
            )
            assert validator_calls.count("operation_process_membership_revoked") == 2
            assert not any(event.get("type") == "progress" for event in revoked_events)

            rejected_at_dispatch, rejected_created = membership_scheduler.submit(TaskSpec.create(
                operation_key="operation_process_membership_rejected",
                user_workspace_key="user-a",
                workspace_key="sandbox-a",
                kind="operation-echo",
                payload={"wouldWrite": True},
                timeout_seconds=3,
                backend_policy="process",
                persistence_policy="memory",
                **SUBJECT,
            ), dispatch=True)
            assert rejected_created and rejected_at_dispatch["status"] == RUN_FAILED
            assert rejected_at_dispatch["error"]["code"] == "OPERATION_INVALID"
            rejected_events = membership_scheduler.events(
                "user-a",
                "sandbox-a",
                "operation_process_membership_rejected",
                **SUBJECT,
            )
            assert validator_calls.count("operation_process_membership_rejected") == 1
            assert not any(event.get("type") in {"started", "progress"} for event in rejected_events)
        finally:
            membership_scheduler.shutdown()

        credential_root = Path(temp_dir) / "credential-root"
        set_user_workspace_member(
            credential_root,
            "user-a",
            "member-a",
            "成员 A",
            "editor",
            enabled=True,
            password="member-password",
        )
        editor_task = TaskSpec.create(
            operation_key="operation_credential_membership",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-echo",
            backend_policy="process",
            actor="member-a",
            role="editor",
        )
        validate_web_agent_task_membership(
            editor_task,
            project_root=credential_root,
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
        )
        owner_claim = TaskSpec.create(
            operation_key="operation_credential_forged_role",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-echo",
            backend_policy="process",
            actor="member-a",
            role="owner",
        )
        try:
            validate_web_agent_task_membership(
                owner_claim,
                project_root=credential_root,
                user_workspace_key="user-a",
                workspace_key="sandbox-a",
            )
            raise AssertionError("WebAgent validator must reject a role self-assertion that differs from credential DB")
        except OperationValidationError:
            pass
        set_user_workspace_member(
            credential_root,
            "user-a",
            "member-a",
            "成员 A",
            "viewer",
            enabled=True,
        )
        try:
            validate_web_agent_task_membership(
                editor_task,
                project_root=credential_root,
                user_workspace_key="user-a",
                workspace_key="sandbox-a",
            )
            raise AssertionError("WebAgent validator must reject a credential DB role downgrade")
        except OperationValidationError:
            pass
        viewer_task = TaskSpec.create(
            operation_key="operation_credential_disabled_member",
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
            kind="operation-echo",
            backend_policy="process",
            actor="member-a",
            role="viewer",
        )
        validate_web_agent_task_membership(
            viewer_task,
            project_root=credential_root,
            user_workspace_key="user-a",
            workspace_key="sandbox-a",
        )
        set_user_workspace_member(
            credential_root,
            "user-a",
            "member-a",
            "成员 A",
            "viewer",
            enabled=False,
        )
        try:
            validate_web_agent_task_membership(
                viewer_task,
                project_root=credential_root,
                user_workspace_key="user-a",
                workspace_key="sandbox-a",
            )
            raise AssertionError("WebAgent validator must reject a disabled member before execution")
        except OperationValidationError:
            pass
    finally:
        operation_scheduler.shutdown()

print("operation runtime regression: ok")

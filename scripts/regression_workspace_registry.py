from __future__ import annotations

import hashlib
import gc
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dashboard_server
import douyin_bridge
import bi_cli as bi_cli_module
import coding_agent_manage_user_workspace_password as coding_agent_password_admin
import product_hardening as product_hardening_module
import settings_registry
import talent_map_service
import talent_sync_service
import runtime_dependencies as runtime_dependencies_module
import storage_engine as storage_engine_module
import storage_migration as storage_migration_module
import workspace_registry as workspace_registry_module
import workspace_snapshot as workspace_snapshot_module
import workspace_snapshot_artifacts as snapshot_artifacts
import workspace_snapshot_lifecycle as snapshot_lifecycle_module
from import_dashboard_data import TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL, get_import_job_log, list_import_jobs
from runtime_dependencies import load_duckdb
from workspace_operation_lock import (
    WorkspaceOperationLockError,
    WorkspaceOperationLockTimeout,
    workspace_operation_lifecycle,
)
from workspace_schema import LOCAL_SECRET_TABLE
from product_hardening import (
    AUDIT_EVENT_TABLE,
    AuditEventSpec,
    _ensure_control_plane_audit_table,
    ensure_product_hardening_tables,
    record_audit_event,
    run_audited_mutation,
    run_control_plane_audited_mutation,
)
from import_job_schema import IMPORT_EXECUTION_JOB_TABLE, IMPORT_UPLOAD_TABLE
from import_job_runtime import (
    copy_import_folder_file_stream,
    create_import_folder_copy,
    create_import_job,
    get_upload,
    import_folder_copy_workspace_directory,
    mark_upload_consumed,
    persist_upload_stream,
    update_import_job,
    update_upload_staging,
)
from settings_registry import load_settings_state, save_setting_overrides
from storage_engine import WorkspaceStorageDescriptor
from scripts.lib.regression_fixtures import create_regression_database
from workspace_database import (
    WorkspaceDatabaseConnection,
    WorkspaceDatabaseContractError,
    connect_workspace_database,
    database_table_columns,
    database_table_names,
    workspace_database,
)
from workspace_snapshot import (
    WorkspaceSnapshotError,
    create_workspace_snapshot,
    list_user_workspace_snapshots,
    list_workspace_snapshots,
    restore_workspace_snapshot,
)

from workspace_paths import credential_database_path
from workspace_recovery import recover_pending_workspace_mutations
from workspace_control_store import (
    WorkspaceMutationRequestConflict,
    claim_cli_workspace_lifecycle_request,
    cli_workspace_lifecycle_request,
    enqueue_cli_workspace_lifecycle_request,
    finalize_cli_workspace_lifecycle_request,
)
from workspace_registry import (
    DEFAULT_USER_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_KEY,
    create_user_workspace,
    create_workspace,
    delete_workspace,
    delete_user_workspace,
    find_workspace,
    list_user_workspaces,
    list_user_workspace_members,
    list_workspaces,
    list_workspace_mutation_audit_events,
    list_workspace_mutation_intents,
    load_workspace_registry,
    load_workspace_settings_state,
    rename_user_workspace,
    rename_workspace,
    resolve_workspace_storage_path,
    set_user_workspace_password,
    set_user_workspace_status,
    set_workspace_status,
    verify_user_workspace_password,
    WorkspaceMutationPendingRepair,
    WorkspaceMutationRepairRequired,
    WorkspaceDeleteConfirmationMismatch,
    require_workspace_delete_confirmation,
    verify_workspace_snapshot,
)
from dashboard_server import (
    ACTIVE_USER_WORKSPACE_KEY,
    ACTIVE_WORKSPACE_KEY,
    ensure_talent_map_sync_columns,
    register_talent_sync_conflicts,
    take_talent_sync_conflicts,
)
from relationship_tools import ensure_relationship_table
from bi_cli import build_delete_source_plan
from calculated_fields import ensure_calculated_field_table
from source_lifecycle import (
    SourceCleanupBlocked,
    SourceCleanupPlanStale,
    SourceCleanupTransactionActive,
    SystemReferenceSourceDeleteForbidden,
    assert_source_not_system_reference,
    build_source_cleanup_candidates,
    build_source_cleanup_plan,
    cleanup_source,
    delete_table_source,
)
from talent_map_service import (
    TalentImportConflictAborted,
    TalentImportPreviewExpired,
    TalentImportPreviewInUse,
    TalentImportRequestConflict,
    TalentImportPreviewScopeError,
    TalentImportTargetStale,
    TalentImportTransactionActive,
    apply_talent_map_import,
    build_reference_sources,
    ensure_talent_map_table,
    find_talent_sources_for_sync,
    load_talent_conflict_source_snapshot,
    load_talent_map_row,
    load_talent_map_rows,
    normalize_talent_map_edit,
    persist_talent_map_edit,
    persist_talent_map_edits,
    preview_talent_map_import,
    sync_talent_sources,
    take_talent_import_preview,
)


CONTROLLED_DUCKDB = load_duckdb(Path(__file__).resolve().parents[1])
runtime_dependencies_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
storage_engine_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
storage_migration_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
workspace_registry_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def create_default_business_database(
    project_root: Path,
    statements: tuple[str, ...] = (),
) -> Path:
    database = (
        project_root
        / "workspaces"
        / DEFAULT_USER_WORKSPACE_KEY
        / DEFAULT_WORKSPACE_KEY
        / "workspace.duckdb"
    )
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(CONTROLLED_DUCKDB.connect(str(database))) as connection:
        for statement in statements:
            connection.execute(statement)
    return database


def open_business_database(
    project_root: Path,
    database: Path,
    workspace_key: str,
    *,
    user_workspace_key: str = DEFAULT_USER_WORKSPACE_KEY,
    read_only: bool = False,
):
    return connect_workspace_database(
        WorkspaceStorageDescriptor(
            "duckdb",
            database,
            user_workspace_key,
            workspace_key,
        ),
        read_only=read_only,
        purpose="workspace-registry-regression",
        project_root=project_root,
    )


@contextmanager
def temporary_business_connection(prefix: str):
    temp_root = Path(__file__).resolve().parents[1] / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"{prefix}-duckdb-", dir=temp_root) as temporary:
        database = Path(temporary) / f"{prefix}.duckdb"
        CONTROLLED_DUCKDB.connect(str(database)).close()
        with closing(open_business_database(
            Path(__file__).resolve().parents[1],
            database,
            prefix,
            user_workspace_key="regression-user",
        )) as connection:
            yield connection


@contextmanager
def registered_workspace_connection(
    project_root: Path,
    default_db_path: Path,
    workspace_key: str,
    *,
    expected_user_workspace_key: str = "user-main",
    read_only: bool = False,
):
    workspace, database_path = resolve_workspace_storage_path(
        project_root,
        default_db_path,
        workspace_key,
        expected_user_workspace_key=expected_user_workspace_key,
    )
    descriptor = WorkspaceStorageDescriptor(
        str(workspace.get("storageEngine") or "sqlite"),
        database_path,
        expected_user_workspace_key,
        workspace_key,
    )
    with workspace_database(
        descriptor,
        read_only=read_only,
        purpose="workspace-registry-regression",
        project_root=project_root,
    ) as connection:
        yield workspace, database_path, connection


def expect_error(callback, expected: str) -> None:
    try:
        callback()
    except ValueError as error:
        assert expected in str(error), str(error)
        return
    raise AssertionError(f"Expected ValueError containing {expected!r}")


def expect_typed_error(callback, expected_type):
    try:
        callback()
    except expected_type as error:
        return error
    raise AssertionError(f"Expected {expected_type.__name__}")


def assert_snapshot_lifecycle_boundary() -> None:
    assert WorkspaceSnapshotError is snapshot_lifecycle_module.WorkspaceSnapshotError
    assert WorkspaceSnapshotError("fixture", status="missing").status == "missing"
    temp_root = Path(__file__).resolve().parents[1] / "tmp"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-snapshot-lock-", dir=temp_root) as temporary:
        root = Path(temporary)
        workspace_root = root / "workspaces"
        expected_directory = workspace_root / ".snapshots" / "user-main"
        with snapshot_lifecycle_module.user_workspace_snapshot_lifecycle(root, " USER-MAIN ") as directory:
            assert directory == expected_directory
            with snapshot_lifecycle_module.workspace_dangerous_operation_lifecycle(root, "user-main", "main"):
                with snapshot_lifecycle_module.user_workspace_snapshot_lifecycle(root, "user-main") as reentered:
                    assert reentered == directory
        assert (workspace_root / ".snapshot-locks" / "user-main.lock").read_bytes() == b"0"
        assert (workspace_root / ".operation-locks" / "user-main--main.lock").is_file()
        error = expect_typed_error(
            lambda: snapshot_lifecycle_module.user_workspace_snapshot_directory(root, "invalid.name"),
            WorkspaceSnapshotError,
        )
        assert str(error) == "用户工作区键格式错误" and error.status == "invalid"


def assert_workspace_write_lock_deadline() -> None:
    temp_root = Path(__file__).resolve().parents[1] / "tmp"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-write-lock-", dir=temp_root) as temporary:
        root = Path(temporary)
        scope = (root, "user-main", "main")
        started = threading.Event()
        outcomes = []

        def wait_for_lock(timeout_seconds: float) -> None:
            started.set()
            try:
                with workspace_operation_lifecycle(*scope, timeout_seconds=timeout_seconds):
                    outcomes.append("entered")
            except WorkspaceOperationLockError as error:
                outcomes.append(error)

        with workspace_operation_lifecycle(*scope):
            with workspace_operation_lifecycle(*scope, timeout_seconds=0):
                pass
            waiter = threading.Thread(target=wait_for_lock, args=(0.05,))
            waiter.start()
            waiter.join(timeout=2)
            assert not waiter.is_alive(), "same-process wait ignored its deadline"
            assert isinstance(outcomes[0], WorkspaceOperationLockTimeout)

            started.clear()
            waiter = threading.Thread(target=wait_for_lock, args=(2,))
            waiter.start()
            assert started.wait(timeout=1) and waiter.is_alive()
        waiter.join(timeout=3)
        assert not waiter.is_alive() and outcomes[1:] == ["entered"]

        (root / "workspaces" / ".operation-locks" / "user-main--other.lock").mkdir()
        try:
            with workspace_operation_lifecycle(root, "user-main", "other", timeout_seconds=0):
                raise AssertionError("a directory must not be accepted as the native lock file")
        except WorkspaceOperationLockError as error:
            assert type(error) is WorkspaceOperationLockError
            assert str(error) == "工作区操作锁文件不安全"


assert_snapshot_lifecycle_boundary()
assert_workspace_write_lock_deadline()
assert require_workspace_delete_confirmation(" legacy name ", " legacy name ") == " legacy name "
expect_typed_error(
    lambda: require_workspace_delete_confirmation("legacy name", " legacy name "),
    WorkspaceDeleteConfirmationMismatch,
)
expect_typed_error(
    lambda: require_workspace_delete_confirmation(123, "123"),  # type: ignore[arg-type]
    WorkspaceDeleteConfirmationMismatch,
)


classified_cli_commands = bi_cli_module.validate_cli_command_lock_classification(
    bi_cli_module.build_parser()
)
assert classified_cli_commands == (
    bi_cli_module.CLI_READ_COMMANDS | bi_cli_module.CLI_WRITE_COMMANDS
)
assert bi_cli_module.CLI_DANGEROUS_WRITE_COMMANDS <= bi_cli_module.CLI_WRITE_COMMANDS
assert dashboard_server.workspace_post_is_dangerous("/api/config-apply")
assert dashboard_server.workspace_post_is_dangerous("/api/navigation/module-1")
assert dashboard_server.workspace_post_is_dangerous("/api/connectors/connector-1/sync")
assert not dashboard_server.workspace_post_is_dangerous("/api/preferences")
for mutating_get_route in (
    "/api/dashboard-data",
    "/api/preferences",
    "/api/talent-map",
    "/api/web-agent/session",
    "/api/web-agent/runs/run-1",
):
    assert dashboard_server.workspace_get_requires_write_lifecycle(mutating_get_route)
assert not dashboard_server.workspace_get_requires_write_lifecycle("/api/workspace-snapshots")
for implicit_write_command in (
    "status",
    "system-events",
    "audit-events",
    "list-workspace-members",
    "relationship-validation-history",
    "preview-relationship",
    "preview-import",
    "list-import-jobs",
):
    assert implicit_write_command in bi_cli_module.CLI_WRITE_COMMANDS
    assert implicit_write_command not in bi_cli_module.CLI_READ_COMMANDS


def assert_cli_waiting_write_fails_closed_after_workspace_lifecycle(action: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"abcd-cli-lock-recheck-{action}-") as temporary:
        root = Path(temporary)
        main_db = root / "financial_reports.sqlite"
        main_db.touch()
        create_default_business_database(
            root,
            ('CREATE TABLE "业务数据" ("值" INTEGER)',),
        )
        load_workspace_registry(root, main_db)
        workspace = create_workspace(root, main_db, f"CLI 等锁后 {action}", mode="blank")
        _, workspace_db = resolve_workspace_storage_path(root, main_db, workspace["key"])
        args = SimpleNamespace(
            command="preferences",
            db=workspace_db,
            workspace_info=dict(workspace),
        )
        original_root = bi_cli_module.ROOT
        original_db_path = bi_cli_module.DB_PATH
        entered: list[bool] = []
        failures: list[BaseException] = []
        started = threading.Event()

        def waiting_cli_write() -> None:
            started.set()
            try:
                with bi_cli_module.cli_command_database_lifecycle(args):
                    entered.append(True)
            except BaseException as error:  # noqa: BLE001 - regression captures the terminal contract
                failures.append(error)

        bi_cli_module.ROOT = root
        bi_cli_module.DB_PATH = main_db
        try:
            with snapshot_lifecycle_module.workspace_dangerous_operation_lifecycle(
                root,
                "user-main",
                workspace["key"],
            ):
                worker = threading.Thread(target=waiting_cli_write)
                worker.start()
                assert started.wait(2)
                time.sleep(0.15)
                assert worker.is_alive(), "CLI write must wait for the workspace lifecycle lock"
                set_workspace_status(root, main_db, workspace["key"], "archived")
                if action == "purge":
                    delete_workspace(
                        root,
                        main_db,
                        workspace["key"],
                        expected_user_workspace_key="user-main",
                        request_key="cli-waiting-write-purge",
                        actor="regression",
                        role="system",
                        source="system",
                    )
            worker.join(5)
            assert not worker.is_alive(), "waiting CLI write did not finish after lifecycle release"
        finally:
            bi_cli_module.ROOT = original_root
            bi_cli_module.DB_PATH = original_db_path

        assert not entered, "CLI write must not run against an archived or purged workspace"
        assert len(failures) == 1 and isinstance(failures[0], bi_cli_module.CliError), failures
        if action == "archive":
            assert "已归档" in str(failures[0]), failures[0]
        else:
            assert "不存在" in str(failures[0]), failures[0]
            assert not workspace_db.exists(), "failed-closed CLI replay must not recreate a purged database"


assert_cli_waiting_write_fails_closed_after_workspace_lifecycle("archive")
assert_cli_waiting_write_fails_closed_after_workspace_lifecycle("purge")
print("CLI lock-time workspace revalidation regression passed")


def assert_startup_recovery_waits_for_cli_workspace_create() -> None:
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    fixture_root = Path(__file__).resolve().parents[1] / "tmp"
    assert fixture_root.resolve(strict=True) == fixture_root
    with tempfile.TemporaryDirectory(prefix="wr-", dir=fixture_root) as temporary:
        project = Path(temporary)
        control_db = project / "financial_reports.sqlite"
        control_db.touch()
        create_default_business_database(project)
        load_workspace_registry(project, control_db)
        request_key = "offline-cli-overlaps-startup"
        registry = workspace_registry_module
        read_intent = registry.workspace_mutation_intent_for_request
        create_workspace_once = registry._create_workspace_once
        user_gate = registry.user_workspace_operation_lifecycle
        cli_write_ready = threading.Event()
        release_cli_write = threading.Event()
        startup_waiting_or_done = threading.Event()

        def pause_cli_creation(*args, **kwargs):
            if not cli_write_ready.is_set():
                cli_write_ready.set()
                assert release_cli_write.wait(10), "CLI fixture timed out before releasing the write"
            return create_workspace_once(*args, **kwargs)

        def observe_startup_gate(*args, **kwargs):
            if kwargs.get("workspace_keys") == ():
                startup_waiting_or_done.set()
            return user_gate(*args, **kwargs)

        def create_through_cli() -> None:
            args = SimpleNamespace(
                command="create-workspace", name="Startup overlap fixture", mode="blank", yes=True,
                source_workspace=DEFAULT_WORKSPACE_KEY, user_workspace=DEFAULT_USER_WORKSPACE_KEY,
                request_key=request_key, json=True,
            )
            bi_cli_module._authenticate_cli_user_workspace(args, DEFAULT_USER_WORKSPACE_KEY)
            with bi_cli_module.cli_command_database_lifecycle(args):
                bi_cli_module.command_create_workspace(args)

        with (
            patch.object(bi_cli_module, "ROOT", project),
            patch.object(bi_cli_module, "DB_PATH", control_db),
            patch.object(bi_cli_module, "probe_abcd_web_service", return_value=(
                bi_cli_module.ABCD_WEB_SERVICE_CONNECTION_REFUSED, "synthetic offline state",
            )),
            patch.object(bi_cli_module, "print_payload") as cli_output,
            patch.object(registry, "_create_workspace_once", new=pause_cli_creation),
            patch.object(registry, "user_workspace_operation_lifecycle", new=observe_startup_gate),
            ThreadPoolExecutor(max_workers=2) as tasks,
        ):
            cli_call = tasks.submit(create_through_cli)
            try:
                assert cli_write_ready.wait(5), "CLI did not reach the pending creation"
                pending = read_intent(project, request_key)
                assert pending["status"] == "pending_repair" and pending["sideEffectsStarted"]
                startup = tasks.submit(recover_pending_workspace_mutations, project, control_db)
                startup.add_done_callback(lambda _: startup_waiting_or_done.set())
                assert startup_waiting_or_done.wait(5), "startup did not reach the user gate"
                assert not startup.done(), "startup recovered a creation still owned by the offline CLI"
                assert read_intent(project, request_key) == pending
            finally:
                release_cli_write.set()

            cli_call.result(timeout=10)
            assert startup.result(timeout=10) == {
                "pending": 1, "recovered": 0, "recoveredIntentKeys": [], "failures": [],
            }
            workspace = cli_output.call_args.args[0]["workspace"]
            create_through_cli()
            assert cli_output.call_count == 2 and cli_output.call_args.args[0]["workspace"] == workspace

        committed = read_intent(project, request_key)
        assert committed["status"] == "success" and committed["result"] == workspace
        assert committed["error"] is None
        assert find_workspace(project, control_db, workspace["key"]) == workspace
        audit = list_workspace_mutation_audit_events(
            project, user_workspace_key=DEFAULT_USER_WORKSPACE_KEY, workspace_key=workspace["key"],
        )
        assert [event["status"] for event in audit if event["requestKey"] == request_key] == ["success"]
        with closing(open_business_database(
            project, project / workspace["databasePath"], workspace["key"], read_only=True,
        )) as connection:
            assert connection.execute("SELECT 1").fetchone()[0] == 1


assert_startup_recovery_waits_for_cli_workspace_create()
print("Offline CLI workspace creation and startup recovery regression passed")


def assert_startup_recovery_preserves_committed_cli_workspace_rename() -> None:
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    fixture_root = Path(__file__).resolve().parents[1] / "tmp"
    assert fixture_root.resolve(strict=True) == fixture_root
    with tempfile.TemporaryDirectory(prefix="rr-", dir=fixture_root) as temporary:
        project = Path(temporary)
        control_db = project / "financial_reports.sqlite"
        control_db.touch()
        create_default_business_database(project)
        load_workspace_registry(project, control_db)
        registry = workspace_registry_module
        read_intent = registry.workspace_mutation_intent_for_request
        user_key = DEFAULT_USER_WORKSPACE_KEY
        workspace_key = DEFAULT_WORKSPACE_KEY
        rewrite = registry._rename_workspace_once
        existing_gate = registry.workspace_operation_lifecycle
        first_key = "rename-before-startup"
        second_key = "rename-after-committed-success"
        abandoned_key = "rename-abandoned-before-write"
        first_name = "First committed name"
        second_name = "Second committed name"
        abandoned_name = "Recovered abandoned rename"
        cli_ready = threading.Event()
        release_cli = threading.Event()
        startup_ready = threading.Event()
        release_startup = threading.Event()

        def pause_first_cli(*args, **kwargs):
            if threading.current_thread().name.startswith("fixture-cli-rename"):
                cli_ready.set()
                assert release_cli.wait(10), "rename fixture timed out before releasing CLI"
            return rewrite(*args, **kwargs)

        def pause_startup_at_child_gate(*args, **kwargs):
            if threading.current_thread().name.startswith("fixture-rename-startup"):
                startup_ready.set()
                assert release_startup.wait(10), "rename fixture timed out before releasing startup"
            return existing_gate(*args, **kwargs)

        def rename_through_cli(name: str, request_key: str) -> None:
            args = SimpleNamespace(
                command="rename-workspace", workspace=workspace_key, name=name,
                yes=True, request_key=request_key, json=True,
            )
            bi_cli_module._authenticate_cli_user_workspace(args, user_key)
            with bi_cli_module.cli_command_database_lifecycle(args):
                bi_cli_module.command_rename_workspace(args)

        with (
            patch.object(bi_cli_module, "ROOT", project),
            patch.object(bi_cli_module, "DB_PATH", control_db),
            patch.object(bi_cli_module, "print_payload") as cli_output,
            patch.object(registry, "user_workspace_operation_lifecycle", side_effect=AssertionError(
                "workspace rename recovery should hold only the child workspace gate",
            )),
        ):
            with (
                patch.object(registry, "_rename_workspace_once", new=pause_first_cli),
                patch.object(registry, "workspace_operation_lifecycle", new=pause_startup_at_child_gate),
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="fixture-cli-rename") as cli_worker,
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="fixture-rename-startup") as startup_worker,
            ):
                first_rename = cli_worker.submit(rename_through_cli, first_name, first_key)
                try:
                    assert cli_ready.wait(5), "CLI did not reach the pending rename"
                    assert read_intent(project, first_key)["status"] == "pending_repair"
                    startup = startup_worker.submit(recover_pending_workspace_mutations, project, control_db)
                    assert startup_ready.wait(5), "startup did not reach the child gate"
                    release_cli.set()
                    first_rename.result(timeout=10)
                    first_receipt = read_intent(project, first_key)
                    assert first_receipt["status"] == "success" and first_receipt["result"]["name"] == first_name
                    rename_through_cli(second_name, second_key)
                    second_receipt = read_intent(project, second_key)
                    assert second_receipt["status"] == "success" and second_receipt["result"]["name"] == second_name
                finally:
                    release_cli.set()
                    release_startup.set()
                assert startup.result(timeout=10) == {
                    "pending": 1, "recovered": 0, "recoveredIntentKeys": [], "failures": [],
                }

            assert read_intent(project, first_key) == first_receipt
            assert read_intent(project, second_key) == second_receipt
            assert find_workspace(project, control_db, workspace_key)["name"] == second_name
            rename_through_cli(first_name, first_key)
            assert cli_output.call_args.args[0]["workspace"] == first_receipt["result"]
            assert find_workspace(project, control_db, workspace_key)["name"] == second_name
            audit = list_workspace_mutation_audit_events(project, user_workspace_key=user_key, workspace_key=workspace_key)
            assert {event["requestKey"]: event["status"] for event in audit} == {
                first_key: "success", second_key: "success",
            }

            with patch.object(registry, "_rename_workspace_once", side_effect=SystemExit("offline CLI interrupted")):
                try:
                    rename_through_cli(abandoned_name, abandoned_key)
                except SystemExit as error:
                    assert str(error) == "offline CLI interrupted"
                else:
                    raise AssertionError("rename fixture did not leave an unfinished intent")
            pending = read_intent(project, abandoned_key)
            assert pending["status"] == "pending_repair" and pending["sideEffectsStarted"]
            assert recover_pending_workspace_mutations(project, control_db) == {
                "pending": 1, "recovered": 1, "recoveredIntentKeys": [pending["intentKey"]], "failures": [],
            }
            abandoned_receipt = read_intent(project, abandoned_key)
            assert abandoned_receipt["status"] == "success" and abandoned_receipt["result"]["name"] == abandoned_name
            assert find_workspace(project, control_db, workspace_key)["name"] == abandoned_name


assert_startup_recovery_preserves_committed_cli_workspace_rename()
print("Offline CLI workspace rename and startup recovery regression passed")


def assert_startup_recovery_preserves_committed_cli_workspace_status() -> None:
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    fixture_root = Path(__file__).resolve().parents[1] / "tmp"
    assert fixture_root.resolve(strict=True) == fixture_root
    with tempfile.TemporaryDirectory(prefix="ar-", dir=fixture_root) as temporary:
        project = Path(temporary)
        control_db = project / "financial_reports.sqlite"
        control_db.touch()
        create_default_business_database(project)
        load_workspace_registry(project, control_db)
        registry = workspace_registry_module
        user_key = DEFAULT_USER_WORKSPACE_KEY
        workspace = create_workspace(project, control_db, "Archive overlap fixture", mode="blank", user_workspace_key=user_key)
        workspace_key = workspace["key"]
        archive_key = "archive-before-startup"
        restore_key = "restore-after-committed-archive"
        read_intent = registry.workspace_mutation_intent_for_request
        write_status = registry._set_workspace_status_once
        existing_gate = registry.workspace_dangerous_operation_lifecycle
        archive_ready = threading.Event()
        release_archive = threading.Event()
        startup_ready = threading.Event()
        release_startup = threading.Event()

        def pause_first_archive(*args, **kwargs):
            if threading.current_thread().name.startswith("fixture-cli-archive"):
                archive_ready.set()
                assert release_archive.wait(10), "status fixture timed out before releasing archive"
            return write_status(*args, **kwargs)

        def pause_startup_at_dangerous_gate(root, user_workspace_key, key):
            if threading.current_thread().name.startswith("fixture-status-startup"):
                assert (root, user_workspace_key, key) == (project, user_key, workspace_key)
                startup_ready.set()
                assert release_startup.wait(10), "status fixture timed out before releasing startup"
            return existing_gate(root, user_workspace_key, key)

        def change_status_through_cli(action: str, request_key: str) -> None:
            args = SimpleNamespace(
                command=f"{action}-workspace", workspace=workspace_key,
                yes=True, request_key=request_key, json=True,
            )
            bi_cli_module._authenticate_cli_user_workspace(args, user_key)
            with bi_cli_module.cli_command_database_lifecycle(args):
                bi_cli_module.command_workspace_lifecycle(args)

        with (
            patch.object(bi_cli_module, "ROOT", project),
            patch.object(bi_cli_module, "DB_PATH", control_db),
            patch.object(bi_cli_module, "probe_abcd_web_service", return_value=(
                bi_cli_module.ABCD_WEB_SERVICE_CONNECTION_REFUSED, "synthetic offline state",
            )),
            patch.object(bi_cli_module, "print_payload") as cli_output,
        ):
            with (
                patch.object(registry, "_set_workspace_status_once", new=pause_first_archive),
                patch.object(registry, "workspace_dangerous_operation_lifecycle", new=pause_startup_at_dangerous_gate),
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="fixture-cli-archive") as cli_worker,
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="fixture-status-startup") as startup_worker,
            ):
                archive = cli_worker.submit(change_status_through_cli, "archive", archive_key)
                try:
                    assert archive_ready.wait(5), "CLI did not reach the pending archive"
                    assert read_intent(project, archive_key)["status"] == "pending_repair"
                    startup = startup_worker.submit(recover_pending_workspace_mutations, project, control_db)
                    assert startup_ready.wait(5), "startup did not reach the dangerous workspace gate"
                    release_archive.set()
                    archive.result(timeout=10)
                    archive_receipt = read_intent(project, archive_key)
                    assert archive_receipt["status"] == "success" and archive_receipt["result"]["status"] == "archived"
                    change_status_through_cli("restore", restore_key)
                    restore_receipt = read_intent(project, restore_key)
                    assert restore_receipt["status"] == "success" and restore_receipt["result"]["status"] == "active"
                finally:
                    release_archive.set()
                    release_startup.set()
                startup_report = startup.result(timeout=10)
                assert startup_report == {
                    "pending": 1, "recovered": 0, "recoveredIntentKeys": [], "failures": [],
                }, startup_report

            assert read_intent(project, archive_key) == archive_receipt
            assert read_intent(project, restore_key) == restore_receipt
            for action, key, receipt in (
                ("archive", archive_key, archive_receipt), ("restore", restore_key, restore_receipt),
            ):
                change_status_through_cli(action, key)
                assert cli_output.call_args.args[0]["workspace"] == receipt["result"]
                assert find_workspace(project, control_db, workspace_key)["status"] == "active"
            audit = list_workspace_mutation_audit_events(project, user_workspace_key=user_key, workspace_key=workspace_key)
            assert {event["requestKey"]: event["status"] for event in audit if event["requestKey"] in {archive_key, restore_key}} == {
                archive_key: "success", restore_key: "success",
            }

            for action, previous_status, target_status in (
                ("archive", "active", "archived"), ("restore", "archived", "active"),
            ):
                key = f"abandoned-{action}"
                with patch.object(registry, "_set_workspace_status_once", side_effect=SystemExit("offline CLI interrupted")):
                    try:
                        change_status_through_cli(action, key)
                    except SystemExit as error:
                        assert str(error) == "offline CLI interrupted"
                    else:
                        raise AssertionError("status fixture did not leave an unfinished intent")
                pending = read_intent(project, key)
                assert pending["status"] == "pending_repair" and pending["sideEffectsStarted"]
                assert find_workspace(project, control_db, workspace_key)["status"] == previous_status
                assert recover_pending_workspace_mutations(project, control_db) == {
                    "pending": 1, "recovered": 1, "recoveredIntentKeys": [pending["intentKey"]], "failures": [],
                }
                receipt = read_intent(project, key)
                assert receipt["status"] == "success" and receipt["result"]["status"] == target_status
                assert find_workspace(project, control_db, workspace_key)["status"] == target_status

            def interrupted_shutdown(_workspace: dict) -> None:
                raise WorkspaceMutationRepairRequired("synthetic shutdown failure")

            historical_key = "historical-pending-restore"
            with patch.object(registry, "_set_workspace_status_once", side_effect=SystemExit("interrupted restore")):
                try:
                    change_status_through_cli("restore", historical_key)
                except SystemExit:
                    pass
                else:
                    raise AssertionError("restore was expected to leave a pending historical intent")
            historical = read_intent(project, historical_key)
            assert historical["status"] == "pending_repair"

            def archive_with_failed_shutdown(key: str) -> dict:
                try:
                    set_workspace_status(
                        project, control_db, workspace_key.upper(), "archived",
                        expected_user_workspace_key=user_key, request_key=key, actor="local-owner",
                        role="owner", source="cli", after_mutation=interrupted_shutdown,
                    )
                except WorkspaceMutationRepairRequired as error:
                    assert error.intent["workspaceKey"] == workspace_key.upper()
                    assert error.intent["status"] == "pending_repair"
                    return error.intent
                raise AssertionError("fixture did not interrupt the published archive")

            unfinished_key = "unsettled-archive"
            unfinished = archive_with_failed_shutdown(unfinished_key)
            change_status_through_cli("restore", restore_key)
            assert cli_output.call_args.args[0]["workspace"] == restore_receipt["result"]
            assert find_workspace(project, control_db, workspace_key)["status"] == "archived"
            try:
                change_status_through_cli("restore", unfinished_key)
            except WorkspaceMutationRequestConflict:
                pass
            else:
                raise AssertionError("restore reused an archive request key")
            blocked_key = "new-restore-during-archive-repair"
            for key in (historical_key, blocked_key):
                try:
                    change_status_through_cli("restore", key)
                except WorkspaceMutationPendingRepair:
                    pass
                else:
                    raise AssertionError("restore executed before its archive settled")
            assert read_intent(project, historical_key) == historical
            assert read_intent(project, blocked_key) is None
            assert read_intent(project, unfinished_key) == unfinished

            set_workspace_status(
                project, control_db, workspace_key.upper(), "archived",
                expected_user_workspace_key=user_key, request_key=unfinished_key,
                actor="local-owner", role="owner", source="cli",
            )
            change_status_through_cli("restore", historical_key)
            assert read_intent(project, historical_key)["status"] == "success"

            startup_archive = archive_with_failed_shutdown("startup-archive-before-new-restore")
            try:
                change_status_through_cli("restore", blocked_key)
            except WorkspaceMutationPendingRepair:
                pass
            else:
                raise AssertionError("restore recorded unconfirmed work for startup")
            assert recover_pending_workspace_mutations(project, control_db) == {
                "pending": 1, "recovered": 1, "recoveredIntentKeys": [startup_archive["intentKey"]], "failures": [],
            }
            assert read_intent(project, blocked_key) is None
            assert find_workspace(project, control_db, workspace_key)["status"] == "archived"
            change_status_through_cli("restore", blocked_key)
            assert find_workspace(project, control_db, workspace_key)["status"] == "active"


assert_startup_recovery_preserves_committed_cli_workspace_status()
print("Offline CLI workspace archive/restore and startup recovery regression passed")



def write_receipt_with_post_commit_contention(
    database: Path, write: Callable[[], dict], *, unchanged_replay: bool = False,
) -> dict:
    from unittest.mock import patch

    native_connect = sqlite3.connect
    opened = []
    with closing(native_connect(database)) as blocker:
        blocker.execute("PRAGMA journal_mode = DELETE")

        class LockAfterCommit(sqlite3.Connection):
            def commit(self) -> None:
                super().commit()
                if (self.total_changes or unchanged_replay) and not blocker.in_transaction:
                    # A different SQLite writer can take the lock as soon as this commit completes.
                    blocker.execute("BEGIN EXCLUSIVE")

        def connect(filename, **kwargs):
            kwargs["timeout"] = 0.05
            kwargs["factory"] = LockAfterCommit
            connection = native_connect(filename, **kwargs)
            opened.append(connection)
            return connection

        with patch.object(sqlite3, "connect", connect):
            receipt = write()
        assert blocker.in_transaction and len(opened) == 1
    return receipt


def assert_workspace_intent_receipt_is_read_before_commit(phase: str) -> None:
    fixture_root = Path(__file__).resolve().parents[1] / "tmp"
    with tempfile.TemporaryDirectory(prefix="ir-", dir=fixture_root) as temporary:
        project = Path(temporary)
        registry = workspace_registry_module
        database = credential_database_path(project)
        database.parent.mkdir(parents=True)
        user_key, workspace_key = "user-main", "main"
        result = {"key": workspace_key, "status": "archived"}

        def record() -> dict:
            receipt, replayed = registry._record_workspace_mutation_intent(
                project, request_key="intent-receipt", action="workspace.archive",
                actor="local-owner", role="owner", source="frontend",
                user_workspace_key=user_key, workspace_key=workspace_key,
                payload={"expectedUserWorkspaceKey": user_key, "workspaceKey": workspace_key, "status": "archived"},
            )
            assert not replayed
            return receipt

        if phase == "record":
            write = record
        else:
            recorded = record()
            intent_key = recorded["intentKey"]
            if phase == "claim":
                write = lambda: registry._mark_workspace_mutation_started(project, intent_key)
            else:
                registry._mark_workspace_mutation_started(project, intent_key)
                write = lambda: registry._finalize_workspace_mutation_intent(
                    project, intent_key, status="success", result=result,
                )

        receipt = write_receipt_with_post_commit_contention(database, write)

        expected_status = {"record": "intent", "claim": "pending_repair", "settle": "success"}
        assert receipt["status"] == expected_status[phase]
        assert receipt["sideEffectsStarted"] == (phase != "record")
        assert receipt["result"] == (result if phase == "settle" else None)
        assert receipt == registry.workspace_mutation_intent_for_request(project, "intent-receipt")


for intent_receipt_phase in ("record", "claim", "settle"):
    assert_workspace_intent_receipt_is_read_before_commit(intent_receipt_phase)
print("Workspace intent receipts stay in their write transaction")


def assert_cli_lifecycle_receipt_is_read_before_commit(phase: str) -> None:
    fixture_root = Path(__file__).resolve().parents[1] / "tmp"
    with tempfile.TemporaryDirectory(prefix="qr-", dir=fixture_root) as temporary:
        project = Path(temporary)
        database = credential_database_path(project)
        database.parent.mkdir(parents=True)
        request_key = "cli-lifecycle-receipt"
        result = {"workspace": {"status": "archived"}, "executionOwner": "web-service"}

        def enqueue(key=request_key):
            return enqueue_cli_workspace_lifecycle_request(
                project, request_key=key, action="archive-workspace",
                user_workspace_key="user-main", workspace_key="main",
            )

        def finish(status="succeeded", **receipt):
            return finalize_cli_workspace_lifecycle_request(project, request_key, status=status, **receipt)

        if phase != "enqueue":
            enqueue()
        if phase in {"requeue", "replay", "resume", "settle"}:
            assert claim_cli_workspace_lifecycle_request(project)["requestKey"] == request_key
        if phase == "requeue":
            finish("pending_repair", error={"code": "TEST_INTERRUPTED"})
        elif phase == "replay":
            original = finish(result=result)
        elif phase == "resume":
            enqueue("later-lifecycle-request")

        def write() -> dict:
            if phase in {"enqueue", "requeue", "replay"}:
                receipt, replayed = enqueue()
                assert replayed == (phase != "enqueue")
                return receipt
            if phase in {"claim", "resume"}:
                receipt = claim_cli_workspace_lifecycle_request(project)
                assert receipt is not None
                return receipt
            return finish(result=result)

        receipt = write_receipt_with_post_commit_contention(database, write, unchanged_replay=phase == "replay")
        expected_status = {
            "enqueue": "queued", "requeue": "queued", "replay": "succeeded",
            "claim": "running", "resume": "running", "settle": "succeeded",
        }
        assert receipt["requestKey"] == request_key and receipt["status"] == expected_status[phase]
        assert receipt == cli_workspace_lifecycle_request(project, request_key)
        if phase == "requeue":
            assert receipt["error"] is None and receipt["completedAt"] is None
        elif phase == "replay":
            assert receipt == original


for cli_receipt_phase in ("enqueue", "requeue", "replay", "claim", "resume", "settle"):
    assert_cli_lifecycle_receipt_is_read_before_commit(cli_receipt_phase)
print("CLI lifecycle queue receipts stay in their write transaction")


def assert_startup_recovery_preserves_committed_cli_user_workspace_update(kind: str) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    fixture_root = Path(__file__).resolve().parents[1] / "tmp"
    assert fixture_root.resolve(strict=True) == fixture_root
    with tempfile.TemporaryDirectory(prefix="uu-", dir=fixture_root) as temporary:
        project = Path(temporary)
        control_db = project / "financial_reports.sqlite"
        control_db.touch()
        create_default_business_database(project)
        load_workspace_registry(project, control_db)
        registry = workspace_registry_module
        user_gate = registry.user_workspace_operation_lifecycle
        read_intent = registry.workspace_mutation_intent_for_request
        first_key, second_key = "user-first-before-startup", "user-second-after-commit"
        first_ready = threading.Event()
        release_first = threading.Event()
        startup_ready = threading.Event()
        release_startup = threading.Event()

        def run_cli(*arguments: str) -> None:
            args = bi_cli_module.build_parser().parse_args(["--json", *arguments])
            user_scope = bi_cli_module._cli_authentication_user_workspace_key(args, None)
            bi_cli_module._authenticate_cli_user_workspace(args, user_scope)
            with bi_cli_module.cli_command_database_lifecycle(args):
                args.func(args)

        with (
            patch.object(bi_cli_module, "ROOT", project),
            patch.object(bi_cli_module, "DB_PATH", control_db),
            patch.object(bi_cli_module, "probe_abcd_web_service", return_value=(
                bi_cli_module.ABCD_WEB_SERVICE_CONNECTION_REFUSED, "synthetic offline state",
            )),
            patch.object(bi_cli_module, "print_payload") as cli_output,
        ):
            run_cli(
                "create-user-workspace", "--name", "User startup recovery fixture",
                "--source-workspace", DEFAULT_WORKSPACE_KEY, "--no-password",
            )
            created = cli_output.call_args.args[0]
            user_key = created["userWorkspace"]["key"]
            child_key = created["workspace"]["key"]
            assert not registry.user_workspace_password_required(project, user_key)
            if kind == "status":
                write_method = "_set_user_workspace_status_once"
                updates = (
                    (("archive-user-workspace", user_key, "--yes"), "archived"),
                    (("restore-user-workspace", user_key, "--yes"), "active"),
                )
            else:
                write_method = "_rename_user_workspace_once"
                updates = (
                    (("rename-user-workspace", user_key, "--yes", "--name", "First user name"), "First user name"),
                    (("rename-user-workspace", user_key, "--yes", "--name", "Second user name"), "Second user name"),
                )
            (first_args, first_value), (second_args, second_value) = updates
            write = getattr(registry, write_method)

            def pause_first_write(*args, **kwargs):
                if threading.current_thread().name.startswith("fixture-cli-user-update"):
                    first_ready.set()
                    assert release_first.wait(10), "user update fixture timed out before releasing the CLI"
                return write(*args, **kwargs)

            def pause_startup_at_user_gate(root, db_path, key, **kwargs):
                if threading.current_thread().name.startswith("fixture-user-update-startup"):
                    assert (root, db_path, key, kwargs) == (project, control_db, user_key, {})
                    startup_ready.set()
                    assert release_startup.wait(10), "user update fixture timed out before releasing startup"
                return user_gate(root, db_path, key, **kwargs)

            with (
                patch.object(registry, write_method, new=pause_first_write),
                patch.object(registry, "user_workspace_operation_lifecycle", new=pause_startup_at_user_gate),
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="fixture-cli-user-update") as cli_worker,
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="fixture-user-update-startup") as startup_worker,
            ):
                first = cli_worker.submit(run_cli, *first_args, "--request-key", first_key)
                try:
                    assert first_ready.wait(5), "CLI did not reach the pending user update"
                    assert read_intent(project, first_key)["status"] == "pending_repair"
                    startup = startup_worker.submit(recover_pending_workspace_mutations, project, control_db)
                    assert startup_ready.wait(5), "startup did not reach the user and child workspaces gate"
                    release_first.set()
                    first.result(timeout=10)
                    first_receipt = read_intent(project, first_key)
                    assert first_receipt["status"] == "success" and first_receipt["result"][kind] == first_value
                    run_cli(*second_args, "--request-key", second_key)
                    second_receipt = read_intent(project, second_key)
                    assert second_receipt["status"] == "success" and second_receipt["result"][kind] == second_value
                finally:
                    release_first.set()
                    release_startup.set()
                startup_report = startup.result(timeout=10)
                assert startup_report == {
                    "pending": 1, "recovered": 0, "recoveredIntentKeys": [], "failures": [],
                }, startup_report

            assert read_intent(project, first_key) == first_receipt
            assert read_intent(project, second_key) == second_receipt
            for args, key, receipt in (
                (first_args, first_key, first_receipt), (second_args, second_key, second_receipt),
            ):
                run_cli(*args, "--request-key", key)
                assert cli_output.call_args.args[0]["userWorkspace"] == receipt["result"]
                current = registry.find_user_workspace(project, control_db, user_key)
                assert current[kind] == second_value
                if kind == "status":
                    assert current.get("archivedAt") is None and current.get("purgeAfter") is None
            audit = list_workspace_mutation_audit_events(project, user_workspace_key=user_key, workspace_key=child_key)
            assert {event["requestKey"]: event["status"] for event in audit if event["requestKey"] in {first_key, second_key}} == {
                first_key: "success", second_key: "success",
            }


assert_startup_recovery_preserves_committed_cli_user_workspace_update("status")
assert_startup_recovery_preserves_committed_cli_user_workspace_update("name")
print("Offline CLI user workspace status and rename startup recovery regression passed")


with tempfile.TemporaryDirectory(prefix="abcd-cli-lock-recheck-user-archive-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(
        root,
        ('CREATE TABLE "业务数据" ("值" INTEGER)',),
    )
    user_workspace, workspace = create_user_workspace(
        root,
        main_db,
        "CLI 父级锁后复验",
        source_workspace_key="main",
    )
    _, workspace_db = resolve_workspace_storage_path(root, main_db, workspace["key"])
    args = SimpleNamespace(command="preferences", db=workspace_db, workspace_info=dict(workspace))
    original_root = bi_cli_module.ROOT
    original_db_path = bi_cli_module.DB_PATH
    failures: list[BaseException] = []

    bi_cli_module.ROOT = root
    bi_cli_module.DB_PATH = main_db
    try:
        set_user_workspace_status(root, main_db, user_workspace["key"], "archived")
        try:
            with bi_cli_module.cli_command_database_lifecycle(args):
                raise AssertionError("CLI write entered an archived parent user workspace")
        except bi_cli_module.CliError as error:
            failures.append(error)
    finally:
        bi_cli_module.ROOT = original_root
        bi_cli_module.DB_PATH = original_db_path
    assert len(failures) == 1 and "用户工作区已归档" in str(failures[0]), failures

print("CLI parent user workspace revalidation regression passed")


def write_talent_workbook(path: Path, rows: list[list[object]]) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    workbook.close()


def insert_test_relationship(
    connection: sqlite3.Connection,
    relation_key: str,
    left_table: str,
    right_table: str,
    left_field: str,
    right_field: str,
    sort: int,
) -> None:
    timestamp = "2026-07-17T12:00:00"
    connection.execute(
        '''
        INSERT INTO "数据源关系" (
            "关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON",
            "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间"
        ) VALUES (?, ?, ?, ?, ?, '{}', 'left', 1, ?, ?, ?)
        ''',
        (
            relation_key,
            relation_key,
            left_table,
            right_table,
            json.dumps([{"leftField": left_field, "rightField": right_field}], ensure_ascii=False),
            sort,
            timestamp,
            timestamp,
        ),
    )


with tempfile.TemporaryDirectory(prefix="abcd-workspace-pure-list-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    credential_db = root / "workspaces" / "workspace_registry.sqlite"

    assert not credential_db.exists()
    public_users = list_user_workspaces(root, main_db)
    assert len(public_users) == 1
    assert public_users[0]["memberCount"] == 1
    assert not credential_db.exists(), "listing user workspaces must not create the credential database"

    workspace_registry_module.set_user_workspace_member(
        root,
        "user-main",
        "enabled-editor",
        "启用编辑者",
        "editor",
    )
    workspace_registry_module.set_user_workspace_member(
        root,
        "user-main",
        "disabled-viewer",
        "停用查看者",
        "viewer",
        enabled=False,
    )
    with closing(sqlite3.connect(credential_db)) as connection:
        connection.execute(
            "DELETE FROM user_workspace_members WHERE user_workspace_key = ? AND member_key = 'local-owner'",
            ("user-main",),
        )
        connection.commit()
    public_users = list_user_workspaces(root, main_db)
    assert public_users[0]["memberCount"] == 2

print("pure user workspace listing regression passed")


with tempfile.TemporaryDirectory(prefix="abcd-cli-workspace-lifecycle-broker-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(
        root,
        (
            'CREATE TABLE "业务数据" ("值" INTEGER)',
            'INSERT INTO "业务数据" VALUES (1)',
        ),
    )
    load_workspace_registry(root, main_db)

    renamed_user = rename_user_workspace(
        root,
        main_db,
        "user-main",
        "本机分析空间",
        request_key="cli-user-rename-contract",
        actor="local-owner",
        role="owner",
        source="cli",
    )
    assert renamed_user["name"] == "本机分析空间"
    assert rename_user_workspace(
        root,
        main_db,
        "user-main",
        "本机分析空间",
        request_key="cli-user-rename-contract",
        actor="local-owner",
        role="owner",
        source="cli",
    )["name"] == "本机分析空间"
    renamed_main = rename_workspace(
        root,
        main_db,
        "main",
        "正式分析沙盒",
        expected_user_workspace_key="user-main",
        request_key="cli-workspace-rename-contract",
        actor="local-owner",
        role="owner",
        source="cli",
    )
    assert renamed_main["name"] == "正式分析沙盒"
    conflict = expect_typed_error(
        lambda: rename_workspace(
            root,
            main_db,
            "main",
            "不同名称",
            expected_user_workspace_key="user-main",
            request_key="cli-workspace-rename-contract",
            actor="local-owner",
            role="owner",
            source="cli",
        ),
        WorkspaceMutationRequestConflict,
    )
    assert conflict.code == "WORKSPACE_MUTATION_REQUEST_CONFLICT"

    target = create_workspace(
        root,
        main_db,
        "待归档沙盒",
        mode="clone",
        user_workspace_key="user-main",
        request_key="cli-broker-target-create",
    )
    purge_target = create_workspace(
        root,
        main_db,
        "待永久删除沙盒",
        mode="blank",
        user_workspace_key="user-main",
        request_key="cli-broker-purge-target-create",
    )
    purge_target = set_workspace_status(
        root,
        main_db,
        purge_target["key"],
        "archived",
        expected_user_workspace_key="user-main",
        request_key="cli-broker-purge-target-archive",
        actor="local-owner",
        role="owner",
        source="cli",
    )
    archived_user_target, _ = create_user_workspace(
        root,
        main_db,
        "待归档用户工作区",
        source_workspace_key="main",
        request_key="cli-broker-user-create",
    )
    request, replayed = enqueue_cli_workspace_lifecycle_request(
        root,
        request_key="cli-broker-archive",
        action="archive-workspace",
        user_workspace_key="user-main",
        workspace_key=target["key"],
        payload={"workspace": target},
    )
    assert request["status"] == "queued" and replayed is False
    claimed = claim_cli_workspace_lifecycle_request(root)
    assert claimed and claimed["requestKey"] == "cli-broker-archive"
    old_root, old_db_path = dashboard_server.ROOT, dashboard_server.DB_PATH
    try:
        dashboard_server.ROOT = root
        dashboard_server.DB_PATH = main_db
        result = dashboard_server.execute_cli_workspace_lifecycle_request(claimed)
    finally:
        dashboard_server.ROOT = old_root
        dashboard_server.DB_PATH = old_db_path
    completed = finalize_cli_workspace_lifecycle_request(
        root,
        "cli-broker-archive",
        status="succeeded",
        result=result,
    )
    assert completed["status"] == "succeeded"
    assert find_workspace(root, main_db, target["key"])["status"] == "archived"
    replay, replayed = enqueue_cli_workspace_lifecycle_request(
        root,
        request_key="cli-broker-archive",
        action="archive-workspace",
        user_workspace_key="user-main",
        workspace_key=target["key"],
        payload={"workspace": target},
    )
    assert replayed is True and replay["status"] == "succeeded"
    assert cli_workspace_lifecycle_request(root, "cli-broker-archive")["result"]["executionOwner"] == "web-service"

    old_cli_root, old_cli_db_path = bi_cli_module.ROOT, bi_cli_module.DB_PATH
    old_server_root, old_server_db_path = dashboard_server.ROOT, dashboard_server.DB_PATH
    original_broker_execute = dashboard_server.execute_cli_workspace_lifecycle_request
    broker_execution_keys: list[str] = []

    def count_broker_execution(request: dict) -> dict:
        broker_execution_keys.append(str(request.get("requestKey") or ""))
        return original_broker_execute(request)

    broker_stop = threading.Event()
    broker_thread = threading.Thread(
        target=dashboard_server.run_cli_workspace_lifecycle_worker,
        args=(broker_stop,),
        daemon=True,
    )
    try:
        bi_cli_module.ROOT = root
        bi_cli_module.DB_PATH = main_db
        dashboard_server.ROOT = root
        dashboard_server.DB_PATH = main_db
        dashboard_server.execute_cli_workspace_lifecycle_request = count_broker_execution
        broker_thread.start()
        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_workspace_lifecycle(SimpleNamespace(
                command="restore-workspace",
                workspace=target["key"],
                request_key="cli-broker-restore",
                yes=True,
                json=True,
                timeout_seconds=10,
                service_owned_lifecycle=True,
            ))
        restore_receipt = json.loads(output.getvalue())
        assert restore_receipt["workspace"]["status"] == "active"
        assert restore_receipt["broker"] == {
            "executionOwner": "web-service",
            "queued": True,
            "replayed": False,
            "status": "succeeded",
        }
        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_list_workspaces(SimpleNamespace(
                user_workspace="user-main",
                status="all",
                json=True,
            ))
        listed = json.loads(output.getvalue())
        target_projection = next(item for item in listed["workspaces"] if item["key"] == target["key"])
        assert {
            "isDefault",
            "canArchive",
            "canRestore",
            "purgeAfter",
            "blockingReasons",
        }.issubset(target_projection)
        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_create_workspace_snapshot(SimpleNamespace(
                workspace=target["key"],
                label="CLI 恢复点回归",
                request_key="cli-snapshot-contract",
                yes=True,
                json=True,
            ))
        snapshot_receipt = json.loads(output.getvalue())
        assert snapshot_receipt["snapshot"]["status"] == "ready"
        snapshot_key = snapshot_receipt["snapshot"]["snapshotKey"]
        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_verify_workspace_snapshot(SimpleNamespace(
                workspace=target["key"],
                snapshot=snapshot_key,
                json=True,
            ))
        assert json.loads(output.getvalue())["verified"] is True

        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_user_workspace_lifecycle(SimpleNamespace(
                command="archive-user-workspace",
                user_workspace=archived_user_target["key"],
                request_key="cli-broker-user-archive",
                yes=True,
                json=True,
                timeout_seconds=10,
                service_owned_lifecycle=True,
            ))
        archived_user_receipt = json.loads(output.getvalue())
        assert archived_user_receipt["userWorkspace"]["status"] == "archived"
        assert archived_user_receipt["broker"]["executionOwner"] == "web-service"
        assert load_workspace_registry(root, main_db)["defaultUserWorkspaceKey"] == "user-main"

        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_user_workspace_lifecycle(SimpleNamespace(
                command="restore-user-workspace",
                user_workspace=archived_user_target["key"],
                request_key="cli-broker-user-restore",
                yes=True,
                json=True,
                timeout_seconds=10,
                service_owned_lifecycle=True,
            ))
        restored_user_receipt = json.loads(output.getvalue())
        assert restored_user_receipt["userWorkspace"]["status"] == "active"

        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_user_workspace_lifecycle(SimpleNamespace(
                command="archive-user-workspace",
                user_workspace="user-main",
                request_key="cli-broker-default-user-archive",
                yes=True,
                json=True,
                timeout_seconds=10,
                service_owned_lifecycle=True,
            ))
        assert json.loads(output.getvalue())["userWorkspace"]["status"] == "archived"
        assert (
            bi_cli_module._cli_default_user_workspace_key()
            == archived_user_target["key"]
        )
        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_list_workspaces(SimpleNamespace(
                user_workspace="",
                status="all",
                json=True,
            ))
        default_user_listing = json.loads(output.getvalue())
        assert default_user_listing["workspaces"]
        assert all(
            item["userWorkspaceKey"] == archived_user_target["key"]
            for item in default_user_listing["workspaces"]
        )

        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_user_workspace_lifecycle(SimpleNamespace(
                command="restore-user-workspace",
                user_workspace="user-main",
                request_key="cli-broker-default-user-restore",
                yes=True,
                json=True,
                timeout_seconds=10,
                service_owned_lifecycle=True,
            ))
        assert json.loads(output.getvalue())["userWorkspace"]["status"] == "active"

        purge_args = SimpleNamespace(
            command="delete-workspace",
            workspace=purge_target["key"],
            request_key="cli-broker-purge",
            yes=True,
            confirm_name=purge_target["name"],
            json=True,
            timeout_seconds=10,
            service_owned_lifecycle=True,
        )
        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_workspace_lifecycle(purge_args)
        purge_receipt = json.loads(output.getvalue())
        assert purge_receipt["workspace"]["key"] == purge_target["key"]
        assert purge_receipt["recoverySnapshot"]["status"] == "ready"
        assert purge_receipt["broker"] == {
            "executionOwner": "web-service",
            "queued": True,
            "replayed": False,
            "status": "succeeded",
        }
        first_purge_queue = cli_workspace_lifecycle_request(root, "cli-broker-purge")
        assert first_purge_queue and first_purge_queue["status"] == "succeeded"
        assert broker_execution_keys.count("cli-broker-purge") == 1
        expect_typed_error(
            lambda: find_workspace(root, main_db, purge_target["key"]),
            ValueError,
        )

        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_workspace_lifecycle(purge_args)
        replayed_purge_receipt = json.loads(output.getvalue())
        assert replayed_purge_receipt["recoverySnapshot"] == purge_receipt["recoverySnapshot"]
        assert replayed_purge_receipt["broker"]["replayed"] is True
        assert cli_workspace_lifecycle_request(root, "cli-broker-purge") == first_purge_queue
        assert broker_execution_keys.count("cli-broker-purge") == 1

        for rejected_args, expected_message in (
            (
                SimpleNamespace(**{
                    **vars(purge_args),
                    "confirm_name": f"{purge_target['name']}-wrong",
                }),
                "确认名称",
            ),
            (
                SimpleNamespace(**{
                    **vars(purge_args),
                    "workspace": "different-purge-target",
                }),
                "不同的工作区永久删除意图",
            ),
            (
                SimpleNamespace(**{
                    **vars(purge_args),
                    "request_key": "cli-broker-purge-wrong-key",
                }),
                "工作区不存在",
            ),
        ):
            error = expect_typed_error(
                lambda rejected_args=rejected_args: bi_cli_module.command_workspace_lifecycle(rejected_args),
                bi_cli_module.CliError,
            )
            assert expected_message in str(error), str(error)
        expect_typed_error(
            lambda: enqueue_cli_workspace_lifecycle_request(
                root,
                request_key="cli-broker-purge",
                action="delete-workspace",
                user_workspace_key="user-main",
                workspace_key=purge_target["key"],
                payload={
                    "workspace": purge_target,
                    "confirmationName": f"{purge_target['name']}-wrong",
                },
            ),
            WorkspaceMutationRequestConflict,
        )
        assert cli_workspace_lifecycle_request(root, "cli-broker-purge") == first_purge_queue
        assert broker_execution_keys.count("cli-broker-purge") == 1

        output = io.StringIO()
        with redirect_stdout(output):
            bi_cli_module.command_list_user_workspaces(SimpleNamespace(
                status="all",
                json=True,
            ))
        listed_users = json.loads(output.getvalue())
        listed_user_target = next(
            item for item in listed_users["userWorkspaces"]
            if item["key"] == archived_user_target["key"]
        )
        assert {
            "isDefault",
            "canArchive",
            "canRestore",
            "canDelete",
            "purgeAfter",
            "blockingReasons",
        }.issubset(listed_user_target)
    finally:
        broker_stop.set()
        broker_thread.join(timeout=10)
        bi_cli_module.ROOT = old_cli_root
        bi_cli_module.DB_PATH = old_cli_db_path
        dashboard_server.ROOT = old_server_root
        dashboard_server.DB_PATH = old_server_db_path
        dashboard_server.execute_cli_workspace_lifecycle_request = original_broker_execute
    assert not broker_thread.is_alive()
    assert find_workspace(root, main_db, target["key"])["status"] == "active"

    original_claim = dashboard_server.claim_cli_workspace_lifecycle_request
    original_server_root = dashboard_server.ROOT
    idle_stop = threading.Event()
    idle_claim_count = [0]

    def count_idle_claims(_root: Path):
        idle_claim_count[0] += 1
        return None

    dashboard_server.claim_cli_workspace_lifecycle_request = count_idle_claims
    dashboard_server.ROOT = root
    idle_thread = threading.Thread(
        target=dashboard_server.run_cli_workspace_lifecycle_worker,
        args=(idle_stop,),
        daemon=True,
    )
    try:
        idle_thread.start()
        time.sleep(0.35)
    finally:
        idle_stop.set()
        idle_thread.join(timeout=2)
        dashboard_server.claim_cli_workspace_lifecycle_request = original_claim
        dashboard_server.ROOT = original_server_root
    assert not idle_thread.is_alive()
    assert idle_claim_count[0] == 1, "idle broker must not hot-poll the credential database"

print("CLI workspace rename and service-owned lifecycle broker regression passed")


with tempfile.TemporaryDirectory(prefix="abcd-workspace-snapshot-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(
        root,
        (
            'CREATE TABLE "业务数据" ("值" INTEGER)',
            'INSERT INTO "业务数据" VALUES (7)',
        ),
    )
    load_workspace_registry(root, main_db)
    source_workspace = create_workspace(
        root,
        main_db,
        "待恢复源沙盒",
        mode="clone",
        user_workspace_key="user-main",
    )
    _, source_db = resolve_workspace_storage_path(root, main_db, source_workspace["key"])
    source_connection = open_business_database(
        root,
        source_db,
        source_workspace["key"],
    )
    try:
        source_connection.execute('UPDATE "业务数据" SET "值" = 41')
        active_payload = b"id,value\nactive-1,pending\n"
        active_upload_receipt = persist_upload_stream(
            source_connection,
            root,
            "user-main",
            source_workspace["key"],
            "active-replace.csv",
            io.BytesIO(active_payload),
            len(active_payload),
            request_key="snapshot-active-upload",
            max_body_bytes=1024 * 1024,
        )
        active_job, _ = create_import_job(
            source_connection,
            upload_token=active_upload_receipt["uploadToken"],
            user_workspace_key="user-main",
            workspace_key=source_workspace["key"],
            execution="direct",
            action="replace",
            table_key="业务数据",
            request_key="snapshot-active-import",
            project_root=root,
        )
        active_stage = str(active_job["stagingTable"])
        active_stage_payload = os.urandom(4 * 1024 * 1024)
        source_connection.execute(f'CREATE TABLE "{active_stage}" ("id" TEXT, "payload" BLOB)')
        source_connection.execute(f'INSERT INTO "{active_stage}" VALUES (?, ?)', ("active-1", active_stage_payload))
        update_upload_staging(
            source_connection,
            active_upload_receipt["uploadToken"],
            active_job["userWorkspaceKey"],
            active_job["workspaceKey"],
            {"status": "ready", "rowCount": 1},
        )

        completed_payload = b"id,value\ncomplete-1,done\n"
        completed_upload_receipt = persist_upload_stream(
            source_connection,
            root,
            "user-main",
            source_workspace["key"],
            "completed-append.csv",
            io.BytesIO(completed_payload),
            len(completed_payload),
            request_key="snapshot-completed-upload",
            max_body_bytes=1024 * 1024,
        )
        completed_job, _ = create_import_job(
            source_connection,
            upload_token=completed_upload_receipt["uploadToken"],
            user_workspace_key="user-main",
            workspace_key=source_workspace["key"],
            execution="direct",
            action="append",
            table_key="业务数据",
            request_key="snapshot-completed-import",
            project_root=root,
        )
        completed_stage = str(completed_job["stagingTable"])
        source_connection.execute(f'CREATE TABLE "{completed_stage}" ("id" TEXT, "value" TEXT)')
        source_connection.execute(f'INSERT INTO "{completed_stage}" VALUES (?, ?)', ("complete-1", "done"))
        update_upload_staging(
            source_connection,
            completed_upload_receipt["uploadToken"],
            completed_job["userWorkspaceKey"],
            completed_job["workspaceKey"],
            {"status": "ready", "rowCount": 1},
        )
        update_import_job(
            source_connection,
            completed_job["jobKey"],
            completed_job["userWorkspaceKey"],
            completed_job["workspaceKey"],
            status="succeeded",
            stage="completed",
            progress=100,
            message="导入完成",
            result={"importResult": {"insertedRows": 1}},
        )
        mark_upload_consumed(
            source_connection, completed_upload_receipt["uploadToken"], completed_job["userWorkspaceKey"], completed_job["workspaceKey"],
        )
        source_connection.execute(
            f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "暂存表名" = \'\' WHERE "任务键" = ?',
            (completed_job["jobKey"],),
        )
        source_connection.execute(
            f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "暂存表名" = \'\' WHERE "上传令牌" = ?',
            (completed_upload_receipt["uploadToken"],),
        )

        no_stage_payload = b"id,value\nno-stage-1,pending\n"
        no_stage_upload_receipt = persist_upload_stream(
            source_connection,
            root,
            "user-main",
            source_workspace["key"],
            "no-stage.csv",
            io.BytesIO(no_stage_payload),
            len(no_stage_payload),
            request_key="snapshot-no-stage-upload",
            max_body_bytes=1024 * 1024,
        )
        no_stage_job, _ = create_import_job(
            source_connection,
            upload_token=no_stage_upload_receipt["uploadToken"],
            user_workspace_key="user-main",
            workspace_key=source_workspace["key"],
            execution="preview",
            action="replace",
            table_key="业务数据",
            request_key="snapshot-no-stage-import",
            project_root=root,
        )
        update_import_job(
            source_connection,
            no_stage_job["jobKey"],
            no_stage_job["userWorkspaceKey"],
            no_stage_job["workspaceKey"],
            status="preview-ready",
            stage="preview-ready",
            progress=100,
        )
        source_connection.execute(
            f'UPDATE "{IMPORT_EXECUTION_JOB_TABLE}" SET "暂存表名" = \'\' WHERE "任务键" = ?',
            (no_stage_job["jobKey"],),
        )
        source_connection.execute(
            f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "暂存表名" = \'\' WHERE "上传令牌" = ?',
            (no_stage_upload_receipt["uploadToken"],),
        )

        fresh_payload = b"id,value\nfresh-1,waiting\n"
        fresh_upload_receipt = persist_upload_stream(
            source_connection,
            root,
            "user-main",
            source_workspace["key"],
            "fresh-upload.csv",
            io.BytesIO(fresh_payload),
            len(fresh_payload),
            request_key="snapshot-fresh-upload",
            max_body_bytes=1024 * 1024,
        )
        source_connection.execute(
            f'UPDATE "{IMPORT_UPLOAD_TABLE}" SET "暂存表名" = \'\' WHERE "上传令牌" = ?',
            (fresh_upload_receipt["uploadToken"],),
        )
        ensure_product_hardening_tables(source_connection)
        record_audit_event(
            source_connection,
            spec=AuditEventSpec(
                user_workspace_key="user-main",
                workspace_key=source_workspace["key"],
                actor="regression-owner",
                role="owner",
                source="regression",
                object_type="import-job",
                object_key=completed_job["jobKey"],
                action="complete",
                request_key="snapshot-completed-import-audit",
                details={"insertedRows": 1},
            ),
        )
        source_connection.commit()
        active_upload = get_upload(
            source_connection,
            active_upload_receipt["uploadToken"],
            "user-main",
            source_workspace["key"],
            project_root=root,
        )
        active_upload_path = Path(active_upload["path"])
        no_stage_upload_path = Path(get_upload(
            source_connection,
            no_stage_upload_receipt["uploadToken"],
            "user-main",
            source_workspace["key"],
            project_root=root,
        )["path"])
        fresh_upload_path = Path(get_upload(
            source_connection,
            fresh_upload_receipt["uploadToken"],
            "user-main",
            source_workspace["key"],
            project_root=root,
        )["path"])
        completed_upload_path = Path(source_connection.execute(
            f'SELECT "存储路径" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
            (completed_upload_receipt["uploadToken"],),
        ).fetchone()[0])
        source_connection.execute(
            f'INSERT INTO "{IMPORT_UPLOAD_TABLE}" '
            '("上传令牌", "用户工作区键", "沙盒工作区键", "上传请求键", "文件名", "扩展名", '
            '"文件大小", "文件摘要", "存储路径", "状态", "认领任务键", "暂存表名", "暂存JSON", '
            '"创建时间", "更新时间", "过期时间") '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 'Ready', '', '', '{}', ?, ?, ?)",
            (
                "upload_cleared_history_000000000001",
                "user-main",
                source_workspace["key"],
                "snapshot-cleared-history-upload",
                "cleared-history.csv",
                ".csv",
                0,
                "0" * 64,
                "2026-08-13T00:00:00",
                "2026-08-13T00:00:00",
                "2099-01-01T00:00:00",
            ),
        )
        source_connection.commit()
        assert active_upload_path.read_bytes() == active_payload
        assert no_stage_upload_path.read_bytes() == no_stage_payload
        assert fresh_upload_path.read_bytes() == fresh_payload
        assert completed_upload_path.read_bytes() == completed_payload
        save_setting_overrides(
            root,
            main_db,
            "user-main",
            source_workspace["key"],
            "workspace",
            {"themeKey": "L3", "domainEnhancementPackKey": "none"},
        )
        source_connection.close()
        original_path_replace = Path.replace
        transient_publish_failures = [0]

        def replace_with_transient_windows_lock(path: Path, target: Path) -> Path:
            if (
                os.name == "nt"
                and path.is_dir()
                and path.name.startswith(".snapshot-")
                and path.name.endswith(".tmp")
                and transient_publish_failures[0] < 2
            ):
                transient_publish_failures[0] += 1
                raise PermissionError(13, "regression: transient snapshot scanner lock", str(path), 5)
            return original_path_replace(path, target)

        Path.replace = replace_with_transient_windows_lock
        try:
            snapshot = create_workspace_snapshot(
                root,
                main_db,
                "user-main",
                source_workspace["key"],
                label="删除前恢复点",
                reason="before-permanent-delete",
                request_key="snapshot-create-1",
                actor="regression-owner",
                role="owner",
                source="regression",
            )
        finally:
            Path.replace = original_path_replace
        assert transient_publish_failures[0] == (2 if os.name == "nt" else 0)
        replayed_snapshot = create_workspace_snapshot(
            root,
            main_db,
            "user-main",
            source_workspace["key"],
            label="删除前恢复点",
            reason="before-permanent-delete",
            request_key="snapshot-create-1",
            actor="regression-owner",
            role="owner",
            source="regression",
        )
        assert replayed_snapshot["snapshotKey"] == snapshot["snapshotKey"]
        assert snapshot["status"] == "ready"
        assert snapshot["scope"]["userWorkspaceKey"] == "user-main"
        assert snapshot["scope"]["workspaceKey"] == source_workspace["key"]
        snapshot_manifest = json.loads(
            (
                root
                / "workspaces"
                / ".snapshots"
                / "user-main"
                / source_workspace["key"]
                / snapshot["snapshotKey"]
                / "manifest.json"
            ).read_text(encoding="utf-8")
        )
        assert "workspaceSettingsOverride" not in snapshot
        assert snapshot_manifest["workspaceSettingsOverride"] == {
            "domainEnhancementPackKey": "none",
            "themeKey": "L3",
        }
        assert snapshot_manifest["runtimeSanitizer"] == {
            "sanitizerVersion": "abcd.snapshot-runtime-sanitizer.v1",
            "counts": {
                "matchedStageReferences": 2,
                "removedStageTables": 2,
                "terminatedImportJobs": 2,
                "consumedImportUploads": 3,
                "cleanedJobStageReferences": 1,
                "cleanedUploadArtifacts": 4,
            },
        }
        snapshot_database = (
            root
            / "workspaces"
            / ".snapshots"
            / "user-main"
            / source_workspace["key"]
            / snapshot["snapshotKey"]
            / "workspace.duckdb"
        )
        snapshot_files_before_restore = {
            path.name: checksum(path)
            for path in snapshot_database.parent.iterdir()
            if path.is_file()
        }
        with closing(CONTROLLED_DUCKDB.connect(str(snapshot_database), read_only=True)) as snapshot_connection:
            assert snapshot_connection.execute(
                "SELECT COUNT(*) FROM duckdb_tables() "
                "WHERE internal = false AND temporary = false AND table_name LIKE '__abcd_import_stage_%'"
            ).fetchone()[0] == 0
            sanitized_job = snapshot_connection.execute(
                f'SELECT "状态", "暂存表名", "错误JSON" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (active_job["jobKey"],),
            ).fetchone()
            assert sanitized_job[0:2] == ("canceled", "")
            assert json.loads(sanitized_job[2])["code"] == "SNAPSHOT_TRANSIENT_IMPORT_REMOVED"
            sanitized_upload = snapshot_connection.execute(
                f'SELECT "状态", "存储路径", "暂存表名", "暂存JSON" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
                (active_upload_receipt["uploadToken"],),
            ).fetchone()
            assert sanitized_upload == ("consumed", "", "", "{}")
            completed_history = snapshot_connection.execute(
                f'SELECT "状态", "结果JSON", "暂存表名" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (completed_job["jobKey"],),
            ).fetchone()
            assert completed_history[0] == "succeeded"
            assert json.loads(completed_history[1])["importResult"]["insertedRows"] == 1
            assert completed_history[2] == ""
            assert snapshot_connection.execute(
                f'SELECT "状态" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
                (no_stage_job["jobKey"],),
            ).fetchone()[0] == "canceled"
            assert snapshot_connection.execute(
                f'SELECT "状态", "存储路径" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
                (fresh_upload_receipt["uploadToken"],),
            ).fetchone() == ("consumed", "")
            history_upload = snapshot_connection.execute(
                f'SELECT "状态", "存储路径" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
                ("upload_cleared_history_000000000001",),
            ).fetchone()
            assert history_upload == ("Ready", ""), history_upload
            assert snapshot_connection.execute(
                f'SELECT COUNT(*) FROM "{IMPORT_UPLOAD_TABLE}" '
                'WHERE "存储路径" <> \'\' OR "认领任务键" <> \'\' OR "暂存表名" <> \'\' OR "暂存JSON" <> \'{}\''
            ).fetchone()[0] == 0
            assert snapshot_connection.execute(
                f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
                ("snapshot-completed-import-audit",),
            ).fetchone()[0] == 1
        source_connection = open_business_database(
            root,
            source_db,
            source_workspace["key"],
        )
        assert source_connection.execute(f'SELECT COUNT(*) FROM "{active_stage}"').fetchone()[0] == 1
        assert source_connection.execute(f'SELECT COUNT(*) FROM "{completed_stage}"').fetchone()[0] == 1
        assert tuple(source_connection.execute(
            f'SELECT "状态", "暂存表名" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
            (active_job["jobKey"],),
        ).fetchone()) == ("staging", active_stage)
        assert tuple(source_connection.execute(
            f'SELECT "状态", "存储路径" FROM "{IMPORT_UPLOAD_TABLE}" WHERE "上传令牌" = ?',
            (active_upload_receipt["uploadToken"],),
        ).fetchone()) == ("staged", str(active_upload_path))
        assert active_upload_path.read_bytes() == active_payload
        assert no_stage_upload_path.read_bytes() == no_stage_payload
        assert fresh_upload_path.read_bytes() == fresh_payload
        assert completed_upload_path.read_bytes() == completed_payload
        assert snapshot["sizeBytes"] > 0 and len(snapshot["sha256"]) == 64
        snapshot_root = root / "workspaces" / ".snapshots"
        assert snapshot_root in (snapshot_root / "user-main" / source_workspace["key"] / snapshot["snapshotKey"]).parents
        assert not (source_db.parent / "snapshots").exists()

        simulated_junction = snapshot_lifecycle_module.snapshot_root(root) / "user-main"

        class SimulatedJunctionPath:
            @staticmethod
            def is_symlink() -> bool:
                return False

            @staticmethod
            def is_junction() -> bool:
                return True

        assert snapshot_lifecycle_module.path_is_symlink_or_junction(SimulatedJunctionPath()) is True
        original_path_is_link_like = snapshot_lifecycle_module.path_is_symlink_or_junction

        def report_simulated_snapshot_junction(path: Path) -> bool:
            return path == simulated_junction or original_path_is_link_like(path)

        snapshot_lifecycle_module.path_is_symlink_or_junction = report_simulated_snapshot_junction
        try:
            junction_error = expect_typed_error(
                lambda: snapshot_lifecycle_module.user_workspace_snapshot_directory(
                    root,
                    "user-main",
                ),
                WorkspaceSnapshotError,
            )
        finally:
            snapshot_lifecycle_module.path_is_symlink_or_junction = original_path_is_link_like
        assert "目录联接" in str(junction_error)

        if os.name == "nt":
            junction_path = snapshot_root / "user-junction-probe"
            junction_result = subprocess.run(
                ["cmd", "/d", "/c", "mklink", "/J", str(junction_path), str(snapshot_root / "user-main")],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            if junction_result.returncode == 0:
                try:
                    dynamic_junction_error = expect_typed_error(
                        lambda: snapshot_lifecycle_module.user_workspace_snapshot_directory(
                            root,
                            "user-junction-probe",
                        ),
                        WorkspaceSnapshotError,
                    )
                    assert "目录联接" in str(dynamic_junction_error)
                finally:
                    junction_path.rmdir()
                assert (snapshot_root / "user-main").is_dir(), "removing the junction must preserve its target"

        isolated_user, isolated_workspace = create_user_workspace(root, main_db, "隔离验证用户")
        assert list_workspace_snapshots(
            root,
            main_db,
            isolated_user["key"],
            source_workspace["key"],
        ) == []
        isolated_error = expect_typed_error(
            lambda: verify_workspace_snapshot(
                root,
                main_db,
                isolated_user["key"],
                source_workspace["key"],
                snapshot["snapshotKey"],
            ),
            WorkspaceSnapshotError,
        )
        assert isolated_error.status == "missing"
        isolated_snapshot = create_workspace_snapshot(
            root,
            main_db,
            isolated_user["key"],
            isolated_workspace["key"],
            label="删除前恢复点",
            reason="before-permanent-delete",
            request_key="snapshot-create-1",
            actor="regression-owner",
            role="owner",
            source="regression",
        )
        assert isolated_snapshot["snapshotKey"] != snapshot["snapshotKey"]
        isolated_restored = restore_workspace_snapshot(
            root,
            main_db,
            isolated_user["key"],
            isolated_workspace["key"],
            isolated_snapshot["snapshotKey"],
            "从恢复点新建",
            request_key="snapshot-restore-1",
            actor="regression-owner",
            role="owner",
            source="regression",
        )
        assert isolated_restored["workspace"]["userWorkspaceKey"] == isolated_user["key"]
        assert isolated_restored["workspace"]["storageEngine"] == "duckdb"
    finally:
        source_connection.close()

    with closing(open_business_database(root, source_db, source_workspace["key"])) as connection:
        assert connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0] == 41
        connection.execute('UPDATE "业务数据" SET "值" = 99')
        connection.commit()
    save_setting_overrides(
        root,
        main_db,
        "user-main",
        source_workspace["key"],
        "workspace",
        {"themeKey": "D2"},
    )
    source_folder_copy = create_import_folder_copy(
        root,
        "user-main",
        source_workspace["key"],
        root_name="待工作区删除清理",
        expected_files=1,
        expected_bytes=1,
        request_key="workspace-purge-folder-copy",
        source="regression",
    )
    source_folder_copy_scope = import_folder_copy_workspace_directory(
        root,
        "user-main",
        source_workspace["key"],
    )
    assert source_folder_copy["status"] == "copying" and source_folder_copy_scope.is_dir()
    set_workspace_status(root, main_db, source_workspace["key"], "archived")
    archived_snapshot = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        source_workspace["key"],
        label="归档沙盒删除前恢复点",
        reason="before-permanent-delete",
        request_key="snapshot-create-archived-source",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    assert archived_snapshot["status"] == "ready"
    delete_workspace(root, main_db, source_workspace["key"])
    assert not source_db.exists()
    assert not source_folder_copy_scope.exists()
    assert not list(source_folder_copy_scope.parent.glob(f"{source_folder_copy_scope.name}.deleting-*"))
    user_snapshots = list_user_workspace_snapshots(root, main_db, "user-main")
    assert {item["snapshotKey"] for item in user_snapshots} == {
        snapshot["snapshotKey"],
        archived_snapshot["snapshotKey"],
    }
    assert snapshot["scope"]["workspaceKey"] == source_workspace["key"]

    original_registry_uuid4 = workspace_registry_module.uuid.uuid4
    reserved_suffix = str(source_workspace["key"]).rsplit("-", 1)[-1]
    planned_suffixes = iter((reserved_suffix, "cafebabe"))

    def collide_once_with_deleted_workspace_key():
        try:
            return SimpleNamespace(hex=next(planned_suffixes))
        except StopIteration:
            return original_registry_uuid4()

    workspace_registry_module.uuid.uuid4 = collide_once_with_deleted_workspace_key
    try:
        recreated_same_name = create_workspace(
            root,
            main_db,
            source_workspace["name"],
            mode="clone",
            source_workspace_key="main",
            user_workspace_key="user-main",
            request_key="snapshot-recreate-same-name",
        )
    finally:
        workspace_registry_module.uuid.uuid4 = original_registry_uuid4
    assert recreated_same_name["key"] != source_workspace["key"]
    assert recreated_same_name["key"].endswith("-cafebabe")
    assert snapshot["scope"]["workspaceKey"] == source_workspace["key"]

    restored = restore_workspace_snapshot(
        root,
        main_db,
        "user-main",
        source_workspace["key"],
        snapshot["snapshotKey"],
        "从恢复点新建",
        request_key="snapshot-restore-1",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    restored_replay = restore_workspace_snapshot(
        root,
        main_db,
        "user-main",
        source_workspace["key"],
        snapshot["snapshotKey"],
        "从恢复点新建",
        request_key="snapshot-restore-1",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    assert restored_replay["workspace"]["key"] == restored["workspace"]["key"]
    assert restored["workspace"]["key"] != source_workspace["key"]
    assert restored["workspace"]["userWorkspaceKey"] == "user-main"
    assert restored["workspace"]["creationMode"] == "restore"
    assert restored["workspace"]["createdFrom"] == f"snapshot:{snapshot['snapshotKey']}"
    assert restored["workspace"]["storageEngine"] == "duckdb"
    assert restored["preExistingWorkspaceOverwritten"] is False
    _, restored_db = resolve_workspace_storage_path(root, main_db, restored["workspace"]["key"])
    assert restored_db.name == "workspace.duckdb"
    assert verify_workspace_snapshot(
        root,
        main_db,
        "user-main",
        source_workspace["key"],
        snapshot["snapshotKey"],
    )["status"] == "ready"
    assert {
        path.name: checksum(path)
        for path in snapshot_database.parent.iterdir()
        if path.is_file()
    } == snapshot_files_before_restore
    stale_restore_temp = restored_db.with_name(f".{restored_db.name}.deadbeef.restore.tmp")
    stale_restore_temp.write_bytes(b"interrupted-restore")
    restore_workspace_snapshot(
        root,
        main_db,
        "user-main",
        source_workspace["key"],
        snapshot["snapshotKey"],
        "从恢复点新建",
        request_key="snapshot-restore-1",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    assert not stale_restore_temp.exists()
    with registered_workspace_connection(
        root,
        main_db,
        restored["workspace"]["key"],
        read_only=True,
    ) as (registered_restored, registered_restored_db, connection):
        assert registered_restored["storageEngine"] == "duckdb"
        assert registered_restored_db == restored_db
        assert connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0] == 41
        assert not any(name.startswith("__abcd_import_stage_") for name in database_table_names(connection))
        assert tuple(connection.execute(
            f'SELECT "状态", "暂存表名" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
            (active_job["jobKey"],),
        ).fetchone()) == ("canceled", "")
        assert connection.execute(
            f'SELECT "状态" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
            (completed_job["jobKey"],),
        ).fetchone()[0] == "succeeded"
        assert connection.execute(
            f'SELECT "状态" FROM "{IMPORT_EXECUTION_JOB_TABLE}" WHERE "任务键" = ?',
            (no_stage_job["jobKey"],),
        ).fetchone()[0] == "canceled"
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{IMPORT_UPLOAD_TABLE}" '
            'WHERE "存储路径" <> \'\' OR "认领任务键" <> \'\' OR "暂存表名" <> \'\' OR "暂存JSON" <> \'{}\''
        ).fetchone()[0] == 0
        assert connection.execute(
            f'SELECT COUNT(*) FROM "{AUDIT_EVENT_TABLE}" WHERE "请求幂等键" = ?',
            ("snapshot-completed-import-audit",),
        ).fetchone()[0] == 1
    restored_settings = load_settings_state(root, main_db, "user-main", restored["workspace"]["key"])
    assert restored_settings["overrides"]["workspace"] == {
        "domainEnhancementPackKey": "none",
        "themeKey": "L3",
    }
    first_duckdb_restore_intent = next(
        item
        for item in list_workspace_mutation_intents(root)
        if item["action"] == "workspace.snapshot.restore"
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("businessRequestKey") == "snapshot-restore-1"
        and item.get("userWorkspaceKey") == "user-main"
    )
    assert first_duckdb_restore_intent["payload"]["sourceSnapshotEngine"] == "duckdb"
    assert first_duckdb_restore_intent["payload"]["storageEngine"] == "duckdb"
    assert first_duckdb_restore_intent["payload"]["plannedTargetDatabasePath"].endswith(
        "/workspace.duckdb"
    )
    invalid_source_engine_payload = dict(first_duckdb_restore_intent["payload"])
    invalid_source_engine_payload["sourceSnapshotEngine"] = "postgres"
    expect_typed_error(
        lambda: workspace_snapshot_module._restore_target_plan_from_payload(
            "user-main",
            source_workspace["key"],
            invalid_source_engine_payload,
            intent=first_duckdb_restore_intent,
        ),
        WorkspaceMutationRepairRequired,
    )
    invalid_target_engine_payload = dict(first_duckdb_restore_intent["payload"])
    invalid_target_engine_payload["storageEngine"] = "sqlite"
    expect_typed_error(
        lambda: workspace_snapshot_module._restore_target_plan_from_payload(
            "user-main",
            source_workspace["key"],
            invalid_target_engine_payload,
            intent=first_duckdb_restore_intent,
        ),
        WorkspaceMutationRepairRequired,
    )

    duckdb_snapshot = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="DuckDB 恢复点",
        request_key="snapshot-create-duckdb",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    duckdb_snapshot_directory = (
        snapshot_root / "user-main" / restored["workspace"]["key"] / duckdb_snapshot["snapshotKey"]
    )
    duckdb_snapshot_database = duckdb_snapshot_directory / "workspace.duckdb"
    assert duckdb_snapshot_database.is_file()
    duckdb_snapshot_files_before_restore = {
        path.name: checksum(path)
        for path in duckdb_snapshot_directory.iterdir()
        if path.is_file()
    }
    duckdb_restored = restore_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        duckdb_snapshot["snapshotKey"],
        "从 DuckDB 恢复点新建",
        request_key="snapshot-restore-duckdb",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    duckdb_restored_replay = restore_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        duckdb_snapshot["snapshotKey"],
        "从 DuckDB 恢复点新建",
        request_key="snapshot-restore-duckdb",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    assert duckdb_restored_replay["workspace"]["key"] == duckdb_restored["workspace"]["key"]
    assert duckdb_restored["workspace"]["storageEngine"] == "duckdb"
    with registered_workspace_connection(
        root,
        main_db,
        duckdb_restored["workspace"]["key"],
        read_only=True,
    ) as (_, duckdb_restored_db, connection):
        assert duckdb_restored_db.name == "workspace.duckdb"
        assert connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0] == 41
    assert load_settings_state(
        root,
        main_db,
        "user-main",
        duckdb_restored["workspace"]["key"],
    )["overrides"]["workspace"] == restored_settings["overrides"]["workspace"]
    assert verify_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        duckdb_snapshot["snapshotKey"],
    )["status"] == "ready"
    assert {
        path.name: checksum(path)
        for path in duckdb_snapshot_directory.iterdir()
        if path.is_file()
    } == duckdb_snapshot_files_before_restore
    duckdb_restore_intent = next(
        item
        for item in list_workspace_mutation_intents(root)
        if item["action"] == "workspace.snapshot.restore"
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("businessRequestKey") == "snapshot-restore-duckdb"
    )
    assert duckdb_restore_intent["payload"]["sourceSnapshotEngine"] == "duckdb"
    assert duckdb_restore_intent["payload"]["storageEngine"] == "duckdb"
    with registered_workspace_connection(root, main_db, DEFAULT_WORKSPACE_KEY, read_only=True) as (_, _, connection):
        assert connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0] == 7

    restore_settings_started = threading.Event()
    release_restore_settings = threading.Event()
    competing_writer_acquired = threading.Event()
    restore_thread_errors: list[BaseException] = []
    competing_writer_errors: list[BaseException] = []
    planned_target_keys: list[str] = []
    writer_observed_restore_statuses: list[str] = []
    original_snapshot_save_overrides = workspace_snapshot_module.save_setting_overrides

    def block_restore_settings(*args, **kwargs):
        planned_target_keys.append(str(args[3]))
        restore_settings_started.set()
        if not release_restore_settings.wait(timeout=10):
            raise TimeoutError("regression: timed out waiting to release restore settings")
        return original_snapshot_save_overrides(*args, **kwargs)

    def run_locked_restore() -> None:
        try:
            restore_workspace_snapshot(
                root,
                main_db,
                "user-main",
                source_workspace["key"],
                snapshot["snapshotKey"],
                "恢复锁边界验证",
                request_key="snapshot-restore-target-lock",
                actor="regression-owner",
                role="owner",
                source="regression",
            )
        except BaseException as error:
            restore_thread_errors.append(error)

    def run_competing_target_writer(target_key: str) -> None:
        try:
            with workspace_operation_lifecycle(root, "user-main", target_key):
                matching_intent = next(
                    item
                    for item in list_workspace_mutation_intents(root)
                    if item["action"] == "workspace.snapshot.restore"
                    and isinstance(item.get("payload"), dict)
                    and item["payload"].get("businessRequestKey")
                    == "snapshot-restore-target-lock"
                )
                writer_observed_restore_statuses.append(str(matching_intent["status"]))
                with registered_workspace_connection(
                    root,
                    main_db,
                    target_key,
                ) as (_, _, connection):
                    connection.execute('UPDATE "业务数据" SET "值" = 42')
                    connection.commit()
                competing_writer_acquired.set()
        except BaseException as error:
            competing_writer_errors.append(error)

    workspace_snapshot_module.save_setting_overrides = block_restore_settings
    restore_thread = threading.Thread(target=run_locked_restore, daemon=True)
    try:
        restore_thread.start()
        assert restore_settings_started.wait(timeout=10)
        assert len(planned_target_keys) == 1
        planned_target_key = planned_target_keys[0]
        registered_target = next(
            item
            for item in list_workspaces(root, main_db, "user-main")
            if item["key"] == planned_target_key
        )
        target_intent = next(
            item
            for item in list_workspace_mutation_intents(root)
            if item["action"] == "workspace.snapshot.restore"
            and isinstance(item.get("payload"), dict)
            and item["payload"].get("businessRequestKey")
            == "snapshot-restore-target-lock"
        )
        assert target_intent["status"] == "pending_repair"
        assert target_intent["sideEffectsStarted"] is True
        assert target_intent["payload"]["plannedTargetWorkspaceKey"] == planned_target_key
        assert target_intent["payload"]["plannedTargetDatabasePath"] == registered_target["databasePath"]

        competing_writer = threading.Thread(
            target=run_competing_target_writer,
            args=(planned_target_key,),
            daemon=True,
        )
        competing_writer.start()
        assert not competing_writer_acquired.wait(timeout=0.25)
        release_restore_settings.set()
        restore_thread.join(timeout=10)
        competing_writer.join(timeout=10)
        assert not restore_thread.is_alive()
        assert not competing_writer.is_alive()
    finally:
        release_restore_settings.set()
        restore_thread.join(timeout=10)
        workspace_snapshot_module.save_setting_overrides = original_snapshot_save_overrides
    assert not restore_thread_errors
    assert not competing_writer_errors
    assert competing_writer_acquired.is_set()
    assert writer_observed_restore_statuses == ["success"]
    replayed_locked_restore = restore_workspace_snapshot(
        root,
        main_db,
        "user-main",
        source_workspace["key"],
        snapshot["snapshotKey"],
        "恢复锁边界验证",
        request_key="snapshot-restore-target-lock",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
    assert replayed_locked_restore["workspace"]["key"] == planned_target_key

    tampered = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="篡改检测",
        request_key="snapshot-create-tamper",
    )
    tampered_directory = (
        snapshot_root / "user-main" / restored["workspace"]["key"] / tampered["snapshotKey"]
    )
    with (tampered_directory / "workspace.duckdb").open("ab") as stream:
        stream.write(b"tampered")
    expect_typed_error(
        lambda: verify_workspace_snapshot(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
            tampered["snapshotKey"],
        ),
        WorkspaceSnapshotError,
    )
    expect_typed_error(
        lambda: create_workspace_snapshot(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
            label="篡改检测",
            request_key="snapshot-create-tamper",
        ),
        WorkspaceSnapshotError,
    )
    listed_tampered = list_workspace_snapshots(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
    )
    assert next(
        item for item in listed_tampered if item["snapshotKey"] == tampered["snapshotKey"]
    )["status"] == "invalid"
    readable_peer = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="可读恢复点",
        request_key="snapshot-create-readable-peer",
    )
    stale_snapshot_temp = (
        snapshot_root / "user-main" / restored["workspace"]["key"]
        / ".snapshot-temp-cleanup.deadbeef.tmp"
    )
    stale_snapshot_temp.mkdir(parents=True)
    (stale_snapshot_temp / "workspace.sqlite").write_bytes(b"interrupted-create")
    cleaned_snapshot = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="临时工件清理",
        snapshot_key="snapshot-temp-cleanup",
        request_key="snapshot-create-temp-cleanup",
    )
    assert cleaned_snapshot["status"] == "ready"
    assert not stale_snapshot_temp.exists()
    original_read_bytes = Path.read_bytes

    def fail_selected_manifest(path: Path) -> bytes:
        if path == tampered_directory / "manifest.json":
            raise OSError("injected unreadable manifest")
        return original_read_bytes(path)

    Path.read_bytes = fail_selected_manifest
    try:
        mixed_listing = list_workspace_snapshots(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
        )
    finally:
        Path.read_bytes = original_read_bytes
    mixed_statuses = {item["snapshotKey"]: item["status"] for item in mixed_listing}
    assert mixed_statuses[tampered["snapshotKey"]] == "invalid"
    assert mixed_statuses[readable_peer["snapshotKey"]] == "ready"

    cache_probe = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="校验缓存探针",
        request_key="snapshot-create-cache-probe",
    )
    cache_probe_database = (
        snapshot_root / "user-main" / restored["workspace"]["key"]
        / cache_probe["snapshotKey"] / "workspace.duckdb"
    )
    original_snapshot_sha256 = snapshot_artifacts.sha256_file
    original_snapshot_validation = snapshot_artifacts._validate_snapshot_database
    sha256_calls: dict[Path, int] = {}
    integrity_calls: dict[Path, int] = {}

    def count_snapshot_sha256(path: Path) -> str:
        resolved = path.resolve()
        sha256_calls[resolved] = sha256_calls.get(resolved, 0) + 1
        return original_snapshot_sha256(path)

    def count_snapshot_validation(project_root: Path, engine: str, path: Path) -> None:
        resolved = path.resolve()
        integrity_calls[resolved] = integrity_calls.get(resolved, 0) + 1
        original_snapshot_validation(project_root, engine, path)

    snapshot_artifacts._clear_snapshot_verification_cache()
    snapshot_artifacts.sha256_file = count_snapshot_sha256
    snapshot_artifacts._validate_snapshot_database = count_snapshot_validation
    try:
        first_cached_listing = list_workspace_snapshots(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
        )
        assert next(
            item for item in first_cached_listing
            if item["snapshotKey"] == cache_probe["snapshotKey"]
        )["status"] == "ready"
        probe_path = cache_probe_database.resolve()
        first_sha256_calls = sha256_calls.get(probe_path, 0)
        first_integrity_calls = integrity_calls.get(probe_path, 0)
        assert first_sha256_calls == 1
        assert first_integrity_calls == 1

        second_cached_listing = list_workspace_snapshots(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
        )
        assert next(
            item for item in second_cached_listing
            if item["snapshotKey"] == cache_probe["snapshotKey"]
        )["status"] == "ready"
        assert sha256_calls.get(probe_path, 0) == first_sha256_calls
        assert integrity_calls.get(probe_path, 0) == first_integrity_calls

        unchanged_size = cache_probe_database.stat().st_size
        with cache_probe_database.open("r+b") as stream:
            stream.seek(-1, os.SEEK_END)
            previous_byte = stream.read(1)
            stream.seek(-1, os.SEEK_END)
            stream.write(bytes([previous_byte[0] ^ 0x01]))
            stream.flush()
            os.fsync(stream.fileno())
        changed_metadata = cache_probe_database.stat()
        os.utime(
            cache_probe_database,
            ns=(changed_metadata.st_atime_ns, changed_metadata.st_mtime_ns + 2_000_000_000),
        )
        assert cache_probe_database.stat().st_size == unchanged_size
        changed_mtime_listing = list_workspace_snapshots(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
        )
        assert next(
            item for item in changed_mtime_listing
            if item["snapshotKey"] == cache_probe["snapshotKey"]
        )["status"] == "invalid"
        assert sha256_calls.get(probe_path, 0) == first_sha256_calls + 1

        size_probe = create_workspace_snapshot(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
            label="大小变化探针",
            request_key="snapshot-create-size-cache-probe",
        )
        size_probe_database = (
            snapshot_root / "user-main" / restored["workspace"]["key"]
            / size_probe["snapshotKey"] / "workspace.duckdb"
        )
        snapshot_artifacts._clear_snapshot_verification_cache()
        ready_size_listing = list_workspace_snapshots(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
        )
        assert next(
            item for item in ready_size_listing
            if item["snapshotKey"] == size_probe["snapshotKey"]
        )["status"] == "ready"
        size_probe_path = size_probe_database.resolve()
        size_probe_sha256_calls = sha256_calls.get(size_probe_path, 0)
        original_size_probe_bytes = size_probe_database.stat().st_size
        with size_probe_database.open("ab") as stream:
            stream.write(b"size-changed")
            stream.flush()
            os.fsync(stream.fileno())
        assert size_probe_database.stat().st_size > original_size_probe_bytes
        changed_size_listing = list_workspace_snapshots(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
        )
        assert next(
            item for item in changed_size_listing
            if item["snapshotKey"] == size_probe["snapshotKey"]
        )["status"] == "invalid"
        assert sha256_calls.get(size_probe_path, 0) == size_probe_sha256_calls
    finally:
        snapshot_artifacts.sha256_file = original_snapshot_sha256
        snapshot_artifacts._validate_snapshot_database = original_snapshot_validation
        snapshot_artifacts._clear_snapshot_verification_cache()

    count_before_failed_restore = len(list_workspaces(root, main_db, "user-main"))
    expect_typed_error(
        lambda: restore_workspace_snapshot(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
            tampered["snapshotKey"],
            "禁止篡改恢复",
            request_key="snapshot-restore-tamper",
        ),
        WorkspaceSnapshotError,
    )
    assert len(list_workspaces(root, main_db, "user-main")) == count_before_failed_restore

    long_automatic_label = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="自动恢复点 · " + "超长来源名称" * 20,
        reason="before-source-delete",
        request_key="snapshot-create-long-automatic-label",
    )
    assert len(long_automatic_label["label"]) <= 80
    assert long_automatic_label["label"].endswith("…")
    expect_typed_error(
        lambda: create_workspace_snapshot(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
            label="手工恢复点" * 20,
            reason="manual",
            request_key="snapshot-create-long-manual-label",
        ),
        WorkspaceSnapshotError,
    )

    repair_snapshot = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="补偿失败检测",
        request_key="snapshot-create-repair",
    )
    original_duckdb_restore_copy = storage_engine_module.DuckDBSnapshotAdapter.restore_copy
    original_cleanup_failed_restore = workspace_snapshot_module._cleanup_failed_restore

    def fail_restore_copy(_adapter, source: Path, target: Path) -> None:
        raise sqlite3.DatabaseError("regression: restore copy failed")

    def fail_restore_cleanup(*args, **kwargs) -> None:
        raise PermissionError("regression: restore cleanup failed")

    storage_engine_module.DuckDBSnapshotAdapter.restore_copy = fail_restore_copy
    workspace_snapshot_module._cleanup_failed_restore = fail_restore_cleanup
    try:
        repair_error = expect_typed_error(
            lambda: restore_workspace_snapshot(
                root,
                main_db,
                "user-main",
                restored["workspace"]["key"],
                repair_snapshot["snapshotKey"],
                "补偿失败残留副本",
                request_key="snapshot-restore-repair",
            ),
            WorkspaceMutationRepairRequired,
        )
    finally:
        storage_engine_module.DuckDBSnapshotAdapter.restore_copy = original_duckdb_restore_copy
        workspace_snapshot_module._cleanup_failed_restore = original_cleanup_failed_restore
    assert repair_error.intent["status"] == "pending_repair"
    residual_workspace = getattr(repair_error, "created_workspace", {})
    assert residual_workspace
    set_workspace_status(
        root,
        main_db,
        residual_workspace["key"],
        "archived",
        expected_user_workspace_key="user-main",
    )
    delete_workspace(
        root,
        main_db,
        residual_workspace["key"],
        expected_user_workspace_key="user-main",
    )

    escaped = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        restored["workspace"]["key"],
        label="路径检测",
        request_key="snapshot-create-path",
    )
    escaped_directory = snapshot_root / "user-main" / restored["workspace"]["key"] / escaped["snapshotKey"]
    escaped_manifest_path = escaped_directory / "manifest.json"
    escaped_manifest = json.loads(escaped_manifest_path.read_text(encoding="utf-8"))
    escaped_manifest["database"]["relativePath"] = "../../workspace.sqlite"
    escaped_content = (json.dumps(escaped_manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    escaped_manifest_path.write_bytes(escaped_content)
    (escaped_directory / "manifest.sha256").write_text(
        hashlib.sha256(escaped_content).hexdigest() + "\n",
        encoding="ascii",
    )
    escaped_error = expect_typed_error(
        lambda: verify_workspace_snapshot(
            root,
            main_db,
            "user-main",
            restored["workspace"]["key"],
            escaped["snapshotKey"],
        ),
        WorkspaceSnapshotError,
    )
    assert "路径不受信任" in str(escaped_error)
    snapshot_intents = list_workspace_mutation_intents(root)
    mutation_actions = {item["action"] for item in snapshot_intents}
    assert "workspace.snapshot.create" in mutation_actions
    assert "workspace.snapshot.restore" in mutation_actions
    shared_create_intents = [
        item for item in snapshot_intents
        if item["action"] == "workspace.snapshot.create"
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("businessRequestKey") == "snapshot-create-1"
    ]
    assert len(shared_create_intents) == 2
    assert len({item["requestKey"] for item in shared_create_intents}) == 2
    shared_restore_intents = [
        item for item in snapshot_intents
        if item["action"] == "workspace.snapshot.restore"
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("businessRequestKey") == "snapshot-restore-1"
    ]
    assert len(shared_restore_intents) == 2
    assert len({item["requestKey"] for item in shared_restore_intents}) == 2

print("workspace snapshot lifecycle regression passed")


with tempfile.TemporaryDirectory(prefix="abcd-workspaces-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    main_business_db = create_default_business_database(
        root,
        (
            'CREATE TABLE "应用导航" ('
            '"id" BIGINT, "模块键" TEXT, "模块名称" TEXT, "模块类型" TEXT, '
            '"数据表键" TEXT, "排序" INTEGER)',
            'CREATE TABLE "仪表盘配置" ("配置键" TEXT)',
            'CREATE TABLE "表格视图" ("视图键" TEXT)',
            'CREATE TABLE "仪表盘模块" ("模块键" TEXT)',
            'CREATE TABLE "业务数据" ("值" INTEGER)',
            "INSERT INTO \"应用导航\" VALUES (1, 'business', '业务数据', 'table', '业务数据', 10)",
            "INSERT INTO \"仪表盘配置\" VALUES ('default')",
            'INSERT INTO "业务数据" VALUES (7)',
        ),
    )

    registry = load_workspace_registry(root, main_db)
    assert registry["schemaVersion"] == workspace_registry_module.REGISTRY_SCHEMA_VERSION
    assert registry["defaultUserWorkspaceKey"] == "user-main"
    assert registry["userWorkspaces"][0]["defaultWorkspaceKey"] == "main"
    assert registry["workspaces"][0]["key"] == "main"
    assert registry["workspaces"][0]["type"] == "workspace"
    assert registry["workspaces"][0]["userWorkspaceKey"] == "user-main"
    assert registry["userWorkspaces"][0]["name"] == "本地用户工作区"
    assert registry["workspaces"][0]["name"] == "工作区 1"
    members = list_user_workspace_members(root, "user-main")
    assert len(members) == 1
    assert members[0]["memberKey"] == "local-owner"
    assert members[0]["role"] == "owner"
    original_checksum = checksum(main_business_db)

    clone = create_workspace(root, main_db, "回归复制沙盒", mode="clone", user_workspace_key="user-main")
    _, clone_db = resolve_workspace_storage_path(root, main_db, clone["key"])
    with closing(open_business_database(root, clone_db, clone["key"])) as connection:
        assert connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0] == 7
        connection.execute('UPDATE "业务数据" SET "值" = 99')
        connection.commit()
    assert checksum(main_business_db) == original_checksum
    with registered_workspace_connection(root, main_db, DEFAULT_WORKSPACE_KEY, read_only=True) as (_, _, connection):
        assert connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0] == 7

    blank = create_workspace(root, main_db, "回归空白沙盒", mode="blank", user_workspace_key="user-main")
    _, blank_db = resolve_workspace_storage_path(root, main_db, blank["key"])
    with closing(open_business_database(root, blank_db, blank["key"], read_only=True)) as connection:
        table_names = set(database_table_names(connection))
        assert "业务数据" not in table_names, table_names
        assert "达人映射" not in table_names, table_names
        assert {"应用导航", "仪表盘配置", "表格视图", "仪表盘模块"}.issubset(table_names), table_names

    archived_main = set_workspace_status(root, main_db, "main", "archived")
    assert archived_main["status"] == "archived"
    migrated_registry = load_workspace_registry(root, main_db)
    assert migrated_registry["userWorkspaces"][0]["defaultWorkspaceKey"] != "main"
    set_workspace_status(root, main_db, "main", "active")

    restore_guard = create_workspace(root, main_db, "恢复发布健康门禁", mode="blank", user_workspace_key="user-main")
    _, restore_guard_db = resolve_workspace_storage_path(root, main_db, restore_guard["key"])
    set_workspace_status(root, main_db, restore_guard["key"], "archived")
    restore_guard_backup = restore_guard_db.with_name(f"{restore_guard_db.name}.restore-guard")
    restore_guard_db.replace(restore_guard_backup)
    expect_error(
        lambda: set_workspace_status(root, main_db, restore_guard["key"], "active"),
        "数据库",
    )
    assert find_workspace(root, main_db, restore_guard["key"])["status"] == "archived"
    restore_guard_backup.replace(restore_guard_db)
    restored_guard = set_workspace_status(root, main_db, restore_guard["key"], "active")
    assert restored_guard["status"] == "active"

    archived = set_workspace_status(root, main_db, clone["key"], "archived")
    assert archived["status"] == "archived"
    expect_error(lambda: resolve_workspace_storage_path(root, main_db, clone["key"]), "已归档")
    expect_error(lambda: delete_workspace(root, main_db, blank["key"]), "只有回收站")
    locking_connection = CONTROLLED_DUCKDB.connect(str(clone_db))
    locking_connection.execute("SELECT 1").fetchone()
    lock_released = threading.Event()
    path_type = type(clone_db)
    original_replace = path_type.replace
    blocked_replace_attempts = [0]
    release_timer_started = threading.Event()

    def replace_after_lock_release(source: Path, target: Path) -> Path:
        if source.resolve() == clone_db.resolve() and not lock_released.is_set():
            blocked_replace_attempts[0] += 1
            if not release_timer_started.is_set():
                release_timer_started.set()
                release_timer.start()
            raise PermissionError("regression: workspace database is still in use")
        return original_replace(source, target)

    def release_workspace_lock() -> None:
        locking_connection.close()
        lock_released.set()

    release_timer = threading.Timer(0.15, release_workspace_lock)
    path_type.replace = replace_after_lock_release
    try:
        deleted = delete_workspace(root, main_db, clone["key"])
    finally:
        path_type.replace = original_replace
        if release_timer_started.is_set():
            release_timer.join(timeout=2)
        else:
            release_timer.cancel()
        locking_connection.close()
    assert lock_released.is_set()
    assert blocked_replace_attempts[0] >= 2
    assert deleted["key"] == clone["key"]
    assert not clone_db.exists()
    expect_error(lambda: resolve_workspace_storage_path(root, main_db, clone["key"]), "不存在")

    retry_workspace = create_workspace(root, main_db, "锁占用重试沙盒", mode="blank", user_workspace_key="user-main")
    _, retry_db = resolve_workspace_storage_path(root, main_db, retry_workspace["key"])
    set_workspace_status(root, main_db, retry_workspace["key"], "archived")
    original_artifact_replace = workspace_registry_module._replace_workspace_artifact
    injected_lock_failures = [0]

    def fail_first_artifact_replace(source: Path, tombstone: Path, timeout_seconds: float = 2.0) -> None:
        if injected_lock_failures[0] == 0:
            injected_lock_failures[0] += 1
            raise PermissionError("regression: transient workspace lock")
        original_artifact_replace(source, tombstone, timeout_seconds)

    workspace_registry_module._replace_workspace_artifact = fail_first_artifact_replace
    try:
        retry_error = expect_typed_error(
            lambda: delete_workspace(
                root,
                main_db,
                retry_workspace["key"],
                request_key="workspace-delete-lock-retry",
            ),
            WorkspaceMutationRepairRequired,
        )
    finally:
        workspace_registry_module._replace_workspace_artifact = original_artifact_replace
    assert retry_error.intent["status"] == "pending_repair"
    assert retry_db.exists()
    retried_delete = delete_workspace(
        root,
        main_db,
        retry_workspace["key"],
        request_key="workspace-delete-lock-retry",
    )
    assert retried_delete["key"] == retry_workspace["key"]
    assert not retry_db.exists()

    tombstone_workspace = create_workspace(root, main_db, "墓碑恢复沙盒", mode="blank", user_workspace_key="user-main")
    _, tombstone_db = resolve_workspace_storage_path(root, main_db, tombstone_workspace["key"])
    set_workspace_status(root, main_db, tombstone_workspace["key"], "archived")
    original_unlink = path_type.unlink
    injected_unlink_failures = [0]

    def fail_first_tombstone_unlink(path: Path, missing_ok: bool = False) -> None:
        if ".deleting-" in path.name and injected_unlink_failures[0] == 0:
            injected_unlink_failures[0] += 1
            raise PermissionError("regression: tombstone cleanup blocked")
        original_unlink(path, missing_ok=missing_ok)

    path_type.unlink = fail_first_tombstone_unlink
    try:
        tombstone_error = expect_typed_error(
            lambda: delete_workspace(
                root,
                main_db,
                tombstone_workspace["key"],
                request_key="workspace-delete-tombstone-recovery",
            ),
            WorkspaceMutationRepairRequired,
        )
    finally:
        path_type.unlink = original_unlink
    assert tombstone_error.intent["status"] == "pending_repair"
    assert not tombstone_db.exists()
    for source in (tombstone_db,):
        assert list(source.parent.glob(f"{source.name}.deleting-*"))
    recovered_tombstone_delete = delete_workspace(
        root,
        main_db,
        tombstone_workspace["key"],
        request_key="workspace-delete-tombstone-recovery",
    )
    assert recovered_tombstone_delete["key"] == tombstone_workspace["key"]
    for source in (tombstone_db,):
        assert not list(source.parent.glob(f"{source.name}.deleting-*"))

    crash_workspace = create_workspace(
        root,
        main_db,
        "注册表写入崩溃恢复沙盒",
        mode="blank",
        user_workspace_key="user-main",
    )
    _, crash_db = resolve_workspace_storage_path(root, main_db, crash_workspace["key"])
    set_workspace_status(root, main_db, crash_workspace["key"], "archived")
    original_write_registry = workspace_registry_module._write_registry
    injected_registry_crash = [False]

    def crash_before_registry_write(project_root: Path, registry: dict[str, object]) -> None:
        if not injected_registry_crash[0]:
            injected_registry_crash[0] = True
            raise SystemExit("regression: crash after tombstone move")
        original_write_registry(project_root, registry)

    workspace_registry_module._write_registry = crash_before_registry_write
    try:
        try:
            delete_workspace(
                root,
                main_db,
                crash_workspace["key"],
                request_key="workspace-delete-registry-crash-recovery",
            )
        except SystemExit as error:
            assert "crash after tombstone move" in str(error)
        else:
            raise AssertionError("workspace delete should simulate a process crash")
    finally:
        workspace_registry_module._write_registry = original_write_registry
    assert any(
        item.get("key") == crash_workspace["key"]
        for item in load_workspace_registry(root, main_db)["workspaces"]
    )
    for source in (crash_db,):
        assert not source.exists()
        assert len(list(source.parent.glob(f"{source.name}.deleting-*"))) == 1
    recovered_crash_delete = delete_workspace(
        root,
        main_db,
        crash_workspace["key"],
        request_key="workspace-delete-registry-crash-recovery",
    )
    assert recovered_crash_delete["key"] == crash_workspace["key"]
    for source in (crash_db,):
        assert not source.exists()
        assert not list(source.parent.glob(f"{source.name}.deleting-*"))

    protected_user, protected_primary = create_user_workspace(
        root,
        main_db,
        "销售二部",
        password="secret-123",
        source_workspace_key="main",
    )
    assert protected_user["passwordRequired"] is True
    assert protected_primary["name"] == "工作区 1"
    assert "passwordHash" not in protected_user
    assert verify_user_workspace_password(root, main_db, protected_user["key"], "secret-123") is True
    assert verify_user_workspace_password(root, main_db, protected_user["key"], "wrong-password") is False
    credential_db = root / "workspaces" / "workspace_registry.sqlite"
    with closing(sqlite3.connect(credential_db)) as connection:
        credential = connection.execute(
            "SELECT password_hash, password_salt, password_iterations FROM user_workspace_credentials WHERE user_workspace_key = ?",
            (protected_user["key"],),
        ).fetchone()
    assert credential and credential[0] and credential[1] and credential[2] >= 310_000
    registry_payload = json.loads((root / "workspaces" / "registry.json").read_text(encoding="utf-8"))
    assert all(
        not ({"passwordHash", "passwordSalt", "passwordIterations"} & set(item))
        for item in registry_payload["userWorkspaces"]
    )
    public_users = list_user_workspaces(root, main_db)
    assert all("passwordHash" not in item and "passwordSalt" not in item for item in public_users)
    protected_children = list_workspaces(root, main_db, protected_user["key"])
    assert [item["key"] for item in protected_children] == [protected_primary["key"]]
    expect_error(
        lambda: set_workspace_status(root, main_db, protected_primary["key"], "archived"),
        "至少保留一个",
    )
    protected_sandbox = create_workspace(
        root,
        main_db,
        "退款分析沙盒",
        mode="clone",
        source_workspace_key=protected_primary["key"],
        user_workspace_key=protected_user["key"],
    )
    assert protected_sandbox["userWorkspaceKey"] == protected_user["key"]
    expect_error(
        lambda: create_workspace(
            root,
            main_db,
            "非法跨用户复制",
            mode="clone",
            source_workspace_key="main",
            user_workspace_key=protected_user["key"],
        ),
        "同一用户工作区",
    )
    expect_error(
        lambda: resolve_workspace_storage_path(
            root,
            main_db,
            protected_primary["key"],
            expected_user_workspace_key="user-main",
        ),
        "不属于当前用户工作区",
    )
    reset_user = set_user_workspace_password(root, main_db, protected_user["key"], "new-secret-456")
    assert reset_user["passwordRequired"] is True
    assert verify_user_workspace_password(root, main_db, protected_user["key"], "secret-123") is False
    assert verify_user_workspace_password(root, main_db, protected_user["key"], "new-secret-456") is True

    original_cli_root = bi_cli_module.ROOT
    original_cli_db_path = bi_cli_module.DB_PATH
    original_stdin = sys.stdin
    original_argv = sys.argv
    original_web_service_probe = bi_cli_module.probe_abcd_web_service
    bi_cli_module.ROOT = root
    bi_cli_module.DB_PATH = main_db
    bi_cli_module.probe_abcd_web_service = lambda **_kwargs: (
        bi_cli_module.ABCD_WEB_SERVICE_CONNECTION_REFUSED,
        "regression isolated workspace lifecycle",
    )
    try:
        protected_database = resolve_workspace_storage_path(root, main_db, protected_primary["key"])[1]
        registered_workspace = bi_cli_module._registered_workspace_for_database_path(protected_database)
        assert registered_workspace and registered_workspace["key"] == protected_primary["key"]
        extended_protected_database = Path(f"\\\\?\\{protected_database.resolve()}")
        extended_workspace = bi_cli_module._registered_workspace_for_database_path(extended_protected_database)
        assert extended_workspace and extended_workspace["key"] == protected_primary["key"]
        hardlink_database = protected_database.with_name("registered-workspace-hardlink.duckdb")
        os.link(protected_database, hardlink_database)
        hardlink_workspace = bi_cli_module._registered_workspace_for_database_path(hardlink_database)
        assert hardlink_workspace and hardlink_workspace["key"] == protected_primary["key"]

        auth_args = SimpleNamespace(auth_password_stdin=True)
        sys.stdin = io.StringIO("new-secret-456\n")
        bi_cli_module._authenticate_cli_user_workspace(auth_args, protected_user["key"])

        sys.stdin = io.StringIO("wrong-password\n")
        error = expect_typed_error(
            lambda: bi_cli_module._authenticate_cli_user_workspace(auth_args, protected_user["key"]),
            bi_cli_module.CliError,
        )
        assert "密码错误" in str(error)

        sys.stdin = io.StringIO("")
        error = expect_typed_error(
            lambda: bi_cli_module._authenticate_cli_user_workspace(
                SimpleNamespace(auth_password_stdin=False),
                protected_user["key"],
            ),
            bi_cli_module.CliError,
        )
        assert "--auth-password-stdin" in str(error)

        sys.stdin = io.StringIO("")
        error = expect_typed_error(
            lambda: bi_cli_module._read_new_user_workspace_password(
                SimpleNamespace(password_stdin=False, no_password=False)
            ),
            bi_cli_module.CliError,
        )
        assert "必须显式选择密码策略" in str(error)
        assert bi_cli_module._read_new_user_workspace_password(
            SimpleNamespace(password_stdin=False, no_password=True)
        ) is None
        sys.stdin = io.StringIO("child-secret-789\n")
        assert bi_cli_module._read_new_user_workspace_password(
            SimpleNamespace(password_stdin=True, no_password=False)
        ) == "child-secret-789"

        parsed_auth = bi_cli_module.build_parser().parse_args([
            "--auth-password-stdin",
            "list-workspaces",
            "--user-workspace",
            protected_user["key"],
        ])
        assert parsed_auth.auth_password_stdin is True
        parsed_create = bi_cli_module.build_parser().parse_args([
            "create-user-workspace",
            "--name",
            "显式无密码测试",
            "--no-password",
        ])
        assert parsed_create.no_password is True

        sys.argv = [
            "bi_cli.py",
            "--db",
            str(extended_protected_database),
            "--auth-password-stdin",
            "--json",
            "list-tables",
        ]
        sys.stdin = io.StringIO("new-secret-456\n")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            bi_cli_module.main()
        assert isinstance(json.loads(stdout.getvalue()), list)
        assert "new-secret-456" not in stdout.getvalue()
        assert stderr.getvalue() == ""

        sys.stdin = io.StringIO("wrong-password\n")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            error = expect_typed_error(bi_cli_module.main, SystemExit)
        assert error.code == 2
        assert "密码错误" in stderr.getvalue()
        assert "wrong-password" not in stderr.getvalue()
        assert stdout.getvalue() == ""

        users_before_rejected_create = len(list_user_workspaces(root, main_db))
        sys.argv = [
            "bi_cli.py",
            "--json",
            "create-user-workspace",
            "--name",
            "禁止静默创建",
        ]
        sys.stdin = io.StringIO("")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            error = expect_typed_error(bi_cli_module.main, SystemExit)
        assert error.code == 2
        assert "必须显式选择密码策略" in stderr.getvalue()
        assert len(list_user_workspaces(root, main_db)) == users_before_rejected_create

        protected_sandbox_database = resolve_workspace_storage_path(
            root,
            main_db,
            protected_sandbox["key"],
            expected_user_workspace_key=protected_user["key"],
        )[1]
        with closing(open_business_database(
            root,
            protected_sandbox_database,
            protected_sandbox["key"],
            user_workspace_key=protected_user["key"],
        )) as connection:
            connection.execute('CREATE TABLE "CLI删除恢复探针" ("值" TEXT)')
            connection.execute('INSERT INTO "CLI删除恢复探针" VALUES (?)', ("target-workspace-only",))
            connection.commit()
        set_workspace_status(
            root,
            main_db,
            protected_sandbox["key"],
            "archived",
            expected_user_workspace_key=protected_user["key"],
            request_key="cli-delete-target-archive",
        )
        mutations_before_rejected_cli_delete = list_workspace_mutation_intents(root)
        snapshots_before_rejected_cli_delete = list_workspace_snapshots(
            root,
            main_db,
            protected_user["key"],
            protected_sandbox["key"],
        )
        for confirmation_args in (
            [],
            ["--confirm-name", f"{protected_sandbox['name']}-wrong"],
            ["--confirm-name", f"{protected_sandbox['name']} "],
        ):
            sys.argv = [
                "bi_cli.py",
                "--auth-password-stdin",
                "--json",
                "delete-workspace",
                protected_sandbox["key"],
                "--yes",
                *confirmation_args,
                "--request-key",
                "cli-delete-target-workspace-rejected",
            ]
            sys.stdin = io.StringIO("new-secret-456\n")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                error = expect_typed_error(bi_cli_module.main, SystemExit)
            assert error.code == 2
            assert "确认名称" in stderr.getvalue()
            assert stdout.getvalue() == ""
            assert protected_sandbox_database.exists()
            assert list_workspace_mutation_intents(root) == mutations_before_rejected_cli_delete
            assert list_workspace_snapshots(
                root,
                main_db,
                protected_user["key"],
                protected_sandbox["key"],
            ) == snapshots_before_rejected_cli_delete
        sys.argv = [
            "bi_cli.py",
            "--auth-password-stdin",
            "--json",
            "delete-workspace",
            protected_sandbox["key"],
            "--yes",
            "--confirm-name",
            protected_sandbox["name"],
            "--request-key",
            "cli-delete-target-workspace",
        ]
        sys.stdin = io.StringIO("new-secret-456\n")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            bi_cli_module.main()
        delete_payload = json.loads(stdout.getvalue())
        delete_snapshot = delete_payload["recoverySnapshot"]
        assert delete_snapshot["sourceWorkspaceKey"] == protected_sandbox["key"]
        snapshot_database = (
            root
            / "workspaces"
            / ".snapshots"
            / protected_user["key"]
            / protected_sandbox["key"]
            / delete_snapshot["snapshotKey"]
            / "workspace.duckdb"
        )
        with closing(CONTROLLED_DUCKDB.connect(str(snapshot_database), read_only=True)) as connection:
            assert connection.execute('SELECT "值" FROM "CLI删除恢复探针"').fetchone()[0] == "target-workspace-only"
        assert not protected_sandbox_database.exists()
        assert stderr.getvalue() == ""
        sys.argv = [
            "bi_cli.py",
            "--auth-password-stdin",
            "--json",
            "delete-workspace",
            protected_sandbox["key"],
            "--yes",
            "--confirm-name",
            protected_sandbox["name"],
            "--request-key",
            "cli-delete-target-workspace",
        ]
        sys.stdin = io.StringIO("new-secret-456\n")
        replay_stdout = io.StringIO()
        replay_stderr = io.StringIO()
        with redirect_stdout(replay_stdout), redirect_stderr(replay_stderr):
            bi_cli_module.main()
        replay_payload = json.loads(replay_stdout.getvalue())
        assert replay_payload["workspace"]["key"] == delete_payload["workspace"]["key"]
        assert replay_payload["recoverySnapshot"]["snapshotKey"] == delete_snapshot["snapshotKey"]
        assert replay_payload["audit"]["replayed"] is True
        assert replay_stderr.getvalue() == ""

        cli_source_database = root / "cli-source-delete-replay.duckdb"
        with closing(CONTROLLED_DUCKDB.connect(str(cli_source_database))) as connection:
            connection.execute(
                '''
                CREATE TABLE "应用导航" (
                    "id" BIGINT,
                    "模块键" TEXT NOT NULL UNIQUE,
                    "模块名称" TEXT NOT NULL,
                    "模块类型" TEXT NOT NULL,
                    "数据表键" TEXT NOT NULL DEFAULT '',
                    "排序" INTEGER NOT NULL DEFAULT 0,
                    "创建时间" TEXT NOT NULL DEFAULT '',
                    "更新时间" TEXT NOT NULL DEFAULT ''
                )
                '''
            )
            connection.execute('CREATE TABLE "cli_source_delete_target" ("值" TEXT)')
            connection.execute('INSERT INTO "cli_source_delete_target" VALUES (?)', ("delete-me",))
            connection.execute(
                '''
                INSERT INTO "应用导航" (
                    "模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间"
                ) VALUES (?, ?, 'table', ?, 999, '', '')
                ''',
                ("cli-source-delete-module", "CLI删除重放表", "cli_source_delete_target"),
            )
            connection.commit()
        cli_source_delete_argv = [
            "bi_cli.py",
            "--db",
            str(cli_source_database),
            "--json",
            "delete-source",
            "cli-source-delete-module",
            "--yes",
            "--request-key",
            "cli-source-delete-success-replay",
        ]
        cli_delete_results = []
        for _ in range(2):
            sys.argv = cli_source_delete_argv
            sys.stdin = io.StringIO("")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                bi_cli_module.main()
            cli_delete_results.append(json.loads(stdout.getvalue()))
            assert stderr.getvalue() == ""
        assert cli_delete_results[0]["audit"]["replayed"] is False
        assert cli_delete_results[1]["audit"]["replayed"] is True
        assert all(item["committed"] is True for item in cli_delete_results)
        assert all(isinstance(item["warnings"], list) for item in cli_delete_results)
        original_payload_refresh = bi_cli_module.refresh_payload_files
        bi_cli_module.refresh_payload_files = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            OSError("regression: derived payload unavailable")
        )
        try:
            payload_refreshed, terminal_warnings = bi_cli_module.refresh_payload_files_after_commit(
                cli_source_database,
                action_label="回归危险操作",
            )
        finally:
            bi_cli_module.refresh_payload_files = original_payload_refresh
        assert payload_refreshed is False
        assert terminal_warnings and "已提交" in terminal_warnings[0]
        assert cli_delete_results[0]["audit"]["eventKey"] == cli_delete_results[1]["audit"]["eventKey"]
        assert (
            cli_delete_results[0]["recoverySnapshot"]["snapshotKey"]
            == cli_delete_results[1]["recoverySnapshot"]["snapshotKey"]
        )
        with closing(CONTROLLED_DUCKDB.connect(str(cli_source_database), read_only=True)) as connection:
            assert connection.execute(
                "SELECT 1 FROM duckdb_tables() WHERE internal = false AND temporary = false AND table_name = ?",
                ("cli_source_delete_target",),
            ).fetchone() is None
    finally:
        sys.argv = original_argv
        sys.stdin = original_stdin
        bi_cli_module.ROOT = original_cli_root
        bi_cli_module.DB_PATH = original_cli_db_path
        bi_cli_module.probe_abcd_web_service = original_web_service_probe
        gc.collect()

    registry_file = root / "workspaces" / "registry.json"
    payload = json.loads(registry_file.read_text(encoding="utf-8"))
    payload["workspaces"].append({
        "key": "escape",
        "name": "越界",
        "type": "workspace",
        "status": "active",
        "databasePath": "../outside.duckdb",
        "storageEngine": "duckdb",
        "userWorkspaceKey": "user-main",
    })
    registry_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    expect_error(lambda: resolve_workspace_storage_path(root, main_db, "escape"), "路径越界")

    link_target = root / "workspaces" / "link-target"
    link_target.mkdir()
    (link_target / "workspace.duckdb").touch()
    link_alias = root / "workspaces" / "link-alias"
    if os.name == "nt":
        junction_result = subprocess.run(
            ["cmd", "/d", "/c", "mklink", "/J", str(link_alias), str(link_target)],
            check=False,
            capture_output=True,
            text=True,
        )
        if junction_result.returncode != 0:
            raise AssertionError(
                "Unable to create workspace database junction fixture: "
                f"stdout={junction_result.stdout!r}, stderr={junction_result.stderr!r}"
            )
    else:
        link_alias.symlink_to(link_target, target_is_directory=True)
    try:
        payload["workspaces"].append({
            "key": "linked-db",
            "name": "链接数据库",
            "type": "workspace",
            "status": "active",
            "databasePath": "workspaces/link-alias/workspace.duckdb",
            "storageEngine": "duckdb",
            "userWorkspaceKey": "user-main",
        })
        registry_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        expect_error(
            lambda: resolve_workspace_storage_path(root, main_db, "linked-db"),
            "链接或目录联接",
        )
    finally:
        if os.name == "nt":
            link_alias.rmdir()
        else:
            link_alias.unlink()
    assert link_target.is_dir(), "removing the database path link must preserve its target"
    payload["workspaces"] = [item for item in payload["workspaces"] if item.get("key") != "linked-db"]
    registry_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    summaries = list_workspaces(root, main_db, "user-main")
    main_summary = next(item for item in summaries if item["key"] == "main")["summary"]
    assert main_summary["tables"] == 1
    assert main_summary["dashboards"] == 1

def assert_registered_source_delete_snapshot_replay() -> None:
    from unittest.mock import patch

    fixture_root = Path(__file__).resolve().parents[1] / "tmp"
    fixture_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-cli-registered-source-delete-", dir=fixture_root) as temporary:
        root = Path(temporary)
        control = root / "control.sqlite"
        database = create_regression_database(root / workspace_registry_module.DEFAULT_WORKSPACE_DATABASE_PATH)
        load_workspace_registry(root, control)
        sibling = create_workspace(root, control, "其他沙盒", mode="blank", user_workspace_key="user-main")

        with closing(open_business_database(root, database, "main")) as connection:
            connection.execute('CREATE TABLE "scoped_source_delete_fixture" ("值" TEXT)')
            connection.execute('''
                INSERT INTO "应用导航"
                    ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间")
                VALUES ('scoped-source-delete', '注册沙盒来源', 'table', 'scoped_source_delete_fixture', 100, '', '')
            ''')
            connection.commit()

        def run_registered_source_delete():
            argv = [
                "bi_cli.py", "--workspace", "main", "--json", "delete-source", "scoped-source-delete",
                "--yes", "--request-key", "cli-registered-source-delete-replay",
            ]
            with (
                patch.object(bi_cli_module, "ROOT", root),
                patch.object(bi_cli_module, "DB_PATH", control),
                patch.object(sys, "argv", argv),
                redirect_stdout(io.StringIO()) as report,
            ):
                bi_cli_module.main()
            return json.loads(report.getvalue())

        registered_delete = run_registered_source_delete()
        bound = registered_delete["recoverySnapshot"]
        create_workspace_snapshot(
            root, control, "user-main", sibling["key"], request_key="unrelated-source-delete-snapshot",
        )
        with patch.object(snapshot_artifacts, "load_verified_snapshot", wraps=snapshot_artifacts.load_verified_snapshot) as verify:
            registered_replay = run_registered_source_delete()
        assert registered_replay["committed"] and registered_replay["audit"]["replayed"]
        assert registered_replay["audit"]["eventKey"] == registered_delete["audit"]["eventKey"]
        assert registered_replay["recoverySnapshot"] == bound
        assert [call.args[1:] for call in verify.call_args_list] == [("user-main", "main", bound["snapshotKey"])]

        directory = snapshot_lifecycle_module.snapshot_directory(root, "user-main", "main", bound["snapshotKey"])
        digest_path = directory / snapshot_artifacts.SNAPSHOT_MANIFEST_DIGEST_NAME
        digest_bytes = digest_path.read_bytes()
        digest_path.write_bytes(b"synthetic-invalid-digest")
        try:
            with redirect_stderr(io.StringIO()) as errors:
                assert expect_typed_error(run_registered_source_delete, SystemExit).code == 2
            assert "数据源删除回放缺少与已提交审计一致的可信恢复点" in errors.getvalue()
        finally:
            digest_path.write_bytes(digest_bytes)
        assert run_registered_source_delete() == registered_replay


assert_registered_source_delete_snapshot_replay()

print("workspace registry regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-registry-audited-credentials-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    list_user_workspace_members(root, "user-main")
    credential_db = credential_database_path(root)
    with closing(sqlite3.connect(credential_db)) as connection:
        _ensure_control_plane_audit_table(connection)
        connection.execute(
            '''
            CREATE TRIGGER fail_workspace_audit
            BEFORE INSERT ON "操作审计"
            BEGIN
                SELECT RAISE(ABORT, 'injected workspace audit failure');
            END
            '''
        )
        connection.commit()

        def mutate_credentials(_connection: sqlite3.Connection) -> dict[str, object]:
            member = workspace_registry_module.set_user_workspace_member(
                root,
                "user-main",
                "audited-editor",
                "审计编辑",
                "editor",
                password="member-secret-1",
                connection=connection,
            )
            workspace_registry_module.set_user_workspace_password(
                root,
                main_db,
                "user-main",
                "owner-secret-1",
                connection=connection,
            )
            return member

        spec = AuditEventSpec(
            user_workspace_key="user-main",
            workspace_key="registry",
            actor="regression-owner",
            role="owner",
            source="frontend",
            object_type="workspace-credentials",
            object_key="user-main",
            action="update",
            request_key="workspace-credentials-audit-failure",
            details={"memberKey": "audited-editor", "passwordChanged": True},
        )
        try:
            run_control_plane_audited_mutation(connection, spec, mutate_credentials)
            raise AssertionError("audit failure should roll back member and password changes")
        except sqlite3.DatabaseError as error:
            assert "injected workspace audit failure" in str(error)
        connection.rollback()
        assert connection.execute(
            "SELECT COUNT(*) FROM user_workspace_members WHERE member_key = 'audited-editor'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM user_workspace_credentials WHERE user_workspace_key = 'user-main'"
        ).fetchone()[0] == 0

        connection.execute("DROP TRIGGER fail_workspace_audit")
        connection.commit()
        success_spec = AuditEventSpec(
            **{**spec.__dict__, "event_key": "audit-workspace-credentials-success", "request_key": "workspace-credentials-success"}
        )
        outcome = run_control_plane_audited_mutation(connection, success_spec, mutate_credentials)
        connection.commit()
        assert outcome.value and outcome.value["memberKey"] == "audited-editor"

    stored_members = list_user_workspace_members(root, "user-main")
    assert next(item for item in stored_members if item["memberKey"] == "audited-editor")["passwordConfigured"] is True
    assert verify_user_workspace_password(root, main_db, "user-main", "owner-secret-1") is True

print("workspace member and password audited transaction regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-coding-agent-password-authority-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    load_workspace_registry(root, main_db)

    cli_command_choices = bi_cli_module.build_parser()._subparsers._group_actions[0].choices
    assert "reset-user-workspace-password" not in cli_command_choices

    credential_db = credential_database_path(root)
    with closing(sqlite3.connect(credential_db)) as connection:
        run_control_plane_audited_mutation(
            connection,
            AuditEventSpec(
                user_workspace_key="user-main",
                workspace_key="registry",
                actor="ide-work",
                role="owner",
                source="ide-work",
                object_type="user-workspace",
                object_key="user-main",
                action="update-password",
                request_key="historical-ide-work-password-event",
                details={"authority": "ide-work", "passwordChanged": True},
            ),
            lambda _connection: None,
        )
        connection.commit()

    blocked_error = expect_typed_error(
        lambda: coding_agent_password_admin.manage_user_workspace_password(
            root,
            main_db,
            "user-main",
            "coding-agent-secret-1",
            service_probe=lambda: (
                bi_cli_module.ABCD_WEB_SERVICE_CURRENT_REPOSITORY,
                "regression active service",
            ),
        ),
        coding_agent_password_admin.CodingAgentWorkspacePasswordError,
    )
    assert "8765 服务已停止" in str(blocked_error)
    assert workspace_registry_module.user_workspace_password_required(root, "user-main") is False

    changed = coding_agent_password_admin.manage_user_workspace_password(
        root,
        main_db,
        "user-main",
        "coding-agent-secret-1",
        request_key="coding-agent-password-update-regression",
        service_probe=lambda: (
            coding_agent_password_admin.ABCD_WEB_SERVICE_CONNECTION_REFUSED,
            "regression maintenance window",
        ),
    )
    assert changed["authority"] == "coding-agent"
    assert changed["action"] == "update-password"
    assert changed["serviceRestartRequired"] is True
    assert changed["audit"]["source"] == "coding-agent"
    assert verify_user_workspace_password(root, main_db, "user-main", "coding-agent-secret-1") is True

    with closing(sqlite3.connect(credential_db)) as connection:
        audit_row = connection.execute(
            'SELECT "操作者", "来源", "动作", "详情JSON" FROM "操作审计" WHERE "请求幂等键" = ?',
            ("coding-agent-password-update-regression",),
        ).fetchone()
        historical_audit_row = connection.execute(
            'SELECT "操作者", "来源", "动作", "详情JSON" FROM "操作审计" WHERE "请求幂等键" = ?',
            ("historical-ide-work-password-event",),
        ).fetchone()
    assert audit_row is not None
    assert audit_row[:3] == ("coding-agent", "coding-agent", "update-password")
    audit_details = json.loads(audit_row[3])
    assert audit_details == {"authority": "coding-agent", "passwordChanged": "***"}
    assert "coding-agent-secret-1" not in audit_row[3]
    assert historical_audit_row is not None
    assert historical_audit_row[:3] == ("ide-work", "ide-work", "update-password")
    assert json.loads(historical_audit_row[3]) == {
        "authority": "ide-work",
        "passwordChanged": "***",
    }

    cleared = coding_agent_password_admin.manage_user_workspace_password(
        root,
        main_db,
        "user-main",
        None,
        request_key="coding-agent-password-clear-regression",
        service_probe=lambda: (
            coding_agent_password_admin.ABCD_WEB_SERVICE_CONNECTION_REFUSED,
            "regression maintenance window",
        ),
    )
    assert cleared["action"] == "clear-password"
    assert workspace_registry_module.user_workspace_password_required(root, "user-main") is False

print("CodingAgent-only workspace password authority regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-root-workspace-delete-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    main_business_db = create_default_business_database(
        root,
        (
            'CREATE TABLE "业务数据" ("值" INTEGER)',
            'INSERT INTO "业务数据" VALUES (1)',
        ),
    )
    load_workspace_registry(root, main_db)
    fallback = create_workspace(root, main_db, "同级保留工作区", mode="clone")
    set_workspace_status(root, main_db, "main", "archived")
    delete_workspace(root, main_db, "main")
    assert not main_business_db.exists()
    reloaded = load_workspace_registry(root, main_db)
    assert all(item.get("key") != "main" for item in reloaded["workspaces"])
    assert reloaded["userWorkspaces"][0]["defaultWorkspaceKey"] == fallback["key"]
    _, fallback_db = resolve_workspace_storage_path(root, main_db, fallback["key"])
    assert fallback_db.exists()

print("root workspace peer deletion regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-user-workspace-recycle-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    user, child = create_user_workspace(root, main_db, "待归档部门", source_workspace_key="main")
    created_settings = load_settings_state(root, main_db, user["key"], child["key"])
    assert created_settings["effective"]["domainEnhancementPackKey"] == "none"
    assert created_settings["overrides"]["user"] == {"domainEnhancementPackKey": "none"}
    assert created_settings["overrides"]["workspace"] == {"domainEnhancementPackKey": "none"}
    folder_copy = create_import_folder_copy(
        root,
        user["key"],
        child["key"],
        root_name="待清理文件夹",
        expected_files=2,
        expected_bytes=2,
        request_key="user-workspace-purge-folder-copy",
        source="regression",
    )
    folder_copy_scope = import_folder_copy_workspace_directory(
        root,
        user["key"],
        child["key"],
    )
    folder_copy_user_root = folder_copy_scope.parent
    copy_import_folder_file_stream(
        root,
        user["key"],
        child["key"],
        folder_copy["copyKey"],
        "待清理文件夹/partial.txt",
        io.BytesIO(b"x"),
        1,
    )
    assert folder_copy_scope.is_dir()
    recovery_point = create_workspace_snapshot(
        root,
        main_db,
        user["key"],
        child["key"],
        label="用户工作区永久删除回归",
        request_key="user-workspace-purge-snapshot",
    )
    snapshot_directory = root / "workspaces" / ".snapshots" / user["key"]
    snapshot_database = (
        snapshot_directory
        / child["key"]
        / recovery_point["snapshotKey"]
        / "workspace.duckdb"
    )
    assert snapshot_database.is_file()
    archived_user = set_user_workspace_status(root, main_db, user["key"], "archived")
    assert archived_user["status"] == "archived" and archived_user["purgeAfter"]
    assert all(
        item["key"] != user["key"]
        for item in list_user_workspaces(root, main_db)
    ), "active-only user workspace listing must retain its existing contract"
    archived_public_user = next(
        item
        for item in list_user_workspaces(root, main_db, include_archived=True)
        if item["key"] == user["key"]
    )
    assert archived_public_user["status"] == "archived"
    assert archived_public_user["purgeAfter"] == archived_user["purgeAfter"]
    assert archived_public_user["workspaceCount"] == 1
    restored_user = set_user_workspace_status(root, main_db, user["key"], "active")
    assert restored_user["status"] == "active"
    assert any(
        item["key"] == user["key"]
        for item in list_user_workspaces(root, main_db)
    )
    set_user_workspace_status(root, main_db, user["key"], "archived")
    _, child_db = resolve_workspace_storage_path(root, main_db, child["key"], allow_archived=True)
    original_write_registry = workspace_registry_module._write_registry
    injected_user_registry_crash = [False]

    def crash_before_user_registry_write(project_root: Path, registry: dict[str, object]) -> None:
        if not injected_user_registry_crash[0]:
            injected_user_registry_crash[0] = True
            raise SystemExit("regression: user purge crash after tombstone move")
        original_write_registry(project_root, registry)

    workspace_registry_module._write_registry = crash_before_user_registry_write
    try:
        try:
            delete_user_workspace(
                root,
                main_db,
                user["key"],
                request_key="user-workspace-delete-registry-crash-recovery",
            )
        except SystemExit as error:
            assert "user purge crash after tombstone move" in str(error)
        else:
            raise AssertionError("user workspace delete should simulate a process crash")
    finally:
        workspace_registry_module._write_registry = original_write_registry
    for source in (child_db,):
        assert not source.exists()
        assert len(list(source.parent.glob(f"{source.name}.deleting-*"))) == 1
    assert not folder_copy_scope.exists()
    assert not folder_copy_user_root.exists()
    assert len(list(folder_copy_user_root.parent.glob(f"{folder_copy_user_root.name}.deleting-*"))) == 1
    assert not snapshot_directory.exists()
    assert len(list(snapshot_directory.parent.glob(f"{snapshot_directory.name}.deleting-*"))) == 1
    pending_user_purge = next(
        item
        for item in list_workspace_mutation_intents(root, statuses={"pending_repair"})
        if item["requestKey"] == "user-workspace-delete-registry-crash-recovery"
    )
    assert pending_user_purge["action"] == "workspace.user.purge"
    assert pending_user_purge["payload"]["snapshotDirectory"] == (
        f"workspaces/.snapshots/{user['key']}"
    )
    original_snapshot_tree_remove = workspace_registry_module.shutil.rmtree
    injected_snapshot_cleanup_failure = [False]

    def fail_first_snapshot_tree_remove(path: Path, *args, **kwargs) -> None:
        if (
            ".snapshots" in path.parts
            and ".deleting-" in path.name
            and not injected_snapshot_cleanup_failure[0]
        ):
            injected_snapshot_cleanup_failure[0] = True
            raise PermissionError("regression: user snapshot tombstone cleanup blocked")
        original_snapshot_tree_remove(path, *args, **kwargs)

    workspace_registry_module.shutil.rmtree = fail_first_snapshot_tree_remove
    try:
        snapshot_cleanup_error = expect_typed_error(
            lambda: delete_user_workspace(
                root,
                main_db,
                user["key"],
                request_key="user-workspace-delete-registry-crash-recovery",
            ),
            WorkspaceMutationRepairRequired,
        )
    finally:
        workspace_registry_module.shutil.rmtree = original_snapshot_tree_remove
    assert snapshot_cleanup_error.intent["status"] == "pending_repair"
    assert all(
        item.get("key") != user["key"]
        for item in load_workspace_registry(root, main_db)["userWorkspaces"]
    )
    assert not snapshot_directory.exists()
    assert len(list(snapshot_directory.parent.glob(f"{snapshot_directory.name}.deleting-*"))) == 1

    deleted_user = delete_user_workspace(
        root,
        main_db,
        user["key"],
        request_key="user-workspace-delete-registry-crash-recovery",
    )
    assert deleted_user["key"] == user["key"]
    for source in (child_db,):
        assert not source.exists()
        assert not list(source.parent.glob(f"{source.name}.deleting-*"))
    assert not folder_copy_scope.exists()
    assert not folder_copy_user_root.exists()
    assert not list(folder_copy_user_root.parent.glob(f"{folder_copy_user_root.name}.deleting-*"))
    assert not snapshot_directory.exists()
    assert not list(snapshot_directory.parent.glob(f"{snapshot_directory.name}.deleting-*"))
    completed_user_purge = next(
        item
        for item in list_workspace_mutation_intents(root, statuses={"success"})
        if item["requestKey"] == "user-workspace-delete-registry-crash-recovery"
    )
    assert completed_user_purge["action"] == "workspace.user.purge"
    assert all(item["key"] != child["key"] for item in load_workspace_registry(root, main_db)["workspaces"])
    settings_db = credential_database_path(root)
    with closing(sqlite3.connect(settings_db)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM setting_overrides WHERE (scope_type = 'user' AND scope_key = ?) "
            "OR (scope_type = 'workspace' AND scope_key = ?)",
            (user["key"], child["key"]),
        ).fetchone()[0] == 0
    expect_error(lambda: delete_user_workspace(root, main_db, "user-main"), "默认用户工作区")

print("user workspace recycle regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-user-purge-snapshot-race-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    user, child = create_user_workspace(root, main_db, "跨进程销毁门禁", source_workspace_key="main")
    _, child_db = resolve_workspace_storage_path(root, main_db, child["key"])
    set_user_workspace_status(root, main_db, user["key"], "archived")
    signal_path = root / "purge-lock-acquired.signal"
    child_script = r'''
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from workspace_registry import delete_user_workspace
from workspace_snapshot_lifecycle import user_workspace_snapshot_lifecycle
project_root = Path(sys.argv[2])
database = Path(sys.argv[3])
user_key = sys.argv[4]
signal = Path(sys.argv[5])
with user_workspace_snapshot_lifecycle(project_root, user_key):
    signal.write_text("ready", encoding="utf-8")
    time.sleep(0.75)
    delete_user_workspace(
        project_root,
        database,
        user_key,
        request_key="cross-process-user-purge",
        actor="regression-owner",
        role="owner",
        source="regression",
    )
'''
    purger = subprocess.Popen(
        [
            sys.executable,
            "-c",
            child_script,
            str(Path(__file__).resolve().parents[1]),
            str(root),
            str(main_db),
            user["key"],
            str(signal_path),
        ],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10
    while not signal_path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert signal_path.exists(), "purge process did not acquire the per-user lifecycle lock"
    snapshot_attempt_started = time.monotonic()
    create_error = expect_typed_error(
        lambda: create_workspace_snapshot(
            root,
            main_db,
            user["key"],
            child["key"],
            label="不得在销毁后发布",
            request_key="cross-process-blocked-snapshot-create",
        ),
        ValueError,
    )
    assert time.monotonic() - snapshot_attempt_started >= 0.5
    stdout, stderr = purger.communicate(timeout=15)
    assert purger.returncode == 0, (stdout, stderr)
    assert "不存在" in str(create_error)
    assert not child_db.exists(), "blocked snapshot creation must not recreate the purged database"
    assert not (root / "workspaces" / ".snapshots" / user["key"]).exists()

print("cross-process user purge and snapshot publication gate regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-operation-race-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    main_business_db = create_default_business_database(
        root,
        (
            'CREATE SEQUENCE "seq_concurrent_order" START 1',
            'CREATE TABLE "并发顺序" ('
            '"序号" BIGINT PRIMARY KEY DEFAULT nextval(\'seq_concurrent_order\'), '
            '"动作" TEXT NOT NULL)',
        ),
    )
    load_workspace_registry(root, main_db)
    signal_path = root / "dangerous-snapshot-ready.signal"
    child_script = r'''
import sys
import time
from contextlib import closing
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import storage_engine
from runtime_dependencies import load_duckdb
from workspace_snapshot import create_workspace_snapshot
from workspace_snapshot_lifecycle import workspace_dangerous_operation_lifecycle
controlled_duckdb = load_duckdb(Path(sys.argv[1]))
storage_engine.load_duckdb = lambda _project_root=None: controlled_duckdb
project_root = Path(sys.argv[2])
database = Path(sys.argv[3])
signal = Path(sys.argv[4])
business_database = Path(sys.argv[5])
with workspace_dangerous_operation_lifecycle(project_root, "user-main", "main"):
    create_workspace_snapshot(
        project_root,
        database,
        "user-main",
        "main",
        reason="before-config-apply",
        request_key="cross-process-dangerous-snapshot",
    )
    signal.write_text("ready", encoding="utf-8")
    time.sleep(0.75)
    with closing(controlled_duckdb.connect(str(business_database))) as connection:
        connection.execute('INSERT INTO "并发顺序" ("动作") VALUES (?)', ("dangerous-commit",))
'''
    dangerous_writer = subprocess.Popen(
        [
            sys.executable,
            "-c",
            child_script,
            str(Path(__file__).resolve().parents[1]),
            str(root),
            str(main_db),
            str(signal_path),
            str(main_business_db),
        ],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10
    while not signal_path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert signal_path.exists(), "dangerous writer did not publish its recovery point"
    ordinary_started = time.monotonic()
    with workspace_operation_lifecycle(
        root,
        "user-main",
        "main",
    ):
        with closing(CONTROLLED_DUCKDB.connect(str(main_business_db))) as connection:
            connection.execute(
                'INSERT INTO "并发顺序" ("动作") VALUES (?)',
                ("ordinary-write",),
            )
    assert time.monotonic() - ordinary_started >= 0.5
    stdout, stderr = dangerous_writer.communicate(timeout=15)
    assert dangerous_writer.returncode == 0, (stdout, stderr)
    with closing(CONTROLLED_DUCKDB.connect(str(main_business_db), read_only=True)) as connection:
        order = [
            row[0]
            for row in connection.execute(
                'SELECT "动作" FROM "并发顺序" ORDER BY "序号"'
            ).fetchall()
        ]
    assert order == ["dangerous-commit", "ordinary-write"], order

print("cross-process workspace snapshot-to-commit serialization regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-registry-process-lock-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    repository_root = Path(__file__).resolve().parents[1]
    worker_script = r'''
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import runtime_dependencies
import storage_engine
import workspace_registry as registry

repository_root = Path(sys.argv[1]).resolve()
controlled_duckdb = runtime_dependencies.load_duckdb(repository_root)
runtime_dependencies.load_duckdb = lambda _project_root=None: controlled_duckdb
storage_engine.load_duckdb = lambda _project_root=None: controlled_duckdb
registry.load_duckdb = lambda _project_root=None: controlled_duckdb

project_root = Path(sys.argv[2])
default_database = Path(sys.argv[3])
start_signal = Path(sys.argv[4])
action = sys.argv[5]
request_key = sys.argv[6]
argument_one = sys.argv[7]
argument_two = sys.argv[8] if len(sys.argv) > 8 else ""
original_writer = registry._write_registry

def slow_registry_writer(root, payload):
    time.sleep(0.35)
    return original_writer(root, payload)

registry._write_registry = slow_registry_writer
deadline = time.monotonic() + 15
while not start_signal.exists():
    if time.monotonic() >= deadline:
        raise RuntimeError("concurrent registry worker start timeout")
    time.sleep(0.01)

if action == "create-user":
    user_workspace, primary_workspace = registry.create_user_workspace(
        project_root,
        default_database,
        argument_one,
        source_workspace_key="main",
        request_key=request_key,
        actor="registry-regression",
        role="owner",
        source="regression",
    )
    result = {"userKey": user_workspace["key"], "workspaceKey": primary_workspace["key"]}
elif action == "create-workspace":
    user_workspace_key, source_workspace_key = argument_two.split(":", 1)
    workspace = registry.create_workspace(
        project_root,
        default_database,
        argument_one,
        mode="blank",
        source_workspace_key=source_workspace_key,
        user_workspace_key=user_workspace_key,
        request_key=request_key,
        actor="registry-regression",
        role="owner",
        source="regression",
    )
    result = {"workspaceKey": workspace["key"]}
elif action == "archive-workspace":
    workspace = registry.set_workspace_status(
        project_root,
        default_database,
        argument_two,
        "archived",
        expected_user_workspace_key=argument_one,
        request_key=request_key,
        actor="registry-regression",
        role="owner",
        source="regression",
    )
    result = {"workspaceKey": workspace["key"], "status": workspace["status"]}
else:
    raise RuntimeError(f"unsupported action: {action}")

print(json.dumps(result, ensure_ascii=False))
'''

    def run_registry_workers(specifications: list[tuple[str, str, str, str]]) -> list[dict[str, object]]:
        start_signal = root / f"registry-workers-{time.time_ns()}.start"
        processes = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    worker_script,
                    str(repository_root),
                    str(root),
                    str(main_db),
                    str(start_signal),
                    action,
                    request_key,
                    argument_one,
                    argument_two,
                ],
                cwd=repository_root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={
                    **os.environ,
                    "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8",
                },
            )
            for action, request_key, argument_one, argument_two in specifications
        ]
        time.sleep(0.1)
        start_signal.write_text("start", encoding="utf-8")
        outputs: list[dict[str, object]] = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            assert process.returncode == 0, (stdout, stderr)
            outputs.append(json.loads(stdout.strip().splitlines()[-1]))
        start_signal.unlink(missing_ok=True)
        return outputs

    created_users = run_registry_workers([
        ("create-user", "registry-concurrent-user-a", "并发注册用户甲", ""),
        ("create-user", "registry-concurrent-user-b", "并发注册用户乙", ""),
    ])
    first_user_key = str(created_users[0]["userKey"])
    second_user_key = str(created_users[1]["userKey"])
    first_primary_key = str(created_users[0]["workspaceKey"])
    second_primary_key = str(created_users[1]["workspaceKey"])

    created_workspaces = run_registry_workers([
        (
            "create-workspace",
            "registry-concurrent-workspace-a",
            "并发沙盒甲",
            f"{first_user_key}:{first_primary_key}",
        ),
        (
            "create-workspace",
            "registry-concurrent-workspace-b",
            "并发沙盒乙",
            f"{second_user_key}:{second_primary_key}",
        ),
    ])
    first_child_key = str(created_workspaces[0]["workspaceKey"])
    second_child_key = str(created_workspaces[1]["workspaceKey"])

    archived_workspaces = run_registry_workers([
        (
            "archive-workspace",
            "registry-concurrent-archive-a",
            first_user_key,
            first_child_key,
        ),
        (
            "archive-workspace",
            "registry-concurrent-archive-b",
            second_user_key,
            second_child_key,
        ),
    ])
    assert [item["status"] for item in archived_workspaces] == ["archived", "archived"]

    registry = load_workspace_registry(root, main_db)
    users_by_key = {
        str(item.get("key") or ""): item
        for item in registry["userWorkspaces"]
        if isinstance(item, dict)
    }
    workspaces_by_key = {
        str(item.get("key") or ""): item
        for item in registry["workspaces"]
        if isinstance(item, dict)
    }
    assert {first_user_key, second_user_key} <= users_by_key.keys()
    assert {first_primary_key, second_primary_key, first_child_key, second_child_key} <= workspaces_by_key.keys()
    assert workspaces_by_key[first_child_key]["userWorkspaceKey"] == first_user_key
    assert workspaces_by_key[second_child_key]["userWorkspaceKey"] == second_user_key
    assert workspaces_by_key[first_child_key]["status"] == "archived"
    assert workspaces_by_key[second_child_key]["status"] == "archived"
    expected_request_keys = {
        "registry-concurrent-user-a",
        "registry-concurrent-user-b",
        "registry-concurrent-workspace-a",
        "registry-concurrent-workspace-b",
        "registry-concurrent-archive-a",
        "registry-concurrent-archive-b",
    }
    completed_intents = {
        str(item["requestKey"]): str(item["status"])
        for item in list_workspace_mutation_intents(root)
        if item["requestKey"] in expected_request_keys
    }
    assert completed_intents == {request_key: "success" for request_key in expected_request_keys}
    assert not list((root / "workspaces").glob(".registry.json.*.tmp"))

    stale_registry_temporary = root / "workspaces" / ".registry.json.crashed.tmp"
    stale_registry_temporary.write_text("incomplete", encoding="utf-8")
    load_workspace_registry(root, main_db)
    assert not stale_registry_temporary.exists()

print("cross-process registry read-modify-write serialization regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-archive-write-gate-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    child = create_workspace(root, main_db, "归档并发门禁", mode="blank")
    _, child_db = resolve_workspace_storage_path(root, main_db, child["key"])
    ordinary_holds_lock = threading.Event()
    release_ordinary = threading.Event()
    archive_finished = threading.Event()
    failures: list[Exception] = []

    def ordinary_write() -> None:
        try:
            with workspace_operation_lifecycle(root, "user-main", child["key"]):
                ordinary_holds_lock.set()
                assert release_ordinary.wait(timeout=5)
                with closing(open_business_database(root, child_db, child["key"])) as connection:
                    connection.execute('CREATE TABLE IF NOT EXISTS "偏好并发写" ("值" TEXT)')
                    connection.execute('INSERT INTO "偏好并发写" VALUES (?)', ("committed",))
                    connection.commit()
        except Exception as error:
            failures.append(error)

    def archive_workspace() -> None:
        try:
            set_workspace_status(
                root,
                main_db,
                child["key"],
                "archived",
                expected_user_workspace_key="user-main",
                request_key="archive-after-ordinary-write",
            )
            archive_finished.set()
        except Exception as error:
            failures.append(error)

    ordinary_thread = threading.Thread(target=ordinary_write)
    archive_thread = threading.Thread(target=archive_workspace)
    ordinary_thread.start()
    assert ordinary_holds_lock.wait(timeout=5)
    archive_thread.start()
    time.sleep(0.15)
    assert not archive_finished.is_set(), "archive must wait for the in-flight workspace write"
    release_ordinary.set()
    ordinary_thread.join(timeout=5)
    archive_thread.join(timeout=5)
    assert not ordinary_thread.is_alive() and not archive_thread.is_alive()
    assert not failures, failures
    assert archive_finished.is_set()
    assert find_workspace(root, main_db, child["key"])["status"] == "archived"

print("workspace write versus archive lock-order regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-setting-rollback-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    before = load_workspace_registry(root, main_db)
    original_workspace_initializer = settings_registry.initialize_workspace_settings
    original_user_initializer = settings_registry.initialize_user_workspace_settings
    try:
        settings_registry.initialize_workspace_settings = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("injected workspace setting failure"))
        workspace_error = expect_typed_error(
            lambda: create_workspace(root, main_db, "设置失败沙盒", mode="blank", user_workspace_key="user-main"),
            RuntimeError,
        )
        assert "injected workspace setting failure" in str(workspace_error)
        settings_registry.initialize_user_workspace_settings = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("injected user setting failure"))
        user_error = expect_typed_error(
            lambda: create_user_workspace(root, main_db, "设置失败用户", source_workspace_key="main"),
            RuntimeError,
        )
        assert "injected user setting failure" in str(user_error)
    finally:
        settings_registry.initialize_workspace_settings = original_workspace_initializer
        settings_registry.initialize_user_workspace_settings = original_user_initializer
    after = load_workspace_registry(root, main_db)
    assert after["userWorkspaces"] == before["userWorkspaces"]
    assert after["workspaces"] == before["workspaces"]
    settings_db = credential_database_path(root)
    with closing(sqlite3.connect(settings_db)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM setting_overrides WHERE scope_type IN ('user', 'workspace')"
        ).fetchone()[0] == 0

print("workspace setting rollback regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-setting-purge-repair-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    workspace = create_workspace(root, main_db, "设置清理修复沙盒", mode="blank")
    save_setting_overrides(
        root,
        main_db,
        "user-main",
        workspace["key"],
        "workspace",
        {"themeKey": "L3"},
    )
    set_workspace_status(root, main_db, workspace["key"], "archived")
    original_settings_clear = settings_registry.clear_created_context_settings
    settings_registry.clear_created_context_settings = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        PermissionError("regression: setting override cleanup blocked")
    )
    try:
        purge_error = expect_typed_error(
            lambda: delete_workspace(
                root,
                main_db,
                workspace["key"],
                request_key="workspace-setting-purge-repair",
            ),
            WorkspaceMutationRepairRequired,
        )
    finally:
        settings_registry.clear_created_context_settings = original_settings_clear
    assert purge_error.intent["status"] == "pending_repair"
    repaired = delete_workspace(
        root,
        main_db,
        workspace["key"],
        request_key="workspace-setting-purge-repair",
    )
    assert repaired["key"] == workspace["key"]
    with closing(sqlite3.connect(credential_database_path(root))) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM setting_overrides WHERE scope_type = 'workspace' AND scope_key = ?",
            (workspace["key"],),
        ).fetchone()[0] == 0

print("workspace purge setting pending-repair regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-intent-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)

    created_user, created_primary = create_user_workspace(
        root,
        main_db,
        "审计幂等用户",
        source_workspace_key="main",
        request_key="workspace-user-create-1",
        actor="regression-owner",
        role="owner",
        source="cli",
    )
    replayed_user, replayed_primary = create_user_workspace(
        root,
        main_db,
        "审计幂等用户",
        source_workspace_key="main",
        request_key="workspace-user-create-1",
        actor="regression-owner",
        role="owner",
        source="cli",
    )
    assert replayed_user["key"] == created_user["key"]
    assert replayed_primary["key"] == created_primary["key"]
    assert len([item for item in load_workspace_registry(root, main_db)["userWorkspaces"] if item["name"] == "审计幂等用户"]) == 1
    expect_typed_error(
        lambda: create_user_workspace(
            root,
            main_db,
            "冲突用户",
            source_workspace_key="main",
            request_key="workspace-user-create-1",
            actor="regression-owner",
            role="owner",
            source="cli",
        ),
        WorkspaceMutationRequestConflict,
    )

    rename_workspace(
        root,
        main_db,
        created_primary["key"],
        "审计主沙盒",
        expected_user_workspace_key=created_user["key"],
        request_key="workspace-primary-rename-1",
    )
    created = create_workspace(
        root,
        main_db,
        "审计幂等沙盒",
        mode="blank",
        source_workspace_key=created_primary["key"],
        user_workspace_key=created_user["key"],
        request_key="workspace-create-1",
        actor="regression-owner",
        role="owner",
        source="cli",
    )
    replayed = create_workspace(
        root,
        main_db,
        "审计幂等沙盒",
        mode="blank",
        source_workspace_key=created_primary["key"],
        user_workspace_key=created_user["key"],
        request_key="workspace-create-1",
        actor="regression-owner",
        role="owner",
        source="cli",
    )
    assert replayed["key"] == created["key"]
    assert len([item for item in load_workspace_registry(root, main_db)["workspaces"] if item["name"] == "审计幂等沙盒"]) == 1

    archived = set_workspace_status(
        root,
        main_db,
        created["key"],
        "archived",
        expected_user_workspace_key=created_user["key"],
        request_key="workspace-archive-1",
        actor="regression-owner",
    )
    archived_replay = set_workspace_status(
        root,
        main_db,
        created["key"],
        "archived",
        expected_user_workspace_key=created_user["key"],
        request_key="workspace-archive-1",
        actor="regression-owner",
    )
    assert archived_replay["archivedAt"] == archived["archivedAt"]
    restored = set_workspace_status(
        root,
        main_db,
        created["key"],
        "active",
        expected_user_workspace_key=created_user["key"],
        request_key="workspace-restore-1",
        actor="regression-owner",
    )
    assert restored["status"] == "active"
    save_setting_overrides(
        root,
        main_db,
        created_user["key"],
        created["key"],
        "workspace",
        {"themeKey": "L3"},
    )
    purge_snapshot = create_workspace_snapshot(
        root,
        main_db,
        created_user["key"],
        created["key"],
        label="永久删除前恢复点",
        reason="before-workspace-delete",
        request_key="workspace-purge-1:snapshot:before-workspace-delete",
        actor="regression-owner",
        role="owner",
        source="frontend",
    )
    set_workspace_status(
        root,
        main_db,
        created["key"],
        "archived",
        expected_user_workspace_key=created_user["key"],
        request_key="workspace-archive-2",
        actor="regression-owner",
    )
    for confirmation_name, request_key in (
        (None, "workspace-purge-confirmation-missing"),
        (f"{created['name']}-wrong", "workspace-purge-confirmation-wrong"),
    ):
        expect_typed_error(
            lambda confirmation_name=confirmation_name, request_key=request_key: delete_workspace(
                root,
                main_db,
                created["key"],
                expected_user_workspace_key=created_user["key"],
                request_key=request_key,
                actor="regression-owner",
                role="owner",
                source="frontend",
                recovery_snapshot=purge_snapshot,
                confirmation_name=confirmation_name,
            ),
            WorkspaceDeleteConfirmationMismatch,
        )
        assert all(
            item["requestKey"] != request_key
            for item in list_workspace_mutation_intents(root)
        )
    deleted = delete_workspace(
        root,
        main_db,
        created["key"],
        expected_user_workspace_key=created_user["key"],
        request_key="workspace-purge-1",
        actor="regression-owner",
        role="owner",
        source="frontend",
        recovery_snapshot=purge_snapshot,
        confirmation_name=created["name"],
    )
    deleted_replay = delete_workspace(
        root,
        main_db,
        created["key"],
        expected_user_workspace_key=created_user["key"],
        request_key="workspace-purge-1",
        actor="regression-owner",
        role="owner",
        source="frontend",
        recovery_snapshot=purge_snapshot,
        confirmation_name=created["name"],
    )
    assert deleted_replay["deletedAt"] == deleted["deletedAt"]
    expect_typed_error(
        lambda: delete_workspace(
            root,
            main_db,
            DEFAULT_WORKSPACE_KEY,
            expected_user_workspace_key=created_user["key"],
            request_key="workspace-purge-1",
            actor="regression-owner",
            role="owner",
            source="frontend",
            recovery_snapshot=purge_snapshot,
            confirmation_name=created["name"],
        ),
        WorkspaceMutationRequestConflict,
    )
    assert all(item["key"] != created["key"] for item in load_workspace_registry(root, main_db)["workspaces"])
    purge_intent = next(
        item for item in list_workspace_mutation_intents(root)
        if item["requestKey"] == "workspace-purge-1"
    )
    assert purge_intent["payload"]["recoverySnapshot"] == {
        "snapshotKey": purge_snapshot["snapshotKey"],
        "manifestSha256": purge_snapshot["manifestSha256"],
        "requestKey": purge_snapshot["requestKey"],
        "reason": "before-workspace-delete",
        "userWorkspaceKey": created_user["key"],
        "sourceWorkspaceKey": created["key"],
    }
    assert purge_intent["payload"]["confirmationName"] == created["name"]
    settings_db = credential_database_path(root)
    with closing(sqlite3.connect(settings_db)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM setting_overrides WHERE scope_type = 'workspace' AND scope_key = ?",
            (created["key"],),
        ).fetchone()[0] == 0
    purge_snapshot_db = (
        root / "workspaces" / ".snapshots" / created_user["key"] / created["key"]
        / purge_snapshot["snapshotKey"] / "workspace.duckdb"
    )
    with purge_snapshot_db.open("ab") as stream:
        stream.write(b"tampered-after-commit")
    expect_typed_error(
        lambda: delete_workspace(
            root,
            main_db,
            created["key"],
            expected_user_workspace_key=created_user["key"],
            request_key="workspace-purge-1",
            actor="regression-owner",
            role="owner",
            source="frontend",
            recovery_snapshot=purge_snapshot,
            confirmation_name=created["name"],
        ),
        WorkspaceMutationRepairRequired,
    )

    archived_user = set_user_workspace_status(
        root,
        main_db,
        created_user["key"],
        "archived",
        request_key="workspace-user-archive-1",
        actor="regression-owner",
    )
    archived_user_replay = set_user_workspace_status(
        root,
        main_db,
        created_user["key"],
        "archived",
        request_key="workspace-user-archive-1",
        actor="regression-owner",
    )
    assert archived_user_replay["archivedAt"] == archived_user["archivedAt"]
    assert set_user_workspace_status(
        root,
        main_db,
        created_user["key"],
        "active",
        request_key="workspace-user-restore-1",
        actor="regression-owner",
    )["status"] == "active"
    set_user_workspace_status(
        root,
        main_db,
        created_user["key"],
        "archived",
        request_key="workspace-user-archive-2",
        actor="regression-owner",
    )
    for confirmation_name, request_key in (
        (None, "workspace-user-purge-confirmation-missing"),
        (f"{created_user['name']}-wrong", "workspace-user-purge-confirmation-wrong"),
    ):
        expect_typed_error(
            lambda confirmation_name=confirmation_name, request_key=request_key: delete_user_workspace(
                root,
                main_db,
                created_user["key"],
                request_key=request_key,
                actor="regression-owner",
                role="owner",
                source="frontend",
                confirmation_name=confirmation_name,
            ),
            WorkspaceDeleteConfirmationMismatch,
        )
        assert all(
            item["requestKey"] != request_key
            for item in list_workspace_mutation_intents(root)
        )
    unprotected_replay_proof = "unprotectedReplayProof_0123456789abcdefghijklmnopqrstuvwxyzAB"
    deleted_user = delete_user_workspace(
        root,
        main_db,
        created_user["key"],
        request_key="workspace-user-purge-1",
        actor="regression-owner",
        role="owner",
        source="frontend",
        confirmation_name=created_user["name"],
        replay_proof=unprotected_replay_proof,
    )
    deleted_user_replay = delete_user_workspace(
        root,
        main_db,
        created_user["key"],
        request_key="workspace-user-purge-1",
        actor="regression-owner",
        role="owner",
        source="frontend",
        confirmation_name=created_user["name"],
        replay_proof=unprotected_replay_proof,
    )
    assert deleted_user_replay["deletedAt"] == deleted_user["deletedAt"]
    expect_typed_error(
        lambda: delete_user_workspace(
            root,
            main_db,
            DEFAULT_USER_WORKSPACE_KEY,
            request_key="workspace-user-purge-1",
            actor="regression-owner",
            role="owner",
            source="frontend",
            confirmation_name=created_user["name"],
            replay_proof=unprotected_replay_proof,
        ),
        WorkspaceMutationRequestConflict,
    )
    assert all(item["key"] != created_user["key"] for item in load_workspace_registry(root, main_db)["userWorkspaces"])

    intents = list_workspace_mutation_intents(root)
    by_request = {item["requestKey"]: item for item in intents}
    for request_key in {
        "workspace-user-create-1",
        "workspace-create-1",
        "workspace-archive-1",
        "workspace-restore-1",
        "workspace-archive-2",
        "workspace-purge-1",
        "workspace-user-archive-1",
        "workspace-user-restore-1",
        "workspace-user-archive-2",
        "workspace-user-purge-1",
    }:
        assert by_request[request_key]["status"] == "success", by_request[request_key]
        assert by_request[request_key]["sideEffectsStarted"] is True
    assert by_request["workspace-create-1"]["payload"] == {
        "mode": "blank",
        "name": "审计幂等沙盒",
        "requestedUserWorkspaceKey": created_user["key"],
        "sourceWorkspaceKey": created_primary["key"],
        "storageEngine": "duckdb",
        "targetDatabasePath": f"workspaces/{created_user['key']}/{created['key']}/workspace.duckdb",
        "targetWorkspaceKey": created["key"],
        "userWorkspaceKey": created_user["key"],
    }
    assert by_request["workspace-create-1"]["role"] == "owner"
    assert by_request["workspace-create-1"]["source"] == "cli"

    projected_events = list_workspace_mutation_audit_events(
        root,
        user_workspace_key=created_user["key"],
        workspace_key=created["key"],
        limit=100,
    )
    from unittest.mock import patch

    with patch.object(
        workspace_registry_module,
        "_workspace_mutation_public",
        wraps=workspace_registry_module._workspace_mutation_public,
    ) as project_intent:
        latest = list_workspace_mutation_audit_events(
            root,
            user_workspace_key=created_user["key"],
            workspace_key=created["key"],
            limit=1,
        )
    assert latest == projected_events[:1]
    assert project_intent.call_count == 1, "Audit limit must apply before intent JSON decoding"
    projected_by_request = {item["requestKey"]: item for item in projected_events}
    sibling_events = list_workspace_mutation_audit_events(
        root,
        user_workspace_key=created_user["key"],
        workspace_key=created_primary["key"],
    )
    sibling_requests = {item["requestKey"] for item in sibling_events}
    assert "workspace-primary-rename-1" not in projected_by_request
    assert "workspace-primary-rename-1" in sibling_requests
    assert "workspace-create-1" not in sibling_requests
    assert "workspace-user-create-1" in sibling_requests
    assert projected_by_request["workspace-user-create-1"]["objectType"] == "user-workspace"
    assert projected_by_request["workspace-user-create-1"]["workspaceKey"] == "registry"
    assert projected_by_request["workspace-create-1"]["objectType"] == "workspace"
    assert projected_by_request["workspace-create-1"]["workspaceKey"] == created["key"]
    assert projected_by_request["workspace-create-1"]["role"] == "owner"
    assert projected_by_request["workspace-create-1"]["source"] == "cli"
    assert projected_by_request["workspace-create-1"]["status"] == "success"
    unrelated_events = list_workspace_mutation_audit_events(
        root,
        user_workspace_key="user-main",
        workspace_key="main",
        limit=100,
    )
    assert "workspace-create-1" not in {item["requestKey"] for item in unrelated_events}

    protected_user, _ = create_user_workspace(
        root,
        main_db,
        "受保护重放用户",
        password="protected-replay-secret",
        source_workspace_key="main",
        request_key="protected-replay-user-create",
        actor="protected-owner",
        role="owner",
        source="frontend",
    )
    set_user_workspace_status(
        root,
        main_db,
        protected_user["key"],
        "archived",
        request_key="protected-replay-user-archive",
        actor="protected-owner",
        role="owner",
        source="frontend",
    )
    protected_proof = "protectedReplayProof_0123456789abcdefghijklmnopqrstuvwxyzABCD"
    protected_authorization_token = "protectedAuthToken_0123456789abcdefghijklmnopqrstuvwxyzABCDE"
    expect_typed_error(
        lambda: delete_user_workspace(
            root,
            main_db,
            protected_user["key"],
            request_key="protected-replay-user-purge-missing-proof",
            actor="protected-owner",
            role="owner",
            source="frontend",
            confirmation_name=protected_user["name"],
            replay_authorization_token=protected_authorization_token,
        ),
        ValueError,
    )
    assert all(
        item["requestKey"] != "protected-replay-user-purge-missing-proof"
        for item in list_workspace_mutation_intents(root)
    )
    protected_deleted = delete_user_workspace(
        root,
        main_db,
        protected_user["key"],
        request_key="protected-replay-user-purge",
        actor="protected-owner",
        role="owner",
        source="frontend",
        confirmation_name=protected_user["name"],
        replay_proof=protected_proof,
        replay_authorization_token=protected_authorization_token,
    )
    protected_intent = next(
        item for item in list_workspace_mutation_intents(root)
        if item["requestKey"] == "protected-replay-user-purge"
    )
    assert protected_proof not in json.dumps(protected_intent["payload"], ensure_ascii=False)
    assert protected_authorization_token not in json.dumps(protected_intent["payload"], ensure_ascii=False)
    assert protected_intent["payload"]["replayProofSchema"] == "abcd-user-workspace-purge-replay-proof/v1"
    assert len(protected_intent["payload"]["replayProofDigest"]) == 64
    for actor, role, proof, authorization_token in (
        ("other-owner", "owner", protected_proof, protected_authorization_token),
        ("protected-owner", "viewer", protected_proof, protected_authorization_token),
        (
            "protected-owner",
            "owner",
            "wrongProofToken_0123456789abcdefghijklmnopqrstuvwxyzABCDE",
            protected_authorization_token,
        ),
        (
            "protected-owner",
            "owner",
            protected_proof,
            "wrongAuthToken_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG",
        ),
    ):
        expect_typed_error(
            lambda actor=actor, role=role, proof=proof, authorization_token=authorization_token: delete_user_workspace(
                root,
                main_db,
                protected_user["key"],
                request_key="protected-replay-user-purge",
                actor=actor,
                role=role,
                source="frontend",
                confirmation_name=protected_user["name"],
                replay_proof=proof,
                replay_authorization_token=authorization_token,
            ),
            ValueError,
        )
    protected_replayed = delete_user_workspace(
        root,
        main_db,
        protected_user["key"],
        request_key="protected-replay-user-purge",
        actor="protected-owner",
        role="owner",
        source="frontend",
        confirmation_name=protected_user["name"],
        replay_proof=protected_proof,
        replay_authorization_token=protected_authorization_token,
    )
    assert protected_replayed["deletedAt"] == protected_deleted["deletedAt"]

print("workspace durable intent and lifecycle replay regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-intent-terminal-failure-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    original_finalizer = workspace_registry_module._finalize_workspace_mutation_intent

    def fail_success_finalizer(*args, **kwargs):
        if kwargs.get("status") == "success":
            raise RuntimeError("injected terminal audit failure")
        return original_finalizer(*args, **kwargs)

    workspace_registry_module._finalize_workspace_mutation_intent = fail_success_finalizer
    try:
        pending_error = expect_typed_error(
            lambda: create_workspace(
                root,
                main_db,
                "终态失败但副作用唯一",
                mode="blank",
                request_key="workspace-terminal-failure-1",
                actor="regression-owner",
            ),
            WorkspaceMutationPendingRepair,
        )
        assert pending_error.code == "WORKSPACE_MUTATION_PENDING_REPAIR"
    finally:
        workspace_registry_module._finalize_workspace_mutation_intent = original_finalizer

    registry_after_failure = load_workspace_registry(root, main_db)
    created_after_failure = [item for item in registry_after_failure["workspaces"] if item["name"] == "终态失败但副作用唯一"]
    assert len(created_after_failure) == 1
    replayed = create_workspace(
        root,
        main_db,
        "终态失败但副作用唯一",
        mode="blank",
        request_key="workspace-terminal-failure-1",
        actor="regression-owner",
    )
    assert replayed["key"] == created_after_failure[0]["key"]
    assert len([item for item in load_workspace_registry(root, main_db)["workspaces"] if item["name"] == "终态失败但副作用唯一"]) == 1
    recovered_intent = next(
        item for item in list_workspace_mutation_intents(root, statuses={"success"})
        if item["requestKey"] == "workspace-terminal-failure-1"
    )
    assert recovered_intent["result"]["key"] == replayed["key"]

    workspace_registry_module._finalize_workspace_mutation_intent = fail_success_finalizer
    try:
        expect_typed_error(
            lambda: create_workspace(
                root,
                main_db,
                "启动恢复但副作用唯一",
                mode="blank",
                request_key="workspace-startup-recovery-1",
                actor="regression-owner",
            ),
            WorkspaceMutationPendingRepair,
        )
    finally:
        workspace_registry_module._finalize_workspace_mutation_intent = original_finalizer

    pending = list_workspace_mutation_intents(root, statuses={"pending_repair"})
    assert [item["requestKey"] for item in pending] == ["workspace-startup-recovery-1"]
    startup_recovery = recover_pending_workspace_mutations(root, main_db)
    assert startup_recovery["pending"] == 1
    assert startup_recovery["recovered"] == 1
    assert startup_recovery["failures"] == []
    startup_replayed = create_workspace(
        root,
        main_db,
        "启动恢复但副作用唯一",
        mode="blank",
        request_key="workspace-startup-recovery-1",
        actor="regression-owner",
    )
    assert len([item for item in load_workspace_registry(root, main_db)["workspaces"] if item["name"] == "启动恢复但副作用唯一"]) == 1
    assert startup_replayed["name"] == "启动恢复但副作用唯一"

print("workspace terminal audit failure recovery evidence regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-clone-recovery-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    source_db = create_default_business_database(root, ("CREATE TABLE sample AS SELECT 42 AS n",))
    load_workspace_registry(root, main_db)

    def interrupt_before_first_write(source, target):
        assert source == source_db and target.is_relative_to(root)
        target.touch(exist_ok=False)
        raise KeyboardInterrupt

    def retry_empty_clone():
        return create_workspace(root, main_db, "首写前中断", mode="clone", request_key="clone-before-first-write")

    with patch("storage_engine.shutil.copy2", side_effect=interrupt_before_first_write):
        expect_typed_error(retry_empty_clone, KeyboardInterrupt)
    empty_intent, = list_workspace_mutation_intents(root, statuses={"pending_repair"})
    empty_target = root / empty_intent["payload"]["targetDatabasePath"]
    assert empty_target.stat().st_size == 0
    orphan_log = empty_target.with_name(empty_target.name + ".wal")
    orphan_log.write_bytes(b"preserve")
    expect_typed_error(retry_empty_clone, WorkspaceMutationRepairRequired)
    assert orphan_log.read_bytes() == b"preserve" and empty_target.stat().st_size == 0
    orphan_log.unlink()
    recovered_empty = retry_empty_clone()
    assert recovered_empty["key"] == empty_intent["workspaceKey"] == retry_empty_clone()["key"]
    with registered_workspace_connection(root, main_db, recovered_empty["key"], read_only=True) as (_, _, db):
        assert db.execute("SELECT n FROM sample").fetchone()[0] == 42

    def retry_clone():
        return create_workspace(root, main_db, "中断后克隆", mode="clone", request_key="clone-before-registration")

    with patch("trade_history_store.bind_workspace_copy", side_effect=KeyboardInterrupt):
        expect_typed_error(retry_clone, KeyboardInterrupt)
    pending_clone, = list_workspace_mutation_intents(root, statuses={"pending_repair"})
    candidate = root / pending_clone["payload"]["targetDatabasePath"]
    temp = candidate.parent / "temp"
    assert candidate.is_file() and temp.is_dir()
    original = checksum(candidate)
    for foreign in (temp / "unknown", candidate.parent / "unknown"):
        foreign.write_bytes(b"preserve")
        expect_typed_error(retry_clone, WorkspaceMutationRepairRequired)
        assert checksum(candidate) == original and foreign.read_bytes() == b"preserve"
        foreign.unlink()
    wal = candidate.with_name(candidate.name + ".wal")
    os.link(source_db, wal)
    expect_typed_error(retry_clone, WorkspaceMutationRepairRequired)
    assert checksum(candidate) == original and wal.samefile(source_db)
    wal.unlink()
    expect_typed_error(
        lambda: workspace_registry_module._cleanup_unregistered_workspace_artifacts(
            root, main_db, source_db, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY,
        ),
        WorkspaceMutationRepairRequired,
    )
    expect_typed_error(
        lambda: workspace_registry_module._reconcile_workspace_mutation_intent(
            root, main_db, {**pending_clone, "userWorkspaceKey": "other-owner"},
        ),
        WorkspaceMutationRepairRequired,
    )
    assert checksum(candidate) == original and source_db.exists()
    recovered = retry_clone()
    assert recovered["key"] == pending_clone["workspaceKey"] == retry_clone()["key"]
    assert not list_workspace_mutation_intents(root, statuses={"pending_repair"})
    with registered_workspace_connection(root, main_db, recovered["key"], read_only=True) as (_, database, connection):
        assert database == candidate and connection.execute("SELECT n FROM sample").fetchone()[0] == 42

    with patch("trade_history_store.bind_workspace_copy", side_effect=RuntimeError("bind failed")):
        expect_typed_error(
            lambda: create_workspace(root, main_db, "普通失败克隆", mode="clone", request_key="clone-bind-error"),
            RuntimeError,
        )
    failed_clone, = list_workspace_mutation_intents(root, statuses={"failed"})
    assert not (root / failed_clone["payload"]["targetDatabasePath"]).parent.exists()
    assert source_db.is_file() and candidate.is_file()

print("workspace interrupted clone retry and scoped compensation regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-snapshot-startup-recovery-") as temporary:
    from unittest.mock import patch

    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(
        root,
        (
            'CREATE TABLE "业务数据" ("值" INTEGER)',
            'INSERT INTO "业务数据" VALUES (321)',
        ),
    )
    load_workspace_registry(root, main_db)
    save_setting_overrides(
        root,
        main_db,
        "user-main",
        "main",
        "workspace",
        {"themeKey": "L3", "domainEnhancementPackKey": "none"},
    )
    original_finalizer = workspace_registry_module._finalize_workspace_mutation_intent
    failed_actions: set[str] = set()

    def fail_selected_snapshot_success(project_root, intent_key, *args, **kwargs):
        intent = workspace_registry_module._workspace_mutation_row(project_root, intent_key)
        if kwargs.get("status") == "success" and intent["action"] in failed_actions:
            raise RuntimeError(f"injected {intent['action']} terminal crash")
        return original_finalizer(project_root, intent_key, *args, **kwargs)

    failed_actions.add("workspace.snapshot.create")
    workspace_registry_module._finalize_workspace_mutation_intent = fail_selected_snapshot_success
    try:
        create_pending = expect_typed_error(
            lambda: create_workspace_snapshot(
                root,
                main_db,
                "user-main",
                "main",
                label="启动恢复创建快照",
                reason="manual",
                request_key="snapshot-startup-create",
                actor="regression-owner",
                role="owner",
                source="regression",
            ),
            WorkspaceMutationPendingRepair,
        )
    finally:
        workspace_registry_module._finalize_workspace_mutation_intent = original_finalizer
        failed_actions.clear()
    assert create_pending.intent["action"] == "workspace.snapshot.create"
    snapshot_key = workspace_snapshot_module._snapshot_key_for_request(
        "user-main",
        "main",
        "snapshot-startup-create",
    )
    snapshot_directory = (
        root / "workspaces" / ".snapshots" / "user-main" / "main" / snapshot_key
    )
    assert snapshot_directory.is_dir()
    pending_verification = expect_typed_error(
        lambda: verify_workspace_snapshot(root, main_db, "user-main", "main", snapshot_key),
        WorkspaceSnapshotError,
    )
    assert "快照缺少可信创建回执" in str(pending_verification)
    startup_create_recovery = recover_pending_workspace_mutations(root, main_db)
    assert startup_create_recovery["pending"] == 1
    assert startup_create_recovery["recovered"] == 1
    assert startup_create_recovery["failures"] == []
    recovered_snapshot = verify_workspace_snapshot(
        root,
        main_db,
        "user-main",
        "main",
        snapshot_key,
    )
    assert recovered_snapshot["status"] == "ready"
    assert recovered_snapshot["requestKey"] == "snapshot-startup-create"

    for position in range(2):
        create_workspace_snapshot(root, main_db, "user-main", "main", request_key=f"snapshot-unrelated-{position}")
    with patch.object(workspace_registry_module, "_workspace_mutation_public",
                      wraps=workspace_registry_module._workspace_mutation_public) as decoded:
        assert verify_workspace_snapshot(root, main_db, "user-main", "main", snapshot_key) == recovered_snapshot
    decoded_request_keys = [call.args[0]["request_key"] for call in decoded.call_args_list]
    assert decoded_request_keys == [create_pending.intent["requestKey"]], decoded_request_keys

    failed_actions.add("workspace.snapshot.restore")
    workspace_registry_module._finalize_workspace_mutation_intent = fail_selected_snapshot_success
    try:
        restore_pending = expect_typed_error(
            lambda: restore_workspace_snapshot(
                root,
                main_db,
                "user-main",
                "main",
                snapshot_key,
                "启动恢复快照副本",
                registration_source_workspace_key="main",
                request_key="snapshot-startup-restore",
                actor="regression-owner",
                role="owner",
                source="regression",
            ),
            WorkspaceMutationPendingRepair,
        )
    finally:
        workspace_registry_module._finalize_workspace_mutation_intent = original_finalizer
        failed_actions.clear()
    assert restore_pending.intent["action"] == "workspace.snapshot.restore"
    assert restore_pending.intent["payload"]["sourceSnapshotEngine"] == "duckdb"
    assert restore_pending.intent["payload"]["storageEngine"] == "duckdb"
    assert restore_pending.intent["payload"]["plannedTargetDatabasePath"].endswith(
        "/workspace.duckdb"
    )
    restored_before_startup = [
        item
        for item in load_workspace_registry(root, main_db)["workspaces"]
        if item.get("name") == "启动恢复快照副本"
    ]
    assert len(restored_before_startup) == 1
    startup_restore_recovery = recover_pending_workspace_mutations(root, main_db)
    assert startup_restore_recovery["pending"] == 1
    assert startup_restore_recovery["recovered"] == 1
    assert startup_restore_recovery["failures"] == []
    restored_after_startup = [
        item
        for item in load_workspace_registry(root, main_db)["workspaces"]
        if item.get("name") == "启动恢复快照副本"
    ]
    assert len(restored_after_startup) == 1
    assert restored_after_startup[0]["key"] == restored_before_startup[0]["key"]
    with registered_workspace_connection(
        root,
        main_db,
        restored_after_startup[0]["key"],
        read_only=True,
    ) as (restored_registration, restored_database, connection):
        assert restored_registration["storageEngine"] == "duckdb"
        assert restored_database.name == "workspace.duckdb"
        assert connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0] == 321
    restored_settings = load_settings_state(
        root,
        main_db,
        "user-main",
        restored_after_startup[0]["key"],
    )
    assert restored_settings["overrides"]["workspace"] == {
        "domainEnhancementPackKey": "none",
        "themeKey": "L3",
    }

print("workspace snapshot durable startup recovery regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-purge-snapshot-startup-guard-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    workspace = create_workspace(root, main_db, "恢复点绑定启动保护", mode="blank")
    _, workspace_db = resolve_workspace_storage_path(root, main_db, workspace["key"])
    recovery_snapshot = create_workspace_snapshot(
        root,
        main_db,
        "user-main",
        workspace["key"],
        label="永久删除前恢复点",
        reason="before-workspace-delete",
        request_key="purge-startup-guard:snapshot:before-workspace-delete",
        actor="regression-owner",
        role="owner",
        source="frontend",
    )
    set_workspace_status(root, main_db, workspace["key"], "archived")
    try:
        delete_workspace(
            root,
            main_db,
            workspace["key"],
            expected_user_workspace_key="user-main",
            request_key="purge-startup-guard",
            actor="regression-owner",
            role="owner",
            source="frontend",
            recovery_snapshot=recovery_snapshot,
            confirmation_name=workspace["name"],
            before_mutation=lambda: (_ for _ in ()).throw(SystemExit("regression: crash before purge")),
        )
    except SystemExit as error:
        assert "crash before purge" in str(error)
    else:
        raise AssertionError("workspace purge should leave a pending durable intent")
    snapshot_database = (
        root / "workspaces" / ".snapshots" / "user-main" / workspace["key"]
        / recovery_snapshot["snapshotKey"] / "workspace.duckdb"
    )
    original_snapshot_bytes = snapshot_database.read_bytes()
    with snapshot_database.open("ab") as stream:
        stream.write(b"tampered-before-startup-reconcile")
    startup_guard = recover_pending_workspace_mutations(root, main_db)
    assert startup_guard["pending"] == 1
    assert startup_guard["recovered"] == 0
    assert startup_guard["failures"] and startup_guard["failures"][0]["action"] == "workspace.purge"
    assert workspace_db.is_file()
    assert any(
        item.get("key") == workspace["key"]
        for item in load_workspace_registry(root, main_db)["workspaces"]
    )

    snapshot_database.write_bytes(original_snapshot_bytes)
    creation_intent = next(
        intent
        for intent in list_workspace_mutation_intents(
            root, statuses={"success"}, user_workspace_key="user-main", workspace_key=workspace["key"],
        )
        if intent["action"] == "workspace.snapshot.create"
        and intent["payload"].get("snapshotKey") == recovery_snapshot["snapshotKey"]
    )
    original_receipt = creation_intent["result"]
    workspace_registry_module._finalize_workspace_mutation_intent(
        root,
        creation_intent["intentKey"],
        status="success",
        result={**original_receipt, "manifestSha256": "0" * 64},
    )
    untrusted_ledger_recovery = recover_pending_workspace_mutations(root, main_db)
    assert untrusted_ledger_recovery["recovered"] == 0
    assert "恢复点不再可信" in untrusted_ledger_recovery["failures"][0]["error"]
    assert workspace_db.is_file()
    workspace_registry_module._finalize_workspace_mutation_intent(
        root, creation_intent["intentKey"], status="success", result=original_receipt,
    )
    trusted_recovery = recover_pending_workspace_mutations(root, main_db)
    assert trusted_recovery["recovered"] == 1 and trusted_recovery["failures"] == []
    assert not workspace_db.exists()

print("workspace purge recovery-point startup validation regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-compensation-failure-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    load_workspace_registry(root, main_db)
    original_initializer = settings_registry.initialize_workspace_settings
    original_registry_writer = workspace_registry_module._write_registry
    registry_write_count = [0]

    def fail_registry_rollback(project_root, payload):
        registry_write_count[0] += 1
        if registry_write_count[0] == 2:
            raise RuntimeError("injected registry compensation failure")
        return original_registry_writer(project_root, payload)

    settings_registry.initialize_workspace_settings = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        RuntimeError("injected post-registry setting failure")
    )
    workspace_registry_module._write_registry = fail_registry_rollback
    try:
        repair_error = expect_typed_error(
            lambda: create_workspace(
                root,
                main_db,
                "补偿失败沙盒",
                mode="blank",
                request_key="workspace-compensation-failure-1",
                actor="regression-owner",
            ),
            WorkspaceMutationRepairRequired,
        )
        assert "registry rollback" in str(repair_error)
    finally:
        workspace_registry_module._write_registry = original_registry_writer
        settings_registry.initialize_workspace_settings = original_initializer
    repair_intent = next(
        item for item in list_workspace_mutation_intents(root, statuses={"pending_repair"})
        if item["requestKey"] == "workspace-compensation-failure-1"
    )
    assert repair_intent["error"]["type"] == "WorkspaceMutationRepairRequired"
    assert repair_intent["sideEffectsStarted"] is True

print("workspace incomplete compensation pending-repair regression passed")

with tempfile.TemporaryDirectory(prefix="abcd-workspace-credential-migration-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    create_default_business_database(root)
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", b"legacy-secret", salt, 310_000).hex()
    registry_dir = root / "workspaces"
    registry_dir.mkdir(exist_ok=True)
    (registry_dir / "registry.json").write_text(
        json.dumps({
            "schemaVersion": 2,
            "defaultUserWorkspaceKey": "user-main",
            "userWorkspaces": [{
                "key": "user-main",
                "name": "迁移测试",
                "status": "active",
                "primaryWorkspaceKey": "main",
                "passwordHash": digest,
                "passwordSalt": salt.hex(),
                "passwordIterations": 310_000,
                "passwordUpdatedAt": "2026-07-12T00:00:00",
                "createdAt": "2026-07-12T00:00:00",
                "updatedAt": "2026-07-12T00:00:00",
            }],
            "workspaces": [{
                "key": "main",
                "name": "正式环境",
                "type": "primary",
                "userWorkspaceKey": "user-main",
                "status": "active",
                "databasePath": "workspaces/user-main/main/workspace.duckdb",
                "storageEngine": "duckdb",
                "createdAt": "2026-07-12T00:00:00",
                "updatedAt": "2026-07-12T00:00:00",
                "archivedAt": None,
            }],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    assert not credential_database_path(root).exists()
    settings = load_workspace_settings_state(root, main_db, "user-main", "main")
    assert settings["context"] == {
        "userWorkspaceKey": "user-main",
        "userWorkspaceName": "迁移测试",
        "workspaceKey": "main",
        "workspaceName": "正式环境",
    }
    migrated = json.loads((registry_dir / "registry.json").read_text(encoding="utf-8"))
    assert migrated["schemaVersion"] == workspace_registry_module.REGISTRY_SCHEMA_VERSION
    assert migrated["userWorkspaces"][0]["defaultWorkspaceKey"] == "main"
    assert "primaryWorkspaceKey" not in migrated["userWorkspaces"][0]
    assert migrated["workspaces"][0]["type"] == "workspace"
    assert "passwordHash" not in migrated["userWorkspaces"][0]
    assert verify_user_workspace_password(root, main_db, "user-main", "legacy-secret") is True
    with closing(sqlite3.connect(registry_dir / "workspace_registry.sqlite")) as connection:
        assert connection.execute("SELECT COUNT(*) FROM user_workspace_credentials").fetchone()[0] == 1

print("workspace credential SQL migration regression passed")

project_root = Path(__file__).resolve().parents[1]
fixture_temp_root = project_root / "tmp"
fixture_temp_root.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix="abcd-blank-workspace-", dir=fixture_temp_root) as temporary:
    root = Path(temporary)
    copied_main = root / "financial_reports.sqlite"
    copied_main.touch()
    create_regression_database(
        root / "workspaces" / DEFAULT_USER_WORKSPACE_KEY / DEFAULT_WORKSPACE_KEY / "workspace.duckdb",
    )
    blank = create_workspace(root, copied_main, "真实结构空白沙盒", mode="blank")
    _, blank_db = resolve_workspace_storage_path(root, copied_main, blank["key"])
    with closing(open_business_database(root, blank_db, blank["key"], read_only=True)) as connection:
        inherited_business_tables = set(database_table_names(connection)) & {"资金", "订单", "售后单", "业务数据"}
        assert inherited_business_tables == set(), inherited_business_tables
    for command in ("status", "validate-config"):
        # Even an explicit --db path consults the registry for its password gate.
        with (
            patch.object(bi_cli_module, "ROOT", root),
            patch.object(bi_cli_module, "DB_PATH", copied_main),
            patch.object(sys, "argv", ["bi_cli.py", "--db", str(blank_db), "--json", command]),
            redirect_stdout(io.StringIO()) as output,
        ):
            bi_cli_module.main()
        payload = json.loads(output.getvalue())
        assert payload["ok"] is True, (command, payload)

print("blank workspace application schema regression passed")

with temporary_business_connection("legacy-talent") as legacy_talent_connection:
    legacy_talent_connection.execute(
        '''CREATE TABLE "达人映射" (
            "达人ID" TEXT,
            "达人昵称" TEXT NOT NULL DEFAULT '',
            "创建时间" TEXT NOT NULL DEFAULT '',
            "更新时间" TEXT NOT NULL DEFAULT ''
        )'''
    )
    legacy_talent_connection.execute(
        "INSERT INTO \"达人映射\" VALUES ('duplicate', '旧值', '', '2026-01-01')"
    )
    legacy_talent_connection.execute(
        "INSERT INTO \"达人映射\" VALUES ('duplicate', '新值', '', '2026-02-01')"
    )
    expect_error(lambda: ensure_talent_map_sync_columns(legacy_talent_connection), "唯一约束")
    assert legacy_talent_connection.execute('SELECT COUNT(*) FROM "达人映射"').fetchone()[0] == 2

print("talent map unique-key guard regression passed")

with temporary_business_connection("talent-relationship-sync") as connection:
    for statement in (
        '''CREATE TABLE "应用导航" (
            "id" INTEGER PRIMARY KEY,
            "模块名称" TEXT,
            "模块类型" TEXT,
            "数据表键" TEXT,
            "排序" INTEGER
        )''',
        '''CREATE TABLE "content_source" (
            "id" INTEGER PRIMARY KEY,
            "创作者编号" TEXT,
            "达人昵称" TEXT,
            "视频账号" TEXT,
            "更新时间" TEXT
        )''',
        '''CREATE TABLE "settlement_source" (
            "id" INTEGER PRIMARY KEY,
            "结算对象" TEXT
        )''',
        '''CREATE TABLE "达人映射" (
            "达人ID" TEXT PRIMARY KEY,
            "达人昵称" TEXT NOT NULL DEFAULT '',
            "创建时间" TEXT NOT NULL DEFAULT '',
            "更新时间" TEXT NOT NULL DEFAULT ''
        )''',
        "INSERT INTO \"应用导航\" VALUES (1, '内容明细', 'table', 'content_source', 1)",
        "INSERT INTO \"应用导航\" VALUES (2, '结算明细', 'table', 'settlement_source', 2)",
        "INSERT INTO \"content_source\" VALUES (1, 'creator-a', '旧昵称', 'video-old', '2026-01-01')",
        "INSERT INTO \"content_source\" VALUES (2, 'creator-a', '新昵称', 'video-a', '2026-02-01')",
        "INSERT INTO \"content_source\" VALUES (3, 'creator-b', '达人乙', 'video-b', '2026-01-02')",
        "INSERT INTO \"content_source\" VALUES (4, '', '忽略空键', 'ignored-video', '2026-01-03')",
        "INSERT INTO \"settlement_source\" VALUES (1, 'creator-c')",
    ):
        connection.execute(statement)
    ensure_relationship_table(connection)
    ensure_talent_map_sync_columns(connection)
    columns = set(database_table_columns(connection, "达人映射"))
    assert "视频账号" in columns, columns
    assert "订单行数" not in columns and "资金行数" not in columns, columns
    relationship_rows = [
        (
            "rel-content-talent",
            "内容明细 - 达人映射",
            "content_source",
            "达人映射",
            json.dumps([{"leftField": "创作者编号", "rightField": "达人ID"}], ensure_ascii=False),
            json.dumps({
                "talentSync": {
                    "fieldBindings": [{"targetField": "视频账号", "sourceField": "视频账号"}],
                },
            }, ensure_ascii=False),
            "left",
            1,
            1,
            "2026-07-15T00:00:00",
            "2026-07-15T00:00:00",
        ),
        (
            "rel-settlement-talent",
            "结算明细 - 达人映射",
            "settlement_source",
            "达人映射",
            json.dumps([{"leftField": "结算对象", "rightField": "达人ID"}], ensure_ascii=False),
            "{}",
            "left",
            1,
            2,
            "2026-07-15T00:00:00",
            "2026-07-15T00:00:00",
        ),
    ]
    connection.executemany(
        """
        INSERT INTO "数据源关系" (
            "关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON",
            "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间"
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        relationship_rows,
    )
    sources = find_talent_sources_for_sync(connection)
    assert [(item["tableKey"], item["talentIdField"]) for item in sources] == [
        ("content_source", "创作者编号"),
        ("settlement_source", "结算对象"),
    ], sources
    synced = sync_talent_sources(connection, sources, "2026-07-15T01:00:00")
    by_id = {str(row["达人ID"]): row for row in synced["talentMap"]}
    assert set(by_id) == {"creator-a", "creator-b", "creator-c"}, by_id
    assert by_id["creator-a"]["达人昵称"] == "新昵称", by_id["creator-a"]
    assert by_id["creator-a"]["视频账号"] == "video-a", by_id["creator-a"]
    assert by_id["creator-b"]["达人昵称"] == "达人乙", by_id["creator-b"]
    assert by_id["creator-b"]["视频账号"] == "video-b", by_id["creator-b"]
    assert by_id["creator-c"]["达人昵称"] == "", by_id["creator-c"]
    assert synced["syncSummary"]["insertedTalentIds"] == 3, synced["syncSummary"]
    connection.execute('UPDATE "达人映射" SET "达人昵称" = ? WHERE "达人ID" = ?', ("人工昵称", "creator-a"))
    connection.execute('UPDATE "达人映射" SET "视频账号" = ? WHERE "达人ID" = ?', ("manual-video", "creator-a"))
    connection.execute('UPDATE "content_source" SET "达人昵称" = ?, "视频账号" = ? WHERE "创作者编号" = ?', ("来源新值", "source-video", "creator-a"))
    resynced = sync_talent_sources(connection, sources, "2026-07-15T02:00:00")
    preserved = next(row for row in resynced["talentMap"] if row["达人ID"] == "creator-a")
    assert preserved["达人昵称"] == "人工昵称", preserved
    assert preserved["视频账号"] == "manual-video", preserved
    assert {(item["field"], item["existingValue"], item["incomingValue"]) for item in resynced["conflicts"] if item["talentId"] == "creator-a"} == {
        ("达人昵称", "人工昵称", "来源新值"),
        ("视频账号", "manual-video", "source-video"),
    }, resynced["conflicts"]
    for conflict in resynced["conflicts"]:
        assert load_talent_conflict_source_snapshot(connection, conflict) == (
            conflict["incomingValue"], conflict["sourceTime"],
        )

print("talent plugin relationship sync regression passed")

tmp_root = Path(__file__).resolve().parents[1] / "tmp"
tmp_root.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix="talent-conflict-scope-", dir=tmp_root) as temporary:
    scope_db = Path(temporary) / "scope.duckdb"
    # Registered workspace connections are fail-closed and must never create a
    # missing database as a side effect.  Materialize this isolated fixture
    # explicitly before routing the conflict store through dashboard_server.
    CONTROLLED_DUCKDB.connect(str(scope_db)).close()
    previous_scope_db = dashboard_server.DB_PATH
    dashboard_server.DB_PATH = scope_db
    scope_descriptor_token = dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.set(
        WorkspaceStorageDescriptor("duckdb", scope_db, "token-user-a", "token-workspace-a")
    )
    scope_user_token = ACTIVE_USER_WORKSPACE_KEY.set("token-user-a")
    scope_workspace_token = ACTIVE_WORKSPACE_KEY.set("token-workspace-a")
    try:
        scope_state = register_talent_sync_conflicts([{"talentId": "scope-test"}])
        for user_key, workspace_key in (
            ("token-user-b", "token-workspace-a"),
            ("token-user-a", "token-workspace-b"),
            ("token-user-b", "token-workspace-b"),
        ):
            foreign_user_token = ACTIVE_USER_WORKSPACE_KEY.set(user_key)
            foreign_workspace_token = ACTIVE_WORKSPACE_KEY.set(workspace_key)
            try:
                expect_typed_error(lambda: take_talent_sync_conflicts(scope_state["conflictToken"]), PermissionError)
            finally:
                ACTIVE_WORKSPACE_KEY.reset(foreign_workspace_token)
                ACTIVE_USER_WORKSPACE_KEY.reset(foreign_user_token)
        sync = dashboard_server.active_talent_sync()
        with dashboard_server.open_connection() as connection:
            sync.reserve_conflicts(connection, scope_state["conflictToken"])
            expect_error(lambda: sync.reserve_conflicts(connection, scope_state["conflictToken"]), "正在处理")
            connection.rollback()
        assert take_talent_sync_conflicts(scope_state["conflictToken"])[0]["talentId"] == "scope-test"
        with patch.object(talent_sync_service, "time", SimpleNamespace(time=lambda: 0)):
            expired = register_talent_sync_conflicts([{"talentId": "expired"}])
        expect_error(lambda: take_talent_sync_conflicts(expired["conflictToken"]), "已过期")
        invalidated_state = register_talent_sync_conflicts([{"talentId": "obsolete"}])
        register_talent_sync_conflicts([])
        expect_error(lambda: take_talent_sync_conflicts(invalidated_state["conflictToken"]), "已过期")
    finally:
        ACTIVE_WORKSPACE_KEY.reset(scope_workspace_token)
        ACTIVE_USER_WORKSPACE_KEY.reset(scope_user_token)
        dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.reset(scope_descriptor_token)
        dashboard_server.DB_PATH = previous_scope_db

print("talent conflict token scope regression passed")

with temporary_business_connection("talent-manual-edit") as edit_connection:
    ensure_talent_map_table(edit_connection)
    edit_connection.execute(
        'INSERT INTO "达人映射" ("达人ID", "达人昵称", "视频账号", "创建时间", "更新时间") VALUES (?, ?, ?, ?, ?)',
        ("manual", "original", "keep video", "created", "initial"),
    )
    fields = normalize_talent_map_edit({"达人昵称": None, "irrelevant": "ignored"})
    assert fields == {"达人昵称": "None"}
    assert persist_talent_map_edit(edit_connection, "manual", fields, "one") == 1
    row = load_talent_map_row(edit_connection, "manual")
    assert (row["达人昵称"], row["视频账号"], row["更新时间"]) == ("None", "keep video", "one")
    edits = [("manual", normalize_talent_map_edit({"视频账号": "   "})), ("absent", fields)]
    assert persist_talent_map_edits(edit_connection, edits, "two") == len(edits)
    row = load_talent_map_rows(edit_connection)[0]
    assert (row["达人昵称"], row["视频账号"], row["更新时间"]) == ("None", "", "two")


with tempfile.TemporaryDirectory(prefix="douyin-bridge-scope-", dir=tmp_root) as temporary:
    scope_root = Path(temporary)
    workspace_a_db = scope_root / "workspace-a.duckdb"
    workspace_b_db = scope_root / "workspace-b.duckdb"
    CONTROLLED_DUCKDB.connect(str(workspace_a_db)).close()
    CONTROLLED_DUCKDB.connect(str(workspace_b_db)).close()
    scope_a = douyin_bridge.douyin_bridge_scope_key("bridge-user-a", "bridge-workspace-a")
    scope_b = douyin_bridge.douyin_bridge_scope_key("bridge-user-b", "bridge-workspace-b")
    assert scope_a != scope_b
    assert scope_a == douyin_bridge.douyin_bridge_scope_key("bridge-user-a", "bridge-workspace-a")

    previous_root = dashboard_server.ROOT
    previous_open_connection = dashboard_server.open_connection
    previous_request_bridge = douyin_bridge.request_douyin_bridge
    previous_bridge_root = douyin_bridge.ROOT
    dashboard_server.ROOT = douyin_bridge.ROOT = scope_root
    douyin_bridge.DOUYIN_BRIDGE_TOKENS.clear()
    token_a = douyin_bridge.douyin_bridge_instance_token(scope_a)
    token_b = douyin_bridge.douyin_bridge_instance_token(scope_b)
    assert token_a != token_b and len(token_a) >= 32 and len(token_b) >= 32

    def scoped_bridge_connection():
        workspace_key = str(ACTIVE_WORKSPACE_KEY.get() or "")
        user_workspace_key = str(ACTIVE_USER_WORKSPACE_KEY.get() or "")
        target = workspace_a_db if workspace_key == "bridge-workspace-a" else workspace_b_db
        return closing(open_business_database(
            scope_root,
            target,
            workspace_key,
            user_workspace_key=user_workspace_key,
        ))

    handler = object.__new__(dashboard_server.DashboardHandler)
    status_from_a = {
        "workspaceScope": scope_a,
        "authenticated": True,
        "cookie": "sessionid=workspace-a-only",
    }
    dashboard_server.open_connection = scoped_bridge_connection
    user_a_token = ACTIVE_USER_WORKSPACE_KEY.set("bridge-user-a")
    workspace_a_token = ACTIVE_WORKSPACE_KEY.set("bridge-workspace-a")
    try:
        douyin_bridge.require_douyin_bridge_scope(status_from_a, dashboard_server.active_douyin_bridge_scope())
        dashboard_server.DashboardHandler.persist_bridge_cookie_if_authenticated(handler, status_from_a)
    finally:
        ACTIVE_WORKSPACE_KEY.reset(workspace_a_token)
        ACTIVE_USER_WORKSPACE_KEY.reset(user_a_token)

    user_b_token = ACTIVE_USER_WORKSPACE_KEY.set("bridge-user-b")
    workspace_b_token = ACTIVE_WORKSPACE_KEY.set("bridge-workspace-b")
    try:
        try:
            dashboard_server.DashboardHandler.persist_bridge_cookie_if_authenticated(handler, status_from_a)
        except PermissionError:
            pass
        else:
            raise AssertionError("workspace B must reject workspace A's bridge cookie")

        douyin_bridge.request_douyin_bridge = lambda *_args, **_kwargs: {
            "workspaceScope": scope_a,
            "qrDataUrl": "",
            "loginState": {},
        }
        try:
            douyin_bridge.ensure_douyin_bridge_process(dashboard_server.active_douyin_bridge_scope())
        except PermissionError:
            pass
        else:
            raise AssertionError("workspace B must reject workspace A's running bridge")
    finally:
        ACTIVE_WORKSPACE_KEY.reset(workspace_b_token)
        ACTIVE_USER_WORKSPACE_KEY.reset(user_b_token)
        douyin_bridge.request_douyin_bridge = previous_request_bridge
        dashboard_server.open_connection = previous_open_connection
        dashboard_server.ROOT = previous_root
        douyin_bridge.ROOT = previous_bridge_root
        douyin_bridge.DOUYIN_BRIDGE_TOKENS.clear()

    # 模拟 CLI 请求，不启动登录浏览器。与正在处理另一工作区的 Web 上下文相互独立。
    cli_workspace = {
        "userWorkspaceKey": "bridge-user-a", "key": "bridge-workspace-a",
        "databasePath": str(workspace_a_db), "storageEngine": "duckdb",
    }
    cli_args = SimpleNamespace(
        workspace_info=cli_workspace, db=workspace_a_db, json=True, status=True,
        phone="", sms_code="", show_qr=False,
    )
    server_db = dashboard_server.DB_PATH
    output = io.StringIO()
    with (
        patch.object(bi_cli_module, "ROOT", scope_root),
        patch.object(bi_cli_module, "load_workspace_registry", return_value={"workspaces": [cli_workspace]}),
        patch.object(douyin_bridge, "request_douyin_bridge", return_value=status_from_a) as request_bridge,
        redirect_stdout(output),
    ):
        user_token = ACTIVE_USER_WORKSPACE_KEY.set("bridge-user-b")
        sandbox_token = ACTIVE_WORKSPACE_KEY.set("bridge-workspace-b")
        try:
            bi_cli_module.command_douyin_auth(cli_args)
            request_bridge.assert_called_once_with("/status", scope_key=scope_a)
            assert json.loads(output.getvalue())["douyinAuth"]["enabled"]
            assert "workspace-a-only" not in output.getvalue()
            assert dashboard_server.DB_PATH == server_db and dashboard_server.active_douyin_bridge_scope() == scope_b
            cli_args.workspace_info = {"userWorkspaceKey": "bridge-user-b", "key": "bridge-workspace-b"}
            try:
                bi_cli_module.command_douyin_auth(cli_args)
            except bi_cli_module.CliError:
                pass
            else:
                raise AssertionError("CLI must reject a mismatched database before contacting the bridge")
            assert request_bridge.call_count == 1
            cli_args.db = workspace_b_db
            cli_args.workspace_info = None
            try:
                bi_cli_module.command_douyin_auth(cli_args)
            except PermissionError:
                pass
            else:
                raise AssertionError("A local copy must reject another workspace's bridge response")
            local_scope = douyin_bridge.douyin_bridge_scope_key("local-db", bi_cli_module.cli_local_database_key(workspace_b_db))
            request_bridge.assert_called_with("/status", scope_key=local_scope)
        finally:
            ACTIVE_WORKSPACE_KEY.reset(sandbox_token)
            ACTIVE_USER_WORKSPACE_KEY.reset(user_token)

    with closing(open_business_database(
        scope_root,
        workspace_a_db,
        "bridge-workspace-a",
        user_workspace_key="bridge-user-a",
        read_only=True,
    )) as connection:
        stored_a = connection.execute(
            f'SELECT "凭据JSON" FROM "{LOCAL_SECRET_TABLE}" WHERE "凭据键" = ?',
            (dashboard_server.DOUYIN_AUTH_KEY,),
        ).fetchone()
        assert stored_a and "workspace-a-only" in stored_a[0]
    with closing(open_business_database(
        scope_root,
        workspace_b_db,
        "bridge-workspace-b",
        user_workspace_key="bridge-user-b",
        read_only=True,
    )) as connection:
        assert LOCAL_SECRET_TABLE not in database_table_names(connection)

print("douyin bridge workspace scope regression passed")

with tempfile.TemporaryDirectory(prefix="talent-table-sync-transaction-", dir=tmp_root) as temporary:
    from unittest.mock import patch

    from connector_sync import CONNECTOR_TABLE, ensure_connector_table
    from dashboard_schema import ensure_dashboard_tables
    from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE

    sync_db = Path(temporary) / "sync.duckdb"
    CONTROLLED_DUCKDB.connect(str(sync_db)).close()

    def open_sync_database(*, read_only: bool = False):
        return open_business_database(
            Path(__file__).resolve().parents[1],
            sync_db,
            "main",
            read_only=read_only,
        )

    with closing(open_sync_database()) as connection:
        for statement in (
            '''CREATE TABLE "应用导航" (
                "id" BIGINT,
                "模块键" TEXT NOT NULL UNIQUE,
                "模块名称" TEXT NOT NULL,
                "模块类型" TEXT NOT NULL,
                "数据表键" TEXT NOT NULL,
                "排序" INTEGER NOT NULL DEFAULT 0
            )''',
            '''CREATE TABLE "source_data" (
                "id" INTEGER PRIMARY KEY,
                "达人ID" TEXT,
                "达人昵称" TEXT,
                "视频账号" TEXT,
                "更新时间" TEXT
            )''',
            '''INSERT INTO "应用导航" ("模块键", "模块名称", "模块类型", "数据表键", "排序")
               VALUES ('source-module', '达人账号', 'table', 'source_data', 1)''',
            "INSERT INTO \"source_data\" VALUES (1, 'creator-sync', '同步达人', 'fixture-video', '2026-07-17T01:00:00')",
        ):
            connection.execute(statement)
        connection.execute('CREATE TABLE "source_catalog_empty" ("id" INTEGER PRIMARY KEY, "达人ID" TEXT)')
        connection.execute(
            'INSERT INTO "应用导航" ("模块键", "模块名称", "模块类型", "数据表键", "排序") '
            "VALUES ('source-catalog-module', '其他达人来源', 'table', 'source_catalog_empty', 2)"
        )
        ensure_dashboard_tables(connection)
        ensure_connector_table(connection)
        ensure_talent_map_table(connection)
        ensure_relationship_table(connection)
        insert_test_relationship(
            connection,
            "rel-source-talent",
            "source_data",
            "达人映射",
            "达人ID",
            "达人ID",
            1,
        )
        insert_test_relationship(
            connection, "rel-catalog-empty", "source_catalog_empty", "达人映射", "达人ID", "达人ID", 2,
        )
        connection.execute(
            'UPDATE "数据源关系" SET "关系作用域JSON" = ? WHERE "关系键" = ?',
            (
                json.dumps({"talentSync": {"fieldBindings": [{"targetField": "视频账号", "sourceField": "视频账号"}]}}, ensure_ascii=False),
                "rel-source-talent",
            ),
        )
        connection.commit()

    previous_db_path = dashboard_server.DB_PATH
    dashboard_server.DB_PATH = sync_db
    sync_descriptor_token = dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.set(
        WorkspaceStorageDescriptor("duckdb", sync_db, "user-main", "main")
    )
    try:
        def sync_with_fake_handler(request_key: str) -> dict:
            captured: dict = {}
            handler = object.__new__(dashboard_server.DashboardHandler)
            handler.headers = {}
            handler.read_json_body = lambda: {"talentMap": [], "requestKey": request_key}
            handler.request_actor = lambda: "regression"
            handler.request_role = lambda: "owner"
            handler.send_json = lambda payload, status=200: captured.update({"payload": payload, "status": status})
            dashboard_server.DashboardHandler.sync_table_talent_map(handler)
            return captured

        with patch.object(talent_sync_service, "build_source_cleanup_candidates", side_effect=RuntimeError("cleanup failed")):
            cleanup_failed = sync_with_fake_handler("sync-cleanup-failure")
        assert cleanup_failed["status"] == 500
        assert cleanup_failed["payload"]["code"] == "TALENT_SYNC_TRANSACTION_FAILED"
        with closing(open_sync_database(read_only=True)) as connection:
            assert connection.execute('SELECT 1 FROM "达人映射" WHERE "达人ID" = ?', ("creator-sync",)).fetchone() is None
            table_names = set(database_table_names(connection))
            assert "导入任务日志" not in table_names
            assert "操作审计" not in table_names

        with patch.object(WorkspaceDatabaseConnection, "execute", autospec=True,
                          side_effect=WorkspaceDatabaseConnection.execute) as executed:
            synced = sync_with_fake_handler("sync-success")
        assert synced["status"] == 200, synced
        for catalog in (DASHBOARD_WIDGET_TABLE, DASHBOARD_CONFIG_TABLE, CONNECTOR_TABLE):
            reads = [call for call in executed.call_args_list if '"配置JSON"' in call.args[1]
                     and call.args[1].endswith(f'FROM "{catalog}"')]
            assert len(reads) == 1, (catalog, len(reads))
        initial_candidates = {item["tableKey"]: item for item in synced["payload"]["sourceCleanupCandidates"]}
        assert set(initial_candidates) == {"source_data", "source_catalog_empty"}, initial_candidates
        original_catalog_candidate = initial_candidates["source_catalog_empty"]
        assert original_catalog_candidate["allowed"] is True, original_catalog_candidate
        assert synced["payload"]["syncReceipt"]["jobType"] == "talent-map-table-sync"
        assert synced["payload"]["syncReceipt"]["insertedRows"] == 1
        fill_count_fields = ("filledBlankNicknames", "filledBlankVideoAccounts")
        assert tuple(synced["payload"]["syncSummary"][key] for key in fill_count_fields) == (1, 1)
        assert synced["payload"]["syncReceipt"]["updatedRows"] == 2
        with closing(open_sync_database()) as connection:
            assert connection.execute(
                'SELECT "达人昵称" FROM "达人映射" WHERE "达人ID" = ?',
                ("creator-sync",),
            ).fetchone()[0] == "同步达人"
            assert connection.execute(
                'SELECT COUNT(*) FROM "导入任务日志" WHERE "任务类型" = ? AND "任务键" = ?',
                ("talent-map-table-sync", synced["payload"]["syncReceipt"]["jobKey"]),
            ).fetchone()[0] == 1
            assert connection.execute(
                'SELECT COUNT(*) FROM "操作审计" WHERE "动作" = ? AND "对象键" = ?',
                ("sync-table", "达人映射"),
            ).fetchone()[0] == 1
            sync_audit_details = json.loads(connection.execute(
                'SELECT "详情JSON" FROM "操作审计" WHERE "动作" = ? AND "对象键" = ?',
                ("sync-table", "达人映射"),
            ).fetchone()[0])
            assert sync_audit_details["jobKey"] == synced["payload"]["syncReceipt"]["jobKey"]
            for candidate in initial_candidates.values():
                plan = build_source_cleanup_plan(connection, candidate["moduleKey"])
                assert plan["planDigest"] == candidate["planDigest"]
            connection.execute(
                f'INSERT INTO "{DASHBOARD_CONFIG_TABLE}" ("配置键", "配置JSON", "创建时间", "更新时间") '
                "VALUES ('new-reference', ?, '', '')", (json.dumps({"sourceKey": "source_catalog_empty"}),),
            )
            connection.execute(
                'INSERT INTO "source_data" ("id", "达人ID", "达人昵称", "更新时间") VALUES (2, ?, ?, ?)',
                ("creator-rollback", "回滚达人", "2026-07-17T02:00:00"),
            )
            connection.commit()

        replayed = sync_with_fake_handler("sync-success")
        assert replayed["status"] == 200, replayed
        assert replayed["payload"]["audit"]["replayed"] is True
        assert tuple(replayed["payload"]["syncSummary"][key] for key in fill_count_fields) == (1, 1)
        replayed_catalog_candidate = next(item for item in replayed["payload"]["sourceCleanupCandidates"]
                                          if item["tableKey"] == "source_catalog_empty")
        assert replayed_catalog_candidate["allowed"] is False, replayed_catalog_candidate
        assert replayed_catalog_candidate["blockers"] == [
            {"type": "dashboardConfigs", "label": "看板配置", "detail": "new-reference"},
        ]
        with closing(open_sync_database(read_only=True)) as connection:
            refreshed_plan = build_source_cleanup_plan(connection, replayed_catalog_candidate["moduleKey"])
            assert replayed_catalog_candidate["planDigest"] == refreshed_plan["planDigest"]
            assert refreshed_plan["planDigest"] != original_catalog_candidate["planDigest"]
            assert connection.execute('SELECT COUNT(*) FROM "导入任务日志"').fetchone()[0] == 1
            assert connection.execute('SELECT COUNT(*) FROM "操作审计"').fetchone()[0] == 1
        original_insert_audit_event = product_hardening_module._insert_audit_event
        product_hardening_module._insert_audit_event = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("audit failed")
        )
        try:
            audit_failed = sync_with_fake_handler("sync-audit-failure")
        finally:
            product_hardening_module._insert_audit_event = original_insert_audit_event
        assert audit_failed["status"] == 500
        assert audit_failed["payload"]["code"] == "TALENT_SYNC_TRANSACTION_FAILED"
        with closing(open_sync_database()) as connection:
            assert connection.execute('SELECT 1 FROM "达人映射" WHERE "达人ID" = ?', ("creator-rollback",)).fetchone() is None
            assert connection.execute('SELECT COUNT(*) FROM "导入任务日志"').fetchone()[0] == 1
            assert connection.execute('SELECT COUNT(*) FROM "操作审计"').fetchone()[0] == 1
            connection.execute('UPDATE "达人映射" SET "达人昵称" = ? WHERE "达人ID" = ?', ("人工昵称", "creator-sync"))
            connection.execute('UPDATE "source_data" SET "达人昵称" = ? WHERE "达人ID" = ?', ("来源新昵称", "creator-sync"))
            connection.commit()

        conflicted = sync_with_fake_handler("sync-conflict-persistence")
        assert conflicted["status"] == 200, conflicted
        assert conflicted["payload"]["requiresConflictResolution"] is True
        assert conflicted["payload"]["conflicts"][0]["existingValue"] == "人工昵称"
        conflict_token = conflicted["payload"]["conflictToken"]
        replayed_conflict = sync_with_fake_handler("sync-conflict-persistence")["payload"]
        assert replayed_conflict["audit"]["replayed"] is True
        for key in ("conflicts", "conflictToken", "requiresConflictResolution", "sourceCleanupCandidates"):
            assert replayed_conflict[key] == conflicted["payload"][key]
        with closing(open_sync_database(read_only=True)) as connection:
            receipt_details = json.loads(connection.execute(
                'SELECT "结果JSON" FROM "导入任务日志" WHERE "任务键" = ?',
                (conflicted["payload"]["syncReceipt"]["jobKey"],),
            ).fetchone()[0])
            assert receipt_details["conflictToken"] == conflict_token
            assert receipt_details["conflictItems"] == conflicted["payload"]["conflicts"]
            assert receipt_details["sourceCleanupSnapshots"]
            assert connection.execute(
                'SELECT COUNT(*) FROM "达人同步冲突状态" WHERE "冲突令牌" = ?',
                (conflict_token,),
            ).fetchone()[0] == 1
        persisted_conflicts = take_talent_sync_conflicts(conflict_token)
        assert persisted_conflicts == conflicted["payload"]["conflicts"]

        with closing(open_sync_database()) as connection:
            connection.execute('DELETE FROM "数据源关系" WHERE "关系键" IN (?, ?)',
                               ("rel-source-talent", "rel-catalog-empty"))
            connection.commit()
            assert not find_talent_sources_for_sync(connection)
        replay_after_mapping_removal = sync_with_fake_handler("sync-success")
        assert replay_after_mapping_removal["status"] == 200, replay_after_mapping_removal
        replayed_payload = replay_after_mapping_removal["payload"]
        assert replayed_payload["audit"] == {**synced["payload"]["audit"], "replayed": True}
        original_receipt = synced["payload"]["syncReceipt"]
        replayed_receipt = replayed_payload["syncReceipt"]
        assert {key: replayed_receipt[key] for key in original_receipt} == original_receipt
        assert tuple(replayed_payload["syncSummary"][key] for key in fill_count_fields) == (1, 1)
        with closing(open_sync_database()) as connection:
            public_job = get_import_job_log(connection, original_receipt["jobKey"])
            assert public_job is not None and public_job in list_import_jobs(connection)
            assert TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL not in public_job["result"]
            raw_details = connection.execute(
                'SELECT "结果JSON" FROM "导入任务日志" WHERE "任务键" = ?', (original_receipt["jobKey"],),
            ).fetchone()[0]
            legacy_details = json.loads(raw_details)
            assert legacy_details.pop(TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL) == 1
            connection.execute(
                'UPDATE "导入任务日志" SET "结果JSON" = ? WHERE "任务键" = ?',
                (json.dumps(legacy_details, ensure_ascii=False), original_receipt["jobKey"]),
            )
            connection.commit()
        legacy_replay = sync_with_fake_handler("sync-success")
        assert legacy_replay["status"] == 200, legacy_replay
        assert legacy_replay["payload"]["audit"] == replayed_payload["audit"]
        assert tuple(legacy_replay["payload"]["syncSummary"][key] for key in fill_count_fields) == (2, 0)
        assert sync_with_fake_handler("sync-without-mapping") == {
            "status": 400,
            "payload": {"error": "请先在关联建模中配置至少一条达人映射关系"},
        }
    finally:
        dashboard_server.DB_PATH = previous_db_path
        dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.reset(sync_descriptor_token)
        gc.collect()

print("talent table sync transaction, receipt, and audit regression passed")


def append_later_import_job_logs(connection: WorkspaceDatabaseConnection) -> None:
    connection.execute(
        'INSERT INTO "导入任务日志" ("任务键", "状态", "创建时间", "更新时间") '
        "SELECT 'regression-later-' || i, 'success', '2026-07-18', '2026-07-18' FROM range(500) AS t(i)"
    )
    connection.commit()


with tempfile.TemporaryDirectory(prefix="talent-conflicts-", dir=tmp_root) as temporary:
    conflict_db = Path(temporary) / "conflicts.duckdb"
    CONTROLLED_DUCKDB.connect(str(conflict_db)).close()

    def open_conflict_database(*, read_only: bool = False):
        return open_business_database(
            Path(__file__).resolve().parents[1],
            conflict_db,
            "main",
            read_only=read_only,
        )

    with closing(open_conflict_database()) as connection:
        for statement in (
            '''CREATE TABLE "达人映射" (
                "达人ID" TEXT PRIMARY KEY,
                "达人昵称" TEXT NOT NULL DEFAULT '',
                "视频账号" TEXT NOT NULL DEFAULT '',
                "抖音昵称" TEXT NOT NULL DEFAULT '',
                "抖音同步状态" TEXT NOT NULL DEFAULT '',
                "抖音同步时间" TEXT NOT NULL DEFAULT '',
                "创建时间" TEXT NOT NULL DEFAULT '',
                "更新时间" TEXT NOT NULL DEFAULT ''
            )''',
            '''CREATE TABLE "source_data" (
                "id" INTEGER PRIMARY KEY,
                "达人ID" TEXT,
                "视频账号" TEXT,
                "更新时间" TEXT
            )''',
            "INSERT INTO \"达人映射\" (\"达人ID\", \"视频账号\") VALUES ('creator-a', 'manual-a')",
            "INSERT INTO \"达人映射\" (\"达人ID\", \"视频账号\") VALUES ('creator-b', 'manual-b')",
            "INSERT INTO \"source_data\" VALUES (1, 'creator-a', 'source-a', '2026-07-17T01:00:00')",
            "INSERT INTO \"source_data\" VALUES (2, 'creator-b', 'source-b', '2026-07-17T01:00:00')",
        ):
            connection.execute(statement)
        connection.commit()

    previous_db_path = dashboard_server.DB_PATH
    dashboard_server.DB_PATH = conflict_db
    conflict_descriptor_token = dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.set(
        WorkspaceStorageDescriptor("duckdb", conflict_db, "user-main", "main")
    )
    try:
        def resolve_token_with_fake_handler(conflict_token: str, decision: str) -> dict:
            captured: dict = {}
            handler = object.__new__(dashboard_server.DashboardHandler)
            handler.headers = {}
            handler.read_json_body = lambda: {"conflictToken": conflict_token, "decision": decision}
            handler.request_actor = lambda: "regression"
            handler.request_role = lambda: "owner"
            handler.send_json = lambda payload, status=200: captured.update({"payload": payload, "status": status})
            dashboard_server.DashboardHandler.resolve_talent_sync_conflicts(handler)
            return captured

        def resolve_with_fake_handler(conflicts: list[dict], decision: str) -> dict:
            state = register_talent_sync_conflicts(conflicts)
            return resolve_token_with_fake_handler(state["conflictToken"], decision)

        def table_conflict(talent_id: str, existing: str, incoming: str) -> dict:
            return {
                "talentId": talent_id,
                "field": "视频账号",
                "existingValue": existing,
                "incomingValue": incoming,
                "source": "table",
                "sourceTableKey": "source_data",
                "sourceTableName": "来源数据",
                "sourceTalentIdField": "达人ID",
                "sourceField": "视频账号",
                "sourceTimeField": "更新时间",
                "sourceTime": "2026-07-17T01:00:00",
            }

        # A rejected request cannot release the reservation belonging to an earlier one.
        busy_token = register_talent_sync_conflicts([table_conflict("creator-a", "manual-a", "source-a")])["conflictToken"]
        with dashboard_server.open_connection() as connection:
            dashboard_server.active_talent_sync().reserve_conflicts(connection, busy_token)
        busy = resolve_token_with_fake_handler(busy_token, "keep")
        assert busy["status"] == 409 and "正在处理" in busy["payload"]["error"], busy
        expect_error(lambda: take_talent_sync_conflicts(busy_token), "正在处理")

        kept = resolve_with_fake_handler([table_conflict("creator-a", "manual-a", "source-a")], "keep")
        assert kept["status"] == 200 and kept["payload"]["resolution"]["overwrittenCount"] == 0, kept
        assert kept["payload"]["resolutionReceipt"]["conflictRule"] == "keep"
        overwritten = resolve_with_fake_handler([table_conflict("creator-a", "manual-a", "source-a")], "overwrite")
        assert overwritten["status"] == 200 and overwritten["payload"]["resolution"]["overwrittenCount"] == 1, overwritten
        assert overwritten["payload"]["resolutionReceipt"]["overwrittenRows"] == 1

        with closing(open_conflict_database()) as connection:
            assert connection.execute('SELECT "视频账号" FROM "达人映射" WHERE "达人ID" = ?', ("creator-a",)).fetchone()[0] == "source-a"
            assert connection.execute(
                'SELECT COUNT(*) FROM "导入任务日志" WHERE "任务类型" = ?',
                ("talent-map-conflict-resolution",),
            ).fetchone()[0] == 2
            assert connection.execute(
                'SELECT COUNT(*) FROM "操作审计" WHERE "动作" = ? AND "对象键" = ?',
                ("resolve-conflicts", "达人映射"),
            ).fetchone()[0] == 2
            conflict_audit_job_keys = {
                json.loads(row[0])["jobKey"]
                for row in connection.execute(
                    'SELECT "详情JSON" FROM "操作审计" WHERE "动作" = ? AND "对象键" = ?',
                    ("resolve-conflicts", "达人映射"),
                ).fetchall()
            }
            assert conflict_audit_job_keys == {
                kept["payload"]["resolutionReceipt"]["jobKey"],
                overwritten["payload"]["resolutionReceipt"]["jobKey"],
            }
            connection.execute('UPDATE "达人映射" SET "视频账号" = ? WHERE "达人ID" = ?', ("manual-a-2", "creator-a"))
            connection.execute('UPDATE "source_data" SET "视频账号" = ?, "更新时间" = ? WHERE "达人ID" = ?', ("source-b-new", "2026-07-17T02:00:00", "creator-b"))
            connection.commit()

        retry_state = register_talent_sync_conflicts([table_conflict("creator-a", "manual-a-2", "source-a")])
        original_insert_audit_event = product_hardening_module._insert_audit_event
        product_hardening_module._insert_audit_event = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("audit failed")
        )
        try:
            audit_failed = resolve_token_with_fake_handler(retry_state["conflictToken"], "overwrite")
        finally:
            product_hardening_module._insert_audit_event = original_insert_audit_event
        assert audit_failed["status"] == 500
        assert audit_failed["payload"]["code"] == "TALENT_SYNC_RESOLUTION_FAILED"
        with closing(open_conflict_database(read_only=True)) as connection:
            assert connection.execute('SELECT "视频账号" FROM "达人映射" WHERE "达人ID" = ?', ("creator-a",)).fetchone()[0] == "manual-a-2"
            assert connection.execute('SELECT COUNT(*) FROM "导入任务日志"').fetchone()[0] == 2
            assert connection.execute('SELECT COUNT(*) FROM "操作审计"').fetchone()[0] == 2

        retried = resolve_token_with_fake_handler(retry_state["conflictToken"], "overwrite")
        assert retried["status"] == 200 and retried["payload"]["resolution"]["overwrittenCount"] == 1, retried
        with closing(open_conflict_database()) as connection:
            append_later_import_job_logs(connection)
        replayed_resolution = resolve_token_with_fake_handler(retry_state["conflictToken"], "overwrite")
        assert replayed_resolution["status"] == 200, replayed_resolution
        assert replayed_resolution["payload"]["audit"] == {**retried["payload"]["audit"], "replayed": True}
        original_receipt = retried["payload"]["resolutionReceipt"]
        replayed_receipt = replayed_resolution["payload"]["resolutionReceipt"]
        assert {key: replayed_receipt[key] for key in original_receipt} == original_receipt
        with closing(open_conflict_database()) as connection:
            assert connection.execute('SELECT "视频账号" FROM "达人映射" WHERE "达人ID" = ?', ("creator-a",)).fetchone()[0] == "source-a"
            assert connection.execute('SELECT COUNT(*) FROM "导入任务日志"').fetchone()[0] == 503
            assert connection.execute('SELECT COUNT(*) FROM "操作审计"').fetchone()[0] == 3
            connection.execute('UPDATE "达人映射" SET "视频账号" = ? WHERE "达人ID" = ?', ("manual-a-2", "creator-a"))
            connection.commit()

        stale = resolve_with_fake_handler([
            table_conflict("creator-a", "manual-a-2", "source-a"),
            table_conflict("creator-a", "manual-a", "source-a"),
            table_conflict("creator-b", "manual-b", "source-b"),
        ], "overwrite")
        assert stale["status"] == 409 and stale["payload"]["code"] == "TALENT_SYNC_CONFLICT_STALE", stale
        assert [item["stalePart"] for item in stale["payload"]["staleConflicts"]] == ["target", "source"]
        # 两条差异都通过预检，第二条条件写入失败时，第一条也必须回滚。
        duplicate = table_conflict("creator-a", "manual-a-2", "source-a")
        stale_token = register_talent_sync_conflicts([duplicate, duplicate])["conflictToken"]
        guarded = resolve_token_with_fake_handler(stale_token, "overwrite")
        assert guarded["status"] == 409 and guarded["payload"]["code"] == "TALENT_SYNC_CONFLICT_STALE", guarded
        assert guarded["payload"]["staleConflicts"] == [{**duplicate, "stalePart": "target"}]
        expired = resolve_token_with_fake_handler(stale_token, "overwrite")
        assert expired["status"] == 409 and expired["payload"]["code"] == "TALENT_SYNC_CONFLICT_EXPIRED"
        with closing(open_conflict_database(read_only=True)) as connection:
            assert connection.execute('SELECT COUNT(*) FROM "导入任务日志"').fetchone()[0] == 503
            assert connection.execute('SELECT COUNT(*) FROM "操作审计"').fetchone()[0] == 3
            assert connection.execute('SELECT "视频账号" FROM "达人映射" WHERE "达人ID" = ?', ("creator-a",)).fetchone()[0] == "manual-a-2"
            assert connection.execute('SELECT "视频账号" FROM "达人映射" WHERE "达人ID" = ?', ("creator-b",)).fetchone()[0] == "manual-b"

        with closing(open_conflict_database()) as connection:
            save_nickname = talent_sync_service.persist_douyin_nickname
            assert save_nickname(connection, "creator-a", "首次昵称", "t1") == (True, None)
            assert save_nickname(connection, "creator-a", "首次昵称", "t2") == (False, None)
            filled, earlier = save_nickname(connection, "creator-a", "最新昵称", "t3")
            assert not filled and earlier["existingValue"] == "首次昵称"
            filled, latest = save_nickname(connection, "creator-a", "最新昵称", "t4")
            assert not filled and latest == {**earlier, "sourceTime": "t4"}
            assert load_talent_conflict_source_snapshot(connection, latest) == ("最新昵称", "t4")
            connection.commit()

        with patch.object(dashboard_server, "fetch_douyin_nickname", side_effect=AssertionError("unexpected lookup")):
            stale = resolve_with_fake_handler([earlier], "overwrite")
            assert stale["status"] == 409 and stale["payload"]["staleConflicts"][0]["currentSourceTime"] == "t4"
            resolved = resolve_with_fake_handler([latest], "overwrite")
            assert resolved["status"] == 200 and resolved["payload"]["resolution"]["overwrittenCount"] == 1
        with closing(open_conflict_database(read_only=True)) as connection:
            row = load_talent_map_row(connection, "creator-a")
            assert (row["达人昵称"], row["视频账号"], row["抖音同步状态"]) == ("最新昵称", "manual-a-2", "success")

        # A replay returns an empty change set and must leave the latest pending decision alone.
        handler = object.__new__(dashboard_server.DashboardHandler)
        handler.headers = {}
        handler.read_json_body = lambda: {"talentIds": [], "requestKey": "douyin-empty-regression"}
        handler.request_actor = lambda: "regression"
        handler.request_role = lambda: "owner"
        responses = []
        handler.send_json = lambda payload, status=200: responses.append((status, payload))
        with patch.object(dashboard_server, "fetch_douyin_nickname") as lookup:
            handler.sync_douyin_talent_map()
            pending = register_talent_sync_conflicts([latest])
            handler.sync_douyin_talent_map()
            lookup.assert_not_called()
        assert [status for status, _ in responses] == [200, 200], responses
        assert [data["audit"]["replayed"] for _, data in responses] == [False, True]
        assert responses[1][1]["conflictToken"] == ""
        assert take_talent_sync_conflicts(pending["conflictToken"]) == [latest]
    finally:
        dashboard_server.DB_PATH = previous_db_path
        dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.reset(conflict_descriptor_token)
        gc.collect()

print("talent conflict resolution regression passed")

with tempfile.TemporaryDirectory(prefix="talent-import-lifecycle-", dir=tmp_root) as temporary:
    import_root = Path(temporary)
    import_file = import_root / "达人账号.xlsx"
    write_talent_workbook(import_file, [
        ["达人ID", "达人昵称", "视频账号"],
        ["creator-a", "新昵称", "video-a"],
        ["creator-b", "相同昵称", "新视频"],
        ["creator-c", "达人丙", "video-c"],
        ["creator-c", "达人丙", "video-c"],
        ["", "无效行", "ignored"],
    ])
    conflicting_file = import_root / "达人账号-文件内冲突.xlsx"
    write_talent_workbook(conflicting_file, [
        ["达人ID", "达人昵称", "视频账号"],
        ["creator-file-conflict", "文件值一", ""],
        ["creator-file-conflict", "文件值二", ""],
    ])

    with temporary_business_connection("talent-import-lifecycle") as connection:
        ensure_talent_map_table(connection)
        connection.executemany(
            '''
            INSERT INTO "达人映射" ("达人ID", "达人昵称", "视频账号", "创建时间", "更新时间")
            VALUES (?, ?, ?, '2026-07-17T10:00:00', '2026-07-17T10:00:00')
            ''',
            [
                ("creator-a", "现有昵称", ""),
                ("creator-b", "相同昵称", "现有视频"),
            ],
        )
        connection.commit()

        changes_before_preview = connection.total_changes
        rows_before_preview = load_talent_map_rows(connection)
        preview = preview_talent_map_import(
            connection,
            import_file.name,
            import_file,
            None,
            "talent-user",
            "talent-workspace",
        )
        assert connection.total_changes == changes_before_preview
        assert load_talent_map_rows(connection) == rows_before_preview
        assert preview["fieldMapping"] == {
            "talentId": "达人ID",
            "nickname": "达人昵称",
            "videoAccount": "视频账号",
        }, preview["fieldMapping"]
        assert preview["stats"] == {
            "sourceRows": 5,
            "validRows": 3,
            "invalidRows": 1,
            "uniqueTalentIds": 3,
            "newTalentIds": 1,
            "unchangedValues": 1,
            "fillEmptyValues": 1,
            "conflicts": 2,
            "fileDuplicateRows": 1,
            "fileConflicts": 0,
        }, preview["stats"]
        assert {(item["talentId"], item["field"], item["source"]) for item in preview["conflicts"]} == {
            ("creator-a", "达人昵称", "target"),
            ("creator-b", "视频账号", "target"),
        }, preview["conflicts"]

        kept = apply_talent_map_import(
            connection,
            import_file.name,
            import_file,
            preview["previewToken"],
            preview["fieldMapping"],
            "keep",
            user_workspace_key="talent-user",
            workspace_key="talent-workspace",
            actor="regression",
            role="owner",
        )
        assert {
            key: kept["importResult"][key]
            for key in ("importedRows", "insertedRows", "updatedRows", "overwrittenRows", "skippedRows", "conflicts", "decision", "beforeRows", "afterRows")
        } == {
            "importedRows": 3,
            "insertedRows": 1,
            "updatedRows": 1,
            "overwrittenRows": 0,
            "skippedRows": 1,
            "conflicts": 2,
            "decision": "keep",
            "beforeRows": 2,
            "afterRows": 3,
        }, kept["importResult"]
        assert sum(
            kept["importResult"][key]
            for key in ("insertedRows", "updatedRows", "overwrittenRows", "skippedRows")
        ) == kept["importResult"]["importedRows"]
        kept_receipt = connection.execute(
            '''
            SELECT "导入行数", "文件内重复行数", "空唯一键行数"
            FROM "导入任务日志" WHERE "任务键" = ?
            ''',
            (kept["importResult"]["jobKey"],),
        ).fetchone()
        assert tuple(kept_receipt) == (3, 1, 1), tuple(kept_receipt)
        kept_by_id = {row["达人ID"]: row for row in kept["talentMap"]}
        assert kept_by_id["creator-a"]["达人昵称"] == "现有昵称"
        assert kept_by_id["creator-a"]["视频账号"] == "video-a"
        assert kept_by_id["creator-b"]["视频账号"] == "现有视频"
        assert kept_by_id["creator-c"]["达人昵称"] == "达人丙"

        overwrite_preview = preview_talent_map_import(
            connection,
            import_file.name,
            import_file,
            preview["fieldMapping"],
            "talent-user",
            "talent-workspace",
        )
        overwritten = apply_talent_map_import(
            connection,
            import_file.name,
            import_file,
            overwrite_preview["previewToken"],
            overwrite_preview["fieldMapping"],
            "overwrite",
            user_workspace_key="talent-user",
            workspace_key="talent-workspace",
            actor="regression",
            role="owner",
        )
        assert {
            key: overwritten["importResult"][key]
            for key in ("importedRows", "insertedRows", "updatedRows", "overwrittenRows", "skippedRows")
        } == {
            "importedRows": 3,
            "insertedRows": 0,
            "updatedRows": 0,
            "overwrittenRows": 2,
            "skippedRows": 1,
        }, overwritten["importResult"]
        overwritten_by_id = {row["达人ID"]: row for row in overwritten["talentMap"]}
        assert overwritten_by_id["creator-a"]["达人昵称"] == "新昵称"
        assert overwritten_by_id["creator-b"]["视频账号"] == "新视频"

        transaction_preview = preview_talent_map_import(
            connection,
            import_file.name,
            import_file,
            None,
            "talent-user",
            "talent-workspace",
        )
        connection.execute('CREATE TABLE "talent_import_transaction_probe" ("value" TEXT)')
        connection.commit()
        connection.execute('INSERT INTO "talent_import_transaction_probe" VALUES (?)', ("caller-owned",))
        transaction_error = expect_typed_error(
            lambda: apply_talent_map_import(
                connection,
                import_file.name,
                import_file,
                transaction_preview["previewToken"],
                transaction_preview["fieldMapping"],
                "keep",
                user_workspace_key="talent-user",
                workspace_key="talent-workspace",
                actor="regression",
                role="owner",
            ),
            TalentImportTransactionActive,
        )
        assert transaction_error.code == "TALENT_IMPORT_TRANSACTION_ACTIVE"
        assert connection.in_transaction is True
        connection.rollback()
        assert connection.execute(
            'SELECT COUNT(*) FROM "talent_import_transaction_probe"'
        ).fetchone()[0] == 0
        transaction_retry = apply_talent_map_import(
            connection,
            import_file.name,
            import_file,
            transaction_preview["previewToken"],
            transaction_preview["fieldMapping"],
            "keep",
            user_workspace_key="talent-user",
            workspace_key="talent-workspace",
            actor="regression",
            role="owner",
        )
        assert transaction_retry["importResult"]["skippedRows"] == 3
        append_later_import_job_logs(connection)
        replayed_import = apply_talent_map_import(
            connection,
            import_file.name,
            import_file,
            transaction_preview["previewToken"],
            transaction_preview["fieldMapping"],
            "keep",
            user_workspace_key="talent-user",
            workspace_key="talent-workspace",
            actor="regression",
            role="owner",
        )
        assert replayed_import["importResult"] == transaction_retry["importResult"]
        assert connection.execute(
            'SELECT COUNT(*) FROM "导入任务日志" WHERE "任务键" = ?',
            (transaction_retry["importResult"]["jobKey"],),
        ).fetchone()[0] == 1
        request_conflict = expect_typed_error(
            lambda: apply_talent_map_import(
                connection,
                import_file.name,
                import_file,
                transaction_preview["previewToken"],
                transaction_preview["fieldMapping"],
                "overwrite",
                user_workspace_key="talent-user",
                workspace_key="talent-workspace",
                actor="regression",
                role="owner",
            ),
            TalentImportRequestConflict,
        )
        assert request_conflict.code == "TALENT_IMPORT_REQUEST_CONFLICT"

        connection.execute(
            'UPDATE "达人映射" SET "达人昵称" = ? WHERE "达人ID" = ?',
            ("人工保留昵称", "creator-a"),
        )
        connection.commit()
        retry_preview = preview_talent_map_import(
            connection,
            import_file.name,
            import_file,
            None,
            "talent-user",
            "talent-workspace",
        )
        abort_error = expect_typed_error(
            lambda: apply_talent_map_import(
                connection,
                import_file.name,
                import_file,
                retry_preview["previewToken"],
                retry_preview["fieldMapping"],
                "abort",
                user_workspace_key="talent-user",
                workspace_key="talent-workspace",
                actor="regression",
                role="owner",
            ),
            TalentImportConflictAborted,
        )
        assert abort_error.code == "TALENT_IMPORT_CONFLICT_ABORTED"
        retried_after_failure = apply_talent_map_import(
            connection,
            import_file.name,
            import_file,
            retry_preview["previewToken"],
            retry_preview["fieldMapping"],
            "keep",
            user_workspace_key="talent-user",
            workspace_key="talent-workspace",
            actor="regression",
            role="owner",
        )
        assert retried_after_failure["importResult"]["skippedRows"] == 3

        scope_preview = preview_talent_map_import(
            connection,
            import_file.name,
            import_file,
            None,
            "scope-user-a",
            "scope-workspace-a",
        )
        scope_error = expect_typed_error(
            lambda: take_talent_import_preview(scope_preview["previewToken"], "scope-user-b", "scope-workspace-b"),
            TalentImportPreviewScopeError,
        )
        assert scope_error.code == "TALENT_IMPORT_PREVIEW_SCOPE"
        taken_scope_preview = take_talent_import_preview(
            scope_preview["previewToken"],
            "scope-user-a",
            "scope-workspace-a",
        )
        assert taken_scope_preview["userWorkspaceKey"] == "scope-user-a"

        stale_preview = preview_talent_map_import(
            connection,
            import_file.name,
            import_file,
            None,
            "talent-user",
            "talent-workspace",
        )
        connection.execute(
            'UPDATE "达人映射" SET "达人昵称" = ?, "更新时间" = ? WHERE "达人ID" = ?',
            ("预览后人工修改", "2026-07-17T11:00:00", "creator-a"),
        )
        connection.commit()
        stale_error = expect_typed_error(
            lambda: apply_talent_map_import(
                connection,
                import_file.name,
                import_file,
                stale_preview["previewToken"],
                stale_preview["fieldMapping"],
                "overwrite",
                user_workspace_key="talent-user",
                workspace_key="talent-workspace",
                actor="regression",
                role="owner",
            ),
            TalentImportTargetStale,
        )
        assert stale_error.code == "TALENT_IMPORT_TARGET_STALE"
        assert connection.execute(
            'SELECT "达人昵称" FROM "达人映射" WHERE "达人ID" = ?',
            ("creator-a",),
        ).fetchone()[0] == "预览后人工修改"
        take_talent_import_preview(stale_preview["previewToken"], "talent-user", "talent-workspace")

        file_conflict_preview = preview_talent_map_import(
            connection,
            conflicting_file.name,
            conflicting_file,
            None,
            "talent-user",
            "talent-workspace",
        )
        assert file_conflict_preview["stats"]["fileDuplicateRows"] == 1
        assert file_conflict_preview["stats"]["fileConflicts"] == 1
        target_rows_before_conflict = load_talent_map_rows(connection)
        conflict_error = expect_typed_error(
            lambda: apply_talent_map_import(
                connection,
                conflicting_file.name,
                conflicting_file,
                file_conflict_preview["previewToken"],
                file_conflict_preview["fieldMapping"],
                "keep",
                user_workspace_key="talent-user",
                workspace_key="talent-workspace",
                actor="regression",
                role="owner",
            ),
            TalentImportConflictAborted,
        )
        assert conflict_error.code == "TALENT_IMPORT_CONFLICT_ABORTED"
        assert load_talent_map_rows(connection) == target_rows_before_conflict
        take_talent_import_preview(file_conflict_preview["previewToken"], "talent-user", "talent-workspace")

    concurrent_db = import_root / "concurrent-talent-import.duckdb"
    CONTROLLED_DUCKDB.connect(str(concurrent_db)).close()

    def open_concurrent_database():
        return open_business_database(
            Path(__file__).resolve().parents[1],
            concurrent_db,
            "concurrent-workspace",
            user_workspace_key="concurrent-user",
        )

    with closing(open_concurrent_database()) as connection:
        ensure_talent_map_table(connection)
        connection.commit()
        concurrent_preview = preview_talent_map_import(
            connection,
            import_file.name,
            import_file,
            None,
            "concurrent-user",
            "concurrent-workspace",
        )

    entered_read = threading.Event()
    release_read = threading.Event()
    original_read_uploaded_table = talent_map_service.read_uploaded_table
    concurrent_outcome: dict[str, object] = {}

    def blocking_read_uploaded_table(filename, content):
        if not entered_read.is_set():
            entered_read.set()
            if not release_read.wait(timeout=10):
                raise TimeoutError("concurrent import regression release timed out")
        return original_read_uploaded_table(filename, content)

    def run_claimed_import() -> None:
        try:
            with closing(open_concurrent_database()) as connection:
                concurrent_outcome["result"] = apply_talent_map_import(
                    connection,
                    import_file.name,
                    import_file,
                    concurrent_preview["previewToken"],
                    concurrent_preview["fieldMapping"],
                    "keep",
                    user_workspace_key="concurrent-user",
                    workspace_key="concurrent-workspace",
                    actor="regression",
                    role="owner",
                )
        except Exception as error:
            concurrent_outcome["error"] = error

    talent_map_service.read_uploaded_table = blocking_read_uploaded_table
    worker = threading.Thread(target=run_claimed_import, name="talent-import-claim-regression")
    worker.start()
    try:
        assert entered_read.wait(timeout=10), "first import did not claim the preview token"
        with closing(open_concurrent_database()) as connection:
            in_use_error = expect_typed_error(
                lambda: apply_talent_map_import(
                    connection,
                    import_file.name,
                    import_file,
                    concurrent_preview["previewToken"],
                    concurrent_preview["fieldMapping"],
                    "keep",
                    user_workspace_key="concurrent-user",
                    workspace_key="concurrent-workspace",
                    actor="regression",
                    role="owner",
                ),
                TalentImportPreviewInUse,
            )
            assert in_use_error.code == "TALENT_IMPORT_PREVIEW_IN_USE"
    finally:
        release_read.set()
        worker.join(timeout=10)
        talent_map_service.read_uploaded_table = original_read_uploaded_table
    assert not worker.is_alive(), "claimed import did not finish"
    assert "error" not in concurrent_outcome, concurrent_outcome.get("error")
    assert concurrent_outcome["result"]["importResult"]["insertedRows"] == 3
    with closing(open_concurrent_database()) as connection:
        replayed_after_concurrency = apply_talent_map_import(
            connection,
            import_file.name,
            import_file,
            concurrent_preview["previewToken"],
            concurrent_preview["fieldMapping"],
            "keep",
            user_workspace_key="concurrent-user",
            workspace_key="concurrent-workspace",
            actor="regression",
            role="owner",
        )
        assert replayed_after_concurrency["importResult"]["jobKey"] == concurrent_outcome["result"]["importResult"]["jobKey"]

print("talent Excel import preview, conflict, and scope regression passed")

with temporary_business_connection("talent-source-lifecycle") as lifecycle_connection:
    from unittest.mock import patch

    for statement in (
        '''
        CREATE TABLE "应用导航" (
            "id" INTEGER PRIMARY KEY,
            "模块键" TEXT NOT NULL UNIQUE,
            "模块名称" TEXT NOT NULL,
            "模块类型" TEXT NOT NULL,
            "数据表键" TEXT NOT NULL,
            "排序" INTEGER NOT NULL DEFAULT 0
        )
        ''',
        '''
        CREATE TABLE "talent_source_safe" (
            "id" INTEGER PRIMARY KEY,
            "达人ID" TEXT,
            "达人昵称" TEXT
        )
        ''',
        '''
        CREATE TABLE "talent_source_blocked" (
            "id" INTEGER PRIMARY KEY,
            "达人ID" TEXT,
            "达人昵称" TEXT
        )
        ''',
        'CREATE TABLE "other_source" ("id" INTEGER PRIMARY KEY)',
        '''
        INSERT INTO "应用导航" ("id", "模块键", "模块名称", "模块类型", "数据表键", "排序") VALUES
            (1, 'source-safe', '达人账号临时表', 'table', 'talent_source_safe', 1),
            (2, 'source-blocked', '仍被使用的达人账号表', 'table', 'talent_source_blocked', 2),
            (3, 'source-other', '其他业务表', 'table', 'other_source', 3)
        ''',
        'INSERT INTO "talent_source_safe" VALUES (1, \'creator-safe\', \'安全来源\')',
        'INSERT INTO "talent_source_blocked" VALUES (1, \'creator-blocked\', \'阻断来源\')',
        'INSERT INTO "other_source" VALUES (1)',
    ):
        lifecycle_connection.execute(statement)
    ensure_talent_map_table(lifecycle_connection)
    lifecycle_connection.execute(
        '''
        INSERT INTO "达人映射" ("达人ID", "达人昵称", "创建时间", "更新时间")
        VALUES ('creator-protected', '受保护达人', '2026-07-17T10:00:00', '2026-07-17T10:00:00')
        ''',
    )
    ensure_relationship_table(lifecycle_connection)
    insert_test_relationship(
        lifecycle_connection,
        "rel-safe-talent",
        "talent_source_safe",
        "达人映射",
        "达人ID",
        "达人ID",
        1,
    )
    insert_test_relationship(
        lifecycle_connection,
        "rel-blocked-talent",
        "talent_source_blocked",
        "达人映射",
        "达人ID",
        "达人ID",
        2,
    )
    insert_test_relationship(
        lifecycle_connection,
        "rel-blocked-other",
        "talent_source_blocked",
        "other_source",
        "id",
        "id",
        3,
    )
    ensure_calculated_field_table(lifecycle_connection)
    lifecycle_connection.execute(
        '''
        INSERT INTO "计算字段" (
            "字段键", "数据表键", "字段名", "显示名", "公式类型", "公式文本",
            "依赖字段JSON", "格式JSON", "创建时间", "更新时间"
        ) VALUES (
            'blocked-formula', 'talent_source_blocked', '来源标记', '来源标记', 'expression', '[id]',
            '{}', '{}', '2026-07-17T10:00:00', '2026-07-17T10:00:00'
        )
        ''',
    )
    lifecycle_connection.commit()

    reference_source = build_reference_sources(lifecycle_connection, plugin_enabled=False)[0]
    assert reference_source["sourceKey"] == "talent-map"
    assert reference_source["kind"] == "system-reference"
    assert reference_source["pluginEnabled"] is False
    assert reference_source["exists"] is True and reference_source["hasData"] is True
    assert reference_source["rowCount"] == 1
    assert reference_source["relationshipKeyFields"] == ["达人ID"]
    assert reference_source["usage"]["relationships"] == 2
    assert reference_source["deletionPolicy"] == {
        "mode": "plugin-managed",
        "allowed": False,
        "protected": True,
        "reasons": ["PLUGIN_MANAGED", "HAS_DATA", "IN_USE"],
    }, reference_source["deletionPolicy"]

    with patch("source_lifecycle.table_count", side_effect=AssertionError("local source rows come from the digest scan")):
        safe_plan = build_source_cleanup_plan(lifecycle_connection, "source-safe")
    assert safe_plan["source"]["rows"] == 1 and safe_plan["source"]["columns"] == 2
    assert safe_plan["source"]["sourceDataDigest"] == hashlib.sha256(
        '["id","达人ID","达人昵称"][1,"creator-safe","安全来源"]\n'.encode("utf-8")
    ).hexdigest()
    assert safe_plan["allowed"] is True, safe_plan
    assert [item["relationKey"] for item in safe_plan["disposable"]["talentRelationships"]] == ["rel-safe-talent"]
    blocked_plan = build_source_cleanup_plan(lifecycle_connection, "source-blocked")
    assert blocked_plan["allowed"] is False, blocked_plan
    assert [item["relationKey"] for item in blocked_plan["blockers"]["relationships"]] == ["rel-blocked-other"]
    assert [item["fieldKey"] for item in blocked_plan["blockers"]["calculatedFields"]] == ["blocked-formula"]

    candidates = {
        item["moduleKey"]: item
        for item in build_source_cleanup_candidates(
            lifecycle_connection,
            ["source-safe", {"tableKey": "talent_source_blocked"}],
        )
    }
    assert candidates["source-safe"]["allowed"] is True
    assert candidates["source-safe"]["blockers"] == []
    assert candidates["source-safe"]["disposable"] is True
    assert candidates["source-blocked"]["allowed"] is False
    assert candidates["source-blocked"]["disposable"] is True
    assert {item["type"] for item in candidates["source-blocked"]["blockers"]} == {
        "relationships",
        "calculatedFields",
    }, candidates["source-blocked"]

    lifecycle_connection.execute('CREATE TABLE "cleanup_transaction_probe" ("value" TEXT)')
    lifecycle_connection.commit()
    lifecycle_connection.execute('INSERT INTO "cleanup_transaction_probe" VALUES (?)', ("caller-owned",))
    cleanup_transaction_error = expect_typed_error(
        lambda: cleanup_source(
            lifecycle_connection,
            "source-safe",
            safe_plan["planDigest"],
            user_workspace_key="lifecycle-user",
            workspace_key="lifecycle-workspace",
            actor="regression",
            role="owner",
        ),
        SourceCleanupTransactionActive,
    )
    assert cleanup_transaction_error.code == "SOURCE_CLEANUP_TRANSACTION_ACTIVE"
    assert lifecycle_connection.in_transaction is True
    assert lifecycle_connection.execute(
        'SELECT COUNT(*) FROM "talent_source_safe"'
    ).fetchone()[0] == 1
    lifecycle_connection.rollback()
    assert lifecycle_connection.execute(
        'SELECT COUNT(*) FROM "cleanup_transaction_probe"'
    ).fetchone()[0] == 0

    lifecycle_connection.execute(
        'UPDATE "talent_source_safe" SET "达人昵称" = ? WHERE "id" = 1',
        ("预检后变化",),
    )
    lifecycle_connection.commit()
    stale_cleanup_error = expect_typed_error(
        lambda: cleanup_source(
            lifecycle_connection,
            "source-safe",
            safe_plan["planDigest"],
            user_workspace_key="lifecycle-user",
            workspace_key="lifecycle-workspace",
            actor="regression",
            role="owner",
        ),
        SourceCleanupPlanStale,
    )
    assert stale_cleanup_error.code == "SOURCE_CLEANUP_PLAN_STALE"
    assert lifecycle_connection.execute(
        'SELECT COUNT(*) FROM "talent_source_safe"'
    ).fetchone()[0] == 1

    blocked_cleanup_error = expect_typed_error(
        lambda: cleanup_source(
            lifecycle_connection,
            "source-blocked",
            blocked_plan["planDigest"],
            user_workspace_key="lifecycle-user",
            workspace_key="lifecycle-workspace",
            actor="regression",
            role="owner",
        ),
        SourceCleanupBlocked,
    )
    assert blocked_cleanup_error.code == "SOURCE_CLEANUP_BLOCKED"
    assert lifecycle_connection.execute(
        'SELECT COUNT(*) FROM "talent_source_blocked"'
    ).fetchone()[0] == 1

    fresh_safe_plan = build_source_cleanup_plan(lifecycle_connection, "source-safe")
    cleaned = cleanup_source(
        lifecycle_connection,
        "source-safe",
        fresh_safe_plan["planDigest"],
        user_workspace_key="lifecycle-user",
        workspace_key="lifecycle-workspace",
        actor="regression",
        role="owner",
        request_key="talent-cleanup-replay-1",
    )
    assert cleaned["deletedSource"]["tableKey"] == "talent_source_safe"
    cleaned_replay = cleanup_source(
        lifecycle_connection,
        "source-safe",
        fresh_safe_plan["planDigest"],
        user_workspace_key="lifecycle-user",
        workspace_key="lifecycle-workspace",
        actor="regression",
        role="owner",
        request_key="talent-cleanup-replay-1",
    )
    assert cleaned_replay["replayed"] is True
    assert cleaned_replay["deletedSource"] == cleaned["deletedSource"]
    assert not database_table_columns(lifecycle_connection, "talent_source_safe")
    assert lifecycle_connection.execute(
        'SELECT 1 FROM "应用导航" WHERE "模块键" = ?',
        ("source-safe",),
    ).fetchone() is None
    assert lifecycle_connection.execute(
        'SELECT 1 FROM "数据源关系" WHERE "关系键" = ?',
        ("rel-safe-talent",),
    ).fetchone() is None
    assert lifecycle_connection.execute(
        'SELECT "达人昵称" FROM "达人映射" WHERE "达人ID" = ?',
        ("creator-protected",),
    ).fetchone()[0] == "受保护达人"
    assert lifecycle_connection.execute(
        'SELECT COUNT(*) FROM "操作审计" WHERE "动作" = ? AND "对象键" = ?',
        ("talent-sync-cleanup", "talent_source_safe"),
    ).fetchone()[0] == 1

with tempfile.TemporaryDirectory(prefix="talent-cleanup-handler-", dir=tmp_root) as temporary:
    handler_db = Path(temporary) / "cleanup-handler.duckdb"
    CONTROLLED_DUCKDB.connect(str(handler_db)).close()

    def open_handler_database(*, read_only: bool = False):
        return open_business_database(
            Path(__file__).resolve().parents[1],
            handler_db,
            "main",
            user_workspace_key="user-main",
            read_only=read_only,
        )

    with closing(open_handler_database()) as connection:
        for statement in (
            '''
            CREATE TABLE "应用导航" (
                "id" INTEGER PRIMARY KEY,
                "模块键" TEXT NOT NULL UNIQUE,
                "模块名称" TEXT NOT NULL,
                "模块类型" TEXT NOT NULL,
                "数据表键" TEXT NOT NULL,
                "排序" INTEGER NOT NULL DEFAULT 0
            )
            ''',
            '''
            CREATE TABLE "cleanup_handler_source" (
                "id" INTEGER PRIMARY KEY,
                "达人ID" TEXT,
                "达人昵称" TEXT
            )
            ''',
            '''
            INSERT INTO "应用导航" ("id", "模块键", "模块名称", "模块类型", "数据表键", "排序")
            VALUES (1, 'cleanup-handler-source', '提交后响应测试', 'table', 'cleanup_handler_source', 1)
            ''',
            'INSERT INTO "cleanup_handler_source" VALUES (1, \'handler-talent\', \'响应测试\')',
        ):
            connection.execute(statement)
        ensure_talent_map_table(connection)
        ensure_relationship_table(connection)
        insert_test_relationship(
            connection,
            "rel-cleanup-handler",
            "cleanup_handler_source",
            "达人映射",
            "达人ID",
            "达人ID",
            1,
        )
        connection.commit()
        handler_plan = build_source_cleanup_plan(connection, "cleanup-handler-source")

    opened_cleanup_connections: list[WorkspaceDatabaseConnection] = []
    previous_open_cleanup_connection = dashboard_server.open_connection

    def track_open_cleanup_connection(**kwargs) -> WorkspaceDatabaseConnection:
        connection = previous_open_cleanup_connection(**kwargs)
        opened_cleanup_connections.append(connection)
        return connection

    class FakeCleanupHandler:
        headers = {"X-BI-Operation-Key": "talent-cleanup-handler-replay-1"}
        audit_request_key = dashboard_server.DashboardHandler.audit_request_key

        def __init__(self) -> None:
            self.responses: list[tuple[int, dict]] = []
            self.snapshot: dict | None = None

        def request_role(self) -> str:
            return "owner"

        def request_actor(self) -> str:
            return "regression"

        def read_json_body(self) -> dict:
            return {
                "moduleKey": "cleanup-handler-source",
                "planDigest": handler_plan["planDigest"],
            }

        def automatic_workspace_snapshot(self, **_kwargs: object) -> dict:
            assert self.snapshot is None and len(opened_cleanup_connections) == 1
            expect_typed_error(
                lambda: opened_cleanup_connections[0].execute("SELECT 1"),
                WorkspaceDatabaseContractError,
            )
            self.snapshot = {
                "snapshotKey": "snapshot-cleanup-handler",
                "status": "ready",
                "label": "清理达人来源表前 · 提交后响应测试",
                "reason": "before-talent-source-cleanup",
                "manifestSha256": "a" * 64,
                "database": {"sha256": "b" * 64, "sizeBytes": 4096},
                "scope": {
                    "userWorkspaceKey": "user-main",
                    "workspaceKey": "main",
                    "workspaceName": "测试沙盒",
                },
                "createdBy": {"actor": "regression", "role": "owner", "source": "frontend"},
                "createdAt": "2026-08-12T00:00:00",
            }
            return self.snapshot

        def send_json(self, payload: dict, status: int = 200) -> None:
            self.responses.append((status, payload))

    def fail_cache_invalidation(_table_key: str) -> None:
        raise RuntimeError("injected post-commit cache failure")

    fake_cleanup_handler = FakeCleanupHandler()
    previous_cache_invalidator = dashboard_server.invalidate_table_query_cache
    previous_snapshot_lookup = dashboard_server.find_ready_workspace_snapshot_for_request
    previous_db_path = dashboard_server.DB_PATH
    dashboard_server.open_connection = track_open_cleanup_connection
    dashboard_server.DB_PATH = handler_db
    db_context_token = dashboard_server.ACTIVE_WORKSPACE_DB_PATH.set(handler_db)
    descriptor_context_token = dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.set(
        WorkspaceStorageDescriptor("duckdb", handler_db, "user-main", "main")
    )
    dashboard_server.invalidate_table_query_cache = fail_cache_invalidation
    dashboard_server.find_ready_workspace_snapshot_for_request = lambda *_args, **_kwargs: fake_cleanup_handler.snapshot
    try:
        dashboard_server.DashboardHandler.cleanup_talent_source(fake_cleanup_handler)
        dashboard_server.DashboardHandler.cleanup_talent_source(fake_cleanup_handler)
    finally:
        dashboard_server.invalidate_table_query_cache = previous_cache_invalidator
        dashboard_server.find_ready_workspace_snapshot_for_request = previous_snapshot_lookup
        dashboard_server.open_connection = previous_open_cleanup_connection
        dashboard_server.DB_PATH = previous_db_path
        dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.reset(descriptor_context_token)
        dashboard_server.ACTIVE_WORKSPACE_DB_PATH.reset(db_context_token)
    assert len(fake_cleanup_handler.responses) == 2, fake_cleanup_handler.responses
    handler_status, handler_payload = fake_cleanup_handler.responses[0]
    assert handler_status == 200, fake_cleanup_handler.responses
    assert handler_payload["deletedSource"]["tableKey"] == "cleanup_handler_source"
    assert handler_payload["sourceCleanupCandidates"] == []
    replay_status, replay_payload = fake_cleanup_handler.responses[1]
    assert replay_status == 200, fake_cleanup_handler.responses
    assert replay_payload["replayed"] is True
    assert replay_payload["sourceCleanup"]["recoverySnapshotKey"] == "snapshot-cleanup-handler"
    assert replay_payload["sourceCleanup"]["recoverySnapshotDigest"] == "a" * 64
    assert replay_payload["deletedSource"] == handler_payload["deletedSource"]
    with closing(open_handler_database(read_only=True)) as connection:
        assert not database_table_columns(connection, "cleanup_handler_source")

with temporary_business_connection("talent-source-delete-guard") as guard_connection:
    ensure_talent_map_table(guard_connection)
    guard_connection.execute(
        '''
        INSERT INTO "达人映射" ("达人ID", "达人昵称", "创建时间", "更新时间")
        VALUES ('guarded', '不可普通删除', '2026-07-17T10:00:00', '2026-07-17T10:00:00')
        ''',
    )
    guard_connection.commit()
    protected_module = {
        "moduleKey": "talent-map",
        "tableKey": "达人映射",
        "name": "达人映射",
    }
    for callback in (
        lambda: assert_source_not_system_reference("达人映射"),
        lambda: build_delete_source_plan(guard_connection, protected_module),
        lambda: delete_table_source(guard_connection, "talent-map", "达人映射", planned_dashboard_keys=None),
    ):
        protected_error = expect_typed_error(callback, SystemReferenceSourceDeleteForbidden)
        assert protected_error.code == "SYSTEM_REFERENCE_SOURCE_DELETE_FORBIDDEN"
        assert protected_error.http_status == 409
        assert protected_error.details == {"tableKey": "达人映射"}
    assert guard_connection.execute(
        'SELECT "达人昵称" FROM "达人映射" WHERE "达人ID" = ?',
        ("guarded",),
    ).fetchone()[0] == "不可普通删除"

with temporary_business_connection("legacy-dashboard-source-delete") as connection:
    from dashboard_schema import ensure_dashboard_tables
    from scripts.lib.regression_fixtures import ensure_fixture_catalog_tables
    from workspace_schema import DASHBOARD_CONFIG_TABLE

    ensure_dashboard_tables(connection)
    ensure_fixture_catalog_tables(connection)
    for key, default_table in (("affected", "retired_source"), ("unrelated", "another_source")):
        connection.execute(
            f'INSERT INTO "{DASHBOARD_CONFIG_TABLE}" ("配置键", "配置JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?)',
            (key, json.dumps({"schemaVersion": 7, "defaultTableKey": default_table}), "", ""),
        )
    connection.commit()

    def stored_dashboard_defaults():
        return {
            row["配置键"]: json.loads(row["配置JSON"])
            for row in connection.execute(f'SELECT "配置键", "配置JSON" FROM "{DASHBOARD_CONFIG_TABLE}"').fetchall()
        }

    connection.execute("BEGIN TRANSACTION")
    delete_table_source(connection, "retired", "retired_source", planned_dashboard_keys=["affected"])
    assert stored_dashboard_defaults() == {
        "affected": {"schemaVersion": 1},
        "unrelated": {"schemaVersion": 7, "defaultTableKey": "another_source"},
    }
    connection.rollback()
    connection.execute("BEGIN TRANSACTION")
    delete_table_source(connection, "retired", "retired_source", planned_dashboard_keys=None)
    assert stored_dashboard_defaults() == {"affected": {"schemaVersion": 7}, "unrelated": {"schemaVersion": 7}}
    connection.rollback()

print("talent source cleanup lifecycle and system-reference guard regression passed")

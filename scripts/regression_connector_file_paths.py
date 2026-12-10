import io
import json
import os
import subprocess
import sys
import tempfile
import uuid
from contextlib import ExitStack
from pathlib import Path

ROOT_PATH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_PATH))

import connector_sync as connector_sync_module
import import_dashboard_data as import_dashboard_data_module
import import_job_runtime as import_job_runtime_module
import safe_file_runtime as safe_file_runtime_module
from connector_sync import (
    ALLOWED_DIRS_ENV,
    CONNECTOR_FILE_ROOT_NAME,
    _assert_connector_snapshot_digest,
    _connector_file_snapshot,
    _file_state,
    _is_link_like,
    connector_import_request_key,
    ensure_connector_table,
    prepare_connector_sync,
    read_connector_file,
    resolve_file_path,
)
from import_job_runtime import (
    cleanup_expired_import_runtime,
    get_upload,
    import_runtime_root,
    persist_upload_stream,
    verified_upload_staging_source,
)
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import workspace_database


def duckdb_workspace_fixture(project_root: Path, fixture_key: str):
    database_root = project_root / "tmp" / "regression-workspaces"
    database_root.mkdir(parents=True, exist_ok=True)
    database = database_root / f"{fixture_key}.duckdb"
    load_duckdb(ROOT_PATH).connect(str(database)).close()
    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        database,
        "regression-user",
        fixture_key,
    )
    return workspace_database(
        descriptor,
        purpose=f"regression-connector-file-paths-{fixture_key}",
        project_root=ROOT_PATH,
    )


def require_rejected(label: str, action, expected_message: str = "") -> None:
    try:
        action()
    except ValueError as error:
        if expected_message and expected_message not in str(error):
            raise AssertionError(f"{label} used an unexpected rejection: {error}") from error
    else:
        raise AssertionError(f"{label} should be rejected")


def create_windows_junction(link: Path, target: Path) -> None:
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not _is_link_like(link):
        detail = (result.stderr or result.stdout or "junction creation failed").strip()
        raise AssertionError(f"Windows junction regression setup failed: {detail}")


def attempt_directory_switch(path: Path, target: Path, label: str) -> dict[str, object]:
    moved = path.with_name(f"{path.name}-{label}-moved")
    state: dict[str, object] = {
        "path": path,
        "moved": moved,
        "blocked": False,
        "switched": False,
    }
    try:
        path.rename(moved)
    except OSError:
        state["blocked"] = True
        return state
    try:
        if os.name == "nt":
            create_windows_junction(path, target)
        else:
            os.symlink(target, path, target_is_directory=True)
    except BaseException:
        moved.rename(path)
        raise
    state["switched"] = True
    return state


def restore_directory_switch(state: dict[str, object] | None) -> None:
    if not state or not bool(state.get("switched")):
        return
    path = Path(state["path"])
    moved = Path(state["moved"])
    if os.name == "nt":
        path.rmdir()
    else:
        path.unlink()
    moved.rename(path)


def assert_switch_outcome(label: str, state: dict[str, object] | None, target: Path) -> None:
    if state is None:
        raise AssertionError(f"{label} race hook did not run")
    if os.name == "nt":
        if not bool(state.get("blocked")) or bool(state.get("switched")):
            raise AssertionError(f"{label} ancestor switch was not blocked by Windows directory handles")
    elif not bool(state.get("switched")):
        raise AssertionError(f"{label} did not exercise the POSIX dir_fd path-switch case")
    leaked = list(target.iterdir())
    if leaked:
        raise AssertionError(f"{label} wrote outside its bound directory: {leaked}")


def run_posix_cleanup_race_regressions(project_root: Path) -> None:
    if os.name == "nt":
        return
    cleanup_root = project_root / "posix-cleanup-races"
    cleanup_root.mkdir()
    metadata = cleanup_root.stat()
    parent = safe_file_runtime_module.TrustedDirectory(
        cleanup_root,
        expected_identity=(int(metadata.st_dev), int(metadata.st_ino)),
        trusted_anchor=project_root,
    )
    try:
        descriptor = parent.create_file("secret.bin")
        os.write(descriptor, b"sensitive-cleanup-probe")
        os.fsync(descriptor)
        secret_path = cleanup_root / "secret.bin"
        external_link = project_root / "posix-cleanup-hardlink.bin"
        original_close = safe_file_runtime_module.os.close
        close_hook_ran = False

        def link_on_close(candidate: int) -> None:
            nonlocal close_hook_ran
            if candidate == descriptor:
                close_hook_ran = True
                if secret_path.exists():
                    os.link(secret_path, external_link)
            original_close(candidate)

        safe_file_runtime_module.os.close = link_on_close
        try:
            parent.discard_file(descriptor, "secret.bin")
        finally:
            descriptor = -1
            safe_file_runtime_module.os.close = original_close
        if not close_hook_ran:
            raise AssertionError("POSIX cleanup close race hook did not run")
        if secret_path.exists() or external_link.exists():
            raise AssertionError("POSIX cleanup exposed a hardlink after closing the bound descriptor")

        child = parent.create_directory("child")
        original_rmdir = safe_file_runtime_module.os.rmdir
        child_switch_ran = False

        def switch_child_before_rmdir(name, *, dir_fd=None) -> None:
            nonlocal child_switch_ran
            if name == "child" and dir_fd == parent._posix_final():
                child_switch_ran = True
                os.rename(
                    "child",
                    "child-moved",
                    src_dir_fd=dir_fd,
                    dst_dir_fd=dir_fd,
                )
                os.mkdir("child", mode=0o700, dir_fd=dir_fd)
            original_rmdir(name, dir_fd=dir_fd)

        safe_file_runtime_module.os.rmdir = switch_child_before_rmdir
        child_switch_rejected = False
        try:
            try:
                parent.remove_directory("child", child)
            except safe_file_runtime_module.TrustedPathError:
                child_switch_rejected = True
        finally:
            safe_file_runtime_module.os.rmdir = original_rmdir
            child.close()
        if not child_switch_ran or not child_switch_rejected:
            raise AssertionError("POSIX cleanup did not detect a switched child directory")
        moved_child = cleanup_root / "child-moved"
        if not moved_child.is_dir() or any(moved_child.iterdir()):
            raise AssertionError("POSIX cleanup child-race fixture did not retain only the empty bound directory")
        original_rmdir("child-moved", dir_fd=parent._posix_final())
    finally:
        parent.close()
    cleanup_root.rmdir()


def run_trusted_directory_race_regressions(
    project_root: Path,
    *,
    user_key: str,
    workspace_key: str,
    allowed_file: Path,
    external_base: Path,
    external_file: Path,
) -> None:
    run_posix_cleanup_race_regressions(project_root)
    trusted_anchor = project_root / "trusted-directory-lock"
    locked_ancestor = trusted_anchor / "ancestor"
    locked_directory = locked_ancestor / "bound"
    lock_external = project_root / "trusted-directory-lock-external"
    locked_directory.mkdir(parents=True)
    lock_external.mkdir()
    locked_metadata = locked_directory.stat()
    lease = safe_file_runtime_module.TrustedDirectory(
        locked_directory,
        expected_identity=(int(locked_metadata.st_dev), int(locked_metadata.st_ino)),
        trusted_anchor=trusted_anchor,
    )
    lock_switch = None
    try:
        lock_switch = attempt_directory_switch(locked_ancestor, lock_external, "lock")
        descriptor = lease.create_file("probe.bin")
        try:
            os.write(descriptor, b"probe")
            os.fsync(descriptor)
            lease.discard_file(descriptor, "probe.bin")
            descriptor = -1
        finally:
            if descriptor >= 0:
                os.close(descriptor)
    finally:
        lease.close()
        restore_directory_switch(lock_switch)
    assert_switch_outcome("trusted directory lock", lock_switch, lock_external)
    post_close = locked_ancestor.with_name("ancestor-after-close")
    locked_ancestor.rename(post_close)
    post_close.rename(locked_ancestor)

    connector_source_external = project_root / "race-source-external"
    connector_source_external.mkdir()
    source_parent_metadata = external_file.parent.stat()
    source_parent_identity = (int(source_parent_metadata.st_dev), int(source_parent_metadata.st_ino))
    original_open_file = safe_file_runtime_module.TrustedDirectory.open_file
    source_switch = None

    def source_switching_open(directory, name):
        nonlocal source_switch
        if source_switch is None and name == external_file.name and directory.identity == source_parent_identity:
            source_switch = attempt_directory_switch(external_base, connector_source_external, "source-open")
        return original_open_file(directory, name)

    safe_file_runtime_module.TrustedDirectory.open_file = source_switching_open
    source_error = None
    try:
        try:
            with _connector_file_snapshot(
                {"filePath": str(external_file)},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                project_root=project_root,
            ) as (snapshot, _digest):
                if snapshot.read_bytes() != external_file.read_bytes():
                    raise AssertionError("blocked source switch changed connector bytes")
        except ValueError as error:
            source_error = error
    finally:
        safe_file_runtime_module.TrustedDirectory.open_file = original_open_file
        restore_directory_switch(source_switch)
    assert_switch_outcome("connector source open", source_switch, connector_source_external)
    if os.name == "nt" and source_error is not None:
        raise AssertionError("blocked connector source switch unexpectedly failed") from source_error
    if os.name != "nt" and source_error is None:
        raise AssertionError("switched connector source path was not rejected")

    snapshot_external = project_root / "race-snapshot-external"
    snapshot_external.mkdir()
    snapshot_root = project_root / "tmp" / "connector-snapshots"
    original_create_file = safe_file_runtime_module.TrustedDirectory.create_file
    snapshot_switch = None

    def snapshot_switching_create(directory, name, *, mode=0o600):
        nonlocal snapshot_switch
        if snapshot_switch is None and directory.path.name.startswith(".connector-snapshot-"):
            snapshot_switch = attempt_directory_switch(snapshot_root, snapshot_external, "snapshot-create")
        return original_create_file(directory, name, mode=mode)

    safe_file_runtime_module.TrustedDirectory.create_file = snapshot_switching_create
    snapshot_error = None
    try:
        try:
            with _connector_file_snapshot(
                {"filePath": str(allowed_file)},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                project_root=project_root,
            ) as (snapshot, _digest):
                if snapshot.read_bytes() != allowed_file.read_bytes():
                    raise AssertionError("blocked snapshot-parent switch changed snapshot bytes")
        except ValueError as error:
            snapshot_error = error
    finally:
        safe_file_runtime_module.TrustedDirectory.create_file = original_create_file
        restore_directory_switch(snapshot_switch)
    assert_switch_outcome("connector snapshot create", snapshot_switch, snapshot_external)
    if os.name == "nt" and snapshot_error is not None:
        raise AssertionError("blocked snapshot-parent switch unexpectedly failed") from snapshot_error
    if os.name != "nt" and snapshot_error is None:
        raise AssertionError("switched snapshot parent was not rejected")

    runtime_resources = ExitStack()
    runtime_connection = runtime_resources.enter_context(
        duckdb_workspace_fixture(project_root, "trusted-directory-races")
    )
    try:
        persist_external = project_root / "race-persist-external"
        persist_external.mkdir()
        persist_switch = None

        def persist_switching_create(directory, name, *, mode=0o600):
            nonlocal persist_switch
            if persist_switch is None and name.startswith("upload_"):
                persist_switch = attempt_directory_switch(directory.path, persist_external, "persist-create")
            return original_create_file(directory, name, mode=mode)

        safe_file_runtime_module.TrustedDirectory.create_file = persist_switching_create
        persist_error = None
        race_upload = None
        try:
            try:
                race_upload = persist_upload_stream(
                    runtime_connection,
                    project_root,
                    user_key,
                    workspace_key,
                    "race.csv",
                    io.BytesIO(b"a,b\n1,2\n"),
                    8,
                    request_key="trusted-race-persist",
                    max_body_bytes=1024,
                )
            except ValueError as error:
                persist_error = error
        finally:
            safe_file_runtime_module.TrustedDirectory.create_file = original_create_file
            restore_directory_switch(persist_switch)
        assert_switch_outcome("persist upload create", persist_switch, persist_external)
        if os.name == "nt" and (persist_error is not None or race_upload is None):
            raise AssertionError("blocked persist-parent switch unexpectedly failed") from persist_error
        if os.name != "nt" and persist_error is None:
            raise AssertionError("switched persist parent was not rejected")
        if race_upload is not None:
            runtime_connection.execute(
                'UPDATE "导入上传暂存" SET "过期时间" = ? WHERE "上传令牌" = ?',
                ("2000-01-01T00:00:00", race_upload["uploadToken"]),
            )
            cleanup_expired_import_runtime(runtime_connection, project_root, user_key, workspace_key)
            runtime_connection.commit()

        content = b"a,b\n3,4\n"
        upload_receipt = persist_upload_stream(
            runtime_connection,
            project_root,
            user_key,
            workspace_key,
            "verified.csv",
            io.BytesIO(content),
            len(content),
            request_key="trusted-race-verified",
            max_body_bytes=1024,
        )
        upload = get_upload(
            runtime_connection,
            upload_receipt["uploadToken"],
            user_key,
            workspace_key,
            project_root=project_root,
        )
        runtime_root = import_runtime_root(project_root, user_key, workspace_key)
        source_name = f"{upload['uploadToken']}{upload['suffix']}"

        staging_source_external = project_root / "race-staging-source-external"
        staging_source_external.mkdir()
        staging_source_switch = None

        def staging_source_switching_open(directory, name):
            nonlocal staging_source_switch
            if staging_source_switch is None and name == source_name:
                staging_source_switch = attempt_directory_switch(
                    directory.path,
                    staging_source_external,
                    "staging-source-open",
                )
            return original_open_file(directory, name)

        safe_file_runtime_module.TrustedDirectory.open_file = staging_source_switching_open
        staging_source_error = None
        try:
            try:
                with verified_upload_staging_source(upload, project_root=project_root) as (sealed, _digest):
                    if sealed.read_bytes() != content:
                        raise AssertionError("blocked staging-source switch changed sealed bytes")
            except ValueError as error:
                staging_source_error = error
        finally:
            safe_file_runtime_module.TrustedDirectory.open_file = original_open_file
            restore_directory_switch(staging_source_switch)
        assert_switch_outcome("verified upload source open", staging_source_switch, staging_source_external)
        if os.name == "nt" and staging_source_error is not None:
            raise AssertionError("blocked staging-source switch unexpectedly failed") from staging_source_error
        if os.name != "nt" and staging_source_error is None:
            raise AssertionError("switched staging source parent was not rejected")

        sealed_external = project_root / "race-sealed-external"
        sealed_external.mkdir()
        sealed_switch = None

        def sealed_switching_create(directory, name, *, mode=0o600):
            nonlocal sealed_switch
            if sealed_switch is None and ".staging" in name:
                sealed_switch = attempt_directory_switch(directory.path, sealed_external, "sealed-create")
            return original_create_file(directory, name, mode=mode)

        safe_file_runtime_module.TrustedDirectory.create_file = sealed_switching_create
        sealed_error = None
        try:
            try:
                with verified_upload_staging_source(upload, project_root=project_root) as (sealed, _digest):
                    if sealed.read_bytes() != content:
                        raise AssertionError("blocked sealed-parent switch changed sealed bytes")
            except ValueError as error:
                sealed_error = error
        finally:
            safe_file_runtime_module.TrustedDirectory.create_file = original_create_file
            restore_directory_switch(sealed_switch)
        assert_switch_outcome("verified upload sealed create", sealed_switch, sealed_external)
        if os.name == "nt" and sealed_error is not None:
            raise AssertionError("blocked sealed-parent switch unexpectedly failed") from sealed_error
        if os.name != "nt" and sealed_error is None:
            raise AssertionError("switched sealed parent was not rejected")

        runtime_connection.execute(
            'UPDATE "导入上传暂存" SET "过期时间" = ? WHERE "上传令牌" = ?',
            ("2000-01-01T00:00:00", upload["uploadToken"]),
        )
        cleanup_expired_import_runtime(runtime_connection, project_root, user_key, workspace_key)
        runtime_connection.commit()

        orphan_name = f"upload_{uuid.uuid4().hex}.csv"
        sealed_orphan_name = f".upload_{uuid.uuid4().hex}.{uuid.uuid4().hex}.staging.csv"
        runtime_metadata = runtime_root.stat()
        runtime_lease = safe_file_runtime_module.TrustedDirectory(
            runtime_root,
            expected_identity=(int(runtime_metadata.st_dev), int(runtime_metadata.st_ino)),
            trusted_anchor=project_root,
        )
        try:
            for candidate_name in (orphan_name, sealed_orphan_name):
                orphan_descriptor = runtime_lease.create_file(candidate_name)
                try:
                    os.write(orphan_descriptor, b"orphan")
                    os.fsync(orphan_descriptor)
                finally:
                    os.close(orphan_descriptor)
        finally:
            runtime_lease.close()
        orphan_path = runtime_root / orphan_name
        sealed_orphan_path = runtime_root / sealed_orphan_name
        os.utime(orphan_path, (1, 1))
        os.utime(sealed_orphan_path, (1, 1))
        original_upload_ttl = import_job_runtime_module.IMPORT_UPLOAD_TTL_SECONDS
        import_job_runtime_module.IMPORT_UPLOAD_TTL_SECONDS = -60
        try:
            orphan_cleanup = cleanup_expired_import_runtime(
                runtime_connection,
                project_root,
                user_key,
                workspace_key,
            )
            runtime_connection.commit()
        finally:
            import_job_runtime_module.IMPORT_UPLOAD_TTL_SECONDS = original_upload_ttl
        if orphan_cleanup.get("orphanUploads") != 1 or orphan_path.exists():
            raise AssertionError("unregistered direct-final upload orphan was not safely reclaimed")
        if orphan_cleanup.get("orphanSealedUploads") != 1 or sealed_orphan_path.exists():
            raise AssertionError("crashed verified parser copy was not safely reclaimed")
        remaining_runtime_files = [item for item in runtime_root.iterdir() if item.is_file()]
        if remaining_runtime_files:
            raise AssertionError(f"trusted upload cleanup leaked files: {remaining_runtime_files}")
        renamed_runtime = runtime_root.with_name(f"{runtime_root.name}-after-close")
        runtime_root.rename(renamed_runtime)
        renamed_runtime.rename(runtime_root)
    finally:
        safe_file_runtime_module.TrustedDirectory.open_file = original_open_file
        safe_file_runtime_module.TrustedDirectory.create_file = original_create_file
        runtime_resources.close()


def run_windows_trusted_long_path_regression(project_root: Path) -> None:
    if os.name != "nt":
        return
    parent = project_root / "trusted-long-directory"
    parent.mkdir()
    path = parent / ("p" * max(1, 270 - len(str(parent)) - 1))
    try:
        path.mkdir()
    except OSError as error:
        if getattr(error, "winerror", None) == 206:
            print("Windows 长路径夹具未运行，系统拒绝创建目录（WinError 206）")
            return
        raise
    metadata = path.lstat()
    with safe_file_runtime_module.TrustedDirectory(
        path,
        expected_identity=(int(metadata.st_dev), int(metadata.st_ino)),
        trusted_anchor=project_root,
    ) as directory:
        name = "verified-upload.csv"
        content = b"value\n1\n"
        with os.fdopen(directory.create_file(name), "wb") as stream:
            stream.write(content)
        with os.fdopen(directory.open_file(name), "rb") as stream:
            assert stream.read() == content
        directory.discard_file(directory.open_file(name), name)
        assert directory.list_names() == []


def main() -> None:
    old_env = os.environ.pop(ALLOWED_DIRS_ENV, None)
    try:
        temp_root = ROOT_PATH / "tmp"
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="abcd-connector-file-paths-", dir=temp_root) as temp_dir:
            project_root = Path(temp_dir)
            run_windows_trusted_long_path_regression(project_root)
            user_key = "user-alpha"
            workspace_key = "workspace-a"
            scope_root = project_root / "workspaces" / CONNECTOR_FILE_ROOT_NAME / user_key / workspace_key
            allowed_file = scope_root / "connector_path_allowed.csv"
            other_workspace_file = scope_root.parent / "workspace-b" / "connector_path_other.csv"
            other_user_file = scope_root.parent.parent / "user-beta" / workspace_key / "connector_path_other.csv"
            outside_file = project_root / "connector_path_outside.csv"
            for candidate in (allowed_file, other_workspace_file, other_user_file, outside_file):
                candidate.parent.mkdir(parents=True, exist_ok=True)
                candidate.write_text("a,b\n1,2\n", encoding="utf-8")

            options = {
                "user_workspace_key": user_key,
                "workspace_key": workspace_key,
                "project_root": project_root,
            }
            resolved_allowed = resolve_file_path("connector_path_allowed.csv", **options)
            if resolved_allowed != allowed_file.resolve():
                raise AssertionError("relative connector path did not resolve inside the double-scoped directory")

            for label, rejected_file in (
                ("other workspace", other_workspace_file),
                ("other user workspace", other_user_file),
                ("outside", outside_file),
            ):
                try:
                    resolve_file_path(str(rejected_file), **options)
                except ValueError as error:
                    message = str(error)
                    if ALLOWED_DIRS_ENV not in message or str(rejected_file.resolve()) not in message:
                        raise AssertionError(f"{label} rejection message missing useful context") from error
                else:
                    raise AssertionError(f"{label} connector path should be rejected")

            external_base = project_root / "external-connectors"
            external_file = external_base / user_key / workspace_key / "external.csv"
            external_file.parent.mkdir(parents=True, exist_ok=True)
            external_file.write_text("a,b\n1,2\n", encoding="utf-8")
            os.environ[ALLOWED_DIRS_ENV] = str(external_base)
            if resolve_file_path(str(external_file), **options) != external_file.resolve():
                raise AssertionError("scoped external connector path was not accepted")

            with tempfile.TemporaryDirectory(prefix="abcd-external-connector-parent-") as external_temporary:
                external_host = Path(external_temporary)
                real_parent = external_host / "real-parent"
                linked_parent = external_host / "linked-parent"
                linked_scope = real_parent / "base" / user_key / workspace_key
                linked_scope.mkdir(parents=True)
                (linked_scope / "linked.csv").write_text("a,b\n7,8\n", encoding="utf-8")
                if os.name == "nt":
                    create_windows_junction(linked_parent, real_parent)
                else:
                    os.symlink(real_parent, linked_parent, target_is_directory=True)
                try:
                    os.environ[ALLOWED_DIRS_ENV] = str(linked_parent / "base")
                    require_rejected(
                        "external allowed-base parent link",
                        lambda: resolve_file_path(
                            str(linked_parent / "base" / user_key / workspace_key / "linked.csv"),
                            **options,
                        ),
                        "不安全链接",
                    )
                finally:
                    if os.name == "nt":
                        linked_parent.rmdir()
                    else:
                        linked_parent.unlink()

                broken_target = external_host / "broken-parent-target"
                broken_parent = external_host / "broken-parent"
                broken_target.mkdir()
                if os.name == "nt":
                    create_windows_junction(broken_parent, broken_target)
                else:
                    os.symlink(broken_target, broken_parent, target_is_directory=True)
                broken_target.rmdir()
                try:
                    os.environ[ALLOWED_DIRS_ENV] = str(broken_parent / "base")
                    require_rejected(
                        "external allowed-base broken parent link",
                        lambda: resolve_file_path(
                            str(broken_parent / "base" / user_key / workspace_key / "missing.csv"),
                            **options,
                        ),
                        "不安全链接",
                    )
                finally:
                    if os.name == "nt":
                        broken_parent.rmdir()
                    else:
                        broken_parent.unlink()
            os.environ[ALLOWED_DIRS_ENV] = str(external_base)

            config = {"filePath": str(allowed_file)}
            if read_connector_file(config, **options) != allowed_file.resolve():
                raise AssertionError("verified connector file did not retain its scoped path")

            ancestor_project = project_root / "ancestor-project"
            ancestor_target = project_root / "ancestor-target"
            ancestor_scope = ancestor_target / CONNECTOR_FILE_ROOT_NAME / user_key / workspace_key
            ancestor_scope.mkdir(parents=True)
            (ancestor_scope / "ancestor.csv").write_text("a,b\n5,6\n", encoding="utf-8")
            ancestor_project.mkdir()
            ancestor_workspaces = ancestor_project / "workspaces"
            if os.name == "nt":
                create_windows_junction(ancestor_workspaces, ancestor_target)
            else:
                os.symlink(ancestor_target, ancestor_workspaces, target_is_directory=True)
            try:
                require_rejected(
                    "allowed-base ancestor link",
                    lambda: resolve_file_path(
                        "ancestor.csv",
                        user_workspace_key=user_key,
                        workspace_key=workspace_key,
                        project_root=ancestor_project,
                    ),
                    "不安全链接",
                )
            finally:
                if os.name == "nt":
                    ancestor_workspaces.rmdir()
                else:
                    ancestor_workspaces.unlink()

            runtime_parent_project = project_root / "runtime-parent-project"
            runtime_parent_target = project_root / "runtime-parent-target"
            runtime_parent_project.mkdir()
            runtime_parent_target.mkdir()
            runtime_parent_workspaces = runtime_parent_project / "workspaces"
            if os.name == "nt":
                create_windows_junction(runtime_parent_workspaces, runtime_parent_target)
            else:
                os.symlink(runtime_parent_target, runtime_parent_workspaces, target_is_directory=True)
            try:
                require_rejected(
                    "import runtime parent link",
                    lambda: import_runtime_root(runtime_parent_project, user_key, workspace_key),
                    "不安全链接",
                )
            finally:
                if os.name == "nt":
                    runtime_parent_workspaces.rmdir()
                else:
                    runtime_parent_workspaces.unlink()

            runtime_direct_project = project_root / "runtime-direct-project"
            runtime_direct_target = project_root / "runtime-direct-target"
            runtime_direct_workspaces = runtime_direct_project / "workspaces"
            runtime_direct_workspaces.mkdir(parents=True)
            runtime_direct_target.mkdir()
            runtime_direct_link = runtime_direct_workspaces / ".import-runtime"
            if os.name == "nt":
                create_windows_junction(runtime_direct_link, runtime_direct_target)
            else:
                os.symlink(runtime_direct_target, runtime_direct_link, target_is_directory=True)
            try:
                require_rejected(
                    "import runtime direct link",
                    lambda: import_runtime_root(runtime_direct_project, user_key, workspace_key),
                    "不安全链接",
                )
            finally:
                if os.name == "nt":
                    runtime_direct_link.rmdir()
                else:
                    runtime_direct_link.unlink()

            runtime_broken_project = project_root / "runtime-broken-project"
            runtime_broken_target = project_root / "runtime-broken-target"
            runtime_broken_workspaces = runtime_broken_project / "workspaces"
            runtime_broken_workspaces.mkdir(parents=True)
            runtime_broken_target.mkdir()
            runtime_broken_link = runtime_broken_workspaces / ".import-runtime"
            if os.name == "nt":
                create_windows_junction(runtime_broken_link, runtime_broken_target)
            else:
                os.symlink(runtime_broken_target, runtime_broken_link, target_is_directory=True)
            runtime_broken_target.rmdir()
            try:
                require_rejected(
                    "import runtime broken link",
                    lambda: import_runtime_root(runtime_broken_project, user_key, workspace_key),
                    "不安全链接",
                )
            finally:
                if os.name == "nt":
                    runtime_broken_link.rmdir()
                else:
                    runtime_broken_link.unlink()

            snapshot_path = None
            with _connector_file_snapshot(config, **options) as sealed_snapshot:
                snapshot, snapshot_digest = sealed_snapshot
                snapshot_path = snapshot
                expected_scope = project_root / "tmp" / "connector-snapshots" / user_key / workspace_key
                if not snapshot.is_relative_to(expected_scope):
                    raise AssertionError("connector snapshot was not isolated by both workspace keys")
                if snapshot.read_bytes() != allowed_file.read_bytes():
                    raise AssertionError("connector snapshot content changed")
                _assert_connector_snapshot_digest(snapshot, snapshot_digest)
                tampered_snapshot = b"x" * snapshot.stat().st_size
                try:
                    snapshot.write_bytes(tampered_snapshot)
                except PermissionError:
                    _assert_connector_snapshot_digest(snapshot, snapshot_digest)
                else:
                    require_rejected(
                        "tampered sealed snapshot",
                        lambda: _assert_connector_snapshot_digest(snapshot, snapshot_digest),
                    )
            if snapshot_path is None or snapshot_path.exists() or snapshot_path.parent.exists():
                raise AssertionError("connector snapshot was not removed after use")

            crashed_snapshot = expected_scope / f".connector-snapshot-{uuid.uuid4().hex}"
            crashed_snapshot.mkdir()
            crashed_snapshot_file = crashed_snapshot / "crashed.csv"
            crashed_snapshot_file.write_bytes(b"crashed snapshot")
            with _connector_file_snapshot(config, **options):
                if not crashed_snapshot.exists():
                    raise AssertionError("fresh connector snapshot crash remnant was reclaimed too early")
            original_snapshot_ttl = connector_sync_module.CONNECTOR_SNAPSHOT_TTL_SECONDS
            connector_sync_module.CONNECTOR_SNAPSHOT_TTL_SECONDS = -60
            try:
                with _connector_file_snapshot(config, **options):
                    pass
            finally:
                connector_sync_module.CONNECTOR_SNAPSHOT_TTL_SECONDS = original_snapshot_ttl
            if crashed_snapshot.exists():
                raise AssertionError("expired connector snapshot crash remnant was not reclaimed")

            run_trusted_directory_race_regressions(
                project_root,
                user_key=user_key,
                workspace_key=workspace_key,
                allowed_file=allowed_file,
                external_base=external_base,
                external_file=external_file,
            )

            connection_resources = ExitStack()
            connection = connection_resources.enter_context(
                duckdb_workspace_fixture(project_root, "connector-sync")
            )
            try:
                ensure_connector_table(connection)
                connector_key = "snapshot-import-tamper"
                connection.execute(
                    'INSERT INTO "数据连接器" '
                    '("连接器键", "连接器名称", "连接器类型", "提供方", "状态", '
                    '"配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间") '
                    "VALUES (?, ?, 'file', '', 'active', ?, '{}', '', 0, ?, ?)",
                    (
                        connector_key,
                        "snapshot import tamper",
                        json.dumps({"filePath": str(allowed_file), "importMode": "create"}),
                        "2026-08-26T00:00:00",
                        "2026-08-26T00:00:00",
                    ),
                )
                connection.commit()
                original_prepare = connector_sync_module.prepare_synchronous_import_job
                tamper_injected = [False]
                tamper_blocked = [False]

                def tampering_prepare(active_connection, **kwargs):
                    snapshot_source = Path(kwargs["source_path"])
                    snapshot_bytes = snapshot_source.read_bytes()
                    tampered_bytes = snapshot_bytes.replace(b"1,2", b"9,8")
                    if tampered_bytes == snapshot_bytes or len(tampered_bytes) != len(snapshot_bytes):
                        raise AssertionError("snapshot import tamper setup was not same-size")
                    tamper_injected[0] = True
                    try:
                        snapshot_source.write_bytes(tampered_bytes)
                    except PermissionError:
                        tamper_blocked[0] = True
                    return original_prepare(active_connection, **kwargs)

                connector_sync_module.prepare_synchronous_import_job = tampering_prepare
                try:
                    snapshot_tamper_error = None
                    try:
                        prepare_connector_sync(
                            connector_key,
                            connection=connection,
                            request_key="snapshot-import-tamper-request",
                            **options,
                        )
                    except ValueError as error:
                        snapshot_tamper_error = error
                finally:
                    connector_sync_module.prepare_synchronous_import_job = original_prepare
                if not tamper_injected[0]:
                    raise AssertionError("snapshot import tamper regression did not run")
                if tamper_blocked[0]:
                    if snapshot_tamper_error is not None:
                        raise AssertionError("blocked snapshot tamper unexpectedly failed import") from snapshot_tamper_error
                elif snapshot_tamper_error is None or "导入期间发生变化" not in str(snapshot_tamper_error):
                    raise AssertionError("snapshot digest mismatch was not rejected")
                failed_job = connection.execute(
                    'SELECT "任务键", "状态", "阶段" FROM "导入执行任务"'
                ).fetchone()
                if failed_job is None:
                    raise AssertionError("snapshot tamper regression did not persist an import job")
                if tamper_blocked[0]:
                    if failed_job["状态"] != "committing" or failed_job["阶段"] != "committing":
                        raise AssertionError("blocked snapshot tamper did not leave a valid prepared job")
                else:
                    if failed_job["状态"] != "failed" or failed_job["阶段"] != "failed":
                        raise AssertionError("snapshot digest mismatch did not durably fail the import job")
                    failed = import_job_runtime_module.get_import_job(
                        connection,
                        str(failed_job["任务键"]),
                        user_key,
                        workspace_key,
                    )
                    require_rejected(
                        "failed snapshot import commit",
                        lambda: connector_sync_module.commit_synchronous_import_job(
                            connection,
                            project_root=project_root,
                            user_workspace_key=user_key,
                            workspace_key=workspace_key,
                            job_key=str(failed["jobKey"]),
                            plan_digest=str(failed.get("planDigest") or ""),
                            request_key="snapshot-import-tamper-request",
                            source=f"connector:{connector_key}",
                        ),
                        "不在可提交状态",
                    )

                stage_tamper_request = "persisted-upload-stage-tamper-request"
                stage_upload_request = f"{connector_import_request_key(stage_tamper_request)}:upload"
                original_stage = import_dashboard_data_module.stage_uploaded_table
                stage_tamper_injected = [False]
                stage_tamper_blocked = [False]

                def tampering_stage(active_connection, staging_table, filename, content, *args, **kwargs):
                    upload_row = active_connection.execute(
                        'SELECT "存储路径" FROM "导入上传暂存" '
                        'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "上传请求键" = ?',
                        (user_key, workspace_key, stage_upload_request),
                    ).fetchone()
                    if upload_row is None:
                        raise AssertionError("persisted upload tamper setup could not find the upload")
                    persisted_upload = Path(str(upload_row["存储路径"]))
                    original_bytes = persisted_upload.read_bytes()
                    tampered_bytes = original_bytes.replace(b"1,2", b"9,8")
                    if tampered_bytes == original_bytes or len(tampered_bytes) != len(original_bytes):
                        raise AssertionError("persisted upload tamper setup was not same-size")
                    stage_tamper_injected[0] = True
                    try:
                        persisted_upload.write_bytes(tampered_bytes)
                    except PermissionError:
                        stage_tamper_blocked[0] = True
                        raise
                    return original_stage(
                        active_connection,
                        staging_table,
                        filename,
                        content,
                        *args,
                        **kwargs,
                    )

                import_dashboard_data_module.stage_uploaded_table = tampering_stage
                try:
                    require_rejected(
                        "persisted upload changed immediately before staging",
                        lambda: prepare_connector_sync(
                            connector_key,
                            connection=connection,
                            request_key=stage_tamper_request,
                            **options,
                        ),
                        "无法安全处理",
                    )
                finally:
                    import_dashboard_data_module.stage_uploaded_table = original_stage
                if not stage_tamper_injected[0]:
                    raise AssertionError("persisted upload stage tamper regression did not run")
                if os.name == "nt" and not stage_tamper_blocked[0]:
                    raise AssertionError("Windows persisted upload replacement was not blocked before staging")
                stage_failed_job = connection.execute(
                    'SELECT "任务键", "状态", "阶段", "计划摘要" FROM "导入执行任务" '
                    'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND "请求幂等键" = ?',
                    (
                        user_key,
                        workspace_key,
                        connector_import_request_key(stage_tamper_request),
                    ),
                ).fetchone()
                if (
                    stage_failed_job is None
                    or stage_failed_job["状态"] != "failed"
                    or stage_failed_job["阶段"] != "failed"
                ):
                    raise AssertionError("persisted upload replacement did not durably fail the import job")
                require_rejected(
                    "failed replaced-upload import commit",
                    lambda: connector_sync_module.commit_synchronous_import_job(
                        connection,
                        project_root=project_root,
                        user_workspace_key=user_key,
                        workspace_key=workspace_key,
                        job_key=str(stage_failed_job["任务键"]),
                        plan_digest=str(stage_failed_job["计划摘要"] or ""),
                        request_key=stage_tamper_request,
                        source=f"connector:{connector_key}",
                    ),
                    "不在可提交状态",
                )
            finally:
                connection_resources.close()

            hard_link = scope_root / "connector_path_hard_link.csv"
            os.link(outside_file, hard_link)
            try:
                require_rejected(
                    "cross-boundary hard link",
                    lambda: read_connector_file({"filePath": str(hard_link)}, **options),
                    "hard link",
                )
            finally:
                hard_link.unlink(missing_ok=True)

            broken_symlink = scope_root / "connector_path_broken_symlink.csv"
            try:
                os.symlink(scope_root / "missing-target.csv", broken_symlink)
            except (NotImplementedError, OSError):
                if os.name != "nt":
                    raise
            else:
                try:
                    if broken_symlink.exists():
                        raise AssertionError("broken symlink setup unexpectedly has a live target")
                    require_rejected(
                        "broken symlink",
                        lambda: resolve_file_path(str(broken_symlink), **options),
                        "不安全链接",
                    )
                finally:
                    broken_symlink.unlink(missing_ok=True)

            original_trusted_open = safe_file_runtime_module.TrustedDirectory.open_file
            allowed_parent_metadata = allowed_file.parent.stat()
            allowed_parent_identity = (
                int(allowed_parent_metadata.st_dev),
                int(allowed_parent_metadata.st_ino),
            )

            def redirected_open(directory, name):
                if name == allowed_file.name and directory.identity == allowed_parent_identity:
                    flags = os.O_RDONLY | int(getattr(os, "O_BINARY", 0))
                    return os.open(outside_file, flags)
                return original_trusted_open(directory, name)

            def open_replaced_source() -> None:
                with _connector_file_snapshot(config, **options):
                    pass

            safe_file_runtime_module.TrustedDirectory.open_file = redirected_open
            try:
                require_rejected(
                    "open-time path replacement",
                    open_replaced_source,
                    "被替换",
                )
            finally:
                safe_file_runtime_module.TrustedDirectory.open_file = original_trusted_open

            volatile_file = scope_root / "connector_path_concurrent_rewrite.csv"
            original_bytes = b"a,b\n" + (b"A" * (2 * 1024 * 1024))
            rewritten_bytes = b"a,b\n" + (b"B" * (2 * 1024 * 1024))
            volatile_file.write_bytes(original_bytes)
            volatile_config = {"filePath": str(volatile_file)}
            volatile_before = volatile_file.stat()
            original_read = connector_sync_module.os.read
            original_file_state = connector_sync_module._file_state
            rewrite_started = [False]
            rewrite_blocked = [False]

            def state_without_ctime(metadata):
                state = original_file_state(metadata)
                return (*state[:4], state[5])

            def rewrite_after_first_chunk(descriptor: int, size: int) -> bytes:
                chunk = original_read(descriptor, size)
                if chunk and not rewrite_started[0]:
                    rewrite_started[0] = True
                    try:
                        volatile_file.write_bytes(rewritten_bytes)
                        os.utime(
                            volatile_file,
                            ns=(volatile_before.st_atime_ns, volatile_before.st_mtime_ns),
                        )
                    except PermissionError:
                        rewrite_blocked[0] = True
                return chunk

            connector_sync_module.os.read = rewrite_after_first_chunk
            connector_sync_module._file_state = state_without_ctime
            try:
                def snapshot_concurrent_source() -> None:
                    with _connector_file_snapshot(volatile_config, **options):
                        pass

                rewrite_error = None
                try:
                    snapshot_concurrent_source()
                except ValueError as error:
                    rewrite_error = error
            finally:
                connector_sync_module.os.read = original_read
                connector_sync_module._file_state = original_file_state
            volatile_after = volatile_file.stat()
            if not rewrite_started[0]:
                raise AssertionError("concurrent rewrite regression did not run")
            if rewrite_blocked[0]:
                if rewrite_error is not None:
                    raise AssertionError("blocked concurrent rewrite unexpectedly failed snapshot") from rewrite_error
            else:
                if rewrite_error is None or "发生变化" not in str(rewrite_error):
                    raise AssertionError("same-inode same-size restored-mtime rewrite was not rejected")
                if (
                    (volatile_before.st_dev, volatile_before.st_ino) != (volatile_after.st_dev, volatile_after.st_ino)
                    or volatile_before.st_size != volatile_after.st_size
                    or volatile_before.st_mtime_ns != volatile_after.st_mtime_ns
                ):
                    raise AssertionError("concurrent rewrite setup did not preserve inode, size, and mtime")
            if len(_file_state(volatile_before)) != 6 or _file_state(volatile_before)[4] != volatile_before.st_ctime_ns:
                raise AssertionError("connector file state must include ctime_ns")

            if os.name == "nt":
                junction_target = scope_root / "junction-target"
                junction_target.mkdir()
                (junction_target / "junction.csv").write_text("a,b\n3,4\n", encoding="utf-8")
                junction = scope_root / "connector-junction"
                create_windows_junction(junction, junction_target)
                try:
                    require_rejected(
                        "Windows reparse-point junction",
                        lambda: resolve_file_path(str(junction / "junction.csv"), **options),
                        "不安全链接",
                    )
                finally:
                    junction.rmdir()

                broken_target = scope_root / "broken-junction-target"
                broken_target.mkdir()
                broken_junction = scope_root / "connector-broken-junction"
                create_windows_junction(broken_junction, broken_target)
                broken_target.rmdir()
                try:
                    if broken_junction.exists():
                        raise AssertionError("broken junction setup unexpectedly has a live target")
                    require_rejected(
                        "Windows broken reparse-point junction",
                        lambda: resolve_file_path(str(broken_junction / "missing.csv"), **options),
                        "不安全链接",
                    )
                finally:
                    broken_junction.rmdir()
    finally:
        os.environ.pop(ALLOWED_DIRS_ENV, None)
        if old_env is not None:
            os.environ[ALLOWED_DIRS_ENV] = old_env


if __name__ == "__main__":
    main()

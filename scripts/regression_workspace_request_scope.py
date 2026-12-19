from __future__ import annotations

import sys
import tempfile
import threading
from contextlib import closing
from http.client import HTTPException
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dashboard_server
import local_http
import bi_cli
import storage_engine as storage_engine_module
import workspace_registry as workspace_registry_module
import workspace_service_probe
from operation_runtime import OperationConflict, ProcessBackend, TaskSpec
from runtime_dependencies import load_duckdb
from scripts.coding_agent_manage_user_workspace_password import (
    CodingAgentWorkspacePasswordError,
    require_offline_coding_agent_maintenance_window,
)
from scripts.coding_agent_migrate_workspace_storage import (
    CodingAgentStorageMigrationError,
    require_offline_coding_agent_storage_window,
)
from settings_registry import save_setting_overrides
from web_agent import operation_handlers as web_agent_operation_handlers
from workspace_database import WorkspaceStorageDescriptor, connect_workspace_database
from workspace_paths import abcd_project_root_digest
from workspace_registry import create_workspace, resolve_workspace_storage_path, set_workspace_status


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONTROLLED_DUCKDB = load_duckdb(PROJECT_ROOT)
storage_engine_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
workspace_registry_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB


def open_fixture_database(
    database_path: Path,
    workspace_key: str,
):
    return connect_workspace_database(
        WorkspaceStorageDescriptor("duckdb", database_path, "user-main", workspace_key),
        purpose="workspace-request-scope-regression",
        project_root=PROJECT_ROOT,
    )


def read_value() -> int:
    with closing(dashboard_server.open_connection()) as connection:
        return int(connection.execute('SELECT "值" FROM "业务数据"').fetchone()[0])


with tempfile.TemporaryDirectory(prefix="abcd-request-scope-") as temporary:
    root = Path(temporary)
    main_db = root / "financial_reports.sqlite"
    main_db.touch()
    main_workspace_db = root / "workspaces" / "user-main" / "main" / "workspace.duckdb"
    main_workspace_db.parent.mkdir(parents=True, exist_ok=True)
    CONTROLLED_DUCKDB.connect(str(main_workspace_db)).close()
    with closing(open_fixture_database(main_workspace_db, "main")) as connection:
        connection.execute('CREATE TABLE "业务数据" ("值" INTEGER)')
        connection.execute('INSERT INTO "业务数据" VALUES (7)')
        connection.commit()

    sandbox = create_workspace(root, main_db, "请求隔离沙盒", mode="clone")
    _, sandbox_db = resolve_workspace_storage_path(root, main_db, sandbox["key"])
    with closing(open_fixture_database(sandbox_db, sandbox["key"])) as connection:
        connection.execute('UPDATE "业务数据" SET "值" = 99')
        connection.commit()

    original_root = dashboard_server.ROOT
    original_default = dashboard_server.DB_PATH
    dashboard_server.ROOT = root
    dashboard_server.DB_PATH = main_db
    user_workspace_key = dashboard_server.active_user_workspace_key()
    main_scope = (
        str(main_workspace_db.resolve()),
        user_workspace_key,
        dashboard_server.DEFAULT_WORKSPACE_KEY,
    )
    sandbox_scope = (
        str(sandbox_db.resolve()),
        user_workspace_key,
        sandbox["key"],
    )
    try:
        assert read_value() == 7

        def request_scope_handler() -> dashboard_server.DashboardHandler:
            handler = object.__new__(dashboard_server.DashboardHandler)
            handler._workspace_context_tokens = []
            handler._web_agent_context_manager = None
            handler._request_actor = "local-owner"
            handler._request_role = "owner"
            handler.headers = {}
            handler.command = "POST"
            handler.close_connection = False
            handler.responses = []
            handler.send_json = lambda payload, status=200: handler.responses.append((status, payload))
            return handler

        class ScopeHeaders(dict[str, str]):
            def __init__(self, pairs: list[tuple[str, str]]):
                super().__init__()
                self._values: dict[str, list[str]] = {}
                for name, value in pairs:
                    self._values.setdefault(name.lower(), []).append(value)
                    self.setdefault(name, value)

            def get_all(self, name: str) -> list[str]:
                return list(self._values.get(name.lower(), []))

            def get(self, name: str, default: str | None = None) -> str | None:
                values = self._values.get(name.lower(), [])
                return values[0] if values else default

        get_policy_handler = request_scope_handler()
        get_policy_handler.command = "GET"
        assert get_policy_handler.workspace_scope_policy("/api/user-workspaces") == "none"
        assert get_policy_handler.workspace_scope_policy("/api/app-bootstrap") == "bootstrap"
        assert get_policy_handler.workspace_scope_policy("/api/workspaces") == "user"
        assert get_policy_handler.workspace_scope_policy("/api/dashboard-data") == "full"

        bootstrap_scope_handler = request_scope_handler()
        bootstrap_scope_handler.command = "GET"
        assert bootstrap_scope_handler.validate_api_workspace_scope("/api/app-bootstrap")
        assert bootstrap_scope_handler.responses == []

        required_scope_handler = request_scope_handler()
        assert not required_scope_handler.validate_api_workspace_scope("/api/preferences")
        assert required_scope_handler.responses[-1] == (
            400,
            {"error": "请求必须明确提供工作区作用域", "code": "WORKSPACE_SCOPE_REQUIRED"},
        )
        assert required_scope_handler.close_connection is True

        duplicate_scope_handler = request_scope_handler()
        duplicate_scope_handler.headers = ScopeHeaders([
            ("X-BI-User-Workspace-Key", user_workspace_key),
            ("X-BI-User-Workspace-Key", "other-user"),
            ("X-BI-Workspace-Key", dashboard_server.DEFAULT_WORKSPACE_KEY),
        ])
        assert not duplicate_scope_handler.validate_api_workspace_scope("/api/preferences")
        assert duplicate_scope_handler.responses[-1][1]["code"] == "WORKSPACE_SCOPE_INVALID"

        valid_scope_handler = request_scope_handler()
        valid_scope_handler.headers = ScopeHeaders([
            ("X-BI-User-Workspace-Key", user_workspace_key),
            ("X-BI-Workspace-Key", sandbox["key"]),
        ])
        assert valid_scope_handler.validate_api_workspace_scope("/api/preferences")
        assert valid_scope_handler.requested_user_workspace_key() == user_workspace_key
        assert valid_scope_handler.requested_workspace_key() == sandbox["key"]

        mismatched_user_path_handler = request_scope_handler()
        mismatched_user_path_handler.headers = ScopeHeaders([
            ("X-BI-User-Workspace-Key", "other-user"),
        ])
        encoded_user_key = user_workspace_key.replace("-", "%2D", 1)
        assert not mismatched_user_path_handler.validate_api_workspace_scope(
            f"/api/user-workspaces/{encoded_user_key}/password"
        )
        assert mismatched_user_path_handler.responses[-1][1]["code"] == "WORKSPACE_SCOPE_INVALID"

        activation_handler = request_scope_handler()
        try:
            assert activation_handler.activate_workspace_context(
                user_workspace_key,
                dashboard_server.DEFAULT_WORKSPACE_KEY,
            )
            assert dashboard_server.active_workspace_key() == dashboard_server.DEFAULT_WORKSPACE_KEY
            assert dashboard_server.active_db_path().resolve() == main_workspace_db.resolve()
            assert len(activation_handler._workspace_context_tokens) == 5
            main_receipt = dashboard_server.current_web_agent_context_receipt()
            assert main_receipt and main_receipt["scope"] == {
                "userWorkspaceKey": user_workspace_key,
                "workspaceKey": dashboard_server.DEFAULT_WORKSPACE_KEY,
            }

            assert activation_handler.activate_workspace_context(user_workspace_key, sandbox["key"])
            assert dashboard_server.active_workspace_key() == sandbox["key"]
            assert dashboard_server.active_db_path().resolve() == sandbox_db.resolve()
            assert len(activation_handler._workspace_context_tokens) == 5
            sandbox_receipt = dashboard_server.current_web_agent_context_receipt()
            assert sandbox_receipt and sandbox_receipt["scope"] == {
                "userWorkspaceKey": user_workspace_key,
                "workspaceKey": sandbox["key"],
            }

            assert not activation_handler.activate_workspace_context(user_workspace_key, "missing-workspace")
            assert activation_handler._workspace_context_tokens == []
            assert activation_handler._web_agent_context_manager is None
            assert dashboard_server.current_web_agent_context_receipt() is None
            assert dashboard_server.active_workspace_key() == dashboard_server.DEFAULT_WORKSPACE_KEY
            assert dashboard_server.active_db_path().resolve() == main_workspace_db.resolve()
            assert activation_handler.responses[-1][0] == 400
        finally:
            activation_handler.clear_workspace_context()

        cleanup_handler = request_scope_handler()
        original_handle_one_request = local_http.SimpleHTTPRequestHandler.handle_one_request

        def activate_then_fail(handler: dashboard_server.DashboardHandler) -> None:
            assert handler.activate_workspace_context(user_workspace_key, sandbox["key"])
            assert dashboard_server.current_web_agent_context_receipt() is not None
            raise RuntimeError("injected request dispatch failure")

        local_http.SimpleHTTPRequestHandler.handle_one_request = activate_then_fail
        try:
            try:
                dashboard_server.DashboardHandler.handle_one_request(cleanup_handler)
            except RuntimeError as error:
                assert str(error) == "injected request dispatch failure"
            else:
                raise AssertionError("request cleanup regression did not raise the injected failure")
        finally:
            local_http.SimpleHTTPRequestHandler.handle_one_request = original_handle_one_request
        assert cleanup_handler._workspace_context_tokens == []
        assert cleanup_handler._web_agent_context_manager is None
        assert dashboard_server.current_web_agent_context_receipt() is None
        assert dashboard_server.active_workspace_key() == dashboard_server.DEFAULT_WORKSPACE_KEY
        assert dashboard_server.active_db_path().resolve() == main_workspace_db.resolve()

        main_scheduler = dashboard_server.web_agent_scheduler(
            main_workspace_db,
            dashboard_server.active_user_workspace_key(),
            dashboard_server.DEFAULT_WORKSPACE_KEY,
        )
        assert main_scheduler.durable_store.database_path == main_workspace_db.resolve()
        assert main_scheduler.durable_store.user_workspace_key == dashboard_server.active_user_workspace_key()
        assert main_scheduler.durable_store.workspace_key == dashboard_server.DEFAULT_WORKSPACE_KEY
        assert main_scheduler.backends["thread"].trusted_context["databasePath"] == str(main_workspace_db.resolve())
        assert main_scheduler.backends["thread"].trusted_context["workspaceKey"] == dashboard_server.DEFAULT_WORKSPACE_KEY
        token_key = dashboard_server.ACTIVE_WORKSPACE_KEY.set(sandbox["key"])
        token_path = dashboard_server.ACTIVE_WORKSPACE_DB_PATH.set(sandbox_db)
        token_descriptor = dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.set(
            WorkspaceStorageDescriptor("duckdb", sandbox_db, user_workspace_key, sandbox["key"])
        )
        token_info = dashboard_server.ACTIVE_WORKSPACE_INFO.set(sandbox)
        try:
            assert dashboard_server.active_workspace_key() == sandbox["key"]
            assert dashboard_server.active_db_path().resolve() == sandbox_db.resolve()
            assert read_value() == 99
            sandbox_scheduler = dashboard_server.web_agent_scheduler(
                sandbox_db,
                dashboard_server.active_user_workspace_key(),
                sandbox["key"],
            )
            assert sandbox_scheduler is not main_scheduler
            assert sandbox_scheduler.durable_store.database_path == sandbox_db.resolve()
            assert sandbox_scheduler.durable_store.user_workspace_key == dashboard_server.active_user_workspace_key()
            assert sandbox_scheduler.durable_store.workspace_key == sandbox["key"]
            trusted_context = sandbox_scheduler.backends["thread"].trusted_context
            assert trusted_context["databasePath"] == str(sandbox_db.resolve())
            assert trusted_context["workspaceKey"] == sandbox["key"]
        finally:
            dashboard_server.ACTIVE_WORKSPACE_INFO.reset(token_info)
            dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.reset(token_descriptor)
            dashboard_server.ACTIVE_WORKSPACE_DB_PATH.reset(token_path)
            dashboard_server.ACTIVE_WORKSPACE_KEY.reset(token_key)
        with dashboard_server.WEB_AGENT_INITIALIZE_LOCK:
            dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.update(
                {main_scope, sandbox_scope}
            )
        alternate_identity = (*sandbox_scope, "alternate-pack")
        with dashboard_server.WEB_AGENT_SCHEDULER_LOCK:
            dashboard_server.WEB_AGENT_SCHEDULERS[alternate_identity] = sandbox_scheduler

        archive_holds_workspace_lock = threading.Event()
        release_archive = threading.Event()
        archive_finished = threading.Event()
        submit_started = threading.Event()
        submit_finished = threading.Event()
        archive_errors: list[Exception] = []
        submit_errors: list[Exception] = []

        def hold_archive_after_mutation(_workspace: object) -> None:
            archive_holds_workspace_lock.set()
            if not release_archive.wait(timeout=5):
                raise TimeoutError("archive race regression did not release the workspace lifecycle lock")

        def archive_workspace() -> None:
            try:
                set_workspace_status(
                    root,
                    main_db,
                    sandbox["key"],
                    "archived",
                    expected_user_workspace_key=dashboard_server.active_user_workspace_key(),
                    request_key="request-scope-archive-race",
                    after_mutation=hold_archive_after_mutation,
                )
            except Exception as error:
                archive_errors.append(error)
            finally:
                archive_finished.set()

        def submit_during_archive() -> None:
            submit_started.set()
            try:
                sandbox_scheduler.submit(TaskSpec.create(
                    operation_key="archive-race-submit",
                    user_workspace_key=dashboard_server.active_user_workspace_key(),
                    workspace_key=sandbox["key"],
                    kind="archive-race",
                    payload={},
                    persistence_policy="memory",
                    actor="local-owner",
                    role="owner",
                ))
            except Exception as error:
                submit_errors.append(error)
            finally:
                submit_finished.set()

        archive_thread = threading.Thread(target=archive_workspace)
        submit_thread = threading.Thread(target=submit_during_archive)
        submit_thread_started = False
        archive_thread.start()
        try:
            assert archive_holds_workspace_lock.wait(timeout=2)
            submit_thread.start()
            submit_thread_started = True
            assert submit_started.wait(timeout=2)
            assert not submit_finished.wait(timeout=0.2)
        finally:
            release_archive.set()
            archive_thread.join(timeout=2)
            if submit_thread_started:
                submit_thread.join(timeout=2)
        assert archive_finished.is_set()
        assert not archive_thread.is_alive()
        assert submit_finished.is_set()
        assert not submit_thread.is_alive()
        assert archive_errors == []
        assert len(submit_errors) == 1 and isinstance(submit_errors[0], OperationConflict)
        stopped = dashboard_server.shutdown_web_agent_schedulers_for_workspace(
            sandbox_db,
            dashboard_server.active_user_workspace_key(),
            sandbox["key"],
        )
        assert stopped == 1
        with dashboard_server.WEB_AGENT_SCHEDULER_LOCK:
            remaining_identities = tuple(dashboard_server.WEB_AGENT_SCHEDULERS)
        assert any(identity[:3] == main_scope for identity in remaining_identities)
        assert all(identity[:3] != sandbox_scope for identity in remaining_identities)
        assert main_scope in dashboard_server.WEB_AGENT_INITIALIZED_SCOPES
        assert sandbox_scope not in dashboard_server.WEB_AGENT_INITIALIZED_SCOPES
        assert read_value() == 7

        with closing(open_fixture_database(
            main_workspace_db, dashboard_server.DEFAULT_WORKSPACE_KEY,
        )) as connection:
            dashboard_server.ensure_web_agent_tables(connection)
            connection.commit()

        selected_schedulers = []
        observed_packs = []
        choose_scheduler = dashboard_server.web_agent_scheduler

        def update_settings_after_scheduler_selection(*args, **kwargs):
            scheduler = choose_scheduler(*args, **kwargs)
            selected_schedulers.append(scheduler)
            if len(selected_schedulers) == 1:
                save_setting_overrides(
                    root, main_db, "other-user", "other-workspace", "global",
                    {"domainEnhancementPackKey": "apparel-ecommerce"},
                )
            return scheduler

        def record_worker_receipt(_context, _payload, *, web_agent_context_receipt, **_kwargs):
            observed_packs.append((web_agent_context_receipt["domainPack"] or {}).get("packKey"))
            return {}

        def submit_web_agent_run():
            handler = request_scope_handler()
            assert handler.activate_workspace_context(user_workspace_key, dashboard_server.DEFAULT_WORKSPACE_KEY)
            handler.read_json_body = lambda: {"prompt": "工作区上下文测试"}
            try:
                handler.create_web_agent_run()
            finally:
                handler.clear_workspace_context()
            assert len(handler.responses) == 1
            status, response = handler.responses[0]
            assert status == 202, response
            return selected_schedulers[-1].wait(
                user_workspace_key,
                dashboard_server.DEFAULT_WORKSPACE_KEY,
                response["agentRun"]["runKey"],
                actor="local-owner",
                role="owner",
                timeout=5,
            )

        with (
            patch.object(dashboard_server, "web_agent_scheduler", update_settings_after_scheduler_selection),
            patch.object(web_agent_operation_handlers, "execute_web_agent_workflow_step", record_worker_receipt),
        ):
            stale_run = submit_web_agent_run()
            assert stale_run["status"] == "failed", stale_run
            assert stale_run["error"]["code"] == "OPERATION_CONTEXT_CHANGED", stale_run
            assert not observed_packs, observed_packs
            current_run = submit_web_agent_run()
            assert current_run["status"] == "succeeded", current_run
            assert observed_packs == ["apparel-ecommerce"], observed_packs
    finally:
        dashboard_server.shutdown_web_agent_schedulers()
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.discard(main_scope)
        dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.discard(sandbox_scope)
        dashboard_server.ROOT = original_root
        dashboard_server.DB_PATH = original_default

server_text = Path(dashboard_server.__file__).read_text(encoding="utf-8")
assert 'self.headers.get("X-BI-User-Workspace-Key")' in server_text
assert 'self.headers.get("X-BI-User-Workspace-Token")' in server_text
assert 'expected_user_workspace_key=user_workspace_key' in server_text
assert 'identity = user_workspace_session_identity(user_workspace_key, token)' in server_text
assert 'self.headers.get("X-BI-Workspace-Key")' in server_text
assert 'lambda target: run_connector_sync(' in server_text
assert 'str(connector["connectorKey"]),\n                        connection=target,\n                        request_key=request_key,' in server_text
assert 'user_workspace_key=active_user_workspace_key()' in server_text
assert 'workspace_key=active_workspace_key()' in server_text
assert 'list_workspace_mutation_audit_events(' in server_text
assert 'include_global_scope=self.request_role() == "owner"' in server_text
assert 'database_path = active_db_path()' in server_text
assert 'user_workspace_key=active_user_workspace_key()' in server_text
assert 'workspace_key=workspace_key' in server_text
assert 'build_agent_ask_command' not in server_text
assert 'run_agent_ask_process' not in server_text
assert '当前工作区不能直接归档或删除，请先切换到其他工作区' in server_text
assert 'action not in {"archive", "restore", "delete"}' in server_text
assert 'delete_registered_workspace(' in server_text
transport_text = Path(local_http.__file__).read_text(encoding="utf-8")
assert issubclass(dashboard_server.DashboardHandler, local_http.LocalRequestHandler)
assert dashboard_server.DashboardHttpServer is local_http.DashboardHttpServer
assert 'class DashboardHttpServer(ThreadingHTTPServer):' in transport_text
assert 'request_queue_size = 64' in transport_text
assert 'daemon_threads = True' in transport_text
assert 'protocol_version = "HTTP/1.1"' in transport_text
assert 'self.clear_workspace_context()' in server_text
assert 'request.settimeout(HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS)' in transport_text
assert 'MAX_JSON_BODY_BYTES = bounded_environment_bytes(' in transport_text
assert '"CROSS_ORIGIN_REQUEST_REJECTED"' in transport_text
assert '"WORKSPACE_SCOPE_REQUIRED"' in server_text
assert '"WORKSPACE_SCOPE_INVALID"' in server_text
assert 'self.validate_api_workspace_scope(route)' in server_text
assert 'parser.add_argument("--host", default="127.0.0.1", type=validated_local_bind_host)' in server_text

restart_script_text = (
    Path(dashboard_server.__file__).resolve().parent / "scripts" / "restart_dashboard_server.ps1"
).read_text(encoding="utf-8")
assert '[string]$HostAddress = "127.0.0.1"' in restart_script_text
assert '0.0.0.0' not in restart_script_text


class QueuedContext:
    def __init__(self, operation_key: str) -> None:
        self.identity = ("user-main", "main", operation_key)
        self.canceled = threading.Event()

    def cancel(self) -> None:
        self.canceled.set()


process_backend = ProcessBackend(max_workers=1)
first_context = QueuedContext("first")
queued_context = QueuedContext("queued")
first_started = threading.Event()
release_first = threading.Event()
executed: list[tuple[str, str, str]] = []


def blocking_run(context: QueuedContext, _handler: object) -> None:
    executed.append(context.identity)
    first_started.set()
    release_first.wait(timeout=2)


process_backend._run = blocking_run
process_backend.submit(first_context, object())
assert first_started.wait(timeout=2)
process_backend.submit(queued_context, object())
shutdown_thread = threading.Thread(target=process_backend.shutdown)
shutdown_thread.start()
assert queued_context.canceled.wait(timeout=2)
release_first.set()
shutdown_thread.join(timeout=2)
assert not shutdown_thread.is_alive()
assert executed == [first_context.identity]


class FakeWebGuardResponse:
    def __init__(
        self,
        *,
        root_digest: str | None,
        service_identity: str | None = "ABCD",
        status: int = 200,
        body: bytes = b'{"userWorkspaces":[]}',
        read_error: Exception | None = None,
    ) -> None:
        self.root_digest = root_digest
        self.service_identity = service_identity
        self.status = status
        self.body = body
        self.read_error = read_error

    def getheader(self, name: str) -> str | None:
        if name == "X-ABCD-Service":
            return self.service_identity
        if name == "X-ABCD-Project-Root-Digest":
            return self.root_digest
        return None

    def read(self, _limit: int) -> bytes:
        if self.read_error is not None:
            raise self.read_error
        return self.body


class FakeWebGuardConnection:
    def __init__(self, response: FakeWebGuardResponse) -> None:
        self.response = response
        self.requested: tuple[str, str] | None = None

    def request(self, method: str, path: str, *, headers: dict[str, str]) -> None:
        assert headers["Connection"] == "close"
        self.requested = (method, path)

    def getresponse(self) -> FakeWebGuardResponse:
        assert self.requested == ("GET", "/api/user-workspaces")
        return self.response

    def close(self) -> None:
        pass


class FailingWebGuardConnection:
    def __init__(self, error: Exception, *, fail_at: str = "getresponse") -> None:
        self.error = error
        self.fail_at = fail_at
        self.requested: tuple[str, str] | None = None

    def request(self, method: str, path: str, *, headers: dict[str, str]) -> None:
        assert headers["Connection"] == "close"
        self.requested = (method, path)
        if self.fail_at == "request":
            raise self.error

    def getresponse(self) -> FakeWebGuardResponse:
        assert self.requested == ("GET", "/api/user-workspaces")
        raise self.error

    def close(self) -> None:
        pass


def assert_lifecycle_guard_rejects(label: str, expected_message: str) -> None:
    try:
        bi_cli.require_web_workspace_lifecycle_when_active()
    except bi_cli.CliError as error:
        assert expected_message in str(error), (label, str(error))
    else:
        raise AssertionError(f"{label} must fail closed")


def assert_maintenance_guards_reject_listener(expected_message: str) -> None:
    for guard, error_type in (
        (require_offline_coding_agent_maintenance_window, CodingAgentWorkspacePasswordError),
        (require_offline_coding_agent_storage_window, CodingAgentStorageMigrationError),
    ):
        try:
            guard()
        except error_type as error:
            assert expected_message in str(error), str(error)
        else:
            raise AssertionError(f"{guard.__name__} requires a vacant port")


original_http_connection = workspace_service_probe.HTTPConnection
original_loopback_port_probe = workspace_service_probe._loopback_port_exclusively_available
try:
    root_digest = abcd_project_root_digest(PROJECT_ROOT)
    assert abcd_project_root_digest(PROJECT_ROOT / "scripts" / "..") == root_digest
    matching_response = FakeWebGuardResponse(root_digest=root_digest)
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(matching_response)
    matching_state, _matching_detail = bi_cli.probe_abcd_web_service()
    assert matching_state == bi_cli.ABCD_WEB_SERVICE_CURRENT_REPOSITORY
    assert bi_cli.abcd_web_service_active() is True
    assert_lifecycle_guard_rejects("matching ABCD Web identity", "请改用 Web")
    assert_maintenance_guards_reject_listener("检测到本仓库")
    with patch.object(bi_cli, "ROOT", PROJECT_ROOT / "tmp" / "synthetic-probe-peer"):
        assert bi_cli.probe_abcd_web_service()[0] == bi_cli.ABCD_WEB_SERVICE_FOREIGN_REPOSITORY

    foreign_digest = "sha256:" + ("f" * 64)
    assert foreign_digest != root_digest
    foreign_response = FakeWebGuardResponse(root_digest=foreign_digest)
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(foreign_response)
    foreign_state, _foreign_detail = bi_cli.probe_abcd_web_service()
    assert foreign_state == bi_cli.ABCD_WEB_SERVICE_FOREIGN_REPOSITORY
    assert bi_cli.abcd_web_service_active() is False
    bi_cli.require_web_workspace_lifecycle_when_active()
    assert_maintenance_guards_reject_listener("检测到其他仓库")

    def unavailable_connection(*_args, **_kwargs):
        raise ConnectionRefusedError("regression: service unavailable")

    workspace_service_probe.HTTPConnection = unavailable_connection
    refused_state, _refused_detail = bi_cli.probe_abcd_web_service()
    assert refused_state == bi_cli.ABCD_WEB_SERVICE_CONNECTION_REFUSED
    assert bi_cli.abcd_web_service_active() is False
    bi_cli.require_web_workspace_lifecycle_when_active()
    require_offline_coding_agent_maintenance_window()
    require_offline_coding_agent_storage_window()

    def timeout_connection(*_args, **_kwargs):
        raise TimeoutError("regression: probe timeout")

    workspace_service_probe._loopback_port_exclusively_available = lambda _port: False
    workspace_service_probe.HTTPConnection = timeout_connection
    timeout_state, timeout_detail = bi_cli.probe_abcd_web_service()
    assert timeout_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert "超时" in timeout_detail
    assert bi_cli.abcd_web_service_active() is False
    assert_lifecycle_guard_rejects("timeout", "已拒绝 CLI 生命周期写入")

    workspace_service_probe._loopback_port_exclusively_available = lambda _port: True
    port_free_state, port_free_detail = bi_cli.probe_abcd_web_service()
    assert port_free_state == bi_cli.ABCD_WEB_SERVICE_CONNECTION_REFUSED
    assert "独占绑定" in port_free_detail
    bi_cli.require_web_workspace_lifecycle_when_active()
    workspace_service_probe._loopback_port_exclusively_available = lambda _port: False

    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FailingWebGuardConnection(
        TimeoutError("regression: request timeout"),
        fail_at="request",
    )
    request_timeout_state, request_timeout_detail = bi_cli.probe_abcd_web_service()
    assert request_timeout_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert "超时" in request_timeout_detail
    assert_lifecycle_guard_rejects("request timeout", "已拒绝 CLI 生命周期写入")

    read_timeout_response = FakeWebGuardResponse(
        root_digest=foreign_digest,
        read_error=TimeoutError("regression: response read timeout"),
    )
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(read_timeout_response)
    read_timeout_state, read_timeout_detail = bi_cli.probe_abcd_web_service()
    assert read_timeout_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert "超时" in read_timeout_detail
    assert_lifecycle_guard_rejects("response read timeout", "已拒绝 CLI 生命周期写入")

    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FailingWebGuardConnection(
        HTTPException("regression: malformed HTTP response")
    )
    protocol_state, protocol_detail = bi_cli.probe_abcd_web_service()
    assert protocol_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert "HTTP 协议异常" in protocol_detail
    assert_lifecycle_guard_rejects("HTTP protocol exception", "已拒绝 CLI 生命周期写入")

    missing_identity_response = FakeWebGuardResponse(root_digest=None, service_identity=None)
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(missing_identity_response)
    missing_identity_state, _missing_identity_detail = bi_cli.probe_abcd_web_service()
    assert missing_identity_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert_lifecycle_guard_rejects("missing service identity", "已拒绝 CLI 生命周期写入")

    untrusted_identity_response = FakeWebGuardResponse(
        root_digest=foreign_digest,
        service_identity="not-abcd",
    )
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(untrusted_identity_response)
    untrusted_identity_state, _untrusted_identity_detail = bi_cli.probe_abcd_web_service()
    assert untrusted_identity_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert_lifecycle_guard_rejects("untrusted service identity", "已拒绝 CLI 生命周期写入")

    malformed_digest_response = FakeWebGuardResponse(root_digest="sha256:foreign-repository")
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(malformed_digest_response)
    malformed_digest_state, _malformed_digest_detail = bi_cli.probe_abcd_web_service()
    assert malformed_digest_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert_lifecycle_guard_rejects("malformed root digest", "已拒绝 CLI 生命周期写入")

    invalid_payload_response = FakeWebGuardResponse(
        root_digest=foreign_digest,
        body=b'{"unexpected":true}',
    )
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(invalid_payload_response)
    invalid_payload_state, _invalid_payload_detail = bi_cli.probe_abcd_web_service()
    assert invalid_payload_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert_lifecycle_guard_rejects("invalid probe payload", "已拒绝 CLI 生命周期写入")

    malformed_json_response = FakeWebGuardResponse(
        root_digest=foreign_digest,
        body=b'{"userWorkspaces":',
    )
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(malformed_json_response)
    malformed_json_state, _malformed_json_detail = bi_cli.probe_abcd_web_service()
    assert malformed_json_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert_lifecycle_guard_rejects("malformed JSON response", "已拒绝 CLI 生命周期写入")

    oversized_response = FakeWebGuardResponse(
        root_digest=foreign_digest,
        body=b"x" * (1024 * 1024 + 1),
    )
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(oversized_response)
    oversized_state, _oversized_detail = bi_cli.probe_abcd_web_service()
    assert oversized_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert_lifecycle_guard_rejects("oversized probe response", "已拒绝 CLI 生命周期写入")

    unhealthy_response = FakeWebGuardResponse(root_digest=foreign_digest, status=503)
    workspace_service_probe.HTTPConnection = lambda *_args, **_kwargs: FakeWebGuardConnection(unhealthy_response)
    unhealthy_state, _unhealthy_detail = bi_cli.probe_abcd_web_service()
    assert unhealthy_state == workspace_service_probe.ABCD_WEB_SERVICE_INDETERMINATE
    assert_lifecycle_guard_rejects("unhealthy probe response", "已拒绝 CLI 生命周期写入")
finally:
    workspace_service_probe.HTTPConnection = original_http_connection
    workspace_service_probe._loopback_port_exclusively_available = original_loopback_port_probe

cli_text = Path(bi_cli.__file__).read_text(encoding="utf-8")
assert cli_text.count("require_web_workspace_lifecycle_when_active()") >= 4
dry_run_index = cli_text.index('if not args.yes:', cli_text.index("def command_workspace_lifecycle"))
guard_index = cli_text.index("require_web_workspace_lifecycle_when_active()", dry_run_index)
assert dry_run_index < guard_index

print("workspace request scope regression passed")

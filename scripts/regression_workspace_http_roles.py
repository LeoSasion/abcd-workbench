from __future__ import annotations

import hashlib
import json
import gc
import http.client
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import dashboard_server
import local_http
import douyin_bridge
import runtime_dependencies as runtime_dependencies_module
import storage_engine as storage_engine_module
import workspace_registry as workspace_registry_module
import workspace_snapshot_artifacts as snapshot_artifacts
from connector_sync import CONNECTOR_TABLE, ensure_connector_table, sync_connector
from import_dashboard_data import (
    SystemReferenceSourceWriteForbidden,
    merge_staged_table,
)
from import_job_schema import IMPORT_EXECUTION_JOB_TABLE
from operation_runtime import TaskHandlerDefinition, TaskHandlerRegistry, ThreadBackend
from scripts.lib.regression_fixtures import ensure_fixture_catalog_tables
from settings_registry import save_setting_overrides
from sqlite_helpers import table_exists
from runtime_dependencies import load_duckdb
from talent_map_service import ensure_talent_map_table
from web_agent.runs import create_run, get_run
from web_agent.sessions import ensure_web_agent_session_table, get_session, save_session
from workspace_database import WorkspaceStorageDescriptor, connect_workspace_database
from workspace_control_store import cli_workspace_lifecycle_request, enqueue_cli_workspace_lifecycle_request
from workspace_operation_lock import workspace_operation_lifecycle
from workspace_paths import credential_database_path
from workspace_schema import LOCAL_SECRET_TABLE
from workspace_service_probe import (
    ABCD_WEB_SERVICE_CURRENT_REPOSITORY,
    ABCD_WEB_SERVICE_FOREIGN_REPOSITORY,
    probe_abcd_web_service,
)
from workspace_registry import (
    WorkspaceMutationFailedReplay,
    WorkspaceMutationPendingRepair,
    WorkspaceMutationRepairRequired,
    create_user_workspace,
    delete_user_workspace,
    load_workspace_registry,
    resolve_workspace_storage_path,
    set_user_workspace_status,
    set_workspace_status,
    set_user_workspace_member,
    user_workspace_operation_lifecycle,
)
from workspace_snapshot import list_workspace_snapshots
from workspace_snapshot_artifacts import SNAPSHOT_MANIFEST_DIGEST_NAME
from workspace_snapshot_lifecycle import snapshot_directory


CONTROLLED_DUCKDB = load_duckdb(ROOT)
runtime_dependencies_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
storage_engine_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB
workspace_registry_module.load_duckdb = lambda _project_root=None: CONTROLLED_DUCKDB


def open_business_database(
    database_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    read_only: bool = False,
):
    return connect_workspace_database(
        WorkspaceStorageDescriptor(
            "duckdb",
            database_path,
            user_workspace_key,
            workspace_key,
        ),
        read_only=read_only,
        purpose="workspace-http-roles-regression",
        project_root=ROOT,
    )


def request_json(
    base_url: str,
    method: str,
    path: str,
    payload: object | None = None,
    *,
    user_workspace_key: str | None = "user-main",
    workspace_key: str | None = "main",
    token: str = "",
    request_key: str = "",
) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if user_workspace_key is not None:
        headers["X-BI-User-Workspace-Key"] = user_workspace_key
    if workspace_key is not None:
        headers["X-BI-Workspace-Key"] = workspace_key
    if token:
        headers["X-BI-User-Workspace-Token"] = token
    if request_key:
        headers["X-BI-Request-Key"] = request_key
    request = Request(
        f"{base_url}{path}",
        data=json.dumps(payload or {}).encode("utf-8") if method != "GET" else None,
        headers=headers,
        method=method,
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


def request_multipart(
    base_url: str,
    path: str,
    fields: dict[str, str],
    filename: str,
    content: bytes,
    *,
    user_workspace_key: str,
    workspace_key: str,
    token: str,
) -> tuple[int, dict]:
    boundary = "----abcd-system-reference-regression"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            str(value).encode("utf-8"),
            b"\r\n",
        ])
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode("utf-8"),
        b"Content-Type: text/csv\r\n\r\n",
        content,
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    request = Request(
        f"{base_url}{path}",
        data=b"".join(chunks),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "X-BI-User-Workspace-Key": user_workspace_key,
            "X-BI-Workspace-Key": workspace_key,
            "X-BI-User-Workspace-Token": token,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


def exercise_web_agent_shutdown_during_archive(base_url: str, project: Path, control: Path) -> None:
    user, primary = create_user_workspace(project, control, "Archive worker fixture", password="archive-owner")
    user_key, primary_key = user["key"], primary["key"]
    child = workspace_registry_module.create_workspace(
        project, control, "Archive worker sandbox", mode="blank",
        source_workspace_key=primary_key, user_workspace_key=user_key,
    )
    child_key = child["key"]
    status, owner = request_json(
        base_url, "POST", f"/api/user-workspaces/{user_key}/verify", {"password": "archive-owner"},
    )
    assert status == 200 and owner["role"] == "owner", owner
    scope = {"user_workspace_key": user_key, "workspace_key": primary_key, "token": owner["token"]}
    shutdown = ThreadBackend.shutdown
    parked_workers: dict[str, tuple[threading.Event, threading.Event]] = {}

    def parked_handler(context, _payload):
        started, release = parked_workers[context.identity[1]]
        started.set()
        assert release.wait(5), "archive did not reach worker shutdown"
        return {}

    handler_registry = TaskHandlerRegistry(iter([
        TaskHandlerDefinition("web-agent.ask", parked_handler, allowed_backends=frozenset({"thread"})),
    ]))

    def exercise_case(*, cli: bool, whole_user: bool) -> None:
        label = f"archive-worker-{'cli' if cli else 'http'}-{'user' if whole_user else 'sandbox'}"
        archive_key = f"{label}-archive"
        restore_key = f"{label}-restore"
        scope_keys = (primary_key, child_key) if whole_user else (child_key,)
        route = f"/api/user-workspaces/{user_key}" if whole_user else f"/api/workspaces/{child_key}"
        receipt_field = "userWorkspace" if whole_user else "workspace"
        for key in scope_keys:
            parked_workers[key] = threading.Event(), threading.Event()
        started = {key: parked_workers[key][0] for key in scope_keys}
        release = {key: parked_workers[key][1] for key in scope_keys}
        crossed = {key: threading.Event() for key in scope_keys}
        joined: list[str] = []
        inject_shutdown_failure = cli == whole_user

        @contextmanager
        def watch_worker_write(root, owner_key, key):
            if (
                owner_key == user_key and key in release and release[key].is_set()
                and threading.current_thread().name.startswith("abcd-operation")
            ):
                # Bound only the retiring worker's real write lock wait in this fixture.
                with workspace_operation_lifecycle(root, owner_key, key, timeout_seconds=0.5):
                    crossed[key].set()
                    yield
            else:
                with workspace_operation_lifecycle(root, owner_key, key):
                    yield

        def watch_shutdown(backend, wait=True):
            nonlocal inject_shutdown_failure
            key = backend.trusted_context.get("workspaceKey")
            if wait and key in release:
                intent = workspace_registry_module.workspace_mutation_intent_for_request(project, archive_key)
                assert intent and intent["status"] == "pending_repair", intent
                assert intent["sideEffectsStarted"], intent
                if inject_shutdown_failure:
                    inject_shutdown_failure = False
                    raise OSError("synthetic archive shutdown failure")
                joined.append(key)
                release[key].set()
            return shutdown(backend, wait=wait)

        def change_status(action: str, request_key: str) -> tuple[int, dict]:
            if not cli:
                return request_json(
                    base_url, "POST", route, {"action": action, "requestKey": request_key}, **scope,
                )
            enqueue_cli_workspace_lifecycle_request(
                project, request_key=request_key,
                action=f"{action}-{'user-workspace' if whole_user else 'workspace'}",
                user_workspace_key=user_key, workspace_key=None if whole_user else child_key,
                actor="local-owner", role="owner", payload={},
            )
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                response = cli_workspace_lifecycle_request(project, request_key)
                assert response is not None
                if response["status"] == "pending_repair":
                    return 503, response["error"]
                if response["status"] not in {"queued", "running"}:
                    assert response["status"] == "succeeded", response
                    assert response["result"]["executionOwner"] == "web-service", response
                    return 200, response["result"]
                time.sleep(0.025)
            raise AssertionError(f"CLI service did not settle {request_key}")

        with (
            patch.object(dashboard_server, "build_operation_handler_registry", return_value=handler_registry),
            patch.object(dashboard_server, "workspace_operation_lifecycle", watch_worker_write),
            patch.object(ThreadBackend, "shutdown", watch_shutdown),
        ):
            try:
                runs = {}
                for key in scope_keys:
                    run_scope = {**scope, "workspace_key": key}
                    status, accepted = request_json(
                        base_url, "POST", "/api/web-agent/runs",
                        {"prompt": "archive fixture", "requestId": f"{label}-{key}"}, **run_scope,
                    )
                    assert status == 202, accepted
                    assert started[key].wait(5), accepted
                    runs[key] = accepted["agentRun"]["runKey"]

                expected_repair = inject_shutdown_failure
                status, archived = change_status("archive", archive_key)
                if expected_repair:
                    assert status == 503 and archived["code"] == "WORKSPACE_MUTATION_REPAIR_REQUIRED", archived
                    read_intent = workspace_registry_module.workspace_mutation_intent_for_request
                    unfinished_archive = read_intent(project, archive_key)
                    assert unfinished_archive and unfinished_archive["status"] == "pending_repair", unfinished_archive
                    status, deferred = change_status("restore", restore_key)
                    assert status == 503 and deferred["code"] == "WORKSPACE_MUTATION_PENDING_REPAIR", deferred
                    assert read_intent(project, restore_key) is None
                    assert read_intent(project, archive_key) == unfinished_archive
                    unjoined = set(scope_keys) - set(joined)
                    assert unjoined and all(not release[key].is_set() for key in unjoined)
                    status, archived = change_status("archive", archive_key)
                assert status == 200 and archived[receipt_field]["status"] == "archived", archived
                assert sorted(joined) == sorted(scope_keys), joined
                assert all(event.is_set() for event in crossed.values()), "archive held a worker's workspace write gate while joining"
                settled = workspace_registry_module.workspace_mutation_intent_for_request(project, archive_key)
                assert settled and settled["status"] == "success", settled
                status, replayed = change_status("archive", archive_key)
                assert status == 200 and replayed[receipt_field] == archived[receipt_field], replayed
                assert sorted(joined) == sorted(scope_keys), joined

                status, restored = change_status("restore", restore_key)
                assert status == 200 and restored[receipt_field]["status"] == "active", restored
                for key, run_key in runs.items():
                    status, recovered = request_json(
                        base_url, "GET", f"/api/web-agent/runs/{run_key}", **{**scope, "workspace_key": key},
                    )
                    assert status == 200, recovered
                    run = recovered["agentRun"]
                    assert run["status"] == "failed" and run["error"]["code"] == "RUN_INTERRUPTED_BY_RESTART", run
                    assert [event["type"] for event in recovered["events"]] == ["queued", "started", "failed"]
            finally:
                for event in release.values():
                    event.set()

    exercise_case(cli=False, whole_user=False)
    exercise_case(cli=False, whole_user=True)
    stop_broker = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as broker:
        lifecycle = broker.submit(dashboard_server.run_cli_workspace_lifecycle_worker, stop_broker)
        try:
            exercise_case(cli=True, whole_user=False)
            exercise_case(cli=True, whole_user=True)
        finally:
            stop_broker.set()
        lifecycle.result(timeout=5)


with tempfile.TemporaryDirectory(prefix="abcd-workspace-http-roles-") as temporary:
    project_root = Path(temporary)
    main_db = project_root / "main.sqlite"
    main_db.touch()
    main_workspace_db = project_root / "workspaces" / "user-main" / "main" / "workspace.duckdb"
    main_workspace_db.parent.mkdir(parents=True, exist_ok=True)
    CONTROLLED_DUCKDB.connect(str(main_workspace_db)).close()
    load_workspace_registry(project_root, main_db)
    user_workspace, primary_workspace = create_user_workspace(
        project_root,
        main_db,
        "受保护部门",
        password="owner-secret",
        source_workspace_key="main",
    )
    user_key = user_workspace["key"]
    workspace_key = primary_workspace["key"]
    set_user_workspace_member(
        project_root, user_key, "finance-viewer", "财务查看者", "viewer", password="viewer-secret"
    )
    set_user_workspace_member(
        project_root, user_key, "finance-editor", "财务编辑者", "editor", password="editor-secret"
    )

    dashboard_server.ROOT = project_root
    dashboard_server.DB_PATH = main_db
    dashboard_server.USER_WORKSPACE_SESSIONS.clear()
    server = dashboard_server.DashboardHttpServer(("127.0.0.1", 0), dashboard_server.DashboardHandler)
    server.daemon_threads = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        assert dashboard_server.validated_local_bind_host("localhost") == "localhost"
        for rejected_bind in ("0.0.0.0", "192.168.1.8", "::"):
            try:
                dashboard_server.validated_local_bind_host(rejected_bind)
            except Exception as error:
                assert isinstance(error, dashboard_server.argparse.ArgumentTypeError)
            else:
                raise AssertionError(f"non-loopback bind must be rejected: {rejected_bind}")
        try:
            dashboard_server.DashboardHttpServer(("0.0.0.0", 0), dashboard_server.DashboardHandler)
        except dashboard_server.argparse.ArgumentTypeError:
            pass
        else:
            raise AssertionError("DashboardHttpServer must reject programmatic non-loopback binding")

        def raw_request(
            method: str,
            path: str,
            *,
            body: bytes | None = None,
            headers: dict[str, str] | None = None,
        ) -> tuple[int, dict]:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request(method, path, body=body, headers=headers or {})
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8") or "{}")
                return response.status, payload
            finally:
                connection.close()

        def repeated_header_request(
            method: str,
            path: str,
            headers: list[tuple[str, str]],
            *,
            body: bytes | None = None,
        ) -> tuple[int, dict]:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.putrequest(method, path)
                if body is not None:
                    connection.putheader("Content-Type", "application/json")
                    connection.putheader("Content-Length", str(len(body)))
                for name, value in headers:
                    connection.putheader(name, value)
                connection.endheaders(body)
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8") or "{}")
                return response.status, payload
            finally:
                connection.close()

        def unread_body_scope_rejection(
            content_type: str,
            content_length: int,
            scope_headers: dict[str, str],
            body: bytes = b"",
        ) -> tuple[int, dict]:
            connection = socket.create_connection(("127.0.0.1", server.server_port), timeout=5)
            try:
                request_lines = [
                    "POST /api/preferences HTTP/1.1",
                    f"Host: 127.0.0.1:{server.server_port}",
                    f"Content-Type: {content_type}",
                    f"Content-Length: {content_length}",
                    "Connection: keep-alive",
                    *(f"{name}: {value}" for name, value in scope_headers.items()),
                    "",
                    "",
                ]
                connection.sendall("\r\n".join(request_lines).encode("ascii") + body)
                chunks: list[bytes] = []
                while chunk := connection.recv(64 * 1024):
                    chunks.append(chunk)
                raw_response = b"".join(chunks)
                head, separator, body = raw_response.partition(b"\r\n\r\n")
                assert separator and head.startswith(b"HTTP/1.1 400 "), raw_response
                response_headers = {
                    name.strip().lower(): value.strip()
                    for line in head.decode("iso-8859-1").split("\r\n")[1:]
                    for name, value in [line.split(":", 1)]
                }
                assert response_headers.get("connection") == "close", response_headers
                assert len(body) == int(response_headers["content-length"]), raw_response
                return 400, json.loads(body.decode("utf-8"))
            finally:
                connection.close()

        def truncated_json_request(path: str) -> tuple[int, dict]:
            connection = socket.create_connection(("127.0.0.1", server.server_port), timeout=5)
            try:
                request_head = (
                    f"POST {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{server.server_port}\r\n"
                    "Content-Type: application/json\r\n"
                    "Content-Length: 4\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
                connection.sendall(request_head + b"{}")
                connection.shutdown(socket.SHUT_WR)
                chunks: list[bytes] = []
                while chunk := connection.recv(64 * 1024):
                    chunks.append(chunk)
                raw_response = b"".join(chunks)
                head, separator, body = raw_response.partition(b"\r\n\r\n")
                assert separator and head.startswith(b"HTTP/1.1 "), raw_response
                status = int(head.split(b" ", 2)[1])
                return status, json.loads(body.decode("utf-8") or "{}")
            finally:
                connection.close()

        def slow_json_timeout_request(path: str) -> tuple[int, dict]:
            original_idle_timeout = local_http.HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS
            local_http.HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS = 0.2
            connection = socket.create_connection(("127.0.0.1", server.server_port), timeout=5)
            try:
                request_head = (
                    f"POST {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{server.server_port}\r\n"
                    "Content-Type: application/json\r\n"
                    "Content-Length: 2\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
                connection.sendall(request_head + b"{")
                chunks: list[bytes] = []
                while chunk := connection.recv(64 * 1024):
                    chunks.append(chunk)
                raw_response = b"".join(chunks)
                head, separator, body = raw_response.partition(b"\r\n\r\n")
                assert separator and head.startswith(b"HTTP/1.1 "), raw_response
                status = int(head.split(b" ", 2)[1])
                return status, json.loads(body.decode("utf-8") or "{}")
            finally:
                local_http.HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS = original_idle_timeout
                connection.close()

        status, invalid_host = raw_request(
            "GET",
            "/api/user-workspaces",
            headers={"Host": "attacker.example"},
        )
        assert status == 403 and invalid_host["code"] == "LOCAL_SERVICE_HOST_REQUIRED", invalid_host

        status, duplicate_host = repeated_header_request(
            "GET",
            "/api/user-workspaces",
            [("Host", f"127.0.0.1:{server.server_port}")],
        )
        assert status == 403 and duplicate_host["code"] == "LOCAL_SERVICE_HOST_REQUIRED", duplicate_host

        status, invalid_origin = raw_request(
            "POST",
            "/api/user-workspaces",
            body=b"{}",
            headers={
                "Content-Type": "application/json",
                "Origin": "http://attacker.example",
            },
        )
        assert status == 403 and invalid_origin["code"] == "CROSS_ORIGIN_REQUEST_REJECTED", invalid_origin

        valid_origin = f"http://127.0.0.1:{server.server_port}"
        # Host is an authority. Only Origin can include a trailing slash.
        status, _ = raw_request("GET", "/api/user-workspaces", headers={"Origin": valid_origin + "/"})
        assert status == 200
        for host in ("localhost/", "localhost:bad", "user@localhost"):
            status, rejection = raw_request("GET", "/api/user-workspaces", headers={"Host": host})
            assert status == 403 and rejection["code"] == "LOCAL_SERVICE_HOST_REQUIRED", rejection
        for origin in (valid_origin + "/other", valid_origin.replace("http:", "https:"), "http://127.0.0.1"):
            status, rejection = raw_request("GET", "/api/user-workspaces", headers={"Origin": origin})
            assert status == 403 and rejection["code"] == "CROSS_ORIGIN_REQUEST_REJECTED", rejection

        status, duplicate_origin = repeated_header_request(
            "POST",
            "/api/user-workspaces",
            [("Origin", valid_origin), ("Origin", valid_origin)],
            body=b"{}",
        )
        assert status == 403 and duplicate_origin["code"] == "CROSS_ORIGIN_REQUEST_REJECTED", duplicate_origin

        status, transfer_encoding = repeated_header_request(
            "POST",
            "/api/user-workspaces",
            [("Transfer-Encoding", "chunked")],
            body=b"{}",
        )
        assert (
            status == 400
            and transfer_encoding["code"] == "REQUEST_BODY_TRANSFER_ENCODING_UNSUPPORTED"
        ), transfer_encoding

        status, invalid_content_type = raw_request(
            "POST",
            "/api/user-workspaces",
            body=b"{}",
            headers={"Content-Type": "text/plain"},
        )
        assert status == 415 and invalid_content_type["code"] == "REQUEST_CONTENT_TYPE_UNSUPPORTED", invalid_content_type

        status, json_route_upload_type = raw_request(
            "POST",
            "/api/user-workspaces",
            body=b"{}",
            headers={"Content-Type": "application/octet-stream"},
        )
        assert status == 415 and json_route_upload_type["code"] == "REQUEST_CONTENT_TYPE_UNSUPPORTED", json_route_upload_type

        status, upload_route_json_type = raw_request(
            "POST",
            "/api/import-uploads",
            body=b"{}",
            headers={
                "Content-Type": "application/json",
                "X-BI-User-Workspace-Key": "user-main",
                "X-BI-Workspace-Key": "main",
            },
        )
        assert status == 415 and upload_route_json_type["code"] == "REQUEST_CONTENT_TYPE_UNSUPPORTED", upload_route_json_type

        status, oversized_json = raw_request(
            "POST",
            "/api/user-workspaces",
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(local_http.MAX_JSON_BODY_BYTES + 1),
            },
        )
        assert status == 413 and oversized_json["code"] == "REQUEST_JSON_BODY_TOO_LARGE", oversized_json

        status, oversized_upload = raw_request(
            "POST",
            "/api/import-uploads",
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(local_http.MAX_UPLOAD_BODY_BYTES + 1),
                "X-BI-User-Workspace-Key": "user-main",
                "X-BI-Workspace-Key": "main",
            },
        )
        assert status == 413 and oversized_upload["code"] == "REQUEST_UPLOAD_BODY_TOO_LARGE", oversized_upload

        status, invalid_length = raw_request(
            "POST",
            "/api/user-workspaces",
            headers={"Content-Type": "application/json", "Content-Length": "-1"},
        )
        assert status == 400 and invalid_length["code"] == "REQUEST_BODY_LENGTH_INVALID", invalid_length

        status, invalid_utf8 = raw_request(
            "POST",
            "/api/user-workspaces",
            body=b'\xff\xfe',
            headers={"Content-Type": "application/json"},
        )
        assert status == 400 and invalid_utf8["code"] == "REQUEST_JSON_ENCODING_INVALID", invalid_utf8

        for non_object_json in (b"[]", b'"scalar"', b"null"):
            status, non_object_payload = raw_request(
                "POST",
                "/api/user-workspaces",
                body=non_object_json,
                headers={"Content-Type": "application/json"},
            )
            assert status == 400 and non_object_payload["code"] == "REQUEST_JSON_OBJECT_REQUIRED", non_object_payload

        status, incomplete_json = truncated_json_request("/api/user-workspaces")
        assert status == 400 and incomplete_json["code"] == "REQUEST_BODY_INCOMPLETE", incomplete_json

        status, slow_json = slow_json_timeout_request("/api/user-workspaces")
        assert status == 408 and slow_json["code"] == "REQUEST_BODY_TIMEOUT", slow_json

        class FakeHeaders(dict[str, str]):
            def get_all(self, name: str) -> list[str]:
                return [self[name]] if name in self else []

        class TimeoutBody:
            def read(self, _length: int) -> bytes:
                raise TimeoutError("regression request body timeout")

        timeout_handler = object.__new__(dashboard_server.DashboardHandler)
        timeout_handler.path = "/api/user-workspaces"
        timeout_handler.headers = FakeHeaders({
            "Content-Type": "application/json",
            "Content-Length": "2",
        })
        timeout_handler.rfile = TimeoutBody()
        timeout_handler._request_body_error_sent = False
        timeout_handler.close_connection = False
        timeout_responses: list[tuple[int, dict]] = []
        timeout_handler.send_json = lambda payload, status=200: timeout_responses.append((status, payload))
        assert timeout_handler.prepare_post_body() is False
        assert timeout_responses == [(408, {"error": "读取 JSON 请求体超时", "code": "REQUEST_BODY_TIMEOUT"})]
        assert timeout_handler.close_connection is True

        with urlopen(f"{base_url}/api/user-workspaces", timeout=5) as identity_response:
            identity_payload = json.loads(identity_response.read().decode("utf-8"))
            assert identity_response.headers["X-ABCD-Service"] == "ABCD"
            normalized_root = project_root.resolve().as_posix().casefold()
            expected_root_digest = "sha256:" + hashlib.sha256(normalized_root.encode("utf-8")).hexdigest()
            assert identity_response.headers["X-ABCD-Project-Root-Digest"] == expected_root_digest
            assert isinstance(identity_payload["userWorkspaces"], list)

        assert probe_abcd_web_service(project_root, port=server.server_port)[0] == ABCD_WEB_SERVICE_CURRENT_REPOSITORY
        assert (
            probe_abcd_web_service(project_root / "synthetic-peer", port=server.server_port)[0]
            == ABCD_WEB_SERVICE_FOREIGN_REPOSITORY
        )

        schema_transactions = []
        native_ensure_agent_tables = dashboard_server.ensure_web_agent_tables

        def count_agent_schema_check(connection):
            schema_transactions.append(connection.in_transaction)
            return native_ensure_agent_tables(connection)

        with patch.object(dashboard_server, "ensure_web_agent_tables", count_agent_schema_check):
            status, default_bootstrap = raw_request("GET", "/api/app-bootstrap")
            dashboard_status, dashboard_data = raw_request(
                "GET", "/api/dashboard-data",
                headers={"X-BI-User-Workspace-Key": "user-main", "X-BI-Workspace-Key": "main"},
            )
        assert dashboard_status == 200 and dashboard_data["workspace"]["key"] == "main", dashboard_data
        assert schema_transactions == [False, False], "each payload read prepares WebAgent schema once before its transaction"
        assert status == 200, default_bootstrap
        assert default_bootstrap["userWorkspaceRegistry"]["activeUserWorkspaceKey"] == "user-main"
        assert default_bootstrap["workspaceRegistry"]["activeWorkspaceKey"] == "main"
        status, user_scope_workspaces = raw_request(
            "GET",
            "/api/workspaces",
            headers={"X-BI-User-Workspace-Key": "user-main"},
        )
        assert status == 200, user_scope_workspaces

        def default_database_scope_guard() -> tuple[str, int]:
            with closing(open_business_database(
                main_workspace_db,
                "user-main",
                "main",
                read_only=True,
            )) as connection:
                audit_exists = connection.execute(
                    "SELECT COUNT(*) FROM duckdb_tables() WHERE table_name = '操作审计'"
                ).fetchone()[0] == 1
                audit_count = connection.execute(
                    'SELECT COUNT(*) FROM "操作审计"'
                ).fetchone()[0] if audit_exists else 0
            return hashlib.sha256(main_workspace_db.read_bytes()).hexdigest(), int(audit_count)

        default_database_before_scope_rejections = default_database_scope_guard()
        scope_rejections: list[tuple[int, dict]] = [
            raw_request("GET", "/api/dashboard-data"),
            raw_request(
                "GET",
                "/api/dashboard-data",
                headers={"X-BI-User-Workspace-Key": "user-main"},
            ),
            raw_request(
                "GET",
                "/api/dashboard-data",
                headers={"X-BI-Workspace-Key": "main"},
            ),
        ]
        for rejection in scope_rejections:
            assert rejection[0] == 400 and rejection[1]["code"] == "WORKSPACE_SCOPE_REQUIRED", rejection

        invalid_scope_rejections = [
            raw_request(
                "GET",
                "/api/dashboard-data",
                headers={
                    "X-BI-User-Workspace-Key": "",
                    "X-BI-Workspace-Key": "main",
                },
            ),
            raw_request(
                "GET",
                "/api/dashboard-data",
                headers={
                    "X-BI-User-Workspace-Key": "INVALID USER",
                    "X-BI-Workspace-Key": "main",
                },
            ),
            repeated_header_request(
                "GET",
                "/api/dashboard-data",
                [
                    ("X-BI-User-Workspace-Key", "user-main"),
                    ("X-BI-User-Workspace-Key", user_key),
                    ("X-BI-Workspace-Key", "main"),
                ],
            ),
            raw_request(
                "GET",
                "/api/dashboard-data",
                headers={
                    "X-BI-User-Workspace-Key": "user-main",
                    "X-BI-Workspace-Key": workspace_key,
                },
            ),
            raw_request(
                "GET",
                "/api/dashboard-data",
                headers={
                    "X-BI-User-Workspace-Key": "user-main",
                    "X-BI-Workspace-Key": "missing-workspace",
                },
            ),
            raw_request(
                "GET",
                f"/api/user-workspaces/{user_key.replace('-', '%2D', 1)}/members",
                headers={"X-BI-User-Workspace-Key": "user-main"},
            ),
            raw_request(
                "POST",
                "/api/preferences",
                body=b"{}",
                headers={
                    "Content-Type": "application/json",
                    "X-BI-User-Workspace-Key": "user-main",
                    "X-BI-Workspace-Key": "",
                },
            ),
            repeated_header_request(
                "POST",
                "/api/preferences",
                [
                    ("X-BI-User-Workspace-Key", "user-main"),
                    ("X-BI-Workspace-Key", "main"),
                    ("X-BI-Workspace-Key", workspace_key),
                ],
                body=b"{}",
            ),
            raw_request(
                "POST",
                "/api/preferences",
                body=b"{}",
                headers={
                    "Content-Type": "application/json",
                    "X-BI-User-Workspace-Key": "user-main",
                    "X-BI-Workspace-Key": workspace_key,
                },
            ),
            raw_request(
                "POST",
                f"/api/user-workspaces/{user_key.replace('-', '%2D', 1)}/password",
                body=b"{}",
                headers={
                    "Content-Type": "application/json",
                    "X-BI-User-Workspace-Key": "user-main",
                },
            ),
        ]
        post_scope_required_rejections = [
            raw_request(
                "POST",
                "/api/preferences",
                body=b"{}",
                headers={"Content-Type": "application/json"},
            ),
            raw_request(
                "POST",
                "/api/preferences",
                body=b"{}",
                headers={"Content-Type": "application/json", "X-BI-Workspace-Key": "main"},
            ),
        ]
        post_scope_required_rejections.extend([
            # More than the handler's read-ahead buffer. An immediate socket
            # close can otherwise reset the client before it sees the 400.
            unread_body_scope_rejection(
                "application/json", 16384, {}, b"{}".ljust(16384),
            ),
            unread_body_scope_rejection(
                "application/json",
                local_http.MAX_JSON_BODY_BYTES + 1,
                {},
            ),
            unread_body_scope_rejection(
                "multipart/form-data; boundary=unread-scope-regression",
                local_http.MAX_UPLOAD_BODY_BYTES + 1,
                {"X-BI-Workspace-Key": "main"},
            ),
        ])
        for rejection in post_scope_required_rejections:
            assert rejection[0] == 400 and rejection[1]["code"] == "WORKSPACE_SCOPE_REQUIRED", rejection
        for rejection in invalid_scope_rejections:
            assert rejection[0] == 400 and rejection[1]["code"] == "WORKSPACE_SCOPE_INVALID", rejection
        assert default_database_scope_guard() == default_database_before_scope_rejections

        status, unknown_user_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key="missing-user-workspace",
        )
        assert status == 400, unknown_user_bootstrap
        assert unknown_user_bootstrap["code"] == "WORKSPACE_SCOPE_INVALID"
        status, unknown_workspace_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key="user-main",
            workspace_key="missing-workspace",
        )
        assert status == 400, unknown_workspace_bootstrap
        assert unknown_workspace_bootstrap["code"] == "WORKSPACE_SCOPE_INVALID"
        status, empty_user_bootstrap = raw_request(
            "GET",
            "/api/app-bootstrap",
            headers={"X-BI-User-Workspace-Key": ""},
        )
        assert status == 400, empty_user_bootstrap
        assert empty_user_bootstrap["code"] == "WORKSPACE_SCOPE_INVALID"
        status, empty_workspace_bootstrap = raw_request(
            "GET",
            "/api/app-bootstrap",
            headers={
                "X-BI-User-Workspace-Key": "user-main",
                "X-BI-Workspace-Key": "",
            },
        )
        assert status == 400, empty_workspace_bootstrap
        assert empty_workspace_bootstrap["code"] == "WORKSPACE_SCOPE_INVALID"

        race_user, _ = create_user_workspace(
            project_root,
            main_db,
            "成员读取与删除竞态",
            password="race-owner-secret",
            source_workspace_key="main",
        )
        race_user_key = str(race_user["key"])
        race_token = dashboard_server.issue_user_workspace_session(race_user_key)
        race_results: list[tuple[str, int, dict]] = []

        def request_race_members() -> None:
            status, payload = request_json(
                base_url,
                "GET",
                f"/api/user-workspaces/{race_user_key}/members",
                user_workspace_key=race_user_key,
                token=race_token,
            )
            race_results.append(("members", status, payload))

        def request_race_verify() -> None:
            status, payload = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{race_user_key}/verify",
                {"memberKey": "local-owner", "password": "race-owner-secret"},
            )
            race_results.append(("verify", status, payload))

        with user_workspace_operation_lifecycle(project_root, main_db, race_user_key):
            race_threads = [
                threading.Thread(target=request_race_members),
                threading.Thread(target=request_race_verify),
            ]
            for race_thread in race_threads:
                race_thread.start()
            time.sleep(0.15)
            assert all(race_thread.is_alive() for race_thread in race_threads)
            set_user_workspace_status(
                project_root,
                main_db,
                race_user_key,
                "archived",
                request_key="regression-race-user-archive",
            )
            delete_user_workspace(
                project_root,
                main_db,
                race_user_key,
                request_key="regression-race-user-purge",
            )
        for race_thread in race_threads:
            race_thread.join(5)
            assert not race_thread.is_alive()
        assert sorted((kind, status) for kind, status, _ in race_results) == [
            ("members", 404),
            ("verify", 404),
        ], race_results
        with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
            for table in (
                "user_workspace_credentials",
                "user_workspace_members",
                "user_workspace_member_credentials",
            ):
                assert connection.execute(
                    f"SELECT 1 FROM {table} WHERE user_workspace_key = ? LIMIT 1",
                    (race_user_key,),
                ).fetchone() is None
        status, missing_password_choice = request_json(
            base_url,
            "POST",
            "/api/user-workspaces",
            {
                "name": "缺少密码选择",
                "password": "",
                "confirmPassword": "",
                "sourceWorkspaceKey": "main",
            },
            request_key="http-user-workspace-create-missing-password-choice",
        )
        assert status == 400, missing_password_choice
        status, contradictory_password_choice = request_json(
            base_url,
            "POST",
            "/api/user-workspaces",
            {
                "name": "冲突密码选择",
                "passwordMode": "none",
                "password": "must-not-be-accepted",
                "confirmPassword": "must-not-be-accepted",
                "sourceWorkspaceKey": "main",
            },
            request_key="http-user-workspace-create-conflicting-password-choice",
        )
        assert status == 400, contradictory_password_choice
        status, unprotected_user = request_json(
            base_url,
            "POST",
            "/api/user-workspaces",
            {
                "name": "明确无密码部门",
                "passwordMode": "none",
                "password": "",
                "confirmPassword": "",
                "sourceWorkspaceKey": "main",
            },
            request_key="http-user-workspace-create-without-password",
        )
        assert status == 201, unprotected_user
        assert unprotected_user["userWorkspace"]["passwordRequired"] is False
        assert unprotected_user["token"] == ""
        user_create_payload = {
            "name": "默认无领域部门",
            "passwordMode": "set",
            "password": "http-idempotency-secret",
            "confirmPassword": "http-idempotency-secret",
            "sourceWorkspaceKey": "main",
        }
        status, created_user = request_json(
            base_url,
            "POST",
            "/api/user-workspaces",
            user_create_payload,
            request_key="http-user-workspace-create-idempotent",
        )
        assert status == 201
        status, cross_user_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=created_user["token"],
        )
        assert status == 401, cross_user_bootstrap
        assert created_user["effectiveDomainEnhancementPackKey"] == "none"
        assert created_user["preferenceSettings"]["sources"]["domainEnhancementPackKey"] == "workspace"
        status, replayed_user = request_json(
            base_url,
            "POST",
            "/api/user-workspaces",
            user_create_payload,
            request_key="http-user-workspace-create-idempotent",
        )
        assert status == 201, replayed_user
        assert replayed_user["userWorkspace"]["key"] == created_user["userWorkspace"]["key"]
        assert len([
            item for item in load_workspace_registry(project_root, main_db)["userWorkspaces"]
            if item.get("name") == "默认无领域部门"
        ]) == 1
        created_user_key = created_user["userWorkspace"]["key"]
        created_user_name = created_user["userWorkspace"]["name"]
        for action, operation_key in (
            ("archive", "http-user-workspace-archive-idempotent"),
            ("restore", "http-user-workspace-restore-idempotent"),
        ):
            for _ in range(2):
                lifecycle_status, lifecycle_payload = request_json(
                    base_url,
                    "POST",
                    f"/api/user-workspaces/{created_user_key}",
                    {"action": action},
                    user_workspace_key=created_user_key,
                    token=replayed_user["token"],
                    request_key=operation_key,
                )
                assert lifecycle_status == 200, lifecycle_payload
                assert lifecycle_payload["userWorkspace"]["key"] == created_user_key

        set_user_workspace_member(
            project_root,
            created_user_key,
            "purge-owner",
            "删除恢复所有者",
            "owner",
            password="purge-owner-secret",
        )
        status, purge_owner_login = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{created_user_key}/verify",
            {"memberKey": "purge-owner", "password": "purge-owner-secret"},
        )
        assert status == 200 and purge_owner_login["role"] == "owner", purge_owner_login
        purge_owner_token = purge_owner_login["token"]
        purge_replay_proof = "purgeReplayProof_0123456789abcdefghijklmnopqrstuvwxyzABCDEF"

        created_user_children = [
            item for item in load_workspace_registry(project_root, main_db)["workspaces"]
            if item.get("userWorkspaceKey") == created_user_key
        ]
        assert len(created_user_children) == 1
        _, created_user_db = resolve_workspace_storage_path(
            project_root,
            main_db,
            created_user_children[0]["key"],
            expected_user_workspace_key=created_user_key,
        )
        created_user_sidecars = [Path(f"{created_user_db}-wal"), Path(f"{created_user_db}-shm")]
        for sidecar in created_user_sidecars:
            sidecar.write_bytes(b"http-user-purge-recovery")
        status, archived_created_user = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{created_user_key}",
            {"action": "archive"},
            user_workspace_key=created_user_key,
            token=purge_owner_token,
            request_key="http-user-workspace-archive-before-delete",
        )
        assert status == 200, archived_created_user
        archived_lifecycle_row = next(
            item
            for item in archived_created_user["userWorkspaces"]
            if item["key"] == created_user_key
        )
        assert archived_lifecycle_row["status"] == "archived"
        status, recycle_registry = request_json(base_url, "GET", "/api/user-workspaces")
        assert status == 200, recycle_registry
        assert any(
            item["key"] == created_user_key and item["status"] == "archived"
            for item in recycle_registry["userWorkspaces"]
        ), recycle_registry
        status, recycle_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key="user-main",
            workspace_key="main",
        )
        assert status == 200, recycle_bootstrap
        assert any(
            item["key"] == created_user_key and item["status"] == "archived"
            for item in recycle_bootstrap["userWorkspaceRegistry"]["userWorkspaces"]
        ), recycle_bootstrap["userWorkspaceRegistry"]
        status, archived_user_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key=created_user_key,
            workspace_key=created_user_children[0]["key"],
            token=purge_owner_token,
        )
        assert status == 409, archived_user_bootstrap
        assert archived_user_bootstrap["code"] == "USER_WORKSPACE_ARCHIVED"
        status, archived_user_full_scope = request_json(
            base_url,
            "GET",
            "/api/dashboard-data",
            user_workspace_key=created_user_key,
            workspace_key=created_user_children[0]["key"],
            token=purge_owner_token,
        )
        assert status == 400, archived_user_full_scope
        assert archived_user_full_scope["code"] == "WORKSPACE_SCOPE_INVALID"
        for confirmation_payload, request_key in (
            (
                {"action": "delete", "replayProof": purge_replay_proof},
                "http-user-workspace-delete-confirmation-missing",
            ),
            (
                {
                    "action": "delete",
                    "confirmationName": f"{created_user_name}-wrong",
                    "replayProof": purge_replay_proof,
                },
                "http-user-workspace-delete-confirmation-wrong",
            ),
            (
                {
                    "action": "delete",
                    "confirmationName": f"{created_user_name} ",
                    "replayProof": purge_replay_proof,
                },
                "http-user-workspace-delete-confirmation-whitespace",
            ),
            (
                {
                    "action": "delete",
                    "confirmationName": 123,
                    "replayProof": purge_replay_proof,
                },
                "http-user-workspace-delete-confirmation-non-string",
            ),
        ):
            rejected_status, rejected_confirmation = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{created_user_key}",
                confirmation_payload,
                user_workspace_key=created_user_key,
                token=purge_owner_token,
                request_key=request_key,
            )
            assert rejected_status == 400, rejected_confirmation
            assert rejected_confirmation["code"] == "WORKSPACE_DELETE_CONFIRMATION_MISMATCH"
            assert created_user_db.exists()
            with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
                assert connection.execute(
                    "SELECT 1 FROM workspace_mutation_intents WHERE request_key = ?",
                    (request_key,),
                ).fetchone() is None
        for rejected_proof, request_key in (
            ("", "http-user-workspace-delete-proof-missing"),
            ("short", "http-user-workspace-delete-proof-short"),
            (f"{purge_replay_proof} ", "http-user-workspace-delete-proof-whitespace"),
        ):
            rejected_status, _ = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{created_user_key}",
                {
                    "action": "delete",
                    "confirmationName": created_user_name,
                    "replayProof": rejected_proof,
                },
                user_workspace_key=created_user_key,
                token=purge_owner_token,
                request_key=request_key,
            )
            assert rejected_status == 400
            assert created_user_db.exists()
            with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
                assert connection.execute(
                    "SELECT 1 FROM workspace_mutation_intents WHERE request_key = ?",
                    (request_key,),
                ).fetchone() is None
        path_type = type(created_user_db)
        original_unlink = path_type.unlink
        injected_cleanup_failure = [False]

        def fail_user_purge_tombstone_cleanup(path: Path, missing_ok: bool = False) -> None:
            if ".deleting-" in path.name and not injected_cleanup_failure[0]:
                injected_cleanup_failure[0] = True
                raise PermissionError("regression: user purge tombstone cleanup blocked")
            original_unlink(path, missing_ok=missing_ok)

        path_type.unlink = fail_user_purge_tombstone_cleanup
        try:
            status, pending_user_delete = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{created_user_key}",
                {
                    "action": "delete",
                    "confirmationName": created_user_name,
                    "replayProof": purge_replay_proof,
                },
                user_workspace_key=created_user_key,
                token=purge_owner_token,
                request_key="http-user-workspace-delete-cleanup-retry",
            )
        finally:
            path_type.unlink = original_unlink
        assert status == 503, pending_user_delete
        assert pending_user_delete["intentStatus"] == "pending_repair"
        assert all(
            item.get("key") != created_user_key
            for item in load_workspace_registry(project_root, main_db)["userWorkspaces"]
        )
        status, deleted_user_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key=created_user_key,
            workspace_key=created_user_children[0]["key"],
            token=purge_owner_token,
        )
        assert status == 400, deleted_user_bootstrap
        assert deleted_user_bootstrap["code"] == "WORKSPACE_SCOPE_INVALID"
        with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
            stored_payload_json = connection.execute(
                "SELECT payload_json FROM workspace_mutation_intents WHERE request_key = ?",
                ("http-user-workspace-delete-cleanup-retry",),
            ).fetchone()[0]
        assert purge_replay_proof not in stored_payload_json
        assert purge_owner_token not in stored_payload_json
        stored_payload = json.loads(stored_payload_json)
        assert stored_payload["replayProofSchema"] == "abcd-user-workspace-purge-replay-proof/v1"
        assert len(stored_payload["replayProofDigest"]) == 64
        # Simulate a pending intent produced by the previous cleanup order,
        # where registry and credential rows were already gone before retry.
        with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
            connection.execute(
                "DELETE FROM user_workspace_member_credentials WHERE user_workspace_key = ?",
                (created_user_key,),
            )
            connection.execute(
                "DELETE FROM user_workspace_members WHERE user_workspace_key = ?",
                (created_user_key,),
            )
            connection.execute(
                "DELETE FROM user_workspace_credentials WHERE user_workspace_key = ?",
                (created_user_key,),
            )
            connection.commit()
        dashboard_server.USER_WORKSPACE_SESSIONS.clear()
        for rejected_proof, rejected_key, rejected_name in (
            ("", "http-user-workspace-delete-cleanup-retry", created_user_name),
            ("wrong-proof-token-with-enough-entropy-0123456789abcdef", "http-user-workspace-delete-cleanup-retry", created_user_name),
            (purge_replay_proof, "http-user-workspace-delete-wrong-request-key", created_user_name),
            (purge_replay_proof, "http-user-workspace-delete-cleanup-retry", f"{created_user_name}-wrong"),
        ):
            rejected_status, _ = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{created_user_key}",
                {
                    "action": "delete",
                    "confirmationName": rejected_name,
                    "replayProof": rejected_proof,
                },
                user_workspace_key=created_user_key,
                token=purge_owner_token,
                request_key=rejected_key,
            )
            assert rejected_status == 400
        rejected_status, _ = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{created_user_key}",
            {
                "action": "delete",
                "confirmationName": created_user_name,
                "replayProof": purge_replay_proof,
            },
            user_workspace_key=created_user_key,
            token="wrong-session-token-with-enough-entropy-0123456789abcdef",
            request_key="http-user-workspace-delete-cleanup-retry",
        )
        assert rejected_status == 400
        for forged_actor, forged_role in (("other-owner", "owner"), ("purge-owner", "viewer")):
            forged_token = dashboard_server.issue_user_workspace_session(
                created_user_key,
                forged_actor,
                forged_role,
            )
            rejected_status, _ = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{created_user_key}",
                {
                    "action": "delete",
                    "confirmationName": created_user_name,
                    "replayProof": purge_replay_proof,
                },
                user_workspace_key=created_user_key,
                token=forged_token,
                request_key="http-user-workspace-delete-cleanup-retry",
            )
            assert rejected_status == 400
        dashboard_server.USER_WORKSPACE_SESSIONS.clear()
        status, recovered_user_delete = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{created_user_key}",
            {
                "action": "delete",
                "confirmationName": created_user_name,
                "replayProof": purge_replay_proof,
            },
            user_workspace_key=created_user_key,
            token=purge_owner_token,
            request_key="http-user-workspace-delete-cleanup-retry",
        )
        assert status == 200, recovered_user_delete
        assert recovered_user_delete["userWorkspace"]["key"] == created_user_key
        for source in (created_user_db, *created_user_sidecars):
            assert not source.exists()
            assert not list(source.parent.glob(f"{source.name}.deleting-*"))

        dashboard_server.USER_WORKSPACE_SESSIONS.clear()
        status, replayed_user_delete = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{created_user_key}",
            {
                "action": "delete",
                "confirmationName": created_user_name,
                "replayProof": purge_replay_proof,
            },
            user_workspace_key=created_user_key,
            token=purge_owner_token,
            request_key="http-user-workspace-delete-cleanup-retry",
        )
        assert status == 200, replayed_user_delete
        assert replayed_user_delete["userWorkspace"] == recovered_user_delete["userWorkspace"]
        for rejected_proof, rejected_key, rejected_name in (
            (purge_replay_proof, "http-user-workspace-delete-cleanup-retry", f"{created_user_name}-wrong"),
            (purge_replay_proof, "http-user-workspace-delete-success-wrong-key", created_user_name),
            ("wrong-proof-token-with-enough-entropy-0123456789abcdef", "http-user-workspace-delete-cleanup-retry", created_user_name),
        ):
            rejected_status, _ = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{created_user_key}",
                {
                    "action": "delete",
                    "confirmationName": rejected_name,
                    "replayProof": rejected_proof,
                },
                user_workspace_key=created_user_key,
                token=purge_owner_token,
                request_key=rejected_key,
            )
            assert rejected_status == 400

        status, _ = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}/verify",
            {"memberKey": "finance-viewer", "password": "owner-secret"},
        )
        assert status == 401, "工作区所有者密码不得冒充其他成员"

        status, viewer_login = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}/verify",
            {"memberKey": "finance-viewer", "password": "viewer-secret"},
        )
        assert status == 200 and viewer_login["role"] == "viewer"
        viewer_token = viewer_login["token"]

        viewer_upload_socket = socket.create_connection(("127.0.0.1", server.server_port), timeout=5)
        try:
            viewer_upload_socket.sendall((
                "POST /api/import-uploads HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{server.server_port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                "Content-Length: 4\r\n"
                f"X-BI-User-Workspace-Key: {user_key}\r\n"
                f"X-BI-Workspace-Key: {workspace_key}\r\n"
                f"X-BI-User-Workspace-Token: {viewer_token}\r\n"
                "Connection: keep-alive\r\n\r\n"
            ).encode("ascii"))
            viewer_upload_response = http.client.HTTPResponse(viewer_upload_socket)
            viewer_upload_response.begin()
            viewer_upload_payload = json.loads(viewer_upload_response.read().decode("utf-8") or "{}")
            assert viewer_upload_response.status == 403, viewer_upload_payload
            assert viewer_upload_payload["code"] == "WORKSPACE_ROLE_FORBIDDEN", viewer_upload_payload
            viewer_upload_socket.settimeout(1)
            assert viewer_upload_socket.recv(1) == b"", "viewer upload rejection must close the unread request body"
        finally:
            viewer_upload_socket.close()

        status, owner_login = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}/verify",
            {"memberKey": "local-owner", "password": "owner-secret"},
        )
        assert status == 200 and owner_login["role"] == "owner"
        owner_token = owner_login["token"]

        original_jushuitan_paths = {
            "config": dashboard_server.JUSHUITAN_CONFIG_PATH,
            "runs": dashboard_server.JUSHUITAN_RUN_DIR,
        }
        regression_jushuitan_root = project_root / "tmp" / "jushuitan"
        repository_jushuitan_runs = ROOT / "tmp" / "jushuitan" / "runs"

        def relative_file_set(root: Path) -> set[str]:
            if not root.exists():
                return set()
            return {
                str(path.relative_to(root)).replace("\\", "/")
                for path in root.rglob("*")
                if path.is_file()
            }

        repository_jushuitan_files_before = relative_file_set(repository_jushuitan_runs)
        dashboard_server.JUSHUITAN_CONFIG_PATH = regression_jushuitan_root / "export.config.json"
        dashboard_server.JUSHUITAN_RUN_DIR = regression_jushuitan_root / "runs"
        try:
            regression_jushuitan_root.mkdir(parents=True, exist_ok=True)
            global_config_before = (
                b'{"entryUrl":"https://cross-scope-secret.invalid/erp",'
                b'"jobs":[{"key":"secret-job","url":"https://secret.invalid/job"}]}\n'
            )
            dashboard_server.JUSHUITAN_CONFIG_PATH.write_bytes(global_config_before)
            jushuitan_scope_db = (project_root / str(primary_workspace["databasePath"])).resolve()
            jushuitan_scope_db_before = jushuitan_scope_db.read_bytes()
            secure_run_id = "jushuitan-secure-token"
            worker_token = f"{secure_run_id}-1-1787777777000"
            dashboard_server.initialize_jushuitan_run_state(
                secure_run_id,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
            )
            with dashboard_server.trusted_jushuitan_manual_directory(
                secure_run_id,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
            ) as secure_manual_directory:
                dashboard_server.create_trusted_jushuitan_json(
                    secure_manual_directory,
                    "status.json",
                    {
                        "runId": secure_run_id,
                        "status": "waiting_manual",
                        "token": worker_token,
                        "stepIndex": 1,
                        "message": "JUSHUITAN-STATUS-SENSITIVE-MARKER",
                        "url": "https://status-secret.invalid/erp",
                        "receiptPath": "../../outside-sensitive-receipt.json",
                        "updatedAt": "2026-08-27T00:00:00",
                    },
                )

            secure_run_path = (
                regression_jushuitan_root
                / "runs"
                / user_key
                / workspace_key
                / secure_run_id
            )
            (secure_run_path / "stdout.log").write_text(
                "JUSHUITAN-STDOUT-SENSITIVE-MARKER",
                encoding="utf-8",
            )
            (secure_run_path / "stderr.log").write_text(
                "JUSHUITAN-STDERR-SENSITIVE-MARKER",
                encoding="utf-8",
            )

            scoped_files_before_readonly_status = relative_file_set(regression_jushuitan_root)
            status, viewer_jushuitan_status = request_json(
                base_url,
                "GET",
                f"/api/jushuitan-rpa?runId={secure_run_id}",
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=viewer_token,
            )
            assert status == 200, viewer_jushuitan_status
            viewer_jushuitan = viewer_jushuitan_status["jushuitanRpa"]
            assert not {
                "config",
                "configPath",
                "jobs",
                "stdoutTail",
                "stderrTail",
                "receipt",
            }.intersection(viewer_jushuitan), viewer_jushuitan
            assert set(viewer_jushuitan["status"]) <= {
                "runId",
                "status",
                "stepIndex",
            }, viewer_jushuitan["status"]
            assert "token" not in viewer_jushuitan["status"]
            viewer_jushuitan_text = json.dumps(viewer_jushuitan_status, ensure_ascii=False)
            for sensitive_marker in (
                "cross-scope-secret.invalid",
                "secret.invalid/job",
                "JUSHUITAN-STATUS-SENSITIVE-MARKER",
                "status-secret.invalid",
                "outside-sensitive-receipt.json",
                "JUSHUITAN-STDOUT-SENSITIVE-MARKER",
                "JUSHUITAN-STDERR-SENSITIVE-MARKER",
                worker_token,
            ):
                assert sensitive_marker not in viewer_jushuitan_text, viewer_jushuitan_status
            assert relative_file_set(regression_jushuitan_root) == scoped_files_before_readonly_status

            status, cross_scope_status = request_json(
                base_url,
                "GET",
                f"/api/jushuitan-rpa?runId={secure_run_id}",
                user_workspace_key="user-main",
                workspace_key="main",
            )
            assert status == 200, cross_scope_status
            cross_scope_jushuitan = cross_scope_status["jushuitanRpa"]
            assert cross_scope_jushuitan["activeRunId"] == "", cross_scope_jushuitan
            assert cross_scope_jushuitan["status"] == {}, cross_scope_jushuitan
            assert cross_scope_jushuitan["runs"] == [], cross_scope_jushuitan
            assert secure_run_id not in json.dumps(cross_scope_status, ensure_ascii=False)
            assert not (regression_jushuitan_root / "runs" / "user-main").exists()
            assert relative_file_set(regression_jushuitan_root) == scoped_files_before_readonly_status

            status, jushuitan_status = request_json(
                base_url,
                "GET",
                f"/api/jushuitan-rpa?runId={secure_run_id}",
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200, jushuitan_status
            public_continue_token = jushuitan_status["jushuitanRpa"]["status"]["token"]
            assert dashboard_server.JUSHUITAN_CONTINUE_TOKEN_PATTERN.fullmatch(public_continue_token)
            assert public_continue_token != worker_token

            scoped_manual_path = (
                regression_jushuitan_root
                / "runs"
                / user_key
                / workspace_key
                / secure_run_id
                / "manual"
            )
            issued_files = relative_file_set(regression_jushuitan_root)
            assert issued_files == {
                "export.config.json",
                f"runs/{user_key}/{workspace_key}/{secure_run_id}/stderr.log",
                f"runs/{user_key}/{workspace_key}/{secure_run_id}/stdout.log",
                f"runs/{user_key}/{workspace_key}/{secure_run_id}/manual/run-state.json",
                f"runs/{user_key}/{workspace_key}/{secure_run_id}/manual/status.json",
                f"runs/{user_key}/{workspace_key}/{secure_run_id}/manual/continue-token-{public_continue_token}.json",
            }, issued_files
            status, replayed_jushuitan_status = request_json(
                base_url,
                "GET",
                f"/api/jushuitan-rpa?runId={secure_run_id}",
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200, replayed_jushuitan_status
            assert (
                replayed_jushuitan_status["jushuitanRpa"]["status"]["token"]
                == public_continue_token
            )
            assert relative_file_set(regression_jushuitan_root) == issued_files

            invalid_continue_tokens = (
                "../outside",
                "%2f..%2foutside",
                "/absolute/path",
                r"C:\absolute\path",
                r"\\server\share",
                "A" * 42 + ":stream",
                "A" * 44,
            )
            files_before_invalid_tokens = relative_file_set(regression_jushuitan_root)
            for invalid_continue_token in invalid_continue_tokens:
                status, rejected_continue = request_json(
                    base_url,
                    "POST",
                    "/api/jushuitan-rpa/continue",
                    {"runId": secure_run_id, "token": invalid_continue_token},
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=owner_token,
                )
                assert status == 400, rejected_continue
                assert rejected_continue["code"] == "JUSHUITAN_CONTINUE_INPUT_INVALID"
            assert relative_file_set(regression_jushuitan_root) == files_before_invalid_tokens

            for invalid_run_id in (
                "../outside",
                "%2f..%2foutside",
                "/absolute/path",
                r"C:\absolute\path",
                r"\\server\share",
                "run:stream",
            ):
                status, rejected_run = request_json(
                    base_url,
                    "POST",
                    "/api/jushuitan-rpa/continue",
                    {"runId": invalid_run_id, "token": public_continue_token},
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=owner_token,
                )
                assert status == 400, rejected_run
                assert rejected_run["code"] == "JUSHUITAN_CONTINUE_INPUT_INVALID"
            assert relative_file_set(regression_jushuitan_root) == files_before_invalid_tokens

            unknown_token = "A" * 43
            if unknown_token == public_continue_token:
                unknown_token = "B" * 43
            status, unknown_continue = request_json(
                base_url,
                "POST",
                "/api/jushuitan-rpa/continue",
                {"runId": secure_run_id, "token": unknown_token},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 409, unknown_continue
            assert unknown_continue["code"] == "JUSHUITAN_RPA_STATE_INVALID"
            assert relative_file_set(regression_jushuitan_root) == files_before_invalid_tokens

            status, cross_scope_continue = request_json(
                base_url,
                "POST",
                "/api/jushuitan-rpa/continue",
                {"runId": secure_run_id, "token": public_continue_token},
                user_workspace_key="user-main",
                workspace_key="main",
            )
            assert status == 409, cross_scope_continue
            assert cross_scope_continue["code"] == "JUSHUITAN_RPA_STATE_INVALID"
            assert not (regression_jushuitan_root / "runs" / "user-main").exists()
            assert relative_file_set(regression_jushuitan_root) == files_before_invalid_tokens

            status, first_continue = request_json(
                base_url,
                "POST",
                "/api/jushuitan-rpa/continue",
                {"runId": secure_run_id, "token": public_continue_token},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200, first_continue
            assert first_continue["continuation"] == {
                "runId": secure_run_id,
                "replayed": False,
            }
            signal_path = scoped_manual_path / f"continue-{worker_token}.json"
            first_signal = signal_path.read_bytes()

            status, replayed_continue = request_json(
                base_url,
                "POST",
                "/api/jushuitan-rpa/continue",
                {"runId": secure_run_id, "token": public_continue_token},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200, replayed_continue
            assert replayed_continue["continuation"] == {
                "runId": secure_run_id,
                "replayed": True,
            }
            assert signal_path.read_bytes() == first_signal
            assert len(list(scoped_manual_path.glob(f"continue-{worker_token}.json"))) == 1

            overwrite_run_id = "jushuitan-no-overwrite"
            overwrite_worker_token = f"{overwrite_run_id}-1-1787777777001"
            dashboard_server.initialize_jushuitan_run_state(
                overwrite_run_id,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
            )
            with dashboard_server.trusted_jushuitan_manual_directory(
                overwrite_run_id,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
            ) as overwrite_manual_directory:
                dashboard_server.create_trusted_jushuitan_json(
                    overwrite_manual_directory,
                    "status.json",
                    {
                        "runId": overwrite_run_id,
                        "status": "waiting_manual",
                        "token": overwrite_worker_token,
                        "stepIndex": 1,
                        "updatedAt": "2026-08-27T00:00:01",
                    },
                )
            status, overwrite_status = request_json(
                base_url,
                "GET",
                f"/api/jushuitan-rpa?runId={overwrite_run_id}",
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200, overwrite_status
            overwrite_public_token = overwrite_status["jushuitanRpa"]["status"]["token"]
            overwrite_signal_path = (
                regression_jushuitan_root
                / "runs"
                / user_key
                / workspace_key
                / overwrite_run_id
                / "manual"
                / f"continue-{overwrite_worker_token}.json"
            )
            with dashboard_server.trusted_jushuitan_manual_directory(
                overwrite_run_id,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
            ) as overwrite_manual_directory:
                dashboard_server.create_trusted_jushuitan_json(
                    overwrite_manual_directory,
                    f"continue-{overwrite_worker_token}.json",
                    {"untrusted": "must-not-be-overwritten"},
                )
            overwrite_signal_before = overwrite_signal_path.read_bytes()
            status, rejected_overwrite = request_json(
                base_url,
                "POST",
                "/api/jushuitan-rpa/continue",
                {"runId": overwrite_run_id, "token": overwrite_public_token},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 409, rejected_overwrite
            assert rejected_overwrite["code"] == "JUSHUITAN_RPA_STATE_INVALID"
            assert overwrite_signal_path.read_bytes() == overwrite_signal_before

            status, jushuitan_editor_login = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{user_key}/verify",
                {"memberKey": "finance-editor", "password": "editor-secret"},
            )
            assert status == 200, jushuitan_editor_login
            jushuitan_editor_token = jushuitan_editor_login["token"]
            process_control_files_before = relative_file_set(regression_jushuitan_root)
            process_control_signal_before = signal_path.read_bytes()
            for non_owner_token in (jushuitan_editor_token, viewer_token):
                status, rejected_process_control = request_json(
                    base_url,
                    "POST",
                    "/api/jushuitan-rpa/continue",
                    {"runId": secure_run_id, "token": public_continue_token},
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=non_owner_token,
                )
                assert status == 403, rejected_process_control
                assert rejected_process_control["code"] == "WORKSPACE_ROLE_FORBIDDEN"
                assert signal_path.read_bytes() == process_control_signal_before
                assert relative_file_set(regression_jushuitan_root) == process_control_files_before

            status, editor_jushuitan_status = request_json(
                base_url,
                "GET",
                f"/api/jushuitan-rpa?runId={secure_run_id}",
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=jushuitan_editor_token,
            )
            assert status == 200, editor_jushuitan_status
            assert "token" not in editor_jushuitan_status["jushuitanRpa"]["status"]
            assert relative_file_set(regression_jushuitan_root) == process_control_files_before

            owner_only_files_before = relative_file_set(regression_jushuitan_root)
            disabled_jushuitan_routes = (
                ("/api/jushuitan-rpa/config", {"config": {"jobs": []}}),
                (
                    "/api/jushuitan-rpa/dry-run",
                    {
                        "configDigest": "sha256:" + "0" * 64,
                        "jobs": ["all"],
                        "config": {"downloadDir": "outside"},
                        "outputDir": "outside",
                    },
                ),
                (
                    "/api/jushuitan-rpa/start",
                    {
                        "configDigest": "sha256:" + "0" * 64,
                        "jobs": ["all"],
                        "config": {"downloadDir": "outside"},
                        "outputDir": "outside",
                        "keepOpen": True,
                        "manualTimeoutMs": 1,
                    },
                ),
            )
            for disabled_route, disabled_payload in disabled_jushuitan_routes:
                status, disabled_response = request_json(
                    base_url,
                    "POST",
                    disabled_route,
                    disabled_payload,
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=owner_token,
                )
                assert status == 409, disabled_response
                assert disabled_response["code"] == "JUSHUITAN_SCOPED_CONFIG_REQUIRED"
                assert disabled_response["committed"] is False
                assert dashboard_server.JUSHUITAN_CONFIG_PATH.read_bytes() == global_config_before
                assert jushuitan_scope_db.read_bytes() == jushuitan_scope_db_before
                assert relative_file_set(regression_jushuitan_root) == owner_only_files_before
            for non_owner_token in (jushuitan_editor_token, viewer_token):
                for disabled_route, disabled_payload in disabled_jushuitan_routes:
                    status, role_rejected_response = request_json(
                        base_url,
                        "POST",
                        disabled_route,
                        disabled_payload,
                        user_workspace_key=user_key,
                        workspace_key=workspace_key,
                        token=non_owner_token,
                    )
                    assert status == 403, role_rejected_response
                    assert role_rejected_response["code"] == "WORKSPACE_ROLE_FORBIDDEN"
                    assert dashboard_server.JUSHUITAN_CONFIG_PATH.read_bytes() == global_config_before
                    assert jushuitan_scope_db.read_bytes() == jushuitan_scope_db_before
                    assert relative_file_set(regression_jushuitan_root) == owner_only_files_before
            assert dashboard_server.JUSHUITAN_CONFIG_PATH.read_bytes() == global_config_before
            assert relative_file_set(regression_jushuitan_root) == owner_only_files_before
            assert relative_file_set(repository_jushuitan_runs) == repository_jushuitan_files_before
        finally:
            dashboard_server.JUSHUITAN_CONFIG_PATH = original_jushuitan_paths["config"]
            dashboard_server.JUSHUITAN_RUN_DIR = original_jushuitan_paths["runs"]

        locked_member_result: dict[str, tuple[int, dict]] = {}

        def list_members_while_locked() -> None:
            locked_member_result["members"] = request_json(
                base_url,
                "GET",
                f"/api/user-workspaces/{user_key}/members",
                user_workspace_key=user_key,
                token=owner_token,
            )

        with dashboard_server.web_agent_user_workspace_lifecycle_lock(user_key):
            member_list_thread = threading.Thread(target=list_members_while_locked)
            member_list_thread.start()
            time.sleep(0.15)
            assert member_list_thread.is_alive(), "member listing must hold its parent lifecycle lock"
        member_list_thread.join(timeout=5)
        assert not member_list_thread.is_alive()
        assert locked_member_result["members"][0] == 200, locked_member_result["members"]

        create_entered = threading.Event()
        release_create = threading.Event()
        concurrent_results: dict[str, tuple[int, dict]] = {}
        original_create_registered_workspace = dashboard_server.create_registered_workspace

        def blocking_create_registered_workspace(*args, **kwargs):
            create_entered.set()
            if not release_create.wait(timeout=3):
                raise TimeoutError("concurrent workspace create release timed out")
            return original_create_registered_workspace(*args, **kwargs)

        def create_during_user_archive() -> None:
            concurrent_results["create"] = request_json(
                base_url,
                "POST",
                "/api/workspaces",
                {"name": "父锁并发创建沙盒", "mode": "blank", "sourceWorkspaceKey": workspace_key},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key="http-parent-lock-concurrent-create",
            )

        def archive_during_workspace_create() -> None:
            concurrent_results["archive"] = request_json(
                base_url,
                "POST",
                f"/api/user-workspaces/{user_key}",
                {"action": "archive"},
                user_workspace_key=user_key,
                token=owner_token,
                request_key="http-parent-lock-concurrent-archive",
            )

        dashboard_server.create_registered_workspace = blocking_create_registered_workspace
        create_thread = threading.Thread(target=create_during_user_archive)
        archive_thread = threading.Thread(target=archive_during_workspace_create)
        try:
            create_thread.start()
            assert create_entered.wait(timeout=2)
            archive_thread.start()
            time.sleep(0.15)
            assert archive_thread.is_alive(), "user archive must wait for in-flight child creation"
            release_create.set()
            create_thread.join(timeout=5)
            archive_thread.join(timeout=5)
            assert not create_thread.is_alive() and not archive_thread.is_alive()
        finally:
            release_create.set()
            dashboard_server.create_registered_workspace = original_create_registered_workspace
        assert concurrent_results["create"][0] == 201, concurrent_results["create"]
        assert concurrent_results["archive"][0] == 200, concurrent_results["archive"]
        concurrent_child_key = concurrent_results["create"][1]["workspace"]["key"]
        concurrent_child_name = concurrent_results["create"][1]["workspace"]["name"]
        assert next(
            item for item in load_workspace_registry(project_root, main_db)["userWorkspaces"]
            if item.get("key") == user_key
        )["status"] == "archived"

        status, create_under_archived_parent = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            {"name": "归档父级下的非法沙盒", "mode": "blank", "sourceWorkspaceKey": workspace_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-create-under-archived-parent",
        )
        assert status == 400, create_under_archived_parent
        assert "用户工作区已归档" in create_under_archived_parent["error"]
        set_workspace_status(
            project_root,
            main_db,
            concurrent_child_key,
            "archived",
            expected_user_workspace_key=user_key,
        )
        status, child_restore_under_archived_parent = request_json(
            base_url,
            "POST",
            f"/api/workspaces/{concurrent_child_key}",
            {"action": "restore"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-child-restore-under-archived-parent",
        )
        assert status == 400, child_restore_under_archived_parent
        assert "用户工作区已归档" in child_restore_under_archived_parent["error"]
        status, restored_parent = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}",
            {"action": "restore"},
            user_workspace_key=user_key,
            token=owner_token,
            request_key="http-parent-lock-restore-after-concurrency",
        )
        assert status == 200, restored_parent
        status, restored_child = request_json(
            base_url,
            "POST",
            f"/api/workspaces/{concurrent_child_key}",
            {"action": "restore"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-child-restore-after-parent",
        )
        assert status == 200, restored_child

        _, leased_mutation_db = resolve_workspace_storage_path(
            project_root,
            main_db,
            concurrent_child_key,
            expected_user_workspace_key=user_key,
        )
        mutation_entered = threading.Event()
        release_mutation = threading.Event()
        leased_results: dict[str, tuple[int, dict]] = {}
        original_update_preferences = dashboard_server.DashboardHandler.update_preferences

        def blocking_workspace_mutation(self) -> None:
            mutation_entered.set()
            if not release_mutation.wait(timeout=3):
                raise TimeoutError("workspace mutation release timed out")
            with closing(dashboard_server.open_connection()) as connection:
                connection.execute('CREATE TABLE IF NOT EXISTS "http_lifecycle_lease_probe" ("value" TEXT)')
                connection.execute('INSERT INTO "http_lifecycle_lease_probe" VALUES (?)', ("committed-before-archive",))
                connection.commit()
            self.send_json({"ok": True})

        def run_leased_mutation() -> None:
            leased_results["mutation"] = request_json(
                base_url,
                "POST",
                "/api/preferences",
                {},
                user_workspace_key=user_key,
                workspace_key=concurrent_child_key,
                token=owner_token,
                request_key="http-in-flight-mutation",
            )

        def archive_leased_workspace() -> None:
            leased_results["archive"] = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{concurrent_child_key}",
                {"action": "archive"},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key="http-in-flight-mutation-archive",
            )

        dashboard_server.DashboardHandler.update_preferences = blocking_workspace_mutation
        mutation_thread = threading.Thread(target=run_leased_mutation)
        leased_archive_thread = threading.Thread(target=archive_leased_workspace)
        try:
            mutation_thread.start()
            assert mutation_entered.wait(timeout=2)
            leased_archive_thread.start()
            time.sleep(0.15)
            assert leased_archive_thread.is_alive(), "archive must wait for an in-flight workspace mutation"
            assert leased_mutation_db.exists()
            release_mutation.set()
            mutation_thread.join(timeout=5)
            leased_archive_thread.join(timeout=5)
            assert not mutation_thread.is_alive() and not leased_archive_thread.is_alive()
        finally:
            release_mutation.set()
            dashboard_server.DashboardHandler.update_preferences = original_update_preferences
        assert leased_results["mutation"][0] == 200, leased_results["mutation"]
        assert leased_results["archive"][0] == 200, leased_results["archive"]
        with closing(open_business_database(
            leased_mutation_db,
            user_key,
            concurrent_child_key,
            read_only=True,
        )) as connection:
            assert connection.execute(
                'SELECT "value" FROM "http_lifecycle_lease_probe"'
            ).fetchone()[0] == "committed-before-archive"
        status, deleted_leased_workspace = request_json(
            base_url,
            "POST",
            f"/api/workspaces/{concurrent_child_key}",
            {"action": "delete", "confirmationName": concurrent_child_name},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-in-flight-mutation-delete",
        )
        assert status == 200, deleted_leased_workspace
        time.sleep(0.1)
        assert not leased_mutation_db.exists(), "completed mutation must not recreate an orphan DB after delete"

        def create_get_lease_workspace(name: str, request_key: str) -> tuple[str, Path]:
            created_status, created_payload = request_json(
                base_url,
                "POST",
                "/api/workspaces",
                {"name": name, "mode": "blank", "sourceWorkspaceKey": workspace_key},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key=request_key,
            )
            assert created_status == 201, created_payload
            created_key = created_payload["workspace"]["key"]
            _, created_db = resolve_workspace_storage_path(
                project_root,
                main_db,
                created_key,
                expected_user_workspace_key=user_key,
            )
            return created_key, created_db

        def delete_archived_get_lease_workspace(
            target_key: str,
            target_db: Path,
            request_key: str,
        ) -> None:
            delete_payload: dict = {}
            target_name = next(
                str(item.get("name") or "")
                for item in load_workspace_registry(project_root, main_db)["workspaces"]
                if item.get("key") == target_key
            )
            for _ in range(3):
                delete_status, delete_payload = request_json(
                    base_url,
                    "POST",
                    f"/api/workspaces/{target_key}",
                    {"action": "delete", "confirmationName": target_name},
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=owner_token,
                    request_key=request_key,
                )
                if delete_status == 200:
                    break
                assert delete_status == 503, delete_payload
                assert delete_payload["code"] == "WORKSPACE_MUTATION_REPAIR_REQUIRED"
                gc.collect()
                time.sleep(0.1)
            assert delete_status == 200, delete_payload
            time.sleep(0.1)
            assert not target_db.exists(), "completed GET must not recreate an orphan DB after delete"

        def archive_and_delete_get_lease_workspace(
            target_key: str,
            target_db: Path,
            request_key_prefix: str,
        ) -> None:
            archive_status, archive_payload = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{target_key}",
                {"action": "archive"},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key=f"{request_key_prefix}-archive",
            )
            assert archive_status == 200, archive_payload
            delete_archived_get_lease_workspace(
                target_key,
                target_db,
                f"{request_key_prefix}-delete",
            )

        get_workspace_key, get_workspace_db = create_get_lease_workspace(
            "GET 生命周期租约",
            "http-get-lifecycle-create",
        )
        get_entered = threading.Event()
        release_get = threading.Event()
        get_results: dict[str, tuple[int, dict]] = {}
        original_send_dashboard_data = dashboard_server.DashboardHandler.send_dashboard_data

        def blocking_dashboard_get(self) -> None:
            get_entered.set()
            if not release_get.wait(timeout=3):
                raise TimeoutError("workspace GET release timed out")
            original_send_dashboard_data(self)

        def run_workspace_get() -> None:
            get_results["get"] = request_json(
                base_url,
                "GET",
                "/api/dashboard-data",
                user_workspace_key=user_key,
                workspace_key=get_workspace_key,
                token=owner_token,
            )

        def archive_during_workspace_get() -> None:
            get_results["archive"] = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{get_workspace_key}",
                {"action": "archive"},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key="http-get-lifecycle-archive",
            )

        dashboard_server.DashboardHandler.send_dashboard_data = blocking_dashboard_get
        get_thread = threading.Thread(target=run_workspace_get)
        get_archive_thread = threading.Thread(target=archive_during_workspace_get)
        try:
            get_thread.start()
            assert get_entered.wait(timeout=2)
            get_archive_thread.start()
            time.sleep(0.15)
            assert get_archive_thread.is_alive(), "archive must wait for an in-flight workspace GET"
            release_get.set()
            get_thread.join(timeout=5)
            get_archive_thread.join(timeout=5)
            assert not get_thread.is_alive() and not get_archive_thread.is_alive()
        finally:
            release_get.set()
            dashboard_server.DashboardHandler.send_dashboard_data = original_send_dashboard_data
        assert get_results["get"][0] == 200, get_results["get"]
        assert get_results["archive"][0] == 200, get_results["archive"]
        delete_archived_get_lease_workspace(
            get_workspace_key,
            get_workspace_db,
            "http-get-lifecycle-delete",
        )

        bootstrap_workspace_key, bootstrap_workspace_db = create_get_lease_workspace(
            "Bootstrap 生命周期租约",
            "http-bootstrap-lifecycle-create",
        )
        bootstrap_entered = threading.Event()
        release_bootstrap = threading.Event()
        bootstrap_results: dict[str, tuple[int, dict]] = {}
        original_assemble_dashboard_payload = dashboard_server._assemble_dashboard_payload

        def blocking_assemble_dashboard_payload(connection: sqlite3.Connection) -> dict:
            bootstrap_entered.set()
            if not release_bootstrap.wait(timeout=3):
                raise TimeoutError("app bootstrap release timed out")
            return original_assemble_dashboard_payload(connection)

        def run_app_bootstrap() -> None:
            bootstrap_results["get"] = request_json(
                base_url,
                "GET",
                "/api/app-bootstrap",
                user_workspace_key=user_key,
                workspace_key=bootstrap_workspace_key,
                token=owner_token,
            )

        def archive_during_app_bootstrap() -> None:
            bootstrap_results["archive"] = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{bootstrap_workspace_key}",
                {"action": "archive"},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key="http-bootstrap-lifecycle-archive",
            )

        dashboard_server._assemble_dashboard_payload = blocking_assemble_dashboard_payload
        bootstrap_thread = threading.Thread(target=run_app_bootstrap)
        bootstrap_archive_thread = threading.Thread(target=archive_during_app_bootstrap)
        try:
            bootstrap_thread.start()
            assert bootstrap_entered.wait(timeout=2)
            bootstrap_archive_thread.start()
            time.sleep(0.15)
            assert bootstrap_archive_thread.is_alive(), "archive must wait for app bootstrap"
            release_bootstrap.set()
            bootstrap_thread.join(timeout=5)
            bootstrap_archive_thread.join(timeout=5)
            assert not bootstrap_thread.is_alive() and not bootstrap_archive_thread.is_alive()
        finally:
            release_bootstrap.set()
            dashboard_server._assemble_dashboard_payload = original_assemble_dashboard_payload
        assert bootstrap_results["get"][0] == 200, bootstrap_results["get"]
        assert bootstrap_results["archive"][0] == 200, bootstrap_results["archive"]
        status, archived_workspace_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key=user_key,
            workspace_key=bootstrap_workspace_key,
            token=owner_token,
        )
        assert status == 409, archived_workspace_bootstrap
        assert archived_workspace_bootstrap["code"] == "WORKSPACE_ARCHIVED"
        status, archived_workspace_full_scope = request_json(
            base_url,
            "GET",
            "/api/dashboard-data",
            user_workspace_key=user_key,
            workspace_key=bootstrap_workspace_key,
            token=owner_token,
        )
        assert status == 400, archived_workspace_full_scope
        assert archived_workspace_full_scope["code"] == "WORKSPACE_SCOPE_INVALID"
        delete_archived_get_lease_workspace(
            bootstrap_workspace_key,
            bootstrap_workspace_db,
            "http-bootstrap-lifecycle-delete",
        )
        status, deleted_workspace_bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key=user_key,
            workspace_key=bootstrap_workspace_key,
            token=owner_token,
        )
        assert status == 400, deleted_workspace_bootstrap
        assert deleted_workspace_bootstrap["code"] == "WORKSPACE_SCOPE_INVALID"

        web_agent_workspace_key, web_agent_workspace_db = create_get_lease_workspace(
            "WebAgent 缓存状态复验",
            "http-web-agent-cache-validation-create",
        )
        web_agent_scope = (
            str(web_agent_workspace_db.resolve()),
            user_key,
            web_agent_workspace_key,
        )
        with dashboard_server.WEB_AGENT_INITIALIZE_LOCK:
            dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.add(web_agent_scope)
        set_workspace_status(
            project_root,
            main_db,
            web_agent_workspace_key,
            "archived",
            expected_user_workspace_key=user_key,
        )
        try:
            dashboard_server.initialize_web_agent_service(
                web_agent_workspace_db,
                user_key,
                web_agent_workspace_key,
            )
            raise AssertionError("cached WebAgent service must revalidate archived workspace status")
        except dashboard_server.OperationConflict:
            pass
        set_workspace_status(
            project_root,
            main_db,
            web_agent_workspace_key,
            "active",
            expected_user_workspace_key=user_key,
        )
        wrong_web_agent_db = project_root / "wrong-web-agent-path.duckdb"
        wrong_web_agent_scope = (
            str(wrong_web_agent_db.resolve()),
            user_key,
            web_agent_workspace_key,
        )
        with dashboard_server.WEB_AGENT_INITIALIZE_LOCK:
            dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.add(wrong_web_agent_scope)
        try:
            dashboard_server.initialize_web_agent_service(
                wrong_web_agent_db,
                user_key,
                web_agent_workspace_key,
            )
            raise AssertionError("WebAgent initialization must reject a stale database path")
        except dashboard_server.OperationConflict:
            pass
        finally:
            with dashboard_server.WEB_AGENT_INITIALIZE_LOCK:
                dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.discard(wrong_web_agent_scope)
        assert not wrong_web_agent_db.exists(), "failed WebAgent validation must not create a database"
        assert dashboard_server.initialize_web_agent_service(
            web_agent_workspace_db,
            user_key,
            web_agent_workspace_key,
        ) == []
        archive_and_delete_get_lease_workspace(
            web_agent_workspace_key,
            web_agent_workspace_db,
            "http-web-agent-cache-validation",
        )

        save_setting_overrides(
            project_root,
            main_db,
            user_key,
            workspace_key,
            "workspace",
            {"domainEnhancementPackKey": "apparel-ecommerce"},
        )
        blank_create_payload = {"name": "HTTP 空白沙盒", "mode": "blank", "sourceWorkspaceKey": workspace_key}
        status, blank_created = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            blank_create_payload,
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-workspace-create-idempotent",
        )
        assert status == 201
        assert blank_created["effectiveDomainEnhancementPackKey"] == "none"
        assert blank_created["preferenceSettings"]["sources"]["domainEnhancementPackKey"] == "workspace"
        status, replayed_blank = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            blank_create_payload,
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-workspace-create-idempotent",
        )
        assert status == 201, replayed_blank
        assert replayed_blank["workspace"]["key"] == blank_created["workspace"]["key"]
        status, request_conflict = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            {**blank_create_payload, "name": "冲突空白沙盒"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-workspace-create-idempotent",
        )
        assert status == 409, request_conflict
        assert request_conflict["code"] == "WORKSPACE_MUTATION_REQUEST_CONFLICT"

        lifecycle_key = blank_created["workspace"]["key"]
        lifecycle_name = blank_created["workspace"]["name"]
        _, lifecycle_db = resolve_workspace_storage_path(
            project_root,
            main_db,
            lifecycle_key,
            expected_user_workspace_key=user_key,
        )
        for job_key, expected_status, expected_payload in (
            (f"job_{uuid4().hex}", 404, {"error": "未找到导入任务", "code": "IMPORT_RUNTIME_NOT_FOUND"}),
            ("short", 400, {"error": "导入任务键格式错误", "code": "IMPORT_RUNTIME_INVALID"}),
        ):
            status, missing_job = request_json(
                base_url,
                "GET",
                f"/api/import-jobs/{job_key}",
                user_workspace_key=user_key,
                workspace_key=lifecycle_key,
                token=owner_token,
            )
            assert (status, missing_job) == (expected_status, expected_payload), (status, missing_job)
        with closing(open_business_database(lifecycle_db, user_key, lifecycle_key, read_only=True)) as connection:
            assert not table_exists(connection, IMPORT_EXECUTION_JOB_TABLE)
        for action, operation_key in (
            ("archive", "http-workspace-archive-idempotent"),
            ("restore", "http-workspace-restore-idempotent"),
        ):
            first_status, first_result = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{lifecycle_key}",
                {"action": action},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key=operation_key,
            )
            replay_status, replay_result = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{lifecycle_key}",
                {"action": action},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key=operation_key,
            )
            assert first_status == replay_status == 200, (first_result, replay_result)
            assert first_result["workspace"]["key"] == replay_result["workspace"]["key"] == lifecycle_key

        class CountingScheduler:
            def __init__(self) -> None:
                self.shutdown_calls: list[bool] = []

            def shutdown(self, wait: bool = True) -> None:
                self.shutdown_calls.append(wait)

        counting_scheduler = CountingScheduler()
        lifecycle_path = str(lifecycle_db.resolve())
        counting_identity = (lifecycle_path, user_key, lifecycle_key, "active-validation")
        lifecycle_scope = (lifecycle_path, user_key, lifecycle_key)
        with dashboard_server.WEB_AGENT_INITIALIZE_LOCK:
            with dashboard_server.WEB_AGENT_SCHEDULER_LOCK:
                dashboard_server.WEB_AGENT_SCHEDULERS[counting_identity] = counting_scheduler
            dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.add(lifecycle_scope)

        for invalid_request_key, expected_status in (
            ("http-workspace-delete-while-active", 400),
            ("http-workspace-create-idempotent", 409),
        ):
            status, invalid_delete = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{lifecycle_key}",
                {"action": "delete", "confirmationName": lifecycle_name},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key=invalid_request_key,
            )
            assert status == expected_status, invalid_delete
            assert counting_scheduler.shutdown_calls == []
            assert counting_identity in dashboard_server.WEB_AGENT_SCHEDULERS

        status, archived_for_delete = request_json(
            base_url,
            "POST",
            f"/api/workspaces/{lifecycle_key}",
            {"action": "archive"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-workspace-archive-before-delete",
        )
        assert status == 200, archived_for_delete
        assert counting_scheduler.shutdown_calls == [False, True]
        assert counting_identity not in dashboard_server.WEB_AGENT_SCHEDULERS

        for confirmation_payload, request_key in (
            ({"action": "delete"}, "http-workspace-delete-confirmation-missing"),
            (
                {"action": "delete", "confirmationName": f"{lifecycle_name}-wrong"},
                "http-workspace-delete-confirmation-wrong",
            ),
            (
                {"action": "delete", "confirmationName": f"{lifecycle_name} "},
                "http-workspace-delete-confirmation-whitespace",
            ),
            (
                {"action": "delete", "confirmationName": 123},
                "http-workspace-delete-confirmation-non-string",
            ),
        ):
            rejected_status, rejected_confirmation = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{lifecycle_key}",
                confirmation_payload,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key=request_key,
            )
            assert rejected_status == 400, rejected_confirmation
            assert rejected_confirmation["code"] == "WORKSPACE_DELETE_CONFIRMATION_MISMATCH"
            assert lifecycle_db.exists()
            with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
                assert connection.execute(
                    "SELECT 1 FROM workspace_mutation_intents WHERE request_key = ?",
                    (request_key,),
                ).fetchone() is None

        original_create_workspace_snapshot = dashboard_server.create_workspace_snapshot

        def fail_workspace_delete_snapshot(*_args, **_kwargs):
            raise dashboard_server.WorkspaceSnapshotError("injected workspace delete snapshot failure")

        dashboard_server.create_workspace_snapshot = fail_workspace_delete_snapshot
        try:
            status, snapshot_guard_delete = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{lifecycle_key}",
                {"action": "delete", "confirmationName": lifecycle_name},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key="http-workspace-delete-snapshot-required",
            )
        finally:
            dashboard_server.create_workspace_snapshot = original_create_workspace_snapshot
        assert status == 409, snapshot_guard_delete
        assert snapshot_guard_delete["code"] == "WORKSPACE_SNAPSHOT_REQUIRED"
        assert lifecycle_db.exists()
        with closing(sqlite3.connect(credential_database_path(project_root))) as connection:
            assert connection.execute(
                "SELECT 1 FROM workspace_mutation_intents WHERE request_key = ?",
                ("http-workspace-delete-snapshot-required",),
            ).fetchone() is None, "恢复点未 ready 时不得先持久化 workspace.purge intent"

        class FakeWorkspaceScheduler:
            def __init__(self, connection: object | None = None, *, fail_once: bool = False) -> None:
                self.connection = connection
                self.fail_once = fail_once
                self.shutdown_calls: list[bool] = []

            def shutdown(self, wait: bool = True) -> None:
                self.shutdown_calls.append(wait)
                if self.fail_once:
                    self.fail_once = False
                    raise RuntimeError("injected scheduler shutdown failure")
                if self.connection is not None:
                    self.connection.close()
                    self.connection = None

        class CloseProbe:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        locking_connection = CloseProbe()
        retry_scheduler = FakeWorkspaceScheduler(locking_connection, fail_once=True)
        successful_scheduler = FakeWorkspaceScheduler()
        lifecycle_path = str(lifecycle_db.resolve())
        retry_identity = (lifecycle_path, user_key, lifecycle_key, "retry-shutdown")
        successful_identity = (lifecycle_path, user_key, lifecycle_key, "successful-shutdown")
        with dashboard_server.WEB_AGENT_INITIALIZE_LOCK:
            with dashboard_server.WEB_AGENT_SCHEDULER_LOCK:
                dashboard_server.WEB_AGENT_SCHEDULERS[retry_identity] = retry_scheduler
                dashboard_server.WEB_AGENT_SCHEDULERS[successful_identity] = successful_scheduler
            dashboard_server.WEB_AGENT_INITIALIZED_SCOPES.add(lifecycle_scope)

        try:
            status, pending_delete = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{lifecycle_key}",
                {"action": "delete", "confirmationName": lifecycle_name},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key="http-workspace-delete-idempotent",
            )
            assert status == 503, pending_delete
            assert pending_delete["code"] == "WORKSPACE_MUTATION_REPAIR_REQUIRED"
            assert pending_delete["intentStatus"] == "pending_repair"
            assert pending_delete["retryable"] is True
            assert lifecycle_db.exists()
            assert retry_scheduler.shutdown_calls == [False]
            assert successful_scheduler.shutdown_calls == [False, True]
            assert retry_identity in dashboard_server.WEB_AGENT_SCHEDULERS
            assert successful_identity not in dashboard_server.WEB_AGENT_SCHEDULERS

            for _ in range(2):
                status, deleted_workspace = request_json(
                    base_url,
                    "POST",
                    f"/api/workspaces/{lifecycle_key}",
                    {"action": "delete", "confirmationName": lifecycle_name},
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=owner_token,
                    request_key="http-workspace-delete-idempotent",
                )
                assert status == 200, deleted_workspace
                assert deleted_workspace["workspace"]["key"] == lifecycle_key
        finally:
            try:
                locking_connection.close()
            except Exception:
                pass
        assert retry_scheduler.shutdown_calls == [False, False, True]
        assert successful_scheduler.shutdown_calls == [False, True]
        assert locking_connection.closed is True
        assert retry_identity not in dashboard_server.WEB_AGENT_SCHEDULERS
        assert lifecycle_scope not in dashboard_server.WEB_AGENT_INITIALIZED_SCOPES
        assert not lifecycle_db.exists()

        injected_handler = dashboard_server.create_registered_workspace
        try:
            for error_type, expected_status in (
                (WorkspaceMutationFailedReplay, 409),
                (WorkspaceMutationPendingRepair, 503),
                (WorkspaceMutationRepairRequired, 503),
            ):
                operation_key = f"http-{error_type.code.lower()}"
                intent = {
                    "requestKey": operation_key,
                    "intentKey": f"intent-{error_type.code.lower()}",
                    "status": "pending_repair" if expected_status == 503 else "failed",
                }

                def raise_workspace_error(*_args, _error_type=error_type, _intent=intent, **_kwargs):
                    raise _error_type("injected workspace mutation error", _intent)

                dashboard_server.create_registered_workspace = raise_workspace_error
                error_status, error_payload = request_json(
                    base_url,
                    "POST",
                    "/api/workspaces",
                    {"name": operation_key, "mode": "blank", "sourceWorkspaceKey": workspace_key},
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=owner_token,
                    request_key=operation_key,
                )
                assert error_status == expected_status, error_payload
                assert error_payload["code"] == error_type.code, error_payload
                assert error_payload["requestKey"] == operation_key, error_payload
                assert error_payload["retryable"] is (expected_status == 503), error_payload
        finally:
            dashboard_server.create_registered_workspace = injected_handler
        status, clone_created = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            {"name": "HTTP 复制沙盒", "mode": "clone", "sourceWorkspaceKey": workspace_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
        )
        assert status == 201
        assert clone_created["effectiveDomainEnhancementPackKey"] == "apparel-ecommerce"
        assert clone_created["preferenceSettings"]["sources"]["domainEnhancementPackKey"] == "workspace"

        protected_db = (project_root / str(primary_workspace["databasePath"])).resolve()
        import_content = "达人ID,达人昵称,视频账号\nprotected,篡改值,changed-account\n".encode("utf-8-sig")
        import_file = project_root / "generic-talent-import.csv"
        import_file.write_bytes(import_content)
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            ensure_talent_map_table(connection)
            connection.execute(
                '''
                INSERT INTO "达人映射" ("达人ID", "达人昵称", "视频账号", "创建时间", "更新时间")
                VALUES ('protected', '原始值', 'original-account', '2026-07-17T12:00:00', '2026-07-17T12:00:00')
                '''
            )
            ensure_connector_table(connection)
            timestamp = "2026-07-17T12:00:00"
            connection.execute(
                f'''
                INSERT INTO "{CONNECTOR_TABLE}" (
                    "连接器键", "连接器名称", "连接器类型", "提供方", "状态",
                    "配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间"
                ) VALUES (?, ?, 'file', 'local', 'active', ?, '{{}}', '', 1, ?, ?)
                ''',
                (
                    "protected-talent-connector",
                    "受保护达人表连接器",
                    json.dumps({
                        "filePath": str(project_root / "missing-should-not-be-read.csv"),
                        "importMode": "replace",
                        "targetTableKey": "达人映射",
                    }, ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
            connection.commit()

        missing_staging_table = "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa"
        for mode in ("merge", "append", "replace"):
            with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
                assert not table_exists(connection, missing_staging_table)
                try:
                    merge_staged_table(
                        connection,
                        "达人映射",
                        import_file.name,
                        missing_staging_table,
                        operation=mode,
                    )
                except SystemReferenceSourceWriteForbidden as error:
                    assert error.code == "SYSTEM_REFERENCE_SOURCE_WRITE_FORBIDDEN"
                    assert error.http_status == 409
                    assert error.details == {
                        "code": "SYSTEM_REFERENCE_SOURCE_WRITE_FORBIDDEN",
                        "tableKey": "达人映射",
                    }
                else:
                    raise AssertionError(f"{mode} generic import must reject the system reference table")

        for endpoint, fields in (
            ("/api/import-data", {"tableKey": "达人映射"}),
            ("/api/module-import", {"mode": "append", "tableKey": "达人映射"}),
        ):
            status, rejected = request_multipart(
                base_url,
                endpoint,
                fields,
                import_file.name,
                import_content,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 410, (endpoint, status, rejected)
            assert rejected["code"] == "LEGACY_IMPORT_ENDPOINT_REMOVED", rejected
            assert rejected["replacement"]["upload"] == "POST /api/import-uploads", rejected

        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            try:
                sync_connector(
                    "protected-talent-connector",
                    connection=connection,
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    project_root=ROOT,
                )
            except SystemReferenceSourceWriteForbidden as error:
                assert error.code == "SYSTEM_REFERENCE_SOURCE_WRITE_FORBIDDEN"
            else:
                raise AssertionError("connector sync must reject the system reference table")
        status, connector_rejected = request_json(
            base_url,
            "POST",
            "/api/connectors/protected-talent-connector/sync",
            {},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
        )
        assert status == 409, connector_rejected
        assert connector_rejected["code"] == "SYSTEM_REFERENCE_SOURCE_WRITE_FORBIDDEN", connector_rejected

        cli_result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "bi_cli.py"),
                "--db",
                str(protected_db),
                "--json",
                "import-file",
                str(import_file),
                "--mode",
                "replace",
                "--table",
                "达人映射",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
            timeout=30,
            check=False,
        )
        assert cli_result.returncode == 1, cli_result.stderr or cli_result.stdout
        cli_payload = json.loads(cli_result.stdout)
        assert cli_payload.get("code") == "SYSTEM_REFERENCE_SOURCE_WRITE_FORBIDDEN", cli_payload
        assert cli_payload["tableKey"] == "达人映射", cli_payload

        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            protected_row = connection.execute(
                'SELECT "达人昵称", "视频账号" FROM "达人映射" WHERE "达人ID" = ?',
                ("protected",),
            ).fetchone()
            assert tuple(protected_row) == ("原始值", "original-account")
            assert connection.execute(
                f'SELECT "最近同步时间" FROM "{CONNECTOR_TABLE}" WHERE "连接器键" = ?',
                ("protected-talent-connector",),
            ).fetchone()[0] == ""

        viewer_scope = dict(user_workspace_key=user_key, workspace_key=workspace_key, token=viewer_token)
        status, _ = request_json(base_url, "POST", "/api/field-profiles/history", {}, **viewer_scope)
        assert status == 400, "查看者可以到达历史记录入口，但必须明确指定读取对象"
        for endpoint in ("/api/field-checks", "/api/field-profiles/analyze"):
            status, _ = request_json(base_url, "POST", endpoint, {}, **viewer_scope)
            assert status == 403, "查看者无权提交全表检查或刷新缓存"

        status, _ = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            {"name": "查看者越权沙盒", "mode": "blank", "sourceWorkspaceKey": workspace_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 403, "查看者不得创建沙盒"

        status, _ = request_json(
            base_url,
            "POST",
            f"/api/workspaces/{workspace_key}",
            {"action": "archive"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 403, "查看者不得归档沙盒"

        status, _ = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}/password",
            {"password": "viewer-takeover", "confirmPassword": "viewer-takeover"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 403, "查看者不得修改用户工作区密码"

        status, editor_login = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}/verify",
            {"memberKey": "finance-editor", "password": "editor-secret"},
        )
        assert status == 200 and editor_login["role"] == "editor"
        editor_token = editor_login["token"]

        # A valid digest identifies the plan, not the person who confirmed it.
        # Another member must not be able to enqueue work audited as the owner.
        import_scope = dict(user_workspace_key=user_key, workspace_key=workspace_key)
        upload_request = Request(
            f"{base_url}/api/import-uploads", data=b"sku,amount\nA,12\n",
            headers={"Content-Type": "application/octet-stream", "X-BI-Filename": "member-preview.csv",
                     "X-BI-Request-Key": "member-preview-upload", "X-BI-User-Workspace-Key": user_key,
                     "X-BI-Workspace-Key": workspace_key, "X-BI-User-Workspace-Token": owner_token},
        )
        with urlopen(upload_request, timeout=10) as upload_response:
            upload = json.load(upload_response)["upload"]
        status, created = request_json(
            base_url, "POST", "/api/import-jobs",
            {"uploadToken": upload["uploadToken"], "execution": "preview", "action": "create"},
            request_key="member-preview-job", token=owner_token, **import_scope,
        )
        assert status == 202, created
        job_path = f"/api/import-jobs/{created['job']['jobKey']}"
        deadline = time.monotonic() + 15
        while True:
            status, preview = request_json(base_url, "GET", job_path, token=owner_token, **import_scope)
            assert status == 200 and time.monotonic() < deadline, preview
            if preview["job"]["status"] == "preview-ready":
                break
            assert preview["job"]["status"] in dashboard_server.IMPORT_ACTIVE_STATUSES, preview
            time.sleep(0.05)
        status, denied = request_json(
            base_url, "POST", f"{job_path}/commit", {"planDigest": preview["job"]["planDigest"]},
            token=editor_token, **import_scope,
        )
        assert status == 404 and denied["code"] == "IMPORT_RUNTIME_NOT_FOUND", status
        assert denied["committed"] is False
        status, unchanged = request_json(base_url, "GET", job_path, token=owner_token, **import_scope)
        assert status == 200 and unchanged["job"]["status"] == "preview-ready", unchanged
        status, canceled = request_json(base_url, "POST", f"{job_path}/cancel", token=owner_token, **import_scope)
        assert status == 200 and canceled["job"]["status"] == "canceled", canceled

        for member_token in (viewer_token, editor_token):
            scope = dict(user_workspace_key=user_key, workspace_key=workspace_key, token=member_token)
            status, history = request_json(base_url, "GET", "/api/dashboard-versions?dashboardKey=default", **scope)
            assert status == 200 and history["canRestore"] is False, history
            status, impact = request_json(
                base_url, "GET", "/api/dashboard-versions?dashboardKey=default&previewVersionId=1", **scope,
            )
            assert status == 403 and "currentSignature" not in impact, impact
            status, denied = request_json(
                base_url, "POST", "/api/dashboard-versions/restore", {"dashboardKey": "default", "versionId": 1}, **scope,
            )
            assert status == 403, denied

        role_matrix_registry_before = json.dumps(
            load_workspace_registry(project_root, main_db),
            ensure_ascii=False,
            sort_keys=True,
        )
        role_matrix_credential_before = credential_database_path(project_root).read_bytes()
        with closing(open_business_database(protected_db, user_key, workspace_key)) as role_matrix_connection:
            role_matrix_audit_before = role_matrix_connection.execute(
                'SELECT COUNT(*) FROM "操作审计"'
            ).fetchone()[0]
        editor_owner_only_requests = [
            ("/api/preferences", {"scope": "global", "preferences": {"themeKey": "L9"}}),
            ("/api/theme-palettes", {"action": "delete", "themeKey": "L1"}),
            ("/api/config-apply", {}),
            ("/api/llm-config", {"apiKey": "editor-must-not-test-or-save", "modelVariant": "chat"}),
            ("/api/douyin-auth", {"action": "clear"}),
            ("/api/connectors", {"name": "编辑者越权连接器", "type": "file", "config": {}}),
            ("/api/connectors/nonexistent-editor-connector", {"action": "delete"}),
        ]
        for route, payload in editor_owner_only_requests:
            status, role_rejected = request_json(
                base_url,
                "POST",
                route,
                payload,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=editor_token,
                request_key=f"editor-owner-only-{route.rsplit('/', 1)[-1] or 'root'}",
            )
            assert status == 403, (route, role_rejected)
            assert role_rejected["code"] == "WORKSPACE_ROLE_FORBIDDEN", (route, role_rejected)
        for lifecycle_action in ("archive", "restore", "delete"):
            status, lifecycle_rejected = request_json(
                base_url,
                "POST",
                f"/api/workspaces/{workspace_key}",
                {"action": lifecycle_action, "confirmationName": primary_workspace["name"]},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=editor_token,
                request_key=f"editor-workspace-{lifecycle_action}-forbidden",
            )
            assert status == 403, lifecycle_rejected
            assert lifecycle_rejected["code"] == "WORKSPACE_ROLE_FORBIDDEN", lifecycle_rejected
        assert json.dumps(
            load_workspace_registry(project_root, main_db),
            ensure_ascii=False,
            sort_keys=True,
        ) == role_matrix_registry_before
        assert credential_database_path(project_root).read_bytes() == role_matrix_credential_before
        with closing(open_business_database(protected_db, user_key, workspace_key)) as role_matrix_connection:
            assert role_matrix_connection.execute(
                'SELECT COUNT(*) FROM "操作审计"'
            ).fetchone()[0] == role_matrix_audit_before

        def douyin_persistence_state() -> tuple[int, int]:
            with closing(open_business_database(protected_db, user_key, workspace_key)) as douyin_connection:
                secret_count = 0
                if douyin_connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                    (LOCAL_SECRET_TABLE,),
                ).fetchone():
                    secret_count = douyin_connection.execute(
                        f'SELECT COUNT(*) FROM "{LOCAL_SECRET_TABLE}" WHERE "凭据键" = ?',
                        (dashboard_server.DOUYIN_AUTH_KEY,),
                    ).fetchone()[0]
                audit_count = douyin_connection.execute(
                    'SELECT COUNT(*) FROM "操作审计" WHERE "对象类型" = ? AND "对象键" = ?',
                    ("credential", dashboard_server.DOUYIN_AUTH_KEY),
                ).fetchone()[0]
                return secret_count, audit_count

        original_request_douyin_bridge = douyin_bridge.request_douyin_bridge
        original_ensure_douyin_bridge_process = douyin_bridge.ensure_douyin_bridge_process
        douyin_bridge_calls: list[tuple[str, tuple, dict]] = []

        def observed_ensure_douyin_bridge_process(*args, **kwargs) -> None:
            douyin_bridge_calls.append(("ensure", args, kwargs))

        def authenticated_douyin_bridge(*args, **kwargs) -> dict:
            douyin_bridge_calls.append(("request", args, kwargs))
            return {
                "running": True,
                "authenticated": True,
                "cookie": "sessionid=server-side-cookie",
                "workspaceScope": dashboard_server.active_douyin_bridge_scope(),
                "message": "authenticated",
            }

        douyin_bridge.request_douyin_bridge = authenticated_douyin_bridge
        douyin_bridge.ensure_douyin_bridge_process = observed_ensure_douyin_bridge_process
        try:
            douyin_before = douyin_persistence_state()
            non_owner_douyin_requests = (
                ("GET", "/api/douyin-auth", None),
                ("GET", "/api/douyin-auth/qr-status", None),
                ("POST", "/api/douyin-auth", {"cookie": "sessionid=forbidden; csrf=forbidden"}),
                ("POST", "/api/douyin-auth", {"action": "clear"}),
                ("POST", "/api/douyin-auth/start-qr", {"keyword": "forbidden"}),
                ("POST", "/api/douyin-auth/phone", {"phone": "00000000000"}),
                ("POST", "/api/douyin-auth/sms", {"code": "123456"}),
                ("POST", "/api/douyin-auth/risk-sms-start", {}),
                ("POST", "/api/douyin-auth/risk-sms-resend", {}),
                ("POST", "/api/douyin-auth/show-qr", {}),
                ("POST", "/api/douyin-auth/toggle-browser", {}),
                ("POST", "/api/douyin-auth/stop-qr", {}),
                ("POST", "/api/douyin-auth/finalize", {}),
            )
            for role_index, token in enumerate((viewer_token, editor_token), start=1):
                for route_index, (method, route, payload) in enumerate(non_owner_douyin_requests, start=1):
                    bridge_calls_before = list(douyin_bridge_calls)
                    status, douyin_role_rejected = request_json(
                        base_url,
                        method,
                        route,
                        payload,
                        user_workspace_key=user_key,
                        workspace_key=workspace_key,
                        token=token,
                        request_key=f"douyin-non-owner-{role_index}-{route_index}",
                    )
                    assert status == 403, (route, douyin_role_rejected)
                    assert douyin_role_rejected["code"] == "WORKSPACE_ROLE_FORBIDDEN", (
                        route,
                        douyin_role_rejected,
                    )
                    assert douyin_persistence_state() == douyin_before, route
                    assert douyin_bridge_calls == bridge_calls_before, route
            status, douyin_owner_status = request_json(
                base_url,
                "GET",
                "/api/douyin-auth/qr-status",
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200 and douyin_owner_status["bridge"]["authenticated"] is True, douyin_owner_status
            assert "cookie" not in douyin_owner_status["bridge"], douyin_owner_status
            assert douyin_persistence_state() == douyin_before
            status, douyin_finalized = request_json(
                base_url,
                "POST",
                "/api/douyin-auth/finalize",
                {},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200 and douyin_finalized["finalized"] is True, douyin_finalized
            douyin_after = douyin_persistence_state()
            assert douyin_after == (1, douyin_before[1] + 1), douyin_after
            status, douyin_finalize_replayed = request_json(
                base_url,
                "POST",
                "/api/douyin-auth/finalize",
                {},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
            assert status == 200 and douyin_finalize_replayed["finalized"] is True, douyin_finalize_replayed
            assert douyin_persistence_state() == douyin_after
            for route, action, body, expected in (
                ("start-qr", "/start", {"keyword": " sample ", "unused": "ignore"}, {"keyword": "sample"}),
                ("phone", "/phone", {"phone": "00000000000"}, {"phone": "00000000000"}),
                ("sms", "/sms", {"code": "123456"}, {"code": "123456"}),
                ("risk-sms-start", "/risk-sms-start", {}, {}),
                ("risk-sms-resend", "/risk-sms-resend", {}, {}),
                ("show-qr", "/qr", {}, {}),
                ("toggle-browser", "/toggle-browser", {}, {}),
            ):
                status, result = request_json(
                    base_url, "POST", f"/api/douyin-auth/{route}", body,
                    user_workspace_key=user_key, workspace_key=workspace_key, token=owner_token,
                )
                assert status == 200 and "cookie" not in result["bridge"], route
                scope = douyin_bridge.douyin_bridge_scope_key(user_key, workspace_key)
                assert douyin_bridge_calls[-2:] == [
                    ("ensure", (scope,), {}),
                    ("request", (action, expected), {"timeout": 30, "scope_key": scope}),
                ], route
            for route in ("phone", "sms"):
                before = len(douyin_bridge_calls)
                status, _ = request_json(
                    base_url, "POST", f"/api/douyin-auth/{route}", {},
                    user_workspace_key=user_key, workspace_key=workspace_key, token=owner_token,
                )
                assert status == 400 and len(douyin_bridge_calls) == before, route
        finally:
            douyin_bridge.request_douyin_bridge = original_request_douyin_bridge
            douyin_bridge.ensure_douyin_bridge_process = original_ensure_douyin_bridge_process

        subject_session_key = "subject-shared-session"
        subject_request_id = "subject-shared-request"
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            ensure_web_agent_session_table(connection)
            owner_run, owner_run_created = create_run(
                connection,
                run_key="run_subject_owner",
                session_key=subject_session_key,
                workflow_key="workflow-subject-owner",
                kind="web-agent.ask",
                title="owner subject run",
                request_id=subject_request_id,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                actor="local-owner",
                role="owner",
            )
            editor_run, editor_run_created = create_run(
                connection,
                run_key="run_subject_editor",
                session_key=subject_session_key,
                workflow_key="workflow-subject-editor",
                kind="web-agent.ask",
                title="editor subject run",
                request_id=subject_request_id,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                actor="finance-editor",
                role="editor",
            )
            assert owner_run_created and editor_run_created
            save_session(
                connection,
                snapshot={"prompt": "owner-session"},
                keep=True,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                actor="local-owner",
                role="owner",
                session_key=subject_session_key,
            )
            save_session(
                connection,
                snapshot={"prompt": "editor-session"},
                keep=True,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                actor="finance-editor",
                role="editor",
                session_key=subject_session_key,
            )

        status, viewer_runs = request_json(
            base_url,
            "GET",
            f"/api/web-agent/runs?sessionKey={subject_session_key}",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 200 and viewer_runs["agentRuns"] == [], viewer_runs
        status, viewer_owner_run = request_json(
            base_url,
            "GET",
            f"/api/web-agent/runs/{owner_run['runKey']}",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 404, viewer_owner_run
        status, viewer_cancel = request_json(
            base_url,
            "POST",
            f"/api/web-agent/runs/{owner_run['runKey']}/cancel",
            {},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 403, viewer_cancel
        status, editor_cancel_owner = request_json(
            base_url,
            "POST",
            f"/api/web-agent/runs/{owner_run['runKey']}/cancel",
            {},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status == 404, editor_cancel_owner

        status, viewer_latest = request_json(
            base_url,
            "GET",
            "/api/web-agent/session",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 200 and viewer_latest["agentSession"] is None, viewer_latest
        status, viewer_owner_session = request_json(
            base_url,
            "GET",
            f"/api/web-agent/session?sessionKey={subject_session_key}",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 404, viewer_owner_session
        status, viewer_clear_owner = request_json(
            base_url,
            "POST",
            "/api/web-agent/session",
            {"action": "clear", "sessionKey": subject_session_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 404, viewer_clear_owner
        status, viewer_cross_run_save = request_json(
            base_url,
            "POST",
            "/api/web-agent/session",
            {
                "action": "save",
                "sessionKey": subject_session_key,
                "keep": True,
                "snapshot": {"prompt": "must-not-link-owner-run"},
                "currentRunKey": owner_run["runKey"],
            },
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 404, viewer_cross_run_save
        status, viewer_save = request_json(
            base_url,
            "POST",
            "/api/web-agent/session",
            {
                "action": "save",
                "sessionKey": subject_session_key,
                "keep": True,
                "expectedVersion": 0,
                "snapshot": {"prompt": "viewer-session"},
            },
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 200 and viewer_save["agentSession"]["actor"] == "finance-viewer", viewer_save
        status, viewer_clear = request_json(
            base_url,
            "POST",
            "/api/web-agent/session",
            {"action": "clear", "sessionKey": subject_session_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 200 and viewer_clear["cleared"] == 1, viewer_clear

        for token, expected_actor, expected_prompt, expected_run_key in (
            (owner_token, "local-owner", "owner-session", owner_run["runKey"]),
            (editor_token, "finance-editor", "editor-session", editor_run["runKey"]),
        ):
            status, scoped_session = request_json(
                base_url,
                "GET",
                f"/api/web-agent/session?sessionKey={subject_session_key}",
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=token,
            )
            assert status == 200, scoped_session
            assert scoped_session["agentSession"]["actor"] == expected_actor
            assert scoped_session["agentSession"]["snapshot"]["prompt"] == expected_prompt
            assert [item["runKey"] for item in scoped_session["recentRuns"]] == [expected_run_key]
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            owner_after_cross_cancel = get_run(connection, owner_run["runKey"])
            assert owner_after_cross_cancel["status"] != "canceled"
            assert owner_after_cross_cancel["cancelRequested"] is False
            assert get_session(
                connection,
                subject_session_key,
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                actor="local-owner",
                role="owner",
            )["snapshot"]["prompt"] == "owner-session"

        owner_operation = dashboard_server.OPERATION_REGISTRY.begin(
            "subject-owner-operation-http",
            user_key,
            workspace_key,
            "table-query",
            timeout_seconds=30,
            actor="local-owner",
            role="owner",
        )
        status, viewer_operation = request_json(
            base_url,
            "GET",
            "/api/operations/subject-owner-operation-http",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 200 and viewer_operation == {"operation": None, "pendingRegistration": True}
        status, viewer_operation_cancel = request_json(
            base_url,
            "POST",
            "/api/operations/subject-owner-operation-http/cancel",
            {},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 403, viewer_operation_cancel
        status, editor_operation_cancel = request_json(
            base_url,
            "POST",
            "/api/operations/subject-owner-operation-http/cancel",
            {},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status == 200 and editor_operation_cancel["pendingRegistration"] is True
        assert owner_operation.public()["cancelRequested"] is False
        status, editor_pre_cancel = request_json(
            base_url,
            "POST",
            "/api/operations/subject-pre-cancel-http/cancel",
            {},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status == 200 and editor_pre_cancel["pendingRegistration"] is True
        owner_after_editor_pre_cancel = dashboard_server.OPERATION_REGISTRY.begin(
            "subject-pre-cancel-http",
            user_key,
            workspace_key,
            "table-query",
            timeout_seconds=30,
            actor="local-owner",
            role="owner",
        )
        assert owner_after_editor_pre_cancel.public()["status"] == "running"
        owner_after_editor_pre_cancel.succeed()
        owner_operation.succeed()

        status, editor_create = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            {"name": "编辑者分析沙盒", "mode": "blank", "sourceWorkspaceKey": workspace_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status == 201 and editor_create["workspace"]["userWorkspaceKey"] == user_key

        # Batch transition refusals are definitive. A client must not keep
        # retrying an occupied slot as if the reservation reply had been lost.
        batch_scope = dict(user_workspace_key=user_key, workspace_key=editor_create["workspace"]["key"])
        batch_key = "member-first-batch-01"
        batch_path = f"/api/import-batches/{batch_key}"
        status, reserved = request_json(
            base_url, "POST", "/api/import-batches", {"batchKey": batch_key},
            request_key="reserve-member", token=editor_token, **batch_scope,
        )
        assert status == 200 and reserved["batch"]["status"] == "reserved", reserved
        # Reopening a page must let the original member recover a reservation
        # even if the previous tab vanished before the first job was created.
        for hidden_scope in ({**batch_scope, "token": owner_token}, {**import_scope, "token": editor_token}):
            status, hidden = request_json(base_url, "GET", "/api/import-batches", **hidden_scope)
            assert status == 200 and hidden["batch"] is None, hidden
        status, recovery = request_json(base_url, "GET", "/api/import-batches", token=editor_token, **batch_scope)
        assert status == 200 and recovery["batch"]["batchKey"] == batch_key, recovery
        pending = recovery["batch"]
        assert pending["succeededFiles"] == pending["activeJobs"] == 0
        assert set(pending) == {"batchKey", "createdAt", "succeededFiles", "activeJobs", "revision"}
        for path, payload, token, expected in (
            ("/api/import-batches", {"batchKey": "member-first-batch-02"}, owner_token, 409),
            (f"{batch_path}/complete", {}, editor_token, 409),
            (f"{batch_path}/cancel", {}, owner_token, 409),
            (f"{batch_path}/cancel", {"expectedRevision": "old"}, editor_token, 409),
            (f"{batch_path}/cancel", {"expectedRevision": None}, editor_token, 400),
            ("/api/import-batches/member-first-batch-02/cancel", {}, editor_token, 404),
        ):
            status, rejected = request_json(
                base_url, "POST", path, payload, token=token, request_key="reject-member", **batch_scope,
            )
            assert status == expected and rejected.get("committed") is False, (path, status, rejected)
        for _ in range(2):
            status, released = request_json(
                base_url, "POST", f"{batch_path}/cancel", {"expectedRevision": pending["revision"]},
                token=editor_token, **batch_scope,
            )
            assert status == 200 and released["batch"]["status"] == "canceled", released
        status, cleared = request_json(base_url, "GET", "/api/import-batches", token=editor_token, **batch_scope)
        assert status == 200 and cleared["batch"] is None, cleared

        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            connection.execute(
                'CREATE TABLE IF NOT EXISTS "__snapshot_http_probe" ("probe_key" TEXT PRIMARY KEY, "probe_value" TEXT NOT NULL)'
            )
            connection.execute('DELETE FROM "__snapshot_http_probe"')
            connection.execute(
                'INSERT INTO "__snapshot_http_probe" ("probe_key", "probe_value") VALUES (?, ?)',
                ("source-state", "before-snapshot"),
            )
            connection.commit()

        status, viewer_snapshot_list = request_json(
            base_url,
            "GET",
            "/api/workspace-snapshots",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 200, viewer_snapshot_list
        assert viewer_snapshot_list["currentWorkspaceKey"] == workspace_key

        status, viewer_snapshot_create = request_json(
            base_url,
            "POST",
            "/api/workspace-snapshots",
            {"label": "查看者越权恢复点"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
            request_key="http-workspace-snapshot-viewer-create",
        )
        assert status == 403, viewer_snapshot_create
        assert viewer_snapshot_create["code"] == "WORKSPACE_ROLE_FORBIDDEN"

        status, editor_snapshot_create = request_json(
            base_url,
            "POST",
            "/api/workspace-snapshots",
            {"label": "HTTP 手动恢复点"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
            request_key="http-workspace-snapshot-editor-create",
        )
        assert status == 201, editor_snapshot_create
        manual_snapshot = editor_snapshot_create["snapshot"]
        assert manual_snapshot["status"] == "ready"
        assert manual_snapshot["sourceWorkspaceKey"] == workspace_key
        assert manual_snapshot["reason"] == "manual"
        assert manual_snapshot["manifestSha256"]

        status, viewer_snapshot_list = request_json(
            base_url,
            "GET",
            "/api/workspace-snapshots",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 200, viewer_snapshot_list
        assert any(
            item["snapshotKey"] == manual_snapshot["snapshotKey"]
            for item in viewer_snapshot_list["snapshots"]
        )

        status, editor_snapshot_verify = request_json(
            base_url,
            "POST",
            f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/verify",
            {"sourceWorkspaceKey": workspace_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status == 200, editor_snapshot_verify
        assert editor_snapshot_verify["snapshot"]["manifestSha256"] == manual_snapshot["manifestSha256"]

        snapshot_digest_path = snapshot_directory(
            project_root, user_key, workspace_key, manual_snapshot["snapshotKey"],
        ) / SNAPSHOT_MANIFEST_DIGEST_NAME
        expected_snapshot_digest = snapshot_digest_path.read_bytes()
        try:
            snapshot_digest_path.write_bytes(b"\xff")
            status, damaged_snapshot_list = request_json(
                base_url, "GET", "/api/workspace-snapshots",
                user_workspace_key=user_key, workspace_key=workspace_key, token=viewer_token,
            )
            assert status == 200, damaged_snapshot_list
            original_snapshots = {item["snapshotKey"]: item for item in viewer_snapshot_list["snapshots"]}
            damaged_snapshots = {item["snapshotKey"]: item for item in damaged_snapshot_list["snapshots"]}
            damaged = damaged_snapshots.pop(manual_snapshot["snapshotKey"])
            original_snapshots.pop(manual_snapshot["snapshotKey"])
            assert damaged_snapshots == original_snapshots
            assert damaged["status"] == "invalid" and damaged["error"] == "快照清单摘要格式错误"
            status, damaged_snapshot_verify = request_json(
                base_url, "POST", f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/verify",
                {"sourceWorkspaceKey": workspace_key},
                user_workspace_key=user_key, workspace_key=workspace_key, token=editor_token,
            )
            assert status == 409 and damaged_snapshot_verify["code"] == "WORKSPACE_SNAPSHOT_INVALID", damaged_snapshot_verify
        finally:
            snapshot_digest_path.write_bytes(expected_snapshot_digest)

        status, invalid_snapshot_verify = request_json(
            base_url,
            "POST",
            f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/verify",
            [workspace_key],
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status == 400, invalid_snapshot_verify

        status, cross_user_snapshot_verify = request_json(
            base_url,
            "POST",
            f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/verify",
            {"sourceWorkspaceKey": created_user["workspace"]["key"]},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status in {404, 409}, cross_user_snapshot_verify
        assert cross_user_snapshot_verify["code"] == "WORKSPACE_SNAPSHOT_INVALID"

        restore_name = "HTTP 快照恢复副本"
        status, editor_snapshot_restore = request_json(
            base_url,
            "POST",
            f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/restore",
            {
                "sourceWorkspaceKey": workspace_key,
                "name": restore_name,
                "expectedManifestSha256": manual_snapshot["manifestSha256"],
            },
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
            request_key="http-workspace-snapshot-editor-restore",
        )
        assert status == 403, editor_snapshot_restore
        assert editor_snapshot_restore["code"] == "WORKSPACE_ROLE_FORBIDDEN"

        status, invalid_snapshot_restore = request_json(
            base_url,
            "POST",
            f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/restore",
            [workspace_key],
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
        )
        assert status == 400, invalid_snapshot_restore

        workspaces_before_restore = {
            item["key"]: item
            for item in load_workspace_registry(project_root, main_db)["workspaces"]
            if item.get("userWorkspaceKey") == user_key
        }
        status, stale_snapshot_restore = request_json(
            base_url,
            "POST",
            f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/restore",
            {
                "sourceWorkspaceKey": workspace_key,
                "name": restore_name,
                "expectedManifestSha256": "0" * 64,
            },
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-workspace-snapshot-stale-restore",
        )
        assert status == 409, stale_snapshot_restore
        assert stale_snapshot_restore["code"] == "WORKSPACE_SNAPSHOT_STALE"
        assert {
            item["key"]
            for item in load_workspace_registry(project_root, main_db)["workspaces"]
            if item.get("userWorkspaceKey") == user_key
        } == set(workspaces_before_restore), "过期清单摘要不得创建恢复副本"

        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            connection.execute(
                'UPDATE "__snapshot_http_probe" SET "probe_value" = ? WHERE "probe_key" = ?',
                ("after-snapshot", "source-state"),
            )
            connection.commit()

        status, restored_snapshot = request_json(
            base_url,
            "POST",
            f"/api/workspace-snapshots/{manual_snapshot['snapshotKey']}/restore",
            {
                "sourceWorkspaceKey": workspace_key,
                "name": restore_name,
                "expectedManifestSha256": manual_snapshot["manifestSha256"],
            },
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
            request_key="http-workspace-snapshot-owner-restore",
        )
        assert status == 201, restored_snapshot
        assert restored_snapshot["preExistingWorkspaceOverwritten"] is False
        restored_workspace = restored_snapshot["workspace"]
        assert restored_workspace["userWorkspaceKey"] == user_key
        assert restored_workspace["key"] not in workspaces_before_restore
        assert restored_workspace["name"] == restore_name
        _, restored_database = resolve_workspace_storage_path(
            project_root,
            main_db,
            restored_workspace["key"],
            expected_user_workspace_key=user_key,
        )
        with closing(open_business_database(
            restored_database,
            user_key,
            restored_workspace["key"],
            read_only=True,
        )) as connection:
            assert connection.execute(
                'SELECT "probe_value" FROM "__snapshot_http_probe" WHERE "probe_key" = ?',
                ("source-state",),
            ).fetchone()[0] == "before-snapshot"
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            assert connection.execute(
                'SELECT "probe_value" FROM "__snapshot_http_probe" WHERE "probe_key" = ?',
                ("source-state",),
            ).fetchone()[0] == "after-snapshot", "恢复不得覆盖来源沙盒"

        status, exported_config = request_json(
            base_url,
            "GET",
            "/api/config-export",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
        )
        assert status == 200 and isinstance(exported_config.get("tables"), dict), exported_config
        source_database_before_failed_apply = protected_db.read_bytes()
        original_create_workspace_snapshot = dashboard_server.create_workspace_snapshot

        def fail_snapshot_creation(*args, **kwargs):
            raise dashboard_server.WorkspaceSnapshotError("injected snapshot failure")

        dashboard_server.create_workspace_snapshot = fail_snapshot_creation
        try:
            status, failed_config_apply = request_json(
                base_url,
                "POST",
                "/api/config-apply",
                {"confirm": True, "config": exported_config},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key="http-config-apply-snapshot-failure",
            )
        finally:
            dashboard_server.create_workspace_snapshot = original_create_workspace_snapshot
        assert status == 409, failed_config_apply
        assert failed_config_apply["code"] == "WORKSPACE_SNAPSHOT_REQUIRED"
        assert protected_db.read_bytes() == source_database_before_failed_apply, "恢复点失败后配置不得写入"

        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            connection.execute(
                'CREATE SEQUENCE IF NOT EXISTS "app_nav_http_roles_id_seq" START 1'
            )
            connection.execute(
                '''
                CREATE TABLE IF NOT EXISTS "应用导航" (
                    "id" BIGINT PRIMARY KEY DEFAULT nextval('app_nav_http_roles_id_seq'),
                    "模块键" TEXT NOT NULL UNIQUE,
                    "模块名称" TEXT NOT NULL,
                    "模块类型" TEXT NOT NULL,
                    "数据表键" TEXT NOT NULL DEFAULT '',
                    "排序" INTEGER NOT NULL DEFAULT 0,
                    "创建时间" TEXT NOT NULL,
                    "更新时间" TEXT NOT NULL,
                    "创建来源" TEXT NOT NULL DEFAULT 'manual',
                    "Agent可管理" INTEGER NOT NULL DEFAULT 0,
                    "领域增强来源JSON" TEXT NOT NULL DEFAULT '{}'
                )
                '''
            )
            connection.execute(
                'CREATE TABLE "snapshot_replace_target" ("record_id" TEXT PRIMARY KEY, "record_value" TEXT)'
            )
            connection.execute(
                'INSERT INTO "snapshot_replace_target" ("record_id", "record_value") VALUES (?, ?)',
                ("old", "before-replace"),
            )
            connection.execute(
                '''
                INSERT INTO "应用导航" (
                    "模块键", "模块名称", "模块类型", "数据表键", "排序",
                    "创建时间", "更新时间", "创建来源", "Agent可管理", "领域增强来源JSON"
                ) VALUES (?, ?, 'table', ?, 10, ?, ?, 'manual', 0, '{}')
                ''',
                (
                    "snapshot-replace-module",
                    "快照替换回归表",
                    "snapshot_replace_target",
                    "2026-08-12T00:00:00",
                    "2026-08-12T00:00:00",
                ),
            )
            ensure_fixture_catalog_tables(connection)
            connection.commit()
        original_invalidate_table_query_cache = dashboard_server.invalidate_table_query_cache
        original_write_payload_files = dashboard_server.write_payload_files

        def fail_post_commit_cache_refresh(*_args, **_kwargs):
            raise RuntimeError("injected post-commit cache failure")

        def fail_post_commit_payload_refresh(*_args, **_kwargs):
            raise RuntimeError("injected post-commit payload failure")

        metadata_refresh_cases = (
            (
                "table-fields",
                {"fields": [{"name": "record_value", "label": "回归显示名", "type": "text"}]},
                "updatedTableFields",
                "字段配置",
            ),
            (
                "metric-formulas",
                {"action": "upsert", "metric": {
                    "metricKey": "http-refresh-count", "name": "回归计数", "formulaText": "COUNT([record_value])",
                }},
                "savedMetricFormula",
                "指标公式",
            ),
            (
                "calculated-fields",
                {"action": "upsert", "field": {
                    "fieldKey": "http-refresh-formula", "name": "合成公式", "formulaText": "1 + 2",
                }},
                "savedCalculatedField",
                "附加字段",
            ),
            (
                "calculated-fields",
                {"fields": [{"fieldKey": "http-refresh-formula", "label": "合成公式显示名"}]},
                "updatedCalculatedFields",
                "附加字段配置",
            ),
            (
                "calculated-fields",
                {"action": "delete", "fieldKey": "http-refresh-formula"},
                "deletedCalculatedField",
                "附加字段",
            ),
        )
        exported_keys = []

        def record_failed_payload_refresh(response):
            assert (dashboard_server.active_user_workspace_key(), dashboard_server.active_workspace_key()) == (
                user_key, workspace_key,
            )
            exported_keys.append(set(response))
            fail_post_commit_payload_refresh()

        with (
            patch.object(dashboard_server, "invalidate_table_query_cache", side_effect=fail_post_commit_cache_refresh)
            as cache_refresh,
            patch.object(dashboard_server, "write_payload_files", side_effect=record_failed_payload_refresh),
        ):
            for route, payload, response_key, action_label in metadata_refresh_cases:
                receipts = []
                for replayed in (False,) if payload.get("action") == "delete" else (False, True):
                    status, result = request_json(
                        base_url, "POST", f"/api/{route}/snapshot_replace_target", payload,
                        user_workspace_key=user_key, workspace_key=workspace_key, token=owner_token,
                        request_key=f"http-roles-post-commit-{response_key}",
                    )
                    assert status == 200, result
                    assert response_key in result and "config" in result and "committed" not in result, result
                    assert result["audit"]["replayed"] is replayed, result["audit"]
                    assert result["warnings"] == [
                        f"{action_label}已提交，但查询缓存刷新失败：injected post-commit cache failure",
                        f"{action_label}已提交，但运行时载荷文件刷新失败：injected post-commit payload failure",
                    ], result["warnings"]
                    receipts.append(result["audit"]["eventKey"])
                    if route == "calculated-fields":
                        assert not ({response_key, "unitValidation", "audit"} & exported_keys[-1]), exported_keys[-1]
                assert receipts[0] == receipts[-1], receipts
            assert len(exported_keys) == 9

            view_refresh_cases = (
                ("create", {"moduleKey": "snapshot-replace-module", "tableKey": "snapshot_replace_target",
                            "name": "视图刷新回归", "config": {}}, "createdViewKey", "视图创建"),
                ("update", {"name": "视图刷新回归更新"}, "updatedViewKey", "视图更新"),
                ("delete", {"action": "delete"}, "deletedViewKey", "视图删除"),
            )
            view_key = ""
            for action, payload, response_key, action_label in view_refresh_cases:
                route = "/api/table-views" if action == "create" else f"/api/table-views/{view_key}"
                scope_options = {
                    "user_workspace_key": user_key, "workspace_key": workspace_key, "token": owner_token,
                    "request_key": f"http-roles-post-commit-view-{action}",
                }
                previous_exports = len(exported_keys)
                status, result = request_json(base_url, "POST", route, payload, **scope_options)
                assert status == 200, result
                if action == "create":
                    view_key = result[response_key]
                assert result[response_key] == view_key and result["audit"]["replayed"] is False, result
                assert "committed" not in result, result
                view_names = [view["name"] for view in result["config"]["tableViews"] if view["viewKey"] == view_key]
                assert view_names == ([] if action == "delete" else [payload["name"]]), view_names
                assert len(exported_keys) == previous_exports + 1
                assert not ({response_key, "audit", "warnings"} & exported_keys[-1]), exported_keys[-1]
                warning = f"{action_label}已提交，但运行时载荷文件刷新失败：injected post-commit payload failure"
                assert result["warnings"] == [warning], result

                status, replay = request_json(base_url, "POST", route, payload, **scope_options)
                if action == "delete":
                    assert status == 404 and len(exported_keys) == previous_exports + 1, replay
                else:
                    assert status == 200 and replay[response_key] == view_key, replay
                    assert replay["audit"] == {**result["audit"], "replayed": True}, replay["audit"]
                    assert replay["warnings"] == [warning], replay
                    assert len(exported_keys) == previous_exports + 2
                    assert not ({response_key, "audit", "warnings"} & exported_keys[-1]), exported_keys[-1]

            dashboard_refresh_cases = (
                ("create", {"name": "仪表盘刷新回归"}, "createdDashboardKey", "仪表盘创建"),
                ("update", {"name": "仪表盘刷新回归更新"}, "updatedDashboardKey", "仪表盘更新"),
                ("delete", {"action": "delete"}, "deletedDashboardKey", "仪表盘删除"),
            )
            dashboard_key = ""
            dashboard_scope = {"user_workspace_key": user_key, "workspace_key": workspace_key, "token": owner_token}
            with patch.object(dashboard_server, "write_payload_files", return_value=[]):
                status, keeper = request_json(base_url, "POST", "/api/dashboards", {"name": "保留仪表盘"},
                                              **dashboard_scope, request_key="http-roles-dashboard-keeper")
            assert status == 200, keeper
            for action, payload, response_key, action_label in dashboard_refresh_cases:
                if action == "delete":
                    status, versions = request_json(base_url, "GET", f"/api/dashboard-versions?dashboardKey={dashboard_key}", **dashboard_scope)
                    assert status == 200 and [version["version"] for version in versions["versions"]] == [
                        saved_version + 1, saved_version, saved_version - 1,
                    ], versions
                if action == "update":
                    status, saved_modules = request_json(base_url, "POST", "/api/dashboard-modules", {
                        "dashboardKey": dashboard_key, "dashboardName": "仪表盘刷新回归",
                        "widgets": [{"id": "http-refresh-dashboard-text", "type": "text", "title": "合成组件"}],
                    }, **dashboard_scope, request_key="http-roles-post-commit-dashboard-modules")
                    assert status == 200 and saved_modules["savedDashboardModules"] == 1, saved_modules
                    saved_version = saved_modules["dashboardVersion"]["version"]
                    assert {"dashboardVersion", "audit", "committed"} <= exported_keys[-1], exported_keys[-1]

                route = "/api/dashboards" if action == "create" else f"/api/dashboards/{dashboard_key}"
                request_key = f"http-roles-post-commit-dashboard-{action}"
                previous_exports = len(exported_keys)
                for replayed in (False, True):
                    status, result = request_json(base_url, "POST", route, payload, **dashboard_scope, request_key=request_key)
                    if action == "delete" and replayed:
                        assert status == 404 and len(exported_keys) == previous_exports + 1, result
                        continue
                    assert status == 200 and "committed" not in result, result
                    if action == "create" and not replayed:
                        dashboard_key = result[response_key]
                    assert result[response_key] == dashboard_key and result["audit"]["replayed"] is replayed, result
                    if replayed:
                        assert result["audit"]["eventKey"] == event_key, result["audit"]
                    else:
                        event_key = result["audit"]["eventKey"]
                    widgets = [item for item in result["config"]["dashboardModules"] if item["dashboardKey"] == dashboard_key]
                    assert len(widgets) == int(action == "update"), widgets
                    assert len(exported_keys) == previous_exports + 1 + int(replayed)
                    assert not ({response_key, "audit", "warnings"} & exported_keys[-1]), exported_keys[-1]
                    assert result["warnings"] == [
                        f"{action_label}已提交，但运行时载荷文件刷新失败：injected post-commit payload failure",
                    ], result
            status, versions = request_json(base_url, "GET", f"/api/dashboard-versions?dashboardKey={dashboard_key}", **dashboard_scope)
            assert status == 200 and versions["count"] == 0 and versions["versions"] == [], versions
            with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
                history = connection.execute(
                    'SELECT "版本号" FROM "仪表盘版本" WHERE "仪表盘键" = ? ORDER BY "版本号" DESC',
                    (dashboard_key,),
                ).fetchall()
                assert [row[0] for row in history] == [saved_version + 1, saved_version, saved_version - 1], history
            assert [call.args for call in cache_refresh.call_args_list] == [("snapshot_replace_target",)] * 9

        dashboard_server.invalidate_table_query_cache = fail_post_commit_cache_refresh
        dashboard_server.write_payload_files = fail_post_commit_payload_refresh
        try:
            status, successful_replace = request_multipart(
                base_url,
                "/api/module-import",
                {"mode": "replace", "tableKey": "snapshot_replace_target"},
                "snapshot-replace.csv",
                "record_id,record_value\nnew,after-replace\n".encode("utf-8-sig"),
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
            )
        finally:
            dashboard_server.invalidate_table_query_cache = original_invalidate_table_query_cache
            dashboard_server.write_payload_files = original_write_payload_files
        assert status == 410, json.dumps(successful_replace, ensure_ascii=True)
        assert successful_replace["code"] == "LEGACY_IMPORT_ENDPOINT_REMOVED", successful_replace
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            assert [tuple(row) for row in connection.execute(
                'SELECT "record_id", "record_value" FROM "snapshot_replace_target"'
            ).fetchall()] == [("old", "before-replace")]

            connection.execute(
                'CREATE TABLE "source_delete_replay_target" ("record_id" TEXT PRIMARY KEY, "record_value" TEXT)'
            )
            connection.execute(
                'INSERT INTO "source_delete_replay_target" ("record_id", "record_value") VALUES (?, ?)',
                ("delete-me", "before-delete"),
            )
            connection.execute(
                '''
                INSERT INTO "应用导航" (
                    "模块键", "模块名称", "模块类型", "数据表键", "排序",
                    "创建时间", "更新时间", "创建来源", "Agent可管理", "领域增强来源JSON"
                ) VALUES (?, ?, 'table', ?, 20, ?, ?, 'manual', 0, '{}')
                ''',
                (
                    "source-delete-replay-module",
                    "数据源删除重放回归表",
                    "source_delete_replay_target",
                    "2026-08-12T00:00:00",
                    "2026-08-12T00:00:00",
                ),
            )
            connection.commit()
        snapshot_key_suffix = ":snapshot:before-source-delete"
        source_delete_request_key = "http-SourceDelete-Success-Replay".ljust(201 - len(snapshot_key_suffix), "K")
        dashboard_server.invalidate_table_query_cache = fail_post_commit_cache_refresh
        dashboard_server.write_payload_files = fail_post_commit_payload_refresh
        try:
            status, first_source_delete = request_json(
                base_url,
                "POST",
                "/api/navigation/source-delete-replay-module",
                {"action": "delete"},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=owner_token,
                request_key=source_delete_request_key,
            )
            assert status == 200, first_source_delete
            assert first_source_delete["audit"]["replayed"] is False
            assert first_source_delete["committed"] is True, first_source_delete
            assert len(first_source_delete["warnings"]) == 2, first_source_delete
            with patch.object(
                snapshot_artifacts, "load_verified_snapshot", wraps=snapshot_artifacts.load_verified_snapshot,
            ) as verified_artifacts:
                status, replayed_source_delete = request_json(
                    base_url,
                    "POST",
                    "/api/navigation/source-delete-replay-module",
                    {"action": "delete"},
                    user_workspace_key=user_key,
                    workspace_key=workspace_key,
                    token=owner_token,
                    request_key=source_delete_request_key,
                )
            assert [call.args[1:] for call in verified_artifacts.call_args_list] == [
                (user_key, workspace_key, first_source_delete["recoverySnapshot"]["snapshotKey"]),
            ]
        finally:
            dashboard_server.invalidate_table_query_cache = original_invalidate_table_query_cache
            dashboard_server.write_payload_files = original_write_payload_files
        assert status == 200, replayed_source_delete
        assert replayed_source_delete["audit"]["replayed"] is True
        assert replayed_source_delete["committed"] is True, replayed_source_delete
        assert len(replayed_source_delete["warnings"]) == 2, replayed_source_delete
        assert replayed_source_delete["audit"]["eventKey"] == first_source_delete["audit"]["eventKey"]
        assert (
            replayed_source_delete["recoverySnapshot"]["snapshotKey"]
            == first_source_delete["recoverySnapshot"]["snapshotKey"]
        )
        snapshot_request_digest = hashlib.sha256((source_delete_request_key + snapshot_key_suffix).encode("utf-8")).hexdigest()
        original_snapshot = next(
            snapshot
            for snapshot in list_workspace_snapshots(project_root, main_db, user_key, workspace_key)
            if snapshot["snapshotKey"] == first_source_delete["recoverySnapshot"]["snapshotKey"]
        )
        assert original_snapshot["requestKey"] == f"workspace-snapshot-{snapshot_request_digest}"
        assert original_snapshot["manifestSha256"] == first_source_delete["recoverySnapshot"]["manifestSha256"]
        assert original_snapshot["manifestSha256"] == replayed_source_delete["recoverySnapshot"]["manifestSha256"]
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            assert connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                ("source_delete_replay_target",),
            ).fetchone() is None

        connector_file = project_root / user_key / workspace_key / "snapshot-connector-replace.csv"
        connector_file.parent.mkdir(parents=True, exist_ok=True)
        connector_file.write_text(
            "record_id,record_value\nconnector,after-connector-replace\n",
            encoding="utf-8-sig",
        )
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            timestamp = "2026-08-12T00:00:00"
            connection.execute(
                f'''
                INSERT INTO "{CONNECTOR_TABLE}" (
                    "连接器键", "连接器名称", "连接器类型", "提供方", "状态",
                    "配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间"
                ) VALUES (?, ?, 'file', 'local', 'active', ?, '{{}}', '', 30, ?, ?)
                ''',
                (
                    "snapshot-replace-connector",
                    "恢复点替换连接器",
                    json.dumps({
                        "filePath": str(connector_file),
                        "importMode": "replace",
                        "targetTableKey": "snapshot_replace_target",
                    }, ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
            connection.commit()
        previous_connector_allowed_dirs = os.environ.get("BI_CONNECTOR_ALLOWED_DIRS")
        os.environ["BI_CONNECTOR_ALLOWED_DIRS"] = str(project_root)
        dashboard_server.invalidate_table_query_cache = fail_post_commit_cache_refresh
        dashboard_server.write_payload_files = fail_post_commit_payload_refresh
        try:
            status, viewer_connector_sync = request_json(
                base_url,
                "POST",
                "/api/connectors/snapshot-replace-connector/sync",
                {},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=viewer_token,
                request_key="http-connector-sync-viewer-forbidden",
            )
            assert status == 403, viewer_connector_sync
            assert viewer_connector_sync["code"] == "WORKSPACE_ROLE_FORBIDDEN", viewer_connector_sync
            with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
                assert [tuple(row) for row in connection.execute(
                    'SELECT "record_id", "record_value" FROM "snapshot_replace_target"'
                ).fetchall()] == [("old", "before-replace")]
            status, connector_sync = request_json(
                base_url,
                "POST",
                "/api/connectors/snapshot-replace-connector/sync",
                {},
                user_workspace_key=user_key,
                workspace_key=workspace_key,
                token=editor_token,
                request_key="http-connector-sync-post-commit-warning",
            )
        finally:
            dashboard_server.invalidate_table_query_cache = original_invalidate_table_query_cache
            dashboard_server.write_payload_files = original_write_payload_files
            if previous_connector_allowed_dirs is None:
                os.environ.pop("BI_CONNECTOR_ALLOWED_DIRS", None)
            else:
                os.environ["BI_CONNECTOR_ALLOWED_DIRS"] = previous_connector_allowed_dirs
        assert status == 200, connector_sync
        assert connector_sync["committed"] is True, connector_sync
        assert connector_sync["audit"]["replayed"] is False, connector_sync
        assert connector_sync["recoverySnapshot"]["status"] == "ready", connector_sync
        assert len(connector_sync["warnings"]) == 2, connector_sync
        with closing(open_business_database(protected_db, user_key, workspace_key)) as connection:
            assert [tuple(row) for row in connection.execute(
                'SELECT "record_id", "record_value" FROM "snapshot_replace_target"'
            ).fetchall()] == [("connector", "after-connector-replace")]

        set_user_workspace_member(
            project_root, user_key, "finance-editor", "财务编辑者", "viewer"
        )
        status, _ = request_json(
            base_url,
            "POST",
            "/api/workspaces",
            {"name": "旧编辑令牌越权沙盒", "mode": "blank", "sourceWorkspaceKey": workspace_key},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=editor_token,
        )
        assert status == 403, "CLI 降级成员后旧令牌必须立即应用新角色"

        status, _ = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}/members",
            {
                "memberKey": "finance-viewer",
                "displayName": "财务查看者",
                "role": "viewer",
                "enabled": False,
            },
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
        )
        assert status == 200
        status, _ = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=viewer_token,
        )
        assert status == 401, "成员停用后旧令牌必须立即失效"

        status, password_update = request_json(
            base_url,
            "POST",
            f"/api/user-workspaces/{user_key}/password",
            {"password": "owner-secret-2", "confirmPassword": "owner-secret-2"},
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=owner_token,
        )
        assert status == 200 and password_update["token"]
        status, bootstrap = request_json(
            base_url,
            "GET",
            "/api/app-bootstrap",
            user_workspace_key=user_key,
            workspace_key=workspace_key,
            token=password_update["token"],
        )
        assert status == 200 and bootstrap["session"] == {"memberKey": "local-owner", "role": "owner"}
        exercise_web_agent_shutdown_during_archive(base_url, project_root, main_db)
        registry_db = project_root / "workspaces" / "workspace_registry.sqlite"
        with closing(sqlite3.connect(registry_db)) as connection:
            connection.row_factory = sqlite3.Row
            intent_rows = connection.execute(
                "SELECT request_key, action_key, user_workspace_key, actor, role, source, payload_json "
                "FROM workspace_mutation_intents "
                "WHERE request_key LIKE 'http-%' ORDER BY created_at"
            ).fetchall()
        assert intent_rows
        assert all(row["source"] == "frontend" for row in intent_rows)
        assert all(row["actor"] and row["role"] for row in intent_rows)
        serialized_intent_payloads = "\n".join(str(row["payload_json"]) for row in intent_rows)
        assert "http-idempotency-secret" not in serialized_intent_payloads
        assert '"password"' not in serialized_intent_payloads
        assert any(
            row["user_workspace_key"] == user_key and row["action_key"] == "workspace.create"
            for row in intent_rows
        ), "工作区管理审计必须写入注册表审计库"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        dashboard_server.TABLE_QUERY_CACHE.clear()
        gc.collect()
        time.sleep(0.2)

print("workspace HTTP roles regression: ok")

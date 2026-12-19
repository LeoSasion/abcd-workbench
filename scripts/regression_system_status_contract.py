import argparse
import json
import os
import subprocess
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib import parse, request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.lib.regression_fixtures import CONTROL_DATABASE_NAME, require_fixture_project
from workspace_registry import DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY


PYTHON = sys.executable
LIVE_BASE_URL = "http://localhost:8765"
ISOLATED = (os.environ.get("ABCD_ISOLATED_REGRESSION_ROOT") == str(ROOT)
            and ROOT.parent.name == "tmp" and ROOT.name.startswith("reg-"))
REQUIRE_HTTP = os.environ.get("BI_REQUIRE_HTTP_STATUS_CONTRACT") == "1"
HTTP_SCOPE_HEADERS = {
    "X-BI-User-Workspace-Key": DEFAULT_USER_WORKSPACE_KEY,
    "X-BI-Workspace-Key": DEFAULT_WORKSPACE_KEY,
}


def assert_contract(payload: dict, source: str) -> None:
    if "ok" not in payload:
        raise AssertionError(f"{source} missing top-level ok")
    health = payload.get("health")
    if not isinstance(health, dict) or "ok" not in health:
        raise AssertionError(f"{source} missing health.ok")
    if payload["ok"] is not True or health["ok"] is not True:
        raise AssertionError(f"{source} must report ok=true and health.ok=true")
    if "summary" not in payload or not isinstance(payload["summary"], dict):
        raise AssertionError(f"{source} missing summary")
    connectors = payload.get("connectors")
    if (
        not isinstance(connectors, dict)
        or connectors.get("executableTypes") != ["file"]
        or connectors.get("pausedHistoricalTypes") != ["api", "erp", "database"]
    ):
        raise AssertionError(f"{source} connector executor policy drifted")
    imports = payload.get("imports")
    if not isinstance(imports, dict) or not isinstance(imports.get("byStatus"), dict):
        raise AssertionError(f"{source} missing import summary contract")
    if int(imports.get("total") or 0) != int(payload["summary"].get("importJobs") or 0):
        raise AssertionError(f"{source} import totals drifted between summary and imports")
    if sum(int(value or 0) for value in imports["byStatus"].values()) != int(imports.get("total") or 0):
        raise AssertionError(f"{source} import status counts do not add up to the durable total")
    query_diagnostics = payload.get("queryDiagnostics")
    if not isinstance(query_diagnostics, dict) or not {"total", "failed", "slow", "byType", "recent"}.issubset(query_diagnostics):
        raise AssertionError(f"{source} missing query diagnostics contract")
    agent_runs = payload.get("agentRuns")
    required_agent_run_fields = {"total", "active", "failed", "byStatus", "longestRun", "recentFailedStage", "recentFailures"}
    if not isinstance(agent_runs, dict) or not required_agent_run_fields.issubset(agent_runs):
        raise AssertionError(f"{source} missing agent run monitoring contract")
    if not isinstance(agent_runs["recentFailures"], list):
        raise AssertionError(f"{source} agent run failures must be a list")
    audit = payload.get("audit")
    if not isinstance(audit, dict) or not isinstance(audit.get("recent"), list):
        raise AssertionError(f"{source} missing audit contract")


def load_cli_status(fixture_root: Path | None) -> dict:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    script = (fixture_root or ROOT) / "bi_cli.py"
    completed = subprocess.run(
        [PYTHON, str(script), "--json", "status"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        env=env,
    )
    stdout = decode_output(completed.stdout)
    stderr = decode_output(completed.stderr)
    if completed.returncode != 0:
        raise RuntimeError(stderr or stdout)
    return json.loads(stdout)


def decode_output(value: bytes) -> str:
    for encoding in ("utf-8", "gb18030"):
        try:
            return value.decode(encoding)
        except UnicodeDecodeError:
            continue
    return value.decode("utf-8", errors="replace")


class RejectRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AssertionError(f"Expected a direct fixture response, got HTTP {code}")


def load_http_payload(base_url: str, route: str, *, timeout: int, open_request) -> dict | None:
    try:
        scoped_request = request.Request(parse.urljoin(base_url, route), headers=HTTP_SCOPE_HEADERS)
        with open_request(scoped_request, timeout=timeout) as response:
            if response.status != 200:
                raise AssertionError(f"{scoped_request.full_url} returned HTTP {response.status}, expected 200")
            return json.loads(response.read().decode("utf-8"))
    except OSError:
        if ISOLATED:
            raise
        return None


@contextmanager
def serve_fixture(project: Path):
    import dashboard_server

    with patch.multiple(dashboard_server, ROOT=project, DB_PATH=project / CONTROL_DATABASE_NAME):
        with dashboard_server.DashboardHttpServer(("127.0.0.1", 0), dashboard_server.DashboardHandler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()
                thread.join()
                dashboard_server.shutdown_web_agent_schedulers()


def assert_http_contract(base_url: str, *, require_dashboard: bool) -> None:
    open_request = (
        request.build_opener(request.ProxyHandler({}), RejectRedirect()).open
        if require_dashboard
        else request.urlopen
    )
    http_payload = load_http_payload(base_url, "/api/system-status", timeout=10, open_request=open_request)
    if http_payload is None:
        raise AssertionError("/api/system-status missing or not serving the current system status contract")

    assert_contract(http_payload, "/api/system-status")
    dashboard_payload = load_http_payload(
        base_url, "/api/dashboard-data", timeout=15, open_request=open_request,
    )
    if dashboard_payload is None:
        if require_dashboard:
            raise AssertionError("/api/dashboard-data missing from the status contract check")
        return

    task_jobs = dashboard_payload.get("config", {}).get("importJobs", [])
    if not isinstance(task_jobs, list):
        raise AssertionError("/api/dashboard-data config.importJobs must be a list")
    if int(http_payload["imports"].get("total") or 0) != len(task_jobs):
        raise AssertionError("system status import total drifted from the task center durable job list")


def assert_independent_workspace_status(project: Path, base_url: str) -> None:
    import dashboard_server
    from benchmark_large_data import request_get_json
    from workspace_registry import create_user_workspace

    control = project / CONTROL_DATABASE_NAME
    user, sandbox = create_user_workspace(project, control, "Independent status fixture", password=None)
    first_scope = (DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY)
    other_scope = (user["key"], sandbox["key"])
    first_build_entered = threading.Event()
    release_first_build = threading.Event()
    builds: Counter[tuple[str, str]] = Counter()
    build_status = dashboard_server.build_system_status
    dashboard_server.SYSTEM_STATUS_CACHE.clear()

    def build_with_paused_scope(connection, db, *, user_workspace_key, workspace_key, project_root):
        scope = (user_workspace_key, workspace_key)
        builds[scope] += 1
        if scope == first_scope:
            first_build_entered.set()
            assert release_first_build.wait(15), "Did not release the paused scope"
        return build_status(
            connection, db, user_workspace_key=user_workspace_key, workspace_key=workspace_key,
            project_root=project_root,
        )

    def get_status(scope):
        return request_get_json(base_url, "/api/system-status", 15, headers={
            "X-BI-User-Workspace-Key": scope[0], "X-BI-Workspace-Key": scope[1],
        })

    with (
        patch.object(dashboard_server, "build_system_status", build_with_paused_scope),
        patch.object(dashboard_server.SYSTEM_STATUS_CACHE, "_clock", return_value=1.0),
        ThreadPoolExecutor(max_workers=3) as pool,
    ):
        first = pool.submit(get_status, first_scope)
        try:
            assert first_build_entered.wait(8), "The first scope never reached the status builder"
            duplicate = pool.submit(get_status, first_scope)
            independent = pool.submit(get_status, other_scope)
            independent_status = independent.result(timeout=7)
        finally:
            release_first_build.set()
        first_status = first.result(timeout=8)
        assert duplicate.result(timeout=8) == first_status
    for scope, payload in ((first_scope, first_status), (other_scope, independent_status)):
        assert_contract(payload, "scoped system status")
        assert (payload["workspace"]["userWorkspaceKey"], payload["workspace"]["key"]) == scope
    assert builds == {first_scope: 1, other_scope: 1}, builds


def assert_model_save_invalidates_inflight_status(project: Path, base_url: str) -> None:
    import bi_metadata
    import dashboard_server
    import llm_config_registry
    from benchmark_large_data import request_get_json, request_json_error
    from workspace_registry import create_user_workspace

    control = project / CONTROL_DATABASE_NAME
    user, sandbox = create_user_workspace(project, control, "Status model fixture", password=None)
    read_model, release_status = threading.Event(), threading.Event()
    build_status = dashboard_server.build_system_status

    def pause_after_reading_model(*args, **kwargs):
        payload = build_status(*args, **kwargs)
        if not read_model.is_set():
            read_model.set()
            assert release_status.wait(15), "Did not release the status snapshot"
        return payload

    def save_model(variant):
        status, receipt = request_json_error(base_url, "/api/llm-config", {
            "apiKey": "synthetic-model-placeholder", "modelVariant": variant,
            "requestKey": f"status-model-{variant}",
        }, 10)
        assert status == 200 and receipt["savedLlmStatus"]["modelVariant"] == variant

    def read_status_model():
        status = request_get_json(base_url, "/api/system-status", 15, headers={
            "X-BI-User-Workspace-Key": user["key"], "X-BI-Workspace-Key": sandbox["key"],
        })
        return status["llm"]["modelVariant"]

    with (
        patch.object(bi_metadata, "LLM_PROJECT_ROOT", project),
        patch.object(dashboard_server, "test_llm_config_connection", return_value={"ok": True}),
        patch("llm_client.urllib_request.urlopen", side_effect=AssertionError("External model connection")),
        patch.object(dashboard_server.SYSTEM_STATUS_CACHE, "_clock", return_value=1.0),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        save_model("flash")
        with patch.object(
            llm_config_registry, "_load_global_llm_private_config",
            wraps=llm_config_registry._load_global_llm_private_config,
        ) as model_reads:
            assert read_status_model() == "flash"
        assert model_reads.call_count == 1, "A cold system status request should read the persisted model once"
        dashboard_server.SYSTEM_STATUS_CACHE.clear()

        with patch.object(dashboard_server, "build_system_status", side_effect=pause_after_reading_model) as builds:
            inflight = pool.submit(read_status_model)
            try:
                assert read_model.wait(8), "Status request did not read the prior model configuration"
                save_model("pro")
            finally:
                release_status.set()
            assert inflight.result(timeout=8) == "flash"
            assert read_status_model() == "pro", "An invalidated report was cached after the model save"
            assert read_status_model() == "pro" and builds.call_count == 2

            # The separate CLI process cannot clear this server's in-memory cache.
            read_model.clear()
            release_status.clear()
            dashboard_server.SYSTEM_STATUS_CACHE.clear()
            inflight = pool.submit(read_status_model)
            try:
                assert read_model.wait(8), "Status request did not read the model before the CLI save"
                saved = subprocess.run(
                    [PYTHON, "-B", str(project / "bi_cli.py"), "--workspace", DEFAULT_WORKSPACE_KEY, "--json",
                     "llm-config", "--set", "--model-variant", "flash", "--request-key", "status-model-cli-flash"],
                    cwd=ROOT, capture_output=True, timeout=10,
                    env={**os.environ, "DEEPSEEK_API_KEY": "", "DEEPSEEK_V4_API_KEY": ""},
                )
                assert saved.returncode == 0, decode_output(saved.stderr)
                assert json.loads(decode_output(saved.stdout))["modelVariant"] == "flash"
            finally:
                release_status.set()
            assert inflight.result(timeout=8) == "pro"
            assert read_status_model() == "flash", "An old report was cached after the CLI model save"
            assert read_status_model() == "flash" and builds.call_count == 4


def live_base_url(value: str) -> str:
    try:
        target = parse.urlsplit(value)
        target.port  # Validate an explicit port before running the live checks.
    except ValueError as error:
        raise argparse.ArgumentTypeError("Provide a valid HTTP(S) live URL") from error
    if target.scheme not in {"http", "https"} or not target.hostname or target.username is not None:
        raise argparse.ArgumentTypeError("Provide an HTTP(S) live URL without credentials")
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--fixture-root", type=Path)
    target.add_argument("--live-base-url", type=live_base_url, default=LIVE_BASE_URL)
    target.add_argument("--http-only", help="校验指定本机合成实例")
    args = parser.parse_args()
    if args.http_only:
        target = parse.urlsplit(args.http_only)
        if (target.scheme != "http" or target.hostname != "127.0.0.1" or not target.port or target.port < 10000
                or target.username is not None or target.path not in ("", "/") or target.query or target.fragment):
            parser.error("请提供明确的本机合成实例地址")
        assert_http_contract(args.http_only.rstrip("/"), require_dashboard=True)
        print("system status contract regression passed")
        return
    fixture_root = require_fixture_project(args.fixture_root) if args.fixture_root is not None else None

    if fixture_root is None and not REQUIRE_HTTP:
        parser.error("Provide --fixture-root or explicitly set BI_REQUIRE_HTTP_STATUS_CONTRACT=1 for the live service")

    assert_contract(load_cli_status(fixture_root), "bi_cli status")
    if fixture_root is None:
        assert_http_contract(args.live_base_url, require_dashboard=False)
    else:
        with serve_fixture(fixture_root) as url:
            assert_http_contract(url, require_dashboard=True)
            assert_independent_workspace_status(fixture_root, url)
            assert_model_save_invalidates_inflight_status(fixture_root, url)

    print("system status contract regression passed")


if __name__ == "__main__":
    main()

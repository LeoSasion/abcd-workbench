"""Exercise both web interfaces in a disposable, seeded regression tree only."""

from pathlib import Path
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    if (os.environ.get("ABCD_ISOLATED_REGRESSION_ROOT") != str(ROOT)
            or ROOT.parent.name != "tmp" or not ROOT.name.startswith("reg-")):
        raise SystemExit("Use the isolated visual scope. Refusing to seed an ordinary workspace.")
    from regression_business_templates import run
    from workspace_database import workspace_database
    from storage_engine import WorkspaceStorageDescriptor

    db_path = ROOT / "workspaces/user-main/main/workspace.duckdb"
    if db_path.resolve() != db_path or not db_path.is_file():
        raise ValueError("Missing disposable DuckDB")
    descriptor = WorkspaceStorageDescriptor("duckdb", db_path, "user-main", "main")
    import workspace_registry as registry
    from regression_apparel_metrics import FILES, write_synthetic_workbook
    from scripts.lib.regression_fixtures import create_module_table_from_upload
    from sqlite_helpers import quote_identifier
    control = ROOT / "financial_reports.sqlite"
    sibling = registry.create_workspace(ROOT, control, "模板来源", mode="blank", user_workspace_key="user-main")
    _, other = registry.resolve_workspace_store(ROOT, control, sibling["key"], expected_user_workspace_key="user-main")
    for target in (other.descriptor, descriptor):
        with workspace_database(target, project_root=ROOT) as db:
            run(db)
            db.commit()
    with workspace_database(descriptor, project_root=ROOT) as db:
        from regression_trade_reconciliation import daily_fixture
        daily_fixture(db)
        for role, stem in FILES.items():
            path = write_synthetic_workbook(ROOT / "tmp", stem)
            receipt = create_module_table_from_upload(
                path.name, path, connection=db, user_workspace_key="user-main", workspace_key="main",
                request_key=f"visual-import-{role}",
            )
            if role == "aftersalesHeader":
                db.execute(f'UPDATE {quote_identifier(receipt["tableKey"])} SET modified=?', ["2026-06-30"])
        db.commit()
    # A separate copy prevents stale chunks in a previously deployed site.
    shutil.copytree(ROOT / "frontend/dist", ROOT / "dashboard")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    if not 10000 <= port <= 65535:
        raise ValueError("Expected an ephemeral five-digit port")
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "UI_AUDIT_URL": url}
    bundled = Path(sys.executable).parents[1] / "node/node_modules/playwright"
    if bundled.is_dir():
        env.setdefault("PLAYWRIGHT_PACKAGE", str(bundled))
    with (ROOT / "tmp/dual-server.log").open("xb") as log:
        server = subprocess.Popen(
            [sys.executable, "-u", "dashboard_server.py", "--port", str(port)],
            cwd=ROOT, stdout=log, stderr=log, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            for _ in range(120):
                if server.poll() is not None:
                    raise RuntimeError("Temporary service stopped before the test")
                try:
                    with urllib.request.urlopen(url, timeout=2) as response:
                        if response.status == 200:
                            break
                except OSError:
                    pass
                time.sleep(.2)
            else:
                raise TimeoutError("Temporary fixture not ready")
            for script, options in (
                ("regression_runtime_initial_theme", []),
                ("regression_runtime_theme_preference_roundtrip", []),
                ("visual-check-interfaces", ["--synthetic", "--seeded-check"]),
                ("accessibility-keyboard-check", []),
            ):
                subprocess.run(["node", f"scripts/{script}.mjs", *options],
                               check=True, cwd=ROOT, timeout=240, env=env)
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()

    # Use a different, empty workspace for the cross-day import and follow-up tests.
    from check_daily_workflow import main as check_daily_workflow
    check_daily_workflow()


if __name__ == "__main__":
    main()

"""Exercise installation, import and restore from scratch in a disposable ABCD root."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import runtime_dependencies
import workspace_registry as registry
from bi_cli import validate_config
from scripts.lib.regression_fixtures import create_module_table_from_upload
from settings_registry import load_settings_state
from system_status_service import build_system_status, pending_repair_count
from table_query_tools import build_table_query
from workspace_bootstrap import CONTROL_FILE, SCHEMA, USER, WORKSPACE, initialize_workspace_root
from workspace_database import workspace_database
from workspace_snapshot import create_workspace_snapshot, restore_workspace_snapshot


def run_initializer(root: Path, *args: str, stdin: str = "", expected: int = 0) -> dict:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "initialize_workspace.py"), "--root", str(root), *args],
        input=stdin, capture_output=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert result.returncode == expected, result.stderr
    if stdin.strip():
        assert stdin.strip() not in result.stdout + result.stderr
    return json.loads(result.stdout) if expected == 0 else {}


def assert_fresh_install_only(base: Path) -> None:
    root = base / "protected"
    assert run_initializer(root)["dryRun"] and not root.exists()
    run_initializer(root, "--yes", expected=2)
    run_initializer(root, "--yes", "--password-stdin", stdin="\n", expected=2)
    assert not root.exists()
    password = "synthetic-password-for-test"
    receipt = run_initializer(root, "--yes", "--password-stdin", stdin=password + "\n")
    assert receipt["passwordRequired"] and receipt["schema"] == SCHEMA
    run_initializer(root, "--yes", "--no-password", expected=2)
    assert not registry.verify_user_workspace_password(root, root / CONTROL_FILE, USER, "wrong")
    assert registry.verify_user_workspace_password(root, root / CONTROL_FILE, USER, password)
    assert password not in registry.registry_path(root).read_text(encoding="utf-8")
    broken = base / "incomplete"
    (broken / "workspaces").mkdir(parents=True)
    run_initializer(broken, "--yes", "--no-password", expected=2)
    assert not (broken / CONTROL_FILE).exists()
    failed = base / "failed"
    with patch("workspace_bootstrap._create_catalog", side_effect=RuntimeError("模拟初始化中断")):
        try:
            initialize_workspace_root(failed, password=None)
        except RuntimeError as error:
            assert "模拟初始化中断" in str(error)
        else:
            raise AssertionError("建表失败时不应发布工作区")
    assert not any(failed.iterdir())


def assert_import_and_recovery(root: Path) -> None:
    receipt = run_initializer(root, "--yes", "--no-password")
    control = root / CONTROL_FILE
    assert receipt["storageEngine"] == "duckdb" and not receipt["passwordRequired"]
    assert control.is_file() and registry.credential_database_path(root).is_file()
    assert registry.user_workspace_member_role(root, USER, "local-owner") == "owner"
    settings = load_settings_state(root, control, USER, WORKSPACE)
    for scope in ("user", "workspace"):
        assert settings["overrides"][scope]["domainEnhancementPackKey"] == "none"

    def database(key):
        _, store = registry.resolve_workspace_store(root, control, key, expected_user_workspace_key=USER)
        return workspace_database(store.descriptor, project_root=ROOT, purpose="bootstrap-test")

    with database(WORKSPACE) as db:
        errors, _ = validate_config(db)
        assert not errors, errors
        status = build_system_status(db, db.descriptor.database_path, project_root=root,
                                     user_workspace_key=USER, workspace_key=WORKSPACE)
        assert status["health"]["ok"] and status["summary"]["tables"] == 0, status["health"]
        db.commit()

    blank = registry.create_workspace(root, control, "合成订单", mode="blank", source_workspace_key=WORKSPACE,
                                      user_workspace_key=USER, request_key="bootstrap-blank")
    key = blank["key"]
    csv = root / "合成订单.csv"
    csv.write_text("订单号,金额\nA001,101.25\nA002,98.75\n", encoding="utf-8-sig")
    with database(key) as db:
        imported = create_module_table_from_upload(csv.name, csv, connection=db, user_workspace_key=USER,
                                                   workspace_key=key, request_key="bootstrap-import")
        db.commit()

    def check_orders(workspace):
        with database(workspace) as db:
            query = build_table_query(db, imported["tableKey"], {"aggregation": "sum", "measure": "金额"})
            assert query["totalRows"] == 2 and query["rows"][0][query["metricName"]] == 200, query
            errors, _ = validate_config(db)
            assert not errors, errors
            return db.descriptor.database_path

    source = check_orders(key)
    snapshot = create_workspace_snapshot(root, control, USER, key, request_key="bootstrap-snapshot")
    assert snapshot["status"] == "ready"
    restored = restore_workspace_snapshot(root, control, USER, key, snapshot["snapshotKey"], "合成订单恢复",
                                          request_key="bootstrap-restore")["workspace"]
    assert restored["userWorkspaceKey"] == USER and restored["key"] != key
    assert check_orders(restored["key"]) != source and check_orders(key) == source


def assert_scoped_repairs(root: Path) -> None:
    import dashboard_server as server
    from query_cache import BoundedTtlCache

    scope = {"user_workspace_key": USER, "workspace_key": WORKSPACE}
    assert pending_repair_count(root, **scope) == 0
    assert pending_repair_count(root / "missing", **scope) is None
    assert not (root / "missing").exists()
    for index, (owner, key) in enumerate(((USER, None), (USER, "other"), ("other", WORKSPACE), (USER, WORKSPACE))):
        intent, _ = registry._record_workspace_mutation_intent(
            root, request_key=f"repair-{index}", action="fixture", actor="owner", source="bootstrap",
            role="owner", user_workspace_key=owner, workspace_key=key, payload={"private": "synthetic-private"},
        )
        registry._mark_workspace_mutation_started(root, intent["intentKey"])
    assert pending_repair_count(root, **scope) == 1
    _, store = registry.resolve_workspace_store(root, root / CONTROL_FILE, WORKSPACE, expected_user_workspace_key=USER)
    with workspace_database(store.descriptor, project_root=ROOT, purpose="repair-count") as db:
        status = build_system_status(db, db.descriptor.database_path, project_root=root, **scope)
        assert status["summary"]["pendingRepairs"] == 1 and status["ok"] and status["health"]["ok"]
        assert "synthetic-private" not in json.dumps(status)
    class Handler:
        def send_json(self, payload):
            self.receipt = payload

    # A registry-only repair does not invalidate the business database cache.
    with patch.multiple(
        server, ROOT=root, SYSTEM_STATUS_CACHE=BoundedTtlCache(), active_db_path=lambda: store.descriptor.database_path,
        active_user_workspace_key=lambda: USER, active_workspace_key=lambda: WORKSPACE,
        active_workspace_info=lambda: {"userWorkspaceKey": USER, "key": WORKSPACE},
        open_connection=lambda: workspace_database(store.descriptor, project_root=ROOT, purpose="status-cache"),
        _file_cache_fingerprint=lambda _path: (0, 0),
        database_cache_fingerprint=lambda: ((0, 0), (0, 0)),
    ), patch.object(server, "build_system_status", return_value=status) as build:
        handler = Handler()
        server.DashboardHandler.send_system_status(handler)
        assert handler.receipt["summary"]["pendingRepairs"] == 1
        registry._finalize_workspace_mutation_intent(root, intent["intentKey"], status="success")
        server.DashboardHandler.send_system_status(handler)
        assert handler.receipt["summary"]["pendingRepairs"] == 0 and build.call_count == 1


def main() -> None:
    (ROOT / "tmp").mkdir(exist_ok=True)
    loader = runtime_dependencies.load_runtime_dependency
    with tempfile.TemporaryDirectory(prefix="bootstrap-", dir=ROOT / "tmp") as temporary:
        base = Path(temporary)
        assert_fresh_install_only(base)
        root = base / "fresh"
        # Keep the code's controlled runtime dependencies and all mutable state in the fixture.
        with (
            patch("runtime_dependencies.load_runtime_dependency", lambda name, project_root=None: loader(name, ROOT)),
            patch("bi_metadata.LLM_PROJECT_ROOT", root),
            patch("llm_config_registry.environment_api_key", return_value=("", "")),
        ):
            assert_import_and_recovery(root)
            assert_scoped_repairs(root)
    print("全新安装、密码选择、拒绝覆盖、导入求和及恢复为同级沙盒通过")


if __name__ == "__main__":
    main()

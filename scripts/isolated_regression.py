"""Build a disposable, allowlisted source tree and run the repository's regression suite."""
from __future__ import annotations

import argparse
import hashlib
import time
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEMP = ROOT / "tmp"
# Tracked source plus explicitly named additions under development. Never include
# arbitrary untracked files such as local scripts, credentials or business inputs.
ADDITIONS = {
    "scripts/fixtures/apparel_metrics.json", "docs/quality/apparel-metrics.md",
    "scripts/verify_clean_patch.ps1", "docs/archive/README.md",
    "decision_review.py", "frontend/src/DecisionBrief.tsx", "frontend/src/styles-decision.css",
    "frontend/src/styles-review-followup.css", "apparel_followup.py", "frontend/src/ReviewFollowup.tsx", "frontend/src/reviewFollowupApi.ts",
    "frontend/src/TemplateCoverage.tsx", "frontend/src/styles-template-coverage.css",
    "scripts/build_frontend.ps1", "scripts/lib/fixture_url.mjs", "scripts/regression_validation_receipts.py", "scripts/check_dual_ui.py", "analysis_efficiency.py", "scripts/regression_planning_efficiency.py",
    "frontend/src/ViewFormDialog.tsx", "frontend/src/viewReviewPresets.ts", "frontend/src/view-form.css",
    "frontend/src/fieldCheckApi.ts", "field_checks.py", "frontend/src/fieldChecks.ts", "frontend/src/SourceFieldInspector.tsx",
    "frontend/src/SourceCheckResults.tsx", "frontend/src/studio/sourcePreview.css",
    "scripts/dashboard_edit_checks.py", "view_edits.py", "frontend/src/useDashboardPageActions.ts",
    "frontend/src/ViewSearchConditions.tsx", "frontend/src/pivotViewSource.ts",
    "frontend/src/viewDrafts.ts", "frontend/src/pivotExport.ts", "frontend/src/studio/sourcePreview.ts", "frontend/src/studio/SourcePreviewExport.tsx",
    "frontend/src/RelationshipWidgetSettings.tsx", "frontend/src/styles-relationship-widget.css",
    "frontend/src/InterfaceMode.tsx", "frontend/src/studio/skin.ts", "frontend/src/studio/studio.css",
    "frontend/src/studio/workflowChecks.ts", "frontend/src/studio/workflow.css",
    "frontend/src/studio/StudioSource.tsx", "frontend/src/studio/StudioMatch.tsx", "frontend/src/studio/StudioWorkflow.tsx",
    "frontend/src/studio/PreviewComparison.tsx", "frontend/src/studio/SalesBridge.tsx",
    "scripts/regression_frontend_interfaces.mjs", "scripts/visual-check-interfaces.mjs",
    "apparel_tracking.py", "frontend/src/reviewTracking.ts", "frontend/src/ReviewTrackingPanel.tsx",
    "frontend/src/reviewShops.ts", "frontend/src/ShopReviewDialog.tsx", "frontend/src/styles-shop-review.css",
    "frontend/src/DependentViews.tsx",
    "frontend/src/AuxiliaryTablesDialog.tsx", "frontend/src/auxiliaryTableApi.ts",
    "trade_reconciliation.py", "scripts/regression_trade_reconciliation.py",
    "scripts/regression_trade_history.py",
    "trade_history.py", "trade_history_store.py", "trade_actions.py", "trade_aliases.py", "trade_evidence.py",
    "frontend/src/TradeSupport.tsx", "frontend/src/tradeSupportApi.ts", "frontend/src/styles-trade-support.css",
    "frontend/src/TradeReview.tsx", "frontend/src/tradeReviewApi.ts", "frontend/src/styles-trade-review.css",
    "business_auxiliaries.py", "grouped_import.py", "grouped_import_worker.py", "scripts/regression_grouped_import.py", "frontend/src/GroupedImportPanel.tsx",
    "frontend/src/groupedImportApi.ts", "frontend/src/styles-grouped-import.css",
    "dashboard_templates.py", "business_templates.py", "frontend/src/BusinessTemplateDialog.tsx",
    "frontend/src/businessTemplateApi.ts", "frontend/src/styles-business-template.css", "scripts/regression_business_templates.py",
    "apparel_review_plan.py", "frontend/src/apparelReview.ts", "frontend/src/DailyReview.tsx",
    "frontend/src/dashboardRollingDates.ts", "frontend/src/BusinessDashboardTemplateDialog.tsx",
    "frontend/src/useRollingFilters.ts",
    "frontend/src/businessDashboardTemplates.ts", "frontend/src/styles-business-dashboard.css",
    "apparel_metrics.py", "equivalence_templates.py", "field_equivalence.py", "field_equivalence_actions.py",
    "field_equivalence_store.py", "field_equivalence_worker.py", "relationship_effect.py", "workspace_bootstrap.py",
    "scripts/initialize_workspace.py", "scripts/isolated_regression.py", "scripts/run_isolated_regression.ps1",
    "scripts/regression_apparel_metrics.py", "scripts/regression_apparel_review_plan.py", "scripts/regression_field_equivalence.py",
    "scripts/regression_restart_dashboard_server.ps1",
    "scripts/regression_workspace_bootstrap.py", "docs/product/relationship-modeling.md", "docs/quality/data-trust.md",
    "frontend/src/ApparelReport.tsx", "frontend/src/styles-apparel.css", "frontend/src/apparelApi.ts",
    "frontend/src/apparelModel.ts", "frontend/src/apparelResults.ts",
    "frontend/src/relationshipEvidenceApi.ts",
    "frontend/src/FieldEquivalence.tsx", "frontend/src/ImportAnalysis.tsx", "frontend/src/ImportMergePreview.tsx",
    "frontend/src/ImportUpdateChoices.tsx", "frontend/src/ImportReservation.tsx", "frontend/src/RelationshipEffectButton.tsx",
    "frontend/src/RelationshipEffectDialog.tsx", "frontend/src/RelationshipRoleFields.tsx",
    "frontend/src/dashboardMetricValue.ts", "frontend/src/styles-field-equivalence.css",
    "frontend/src/styles-relationship-editor.css", "frontend/src/styles-relationship-effect.css",
}
SOURCE = re.compile(
    r"(?:[a-z_][a-z0-9_]*\.py|\.gitignore|\.gitattributes|(?:README|AGENTS|DESIGN|PRODUCT)\.md"
    r"|start_dashboard_server\.bat|requirements/runtime\.txt|web_agent/[\w/]+\.py|tests/agent_golden_cases\.json"
    r"|scripts/(?:lib/)?[\w.-]+\.(?:py|mjs|ps1)|scripts/fixtures/(?:apparel_semantic_sample|apparel_metrics)\.json"
    r"|docs/[\w./-]+\.md|\.agents/skills/(?:coding|cli|web)-agent/[\w./-]+\.(?:md|json|yaml)"
    r"|frontend/(?:src/[\w./-]+\.(?:ts|tsx|css)|index\.html|public/favicon\.svg|vite\.config\.ts|(?:package(?:-lock)?|tsconfig)\.json)"
    r"|config/(?:chart_capabilities|theme_palettes|user_preferences_defaults)\.json"
    r"|frontend/theme-template\.mjs|LICENSE|COMMERCIAL-LICENSE\.md|\.github/workflows/architecture-checks\.yml)"
)


def source_paths() -> tuple[list[str], list[str]]:
    def paths(*options):
        raw = subprocess.check_output(["git", "ls-files", *options, "-z"], cwd=ROOT)
        return {name for name in raw.decode("utf-8").split("\0") if SOURCE.fullmatch(name)}

    tracked = paths("--cached")
    pending = sorted(paths("--others", "--exclude-standard") - ADDITIONS)
    selected = []
    for relative in sorted(tracked | ADDITIONS):
        source = ROOT / relative
        if not source.exists():
            continue
        if source.resolve() != source or not source.is_file() or not SOURCE.fullmatch(relative):
            raise ValueError(f"Refusing linked or invalid source: {relative}")
        selected.append(relative)
    return selected, pending


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def source_snapshot(destination: Path | None = None) -> dict:
    paths, pending = source_paths()
    if pending:
        raise ValueError("Review new sources before isolation (ADDITIONS): " + ", ".join(pending))
    files = {}
    for relative in paths:
        path = ROOT / relative
        if destination:
            copy = destination / relative
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
            path = copy
        files[relative] = file_hash(path)
    runtime = {"python": sys.version, "node": subprocess.check_output(["node", "--version"], text=True).strip(),
               "platform": sys.platform}
    return {"digest": digest([files, runtime]), "runtime": runtime, "files": files}


def copy_sources(root: Path) -> list[str]:
    return list(source_snapshot(root)["files"])


def bundle_digest(root: Path) -> str:
    folder = root / "frontend/dist"
    files = {}
    if not (folder / "index.html").is_file():
        raise ValueError("Missing build")
    for f in sorted(folder.rglob("*")):
        if f.resolve() != f:
            raise ValueError("Linked build output")
        if f.is_file():
            files[f.relative_to(folder).as_posix()] = file_hash(f)
    return digest(files)


def completion_line(receipt: dict) -> bytes:
    fields = ("schema", "scope", "status", "snapshot", "bundle", "dualUi")
    return ("\nABCD_CHECKS_PASSED " + digest({k: receipt.get(k) for k in fields}) + "\n").encode("ascii")


def verify_receipt(name: str, *, check_build: bool = False, require_ui: bool = False) -> None:
    if not re.fullmatch(r"reg-[a-z0-9_-]+\.receipt\.json", name):
        raise ValueError("Use a regression receipt name under tmp")
    path = TEMP / name
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing or linked receipt")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if receipt.get("schema") != 2 or receipt.get("scope") != "full" or receipt.get("status") != "passed":
        raise ValueError("Only a successful full run is reusable")
    log = TEMP / (name.removesuffix(".receipt.json") + ".log")
    if log.resolve() != log or not log.is_file() or receipt.get("logSha256") != file_hash(log):
        raise ValueError("Missing or changed regression log")
    # This is a consistency check for local evidence, never a grant to publish.
    marker = completion_line(receipt)
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - len(marker)))
        if stream.read() != marker:
            raise ValueError("Receipt does not match the completed run")
    current = source_snapshot()
    if receipt.get("snapshot") != current:
        old = receipt.get("snapshot", {}).get("files", {})
        new = current["files"]
        changed = sorted(f for f in old.keys() | new.keys() if old.get(f) != new.get(f))
        raise ValueError("Stale regression receipt: " + (", ".join(changed[:12]) or "runtime changed"))
    if (require_ui or check_build) and receipt.get("dualUi") is not True:
        raise ValueError("Publication requires both interfaces to pass on this build")
    if check_build and receipt.get("bundle") != bundle_digest(ROOT):
        raise ValueError("The current build differs from the tested bundle")
    print(f"Verified source {current['digest']} " + ("and production build" if check_build else ""))


def copy_dependencies(root: Path) -> None:
    def ignore(folder, names):
        excluded = set()
        for name in names:
            if name in {"__pycache__", "node_modules", ".cache", ".git", ".npmrc"} or name.startswith(".env"):
                excluded.add(name)
            elif name.endswith((".pyc", ".tsbuildinfo", ".sqlite", ".duckdb", ".pem", ".key")):
                excluded.add(name)
            elif (Path(folder) / name).is_symlink() or (Path(folder) / name).is_junction():
                raise ValueError(f"Linked dependency in {folder}")
        return excluded

    def copy(relative: Path):
        source = ROOT / relative
        if source.resolve() != source or not source.is_relative_to(ROOT):
            raise ValueError(f"Invalid dependency path: {relative}")
        if source.is_dir():
            shutil.copytree(source, root / relative, ignore=ignore)
        elif source.is_file():
            (root / relative).parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, root / relative)

    for item in (ROOT / ".vendor/python").iterdir():
        if re.fullmatch(r"(?:_duckdb(?:-stubs|[.\w-]+\.pyd)|adbc_driver_duckdb|(?:duckdb|fastexcel|pyarrow)(?:-[\d.]+\.dist-info|\.libs)?)", item.name):
            copy(item.relative_to(ROOT))
    packages = json.loads((root / "frontend/package-lock.json").read_text(encoding="utf-8"))["packages"]
    for name in packages:
        if name.startswith("node_modules/"):
            if ".." in Path(name).parts or "\\" in name:
                raise ValueError("Invalid dependency in lockfile")
            relative = Path("frontend") / name
            copy(relative)
            manifest = root / relative / "package.json"
            if (root / relative).is_dir() and (
                not manifest.is_file()
                or json.loads(manifest.read_text(encoding="utf-8")).get("version") != packages[name]["version"]
            ):
                raise ValueError(f"Installed {name} differs from the lockfile. Run npm ci --prefix frontend.")
    for name in ("tsc.cmd", "vite.cmd"):
        copy(Path("frontend/node_modules/.bin") / name)


def isolated_environment(root: Path) -> dict[str, str]:
    temp = root / "tmp"
    temp.mkdir(exist_ok=True)
    # Child CLI processes can probe the fixed port. Allow the suite's ephemeral
    # local HTTP fixtures and reject live-service and remote connections.
    (temp / "sitecustomize.py").write_text(
        """import sys
def local_fixtures(event, args):
    if event == "socket.connect" and isinstance(args[1], tuple):
        host, port = args[1][:2]
        if host not in ("127.0.0.1", "::1", "localhost") or port == 8765:
            raise ConnectionRefusedError("Isolated test network boundary")
sys.addaudithook(local_fixtures)
""", encoding="utf-8")
    # Let each PowerShell find its own modules. A PS7 search path can hide Get-FileHash in 5.1.
    keys = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "WINDIR", "OS", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE", "USERPROFILE", "USERNAME", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA",
            "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "HOMEDRIVE", "HOMEPATH"}
    env = {key: value for key, value in os.environ.items() if key.upper() in keys}
    env.update(
        TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), PYTHONPATH=str(temp), PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
        PYTHONNOUSERSITE="1", PYTHON=sys.executable, ABCD_PYTHON=sys.executable, BI_PYTHON=sys.executable,
        ABCD_ISOLATED_REGRESSION_ROOT=str(root), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CEILING_DIRECTORIES=str(root.parent), NPM_CONFIG_OFFLINE="true", NPM_CONFIG_CACHE=str(temp / "npm"),
        NPM_CONFIG_USERCONFIG=str(temp / ".npmrc"), NPM_CONFIG_UPDATE_NOTIFIER="false", NO_PROXY="*",
    )
    for key in ("PLAYWRIGHT_PACKAGE", "UI_AUDIT_BROWSER"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--scope", choices=("readonly", "code", "frontend", "visual", "full"), default="full")
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--dual-ui", action="store_true")
    parser.add_argument("--single-core-ui", action="store_true", help="Windows libuv workaround for the disposable browser stage only")
    parser.add_argument("--verify-receipt", metavar="NAME")
    parser.add_argument("--check-build", action="store_true")
    parser.add_argument("--require-ui", action="store_true")
    args = parser.parse_args()
    if TEMP.resolve() != TEMP:
        raise ValueError("Temporary directory must be inside this checkout")
    if args.inventory:
        paths, pending = source_paths()
        print(json.dumps({"sources": len(paths), "unreviewed": pending,
                          "snapshot": None if pending else source_snapshot()["digest"]}, ensure_ascii=False))
        return
    if args.verify_receipt:
        verify_receipt(args.verify_receipt, check_build=args.check_build, require_ui=args.require_ui)
        return
    if args.check_build or args.require_ui:
        parser.error("--check-build/--require-ui requires --verify-receipt")
    TEMP.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="reg-", dir=TEMP))
    log = root.with_suffix(".log")
    print(f"Regression root: {root}\nRegression log: {log}", flush=True)
    scope = "prepare" if args.prepare_only else args.scope
    started = time.monotonic()
    receipt = {"schema": 2, "scope": scope, "status": "failed"}
    try:
        env = isolated_environment(root)
        snapshot = source_snapshot(root)
        receipt["snapshot"] = snapshot
        manifest = list(snapshot["files"])
        copy_dependencies(root)
        # The test index never changes the developer's index.
        subprocess.run(["git", "init", "--quiet", "--template="], cwd=root, env=env, check=True)
        subprocess.run(["git", "update-index", "--add", "--info-only", "-z", "--stdin"], cwd=root,
                       env=env, check=True, input=("\0".join(manifest) + "\0").encode("utf-8"))
        py = sys.executable
        commands = [[py, "scripts/initialize_workspace.py", "--root", str(root), "--yes", "--no-password"]]
        if scope == "full":
            commands.append(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                             "scripts/run_regression_checks.ps1", "-Python", py])
        elif scope != "prepare":
            if scope == "readonly":
                commands.append([py, "bi_cli.py", "--json", "status"])
            if scope in ("code", "frontend", "visual"):
                commands.append([py, "-m", "py_compile", *(p for p in manifest if p.endswith(".py"))])
            commands.append([py, "bi_cli.py", "--json", "validate-config"])
            if scope in ("frontend", "visual"):
                commands += [
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "scripts/build_frontend.ps1"],
                    *[["node", f"scripts/regression_frontend_{test}.mjs"]
                      for test in ("source_budget", "interfaces", "bundle_budget")],
                ]
        if scope == "visual" or (scope == "full" and args.dual_ui):
            if args.single_core_ui and os.name == "nt":
                # Pin the short-lived UI stage only. Never retry a partially written fixture.
                commands.append(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                 "$ErrorActionPreference='Stop'; $p=[Diagnostics.Process]::GetCurrentProcess(); "
                                 "$mask=$p.ProcessorAffinity.ToInt64(); $p.ProcessorAffinity=[IntPtr]($mask -band (-$mask)); "
                                 "& $env:ABCD_PYTHON scripts/check_dual_ui.py; exit $LASTEXITCODE"])
            else:
                commands.append([py, "scripts/check_dual_ui.py"])
        with log.open("xb") as stream:
            for command in commands:
                result = subprocess.run(command, cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT)
                if result.returncode:
                    print(log.read_bytes()[-3000:].decode("utf-8", errors="replace"))
                    raise SystemExit(result.returncode)
        receipt["dualUi"] = scope == "visual" or (scope == "full" and args.dual_ui)
        if scope in ("full", "frontend", "visual"):
            receipt["bundle"] = bundle_digest(root)
        if source_snapshot() != snapshot:
            receipt["status"] = "stale"
            raise ValueError("Source changed during validation. The snapshot cannot be reused.")
        if args.prepare_only:
            receipt["status"] = "prepared"
        else:
            with log.open("ab") as stream:
                stream.write(completion_line(dict(receipt, status="passed")))
            receipt["logSha256"] = file_hash(log)
            receipt["status"] = "passed"
        print("Prepared isolated workspace." if args.prepare_only else "Isolated regression checks passed.")
    finally:
        receipt["seconds"] = round(time.monotonic() - started, 2)
        receipt_path = root.with_suffix(".receipt.json")
        with receipt_path.open("x", encoding="utf-8") as out:
            json.dump(receipt, out, ensure_ascii=False, sort_keys=True)
        print(f"Receipt: {receipt_path.name}, {receipt['status']}, {receipt['seconds']}s", flush=True)
        if not (args.prepare_only or args.keep):
            if root.resolve() != root or root.parent != TEMP or not root.name.startswith("reg-"):
                raise RuntimeError("Refusing cleanup outside the assigned regression directory")
            shutil.rmtree(root)


if __name__ == "__main__":
    main()

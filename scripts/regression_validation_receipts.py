"""Exercise the reuse boundary using only synthetic local evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import os
import shutil
import subprocess
import sys

import isolated_regression as checks


def check_build_retry(root: Path):
    if os.name != "nt":
        return
    scripts = root / "scripts"
    scripts.mkdir()
    wrapper = Path(shutil.copy(checks.ROOT / "scripts/build_frontend.ps1", scripts))
    with patch.dict(os.environ, {"PSModulePath": str(root / "other-shell")}):
        env = checks.isolated_environment(root)
    assert not any(k.upper() == "PSMODULEPATH" for k in env)
    native = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                             "(Get-FileHash -LiteralPath scripts/build_frontend.ps1 -ErrorAction Stop).Hash"],
                            cwd=root, env=env, capture_output=True, check=True, timeout=30)
    assert native.stdout.decode("ascii").strip().lower() == checks.file_hash(wrapper)
    env["PATH"] = str(root) + os.pathsep + os.environ["PATH"]
    for case, should_pass, steps in (("ok", True, 1), ("compile", False, 1),
                                     ("clock", True, 2), ("repeated", False, 2)):
        marker = root / f"{case}.txt"
        fake = ['@echo off', 'if not "%*"=="--prefix frontend run build" exit /b 15']
        if case == "clock":
            fake.append(f'if exist {marker.name} (echo ok >>{marker.name} & exit /b 0)')
        fake.append(f'echo once >>{marker.name}')
        if case in ("clock", "repeated"):
            fake.append(r'echo Assertion failed: new_time ^>= loop-^>time, file src\win\core.c, line 327 1>&2')
        fake.append("exit /b 0" if case == "ok" else "exit /b 6")
        (root / "npm.cmd").write_text("\n".join(fake) + "\n", encoding="ascii")
        proc = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(wrapper)],
                              cwd=root, env=env, capture_output=True, timeout=45)
        assert (proc.returncode == 0) == should_pass, (case, proc.stderr)
        assert len(marker.read_text().splitlines()) == steps, case


def check_quality_arguments(root: Path):
    """Capture the native argv in a disposable project. Block publish before any build."""
    if os.name != "nt":
        return
    folder = root / "quality-wrapper"
    scripts = folder / "scripts"
    scripts.mkdir(parents=True)
    wrapper = shutil.copy(checks.ROOT / "scripts/run_quality_checks.ps1", scripts)
    (scripts / "lib").mkdir()
    for helper in ("initialize_check_runtime.ps1", "resolve_check_python.ps1"):
        shutil.copy(checks.ROOT / "scripts/lib" / helper, scripts / "lib")
    env = checks.isolated_environment(folder)
    probe = folder / "args.json"
    (scripts / "isolated_regression.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "Path('args.json').write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
        "sys.exit(17 if Path('block').exists() else 0)\n", encoding="utf-8")
    receipt = "reg-demo.receipt.json"
    for shell in ("powershell.exe", "pwsh.exe"):
        if not shutil.which(shell):
            continue
        for flags, require_ui in (((), True), (("-SkipVisual",), False), (("-Publish", "-SkipVisual"), True)):
            blocked = "-Publish" in flags
            if blocked:
                (folder / "block").touch()
            proc = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", wrapper,
                                   "-Python", sys.executable, "-Receipt", receipt, *flags],
                                  cwd=folder, env=env, capture_output=True, timeout=45)
            expected = ["--verify-receipt", receipt] + (["--require-ui"] if require_ui else [])
            assert json.loads(probe.read_bytes()) == expected, (shell, flags, probe.read_bytes())
            assert (proc.returncode != 0) == blocked, (shell, flags, proc.stderr)
            assert (b"[quality 2/9]" in proc.stdout) != blocked
            probe.unlink()
            if blocked:
                (folder / "block").unlink()


def check_patch_dependencies(root: Path):
    """Run only the dependency step, without registering a Git worktree."""
    if os.name != "nt":
        return
    source = root / "patch"
    destination = source / "tmp/clean-patch/verify-test"
    (destination / "frontend").mkdir(parents=True)
    (source / "scripts").mkdir()
    shutil.copy(checks.ROOT / "scripts/isolated_regression.py", source / "scripts")
    (destination / "frontend/package-lock.json").write_text(
        '{"packages":{"node_modules/typescript":{"version":"1.0.0"}}}', encoding="utf-8")
    files = [".vendor/python/duckdb/__init__.py", "frontend/node_modules/typescript/lib/typescript.js"]
    for relative in files:
        (source / relative).parent.mkdir(parents=True)
        (source / relative).write_text("synthetic", encoding="ascii")
    manifest = source / "frontend/node_modules/typescript/package.json"
    manifest.write_text('{"version":"1.0.0"}', encoding="utf-8")
    wrapper = (checks.ROOT / "scripts/verify_clean_patch.ps1").read_text(encoding="utf-8")
    assert "Add-RuntimeFixtures" not in wrapper and "release_check.ps1" not in wrapper
    setup = ""
    for name in ("Invoke-External", "Add-VerificationDependencies"):
        start = wrapper.index(f"function {name} ")
        setup += wrapper[start:wrapper.index("\n}", start) + 2] + "\n"
    smoke = source / "probe.ps1"
    smoke.write_text("param($Python, $root, $target)\n$ErrorActionPreference='Stop'\n" + setup
                     + "Add-VerificationDependencies $target\n", encoding="utf-8")
    subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", smoke,
                    sys.executable, source, destination], check=True, timeout=30)
    for relative in files:
        assert (destination / relative).read_text(encoding="ascii") == "synthetic"
        assert (destination / relative).resolve() == destination / relative
    mismatch = source / "tmp/locked"
    (mismatch / "frontend").mkdir(parents=True)
    shutil.copy(destination / "frontend/package-lock.json", mismatch / "frontend")
    manifest.write_text('{"version":"2.0.0"}', encoding="utf-8")
    with patch.object(checks, "ROOT", source):
        try:
            checks.copy_dependencies(mismatch)
        except ValueError as error:
            assert "differs from the lockfile" in str(error)
        else:
            raise AssertionError("A stale installed dependency was accepted")


def exercise(root: Path):
    check_patch_dependencies(root)
    check_build_retry(root)
    check_quality_arguments(root)
    snapshot = {"files": {"example.py": "sample"}, "digest": "demo"}
    folder = root / "frontend" / "dist"
    folder.mkdir(parents=True)
    (folder / "index.html").write_text("A", encoding="utf-8")
    log = root / "reg-fixture.log"
    receipt = root / "reg-fixture.receipt.json"
    data = {"schema": 2, "scope": "full", "status": "passed", "dualUi": True,
            "snapshot": snapshot, "bundle": checks.bundle_digest(root)}

    def setup(**fields):
        entry = {**data, **fields}
        log.write_bytes(b"case passed" + checks.completion_line(entry))
        entry["logSha256"] = checks.file_hash(log)
        receipt.write_text(json.dumps(entry), encoding="utf-8")

    def reject(name=receipt.name, **options):
        try:
            checks.verify_receipt(name, **options)
        except ValueError:
            return
        raise AssertionError("Unverified receipt accepted")

    with (patch.object(checks, "ROOT", root), patch.object(checks, "TEMP", root),
          patch.object(checks, "source_snapshot", return_value=snapshot)):
        reject()
        reject("../reg-fixture.receipt.json")
        for change in (dict(schema=1), dict(status="failed"), dict(status="stale"),
                       dict(scope="visual"), dict(snapshot={"files": {}})):
            setup(**change)
            reject()
        setup(dualUi=False)
        checks.verify_receipt(receipt.name)
        reject(require_ui=True)
        reject(check_build=True)
        modified = {**json.loads(receipt.read_text()), "dualUi": True}
        receipt.write_text(json.dumps(modified), encoding="utf-8")
        reject(require_ui=True)
        setup()
        checks.verify_receipt(receipt.name, check_build=True)
        log.write_bytes(b"truncated")
        reject()
        setup()
        (folder / "index.html").write_text("B", encoding="utf-8")
        reject(check_build=True)


if __name__ == "__main__":
    path = checks.ROOT / "tmp"
    path.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=path, prefix="receipt-test-") as temp:
        exercise(Path(temp))
    print("Regression evidence checks passed")

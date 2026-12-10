param(
    [string]$OutputRoot = "backups",
    [string]$Name = "",
    [string]$Python = $env:BI_PYTHON,
    [switch]$IncludeDataFolders,
    [switch]$IncludeExports,
    [switch]$IncludeReports,
    [switch]$SkipZip,
    [switch]$KeepStaging,
    [int]$ServicePort = 8765
)

$ErrorActionPreference = "Stop"
$runtimeSetup = Join-Path $PSScriptRoot "lib\initialize_check_runtime.ps1"
if ($PSVersionTable.PSVersion.Major -lt 6) {
    $runtimeSetup = [System.Management.Automation.WildcardPattern]::Escape($runtimeSetup)
}
. $runtimeSetup
$projectRoot = $root.Path
$backupStartedAt = [DateTimeOffset]::UtcNow

$Python = & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "lib\resolve_check_python.ps1")) -Python $Python

function ConvertTo-SafeFileName {
    param([string]$Value)

    $safe = $Value.Trim()
    foreach ($char in [System.IO.Path]::GetInvalidFileNameChars()) {
        $safe = $safe.Replace([string]$char, "-")
    }
    $safe = $safe -replace "\s+", "-"
    $safe = $safe -replace "-{2,}", "-"
    return $safe.Trim("-")
}

function Test-IsPathInside {
    param(
        [string]$ChildPath,
        [string]$ParentPath
    )

    $child = [System.IO.Path]::GetFullPath($ChildPath).TrimEnd('\')
    $parent = [System.IO.Path]::GetFullPath($ParentPath).TrimEnd('\')
    return $child.StartsWith($parent + "\", [System.StringComparison]::OrdinalIgnoreCase)
}

. (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "lib\port_listeners.ps1"))

$listenerPids = @(Get-PortListenerPids -ListenPort $ServicePort)
if ($listenerPids.Count -gt 0) {
    throw "整套工作区备份要求先停止本仓库 $ServicePort 服务；当前监听 PID: $($listenerPids -join ', ')"
}

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backupName = if ($Name) { ConvertTo-SafeFileName $Name } else { "ABCD-local-backup-$timestamp" }
if (-not $backupName -or $backupName -in @(".", "..")) {
    throw "Backup name cannot be empty."
}

$backupRootPath = if ([System.IO.Path]::IsPathRooted($OutputRoot)) {
    [System.IO.Path]::GetFullPath($OutputRoot)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $projectRoot $OutputRoot))
}
$stagingDir = [System.IO.Path]::GetFullPath((Join-Path $backupRootPath $backupName))
if (-not (Test-IsPathInside -ChildPath $stagingDir -ParentPath $backupRootPath)) {
    throw "Backup staging directory must stay inside the selected output root: $stagingDir"
}
$selectedSourceRoots = @((Join-Path $projectRoot "workspaces"))
if ($IncludeDataFolders) {
    $selectedSourceRoots += @(
        Get-ChildItem -LiteralPath $projectRoot -Directory |
            Where-Object { $_.Name.StartsWith("源数据-") -or $_.Name -eq "真实数据" } |
            ForEach-Object { $_.FullName }
    )
}
if ($IncludeExports -and (Test-Path -LiteralPath (Join-Path $projectRoot "exports") -PathType Container)) {
    $selectedSourceRoots += (Join-Path $projectRoot "exports")
}
if ($IncludeReports -and (Test-Path -LiteralPath (Join-Path $projectRoot "reports") -PathType Container)) {
    $selectedSourceRoots += (Join-Path $projectRoot "reports")
}
foreach ($sourceRoot in $selectedSourceRoots) {
    $sourceRootPath = [System.IO.Path]::GetFullPath($sourceRoot)
    $samePath = $stagingDir.TrimEnd('\').Equals($sourceRootPath.TrimEnd('\'), [System.StringComparison]::OrdinalIgnoreCase)
    if (
        $samePath -or
        (Test-IsPathInside -ChildPath $stagingDir -ParentPath $sourceRootPath) -or
        (Test-IsPathInside -ChildPath $sourceRootPath -ParentPath $stagingDir)
    ) {
        throw "Backup staging must not overlap a selected source directory: $stagingDir <-> $sourceRootPath"
    }
}

New-Item -ItemType Directory -Force -Path $backupRootPath | Out-Null
if (Test-Path -LiteralPath $stagingDir) {
    throw "Backup staging directory already exists: $stagingDir"
}
New-Item -ItemType Directory -Force -Path $stagingDir | Out-Null

$restoreReadme = @"
# ABCD full workspace backup

Created at: $((Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz"))

This package is local-only. It contains control-plane state, workspace credentials/password hashes, business DuckDB files, recovery snapshots, and migration anchors. Keep it private and never commit it to Git.

## Contents

- `financial_reports.sqlite`: retained root control/legacy state; it is not a normal business runtime database.
- `workspaces/registry.json`: the dual-scope workspace registry.
- `workspaces/workspace_registry.sqlite`: members, authentication, settings, and lifecycle state.
- `workspaces/**`: registered DuckDB workspaces plus recovery snapshots, migration anchors, and internal connector files.
- `backup_manifest.json`: workspace inventory and SHA-256 for every packaged file.

Optional source/export/report folders are included only when the backup command used explicit include switches. External directories configured through `BI_CONNECTOR_ALLOWED_DIRS` remain separate and must be backed up independently.

## Restore

1. Stop the ABCD 8765 service.
2. Extract this package into a temporary directory and run `scripts/verify_local_backup.ps1 -BackupZip <package>` from a matching code checkout.
3. Make a separate recovery copy of the current `financial_reports.sqlite` and `workspaces/` directory.
4. Restore this package's `financial_reports.sqlite` and `workspaces/` directory together; never mix a registry from one package with databases from another.
5. Run `python bi_cli.py --json validate-config`, restart the service, then validate every registered workspace.

Historical SQLite files inside snapshots or migration anchors are offline recovery inputs only. They must never be registered as an active business workspace.
"@
$restoreReadmePath = Join-Path $stagingDir "README_RESTORE.md"
$restoreReadme | Out-File -LiteralPath $restoreReadmePath -Encoding utf8

$bundleScript = @'
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from storage_engine import DuckDBSnapshotAdapter
from workspace_registry import user_workspace_operation_lifecycle, workspace_registry_lifecycle

project = Path(sys.argv[1]).resolve()
staging = Path(sys.argv[2]).resolve()
include_data = sys.argv[3] == "1"
include_exports = sys.argv[4] == "1"
include_reports = sys.argv[5] == "1"
workspace_root = project / "workspaces"
registry_source = workspace_root / "registry.json"
credential_source = workspace_root / "workspace_registry.sqlite"
root_database_source = project / "financial_reports.sqlite"


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_link_like(path):
    target = Path(path)
    if target.is_symlink():
        return True
    try:
        attributes = getattr(os.lstat(target), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def require_inside(path, boundary, label):
    target = Path(path).resolve()
    root = Path(boundary).resolve()
    if target == root or root not in target.parents:
        raise RuntimeError(f"{label} path escapes its boundary: {target}")
    current = Path(path)
    while True:
        if current.exists() and is_link_like(current):
            raise RuntimeError(f"{label} path contains a link or junction: {current}")
        if current.resolve() == root:
            break
        current = current.parent
    return target


def copy_sqlite(source, target):
    source_path = Path(source).resolve()
    target_path = Path(target).resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.unlink(missing_ok=True)
    source_uri = source_path.as_uri() + "?mode=ro"
    with sqlite3.connect(source_uri, uri=True) as source_connection:
        with sqlite3.connect(target_path) as target_connection:
            source_connection.backup(target_connection)
            result = target_connection.execute("PRAGMA quick_check").fetchone()
            if not result or str(result[0]).lower() != "ok":
                raise RuntimeError(f"SQLite backup quick_check failed: {source_path}")


def copy_tree(source_root, destination_root, skip_files=None, skip_directories=None):
    source_root = Path(source_root).resolve()
    destination_root = Path(destination_root).resolve()
    skip = {Path(item).resolve() for item in (skip_files or ())}
    skip_dirs = {Path(item).resolve() for item in (skip_directories or ())}
    if not source_root.is_dir() or is_link_like(source_root):
        raise RuntimeError(f"Backup source directory is missing or unsafe: {source_root}")
    for current_root, directories, filenames in os.walk(source_root, topdown=True, followlinks=False):
        current = Path(current_root)
        safe_directories = []
        for name in directories:
            candidate = current / name
            if is_link_like(candidate):
                raise RuntimeError(f"Backup source contains a link or junction: {candidate}")
            if candidate.resolve() in skip_dirs:
                continue
            safe_directories.append(name)
        directories[:] = safe_directories
        for filename in filenames:
            source = current / filename
            if is_link_like(source):
                raise RuntimeError(f"Backup source contains a linked file: {source}")
            if source.resolve() in skip:
                continue
            relative = source.relative_to(source_root)
            target = destination_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


for required in (registry_source, credential_source, root_database_source):
    if not required.is_file() or is_link_like(required):
        raise RuntimeError(f"Required backup input is missing or unsafe: {required}")

protected_sources = [workspace_root]
if include_data:
    protected_sources.extend(
        source
        for source in project.iterdir()
        if source.is_dir() and (source.name.startswith("源数据-") or source.name == "真实数据")
    )
if include_exports and (project / "exports").is_dir():
    protected_sources.append(project / "exports")
if include_reports and (project / "reports").is_dir():
    protected_sources.append(project / "reports")
for protected_source in protected_sources:
    source_root = protected_source.resolve()
    if staging == source_root or source_root in staging.parents or staging in source_root.parents:
        raise RuntimeError(
            f"Backup staging overlaps a selected source directory: {staging} <-> {source_root}"
        )

registry_bytes = registry_source.read_bytes()
registry = json.loads(registry_bytes.decode("utf-8"))
if (
    not isinstance(registry, dict)
    or not isinstance(registry.get("userWorkspaces"), list)
    or not isinstance(registry.get("workspaces"), list)
):
    raise RuntimeError("Workspace registry is invalid")

user_keys = set()
for item in registry["userWorkspaces"]:
    if not isinstance(item, dict):
        raise RuntimeError("Workspace registry contains a non-object user workspace entry")
    user_key = str(item.get("key") or "").strip()
    if not user_key or user_key in user_keys:
        raise RuntimeError(f"Workspace registry contains an invalid or duplicate user workspace key: {user_key}")
    user_keys.add(user_key)

registered = []
registered_sources = set()
registered_scopes = set()
workspace_keys_by_user = {user_key: [] for user_key in user_keys}
for item in registry["workspaces"]:
    if not isinstance(item, dict):
        raise RuntimeError("Workspace registry contains a non-object entry")
    user_key = str(item.get("userWorkspaceKey") or "").strip()
    workspace_key = str(item.get("key") or "").strip()
    if user_key not in user_keys:
        raise RuntimeError(f"Workspace {user_key}/{workspace_key} references an unknown user workspace")
    scope = (user_key, workspace_key)
    if not workspace_key or scope in registered_scopes:
        raise RuntimeError(f"Workspace registry contains an invalid or duplicate scope: {user_key}/{workspace_key}")
    registered_scopes.add(scope)
    workspace_keys_by_user[user_key].append(workspace_key)
    status = str(item.get("status") or "active").strip().lower()
    engine = str(item.get("storageEngine") or "").strip().lower()
    raw_path = Path(str(item.get("databasePath") or ""))
    if raw_path.is_absolute():
        raise RuntimeError(
            f"Registered workspace {user_key}/{workspace_key} must use a project-relative database path"
        )
    source = (project / raw_path).resolve()
    require_inside(source, workspace_root, "Registered workspace database")
    if status == "active" and engine != "duckdb":
        raise RuntimeError(
            f"Active workspace {user_key}/{workspace_key} is not DuckDB: {engine or 'missing'}"
        )
    if engine != "duckdb":
        raise RuntimeError(
            f"Registered workspace {user_key}/{workspace_key} is not DuckDB: {engine or 'missing'}"
        )
    if source.suffix.lower() != ".duckdb" or not source.is_file():
        raise RuntimeError(f"Registered DuckDB is missing or has the wrong suffix: {source}")
    if source in registered_sources:
        raise RuntimeError(f"Multiple workspaces reference the same database: {source}")
    registered_sources.add(source)
    registered.append((item, source))

skip_files = set(registered_sources)
skip_files.update({
    credential_source.resolve(),
    registry_source.resolve(),
    (workspace_root / ".registry.lock").resolve(),
})
for source in list(skip_files):
    skip_files.add(Path(str(source) + "-wal"))
    skip_files.add(Path(str(source) + "-shm"))
    skip_files.add(Path(str(source) + ".wal"))

adapter = DuckDBSnapshotAdapter(project_root=project)
with ExitStack() as lifecycle_stack:
    for user_key in sorted(user_keys):
        lifecycle_stack.enter_context(
            user_workspace_operation_lifecycle(
                project,
                root_database_source,
                user_key,
                workspace_keys=tuple(sorted(workspace_keys_by_user[user_key])),
            )
        )
    lifecycle_stack.enter_context(workspace_registry_lifecycle(project))
    if registry_source.read_bytes() != registry_bytes:
        raise RuntimeError("Workspace registry changed while the backup lifecycle locks were being acquired")

    copy_tree(
        workspace_root,
        staging / "workspaces",
        skip_files=skip_files,
        skip_directories={
            workspace_root / ".operation-locks",
            workspace_root / ".snapshot-locks",
        },
    )
    shutil.copy2(registry_source, staging / "workspaces" / "registry.json")
    copy_sqlite(credential_source, staging / "workspaces" / "workspace_registry.sqlite")
    copy_sqlite(root_database_source, staging / "financial_reports.sqlite")

    for item, source in registered:
        raw_path = Path(str(item["databasePath"]))
        relative = raw_path if not raw_path.is_absolute() else source.relative_to(project)
        target = (staging / relative).resolve()
        require_inside(target, staging / "workspaces", "Packaged workspace database")
        adapter.create_consistent_copy(source, target)

if include_data:
    for source in sorted(project.iterdir(), key=lambda value: value.name.lower()):
        if source.is_dir() and (source.name.startswith("源数据-") or source.name == "真实数据"):
            copy_tree(source, staging / source.name)
if include_exports and (project / "exports").is_dir():
    copy_tree(project / "exports", staging / "exports")
if include_reports and (project / "reports").is_dir():
    copy_tree(project / "reports", staging / "reports")

packaged_registry = json.loads((staging / "workspaces" / "registry.json").read_text(encoding="utf-8"))
workspace_inventory = []
for item in packaged_registry["workspaces"]:
    raw_path = Path(str(item.get("databasePath") or ""))
    if raw_path.is_absolute():
        raise RuntimeError("Packaged workspace registry contains an absolute database path")
    database = (staging / raw_path).resolve()
    require_inside(database, staging / "workspaces", "Manifest workspace database")
    info = adapter.validate_database(database)
    workspace_inventory.append({
        "userWorkspaceKey": str(item.get("userWorkspaceKey") or ""),
        "workspaceKey": str(item.get("key") or ""),
        "status": str(item.get("status") or "active"),
        "storageEngine": "duckdb",
        "databasePath": raw_path.as_posix(),
        "sizeBytes": int(info["sizeBytes"]),
        "sha256": str(info["sha256"]),
        "tableCount": int(info["tableCount"]),
    })

manifest_path = staging / "backup_manifest.json"
files = []
for path in sorted(staging.rglob("*"), key=lambda value: value.as_posix().lower()):
    if not path.is_file() or path == manifest_path:
        continue
    relative = path.relative_to(staging).as_posix()
    files.append({
        "path": relative,
        "sizeBytes": path.stat().st_size,
        "sha256": sha256_file(path),
    })

manifest = {
    "schema": "abcd-full-workspace-backup/v1",
    "project": "ABCD",
    "createdAt": datetime.now(timezone.utc).isoformat(),
    "gitBranch": sys.argv[6],
    "gitCommit": sys.argv[7],
    "registrySchemaVersion": packaged_registry.get("schemaVersion"),
    "defaultUserWorkspaceKey": packaged_registry.get("defaultUserWorkspaceKey"),
    "workspaceCount": len(workspace_inventory),
    "activeWorkspaceCount": sum(1 for item in workspace_inventory if item["status"] == "active"),
    "registeredWorkspaces": workspace_inventory,
    "includes": {
        "rootControlDatabase": True,
        "workspaceRegistry": True,
        "workspaceCredentialDatabase": True,
        "workspaceDirectory": True,
        "recoverySnapshotsAndMigrationAnchors": True,
        "dataFolders": include_data,
        "exports": include_exports,
        "reports": include_reports,
    },
    "warning": (
        "This package contains business data, credentials/password hashes, recovery snapshots, "
        "and migration anchors. Keep it private and do not commit it to Git."
    ),
    "files": files,
}
manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({
    "ok": True,
    "manifestPath": str(manifest_path),
    "workspaceCount": manifest["workspaceCount"],
    "activeWorkspaceCount": manifest["activeWorkspaceCount"],
    "fileCount": len(files),
}, ensure_ascii=False))
'@

$gitBranch = ""
$gitCommit = ""
try {
    $gitBranch = (git branch --show-current 2>$null).Trim()
    $gitCommit = (git rev-parse HEAD 2>$null).Trim()
} catch {
    $gitBranch = ""
    $gitCommit = ""
}

$pythonBootstrap = "import base64,sys;exec(base64.b64decode(sys.argv.pop(1)))"
$encodedBundleScript = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($bundleScript))
$bundleOutput = & $Python -c $pythonBootstrap $encodedBundleScript `
    ([string]$projectRoot) `
    $stagingDir `
    $(if ($IncludeDataFolders) { "1" } else { "0" }) `
    $(if ($IncludeExports) { "1" } else { "0" }) `
    $(if ($IncludeReports) { "1" } else { "0" }) `
    $gitBranch `
    $gitCommit
if ($LASTEXITCODE -ne 0) {
    throw "Full workspace backup staging failed."
}
$bundle = (($bundleOutput | Out-String).Trim() | ConvertFrom-Json)
if (-not $bundle.ok) {
    throw "Full workspace backup staging did not return a successful receipt."
}

$zipPath = $null
if (-not $SkipZip) {
    $zipPath = Join-Path $backupRootPath "$backupName.zip"
    if (Test-Path -LiteralPath $zipPath) {
        throw "Backup zip already exists: $zipPath"
    }
    $zipScript = @'
import json
import os
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

source = Path(sys.argv[1]).resolve()
target = Path(sys.argv[2]).resolve()
if not source.is_dir() or target.exists():
    raise SystemExit("Backup staging is missing or the ZIP target already exists")


def is_link_like(path):
    candidate = Path(path)
    if candidate.is_symlink():
        return True
    try:
        attributes = getattr(os.lstat(candidate), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


entry_count = 0
try:
    with zipfile.ZipFile(
        target,
        mode="x",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
        allowZip64=True,
    ) as archive:
        for path in sorted(source.rglob("*"), key=lambda value: value.as_posix().lower()):
            if is_link_like(path):
                raise RuntimeError(f"Backup staging contains a link or junction: {path}")
            if not path.is_file():
                continue
            relative = PurePosixPath(source.name) / PurePosixPath(path.relative_to(source).as_posix())
            archive.write(path, arcname=str(relative))
            entry_count += 1
    with zipfile.ZipFile(target, mode="r", allowZip64=True) as archive:
        bad_entry = archive.testzip()
        if bad_entry is not None:
            raise RuntimeError(f"Backup ZIP CRC validation failed: {bad_entry}")
except Exception:
    target.unlink(missing_ok=True)
    raise

print(json.dumps({"ok": True, "zipPath": str(target), "entryCount": entry_count}))
'@
    $encodedZipScript = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($zipScript))
    $zipOutput = & $Python -c $pythonBootstrap $encodedZipScript $stagingDir $zipPath
    if ($LASTEXITCODE -ne 0) {
        throw "Full workspace backup ZIP64 packaging failed."
    }
    $zipReceipt = (($zipOutput | Out-String).Trim() | ConvertFrom-Json)
    if (-not $zipReceipt.ok -or [int]$zipReceipt.entryCount -ne ([int]$bundle.fileCount + 1)) {
        throw "Full workspace backup ZIP64 package entry count is inconsistent."
    }

    if (-not $KeepStaging) {
        if (-not (Test-IsPathInside -ChildPath $stagingDir -ParentPath $backupRootPath)) {
            throw "Refusing to remove staging outside backup root: $stagingDir"
        }
        Remove-Item -LiteralPath $stagingDir -Recurse -Force
    }
}

$backupDurationMs = ([DateTimeOffset]::UtcNow - $backupStartedAt).TotalMilliseconds
$global:LASTEXITCODE = 0

[pscustomobject]@{
    ok = $true
    schema = "abcd-full-workspace-backup/v1"
    backupName = $backupName
    stagingPath = if ((Test-Path -LiteralPath $stagingDir)) { $stagingDir } else { $null }
    zipPath = $zipPath
    manifestPath = if ((Test-Path -LiteralPath (Join-Path $stagingDir "backup_manifest.json"))) { (Join-Path $stagingDir "backup_manifest.json") } else { $null }
    manifestInZip = "$backupName/backup_manifest.json"
    workspaceCount = [int]$bundle.workspaceCount
    activeWorkspaceCount = [int]$bundle.activeWorkspaceCount
    fileCount = [int]$bundle.fileCount
    durationMs = [math]::Round($backupDurationMs, 3)
    includes = [pscustomobject]@{
        rootControlDatabase = $true
        workspaceRegistry = $true
        workspaceCredentialDatabase = $true
        workspaceDirectory = $true
        recoverySnapshotsAndMigrationAnchors = $true
        dataFolders = [bool]$IncludeDataFolders
        exports = [bool]$IncludeExports
        reports = [bool]$IncludeReports
    }
} | ConvertTo-Json -Depth 6

param(
    [string]$BackupZip = "",
    [string]$WorkRoot = "tmp\restore-test",
    [string]$Python = $env:BI_PYTHON,
    [switch]$KeepWorkDir
)

$ErrorActionPreference = "Stop"
$runtimeSetup = Join-Path $PSScriptRoot "lib\initialize_check_runtime.ps1"
if ($PSVersionTable.PSVersion.Major -lt 6) {
    $runtimeSetup = [System.Management.Automation.WildcardPattern]::Escape($runtimeSetup)
}
. $runtimeSetup
$projectRoot = $root.Path

$Python = & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "lib\resolve_check_python.ps1")) -Python $Python

function Test-IsPathInside {
    param(
        [string]$ChildPath,
        [string]$ParentPath
    )

    $child = [System.IO.Path]::GetFullPath($ChildPath).TrimEnd('\')
    $parent = [System.IO.Path]::GetFullPath($ParentPath).TrimEnd('\')
    return $child.StartsWith($parent + "\", [System.StringComparison]::OrdinalIgnoreCase)
}

function Invoke-JsonCommand {
    param(
        [string]$Label,
        [string[]]$Command
    )

    $executable = $Command[0]
    $arguments = @($Command | Select-Object -Skip 1)
    $output = & $executable @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed"
    }
    $text = ($output | Out-String).Trim()
    try {
        return $text | ConvertFrom-Json
    } catch {
        throw "$Label returned invalid JSON: $text"
    }
}

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$workRootPath = if ([System.IO.Path]::IsPathRooted($WorkRoot)) {
    [System.IO.Path]::GetFullPath($WorkRoot)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $projectRoot $WorkRoot))
}
New-Item -ItemType Directory -Force -Path $workRootPath | Out-Null

$workDir = Join-Path $workRootPath "restore-drill-$timestamp"
if (Test-Path -LiteralPath $workDir) {
    throw "Restore drill work directory already exists: $workDir"
}
New-Item -ItemType Directory -Force -Path $workDir | Out-Null

$createdTemporaryBackup = $false
try {
    if (-not $BackupZip) {
        $generatedRoot = Join-Path $workDir "generated-backup"
        $generatedName = "restore-drill-backup-$timestamp"
        & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "create_local_backup.ps1")) `
            -OutputRoot $generatedRoot `
            -Name $generatedName `
            -Python $Python | Out-Host
        if ($LASTEXITCODE -ne 0) {
            throw "Temporary full workspace backup creation failed"
        }
        $BackupZip = Join-Path $generatedRoot "$generatedName.zip"
        $createdTemporaryBackup = $true
    }

    $backupZipPath = if ([System.IO.Path]::IsPathRooted($BackupZip)) {
        [System.IO.Path]::GetFullPath($BackupZip)
    } else {
        [System.IO.Path]::GetFullPath((Join-Path $projectRoot $BackupZip))
    }
    if (-not (Test-Path -LiteralPath $backupZipPath -PathType Leaf)) {
        throw "Backup zip not found: $backupZipPath"
    }

    $extractDir = Join-Path $workDir "extracted"
    $archiveExtractor = @'
import json
import shutil
import stat
import sys
import zipfile
from pathlib import Path

archive_path = Path(sys.argv[1]).resolve()
extract_root = Path(sys.argv[2]).resolve()
if extract_root.exists():
    raise SystemExit(f"Restore extraction target already exists: {extract_root}")
extract_root.mkdir(parents=True)

seen = set()
top_levels = set()
file_count = 0
windows_reserved_names = {
    "con", "prn", "aux", "nul", "conin$", "conout$",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
}
with zipfile.ZipFile(archive_path, mode="r", allowZip64=True) as archive:
    for info in archive.infolist():
        raw_name = info.filename
        if (
            not raw_name
            or raw_name.startswith("/")
            or raw_name.endswith("/")
            or "\\" in raw_name
            or "\x00" in raw_name
        ):
            raise RuntimeError(f"Backup ZIP contains an unsafe entry name: {raw_name!r}")
        parts = tuple(raw_name.split("/"))
        if not parts or any(part in {"", ".", ".."} for part in parts):
            raise RuntimeError(f"Backup ZIP contains an unsafe entry path: {raw_name}")
        for part in parts:
            if (
                any(ord(character) < 32 or character in '<>:"|?*' for character in part)
                or part.endswith((" ", "."))
                or part.split(".", 1)[0].rstrip(" ").casefold() in windows_reserved_names
            ):
                raise RuntimeError(f"Backup ZIP contains a Windows-unsafe entry component: {raw_name}")
        normalized_key = "/".join(parts).casefold()
        if normalized_key in seen:
            raise RuntimeError(f"Backup ZIP contains a duplicate entry: {raw_name}")
        seen.add(normalized_key)
        top_levels.add(parts[0].casefold())
        unix_mode = (info.external_attr >> 16) & 0xFFFF
        file_type = stat.S_IFMT(unix_mode)
        if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise RuntimeError(f"Backup ZIP contains a non-regular entry: {raw_name}")
        if info.flag_bits & 0x1:
            raise RuntimeError(f"Backup ZIP contains an encrypted entry: {raw_name}")
        target = (extract_root / Path(*parts)).resolve()
        if extract_root not in target.parents:
            raise RuntimeError(f"Backup ZIP entry escapes the extraction root: {raw_name}")
        if info.is_dir():
            raise RuntimeError(f"Backup ZIP contains an unexpected directory entry: {raw_name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info, mode="r") as source, target.open("xb") as destination:
            shutil.copyfileobj(source, destination, length=1024 * 1024)
        file_count += 1

if len(top_levels) != 1 or file_count < 1:
    raise RuntimeError("Backup ZIP must contain exactly one non-empty package root")
print(json.dumps({"ok": True, "fileCount": file_count, "packageRoot": next(iter(top_levels))}))
'@
    $pythonBootstrap = "import base64,sys;exec(base64.b64decode(sys.argv.pop(1)))"
    $encodedArchiveExtractor = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($archiveExtractor))
    $extractReceipt = Invoke-JsonCommand -Label "Safe ZIP64 extraction" -Command @(
        $Python,
        "-c",
        $pythonBootstrap,
        $encodedArchiveExtractor,
        $backupZipPath,
        $extractDir
    )
    if (-not $extractReceipt.ok) {
        throw "Safe ZIP64 extraction failed"
    }

    $manifestMatches = @(Get-ChildItem -LiteralPath $extractDir -Recurse -File -Filter "backup_manifest.json")
    if ($manifestMatches.Count -ne 1) {
        throw "Expected exactly one backup_manifest.json in backup, found $($manifestMatches.Count)."
    }
    $manifestPath = $manifestMatches[0].FullName
    $packageRoot = Split-Path -Parent $manifestPath
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($manifest.schema -ne "abcd-full-workspace-backup/v1" -or $manifest.project -ne "ABCD") {
        throw "Unsupported or invalid full workspace backup manifest."
    }

    $fileEntries = @($manifest.files)
    if ($fileEntries.Count -lt 4) {
        throw "Backup manifest has too few file entries: $($fileEntries.Count)"
    }
    $manifestFiles = @{}
    foreach ($entry in $fileEntries) {
        $relativePath = [string]$entry.path
        if (-not $relativePath -or [System.IO.Path]::IsPathRooted($relativePath) -or $relativePath -match "(^|[\\/])\.\.([\\/]|$)") {
            throw "Backup manifest contains an unsafe path: $relativePath"
        }
        $normalizedRelative = $relativePath.Replace('/', '\')
        if ($manifestFiles.ContainsKey($normalizedRelative)) {
            throw "Backup manifest contains a duplicate path: $relativePath"
        }
        $target = [System.IO.Path]::GetFullPath((Join-Path $packageRoot $normalizedRelative))
        if (-not (Test-IsPathInside -ChildPath $target -ParentPath $packageRoot)) {
            throw "Backup manifest path escapes the package root: $relativePath"
        }
        if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
            throw "Backup manifest file is missing: $relativePath"
        }
        $actualSize = (Get-Item -LiteralPath $target).Length
        if ($actualSize -ne [long]$entry.sizeBytes) {
            throw "Backup file size mismatch: $relativePath"
        }
        $actualHash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualHash -ne ([string]$entry.sha256).ToLowerInvariant()) {
            throw "Backup file SHA-256 mismatch: $relativePath"
        }
        $manifestFiles[$normalizedRelative] = [pscustomobject]@{
            path = $target
            sha256 = $actualHash
            sizeBytes = $actualSize
        }
    }

    $actualPackageFiles = @{}
    foreach ($packageFile in @(Get-ChildItem -LiteralPath $extractDir -Recurse -File)) {
        if (-not (Test-IsPathInside -ChildPath $packageFile.FullName -ParentPath $packageRoot)) {
            throw "Backup ZIP contains a file outside the manifest package root: $($packageFile.FullName)"
        }
        $actualRelative = $packageFile.FullName.Substring($packageRoot.Length).TrimStart('\').Replace('/', '\')
        if ($actualPackageFiles.ContainsKey($actualRelative)) {
            throw "Backup ZIP contains a duplicate package path: $actualRelative"
        }
        $actualPackageFiles[$actualRelative] = $true
    }
    $expectedPackageFiles = @{ "backup_manifest.json" = $true }
    foreach ($relativePath in $manifestFiles.Keys) {
        $expectedPackageFiles[$relativePath] = $true
    }
    if ($actualPackageFiles.Count -ne $expectedPackageFiles.Count) {
        throw "Backup ZIP file set does not exactly match the manifest."
    }
    foreach ($relativePath in $expectedPackageFiles.Keys) {
        if (-not $actualPackageFiles.ContainsKey($relativePath)) {
            throw "Backup ZIP is missing the manifest-declared file: $relativePath"
        }
    }

    $requiredRelativePaths = @(
        "financial_reports.sqlite",
        "workspaces\registry.json",
        "workspaces\workspace_registry.sqlite",
        "README_RESTORE.md"
    )
    foreach ($requiredPath in $requiredRelativePaths) {
        if (-not $manifestFiles.ContainsKey($requiredPath)) {
            throw "Backup manifest is missing required file: $requiredPath"
        }
    }

    $registryPath = $manifestFiles["workspaces\registry.json"].path
    $registry = Get-Content -LiteralPath $registryPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $registryWorkspaces = @($registry.workspaces)
    $manifestWorkspaces = @($manifest.registeredWorkspaces)
    if ($registryWorkspaces.Count -ne [int]$manifest.workspaceCount -or $manifestWorkspaces.Count -ne $registryWorkspaces.Count) {
        throw "Workspace inventory count does not match the packaged registry."
    }

    $controlPlaneScript = @'
import json
import sqlite3
import sys
from pathlib import Path

results = []
for raw in sys.argv[1:]:
    path = Path(raw).resolve()
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        value = connection.execute("PRAGMA quick_check").fetchone()
    finally:
        connection.close()
    if not value or str(value[0]).lower() != "ok":
        raise SystemExit(f"SQLite quick_check failed: {path}")
    results.append(path.name)
print(json.dumps({"ok": True, "checked": results}))
'@
    $pythonBootstrap = "import base64,sys;exec(base64.b64decode(sys.argv.pop(1)))"
    $encodedControlPlaneScript = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($controlPlaneScript))
    $controlPlane = Invoke-JsonCommand -Label "Control-plane SQLite integrity" -Command @(
        $Python,
        "-c",
        $pythonBootstrap,
        $encodedControlPlaneScript,
        $manifestFiles["financial_reports.sqlite"].path,
        $manifestFiles["workspaces\workspace_registry.sqlite"].path
    )
    if (-not $controlPlane.ok) {
        throw "Control-plane SQLite integrity failed"
    }

    $cliRoot = Join-Path $workDir "cli-validation-root"
    New-Item -ItemType Directory -Force -Path $cliRoot | Out-Null
    $cliRunner = @'
import sys
from pathlib import Path

import runtime_dependencies

runtime_root = Path(sys.argv.pop(1)).resolve()
isolated_root = Path(sys.argv.pop(1)).resolve()
runtime_loader = runtime_dependencies.load_runtime_dependency
runtime_dependencies.load_runtime_dependency = (
    lambda name, project_root=None: runtime_loader(name, runtime_root)
)
import bi_cli

bi_cli.ROOT = isolated_root
bi_cli.DB_PATH = isolated_root / "financial_reports.sqlite"
bi_cli.main()
'@
    $encodedCliRunner = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($cliRunner))

    $manifestByScope = @{}
    foreach ($workspace in $manifestWorkspaces) {
        $scopeKey = "$([string]$workspace.userWorkspaceKey)::$([string]$workspace.workspaceKey)"
        if ($manifestByScope.ContainsKey($scopeKey)) {
            throw "Backup manifest contains a duplicate workspace scope: $scopeKey"
        }
        $manifestByScope[$scopeKey] = $workspace
    }

    $validatedWorkspaces = New-Object System.Collections.Generic.List[object]
    foreach ($workspace in $registryWorkspaces) {
        $userWorkspaceKey = [string]$workspace.userWorkspaceKey
        $workspaceKey = [string]$workspace.key
        $scopeKey = "$userWorkspaceKey::$workspaceKey"
        if (-not $manifestByScope.ContainsKey($scopeKey)) {
            throw "Backup manifest is missing registered workspace scope: $scopeKey"
        }
        $manifestWorkspace = $manifestByScope[$scopeKey]
        $engine = ([string]$workspace.storageEngine).ToLowerInvariant()
        $status = ([string]$workspace.status).ToLowerInvariant()
        if ($engine -ne "duckdb" -or ([string]$manifestWorkspace.storageEngine).ToLowerInvariant() -ne "duckdb") {
            throw "Registered workspace is not DuckDB: $scopeKey"
        }
        if ($status -eq "active" -and $engine -ne "duckdb") {
            throw "Active workspace is not DuckDB: $scopeKey"
        }
        $databaseRelative = [string]$workspace.databasePath
        if (-not $databaseRelative -or [System.IO.Path]::IsPathRooted($databaseRelative) -or -not $databaseRelative.EndsWith(".duckdb", [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Registered workspace database path is not a relative DuckDB path: $scopeKey"
        }
        $normalizedDatabase = $databaseRelative.Replace('/', '\')
        if (-not $normalizedDatabase.StartsWith("workspaces\", [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Registered workspace database path is outside workspaces/: $scopeKey"
        }
        if (-not $manifestFiles.ContainsKey($normalizedDatabase)) {
            throw "Backup manifest is missing registered DuckDB: $scopeKey"
        }
        $databaseFile = $manifestFiles[$normalizedDatabase]
        if ($databaseFile.sha256 -ne ([string]$manifestWorkspace.sha256).ToLowerInvariant()) {
            throw "Registered DuckDB hash does not match workspace inventory: $scopeKey"
        }

        $validate = Invoke-JsonCommand -Label "Restored workspace validate-config ($scopeKey)" -Command @(
            $Python,
            "-c",
            $pythonBootstrap,
            $encodedCliRunner,
            ([string]$projectRoot),
            $cliRoot,
            "--db",
            $databaseFile.path,
            "--json",
            "validate-config"
        )
        if (-not $validate.ok) {
            throw "Restored workspace validate-config failed: $scopeKey"
        }
        $statusReceipt = Invoke-JsonCommand -Label "Restored workspace status ($scopeKey)" -Command @(
            $Python,
            "-c",
            $pythonBootstrap,
            $encodedCliRunner,
            ([string]$projectRoot),
            $cliRoot,
            "--db",
            $databaseFile.path,
            "--json",
            "status"
        )
        if (-not $statusReceipt.ok) {
            throw "Restored workspace status failed: $scopeKey"
        }
        $validatedWorkspaces.Add([pscustomobject]@{
            userWorkspaceKey = $userWorkspaceKey
            workspaceKey = $workspaceKey
            storageEngine = "duckdb"
            status = $status
            tableCount = [int]$manifestWorkspace.tableCount
            healthOk = [bool]$statusReceipt.health.ok
        })
    }

    $activeWorkspaceCount = 0
    foreach ($registryWorkspace in $registryWorkspaces) {
        if (([string]$registryWorkspace.status).ToLowerInvariant() -eq "active") {
            $activeWorkspaceCount += 1
        }
    }
    $validatedWorkspaceResults = $validatedWorkspaces.ToArray()

    $result = [ordered]@{
        ok = $true
        schema = $manifest.schema
        backupZip = $backupZipPath
        createdTemporaryBackup = $createdTemporaryBackup
        workDir = if ($KeepWorkDir) { $workDir } else { $null }
        manifestProject = $manifest.project
        gitCommit = $manifest.gitCommit
        fileCount = $fileEntries.Count
        workspaceCount = $registryWorkspaces.Count
        activeWorkspaceCount = $activeWorkspaceCount
        controlPlaneIntegrity = [bool]$controlPlane.ok
        validatedWorkspaces = $validatedWorkspaceResults
        requiredFiles = $requiredRelativePaths
    }
    $result | ConvertTo-Json -Depth 8
} finally {
    if (-not $KeepWorkDir -and (Test-Path -LiteralPath $workDir)) {
        if (-not (Test-IsPathInside -ChildPath $workDir -ParentPath $workRootPath)) {
            throw "Refusing to remove restore drill directory outside work root: $workDir"
        }
        Remove-Item -LiteralPath $workDir -Recurse -Force
    }
}

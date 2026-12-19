[CmdletBinding()]
param(
    [string[]]$PatchPath,
    [string]$ManifestPath,
    [string]$CleanupPath,
    [string]$Python = $env:BI_PYTHON,
    [switch]$RetainEnvironment
)

$ErrorActionPreference = "Stop"
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$expectedOrigin = "https://github.com/LeoSasion/abcd-workbench.git"
$root = [System.IO.Path]::GetFullPath((Resolve-Path (Join-Path $PSScriptRoot "..")).Path)
$expectedRoot = $root
$repoTmpRoot = [System.IO.Path]::GetFullPath((Join-Path $root "tmp"))
$verificationRoot = [System.IO.Path]::GetFullPath((Join-Path $repoTmpRoot "clean-patch"))

function Invoke-Git {
    param(
        [string]$Label,
        [string[]]$Arguments
    )

    $output = & git @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed"
    }
    return @($output)
}

function Invoke-External {
    param(
        [string]$Label,
        [scriptblock]$Block
    )

    & $Block
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed"
    }
}

function Test-SamePath {
    param(
        [string]$Left,
        [string]$Right
    )

    $leftFull = [System.IO.Path]::GetFullPath($Left).TrimEnd('\', '/')
    $rightFull = [System.IO.Path]::GetFullPath($Right).TrimEnd('\', '/')
    return [string]::Equals($leftFull, $rightFull, [StringComparison]::OrdinalIgnoreCase)
}

function Assert-RepositoryGate {
    $actualRoot = ((Invoke-Git -Label "Repository root check" -Arguments @("-C", $root, "rev-parse", "--show-toplevel")) -join "").Trim()
    $actualOrigin = ((Invoke-Git -Label "Repository origin check" -Arguments @("-C", $root, "remote", "get-url", "origin")) -join "").Trim()
    if (-not (Test-SamePath -Left $actualRoot -Right $expectedRoot)) {
        throw "Repository root mismatch: expected $expectedRoot, got $actualRoot"
    }
    if ($actualOrigin -ne $expectedOrigin) {
        throw "Repository origin mismatch: expected $expectedOrigin, got $actualOrigin"
    }
}

function Assert-PathInside {
    param(
        [string]$Candidate,
        [string]$Parent,
        [string]$Label
    )

    $candidateFull = [System.IO.Path]::GetFullPath($Candidate)
    $parentFull = [System.IO.Path]::GetFullPath($Parent).TrimEnd('\', '/')
    $prefix = $parentFull + [System.IO.Path]::DirectorySeparatorChar
    if (-not $candidateFull.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label must stay inside $parentFull, got $candidateFull"
    }
    return $candidateFull
}

function Assert-VerificationEnvironmentPath {
    param([string]$Candidate)

    $candidateFull = Assert-PathInside -Candidate $Candidate -Parent $verificationRoot -Label "Verification environment"
    if (Test-SamePath -Left $candidateFull -Right $verificationRoot) {
        throw "Refusing to operate on the clean-patch root itself: $candidateFull"
    }
    return $candidateFull
}

function Assert-NoReparseAncestor {
    param(
        [string]$Candidate,
        [string]$Boundary
    )

    $candidateFull = Assert-PathInside -Candidate $Candidate -Parent $Boundary -Label "Reparse-point check"
    $boundaryFull = [System.IO.Path]::GetFullPath($Boundary).TrimEnd('\', '/')
    $current = Get-Item -LiteralPath $candidateFull -Force
    while ($null -ne $current) {
        if ($current.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "Verification paths cannot traverse a reparse point: $($current.FullName)"
        }
        if (Test-SamePath -Left $current.FullName -Right $boundaryFull) {
            return
        }
        $parentPath = Split-Path -Parent $current.FullName
        if (-not $parentPath -or -not (Test-Path -LiteralPath $parentPath -PathType Container)) {
            break
        }
        $current = Get-Item -LiteralPath $parentPath -Force
    }
    throw "Verification path ancestry did not reach the repository root: $candidateFull"
}

function Get-RegisteredWorktreePaths {
    $lines = Invoke-Git -Label "List Git worktrees" -Arguments @("-C", $root, "worktree", "list", "--porcelain")
    return @($lines | Where-Object { $_ -like "worktree *" } | ForEach-Object {
        [System.IO.Path]::GetFullPath($_.Substring("worktree ".Length).Trim())
    })
}

function Assert-RegisteredVerificationWorktree {
    param([string]$Candidate)

    $candidateFull = Assert-VerificationEnvironmentPath -Candidate $Candidate
    if (-not (Test-Path -LiteralPath $candidateFull -PathType Container)) {
        throw "Verification environment does not exist: $candidateFull"
    }
    Assert-NoReparseAncestor -Candidate $candidateFull -Boundary $root
    $registered = @(Get-RegisteredWorktreePaths | Where-Object { Test-SamePath -Left $_ -Right $candidateFull })
    if ($registered.Count -ne 1) {
        throw "Verification environment is not exactly one registered Git worktree: $candidateFull"
    }
    $actualRoot = ((Invoke-Git -Label "Verification worktree root check" -Arguments @("-C", $candidateFull, "rev-parse", "--show-toplevel")) -join "").Trim()
    if (-not (Test-SamePath -Left $actualRoot -Right $candidateFull)) {
        throw "Verification worktree root mismatch: expected $candidateFull, got $actualRoot"
    }
    return $candidateFull
}

function Remove-NodeModulesJunction {
    param([string]$EnvironmentPath)

    $junctionPath = Assert-PathInside -Candidate (Join-Path $EnvironmentPath "frontend\node_modules") -Parent $EnvironmentPath -Label "node_modules junction"
    $item = Get-Item -LiteralPath $junctionPath -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) {
        return
    }
    if ($item.PSIsContainer -and -not ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        $marker = Join-Path $EnvironmentPath "tmp\clean-patch-dependencies"
        if (Test-Path -LiteralPath $marker -PathType Leaf) {
            Assert-NoReparseAncestor -Candidate $marker -Boundary $EnvironmentPath
            Assert-NoReparseAncestor -Candidate $junctionPath -Boundary $EnvironmentPath
            return
        }
    }
    if (-not $item.PSIsContainer -or -not ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        throw "Refusing recursive cleanup because frontend/node_modules is not a directory junction: $junctionPath"
    }
    [System.IO.Directory]::Delete($junctionPath, $false)
    if (Test-Path -LiteralPath $junctionPath) {
        throw "Failed to remove node_modules junction safely: $junctionPath"
    }
}

function Remove-VerificationEnvironment {
    param([string]$EnvironmentPath)

    $environmentFull = Assert-RegisteredVerificationWorktree -Candidate $EnvironmentPath
    Remove-NodeModulesJunction -EnvironmentPath $environmentFull
    Invoke-Git -Label "Remove verification worktree" -Arguments @("-C", $root, "worktree", "remove", "--force", $environmentFull) | Out-Null
    Invoke-Git -Label "Prune verification worktree metadata" -Arguments @("-C", $root, "worktree", "prune") | Out-Null
    if (Test-Path -LiteralPath $environmentFull) {
        throw "Verification worktree still exists after cleanup: $environmentFull"
    }
}

function ConvertTo-ValidatedPatchPath {
    param([string]$RawPath)

    if ([string]::IsNullOrWhiteSpace($RawPath)) {
        throw "Patch paths cannot be blank"
    }
    $trimmed = $RawPath.Trim()
    if ([System.IO.Path]::IsPathRooted($trimmed) -or $trimmed -match "^[A-Za-z]:") {
        throw "Patch paths must be repository-relative, got: $RawPath"
    }
    if ($trimmed -match '[\x00-\x1f:*?\[\]]') {
        throw "Patch path contains a control character, wildcard, or colon: $RawPath"
    }

    $relativePath = $trimmed.Replace('\', '/')
    $segments = @($relativePath.Split('/'))
    if ($segments.Count -eq 0 -or @($segments | Where-Object { $_ -eq "" -or $_ -eq "." -or $_ -eq ".." }).Count -gt 0) {
        throw "Patch paths cannot contain empty, '.' or '..' segments: $RawPath"
    }

    $lowerPath = $relativePath.ToLowerInvariant()
    $lowerSegments = @($segments | ForEach-Object { $_.ToLowerInvariant() })
    $fileName = $lowerSegments[-1]
    $extension = [System.IO.Path]::GetExtension($fileName)
    $forbiddenDirectories = @(
        ".git", ".codegraph", ".cache", ".pytest_cache", ".mypy_cache", ".vite", ".turbo",
        ".venv", ".vendor", ".tox", ".ssh", "__pycache__", "node_modules", "venv", "dist", "build",
        "coverage", "tmp", "temp", "backups", "exports", "reports", "uploads", "datasets",
        "testdata", "credentials", "secrets"
    )
    $forbiddenExtensions = @(
        ".sqlite", ".sqlite3", ".db", ".duckdb", ".bak", ".backup",
        ".csv", ".tsv", ".xls", ".xlsx", ".parquet", ".feather", ".jsonl", ".ndjson",
        ".pdf", ".docx", ".pptx", ".zip", ".7z", ".rar", ".pem", ".key", ".pfx",
        ".p12", ".log", ".tmp", ".temp", ".tsbuildinfo", ".exe", ".dll", ".so", ".dylib",
        ".wasm", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff",
        ".ttf", ".otf", ".woff", ".woff2", ".mp3", ".mp4", ".mov", ".avi", ".mkv", ".wav"
    )
    if (@($lowerSegments | Where-Object { $forbiddenDirectories -contains $_ }).Count -gt 0) {
        throw "Patch path targets source data, cache, build output, backup, or temporary content: $relativePath"
    }
    $sourceDataPrefix = -join @([char]0x6E90, [char]0x6570, [char]0x636E)
    $sourceDataPattern = "(^|/)$([regex]::Escape($sourceDataPrefix))(?:[-_/]|$)"
    if ($lowerPath -match '(^|/)dashboard(/|$)' -or $lowerPath -match $sourceDataPattern) {
        throw "Patch path targets deployed output or source data: $relativePath"
    }
    if ($lowerPath -eq "design-qa.md" -or $lowerPath -match '(^|/)data/platform-research(/|$)') {
        throw "Patch path targets a research or temporary review artifact: $relativePath"
    }
    if ($forbiddenExtensions -contains $extension -or $lowerPath -match '\.(sqlite3?|db|duckdb)(\.|$)') {
        throw "Patch path has a forbidden data, credential, database, cache, or artifact extension: $relativePath"
    }
    if ($fileName -eq ".env" -or $fileName.StartsWith(".env.") -or $fileName -match '^(credentials?|secrets?)(\.|$)' -or $fileName -match '^id_(rsa|dsa|ecdsa|ed25519)(\.|$)') {
        throw "Patch path targets a credential or secret file: $relativePath"
    }
    if ($lowerPath -match '(^|/)(screenshots?|ui-audit|visual[-_]?artifacts?)(/|$)' -or $fileName -match '^screenshot[-_.]') {
        throw "Patch path targets a screenshot or temporary audit artifact: $relativePath"
    }

    $sourcePath = Assert-PathInside -Candidate (Join-Path $root $relativePath.Replace('/', '\')) -Parent $root -Label "Patch source"
    if (Test-Path -LiteralPath $sourcePath) {
        $sourceItem = Get-Item -LiteralPath $sourcePath -Force
        if ($sourceItem.PSIsContainer) {
            throw "Patch manifests must list individual files, not directories: $relativePath"
        }
        if ($sourceItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "Patch manifests cannot include symbolic links or reparse points: $relativePath"
        }
        $stream = [System.IO.File]::OpenRead($sourcePath)
        try {
            $buffer = New-Object byte[] 8192
            $readCount = $stream.Read($buffer, 0, $buffer.Length)
            if ($readCount -gt 0 -and @($buffer[0..($readCount - 1)] | Where-Object { $_ -eq 0 }).Count -gt 0) {
                throw "Patch manifests cannot include binary files: $relativePath"
            }
        } finally {
            $stream.Dispose()
        }
    } else {
        $headType = & git -C $root cat-file -t "HEAD:$relativePath" 2>$null
        if ($LASTEXITCODE -ne 0 -or ($headType -join "").Trim() -ne "blob") {
            throw "Patch path is neither a working-tree file nor a file deleted from HEAD: $relativePath"
        }
    }
    return $relativePath
}

function Get-ExplicitPatchPaths {
    $rawPaths = @()
    if ($ManifestPath) {
        $resolvedManifest = (Resolve-Path -LiteralPath $ManifestPath).Path
        $manifestItem = Get-Item -LiteralPath $resolvedManifest -Force
        if ($manifestItem.PSIsContainer -or ($manifestItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "Manifest must be a regular file: $resolvedManifest"
        }
        $rawPaths = @(Get-Content -LiteralPath $resolvedManifest -Encoding UTF8 | Where-Object {
            -not [string]::IsNullOrWhiteSpace($_) -and -not $_.TrimStart().StartsWith("#")
        })
    } else {
        $rawPaths = @($PatchPath)
    }
    if ($rawPaths.Count -eq 0) {
        throw "The explicit patch manifest is empty"
    }

    $seen = @{}
    $validated = @()
    foreach ($rawPath in $rawPaths) {
        $relativePath = ConvertTo-ValidatedPatchPath -RawPath $rawPath
        if (-not $seen.ContainsKey($relativePath)) {
            $seen[$relativePath] = $true
            $validated += $relativePath
        }
    }
    return @($validated)
}

function Assert-ExactStagedPatch {
    param(
        [string]$EnvironmentPath,
        [string[]]$ExpectedPaths
    )

    $actualPaths = @(Invoke-Git -Label "Inspect isolated patch index" -Arguments @(
        "-C", $EnvironmentPath, "diff", "--cached", "--name-only", "--no-renames", "--diff-filter=ACDMRTUXB"
    ) | Where-Object { $_ })
    $expectedSet = @{}
    foreach ($path in $ExpectedPaths) { $expectedSet[$path] = $true }
    $actualSet = @{}
    foreach ($path in $actualPaths) { $actualSet[$path.Replace('\', '/')] = $true }
    $missing = @($ExpectedPaths | Where-Object { -not $actualSet.ContainsKey($_) })
    $unexpected = @($actualSet.Keys | Where-Object { -not $expectedSet.ContainsKey($_) })
    if ($missing.Count -gt 0 -or $unexpected.Count -gt 0) {
        throw "Isolated patch does not exactly match the explicit manifest. Missing=[$($missing -join ', ')] Unexpected=[$($unexpected -join ', ')]"
    }

    $unstaged = @(Invoke-Git -Label "Inspect unstaged isolated changes" -Arguments @("-C", $EnvironmentPath, "diff", "--name-only") | Where-Object { $_ })
    $untracked = @(Invoke-Git -Label "Inspect untracked isolated files" -Arguments @("-C", $EnvironmentPath, "ls-files", "--others", "--exclude-standard") | Where-Object { $_ })
    if ($unstaged.Count -gt 0 -or $untracked.Count -gt 0) {
        throw "Isolated environment contains changes outside its staged manifest. Unstaged=[$($unstaged -join ', ')] Untracked=[$($untracked -join ', ')]"
    }
}

function Copy-PatchIntoEnvironment {
    param(
        [string]$EnvironmentPath,
        [string[]]$Paths
    )

    foreach ($relativePath in $Paths) {
        $nativePath = $relativePath.Replace('/', '\')
        $sourcePath = Assert-PathInside -Candidate (Join-Path $root $nativePath) -Parent $root -Label "Patch source"
        $destinationPath = Assert-PathInside -Candidate (Join-Path $EnvironmentPath $nativePath) -Parent $EnvironmentPath -Label "Patch destination"
        if (Test-Path -LiteralPath $sourcePath -PathType Leaf) {
            $destinationParent = Split-Path -Parent $destinationPath
            if (-not (Test-Path -LiteralPath $destinationParent -PathType Container)) {
                New-Item -ItemType Directory -Path $destinationParent -Force | Out-Null
            }
            Copy-Item -LiteralPath $sourcePath -Destination $destinationPath -Force
        } elseif (Test-Path -LiteralPath $destinationPath -PathType Leaf) {
            [System.IO.File]::Delete($destinationPath)
        }
    }

    $gitArguments = @("-C", $EnvironmentPath, "--literal-pathspecs", "add", "--all", "--") + $Paths
    Invoke-Git -Label "Stage explicit patch in isolated index" -Arguments $gitArguments | Out-Null
    Assert-ExactStagedPatch -EnvironmentPath $EnvironmentPath -ExpectedPaths $Paths
    Invoke-Git -Label "Check isolated patch whitespace" -Arguments @("-C", $EnvironmentPath, "diff", "--cached", "--check") | Out-Null
}

function Add-VerificationDependencies {
    param([string]$EnvironmentPath)

    $copy = @'
from pathlib import Path
import runpy, sys
root, target = map(Path, sys.argv[1:])
if target.resolve() != target or target.parent != root / 'tmp/clean-patch':
    raise ValueError('Invalid dependency destination')
for path in (target / 'frontend', target / 'tmp', target / '.vendor', target / 'frontend/node_modules'):
    if path.resolve() != path:
        raise ValueError(f'Refusing linked destination: {path}')
if (target / 'frontend/node_modules').exists() or (target / '.vendor').exists():
    raise ValueError('Verification dependencies already exist')
(target / 'tmp').mkdir(exist_ok=True)
(target / 'tmp/clean-patch-dependencies').touch(exist_ok=False)
runpy.run_path(str(root / 'scripts/isolated_regression.py'))['copy_dependencies'](target)
'@
    Invoke-External 'Isolated dependencies' { & $Python -I -B -X utf8 -c $copy $root $EnvironmentPath }
}

function Invoke-IsolatedValidation {
    param(
        [string]$EnvironmentPath,
        [string[]]$Paths
    )

    Add-VerificationDependencies -EnvironmentPath $EnvironmentPath
    $previousPythonPath = $env:PYTHONPATH
    $previousPythonHome = $env:PYTHONHOME
    $env:PYTHONPATH = $null
    $env:PYTHONHOME = $null
    Push-Location $EnvironmentPath
    try {
        Write-Host "[clean-patch 1/4] Project hygiene"
        Invoke-External "Project hygiene" { node scripts\regression_project_hygiene.mjs }

        Write-Host "[clean-patch 2/4] Compile tracked Python sources"
        $pythonFiles = @(Invoke-Git -Label "List tracked Python sources" -Arguments @("-C", $EnvironmentPath, "ls-files", "--cached", "--", "*.py") | Where-Object { $_ })
        if ($pythonFiles.Count -eq 0) {
            throw "The isolated checkout contains no tracked Python sources"
        }
        Invoke-External "Python compile" { & $Python -m py_compile @pythonFiles }

        Write-Host "[clean-patch 3/4] Import Python entry points"
        Invoke-External "Python entry-point import" { & $Python -c "import bi_cli; import dashboard_server" }

        Write-Host "[clean-patch 4/4] Frontend build"
        if (Test-Path -LiteralPath scripts\build_frontend.ps1 -PathType Leaf) {
            Invoke-External "Frontend build" { powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\build_frontend.ps1 }
        } else {
            Invoke-External "Frontend build" { npm.cmd --prefix frontend run build }
        }
    } finally {
        Pop-Location
        $env:PYTHONPATH = $previousPythonPath
        $env:PYTHONHOME = $previousPythonHome
    }
    Assert-ExactStagedPatch -EnvironmentPath $EnvironmentPath -ExpectedPaths $Paths
}

Assert-RepositoryGate

$hasPatchPaths = $PSBoundParameters.ContainsKey("PatchPath")
$hasManifest = $PSBoundParameters.ContainsKey("ManifestPath")
$hasCleanup = $PSBoundParameters.ContainsKey("CleanupPath")
$modeCount = 0
if ($hasPatchPaths) { $modeCount += 1 }
if ($hasManifest) { $modeCount += 1 }
if ($hasCleanup) { $modeCount += 1 }
if ($modeCount -ne 1) {
    throw "Specify exactly one input mode: -PatchPath, -ManifestPath, or -CleanupPath"
}
if ($hasCleanup) {
    if ($RetainEnvironment) {
        throw "-CleanupPath cannot be combined with -RetainEnvironment"
    }
    $cleanupFull = Assert-VerificationEnvironmentPath -Candidate $CleanupPath
    Remove-VerificationEnvironment -EnvironmentPath $cleanupFull
    [pscustomobject][ordered]@{
        ok = $true
        cleanedEnvironment = $cleanupFull
    } | ConvertTo-Json -Depth 4
    exit 0
}

if (-not $Python) {
    $bundledPython = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    $Python = if (Test-Path -LiteralPath $bundledPython -PathType Leaf) { $bundledPython } else { "python" }
}

$paths = @(Get-ExplicitPatchPaths)
New-Item -ItemType Directory -Path $verificationRoot -Force | Out-Null
$environmentName = "verify-{0}-{1}" -f (Get-Date -Format "yyyyMMdd-HHmmss"), ([Guid]::NewGuid().ToString("N").Substring(0, 8))
$environmentPath = Assert-VerificationEnvironmentPath -Candidate (Join-Path $verificationRoot $environmentName)
$baseCommit = ((Invoke-Git -Label "Resolve base commit" -Arguments @("-C", $root, "rev-parse", "HEAD")) -join "").Trim()
$worktreeAdded = $false
$result = $null

try {
    Write-Host "Creating isolated verification worktree from $baseCommit"
    Invoke-Git -Label "Create isolated verification worktree" -Arguments @("-C", $root, "worktree", "add", "--detach", $environmentPath, $baseCommit) | Out-Null
    $worktreeAdded = $true
    Copy-PatchIntoEnvironment -EnvironmentPath $environmentPath -Paths $paths
    Invoke-IsolatedValidation -EnvironmentPath $environmentPath -Paths $paths

    $followUpCommands = @()
    if ($RetainEnvironment) {
        $isolated = Join-Path $environmentPath "scripts\isolated_regression.py"
        if ((Test-Path -LiteralPath $isolated -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $environmentPath "scripts\build_frontend.ps1") -PathType Leaf)) {
            $followUpCommands += "& `"$Python`" -I -B -X utf8 `"$isolated`" --dual-ui"
        }
        $followUpCommands += "powershell -ExecutionPolicy Bypass -File `"$root\scripts\verify_clean_patch.ps1`" -CleanupPath `"$environmentPath`""
    }
    $result = [pscustomobject][ordered]@{
        ok = $true
        baseCommit = $baseCommit
        patchPathCount = $paths.Count
        patchPaths = $paths
        retained = [bool]$RetainEnvironment
        environment = if ($RetainEnvironment) { $environmentPath } else { $null }
        runtimeFixtures = @()
        checks = @("project-hygiene", "python-compile", "python-entry-point-import", "frontend-build")
        followUpCommands = $followUpCommands
    }
} catch {
    if ($RetainEnvironment -and $worktreeAdded) {
        Write-Host "Validation failed; retained isolated environment for inspection: $environmentPath"
    }
    throw
} finally {
    if ($worktreeAdded -and -not $RetainEnvironment) {
        Remove-VerificationEnvironment -EnvironmentPath $environmentPath
    }
}
$result | ConvertTo-Json -Depth 6

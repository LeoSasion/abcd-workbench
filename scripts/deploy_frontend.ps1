param(
    [switch]$SkipBuild,
    [switch]$Rollback
)

$ErrorActionPreference = "Stop"
$invokedPath = $MyInvocation.InvocationName
if ([System.IO.Path]::IsPathRooted($invokedPath) -and -not [string]::Equals(
    [System.IO.Path]::GetFullPath($invokedPath), $PSCommandPath, [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw "PowerShell selected a different deployment script than requested: $invokedPath"
}

function Assert-PhysicalPath {
    param([string]$Path)

    if ((Get-Item -LiteralPath $Path -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw "Refusing to use linked deployment path: $Path"
    }
}

$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Assert-PhysicalPath $root
$frontendDir = Join-Path $root "frontend"
$distDir = Join-Path $frontendDir "dist"
$targetDir = Join-Path $root "dashboard"
if (Test-Path -LiteralPath $frontendDir) {
    Assert-PhysicalPath $frontendDir
}

if ($SkipBuild -and $Rollback) { throw "Choose either SkipBuild or Rollback." }
if (-not $SkipBuild -and -not $Rollback) {
    $builder = Join-Path $PSScriptRoot "build_frontend.ps1"
    if ($PSVersionTable.PSVersion.Major -lt 6) { $builder = [System.Management.Automation.WildcardPattern]::Escape($builder) }
    & $builder
    if ($LASTEXITCODE -ne 0) { throw "Build failed. Deployment was not changed." }
}

$rootPath = (Resolve-Path -LiteralPath $root).Path
$tempDir = Join-Path $rootPath "tmp"
$releases = Join-Path $tempDir "frontend-releases"
$pointer = Join-Path $releases "previous.txt"

function Assert-FrontendPath([string]$Path, [string]$Relative) {
    $expected = [IO.Path]::GetFullPath((Join-Path $rootPath $Relative))
    if ([IO.Path]::GetFullPath($Path) -ne $expected -or -not $expected.StartsWith(($rootPath + [IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)) {
        throw "Unexpected frontend path: $Path"
    }
    if (Test-Path -LiteralPath $Path) {
        $item = Get-Item -LiteralPath $Path -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or (Resolve-Path -LiteralPath $Path).Path -ne $expected) {
            throw "Refusing to use linked deployment path: $Path"
        }
    }
}

function Get-FrontendManifest([string]$Directory) {
    foreach ($name in @("index.html", "favicon.svg", "assets")) {
        if (-not (Test-Path -LiteralPath (Join-Path $Directory $name))) { throw "Missing $name in $Directory" }
    }
    foreach ($item in (Get-ChildItem -LiteralPath $Directory -Force | Sort-Object Name)) {
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.Name -notin @("assets", "index.html", "favicon.svg")) {
            throw "Unexpected entry in static release: $($item.Name)"
        }
        if ($item.Name -eq "assets") {
            if (-not $item.PSIsContainer) { throw "Missing assets directory" }
            foreach ($file in (Get-ChildItem -LiteralPath $item.FullName -Force | Sort-Object Name)) {
                if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Unexpected asset: $file" }
                "$($file.Name) $((Get-FileHash -LiteralPath $file.FullName).Hash)"
            }
        } else {
            "$($item.Name) $((Get-FileHash -LiteralPath $item.FullName).Hash)"
        }
    }
}

Assert-FrontendPath $targetDir "dashboard"
Assert-FrontendPath $tempDir "tmp"
Assert-FrontendPath $releases "tmp/frontend-releases"
New-Item -ItemType Directory -Force -Path $releases | Out-Null
$lock = [IO.File]::Open((Join-Path $releases 'publish.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    Assert-FrontendPath $pointer "tmp/frontend-releases/previous.txt"
    if ($Rollback) {
        $id = (Get-Content -LiteralPath $pointer -Raw).Trim()
        if ($id -notmatch '^[0-9a-f]{32}$') { throw "Invalid previous release id." }
        $old = Join-Path $releases $id
        Assert-FrontendPath $old "tmp/frontend-releases/$id"
        $source = Join-Path $old "dashboard"
        Assert-FrontendPath $source "tmp/frontend-releases/$id/dashboard"
        $manifest = Get-Content -LiteralPath (Join-Path $old "manifest.txt")
        if (Compare-Object $manifest @(Get-FrontendManifest $source)) { throw "Backup was modified. Refusing rollback." }
    } else {
        Assert-FrontendPath $frontendDir "frontend"
        if (-not (Test-Path -LiteralPath $distDir -PathType Container)) { throw "frontend/dist does not exist. Run npm run build first." }
        Assert-FrontendPath $distDir "frontend/dist"
        $source = $distDir
        $manifest = @(Get-FrontendManifest $source)
        node (Join-Path $PSScriptRoot 'regression_frontend_interfaces.mjs')
        if ($LASTEXITCODE -ne 0) { throw "Dual frontend check failed. Deployment was not changed." }
        node (Join-Path $PSScriptRoot 'regression_frontend_bundle_budget.mjs') | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Bundle budget check failed. Deployment was not changed." }
    }

    $previous = $null
    $hasPrevious = Test-Path -LiteralPath $targetDir -PathType Container
    if ($hasPrevious -and @(Get-ChildItem -LiteralPath $targetDir -Force).Count) {
        $previous = @(Get-FrontendManifest $targetDir)
        if (-not (Compare-Object $previous $manifest)) {
            Write-Host "Frontend already matches the requested release."
            return
        }
    }
    $releaseId = [Guid]::NewGuid().ToString("N")
    $release = Join-Path $releases $releaseId
    New-Item -ItemType Directory -Path $release | Out-Null
    $stage = Join-Path $release "staged"
    $backup = Join-Path $release "dashboard"
    $relative = "tmp/frontend-releases/$releaseId"
    Assert-FrontendPath $release $relative
    Assert-FrontendPath $backup "$relative/dashboard"
    Copy-Item -LiteralPath $source -Destination $stage -Recurse
    Assert-FrontendPath $stage "$relative/staged"
    if (Compare-Object $manifest @(Get-FrontendManifest $stage)) { throw "Staged release does not match source." }
    if ($previous) { Set-Content -LiteralPath (Join-Path $release "manifest.txt") -Value $previous -Encoding UTF8 }
    Assert-FrontendPath $targetDir "dashboard"
    if ($hasPrevious) { Move-Item -LiteralPath $targetDir -Destination $backup }
    try {
        Move-Item -LiteralPath $stage -Destination $targetDir
        if ($previous) {
            $nextPointer = Join-Path $release "pointer.txt"
            [IO.File]::WriteAllText($nextPointer, $releaseId)
            if (Test-Path -LiteralPath $pointer) { [IO.File]::Replace($nextPointer, $pointer, (Join-Path $release "old-pointer.txt")) }
            else { [IO.File]::Move($nextPointer, $pointer) }
        }
    } catch {
        if ((Test-Path -LiteralPath $targetDir) -and -not (Test-Path -LiteralPath $stage)) {
            Assert-FrontendPath $targetDir "dashboard"
            Move-Item -LiteralPath $targetDir -Destination $stage
        }
        if ($hasPrevious) { Move-Item -LiteralPath $backup -Destination $targetDir }
        throw
    }
    Write-Host "Frontend published to dashboard/. Receipt: $releaseId"
} finally {
    $lock.Dispose()
}

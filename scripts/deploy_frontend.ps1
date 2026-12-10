param(
    [switch]$SkipBuild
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

if (-not $SkipBuild) {
    Push-Location -LiteralPath $frontendDir
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) {
            throw "Frontend build failed with exit code $LASTEXITCODE. Deployment was not changed."
        }
    } finally {
        Pop-Location
    }
}

if (-not (Test-Path -LiteralPath $distDir -PathType Container)) {
    throw "frontend/dist does not exist. Run npm run build first."
}
Assert-PhysicalPath $distDir

$rootPath = [System.IO.Path]::GetFullPath($root).TrimEnd('\', '/')
$targetPath = [System.IO.Path]::GetFullPath($targetDir).TrimEnd('\', '/')
$expectedTargetPath = [System.IO.Path]::GetFullPath(
    (Join-Path $rootPath "dashboard")
).TrimEnd('\', '/')
if (-not [System.String]::Equals(
    $targetPath,
    $expectedTargetPath,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw "Refusing to clean unexpected deployment target: $targetPath"
}

if (Test-Path -LiteralPath $targetDir) {
    Assert-PhysicalPath $targetDir
    Remove-Item -LiteralPath $targetDir -Recurse -Force
}

New-Item -ItemType Directory -Force $targetDir | Out-Null
foreach ($entry in Get-ChildItem -LiteralPath $distDir -Force) {
    Copy-Item -LiteralPath $entry.FullName -Destination $targetDir -Recurse -Force
}

Write-Host "Frontend deployed to dashboard/."

param(
    [string]$Python = $env:BI_PYTHON,
    [ValidateSet("readonly","code","frontend","visual","full")]
    [string]$Scope = "full",
    [switch]$PrepareOnly,
    [switch]$DualUi,
    [switch]$Keep
)

$ErrorActionPreference = "Stop"
if (-not $Python) {
    $bundled = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    $Python = if (Test-Path -LiteralPath $bundled -PathType Leaf) { $bundled } else { "python" }
}
$options = @('--scope', $Scope)
if ($PrepareOnly) { $options += "--prepare-only" }
if ($DualUi) { $options += "--dual-ui" }
if ($Keep) { $options += "--keep" }
& $Python -I -X utf8 -B (Join-Path $PSScriptRoot "isolated_regression.py") @options
if ($LASTEXITCODE -ne 0) {
    throw "Isolated regression failed. See the log path above."
}

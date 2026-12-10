param(
    [ValidateSet("auto", "docs", "readonly", "code", "frontend", "risky", "visual", "full")]
    [string]$Scope = "auto",
    [string]$Python = $env:BI_PYTHON,
    [string]$Url = $env:UI_AUDIT_URL,
    [switch]$PlanOnly,
    [switch]$SkipDeployRestart,
    [switch]$SkipVisual
)

$ErrorActionPreference = "Stop"
$runtimeSetup = Join-Path $PSScriptRoot "lib\initialize_check_runtime.ps1"
if ($PSVersionTable.PSVersion.Major -lt 6) {
    $runtimeSetup = [System.Management.Automation.WildcardPattern]::Escape($runtimeSetup)
}
. $runtimeSetup

$Python = & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "lib\resolve_check_python.ps1")) -Python $Python

function Get-ChangedPaths {
    try {
        # Report both endpoints of a rename independently for scope selection.
        $raw = git status --porcelain=v1 -z --no-renames --untracked-files=all 2>$null
        if ($LASTEXITCODE -ne 0) {
            return @()
        }
    } catch {
        return @()
    }

    foreach ($entry in (($raw -join "`n") -split "`0")) {
        if ($entry) { $entry.Substring(3) }
    }
}

function Resolve-AutoScope {
    param([string[]]$Paths)

    if (-not $Paths -or $Paths.Count -eq 0) {
        return "docs"
    }

    $hasRisky = $false
    $hasVisual = $false
    $hasFrontend = $false
    $hasCode = $false
    $hasDocs = $false
    foreach ($path in $Paths) {
        # Human-facing instructions are not WebAgent runtime assets.
        if ($path -match "(^|/)AGENTS\.md$|^docs/.*\.md$|^[^/]+\.md$|^\.agents/skills/[^/]+/(SKILL\.md|references/.*\.md|agents/openai\.yaml)$") {
            $hasDocs = $true
            continue
        }
        if ($path -match "^(bi_cli\.py|dashboard_server\.py|frontend/src/api\.ts|frontend/src/types\.ts)$") {
            $hasRisky = $true
        }
        if ($path -match "^(scripts/.*(import|connector|relationship|agent|config|regression|quality|release|backup|restore|verify).*|\.agents/skills/.*)$") {
            $hasRisky = $true
        }
        if ($path -match "^(frontend/src/styles\.css|frontend/src/theme.*|frontend/src/.*\.css|frontend/src/App\.tsx|scripts/visual-check.*|scripts/regression_.*theme.*|scripts/audit_hardcoded_colors\.mjs)$") {
            $hasVisual = $true
        }
        if ($path -match "^(frontend/|dashboard/)") {
            $hasFrontend = $true
        }
        if ($path -match "\.(py|mjs|js|ps1|ts|tsx)$") {
            $hasCode = $true
        }
    }

    if ($hasRisky -and ($hasFrontend -or $hasVisual)) {
        return "full"
    }
    if ($hasRisky) {
        return "risky"
    }
    if ($hasVisual) {
        return "visual"
    }
    if ($hasFrontend) {
        return "frontend"
    }
    if ($hasCode) {
        return "code"
    }
    if ($hasDocs) {
        return "docs"
    }
    return "readonly"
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

$changedPaths = Get-ChangedPaths
$effectiveScope = if ($Scope -eq "auto") { Resolve-AutoScope -Paths $changedPaths } else { $Scope }
$durableOwnerPath = "^(dashboard_schema|product_hardening|source_lifecycle|import_dashboard_data|import_job_(runtime|schema)|operation_(runtime|worker)|" +
    "storage_(engine|migration)|workspace_(database|registry|control_store|snapshot(_artifacts|_lifecycle)?|recovery)|web_agent/(runs|sessions))\.py$"
$hasDurableOwnerChange = $Scope -eq "auto" -and ($changedPaths -match $durableOwnerPath)
if ($hasDurableOwnerChange -and $effectiveScope -eq "code") {
    $effectiveScope = "risky"
}
# Keep the selected frontend or visual plan and add only the synthetic checks.
$runFixedRegression = $effectiveScope -eq "risky" -or ($hasDurableOwnerChange -and $effectiveScope -in @("frontend", "visual"))
$targetUrl = if ($Url) { $Url } else { "http://localhost:8765/" }

$steps = @()
function Add-Step {
    param(
        [string]$Label,
        [string]$Command,
        [scriptblock]$Run
    )
    $script:steps += [pscustomobject]@{
        Label = $Label
        Command = $Command
        Run = $Run
    }
}

if ($effectiveScope -eq "docs") {
    Add-Step "Documentation references" "node scripts/regression_documented_script_references.mjs --python `"$Python`"" {
        Invoke-External "Documentation references" { node scripts/regression_documented_script_references.mjs --python $Python | Out-Host }
    }
    Add-Step "Diff whitespace" "git diff --check" {
        Invoke-External "Diff whitespace" { git diff --check }
    }
}

if ($effectiveScope -eq "readonly") {
    Add-Step "Status summary" "$Python bi_cli.py --json status" {
        Invoke-External "Status summary" { & $Python bi_cli.py --json status | Out-Host }
    }
    Add-Step "Config validation" "$Python bi_cli.py --json validate-config" {
        Invoke-External "Config validation" { & $Python bi_cli.py --json validate-config | Out-Host }
    }
}

if ($effectiveScope -eq "code") {
    Add-Step "Python syntax" "$Python scripts/regression_python_script_syntax.py dashboard_server.py bi_cli.py" {
        Invoke-External "Python syntax" { & $Python scripts/regression_python_script_syntax.py dashboard_server.py bi_cli.py }
    }
}

if ($runFixedRegression) {
    Add-Step "Full fixed regression suite" "powershell -ExecutionPolicy Bypass -File .\scripts\run_regression_checks.ps1" {
        $stepParameters = @{}
        if ($Python) {
            $stepParameters.Python = $Python
        }
        Invoke-External "Full fixed regression suite" { & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_regression_checks.ps1")) @stepParameters }
    }
}

if ($effectiveScope -in @("frontend", "visual")) {
    # The synthetic suite already builds the same frontend/dist.
    if (-not $runFixedRegression) {
        Add-Step "Frontend build" "cd frontend; npm run build" {
            Push-Location -LiteralPath (Join-Path $root "frontend")
            try {
                Invoke-External "Frontend build" { npm run build }
            } finally {
                Pop-Location
            }
        }
    }
    $deployCommand = Get-WindowsPowerShellCheckCommand (Join-Path $PSScriptRoot "deploy_frontend.ps1") -SkipBuild
    Add-Step "Deploy built frontend" ("powershell -ExecutionPolicy Bypass -Command '{0}'" -f $deployCommand.Replace("'", "''")) {
        Invoke-External "Deploy built frontend" { powershell -ExecutionPolicy Bypass -Command $deployCommand }
    }
}

if ($effectiveScope -in @("code", "frontend")) {
    Add-Step "Synthetic config validation" "$Python -m scripts.lib.regression_fixtures validate-config" {
        Invoke-External "Synthetic config validation" { & $Python -m scripts.lib.regression_fixtures validate-config | Out-Host }
    }
}

if ($effectiveScope -eq "visual") {
    if (-not $SkipDeployRestart) {
        $restartCommand = Get-WindowsPowerShellCheckCommand (Join-Path $PSScriptRoot "restart_dashboard_server.ps1")
        Add-Step "Restart dashboard service" ("powershell -ExecutionPolicy Bypass -Command '{0}'" -f $restartCommand.Replace("'", "''")) {
            Invoke-External "Restart dashboard service" { powershell -ExecutionPolicy Bypass -Command $restartCommand }
        }
    }
    if (-not $SkipVisual) {
        Add-Step "Runtime initial theme" "node scripts\regression_runtime_initial_theme.mjs" {
            $oldUrl = $env:UI_AUDIT_URL
            try {
                $env:UI_AUDIT_URL = $targetUrl
                Invoke-External "Runtime initial theme" { node scripts\regression_runtime_initial_theme.mjs }
            } finally {
                if ($null -eq $oldUrl) {
                    Remove-Item Env:\UI_AUDIT_URL -ErrorAction SilentlyContinue
                } else {
                    $env:UI_AUDIT_URL = $oldUrl
                }
            }
        }
        Add-Step "Visual UI audit" "node scripts\visual-check.mjs" {
            $oldUrl = $env:UI_AUDIT_URL
            try {
                $env:UI_AUDIT_URL = $targetUrl
                Invoke-External "Visual UI audit" { node scripts\visual-check.mjs }
            } finally {
                if ($null -eq $oldUrl) {
                    Remove-Item Env:\UI_AUDIT_URL -ErrorAction SilentlyContinue
                } else {
                    $env:UI_AUDIT_URL = $oldUrl
                }
            }
        }
        Add-Step "Theme palette visual audit" "node scripts\visual-check-themes.mjs" {
            $oldUrl = $env:UI_AUDIT_URL
            try {
                $env:UI_AUDIT_URL = $targetUrl
                Invoke-External "Theme palette visual audit" { node scripts\visual-check-themes.mjs }
            } finally {
                if ($null -eq $oldUrl) {
                    Remove-Item Env:\UI_AUDIT_URL -ErrorAction SilentlyContinue
                } else {
                    $env:UI_AUDIT_URL = $oldUrl
                }
            }
        }
    }
}

if ($effectiveScope -eq "full") {
    Add-Step "Full handoff quality checks" "powershell -ExecutionPolicy Bypass -File .\scripts\run_quality_checks.ps1" {
        $stepParameters = @{}
        if ($Python) { $stepParameters.Python = $Python }
        if ($Url) { $stepParameters.Url = $Url }
        if ($SkipDeployRestart) { $stepParameters.SkipDeployRestart = $true }
        if ($SkipVisual) { $stepParameters.SkipVisual = $true }
        Invoke-External "Full handoff quality checks" { & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_quality_checks.ps1")) @stepParameters }
    }
}

Write-Host "Preflight scope: requested=$Scope effective=$effectiveScope changedPaths=$($changedPaths.Count)"
if ($changedPaths.Count -gt 0) {
    Write-Host "Changed paths considered:"
    foreach ($path in $changedPaths) {
        Write-Host "  - $path"
    }
}

for ($index = 0; $index -lt $steps.Count; $index += 1) {
    $step = $steps[$index]
    Write-Host "[preflight $($index + 1)/$($steps.Count)] $($step.Label)"
    Write-Host "  $($step.Command)"
    if (-not $PlanOnly) {
        & $step.Run
    }
}

if ($PlanOnly) {
    Write-Host "Preflight plan ready. Re-run without -PlanOnly to execute."
} else {
    Write-Host "Preflight checks passed."
}

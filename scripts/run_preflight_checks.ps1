param(
    [ValidateSet("auto", "docs", "readonly", "code", "frontend", "risky", "visual", "full")]
    [string]$Scope = "auto",
    [string]$Python = $env:BI_PYTHON,
    [string]$Url,
    [switch]$ShowPaths,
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
        if ($path -match "^(bi_cli\.py|cli_arguments\.py|config_validation\.py|system_status_service\.py|settings_registry\.py|settings_service\.py|bi_metadata\.py|dashboard_server\.py|scripts/initialize_workspace\.py|frontend/src/api\.ts|frontend/src/types\.ts)$") {
            $hasRisky = $true
        }
        if ($path -match "^(analysis_.*\.py|web_agent/.*|field_profiles\.py|grouped_import.*\.py|trade_.*\.py|apparel_.*\.py|business_.*\.py|workspace_.*\.py|storage_engine\.py|requirements/.*)$") {
            $hasRisky = $true
        }
        if ($path -match "^(field_.*|calculated_fields|relationship_.*|import_.*|source_lifecycle|semantic_.*|dashboard_templates|dashboard_schema|dashboard_save|dashboard_filters|dashboard_pages|dashboard_widget_config|local_http|talent_sync_service|browser_runtime|douyin_bridge|product_hardening|decision_review)\.py$") {
            $hasRisky = $true
        }
        if ($path -match "^(operation_.*|storage_migration|runtime_dependencies|table_query_tools|query_admission|query_cache|formula_engine|view_edits|tabular_file_utils|multipart_stream|connector_sync|equivalence_templates)\.py$") {
            $hasRisky = $true
        }
        if ($path -match "^(scripts/.*(import|connector|relationship|agent|config|regression|quality|release|backup|restore|verify|deploy|preflight|restart|build_frontend|fixture_url).*|\.agents/skills/.*)$") {
            $hasRisky = $true
        }
        if ($path -match "^(frontend/src/styles\.css|frontend/src/theme.*|frontend/src/.*\.css|frontend/src/App\.tsx|frontend/src/useDashboardWidgetActions\.ts|scripts/visual-check.*|scripts/check_dual_ui\.py|scripts/accessibility-keyboard-check\.mjs|scripts/regression_.*theme.*|scripts/audit_hardcoded_colors\.mjs)$") {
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

$changedPaths = @(Get-ChangedPaths)
$effectiveScope = if ($Scope -eq "auto") { Resolve-AutoScope -Paths $changedPaths } else { $Scope }
if ($Url) { throw "Preflight only runs isolated fixtures. Use the explicit synthetic runtime checks for a specific URL." }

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
    Add-Step "Documentation references" "node scripts/regression_documented_script_references.mjs" {
        $oldAbcdPython = $env:ABCD_PYTHON
        try {
            $env:ABCD_PYTHON = $Python
            Invoke-External "Documentation references" { node scripts/regression_documented_script_references.mjs --python $Python | Out-Host }
        } finally {
            if ($null -eq $oldAbcdPython) {
                Remove-Item Env:\ABCD_PYTHON -ErrorAction SilentlyContinue
            } else {
                $env:ABCD_PYTHON = $oldAbcdPython
            }
        }
    }
    Add-Step "Diff whitespace" "git diff --check" {
        Invoke-External "Diff whitespace" { git diff --check }
    }
}

if ($effectiveScope -in @("readonly", "code", "frontend", "visual")) {
    $isolatedScope = if ($effectiveScope -eq "visual" -and $SkipVisual) { "frontend" } else { $effectiveScope }
    Add-Step "Isolated $isolatedScope checks" "scripts/run_isolated_regression.ps1 -Scope $isolatedScope" {
        $stepParameters = @{ Scope = $isolatedScope; Python = $Python }
        Invoke-External "Isolated checks" { & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_isolated_regression.ps1")) @stepParameters }
    }
}

if ($effectiveScope -eq "risky") {
    Add-Step "Full fixed regression suite" "powershell -ExecutionPolicy Bypass -File .\scripts\run_regression_checks.ps1" {
        $stepParameters = @{}
        if ($Python) {
            $stepParameters.Python = $Python
        }
        Invoke-External "Full fixed regression suite" { & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_regression_checks.ps1")) @stepParameters }
    }
}

if ($effectiveScope -eq "full") {
    Add-Step "Full handoff quality checks" "powershell -ExecutionPolicy Bypass -File .\scripts\run_quality_checks.ps1" {
        $stepParameters = @{}
        if ($Python) { $stepParameters.Python = $Python }
        $stepParameters.SkipDeployRestart = $true
        if ($SkipVisual) { $stepParameters.SkipVisual = $true }
        Invoke-External "Full handoff quality checks" { & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_quality_checks.ps1")) @stepParameters }
    }
}

Write-Host "Preflight scope: requested=$Scope effective=$effectiveScope changedPaths=$($changedPaths.Count)"
if (($ShowPaths -or $PlanOnly) -and $changedPaths.Count -gt 0) {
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

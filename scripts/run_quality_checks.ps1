param(
    [string]$Python = $env:BI_PYTHON,
    [string]$Url,
    [switch]$Synthetic,
    [switch]$Publish,
    [string]$Receipt,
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
if ($Publish -and ($SkipDeployRestart -or -not $Receipt -or $Synthetic -or $Url)) {
    throw "Publishing requires a reviewed full -Receipt and no synthetic runtime flags."
}
if ($Url -or $Synthetic) {
    if (-not $Synthetic -or $Url -notmatch '^http://127\.0\.0\.1:([1-6]\d{4})/?$' -or [int]$Matches[1] -gt 65535) {
        throw "Runtime tests require -Synthetic -Url http://127.0.0.1:<five-digit fixture port>"
    }
}
$targetUrl = $Url
$checkInterfaces = -not $SkipVisual
if (-not $Synthetic) { $SkipVisual = $true }
$visualSummaryPath = Join-Path $root "tmp\ui-audit\summary.json"
$visualOutputDir = Join-Path $root "tmp\ui-audit"
$themeVisualSummaryPath = Join-Path $root "tmp\ui-theme-audit\summary.json"
$themeVisualOutputDir = Join-Path $root "tmp\ui-theme-audit"

function Show-JsonSummary {
    param(
        [string]$Label,
        [string]$SummaryPath,
        [string]$OutputDir,
        [string[]]$Fields
    )

    if (-not (Test-Path $SummaryPath)) {
        return
    }

    try {
        $summary = Get-Content -LiteralPath $SummaryPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $parts = @()
        foreach ($field in $Fields) {
            $parts += "$field=$($summary.$field)"
        }
        Write-Host "$Label summary: $($parts -join ', '), summary=$SummaryPath"
        Write-Host "$Label screenshots: $OutputDir"
    } catch {
        Write-Host "$Label summary exists but could not be parsed: $SummaryPath"
        Write-Host "$Label summary parse error: $($_.Exception.Message)"
    }
}

Write-Host "[quality 1/9] Full regression checks"
$regressionParameters = @{ Python = $Python }
if ($Receipt) {
    # A single value emitted by an if-expression unrolls into a scalar before splatting.
    $receiptOptions = @("--verify-receipt", $Receipt)
    if ($checkInterfaces -or $Publish) { $receiptOptions += "--require-ui" }
    & $Python -I -X utf8 -B scripts/isolated_regression.py @receiptOptions
} else {
    $regressionParameters.DualUi = $checkInterfaces
    & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_regression_checks.ps1")) @regressionParameters
}
if ($LASTEXITCODE -ne 0) {
    throw "Full regression checks failed"
}

if ($Publish) {
    Write-Host "[quality 2/9] Deploy latest frontend build"
    # The regression build belongs to the disposable tree, never to this checkout.
    & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "build_frontend.ps1"))
    node scripts\regression_frontend_bundle_budget.mjs
    if ($LASTEXITCODE -ne 0) { throw "Deployment bundle budget failed" }
    & $Python -I -X utf8 -B scripts/isolated_regression.py --verify-receipt $Receipt --check-build
    if ($LASTEXITCODE -ne 0) { throw "Deployment blocked by source or bundle drift" }
    & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "deploy_frontend.ps1")) -SkipBuild
    if ($LASTEXITCODE -ne 0) {
        throw "Frontend deploy failed"
    }

    node scripts/regression_frontend_deploy_freshness.mjs
    if ($LASTEXITCODE -ne 0) { throw "Release freshness failed" }
    Write-Host "[quality 3/9] Restart dashboard service"
    & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "restart_dashboard_server.ps1")) -PythonPath $Python
    if ($LASTEXITCODE -ne 0) {
        throw "Dashboard service restart failed"
    }
    $entry = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/' -UseBasicParsing -TimeoutSec 15 -MaximumRedirection 0
    if ($entry.StatusCode -ne 200) { throw "Service health check failed" }
} else {
    Write-Host "[quality 2/9] Deploy/restart skipped"
    Write-Host "[quality 3/9] Dashboard service restart skipped"
}

if (-not $SkipVisual) {
    Write-Host "[quality 4/9] Deployed frontend freshness"
    node scripts\regression_frontend_deploy_freshness.mjs
    if ($LASTEXITCODE -ne 0) {
        throw "Deployed frontend does not match frontend/dist. Run scripts\deploy_frontend.ps1 before visual checks."
    }

    Write-Host "[quality 5/9] System status contract"
    $oldRequireHttpStatus = $env:BI_REQUIRE_HTTP_STATUS_CONTRACT
    try {
        $env:BI_REQUIRE_HTTP_STATUS_CONTRACT = "1"
        & $Python scripts\regression_system_status_contract.py --live-base-url $targetUrl
        if ($LASTEXITCODE -ne 0) {
            throw "System status contract regression failed"
        }
    } finally {
        if ($null -eq $oldRequireHttpStatus) {
            Remove-Item Env:\BI_REQUIRE_HTTP_STATUS_CONTRACT -ErrorAction SilentlyContinue
        } else {
            $env:BI_REQUIRE_HTTP_STATUS_CONTRACT = $oldRequireHttpStatus
        }
    }

    Write-Host "[quality 6/9] Runtime initial theme: $targetUrl"
    $oldUiAuditUrl = $env:UI_AUDIT_URL
    try {
        $env:UI_AUDIT_URL = $targetUrl
        node scripts\regression_runtime_initial_theme.mjs
        if ($LASTEXITCODE -ne 0) {
            throw "Runtime initial theme regression failed for $targetUrl"
        }

        Write-Host "[quality 7/9] Runtime theme preference roundtrip: $targetUrl"
        node scripts\regression_runtime_theme_preference_roundtrip.mjs
        if ($LASTEXITCODE -ne 0) {
            throw "Runtime theme preference roundtrip regression failed for $targetUrl"
        }

        Write-Host "[quality 8/9] Visual UI audit: $targetUrl"
        node scripts\visual-check.mjs
        if ($LASTEXITCODE -ne 0) {
            throw "Visual UI audit failed. See $visualSummaryPath and screenshots in $visualOutputDir"
        }

        Write-Host "[quality 9/9] Theme palette visual audit: $targetUrl"
        node scripts\visual-check-themes.mjs
        if ($LASTEXITCODE -ne 0) {
            throw "Theme palette visual audit failed. See $themeVisualSummaryPath and screenshots in $themeVisualOutputDir"
        }
    } finally {
        if ($null -eq $oldUiAuditUrl) {
            Remove-Item Env:\UI_AUDIT_URL -ErrorAction SilentlyContinue
        } else {
            $env:UI_AUDIT_URL = $oldUiAuditUrl
        }
    }
} else {
    Write-Host "[quality 4/9] Deployed frontend freshness skipped"
    Write-Host "[quality 5/9] System status contract skipped"
    Write-Host "[quality 6/9] Runtime initial theme skipped"
    Write-Host "[quality 7/9] Runtime theme preference roundtrip skipped"
    Write-Host "[quality 8/9] Visual UI audit skipped"
    Write-Host "[quality 9/9] Theme palette visual audit skipped"
}

if (-not $SkipVisual) {
    Show-JsonSummary -Label "Visual" -SummaryPath $visualSummaryPath -OutputDir $visualOutputDir -Fields @("ok", "issueCount")
    Show-JsonSummary -Label "Theme visual" -SummaryPath $themeVisualSummaryPath -OutputDir $themeVisualOutputDir -Fields @("ok", "themeCount", "viewportCount", "checkCount", "issueCount")
}

Write-Host "Quality checks passed."

param(
    [string]$Python = $env:BI_PYTHON,
    [string]$Url,
    [switch]$Publish,
    [string]$Receipt,
    [switch]$AllowRestoreDrill,
    [switch]$SkipRestart,
    [switch]$SkipRestoreDrill,
    [switch]$SkipGitCleanCheck,
    [switch]$SkipVisual
)

$ErrorActionPreference = "Stop"
$runtimeSetup = Join-Path $PSScriptRoot "lib\initialize_check_runtime.ps1"
if ($PSVersionTable.PSVersion.Major -lt 6) {
    $runtimeSetup = [System.Management.Automation.WildcardPattern]::Escape($runtimeSetup)
}
. $runtimeSetup

$Python = & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "lib\resolve_check_python.ps1")) -Python $Python

if (-not $Publish -or -not $Receipt) {
    throw "This command publishes a release. Use run_preflight_checks.ps1 for local tests. A release requires -Publish -Receipt."
}
if (-not $SkipRestoreDrill -and -not $AllowRestoreDrill) { throw "Request separate restore drill approval or pass -SkipRestoreDrill" }
if ($Url -and $Url -notin @("http://localhost:8765/", "http://127.0.0.1:8765/")) { throw "Only the local release target is supported" }
$targetUrl = if ($Url) { $Url } else { "http://localhost:8765/" }
& $Python -I -X utf8 -B scripts/isolated_regression.py --verify-receipt $Receipt --require-ui
if ($LASTEXITCODE -ne 0) { throw "Stale or invalid receipt" }

if ($SkipRestart -and -not $SkipRestoreDrill) {
    throw "The full workspace restore drill requires a bounded stop/restart window. Pass -SkipRestoreDrill together with -SkipRestart."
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

. (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "lib\port_listeners.ps1"))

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

if (-not $SkipGitCleanCheck) {
    Add-Step "Git worktree should be clean" "git status --short" {
        $status = git status --short
        if ($LASTEXITCODE -ne 0) {
            throw "git status failed"
        }
        if ($status) {
            $status | Out-Host
            throw "Git worktree is not clean. Commit or stash changes before release check, or pass -SkipGitCleanCheck for local development runs."
        }
    }
}

Add-Step "Project hygiene" "node scripts\regression_project_hygiene.mjs --python `"$Python`"" {
    Invoke-External "Project hygiene" { node scripts\regression_project_hygiene.mjs --python $Python }
}

Add-Step "Documented script references" "node scripts\regression_documented_script_references.mjs --require-git-snapshot --python `"$Python`"" {
    Invoke-External "Documented script references" { node scripts\regression_documented_script_references.mjs --require-git-snapshot --python $Python }
}

$syntaxCommand = Get-WindowsPowerShellCheckCommand (Join-Path $root "scripts\regression_powershell_script_syntax.ps1")
Add-Step "PowerShell script syntax" ("powershell -ExecutionPolicy Bypass -Command '{0}'" -f $syntaxCommand.Replace("'", "''")) {
    Invoke-External "PowerShell script syntax" { powershell -ExecutionPolicy Bypass -Command $syntaxCommand }
}

Add-Step "Frontend build" "scripts/build_frontend.ps1" {
    & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "build_frontend.ps1"))
}

$deployCommand = Get-WindowsPowerShellCheckCommand (Join-Path $PSScriptRoot "deploy_frontend.ps1") -SkipBuild
Add-Step "Deploy frontend build" ("powershell -ExecutionPolicy Bypass -Command '{0}'" -f $deployCommand.Replace("'", "''")) {
    Invoke-External "Verify tested build" { & $Python -I -B scripts/isolated_regression.py --verify-receipt $Receipt --check-build }
    Invoke-External "Deploy frontend build" { powershell -ExecutionPolicy Bypass -Command $deployCommand }
}

# CLI status, validate-config, keyboard and theme checks are covered by the
# verified isolated run. Do not rerun business queries on the live instance.

$restartScript = Get-WindowsPowerShellCheckCommand (Join-Path $PSScriptRoot "restart_dashboard_server.ps1")
$verifyBackupScript = Get-WindowsPowerShellCheckCommand (Join-Path $PSScriptRoot "verify_local_backup.ps1")
$pythonArgument = "'{0}'" -f $Python.Replace("'", "''")
# Windows PowerShell -Command otherwise normalizes an explicit nonzero script exit to 1.
$preserveExit = 'if ($?) { exit 0 }; if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1'
$stopCommand = "$restartScript -StopOnly; $preserveExit"
$restartCommand = "$restartScript -PythonPath $pythonArgument; $preserveExit"
$verifyBackupCommand = "$verifyBackupScript -Python $pythonArgument; $preserveExit"

if (-not $SkipRestoreDrill) {
    Add-Step "Full workspace backup restore drill" "stop 8765; verify_local_backup.ps1; restart 8765" {
        try {
            Invoke-External "Stop dashboard service for backup" {
                powershell -ExecutionPolicy Bypass -Command $stopCommand | Out-Host
            }
            Invoke-External "Full workspace backup restore drill" {
                powershell -ExecutionPolicy Bypass -Command $verifyBackupCommand | Out-Host
            }
        } finally {
            Invoke-External "Restart dashboard service after backup drill" {
                powershell -ExecutionPolicy Bypass -Command $restartCommand | Out-Host
            }
        }
    }
}

if (-not $SkipRestart) {
    if ($SkipRestoreDrill) {
        Add-Step "Restart dashboard service" ("powershell -ExecutionPolicy Bypass -Command '{0}'" -f $restartCommand.Replace("'", "''")) {
            Invoke-External "Restart dashboard service" { powershell -ExecutionPolicy Bypass -Command $restartCommand | Out-Host }
        }
    }

    Add-Step "Single 8765 listener" "netstat -ano | findstr :8765" {
        $pids = @(Get-PortListenerPids -ListenPort 8765)
        if ($pids.Count -ne 1) {
            throw "Expected exactly one listener on port 8765, found $($pids.Count): $($pids -join ', ')"
        }
        Write-Host "Port 8765 listener PID: $($pids[0])"
    }

    Add-Step "HTTP health" "Invoke-WebRequest $targetUrl" {
        $response = Invoke-WebRequest -Uri $targetUrl -UseBasicParsing -TimeoutSec 8 -DisableKeepAlive
        if ($response.StatusCode -ne 200) {
            throw "HTTP health failed: $targetUrl returned $($response.StatusCode)"
        }
        Write-Host "HTTP health ok: $targetUrl"

        Add-Type -AssemblyName System.Net.Http
        $legacyHandler = New-Object System.Net.Http.HttpClientHandler
        $legacyHandler.AllowAutoRedirect = $false
        $legacyClient = New-Object System.Net.Http.HttpClient($legacyHandler)
        $legacyClient.Timeout = [TimeSpan]::FromSeconds(8)
        try {
            foreach ($legacyPath in @("/next", "/next/", "/next/index.html")) {
                $legacyUrl = "$($targetUrl.TrimEnd('/'))$legacyPath"
                $legacyResponse = $null
                try {
                    $legacyResponse = $legacyClient.GetAsync(
                        $legacyUrl,
                        [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead
                    ).GetAwaiter().GetResult()
                    if ([int]$legacyResponse.StatusCode -ne 404) {
                        throw "Removed legacy URL must return 404: $legacyUrl returned $([int]$legacyResponse.StatusCode)"
                    }
                    if ($null -ne $legacyResponse.Headers.Location) {
                        throw "Removed legacy URL must not redirect: $legacyUrl points to $($legacyResponse.Headers.Location)"
                    }
                    Write-Host "HTTP removed legacy URL ok: $legacyUrl -> 404"
                } finally {
                    if ($null -ne $legacyResponse) { $legacyResponse.Dispose() }
                }
            }
        } finally {
            $legacyClient.Dispose()
            $legacyHandler.Dispose()
        }
    }

    Add-Step "Large-data smoke benchmark" "$Python scripts\benchmark_large_data.py --sizes 100000" {
        Invoke-External "Large-data smoke benchmark" { & $Python scripts\benchmark_large_data.py --sizes 100000 }
    }
}

if ($SkipVisual) { Write-Host "No live UI checks. A dual-interface regression receipt is still required." }

Write-Host "Release check target URL: $targetUrl"
for ($index = 0; $index -lt $steps.Count; $index += 1) {
    $step = $steps[$index]
    Write-Host "[release $($index + 1)/$($steps.Count)] $($step.Label)"
    Write-Host "  $($step.Command)"
    & $step.Run
}

[pscustomobject]@{
    ok = $true
    checkedAt = (Get-Date).ToString("o")
    targetUrl = $targetUrl
    stepCount = $steps.Count
    gitCommit = (git rev-parse HEAD).Trim()
} | ConvertTo-Json -Compress

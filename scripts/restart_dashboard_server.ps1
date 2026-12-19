param(
    [int]$Port = 8765,
    [string]$HostAddress = "127.0.0.1",
    [string]$PythonPath = "",
    [switch]$SkipHttpCheck,
    [switch]$StopOnly
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot

if ($HostAddress.ToLowerInvariant() -notin @("127.0.0.1", "localhost")) {
    throw "ABCD only supports local 127.0.0.1/localhost binding. Use an authenticated reverse proxy or VPN for remote access."
}

if (-not $StopOnly) {
    if (-not $PythonPath) {
        $resolver = Join-Path $PSScriptRoot "lib\resolve_check_python.ps1"
        if ($PSVersionTable.PSVersion.Major -lt 6) {
            $resolver = [System.Management.Automation.WildcardPattern]::Escape($resolver)
        }
        $PythonPath = & $resolver -Python $env:PYTHON
    }
    $probePythonPath = $PythonPath
    $launchPythonPath = $PythonPath
    if ($PythonPath -match '^[A-Za-z]:[\\/]' -and [System.Management.Automation.WildcardPattern]::ContainsWildcardCharacters($PythonPath)) {
        if ($PSVersionTable.PSVersion.Major -lt 6) {
            $probePythonPath = [System.Management.Automation.WildcardPattern]::Escape($PythonPath)
        }
        $launchPythonPath = '"{0}"' -f $PythonPath
    }
    & $probePythonPath (Join-Path $ProjectRoot "runtime_dependencies.py") | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw "ABCD runtime dependencies are unavailable. Run .\scripts\bootstrap_runtime_dependencies.ps1 with the same Python interpreter, then retry."
    }
}

$portListenerScript = Join-Path $PSScriptRoot "lib\port_listeners.ps1"
if ($PSVersionTable.PSVersion.Major -lt 6) {
    $portListenerScript = [System.Management.Automation.WildcardPattern]::Escape($portListenerScript)
}
. $portListenerScript

$dashboardScript = Join-Path $ProjectRoot "dashboard_server.py"
function Get-VerifiedDashboardProcess {
    param([int]$ListenerId)

    # Hold the original handle through Stop-Process so PID reuse cannot redirect it.
    $process = Get-Process -Id $ListenerId -ErrorAction Stop
    if (-not $process.Handle -or $process.HasExited) {
        throw "Cannot verify the process handle for PID $ListenerId."
    }
    $owner = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ListenerId" -ErrorAction Stop
    # Match the Python script argument itself, never an arbitrary substring in
    # another program's arguments. Relative paths do not prove project identity.
    $pattern = '^\s*(?:"[^"]+"|[^\s"]+)\s+(?:(?:-B|-u|-I|-E|-s|-O{1,2}|-X\s+utf8)\s+)*(?:"(?<script>[^"]+)"|(?<script>[^\s"]+))(?:\s|$)'
    if (-not $owner -or $owner.ProcessId -ne $ListenerId -or
        $owner.Name -notmatch '^pythonw?(?:\d+(?:\.\d+)?)?\.exe$' -or
        $owner.CommandLine -notmatch $pattern -or
        $Matches.script.Replace('/', '\') -ne $dashboardScript -or $process.HasExited) {
        throw "Refusing to stop PID $ListenerId. Its script is not verifiably this checkout's dashboard_server.py."
    }
    return $process
}

function Assert-DashboardIdle {
    param([int]$ListenerId)

    $probe = Invoke-WebRequest -Method Head -Uri "http://127.0.0.1:$Port/" -UseBasicParsing -DisableKeepAlive -TimeoutSec 5 -MaximumRedirection 0 -Headers @{"X-ABCD-Restart-Probe" = "1"}
    if ($probe.StatusCode -ne 200) { throw "Cannot check dashboard activity on port $Port." }
    $state = $probe.Headers["X-ABCD-Restart-State"] -join ''
    if ($state -eq "idle") { return }
    if ($state) { throw "Dashboard is busy or returned an unknown restart state. Retry after active tasks finish." }

    # A server started before the restart probe was added has no activity header.
    $active = netstat -ano | Select-String "^\s*TCP\s+\S+:$Port\s+\S+\s+ESTABLISHED\s+$ListenerId\s*$"
    if ($LASTEXITCODE -ne 0 -or $active) { throw "Cannot confirm the legacy dashboard is idle. Close active connections and retry." }
    Write-Warning "Legacy dashboard lacks a task probe. No established connections were found, but background work cannot be verified."
}

$existingPids = @(Get-PortListenerPids -ListenPort $Port)
$verified = @(foreach ($pidValue in $existingPids) {
    Get-VerifiedDashboardProcess -ListenerId $pidValue
})
if ($verified.Count -gt 1) {
    throw "Multiple listeners on port $Port. Cannot verify each server's activity independently."
}
if ($verified.Count -eq 1) {
    $listener = $verified[0]
    Assert-DashboardIdle -ListenerId $listener.Id
    $current = @(Get-PortListenerPids -ListenPort $Port)
    if ($current.Count -ne 1 -or $current[0] -ne $listener.Id -or $listener.HasExited) {
        throw "Listener changed during the restart check. No process stopped."
    }
    try { Stop-Process -InputObject $listener -Force -ErrorAction Stop }
    finally { $listener.Dispose() }
}

Start-Sleep -Milliseconds 800

$remainingPids = @(Get-PortListenerPids -ListenPort $Port)
if ($remainingPids.Count -ne 0) {
    throw "Expected port $Port to be stopped, found listeners: $($remainingPids -join ', ')"
}

if ($StopOnly) {
    [pscustomobject]@{
        port = $Port
        hostAddress = $HostAddress
        stopped = $true
        stoppedProcessIds = $existingPids
    } | ConvertTo-Json -Compress
    return
}

$process = Start-Process `
    -FilePath $launchPythonPath `
    -ArgumentList @("`"$dashboardScript`"", "--host", $HostAddress, "--port", "$Port") `
    -WorkingDirectory ([System.Management.Automation.WildcardPattern]::Escape($ProjectRoot)) `
    -WindowStyle Hidden `
    -PassThru

$listenerPids = @()
for ($attempt = 0; $attempt -lt 12; $attempt++) {
    Start-Sleep -Milliseconds 500
    $listenerPids = @(Get-PortListenerPids -ListenPort $Port)
    if ($listenerPids.Count -eq 1) {
        break
    }
}

if ($listenerPids.Count -ne 1) {
    throw "Expected exactly one listener on port $Port, found $($listenerPids.Count): $($listenerPids -join ', '). Started process id: $($process.Id)"
}

$listenerPid = $listenerPids[0]
if ($listenerPid -ne $process.Id) {
    # The Windows virtual environment launcher can leave the socket with its direct child.
    $listenerProcess = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $listenerPid"
    if ($listenerProcess.ParentProcessId -ne $process.Id) {
        throw "Listener PID $listenerPid on port $Port is not the dashboard process started by PID $($process.Id)."
    }
}
if ($process.HasExited) {
    throw "Dashboard process $($process.Id) exited before its listener on port $Port was confirmed."
}

$health = "skipped"
if (-not $SkipHttpCheck) {
    $healthUrl = "http://localhost:$Port/"
    $response = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 5 -DisableKeepAlive
    if ($response.StatusCode -ne 200) {
        throw "Health check failed: $healthUrl returned $($response.StatusCode)"
    }
    $health = "ok"
}

[pscustomobject]@{
    port = $Port
    hostAddress = $HostAddress
    pid = $listenerPid
    startedProcessId = $process.Id
    health = $health
    url = "http://localhost:$Port/"
} | ConvertTo-Json -Compress

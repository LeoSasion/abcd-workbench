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
$existingPids = @(Get-PortListenerPids -ListenPort $Port)
if ($existingPids.Count -gt 0) {
    $existingProcesses = @(Get-Process -Id $existingPids -ErrorAction Stop)
    try {
        foreach ($existingProcess in $existingProcesses) {
            # Hold the process handle through validation and stopping so Windows cannot reuse its PID.
            $null = $existingProcess.Handle
            $definition = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $($existingProcess.Id)"
            $scriptArgument = $null
            if ($definition.Name -in @('python.exe', 'python3.exe', 'pythonw.exe') -and
                $definition.CommandLine -match '^(?:"[^"]+"|[^\s"]+)\s+(?:-u\s+)?(?:"(?<quoted>[^"]+)"|(?<bare>[^\s"]+))(?:\s|$)') {
                $scriptArgument = if ($Matches['quoted']) { $Matches['quoted'] } else { $Matches['bare'] }
            }
            if ($scriptArgument -ne $dashboardScript -or $existingProcess.HasExited) {
                throw "Cannot confirm listener PID $($existingProcess.Id) on port $Port belongs to this dashboard checkout."
            }
        }
        $confirmedPids = @(Get-PortListenerPids -ListenPort $Port)
        if (($confirmedPids -join ',') -ne ($existingPids -join ',')) {
            throw "Listeners on port $Port changed during ownership verification. Retry the operation."
        }
        Stop-Process -InputObject $existingProcesses -Force -ErrorAction Stop
    }
    finally {
        foreach ($existingProcess in $existingProcesses) {
            $existingProcess.Dispose()
        }
    }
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

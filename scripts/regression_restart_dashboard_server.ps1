$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$tempRoot = Join-Path $root ("tmp\restart probe " + [guid]::NewGuid().ToString("N"))
$scripts = Join-Path $tempRoot "scripts"
$testScript = Join-Path $scripts "restart_dashboard_server.ps1"
$dashboard = Join-Path $tempRoot "dashboard_server.py"
$validCommand = '"C:\Program Files\Python\python.exe" -B "' + $dashboard + '" --port 8765'

# Replace all process, network and delay calls in a disposable script copy.
# No permission to inspect real listeners or stop/start any service is needed.
function Invoke-FixtureDependencyProbe { $global:LASTEXITCODE = [int]$fixture.badDependencies }
function Get-FixtureConnections {
    $global:LASTEXITCODE = 0
    foreach ($listener in $fixture.listeners) {
        "  TCP  127.0.0.1:8765  127.0.0.1:0  LISTENING  $listener"
        if ($fixture.connected) { "  TCP  127.0.0.1:8765  127.0.0.1:54321  ESTABLISHED  $listener" }
    }
}
function Get-FixtureProcess {
    param([int]$Id)
    $fixture.process = [pscustomobject]@{Id=$Id; Handle=1; HasExited=$false}
    return $fixture.process
}
function Get-FixtureCommand {
    param($ClassName, $Filter)
    $listener = [int]($Filter -replace '^ProcessId = ', '')
    $command = if ($listener -eq 101) { $fixture.command } else { $fixture.otherCommand }
    return [pscustomobject]@{Name=$fixture.name; ProcessId=$listener; CommandLine=$command}
}
function Invoke-FixtureRequest {
    param($Method, $Uri, $Headers, [switch]$UseBasicParsing, [switch]$DisableKeepAlive, $TimeoutSec, $MaximumRedirection)
    if ($Method -eq "Head") {
        if ($Headers["X-ABCD-Restart-Probe"] -ne "1") { throw "Missing probe header" }
        if ($fixture.switchPid) { $fixture.listeners = @(999) }
        if ($fixture.exited) { $fixture.process.HasExited = $true }
        return [pscustomobject]@{StatusCode=$fixture.status; Headers=@{"X-ABCD-Restart-State"=$fixture.state}}
    }
    return [pscustomobject]@{StatusCode=200}
}
function Stop-FixtureProcess {
    param($InputObject, [switch]$Force)
    $fixture.stopped += $InputObject.Id
    if ($InputObject -ne $fixture.process) { throw "Must stop the verified process object" }
    $fixture.listeners = @()
}
function Start-FixtureProcess {
    param($FilePath, $ArgumentList, $WorkingDirectory, $WindowStyle, [switch]$PassThru)
    $fixture.started = $true
    if ($ArgumentList[0] -ne ('"{0}"' -f $dashboard) -or $WindowStyle -ne "Hidden" -or
        $WorkingDirectory -ne $tempRoot) { throw "Invalid launch contract" }
    $fixture.listeners = @($fixture.newPid)
    return [pscustomobject]@{Id=202; HasExited=$false}
}
function Wait-FixtureDelay {}

function Test-FixtureRestart {
    param($Name, [hashtable]$Changes, [switch]$Reject, [switch]$Restart)
    $fixture = @{
        listeners=@(101); name="python.exe"; command=$validCommand; otherCommand='python.exe "C:\other\dashboard_server.py"'
        state="idle"; status=200; stopped=@(); started=$false; newPid=202
    }
    foreach ($key in $Changes.Keys) { $fixture[$key] = $Changes[$key] }
    $errorMessage = ""
    try {
        $arguments = @{PythonPath="Invoke-FixtureDependencyProbe"; StopOnly=(-not $Restart)}
        $result = & $testScript @arguments 3>$null | ConvertFrom-Json
    } catch {
        $errorMessage = $_.Exception.Message
    }
    if ($Reject) {
        if (-not $errorMessage -or $fixture.stopped.Count -or $fixture.started) { throw "$Name should refuse before stopping" }
    } elseif ($errorMessage) {
        throw "$Name failed with $errorMessage"
    } elseif ($Restart) {
        if (-not $fixture.started -or $result.pid -ne 202 -or $result.health -ne "ok") { throw "$Name startup mismatch" }
    } elseif (-not $result.stopped -or ($fixture.stopped -join ',') -ne ($result.stoppedProcessIds -join ',')) {
        throw "$Name stop receipt mismatch"
    }
}

try {
    New-Item -ItemType Directory -Path $scripts -Force | Out-Null
    $source = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot "restart_dashboard_server.ps1")
    $portSource = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot 'lib\port_listeners.ps1')
    $source = $source.Replace('. $portListenerScript', $portSource).Replace('$listener.Dispose()', '$null = $listener')
    $mocks = @{
        "netstat"="Get-FixtureConnections"; "Get-Process"="Get-FixtureProcess"; "Get-CimInstance"="Get-FixtureCommand"
        "Invoke-WebRequest"="Invoke-FixtureRequest"; "Start-Sleep"="Wait-FixtureDelay"
        "Stop-Process"="Stop-FixtureProcess"; "Start-Process"="Start-FixtureProcess"
    }
    foreach ($key in $mocks.Keys) { $source = $source.Replace($key, $mocks[$key]) }
    if ($source -match 'Stop-Process|Start-Process|Invoke-WebRequest|Get-Process|Get-CimInstance|netstat') {
        throw "A real command remains in the test copy"
    }
    Set-Content -LiteralPath $testScript -Value $source -Encoding UTF8
    Test-FixtureRestart "idle" @{}
    Test-FixtureRestart "empty" @{listeners=@()}
    Test-FixtureRestart "start" @{} -Restart
    Test-FixtureRestart "legacy idle" @{state=$null}
    Test-FixtureRestart "legacy connected" @{state=$null; connected=$true} -Reject
    Test-FixtureRestart "busy" @{state="busy"} -Reject
    Test-FixtureRestart "unknown state" @{state="unknown"} -Reject
    Test-FixtureRestart "unhealthy" @{status=503} -Reject
    Test-FixtureRestart "other checkout" @{command='python.exe "D:\elsewhere\dashboard_server.py"'} -Reject
    Test-FixtureRestart "unknown command" @{command=$null} -Reject
    Test-FixtureRestart "relative script" @{command="python.exe dashboard_server.py"} -Reject
    Test-FixtureRestart "misleading argument" @{command=('python.exe wrapper.py "' + $dashboard + '"')} -Reject
    Test-FixtureRestart "other executable" @{name="node.exe"} -Reject
    Test-FixtureRestart "mixed listeners" @{listeners=@(101, 102)} -Reject
    Test-FixtureRestart "changed PID" @{switchPid=$true} -Reject
    Test-FixtureRestart "old process exited" @{exited=$true} -Reject
    Test-FixtureRestart "missing dependencies" @{badDependencies=$true} -Reject -Restart
    Write-Output "Simulated dashboard ownership, activity, PID changes and launch contracts passed."
} finally {
    if (Test-Path -LiteralPath $testScript) { Remove-Item -LiteralPath $testScript }
    if (Test-Path -LiteralPath $scripts) { Remove-Item -LiteralPath $scripts }
    if (Test-Path -LiteralPath $tempRoot) { Remove-Item -LiteralPath $tempRoot }
}

param([switch]$ClockRetry)

# Some Windows hosts expose different monotonic times on different cores.
# Only the build child is pinned, once, for this exact libuv failure.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$nodeBuild = (Get-Command npm.cmd -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
Push-Location -LiteralPath $root
try {
    if ($ClockRetry) {
        $child = [System.Diagnostics.Process]::GetCurrentProcess()
        $mask = $child.ProcessorAffinity.ToInt64()
        try {
            $child.ProcessorAffinity = [IntPtr]($mask -band (-$mask))
            & $nodeBuild --prefix frontend run build
            if ($LASTEXITCODE -ne 0) { throw "Single-core frontend build failed ($LASTEXITCODE)." }
        } finally {
            $child.ProcessorAffinity = [IntPtr]$mask
        }
        return
    }
    $clockFault = $false
    # Windows PowerShell wraps native stderr as error records when redirected.
    try {
        $ErrorActionPreference = 'Continue'
        & $nodeBuild --prefix frontend run build 2>&1 | ForEach-Object {
            $line = [string]$_
            Write-Host $line
            if ($line -match 'Assertion failed: new_time >= loop->time, file src[\\/]win[\\/]core\.c, line \d+') {
                $clockFault = $true
            }
        }
        $buildExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = 'Stop'
    }
    if ($buildExit -eq 0) { return }
    if (-not $clockFault) { throw "Frontend build failed ($buildExit)." }
    Write-Host 'Detected the Windows libuv clock assertion. Retrying once in an isolated build child.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -ClockRetry
    if ($LASTEXITCODE -ne 0) { throw "Frontend build failed after the clock retry." }
} finally {
    Pop-Location
}

function Get-PortListenerPids {
    param([int]$ListenPort)

    $lines = netstat -ano
    if (-not $?) {
        throw "Could not read TCP listeners (netstat exit code $LASTEXITCODE)."
    }

    $pids = foreach ($line in $lines) {
        if ($line.Trim() -match "^TCP\s+\S+:$ListenPort\s+\S+\s+LISTENING\s+(\d+)$") {
            $pidValue = [int]$Matches[1]
            if ($pidValue -gt 0) {
                $pidValue
            }
        }
    }
    $pids | Sort-Object -Unique
}

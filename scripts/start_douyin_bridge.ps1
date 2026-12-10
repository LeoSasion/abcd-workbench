param(
    [int]$Port = 18765,
    [string]$NodePath = "",
    [string]$UserWorkspaceKey = "user-main",
    [string]$WorkspaceKey = "main",
    [switch]$Restart
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot

if (-not $NodePath) {
    $Candidates = @(
        (Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe"),
        "C:\Program Files\nodejs\node.exe"
    )
    foreach ($Candidate in $Candidates) {
        if (Test-Path -LiteralPath $Candidate) {
            $NodePath = $Candidate
            break
        }
    }
}

if (-not $NodePath) {
    throw "未找到 Node.js"
}

$portListenerScript = Join-Path $PSScriptRoot "lib\port_listeners.ps1"
if ($PSVersionTable.PSVersion.Major -lt 6) {
    $portListenerScript = [System.Management.Automation.WildcardPattern]::Escape($portListenerScript)
}
. $portListenerScript

$existingPids = @(Get-PortListenerPids -ListenPort $Port)
if ($existingPids.Count -gt 0) {
    if (-not $Restart) {
        [pscustomobject]@{
            port = $Port
            pid = $existingPids[0]
            status = "already-running"
            url = "http://127.0.0.1:$Port/status"
        } | ConvertTo-Json -Compress
        exit 0
    }
    foreach ($pidValue in $existingPids) {
        Stop-Process -Id $pidValue -Force -ErrorAction Stop
    }
    Start-Sleep -Milliseconds 500
}

$scriptPath = Join-Path $ProjectRoot "scripts\douyin_auth_bridge.mjs"
$scopeText = "$UserWorkspaceKey`n$WorkspaceKey"
$scopeBytes = [System.Text.Encoding]::UTF8.GetBytes($scopeText)
$scopeHash = [System.Security.Cryptography.SHA256]::HashData($scopeBytes)
$workspaceScope = [System.Convert]::ToHexString($scopeHash).ToLowerInvariant()
$profilePath = Join-Path $ProjectRoot "tmp\douyin-auth-profiles\$workspaceScope"
$tokenPath = Join-Path $profilePath ".bridge-token"
New-Item -ItemType Directory -Path $profilePath -Force | Out-Null
$bridgeToken = if (Test-Path -LiteralPath $tokenPath) {
    (Get-Content -LiteralPath $tokenPath -Raw).Trim()
} else {
    $generatedToken = "{0}{1}" -f ([guid]::NewGuid().ToString("N")), ([guid]::NewGuid().ToString("N"))
    Set-Content -LiteralPath $tokenPath -Value $generatedToken -NoNewline -Encoding utf8
    $generatedToken
}
if ($bridgeToken.Length -lt 32) {
    throw "抖音桥接令牌无效：$tokenPath"
}
$oldBridgePort = $env:DOUYIN_BRIDGE_PORT
$oldBridgeProfile = $env:DOUYIN_BRIDGE_PROFILE
$oldBridgeScope = $env:DOUYIN_BRIDGE_WORKSPACE_SCOPE
$oldBridgeToken = $env:DOUYIN_BRIDGE_INSTANCE_TOKEN
try {
    $env:DOUYIN_BRIDGE_PORT = [string]$Port
    $env:DOUYIN_BRIDGE_PROFILE = $profilePath
    $env:DOUYIN_BRIDGE_WORKSPACE_SCOPE = $workspaceScope
    $env:DOUYIN_BRIDGE_INSTANCE_TOKEN = $bridgeToken
    $process = Start-Process `
        -FilePath $NodePath `
        -ArgumentList @($scriptPath) `
        -WorkingDirectory $ProjectRoot `
        -WindowStyle Hidden `
        -PassThru
}
finally {
    if ($null -eq $oldBridgePort) { Remove-Item Env:\DOUYIN_BRIDGE_PORT -ErrorAction SilentlyContinue } else { $env:DOUYIN_BRIDGE_PORT = $oldBridgePort }
    if ($null -eq $oldBridgeProfile) { Remove-Item Env:\DOUYIN_BRIDGE_PROFILE -ErrorAction SilentlyContinue } else { $env:DOUYIN_BRIDGE_PROFILE = $oldBridgeProfile }
    if ($null -eq $oldBridgeScope) { Remove-Item Env:\DOUYIN_BRIDGE_WORKSPACE_SCOPE -ErrorAction SilentlyContinue } else { $env:DOUYIN_BRIDGE_WORKSPACE_SCOPE = $oldBridgeScope }
    if ($null -eq $oldBridgeToken) { Remove-Item Env:\DOUYIN_BRIDGE_INSTANCE_TOKEN -ErrorAction SilentlyContinue } else { $env:DOUYIN_BRIDGE_INSTANCE_TOKEN = $oldBridgeToken }
}

$listenerPids = @()
for ($attempt = 0; $attempt -lt 16; $attempt++) {
    Start-Sleep -Milliseconds 350
    $listenerPids = @(Get-PortListenerPids -ListenPort $Port)
    if ($listenerPids.Count -eq 1) {
        break
    }
}

if ($listenerPids.Count -ne 1) {
    throw "Expected exactly one listener on port $Port, found $($listenerPids.Count): $($listenerPids -join ', '). Started process id: $($process.Id)"
}

[pscustomobject]@{
    port = $Port
    pid = $listenerPids[0]
    startedProcessId = $process.Id
    status = "ok"
    url = "http://127.0.0.1:$Port/status"
    userWorkspaceKey = $UserWorkspaceKey
    workspaceKey = $WorkspaceKey
} | ConvertTo-Json -Compress

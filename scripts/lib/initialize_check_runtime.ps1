# Dot-source this setup so native pipelines inherit the caller's output encoding.
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$root = Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..\..")
Set-Location -LiteralPath $root.Path

function Get-CheckScriptInvocationPath {
    param([string]$LiteralPath)

    if ($PSVersionTable.PSVersion.Major -lt 6) {
        return [System.Management.Automation.WildcardPattern]::Escape($LiteralPath)
    }
    return $LiteralPath
}

function Get-WindowsPowerShellCheckCommand {
    param([string]$LiteralPath, [switch]$SkipBuild)

    $escapedPath = [System.Management.Automation.WildcardPattern]::Escape($LiteralPath).Replace("'", "''")
    $command = "& '$escapedPath'"
    if ($SkipBuild) { $command += " -SkipBuild" }
    return $command
}

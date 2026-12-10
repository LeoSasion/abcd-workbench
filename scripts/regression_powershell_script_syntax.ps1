$ErrorActionPreference = "Stop"
$root = Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")
$scriptsDir = Join-Path $root "scripts"

$findings = @()
$scriptFiles = Get-ChildItem -LiteralPath $scriptsDir -Filter "*.ps1" -File -Recurse | Sort-Object FullName

function ConvertTo-RelativePath {
    param(
        [string]$BasePath,
        [string]$TargetPath
    )

    $baseFull = [System.IO.Path]::GetFullPath([string]$BasePath).TrimEnd('\') + '\'
    $targetFull = [System.IO.Path]::GetFullPath([string]$TargetPath)
    $baseUri = [Uri]$baseFull
    $targetUri = [Uri]$targetFull
    return [Uri]::UnescapeDataString($baseUri.MakeRelativeUri($targetUri).ToString()).Replace("/", "\")
}

foreach ($file in $scriptFiles) {
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$tokens, [ref]$errors) | Out-Null
    foreach ($errorRecord in $errors) {
        $relativePath = (ConvertTo-RelativePath -BasePath $root -TargetPath $file.FullName).Replace("\", "/")
        $findings += [pscustomobject][ordered]@{
            file = $relativePath
            rule = "powershell-script-syntax"
            detail = $errorRecord.Message
            line = $errorRecord.Extent.StartLineNumber
            column = $errorRecord.Extent.StartColumnNumber
        }
    }
}

$payload = [ordered]@{
    ok = $findings.Count -eq 0
    checkedDirectory = "scripts"
    checkedCount = $scriptFiles.Count
    findings = @($findings)
}

$payload | ConvertTo-Json -Depth 6
if ($findings.Count -gt 0) {
    exit 1
}

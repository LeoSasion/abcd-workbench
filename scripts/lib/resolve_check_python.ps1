param([string]$Python)

if ($Python) {
    return $Python
}

$bundledPython = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if (Test-Path -LiteralPath $bundledPython -PathType Leaf) {
    return $bundledPython
}
return "python"

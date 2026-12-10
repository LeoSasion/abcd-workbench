param(
    [string]$PythonPath = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RequirementsPath = Join-Path $ProjectRoot "requirements\runtime.txt"
$VendorParent = Join-Path $ProjectRoot ".vendor"
$VendorRoot = Join-Path $VendorParent "python"
$RunKey = [guid]::NewGuid().ToString("N")
$StagingRoot = Join-Path $VendorParent "python.staging-$RunKey"
$BackupRoot = Join-Path $VendorParent "python.backup-$RunKey"
$ProjectRootFull = [System.IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\', '/')

if (-not $PythonPath) {
    $resolver = Join-Path $PSScriptRoot "lib\resolve_check_python.ps1"
    if ($PSVersionTable.PSVersion.Major -lt 6) {
        $resolver = [System.Management.Automation.WildcardPattern]::Escape($resolver)
    }
    $PythonPath = & $resolver -Python $env:PYTHON
}

if (-not (Test-Path -LiteralPath $RequirementsPath -PathType Leaf)) {
    throw "Runtime requirements are missing: $RequirementsPath"
}

function Test-SamePath {
    param(
        [string]$Left,
        [string]$Right
    )

    return [string]::Equals(
        [System.IO.Path]::GetFullPath($Left).TrimEnd('\', '/'),
        [System.IO.Path]::GetFullPath($Right).TrimEnd('\', '/'),
        [System.StringComparison]::OrdinalIgnoreCase
    )
}

function Assert-SafeVendorLayout {
    $projectItem = Get-Item -LiteralPath $ProjectRootFull -Force
    if (-not $projectItem.PSIsContainer -or ($projectItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        throw "Refusing runtime dependency changes through a linked project root: $ProjectRootFull"
    }

    if (Test-Path -LiteralPath $VendorParent) {
        $vendorParentItem = Get-Item -LiteralPath $VendorParent -Force
        if (-not $vendorParentItem.PSIsContainer -or ($vendorParentItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "Refusing runtime dependency changes through a linked .vendor path: $VendorParent"
        }
        if (-not (Test-SamePath -Left $vendorParentItem.Parent.FullName -Right $ProjectRootFull)) {
            throw "Runtime dependency vendor parent escaped the project root: $VendorParent"
        }
    }

    foreach ($managedPath in @($VendorRoot, $StagingRoot, $BackupRoot)) {
        if (-not (Test-Path -LiteralPath $managedPath)) {
            continue
        }
        $managedItem = Get-Item -LiteralPath $managedPath -Force
        if (-not $managedItem.PSIsContainer -or ($managedItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "Refusing runtime dependency changes through a linked managed path: $managedPath"
        }
        if (-not (Test-SamePath -Left $managedItem.Parent.FullName -Right $VendorParent)) {
            throw "Runtime dependency managed path escaped .vendor: $managedPath"
        }
    }
}

function Assert-ControlledVendorPath {
    param([string]$Path)

    Assert-SafeVendorLayout
    $parentFull = [System.IO.Path]::GetFullPath($VendorParent).TrimEnd('\') + '\'
    $pathFull = [System.IO.Path]::GetFullPath($Path)
    if (-not $pathFull.StartsWith($parentFull, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to modify a path outside the project vendor root: $pathFull"
    }
}

function Remove-ControlledVendorDirectory {
    param([string]$Path)

    Assert-ControlledVendorPath -Path $Path
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    $item = Get-Item -LiteralPath $Path -Force
    if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "Refusing to remove a linked vendor path: $Path"
    }
    Remove-Item -LiteralPath $Path -Recurse -Force
}

function Move-ControlledVendorDirectory {
    param(
        [string]$Source,
        [string]$Destination
    )

    Assert-ControlledVendorPath -Path $Source
    Assert-ControlledVendorPath -Path $Destination
    if (Test-Path -LiteralPath $Destination) {
        throw "Refusing to replace an existing runtime dependency path: $Destination"
    }
    Move-Item -LiteralPath $Source -Destination $Destination
}

function Assert-ProbeOrigins {
    param(
        [string[]]$ProbeOutput,
        [string]$ExpectedRoot
    )

    $probe = ($ProbeOutput -join "`n") | ConvertFrom-Json
    if (-not $probe.ok) {
        throw "Runtime dependency probe reported unavailable dependencies"
    }
    $rootFull = [System.IO.Path]::GetFullPath($ExpectedRoot).TrimEnd('\') + '\'
    foreach ($property in $probe.dependencies.PSObject.Properties) {
        $origin = [System.IO.Path]::GetFullPath([string]$property.Value.origin)
        if (-not $origin.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Dependency $($property.Name) was loaded outside the expected vendor root: $origin"
        }
    }
}

Assert-SafeVendorLayout
New-Item -ItemType Directory -Path $VendorParent -Force | Out-Null
Assert-SafeVendorLayout
Assert-ControlledVendorPath -Path $StagingRoot
Assert-ControlledVendorPath -Path $BackupRoot
if (Test-Path -LiteralPath $StagingRoot) {
    throw "Refusing to reuse an existing runtime dependency staging path: $StagingRoot"
}
New-Item -ItemType Directory -Path $StagingRoot | Out-Null
Assert-ControlledVendorPath -Path $StagingRoot

$PreviousVendor = $env:ABCD_PYTHON_VENDOR
$Published = $false
try {
    & $PythonPath -m pip install `
        --disable-pip-version-check `
        --no-warn-script-location `
        --only-binary=:all: `
        --requirement $RequirementsPath `
        --target $StagingRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Installing pinned runtime dependencies failed with exit code $LASTEXITCODE"
    }

    $env:ABCD_PYTHON_VENDOR = $StagingRoot
    $stagedProbe = @(& $PythonPath (Join-Path $ProjectRoot "runtime_dependencies.py"))
    if ($LASTEXITCODE -ne 0) {
        throw "The staged runtime dependency probe failed with exit code $LASTEXITCODE"
    }
    Assert-ProbeOrigins -ProbeOutput $stagedProbe -ExpectedRoot $StagingRoot

    if (Test-Path -LiteralPath $VendorRoot) {
        Move-ControlledVendorDirectory -Source $VendorRoot -Destination $BackupRoot
    }
    Move-ControlledVendorDirectory -Source $StagingRoot -Destination $VendorRoot
    $Published = $true

    $env:ABCD_PYTHON_VENDOR = $VendorRoot
    $publishedProbe = @(& $PythonPath (Join-Path $ProjectRoot "runtime_dependencies.py"))
    if ($LASTEXITCODE -ne 0) {
        throw "The published runtime dependency probe failed with exit code $LASTEXITCODE"
    }
    Assert-ProbeOrigins -ProbeOutput $publishedProbe -ExpectedRoot $VendorRoot

    Remove-ControlledVendorDirectory -Path $BackupRoot
    [pscustomobject]@{
        ok = $true
        python = $PythonPath
        requirements = $RequirementsPath
        vendorRoot = $VendorRoot
    } | ConvertTo-Json -Compress
} catch {
    if ($Published -and (Test-Path -LiteralPath $VendorRoot)) {
        Remove-ControlledVendorDirectory -Path $VendorRoot
    }
    if (Test-Path -LiteralPath $BackupRoot) {
        Move-ControlledVendorDirectory -Source $BackupRoot -Destination $VendorRoot
    }
    throw
} finally {
    if ($null -eq $PreviousVendor) {
        Remove-Item Env:\ABCD_PYTHON_VENDOR -ErrorAction SilentlyContinue
    } else {
        $env:ABCD_PYTHON_VENDOR = $PreviousVendor
    }
    Remove-ControlledVendorDirectory -Path $StagingRoot
}

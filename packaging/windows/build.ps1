<#
.SYNOPSIS
Builds the Windows package of Install OS in USB.

.DESCRIPTION
Creates a fresh build environment in build\windows\venv, installs the pinned
and hash-checked build tools (requirements.txt) and the project wheel into it,
freezes the program with PyInstaller and writes into dist\:

    install-os-in-usb\                            the program folder
    install-os-in-usb-<version>-windows-x64.zip   the same folder, zipped (portable)
    install-os-in-usb-<version>-setup.exe         the installer

The installer needs Inno Setup 6.3 or newer (ISCC.exe), looked for on PATH and
in the usual install folders; get-innosetup.ps1, next to this script, fetches
the version the releases are built with.  The CI workflow
.github/workflows/package-windows.yml runs this same script.

.PARAMETER Python
The Python (3.11 or newer) the build environment is created from.  Use a
regular CPython (python.org, uv, actions/setup-python), not the Microsoft Store
one.  Default: python on PATH.

.PARAMETER SkipInstaller
Build the program folder and the zip only, without Inno Setup.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
#>
[CmdletBinding()]
param(
    [string]$Python = "python",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Name = "install-os-in-usb"
$Here = $PSScriptRoot
$Root = (Resolve-Path (Join-Path $Here "..\..")).Path
$Work = Join-Path $Root "build\windows"
$Venv = Join-Path $Work "venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$WheelDir = Join-Path $Work "wheel"
$Dist = Join-Path $Root "dist"
$AppDir = Join-Path $Dist $Name
$Exe = Join-Path $AppDir "$Name.exe"

function Invoke-Tool {
    # Runs a native program and stops the build when it fails.  The error
    # preference is relaxed meanwhile: pip and PyInstaller log to stderr, and
    # Windows PowerShell would otherwise turn every such line into a fatal error.
    param([string]$What, [scriptblock]$Command)
    Write-Host "==> $What"
    $saved = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Command
    } finally {
        $ErrorActionPreference = $saved
    }
    if ($LASTEXITCODE -ne 0) {
        throw "$What failed (exit code $LASTEXITCODE)"
    }
}

function Find-Iscc {
    $command = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }
    # Per-machine installs, then a per-user one.
    $candidates = @(
        @(${env:ProgramFiles(x86)}, "Inno Setup 6\ISCC.exe"),
        @($env:ProgramFiles, "Inno Setup 6\ISCC.exe"),
        @($env:LOCALAPPDATA, "Programs\Inno Setup 6\ISCC.exe")
    )
    foreach ($candidate in $candidates) {
        if (-not $candidate[0]) {
            continue
        }
        $path = Join-Path $candidate[0] $candidate[1]
        if (Test-Path -LiteralPath $path) {
            return $path
        }
    }
    return $null
}

# Looked for before the long PyInstaller run, so a missing Inno Setup fails
# the build in seconds rather than at the very end.
$Iscc = $null
if (-not $SkipInstaller) {
    $Iscc = Find-Iscc
    if (-not $Iscc) {
        throw ("Inno Setup not found: ISCC.exe is neither on PATH nor in " +
            "'Program Files (x86)\Inno Setup 6'.  Install version 6.3 or newer " +
            "from https://jrsoftware.org/isdl.php, or run " +
            "packaging\windows\get-innosetup.ps1, which fetches the version the " +
            "releases are built with; or pass -SkipInstaller to build only the " +
            "program folder and the zip.")
    }
    Write-Host "Inno Setup: $Iscc"
}

# The version and the project's address, from the one place all three
# packages read pyproject.toml through; it also refuses a version that cannot
# be packaged.
$Metadata = Join-Path $Root "packaging\project_metadata.py"
$Fields = @(Invoke-Tool "Reading the version from pyproject.toml (needs Python 3.11 or newer)" {
    & $Python -I $Metadata version homepage
})
if ($Fields.Count -ne 2) {
    throw "project_metadata.py printed $($Fields.Count) lines, expected the version and the homepage"
}
$Version = ([string]$Fields[0]).Trim()
$Homepage = ([string]$Fields[1]).Trim()
Write-Host "Building $Name $Version"

Invoke-Tool "Creating the build environment" {
    & $Python -m venv --clear $Venv
}
# Two files, one resolution: build-requirements.txt holds the setuptools every
# package builds the wheel with, requirements.txt what only this one needs.
Invoke-Tool "Installing the pinned build tools" {
    & $VenvPython -m pip install --disable-pip-version-check --no-input `
        --require-hashes --only-binary ":all:" `
        -r (Join-Path $Root "packaging\build-requirements.txt") `
        -r (Join-Path $Here "requirements.txt")
}

# setuptools builds in the source tree; a build\lib left over from an older
# checkout could slip removed modules into the wheel.
foreach ($stale in @((Join-Path $Root "build\lib"), $WheelDir)) {
    if (Test-Path -LiteralPath $stale) {
        Remove-Item -LiteralPath $stale -Recurse -Force
    }
}
Invoke-Tool "Building the project wheel" {
    & $VenvPython -m pip wheel --disable-pip-version-check --no-input --no-deps `
        --no-build-isolation --wheel-dir $WheelDir $Root
}
# The folder was emptied above, so the one wheel in it is this build's.
$Wheel = @(Get-ChildItem -LiteralPath $WheelDir -Filter "install_os_in_usb-*.whl")
if ($Wheel.Count -ne 1) {
    throw "Expected one install_os_in_usb wheel in $WheelDir, found $($Wheel.Count)"
}
# --no-deps: the wheel asks for PySide6, which would pull in PySide6-Addons;
# PySide6-Essentials from requirements.txt is all the program needs.
Invoke-Tool "Installing the project wheel" {
    & $VenvPython -m pip install --disable-pip-version-check --no-input --no-deps $Wheel[0].FullName
}

# Run from the work folder so nothing in the current directory can shadow the
# installed package while PyInstaller analyses it.
Push-Location $Work
try {
    Invoke-Tool "Freezing the program with PyInstaller" {
        & $VenvPython -m PyInstaller --noconfirm --clean `
            --distpath $Dist --workpath (Join-Path $Work "pyinstaller") `
            (Join-Path $Here "$Name.spec")
    }
} finally {
    Pop-Location
}

# What the release depends on, checked on the file itself.
if (-not (Test-Path -LiteralPath $Exe)) {
    throw "PyInstaller did not produce $Exe"
}
$Info = (Get-Item -LiteralPath $Exe).VersionInfo
if ($Info.ProductVersion -ne $Version -or $Info.FileVersion -ne $Version) {
    throw "$Exe has ProductVersion '$($Info.ProductVersion)' and FileVersion '$($Info.FileVersion)', expected '$Version'"
}
# The manifest is embedded as plain XML in the executable's resources.
$ExeText = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($Exe))
if (-not $ExeText.Contains('level="requireAdministrator"')) {
    throw "$Exe does not request administrator rights in its manifest"
}
Write-Host "Checked: $Exe (version $Version, requireAdministrator)"

# GPLv3 section 4 and LGPLv3 section 4(d): the licences have to reach whoever
# receives the binaries.  This is what puts them in the portable zip, which is
# just this folder, and in the installer, which packs this folder and refuses
# to compile when one of them is missing from it.
Invoke-Tool "Copying the licence texts" {
    Copy-Item -LiteralPath (Join-Path $Root "LICENSE") `
        -Destination (Join-Path $AppDir "LICENSE.txt") -Force
    Copy-Item -LiteralPath (Join-Path $Root "THIRD-PARTY-LICENSES.md") `
        -Destination $AppDir -Force
    $LicenceDir = Join-Path $AppDir "licenses"
    New-Item -ItemType Directory -Path $LicenceDir -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $Root "licenses\LGPL-3.0.txt") `
        -Destination $LicenceDir -Force
    # The time zone table inside the program is Unicode CLDR data.
    Copy-Item -LiteralPath (Join-Path $Root "licenses\Unicode-3.0.txt") `
        -Destination $LicenceDir -Force
}

# The folder holds CPython as well: python3xx.dll, the standard library in
# base_library.zip, the extension modules, and what CPython's Windows build
# links (OpenSSL, libffi, bzip2, the Microsoft C runtime).  Their terms are
# the LICENSE.txt at the root of every Windows installation of Python.  It is
# copied from the interpreter that was just frozen, not kept in the
# repository: the text changes with the Python version, and the copy that
# ships has to be the one that belongs to the files that ship.
$BasePrefix = Invoke-Tool "Locating the Python that was frozen" {
    & $VenvPython -I -c "import sys; print(sys.base_prefix)"
}
$PythonLicence = Join-Path ([string]$BasePrefix).Trim() "LICENSE.txt"
if (-not (Test-Path -LiteralPath $PythonLicence -PathType Leaf)) {
    throw ("$PythonLicence not found: the package bundles this Python and must " +
        "carry its licence.  Build with a regular CPython for Windows " +
        "(python.org, actions/setup-python), which has LICENSE.txt in its folder.")
}
Copy-Item -LiteralPath $PythonLicence `
    -Destination (Join-Path $AppDir "licenses\Python-LICENSE.txt") -Force

# PyInstaller's bootloader and run-time hooks are inside the executable.  Its
# licence allows that for a program under any licence; the text comes from the
# PyInstaller that did the freezing, for the same reason as Python's.
$PyInstallerLicence = Invoke-Tool "Locating PyInstaller's licence" {
    & $VenvPython -I -c "from importlib.metadata import files; print(next(f.locate() for f in files('pyinstaller') if f.name == 'COPYING.txt'))"
}
Copy-Item -LiteralPath ([string]$PyInstallerLicence).Trim() `
    -Destination (Join-Path $AppDir "licenses\PyInstaller-COPYING.txt") -Force

$Zip = Join-Path $Dist "$Name-$Version-windows-x64.zip"
if (Test-Path -LiteralPath $Zip) {
    Remove-Item -LiteralPath $Zip -Force
}
# Python's zipfile writes standard forward-slash entry names, which every
# unzip tool reads; the zip holds the install-os-in-usb folder itself.
Invoke-Tool "Zipping the program folder" {
    & $VenvPython -I -c "import shutil, sys; shutil.make_archive(sys.argv[1], 'zip', sys.argv[2], sys.argv[3])" `
        ($Zip -replace '\.zip$', '') $Dist $Name
}

$Outputs = @($Zip)
if (-not $SkipInstaller) {
    $Setup = Join-Path $Dist "$Name-$Version-setup.exe"
    if (Test-Path -LiteralPath $Setup) {
        Remove-Item -LiteralPath $Setup -Force
    }
    Invoke-Tool "Building the installer with Inno Setup" {
        & $Iscc /Qp "/DAppDir=$AppDir" "/DOutDir=$Dist" "/DAppURL=$Homepage" `
            (Join-Path $Here "installer.iss")
    }
    if (-not (Test-Path -LiteralPath $Setup)) {
        throw "Inno Setup did not produce $Setup"
    }
    $Outputs += $Setup
}

Write-Host ""
Write-Host "Done:"
Write-Host "  $AppDir\"
foreach ($output in $Outputs) {
    $megabytes = [math]::Round((Get-Item -LiteralPath $output).Length / 1MB, 1)
    Write-Host "  $output ($megabytes MB)"
}

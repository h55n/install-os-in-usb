<#
.SYNOPSIS
Checks that a built install-os-in-usb.exe starts and is the expected version.

.DESCRIPTION
The executable is windowed, so it has no console of its own.  Its standard
output is redirected to a pipe here, which a windowed Python program writes
to like any other: --version must print the version, which must also be the
one in the version resource, and --self-test reports through its exit code.

The licence texts the package owes its users must be next to the executable
as well; a missing one fails the check like a program that does not start.

The executable always asks for administrator rights, so this has to run
elevated, as GitHub's Windows runners do; from a normal prompt Windows refuses
to start it.

.PARAMETER Exe
Path of install-os-in-usb.exe (the program folder, the unzipped portable
build or an installed copy).

.PARAMETER Version
The version the executable must report (pyproject.toml's).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Exe,
    [Parameter(Mandatory = $true)][string]$Version,
    [int]$TimeoutSeconds = 300
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Invoke-Program {
    # Runs the program with one argument and returns its exit code and output,
    # killing it after the timeout: an unexpected dialog must fail the check,
    # not hang it.
    param([string]$Path, [string]$Argument)
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Path
    $info.Arguments = $Argument
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $process = [System.Diagnostics.Process]::Start($info)
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
        # The whole tree: the self-test starts PowerShell and other helpers,
        # which must not keep files of the program folder busy.  Kill($true)
        # needs PowerShell 7; Windows PowerShell only kills the program itself.
        try {
            $process.Kill($true)
        } catch {
            $process.Kill()
        }
        throw "$Path $Argument did not finish within $TimeoutSeconds seconds"
    }
    $process.WaitForExit()
    return [pscustomobject]@{
        ExitCode = $process.ExitCode
        Stdout = $stdout.Result.Trim()
        Stderr = $stderr.Result.Trim()
    }
}

function Show-Output {
    param($Result)
    foreach ($text in @($Result.Stdout, $Result.Stderr)) {
        if ($text) {
            Write-Host $text
        }
    }
}

if (-not (Test-Path -LiteralPath $Exe)) {
    throw "$Exe not found"
}
$Exe = (Resolve-Path -LiteralPath $Exe).Path
Write-Host "Smoke test: $Exe"

$info = (Get-Item -LiteralPath $Exe).VersionInfo
if ($info.ProductVersion -ne $Version) {
    throw "ProductVersion is '$($info.ProductVersion)', expected '$Version'"
}
Write-Host "ProductVersion: $($info.ProductVersion)"

# GPLv3 section 4 and LGPLv3 section 4(d): whoever receives the binaries
# receives the licences.  Checked on the unzipped portable build and on the
# installed copy alike, because this script runs on both: the names are the
# ones build.ps1 writes and installer.iss insists on.
$Folder = Split-Path -Parent $Exe
$Licences = @(
    "LICENSE.txt",
    "THIRD-PARTY-LICENSES.md",
    "licenses\LGPL-3.0.txt",
    "licenses\Unicode-3.0.txt",
    "licenses\Python-LICENSE.txt",
    "licenses\PyInstaller-COPYING.txt"
)
foreach ($name in $Licences) {
    $path = Join-Path $Folder $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Licence file missing: $path"
    }
    if ((Get-Item -LiteralPath $path).Length -eq 0) {
        throw "Licence file empty: $path"
    }
}
Write-Host "Licence texts: $($Licences.Count) files next to the executable"

$result = Invoke-Program $Exe "--version"
Show-Output $result
if ($result.ExitCode -ne 0) {
    throw "--version exited with code $($result.ExitCode)"
}
# Nothing printed is a failure too: the pipe above is a real stdout, so an
# empty answer means --version is broken in the frozen program.
if ($result.Stdout -ne "install-os-in-usb $Version") {
    throw "--version printed '$($result.Stdout)', expected 'install-os-in-usb $Version'"
}

# The self-test builds the main window; the runner has no display.
if (-not $env:QT_QPA_PLATFORM) {
    $env:QT_QPA_PLATFORM = "offscreen"
}
$result = Invoke-Program $Exe "--self-test"
Show-Output $result
if ($result.ExitCode -ne 0) {
    throw "--self-test exited with code $($result.ExitCode)"
}
Write-Host "Smoke test passed: $Exe"

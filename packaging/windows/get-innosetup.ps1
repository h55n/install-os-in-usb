<#
.SYNOPSIS
Installs the Inno Setup compiler, after checking the download against a
pinned SHA-256.

.DESCRIPTION
build.ps1 needs ISCC.exe to build the installer.  GitHub's Windows runners
ship Inno Setup 6 and a developer usually has it already, so this script is
only for a machine that has not: the workflow calls it when the runner image
stops carrying the compiler.

The compiler builds the setup program people run as administrator, so it is
fetched like every other input of the packages: one fixed version, from the
Inno Setup project's own releases, and refused unless its SHA-256 is the one
written here.  (The digest is the one GitHub lists for the release asset.)
To move to another version, change $Version and $Sha256 together.

.PARAMETER Destination
Unpack a self-contained copy into this folder instead of installing for all
users: no administrator rights, no uninstaller, no Start-menu entry.  Put the
folder on PATH for build.ps1 to find ISCC.exe there.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File packaging\windows\get-innosetup.ps1 -Destination build\innosetup
#>
[CmdletBinding()]
param(
    [string]$Destination
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Version = "6.7.1"
$Sha256 = "4d11e8050b6185e0d49bd9e8cc661a7a59f44959a621d31d11033124c4e8a7b0"
$Tag = "is-" + ($Version -replace "\.", "_")
$Url = "https://github.com/jrsoftware/issrc/releases/download/$Tag/innosetup-$Version.exe"

$Temp = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [System.IO.Path]::GetTempPath() }
$Installer = Join-Path $Temp "innosetup-$Version.exe"

Write-Host "Downloading $Url"
# Windows PowerShell 5.1 still offers TLS 1.0 first, which GitHub refuses.
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$saved = $ProgressPreference
$ProgressPreference = "SilentlyContinue"
try {
    Invoke-WebRequest -Uri $Url -OutFile $Installer -UseBasicParsing
} finally {
    $ProgressPreference = $saved
}

# Before the file is run, not after: a download that is not the pinned one is
# deleted and never started.
$Actual = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash
if ($Actual -ne $Sha256) {
    Remove-Item -LiteralPath $Installer -Force
    throw "innosetup-$Version.exe does not match its pinned sha256: expected $Sha256, got $($Actual.ToLower()) (from $Url)"
}
Write-Host "Checked: sha256 $Sha256"

$Arguments = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-")
if ($Destination) {
    $Destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
    $Arguments += @("/PORTABLE=1", "/CURRENTUSER", "/DIR=`"$Destination`"")
    $Iscc = Join-Path $Destination "ISCC.exe"
} else {
    $Arguments += "/ALLUSERS"
    $Iscc = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
}
$Process = Start-Process -FilePath $Installer -ArgumentList $Arguments -Wait -PassThru
if ($Process.ExitCode -ne 0) {
    throw "The Inno Setup $Version installer exited with code $($Process.ExitCode)"
}
if (-not (Test-Path -LiteralPath $Iscc -PathType Leaf)) {
    throw "The Inno Setup $Version installer finished, but $Iscc is not there"
}
Remove-Item -LiteralPath $Installer -Force
Write-Host "Inno Setup ${Version}: $Iscc"

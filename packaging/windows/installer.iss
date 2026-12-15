; Inno Setup 6 script (6.3 or newer) for the Windows installer of Install OS
; in USB.
;
; Build it through packaging\windows\build.ps1, which freezes the program with
; PyInstaller first: this script only packs the folder PyInstaller wrote.  The
; version comes from the executable in that folder, so the installer and the
; program it installs cannot disagree about it.
;
; Both paths can be overridden on the ISCC command line:
;   /DAppDir=<folder>   the PyInstaller output (default: dist\install-os-in-usb)
;   /DOutDir=<folder>   where the setup program is written (default: dist)
; and one value has to be given there, as build.ps1 does:
;   /DAppURL=<address>  the project's home page, from pyproject.toml
; The publisher and the copyright line are read from the executable, like the
; version; they too come from pyproject.toml, through the PyInstaller spec.
;
; QEMU is not bundled: the virtual-machine mode looks for it at run time, and
; the last page offers to open its download page.
;
; The file is UTF-8 with a BOM, which is how the compiler knows the Italian
; messages are UTF-8.

; ArchitecturesAllowed=x64compatible, below, came with Inno Setup 6.3.  An
; older compiler stops at that line and says only that the value is invalid,
; so it is told apart here, where the message can say what is wrong.
#if Ver < EncodeVer(6, 3, 0)
  #error This script needs Inno Setup 6.3 or newer (it uses ArchitecturesAllowed=x64compatible) and this compiler is older: update it from https://jrsoftware.org/isdl.php or run packaging\windows\get-innosetup.ps1
#endif

#define AppName "Install OS in USB"
#define AppExeName "install-os-in-usb.exe"
#ifndef AppURL
  #error Pass /DAppURL=<the project's home page>, or build with packaging\windows\build.ps1, which takes it from pyproject.toml
#endif
; The mutex the running program holds: launcher.py creates it under this name.
#define AppMutexName "InstallOsInUsb-5AAC8154-F946-467E-842C-EE9489D65EEB"

#ifndef AppDir
  #define AppDir AddBackslash(SourcePath) + "..\..\dist\install-os-in-usb"
#endif
#ifndef OutDir
  #define OutDir AddBackslash(SourcePath) + "..\..\dist"
#endif

#define AppExePath AddBackslash(AppDir) + AppExeName
#if !FileExists(AppExePath)
  #error install-os-in-usb.exe not found: run packaging\windows\build.ps1, or pass /DAppDir=<PyInstaller output folder>
#endif
#define AppVersion GetStringFileInfo(AppExePath, "ProductVersion")
#define AppVersionNumbers GetVersionNumbersString(AppExePath)
#if AppVersion == ""
  #error install-os-in-usb.exe has no ProductVersion in its version resource
#endif
#define AppPublisher GetStringFileInfo(AppExePath, "CompanyName")
#define AppCopyright GetStringFileInfo(AppExePath, "LegalCopyright")
#if AppPublisher == "" || AppCopyright == ""
  #error install-os-in-usb.exe has no CompanyName or no LegalCopyright in its version resource
#endif

; GPLv3 section 4 and LGPLv3 section 4(d): the licences travel with the
; binaries, not only on the wizard page.  They are part of the program folder,
; where build.ps1 puts them for the portable zip and for this installer alike,
; and [Files] takes that folder whole.  Two of them exist nowhere else: the
; licences of the Python and of the PyInstaller the folder was frozen with.
; A folder without them must not become an installer, so the compiler stops.
#if !FileExists(AddBackslash(AppDir) + "LICENSE.txt") \
  || !FileExists(AddBackslash(AppDir) + "THIRD-PARTY-LICENSES.md") \
  || !FileExists(AddBackslash(AppDir) + "licenses\LGPL-3.0.txt") \
  || !FileExists(AddBackslash(AppDir) + "licenses\Unicode-3.0.txt") \
  || !FileExists(AddBackslash(AppDir) + "licenses\Python-LICENSE.txt") \
  || !FileExists(AddBackslash(AppDir) + "licenses\PyInstaller-COPYING.txt")
  #error A licence file is missing from the program folder (LICENSE.txt, THIRD-PARTY-LICENSES.md, or LGPL-3.0.txt, Unicode-3.0.txt, Python-LICENSE.txt, PyInstaller-COPYING.txt in licenses): build the folder with packaging\windows\build.ps1, which puts them there
#endif

[Setup]
; The AppId identifies the program across versions (upgrades, uninstall):
; it must never change.
AppId={{5AAC8154-F946-467E-842C-EE9489D65EEB}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
LicenseFile=..\..\LICENSE
; Setup and the uninstaller look for the program's mutex before anything
; else and, while it exists, ask for the program to be closed and wait; a
; silent run with /SUPPRESSMSGBOXES stops instead.  Without this an upgrade
; over a running copy is left to the Restart Manager, which offers to close
; the program on the user's behalf and in a silent run just closes it, and
; this program may be half-way through writing a drive.  The plain name is
; seen within a session, the Global one from every session of the machine.
AppMutex={#AppMutexName},Global\{#AppMutexName}
; The program itself always runs as administrator, and it is installed for
; every user of the machine under Program Files.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 1809: the oldest release the bundled Qt 6 supports.
MinVersion=10.0.17763
ShowLanguageDialog=auto
WizardStyle=modern
SetupIconFile=..\..\src\install_os_in_usb\resources\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
OutputDir={#OutDir}
OutputBaseFilename=install-os-in-usb-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
VersionInfoVersion={#AppVersionNumbers}
VersionInfoTextVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersionNumbers}
VersionInfoProductTextVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
VersionInfoCopyright={#AppCopyright}

[Languages]
; The first entry is the fallback when the system language is neither.
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"

[CustomMessages]
english.OpenQemuPage=Open the QEMU for Windows download page (QEMU is needed for the virtual-machine mode)
italian.OpenQemuPage=Apri la pagina per scaricare QEMU per Windows (QEMU serve per la modalità macchina virtuale)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; An upgrade replaces the runtime folder as a whole: a library the new build
; no longer ships must not stay behind next to the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
; The whole program folder, the licence texts checked above included.
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
; Setup is already elevated: starting the program as the same user avoids a
; second UAC prompt for an executable that requires administrator rights.
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent runascurrentuser
; The browser, on the other hand, opens as the user who started Setup.
Filename: "https://www.qemu.org/download/#windows"; Description: "{cm:OpenQemuPage}"; Flags: shellexec postinstall skipifsilent unchecked nowait runasoriginaluser

# Architecture

🇮🇹 [Versione italiana](architettura.md)

## Main flow (VM mode)

1. The user picks an ISO and a USB drive in the GUI.
2. The application asks for privileges (polkit on Linux, UAC on Windows).
3. The drive is unmounted / taken offline.
4. QEMU is started with the drive as `format=raw` and the ISO as a CD-ROM, UEFI firmware (OVMF).
5. The user completes the native installer inside the QEMU window.
6. When the virtual machine is closed, the drive is given back and its EFI partition
   is checked for `EFI\BOOT\BOOTX64.EFI` (see *Booting on other PCs* below).

## Modules

| Module | Responsibility |
|---|---|
| `__main__.py` | Entry point. Imports Qt lazily so `--help`-style use stays fast; handles `--version` and `--self-test` (see *Packaging*). |
| `selftest.py` | `--self-test`: proves a build of the program can start. |
| `resources/` | The application icon, shipped inside the package. |
| `gui/app.py` | The single window: form, log, progress bar, confirmations. |
| `gui/worker.py` | `QThread` that runs a backend and reports back through signals. |
| `core/disks.py` | Removable drive detection (`lsblk` on Linux, `Get-Disk` on Windows) and the checks that keep the program away from the wrong drive (see *Disk safety*). |
| `core/privileges.py` | Elevation: `pkexec`/`sudo` on Linux, UAC on Windows; how this build was started, to say how to restart it as administrator. |
| `core/proc.py` | The one way a program is started: on Windows, without a console window of its own. Every `subprocess` call in the package passes `proc.no_window_flags()`, and a test reads the source and fails on any call that does not. |
| `core/unmount.py` | Releases the target drive before it is written to. |
| `core/esp.py` | Checks, and repairs, `EFI\BOOT\BOOTX64.EFI` on a drive's EFI partition, for every mode: the loader names, the shim chain and the one rule for shim's `fbx64.efi` live here. |
| `core/fatimage.py` | Builds the 1.44 MB FAT12 image that carries VM mode's answer file. |
| `core/report.py` | The header of the log saved with **Salva registro…**. |
| `backends/base.py` | Types shared by every backend: request, settings, errors. |
| `backends/registry.py` | Which engine serves which mode, and that mode's requirements. The GUI asks here instead of importing backends one by one. |
| `backends/vm.py` | The QEMU engine (v0.1). |
| `backends/linux_offline.py` | Offline Debian/Ubuntu engine (v0.2): GPT, unsquashfs, chroot, removable UEFI GRUB. |
| `backends/windows_offline.py` | Offline Windows engine (v0.3, Windows hosts): diskpart, DISM, unattend.xml, SAN policy, bcdboot. |
| `backends/unattend.py` | Windows answer files, as pure functions: the one VM mode hands to Setup and the one written into an applied image. |
| `backends/windows_zones.py` | The IANA time zone names and the Windows time zone each belongs to. Generated from Unicode CLDR by `packaging/update_windows_zones.py`; not edited by hand. |

Backends never touch Qt and the GUI never runs a subprocess: everything crosses
through `InstallRequest` and the progress callback, so a command-line front end
could reuse the same engines later.

## QEMU choices

These are deliberate; please do not "optimise" them away without a hardware test.

| Choice | Why |
|---|---|
| UEFI (OVMF) firmware | The drive has to boot on modern machines. A per-run writable copy of `OVMF_VARS` keeps the boot entries the installer creates without touching the shared system file. The code image and the variable store are always taken as a **matched pair**, from `FIRMWARE_PAIRS` or from `SECURE_BOOT_FIRMWARE_PAIRS`: mixing a 4 MiB code image with a 2 MiB variable store produces a machine that will not boot, and the symptom looks nothing like the cause. |
| AHCI/SATA (`ide-hd`), not virtio | The Windows installer ships no virtio drivers, so a virtio drive is simply invisible to it. SATA is slower but works with every ISO. |
| `-boot once=d` | Windows setup reboots halfway through. Booting the ISO only the first time lets the second boot continue from the drive instead of restarting the installer. |
| `cache=none` | Nothing stays in a host cache that a sudden shutdown could lose. |
| `-cpu max` | Exposes the richest CPU model the accelerator can offer, including the instructions Windows 11 checks for. |
| User-mode networking | Lets the installer fetch updates and language packs without needing privileges for a bridge. |
| Optional TPM 2.0 | Windows 11 checks for TPM 2.0 and Secure Boot. When `swtpm` is installed the backend starts an emulated TPM in the per-run temporary directory and passes its socket to QEMU through `-tpmdev emulator` and `-device tpm-tis`. Without `swtpm` the command is unchanged and the registry bypass still works. |
| Optional Secure Boot | The other half of the Windows 11 check. When the user asks for it, the firmware pair comes from `SECURE_BOOT_FIRMWARE_PAIRS` instead and the machine gains `smm=on`, `-global driver=cfi.pflash01,property=secure,value=on` and `-global ICH9-LPC.disable_s3=1`: the firmware keeps the key store in SMRAM, so it is only tamper-proof while the code image stays read-only, and edk2 asks for S3 to be off with an SMM build. Asking for Secure Boot without the firmware installed is an **error, not a fallback** — the ordinary firmware would start, run for half an hour and then fail the very check the user asked to pass. A run with Secure Boot off keeps exactly the command line it had before. |
| Answer-file stick for Windows ISOs | Setup reads `autounattend.xml` from removable drives, so a read-only 1.44 MB FAT12 image built in Python is attached as `usb-storage`. It answers no question; it stops device encryption sealing BitLocker to the emulated TPM, turns hibernation off and sets SAN policy 4. A Windows ISO is recognised by its volume label (`CCCOMA_X64FRE_…`, `ESD-ISO`) or by `sources/` and `bootmgr` in its tree; when it is not recognised, the log says that no answer file was attached and what that means. `PortableOperatingSystem` is deliberately not set (KB 2778881). |
| Boot files checked afterwards | Boot entries the installer registers live in this run's copy of `OVMF_VARS`, which is thrown away. When QEMU exits cleanly the drive's ESP is mounted (udisks on Linux, an access path on Windows) and, if `EFI\BOOT\BOOTX64.EFI` is missing, the installed loader is copied there. Best effort: it reports, it never fails the run. QEMU exits the same way after a finished installation and after a window closed halfway, so the last line of the run is written from what was found on the drive, and a drive with nothing to boot is reported as an installation that was not completed. |

## Booting on other PCs

A PC that has no boot entry for a drive - every PC except the one that created the
entry - starts `EFI\BOOT\BOOTX64.EFI` from its EFI partition. Every mode relies on
that path and none writes a boot entry into the firmware of the machine running it:

- **Offline Debian/Ubuntu**: `grub-install --removable`, with `--uefi-secure-boot`
  when the image carries a signed shim and GRUB and its `grub-install` has that
  option (it is a Debian and Ubuntu addition, so `grub-install --help` is asked
  first); debconf answers (`force_efi_extra_removable`, `update_nvram=false`) keep
  the installed system's own upgrades the same; the initramfs is generic
  (`MODULES=most`, dracut `hostonly="no"`). Then the EFI partition is checked:
  `BOOTX64.EFI` has to be there and, when it is shim, `grubx64.efi` next to it,
  because that is where shim looks for it.
- **Offline Windows**: `bcdboot … /s S: /f UEFI`; with `/s` no entry is created.
- **VM mode**: whatever the installer did, then the check above. A missing
  `BOOTX64.EFI` is copied from the loader the installer registered: shim with its
  GRUB (also under openSUSE's names, `shim.efi` and `grub.efi`), a bare GRUB,
  systemd-boot or the Windows boot manager. What it loads is written first and
  `BOOTX64.EFI` last, each file complete before it gets its name, and nothing
  already in `EFI\BOOT` is overwritten.

shim's `fbx64.efi` follows one rule in every mode (`core/esp.py`). Started as
`BOOTX64.EFI` with `fbx64.efi` beside it, shim runs that instead of GRUB, and it
registers a boot entry in the firmware of whatever PC the drive is plugged into. So
it is removed when the drive starts without it (`grubx64.efi` is next to
`BOOTX64.EFI`, or `BOOTX64.EFI` is not shim), and kept when it is what starts the
drive: a stock Ubuntu or Fedora installation has shim as `BOOTX64.EFI` and GRUB only
in `EFI\<vendor>\`, where nothing but `fbx64.efi` knows to look.

## Disk safety

- Only USB drives are listed, and never one the running system uses: on Linux a disk
  holding `/`, `/boot`, swap or a live session's medium (through LVM and LUKS too),
  on Windows the boot and system disks.
- Before the confirmation dialog: the drive holding the ISO is refused, and so is a
  drive smaller than three times the ISO (never less than 16 GB, 32 GB for offline
  Windows).
- Right before a backend releases and erases the drive, `disks.ensure_unchanged()`
  reads it again and stops if the device now names a different drive (serial, size
  or model changed) or is gone.

## Privilege handling

Only the command that touches the disk is elevated, not the whole application.
`pkexec` is preferred on Linux because it prompts graphically, but it clears the
environment — which would leave QEMU without a display — so `DISPLAY`,
`XAUTHORITY`, `WAYLAND_DISPLAY` and `XDG_RUNTIME_DIR` are re-injected through
`env` on the far side. `sudo -E` is the fallback.

On Windows the command is wrapped in a PowerShell `Start-Process -Verb RunAs
-Wait`, which raises the UAC prompt. `-Wait` is not optional: the caller treats
the returned command as the installation itself, so it has to block until the
real process exits.

The offline modes cannot elevate one command at a time: they mount, format and
write the drive's partitions over many commands, so the whole program has to run
as root or administrator, and `host_problem()` refuses the mode before the
confirmation dialog otherwise. The message says how to restart *this* build,
which `privileges.launch_method()` works out:

| Started from | Detected by | Advice |
|---|---|---|
| AppImage | `APPIMAGE` is set (by the AppImage runtime, to the file's real path) and the interpreter runs from inside `APPDIR` | `sudo -E` followed by that path, shell-quoted |
| Windows executable | `sys.frozen` on Windows | **Esegui come amministratore**, or the Start-menu entry when installed; its manifest already asks for elevation at every start, so this only shows if that was bypassed |
| Installed command (`.deb`, pip) | `sys.argv[0]` is the `install-os-in-usb` command | Linux: `sudo -E install-os-in-usb`, or `pkexec env` with the display variables above; Windows: the command's full path in an administrator PowerShell |
| Anything else (source checkout) | — | the generic "as root" / "as administrator" text |

Both AppImage variables reach every child of an AppImage, so a shell opened in
an AppImage terminal has them too; the interpreter's location is what proves the
AppImage is this program. Likewise a command that merely exists on the `PATH`
does not count: from a source checkout it is another, possibly older, copy.
`sudo` and `pkexec` both reset `PATH`, so the bare command name is only shown
when it lives in `/usr/bin` or `/bin`; a virtual environment's command is shown
with its full path. `pkexec` also resets `HOME`, so it is only offered for the
AppImage and a command in `/usr/bin` or `/bin`, which do not depend on the
user's home. The same advice, on one line, is the detail of the
**Privilegi di amministratore** requirement.

## Giving the drive back

Releasing the drive is undone where the platform needs it. On Windows the disk
was taken offline, and a disk left offline stays invisible in Explorer — which
looks exactly like a drive the program destroyed, so `restore_disk()` brings it
back online in a `finally` block, whether the installation succeeded, failed or
was cancelled. On Linux there is nothing to undo: unmounted partitions are the
expected end state. `restore_disk()` reports problems rather than raising them,
because a failure to tidy up must never mask the result of the installation.

## Offline modes

- **Debian/Ubuntu** (Linux hosts): GPT partitioning (ESP + root), `unsquashfs` of the
  live filesystem, chroot for user/locale/timezone, live layer removed, generic
  initramfs, removable UEFI GRUB.
- **Windows** (Windows hosts): `diskpart` (GPT: ESP, MSR, NTFS), `Mount-DiskImage` and
  `DISM /Apply-Image` of one edition of `install.wim`/`install.esd`,
  `Windows\Panther\unattend.xml` for the account and settings, `DISM /Apply-Unattend`
  for the SAN policy, `bcdboot` for the boot files. On Linux hosts the image could be
  applied with wimlib, but writing the BCD store without `bcdboot` is still open.

## Packaging

From v0.4 the program ships as packages, so users need neither Python nor pip:

| Package | File |
|---|---|
| Windows installer | `install-os-in-usb-<ver>-setup.exe` |
| Windows portable | `install-os-in-usb-<ver>-windows-x64.zip` |
| AppImage | `install-os-in-usb-<ver>-x86_64.AppImage` |
| Debian package | `install-os-in-usb_<ver>_all.deb` |

`<ver>` is `[project].version` in `pyproject.toml`, the same as `__version__`.

**Resources.** `install_os_in_usb/resources/` is a Python package that holds the
icon: `icon.svg` is the source, and `icon-256.png` and the multi-size `icon.ico`
are rendered from it by `packaging/render_icons.py` and committed, so no build
needs Qt's SVG support. The files are declared as package data in
`pyproject.toml` and always read through `importlib.resources`
(`resources.read_bytes()`), never through `__file__`, so they load the same way
from a checkout, a wheel, a frozen Windows build or an AppImage. A freezing tool
has to be told to include the package's data files.

**Desktop integration.** `packaging/linux/` holds the desktop entry and the
AppStream metainfo. Both, and the installed icon, are named after the
reverse-DNS id `io.github.hackinglabs_stack.InstallOsInUsb` (`resources.APP_ID`;
AppStream ids allow no dashes). The entry runs `install-os-in-usb`, the console
script every installed copy provides.

**The `--version` / `--self-test` contract.** Every package is checked through
these two options, so they are a stable interface:

- `--version` prints exactly `install-os-in-usb <version>` and exits 0, without
  importing Qt.
- `--self-test` imports every module in `selftest.MODULES` (listed by name, so a
  freezing tool that follows imports sees each one and a module missing from a
  build is reported by name), runs each mode's read-only requirement check,
  builds the main window on Qt's `offscreen` platform (set when
  `QT_QPA_PLATFORM` is unset) and checks the window icon loaded. It prints a few
  lines ending in `OK` and exits 0; on any failure it prints the traceback and
  `self-test FALLITO` and exits 1. Nothing touches a disk.

A windowed Windows build has no console. Started straight from a terminal,
`sys.stdout` is `None` and both options print nothing; with the output redirected
to a file or a pipe they print as usual, which is how the Windows workflow reads
`--version`. Either way the exit code tells the result.

**Package workflows.** Each package has its own GitHub Actions workflow, with the
same shape:

- On a pull request that touches `src/`, `packaging/`, `pyproject.toml` or the
  workflow itself (and on demand), it builds the package and smoke-tests the
  finished file rather than the source tree: `--version` must print the version
  in `pyproject.toml`, and `--self-test` must exit 0 with
  `QT_QPA_PLATFORM=offscreen`. The file is kept as a workflow artifact.
- When a release is published, it first checks that the tag matches the package
  version, as the PyPI workflow does, and only then attaches the file to the
  release with `gh release upload --clobber`. Only the job that uploads gets
  `contents: write`; everything else runs with `contents: read`.

**Bundled and not bundled.** The Windows builds and the AppImage carry their own
Python and PySide6 (only QtCore, QtGui and QtWidgets are used at run time). The
`.deb` is architecture-independent and relies on the distribution's Python 3 and
PySide6, which apt installs with it. No package bundles the programs the modes
drive; they are looked up on the `PATH` at run time, as from a source checkout:

- VM mode: `qemu-system-x86_64`, the OVMF firmware under `/usr/share` on Linux,
  optionally `swtpm`. On Windows QEMU is also looked for in
  `C:\Program Files\qemu`.
- Offline Debian/Ubuntu: `wipefs`, `parted`, `udevadm`, `mkfs.vfat`, `mkfs.ext4`,
  `unsquashfs`, `blkid`, `mount`, `umount`, `chroot`, and root.
- Offline Windows: `diskpart`, `dism`, `bcdboot` and `powershell`, which come
  with Windows, and administrator rights. The Windows executable asks for them at
  every start (`requireAdministrator` in its manifest).

They stay out on purpose: QEMU and the firmware are large, follow their own
releases and security fixes, and the firmware paths are specific to each
distribution; the Linux tools are part of any system that can run the mode.

## Testing

Tests must never need a real disk, root privileges or the network. External
commands are replaced with fakes, and the GUI tests run on Qt's `offscreen`
platform. What this cannot cover is whether a drive produced by the VM backend
actually boots on real hardware: that is what the hardware report template in
the issue tracker is for.

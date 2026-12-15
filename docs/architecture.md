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
| `__main__.py` | Entry point. Imports Qt lazily so `--help`-style use stays fast. |
| `gui/app.py` | The single window: form, log, progress bar, confirmations. |
| `gui/worker.py` | `QThread` that runs a backend and reports back through signals. |
| `core/disks.py` | Removable drive detection (`lsblk` on Linux, `Get-Disk` on Windows) and the checks that keep the program away from the wrong drive (see *Disk safety*). |
| `core/privileges.py` | Elevation: `pkexec`/`sudo` on Linux, UAC on Windows. |
| `core/unmount.py` | Releases the target drive before it is written to. |
| `core/esp.py` | Checks, and repairs, `EFI\BOOT\BOOTX64.EFI` on a drive's EFI partition. |
| `core/fatimage.py` | Builds the 1.44 MB FAT12 image that carries VM mode's answer file. |
| `core/report.py` | The header of the log saved with **Salva registro…**. |
| `backends/base.py` | Types shared by every backend: request, settings, errors. |
| `backends/registry.py` | Which engine serves which mode, and that mode's requirements. The GUI asks here instead of importing backends one by one. |
| `backends/vm.py` | The QEMU engine (v0.1). |
| `backends/linux_offline.py` | Offline Debian/Ubuntu engine (v0.2): GPT, unsquashfs, chroot, removable UEFI GRUB. |
| `backends/windows_offline.py` | Offline Windows engine (v0.3, Windows hosts): diskpart, DISM, unattend.xml, SAN policy, bcdboot. |
| `backends/unattend.py` | Windows answer files, as pure functions: the one VM mode hands to Setup and the one written into an applied image. |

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

| Answer-file stick for Windows ISOs | Setup reads `autounattend.xml` from removable drives, so a read-only 1.44 MB FAT12 image built in Python is attached as `usb-storage`. It answers no question; it stops device encryption sealing BitLocker to the emulated TPM, turns hibernation off and sets SAN policy 4. A Windows ISO is recognised by its volume label (`CCCOMA_X64FRE_…`, `ESD-ISO`) or by `sources/` and `bootmgr` in its tree. `PortableOperatingSystem` is deliberately not set (KB 2778881). |
| Boot files checked afterwards | Boot entries the installer registers live in this run's copy of `OVMF_VARS`, which is thrown away. After a successful run the drive's ESP is mounted (udisks on Linux, an access path on Windows) and, if `EFI\BOOT\BOOTX64.EFI` is missing, the installed loader is copied there. Best effort: it reports, it never fails the run. |

## Booting on other PCs

A PC that has no boot entry for a drive - every PC except the one that created the
entry - starts `EFI\BOOT\BOOTX64.EFI` from its EFI partition. Every mode relies on
that path and none writes a boot entry into the firmware of the machine running it:

- **Offline Debian/Ubuntu**: `grub-install --removable`, with `--uefi-secure-boot`
  when the image carries a signed shim and GRUB; debconf answers
  (`force_efi_extra_removable`, `update_nvram=false`) keep the installed system's own
  upgrades the same; shim's `fbx64.efi`, which would register an entry on every PC,
  is removed; the initramfs is generic (`MODULES=most`, dracut `hostonly="no"`).
- **Offline Windows**: `bcdboot … /s S: /f UEFI`; with `/s` no entry is created.
- **VM mode**: whatever the installer did, then the check above.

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

## Testing

Tests must never need a real disk, root privileges or the network. External
commands are replaced with fakes, and the GUI tests run on Qt's `offscreen`
platform. What this cannot cover is whether a drive produced by the VM backend
actually boots on real hardware: that is what the hardware report template in
the issue tracker is for.

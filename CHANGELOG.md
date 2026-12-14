# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/). Every entry credits the people who did
the work.

## [Unreleased]

Planned work is tracked in the
[milestones](https://github.com/hackinglabs-stack/install-os-in-usb/milestones).

### Added

- **The package is on PyPI**: `pip install install-os-in-usb`. It installs the
  program, not the system tools it drives — QEMU, the UEFI firmware and the rest
  still have to be installed separately, and the self-contained packages arrive
  with v0.4.

### Changed

- The project is ready to be published on PyPI. The licence is declared as an SPDX
  expression rather than the deprecated classifier, the README links and images are
  absolute so the PyPI page renders them, the Python versions and the changelog,
  documentation and source URLs are declared, and the distributions pass
  `twine check --strict`. A `Publish to PyPI` workflow uploads them through Trusted
  Publishing, with no API token stored anywhere; it refuses to publish when the tag
  and the version in `pyproject.toml` disagree, and it can be run by hand against
  TestPyPI first. Publishing on PyPI is on hold until v0.4 brings the AppImage, the
  `.deb` and the Windows installer, so the workflow is manual for now and nothing
  fires when a release is published.

## [0.2.0] – 2026-12-14

**Beta.** The program erases the drive you point it at and has not yet been run on
real hardware by anyone. Use it only with drives and data you can afford to lose,
and please [report what happens](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1).

### Added

- **Offline Debian/Ubuntu mode**, the engine behind this release, by
  [@flaviomartil](https://github.com/flaviomartil)
  ([#7](https://github.com/hackinglabs-stack/install-os-in-usb/pull/7), closes
  [#5](https://github.com/hackinglabs-stack/install-os-in-usb/issues/5)). The live
  system inside the ISO is written straight onto the drive, with no virtual machine:
  ISO9660 reading without mounting the image, GPT partitioning (ESP + ext4 root),
  `unsquashfs` extraction, account and locale configuration through a chroot, removal
  of the live layer, an `fstab` written by UUID, and a removable UEFI GRUB so the
  drive boots on machines it has never seen. The work directory is placed next to the
  ISO and the free space is checked **before** the drive is touched, so a disk that is
  too small fails while everything is still intact.
- **The offline mode is reachable from the interface**
  ([#14](https://github.com/hackinglabs-stack/install-os-in-usb/issues/14)). Choosing
  it replaces the virtual machine options with the account form — name, user name,
  password, computer name, system language and time zone — and **Controlla requisiti**
  now reports the tools of whichever mode is selected. A password is required: without
  one the account would be created locked.
- `backends/registry.py`, which maps a mode to its engine and its requirements, so the
  window no longer imports backends one by one and v0.3 is one entry rather than a
  change to `gui/app.py`.
- **VM mode: optional Secure Boot firmware**, the other half of the Windows 11
  requirement after the TPM. A checkbox in the advanced options picks a
  Secure-Boot-capable OVMF pair, turns on System Management Mode and protects the
  firmware code image, so Windows 11 installs without the registry bypass. Off by
  default; asking for it without the firmware installed stops the run immediately with
  the package to install, instead of failing half an hour later.
  ([#12](https://github.com/hackinglabs-stack/install-os-in-usb/issues/12))
- A beta notice in the window itself, above everything else, stating the version and
  that the program has not been tested on real hardware.

### Fixed

- The ESP is mounted **after** the system is extracted. Mounting it first left a FAT32
  filesystem inside the tree `unsquashfs` unpacks into; a vfat filesystem cannot hold
  Unix ownership or permissions, so an image carrying a `/boot/efi` entry could make
  `unsquashfs` exit non-zero at around 70%, with the drive already wiped and formatted.
- Seven tests built their expected paths with a forward slash while the code builds
  them with `os.path.join`, which turned the Windows CI job red.

### Notes

- Nothing in this release has been run on real hardware. The command lines and the
  orchestration are covered by 228 tests, none of which needs a real drive, root or a
  network.

## [0.1.0] – 2026-12-13

First public pre-release: **VM mode**. Experimental — it has not been tested on
real hardware yet ([#1](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1)),
so never point it at a drive whose contents matter.

### Added

- Graphical interface (PySide6): ISO and drive selection, requirements check,
  advanced options (memory, CPUs, verbose log), erase confirmation, progress, cancel.
- Removable drive detection on Linux (`lsblk`) and Windows (`Get-Disk`).
- **VM mode**: the operating system's own installer runs inside QEMU with the USB
  drive attached as a raw disk, on UEFI firmware (OVMF) with a per-run copy of the
  variable store.
- Privilege elevation only for the command that touches the disk: `pkexec`/`sudo`
  on Linux, UAC on Windows.
- The drive is released before the run and given back afterwards, including taking
  a Windows disk offline and back online.
- Optional emulated **TPM 2.0** through `swtpm`, so Windows 11 installs without the
  registry bypass
  ([#6](https://github.com/hackinglabs-stack/install-os-in-usb/pull/6), by
  [@flaviomartil](https://github.com/flaviomartil)).
- Bilingual documentation (English/Italian), contributing guide, code of conduct,
  security policy, issue and pull request templates.
- CI on Ubuntu and Windows, Python 3.11 and 3.12.

### Contributors

Thank you to [@flaviomartil](https://github.com/flaviomartil), the project's first
external contributor.

[Unreleased]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hackinglabs-stack/install-os-in-usb/releases/tag/v0.1.0

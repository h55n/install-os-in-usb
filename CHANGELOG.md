# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/). Every entry credits the people who did
the work.

## [Unreleased]

Planned work is tracked in the
[milestones](https://github.com/hackinglabs-stack/install-os-in-usb/milestones).

### Added

- **VM mode: optional Secure Boot firmware**, the other half of the Windows 11
  requirement after the TPM. A new checkbox in the advanced options picks a
  Secure-Boot-capable OVMF pair, turns on System Management Mode and protects the
  firmware code image, so Windows 11 installs without the registry bypass. Off by
  default; asking for it without the firmware installed stops the run immediately
  with the package to install, instead of failing half an hour later.
  ([#12](https://github.com/hackinglabs-stack/install-os-in-usb/issues/12))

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

[Unreleased]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/hackinglabs-stack/install-os-in-usb/releases/tag/v0.1.0

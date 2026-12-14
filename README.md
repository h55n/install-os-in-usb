# Install OS in USB

[![CI](https://github.com/hackinglabs-stack/install-os-in-usb/actions/workflows/ci.yml/badge.svg)](https://github.com/hackinglabs-stack/install-os-in-usb/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/hackinglabs-stack/install-os-in-usb?include_prereleases)](https://github.com/hackinglabs-stack/install-os-in-usb/releases)
[![License: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/LICENSE)
[![Good first issues](https://img.shields.io/github/issues/hackinglabs-stack/install-os-in-usb/good%20first%20issue?color=7057ff&label=good%20first%20issues)](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.md)

🇮🇹 [Versione italiana](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/README.it.md)

Install a complete operating system (Windows or Linux) on an external USB drive
starting from an ISO file, from Windows 11 or Ubuntu/Debian, with a graphical interface.

> ## ⚠ BETA — v0.2.0, under development and testing
>
> **This program erases the drive you point it at, and it has not yet been run on
> real hardware by anyone.** Use it only with drives and data you can afford to
> lose, and keep a backup. Every run is a test; if something goes wrong, please
> [tell us about it](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1)
> — that is exactly what this stage is for.
>
> What works today: **VM mode** (any ISO, with optional emulated TPM 2.0 and Secure
> Boot for Windows 11) and **offline Debian/Ubuntu mode** (no virtual machine).
> The offline Windows mode is not written yet; it arrives with v0.3.

## Goal

1. Open the program.
2. Pick the ISO file (Windows 10/11, Ubuntu, Debian, other distributions).
3. Pick the target USB drive.
4. Follow the installation in a window: language, user, password, and so on.
5. When it finishes, the USB drive boots on any (UEFI) PC.

## Preview

> Demo images rendered from the interface with simulated data.

| Start: pick ISO and drive | Installation in progress (VM mode) |
|---|---|
| ![Start](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/anteprima-1-avvio.png) | ![Installing](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/anteprima-2-installazione.png) |

| Installation finished | Offline Debian/Ubuntu mode: the account to create |
|---|---|
| ![Finished](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/anteprima-3-completata.png) | ![Offline mode](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/anteprima-4-offline.png) |

## How it works

Two modes, one that works for every system and one optimised per distribution:

| Mode | Supported systems | How |
|---|---|---|
| **VM** (generic engine) | Any ISO | Runs the native installer inside QEMU, with the USB drive passed through as a raw physical disk. The installation happens inside the program's window. |
| **Offline** (fast) | Debian/Ubuntu (Windows in v0.3) | Extracts the system from the ISO straight onto the drive and configures user, language and bootloader without a virtual machine. Pick the mode, fill in the account form, and the drive is written directly. |

## Requirements

- **Linux host** (Ubuntu 22.04+ / Debian 12+): Python 3.11+, `qemu-system-x86`, `ovmf`, `wimtools`, `squashfs-tools`, `parted`, `polkit`. Optional: `swtpm` for Windows 11.
- **Windows 11 host**: Python 3.11+, QEMU for Windows, wimlib (binaries). Requires administrator privileges.

## Installation

```bash
pip install install-os-in-usb
install-os-in-usb                # or: python -m install_os_in_usb
```

[![PyPI](https://img.shields.io/pypi/v/install-os-in-usb)](https://pypi.org/project/install-os-in-usb/)

This installs the program, **not** the system tools it drives. QEMU, the UEFI
firmware and the rest of the list above still have to be installed separately;
the **Controlla requisiti** button tells you what is missing. Self-contained
packages — an AppImage, a `.deb` and a Windows installer — arrive with v0.4.

## Installation (from source, for development)

```bash
git clone https://github.com/hackinglabs-stack/install-os-in-usb.git
cd install-os-in-usb
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
install-os-in-usb                # or: python -m install_os_in_usb
```

## Project layout

```
src/install_os_in_usb/
├── __main__.py        # entry point
├── gui/               # PySide6 (Qt) interface
├── core/              # disk detection, ISO handling, privileges, logging
└── backends/          # installation engines: vm (QEMU), linux_offline, windows_offline
docs/                  # technical documentation and roadmap
tests/                 # automated tests
```

## Roadmap

- [x] **v0.1** – GUI, USB drive detection, ISO selection, installation via QEMU (any OS), optional TPM 2.0 and Secure Boot — [polish in progress](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/5)
- [x] **v0.2** – Offline mode for Debian/Ubuntu with user creation, reachable from the interface
- [ ] **[v0.3](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/2)** – Offline mode for Windows 11 (wimlib + boot files + unattend.xml)
- [ ] **[v0.4](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/3)** – Packages: AppImage/.deb for Linux, installer for Windows
- [ ] **[v0.5](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/4)** – Interface internationalisation (Italian and English) and visual redesign
- [ ] **v1.0** – First stable release

## Using VM mode

1. Install the requirements listed above.
2. Start the program and press **Controlla requisiti** to check that QEMU and the
   UEFI firmware were found.
3. Pick the ISO and the target drive, then press **Avvia installazione** and type
   the confirmation word: everything on that drive is about to be destroyed.
4. The installer of the chosen operating system opens in a QEMU window. Complete
   it as you would on a normal PC.
5. Close the virtual machine when the installation has finished. The drive now
   boots on other (UEFI) machines.

**Windows 11 ISOs** need a TPM 2.0 **and Secure Boot**. When `swtpm` is installed
(Debian/Ubuntu: `sudo apt install swtpm`) the virtual machine provides an emulated
TPM automatically. For Secure Boot, tick **Secure Boot** in the advanced options:
the virtual machine then uses a Secure-Boot-capable UEFI firmware (Debian/Ubuntu:
`sudo apt install ovmf`). With both in place, Windows 11 installs without the
`Shift+F10` registry bypass; without them, the bypass still works.

## Using offline Debian/Ubuntu mode

Faster than VM mode, because nothing is emulated: the live system inside the ISO
is written straight onto the drive. **Linux host only**, and it needs root.

1. Install the tools: `sudo apt install parted dosfstools e2fsprogs squashfs-tools util-linux udev`
2. Start the program and pick **Offline Debian/Ubuntu (senza macchina virtuale)**
   in the mode box. The account form replaces the virtual machine options.
3. Fill in the name, user name, password, computer name, system language and time
   zone. These are what the installed system will have — nothing asks again later,
   because there is no installer to ask. A password is required: without one the
   account is created locked and nobody can log in.
4. Pick the ISO (a Debian or Ubuntu **live** image, the kind that contains
   `casper/filesystem.squashfs` or `live/filesystem.squashfs`) and the drive, then
   press **Avvia installazione** and type the confirmation word.
5. The drive is partitioned (GPT: an ESP plus an ext4 root), the system is
   extracted, the live layer is removed and a removable UEFI GRUB is installed, so
   the drive boots on machines it has never seen.

Pressing **Controlla requisiti** reports this mode's own tools, not QEMU's: the
check follows whichever mode is selected.

## Warnings

- **The program completely erases the target USB drive.** Always double-check which drive you selected.
- The Windows ISO must be obtained legally from Microsoft; this project does not distribute any operating system.
- Running Windows from a USB drive (formerly "Windows To Go") is no longer officially supported by Microsoft: it can work, but without guarantees.

## Contributing

Contributions are welcome, from a one-line fix to a whole backend.

- Read the **[contributing guide](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.md)** for the development setup, how to test
  safely against a loopback file instead of a real disk, and how to open a pull request.
- Good entry points are issues labelled
  [`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)
  and [`help wanted`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/help%20wanted).
- **Reports from real hardware are just as valuable as code**: use the
  [hardware report template](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml)
  to tell us whether a drive booted on your machine.

### Where help is needed right now

| You know… | Good place to start |
|---|---|
| Nothing in particular yet | [Record a demo GIF](https://github.com/hackinglabs-stack/install-os-in-usb/issues/13) · [Test on real hardware](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1) |
| Python | [Refuse drives that are too small](https://github.com/hackinglabs-stack/install-os-in-usb/issues/3) · [swtpm fallback](https://github.com/hackinglabs-stack/install-os-in-usb/issues/8) · [Give the drive back on cancel](https://github.com/hackinglabs-stack/install-os-in-usb/issues/9) |
| Qt / PySide6 | [Save-log button](https://github.com/hackinglabs-stack/install-os-in-usb/issues/4) · [Translations with Qt Linguist](https://github.com/hackinglabs-stack/install-os-in-usb/issues/18) |
| Windows internals | [BitLocker and the emulated TPM](https://github.com/hackinglabs-stack/install-os-in-usb/issues/11) · [Skip the emulated TPM on Windows hosts](https://github.com/hackinglabs-stack/install-os-in-usb/issues/10) · [Offline Windows backend](https://github.com/hackinglabs-stack/install-os-in-usb/issues/15) |
| Linux internals | [Real extraction progress](https://github.com/hackinglabs-stack/install-os-in-usb/issues/19) · [Account validation and groups](https://github.com/hackinglabs-stack/install-os-in-usb/issues/20) · [ISO9660 reader limits](https://github.com/hackinglabs-stack/install-os-in-usb/issues/21) |
| Packaging | [AppImage/.deb](https://github.com/hackinglabs-stack/install-os-in-usb/issues/16) · [Windows installer](https://github.com/hackinglabs-stack/install-os-in-usb/issues/17) |

Every pull request gets a first answer within two days, and every merged
contribution is credited — see [How pull requests are handled](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.md#how-pull-requests-are-handled).

Everyone taking part is expected to follow our [Code of Conduct](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CODE_OF_CONDUCT.md).

## Contributors

Thank you to everyone who helps build this project. Code, documentation,
translations and hardware reports all count.

| Contributor | Contributions |
|---|---|
| [@flaviomartil](https://github.com/flaviomartil) | Emulated TPM 2.0 for Windows 11 ([#6](https://github.com/hackinglabs-stack/install-os-in-usb/pull/6)) · **the whole offline Debian/Ubuntu backend** ([#7](https://github.com/hackinglabs-stack/install-os-in-usb/pull/7)), the engine behind v0.2 |

Maintained by [Hacking Labs APS](https://github.com/hackinglabs-stack).

## License

This project is released under the **GNU General Public License v3.0**.
See the [LICENSE](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/LICENSE) file.

Copyright © 2026 Hacking Labs APS

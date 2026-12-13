# Install OS in USB

🇮🇹 [Versione italiana](README.it.md)

Install a complete operating system (Windows or Linux) on an external USB drive
starting from an ISO file, from Windows 11 or Ubuntu/Debian, with a graphical interface.

> **Status:** pre-alpha. VM mode (v0.1) is implemented and needs testing on real
> hardware; the offline modes are not written yet. Treat every run as experimental
> and never point it at a drive whose contents matter.

## Goal

1. Open the program.
2. Pick the ISO file (Windows 10/11, Ubuntu, Debian, other distributions).
3. Pick the target USB drive.
4. Follow the installation in a window: language, user, password, and so on.
5. When it finishes, the USB drive boots on any (UEFI) PC.

## Preview

> Demo images rendered from the interface with simulated data.

| Start: pick ISO and drive | Installation in progress (VM mode) | Installation finished (offline mode) |
|---|---|---|
| ![Start](docs/img/anteprima-1-avvio.png) | ![Installing](docs/img/anteprima-2-installazione.png) | ![Finished](docs/img/anteprima-3-completata.png) |

## How it works

Two modes, one that works for every system and one optimised per distribution:

| Mode | Supported systems | How |
|---|---|---|
| **VM** (generic engine) | Any ISO | Runs the native installer inside QEMU, with the USB drive passed through as a raw physical disk. The installation happens inside the program's window. |
| **Offline** (fast) | Debian/Ubuntu, then Windows | Extracts the system from the ISO straight onto the drive and configures user, language and bootloader without a virtual machine. |

## Requirements

- **Linux host** (Ubuntu 22.04+ / Debian 12+): Python 3.11+, `qemu-system-x86`, `ovmf`, `wimtools`, `squashfs-tools`, `parted`, `polkit`. Optional: `swtpm` for Windows 11.
- **Windows 11 host**: Python 3.11+, QEMU for Windows, wimlib (binaries). Requires administrator privileges.

## Installation (development)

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

- [x] **v0.1** – GUI, USB drive detection, ISO selection, installation via QEMU (any OS)
- [ ] **v0.2** – Offline mode for Debian/Ubuntu with user creation
- [ ] **v0.3** – Offline mode for Windows 11 (wimlib + boot files + unattend.xml)
- [ ] **v0.4** – Packages: AppImage/.deb for Linux, installer for Windows
- [ ] **v0.5** – Interface internationalisation (Italian and English) and visual redesign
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

**Windows 11 ISOs** need a TPM 2.0. When `swtpm` is installed (Debian/Ubuntu:
`sudo apt install swtpm`) the virtual machine provides an emulated one
automatically; without it, use the usual `Shift+F10` registry bypass.

## Warnings

- **The program completely erases the target USB drive.** Always double-check which drive you selected.
- The Windows ISO must be obtained legally from Microsoft; this project does not distribute any operating system.
- Running Windows from a USB drive (formerly "Windows To Go") is no longer officially supported by Microsoft: it can work, but without guarantees.

## Contributing

Contributions are welcome, from a one-line fix to a whole backend.

- Read the **[contributing guide](CONTRIBUTING.md)** for the development setup, how to test
  safely against a loopback file instead of a real disk, and how to open a pull request.
- Good entry points are issues labelled
  [`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)
  and [`help wanted`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/help%20wanted).
- **Reports from real hardware are just as valuable as code**: use the
  [hardware report template](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml)
  to tell us whether a drive booted on your machine.

Everyone taking part is expected to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## License

This project is released under the **GNU General Public License v3.0**.
See the [LICENSE](LICENSE) file.

Copyright © 2026 Hacking Labs APS

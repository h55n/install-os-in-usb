"""Installation engines.

Each backend exposes a class with a ``run(iso, disk, options, progress)`` method.
- vm: runs the native installer inside QEMU with the USB drive attached as a physical disk.
- linux_offline: direct extraction of Debian/Ubuntu live systems (v0.2).
- windows_offline: applies install.wim/esd with DISM and writes the boot files with bcdboot
  (v0.3, Windows hosts).
Shared by the Windows paths: unattend (answer files).
"""

"""Detection of removable/USB drives on Linux and Windows, and the checks that
keep the program away from the wrong one.

Three rules, in the order the user meets them:

* **Never offer the system's own disk.**  A disk that holds ``/``, ``/boot``,
  swap or the medium a live system booted from is left out of the list on
  Linux; on Windows the boot and system disks are.  Booting the computer from
  a USB stick is exactly when such a disk is also a USB disk.
* **Never erase the drive the ISO is read from**, and refuse a drive too small
  for what is about to be installed on it.  Both are checked before the
  confirmation dialog, while nothing has happened yet.
* **Make sure the device is still the drive the user picked**, right before it
  is erased: device names are reassigned when drives come and go.
"""

from __future__ import annotations

import json
import math
import os
import platform
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass

from install_os_in_usb.backends.base import BackendError, DiskIdentity, InstallMode
from install_os_in_usb.core import proc

GB = 1_000_000_000

# Mount points that make a disk part of the running system.  The live-media
# entries are where Debian (live-boot), Ubuntu (casper), Fedora (dracut) and
# Arch mount the stick a live session was started from.
SYSTEM_MOUNTPOINTS: frozenset[str] = frozenset(
    {
        "/",
        "/boot",
        "/boot/efi",
        "/efi",
        "/usr",
        "/var",
        "[SWAP]",
        "/run/live/medium",
        "/lib/live/mount/medium",
        "/cdrom",
        "/run/initramfs/live",
        "/run/archiso/bootmnt",
    }
)

# The smallest drive worth erasing for each mode, whatever the ISO size, as
# the size printed on the drive.  Windows needs more room than a Linux system
# once it is unpacked.
_MIN_DISK_GB = {InstallMode.WINDOWS_OFFLINE: 32}
_DEFAULT_MIN_DISK_GB = 16
# A stick sold as "16 GB" reports less than 16e9 bytes (15.4-15.9e9 is
# typical), so the floor accepts anything a shop would sell as that size.
_LABEL_TOLERANCE = 0.9
# An installed system is larger than the compressed image it came from.
_ISO_SIZE_FACTOR = 3

_TIMEOUT_S = 30

# Device-mapper stacks (LUKS on LVM on RAID...) are shallow; this only stops
# a malformed sysfs from looping forever.
_MAX_STACK_DEPTH = 8


@dataclass(frozen=True)
class Disk:
    device: str  # e.g. /dev/sdb or \\.\PhysicalDrive2
    model: str
    size_gb: float
    removable: bool
    size_bytes: int = 0
    serial: str = ""

    def identity(self) -> DiskIdentity:
        """What :func:`ensure_unchanged` compares right before erasing."""
        size = self.size_bytes or int(self.size_gb * GB)
        return DiskIdentity(model=self.model, size_bytes=size, serial=self.serial)


def list_removable_disks() -> list[Disk]:
    system = platform.system()
    if system == "Linux":
        return _linux_disks()
    if system == "Windows":
        return _windows_disks()
    return []


# ----------------------------------------------------------------------
# Linux
# ----------------------------------------------------------------------
def _flag(value: object) -> bool:
    """lsblk prints booleans as JSON true/false, older versions as "1"/"0"."""
    if isinstance(value, str):
        return value.strip() not in ("", "0", "false")
    return bool(value)


def _mountpoints(node: dict) -> list[str]:
    """Every mount point of one lsblk node, whichever lsblk wrote it."""
    found = [p for p in node.get("mountpoints") or [] if p]
    single = node.get("mountpoint")
    if single:
        found.append(single)
    return found


def holds_system_mount(node: dict) -> bool:
    """True when ``node`` or anything below it (partitions, LVM, LUKS) is in use
    by the running system."""
    if any(point in SYSTEM_MOUNTPOINTS for point in _mountpoints(node)):
        return True
    return any(holds_system_mount(child) for child in node.get("children") or [])


def _lsblk_tree() -> list[dict]:
    """The block device tree with every mount point of every device.

    MOUNTPOINT alone shows one mount point per device: a btrfs partition
    mounted at / and /home may show only /home.  MOUNTPOINTS (util-linux
    2.37+) has them all; older lsblk rejects the column, so it is asked for
    first and dropped when refused.
    """
    columns = "NAME,MODEL,SIZE,RM,TRAN,TYPE,SERIAL,MOUNTPOINT"
    for extra in (",MOUNTPOINTS", ""):
        try:
            out = subprocess.run(
                ["lsblk", "-J", "-b", "-o", columns + extra],
                capture_output=True, text=True, check=True, timeout=_TIMEOUT_S,
                creationflags=proc.no_window_flags(),
            ).stdout
            return json.loads(out).get("blockdevices", [])
        except subprocess.CalledProcessError:
            continue
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            return []
    return []


def _linux_disks() -> list[Disk]:
    tree = _lsblk_tree()
    disks: list[Disk] = []
    for dev in tree:
        if dev.get("type") != "disk":
            continue
        is_usb = dev.get("tran") == "usb" or _flag(dev.get("rm"))
        if not is_usb or holds_system_mount(dev):
            continue
        size = int(dev.get("size") or 0)
        disks.append(Disk(
            device=f"/dev/{dev['name']}",
            model=(dev.get("model") or "Sconosciuto").strip(),
            size_gb=size / GB,
            removable=True,
            size_bytes=size,
            serial=(dev.get("serial") or "").strip(),
        ))
    return disks


def _linux_disks_holding(path: str) -> set[str]:
    """Whole disks under the filesystem that holds ``path``.

    Follows ``/sys/dev/block``: a partition's parent directory is its disk,
    and a device-mapper volume (LVM, LUKS) lists what it sits on in
    ``slaves/``.
    """
    try:
        device = os.stat(path).st_dev
    except OSError:
        return set()
    sys_path = f"/sys/dev/block/{os.major(device)}:{os.minor(device)}"
    found: set[str] = set()

    def walk(node: str, depth: int = 0) -> None:
        if depth > _MAX_STACK_DEPTH or not os.path.exists(node):
            return
        real = os.path.realpath(node)
        if os.path.exists(os.path.join(real, "partition")):
            found.add("/dev/" + os.path.basename(os.path.dirname(real)))
            return
        slaves = os.path.join(real, "slaves")
        children = os.listdir(slaves) if os.path.isdir(slaves) else []
        if not children:
            found.add("/dev/" + os.path.basename(real))
        for child in children:
            walk(os.path.join(slaves, child), depth + 1)

    walk(sys_path)
    return found or _linux_disks_by_findmnt(path)


def _linux_disks_by_findmnt(path: str) -> set[str]:
    """Second opinion for filesystems with no block device number (btrfs)."""
    try:
        source = subprocess.run(
            ["findmnt", "-n", "-o", "SOURCE", "--target", path],
            capture_output=True, text=True, check=False, timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout.strip()
        source = source.split("[", 1)[0]  # btrfs adds "[/@subvolume]"
        if not source.startswith("/dev/"):
            return set()
        out = subprocess.run(
            ["lsblk", "-n", "-l", "-s", "-o", "PATH,TYPE", source],
            capture_output=True, text=True, check=False, timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    found: set[str] = set()
    for line in out.splitlines():
        path_and_type = line.split()
        if path_and_type[1:] == ["disk"]:
            found.add(path_and_type[0])
    return found


# ----------------------------------------------------------------------
# Windows
# ----------------------------------------------------------------------
def _windows_disks() -> list[Disk]:
    cmd = (
        "Get-Disk | Where-Object { $_.BusType -eq 'USB' } | "
        "Select-Object Number, FriendlyName, Size, SerialNumber, IsBoot, IsSystem | "
        "ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, check=True, timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout.strip()
        data = json.loads(out) if out else []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        data = [data]
    disks: list[Disk] = []
    for d in data:
        # Windows started from this very stick (Windows To Go style, or a
        # recovery drive) reports it as the boot or system disk.
        if d.get("IsBoot") or d.get("IsSystem"):
            continue
        size = int(d.get("Size") or 0)
        disks.append(Disk(
            device=f"\\\\.\\PhysicalDrive{d['Number']}",
            model=d.get("FriendlyName") or "Sconosciuto",
            size_gb=size / GB,
            removable=True,
            size_bytes=size,
            serial=(d.get("SerialNumber") or "").strip(),
        ))
    return disks


_DRIVE_LETTER_RE = re.compile(r"^([A-Za-z]):")


def _windows_disks_holding(path: str) -> set[str]:
    """The physical disk behind the drive letter of ``path``."""
    match = _DRIVE_LETTER_RE.match(os.path.abspath(path))
    if not match:
        return set()
    script = f"(Get-Partition -DriveLetter {match.group(1)}).DiskNumber"
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, check=False, timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return set()
    return {f"\\\\.\\PhysicalDrive{n}" for n in out.split() if n.isdigit()}


def disks_holding(path: str) -> set[str]:
    """The whole-disk devices the file at ``path`` is stored on (best effort)."""
    system = platform.system()
    if system == "Linux":
        return _linux_disks_holding(path)
    if system == "Windows":
        return _windows_disks_holding(path)
    return set()


# ----------------------------------------------------------------------
# Checks
# ----------------------------------------------------------------------
def format_gb(size_bytes: int) -> str:
    """``32000000000`` -> ``"32"``, ``15900000000`` -> ``"15,9"``.

    Decimal gigabytes, like the drive's label and the list in the window.
    """
    value = math.floor(size_bytes / GB * 10) / 10
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _floor_gb(mode: InstallMode) -> int:
    return _MIN_DISK_GB.get(mode, _DEFAULT_MIN_DISK_GB)


def required_disk_bytes(iso_size: int, mode: InstallMode) -> int:
    """The smallest drive this ISO can be installed on in ``mode``."""
    floor = int(_floor_gb(mode) * GB * _LABEL_TOLERANCE)
    return max(iso_size * _ISO_SIZE_FACTOR, floor)


def required_label_gb(iso_size: int, mode: InstallMode) -> int:
    """The same minimum, as the size printed on a drive."""
    return max(math.ceil(iso_size * _ISO_SIZE_FACTOR / GB), _floor_gb(mode))


def check_capacity(iso_size: int, disk: Disk, mode: InstallMode) -> None:
    """Refuse a drive too small for the system about to be installed on it.

    Without this, the mistake only shows up inside the installer, after the
    drive has already been erased.
    """
    size = disk.identity().size_bytes
    if size <= 0:
        return  # unknown size: nothing honest to compare
    if size < required_disk_bytes(iso_size, mode):
        needed = required_label_gb(iso_size, mode)
        raise BackendError(
            f"Il disco {disk.device} è troppo piccolo: servono almeno {needed} GB, "
            f"il disco ne ha {format_gb(size)}."
        )


def check_not_source(iso_path: str, disk: Disk, holders: Iterable[str] | None = None) -> None:
    """Refuse to erase the drive the ISO itself is stored on."""
    found = disks_holding(iso_path) if holders is None else set(holders)
    if disk.device in found:
        raise BackendError(
            f"Il file ISO si trova proprio sul disco {disk.device}, che verrebbe "
            "cancellato. Copia la ISO su un altro disco e riprova."
        )


def identity_mismatch(expected: DiskIdentity, actual: DiskIdentity) -> str:
    """Describe how two readings of a drive differ; empty when they agree.

    Unknown values (empty, zero) never count as a difference.
    """
    differences: list[str] = []
    if expected.serial and actual.serial and expected.serial != actual.serial:
        differences.append(f"numero di serie {actual.serial} invece di {expected.serial}")
    if expected.size_bytes and actual.size_bytes and expected.size_bytes != actual.size_bytes:
        differences.append(
            f"{format_gb(actual.size_bytes)} GB invece di {format_gb(expected.size_bytes)} GB"
        )
    if expected.model and actual.model and expected.model != actual.model:
        differences.append(f"modello «{actual.model}» invece di «{expected.model}»")
    return ", ".join(differences)


def find_disk(device: str, listing: Iterable[Disk] | None = None) -> Disk | None:
    """The current reading of ``device``, if it is still an eligible drive."""
    for disk in list_removable_disks() if listing is None else listing:
        if disk.device == device:
            return disk
    return None


def ensure_unchanged(
    device: str,
    expected: DiskIdentity | None,
    listing: Iterable[Disk] | None = None,
) -> None:
    """Raise unless ``device`` is still the drive the user confirmed.

    Called by every backend immediately before it releases and erases the
    drive.  ``expected`` is ``None`` when there is nothing to compare with.
    """
    if expected is None:
        return
    current = find_disk(device, listing)
    if current is None:
        raise BackendError(
            f"Il disco {device} non è più collegato, o non è più tra i dischi USB "
            "che si possono cancellare. Ricollegalo, premi «Aggiorna» e riprova."
        )
    mismatch = identity_mismatch(expected, current.identity())
    if mismatch:
        raise BackendError(
            f"{device} non è più il disco che hai scelto ({mismatch}). "
            "Premi «Aggiorna», ricontrolla il disco e riprova."
        )

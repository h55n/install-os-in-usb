"""Check, and repair, the boot files a drive needs on PCs it has never seen.

A PC that finds no boot entry for a drive starts ``EFI/BOOT/BOOTX64.EFI`` on
its EFI system partition (ESP): the removable media path every UEFI firmware
has to support.  Boot entries themselves live in the firmware of the machine
that created them - in VM mode, in the virtual machine's own variable store,
which is thrown away when the run ends.  So a drive whose installer only
registered ``EFI/<vendor>/grubx64.efi`` boots in the virtual machine and
nowhere else.

After VM mode, :func:`ensure_fallback_loader` looks at the drive's ESP and,
when the removable path is missing, copies the installed loader there:

* Windows: ``EFI/Microsoft/Boot/bootmgfw.efi`` - what ``bcdboot`` itself puts
  at that path.  The boot manager reads its configuration from
  ``EFI/Microsoft/Boot/BCD`` wherever it was started from.
* Linux with Secure Boot: the vendor's ``shimx64.efi`` as ``BOOTX64.EFI``,
  with ``grubx64.efi``, ``mmx64.efi`` and ``grub.cfg`` next to it, the layout
  Debian's own ``grub-install --removable`` produces.
* Linux without shim: ``grubx64.efi`` as ``BOOTX64.EFI``.

An existing ``BOOTX64.EFI`` is never touched: it is what the installer chose.
Everything here is best effort and reports instead of raising - the
installation has already happened, and a failed check must not turn it into
an error.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core import proc, unmount

ESP_TYPE_GUID = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"

REMOVABLE_PATH = "EFI/BOOT/BOOTX64.EFI"
_WINDOWS_LOADER = "efi/microsoft/boot/bootmgfw.efi"
_SHIM_FALLBACK = "efi/boot/fbx64.efi"
_NOT_VENDORS = {"boot", "microsoft"}
# "efi/<vendor>/<file>": two separators.
_VENDOR_FILE_DEPTH = 2

_TIMEOUT_S = 30


@dataclass(frozen=True)
class FallbackPlan:
    """What :func:`plan_fallback` decided.

    ``status`` is ``"ok"`` (the removable path is there), ``"repair"``
    (``copies`` will create it) or ``"missing"`` (nothing usable was found).
    ``copies`` are ``(source, destination)`` paths relative to the ESP.
    """

    status: str
    copies: tuple[tuple[str, str], ...] = ()
    source: str = ""
    notes: tuple[str, ...] = field(default=())


def plan_fallback(files: dict[str, str]) -> FallbackPlan:
    """Decide how to provide ``EFI/BOOT/BOOTX64.EFI``.

    ``files`` maps lower-case ``/``-separated paths on the ESP to their real
    spelling: FAT does not care about case, installers do not agree on it.
    """
    notes: tuple[str, ...] = ()
    if _SHIM_FALLBACK in files:
        notes = (
            "Nota: sul disco c'è fbx64.efi di shim: al primo avvio su ogni PC verrà "
            "aggiunta una voce di avvio nel firmware di quel PC.",
        )
    if REMOVABLE_PATH.lower() in files:
        return FallbackPlan("ok", notes=notes)
    if _WINDOWS_LOADER in files:
        source = files[_WINDOWS_LOADER]
        return FallbackPlan("repair", ((source, REMOVABLE_PATH),), source, notes)

    vendors = sorted(
        {
            path.split("/")[1]
            for path in files
            if path.startswith("efi/") and path.count("/") == _VENDOR_FILE_DEPTH
        }
        - _NOT_VENDORS
    )

    def present(vendor: str, name: str) -> str | None:
        return files.get(f"efi/{vendor}/{name}")

    for vendor in vendors:
        shim, grub = present(vendor, "shimx64.efi"), present(vendor, "grubx64.efi")
        if shim and grub:
            copies = [(shim, REMOVABLE_PATH), (grub, "EFI/BOOT/grubx64.efi")]
            for name in ("mmx64.efi", "grub.cfg"):
                extra = present(vendor, name)
                if extra:
                    copies.append((extra, f"EFI/BOOT/{name}"))
            return FallbackPlan("repair", tuple(copies), shim, notes)
    for vendor in vendors:
        grub = present(vendor, "grubx64.efi")
        if grub:
            copies = [(grub, REMOVABLE_PATH)]
            config = present(vendor, "grub.cfg")
            if config:
                copies.append((config, "EFI/BOOT/grub.cfg"))
            return FallbackPlan("repair", tuple(copies), grub, notes)
    return FallbackPlan("missing", notes=notes)


def esp_files(root: str) -> dict[str, str]:
    """Every file under ``root``, as ``plan_fallback`` expects them."""
    found: dict[str, str] = {}
    for directory, _subdirs, names in os.walk(root):
        for name in names:
            relative = os.path.relpath(os.path.join(directory, name), root)
            relative = relative.replace(os.sep, "/")
            found[relative.lower()] = relative
    return found


def repair_fallback(root: str) -> list[str]:
    """Apply :func:`plan_fallback` to the ESP mounted at ``root``."""
    plan = plan_fallback(esp_files(root))
    messages = list(plan.notes)
    if plan.status == "ok":
        return [
            "EFI/BOOT/BOOTX64.EFI presente: il disco si avvia anche su altri PC UEFI.",
            *messages,
        ]
    if plan.status == "missing":
        return [
            "Attenzione: sulla partizione EFI non c'è un bootloader riconosciuto. "
            "Il disco potrebbe avviarsi solo nella macchina virtuale.",
            *messages,
        ]
    for source, destination in plan.copies:
        target = os.path.join(root, *destination.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.join(root, *source.split("/")), target)
    return [
        f"Aggiunto EFI/BOOT/BOOTX64.EFI (copia di {plan.source}): senza, il disco si "
        "sarebbe avviato solo nella macchina virtuale.",
        *messages,
    ]


# ----------------------------------------------------------------------
# Mounting the ESP of a whole-disk device (thin wrappers)
# ----------------------------------------------------------------------
def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_S,
        check=False,
        creationflags=proc.no_window_flags(),
    )


def linux_esp_partition(device: str) -> str | None:
    """The partition of ``device`` whose GPT type is the ESP."""
    _run(["udevadm", "settle"])
    result = _run(["lsblk", "-J", "-o", "PATH,PARTTYPE,TYPE,MOUNTPOINT", device])
    try:
        nodes = json.loads(result.stdout or "{}").get("blockdevices", [])
    except json.JSONDecodeError:
        return None
    stack = list(nodes)
    while stack:
        node = stack.pop(0)
        if (node.get("parttype") or "").lower() == ESP_TYPE_GUID and node.get("path"):
            return node["path"]
        stack.extend(node.get("children") or [])
    return None


_MOUNTED_AT_RE = re.compile(r" at [`']?(/.+?)['`]?\.?$")


@contextlib.contextmanager
def _linux_mounted(partition: str) -> Iterator[str]:
    """Mount through udisks, which needs no password for a USB drive.

    udisks mounts FAT with the desktop user as owner, so the copy needs no
    privileges either.  A partition the desktop already mounted is reused.
    """
    current = _run(["lsblk", "-no", "MOUNTPOINT", partition]).stdout.strip()
    if current:
        yield current
        return
    result = _run(["udisksctl", "mount", "-b", partition, "--no-user-interaction"])
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise BackendError(f"impossibile montare {partition}: {detail}")
    try:
        match = _MOUNTED_AT_RE.search((result.stdout or "").strip())
        # The message may be worded differently in another version: ask
        # lsblk where it went rather than give up with the ESP mounted.
        mountpoint = (
            match.group(1)
            if match
            else _run(["lsblk", "-no", "MOUNTPOINT", partition]).stdout.strip()
        )
        if not mountpoint:
            raise BackendError(f"{partition} montata, ma non si sa dove")
        yield mountpoint
    finally:
        _run(["udisksctl", "unmount", "-b", partition, "--no-user-interaction"])


def _powershell(script: str) -> subprocess.CompletedProcess[str]:
    return _run(["powershell", "-NoProfile", "-Command", script])


@contextlib.contextmanager
def _windows_mounted(device: str) -> Iterator[str | None]:
    """Mount the ESP of ``\\\\.\\PhysicalDriveN`` on an empty folder."""
    number = unmount.windows_disk_number(device)
    if number is None:
        yield None
        return
    found = _powershell(
        f"Get-Partition -DiskNumber {number} | Where-Object "
        f"{{ $_.GptType -eq '{{{ESP_TYPE_GUID}}}' }} | "
        "Select-Object -First 1 -ExpandProperty PartitionNumber"
    ).stdout.strip()
    if not found.isdigit():
        yield None
        return
    folder = tempfile.mkdtemp(prefix="install-os-in-usb-esp-")
    access = (folder.rstrip("\\") + "\\").replace("'", "''")
    target = f"-DiskNumber {number} -PartitionNumber {found} -AccessPath '{access}'"
    result = _powershell(f"Add-PartitionAccessPath {target}")
    if result.returncode != 0:
        os.rmdir(folder)
        detail = (result.stderr or result.stdout or "").strip()
        raise BackendError(f"impossibile montare la partizione EFI: {detail}")
    try:
        yield folder
    finally:
        _powershell(f"Remove-PartitionAccessPath {target}")
        with contextlib.suppress(OSError):
            os.rmdir(folder)


@contextlib.contextmanager
def mounted_esp(device: str) -> Iterator[str | None]:
    """The ESP of ``device`` mounted somewhere writable, or ``None``."""
    system = platform.system()
    if system == "Windows":
        with _windows_mounted(device) as root:
            yield root
        return
    if system == "Linux":
        partition = linux_esp_partition(device)
        if partition is None:
            yield None
            return
        with _linux_mounted(partition) as root:
            yield root
        return
    yield None


def ensure_fallback_loader(device: str) -> list[str]:
    """Check the removable media path on ``device`` and repair it if needed.

    Returns lines for the log; never raises.
    """
    try:
        with mounted_esp(device) as root:
            if root is None:
                return [
                    "Attenzione: nessuna partizione EFI trovata sul disco. Il disco "
                    "potrebbe non avviarsi sugli altri PC."
                ]
            return repair_fallback(root)
    except (OSError, subprocess.SubprocessError, BackendError) as exc:
        return [
            f"Attenzione: controllo dei file di avvio non riuscito ({exc}). Se il disco "
            "non si avvia su un altro PC, sceglilo dal menu di avvio del firmware."
        ]

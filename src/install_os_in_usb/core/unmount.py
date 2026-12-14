"""Release the target drive before handing it to an installation backend.

A drive whose partitions are still mounted cannot be repartitioned, and QEMU
refuses to open a disk that another process holds.  On Linux every partition of
the drive is unmounted; on Windows the whole disk is taken offline.
"""

from __future__ import annotations

import json
import platform
import re
import subprocess

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core import proc

_WINDOWS_DEVICE_RE = re.compile(r"PhysicalDrive(\d+)$", re.IGNORECASE)

# Commands are short; a stuck helper must not freeze the interface.
_TIMEOUT_S = 30


def partitions_of(device: str) -> list[str]:
    """Return the partition device nodes of a Linux disk (empty elsewhere)."""
    if platform.system() != "Linux":
        return []
    try:
        out = subprocess.run(
            ["lsblk", "-J", "-o", "NAME,PATH,TYPE,MOUNTPOINT", device],
            capture_output=True,
            text=True,
            check=True,
            timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    try:
        tree = json.loads(out).get("blockdevices", [])
    except json.JSONDecodeError:
        return []
    found: list[str] = []

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            if node.get("type") == "part" and node.get("path"):
                found.append(node["path"])
            walk(node.get("children", []))

    walk(tree)
    return found


def mounted_partitions(device: str) -> list[str]:
    """Return the partitions of ``device`` that are currently mounted."""
    if platform.system() != "Linux":
        return []
    try:
        out = subprocess.run(
            ["lsblk", "-J", "-o", "PATH,TYPE,MOUNTPOINT", device],
            capture_output=True,
            text=True,
            check=True,
            timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    try:
        tree = json.loads(out).get("blockdevices", [])
    except json.JSONDecodeError:
        return []
    found: list[str] = []

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            if node.get("type") == "part" and node.get("mountpoint") and node.get("path"):
                found.append(node["path"])
            walk(node.get("children", []))

    walk(tree)
    return found


def windows_disk_number(device: str) -> int | None:
    """Extract the disk number from ``\\\\.\\PhysicalDriveN``."""
    match = _WINDOWS_DEVICE_RE.search(device)
    return int(match.group(1)) if match else None


def _unmount_linux_partition(partition: str) -> bool:
    """Try udisksctl first (no password needed), then umount."""
    for command in (
        ["udisksctl", "unmount", "-b", partition],
        ["umount", partition],
    ):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=_TIMEOUT_S,
                check=False,
                creationflags=proc.no_window_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return True
    return False


def release_disk(device: str) -> list[str]:
    """Release ``device`` and return log lines describing what was done.

    Raises :class:`BackendError` when the drive is still held afterwards.
    """
    system = platform.system()
    if system == "Linux":
        return _release_linux(device)
    if system == "Windows":
        return _release_windows(device)
    raise BackendError(f"Sistema operativo non supportato: {system}")


def _release_linux(device: str) -> list[str]:
    messages: list[str] = []
    mounted = mounted_partitions(device)
    if not mounted:
        return [f"Nessuna partizione montata su {device}."]
    failed: list[str] = []
    for partition in mounted:
        if _unmount_linux_partition(partition):
            messages.append(f"Smontata {partition}.")
        else:
            failed.append(partition)
    if failed:
        raise BackendError(
            "Impossibile smontare: "
            + ", ".join(failed)
            + ". Chiudi i programmi che stanno usando il disco e riprova."
        )
    return messages


def _set_windows_disk_offline(number: int, offline: bool) -> subprocess.CompletedProcess[str]:
    """Take a Windows disk offline or bring it back online."""
    flag = "$true" if offline else "$false"
    script = (
        f"Set-Disk -Number {number} -IsOffline {flag}; "
        f"Set-Disk -Number {number} -IsReadOnly $false"
    )
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_S,
        check=False,
        creationflags=proc.no_window_flags(),
    )


def _release_windows(device: str) -> list[str]:
    number = windows_disk_number(device)
    if number is None:
        raise BackendError(f"Nome del disco non riconosciuto: {device}")
    try:
        result = _set_windows_disk_offline(number, True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackendError(f"Impossibile mettere offline il disco {number}: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise BackendError(
            f"Impossibile mettere offline il disco {number}. "
            "Servono i privilegi di amministratore. " + detail
        )
    return [f"Disco {number} messo offline."]


def restore_disk(device: str) -> list[str]:
    """Undo :func:`release_disk` where the platform needs it.

    Only Windows does: a disk left offline stays invisible in Explorer after the
    installation, which looks exactly like a drive that was destroyed.  Linux
    partitions simply stay unmounted, which is the expected state.

    This runs in a ``finally`` block, so it reports problems instead of raising:
    a failure to tidy up must not mask the result of the installation itself.
    """
    if platform.system() != "Windows":
        return []
    number = windows_disk_number(device)
    if number is None:
        return []
    try:
        result = _set_windows_disk_offline(number, False)
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"Attenzione: impossibile rimettere online il disco {number}: {exc}"]
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return [
            f"Attenzione: il disco {number} è rimasto offline. "
            f"Rimettilo online da Gestione dischi. {detail}".strip()
        ]
    return [f"Disco {number} rimesso online."]

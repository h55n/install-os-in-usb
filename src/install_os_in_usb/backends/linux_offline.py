"""Offline Linux backend: copy a Debian/Ubuntu live system onto the drive.

Instead of running the distribution installer inside QEMU, this backend takes
the squashfs that the live ISO already contains, extracts it onto a freshly
partitioned drive, configures it through a chroot and installs a removable
UEFI bootloader.  It is the v0.2 engine described in the issue tracker.

The code is deliberately split in two halves:

* **Pure helpers** (ISO9660 parsing, squashfs path detection, partition plan,
  ``fstab`` text, chroot command lists, progress parsing) contain all the
  decisions and are tested without a disk, root or network.
* **Thin wrappers** (:meth:`LinuxOfflineBackend._run_command`,
  ``_mount``/``_unmount``, ``_write_file``, ``blkid_uuid``) are the only places
  that really touch the machine.  Tests replace them, exactly like
  ``tests/test_unmount.py`` replaces the commands of ``core/unmount.py``.

``cancel()`` is safe to call from another thread: it flags the run, terminates
the current child process and lets the ``finally`` block unmount everything.
"""

from __future__ import annotations

import contextlib
import os
import platform
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
    UserSettings,
)
from install_os_in_usb.core import disks, privileges, unmount

# The ISO9660 logical sector size.  Every extent address is in these units.
SECTOR_SIZE = 2048

ESP_SIZE_MIB = 512
ESP_MOUNT = "/boot/efi"

# Ubuntu keeps the live filesystem under casper/, Debian under live/.
SQUASHFS_CANDIDATES: tuple[str, ...] = (
    "casper/filesystem.squashfs",
    "live/filesystem.squashfs",
)

REQUIRED_TOOLS: tuple[str, ...] = (
    "wipefs",
    "parted",
    "udevadm",
    "mkfs.vfat",
    "mkfs.ext4",
    "unsquashfs",
    "blkid",
    "mount",
    "umount",
    "chroot",
)

# Live-system packages and default live accounts removed so the installed USB
# boots as a normal system rather than the live environment.
LIVE_PACKAGES: tuple[str, ...] = (
    "casper",
    "lupin-casper",
    "live-boot",
    "live-boot-initramfs-tools",
    "live-config",
    "live-config-systemd",
    "live-tools",
    "ubiquity",
    "calamares",
)
LIVE_USERS: tuple[str, ...] = ("ubuntu", "live", "user", "debian")

# ISO9660 directory record flag bit 7: file has additional extents (> 4 GiB).
_ISO_FLAG_MULTI_EXTENT = 0x80

_USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,62}$")
_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+/-]+$")

_READ_CHUNK = 1024 * 1024

# The fixed part of an ISO9660 directory record: length byte, extent, size,
# flags and the name-length byte.
_DIRECTORY_RECORD_MIN = 34


# ----------------------------------------------------------------------
# ISO9660: find and extract a file without mounting the ISO
# ----------------------------------------------------------------------
def _directory_record(data: bytes, offset: int) -> tuple[bytes, int, int, int] | None:
    """Decode one ISO9660 directory record as ``(name, extent, size, flags)``."""
    length = data[offset]
    if length < _DIRECTORY_RECORD_MIN:
        return None
    extent = int.from_bytes(data[offset + 2 : offset + 6], "little")
    size = int.from_bytes(data[offset + 10 : offset + 14], "little")
    flags = data[offset + 25]
    name_length = data[offset + 32]
    name = data[offset + 33 : offset + 33 + name_length]
    return name, extent, size, flags


def _walk_iso_directory(
    handle, extent: int, size: int, prefix: str, files: dict[str, tuple[int, int]]
) -> None:
    """Collect every file below one directory extent into ``files``."""
    handle.seek(extent * SECTOR_SIZE)
    data = handle.read(size)
    offset = 0
    while offset < len(data):
        if data[offset] == 0:
            # Zero padding runs to the end of the sector.
            offset = (offset // SECTOR_SIZE + 1) * SECTOR_SIZE
            continue
        record = _directory_record(data, offset)
        offset += data[offset] if data[offset] else 1
        if record is None:
            continue
        raw_name, child_extent, child_size, flags = record
        if raw_name in (b"\x00", b"\x01"):
            continue
        name = raw_name.decode("latin-1").split(";", 1)[0].lower()
        path = f"{prefix}/{name}" if prefix else name
        if flags & 0x02:
            _walk_iso_directory(handle, child_extent, child_size, path, files)
        else:
            if (flags & _ISO_FLAG_MULTI_EXTENT) or path in files:
                raise BackendError(
                    f"File multi-extent non supportato nella ISO (> 4 GiB): {path}"
                )
            files[path] = (child_extent, child_size)


def iso_index(iso_path: str | Path) -> dict[str, tuple[int, int]]:
    """Return ``{path: (extent, size)}`` for every file in an ISO9660 image."""
    try:
        with open(iso_path, "rb") as handle:
            handle.seek(16 * SECTOR_SIZE)
            descriptor = handle.read(SECTOR_SIZE)
            if descriptor[1:6] != b"CD001":
                raise BackendError(f"Non è un'immagine ISO9660 valida: {iso_path}")
            root = _directory_record(descriptor, 156)
            if root is None:
                raise BackendError(f"ISO senza directory principale: {iso_path}")
            _, extent, size, _ = root
            files: dict[str, tuple[int, int]] = {}
            _walk_iso_directory(handle, extent, size, "", files)
    except OSError as exc:
        raise BackendError(f"Impossibile aprire la ISO: {exc}") from exc
    return files


def iso_entries(iso_path: str | Path) -> list[str]:
    """Return the lower-case paths of every file in the ISO."""
    return sorted(iso_index(iso_path))


def find_squashfs(entries: Iterable[str]) -> str | None:
    """Return the live filesystem path of a Debian/Ubuntu ISO, if present."""
    present = {entry.strip("/").lower() for entry in entries}
    for candidate in SQUASHFS_CANDIDATES:
        if candidate in present:
            return candidate
    return None


def extract_iso_file(
    iso_path: str | Path,
    entry: str,
    destination: str | Path,
    on_chunk: Callable[[int, int], None] | None = None,
) -> None:
    """Stream one file out of the ISO into ``destination``.

    The squashfs is several gigabytes, so it is copied in chunks instead of
    being read into memory.  ``on_chunk(copied, total)`` lets the caller show
    progress.
    """
    record = iso_index(iso_path).get(entry.strip("/").lower())
    if record is None:
        raise BackendError(f"File non trovato nella ISO: {entry}")
    extent, size = record
    copied = 0
    try:
        with open(iso_path, "rb") as source, open(destination, "wb") as target:
            source.seek(extent * SECTOR_SIZE)
            while copied < size:
                chunk = source.read(min(_READ_CHUNK, size - copied))
                if not chunk:
                    raise BackendError(f"ISO troncata durante l'estrazione di {entry}")
                target.write(chunk)
                copied += len(chunk)
                if on_chunk is not None:
                    on_chunk(copied, size)
    except OSError as exc:
        raise BackendError(f"Impossibile estrarre {entry}: {exc}") from exc


# ----------------------------------------------------------------------
# Partition plan and filesystem texts
# ----------------------------------------------------------------------
def partition_devices(device: str) -> tuple[str, str]:
    """Return the ``(ESP, root)`` partition nodes for a disk device.

    ``/dev/sdb`` becomes ``/dev/sdb1``/``/dev/sdb2``, while a name that already
    ends in a digit (``/dev/nvme0n1``, ``/dev/loop0``) needs a ``p`` separator.
    """
    base = device.rstrip("/")
    separator = "p" if base[-1:].isdigit() else ""
    return f"{base}{separator}1", f"{base}{separator}2"


def partition_commands(device: str, esp_size_mib: int = ESP_SIZE_MIB) -> list[list[str]]:
    """Build the GPT partition plan: a FAT32 ESP and an ext4 root partition."""
    esp_start = 1
    esp_end = esp_start + esp_size_mib
    return [
        ["wipefs", "-a", device],
        ["parted", "--script", device, "mklabel", "gpt"],
        [
            "parted", "--script", device,
            "mkpart", "ESP", "fat32", f"{esp_start}MiB", f"{esp_end}MiB",
        ],
        ["parted", "--script", device, "set", "1", "esp", "on"],
        [
            "parted", "--script", device,
            "mkpart", "root", "ext4", f"{esp_end}MiB", "100%",
        ],
        ["udevadm", "settle"],
    ]


def mkfs_commands(esp_device: str, root_device: str) -> list[list[str]]:
    """Format the two partitions: FAT32 for the ESP, ext4 for the root."""
    return [
        ["mkfs.vfat", "-F", "32", "-n", "ESP", esp_device],
        ["mkfs.ext4", "-F", "-L", "root", root_device],
    ]


def fstab_content(root_uuid: str, esp_uuid: str) -> str:
    """Return an ``/etc/fstab`` that names filesystems by UUID, never by device.

    ``/dev/sdb`` on this machine is ``/dev/sdd`` on somebody else's, so device
    names would make the drive unbootable as soon as it is plugged elsewhere.
    """
    return (
        "# /etc/fstab: static file system information.\n"
        "# Generated by Install OS in USB.\n"
        f"UUID={root_uuid}  /          ext4  errors=remount-ro  0  1\n"
        f"UUID={esp_uuid}  {ESP_MOUNT}  vfat  umask=0077         0  1\n"
    )


# ----------------------------------------------------------------------
# Configuration written into the extracted system
# ----------------------------------------------------------------------
def hostname_of(settings: UserSettings) -> str:
    """Return the hostname to write, falling back to the user name."""
    return settings.hostname or settings.username or "install-os-in-usb"


def hostname_content(settings: UserSettings) -> str:
    return hostname_of(settings) + "\n"


def locale_content(settings: UserSettings) -> str:
    return f'LANG="{settings.locale}"\n'


def timezone_content(settings: UserSettings) -> str:
    return settings.timezone + "\n"


def localtime_target(settings: UserSettings) -> str:
    return f"/usr/share/zoneinfo/{settings.timezone}"


@dataclass(frozen=True)
class ChrootCommand:
    """One command to run inside the target system, with optional stdin."""

    argv: tuple[str, ...]
    stdin: str | None = None


def chroot_command(
    root: str, argv: Sequence[str], stdin: str | None = None
) -> ChrootCommand:
    return ChrootCommand(("chroot", root, *argv), stdin)


def user_commands(root: str, settings: UserSettings) -> list[ChrootCommand]:
    """Commands that create the account described by ``UserSettings``."""
    if not settings.username:
        return []
    commands = [
        chroot_command(
            root,
            [
                "useradd", "-m", "-s", "/bin/bash", "-c",
                settings.full_name or settings.username, settings.username,
            ],
        ),
        chroot_command(root, ["usermod", "-aG", "sudo", settings.username]),
    ]
    if settings.password:
        # The password travels on stdin, never in the process list.
        commands.append(
            chroot_command(root, ["chpasswd"], stdin=f"{settings.username}:{settings.password}\n")
        )
    return commands


def bootloader_commands(root: str) -> list[ChrootCommand]:
    """Install a UEFI GRUB that boots on machines the drive has never seen.

    ``--removable`` writes ``EFI/BOOT/BOOTX64.EFI`` instead of relying on an
    NVRAM entry, which is the only thing that works when the drive is moved to
    another computer.
    """
    return [
        chroot_command(
            root,
            [
                "grub-install",
                "--target=x86_64-efi",
                f"--efi-directory={ESP_MOUNT}",
                "--boot-directory=/boot",
                "--removable",
            ],
        ),
        chroot_command(root, ["grub-mkconfig", "-o", "/boot/grub/grub.cfg"]),
    ]


def live_cleanup_commands(root: str, target_username: str = "") -> list[ChrootCommand]:
    """Strip live-ISO packages, default live users and live initramfs hooks."""
    pkg_list = " ".join(LIVE_PACKAGES)
    purge_script = (
        f"pkgs=$(dpkg-query -W -f='${{Status}}\t${{Package}}\n' {pkg_list} 2>/dev/null "
        "| awk '/install ok installed/ {print $NF}'); "
        'if [ -n "$pkgs" ]; then '
        'DEBIAN_FRONTEND=noninteractive apt-get purge -y --auto-remove $pkgs; '
        "fi"
    )
    users_to_remove = [u for u in LIVE_USERS if u != target_username]
    commands = [
        chroot_command(root, ["sh", "-c", purge_script]),
    ]
    if users_to_remove:
        user_list = " ".join(users_to_remove)
        remove_users_script = (
            f"for u in {user_list}; do "
            'if id -u "$u" >/dev/null 2>&1; then userdel -r "$u" || true; fi; '
            "done"
        )
        commands.append(chroot_command(root, ["sh", "-c", remove_users_script]))
    commands.append(
        chroot_command(
            root,
            [
                "sh",
                "-c",
                "if command -v update-initramfs >/dev/null 2>&1; then "
                "update-initramfs -u -k all; fi",
            ],
        )
    )
    return commands


def chroot_commands(root: str, settings: UserSettings) -> list[ChrootCommand]:
    """Every command run inside the chroot: user, live cleanup, bootloader."""
    return [
        *user_commands(root, settings),
        *live_cleanup_commands(root, settings.username),
        *bootloader_commands(root),
    ]


def chroot_mounts(root: str) -> list[tuple[str, str, str | None, str | None]]:
    """Pseudo filesystems the chroot needs, as ``(source, target, type, options)``."""
    return [
        ("/dev", os.path.join(root, "dev"), None, "bind"),
        ("/dev/pts", os.path.join(root, "dev/pts"), None, "bind"),
        ("proc", os.path.join(root, "proc"), "proc", None),
        ("sysfs", os.path.join(root, "sys"), "sysfs", None),
    ]


# ----------------------------------------------------------------------
# unsquashfs progress
# ----------------------------------------------------------------------
_TOTAL_RE = re.compile(r"(\d+) inodes \((\d+) blocks\) to write")


def unsquashfs_total(line: str) -> int | None:
    """Extract the expected inode count from unsquashfs' summary line."""
    match = _TOTAL_RE.search(line)
    return int(match.group(1)) if match else None


def unsquashfs_percent(created: int, total: int, low: int = 20, high: int = 70) -> int | None:
    """Map ``created/total`` onto ``[low, high]``; ``None`` when unknown.

    Extraction takes minutes, so the bar keeps moving instead of jumping from
    20% to 70% when it is over.
    """
    if total <= 0:
        return None
    fraction = min(max(created / total, 0.0), 1.0)
    return low + int(fraction * (high - low))


# ----------------------------------------------------------------------
# Request validation and dependency reporting
# ----------------------------------------------------------------------
def validate_request(request: InstallRequest) -> None:
    """Raise :class:`BackendError` when the request cannot be carried out."""
    if not request.iso_path:
        raise BackendError("Nessun file ISO selezionato.")
    if not Path(request.iso_path).is_file():
        raise BackendError(f"File ISO non trovato: {request.iso_path}")
    if not request.disk_device:
        raise BackendError("Nessun disco USB selezionato.")
    user = request.user
    if not user.username:
        raise BackendError("Nome utente mancante: la modalità offline crea un account.")
    if not _USERNAME_RE.match(user.username):
        raise BackendError(f"Nome utente non valido: {user.username}")
    if not _HOSTNAME_RE.match(hostname_of(user)):
        raise BackendError(f"Nome del computer non valido: {hostname_of(user)}")
    if not _TIMEZONE_RE.match(user.timezone) or ".." in user.timezone:
        raise BackendError(f"Fuso orario non valido: {user.timezone}")
    if "\n" in user.password or "\r" in user.password:
        raise BackendError("La password non può contenere ritorni a capo.")


def check_requirements() -> list[Requirement]:
    """Report which external dependencies of this backend are available."""
    requirements = [
        Requirement(
            name="Linux",
            found=platform.system() == "Linux",
            detail=platform.system(),
        )
    ]
    for tool in REQUIRED_TOOLS:
        path = shutil.which(tool)
        requirements.append(
            Requirement(name=tool, found=path is not None, detail=path or f"{tool} non trovato")
        )
    requirements.append(
        Requirement(
            name="Privilegi di amministratore",
            found=privileges.is_elevated(),
            detail="root" if privileges.is_elevated() else "servono i privilegi di root",
        )
    )
    return requirements


def missing_requirements() -> list[Requirement]:
    """Return only the requirements that are not satisfied."""
    return [r for r in check_requirements() if not r.found]


def require_tools() -> None:
    """Raise a user-facing error when a command line tool is missing."""
    missing = [r.name for r in check_requirements() if not r.found and r.name in REQUIRED_TOOLS]
    if missing:
        raise BackendError(
            "Strumenti mancanti: "
            + ", ".join(missing)
            + ". Su Debian/Ubuntu: sudo apt install parted dosfstools e2fsprogs "
            "squashfs-tools util-linux udev"
        )


# ----------------------------------------------------------------------
# Helpers that really touch the machine (replaced in tests)
# ----------------------------------------------------------------------
def blkid_uuid(device: str) -> str:
    """Return the filesystem UUID of ``device``."""
    result = subprocess.run(
        ["blkid", "-s", "UUID", "-o", "value", device],
        capture_output=True,
        text=True,
        check=False,
    )
    uuid = result.stdout.strip()
    if result.returncode != 0 or not uuid:
        raise BackendError(f"Impossibile leggere l'UUID di {device}: {result.stderr.strip()}")
    return uuid


def create_workdir(iso_path: str | Path, required_bytes: int) -> str:
    """Create a unique temporary work directory with enough free space.

    Prefers the folder holding ``iso_path`` (so the multi-gigabyte squashfs
    does not land on a small tmpfs) and falls back to the system temp dir if
    the ISO lives on read-only media.  Checks free space before the drive is
    partitioned.
    """
    iso_dir = Path(iso_path).resolve().parent
    fallback = Path(tempfile.gettempdir()).resolve()
    candidates = [iso_dir] if iso_dir == fallback else [iso_dir, fallback]
    errors: list[str] = []
    for parent in candidates:
        try:
            free = shutil.disk_usage(parent).free
        except OSError as exc:
            errors.append(f"{parent}: {exc}")
            continue
        if required_bytes > 0 and free < required_bytes:
            need_mib = (required_bytes + 1024 * 1024 - 1) // (1024 * 1024)
            free_mib = free // (1024 * 1024)
            errors.append(
                f"spazio insufficiente in {parent} ({free_mib} MiB liberi, servono {need_mib} MiB)"
            )
            continue
        try:
            return tempfile.mkdtemp(prefix="install-os-in-usb-", dir=str(parent))
        except OSError as exc:
            errors.append(f"{parent} non scrivibile: {exc}")
    raise BackendError(
        "Impossibile creare la cartella temporanea di lavoro: " + "; ".join(errors)
    )


class _Cancelled(Exception):
    """Internal signal: the user asked to stop the installation."""


class LinuxOfflineBackend:
    """Extract a Debian/Ubuntu ISO onto a USB drive without a virtual machine."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = False
        self._workdir: str | None = None
        self._mounts: list[str] = []

    # ------------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        """Stop the run, including during the chroot, and leave no process.

        Safe to call from another thread and before anything has started.
        """
        self._cancelled = True
        process = self._process
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    # ------------------------------------------------------------------
    def run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        """Carry out the installation.  Returns 0, also when cancelled."""
        try:
            return self._run(request, progress)
        finally:
            self._cleanup(progress, request.disk_device)

    def _run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        try:
            return self._install(request, progress)
        except _Cancelled:
            progress(100, "Installazione annullata.")
            return 0

    def _install(self, request: InstallRequest, progress: ProgressCallback) -> int:
        progress(0, "Controllo dei requisiti…")
        validate_request(request)
        if platform.system() != "Linux":
            raise BackendError("La modalità offline Debian/Ubuntu richiede un sistema Linux.")
        require_tools()

        index = iso_index(request.iso_path)
        squashfs = find_squashfs(index)
        if squashfs is None:
            raise BackendError(
                "Questa ISO non contiene un sistema live Debian/Ubuntu "
                "(casper/filesystem.squashfs o live/filesystem.squashfs). "
                "Usa la modalità macchina virtuale per altri sistemi."
            )
        _, squashfs_size = index[squashfs]
        if not privileges.is_elevated():
            progress(
                None,
                "Attenzione: servono i privilegi di amministratore per scrivere il disco.",
            )

        # Allocate the workdir and check free space before touching the drive.
        self._workdir = create_workdir(request.iso_path, squashfs_size)
        root = os.path.join(self._workdir, "root")
        os.makedirs(root)

        progress(5, f"Preparazione del disco {request.disk_device}…")
        disks.ensure_unchanged(request.disk_device, request.expected_disk)
        for line in unmount.release_disk(request.disk_device):
            progress(None, line)
        self._check_cancelled()
        esp_device, root_device = partition_devices(request.disk_device)

        progress(8, "Creazione delle partizioni (GPT: ESP + root)…")
        for command in partition_commands(request.disk_device):
            self._run_command(command)

        progress(12, "Formattazione delle partizioni…")
        for command in mkfs_commands(esp_device, root_device):
            self._run_command(command)

        progress(15, "Montaggio della partizione di sistema…")
        self._mount(root_device, root, "ext4")

        progress(18, f"Estrazione di {squashfs} dalla ISO…")
        squashfs_file = os.path.join(self._workdir, "filesystem.squashfs")
        extract_iso_file(
            request.iso_path,
            squashfs,
            squashfs_file,
            on_chunk=lambda copied, total: self._copy_progress(copied, total, progress),
        )
        self._check_cancelled()

        progress(20, "Estrazione del sistema sulla chiavetta…")
        self._expand_squashfs(squashfs_file, root, progress)

        # The ESP is mounted only now, on purpose.  Mounting it before the
        # extraction would leave a FAT32 filesystem inside the tree that
        # unsquashfs is about to unpack into: if the squashfs carries a
        # /boot/efi entry, unsquashfs tries to apply its ownership and
        # permissions to vfat, which cannot hold them, counts that as an error
        # and can exit non-zero - at around 70%, with the drive already wiped,
        # partitioned and formatted.  This is also the order the distribution
        # installers use.
        progress(70, "Montaggio della partizione di avvio (ESP)…")
        esp_mountpoint = os.path.join(root, ESP_MOUNT.lstrip("/"))
        os.makedirs(esp_mountpoint, exist_ok=True)
        self._mount(esp_device, esp_mountpoint, "vfat")

        progress(72, "Configurazione del sistema…")
        self._configure(root, root_device, esp_device, request.user, progress)

        progress(95, "Smontaggio e pulizia…")
        progress(100, "Installazione completata. La chiavetta è pronta per l'avvio.")
        return 0

    def _copy_progress(self, copied: int, total: int, progress: ProgressCallback) -> None:
        """Report the squashfs copy and stop promptly when cancelled."""
        self._check_cancelled()
        progress(18 + int(copied / total * 2) if total else 18, "")

    # ------------------------------------------------------------------
    # Thin wrappers: the only code that touches the machine
    # ------------------------------------------------------------------
    def _run_command(self, argv: Sequence[str], stdin: str | None = None) -> None:
        """Run one command and raise :class:`BackendError` if it fails."""
        self._check_cancelled()
        try:
            process = subprocess.Popen(
                list(argv),
                stdin=subprocess.PIPE if stdin is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError as exc:
            raise BackendError(f"Impossibile eseguire {argv[0]}: {exc}") from exc
        self._process = process
        output, _ = process.communicate(stdin)
        self._process = None
        if self._cancelled:
            raise _Cancelled
        if process.returncode != 0:
            detail = (output or "").strip()
            raise BackendError(
                f"Il comando {' '.join(argv)} è fallito (codice {process.returncode})."
                + (f"\n{detail}" if detail else "")
            )

    def _expand_squashfs(self, squashfs: str, root: str, progress: ProgressCallback) -> None:
        """Run unsquashfs and turn its output into a moving progress bar."""
        argv = ["unsquashfs", "-f", "-d", root, squashfs]
        try:
            process = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError as exc:
            raise BackendError(f"Impossibile eseguire unsquashfs: {exc}") from exc
        self._process = process
        total = 0
        created = 0
        last_percent: int | None = None
        assert process.stdout is not None
        for raw_line in process.stdout:
            if self._cancelled:
                break
            line = raw_line.strip()
            expected = unsquashfs_total(line)
            if expected is not None:
                total = expected
            elif line:
                created += 1
            percent = unsquashfs_percent(created, total)
            if percent is not None and percent != last_percent:
                progress(percent, "")
                last_percent = percent
        code = process.wait()
        self._process = None
        if self._cancelled:
            raise _Cancelled
        if code != 0:
            raise BackendError(f"unsquashfs è terminato con codice {code}.")

    def _mount(
        self,
        source: str,
        target: str,
        fstype: str | None = None,
        options: str | None = None,
    ) -> None:
        command = ["mount"]
        if fstype:
            command += ["-t", fstype]
        if options:
            command += ["-o", options]
        command += [source, target]
        self._run_command(command)
        self._mounts.append(target)

    def _unmount(self, target: str) -> bool:
        """Unmount ``target`` cleanly; never report a lazy unmount as success."""
        try:
            result = subprocess.run(["umount", target], capture_output=True, text=True, check=False)
        except OSError:
            return False
        return result.returncode == 0 and not os.path.ismount(target)

    def _sync(self) -> None:
        """Flush buffered writes to the USB drive before unmounting or restoring it."""
        with contextlib.suppress(OSError):
            subprocess.run(["sync"], capture_output=True, text=True, check=False)

    def _write_file(self, path: str, content: str) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError as exc:
            raise BackendError(f"Impossibile scrivere {path}: {exc}") from exc

    def _symlink(self, target: str, link: str) -> None:
        try:
            if os.path.islink(link) or os.path.exists(link):
                os.unlink(link)
            os.symlink(target, link)
        except OSError as exc:
            raise BackendError(f"Impossibile creare {link}: {exc}") from exc

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------
    def _configure(
        self,
        root: str,
        root_device: str,
        esp_device: str,
        settings: UserSettings,
        progress: ProgressCallback,
    ) -> None:
        self._write_file(os.path.join(root, "etc/hostname"), hostname_content(settings))
        self._write_file(os.path.join(root, "etc/default/locale"), locale_content(settings))
        self._write_file(os.path.join(root, "etc/timezone"), timezone_content(settings))
        self._symlink(localtime_target(settings), os.path.join(root, "etc/localtime"))
        self._write_file(
            os.path.join(root, "etc/fstab"),
            fstab_content(blkid_uuid(root_device), blkid_uuid(esp_device)),
        )

        for source, target, fstype, options in chroot_mounts(root):
            self._mount(source, target, fstype, options)

        for command in user_commands(root, settings):
            self._run_command(command.argv, command.stdin)

        progress(78, "Rimozione del livello live e rigenerazione initramfs…")
        for command in live_cleanup_commands(root, settings.username):
            self._run_command(command.argv, command.stdin)
        self._write_file(os.path.join(root, "etc/machine-id"), "")
        dbus_machine_id = os.path.join(root, "var/lib/dbus/machine-id")
        if os.path.islink(dbus_machine_id) or os.path.exists(dbus_machine_id):
            try:
                os.unlink(dbus_machine_id)
            except OSError as exc:
                raise BackendError(f"Impossibile rimuovere {dbus_machine_id}: {exc}") from exc

        progress(85, "Installazione del bootloader UEFI (--removable)…")
        for command in bootloader_commands(root):
            self._run_command(command.argv, command.stdin)

    # ------------------------------------------------------------------
    def _check_cancelled(self) -> None:
        if self._cancelled:
            raise _Cancelled

    def _has_active_mounts(self, targets: Sequence[str]) -> bool:
        """Return True if any tracked mount or known workdir mount is still active."""
        candidates = list(targets)
        if self._workdir:
            candidates.append(self._workdir)
            root = os.path.join(self._workdir, "root")
            candidates.append(root)
            candidates.append(os.path.join(root, ESP_MOUNT.lstrip("/")))
            for _, target, _, _ in chroot_mounts(root):
                candidates.append(target)
        return any(os.path.ismount(path) for path in dict.fromkeys(candidates))

    def _cleanup(self, progress: ProgressCallback, disk_device: str) -> None:
        """Sync, unmount everything safely, give the disk back and remove the work dir."""
        self._sync()
        unmount_failed = False
        checked_mounts: list[str] = []
        while self._mounts:
            target = self._mounts.pop()
            checked_mounts.append(target)
            if not self._unmount(target):
                unmount_failed = True
                progress(None, f"Attenzione: impossibile smontare {target}.")
        self._sync()
        for line in unmount.restore_disk(disk_device):
            progress(None, line)
        if self._workdir and os.path.isdir(self._workdir):
            if unmount_failed or self._has_active_mounts(checked_mounts):
                progress(
                    None,
                    f"Attenzione: cartella di lavoro {self._workdir} non rimossa "
                    "perché almeno un punto di mount è ancora attivo.",
                )
            else:
                shutil.rmtree(self._workdir, ignore_errors=True)
        self._workdir = None
        self._process = None

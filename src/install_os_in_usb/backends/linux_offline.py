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

**Limits of the ISO9660 reader, on purpose.**  It decodes only the plain
ISO9660 names and ignores the Rock Ridge and Joliet extensions.  That is enough
for ``casper/filesystem.squashfs`` and ``live/filesystem.squashfs``, which both
fit the ISO9660 name rules, and it means no extra dependency and no mounting
just to read one file.  What breaks: an image mastered at ISO level 1 has its
names cut to 8.3 (``FILESYST.SQU``), :func:`find_squashfs` finds nothing, and
the user is told the ISO "does not contain a Debian/Ubuntu live system" - the
right refusal for the wrong reason.  Files larger than 4 GiB are refused
explicitly (multi-extent records) rather than truncated in silence.

**Booting on machines the drive has never seen.**  Everything the firmware and
the initramfs need travels on the drive itself: GRUB sits at the removable
media path ``EFI/BOOT/BOOTX64.EFI`` (behind the signed shim when the image
carries one), no NVRAM entry is ever written, shim's ``fbx64.efi`` - which
would register an entry on every PC the drive boots on - is removed, and the
initramfs is built generic (``MODULES=most`` / dracut ``hostonly="no"``)
rather than for the machine running the installation.
"""

from __future__ import annotations

import contextlib
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
    UserSettings,
)
from install_os_in_usb.core import disks, esp, privileges, proc, unmount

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

# Groups the Debian and Ubuntu installers give the first user on top of sudo.
# Without plugdev and netdev a desktop user cannot mount a second stick or
# change a network connection from the applet.  Only the groups that exist in
# the target system are added.
DESKTOP_GROUPS: tuple[str, ...] = ("audio", "video", "plugdev", "netdev")

# debconf answers for the GRUB packages of the installed system, so that its
# own upgrades keep the removable-media copy current and never write a boot
# entry into the NVRAM of whichever PC the drive happens to be plugged into.
GRUB_DEBCONF = (
    "grub-efi-amd64 grub2/force_efi_extra_removable boolean true\n"
    "grub-efi-amd64 grub2/update_nvram boolean false\n"
)

# Signed boot chain shipped by shim-signed and grub-efi-amd64-signed.  Both
# must be present in the extracted system for a Secure Boot installation.
SIGNED_SHIM_GLOB = "usr/lib/shim/shimx64.efi.signed*"
SIGNED_GRUB = "usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed"

# Written into the target before the initramfs is rebuilt.  initramfs-tools'
# default is already "most", but an image may ship "dep", which only keeps
# the drivers of the machine doing the build; Ubuntu 25.10+ uses dracut in
# host-only mode by default, which has the same problem.
INITRAMFS_TOOLS_CONF = "etc/initramfs-tools/conf.d/install-os-in-usb.conf"
INITRAMFS_TOOLS_CONTENT = (
    "# Generic initramfs: this system boots from a USB drive on many PCs.\n"
    "MODULES=most\n"
)
DRACUT_CONF = "etc/dracut.conf.d/90-install-os-in-usb.conf"
DRACUT_CONTENT = (
    "# Generic initramfs: this system boots from a USB drive on many PCs.\n"
    'hostonly="no"\n'
    'hostonly_cmdline="no"\n'
)

# Rebuild the initramfs with whichever generator the image uses, and fail
# loudly when there is none: an initramfs still carrying the live hooks
# would boot into the live system, or not at all.
REGENERATE_INITRAMFS = (
    "if command -v dracut >/dev/null 2>&1; then dracut --force --regenerate-all; "
    "elif command -v update-initramfs >/dev/null 2>&1; then update-initramfs -u -k all; "
    "else echo 'nessun generatore di initramfs (dracut o initramfs-tools)' >&2; exit 1; fi"
)

# ISO9660 directory record flag bit 7: file has additional extents (> 4 GiB).
_ISO_FLAG_MULTI_EXTENT = 0x80

# Checked with fullmatch(): "$" also matches just before a trailing newline, and
# "mario\n" is not a user name.
_USERNAME_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_HOSTNAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}")
_TIMEZONE_RE = re.compile(r"[A-Za-z0-9_+/-]+")
# The GECOS field is colon-separated, and a newline would end the passwd line.
_FULL_NAME_FORBIDDEN = (":", "\n", "\r")
# A glibc locale name: language, then optionally _TERRITORY, .codeset and
# @modifier ("it_IT.UTF-8", "ca_ES@valencia", "es_419", "C.UTF-8").  It is
# written inside double quotes into /etc/default/locale, which the installed
# system's scripts source as root - so nothing that could end the quotes.
_LOCALE_RE = re.compile(
    r"[A-Za-z]{1,8}(_[A-Za-z0-9]{2,8})?(\.[A-Za-z0-9][A-Za-z0-9_-]*)?(@[A-Za-z0-9]+)?"
)

_READ_CHUNK = 1024 * 1024

# How many reports the two long steps send: each one is a line in the log.
PROGRESS_STEPS = 10  # copying the squashfs out of the ISO
EXTRACTION_STEPS = 20  # unsquashfs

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
    handle,
    directory: tuple[int, int],
    prefix: str,
    files: dict[str, tuple[int, int]],
    strict: bool = True,
) -> None:
    """Collect every file below one ``(extent, size)`` directory into ``files``.

    A file in several extents (over 4 GiB) cannot be extracted by this
    reader, so with ``strict`` it is an error.  Without, it is listed under
    its first extent: enough for a caller that only asks which files exist.
    """
    extent, size = directory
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
            _walk_iso_directory(handle, (child_extent, child_size), path, files, strict)
        else:
            if (flags & _ISO_FLAG_MULTI_EXTENT) or path in files:
                if strict:
                    raise BackendError(
                        f"File multi-extent non supportato nella ISO (> 4 GiB): {path}"
                    )
                files.setdefault(path, (child_extent, child_size))
                continue
            files[path] = (child_extent, child_size)


def _read_iso_tree(iso_path: str | Path, strict: bool) -> dict[str, tuple[int, int]]:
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
            _walk_iso_directory(handle, (extent, size), "", files, strict)
    except OSError as exc:
        raise BackendError(f"Impossibile aprire la ISO: {exc}") from exc
    return files


def iso_index(iso_path: str | Path) -> dict[str, tuple[int, int]]:
    """Return ``{path: (extent, size)}`` for every file in an ISO9660 image.

    Refuses an image holding a file over 4 GiB: such a file is in several
    extents, and one ``(extent, size)`` could only describe its first piece.
    """
    return _read_iso_tree(iso_path, strict=True)


def iso_names(iso_path: str | Path) -> frozenset[str]:
    """The lower-case path of every file in an ISO9660 image, large files included.

    For a caller that only asks which files exist.  It returns names and
    nothing else on purpose: with the extents of a file over 4 GiB in hand,
    :func:`extract_iso_file` would write its first piece and call it done.
    """
    return frozenset(_read_iso_tree(iso_path, strict=False))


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
    index: dict[str, tuple[int, int]] | None = None,
) -> None:
    """Stream one file out of the ISO into ``destination``.

    The squashfs is several gigabytes, so it is copied in chunks instead of
    being read into memory.  ``on_chunk(copied, total)`` lets the caller show
    progress.  ``index`` is an :func:`iso_index` the caller already built;
    without it the image is parsed here.
    """
    if index is None:
        index = iso_index(iso_path)
    record = index.get(entry.strip("/").lower())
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


# Where Debian and Ubuntu keep the list of locales that can be generated, and
# the file their locale-gen reads to know which ones should be.  Ubuntu's also
# reads /var/lib/locales/supported.d, but takes /etc/locale.gen as well, and
# its own "locale-gen es_ES.UTF-8" writes there; both scripts exit without
# doing anything when that file is missing or empty.
I18N_SUPPORTED = "/usr/share/i18n/SUPPORTED"
LOCALE_GEN = "/etc/locale.gen"


def _normalised_codeset(codeset: str) -> str:
    """A codeset as glibc compares them: ``UTF-8`` -> ``utf8``, ``8859-1`` -> ``iso88591``."""
    codeset = "".join(char.lower() for char in codeset if char.isalnum())
    return "iso" + codeset if codeset.isdigit() else codeset


def _without_codeset(locale: str) -> tuple[str, str]:
    """``ca_ES.UTF-8@valencia`` -> ``("ca_ES@valencia", "utf8")``; no codeset gives ``""``."""
    name, at, modifier = locale.partition("@")
    language, dot, codeset = name.partition(".")
    return language + at + modifier, _normalised_codeset(codeset) if dot else ""


def normalised_locale(locale: str) -> str:
    """The name ``locale -a`` lists for ``locale``: ``es_ES.UTF-8`` -> ``es_ES.utf8``.

    glibc keeps only the letters and digits of the codeset, in lower case,
    and puts ``iso`` in front of a codeset that is all digits; the language,
    the territory and the modifier are left as they are.
    """
    name, at, modifier = locale.partition("@")
    language, dot, codeset = name.partition(".")
    if dot:
        name = f"{language}.{_normalised_codeset(codeset)}"
    return name + at + modifier


def generate_locale_script(
    supported: str = I18N_SUPPORTED, locale_gen: str = LOCALE_GEN
) -> str:
    """Shell script that makes locale ``$1`` (listed as ``$2``) exist in the system.

    A locale only works once it has been compiled, and a squashfs copied out
    of a live image usually has ``C.UTF-8`` and little else: the distribution's
    installer is what normally generates the language chosen.  The script
    does nothing when ``locale -a`` already lists ``$2`` (``C.UTF-8``, or a
    system with ``locales-all``).  Otherwise it takes the locale's line from
    ``SUPPORTED`` (``es_ES.UTF-8 UTF-8``; failing that, the line with the
    same name without the codeset and that codeset as its charmap, which is
    how SUPPORTED lists ``ca_ES@valencia UTF-8``), enables it in ``locale.gen`` -
    uncommenting it, or adding it, or creating the file, so that a later
    upgrade of ``locales``, which regenerates from that file, keeps it - and
    runs ``locale-gen``, or ``localedef`` where there is none.

    ``$3`` and ``$4`` are the name without its codeset and the codeset as
    glibc compares them (:func:`_without_codeset`).

    The locale travels as ``$1``, never inside the script text, and is only
    ever compared as a whole string (``awk`` and ``grep -F``), so nothing in
    it is read as a pattern.  The paths are parameters for the tests.
    """
    return f"""set -u
loc=$1
norm=$2
present() {{ locale -a 2>/dev/null | grep -Fqx -- "$norm"; }}
if present; then exit 0; fi
if [ ! -f {supported} ]; then
  echo "Nel sistema manca {supported}: il pacchetto locales non è installato."
  exit 2
fi
line=$(awk -v l="$loc" -v base="$3" -v cs="$4" '
  function n(s) {{ s = tolower(s); gsub(/[^a-z0-9]/, "", s); return s }}
  $1 == l {{ print; found = 1; exit }}
  cs != "" && alt == "" && $1 == base && n($2) == cs {{ alt = $0 }}
  END {{ if (!found && alt != "") print alt }}' {supported})
if [ -z "$line" ]; then
  echo "La lingua $loc non è tra quelle che questo sistema sa generare."
  exit 3
fi
if ! grep -Fqx -- "$line" {locale_gen} 2>/dev/null; then
  if grep -Fqx -- "# $line" {locale_gen} 2>/dev/null; then
    awk -v off="# $line" -v on="$line" '$0 == off {{ print on; next }} {{ print }}' \\
      {locale_gen} > {locale_gen}.new && cat {locale_gen}.new > {locale_gen}
    rm -f {locale_gen}.new
  else
    printf '%s\\n' "$line" >> {locale_gen}
  fi
fi
if command -v locale-gen >/dev/null 2>&1; then
  locale-gen
else
  localedef -i "$(printf '%s' "$loc" | sed 's/[.][^@]*//')" -f "${{line#* }}" "$loc"
fi
if ! present; then
  echo "La lingua $loc non risulta generata."
  exit 4
fi
"""


def locale_commands(root: str, settings: UserSettings) -> list[ChrootCommand]:
    """Commands that generate the system language in the installed system."""
    return [
        chroot_command(
            root,
            [
                "sh", "-c", generate_locale_script(), "sh",
                settings.locale, normalised_locale(settings.locale),
                *_without_codeset(settings.locale),
            ],
        )
    ]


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
        chroot_command(root, ["sh", "-c", desktop_groups_script(), "sh", settings.username]),
    ]
    if settings.password:
        # The password travels on stdin, never in the process list.
        commands.append(
            chroot_command(root, ["chpasswd"], stdin=f"{settings.username}:{settings.password}\n")
        )
    return commands


def desktop_groups_script(groups: Sequence[str] = DESKTOP_GROUPS) -> str:
    """Shell script adding ``$1`` to each of ``groups`` that exists.

    The user name travels as ``$1``, never inside the script text.
    """
    names = " ".join(groups)
    return (
        f"for g in {names}; do "
        'if getent group "$g" >/dev/null 2>&1; then usermod -aG "$g" "$1"; fi; '
        "done"
    )


def secure_boot_available(root: str) -> bool:
    """True when the extracted system carries both a signed shim and a signed GRUB."""
    shim = list(Path(root).glob(SIGNED_SHIM_GLOB))
    return bool(shim) and os.path.isfile(os.path.join(root, SIGNED_GRUB))


def removable_loader_is_shim(root: str, esp_root: str) -> bool:
    """True when ``EFI/BOOT/BOOTX64.EFI`` is the extracted system's signed shim.

    Decided from the files, not from what grub-install was asked: it copies
    the signed shim there byte for byte, so the two files either are the same
    or the loader is something else.  That holds whichever way grub-install
    chose its mode - told to, or by its own default.
    """
    installed = esp.esp_files(esp_root).get(esp.REMOVABLE_PATH.lower())
    if installed is None:
        return False
    loader = os.path.join(esp_root, *installed.split("/"))
    try:
        return any(_same_bytes(loader, shim) for shim in Path(root).glob(SIGNED_SHIM_GLOB))
    except OSError:
        return False


def _same_bytes(first: str | Path, second: str | Path) -> bool:
    """True when the two files have the same content.

    Read and compared here rather than with ``filecmp.cmp``, which remembers
    its answers by size and modification time: two different files of the
    same size written in the same instant would be "equal" from its cache.
    """
    if os.path.getsize(first) != os.path.getsize(second):
        return False
    with open(first, "rb") as one, open(second, "rb") as other:
        while True:
            chunk = one.read(_READ_CHUNK)
            if chunk != other.read(_READ_CHUNK):
                return False
            if not chunk:
                return True


SECURE_BOOT_OPTION = "--uefi-secure-boot"


def grub_install_has(help_text: str, option: str = SECURE_BOOT_OPTION) -> bool:
    """True when the output of ``grub-install --help`` lists ``option``.

    ``--uefi-secure-boot`` is a Debian and Ubuntu addition, not upstream
    GRUB.  A derivative that ships the signed shim and GRUB with an upstream
    ``grub-install`` would answer "unrecognized option" - at 85%, on a drive
    already erased, partitioned and filled.
    """
    return re.search(rf"(?<![\w-]){re.escape(option)}(?![\w-])", help_text) is not None


def bootloader_commands(root: str, secure_boot: bool = False) -> list[ChrootCommand]:
    """Install a UEFI GRUB that boots on machines the drive has never seen.

    ``--removable`` writes ``EFI/BOOT/BOOTX64.EFI`` instead of relying on an
    NVRAM entry, which is the only thing that works when the drive is moved to
    another computer; it also skips the NVRAM update entirely.  The debconf
    answers make the installed system's own GRUB upgrades behave the same way.

    With ``secure_boot`` the Secure Boot mode is chosen explicitly rather than
    left to the default: the signed shim becomes ``BOOTX64.EFI`` with the
    signed GRUB next to it, so the drive also starts on PCs with Secure Boot
    on.  Unsigned GRUB at that path would not.
    """
    grub_install = [
        "grub-install",
        "--target=x86_64-efi",
        f"--efi-directory={ESP_MOUNT}",
        "--boot-directory=/boot",
        "--removable",
    ]
    if secure_boot:
        grub_install.append(SECURE_BOOT_OPTION)
    return [
        chroot_command(root, ["debconf-set-selections"], stdin=GRUB_DEBCONF),
        chroot_command(root, grub_install),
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
    commands.append(chroot_command(root, ["sh", "-c", REGENERATE_INITRAMFS]))
    return commands


def chroot_commands(
    root: str, settings: UserSettings, secure_boot: bool = False
) -> list[ChrootCommand]:
    """Every command run inside the chroot: user, live cleanup, bootloader."""
    return [
        *user_commands(root, settings),
        *live_cleanup_commands(root, settings.username),
        *bootloader_commands(root, secure_boot),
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
# unsquashfs' progress bar: "[=====/      ] 1234/5678  21%".  It is redrawn
# with a carriage return, which universal newlines turn into one line each.
_BAR_RE = re.compile(r"(\d+)/(\d+)\s+\d+%")


def unsquashfs_total(line: str) -> int | None:
    """Extract the expected inode count from unsquashfs' summary line."""
    match = _TOTAL_RE.search(line)
    return int(match.group(1)) if match else None


def unsquashfs_bar(line: str) -> tuple[int, int] | None:
    """Read ``(done, total)`` from one redraw of unsquashfs' progress bar.

    Without ``-i`` unsquashfs prints no per-file lines at all, only this bar,
    so it is the one honest measure of how far the extraction has got.
    """
    matches = _BAR_RE.findall(line)
    if not matches:
        return None
    done, total = matches[-1]  # a line can hold several redraws
    return int(done), int(total)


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
def validate_locale(locale: str) -> None:
    """Raise :class:`BackendError` unless ``locale`` is a glibc locale name."""
    if not _LOCALE_RE.fullmatch(locale):
        raise BackendError(
            f"Lingua del sistema non valida: {locale!r}. Deve avere la forma it_IT.UTF-8."
        )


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
    if not _USERNAME_RE.fullmatch(user.username):
        raise BackendError(f"Nome utente non valido: {user.username}")
    if any(character in user.full_name for character in _FULL_NAME_FORBIDDEN):
        raise BackendError(
            "Nome e cognome non validi: non possono contenere «:» né ritorni a capo."
        )
    if not _HOSTNAME_RE.fullmatch(hostname_of(user)):
        raise BackendError(f"Nome del computer non valido: {hostname_of(user)}")
    validate_locale(user.locale)
    if not _TIMEZONE_RE.fullmatch(user.timezone) or ".." in user.timezone:
        raise BackendError(f"Fuso orario non valido: {user.timezone}")
    if "\n" in user.password or "\r" in user.password:
        raise BackendError("La password non può contenere ritorni a capo.")


def host_problem() -> str:
    """Why this machine cannot run the mode at all; empty when it can.

    Asked before the confirmation dialog, so nobody types the erase word only
    to be told the mode cannot run here.
    """
    if platform.system() != "Linux":
        return (
            "La modalità offline Debian/Ubuntu funziona solo da Linux. "
            "Da Windows usa «Macchina virtuale»."
        )
    if not privileges.is_elevated():
        # The advice names the build in use: the AppImage's own path, the
        # installed command, or plain "as root" from a source checkout.
        return (
            "La modalità offline Debian/Ubuntu scrive il disco direttamente, quindi "
            "servono i privilegi di root. " + privileges.run_as_admin_hint()
        )
    return ""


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
    elevated = privileges.is_elevated()
    requirements.append(
        Requirement(
            name="Privilegi di amministratore",
            found=elevated,
            detail="root" if elevated else privileges.run_as_admin_detail(),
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
        creationflags=proc.no_window_flags(),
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


def _feed_stdin(pipe: IO[str], text: str) -> None:
    """Write ``text`` to a child's standard input and close it.

    A child that exits without reading it all breaks the pipe.  That is the
    child's failure to report, through its exit code and its output - not a
    traceback from here, on a drive that is already erased.  ``communicate()``
    ignores the same errors for the same reason (on Windows the write fails
    with ``EINVAL`` rather than ``EPIPE``, hence ``OSError``).
    """
    with contextlib.suppress(OSError):
        pipe.write(text)
    with contextlib.suppress(OSError):
        pipe.close()


class _Cancelled(Exception):
    """Internal signal: the user asked to stop the installation."""


class LinuxOfflineBackend:
    """Extract a Debian/Ubuntu ISO onto a USB drive without a virtual machine."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = False
        self._workdir: str | None = None
        self._mounts: list[str] = []
        self._copy_step = -1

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
                "Attenzione: servono i privilegi di root per scrivere il disco. "
                + privileges.run_as_admin_hint(),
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
        self._copy_step = -1
        extract_iso_file(
            request.iso_path,
            squashfs,
            squashfs_file,
            on_chunk=lambda copied, total: self._copy_progress(copied, total, progress),
            index=index,  # already built above: no second walk of the image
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
        """Report the squashfs copy every tenth, and stop promptly when cancelled.

        The callback runs once per megabyte; every report is a line in the
        log, so only each new tenth of the copy is reported.
        """
        self._check_cancelled()
        if not total:
            return
        step = min(copied * PROGRESS_STEPS // total, PROGRESS_STEPS)
        if step == self._copy_step:
            return
        self._copy_step = step
        progress(
            18 + step * 2 // PROGRESS_STEPS,
            f"Copia del sistema dalla ISO: {step * 100 // PROGRESS_STEPS}%",
        )

    # ------------------------------------------------------------------
    # Thin wrappers: the only code that touches the machine
    # ------------------------------------------------------------------
    def _run_command(
        self,
        argv: Sequence[str],
        stdin: str | None = None,
        forward: ProgressCallback | None = None,
    ) -> str:
        """Run one command, return its output, raise :class:`BackendError` if it fails.

        With ``forward`` every output line also goes to that callback as it
        arrives, for the slow steps that would otherwise sit silent.
        """
        self._check_cancelled()
        try:
            process = subprocess.Popen(
                list(argv),
                stdin=subprocess.PIPE if stdin is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=proc.no_window_flags(),
            )
        except OSError as exc:
            raise BackendError(f"Impossibile eseguire {argv[0]}: {exc}") from exc
        self._process = process
        if forward is None:
            output, _ = process.communicate(stdin)
        else:
            output = self._stream_output(process, stdin, forward)
        self._process = None
        if self._cancelled:
            raise _Cancelled
        if process.returncode != 0:
            detail = (output or "").strip()
            raise BackendError(
                f"Il comando {' '.join(argv)} è fallito (codice {process.returncode})."
                + (f"\n{detail}" if detail else "")
            )
        return output or ""

    @staticmethod
    def _stream_output(
        process: subprocess.Popen[str], stdin: str | None, forward: ProgressCallback
    ) -> str:
        """Send ``stdin``, pass each output line on as it arrives, return them all.

        The input is written from a thread of its own, as ``communicate()``
        does it: written first and read afterwards, a child that fills its
        output pipe before it has read its input would block for ever.
        """
        writer = None
        if stdin is not None and process.stdin is not None:
            writer = threading.Thread(
                target=_feed_stdin, args=(process.stdin, stdin), daemon=True
            )
            writer.start()
        lines: list[str] = []
        assert process.stdout is not None
        for raw_line in process.stdout:
            line = raw_line.rstrip()
            lines.append(line)
            if line:
                forward(None, line)
        process.wait()
        if writer is not None:
            writer.join()
        return "\n".join(lines)

    def _expand_squashfs(self, squashfs: str, root: str, progress: ProgressCallback) -> None:
        """Run unsquashfs and turn its progress bar into a moving progress bar."""
        argv = ["unsquashfs", "-f", "-d", root, squashfs]
        try:
            process = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=proc.no_window_flags(),
            )
        except OSError as exc:
            raise BackendError(f"Impossibile eseguire unsquashfs: {exc}") from exc
        self._process = process
        last_step = -1
        assert process.stdout is not None
        for raw_line in process.stdout:
            if self._cancelled:
                break
            reading = unsquashfs_bar(raw_line)
            if reading is None:
                continue
            done, total = reading
            if total <= 0:
                continue
            # Every report is a log line: one per twentieth of the extraction.
            step = min(done * EXTRACTION_STEPS // total, EXTRACTION_STEPS)
            if step == last_step:
                continue
            last_step = step
            percent = unsquashfs_percent(step, EXTRACTION_STEPS)
            progress(
                percent,
                f"Estrazione del sistema sulla chiavetta: {step * 100 // EXTRACTION_STEPS}%",
            )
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
            result = subprocess.run(
                ["umount", target],
                capture_output=True,
                text=True,
                check=False,
                creationflags=proc.no_window_flags(),
            )
        except OSError:
            return False
        return result.returncode == 0 and not os.path.ismount(target)

    def _sync(self) -> None:
        """Flush buffered writes to the USB drive before unmounting or restoring it."""
        with contextlib.suppress(OSError):
            subprocess.run(
                ["sync"],
                capture_output=True,
                text=True,
                check=False,
                creationflags=proc.no_window_flags(),
            )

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
        # Before the live cleanup: purging the live packages already rebuilds
        # the initramfs, and that build must be the generic one too.
        self._write_file(os.path.join(root, INITRAMFS_TOOLS_CONF), INITRAMFS_TOOLS_CONTENT)
        self._write_file(os.path.join(root, DRACUT_CONF), DRACUT_CONTENT)

        for source, target, fstype, options in chroot_mounts(root):
            self._mount(source, target, fstype, options)

        for command in user_commands(root, settings):
            self._run_command(command.argv, command.stdin)
        self._generate_locale(root, settings, progress)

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

        self._install_bootloader(root, progress)

    def _generate_locale(
        self, root: str, settings: UserSettings, progress: ProgressCallback
    ) -> None:
        """Generate the system language; report a failure instead of raising.

        By now the drive is written and the account exists: a system that
        starts in English is still a working drive, so a language that cannot
        be generated is worth a warning in the log, not a failed installation.
        """
        progress(None, f"Generazione della lingua del sistema ({settings.locale})…")
        try:
            for command in locale_commands(root, settings):
                self._run_command(command.argv, command.stdin)
        except BackendError as exc:
            progress(
                None,
                f"Attenzione: la lingua {settings.locale} non è stata generata nel sistema "
                "installato, che partirà in inglese. Dopo il primo avvio si può rimediare con "
                f"«sudo dpkg-reconfigure locales».\n{exc}",
            )

    def _install_bootloader(self, root: str, progress: ProgressCallback) -> None:
        """Run grub-install the way this system's grub-install can be run."""
        signed = secure_boot_available(root)
        explicit = signed and self._grub_install_has_secure_boot(root, progress)
        if explicit:
            step = "Installazione del bootloader UEFI (--removable, con Secure Boot)…"
        elif signed:
            step = (
                "Installazione del bootloader UEFI (--removable; il grub-install di "
                f"questo sistema non ha l'opzione {SECURE_BOOT_OPTION}: dopo si controlla "
                "che cosa ha installato)…"
            )
        else:
            step = (
                "Installazione del bootloader UEFI (--removable, senza Secure Boot: "
                "nel sistema mancano shim e GRUB firmati)…"
            )
        progress(85, step)
        for command in bootloader_commands(root, explicit):
            self._run_command(command.argv, command.stdin, forward=progress)

        esp_root = os.path.join(root, ESP_MOUNT.lstrip("/"))
        progress(92, "Controllo dell'avvio su altri PC…")
        # Whatever was asked and whatever grub-install decided, the file on
        # the ESP says which it is; and when it is shim, the check below
        # wants the GRUB it starts next to it.
        shim = removable_loader_is_shim(root, esp_root)
        if signed and not shim:
            # Asked for or not, the image could have had Secure Boot and the
            # drive does not: worth more than silence.
            progress(
                None,
                "Attenzione: grub-install non ha messo shim in EFI/BOOT/BOOTX64.EFI. Su un "
                "PC con Secure Boot attivo la chiavetta non si avvierà.",
            )
        self._check_removable_loader(esp_root, progress, shim=shim)

    def _grub_install_has_secure_boot(self, root: str, progress: ProgressCallback) -> bool:
        """Ask the extracted system's grub-install whether it knows the option."""
        try:
            help_text = self._run_command(chroot_command(root, ["grub-install", "--help"]).argv)
        except BackendError as exc:
            # No answer is not a reason to stop: without the option
            # grub-install still runs, and still fails loudly if it must.
            progress(None, f"grub-install --help non ha risposto ({exc}): proseguo senza.")
            return False
        return grub_install_has(help_text or "")

    def _check_removable_loader(
        self, esp_root: str, progress: ProgressCallback, shim: bool | None = None
    ) -> None:
        """Make sure the drive boots from the removable media path, and only that.

        Firmware that finds no boot entry for the drive - which is every PC
        but none - starts ``EFI/BOOT/BOOTX64.EFI``.  If it is missing the
        drive boots nowhere.  With Secure Boot that file is shim (``shim``),
        which starts ``grubx64.efi`` from its own directory: without it the
        drive stops just as surely, so that is an error too.

        The files, the rule for shim's ``fbx64.efi`` and the reasons are in
        :mod:`install_os_in_usb.core.esp`, shared with the other backends.
        """
        try:
            lines = esp.check_removable_loader(esp_root, shim)
        except OSError as exc:
            raise BackendError(f"Impossibile sistemare i file di avvio: {exc}") from exc
        for line in lines:
            progress(None, line)
        progress(None, "EFI/BOOT/BOOTX64.EFI presente: la chiavetta si avvia su altri PC UEFI.")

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
        """Sync, unmount everything safely, give the disk back and remove the work dir.

        The steps report into a list and the list goes to ``progress`` at the
        end.  ``progress`` is the caller's, a GUI callback crossing a thread
        boundary: called along the way, one that raised would stop the
        cleanup there, with the disk not given back and a work directory of
        several gigabytes left behind.  Each step also runs whatever the one
        before it did.
        """
        report: list[str] = []
        unmount_failed = False
        checked_mounts: list[str] = []
        try:
            self._sync()
            while self._mounts:
                target = self._mounts.pop()
                checked_mounts.append(target)
                if not self._unmount(target):
                    unmount_failed = True
                    report.append(f"Attenzione: impossibile smontare {target}.")
            self._sync()
        finally:
            try:
                report += unmount.restore_disk(disk_device)
            finally:
                self._remove_workdir(report, unmount_failed, checked_mounts)
                self._workdir = None
                self._process = None
        for line in report:
            progress(None, line)

    def _remove_workdir(
        self, report: list[str], unmount_failed: bool, checked_mounts: Sequence[str]
    ) -> None:
        if not self._workdir or not os.path.isdir(self._workdir):
            return
        # self._mounts is only non-empty here if unmounting was cut short.
        if unmount_failed or self._mounts or self._has_active_mounts(checked_mounts):
            report.append(
                f"Attenzione: cartella di lavoro {self._workdir} non rimossa "
                "perché almeno un punto di mount è ancora attivo."
            )
        else:
            shutil.rmtree(self._workdir, ignore_errors=True)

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
  Debian's own ``grub-install --removable`` produces.  openSUSE names the
  same files ``shim.efi``, ``grub.efi`` and ``MokManager.efi``.
* Linux without shim: ``grubx64.efi``, ``grub.efi`` or
  ``systemd-bootx64.efi`` as ``BOOTX64.EFI``.

An existing ``BOOTX64.EFI`` is never touched: it is what the installer chose.
Neither is anything else already in ``EFI/BOOT``: files are only ever added.
What VM mode calls (:func:`check_fallback_loader`) is best effort and reports
instead of raising - the installation has already happened inside the virtual
machine, and a failed check must not turn it into an error.  A backend that
writes the ESP itself calls :func:`check_removable_loader`, which does raise:
there the drive is the program's own work, and a drive that would not start
is its failure to report.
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
# What shim, started as BOOTX64.EFI, looks for in its own directory: its
# fallback program first and, when that is not there, GRUB.
SHIM_FALLBACK = "EFI/BOOT/fbx64.efi"
SHIM_SECOND_STAGE = "EFI/BOOT/grubx64.efi"
_WINDOWS_LOADER = "efi/microsoft/boot/bootmgfw.efi"
# Windows' directory is recognised by its own rule.  Every other directory
# under EFI/ is a candidate, EFI/BOOT included: an installer can leave its
# loader there under its own name and never create BOOTX64.EFI.
_NOT_VENDORS = {"microsoft"}
# "efi/<vendor>/<file>": two separators.
_VENDOR_FILE_DEPTH = 2
# Unified kernel images: a kernel firmware can start, with no boot manager.
_KERNEL_IMAGES = re.compile(r"^efi/linux/[^/]+\.efi$")


@dataclass(frozen=True)
class _Layout:
    """A boot loader as an installer leaves it in ``EFI/<vendor>/``.

    ``first`` is the file firmware has to start, so it is the one copied to
    ``BOOTX64.EFI``.  It loads the others from its own directory under their
    own names, so they are copied next to it unchanged: ``required`` must all
    be there for the layout to be recognised, ``optional`` come along when
    they exist.
    """

    first: str
    required: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()


# Best first: a signed chain before a bare loader, in any vendor directory.
_LAYOUTS = (
    # shim, and the GRUB it verifies and starts: Debian, Ubuntu, Fedora.
    _Layout("shimx64.efi", ("grubx64.efi",), ("mmx64.efi", "grub.cfg")),
    # openSUSE builds shim to look for the same files without "x64".
    _Layout("shim.efi", ("grub.efi",), ("MokManager.efi", "grub.cfg")),
    # No shim: the loader is started directly.
    _Layout("grubx64.efi", optional=("grub.cfg",)),
    _Layout("grub.efi", optional=("grub.cfg",)),
    # systemd-boot reads loader/ from the root of the partition it was
    # started from; "bootctl install" makes this same copy.
    _Layout("systemd-bootx64.efi"),
)

_TIMEOUT_S = 30


@dataclass(frozen=True)
class FallbackPlan:
    """What :func:`plan_fallback` decided.

    ``status`` is ``"ok"`` (the removable path is there), ``"repair"``
    (``copies`` will create it) or ``"missing"`` (nothing usable was found).
    ``copies`` are ``(source, destination)`` paths relative to the ESP, in the
    order to make them: what ``BOOTX64.EFI`` loads first, ``BOOTX64.EFI``
    itself last.  No destination in it exists yet.
    """

    status: str
    copies: tuple[tuple[str, str], ...] = ()
    source: str = ""
    notes: tuple[str, ...] = field(default=())
    # Whether BOOTX64.EFI is shim, when the plan itself put it there; ``None``
    # when somebody else did and nobody can say.  See fallback_verdict().
    shim: bool | None = None


@dataclass(frozen=True)
class BootCheck:
    """What was found on a drive's ESP, and what to tell the user about it.

    ``status`` is ``"ok"`` (the removable path was there), ``"repaired"`` (it
    was added), ``"missing"`` (no boot loader), ``"no-esp"`` (no EFI system
    partition) or ``"failed"`` (the check itself could not be made).
    """

    status: str
    lines: tuple[str, ...] = ()

    @property
    def bootable(self) -> bool:
        """True when the drive now starts from the removable media path."""
        return self.status in ("ok", "repaired")


def plan_fallback(files: dict[str, str]) -> FallbackPlan:
    """Decide how to provide ``EFI/BOOT/BOOTX64.EFI``.

    ``files`` maps lower-case ``/``-separated paths on the ESP to their real
    spelling: FAT does not care about case, installers do not agree on it.
    """
    notes: tuple[str, ...] = ()
    if REMOVABLE_PATH.lower() in files:
        return FallbackPlan("ok")
    if _WINDOWS_LOADER in files:
        source = files[_WINDOWS_LOADER]
        return FallbackPlan("repair", ((source, REMOVABLE_PATH),), source, shim=False)

    vendors = sorted(
        {
            path.split("/")[1]
            for path in files
            if path.startswith("efi/") and path.count("/") == _VENDOR_FILE_DEPTH
        }
        - _NOT_VENDORS
    )

    def present(vendor: str, name: str) -> str | None:
        return files.get(f"efi/{vendor}/{name.lower()}")

    for layout in _LAYOUTS:
        for vendor in vendors:
            first = present(vendor, layout.first)
            needed = [present(vendor, name) for name in layout.required]
            if not first or not all(needed):
                continue
            copies = []
            for name in (*layout.required, *layout.optional):
                source = present(vendor, name)
                destination = f"EFI/BOOT/{name}"
                if not source:
                    continue
                existing = files.get(destination.lower())
                if existing is None:
                    copies.append((source, destination))
                elif existing != source:
                    # Somebody put it there; it is not ours to replace.  (A
                    # loader found in EFI/BOOT itself is its own companion.)
                    notes = (*notes, f"Nota: {existing} c'era già ed è rimasto com'era.")
            # Last: firmware starts BOOTX64.EFI as soon as it exists, so by
            # then everything it loads has to be in place.
            copies.append((first, REMOVABLE_PATH))
            # Only the shim that asks for fbx64.efi and grubx64.efi by those
            # names is "shim" to fallback_verdict(); of another one built
            # with other names nothing is assumed.
            shim = True if layout.first == "shimx64.efi" else None if layout.required else False
            return FallbackPlan("repair", tuple(copies), first, notes, shim)
    kernels = sorted(files[path] for path in files if _KERNEL_IMAGES.match(path))
    if kernels:
        notes = (
            *notes,
            f"Nota: sulla partizione EFI c'è un kernel avviabile ({kernels[0]}) ma nessun "
            "boot manager: il disco si avvia solo dove il firmware ha una voce che punta "
            "a quel file.",
        )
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


def fallback_verdict(files: dict[str, str], shim: bool | None = None) -> str | None:
    """What to do with shim's ``fbx64.efi``: ``"remove"``, ``"keep"`` or ``None``.

    ``None`` means it is not there.  ``shim`` says whether ``BOOTX64.EFI`` is
    known to be shim (``True``), known not to be (``False``) or unknown.

    Started as ``BOOTX64.EFI`` with ``fbx64.efi`` next to it, shim runs that
    instead of GRUB: it writes a boot entry for the drive into the firmware
    of the PC it was started on and reboots.  On a drive made to be carried
    from PC to PC that is an entry left behind on every one of them, and it
    has caused boot loops.  So it is removed - but only when the drive starts
    without it:

    * ``grubx64.efi`` is next to ``BOOTX64.EFI``, where shim finds it; or
    * ``BOOTX64.EFI`` is not shim, and then nothing ever reads ``fbx64.efi``.

    Otherwise it stays, because it is what starts the drive.  That is how
    Ubuntu and Fedora install: shim as ``BOOTX64.EFI`` with ``fbx64.efi`` and
    no ``grubx64.efi`` beside it, GRUB being in ``EFI/<vendor>/`` where only
    ``fbx64.efi`` knows to look.  Without it shim stops at "Failed to open
    \\EFI\\BOOT\\grubx64.efi".

    Every backend goes through this one rule.
    """
    if SHIM_FALLBACK.lower() not in files:
        return None
    if shim is False or SHIM_SECOND_STAGE.lower() in files:
        return "remove"
    return "keep"


def settle_shim_fallback(
    root: str, files: dict[str, str], shim: bool | None = None
) -> list[str]:
    """Apply :func:`fallback_verdict` to the ESP at ``root``; lines for the log."""
    verdict = fallback_verdict(files, shim)
    if verdict == "remove":
        os.unlink(os.path.join(root, *files[SHIM_FALLBACK.lower()].split("/")))
        return ["Rimosso fbx64.efi: nessuna voce verrà scritta nel firmware dei PC."]
    if verdict == "keep":
        return [
            "Nota: sul disco c'è fbx64.efi di shim: al primo avvio su ogni PC verrà "
            "aggiunta una voce di avvio nel firmware di quel PC. È rimasto dov'è perché, "
            "senza grubx64.efi accanto a BOOTX64.EFI, è ciò che fa partire il disco."
        ]
    return []


def check_removable_loader(root: str, shim: bool | None = None) -> list[str]:
    """Check the removable path of an ESP an installer has just written.

    Raises :class:`BackendError` when the drive would not start on another
    PC: no ``BOOTX64.EFI``, or - when the caller knows it is shim - no
    ``grubx64.efi`` next to it for shim to start.  Otherwise settles
    ``fbx64.efi`` and returns lines for the log.
    """
    files = esp_files(root)
    if REMOVABLE_PATH.lower() not in files:
        raise BackendError(
            "Sulla partizione EFI manca EFI/BOOT/BOOTX64.EFI: il disco non si "
            "avvierebbe sugli altri PC."
        )
    if shim and SHIM_SECOND_STAGE.lower() not in files:
        raise BackendError(
            "EFI/BOOT/BOOTX64.EFI è shim, ma accanto non c'è grubx64.efi: il disco si "
            "fermerebbe all'avvio con «Failed to open \\EFI\\BOOT\\grubx64.efi»."
        )
    return settle_shim_fallback(root, files, shim)


def _copy_into_place(root: str, source: str, destination: str) -> None:
    """Copy one file on the ESP so that it is either absent or complete.

    The data is written to ``<name>.tmp``, flushed to the drive and only then
    given its real name.  A full partition, a pulled drive or a killed
    program therefore never leaves a truncated loader under a name firmware
    would start - it leaves a ``.tmp`` nobody looks for, or nothing.
    """
    target = os.path.join(root, *destination.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    partial = target + ".tmp"
    try:
        with (
            open(os.path.join(root, *source.split("/")), "rb") as reader,
            open(partial, "wb") as writer,
        ):
            shutil.copyfileobj(reader, writer)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(partial, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(partial)
        raise


def check_and_repair(root: str) -> BootCheck:
    """Apply :func:`plan_fallback` to the ESP mounted at ``root``."""
    files = esp_files(root)
    plan = plan_fallback(files)
    if plan.status == "ok":
        return BootCheck("ok", (
            "EFI/BOOT/BOOTX64.EFI presente: il disco si avvia anche su altri PC UEFI.",
            *settle_shim_fallback(root, files, plan.shim),
        ))
    if plan.status == "missing":
        return BootCheck("missing", (
            "Attenzione: sulla partizione EFI non c'è un bootloader riconosciuto. "
            "Il disco potrebbe avviarsi solo nella macchina virtuale.",
            *plan.notes,
        ))
    for source, destination in plan.copies:
        _copy_into_place(root, source, destination)
    return BootCheck("repaired", (
        f"Aggiunto EFI/BOOT/BOOTX64.EFI (copia di {plan.source}): senza, il disco si "
        "sarebbe avviato solo nella macchina virtuale.",
        *plan.notes,
        *settle_shim_fallback(root, esp_files(root), plan.shim),
    ))


def repair_fallback(root: str) -> list[str]:
    """:func:`check_and_repair`, for a caller that only wants the log lines."""
    return list(check_and_repair(root).lines)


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
    """The partition of ``device`` whose GPT type is the ESP, or ``None``.

    Raises :class:`BackendError` when ``lsblk`` itself fails.
    """
    _run(["udevadm", "settle"])
    result = _run(["lsblk", "-J", "-o", "PATH,PARTTYPE,TYPE,MOUNTPOINT", device])
    # "lsblk could not answer" is not "the drive has no ESP": the PATH column
    # alone needs util-linux 2.33, and an empty answer would otherwise read as
    # a drive without an EFI partition.
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise BackendError(
            f"lsblk non è riuscito a leggere {device} (codice {result.returncode})"
            + (f": {detail}" if detail else "")
        )
    try:
        nodes = json.loads(result.stdout or "{}").get("blockdevices", [])
    except json.JSONDecodeError as exc:
        raise BackendError(f"risposta di lsblk non leggibile per {device}") from exc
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
        removed = _powershell(f"Remove-PartitionAccessPath {target}")
        if removed.returncode != 0:
            # Not to be passed over: the user's EFI partition is still
            # mounted under %TEMP%, and a drive with a mounted volume is
            # not one to pull out.
            detail = (removed.stderr or removed.stdout or "").strip()
            raise BackendError(
                f"la partizione EFI è rimasta montata in {folder}"
                + (f" ({detail})" if detail else "")
                + ": prima di staccare il disco usa «Rimozione sicura dell'hardware»"
            )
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


def check_fallback_loader(device: str) -> BootCheck:
    """Check the removable media path on ``device`` and repair it if needed.

    Never raises: the result says what happened.
    """
    done: BootCheck | None = None
    try:
        with mounted_esp(device) as root:
            done = (
                BootCheck("no-esp", (
                    "Attenzione: nessuna partizione EFI trovata sul disco. Il disco "
                    "potrebbe non avviarsi sugli altri PC.",
                ))
                if root is None
                else check_and_repair(root)
            )
    except (OSError, subprocess.SubprocessError, BackendError) as exc:
        if done is not None:
            # The check was made; what failed is giving the partition back.
            return BootCheck(done.status, (*done.lines, f"Attenzione: {exc}."))
        return BootCheck("failed", (
            f"Attenzione: controllo dei file di avvio non riuscito ({exc}). Se il disco "
            "non si avvia su un altro PC, sceglilo dal menu di avvio del firmware.",
        ))
    return done


def ensure_fallback_loader(device: str) -> list[str]:
    """:func:`check_fallback_loader`, for a caller that only wants the log lines."""
    return list(check_fallback_loader(device).lines)

"""Offline Windows backend: apply a Windows image straight onto the drive (v0.3).

Instead of running Windows Setup inside QEMU, this backend does what Setup
itself does, with the tools every Windows 10/11 machine already has:

1. ``diskpart``: a GPT disk with an EFI system partition (FAT32), the
   Microsoft reserved partition and a Windows partition (NTFS).
2. ``DISM /Apply-Image``: one edition of ``sources\\install.wim`` (or
   ``install.esd``) from the ISO, mounted with ``Mount-DiskImage``.
3. ``Windows\\Panther\\unattend.xml``: account, language, time zone, computer
   name and the portability settings, read at the first boot
   (``backends/unattend.py``).
4. ``DISM /Apply-Unattend``: SAN policy 4, so the drive never mounts the
   internal disks of the PCs it boots on - Microsoft's Windows To Go step.
5. ``bcdboot W:\\Windows /s S: /f UEFI``: the boot files on the drive's own
   ESP and **no** boot entry in the firmware of the machine running this;
   with ``/s`` bcdboot relies on ``EFI\\BOOT\\BOOTX64.EFI``, which is then
   checked (``core/esp.py``).

Windows' own hardware checks (TPM, Secure Boot, CPU) belong to Setup, which
never runs here.

**Windows hosts only, for now.**  On Linux the image could be applied with
wimlib, but the boot configuration (BCD) is a registry hive only ``bcdboot``
writes reliably; doing it from Linux needs its own research.  From Linux,
Windows installs through VM mode.

Like the Linux backend, the decisions live in pure functions (the diskpart
script, command lines, edition choice, progress parsing) and the few
wrappers that touch the machine are replaced in the tests.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass

from install_os_in_usb.backends import unattend
from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
)
from install_os_in_usb.core import disks, esp, privileges, proc, unmount

ESP_SIZE_MB = 300
MSR_SIZE_MB = 16

REQUIRED_TOOLS: tuple[str, ...] = ("diskpart", "dism", "bcdboot", "powershell")

# Where the image sits on a Windows installation medium, in order of preference.
IMAGE_CANDIDATES: tuple[str, ...] = ("sources/install.wim", "sources/install.esd")
SPLIT_IMAGE = "sources/install.swm"

# Drive letters tried for the two partitions while they are being written.
# S: and W: are the ones Microsoft's own procedures use.
_PREFERRED_LETTERS = ("S", "W")
_FALLBACK_LETTERS = "RTUVXYZPQONMLKJIHGFED"

# DISM prints "[==========         50.0%                    ]", redrawn with a
# carriage return; some languages use a decimal comma.
_DISM_PERCENT_RE = re.compile(r"(\d{1,3})(?:[.,]\d+)?%")

# Progress range of the image application, the longest step by far.
APPLY_LOW, APPLY_HIGH = 15, 80
APPLY_STEPS = 20
_FULL = 100

_PRO_RE = re.compile(r"\bpro$", re.IGNORECASE)

# How DISM reports an image's architecture: the PROCESSOR_ARCHITECTURE_*
# number, as the name answer files and Windows itself use for it.
IMAGE_ARCHITECTURES: dict[int, str] = {0: "x86", 5: "arm", 6: "ia64", 9: "amd64", 12: "arm64"}
# The same, should a DISM ever answer with a word instead of the number.
_ARCHITECTURE_NAMES: dict[str, str] = {"x64": "amd64", "x86_64": "amd64", "i386": "x86"}
_ARCHITECTURE_LABELS: dict[str, str] = {
    "x86": "a 32 bit (x86)",
    "arm": "ARM a 32 bit",
    "arm64": "ARM a 64 bit (arm64)",
    "ia64": "Itanium",
}
_TIMEOUT_S = 120


@dataclass(frozen=True)
class WimImage:
    """One edition inside install.wim/esd."""

    index: int
    name: str
    description: str = ""


# ----------------------------------------------------------------------
# Pure helpers
# ----------------------------------------------------------------------
def diskpart_script(
    disk_number: int,
    esp_letter: str,
    windows_letter: str,
    esp_size_mb: int = ESP_SIZE_MB,
) -> str:
    """The partition plan: GPT, ESP (FAT32), MSR, Windows (NTFS).

    ``online``/``attributes`` undo what VM mode or a crashed run may have left
    (an offline or read-only disk); ``noerr`` because there is usually
    nothing to undo.  Every other command stops the script on failure.
    """
    return "\n".join(
        [
            f"select disk {disk_number}",
            "online disk noerr",
            "attributes disk clear readonly noerr",
            "clean",
            "convert gpt",
            f"create partition efi size={esp_size_mb}",
            'format quick fs=fat32 label="System"',
            f"assign letter={esp_letter}",
            f"create partition msr size={MSR_SIZE_MB}",
            "create partition primary",
            'format quick fs=ntfs label="Windows"',
            f"assign letter={windows_letter}",
            "exit",
            "",
        ]
    )


def remove_letters_script(letters: Sequence[str]) -> str:
    """Take the temporary drive letters away again (``noerr``: best effort)."""
    lines: list[str] = []
    for letter in letters:
        lines += [f"select volume {letter} noerr", f"remove letter={letter} noerr"]
    return "\n".join([*lines, "exit", ""])


def pick_letters(used: set[str], count: int = 2) -> list[str]:
    """Free drive letters for the ESP and the Windows partition."""
    taken = {letter.upper() for letter in used}
    free = [c for c in (*_PREFERRED_LETTERS, *_FALLBACK_LETTERS) if c not in taken]
    if len(free) < count:
        raise BackendError("Non ci sono lettere di unità libere per le partizioni.")
    return free[:count]


def apply_image_command(image: str, index: int, target: str) -> list[str]:
    return ["dism", "/Apply-Image", f"/ImageFile:{image}", f"/Index:{index}", f"/ApplyDir:{target}"]


def apply_unattend_command(target: str, answer_file: str) -> list[str]:
    return ["dism", f"/Image:{target}", f"/Apply-Unattend:{answer_file}"]


def bcdboot_command(
    windows_dir: str, esp_letter: str, language: str, tool: str = "bcdboot"
) -> list[str]:
    """Boot files on the drive's ESP, no boot entry on this machine.

    With ``/s`` bcdboot writes to the named partition and relies on the
    firmware opening ``EFI\\BOOT\\BOOTX64.EFI`` - Microsoft documents it for
    "a drive that will be booted on another computer".
    """
    return [tool, windows_dir, "/s", f"{esp_letter}:", "/f", "UEFI", "/l", language]


def image_bcdboot(windows_dir: str) -> str:
    """The applied image's own bcdboot, falling back to this machine's.

    Microsoft's deployment scripts run ``W:\\Windows\\System32\\bcdboot.exe``:
    the boot files then match the Windows being installed, not an older
    Windows that happens to run this program.
    """
    own = os.path.join(windows_dir, "System32", "bcdboot.exe")
    return own if os.path.isfile(own) else "bcdboot"


def parse_images(output: str) -> list[WimImage]:
    """Read ``Get-WindowsImage | ConvertTo-Json`` (one object or a list)."""
    try:
        data = json.loads(output) if output.strip() else []
    except json.JSONDecodeError as exc:
        raise BackendError(f"Elenco delle edizioni illeggibile: {exc}") from exc
    if isinstance(data, dict):
        data = [data]
    return [
        WimImage(
            index=int(item["ImageIndex"]),
            name=str(item.get("ImageName") or ""),
            description=str(item.get("ImageDescription") or ""),
        )
        for item in data
    ]


def choose_image(images: list[WimImage], preferred: str = "") -> WimImage:
    """The edition to apply.

    An explicit choice is matched against the edition names (exactly, then as
    a part of the name); with no choice, Pro when the image has it, because
    a home-made portable system usually wants it, otherwise the first one.
    """
    if not images:
        raise BackendError("L'immagine di Windows non contiene nessuna edizione.")
    wanted = preferred.strip().lower()
    if wanted:
        exact = [i for i in images if i.name.lower() == wanted]
        partial = [i for i in images if wanted in i.name.lower()]
        # "Pro" should pick "Windows 11 Pro", not "Windows 11 Pro N".
        partial.sort(key=lambda i: len(i.name))
        if exact or partial:
            return (exact or partial)[0]
        names = ", ".join(i.name for i in images)
        raise BackendError(f"Edizione «{preferred}» non trovata. Edizioni disponibili: {names}.")
    pro = [i for i in images if _PRO_RE.search(i.name)]
    return pro[0] if pro else images[0]


def parse_languages(output: str) -> tuple[list[str], str]:
    """Read ``(Languages, default language)`` from ``Get-WindowsImage -Index``."""
    try:
        data = json.loads(output) if output.strip() else {}
    except json.JSONDecodeError as exc:
        raise BackendError(f"Dettagli dell'edizione illeggibili: {exc}") from exc
    if isinstance(data, list):
        data = data[0] if data else {}
    languages = [str(language) for language in data.get("Languages") or []]
    default_index = data.get("DefaultLanguageIndex")
    default = ""
    if isinstance(default_index, int) and 0 <= default_index < len(languages):
        default = languages[default_index]
    return languages, default


def parse_architecture(output: str) -> str:
    """The image's architecture from ``Get-WindowsImage -Index``.

    ``"amd64"``, ``"arm64"``, ``"x86"``...; for a value this program has no
    name for, the value itself, which is then refused as "not amd64"; an
    empty string only when DISM reported nothing at all.
    """
    try:
        data = json.loads(output) if output.strip() else {}
    except json.JSONDecodeError as exc:
        raise BackendError(f"Dettagli dell'edizione illeggibili: {exc}") from exc
    if isinstance(data, list):
        data = data[0] if data else {}
    code = data.get("Architecture")
    if code is None or isinstance(code, bool):
        return ""
    # DISM gives the number.  A word, or the number as text, must not open
    # the guard by being unexpected: anything that is there is compared.
    text = str(code).strip().lower()
    if not text:
        return ""
    if text.isdigit():
        return IMAGE_ARCHITECTURES.get(int(text), text)
    return _ARCHITECTURE_NAMES.get(text, text)


def require_supported_architecture(architecture: str) -> None:
    """Refuse an image this program would turn into a drive that half works.

    The answer file names ``amd64`` in every component, and Windows ignores
    in silence a component written for another architecture: no local
    account, so the first boot demands a Microsoft account; no portability
    settings; and no SAN policy, so a Windows started from the drive brings
    the host PC's internal disks online read-write - the damage the answer
    file exists to prevent.  The boot files are x64 only as well
    (``EFI\\BOOT\\BOOTX64.EFI``).  An image whose architecture DISM did not
    report is let through.
    """
    if not architecture or architecture == unattend.ARCHITECTURE:
        return
    label = _ARCHITECTURE_LABELS.get(architecture, f"di tipo {architecture}")
    raise BackendError(
        f"Questa immagine di Windows è per processori {label}. Il programma prepara "
        "solo dischi per PC a 64 bit (x64): con un'altra architettura Windows "
        "ignorerebbe in silenzio il file di risposte, quindi niente account locale e "
        "dischi interni degli altri PC lasciati online. Usa un'ISO di Windows a 64 bit "
        "(x64)."
    )


def dism_percent(line: str) -> int | None:
    """The last percentage in one redraw of DISM's progress bar."""
    matches = _DISM_PERCENT_RE.findall(line)
    if not matches:
        return None
    value = int(matches[-1])
    return value if 0 <= value <= _FULL else None


def apply_progress(percent: int) -> int:
    """Map DISM's 0-100 onto the backend's apply range."""
    return APPLY_LOW + (APPLY_HIGH - APPLY_LOW) * percent // _FULL


def find_image(root: str) -> str:
    """The install image on a mounted ISO, refusing split images."""
    for candidate in IMAGE_CANDIDATES:
        path = os.path.join(root, *candidate.split("/"))
        if os.path.isfile(path):
            return path
    if os.path.isfile(os.path.join(root, *SPLIT_IMAGE.split("/"))):
        raise BackendError(
            "Questa ISO contiene un'immagine di Windows divisa in più file "
            "(install.swm), non ancora supportata. Usa un'ISO originale Microsoft."
        )
    raise BackendError(
        "Questa ISO non contiene un'installazione di Windows (sources\\install.wim "
        "o sources\\install.esd). Per altri sistemi usa la modalità macchina virtuale."
    )


def account_settings(
    request: InstallRequest, languages: list[str], default_language: str
) -> unattend.AccountSettings:
    """Translate the form into what the answer file needs."""
    user = request.user
    return unattend.AccountSettings(
        username=user.username,
        full_name=user.full_name,
        password=user.password,
        computer_name=unattend.computer_name(user),
        language=unattend.windows_language(user.locale),
        ui_language=unattend.choose_ui_language(user.locale, languages, default_language),
        time_zone=unattend.windows_time_zone(user.timezone),
    )


# ----------------------------------------------------------------------
# Validation and requirements
# ----------------------------------------------------------------------
def validate_request(request: InstallRequest) -> None:
    """Raise :class:`BackendError` when the request cannot be carried out."""
    if not request.iso_path:
        raise BackendError("Nessun file ISO selezionato.")
    if not os.path.isfile(request.iso_path):
        raise BackendError(f"File ISO non trovato: {request.iso_path}")
    if not request.disk_device:
        raise BackendError("Nessun disco USB selezionato.")
    if unmount.windows_disk_number(request.disk_device) is None:
        raise BackendError(f"Nome del disco non riconosciuto: {request.disk_device}")
    unattend.validate_windows_settings(request.user)


def check_requirements() -> list[Requirement]:
    """Report which external dependencies of this backend are available."""
    on_windows = platform.system() == "Windows"
    requirements = [
        Requirement(
            name="Windows",
            found=on_windows,
            detail=platform.system()
            if on_windows
            else "per ora funziona solo da Windows: da Linux usa la modalità macchina virtuale",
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
            detail="sì" if elevated else privileges.run_as_admin_detail(),
        )
    )
    return requirements


def host_problem() -> str:
    """Why this machine cannot run the mode at all; empty when it can.

    Asked before the confirmation dialog, so nobody types the erase word only
    to be told the mode cannot run here.
    """
    if platform.system() != "Windows":
        return (
            "La modalità offline per Windows per ora funziona solo da Windows. "
            "Da Linux usa «Macchina virtuale»."
        )
    if not privileges.is_elevated():
        # The installed executable always asks for elevation, so this mostly
        # reaches people running from source; the advice names their build.
        return (
            "La modalità offline per Windows scrive il disco con diskpart e DISM, quindi "
            "servono i privilegi di amministratore. " + privileges.run_as_admin_hint()
        )
    return ""


def missing_requirements() -> list[Requirement]:
    return [r for r in check_requirements() if not r.found and not r.optional]


def used_drive_letters() -> set[str]:
    """Letters already in use on this machine (Windows only)."""
    if platform.system() != "Windows":
        return set()
    import ctypes

    mask = ctypes.windll.kernel32.GetLogicalDrives()  # type: ignore[attr-defined]
    return {chr(ord("A") + bit) for bit in range(26) if mask & (1 << bit)}


class _Cancelled(Exception):
    """Internal signal: the user asked to stop the installation."""


def _console_encoding() -> str:
    """DISM, diskpart and bcdboot write in the console (OEM) code page."""
    return "oem" if platform.system() == "Windows" else "utf-8"


class WindowsOfflineBackend:
    """Apply a Windows image onto a USB drive without a virtual machine."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = False
        # While tidying up, a click on Cancel must not interrupt the commands
        # that give the letters back and close the ISO.
        self._cleaning = False
        self._workdir: str | None = None
        self._mounted_iso: str | None = None
        self._letters: list[str] = []

    # ------------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        """Stop the run; safe from another thread and before anything started."""
        self._cancelled = True
        if self._cleaning:
            return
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
            self._cleanup(progress)

    def _run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        try:
            return self._install(request, progress)
        except _Cancelled:
            progress(100, "Installazione annullata.")
            return 0

    def _install(self, request: InstallRequest, progress: ProgressCallback) -> int:
        progress(0, "Controllo dei requisiti…")
        validate_request(request)
        if platform.system() != "Windows":
            raise BackendError(
                "La modalità offline per Windows per ora funziona solo da Windows. "
                "Da Linux usa la modalità macchina virtuale."
            )
        missing = [r.name for r in check_requirements() if not r.found]
        if missing:
            raise BackendError("Requisiti mancanti: " + ", ".join(missing) + ".")
        disk_number = unmount.windows_disk_number(request.disk_device)
        assert disk_number is not None  # checked by validate_request

        self._workdir = tempfile.mkdtemp(prefix="install-os-in-usb-")
        progress(2, "Apertura della ISO…")
        iso_root = self._mount_iso(request.iso_path)
        image = find_image(iso_root)
        self._check_cancelled()

        progress(4, "Lettura delle edizioni di Windows…")
        chosen = choose_image(self._list_images(image), request.windows_edition)
        progress(None, f"Edizione: {chosen.name} (indice {chosen.index}).")
        details = self._image_details(image, chosen.index)
        # Before the drive is touched: see require_supported_architecture().
        self._check_architecture(details, progress)
        languages, default_language = parse_languages(details)
        account = account_settings(request, languages, default_language)
        progress(None, f"Lingua di Windows: {account.ui_language}.")
        self._check_cancelled()

        esp_letter, windows_letter = pick_letters(used_drive_letters())
        progress(6, f"Preparazione del disco {request.disk_device}…")
        disks.ensure_unchanged(request.disk_device, request.expected_disk)
        progress(8, "Creazione delle partizioni (GPT: EFI, MSR, Windows)…")
        self._diskpart(diskpart_script(disk_number, esp_letter, windows_letter))
        # Only now are the letters certainly ours: if diskpart stopped before
        # assigning them, cleanup must not take them from another volume.
        self._letters = [esp_letter, windows_letter]
        target = f"{windows_letter}:\\"

        progress(APPLY_LOW, f"Copia di {chosen.name} sul disco (la parte più lunga)…")
        self._apply_image(image, chosen.index, target, progress)

        progress(82, "Scrittura del file di risposte (account, lingua, fuso orario)…")
        panther = os.path.join(target, "Windows", "Panther")
        self._write_file(
            os.path.join(panther, "unattend.xml"), unattend.offline_answer_file(account)
        )

        progress(85, "Dischi interni degli altri PC offline (SAN policy)…")
        san_policy = os.path.join(self._workdir, "san_policy.xml")
        self._write_file(san_policy, unattend.san_policy_answer_file())
        self._run_command(apply_unattend_command(target, san_policy))

        progress(90, "Scrittura dei file di avvio UEFI (bcdboot)…")
        windows_dir = os.path.join(target, "Windows")
        self._run_command(
            bcdboot_command(
                windows_dir, esp_letter, account.ui_language, image_bcdboot(windows_dir)
            )
        )
        progress(94, "Controllo dell'avvio su altri PC…")
        for line in esp.repair_fallback(f"{esp_letter}:\\"):
            progress(None, line)

        progress(96, "Scrittura dei dati rimasti in memoria sul disco…")
        self._flush(progress)
        progress(97, "Pulizia…")
        progress(
            100,
            "Installazione completata. Al primo avvio Windows prepara i dispositivi e "
            "crea l'account: può richiedere qualche minuto e alcuni riavvii.",
        )
        return 0

    # ------------------------------------------------------------------
    # Thin wrappers: the only code that touches the machine
    # ------------------------------------------------------------------
    def _check_cancelled(self) -> None:
        if self._cancelled and not self._cleaning:
            raise _Cancelled

    def _run_command(
        self, argv: Sequence[str], on_line: ProgressCallback | None = None
    ) -> str:
        """Run one command, optionally reading its output as it arrives."""
        self._check_cancelled()
        try:
            process = subprocess.Popen(
                list(argv),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding=_console_encoding(),
                errors="replace",
                creationflags=proc.no_window_flags(),
            )
        except OSError as exc:
            raise BackendError(f"Impossibile eseguire {argv[0]}: {exc}") from exc
        self._process = process
        lines: list[str] = []
        assert process.stdout is not None
        for raw_line in process.stdout:
            line = raw_line.rstrip()
            lines.append(line)
            if on_line is not None and line:
                on_line(None, line)
        code = process.wait()
        self._process = None
        self._check_cancelled()
        output = "\n".join(lines).strip()
        if code != 0:
            raise BackendError(
                f"Il comando {argv[0]} è fallito (codice {code})."
                + (f"\n{output[-2000:]}" if output else "")
            )
        return output

    def _powershell(self, script: str) -> str:
        """Run a PowerShell script; any error stops it with a non-zero exit code.

        Without ``Stop`` most cmdlet errors are non-terminating: the script
        would carry on and exit 0 with an empty answer.
        """
        return self._run_command(
            ["powershell", "-NoProfile", "-Command", f"$ErrorActionPreference = 'Stop'; {script}"]
        )

    def _diskpart(self, script: str) -> str:
        assert self._workdir is not None
        path = os.path.join(self._workdir, "diskpart.txt")
        self._write_file(path, script)
        return self._run_command(["diskpart", "/s", path])

    def _apply_image(
        self, image: str, index: int, target: str, progress: ProgressCallback
    ) -> None:
        last_step = -1

        def on_line(_percent: int | None, line: str) -> None:
            nonlocal last_step
            value = dism_percent(line)
            if value is None:
                return
            step = value * APPLY_STEPS // _FULL
            if step != last_step:
                last_step = step
                progress(apply_progress(value), f"Copia di Windows sul disco: {value}%")

        self._run_command(apply_image_command(image, index, target), on_line)

    def _mount_iso(self, iso_path: str) -> str:
        """Mount the ISO (or reuse it if the user already opened it).

        The path is normalised first: Qt hands out ``C:/...`` and Windows keeps
        track of attached images by their ``C:\\...`` spelling.
        """
        iso_path = os.path.normpath(iso_path)
        quoted = iso_path.replace("'", "''")
        output = self._powershell(
            f"$i = Get-DiskImage -ImagePath '{quoted}'; $was = $i.Attached; "
            f"if (-not $was) {{ $i = Mount-DiskImage -ImagePath '{quoted}' -PassThru }}; "
            "$l = ($i | Get-Volume).DriveLetter; \"$was|$l\""
        )
        lines = output.strip().splitlines() or [""]
        was_attached, _, letter = lines[-1].partition("|")
        if was_attached.strip().lower() != "true":
            # Ours to close, even if what follows fails.
            self._mounted_iso = iso_path
        if not letter.strip():
            raise BackendError("La ISO è stata aperta ma Windows non le ha dato una lettera.")
        return f"{letter.strip()}:\\"

    def _list_images(self, image: str) -> list[WimImage]:
        quoted = image.replace("'", "''")
        return parse_images(
            self._powershell(
                f"Get-WindowsImage -ImagePath '{quoted}' | "
                "Select-Object ImageIndex, ImageName, ImageDescription | "
                "ConvertTo-Json -Compress"
            )
        )

    @staticmethod
    def _check_architecture(details: str, progress: ProgressCallback) -> None:
        architecture = parse_architecture(details)
        require_supported_architecture(architecture)
        if not architecture:
            # Let through, but not in silence: silence is what #30 was about.
            progress(
                None,
                "Attenzione: DISM non ha indicato l'architettura dell'immagine. Il "
                "programma la tratta come x64; se non lo è, Windows ignorerà il file di "
                "risposte (niente account locale, dischi interni degli altri PC online).",
            )

    def _image_details(self, image: str, index: int) -> str:
        """One edition's details as JSON, for the ``parse_*`` functions.

        Only this form of the call has them: without ``-Index``,
        ``Get-WindowsImage`` lists names and sizes and no architecture.
        """
        quoted = image.replace("'", "''")
        return self._powershell(
            f"Get-WindowsImage -ImagePath '{quoted}' -Index {index} | "
            "Select-Object Languages, DefaultLanguageIndex, Architecture | "
            "ConvertTo-Json -Compress"
        )

    def _write_file(self, path: str, content: str) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError as exc:
            raise BackendError(f"Impossibile scrivere {path}: {exc}") from exc

    def _flush(self, progress: ProgressCallback) -> None:
        """Write what Windows still holds in memory to the drive.

        Users unplug as soon as the window says "completed"; removing the
        drive letters does not flush the volumes.
        """
        letters = ",".join(self._letters)
        try:
            self._powershell(f"Write-VolumeCache -DriveLetter {letters}")
        except BackendError as exc:
            progress(
                None,
                f"Attenzione: scrittura della cache non riuscita ({exc}). Prima di "
                "scollegare il disco usa «Rimozione sicura dell'hardware».",
            )

    # ------------------------------------------------------------------
    def _cleanup(self, progress: ProgressCallback) -> None:
        """Give the letters back, close the ISO, remove the work directory.

        Reports instead of raising: a failure to tidy up must not mask the
        result of the installation.  The lines are collected and handed to
        ``progress`` at the end: it is the caller's callback, and one that
        raised half way would leave the ISO mounted and the work directory
        behind.
        """
        report: list[str] = []
        self._cleaning = True
        try:
            self._release_letters(report)
        finally:
            try:
                if self._mounted_iso:
                    quoted = self._mounted_iso.replace("'", "''")
                    try:
                        self._powershell(f"Dismount-DiskImage -ImagePath '{quoted}' | Out-Null")
                    except BackendError as exc:
                        report.append(f"Attenzione: la ISO è rimasta aperta: {exc}")
            finally:
                if self._workdir:
                    shutil.rmtree(self._workdir, ignore_errors=True)
                self._cleaning = False
                self._workdir = None
                self._mounted_iso = None
                self._letters = []
                self._process = None
        for line in report:
            progress(None, line)

    def _release_letters(self, report: list[str]) -> None:
        if not (self._letters and self._workdir):
            return
        try:
            self._diskpart(remove_letters_script(self._letters))
        except BackendError as exc:
            report.append(f"Attenzione: lettere di unità non rimosse: {exc}")
        # Every removal line is "noerr", so diskpart cannot say which one
        # failed: look instead.
        left = [letter for letter in self._letters if os.path.exists(f"{letter}:\\")]
        if left:
            report.append(
                "Attenzione: restano assegnate le lettere "
                + ", ".join(f"{letter}:" for letter in left)
                + ". Spariranno scollegando il disco."
            )

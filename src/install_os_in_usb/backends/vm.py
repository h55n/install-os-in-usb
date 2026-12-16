"""VM backend: run the native installer inside QEMU, writing to the real drive.

This is the generic engine: any ISO that boots on a normal PC also boots here,
so Windows and every Linux distribution are supported without per-distribution
code.  The USB drive is handed to QEMU as a raw physical disk, which means the
installation the user performs inside the window lands on the real hardware and
the drive boots on other machines afterwards.

Design choices, kept here so they survive refactoring:

* **UEFI only.**  The drive must boot on modern machines, so the virtual
  machine uses OVMF.  A per-run writable copy of the ``VARS`` file keeps the
  boot entries the installer creates without touching the system-wide file.
* **SATA, not virtio.**  The Windows installer ships no virtio drivers, so the
  drive is exposed through an AHCI controller as ``ide-hd``.  It is slower than
  virtio but works with every ISO.
* **``-boot once=d``.**  The machine boots from the ISO the first time only, so
  the reboot in the middle of the Windows setup continues from the drive
  instead of restarting the installer.
* **An answer file for Windows ISOs.**  Setup reads ``autounattend.xml`` from
  the root of a removable drive, so a 1.44 MB virtual USB stick carries one
  (see ``backends/unattend.py``).  It answers none of Setup's questions; it
  keeps BitLocker from sealing the drive to the *emulated* TPM, turns
  hibernation off and keeps other PCs' internal disks offline (#11).
* **The removable media path is checked afterwards.**  Boot entries the
  installer registers live in this run's copy of ``OVMF_VARS``, which is
  thrown away, so ``EFI/BOOT/BOOTX64.EFI`` on the drive is what other PCs will
  start; ``core/esp.py`` adds it when the installer did not.
"""

from __future__ import annotations

import contextlib
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from install_os_in_usb.backends import unattend
from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
)
from install_os_in_usb.core import disks, esp, fatimage, privileges, proc, unmount

# Firmware images, in the order they should be tried, as (code, vars) PAIRS.
# The two files must come from the same set: a 4 MiB code image needs a 4 MiB
# variable store, and pairing images from different packages gives a virtual
# machine that either refuses to start or loses its boot entries.
# Debian/Ubuntu, Fedora/RHEL, Arch, openSUSE, then the images QEMU ships itself
# (relative paths are resolved next to the QEMU binary, which is how the
# Windows build is laid out).
FIRMWARE_PAIRS: tuple[tuple[str, str], ...] = (
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
    ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"),
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/edk2-ovmf/x64/OVMF_CODE.fd", "/usr/share/edk2-ovmf/x64/OVMF_VARS.fd"),
    ("/usr/share/qemu/ovmf-x86_64-code.bin", "/usr/share/qemu/ovmf-x86_64-vars.bin"),
    ("share/edk2-x86_64-code.fd", "share/edk2-i386-vars.fd"),
)

# Secure Boot firmware, same "matched pair" rule, same distribution order.
# Windows 11 requires a Secure-Boot-capable machine, so these builds carry SMM
# support and, on most distributions, a variable store with the Microsoft keys
# already enrolled.
#
# Arch is the exception: it ships no key-enrolled variable store, so the
# machine comes up in Secure Boot *setup* mode.  That still counts as capable
# for the Windows 11 check, which is why the pair is here, but it is last and
# the keys are not there.
#
# Fedora's newer 4 MiB images are distributed as ``.qcow2``; every pflash drive
# below is ``format=raw``, so they are left out rather than mispaired.
SECURE_BOOT_FIRMWARE_PAIRS: tuple[tuple[str, str], ...] = (
    ("/usr/share/OVMF/OVMF_CODE_4M.secboot.fd", "/usr/share/OVMF/OVMF_VARS_4M.ms.fd"),
    ("/usr/share/OVMF/OVMF_CODE.secboot.fd", "/usr/share/OVMF/OVMF_VARS.ms.fd"),
    (
        "/usr/share/edk2/ovmf/OVMF_CODE.secboot.fd",
        "/usr/share/edk2/ovmf/OVMF_VARS.secboot.fd",
    ),
    ("/usr/share/qemu/ovmf-x86_64-smm-code.bin", "/usr/share/qemu/ovmf-x86_64-ms-vars.bin"),
    ("/usr/share/edk2/x64/OVMF_CODE.secboot.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/edk2-ovmf/x64/OVMF_CODE.secboot.fd", "/usr/share/edk2-ovmf/x64/OVMF_VARS.fd"),
    ("share/edk2-x86_64-secure-code.fd", "share/edk2-i386-vars.fd"),
)

# Software TPM emulator, in the order it should be tried.  ``shutil.which``
# covers PATH-based installations (including Windows ``swtpm.exe``); the
# explicit Unix paths are a fallback for desktop launchers that start the
# application with a stripped PATH missing the standard binary directories.
SWTPM_CANDIDATES: tuple[str, ...] = (
    "/usr/bin/swtpm",
    "/usr/local/bin/swtpm",
)

# How long to wait for the swtpm control socket before starting QEMU anyway.
SWTPM_START_TIMEOUT = 5.0

# Volume labels of Microsoft's ISOs (CCCOMA_X64FRE_IT-IT_DV9, CPBA_X64FRE...)
# and of the ones the Media Creation Tool writes (ESD-ISO).
_WINDOWS_LABEL_RE = re.compile(r"(X64|X86|A64|ARM64)FREV?_|^ESD-ISO$|^CCCOMA_|^CPBA_|^CCSA_")
# The same labels name the architecture: X64FRE, X86FRE, A64FRE (arm64).
_OTHER_ARCHITECTURE_LABEL_RE = re.compile(r"(X86|A64|ARM64)FREV?_")
# Files only a Windows installation medium has.
_WINDOWS_FILES = ("sources/install.wim", "sources/install.esd", "sources/boot.wim", "bootmgr")
# Where the ISO9660 primary volume descriptor keeps the volume label.
_PVD_OFFSET = 16 * 2048
_LABEL_SLICE = slice(40, 72)

# A full operating system installation needs room to breathe.
MIN_MEMORY_MB = 2048
MAX_MEMORY_MB = 65536
MIN_CPUS = 1
MAX_CPUS = 64


def qemu_binary() -> str | None:
    """Return the path to ``qemu-system-x86_64``, if it is installed.

    The Windows installer of QEMU does not add itself to ``PATH``, so the usual
    installation directory is searched as well.
    """
    found = shutil.which("qemu-system-x86_64") or shutil.which("qemu-system-x86_64.exe")
    if found:
        return found
    if platform.system() == "Windows":
        # Windows upper-cases environment variable names in os.environ.
        bases = {os.environ.get("PROGRAMFILES", r"C:\Program Files"), r"C:\Program Files"}
        for base in bases:
            candidate = Path(base) / "qemu" / "qemu-system-x86_64.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def _first_existing(candidates: tuple[str, ...]) -> str | None:
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def firmware_pairs(secure_boot: bool = False) -> tuple[tuple[str, str], ...]:
    """Return the firmware pairs to try, with or without Secure Boot."""
    return SECURE_BOOT_FIRMWARE_PAIRS if secure_boot else FIRMWARE_PAIRS


def find_ovmf(
    pairs: tuple[tuple[str, str], ...] = FIRMWARE_PAIRS,
    qemu: str | None = None,
    exists: Callable[[str], bool] = os.path.isfile,
) -> tuple[str | None, str | None]:
    """Return the first ``(code, vars)`` firmware pair whose files both exist.

    A pair is accepted only when **both** files are present: half a pair is
    worse than none, because the mismatch only shows up as a machine that will
    not boot.  Relative candidates are resolved against the QEMU installation.
    """
    qemu_dir = Path(qemu).resolve().parent if qemu else None
    for code, variables in pairs:
        if os.path.isabs(code):
            if exists(code) and exists(variables):
                return code, variables
            continue
        if qemu_dir is None:
            continue
        # QEMU keeps share/ either next to the binary (Windows) or one level
        # up (Linux: bin/ and share/ side by side).
        for root in (qemu_dir, qemu_dir.parent):
            resolved_code, resolved_vars = str(root / code), str(root / variables)
            if exists(resolved_code) and exists(resolved_vars):
                return resolved_code, resolved_vars
    return None, None


def swtpm_binary() -> str | None:
    """Return the path to ``swtpm``, if it is installed."""
    return shutil.which("swtpm") or shutil.which("swtpm.exe")


def find_swtpm(candidates: tuple[str, ...] = SWTPM_CANDIDATES) -> str | None:
    """Return the path to the ``swtpm`` emulator, if it is installed."""
    return swtpm_binary() or _first_existing(candidates)


def tpm_supported() -> bool:
    """True when this host's QEMU can talk to an emulated TPM.

    QEMU's ``-tpmdev emulator`` backend, and the Unix control socket swtpm is
    started with, only exist on POSIX hosts.  QEMU for Windows rejects the
    arguments, so even an installed ``swtpm.exe`` must not be used there.
    """
    return platform.system() != "Windows"


def accelerator() -> str:
    """Return the QEMU accelerator list for this host, fastest first.

    Separated by colons, which is what ``-machine accel=`` takes:
    ``accel=accels1[:accels2[:...]]``, and QEMU "uses the next one if the
    previous one fails to initialize".  A **comma** would end the accel value
    and start another machine property, so ``accel=kvm,tcg`` asks for a
    machine property called ``tcg`` and QEMU refuses to start - which is
    exactly what it did on every host that had hardware acceleration, while
    the slowest path, plain ``tcg``, was the only one that worked.
    """
    if platform.system() == "Windows":
        return "whpx:tcg"
    if os.path.exists("/dev/kvm"):
        return "kvm:tcg"
    return "tcg"


def prepare_vars_copy(vars_path: str, directory: str | None = None) -> str:
    """Copy the OVMF ``VARS`` template into a writable per-run file.

    The system-wide file is read-only and shared, so the virtual machine must
    never write to it directly.
    """
    target_dir = directory or tempfile.mkdtemp(prefix="install-os-in-usb-")
    target = os.path.join(target_dir, "OVMF_VARS.fd")
    shutil.copyfile(vars_path, target)
    os.chmod(target, 0o600)
    return target


def iso_volume_label(iso_path: str) -> str:
    """The ISO9660 volume label, or an empty string when there is none."""
    try:
        with open(iso_path, "rb") as handle:
            handle.seek(_PVD_OFFSET)
            descriptor = handle.read(2048)
    except OSError:
        return ""
    if descriptor[1:6] != b"CD001":
        return ""
    return descriptor[_LABEL_SLICE].decode("ascii", "replace").strip()


def other_architecture(iso_path: str) -> str:
    """``"X86"``, ``"A64"``... when the label says the ISO is not x64, else ``""``.

    VM mode has no check like offline Windows mode's, and needs none to be
    safe: the virtual machine is x86-64 with 64-bit UEFI firmware, which
    starts neither an arm64 nor a 32-bit Windows installer, so the amd64
    answer file is never left unread by a Windows that got installed.  The
    label is only read to say so before the user waits for a boot that will
    not happen.
    """
    match = _OTHER_ARCHITECTURE_LABEL_RE.search(iso_volume_label(iso_path).upper())
    return match.group(1) if match else ""


def looks_like_windows_iso(iso_path: str) -> bool:
    """True for a Windows installation medium.

    Microsoft's ISOs keep their files in UDF and often show only a README in
    the ISO9660 tree, so the volume label is checked first and the tree only
    as a second opinion.  The tree is read for its names only, which does not
    refuse files over 4 GiB: on a current image ``sources/install.wim`` is
    one, and it is the very file being looked for.

    A re-mastered image with its own label and its files only in UDF is
    still not recognised; :meth:`VmBackend._prepare_answers` says so in the
    log rather than leave it silent.
    """
    if _WINDOWS_LABEL_RE.search(iso_volume_label(iso_path).upper()):
        return True
    from install_os_in_usb.backends.linux_offline import iso_names

    try:
        names = iso_names(iso_path)
    except BackendError:
        return False
    return any(name in names for name in _WINDOWS_FILES)


def closing_message(check: esp.BootCheck) -> str:
    """The last line of a VM run, from what was found on the drive.

    Closing the window without installing ends the run exactly like a
    finished installation does, so the line is about the drive, not the run.
    """
    if check.bootable:
        return (
            "Macchina virtuale chiusa. Sul disco c'è un sistema che si avvia dal "
            "percorso UEFI standard: se l'installazione è arrivata in fondo, il disco è "
            "pronto."
        )
    if check.status in ("missing", "no-esp"):
        return (
            "Macchina virtuale chiusa. Sul disco non c'è un sistema avviabile: "
            "l'installazione non risulta completata. Riavviala e portala fino in fondo."
        )
    return (
        "Macchina virtuale chiusa. I file di avvio non sono stati controllati (vedi "
        "sopra): prova il disco su un PC prima di contarci."
    )


def check_requirements() -> list[Requirement]:
    """Report which external dependencies of this backend are available."""
    qemu = qemu_binary()
    code, vars_file = find_ovmf(qemu=qemu)
    secure_code, _secure_vars = find_ovmf(firmware_pairs(secure_boot=True), qemu=qemu)
    accel = accelerator()
    if tpm_supported():
        swtpm = find_swtpm()
        tpm_detail = swtpm or "swtpm non trovato: Windows 11 richiederà il trucco del registro"
    else:
        swtpm = None
        tpm_detail = "non disponibile su Windows: usa il trucco del registro"
    return [
        Requirement(
            name="QEMU",
            found=qemu is not None,
            detail=qemu or "qemu-system-x86_64 non trovato nel PATH",
        ),
        Requirement(
            name="Firmware UEFI (OVMF)",
            found=code is not None,
            detail=code or "nessuna coppia di immagini OVMF (codice + variabili) trovata",
        ),
        Requirement(
            name="Variabili UEFI (OVMF VARS)",
            found=vars_file is not None,
            detail=vars_file or "nessuna immagine OVMF_VARS abbinata al codice",
        ),
        Requirement(
            name="Secure Boot (OVMF)",
            found=secure_code is not None,
            detail=secure_code
            or "nessuna coppia di immagini OVMF con Secure Boot trovata",
            optional=True,
        ),
        Requirement(
            name="TPM 2.0 (swtpm)",
            found=swtpm is not None,
            detail=tpm_detail,
            optional=True,
        ),
        Requirement(
            name="Accelerazione hardware",
            found=accel != "tcg",
            detail=accel,
        ),
    ]


def missing_requirements() -> list[Requirement]:
    """Return only the mandatory requirements that are not satisfied."""
    return [r for r in check_requirements() if not r.found and not r.optional]


def validate_request(request: InstallRequest) -> None:
    """Raise :class:`BackendError` when the request cannot be carried out."""
    if not request.iso_path:
        raise BackendError("Nessun file ISO selezionato.")
    if not Path(request.iso_path).is_file():
        raise BackendError(f"File ISO non trovato: {request.iso_path}")
    if not request.disk_device:
        raise BackendError("Nessun disco USB selezionato.")
    if not (MIN_MEMORY_MB <= request.memory_mb <= MAX_MEMORY_MB):
        raise BackendError(
            f"Memoria non valida: {request.memory_mb} MB "
            f"(ammessi da {MIN_MEMORY_MB} a {MAX_MEMORY_MB})."
        )
    if not (MIN_CPUS <= request.cpus <= MAX_CPUS):
        raise BackendError(
            f"Numero di CPU non valido: {request.cpus} "
            f"(ammessi da {MIN_CPUS} a {MAX_CPUS})."
        )


def build_command(
    request: InstallRequest,
    ovmf_code: str | None = None,
    ovmf_vars: str | None = None,
    swtpm_socket: str | None = None,
    answers_image: str | None = None,
) -> list[str]:
    """Build the QEMU command line for ``request``.

    ``ovmf_vars`` must already be a writable per-run copy; see
    :func:`prepare_vars_copy`.  When ``request.secure_boot`` is set the caller
    must have taken the pair from :func:`firmware_pairs`, because the SMM
    arguments added here only make sense with a Secure Boot firmware.

    The TPM arguments are added only when ``swtpm_socket`` is given: the
    caller passes the per-run socket of an emulator it actually started, so a
    missing emulator (or merely an installed ``swtpm`` binary with nothing
    listening) leaves the command untouched.
    """
    qemu = qemu_binary() or "qemu-system-x86_64"
    machine = f"q35,accel={accelerator()}"
    if request.secure_boot:
        # Secure Boot needs System Management Mode: the firmware keeps the key
        # store in SMRAM so the guest cannot rewrite it.
        machine += ",smm=on"
    command = [
        qemu,
        "-name", "Install OS in USB",
        "-machine", machine,
        "-cpu", "max",
        "-m", str(request.memory_mb),
        "-smp", str(request.cpus),
    ]
    if request.secure_boot:
        command += [
            # Only the first pflash unit (the code image) is protected, which
            # is why the units below are written down instead of being left to
            # the order of the arguments.
            "-global", "driver=cfi.pflash01,property=secure,value=on",
            # edk2 asks for S3 to be off with an SMM build: a resume would
            # otherwise come back to firmware that has lost its SMM state.
            "-global", "ICH9-LPC.disable_s3=1",
        ]
    if ovmf_code:
        command += [
            "-drive",
            f"if=pflash,unit=0,format=raw,readonly=on,file={ovmf_code}",
        ]
        if ovmf_vars:
            command += ["-drive", f"if=pflash,unit=1,format=raw,file={ovmf_vars}"]
    if swtpm_socket:
        command += [
            "-chardev", f"socket,id=chrtpm,path={swtpm_socket}",
            "-tpmdev", "emulator,id=tpm0,chardev=chrtpm",
            "-device", "tpm-tis,tpmdev=tpm0",
        ]
    # The target drive: AHCI/SATA, because the Windows installer has no
    # virtio drivers.  Caching is disabled so nothing is lost on shutdown.
    command += [
        "-device", "ich9-ahci,id=ahci",
        "-drive",
        f"file={request.disk_device},format=raw,if=none,id=usbtarget,cache=none",
        "-device", "ide-hd,drive=usbtarget,bus=ahci.0,bootindex=1",
        # The ISO, booted once: later reboots continue from the drive.
        "-drive", f"file={request.iso_path},format=raw,if=none,id=installiso,media=cdrom",
        "-device", "ide-cd,drive=installiso,bus=ahci.1,bootindex=0",
        "-boot", "once=d,menu=on",
        # User-mode networking needs no privileges and lets the installer
        # download updates and language packs.
        "-netdev", "user,id=net0",
        "-device", "virtio-net-pci,netdev=net0",
        "-device", "usb-tablet",
        "-usb",
    ]
    if answers_image:
        # Setup only reads autounattend.xml from removable media, so the
        # answer file goes on a read-only virtual USB stick.
        command += [
            "-drive",
            f"file={answers_image},format=raw,if=none,id=answers,readonly=on",
            "-device", "usb-storage,drive=answers,removable=on",
        ]
    return command


class VmBackend:
    """Run an installation inside QEMU and report progress to the caller."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._swtpm_process: subprocess.Popen[bytes] | None = None
        self._swtpm_socket: str | None = None
        self._cancelled = False
        self._workdir: str | None = None
        # The device release_disk() actually released, so it is given back
        # exactly once, whichever way the run ends.
        self._released_device: str | None = None

    # ------------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        """Ask the running virtual machine to stop.

        Safe to call from another thread and before the process exists.
        """
        self._cancelled = True
        self._stop_process(self._process)
        self._stop_process(self._swtpm_process)
        self._remove_swtpm_socket()

    @staticmethod
    def _stop_process(
        process: subprocess.Popen[str] | subprocess.Popen[bytes] | None,
    ) -> None:
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    # ------------------------------------------------------------------
    def run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        """Carry out the installation.  Returns the QEMU exit code."""
        try:
            return self._run(request, progress)
        finally:
            # Also covers the early returns on cancel and any error raised
            # between taking the drive and starting QEMU.  Nested so that
            # neither can stop the other: _restore_disk() calls the caller's
            # progress callback, and one that raises must not leave swtpm
            # running and the work directory - firmware variables, answer
            # file - behind for the life of the program.
            try:
                self._restore_disk(progress)
            finally:
                self._cleanup()

    def _restore_disk(self, progress: ProgressCallback) -> None:
        """Give back a drive taken by release_disk(); a no-op the second time.

        A Windows disk left offline disappears from Explorer, which looks
        exactly like a drive the program destroyed.
        """
        device = self._released_device
        if device is None:
            return
        self._released_device = None
        for line in unmount.restore_disk(device):
            progress(None, line)

    def _run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        progress(0, "Controllo dei requisiti…")
        validate_request(request)

        if qemu_binary() is None:
            raise BackendError(
                "QEMU non è installato. Su Debian/Ubuntu: "
                "sudo apt install qemu-system-x86 ovmf"
            )

        ovmf_code, ovmf_vars_template = self._select_firmware(request, progress)
        if accelerator() == "tcg":
            progress(None, "Attenzione: accelerazione hardware non disponibile, "
                           "l'installazione sarà molto lenta.")

        progress(10, f"Preparazione del disco {request.disk_device}…")
        disks.ensure_unchanged(request.disk_device, request.expected_disk)
        # Remembered before the call: on Windows release_disk() can take the
        # disk offline and then fail on its second step, and a disk left
        # offline must still be given back.  Giving back a disk that was
        # never taken is harmless.
        self._released_device = request.disk_device
        for line in unmount.release_disk(request.disk_device):
            progress(None, line)
        if self._cancelled:
            return 0

        self._workdir = tempfile.mkdtemp(prefix="install-os-in-usb-")
        ovmf_vars = (
            prepare_vars_copy(ovmf_vars_template, self._workdir)
            if ovmf_vars_template
            else None
        )

        swtpm_socket = self._prepare_tpm(progress)
        if self._cancelled:
            return 0
        answers_image = self._prepare_answers(request, progress)

        command = build_command(
            request,
            ovmf_code,
            ovmf_vars,
            swtpm_socket,
            answers_image,
        )
        elevated = privileges.elevate_command(command)
        progress(20, "Avvio della macchina virtuale…")
        progress(None, "Comando: " + " ".join(elevated))
        progress(None, "Completa l'installazione nella finestra della macchina virtuale.")

        self._process = self._launch_qemu(elevated)

        progress(30, "Installazione in corso nella macchina virtuale…")
        try:
            assert self._process.stdout is not None
            for raw_line in self._process.stdout:
                line = raw_line.rstrip()
                if line:
                    progress(None, f"QEMU: {line}")
            code = self._process.wait()
        finally:
            # Given back as soon as QEMU lets go of it, before anything else
            # looks at the drive; run() would otherwise do it at the very end.
            self._restore_disk(progress)

        if self._cancelled:
            progress(100, "Installazione annullata.")
            return code
        if code != 0:
            raise BackendError(
                f"QEMU è terminato con codice {code}. "
                "Controlla il registro qui sopra per i dettagli."
            )
        # QEMU exiting with 0 means the window was closed, not that anything
        # was installed: the program cannot see inside the virtual machine.
        # So this reports what is on the drive now, and claims no more.
        progress(
            95,
            "Macchina virtuale chiusa. Controllo dei file di avvio che ci sono ora sul "
            "disco (il programma non può sapere se l'installazione è arrivata in fondo)…",
        )
        check = self._check_boot_files(request)
        for line in check.lines:
            progress(None, line)
        progress(100, closing_message(check))
        return code

    @staticmethod
    def _check_boot_files(request: InstallRequest) -> esp.BootCheck:
        """Check the removable media path, if the device is still that drive.

        The virtual machine can run for hours; a drive unplugged and replaced
        in the meantime must not get a bootloader copied onto it.
        """
        try:
            disks.ensure_unchanged(request.disk_device, request.expected_disk)
        except BackendError as exc:
            return esp.BootCheck("failed", (f"Controllo dei file di avvio saltato: {exc}",))
        return esp.check_fallback_loader(request.disk_device)

    def _prepare_answers(self, request: InstallRequest, progress: ProgressCallback) -> str | None:
        """Write the answer-file stick for a Windows ISO; ``None`` for any other."""
        if not looks_like_windows_iso(request.iso_path):
            # Said out loud: an unrecognised Windows image is installed
            # without the file, and nothing else would ever show it.
            progress(
                None,
                "Nessun file di risposte aggiunto: la ISO non è stata riconosciuta come "
                "Windows. Se invece lo è (un'immagine rimasterizzata, con un'etichetta "
                "diversa dal solito), senza quel file la cifratura del dispositivo può "
                "legare BitLocker al TPM emulato, e su un altro PC Windows chiederebbe "
                "una chiave di ripristino che non esiste: disattiva la cifratura del "
                "dispositivo in Windows prima di spostare il disco.",
            )
            return None
        other = other_architecture(request.iso_path)
        if other:
            progress(
                None,
                f"Attenzione: dall'etichetta questa ISO di Windows è per un'altra "
                f"architettura ({other}). La macchina virtuale è un PC x64: "
                "l'installazione con ogni probabilità non partirà. Usa un'ISO x64.",
            )
        assert self._workdir is not None
        path = os.path.join(self._workdir, "answers.img")
        fatimage.write_image(
            path, {"autounattend.xml": unattend.vm_answer_file().encode("utf-8")}
        )
        progress(
            None,
            "ISO di Windows: aggiungo un file di risposte che evita la cifratura "
            "BitLocker legata al TPM emulato, spegne l'ibernazione e lascia offline "
            "i dischi interni degli altri PC. Le domande dell'installazione restano.",
        )
        return path

    @staticmethod
    def _select_firmware(
        request: InstallRequest, progress: ProgressCallback
    ) -> tuple[str, str | None]:
        """Return the ``(code, vars)`` firmware pair this request needs.

        Asking for Secure Boot and not having it is an error rather than a
        fallback: the ordinary firmware would start, run for half an hour and
        then fail the very check the user ticked the box to pass.
        """
        code, variables = find_ovmf(
            firmware_pairs(request.secure_boot), qemu=qemu_binary()
        )
        if code is None:
            if request.secure_boot:
                raise BackendError(
                    "Firmware UEFI con Secure Boot non trovato. Su Debian/Ubuntu: "
                    "sudo apt install ovmf. In alternativa togli la spunta a "
                    "Secure Boot nelle opzioni avanzate."
                )
            raise BackendError(
                "Firmware UEFI (OVMF) non trovato. Su Debian/Ubuntu: "
                "sudo apt install ovmf"
            )
        if request.secure_boot:
            progress(None, f"Secure Boot attivo, firmware: {code}")
        return code, variables

    @staticmethod
    def _launch_qemu(elevated: list[str]) -> subprocess.Popen[str]:
        """Start QEMU, turning a launch failure into ``BackendError``."""
        try:
            return subprocess.Popen(
                elevated,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                # Only the console window is suppressed: the display is a
                # window of QEMU's own and opens as before.  Through the
                # unelevated RunAs wrapper it hides PowerShell, not QEMU's
                # console (see core/proc.py).
                creationflags=proc.no_window_flags(),
            )
        except OSError as exc:
            raise BackendError(f"Impossibile avviare QEMU: {exc}") from exc

    def _prepare_tpm(self, progress: ProgressCallback) -> str | None:
        """Start swtpm if available and return its per-run socket path.

        ``None`` means no TPM should be added to the QEMU command: the host
        cannot use one, swtpm is not installed, or it failed to start.  The
        socket lives in this run's own workdir, never in the shared temporary
        directory.
        """
        if not tpm_supported():
            return None
        binary = find_swtpm()
        if binary is None:
            return None
        progress(15, "Preparazione del TPM 2.0…")
        assert self._workdir is not None
        return self._start_swtpm(binary, self._workdir, progress)

    # ------------------------------------------------------------------
    def _start_swtpm(
        self,
        binary: str,
        workdir: str,
        progress: ProgressCallback,
    ) -> str | None:
        """Start a software TPM and return its control socket path.

        The TPM is optional, so an emulator that exits early or never creates
        its socket is stopped and reported, and the run continues without it:
        QEMU pointed at a socket nobody listens on would exit before ever
        opening the drive.
        """
        state_dir = os.path.join(workdir, "swtpm-state")
        os.makedirs(state_dir, exist_ok=True)
        socket_path = os.path.join(workdir, "swtpm.sock")
        command = [
            binary,
            "socket",
            "--tpm2",
            "--tpmstate", f"dir={state_dir}",
            "--ctrl", f"type=unixio,path={socket_path}",
            "--terminate",
        ]
        try:
            self._swtpm_process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=proc.no_window_flags(),
            )
        except OSError as exc:
            progress(None, f"TPM 2.0 non avviato: {exc}")
            return None
        self._swtpm_socket = socket_path
        self._wait_for_swtpm_socket(socket_path)
        if self._cancelled:
            return None
        if not os.path.exists(socket_path):
            self._stop_process(self._swtpm_process)
            self._swtpm_process = None
            self._remove_swtpm_socket()
            progress(None, "TPM 2.0 non disponibile: l'emulatore non è partito.")
            return None
        return socket_path

    def _wait_for_swtpm_socket(self, socket_path: str) -> None:
        deadline = time.monotonic() + SWTPM_START_TIMEOUT
        while time.monotonic() < deadline:
            if os.path.exists(socket_path):
                return
            process = self._swtpm_process
            if process is None or process.poll() is not None or self._cancelled:
                return
            time.sleep(0.05)

    def _remove_swtpm_socket(self) -> None:
        if self._swtpm_socket:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(self._swtpm_socket)
            self._swtpm_socket = None

    # ------------------------------------------------------------------
    def _cleanup(self) -> None:
        self._stop_process(self._swtpm_process)
        self._swtpm_process = None
        self._remove_swtpm_socket()
        self._process = None
        if self._workdir and os.path.isdir(self._workdir):
            shutil.rmtree(self._workdir, ignore_errors=True)
        self._workdir = None

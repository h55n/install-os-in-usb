"""The log file a user attaches to a bug or hardware report.

The window's log disappears when the program closes, so the **Salva
registro…** button writes it to a file with a short header in front: exactly
what a report needs and what people forget to include.

What goes in, on purpose: program version, operating system, Python and QEMU
versions, the selected mode and its requirements, the ISO path and the target
device.  Nothing else about the machine, and the user's home directory is
written as ``~`` wherever it appears.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime

from install_os_in_usb.backends.base import Requirement
from install_os_in_usb.core import proc

_TIMEOUT_S = 10


def default_log_name(now: datetime | None = None) -> str:
    """``install-os-in-usb-2026-12-12-1430.log``."""
    moment = now or datetime.now()
    return f"install-os-in-usb-{moment:%Y-%m-%d-%H%M}.log"


def qemu_version(qemu: str | None) -> str:
    """First line of ``qemu --version``, or a note saying why there is none."""
    if not qemu:
        return "non trovato"
    try:
        result = subprocess.run(
            [qemu, "--version"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
            check=False,
            creationflags=proc.no_window_flags(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"non leggibile ({exc})"
    lines = (result.stdout or "").strip().splitlines()
    return lines[0] if lines else "non leggibile"


def _hide_home(text: str, home: str | None = None) -> str:
    """Replace the user's home directory with ``~``."""
    home = os.path.expanduser("~") if home is None else home
    if not home or home in ("~", "/", "\\"):
        return text
    # Qt hands out Windows paths with forward slashes, the system with
    # backslashes: hide both spellings.
    for spelling in dict.fromkeys((home, home.replace("\\", "/"))):
        text = text.replace(spelling, "~")
    return text


@dataclass(frozen=True)
class ReportContext:
    """Everything the header says, gathered by the window."""

    version: str
    mode: str
    requirements: tuple[Requirement, ...] = ()
    iso_path: str = ""
    device: str = ""
    qemu: str = ""
    system: str = field(default_factory=platform.platform)
    python: str = field(default_factory=lambda: sys.version.split()[0])
    home: str = field(default_factory=lambda: os.path.expanduser("~"))


def build_report(log_text: str, context: ReportContext) -> str:
    """The saved file: a header, a separator, then the log as shown."""
    lines = [
        "Install OS in USB — registro",
        f"Versione: {context.version}",
        f"Sistema operativo: {context.system}",
        f"Python: {context.python}",
        f"QEMU: {context.qemu or 'non controllato'}",
        f"Modalità: {context.mode}",
        f"ISO: {context.iso_path or '(nessuna)'}",
        f"Disco: {context.device or '(nessuno)'}",
        "Requisiti:",
    ]
    requirement_lines = [
        f"  {'✔' if r.found else '✘'} {r.name}: {r.detail}"
        + (" (facoltativo)" if r.optional else "")
        for r in context.requirements
    ]
    lines += requirement_lines or ["  (nessuno)"]
    lines += ["", "=" * 60, ""]
    return _hide_home("\n".join(lines) + log_text.rstrip("\n") + "\n", context.home)


def save_report(path: str, text: str) -> None:
    """Write the report as UTF-8; ``OSError`` goes to the caller to show."""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)

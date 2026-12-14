"""Tests for the saved log (#4)."""

from __future__ import annotations

import subprocess
from datetime import datetime

from install_os_in_usb import __version__
from install_os_in_usb.backends.base import Requirement
from install_os_in_usb.core import report

REQUIREMENTS = [
    Requirement(name="QEMU", found=True, detail="/usr/bin/qemu-system-x86_64"),
    Requirement(name="TPM 2.0 (swtpm)", found=False, detail="non trovato", optional=True),
]


def make_report(**overrides) -> str:
    options = {
        "version": __version__,
        "mode": "Macchina virtuale (qualsiasi ISO)",
        "requirements": REQUIREMENTS,
        "iso_path": "/home/mario/iso/debian.iso",
        "device": "/dev/sdz",
        "qemu": "QEMU emulator version 9.2.0",
        "system": "Linux-6.12-x86_64",
        "python": "3.12.8",
        "home": "/home/mario",
    }
    options.update(overrides)
    options["requirements"] = tuple(options["requirements"])
    return report.build_report(
        "Rilevati 1 dischi USB.\nAvvio…\n", report.ReportContext(**options)
    )


def test_the_header_has_what_a_report_needs():
    text = make_report()
    assert f"Versione: {__version__}" in text
    assert "Sistema operativo: Linux-6.12-x86_64" in text
    assert "Python: 3.12.8" in text
    assert "QEMU: QEMU emulator version 9.2.0" in text
    assert "Modalità: Macchina virtuale" in text
    assert "Disco: /dev/sdz" in text
    assert "✔ QEMU: /usr/bin/qemu-system-x86_64" in text
    assert "✘ TPM 2.0 (swtpm): non trovato (facoltativo)" in text


def test_the_log_follows_the_header():
    text = make_report()
    header, log = text.split("=" * 60, 1)
    assert "Versione" in header
    assert log.strip() == "Rilevati 1 dischi USB.\nAvvio…"


def test_the_home_directory_is_not_written():
    text = make_report()
    assert "/home/mario" not in text
    assert "ISO: ~/iso/debian.iso" in text


def test_missing_values_are_said_rather_than_left_blank():
    text = make_report(iso_path="", device="", requirements=[])
    assert "ISO: (nessuna)" in text
    assert "Disco: (nessuno)" in text
    assert "(nessuno)" in text.split("Requisiti:", 1)[1]


def test_default_log_name_carries_date_and_time():
    name = report.default_log_name(datetime(2026, 12, 12, 14, 30))
    assert name == "install-os-in-usb-2026-12-12-1430.log"


def test_save_report_writes_utf8(tmp_path):
    path = tmp_path / "registro.log"
    report.save_report(str(path), make_report())
    assert f"Versione: {__version__}" in path.read_text(encoding="utf-8")
    assert "✔" in path.read_text(encoding="utf-8")


def test_qemu_version_reads_the_first_line(monkeypatch):
    monkeypatch.setattr(
        report.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout="QEMU emulator version 9.2.0\nCopyright (c) 2003-2024\n", stderr=""
        ),
    )
    assert report.qemu_version("/usr/bin/qemu-system-x86_64") == "QEMU emulator version 9.2.0"


def test_qemu_version_without_qemu():
    assert report.qemu_version(None) == "non trovato"


def test_qemu_version_survives_a_broken_binary(monkeypatch):
    def broken(cmd, **kwargs):
        raise OSError("exec format error")

    monkeypatch.setattr(report.subprocess, "run", broken)
    assert "non leggibile" in report.qemu_version("/usr/bin/qemu-system-x86_64")


def test_a_windows_home_is_hidden_in_both_spellings():
    text = make_report(
        iso_path="C:/Users/Mario/Downloads/win11.iso",
        device=r"\\.\PhysicalDrive2",
        home=r"C:\Users\Mario",
    )
    assert "Mario" not in text
    assert "ISO: ~/Downloads/win11.iso" in text

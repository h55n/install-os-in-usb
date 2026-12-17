"""Shared test configuration.

Every test runs without a real disk, without root and without network access.
Qt is forced onto the offscreen platform so the GUI tests work on headless CI.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def interface_language(monkeypatch):
    """Every test sees the messages in the language the program ships with.

    The tests assert on what users read; a developer whose
    INSTALL_OS_IN_USB_LANGUAGE is set must not change that.  Installed
    before each test rather than restored after it: by then a test may have
    replaced ``os.stat`` or the file system with a fake.
    """
    from install_os_in_usb.core import i18n

    monkeypatch.delenv(i18n.LANGUAGE_VARIABLE, raising=False)
    i18n.install(i18n.DEFAULT_LANGUAGE)


@pytest.fixture(scope="session")
def qapp():
    """A single QApplication for the whole test session."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def fake_iso(tmp_path):
    """A file that merely exists, so path validation passes."""
    iso = tmp_path / "test.iso"
    iso.write_bytes(b"\x00" * 1024)
    return str(iso)

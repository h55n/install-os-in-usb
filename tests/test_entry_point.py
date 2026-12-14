"""Tests for the command line options and the self-test the package builds run.

``--version`` and ``--self-test`` are what the AppImage, ``.deb`` and Windows
build workflows call on the finished package, so their output and exit codes
are a contract.
"""

from __future__ import annotations

import importlib.util

import pytest

from install_os_in_usb import __main__ as entry
from install_os_in_usb import __version__, resources, selftest

# The Linux suite also runs where PySide6 is not installed (see CONTRIBUTING);
# the tests that build Qt objects need it.
needs_qt = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="PySide6 non installato",
)


def test_version_prints_the_package_version(capsys):
    assert entry.main(["install-os-in-usb", "--version"]) == 0
    assert capsys.readouterr().out.strip() == f"install-os-in-usb {__version__}"


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_help_names_every_option(capsys, flag):
    assert entry.main(["install-os-in-usb", flag]) == 0
    out = capsys.readouterr().out
    for option in ("--version", "--self-test", "--help"):
        assert option in out


@needs_qt
def test_no_option_opens_the_window(monkeypatch):
    seen = []
    from install_os_in_usb.gui import app as gui_app

    monkeypatch.setattr(gui_app, "run", lambda argv: seen.append(argv) or 7)
    assert entry.main(["install-os-in-usb", "-platform", "offscreen"]) == 7
    # Qt's own options reach Qt untouched.
    assert seen == [["install-os-in-usb", "-platform", "offscreen"]]


def test_self_test_option_runs_the_self_test(monkeypatch):
    monkeypatch.setattr(selftest, "run_self_test", lambda: 3)
    assert entry.main(["install-os-in-usb", "--self-test"]) == 3


def test_every_module_of_the_package_is_in_the_self_test_list():
    # A module added later but forgotten here would not be checked in builds.
    from pathlib import Path

    package = Path(selftest.__file__).parent
    on_disk = {
        "install_os_in_usb." + ".".join(path.relative_to(package).with_suffix("").parts)
        for path in package.rglob("*.py")
        if path.name not in ("__init__.py", "__main__.py", "selftest.py")
    }
    on_disk |= {"install_os_in_usb", "install_os_in_usb.resources"}
    assert on_disk == set(selftest.MODULES)


@pytest.fixture
def no_hardware(monkeypatch):
    from install_os_in_usb.core import disks, privileges

    monkeypatch.setattr(disks, "list_removable_disks", list)
    monkeypatch.setattr(privileges, "privilege_hint", lambda: "")


@needs_qt
def test_self_test_passes_and_says_ok(qapp, no_hardware, capsys):
    assert selftest.run_self_test() == 0
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "OK"
    assert __version__ in out


def test_self_test_reports_a_broken_module_and_fails(capsys, monkeypatch):
    # The module check comes first, so this fails before Qt is ever loaded.
    monkeypatch.setattr(selftest, "MODULES", ("install_os_in_usb.does_not_exist",))
    assert selftest.run_self_test() == 1
    out = capsys.readouterr().out
    assert "does_not_exist" in out
    assert "FALLITO" in out


def test_the_icon_ships_with_the_package():
    assert resources.read_bytes(resources.ICON_PNG).startswith(b"\x89PNG\r\n\x1a\n")
    assert resources.read_bytes(resources.ICON_ICO)[:4] == b"\x00\x00\x01\x00"
    assert b"<svg" in resources.read_bytes(resources.ICON_SVG)


@needs_qt
def test_the_window_icon_loads(qapp):
    from install_os_in_usb.gui import app as gui_app

    icon = gui_app.application_icon()
    assert not icon.isNull()
    assert icon.availableSizes()[0].width() == 256

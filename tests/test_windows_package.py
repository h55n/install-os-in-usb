"""Tests for the pieces of the Windows package that have to agree by name.

The running program and its installer meet through a named mutex: the frozen
launcher creates it, ``installer.iss`` tells Setup to look for it, and the
package workflow waits for it before it tries an upgrade over a running copy.
A typo in any of the three would not break a build, only the protection, so
the name is compared here.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = ROOT / "packaging" / "windows"


def load_launcher():
    spec = importlib.util.spec_from_file_location("windows_launcher", WINDOWS / "launcher.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launcher = load_launcher()


def test_setup_looks_for_the_mutex_the_program_creates():
    script = (WINDOWS / "installer.iss").read_text(encoding="utf-8-sig")
    defined = re.search(r'^#define AppMutexName "([^"]+)"$', script, re.MULTILINE)
    assert defined is not None
    assert defined.group(1) == launcher.RUNNING_MUTEX
    # Both the session's name and the machine-wide one, as the launcher creates.
    assert re.search(
        r"^AppMutex=\{#AppMutexName\},Global\\\{#AppMutexName\}$", script, re.MULTILINE
    )


def test_the_workflow_waits_for_that_same_mutex():
    workflow = (ROOT / ".github" / "workflows" / "package-windows.yml").read_text(encoding="utf-8")
    assert f"'Global\\{launcher.RUNNING_MUTEX}'" in workflow


def test_the_launcher_creates_nothing_outside_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(launcher, "_handles", [])
    launcher.announce_running()
    assert launcher._handles == []


@pytest.mark.skipif(sys.platform != "win32", reason="only on Windows")
def test_the_launcher_creates_both_mutexes(monkeypatch):
    import ctypes

    monkeypatch.setattr(launcher, "_handles", [])
    launcher.announce_running()
    assert len(launcher._handles) == 2
    assert all(launcher._handles)

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenMutexW.restype = ctypes.c_void_p
    kernel32.OpenMutexW.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    synchronize = 0x00100000  # the access right Setup asks for
    try:
        for name in (launcher.RUNNING_MUTEX, "Global\\" + launcher.RUNNING_MUTEX):
            found = kernel32.OpenMutexW(synchronize, 0, name)
            assert found, f"{name} does not exist"
            kernel32.CloseHandle(found)
    finally:
        # Not left behind for the rest of the test session.
        for handle in launcher._handles:
            kernel32.CloseHandle(handle)

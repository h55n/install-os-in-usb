"""Tests for the mode-to-engine registry.

The interface asks the registry which engine serves the mode the user picked,
so these pin the contract the window relies on.
"""

from __future__ import annotations

import pytest

from install_os_in_usb.backends import linux_offline, registry, vm, windows_offline
from install_os_in_usb.backends.base import BackendError, InstallMode


def test_vm_mode_gets_the_qemu_engine():
    assert isinstance(registry.backend_for(InstallMode.VM), vm.VmBackend)


def test_offline_linux_mode_gets_the_offline_engine():
    backend = registry.backend_for(InstallMode.LINUX_OFFLINE)
    assert isinstance(backend, linux_offline.LinuxOfflineBackend)


def test_each_call_returns_a_fresh_backend():
    # A backend carries per-run state (mounts, work directory, cancel flag),
    # so two installations must never share one.
    assert registry.backend_for(InstallMode.VM) is not registry.backend_for(InstallMode.VM)


def test_offline_windows_mode_gets_its_engine():
    # v0.3: the last mode without an engine now has one.
    backend = registry.backend_for(InstallMode.WINDOWS_OFFLINE)
    assert isinstance(backend, windows_offline.WindowsOfflineBackend)
    assert registry.is_available(InstallMode.WINDOWS_OFFLINE) is True


@pytest.fixture
def unwritten_mode(monkeypatch):
    """Pretend the Windows engine does not exist yet, as before v0.3."""
    engines = dict(registry._ENGINES)
    engines[InstallMode.WINDOWS_OFFLINE] = None
    monkeypatch.setattr(registry, "_ENGINES", engines)
    monkeypatch.setattr(
        registry,
        "_NOT_READY",
        {InstallMode.WINDOWS_OFFLINE: "Non ancora pronta: usa «Macchina virtuale»."},
    )
    return InstallMode.WINDOWS_OFFLINE


def test_an_unwritten_mode_says_what_to_do_instead(unwritten_mode):
    assert registry.is_available(unwritten_mode) is False
    with pytest.raises(BackendError) as excinfo:
        registry.backend_for(unwritten_mode)
    # The message has to tell the user what to do instead, not just say no.
    assert "Macchina virtuale" in str(excinfo.value)


def test_an_unwritten_mode_without_a_message_still_answers_politely(unwritten_mode, monkeypatch):
    monkeypatch.setattr(registry, "_NOT_READY", {})
    with pytest.raises(BackendError, match="non è ancora disponibile"):
        registry.backend_for(unwritten_mode)


def test_available_modes_lists_only_the_modes_with_an_engine(unwritten_mode):
    modes = registry.available_modes()
    assert InstallMode.VM in modes
    assert InstallMode.LINUX_OFFLINE in modes
    assert unwritten_mode not in modes


def test_every_mode_has_an_engine_as_of_v0_3():
    assert registry.available_modes() == list(InstallMode)


def test_every_mode_is_accounted_for():
    # A new InstallMode without a registry entry would make backend_for raise
    # a KeyError-flavoured message instead of a user-facing one.
    for mode in InstallMode:
        assert mode in registry._ENGINES


def test_requirements_follow_the_mode():
    vm_names = {r.name for r in registry.check_requirements(InstallMode.VM)}
    offline_names = {r.name for r in registry.check_requirements(InstallMode.LINUX_OFFLINE)}
    assert "QEMU" in vm_names
    assert "QEMU" not in offline_names
    assert "unsquashfs" in offline_names


def test_an_unwritten_mode_has_no_requirements_to_report(unwritten_mode):
    # The interface asks before the user commits to anything, so this answers
    # rather than raising.
    assert registry.check_requirements(unwritten_mode) == []
    assert registry.missing_requirements(unwritten_mode) == []


def test_offline_windows_requirements_name_its_tools():
    names = {r.name for r in registry.check_requirements(InstallMode.WINDOWS_OFFLINE)}
    assert {"Windows", "diskpart", "dism", "bcdboot"} <= names


def test_missing_requirements_leaves_out_the_optional_ones(monkeypatch):
    optional = [r for r in registry.check_requirements(InstallMode.VM) if r.optional]
    assert optional, "VM mode should report at least one optional requirement"
    missing = registry.missing_requirements(InstallMode.VM)
    assert all(not r.optional for r in missing)


@pytest.mark.parametrize(
    ("system", "elevated", "mode", "expected"),
    [
        ("Linux", True, InstallMode.LINUX_OFFLINE, ""),
        ("Linux", False, InstallMode.LINUX_OFFLINE, "root"),
        ("Windows", True, InstallMode.LINUX_OFFLINE, "solo da Linux"),
        ("Windows", True, InstallMode.WINDOWS_OFFLINE, ""),
        ("Windows", False, InstallMode.WINDOWS_OFFLINE, "amministratore"),
        ("Linux", True, InstallMode.WINDOWS_OFFLINE, "solo da Windows"),
        ("Linux", False, InstallMode.VM, ""),
    ],
)
def test_host_problem_names_what_stops_a_mode(monkeypatch, system, elevated, mode, expected):
    for module in (linux_offline, windows_offline):
        monkeypatch.setattr(module.platform, "system", lambda: system)
        monkeypatch.setattr(module.privileges, "is_elevated", lambda: elevated)
    problem = registry.host_problem(mode)
    if expected:
        assert expected in problem
    else:
        assert problem == ""

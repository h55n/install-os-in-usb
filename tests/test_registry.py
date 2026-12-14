"""Tests for the mode-to-engine registry.

The interface asks the registry which engine serves the mode the user picked,
so these pin the contract the window relies on.
"""

from __future__ import annotations

import pytest

from install_os_in_usb.backends import linux_offline, registry, vm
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


def test_an_unwritten_mode_says_which_version_brings_it():
    assert registry.is_available(InstallMode.WINDOWS_OFFLINE) is False
    with pytest.raises(BackendError) as excinfo:
        registry.backend_for(InstallMode.WINDOWS_OFFLINE)
    message = str(excinfo.value)
    assert "v0.3" in message
    # The message has to tell the user what to do instead, not just say no.
    assert "Macchina virtuale" in message


def test_available_modes_lists_only_the_modes_with_an_engine():
    modes = registry.available_modes()
    assert InstallMode.VM in modes
    assert InstallMode.LINUX_OFFLINE in modes
    assert InstallMode.WINDOWS_OFFLINE not in modes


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


def test_an_unwritten_mode_has_no_requirements_to_report():
    # The interface asks before the user commits to anything, so this answers
    # rather than raising.
    assert registry.check_requirements(InstallMode.WINDOWS_OFFLINE) == []
    assert registry.missing_requirements(InstallMode.WINDOWS_OFFLINE) == []


def test_missing_requirements_leaves_out_the_optional_ones(monkeypatch):
    optional = [r for r in registry.check_requirements(InstallMode.VM) if r.optional]
    assert optional, "VM mode should report at least one optional requirement"
    missing = registry.missing_requirements(InstallMode.VM)
    assert all(not r.optional for r in missing)

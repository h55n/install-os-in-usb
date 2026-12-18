"""Which engine serves which installation mode.

The interface must not know how many backends exist, nor import them one by
one: it asks here for the engine and the requirements of the mode the user
picked.  A new backend is one entry below, not a change to ``gui/app.py``.

Modes with no engine yet are listed as well, with ``None``, so that
:func:`is_available` can answer honestly instead of raising.
"""

from __future__ import annotations

from collections.abc import Callable

from install_os_in_usb.backends import linux_offline, vm, windows_offline
from install_os_in_usb.backends.base import BackendError, InstallMode, Requirement
from install_os_in_usb.core.i18n import translate

# mode -> (backend factory, requirements function).  ``None`` means the engine
# for that mode has not been written yet.
_ENGINES: dict[InstallMode, tuple[Callable[[], object], Callable[[], list[Requirement]]] | None] = {
    InstallMode.VM: (vm.VmBackend, vm.check_requirements),
    InstallMode.LINUX_OFFLINE: (
        linux_offline.LinuxOfflineBackend,
        linux_offline.check_requirements,
    ),
    InstallMode.WINDOWS_OFFLINE: (
        windows_offline.WindowsOfflineBackend,
        windows_offline.check_requirements,
    ),
}

# Shown when a mode has no engine, so the message names the mode the user
# picked rather than talking about "this mode".  Every mode has one as of
# v0.3; the mechanism stays for the next.
_NOT_READY: dict[InstallMode, str] = {}


def is_available(mode: InstallMode) -> bool:
    """True when an engine exists for ``mode``."""
    return _ENGINES.get(mode) is not None


def available_modes() -> list[InstallMode]:
    """Every mode that has an engine, in declaration order."""
    return [mode for mode, engine in _ENGINES.items() if engine is not None]


def backend_for(mode: InstallMode) -> object:
    """Return a fresh backend for ``mode``.

    Raises :class:`BackendError` with a user-facing message when the engine
    for that mode has not been written yet.
    """
    engine = _ENGINES.get(mode)
    if engine is None:
        raise BackendError(
            _NOT_READY.get(mode) or translate("registry", "This mode is not available yet.")
        )
    factory, _ = engine
    return factory()


# Modes that only run on one kind of host, or only with administrator
# rights, say so here; the others have nothing to check up front.
_HOST_CHECKS: dict[InstallMode, Callable[[], str]] = {
    InstallMode.LINUX_OFFLINE: linux_offline.host_problem,
    InstallMode.WINDOWS_OFFLINE: windows_offline.host_problem,
}


def host_problem(mode: InstallMode) -> str:
    """Why this machine cannot run ``mode``, or an empty string."""
    check = _HOST_CHECKS.get(mode)
    return check() if check else ""


def check_requirements(mode: InstallMode) -> list[Requirement]:
    """Report the external dependencies of ``mode``'s engine.

    An unimplemented mode has no dependencies to report, so the list is empty
    rather than an error: the interface asks this before the user commits to
    anything.
    """
    engine = _ENGINES.get(mode)
    if engine is None:
        return []
    _, requirements = engine
    return requirements()


def missing_requirements(mode: InstallMode) -> list[Requirement]:
    """Only the mandatory requirements of ``mode`` that are not satisfied."""
    return [r for r in check_requirements(mode) if not r.found and not r.optional]

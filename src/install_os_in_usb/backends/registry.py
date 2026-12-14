"""Which engine serves which installation mode.

The interface must not know how many backends exist, nor import them one by
one: it asks here for the engine and the requirements of the mode the user
picked.  Adding v0.3's Windows backend means adding one entry below, not
touching ``gui/app.py``.

Modes with no engine yet are listed as well, with ``None``, so that
:func:`is_available` can answer honestly instead of raising.
"""

from __future__ import annotations

from collections.abc import Callable

from install_os_in_usb.backends import linux_offline, vm
from install_os_in_usb.backends.base import BackendError, InstallMode, Requirement

# mode -> (backend factory, requirements function).  ``None`` means the engine
# for that mode has not been written yet.
_ENGINES: dict[InstallMode, tuple[Callable[[], object], Callable[[], list[Requirement]]] | None] = {
    InstallMode.VM: (vm.VmBackend, vm.check_requirements),
    InstallMode.LINUX_OFFLINE: (
        linux_offline.LinuxOfflineBackend,
        linux_offline.check_requirements,
    ),
    InstallMode.WINDOWS_OFFLINE: None,
}

# Shown when a mode has no engine, so the message names the mode the user
# picked rather than talking about "this mode".
_NOT_READY = {
    InstallMode.WINDOWS_OFFLINE: (
        "La modalità offline per Windows non è ancora pronta: arriva con la v0.3. "
        "Per installare Windows usa «Macchina virtuale»."
    ),
}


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
            _NOT_READY.get(mode, "Questa modalità non è ancora disponibile.")
        )
    factory, _ = engine
    return factory()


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

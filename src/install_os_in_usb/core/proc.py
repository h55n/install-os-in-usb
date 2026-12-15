"""Start console programs without a console window on Windows.

The Windows build is a windowed executable with no console of its own, so
Windows gives every console program it starts (PowerShell, diskpart, DISM,
bcdboot, QEMU) a new console window, which flashes black over the interface
for as long as that program runs.  ``CREATE_NO_WINDOW`` starts them with a
console that has no window instead.

Nothing is lost: every caller reads the output through pipes (or throws it
away), none relies on a console to show it.  The flag only concerns the
console, so QEMU still opens its display window, and ``terminate()``/``kill()``
work on the process exactly as before.

It reaches only the program started directly.  One that program starts in
turn shares its windowless console, but not one Windows starts elevated on
its behalf: QEMU launched through the ``Start-Process -Verb RunAs`` wrapper
(see ``core/privileges.py``) by an unelevated run still gets a console.  The
packaged build always runs elevated and never uses that wrapper.

Every ``subprocess`` call in the package passes
``creationflags=no_window_flags()``, the Linux-only ones included, so that all
calls look the same; ``tests/test_proc.py`` fails on a call that does not.
"""

from __future__ import annotations

import subprocess


def no_window_flags() -> int:
    """The ``creationflags`` that keep a child process from opening a console window.

    ``CREATE_NO_WINDOW`` on Windows and 0 elsewhere, where ``subprocess``
    rejects any other value.  Read at call time, without asking ``platform``:
    on Windows ``platform.system()`` may itself start ``cmd /c ver`` the first
    time it runs.
    """
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)

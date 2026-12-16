"""The script PyInstaller freezes into ``install-os-in-usb.exe``.

It only hands over to the package's entry point, so the frozen program takes
the same options as the ``install-os-in-usb`` command (``--version``,
``--self-test``, ...).  It lives outside the package so PyInstaller freezes the
installed copy of the package, not a ``__main__`` module run as a script.

One thing it does first, because only the installed Windows program needs it:
it creates the named mutex ``installer.iss`` gives Inno Setup as ``AppMutex``.
Setup and the uninstaller look for that name and, while it exists, ask for the
program to be closed instead of replacing or deleting its files.
"""

import contextlib
import sys

from install_os_in_usb.__main__ import main

# The name installer.iss has as AppMutexName; tests/test_windows_package.py
# fails when the two differ.
RUNNING_MUTEX = "InstallOsInUsb-5AAC8154-F946-467E-842C-EE9489D65EEB"

# Never closed: Windows destroys a mutex with its last handle, and it has to
# outlive everything else the process does.
_handles = []


def announce_running():
    """Create the mutexes that tell Setup this program is running.

    Two names, as Inno Setup's documentation asks: the plain one belongs to
    the user's session, the ``Global\\`` one is seen from every session of the
    machine, so an administrator who is logged in next to the one running the
    program is stopped as well.  A failure here must never keep the program
    from starting, so it is ignored: the worst case is the behaviour without
    a mutex.
    """
    if sys.platform != "win32":
        return
    with contextlib.suppress(Exception):
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        for name in (RUNNING_MUTEX, "Global\\" + RUNNING_MUTEX):
            _handles.append(kernel32.CreateMutexW(None, 0, name))


if __name__ == "__main__":
    announce_running()
    sys.exit(main())

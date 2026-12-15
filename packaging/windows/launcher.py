"""The script PyInstaller freezes into ``install-os-in-usb.exe``.

It only hands over to the package's entry point, so the frozen program takes
the same options as the ``install-os-in-usb`` command (``--version``,
``--self-test``, ...).  It lives outside the package so PyInstaller freezes the
installed copy of the package, not a ``__main__`` module run as a script.
"""

import sys

from install_os_in_usb.__main__ import main

if __name__ == "__main__":
    sys.exit(main())

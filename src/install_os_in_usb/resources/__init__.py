"""Files shipped inside the package: the application icon and the translations.

They are read through :mod:`importlib.resources`, never through ``__file__``,
so they load the same way from a source checkout, an installed wheel, a frozen
Windows build or an AppImage.

``icon.svg`` is the source; ``icon-256.png`` and ``icon.ico`` are rendered from
it by ``packaging/render_icons.py`` and committed, so no build step needs Qt's
SVG support.  ``translations/<lang>.ts`` are the interface catalogs, read by
:mod:`install_os_in_usb.core.i18n`.
"""

from __future__ import annotations

from importlib import resources

# The reverse-DNS id the desktop entry, the AppStream metadata and the
# installed icon are named after (dashes are not allowed in AppStream ids).
APP_ID = "io.github.hackinglabs_stack.InstallOsInUsb"

ICON_SVG = "icon.svg"
ICON_PNG = "icon-256.png"
ICON_ICO = "icon.ico"


def read_bytes(name: str) -> bytes:
    """The contents of one resource file shipped with the package."""
    return resources.files(__name__).joinpath(name).read_bytes()

"""Render the application icon from its SVG source.

Run it after changing ``src/install_os_in_usb/resources/icon.svg``:

    python packaging/render_icons.py

It writes ``icon-256.png`` (the window icon and the Linux desktop icon) and
``icon.ico`` (the Windows executable and installer icon) next to the SVG.  The
ICO holds PNG-compressed images at the sizes Windows asks for, which every
Windows version since Vista reads.  Only PySide6 is needed.
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

RESOURCES = Path(__file__).resolve().parent.parent / "src" / "install_os_in_usb" / "resources"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
# The ICO directory stores sizes in one byte; 0 stands for this size.
ICO_LARGEST = 256


def render_png(svg: Path, size: int) -> bytes:
    """The SVG rendered as a square PNG of ``size`` pixels."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(str(svg))
    if not renderer.isValid():
        raise SystemExit(f"{svg} is not a valid SVG")
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data.data())


def build_ico(images: dict[int, bytes]) -> bytes:
    """An ICO file whose entries are the given PNG images, smallest first."""
    sizes = sorted(images)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = len(header) + 16 * len(sizes)
    entries = b""
    payload = b""
    for size in sizes:
        png = images[size]
        dim = 0 if size >= ICO_LARGEST else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset)
        payload += png
        offset += len(png)
    return header + entries + payload


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    svg = RESOURCES / "icon.svg"
    images = {size: render_png(svg, size) for size in ICO_SIZES}
    (RESOURCES / "icon-256.png").write_bytes(images[256])
    (RESOURCES / "icon.ico").write_bytes(build_ico(images))
    print(f"wrote {RESOURCES / 'icon-256.png'} and {RESOURCES / 'icon.ico'}")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

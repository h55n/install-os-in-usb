# Third-party components in the packaged builds

Install OS in USB is free software under the **GNU General Public License,
version 3 or later** (see [`LICENSE`](LICENSE)).

One component travels in **everything**, however you install it: the Unicode
CLDR time zone data, which is a source file of this project.

The rest is bundled only by the **AppImage** and the **Windows installer and
portable zip**. Running from source, from pip or from the Debian package pulls
none of it in: the `.deb` depends on Debian's own Qt and PySide6 packages, and
pip resolves PySide6 from PyPI. This notice and the licence texts travel with
every package regardless.

| Component | Version | Licence | Source |
| --- | --- | --- | --- |
| PySide6-Essentials (Qt for Python) | see `requirements.txt` in `packaging/` | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | https://pypi.org/project/PySide6-Essentials/ |
| shiboken6 | see `requirements.txt` in `packaging/` | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | https://pypi.org/project/shiboken6/ |
| Qt 6 libraries (shipped inside PySide6-Essentials) | as bundled by PySide6 | LGPL-3.0 | https://download.qt.io/official_releases/qt/ |
| CPython (AppImage only) | see `packaging/linux/appimage/build-appimage.sh` | PSF-2.0 | https://github.com/astral-sh/python-build-standalone |
| Unicode CLDR time zone data (**every** build) | release-49, in `backends/windows_zones.py` | Unicode-3.0 | https://github.com/unicode-org/cldr |

We take **PySide6-Essentials** rather than the `PySide6` meta-package on
purpose: it leaves out QtWebEngine, and with it Chromium and ffmpeg.

The LGPL-3.0 and GPL-3.0 arms of the Qt/PySide6 licence are both compatible
with GPL-3.0-or-later, and PSF-2.0 and Unicode-3.0 are as well, so the packages
as a whole are distributable under the GPLv3.

## The time zone table

`src/install_os_in_usb/backends/windows_zones.py` is generated from Unicode
CLDR by `packaging/update_windows_zones.py` and is not edited by hand. It is
data, not code: 594 IANA time zone names and the Windows zone each belongs to,
which is what lets the offline Windows mode write a correct answer file. Being
in `src/`, it is in every build of this program, including the Debian package
and the pip wheel.

Unicode License v3 asks that "this copyright and permission notice appear with
all copies of the Data Files… or… in associated Documentation". The full
notice is in [`licenses/Unicode-3.0.txt`](licenses/Unicode-3.0.txt) and in the
docstring at the top of the module itself.

## Replacing the Qt libraries yourself

The LGPLv3 gives you the right to run this program with your own build of the
Qt libraries. Both packages are built so that you can, and here is how.

**Windows.** The build is *onedir*, not onefile: `Qt6*.dll` and the PySide6
`.pyd` files sit next to `install-os-in-usb.exe` in the `_internal` folder as
ordinary, separate files. Replace them and start the program again.

**AppImage.** Extract it, replace the libraries, repack it:

```sh
./install-os-in-usb-<version>-x86_64.AppImage --appimage-extract
# replace what you want under squashfs-root/usr/python/lib/python3.*/
#   site-packages/PySide6/Qt/lib/
packaging/linux/appimage/build-appimage.sh      # repacks with the pinned appimagetool
```

The script that builds the AppImage, including the exact pinned versions and
checksums of everything it fetches, is in this repository under
`packaging/linux/appimage/`.

## Licence texts

- GPL-3.0: [`LICENSE`](LICENSE) in this repository, and `/usr/share/common-licenses/GPL-3` on Debian and Ubuntu.
- LGPL-3.0: https://www.gnu.org/licenses/lgpl-3.0.txt — and `/usr/share/common-licenses/LGPL-3` on Debian and Ubuntu.
- PSF-2.0: https://docs.python.org/3/license.html
- Unicode-3.0: [`licenses/Unicode-3.0.txt`](licenses/Unicode-3.0.txt), and https://www.unicode.org/license.txt

The AppImage carries these texts under `usr/share/doc/install-os-in-usb/`; the
Windows installer and the portable zip carry them next to the program; the
Debian package carries the Unicode notice in its `copyright` file.

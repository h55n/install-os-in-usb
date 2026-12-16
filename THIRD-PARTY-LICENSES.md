# Third-party components in the program and in the packaged builds

Install OS in USB is free software under the **GNU General Public License,
version 3 or later** (see [`LICENSE`](LICENSE)).

## In every copy of the program

One thing that is not the project's own is part of the program itself, so it
is in every form the program is distributed in: the source, the pip package,
the Debian, Fedora and Arch Linux packages, the AppImage and the Windows
package.

| Component | Version | Licence | Source |
| --- | --- | --- | --- |
| Unicode CLDR time zone data (`windowsZones.xml`, `bcp47/timezone.xml`), as the table in `src/install_os_in_usb/backends/windows_zones.py` | the release named at the top of that file | Unicode-3.0 | https://github.com/unicode-org/cldr |
| IANA tz database (zone names and links), in the same table | the release named at the top of that file | public domain | https://www.iana.org/time-zones |

The Unicode License v3 asks for its copyright and permission notice to appear
with the data or in the documentation. It is in both places: the generated
file carries the whole notice at its top, and the text is in
[`licenses/Unicode-3.0.txt`](licenses/Unicode-3.0.txt). The licence is
permissive and compatible with the GPLv3.

## In the AppImage, the Debian package and the Windows package

Running the program from source, from pip, or from the Fedora or Arch Linux
package pulls nothing of the following in: pip resolves PySide6 from PyPI, and
the Fedora and Arch packages depend on their distribution's own PySide6. The
**AppImage**, the **Debian package** and the **Windows installer and portable
zip** are different — they carry a copy of some of these components inside
them, so this notice and the licence texts travel with those packages. The
Debian package carries PySide6-Essentials, shiboken6 and the Qt libraries only,
from the same pinned wheels as the AppImage, in `/usr/lib/install-os-in-usb`
(Debian 12 and Ubuntu 24.04 LTS have no PySide6 of their own); its copyright
file names them, and the LGPL text is Debian's own
`/usr/share/common-licenses/LGPL-3`.

| Component | Version | Licence | Source |
| --- | --- | --- | --- |
| PySide6-Essentials (Qt for Python) | see `requirements.txt` in `packaging/` | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | https://pypi.org/project/PySide6-Essentials/ |
| shiboken6 | see `requirements.txt` in `packaging/` | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | https://pypi.org/project/shiboken6/ |
| Qt 6 libraries (shipped inside PySide6-Essentials) | as bundled by PySide6 | LGPL-3.0 | https://download.qt.io/official_releases/qt/ |
| CPython, in the AppImage | see `packaging/linux/appimage/build-appimage.sh` | PSF-2.0 | https://github.com/astral-sh/python-build-standalone |
| OpenSSL, SQLite, libffi, ncurses, libedit, bzip2, liblzma, zlib, expat, mpdecimal, libuuid and Berkeley DB, linked into that CPython | as built by python-build-standalone | Apache-2.0, MIT and X11, BSD-style, zlib, Sleepycat, public domain | one `LICENSE.<library>.txt` each, inside the AppImage |
| CPython, in the Windows package (`python3*.dll`, the standard library, the extension modules) | the `python-version` in `.github/workflows/package-windows.yml` | PSF-2.0 | https://www.python.org/downloads/source/ |
| OpenSSL, libffi, bzip2 and the Microsoft C runtime, which CPython's Windows build includes | as shipped with that Python | Apache-2.0, MIT, the bzip2 licence, Microsoft's terms for its redistributable code | named in CPython's `LICENSE.txt` |
| PyInstaller bootloader and run-time hooks, inside the Windows executable | see `packaging/windows/requirements.txt` | GPL-2.0-or-later with the bootloader exception; Apache-2.0 for the hooks | https://github.com/pyinstaller/pyinstaller |

We take **PySide6-Essentials** rather than the `PySide6` meta-package on
purpose: it leaves out QtWebEngine, and with it Chromium and ffmpeg.

The LGPL-3.0 and GPL-3.0 arms of the Qt/PySide6 licence are both compatible
with GPL-3.0-or-later, and PSF-2.0 is as well, so the packages as a whole are
distributable under the GPLv3. The libraries inside the two builds of CPython
are under licences the GPLv3 accepts too, and PyInstaller's bootloader
exception lets it be distributed inside a program under any licence.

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
git clone https://github.com/hackinglabs-stack/install-os-in-usb
install-os-in-usb/packaging/linux/appimage/build-appimage.sh --repack squashfs-root
```

`--repack` packs the folder exactly as you left it and writes
`install-os-in-usb-repacked-x86_64.AppImage`. It uses the appimagetool and the
AppImage runtime the releases are built with: the script downloads both and
checks them against the checksums pinned at its top. Mind the option: without
it the same script builds a new AppImage from the sources and never looks at
your folder. Nothing but appimagetool is involved, so the tool alone does the
same job:
`ARCH=x86_64 appimagetool --no-appstream --runtime-file runtime-x86_64 squashfs-root new.AppImage`.

The script that builds the AppImage, including the exact pinned versions and
checksums of everything it fetches, is in this repository under
`packaging/linux/appimage/`.

## Licence texts

- GPL-3.0: [`LICENSE`](LICENSE) in this repository, and `/usr/share/common-licenses/GPL-3` on Debian and Ubuntu.
- LGPL-3.0: https://www.gnu.org/licenses/lgpl-3.0.txt — and `/usr/share/common-licenses/LGPL-3` on Debian and Ubuntu.
- PSF-2.0: https://docs.python.org/3/license.html
- Unicode-3.0: [`licenses/Unicode-3.0.txt`](licenses/Unicode-3.0.txt) in this repository, as published at https://www.unicode.org/license.txt.
- CPython, the libraries inside it and PyInstaller: their licence files are
  not in this repository. They belong to the Python and the PyInstaller a
  package was built with, so `packaging/linux/appimage/build-appimage.sh` and
  `packaging/windows/build.ps1` copy them from there.

The AppImage carries these texts under
`usr/share/doc/install-os-in-usb/` and, in the `python` folder there, the
licence of CPython and of every library python-build-standalone builds it
with (a few of them belong to Tk, which the AppImage leaves out). The Windows
installer and the portable zip carry them next to the program: `LICENSE.txt` beside the executable and, in
the `licenses` folder, `LGPL-3.0.txt`, `Unicode-3.0.txt`, `Python-LICENSE.txt` (CPython's own
`LICENSE.txt`, which on Windows also holds the terms of the libraries listed
above) and `PyInstaller-COPYING.txt`.

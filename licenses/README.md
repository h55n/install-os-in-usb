# Licence texts carried by the packages

`LGPL-3.0.txt` is the GNU Lesser General Public License version 3, as
published at https://www.gnu.org/licenses/lgpl-3.0.txt. It is identical to
Debian's `/usr/share/common-licenses/LGPL-3`; both were compared byte for byte
before it was added here.

It is in the repository, rather than fetched while a package is built, so that
building a release never depends on a third-party site being reachable — and
so that what ships can be diffed against what is here.

The AppImage and the Windows package carry it because they bundle Qt and
PySide6, which are under the LGPL-3.0. The program's own licence is the GPLv3
in [`../LICENSE`](../LICENSE), and
[`../THIRD-PARTY-LICENSES.md`](../THIRD-PARTY-LICENSES.md) says what is
bundled and how to replace it.

`Unicode-3.0.txt` is the Unicode License v3, as published at
https://www.unicode.org/license.txt. The time zone table in
`src/install_os_in_usb/backends/windows_zones.py` is generated from Unicode
CLDR data, which is under that licence; `packaging/update_windows_zones.py`
copies the notice from this file into the generated module, so it travels with
the data in every package, the Debian one included. The AppImage and the
Windows package carry the file as well, next to the other texts.

The licences of the other bundled components are not kept here. They change
with the version of the component, so each package takes them from the very
copy it bundles while it is built: the AppImage from the python-build-standalone
release it unpacks (see `packaging/linux/appimage/build-appimage.sh`), the
Windows package from the Python and the PyInstaller it was frozen with (see
`packaging/windows/build.ps1`).

The Debian package refers to `/usr/share/common-licenses` for the GPL and the
LGPL, as Debian policy requires: it bundles PySide6 and Qt, which are under the
LGPL, and its copyright file says so. The Fedora and Arch Linux packages
bundle nothing and carry `LICENSE` and `Unicode-3.0.txt` in
`/usr/share/licenses/install-os-in-usb`, where those distributions expect
them.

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
https://www.unicode.org/license.txt. It covers the Unicode CLDR data in
`src/install_os_in_usb/backends/windows_zones.py` — the time zone table — which
unlike Qt and CPython is in `src/`, so it travels in **every** artifact: the
AppImage, the Windows package, the Debian package and the pip wheel alike.
That licence asks for the copyright *and permission* notice to appear with all
copies, which is why the whole text is here and not only a link.

The Debian package bundles no third-party *code*, so it carries neither
GPL-3.0 nor LGPL-3.0: it refers to `/usr/share/common-licenses` as Debian
policy requires. It does carry the CLDR data, which is why its `copyright`
file has a stanza of its own for that one module.

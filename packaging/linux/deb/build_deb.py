"""Build the Debian package ``install-os-in-usb_<version>_amd64.deb``.

Run it on Debian or Ubuntu, with Python 3.11+ and ``dpkg-deb``:

    python3 packaging/linux/deb/build_deb.py [--wheel WHEEL] [--qt-wheels DIR] [--output DIR]

The package carries the modules from the project's wheel, so exactly the files
PyPI gets (the code and the icon declared as package data), under
``/usr/lib/python3/dist-packages``; a launcher in ``/usr/bin``; the desktop
entry, AppStream metadata and icons from ``packaging/linux``; and the Debian
copyright file and changelog.

It also carries **PySide6**, in ``/usr/lib/install-os-in-usb``: the same
hash-pinned PySide6-Essentials and shiboken6 wheels as the AppImage
(``packaging/linux/appimage/requirements.txt``), unpacked and pruned the same
way.  Ubuntu 24.04 LTS and Debian 12 have no PySide6 packages, and Debian 13
has them only for its own Python; with Qt inside, one package installs on all
of them and apt fetches the rest - Python, the system libraries Qt links to,
QEMU and the tools - from the distribution.  The wheels are x86_64 builds, so
the package is ``Architecture: amd64``.  They are downloaded with
``pip download --require-hashes``, or taken from ``--qt-wheels`` for an
offline build.  The version, the maintainer and the homepage
come from ``pyproject.toml`` through ``packaging/project_metadata.py``.

Without ``--wheel`` the wheel is built first with ``pip wheel`` and the
setuptools that is installed, so nothing is downloaded: the workflow installs
the one pinned in ``packaging/build-requirements.txt``.  Pass a wheel to build
on a machine whose Python has no pip.  Neither debhelper nor root is
needed: ``dpkg-deb --root-owner-group`` records every file as owned by root,
and the modes are set here rather than inherited, so the result does not
depend on the umask or on the file system the checkout lives on.

The dependencies are package names that Debian 12 and 13 and Ubuntu 24.04 and
later all have (see ``control.in``).  ``SOURCE_DATE_EPOCH``, when set, dates the
changelog entry and every file in the package.

A pre-release is packaged too, under the version Debian writes for it:
``0.5.0rc1`` in ``pyproject.toml`` becomes ``0.5.0~rc1`` in the package and in
the file name (see ``debian_version`` in ``project_metadata.py``).
"""

from __future__ import annotations

import argparse
import datetime
import email.utils
import gzip
import hashlib
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LINUX = ROOT / "packaging" / "linux"

PACKAGE = "install-os-in-usb"
MODULE = "install_os_in_usb"

SITE_PACKAGES = "usr/lib/python3/dist-packages"
# Where the bundled PySide6 and shiboken6 live; the launcher puts it first on
# sys.path, so a python3-pyside6 the system may also have is never mixed in.
VENDOR = f"usr/lib/{PACKAGE}"
ARCHITECTURE = "amd64"
# The same pins as the AppImage: one tested Qt for both Linux packages.
QT_REQUIREMENTS = ROOT / "packaging" / "linux" / "appimage" / "requirements.txt"
QT_WHEEL_PREFIXES = ("pyside6_essentials-", "shiboken6-")
# What the AppImage removes from PySide6 as well: developer tools, material
# for building bindings, Designer plugins, type stubs.  Plus three plugins
# whose libraries are not in PySide6-Essentials or would pull GTK in: the PDF
# image format and the virtual keyboard need PySide6-Addons, and the GTK 3
# platform theme links GTK, which a desktop without it should not have to
# install for a program that does not need it.  And Qt Quick, QML, Designer
# and Help, which the program never imports (it uses QtCore, QtGui and
# QtWidgets): about 90 MB.  Whatever else needed one of those libraries is
# removed after them by drop_unsatisfied(), so nothing is left that would fail
# to load.  Entries are glob patterns.
QT_PRUNE = (
    "PySide6/Qt/qml", "PySide6/Qt/lib/libQt6Qml*", "PySide6/Qt/lib/libQt6Quick*",
    "PySide6/Qt/lib/libQt6Labs*", "PySide6/Qt/lib/libQt6Lottie*",
    "PySide6/Qt/lib/libQt6Designer*", "PySide6/Qt/lib/libQt6Help*",
    "PySide6/designer", "PySide6/assistant", "PySide6/linguist", "PySide6/lrelease",
    "PySide6/lupdate", "PySide6/qmlformat", "PySide6/qmllint", "PySide6/qmlls",
    "PySide6/include", "PySide6/typesystems", "PySide6/glue", "PySide6/scripts",
    "PySide6/Qt/libexec", "PySide6/Qt/metatypes", "PySide6/Qt/plugins/designer",
    "PySide6/Qt/plugins/imageformats/libqpdf.so",
    "PySide6/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so",
    "PySide6/Qt/plugins/platformthemes/libqgtk3.so",
    # Database drivers: the program has no database, and four of them link
    # client libraries (Oracle, Firebird, ODBC, MySQL) no system would have.
    "PySide6/Qt/plugins/sqldrivers",
    # JPEG and TIFF: the program shows PNG and SVG only, and these two carry
    # their own copies of libjpeg and libtiff, which Debian forbids
    # (lintian: embedded-library).
    "PySide6/Qt/plugins/imageformats/libqjpeg.so",
    "PySide6/Qt/plugins/imageformats/libqtiff.so",
)
DOC_DIR = f"usr/share/doc/{PACKAGE}"
ICON_DIR = "usr/share/icons/hicolor"

# Mode 0755; every other file gets 0644 and every directory 0755.
EXECUTABLES = frozenset({f"usr/bin/{PACKAGE}", "DEBIAN/postinst", "DEBIAN/prerm"})

# Relationship fields control.in folds over several lines for its comments.
FOLDED_FIELDS = ("Depends", "Recommends")

# What the wheel is built from: the sources and the files pyproject.toml
# names (readme, license-files).
WHEEL_SOURCES = ("src", "pyproject.toml", "README.md", "LICENSE")

# Files the program cannot start without; a wheel missing one is refused.
REQUIRED_MODULE_FILES = (
    "__main__.py",
    "resources/__init__.py",
    "resources/icon.svg",
    "resources/icon-256.png",
)


class BuildError(Exception):
    """A problem that stops the build, reported in one line."""


def load_project_metadata():
    """``packaging/project_metadata.py``, the one reader of pyproject.toml.

    Loaded from its file: ``packaging`` is a folder of scripts, and putting it
    on ``sys.path`` as a package would hide the PyPI library of that name.
    """
    path = ROOT / "packaging" / "project_metadata.py"
    spec = importlib.util.spec_from_file_location("project_metadata", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


project_metadata = load_project_metadata()


def read_text(path: Path) -> str:
    """A text file of the checkout, with LF line endings.

    A Windows checkout with ``core.autocrlf`` has CRLF endings, which would make
    the shebang of a maintainer script ``/bin/sh\\r``.
    """
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def build_wheel(work: Path) -> Path:
    """Build the wheel from a copy of the sources.

    Not in the checkout itself: setuptools never empties ``build/lib``, so a
    module deleted from ``src`` since an earlier build would still end up in
    the wheel, and from there in the package.

    With the setuptools of this Python rather than pip's build isolation,
    which would fetch the newest one from PyPI for every build.
    """
    if importlib.util.find_spec("setuptools") is None:
        raise BuildError(
            "setuptools is not installed: run "
            f"'{sys.executable} -m pip install --require-hashes -r "
            "packaging/build-requirements.txt', or pass --wheel"
        )
    source = work / "source"
    for name in WHEEL_SOURCES:
        if (ROOT / name).is_dir():
            ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info")
            shutil.copytree(ROOT / name, source / name, ignore=ignore)
        else:
            source.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, source / name)
    into = work / "wheel"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            str(into),
            str(source),
        ],
        check=True,
    )
    wheels = sorted(into.glob(f"{MODULE}-*.whl"))
    if len(wheels) != 1:
        raise BuildError(f"expected one wheel in {into}, found {len(wheels)}")
    return wheels[0]


def fetch_qt_wheels(work: Path) -> list[Path]:
    """Download the pinned PySide6 wheels, checked by pip against their hashes.

    For the x86_64 manylinux platform whatever machine builds the package, so
    pip never picks another file than the one whose hash is pinned.
    """
    into = work / "qt-wheels"
    subprocess.run(
        [
            sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
            "--no-deps", "--only-binary", ":all:", "--require-hashes",
            "--platform", "manylinux_2_34_x86_64", "--python-version", "3.11",
            "--implementation", "cp",
            "--requirement", str(QT_REQUIREMENTS), "--dest", str(into),
        ],
        check=True,
    )
    return sorted(into.glob("*.whl"))


def check_qt_wheels(wheels: list[Path]) -> None:
    names = sorted(wheel.name for wheel in wheels)
    found = [prefix for prefix in QT_WHEEL_PREFIXES if any(n.startswith(prefix) for n in names)]
    if len(wheels) != len(QT_WHEEL_PREFIXES) or len(found) != len(QT_WHEEL_PREFIXES):
        raise BuildError(f"expected the PySide6-Essentials and shiboken6 wheels, found {names}")
    for name in names:
        if not name.endswith("_x86_64.whl"):
            raise BuildError(f"{name}: not an x86_64 wheel, the package is {ARCHITECTURE}")


def unpack_qt(wheels: list[Path], target: Path) -> None:
    """Unpack PySide6 and shiboken6 into ``target`` and remove what is not run.

    The ``.dist-info`` folders stay behind, as for the program's own wheel:
    nothing reads them, and the licences are named in the copyright file.
    """
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            for info in archive.infolist():
                path = PurePosixPath(info.filename)
                if info.is_dir() or path.parts[0].endswith(".dist-info"):
                    continue
                if ".." in path.parts or path.is_absolute():
                    raise BuildError(f"{wheel.name}: unexpected entry {info.filename}")
                if "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo", ".pyi"}:
                    continue
                destination = target.joinpath(*path.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(info))
    for pattern in QT_PRUNE:
        for path in target.glob(pattern):
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
    drop_unsatisfied(target)
    strip_libraries(target)
    for required in REQUIRED_QT_FILES:
        if not (target / required).is_file():
            raise BuildError(f"{required} is not in the bundled Qt")


# What the program loads, which pruning must never take away.
REQUIRED_QT_FILES = (
    "PySide6/__init__.py",
    "PySide6/QtCore.abi3.so",
    "PySide6/QtGui.abi3.so",
    "PySide6/QtWidgets.abi3.so",
    "PySide6/Qt/plugins/platforms/libqxcb.so",
    "PySide6/Qt/plugins/platforms/libqwayland.so",
    "PySide6/Qt/plugins/platforms/libqoffscreen.so",
)
# Libraries that come with the bundle rather than from the system.
_BUNDLED_LIBRARY = re.compile(r"lib(Qt6|pyside6|shiboken6|icu)")


def _needed(path: Path) -> list[str] | None:
    """The NEEDED entries of an ELF file, or None for a file that is not one."""
    with path.open("rb") as handle:
        if handle.read(4) != b"\x7fELF":
            return None
    if shutil.which("readelf") is None:
        raise BuildError("readelf not found: install binutils")
    output = subprocess.run(
        ["readelf", "-d", str(path)], check=True, capture_output=True, text=True
    ).stdout
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", output)


def strip_libraries(target: Path) -> None:
    """Strip debugging symbols from the bundled libraries, as dh_strip would.

    The ICU libraries in the wheel are shipped unstripped, which lintian
    rejects (unstripped-binary-or-object); the others lose a few kilobytes.
    """
    libraries = [path for path in sorted(target.rglob("*.so*")) if _needed(path) is not None]
    if not libraries:
        return
    if shutil.which("strip") is None:
        raise BuildError("strip not found: install binutils")
    subprocess.run(
        ["strip", "--strip-unneeded", "--remove-section=.comment", *map(str, libraries)],
        check=True,
    )


def drop_unsatisfied(target: Path) -> None:
    """Remove every library, module or plugin that needs a bundled library that is gone.

    Repeated until nothing changes, since removing one can strand another.
    Only libraries the bundle itself provides are considered; system ones are
    the Depends of the package.
    """
    while True:
        present = {path.name for path in target.rglob("*.so*") if path.is_file()}
        stranded = [
            path
            for path in target.rglob("*.so*")
            if path.is_file()
            and any(
                _BUNDLED_LIBRARY.match(name) and name not in present
                for name in (_needed(path) or [])
            )
        ]
        if not stranded:
            return
        for path in stranded:
            path.unlink()


def check_wheel(wheel: Path, version: str) -> None:
    # A wheel left over from another version would otherwise go out under
    # this version's number; the program itself is pure Python, and only
    # the bundled Qt makes the package amd64.
    expected = f"{MODULE}-{version}-py3-none-any.whl"
    if wheel.name != expected:
        raise BuildError(f"{wheel.name}: expected {expected}")


def unpack_modules(wheel: Path, site: Path) -> None:
    """Copy the package out of the wheel.

    The ``.dist-info`` stays behind: nothing reads the package metadata at run
    time, and its ``licenses/LICENSE`` would duplicate
    ``/usr/share/common-licenses/GPL-3`` (lintian: extra-license-file).
    """
    with zipfile.ZipFile(wheel) as archive:
        for info in archive.infolist():
            path = PurePosixPath(info.filename)
            if info.is_dir() or path.parts[0] != MODULE:
                continue
            if ".." in path.parts or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
                raise BuildError(f"{wheel.name}: unexpected entry {info.filename}")
            target = site.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))
    for name in REQUIRED_MODULE_FILES:
        if not (site / MODULE / name).is_file():
            raise BuildError(f"{wheel.name}: {MODULE}/{name} is missing")


def read_app_id(module_dir: Path) -> str:
    """The reverse-DNS id the desktop entry, metadata and icons are named after.

    Read from the package itself, so the files installed here cannot drift from
    the name the application gives Wayland as its desktop file.
    """
    source = read_text(module_dir / "resources" / "__init__.py")
    match = re.search(r'^APP_ID = "([^"]+)"$', source, re.MULTILINE)
    if match is None:
        raise BuildError("APP_ID not found in resources/__init__.py")
    return match.group(1)


def check_metainfo(path: Path, version: str) -> None:
    """Refuse AppStream metadata whose newest release is not this version.

    Software centres show that entry as the installed version, and the file
    lists its releases by hand.  ``version`` is the Debian spelling: AppStream
    orders versions as dpkg does, so a pre-release is ``0.5.0~rc1`` there too.
    """
    release = ElementTree.parse(path).getroot().find("releases/release")
    newest = None if release is None else release.get("version")
    if newest != version:
        raise BuildError(f"{path.name}: the newest <release> is {newest}, the package is {version}")


def write(stage: Path, relative: str, content: bytes | str) -> None:
    target = stage / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)


def changelog(project, when: datetime.datetime) -> bytes:
    """A one-entry Debian changelog, compressed as lintian expects.

    The version carries no Debian revision (the file is named
    ``install-os-in-usb_<version>_amd64.deb``), which makes this a native package
    to dpkg and lintian, so the file is ``changelog.gz`` rather than
    ``changelog.Debian.gz``.  gzip at level 9 without a timestamp, as
    dh_compress does.  ``GzipFile`` rather than ``gzip.compress``, whose
    header changes between Python versions.
    """
    version = project.debian_version
    text = (
        f"{PACKAGE} ({version}) unstable; urgency=medium\n"
        "\n"
        f"  * Release {version}. The changes are listed in CHANGELOG.md at\n"
        f"    {project.homepage}\n"
        "\n"
        f" -- {project.maintainer}  {email.utils.format_datetime(when)}\n"
    )
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, compresslevel=9, mtime=0) as out:
        out.write(text.encode("utf-8"))
    return buffer.getvalue()


def installed_size(stage: Path) -> int:
    """KiB the package takes once installed, counted as dpkg-gencontrol does:
    every file rounded up to a whole KiB, plus one for every directory."""
    total = 0
    for path in (stage / "usr").rglob("*"):
        total += -(-path.stat().st_size // 1024) if path.is_file() else 1
    return total


def md5sums(stage: Path) -> str:
    lines = []
    for path in sorted((stage / "usr").rglob("*")):
        if path.is_file():
            digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
            lines.append(f"{digest}  {path.relative_to(stage).as_posix()}\n")
    return "".join(lines)


def fill(name: str, template: str, values: dict[str, str]) -> str:
    """A template with its ``@NAME@`` placeholders replaced."""
    text = template
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    leftover = re.search(r"@[A-Z_]+@", text)
    if leftover:
        raise BuildError(f"{name}: no value for {leftover.group(0)}")
    return text


def render_control(template: str, values: dict[str, str]) -> str:
    """DEBIAN/control from control.in: comments dropped, placeholders filled,
    folded relationship fields joined on one line."""
    text = "\n".join(line for line in template.splitlines() if not line.startswith("#"))
    text = fill("control.in", text, values)

    fields: list[list[str]] = []
    for line in text.splitlines():
        if not line.strip():
            # A blank line would end the paragraph and start a second package.
            raise BuildError("control.in: blank line (write ' .' inside the Description)")
        if line[0] in " \t":
            if not fields:
                raise BuildError("control.in: continuation line before the first field")
            fields[-1].append(line)
        else:
            fields.append([line])

    rendered = []
    for field in fields:
        name, _, first = field[0].partition(":")
        if name in FOLDED_FIELDS:
            parts = [first.strip(), *(line.strip() for line in field[1:])]
            rendered.append(f"{name}: " + " ".join(part for part in parts if part))
        else:
            rendered.extend(field)
    return "\n".join(rendered) + "\n"


def normalise(stage: Path, epoch: int) -> None:
    """Fixed modes and timestamps for everything in the package."""
    for path in [stage, *stage.rglob("*")]:
        relative = path.relative_to(stage).as_posix()
        path.chmod(0o755 if path.is_dir() or relative in EXECUTABLES else 0o644)
        os.utime(path, (epoch, epoch))


def build(
    wheel: Path | None, output: Path, project=None, qt_wheels: list[Path] | None = None
) -> Path:
    if shutil.which("dpkg-deb") is None:
        raise BuildError("dpkg-deb not found: build the package on Debian or Ubuntu")
    if project is None:
        project = project_metadata.load()
    # The wheel and the program carry the Python spelling; everything dpkg and
    # AppStream read carries the Debian one.  They differ for a pre-release only.
    version = project.version
    package_version = project.debian_version
    # Who maintains the package and where it lives, for the control and
    # copyright files: pyproject.toml's authors and urls.
    values = {
        "VERSION": package_version,
        "MAINTAINER": project.maintainer,
        "PUBLISHER": project.publisher,
        "HOMEPAGE": project.homepage,
    }
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH") or time.time())
    when = datetime.datetime.fromtimestamp(epoch, tz=datetime.UTC)

    with tempfile.TemporaryDirectory(prefix="install-os-in-usb-deb-") as temp:
        temp_dir = Path(temp)
        if wheel is None:
            wheel = build_wheel(temp_dir)
        check_wheel(wheel, version)
        if qt_wheels is None:
            qt_wheels = fetch_qt_wheels(temp_dir)
        check_qt_wheels(qt_wheels)

        stage = temp_dir / "root"
        unpack_modules(wheel, stage / SITE_PACKAGES)
        unpack_qt(qt_wheels, stage / VENDOR)
        resources = stage / SITE_PACKAGES / MODULE / "resources"
        app_id = read_app_id(resources.parent)
        check_metainfo(LINUX / f"{app_id}.metainfo.xml", package_version)

        write(stage, f"usr/bin/{PACKAGE}", read_text(HERE / PACKAGE))
        write(
            stage,
            f"usr/share/applications/{app_id}.desktop",
            read_text(LINUX / f"{app_id}.desktop"),
        )
        write(
            stage,
            f"usr/share/metainfo/{app_id}.metainfo.xml",
            read_text(LINUX / f"{app_id}.metainfo.xml"),
        )
        write(
            stage,
            f"{ICON_DIR}/256x256/apps/{app_id}.png",
            (resources / "icon-256.png").read_bytes(),
        )
        write(
            stage,
            f"{ICON_DIR}/scalable/apps/{app_id}.svg",
            (resources / "icon.svg").read_bytes(),
        )
        copyright_text = fill("copyright.in", read_text(HERE / "copyright.in"), values)
        write(stage, f"{DOC_DIR}/copyright", copyright_text)
        write(stage, f"{DOC_DIR}/changelog.gz", changelog(project, when))
        write(
            stage,
            f"usr/share/lintian/overrides/{PACKAGE}",
            read_text(HERE / "lintian-overrides"),
        )

        control = render_control(
            read_text(HERE / "control.in"),
            {**values, "INSTALLED_SIZE": str(installed_size(stage))},
        )
        write(stage, "DEBIAN/control", control)
        write(stage, "DEBIAN/md5sums", md5sums(stage))
        for script in ("postinst", "prerm"):
            write(stage, f"DEBIAN/{script}", read_text(HERE / script))
        normalise(stage, epoch)

        output.mkdir(parents=True, exist_ok=True)
        deb = output / f"{PACKAGE}_{package_version}_{ARCHITECTURE}.deb"
        # xz rather than the zstd Ubuntu's dpkg-deb picks by default, which
        # older Debian tools cannot read.
        subprocess.run(
            ["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(stage), str(deb)],
            check=True,
        )
    return deb


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build install-os-in-usb_<version>_amd64.deb.")
    parser.add_argument("--wheel", type=Path, help="package this wheel instead of building one")
    parser.add_argument(
        "--qt-wheels",
        type=Path,
        help="folder with the PySide6-Essentials and shiboken6 wheels, instead of downloading",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dist",
        help="directory the .deb is written to (default: dist/ in the checkout)",
    )
    args = parser.parse_args(argv)
    try:
        qt_wheels = sorted(args.qt_wheels.resolve().glob("*.whl")) if args.qt_wheels else None
        deb = build(
            args.wheel.resolve() if args.wheel else None,
            args.output.resolve(),
            qt_wheels=qt_wheels,
        )
    except (BuildError, project_metadata.MetadataError, subprocess.CalledProcessError) as error:
        print(f"build_deb: {error}", file=sys.stderr)
        return 1
    print(deb)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

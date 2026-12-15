"""Build the Debian package ``install-os-in-usb_<version>_all.deb``.

Run it on Debian or Ubuntu, with Python 3.11+ and ``dpkg-deb``:

    python3 packaging/linux/deb/build_deb.py [--wheel WHEEL] [--output DIR]

The package carries the modules from the project's wheel, so exactly the files
PyPI gets (the code and the icon declared as package data), under
``/usr/lib/python3/dist-packages``; a launcher in ``/usr/bin``; the desktop
entry, AppStream metadata and icons from ``packaging/linux``; and the Debian
copyright file and changelog.

Without ``--wheel`` the wheel is built first with ``pip wheel`` and the
setuptools that is installed, so nothing is downloaded: the workflow installs
the one pinned in ``packaging/build-requirements.txt``.  Pass a wheel to build
on a machine whose Python has no pip.  Neither debhelper nor root is
needed: ``dpkg-deb --root-owner-group`` records every file as owned by root,
and the modes are set here rather than inherited, so the result does not
depend on the umask or on the file system the checkout lives on.

The dependencies are Debian 13 and Ubuntu 26.04 LTS package names; Ubuntu
24.04 has no PySide6 packages (see ``control.in``).  ``SOURCE_DATE_EPOCH``, when
set, dates the changelog entry and every file in the package.

A pre-release is packaged too, under the version Debian writes for it:
``0.5.0rc1`` in ``pyproject.toml`` becomes ``0.5.0~rc1`` in the package and in
the file name (see ``debian_version``).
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
import tomllib
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LINUX = ROOT / "packaging" / "linux"

PACKAGE = "install-os-in-usb"
MODULE = "install_os_in_usb"
MAINTAINER = "Hacking Labs APS <info@hackinglabs.it>"
HOMEPAGE = "https://github.com/hackinglabs-stack/install-os-in-usb"

SITE_PACKAGES = "usr/lib/python3/dist-packages"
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


# A final version, or one with a pre-release suffix, spelled the way PEP 440
# normalises it and setuptools writes it in the wheel's name: 0.5.0, 0.5.0a1,
# 0.5.0b2, 0.5.0rc1.
PACKAGED_VERSION = re.compile(
    r"(?P<release>(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*)"
    r"(?:(?P<stage>a|b|rc)(?P<number>0|[1-9][0-9]*))?"
)


def read_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["project"]["version"]


def debian_version(version: str) -> str:
    """The project's version as dpkg has to read it: ``0.5.0rc1`` -> ``0.5.0~rc1``.

    dpkg sorts ``0.5.0rc1`` after ``0.5.0``, so a release candidate packaged
    under its Python spelling would never be upgraded to the final version.
    A tilde sorts before everything, the end of the version included, which is
    how Debian writes a pre-release: ``0.5.0~a1`` < ``0.5.0~b1`` < ``0.5.0~rc1``
    < ``0.5.0``, the same order PEP 440 gives them.

    The other way out of issue #41 was not to build a package when GitHub
    marks the release as a pre-release.  This project publishes its betas
    that way with a final version number (v0.2.0 and v0.4.0 both), so that
    rule would have left every release so far without a .deb.

    Only what sorts the same in both worlds is translated.  A ``.dev`` release
    comes before the alphas in PEP 440, but ``~dev`` sorts after ``~a`` and
    ``~b``; ``.post`` and ``+local`` have no Debian spelling that holds
    against every other version either.  Those are refused, as is a spelling
    PEP 440 would normalise (``0.5.0-rc1``), because the wheel's name and the
    program's ``--version`` have to agree with the package letter for letter.
    """
    match = PACKAGED_VERSION.fullmatch(version)
    if match is None:
        raise BuildError(
            f"version {version}: only a final version (0.5.0) or a pre-release "
            "written as PEP 440 normalises it (0.5.0a1, 0.5.0b1, 0.5.0rc1) can be "
            "packaged; .dev, .post and +local versions have no Debian spelling "
            "that dpkg sorts the same way"
        )
    if match["stage"] is None:
        return version
    return f"{match['release']}~{match['stage']}{match['number']}"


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


def check_wheel(wheel: Path, version: str) -> None:
    # A wheel left over from another version would otherwise go out under
    # this version's number; a platform wheel would not belong in an
    # "Architecture: all" package.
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


def changelog(version: str, when: datetime.datetime) -> bytes:
    """A one-entry Debian changelog, compressed as lintian expects.

    The version carries no Debian revision (the file is named
    ``install-os-in-usb_<version>_all.deb``), which makes this a native package
    to dpkg and lintian, so the file is ``changelog.gz`` rather than
    ``changelog.Debian.gz``.  gzip at level 9 without a timestamp, as
    dh_compress does.  ``GzipFile`` rather than ``gzip.compress``, whose
    header changes between Python versions.
    """
    text = (
        f"{PACKAGE} ({version}) unstable; urgency=medium\n"
        "\n"
        f"  * Release {version}. The changes are listed in CHANGELOG.md at\n"
        f"    {HOMEPAGE}\n"
        "\n"
        f" -- {MAINTAINER}  {email.utils.format_datetime(when)}\n"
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


def render_control(template: str, values: dict[str, str]) -> str:
    """DEBIAN/control from control.in: comments dropped, placeholders filled,
    folded relationship fields joined on one line."""
    text = "\n".join(line for line in template.splitlines() if not line.startswith("#"))
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    leftover = re.search(r"@[A-Z_]+@", text)
    if leftover:
        raise BuildError(f"control.in: no value for {leftover.group(0)}")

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


def build(wheel: Path | None, output: Path) -> Path:
    if shutil.which("dpkg-deb") is None:
        raise BuildError("dpkg-deb not found: build the package on Debian or Ubuntu")
    version = read_version()
    # The wheel and the program carry the Python spelling; everything dpkg and
    # AppStream read carries the Debian one.  They differ for a pre-release only.
    package_version = debian_version(version)
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH") or time.time())
    when = datetime.datetime.fromtimestamp(epoch, tz=datetime.UTC)

    with tempfile.TemporaryDirectory(prefix="install-os-in-usb-deb-") as temp:
        temp_dir = Path(temp)
        if wheel is None:
            wheel = build_wheel(temp_dir)
        check_wheel(wheel, version)

        stage = temp_dir / "root"
        unpack_modules(wheel, stage / SITE_PACKAGES)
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
        write(stage, f"{DOC_DIR}/copyright", read_text(HERE / "copyright"))
        write(stage, f"{DOC_DIR}/changelog.gz", changelog(package_version, when))

        control = render_control(
            read_text(HERE / "control.in"),
            {"VERSION": package_version, "INSTALLED_SIZE": str(installed_size(stage))},
        )
        write(stage, "DEBIAN/control", control)
        write(stage, "DEBIAN/md5sums", md5sums(stage))
        for script in ("postinst", "prerm"):
            write(stage, f"DEBIAN/{script}", read_text(HERE / script))
        normalise(stage, epoch)

        output.mkdir(parents=True, exist_ok=True)
        deb = output / f"{PACKAGE}_{package_version}_all.deb"
        # xz rather than the zstd Ubuntu's dpkg-deb picks by default, which
        # older Debian tools cannot read.
        subprocess.run(
            ["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(stage), str(deb)],
            check=True,
        )
    return deb


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build install-os-in-usb_<version>_all.deb.")
    parser.add_argument("--wheel", type=Path, help="package this wheel instead of building one")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dist",
        help="directory the .deb is written to (default: dist/ in the checkout)",
    )
    args = parser.parse_args(argv)
    try:
        deb = build(args.wheel.resolve() if args.wheel else None, args.output.resolve())
    except (BuildError, subprocess.CalledProcessError) as error:
        print(f"build_deb: {error}", file=sys.stderr)
        return 1
    print(deb)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

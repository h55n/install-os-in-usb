"""Build the Fedora (.rpm) and Arch Linux (.pkg.tar.zst) packages.

Run it on any Linux with Python 3.11+ and the packaging tool of the format:

    python3 packaging/linux/native/build_native.py rpm  [--wheel WHEEL] [--output DIR]
    python3 packaging/linux/native/build_native.py arch [--wheel WHEEL] [--output DIR]

``rpm`` needs ``rpmbuild`` and ``arch`` needs ``makepkg`` (run it as an
ordinary user, as makepkg requires).  Neither needs the target distribution:
the CI builds both on Ubuntu and installs them on Fedora and Arch containers.

Both packages hold the same files, put together here from the project's
wheel, as the .deb does:

- the modules in ``/usr/share/install-os-in-usb``, outside the
  version-numbered site-packages, so one package keeps working when the
  distribution moves to a new Python; the launcher puts that folder on
  ``sys.path``;
- ``/usr/bin/install-os-in-usb``, the desktop entry, the AppStream metadata
  and the icons;
- the licence texts in ``/usr/share/licenses/install-os-in-usb``.

Unlike the .deb they do not carry Qt: Fedora (``python3-pyside6``) and Arch
(``pyside6``) both package PySide6, so it is a dependency like QEMU, and the
packages are architecture-independent.

Versions: the RPM gets the Debian spelling (``0.5.0~rc1``, which rpm also
sorts before ``0.5.0``), the Arch package the Python one (``0.5.0rc1``, which
pacman's vercmp sorts before ``0.5.0`` already, and which allows no tilde).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PACKAGE = "install-os-in-usb"
MODULE_DIR = f"usr/share/{PACKAGE}"
LICENCE_DIR = f"usr/share/licenses/{PACKAGE}"
ICON_DIR = "usr/share/icons/hicolor"
EXECUTABLES = frozenset({f"usr/bin/{PACKAGE}"})


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The .deb builder holds the steps every Linux package shares: building and
# checking the wheel, unpacking it, the application id, the metadata check.
build_deb = _load("build_deb", ROOT / "packaging" / "linux" / "deb" / "build_deb.py")
project_metadata = build_deb.project_metadata
BuildError = build_deb.BuildError


def stage(wheel: Path, tree: Path, project) -> str:
    """Put the installed files together under ``tree``; return the application id."""
    build_deb.check_wheel(wheel, project.version)
    build_deb.unpack_modules(wheel, tree / MODULE_DIR)
    module = tree / MODULE_DIR / build_deb.MODULE
    app_id = build_deb.read_app_id(module)
    linux = build_deb.LINUX
    build_deb.check_metainfo(linux / f"{app_id}.metainfo.xml", project.debian_version)
    write = build_deb.write
    write(tree, f"usr/bin/{PACKAGE}", build_deb.read_text(HERE / PACKAGE))
    write(
        tree,
        f"usr/share/applications/{app_id}.desktop",
        build_deb.read_text(linux / f"{app_id}.desktop"),
    )
    write(
        tree,
        f"usr/share/metainfo/{app_id}.metainfo.xml",
        build_deb.read_text(linux / f"{app_id}.metainfo.xml"),
    )
    resources = module / "resources"
    write(tree, f"{ICON_DIR}/256x256/apps/{app_id}.png", (resources / "icon-256.png").read_bytes())
    write(tree, f"{ICON_DIR}/scalable/apps/{app_id}.svg", (resources / "icon.svg").read_bytes())
    write(tree, f"{LICENCE_DIR}/LICENSE", build_deb.read_text(ROOT / "LICENSE"))
    write(
        tree,
        f"{LICENCE_DIR}/Unicode-3.0.txt",
        build_deb.read_text(ROOT / "licenses" / "Unicode-3.0.txt"),
    )
    for path in [tree, *tree.rglob("*")]:
        relative = path.relative_to(tree).as_posix()
        path.chmod(0o755 if path.is_dir() or relative in EXECUTABLES else 0o644)
    return app_id


def _values(project, version: str, app_id: str) -> dict[str, str]:
    return {
        "VERSION": version,
        "HOMEPAGE": project.homepage,
        "MAINTAINER": project.maintainer,
        "APP_ID": app_id,
    }


def build_rpm(wheel: Path, output: Path, project, work: Path) -> Path:
    if shutil.which("rpmbuild") is None:
        raise BuildError("rpmbuild not found: install rpm-build (Fedora) or rpm (Debian/Ubuntu)")
    tree = work / "root"
    app_id = stage(wheel, tree, project)
    version = project.debian_version
    spec = work / f"{PACKAGE}.spec"
    spec.write_text(
        build_deb.fill(
            "install-os-in-usb.spec.in",
            build_deb.read_text(HERE / "install-os-in-usb.spec.in"),
            _values(project, version, app_id),
        ),
        encoding="utf-8",
    )
    output.mkdir(parents=True, exist_ok=True)
    rpms = work / "rpms"
    subprocess.run(
        [
            "rpmbuild", "-bb", str(spec),
            "--define", f"_topdir {work / 'rpmbuild'}",
            "--define", f"_rpmdir {rpms}",
            "--define", "_build_name_fmt %%{NAME}-%%{VERSION}-%%{RELEASE}.%%{ARCH}.rpm",
            "--define", f"stage {tree}",
            # Nothing to compile or strip, and the host need not be Fedora:
            # no distribution-specific post-processing of the staged files.
            "--define", "__os_install_post %{nil}",
            "--define", "_source_date_epoch_from_changelog 0",
            "--define", "use_source_date_epoch_as_buildtime 1",
        ],
        check=True,
    )
    built = sorted(rpms.glob("*.rpm"))
    if len(built) != 1:
        raise BuildError(f"expected one .rpm, found {[path.name for path in built]}")
    target = output / built[0].name
    shutil.copy2(built[0], target)
    return target


def build_arch(wheel: Path, output: Path, project, work: Path) -> Path:
    if shutil.which("makepkg") is None:
        raise BuildError("makepkg not found: build on Arch Linux or install makepkg")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise BuildError("makepkg refuses to run as root: build as an ordinary user")
    stage(wheel, work / "root", project)
    app_id = build_deb.read_app_id(work / "root" / MODULE_DIR / build_deb.MODULE)
    (work / "PKGBUILD").write_text(
        build_deb.fill(
            "PKGBUILD.in",
            build_deb.read_text(HERE / "PKGBUILD.in"),
            _values(project, project.version, app_id),
        ),
        encoding="utf-8",
    )
    shutil.copy2(HERE / f"{PACKAGE}.install", work / f"{PACKAGE}.install")
    output.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "PKGDEST": str(output),
        "PKGEXT": ".pkg.tar.zst",
        "BUILDDIR": str(work / "build"),
        # The staged files are final: nothing to strip, no debug package.
        "OPTIONS": "",
        "PACKAGER": project.maintainer,
    }
    subprocess.run(
        ["makepkg", "--nodeps", "--force", "--noconfirm", "--clean"],
        cwd=work,
        env=env,
        check=True,
    )
    built = sorted(output.glob(f"{PACKAGE}-{project.version}-*.pkg.tar.zst"))
    if len(built) != 1:
        raise BuildError(f"expected one Arch package in {output}, found {len(built)}")
    return built[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the .rpm or the Arch Linux package.")
    parser.add_argument("format", choices=("rpm", "arch"))
    parser.add_argument("--wheel", type=Path, help="package this wheel instead of building one")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dist",
        help="directory the package is written to (default: dist/ in the checkout)",
    )
    args = parser.parse_args(argv)
    try:
        project = project_metadata.load()
        with tempfile.TemporaryDirectory(prefix=f"{PACKAGE}-{args.format}-") as temp:
            work = Path(temp)
            wheel = args.wheel.resolve() if args.wheel else build_deb.build_wheel(work / "wheel")
            builder = build_rpm if args.format == "rpm" else build_arch
            package = builder(wheel, args.output.resolve(), project, work / "package")
    except (BuildError, project_metadata.MetadataError, subprocess.CalledProcessError) as error:
        print(f"build_native: {error}", file=sys.stderr)
        return 1
    print(package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

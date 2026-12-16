"""Tests for the Debian package builder, asked of dpkg itself.

``packaging/linux/deb/build_deb.py`` is not part of the installed program, so
it is loaded from its file.  What matters here is issue #41: a pre-release
must become a package that dpkg sorts *before* the final version.  Whether it
does is asked of dpkg wherever dpkg is installed (the Linux CI runners,
Debian, Ubuntu); the rules for the version itself are in
``test_packaging_metadata.py`` and run everywhere.
"""

from __future__ import annotations

import importlib.util
import itertools
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "packaging" / "linux" / "deb" / "build_deb.py"

needs_dpkg = pytest.mark.skipif(
    shutil.which("dpkg") is None or shutil.which("dpkg-deb") is None,
    reason="dpkg non installato",
)


def load_builder():
    spec = importlib.util.spec_from_file_location("build_deb", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_deb = load_builder()
debian_version = build_deb.project_metadata.debian_version


def dpkg_says(left: str, relation: str, right: str) -> bool:
    result = subprocess.run(["dpkg", "--compare-versions", left, relation, right], check=False)
    return result.returncode == 0


@needs_dpkg
def test_dpkg_sorts_a_python_pre_release_after_its_final_version():
    """The reason for all of this, checked rather than remembered."""
    assert dpkg_says("0.5.0rc1", "gt", "0.5.0")


@needs_dpkg
def test_dpkg_sorts_the_packaged_versions_in_the_order_of_pep_440():
    in_order = [
        "0.4.0",
        "0.5.0a1",
        "0.5.0a2",
        "0.5.0a10",
        "0.5.0b1",
        "0.5.0rc1",
        "0.5.0rc2",
        "0.5.0rc10",
        "0.5.0",
        "0.5.1a1",
        "0.5.1",
        "0.10.0rc1",
        "0.10.0",
    ]
    packaged = [debian_version(version) for version in in_order]
    for older, newer in itertools.pairwise(packaged):
        assert dpkg_says(older, "lt", newer), f"{older} should sort before {newer}"


@needs_dpkg
def test_dpkg_would_sort_a_dev_release_after_the_alphas():
    """Why ``.dev`` is refused instead of becoming ``~dev``: PEP 440 puts
    0.5.0.dev1 before 0.5.0a1, dpkg puts 0.5.0~dev1 after 0.5.0~a1."""
    assert dpkg_says("0.5.0~dev1", "gt", "0.5.0~a1")


def write_metainfo(folder: Path, app_id: str, version: str) -> Path:
    path = folder / f"{app_id}.metainfo.xml"
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<component type="desktop-application">\n'
        f"  <id>{app_id}</id>\n"
        "  <releases>\n"
        f'    <release version="{version}" date="2027-01-01"/>\n'
        '    <release version="0.4.0" date="2026-12-15"/>\n'
        "  </releases>\n"
        "</component>\n",
        encoding="utf-8",
    )
    return path


def test_the_appstream_release_must_use_the_debian_spelling_too(tmp_path):
    """AppStream orders versions as dpkg does, so its newest <release> is
    compared with the package version, not with the Python one."""
    path = write_metainfo(tmp_path, "org.example.App", "0.5.0~rc1")
    build_deb.check_metainfo(path, debian_version("0.5.0rc1"))

    path = write_metainfo(tmp_path, "org.example.App", "0.5.0rc1")
    with pytest.raises(build_deb.BuildError, match=r"0\.5\.0~rc1"):
        build_deb.check_metainfo(path, debian_version("0.5.0rc1"))


def test_the_control_and_copyright_templates_are_filled_from_the_project():
    """Maintainer, publisher and homepage are pyproject.toml's, not a second
    copy kept in the Debian files."""
    project = build_deb.project_metadata.load()
    values = {
        "VERSION": project.debian_version,
        "MAINTAINER": project.maintainer,
        "PUBLISHER": project.publisher,
        "HOMEPAGE": project.homepage,
    }
    control = build_deb.render_control(
        build_deb.read_text(build_deb.HERE / "control.in"), {**values, "INSTALLED_SIZE": "1"}
    )
    assert f"\nMaintainer: {project.maintainer}\n" in control
    assert f"\nHomepage: {project.homepage}\n" in control
    assert f"\nVersion: {project.debian_version}\n" in control

    template = build_deb.read_text(build_deb.HERE / "copyright.in")
    text = build_deb.fill("copyright.in", template, values)
    assert f"\nUpstream-Contact: {project.maintainer}\n" in text
    assert f"\nSource: {project.homepage}\n" in text
    assert text.count(f"\nCopyright: 2026 {project.publisher}\n") == 2


def test_a_placeholder_without_a_value_stops_the_build():
    with pytest.raises(build_deb.BuildError, match="@HOMEPAGE@"):
        build_deb.fill("copyright.in", "Source: @HOMEPAGE@\n", {"VERSION": "1.0"})


def fake_qt_wheels(tmp_path: Path) -> list[Path]:
    """Stand-ins for the PySide6 wheels: the files the build insists on, no Qt.

    Enough to build without downloading 80 MB; whether the real wheels load
    is for the install test of the package workflow, on real distributions.
    """
    wheels = []
    contents = {
        "pyside6_essentials-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl": [
            *build_deb.REQUIRED_QT_FILES,
            "PySide6/Qt/plugins/sqldrivers/libqsqlodbc.so",
            "PySide6/QtWidgets.pyi",
            "PySide6_Essentials-6.12.1.dist-info/METADATA",
        ],
        "shiboken6-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl": ["shiboken6/__init__.py"],
    }
    for name, files in contents.items():
        wheel = tmp_path / name
        with zipfile.ZipFile(wheel, "w") as archive:
            for file in files:
                archive.writestr(file, "not a real library\n")
        wheels.append(wheel)
    return wheels


def test_the_bundled_qt_is_unpacked_and_pruned(tmp_path):
    target = tmp_path / "vendor"
    build_deb.unpack_qt(fake_qt_wheels(tmp_path), target)
    for required in build_deb.REQUIRED_QT_FILES:
        assert (target / required).is_file(), required
    assert (target / "shiboken6" / "__init__.py").is_file()
    # Pruned: database drivers, type stubs, wheel metadata.
    assert not (target / "PySide6" / "Qt" / "plugins" / "sqldrivers").exists()
    assert not list(target.rglob("*.pyi"))
    assert not list(target.glob("*.dist-info"))


def test_qt_wheels_for_another_platform_are_refused(tmp_path):
    wheels = fake_qt_wheels(tmp_path)
    renamed = wheels[0].with_name(wheels[0].name.replace("x86_64", "aarch64"))
    wheels[0].rename(renamed)
    with pytest.raises(build_deb.BuildError, match="x86_64"):
        build_deb.check_qt_wheels([renamed, wheels[1]])


def test_qt_wheels_must_be_both_pyside6_and_shiboken6(tmp_path):
    with pytest.raises(build_deb.BuildError, match="shiboken6"):
        build_deb.check_qt_wheels(fake_qt_wheels(tmp_path)[:1])


@needs_dpkg
def test_a_release_candidate_builds_a_package_that_upgrades_to_the_final(tmp_path, monkeypatch):
    """The whole build, for a version that is a pre-release.

    The wheel is put together from the source tree, so nothing is downloaded;
    the desktop entry and the metadata are copies whose newest release is the
    release candidate, as they would be in the commit that gets tagged.
    """
    version = "0.5.0rc1"
    project = build_deb.project_metadata.load()._replace(
        version=version, debian_version=debian_version(version)
    )
    wheel = tmp_path / f"install_os_in_usb-{version}-py3-none-any.whl"
    package = ROOT / "src" / "install_os_in_usb"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path in sorted(package.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                archive.write(path, path.relative_to(package.parent).as_posix())

    linux = tmp_path / "linux"
    linux.mkdir()
    app_id = build_deb.read_app_id(package)
    shutil.copy(build_deb.LINUX / f"{app_id}.desktop", linux)
    write_metainfo(linux, app_id, "0.5.0~rc1")
    monkeypatch.setattr(build_deb, "LINUX", linux)

    deb = build_deb.build(wheel, tmp_path / "out", project, qt_wheels=fake_qt_wheels(tmp_path))

    assert deb.name == "install-os-in-usb_0.5.0~rc1_amd64.deb"
    fields = subprocess.run(
        ["dpkg-deb", "--field", str(deb), "Version", "Maintainer", "Homepage"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "Version: 0.5.0~rc1\n" in fields
    assert f"Maintainer: {project.maintainer}\n" in fields
    assert f"Homepage: {project.homepage}\n" in fields
    assert dpkg_says("0.5.0~rc1", "lt", "0.5.0")
    assert dpkg_says("0.5.0~rc1", "gt", "0.4.0")
    contents = subprocess.run(
        ["dpkg-deb", "--contents", str(deb)], check=True, capture_output=True, text=True
    ).stdout
    assert "./usr/lib/install-os-in-usb/PySide6/QtWidgets.abi3.so" in contents
    architecture = subprocess.run(
        ["dpkg-deb", "--field", str(deb), "Architecture"],
        check=True, capture_output=True, text=True,
    ).stdout
    assert architecture.strip() == "amd64"

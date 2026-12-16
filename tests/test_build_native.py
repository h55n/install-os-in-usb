"""Tests for the Fedora and Arch Linux package builder.

``packaging/linux/native/build_native.py`` is loaded from its file, like the
.deb builder.  The staged tree is checked everywhere; the real ``rpmbuild``
runs where it is installed.  Whether the packages install and start is for
the workflow, on real Fedora and Arch containers.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "packaging" / "linux" / "native" / "build_native.py"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_native", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_native = load_builder()
project = build_native.project_metadata.load()


@pytest.fixture
def wheel(tmp_path) -> Path:
    """The program's wheel, zipped from the source tree: nothing is built."""
    path = tmp_path / f"install_os_in_usb-{project.version}-py3-none-any.whl"
    package = ROOT / "src" / "install_os_in_usb"
    with zipfile.ZipFile(path, "w") as archive:
        for file in sorted(package.rglob("*")):
            if file.is_file() and "__pycache__" not in file.parts:
                archive.write(file, file.relative_to(package.parent).as_posix())
    return path


def test_the_staged_tree_holds_the_program_and_its_licences(wheel, tmp_path):
    tree = tmp_path / "root"
    app_id = build_native.stage(wheel, tree, project)
    expected = [
        "usr/bin/install-os-in-usb",
        "usr/share/install-os-in-usb/install_os_in_usb/__main__.py",
        f"usr/share/applications/{app_id}.desktop",
        f"usr/share/metainfo/{app_id}.metainfo.xml",
        f"usr/share/icons/hicolor/256x256/apps/{app_id}.png",
        f"usr/share/icons/hicolor/scalable/apps/{app_id}.svg",
        "usr/share/licenses/install-os-in-usb/LICENSE",
        "usr/share/licenses/install-os-in-usb/Unicode-3.0.txt",
    ]
    for relative in expected:
        assert (tree / relative).is_file(), relative
    if os.name != "nt":  # Windows has no execute bit to set
        assert (tree / "usr/bin/install-os-in-usb").stat().st_mode & 0o777 == 0o755
    # No Qt inside: Fedora and Arch have PySide6 of their own.
    assert not list(tree.rglob("PySide6"))


def test_the_launcher_finds_the_modules_where_they_are_installed():
    launcher = (BUILDER.parent / "install-os-in-usb").read_text(encoding="utf-8")
    assert launcher.startswith("#!/usr/bin/python3\n")
    assert 'sys.path.insert(0, "/usr/share/install-os-in-usb")' in launcher


@pytest.mark.parametrize("template", ["install-os-in-usb.spec.in", "PKGBUILD.in"])
def test_every_placeholder_of_the_templates_gets_a_value(template):
    values = build_native._values(project, project.version, "io.example.App")
    text = build_native.build_deb.read_text(BUILDER.parent / template)
    build_native.build_deb.fill(template, text, values)


def test_both_packages_ask_for_the_distribution_s_pyside6():
    spec = (BUILDER.parent / "install-os-in-usb.spec.in").read_text(encoding="utf-8")
    pkgbuild = (BUILDER.parent / "PKGBUILD.in").read_text(encoding="utf-8")
    assert "Requires:       python3-pyside6 >= 6.6" in spec
    assert "'pyside6>=6.6'" in pkgbuild


@pytest.mark.skipif(shutil.which("rpmbuild") is None, reason="rpmbuild non installato")
def test_the_rpm_builds_and_declares_its_dependencies(wheel, tmp_path):
    rpm = build_native.build_rpm(wheel, tmp_path / "out", project, tmp_path / "work")
    assert rpm.name == f"install-os-in-usb-{project.debian_version}-1.noarch.rpm"
    requires = subprocess.run(
        ["rpm", "-qpR", str(rpm)], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    assert "python3-pyside6 >= 6.6" in requires
    assert "qemu-system-x86" in requires
    files = subprocess.run(
        ["rpm", "-qpl", str(rpm)], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    assert "/usr/bin/install-os-in-usb" in files
    assert "/usr/share/install-os-in-usb/install_os_in_usb/__main__.py" in files

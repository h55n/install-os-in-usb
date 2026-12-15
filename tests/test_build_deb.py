"""Tests for the version the Debian package builder gives a package.

``packaging/linux/deb/build_deb.py`` is not part of the installed program, so
it is loaded from its file.  What matters here is issue #41: a pre-release
must become a package that dpkg sorts *before* the final version, and the
answer to "does it?" is asked of dpkg itself wherever dpkg is installed (the
Linux CI runners, Debian, Ubuntu); the other tests run everywhere.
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


def dpkg_says(left: str, relation: str, right: str) -> bool:
    result = subprocess.run(["dpkg", "--compare-versions", left, relation, right], check=False)
    return result.returncode == 0


@pytest.mark.parametrize("version", ["0.4.0", "1.0", "2", "10.20.30.40"])
def test_a_final_version_is_packaged_as_it_is(version):
    assert build_deb.debian_version(version) == version


@pytest.mark.parametrize(
    ("version", "packaged"),
    [
        ("0.5.0a1", "0.5.0~a1"),
        ("0.5.0b2", "0.5.0~b2"),
        ("0.5.0rc1", "0.5.0~rc1"),
        ("1.0rc10", "1.0~rc10"),
        ("0.5.0a0", "0.5.0~a0"),
    ],
)
def test_a_pre_release_gets_the_tilde_debian_writes(version, packaged):
    assert build_deb.debian_version(version) == packaged


@pytest.mark.parametrize(
    "version",
    [
        # No Debian spelling that sorts as PEP 440 does.
        "0.5.0.dev1",
        "0.5.0.post1",
        "0.5.0+local",
        "0.5.0rc1.dev2",
        "0.5.0rc1.post1",
        "1!0.5.0",
        # Spellings PEP 440 accepts but normalises: the wheel would be named
        # 0.5.0rc1 and the package something else.
        "0.5.0-rc1",
        "0.5.0.rc1",
        "0.5.0RC1",
        "0.5.0c1",
        "0.5.0alpha1",
        "0.5.0rc",
        "0.5.0rc01",
        "0.05.0",
        "v0.5.0",
        # Not versions at all.
        "",
        "0.5.",
        "0.5.0~rc1",
        "0.5.0\n",
        "0.5.0 ",
    ],
)
def test_a_version_dpkg_cannot_sort_correctly_is_refused(version):
    with pytest.raises(build_deb.BuildError) as error:
        build_deb.debian_version(version)
    assert "0.5.0rc1" in str(error.value)  # the message shows what is accepted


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
    packaged = [build_deb.debian_version(version) for version in in_order]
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
    build_deb.check_metainfo(path, build_deb.debian_version("0.5.0rc1"))

    path = write_metainfo(tmp_path, "org.example.App", "0.5.0rc1")
    with pytest.raises(build_deb.BuildError, match=r"0\.5\.0~rc1"):
        build_deb.check_metainfo(path, build_deb.debian_version("0.5.0rc1"))


@needs_dpkg
def test_a_release_candidate_builds_a_package_that_upgrades_to_the_final(tmp_path, monkeypatch):
    """The whole build, for a version that is a pre-release.

    The wheel is put together from the source tree, so nothing is downloaded;
    the desktop entry and the metadata are copies whose newest release is the
    release candidate, as they would be in the commit that gets tagged.
    """
    version = "0.5.0rc1"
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
    monkeypatch.setattr(build_deb, "read_version", lambda: version)

    deb = build_deb.build(wheel, tmp_path / "out")

    assert deb.name == "install-os-in-usb_0.5.0~rc1_all.deb"
    field = subprocess.run(
        ["dpkg-deb", "--field", str(deb), "Version"],
        check=True,
        capture_output=True,
        text=True,
    )
    packaged = field.stdout.strip()
    assert packaged == "0.5.0~rc1"
    assert dpkg_says(packaged, "lt", "0.5.0")
    assert dpkg_says(packaged, "gt", "0.4.0")

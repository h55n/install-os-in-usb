"""Checks that the things the packages keep in several places still agree.

A release needs the same version in ``pyproject.toml``, in the package's
``__init__`` and in the newest AppStream ``<release>``; the AppImage and the
Windows build pin the same libraries in two files; the desktop metadata names
the publisher ``pyproject.toml`` names.  None of these can be generated from
one another without changing how the files are shipped, so they are compared
here, where a pull request that moves only one of them fails.

The workflow files are read as text on purpose: these tests run where the
project's own dependencies are installed and nothing else, so no YAML parser.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

from install_os_in_usb import __version__, resources

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
WORKFLOWS = ROOT / ".github" / "workflows"
METAINFO = PACKAGING / "linux" / f"{resources.APP_ID}.metainfo.xml"


def load_metadata():
    path = PACKAGING / "project_metadata.py"
    spec = importlib.util.spec_from_file_location("project_metadata", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


metadata = load_metadata()
project = metadata.load()


# --- one version


def test_the_package_reports_the_version_of_pyproject():
    """``--version`` prints ``__version__``; every package workflow compares
    that output with the version in pyproject.toml."""
    assert __version__ == project.version


def test_the_newest_appstream_release_is_this_version():
    """In the spelling AppStream sorts correctly, which is Debian's:
    0.5.0~rc1 for 0.5.0rc1.  The .deb builder refuses to build otherwise."""
    releases = ElementTree.parse(METAINFO).getroot().findall("releases/release")
    assert releases, "the metainfo file lists no release"
    assert releases[0].get("version") == project.debian_version


def test_the_appstream_releases_are_listed_newest_first():
    """Software centres take the first entry for the current version."""
    versions = [
        release.get("version")
        for release in ElementTree.parse(METAINFO).getroot().findall("releases/release")
    ]

    def key(version: str):
        # Enough for the versions this project can have: a tilde sorts
        # before the end of the version, numbers sort as numbers.
        release, _, stage = version.partition("~")
        numbers = tuple(int(part) for part in release.split("."))
        match = re.fullmatch(r"(a|b|rc)(\d+)", stage) if stage else None
        return (numbers, 0, match.group(1), int(match.group(2))) if match else (numbers, 1, "", 0)

    assert versions == sorted(versions, key=key, reverse=True)


# --- one publisher, one address


def test_the_desktop_metadata_names_the_publisher_and_the_address_of_pyproject():
    """The metainfo file is installed as it is, so it cannot be filled in at
    build time like the Debian control file; it is held to pyproject.toml here."""
    root = ElementTree.parse(METAINFO).getroot()
    assert root.findtext("developer/name") == project.publisher
    assert root.findtext("project_license") == project.license
    urls = {url.get("type"): url.text for url in root.findall("url")}
    assert urls["homepage"] == project.homepage
    for kind, address in urls.items():
        assert address.startswith(project.homepage), f"{kind}: {address}"


@pytest.mark.parametrize(
    "path",
    [
        "linux/deb/control.in",
        "linux/deb/copyright.in",
        "linux/deb/build_deb.py",
        "linux/appimage/build-appimage.sh",
        "windows/build.ps1",
        "windows/installer.iss",
        "windows/install-os-in-usb.spec",
    ],
)
def test_no_packaging_file_keeps_its_own_copy_of_the_publisher(path):
    """They take the name, the contact and the address from pyproject.toml
    through project_metadata.py; a literal copy here would drift from it."""
    text = (PACKAGING / path).read_text(encoding="utf-8-sig")
    for value in (project.publisher, project.contact, project.homepage):
        assert value not in text, f"{path} spells out {value!r}"


# --- one reader, one tag check


def packaging_sources() -> list[Path]:
    """Everything under packaging/ and .github/ that is a script or a workflow."""
    suffixes = {".py", ".sh", ".ps1", ".spec", ".iss", ".yml"}
    folders = (PACKAGING, ROOT / ".github")
    return sorted(
        path
        for folder in folders
        for path in folder.rglob("*")
        if path.is_file() and path.suffix in suffixes and "__pycache__" not in path.parts
    )


def files_containing(needle: str) -> list[str]:
    return [
        path.relative_to(ROOT).as_posix()
        for path in packaging_sources()
        if needle in path.read_text(encoding="utf-8-sig")
    ]


def test_pyproject_is_read_in_one_place():
    """Issue #39: six copies of the tomllib line, with different validation."""
    assert files_containing("tomllib") == ["packaging/project_metadata.py"]


def test_the_release_tag_is_checked_in_one_place():
    """Issue #39: four copies of the same shell."""
    assert files_containing("does not match the package version") == [
        "packaging/project_metadata.py"
    ]


def test_only_the_release_workflow_can_write_to_the_repository():
    writers = [
        path.name
        for path in sorted(WORKFLOWS.glob("*.yml"))
        if path.name.startswith(("package-", "release-"))
        and re.search(r"^\s+contents: write\s*$", path.read_text(encoding="utf-8"), re.MULTILINE)
    ]
    assert writers == ["release-packages.yml"]


# --- the same libraries in both bundles


def pins(path: Path) -> dict[str, str]:
    """``name==version`` lines of a requirements file, names lower-cased."""
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"([A-Za-z0-9_.-]+)==([^\s\\]+)", line)
        if match:
            found[match.group(1).lower()] = match.group(2)
    return found


REQUIREMENTS = {
    "AppImage": PACKAGING / "linux" / "appimage" / "requirements.txt",
    "Windows": PACKAGING / "windows" / "requirements.txt",
    "all three": PACKAGING / "build-requirements.txt",
    "PyPI": PACKAGING / "publish-requirements.txt",
}


@pytest.mark.parametrize("library", ["pyside6-essentials", "shiboken6"])
def test_the_appimage_and_the_windows_build_bundle_the_same_qt(library):
    """Different wheels, so different hashes are right; different versions
    would mean two programs under one version number."""
    appimage = pins(REQUIREMENTS["AppImage"])
    windows = pins(REQUIREMENTS["Windows"])
    assert library in appimage
    assert library in windows
    assert appimage[library] == windows[library]


def test_a_library_pinned_in_two_files_has_one_version():
    seen: dict[str, tuple[str, str]] = {}
    for where, path in REQUIREMENTS.items():
        for library, version in pins(path).items():
            if library in seen:
                assert seen[library][1] == version, (
                    f"{library} is {seen[library][1]} for {seen[library][0]} and {version} "
                    f"for {where}"
                )
            seen[library] = (where, version)
    assert "setuptools" in seen


def test_every_pin_carries_a_hash():
    for where, path in REQUIREMENTS.items():
        text = path.read_text(encoding="utf-8")
        libraries = len(pins(path))
        assert libraries
        assert text.count("--hash=sha256:") >= libraries, f"a pin without a hash for {where}"


# --- each workflow runs for its own package


def path_filter(workflow: str) -> list[str]:
    """The ``paths:`` of a workflow's pull_request trigger."""
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    block = re.search(
        r"^  pull_request:\n(?:    .*\n|\n)*?    paths:\n((?:      .*\n)+)", text, re.MULTILINE
    )
    assert block is not None, f"{workflow} has no paths filter"
    return re.findall(r'^      - "([^"]+)"$', block.group(1), re.MULTILINE)


def matches(pattern: str, path: str) -> bool:
    """GitHub's filter patterns, as far as these workflows use them: ``*``
    stops at a slash, ``**`` does not."""
    regex = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.fullmatch(regex, path) is not None


def workflows_for(path: str) -> set[str]:
    names = {
        "appimage": "package-linux-appimage.yml",
        "deb": "package-linux-deb.yml",
        "windows": "package-windows.yml",
        "native": "package-linux-native.yml",
    }
    return {
        name
        for name, workflow in names.items()
        if any(matches(pattern, path) for pattern in path_filter(workflow))
    }


EVERY = {"appimage", "deb", "windows", "native"}


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        # The program and its metadata go into every package.
        ("src/install_os_in_usb/gui/app.py", EVERY),
        ("pyproject.toml", EVERY),
        ("packaging/project_metadata.py", EVERY),
        ("packaging/build-requirements.txt", EVERY),
        (".github/actions/package-version/action.yml", EVERY),
        # Each package's own folder rebuilds that package only.
        ("packaging/linux/appimage/build-appimage.sh", {"appimage"}),
        # The pinned PySide6 is in the AppImage and in the .deb.
        ("packaging/linux/appimage/requirements.txt", {"appimage", "deb"}),
        ("packaging/linux/deb/control.in", {"deb"}),
        # The Fedora and Arch builder reuses the .deb builder's shared steps.
        ("packaging/linux/deb/build_deb.py", {"deb", "native"}),
        ("packaging/linux/native/PKGBUILD.in", {"native"}),
        ("packaging/linux/native/install-os-in-usb.spec.in", {"native"}),
        ("packaging/windows/installer.iss", {"windows"}),
        ("packaging/windows/requirements.txt", {"windows"}),
        (".github/workflows/package-linux-appimage.yml", {"appimage"}),
        (".github/workflows/package-linux-deb.yml", {"deb"}),
        (".github/workflows/package-windows.yml", {"windows"}),
        (".github/workflows/package-linux-native.yml", {"native"}),
        # The desktop files are in every Linux package.
        (f"packaging/linux/{resources.APP_ID}.metainfo.xml", {"appimage", "deb", "native"}),
        (f"packaging/linux/{resources.APP_ID}.desktop", {"appimage", "deb", "native"}),
        # The licence texts travel in the packages that bundle libraries, and
        # the GPL and Unicode texts in the Fedora and Arch packages, whose
        # policies want them in /usr/share/licenses. The .deb refers to
        # /usr/share/common-licenses.
        ("LICENSE", {"appimage", "windows", "native"}),
        ("THIRD-PARTY-LICENSES.md", {"appimage", "windows"}),
        ("licenses/LGPL-3.0.txt", {"appimage", "windows"}),
        ("licenses/Unicode-3.0.txt", {"appimage", "windows", "native"}),
        # Nothing a package contains.
        ("README.md", set()),
        ("CHANGELOG.md", set()),
        ("tests/test_gui.py", set()),
        ("docs/architecture.md", set()),
        (".github/workflows/ci.yml", set()),
    ],
)
def test_a_change_rebuilds_the_packages_it_goes_into(changed, expected):
    assert workflows_for(changed) == expected


# Files under packaging/ that go into no package: the PyPI workflow's build
# tools, and that workflow only runs by hand.
NOT_PACKAGED = {"packaging/publish-requirements.txt"}


def test_every_tracked_packaging_file_rebuilds_something():
    """A new file under packaging/ that no workflow watches would be changed
    without any package being rebuilt."""
    unwatched = [
        relative
        for path in sorted(PACKAGING.rglob("*"))
        if path.is_file()
        and "__pycache__" not in path.parts
        and (relative := path.relative_to(ROOT).as_posix()) not in NOT_PACKAGED
        and not workflows_for(relative)
    ]
    assert unwatched == []


def test_the_pypi_wheel_is_built_with_the_pinned_setuptools():
    """What pip installs from PyPI is built like the three packages."""
    text = (WORKFLOWS / "publish.yml").read_text(encoding="utf-8")
    for needed in (
        "--require-hashes",
        "-r packaging/build-requirements.txt",
        "-r packaging/publish-requirements.txt",
        "python -m build --no-isolation",
    ):
        assert needed in text, needed

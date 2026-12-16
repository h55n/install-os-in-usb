"""The download links in both READMEs point at the files of this version.

Every release so far is a beta published as a GitHub pre-release, and
GitHub's ``/releases/latest`` skips pre-releases: a link there lands on the
list of releases instead of a file.  So the READMEs link each file of the
current version directly, and these tests make a version bump that forgets
them fail instead of shipping a README whose downloads point at the past.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from install_os_in_usb import __version__

ROOT = Path(__file__).resolve().parents[1]
READMES = ("README.md", "README.it.md")
BASE = "https://github.com/hackinglabs-stack/install-os-in-usb/releases"
FILES = (
    f"install-os-in-usb-{__version__}-setup.exe",
    f"install-os-in-usb-{__version__}-windows-x64.zip",
    f"install-os-in-usb-{__version__}-x86_64.AppImage",
    f"install-os-in-usb_{__version__}_amd64.deb",
    f"install-os-in-usb-{__version__}-1.noarch.rpm",
    f"install-os-in-usb-{__version__}-1-any.pkg.tar.zst",
)


@pytest.fixture(params=READMES)
def readme(request) -> str:
    return (ROOT / request.param).read_text(encoding="utf-8")


def test_no_link_to_the_latest_release(readme):
    assert f"{BASE}/latest" not in readme


def test_every_package_of_this_version_is_linked_directly(readme):
    for name in FILES:
        assert f"{BASE}/download/v{__version__}/{name}" in readme, name


def test_no_download_link_points_at_another_version(readme):
    tags = set(re.findall(re.escape(BASE) + r"/(?:download|tag)/(v[^/)\s]+)", readme))
    assert tags == {f"v{__version__}"}

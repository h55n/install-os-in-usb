# PyInstaller spec for the Windows build of Install OS in USB.
#
# Run it through packaging/windows/build.ps1, which installs the project wheel
# into a clean build environment first.  PyInstaller then freezes the installed
# package rather than the source tree, so a file the wheel forgets is missing
# from the build as well, and the self-test of the frozen program notices.
#
# The result is a folder (onedir), not a single file: a one-file build unpacks
# itself into %TEMP% at every start, which is slow for a Qt program and is the
# pattern antivirus heuristics flag most.

import importlib.util
import re
from importlib.metadata import version as installed_version
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

HERE = Path(SPECPATH).resolve()  # noqa: F821 - defined by PyInstaller
ROOT = HERE.parents[1]
NAME = "install-os-in-usb"

# The version and the publisher come from pyproject.toml through the reader
# all three packages share.  Loaded from its file: "packaging" is a folder of
# scripts, and as a package on sys.path it would hide the library imported
# below under the same name.
_metadata = importlib.util.spec_from_file_location(
    "project_metadata", ROOT / "packaging" / "project_metadata.py"
)
project_metadata = importlib.util.module_from_spec(_metadata)
_metadata.loader.exec_module(project_metadata)
PROJECT = project_metadata.load()
VERSION = PROJECT.version

# The version resource is what Windows shows in the file's properties and what
# the release workflow checks; the frozen code reports its own __version__.
# All three have to agree, and a stale build environment would break that.
# Compared as versions, not strings: the wheel's metadata holds the normalized
# spelling (0.4.0rc1 for 0.4.0-rc1).
from packaging.version import Version  # noqa: E402

import install_os_in_usb  # noqa: E402

if not (
    Version(installed_version(NAME)) == Version(VERSION) == Version(install_os_in_usb.__version__)
):
    raise SystemExit(
        f"Version mismatch: pyproject.toml says {VERSION}, the installed wheel says "
        f"{installed_version(NAME)}, install_os_in_usb.__version__ says "
        f"{install_os_in_usb.__version__}.  Rebuild with packaging/windows/build.ps1."
    )


def numeric_version(text):
    """The four 16-bit numbers Windows wants: "0.4.0rc1" -> (0, 4, 0, 0)."""
    match = re.match(r"\d+(?:\.\d+){0,3}", text)
    if match is None:
        raise SystemExit(f"Cannot turn version {text!r} into a Windows file version")
    numbers = [int(part) for part in match.group().split(".")]
    return tuple(numbers + [0] * (4 - len(numbers)))


NUMBERS = numeric_version(VERSION)
VERSION_INFO = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
    kids=[
        StringFileInfo(
            [
                # 0409 = English (US), 04B0 = Unicode.
                StringTable(
                    "040904B0",
                    [
                        StringStruct("CompanyName", PROJECT.publisher),
                        StringStruct("FileDescription", "Install OS in USB"),
                        StringStruct("FileVersion", VERSION),
                        StringStruct("InternalName", NAME),
                        StringStruct(
                            "LegalCopyright",
                            f"Copyright (C) {PROJECT.publisher}. License: {PROJECT.license}",
                        ),
                        StringStruct("OriginalFilename", f"{NAME}.exe"),
                        StringStruct("ProductName", "Install OS in USB"),
                        StringStruct("ProductVersion", VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

a = Analysis(  # noqa: F821
    [str(HERE / "launcher.py")],
    # Several modules are imported lazily (inside functions); listing every
    # submodule makes sure none is left out.
    hiddenimports=collect_submodules("install_os_in_usb"),
    # The icon files, read at run time through importlib.resources.
    datas=collect_data_files("install_os_in_usb.resources"),
    # PySide6's __init__ imports QtNetwork only when a PySide6\openssl folder
    # exists, which a frozen build never has; the program itself does no
    # networking, so the QtNetwork module and its TLS plugins would be dead
    # weight.  (Qt6Network.dll itself stays: Qt's touch-input plugin links it.)
    excludes=["PySide6.QtNetwork"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    # A windowed program: no console window opens behind it.  --version and
    # --self-test still work; their result is the exit code.
    console=False,
    # Writing a whole disk needs administrator rights, so Windows asks for
    # them (UAC) before the program starts instead of the program failing
    # half-way.
    uac_admin=True,
    icon=str(ROOT / "src" / "install_os_in_usb" / "resources" / "icon.ico"),
    version=VERSION_INFO,
    # UPX-compressed Qt libraries break and look suspicious to antivirus.
    upx=False,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    name=NAME,
    upx=False,
)

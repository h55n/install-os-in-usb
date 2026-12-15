#!/usr/bin/env bash
# Build the Linux AppImage: install-os-in-usb-<version>-x86_64.AppImage
#
# The AppImage carries its own Python 3.12 and PySide6, so whoever runs it
# needs neither Python nor pip. It does not carry the programs the
# installation modes drive (qemu-system-x86_64 and the OVMF firmware, swtpm,
# parted, mkfs.*, unsquashfs, chroot, ...): they belong to the host, so they
# are looked up on PATH at run time exactly as with a pip install. Like any
# AppImage it also relies on the desktop's own system and graphics libraries
# (glib, zlib, zstd, fontconfig, freetype, libGL, libEGL, libxkbcommon, and
# libwayland-client on Wayland). On X11, Qt 6.5 and later also need the
# xcb-util libraries; a stock Ubuntu 22.04 lacks libxcb-cursor0, and without
# it Qt stops with "could not load the Qt platform plugin xcb". The Debian and
# Ubuntu packages are: libxcb-cursor0 libxcb-icccm4 libxcb-image0
# libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 libxcb-util1 libxcb-xkb1
# libxkbcommon-x11-0.
#
# Usage:
#   packaging/linux/appimage/build-appimage.sh [OUTPUT_DIR]
#   packaging/linux/appimage/build-appimage.sh --repack APPDIR [OUTPUT_FILE]
#
#   OUTPUT_DIR  where the AppImage is written; default: dist/ in the repository
#   WORK_DIR    (environment) downloads, pip cache and AppDir; default:
#               build/appimage in the repository. It must be on a Linux
#               filesystem that keeps permissions and symlinks, so under WSL
#               not on /mnt/c.
#
#   --repack    builds nothing: packs APPDIR as it is, with the same pinned
#               appimagetool and runtime. APPDIR is the squashfs-root folder
#               that "<the AppImage> --appimage-extract" unpacks, after you
#               changed what you wanted in it. This is how the bundled Qt
#               libraries are replaced, a right the LGPL gives whoever
#               receives the AppImage (see THIRD-PARTY-LICENSES.md).
#               OUTPUT_FILE defaults to
#               install-os-in-usb-repacked-x86_64.AppImage in the current
#               folder.
#
# Needs x86_64 Linux with bash, curl, sha256sum, tar, zstd and file
# (appimagetool refuses to start without it), and network access. CI builds on
# Ubuntu 22.04: see .github/workflows/package-linux-appimage.yml.
#
# What it does:
#   1. downloads a relocatable CPython, appimagetool and the AppImage runtime,
#      each pinned to one release and checked against its sha256;
#   2. unpacks Python into AppDir/usr/python and installs PySide6-Essentials
#      (hash-pinned in requirements.txt) and the project's wheel into it. The
#      wheel is built with the setuptools hash-pinned in
#      packaging/build-requirements.txt, which is removed again afterwards;
#   3. removes what only a developer would use (pip, Tk, headers, Qt Designer);
#   4. adds AppRun, the desktop entry, the AppStream metadata, the icons and
#      the licence texts, those of the Python build included;
#   5. packs the AppDir with appimagetool.
set -euo pipefail
umask 022

# Python comes from python-build-standalone rather than from python-appimage's
# prebuilt AppImages: python-appimage publishes each Python line under a
# single moving release ("python3.12") and replaces its files at every patch
# release, so a pinned download would disappear with the next CPython update.
# python-build-standalone's releases are immutable and come with SHA256SUMS.
# Its builds are relocatable and need glibc 2.17; the AppImage's actual glibc
# floor is set by the PySide6 wheels (see requirements.txt).
#
# To update a download, change its version and its sha256 together. The
# sha256 values are the digests GitHub lists for each release asset; for
# Python they also appear in the release's SHA256SUMS file. Moving to another
# Python minor version needs nothing else: the paths below follow
# PYTHON_VERSION and AppRun starts bin/python3.
PYTHON_RELEASE=20261211
PYTHON_VERSION=3.12.16
PYTHON_SHA256=cd332a11067f6b347839bc5f88a350b0bc00437a1e1db7629d66e03a7d4fba56
# The "full" archive of the same build. Nothing in it runs or ships except
# its python/licenses folder: the interpreter has OpenSSL, SQLite, libffi,
# ncurses and a dozen more libraries linked into it, and the archive unpacked
# above carries the licence of CPython alone.
PYTHON_FULL_SHA256=92d5f5b5020b6e55685ed5893cd5d8701ee948a4da940cfaac7f9532214dd861
PYTHON_MINOR=${PYTHON_VERSION%.*}
APPIMAGETOOL_VERSION=1.9.1
APPIMAGETOOL_SHA256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
# appimagetool would otherwise download the runtime it embeds from the
# runtime project's moving "continuous" release at every build.
RUNTIME_RELEASE=20251108
RUNTIME_SHA256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

APP_ID=io.github.hackinglabs_stack.InstallOsInUsb

die() {
    echo "error: $*" >&2
    exit 1
}

[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = x86_64 ] \
    || die "the AppImage can only be built on x86_64 Linux"

repack=
tools="curl sha256sum tar zstd file"
if [ "${1:-}" = --repack ]; then
    [ $# -ge 2 ] && [ $# -le 3 ] && [ -n "$2" ] \
        || die "usage: $(basename -- "$0") --repack APPDIR [OUTPUT_FILE]"
    repack=$2
    shift 2
    # Nothing is unpacked or built, so the archive tools are not needed.
    tools="curl sha256sum file"
fi
for tool in $tools; do
    command -v "$tool" >/dev/null || die "$tool is needed but was not found on PATH"
done

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd -- "$script_dir/../../.." && pwd)
linux_dir="$repo/packaging/linux"
resources="$repo/src/install_os_in_usb/resources"

work=${WORK_DIR:-$repo/build/appimage}
mkdir -p -- "$work/downloads"
work=$(cd -- "$work" && pwd)
downloads="$work/downloads"
appdir="$work/AppDir"

# fetch URL SHA256 FILE: download once, then check the file on every run, so a
# truncated or tampered copy is caught even when it comes from an earlier run.
fetch() {
    local url=$1 sha256=$2 file=$3
    if [ ! -f "$file" ]; then
        echo "Downloading $url"
        curl --fail --location --silent --show-error --retry 3 --output "$file.part" "$url"
        mv -- "$file.part" "$file"
    fi
    if ! echo "$sha256  $file" | sha256sum --check --status; then
        rm -f -- "$file"
        die "$(basename -- "$file") does not match its pinned sha256 (from $url)"
    fi
}

python_tgz="$downloads/cpython-$PYTHON_VERSION+$PYTHON_RELEASE-install_only_stripped.tar.gz"
python_full="$downloads/cpython-$PYTHON_VERSION+$PYTHON_RELEASE-full.tar.zst"
appimagetool="$downloads/appimagetool-$APPIMAGETOOL_VERSION-x86_64.AppImage"
runtime="$downloads/runtime-$RUNTIME_RELEASE-x86_64"

fetch_packer() {
    fetch "https://github.com/AppImage/appimagetool/releases/download/$APPIMAGETOOL_VERSION/appimagetool-x86_64.AppImage" \
        "$APPIMAGETOOL_SHA256" "$appimagetool"
    fetch "https://github.com/AppImage/type2-runtime/releases/download/$RUNTIME_RELEASE/runtime-x86_64" \
        "$RUNTIME_SHA256" "$runtime"
}

# pack APPDIR OUTPUT [VERSION]: turn the folder into an AppImage. With a
# VERSION, appimagetool also writes it into the folder's desktop entry.
pack() {
    local from=$1 to=$2 version=${3:-}
    local tool_dir="$work/appimagetool"
    local -a settings=(ARCH=x86_64)
    [ -z "$version" ] || settings+=("VERSION=$version")
    echo "Packing the AppImage"
    rm -rf -- "$tool_dir"
    mkdir -p -- "$tool_dir"
    chmod +x "$appimagetool"
    # Unpacked rather than run directly: CI runners and containers have no FUSE.
    (cd "$tool_dir" && "$appimagetool" --appimage-extract >/dev/null)
    rm -f -- "$to"
    # appimagetool validates the desktop entry with its bundled
    # desktop-file-validate. Its AppStream check only looks for the legacy
    # <id>.appdata.xml file name, so with our <id>.metainfo.xml it would just
    # warn that the metadata is missing: the check is switched off explicitly
    # instead.
    env "${settings[@]}" "$tool_dir/squashfs-root/AppRun" \
        --no-appstream --runtime-file "$runtime" "$from" "$to"
    echo "Built $to ($(du -h -- "$to" | cut -f1))"
}

if [ -n "$repack" ]; then
    [ -d "$repack" ] || die "$repack is not a folder"
    repack=$(cd -- "$repack" && pwd)
    [ -f "$repack/AppRun" ] && [ -d "$repack/usr" ] \
        || die "$repack is not an unpacked AppImage: it has no AppRun or no usr folder"
    output=${1:-install-os-in-usb-repacked-x86_64.AppImage}
    mkdir -p -- "$(dirname -- "$output")"
    output="$(cd -- "$(dirname -- "$output")" && pwd)/$(basename -- "$output")"
    fetch_packer
    # No VERSION: the desktop entry in the folder already says which version
    # of the program this is.
    pack "$repack" "$output"
    exit 0
fi

output_dir=${1:-$repo/dist}
mkdir -p -- "$output_dir"
output_dir=$(cd -- "$output_dir" && pwd)

fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PYTHON_RELEASE/cpython-$PYTHON_VERSION%2B$PYTHON_RELEASE-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz" \
    "$PYTHON_SHA256" "$python_tgz"
fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PYTHON_RELEASE/cpython-$PYTHON_VERSION%2B$PYTHON_RELEASE-x86_64-unknown-linux-gnu-pgo%2Blto-full.tar.zst" \
    "$PYTHON_FULL_SHA256" "$python_full"
fetch_packer

echo "Preparing the AppDir in $appdir"
rm -rf -- "$appdir"
mkdir -p -- "$appdir/usr"
# Same owner and modes whether the build runs as root or not.
tar -xzf "$python_tgz" -C "$appdir/usr" --no-same-owner --no-same-permissions
py_root="$appdir/usr/python"
python="$py_root/bin/python$PYTHON_MINOR"
stdlib="$py_root/lib/python$PYTHON_MINOR"
site="$stdlib/site-packages"
[ -x "$python" ] && [ -L "$py_root/bin/python3" ] \
    || die "the Python archive did not unpack to usr/python/bin/python$PYTHON_MINOR"

# -I keeps the build's own Python environment (PYTHONPATH, user site) out of
# the bundled interpreter. The pip cache lives in the work folder so a rebuild
# does not download PySide6 again and nothing is left in the home folder.
export PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1 PIP_ROOT_USER_ACTION=ignore
export PIP_CACHE_DIR="$work/pip-cache"
bundled_pip() {
    "$python" -I -m pip "$@"
}

# The version, read and checked where all three packages read it.
version=$("$python" -I "$repo/packaging/project_metadata.py" version)
echo "Building install-os-in-usb $version"

# The build backend comes from the pinned file rather than from pip's build
# isolation, which would download whatever setuptools is newest today into a
# file that is then run as root.
bundled_pip install --no-warn-script-location --only-binary=:all: --require-hashes \
    --requirement "$repo/packaging/build-requirements.txt"

# pip builds the wheel inside the source tree, and setuptools reuses what an
# earlier build left in build/lib: a module deleted since then would still end
# up in the wheel.
rm -rf -- "$work/wheel" "$repo/build/lib" "$repo"/build/bdist.*
bundled_pip wheel --no-deps --no-build-isolation --wheel-dir "$work/wheel" "$repo"
wheel=$(find "$work/wheel" -maxdepth 1 -name "install_os_in_usb-$version-*.whl" -print -quit)
[ -n "$wheel" ] || die "pip did not produce a wheel for version $version"

bundled_pip install --no-warn-script-location --only-binary=:all: --require-hashes \
    --requirement "$script_dir/requirements.txt"
# --no-deps: the wheel asks for the PySide6 meta-package, whose Addons half the
# program does not use; PySide6-Essentials is already in place.
bundled_pip install --no-warn-script-location --no-deps "$wheel"

# python-build-standalone links OpenSSL, SQLite, libffi, ncurses and more into
# the interpreter. Their licences are not in the tree unpacked above, which
# has CPython's LICENSE.txt and nothing else of the kind (its share/ folder,
# removed below, holds man pages and terminfo); searching that tree found
# only pip's own licence files, and pip does not ship. Upstream keeps them in
# python/licenses of the full archive, one file per library, CPython's
# included. If a later release moves them, tar finds nothing and the build
# stops here instead of shipping without them.
py_licenses="$work/python-licenses"
rm -rf -- "$py_licenses"
mkdir -p -- "$py_licenses"
zstd --decompress --stdout -- "$python_full" |
    tar -x -C "$py_licenses" --strip-components=2 --no-same-owner --no-same-permissions \
        --wildcards 'python/licenses/*'
[ -s "$py_licenses/LICENSE.cpython.txt" ] \
    || die "the full Python archive has no python/licenses/LICENSE.cpython.txt"
echo "Took $(find "$py_licenses" -type f | wc -l) licence files from the Python build"

echo "Removing what the running program never loads"
# pip is of no use inside a read-only image, and the scripts it wrote to bin/
# start with #! lines that point into this build folder. AppRun only needs
# the interpreter and its python3 link. setuptools was only there to build
# the wheel.
bundled_pip uninstall --yes setuptools pip
find "$py_root/bin" -mindepth 1 ! -name "python$PYTHON_MINOR" ! -name python3 -delete
# Tk, IDLE and turtle (the interface is Qt); libpython, which is only for
# embedding since the python executable is linked statically; headers,
# pkg-config files, man pages and config-3.x, which only build extensions.
rm -rf -- "$py_root/include" "$py_root/share" "$py_root/lib/pkgconfig" \
    "$py_root"/lib/libpython3* "$py_root"/lib/libtcl* \
    "$py_root"/lib/tcl[0-9]* "$py_root"/lib/tk[0-9]* \
    "$py_root"/lib/itcl[0-9]* "$py_root"/lib/thread[0-9]* \
    "$stdlib/config-$PYTHON_MINOR"-* "$stdlib"/lib-dynload/_tkinter.* "$stdlib/turtle.py" \
    "$stdlib/idlelib" "$stdlib/tkinter" "$stdlib/turtledemo" \
    "$stdlib/ensurepip" "$stdlib/lib2to3"
# PySide6's developer tools (Designer, Linguist, Assistant, the QML language
# server and linters, the code generators in Qt/libexec), the material for
# building bindings (headers, typesystems, glue code, metatypes), the Designer
# plugins and the type stubs for editors.
qt_pkg="$site/PySide6"
rm -rf -- "$qt_pkg"/{designer,assistant,linguist,lrelease,lupdate,qmlformat,qmllint,qmlls} \
    "$qt_pkg"/{include,typesystems,glue,scripts} \
    "$qt_pkg/Qt/libexec" "$qt_pkg/Qt/metatypes" "$qt_pkg/Qt/plugins/designer"
find "$site/PySide6" "$site/shiboken6" -name '*.pyi' -delete

# The image is read-only, so Python cannot cache bytecode at run time: without
# this, every start would compile the standard library again in memory. pip
# already compiled the packages it installed.
"$python" -I -m compileall -q -j 0 "$stdlib"

echo "Adding the launcher, desktop entry, metadata and icons"
install -Dm755 "$script_dir/AppRun" "$appdir/AppRun"
install -Dm644 "$linux_dir/$APP_ID.desktop" "$appdir/usr/share/applications/$APP_ID.desktop"
install -Dm644 "$linux_dir/$APP_ID.metainfo.xml" "$appdir/usr/share/metainfo/$APP_ID.metainfo.xml"
install -Dm644 "$resources/icon-256.png" "$appdir/usr/share/icons/hicolor/256x256/apps/$APP_ID.png"
install -Dm644 "$resources/icon.svg" "$appdir/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
# appimagetool, AppImageLauncher and appimaged read the entry and the icon
# from the top of the AppDir.
install -m644 "$linux_dir/$APP_ID.desktop" "$appdir/$APP_ID.desktop"
install -m644 "$resources/icon-256.png" "$appdir/$APP_ID.png"
ln -s "$APP_ID.png" "$appdir/.DirIcon"

# GPLv3 section 4 and LGPLv3 section 4(d): this image carries Qt, PySide6 and
# CPython inside it, so their licences have to travel with it.  A user who
# only ever receives the AppImage has no other copy.
echo "Adding the licence texts"
doc="$appdir/usr/share/doc/install-os-in-usb"
install -Dm644 "$repo/LICENSE" "$doc/LICENSE"
install -Dm644 "$repo/THIRD-PARTY-LICENSES.md" "$doc/THIRD-PARTY-LICENSES.md"
install -Dm644 "$repo/licenses/LGPL-3.0.txt" "$doc/LGPL-3.0.txt"
# The time zone table inside the program is Unicode CLDR data.
install -Dm644 "$repo/licenses/Unicode-3.0.txt" "$doc/Unicode-3.0.txt"
install -d "$doc/python"
install -m644 "$py_licenses"/* "$doc/python/"

pack "$appdir" "$output_dir/install-os-in-usb-$version-x86_64.AppImage" "$version"

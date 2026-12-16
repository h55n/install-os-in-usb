#!/usr/bin/env python3
"""Regenerate ``src/install_os_in_usb/backends/windows_zones.py``.

Windows names its time zones in its own way ("W. Europe Standard Time"); the
form and every Linux system use the IANA names ("Europe/Rome").  The mapping
is put together from three sources, each pinned to a release and to the
SHA-256 of every file read from it:

* Unicode CLDR ``common/supplemental/windowsZones.xml`` maps each Windows zone
  to the IANA zones it covers - under the names CLDR calls canonical, which
  are often the old ones ("Asia/Calcutta", "Europe/Kiev");
* Unicode CLDR ``common/bcp47/timezone.xml`` lists, for every zone, the names
  it has had ("Asia/Calcutta Asia/Kolkata");
* the IANA tz database itself, for the names CLDR's lists leave out and the
  database links to a zone that is mapped ("Mexico/General" is
  "America/Mexico_City").

The tz database is also the yardstick: every name in the pinned release must
come out with a Windows zone, or be listed in :data:`NO_WINDOWS_ZONE` with the
reason.  If not, nothing is written.  That check lives here, against a pinned
release, and not in the test suite against whatever tz database the machine
running the tests happens to have: a zone IANA created last month is no
reason for somebody's checkout to turn red.

To move to newer data, change the two releases below, then::

    python packaging/update_windows_zones.py --print-pins   # paste into PINS
    python packaging/update_windows_zones.py

and commit the result.  CLDR is Copyright (c) Unicode, Inc. and used under the
Unicode License v3, which is ``licenses/Unicode-3.0.txt`` and is copied into
the generated module; the tz database is in the public domain.
"""

from __future__ import annotations

import hashlib
import sys
import textwrap
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

CLDR_RELEASE = "release-49"
TZ_RELEASE = "2026f"

CLDR = "https://raw.githubusercontent.com/unicode-org/cldr/{release}/common/"
TZ = "https://raw.githubusercontent.com/eggert/tz/{release}/"
WINDOWS_ZONES = "supplemental/windowsZones.xml"
ALIASES = "bcp47/timezone.xml"
# The source files of the tz database that declare zones and links.
TZ_FILES = (
    "africa", "antarctica", "asia", "australasia", "europe", "northamerica",
    "southamerica", "etcetera", "backward", "factory",
)

# SHA-256 of every file read, at the releases above (--print-pins writes this).
PINS: dict[str, str] = {
    "release-49/supplemental/windowsZones.xml":
        "5f902f94106a396cb7774f0b0e1ca4dfecb686494045350c0b4935d378e3913b",
    "release-49/bcp47/timezone.xml":
        "1f63924aba623465ad487bc3452bdc269f01fa787477610f8f526e9ad25efcae",
    "2026f/africa":
        "f2851d4be4a4925cbdc9d56e10d780bccadb89d6ffb9aed78c3e35f97c200aed",
    "2026f/antarctica":
        "e410ad71c9450828c592d21419301d41ac79ce50159fd0ac2d6c5031cb6bdfe6",
    "2026f/asia":
        "02b69728085f6b0c999da70de2f1f9a2d8952b533a450d53bb41e03eb7d0e92e",
    "2026f/australasia":
        "846ba455578e3e0f9eb850f05be3cc06d02ff51bbe4b726f755be9dc765f16c9",
    "2026f/europe":
        "fec11bf6c6bd0619a8777bbdaa2ecd184fde291cb4b97efa87d334c7145ba3c2",
    "2026f/northamerica":
        "da7366f6e0862ed15cb787dd056dca3a255df2ec50d19ff0a9f54eeb1562083a",
    "2026f/southamerica":
        "df4f2ae71a6980a76038f51bfc4cdaaca9af5ba8799df0b5bc73283db68c8cd6",
    "2026f/etcetera":
        "7281f095b42c13c4ae36b8bcba884e81dbb38127221fc1d9805c4dbf852487db",
    "2026f/backward":
        "b8296b9ef1ece72d813878132c0f17e2c52b26af6004eeb9c37d049b64cd9401",
    "2026f/factory":
        "ae2ec1d36dabf79a69cb7dd4fb6fd9168d05fc8cfd31aee2dd19e4f18beb9885",
}

# Zones the tz database keeps for compatibility, which CLDR lists but gives no
# Windows zone: US time with daylight saving, under its POSIX-style name.
# Each takes the Windows zone of the place whose clock it has always shown.
SAME_CLOCK_AS: dict[str, str] = {
    "EST5EDT": "America/New_York",
    "CST6CDT": "America/Chicago",
    "MST7MDT": "America/Denver",
    "PST8PDT": "America/Los_Angeles",
}

# Names of the tz database with no Windows zone, and why.  Anything else left
# without one stops the generation.
NO_WINDOWS_ZONE: dict[str, str] = {
    "Antarctica/Troll": "Windows has no zone for the Troll research station",
    "Factory": "not a place: the zone of a system whose zone was never set",
}

REPOSITORY = Path(__file__).resolve().parent.parent
OUTPUT = REPOSITORY / "src" / "install_os_in_usb" / "backends" / "windows_zones.py"
LICENCE = REPOSITORY / "licenses" / "Unicode-3.0.txt"
LINE = 100


def sources() -> dict[str, str]:
    """``{pin key: URL}`` for every file this script reads."""
    files = {
        f"{CLDR_RELEASE}/{path}": CLDR.format(release=CLDR_RELEASE) + path
        for path in (WINDOWS_ZONES, ALIASES)
    }
    files.update(
        {f"{TZ_RELEASE}/{name}": TZ.format(release=TZ_RELEASE) + name for name in TZ_FILES}
    )
    return files


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def fetch_all(verify: bool) -> dict[str, bytes]:
    """Download every source; with ``verify``, refuse one that is not as pinned."""
    data = {}
    for key, url in sources().items():
        content = download(url)
        digest = hashlib.sha256(content).hexdigest()
        if verify and PINS.get(key) != digest:
            raise SystemExit(
                f"{url}\n  is not the file this script was written against"
                f" (sha256 {digest}, pinned {PINS.get(key, 'nothing')}).\n"
                "  If the releases were changed on purpose, run --print-pins first."
            )
        data[key] = content
    return data


def windows_zones(root: ET.Element) -> dict[str, str]:
    """``{IANA name: Windows zone}`` exactly as windowsZones.xml gives it."""
    mapping: dict[str, str] = {}
    for zone in root.iter("mapZone"):
        for name in zone.attrib["type"].split():
            known = mapping.setdefault(name, zone.attrib["other"])
            if known != zone.attrib["other"]:
                raise SystemExit(f"{name} is in two Windows zones: {known}, {zone.attrib['other']}")
    return mapping


def alias_groups(root: ET.Element) -> list[list[str]]:
    """Every set of names CLDR knows for one zone."""
    groups = []
    for key in root.iter("key"):
        if key.attrib.get("name") != "tz":
            continue
        for zone in key.iter("type"):
            names = zone.attrib.get("alias", "").split()
            if zone.attrib.get("iana"):
                names.append(zone.attrib["iana"])
            if names:
                groups.append(names)
    return groups


def with_aliases(mapping: dict[str, str], groups: list[list[str]]) -> dict[str, str]:
    complete = dict(mapping)
    for names in groups:
        found = {mapping[name] for name in names if name in mapping}
        if len(found) > 1:
            raise SystemExit(f"{names} are in more than one Windows zone: {sorted(found)}")
        for windows in found:
            for name in names:
                complete.setdefault(name, windows)
    return complete


def tz_names_and_links(files: list[str]) -> tuple[set[str], dict[str, str]]:
    """Every name in the tz database, and ``{link name: what it links to}``."""
    names: set[str] = set()
    links: dict[str, str] = {}
    for text in files:
        for raw in text.splitlines():
            # "Zone NAME ..." and "Link TARGET NAME"; a "#" starts a comment.
            match raw.split("#", 1)[0].split():
                case ["Zone", name, *_]:
                    names.add(name)
                case ["Link", target, name, *_]:
                    links[name] = target
                    names.update((target, name))
    return names, links


def with_links(mapping: dict[str, str], links: dict[str, str]) -> dict[str, str]:
    """Give a link the zone of what it links to, and the other way round."""
    complete = dict(mapping)
    changed = True
    while changed:  # a link can point at a link
        changed = False
        for name, target in links.items():
            for missing, known in ((name, target), (target, name)):
                if missing not in complete and known in complete:
                    complete[missing] = complete[known]
                    changed = True
    return complete


def check_complete(mapping: dict[str, str], names: set[str]) -> None:
    unmapped = names - set(mapping)
    surprises = sorted(unmapped - set(NO_WINDOWS_ZONE))
    stale = sorted(set(NO_WINDOWS_ZONE) - unmapped)
    if surprises or stale:
        raise SystemExit(
            f"tz {TZ_RELEASE} and CLDR {CLDR_RELEASE} no longer agree with NO_WINDOWS_ZONE.\n"
            f"  without a Windows zone and not listed: {surprises}\n"
            f"  listed, but they have one now (or are gone): {stale}\n"
            "Nothing was written."
        )


def render(mapping: dict[str, str]) -> str:
    by_windows: dict[str, list[str]] = {}
    for name, windows in mapping.items():
        by_windows.setdefault(windows, []).append(name)
    entries = []
    for windows in sorted(by_windows):
        names = " ".join(sorted(by_windows[windows]))
        one_line = f'    "{windows}": "{names}",'
        if len(one_line) <= LINE:
            entries.append(one_line)
            continue
        # Every piece but the last ends with the space that separates names.
        chunks = textwrap.wrap(names, LINE - 12, break_long_words=False, break_on_hyphens=False)
        pieces = [f'        "{chunk} "' for chunk in chunks[:-1]] + [f'        "{chunks[-1]}"']
        entries.append(f'    "{windows}": (\n' + "\n".join(pieces) + "\n    ),")
    places = sorted(name for name in NO_WINDOWS_ZONE if "/" in name)
    without = "\n".join(f'    "{name}",  # {NO_WINDOWS_ZONE[name]}' for name in places)
    licence = textwrap.indent(LICENCE.read_text(encoding="utf-8").strip(), "    ")
    licence = "\n".join(line.rstrip() for line in licence.splitlines())
    return f'''"""IANA time zone names and the Windows time zone each one belongs to.

Generated by ``packaging/update_windows_zones.py``.  Do not edit it by hand:
run the script again.

{len(mapping)} names in {len(by_windows)} Windows zones, from Unicode CLDR {CLDR_RELEASE}
(``windowsZones.xml``, joined with the alias list in ``bcp47/timezone.xml``)
and the links of the IANA tz database {TZ_RELEASE}.  Every name in that release of
the tz database is here, or in ``NO_WINDOWS_ZONE``.

The tz database is in the public domain.  The CLDR data is used under the
Unicode License v3, whose copyright and permission notice follows, as that
licence asks:

{licence}
"""

from __future__ import annotations

# Windows zone -> the IANA names it covers, separated by spaces.
_BY_WINDOWS_ZONE: dict[str, str] = {{
{chr(10).join(entries)}
}}

WINDOWS_TIME_ZONES: dict[str, str] = {{
    name: windows for windows, names in _BY_WINDOWS_ZONE.items() for name in names.split()
}}

# Places in the tz database that Windows has no time zone for.
NO_WINDOWS_ZONE: frozenset[str] = frozenset({{
{without}
}})
'''


def main(argv: list[str]) -> int:
    if argv[1:] == ["--print-pins"]:
        print("PINS: dict[str, str] = {")
        for key, content in fetch_all(verify=False).items():
            print(f'    "{key}":\n        "{hashlib.sha256(content).hexdigest()}",')
        print("}")
        return 0
    if argv[1:]:
        raise SystemExit(__doc__)
    data = fetch_all(verify=True)
    cldr = with_aliases(
        windows_zones(ET.fromstring(data[f"{CLDR_RELEASE}/{WINDOWS_ZONES}"])),
        alias_groups(ET.fromstring(data[f"{CLDR_RELEASE}/{ALIASES}"])),
    )
    names, links = tz_names_and_links(
        [data[f"{TZ_RELEASE}/{name}"].decode("utf-8") for name in TZ_FILES]
    )
    mapping = with_links(cldr, {**links, **SAME_CLOCK_AS})
    check_complete(mapping, names)
    OUTPUT.write_text(render(mapping), encoding="utf-8", newline="\n")
    print(f"{OUTPUT}: {len(mapping)} names (CLDR {CLDR_RELEASE}, tz {TZ_RELEASE})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

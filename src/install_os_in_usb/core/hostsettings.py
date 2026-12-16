"""This machine's own time zone and language, to start the form from.

The form used to start from Rome and Italian for everybody.  Whoever makes
the drive is nearly always who will use it, or sits next to them, so this
machine's settings are the better first guess; the fields stay editable.

Every function answers ``""`` when it cannot tell or when the answer is not
something the offline modes accept, and the form then keeps its fixed
defaults.  A language must suit both of them, with one exception kept on
purpose: a Windows tag with no glibc spelling (``sr-Latn-RS``) only suits the
Windows one, which is the only offline mode a Windows machine runs.  Nothing
here starts a program.
"""

from __future__ import annotations

import contextlib
import os
import platform
from collections.abc import Mapping

from install_os_in_usb.backends import linux_offline, unattend
from install_os_in_usb.backends.base import OFFERED_TIME_ZONES, BackendError
from install_os_in_usb.backends.windows_zones import WINDOWS_TIME_ZONES

_ZONEINFO = "/zoneinfo/"
_LOCALTIME = "/etc/localtime"
_ETC_TIMEZONE = "/etc/timezone"
# The registry value that names the zone Windows is set to, in Windows' words.
_TIME_ZONE_KEY = r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation"
_LOCALE_NAME_MAX_LENGTH = 85
# The variables glibc reads for the language, the one that wins first.
_LOCALE_VARIABLES = ("LC_ALL", "LC_MESSAGES", "LANG")
# The glibc modifier that only ever chose a codeset (ISO-8859-15, for the euro).
_EURO_MODIFIER = "euro"


# ----------------------------------------------------------------------
# Time zone
# ----------------------------------------------------------------------
def posix_time_zone(environ: Mapping[str, str], etc_timezone: str, localtime: str) -> str:
    """The IANA name a POSIX system is set to, from the places it is kept.

    ``TZ`` overrides the system setting for the process; ``/etc/timezone``
    (Debian) holds the name; ``/etc/localtime`` is a link into the zoneinfo
    directory, whose target ends with the name.  The first that names a zone
    this program can translate wins.
    """
    candidates = [
        environ.get("TZ", "").lstrip(":"),
        etc_timezone.strip().splitlines()[0].strip() if etc_timezone.strip() else "",
        localtime.replace("\\", "/").partition(_ZONEINFO)[2],
    ]
    return next((name for name in candidates if name in WINDOWS_TIME_ZONES), "")


def iana_for_windows_zone(windows_zone: str) -> str:
    """An IANA name for a Windows time zone, preferring one the form offers.

    A Windows zone covers many places ("W. Europe Standard Time" is Rome,
    Berlin, Stockholm...), and which of them stands for it makes no difference
    to the clock of a drive made from here: they translate back to that same
    Windows zone.
    """
    for name in OFFERED_TIME_ZONES:
        if WINDOWS_TIME_ZONES.get(name) == windows_zone:
            return name
    places = sorted(
        name
        for name, zone in WINDOWS_TIME_ZONES.items()
        if zone == windows_zone and "/" in name and not name.startswith("Etc/")
    )
    return places[0] if places else ""


def _read(path: str) -> str:
    try:
        with open(path, encoding="ascii", errors="replace") as handle:
            return handle.read(256)
    except OSError:
        return ""


def _registry_time_zone() -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _TIME_ZONE_KEY) as key:
            return str(winreg.QueryValueEx(key, "TimeZoneKeyName")[0]).strip("\x00 ")
    except OSError:
        return ""


def time_zone() -> str:
    """This machine's time zone as an IANA name, or ``""``."""
    if platform.system() == "Windows":
        return iana_for_windows_zone(_registry_time_zone())
    return posix_time_zone(os.environ, _read(_ETC_TIMEZONE), os.path.realpath(_LOCALTIME))


# ----------------------------------------------------------------------
# Language
# ----------------------------------------------------------------------
def posix_locale(environ: Mapping[str, str]) -> str:
    """The glibc locale the environment asks for, or ``""`` for C and friends.

    It comes back in the form's spelling (:func:`form_spelling`), so that the
    form selects the entry it already has instead of adding a near-duplicate.
    """
    for variable in _LOCALE_VARIABLES:
        value = environ.get(variable, "").strip()
        if value:
            value = form_spelling(value)
            return value if _is_usable(value) else ""
    return ""


def form_spelling(locale: str) -> str:
    """A glibc locale the way the form's list writes it: ``it_IT.utf8`` -> ``it_IT.UTF-8``.

    The list spells every entry ``language_TERRITORY.UTF-8``.  ``it_IT.utf8``,
    which is how ``locale -a`` lists it, is that same locale.  ``de_DE`` with
    no codeset, or ``de_DE.ISO-8859-1``, is the old 8-bit one, which nobody
    installing a system today wants: what this machine's setting is telling
    is the language and the country.  ``@euro`` only ever chose ISO-8859-15,
    so it goes too; any other modifier stays, after the codeset, which is
    where glibc writes it: ``sr_RS@latin`` -> ``sr_RS.UTF-8@latin``.
    """
    name, at, modifier = locale.partition("@")
    if modifier.lower() == _EURO_MODIFIER:
        at = modifier = ""
    return f"{name.partition('.')[0]}.UTF-8{at}{modifier}"


def locale_from_windows(tag: str) -> str:
    """A Windows language tag in the form the fields use.

    ``it-IT`` becomes ``it_IT.UTF-8``, the spelling of the list the form
    offers; a tag with a script or a variant (``sr-Latn-RS``) has no such
    spelling and is kept as Windows writes it, which the offline Windows mode
    takes as it is.
    """
    tag = tag.strip()
    language, _, region = tag.partition("-")
    if "-" not in region and language.isalpha() and region.isalnum():
        glibc = f"{language}_{region}.UTF-8"
        return glibc if _is_usable(glibc) else ""
    return tag if _windows_takes(tag) else ""


def _windows_takes(locale: str) -> bool:
    try:
        unattend.windows_language(locale)
    except BackendError:
        return False
    return True


def _is_usable(locale: str) -> bool:
    """Whether both offline modes take ``locale``: Windows needs a country too."""
    try:
        linux_offline.validate_locale(locale)
    except BackendError:
        return False
    return _windows_takes(locale)


def _windows_locale_name() -> str:
    import ctypes

    buffer = ctypes.create_unicode_buffer(_LOCALE_NAME_MAX_LENGTH)
    with contextlib.suppress(AttributeError, OSError):
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buffer, len(buffer)):
            return buffer.value
    return ""


def locale_name() -> str:
    """This machine's language in the form the fields use, or ``""``."""
    if platform.system() == "Windows":
        return locale_from_windows(_windows_locale_name())
    return posix_locale(os.environ)

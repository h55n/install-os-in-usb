"""Tests for the form's starting values taken from this machine (core/hostsettings.py)."""

from __future__ import annotations

import pytest

from install_os_in_usb.backends import linux_offline, unattend
from install_os_in_usb.backends.base import OFFERED_LOCALES, OFFERED_TIME_ZONES
from install_os_in_usb.core import hostsettings


# ----------------------------------------------------------------------
# Time zone
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("environ", "etc_timezone", "localtime", "expected"),
    [
        # Debian keeps the name in a file; everybody links /etc/localtime.
        ({}, "Asia/Kolkata\n", "/usr/share/zoneinfo/Europe/Rome", "Asia/Kolkata"),
        ({}, "", "/usr/share/zoneinfo/America/Mexico_City", "America/Mexico_City"),
        ({}, "", "/usr/share/zoneinfo/America/Argentina/Buenos_Aires",
         "America/Argentina/Buenos_Aires"),
        # TZ overrides both, with or without the leading colon.
        ({"TZ": "Asia/Tokyo"}, "Europe/Rome\n", "", "Asia/Tokyo"),
        ({"TZ": ":Asia/Tokyo"}, "", "", "Asia/Tokyo"),
        # A TZ that is a rule, not a name, is passed over for the next source.
        ({"TZ": "CET-1CEST,M3.5.0,M10.5.0/3"}, "Europe/Rome\n", "", "Europe/Rome"),
        # Nothing usable: the form keeps its own default.
        ({}, "", "", ""),
        ({}, "Mars/Olympus_Mons\n", "/etc/localtime", ""),
        ({}, "\n\n", "/usr/share/zoneinfo/", ""),
    ],
)
def test_posix_time_zone(environ, etc_timezone, localtime, expected):
    assert hostsettings.posix_time_zone(environ, etc_timezone, localtime) == expected


@pytest.mark.parametrize(
    ("windows_zone", "expected"),
    [
        ("W. Europe Standard Time", "Europe/Rome"),
        ("India Standard Time", "Asia/Kolkata"),
        ("Central Standard Time (Mexico)", "America/Mexico_City"),
        ("Eastern Standard Time", "America/New_York"),
        ("UTC", "UTC"),
        # A zone the form does not list: still a place, not "Etc/GMT-12".
        ("Nepal Standard Time", "Asia/Kathmandu"),
        ("", ""),
        ("Not A Zone", ""),
    ],
)
def test_a_windows_zone_becomes_a_name_the_form_can_show(windows_zone, expected):
    assert hostsettings.iana_for_windows_zone(windows_zone) == expected


def test_the_name_chosen_for_a_windows_zone_translates_back_to_it():
    # Which place stands for the zone does not matter to the drive's clock.
    for windows_zone in sorted(set(unattend.WINDOWS_TIME_ZONES.values())):
        name = hostsettings.iana_for_windows_zone(windows_zone)
        if name:
            assert unattend.windows_time_zone(name) == windows_zone, windows_zone


def test_every_offered_zone_is_what_its_own_windows_zone_gives_or_shares_it():
    for name in OFFERED_TIME_ZONES:
        chosen = hostsettings.iana_for_windows_zone(unattend.windows_time_zone(name))
        assert unattend.windows_time_zone(chosen) == unattend.windows_time_zone(name)


def test_time_zone_reads_the_registry_on_windows(monkeypatch):
    monkeypatch.setattr(hostsettings.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hostsettings, "_registry_time_zone", lambda: "India Standard Time")
    assert hostsettings.time_zone() == "Asia/Kolkata"
    monkeypatch.setattr(hostsettings, "_registry_time_zone", lambda: "")
    assert hostsettings.time_zone() == ""


def test_time_zone_reads_the_system_files_elsewhere(monkeypatch):
    monkeypatch.setattr(hostsettings.platform, "system", lambda: "Linux")
    monkeypatch.setattr(hostsettings.os, "environ", {})
    monkeypatch.setattr(hostsettings, "_read", lambda path: "Asia/Dhaka\n")
    assert hostsettings.time_zone() == "Asia/Dhaka"


# ----------------------------------------------------------------------
# Language
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"LANG": "it_IT.UTF-8"}, "it_IT.UTF-8"),
        ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "de_DE.UTF-8"}, "de_DE.UTF-8"),
        ({"LANG": "en_US.UTF-8", "LC_ALL": "hi_IN.UTF-8"}, "hi_IN.UTF-8"),
        ({"LANG": "ca_ES.UTF-8@valencia"}, "ca_ES.UTF-8@valencia"),
        # The same locale spelt another way: the form's spelling, so that the
        # form selects the entry it has instead of adding a near-duplicate.
        ({"LANG": "it_IT.utf8"}, "it_IT.UTF-8"),
        ({"LANG": "it_IT.UTF8"}, "it_IT.UTF-8"),
        ({"LANG": "ca_ES.utf8@valencia"}, "ca_ES.UTF-8@valencia"),
        # No codeset, or an 8-bit one: the language and the country, in UTF-8.
        ({"LANG": "de_DE"}, "de_DE.UTF-8"),
        ({"LANG": "de_DE.ISO-8859-1"}, "de_DE.UTF-8"),
        ({"LANG": "ja_JP.eucJP"}, "ja_JP.UTF-8"),
        ({"LANG": "sr_RS@latin"}, "sr_RS.UTF-8@latin"),
        # @euro only ever chose ISO-8859-15.
        ({"LANG": "de_DE@euro"}, "de_DE.UTF-8"),
        ({"LANG": "fr_FR.UTF-8@euro"}, "fr_FR.UTF-8"),
        # Not a language and a country: the form keeps its own default.
        ({"LANG": "C.UTF-8"}, ""),
        ({"LANG": "C.utf8"}, ""),
        ({"LANG": "POSIX"}, ""),
        ({"LC_ALL": "C", "LANG": "it_IT.UTF-8"}, ""),
        ({}, ""),
        # Windows' spelling is not a glibc name, so the Linux mode would refuse it.
        ({"LANG": "zh-Hans-CN"}, ""),
    ],
)
def test_posix_locale(environ, expected):
    assert hostsettings.posix_locale(environ) == expected


def test_the_forms_own_entries_are_already_in_its_spelling():
    for locale in OFFERED_LOCALES:
        assert hostsettings.form_spelling(locale) == locale


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("it-IT", "it_IT.UTF-8"), ("en-GB", "en_GB.UTF-8"), ("es-419", "es_419.UTF-8"),
        # No glibc spelling to give: kept the way Windows writes it.
        ("sr-Latn-RS", "sr-Latn-RS"), ("ca-ES-valencia", "ca-ES-valencia"),
        ("", ""), ("it", ""), ("not a tag", ""),
    ],
)
def test_locale_from_windows(tag, expected):
    assert hostsettings.locale_from_windows(tag) == expected


def test_whatever_is_proposed_is_something_offline_windows_accepts():
    for value in (
        hostsettings.locale_from_windows("it-IT"),
        hostsettings.locale_from_windows("sr-Latn-RS"),
        hostsettings.posix_locale({"LANG": "pt_BR.UTF-8"}),
    ):
        unattend.windows_language(value)  # must not raise


@pytest.mark.parametrize(
    "lang", ["pt_BR.UTF-8", "it_IT.utf8", "de_DE", "sr_RS@latin", "ca_ES@valencia"]
)
def test_a_posix_machines_language_suits_offline_linux_as_well(lang):
    locale = hostsettings.posix_locale({"LANG": lang})
    linux_offline.validate_locale(locale)  # must not raise
    unattend.windows_language(locale)  # must not raise


def test_locale_name_asks_windows_on_windows(monkeypatch):
    monkeypatch.setattr(hostsettings.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hostsettings, "_windows_locale_name", lambda: "hi-IN")
    assert hostsettings.locale_name() == "hi_IN.UTF-8"


def test_the_real_machine_gives_an_answer_the_form_can_use():
    # Whatever this machine is: either nothing, or something both combos take.
    zone, locale = hostsettings.time_zone(), hostsettings.locale_name()
    if zone:
        unattend.windows_time_zone(zone)
    if locale:
        unattend.windows_language(locale)

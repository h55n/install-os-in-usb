"""Tests for the Windows answer files."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET

import pytest

from install_os_in_usb.backends import unattend
from install_os_in_usb.backends.base import (
    OFFERED_LOCALES,
    OFFERED_TIME_ZONES,
    BackendError,
    UserSettings,
)

NS = {"u": "urn:schemas-microsoft-com:unattend"}

ACCOUNT = unattend.AccountSettings(
    username="mario",
    full_name="Mario <Rossi> & Figli",
    password="s3greta&<x>",
    computer_name="PC-MARIO",
    language="it-IT",
    ui_language="it-IT",
    time_zone="W. Europe Standard Time",
)


def passes(xml: str) -> dict[str, ET.Element]:
    root = ET.fromstring(xml)
    return {settings.get("pass"): settings for settings in root.findall("u:settings", NS)}


def text_of(element: ET.Element, path: str) -> str:
    found = element.find(path, NS)
    assert found is not None, path
    return found.text or ""


# ----------------------------------------------------------------------
# VM mode
# ----------------------------------------------------------------------
def test_the_vm_answer_file_is_well_formed_and_answers_no_question():
    found = passes(unattend.vm_answer_file())
    # No windowsPE or oobeSystem pass: Setup stays exactly as interactive.
    assert set(found) == {"offlineServicing", "specialize"}
    assert "UserAccounts" not in unattend.vm_answer_file()


def test_the_vm_answer_file_keeps_internal_disks_offline():
    offline = passes(unattend.vm_answer_file())["offlineServicing"]
    assert text_of(offline, ".//u:SanPolicy") == "4"


def test_the_vm_answer_file_prevents_device_encryption_and_hibernation():
    specialize = passes(unattend.vm_answer_file())["specialize"]
    paths = [p.text for p in specialize.findall(".//u:RunSynchronousCommand/u:Path", NS)]
    assert any("PreventDeviceEncryption" in p and "/d 1" in p for p in paths)
    assert any("HibernateEnabled " in p + " " and "/d 0" in p for p in paths)
    orders = [o.text for o in specialize.findall(".//u:RunSynchronousCommand/u:Order", NS)]
    assert orders == [str(n) for n in range(1, len(orders) + 1)]


def test_portable_operating_system_is_never_set():
    # Microsoft documents it as the Windows To Go marker and a wrong value as
    # a cause of failures (KB 2778881).
    for xml in (unattend.vm_answer_file(), unattend.offline_answer_file(ACCOUNT)):
        assert "PortableOperatingSystem" not in xml


def test_the_san_policy_file_has_only_the_offline_servicing_pass():
    found = passes(unattend.san_policy_answer_file())
    assert set(found) == {"offlineServicing"}
    assert text_of(found["offlineServicing"], ".//u:SanPolicy") == "4"


# ----------------------------------------------------------------------
# Offline mode
# ----------------------------------------------------------------------
def test_the_offline_answer_file_escapes_what_the_user_typed():
    xml = unattend.offline_answer_file(ACCOUNT)
    oobe = passes(xml)["oobeSystem"]
    assert text_of(oobe, ".//u:LocalAccount/u:DisplayName") == "Mario <Rossi> & Figli"
    assert text_of(oobe, ".//u:LocalAccount/u:Name") == "mario"
    assert text_of(oobe, ".//u:LocalAccount/u:Group") == "Administrators"


def test_the_password_is_not_written_in_clear():
    xml = unattend.offline_answer_file(ACCOUNT)
    assert "s3greta" not in xml
    oobe = passes(xml)["oobeSystem"]
    assert text_of(oobe, ".//u:Password/u:PlainText") == "false"
    encoded = text_of(oobe, ".//u:Password/u:Value")
    assert base64.b64decode(encoded).decode("utf-16-le") == "s3greta&<x>Password"


def test_the_offline_answer_file_sets_region_and_computer():
    found = passes(unattend.offline_answer_file(ACCOUNT))
    assert text_of(found["specialize"], ".//u:ComputerName") == "PC-MARIO"
    assert text_of(found["specialize"], ".//u:TimeZone") == "W. Europe Standard Time"
    oobe = found["oobeSystem"]
    for setting in ("InputLocale", "SystemLocale", "UserLocale", "UILanguage"):
        assert text_of(oobe, f".//u:{setting}") == "it-IT"
    assert text_of(oobe, ".//u:HideOnlineAccountScreens") == "true"


def test_the_offline_answer_file_carries_the_portability_commands():
    specialize = passes(unattend.offline_answer_file(ACCOUNT))["specialize"]
    paths = " ".join(p.text for p in specialize.findall(".//u:Path", NS))
    assert "PreventDeviceEncryption" in paths


def test_every_component_names_the_one_architecture_the_backend_accepts():
    # Windows ignores, silently, a component for another architecture.
    for document in (
        unattend.offline_answer_file(ACCOUNT),
        unattend.vm_answer_file(),
        unattend.san_policy_answer_file(),
    ):
        components = ET.fromstring(document).findall(".//u:component", NS)
        assert components
        assert {c.get("processorArchitecture") for c in components} == {unattend.ARCHITECTURE}
    assert unattend.ARCHITECTURE == "amd64"


# ----------------------------------------------------------------------
# Settings translated from the form
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("it_IT.UTF-8", "it-IT"), ("en_GB.UTF-8", "en-GB"), ("de_DE", "de-DE"),
        # glibc's modifiers, as the script or the variant Windows has for them.
        ("ca_ES@valencia", "ca-ES-valencia"), ("ca_ES.UTF-8@valencia", "ca-ES-valencia"),
        ("sr_RS@latin", "sr-Latn-RS"), ("uz_UZ@cyrillic", "uz-Cyrl-UZ"),
        ("de_DE@euro", "de-DE"),
        ("aa_ER@saaho", "aa-ER"),  # no Windows word for it: language and country stay
        # A region can be a number: Latin-American Spanish is a real glibc locale.
        ("es_419", "es-419"), ("es_419.UTF-8", "es-419"),
        # Tags typed the Windows way, whatever the capitals.
        ("es-419", "es-419"), ("zh-Hans-CN", "zh-Hans-CN"), ("ca-ES-valencia", "ca-ES-valencia"),
        ("sr-Latn-RS", "sr-Latn-RS"), ("zh-hans-cn", "zh-Hans-CN"), ("IT-it", "it-IT"),
        ("fil_PH.UTF-8", "fil-PH"),
    ],
)
def test_windows_language(locale, expected):
    assert unattend.windows_language(locale) == expected


@pytest.mark.parametrize(
    "locale",
    [
        "klingon", "", "it", "C", "C.UTF-8", "POSIX",  # no country
        "it_ITALY", "italiano_IT", "it-IT-x", "it--IT", "it_IT_", "-IT",
        "it_IT\n", "it-IT<", 'it-IT"', "it IT", "it_IT@latin!",
    ],
)
def test_windows_language_rejects_what_is_not_a_language_and_a_country(locale):
    with pytest.raises(BackendError, match="Lingua"):
        unattend.windows_language(locale)


@pytest.mark.parametrize(
    ("timezone", "expected"),
    [
        ("Europe/Rome", "W. Europe Standard Time"), ("Europe/London", "GMT Standard Time"),
        ("Europe/Paris", "Romance Standard Time"), ("UTC", "UTC"), ("Etc/UTC", "UTC"),
        # Outside Europe, which the hand-written table did not reach.
        ("Asia/Kolkata", "India Standard Time"),
        ("America/Mexico_City", "Central Standard Time (Mexico)"),
        ("Africa/Johannesburg", "South Africa Standard Time"),
        ("Asia/Shanghai", "China Standard Time"),
        ("Pacific/Auckland", "New Zealand Standard Time"),
        ("America/Argentina/Buenos_Aires", "Argentina Standard Time"),
        # A zone under its old name and its new one.
        ("Asia/Calcutta", "India Standard Time"),
        ("Europe/Kiev", "FLE Standard Time"), ("Europe/Kyiv", "FLE Standard Time"),
        ("Asia/Saigon", "SE Asia Standard Time"), ("Asia/Ho_Chi_Minh", "SE Asia Standard Time"),
    ],
)
def test_windows_time_zone(timezone, expected):
    assert unattend.windows_time_zone(timezone) == expected


def test_every_time_zone_the_form_offers_is_known():
    # Read from the list the form itself shows, not from a copy of it.
    assert len(OFFERED_TIME_ZONES) > 40
    for timezone in OFFERED_TIME_ZONES:
        unattend.windows_time_zone(timezone)  # must not raise


def test_every_language_the_form_offers_is_known():
    for locale in OFFERED_LOCALES:
        unattend.windows_language(locale)  # must not raise


def test_the_form_offers_the_whole_world_and_the_defaults_first():
    areas = {timezone.split("/", 1)[0] for timezone in OFFERED_TIME_ZONES}
    assert {"Europe", "Africa", "Asia", "Australia", "Pacific", "America", "UTC"} <= areas
    assert len(set(OFFERED_TIME_ZONES)) == len(OFFERED_TIME_ZONES)
    defaults = UserSettings()
    assert (defaults.locale, defaults.timezone) == (OFFERED_LOCALES[0], OFFERED_TIME_ZONES[0])


# The table this module had before it was generated from CLDR: 35 entries
# written by hand.  None of them may change meaning.
HAND_WRITTEN = {
    "Europe/Rome": "W. Europe Standard Time", "Europe/Berlin": "W. Europe Standard Time",
    "Europe/Amsterdam": "W. Europe Standard Time", "Europe/Vienna": "W. Europe Standard Time",
    "Europe/Zurich": "W. Europe Standard Time", "Europe/Stockholm": "W. Europe Standard Time",
    "Europe/Oslo": "W. Europe Standard Time", "Europe/Malta": "W. Europe Standard Time",
    "Europe/San_Marino": "W. Europe Standard Time", "Europe/Vatican": "W. Europe Standard Time",
    "Europe/Paris": "Romance Standard Time", "Europe/Madrid": "Romance Standard Time",
    "Europe/Brussels": "Romance Standard Time", "Europe/Copenhagen": "Romance Standard Time",
    "Europe/London": "GMT Standard Time", "Europe/Dublin": "GMT Standard Time",
    "Europe/Lisbon": "GMT Standard Time", "Europe/Warsaw": "Central European Standard Time",
    "Europe/Zagreb": "Central European Standard Time",
    "Europe/Prague": "Central Europe Standard Time",
    "Europe/Budapest": "Central Europe Standard Time",
    "Europe/Ljubljana": "Central Europe Standard Time", "Europe/Athens": "GTB Standard Time",
    "Europe/Bucharest": "GTB Standard Time", "Europe/Helsinki": "FLE Standard Time",
    "Europe/Kyiv": "FLE Standard Time", "Europe/Istanbul": "Turkey Standard Time",
    "America/New_York": "Eastern Standard Time", "America/Chicago": "Central Standard Time",
    "America/Denver": "Mountain Standard Time", "America/Los_Angeles": "Pacific Standard Time",
    "America/Sao_Paulo": "E. South America Standard Time", "Asia/Tokyo": "Tokyo Standard Time",
    "Australia/Sydney": "AUS Eastern Standard Time", "UTC": "UTC", "Etc/UTC": "UTC",
}


def test_the_generated_table_agrees_with_the_one_written_by_hand():
    for timezone, expected in HAND_WRITTEN.items():
        assert unattend.windows_time_zone(timezone) == expected, timezone


def test_the_time_zone_table_covers_the_world_and_is_well_formed():
    table = unattend.WINDOWS_TIME_ZONES
    assert len(table) > 400
    continents = {name.split("/", 1)[0] for name in table if "/" in name}
    assert {"Africa", "America", "Antarctica", "Asia", "Atlantic", "Australia", "Europe",
            "Indian", "Pacific"} <= continents
    for name, windows in table.items():
        assert name == name.strip() and " " not in name
        assert windows == windows.strip() and windows


# Whether the table covers the tz database is checked where the table is made:
# packaging/update_windows_zones.py refuses to write it unless every name of
# the tz release it is pinned to has a Windows zone or a stated reason not to.
# It is deliberately not checked here against the tz database of the machine
# running the tests.  That made the suite's colour depend on the machine: red
# on one whose tzdata ships the legacy POSIX zones, and red again, on every
# machine in turn, each time IANA creates a zone (America/Coyhaique, 2025).
def test_the_legacy_us_zones_keep_their_clock():
    # Real zones of the tz database that CLDR lists with no Windows zone.
    # Unmapped, a typed "EST5EDT" was refused with "Forse intendevi EST", and
    # EST is a fixed UTC-5 with no daylight saving: an hour off, half the year.
    assert unattend.windows_time_zone("EST5EDT") == "Eastern Standard Time"
    assert unattend.windows_time_zone("CST6CDT") == "Central Standard Time"
    assert unattend.windows_time_zone("MST7MDT") == "Mountain Standard Time"
    assert unattend.windows_time_zone("PST8PDT") == "Pacific Standard Time"
    for posix, place in (("EST5EDT", "America/New_York"), ("PST8PDT", "America/Los_Angeles")):
        assert unattend.windows_time_zone(posix) == unattend.windows_time_zone(place)
    # The fixed-offset ones are a different clock, and stay that way.
    assert unattend.windows_time_zone("EST") != unattend.windows_time_zone("EST5EDT")


def test_a_place_windows_has_no_zone_for_is_refused_as_that():
    # The table and this list are generated together, so they cannot disagree.
    assert unattend.NO_WINDOWS_ZONE
    assert not unattend.NO_WINDOWS_ZONE & set(unattend.WINDOWS_TIME_ZONES)
    for timezone in unattend.NO_WINDOWS_ZONE:
        with pytest.raises(BackendError, match="Windows non ha un fuso orario") as refused:
            unattend.windows_time_zone(timezone)
        assert "Forse intendevi" not in str(refused.value)


def test_an_unknown_time_zone_is_refused_with_the_names_it_resembles():
    with pytest.raises(BackendError, match="Asia/Kolkata"):
        unattend.windows_time_zone("Asia/Kolkatta")
    with pytest.raises(BackendError, match="Europe/Rome"):
        unattend.windows_time_zone("europe/rome")
    with pytest.raises(BackendError, match="Continente/Città"):
        unattend.windows_time_zone("Mars/Olympus_Mons")


def test_a_computer_name_may_not_end_with_a_newline():
    settings = UserSettings(username="mario", password="x", hostname="PC-MARIO\n")
    with pytest.raises(BackendError, match="Nome del computer"):
        unattend.validate_windows_settings(settings)


def test_computer_name_falls_back_to_a_clean_user_name():
    # Never the user name itself: Windows refuses an account named like the PC.
    assert unattend.computer_name(UserSettings(username="mario")) == "mario-PC"
    assert unattend.computer_name(UserSettings(username="mario.rossi_99")) == "mariorossi99-PC"
    assert len(unattend.computer_name(UserSettings(username="x" * 20))) == 15
    assert unattend.computer_name(UserSettings(username="mario", hostname="pc-1")) == "pc-1"
    assert unattend.computer_name(UserSettings(username="1234")) == "PC-USB"


def test_a_computer_named_like_the_account_is_refused():
    with pytest.raises(BackendError, match="stesso nome"):
        unattend.validate_windows_settings(valid_settings(username="Mario", hostname="mario"))


def valid_settings(**overrides) -> UserSettings:
    options = {"username": "Mario", "password": "segreta", "full_name": "Mario Rossi"}
    options.update(overrides)
    return UserSettings(**options)


def test_validate_accepts_ordinary_settings():
    unattend.validate_windows_settings(valid_settings())
    unattend.validate_windows_settings(valid_settings(username="Mario Rossi"))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"username": ""}, "Nome utente mancante"),
        ({"username": "x" * 21}, "non valido per Windows"),
        ({"username": "ma:rio"}, "non valido per Windows"),
        ({"username": "..."}, "non valido per Windows"),
        ({"username": "Administrator"}, "riservato"),
        ({"hostname": "un-nome-troppo-lungo"}, "computer"),
        ({"hostname": "12345"}, "computer"),
        ({"password": ""}, "password"),
        ({"password": "a\nb"}, "ritorni a capo"),
        ({"full_name": "Mario\nRossi"}, "Nome e cognome"),
        ({"timezone": "Mars/Base"}, "Fuso orario"),
        ({"locale": "nonsense"}, "Lingua"),
    ],
)
def test_validate_refuses_what_windows_would_refuse(overrides, message):
    with pytest.raises(BackendError, match=message):
        unattend.validate_windows_settings(valid_settings(**overrides))


def test_choose_ui_language_prefers_the_users_language_when_the_image_has_it():
    assert unattend.choose_ui_language("it_IT.UTF-8", ["en-US", "it-IT"], "en-US") == "it-IT"


def test_choose_ui_language_falls_back_to_the_image_default():
    assert unattend.choose_ui_language("de_DE.UTF-8", ["it-IT"], "it-IT") == "it-IT"
    assert unattend.choose_ui_language("de_DE.UTF-8", ["fr-FR"], "") == "fr-FR"


# ----------------------------------------------------------------------
# Whatever validation accepts has to survive an XML parser
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "character",
    [
        "\x00",  # NUL
        "\x08",  # backspace
        "\x0b",  # vertical tab - what Word puts in the clipboard for Shift+Enter
        "\x0c",  # form feed
        "\x1b",  # escape
        "\x1f",  # unit separator
        "￾",  # non-character
    ],
)
def test_a_control_character_in_the_full_name_is_refused(character):
    """Refused *before* the drive is touched, rather than at the first boot.

    ``escape()`` only replaces ``&``, ``<`` and ``>``, so one of these would
    otherwise reach <DisplayName> intact and make the whole answer file
    unparseable - which Windows only discovers once the image is already on
    the drive.
    """
    settings = valid_settings(full_name=f"Mario{character}Rossi")
    with pytest.raises(BackendError, match="carattere invisibile"):
        unattend.validate_windows_settings(settings)


def test_a_lone_surrogate_in_the_full_name_is_refused():
    """It would raise UnicodeEncodeError when the file is written, which the
    backend does not catch - a traceback instead of a message."""
    with pytest.raises(BackendError, match="carattere invisibile"):
        unattend.validate_windows_settings(valid_settings(full_name="Mario\ud800"))


@pytest.mark.parametrize(
    "full_name",
    [
        "Mario Rossi",
        "Mario <Rossi> & Figli",
        'Anne-Marie O\'Brien "AMO"',
        "Ðorđe Živković",
        "山田 太郎",
        "Mario\u00a0Rossi",  # non-breaking space: unusual, but valid XML
        "",
    ],
)
def test_an_accepted_full_name_always_produces_parseable_xml(full_name):
    """The property the two halves of this module have to agree on.

    The validator and the generator were tested separately, so a name the
    validator let through could still produce a file no parser would read.
    """
    settings = valid_settings(full_name=full_name)
    unattend.validate_windows_settings(settings)
    account = unattend.AccountSettings(
        username=settings.username,
        full_name=settings.full_name,
        password=settings.password,
        computer_name=unattend.computer_name(settings),
        language=unattend.windows_language(settings.locale),
        ui_language=unattend.windows_language(settings.locale),
        time_zone=unattend.windows_time_zone(settings.timezone),
    )
    root = ET.fromstring(unattend.offline_answer_file(account))
    shown = [element.text or "" for element in root.findall(".//u:DisplayName", NS)]
    # An empty name falls back to the account name, so there is always exactly
    # one display name and it is never blank.
    assert shown == [full_name or settings.username]

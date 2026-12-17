"""Tests for the interface language: catalogs, the choice of language, and
that every message in the code has its Italian translation."""

from __future__ import annotations

import ast
import re
import shutil
import string
import subprocess
from pathlib import Path

import pytest

from install_os_in_usb.core import i18n

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "install_os_in_usb"
ITALIAN = PACKAGE / "resources" / "translations" / "it.ts"


def ts(*messages: str, context: str = "Ctx") -> bytes:
    body = "".join(messages)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
        f'<TS version="2.1" language="it" sourcelanguage="en">'
        f"<context><name>{context}</name>{body}</context></TS>"
    ).encode()


def message(source: str, translation: str, kind: str = "") -> str:
    attribute = f' type="{kind}"' if kind else ""
    return (
        f"<message><source>{source}</source>"
        f"<translation{attribute}>{translation}</translation></message>"
    )


# ----------------------------------------------------------------------
# Reading catalogs
# ----------------------------------------------------------------------
def test_finished_translations_are_read():
    catalog = i18n.parse_ts(ts(message("Hello", "Ciao"), message("It&apos;s", "È")))
    assert catalog == {("Ctx", "Hello"): "Ciao", ("Ctx", "It's"): "È"}


@pytest.mark.parametrize("kind", ["unfinished", "obsolete", "vanished"])
def test_translations_that_are_not_finished_are_left_out(kind):
    assert i18n.parse_ts(ts(message("Hello", "Ciao", kind))) == {}


def test_an_empty_translation_is_left_out():
    assert i18n.parse_ts(ts(message("Hello", ""))) == {}


def test_plural_forms_are_left_out():
    plural = (
        '<message numerus="yes"><source>%n drives</source>'
        "<translation><numerusform>%n disco</numerusform></translation></message>"
    )
    assert i18n.parse_ts(ts(plural)) == {}


def test_the_same_text_in_two_contexts_is_two_messages():
    data = (
        b'<?xml version="1.0"?><TS version="2.1">'
        b"<context><name>A</name><message><source>Open</source>"
        b"<translation>Apri</translation></message></context>"
        b"<context><name>B</name><message><source>Open</source>"
        b"<translation>Aperto</translation></message></context></TS>"
    )
    assert i18n.parse_ts(data) == {("A", "Open"): "Apri", ("B", "Open"): "Aperto"}


def test_a_message_split_over_lines_keeps_its_line_breaks():
    catalog = i18n.parse_ts(ts(message("One\nTwo", "Uno\nDue")))
    assert catalog[("Ctx", "One\nTwo")] == "Uno\nDue"


# ----------------------------------------------------------------------
# Looking messages up
# ----------------------------------------------------------------------
def test_english_and_italian_ship():
    assert {"en", "it"} <= set(i18n.available_languages())


def test_a_message_without_translation_is_shown_as_written():
    assert i18n.translate("Nowhere", "Not in any catalog") == "Not in any catalog"


def test_italian_is_what_the_tests_and_the_users_get():
    assert i18n.current_language() == "it"
    assert (
        i18n.translate("InstallWorker", "Installation cancelled by the user.")
        == "Installazione annullata dall'utente."
    )


def test_english_needs_no_catalog():
    assert i18n.install("en") == "en"
    assert i18n.current_language() == "en"
    text = "Installation cancelled by the user."
    assert i18n.translate("InstallWorker", text) == text


def test_a_language_without_catalog_is_refused():
    with pytest.raises(ValueError, match="xx"):
        i18n.install("xx")


def test_the_variable_chooses_the_language(monkeypatch):
    monkeypatch.setenv(i18n.LANGUAGE_VARIABLE, "en")
    assert i18n.install() == "en"
    monkeypatch.setenv(i18n.LANGUAGE_VARIABLE, "it_IT.UTF-8")
    assert i18n.install() == "it"


def test_with_nothing_asked_the_program_stays_in_italian(monkeypatch):
    monkeypatch.delenv(i18n.LANGUAGE_VARIABLE, raising=False)
    assert i18n.install() == "it"


# ----------------------------------------------------------------------
# Choosing the language
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "language"),
    [
        ("it_IT.UTF-8", "it"),
        ("it-IT", "it"),
        ("EN", "en"),
        ("de_DE@euro", "de"),
        ("ca_ES.UTF-8@valencia", "ca"),
        ("sr-Latn-RS", "sr"),
        ("C", ""),
        ("C.UTF-8", ""),
        ("POSIX", ""),
        ("", ""),
        ("../it", ""),
    ],
)
def test_the_language_part_of_a_locale(name, language):
    assert i18n.language_of(name) == language


AVAILABLE = ("en", "it")


def test_a_request_wins_over_the_machine():
    environ = {i18n.LANGUAGE_VARIABLE: "en"}
    assert i18n.choose_language(environ, "it_IT.UTF-8", AVAILABLE, follow_system=True) == "en"
    assert i18n.choose_language(environ, "", AVAILABLE, follow_system=False) == "en"


def test_a_request_for_a_language_without_catalog_is_ignored():
    environ = {i18n.LANGUAGE_VARIABLE: "fr"}
    assert i18n.choose_language(environ, "", AVAILABLE, follow_system=False) == "it"
    assert i18n.choose_language(environ, "it_IT.UTF-8", AVAILABLE, follow_system=True) == "it"


def test_until_v05_the_machine_language_is_not_followed():
    assert i18n.FOLLOW_SYSTEM_LANGUAGE is False
    assert i18n.choose_language({}, "en_US.UTF-8", AVAILABLE, follow_system=False) == "it"


@pytest.mark.parametrize(
    ("system", "language"),
    [("it_IT.UTF-8", "it"), ("en_GB.UTF-8", "en"), ("fr_FR.UTF-8", "en"), ("", "en")],
)
def test_following_the_machine_falls_back_to_english(system, language):
    assert i18n.choose_language({}, system, AVAILABLE, follow_system=True) == language


def test_without_the_italian_catalog_the_program_is_in_english():
    assert i18n.choose_language({}, "", ("en",), follow_system=False) == "en"


# ----------------------------------------------------------------------
# The messages in the code and the Italian catalog
# ----------------------------------------------------------------------
def translate_calls() -> list[tuple[str, int, ast.Call]]:
    calls = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name == "translate" and path.name != "i18n.py":
                calls.append((path.relative_to(PACKAGE).as_posix(), node.lineno, node))
    return calls


def literal_messages() -> set[tuple[str, str]]:
    found = set()
    for _where, _line, call in translate_calls():
        context, text = (argument.value for argument in call.args[:2])
        found.add((context, text))
    return found


def test_some_messages_already_go_through_translate():
    assert translate_calls()


def test_every_call_names_its_message_literally():
    """lupdate and the catalog only know text written out in the call: an
    f-string, a variable or a concatenation at run time is never found."""
    wrong = [
        f"{where}:{line}"
        for where, line, call in translate_calls()
        if len(call.args) != 2
        or call.keywords
        or not all(
            isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            for argument in call.args
        )
    ]
    assert wrong == []


def test_every_message_has_its_italian_translation():
    """Until v0.5 everybody gets Italian: a message missing here would show
    up in English among the Italian ones."""
    catalog = i18n.parse_ts(ITALIAN.read_bytes())
    missing = sorted(literal_messages() - catalog.keys())
    assert missing == [], "add them to it.ts (see CONTRIBUTING.md)"


def test_the_italian_catalog_has_nothing_the_code_no_longer_says():
    catalog = i18n.parse_ts(ITALIAN.read_bytes())
    assert sorted(catalog.keys() - literal_messages()) == []


def test_the_italian_catalog_has_no_unfinished_entries():
    text = ITALIAN.read_text(encoding="utf-8")
    assert 'type="unfinished"' not in text
    assert 'type="vanished"' not in text
    assert 'type="obsolete"' not in text


def placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field is not None}


def test_translations_keep_every_placeholder():
    """``.format(error=...)`` runs on the translation: a placeholder renamed
    or dropped there would raise, or lose the detail, in front of the user."""
    catalog = i18n.parse_ts(ITALIAN.read_bytes())
    different = [
        source
        for (_context, source), translation in catalog.items()
        if placeholders(source) != placeholders(translation)
    ]
    assert different == []


def test_placeholders_are_named():
    """Positional ``{}`` cannot be moved around by a translator."""
    for _context, text in literal_messages():
        assert all(re.fullmatch(r"[a-z_]+", field) for field in placeholders(text)), text


def test_the_catalog_is_shipped_inside_the_package():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"translations/*.ts"' in pyproject


def test_lupdate_leaves_the_italian_catalog_as_it_is(tmp_path):
    """The command in CONTRIBUTING.md finds nothing new and drops nothing:
    the catalog in the repository is exactly what lupdate would write."""
    lupdate = shutil.which("pyside6-lupdate")
    if lupdate is None:
        pytest.skip("pyside6-lupdate is not installed")
    catalog = tmp_path / "it.ts"
    shutil.copyfile(ITALIAN, catalog)
    sources = [str(path) for path in sorted(PACKAGE.rglob("*.py"))]
    command = [lupdate, "-locations", "none", "-no-obsolete", "-source-language", "en"]
    command += ["-target-language", "it", *sources, "-ts", str(catalog)]
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    assert catalog.read_text(encoding="utf-8") == ITALIAN.read_text(encoding="utf-8")

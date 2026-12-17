"""The interface language: one catalog per language, one function per message.

Every message the user can read goes through :func:`translate`, the window's
and the backends' alike.  The backends must not import Qt, and their messages
reach the window as plain strings through the progress callback, so the
lookup is plain Python too, shared by both sides instead of having one
mechanism for widgets and another for engines.

* **Source text is English**, like the rest of the repository; the context
  is the class or module the message belongs to::

      translate("InstallWorker", "Unexpected error: {error}").format(error=exc)

  Placeholders are named and filled in *after* the lookup, so a translation
  may move them around.  An f-string inside the call would never match the
  catalog.
* **Catalogs are Qt Linguist files** (``resources/translations/<lang>.ts``):
  ``pyside6-lupdate`` finds the calls above and adds them to the file, and a
  translator edits it with Qt Linguist or any text editor.  They are read here
  with the standard XML parser, so there is no ``.qm`` file to compile, commit
  or forget to ship.  Only finished translations are used; anything else
  falls back to the English source.
* **Which language** (:func:`choose_language`): the variable
  ``INSTALL_OS_IN_USB_LANGUAGE`` wins when it names one that is available.
  Otherwise, while the messages are being moved to English (#18), the program
  stays in Italian for everybody, as it has always been; once every message
  has its Italian translation, :data:`FOLLOW_SYSTEM_LANGUAGE` turns on and the
  machine's own language decides, with English for languages that have no
  catalog.

Nothing here imports Qt or starts a program.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from importlib import resources
from xml.etree import ElementTree

# The language the messages are written in, in the code.
SOURCE_LANGUAGE = "en"
# What everybody gets, unless they ask otherwise, until v0.5 is complete.
DEFAULT_LANGUAGE = "it"
# False until every message is in English with its Italian translation (#18):
# a machine set to English would otherwise get half English, half Italian.
FOLLOW_SYSTEM_LANGUAGE = False
# Set it to "en" or "it" to choose the language whatever the machine says.
LANGUAGE_VARIABLE = "INSTALL_OS_IN_USB_LANGUAGE"

TRANSLATIONS = "translations"
_SKIPPED_TYPES = frozenset({"unfinished", "obsolete", "vanished"})

# (context, English source) -> translation
Catalog = dict[tuple[str, str], str]


@dataclass
class _Active:
    """The catalog :func:`install` loaded, and its language."""

    catalog: Catalog = field(default_factory=dict)
    language: str = SOURCE_LANGUAGE


_active = _Active()


def translate(context: str, text: str) -> str:
    """``text`` in the interface language, or as written when not translated."""
    return _active.catalog.get((context, text), text)


def current_language() -> str:
    """The language :func:`install` chose; English before it runs."""
    return _active.language


# ----------------------------------------------------------------------
# Catalogs
# ----------------------------------------------------------------------
def parse_ts(data: bytes) -> Catalog:
    """The finished translations in a Qt Linguist ``.ts`` file.

    Unfinished, obsolete and vanished entries are left out, and so are empty
    ones and plural forms (``numerus="yes"``), which this program does not
    use: the English source is better than an empty or wrong message.
    """
    catalog: Catalog = {}
    root = ElementTree.fromstring(data)
    for context in root.iter("context"):
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            source = message.findtext("source")
            translation = message.find("translation")
            if (
                source is None
                or translation is None
                or message.get("numerus") == "yes"
                or translation.get("type") in _SKIPPED_TYPES
                or not translation.text
            ):
                continue
            catalog[(name, source)] = translation.text
    return catalog


def _translations():
    return resources.files("install_os_in_usb.resources").joinpath(TRANSLATIONS)


def available_languages() -> tuple[str, ...]:
    """English, and every language a catalog ships for, sorted."""
    folder = _translations()
    if not folder.is_dir():
        return (SOURCE_LANGUAGE,)
    shipped = {
        entry.name.removesuffix(".ts") for entry in folder.iterdir() if entry.name.endswith(".ts")
    }
    return tuple(sorted(shipped | {SOURCE_LANGUAGE}))


def load_catalog(language: str) -> Catalog:
    """The catalog shipped for ``language``; English needs none."""
    if language == SOURCE_LANGUAGE:
        return {}
    return parse_ts(_translations().joinpath(f"{language}.ts").read_bytes())


# ----------------------------------------------------------------------
# Choosing the language
# ----------------------------------------------------------------------
def language_of(name: str) -> str:
    """The language part of a locale or tag: ``it_IT.UTF-8``, ``it-IT``, ``IT`` -> ``it``.

    ``C``, ``POSIX`` and anything that does not start with letters give ``""``.
    """
    head = name.strip().replace("-", "_").partition("_")[0].partition(".")[0]
    head = head.partition("@")[0].lower()
    if not head.isalpha() or not head.isascii() or head in {"c", "posix"}:
        return ""
    return head


def choose_language(
    environ: Mapping[str, str],
    system_locale: str,
    available: Collection[str],
    follow_system: bool = FOLLOW_SYSTEM_LANGUAGE,
) -> str:
    """The language to show: asked for, else the machine's, else the default.

    A request for a language that ships no catalog is ignored rather than
    obeyed half-way.
    """
    requested = language_of(environ.get(LANGUAGE_VARIABLE, ""))
    if requested in available:
        return requested
    if not follow_system:
        return DEFAULT_LANGUAGE if DEFAULT_LANGUAGE in available else SOURCE_LANGUAGE
    system = language_of(system_locale)
    return system if system in available else SOURCE_LANGUAGE


def install(language: str | None = None) -> str:
    """Load the catalog every later :func:`translate` uses, and return its language.

    With no argument the language is chosen as :func:`choose_language`
    describes.  Called once at start-up, before any window or backend
    exists; replacing the catalog while messages are being shown is not
    supported.
    """
    available = available_languages()
    if language is None:
        system_locale = ""
        if FOLLOW_SYSTEM_LANGUAGE:
            from install_os_in_usb.core import hostsettings

            system_locale = hostsettings.locale_name()
        language = choose_language(os.environ, system_locale, available)
    if language not in available:
        raise ValueError(f"no catalog for language {language!r}")
    _active.catalog = load_catalog(language)
    _active.language = language
    return language

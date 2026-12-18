"""The self-test runs before the interface language is known, so its messages
must still make sense when the catalog is missing: `translate()` then answers
with the English source text."""

from __future__ import annotations

import pytest

from install_os_in_usb import selftest
from install_os_in_usb.backends import registry
from install_os_in_usb.backends.base import BackendError, InstallMode
from install_os_in_usb.core import i18n


def test_a_missing_catalog_still_gives_a_readable_error(monkeypatch):
    i18n.install("en")  # a build without the Italian catalog
    monkeypatch.setattr(i18n, "available_languages", list)
    with pytest.raises(RuntimeError) as error:
        selftest._check_translations()
    assert str(error.value) == "the «it» translation is missing"


def test_an_empty_catalog_still_gives_a_readable_error(monkeypatch):
    i18n.install("en")
    monkeypatch.setattr(i18n, "available_languages", lambda: [i18n.DEFAULT_LANGUAGE])
    monkeypatch.setattr(i18n, "load_catalog", lambda language: {})
    with pytest.raises(RuntimeError) as error:
        selftest._check_translations()
    assert str(error.value) == "the «it» translation is empty"


def test_an_unimplemented_mode_answers_in_the_interface_language(monkeypatch):
    monkeypatch.setitem(registry._ENGINES, InstallMode.VM, None)
    with pytest.raises(BackendError) as error:
        registry.backend_for(InstallMode.VM)
    assert str(error.value) == "Questa modalità non è ancora disponibile."
    i18n.install("en")
    with pytest.raises(BackendError) as error:
        registry.backend_for(InstallMode.VM)
    assert str(error.value) == "This mode is not available yet."

"""The translation layer, with no catalogs compiled yet (LANGUAGES = ())."""

# Adapted from portolan-registry-qgis (Apache-2.0).

from __future__ import annotations

import gettext

import pytest

from iceberg_toolkit.core import i18n


@pytest.fixture(autouse=True)
def english():
    i18n.set_language(None)
    yield
    i18n.set_language(None)


@pytest.mark.parametrize(
    ("locale", "code"),
    [
        ("es_AR", "en"),  # No catalog is compiled for "es" yet.
        ("de", "en"),
        ("en_US", "en"),
        ("", "en"),
        (None, "en"),
    ],
)
def test_language_code(locale, code):
    assert i18n.language_code(locale) == code


def test_set_language_english_uses_the_source_text():
    assert i18n.set_language("en_GB") == "en"
    assert i18n.language() == "en"
    assert type(i18n.State.translation) is gettext.NullTranslations
    assert i18n._("Vector tiles") == "Vector tiles"


def test_set_language_with_a_known_but_uncompiled_language_falls_back(monkeypatch, tmp_path):
    # LANGUAGES is empty until a catalog ships; simulate one being known
    # but not yet compiled to exercise set_language's gettext.translation
    # branch, which falls back to English through fallback=True.
    monkeypatch.setattr(i18n, "LANGUAGES", ("es",))
    assert i18n.set_language("es_ES", directory=tmp_path) == "es"
    assert i18n._("Vector tiles") == "Vector tiles"


def test_use_sets_the_translation_and_language():
    translation = gettext.NullTranslations()
    i18n.use(translation, "en")
    assert i18n.State.translation is translation
    assert i18n.language() == "en"


def test_use_with_an_unknown_language_falls_back_to_english():
    i18n.use(gettext.NullTranslations(), "de")
    assert i18n.language() == "en"


def test_ngettext_returns_the_untranslated_form():
    assert i18n.ngettext("{n} file", "{n} files", 1) == "{n} file"
    assert i18n.ngettext("{n} file", "{n} files", 2) == "{n} files"


def test_n_returns_the_message_unchanged():
    message = "Custom terms"
    assert i18n.N_(message) is message


def test_english_is_restored_after_a_translated_test():
    assert i18n.language() == "en"

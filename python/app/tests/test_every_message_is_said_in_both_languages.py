"""Every backend message exists in both languages, with the same placeholders.

The backend says things to people in two places: the catalogue in
`backend.i18n` (`de.py`, `en.py`: API errors, notices, labels) and the
bilingual `_STRINGS` table of the research agent (`agentgraph.config`), plus
the bilingual names and descriptions a plugin manifest declares for its node
kinds. All three are language pairs by construction, and all three fail
silently when a pair is broken: `t()` falls back to German, or to the raw key,
and `str.format` prints a placeholder one language lost as a literal brace or
raises at the moment the message is needed. The frontend has had this check
for its catalogues all along (`js/app/src/i18n/locales.test.ts`); this is the
backend's half.
"""
from __future__ import annotations

import re
import string

import pytest

from backend.i18n import de, en
from backend.services.agentgraph import config

#: Words that are never correct German — the transliterations of a string
#: typed around a missing umlaut. The same list as the frontend's check.
TRANSLITERATED = re.compile(
    r"\b(?:fuer|ueber|koenn\w*|waehl\w*|loesch\w*|zurueck|moeglich\w*|"
    r"groess\w*|aender\w*|waehrend|naechst\w*|hinzufuegen|schliess\w*|"
    r"pruef\w*|erklaer\w*)\b", re.I)


def _slots(template: str) -> list[str]:
    """The named fields `str.format` fills, `{{` escapes left out."""
    return sorted({name for _, name, _, _ in string.Formatter().parse(template)
                   if name})


def test_the_catalogues_have_the_same_keys():
    assert sorted(set(de.MESSAGES) - set(en.MESSAGES)) == []
    assert sorted(set(en.MESSAGES) - set(de.MESSAGES)) == []


def test_no_catalogue_message_is_empty():
    empty = [k for k in de.MESSAGES
             if not de.MESSAGES[k].strip() or not en.MESSAGES[k].strip()]
    assert empty == []


def test_the_catalogues_keep_the_same_placeholders():
    mismatched = [k for k in de.MESSAGES
                  if _slots(de.MESSAGES[k]) != _slots(en.MESSAGES[k])]
    assert mismatched == []


def test_the_german_catalogue_writes_umlauts():
    offenders = [k for k, v in de.MESSAGES.items() if TRANSLITERATED.search(v)]
    assert offenders == []


def test_the_agent_strings_are_pairs():
    assert config._STRINGS, "the table moved — point this test at it"
    broken = [k for k, v in config._STRINGS.items()
              if set(v) != {"de", "en"} or not v["de"].strip()
              or not v["en"].strip()]
    assert broken == []


def test_the_agent_strings_keep_the_same_placeholders():
    mismatched = [k for k, v in config._STRINGS.items()
                  if _slots(v["de"]) != _slots(v["en"])]
    assert mismatched == []


def _pairs(value, path=""):
    """Every {language: text} mapping inside a manifest, with its path."""
    if isinstance(value, dict):
        keys = set(value)
        if keys and keys <= {"de", "en-US", "en"}:
            yield path, value
            return
        for key, child in value.items():
            yield from _pairs(child, f"{path}.{key}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from _pairs(child, f"{path}[{i}]")


@pytest.mark.parametrize("module", ["mpa_pdf_plugin", "mpa_image_plugin",
                                    "mpa_office_plugin",
                                    "mpa_plaintext_plugin"])
def test_a_plugin_names_its_kinds_in_both_languages(module):
    plugin = __import__(module, fromlist=["plugin"]).plugin
    pairs = list(_pairs(plugin.manifest()))
    assert pairs, "the manifest declares no texts — the walk is broken"
    broken = [path for path, texts in pairs
              if not texts.get("de", "").strip()
              or not (texts.get("en-US") or texts.get("en") or "").strip()]
    assert broken == []

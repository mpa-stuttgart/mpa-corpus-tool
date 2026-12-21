"""Every text is spelled one way (`mpa_corpus.spelling`).

The same character reaches the store in several shapes — a Symbol glyph as a
private-use code, a ligature, pdfTeX's spacing accent, a lookalike, mojibake —
and a search finds only the shape it was given. A step's own words are spelled
where they come in, and a query is spelled the same way before it meets them.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mpa_corpus import content, statements, vocabulary
from mpa_corpus.spelling import LOOKALIKES, SYMBOL, WINGDINGS, spell
from mpa_corpus.testing import divide_into_pages, seed_document

REPO = Path(__file__).resolve().parents[3]

#: The classes measured in a production corpus (2026-12-10), as they arrived.
ARRIVED = {
    "Spannung n und Dehnung p": "Spannung σn und Dehnung εp",
    " Punkt": "• Punkt",
    " Punkt": "▪ Punkt",
    "Einﬂuss der Oberﬂäche": "Einfluss der Oberfläche",
    "K¨uhl, Universit¨at": "Kühl, Universität",
    "na¨ıve": "naïve",
    "∆K = 12 MPa√m, ∆a": "ΔK = 12 MPa√m, Δa",
    "3 µm": "3 μm",
    "ϕ, ϑ, ϵ, ɛ": "φ, θ, ε, ε",
    "bei 20 ℃": "bei 20 °C",
    "𝜎𝑥 = ℎ": "σx = h",
    "PrÃ¼fung": "Prüfung",
    "Zug­festigkeit": "Zugfestigkeit",
    "x\u0084y\u0093": "x„y“",
    "Prüfung": "Prüfung",
    "5 ｵm bei 20 ｰC": "5 µm bei 20 °C".replace("µ", "μ"),
    # Windows-1252 read as Shift-JIS throughout: ä with the next letter is a
    # kanji, ö with ß a private-use code, Ä Ö Ü ß ± ² halfwidth katakana; a ü
    # started a pair Shift-JIS does not know and is gone.
    "Maﾟ舅derung, ﾖl, Gr\ue506e ｱ2 mmｲ, Pr\ufffdfung":
        "Maßänderung, Öl, Größe ±2 mm², Pr\ufffdfung",
    # Real Japanese is left as it is, but for ftfy's full width.
    "試験力 ﾃｽﾄ": "試験力 テスト",
}

#: What is not damage and must come back as it went in.
KEPT = [
    "10³ N/mm²",                # a superscript is a power, not a digit
    "„Zitat“ und ‚so‘",         # German quotes
    "t´s, γ´-Phase, 5 ´C",      # a ´ beside a letter is no accent here
    "&amp; bleibt",             # a report that says &amp; says it
    "Grüße aus Köln",
    "オの",                      # Japanese is Japanese
    "zwei\nZeilen\tund Tab",
    "Ω (Ohm), Å, K",
]


@pytest.mark.parametrize("arrived,spelled", ARRIVED.items())
def test_each_class_is_spelled_the_one_way(arrived, spelled):
    assert spell(arrived) == spelled


@pytest.mark.parametrize("text", KEPT)
def test_what_is_not_damage_stays(text):
    import unicodedata
    assert spell(text) == unicodedata.normalize("NFC", text)


@pytest.mark.parametrize("text", [*ARRIVED, *KEPT])
def test_spelling_twice_is_spelling_once(text):
    """A copy of a spelled text is the text: idempotence is what lets a merge
    compare its copy against its input."""
    assert spell(spell(text)) == spell(text)


def test_nothing_spells_as_nothing():
    assert spell(None) == ""
    assert spell("") == ""


def test_a_producers_words_are_spelled_where_they_come_in(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=0, name="A.pdf")
    [page] = divide_into_pages(conn, 1, ["Einﬂuss von n"])
    row = conn.execute("SELECT text FROM item_text WHERE item_id = ?",
                       (page,)).fetchone()
    assert row["text"] == "Einfluss von σn"
    assert statements.text_of(conn, content.PAGE, page, "fixture") \
        == "Einfluss von σn"


def test_a_copy_is_not_respelled(db):
    """A merge and a projection are done when their text equals their input's
    (`text_key`); a copy spelled otherwise than its source never would be. So
    the statement door itself writes what it is given."""
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=0, name="A.pdf")
    [page] = divide_into_pages(conn, 1, ["Seite"])
    statements.put_reading(conn, content.PAGE, page, "merge", "Einﬂuss")
    assert statements.text_of(conn, content.PAGE, page, "merge") == "Einﬂuss"


def test_a_query_term_folds_like_the_stored_one():
    assert vocabulary.fold("µm") == vocabulary.fold("μm")
    assert vocabulary.wnorm("∆K") == vocabulary.wnorm("ΔK")


def test_the_symbol_tables_are_one_table():
    """Repeated, because a host does not import the plugin SDK and the reader
    is TypeScript; held equal here."""
    from mpa_plugin_sdk import glyphs

    assert glyphs.SYMBOL == SYMBOL
    assert glyphs.WINGDINGS == WINGDINGS
    source = (REPO / "js/pdf-plugin-ui/src/looseMatch.ts").read_text()
    literal = re.search(r"export const SYMBOL = (\".*?\");", source).group(1)
    reader = json.loads(literal)
    assert reader == "".join(SYMBOL.get(c, "\u0000") for c in range(0x20, 0x100))


def test_the_readers_fold_what_nfkc_leaves_apart():
    """The loose match of both readers composes with NFKC; every lookalike
    NFKC does not fold has to be in their own table."""
    import unicodedata

    apart = {k: v for k, v in LOOKALIKES.items()
             if unicodedata.normalize("NFKC", k) != unicodedata.normalize("NFKC", v)}
    for path in ("js/app/src/lib/looseMatch.ts",
                 "js/pdf-plugin-ui/src/looseMatch.ts"):
        source = (REPO / path).read_text()
        table = re.search(r"const LOOKALIKE: Record<string, string> = (\{.*?\});",
                          source).group(1)
        assert json.loads(table) == apart, path

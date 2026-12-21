"""Where a text file divides, and whether its addresses are true.

Every test that divides also checks the one property the citations rest on:
the text of a section is exactly the bytes its address names, read in the
file's encoding with the line breaks written as `\\n` — and its first and last
line are the lines those bytes are on (`_assert_addresses`).
"""
from __future__ import annotations

import codecs
import re

import pytest

from mpa_plaintext_plugin import divide as d


def _line_of(data: bytes, encoding: d.Encoding, offset: int) -> int:
    """The 1-based line the byte at `offset` is on, counted from scratch."""
    number = 0
    for start, _end, after in d.lines(data, encoding):
        number += 1
        if start <= offset < max(after, start + 1):
            return number
    return number


def _assert_addresses(data: bytes, divided: d.Divided) -> None:
    enc = divided.encoding
    for s in divided.sections:
        raw = data[s.start:s.end].decode(enc.name, enc.errors)
        assert re.sub(r"\r\n?", "\n", raw) == s.text, s.number
        assert _line_of(data, enc, s.start) == s.first_line, s.number
        assert _line_of(data, enc, max(s.start, s.end - 1)) == s.last_line, s.number
    numbers = [s.number for s in divided.sections]
    assert numbers == list(range(1, len(numbers) + 1))
    # In reading order, and never overlapping.
    for a, b in zip(divided.sections, divided.sections[1:]):
        assert a.end <= b.start


def divide(data: bytes, markdown: bool, **kw) -> d.Divided:
    divided = d.divide(data, markdown, **kw)
    _assert_addresses(data, divided)
    return divided


# --- Markdown -----------------------------------------------------------------

REPORT = """\
Prüfbericht 2026-17

# Bericht

Einleitung des Berichts.

## 4.1 Probenahme
### Proben A bis C

Drei Proben wurden entnommen.

## 4.2 Zugversuch

Die Zugfestigkeit betrug 480 MPa.

# Anhang

Tabellen.
"""


def test_markdown_divides_at_its_headings_down_to_the_split_level():
    found = divide(REPORT.encode(), True).sections
    assert [(s.heading, s.level) for s in found] == [
        ("", 0), ("Bericht", 1), ("4.1 Probenahme", 2), ("4.2 Zugversuch", 2),
        ("Anhang", 1)]
    # The preamble, then each section exactly from its heading to its last
    # line of text — the blank lines between sections belong to none.
    assert [(s.first_line, s.last_line) for s in found] == [
        (1, 1), (3, 5), (7, 10), (12, 14), (16, 18)]
    # A deeper heading stays inside its section, as text.
    assert found[2].text == ("## 4.1 Probenahme\n### Proben A bis C\n\n"
                             "Drei Proben wurden entnommen.")


def test_a_heading_followed_at_once_by_another_is_one_section():
    """"1 Einleitung" followed by "1.1 Anlass" with nothing between is one
    section under the first, not an empty one — as in a Word document."""
    found = divide(b"# 1 Einleitung\n\n## 1.1 Anlass\n\nText.\n", True).sections
    assert len(found) == 1
    assert found[0].heading == "1 Einleitung"
    assert found[0].text == "# 1 Einleitung\n\n## 1.1 Anlass\n\nText."


def test_the_split_level_is_a_parameter():
    found = divide(REPORT.encode(), True, split_level=1).sections
    assert [s.heading for s in found] == ["", "Bericht", "Anhang"]
    found = divide(REPORT.encode(), True, split_level=3).sections
    assert "Proben A bis C" not in [s.heading for s in found]  # merged upward


def test_setext_headings_divide_and_a_rule_does_not():
    text = ("Titel\n=====\n\nText.\n\nUnterkapitel\n------------\n\nMehr.\n\n"
            "- Punkt\n---\n\nEnde.\n")
    found = divide(text.encode(), True).sections
    assert [(s.heading, s.level) for s in found] == [
        ("Titel", 1), ("Unterkapitel", 2)]
    # `---` under a list item is a rule, not an underline.
    assert found[-1].text.endswith("- Punkt\n---\n\nEnde.")


def test_a_hash_in_fenced_code_is_code():
    text = ("# Eins\n\n```python\n# kein Kapitel\n\nx = 1\n```\n"
            "~~~\n## auch keins\n~~~\nTitel nach Code\n=====\n\nText.\n")
    found = divide(text.encode(), True).sections
    assert [s.heading for s in found] == ["Eins", "Titel nach Code"]
    assert "# kein Kapitel" in found[0].text
    assert "## auch keins" in found[0].text


def test_front_matter_is_not_divided_at_its_comments():
    text = "---\ntitle: Bericht\n# ein YAML-Kommentar\n---\n# Kapitel\n\nText.\n"
    found = divide(text.encode(), True).sections
    assert [s.heading for s in found] == ["", "Kapitel"]
    assert found[0].text == "---\ntitle: Bericht\n# ein YAML-Kommentar\n---"


def test_atx_headings_keep_their_words_and_lose_their_marks():
    found = divide(b"## Ergebnis ##\n\nText.\n\n#Kein Titel\n", True).sections
    assert found[0].heading == "Ergebnis"
    assert found[0].text.endswith("#Kein Titel")


def test_a_long_chapter_is_cut_at_a_paragraph_and_keeps_its_heading():
    paragraphs = "\n\n".join(f"Absatz {n}: " + "Wort " * 40 for n in range(12))
    text = f"# Lang\n\n{paragraphs}\n\n# Kurz\n\nEnde.\n"
    found = divide(text.encode(), True, max_chars=600).sections
    long = [s for s in found if s.heading == "Lang"]
    assert len(long) > 2
    for s in long:
        assert s.chars <= 600
        # Cut between paragraphs: every part starts with one.
        assert s.text.startswith(("# Lang", "Absatz "))
    # The continuation does not repeat the heading in its text: the text is
    # exactly its lines. The heading is its label.
    assert not long[1].text.startswith("# Lang")
    assert found[-1].heading == "Kurz"


# --- plain text -----------------------------------------------------------------

def test_plain_text_is_divided_at_paragraphs_collected_up_to_max_chars():
    paragraph = "Ein Satz über die Probe. " * 8   # ~200 characters
    text = "\n\n".join(paragraph.strip() for _ in range(10)) + "\n"
    found = divide(text.encode(), False, max_chars=500).sections
    assert len(found) == 5
    for s in found:
        assert s.chars <= 500
        assert s.text.count("\n\n") == 1      # two paragraphs each
    assert (found[0].first_line, found[0].last_line) == (1, 3)
    assert all(s.heading == "" and s.level == 0 for s in found)


def test_a_hash_in_plain_text_is_text():
    found = divide(b"# kein Titel\n\nText.\n", False).sections
    assert len(found) == 1 and found[0].heading == ""


def test_a_paragraph_without_end_is_cut_at_its_lines():
    """A log file has no blank lines; it is still cut into sections, at line
    boundaries, as it streams past."""
    text = "".join(f"2026-12-15 10:{n % 60:02d} Messwert {n}\n" for n in range(500))
    found = divide(text.encode(), False, max_chars=1000).sections
    assert len(found) > 10
    assert all(s.chars <= 1000 for s in found)
    assert found[0].first_line == 1 and found[-1].last_line == 500
    for a, b in zip(found, found[1:]):
        assert b.first_line == a.last_line + 1


def test_a_line_longer_than_a_section_is_cut_inside_it():
    words = " ".join(f"wort{n}" for n in range(800))     # ~6000 characters
    data = f"Vorher.\n\n{words}\n\nNachher.\n".encode()
    found = divide(data, False, max_chars=1000).sections
    middle = [s for s in found if s.first_line == 3]
    assert len(middle) > 5
    # Every piece cites the one line it is a piece of; the last may go on
    # into the paragraph after it.
    assert all(s.first_line == s.last_line == 3 for s in middle[:-1])
    assert all(s.chars <= 1000 for s in middle)
    # Cut at a space where there is one, so no word is split in two.
    assert all(s.text.endswith(" ") for s in middle[:-1])
    assert "".join(s.text for s in middle).split("\n")[0] == words


def test_a_line_without_spaces_is_cut_at_the_limit_in_any_encoding():
    data = codecs.BOM_UTF16_LE + ("ä€𝄞" * 1000).encode("utf-16-le")
    found = divide(data, False, max_chars=500).sections
    assert len(found) > 5
    assert "".join(s.text for s in found) == "ä€𝄞" * 1000


# --- line breaks and addresses ------------------------------------------------------

@pytest.mark.parametrize("brk", [b"\n", b"\r\n", b"\r"], ids=["lf", "crlf", "cr"])
def test_lines_are_counted_as_an_editor_counts_them(brk):
    data = brk.join([b"eins", b"zwei", b"", b"drei", b""])
    found = divide(data, False).sections
    assert [(s.first_line, s.last_line) for s in found] == [(1, 4)]
    assert found[0].text == "eins\nzwei\n\ndrei"
    divided = divide(data + b"vier", False)
    assert divided.lines == 5


def test_mixed_line_breaks_count_once_each():
    data = b"a\r\nb\rc\nd"
    assert [(s, e) for s, e, _ in d.lines(data, d.Encoding(d.UTF8))] == [
        (0, 1), (3, 4), (5, 6), (7, 8)]


# --- encodings ----------------------------------------------------------------------

def test_utf8_without_a_mark_is_utf8():
    divided = divide("Prüfung über 480 MPa\n".encode(), False)
    assert divided.encoding.name == d.UTF8
    assert divided.sections[0].text == "Prüfung über 480 MPa"


def test_a_utf8_mark_is_skipped_and_counted_in_the_bytes():
    data = codecs.BOM_UTF8 + "Prüfung\n\nZweiter Absatz\n".encode()
    divided = divide(data, False, max_chars=200)
    assert divided.encoding == d.Encoding(d.UTF8, 3, 1)
    assert divided.sections[0].start == 3
    assert divided.sections[0].text.startswith("Prüfung")


@pytest.mark.parametrize("name,bom", [(d.UTF16LE, codecs.BOM_UTF16_LE),
                                      (d.UTF16BE, codecs.BOM_UTF16_BE)])
def test_utf16_with_its_mark(name, bom):
    text = "# Prüfbericht\r\n\r\nZugfestigkeit 480 MPa\r\n\r\n## Anhang\r\nTabelle 𝄞\r\n"
    data = bom + text.encode(name)
    divided = divide(data, True)
    assert divided.encoding.name == name
    assert [s.heading for s in divided.sections] == ["Prüfbericht", "Anhang"]
    assert divided.sections[1].text == "## Anhang\nTabelle 𝄞"
    assert divided.sections[1].first_line == 5


def test_utf16_finds_no_break_inside_a_character():
    """Half of one character and half of the next can spell a line break to
    a byte search: U+0A41 U+0100 is `41 0A 00 01` in UTF-16 LE, and U+4100
    U+0A41 is `41 00 0A 41` in UTF-16 BE. Neither is one."""
    text = "a" + chr(0x0A41) + chr(0x0100) + chr(0x4100) + chr(0x0A41) + "b\nc"
    for name, bom in ((d.UTF16LE, codecs.BOM_UTF16_LE), (d.UTF16BE, codecs.BOM_UTF16_BE)):
        data = bom + text.encode(name)
        assert (b"\n\x00" if name == d.UTF16LE else b"\x00\n") in data[:12]
        divided = divide(data, False)
        assert divided.lines == 2, name


def test_anything_else_is_windows_1252():
    data = "Prüfung – Maße\n".encode("cp1252")
    divided = divide(data, False)
    assert divided.encoding.name == d.CP1252
    assert divided.sections[0].text == "Prüfung – Maße"


def test_the_five_undefined_bytes_are_read_as_a_browser_reads_them():
    data = b"\xe4 \x81\x8d\x8f\x90\x9d \x80\n"
    divided = divide(data, False)
    assert divided.sections[0].text == "ä \x81\x8d\x8f\x90\x9d €"


def test_a_nul_byte_is_no_text():
    with pytest.raises(d.Undecodable, match="NUL"):
        d.divide(b"PK\x03\x04\x00\x00binary", False)
    # NULs on one side, but not UTF-16 throughout (an unpaired surrogate).
    with pytest.raises(d.Undecodable, match="does not decode"):
        d.divide("Prüfung".encode("utf-16-le") + b"\x00\xd8A\x00", False)


@pytest.mark.parametrize("name", [d.UTF16LE, d.UTF16BE])
def test_utf16_without_its_mark_is_read_by_its_nuls(name):
    """2026-12-20: 3,296 text files of the house installation were refused as
    "holds NUL bytes — a binary file, or UTF-16 without a byte order mark",
    and the sentence was the diagnosis. Their NULs fall on one side of the
    code units; read as UTF-16 they are text."""
    text = "# Prüfbericht\r\n\r\nZugfestigkeit 480 MPa\r\n\r\n## Anhang\r\nMaße\r\n"
    divided = divide(text.encode(name), True)
    assert divided.encoding == d.Encoding(name, 0, 2)
    assert [s.heading for s in divided.sections] == ["Prüfbericht", "Anhang"]
    assert divided.sections[1].text == "## Anhang\nMaße"
    assert divided.sections[1].first_line == 5
    assert divided.sections[0].start == 0


def test_the_sniff_looks_at_the_head_only():
    """The viewer reads the same `SNIFF_BYTES` to decide, so a file whose head
    is UTF-16 is UTF-16 to both, whatever comes later."""
    head = ("a" * d.SNIFF_BYTES).encode(d.UTF16LE)
    assert d.utf16_without_bom(head + b"\x00\x00" * 5000) == d.UTF16LE
    assert d.utf16_without_bom(b"\x00\x00" * 4 + b"PK") is None


def test_a_mark_that_lies_is_refused():
    with pytest.raises(d.Undecodable, match="utf-8"):
        d.divide(codecs.BOM_UTF8 + b"ok \xff\xfe broken", False)
    with pytest.raises(d.Undecodable):
        d.divide(codecs.BOM_UTF16_LE + b"a\x00b", False)      # odd length


# --- nothing in it ----------------------------------------------------------------

@pytest.mark.parametrize("data", [b"", b"\n\n\n", b"   \r\n\t\n", codecs.BOM_UTF8])
def test_a_file_without_a_word_has_no_sections(data):
    for markdown in (True, False):
        divided = d.divide(data, markdown)
        assert divided.sections == []


# --- size --------------------------------------------------------------------------

def test_a_large_file_is_divided_whole_and_says_where_it_is():
    line = "2026-12-15 10:00:00 INFO Zugversuch Probe 17 Kraft 12.5 kN\n"
    paragraph = line * 9 + "\n"
    data = (paragraph * (24_000_000 // len(paragraph))).encode()
    seen: list[tuple[int, int]] = []
    divided = d.divide(data, False, progress=lambda done, total: seen.append((done, total)))
    assert divided.encoding.name == d.UTF8
    assert all(s.chars <= d.MAX_CHARS for s in divided.sections)
    first, last = divided.sections[0], divided.sections[-1]
    assert first.first_line == 1 and first.start == 0
    assert last.end == len(data) - 2 and last.last_line == divided.lines - 1
    # Every paragraph is in exactly one section, and none is split.
    assert sum(s.text.count("\n\n") + 1 for s in divided.sections) == \
        len(data) // len(paragraph)
    # It said where it was, more than once, and never past the end.
    assert len(seen) >= 1 and all(done <= total == len(data) for done, total in seen)
    # A sample of the addresses, the full check being quadratic.
    sample = d.Divided(divided.encoding, divided.sections[::997], divided.lines)
    for s in sample.sections:
        assert data[s.start:s.end].decode() == s.text

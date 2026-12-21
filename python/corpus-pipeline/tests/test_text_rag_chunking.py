"""The cut is reproducible, and it prefers the author's boundaries.

`text.chunk` is the retrieval unit of the textbook method (2026-09-28), and a
retrieval unit that moves is a corpus that has to re-embed. So the boundaries
are pinned here: paragraph before sentence before whitespace before the hard
limit, an overlap into the neighbour, a floor no rule may undercut, a tail
that joins its predecessor, and offsets that slice the original text — a
passage is never rewritten.
"""
from __future__ import annotations

from mpa_corpus.executors import chunk

SENTENCE = "Die Härte lag im Mittel bei 245 HV10. "


def _spans(pieces):
    return [(p["start"], p["end"]) for p in pieces]


def test_a_short_text_is_one_passage_and_nothing_is_rewritten():
    text = "  Zugversuch an Probe A.\n\nErgebnis: 355 MPa.  "
    pieces = chunk.chunk_text(text, target_chars=1500)
    assert len(pieces) == 1
    assert pieces[0]["text"] == "Zugversuch an Probe A.\n\nErgebnis: 355 MPa."
    assert text[pieces[0]["start"]:pieces[0]["end"]] == pieces[0]["text"]


def test_whitespace_has_no_passages():
    assert chunk.chunk_text("") == []
    assert chunk.chunk_text("  \n\t \n") == []


def test_the_cut_is_deterministic_and_slices_the_original():
    text = "\n\n".join(SENTENCE * 12 for _ in range(6))
    first = chunk.chunk_text(text, 600, 100, 150)
    second = chunk.chunk_text(text, 600, 100, 150)
    assert first == second
    for piece in first:
        assert text[piece["start"]:piece["end"]] == piece["text"]
        assert piece["text"] == piece["text"].strip()
    # In order, and every character of the text is in some passage.
    starts = [p["start"] for p in first]
    assert starts == sorted(starts)
    covered = set()
    for p in first:
        covered.update(range(p["start"], p["end"]))
    assert all(i in covered for i, c in enumerate(text) if not c.isspace())


def test_a_paragraph_boundary_beats_a_sentence_boundary():
    para = SENTENCE * 10                      # 380 characters
    text = para.strip() + "\n\n" + para.strip() + "\n\n" + para.strip()
    pieces = chunk.chunk_text(text, target_chars=500, overlap_chars=0,
                              min_chars=100)
    # The window holds the whole first paragraph and half the second; the
    # cut lands on the blank line, not on the last sentence that fits.
    assert pieces[0]["text"] == para.strip()
    assert pieces[1]["text"].startswith("Die Härte")


def test_a_sentence_boundary_beats_a_hard_cut():
    text = SENTENCE * 40                      # no blank line anywhere
    pieces = chunk.chunk_text(text, target_chars=500, overlap_chars=0,
                              min_chars=100)
    assert pieces[0]["text"].endswith("HV10.")
    assert all(p["text"].endswith("HV10.") for p in pieces[:-1])


def test_a_hard_cut_falls_on_whitespace_and_only_then_on_the_limit():
    words = " ".join(f"w{i}" for i in range(400))      # no punctuation
    pieces = chunk.chunk_text(words, target_chars=300, overlap_chars=0,
                              min_chars=50)
    assert all(not p["text"].endswith(" ") for p in pieces)
    assert all(len(p["text"]) <= 300 for p in pieces)
    assert " ".join(p["text"] for p in pieces) == words
    solid = "x" * 1000                                  # no whitespace at all
    hard = chunk.chunk_text(solid, target_chars=300, overlap_chars=0,
                            min_chars=50)
    assert [len(p["text"]) for p in hard] == [300, 300, 300, 100]


def test_passages_overlap_by_about_the_overlap_and_open_on_a_word():
    text = SENTENCE * 60
    pieces = chunk.chunk_text(text, target_chars=600, overlap_chars=120,
                              min_chars=100)
    assert len(pieces) > 2
    for before, after in zip(pieces, pieces[1:]):
        shared = before["end"] - after["start"]
        assert 0 < shared <= 120
        # Never mid-word: the character before the start is whitespace.
        assert text[after["start"] - 1].isspace()


def test_no_passage_is_shorter_than_the_floor_and_a_tail_joins_its_predecessor():
    text = SENTENCE * 20 + "Schluss."           # a tail of 8 characters
    pieces = chunk.chunk_text(text, target_chars=300, overlap_chars=40,
                              min_chars=120)
    assert all(len(p["text"]) >= 120 for p in pieces)
    assert pieces[-1]["text"].endswith("Schluss.")
    assert pieces[-1]["end"] == len(text)


def test_an_overlap_as_large_as_the_target_cannot_stand_still():
    text = SENTENCE * 50
    pieces = chunk.chunk_text(text, target_chars=200, overlap_chars=5000,
                              min_chars=5000)
    assert pieces and pieces[-1]["end"] == len(text.rstrip())
    assert len(pieces) < len(text)


def test_the_nearest_heading_above_a_passage_is_the_context():
    text = ("3 Ergebnisse\n\nDie Proben wurden geprüft.\n\n"
            "3.2 Zugversuch\n\nDie Streckgrenze lag bei 355 MPa.\n"
            "12. Januar 2020\nWeiterer Text.")
    assert chunk.nearest_heading(text, 0) == "3 Ergebnisse"
    assert chunk.nearest_heading(text, text.index("Die Proben")) == "3 Ergebnisse"
    assert chunk.nearest_heading(text, text.index("Die Streck")) == "3.2 Zugversuch"
    # A date is not a section, and a sentence is not a heading.
    assert chunk.nearest_heading(text, text.index("Weiterer")) == "3.2 Zugversuch"
    assert chunk.nearest_heading("Dies ist ein Satz.\nUnd noch einer.", 30) == ""
    assert chunk.nearest_heading("## Ergebnisse\n\nText", 10) == "Ergebnisse"


def test_the_context_line_names_report_place_and_heading():
    assert chunk.context_line("MPA_903_4711.pdf", "S. 7", "3.2 Zugversuch") == \
        "Bericht MPA_903_4711, S. 7, Abschnitt: 3.2 Zugversuch"
    assert chunk.context_line("ordner/Bericht.PDF", "", "") == "Bericht Bericht"
    assert chunk.context_line("", "S. 2", "") == "S. 2"
    assert chunk.context_line("", "", "") == ""

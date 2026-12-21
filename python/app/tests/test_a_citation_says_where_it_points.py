"""A citation carries a PLACE, and the place is the owner's word.

`[Quelle 3]` used to mean "report X, page 7" and it carried the 7 — an integer,
copied out of the address it already had, so every surface that showed a
citation put the word "Seite" in front of it and none of them could show one
into a spreadsheet's sheet. Since 2026-08-25 it carries the string the type
that owns the item rendered, and the host has no spelling of its own left.

What is checked here is the seam, not the rendering: that the host asks, that
what it asks for is registered and printed unchanged, and that a thing with no
place inside it gets none invented.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content
from backend.data.search import shared
from backend.services.agentgraph import sources


@pytest.fixture(autouse=True)
def _clean_types():
    yield
    content.reset()


def test_the_host_has_no_spelling_of_a_place_left():
    """The one that used to be hard-coded. `place_of` had a fallback under the
    template — `S.{page_no}`, read straight out of the locator — for the single
    type that declared none, and it disagreed with what `pdf/figure` renders
    for a crop on that same page of that same report."""
    page = {"item_type": content.PAGE, "locator": {"page_no": 7}}
    assert shared.place_of(page) == "S. 7"
    assert shared.place_of(page, "en-US") == "p. 7"

    # Nothing at all for a type nobody registered: not a page number read out
    # of an address the host is not entitled to parse.
    assert shared.place_of({"item_type": "gone/away",
                            "locator": {"page_no": 7}}) == ""


def test_a_hit_carries_its_address_and_nothing_beside_it():
    hit = shared.as_hit({"item_type": content.PAGE, "item_id": 3,
                         "locator": '{"page_no": 12}'})
    assert hit["locator"] == {"page_no": 12}
    assert "page_no" not in hit


def test_a_place_is_whatever_its_owner_says():
    content.register(content.ContentType(
        id="sheets/sheet", parent=content.FILE, locator={"sheet": "str"},
        label={"de": "Blatt {sheet}", "en-US": "Sheet {sheet}"}))
    hit = {"item_type": "sheets/sheet", "locator": {"sheet": "Zugversuch"}}
    assert shared.place_of(hit, "de") == "Blatt Zugversuch"

    reg = sources.new()
    sources.register(reg, "messungen.xlsx", shared.place_of(hit, "de"),
                     item_type="sheets/sheet", item_id=4)
    assert sources.items(reg)[0]["place"] == "Blatt Zugversuch"


def test_a_source_for_a_whole_report_has_no_place():
    """The document listing and `document_info` address the report itself. The
    listing used to register page 1 — a place nobody found anything at, and one
    that made the same report two sources depending on which tool named it."""
    reg = sources.new()
    a = sources.register(reg, "1998-0421.pdf", None, mpa_no="980421")
    b = sources.register(reg, "1998-0421.pdf", None, doc_type="Prüfbericht")
    assert a == b == 1
    assert sources.items(reg)[0]["place"] is None


def test_a_restored_citation_keeps_the_number_and_the_key_it_was_stored_under():
    """Chat load. Two places in one report restore as two sources: keyed the
    way they were keyed when they were written, or the second would land on the
    first's key and take its number in any later turn citing that report."""
    reg = sources.new()
    sources.restore(reg, {"no": 3, "file": "1998-0421.pdf", "place": "S. 7"})
    info = sources.items(reg)[0]
    assert info["no"] == 3 and info["place"] == "S. 7"
    sources.restore(reg, {"no": 4, "file": "1998-0421.pdf", "place": "S. 9"})
    assert [i["no"] for i in sources.items(reg)] == [3, 4]
    # A citation into the report as a whole is not either of them.
    assert sources.register(reg, "1998-0421.pdf", None) == 5


def test_which_part_a_person_means_by_a_number_is_the_types_business():
    """`content.numbered` — what "read me page 7" resolves against. It was
    `locator["page_no"] == n`, written out at the two places that ask."""
    content.register(content.ContentType(
        id="slides/slide", parent=content.FILE, locator={"slide": "int"}))
    content.register(content.ContentType(
        id="sheets/sheet", parent=content.FILE, locator={"sheet": "str"}))

    assert content.numbered(content.PAGE, {"page_no": 7}, 7)
    assert not content.numbered(content.PAGE, {"page_no": 8}, 7)
    # A field the host has never heard of, because the type declared it an int.
    assert content.numbered("slides/slide", {"slide": 7}, 7)
    # A type whose address carries no number takes part in no such comparison —
    # the caller falls back to the position, which is the host's own answer.
    assert not content.numbered("sheets/sheet", {"sheet": "7"}, 7)
    assert not content.numbered("gone/away", {"page_no": 7}, 7)

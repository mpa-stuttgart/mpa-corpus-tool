"""What a citation points at, since stage 7.

`[Quelle 3]` used to mean "report X, page 7". That is not an address: page 7 of
which generation, and what is page 7 of a spreadsheet? A citation now carries
the file, the generation those bytes were, the item and the item's LOCATOR —
the shape the content type declares and only its viewer interprets.

The registry is where two finds become one source, so the address has to reach
it: keyed by the item, the same page found twice by two different retrieval
arms is one citation, and the same page number in two generations is not.
"""
from __future__ import annotations

from backend.services.agentgraph import sources


def hit(item_id: int, page: int, version: int = 1, file_id: int = 1) -> dict:
    return {"filename": "1998-0421.pdf", "page_no": page, "file_id": file_id,
            "file_version": version, "item_type": "mpa/page",
            "item_id": item_id, "locator": {"page_no": page}}


def register(reg: dict, h: dict, **meta) -> int:
    from backend.services.agentgraph.tools import _address

    from backend.data.search import shared
    return sources.register(reg, h["filename"], shared.place_of(h),
                            **_address(h), **meta)


def test_a_citation_carries_its_address():
    reg = sources.new()
    no = register(reg, hit(42, 7))
    info = sources.items(reg)[0]
    assert no == 1
    assert (info["file_id"], info["file_version"]) == (1, 1)
    assert (info["item_type"], info["item_id"]) == ("mpa/page", 42)
    assert info["locator"] == {"page_no": 7}
    # And how it READS, rendered by the type that owns the item before it got
    # here. It was an integer page, and every surface that showed one put the
    # word "Seite" in front of it — right for a report, wrong for the first
    # file that is not one.
    assert (info["file"], info["place"]) == ("1998-0421.pdf", "S. 7")


def test_the_same_item_found_twice_is_one_source():
    reg = sources.new()
    first = register(reg, hit(42, 7), matches=["Riss"])
    second = register(reg, hit(42, 7), matches=["Zugfestigkeit"])
    assert first == second
    assert sources.items(reg)[0]["matches"] == ["Riss", "Zugfestigkeit"]


def test_the_same_page_in_two_generations_is_two_sources():
    """The page number is the same and the bytes are not. Collapsing them would
    put one citation number on two different passages."""
    reg = sources.new()
    old = register(reg, hit(42, 7, version=1))
    new = register(reg, hit(88, 7, version=2))
    assert old != new
    assert [s["file_version"] for s in sources.items(reg)] == [1, 2]


def test_a_source_without_an_address_is_still_a_source():
    """Document-level metadata is tied to no item, and may not be forced into
    an address it does not have."""
    reg = sources.new()
    no = sources.register(reg, "1998-0421.pdf", None)
    info = sources.items(reg)[0]
    assert no == 1 and info["place"] is None
    assert info["item_type"] is None and info["locator"] is None


def test_a_restored_chat_keeps_its_addresses():
    """A reopened conversation has to resolve its citations the same way a live
    turn does — the address is part of what is stored, not something recomputed
    from a report name."""
    reg = sources.new()
    sources.restore(reg, {"no": 3, "file": "1998-0421.pdf", "page": 7,
                          "file_id": 1, "file_version": 2,
                          "item_type": "mpa/page", "item_id": 88,
                          "locator": {"page_no": 7}})
    again = register(reg, hit(88, 7, version=2))
    assert again == 3, "the same item must not be numbered a second time"
    assert sources.items(reg)[0]["item_id"] == 88


def test_a_figure_citation_addresses_the_crop():
    """A figure is an item of its own type, and its locator is the rectangle on
    the page — not the page, which is what the tool reported before.

    The address travels WITH the hit now, because every picture hit comes
    through one loader. It used to be assembled here out of a page number and
    four coordinates, which was right for a crop and an invented rectangle for
    a picture that is a whole file."""
    from backend.services.agentgraph.tools import _figure_address

    locator = {"page_no": 4, "x0": 10.0, "y0": 20.0, "x1": 90.0, "y1": 60.0}
    address = _figure_address({"figure_id": 9, "item_type": "mpa/figure",
                               "page_no": 4, "locator": locator})
    assert address["item_type"] == "mpa/figure" and address["item_id"] == 9
    assert address["locator"] == locator


def test_a_source_for_a_whole_report_carries_no_place():
    """The file rung and the document listing address the report itself. A
    place there would be invented, and an invented one is what a citation
    into "somewhere in this report" used to look like."""
    reg = sources.new()
    register(reg, {"filename": "1998-0421.pdf", "file_id": 1, "file_version": 1,
                   "item_type": "mpa/file", "item_id": 1, "locator": {}})
    info = sources.items(reg)[0]
    assert info["place"] is None
    assert info["item_type"] == "mpa/file" and info["locator"] == {}

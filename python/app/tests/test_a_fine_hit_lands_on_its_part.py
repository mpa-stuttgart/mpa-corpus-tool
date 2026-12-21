"""A dense hit below the passage level is reported at the passage.

The evidence channel is the fine grain of the retrieval: a group of blocks
carrying one statement, matched on its own vector and CITED at the part it
slices. Until 2026-08-25 that resolution went through a number — the unit
recorded `page_from`, and the retrieval looked for the part carrying that page,
by locator first and by position after. It was the last thing in the search
that could only work for a report.

Now it is a walk up `items.parent_id` to the shallowest published level
(`content.is_passage`), which is the same question the keyword ladder asks
about its own scope. What is checked here is that walk, and that the hit keeps
the UNIT's words while taking the PART's address.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, projection
from backend.data import embeddings

pytestmark = pytest.mark.usefixtures("db")


@pytest.fixture()
def conn(db):
    c = db.connect()
    c.execute("INSERT INTO projects (id, name, created_at, updated_at)"
              " VALUES (1, 'P', 'x', 'x')")
    c.execute(
        "INSERT INTO files (id, project_id, name, path_in_project, filename,"
        " content_type, storage_plugin, storage_ref, content_version)"
        " VALUES (1, 1, 'b.pdf', 'b.pdf', 'b.pdf', 'application/pdf',"
        " 'builtin', 'b.pdf', 1)")
    yield c
    c.close()


def _page(conn, item_id, page_no, text):
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, ordinal, locator)"
        " VALUES (?, 1, 1, ?, ?, ?)",
        (item_id, content.PAGE, page_no - 1, '{"page_no": %d}' % page_no))
    projection.put_item_text(conn, content.PAGE, item_id, 1, text,
                             ordinal=page_no - 1, locator={"page_no": page_no},
                             file_version=1)


def _unit(conn, item_id, parent_id, text):
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, step_key) VALUES (?, 1, 1, ?, ?, 0, 'assemble')",
        (item_id, content.EVIDENCE, parent_id))
    projection.put_item_text(conn, content.EVIDENCE, item_id, 1, text,
                             ordinal=0, file_version=1)


def test_a_unit_hit_is_reported_at_the_part_that_holds_it(conn):
    _page(conn, 7, 12, "Ganzer Seitentext.")
    _unit(conn, 90, 7, "Die Streuung blieb unter fünf Prozent.")
    conn.commit()

    at = embeddings._at_passage(
        conn, {"item_type": content.EVIDENCE, "item_id": 90,
               "snippet": "Die Streuung blieb unter fünf Prozent.",
               "score": 0.9, "evidence_id": 90})

    # The PART's address — which generation, which item, and its own locator,
    # so the citation reads "S. 12" through the type that owns the page.
    assert (at["item_type"], at["item_id"]) == (content.PAGE, 7)
    assert at["file_id"] == 1 and at["file_version"] == 1
    assert at["locator"] == {"page_no": 12}
    assert "page_no" not in at
    # ...and the UNIT's words, because that is what matched.
    assert at["snippet"] == "Die Streuung blieb unter fünf Prozent."
    assert at["score"] == 0.9
    assert at["evidence_id"] == 90


def test_a_part_hit_is_already_where_it_belongs(conn):
    _page(conn, 7, 12, "Ganzer Seitentext.")
    conn.commit()
    at = embeddings._at_passage(
        conn, {"item_type": content.PAGE, "item_id": 7, "snippet": "s"})
    assert (at["item_type"], at["item_id"]) == (content.PAGE, 7)


def test_a_unit_whose_part_is_a_replaced_generation_is_dropped(conn):
    """The projection holds two generations side by side while a changed file
    is re-derived, and a vector set outlives the bytes it was made from. A hit
    into replaced bytes reads exactly like one into a report that still
    exists."""
    conn.execute("UPDATE files SET content_version = 2 WHERE id = 1")
    _page(conn, 7, 12, "Alter Seitentext.")
    _unit(conn, 90, 7, "Alte Aussage.")
    conn.commit()

    assert embeddings._at_passage(
        conn, {"item_type": content.EVIDENCE, "item_id": 90}) is None


def test_a_unit_with_no_part_above_it_is_dropped(conn):
    """A unit the assembly could not hang anywhere — no blocks, so no part it
    begins on. There is nothing to cite, and inventing the file would offer the
    report as a passage hit."""
    _unit(conn, 90, None, "Aussage ohne Ort.")
    conn.commit()

    assert embeddings._at_passage(
        conn, {"item_type": content.EVIDENCE, "item_id": 90}) is None


def test_the_channel_of_a_fine_type_is_an_arm_and_a_crop_is_not(conn, monkeypatch):
    """Which declared channels become retrieval arms, and how.

    A crop is a hit of its OWN — the picture search finds it, the index holds
    what was said about it — so folding it in here would offer the same
    statement twice. An evidence unit is not published at all; it exists to be
    matched finely and reported upwards. `indexable` is the difference, and it
    is read off the registry rather than written down."""
    # Every declared set holds vectors here; an empty one is the next test.
    monkeypatch.setattr(embeddings, "_load_matrix",
                        lambda *a, **k: ([1], [1], object()))
    content.register(content.ContentType(
        id="pdf/figure", parent=content.PAGE, visual="drawn"))
    try:
        arms = dict(embeddings._passage_arms(
            conn, "q", limit=5, filters=None, model="m",
            channels_declared=[
                {"item_type": content.PAGE, "vector_step": "v",
                 "source_step": "s"},
                {"item_type": content.EVIDENCE, "vector_step": "ve",
                 "source_step": "assemble"},
                {"item_type": "pdf/figure", "vector_step": "vf",
                 "source_step": "detect"},
            ],
            visual_model=None))
    finally:
        content.reset()

    assert f"items:{content.PAGE}" in arms
    assert f"items:{content.EVIDENCE}" in arms
    assert "items:pdf/figure" not in arms


def test_an_arm_over_vectors_the_dataset_does_not_hold_is_left_out(conn, monkeypatch):
    """A declared channel whose vector set is empty did not search anything —
    it is left out of the trace instead of reading "no hits · 0 ms" under every
    query (the report corpus declares a picture channel it has no pictures
    for)."""
    held = {("item", "v"), ("item_visual", "vis")}
    monkeypatch.setattr(
        embeddings, "_load_matrix",
        lambda conn, kind, step, *a, **k:
            ([1], [1], object()) if (kind, step) in held else (None, None, None))
    arms = dict(embeddings._passage_arms(
        conn, "q", limit=5, filters=None, model="m",
        channels_declared=[
            {"item_type": content.PAGE, "vector_step": "v",
             "visual_step": "vis-empty", "source_step": "s"},
            {"item_type": content.EVIDENCE, "vector_step": "ve-empty",
             "source_step": "assemble"},
        ],
        visual_model=None))
    assert set(arms) == {f"items:{content.PAGE}"}

"""A hit in a deep reading is reported at the page it hangs under.

`mpa/analysis` (2026-09-28) is what a vision model says a page's picture shows
— indexed under its own type, published beside the page's text, and never a
hit of its own: the keyword arm and the dense arm both find it on its own rows
and cite it at the page (`embeddings._at_passage`), so a value that only a
diagram carries opens the page that carries the diagram. What is checked here
is that walk for both arms, that the reranker is handed the words that
matched, and that the picture types stay out of it.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, projection, testing
from backend.data import embeddings
from backend.data.search import shared as search_shared

pytestmark = pytest.mark.usefixtures("db")

PAGE_TEXT = "Seite 4: Zugversuch an Probe A1, Werkstoff 1.4301."
ANALYSIS_TEXT = ("## Aufbau\nBild 7: Härteverlauf.\n\n## Diagramme\nBild 7: "
                 "Härteverlauf HV10 quer zur Naht, Maximum 318 HV10 in der WEZ. "
                 "Ablesegenauigkeit: Raster 20 HV10.\n\n## Unsicher\nkeine")
# Fingerprint-shaped, because a data state's keys are spliced into SQL and
# anything that does not look like `graph.step_key` is dropped rather than
# quoted (`shared.steps_sql`).
PUBLISH_PAGE, PUBLISH_ANALYSIS = "a1a1a1a1a1a1a1a1", "b2b2b2b2b2b2b2b2"


@pytest.fixture()
def conn(db):
    c = db.connect()
    c.execute("INSERT INTO projects (id, name, created_at, updated_at)"
              " VALUES (1, 'P', 'x', 'x')")
    c.execute(
        "INSERT INTO files (id, project_id, name, path_in_project, filename,"
        " content_type, storage_plugin, storage_ref, content_version, parts,"
        " part_type) VALUES (1, 1, 'b.pdf', 'b.pdf', 'b.pdf',"
        " 'application/pdf', 'builtin', 'b.pdf', 1, 1, 'mpa/page')")
    c.execute(
        "INSERT INTO items (id, file_id, file_version, type, ordinal, locator)"
        " VALUES (7, 1, 1, ?, 3, '{\"page_no\": 4}')", (content.PAGE,))
    projection.put_item_text(c, content.PAGE, 7, 1, PAGE_TEXT, ordinal=3,
                             locator={"page_no": 4}, file_version=1,
                             step_key=PUBLISH_PAGE)
    c.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, step_key) VALUES (90, 1, 1, ?, 7, 0, 'analyze')",
        (content.ANALYSIS,))
    projection.put_item_text(c, content.ANALYSIS, 90, 1, ANALYSIS_TEXT,
                             ordinal=0, file_version=1,
                             step_key=PUBLISH_ANALYSIS)
    c.commit()
    yield c
    c.close()


def _state(conn, *steps):
    return search_shared.with_state(
        conn, None, {"text_steps": list(steps), "attribute_steps": None,
                     "fields": []})


CHANNEL = {"item_type": content.ANALYSIS, "source_step": "analyze",
           "vector_step": PUBLISH_ANALYSIS, "visual_step": ""}


def test_which_types_are_reported_upward():
    """Below the passage and not a subject: the evidence unit and the deep
    reading. A crop is a hit of its own through the picture search."""
    assert embeddings.reported_upward(content.ANALYSIS)
    assert embeddings.reported_upward(content.EVIDENCE)
    assert not embeddings.reported_upward(testing.FIGURE)
    assert not embeddings.reported_upward(content.PAGE)
    # Only the INDEXED ones get a keyword arm: an evidence unit has no row in
    # the index to find.
    assert embeddings.keyword_upward_types([
        CHANNEL, {"item_type": content.EVIDENCE, "vector_step": "ve"},
        {"item_type": testing.FIGURE, "vector_step": "vf"},
        {"item_type": content.PAGE, "vector_step": "vp"},
    ]) == [content.ANALYSIS]


def test_a_dense_hit_on_an_analysis_takes_the_pages_address(conn):
    at = embeddings._at_passage(
        conn, {"item_type": content.ANALYSIS, "item_id": 90,
               "snippet": "Maximum 318 HV10", "score": 0.7})
    assert (at["item_type"], at["item_id"]) == (content.PAGE, 7)
    assert at["locator"] == {"page_no": 4}
    assert at["snippet"] == "Maximum 318 HV10"
    # Where it was found rides along, for the reranker.
    assert (at["matched_type"], at["matched_id"]) == (content.ANALYSIS, 90)


def test_a_page_hit_carries_no_matched_type(conn):
    at = embeddings._at_passage(
        conn, {"item_type": content.PAGE, "item_id": 7, "snippet": "s"})
    assert "matched_type" not in at


def test_the_keyword_arm_finds_a_word_only_the_diagram_says(conn):
    """`Ablesegenauigkeit` is nowhere in the page's text: only the deep
    reading carries it. The arm finds the analysis and cites the page."""
    hits = embeddings._sub_passage_keyword_hits(
        conn, "Ablesegenauigkeit", 5, _state(conn, PUBLISH_PAGE,
                                              PUBLISH_ANALYSIS),
        content.ANALYSIS)
    assert [(h["item_type"], h["item_id"]) for h in hits] == [(content.PAGE, 7)]
    assert "Ablesegenauigkeit" in hits[0]["snippet"]
    assert hits[0]["matched_type"] == content.ANALYSIS


def test_the_keyword_arm_reads_only_the_states_own_projection(conn):
    """Another pipeline's deep readings are not this state's: scoped by the
    publishing step like every other read (`shared.scope_sql`)."""
    hits = embeddings._sub_passage_keyword_hits(
        conn, "Ablesegenauigkeit", 5, _state(conn, PUBLISH_PAGE),
        content.ANALYSIS)
    assert hits == []


def test_hybrid_retrieval_runs_the_arm_and_fuses_it_on_the_page(conn):
    """The whole path: the ladder finds nothing for the word, the analysis arm
    finds the page through its deep reading, and the channel record names the
    arm — no phase is hidden."""
    hits, hints, channels = embeddings.search_hybrid(
        conn, "Ablesegenauigkeit", limit=5, candidates=5, model="m",
        filters=_state(conn, PUBLISH_PAGE, PUBLISH_ANALYSIS),
        channels_declared=[CHANNEL])
    assert [(h["item_type"], h["item_id"]) for h in hits] == [(content.PAGE, 7)]
    by_id = {ch["id"]: ch for ch in channels}
    assert by_id["bm25"]["count"] == 0
    assert by_id[f"keyword:{content.ANALYSIS}"]["count"] == 1


def test_a_page_found_by_its_text_and_by_its_reading_is_one_hit(conn):
    """`Härteverlauf` is in the deep reading; `Probe` only in the page text.
    Both arms fire for a question naming both, and the fusion keys on the
    page's address, so the page is one find and not two."""
    hits, _, channels = embeddings.search_hybrid(
        conn, "Probe Härteverlauf", limit=5, candidates=5, model="m",
        filters=_state(conn, PUBLISH_PAGE, PUBLISH_ANALYSIS),
        channels_declared=[CHANNEL])
    assert [(h["item_type"], h["item_id"]) for h in hits] == [(content.PAGE, 7)]
    counts = {ch["id"]: ch["count"] for ch in channels}
    assert counts["bm25"] == 1 and counts[f"keyword:{content.ANALYSIS}"] == 1


def test_the_reranker_reads_the_words_that_matched_first(conn, monkeypatch):
    """A page whose diagram carries the value is judged on the diagram's
    reading and not only on the top of the page."""
    from backend.services import rerank as rerank_service

    seen = {}

    def api(model, query, documents, count, timeout=None):
        seen["documents"] = documents
        return [0.0] * count

    monkeypatch.setattr(rerank_service, "_rerank_api", api)
    hits = embeddings._sub_passage_keyword_hits(
        conn, "Ablesegenauigkeit", 5, _state(conn, PUBLISH_PAGE,
                                              PUBLISH_ANALYSIS),
        content.ANALYSIS)
    plain = {"item_type": content.PAGE, "item_id": 7, "filename": "b.pdf",
             "snippet": "irrelevant", "locator": {"page_no": 4}}
    rerank_service.rerank_hits(conn, "Ablesegenauigkeit", [hits[0], plain],
                               "qwen3-reranker-8b",
                               text_steps=[PUBLISH_PAGE, PUBLISH_ANALYSIS])
    docs = seen["documents"]
    assert docs[0].startswith("Bild 7: Härteverlauf HV10") or \
        "Ablesegenauigkeit" in docs[0][:200]
    assert ">>" not in docs[0] and "<<" not in docs[0]
    assert PAGE_TEXT in docs[0]
    # A context line, then the page's own text (2026-11-29).
    assert docs[1] == "b.pdf S. 4\n" + PAGE_TEXT or (
        docs[1].startswith("b.pdf") and docs[1].endswith(PAGE_TEXT))

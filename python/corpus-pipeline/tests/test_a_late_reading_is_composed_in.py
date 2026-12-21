"""A better reading that arrives later gets composed in, with nobody asking.

This is the scenario the whole aspect design is for, end to end:

1. The baseline is the text layer a file already carries, and it costs no model.
   It runs for every file, because nothing gates it.
2. The expensive arm — a VLM transcription — is capped with an aspect of its own,
   so it runs only where somebody asked for it.
3. `text.compose` merges whatever arms have something to say, nearest first, so a
   file without the expensive arm simply has the baseline reading. That already
   worked: compose never waits.
4. And when the aspect is granted a week later and the better reading appears,
   compose RECOMPOSES. That is what did not work, and what `C_COMPOSED` is for:
   with row-existence completion compose had settled page 42 long ago, and the
   improvement sat in `item_statements` read by nobody.

Step 4 is the test that matters. It is also the one that would have been easiest
to declare finished without: every individual piece works, and the only symptom
of the gap is a corpus quietly serving the worse text for ever.
"""
from __future__ import annotations

import pytest

from mpa_corpus import (aspects, content, graph as pipelines, plugins,
                        statements, work)
from mpa_corpus.testing import seed_document


#: The cheap reader: it lifts the text layer a file already carries. Nothing
#: gates it, so it is the baseline every file gets.
BASELINE = "native"
#: The expensive arm — a VLM transcription — capped with an aspect of its own.
BETTER = "transcribe"
COMPOSE = "compose"

#: The aspect the expensive arm is capped with.
VLM_TEXT = "vlm-text"


@pytest.fixture
def plugin():
    """A format plugin with TWO page-text producers: the cheap reader that lifts
    the layer a file already carries, and the model that looks at the page.

    Two kinds and not two instances of one, because a step's fingerprint is
    kind + params + upstream — two identical instances off the same divider
    would BE the same step. Which is also the real shape: the seed puts a
    part-router in front of two different readers and joins them in
    `text.compose`.
    """
    plugins.reset()
    content.reset()
    manifest = plugins.parse({
        "id": "pdf", "contract": "1.0", "version": "2026-09-13.1",
        "name": {"de": "PDF", "en-US": "PDF"},
        "presentation": {"file_types": [
            {"content_type": "application/pdf", "extensions": [".pdf"],
             "subdivides": content.PAGE}]},
        "analysis": {"nodes": [
            {"kind": "extract", "input_type": content.FILE,
             "output_type": content.PAGE, "group": "ingest", "text": True},
            # The baseline: no model, nothing gates it.
            {"kind": "native", "input_type": content.PAGE, "group": "detect",
             "name": {"de": "Textlayer lesen", "en-US": "Read the text layer"},
             "text": True},
            # The expensive one, capped by its own aspect in the graph below.
            {"kind": "transcribe", "input_type": content.PAGE, "group": "model",
             "name": {"de": "Seite transkribieren", "en-US": "Transcribe"},
             "text": True},
        ]},
    })
    plugins.enable(manifest)
    try:
        yield manifest
    finally:
        plugins.reset()
        content.reset()


@pytest.fixture
def spine(db, plugin):
    """divide → {native, transcribe} → compose, with ONLY the transcription
    annotated.

    The shape of the seeded text spine, and exactly the configuration asked for:
    one annotation, on one node, everything else still running.
    """
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": BASELINE, "kind": "pdf:native", "params": {}},
        {"node_id": BETTER, "kind": "pdf:transcribe", "params": {},
         "aspects": [VLM_TEXT]},
        {"node_id": COMPOSE, "kind": "text.compose", "params": {}},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": BASELINE,
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": BETTER,
         "to_port": "in"},
        # The model arm is NEARER to compose than the cheap reader, which is how
        # precedence is expressed: `statements.pick_sql` coalesces nearest-first,
        # so the wiring decides which reading wins.
        {"from_node": BETTER, "from_port": "out", "to_node": COMPOSE,
         "to_port": "text"},
        {"from_node": BASELINE, "from_port": "out", "to_node": COMPOSE,
         "to_port": "text"},
    ]
    created = pipelines.create(conn, "Spine", nodes, edges)
    pipeline = pipelines.get_pipeline(conn, created["id"])
    conn.commit()
    yield conn, pipeline
    conn.close()


def _node(pipeline, node_id):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _pending(conn, pipeline, node_id):
    built = work.pending_sql(pipeline, _node(pipeline, node_id))
    if built is None:
        return set()
    sql, params = built
    return {r[0] for r in conn.execute(sql, params)}


def _say(conn, pipeline, node_id, item_id, text):
    """One arm records its reading of a page, as its executor would — the
    statement AND the outcome row.

    Both, because they answer different questions and the derivation reads both:
    the statement is the candidate text, the outcome is what makes the item
    ARRIVE at the step below (`work._branch_filters`). A reading without an
    outcome is a step that said something without finishing, and nothing
    downstream would see it.
    """
    statements.put_reading(conn, content.PAGE, item_id,
                           _node(pipeline, node_id)["step_key"], text)
    _finished(conn, pipeline, node_id, item_id)
    conn.commit()


def _finished(conn, pipeline, node_id, item_id):
    """The outcome row, against whichever unit this node works on — a divider
    settles the FILE, a page step settles the page."""
    node = _node(pipeline, node_id)
    unit = work.item_type(pipeline, node)
    target_id = 1 if unit == content.FILE else item_id
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?,?, 'out', '2026-09-13T00:00:00Z')",
        (node["step_key"], content.target_kind(unit), target_id))


def _composed(conn, pipeline, item_id):
    return statements.text_of(conn, content.PAGE, item_id,
                              _node(pipeline, COMPOSE)["step_key"])


def test_the_expensive_arm_is_off(spine):
    """One annotation gates one node, and the two pages of an ungranted report
    are no work for it."""
    conn, pipeline = spine
    assert _pending(conn, pipeline, BETTER) == set()


def test_compose_works_from_the_baseline_alone(spine):
    """A file nobody granted the aspect to still gets a text — it is just the
    worse one. That is the difference between a corpus that is poorer and one
    that is silent."""
    conn, pipeline = spine
    page = 101
    _say(conn, pipeline, BASELINE, page, "Textlayer der Seite")

    assert page in _pending(conn, pipeline, COMPOSE)
    _say(conn, pipeline, COMPOSE, page, "Textlayer der Seite")
    assert page not in _pending(conn, pipeline, COMPOSE)
    assert _composed(conn, pipeline, page) == "Textlayer der Seite"


def test_granting_the_aspect_opens_the_arm(spine):
    conn, pipeline = spine
    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 (f'["{VLM_TEXT}"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()
    assert _pending(conn, pipeline, BETTER) == {101, 102}


def test_a_late_reading_makes_compose_pending_again(spine):
    """The assertion this file exists for, on the case the holdings actually
    have: a SCAN.

    The cheap reader runs and finds nothing — there is no text layer, which is
    true of 38 reports here. Compose settles the page on that nothing. Then
    somebody grants the aspect, the model reads the page, and compose owes work
    again — with nothing invalidating anything and nobody telling it.

    An empty reading does not shadow the one below it (`statements.pick_sql`
    skips it), so this needs no precedence between the two arms — which is just
    as well, because the graph has no way to express one yet.
    """
    conn, pipeline = spine
    page = 101
    _say(conn, pipeline, BASELINE, page, "")        # a scan: no text layer
    _say(conn, pipeline, COMPOSE, page, "")
    assert page not in _pending(conn, pipeline, COMPOSE)

    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 (f'["{VLM_TEXT}"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()
    assert page in _pending(conn, pipeline, BETTER)

    _say(conn, pipeline, BETTER, page, "Sauber transkribierte Seite")
    assert page in _pending(conn, pipeline, COMPOSE)

    # And once it runs again, the transcription IS the text of record.
    _say(conn, pipeline, COMPOSE, page, "Sauber transkribierte Seite")
    assert page not in _pending(conn, pipeline, COMPOSE)
    assert _composed(conn, pipeline, page) == "Sauber transkribierte Seite"


def test_a_reading_that_changes_makes_compose_pending_again(spine):
    """The same property without a second arm at all: a producer that says
    something different — a recompute, a better model on the same node — is
    composed in again. Value comparison, not row existence."""
    conn, pipeline = spine
    page = 101
    _say(conn, pipeline, BASELINE, page, "Erste Lesung")
    _say(conn, pipeline, COMPOSE, page, "Erste Lesung")
    assert page not in _pending(conn, pipeline, COMPOSE)

    _say(conn, pipeline, BASELINE, page, "Bessere Lesung")
    assert page in _pending(conn, pipeline, COMPOSE)


def test_an_arm_that_says_nothing_does_not_shadow_the_one_below(spine):
    """A step that ran and came back empty must not win the precedence — the
    rule `pick_sql` already had, and value comparison must not break it."""
    conn, pipeline = spine
    page = 101
    _say(conn, pipeline, BASELINE, page, "Textlayer der Seite")
    _say(conn, pipeline, BETTER, page, "")
    _say(conn, pipeline, COMPOSE, page, "Textlayer der Seite")
    assert page not in _pending(conn, pipeline, COMPOSE)


def test_a_page_no_arm_has_read_is_not_pending_for_ever(spine):
    """A blank page: every arm says nothing, compose has nothing to write, and
    '' == '' settles it. Without this a blank page would be scheduled every
    tick and never finish."""
    conn, pipeline = spine
    _say(conn, pipeline, BASELINE, 101, "")
    assert 101 not in _pending(conn, pipeline, COMPOSE)


def test_compose_is_pending_for_a_page_it_has_never_seen(spine):
    """The LEFT JOIN half: no row of its own is NULL, which differs from any
    reading, so a page it has never composed is owed."""
    conn, pipeline = spine
    _say(conn, pipeline, BASELINE, 101, "Textlayer")
    assert 101 in _pending(conn, pipeline, COMPOSE)


def test_a_composed_row_still_counts_as_arrival_downstream(spine):
    """`C_COMPOSED` changes only the PENDING question. A merge writes a reading
    like any other producer, so everything downstream of it waits on the row
    exactly as before."""
    conn, pipeline = spine
    nt_completion = work.node_types.get("text.compose").completion
    assert nt_completion == work.node_types.C_COMPOSED
    entry = work._completion_of(nt_completion, content.PAGE)
    assert entry is not None
    assert entry[0] == content.derived(content.PAGE).statements[0]

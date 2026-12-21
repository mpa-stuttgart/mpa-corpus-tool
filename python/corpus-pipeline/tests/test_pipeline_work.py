"""The derivation fixes of 2026-08-17/18 — each one found on the live
Advanced run.

  * A document-unit step fed by a page-unit step waits for EVERY page of the
    report (metadata was extracted from half-finished transcriptions and
    stored as final).
  * Projections derive work like every other step (they previously never ran
    at all — new analyses would never have reached the projected text or the
    FTS index). Only the active pipeline was allowed to, until the projection
    became step-keyed on 2026-08-26 and every pipeline got its own.
  * The description of record follows the path a figure took (human decision
    over quality analysis over first interpretation) — never the crosscheck's
    probe text, which the old nearest-C_FIGURE_DESC lookup picked in the
    Advanced graph.
  * Text-less crops and blank step-texts are out of scope instead of being a
    permanent phantom backlog.
  * A generic step's `attempt` row keeps the item pending instead of closing
    it, which is what lets the slice guard cover classify/route as well.
"""
from __future__ import annotations

import pytest


from mpa_corpus import content, testing
from mpa_corpus import graph as pipelines
from mpa_corpus import work
from mpa_corpus.testing import create_pipeline as _pipeline
from mpa_corpus.testing import demo_graph as _graph
from mpa_corpus.testing import seed_document as _doc
from mpa_corpus.testing import seed_figure as _figure
from mpa_corpus.testing import seed_outcome as _outcome
from mpa_corpus.testing import seed_page_text as _page_text
from mpa_corpus.testing import seed_statement as _statement

pytestmark = []


def test_priority_changes_order_without_filtering_other_files(db, monkeypatch):
    from dataclasses import replace
    from mpa_corpus import runtime
    conn = db.connect()
    p, by_id = _pipeline(conn)
    first = _doc(conn, doc_id=1, pages=2)
    second = _doc(conn, doc_id=2, pages=2)
    node = by_id['transcribe']
    original = runtime.config()
    monkeypatch.setattr(runtime, 'config', lambda: replace(original, priority_file_ids=(1,)))
    assert work.has_priority_pending(conn, p, node)
    found = work.next_items(conn, p, node, 10)
    assert set(found) == set(first + second)
    assert set(found[:2]) == set(first)
    for ident in first:
        _page_text(conn, ident, node['step_key'])
    assert not work.has_priority_pending(conn, p, node)
    assert set(work.next_items(conn, p, node, 10)) == set(second)
    conn.close()


# --- Unit bridges -----------------------------------------------------------

def test_a_document_step_waits_for_every_page_of_the_report(db):     # noqa: F811
    """Metadata hangs (via the projection) off the page transcription. With one
    of two pages transcribed the report must NOT be offered — extract_one
    would read half a transcription and store the result as final."""
    conn = db.connect()
    p, by_id = _pipeline(conn)
    page_ids = _doc(conn, pages=2)
    meta, transcribe = by_id["meta"], by_id["transcribe"]

    assert work.pending_count(conn, p, meta) == 0       # nothing transcribed

    _page_text(conn, page_ids[0], transcribe["step_key"])
    assert work.pending_count(conn, p, meta) == 0       # half transcribed

    _page_text(conn, page_ids[1], transcribe["step_key"])
    assert work.pending_count(conn, p, meta) == 1       # all pages settled
    conn.close()


def test_a_finally_failed_page_does_not_hold_the_report_hostage(db):     # noqa: F811
    """One poisoned page out of forty must not block a report's metadata
    forever: a final error row settles the page, and the report arrives with
    the pages that DID make it."""
    conn = db.connect()
    p, by_id = _pipeline(conn)
    page_ids = _doc(conn, pages=2)
    meta, transcribe = by_id["meta"], by_id["transcribe"]

    _page_text(conn, page_ids[0], transcribe["step_key"])
    _outcome(conn, transcribe["step_key"], content.PAGE, page_ids[1], "error",
             {"attempts": 3, "error": "VLM kaputt"})
    assert work.pending_count(conn, p, meta) == 1

    # But a report where NOTHING succeeded has nothing to read: not pending.
    _doc(conn, doc_id=2, pages=1, name="MPA_904_0001.pdf")
    _outcome(conn, transcribe["step_key"], content.PAGE, 201, "error",
             {"attempts": 3, "error": "VLM kaputt"})
    assert work.pending_count(conn, p, meta) == 1
    conn.close()


def test_embed_pages_scope_reads_the_steps_own_text_version(db):     # noqa: F811
    """A page whose transcription came back empty is not embeddable — even
    when the ACTIVE projection (another pipeline's text) is rich. The old
    scope read pages.char_count and would have embedded the empty string."""
    conn = db.connect()
    nodes, edges = _graph()
    nodes.append({"node_id": "embed_pages", "kind": "store.item",
                  "params": {"model": "qwen3-embedding:4b"},
                  "pos_x": 400, "pos_y": 0})
    edges.append({"from_node": "project", "from_port": "out",
                  "to_node": "embed_pages", "to_port": "in"})
    p = pipelines.create(conn, "MitEmbed", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    page_ids = _doc(conn, pages=2)
    transcribe, embed = by_id["transcribe"], by_id["embed_pages"]

    _page_text(conn, page_ids[0], transcribe["step_key"],
               "Ein ordentlicher Seitentext mit Inhalt.")
    _page_text(conn, page_ids[1], transcribe["step_key"], "")
    assert work.pending_count(conn, p, embed) == 1
    conn.close()


def test_a_completed_empty_page_does_not_block_document_metadata(db):
    conn = db.connect()
    p, by_id = _pipeline(conn)
    page_ids = _doc(conn, pages=2)
    meta, transcribe = by_id["meta"], by_id["transcribe"]
    _page_text(conn, page_ids[0], transcribe["step_key"])
    assert work.pending_count(conn, p, meta) == 0
    _outcome(conn, transcribe["step_key"], content.PAGE, page_ids[1], "empty")
    assert work.pending_count(conn, p, meta) == 1
    blank_ids = _doc(conn, doc_id=2, pages=1, name="empty.pdf")
    _outcome(conn, transcribe["step_key"], content.PAGE, blank_ids[0], "empty")
    assert work.pending_count(conn, p, meta) == 1
    conn.close()


@pytest.mark.parametrize("reading,outcome,ready", [
    (None, "empty", 1), ("", "out", 1), (None, "error", 1),
    (None, "attempt", 0), ("Not composed yet", "out", 0),
])
def test_empty_and_failed_readings_pass_through_composition_to_metadata(
        db, reading, outcome, ready):
    conn = db.connect()
    nodes, edges = _graph()
    nodes.append({"node_id": "compose", "kind": "text.compose", "params": {},
                  "pos_x": 200, "pos_y": 0})
    for edge in edges:
        if edge["from_node"] == "transcribe":
            edge["from_node"] = "compose"
    edges.append({"from_node": "transcribe", "from_port": "out",
                  "to_node": "compose", "to_port": "text"})
    p = pipelines.create(conn, "Empty readings", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    page_ids = _doc(conn, pages=2)
    _page_text(conn, page_ids[0], by_id["transcribe"]["step_key"], "Readable first page")
    _page_text(conn, page_ids[0], by_id["compose"]["step_key"], "Readable first page")
    if reading is not None:
        _page_text(conn, page_ids[1], by_id["transcribe"]["step_key"], reading)
    _outcome(conn, by_id["transcribe"]["step_key"], content.PAGE, page_ids[1], outcome)
    assert work.pending_count(conn, p, by_id["meta"]) == ready
    conn.close()


# --- Projections ------------------------------------------------------------

def test_projection_work_derives_against_this_pipelines_own_rows(db):  # noqa: F811
    """store.item pending = parts whose projection differs from the wanted
    version, in THIS step's rows.

    It used to derive only for the active pipeline, and that was not a rule
    about projections but about the table: there was one row per item, so a
    second pipeline publishing would have overwritten the first one's every
    slice. The rows are step-keyed since 2026-08-26, so every pipeline holds
    its own answer and `active` decides nothing here — what it still decides is
    the legacy COLUMNS on `files`, which are one per corpus."""
    conn = db.connect()
    p, by_id = _pipeline(conn)
    page_ids = _doc(conn, pages=1)
    transcribe, project = by_id["transcribe"], by_id["project"]

    _page_text(conn, page_ids[0], transcribe["step_key"], "Neuer Text")
    assert work.pending_count(conn, p, project) == 1
    assert work.pending_count(conn, p, project, active=True) == 1

    # Projected under ANOTHER step: still pending, because that is somebody
    # else's answer about this page and not this step's.
    conn.execute("UPDATE item_text SET text = 'Neuer Text', step_key = 'fremd'"
                 " WHERE item_type = ? AND item_id = ?",
                 (content.PAGE, page_ids[0]))
    conn.commit()
    assert work.pending_count(conn, p, project) == 1

    # Projected under its own: no difference, no work.
    conn.execute("UPDATE item_text SET step_key = ?"
                 " WHERE item_type = ? AND item_id = ?",
                 (project["step_key"], content.PAGE, page_ids[0]))
    conn.commit()
    assert work.pending_count(conn, p, project) == 0
    conn.close()


def test_store_figure_projects_the_decided_statement(db):     # noqa: F811
    """The projection publishes the description of record — the human
    decision where one exists, the quality analysis before the first
    interpretation, and NEVER the crosscheck's probe text."""
    from mpa_corpus import runner

    conn = db.connect()
    p, by_id = _pipeline(conn, advanced=True)
    page_ids = _doc(conn, pages=1)
    detect_key = by_id["detect"]["step_key"]
    store = by_id["figure_store"]

    steps = work.statement_steps(p, "figure_store")
    assert steps[0] == by_id["human"]["step_key"]
    assert steps[1] == by_id["review"]["step_key"]
    assert by_id["describe"]["step_key"] in steps
    assert by_id["crosscheck"]["step_key"] not in steps

    # Figure 1: went the whole path — human decision wins.
    _figure(conn, 1, page_ids[0], detect_key)
    _statement(conn, 1, by_id["describe"]["step_key"], "interpret", "Erstfassung")
    _statement(conn, 1, by_id["review"]["step_key"], "review", "Korrigiert")
    _statement(conn, 1, by_id["crosscheck"]["step_key"], "crosscheck", "Probe")
    _statement(conn, 1, by_id["human"]["step_key"], "human", "Endfassung")
    # Figure 2: einfach path — only the first interpretation exists.
    _figure(conn, 2, page_ids[0], detect_key, caption="Bild 2")
    _statement(conn, 2, by_id["describe"]["step_key"], "interpret", "Nur Erstfassung")
    conn.commit()

    runner.run(conn, p, store, [1, 2])
    rows = {r["item_id"]: r["text"] for r in conn.execute(
        "SELECT item_id, text FROM item_text WHERE item_type = ?"
        " ORDER BY item_id", (testing.FIGURE,))}
    assert rows[1] == "Endfassung"
    assert rows[2] == "Nur Erstfassung"
    conn.close()


def test_the_vector_half_embeds_what_the_text_half_published(db):     # noqa: F811
    """One node, so the two halves cannot disagree about the text — and a crop
    with nothing to say is still PUBLISHED and merely not embedded.

    That last part is what changed when the two nodes became one. As
    `embed.items` the threshold was a SCOPE, so a textless crop was not the
    step's business at all and the pair disagreed about how many items there
    were. It narrows the vector now and nothing else."""
    from mpa_corpus import runner

    embedded = []

    conn = db.connect()
    p, by_id = _pipeline(conn, advanced=True)
    page_ids = _doc(conn, pages=1)
    detect_key = by_id["detect"]["step_key"]
    store = dict(by_id["figure_store"])
    store["params"] = {**(store.get("params") or {}), "embed": True,
                       "model": "e"}

    _figure(conn, 1, page_ids[0], detect_key)
    _statement(conn, 1, by_id["describe"]["step_key"], "interpret", "Erstfassung")
    _statement(conn, 1, by_id["review"]["step_key"], "review", "Korrigiert")
    _statement(conn, 1, by_id["crosscheck"]["step_key"], "crosscheck", "Probe")
    # Arrived at the store via crosscheck:consistent.
    _outcome(conn, by_id["crosscheck"]["step_key"], testing.FIGURE, 1, "consistent")
    # A crop with no caption, no cells, no statement: nothing to embed. It
    # arrives by the same port, so it IS the step's business.
    _figure(conn, 2, page_ids[0], detect_key, caption="")
    _outcome(conn, by_id["crosscheck"]["step_key"], testing.FIGURE, 2,
             "consistent")

    import numpy as np

    from mpa_corpus import embed as emb
    real_item_text = emb.item_text

    def fake_embed(texts, model=None, num_ctx=None, **kw):
        embedded.extend(texts)
        return [np.ones(4, dtype=np.float32) for _ in texts]

    orig = emb.embed_texts
    emb.embed_texts = fake_embed
    try:
        # Both crops are the step's business — it publishes both.
        assert work.scope_total(conn, p, store) == 2
        runner.run(conn, p, store, [1, 2])
    finally:
        emb.embed_texts = orig
    assert len(embedded) == 1                   # only the one with a text
    assert "Korrigiert" in embedded[0]          # the review, not the probe
    assert "Probe" not in embedded[0]
    assert real_item_text is emb.item_text  # nothing else was replaced
    # And the textless crop is published all the same, under the same key.
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE item_type = ? AND step_key = ?",
        (testing.FIGURE, store["step_key"])).fetchone()[0] == 2
    conn.close()


# --- Generic steps and the guard --------------------------------------------

def test_a_generic_attempt_row_keeps_the_item_pending(db):     # noqa: F811
    """classify/route record their outcomes in step_results. A stumble
    ('attempt') must keep the item pending — and never count as an arrival
    downstream; the final 'error' settles it without routing it anywhere."""
    conn = db.connect()
    p, by_id = _pipeline(conn, advanced=True)
    page_ids = _doc(conn, pages=1)
    detect_key = by_id["detect"]["step_key"]
    classify = by_id["classify"]
    review = by_id["review"]

    _figure(conn, 1, page_ids[0], detect_key)
    _statement(conn, 1, by_id["describe"]["step_key"], "interpret", "Text")
    _outcome(conn, by_id["presort"]["step_key"], testing.FIGURE, 1, "other")

    assert work.pending_count(conn, p, classify) == 1
    _outcome(conn, classify["step_key"], testing.FIGURE, 1, "attempt",
             {"attempts": 1, "error": "HTTP 500"})
    assert work.pending_count(conn, p, classify) == 1   # still pending
    assert work.pending_count(conn, p, review) == 0     # and no arrival

    _outcome(conn, classify["step_key"], testing.FIGURE, 1, "error",
             {"attempts": 3, "error": "HTTP 500"})
    assert work.pending_count(conn, p, classify) == 0   # settled
    assert work.pending_count(conn, p, review) == 0     # error routes nowhere

    _outcome(conn, classify["step_key"], testing.FIGURE, 1, "schwierig")
    assert work.pending_count(conn, p, review) == 1     # a real outcome does
    conn.close()




def test_compare_verdict_reads_defensively():
    """The crosscheck's one word, under reasoning-model conditions: a chain
    that never closed, deliberation that mentions both words, or no verdict at
    all must land on `conflict` (a human looks), never silently on
    consistent."""
    from mpa_corpus.runner import _compare_verdict

    assert _compare_verdict("EINIG") == "consistent"
    assert _compare_verdict("WIDERSPRUCH") == "conflict"
    assert _compare_verdict("<think>WIDERSPRUCH? nein …</think>EINIG") \
        == "consistent"
    assert _compare_verdict("<think>ewige Abwägung ohne Ende") == "conflict"
    assert _compare_verdict("Die Antwort lautet weder noch.") == "conflict"
    # Deliberation first, verdict last: the last word decides.
    assert _compare_verdict("Kein WIDERSPRUCH erkennbar, also: EINIG") \
        == "consistent"
    assert _compare_verdict("") == "conflict"


def test_a_stale_node_does_not_stop_every_pipeline(db):     # noqa: F811
    """A graph naming a kind the catalogue does not have.

    It happens for two ordinary reasons: a plugin is disabled, or a kind was
    renamed and the stored graph was not — which is the case, since a graph
    cannot be SAVED with an unknown kind and can very easily outlive one. The
    lookup raised out of the whole candidate scan, which the worker loop
    catches and retries for ever, so ONE stale step stopped every pipeline in
    the instance and the only trace was a log line. It is a reason like
    `paused` or `not_ready`: reported per node, and the rest keeps going.
    """
    from mpa_corpus import runs, scheduler

    conn = db.connect()
    p = pipelines.create(conn, "MitLeiche", *_graph())
    pipelines.set_active(conn, p["id"])
    page_ids = _doc(conn, pages=1)
    # As it happens in the field: the row was written when the kind existed —
    # and the run that carries it was started while it did.
    conn.execute("UPDATE pipeline_nodes SET kind = 'vlm.page_transcribe'"
                 " WHERE pipeline_id = ? AND node_id = 'transcribe'", (p["id"],))
    conn.commit()
    run = runs.start(conn, pipelines.get_pipeline(conn, p["id"]))
    del page_ids

    cands, ledger = scheduler._candidates(conn, set(), False)
    assert ledger                        # the scan completed at all

    nodes = scheduler.batching()["schedule"]["nodes"]
    assert nodes[f"{run['id']}:transcribe"]["reason"] == "unknown_kind"
    # And the steps that ARE known were still considered.
    assert any(c["node"]["node_id"] != "transcribe" for c in cands) \
        or any(n["reason"] != "unknown_kind" for n in nodes.values())
    conn.close()

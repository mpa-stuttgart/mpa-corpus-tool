"""What no pipeline references goes a day after it stopped being referenced.

The cleanup has two halves and they take the same set. The button takes it now;
this is the other one, which waits — because an edit that re-keys a step is
undoable exactly as long as its results are still there, and "going back is
free" is the property the whole fingerprint scheme is built on.

A day from WHEN is the part that needed a table. Every derived row carries the
time it was written, so a sweep measuring from `created_at` would take a
year-old result the instant an edit retired its key, which is the opposite of a
grace period. `retired_steps` records when a key left the live set, and the
record is reconciled against that set rather than appended to by whoever
happened to edit a graph — so an undo removes the clock, and a path that
forgets to start one costs a day of grace rather than a corpus.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, runner, testing

DEAD = "0000deadbeef0000"


def _graph(model: str = "qwen3.6:35b-a3b"):
    testing.enable_pdf_plugin()
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "divide", "kind": "pdf:extract", "params": {}},
             {"node_id": "transcribe", "kind": "pdf:transcribe",
              "params": {"model": model}},
             {"node_id": "project", "kind": "store.item", "params": {}}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "divide", "to_port": "in"},
             {"from_node": "divide", "from_port": "out",
              "to_node": "transcribe", "to_port": "in"},
             {"from_node": "transcribe", "from_port": "out",
              "to_node": "project", "to_port": "in"}]
    return nodes, edges


@pytest.fixture
def corpus(db, no_live_embedder):
    conn = db.connect()
    page_ids = testing.seed_document(conn, pages=1)
    nodes, edges = _graph()
    pipeline = pipelines.create(conn, "Standard", nodes, edges)
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    conn.execute("UPDATE items SET step_key = ? WHERE type = ?",
                 (by_id["divide"]["step_key"], content.PAGE))
    testing.seed_page_text(conn, page_ids[0], by_id["transcribe"]["step_key"],
                           "Zugversuch am Feinkornbaustahl")
    runner.run(conn, pipeline, by_id["project"], page_ids)
    # The leftovers of a step no graph has.
    testing.seed_part(conn, 900, 1, ordinal=0, locator={"page_no": 1},
                      text="Aus einem alten Schritt", step_key=DEAD)
    conn.commit()
    yield conn, pipeline, by_id
    conn.close()
    plugins.reset()


def _clock(conn) -> dict:
    return {r["step_key"]: r["retired_at"]
            for r in conn.execute("SELECT step_key, retired_at FROM retired_steps")}


def test_a_key_no_graph_has_gets_a_clock(corpus):
    conn, _, _ = corpus
    pipelines.note_retired(conn)
    assert DEAD in _clock(conn)


def test_a_key_that_is_only_a_vector_gets_one(corpus):
    """What the sweep can COLLECT is what it has to be able to NOTICE.

    It looked at `step_results` and `items`, and `gc` deletes from sixteen
    tables — so a key living only in one of the other fourteen was collectable
    by the button and invisible to the timed sweep for ever. That is the case
    that actually happened: neither a projection nor an embedding writes a
    completion row, so folding the two into one step on 2026-08-28 left every
    corpus with vectors under a key no graph names. They never aged, so they
    were never swept, so a figure went on offering a second vector beside its
    one text with nothing able to say whose it was.
    """
    conn, _, _ = corpus
    gone = "0000cafebabe0000"
    conn.execute(
        "INSERT INTO item_vectors (item_type, item_id, step_key, model, dim,"
        " vector, embedded_at) VALUES (?,?,?, 'qwen3-embedding:4b', 4, ?, 'x')",
        (content.PAGE, 900, gone, b"\x00" * 16))
    conn.commit()

    pipelines.note_retired(conn)
    assert gone in _clock(conn)


def test_a_live_step_never_gets_one(corpus):
    """Including the intermediate ones. What a current pipeline produced is
    kept indefinitely — the sweep is about steps, not about how useful their
    results look."""
    conn, _, by_id = corpus
    pipelines.note_retired(conn)
    live = {n["step_key"] for n in by_id.values()}
    assert not (live & set(_clock(conn)))


def test_the_clock_stops_when_the_step_comes_back(corpus):
    """An undo. The key returns to the live set, so it is not retired any more
    — and it must not carry a clock that would fire a day later."""
    conn, pipeline, _ = corpus
    pipelines.note_retired(conn)
    assert DEAD in _clock(conn)

    conn.execute("INSERT INTO pipeline_nodes (pipeline_id, node_id, kind,"
                 " params, step_key) VALUES (?, 'back', 'store.item', '{}', ?)",
                 (pipeline["id"], DEAD))
    pipelines.note_retired(conn)

    assert DEAD not in _clock(conn)


def test_nothing_goes_before_the_grace_is_up(corpus):
    conn, _, _ = corpus
    assert pipelines.sweep_retired(conn) == {}
    assert conn.execute("SELECT COUNT(*) FROM items WHERE step_key = ?",
                        (DEAD,)).fetchone()[0] == 1


def test_and_it_goes_once_it_is(corpus):
    conn, _, _ = corpus
    removed = pipelines.sweep_retired(conn, grace_s=0)

    assert removed.get("items") == 1
    assert conn.execute("SELECT COUNT(*) FROM items WHERE step_key = ?",
                        (DEAD,)).fetchone()[0] == 0
    # And the clock went with the rows it was counting for.
    assert DEAD not in _clock(conn)


def test_the_sweep_leaves_the_live_pipeline_alone(corpus):
    conn, _, by_id = corpus
    before = conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE step_key = ?",
        (by_id["project"]["step_key"],)).fetchone()[0]
    assert before

    pipelines.sweep_retired(conn, grace_s=0)

    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE step_key = ?",
        (by_id["project"]["step_key"],)).fetchone()[0] == before


def test_the_preview_counts_what_the_run_removes(corpus):
    """A confirm dialog that could disagree with the button is worse than no
    dialog, so the two run the same predicates."""
    conn, _, _ = corpus
    preview = pipelines.gc(conn, dry_run=True)
    assert conn.execute("SELECT COUNT(*) FROM items WHERE step_key = ?",
                        (DEAD,)).fetchone()[0] == 1     # counted, not taken

    assert pipelines.gc(conn) == preview

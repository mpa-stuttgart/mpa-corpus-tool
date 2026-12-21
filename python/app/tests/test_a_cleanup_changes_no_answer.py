"""Collecting orphaned results must not move a single answer.

The cleanup exists to free disk, and it is allowed to delete a great deal: the
results of every step no pipeline references any more, which after a few graph
edits is most of what a corpus holds. The one thing it must never do is change
what the tool can find — otherwise "clean up" is a retrieval operation wearing
a maintenance name, and nobody can tell whether an answer that got worse got
worse because of a prompt or because somebody pressed a button.

That is a property of the READ side, not of the cleanup: a row is retrievable
because a PUBLISHING NODE put it there, and a step no graph has is not one. So
what the sweep takes was already out of sight, and taking it is invisible.

It was not always. A row under the empty key belonged to nobody and was read by
every data state, so a producer that got re-keyed left readable rows behind for
ever — and the cleanup, which does collect them, moved the answers. Migration
0057 gave those rows their publisher; `shared.scope_sql` stopped reading the
empty key.
"""
from __future__ import annotations

import pytest

from backend.data import configs
from backend.data.search import search_pages_tolerant, shared
from mpa_corpus import content, graph as pipelines, plugins, runner, testing

LIVE = "Zugversuch am Feinkornbaustahl"
GHOST = "Kerbschlagbiegeversuch am Feinkornbaustahl"
DEAD_KEY = "0000deadbeef0000"          # a step no graph has ever had


def _graph():
    testing.enable_pdf_plugin()
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "divide", "kind": "pdf:extract", "params": {}},
             {"node_id": "transcribe", "kind": "pdf:transcribe",
              "params": {"model": "qwen3.6:35b-a3b"}},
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
    """One page a live graph publishes, and the leftovers of a retired one."""
    conn = db.connect()
    page_ids = testing.seed_document(conn, pages=1)
    nodes, edges = _graph()
    pipeline = pipelines.create(conn, "Standard", nodes, edges)
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    # The pages belong to the divider the graph has, the way a real corpus's
    # do — otherwise the fixture's own pages are orphans and the cleanup is
    # right to take them.
    conn.execute("UPDATE items SET step_key = ? WHERE type = ?",
                 (by_id["divide"]["step_key"], content.PAGE))
    testing.seed_page_text(conn, page_ids[0], by_id["transcribe"]["step_key"],
                           LIVE)
    runner.run(conn, pipeline, by_id["project"], page_ids)

    # What a re-keyed divider leaves behind: a page of a step no pipeline has,
    # projected under nobody's name — which is the shape `seed_part` writes and
    # the shape a maker wrote before 0057. Its text is a word the live page
    # does not contain, so a search can tell the two apart without looking at a
    # step key.
    testing.seed_part(conn, 900, 1, ordinal=0, locator={"page_no": 1},
                      text=GHOST, step_key=DEAD_KEY)
    conn.commit()
    yield conn, pipeline, page_ids
    conn.close()
    plugins.reset()


def _state(conn, pipeline):
    return shared.with_state(
        conn, None, configs.search_state(configs.get_config(pipeline["id"], conn)))


def _answers(conn, pipeline):
    """Everything a research pointed at this pipeline can find, as a value."""
    state = _state(conn, pipeline)
    out = {}
    for term in (LIVE.split()[0], GHOST.split()[0]):
        hits, _, _ = search_pages_tolerant(conn, term, filters=state)
        out[term] = [(h["item_type"], h["item_id"], h.get("text"))
                     for h in hits]
    return out


def test_the_leftovers_are_not_findable_in_the_first_place(corpus):
    """The regression. A crop of a dead step used to be projected under the
    empty key, which every data state read — so it answered, and the sweep that
    removed it therefore changed an answer."""
    conn, pipeline, _ = corpus
    assert _answers(conn, pipeline)[GHOST.split()[0]] == []


def test_the_live_page_is_findable(corpus):
    """The other half: this test would also pass on a corpus that finds
    nothing at all."""
    conn, pipeline, page_ids = corpus
    found = _answers(conn, pipeline)[LIVE.split()[0]]
    assert [(t, i) for t, i, _ in found] == [(content.PAGE, page_ids[0])]


def test_a_cleanup_removes_the_leftovers(corpus):
    conn, pipeline, _ = corpus
    assert conn.execute("SELECT COUNT(*) FROM items WHERE step_key = ?",
                        (DEAD_KEY,)).fetchone()[0] == 1

    removed = pipelines.gc(conn)

    assert removed.get("items") == 1
    assert conn.execute("SELECT COUNT(*) FROM items WHERE step_key = ?",
                        (DEAD_KEY,)).fetchone()[0] == 0


def test_and_changes_nothing_anybody_can_find(corpus):
    """The whole point, stated as an equality."""
    conn, pipeline, _ = corpus
    before = _answers(conn, pipeline)

    pipelines.gc(conn)

    assert _answers(conn, pipeline) == before

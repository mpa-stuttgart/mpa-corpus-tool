"""A saved run keeps every result it produced, the intermediates included.

The run view can be opened on a version that finished weeks ago, and since the
result of a step is now a page of its own, what it shows has to still be there.
That is not only the handful of steps a pin names: reading why a description
says what it says means reading the page text it was grounded in, and that text
belongs to a step nothing downstream publishes.

The guarantee is `runs.pinned_keys` walking each run's OWN GRAPH rather than
its pin, and `graph._live_keys` folding that into the live set — so an edit
that re-keys every node of the draft retires none of the keys the run holds.
The sweep is run with no grace at all here: a day of waiting would hide a
missing guarantee behind a timer.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, runner, runs, testing


def _nodes(model: str):
    return [{"node_id": "source", "kind": "source.documents", "params": {}},
            {"node_id": "divide", "kind": "pdf:extract", "params": {}},
            {"node_id": "transcribe", "kind": "pdf:transcribe",
             "params": {"model": model}},
            {"node_id": "project", "kind": "store.item", "params": {}}]


EDGES = [{"from_node": "source", "from_port": "out",
          "to_node": "divide", "to_port": "in"},
         {"from_node": "divide", "from_port": "out",
          "to_node": "transcribe", "to_port": "in"},
         {"from_node": "transcribe", "from_port": "out",
          "to_node": "project", "to_port": "in"}]


@pytest.fixture
def started(db, no_live_embedder):
    """A pipeline that ran a version, then had its draft edited away from it."""
    testing.enable_pdf_plugin()
    conn = db.connect()
    page_ids = testing.seed_document(conn, pages=1)
    pipeline = pipelines.create(conn, "Standard", _nodes("qwen3.6:35b-a3b"),
                                EDGES)
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    conn.execute("UPDATE items SET step_key = ? WHERE type = ?",
                 (by_id["divide"]["step_key"], content.PAGE))
    testing.seed_page_text(conn, page_ids[0], by_id["transcribe"]["step_key"],
                           "Zugversuch am Feinkornbaustahl")
    runner.run(conn, pipeline, by_id["project"], page_ids)
    run = runs.start(conn, pipeline)

    # The edit: another model re-keys the reader and everything under it, so
    # not one of the run's keys is in the draft any more.
    pipelines.save_graph(conn, pipeline["id"], _nodes("qwen3.6:8b"), EDGES)
    yield conn, run, by_id
    conn.close()
    plugins.reset()


def test_the_draft_really_moved_away_from_the_run(started):
    """Guard on the fixture: without this the rest passes for the wrong
    reason."""
    conn, _, by_id = started
    drafted = {r[0] for r in conn.execute(
        "SELECT step_key FROM pipeline_nodes")}
    assert not ({by_id["transcribe"]["step_key"],
                 by_id["project"]["step_key"]} & drafted)


def test_the_run_holds_every_node_of_its_graph(started):
    conn, run, by_id = started
    held = runs.pinned_keys(conn)
    assert {n["step_key"] for n in by_id.values()} <= held
    assert run["id"]


def test_the_sweep_leaves_the_reading_the_run_produced(started):
    """The intermediate: a candidate reading is not published and no pin names
    it, and reading a result means reading it."""
    conn, _, by_id = started
    key = by_id["transcribe"]["step_key"]
    before = conn.execute(
        "SELECT COUNT(*) FROM item_statements WHERE step_key = ?",
        (key,)).fetchone()[0]
    assert before

    pipelines.sweep_retired(conn, grace_s=0)

    assert conn.execute(
        "SELECT COUNT(*) FROM item_statements WHERE step_key = ?",
        (key,)).fetchone()[0] == before


def test_and_the_parts_it_divided_the_file_into(started):
    conn, _, by_id = started
    key = by_id["divide"]["step_key"]

    pipelines.sweep_retired(conn, grace_s=0)

    assert conn.execute("SELECT COUNT(*) FROM items WHERE step_key = ?",
                        (key,)).fetchone()[0]


def test_and_what_it_published(started):
    conn, _, by_id = started
    key = by_id["project"]["step_key"]

    pipelines.sweep_retired(conn, grace_s=0)

    assert conn.execute("SELECT COUNT(*) FROM item_text WHERE step_key = ?",
                        (key,)).fetchone()[0]


def test_deleting_the_run_is_what_lets_them_go(started):
    """The other half of the same rule — otherwise this would pass on a sweep
    that simply never collects anything."""
    conn, run, by_id = started
    runs.delete(conn, run["id"])

    pipelines.sweep_retired(conn, grace_s=0)

    assert conn.execute(
        "SELECT COUNT(*) FROM item_statements WHERE step_key = ?",
        (by_id["transcribe"]["step_key"],)).fetchone()[0] == 0

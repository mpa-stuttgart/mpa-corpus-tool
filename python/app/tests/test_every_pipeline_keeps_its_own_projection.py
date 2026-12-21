"""Selecting a result set moves the keyword hits too (2026-08-26).

A research and a comparison column pick a data state — a pinned run, a named
pipeline — and until this change that pick moved the dense arms, the
descriptions and the metadata and left two things exactly where they were: the
BM25 hits and the text `read_page` hands the model. Both came out of
`item_text`, which held ONE row per item, so there was only ever one answer to
move to. Two comparison columns on two pipelines came back with byte-identical
keyword hits, and the comparison therefore understated the difference between
the pipelines rather than showing it.

The row is keyed by the step that published it now, so each pipeline holds its
own reading side by side — which is what `item_statements`, `item_vectors` and
`file_attributes` have done since there were pipelines. What the scheduler used
to enforce with `not_active` was never a rule about projections; it was a rule
about a table with no room for a second answer.
"""
from __future__ import annotations

import pytest

from backend.data import configs
from backend.data.search import search_pages_tolerant, shared
from mpa_corpus import graph as pipelines
from mpa_corpus import content, plugins, runner, testing, work

#: What each graph's transcription says about page one. Different words, so a
#: search can tell which pipeline answered without looking at a step key.
_A = "Zugversuch am Feinkornbaustahl"
_B = "Kerbschlagbiegeversuch am Feinkornbaustahl"


def _graph(model: str) -> tuple[list[dict], list[dict]]:
    """Source, transcription, projection. The MODEL is what makes two of these
    two states: a step key is a fingerprint over kind, parameters and
    predecessors, so two graphs built the same way are one state and share
    their rows."""
    testing.enable_pdf_plugin()
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "transcribe", "kind": "pdf:transcribe",
              "params": {"model": model}},
             {"node_id": "project", "kind": "store.item", "params": {}}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "transcribe", "to_port": "in"},
             {"from_node": "transcribe", "from_port": "out",
              "to_node": "project", "to_port": "in"}]
    return nodes, edges


@pytest.fixture
def two_pipelines(db, no_live_embedder):
    """One report, read by two graphs, both projected."""
    conn = db.connect()
    page_ids = testing.seed_document(conn, pages=1)
    out = []
    for name, model, text in (("Alt", "qwen3.6:35b-a3b", _A),
                              ("Neu", "llama4:70b", _B)):
        nodes, edges = _graph(model)
        p = pipelines.create(conn, name, nodes, edges)
        by_id = {n["node_id"]: n for n in p["nodes"]}
        testing.seed_page_text(conn, page_ids[0],
                               by_id["transcribe"]["step_key"], text)
        runner.run(conn, p, by_id["project"], page_ids)
        out.append((p, by_id))
    conn.commit()
    yield conn, page_ids, out
    conn.close()
    plugins.reset()


def _state(conn, pipeline: dict) -> dict:
    """The filter dict a research pointed at this pipeline runs with."""
    return shared.with_state(
        conn, None, configs.search_state(configs.get_config(pipeline["id"], conn)))


def test_both_pipelines_publish_the_same_page_without_displacing_each_other(
        two_pipelines):
    conn, page_ids, [(first, first_by), (second, second_by)] = two_pipelines

    published = {r["step_key"]: r["text"] for r in conn.execute(
        "SELECT step_key, text FROM item_text WHERE item_type = ?"
        " AND item_id = ?", (content.PAGE, page_ids[0]))}
    assert published == {first_by["project"]["step_key"]: _A,
                         second_by["project"]["step_key"]: _B}


def test_the_unclaimed_row_goes_when_a_step_takes_the_item(two_pipelines):
    """The seed projects the page the way a divider does, under no step at all.
    A row nobody claims is read by EVERY data state — that is what carries a
    corpus written before this change — so leaving it beside the claimed ones
    would offer the same passage twice, once under its step and once under
    nobody."""
    conn, page_ids, _ = two_pipelines
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE item_type = ? AND item_id = ?"
        " AND step_key = ''", (content.PAGE, page_ids[0])).fetchone()[0] == 0


def test_a_keyword_search_answers_out_of_the_state_it_was_given(two_pipelines):
    """The defect this change exists for. Both words are in the index; which
    one a search finds is now a question about the data state, and it used to
    be a question about which pipeline happened to be primary."""
    conn, _, [(first, _f), (second, _s)] = two_pipelines

    hits, _, _ = search_pages_tolerant(conn, "Zugversuch",
                                       filters=_state(conn, first))
    assert [h["item_type"] for h in hits] == [content.PAGE]
    assert search_pages_tolerant(conn, "Zugversuch",
                                 filters=_state(conn, second))[0] == []

    hits, _, _ = search_pages_tolerant(conn, "Kerbschlagbiegeversuch",
                                       filters=_state(conn, second))
    assert [h["item_type"] for h in hits] == [content.PAGE]
    assert search_pages_tolerant(conn, "Kerbschlagbiegeversuch",
                                 filters=_state(conn, first))[0] == []


def test_a_search_that_names_no_state_reads_the_primary_pipeline(two_pipelines):
    """What every surface of the app does — the search bar, a dossier, a turn
    with no run pinned. `shared.with_state` resolves the primary pipeline's
    projection steps once per search; nobody downstream asks again."""
    conn, _, [(first, _f), (second, _s)] = two_pipelines

    assert len(search_pages_tolerant(conn, "Zugversuch")[0]) == 1
    assert search_pages_tolerant(conn, "Kerbschlagbiegeversuch")[0] == []

    pipelines.set_active(conn, second["id"])
    assert search_pages_tolerant(conn, "Zugversuch")[0] == []
    assert len(search_pages_tolerant(conn, "Kerbschlagbiegeversuch")[0]) == 1


def test_the_second_pipeline_derives_the_work_for_itself(two_pipelines):
    """It used to show `not_active` and stand still. Its pending set is its own
    rows against its own candidates — and it is empty here, because it has just
    run."""
    conn, page_ids, [(first, _f), (second, second_by)] = two_pipelines

    assert work.pending_count(conn, second, second_by["project"]) == 0
    testing.seed_page_text(conn, page_ids[0],
                           second_by["transcribe"]["step_key"], "Neu gelesen")
    conn.commit()
    assert work.pending_count(conn, second, second_by["project"]) == 1
    # And the first one is untouched by its neighbour's open work.
    assert work.pending_count(conn, first, _f["project"]) == 0


def test_read_page_hands_the_model_the_state_it_is_researching_in(two_pipelines):
    """The other half of a citation. A turn scoped to one pipeline that cites a
    page and then reads it must get the text ITS graph published — a citation
    and its text disagreeing is the one failure the whole page-exact contract
    is against."""
    from backend.services.agentgraph import sources, tools

    conn, _, [(first, _f), (second, _s)] = two_pipelines
    args = {"file": "MPA_903_4711.pdf", "page": 1}

    text, count, _ = tools.tool_page(conn, sources.new(), args, "de",
                                     configs.get_config(first["id"], conn))
    assert count == 1 and _A in text

    text, count, _ = tools.tool_page(conn, sources.new(), args, "de",
                                     configs.get_config(second["id"], conn))
    assert count == 1 and _B in text


def test_the_data_state_carries_the_steps_and_a_run_pins_them(two_pipelines):
    """`text_steps` and `attribute_steps` sit beside `vector_channels`: the pin
    of a closed run has to address the rows THAT run wrote, whatever the graph
    looks like today."""
    conn, _, [(first, first_by), _second] = two_pipelines
    state = configs.get_config(first["id"], conn)
    assert state["text_steps"] == [first_by["project"]["step_key"]]

    from mpa_corpus import runs
    assert runs._pin(first)["text_steps"] == state["text_steps"]


def test_the_cleanup_keeps_the_projection_a_pinned_run_points_at(two_pipelines):
    """A closed run stays choosable after the graph it came out of has moved
    on, and that means its ROWS survive the sweep. The projection is swept by
    step key like everything else derived since 2026-08-26, so its keys have to
    be in what a run protects — and what protects them is the run's OWN GRAPH,
    every node of it, not the handful of steps its pin happens to name."""
    import json

    from mpa_corpus import runs

    conn, page_ids, [(first, first_by), (second, second_by)] = two_pipelines
    key = second_by["project"]["step_key"]
    conn.execute(
        "INSERT INTO pipeline_runs (pipeline_id, status, config, graph,"
        " started_at) VALUES (?, ?, ?, ?, '2026-08-26T00:00:00Z')",
        (second["id"], runs.DONE, json.dumps(runs._pin(second)),
         json.dumps(second)))
    conn.commit()
    assert key in runs.pinned_keys(conn)

    # The graph moves on: another model, so every step key below it moves and
    # no NODE references the old projection any more.
    nodes, edges = _graph("mistral:24b")
    pipelines.save_graph(conn, second["id"], nodes, edges)
    moved = {n["node_id"]: n for n in
             pipelines.get_pipeline(conn, second["id"])["nodes"]}
    assert moved["project"]["step_key"] != key

    # The seeded parts stand for ones a divider made, and this two-node graph
    # has no divider — a fixture step key nobody references would have the
    # sweep take the ITEMS, which takes every projection of them with it and
    # would prove nothing about the projection's own rule.
    conn.execute("UPDATE items SET step_key = NULL")
    conn.commit()

    pipelines.gc(conn)
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE step_key = ?",
        (key,)).fetchone()[0] == 1

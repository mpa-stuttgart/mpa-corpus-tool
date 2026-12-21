"""A run that is still going is a data state, with whatever it has so far.

Not an obvious property, and it used not to hold: a run was a NOTE — opened
when the head graph had work, closed at zero — and its pin was taken from the
head at close, so before the close there was nothing to point at and "only a
closed run" was the rule. Since 0059 a run carries its own graph, frozen at
start: its step keys are the same on the first slice as on the last, so the
only thing that moves while it runs is HOW MUCH stands under them.

That is worth a guard of its own, because the property is what makes a long
run usable at all. Analysing thirteen thousand pages takes days; a rule that
said "come back when it is done" meant an operator could not read a single one
of them, nor compare the new reading against the old on the reports it had
already got to, until the whole corpus was through.

What is tested here is the end of that chain and not the flag in the middle:
adopt a run mid-flight and the search answers out of the rows it has published,
silently omitting the ones it has not reached — which is the truthful answer,
not a partial one. `test_pipeline_runs` covers the listing and the pin.
"""
from __future__ import annotations

import pytest

from backend.data import configs
from backend.data.search import search_pages_tolerant, shared
from mpa_corpus import graph as pipelines
from mpa_corpus import plugins, runner, runs, testing

_READ = "Zugversuch am Feinkornbaustahl"


@pytest.fixture
def half_way(db, no_live_embedder):
    """One report of four pages, a run started over it, two pages published.

    Deliberately not `reconcile`d to a close: this is the state an operator
    finds an hour into a long run."""
    conn = db.connect()
    testing.enable_pdf_plugin()
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "transcribe", "kind": "pdf:transcribe",
              "params": {"model": "qwen3.6:35b-a3b"}},
             {"node_id": "project", "kind": "store.item", "params": {}}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "transcribe", "to_port": "in"},
             {"from_node": "transcribe", "from_port": "out",
              "to_node": "project", "to_port": "in"}]
    page_ids = testing.seed_document(conn, pages=4)
    p = pipelines.create(conn, "Lang", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    run = runs.start(conn, p)
    done, todo = page_ids[:2], page_ids[2:]
    for page in done:
        testing.seed_page_text(conn, page, by_id["transcribe"]["step_key"],
                               _READ)
    runner.run(conn, p, by_id["project"], done)
    conn.commit()
    yield conn, p, run, done, todo
    conn.close()
    plugins.reset()


def _state(conn, run: dict) -> dict:
    """The filter dict a research pointed at this run runs with."""
    return shared.with_state(
        conn, None,
        configs.search_state(configs.resolve_data_state(conn, run_id=run["id"])))


def test_the_run_is_still_going(half_way):
    """The premise. Everything below is about a run in this status, so if the
    fixture ever closes it the rest of the file stops testing anything."""
    conn, p, run, _done, todo = half_way
    assert runs.get_run(conn, run["id"])["status"] == runs.OPEN
    assert todo, "a run with nothing left is not the case under test"


def test_it_can_be_adopted_while_it_runs(half_way):
    conn, _p, run, _done, _todo = half_way
    assert runs.is_selectable(runs.get_run(conn, run["id"]))

    runs.activate(conn, run["id"])

    assert runs.used_id(conn) == run["id"]


def test_a_research_against_it_finds_what_it_has_published(half_way):
    """The point. Its pin addresses the keys it is writing, and the rows are
    there the moment the slice that made them commits — a search does not wait
    for the run to close, because nothing about the addressing changes when it
    does."""
    conn, _p, run, done, _todo = half_way

    hits, _, _ = search_pages_tolerant(conn, "Zugversuch",
                                       filters=_state(conn, run))

    assert {h["item_id"] for h in hits} == set(done)


def test_what_it_has_not_reached_is_absent_and_not_empty(half_way):
    """The other half of truthful: a page the run has not got to yet is not in
    the answer at all. It is not offered with a blank reading, which would be
    the state asserting something the run never said."""
    conn, _p, run, done, todo = half_way

    hits, _, _ = search_pages_tolerant(conn, "Zugversuch",
                                       filters=_state(conn, run))

    assert not (set(todo) & {h["item_id"] for h in hits})
    assert len(hits) == len(done)


def test_the_answer_grows_as_the_run_goes_on(half_way):
    """Read twice with a slice in between: the same state, more under it. That
    is the whole difference between a running run and a finished one, and it
    needs no re-adoption, no re-pinning and no reload of anything cached."""
    conn, p, run, done, todo = half_way
    by_id = {n["node_id"]: n for n in p["nodes"]}
    before = search_pages_tolerant(conn, "Zugversuch",
                                   filters=_state(conn, run))[0]

    for page in todo:
        testing.seed_page_text(conn, page, by_id["transcribe"]["step_key"],
                               _READ)
    runner.run(conn, p, by_id["project"], todo)
    conn.commit()

    after = search_pages_tolerant(conn, "Zugversuch",
                                  filters=_state(conn, run))[0]
    assert len(before) == len(done)
    assert {h["item_id"] for h in after} == set(done) | set(todo)

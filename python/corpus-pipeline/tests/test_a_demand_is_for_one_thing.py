"""A demand computes ONE named thing and stops — the other half of dynamic
analysis.

Granting an aspect is standing configuration and it widens: the whole crop
branch of every file the grant reaches goes into the backlog. That is right for
"this project is here for its figures" and wrong for the question an agent
actually asks, which is always about a thing — the figures of THIS report, the
graphics on THIS page, a reading of THIS one figure.

So a demand is a second mechanism, and what this file pins down is the three
properties that make it safe to hand to an agent:

* it **reaches** the work an aspect would hide (`ungated`), or it answers
  nothing at all for a file nobody granted anything to;
* it **never widens** — not to the file's other pages, not to the step's
  backlog, and not downstream;
* what it computes is, for the standing pipeline, **finished work** under the
  ordinary keys. Not a second copy beside it. This is the property that makes
  "what if the same demand keeps coming" answer itself: the second time is a
  SELECT.
"""
from __future__ import annotations

import pytest

from mpa_corpus import aspects, content, demand
from mpa_corpus import graph as pipelines
from mpa_corpus import items, plugins, runs, statements, work
from mpa_corpus.testing import seed_document

FIGURE = "pdf/figure"

#: The aspect the whole picture branch is capped with — and which no file in
#: this module is ever granted. Every demand here is therefore for something the
#: corpus is NOT being analysed for, which is the case that matters.
FIGURES = "figures"


@pytest.fixture
def plugin():
    """A format plugin that divides a file into pages and cuts figures out of
    them — the two shapes a demand has to address: a step over the FILE and a
    step over an ITEM."""
    plugins.reset()
    content.reset()
    manifest = plugins.parse({
        "id": "pdf", "contract": "1.0", "version": "2026-09-13.1",
        "name": {"de": "PDF", "en-US": "PDF"},
        "presentation": {
            "content_types": [
                {"id": "figure", "parent": content.PAGE,
                 "name": {"de": "Abbildung", "en-US": "Figure"},
                 "name_plural": {"de": "Abbildungen", "en-US": "Figures"},
                 "label": {"de": "Abbildung", "en-US": "Figure"},
                 "locator": {}, "visual": "drawn"}],
            "file_types": [
                {"content_type": "application/pdf", "extensions": [".pdf"],
                 "subdivides": content.PAGE}]},
        "analysis": {"nodes": [
            {"kind": "extract", "input_type": content.FILE,
             "output_type": content.PAGE, "group": "ingest", "text": True},
            {"kind": "figures", "input_type": content.PAGE,
             "output_type": FIGURE, "group": "detect"},
        ]},
    })
    plugins.enable(manifest)
    try:
        yield manifest
    finally:
        plugins.reset()
        content.reset()


#: source → divide → {compose → publish, detect → publish_fig}
#:
#: The publish of the text spine is annotated `text`, the picture branch
#: `figures`, which is the shape the seed draws. No file here is granted either,
#: so every step below the divider is off for the scheduler.
def _graph(conn):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": "publish", "kind": "store.item", "params": {"embed": False},
         "aspects": ["text"]},
        {"node_id": "detect", "kind": "pdf:figures", "params": {}},
        # A step over the CROPS, which is what makes `publish_fig` a publisher
        # of figures rather than of the pages the detection works on: a
        # projection's unit comes from what states its text.
        {"node_id": "describe", "kind": "vision.describe",
         "params": {"model": "vlm"}},
        {"node_id": "publish_fig", "kind": "store.item",
         "params": {"embed": False}, "aspects": [FIGURES]},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "publish",
         "to_port": "text"},
        {"from_node": "divide", "from_port": "out", "to_node": "detect",
         "to_port": "in"},
        {"from_node": "detect", "from_port": "out", "to_node": "describe",
         "to_port": "in"},
        {"from_node": "describe", "from_port": "out",
         "to_node": "publish_fig", "to_port": "text"},
    ]
    created = pipelines.create(conn, "Spine", nodes, edges)
    return pipelines.get_pipeline(conn, created["id"])


@pytest.fixture
def corpus(db, plugin):
    """One report, two pages, and the divider already finished — so the chain a
    demand walks starts at the first step that really owes something."""
    conn = db.connect()
    pipeline = _graph(conn)
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    _finished(conn, pipeline, "divide", 1)
    conn.commit()
    yield conn, pipeline
    conn.close()


def _node(pipeline, node_id):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _finished(conn, pipeline, node_id, target_id):
    node = _node(pipeline, node_id)
    unit = work.item_type(pipeline, node)
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?,?, 'out', '2026-09-13T00:00:00Z')",
        (node["step_key"], content.target_kind(unit), int(target_id)))


def _figure(conn, pipeline, page_id, ordinal=0):
    """A crop, made the way the corpus makes one — through the door, so it
    carries the producing step key and its parent."""
    made = items.make(conn, file_id=1, file_version=1, type_id=FIGURE,
                      step_key=_node(pipeline, "detect")["step_key"],
                      parent_id=page_id,
                      entries=[{"locator": {"rect": [0, 0, 1, 1]}}])
    conn.commit()
    return made[ordinal]


def _say(conn, pipeline, node_id, item_id, text):
    statements.put_reading(conn, content.PAGE, item_id,
                           _node(pipeline, node_id)["step_key"], text)
    conn.commit()


def _pending(conn, pipeline, node_id, **kw):
    built = work.pending_sql(pipeline, _node(pipeline, node_id), **kw)
    if built is None:
        return set()
    sql, params = built
    return {int(r[0]) for r in conn.execute(sql, params)}


# --- What answers what --------------------------------------------------------

def test_the_maker_of_a_type_is_what_produces_its_items(corpus):
    conn, pipeline = corpus
    found = demand.producers(pipeline, demand.WANT_ITEMS, FIGURE)
    assert [n["node_id"] for n in found] == ["detect"]


def test_a_text_is_answered_by_the_publisher_and_not_by_an_opinion(corpus):
    """The step of record, not the step with a view. Which reading counts is the
    projection's decision (`work.statement_steps`), so demanding the publisher
    demands the whole chain AND asks for the answer the corpus will serve."""
    conn, pipeline = corpus
    found = demand.producers(pipeline, demand.WANT_TEXT, content.PAGE)
    assert [n["node_id"] for n in found] == ["publish"]


def test_asking_for_something_nothing_makes_is_refused(corpus):
    conn, pipeline = corpus
    with pytest.raises(demand.Refused) as caught:
        demand.producers(pipeline, demand.WANT_ITEMS, "pdf/erfundenes")
    assert caught.value.reason == "nothing_produces_it"


def test_the_chain_goes_up_and_never_down(corpus):
    """The graph half of "never widens": demanding the crops of a page does not
    describe them, does not embed them and does not republish the file."""
    conn, pipeline = corpus
    walk = demand.chain(pipeline, demand.producers(pipeline,
                                                   demand.WANT_ITEMS, FIGURE))
    assert [n["node_id"] for n in walk] == ["source", "divide", "detect"]


def test_the_chain_runs_inputs_before_the_steps_that_read_them(corpus):
    conn, pipeline = corpus
    walk = [n["node_id"] for n in demand.chain(
        pipeline, demand.producers(pipeline, demand.WANT_TEXT, content.PAGE))]
    assert walk.index("divide") < walk.index("compose") < walk.index("publish")


# --- Reaching past the gate ---------------------------------------------------

def test_the_scheduler_sees_no_work_here_at_all(corpus):
    """The precondition of everything below: nobody granted `figures`, so the
    standing derivation has nothing for the picture branch. A demand that
    answered the same thing would be pointless."""
    conn, pipeline = corpus
    assert _pending(conn, pipeline, "detect") == set()


def test_a_demand_reaches_it(corpus):
    conn, pipeline = corpus
    ids = demand.open_items(conn, pipeline, _node(pipeline, "detect"),
                            demand.Anchor(content.FILE, 1), 1)
    assert ids == [101, 102]


def test_it_drops_the_gate_and_nothing_else(corpus):
    """The whole difference between what a demand asks and what the scheduler
    asks is one clause — said as an identity rather than as a claim about the
    SQL: what the demand sees with nothing granted is exactly what the scheduler
    sees once the aspect IS granted. If the two ever came apart, a demand would
    be a second answer to "what is missing for this step"."""
    conn, pipeline = corpus
    node = _node(pipeline, "detect")
    asked = work.pending_items(conn, pipeline, node, ungated=True)
    assert asked == [101, 102]

    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 (f'["{FIGURES}"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()
    assert sorted(_pending(conn, pipeline, "detect")) == asked


# --- Never wider than the thing ------------------------------------------------

def test_an_item_anchor_narrows_to_that_item(corpus):
    """The graphics of THIS page, and the other page is not touched."""
    conn, pipeline = corpus
    ids = demand.open_items(conn, pipeline, _node(pipeline, "detect"),
                            demand.Anchor(content.PAGE, 101), 1)
    assert ids == [101]


def test_a_step_over_the_file_is_run_for_the_file(corpus):
    """Not a widening: the file IS its unit, and it is therefore computed
    exactly once however many pages the demand is about."""
    conn, pipeline = corpus
    conn.execute("DELETE FROM step_results")
    conn.commit()
    ids = demand.open_items(conn, pipeline, _node(pipeline, "divide"),
                            demand.Anchor(content.PAGE, 101), 1)
    assert ids == [1]


def test_a_step_below_the_anchor_follows_the_parent_chain(corpus):
    """The ordinary case, and why the ids are asked per step at RUN time: the
    crops of page 101 do not exist when the demand is planned."""
    conn, pipeline = corpus
    fig = _figure(conn, pipeline, 101)
    other = _figure(conn, pipeline, 102)
    ids = demand.open_items(conn, pipeline, _node(pipeline, "describe"),
                            demand.Anchor(content.PAGE, 101), 1)
    assert ids == [fig]
    assert other not in ids


def test_an_anchor_reaches_the_item_above_it(corpus):
    """A demand for a reading of one figure has to run the step over the PAGE
    that figure is on, and only that page."""
    conn, pipeline = corpus
    fig = _figure(conn, pipeline, 101)
    _say(conn, pipeline, "divide", 101, "Seite eins")
    _say(conn, pipeline, "divide", 102, "Seite zwei")
    ids = demand.open_items(conn, pipeline, _node(pipeline, "compose"),
                            demand.Anchor(FIGURE, fig), 1)
    assert ids == [101]


def test_a_thing_that_is_not_there_is_refused(corpus):
    conn, pipeline = corpus
    with pytest.raises(demand.Refused) as caught:
        demand.file_of(conn, demand.Anchor(FIGURE, 99999))
    assert caught.value.reason == "no_such_thing"


# --- The plan and its cost -----------------------------------------------------

def test_a_count_below_a_step_that_owes_work_is_a_floor(corpus):
    """Nobody has to invent how many crops cutting a page will find. The count
    below an owing step is marked non-final, and a caller says "12 pages, then
    whatever that finds" instead of a number it made up."""
    conn, pipeline = corpus
    _say(conn, pipeline, "divide", 101, "Seite eins")
    _say(conn, pipeline, "divide", 102, "Seite zwei")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.FILE, 1))
    by_id = {s["node_id"]: s for s in built["steps"]}
    assert by_id["compose"]["count"] == 2 and by_id["compose"]["final"]
    assert not by_id["publish"]["final"]


def test_the_cost_names_the_models_it_would_have_to_load(corpus):
    """The reason a demand asks before it runs. A resident model answers in
    seconds; a cold one costs the whole cold-start budget, and paying that
    silently inside a chat turn is not something a person would have chosen."""
    conn, pipeline = corpus
    built = demand.plan(conn, pipeline, demand.WANT_ITEMS, FIGURE,
                        demand.Anchor(content.FILE, 1))
    priced = demand.cost(built, loaded=set())
    assert priced["items"] == 2
    assert priced["cold"] == []          # cutting crops spends no model

    # A reading of those crops does, and a cold one is the whole reason a demand
    # asks before it runs.
    reading = demand.plan(conn, pipeline, demand.WANT_TEXT, FIGURE,
                          demand.Anchor(content.FILE, 1))
    assert demand.cost(reading, loaded=set())["cold"] == ["vlm"]
    assert demand.cost(reading, loaded={"vlm"})["cold"] == []


# --- Serving -------------------------------------------------------------------

def test_serving_computes_the_chain_and_stops(corpus):
    """compose then publish, for both pages of the file — and nothing else in
    the graph moves."""
    conn, pipeline = corpus
    _say(conn, pipeline, "divide", 101, "Seite eins")
    _say(conn, pipeline, "divide", 102, "Seite zwei")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.FILE, 1))
    report = demand.serve(conn, pipeline, built)
    did = {s["node_id"]: s["items"] for s in report["steps"]}
    assert did["compose"] == 2
    assert did["publish"] == 2
    assert statements.text_of(conn, content.PAGE, 101,
                              _node(pipeline, "compose")["step_key"]) \
        == "Seite eins"


def test_what_a_demand_computed_is_finished_work(corpus):
    """The property the whole "stay stateless" answer rests on. No second copy
    is kept beside the run's; the second demand for the same thing is a SELECT,
    because the rows sit under the ordinary `step_key` and the ordinary
    derivation calls them done. (That it was ASKED is kept beside them since
    2026-09-28 — `test_a_request_is_kept_beside_its_rows.py`.)"""
    conn, pipeline = corpus
    _say(conn, pipeline, "divide", 101, "Seite eins")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    demand.serve(conn, pipeline, built)

    again = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    assert demand.cost(again)["items"] == 0
    assert demand.serve(conn, pipeline, again)["items"] == 0


def test_serving_one_page_leaves_the_other_alone(corpus):
    conn, pipeline = corpus
    _say(conn, pipeline, "divide", 101, "Seite eins")
    _say(conn, pipeline, "divide", 102, "Seite zwei")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    demand.serve(conn, pipeline, built)
    assert statements.text_of(conn, content.PAGE, 102,
                              _node(pipeline, "compose")["step_key"]) in ("", None)


def test_serving_recomputes_nothing_below(corpus):
    """The rule that a GRANT recomputes everything under it belongs to the
    grant. A demand is a request for a computation, not new data — there is
    nothing under it that has gone stale."""
    conn, pipeline = corpus
    fig = _figure(conn, pipeline, 101)
    statements.put_reading(conn, FIGURE, fig,
                           _node(pipeline, "detect")["step_key"], "Bildtext")
    _finished(conn, pipeline, "publish_fig", fig)
    conn.commit()
    before = conn.execute(
        "SELECT COUNT(*) FROM step_results WHERE step_key = ?",
        (_node(pipeline, "publish_fig")["step_key"],)).fetchone()[0]

    _say(conn, pipeline, "divide", 101, "Seite eins")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    demand.serve(conn, pipeline, built)
    after = conn.execute(
        "SELECT COUNT(*) FROM step_results WHERE step_key = ?",
        (_node(pipeline, "publish_fig")["step_key"],)).fetchone()[0]
    assert after == before


def test_a_demand_that_needs_the_gpu_says_so_rather_than_waiting(corpus):
    """`models_paused` means the GPU has been handed to the live chat — very
    likely the chat this demand came from. Waiting for a brake somebody else set
    is not going to end, so it is a refusal with a name."""
    conn, pipeline = corpus
    node = _node(pipeline, "publish")
    node["params"] = {"embed": True, "model": "embed-model"}
    _say(conn, pipeline, "divide", 101, "Seite eins")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    with pytest.raises(demand.Refused) as caught:
        demand.serve(conn, pipeline, built, models_paused=True)
    assert caught.value.reason == "models_paused"


def test_a_paused_pipeline_still_serves_a_demand(corpus):
    """The pause holds the background; somebody waiting on one thing is not
    the background (2026-10-14)."""
    conn, pipeline = corpus
    _say(conn, pipeline, "divide", 101, "Seite eins")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    did = demand.serve(conn, dict(pipeline, paused=True), built)
    assert did["items"] > 0


# --- Which data state ----------------------------------------------------------

def test_a_closed_data_state_is_told_and_not_quietly_served(corpus):
    """A demand computed into a run the research does not read is work nobody
    will ever see. `runs.reconcile` reopens the adopted run and deliberately
    nothing else, so the honest answer is that the other state is closed."""
    conn, pipeline = corpus
    run = runs.start(conn, pipeline)
    runs.activate(conn, int(run["id"]))
    conn.commit()
    assert int(demand.adopted_run(conn)["id"]) == int(run["id"])
    with pytest.raises(demand.Refused) as caught:
        demand.adopted_run(conn, int(run["id"]) + 1)
    assert caught.value.reason == "state_is_closed"


# --- three words, one resolution -----------------------------------------------

def test_the_three_words_resolve_against_the_graph(corpus):
    """Both callers — the agent's tool and the button — speak three words, and
    the content types they mean are read off the file's own declaration and the
    graph's makers. A surface that had to name `pdf/figure` would be a surface
    that knows which plugin is installed."""
    conn, pipeline = corpus
    assert demand.targets_for(pipeline, demand.WHAT_PAGE_TEXTS,
                              content.PAGE) == [(demand.WANT_TEXT,
                                                 content.PAGE)]
    assert demand.targets_for(pipeline, demand.WHAT_FIGURES,
                              content.PAGE) == [(demand.WANT_ITEMS, FIGURE)]
    assert demand.targets_for(pipeline, demand.WHAT_FIGURE_TEXTS,
                              content.PAGE) == [(demand.WANT_TEXT, FIGURE)]


def test_a_word_this_graph_cannot_answer_is_refused(corpus):
    conn, pipeline = corpus
    with pytest.raises(demand.Refused) as caught:
        demand.targets_for(pipeline, "erfundenes", content.PAGE)
    assert caught.value.reason == "unknown_want"


def test_a_page_is_found_by_the_number_a_person_says(corpus):
    """The address the type declares first, the position second — and off
    `items`, because a demand exists for the case where nothing is published
    yet."""
    conn, pipeline = corpus
    assert demand.part_at(conn, 1, 1, content.PAGE, 2) == \
        demand.Anchor(content.PAGE, 102)
    assert demand.part_at(conn, 1, 1, content.PAGE, 99) is None


def test_two_kinds_of_picture_are_one_question(corpus):
    """"The figures of this report" means both when a report holds a crop and a
    photograph, so the resolution is a list and the price is one answer."""
    conn, pipeline = corpus
    plans = demand.plan_what(conn, pipeline, demand.WHAT_FIGURES,
                             content.PAGE, demand.Anchor(content.FILE, 1))
    assert len(plans) == 1
    assert demand.cost_of(plans)["items"] == 2


# --- A demand goes first (2026-10-14) ------------------------------------------

def test_while_a_demand_runs_the_background_gives_way(corpus, monkeypatch):
    """Every step of the chain runs with the background held and its calls
    marked as a demand's — the host sends them ahead of every batch."""
    from mpa_corpus import runner, scheduler

    conn, pipeline = corpus
    seen = []
    real = runner.run

    def spy(conn, pipeline, node, ids, **kw):
        seen.append((node["node_id"], scheduler.held_back(), demand.serving(),
                     demand.serves_step(node["step_key"])))
        return real(conn, pipeline, node, ids, **kw)

    monkeypatch.setattr(runner, "run", spy)
    _say(conn, pipeline, "divide", 101, "Seite eins")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    demand.serve(conn, pipeline, built)

    assert [s[0] for s in seen] == ["compose", "publish"]
    assert all(held and serving and step for _, held, serving, step in seen)
    assert not scheduler.held_back() and not demand.serving()
    assert not demand.serves_step(_node(pipeline, "compose")["step_key"])


def test_the_background_comes_back_when_the_demand_is_through(monkeypatch):
    from mpa_corpus import scheduler

    woken = []
    monkeypatch.setattr(scheduler, "wake", lambda: woken.append(1))
    with scheduler.giving_way():
        with scheduler.giving_way():
            assert scheduler.held_back()
        assert scheduler.held_back() and not woken, "one demand still runs"
    assert not scheduler.held_back() and woken == [1]


def test_a_slice_a_demand_cut_short_is_not_charged(monkeypatch):
    """The demand may be over by the time the empty slice is collected; it
    still delivered nothing because it was told to stop, not because the step
    is broken."""
    from mpa_corpus import scheduler

    monkeypatch.setattr(scheduler, "wake", lambda: None)
    cand: dict = {}
    cand["_demands_begun"] = scheduler._demands_begun
    assert not scheduler._was_held(cand)
    with scheduler.giving_way():
        pass
    assert not scheduler.held_back()
    assert scheduler._was_held(cand), "a demand ran while the slice did"

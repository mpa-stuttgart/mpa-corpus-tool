"""What a failure says about itself.

A failed item was a line in a list: a report name, a page number, a count and a
truncated sentence. Everything a person needs in order to do anything about it
— what the step was HANDED, what it answered, whether the page it was given is
even the page one thinks — was one route away and unreachable, because the only
thing to press on that line was a link out to the PDF. It shows the report and
nothing about the step.

The result page already renders all of it (`RunResultPanel` + `TraceStepBody`)
and always did — for items that SUCCEEDED. What this file pins is the three
things that had to hold for a failure to arrive there too:

  * the trace answers for a failed item at all, with the state, the latest
    message, and the input rebuilt,
  * a step whose code lives in a PLUGIN has an input to show. `_step_input` is
    a branch per built-in kind, so every plugin step — the whole PDF plugin,
    the image plugin, a third party's — showed nothing whatsoever,
  * where the step was handed a PICTURE, the picture is addressable. It used to
    be a sentence naming the page, in the input view of the one kind of step
    whose only input is that image.
"""
from __future__ import annotations

import json

import pytest

from backend.api.routes import pipelines as routes
from mpa_corpus import content, graph as pipelines, plugins, runner, testing
from mpa_corpus import nodes as node_types


@pytest.fixture
def failed(db):
    """A report of two pages whose plugin transcription gave up on page one."""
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
    page_ids = testing.seed_document(conn, pages=2)
    p = pipelines.create(conn, "Lesen", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}

    ctx = runner.Ctx(conn, p, by_id["transcribe"])
    guard = runner._SliceGuard(ctx, content.target_kind(content.PAGE))
    guard.ok()                            # the model demonstrably answers
    # Until the item's own ceiling is spent — a plugin node carries the
    # default, its manifest declaring only the parameters the plugin named.
    for _ in range(3):
        guard.failed(page_ids[0], RuntimeError("the page rendered to 0 bytes"))
    conn.commit()
    yield conn, p, by_id, page_ids
    conn.close()
    plugins.reset()


class _Req:
    """Stand-in request — who is asking is stubbed around the calls below, and
    tested through the app in `test_pipeline_errors`."""
    headers: dict = {}
    cookies: dict = {}


def _as(fn, *args, admin=True):
    """Call the route as an admin — the trace is admin-only, and the guard
    itself is tested through the app in `test_signing_in_is_only_for_your_own_rows`."""
    import backend.api.routes.pipelines as mod
    before = mod.require_machine
    mod.require_machine = lambda *a, **k: {"isAdmin": admin}
    try:
        return fn(*args, _Req())
    finally:
        mod.require_machine = before


def _trace(conn, p, page_id, admin=True):
    node = {n["node_id"]: n for n in p["nodes"]}["transcribe"]
    nt = node_types.get(node["kind"])
    return routes._step_input(conn, p, node, nt, page_id, with_prompt=admin)


def test_the_step_is_reported_as_failed_with_its_message(failed):
    """The state and the sentence — the two things the page is opened for."""
    conn, p, by_id, page_ids = failed
    row = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE step_key = ?"
        " AND target_id = ?",
        (by_id["transcribe"]["step_key"], page_ids[0])).fetchone()

    assert row["outcome"] == "error"
    assert "0 bytes" in json.loads(row["detail"])["error"]


def test_a_plugin_step_says_what_it_was_handed(failed):
    """The gap this closes. `pdf:transcribe` is a plugin's step, so it fell
    through every branch of `_step_input` and the input view was empty — for
    the step that reads the thirty-eight old scans, on the page built for
    asking why a step did what it did."""
    conn, p, _by_id, page_ids = failed

    got = _trace(conn, p, page_ids[0])

    assert got is not None, "a plugin step showed nothing at all"
    assert got["plugin"] == "pdf"
    item = got["payload"]["item"]
    assert item["id"] == page_ids[0]
    assert item["type"] == content.PAGE
    # The address it was told to fetch the bytes from — the whole of what a
    # plugin gets, since bytes never travel in the payload.
    assert "/api/content/" in item["content_url"]


def test_the_payload_is_the_real_one(failed):
    """Not a description of the request: the request. `remote.build_request` is
    what the runner sends, and a preview that builds its own would be a second
    implementation — the thing this function's own docstring forbids."""
    conn, p, by_id, page_ids = failed
    from mpa_corpus.executors import remote
    ctx = runner.Ctx(conn, p, by_id["transcribe"])
    real = remote.build_request(conn, ctx, [page_ids[0]])

    got = _trace(conn, p, page_ids[0])

    assert got["payload"]["item"] == real["items"][0]
    assert got["payload"]["kind"] == real["kind"]
    # The prompt keeps the field that renders it as text rather than as a line
    # of a JSON blob — it is the longest thing in the parameters and the one a
    # person actually reads. Shown once, so it is out of the rest.
    assert got["prompt"] == real["params"]["prompt"]
    assert got["params"] == {k: v for k, v in real["params"].items()
                             if k != "prompt"}


def test_the_picture_it_read_is_addressable(failed):
    """A transcription is a reading of an IMAGE. Judging one against a page
    nobody can see is guesswork, and the view used to offer a sentence naming
    the file."""
    conn, p, _by_id, page_ids = failed

    got = _trace(conn, p, page_ids[0])

    assert got["image_url"] == f"/api/items/{content.PAGE}/{page_ids[0]}/media"


def test_the_parameters_are_admin_material(failed):
    """A plugin's parameters carry its prompts, and prompts follow the role of
    the person asking — the same rule the editor works under."""
    conn, p, _by_id, page_ids = failed

    assert "params" in _trace(conn, p, page_ids[0], admin=True)
    assert "params" not in _trace(conn, p, page_ids[0], admin=False)


def test_the_trace_answers_for_a_failed_item(failed):
    """The whole route, as the page calls it: the failed step is in the trace,
    it says it failed, it carries the message, and it carries the input. Before
    this the last of the four was empty for every plugin step."""
    conn, p, _by_id, page_ids = failed
    conn.commit()

    got = _as(routes.api_item_trace, p["id"], "mpa/page", page_ids[0])

    step = next(s for s in got["steps"] if s["node_id"] == "transcribe")
    assert step["status"] == "error"
    assert "0 bytes" in step["error"]
    assert step["input"]["plugin"] == "pdf"
    assert step["input"]["image_url"].endswith(f"/{page_ids[0]}/media")


def test_the_trace_survives_a_plugin_that_is_gone(failed):
    """The page is opened BECAUSE something is wrong, so a second thing being
    wrong must not take it down. A kind nobody has registered — the plugin
    disabled, or unreachable when the host started — used to raise out of the
    step loop and answer 500: the trace of every item of that graph, gone, at
    exactly the moment somebody went looking for why.

    A stale step is a reason like any other, which is how the SCHEDULER has
    treated it since it stopped letting one unknown kind stop every pipeline;
    here it means the step is left out and the rest of the item's story reads.
    """
    conn, p, _by_id, page_ids = failed
    conn.commit()
    plugins.reset()          # the plugin is no longer registered

    got = _as(routes.api_item_trace, p["id"], "mpa/page", page_ids[0])

    assert all(s["kind"] != "pdf:transcribe" for s in got["steps"])
    assert got["target_id"] == page_ids[0]


def test_an_extraction_says_what_it_read(db):
    """The metadata step's input is rebuilt like the step's own. The trace
    asked the context for `text_step`, a name the context lost when it and
    `description_step` became `statement_step` — so every extraction opened
    on "the input could not be rebuilt" instead of the pages it read."""
    conn = db.connect()
    try:
        testing.seed_document(conn, doc_id=1, name="bericht.pdf", pages=2)
        nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
                 {"node_id": "meta", "kind": "llm.extract",
                  "params": {"model": "qwen3.8-27b-int4"}}]
        edges = [{"from_node": "source", "from_port": "out",
                  "to_node": "meta", "to_port": "in"}]
        p = pipelines.create(conn, "Merkmale", nodes, edges)
        node = {n["node_id"]: n for n in p["nodes"]}["meta"]
        out = routes._step_input(conn, p, node, node_types.get(node["kind"]),
                                 1, with_prompt=True)
    finally:
        conn.close()

    assert out is not None and "error" not in out, out
    assert "pages" in out

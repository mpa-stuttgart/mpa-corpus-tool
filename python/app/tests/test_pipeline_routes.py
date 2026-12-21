"""What the pipeline routes serve on top of the derivation.

The derivation itself is tested in the engine's own suite
(python/corpus-pipeline/tests/test_pipeline_work.py). What is tested HERE is
the layer this application puts over it: which of a step's results a card
shows, what a trace hands out, who gets to see a rendered prompt, and that a
recompute drops the step's own rows and nothing else.

The routes are called as functions with the guards lifted rather than through
the HTTP client — the authorisation is tested where it lives (deps.py), and a
route's job here is what it puts in the payload.
"""
from __future__ import annotations


import pytest

from mpa_corpus import content, testing
from mpa_corpus import graph as pipelines
from mpa_corpus import work
from mpa_corpus.testing import create_pipeline as _pipeline
from mpa_corpus.testing import seed_document as _doc
from mpa_corpus.testing import seed_extraction as _extracted
from mpa_corpus.testing import seed_figure as _figure
from mpa_corpus.testing import seed_outcome as _outcome
from mpa_corpus.testing import seed_page_text as _page_text
from mpa_corpus.testing import seed_statement as _statement


class _Req:
    """Stand-in request. `cookies` is all a route asks it for: who is signed in,
    if anybody, which since 2026-09-01 only decides whether a rendered prompt
    comes with the answer."""

    cookies: dict = {}


def _unguarded_api(fn, *args):
    """Call a route as a function with its guards lifted — the authorisation
    is tested where it lives (api/deps.py), the payload here."""
    import inspect

    import backend.api.routes.pipelines as pipelines_api

    admin = pipelines_api.require_machine
    pipelines_api.require_machine = lambda *a, **k: None
    try:
        # Most routes take a request for their guard; a few take none.
        if "request" in inspect.signature(fn).parameters:
            return fn(*args, _Req())
        return fn(*args)
    finally:
        pipelines_api.require_machine = admin


def _pipeline_with_one_figure(conn):
    """The advanced graph with the vector half of the projection switched
    on (the shared fixture keeps it off so that no test which merely runs a
    projection reaches a model; these are about the stored results), one
    one-page document and one detected figure on it."""
    from mpa_corpus import testing

    nodes, edges = testing.advanced_graph()
    for n in nodes:
        if n["node_id"] == "figure_store":
            n["params"] = {"model": "qwen3-embedding:4b"}
    p = pipelines.create(conn, "Test", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    page_ids = _doc(conn, pages=1)
    detect_key = by_id["detect"]["step_key"]
    _figure(conn, 1, page_ids[0], detect_key, caption="Bild 1: Zugprobe")
    return p, by_id, page_ids, detect_key


def _store_figure_vector(conn, by_id, fig_id, vec):
    import numpy as np

    from mpa_corpus import testing

    conn.execute(
        "INSERT INTO item_vectors (item_type, item_id, step_key, model,"
        " dim, vector, embedded_at)"
        " VALUES (?,?,?,?,?,?, '2026-08-17T00:00:00Z')",
        (testing.FIGURE, fig_id, by_id["figure_store"]["step_key"],
         "qwen3-embedding:4b", 4,
         np.asarray(vec, dtype=np.float32).tobytes()))


def _example_at_offset(pipelines_api, pid, node, off):
    guard = pipelines_api.require_machine
    pipelines_api.require_machine = lambda *a, **k: None
    try:
        return pipelines_api.api_step_example(pid, node, _Req(), offset=off)
    finally:
        pipelines_api.require_machine = guard


def test_results_trace_and_vector_open_the_real_data(db):     # noqa: F811
    """The traceability endpoints: a step's results list carries the report
    handle and the stored output; an item's trace shows every step's full
    result plus the input it read; a stored vector opens with its components,
    the exact embedded text and its neighbours."""
    import backend.api.routes.pipelines as pipelines_api

    from mpa_corpus import testing

    conn = db.connect()
    p, by_id, page_ids, detect_key = _pipeline_with_one_figure(conn)
    _outcome(conn, detect_key, content.PAGE, page_ids[0], "out")
    _statement(conn, 1, by_id["describe"]["step_key"], "interpret",
               "Zugprobe nach der Prüfung.")
    _statement(conn, 1, by_id["review"]["step_key"], "review",
               "Zugprobe 1.4301 nach der Prüfung, Bruch im Grundwerkstoff.")
    _outcome(conn, by_id["classify"]["step_key"], testing.FIGURE, 1,
             "schwierig",
             {"answer": "schwierig"})
    _page_text(conn, page_ids[0], by_id["transcribe"]["step_key"],
               "Seite eins mit der Zugprobe.")
    _store_figure_vector(conn, by_id, 1, [1.0, 0.0, 0.0, 0.0])
    conn.commit()

    results = _unguarded_api(pipelines_api.api_step_results, p["id"], "review")
    assert results["total"] == 1
    item = results["items"][0]
    assert item["filename"] == "MPA_903_4711.pdf" and item["place"] == "S. 1"
    assert item["output"]["kind"] == "statement"
    assert "1.4301" in item["output"]["text"]

    trace = _unguarded_api(pipelines_api.api_item_trace, p["id"],
                           testing.FIGURE, 1)
    by_node = {s["node_id"]: s for s in trace["steps"]}
    assert trace["figure"]["caption"] == "Bild 1: Zugprobe"
    # The figure's trace includes its PAGE's text step, in full.
    assert by_node["transcribe"]["output"]["text"] \
        == "Seite eins mit der Zugprobe."
    assert by_node["classify"]["output"]["outcome"] == "schwierig"
    # The detection marker reads as a result too — with the crop count and,
    # in the full output, the detections themselves.
    assert by_node["detect"]["status"] == "done"
    assert by_node["detect"]["output"]["figures"] == 1
    assert by_node["detect"]["output"]["detected"] == [
        {"figure_id": 1, "item_type": testing.FIGURE, "figure_kind": "figure",
         "caption": "Bild 1: Zugprobe", "ref_no": None}]
    # The review step's input names what it read: context and the previous
    # statement (the first interpretation).
    assert by_node["review"]["input"]["previous"] == "Zugprobe nach der Prüfung."
    assert "Zugprobe" in by_node["review"]["input"]["context"]

    vec = _unguarded_api(pipelines_api.api_step_vector, p["id"],
                         "figure_store", 1)
    assert vec["dim"] == 4 and vec["norm"] == 1.0
    assert vec["values"] == [1.0, 0.0, 0.0, 0.0]
    # The exact embedded text resolves the statement of precedence — the
    # review, never the probe.
    assert "1.4301" in vec["embedded_text"]
    conn.close()


def test_step_example_serves_one_real_result_per_card(db):     # noqa: F811
    """The example endpoint behind every editor card: one REAL stored result
    with the input the step read; `offset` cycles and wraps. Projections
    answer with the projected value, the source node with a real document,
    and a step that has not computed yet with an honest empty."""
    import backend.api.routes.pipelines as pipelines_api

    from mpa_corpus import testing

    conn = db.connect()
    p, by_id, page_ids, detect_key = _pipeline_with_one_figure(conn)
    _statement(conn, 1, by_id["describe"]["step_key"], "interpret",
               "Zugprobe nach der Prüfung.")
    _statement(conn, 1, by_id["review"]["step_key"], "review",
               "Zugprobe 1.4301 nach der Prüfung.")
    _page_text(conn, page_ids[0], by_id["transcribe"]["step_key"],
               "Seite eins mit der Zugprobe.")
    from mpa_corpus import projection
    projection.put_item_text(conn, testing.FIGURE, 1, 1,
                             "Fassung des Vorrangs", ordinal=0,
                             locator={"page_no": 1})
    conn.commit()

    # A model step: full output plus the real input (context + previous).
    ex = _unguarded_api(pipelines_api.api_step_example, p["id"], "review")
    assert ex["total"] == 1 and ex["supported"]
    assert ex["item"]["filename"] == "MPA_903_4711.pdf"
    assert ex["item"]["caption"] == "Bild 1: Zugprobe"
    assert "1.4301" in ex["step"]["output"]["text"]
    assert ex["step"]["input"]["previous"] == "Zugprobe nach der Prüfung."

    # offset wraps: 1 % 1 == 0 serves the same single example again.
    again = _example_at_offset(pipelines_api, p["id"], "review", 1)
    assert again["offset"] == 0
    assert again["item"]["target_id"] == ex["item"]["target_id"]

    # Detection: the example carries the detected crops themselves, and it
    # prefers a page WITH detections over the newest empty page.
    _outcome(conn, detect_key, content.PAGE, page_ids[0], "out")
    conn.commit()
    det = _unguarded_api(pipelines_api.api_step_example, p["id"], "detect")
    assert det["step"]["output"]["figures"] == 1
    assert det["step"]["output"]["detected"][0]["caption"] == "Bild 1: Zugprobe"

    # The projections answer with the value of record they wrote.
    store = _unguarded_api(pipelines_api.api_step_example, p["id"],
                           "figure_store")
    # One projection node, so one shape of answer — it was "text" for a page
    # and "statement" for a crop while there were two of them.
    assert store["step"]["output"] == {"kind": "text",
                                       "text": "Fassung des Vorrangs",
                                       "char_count": 20}
    proj = _unguarded_api(pipelines_api.api_step_example, p["id"], "project")
    assert proj["step"]["output"]["kind"] == "text"
    assert proj["step"]["output"]["text"] == "Projizierter Text der Seite"

    # The source node names a real document; merge has honestly nothing.
    src = _unguarded_api(pipelines_api.api_step_example, p["id"], "source")
    assert src["item"]["filename"] == "MPA_903_4711.pdf"
    assert src["item"]["parts"] == 1

    # A step with no stored results yet is an honest empty, not an error.
    empty = _unguarded_api(pipelines_api.api_step_example, p["id"], "classify")
    assert empty["total"] == 0 and empty["item"] is None
    conn.close()


def test_matrix_cache_grows_incrementally(db):     # noqa: F811
    """A growing vector set appends only the rows past the high-water mark to
    the cached matrix — the full reload of a hundred-megabyte set costs
    minutes on the deploy host and sits under every dense search. A set that
    shrank (recompute) falls back to the full reload."""
    import numpy as np

    from backend.data import embeddings

    conn = db.connect()
    _pipeline(conn)
    _doc(conn, pages=3)

    def put(page_id, vec, at):
        conn.execute(
            "INSERT OR REPLACE INTO item_vectors (item_type, item_id, step_key,"
            " model, dim, vector, embedded_at) VALUES (?,?,?, 'm', 2, ?, ?)",
            (content.PAGE, page_id, "k1",
             np.asarray(vec, dtype=np.float32).tobytes(), at))
        conn.commit()

    key = ("item", "k1", None, content.PAGE)

    def load():
        return embeddings._load_matrix(conn, "item", "k1",
                                       item_type=content.PAGE)

    embeddings._cache.clear()
    put(101, [1.0, 0.0], "2026-08-18T07:00:00Z")
    put(102, [0.0, 1.0], "2026-08-18T08:00:00Z")
    ids, _, _ = load()
    assert list(ids) == [101, 102]

    # Sentinel in the CACHED copy of the row BELOW the high-water mark: it
    # survives only if the next load merges instead of re-reading everything
    # (rows AT the mark are deliberately refetched).
    embeddings._cache[key]["mat"][0][0] = 42.0
    put(103, [1.0, 1.0], "2026-08-18T09:00:00Z")
    ids2, _, mat2 = load()
    assert list(ids2) == [101, 102, 103]
    assert mat2[0][0] == 42.0                     # merged, not reloaded
    assert list(mat2[2]) == [1.0, 1.0]

    # Shrink (recompute): the merge cannot reconcile — full reload, honest.
    conn.execute("DELETE FROM item_vectors WHERE item_id = 103")
    conn.commit()
    ids3, _, mat3 = load()
    assert list(ids3) == [101, 102]
    assert mat3[0][0] == 1.0                      # sentinel gone: fresh read
    embeddings._cache.clear()
    conn.close()


def test_text_example_prefers_substantial_pages(db):     # noqa: F811
    """The example of a text step skips '[Leere Seite]' when a page with real
    text exists — an empty page is an honest result, not the instructive
    example."""
    import backend.api.routes.pipelines as pipelines_api

    conn = db.connect()
    p, by_id = _pipeline(conn)
    page_ids = _doc(conn, pages=2)
    t = by_id["transcribe"]["step_key"]
    _page_text(conn, page_ids[0], t, "Zugversuch an S355: " * 20)   # > 200
    _page_text(conn, page_ids[1], t, "[Leere Seite]")               # newest id

    ex = _unguarded_api(pipelines_api.api_step_example, p["id"], "transcribe")
    assert "Zugversuch" in ex["step"]["output"]["text"]
    conn.close()


def test_prompts_are_rendered_for_admins_only(db):     # noqa: F811
    """Trace and example carry the RENDERED prompt of a model step — the
    executor's templates with the real inputs filled in — but only for admins:
    prompts are admin material, like the editor that sets them."""
    import backend.api.routes.pipelines as pipelines_api

    conn = db.connect()
    p, by_id = _pipeline(conn, advanced=True)
    page_ids = _doc(conn, pages=1)
    _figure(conn, 1, page_ids[0], by_id["detect"]["step_key"],
            caption="Bild 1: Zugprobe")
    _statement(conn, 1, by_id["describe"]["step_key"], "interpret",
               "Zugprobe nach der Prüfung.")
    _statement(conn, 1, by_id["review"]["step_key"], "review",
               "Zugprobe 1.4301 nach der Prüfung.")
    _page_text(conn, page_ids[0], by_id["transcribe"]["step_key"],
               "Seite eins mit der Zugprobe.")

    def _as(fn, *args, admin):
        """Both routes are admin; a non-admin is refused before anything is
        read, and an admin gets the rendered prompt."""
        from fastapi import HTTPException

        def guard(*x, **k):
            if not admin:
                raise HTTPException(403)
            return {"isAdmin": True}
        before = pipelines_api.require_machine
        pipelines_api.require_machine = guard
        try:
            return fn(*args, _Req())
        finally:
            pipelines_api.require_machine = before

    ex = _as(pipelines_api.api_step_example, p["id"], "review", admin=True)
    prompt = ex["step"]["input"]["prompt"]
    assert "Du prüfst" in prompt                       # the review template
    assert "Zugprobe nach der Prüfung." in prompt      # previous filled in

    from fastapi import HTTPException
    with pytest.raises(HTTPException) as refused:
        _as(pipelines_api.api_step_example, p["id"], "review", admin=False)
    assert refused.value.status_code == 403

    tr = _as(pipelines_api.api_item_trace, p["id"], testing.FIGURE, 1, admin=True)
    by_node = {s["node_id"]: s for s in tr["steps"]}
    # The transcribe prompt is the template verbatim (page image is the rest).
    assert by_node["transcribe"]["input"]["prompt"]
    # Describe: template rendered with the page context block.
    assert "Kontext von der Seite" in by_node["describe"]["input"]["prompt"]
    conn.close()


def test_recompute_drops_only_the_steps_own_rows(db):     # noqa: F811
    """Deleting a step's result rows IS the recompute — downstream rows keep
    their fingerprints and stay. The route refuses the human step."""
    import backend.api.routes.pipelines as pipelines_api
    from fastapi import HTTPException

    def _unguarded(fn, *args):
        admin = pipelines_api.require_machine
        pipelines_api.require_machine = lambda *a, **k: None
        try:
            return fn(*args, _Req())
        finally:
            pipelines_api.require_machine = admin

    conn = db.connect()
    p, by_id = _pipeline(conn)
    _doc(conn, pages=1)
    meta, transcribe = by_id["meta"], by_id["transcribe"]
    _page_text(conn, 101, transcribe["step_key"])
    _extracted(conn, 1, meta["step_key"])
    conn.commit()
    assert work.pending_count(conn, p, meta) == 0

    body = pipelines_api.StepRecomputeRequest(everything=True)
    out = _unguarded(pipelines_api.api_step_recompute, p["id"], "meta", body)
    assert out["reset"] == 1
    assert conn.execute("SELECT COUNT(*) FROM file_attributes WHERE step_key = ?",
                        (meta["step_key"],)).fetchone()[0] == 0
    # The page text (another step's result) is untouched, the item pends again.
    assert conn.execute("SELECT COUNT(*) FROM item_statements WHERE role = 'read'").fetchone()[0] == 1
    assert work.pending_count(conn, p, meta) == 1

    with pytest.raises(HTTPException):
        _unguarded(pipelines_api.api_step_recompute, p["id"], "nirgends", body)
    conn.close()


def test_recompute_of_a_pipeline_walks_its_own_nodes(db):     # noqa: F811
    """Re-analysing a FILE is a question about the pipeline, and the pipeline
    answers it — every step of it, scoped to that file.

    What this replaced (`POST /api/admin/reindex`) held a set of node kinds by
    name: "vlm" meant page text plus figures. A step of any other kind kept its
    results and nothing said so, which is the worst way for a re-analysis to be
    incomplete. Rows belong to a STEP, so another pipeline sharing one is
    untouched — the property the per-step route has and this must not lose."""
    import backend.api.routes.pipelines as pipelines_api

    def _unguarded(fn, *args):
        admin = pipelines_api.require_machine
        pipelines_api.require_machine = lambda *a, **k: None
        try:
            return fn(*args, _Req())
        finally:
            pipelines_api.require_machine = admin

    conn = db.connect()
    p, by_id = _pipeline(conn)
    _doc(conn, pages=1)
    _doc(conn, doc_id=2, pages=1, name="MPA_903_4712.pdf")
    meta, transcribe = by_id["meta"], by_id["transcribe"]
    for doc_id, page_id in ((1, 101), (2, 201)):
        _page_text(conn, page_id, transcribe["step_key"])
        _extracted(conn, doc_id, meta["step_key"])
    conn.commit()

    body = pipelines_api.PipelineRecomputeRequest(file_ids=[1])
    out = _unguarded(pipelines_api.api_pipeline_recompute, p["id"], body)

    # Two steps of two different shapes — one keyed on the file, one on its
    # page — both cleared, for that file only.
    assert set(out["steps"]) >= {"meta", "transcribe"}
    assert [r["file_id"] for r in conn.execute(
        "SELECT DISTINCT file_id FROM file_attributes")] == [2]
    assert [r["item_id"] for r in conn.execute(
        "SELECT item_id FROM item_statements")] == [201]
    # And the work is open again — for that file's page, and only that one.
    assert work.pending_count(conn, p, transcribe) == 1
    conn.close()


# --- trying a step that has nothing pending ----------------------------------
#
# "Try this step" falls back to ANY item in scope when the derivation names
# none, which is the normal state of a finished step. That fallback used to
# look the table up in a map of the three built-ins, keyed by the node's
# declared input type — and a visual kind no longer declares a type, it
# declares a facet. So the fallback raised `KeyError: '*visual'` for every
# vision step in the palette, and only ever on a step that had caught up.

def _visual_graph(conn):
    """A plugin's picture type, made by a plugin's step, described by the
    platform's own. Fingerprints are real: the resolved type is a function of
    them."""
    from mpa_corpus import content, graph, tree
    from mpa_corpus import nodes as node_types

    content.register(content.ContentType(
        id="cam/photo", parent=content.FILE, locator={},
        visual=content.VISUAL_FILE))
    nt = node_types.NodeType(
        kind="test.pictures", group="ingest", input_type=content.FILE,
        output_type="cam/photo", completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt

    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "make", "kind": "test.pictures", "params": {}},
             {"node_id": "describe", "kind": "vision.describe", "params": {}}]
    edges = [{"from_node": "src", "from_port": "out",
              "to_node": "make", "to_port": "in"},
             {"from_node": "make", "from_port": "out",
              "to_node": "describe", "to_port": "in"}]
    keys = graph.compute_keys(nodes, edges)
    for n in nodes:
        n["step_key"] = keys[n["node_id"]]

    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "schliff.png", "image/png",
                            tree.BUILTIN_STORAGE, "p1/schliff.png")
    cur = conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal, locator,"
        " step_key, meta_json, created_at)"
        " VALUES (?, 1, 'cam/photo', 0, '{}', ?, '{}',"
        " '2026-08-22T00:00:00Z')", (file_id, keys["make"]))
    conn.commit()
    return {"id": 1, "nodes": nodes, "edges": edges}, int(cur.lastrowid)


def test_a_finished_visual_step_can_still_be_tried_on_one_of_its_items(db):  # noqa: F811
    """A polymorphic node has no input type to look a table up by. The item
    comes off the type the GRAPH resolved — here a plugin's rows in `items`,
    which no map of built-ins would have had an entry for."""
    from mpa_corpus import content
    from mpa_corpus import nodes as node_types

    import backend.api.routes.pipelines as pipelines_api

    conn = db.connect()
    try:
        pipeline, item_id = _visual_graph(conn)
        describe = next(n for n in pipeline["nodes"]
                        if n["node_id"] == "describe")
        assert pipelines_api._any_item(conn, pipeline, describe) == item_id
    finally:
        node_types.NODE_TYPES.pop("test.pictures", None)
        content.reset()
        conn.close()


def test_it_does_not_offer_a_picture_a_different_step_made(db):  # noqa: F811
    """Two detections in one graph make two disjoint sets of crops, and trying
    one step on the other's item would render a prompt about something that
    step never sees.

    A crop and not a photograph, because the two are different cases: a crop
    hangs off a PAGE, so two producers coexist and the type declares a
    `step_column` to tell them apart. A picture that IS its file is a
    SUBDIVISION — a file is divided once however many graphs want it (`items`
    guarantee 4), so there is nothing to tell apart and filtering by one's own
    producer could only ever exclude the right rows."""
    import backend.api.routes.pipelines as pipelines_api

    conn = db.connect()
    try:
        p, by_id = _pipeline(conn, advanced=True)
        [page_id] = _doc(conn, pages=1)
        _figure(conn, 1, page_id, by_id["detect"]["step_key"])
        # A crop from somebody else's detection, newer, so an unfiltered
        # "ORDER BY id DESC LIMIT 1" would pick exactly this one.
        _figure(conn, 2, page_id, "some-other-detection", index=1)
        conn.commit()
        assert pipelines_api._any_item(conn, p, by_id["describe"]) == 1
    finally:
        conn.close()


# --- reading back what a try produced ----------------------------------------
#
# The other half of "try this step": having run the node, the route reads the
# row back out before it rolls the transaction away. WHICH table that row is in
# is the item type's business, and the branch that dispatched on it named a
# completion predicate (`C_FIGURE_DESC`) that stage 9 had renamed. The name
# was read before any branch was chosen, so every try of every kind died on the
# attribute, several stages before the type mattered.

def test_a_try_reads_its_statement_back_out_of_the_type_that_owns_it(db):   # noqa: F811
    """A crop's statement and a plugin type's both come out of
    `item_statements`, told apart by the type the graph resolved the node to.
    The ids of the two collide on purpose."""
    from mpa_corpus import content
    from mpa_corpus import nodes as node_types

    import backend.api.routes.pipelines as pipelines_api

    conn = db.connect()
    try:
        # The platform's own crops.
        p, by_id = _pipeline(conn, advanced=True)
        page_ids = _doc(conn, pages=1)
        _figure(conn, 1, page_ids[0], by_id["detect"]["step_key"])
        _statement(conn, 1, by_id["describe"]["step_key"], "description",
                   "Ein Schliffbild mit Skala.")
        detail = pipelines_api._dry_run_detail(conn, p, by_id["describe"], 1)
        assert detail["result"]["text"] == "Ein Schliffbild mit Skala."
        assert detail["result"]["role"] == "description"

        # A plugin's pictures. Figure 1 and photo 1 both exist here, and a
        # lookup that forgot the type would hand back the other one's.
        pipeline, item_id = _visual_graph(conn)
        describe = next(n for n in pipeline["nodes"]
                        if n["node_id"] == "describe")
        conn.execute(
            "INSERT INTO item_statements (item_type, item_id, step_key, role,"
            " text, created_at) VALUES ('cam/photo', ?, ?, 'description',"
            " 'Eine Aufnahme der Bruchfläche.', '2026-08-22T00:00:00Z')",
            (item_id, describe["step_key"]))
        conn.commit()
        detail = pipelines_api._dry_run_detail(conn, pipeline, describe, item_id)
        assert detail["result"]["text"] == "Eine Aufnahme der Bruchfläche."
    finally:
        node_types.NODE_TYPES.pop("test.pictures", None)
        content.reset()
        conn.close()


def test_a_new_pipeline_starts_as_a_copy_or_empty(db):     # noqa: F811
    """Without a graph the route copies `copy_of`; an explicit empty graph is
    the dialog's other choice and comes back without a single step."""
    import backend.api.routes.pipelines as pipelines_api

    conn = db.connect()
    base, _ = _pipeline(conn)
    conn.commit()
    conn.close()

    copy = _unguarded_api(pipelines_api.api_create_pipeline,
                          pipelines_api.PipelineRequest(name="Kopie",
                                                        copy_of=base["id"]))
    assert {n["node_id"] for n in copy["nodes"]} \
        == {n["node_id"] for n in base["nodes"]}
    assert len(copy["edges"]) == len(base["edges"])

    empty = _unguarded_api(pipelines_api.api_create_pipeline,
                           pipelines_api.PipelineRequest(name="Leer", nodes=[],
                                                         edges=[]))
    assert (empty["nodes"], empty["edges"]) == ([], [])
    assert empty["id"] not in (base["id"], copy["id"])


def test_the_payload_serialises_after_the_gates_were_asked(db):     # noqa: F811
    """`aspects.gates_for` memoises the graph's gates on the pipeline dict as
    frozensets. The live stream `json.dumps` the payload, so a memo that rode
    along stopped it on every tick."""
    import json

    import backend.api.routes.pipelines as pipelines_api
    from mpa_corpus import aspects

    conn = db.connect()
    p, by_id = _pipeline(conn)
    aspects.gates_for(p, by_id["meta"])
    assert "_gates" in p

    payload = pipelines_api._payload(conn, p, p["id"])
    assert "_gates" not in payload
    json.dumps(payload)
    conn.close()


def test_the_cost_preview_counts_the_analysis_scope_off_the_counter(db):     # noqa: F811
    """The route prices a moved step in the analysis scope and over every item
    of its type, both off the counter (`backend.data.counts`, inline here)."""
    import backend.api.routes.pipelines as pipelines_api
    from mpa_corpus import aspects

    conn = db.connect()
    for doc_id in (1, 2):
        _doc(conn, doc_id=doc_id, pages=1, name=f"R{doc_id}.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "step", "kind": "attr.regex", "params": {},
         "aspects": ["full"]},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    p = pipelines.create(conn, "Kosten", nodes, edges)
    conn.execute("UPDATE files SET aspects = '[\"full\"]' WHERE id = 1")
    aspects.resolve_file(conn, 1)
    conn.commit()
    conn.close()

    draft = [dict(n) for n in nodes]
    draft[1]["params"] = {"stop_after_match": True}
    out = _unguarded_api(
        pipelines_api.api_preview, p["id"],
        pipelines_api.PipelineGraphRequest(nodes=draft, edges=edges))
    row = next(c for c in out["changed"] if c["node_id"] == "step")
    assert (row["recompute"], row["recompute_ungated"]) == (1, 2)
    assert (out["recompute_total"], out["recompute_ungated_total"]) == (1, 2)
    assert out["counting"] is False

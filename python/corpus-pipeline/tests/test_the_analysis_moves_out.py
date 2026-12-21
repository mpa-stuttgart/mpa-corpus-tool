"""The analysis leaves the engine, step by step — what each move changes.

`graphics.gate` and `graphics.detect` opened a report, asked pymupdf for its
embedded rasters and its tables, cut a PNG per rectangle into the blob store and
wrote the crops as `mpa/figure`. All of it is the PDF plugin's since
2026-08-24, on the same contract a third party has, and the type went with it
as `pdf/figure`.

Four things are true afterwards that were not before, and each is a test here.
"""
from __future__ import annotations

from mpa_corpus import content, graph as pipelines, plugins, testing
from mpa_corpus import nodes as node_types


def test_the_engine_declares_no_picture_of_its_own():
    """The whole point. Every vision step resolves its scope against the
    REGISTRY, so "what can be described" is now entirely a question about which
    plugins are enabled — there is no built-in answer underneath."""
    plugins.reset()
    content.reset()
    assert content.described_types() == []
    # Four, and none of them a picture. `mpa/evidence` is the engine's own
    # analysis level (2026-08-25) — a group of blocks carrying one statement,
    # neither indexable nor citable, and not something the corpus describes.
    # Two more since 2026-09-28: `mpa/passage`, a slice of a part's text,
    # published for its vector, reported at its part, nothing to look at; and
    # `mpa/analysis`, the deep reading of a part beside its text — indexed,
    # not citable, not a subject either: it is what a picture SAYS, and it
    # has no picture of its own.
    assert sorted(t.id for t in content.all_types()) == [
        "mpa/analysis", "mpa/evidence", "mpa/file", "mpa/page", "mpa/passage"]
    assert not content.is_visual(content.PASSAGE)
    assert not content.is_visual(content.ANALYSIS)

    # And with a plugin, exactly what that plugin says.
    testing.enable_pdf_plugin()
    assert content.described_types() == [testing.FIGURE]


def test_a_picture_is_had_in_three_ways_and_cutting_is_not_one():
    """`VISUAL_CROP` meant "a rectangle on a page of a PDF, stored as a blob
    beside the report and re-cuttable from the source when the blob is gone".

    The second half is why it is gone: a picture the rectangle and the DPI can
    always reproduce did not need the stored copy, and the copy was thirteen
    thousand files a fresh deploy never received and re-made on demand anyway.
    It was also the one way a manifest was never allowed to name, so removing
    it removes the last asymmetry between the engine's pictures and anyone
    else's."""
    assert content.VISUAL_WAYS == ("blob", "file", "drawn")
    assert not hasattr(content, "VISUAL_CROP")
    assert content.get(testing.FIGURE).visual == content.VISUAL_DRAWN


def test_the_seed_finds_the_detection_instead_of_naming_it(db):
    """The same rule the divider already followed. A seeded pipeline used to
    name `graphics.gate` and `graphics.detect`; it asks the enabled plugins
    what makes the pictures of a page, and a host without one seeds a graph
    that simply has no picture branch — rather than one with two dead nodes."""
    conn = db.connect()
    pipelines.ensure_seeded(conn)
    graph = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    kinds = {n["node_id"]: n["kind"] for n in graph["nodes"]}

    assert kinds["detect_figure"] == "pdf:figures"
    assert kinds["divide_page"] == "pdf:extract"
    # And no gate. It kept a text-only page from being RENDERED, and nothing is
    # rendered while detecting any more — so in front of this step it opens the
    # same document to ask the same question. It stays available as a routing
    # decision for a graph that wants one; the default graph does not.
    assert not [k for k in kinds if k.startswith("gate")]
    conn.close()


def test_a_crop_holds_no_bytes_and_says_so(db):
    """A crop is a FUNCTION of the report's bytes, the rectangle and the DPI —
    the argument the page raster has always been drawn on. So `items.blob_ref`
    is empty for one, and the delete path has nothing of its own to collect."""
    from mpa_corpus import retention

    conn = db.connect()
    _, by_id = testing.create_pipeline(conn, advanced=True)
    pages = testing.seed_document(conn, pages=1)
    testing.seed_figure(conn, 7, pages[0], by_id["detect"]["step_key"])
    conn.commit()

    assert conn.execute("SELECT blob_ref FROM items WHERE id = 7").fetchone()[0] \
        in (None, "")
    assert retention.derived_blobs(conn, 1) == []
    conn.close()


# --- reading a page as a picture ---------------------------------------------

def test_the_engine_no_longer_reads_a_page_as_a_picture():
    """`vlm.page_transcribe` is `pdf:transcribe` (2026-08-24). It could not
    move before that day for one reason: the contract had no way for a plugin
    to spend a model, so the step that makes the 38 old scans readable at all
    was stuck in a core that could not open a PDF for anything else."""
    from mpa_corpus import nodes as node_types

    assert "vlm.page_transcribe" not in node_types.NODE_TYPES
    assert "pdf:transcribe" in node_types.NODE_TYPES
    # And its prompt went with it: a step's default prompt is in that step's
    # fingerprint, so it belongs where the step is.
    from mpa_corpus import prompts
    assert not hasattr(prompts, "PAGE_PROMPT")


def test_a_contributed_reading_is_still_a_reading():
    """The declaration `store.item` reads is `writes_text`, not a
    completion table — so a plugin's transcription is in the running for the
    published version exactly like a built-in producer's was."""
    from mpa_corpus import nodes as node_types

    nt = node_types.get("pdf:transcribe")
    assert node_types.writes_text(nt)
    assert nt.model_param == "model"


def test_the_seed_finds_whoever_reads_a_page(db):
    """Like the divider and the detection: found, not named. Three
    declarations that already exist say which step it is — it works on the
    part type, it spends a model, and it produces a text reading."""
    conn = db.connect()
    pipelines.ensure_seeded(conn)
    graph = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    by_id = {n["node_id"]: n for n in graph["nodes"]}

    assert by_id["transcribe_page"]["kind"] == "pdf:transcribe"
    # Downstream of the DIVIDER, because there are no pages before it runs —
    # and behind the per-page switch, because a page whose own letters are
    # good is not worth a vision model (`_text_router`).
    edges = {(e["from_node"], e["to_node"]) for e in graph["edges"]}
    assert by_id["pages_page"]["kind"] == "pdf:layout_route"
    assert ("divide_page", "pages_page") in edges
    assert ("pages_page", "transcribe_page") in edges
    assert {e["from_port"] for e in graph["edges"]
            if (e["from_node"], e["to_node"]) == ("pages_page",
                                                  "transcribe_page")} == {"vlm"}
    # And it reaches the projection through the one reading that covers every
    # page, whichever arm produced it.
    assert ("transcribe_page", "compose_page") in edges
    assert ("compose_page", "project_page") in edges
    conn.close()


def test_a_good_text_layer_costs_no_model(db):
    """The seed used to send EVERY page through the vision model.

    That is what a corpus of scans looks like and not what a corpus of PDFs
    looks like: a report with a perfectly good text layer was read again, page
    by page, to arrive at the words the divider had already handed over — the
    most expensive step in the graph, spent on the pages that needed it least,
    while the cheap reading sat one rank down in the precedence and was
    published nowhere.

    So the seed asks whoever owns the format for a per-part switch and draws
    both of its arms. Found the way everything else in the seed is found — off
    declarations that already exist — and the ports it sorts into ARE the
    declaration, exactly as `scan` is for the file-level router: two nameless
    outcomes say nothing about which side is which.
    """
    conn = db.connect()
    pipelines.ensure_seeded(conn)
    graph = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    edges = {(e["from_node"], e["from_port"], e["to_node"])
             for e in graph["edges"]}

    # The native arm goes straight on and spends nothing.
    assert ("pages_page", "native", "compose_page") in edges
    # And only the other one reaches a model.
    assert ("pages_page", "vlm", "transcribe_page") in edges
    assert not [e for e in edges
                if e[2] == "transcribe_page" and e[0] != "pages_page"]
    conn.close()


def test_the_switch_sees_the_pages_of_a_scan_too(db):
    """`empty` is a port and not a failure: a scan's pages exist, they simply
    carry no letters. Left unwired, the one kind of report that has to be
    transcribed would be the one that never reaches the transcription."""
    conn = db.connect()
    pipelines.ensure_seeded(conn)
    graph = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    ports = {e["from_port"] for e in graph["edges"]
             if (e["from_node"], e["to_node"]) == ("divide_page", "pages_page")}
    assert ports == {"out", "empty"}
    conn.close()


def test_the_switch_is_found_and_not_named():
    """A router over the part type that spends no model, produces nothing and
    offers no reading of its own — and names both arms."""
    assert pipelines._text_router(content.PAGE) == ("pdf:layout_route",
                                                    "native", "vlm")
    # The transcription is not one: it spends a model, which is the whole
    # difference between deciding and reading.
    nt = node_types.get("pdf:transcribe")
    assert nt.model_param and node_types.writes_text(nt)


def test_a_step_that_reads_the_text_layer_is_not_a_page_reader():
    """The rule has to separate `layout.native` from a transcription, and it
    does it on the model: reading the letters a PDF already carries costs
    nothing and is not somebody looking at the page."""
    from mpa_corpus import nodes as node_types

    assert node_types.writes_text(node_types.get("pdf:blocks"))
    assert not node_types.get("pdf:blocks").model_param
    assert pipelines._text_maker(content.PAGE) == "pdf:transcribe"


def test_a_contributed_step_says_what_it_is_called(db):
    """The editor names the engine's kinds out of its own message catalogue,
    which a third party cannot add to — so a plugin's step was drawn as its raw
    id, `pdf:transcribe`, beside cards reading "Seite transkribieren (VLM)".

    Tolerable while a contributed step was a demonstration; not once the
    seeded pipeline is mostly contributed steps. A manifest says what its kind
    is CALLED and what it DOES, per locale, and the host passes it through.
    A built-in says nothing here on purpose: two places naming one kind is the
    pair that drifts, and the catalogue wins because it is translated."""
    from mpa_corpus import nodes as node_types

    said = node_types.get("pdf:transcribe")
    assert said.name["de"] and said.description["de"]
    assert node_types.get("store.item").name == {}

    # And it reaches the editor through the same payload the ports do.
    entry = next(e for e in node_types.schema_json()
                 if e["kind"] == "pdf:transcribe")
    assert entry["name"]["de"] == said.name["de"]
    del db

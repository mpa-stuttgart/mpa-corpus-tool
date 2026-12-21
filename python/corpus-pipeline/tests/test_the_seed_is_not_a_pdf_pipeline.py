"""The default graph is what the plugins make possible (2026-08-24).

`_seed_graph` named `application/pdf` twice — once to ask what a report is
divided into, once to find the router that sorts the scans out — and every
other node hung off that one answer. So the DEFAULT pipeline of every
deployment was a PDF pipeline: a host with a spreadsheet plugin and no PDF
plugin got a source, an attribute row, and eight steps waiting for pages that
nothing would ever produce, with nothing anywhere saying so.

Nothing in this architecture says the format somebody wrote the first plugin
for is the normal one. The seed asks the same question the rest of the
contract asks — who divides what — and draws ONE BRANCH PER ANSWER.

What stays outside a branch is what is about the FILE and not about its parts:
the source and the three attribute steps. A name is readable before a single
part has been, whatever kind of file it is on.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins

#: A second file plugin, as unlike the first as the contract allows: it claims
#: two media types, divides both into the same part type, reads nothing as a
#: picture, cuts nothing out of a part and makes no searchable copy. What is
#: left is the SPINE — divide, project, describe the file, embed — and that is
#: exactly what a new format's plugin starts as.
SHEET_MANIFEST = {
    "id": "sheet", "contract": "1.0", "version": "test",
    "presentation": {
        "content_types": [
            {"id": "tab", "parent": "mpa/file",
             "name": {"de": "Blatt", "en-US": "Sheet"},
             "locator": {"index": "int"},
             "label": {"de": "Blatt {index}", "en-US": "Sheet {index}"}},
        ],
        "file_types": [
            {"content_type": "application/vnd.ms-excel",
             "extensions": [".xls"], "subdivides": "tab"},
            {"content_type": "application/vnd.openxmlformats-officedocument"
                             ".spreadsheetml.sheet",
             "extensions": [".xlsx"], "subdivides": "tab"},
        ],
    },
    "analysis": {"nodes": [
        {"kind": "extract", "input_type": "mpa/file", "output_type": "tab",
         "group": "ingest", "outputs": ["out", "empty", "error"],
         "reads_source": True, "text": True},
    ]},
}


#: A third file plugin whose parts carry NO TEXT: one picture per file, and
#: nothing that reads a photograph as a page. The shape an image plugin has,
#: and the one the metadata step has nothing to read from.
PHOTO_MANIFEST = {
    "id": "photo", "contract": "1.0", "version": "test",
    "presentation": {
        "content_types": [
            {"id": "picture", "parent": "mpa/file",
             "name": {"de": "Bild", "en-US": "Picture"},
             "locator": {}, "visual": "drawn"},
        ],
        "file_types": [
            {"content_type": "image/png", "extensions": [".png"],
             "subdivides": "picture"},
        ],
    },
    "analysis": {"nodes": [
        {"kind": "extract", "input_type": "mpa/file",
         "output_type": "picture", "group": "ingest",
         "outputs": ["out", "error"], "reads_source": True},
    ]},
}


@pytest.fixture()
def two_plugins():
    plugins.enable(plugins.parse(SHEET_MANIFEST))
    yield
    # The autouse teardown resets both registries after every test; this is
    # only here so the fixture reads as a pair.


def _seeded(conn) -> dict:
    pipelines.ensure_seeded(conn)
    return pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])


def test_a_second_file_plugin_gets_a_second_branch(db, two_plugins):
    conn = db.connect()
    kinds = {n["node_id"]: n["kind"] for n in _seeded(conn)["nodes"]}

    assert kinds["divide_page"] == "pdf:extract"
    assert kinds["divide_tab"] == "sheet:extract"
    # Each part type has its own projection, because `store.item` is a
    # singleton PER ITEM TYPE — `items_fts` is external content over
    # `item_text`, and that is a rule about the type. The embedding is that
    # same node's vector half since the two were merged, so there is one node
    # per branch and not two.
    assert kinds["project_page"] == "store.item"
    assert kinds["project_tab"] == "store.item"
    assert "embed_tab" not in kinds
    conn.close()


def test_five_formats_of_one_kind_draw_one_branch(db, two_plugins):
    """The branch is per PART TYPE, not per media type. A plugin that claims
    two spreadsheet formats and turns both into sheets divides them the same
    way, and two identical branches would be two of every step — including two
    projections over one type, which the graph refuses outright."""
    conn = db.connect()
    ids = [n["node_id"] for n in _seeded(conn)["nodes"]]
    assert len([i for i in ids if i.startswith("divide_")]) == 2
    assert pipelines.validate(*_graph(conn)) == []
    conn.close()


def _graph(conn):
    g = _seeded(conn)
    return g["nodes"], g["edges"]


def test_the_attribute_row_belongs_to_no_branch(db, two_plugins):
    """What is read out of a file's NAME is about the file. It hangs off the
    source, once, however many kinds of file the host can open."""
    conn = db.connect()
    g = _seeded(conn)
    kinds = [n["kind"] for n in g["nodes"]]
    assert kinds.count("store.attributes") == 1
    assert kinds.count("attr.regex") == 1
    edges = {(e["from_node"], e["to_node"]) for e in g["edges"]}
    assert ("source", "name") in edges
    conn.close()


def test_a_host_without_a_file_plugin_seeds_no_dangling_steps(db):
    """The failure the branch loop exists to prevent, stated. Without a
    plugin nobody divides anything, so there is no part to work on — and a
    graph of steps waiting for parts that nothing produces is worse than a
    small one, because it reads as work in progress."""
    plugins.reset()
    content.reset()
    conn = db.connect()
    g = _seeded(conn)
    kinds = {n["kind"] for n in g["nodes"]}
    assert kinds == {"source.documents", "attr.regex", "attr.lookup",
                     "store.attributes"}
    assert pipelines.validate(g["nodes"], g["edges"]) == []
    conn.close()


def test_nothing_in_the_seed_names_a_media_type():
    """The guard against the whole class. `_seed_graph` is the one place that
    used to know a format's name; if a new one appears here, the default
    pipeline has quietly become that format's pipeline again."""
    import inspect

    # The drawing is split into `_seed_*` steps and the `_Seed*` classes they
    # share; every one of them is the seed.
    drawing = [obj for name, obj in vars(pipelines).items()
               if name.startswith(("_seed_", "_Seed"))]
    assert pipelines._seed_graph in drawing
    for part in drawing:
        body = inspect.getsource(part)
        # The prose says what it used to name; the CODE is what must not.
        body = "\n".join(line.split("#", 1)[0] for line in body.split("\n"))
        if '"""' in body:
            body = body[body.index('"""', body.index('"""') + 3):]
        assert "application/" not in body, part.__name__
        assert "pdf" not in body.lower(), part.__name__


def test_the_branch_slug_keeps_two_namesakes_apart():
    """`pdf/figure` and `chart/figure` would both like to be called `figure`.
    One of them would then overwrite the other's node — silently, because a
    graph is a list and a duplicate id is only noticed much later."""
    apart = pipelines._branch_slug(["pdf/figure", "chart/figure", "mpa/page"])
    assert apart == {"pdf/figure": "pdf_figure",
                     "chart/figure": "chart_figure",
                     "mpa/page": "page"}


def test_a_branch_of_the_file_router_is_named_after_the_file():
    """The router sorts FILES, so its outcomes say which kind of file takes
    them — `pdf`, not `page`. `page` answers a different question, and that
    answer is already on the divider two cards along.

    Read off the media types the branch collects, because those are what the
    rules match on."""
    slugs = {"mpa/page": "page", "image/picture": "picture", "x/y": "y"}
    named = pipelines._branch_name(
        {"mpa/page": ["application/pdf"],
         # One family, and it says something the subtypes do not share.
         "image/picture": ["image/png", "image/jpeg"],
         # Two vendor subtypes of `application`: the family says nothing and
         # neither subtype covers the other, so the part slug stands.
         "x/y": ["application/vnd.ms-excel", "application/vnd.oasis.sheet"]},
        slugs)
    assert named == {"mpa/page": "pdf", "image/picture": "image", "x/y": "y"}


def test_a_structured_syntax_suffix_is_not_part_of_the_name():
    """`image/svg+xml` is an SVG written in XML. The suffix says how the file
    is encoded, the subtype what it is — and a port called `svg_xml` reads as
    two formats on one line."""
    named = pipelines._branch_name(
        {"image/picture": ["image/png", "image/jpeg"],
         "image/drawing": ["image/svg+xml"]},
        {"image/picture": "picture", "image/drawing": "drawing"})
    assert named == {"image/picture": "image", "image/drawing": "svg"}


def test_a_vendor_media_type_is_called_by_its_extension():
    """`vnd.openxmlformats-officedocument.wordprocessingml.document` is a
    registry entry, not a word. A port drawn with it is a card nobody reads;
    the extension the claiming plugin declared is what the file is called."""
    docx = ("application/vnd.openxmlformats-officedocument"
            ".wordprocessingml.document")
    plugins.enable(plugins.parse({
        "id": "words", "contract": "1.0", "version": "test",
        "presentation": {
            "content_types": [{"id": "part", "parent": "mpa/file",
                               "locator": {"n": "int"}}],
            "file_types": [{"content_type": docx, "extensions": [".docx"],
                            "subdivides": "part"}],
        },
        "analysis": {"nodes": [
            {"kind": "extract", "input_type": "mpa/file",
             "output_type": "part", "group": "ingest",
             "outputs": ["out", "error"], "reads_source": True,
             "text": True}]},
    }))
    try:
        named = pipelines._branch_name({"words/part": [docx]},
                                       {"words/part": "part"})
        assert named == {"words/part": "docx"}
        # Without a declared extension the subtype stands, as before.
        assert pipelines._branch_name(
            {"x/y": ["application/vnd.oasis.sheet"]},
            {"x/y": "y"}) == {"x/y": "vnd_oasis_sheet"}
    finally:
        plugins.disable("words")


def test_two_branches_that_want_the_same_word_keep_their_part_slugs():
    """A name shared by two branches names neither. The part slug is unique
    by construction, so both fall back to it rather than one of them winning
    and the other pointing at the wrong steps."""
    named = pipelines._branch_name(
        {"a/one": ["image/png", "image/jpeg"],
         "b/two": ["image/gif", "image/webp"]},
        {"a/one": "one", "b/two": "two"})
    assert named == {"a/one": "one", "b/two": "two"}


def test_a_service_over_the_whole_file_stays_with_its_claimant(db, two_plugins):
    """The one that does not follow from "a branch per part type".

    `pdf:searchable` works on `mpa/file`, so asking the registry who makes a
    searchable copy has a plugin-independent answer — and the branch loop
    would then draw that step under EVERY branch, including a spreadsheet's.
    Two nodes doing the same work, and one of them refusing its input one file
    at a time, which reads like broken data rather than a wrong graph. So
    `_rendition_maker` is asked on behalf of whoever claims the format.
    """
    conn = db.connect()
    kinds = {n["node_id"]: n["kind"] for n in _seeded(conn)["nodes"]}
    assert kinds["ocr_pdf"] == "pdf:searchable"
    assert [i for i in kinds if i.startswith("ocr_")] == ["ocr_pdf"]
    assert [i for i in kinds if i.startswith("route_")] == ["route_pdf"]
    conn.close()


def test_the_branches_do_not_share_a_row(db, two_plugins):
    """Spacing decides only readability — but two branches drawn on top of
    each other look like one graph with a cycle in it, and the seeded graph is
    the first thing anybody opens."""
    conn = db.connect()
    rows: dict[str, set[int]] = {}
    for n in _seeded(conn)["nodes"]:
        if "_" not in n["node_id"]:
            continue
        rows.setdefault(n["node_id"].rsplit("_", 1)[-1], set()).add(
            n["pos_y"] // pipelines._SEED_ROW)
    pdf = rows["page"] | rows["figure"] | rows["pdf"]
    assert pdf.isdisjoint(rows["tab"])
    conn.close()


def test_two_branches_are_routed_apart_and_not_merely_drawn_apart(db, two_plugins):
    """The half a branch loop alone does not buy.

    Every step over a file declares `input_type=mpa/file`, so nothing about
    `pdf:extract` says it is for PDFs — two dividers hanging off one source
    would each be handed the whole corpus, and the spreadsheet branch's files
    would be opened as reports one by one. `route.file` gives each file exactly
    one outcome, and that is also the proof `_routed_apart` looks for: without
    it the graph carries a permanent `two_subdivisions` warning, which is the
    engine correctly saying the split is intended rather than true.
    """
    conn = db.connect()
    g = _seeded(conn)
    kinds = {n["node_id"]: n["kind"] for n in g["nodes"]}
    assert kinds["kind"] == "route.file"

    ports = {(e["to_node"], e["from_port"]) for e in g["edges"]
             if e["from_node"] == "kind"}
    assert ("divide_page", "pdf") in ports
    assert ("divide_tab", "tab") in ports
    # The file-level services of a plugin go down its branch too: `pdf:route`
    # would otherwise be handed a spreadsheet to sort.
    assert ("route_pdf", "pdf") in ports

    codes = {w["code"] for w in pipelines.warnings(g["nodes"], g["edges"])}
    assert "two_subdivisions" not in codes
    conn.close()


def test_the_router_is_only_drawn_where_there_is_something_to_route(db):
    """One kind of file needs no decision, and a router with one outcome is a
    node that costs a pass over the corpus to say what the graph already
    says. It also moves every fingerprint below it — `step_key` hashes a
    node's predecessors — so drawing one "for symmetry" would re-key a whole
    corpus for nothing."""
    conn = db.connect()
    ids = {n["node_id"] for n in _seeded(conn)["nodes"]}
    assert "kind" not in ids
    assert "divide_page" in ids
    conn.close()


def test_the_seeded_graph_warns_about_nothing(db, two_plugins):
    """A warning is what a graph does not say about itself. The seed drew one
    from its first day — the router's residual, a file of a kind nobody
    divides stopping there — and a warning every pipeline carries by default
    is one nobody reads: it says the deployment has formats the plugins do not
    open, which is true of every deployment and no news about this graph."""
    conn = db.connect()
    g = _seeded(conn)
    assert pipelines.warnings(g["nodes"], g["edges"]) == []
    conn.close()


# --- the other door that knew a format ---------------------------------------

def test_the_upload_door_asks_the_manifests_for_an_extension():
    """`.pdf` was spelled into the upload route with the media type it should
    mean, because a browser's drag-and-drop, a `curl -T` and a departmental
    share send three different headers for the same file and the NAME had to
    be able to overrule them. That made the door know one format in a host
    whose whole point is that it knows none: a `.xlsx` dragged in arrived as
    `application/octet-stream` and was refused by a claimant check that would
    have taken it under its real type."""
    plugins.enable(plugins.parse(SHEET_MANIFEST))
    assert plugins.declared_media_type(".pdf") == "application/pdf"
    assert plugins.declared_media_type("xls") == "application/vnd.ms-excel"
    assert plugins.declared_media_type(".docx") == ""
    assert plugins.declared_media_type("") == ""


def test_an_extension_two_plugins_claim_answers_with_neither():
    """A deployment to fix rather than a coin to flip — and the header still
    decides, which is what happened before any of this existed."""
    rival = {"id": "rival", "contract": "1.0", "version": "test",
             "presentation": {"file_types": [
                 {"content_type": "application/x-rival",
                  "extensions": [".xls"], "subdivides": ""}]},
             "analysis": {"nodes": []}}
    plugins.enable(plugins.parse(SHEET_MANIFEST))
    plugins.enable(plugins.parse(rival))
    assert plugins.declared_media_type(".xls") == ""
    assert plugins.declared_media_type(".xlsx").endswith("spreadsheetml.sheet")


# --- a branch only gets what it can feed --------------------------------------

def test_a_branch_without_text_gets_no_metadata_step(db):
    """`llm.extract` reads a file's first parts and its last and asks a model
    for customer, test date, materials and standards. A branch whose parts
    carry no text hands it an empty string — so every deployment with an image
    plugin was seeded a SECOND "extract metadata" that could only ever record
    that nothing was found, once per file, for ever.

    Two of one step in the default graph is also the thing that makes it read
    as a template with holes rather than as what the plugins make possible.
    """
    plugins.enable(plugins.parse(PHOTO_MANIFEST))
    conn = db.connect()
    g = _seeded(conn)
    ids = {n["node_id"] for n in g["nodes"]}

    assert "divide_picture" in ids, "the branch itself is drawn"
    assert "project_picture" in ids
    # One, and it is the branch that has words in it.
    assert [i for i in ids if i.startswith("meta_")] == ["meta_page"]
    assert not [e for e in g["edges"] if e["to_node"] == "meta_page"
                and e["from_node"] == "project_picture"]
    conn.close()


def test_a_picture_without_words_is_read_by_looking_at_it(db):
    """A part that IS a picture and carries no text gets its description as
    its reading: published with the divider's empty text, a photograph was in
    the corpus and nobody could ask anything about it (2026-10-14). From the
    standard level up — the lowest promises no vision model (2026-11-03)."""
    plugins.enable(plugins.parse(PHOTO_MANIFEST))
    conn = db.connect()
    g = _seeded(conn)
    nodes = {n["node_id"]: n for n in g["nodes"]}
    into_project = {(e["from_node"], e.get("to_port") or "in")
                    for e in g["edges"] if e["to_node"] == "project_picture"}

    assert nodes["describe_picture"]["kind"] == "vision.describe"
    # Its only reading, so it transcribes what is printed on it.
    from mpa_corpus import prompts
    assert nodes["describe_picture"]["params"]["prompt"] \
        == prompts.PICTURE_READING_PROMPT
    assert {(e["from_node"], e["to_node"]) for e in g["edges"]} >= {
        ("divide_picture", "describe_picture")}
    assert into_project == {("describe_picture", "text")}
    # Capped above the lowest level, and the projection with it: at minimal a
    # picture has nothing to publish, and no vision model runs there.
    above = {pipelines.TIER_STANDARD, pipelines.TIER_FULL}
    assert set(nodes["describe_picture"]["aspects"]) == above
    assert set(nodes["project_picture"]["aspects"]["text"]) == above
    assert pipelines.vision_at(g["nodes"], g["edges"]) == []
    conn.close()


def test_a_branch_whose_divider_offers_text_keeps_it(db, two_plugins):
    """The other side of the same rule, and the reason it is asked of a
    DECLARATION: a divider that hands over the text it found while dividing
    (`text=True`) has given the metadata step something to read, without
    anybody reading the page a second time."""
    conn = db.connect()
    ids = {n["node_id"] for n in _seeded(conn)["nodes"]}

    assert {"meta_page", "meta_tab"} <= ids
    edges = {(e["from_node"], e["to_node"]) for e in _seeded(conn)["edges"]}
    # Into the derivation and through it to the projection, since 2026-08-31:
    # the walk over the attribute steps is transitive, so one edge each is the
    # whole wiring.
    assert ("meta_tab", "derive") in edges
    assert ("derive", "attributes") in edges
    conn.close()


def test_a_file_level_step_is_fed_from_the_file_side(db, two_plugins):
    """`llm.extract` works on a FILE, and its only edge came from the page
    projection — so the default graph drew a file-level step being fed by a
    subdivision. Its items come from the branch's own port now, and its
    grounding from the branch's text producer.

    Two edges and not one: what carries the items and what the step is
    grounded in are different questions, and the canvas draws them
    differently.
    """
    conn = db.connect()
    g = _seeded(conn)
    into = {(e["from_node"], e["from_port"]) for e in g["edges"]
            if e["to_node"] == "meta_page"}
    by_id = {n["node_id"]: n for n in g["nodes"]}

    assert ("kind", "pdf") in into, "the items, by this branch's port"
    assert ("compose_page", "out") in into, "the grounding"
    assert ("project_page", "out") not in into
    # Where a branch has no second reader, the divider IS the text producer.
    assert ("divide_tab", "out") in {(e["from_node"], e["from_port"])
                                     for e in g["edges"]
                                     if e["to_node"] == "meta_tab"}
    # And the same for the other branch, by its own port: two file-level steps
    # sharing one source would each be handed the whole corpus.
    assert ("kind", "tab") in {(e["from_node"], e["from_port"])
                               for e in g["edges"] if e["to_node"] == "meta_tab"}
    assert by_id["meta_page"]["kind"] == "llm.extract"
    assert pipelines.validate(g["nodes"], g["edges"]) == []
    conn.close()


def test_the_projection_is_a_terminal_step(db, two_plugins):
    """Nothing leaves a `store.item`. It is the corpus's answer about an item
    — the END of a branch — and an edge out of it reads as though publishing
    fed further analysis, which it never did: what a downstream step reads is
    its nearest upstream PRODUCER, and failing that what its own branch
    published, found through `work.projection_step` rather than through a
    wire.

    It also stopped being merely cosmetic once the projection took the
    embedding model as a parameter: `step_key` hashes the predecessors, so an
    edge out of it put the embedding model into the fingerprint of the
    metadata extraction and of every figure description, neither of which has
    ever read a vector. Changing which model embeds re-ran a VLM over every
    crop in the corpus.
    """
    plugins.enable(plugins.parse(PHOTO_MANIFEST))
    conn = db.connect()
    g = _seeded(conn)
    publishers = {n["node_id"] for n in g["nodes"]
                  if n["kind"] == "store.item"}
    assert publishers, "the graph has projections at all"
    assert not [e for e in g["edges"] if e["from_node"] in publishers]
    conn.close()


def test_the_grounding_reaches_the_reader_at_the_reader_s_distance(db):
    """Why the grounding hangs off the reader and not off the publisher.

    `work.statement_steps` is breadth-first and the distance IS the
    precedence. Routed through the projection, the reader arrived at the
    describe step two hops away — the same distance as the divider it is
    supposed to beat — so which of the two grounded a crop came down to the
    order the edges happened to be stored in, and a crop on a page WITH a
    text layer was described from the text layer while the corpus published
    the transcription.
    """
    from mpa_corpus import work

    conn = db.connect()
    pipelines.ensure_seeded(conn)
    pipeline = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    reader, divider = (by_id["transcribe_page"]["step_key"],
                       by_id["divide_page"]["step_key"])
    spine = by_id["compose_page"]["step_key"]

    into = {(e["from_node"], e["from_port"]) for e in pipeline["edges"]
            if e["to_node"] == "describe_figure"}
    assert into == {("detect_figure", "out"), ("compose_page", "out")}

    # The same answer the projection itself resolves, and now it is ONE step
    # rather than a race between two: since the reading arm and the native arm
    # cover disjoint pages, the composition is the only thing with a row for
    # every page — so it wins outright at both ends and the two producers
    # under it are its fallbacks.
    assert work.statement_steps(pipeline, "describe_figure")[0] == spine
    assert work.statement_steps(pipeline, "project_page") == [spine, reader,
                                                              divider]
    # And inside the composition the old precedence is exactly what decides:
    # a transcribed page beats the text layer it was routed away from.
    inside = work.statement_steps(pipeline, "compose_page")
    assert inside.index(reader) < inside.index(divider)
    conn.close()


def test_the_model_still_beats_the_filename_rules(db, two_plugins):
    """`work.attribute_steps` takes the latest first by `topo_order` rank, and
    the metadata step cannot be ready before the reader it hangs off. Every
    edge into it adds a predecessor, and a predecessor can only push a node
    later — but the precedence is what makes `customer` and the four tag
    facets right, so it is asserted rather than reasoned about."""
    from mpa_corpus import work

    conn = db.connect()
    pipelines.ensure_seeded(conn)
    pipeline = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    order = work.attribute_steps(pipeline, "attributes")

    assert order.index(by_id["meta_page"]["step_key"]) \
        < order.index(by_id["register"]["step_key"]) \
        < order.index(by_id["name"]["step_key"])
    conn.close()


def test_the_metadata_step_still_waits_for_the_text(db, two_plugins):
    """The file-side edge weakens ARRIVAL — several inbound edges are OR-ed —
    and arrival is not what holds this step. `work._kind_scope` requires the
    parts to carry text, found by walking upstream rather than by following
    one edge, and it is ANDed with arrival."""
    from mpa_corpus import testing, work

    conn = db.connect()
    pipelines.ensure_seeded(conn)
    pipeline = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    # One report, routed down this branch and divided by this branch's
    # divider — so it has ARRIVED, by the very edge this change added. Analysed
    # FOR its metadata, because the seed annotates that end and a report nobody
    # wants metadata from is no work for this step whatever has arrived
    # (`mpa_corpus.aspects`) — which is a different reason for an empty queue
    # than the one under test.
    testing.seed_document(conn, pages=0, aspects=[pipelines.TIER_MINIMAL])
    testing.seed_outcome(conn, by_id["kind"]["step_key"], "document", 1, "pdf")
    testing.seed_outcome(conn, by_id["divide_page"]["step_key"], "document", 1,
                         "out")
    page = testing.seed_part(conn, 101, 1, ordinal=0, locator={"page_no": 1},
                             text="", step_key=by_id["divide_page"]["step_key"])
    conn.commit()

    assert work.next_items(conn, pipeline, by_id["meta_page"], 10) == [], \
        "arrived, and nothing has read the page yet"

    testing.seed_page_text(conn, page, by_id["compose_page"]["step_key"],
                           "Zugversuch an 1.4301.")

    assert work.next_items(conn, pipeline, by_id["meta_page"], 10) == [1]
    conn.close()


def test_a_branch_whose_divider_is_its_reader_reads_its_own_parts(db, two_plugins):
    """The sheet branch has no second reader, so its metadata step reads what
    the divider read — in TABS, not in pages. The walk upstream for the part
    type used to accept only a node that works on parts, went past the
    divider (which works on the file) and fell back to `mpa/page`: a workbook
    has none, and the step's backlog was silently empty for good."""
    from mpa_corpus import testing, work

    conn = db.connect()
    pipelines.ensure_seeded(conn)
    pipeline = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    assert work.upstream_part_type(pipeline, "meta_tab") == "sheet/tab"
    assert work.upstream_part_type(pipeline, "meta_page") == content.PAGE

    testing.seed_document(conn, pages=0, name="Messreihe.xlsx",
                          aspects=[pipelines.TIER_MINIMAL])
    tab_port = next(e["from_port"] for e in pipeline["edges"]
                    if e["to_node"] == "divide_tab")
    testing.seed_outcome(conn, by_id["kind"]["step_key"], "document", 1, tab_port)
    testing.seed_outcome(conn, by_id["divide_tab"]["step_key"], "document", 1,
                         "out")
    tab = testing.seed_part(conn, 101, 1, ordinal=0, locator={"index": 1},
                            text="", type_id="sheet/tab",
                            step_key=by_id["divide_tab"]["step_key"])
    conn.commit()
    assert work.next_items(conn, pipeline, by_id["meta_tab"], 10) == []

    testing.seed_page_text(conn, tab, by_id["divide_tab"]["step_key"],
                           "Probe | Rm\nZ1 | 596", type_id="sheet/tab")
    assert work.next_items(conn, pipeline, by_id["meta_tab"], 10) == [1]
    conn.close()

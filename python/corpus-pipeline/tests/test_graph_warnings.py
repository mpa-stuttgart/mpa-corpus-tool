"""Where a graph computes something nobody reads.

A problem (`graph.validate`) is a graph that cannot work. A warning is a graph
that works and wastes, and the wasting is silent by construction: the step runs,
records its outcome, reports no backlog, and writes a row that no projection, no
retrieval arm and no citation will ever ask for. Nothing anywhere goes red.

Every warning here is derived from the catalogue's `writes` declaration rather
than from a list of kind names — a plugin's step is caught by the same rules.
"""
from __future__ import annotations


from mpa_corpus import content, graph as pipelines
from mpa_corpus import nodes as node_types


def _codes(nodes, edges, node_id=None):
    """The warnings these graphs are about. Not `vision_at_lowest_level`:
    they carry no aspects, so every vision step in them runs at every level,
    which is true and is asked in its own file
    (`test_no_model_looks_at_a_picture_at_the_lowest_level.py`)."""
    found = pipelines.warnings(nodes, edges)
    return sorted(w["code"] for w in found
                  if (node_id is None or w["node_id"] == node_id)
                  and w["code"] != "vision_at_lowest_level")


def _n(node_id, kind, **params):
    return {"node_id": node_id, "kind": kind, "params": params or {}}


def _e(a, b, port="out"):
    return {"from_node": a, "from_port": port, "to_node": b, "to_port": "in"}


def test_a_description_with_no_projection_behind_it_is_never_published():
    """The most expensive silent waste there is: a vision model describes
    thirteen thousand figures and `store.item` is not in the graph."""
    nodes = [_n("src", "source.documents"), _n("gate", "pdf:gate"),
             _n("detect", "pdf:figures"), _n("describe", "vision.describe")]
    edges = [_e("src", "gate"), _e("gate", "detect", "has_graphics"),
             _e("detect", "describe")]
    assert "never_projected" in _codes(nodes, edges, "describe")

    nodes.append(_n("store", "store.item"))
    edges.append(_e("describe", "store"))
    assert "never_projected" not in _codes(nodes, edges, "describe")


def test_the_crosschecks_own_description_is_not_flagged():
    """It is probe material and never projected ON PURPOSE — the point of the
    check is that this model did not see the existing text. A warning here
    would teach people to ignore the warnings."""
    nodes = [_n("src", "source.documents"), _n("gate", "pdf:gate"),
             _n("detect", "pdf:figures"), _n("describe", "vision.describe"),
             _n("cross", "llm.crosscheck"), _n("store", "store.item")]
    edges = [_e("src", "gate"), _e("gate", "detect", "has_graphics"),
             _e("detect", "describe"), _e("describe", "cross"),
             _e("cross", "store", "consistent")]
    assert _codes(nodes, edges, "cross") == []


def test_vectors_over_a_type_no_retrieval_arm_reads():
    """An embedding step is cheap to wire and expensive to run. Over a type
    that is neither a passage nor `mpa/figure`, every vector it makes is
    unreachable."""
    content.register(content.ContentType(
        id="x/block", parent=content.PAGE, indexable=False,
        visual=content.VISUAL_BLOB))
    nt = node_types.NodeType(
        kind="x.blocks", group="ingest", input_type=content.PAGE,
        output_type="x/block", completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        nodes = [_n("src", "source.documents"), _n("make", "x.blocks"),
                 _n("embed", "store.item")]
        edges = [_e("src", "make"), _e("make", "embed")]
        assert "unread_vectors" in _codes(nodes, edges, "embed")
    finally:
        node_types.NODE_TYPES.pop("x.blocks", None)
        content.reset()


def test_a_passage_type_is_read_and_is_not_flagged():
    """The same graph over a type that hangs off the FILE: the keyword ladder
    searches it and, since the general matrices, so do the dense arms."""
    content.register(content.ContentType(
        id="cam/photo", parent=content.FILE, visual=content.VISUAL_FILE))
    nt = node_types.NodeType(
        kind="cam.shots", group="ingest", input_type=content.FILE,
        output_type="cam/photo", completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        nodes = [_n("src", "source.documents"), _n("make", "cam.shots"),
                 _n("embed", "store.item")]
        edges = [_e("src", "make"), _e("make", "embed")]
        assert "unread_vectors" not in _codes(nodes, edges, "embed")
    finally:
        node_types.NODE_TYPES.pop("cam.shots", None)
        content.reset()


def test_blocks_on_the_way_to_a_page_embedding_are_not_flagged():
    """The Advanced 2 shape: the page embedding hangs off the projection, and
    what feeds the projection is the composition over layout BLOCKS. So an
    unindexable type reaches the embedding, and the type it embeds is still the
    page — `ANY_ITEM` walks past a type the corpus does not publish, which is
    the whole reason that facet asks `is_indexed_item`.

    Asking what is FED IN saw the blocks and warned about the one graph that is
    correct here. The question is which types ANSWER the facet."""
    content.register(content.ContentType(
        id="x/block", parent=content.PAGE, indexable=False,
        visual=content.VISUAL_BLOB))
    nt = node_types.NodeType(
        kind="x.blocks", group="ingest", input_type=content.PAGE,
        output_type="x/block", completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        nodes = [_n("src", "source.documents"), _n("divide", "pdf:extract"),
                 _n("make", "x.blocks"), _n("compose", "text.compose"),
                 _n("project", "store.item")]
        edges = [_e("src", "divide"), _e("divide", "make"),
                 _e("make", "compose"), _e("compose", "project")]
        assert "unread_vectors" not in _codes(nodes, edges, "project")
    finally:
        node_types.NODE_TYPES.pop("x.blocks", None)
        content.reset()


def test_a_residual_outcome_that_leads_nowhere_is_not_worth_a_word():
    """"Everything my rules did not name" is a legitimate place to stop — a
    corpus of CSV and TeX files no branch analyses is not a mistake. It was a
    hard error once, which forced a graph to draw an edge meaning nothing, and
    then a warning, which every seeded pipeline carried from its first day. A
    warning that is on by default says nothing about the graph it is on."""
    nodes = [_n("src", "source.documents"),
             _n("route", "route.file",
                rules=[{"id": "bild", "field": "plugin", "op": "==",
                        "value": "image"}]),
             _n("name", "attr.regex")]
    edges = [_e("src", "route"), _e("route", "name", "bild")]
    assert pipelines.validate(nodes, edges) == []
    assert _codes(nodes, edges, "route") == []


def test_an_outcome_somebody_declared_is_still_refused():
    """A rule id or a classifier outcome is a name a person typed and meant.
    Items vanishing into it is the failure this design exists to avoid."""
    nodes = [_n("src", "source.documents"),
             _n("route", "route.file",
                rules=[{"id": "bild", "field": "plugin", "op": "==",
                        "value": "image"}])]
    edges = [_e("src", "route")]
    assert any("bild" in p for p in pipelines.validate(nodes, edges))


def test_items_nothing_analyses():
    """The rows are written and the projection makes them findable — and every
    analysis the graph could have run over them is missing."""
    content.register(content.ContentType(
        id="cam/photo", parent=content.FILE, visual=content.VISUAL_FILE))
    nt = node_types.NodeType(
        kind="cam.shots", group="ingest", input_type=content.FILE,
        output_type="cam/photo", completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        nodes = [_n("src", "source.documents"), _n("make", "cam.shots")]
        edges = [_e("src", "make")]
        assert "items_unused" in _codes(nodes, edges, "make")
    finally:
        node_types.NODE_TYPES.pop("cam.shots", None)
        content.reset()


def test_a_decision_nobody_acts_on():
    nodes = [_n("src", "source.documents"), _n("gate", "pdf:gate")]
    edges = [_e("src", "gate")]
    assert "decision_unused" in _codes(nodes, edges, "gate")


def test_a_clean_graph_warns_about_nothing():
    """The seeded pipeline is what a correct graph looks like; a warning set
    that fires on it is a warning set nobody will read."""
    nodes, edges = pipelines._seed_graph("m", "m", "m")
    assert pipelines.warnings(nodes, edges) == []


def test_one_text_version_is_projected_and_the_others_are_deliberate():
    """The seeded shape: two producers off the same source, one projected. The
    loser is a reference version and carries the card's fallback badge — it is
    not waste, and warning about it would fire on the pipeline every deployment
    starts with."""
    nodes = [_n("src", "source.documents"), _n("a", "pdf:transcribe"),
             _n("b", "pdf:blocks"), _n("project", "store.item")]
    edges = [_e("src", "a"), _e("src", "b"), _e("a", "project")]
    assert "never_projected" not in _codes(nodes, edges, "b")

    # ...but a graph where NO text version is projected has computed the text
    # of every page for nothing.
    assert "never_projected" in _codes(nodes[:3], edges[:2], "b")


def _register_a_shot_divider():
    content.register(content.ContentType(
        id="cam/shot", parent=content.FILE, locator={"t": "int"},
        storage=content.ItemStorage(table="items", file_column="file_id",
                                    where="{alias}.type = ?",
                                    params=("cam/shot",))))
    node_types.NODE_TYPES["cam.split"] = node_types.NodeType(
        kind="cam.split", group="ingest", input_type=content.FILE,
        output_type="cam/shot", outputs=("out", "error"),
        completion=node_types.C_GENERIC)


def _routed_dividers_warn_only_where_they_meet(nodes):
    # ...but not when a `route.file` sends them down different outcomes.
    # That node gives each file exactly ONE outcome, so a file on one
    # branch cannot be on the sibling — whatever the rules say, which is
    # why no rule is read to know it. Without this, every corpus holding
    # more than one kind of file carries a permanent warning about a
    # collision that cannot occur, and a warning nobody can act on is one
    # nobody reads by the third time they meet it.
    nodes.append(_n("route", "route.file",
                    rules=[{"id": "reports"}, {"id": "video"}]))
    edges = [_e("src", "route"),
             _e("route", "split", port="video"),
             _e("route", "frames", port="reports"),
             _e("split", "keep")]
    assert "two_subdivisions" not in _codes(nodes, edges)

    # Same router, SAME outcome: they really do meet, and it is said again.
    edges = [_e("src", "route"),
             _e("route", "split", port="reports"),
             _e("route", "frames", port="reports"),
             _e("split", "keep")]
    assert "two_subdivisions" in _codes(nodes, edges)

    # Two routers in series — the default graph's shape: the first splits
    # off reports, a second divides what is `other`. A divider on the
    # second router's branch is on the first one's `other` branch too, so
    # it is apart from the report divider. The walk used to stop at the
    # second router, never saw the first, and warned on both.
    nodes.append(_n("rest", "route.file", rules=[{"id": "video"}]))
    edges = [_e("src", "route"),
             _e("route", "frames", port="reports"),
             _e("route", "rest", port="other"),
             _e("rest", "split", port="video"),
             _e("split", "keep")]
    assert "two_subdivisions" not in _codes(nodes, edges)

    # Nested, but the second router hangs off the SAME branch as the
    # other divider: they meet, and it is still said.
    edges = [_e("src", "route"),
             _e("route", "frames", port="reports"),
             _e("route", "rest", port="reports"),
             _e("rest", "split", port="video"),
             _e("split", "keep")]
    assert "two_subdivisions" in _codes(nodes, edges)


def test_two_ways_of_dividing_a_file_are_visible_before_the_run():
    """`items.make` refuses the second subdivision of a file outright, because
    both types are indexable and hang off the file — the same passage would be
    a search hit twice, once per type, with nothing anywhere red. Here it is
    only a warning: two producers on different branches of a `route.file` are
    correct, and the graph cannot tell them apart from two on one branch."""
    try:
        _register_a_shot_divider()
        nodes = [_n("src", "source.documents"), _n("split", "cam.split"),
                 _n("keep", "store.item")]
        edges = [_e("src", "split"), _e("split", "keep")]
        # One subdivision: nothing to say.
        assert "two_subdivisions" not in _codes(nodes, edges)

        # A second producer, of a different part type, in the same graph.
        node_types.NODE_TYPES["cam.frames"] = node_types.NodeType(
            kind="cam.frames", group="ingest", input_type=content.FILE,
            output_type=content.PAGE, outputs=("out", "error"),
            completion=node_types.C_GENERIC)
        nodes.append(_n("frames", "cam.frames"))
        edges.append(_e("src", "frames"))
        found = [w for w in pipelines.warnings(nodes, edges)
                 if w["code"] == "two_subdivisions"]
        assert {w["node_id"] for w in found} == {"split", "frames"}
        assert found[0]["detail"]["others"] in (content.PAGE, "cam/shot")

        _routed_dividers_warn_only_where_they_meet(nodes)
    finally:
        node_types.NODE_TYPES.pop("cam.split", None)
        node_types.NODE_TYPES.pop("cam.frames", None)
        content.reset()

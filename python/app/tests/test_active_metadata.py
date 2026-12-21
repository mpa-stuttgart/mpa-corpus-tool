"""Which extraction the corpus reads, when it holds more than one.

A corpus can hold several metadata states at once — that is the whole point of
keying a result on the step that produced it. Two views used to pick the live
one, `doc_meta_active` and `doc_tags_active`, and every read path of the app
went through them.

Both are gone with their tables (2026-08-25), and so is the
last place where "which state is live" was resolved at READ time, in SQL, on
two dialects. It is resolved where every other derived fact about a file has
resolved it since stage 8: by the projection step. `store.attributes` reads the
steps upstream of it (`work.attribute_steps` — latest first, so the last word
wins) and writes the live answer into `files` and `file_field_values`.

Which makes the property below the same one the views promised, with the naming
of a node kind gone from it for good: the view picked the live state with
`pipeline_nodes.kind = 'llm.extract'` once, so an extraction a
plugin contributed wrote correct rows that no reader would ever pick. Now
nothing anywhere asks what kind of step said a thing.

Since 2026-08-26 every pipeline projects and holds its own answer, keyed by its
projection step. So there are two questions here and they have two answers: what
does THIS state say about the file, and what does the corpus say when nobody
named a state. The second is the PRIMARY pipeline's — an unkeyed row it writes
beside its own — and not "whichever graph projected last", which is what it
amounted to while there was one row for everybody.
"""
from __future__ import annotations

from mpa_corpus import attributes, graph as pipelines, runner, testing


def _pipeline(conn, name: str, kind: str, **params) -> dict:
    """A graph that extracts and then projects.

    `params` is what makes two of these two STATES: a step_key is a fingerprint
    over kind, parameters and predecessors, so two graphs built the same way
    are one state and share their rows — which is the point of the key and not
    a thing to work around.
    """
    # The pipeline declares the facts it can hold (2026-08-29), on its
    # PROJECTION (2026-08-31): a graph that says nothing about `customer`
    # projects nothing under that name — which is correct, and is why every
    # graph here has to say it.
    declares = {"fields": [{"id": "customer", "type": "string",
                            "name_de": "Kunde", "name_en": "Customer",
                            "facet": "yes"},
                           {"id": "process", "type": "multi",
                            "name_de": "Verfahren", "name_en": "Process",
                            "facet": "yes"}]}
    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "meta", "kind": kind, "params": dict(params)},
             {"node_id": "store", "kind": "store.attributes",
              "params": declares}]
    edges = [{"from_node": "src", "from_port": "out",
              "to_node": "meta", "to_port": "in"},
             {"from_node": "meta", "from_port": "out",
              "to_node": "store", "to_port": "in"}]
    return pipelines.create(conn, name, nodes, edges)


def _step(pipeline: dict, node_id: str) -> str:
    return {n["node_id"]: n for n in pipeline["nodes"]}[node_id]["step_key"]


def _project(conn, pipeline: dict, doc_id: int) -> None:
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    runner.run(conn, pipeline, by_id["store"], [doc_id])


def _said(conn, doc_id: int, step_key: str, customer: str) -> None:
    """What an extraction states about a file — the general table, whichever
    step it was. It used to be a row in `doc_meta` and one in `doc_tags`, and
    a plugin could write neither."""
    attributes.put(conn, step_key, doc_id, {"customer": [customer],
                                            "process": [customer]})


def _live(conn, doc_id: int, field: str) -> str | None:
    values = attributes.projected(conn, doc_id).get(field) or []
    return values[0] if values else None


def test_the_projecting_pipelines_extraction_is_the_one_the_corpus_reads(db):
    """Two states, both real; the corpus answers out of the one that projected
    — not out of whichever ran its model last."""
    conn = db.connect()
    testing.seed_document(conn, doc_id=1, name="bericht.pdf")
    first = _pipeline(conn, "Alt", "llm.extract", model="alt")
    second = _pipeline(conn, "Neu", "llm.extract", model="neu")

    # The OLDER state's rows go in second, so recency cannot be what decides.
    _said(conn, 1, _step(second, "meta"), "Kunde Neu")
    _said(conn, 1, _step(first, "meta"), "Kunde Alt")
    _project(conn, first, 1)

    assert _live(conn, 1, "customer") == "Kunde Alt"
    assert _live(conn, 1, "process") == "Kunde Alt"

    # The second one projects too — it may, since 2026-08-26 — and holds its
    # own answer without displacing the live one. Projecting is not becoming
    # primary; a second graph running is not the corpus changing its mind.
    _project(conn, second, 1)
    assert _own(conn, 1, second, "customer") == "Kunde Neu"
    assert _own(conn, 1, first, "customer") == "Kunde Alt"
    assert _live(conn, 1, "customer") == "Kunde Alt"

    # Being made primary is what moves the live answer, and it converges
    # through the ordinary scheduler: the projection is pending again because
    # the unkeyed row differs from what this graph says.
    pipelines.set_active(conn, second["id"])
    _project(conn, second, 1)
    assert _live(conn, 1, "customer") == "Kunde Neu"
    conn.close()


def _own(conn, doc_id: int, pipeline: dict, field: str) -> str | None:
    """What ONE pipeline's projection says — its own step's rows."""
    values = attributes.projected(
        conn, doc_id, _step(pipeline, "store")).get(field) or []
    return values[0] if values else None


def test_an_extraction_a_plugin_contributed_can_be_the_live_one(db):
    """The reason the node kind came out of the view, and then the view out of
    the corpus. A contributed extraction writes the same rows under its own
    step; picking by kind meant those rows were correct, complete and never
    read."""
    from mpa_corpus import nodes as node_types

    conn = db.connect()
    testing.seed_document(conn, doc_id=1, name="bericht.pdf")
    builtin = _pipeline(conn, "Eingebaut", "llm.extract", model="eingebaut")

    # A plugin's own extraction kind, registered the way `plugins.enable` does.
    nt = node_types.NodeType(
        kind="acme:extract", group="model", input_type=node_types.FILE,
        writes_attributes=True, completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        contributed = _pipeline(conn, "Von Acme", "acme:extract")
        _said(conn, 1, _step(builtin, "meta"), "Kunde Eingebaut")
        _said(conn, 1, _step(contributed, "meta"), "Kunde Acme")
        pipelines.set_active(conn, contributed["id"])
        _project(conn, contributed, 1)

        assert _live(conn, 1, "customer") == "Kunde Acme"
    finally:
        node_types.NODE_TYPES.pop("acme:extract", None)
        conn.close()


def test_a_state_that_says_nothing_does_not_erase_the_one_that_did(db):
    """A pipeline whose extraction has not run yet must not blank the corpus
    on activation — the projection clears a field its live steps no longer
    state, and "has said nothing at all" is not that."""
    conn = db.connect()
    testing.seed_document(conn, doc_id=1, name="bericht.pdf")
    first = _pipeline(conn, "Alt", "llm.extract", model="alt")
    empty = _pipeline(conn, "Leer", "llm.extract", model="leer")

    _said(conn, 1, _step(first, "meta"), "Kunde Alt")
    _project(conn, first, 1)
    # The empty one becomes primary — the moment this test is about, because
    # only the primary pipeline writes the live answer and only an activation
    # can hand it to a graph that has extracted nothing.
    pipelines.set_active(conn, empty["id"])
    _project(conn, empty, 1)

    assert _live(conn, 1, "customer") == "Kunde Alt"
    conn.close()

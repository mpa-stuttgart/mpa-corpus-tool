"""An attribute is three things, and they belong to three steps.

Its VALUE, which every attribute step may state; its EXTRACTION, which is the
rule or the prompt that produced one; and its DECLARATION — what the fact is
called, how it sorts, whether it is a facet. All three lived in one `fields`
table carried by every extracting step until 2026-08-31, which cost exactly one
thing and it is the thing this file is about: a second way of extracting one
fact meant repeating the whole declaration, and the copies were then resolved
by topology while the VALUES were resolved by a different rule over the same
steps. Nothing showed which node had won a name.

The declaration is the projection's now — one owner per pipeline, because
`store.attributes` is a singleton — and an extraction carries only what it
ASKS for.
"""
from __future__ import annotations

from mpa_corpus import fields, graph as pipelines, nodes as node_types, runner
from mpa_corpus.testing import seed_document


def _graph(fields_rows, *, patterns=None, ask=None):
    """source -> two extractors -> projection. Both state `customer`; only the
    projection says what `customer` is."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "name", "kind": "attr.regex",
         "params": {"patterns": patterns or []}, "pos_x": 100, "pos_y": 0},
        {"node_id": "meta", "kind": "llm.extract",
         "params": {"ask": ask or []}, "pos_x": 200, "pos_y": 0},
        {"node_id": "store", "kind": "store.attributes",
         "params": {"fields": fields_rows}, "pos_x": 300, "pos_y": 0},
    ]
    edges = [("source", "name"), ("name", "meta"), ("meta", "store"),
             ("name", "store")]
    return nodes, [{"from_node": a, "from_port": "out", "to_node": b,
                    "to_port": "in"} for a, b in edges]


CUSTOMER = [{"id": "customer", "type": "string", "name_de": "Kunde",
             "name_en": "Customer", "facet": "yes"}]


def test_the_projection_owns_the_declaration():
    nodes, edges = _graph(CUSTOMER)
    catalog = fields.catalog({"nodes": nodes, "edges": edges})

    assert catalog["customer"].name["de"] == "Kunde"
    assert catalog["customer"].step == "store"
    assert node_types.get("store.attributes").declares_fields
    assert not node_types.get("llm.extract").declares_fields


def test_an_extractor_can_no_longer_declare():
    """The half that makes the ownership real. A `fields` list on a step that
    is not the projection is not merely ignored — the graph says so, because
    silently ignoring it would leave a name and a type on the canvas that
    nothing reads."""
    nodes, edges = _graph([])
    nodes[1]["params"]["fields"] = CUSTOMER
    catalog = fields.catalog({"nodes": nodes, "edges": edges})

    assert "customer" not in catalog
    problems = pipelines.validate(nodes, edges)
    assert any("declares fields and is not the projection" in p
               for p in problems)


def test_two_extractors_of_one_fact_need_no_second_declaration(db):  # noqa: F811
    """The point of the whole change. A filename rule and a model both state
    `customer`; neither says what `customer` is, and the later one wins the
    VALUE by topology exactly as before."""
    from mpa_corpus import attributes

    conn = db.connect()
    seed_document(conn, doc_id=1, name="Acme_881234.pdf", pages=1)
    nodes, edges = _graph(
        CUSTOMER,
        patterns=[{"pattern": r"^(?P<customer>[A-Za-z]+)_", "field": ""}])
    p = pipelines.create(conn, "Zwei Wege", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}

    runner.run(conn, p, by_id["name"], [1])
    said = attributes.read(conn, 1, [by_id["name"]["step_key"]])
    assert said["customer"] == ["Acme"]

    # The model's word, written directly: what matters here is the precedence,
    # not the call.
    attributes.put(conn, by_id["meta"]["step_key"], 1,
                   {"customer": ["Acme Industrieservice GmbH"]})
    conn.commit()

    from mpa_corpus import work
    steps = work.attribute_steps(p, "store")
    assert attributes.read(conn, 1, steps)["customer"] == [
        "Acme Industrieservice GmbH"], "the later step wins the value"
    conn.close()


# --- the two copies the fingerprint forbids collapsing ------------------------

def test_an_ask_for_something_nothing_declares_is_reported():
    nodes, edges = _graph(CUSTOMER, ask=[{"field": "revision"}])

    assert any("asks for 'revision', which nothing declares" in p
               for p in pipelines.validate(nodes, edges))


def test_an_ask_that_disagrees_about_the_type_is_reported():
    """`type` is on both tables on purpose — one decides the shape of the
    answer, the other the number line — and this is what keeps them copies."""
    nodes, edges = _graph(CUSTOMER,
                          ask=[{"field": "customer", "type": "multi"}])

    assert any("asked as 'multi' and declared as 'string'" in p
               for p in pipelines.validate(nodes, edges))


def test_an_ask_that_disagrees_about_the_vocabulary_is_reported():
    declared = [{"id": "process", "type": "multi", "vocabulary": "Verfahren"}]
    nodes, edges = _graph(declared, ask=[{"field": "process", "type": "multi",
                                          "vocabulary": "Werkstoff"}])

    assert any("a model would answer values the facet cannot name" in p
               for p in pipelines.validate(nodes, edges))


def test_an_ask_that_agrees_is_silent():
    nodes, edges = _graph(CUSTOMER, ask=[{"field": "customer",
                                          "type": "string"}])

    assert pipelines.validate(nodes, edges) == []


def test_the_ask_is_in_the_fingerprint_and_the_declaration_is_not():
    """The asymmetry the split exists for. What a model is TOLD decides what
    came out, so it re-keys; what a fact is CALLED cannot change what a regex
    found, so the two deterministic steps carry nothing that re-keys them."""
    bare = pipelines.step_key("llm.extract", {}, [])
    asked = pipelines.step_key("llm.extract", {"ask": CUSTOMER}, [])
    assert bare != asked

    plain = pipelines.step_key("attr.regex", {"patterns": []}, [])
    assert plain == pipelines.step_key("attr.regex", {"patterns": []}, [])

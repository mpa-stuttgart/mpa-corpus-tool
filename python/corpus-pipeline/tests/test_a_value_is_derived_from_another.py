"""Values out of values — the third of the three attribute operations.

There was exactly one such rule in the platform, `year` from `test_date`, and
it was a `from` cell on the field declaration resolved inside the model
executor. So the one step that spends a model derived a year, and a filename
rule that read a perfectly good date derived nothing: the same fact was
computed or not depending on which kind of step had happened to state its
source.

It is a step now, and the rules are its parameters — the same place the
archive's vocabulary of values has lived since stage 8.
"""
from __future__ import annotations

from mpa_corpus import attributes, graph as pipelines, runner, work
from mpa_corpus.executors import attributes as ops
from mpa_corpus.testing import seed_document


def _graph(rules, patterns=None, declared=None):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "name", "kind": "attr.regex",
         "params": {"patterns": patterns or []}, "pos_x": 100, "pos_y": 0},
        {"node_id": "derive", "kind": "attr.derive",
         "params": {"derivations": rules}, "pos_x": 200, "pos_y": 0},
        {"node_id": "store", "kind": "store.attributes",
         "params": {"fields": declared or DECLARED}, "pos_x": 300, "pos_y": 0},
    ]
    edges = [("source", "name"), ("name", "derive"), ("derive", "store")]
    return nodes, [{"from_node": a, "from_port": "out", "to_node": b,
                    "to_port": "in"} for a, b in edges]


DECLARED = [{"id": "test_date", "type": "date", "name_de": "Prüfdatum"},
            {"id": "year", "type": "int", "name_de": "Jahr", "facet": "yes"},
            {"id": "customer", "type": "string", "name_de": "Kunde"}]


# --- the operations themselves ------------------------------------------------

def test_a_year_is_the_front_of_a_date():
    assert ops.derive({"test_date": ["2013-05-02"]},
                      [{"to": "year", "op": "year", "from": "test_date"}]) \
        == {"year": ["2013"]}


def test_a_source_nothing_stated_derives_nothing():
    """And nothing is not an empty value. An empty string would take the value
    below this step AWAY; silence leaves it standing."""
    assert ops.derive({}, [{"to": "year", "op": "year",
                            "from": "test_date"}]) == {}


def test_a_default_fills_only_where_nothing_was_said():
    rules = [{"to": "doc_type", "op": "default", "value": "Bericht"}]

    assert ops.derive({}, rules) == {"doc_type": ["Bericht"]}
    assert ops.derive({"doc_type": ["Gutachten"]}, rules) == {}


def test_later_rules_see_what_earlier_ones_wrote():
    """Which is what lets a value be copied and then cleaned, in the order a
    person wrote the rows."""
    found = ops.derive(
        {"project": ["Vorhaben Riss GmbH"]},
        [{"to": "customer", "op": "copy", "from": "project"},
         {"to": "customer", "op": "replace", "pattern": r"^Vorhaben\s+",
          "value": ""}])

    assert found == {"customer": ["Riss GmbH"]}


def test_a_broken_regex_costs_its_own_row():
    """A rule list is written in a form by a person: a typo must cost a missing
    value, not a step that will not run."""
    found = ops.derive({"customer": ["Acme"]},
                       [{"to": "customer", "op": "replace", "pattern": "("},
                        {"to": "year", "op": "default", "value": "1998"}])

    assert found == {"year": ["1998"]}


def test_an_unknown_op_does_nothing_and_the_graph_says_so():
    assert ops.derive({"a": ["x"]}, [{"to": "b", "op": "invent", "from": "a"}]) \
        == {}
    nodes, edges = _graph([{"to": "year", "op": "invent", "from": "test_date"}])
    assert any("unknown derivation 'invent'" in p
               for p in pipelines.validate(nodes, edges))


def test_deriving_a_field_nothing_declares_is_reported():
    nodes, edges = _graph([{"to": "revision", "op": "copy", "from": "year"}])

    assert any("derives 'revision', which nothing declares" in p
               for p in pipelines.validate(nodes, edges))


# --- through a real step ------------------------------------------------------

def test_the_step_derives_from_whoever_stated_the_source(db):     # noqa: F811
    """The whole reason this moved out of the extraction: the date comes off a
    FILENAME here, no model is involved, and the year follows all the same."""
    conn = db.connect()
    seed_document(conn, doc_id=1, name="Acme_2013-05-02.pdf", pages=1)
    nodes, edges = _graph(
        [{"to": "year", "op": "year", "from": "test_date"}],
        patterns=[{"pattern": r"(?P<test_date>\d{4}-\d{2}-\d{2})",
                   "field": ""}])
    p = pipelines.create(conn, "Ableitung", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}

    runner.run(conn, p, by_id["name"], [1])
    assert runner.run(conn, p, by_id["derive"], [1]) == {1: "out"}
    assert attributes.read(conn, 1, [by_id["derive"]["step_key"]])["year"] \
        == ["2013"]

    runner.run(conn, p, by_id["store"], [1])
    projected = attributes.projected(conn, 1)
    assert projected["year"] == ["2013"]
    assert projected["test_date"] == ["2013-05-02"]
    conn.close()


def test_it_states_only_what_it_derived(db):     # noqa: F811
    """Echoing what it READ back would pin every upstream value under a step
    that computed none of them — and the next edit to the rule that really
    produced one would leave this copy standing."""
    conn = db.connect()
    seed_document(conn, doc_id=1, name="Acme_2013-05-02.pdf", pages=1)
    nodes, edges = _graph(
        [{"to": "year", "op": "year", "from": "test_date"}],
        patterns=[{"pattern": r"(?P<test_date>\d{4}-\d{2}-\d{2})",
                   "field": ""}])
    p = pipelines.create(conn, "Ableitung", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["derive"], [1])

    said = attributes.read(conn, 1, [by_id["derive"]["step_key"]])
    assert set(said) == {"year"}
    conn.close()


def test_it_beats_what_it_derives_from(db):     # noqa: F811
    """It sits downstream, so `work.attribute_steps` puts it first — the same
    rule that lets a lookup refine what a filename rule guessed."""
    conn = db.connect()
    seed_document(conn, doc_id=1, name="Acme_1998.pdf", pages=1)
    nodes, edges = _graph(
        [{"to": "customer", "op": "replace", "pattern": r"\s*GmbH$",
          "value": ""}],
        patterns=[{"pattern": r"^(?P<customer>[A-Za-z]+)_", "field": ""}])
    p = pipelines.create(conn, "Ableitung", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    attributes.put(conn, by_id["name"]["step_key"], 1,
                   {"customer": ["Acme GmbH"]})
    conn.commit()
    runner.run(conn, p, by_id["derive"], [1])

    steps = work.attribute_steps(p, "store")
    assert attributes.read(conn, 1, steps)["customer"] == ["Acme"]
    conn.close()

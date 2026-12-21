"""A plugin can put a value into an EXISTING facet (2026-08-25) — item 4 (b).

Posten 20 gave a plugin a facet of its OWN: declare a field, state it, filter
on it. What it could not do was contribute a value to one of the five facets
the corpus already had. `customer`, `process`, `material_group` and `standard`
were read out of `doc_meta` and `doc_tags` — two tables older than the field
registry that only `llm.extract` could write — so the answer to "which
processes does this corpus know" came from exactly one node kind, whatever
else a deployment had installed.

The four are declared fields without a column now. Every reader takes the same
route as a plugin's field: `file_attributes` keyed by the step that said so,
`store.attributes` deciding which step is live, `file_field_values` holding the
answer, one predicate filtering on it.

What did NOT move, and each for its own reason: `doc_type` is a column the
search ladder filters and sorts on in SQL, and `year` is not a stored value at
all but a COALESCE of the extracted test date over the filename guess — a
precedence expressed in SQL, which is its own piece of work.
"""
from __future__ import annotations



from mpa_corpus import fields
from mpa_corpus import graph as pipelines

#: The MPA's facts as the seeded graph declares them (2026-08-29). They were
#: registrations in `mpa_corpus.fields` — the archive's vocabulary compiled
#: into the engine — and are the extraction step's `fields` parameter now, so
#: "does this corpus have a `process`" is a question about a graph.
SEED = [dict(f) for f in pipelines._SEED_FIELDS]
CATALOG = fields.json({"nodes": [{"node_id": "attributes", "kind": "store.attributes",
                                  "params": {"fields": SEED}}],
                       "edges": []})


# --- the declaration ----------------------------------------------------------

def test_the_five_are_fields_now_and_none_is_hand_written():
    from backend.data.search import lang

    graph = {"nodes": [{"node_id": "attributes", "kind": "store.attributes",
                        "params": {"fields": SEED}}], "edges": []}
    declared = {f.id for f in fields.contributed(graph)}
    assert {"customer", "process", "material_group", "standard",
            "year"} <= declared

    registry = lang.registry(CATALOG)
    for key in ("customer", "process", "material_group", "standard", "year"):
        assert registry[key]["attribute"] == key, key
    # And nothing is hand-written any more (2026-08-29). `doc_type` and `year`
    # stood in a `lang.FIELDS` constant with fourteen German aliases beside
    # them; the first is a built-in because it is a COLUMN, the second is a
    # declaration like the four above it, and the spellings are the `name_de` /
    # `aliases` cells of those declarations.
    assert not hasattr(lang, "FIELDS")
    assert lang.aliases(CATALOG)["verfahren"] == "process"


def test_a_plugins_step_can_state_one(db):
    """The point of the whole item. A contributed step says `process` under
    the same field id the engine's own extraction uses, and the corpus's
    process facet answers with it."""
    from mpa_corpus import graph as pipelines, runner, testing

    conn = db.connect()
    testing.seed_document(conn, doc_id=1, name="MPA_903_4711.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "rule", "kind": "attr.regex",
         "params": {"patterns": [{"pattern": r"(?i)4711", "field": "process",
                                  "value": "Reibruehrschweissen"}]},
         "pos_x": 100, "pos_y": 0},
        # Declared once, by the projection (2026-08-31). A contributed step
        # saying `process` names the same fact the engine's own extraction
        # does — and now says it WITHOUT repeating what `process` is, which is
        # what makes a second way of extracting one fact free.
        {"node_id": "store", "kind": "store.attributes",
         "params": {"fields": SEED}, "pos_x": 200, "pos_y": 0},
    ]
    edges = [{"from_node": "source", "from_port": "out", "to_node": "rule",
              "to_port": "in"},
             {"from_node": "rule", "from_port": "out", "to_node": "store",
              "to_port": "in"}]
    p = pipelines.create(conn, "Contributed", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    runner.run(conn, p, by_id["rule"], [1])
    runner.run(conn, p, by_id["store"], [1])

    from backend.api.routes.search import api_filters
    published = {f["key"]: f for f in api_filters()["fields"]}
    values = {v["value"] for v in published["process"]["values"]}
    assert "Reibruehrschweissen" in values
    conn.close()


# --- the compiled clause ------------------------------------------------------

def test_the_four_compile_to_the_generic_predicate():
    from backend.data.search.lang import compile_ast

    for field, value in (("process", "WIG"), ("material_group", "Stahl"),
                         ("standard", "DIN EN ISO 6892-1")):
        c = compile_ast({"kind": "filter", "field": field, "op": ":",
                         "values": [{"value": value}]}, {"fields": CATALOG})
        assert "file_field_values" in c.sql, field
        assert c.params == [field, value], field

    customer = compile_ast({"kind": "filter", "field": "customer", "op": ":",
                            "values": [{"value": "Muster"}]}, {"fields": CATALOG})
    assert "v.value LIKE ?" in customer.sql
    assert customer.params == ["customer", "%Muster%"]


def test_the_filter_bar_and_the_query_language_agree(db):
    """Two ways into the same answer — the badges post `filters`, the query
    language posts an AST — and they used to compile to two different SQL
    shapes over two different tables. One predicate now, one table."""
    from backend.data.search.lang import compile_ast
    from backend.data.search.shared import _filter_sql

    from backend.data.search.shared import STATE

    bar, _ = _filter_sql({"process": ["WIG"],
                          STATE: {"fields": CATALOG,
                                  "attribute_steps": None}})
    typed = compile_ast({"kind": "filter", "field": "process", "op": ":",
                         "values": [{"value": "WIG"}]},
                        {"fields": CATALOG}).sql
    assert "file_field_values" in bar and "file_field_values" in typed
    assert "doc_tags_active" not in bar

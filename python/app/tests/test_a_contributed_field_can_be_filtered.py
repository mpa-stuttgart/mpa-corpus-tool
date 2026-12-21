"""A field a plugin declared answers a query (2026-08-24).

Until now `plugin.field("author", ...)` was a declaration with nowhere to go.
A step could state the fact, `file_attributes` stored it with its provenance,
the inspector could show it — and nothing could FIND by it. The spec this
architecture is measured against says a pipeline step provides metadata for a
file "as well as stuff used in search (e.g. the year)", and the year was the
only half that worked — because it was a column on `files` that the search
ladder filtered on in SQL. It stopped being one on 2026-08-25 and now takes
exactly the road this test lays: a stated fact, projected, filtered by the one
predicate below.

The missing half is one table and one predicate:

  * `store.attributes` writes the live value of a field that has NO column
    into `file_field_values` — a row where a built-in gets a column, same
    writer, same "silence clears" rule.
  * the query compiler grows ONE generic predicate over that table, so a
    contributed field needs no case of its own anywhere.

What is deliberately NOT here: a filter BADGE. The bar's six badges are a
fixed `FilterState` shape; the query language is where a field that nobody
knew about at build time can be used.
"""
from __future__ import annotations

import pytest

from mpa_corpus import fields, graph as pipelines, runner
from mpa_corpus.testing import seed_document as _doc
from backend.data.search import lang

AUTHOR = "docx/author"
SHEETS = "docx/sheet"
REVISION = "docx/revision"


@pytest.fixture()
def declared():
    """Three fields as a plugin would declare them — a free-text one, a
    multi-valued one and an integer, which are the three shapes the generic
    predicate has to tell apart."""
    added = {
        AUTHOR: fields.Field(AUTHOR, type="string", plugin="docx@1",
                             name={"de": "Verfasser", "en-US": "Author"}),
        SHEETS: fields.Field(SHEETS, type="multi", facet=True, plugin="docx@1",
                             name={"de": "Blatt", "en-US": "Sheet"}),
        REVISION: fields.Field(REVISION, type="int", plugin="docx@1",
                               name={"de": "Revision", "en-US": "Revision"}),
    }
    for f in added.values():
        fields.register(f)
    try:
        yield added
    finally:
        for key in added:
            fields.FIELDS.pop(key, None)


# --- The registry ------------------------------------------------------------

def test_the_query_language_learns_a_declared_field(declared):
    """No code was changed to teach it — the compiler reads the catalogue."""
    registry = lang.registry()
    assert registry["docx.author"]["attribute"] == AUTHOR
    assert registry["docx.sheet"]["multi"] is True
    assert registry["docx.revision"]["ops"] == {":", ":>", ":>=", ":<", ":<=", ".."}


def test_the_slash_becomes_a_dot_and_nothing_else(declared):
    """The namespace is what stops two plugins claiming the same fact, so it
    has to survive into the query — and a slash is where the grammar starts a
    regular expression. The dot is a character the field head already takes."""
    assert fields.query_name(AUTHOR) == "docx.author"
    assert lang.resolve_key("DOCX.Author") == "docx.author"


def test_a_plugin_cannot_shadow_a_built_in_filter():
    """If a manifest could take a built-in key, the answer would depend on
    which of two registries was asked.

    Refused at the DOOR since 2026-08-29, and that is the move: it used to be
    caught downstream, by the query registry dropping the colliding key, which
    left a rogue `doc_type` sitting in the catalogue for the projection, the
    inspector and the facet endpoint to find. A plugin's field carries the
    namespace the host prefixes; a declaration without one is not a field."""
    with pytest.raises(ValueError, match="namespace"):
        fields.register(fields.Field("doc_type", type="int", plugin="rogue@1"))
    entry = lang.registry()["doc_type"]
    assert entry["type"] == "enum" and entry["ops"] == {":"}


# --- The predicate -----------------------------------------------------------

def _compiled(field: str, op: str, *values: str):
    node = {"kind": "filter", "field": field, "op": op,
            "values": [{"value": v} for v in values]}
    return lang.compile_ast(node)


def test_a_negated_clause_is_a_hard_gate(declared):
    """An EXISTS is true or false and never NULL, so `NOT (...)` means what a
    user reads into it — everything else, the files WITHOUT the field
    included. That is the property the built-in predicates go out of their way
    to preserve, and it comes for free here."""
    c = lang.compile_ast(
        {"kind": "not", "child": {"kind": "filter", "field": "docx.author",
                                  "op": ":", "values": [{"value": "Wagner"}]}})
    assert c.sql.startswith(" AND NOT (EXISTS (")
    assert c.params == [AUTHOR, "%Wagner%"]


def test_an_integer_field_compares(declared):
    """On `num` — the value on its number line, written beside the text by the
    projection. It was a `CAST` over the text, which is the same arithmetic
    with no index behind it."""
    c = _compiled("docx.revision", ":>=", "3")
    assert "v.num >= ?" in c.sql
    assert c.params == [REVISION, 3]


def test_a_free_text_field_matches_a_substring(declared):
    """Like `customer`, the one built-in of that shape: an exact match on a
    name somebody typed into a document would find almost nothing."""
    c = _compiled("docx.author", ":", "Wagner")
    assert "v.value LIKE ?" in c.sql
    assert c.params == [AUTHOR, "%Wagner%"]


def test_an_undeclared_field_is_still_refused():
    with pytest.raises(lang.QueryError):
        lang.resolve_key("docx.author")


# --- End to end --------------------------------------------------------------

def _chain(conn):
    """source -> attr.regex -> store.attributes. The regex node stands in for
    a plugin's extraction step: what matters is that the value arrives in
    `file_attributes` under a declared key, not who put it there."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "name", "kind": "attr.regex",
         "params": {"patterns": [
             {"pattern": r"^(?P<x>[A-Za-z]+)_", "field": AUTHOR,
              "value": "{x}"},
             {"pattern": r"_r(?P<x>\d+)", "field": REVISION,
              "value": "{x}"},
             {"pattern": r"(?i)draft", "field": SHEETS, "value": "Entwurf"},
         ]},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "store", "kind": "store.attributes", "params": {},
         "pos_x": 200, "pos_y": 0},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "name",
         "to_port": "in"},
        {"from_node": "name", "from_port": "out", "to_node": "store",
         "to_port": "in"},
    ]
    p = pipelines.create(conn, "Docx", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _run(conn, declared_fields):
    _doc(conn, doc_id=1, name="Wagner_Draft_r7.docx")
    p, by_id = _chain(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["store"], [1])
    return p, by_id


def test_the_projection_writes_a_row_where_a_built_in_gets_a_column(db, declared):
    conn = db.connect()
    _run(conn, declared)
    rows = {r["field"]: r["value"] for r in conn.execute(
        "SELECT field, value FROM file_field_values WHERE file_id = 1")}
    assert rows == {AUTHOR: "Wagner", REVISION: "7", SHEETS: "Entwurf"}
    conn.close()


def test_the_compiled_clause_finds_the_file(db, declared):
    """The whole point, in one assertion: a fact only a plugin could know,
    stated by a step, projected by the host, found by a query nobody wrote a
    case for."""
    conn = db.connect()
    _run(conn, declared)
    for field, op, value in (("docx.author", ":", "wagner"),
                             ("docx.revision", ":>", "5"),
                             ("docx.sheet", ":", "Entwurf")):
        c = _compiled(field, op, value)
        found = conn.execute(
            f"SELECT d.id FROM files d WHERE 1=1{c.sql}", c.params).fetchall()
        assert [r["id"] for r in found] == [1], field
    # And the other way round, which is the NULL-safety promise.
    c = _compiled("docx.revision", ":<", "5")
    assert conn.execute(f"SELECT d.id FROM files d WHERE 1=1{c.sql}",
                        c.params).fetchall() == []
    conn.close()


def test_silence_clears_a_projected_value(db, declared):
    """Same rule the columns follow: the projection is a statement about what
    is known NOW. A value no live step produces any more is exactly the kind
    of thing that then gets filtered on and believed."""
    conn = db.connect()
    p, by_id = _run(conn, declared)
    conn.execute("DELETE FROM file_attributes WHERE key = ?", (AUTHOR,))
    conn.commit()
    runner.run(conn, p, by_id["store"], [1])
    left = {r["field"] for r in conn.execute(
        "SELECT field FROM file_field_values WHERE file_id = 1")}
    assert AUTHOR not in left and REVISION in left
    conn.close()


def test_the_projection_owes_work_while_a_value_is_stale(db, declared):
    """The scheduler derives pending work from a comparison, and for a
    contributed field that comparison is a set difference — a column can be
    compared with `!=`, a multi-valued row set cannot."""
    from mpa_corpus import work

    conn = db.connect()
    p, by_id = _run(conn, declared)
    assert work.progress(conn, p, by_id["store"], active=True)["pending"] == 0
    conn.execute("UPDATE file_field_values SET value = 'Meier'"
                 " WHERE field = ?", (AUTHOR,))
    conn.commit()
    assert work.progress(conn, p, by_id["store"], active=True)["pending"] == 1
    conn.close()


def test_the_endpoint_publishes_what_the_compiler_accepts(db, declared):
    """The client's static registry cannot contain a field declared at
    runtime, so it is extended from `/api/filters`. Anything published there
    that the compiler would refuse is worse than nothing.

    One shape for every field since 2026-08-29 — the endpoint answered six
    named keys of the MPA's own (`doc_types`, `process`, `material_groups`,
    `standards`, the two year bounds) beside a `fields` list for whatever a
    plugin had added, which made the built-in half of the filter bar something
    the endpoint asserted rather than reported.
    """
    from backend.api.routes.search import api_filters

    conn = db.connect()
    _run(conn, declared)
    conn.close()
    published = {f["key"]: f for f in api_filters()["fields"]}
    assert {"docx.author", "docx.revision", "docx.sheet"} <= set(published)
    # `doc_type` is here, and it is the only built-in that is: it is declared a
    # FACET, while `mpa_no`, `title_guess`, `order_no` and `project` are the
    # columns the document list sorts and displays by. Offering four more
    # filter keys because the columns happen to exist would be inventing
    # surface nobody asked for.
    assert "doc_type" in published
    assert {"mpa_no", "title_guess", "order_no", "project"}.isdisjoint(published)
    # And NOT the MPA's ten. They are the seeded pipeline's declaration
    # (`graph._SEED_FIELDS`), and this corpus's graph is a `attr.regex` chain
    # that declares none — which is the whole change: what can be filtered on
    # is what the steps that made the data said they can read.
    assert {"customer", "process", "material_group", "standard",
            "year"}.isdisjoint(published)
    assert published["docx.author"]["name"]["de"] == "Verfasser"
    assert published["docx.sheet"]["values"] == [
        {"value": "Entwurf", "label": None, "icon": None, "docs": 1}]
    # A range is a property of an `int` field, so a facet gets its bounds
    # whatever it is called. `docx.revision` is not one, so it has none.
    assert "min" not in published["docx.revision"]
    for key in published:
        assert lang.resolve_key(key, api_filters()["fields"]) == key


def test_the_table_exists_in_all_three_places():
    """A table has three maintenance points and the third is easy to forget:
    what the PACKAGE brings a host that builds its own database. A contributed
    field would then be declared, stated, and silently unstorable on exactly
    the deployments a plugin is written for."""
    import pathlib

    from backend.data.store import db_postgres, db_sqlite
    import mpa_corpus

    shipped = (pathlib.Path(mpa_corpus.__file__).parent
               / "store" / "schema_sqlite.sql").read_text(encoding="utf-8")
    for source in (db_sqlite.SCHEMA, db_postgres.PG_SCHEMA, shipped):
        assert "CREATE TABLE IF NOT EXISTS file_field_values" in source
        assert "idx_file_field_values" in source

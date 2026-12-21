"""What a list can be sorted by is what the data set states it knows.

Two of the four sort keys were the MPA's own facts under names of their own:
`date` meant `year` and `type` meant `doc_type`, spelled into the search ladder
as `CAST(… AS INTEGER)` and `d.doc_type`. So a department indexing contracts
got a "Datum" sorting by a year nothing states, no way to sort by its own
revision, and — because the cast sat around a correlated subselect — no index
either way.

A sort key is now the host's own two (`name`, `length`) plus one per SORTABLE
declared field, and a comparable field sorts on the NUMBER written beside its
text (`file_field_values.num`). This module holds the four claims that follow.
"""
from __future__ import annotations

from mpa_corpus import attributes, fields, graph as pipelines, tree
from backend.data.search import shared


def _state(*declared: dict) -> dict:
    """A filter dict scoped to a data state that declares these fields."""
    catalog = fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": list(declared)}}],
        "edges": []})
    return {shared.STATE: {"fields": catalog, "attributes": [""],
                           "text": None}}


def _seed_catalog() -> list[dict]:
    return fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [dict(f)
                                         for f in pipelines._SEED_FIELDS]}}],
        "edges": []})


# --- What is offered ---------------------------------------------------------

def test_the_orders_are_the_host_s_two_and_the_sortable_fields():
    """`text` is prose and `multi` is a set: a report whose summary starts with
    "Abnahme" is not the first report, and a set has no first element that
    means anything. Everything else has one value with one place in an order,
    which is the whole requirement — no `sortable` cell beside `facet`."""
    catalog = fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [{"id": f"f_{kind}", "type": kind}
                                         for kind in fields.FIELD_TYPES]}}],
        "edges": []})
    orders = shared.list_orders(catalog)

    assert orders[:2] == shared.HOST_ORDERS
    for kind in ("string", "int", "date", "enum"):
        assert f"field:f_{kind}" in orders, kind
    for kind in ("text", "multi"):
        assert f"field:f_{kind}" not in orders, kind


def test_a_sortable_field_needs_no_facet():
    """Sorting and filtering are different questions, and `mpa_no` is the
    clearest case: nobody wants a badge for a report number and everybody wants
    the list in its order. It is a column nobody declared a facet, so
    `/api/filters` leaves it out of the FIELDS — and offers it as an order."""
    orders = shared.list_orders(_seed_catalog())

    assert "field:mpa_no" in orders
    assert "field:doc_type" in orders


def test_the_default_is_the_state_s_first_date_and_a_corpus_without_one_lists_by_name():
    """"Newest first" is only sayable where something states a date. It was the
    constant `date`, meaning the year — so a corpus that dates nothing was
    sorted by a field nobody fills, silently."""
    assert shared.default_list_order(_seed_catalog()) == "field:test_date"

    only_words = fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [{"id": "mandant", "type": "string"}]}}],
        "edges": []})
    assert shared.default_list_order(only_words) == "name"


def test_an_order_this_state_cannot_answer_falls_back_to_the_name():
    """A saved link and a pagination cursor outlive the graph they were made
    under. The route validates first; what reaches the SQL anyway is stale, not
    wrong, and a list in name order is an answer where a 500 is not."""
    sql = shared.doc_order_sql("field:revision",
                               filters=_state({"id": "jahr", "type": "int"}))

    assert sql == f"{shared.NAME_SQL} ASC"


# --- What it sorts on --------------------------------------------------------

def test_a_comparable_field_sorts_on_the_number_and_a_word_on_the_text():
    """The whole reason `num` exists: text orders "100" before "99", and a
    `CAST` around it gets the arithmetic right and an index never."""
    state = _state({"id": "jahr", "type": "int"},
                   {"id": "kunde", "type": "string"})

    number = shared.doc_order_sql("field:jahr", filters=state)
    word = shared.doc_order_sql("field:kunde", filters=state)

    assert "v.num" in number and "v.value" not in number
    assert "v.value" in word and "v.num" not in word
    # Highest first for a number, A to Z for a word — what a reader means by
    # sorting on each. The name breaks the tie in both, so two reports of one
    # year keep a stable order between pages.
    assert "DESC" in number and "ASC" in word
    assert number.endswith(shared.NAME_SQL)


def test_the_unstated_reports_are_at_the_bottom():
    """Whichever direction it runs in. A NULL sorts first on both backends
    without this, which puts every report nobody has read yet above every
    report somebody has."""
    sql = shared.doc_order_sql("field:jahr",
                               filters=_state({"id": "jahr", "type": "int"}))

    assert sql.startswith("((SELECT v.num")
    assert "IS NULL)," in sql


# --- What is stored ----------------------------------------------------------

def test_the_projection_writes_the_number_beside_the_text(db):
    """An int is itself, a date is YYYYMMDD zero-filled to the right, and a
    field with no number line stores NULL. Zero-filled to the RIGHT because a
    partially known date means the earliest thing it could be — filling to the
    left would put every bare year after every full date of it."""
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben")
    file_id = tree.add_file(conn, project_id, "Bericht.pdf", "application/pdf",
                            tree.BUILTIN_STORAGE, "Vorhaben/Bericht.pdf")
    catalog = fields.catalog({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [{"id": "jahr", "type": "int"},
                                         {"id": "datum", "type": "date"},
                                         {"id": "kunde", "type": "string"}]}}],
        "edges": []})

    attributes.project(conn, file_id,
                       {"jahr": ["1998"], "datum": ["2024-06"],
                        "kunde": ["Muster GmbH"]}, "", catalog)
    stored = {field: num for field, _value, num, _ordinal
              in attributes.projected_rows(conn, file_id)}
    conn.close()

    assert stored == {"jahr": 1998.0, "datum": 20240600.0, "kunde": None}


def test_a_row_that_only_lacks_its_number_is_rewritten(db):
    """The projection rewrites when what it holds differs from what it wants,
    and it compares ROWS — numbers included. Compared as text, every row
    written before the column existed reads as unchanged, and the step that is
    supposed to fill it never would."""
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben")
    file_id = tree.add_file(conn, project_id, "Bericht.pdf", "application/pdf",
                            tree.BUILTIN_STORAGE, "Vorhaben/Bericht.pdf")
    catalog = {"jahr": fields.Field("jahr", type="int")}

    attributes.project(conn, file_id, {"jahr": ["1998"]}, "", None)
    before = attributes.projected_rows(conn, file_id)
    wanted = list(attributes.rows({"jahr": ["1998"]}, catalog))
    assert before != wanted                       # the same text, no number

    attributes.project(conn, file_id, {"jahr": ["1998"]}, "", catalog)
    after = attributes.projected_rows(conn, file_id)
    conn.close()

    assert after == wanted

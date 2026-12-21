"""What a hit row says about a report is the data set's declaration.

Five facts of this archive's, picked by name in eight SELECTs (`d.mpa_no`,
`d.doc_type`, `d.project`, a year, a client), a document-level snippet that
fell back through `test_object`, `summary`, `title_guess`, and a leading glyph
chosen from seven German document types written into the browser. A department
that files contracts got a result list saying nothing about its reports, a
citation with four empty slots and the generic page icon on every row — in the
one place a person decides whether a find is worth opening.

Three roles now (`mpa_corpus.fields`, `display`): `title` is what a report is
CALLED where its file name is not it, `line` is a short fact that IDENTIFIES
it, `summary` is the sentence that DESCRIBES it. How they are rendered stays
each surface's own.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, fields, graph as pipelines, projection, tree
from backend.data.search import shared


def _state(*declared: dict) -> dict:
    catalog = fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": list(declared)}}],
        "edges": []})
    return {shared.STATE: {"fields": catalog, "attributes": None, "text": None}}


def _seed_state() -> dict:
    catalog = fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [dict(f)
                                         for f in pipelines._SEED_FIELDS]}}],
        "edges": []})
    return {shared.STATE: {"fields": catalog, "attributes": None, "text": None}}


def _report(conn, name: str, facts: dict[str, list[str]]) -> int:
    project_id = tree.create_project(conn, name)
    file_id = tree.add_file(conn, project_id, name, "application/pdf",
                            tree.BUILTIN_STORAGE, f"{name}/{name}",
                            filename=name)
    projection.put_item_text(conn, content.PAGE, file_id, file_id,
                             "Zugversuch an S355", ordinal=0,
                             locator={"page_no": 1}, file_version=1)
    from mpa_corpus import attributes
    attributes.project(conn, file_id, facts, "",
                       fields.catalog({"nodes": [], "edges": []}))
    conn.commit()
    return file_id


# --- What is declared ---------------------------------------------------------

def test_the_three_roles_are_what_a_row_asks():
    """What is it called, what identifies it, what does it say. A field with no
    role is filtered on and not shown, which is the normal case."""
    catalog = _seed_state()[shared.STATE]["fields"]

    assert [f.id for f in fields.shown(catalog, "title")] == ["project"]
    assert [f.id for f in fields.shown(catalog, "line")] == [
        "mpa_no", "doc_type", "customer", "year"]
    assert [f.id for f in fields.shown(catalog, "summary")] == [
        "test_object", "summary"]


def test_a_corpus_that_declares_nothing_shows_a_name_and_a_place():
    """And no SQL at all for the facts. A row that carries none is the whole
    truth about a corpus nobody has told anything — it was five columns of this
    archive's, selected whatever the deployment was."""
    empty = _state()
    empty[shared.STATE]["fields"] = []

    assert shared.facts_sql(empty) == ""
    assert shared.summary_sql(empty) == "''"


def test_an_unknown_role_is_ignored_rather_than_raised_on():
    """A `fields` row is written in a form by a person. A cell nobody knows
    costs a missing declaration, not a graph that will not load — the same
    leniency `type` gets."""
    [f] = fields.from_rows([{"id": "revision", "display": "banner"}])

    assert f.display == ""


def test_a_declaration_can_take_a_built_in_off_the_row():
    """A built-in cannot be REMOVED — the column is written either way — but
    what a row shows is a deployment's decision, and saying nothing means
    nothing is shown. `catalog` reads the declaration's `display` and not the
    built-in's, which is what makes turning one off sayable at all."""
    catalog = fields.catalog({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [{"id": "mpa_no", "name_de": "Akte"}]}}],
        "edges": []})

    assert catalog["mpa_no"].column == "mpa_no"
    assert catalog["mpa_no"].name["de"] == "Akte"
    assert catalog["mpa_no"].display == ""


# --- What reaches a row -------------------------------------------------------

def test_a_hit_carries_the_declared_facts_labelled_and_in_order(db):
    """Labelled ON THE SERVER, because the name is part of the declaration and
    a browser that looked one up would need the catalogue to draw a list."""
    conn = db.connect()
    state = shared.with_state(conn, _seed_state(), _seed_state()[shared.STATE])
    _report(conn, "Bericht.pdf",
            {"mpa_no": ["881234"], "customer": ["Muster GmbH"],
             "year": ["2013"], "project": ["Vorhaben Riss"]})

    rows = conn.execute(
        f"SELECT {shared.NAME_SQL} AS filename{shared.facts_sql(state)}"
        f" FROM files d").fetchall()
    hit = shared.as_hit(rows[0], state)
    conn.close()

    assert [(f["id"], f["value"]) for f in hit["facts"]] == [
        ("mpa_no", "881234"), ("customer", "Muster GmbH"), ("year", "2013")]
    assert [f["value"] for f in hit["titles"]] == ["Vorhaben Riss"]
    # The name per locale rides along, so nothing downstream looks one up.
    assert hit["facts"][0]["name"]["de"] == "Nummer"
    # And the raw column is GONE from the row: a top-level `mpa_no` beside the
    # list is the invitation this change exists to remove.
    assert "mpa_no" not in hit


def test_the_document_snippet_is_the_first_summary_field_that_has_one(db):
    """In declaration order. It was `COALESCE(test_object, summary,
    title_guess)` — three of this archive's fields, and the last of them the
    file's own name with the number cut off, which repeated the line above it.
    """
    conn = db.connect()
    state = shared.with_state(conn, _seed_state(), _seed_state()[shared.STATE])
    _report(conn, "Bericht.pdf", {"summary": ["Drei Saetze ueber den Riss."]})

    row = conn.execute(
        f"SELECT {shared.summary_sql(state)} AS snippet FROM files d").fetchone()
    conn.close()

    assert row["snippet"] == "Drei Saetze ueber den Riss."


def test_the_words_a_title_search_reads_are_the_columns_and_the_name(db):
    """`titel:` searched `title_guess || project || filename || mpa_no` — four
    of the five columns, chosen by hand, in two places that had to agree. It is
    the name plus every column now, which names none of them and stays cheap:
    a column is on the row, a stated fact is a subselect per field inside a
    LIKE over the corpus."""
    sql = shared.name_text_sql()

    for column in fields.columns().values():
        assert f"d.{column}" in sql, column
    assert shared.NAME_SQL in sql


# --- What the model is told the file already is -------------------------------

def test_the_prompt_says_what_is_known_under_the_id_the_model_answers_with():
    """It was `" (Dokumenttyp laut Dateiname: …)"` — one built-in column, with
    what that column MEANS in this archive written into the sentence around it.
    So a deployment whose filename rule reads a case number got no hint, and
    one that renamed the field got the old word.

    It said them under their declared NAMES for two days, which was the same
    mistake one step along: a name belongs to the declaration, the declaration
    sits on the projection downstream of the extraction, and nothing that
    renders into a prompt may read a node whose edits cannot re-key it
    (`fields.Ask`). Ids — which is also what the model answers with, so the
    hint speaks the vocabulary of the question."""
    from mpa_corpus.executors import metadata

    doc = {"doc_type": "Bericht", "mpa_no": "881234", "title_guess": ""}
    known = ["mpa_no", "doc_type", "title_guess"]

    assert metadata.known_hint(doc, known) == (
        " (bereits bekannt — mpa_no: 881234, doc_type: Bericht)")
    assert metadata.known_hint({"doc_type": None}, known) == ""


def test_the_inspectors_prompt_preview_fills_the_slots_the_executor_fills():
    """A preview must never be a second implementation. This one rendered
    `{material_groups}` and `{processes}` — placeholders the prompt has not had
    since the fields became a declaration — so it raised where the step it
    previews runs fine."""
    import inspect

    from backend.api.routes import pipelines as route
    from mpa_corpus import nodes as node_types

    source = inspect.getsource(route._extract_input)
    slots = node_types.get("llm.extract").params["prompt"].placeholders
    for slot in slots:
        assert f"{slot}=" in source, slot

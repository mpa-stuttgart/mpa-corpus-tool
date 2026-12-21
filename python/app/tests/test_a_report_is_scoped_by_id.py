"""Scoping a search to ONE report, and what a name could not do.

The file-scoped tools take a name, because that is how a person asks and how a
model writes. Until 2026-08-25 the name is what travelled onward: the search
ladder filtered `d.filename = ?` in SQL, on two dialects, so the scope was as
good as the name — and a name in a tree of projects is not an identity. Two
projects may each hold a `Bericht.pdf`, and a file a plugin put in the tree has
no `filename` at all, only a `name`.

The name is resolved once, in the tool, and what travels is `file_id`. Which is
also what `/api/doc` answers to now, so the browser stops looking a name up
before it can open a report.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, projection, tree
from backend.services.agentgraph import sources
from backend.services.agentgraph.tools import tool_docinfo, tool_search_document


CONFIG = {"meta_step": "meta01", "retrieval": "bm25", "picture_sources": ()}


def _report(conn, project: str, name: str, text: str, item_id: int,
            filename: str | None = None) -> int:
    """A one-part report in a project of its own. `filename` NULL is the file a
    plugin placed: the tree knows its `name` and nothing filled the column the
    bulk import fills."""
    project_id = tree.create_project(conn, project)
    file_id = tree.add_file(conn, project_id, name, "application/pdf",
                            tree.BUILTIN_STORAGE, f"{project}/{name}",
                            filename=filename)
    projection.put_item_text(conn, content.PAGE, item_id, file_id, text,
                             ordinal=0, locator={"page_no": 1}, file_version=1)
    conn.commit()
    return file_id


def test_one_report_is_searched_and_the_other_is_not(db):
    """The scope is an id, so it is one file. The ladder filtered
    `d.filename = ?`, which two projects holding a `Bericht.pdf` both answer
    to — a search "in this report" then answered out of somebody else's."""
    conn = db.connect()
    wanted = _report(conn, "Vorhaben A", "Bericht.pdf", "Zugversuch an S355", 1,
                     filename="Bericht.pdf")
    _report(conn, "Vorhaben B", "Anderer.pdf", "Zugversuch an Aluminium", 2,
            filename="Anderer.pdf")

    reg = sources.new()
    _text, count, rows = tool_search_document(
        conn, reg, {"file": "Bericht.pdf", "query": "Zugversuch"}, None,
        "de", CONFIG)
    conn.close()

    assert count == 1
    assert rows[0]["file_id"] == wanted


def test_two_reports_of_one_name_are_said_to_be_two(db):
    """What a name cannot do, said out loud. Searching both is wrong, and
    "no hits" would be a true-sounding sentence about a report full of them —
    so the tool says which of the two problems this is, and the model can
    disambiguate: it has the project and the MPA number."""
    conn = db.connect()
    _report(conn, "Vorhaben A", "Bericht.pdf", "Zugversuch an S355", 1,
            filename="Bericht.pdf")
    _report(conn, "Vorhaben B", "Bericht.pdf", "Zugversuch an Aluminium", 2,
            filename="Bericht.pdf")

    reg = sources.new()
    text, count, _rows = tool_search_document(
        conn, reg, {"file": "Bericht.pdf", "query": "Zugversuch"}, None,
        "de", CONFIG)
    conn.close()

    assert count == 0
    assert "Vorhaben" in text and "Bericht.pdf" in text


def test_a_file_a_plugin_placed_can_be_scoped_to(db):
    """It has no `filename`, so `d.filename = ?` matched nothing and the answer
    was "no hits in that report" — a true-sounding sentence about a report full
    of them."""
    conn = db.connect()
    _report(conn, "Vorhaben A", "messreihe.pdf", "Kerbschlagarbeit 63 J", 1)

    reg = sources.new()
    text, count, _rows = tool_search_document(
        conn, reg, {"file": "messreihe.pdf", "query": "Kerbschlagarbeit"},
        None, "de", CONFIG)
    conn.close()

    assert count == 1, text


def test_a_report_nobody_has_is_no_corpus_wide_search(db):
    """The scope has to fail CLOSED. An unresolvable name used to be passed on
    as a filter nothing matched; passing on nothing at all would search
    everything and answer confidently out of the wrong reports."""
    conn = db.connect()
    _report(conn, "Vorhaben A", "Bericht.pdf", "Zugversuch an S355", 1,
            filename="Bericht.pdf")

    reg = sources.new()
    _text, count, _rows = tool_search_document(
        conn, reg, {"file": "gibtsnicht.pdf", "query": "Zugversuch"}, None,
        "de", CONFIG)
    conn.close()

    assert count == 0


def test_a_document_level_citation_carries_the_files_id(db):
    """`document_info` is the one citation with no item and no locator, so its
    address IS the file. It registered without one, which left the browser to
    look the name up again before it could open the report — the lookup that
    cannot be made reliable in a tree."""
    conn = db.connect()
    file_id = _report(conn, "Vorhaben A", "Bericht.pdf", "Zugversuch", 1,
                      filename="Bericht.pdf")

    reg = sources.new()
    _text, count, rows = tool_docinfo(
        conn, reg, {"file": "Bericht.pdf"}, "de", CONFIG)
    conn.close()

    assert count == 1
    assert reg["info"]["1"]["file_id"] == file_id
    assert rows[0]["file_id"] == file_id
    # And no place: the metadata is not tied to one part of the report.
    assert reg["info"]["1"]["place"] is None


def test_the_document_route_answers_to_an_id_and_to_either_name(db):
    """`/api/doc` is where a name and an id meet. It matched `filename` only,
    so a file a plugin placed was a 404 there as well."""
    from backend.api.routes.search import api_doc

    conn = db.connect()
    plugin_file = _report(conn, "Vorhaben A", "messreihe.pdf", "Text", 1)
    imported = _report(conn, "Vorhaben B", "Bericht.pdf", "Text", 2,
                       filename="Bericht.pdf")
    conn.close()

    assert api_doc(file_id=plugin_file)["id"] == plugin_file
    assert api_doc(file="messreihe.pdf")["id"] == plugin_file
    assert api_doc(file="Bericht.pdf")["id"] == imported
    # The tree's name stands in where the import column is empty: everything
    # downstream shows this as the report's name.
    assert api_doc(file_id=plugin_file)["filename"] == "messreihe.pdf"


def test_the_route_needs_something_to_look_up(db):
    """Neither given is a caller bug, not "the first file in the corpus"."""
    from fastapi import HTTPException
    from backend.api.routes.search import api_doc

    with pytest.raises(HTTPException):
        api_doc()


def test_a_file_nothing_has_divided_yet_can_still_be_asked_about(db):
    """The ordinary state of a freshly imported report, and it used to raise.

    The import registers a file and reads nothing (2026-08-24), so `parts` and
    `part_type` are NULL until whoever claims the type has divided it.
    `content.unit(None)` called `.rsplit` on the NULL — and it raised inside a
    TOOL, which takes down the whole agent turn rather than the one question
    that was asked. The same shape of failure `filename` had in
    `_resolve_file`.
    """
    from mpa_corpus import content

    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    tree.add_file(conn, project_id, "frisch.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "A/frisch.pdf", filename="frisch.pdf")
    conn.commit()

    reg = sources.new()
    text, count, _rows = tool_docinfo(
        conn, reg, {"file": "frisch.pdf"}, "de", CONFIG)
    conn.close()

    assert count == 1
    assert "frisch.pdf" in text
    # And nothing is claimed about its size: "None Seiten" is worse than
    # saying nothing.
    assert "None" not in text
    assert content.unit(None) == ""


def test_a_file_a_plugin_placed_is_not_nameless_in_the_ladder(db):
    """The other half of the same NULL, and it is three shortfalls at once.

    `d.filename` is what a report imported through the bulk path arrived
    under; a file a plugin put in the tree has only `name`. The ladder selected
    the first, so such a file came back with no name at all, could not be found
    by a filename match, and bunched at one end of every name sort. All three
    read as "the corpus does not have it".

    `shared.NAME_SQL` is the one expression, on both dialects.
    """
    from backend.data.search import list_documents, search_pages_ladder

    conn = db.connect()
    _report(conn, "Vorhaben A", "messreihe.pdf", "Kerbschlagarbeit 63 J", 1)

    rows, _total = list_documents(conn, None, limit=10)
    assert [r["filename"] for r in rows] == ["messreihe.pdf"]

    # And found by that name, which is the search a person does first.
    hits, _hints, _trace, _q = search_pages_ladder(conn, "messreihe", limit=10)
    conn.close()
    assert any(h["filename"] == "messreihe.pdf" for h in hits), hits


def _report_in_folder(conn, project: str, folder: str, name: str, text: str,
                      item_id: int) -> int:
    """A report one folder down, as a mirrored share or an upload into a
    folder puts it: its path in the project is `folder/name`."""
    project_id = tree.create_project(conn, project)
    folder_id = tree.add_folder(conn, project_id, folder)
    file_id = tree.add_file(conn, project_id, name, "application/pdf",
                            tree.BUILTIN_STORAGE, f"{project}/{folder}/{name}",
                            parent_id=folder_id)
    projection.put_item_text(conn, content.PAGE, item_id, file_id, text,
                             ordinal=0, locator={"page_no": 1}, file_version=1)
    conn.commit()
    return file_id


@pytest.mark.parametrize("asked", [
    "Scans/Merkblatt_Scan.pdf",            # the path, as the projects page shows it
    "scans/merkblatt_scan",                # without extension, other case
    "Arbeitsschutz/Scans/Merkblatt_Scan.pdf",   # the project's name in front
])
def test_a_file_named_by_its_path_is_found(db, asked):
    """How a person names a file in a tree is its path. "Scans/X.pdf" was no
    name of anything, so the agent said the scan did not exist and read the
    copy with a text layer instead (2026-10-06)."""
    conn = db.connect()
    wanted = _report_in_folder(conn, "Arbeitsschutz", "Scans",
                               "Merkblatt_Scan.pdf", "Schweißrauche absaugen", 1)

    reg = sources.new()
    _text, count, rows = tool_search_document(
        conn, reg, {"file": asked, "query": "Schweißrauche"}, None, "de", CONFIG)
    info, info_count, _ = tool_docinfo(conn, sources.new(), {"file": asked},
                                       "de", CONFIG)
    conn.close()

    assert count == 1 and rows[0]["file_id"] == wanted
    assert info_count == 1, info


def test_a_path_tells_two_reports_of_one_name_apart(db):
    """Two projects, one leaf name, two folders: the leaf is ambiguous, the
    path is not."""
    conn = db.connect()
    wanted = _report_in_folder(conn, "Vorhaben A", "Scans", "Bericht.pdf",
                               "Zugversuch an S355", 1)
    _report_in_folder(conn, "Vorhaben B", "Altbestand", "Bericht.pdf",
                      "Zugversuch an Aluminium", 2)

    reg = sources.new()
    _text, count, rows = tool_search_document(
        conn, reg, {"file": "Scans/Bericht.pdf", "query": "Zugversuch"}, None,
        "de", CONFIG)
    text, info_count, _ = tool_docinfo(conn, sources.new(),
                                       {"file": "Bericht.pdf"}, "de", CONFIG)
    conn.close()

    assert count == 1 and rows[0]["file_id"] == wanted
    assert info_count == 0 and "Bericht.pdf" in text, \
        "the bare leaf names two reports, and document_info says so"


def test_the_project_in_front_tells_two_reports_apart(db):
    """Two projects, one report at the same place in each: only the project
    tells them apart, so a name may carry it — and the refusal of the bare
    name lists exactly those names to choose from. It sent the model off to
    "name the project or the MPA number", which no tool takes, and the report
    was unreachable (2026-10-06)."""
    from backend.services.agentgraph.tools import (tool_find_figures,
                                                   tool_page,
                                                   tool_request_analysis)

    conn = db.connect()
    _report(conn, "Vorhaben A", "Bericht.pdf", "Zugversuch an S355", 1)
    wanted = _report(conn, "Vorhaben B", "Bericht.pdf",
                     "Zugversuch an Aluminium", 2)

    reg = sources.new()
    _text, count, rows = tool_search_document(
        conn, reg, {"file": "Vorhaben B/Bericht.pdf", "query": "Zugversuch"},
        None, "de", CONFIG)
    assert count == 1 and rows[0]["file_id"] == wanted

    refusals = [
        tool_search_document(conn, sources.new(),
                             {"file": "Bericht.pdf", "query": "Zugversuch"},
                             None, "de", CONFIG),
        tool_page(conn, sources.new(), {"file": "Bericht.pdf", "page": 1}, "de",
                  CONFIG),
        tool_docinfo(conn, sources.new(), {"file": "Bericht.pdf"}, "de", CONFIG),
        # A figure search scoped to an ambiguous report is not a search of
        # the whole corpus in its place.
        tool_find_figures(conn, sources.new(),
                          {"file": "Bericht.pdf", "query": "Zugprobe"}, None,
                          "de", CONFIG),
        tool_request_analysis(conn, {}, {"what": "figures", "file": "Bericht.pdf"},
                              "de", CONFIG),
    ]
    conn.close()
    for text, n, _rows in refusals:
        assert n == 0
        assert "„Vorhaben A/Bericht.pdf“" in text, text
        assert "„Vorhaben B/Bericht.pdf“" in text, text

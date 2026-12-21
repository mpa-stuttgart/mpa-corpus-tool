"""A folder is a row in `files` and is work for nobody.

The tree keeps folders where it keeps files, so `mpa/file` — the one type whose
table is `files` — enumerates them alongside the documents. Three kinds knew
that and said so themselves (`route.file`, `attr.regex`, `attr.lookup`); every
other file-level step did not, and a step contributed by a PLUGIN could not:
the exclusion was a list of kind names in the derivation, which a third party's
kind is never in.

What that cost, seen on the deployed instance (2026-08-28): a project with one
folder in it handed that folder to `pdf:extract` and `pdf:route` as an item,
the plugin asked the content door for its bytes, and the door answered — quite
correctly — 404, because a folder has no bytes. One permanent error per
file-level step per folder, on an item that was never a document.

So the rule moves to where it is true once: the type declares it
(`content.ItemStorage.where` for `mpa/file`), and every reader of the
declaration gets it — the scheduler's candidates, the progress denominator, the
cost preview, the sample item a "try this step" picks.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, work
from mpa_corpus.testing import seed_document as _doc


DIVIDE = "pdf:extract"


@pytest.fixture
def pdf_plugin():
    """A plugin that divides reports, as the real one does — a file-level step
    whose kind the derivation has never heard of."""
    manifest = plugins.parse({
        "id": "pdf", "contract": "1.0", "version": "2026-08-28.1",
        "name": {"de": "PDF", "en-US": "PDF"},
        "presentation": {"file_types": [
            {"content_type": "application/pdf", "extensions": [".pdf"],
             "subdivides": content.PAGE}]},
        "analysis": {"nodes": [
            {"kind": "extract", "name": {"de": "Teilen", "en-US": "Divide"},
             "input_type": content.FILE, "output_type": content.PAGE,
             "text": True}]},
    })
    plugins.enable(manifest)
    try:
        yield manifest
    finally:
        plugins.disable("pdf")
        content.reset()


def _folder(conn, file_id, project_id=1, name="Anhang"):
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type) VALUES (?,?,NULL,?,?, 'inode/directory')",
        (file_id, project_id, name, name))
    conn.commit()


def _graph(conn):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": DIVIDE, "params": {}},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "divide", "to_port": "in"}]
    p = pipelines.create(conn, "Teilen", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def test_a_folder_is_not_handed_to_a_plugin_divider(db, pdf_plugin):
    """The bug, at the place it was paid: the scheduler's candidate list."""
    conn = db.connect()
    _doc(conn, doc_id=1, pages=0, project_id=1)
    _folder(conn, 3)
    p, by_id = _graph(conn)

    assert work.next_items(conn, p, by_id["divide"], 10) == [1]
    conn.close()


def test_a_folder_is_not_in_the_denominator(db, pdf_plugin):
    """And at the place it was seen: a step responsible for one document must
    not read 1/2 for ever because the project also has a folder."""
    conn = db.connect()
    _doc(conn, doc_id=1, pages=0, project_id=1)
    _folder(conn, 3)
    p, by_id = _graph(conn)

    assert work.scope_total(conn, p, by_id["divide"]) == 1
    conn.close()

"""Sending a file down the branch its KIND belongs in.

Until this kind existed, a graph that wanted an image branch beside its PDF
branch gated it with a regex over the filename — while the corpus held the
answer in a column and the plugin manifests held the mapping.

The gate used to be load-bearing for a second reason as well — without one, a
file-level plugin step claimed every row of `files`, folders included, and
charged each of them an error. That is no longer its job: "not a folder"
belongs to the file type and is declared there
(`test_a_folder_is_no_work_for_any_step.py`). Routing decides which BRANCH a
document belongs in, which is all it was ever meant to say.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, runner, work
from mpa_corpus.testing import seed_document as _doc



def _graph(conn, rules):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "route", "kind": "route.file", "params": {"rules": rules}},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "route", "to_port": "in"}]
    p = pipelines.create(conn, "Weiche", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _file(conn, doc_id, name, media):
    _doc(conn, doc_id=doc_id, name=name, pages=0)
    conn.execute("UPDATE files SET content_type = ?, filename = ?"
                 " WHERE id = ?", (media, name, doc_id))
    conn.commit()


def _manifest(plugin_id, file_types):
    return plugins.parse({
        "id": plugin_id, "contract": "1.0", "version": "2026-08-22.1",
        "name": {"de": plugin_id, "en-US": plugin_id},
        "presentation": {"file_types": file_types},
        "analysis": {"nodes": []},
    })


@pytest.fixture
def image_plugin():
    """A plugin that claims the picture formats, as the real one does."""
    manifest = _manifest("image", [
        {"content_type": "image/png", "extensions": [".png"]},
        {"content_type": "image/tiff", "extensions": [".tif", ".tiff"]},
    ])
    plugins.enable(manifest)
    try:
        yield manifest
    finally:
        plugins.disable("image")
        content.reset()


def test_the_claim_follows_the_manifest_not_a_list_in_the_graph(image_plugin):
    """The useful fact: who CLAIMS this kind. A plugin that adds a format
    tomorrow routes without a single graph being edited."""
    assert plugins.claimant_of("image/png", ".png") == "image"
    assert plugins.claimant_of("image/tiff", ".tiff") == "image"
    # And a report goes to whoever claims reports, which since 2026-08-24 is
    # also a plugin — there is no kind of file left that the host itself opens.
    assert plugins.claimant_of("application/pdf", ".pdf") == "pdf"


def test_the_extension_answers_for_a_type_nobody_sniffed(image_plugin):
    """`application/octet-stream` is the usual shape of "nobody looked". The
    name is the fallback, never the first answer — a name can lie."""
    assert plugins.claimant_of("application/octet-stream", ".tif") == "image"
    assert plugins.claimant_of("", "png") == "image"       # dot optional
    assert plugins.claimant_of("", ".xlsx") == ""


def test_it_routes_by_who_claims_the_kind(db, image_plugin):
    conn = db.connect()
    _file(conn, 1, "schliff.png", "image/png")
    _file(conn, 2, "881234_Bericht.pdf", "application/pdf")
    p, by_id = _graph(conn, [{"id": "bild", "field": "plugin",
                              "op": "==", "value": "image"}])

    out = runner.run(conn, p, by_id["route"], [1, 2])
    assert out == {1: "bild", 2: "other"}
    conn.close()


def test_a_folder_is_not_a_file_to_route(db, image_plugin):
    """`files` holds folders. A router that offered them would give every
    branch a permanent backlog of directories."""
    conn = db.connect()
    _file(conn, 1, "schliff.png", "image/png")
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type) VALUES (9, 1, NULL, 'anhang', 'anhang',"
        " 'inode/directory')")
    conn.commit()
    p, by_id = _graph(conn, [{"id": "bild", "field": "plugin",
                              "op": "==", "value": "image"}])
    assert 9 not in work.next_items(conn, p, by_id["route"], 10)
    conn.close()


def test_a_branch_sees_only_what_the_router_sent_it(db, image_plugin):
    """The point of routing: what arrives downstream is the branch's own
    outcome, not the whole corpus."""
    conn = db.connect()
    _file(conn, 1, "schliff.png", "image/png")
    _file(conn, 2, "881234_Bericht.pdf", "application/pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "route", "kind": "route.file",
         "params": {"rules": [{"id": "bild", "field": "plugin",
                               "op": "==", "value": "image"}]}},
        {"node_id": "name", "kind": "attr.regex", "params": {}},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "route", "to_port": "in"},
             {"from_node": "route", "from_port": "bild",
              "to_node": "name", "to_port": "in"}]
    p = pipelines.create(conn, "Zweig", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}

    assert work.next_items(conn, p, by_id["name"], 10) == []
    runner.run(conn, p, by_id["route"], [1, 2])
    assert work.next_items(conn, p, by_id["name"], 10) == [1]
    conn.close()


def test_an_outcome_wired_nowhere_is_refused(image_plugin):
    """The rule every routing kind is held to: an outcome that leads nowhere
    swallows items without a trace."""
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "route", "kind": "route.file",
              "params": {"rules": [{"id": "bild", "field": "plugin",
                                    "op": "==", "value": "image"}]}}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "route", "to_port": "in"}]
    problems = pipelines.validate(nodes, edges)
    assert any("bild" in p for p in problems)

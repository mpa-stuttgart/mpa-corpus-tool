"""Saving a re-keyed draft into its run is previewed before anything goes.

A plugin upgrade re-keys nothing by itself: the stored draft keeps the keys it
was written with until it is saved again (`graph.save_graph`), and `revise`
then collects what only the old graph held at once, by design. Keys chain
downstream, so a one-line fix to a divider re-keyed five steps and took 950,564
rows on the house installation (2026-12-20) — a number nobody saw before it was
spent. `runs.revise_preview` counts it with the predicates `gc` deletes by.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, runner, runs, runtime, tree


def _manifest(version):
    return {
        "id": "sheets", "contract": "1.0", "version": version,
        "presentation": {"content_types": [
            {"id": "sheet", "parent": "mpa/file", "locator": {"sheet": "string"}},
        ]},
        "analysis": {"nodes": [
            {"kind": "read", "input_type": "mpa/file", "output_type": "sheet",
             "outputs": ["out", "error"]},
        ]},
    }


class Transport:
    def __init__(self, file_id):
        self.version = "2026-12-20.1"
        self.response = {"results": [{"item_id": file_id, "outcome": "out", "items": [
            {"ordinal": i, "locator": {"sheet": f"Blatt {i}"}, "text": f"Inhalt {i}"}
            for i in (1, 2, 3)]}]}

    def manifest(self, plugin_id):
        return _manifest(self.version)

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        return self.response

    def available(self, plugin_id):
        return True


@pytest.fixture()
def upgraded(db):
    """A pipeline whose run divided a file, and a plugin that has moved on."""
    plugins.enable(plugins.parse(_manifest("2026-12-20.1")))
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihen.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p1/messreihen.xlsx")
    current = runtime.current()
    runtime.configure(runtime.Runtime(
        store=db, blobs=current.blobs, chat=current.chat, embed=current.embed,
        settings=current.settings, plugin_transport=Transport(file_id)))
    pipeline = pipelines.create(
        conn, "Standard",
        [{"node_id": "source", "kind": "source.documents", "params": {}},
         {"node_id": "read", "kind": "sheets:read", "params": {}}],
        [{"from_node": "source", "from_port": "out",
          "to_node": "read", "to_port": "in"}])
    runs.start(conn, pipeline)
    node = next(n for n in pipeline["nodes"] if n["node_id"] == "read")
    runner.run(conn, pipeline, node, [file_id])
    conn.commit()
    plugins.reset()
    content.reset()
    plugins.enable(plugins.parse(_manifest("2026-12-20.2")))
    yield conn, pipeline, node["step_key"]
    conn.close()
    plugins.reset()
    content.reset()


def test_the_preview_names_the_key_that_moves(upgraded):
    conn, pipeline, old = upgraded
    seen = runs.revise_preview(conn, pipeline["id"])
    [moved] = seen["moved"]
    assert (moved["node_id"], moved["kind"], moved["from"]) == \
        ("read", "sheets:read", old)
    assert moved["to"] != old
    assert seen["dropped"] == [old]


def test_the_preview_writes_nothing(upgraded):
    conn, pipeline, old = upgraded
    runs.revise_preview(conn, pipeline["id"])
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 3
    assert {r[0] for r in conn.execute(
        "SELECT step_key FROM pipeline_nodes WHERE node_id = 'read'")} == {old}


def test_the_preview_counts_what_the_revise_then_drops(upgraded):
    conn, pipeline, old = upgraded
    seen = runs.revise_preview(conn, pipeline["id"])
    assert seen["removed"]["items"] == 3

    draft = pipelines.get_pipeline(conn, pipeline["id"])
    pipelines.save_graph(conn, pipeline["id"], draft["nodes"], draft["edges"])
    _run, removed = runs.revise(conn, seen["run_id"],
                                pipelines.get_pipeline(conn, pipeline["id"]))
    assert {t: n for t, n in removed.items() if n} == seen["removed"]


def test_a_pipeline_that_never_ran_has_nothing_to_preview(db):
    conn = db.connect()
    pipeline = pipelines.create(
        conn, "Leer", [{"node_id": "source", "kind": "source.documents",
                        "params": {}}], [])
    assert runs.revise_preview(conn, pipeline["id"]) is None


def test_the_tool_says_it_first_and_does_it_with_apply(upgraded):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[3] / "tools" / "revise_pipelines.py"
    spec = importlib.util.spec_from_file_location("revise_pipelines", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    conn, pipeline, old = upgraded

    said: list[str] = []
    tool.revise(conn, pipeline["id"], apply=False, out=said.append)
    assert any("read (sheets:read)" in line for line in said)
    assert any("items=3" in line for line in said)
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 3

    tool.revise(conn, pipeline["id"], apply=True, out=said.append)
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    assert runs.revise_preview(conn, pipeline["id"])["moved"] == []

"""A file's division stays while a live step holds it, whoever first made it.

A divider that arrives at a file already divided the same way adopts the parts
(`items._adopt`): the ids stay, because citations and derived rows point at
them, and the rows keep the key of the step that first wrote them. The cleanup
deleted items by that key alone (`graph._gc_items`), so retiring the first
maker took a division a live step had adopted and reported as its answer.

On the house installation (2026-12-20) a plaintext version bump re-keyed the
divider, the new key adopted the old sections while `revise` was still
collecting the old key, and 1,521 files ended `out` with text and no parts,
invisible on a card that read complete. Copies of those files then recalled the
empty answer (`remote._recalled_items`), so the hole spread to their twins.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, retention, runner, runtime, tree

MANIFEST = {
    "id": "sheets",
    "contract": "1.0",
    "version": "2026-12-20.1",
    "presentation": {"content_types": [
        {"id": "sheet", "parent": "mpa/file", "locator": {"sheet": "string"}},
    ]},
    "analysis": {"nodes": [
        {"kind": "read", "input_type": "mpa/file", "output_type": "sheet",
         "outputs": ["out", "error"]},
    ]},
}

SHEET = "sheets/sheet"
RETIRED = "aaaaaaaaaaaaaaaa"


class Transport:
    def __init__(self, file_id):
        self.response = {"results": [{"item_id": file_id, "outcome": "out", "items": [
            {"ordinal": i, "locator": {"sheet": f"Blatt {i}"}, "text": f"Inhalt {i}"}
            for i in (1, 2, 3)]}]}

    def manifest(self, plugin_id):
        return MANIFEST

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        return self.response

    def available(self, plugin_id):
        return True


@pytest.fixture()
def adopted(db):
    """A file divided by a step no pipeline has any more, and adopted by the
    divider of the one pipeline there is."""
    plugins.enable(plugins.parse(MANIFEST))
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
    live = next(n for n in pipeline["nodes"] if n["node_id"] == "read")
    _run(conn, pipeline, live, file_id, step_key=RETIRED)
    _run(conn, pipeline, live, file_id, step_key=live["step_key"])
    conn.commit()
    yield conn, file_id, live["step_key"]
    conn.close()
    plugins.reset()
    content.reset()


def _run(conn, pipeline, node, file_id, *, step_key):
    runner.run(conn, pipeline, {**node, "step_key": step_key}, [file_id])


def _sheets(conn, file_id):
    return [(r["locator"], r["step_key"]) for r in conn.execute(
        "SELECT locator, step_key FROM items WHERE file_id = ? AND type = ?"
        " ORDER BY ordinal", (file_id, SHEET))]


def test_the_live_divider_adopted_the_retired_makers_parts(adopted):
    conn, file_id, live = adopted
    assert [key for _, key in _sheets(conn, file_id)] == [RETIRED] * 3


def test_the_cleanup_leaves_an_adopted_division_standing(adopted):
    conn, file_id, live = adopted
    before = [loc for loc, _ in _sheets(conn, file_id)]

    pipelines.gc(conn)

    after = _sheets(conn, file_id)
    assert [loc for loc, _ in after] == before, "the cleanup took a live division"
    assert {key for _, key in after} == {live}, \
        "the division changes hands to the live step that holds it"


def test_a_dry_run_counts_what_the_run_would_take(adopted):
    conn, file_id, live = adopted
    assert pipelines.gc(conn, dry_run=True).get("items", 0) == 0
    pipelines.gc(conn)
    assert len(_sheets(conn, file_id)) == 3


def test_what_the_live_step_read_survives_with_the_parts(adopted):
    conn, file_id, live = adopted
    pipelines.gc(conn)
    said = {r["text"] for r in conn.execute(
        "SELECT s.text FROM item_statements s JOIN items i ON i.id = s.item_id"
        " WHERE s.item_type = ? AND s.step_key = ?", (SHEET, live))}
    assert said == {"Inhalt 1", "Inhalt 2", "Inhalt 3"}


def test_a_division_nobody_holds_still_goes(adopted):
    """The rule keeps what a live step holds, and nothing else: a retired
    maker's division that no live step adopted is collected as before."""
    conn, file_id, live = adopted
    conn.execute("DELETE FROM step_results WHERE step_key = ?", (live,))
    conn.execute("DELETE FROM item_statements WHERE step_key = ?", (live,))
    conn.commit()
    pipelines.gc(conn)
    assert _sheets(conn, file_id) == []


# --- the repair for what the old cleanup left ---------------------------------

def _hollowed(conn):
    """What the cleanup left before it handed divisions over: the parts gone,
    the live divider's answer standing."""
    conn.execute("DELETE FROM items WHERE type = ?", (SHEET,))
    conn.commit()


def test_a_divided_file_with_no_parts_is_found(adopted):
    conn, file_id, live = adopted
    _hollowed(conn)
    assert retention.hollow_divisions(conn, pipelines.live_dividers(conn)) \
        == {live: 1}
    assert conn.execute("SELECT COUNT(*) FROM step_results WHERE step_key = ?",
                        (live,)).fetchone()[0] == 1, "counting took something"


def test_taking_the_answer_away_divides_the_file_again(adopted):
    conn, file_id, live = adopted
    pipeline = pipelines.graph_of(conn, pipelines.primary_id(conn))
    _hollowed(conn)
    retention.hollow_divisions(conn, pipelines.live_dividers(conn), apply=True)
    assert retention.hollow_divisions(conn, pipelines.live_dividers(conn)) == {}

    node = next(n for n in pipeline["nodes"] if n["node_id"] == "read")
    _run(conn, pipeline, node, file_id, step_key=live)
    assert {key for _, key in _sheets(conn, file_id)} == {live}
    assert len(_sheets(conn, file_id)) == 3


def test_a_file_divided_into_nothing_on_purpose_is_left_alone(adopted):
    conn, file_id, live = adopted
    _hollowed(conn)
    conn.execute("UPDATE step_results SET outcome = 'empty' WHERE step_key = ?",
                 (live,))
    conn.commit()
    assert retention.hollow_divisions(conn, pipelines.live_dividers(conn)) == {}


def test_an_adoption_that_lands_during_the_cleanup_keeps_its_parts(
        adopted, monkeypatch):
    """The live divider's answer arrives while the chosen items' text is being
    dropped — minutes on a live corpus. The parts are checked again right
    before they go, and stay."""
    conn, file_id, live = adopted
    answer = [dict(r) for r in conn.execute(
        "SELECT * FROM step_results WHERE step_key = ?", (live,))]
    conn.execute("DELETE FROM step_results WHERE step_key = ?", (live,))
    conn.commit()

    from mpa_corpus import projection
    drop = projection.drop_item_text

    def adopting_meanwhile(*a, **kw):
        if answer:
            row = answer.pop()
            conn.execute(
                f"INSERT INTO step_results ({', '.join(row)})"
                f" VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))
        return drop(*a, **kw)

    monkeypatch.setattr(projection, "drop_item_text", adopting_meanwhile)
    pipelines.gc(conn)
    assert {key for _, key in _sheets(conn, file_id)} == {live}
    assert len(_sheets(conn, file_id)) == 3


# --- a process without the plugins is blind, and says so -----------------------

def _tool(name):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[3] / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_without_the_plugin_the_repair_sees_nothing_to_repair(adopted):
    """The failure shape that shipped: run in a process that never loaded the
    plugins, the repair resolved no divider and counted a clean zero."""
    conn, file_id, live = adopted
    _hollowed(conn)
    plugins.reset()
    content.reset()
    assert pipelines.live_dividers(conn) == {}
    assert retention.hollow_divisions(conn, pipelines.live_dividers(conn)) == {}


def test_a_process_without_the_plugin_names_what_it_cannot_see(adopted):
    conn, file_id, live = adopted
    assert pipelines.unknown_kinds(conn) == set()
    plugins.reset()
    content.reset()
    assert pipelines.unknown_kinds(conn) == {"sheets:read"}


@pytest.mark.parametrize("name", ["drop_orphaned_rows", "revise_pipelines"])
def test_the_tools_refuse_rather_than_count_blind(adopted, name):
    conn, file_id, live = adopted
    blind_to = _tool(name).blind_to
    said: list[str] = []
    assert blind_to(conn, {"sheets": "enabled"}, out=said.append) is False
    assert said == []

    plugins.reset()
    content.reset()
    assert blind_to(conn, {"sheets": "unreachable"}, out=said.append) is True
    assert "sheets:read" in said[0]
    assert said[1] == "plugins: sheets=unreachable"

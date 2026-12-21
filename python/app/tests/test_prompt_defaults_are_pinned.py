"""The shipped prompt defaults are pinned before they change (2026-11-30).

A step key hashes a node's parameters with the defaults resolved, so a release
that makes a default neutral would re-key every node relying on it and an
installation would compute again. `tools/pin_prompt_defaults.py` writes the
current default text into each such node first — in every draft and every
run's graph — and proves that no key moves. Then the neutral default reaches
only what nobody pinned.

The world: a group pipeline seeded like the standard one (PDF transcription,
metadata extraction, figure description), its draft edited after a run was
started and adopted, and one node whose prompt is set by hand.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, plugins, runs
from mpa_corpus import graph as pipelines
from tools import pin_prompt_defaults as pin

VLM, META, EMBED = "qwen3.6:35b-a3b", "qwen3.8-unsloth:27b-q8_0", "qwen3-embedding:4b"


@pytest.fixture()
def world(db, first_group):
    from mpa_pdf_plugin import plugin as pdf_plugin

    plugins.reset()
    content.reset()
    plugins.enable(plugins.parse(pdf_plugin.manifest()))
    conn = db.connect()
    nodes, edges = pipelines._seed_graph(VLM, META, EMBED)
    extract = next(n for n in nodes if n["kind"] == "llm.extract")
    extract.setdefault("params", {})["prompt"] = "Eigener Text {filename}{known}{fields}{excerpts}"
    group = first_group(conn)
    p = pipelines.create(conn, "Gruppe", nodes, edges, domain=group)
    run = runs.start(conn, p)
    runs.activate(conn, run["id"])
    yield conn, p
    conn.close()
    plugins.reset()
    content.reset()


def _lines(conn, dry_run: bool) -> tuple[int, list[str]]:
    said: list[str] = []
    return pin.run(conn, dry_run=dry_run, out=said.append), said


def test_the_affected_defaults_come_from_the_running_code(world):
    from mpa_corpus import prompts
    from mpa_pdf_plugin import transcribe
    texts = pin.affected()
    assert texts["llm.extract"] == prompts.META_PROMPT
    assert texts["vision.describe"] == prompts.DEFAULT_DESCRIBE_PROMPT
    assert texts["pdf:transcribe"] == transcribe.PAGE_PROMPT


def test_a_dry_run_lists_and_writes_nothing(world):
    conn, p = world
    before = pin.keys_now(conn)
    code, said = _lines(conn, dry_run=True)
    assert code == 0
    pinned = [line for line in said if line.startswith("pin ")]
    assert pinned and any("pdf:transcribe" in line for line in pinned)
    assert any("run " in line for line in pinned) and any("draft" in line for line in pinned)
    # The hand-set prompt is the node's own: never pinned.
    assert not any("llm.extract" in line for line in pinned)
    for line in pinned:
        old, new = line.rsplit("key ", 1)[1].split(" -> ")
        assert old == new
    assert pin.keys_now(conn) == before
    g = pipelines.graph_of(conn, p["id"])
    assert not any("prompt" in n["params"] for n in g["nodes"] if n["kind"] == "pdf:transcribe")


def test_apply_keeps_every_key_and_a_second_run_finds_nothing(world):
    conn, p = world
    before = pin.keys_now(conn)
    stored = {n["node_id"]: n["step_key"] for n in pipelines.graph_of(conn, p["id"])["nodes"]}
    code, said = _lines(conn, dry_run=False)
    assert code == 0 and any(line.startswith("written:") for line in said)
    assert pin.keys_now(conn) == before
    g = pipelines.graph_of(conn, p["id"])
    assert {n["node_id"]: n["step_key"] for n in g["nodes"]} == stored
    texts = pin.affected()
    for n in g["nodes"]:
        if n["kind"] in texts and n["kind"] != "llm.extract":
            assert n["params"]["prompt"] == texts[n["kind"]]
    graph = json.loads(conn.execute("SELECT graph FROM pipeline_runs").fetchone()["graph"])
    assert all(n["params"].get("prompt") for n in graph["nodes"] if n["kind"] in texts)
    # Idempotent.
    code, said = _lines(conn, dry_run=False)
    assert code == 0 and not any(line.startswith("pin ") for line in said)


def test_an_empty_prompt_is_reported_and_left(world):
    conn, p = world
    conn.execute("UPDATE pipeline_nodes SET params = ? WHERE pipeline_id = ? AND kind = ?",
                 (json.dumps({"prompt": ""}), p["id"], "pdf:transcribe"))
    conn.commit()
    _, said = _lines(conn, dry_run=True)
    assert any(line.startswith("EMPTY") and "pdf:transcribe" in line for line in said)


def test_a_key_that_would_move_stops_everything(world, monkeypatch):
    conn, _ = world
    real = pin.affected
    monkeypatch.setattr(pin, "affected", lambda plugin_id="pdf": {
        k: v + " (anders)" for k, v in real(plugin_id).items()})
    before = pin.keys_now(conn)
    code, said = _lines(conn, dry_run=False)
    assert code == 1 and any(line.startswith("ERROR") for line in said)
    assert pin.keys_now(conn) == before


def test_without_the_plugin_it_refuses(world):
    conn, _ = world
    plugins.reset()
    content.reset()
    code, said = _lines(conn, dry_run=True)
    assert code == 2 and any("pdf:transcribe" in line for line in said)

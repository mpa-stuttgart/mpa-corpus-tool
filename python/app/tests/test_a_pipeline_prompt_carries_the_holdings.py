"""A pipeline prompt carries the group's holdings (2026-11-30).

The shipped defaults name neither the institute nor a document kind; each
carries `{holdings}`, the group's description of its holdings. The text is
substituted when the graph is saved, and the step key is computed over it
(`mpa_corpus.holdings`):

  * the key follows the description, and only the description of the group
    the pipeline belongs to;
  * a prompt pinned without the placeholder keeps its key whatever the
    description says;
  * the runner fills the text the graph was keyed with, not today's;
  * editing the description says first which steps compute again, then
    re-keys the draft and the run it computes into;
  * `{holdings}` is a placeholder every prompt may carry, an unknown one
    still blocks the graph;
  * a rebuild of the standard pipeline keeps a pinned prompt.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, holdings, nodes, plugins, prompts, runs, runner
from mpa_corpus import graph as pipelines

EXTRACT = {"node_id": "meta", "kind": "llm.extract", "params": {"model": "m"},
           "pos_x": 0, "pos_y": 0}
SOURCE = {"node_id": "source", "kind": "source.documents", "params": {},
          "pos_x": 0, "pos_y": 0}
EDGES = [{"from_node": "source", "from_port": "out", "to_node": "meta", "to_port": "in"}]


@pytest.fixture()
def world(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        groups = {n: client.post("/api/groups", json={"name": n}).json()["id"]
                  for n in ("A", "B")}
        yield client, groups


def _pipeline(conn, domain, params=None):
    nodes_ = [dict(SOURCE), {**EXTRACT, "params": {**EXTRACT["params"], **(params or {})}}]
    return pipelines.create(conn, f"P{domain}-{len(str(params))}", nodes_, EDGES,
                            domain=domain)


def _key(conn, pid) -> str:
    return {n["node_id"]: n["step_key"] for n in pipelines.graph_of(conn, pid)["nodes"]}["meta"]


def test_the_default_names_no_institute_and_carries_the_holdings():
    for text in (prompts.META_PROMPT, prompts.DEFAULT_DESCRIBE_PROMPT,
                 prompts.DEFAULT_LINK_PROMPT, prompts.DEFAULT_ANALYZE_PROMPT):
        assert "MPA" not in text and "Prüf- oder Forschungsbericht" not in text
        assert "{holdings}" in text
    from mpa_pdf_plugin import transcribe
    assert "MPA" not in transcribe.PAGE_PROMPT and "{holdings}" in transcribe.PAGE_PROMPT
    assert "{holdings}" not in transcribe.fallback_prompt()


def test_the_key_follows_its_own_group_s_description_only(world):
    client, groups = world
    from backend.data import connect
    conn = connect()
    a = _pipeline(conn, groups["A"])
    pinned = _pipeline(conn, groups["A"], {"prompt": prompts.META_PROMPT.replace(
        "{holdings}", "")})
    before, before_pinned = _key(conn, a["id"]), _key(conn, pinned["id"])
    conn.close()

    # Another group's description moves nothing here.
    res = client.put(f"/api/groups/{groups['B']}/holdings",
                     json={"holdings": {"de": "Gutachten zum Holzbau"}})
    assert res.status_code == 200 and res.json()["rekeyed"] == []
    conn = connect()
    assert _key(conn, a["id"]) == before
    conn.close()

    # Its own does — but asks first and writes nothing while asking.
    res = client.post(f"/api/groups/{groups['A']}/holdings/preview",
                      json={"holdings": {"de": "Prüfberichte zu Beton"}})
    assert [s["node_id"] for s in res.json()["steps"]] == ["meta"]
    conn = connect()
    assert _key(conn, a["id"]) == before
    conn.close()
    res = client.put(f"/api/groups/{groups['A']}/holdings",
                     json={"holdings": {"de": "Prüfberichte zu Beton"}})
    assert {(s["pipeline"], s["node_id"]) for s in res.json()["rekeyed"]} == {(a["id"], "meta")}
    conn = connect()
    assert _key(conn, a["id"]) != before
    # A pinned prompt without the placeholder keeps its key.
    assert _key(conn, pinned["id"]) == before_pinned
    stored = pipelines.get_pipeline(conn, a["id"])
    assert stored["holdings"] == " Zum Bestand: Prüfberichte zu Beton."
    conn.close()
    # The same description again re-keys nothing.
    res = client.put(f"/api/groups/{groups['A']}/holdings",
                     json={"holdings": {"de": "Prüfberichte zu Beton"}})
    assert res.json()["rekeyed"] == []


def test_the_run_takes_the_re_keyed_graph_and_the_runner_its_text(world):
    client, groups = world
    from backend.data import connect
    conn = connect()
    p = _pipeline(conn, groups["A"])
    run = runs.start(conn, pipelines.get_pipeline(conn, p["id"]))
    runs.activate(conn, run["id"])
    conn.commit()
    conn.close()
    client.put(f"/api/groups/{groups['A']}/holdings",
               json={"holdings": {"de": "Prüfberichte zu Beton"}})
    conn = connect()
    run = runs.get_run(conn, run["id"])
    node = next(n for n in run["graph"]["nodes"] if n["node_id"] == "meta")
    assert node["step_key"] == _key(conn, p["id"])
    assert run["graph"]["holdings"] == " Zum Bestand: Prüfberichte zu Beton."
    pipeline = runs.as_pipeline(conn, run)
    ctx = runner.Ctx(conn, pipeline, node)
    assert "Zum Bestand: Prüfberichte zu Beton." in ctx.params["prompt"]
    assert "{holdings}" not in ctx.params["prompt"]
    # The node's own parameter keeps the placeholder for editing.
    assert "prompt" not in node["params"]
    conn.close()


def test_the_key_is_computed_over_the_substituted_text():
    plain = pipelines.step_key("llm.extract", {}, [], "")
    said = pipelines.step_key("llm.extract", {}, [], " Zum Bestand: Holz.")
    assert plain != said
    # A prompt without the placeholder does not care.
    own = {"prompt": "Eigener Text {filename}{known}{fields}{excerpts}"}
    assert pipelines.step_key("llm.extract", own, [], "") == \
        pipelines.step_key("llm.extract", own, [], " Zum Bestand: Holz.")
    # Braces in a description cannot become placeholders.
    filled = holdings.fill("llm.extract", {}, " Zum Bestand: {x}.")
    assert "{x}" not in filled["prompt"] and "(x)" in filled["prompt"]


def test_every_prompt_may_carry_it_and_an_unknown_one_still_blocks():
    ok = [dict(SOURCE), {**EXTRACT, "params": {"model": "m", "prompt": "A{holdings}{fields}"}}]
    assert not [p for p in pipelines.validate(ok, EDGES) if "placeholder" in p]
    bad = [dict(SOURCE), {**EXTRACT, "params": {"model": "m", "prompt": "A{bestand}"}}]
    assert any("{bestand}" in p for p in pipelines.validate(bad, EDGES))
    schema = {t["kind"]: t for t in nodes.schema_json()}
    assert "holdings" in schema["llm.extract"]["params"]["prompt"]["placeholders"]


def test_a_rebuild_keeps_a_pinned_prompt():
    import sys
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[3])
    if root not in sys.path:
        sys.path.insert(0, root)
    from mpa_image_plugin import plugin as image_plugin
    from mpa_pdf_plugin import plugin as pdf_plugin
    from tools import rebuild_standard_pipeline as rebuild

    plugins.reset()
    content.reset()
    plugins.enable(plugins.parse(pdf_plugin.manifest()))
    plugins.enable(plugins.parse(image_plugin.manifest()))
    try:
        seeded, edges = pipelines._seed_graph("vlm", "meta", "embed")
        for n in seeded:
            if n["kind"] == "llm.extract":
                n["params"]["prompt"] = "Gepinnt {filename}{known}{fields}{excerpts}"
        new_nodes, _, _ = rebuild.rebuild(seeded, edges)
        extract = next(n for n in new_nodes if n["kind"] == "llm.extract")
        assert extract["params"]["prompt"] == "Gepinnt {filename}{known}{fields}{excerpts}"
    finally:
        plugins.reset()
        content.reset()

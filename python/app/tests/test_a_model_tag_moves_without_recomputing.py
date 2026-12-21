"""A model tag (`mpa_corpus.model_tags`): a step that names `@default-vlm`
spends whatever model the tag points at, and moving the tag re-keys nothing —
the step key reads the stored parameter, the runner the resolved one."""
from __future__ import annotations

import json

from backend.api.routes import models as models_route
from backend.data import app_settings
from mpa_corpus import graph as pipelines, model_tags, nodes, runner


def _tag(conn, **tags) -> None:
    app_settings.set_setting(model_tags.SETTING, json.dumps(tags), conn)
    conn.commit()
    model_tags.forget()


def _graph(model: str):
    return ([{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "meta", "kind": "llm.extract",
              "params": {"model": model}}],
            [{"from_node": "source", "from_port": "out",
              "to_node": "meta", "to_port": "in"}])


def test_moving_a_tag_keeps_the_step_key(db):
    conn = db.connect()
    try:
        _tag(conn, **{"default-llm": "qwen3.8-27b-int4"})
        p = pipelines.create(conn, "Tag", *_graph("@default-llm"))
        before = {n["node_id"]: n["step_key"] for n in p["nodes"]}["meta"]

        _tag(conn, **{"default-llm": "qwen3.8-27b-fp8"})
        again = pipelines.graph_of(conn, p["id"])
        after = {n["node_id"]: n["step_key"] for n in again["nodes"]}["meta"]
    finally:
        conn.close()
    assert before == after


def test_a_step_runs_with_the_model_the_tag_points_at(db):
    conn = db.connect()
    try:
        _tag(conn, **{"default-llm": "qwen3.8-27b-int4"})
        p = pipelines.create(conn, "Tag", *_graph("@default-llm"))
        node = {n["node_id"]: n for n in p["nodes"]}["meta"]
        assert runner.Ctx(conn, p, node).params["model"] == "qwen3.8-27b-int4"
        assert nodes.spends_model("llm.extract", node["params"]) \
            == "qwen3.8-27b-int4"

        _tag(conn, **{"default-llm": "qwen3.8-27b-fp8"})
        assert runner.Ctx(conn, p, node).params["model"] == "qwen3.8-27b-fp8"
    finally:
        conn.close()


def test_an_embedding_model_cannot_be_a_tag():
    nodes_ = [{"node_id": "project", "kind": "store.item",
               "params": {"embed": True, "model": "@default-embed"}}]
    assert any("cannot be a tag" in p
               for p in pipelines.validate(nodes_, []))


def test_an_undefined_tag_is_flagged_even_without_the_orchestrator(db, monkeypatch):
    conn = db.connect()
    try:
        _tag(conn)
    finally:
        conn.close()
    monkeypatch.setattr(models_route, "_services_now", lambda: None)
    got = models_route.model_warnings(_graph("@nirgends")[0][1:])
    assert [(w["code"], w["detail"]) for w in got] \
        == [("model_tag_unknown", {"tag": "@nirgends"})]


def test_a_defined_tag_is_checked_as_its_model(db, monkeypatch):
    conn = db.connect()
    try:
        _tag(conn, **{"default-llm": "qwen3.8-27b-int4"})
    finally:
        conn.close()
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS",
                        {"qwen3.8-27b-int4": "qwen38-chat-server"})
    services = {"qwen38-chat-server": {"name": "qwen38-chat-server"}}
    assert models_route.model_warnings(_graph("@default-llm")[0][1:],
                                       services=services) == []

"""What "In Betrieb" means in a model picker, and that it stays true.

The catalog of the orchestrator holds twenty-odd tags; a pipeline runs on a
handful. The pickers lead with that handful (backend.api.routes.models._split,
web groupModels), which turns a list to search through into a list to pick
from — but only as long as "in use" really means "a step names it". These tests
hold that meaning:

  * every model-carrying parameter counts, not just the one called `model` —
    an embedding slot and a vision slot are just as much in use,
  * a default that a node never overrode counts too (that is what actually
    runs), which is why the effective params are read, not the stored ones,
  * an unreadable index costs the grouping, never the list.
"""
from __future__ import annotations

import pytest

from mpa_corpus import graph as pipelines
from backend.api.routes import models as models_route


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A fresh database through the migrations — same fixture as
    test_pipelines.py, for the same reason: the schema is part of the test."""
    import backend.data as data
    from backend.data.store import db_sqlite

    monkeypatch.setattr(db_sqlite, "DB_PATH", tmp_path / "test.db")
    data.connect().close()
    return data


def _seed(conn, nodes, name="Test"):
    """One pipeline carrying `nodes`. Note that the seeded default pipeline
    exists alongside it (ensure_seeded), so these tests assert membership, never
    the exact set."""
    return pipelines.create(conn, name, nodes, [])["id"]


def test_every_kind_of_model_slot_counts(db):
    """A pipeline names models in three kinds of slot — chat, vision and
    embedding. All three are "in use": the embedding model is what the corpus
    was indexed with, and picking a different one is the expensive decision the
    grouping exists to make visible."""
    conn = db.connect()
    try:
        _seed(conn, [
            {"node_id": "source", "kind": "source.documents", "params": {},
             "pos_x": 0, "pos_y": 0},
            {"node_id": "describe", "kind": "vision.describe",
             "params": {"model": "qwen3.6:35b-a3b"}, "pos_x": 100, "pos_y": 0},
            {"node_id": "meta", "kind": "llm.extract",
             "params": {"model": "nemotron3:33b"}, "pos_x": 200, "pos_y": 0},
            {"node_id": "embed", "kind": "store.item",
             "params": {"model": "nemotron-3-embed:8b"}, "pos_x": 300, "pos_y": 0},
        ])

        in_use = pipelines.models_in_use(conn)
    finally:
        conn.close()

    assert "qwen3.6:35b-a3b" in in_use
    assert "nemotron3:33b" in in_use
    assert "nemotron-3-embed:8b" in in_use


def test_two_pipelines_contribute_both_their_models(db):
    """The picker is one list for the whole tool, so "in use" spans pipelines —
    the model the second pipeline runs on is in use even while the first one is
    the primary."""
    conn = db.connect()
    try:
        _seed(conn, [
            {"node_id": "a", "kind": "llm.extract",
             "params": {"model": "qwen3:32b"}, "pos_x": 0, "pos_y": 0},
        ], name="Erste")
        _seed(conn, [
            {"node_id": "b", "kind": "llm.extract",
             "params": {"model": "qwen3.8-unsloth:27b-q8_0"}, "pos_x": 0, "pos_y": 0},
        ], name="Zweite")

        in_use = pipelines.models_in_use(conn)
    finally:
        conn.close()

    assert {"qwen3:32b", "qwen3.8-unsloth:27b-q8_0"} <= in_use


def test_an_unset_slot_contributes_nothing(db):
    """An empty parameter is not a model named "" — the picker would grow a
    blank entry that leads the list."""
    conn = db.connect()
    try:
        _seed(conn, [
            {"node_id": "a", "kind": "llm.extract", "params": {"model": ""},
             "pos_x": 0, "pos_y": 0},
        ])
        in_use = pipelines.models_in_use(conn)
    finally:
        conn.close()

    assert "" not in in_use


# --- The ordering the pickers rely on ---------------------------------------

def _entry(name, gb, *, loaded=False, embedding=False):
    return {"name": name, "size_gb": gb, "loaded": loaded,
            "capabilities": ["embedding"] if embedding else ["completion"],
            "embedding": embedding, "vision": False}


def test_split_leads_with_what_the_tool_runs_on(monkeypatch):
    """Three things lead a picker: a model a pipeline names, one that is warm in
    GPU memory, and the chat default. Everything else follows by size, as it
    always did."""
    monkeypatch.setattr(models_route, "_in_use", lambda: {"nemotron3:33b"})
    monkeypatch.setattr(models_route, "OLLAMA_CHAT_MODEL", "qwen3.8-unsloth:27b-q8_0")

    out = models_route._split([
        _entry("tiny-unused:1b", 1),                       # smallest, but idle
        _entry("nemotron3:33b", 21),                       # named by a pipeline
        _entry("qwen3.8-unsloth:27b-q8_0", 29),            # the default
        _entry("warm-model:7b", 7, loaded=True),           # in GPU memory
        _entry("huge-unused:70b", 42),
    ])

    names = [m["name"] for m in out["models"]]
    assert names[:3] == ["warm-model:7b", "nemotron3:33b",
                         "qwen3.8-unsloth:27b-q8_0"], (
        "the three preferred ones lead, among themselves by size")
    assert names[3:] == ["tiny-unused:1b", "huge-unused:70b"]

    flags = {m["name"]: m["in_use"] for m in out["models"]}
    assert flags["nemotron3:33b"] is True
    assert flags["warm-model:7b"] is False, (
        "warm is not in use — it leads the list, but the flag stays honest")


def test_embedding_models_are_grouped_the_same_way(monkeypatch):
    """The embedding list gets the same treatment: the model the corpus was
    built with leads, the rest of the store follows."""
    monkeypatch.setattr(models_route, "_in_use", lambda: {"nemotron-3-embed:8b"})
    monkeypatch.setattr(models_route, "OLLAMA_CHAT_MODEL", "chat-default")

    out = models_route._split([
        _entry("bge-m3:latest", 1, embedding=True),
        _entry("nemotron-3-embed:8b", 10, embedding=True),
        _entry("some-chat:7b", 7),
    ])

    assert [m["name"] for m in out["embedding_models"]] == [
        "nemotron-3-embed:8b", "bge-m3:latest"]
    assert [m["name"] for m in out["models"]] == ["some-chat:7b"]


def test_an_unreadable_index_costs_the_grouping_not_the_list(monkeypatch):
    """While the index is locked or migrating, the pickers must still list every
    model — losing the "in use" grouping is a cosmetic loss, an empty picker is
    a broken tool."""
    def boom():
        raise RuntimeError("database is locked")

    monkeypatch.setattr(models_route, "connect", boom)

    assert models_route._in_use() == set()

    out = models_route._split([_entry("qwen3:32b", 20)])
    assert [m["name"] for m in out["models"]] == ["qwen3:32b"]
    assert out["models"][0]["in_use"] is False

"""The installation chooses which models the pickers offer (2026-12-16).

The model store behind the orchestrator is shared with other tools, and every
model in it showed up in the chat picker: OCR models, extraction models,
coders, a reranker. Two things narrow the catalogue now: what a model can do
(a chat list needs `completion`, so a reranker is in none) and the offer, a
list per slot (chat, vision, embedding) kept by the global admin. A slot the
offer does not name offers everything that qualifies, as before.
"""
from __future__ import annotations

import pytest

from backend.api.routes import models as models_route
from backend.data import model_offer

PASSWORD = "lange-passphrase"


def _model(name, caps):
    return {"name": name, "size_gb": 1, "loaded": False, "capabilities": caps,
            "embedding": "embedding" in caps and "completion" not in caps,
            "vision": "vision" in caps}


STORE = [
    _model("qwen-chat", ["completion", "tools", "thinking"]),
    _model("qwen-deep", ["completion", "vision", "tools"]),
    _model("glm-ocr", ["completion", "vision"]),
    _model("qwen3-coder:30b", ["completion", "tools"]),
    _model("embedder", ["embedding"]),
    _model("reranker", ["rerank"]),
]


@pytest.fixture()
def catalog(monkeypatch):
    monkeypatch.setattr(models_route, "_in_use", lambda: set())
    monkeypatch.setattr(models_route, "_catalog", lambda lang: (
        models_route._split([dict(m) for m in STORE]),
        {"default": "qwen-chat", "ollama_awake": True, "source": "live"}))


def _names(entries):
    return sorted(e["name"] for e in entries)


def test_a_slot_takes_only_what_can_fill_it():
    split = models_route._split([dict(m) for m in STORE])
    assert "reranker" not in _names(split["models"])
    assert "embedder" not in _names(split["models"])
    assert _names(split["vision_models"]) == ["glm-ocr", "qwen-deep"]
    assert _names(split["embedding_models"]) == ["embedder"]


def test_a_slot_not_named_offers_everything_that_qualifies():
    split = models_route._split([dict(m) for m in STORE])
    got = model_offer.apply(split, {})
    assert got["models"] == split["models"]
    assert got["withheld"] == []


def test_the_offer_narrows_a_slot_and_names_what_it_hides():
    split = models_route._split([dict(m) for m in STORE])
    got = model_offer.apply(split, {"chat": ["qwen-chat", "qwen-deep", "gone"],
                                    "vision": ["qwen-deep"]})
    assert _names(got["models"]) == ["qwen-chat", "qwen-deep"]
    assert _names(got["vision_models"]) == ["qwen-deep"]
    assert _names(got["embedding_models"]) == ["embedder"]
    # Hidden from a slot, still in the catalogue: a step naming it is not
    # naming a model nobody serves.
    assert got["withheld"] == ["glm-ocr", "qwen3-coder:30b"]


def test_a_malformed_offer_is_refused_or_offers_everything():
    assert model_offer.clean({"chat": "qwen-chat"}) is None
    assert model_offer.clean({"audio": []}) is None
    assert model_offer.clean({"chat": None, "vision": [" a ", "a", ""]}) == {
        "vision": ["a"]}


def test_the_global_admin_keeps_the_offer(db, sign_in, catalog):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth

    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        auth.create_user("mia", PASSWORD)
        page = client.get("/api/admin/model-offer").json()
        assert page["offer"] == {}
        assert "glm-ocr" in _names(page["catalog"]["chat"])

        res = client.put("/api/admin/model-offer",
                         json={"offer": {"chat": ["qwen-chat"]}})
        assert res.status_code == 200, res.text
        assert client.put("/api/admin/model-offer",
                          json={"offer": {"chat": "qwen-chat"}}).status_code == 422

        offered = client.get("/api/models").json()
        assert _names(offered["models"]) == ["qwen-chat"]
        assert _names(offered["vision_models"]) == ["glm-ocr", "qwen-deep"]
        # The admin's page still chooses from the whole catalogue.
        page = client.get("/api/admin/model-offer").json()
        assert page["offer"] == {"chat": ["qwen-chat"]}
        assert "glm-ocr" in _names(page["catalog"]["chat"])

        client.post("/api/auth/logout")
        client.cookies.clear()
        client.post("/api/auth/login",
                    json={"username": "mia", "password": PASSWORD})
        assert _names(client.get("/api/models").json()["models"]) == ["qwen-chat"]
        assert client.get("/api/admin/model-offer").status_code == 403
        assert client.put("/api/admin/model-offer",
                          json={"offer": {}}).status_code == 403

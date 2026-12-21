"""Sort order of `GET /api/search` for queries that carry no search words.

Which path a query takes — a ranked search or a plain listing — is decided in
the route, from the text the AST compiles to. `typ:Bericht` looks like a search
to the browser (it sends an `ast`), but it lists documents, and a listing has no
BM25 score to sort by. That mismatch used to answer the default sort order with
a 400 and put an error banner under the field.

What it falls back TO is a property of the data set since 2026-08-29: a sort
key is the host's `name` and `length` plus one per sortable declared field, and
a listing that names no order takes the state's first declared date. So this
module asks the corpus what that is (`/api/filters`) instead of spelling
`date`, which was the MPA's `year` under a name of its own.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.api import app


@pytest.fixture(scope="module")
def client():
    from backend.services import auth

    with TestClient(app) as c:
        # Signed in as an admin, who reads every project (`backend.api.gate`).
        try:
            auth.create_user("ordner", "lange-passphrase", is_admin=True)
        except auth.AuthError:
            pass
        assert c.post("/api/auth/login", json={
            "username": "ordner", "password": "lange-passphrase"}).status_code == 200
        yield c


def ast_param(root) -> str:
    return json.dumps({"version": 1, "root": root, "diagnostics": []})


FILTER_ONLY = ast_param({"kind": "filter", "field": "doc_type", "op": ":",
                         "values": [{"raw": "Bericht", "value": "Bericht"}],
                         "span": [0, 11]})
TITLE_TERM = ast_param({"kind": "text", "mode": "analyzed", "value": "riss",
                        "scope": "title", "span": [0, 10]})


@pytest.fixture(scope="module")
def default_order(client) -> str:
    """What this corpus lists by when nothing names an order — published so a
    browser and a saved link mean the same thing by it."""
    return client.get("/api/filters").json()["default_order"]


@pytest.mark.parametrize("query_ast", [FILTER_ONLY, TITLE_TERM])
def test_relevance_on_a_listing_falls_back_to_the_default(client, query_ast,
                                                          default_order):
    res = client.get("/api/search",
                     params={"ast": query_ast, "order": "relevance",
                             "limit": 5, "lang": "de"})
    assert res.status_code == 200
    assert res.json()["order"] == default_order


def test_an_order_this_corpus_cannot_answer_falls_back_and_says_so(
        client, default_order):
    """It was a 400, which was right while the set of sort keys was compiled
    into the software: the only way to get one wrong was to write it wrong.
    A key names a declared field now, so a bookmark, a shared search and a
    pagination cursor can all name one the adopted run has stopped declaring —
    and turning somebody's link into an error banner is the wrong answer to
    that. Same reading a flat filter naming an undeclared field gets."""
    res = client.get("/api/search",
                     params={"ast": FILTER_ONLY, "order": "field:erfindung",
                             "lang": "de"})
    assert res.status_code == 200
    assert res.json()["order"] == default_order


def test_relevance_stays_relevance_for_a_real_search(client):
    res = client.get("/api/search",
                     params={"q": "riss", "order": "relevance", "limit": 5})
    assert res.status_code == 200
    assert res.json()["order"] == "relevance"

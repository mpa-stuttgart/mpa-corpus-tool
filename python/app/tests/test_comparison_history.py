"""History of the direct comparison: what a stored comparison is allowed to say.

What these tests pin down: a comparison is per-user (nobody reads or deletes
somebody else's), a column's turns stay a linear transcript in send order,
switching a column's axes clears that column instead of mixing two setups under
one heading, the search reaches turn content and not just the title, and a
stored column comes back out in the shape the agent's chat resume consumes —
which is the whole reason this history can be continued at all.
"""
from __future__ import annotations

import pytest


ME = "u-1"
SOMEBODY_ELSE = "u-2"

COLUMNS = [
    {"id": "col-a", "position": 0, "model": "qwen3:32b", "run_id": 7,
     "run_label": "Standard · Lauf 7"},
    {"id": "col-b", "position": 1, "model": "gpt-oss:120b", "run_id": 9,
     "run_label": "Advanced · Lauf 9"},
]

QUESTION = "Welche Berichte behandeln das Reibschweißen von Kupfer?"


@pytest.fixture()
def history(db, monkeypatch):     # noqa: F811
    """The service on a migrated database, with the LLM title generation stubbed
    out — the fallback title is what the tests care about, not Ollama."""
    from backend.services import comparison_history as ch

    monkeypatch.setattr(ch, "generate_title", lambda prompt, lang="de": "Titel")
    return ch


def _comparison(history, user=ME, prompt=QUESTION):
    return history.create_comparison(user, prompt, lang="de",
                                     filters={"jahr": "2020"},
                                     columns=COLUMNS)


def _turn(history, cmp_id, column, prompt, answer, user=ME):
    history.add_nodes(user, cmp_id, column, [
        {"id": f"{column}-u-{prompt[:4]}", "role": "user", "content": prompt},
        {"id": f"{column}-a-{prompt[:4]}", "role": "agent", "content": answer,
         "sources": [{"file": "9012345.pdf", "page": 3}],
         "tools": [{"tool": "search", "args": {"query": "Reibschweissen"}}],
         "steps": [{"kind": "tool", "tool": "search", "count": 4}]},
    ])


def test_created_comparison_keeps_its_columns_and_frame(history):
    cmp = _comparison(history)
    stored = history.get_comparison(ME, cmp["id"])
    assert stored["title"] == QUESTION            # placeholder until refine_title
    assert stored["meta"] == {"lang": "de", "filters": {"jahr": "2020"}}
    assert [(c["id"], c["model"], c["run_id"], c["run_label"])
            for c in stored["columns"]] == [
        ("col-a", "qwen3:32b", 7, "Standard · Lauf 7"),
        ("col-b", "gpt-oss:120b", 9, "Advanced · Lauf 9"),
    ]
    assert all(c["messages"] == [] for c in stored["columns"])


def test_turns_stay_in_send_order_per_column(history):
    cmp = _comparison(history)
    _turn(history, cmp["id"], "col-a", QUESTION, "Bericht 9012345, Seite 3.")
    _turn(history, cmp["id"], "col-a", "Und die Härte?", "Auf Seite 12.")
    _turn(history, cmp["id"], "col-b", QUESTION, "Nichts gefunden.")

    cols = {c["id"]: c for c in history.get_comparison(ME, cmp["id"])["columns"]}
    assert [(m["role"], m["content"]) for m in cols["col-a"]["messages"]] == [
        ("user", QUESTION), ("agent", "Bericht 9012345, Seite 3."),
        ("user", "Und die Härte?"), ("agent", "Auf Seite 12."),
    ]
    assert len(cols["col-b"]["messages"]) == 2
    # The agent turn keeps its evidence, its replay spec and its timeline —
    # a comparison that only kept the prose would compare nothing.
    agent = cols["col-a"]["messages"][1]
    assert agent["sources"] == [{"file": "9012345.pdf", "page": 3}]
    assert agent["tools"][0]["tool"] == "search"
    assert agent["steps"][0]["count"] == 4


def test_resent_node_updates_instead_of_duplicating(history):
    cmp = _comparison(history)
    history.add_nodes(ME, cmp["id"], "col-a",
                      [{"id": "n1", "role": "agent", "content": "Teilantwort"}])
    history.add_nodes(ME, cmp["id"], "col-a",
                      [{"id": "n1", "role": "agent", "content": "Endantwort"}])
    msgs = history.get_comparison(ME, cmp["id"])["columns"][0]["messages"]
    assert [m["content"] for m in msgs] == ["Endantwort"]


def test_switching_a_columns_axes_clears_only_that_column(history):
    cmp = _comparison(history)
    _turn(history, cmp["id"], "col-a", QUESTION, "Antwort A")
    _turn(history, cmp["id"], "col-b", QUESTION, "Antwort B")

    history.clear_column(ME, cmp["id"], "col-a")
    history.save_column(ME, cmp["id"], {"id": "col-a", "position": 0,
                                        "model": "gemma3:27b", "run_id": 9,
                                        "run_label": "Advanced · Lauf 9"})
    cols = {c["id"]: c for c in history.get_comparison(ME, cmp["id"])["columns"]}
    assert cols["col-a"]["messages"] == []
    assert cols["col-a"]["model"] == "gemma3:27b"
    assert len(cols["col-b"]["messages"]) == 2


def test_removed_column_takes_its_transcript_with_it(history):
    cmp = _comparison(history)
    _turn(history, cmp["id"], "col-b", QUESTION, "Antwort B")
    history.delete_column(ME, cmp["id"], "col-b")
    stored = history.get_comparison(ME, cmp["id"])
    assert [c["id"] for c in stored["columns"]] == ["col-a"]


def test_list_searches_titles_and_turn_content(history):
    cmp = _comparison(history)
    _turn(history, cmp["id"], "col-a", QUESTION, "Der Bericht 9012345 nennt Kupfer.")
    other = history.create_comparison(ME, "Wie wird die Härte geprüft?",
                                      lang="de", columns=COLUMNS)
    _turn(history, other["id"], "col-a", "Wie wird die Härte geprüft?", "Nach DIN.")

    ids = [c["id"] for c in history.list_comparisons(ME, query="9012345")]
    assert ids == [cmp["id"]]
    # The preview is the shared question the comparison started from.
    entry = next(c for c in history.list_comparisons(ME) if c["id"] == cmp["id"])
    assert entry["preview"] == QUESTION
    assert len(history.list_comparisons(ME)) == 2


def test_a_comparison_belongs_to_one_user(history):
    cmp = _comparison(history)
    assert history.list_comparisons(SOMEBODY_ELSE) == []
    for call in (lambda: history.get_comparison(SOMEBODY_ELSE, cmp["id"]),
                 lambda: history.delete_comparison(SOMEBODY_ELSE, cmp["id"]),
                 lambda: history.clear_column(SOMEBODY_ELSE, cmp["id"], "col-a"),
                 lambda: history.column_transcript(SOMEBODY_ELSE, cmp["id"], "col-a")):
        with pytest.raises(KeyError):
            call()


def test_column_transcript_has_the_shape_the_resume_consumes(history):
    """The stored column goes into agentgraph.resume_from_chat unchanged — it
    reads `meta` (lang/model/filters/run_id) and a flat `messages` list of
    role/content/sources. The column's own axes win over the shared frame."""
    cmp = _comparison(history)
    _turn(history, cmp["id"], "col-b", QUESTION, "Antwort B")
    transcript = history.column_transcript(ME, cmp["id"], "col-b")
    assert transcript["meta"] == {"lang": "de", "model": "gpt-oss:120b",
                                  "filters": {"jahr": "2020"}, "run_id": 9,
                                  "as_if": None}
    assert [m["role"] for m in transcript["messages"]] == ["user", "agent"]
    assert transcript["messages"][1]["sources"] == [{"file": "9012345.pdf", "page": 3}]


def test_deleting_a_comparison_takes_columns_and_turns(history):
    cmp = _comparison(history)
    _turn(history, cmp["id"], "col-a", QUESTION, "Antwort A")
    history.delete_comparison(ME, cmp["id"])
    assert history.list_comparisons(ME) == []
    with pytest.raises(KeyError):
        history.get_comparison(ME, cmp["id"])


# --- HTTP surface ---------------------------------------------------------

@pytest.fixture()
def client(db, monkeypatch):     # noqa: F811
    """The app on a migrated database, with the LLM title generation stubbed —
    the route must not need Ollama to answer."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import comparison_history as ch

    monkeypatch.setattr(ch, "generate_title", lambda prompt, lang="de": "Titel")
    with TestClient(app) as c:
        yield c


def _sign_in(client) -> None:
    """The first registered account is admin by bootstrap."""
    res = client.post("/api/auth/register",
                      json={"username": "pruefer", "password": "Pruefstand-2026!"})
    assert res.status_code == 200, res.text


def test_comparison_routes_require_sign_in(client):
    assert client.get("/api/comparisons").status_code == 401
    assert client.post("/api/comparisons", json={"prompt": QUESTION}).status_code == 401
    assert client.get("/api/comparisons/xyz").status_code == 401


def test_http_roundtrip_from_start_to_reopen(client):
    _sign_in(client)
    created = client.post("/api/comparisons", json={
        "prompt": QUESTION, "lang": "de", "filters": {"jahr": "2020"},
        "columns": COLUMNS,
    })
    assert created.status_code == 200, created.text
    cid = created.json()["comparison"]["id"]

    added = client.post(f"/api/comparisons/{cid}/columns/col-a/nodes", json={"nodes": [
        {"id": "u1", "role": "user", "content": QUESTION},
        {"id": "a1", "role": "agent", "content": "Bericht 9012345, Seite 3.",
         "sources": [{"file": "9012345.pdf", "page": 3}]},
    ]})
    assert added.status_code == 200, added.text

    stored = client.get(f"/api/comparisons/{cid}").json()
    assert [c["id"] for c in stored["columns"]] == ["col-a", "col-b"]
    assert len(stored["columns"][0]["messages"]) == 2

    listed = client.get("/api/comparisons", params={"q": "9012345"}).json()
    assert [c["id"] for c in listed["comparisons"]] == [cid]

    assert client.delete(f"/api/comparisons/{cid}").status_code == 200
    assert client.get(f"/api/comparisons/{cid}").status_code == 404


def test_unknown_comparison_answers_404_not_500(client):
    _sign_in(client)
    assert client.get("/api/comparisons/nope").status_code == 404
    assert client.post("/api/comparisons/nope/columns",
                       json={"id": "col-a", "model": "qwen3:32b"}).status_code == 404
    assert client.post("/api/comparisons/nope/columns/col-a/nodes",
                       json={"nodes": []}).status_code == 404
    assert client.delete("/api/comparisons/nope").status_code == 404


def test_nodes_for_an_unknown_column_are_refused(client):
    _sign_in(client)
    cid = client.post("/api/comparisons", json={
        "prompt": QUESTION, "columns": COLUMNS}).json()["comparison"]["id"]
    res = client.post(f"/api/comparisons/{cid}/columns/col-z/nodes",
                      json={"nodes": [{"id": "n", "role": "agent", "content": "x"}]})
    assert res.status_code == 404


def test_a_stored_column_is_continued_through_the_chat_resume(client, monkeypatch):
    """A reopened column is continued on the chat-resume path, seeded with ITS
    transcript and ITS axes — not with the comparison's shared frame, and not
    through a second rebuild grown alongside the first."""
    pytest.importorskip("langchain_core")
    from backend.services.agentgraph import engine as E

    seen: list[dict] = []
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_stream",
                        lambda config, graph_input, lang, tid, model:
                        seen.append({**graph_input, "model": model}) or iter(()))

    _sign_in(client)
    cid = client.post("/api/comparisons", json={
        "prompt": QUESTION, "lang": "de", "columns": COLUMNS,
    }).json()["comparison"]["id"]
    client.post(f"/api/comparisons/{cid}/columns/col-b/nodes", json={"nodes": [
        {"id": "u1", "role": "user", "content": QUESTION},
        {"id": "a1", "role": "agent", "content": "Nichts gefunden."},
    ]})

    # Streaming: the stub yields no events, and only the SSE path is happy to
    # end without a result — what is checked here is the input, not the answer.
    res = client.post("/api/agent", json={
        "resume_comparison_id": cid, "resume_column_id": "col-b",
        "answer": "Und in den 90ern?", "stream": True,
    })
    assert res.status_code == 200, res.text
    assert seen, "the resume never reached the graph"
    graph_input = seen[-1]
    # The column's own axes, not the shared frame: its model and its data state.
    assert graph_input["model"] == "gpt-oss:120b"
    assert graph_input["run_id"] == 9
    # The stored turns are in the transcript, with the new question last.
    texts = [m.content for m in graph_input["messages"]]
    assert QUESTION in texts and "Nichts gefunden." in texts
    assert texts[-1].startswith("Und in den 90ern?")


def test_resuming_somebody_elses_column_is_a_404(client):
    _sign_in(client)
    cid = client.post("/api/comparisons", json={
        "prompt": QUESTION, "columns": COLUMNS}).json()["comparison"]["id"]
    client.cookies.clear()
    from backend.services import auth
    # One who may compare too (2026-12-14), so what refuses is the owner.
    auth.create_user("gast", "Pruefstand-2026!", is_admin=True)
    client.post("/api/auth/login",
                json={"username": "gast", "password": "Pruefstand-2026!"})
    res = client.post("/api/agent", json={
        "resume_comparison_id": cid, "resume_column_id": "col-a",
        "answer": "Weiter", "stream": True})
    assert res.status_code == 404

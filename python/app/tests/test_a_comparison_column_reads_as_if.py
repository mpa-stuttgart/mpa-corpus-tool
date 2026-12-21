"""A comparison column can be limited to some analysis levels, and it says how
long it took (2026-10-04).

Two things the comparison tool could not do, both asked for on the same day:

* **limit a column to levels.** A data state can be read AS IF its holdings
  had been analysed for less (`configs.seen_as_if`, "A data state can be
  read as if"), but nothing between the page and the tools passed that on.
  Now the request carries `as_if`, the thread keeps it like its run, every
  tool — a swarm worker's too — resolves its state through it, the column
  stores its levels and a stored column is continued with them. A request
  for analysis is refused in such a thread: what it computed, the narrowed
  state would not show.
* **say how long.** An agent turn of a column is stored with how long it took
  (`elapsed_ms`) and written to the log with where the time went.

No model: the graph and the tools are stubbed where a turn would need one.
"""
from __future__ import annotations

import logging

import pytest

ME = "u-1"
QUESTION = "Welche Berichte behandeln das Reibschweißen von Kupfer?"
COLUMNS = [
    {"id": "col-a", "position": 0, "model": "qwen3:32b", "run_id": 7,
     "run_label": "Standard · Lauf 7", "aspects": ["standard", "minimal"]},
    {"id": "col-b", "position": 1, "model": "qwen3:32b", "run_id": 7,
     "run_label": "Standard · Lauf 7"},
]


@pytest.fixture()
def history(db, monkeypatch):     # noqa: F811
    from backend.services import comparison_history as ch

    monkeypatch.setattr(ch, "generate_title", lambda prompt, lang="de": "Titel")
    return ch


# --- the column keeps its levels -------------------------------------------

def test_a_column_keeps_the_levels_it_reads_its_state_at(history):
    cmp = history.create_comparison(ME, QUESTION, columns=COLUMNS)
    cols = {c["id"]: c for c in history.get_comparison(ME, cmp["id"])["columns"]}
    # Stored as a set: the order a person ticked them in says nothing.
    assert cols["col-a"]["aspects"] == ["minimal", "standard"]
    # A column without levels reads its state as computed.
    assert cols["col-b"]["aspects"] is None

    history.save_column(ME, cmp["id"], {**COLUMNS[0], "aspects": None})
    history.save_column(ME, cmp["id"], {**COLUMNS[1], "aspects": ["full"]})
    cols = {c["id"]: c for c in history.get_comparison(ME, cmp["id"])["columns"]}
    assert cols["col-a"]["aspects"] is None
    assert cols["col-b"]["aspects"] == ["full"]


def test_a_stored_column_is_continued_at_its_levels(history):
    cmp = history.create_comparison(ME, QUESTION, columns=COLUMNS)
    limited = history.column_transcript(ME, cmp["id"], "col-a")["meta"]
    assert limited["as_if"] == {"aspects": ["minimal", "standard"]}
    assert history.column_transcript(ME, cmp["id"], "col-b")["meta"]["as_if"] is None


# --- the turn keeps how long it took -----------------------------------------

STEPS = [
    {"kind": "model", "model": "qwen3:32b", "seconds": 20.0},
    {"kind": "thinking", "text": "…", "seconds": 7.5},
    {"kind": "tool", "tool": "search", "args": "Kupfer", "count": 4,
     "seconds": 2.0},
    {"kind": "tool", "tool": "read_page", "args": "S. 3", "count": 1,
     "seconds": 1.5},
]


def test_an_answer_keeps_how_long_it_took_and_says_so_in_the_log(history, caplog):
    cmp = history.create_comparison(ME, QUESTION, columns=COLUMNS)
    with caplog.at_level(logging.INFO, logger="backend.comparison_history"):
        history.add_nodes(ME, cmp["id"], "col-a", [
            # A prompt has no duration of its own, whatever a client sends.
            {"id": "u1", "role": "user", "content": QUESTION, "elapsed_ms": 5},
            {"id": "a1", "role": "agent", "content": "Bericht 9012345, S. 3.",
             "steps": STEPS, "elapsed_ms": 41_250},
        ])
    [col] = [c for c in history.get_comparison(ME, cmp["id"])["columns"]
             if c["id"] == "col-a"]
    assert [m["elapsed_ms"] for m in col["messages"]] == [None, 41_250]

    [line] = [r.getMessage() for r in caplog.records
              if "comparison" in r.getMessage()]
    assert "column col-a" in line and "qwen3:32b" in line
    assert "aspects minimal,standard" in line
    assert "41.2 s" in line
    assert "model load 20.0 s" in line and "reasoning 7.5 s" in line
    assert "2 tools 3.5 s" in line


def test_the_line_reaches_the_server_log():
    """uvicorn sets up its own loggers only; without a handler of its own a
    backend INFO line went to the last-resort handler, which drops it."""
    import backend.api  # noqa: F401 -- the app module sets it up
    from backend.services import comparison_history as ch

    backend = logging.getLogger("backend")
    assert backend.handlers
    assert ch._log.isEnabledFor(logging.INFO)


def test_an_untimed_answer_is_stored_and_not_logged(history, caplog):
    cmp = history.create_comparison(ME, QUESTION, columns=COLUMNS)
    with caplog.at_level(logging.INFO, logger="backend.comparison_history"):
        history.add_nodes(ME, cmp["id"], "col-b", [
            {"id": "a1", "role": "agent", "content": "Nichts gefunden."}])
    [col] = [c for c in history.get_comparison(ME, cmp["id"])["columns"]
             if c["id"] == "col-b"]
    assert col["messages"][0]["elapsed_ms"] is None
    assert not [r for r in caplog.records if "comparison" in r.getMessage()]


# --- the thread keeps its reading --------------------------------------------

@pytest.fixture()
def client(db, monkeypatch):     # noqa: F811
    """The app with the graph replaced by a recorder of what it is handed."""
    pytest.importorskip("langchain_core")
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import comparison_history as ch
    from backend.services.agentgraph import engine as E

    monkeypatch.setattr(ch, "generate_title", lambda prompt, lang="de": "Titel")
    seen: list[dict] = []
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(E, "_stream",
                        lambda config, graph_input, lang, tid, model:
                        seen.append(graph_input) or iter(()))
    with TestClient(app) as c:
        c.seen = seen
        yield c


def _sign_in(client) -> None:
    res = client.post("/api/auth/register",
                      json={"username": "pruefer", "password": "Pruefstand-2026!"})
    assert res.status_code == 200, res.text


def test_a_fresh_turn_carries_its_reading_into_the_thread(client):
    _sign_in(client)
    res = client.post("/api/agent", json={
        "question": QUESTION, "model": "qwen3:32b", "run_id": 7,
        "as_if": {"aspects": ["minimal"]}, "stream": True})
    assert res.status_code == 200, res.text
    state = client.seen[-1]
    assert state["run_id"] == 7
    assert state["as_if"] == {"aspects": ["minimal"]}


def test_a_turn_without_a_reading_reads_the_state_as_computed(client):
    _sign_in(client)
    res = client.post("/api/agent", json={
        "question": QUESTION, "model": "qwen3:32b", "stream": True})
    assert res.status_code == 200, res.text
    assert client.seen[-1]["as_if"] is None


def test_a_reopened_column_is_continued_at_its_levels(client):
    _sign_in(client)
    cid = client.post("/api/comparisons", json={
        "prompt": QUESTION, "lang": "de", "columns": COLUMNS,
    }).json()["comparison"]["id"]
    client.post(f"/api/comparisons/{cid}/columns/col-a/nodes", json={"nodes": [
        {"id": "u1", "role": "user", "content": QUESTION},
        {"id": "a1", "role": "agent", "content": "Bericht 9012345, S. 3.",
         "elapsed_ms": 1200},
    ]})
    # The page sends no reading here: the column's stored one applies.
    res = client.post("/api/agent", json={
        "resume_comparison_id": cid, "resume_column_id": "col-a",
        "answer": "Und die Härte?", "stream": True})
    assert res.status_code == 200, res.text
    assert client.seen[-1]["as_if"] == {"aspects": ["minimal", "standard"]}
    stored = client.get(f"/api/comparisons/{cid}").json()
    assert stored["columns"][0]["messages"][1]["elapsed_ms"] == 1200


# --- every tool reads through it ---------------------------------------------

def test_a_tool_resolves_its_state_through_the_reading(db, monkeypatch):
    pytest.importorskip("langchain_core")
    from backend.data import configs
    from backend.services.agentgraph import tools as TOOLS

    asked: list[tuple] = []

    def resolve(conn, run_id=None, config_id=None, as_if=None, **_domain):
        asked.append((run_id, config_id, as_if))
        return {}

    monkeypatch.setattr(configs, "resolve_data_state", resolve)
    monkeypatch.setattr(TOOLS, "tool_search",
                        lambda conn, reg, args, filters, lang, config: ("ok", 0, []))
    TOOLS.dispatch_readonly({}, [], "search", {"query": "Kupfer"}, None, "de",
                            None, run_id=7, as_if={"aspects": ["minimal"]})
    assert asked == [(7, None, {"aspects": ["minimal"]})]


def test_a_worker_resolves_its_state_through_the_reading(monkeypatch):
    pytest.importorskip("langchain_core")
    from langchain_core.messages import AIMessage

    from backend.services.agentgraph import subagents as SA
    from backend.services.agentgraph import swarm_control as SC

    readings: list = []

    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None,
                 as_if=None):
        readings.append((run_id, as_if))
        return "nichts", 0, []

    class Worker:
        def invoke(self, messages, config=None):
            if not any(isinstance(m, AIMessage) for m in messages):
                return AIMessage(content="", tool_calls=[
                    {"name": "search", "args": {"query": "Kupfer"}, "id": "s0"}])
            return AIMessage(content="Nichts gefunden.")

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [])
    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: Worker())
    SC.reset()
    try:
        SA.run_subagent("Teilaufgabe", [], None, "de", "m", False, None, 7,
                        as_if={"aspects": ["minimal"]},
                        swarm=SC.Swarm("t-as-if", 1, ["Teilaufgabe"]),
                        index=0, round_no=1, max_steps=4)
    finally:
        SC.reset()
    assert readings == [(7, {"aspects": ["minimal"]})]


def test_a_request_for_analysis_is_refused_in_a_narrowed_state():
    """What a request computed would sit under steps the narrowed state leaves
    out: paid for, and never seen by the turn that asked."""
    pytest.importorskip("langchain_core")
    from backend.i18n import t
    from backend.services.agentgraph import tools as TOOLS

    narrowed = {"as_if": {"requested": True, "aspects": ["minimal"],
                          "open": []}}
    text, count, rows = TOOLS.tool_request_analysis(
        None, {}, {"what": TOOLS.DEMANDS[0], "file": "9012345.pdf"}, "de",
        narrowed)
    assert (text, count, rows) == (t("agent.demand.state_is_narrowed", "de"), 0, [])

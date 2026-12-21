"""The agent may ask for a computation — once, cheaply, and never behind a person.

This is the dynamic half of the aspect design. A project analysed for its
metadata alone has no figures and no descriptions, and that is the POINT: at
hundreds of files, computing everything about everything is a pipeline that never
finishes. But then a research reaches a report whose answer is in a picture, and
the honest move is not "sorry" — it is to compute that one thing, now.

`request_analysis` is that move, and it is the first tool here that spends rather
than reads. So what this file guards is not mainly that it works; it is the two
things that keep it from being a way to spend the cluster:

* the BUDGET — a model that decides everything needs analysing cannot spend an
  afternoon on one question;
* the COLD-MODEL question — a resident model answers in seconds, a cold one costs
  up to the whole cold-start budget, and the person is asked with the number in
  the sentence before any of it is paid.

And one property that is not a guard but the reason the design is cheap: what a
demand computes lands under the ORDINARY step keys. The second call for the same
thing is a SELECT, which is why nothing about a demand has to be remembered.
"""
from __future__ import annotations

import pytest

from backend.services.agentgraph import tools as T
from mpa_corpus import content, demand, runs, statements, testing
from mpa_corpus import graph as pipelines

VLM = "vlm-test"


def _names(schemas: list[dict]) -> set[str]:
    return {s["function"]["name"] for s in schemas}


# --- the offer ------------------------------------------------------------------

def test_it_is_offered_over_the_reports():
    assert "request_analysis" in _names(T.tools_for())


def test_a_subagent_may_not_spend(
):
    """A delegated search is the one place nobody is watching the cost — and a
    subagent has no user to ask about a cold model either."""
    assert "request_analysis" not in _names(T.subagent_tools())


# --- a corpus with a text chain and a picture chain ---------------------------

@pytest.fixture
def chat(db):
    """One report, a run started and ADOPTED, and a graph whose ends are
    annotated the way the seed annotates them: the text publish for `text`, the
    picture publish for `figures`. Nothing is granted, so the standing pipeline
    computes nothing below the divider — which is the state a demand exists
    for.
    """
    conn = db.connect()
    testing.enable_pdf_plugin()
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "transcribe", "kind": "pdf:transcribe",
         "params": {"model": VLM}},
        # `embed: False` deliberately: a publish's vector half spends the
        # embedder, and what is under test here is the text.
        {"node_id": "project", "kind": "store.item",
         "params": {"embed": False}, "aspects": ["text"]},
        {"node_id": "detect", "kind": "pdf:figures", "params": {}},
        {"node_id": "describe", "kind": "vision.describe",
         "params": {"model": VLM}},
        {"node_id": "project_fig", "kind": "store.item",
         "params": {"embed": False}, "aspects": ["figures"]},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "transcribe",
         "to_port": "in"},
        {"from_node": "transcribe", "from_port": "out", "to_node": "project",
         "to_port": "text"},
        {"from_node": "divide", "from_port": "out", "to_node": "detect",
         "to_port": "in"},
        {"from_node": "detect", "from_port": "out", "to_node": "describe",
         "to_port": "in"},
        {"from_node": "describe", "from_port": "out",
         "to_node": "project_fig", "to_port": "text"},
    ]
    pages = testing.seed_document(conn, pages=2, name="A.pdf")
    pipeline = pipelines.create(conn, "Spine", nodes, edges)
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    # The divider has run: a demand walking up the chain stops at what is there,
    # and without this every plan in this file would begin by trying to reach a
    # plugin no test serves.
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?, 1, 'out', '2026-09-13T00:00:00Z')",
        (by_id["divide"]["step_key"], content.target_kind(content.FILE)))
    run = runs.start(conn, pipeline)
    runs.activate(conn, int(run["id"]))
    conn.commit()
    yield conn, pipeline, by_id, pages
    conn.close()


def _ask(conn, reg, **args):
    """The tool, called the way the dispatch calls it."""
    return T.tool_request_analysis(conn, reg, args, "de")


def _transcribed(conn, by_id, pages):
    """The model arm has already read both pages — so the only step a text
    demand still owes is the publish, which spends nothing and can really run
    in a test."""
    for page in pages:
        testing.seed_page_text(conn, page, by_id["transcribe"]["step_key"],
                               "Zugversuch am Feinkornbaustahl")
    conn.commit()


# --- what it says when it will not do it --------------------------------------

def test_an_unknown_request_names_what_is_allowed(chat):
    conn, _p, _by_id, _pages = chat
    text, _hits, _rows = _ask(conn, {}, what="alles", file="A.pdf")
    assert "figures" in text and "page_texts" in text


def test_an_unknown_report_is_sent_back_to_the_listing(chat):
    conn, _p, _by_id, _pages = chat
    text, _hits, _rows = _ask(conn, {}, what="figures", file="B.pdf")
    assert "filter_reports" in text


def test_a_page_the_report_does_not_have(chat):
    conn, _p, _by_id, _pages = chat
    text, _hits, _rows = _ask(conn, {}, what="page_texts", file="A.pdf",
                              page=99)
    assert "99" in text


def test_the_turn_has_a_budget(chat):
    """Three demands in one answer, and then it says so. Held in the turn's own
    registry, so it resets with the turn and nothing is remembered between
    them."""
    conn, by_id = chat[0], chat[2]
    _transcribed(conn, by_id, chat[3])
    reg = {T._DEMAND_SPENT: T.DEMAND_BUDGET}
    text, _hits, _rows = _ask(conn, reg, what="page_texts", file="A.pdf")
    assert str(T.DEMAND_BUDGET) in text


def test_nothing_missing_is_its_own_answer(chat):
    """Not "computed 0 items", which a model reads as "it is coming". The tool
    was called because a search came back empty, so the useful answer is that
    analysis is not the reason."""
    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    reg = {}
    _ask(conn, reg, what="page_texts", file="A.pdf")          # serves it
    text, _hits, _rows = _ask(conn, {}, what="page_texts", file="A.pdf")
    assert "A.pdf" in text
    assert reg[T._DEMAND_SPENT] == 1


# --- the cold-model question --------------------------------------------------

def test_a_cold_model_is_asked_about_and_not_paid_for(chat, monkeypatch):
    """The one that matters. Nothing is computed, the sentence names the model
    and the size, and it tells the model to go through `ask_user` — a five-minute
    load inside somebody's chat turn is not a choice the model gets to make."""
    conn, pipeline, _by_id, _pages = chat
    monkeypatch.setattr(T, "_loaded_models", lambda: set())
    served = []
    monkeypatch.setattr(demand, "serve",
                        lambda *a, **k: served.append(a) or {"items": 0})
    text, _hits, _rows = _ask(conn, {}, what="page_texts", file="A.pdf")
    assert VLM in text and "ask_user" in text
    assert not served


def test_a_warm_model_needs_no_permission(chat, monkeypatch):
    conn, pipeline, _by_id, _pages = chat
    monkeypatch.setattr(T, "_loaded_models", lambda: {VLM})
    served = []
    monkeypatch.setattr(
        demand, "serve",
        lambda *a, **k: (served.append(a), {"items": 7})[1])
    text, _hits, _rows = _ask(conn, {}, what="page_texts", file="A.pdf")
    assert served
    assert "7" in text


def test_confirming_pays_for_the_cold_model(chat, monkeypatch):
    conn, pipeline, _by_id, _pages = chat
    monkeypatch.setattr(T, "_loaded_models", lambda: set())
    served = []
    monkeypatch.setattr(
        demand, "serve",
        lambda *a, **k: (served.append(a), {"items": 2})[1])
    _ask(conn, {}, what="page_texts", file="A.pdf", confirm=True)
    assert served


# --- what it actually computes -------------------------------------------------

def test_it_computes_the_chain_and_says_which_tool_to_retry(chat):
    """A tool message that only states a fact leaves a model to guess, and its
    guess is to call the same tool again."""
    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    text, _hits, _rows = _ask(conn, {}, what="page_texts", file="A.pdf")
    assert "read_page" in text
    # The count is the work done, and it says so: "40 Posten berechnet" was
    # repeated as forty figures of a 40-page leaflet (2026-10-06).
    assert "NICHT die Zahl der Ergebnisse" in text
    assert statements.text_of(conn, content.PAGE, pages[0],
                              by_id["transcribe"]["step_key"]) != ""
    published = conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE step_key = ?",
        (by_id["project"]["step_key"],)).fetchone()[0]
    assert published == 2


def test_the_request_is_kept_under_who_asked(chat):
    """The rows are the ordinary ones; that an agent asked for them, for whom
    and in which run, is kept beside them (`demand.open_request`)."""
    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    T.tool_request_analysis(conn, {}, {"what": "page_texts", "file": "A.pdf"},
                            "de", user={"id": "7", "name": "carl"})
    row = conn.execute("SELECT via, asked_by, what, items FROM demands"
                       ).fetchone()
    assert tuple(row) == ("agent", "carl", "page_texts", 2)
    marked = {r[0] for r in conn.execute(
        "SELECT item_id FROM item_demands WHERE step_key = ?",
        (by_id["project"]["step_key"],))}
    assert marked == set(pages)


def test_one_page_is_one_page(chat):
    """The narrowing, through the surface a model touches: page 1 and not the
    report."""
    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    _ask(conn, {}, what="page_texts", file="A.pdf", page=1)
    rows = {r[0] for r in conn.execute(
        "SELECT item_id FROM item_text WHERE step_key = ?",
        (by_id["project"]["step_key"],))}
    assert rows == {pages[0]}


def test_a_second_demand_for_the_same_thing_computes_nothing(chat):
    """Why nothing has to be remembered about a demand: the rows are under the
    ordinary keys, so asking again is a SELECT. The holdings fill in over time
    exactly where somebody actually asks."""
    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    _ask(conn, {}, what="page_texts", file="A.pdf")
    reg = {}
    text, _hits, _rows = _ask(conn, reg, what="page_texts", file="A.pdf")
    assert T._DEMAND_SPENT not in reg      # it did not even count against the budget
    assert "A.pdf" in text


# --- which data state ---------------------------------------------------------

def test_a_closed_data_state_is_told_and_not_quietly_served(chat):
    """A result computed into a version this turn does not read is work nobody
    will ever see. A research pinned to another state is told so, and told not
    to try again."""
    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    adopted = int(runs.used_id(conn))
    text, _hits, _rows = T.tool_request_analysis(
        conn, {}, {"what": "page_texts", "file": "A.pdf"}, "de",
        run_id=adopted + 1)
    assert "abgeschlossen" in text
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE step_key = ?",
        (by_id["project"]["step_key"],)).fetchone()[0] == 0


def test_the_gpu_being_held_for_the_chat_is_said_not_waited_out(chat,
                                                                monkeypatch):
    """`models_paused` is a person having handed the compute to this very chat.
    Waiting for a brake somebody else set is not going to end, so it is a
    refusal with a name and an instruction not to retry.

    The crops are already cut here, so the only step the demand still owes is
    the one that LOOKS at them — which is what the brake is about.
    """
    from backend.data import app_settings

    conn, pipeline, by_id, pages = chat
    monkeypatch.setattr(T, "_loaded_models", lambda: {VLM})
    for index, page in enumerate(pages):
        testing.seed_figure(conn, 900 + index, page,
                            by_id["detect"]["step_key"])
        conn.execute(
            "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
            " target_id, outcome, created_at)"
            " VALUES (?,?,?, 'out', '2026-09-13T00:00:00Z')",
            (by_id["detect"]["step_key"], content.target_kind(content.PAGE),
             page))
    app_settings.set_setting("models_paused", "1", conn)
    conn.commit()

    text, _hits, _rows = _ask(conn, {}, what="figure_texts", file="A.pdf")
    assert "Chat" in text
    assert "nicht noch einmal" in text.lower()


# --- the same thing from the other side: the admin route ------------------------

class _Req:
    """Enough of a Request for a guard that is patched out anyway."""
    headers: dict = {}
    cookies: dict = {}


def _route(fn, *args):
    import backend.api.routes.pipelines as mod
    admin = mod.require_machine
    mod.require_machine = lambda *a, **k: {"username": "admin", "isAdmin": True}
    try:
        return fn(*args, _Req())
    finally:
        mod.require_machine = admin


def _body(**kw):
    from backend.api.models import DemandRequest
    return DemandRequest(**kw)


def test_the_route_prices_it_before_anybody_pays(chat, monkeypatch):
    """A button needs the same two numbers the agent needs: how much is open,
    and which models are not resident. `unknown` says the first is a FLOOR — how
    many crops cutting a page finds is not knowable before the page is cut.

    And it takes the SAME three words the tool takes. A surface that had to name
    `pdf/figure` would be a surface that knows which plugin is installed."""
    import backend.api.routes.pipelines as mod

    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    monkeypatch.setattr(mod.demand, "_loaded", lambda: set())
    out = _route(mod.api_demand_preview, _body(what="page_texts", file_id=1))
    assert out["items"] == 2
    assert out["needs_confirmation"] is False      # nothing in this chain is cold
    assert [s["node_id"] for s in out["steps"]] == ["divide", "transcribe",
                                                    "project"]


def test_the_route_refuses_a_cold_start_nobody_agreed_to(chat, monkeypatch):
    """Enforced HERE and not only where the question is asked: the agent holds
    this route too, and "ask before paying five minutes of GPU" is a rule about
    the resource, not about the dialog."""
    import backend.api.routes.pipelines as mod
    from fastapi import HTTPException

    conn, pipeline, by_id, pages = chat
    monkeypatch.setattr(mod.demand, "_loaded", lambda: set())
    with pytest.raises(HTTPException) as caught:
        _route(mod.api_demand, _body(what="page_texts", file_id=1))
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "cold_model"
    assert caught.value.detail["cold"] == [VLM]


def test_accepting_it_computes(chat, monkeypatch):
    import backend.api.routes.pipelines as mod

    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    monkeypatch.setattr(mod.demand, "_loaded", lambda: set())
    out = _route(mod.api_demand,
                 _body(what="page_texts", file_id=1, accept_cold=True))
    assert out["served"] is True and out["items"] == 2
    row = conn.execute("SELECT via, asked_by, items FROM demands").fetchone()
    assert tuple(row) == ("button", "admin", 2)


def test_the_route_narrows_to_one_page_by_its_number(chat, monkeypatch):
    """A person says "page 1" and the server resolves it the way the read tool
    does — off the address the type declares, off `items` rather than off the
    projection, because the whole point is that the text is not published
    yet."""
    import backend.api.routes.pipelines as mod

    conn, pipeline, by_id, pages = chat
    _transcribed(conn, by_id, pages)
    monkeypatch.setattr(mod.demand, "_loaded", lambda: set())
    out = _route(mod.api_demand_preview,
                 _body(what="page_texts", file_id=1, page=1))
    assert out["items"] == 1


def test_asking_for_a_page_that_is_not_there(chat):
    import backend.api.routes.pipelines as mod
    from fastapi import HTTPException

    conn = chat[0]
    with pytest.raises(HTTPException) as caught:
        _route(mod.api_demand_preview,
               _body(what="page_texts", file_id=1, page=99))
    assert caught.value.status_code == 404

"""Nothing leaves the house (2026-10-14).

"Safety gets a lot more important: no web search, no external agents any
more." The tool researches confidential customer reports for several
departments; every door out of the house was an exception that had to be
gated, logged and explained. They are gone, not switched off — and this file
pins that they stay gone:

  * the routes of the external research, the audit, the mandates, the web
    search and the literature search are not registered (404, not 401: there
    is nothing behind them);
  * a turn researches the reports, and nothing else: the fields that armed
    the web or the literature, named what a chat was about or continued an
    external release are not part of the request any more;
  * the agent's tools are the report tools — no web tool, no literature
    search, no external model;
  * no code or configuration names the literature service (its variables; an
    address of the house network is kept out by
    test_no_file_names_an_internal_host_or_a_colleague.py);
  * the model catalog never lists a cloud model, and a turn on one is
    refused before anything is sent.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.models import AgentRequest, ChatNodeIn, EvalRunConfigIn
from backend.i18n import t
from backend.services.agentgraph import tools as T

CLOUD = "gpt-oss:120b-cloud"


@pytest.fixture()
def client(db, sign_in):                                         # noqa: F811
    """Signed in, so a door that is gone answers as gone and not as locked
    by the login gate."""
    from backend.api import app
    with TestClient(app) as c:
        sign_in(c)
        yield c


# --- the doors are gone, not locked --------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("get", "/api/web"),
    ("get", "/api/agent/web-domains"),
    ("delete", "/api/agent/web-domains/example.org"),
    ("get", "/api/external/providers"),
    ("post", "/api/external/prepare"),
    ("post", "/api/external/context"),
    ("post", "/api/external/context/stream"),
    ("post", "/api/external/send"),
    ("post", "/api/external/chat"),
    ("get", "/api/external/jobs"),
    ("get", "/api/external/jobs/1"),
    ("get", "/api/external/audit"),
    ("get", "/api/external/spend"),
    ("post", "/api/external/corpus"),
    ("get", "/api/literature"),
])
def test_no_door_out_is_registered(client, method, path):
    assert getattr(client, method)(path).status_code in (404, 405), path


def test_no_registered_route_leads_out():
    from backend.api import app
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not [p for p in paths if p.startswith(("/api/external", "/api/web",
                                                  "/api/literature"))
                or "web-domains" in p]


def test_no_module_of_the_doors_is_left():
    import importlib
    for name in ("backend.services.external_llm", "backend.services.external_worker",
                 "backend.services.external_tools", "backend.services.websearch",
                 "backend.services.dossier", "backend.data.external_log",
                 "backend.data.mandates", "backend.data.web_domains",
                 "backend.api.routes.external", "backend.services.literature"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(name)


# --- what a request can say ------------------------------------------------------

def test_the_request_knows_no_door_out():
    assert not {"web_search", "allow_domain", "external_model", "literature",
                "holdings"} & set(AgentRequest.model_fields)
    assert "tool_groups" not in EvalRunConfigIn.model_fields
    # An older client that still says what to arm or what a chat is about is
    # read as a question over the reports — the fields are not kept.
    req = AgentRequest(question="Frage", literature=True, holdings="literature")
    assert not {"literature", "holdings"} & set(req.model_dump())
    assert "external" not in ChatNodeIn.model_fields


# --- the agent's tools ----------------------------------------------------------------

def _names(schemas: list[dict]) -> set[str]:
    return {s["function"]["name"] for s in schemas}


#: Every tool the agent is offered: the report tools, its notes, asking back.
REPORT_TOOLS = {"search", "search_document", "filter_reports", "find_figures",
                "read_page", "document_info", "request_analysis", "ask_user",
                "memory_write", "memory_read"}


@pytest.mark.parametrize("swarm", [False, True])
def test_no_tool_leads_out(swarm, monkeypatch):
    monkeypatch.setattr(T, "_live_filters", lambda conn=None: {})
    names = _names(T.tools_for(swarm=swarm))
    assert not {"web_search", "web_fetch", "external_research",
                "literature_search"} & names
    assert names == REPORT_TOOLS | ({"delegate"} if swarm else set())


@pytest.mark.parametrize("name", ["web_search", "literature_search"])
def test_a_model_that_names_a_tool_out_is_refused(name):
    text, count, rows = T.dispatch_readonly(
        {}, [], name, {"query": "x"}, None, "de")
    assert count == 0 and rows == []
    assert text == t("agent.tool.unknown", "de", name=name)


# --- the literature service is named nowhere --------------------------------------

ROOT = Path(__file__).resolve().parents[3]
#: Built from parts so that this file does not have to exempt itself.
LIT_ENV = "MPA_" + "LIT_"


def _tracked(*roots: str) -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "-z", *roots], cwd=ROOT,
                             check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [p for p in out.decode("utf-8").split("\0") if p]


def test_no_code_or_configuration_names_the_literature_service():
    """The literature search was removed, not switched off: no
    variable configures it and no egress rule lets a pod reach it."""
    found = {}
    for path in _tracked("python", "deploy", "tools", ".env.example"):
        file = ROOT / path
        if not file.is_file():
            continue                      # deleted in the working tree
        raw = file.read_bytes()
        if b"\0" in raw:
            continue                      # binary
        text = raw.decode("utf-8", errors="replace")
        lines = [line.strip() for line in text.splitlines()
                 if LIT_ENV in line]
        if lines:
            found[path] = lines
    assert found == {}


# --- the models ---------------------------------------------------------------------

def test_the_catalog_never_lists_a_cloud_model(monkeypatch):
    from backend.api.routes import models as M

    monkeypatch.setattr(M, "_in_use", lambda: set())
    entries = [{"name": n, "size_gb": 1, "loaded": False, "embedding": False,
                "capabilities": ["completion"], "vision": False}
               for n in ("qwen3:8b", CLOUD, "kimi-k2:1t-cloud")]
    split = M._split(entries)
    assert [e["name"] for e in split["models"]] == ["qwen3:8b"]


def test_a_turn_on_a_cloud_model_is_refused_at_the_route(client):
    res = client.post("/api/agent", json={"question": "Frage", "model": CLOUD,
                                          "lang": "de"})
    assert res.status_code == 400
    assert res.json()["detail"] == t("err.model.external", "de", model=CLOUD)


def test_the_engine_refuses_a_cloud_model_before_anything_is_sent(monkeypatch):
    pytest.importorskip("langgraph")
    from backend.services.agentgraph import engine as E

    monkeypatch.setattr(E, "_prewarm", lambda model, lang: pytest.fail(
        "a cloud model must not be woken"))
    with pytest.raises(RuntimeError) as err:
        list(E._wake(CLOUD, "de"))
    assert CLOUD in str(err.value)

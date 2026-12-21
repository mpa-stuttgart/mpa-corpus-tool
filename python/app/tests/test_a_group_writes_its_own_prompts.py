"""A group writes its own prompts (2026-10-21).

The tool serves every department of the MPA, and a group is a department:
what its research agent is told — the lead's standing instruction, a worker's,
the Stand's, the citation check's, the ledger's, the
progress line's, the narrator's, a picture's — is the group's to write, per
language. Most groups write one sentence about their holdings, which every
default carries as `{holdings}`.

The world: the first group "Allgemein", group A with carla (admin) and anna
(member), group B with bernd (admin).
"""
from __future__ import annotations

import pytest

from backend.services.agentgraph import research_prompts as RP

HOLDINGS_A = "Prüfberichte der Abteilung Holz und Bauteile; die Leser sind Bauingenieure"


@pytest.fixture()
def world(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth

    with TestClient(app) as client:
        root = sign_in(client, "root", admin=True)
        people = {"root": root["id"]}
        for name in ("anna", "bernd", "carla"):
            people[name] = auth.create_user(name, "lange-passphrase")["id"]
        groups = {}
        for name in ("A", "B"):
            res = client.post("/api/groups", json={"name": name})
            assert res.status_code == 200, res.text
            groups[name] = res.json()["id"]
        for who, group, role in (("carla", "A", "admin"), ("anna", "A", "member"),
                                 ("bernd", "B", "admin")):
            res = client.put(f"/api/groups/{groups[group]}/members/{people[who]}",
                             json={"role": role})
            assert res.status_code == 200, res.text
        yield {"client": client, "people": people, "groups": groups}


def _as(world, name):
    client = world["client"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={
        "username": name, "password": "lange-passphrase"})
    assert res.status_code == 200, res.text
    return client


def _url(world, group: str) -> str:
    return f"/api/groups/{world['groups'][group]}/prompts"


def test_the_page_lists_every_prompt_with_its_default(world):
    page = _as(world, "carla").get(_url(world, "A")).json()
    assert [p["key"] for p in page["prompts"]] == [p.key for p in RP.PROMPTS]
    lead = page["prompts"][0]
    assert lead["slug"] == "lead" and lead["fills"] == ["holdings", "max_steps"]
    assert lead["own"] == {"de": None, "en": None}
    # The default no longer names the round guard (2026-11-30: it is a runaway
    # guard, not a budget the model should plan for); a group's own text may.
    assert "{holdings}" in lead["default"]["de"] and "{max_steps}" not in lead["default"]["de"]
    # Shown in the form a group writes in: single braces.
    assert not any("{{" in p["default"][lang] for p in page["prompts"]
                   for lang in ("de", "en") if p["default"].get(lang))
    assert page["holdings"] == {"de": "", "en": ""}


def test_a_group_admin_writes_them_and_the_agent_is_told(world):
    from backend.services.agentgraph import engine as E

    a = world["groups"]["A"]
    own = "Du recherchierst für die Abteilung Holz.{holdings}\nHöchstens {max_steps} Runden."
    res = _as(world, "carla").put(_url(world, "A"), json={
        "holdings": {"de": HOLDINGS_A},
        "prompts": {"agent.system_prompt": {"de": own}}})
    assert res.status_code == 200, res.text
    page = res.json()
    assert page["holdings"]["de"] == HOLDINGS_A
    assert page["prompts"][0]["own"] == {"de": own, "en": None}

    told = E._system("de", a)
    assert told.startswith("Du recherchierst für die Abteilung Holz. Zum Bestand: "
                           + HOLDINGS_A + ".\nHöchstens ")
    assert "{" not in told.split("\n\n")[0]
    # Another prompt of the same group keeps the catalogue's text, with the
    # group's holdings in it.
    stand = RP.text("stand.system", "de", a)
    assert ("Zum Bestand: " + HOLDINGS_A + ".") in stand
    assert stand.startswith("Du führst den Stand")
    # English was not written: the catalogue's English, without holdings.
    assert "About the holdings" not in RP.text("stand.system", "en-US", a)
    # Group B, and no group, are told the catalogue's text.
    b = world["groups"]["B"]
    for group in (b, None):
        assert "Abteilung Holz" not in E._system("de", group)
        assert "Zum Bestand" not in E._system("de", group)


def test_only_who_manages_the_group_may(world):
    assert _as(world, "anna").get(_url(world, "A")).status_code == 403
    assert _as(world, "anna").put(_url(world, "A"), json={}).status_code == 403
    # A group one is not in does not exist for one.
    assert _as(world, "bernd").get(_url(world, "A")).status_code == 404
    assert _as(world, "root").get(_url(world, "A")).status_code == 200


def test_a_placeholder_the_prompt_does_not_fill_is_refused(world):
    client = _as(world, "carla")
    res = client.put(_url(world, "A"), json={
        "prompts": {"stand.system": {"de": "Stand für {max_steps} Runden"}}})
    assert res.status_code == 422
    assert "{max_steps}" in res.json()["detail"] and "{holdings}" in res.json()["detail"]
    # Braces that name nothing are the text's own: a JSON example needs no doubling.
    lead = 'Antworte mit {"reason": "..."}, höchstens {max_steps} Runden.'
    res = client.put(_url(world, "A"), json={"prompts": {"agent.system_prompt": {"de": lead}}})
    assert res.status_code == 200, res.text
    told = RP.text("agent.system_prompt", "de", world["groups"]["A"], max_steps=8)
    assert told == 'Antworte mit {"reason": "..."}, höchstens 8 Runden.'


def test_the_default_as_written_is_stored_as_none(world):
    client = _as(world, "carla")
    default = RP.default_text("verify.system", "de")
    res = client.put(_url(world, "A"), json={
        "prompts": {"verify.system": {"de": default, "en": "  "}}})
    assert res.status_code == 200
    verify = next(p for p in res.json()["prompts"] if p["key"] == "verify.system")
    assert verify["own"] == {"de": None, "en": None}


def test_the_side_calls_send_the_group_s_text(world, monkeypatch):
    """The Stand's fold is one of the calls made on a thread of its own: it
    reads the group the turn carried, not a request that is long gone."""
    from backend.services import llm
    from backend.services.agentgraph import stand as ST

    a = world["groups"]["A"]
    _as(world, "carla").put(_url(world, "A"), json={
        "prompts": {"stand.system": {"de": "Eigener Stand.{holdings}"}},
        "holdings": {"de": HOLDINGS_A}})
    asked = []

    def chat_raw(messages, **kw):
        asked.append(messages[0]["content"])
        return {"content": "FRAGE: x\nERKENNTNISSE:\n- nichts"}

    monkeypatch.setattr(llm, "chat_raw", chat_raw)
    from langchain_core.messages import AIMessage, HumanMessage
    ST.fold_once(None, [HumanMessage(content="Frage"), AIMessage(content="Antwort")],
                 "ai-1", "de", "klein", group=a)
    assert asked == ["Eigener Stand. Zum Bestand: " + HOLDINGS_A + "."]


def test_a_deleted_group_takes_its_prompts_along(world):
    a = world["groups"]["A"]
    _as(world, "carla").put(_url(world, "A"), json={"holdings": {"de": HOLDINGS_A}})
    assert RP.profile(a)["holdings"]["de"] == HOLDINGS_A
    root = _as(world, "root")
    assert root.delete(f"/api/groups/{a}").status_code == 200
    from backend.data import app_settings, connect
    conn = connect()
    try:
        assert app_settings.get_setting(f"{RP.SETTING}@{a}", conn) == ""
    finally:
        conn.close()


def test_every_prompt_is_sent_through_the_group():
    """A prompt looked up in its catalogue directly goes out as the default,
    whatever the group wrote, and with `{holdings}` in it unfilled."""
    import re
    from pathlib import Path

    backend = Path(RP.__file__).resolve().parents[2]
    keys = "|".join(re.escape(p.key) for p in RP.PROMPTS)
    direct = re.compile(r'\b(?:t|S)\(\s*"(' + keys + r')"')
    found = [f"{path.relative_to(backend)}: {m.group(1)}"
             for path in backend.rglob("*.py")
             if path.name != "research_prompts.py"
             for m in direct.finditer(path.read_text(encoding="utf-8"))]
    assert not found


def test_a_prompt_saved_without_the_description_keeps_it(world):
    """The description is written from the tab Settings (2026-12-14); a
    prompt saved from the tab Research does not send it, and must not
    write an empty or older one back."""
    a = world["groups"]["A"]
    carla = _as(world, "carla")
    carla.put(_url(world, "A"), json={"holdings": {"de": HOLDINGS_A}})
    res = carla.put(_url(world, "A"), json={
        "prompts": {"stand.system": {"de": "Eigener Stand.{holdings}"}}})
    assert res.status_code == 200, res.text
    assert res.json()["holdings"]["de"] == HOLDINGS_A
    assert RP.profile(a)["prompts"]["stand.system"]["de"] == "Eigener Stand.{holdings}"

"""The comparison lab's capability rules: strictly local (decision 2026-08-17,
for the whole tool since 2026-10-14).

Two layers under test. The CREATE route is the gate: a cloud candidate model
and a cloud judge are refused with a clear 400, and a column arms nothing —
it answers with the report tools, like every chat. The WORKER honours the same
line: a stored cloud
column fails its items with the reason instead of transmitting, and the judge
runs locally with the creator's guidance.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.data import evals
from backend.i18n import t
from backend.services import agentgraph, eval_judge, eval_worker

ADMIN = {"id": "u-admin", "username": "pruefer"}


@pytest.fixture(autouse=True)
def _worker_not_stopping():
    """The app lifespan of an earlier TestClient sets the worker's stop event
    on shutdown (production semantics). The direct `_pass()` calls here need
    it cleared, or every consume raises _WorkerStopping."""
    eval_worker._stop.clear()
    yield


# --- HTTP gate ------------------------------------------------------------

@pytest.fixture()
def client(db):     # noqa: F811
    from backend.api import app
    with TestClient(app) as c:
        yield c


def _sign_in_admin(client) -> None:
    res = client.post("/api/auth/register",
                      json={"username": "pruefer",
                            "password": "Pruefstand-2026!"})
    assert res.status_code == 200, res.text


def _upload_catalog(client) -> dict:
    body = "Frage\nWelche Berichte zum Reibschweißen gibt es?\n".encode()
    res = client.post("/api/eval/catalogs?filename=fragen.csv", content=body)
    assert res.status_code == 200, res.text
    return res.json()


def _create(client, catalog, **overrides):
    payload = {"catalog_id": catalog["id"], "name": "Nachtlauf",
               "configs": [{"model": "qwen3:32b"}], "lang": "de"}
    payload.update(overrides)
    return client.post("/api/eval/runs", json=payload)


def test_cloud_candidate_is_refused(client):
    _sign_in_admin(client)
    catalog = _upload_catalog(client)
    res = _create(client, catalog,
                  configs=[{"model": "kimi-k2:1t-cloud"}])
    assert res.status_code == 400
    assert res.json()["detail"] == t("err.model.external", "de",
                                     model="kimi-k2:1t-cloud")


def test_cloud_judge_is_refused(client):
    _sign_in_admin(client)
    catalog = _upload_catalog(client)
    res = _create(client, catalog, judge={"model": "gpt-oss:120b-cloud"})
    assert res.status_code == 400
    assert res.json()["detail"] == t("err.model.external", "de",
                                     model="gpt-oss:120b-cloud")


def test_a_column_arms_nothing(client):
    """An older page may still send what a column was armed with; it is not
    read, and the column comes back without it."""
    _sign_in_admin(client)
    catalog = _upload_catalog(client)
    res = _create(client, catalog,
                  configs=[{"model": "qwen3:32b", "tool_groups": ["literatur"]}])
    assert res.status_code == 200, res.text
    assert "tool_groups" not in res.json()["configs"][0]


def test_judge_guidance_travels_as_the_only_judge_option(client):
    _sign_in_admin(client)
    catalog = _upload_catalog(client)
    res = _create(client, catalog,
                  judge={"model": "qwen3:32b",
                         "guidance": "Normbezüge besonders gewichten."})
    assert res.status_code == 200, res.text
    run = res.json()
    assert run["judge_model"] == "qwen3:32b"
    assert run["options"]["judge"] == {
        "guidance": "Normbezüge besonders gewichten."}


# --- Worker: nothing leaves the house -------------------------------------

def test_a_cloud_column_fails_without_transmitting(db, monkeypatch):     # noqa: F811
    conn = db.connect()
    catalog = evals.create_catalog(
        conn, "Katalog", "fragen.csv",
        [{"question": "Was prüfte die MPA?", "ground_truth": None}], ADMIN)
    evals.create_run(
        conn, catalog["id"], "Altlauf",
        [{"label": "claude-sonnet-5 · Anthropic", "model": "claude-sonnet-5",
          "config_id": None, "config_name": None, "think": False,
          "provider": "anthropic", "effort": "high"}],
        None, {"lang": "de"}, ADMIN)

    def boom(*a, **kw):     # any agent/egress call would be a test failure
        raise AssertionError("nothing may run or leave for a cloud column")

    monkeypatch.setattr(agentgraph, "run_turn_events", boom)
    for _ in range(4):
        eval_worker._pass()

    item = evals.get_item(conn, conn.execute(
        "SELECT id FROM eval_items").fetchone()["id"])
    assert item["status"] == "error"
    assert item["error"] == t("eval.cloud_disabled_item", "de")
    conn.close()


# --- Judge: guidance stays, transport stays local -------------------------

def test_guidance_reaches_both_judge_prompts():
    seen = []

    def chat(messages, model, max_tokens):
        seen.append(messages[0]["content"])
        return '{"urteil": "richtig", "punkte": 90, "begruendung": "passt"}' \
            if len(seen) == 1 else '{"reihung": [1, 2], "begruendung": "ok"}'

    graded = eval_judge._grade(
        "Frage?", "Soll.", {"answer": "Antwort", "source_count": 2},
        "qwen3:32b", chat, "Normbezüge besonders gewichten.")
    assert graded["verdict"] == "richtig"
    ranking, _note = eval_judge._rank_once(
        "Frage?", [{"answer": "A", "source_count": 1},
                   {"answer": "B", "source_count": 0}],
        "qwen3:32b", chat, "Normbezüge besonders gewichten.")
    assert ranking == [0, 1]
    assert all("Normbezüge besonders gewichten." in s for s in seen)
    assert all(s.index("Normbezüge") > s.index("JSON") for s in seen)


def test_pg_dialect_returns_ids_for_eval_parents():
    """create_catalog/create_run read cur.lastrowid right after their INSERTs
    — under Postgres that only carries when the dialect layer appends
    RETURNING id (found missing 2026-08-17: the lab would have inserted
    children with NULL parents on the live backend)."""
    from backend.data.store import db_postgres as pg
    for table in ("eval_catalogs", "eval_runs", "eval_run_configs"):
        sql, returning = pg._prepare(
            f"INSERT INTO {table} (run_id) VALUES (?)", allow_returning=True)
        assert returning and sql.rstrip().endswith("RETURNING id"), table

"""The comparison lab's ledger: catalogs, runs, items, verdicts.

What these tests pin down: a run materializes exactly question x configuration
items and works them off configuration-major (the GPU loads each model once a
night); failures retry once and then become final; the blind order is stable
per question; votes are one per person and question; and the leaderboard adds
up from the raw rows, not from a counter that could drift.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.data import evals

QUESTIONS = [
    {"question": "Welche Berichte zum Reibschweißen von Kupfer gibt es?",
     "ground_truth": "Mindestens der Bericht 9012345."},
    {"question": "Wie wurde die Härteprüfung dokumentiert?",
     "ground_truth": None},
]

ADMIN = {"id": "u-admin", "username": "pruefer"}


def _catalog(conn):
    return evals.create_catalog(conn, "Nachtkatalog", "fragen.csv",
                                QUESTIONS, ADMIN)


def _run(conn, catalog, judge="qwen3:32b"):
    return evals.create_run(
        conn, catalog["id"], "Nachtlauf",
        [{"label": "qwen3:32b · Standard", "model": "qwen3:32b",
          "config_id": None, "config_name": "Standard", "think": True},
         {"label": "gpt-oss:120b · Advanced", "model": "gpt-oss:120b",
          "config_id": 2, "config_name": "Advanced", "think": True}],
        judge, {"lang": "de", "item_budget_s": 900}, ADMIN)


def test_run_materializes_question_x_configuration(db):     # noqa: F811
    conn = db.connect()
    run = _run(conn, _catalog(conn))
    assert run["items"]["total"] == 4
    assert run["items"]["pending"] == 4
    assert [c["label"] for c in run["configs"]] == \
        ["qwen3:32b · Standard", "gpt-oss:120b · Advanced"]
    assert run["judge_state"] == "pending"
    conn.close()


def test_items_come_configuration_major(db):     # noqa: F811
    conn = db.connect()
    run = _run(conn, _catalog(conn))
    order = []
    while True:
        item = evals.claim_item(conn, run["id"])
        if item is None:
            break
        order.append((item["model"], item["question"][:10]))
        evals.finish_item(conn, item["id"], answer="A", sources=[], steps=[],
                          stats={}, duration_s=1.0, thread_id=f"t{len(order)}")
    # All questions of the first configuration before the second one — the
    # night loads each model once, not once per question.
    assert [m for m, _ in order] == \
        ["qwen3:32b", "qwen3:32b", "gpt-oss:120b", "gpt-oss:120b"]
    assert evals.items_open(conn, run["id"]) == 0
    conn.close()


def test_failures_retry_once_then_become_final(db):     # noqa: F811
    conn = db.connect()
    run = _run(conn, _catalog(conn))
    item = evals.claim_item(conn, run["id"])
    assert evals.fail_item(conn, item["id"], "boom") is False   # back to pending
    again = evals.claim_item(conn, run["id"])
    assert again["id"] == item["id"]     # same item, next attempt
    assert evals.fail_item(conn, again["id"], "boom again") is True
    assert evals.get_item(conn, item["id"])["status"] == "error"
    conn.close()


def test_stale_running_items_return_to_pending(db):     # noqa: F811
    conn = db.connect()
    run = _run(conn, _catalog(conn))
    evals.claim_item(conn, run["id"])
    assert evals.release_stale_items(conn) == 1
    assert evals.get_run(conn, run["id"])["items"]["pending"] == 4
    conn.close()


def test_blind_order_is_stable_and_question_specific(db):     # noqa: F811
    a = evals.blind_order(7, 42, [10, 11, 12])
    assert a == evals.blind_order(7, 42, [12, 11, 10])
    assert sorted(a) == [10, 11, 12]


def test_one_vote_per_person_and_question(db):     # noqa: F811
    conn = db.connect()
    run = _run(conn, _catalog(conn))
    items = []
    while True:
        item = evals.claim_item(conn, run["id"])
        if item is None:
            break
        items.append(item)
        evals.finish_item(conn, item["id"], answer="Antwort", sources=[],
                          steps=[], stats={}, duration_s=2.0, thread_id="t")
    q_id = items[0]["question_id"]
    first = next(i for i in items if i["question_id"] == q_id)
    second = next(i for i in items
                  if i["question_id"] == q_id and i["id"] != first["id"])
    user = {"id": "u-review", "username": "ingenieurin"}
    evals.save_review(conn, run["id"], q_id, user, first["id"], "pick",
                      None, revealed=False)
    evals.save_review(conn, run["id"], q_id, user, second["id"], "pick",
                      "besser belegt", revealed=True)
    detail = evals.question_detail(conn, run["id"], q_id, user["id"])
    assert detail["my_review"]["best_item_id"] == second["id"]
    assert detail["my_review"]["revealed"] == 1
    assert len(detail["reviews"]) == 1     # an update, not a second vote
    conn.close()


def test_question_detail_blinds_and_reveals(db):     # noqa: F811
    conn = db.connect()
    run = _run(conn, _catalog(conn))
    while (item := evals.claim_item(conn, run["id"])) is not None:
        evals.finish_item(conn, item["id"], answer=f"Antwort {item['model']}",
                          sources=[{"no": 1, "file": "a.pdf", "page": 3}],
                          steps=[{"tool": "search", "count": 5}],
                          stats={"rounds": 2}, duration_s=3.0, thread_id="t")
    q_id = evals.questions_overview(conn, run["id"], None)[0]["id"]
    detail = evals.question_detail(conn, run["id"], q_id, "nobody")
    letters = [i["letter"] for i in detail["items"]]
    assert letters == ["A", "B"]
    # The blind block carries no configuration names; the reveal block does.
    assert "label" not in detail["items"][0]
    assert {v["label"] for v in detail["reveal"].values()} == \
        {"qwen3:32b · Standard", "gpt-oss:120b · Advanced"}
    conn.close()


def test_results_add_up_votes_judgments_and_pace(db):     # noqa: F811
    conn = db.connect()
    run = _run(conn, _catalog(conn))
    by_config: dict[str, list[dict]] = {}
    while (item := evals.claim_item(conn, run["id"])) is not None:
        evals.finish_item(conn, item["id"], answer="A", sources=[], steps=[],
                          stats={}, duration_s=4.0, thread_id="t")
        by_config.setdefault(item["model"], []).append(item)
    q1 = by_config["qwen3:32b"][0]["question_id"]
    fast = by_config["qwen3:32b"][0]
    big = next(i for i in by_config["gpt-oss:120b"]
               if i["question_id"] == q1)
    evals.replace_judgments(conn, run["id"], [
        {"question_id": q1, "item_id": fast["id"], "kind": "gt",
         "verdict": "teilweise", "score": 60.0, "rationale": "knapp"},
        {"question_id": q1, "item_id": big["id"], "kind": "gt",
         "verdict": "richtig", "score": 95.0, "rationale": "trifft das Soll"},
        {"question_id": q1, "item_id": None, "kind": "rank_note",
         "rationale": "120b ist präziser", "detail": {"passes": 2}},
    ], judge_model="qwen3:32b")
    evals.save_review(conn, run["id"], q1,
                      {"id": "u1", "username": "a"}, big["id"], "pick",
                      None, revealed=False)
    res = evals.results(conn, run["id"])
    big_row = next(c for c in res["configs"] if c["model"] == "gpt-oss:120b")
    fast_row = next(c for c in res["configs"] if c["model"] == "qwen3:32b")
    assert big_row["human_picks"] == 1 and fast_row["human_picks"] == 0
    assert big_row["gt"]["richtig"] == 1 and big_row["gt"]["avg_score"] == 95.0
    assert fast_row["gt"]["teilweise"] == 1
    # Human picked what the judge graded best -> agreement 1/1.
    assert res["agreement"] == {"n": 1, "matched": 1}
    assert res["reviewed_questions"] == 1
    conn.close()


def test_catalog_delete_refused_while_runs_reference_it(db):     # noqa: F811
    conn = db.connect()
    catalog = _catalog(conn)
    _run(conn, catalog)
    assert evals.delete_catalog(conn, catalog["id"]) is False
    conn.close()


# --- HTTP surface ---------------------------------------------------------

@pytest.fixture()
def client(db):     # noqa: F811
    from backend.api import app
    with TestClient(app) as c:
        yield c


def _sign_in_admin(client) -> None:
    """The first registered account is admin by bootstrap."""
    res = client.post("/api/auth/register",
                      json={"username": "pruefer",
                            "password": "Pruefstand-2026!"})
    assert res.status_code == 200, res.text


def test_eval_routes_require_sign_in(client):
    assert client.get("/api/eval/catalogs").status_code == 401
    assert client.get("/api/eval/runs").status_code == 401
    assert client.post("/api/eval/runs", json={
        "catalog_id": 1, "configs": [{"model": "qwen3:32b"}]}) \
        .status_code == 401


def _upload_catalog_and_start_run(client):
    csv_body = ("Frage;Soll-Antwort\n"
                "Welche Berichte zum Reibschweißen gibt es?;Bericht 9012345\n"
                "Wie lief die Härteprüfung?;\n").encode("utf-8")
    res = client.post("/api/eval/catalogs?filename=fragen.csv",
                      content=csv_body)
    assert res.status_code == 200, res.text
    catalog = res.json()
    assert catalog["question_count"] == 2 and catalog["gt_count"] == 1

    res = client.post("/api/eval/runs", json={
        "catalog_id": catalog["id"], "name": "Nachtlauf",
        "configs": [{"model": "qwen3:32b"},
                    {"model": "qwen3:32b", "think": False,
                     "label": "ohne Überlegung"}],
        "judge_model": "qwen3:32b", "item_budget_s": 600})
    assert res.status_code == 200, res.text
    run = res.json()
    assert run["items"]["total"] == 4
    assert run["options"]["item_budget_s"] == 600
    return run


def _finish_every_item(run_id):
    """Simulate the worker finishing the items."""
    from backend.data import connect
    conn = connect()
    while (item := evals.claim_item(conn, run_id)) is not None:
        evals.finish_item(conn, item["id"], answer="Antwort [Quelle 1]",
                          sources=[{"no": 1, "file": "9012345.pdf", "page": 2}],
                          steps=[], stats={}, duration_s=1.5, thread_id="t")
    conn.close()


def _review_first_question(client, run_id):
    questions = client.get(f"/api/eval/runs/{run_id}/questions").json()
    q = questions["questions"][0]
    detail = client.get(
        f"/api/eval/runs/{run_id}/questions/{q['id']}").json()
    assert [i["letter"] for i in detail["items"]] == ["A", "B"]
    pick = detail["items"][0]["item_id"]
    res = client.post(
        f"/api/eval/runs/{run_id}/questions/{q['id']}/review",
        json={"best_item_id": pick, "verdict": "pick"})
    assert res.status_code == 200
    assert res.json()["my_review"]["best_item_id"] == pick


def test_upload_create_review_and_export_roundtrip(client):
    _sign_in_admin(client)
    run = _upload_catalog_and_start_run(client)

    # Pause/resume/cancel steer between items.
    assert client.post(f"/api/eval/runs/{run['id']}/pause") \
        .json()["status"] == "paused"
    assert client.post(f"/api/eval/runs/{run['id']}/resume") \
        .json()["status"] == "running"

    # Simulate the worker finishing the items, then review one question.
    _finish_every_item(run["id"])
    _review_first_question(client, run["id"])

    res = client.get(f"/api/eval/runs/{run['id']}/results")
    assert res.status_code == 200
    assert sum(c["human_picks"] for c in res.json()["configs"]) == 1

    res = client.get(f"/api/eval/runs/{run['id']}/export.csv")
    assert res.status_code == 200
    assert "Konfiguration" in res.text and "Nachtlauf" not in res.text

    # A run that is still open refuses deletion; cancelled it goes.
    assert client.delete(f"/api/eval/runs/{run['id']}").status_code == 409
    client.post(f"/api/eval/runs/{run['id']}/cancel")
    assert client.delete(f"/api/eval/runs/{run['id']}").status_code == 200


def test_upload_refuses_bad_format_with_localized_detail(client):
    _sign_in_admin(client)
    res = client.post("/api/eval/catalogs?filename=fragen.docx&lang=de",
                      content=b"x")
    assert res.status_code == 400
    assert "CSV" in res.json()["detail"]


def test_create_run_validates_config_ids(client):
    _sign_in_admin(client)
    res = client.post("/api/eval/catalogs?filename=fragen.txt",
                      content="Wie wurde geschweißt?\n".encode("utf-8"))
    catalog = res.json()
    res = client.post("/api/eval/runs", json={
        "catalog_id": catalog["id"],
        "configs": [{"model": "qwen3:32b", "config_id": 999}]})
    assert res.status_code == 400

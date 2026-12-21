"""The local judge: grades against the ground truth, ranks without one.

chat_raw is faked throughout — what is under test is the judge's handling of
model output: tolerant JSON extraction, verdict normalization, the two-pass
ranking with its position swap and mean, and the rule that a pass in which
every call failed raises instead of quietly storing nothing.
"""
from __future__ import annotations

import json

import pytest

from backend.data import evals
from backend.services import eval_judge

ADMIN = {"id": "u-admin", "username": "pruefer"}


def test_json_block_survives_prose_and_trailing_commas():
    text = 'Gern, hier das Urteil: {"urteil": "richtig", "punkte": 90,} Ende.'
    assert eval_judge._json_block(text) == {"urteil": "richtig", "punkte": 90}
    assert eval_judge._json_block("kein json") is None


def test_grade_normalizes_verdicts_and_clamps_points(monkeypatch):
    monkeypatch.setattr(eval_judge, "chat_raw", lambda *a, **kw: {
        "content": '{"urteil": "Richtig", "punkte": 150, '
                   '"begruendung": "deckt alles ab"}'})
    graded = eval_judge._grade("Frage?", "Soll.", {
        "item_id": 1, "answer": "Antwort", "source_count": 2}, "judge")
    assert graded == {"verdict": "richtig", "score": 100.0,
                      "rationale": "deckt alles ab"}


def test_grade_falls_back_to_verdict_points_without_numbers(monkeypatch):
    monkeypatch.setattr(eval_judge, "chat_raw", lambda *a, **kw: {
        "content": '{"urteil": "teilweise", "punkte": "viele"}'})
    graded = eval_judge._grade("F?", "S.", {
        "item_id": 1, "answer": "A", "source_count": 0}, "judge")
    assert graded["score"] == 50.0


def _seeded_run(conn, questions):
    catalog = evals.create_catalog(conn, "Katalog", "fragen.csv",
                                   questions, ADMIN)
    run = evals.create_run(
        conn, catalog["id"], "Lauf",
        [{"label": "A", "model": "m-a", "config_id": None,
          "config_name": "Standard", "think": True},
         {"label": "B", "model": "m-b", "config_id": None,
          "config_name": "Standard", "think": True}],
        "judge-model", {"lang": "de"}, ADMIN)
    while (item := evals.claim_item(conn, run["id"])) is not None:
        evals.finish_item(conn, item["id"],
                          answer=f"Antwort von {item['model']}",
                          sources=[{"no": 1, "file": "a.pdf", "page": 1}],
                          steps=[], stats={}, duration_s=1.0, thread_id="t")
    return run


def test_ranking_swaps_positions_and_averages_the_ranks(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _seeded_run(conn, [{"question": "Wie lief die Prüfung ab?",
                              "ground_truth": None}])
    seen_orders = []

    def fake_chat(messages, **kw):
        user = messages[1]["content"]
        # Record which answer came first in the presented order.
        seen_orders.append(user.index("m-a") < user.index("m-b"))
        # The judge always prefers the FIRST presented answer — the position
        # swap turns that bias into a tie of mean ranks (1.5 each).
        return {"content": '{"reihung": [1, 2], '
                           '"begruendung": "Antwort 1 ist präziser."}'}

    monkeypatch.setattr(eval_judge, "chat_raw", fake_chat)
    rows = eval_judge.judge_run(conn, run["id"], "judge-model", "de")

    assert seen_orders == [seen_orders[0], not seen_orders[0]]   # swapped
    note = next(r for r in rows if r["kind"] == "rank_note")
    assert note["detail"]["disagreement"] is True
    assert "weichen" in note["rationale"]    # the appended disagree hint (de)
    ranks = [r for r in rows if r["kind"] == "rank"]
    assert {r["score"] for r in ranks} == {1.5}
    conn.close()


def test_ground_truth_questions_are_graded_per_answer(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _seeded_run(conn, [{"question": "Welche Berichte gibt es?",
                              "ground_truth": "Bericht 9012345."}])

    def fake_chat(messages, **kw):
        good = "m-a" in messages[1]["content"]
        return {"content": json.dumps({
            "urteil": "richtig" if good else "falsch",
            "punkte": 95 if good else 10,
            "begruendung": "geprüft"})}

    monkeypatch.setattr(eval_judge, "chat_raw", fake_chat)
    rows = eval_judge.judge_run(conn, run["id"], "judge-model", "de")
    evals.replace_judgments(conn, run["id"], rows, "judge-model")

    res = evals.results(conn, run["id"])
    by_model = {c["model"]: c for c in res["configs"]}
    assert by_model["m-a"]["gt"]["avg_score"] == 95.0
    assert by_model["m-b"]["gt"]["falsch"] == 1
    conn.close()


def test_a_single_answer_has_nothing_to_rank(db, monkeypatch):  # noqa: F811
    conn = db.connect()
    catalog = evals.create_catalog(
        conn, "K", None, [{"question": "Wie lief die Prüfung?",
                           "ground_truth": None}], ADMIN)
    run = evals.create_run(conn, catalog["id"], "L",
                           [{"label": "A", "model": "m-a", "config_id": None,
                             "config_name": "S", "think": True}],
                           "judge-model", {}, ADMIN)
    item = evals.claim_item(conn, run["id"])
    evals.finish_item(conn, item["id"], answer="A", sources=[], steps=[],
                      stats={}, duration_s=1.0, thread_id="t")

    def explode(*a, **kw):
        raise AssertionError("no judge call expected")

    monkeypatch.setattr(eval_judge, "chat_raw", explode)
    assert eval_judge.judge_run(conn, run["id"], "judge-model", "de") == []
    conn.close()


def test_all_calls_unusable_raises_instead_of_storing_silence(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _seeded_run(conn, [{"question": "Wie lief die Prüfung ab?",
                              "ground_truth": None}])
    monkeypatch.setattr(eval_judge, "chat_raw",
                        lambda *a, **kw: {"content": "kein json weit und breit"})
    with pytest.raises(RuntimeError):
        eval_judge.judge_run(conn, run["id"], "judge-model", "de")
    conn.close()

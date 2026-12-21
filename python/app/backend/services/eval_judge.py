"""The local judge of the comparison lab — grades and rankings, no cloud.

Two procedures, chosen per question by whether the catalog carries an
expected answer:

  * Ground-truth grading — one call per answer: verdict richtig | teilweise |
    falsch, points 0..100, a short rationale. Scales linearly with the items.
  * Listwise ranking — the answers of one question in ONE call, best first
    (the RankGPT pattern rerank.py already uses), run twice with the order
    reversed against position bias. Pairwise duels would cost k·(k−1) calls
    per question — at eight configurations a second night just for verdicts.

The judge sees the answers in the same blind order as the human reviewers
(numbered, no configuration names), so its rationale reads against the same
letters. Prompts are German like every other house prompt — the corpus and
the models are, and a translation would be a behaviour change.

All calls go through services.llm (native Ollama / local compat services):
the judge is structurally local — a cloud model name would simply not
resolve.
"""
from __future__ import annotations

import json
import logging
import re

from mpa_corpus import sampling as sampler

from backend.data import evals
from backend.i18n import t
from backend.services.llm import chat_raw

_log = logging.getLogger("backend.services.eval_judge")

# Answers are trimmed for the judge's context (16k ctx, k answers + prompt).
ANSWER_CHARS = 2000
GT_MAX_TOKENS = 700
RANK_MAX_TOKENS = 900

GT_SYSTEM = (
    "Du bist strenger fachlicher Prüfer der MPA Stuttgart. Du vergleichst die Antwort eines Recherche-Assistenten "
    "mit einer Soll-Antwort. Beurteile AUSSCHLIESSLICH den fachlichen "
    "Gehalt: Deckt die Antwort die Kernaussagen der Soll-Antwort ab? "
    "Widerspricht sie ihr? Stil, Länge und Formulierung spielen keine "
    "Rolle; zusätzliche korrekte Information ist kein Fehler, erfundene "
    "oder falsche Aussagen sind einer. Antworte AUSSCHLIESSLICH mit einem "
    "JSON-Objekt: {\"urteil\": \"richtig\" | \"teilweise\" | \"falsch\", "
    "\"punkte\": 0-100, \"begruendung\": \"ein bis drei Sätze\"}.")

RANK_SYSTEM = (
    "Du bist unabhängiger fachlicher Gutachter der MPA Stuttgart. Du "
    "vergleichst mehrere Antworten verschiedener Recherche-Systeme auf "
    "dieselbe Frage über das Prüfberichts-Archiv und reihst sie von der "
    "besten zur schlechtesten. Kriterien in dieser Reihenfolge: "
    "1. fachliche Korrektheit, 2. Belegbarkeit (nennt die Antwort konkrete "
    "Berichte und Seiten als Quellen), 3. Vollständigkeit, 4. Präzision. "
    "Antworte AUSSCHLIESSLICH mit einem JSON-Objekt: "
    "{\"reihung\": [Antwort-Nummern, beste zuerst], "
    "\"begruendung\": \"zwei bis vier Sätze\"}.")

# The run creator's additional criteria, appended to BOTH system prompts.
# Subordinate on purpose: guidance refines the reading, it must not replace
# the JSON contract or the criteria order the parsers and tallies rely on.
GUIDANCE_NOTE = (
    "\n\nZusätzliche Vorgaben des Anlegers für dieses Urteil (nachrangig zu "
    "den Kriterien und dem Antwortformat oben): {guidance}")

_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)
_VERDICTS = {"richtig": "richtig", "correct": "richtig",
             "teilweise": "teilweise", "partial": "teilweise",
             "partially": "teilweise", "falsch": "falsch",
             "incorrect": "falsch", "wrong": "falsch"}


class JudgeStopped(Exception):
    """The worker is shutting down — leave the pass resumable, not failed."""


def _json_block(text: str) -> dict | None:
    """The first {...} block of a model answer, with the one repair that
    covers most local-model slips (trailing commas)."""
    m = _JSON_RE.search(text or "")
    if not m:
        return None
    raw = m.group(0)
    for candidate in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


def _trim(answer: str) -> str:
    answer = (answer or "").strip()
    if len(answer) > ANSWER_CHARS:
        return answer[:ANSWER_CHARS] + " …[gekürzt]"
    return answer


def _local_chat(messages: list[dict], model: str, max_tokens: int) -> str:
    """The default judge transport — services.llm, structurally local."""
    # A judge wants the same verdict on the same pair, which is what
    # `temperature=0.0` was here for. It buys that with `argmax`, and `argmax`
    # is a fixed point: the one setting under which a model that starts
    # repeating itself cannot stop. The structured preset buys the same
    # property a different way — a `min_p` floor with barely any temperature
    # above it, and a seed derived from the prompt, so the same pair still
    # decodes the same way (`mpa_corpus.sampling`).
    from backend.data.usage import record
    with record.spending(record.EVAL):
        msg = chat_raw(messages, model=model, think=False,
                       sampling=sampler.STRUCTURED, max_tokens=max_tokens)
    return msg.get("content") or ""


def _system_with(base: str, guidance: str | None) -> str:
    guidance = (guidance or "").strip()
    return base + (GUIDANCE_NOTE.format(guidance=guidance) if guidance else "")


def _grade(question: str, ground_truth: str, item: dict, model: str,
           chat=_local_chat, guidance: str | None = None) -> dict | None:
    user = (f"Frage: {question}\n\n"
            f"Soll-Antwort:\n{ground_truth}\n\n"
            f"Antwort des Assistenten "
            f"({item['source_count']} Belegstellen):\n"
            f"{_trim(item['answer'])}\n\nDein Urteil als JSON:")
    content = chat([{"role": "system",
                     "content": _system_with(GT_SYSTEM, guidance)},
                    {"role": "user", "content": user}],
                   model, GT_MAX_TOKENS)
    payload = _json_block(content)
    if not payload:
        return None
    verdict = _VERDICTS.get(str(payload.get("urteil") or
                                payload.get("verdict") or "").strip().lower())
    if verdict is None:
        return None
    try:
        score = max(0.0, min(100.0, float(payload.get("punkte")
                                          if payload.get("punkte") is not None
                                          else payload.get("score"))))
    except (TypeError, ValueError):
        score = {"richtig": 100.0, "teilweise": 50.0, "falsch": 0.0}[verdict]
    rationale = str(payload.get("begruendung") or payload.get("rationale")
                    or "").strip() or None
    return {"verdict": verdict, "score": score, "rationale": rationale}


def _rank_once(question: str, ordered: list[dict], model: str,
               chat=_local_chat,
               guidance: str | None = None) -> tuple[list[int] | None, str]:
    """One listwise pass over the answers in the given order. Returns the
    ranking as positions into `ordered` (0-based, best first) plus the
    rationale — or (None, "") when the answer was unusable."""
    lines = [f"Frage: {question}\n"]
    for i, item in enumerate(ordered, start=1):
        lines.append(f"Antwort {i} ({item['source_count']} Belegstellen):\n"
                     f"{_trim(item['answer'])}\n")
    lines.append(f"Reihe die {len(ordered)} Antworten als JSON "
                 "(beste zuerst).")
    content = chat([{"role": "system",
                     "content": _system_with(RANK_SYSTEM, guidance)},
                    {"role": "user", "content": "\n".join(lines)}],
                   model, RANK_MAX_TOKENS)
    payload = _json_block(content)
    if not payload:
        return None, ""
    rationale = str(payload.get("begruendung") or payload.get("rationale")
                    or "").strip()
    seen: set[int] = set()
    ranking: list[int] = []
    for value in payload.get("reihung") or payload.get("ranking") or []:
        try:
            no = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= no <= len(ordered) and no not in seen:
            seen.add(no)
            ranking.append(no - 1)
    if len(ranking) != len(ordered):
        # Robustness borrowed from rerank._ranking: numbers anywhere in the
        # text still make a usable order — but only a COMPLETE one ranks.
        return None, rationale
    return ranking, rationale


def _rank_question(run_id: int, q: dict, model: str, lang: str,
                   chat=_local_chat,
                   guidance: str | None = None) -> list[dict]:
    """Two listwise passes (second with reversed order) -> one `rank` row per
    item (score = mean rank, 1 = best) + one `rank_note` row carrying the
    rationale and both pass orders."""
    order = evals.blind_order(run_id, q["question_id"],
                              [i["item_id"] for i in q["items"]])
    by_id = {i["item_id"]: i for i in q["items"]}
    first = [by_id[i] for i in order]
    second = list(reversed(first))

    ranks: dict[int, list[int]] = {i["item_id"]: [] for i in q["items"]}
    passes: list[list[int]] = []
    rationale = ""
    for ordered in (first, second):
        ranking, note = _rank_once(q["question"], ordered, model, chat,
                                   guidance)
        if ranking is None:
            continue
        passes.append([ordered[pos]["item_id"] for pos in ranking])
        rationale = rationale or note
        for rank, pos in enumerate(ranking, start=1):
            ranks[ordered[pos]["item_id"]].append(rank)
    if not passes:
        return []

    disagreement = len(passes) == 2 and passes[0] != passes[1]
    if disagreement:
        suffix = t("eval.judge.disagree", lang)
        rationale = f"{rationale} {suffix}".strip() if rationale else suffix
    rows: list[dict] = [{
        "question_id": q["question_id"], "item_id": None, "kind": "rank_note",
        "rationale": rationale or None,
        "detail": {"passes": passes, "disagreement": disagreement}}]
    for item_id, rank_list in ranks.items():
        if not rank_list:
            continue
        rows.append({"question_id": q["question_id"], "item_id": item_id,
                     "kind": "rank",
                     "score": round(sum(rank_list) / len(rank_list), 2)})
    return rows


def judge_run(conn, run_id: int, model: str, lang: str,
              should_stop=None, chat=None,
              guidance: str | None = None) -> list[dict]:
    """All verdict rows of one judge pass. Questions with a ground truth are
    graded per answer; the rest are ranked listwise (two or more answers —
    a single answer has nothing to be ranked against). Per-question failures
    are logged and skipped; a pass in which EVERY call failed raises, so the
    run shows a judge error instead of quietly empty verdicts.

    `chat` is the transport — the local one unless a test injects another.
    `guidance` is the creator's additional criteria (see GUIDANCE_NOTE)."""
    chat = chat or _local_chat
    targets = evals.judge_targets(conn, run_id)
    rows: list[dict] = []
    attempted = succeeded = 0
    for q in targets:
        if should_stop and should_stop():
            raise JudgeStopped()
        try:
            if q["ground_truth"]:
                for item in q["items"]:
                    attempted += 1
                    graded = _grade(q["question"], q["ground_truth"], item,
                                    model, chat, guidance)
                    if graded is None:
                        _log.warning("judge: unusable grade for item %s",
                                     item["item_id"])
                        continue
                    succeeded += 1
                    rows.append({"question_id": q["question_id"],
                                 "item_id": item["item_id"], "kind": "gt",
                                 **graded})
            elif len(q["items"]) >= 2:
                attempted += 1
                ranked = _rank_question(run_id, q, model, lang, chat,
                                        guidance)
                if not ranked:
                    _log.warning("judge: unusable ranking for question %s",
                                 q["question_id"])
                    continue
                succeeded += 1
                rows.extend(ranked)
        except JudgeStopped:
            raise
        except Exception:
            _log.exception("judge: question %s failed", q["question_id"])
            attempted += 1
    if attempted and not succeeded:
        raise RuntimeError("judge produced no usable verdict "
                           f"({attempted} attempts, model {model})")
    return rows

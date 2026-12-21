"""Which sentences of a cited passage carry a claim.

A click on `[Quelle N]` used to paint the SEARCH WORDS over the page: the terms
the retrieval matched on (`sources.register(matches=)`), which are the words of
whatever query found the page, not the words of the sentence the answer rests
on. A person checking "Rm lag bei 235 MPa [Quelle 4]" saw every "Rm" on the
page lit up and had to find the 235 themselves (2026-09-26: "wenn ich
auf die Quelle einer Aussage klicke, muss genau das hervorgehoben werden, was
im Chat behauptet wird").

So the claim travels with the click. The browser sends the sentence around the
clicked number; this module reads the cited item's text (`item_text`, every
reading of it) and ranks its sentences against the claim. What comes back is
VERBATIM text of the item, which the viewer paints where it finds it — the same
loose matching a quoted sentence already goes through.

Ranking is by the cross-encoder first (2026-11-29): one call of the house's
text reranker scores every sentence against the claim, told to check that the
sentence states the claim with the same value (`rerank.instructed`). Its
scores are probabilities, so "no sentence of this passage carries the claim"
is an answer it can give: below SUPPORT_MIN nothing is painted, the response
says `unsupported`, and the viewer falls back to what it painted before. The
lexical bonus breaks ties between sentences it judges alike. Where no
reranker is served, or it does not answer within RERANK_TIMEOUT_S (a click
must not wait for a cold model), the earlier ranking answers: dense — the
claim and the sentences through the corpus's embed model, cosine — plus a
bonus for every NUMBER of the claim a sentence repeats (a measured value is
what a test-report claim is about, and two sentences about the same property
differ exactly there) and a smaller one for shared word stems; without the
embedder too, the lexical part alone. The response says which (`method`).

Measured 2026-11-29 on the house reranker: a sentence that states the claim
scored 0.99; sentences on another value of the same property 0.10-0.48 with
the instruction (0.67 without it); a claim nothing on the page states 0.17
at most; a contradicted one ("200 °C" against "room temperature") 0.03.

Nothing here decides whether the claim is TRUE. It points at the best
candidates in the one passage the answer cited; judging them stays with the
person reading.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Callable, Sequence

import numpy as np
from mpa_corpus.spelling import spell

_log = logging.getLogger(__name__)

#: At most this many sentences come back; the viewer paints each.
MAX_SENTENCES = 3
#: A further sentence joins the best one only when it scores this close.
JOIN_MARGIN = 0.04
#: Sentences shorter than this (after trimming) are merged into a neighbour:
#: a fragment like "z. B." or "Tab. 3" is no evidence on its own.
MIN_SENTENCE_CHARS = 25
#: A "sentence" longer than this is a table or a list run together; it is cut
#: at line breaks, then at this length, so a highlight stays a highlight.
MAX_SENTENCE_CHARS = 400
#: Upper bound on sentences ranked per item (a whole report page is ~60).
MAX_CANDIDATES = 200
#: Seconds the embedder gets before the lexical ranking answers alone.
EMBED_TIMEOUT_S = 8
#: Weights of the lexical bonus on top of the cosine.
NUMBER_WEIGHT = 0.25
STEM_WEIGHT = 0.15
#: Seconds the reranker gets before the dense ranking answers instead.
RERANK_TIMEOUT_S = 8
#: Below this cross-encoder score no sentence carries the claim, and none
#: is painted.
SUPPORT_MIN = 0.5
#: How much of the lexical bonus breaks ties between reranked sentences —
#: small enough that it never lifts one over a clearly better judgement.
RERANK_TIE_WEIGHT = 0.1
#: The task the reranker is told (`rerank.instructed`), in the language of
#: the holdings.
RERANK_INSTRUCTION = "Prüfe, ob der Satz die Aussage mit demselben Wert belegt"

_CITATION = re.compile(r"\[(?:Quelle\s+)?\d+(?:[^\]]{0,40})\]", re.I)
_MARKDOWN = re.compile(r"[*_`#>|]+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
#: Words a sentence break must not follow: German abbreviations that end in a
#: full stop, and single letters ("z. B.", "S. 12").
_ABBREV = {"z", "b", "bzw", "ca", "vgl", "nr", "s", "abb", "tab", "u", "a",
           "d", "h", "o", "ggf", "inkl", "max", "min", "mind", "dipl", "ing",
           "dr", "prof", "st", "etc", "evtl", "zzgl", "bspw", "usw", "gem",
           "e", "g", "i", "fig", "no", "approx", "resp"}
_BREAK = re.compile(r"(?<=[.!?;])\s+(?=[\"„(\[]?[A-ZÄÖÜ0-9])")
_STOP = {"und", "oder", "der", "die", "das", "den", "dem", "des", "ein", "eine",
         "einer", "eines", "einem", "einen", "mit", "von", "für", "auf", "bei",
         "ist", "sind", "wird", "werden", "wurde", "wurden", "nicht", "auch",
         "als", "aus", "nach", "über", "unter", "zum", "zur", "sich", "dass",
         "the", "and", "for", "with", "was", "were", "are", "this", "that",
         "quelle", "laut", "sowie", "durch", "kann", "können", "hat", "haben"}
_ENDINGS = ("ungen", "ung", "en", "er", "es", "em", "e", "n", "s")


def clean_claim(claim: str) -> str:
    """The claim as prose: citation brackets and markdown marks removed."""
    text = _CITATION.sub(" ", claim or "")
    text = _MARKDOWN.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def _ends_with_abbrev(chunk: str) -> bool:
    words = re.findall(r"[^\W\d_]+", chunk[-12:], re.UNICODE)
    return bool(words) and chunk.rstrip().endswith(".") \
        and words[-1].lower() in _ABBREV


def _cut_long(sentence: str) -> list[str]:
    if len(sentence) <= MAX_SENTENCE_CHARS:
        return [sentence]
    out: list[str] = []
    for line in re.split(r"\s*\n\s*", sentence):
        while len(line) > MAX_SENTENCE_CHARS:
            cut = line.rfind(" ", 0, MAX_SENTENCE_CHARS)
            cut = cut if cut > MAX_SENTENCE_CHARS // 2 else MAX_SENTENCE_CHARS
            out.append(line[:cut])
            line = line[cut:].lstrip()
        if line:
            out.append(line)
    return out


def sentences(text: str) -> list[str]:
    """The sentences of a passage, verbatim, in order.

    Split at a full stop, question or exclamation mark or semicolon followed by
    a capital or a digit, never after a known abbreviation; also at blank lines
    and list or heading breaks. Fragments are merged into their predecessor,
    over-long runs cut. Whitespace inside a sentence is collapsed — the viewer
    matches loosely across whitespace anyway."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-•*]|\d+[.)])\s)", text or ""):
        pending = ""
        for piece in _BREAK.split(block):
            pending = f"{pending} {piece}" if pending else piece
            if _ends_with_abbrev(pending):
                continue
            out.extend(_cut_long(pending.strip()))
            pending = ""
        if pending.strip():
            out.extend(_cut_long(pending.strip()))
    merged: list[str] = []
    for s in (re.sub(r"\s+", " ", s).strip() for s in out):
        if not s:
            continue
        if merged and len(s) < MIN_SENTENCE_CHARS:
            merged[-1] = f"{merged[-1]} {s}"
        else:
            merged.append(s)
    if len(merged) > 1 and len(merged[0]) < MIN_SENTENCE_CHARS:
        merged[1] = f"{merged[0]} {merged[1]}"
        merged.pop(0)
    return merged


def _stem(word: str) -> str:
    word = word.lower()
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[:-len(ending)]
    return word


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text) if w.lower() not in _STOP}


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in _NUMBER.findall(text)}


def lexical_scores(claim: str, candidates: Sequence[str]) -> list[float]:
    """Share of the claim's numbers and stems each sentence repeats, weighted."""
    c_nums, c_stems = _numbers(claim), _stems(claim)
    scores = []
    for s in candidates:
        num = (len(c_nums & _numbers(s)) / len(c_nums)) if c_nums else 0.0
        stem = (len(c_stems & _stems(s)) / len(c_stems)) if c_stems else 0.0
        scores.append(NUMBER_WEIGHT * num + STEM_WEIGHT * stem)
    return scores


def _readings(conn, item_type: str, item_id: int) -> list[str]:
    """Every reading of the item, the text first, then the maker's label.

    All step keys: which pipeline's reading the viewer's text layer matches is
    not known here, and a sentence from a reading the viewer cannot find is
    simply not painted there — the next candidate is."""
    rows = conn.execute(
        "SELECT text, label FROM item_text WHERE item_type = ? AND item_id = ?"
        " ORDER BY step_key", (item_type, int(item_id))).fetchall()
    seen: set[str] = set()
    out: list[str] = []
    for row in rows:
        for value in (row["text"], row["label"]):
            value = (value or "").strip()
            if value and value not in seen:
                seen.add(value)
                out.append(value)
    return out


Embedder = Callable[[list[str]], list[np.ndarray]]
#: (claim, sentences) -> one cross-encoder score per sentence.
Scorer = Callable[[str, list[str]], list[float]]


def within(seconds: float, fn, *args):
    """`fn(*args)`, or TimeoutError after `seconds` of wall clock. A click
    must not wait for a cold model, and the request timeout of a model call
    is no bound: the host's model door wakes a sleeping service first and
    waits for it (`llm.ensure_awake`) — a citation click hung for as long as
    the embedding service took to come up (found 2026-11-29, in a test). The
    call goes on on its daemon thread and is forgotten."""
    out: dict = {}

    def run() -> None:
        try:
            out["value"] = fn(*args)
        except BaseException as exc:   # noqa: BLE001 — handed to the caller
            out["error"] = exc

    worker = threading.Thread(target=run, name="evidence-model", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise TimeoutError(f"no answer within {seconds} s")
    if "error" in out:
        raise out["error"]
    return out["value"]


def _embed(texts: list[str]) -> list[np.ndarray]:
    from mpa_corpus.embed import embed_texts
    query, *passages = texts
    return (embed_texts([query], role="query", timeout=EMBED_TIMEOUT_S)
            + embed_texts(passages, role="passage", timeout=EMBED_TIMEOUT_S))


def _default_embedder(texts: list[str]) -> list[np.ndarray]:
    return within(EMBED_TIMEOUT_S, _embed, texts)


def _default_scorer(claim: str, candidates: list[str]) -> list[float]:
    """The house reranker on (claim, sentence) pairs — raises where none is
    served or it does not answer in time."""
    from backend.data.configs import reranker_of
    from backend.services import rerank

    model = reranker_of({})
    if not model:
        raise RuntimeError("no reranker is served")
    return within(RERANK_TIMEOUT_S, rerank.score, model,
                  rerank.instructed(RERANK_INSTRUCTION, claim), candidates,
                  RERANK_TIMEOUT_S)


def rank(claim: str, candidates: Sequence[str],
         embed: Embedder | None = None,
         scorer: Scorer | None | bool = None) -> tuple[list[float], str]:
    """Scores for each candidate and the method that produced them:
    `rerank` (cross-encoder, `scorer`; False skips it), else `dense`, else
    `lexical`."""
    lexical = lexical_scores(claim, candidates)
    if scorer is not False:
        try:
            judged = (scorer or _default_scorer)(claim, list(candidates))
            return ([float(j) + RERANK_TIE_WEIGHT * lx
                     for j, lx in zip(judged, lexical)], "rerank")
        except Exception:   # noqa: BLE001 — no reranker, or a cold one
            _log.info("evidence: reranker unavailable, ranking by embedding",
                      exc_info=True)
    try:
        vectors = (embed or _default_embedder)([claim, *candidates])
        q = np.asarray(vectors[0], dtype=np.float32)
        dense = [float(np.dot(q, np.asarray(v, dtype=np.float32)))
                 for v in vectors[1:]]
        return [d + lx for d, lx in zip(dense, lexical)], "dense"
    except Exception:   # noqa: BLE001 — a cold or absent embedder is expected
        _log.warning("evidence: embedder unavailable, ranking lexically",
                     exc_info=True)
        return lexical, "lexical"


def pick(candidates: Sequence[str], scores: Sequence[float],
         floor: float = 0.0) -> list[str]:
    """The best sentence, and those scoring within `JOIN_MARGIN` of it, in the
    order they stand in the passage — none where the best is not above
    `floor`."""
    if not candidates:
        return []
    best = max(scores)
    if best <= floor:
        return []
    order = sorted(range(len(candidates)), key=lambda i: -scores[i])
    chosen = [i for i in order[:MAX_SENTENCES]
              if scores[i] >= best - JOIN_MARGIN]
    return [candidates[i] for i in sorted(chosen)]


def locate(conn, item_type: str, item_id: int, claim: str,
           embed: Embedder | None = None,
           scorer: Scorer | None | bool = None) -> dict:
    """The sentences of one cited item that best carry `claim`.

    Returns the sentences with counts and timings for each phase, so the
    reader of a response can see what was looked at and how it was ranked;
    `unsupported` where the cross-encoder found no sentence that states the
    claim (`SUPPORT_MIN`) — the viewer then paints what it did before."""
    t0 = time.perf_counter()
    prose = clean_claim(spell(claim))
    readings = _readings(conn, item_type, item_id)
    candidates: list[str] = []
    seen: set[str] = set()
    for reading in readings:
        for s in sentences(reading):
            key = re.sub(r"\W+", "", s.lower())
            if key and key not in seen:
                seen.add(key)
                candidates.append(s)
    candidates = candidates[:MAX_CANDIDATES]
    t_split = time.perf_counter()
    if not prose or not candidates:
        return {"sentences": [], "method": "none", "readings": len(readings),
                "candidates": len(candidates),
                "ms": {"split": round((t_split - t0) * 1000, 1), "rank": 0.0}}
    scores, method = rank(prose, candidates, embed, scorer)
    floor = SUPPORT_MIN if method == "rerank" else 0.0
    chosen = pick(candidates, scores, floor)
    t_rank = time.perf_counter()
    out = {"sentences": chosen, "method": method, "readings": len(readings),
           "candidates": len(candidates),
           "ms": {"split": round((t_split - t0) * 1000, 1),
                  "rank": round((t_rank - t_split) * 1000, 1)}}
    if method == "rerank":
        out["best"] = round(max(scores), 4)
        out["unsupported"] = not chosen
    return out


#: How many parts of one file a citation without a place is looked for in.
LOCATE_PARTS = 600
#: A claim without numbers is located only where a part repeats at least
#: this share of its stems.
LOCATE_MIN_STEMS = 0.5


def locate_part(conn, file_id: int, claim: str) -> dict | None:
    """The part of a file that best carries `claim`, for a citation that
    names the file and no place (2026-10-15): a report listed by
    `filter_reports` or asked about with `document_info`, cited for a value
    that stands on one of its pages. Live, an answer cited whole reports for
    sixteen values, and not one of them could be checked.

    The candidates are the parts the file's divider made (`files.part_type`,
    the unit a citation points at), every reading of each. A part must
    repeat one of the claim's numbers — or, for a claim without numbers,
    half its stems; the best by the same weights `lexical_scores` uses
    wins, the earlier part on a tie. None where no part qualifies.

    Returns the part's address: `item_type`, `item_id`, `locator` (decoded)."""
    from mpa_corpus import projection

    prose = clean_claim(spell(claim))
    if not prose:
        return None
    head = conn.execute(
        "SELECT part_type, content_version FROM files WHERE id = ?",
        (int(file_id),)).fetchone()
    if head is None or not head["part_type"]:
        return None
    rows = conn.execute(
        "SELECT item_type, item_id, locator, text FROM item_text"
        " WHERE file_id = ? AND file_version = ? AND item_type = ?"
        " ORDER BY ordinal, item_id, step_key LIMIT ?",
        (int(file_id), int(head["content_version"] or 1), head["part_type"],
         LOCATE_PARTS * 4)).fetchall()
    parts: dict[int, dict] = {}
    for row in rows:
        part = parts.setdefault(int(row["item_id"]), {
            "item_type": row["item_type"], "item_id": int(row["item_id"]),
            "locator": row["locator"], "texts": []})
        if row["text"]:
            part["texts"].append(row["text"])
    c_nums, c_stems = _numbers(prose), _stems(prose)
    best, best_score = None, 0.0
    for part in list(parts.values())[:LOCATE_PARTS]:
        text = "\n".join(part["texts"])
        if not text:
            continue
        num = (len(c_nums & _numbers(text)) / len(c_nums)) if c_nums else 0.0
        stem = (len(c_stems & _stems(text)) / len(c_stems)) if c_stems else 0.0
        if (num <= 0) if c_nums else (stem < LOCATE_MIN_STEMS):
            continue
        score = NUMBER_WEIGHT * num + STEM_WEIGHT * stem
        if score > best_score:
            best, best_score = part, score
    if best is None:
        return None
    return {"item_type": best["item_type"], "item_id": best["item_id"],
            "locator": projection.decode_locator(best["locator"])}

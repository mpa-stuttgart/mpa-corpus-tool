"""Reranking — the native cross-encoder path.

There were two mechanisms. A listwise LLM arm (`rerank_bm25`) sorted the
numbered BM25 candidates in one /api/chat call, the RankGPT pattern, built when
Ollama had no rerank endpoint for real cross-encoders; it was a benchmark arm,
nothing called it any more, and it had gone stale enough to raise on its first
line. What is left is the one the retrieval uses:

  * **Native cross-encoder reranking** (`rerank_hits`, 2026-08-18): a scoring
    model (target: Qwen3-Reranker-8B; optionally Qwen3-VL-Reranker for image
    candidates) served OpenAI-compatibly behind the orchestrator, addressed
    via the Jina-style `POST {base}/v1/rerank` that vLLM exposes for scoring
    models. The model name must appear in MPA_OPENAI_COMPAT_MODELS
    ("qwen3-reranker-8b=<service-slug>"). Applied BEHIND the RRF fusion of the
    hybrid retrieval — the fusion recalls, the cross-encoder orders. Entirely
    local, like everything else.

  * **Multimodal reranking of picture hits** (`rerank_figure_hits`): the
    candidate is its crop — drawn through the type's own door, the way a
    vision step and the browser get it — beside its caption and description,
    scored by a vision reranker (target: Qwen3-VL-Reranker-8B, vLLM pooling
    runner, 2026-09-28). A candidate whose picture cannot be drawn is scored
    on its words rather than dropped, and says so in the log.
"""
from __future__ import annotations

import base64
import logging
import re
import time

from backend import tracing
from backend.services.llm import (_post_json, _post_json_geduldig,
                                  compat_base, compat_service)
from backend.data.search import shared as search_shared

_log = logging.getLogger(__name__)

# What the cross-encoder reads per candidate, at most. A cross-encoder scores
# every (question, candidate) pair on its own, so the bound is the length of
# one pair, not of the list: 400 was sized for the listwise LLM rerank, which
# read thirty candidates in one window of 16384 tokens, and it left the
# cross-encoder judging the head of a page — rarely where the answer stands.
# 1200 characters are about 400 tokens; thirty of them are one fast batch.
EXCERPT_CHARS = 1200
#: Of that, at most this much for the passages found below the candidate.
MATCHED_CHARS = 600

_MARKED = re.compile(r">>(.+?)<<")


def _excerpt(conn, hit: dict, steps: list[str] | None = None) -> str:
    """The full text of what a hit points at, for the model to judge on.

    By ADDRESS, out of the projection: a hit is an item of some type, and
    reading `pages` by (filename, page number) would silently rank a plugin's
    sheets and slides on their snippet alone — which is the sentence the index
    matched, not what the thing says.

    Out of the same projection the hit came from — every pipeline publishes its
    own reading, so an unscoped read here would judge one graph's candidates on
    another's transcription."""
    if not hit.get("item_type") or hit.get("item_id") is None:
        return ""
    # No `OR step_key = ''`: what a read may reach is what a publishing
    # node put there — the rule `shared.scope_sql` states and states why.
    scope = ("" if steps is None
             else f" AND {search_shared.steps_sql(steps, 'step_key')}")
    row = conn.execute(
        f"SELECT text FROM item_text WHERE item_type = ? AND item_id = ?{scope}"
        " ORDER BY step_key DESC LIMIT 1",
        (hit["item_type"], int(hit["item_id"]))).fetchone()
    text = row["text"] if row else ""
    return re.sub(r"\s+", " ", text or "")


def window(text: str, terms: list[str], size: int) -> str:
    """`size` characters of `text` around the first place one of `terms`
    stands — a third before it, the rest after; the head of the text where
    none does (a vector hit names no terms)."""
    if len(text) <= size:
        return text
    low = text.casefold()
    at = min((p for p in (low.find(t.casefold()) for t in terms if t)
              if p >= 0), default=-1)
    if at < 0:
        return text[:size]
    start = max(0, min(at - size // 3, len(text) - size))
    # A word boundary on either side, where one is near.
    if start:
        cut = text.find(" ", start)
        start = cut + 1 if 0 <= cut < start + 40 else start
    return ("…" if start else "") + text[start:start + size]


def _document_of(conn, hit: dict, steps: list[str] | None = None) -> str:
    """What the cross-encoder reads for one candidate (2026-11-29).

    A context line first — the report and the place in it, which is often
    what tells two otherwise alike pages apart — then the words that matched
    BELOW the candidate where something was found there (a passage, the deep
    reading of a diagram, `found_below` / `matched_type`; the reranker is
    asked whether THIS candidate answers, and for a page whose diagram
    carries the value the page text usually does not), then the candidate's
    own text around where the search terms stand rather than its head. FTS
    marks are for the viewer, not for the model. Bounded by EXCERPT_CHARS."""
    snippet = re.sub(r"\s+", " ", hit.get("snippet") or "").strip()
    terms = _MARKED.findall(snippet)
    matched: list[str] = []
    for found in hit.get("found_below") or ():
        matched.append(re.sub(r">>|<<", "", str(found.get("snippet") or "")))
    if (hit.get("matched_type") and hit.get("matched_type") != hit.get("item_type")
            and snippet):
        matched.insert(0, re.sub(r">>|<<", "", snippet))
    matched_text = " … ".join(dict.fromkeys(m.strip() for m in matched
                                            if m.strip()))[:MATCHED_CHARS]
    head = _where(hit)
    room = max(200, EXCERPT_CHARS - len(head) - len(matched_text))
    own = window(_excerpt(conn, hit, steps), terms, room)
    if not own and not matched_text:
        own = re.sub(r">>|<<", "", snippet)[:room]
    return "\n".join(p for p in (head, matched_text, own) if p) or hit["filename"]


def _where(hit: dict) -> str:
    """A candidate as one line for the model and the trace: the report and the
    place inside it, named by whoever owns the kind of part it is."""
    return f"{hit['filename']} {search_shared.place_of(hit)}".strip()


# --- Native cross-encoder path (behind the RRF fusion) ------------------------

def instructed(instruction: str, query: str) -> str:
    """A query with the task said in front of it — the form Qwen3-Reranker
    was trained on (`<Instruct>: … <Query>: …`). The service wraps the pair
    in the model's chat template itself (checked 2026-11-29: a question
    scores as sharply bare as wrapped by hand). A question needs no
    instruction — "does this passage answer it" is the default task — but a
    CLAIM does: asked bare, the model judges whether a sentence is on the
    topic of a statement, and a sentence on another value of the same
    property scored 0.67; told to check that the sentence states the claim
    with the same value, 0.10, while the sentence that does stays at 0.99."""
    return f"<Instruct>: {instruction}\n<Query>: {query}\n"


def _rerank_api(model: str, query: str, documents, count: int,
                timeout: float | None = None) -> list[float]:
    """Scores per document from the served scoring model (Jina-compatible
    /v1/rerank: `documents` as a list of strings, or as vLLM's multimodal
    score parameter — see `rerank_figure_hits`). `count` is how many
    candidates the documents stand for, which is not `len(documents)` for the
    multimodal shape. Raises when the model is not configured or the service
    answers unusably — the caller keeps the fused order then.

    With a `timeout`, the call is made once within it and never waits for a
    cold service to start (a click in the viewer, `evidence.rank`); without
    one it waits with the patience of the research path."""
    slug = compat_service(model)
    if slug is None:
        raise RuntimeError(
            f"reranker model {model!r} is not configured — add it to "
            "MPA_OPENAI_COMPAT_MODELS (name=service-slug)")
    payload = {"model": model, "query": query, "documents": documents,
               "top_n": count, "return_documents": False}
    url = f"{compat_base(model)}/rerank"
    data = (_post_json(url, payload, {}, timeout=timeout) if timeout
            else _post_json_geduldig(url, payload, {}, service=slug))
    _count_usage(model, data)
    scores = [0.0] * count
    for item in data.get("results") or []:
        try:
            scores[int(item["index"])] = float(item["relevance_score"])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return scores


def _count_usage(model: str, data: dict) -> None:
    """The scoring call's tokens, for a search or the evidence ranking
    (`backend.data.usage`). vLLM says `total_tokens`, some versions
    `prompt_tokens` as well; a cross-encoder writes nothing."""
    from backend.data.usage import record
    usage = data.get("usage") or {}
    record.spent(model, usage.get("prompt_tokens") or usage.get("total_tokens"),
                 0, scope=record.searching())


def score(model: str, query: str, documents: list[str],
          timeout: float | None = None) -> list[float]:
    """The cross-encoder's score for each document against `query` — one
    call, in document order."""
    if not documents:
        return []
    return _rerank_api(model, query, list(documents), len(documents),
                       timeout=timeout)


def rerank_hits(conn, question: str, hits: list[dict], model: str,
                limit: int | None = None,
                text_steps: list[str] | None = None) -> tuple[list[dict], float]:
    """Re-order fused page hits with the cross-encoder: (query, page excerpt)
    pairs, scored in one call. Returns (ranked hits, seconds). The document
    text is what `_document_of` says it is: the page excerpt, led by the words
    that matched where the match was found below the page."""
    if len(hits) <= 1:
        return hits, 0.0
    docs = [_document_of(conn, h, text_steps) for h in hits]
    t0 = time.time()
    with tracing.span("rerank", tracing.RERANKER) as span:
        tracing.set_inputs(span, {
            "question": question, "model": model, "mode": "cross-encoder",
            "candidates": [_where(h) for h in hits]})
        scores = _rerank_api(model, question, docs, len(hits))
        order = sorted(range(len(hits)), key=lambda i: -scores[i])
        ranked = []
        for i in order[:limit or len(hits)]:
            h = dict(hits[i])
            h["rerank_score"] = round(scores[i], 5)
            ranked.append(h)
        tracing.set_outputs(span, {
            "top": [_where(h) for h in ranked[:8]]})
    return ranked, time.time() - t0


def _picture_part(png: bytes) -> dict:
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    return {"type": "image_url", "image_url": {"url": url}}


def _text_part(text: str) -> dict:
    return {"type": "text", "text": text}


def rerank_figure_hits(question: str, hits: list[dict], model: str,
                       crop_png, limit: int | None = None
                       ) -> tuple[list[dict], float]:
    """Re-order picture hits with a MULTIMODAL reranker.

    Each candidate is its picture — `crop_png(hit) -> bytes`, supplied by the
    caller, who draws it through the item's type (`visuals.png`) — beside its
    caption and description. The wire format is vLLM's multimodal score
    parameter: `documents` is `{"content": [part, part, …]}`, ONE part per
    candidate, an image part where the picture could be drawn and a text part
    where it could not, and `results[i].index` is the part's position. That
    is the shape the pooling runner scores a query against several documents
    in; whether the deployed vLLM also takes a text beside each image is
    checked at the service (an orchestrator service, not this repository's), and
    until it does the
    words of a candidate with a picture ride in the text part only when the
    picture is missing.

    A picture that cannot be drawn does not fail the rerank: the candidate is
    scored on its words, the failure is logged, and the other candidates keep
    their pictures. Before 2026-09-28 the caller handed over an empty blob key
    for every drawn crop, the first candidate raised, and the fused order was
    kept every time — silently, under a warning nobody read.
    """
    if len(hits) <= 1:
        return hits, 0.0
    parts: list[dict] = []
    for h in hits:
        text = re.sub(r"\s+", " ", " ".join(
            p for p in (h.get("caption"), h.get("description")) if p)).strip()
        try:
            parts.append(_picture_part(crop_png(h)))
        except Exception as exc:   # noqa: BLE001 — one picture, not the rerank
            _log.warning("multimodal rerank: no picture for %s/%s (%s) — "
                         "scored on its words", h.get("item_type"),
                         h.get("figure_id"), exc)
            parts.append(_text_part(text[:EXCERPT_CHARS] or h["filename"]))
    t0 = time.time()
    scores = _rerank_api(model, question, {"content": parts}, len(hits))
    order = sorted(range(len(hits)), key=lambda i: -scores[i])
    ranked = []
    for i in order[:limit or len(hits)]:
        h = dict(hits[i])
        h["rerank_score"] = round(scores[i], 5)
        ranked.append(h)
    return ranked, time.time() - t0

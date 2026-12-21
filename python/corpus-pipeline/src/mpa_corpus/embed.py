"""The corpus side of the vectors: what gets embedded, and how it is written.

The making of a vector has two halves, and only one of them belongs here. The
request — which endpoint, which wire format, how patient to be with a cold model
— is transport and lives behind the `Embed` port. What text goes in, how it is
formatted for the model, how long it may be and where the result is stored is
the corpus's business and lives here.

`format_for_model` is the load-bearing one. A query embedded differently than
the corpus was is a query against a different space: the hits come back sorted
by nothing in particular, and nothing errors. So the rule exists once, both
sides go through it, and the host's query path imports it from here rather than
keeping a second copy.
"""
from __future__ import annotations

import contextvars
import re

import numpy as np

from mpa_corpus import runtime

# Text cap for embedding: stay well below num_ctx; longer pages almost always
# carry their core up front (title, summary).
MAX_CHARS = 6000
BATCH = 16
# Pages below this text length (blank pages, stamps only) are worthless as
# dense hits and merely add noise to the neighbourhoods.
MIN_CHARS = 25

# Model-specific input formatting, applied centrally in embed_texts():
#   * Qwen3-Embedding is trained asymmetrically — documents raw, questions with
#     an English instruction prefix (as trained).
#   * Nemotron 3 Embed is trained with prefixes on BOTH sides ("query: " /
#     "passage: ", space included — model card nvidia/Nemotron-3-Embed-8B).
#   * Everything else (bge-m3, ...): raw text on both sides.
# Wrong or missing prefixes degrade retrieval silently, so no caller may reach
# the embedding endpoint around this funnel.
_QUERY_INSTRUCT = ("Instruct: Given a web search query, retrieve relevant "
                   "passages that answer the query\nQuery: ")

#: The role of the texts a transport is embedding right now. Set by
#: `embed_texts` for the duration of the port call, so the host's adapter can
#: tell a person's question (sent in the caller's request class) from a
#: pipeline's batch without a second parameter on the port.
_embedding_role = contextvars.ContextVar("embedding_role", default="passage")


def current_role() -> str:
    """`"query"` while a question is being embedded, else `"passage"`."""
    return _embedding_role.get()


def format_for_model(texts: list[str], model: str, role: str) -> list[str]:
    """Format embedding inputs the way the model was trained.

    `role` is "passage" for document-side texts (pages, figure descriptions)
    and "query" for the question side of retrieval."""
    if "nemotron-3-embed" in model:
        prefix = "query: " if role == "query" else "passage: "
        return [prefix + t for t in texts]
    if role == "query" and "qwen3-embedding" in model:
        return [_QUERY_INSTRUCT + t for t in texts]
    return texts


def embed_texts(texts: list[str], model: str | None = None,
                timeout: int | None = None,
                role: str = "passage",
                num_ctx: int | None = None) -> list[np.ndarray]:
    """A batch of L2-normalized float32 vectors. The first call can take
    minutes because of the model load (cold start).

    `num_ctx` is what an embedding NODE passes: the parameter is part of the
    step fingerprint, so ignoring it here would make the fingerprint lie."""
    cfg = runtime.config()
    model = model or cfg.embed_model
    token = _embedding_role.set(role)
    try:
        vectors = runtime.embedder().embed_texts(
            format_for_model(texts, model, role), model=model,
            num_ctx=int(num_ctx or cfg.embed_num_ctx), timeout=timeout)
    finally:
        _embedding_role.reset(token)
    # A transport that answers with fewer vectors or a vector of another
    # width is not "a slightly odd embedding": stored, it would rank by
    # nothing and nothing would report it. The slice fails instead. A NaN or a
    # zero vector is `Unembeddable`: possibly one text's, which `embed_each`
    # finds out; to every other caller it is a failure like the rest.
    if len(vectors) != len(texts):
        raise ValueError(f"expected {len(texts)} embeddings, received {len(vectors)}")
    out = []
    for vec in vectors:
        v = np.asarray(vec, dtype=np.float32)
        if v.ndim != 1 or not v.size:
            raise ValueError("embedding is not a non-empty vector")
        if out and v.shape != out[0].shape:
            raise ValueError("embedding dimensions changed inside the batch")
        if not np.isfinite(v).all():
            raise Unembeddable("embedding is not a finite vector")
        norm = float(np.linalg.norm(v))
        if not norm:
            raise Unembeddable("embedding has zero norm")
        out.append(v / norm)
    return out


class Unembeddable(ValueError):
    """The service answered with a vector nothing can be stored from (a NaN,
    a zero vector) — the same failure as a refusal, arriving by the other
    door: one text the model cannot embed, in a batch it otherwise can."""


#: What a batch is checked against when not one of its texts could be
#: embedded: a request that fails even for this is the request's fault (a
#: window the model does not have, a service computing NaN for everything),
#: not the texts'.
CONTROL_TEXT = "control"


def embed_each(texts: list[str], model: str | None = None,
               timeout: int | None = None,
               num_ctx: int | None = None
               ) -> tuple[list[np.ndarray | None], dict[int, str]]:
    """Passage vectors for a batch, and which texts could not have one.

    Returns `(vectors, refused)`: a vector per text, None where the text could
    not be embedded, and `refused` maps those indices to the service's reason.
    One text the model cannot embed costs that text, not its batch: a batch
    refused (`ports.EmbedRefused`) or answered with an unusable vector
    (`Unembeddable`) is split in halves down to single texts. A batch of 64
    with one such text used to fail whole every time it was drawn, and the
    step stood still behind it (2026-12-17: two texts of 128 on a service
    computing in float16, nine hours without a vector).

    A refusal is believed only beside an answer: when nothing in the batch
    could be embedded, the control text is sent, and if that fails too, the
    batch's failure is raised as the request's — otherwise a misconfigured
    service would mark every item it was shown as failed. Anything that is not
    a refusal (unreachable, a 5xx, a wrong count) raises as it did."""
    from mpa_corpus.ports import EmbedRefused

    vectors: list[np.ndarray | None] = [None] * len(texts)
    refused: dict[int, str] = {}
    first: Exception | None = None

    def ask(part: list[str]) -> list[np.ndarray]:
        return embed_texts(part, model=model, timeout=timeout, num_ctx=num_ctx)

    def settle(indices: list[int]) -> None:
        nonlocal first
        try:
            answer = ask([texts[i] for i in indices])
        except (EmbedRefused, Unembeddable) as exc:
            first = first or exc
            if len(indices) == 1:
                refused[indices[0]] = str(exc) or type(exc).__name__
                return
            half = len(indices) // 2
            settle(indices[:half])
            settle(indices[half:])
            return
        for i, v in zip(indices, answer):
            vectors[i] = v

    if texts:
        settle(list(range(len(texts))))
    if refused and len(refused) == len(texts):
        try:
            ask([CONTROL_TEXT])
        except (EmbedRefused, Unembeddable) as exc:
            raise first from exc
    return vectors, refused


def item_text(label: str, text: str) -> str:
    """What one item is embedded as: what its MAKER knew and what the CORPUS
    says, in that order.

    The same two fields the keyword index carries (`item_text.label` /
    `item_text.text`), so the dense arm and the ladder see the same object. It
    was `figure_text(caption, description, content_md)` — three fields of a
    table only crops had — and the two that survived the move into `item_text`
    are these."""
    parts = [label or "", text or ""]
    return re.sub(r"\s+", " ", " ".join(p for p in parts if p)).strip()[:MAX_CHARS]


def evidence_embed_text(row, include_context: bool = True,
                        max_chars: int = 3000) -> str:
    """Embedding input of an evidence unit: the verbatim source text, plus the
    separately stored semantic context when the node says so. The trace shows
    exactly this string — the same helper builds both, so they cannot drift."""
    parts = [row["text"] or ""]
    if include_context and (row["context"] or ""):
        parts.append(row["context"])
    return re.sub(r"\s+", " ", " ".join(p for p in parts if p)).strip()[:max_chars]

"""Embeddings + dense/hybrid retrieval — entirely local (the GDPR line).

**Reading only.** The vectors are made by the pipeline — `store.item`,
`embed.visual`, `embed.evidence` — and every set is
keyed by the STEP that made it. This module loads those sets and searches them.

There was a second implementation of the making here, an ingest CLI keyed by
the embedding MODEL rather than by a step (`python -m backend.data.embeddings`).
It went the way of the `vlm`, `metadata` and `ocr` CLIs and for the same reason:
a vector written under a model name is a vector no pipeline can see, it counts
for nothing, it is never recomputed, and the two implementations of "what still
needs embedding" had already drifted — this one asked `pages.vlm_at`, a column
the graph stopped writing three stages ago.

Retrieval: embed the question, cosine brute force over numpy (milliseconds at
~12k pages — a vector store stays a later stage, see docs/ARCHITEKTUR.md). The
hit dicts have the same fields as the keyword arms, so BM25 and vectors are
treated alike in the fusion (RRF). Mind the score semantics: BM25 is "smaller is
better", cosine is "larger is better" — hence rank fusion instead of score
fusion.

This is used live on the **agentic** path (the `search`/`find_figures` tools,
see agentgraph.tools); the full-text search of the interface stays pure BM25/FTS
on purpose.

Configuration:
  MPA_EMBED_MODEL    starting value for the first configuration (default
                      qwen3-embedding:4b; alternative bge-m3)
  MPA_EMBED_NUM_CTX  context per request (default 8192; Ollama caps the input)
  MPA_OLLAMA_BASE    orchestrator proxy (like llm.py)
"""
from __future__ import annotations

import contextvars
import logging
import os
import re
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager

import numpy as np

from mpa_corpus import content, exclusions
from mpa_corpus.spelling import spell
# `figure_text` used to be re-exported here so the trace view could rebuild the
# exact input an embedding step fed its model. The whole answer is one function
# now (`mpa_corpus.statements.embedded_text`) and the trace calls it, which is
# the same guarantee with one caller instead of three.
from mpa_corpus.embed import embed_texts, evidence_embed_text   # noqa: F401

from backend.data import connect
from backend.data.search import _filter_sql
from backend.data.search import shared

log = logging.getLogger("backend.data.embeddings")

# The vectors are made by the engine (mpa_corpus.embed) — including the
# model-specific input formatting. Imported rather than reimplemented: a query
# formatted differently than the corpus was is a query against a different
# space, and nothing would report it.
EMBED_MODEL = os.environ.get("MPA_EMBED_MODEL", "qwen3-embedding:4b")

# Reciprocal Rank Fusion (Cormack et al.) — the standard constant.
K_RRF = 60


#: The last few query embeddings, memoized. One hybrid search asks every
#: vector arm for THE SAME (question, model) — that was one identical GPU
#: roundtrip per arm, in sequence. Tiny and process-wide on purpose: a query
#: embedding is a pure function of (text, model), repeated agent rounds reuse
#: it too, and 32 entries of a few KB cannot leak meaningfully.
_query_memo: "dict[tuple[str, str], np.ndarray]" = {}
_QUERY_MEMO_MAX = 32

#: The embeddings being fetched right now, by the same key as the memo. A
#: search starts its query embedding BEFORE the keyword ladder
#: (`prefetch_query`) and the arm that needs the vector afterwards finds it
#: here: it waits for the request already on its way instead of sending a
#: second one. Guarded by one lock with the memo — the search tools run on
#: subagent threads side by side, and an unguarded evict (`next(iter(...))`
#: while another thread inserts) raises.
_query_inflight: "dict[tuple[str, str], Future]" = {}
_query_lock = threading.Lock()


def embed_query(question: str, model: str | None = None,
                timeout: int | None = None) -> np.ndarray:
    # Keyed on the EFFECTIVE model: a data state pins its embed model and the
    # search passes it explicitly, so switching states switches the key — and
    # a bare call can never share an entry with a differently-defaulted one.
    question = spell(question)
    key = (model or EMBED_MODEL, question)
    with _query_lock:
        hit = _query_memo.get(key)
        if hit is not None:
            return hit
        pending = _query_inflight.get(key)
        mine = pending is None
        if mine:
            pending = _query_inflight[key] = Future()
    if not mine:
        # Somebody asked for exactly this a moment ago. Their answer is ours,
        # including a failure: a request that is failing right now is not
        # made to succeed by sending it twice. Once it has settled the key is
        # free again, so the NEXT search asks afresh.
        return pending.result()
    try:
        vec = embed_texts([question], model=model, timeout=timeout,
                          role="query")[0]
    except BaseException as exc:
        with _query_lock:
            _query_inflight.pop(key, None)
        pending.set_exception(exc)
        raise
    with _query_lock:
        if len(_query_memo) >= _QUERY_MEMO_MAX:
            _query_memo.pop(next(iter(_query_memo)))
        _query_memo[key] = vec
        _query_inflight.pop(key, None)
    pending.set_result(vec)
    return vec


def prefetch_query(question: str, model: str | None = None) -> dict:
    """Start embedding a query on a thread of its own and return at once.

    What it buys is the embedding round trip — 35 to 120 ms at Ollama on
    24.09., median about 70 — spent WHILE the keyword ladder runs rather than
    after it: the dense arms need the vector only once the ladder is done, and
    the ladder is the slower of the two. `embed_query` finds the request in
    flight and waits for it, so nothing is asked twice.

    It goes through the module's `embed_query` as it stands at the time of the
    call, so a caller that replaced it (a test's stand-in) gets its stand-in on
    this thread too — never the network. A failure here is not reported: the
    arm that needs the vector meets the same failure, in its own record, or —
    when this one has already settled — asks again itself.

    Returns a record the caller reads the embedding's duration from once it is
    done: `ms` (None until then), and `done`, the thread, to wait on briefly."""
    fetch = embed_query
    record: dict = {"ms": None}

    def run() -> None:
        started = time.perf_counter()
        try:
            fetch(question, model=model)
        except Exception:   # noqa: BLE001 -- the arm reports it, see above
            log.debug("query embedding prefetch failed", exc_info=True)
        record["ms"] = int((time.perf_counter() - started) * 1000)

    worker = threading.Thread(target=run, name="query-embed", daemon=True)
    record["done"] = worker
    worker.start()
    return record


# --- Dense retrieval ---------------------------------------------------------

# The vector matrix stays in the process; the key invalidates on a new embedding
# state (count + newest embedded_at suffice as a fingerprint). One entry per
# (kind, model), so a comparison between configurations does not keep reloading
# the same matrices.
_cache: dict[tuple, dict] = {}

# One form, for every kind of item there is. There was a second until
# 2026-08-24 — `page_vectors JOIN pages` — and it was the last vector set in
# the corpus addressed by a bare id.
#
# `i.step_key` is the step that MADE the items, not the one that embedded
# them: two detections in one graph produce two disjoint sets, and a matrix
# that mixed them would rank one branch's pictures into the other's answers.
# It is applied only where the type says asking is meaningful
# (`ItemStorage.step_column`): a file's SUBDIVISION is shared by every graph
# that wants it (`items` guarantee 4), so filtering it by one's own divider
# would find the corpus empty.
# And never a vector an operator has switched off (`mpa_corpus.exclusions`).
# In the matrix rather than at the ranking, because everything dense reads the
# matrix: the search arms, the reranker's neighbours and "what is this near" in
# a file's division. It is in the COUNT as well, which is what makes the
# process cache notice — the cache key is (rows, newest), so switching one off
# moves it, and a merge that cannot reconcile falls back to a full reload.
def _excluded_sql(table: str) -> str:
    channel = (exclusions.VISUAL if table == "item_visual_vectors"
               else exclusions.VECTOR)
    return exclusions.absent_sql("v", channel)


def _item_matrix_sql(table: str, by_source: bool) -> str:
    source = " AND i.step_key = ?" if by_source else ""
    return (f"SELECT v.item_id AS id, i.file_id AS doc_id, v.vector"
            f" FROM {table} v"
            f" JOIN items i ON i.id = v.item_id AND i.type = v.item_type"
            f" WHERE v.step_key = ? AND v.item_type = ?{source}"
            f"{_excluded_sql(table)}"
            f" ORDER BY v.item_id")


def _item_count_sql(table: str, by_source: bool) -> str:
    source = " AND i.step_key = ?" if by_source else ""
    return (f"SELECT COUNT(*), MAX(v.embedded_at) FROM {table} v"
            f" JOIN items i ON i.id = v.item_id AND i.type = v.item_type"
            f" WHERE v.step_key = ? AND v.item_type = ?{source}"
            f"{_excluded_sql(table)}")


def _entry_from(rows, key_state) -> dict:
    return {
        "key": key_state,
        "ids": np.array([r["id"] for r in rows], dtype=np.int64),
        "doc_ids": np.array([r["doc_id"] for r in rows], dtype=np.int64),
        "mat": np.vstack([np.frombuffer(r["vector"], dtype=np.float32)
                          for r in rows]),
    }


def forget_matrices() -> None:
    """Drop the cached vector matrices.

    For the one change that alters a SET without embedding anything: switching
    a vector off (`mpa_corpus.exclusions`). The cache key is (rows, newest), so
    a toggle does move it — this is what makes the change visible on the next
    request instead of after the next slice, and it costs one reload."""
    _cache.clear()


#: What ONE search has already asked the database about its vector sets.
#:
#: A hybrid search asked twice per arm whether a set had changed — once to
#: decide whether the arm runs at all (`_passage_arms.searchable`), once more
#: when the arm then read the matrix — and every arm asked again which files
#: the filters allow. The freshness question is a COUNT and a MAX over the
#: whole set joined to `items`: 7.9 ms per call on the live Postgres
#: (pg_stat_statements, 25.09.), 115 ms on a SQLite file of the same size,
#: because there the count reads past every 10-KB vector. The answer cannot
#: meaningfully change within one search, and a search that saw one snapshot
#: of a set is the more consistent one anyway.
#:
#: A context variable, so the scope is exactly the `with one_look():` block of
#: the search that opened it — another request on another thread asks for
#: itself — and nothing outside a search (a vector view, the warm-up, a
#: picture arm) changes at all.
_look: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "embeddings_look", default=None)


@contextmanager
def one_look():
    """Answer each vector-set and filter question once for the block inside.

    Nested use keeps the outer scope: a search inside a search is still the
    same look at the corpus."""
    if _look.get() is not None:
        yield
        return
    token = _look.set({})
    try:
        yield
    finally:
        _look.reset(token)


def _load_matrix(conn, kind: str, step_key: str, source_step: str | None = None,
                 item_type: str | None = None):
    """(ids, doc_ids, matrix) of a vector set; (None, None, None) when empty.

    Keyed by the embedding STEP, not by the embedding model: two pipelines can
    use the same model over different page text (see the seeded VLM text vs the
    native layer) and their vectors must not be mixed.

    `kind` names WHERE the vectors are, and there are two: `item` and
    `item_visual`, the general tables. Both need one thing more — the content
    TYPE — because `item_vectors` holds every type's vectors and a picture 7
    and a sheet 7 are different items; without that argument the matrix would
    silently be the union of every plugin's.

    There were four more once — `page`, `figure`, `figure_visual` and
    `evidence` — and each was the same question asked of a table instead of a
    type. `evidence` was the last to go (2026-08-25) and the only one that was
    not history: it was built beside the type system rather than before it.

    `source_step` is the step that MADE the items being embedded — a detection
    for crops, an extraction for a plugin's pictures. Where two producers in
    one graph can make two disjoint sets it is required, and the type says so
    (`ItemStorage.step_column`). For a file's SUBDIVISION there is one set per
    file whoever made it, so it is not asked and not used.

    The matrix is cached in-process and kept fresh INCREMENTALLY: while a set
    only grows (embedding slices landing), just the rows past the cached
    high-water mark are fetched and merged in. A full reload of a
    hundred-megabyte set costs minutes on the deploy host's cold disk, and
    this path sits under every dense search and every vector view — a growing
    set must not re-pay that price on each new slice. A set that shrank
    (recompute) falls back to the full reload.

    Inside a `one_look()` block the question is asked once per set: the arm
    that runs after `searchable` said yes gets the matrix that answer was
    about."""
    look = _look.get()
    if look is None:
        return _read_matrix(conn, kind, step_key, source_step, item_type)
    key = ("matrix", kind, step_key, source_step or "", item_type or "")
    if key not in look:
        look[key] = _read_matrix(conn, kind, step_key, source_step, item_type)
    return look[key]


def _read_matrix(conn, kind: str, step_key: str,
                 source_step: str | None = None,
                 item_type: str | None = None):
    """`_load_matrix` without the per-search memo: one freshness question to
    the database, then the process cache or a (partial) reload."""
    if kind not in ("item", "item_visual"):
        raise ValueError(f"unknown vector set {kind!r}")
    if not item_type:
        # A general table without a type is not a narrower question, it is
        # every type at once. Refusing beats answering out of the wrong
        # plugin's vectors.
        return None, None, None
    table = "item_vectors" if kind == "item" else "item_visual_vectors"
    by_source = bool(content.storage(item_type).step_column
                     if content.known(item_type) else True)
    if by_source and not source_step:
        return None, None, None
    extra = (source_step,) if by_source else ()
    count_sql = _item_count_sql(table, by_source)
    count_params: tuple = (step_key, item_type, *extra)
    rows_sql = _item_matrix_sql(table, by_source)
    rows_params = (step_key, item_type, *extra)
    count, max_at = conn.execute(count_sql, count_params).fetchone()[:2]
    if not count:
        return None, None, None
    key = (kind, step_key, source_step, item_type)
    entry = _cache.get(key)
    if entry is not None and entry["key"] == (count, max_at):
        return entry["ids"], entry["doc_ids"], entry["mat"]
    if entry is not None and count >= len(entry["ids"]) and entry["key"][1]:
        # Grown or re-embedded: fetch only rows at/after the high-water mark
        # (>= so a re-embed sharing the boundary timestamp is not missed;
        # duplicates are replaced by id). ISO-Z timestamps compare as strings.
        incr_sql = rows_sql.replace(" ORDER BY",
                                    " AND v.embedded_at >= ? ORDER BY")
        rows = conn.execute(incr_sql,
                            (*rows_params, entry["key"][1])).fetchall()
        if rows:
            fresh = _entry_from(rows, (count, max_at))
            keep = ~np.isin(entry["ids"], fresh["ids"])
            ids = np.concatenate([entry["ids"][keep], fresh["ids"]])
            if len(ids) == count:
                order = np.argsort(ids)
                merged = {
                    "key": (count, max_at),
                    "ids": ids[order],
                    "doc_ids": np.concatenate(
                        [entry["doc_ids"][keep], fresh["doc_ids"]])[order],
                    "mat": np.vstack(
                        [entry["mat"][keep], fresh["mat"]])[order],
                }
                _cache[key] = merged
                return merged["ids"], merged["doc_ids"], merged["mat"]
        # The merge did not reconcile (deletes in play) — full reload below.
    rows = conn.execute(rows_sql, rows_params).fetchall()
    entry = _entry_from(rows, (count, max_at))
    _cache[key] = entry
    return entry["ids"], entry["doc_ids"], entry["mat"]


def warm_matrices() -> None:
    """Pre-load the vector matrix of every embedding step of every pipeline.

    Runs once in a daemon thread at process start: neither the first dense
    search nor the first vector view after a restart should pay the cold read
    (100+ seconds for a hundred-megabyte set on the deploy host's disk).
    Loud in the log with per-set timings, quiet on failure — warming is an
    optimisation, never a startup gate."""
    import logging
    import time

    from mpa_corpus import graph as pipelines_data


    log = logging.getLogger("backend.data.embeddings")
    try:
        conn = connect()
    except Exception:   # noqa: BLE001
        log.exception("vector warm-up: no connection — skipped")
        return
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM pipelines")]
        for pid in ids:
            pipeline = pipelines_data.get_pipeline(conn, pid)
            # The item sets first, through the channels the graph declares —
            # one entry per (type, maker), which is the only way to name the
            # matrix that a node's kind cannot: `item_vectors` holds every
            # type's vectors, so a set is (step, type, maker) and not a step.
            for channel in pipelines_data.vector_channels(pipeline):
                for slot, kind in (("vector_step", "item"),
                                   ("visual_step", "item_visual")):
                    if not channel.get(slot):
                        continue
                    try:
                        started = time.monotonic()
                        loaded, _, _ = _load_matrix(
                            conn, kind, channel[slot],
                            channel.get("source_step") or "",
                            channel.get("item_type") or "")
                        if loaded is not None:
                            log.info("vector warm-up: %s/%s — %d vectors in"
                                     " %.1fs", pipeline["name"],
                                     channel.get("item_type"), len(loaded),
                                     time.monotonic() - started)
                    except Exception:   # noqa: BLE001
                        log.exception("vector warm-up failed for %s/%s",
                                      pid, channel.get("item_type"))
    finally:
        conn.close()


def _allowed_docs(conn, filters: dict | None):
    """Doc ids that satisfy the filters (None = no restriction). Uses the same
    filter SQL as the BM25 search, so both arms see the same slice.

    A filter dict that compiles to no clause at all is no restriction, and says
    so without asking. It is the common case, not an edge: every search carries
    its data state in the dict (`shared.with_state`), so `filters` was never
    empty and every dense arm read the id of every file there is — to mask
    nothing. A vector whose file is gone is not let through by skipping that:
    its hit row is read joined to `files` (`_item_row_sql`) and a missing file
    yields no row.

    Asked once per `one_look()` for the same clause, like the matrices."""
    if not filters:
        return None
    # Without the holdings clause, which is always there and would make this
    # read every id again; what is outside the holdings is masked on its own
    # (`_hidden_docs`), and that set is small.
    fsql, fparams = _filter_sql(filters, holdings=False)
    if not fsql.strip():
        return None
    look = _look.get()
    key = ("allowed", fsql, tuple(fparams))
    if look is not None and key in look:
        return look[key]
    allowed = {r[0] for r in conn.execute(
        f"""SELECT d.id FROM files d
            WHERE 1=1{fsql}""", fparams)}
    if look is not None:
        look[key] = allowed
    return allowed


def _hidden_docs(conn, filters: dict | None) -> set[int]:
    """Doc ids outside the holdings this search may not see — the chat
    uploads, less the ones of the conversation asking (`shared.holdings_sql`).
    Usually empty, and then nothing is masked."""
    from backend.data.search.shared import holdings_sql

    clause, params = holdings_sql(filters)
    look = _look.get()
    key = ("hidden", clause, tuple(params))
    if look is not None and key in look:
        return look[key]
    hidden = {r[0] for r in conn.execute(
        f"SELECT d.id FROM files d WHERE NOT (1=1{clause})", params)}
    if look is not None:
        look[key] = hidden
    return hidden


def _mask_by_docs(sims: np.ndarray, doc_ids: np.ndarray, allowed,
                  hidden: set[int] | None = None) -> np.ndarray:
    if allowed is not None:
        mask = np.isin(doc_ids, np.fromiter(allowed, dtype=np.int64,
                                            count=len(allowed)))
        sims = np.where(mask, sims, -np.inf)
    if hidden:
        mask = np.isin(doc_ids, np.fromiter(hidden, dtype=np.int64,
                                            count=len(hidden)))
        sims = np.where(mask, -np.inf, sims)
    return sims


def search_dense(conn, query: str, limit: int = 10,
                 filters: dict | None = None,
                 model: str | None = None,
                 channels_declared: list[dict] | None = None,
                 ) -> list[dict]:
    """Dense passage search over every text-vector channel the graph declares,
    fused. Hit dicts with the same fields as `search.search_pages()`; an empty
    list as long as no vectors exist — the caller then decides (the agent falls
    back to BM25).

    It took a bare `step_key` until 2026-08-24 and searched `page_vectors`,
    which was the same assumption the rest of the retrieval had already given
    up: that a corpus has one kind of passage and one table holding it."""
    from backend.data.search import shared as _shared
    model = model or EMBED_MODEL
    filters = _shared.with_state(conn, filters)
    with one_look():
        found = [arm() for _, arm in _passage_arms(
            conn, query, limit=limit, filters=filters, model=model,
            channels_declared=channels_declared, visual_model=None)]
    ranked = [hits for hits in found if hits]
    if len(ranked) <= 1:
        return (ranked[0] if ranked else [])[:limit]
    return rrf(*ranked, key=_fuse_key, limit=limit)


def _passage_arms(conn, query: str, limit: int, filters, model,
                  channels_declared, visual_model,
                  ) -> list[tuple[str, object]]:
    """One arm per item type the graph declares a vector channel for, and only
    for the types this search is ABOUT.

    A PAGE is among them, on the same footing as everything else: it is the
    shallowest indexable level of a report, and `store.item` over it is a
    channel like any other. A crop out of a page is NOT — a level below one
    that is already indexed, so it would offer the same statement twice, once
    as the page it is printed on and once as the crop sitting there. That is
    the rule the keyword ladder applies, so it is asked in the same words
    (`passage_types` -> `content.is_passage`)."""
    from backend.data.search import shared as _shared

    passages = set(_shared.passage_types())
    out: list[tuple[str, object]] = []

    def searchable(kind: str, step: str, source: str, item_type: str) -> bool:
        # An arm over a vector set this dataset does not hold is not a search
        # that found nothing, it is a search that did not run — and a phase
        # that did not run is left out of the trace rather than listed as
        # "no hits · 0 ms" under every query (a report corpus declares a
        # picture channel the image plugin has nothing in). The matrix is
        # cached, so the arm that follows pays nothing for the question.
        return _load_matrix(conn, kind, step, source,
                            item_type)[0] is not None

    for channel in (channels_declared or ()):
        item_type = channel.get("item_type") or ""
        if item_type not in passages:
            # A level BELOW the passage. Two kinds of those, and whether the
            # type is a SUBJECT (`content.is_described`) is what tells them
            # apart (`reported_upward`): a crop is a hit of its own — the
            # picture search finds it, the index holds what was said about
            # it, a citation names its rectangle — and offering it here would
            # offer the same statement twice. Everything else under a part is
            # matched finely and reported at the part it hangs under: an
            # evidence unit, which is not published at all; since 2026-09-28
            # a passage (`mpa/passage`), published for its vector alone; and
            # a deep reading (`mpa/analysis`), published beside the page's
            # text because it says what the page's picture says. It was
            # `indexable` that told them apart, which was right for exactly
            # the two types that existed.
            if (channel.get("vector_step") and reported_upward(item_type)
                    and searchable("item", channel["vector_step"],
                                   channel.get("source_step") or "",
                                   item_type)):
                out.append((f"items:{item_type}", lambda c=channel:
                            _sub_passage_hits(conn, query, limit, filters,
                                              model, c)))
            continue
        source = channel.get("source_step") or ""
        # Thunks, not results: every arm is run under the caller's own guard,
        # because a broken side channel degrades the search and does not take
        # it down.
        if channel.get("vector_step") and searchable(
                "item", channel["vector_step"], source, item_type):
            out.append((f"items:{item_type}", lambda c=channel, t=item_type,
                        srt=source: search_items_dense(
                            conn, query, limit=limit, filters=filters,
                            model=model, step_key=c["vector_step"],
                            source_step=srt, item_type=t)))
        if channel.get("visual_step") and searchable(
                "item_visual", channel["visual_step"], source, item_type):
            out.append((f"items-visual:{item_type}", lambda c=channel,
                        t=item_type, srt=source: search_items_visual(
                            conn, query, limit=limit, filters=filters,
                            model=visual_model, step_key=c["visual_step"],
                            source_step=srt, item_type=t)))
    return out


def reported_upward(item_type: str) -> bool:
    """Is a hit on this type reported at the passage ABOVE it?

    A registered item type below the passage level that is not a subject — a
    picture has an entry point of its own (`find_figures`) and is never folded
    into the page it sits on. What is left is text that belongs to a part
    without being the part's text: an evidence unit (a slice of it) and a deep
    reading (what the picture of it says). Both are matched on their own rows
    and cited at the part, through `_at_passage`."""
    return (content.known(item_type) and content.is_item(item_type)
            and not content.is_passage(item_type)
            and not content.is_described(item_type))


def keyword_upward_types(channels_declared) -> list[str]:
    """The types below the passage whose ROWS are in the keyword index and
    are reported upward — the deep readings, and nothing that exists today
    besides them: an evidence unit is not indexable, a crop is a subject.

    Read off the declared vector channels rather than the registry, because a
    type is only worth an arm where THIS data state publishes it; a type the
    graph never projects has no rows under the state's keys and the arm would
    only cost a query."""
    # A passage is reported upward too, but RESTATES its part
    # (`ContentType.restates`): its rows are stored without a keyword index
    # row (`projection.indexed`), so an arm over them would only cost a
    # query that finds nothing.
    return sorted({
        ch.get("item_type") or "" for ch in (channels_declared or ())
        if reported_upward(ch.get("item_type") or "")
        and content.retrievable(ch.get("item_type") or "")
        and not content.get(ch.get("item_type") or "").restates})


def _sub_passage_keyword_hits(conn, query: str, limit: int, filters,
                              item_type: str) -> list[dict]:
    """The keyword arm over one type below the passage, reported upward.

    The same exact any-term query the picture search runs over a crop's
    description (`tools._picture_keywords`), scoped to the type, then every
    hit walked up to the part it hangs under. It is what makes a value that
    only a diagram carries — read off by a vision model into a deep reading —
    findable by the number itself, and not only by meaning."""
    from backend.data.search import registry

    adapter = registry.get_adapter()
    found = adapter.run_prepared(
        conn, adapter.build_exact_query(query, any_term=True), limit,
        filters=filters or None, types=[item_type])
    out = []
    for hit in found:
        at = _at_passage(conn, hit, filters)
        if at is not None:
            out.append(at)
    return out


def _at_passage(conn, hit: dict, filters: dict | None = None) -> dict | None:
    """A hit BELOW the passage level, reported at the passage that holds it.

    An evidence unit is a slice of a part's own text — a retrieval aid rather
    than a place — so a match on one is a match on the part it sits in. Which
    part that is is `items.parent_id`: the walk goes up until it reaches a type
    the corpus publishes as a hit (`content.is_passage`), which is the same
    question the keyword ladder and the dense arms ask about their scope.

    It was a page NUMBER: the unit recorded `page_from` and this looked for the
    part carrying that page, by locator first and by position after. That was
    the last thing in the retrieval that could only work for a report.

    The hit keeps the UNIT's text as its snippet — that is what matched and
    what a person should be shown — and takes the part's address, generation
    and metadata. None when the walk finds no published level: the unit's part
    has fallen out of the current generation, and a citation into replaced
    bytes reads exactly like one into a report that still exists.
    """
    from backend.data.search import shared

    origin = (hit.get("item_type"), hit.get("item_id"))
    seen, at = set(), origin
    while at[0] and at[1] is not None and at not in seen:
        seen.add(at)
        if content.known(at[0]) and content.is_passage(at[0]):
            row = conn.execute(_item_row_sql(filters),
                               (at[0], int(at[1]))).fetchone()
            if row is None:
                return None
            resolved = shared.as_hit(row, filters)
            resolved.pop("text", None)
            resolved["snippet"] = hit.get("snippet") or ""
            resolved["score"] = hit.get("score", 0.0)
            for key in ("evidence_id", "evidence_kind", "evidence_title",
                        "context"):
                if hit.get(key) is not None:
                    resolved[key] = hit[key]
            if at != origin:
                # Where the match was FOUND, beside where it is reported: a
                # reranker judging this candidate should read the words that
                # matched — the unit, the deep reading — and not only the top
                # of the page they were reported at (`rerank.rerank_hits`).
                resolved["matched_type"] = origin[0]
                resolved["matched_id"] = origin[1]
            return resolved
        row = conn.execute(
            "SELECT type, parent_id FROM items WHERE type = ? AND id = ?",
            (at[0], int(at[1]))).fetchone()
        if row is None or row["parent_id"] is None:
            return None
        parent = conn.execute("SELECT type, id FROM items WHERE id = ?",
                              (int(row["parent_id"]),)).fetchone()
        if parent is None:
            return None
        at = (parent["type"], int(parent["id"]))
    return None


def _sub_passage_hits(conn, query: str, limit: int, filters, model,
                      channel: dict) -> list[dict]:
    """One dense arm over a type BELOW the passage level, reported upwards.

    The evidence channel, said generally. Its hits are found on the fine unit
    and fused on the part, so the same part found by the keyword ladder, by its
    own vector and by three of its units is one hit — which is what the fusion
    key has always assumed and what a `page_from` column used to arrange by
    hand.
    """
    found = search_items_dense(
        conn, query, limit=limit, filters=filters, model=model,
        step_key=channel.get("vector_step") or "",
        source_step=channel.get("source_step") or "",
        item_type=channel.get("item_type") or "")
    out = []
    for hit in found:
        # The unit carries what its maker knew in `label` — the caption, the
        # section path — and its kind in `meta`; neither is needed to place it.
        at = _at_passage(conn, hit, filters)
        if at is not None:
            out.append(at)
    return out


# Every arm reads the general projection, so a type a plugin contributes — and
# a crop since 2026-08-24, and an evidence unit since 2026-08-25 — is retrieved
# by the same fusion, with the same citation contract, without a line being
# added here for it. There were two more above, reading `pages` and
# `evidence_units`, the tables the platform grew up with. They are the dense
# counterpart to what the keyword ladder already does:
# `search.shared.passage_types()` puts a plugin's indexable type in the BM25
# scope the moment the plugin is configured.

def _item_row_sql(filters: dict | None = None) -> str:
    """The projected row behind one dense hit, in the data state this search
    runs against.

    Scoped by step since 2026-08-26: every pipeline publishes its own reading
    of an item, so the row a hit is DISPLAYED from has to be the one the search
    was pointed at — otherwise a comparison column shows its neighbour's
    transcription under its own score."""
    steps = shared.text_steps(filters)
    scope = ("" if steps is None
             else f" AND {shared.steps_sql(steps, 'it.step_key')}")
    # A state narrowed AS IF: a hit whose row it leaves out is not hydrated,
    # and the walk goes on to the next candidate.
    scope += shared.as_if_sql(filters, "it")
    return f"""SELECT it.item_type, it.item_id, it.file_id,
                          it.file_version, it.ordinal, it.locator, it.text,
                          COALESCE(NULLIF(d.filename, ''), d.name)
                              AS filename,
                          d.storage_ref,
                          d.parts AS doc_parts, d.part_type AS doc_part_type
                          {shared.facts_sql(filters)}
                   FROM item_text it
                   JOIN files d ON d.id = it.file_id
                   WHERE it.item_type = ? AND it.item_id = ?{scope}
                     AND it.file_version = d.content_version
                   ORDER BY it.step_key DESC"""


#: How many rows past the ones still missing a hydration reads in one go. A
#: candidate whose row has left the current generation is skipped, and the
#: slack covers a few of those without a second round trip.
_HYDRATE_SLACK = 8


def _item_rows(conn, item_type: str, item_ids: list[int],
               filters: dict | None = None) -> dict[int, object]:
    """The projected rows behind several dense hits, in ONE statement: item id
    -> the row `_item_row_sql` would have answered for that id alone.

    Same scope, same generation clause, same choice between two readings of an
    item (the greatest step key, which is what `ORDER BY it.step_key DESC` with
    a single fetch picked). It replaces a statement per candidate: thirty round
    trips per arm to the database, about a millisecond each on the live
    Postgres, for rows the index answers in a tenth of that."""
    if not item_ids:
        return {}
    steps = shared.text_steps(filters)
    scope = ("" if steps is None
             else f" AND {shared.steps_sql(steps, 'it.step_key')}")
    scope += shared.as_if_sql(filters, "it")
    marks = ",".join("?" for _ in item_ids)
    rows = conn.execute(
        f"""SELECT it.item_type, it.item_id, it.file_id,
                   it.file_version, it.ordinal, it.locator, it.text,
                   COALESCE(NULLIF(d.filename, ''), d.name) AS filename,
                   d.storage_ref,
                   d.parts AS doc_parts, d.part_type AS doc_part_type
                   {shared.facts_sql(filters)}
            FROM item_text it
            JOIN files d ON d.id = it.file_id
            WHERE it.item_type = ? AND it.item_id IN ({marks}){scope}
              AND it.file_version = d.content_version
            ORDER BY it.item_id, it.step_key DESC""",
        (item_type, *item_ids)).fetchall()
    out: dict[int, object] = {}
    for row in rows:
        out.setdefault(int(row["item_id"]), row)
    return out


def _item_hits(conn, item_type: str, ids, sims, limit: int,
               filters: dict | None = None) -> list[dict]:
    """The rows behind the top scores, as passage hits.

    Read out of `item_text` and not out of `items`, for the same reason the
    keyword arm does: the projection carries the file, the GENERATION, the
    ordinal and the address beside the text. The generation clause is the
    load-bearing half — the projection holds two generations side by side while
    a changed file is re-derived, and a vector set outlives the bytes it was
    made from. A hit whose row has fallen out of the current generation is
    dropped rather than shown: it would read exactly like a report and be one
    that no longer exists.

    No page number is invented. `shared.as_hit` puts one in only where the
    type's own locator has one, which for a picture that IS its file is never.

    `filename` falls back to the file's tree NAME, as `visuals._load_items`
    does: `files.filename` is the column the PDF ingest fills, and a
    file that arrived through the tree — a mirrored share, an upload into a
    project, which is how a standalone picture gets here at all — has only
    `name`. A nameless hit is a citation nobody can follow.

    The candidates are walked in exactly the order they always were — the same
    `argsort`, stopping at the first non-finite score or at `limit` — and their
    rows are read in batches (`_item_rows`): the ones still needed plus a
    little slack, again only if some of those had no row.
    """
    from backend.data.search import shared

    order = np.argsort(-sims)
    hits: list[dict] = []
    at = 0
    while len(hits) < limit and at < len(order):
        want = limit - len(hits) + _HYDRATE_SLACK
        batch = []
        while at < len(order) and len(batch) < want:
            idx = order[at]
            if not np.isfinite(sims[idx]):
                break
            batch.append(idx)
            at += 1
        if not batch:
            break
        rows = _item_rows(conn, item_type, [int(ids[i]) for i in batch],
                          filters)
        for idx in batch:
            if len(hits) >= limit:
                break
            row = rows.get(int(ids[idx]))
            if row is None:
                continue
            hit = shared.as_hit(row, filters)
            hit["snippet"] = re.sub(r"\s+", " ", hit.pop("text") or "")[:240]
            hit["score"] = float(sims[idx])
            hits.append(hit)
        if len(batch) < want:
            # The walk stopped at a non-finite score or at the end: nothing
            # past it can become a hit.
            break
    return hits


def search_items_dense(conn, query: str, limit: int = 10,
                       filters: dict | None = None,
                       model: str | None = None,
                       step_key: str | None = None,
                       source_step: str | None = None,
                       item_type: str | None = None) -> list[dict]:
    """Dense search over the text vectors of ONE content type."""
    model = model or EMBED_MODEL
    if not (step_key and item_type):
        return []
    ids, doc_ids, mat = _load_matrix(conn, "item", step_key, source_step,
                                     item_type)
    if ids is None:
        return []
    sims = _mask_by_docs(mat @ embed_query(query, model=model), doc_ids,
                         _allowed_docs(conn, filters),
                         _hidden_docs(conn, filters))
    return _item_hits(conn, item_type, ids, sims, limit, filters)


def search_items_visual(conn, query: str, limit: int = 10,
                        filters: dict | None = None,
                        model: str | None = None,
                        step_key: str | None = None,
                        source_step: str | None = None,
                        item_type: str | None = None) -> list[dict]:
    """Visual search over the picture vectors of ONE contributed type — finds
    it by what it SHOWS, with no description involved."""
    from backend.services import visual_embed
    if not (step_key and item_type):
        return []
    ids, doc_ids, mat = _load_matrix(conn, "item_visual", step_key, source_step,
                                     item_type)
    if ids is None:
        return []
    sims = _mask_by_docs(mat @ visual_embed.embed_query(query, model=model),
                         doc_ids, _allowed_docs(conn, filters),
                         _hidden_docs(conn, filters))
    return _item_hits(conn, item_type, ids, sims, limit, filters)


#: How many passages found below a candidate it carries for the reranker
#: (`found_below`): the words that matched where they matched.
FOUND_BELOW = 3


def rrf(*ranked_lists: list[dict], key, limit: int = 10,
        k_rrf: int = K_RRF, families: list[str] | None = None,
        reserve: int = 0) -> list[dict]:
    """Reciprocal Rank Fusion of several hit lists (rank fusion instead of score
    fusion: BM25 "smaller is better" and cosine "larger is better" are not
    comparable). `key` maps a hit to its identity.

    An item counts once per list, at its best rank (2026-11-29): three
    passages of one page in the passage arm are one vote for the page, not
    three — they were summed, and a page with many short passages outranked
    the page that answered.

    `families` (one label per list) fuses lists of one SIGNAL first, by the
    best rank an item has in any of them, and sums across families only: the
    page vector and the passage vector of a page are one dense judgement,
    BM25 and the keyword arm over a deep reading one lexical one. Summed per
    arm, a page that is analysed at every level stood in four arms and one
    analysed at the lowest in one, and RRF read the analysis level as
    relevance.

    `reserve`: every list's best `reserve` items are in the result whatever
    their fused score — the pool a reranker reads must hold what each arm
    found best, or an arm that alone can see a page (BM25 for a page without
    vectors) loses it to the sums of the others before the cross-encoder ever
    judges it.

    The representative of an item is its first hit; what other lists found
    BELOW it (a passage, a deep reading reported at its page,
    `matched_type`) rides along as `found_below`, so the reranker reads the
    words that matched even where the keyword ladder's page hit came first."""
    labels = list(families or range(len(ranked_lists)))
    best: dict = {}      # (family, key) -> best rank
    first: dict = {}
    below: dict = {}
    tops: list = []
    for label, hits in zip(labels, ranked_lists):
        seen: set = set()
        for rank, h in enumerate(hits):
            k = key(h)
            if k in seen:
                continue
            seen.add(k)
            if len(seen) <= reserve:
                tops.append(k)
            slot = (label, k)
            if rank < best.get(slot, rank + 1):
                best[slot] = rank
            first.setdefault(k, h)
            if h.get("matched_type") and h.get("matched_type") != h.get("item_type"):
                found = below.setdefault(k, [])
                text = (h.get("snippet") or "").strip()
                if text and text not in [f["snippet"] for f in found] \
                        and len(found) < FOUND_BELOW:
                    found.append({"type": h["matched_type"], "snippet": text})
    scores: dict = {}
    for (_, k), rank in best.items():
        scores[k] = scores.get(k, 0.0) + 1.0 / (k_rrf + rank + 1)
    order = sorted(scores, key=lambda k: -scores[k])
    chosen = order[:limit]
    if reserve:
        must = list(dict.fromkeys(k for k in tops if k not in chosen))
        if must:
            kept = set(tops)
            free = [k for k in reversed(chosen) if k not in kept]
            for k in must[:len(free)]:
                chosen.remove(free.pop(0))
                chosen.append(k)
            chosen.sort(key=lambda k: -scores[k])
    out = []
    for k in chosen:
        h = dict(first[k])
        h["score"] = round(scores[k], 5)
        if below.get(k):
            h["found_below"] = below[k]
        out.append(h)
    return out


def arm_family(channel_id: str) -> str:
    """The signal an arm of the hybrid retrieval reads: `lexical` (the
    keyword ladder, the keyword arms over what is reported upward), `dense`
    (the text vectors), `visual` (the picture vectors)."""
    name = str(channel_id)
    if name == "bm25" or name.startswith("keyword:"):
        return "lexical"
    if name.startswith("items-visual:"):
        return "visual"
    return "dense"


def _fuse_key(hit: dict) -> tuple:
    """What makes two hits from two retrieval arms the same find.

    The address, and the report alone where there is none — a filename match is
    about the report and nothing smaller. The fallback used to be
    (filename, page), which is a comparison only a report can take part in.

    Every arm produces an address now, the fine one included: a hit on an
    evidence unit is reported at the part that holds it (`_at_passage`), so
    three units of one page and the page's own vector and the keyword ladder
    all fuse onto one find."""
    if hit.get("item_type") and hit.get("item_id") is not None:
        return (hit["item_type"], hit["item_id"])
    return (hit.get("filename"), None)


def search_hybrid(conn, query: str, limit: int = 10, candidates: int = 30,
                  k_rrf: int = K_RRF, model: str | None = None,
                  filters: dict | None = None,
                  lang: str | None = None,
                  visual_model: str | None = None,
                  channels_declared: list[dict] | None = None,
                  reserve: int = 0,
                  ) -> tuple[list[dict], list[str], list[dict]]:
    """Hybrid passage retrieval: BM25 (the tolerant search ladder) plus one
    dense arm per vector channel the graph declares, fused over RRF on the item
    each arm found.

    Evidence units are among the channels and are no longer a parameter. They
    were the one arm wired by hand — `evidence_step`, threaded from a config
    key, over a vector table of their own — and the graph declares them like
    everything else now (`graph.vector_channels`). Their hits are reported at
    the part that holds them, so the citation contract stays at the part level.

    Returns (hits, hints, channels). `channels` is the transparency record:
    one entry per retrieval arm with count and timing (and the error when an
    arm failed — a broken side channel degrades, it does not take the search
    down). Hits keep the search_pages() fields. `reserve`: every arm's best
    that many are in the result (`rrf`) — for a pool a reranker reads."""
    from backend.data.search import shared as _shared
    from backend.data.search.shared import DEFAULT_LANG

    # Whose projection every arm reads, resolved once and carried in the
    # filters — the dense arms display out of `item_text` too, and a fusion
    # whose halves came from two pipelines would rank one graph's page against
    # another's.
    filters = _shared.with_state(conn, filters)
    query = spell(query)   # every arm and the reranker read the stored spelling
    with one_look():
        return _search_hybrid(conn, query, limit, candidates, k_rrf, model,
                              filters, lang or DEFAULT_LANG, visual_model,
                              channels_declared, reserve)


def _search_hybrid(conn, query: str, limit: int, candidates: int, k_rrf: int,
                   model: str | None, filters: dict, lang: str,
                   visual_model: str | None,
                   channels_declared: list[dict] | None,
                   reserve: int = 0,
                   ) -> tuple[list[dict], list[str], list[dict]]:
    """`search_hybrid` inside its one look at the vector sets.

    The ORDER of the work is what changed on 2026-09-25, not the work: the
    arms are laid out first (whether each set holds vectors), the query
    embedding they share is sent off, and only then does the keyword ladder
    run — so the embedding round trip is spent while the ladder queries the
    index, instead of after it. The records keep their order (keyword first,
    then one per arm) and each arm's `ms` is what the arm itself took; the
    embedding's own duration rides along as `embed_ms` on the arms that
    waited for it."""
    from backend.data.search import search_pages_tolerant  # avoid a circular import

    channels: list[dict] = []

    # One arm per item type the graph declares a channel for. The page arm is
    # among them and is nothing special — it was a separate `dense` channel
    # over `page_vectors` until 2026-08-24, which is what a corpus with one
    # kind of passage and one table for it looks like from the retrieval side.
    arms = _passage_arms(conn, query, limit=candidates, filters=filters,
                         model=model, channels_declared=channels_declared,
                         visual_model=visual_model)
    embedding = None
    if any(name.startswith("items:") for name, _ in arms):
        # The same effective model the text arms embed with
        # (`search_items_dense`), so the vector lands under their key.
        embedding = prefetch_query(query, model or EMBED_MODEL)

    def _timed(channel_id: str, fn) -> list[dict]:
        t0 = time.time()
        entry: dict = {"id": channel_id, "count": 0,
                       "ms": 0}
        try:
            found = fn() or []
        except Exception as exc:   # noqa: BLE001
            # A broken arm degrades the search, it does not take it down —
            # but it must not degrade silently: the reason goes to the log
            # and, through the channel record, into the trace.
            log.warning("retrieval channel %s failed: %s", channel_id, exc)
            entry["error"] = str(exc)[:200]
            found = []
        entry["ms"] = int((time.time() - t0) * 1000)
        entry["count"] = len(found)
        channels.append(entry)
        return found

    t0 = time.time()
    bm25_hits, hints, _ = search_pages_tolerant(
        conn, query, limit=candidates, filters=filters, lang=lang)
    channels.append({"id": "bm25", "count": len(bm25_hits),
                     "ms": int((time.time() - t0) * 1000)})
    # The keyword side of what is reported upward (2026-09-28): a deep
    # reading is in the index under its own type, which the ladder above
    # never looks in (`shared.passage_types`), so a number that only a
    # diagram carries would be findable by meaning and not by the number.
    # One arm per such type the state declares, each hit walked up to its
    # page, fused by the page's address like every other arm.
    keyword_hits = [
        _timed(f"keyword:{item_type}", lambda t=item_type:
               _sub_passage_keyword_hits(conn, query, candidates, filters, t))
        for item_type in keyword_upward_types(channels_declared)]

    item_hits = [_timed(name, arm) for name, arm in arms]
    if embedding is not None:
        # An arm that used the vector has waited for it, so the thread is
        # finishing its last line; one that failed before it asked may leave
        # it running, and that is not worth more than a moment here.
        embedding["done"].join(timeout=0.05)
    if embedding is not None and embedding.get("ms") is not None:
        for entry in channels:
            if str(entry["id"]).startswith("items:"):
                entry["embed_ms"] = embedding["ms"]

    names = (["bm25"] + [f"keyword:{t}" for t in
                         keyword_upward_types(channels_declared)]
             + [name for name, _ in arms])
    lists = [bm25_hits, *keyword_hits, *item_hits]
    ranked = [(arm_family(name), hits) for name, hits in zip(names, lists)
              if hits]
    if len(ranked) <= 1:      # nothing to fuse (no vectors yet): pure BM25
        only = ranked[0][1] if ranked else []
        return only[:limit], hints, channels
    # Fused by ADDRESS: the same page found by four different arms is one hit,
    # and "the same page" is the same item — a filename and a page number are
    # only the same thing while everything in the corpus is a report page.
    # By signal family, each arm's best kept for the pool (`rrf`).
    fused = rrf(*(hits for _, hits in ranked), key=_fuse_key, limit=limit,
                k_rrf=k_rrf, families=[family for family, _ in ranked],
                reserve=reserve)
    return fused, hints, channels

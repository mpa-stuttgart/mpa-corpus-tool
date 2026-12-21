"""A hybrid search asks the database and the embedder each question once.

Measured on the live agent turns of 24.09. (MLflow): a `search` took ~550 ms,
of which the keyword ladder ~350 ms and the one dense arm ~155 ms — and the arm
was mostly waiting: ~70 ms for the query embedding (Ollama's own log), a
freshness COUNT asked twice per vector set (7.9 ms each on the live Postgres),
and one statement per candidate to read the thirty rows behind the top scores.

Three changes, none of which may move a hit:

  * the rows behind a dense arm's candidates are read in batches, walked in
    exactly the order the one-row walk used;
  * within one search each vector set and each filter clause is asked about
    once (`embeddings.one_look`);
  * the query embedding is sent before the keyword ladder and awaited after
    it, and nothing is asked twice.

The first test pins the ORDER a hybrid search returns on a fixed corpus; the
list was produced by the code before these changes (2026-09-25) and has to
come out of the code after them.
"""
from __future__ import annotations

import random
import threading
import time

import numpy as np
import pytest

from backend.data import embeddings
from backend.data.search import shared
from mpa_corpus import content, graph, projection, tree, work

DIM = 8
FILES = 6
PAGES = 8
WORDS = ("Schweißnaht Wärmeeinflusszone Gefüge Härte Riss Reparatur Probe "
         "Zugversuch Stahl Kupfer Korrosion Befund Bewertung Ergebnis").split()
FILLER = "der die das und mit von im auf wurde ist eine zur nach".split()


def _unit(rng: np.random.Generator) -> np.ndarray:
    v = rng.standard_normal(DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def _corpus(conn) -> dict:
    """Six reports of eight pages, text and vectors from fixed seeds.

    Three things a dense arm has to walk past are built in: a report whose
    rows are of an older generation than the file (`content_version` 2), and
    four pages with a second reading under a foreign step key — which an
    unscoped read answers with, and a scoped one never sees."""
    pipeline = graph.active_pipeline(conn)
    publish = work.projection_step(pipeline, content.PAGE)
    channel = next(c for c in graph.vector_channels(pipeline)
                   if c["item_type"] == content.PAGE)
    rng = random.Random(11)
    nrng = np.random.default_rng(11)
    item_id = 0
    rows = []
    for n in range(FILES):
        project_id = tree.create_project(conn, f"Vorhaben {n}")
        name = f"Bericht-{n}.pdf"
        file_id = tree.add_file(conn, project_id, name, "application/pdf",
                                tree.BUILTIN_STORAGE, f"p/{name}",
                                filename=name)
        tree.set_primary(conn, project_id, file_id)
        for p in range(1, PAGES + 1):
            item_id += 1
            conn.execute(
                "INSERT INTO items (id, file_id, file_version, type, ordinal,"
                " locator) VALUES (?, ?, 1, ?, ?, ?)",
                (item_id, file_id, content.PAGE, p - 1, '{"page_no": %d}' % p))
            text = " ".join(rng.choice(WORDS if rng.random() < 0.4 else FILLER)
                            for _ in range(40))
            projection.put_item_text(conn, content.PAGE, item_id, file_id,
                                     text, ordinal=p - 1,
                                     locator={"page_no": p}, file_version=1,
                                     step_key=publish)
            if item_id % 11 == 0:
                projection.put_item_text(
                    conn, content.PAGE, item_id, file_id,
                    "Fremde Lesart " + text, ordinal=p - 1,
                    locator={"page_no": p}, file_version=1,
                    step_key="ffffffffffffffff")
            rows.append((content.PAGE, item_id, channel["vector_step"], "m",
                         DIM, _unit(nrng).tobytes(), "2026-09-25T00:00:00Z"))
    conn.executemany(
        "INSERT INTO item_vectors (item_type, item_id, step_key, model, dim,"
        " vector, embedded_at) VALUES (?,?,?,?,?,?,?)", rows)
    # Report 3 was re-read: its rows are of generation 1, the file is at 2.
    conn.execute("UPDATE files SET content_version = 2 WHERE filename = ?",
                 ("Bericht-3.pdf",))
    conn.commit()
    embeddings.forget_matrices()
    return {"pipeline": pipeline, "publish": publish, "channel": channel,
            "channels": graph.vector_channels(pipeline)}


def _query_vector(text: str) -> np.ndarray:
    return _unit(np.random.default_rng(sum(map(ord, text))))


@pytest.fixture()
def corpus(db, monkeypatch):
    conn = db.connect()
    built = _corpus(conn)
    # The embedder below `embed_query`, so the memo and the prefetch are the
    # code under test and not a stand-in.
    calls: list[str] = []

    def embed_texts(texts, model=None, timeout=None, role="passage",
                    num_ctx=None):
        calls.extend(texts)
        return [_query_vector(t) for t in texts]

    monkeypatch.setattr(embeddings, "embed_texts", embed_texts)
    embeddings._query_memo.clear()
    built["calls"] = calls
    built["conn"] = conn
    yield built
    conn.close()


def _state(conn, built) -> dict:
    return shared.with_state(conn, None, {
        "text_steps": [built["publish"]], "attribute_steps": None,
        "fields": []})


def _hybrid(conn, built, query, **kw):
    return embeddings.search_hybrid(
        conn, query, limit=kw.pop("limit", 8), candidates=30, model="m",
        filters=kw.pop("filters", _state(conn, built)), lang="de",
        channels_declared=built["channels"], **kw)


# The order the code before 2026-09-25 returned for these queries on this
# corpus: the page item id of each fused hit, best first (all `mpa/page`).
PINNED = {
    "Wärmeeinflusszone Gefüge": [8, 22, 17, 44, 46, 3, 33, 16],
    "Riss Reparatur Stahl": [42, 47, 45, 16, 9, 34, 12, 46],
    "Kupfer": [2, 6, 3, 1, 18, 14, 39, 11],
}


@pytest.mark.parametrize("query", sorted(PINNED))
def test_a_hybrid_search_returns_the_order_it_always_did(corpus, query):
    from backend.data import store
    if store.backend_name() != "sqlite":
        # The order is FTS5's BM25 (its IDF, its prefix scoring) fused with the
        # dense arm; pg_textsearch weighs the same random words differently.
        pytest.skip("the pinned order is the SQLite index's")
    hits, _hints, channels = _hybrid(corpus["conn"], corpus, query)
    assert [(h["item_type"], h["item_id"]) for h in hits] \
        == [(content.PAGE, n) for n in PINNED[query]]
    assert [c["id"] for c in channels] == ["bm25", "items:mpa/page"]


def _one_row_walk(conn, item_type, ids, sims, limit, filters=None):
    """The dense arm's hydration as it was until 2026-09-25, verbatim: one
    statement per candidate, best score first."""
    import re

    hits = []
    for idx in np.argsort(-sims):
        if len(hits) >= limit:
            break
        if not np.isfinite(sims[idx]):
            break
        row = conn.execute(embeddings._item_row_sql(filters),
                           (item_type, int(ids[idx]))).fetchone()
        if row is None:
            continue
        hit = shared.as_hit(row, filters)
        hit["snippet"] = re.sub(r"\s+", " ", hit.pop("text") or "")[:240]
        hit["score"] = float(sims[idx])
        hits.append(hit)
    return hits


@pytest.mark.parametrize("limit", [0, 1, 3, 8, 30, 100])
@pytest.mark.parametrize("scope", ["state", "unscoped", "one_report"])
def test_the_batched_rows_are_the_rows_the_one_row_walk_read(corpus, limit,
                                                            scope):
    """Same hits, same order, same fields — across a stale generation, a second
    reading of a page, a filter that masks most scores to -inf, and a limit
    past the number of candidates."""
    conn = corpus["conn"]
    step = corpus["channel"]["vector_step"]
    ids, doc_ids, mat = embeddings._load_matrix(conn, "item", step, "",
                                                content.PAGE)
    sims = mat @ _query_vector("Gefüge")
    filters = None
    if scope == "state":
        filters = _state(conn, corpus)
    elif scope == "one_report":
        filters = dict(_state(conn, corpus), file_id=2)
        sims = embeddings._mask_by_docs(
            sims, doc_ids, embeddings._allowed_docs(conn, filters))
    old = _one_row_walk(conn, content.PAGE, ids, sims, limit, filters)
    new = embeddings._item_hits(conn, content.PAGE, ids, sims, limit, filters)
    assert new == old
    if scope == "unscoped" and limit >= 30:
        # The corpus really does exercise the second reading and the stale
        # generation, or this comparison proves less than it says.
        assert any(h["snippet"].startswith("Fremde Lesart") for h in new)
    assert all(h["filename"] != "Bericht-3.pdf" for h in new)


class _Counting:
    """A connection that counts what it is asked."""

    def __init__(self, conn):
        self._conn = conn
        self.statements: list[str] = []

    def execute(self, sql, *a, **k):
        self.statements.append(sql)
        return self._conn.execute(sql, *a, **k)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_each_vector_set_is_asked_about_once_per_search(corpus):
    conn = _Counting(corpus["conn"])
    _hybrid(conn, corpus, "Wärmeeinflusszone Gefüge")
    fresh = [s for s in conn.statements if "MAX(v.embedded_at)" in s]
    rows = [s for s in conn.statements if "it.item_id IN" in s]
    one_row = [s for s in conn.statements if "it.item_id = ?" in s]
    allowed = [s for s in conn.statements
               if "SELECT d.id FROM files d" in s and "WHERE NOT" not in s]
    hidden = [s for s in conn.statements
              if "SELECT d.id FROM files d WHERE NOT" in s]
    assert len(fresh) == 1          # was 2: `searchable`, then the arm
    assert len(rows) == 1           # was 30: one per candidate
    assert one_row == []
    assert allowed == []            # no clause, nothing to ask
    # What is outside the holdings (the chat uploads) is asked once per
    # search, whatever the number of arms — a small set, masked out.
    assert len(hidden) == 1
    # And the next search asks again — the memo is the search's, not the
    # process's, so a vector written in between is seen.
    conn.statements.clear()
    _hybrid(conn, corpus, "Wärmeeinflusszone Gefüge")
    assert len([s for s in conn.statements if "MAX(v.embedded_at)" in s]) == 1


def test_a_vector_written_between_two_searches_is_found_by_the_second(corpus):
    conn = corpus["conn"]
    step = corpus["channel"]["vector_step"]
    before = embeddings._load_matrix(conn, "item", step, "", content.PAGE)[0]
    conn.execute("DELETE FROM item_vectors WHERE item_id = 1")
    conn.commit()
    after = embeddings._load_matrix(conn, "item", step, "", content.PAGE)[0]
    assert len(after) == len(before) - 1
    with embeddings.one_look():
        first = embeddings._load_matrix(conn, "item", step, "", content.PAGE)
        conn.execute("DELETE FROM item_vectors WHERE item_id = 2")
        conn.commit()
        # Inside one look the set is the one the look saw.
        assert embeddings._load_matrix(conn, "item", step, "",
                                       content.PAGE)[0] is first[0]
    assert len(embeddings._load_matrix(conn, "item", step, "",
                                       content.PAGE)[0]) == len(after) - 1


def test_a_filter_clause_is_asked_once_and_no_clause_not_at_all(corpus):
    conn = _Counting(corpus["conn"])
    state = _state(corpus["conn"], corpus)
    assert embeddings._allowed_docs(conn, state) is None
    assert conn.statements == []
    scoped = dict(state, file_id=2)
    with embeddings.one_look():
        assert embeddings._allowed_docs(conn, scoped) == {2}
        assert embeddings._allowed_docs(conn, scoped) == {2}
    assert len(conn.statements) == 1


def test_the_query_embedding_runs_beside_the_ladder_and_is_sent_once(
        corpus, monkeypatch):
    """The embedding is on its way before the keyword ladder starts, the arm
    waits for THAT request, and its duration is on the arm's record."""
    import backend.data.search as search_package

    events: list[tuple[str, float]] = []
    real_ladder = search_package.search_pages_tolerant

    def ladder(*a, **k):
        events.append(("ladder-start", time.perf_counter()))
        time.sleep(0.05)
        try:
            return real_ladder(*a, **k)
        finally:
            events.append(("ladder-end", time.perf_counter()))

    def slow_embed(texts, model=None, timeout=None, role="passage",
                   num_ctx=None):
        events.append(("embed-start", time.perf_counter()))
        time.sleep(0.04)
        corpus["calls"].extend(texts)
        return [_query_vector(t) for t in texts]

    monkeypatch.setattr(search_package, "search_pages_tolerant", ladder)
    monkeypatch.setattr(embeddings, "embed_texts", slow_embed)
    hits, _hints, channels = _hybrid(corpus["conn"], corpus, "Riss Reparatur")
    at = dict(events)
    assert at["embed-start"] < at["ladder-end"]
    assert corpus["calls"] == ["Riss Reparatur"]
    arm = next(c for c in channels if c["id"] == "items:mpa/page")
    assert arm["embed_ms"] >= 40
    # The arm did not wait for the whole embedding after the ladder: it was
    # done while the ladder ran.
    assert arm["ms"] < 40
    assert hits


def test_a_failed_embedding_is_the_arms_failure_and_is_asked_again(
        corpus, monkeypatch):
    attempts: list[str] = []

    def broken(texts, model=None, timeout=None, role="passage", num_ctx=None):
        attempts.extend(texts)
        raise RuntimeError("embedder down")

    monkeypatch.setattr(embeddings, "embed_texts", broken)
    hits, _hints, channels = _hybrid(corpus["conn"], corpus, "Riss")
    arm = next(c for c in channels if c["id"] == "items:mpa/page")
    assert "embedder down" in arm["error"]
    # The keyword arm still answered: a broken side channel degrades.
    assert channels[0]["id"] == "bm25" and hits
    before = len(attempts)
    _hybrid(corpus["conn"], corpus, "Riss")
    assert len(attempts) > before     # not remembered as an answer
    assert ("m", "Riss") not in embeddings._query_memo


def test_one_embedding_is_sent_for_many_callers_of_the_same_query(
        corpus, monkeypatch):
    gate = threading.Event()
    sent: list[str] = []

    def slow(texts, model=None, timeout=None, role="passage", num_ctx=None):
        sent.extend(texts)
        gate.wait(2)
        return [_query_vector(t) for t in texts]

    monkeypatch.setattr(embeddings, "embed_texts", slow)
    out: list[np.ndarray] = []
    threads = [threading.Thread(
        target=lambda: out.append(embeddings.embed_query("Gefüge", "m")))
        for _ in range(6)]
    for th in threads:
        th.start()
    time.sleep(0.05)
    gate.set()
    for th in threads:
        th.join(5)
    assert sent == ["Gefüge"]
    assert len(out) == 6 and all(v is out[0] for v in out)

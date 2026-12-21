"""One text the embedding model cannot embed costs that text, not its batch.

2026-12-17: the embedding service computed in float16, two texts of 128
overflowed into a NaN, and vLLM refused every batch they were in with a 400.
`store.item` raised on the batch, the scheduler backed off and drew the same
batch again: nine hours, no vector, 126 good texts thrown away with the two.

Now a refused batch is split down to the text (`embed.embed_each`), the
vectors that came back are stored, and the refused item is settled with a
final `error` row that names what the service said. A refusal is believed
only beside an answer: a request refused whatever it carries (checked with a
control text) still fails the slice, so a misconfigured service cannot mark
a corpus of good items failed.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from mpa_corpus import content, graph as pipelines, runner, statements, work
from mpa_corpus import embed as embeddings
from mpa_corpus.ports import EmbedRefused
from mpa_corpus.testing import seed_document

PUBLISH = "publish"
GOOD = "Ein Text, lang genug für einen Vektor."
POISON = "Ein Text, an dem das Modell überläuft."


def _service(calls, refuse=lambda part: any("überläuft" in t for t in part)):
    def embed_texts(texts, **kw):
        calls.append(list(texts))
        if refuse(texts):
            raise EmbedRefused("400 Out of range float values are not JSON"
                               " compliant: nan")
        return [np.ones(3, dtype=np.float32) / np.sqrt(3) for _ in texts]
    return embed_texts


def test_a_batch_of_64_loses_only_its_one_bad_text(monkeypatch):
    calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _service(calls))
    texts = [GOOD] * 64
    texts[37] = POISON
    vectors, refused = embeddings.embed_each(texts, model="embed-test")
    assert list(refused) == [37] and "nan" in refused[37]
    assert vectors[37] is None
    assert all(v is not None for i, v in enumerate(vectors) if i != 37)
    # Halving down to the text: a pass per level, not a call per text.
    assert len(calls) <= 1 + 2 * 6


def test_a_nan_in_a_good_answer_is_narrowed_the_same_way(monkeypatch):
    def embed_texts(texts, **kw):
        if POISON in texts:
            raise embeddings.Unembeddable("embedding is not a finite vector")
        return [np.ones(3, dtype=np.float32) for _ in texts]
    monkeypatch.setattr(embeddings, "embed_texts", embed_texts)
    vectors, refused = embeddings.embed_each([GOOD, POISON, GOOD], model="m")
    assert list(refused) == [1] and "finite" in refused[1]
    assert vectors[0] is not None and vectors[2] is not None


def test_a_request_refused_whatever_it_carries_fails_the_slice(monkeypatch):
    calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts",
                        _service(calls, refuse=lambda part: True))
    with pytest.raises(EmbedRefused):
        embeddings.embed_each([GOOD, GOOD], model="m")
    assert calls[-1] == [embeddings.CONTROL_TEXT]


def test_texts_refused_beside_a_good_control_text_are_the_texts(monkeypatch):
    calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _service(calls))
    vectors, refused = embeddings.embed_each([POISON, POISON], model="m")
    assert vectors == [None, None] and sorted(refused) == [0, 1]
    assert calls[-1] == [embeddings.CONTROL_TEXT]


def test_an_outage_is_never_narrowed(monkeypatch):
    calls: list = []

    def away(texts, **kw):
        calls.append(texts)
        raise ConnectionError("service unreachable")
    monkeypatch.setattr(embeddings, "embed_texts", away)
    with pytest.raises(ConnectionError):
        embeddings.embed_each([GOOD] * 8, model="m")
    assert len(calls) == 1


# --- the step ----------------------------------------------------------------

def _pipeline(conn):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": PUBLISH, "kind": "store.item",
         "params": {"embed": True, "model": "embed-test", "min_chars": 0}},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": PUBLISH,
         "to_port": "text"},
    ]
    created = pipelines.create(conn, "Publish", nodes, edges)
    return pipelines.get_pipeline(conn, created["id"])


def _node(pipeline, node_id=PUBLISH):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _read(conn, pipeline, page, text):
    compose = _node(pipeline, "compose")
    statements.put_reading(conn, content.PAGE, page, compose["step_key"], text)
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
        " target_id, outcome, created_at)"
        " VALUES (?,?,?,'out','2026-12-17T00:00:00Z')",
        (compose["step_key"], content.target_kind(content.PAGE), page))
    conn.commit()


def _run(conn, pipeline):
    node = _node(pipeline)
    ids = work.pending_items(conn, pipeline, node)
    if ids:
        runner.run(conn, pipeline, node, ids)
    return ids


def _vectors(conn, pipeline) -> set[int]:
    return {int(r[0]) for r in conn.execute(
        "SELECT item_id FROM item_vectors WHERE step_key = ? AND item_type = ?",
        (_node(pipeline)["step_key"], content.PAGE))}


def _errors(conn, pipeline) -> dict[int, dict]:
    return {int(r[0]): json.loads(r[1]) for r in conn.execute(
        "SELECT target_id, detail FROM step_results WHERE step_key = ?"
        " AND outcome = 'error'", (_node(pipeline)["step_key"],))}


@pytest.fixture
def report(db, monkeypatch):
    monkeypatch.setattr(embeddings, "embed_texts", _service([]))
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=3, name="A.pdf")
    yield conn
    conn.close()


def _arrive(conn, pipeline):
    divide = _node(pipeline, "divide")
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?,1,'out','2026-12-17T00:00:00Z')",
        (divide["step_key"], content.target_kind(content.FILE)))
    conn.commit()


def test_the_step_stores_the_rest_and_settles_the_bad_item(report):
    conn = report
    pipeline = _pipeline(conn)
    _arrive(conn, pipeline)
    _read(conn, pipeline, 101, GOOD)
    _read(conn, pipeline, 102, POISON)
    _read(conn, pipeline, 103, GOOD)

    assert _run(conn, pipeline) == [101, 102, 103]
    assert _vectors(conn, pipeline) == {101, 103}
    errors = _errors(conn, pipeline)
    assert list(errors) == [102]
    assert "nan" in errors[102]["error"] and errors[102]["model"] == "embed-test"
    # Settled: the step drains instead of drawing the same batch again.
    assert _run(conn, pipeline) == []


def test_a_new_text_gets_its_own_chance(report):
    conn = report
    pipeline = _pipeline(conn)
    _arrive(conn, pipeline)
    for page in (101, 102, 103):
        _read(conn, pipeline, page, POISON if page == 102 else GOOD)
    _run(conn, pipeline)
    assert list(_errors(conn, pipeline)) == [102]

    _read(conn, pipeline, 102, "Eine bessere Lesung derselben Seite.")
    assert _run(conn, pipeline) == [102]
    assert _errors(conn, pipeline) == {}
    assert _vectors(conn, pipeline) == {101, 102, 103}

"""Raising a file from `minimal` to `minimal-plus` embeds, and publishes
nothing again.

The tier exists for a measurement in two passes (2026-12-19): one that
publishes text and embeds nothing, one that embeds every published text and
recomputes nothing else. That rests on the vector being an ASPECT: aspects are
not in the step key, so both passes are the same step, and the second finds
its texts published and computes only the vectors. Had `embed` been the
switch, the second pass would have been a new key and every text written
again.
"""
from __future__ import annotations

import numpy as np
import pytest

from mpa_corpus import aspects, content, graph as pipelines, runner, statements, work
from mpa_corpus import embed as embeddings
from mpa_corpus.testing import seed_document

PUBLISH = "project_page"
TEXT = "Ein Text, lang genug für einen Vektor."


def _pipeline(conn):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        # The page projection as the seed and the rebuild draw it.
        {"node_id": PUBLISH, "kind": "store.item",
         "params": {"model": "embed-test", "min_chars": 0},
         "aspects": {"text": list(pipelines._UP_FROM_MINIMAL),
                     "vector": list(pipelines._UP_FROM_MINIMAL_PLUS)}},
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


def _level(conn, tier):
    conn.execute("UPDATE files SET aspects = ? WHERE id = 1", (f'["{tier}"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()


def _compose(conn, pipeline):
    divide, compose = _node(pipeline, "divide"), _node(pipeline, "compose")
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?,1,'out','2026-12-19T00:00:00Z')",
        (divide["step_key"], content.target_kind(content.FILE)))
    for page in (101, 102):
        statements.put_reading(conn, content.PAGE, page, compose["step_key"], TEXT)
        conn.execute(
            "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
            " target_id, outcome, created_at)"
            " VALUES (?,?,?,'out','2026-12-19T00:00:00Z')",
            (compose["step_key"], content.target_kind(content.PAGE), page))
    conn.commit()


def _vectors(conn, pipeline) -> set[int]:
    return {int(r[0]) for r in conn.execute(
        "SELECT item_id FROM item_vectors WHERE step_key = ? AND item_type = ?",
        (_node(pipeline)["step_key"], content.PAGE))}


def _published(conn, pipeline) -> set[int]:
    return {int(r[0]) for r in conn.execute(
        "SELECT item_id FROM item_text WHERE step_key = ? AND item_type = ?",
        (_node(pipeline)["step_key"], content.PAGE))}


def _run(conn, pipeline):
    node = _node(pipeline)
    ids = work.pending_items(conn, pipeline, node)
    if ids:
        runner.run(conn, pipeline, node, ids)
    return ids


@pytest.fixture
def report(db, monkeypatch):
    monkeypatch.setattr(
        embeddings, "embed_texts",
        lambda texts, **kw: [np.ones(3, dtype=np.float32) for _ in texts])
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    # Every write into the published text, counted.
    conn.execute("CREATE TABLE text_writes (n INTEGER)")
    for event in ("INSERT", "UPDATE", "DELETE"):
        conn.execute(f"CREATE TRIGGER count_text_{event.lower()} AFTER {event}"
                     " ON item_text BEGIN INSERT INTO text_writes VALUES (1); END")
    conn.commit()
    yield conn
    conn.close()


def _text_writes(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM text_writes").fetchone()[0]


def test_minimal_publishes_and_embeds_nothing(report):
    conn = report
    pipeline = _pipeline(conn)
    _compose(conn, pipeline)
    _level(conn, pipelines.TIER_MINIMAL)
    assert _run(conn, pipeline) == [101, 102]
    assert _published(conn, pipeline) == {101, 102}
    assert _vectors(conn, pipeline) == set()
    assert _run(conn, pipeline) == []


def test_raising_to_minimal_plus_writes_vectors_and_no_text(report):
    conn = report
    pipeline = _pipeline(conn)
    _compose(conn, pipeline)
    _level(conn, pipelines.TIER_MINIMAL)
    _run(conn, pipeline)
    key, written = _node(pipeline)["step_key"], _text_writes(conn)
    assert written > 0              # the counter sees a publish

    _level(conn, pipelines.TIER_MINIMAL_PLUS)
    # The same step: the level is not in its key.
    assert _node(pipelines.get_pipeline(conn, pipeline["id"]))["step_key"] == key
    assert _run(conn, pipeline) == [101, 102]
    assert _vectors(conn, pipeline) == {101, 102}
    assert _text_writes(conn) == written, "a text was published again"
    assert _run(conn, pipeline) == []

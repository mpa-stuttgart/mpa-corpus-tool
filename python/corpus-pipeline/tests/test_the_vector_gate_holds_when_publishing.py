"""The vector half of a publish embeds only where the file wants the vector.

`test_the_vector_aspect_narrows.py` pins the DERIVATION: with the vector gate
shut, nothing is pending for the vector half. It never ran the step, and the
step embedded every item of its slice — a slice it gets because the TEXT is
owed as often as because the vector is. A file granted `text` alone therefore
got a vector the moment its text changed, and a demand, whose text half is
ungated, embedded wherever it published.

Three rules, one per test: the step embeds only past the gate; a text that
changed behind a shut gate loses the vector of its old text rather than keeping
it; and a demand publishes the text it asked for without planning a vector the
step will not make — otherwise the same item read as open on every demand
after it.
"""
from __future__ import annotations

import numpy as np
import pytest

from mpa_corpus import aspects, content, graph as pipelines, runner, statements, work
from mpa_corpus import embed as embeddings
from mpa_corpus.testing import seed_document

PUBLISH = "publish"
TEXT = "Ein Text, lang genug für einen Vektor."


def _pipeline(conn):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": PUBLISH, "kind": "store.item",
         "params": {"embed": True, "model": "embed-test", "min_chars": 0},
         "aspects": {"text": ["text"], "vector": ["semantic-search"]}},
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


def _grant(conn, *names):
    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 ('["' + '","'.join(names) + '"]' if names else None,))
    aspects.resolve_file(conn, 1)
    conn.commit()


def _compose(conn, pipeline, text=TEXT):
    """A reading per page under the merge, and the outcome row that makes the
    pages arrive at the projection at all."""
    divide, compose = _node(pipeline, "divide"), _node(pipeline, "compose")
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?,1,'out','2026-09-28T00:00:00Z')",
        (divide["step_key"], content.target_kind(content.FILE)))
    for page in (101, 102):
        statements.put_reading(conn, content.PAGE, page, compose["step_key"],
                               text)
        conn.execute(
            "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
            " target_id, outcome, created_at)"
            " VALUES (?,?,?,'out','2026-09-28T00:00:00Z')",
            (compose["step_key"], content.target_kind(content.PAGE), page))
    conn.commit()


def _vectors(conn, pipeline) -> set[int]:
    return {int(r[0]) for r in conn.execute(
        "SELECT item_id FROM item_vectors WHERE step_key = ? AND item_type = ?",
        (_node(pipeline)["step_key"], content.PAGE))}


def _published(conn, pipeline) -> dict[int, str]:
    return {int(r[0]): r[1] for r in conn.execute(
        "SELECT item_id, text FROM item_text WHERE step_key = ?"
        " AND item_type = ?", (_node(pipeline)["step_key"], content.PAGE))}


def _run(conn, pipeline, ungated=False):
    node = _node(pipeline)
    ids = work.pending_items(conn, pipeline, node, ungated=ungated)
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
    yield conn
    conn.close()


def test_publishing_embeds_only_past_the_vector_gate(report):
    conn = report
    pipeline = _pipeline(conn)
    _compose(conn, pipeline)

    _grant(conn, "text")
    assert _run(conn, pipeline) == [101, 102]
    assert _published(conn, pipeline) == {101: TEXT, 102: TEXT}
    assert _vectors(conn, pipeline) == set()

    _grant(conn, "text", "semantic-search")
    assert _run(conn, pipeline) == [101, 102]
    assert _vectors(conn, pipeline) == {101, 102}


def test_a_changed_text_behind_a_shut_gate_loses_its_old_vector(report):
    conn = report
    pipeline = _pipeline(conn)
    _compose(conn, pipeline)
    _grant(conn, "text", "semantic-search")
    _run(conn, pipeline)
    assert _vectors(conn, pipeline) == {101, 102}

    # Lowered: what was computed stays...
    _grant(conn, "text")
    assert _run(conn, pipeline) == []
    assert _vectors(conn, pipeline) == {101, 102}

    # ...until the text under a vector changes. Page 101 is re-read; its old
    # vector goes and no new one is paid for. Page 102 is untouched.
    compose = _node(pipeline, "compose")
    statements.put_reading(conn, content.PAGE, 101, compose["step_key"],
                           "Eine bessere Lesung derselben Seite.")
    conn.commit()
    assert _run(conn, pipeline) == [101]
    assert _published(conn, pipeline)[101] == "Eine bessere Lesung derselben Seite."
    assert _vectors(conn, pipeline) == {102}


def test_a_demand_publishes_the_text_and_plans_no_vector(report):
    conn = report
    pipeline = _pipeline(conn)
    _compose(conn, pipeline)
    _grant(conn)

    # Nothing is granted, so the regular run owes nothing...
    assert work.pending_items(conn, pipeline, _node(pipeline)) == []
    # ...and a demand publishes the text it asks for, without a vector.
    assert _run(conn, pipeline, ungated=True) == [101, 102]
    assert _published(conn, pipeline) == {101: TEXT, 102: TEXT}
    assert _vectors(conn, pipeline) == set()
    # Served means served: the next demand finds nothing open.
    assert work.pending_items(conn, pipeline, _node(pipeline),
                              ungated=True) == []

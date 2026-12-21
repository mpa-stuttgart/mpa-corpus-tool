import threading
from dataclasses import replace

import numpy as np
import pytest

from mpa_corpus import content, embed, projection, runner, runtime, statements
from mpa_corpus.testing import create_pipeline, seed_document, seed_page_text


def _publication(db, pages=5):
    conn = db.connect()
    pipeline, nodes = create_pipeline(conn)
    ids = seed_document(conn, pages=pages)
    node = nodes["project"]
    node["params"].update(embed=True, model="embed-test", batch=1, min_chars=0)
    for index, item_id in enumerate(ids):
        seed_page_text(conn, item_id, nodes["transcribe"]["step_key"], f"Text {index}")
    conn.commit()
    return conn, pipeline, nodes, ids


def _prefetched():
    current = runtime.current()
    return replace(current, config=replace(current.config, embedding_batch_size=1,
                                           embedding_prefetch=2))


def test_embedding_overlaps_publication_and_only_reads_committed_text(db, monkeypatch):
    conn, pipeline, nodes, ids = _publication(db)
    caller = threading.get_ident()
    calls = []
    key = nodes["project"]["step_key"]

    def model(texts, **kw):
        assert threading.get_ident() != caller
        reader = db.connect()
        try:
            published = {r[0] for r in reader.execute(
                "SELECT text FROM item_text WHERE step_key=?", (key,))}
        finally:
            reader.close()
        assert set(texts) <= published
        if not calls:
            assert len(published) < len(ids)
        calls.extend(texts)
        return [np.array([float(text.rsplit(" ", 1)[1]), 1, 2], dtype=np.float32)
                for text in texts]

    monkeypatch.setattr(embed, "embed_texts", model)
    with runtime.using(_prefetched()):
        runner.run(conn, pipeline, nodes["project"], ids)
    assert sorted(calls) == [f"Text {i}" for i in range(5)]
    rows = conn.execute("SELECT item_id,vector FROM item_vectors WHERE step_key=?", (key,)).fetchall()
    assert len(rows) == len(ids)
    for row in rows:
        vector = np.frombuffer(row["vector"], dtype=np.float32)
        assert vector[0] == ids.index(row["item_id"])
    conn.close()


def test_failed_embedding_commits_new_text_and_removes_stale_vector(db, monkeypatch):
    conn, pipeline, nodes, ids = _publication(db, pages=1)
    monkeypatch.setattr(embed, "embed_texts", lambda texts, **kw: [np.ones(3, dtype=np.float32)])
    runner.run(conn, pipeline, nodes["project"], ids)
    seed_page_text(conn, ids[0], nodes["transcribe"]["step_key"], "Neue Lesung")
    conn.commit()

    def failed(*args, **kwargs):
        raise RuntimeError("interrupted embedding")

    monkeypatch.setattr(embed, "embed_texts", failed)
    with runtime.using(_prefetched()), pytest.raises(RuntimeError, match="interrupted embedding"):
        runner.run(conn, pipeline, nodes["project"], ids)
    reader = db.connect()
    try:
        assert reader.execute("SELECT text FROM item_text WHERE step_key=?",
                              (nodes["project"]["step_key"],)).fetchone()[0] == "Neue Lesung"
        assert reader.execute("SELECT count(*) FROM item_vectors").fetchone()[0] == 0
    finally:
        reader.close()
        conn.close()


def test_batched_origins_preserve_empty_fallback_nested_merges_and_item_types(db):
    conn = db.connect()
    for step, text in (("near", ""), ("merge", "Lesung"), ("inner", "Lesung"),
                       ("read", "Lesung"), ("other", "Andere Lesung")):
        statements.put_reading(conn, content.PAGE, 1, step, text)
    statements.put_reading(conn, "pdf/figure", 1, "near", "Bildtext")
    statements.put_reading(conn, content.PAGE, 2, "read", "Zweite Seite")
    merges = {"merge": ["other", "inner"], "inner": ["read"], "read": ["inner"]}
    steps = ["near", "merge", "read"]
    actual = statements.origins_of(conn, content.PAGE, [1, 2, 3], steps, merges)
    assert actual == {item_id: statements.origin_of(conn, content.PAGE, item_id, steps, merges)
                      for item_id in (1, 2, 3)}
    assert actual[1][0] == "Lesung"
    assert actual[2] == ("Zweite Seite", "read")
    assert actual[3] == ("", "")
    conn.close()


def test_unchanged_publication_does_not_write_but_changed_address_is_refreshed(db):
    conn, _, nodes, ids = _publication(db, pages=1)
    key = nodes["project"]["step_key"]
    args = (conn, content.PAGE, ids[0], 1, "Text")
    projection.put_item_text(*args, locator={"page_no": 1}, step_key=key)
    before = conn.total_changes
    standing = projection.current_rows(conn, content.PAGE, ids, key)
    assert not projection.put_item_text(*args, locator={"page_no": 1}, step_key=key,
                                         existing_row=standing[ids[0]])
    assert conn.total_changes == before
    projection.put_item_text(*args, locator={"page_no": 2}, step_key=key,
                              existing_row=standing[ids[0]])
    row = conn.execute("SELECT locator FROM item_text WHERE step_key=?", (key,)).fetchone()
    assert projection.decode_locator(row[0]) == {"page_no": 2}
    conn.close()

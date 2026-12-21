"""Dense retrieval over a type nobody had written down.

The vector arms read `pages`, `figures` and `evidence_units` — the tables the
platform grew up with, none of which is left (2026-08-25). A plugin's items
live in `items` and their vectors in
`item_vectors` / `item_visual_vectors`, so an `store.item` step wired onto a
plugin's pictures wrote rows that were correct, complete, and read by nothing:
the picture was findable through the keyword ladder (which asks the registry
what a passage type is) and never as a dense hit.

What is tested here is that the vectors are now REACHED, and reached with the
three separations that make the answer honest: the content type (one table
holds every type's vectors), the producing step (two extractions in one graph
are two disjoint sets), and the file generation (the projection deliberately
holds two while a changed file is re-derived).
"""
from __future__ import annotations

import numpy as np
import pytest

from mpa_corpus import content, graph as pipelines, projection, testing, tree
from mpa_corpus import nodes as node_types


PHOTO = "cam/photo"


@pytest.fixture(autouse=True)
def _a_plugin_type():
    """A contributed picture type and the step kind that makes one."""
    content.register(content.ContentType(
        id=PHOTO, parent=content.FILE, locator={},
        name={"de": "Aufnahme"}, visual=content.VISUAL_FILE))
    nt = node_types.NodeType(
        kind="test.pictures", group="ingest", input_type=content.FILE,
        output_type=PHOTO, completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        yield
    finally:
        node_types.NODE_TYPES.pop("test.pictures", None)
        content.reset()


def _graph(conn):
    """extract -> describe -> store (text + its vector) + embed (visual)."""
    nodes = [
        {"node_id": "src", "kind": "source.documents", "params": {}},
        {"node_id": "make", "kind": "test.pictures", "params": {}},
        {"node_id": "describe", "kind": "vision.describe", "params": {}},
        {"node_id": "store", "kind": "store.item", "params": {}},
        {"node_id": "embed_visual", "kind": "embed.visual",
         "params": {}},
    ]
    edges = [("src", "out", "make"), ("make", "out", "describe"),
             ("describe", "out", "store"),
             ("make", "out", "embed_visual")]
    edges = [{"from_node": a, "from_port": p, "to_node": b, "to_port": "in"}
             for a, p, b in edges]
    p = pipelines.create(conn, "Bilder", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _picture(conn, project_id, name, source_step, text, version=1):
    file_id = tree.add_file(conn, project_id, name, "image/png",
                            tree.BUILTIN_STORAGE, f"p/{name}")
    if version != 1:
        conn.execute("UPDATE files SET content_version = ? WHERE id = ?",
                     (version, file_id))
    cur = conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal, locator,"
        " step_key, meta_json, created_at) VALUES (?,?,?,0,'{}',?,'{}',"
        " '2026-08-22T00:00:00Z')", (file_id, version, PHOTO, source_step))
    item_id = int(cur.lastrowid)
    projection.put_item_text(conn, PHOTO, item_id, file_id, text,
                            ordinal=0, locator={}, file_version=version)
    conn.commit()
    return file_id, item_id


def _vector(conn, table, item_id, step_key, vec, at="2026-08-22T00:00:00Z",
            item_type=PHOTO):
    conn.execute(
        f"INSERT OR REPLACE INTO {table} (item_type, item_id, step_key, model,"
        f" dim, vector, embedded_at) VALUES (?,?,?, 'm', 2, ?, ?)",
        (item_type, item_id, step_key,
         np.asarray(vec, dtype=np.float32).tobytes(), at))
    conn.commit()


def _query(monkeypatch, vec):
    from backend.data import embeddings
    monkeypatch.setattr(embeddings, "embed_query",
                        lambda *a, **k: np.asarray(vec, dtype=np.float32))


def test_the_channels_a_graph_declares_carry_the_type_and_the_producer(db):
    """A read path used to ask "which step embeds the figures?" and get ONE
    answer. The question has an answer per type now, and the entry names the
    step that MADE the items — without it two extractions in one graph share a
    matrix."""
    conn = db.connect()
    p, by_id = _graph(conn)
    channels = pipelines.vector_channels(p)
    assert len(channels) == 1
    assert channels[0]["item_type"] == PHOTO
    assert channels[0]["source_step"] == by_id["make"]["step_key"]
    # The text vector is the projection's, since the two are one node.
    assert channels[0]["vector_step"] == by_id["store"]["step_key"]
    assert channels[0]["visual_step"] == by_id["embed_visual"]["step_key"]
    # No `legacy` flag any more: it said "this type keeps narrow tables", and
    # `mpa/figure` was the only one that ever did.
    assert "legacy" not in channels[0]
    conn.close()


def test_a_contributed_picture_comes_back_as_a_dense_hit(db, monkeypatch):
    """The whole point: the vectors are reached, and the hit is addressable —
    type, id, file and generation — so a citation out of it can be opened."""
    from backend.data import embeddings

    conn = db.connect()
    embeddings._cache.clear()
    p, by_id = _graph(conn)
    project_id = tree.create_project(conn, "Vorhaben A")
    _, near = _picture(conn, project_id, "bruch.png", by_id["make"]["step_key"],
                       "Bruchfläche mit Wabenstruktur")
    _, far = _picture(conn, project_id, "makro.png", by_id["make"]["step_key"],
                      "Makroschliff der Schweißnaht")
    _vector(conn, "item_vectors", near, by_id["store"]["step_key"], [1.0, 0.0])
    _vector(conn, "item_vectors", far, by_id["store"]["step_key"], [0.0, 1.0])

    _query(monkeypatch, [1.0, 0.0])
    hits = embeddings.search_items_dense(
        conn, "Wabenstruktur", limit=5,
        step_key=by_id["store"]["step_key"],
        source_step=by_id["make"]["step_key"], item_type=PHOTO)

    assert [h["item_id"] for h in hits] == [near, far]
    assert hits[0]["item_type"] == PHOTO
    assert hits[0]["filename"] == "bruch.png"
    assert hits[0]["snippet"].startswith("Bruchfläche")
    # No page number is invented for something that IS its file.
    assert "page_no" not in hits[0]
    conn.close()


def test_it_does_not_mix_two_producers(db, monkeypatch):
    """Two detections over one page make two disjoint sets, both of the same
    type, both in `items`. A matrix keyed only by the embedding step would rank
    one branch's crops into the other's answers.

    A crop, because that is where the question has an answer: an item under a
    PARENT is one producer's opinion among possible others. A file's
    SUBDIVISION is the opposite case and declares no producer column — there is
    one set per file however many graphs want it (`items` guarantee 4), so
    filtering by one's own divider could only ever exclude the right rows."""

    from backend.data import embeddings

    conn = db.connect()
    embeddings._cache.clear()
    p, by_id = testing.create_pipeline(conn, advanced=True)
    [page_id] = testing.seed_document(conn, pages=1)
    detect = by_id["detect"]["step_key"]
    testing.seed_figure(conn, 1, page_id, detect, caption="Meine Aufnahme")
    testing.seed_figure(conn, 2, page_id, "other-detection", index=1,
                        caption="Fremde Aufnahme")
    embed = by_id["figure_store"]["step_key"]
    _vector(conn, "item_vectors", 1, embed, [1.0, 0.0],
            item_type=testing.FIGURE)
    _vector(conn, "item_vectors", 2, embed, [1.0, 0.0],
            item_type=testing.FIGURE)

    _query(monkeypatch, [1.0, 0.0])
    hits = embeddings.search_items_dense(
        conn, "Aufnahme", limit=5, step_key=embed, source_step=detect,
        item_type=testing.FIGURE)
    assert [h["item_id"] for h in hits] == [1]
    conn.close()


def test_a_hit_out_of_a_replaced_generation_is_dropped(db, monkeypatch):
    """A vector set outlives the bytes it was made from. The projection holds
    two generations side by side while a changed file is re-derived, and the
    older text reads exactly like a report — so the row is checked against the
    file's CURRENT generation, not merely joined to the file."""
    from backend.data import embeddings

    conn = db.connect()
    embeddings._cache.clear()
    p, by_id = _graph(conn)
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id, stale = _picture(conn, project_id, "alt.png",
                              by_id["make"]["step_key"], "Alte Aufnahme")
    _vector(conn, "item_vectors", stale, by_id["store"]["step_key"], [1.0, 0.0])
    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?",
                 (file_id,))
    conn.commit()

    _query(monkeypatch, [1.0, 0.0])
    hits = embeddings.search_items_dense(
        conn, "Aufnahme", limit=5, step_key=by_id["store"]["step_key"],
        source_step=by_id["make"]["step_key"], item_type=PHOTO)
    assert hits == []
    conn.close()


def test_a_general_table_without_a_type_answers_nothing(db):
    """`item_vectors` holds every type's vectors. A load without a type is not
    a broader question, it is the union of every plugin's — refused."""
    from backend.data import embeddings

    conn = db.connect()
    embeddings._cache.clear()
    assert embeddings._load_matrix(conn, "item", "k", "s", None) \
        == (None, None, None)
    conn.close()

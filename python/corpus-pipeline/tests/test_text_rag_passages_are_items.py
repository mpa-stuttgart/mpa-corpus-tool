"""A passage is an item under its part, published for its vector alone.

`text.chunk` makes passages the way every other maker makes items — through
`items.make`, under the part they were cut from, replaced as a set — and the
projection below it takes a passage exactly as it takes a page. What is checked
here is the shape (2026-09-28, "A textbook RAG has passages, not a page
vector"): the registry's answers about the type, the rows a run leaves,
the context line as the label the vector is made with, the keyword index that
never sees a passage, and the completion that cuts again when the reading it
cut has changed.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, projection, runner, runtime, statements
from mpa_corpus import graph as pipelines
from mpa_corpus import testing, work

PAGE_TEXT = ("3 Ergebnisse\n\n"
             + "Die Härte wurde nach Vickers gemessen und lag im Mittel bei "
               "245 HV10. " * 12
             + "\n\n3.2 Zugversuch\n\n"
             + "Die Streckgrenze der Probe A lag bei 355 MPa, die "
               "Zugfestigkeit bei 510 MPa. " * 12)


@pytest.fixture(autouse=True)
def _plugin():
    testing.enable_pdf_plugin()
    yield


def _graph(embed: bool = False) -> tuple[list[dict], list[dict]]:
    """Divider -> compose -> (pages published) and (chunk -> passages
    published): the text spine of the Text-RAG seed in miniature."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "divide", "kind": "pdf:extract", "params": {},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "compose", "kind": "text.compose", "params": {},
         "pos_x": 200, "pos_y": 0},
        {"node_id": "project_page", "kind": "store.item",
         "params": {"embed": False}, "pos_x": 300, "pos_y": 0},
        {"node_id": "chunk", "kind": "text.chunk",
         "params": {"target_chars": 400, "overlap_chars": 60,
                    "min_chars": 80},
         "pos_x": 300, "pos_y": 100},
        {"node_id": "project_passage", "kind": "store.item",
         "params": {"embed": embed, "model": "qwen3-embedding:8b-fp16"},
         "pos_x": 400, "pos_y": 100},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "project_page",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "chunk",
         "to_port": "text"},
        {"from_node": "chunk", "from_port": "out", "to_node": "project_passage",
         "to_port": "text"},
    ]
    return nodes, edges


def _corpus(conn, nodes, pages=2):
    """One report of `pages` pages, each carrying PAGE_TEXT as the divider's
    reading — what `pdf:extract` leaves behind."""
    conn.execute(
        "INSERT INTO projects (id, name, primary_file_id, created_at,"
        " updated_at) VALUES (1, 'MPA_903_4711.pdf', 1,"
        " '2026-09-28T00:00:00Z', '2026-09-28T00:00:00Z')")
    conn.execute(
        "INSERT INTO files (id, project_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, filename, parts,"
        " part_type) VALUES (1, 1, 'MPA_903_4711.pdf', 'MPA_903_4711.pdf',"
        " 'application/pdf', 'builtin', 'MPA_903_4711.pdf',"
        " 'MPA_903_4711.pdf', ?, 'mpa/page')", (pages,))
    ids = []
    for no in range(1, pages + 1):
        ids.append(testing.seed_part(conn, 100 + no, 1, ordinal=no - 1,
                                     locator={"page_no": no}, text=PAGE_TEXT,
                                     step_key=nodes["divide"]["step_key"]))
        testing.seed_page_text(conn, 100 + no, nodes["divide"]["step_key"],
                               PAGE_TEXT)
    conn.commit()
    return ids


def _pipeline(conn, embed: bool = False):
    nodes, edges = _graph(embed)
    assert pipelines.validate(nodes, edges) == []
    p = pipelines.create(conn, "Text-RAG (Probe)", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _cut(conn, p, nodes, pages):
    runner.run(conn, p, nodes["compose"], pages)
    return runner.run(conn, p, nodes["chunk"], pages)


def _passages(conn):
    return conn.execute(
        "SELECT id, parent_id, ordinal, locator, step_key, meta_json"
        " FROM items WHERE type = ? ORDER BY parent_id, ordinal",
        (content.PASSAGE,)).fetchall()


def test_the_registry_says_what_a_passage_is():
    """Indexed, so the projection may take it; not a passage level, so the
    keyword ladder never looks in it; not citable, so a hit is reported at
    the part above it — and under whichever part its branch produced."""
    assert content.is_item(content.PASSAGE)
    assert content.is_indexed_item(content.PASSAGE)
    assert not content.is_part(content.PASSAGE)
    assert not content.is_passage(content.PASSAGE)
    assert content.PASSAGE not in content.passage_types()
    assert not content.get(content.PASSAGE).citable
    assert content.get(content.PASSAGE).parent == content.UNDER_PART
    assert content.ancestors(content.PASSAGE) == [content.FILE]
    assert content.render_locator(content.PASSAGE, {"index": 2}) == "Passage 2"
    # And the answer the write path gives: stored, never in `items_fts`.
    assert not projection.indexed(content.PASSAGE)
    assert projection.indexed(content.PAGE)
    assert projection.indexed(testing.FIGURE)
    assert not projection.indexed(content.EVIDENCE)


def test_the_projection_below_the_cutter_publishes_passages(db):    # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn)
    assert work.item_type(p, nodes["project_passage"]) == content.PASSAGE
    assert work.item_type(p, nodes["project_page"]) == content.PAGE
    assert work.item_type(p, nodes["chunk"]) == content.PAGE
    conn.close()


def test_passages_hang_off_their_page_and_carry_their_reading(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn)
    pages = _corpus(conn, nodes)
    out = _cut(conn, p, nodes, pages)
    assert out == {pid: "out" for pid in pages}

    rows = _passages(conn)
    assert rows, "the cutter made no passages"
    assert {r["parent_id"] for r in rows} == set(pages)
    assert all(r["step_key"] == nodes["chunk"]["step_key"] for r in rows)
    first = [r for r in rows if r["parent_id"] == pages[0]]
    assert len(first) >= 3
    assert [json.loads(r["locator"])["index"] for r in first] == \
        list(range(1, len(first) + 1))
    assert [r["ordinal"] for r in first] == list(range(len(first)))

    # The reading of each passage is a verbatim slice of the page's reading,
    # under the cutter's key — what the projection publishes.
    for r in first:
        meta = json.loads(r["meta_json"])
        text = statements.text_of(conn, content.PASSAGE, r["id"],
                                  nodes["chunk"]["step_key"])
        assert text and text == PAGE_TEXT[meta["start"]:meta["end"]]
    # The page's OWN reading under the cutter's key is what it cut: the
    # value-based completion compares it against the reading of record.
    assert statements.text_of(conn, content.PAGE, pages[0],
                              nodes["chunk"]["step_key"]) == PAGE_TEXT
    conn.close()


def test_the_context_line_is_the_label_and_the_vector_is_made_of_both(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn)
    pages = _corpus(conn, nodes)
    _cut(conn, p, nodes, pages)
    key = nodes["project_passage"]["step_key"]
    rows = conn.execute(
        "SELECT it.label, it.text, it.indexed, i.meta_json FROM item_text it"
        " JOIN items i ON i.id = it.item_id AND i.type = it.item_type"
        " WHERE it.item_type = ? AND it.step_key = ? AND i.parent_id = ?"
        " ORDER BY it.ordinal", (content.PASSAGE, key, pages[0])).fetchall()
    assert rows, "the maker did not project on the publisher's behalf"
    assert rows[0]["label"] == "Bericht MPA_903_4711, S. 1, Abschnitt: 3 Ergebnisse"
    assert rows[-1]["label"] == "Bericht MPA_903_4711, S. 1, Abschnitt: 3.2 Zugversuch"
    assert all(json.loads(r["meta_json"])["context"] == r["label"] for r in rows)
    # Verbatim: the label is beside the text, never in it.
    assert all("Bericht MPA" not in r["text"] for r in rows)
    # Out of the keyword index, every one of them — the page holds the words:
    # "Streckgrenze" is in two pages and in six passages, and the index
    # answers with the two pages.
    assert all(r["indexed"] == 0 for r in rows)
    assert conn.execute(
        "SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH 'Streckgrenze'"
    ).fetchone()[0] == len(pages)
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE item_type = ? AND indexed = 1",
        (content.PASSAGE,)).fetchone()[0] == 0
    # And what the projection embeds is label and text as one string.
    passage_id = conn.execute(
        "SELECT id FROM items WHERE type = ? AND parent_id = ? AND ordinal = 0",
        (content.PASSAGE, pages[0])).fetchone()["id"]
    embedded = statements.embedded_text(
        conn, content.PASSAGE, passage_id,
        work.statement_steps(p, "project_passage"), publish_step=key)
    assert embedded.startswith("Bericht MPA_903_4711, S. 1, Abschnitt: 3 Ergebnisse")
    assert "Vickers" in embedded
    conn.close()


def test_without_the_context_switch_the_label_stays_empty(db):     # noqa: F811
    conn = db.connect()
    nodes_spec, edges = _graph()
    next(n for n in nodes_spec if n["node_id"] == "chunk")["params"]["context"] = False
    p = pipelines.create(conn, "Ohne Kontext", nodes_spec, edges)
    nodes = {n["node_id"]: n for n in p["nodes"]}
    pages = _corpus(conn, nodes)
    _cut(conn, p, nodes, pages)
    labels = [r["label"] for r in conn.execute(
        "SELECT label FROM item_text WHERE item_type = ?", (content.PASSAGE,))]
    assert labels and all(label == "" for label in labels)
    conn.close()


def test_a_page_is_cut_again_when_its_reading_changes(db):        # noqa: F811
    """The completion is by value: a better reading arriving later — an OCR
    pass granted after the fact — makes the page pending again, and the old
    passages are replaced rather than kept beside the new ones."""
    conn = db.connect()
    p, nodes = _pipeline(conn)
    pages = _corpus(conn, nodes)
    assert work.pending_count(conn, p, nodes["chunk"]) == 0   # compose first
    runner.run(conn, p, nodes["compose"], pages)
    assert work.pending_count(conn, p, nodes["chunk"]) == len(pages)
    runner.run(conn, p, nodes["chunk"], pages)
    assert work.pending_count(conn, p, nodes["chunk"]) == 0
    before = [r["id"] for r in _passages(conn) if r["parent_id"] == pages[0]]

    better = PAGE_TEXT.replace("Vickers", "Brinell")
    testing.seed_page_text(conn, pages[0], nodes["divide"]["step_key"], better)
    assert work.pending_count(conn, p, nodes["compose"]) == 1
    runner.run(conn, p, nodes["compose"], [pages[0]])
    assert work.pending_count(conn, p, nodes["chunk"]) == 1
    runner.run(conn, p, nodes["chunk"], [pages[0]])
    assert work.pending_count(conn, p, nodes["chunk"]) == 0

    after = [r["id"] for r in _passages(conn) if r["parent_id"] == pages[0]]
    assert after and not set(before) & set(after)
    assert not conn.execute(
        "SELECT 1 FROM item_text WHERE item_type = ? AND item_id NOT IN"
        " (SELECT id FROM items)", (content.PASSAGE,)).fetchone()
    texts = [statements.text_of(conn, content.PASSAGE, i,
                                nodes["chunk"]["step_key"]) for i in after]
    assert any("Brinell" in t for t in texts)
    assert not any("Vickers" in t for t in texts)
    conn.close()


class _Vectors:
    DIM = 4

    def embed_texts(self, texts, model, num_ctx=None, timeout=None):
        import numpy as np
        self.seen = list(texts)
        return [np.full(self.DIM, 0.5, dtype="float32") for _ in texts]

    def embed_images(self, pngs, model=None, timeout=None):
        raise AssertionError("no picture is embedded here")


def test_the_passage_projection_is_a_vector_channel_and_embeds_label_and_text(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn, embed=True)
    channels = pipelines.vector_channels(p)
    passage = [c for c in channels if c["item_type"] == content.PASSAGE]
    assert len(passage) == 1
    assert passage[0]["vector_step"] == nodes["project_passage"]["step_key"]
    assert passage[0]["source_step"] == nodes["chunk"]["step_key"]
    # The page projection has its vector half off: no channel, no warning.
    assert not [c for c in channels if c["item_type"] == content.PAGE]
    codes = {w["code"] for w in pipelines.warnings(
        [dict(n) for n in p["nodes"]], p["edges"])}
    assert "unread_vectors" not in codes

    pages = _corpus(conn, nodes)
    _cut(conn, p, nodes, pages)
    vectors = _Vectors()
    before = runtime.current()
    runtime.configure(runtime.Runtime(
        store=before.store, blobs=before.blobs, chat=before.chat,
        embed=vectors, settings=before.settings))
    try:
        ids = [r["id"] for r in _passages(conn)]
        assert work.pending_count(conn, p, nodes["project_passage"]) == len(ids)
        runner.run(conn, p, nodes["project_passage"], ids)
    finally:
        runtime.configure(before)
    stored = conn.execute(
        "SELECT COUNT(*) FROM item_vectors WHERE item_type = ? AND step_key = ?",
        (content.PASSAGE, nodes["project_passage"]["step_key"])).fetchone()[0]
    assert stored == len(ids)
    assert work.pending_count(conn, p, nodes["project_passage"]) == 0
    assert all(t.startswith("Bericht MPA_903_4711, S. ") for t in vectors.seen)
    conn.close()

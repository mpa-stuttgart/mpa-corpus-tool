"""A copy is analysed once, within its owner (`mpa_corpus.copies`).

A file whose bytes are already in the corpus, under the same owner, does not
send a step that answers the bytes to its plugin again: the twin's answer is
recalled and written for the copy, which keeps items, readings, renditions and
statements of its own. Across owners nothing is shared — a group must not learn
from a step that finished at once which files another group holds — and a
holder's revision is never taken for the bytes.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, copies, plugins, runner, runtime, tree

MANIFEST = {
    "id": "sheets",
    "contract": "1.0",
    "version": "2026-12-18.1",
    "presentation": {"content_types": [
        {"id": "sheet", "parent": "mpa/file", "locator": {"sheet": "string"}},
    ]},
    "analysis": {
        "nodes": [
            {"kind": "read", "input_type": "mpa/file", "output_type": "sheet",
             "outputs": ["out", "error"]},
            {"kind": "ocr", "input_type": "sheet", "outputs": ["out", "error"],
             "text": True},
            {"kind": "preview", "input_type": "mpa/file",
             "outputs": ["out", "error"], "renditions": ["pdf"]},
            {"kind": "properties", "input_type": "mpa/file",
             "outputs": ["out", "error"], "attributes": True},
        ],
        "fields": [{"id": "author", "type": "string"}],
    },
}


class Plugin:
    """A transport whose plugin answers by kind, and counts what it is asked."""

    def __init__(self, blobs):
        self.blobs = blobs
        self.asked: list[tuple[str, list[int]]] = []

    def manifest(self, plugin_id):
        return MANIFEST

    def available(self, plugin_id):
        return True

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        ids = [item["id"] for item in payload["items"]]
        self.asked.append((payload["kind"], ids))
        answer = getattr(self, "_" + payload["kind"])
        return {"results": [{"item_id": i, **answer(i)} for i in ids]}

    def _read(self, item_id):
        return {"outcome": "out", "detail": {"sheets": 2}, "items": [
            {"ordinal": 0, "locator": {"sheet": "Messwerte"},
             "text": "Zugversuch 1..40", "label": "Messwerte",
             "meta": {"rows": 40}},
            {"ordinal": 1, "locator": {"sheet": "Kerbschlag"},
             "text": "Kerbschlag 1..12"}]}

    def _ocr(self, item_id):
        return {"outcome": "out", "text": f"Gelesen auf {item_id}",
                "locator": {"sheet": "x"}}

    def _preview(self, item_id):
        key = f"_rendition/sheets/pdf/{item_id}.1"
        self.blobs.put(key, b"%PDF preview")
        return {"outcome": "out", "rendition": {
            "kind": "pdf", "media_type": "application/pdf", "blob_ref": key}}

    def _properties(self, item_id):
        return {"outcome": "out", "attributes": {"author": "Prüfstelle 3"}}


@pytest.fixture()
def corpus(db):
    """The plugin, and a host whose owner of a project is its description."""
    plugins.enable(plugins.parse(MANIFEST))
    blobs = runtime.current().blobs
    plugin = Plugin(blobs)
    runtime.configure(runtime.Runtime(
        store=db, blobs=blobs, chat=runtime.current().chat,
        embed=runtime.current().embed, settings=runtime.current().settings,
        plugin_transport=plugin, owner=lambda alias: f"{alias}.description"))
    conn = db.connect()
    yield conn, plugin, blobs
    plugins.reset()
    content.reset()


def _file(conn, blobs, name, data=b"PK workbook bytes", owner="Gruppe A",
          revision="r1", media_type="application/vnd.ms-excel"):
    project = tree.create_project(conn, f"Vorhaben {name}", description=owner)
    ref = f"{project}/{name}"
    blobs.put(ref, data)
    file_id = tree.add_file(conn, project, name, media_type,
                            tree.BUILTIN_STORAGE, ref,
                            content_revision=revision, file_size=len(data))
    conn.commit()
    return file_id


def _run(conn, kind, item_ids):
    node = {"node_id": "n", "kind": kind, "params": {}, "step_key": f"k-{kind}"}
    return runner.run(conn, {"nodes": [node], "edges": []}, node, item_ids)


def _sheets(conn, file_id):
    return [dict(r) for r in conn.execute(
        "SELECT i.id, i.ordinal, i.locator, i.meta_json, t.text, t.label"
        " FROM items i LEFT JOIN item_text t ON t.item_id = i.id"
        " AND t.item_type = i.type WHERE i.file_id = ? ORDER BY i.ordinal",
        (file_id,))]


def _detail(conn, kind, target_id):
    row = conn.execute("SELECT detail FROM step_results WHERE step_key = ?"
                       " AND target_id = ?", (f"k-{kind}", target_id)).fetchone()
    return json.loads(row["detail"]) if row and row["detail"] else {}


def test_a_copy_recalls_its_twins_answer_instead_of_asking_again(corpus):
    conn, plugin, blobs = corpus
    first = _file(conn, blobs, "a.xls")
    copy = _file(conn, blobs, "b.xls")

    assert _run(conn, "sheets:read", [first]) == {first: "out"}
    assert _run(conn, "sheets:read", [copy]) == {copy: "out"}

    assert plugin.asked == [("read", [first])]
    mine, theirs = _sheets(conn, copy), _sheets(conn, first)
    # Items of its own — a citation into the copy resolves into the copy —
    # at the same addresses, with the same words, label and meta.
    assert {s["id"] for s in mine}.isdisjoint(s["id"] for s in theirs)
    strip = [{k: v for k, v in s.items() if k != "id"} for s in theirs]
    assert [{k: v for k, v in s.items() if k != "id"} for s in mine] == strip
    assert _detail(conn, "sheets:read", copy) == {"sheets": 2,
                                                  copies.COPY_OF: first}


def test_a_reading_is_recalled_at_the_same_address(corpus):
    conn, plugin, blobs = corpus
    first, copy = _file(conn, blobs, "a.xls"), _file(conn, blobs, "b.xls")
    _run(conn, "sheets:read", [first, copy])
    theirs = [s["id"] for s in _sheets(conn, first)]
    mine = [s["id"] for s in _sheets(conn, copy)]

    _run(conn, "sheets:ocr", theirs)
    assert _run(conn, "sheets:ocr", mine) == {i: "out" for i in mine}

    assert [k for k, _ in plugin.asked] == ["read", "ocr"]
    readings = [r["text"] for r in conn.execute(
        "SELECT text FROM item_statements WHERE step_key = 'k-sheets:ocr'"
        f" AND item_id IN ({','.join('?' * len(mine))}) ORDER BY item_id",
        mine)]
    assert readings == [f"Gelesen auf {i}" for i in theirs]


def test_two_copies_in_one_slice_are_computed_once(corpus):
    conn, plugin, blobs = corpus
    first, copy = _file(conn, blobs, "a.xls"), _file(conn, blobs, "b.xls")

    assert _run(conn, "sheets:read", [first, copy]) == {first: "out",
                                                        copy: "out"}
    assert plugin.asked == [("read", [first])]
    assert len(_sheets(conn, copy)) == 2


def test_a_copy_in_another_group_is_computed_again(corpus):
    """The one rule this must never bend: an answer that arrives at once
    would tell a group that another group holds the same file."""
    conn, plugin, blobs = corpus
    first = _file(conn, blobs, "a.xls", owner="Gruppe A")
    other = _file(conn, blobs, "b.xls", owner="Gruppe B")

    _run(conn, "sheets:read", [first])
    _run(conn, "sheets:read", [other])
    # Nor two of them in one slice.
    mine = _file(conn, blobs, "c.xls", data=b"other", revision="r2")
    theirs = _file(conn, blobs, "d.xls", data=b"other", revision="r2",
                   owner="Gruppe B")
    _run(conn, "sheets:read", [mine, theirs])

    assert plugin.asked == [("read", [first]), ("read", [other]),
                            ("read", [mine, theirs])]
    assert copies.COPY_OF not in _detail(conn, "sheets:read", other)


def test_a_file_without_owner_and_a_host_without_owners_share_nothing(
        corpus, db):
    conn, plugin, blobs = corpus
    first = _file(conn, blobs, "a.xls")
    upload = _file(conn, blobs, "b.xls", owner=None)
    _run(conn, "sheets:read", [first])
    _run(conn, "sheets:read", [upload])
    assert plugin.asked[-1] == ("read", [upload])

    runtime.configure(runtime.Runtime(
        store=db, blobs=blobs, chat=runtime.current().chat,
        embed=runtime.current().embed, settings=runtime.current().settings,
        plugin_transport=plugin))
    same = _file(conn, blobs, "c.xls")
    _run(conn, "sheets:read", [same])
    assert plugin.asked[-1] == ("read", [same])


def test_a_revision_is_a_candidate_and_the_bytes_decide(corpus):
    """The directory agent's revision reads the size and the first and last
    64 KiB: two files that differ in the middle share it."""
    conn, plugin, blobs = corpus
    first = _file(conn, blobs, "a.xls", data=b"head-AAAA-tail")
    other = _file(conn, blobs, "b.xls", data=b"head-BBBB-tail")
    _run(conn, "sheets:read", [first])
    _run(conn, "sheets:read", [other])
    assert plugin.asked == [("read", [first]), ("read", [other])]


def test_the_media_type_takes_part(corpus):
    """Not in the bytes, and a plugin divides by it: the same text is
    Markdown as `.md` and plain as `.txt`."""
    conn, plugin, blobs = corpus
    first = _file(conn, blobs, "a.xls")
    other = _file(conn, blobs, "b.xlsx",
                  media_type="application/vnd.openxmlformats-officedocument"
                             ".spreadsheetml.sheet")
    _run(conn, "sheets:read", [first])
    _run(conn, "sheets:read", [other])
    assert plugin.asked == [("read", [first]), ("read", [other])]


def test_a_rendition_is_copied_under_the_copys_own_key(corpus):
    """Never shared: a file's blobs go with its generation, and the twin's
    going must not take the copy's searchable form with it."""
    conn, plugin, blobs = corpus
    first, copy = _file(conn, blobs, "a.xls"), _file(conn, blobs, "b.xls")
    _run(conn, "sheets:preview", [first])
    _run(conn, "sheets:preview", [copy])

    assert plugin.asked == [("preview", [first])]
    row = conn.execute("SELECT blob_ref, media_type FROM file_renditions"
                       " WHERE file_id = ?", (copy,)).fetchone()
    assert row["blob_ref"] == f"_rendition/sheets/pdf/{copy}.1"
    blobs.delete(f"_rendition/sheets/pdf/{first}.1")
    assert blobs.read(row["blob_ref"]) == b"%PDF preview"


def test_what_a_step_stated_about_the_file_is_recalled(corpus):
    conn, plugin, blobs = corpus
    first, copy = _file(conn, blobs, "a.xls"), _file(conn, blobs, "b.xls")
    _run(conn, "sheets:properties", [first])
    _run(conn, "sheets:properties", [copy])

    assert plugin.asked == [("properties", [first])]
    assert [tuple(r) for r in conn.execute(
        "SELECT key, value FROM file_attributes WHERE file_id = ?",
        (copy,))] == [("sheets/author", "Prüfstelle 3")]


def test_a_failed_twin_is_no_answer(corpus):
    conn, plugin, blobs = corpus
    first, copy = _file(conn, blobs, "a.xls"), _file(conn, blobs, "b.xls")
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('k-sheets:read', 'document',"
                 " ?, 'error', '2026-12-18T00:00:00Z')", (first,))
    conn.commit()
    _run(conn, "sheets:read", [copy])
    assert plugin.asked == [("read", [copy])]


def test_a_twin_divided_with_no_parts_left_is_no_answer(corpus):
    """An answer that says divided, over a file whose parts are gone, tells
    nothing a copy could take: recalled, the copy was counted divided with no
    parts too (2026-12-20). It is computed instead."""
    conn, plugin, blobs = corpus
    first, copy = _file(conn, blobs, "a.xls"), _file(conn, blobs, "b.xls")
    _run(conn, "sheets:read", [first])
    conn.execute("DELETE FROM items WHERE file_id = ?", (first,))
    conn.commit()

    assert _run(conn, "sheets:read", [copy]) == {copy: "out"}
    assert plugin.asked == [("read", [first]), ("read", [copy])]
    assert len(_sheets(conn, copy)) == 2


def test_a_file_is_hashed_once_per_generation(corpus):
    conn, plugin, blobs = corpus
    first, copy = _file(conn, blobs, "a.xls"), _file(conn, blobs, "b.xls")
    _run(conn, "sheets:read", [first])
    _run(conn, "sheets:read", [copy])
    hashed = {int(r["file_id"]) for r in conn.execute(
        "SELECT file_id FROM file_digests WHERE file_version = 1")}
    assert hashed == {first, copy}


# --- store.item: a vector of the very same string -----------------------------

def _publishing(conn):
    from mpa_corpus import graph as pipelines
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": "publish", "kind": "store.item",
         "params": {"embed": True, "model": "embed-test", "min_chars": 0}},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "publish",
         "to_port": "text"},
    ]
    created = pipelines.create(conn, "Publish", nodes, edges)
    pipeline = pipelines.get_pipeline(conn, created["id"])
    return pipeline, {n["node_id"]: n for n in pipeline["nodes"]}


def _reports(conn, blobs, texts: dict[int, str]):
    """Two reports of the same bytes in one group, each page read."""
    from mpa_corpus import statements
    from mpa_corpus.testing import seed_document
    pipeline, node = _publishing(conn)
    for doc_id, name in ((1, "A.pdf"), (2, "B.pdf")):
        seed_document(conn, doc_id=doc_id, pages=2, name=name)
        blobs.put(name, b"%PDF the same bytes")
        conn.execute("UPDATE projects SET description = 'Gruppe A'"
                     " WHERE id = ?", (doc_id,))
        conn.execute("UPDATE files SET content_revision = 'r' WHERE id = ?",
                     (doc_id,))
        conn.execute(
            "INSERT INTO step_results (step_key, target_kind, target_id,"
            " outcome, created_at) VALUES (?, 'document', ?, 'out',"
            " '2026-12-18T00:00:00Z')", (node["divide"]["step_key"], doc_id))
    for page, text in texts.items():
        statements.put_reading(conn, content.PAGE, page,
                               node["compose"]["step_key"], text)
        conn.execute(
            "INSERT INTO step_results (step_key, target_kind, target_id,"
            " outcome, created_at) VALUES (?,?,?,'out','2026-12-18T00:00:00Z')",
            (node["compose"]["step_key"], content.target_kind(content.PAGE),
             page))
    conn.commit()
    return pipeline, node["publish"]


@pytest.fixture()
def embedded(monkeypatch):
    import numpy as np

    from mpa_corpus import embed as embeddings
    calls: list[list[str]] = []

    def embed_texts(texts, **kw):
        calls.append(list(texts))
        return [np.arange(3, dtype=np.float32) + len(t) for t in texts]
    monkeypatch.setattr(embeddings, "embed_texts", embed_texts)
    return calls


def _vectors(conn, step_key) -> dict[int, bytes]:
    return {int(r["item_id"]): bytes(r["vector"]) for r in conn.execute(
        "SELECT item_id, vector FROM item_vectors WHERE step_key = ?",
        (step_key,))}


def test_a_copy_takes_its_twins_vector_of_the_same_string(corpus, embedded):
    conn, _, blobs = corpus
    same = "Zugfestigkeit 540 MPa nach DIN EN ISO 6892-1."
    pipeline, publish = _reports(conn, blobs, {101: same, 102: "Seite zwei.",
                                               201: same, 202: "Seite zwei."})
    runner.run(conn, pipeline, publish, [101, 102])
    runner.run(conn, pipeline, publish, [201, 202])

    assert embedded == [[same, "Seite zwei."]]
    vectors = _vectors(conn, publish["step_key"])
    assert vectors[201] == vectors[101] and vectors[202] == vectors[102]


def test_a_copy_whose_string_differs_is_embedded_itself(corpus, embedded):
    """The string decides, not the address: a passage's context line names
    its report, and a reading may differ where a model read twice."""
    conn, _, blobs = corpus
    pipeline, publish = _reports(conn, blobs, {101: "Bericht A, S. 1",
                                               102: "Seite zwei.",
                                               201: "Bericht B, S. 1",
                                               202: "Seite zwei."})
    runner.run(conn, pipeline, publish, [101, 102])
    runner.run(conn, pipeline, publish, [201, 202])

    assert embedded == [["Bericht A, S. 1", "Seite zwei."],
                        ["Bericht B, S. 1"]]
    assert set(_vectors(conn, publish["step_key"])) == {101, 102, 201, 202}

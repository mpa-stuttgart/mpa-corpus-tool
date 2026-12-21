"""A picture no vision model can accept is shown to none.

A picture placed mostly past the edge of its PDF page is cut to the paper when
it is drawn, and what is left is a strip — 433 × 1 pixels, say. The image
processor of the Qwen-VL family refuses any picture whose long side is more
than 200 times its short one; vLLM answers 400 "Failed to apply
Qwen3VLProcessor". Every step that showed it to a model failed on it at every
attempt, the item ended as a final error, and the run was never done.

So the engine reads the size from the PNG header before asking (`runner._png`
raises `Unseeable`), and every model step that is handed a picture settles such
an item in its own terms, saying why (`unseen`), without counting it as an
answer from the model.
"""
from __future__ import annotations

import json
import struct
import zlib

import pytest

from mpa_corpus import content, graph, runner, runtime, testing, tree, visuals, work
from mpa_corpus import nodes as node_types

PICTURE = "cam/photo"


def _png(width: int, height: int) -> bytes:
    """A real PNG of the given size, written by hand: the engine has no image
    library, and this test should not bring one in."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)))
    rows = b"".join(b"\x00" + b"\x80" * (3 * width) for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


# --- the size ----------------------------------------------------------------

def test_the_size_is_read_from_the_header():
    assert visuals.png_size(_png(433, 1)) == (433, 1)
    assert visuals.png_size(_png(300, 400)) == (300, 400)
    assert visuals.png_size(b"GIF89a" + b"\0" * 40) is None
    assert visuals.png_size(b"") is None


@pytest.mark.parametrize("width,height", [(433, 1), (1, 433), (201, 1), (402, 2)])
def test_past_the_processors_limit_is_unseeable(width, height):
    assert visuals.unseeable(_png(width, height)) == f"{width}x{height}"


@pytest.mark.parametrize("width,height", [(200, 1), (2000, 10), (300, 400)])
def test_up_to_the_limit_is_shown(width, height):
    assert visuals.unseeable(_png(width, height)) is None


def test_a_header_with_a_zero_side_is_unseeable():
    header = bytearray(_png(5, 5))
    header[20:24] = struct.pack(">I", 0)
    assert visuals.unseeable(bytes(header)) == "5x0"


def test_what_is_not_a_png_goes_to_the_model():
    assert visuals.unseeable(b"\xff\xd8\xff\xe0 a jpeg, whatever its size") is None


# --- the steps ---------------------------------------------------------------

class _Models:
    """The chat and embedding ports, counting every call that would have gone
    to a model; with `dead`, every one of them fails."""

    def __init__(self, dead: bool = False):
        self.dead = dead
        self.calls = 0

    def _call(self):
        self.calls += 1
        if self.dead:
            raise RuntimeError("HTTP 500")

    def chat(self, prompt, images=None, model=None, **kw):
        self._call()

        class Reply:
            ok, error, text, duration_s = True, None, "EINIG", 0.1
        return Reply()

    def embed_images(self, pngs, model=None, timeout=None):
        import numpy as np
        self._call()
        return [np.full(8, 0.2, dtype="float32") for _ in pngs]

    def embed_texts(self, texts, model, num_ctx=None, timeout=None):
        import numpy as np
        self._call()
        return [np.full(8, 0.1, dtype="float32") for _ in texts]

    def warmup(self, *a, **kw):
        return True

    def service_of(self, model):
        return None

    def loaded(self):
        return set()

    def is_cold(self, model=None):
        return False


@pytest.fixture()
def models(db):
    port = _Models()
    now = runtime.current()
    runtime.configure(runtime.Runtime(store=now.store, blobs=now.blobs,
                                      chat=port, embed=port,
                                      settings=now.settings))
    return port


@pytest.fixture()
def picture_type(db):
    content.register(content.ContentType(
        id=PICTURE, parent=content.FILE,
        name={"de": "Foto", "en-US": "Photo"},
        locator={}, visual=content.VISUAL_FILE))
    try:
        yield PICTURE
    finally:
        content.reset()


@pytest.fixture()
def maker(db):
    nt = node_types.NodeType(
        kind="test.pictures", group="ingest", input_type=content.FILE,
        output_type=PICTURE, completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        yield nt
    finally:
        node_types.NODE_TYPES.pop(nt.kind, None)


def _pipeline(kind: str, params: dict) -> dict:
    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "make", "kind": "test.pictures", "params": {}},
             {"node_id": "step", "kind": kind, "params": params}]
    edges = [{"from_node": "src", "from_port": "out",
              "to_node": "make", "to_port": "in"},
             {"from_node": "make", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    keys = graph.compute_keys(nodes, edges)
    for n in nodes:
        n["step_key"] = keys[n["node_id"]]
    return {"id": 1, "nodes": nodes, "edges": edges}


def _node(pipeline: dict, node_id: str) -> dict:
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _picture(conn, pipeline: dict, name: str, data: bytes) -> int:
    """A file whose whole content is a picture, made and arrived at the step."""
    from mpa_corpus.runtime import get_blobs
    make_key = _node(pipeline, "make")["step_key"]
    project_id = tree.create_project(conn, f"Vorhaben {name}")
    ref = f"p1/{name}"
    get_blobs().put(ref, data)
    file_id = tree.add_file(conn, project_id, name, "image/png",
                            tree.BUILTIN_STORAGE, ref)
    item_id = int(conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal, locator,"
        " step_key, meta_json, created_at)"
        " VALUES (?, 1, ?, 0, ?, ?, ?, '2026-12-10T00:00:00Z')",
        (file_id, PICTURE, json.dumps({}), make_key,
         json.dumps({"kind": "image"}))).lastrowid)
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES (?, ?, ?, 'out', '2026-12-10T00:00:00Z')",
        (make_key, content.target_kind(PICTURE), item_id))
    conn.commit()
    return item_id


def _statement(conn, item_type: str, item_id: int, step_key: str):
    return conn.execute(
        "SELECT text, verdict, detail FROM item_statements WHERE item_type = ?"
        " AND item_id = ? AND step_key = ?",
        (item_type, item_id, step_key)).fetchone()


def _results(conn, step_key: str) -> dict:
    return {r["target_id"]: (r["outcome"], json.loads(r["detail"] or "null"))
            for r in conn.execute(
                "SELECT target_id, outcome, detail FROM step_results"
                " WHERE step_key = ?", (step_key,))}


UNSEEN = {"unseen": "433x1"}

#: Every model step over a picture: its parameters, the outcome a sliver
#: leaves it by, the statement it leaves (role, verdict) or None, and the
#: step_results row it leaves or None.
PICTURE_STEPS = [
    ("vision.describe", {"model": "m"}, "out", ("interpret", None), None),
    ("vision.structure", {"model": "m"}, "out", ("structure", None), None),
    ("llm.review", {"model": "m"}, "out", ("review", None), None),
    # Unchecked is never counted as passed: a person looks at it.
    ("llm.crosscheck", {"model": "m"}, "conflict", ("crosscheck", "conflict"),
     ("conflict", None)),
    # No judgement leaves through `other`, like an answer naming no label.
    ("llm.classify", {"model": "m", "outcomes": [{"id": "diagramm"}]},
     "other", None, ("other", UNSEEN)),
    # Nothing to store: the outcome row settles it.
    ("embed.visual", {"model": "v"}, "unseen", None, ("unseen", UNSEEN)),
]


@pytest.mark.parametrize("kind,params,outcome,statement,result", PICTURE_STEPS,
                         ids=[c[0] for c in PICTURE_STEPS])
def test_a_sliver_is_settled_without_a_model(
        db, picture_type, maker, models, kind, params, outcome, statement,
        result):
    conn = db.connect()
    pipeline = _pipeline(kind, params)
    step = _node(pipeline, "step")
    sliver = _picture(conn, pipeline, "streifen.png", _png(433, 1))
    ctx = runner.Ctx(conn, pipeline, step)
    # It stumbled here before, back when it was still shown to the model.
    runner._SliceGuard(ctx).note(sliver, RuntimeError("400 Qwen3VLProcessor"))
    assert work.pending_count(conn, pipeline, step) == 1

    assert runner.run(conn, pipeline, step, [sliver]) == {sliver: outcome}

    assert models.calls == 0
    assert work.pending_count(conn, pipeline, step) == 0
    assert _results(conn, step["step_key"]).get(sliver) == result
    row = _statement(conn, PICTURE, sliver, step["step_key"])
    if statement is None:
        assert row is None
    else:
        role_text = conn.execute(
            "SELECT role FROM item_statements WHERE item_id = ?"
            " AND step_key = ?", (sliver, step["step_key"])).fetchone()["role"]
        assert (role_text, row["verdict"]) == statement
        assert row["text"] == ""
        assert json.loads(row["detail"]) == UNSEEN
    conn.close()


@pytest.mark.parametrize("kind,params,outcome,statement,result", PICTURE_STEPS,
                         ids=[c[0] for c in PICTURE_STEPS])
def test_a_picture_a_model_takes_is_still_shown(
        db, picture_type, maker, models, kind, params, outcome, statement,
        result):
    conn = db.connect()
    pipeline = _pipeline(kind, params)
    photo = _picture(conn, pipeline, "gefuege.png", _png(300, 400))

    runner.run(conn, pipeline, _node(pipeline, "step"), [photo])

    assert models.calls >= 1
    conn.close()


def test_a_sliver_does_not_vouch_for_the_model(
        db, picture_type, maker, models):
    """A sliver is settled without the model, so it says nothing about whether
    the model answers. Three failures after it are still a dead model, and the
    slice raises instead of charging the items behind it."""
    conn = db.connect()
    pipeline = _pipeline("vision.describe", {"model": "m"})
    step = _node(pipeline, "step")
    ids = [_picture(conn, pipeline, "streifen.png", _png(1, 433))]
    ids += [_picture(conn, pipeline, f"bild-{i}.png", _png(300, 400))
            for i in range(3)]
    models.dead = True

    with pytest.raises(RuntimeError, match="HTTP 500"):
        runner.run(conn, pipeline, step, ids)

    assert _statement(conn, PICTURE, ids[0], step["step_key"])["text"] == ""
    charged = _results(conn, step["step_key"])
    assert set(charged) == set(ids[1:])
    assert all(detail["attempts"] == 0 for _, detail in charged.values())
    conn.close()


# --- the steps over a part --------------------------------------------------------

def _part_pipeline(conn, kind: str, params: dict):
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "divide", "kind": "pdf:extract", "params": {}},
             {"node_id": "step", "kind": kind, "params": params}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "divide", "to_port": "in"},
             {"from_node": "divide", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    return graph.create(conn, f"Streifen {kind}", nodes, edges)


@pytest.fixture()
def sliver_page(db, models, monkeypatch):
    """A page whose drawing comes back as a strip."""
    conn = db.connect()
    monkeypatch.setattr(visuals, "png", lambda visual, params=None: _png(433, 1))
    testing.seed_document(conn, doc_id=1, pages=1)
    yield conn
    conn.close()


def test_a_sliver_of_a_page_gets_no_deep_reading(sliver_page, models):
    conn = sliver_page
    p = _part_pipeline(conn, "vision.analyze", {"model": "deep"})
    step = _node(p, "step")

    assert runner.run(conn, p, step, [101]) == {101: "out"}

    assert models.calls == 0
    assert _results(conn, step["step_key"]) == {101: ("out", UNSEEN)}
    assert conn.execute("SELECT COUNT(*) FROM items WHERE type = ?",
                        (content.ANALYSIS,)).fetchone()[0] == 0
    conn.close()


def test_a_sliver_of_a_page_is_linked_without_a_model(
        sliver_page, models, monkeypatch):
    conn = sliver_page
    p = _part_pipeline(conn, "docgraph.link", {"model": "m"})
    step = _node(p, "step")
    monkeypatch.setattr(runner, "_blocks_of_page", lambda *a, **k: [
        {"id": 7, "type": "pdf/block", "kind": "text", "bbox": (0, 0, 10, 10),
         "text": "Absatz"}])

    assert runner.run(conn, p, step, [101]) == {101: "out"}

    assert models.calls == 0
    detail = json.loads(_statement(conn, content.PAGE, 101,
                                   step["step_key"])["detail"])
    assert detail == {**UNSEEN, "blocks": 1}
    assert conn.execute("SELECT COUNT(*) FROM item_links WHERE step_key = ?",
                        (step["step_key"],)).fetchone()[0] == 0

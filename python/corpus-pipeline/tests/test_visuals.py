"""A picture is a picture, wherever it came from.

The claim of stage 9, and the only test that can hold it: register a content
type that has a picture and hangs off a FILE — no page, no rectangle, nothing a
crop has — and watch the platform's OWN vision steps take it as work, describe
it, project it and embed it, with nothing anywhere naming the new type.

The failure this guards against is the one that has no symptom. Before the
facet, `vision.describe` selected from `figures JOIN pages JOIN files`, so an
item without a page was not refused and not queued — it was never selected. A
step that selects nothing reports no backlog, logs nothing and looks finished,
which is why a green test suite is not evidence and this file is.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, graph, projection, runner, tree, visuals, work
from mpa_corpus import nodes as node_types

#: A type a plugin would contribute: its items are whole files, its picture is
#: its own bytes. `VISUAL_FILE` rather than `VISUAL_DRAWN` so the test needs no
#: plugin transport — what is under test is the SEAM, not the round trip.
PICTURE = "cam/photo"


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
    """The node kind that MAKES the pictures — a plugin's extraction, minus the
    network. Everything downstream of it is the platform's own."""
    nt = node_types.NodeType(
        kind="test.pictures", group="ingest", input_type=content.FILE,
        output_type=PICTURE, completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        yield nt
    finally:
        node_types.NODE_TYPES.pop(nt.kind, None)


def _graph(*kinds: str) -> dict:
    """A source, the maker, and whichever platform steps the test wants, in a
    line. Fingerprints are real, because the resolved item type is a function
    of them and a fake key would make that vacuous."""
    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "make", "kind": "test.pictures", "params": {}}]
    edges = [{"from_node": "src", "from_port": "out",
              "to_node": "make", "to_port": "in"}]
    previous = "make"
    for i, kind in enumerate(kinds):
        node_id = f"n{i}"
        # A projection in a line of steps is here for what it publishes; its
        # vector half would reach a model.
        params = {"embed": False} if kind == "store.item" else {}
        nodes.append({"node_id": node_id, "kind": kind, "params": params})
        edges.append({"from_node": previous, "from_port": "out",
                      "to_node": node_id, "to_port": "in"})
        previous = node_id
    keys = graph.compute_keys(nodes, edges)
    for n in nodes:
        n["step_key"] = keys[n["node_id"]]
    return {"id": 1, "nodes": nodes, "edges": edges}


def _node(pipeline: dict, node_id: str) -> dict:
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _photograph(conn, name: str, step_key: str, data: bytes = b"PNG-ish") -> int:
    """A file whose whole content is a picture, and the item that says so."""
    from mpa_corpus.runtime import get_blobs
    project_id = tree.create_project(conn, "Vorhaben A")
    ref = f"p1/{name}"
    get_blobs().put(ref, data)
    file_id = tree.add_file(conn, project_id, name, "image/png",
                            tree.BUILTIN_STORAGE, ref)
    cur = conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal, locator,"
        " step_key, meta_json, created_at)"
        " VALUES (?, 1, ?, 0, ?, ?, ?, '2026-08-22T00:00:00Z')",
        (file_id, PICTURE, json.dumps({}), step_key,
         json.dumps({"kind": "image"})))
    conn.commit()
    return int(cur.lastrowid)


# --- the derivation -----------------------------------------------------------

def test_a_picture_without_a_page_is_work_for_the_describe_step(
        db, picture_type, maker):
    """The whole point. `vision.describe` is not told about `cam/photo`
    anywhere — it declares a FACET, and the topology answers with the type."""
    conn = db.connect()
    pipeline = _graph("vision.describe")
    describe = _node(pipeline, "n0")
    item_id = _photograph(conn, "schliffbild.png", _node(pipeline, "make")["step_key"])

    assert work.item_type(pipeline, describe) == PICTURE
    assert work.scope_total(conn, pipeline, describe) == 1
    assert work.next_items(conn, pipeline, describe, limit=10) == [item_id]


def test_it_stays_open_until_the_step_has_stated_something(
        db, picture_type, maker):
    """Completion follows the TYPE's statement table, not a table name frozen
    into the predicate. A row in `figure_descriptions` would settle a crop; for
    this type it is `item_statements`, and nothing else counts."""
    conn = db.connect()
    pipeline = _graph("vision.describe")
    describe = _node(pipeline, "n0")
    item_id = _photograph(conn, "naht.png", _node(pipeline, "make")["step_key"])

    assert work.pending_count(conn, pipeline, describe) == 1
    conn.execute(
        "INSERT INTO item_statements (item_type, item_id, step_key, role, text,"
        " created_at) VALUES (?,?,?,'interpret','Schliffbild.',"
        " '2026-08-22T00:00:00Z')",
        (PICTURE, item_id, describe["step_key"]))
    conn.commit()
    assert work.pending_count(conn, pipeline, describe) == 0


def test_a_page_and_a_photograph_never_settle_each_other(db, picture_type, maker):
    """The general tables carry the TYPE beside the id, and this is what that
    is for.

    Every id space in the corpus starts at 1. While the built-ins kept tables
    of their own there were three of them and a projection keyed by a bare id
    made page 7's text the text of photograph 7 the first time one corpus held
    both. In `items` two types cannot collide — that is the point of the move —
    but the composite key is what the DERIVED tables are keyed by, and nothing
    stops a host overriding a type into a table of its own again
    (`content.ItemStorage`). So the guard is written where it belongs: two
    types, one id, two answers.
    """
    conn = db.connect()
    pipeline = _graph("vision.describe")
    item_id = _photograph(conn, "quer.png", _node(pipeline, "make")["step_key"])
    file_id = _file_of(conn, item_id)
    projection.put_item_text(conn, PICTURE, item_id, file_id,
                             "Ein Schliffbild.")
    projection.put_item_text(conn, content.PAGE, item_id, file_id,
                             "Seite sieben eines Berichts.",
                             locator={"page_no": 7})
    conn.commit()

    [part] = projection.parts_of(conn, file_id, PICTURE)
    assert part["text"] == "Ein Schliffbild.", (
        "a page's text became a photograph's — the two id spaces have been "
        "merged")
    [page_part] = projection.parts_of(conn, file_id, content.PAGE)
    assert page_part["text"] == "Seite sieben eines Berichts."


def test_a_crop_belongs_to_the_detection_that_made_it(db):
    """The isolation an item under a PARENT has, from a column the type
    declares. Two detections over one page are two opinions and both stand, so
    a describe node downstream of one must not see the other's.

    A file's SUBDIVISION is the opposite case and declares no producer column:
    there is one set per file however many graphs want it (`items` guarantee
    4), so filtering it by one's own divider could only ever exclude the right
    rows."""
    from mpa_corpus import testing

    conn = db.connect()
    p, by_id = testing.create_pipeline(conn, advanced=True)
    [page_id] = testing.seed_document(conn, pages=1)
    testing.seed_figure(conn, 1, page_id, by_id["detect"]["step_key"])
    testing.seed_figure(conn, 2, page_id, "some-other-detection")
    conn.commit()

    assert work.scope_total(conn, p, by_id["describe"]) == 1
    assert work.next_items(conn, p, by_id["describe"], limit=10) == [1]


# --- the seam -----------------------------------------------------------------

def test_the_seam_hands_the_executor_a_picture_and_its_bytes(
        db, picture_type, maker):
    conn = db.connect()
    pipeline = _graph("vision.describe")
    describe = _node(pipeline, "n0")
    item_id = _photograph(conn, "gefuege.png", _node(pipeline, "make")["step_key"],
                          data=b"the-actual-bytes")

    ctx = runner.Ctx(conn, pipeline, describe)
    [picture] = visuals.load(ctx, [item_id])
    assert picture.type == PICTURE
    assert picture.filename == "gefuege.png"
    # `VISUAL_FILE`: the item IS the file, so its picture is the file's bytes.
    assert visuals.png(picture) == b"the-actual-bytes"
    # No place inside a file, and none invented: this picture IS the file.
    # Everything about a citation into it hangs on that being empty rather
    # than "S. 1".
    assert picture.place == "" and picture.parent_id is None


def test_a_file_level_picture_is_not_grounded_in_its_neighbours(
        db, picture_type, maker):
    """A photograph in a folder beside a report is not necessarily OF that
    report. A model handed the report's prose under an unrelated micrograph
    writes a confident, specific, wrong description — so the context is the
    filename and whatever the producing step said, and nothing else."""
    conn = db.connect()
    pipeline = _graph("vision.describe")
    describe = _node(pipeline, "n0")
    item_id = _photograph(conn, "wärmeeinflusszone-200x.png",
                          _node(pipeline, "make")["step_key"])

    ctx = runner.Ctx(conn, pipeline, describe)
    [picture] = visuals.load(ctx, [item_id])
    context = visuals.context_for(ctx, picture)
    assert "wärmeeinflusszone-200x.png" in context
    assert len(context) < 200


# --- the projection -----------------------------------------------------------

def test_the_projection_makes_a_picture_findable(db, picture_type, maker):
    """`store.item` writes `item_text` for every type and the narrow figure
    columns only for a crop. That one row is what puts a photograph into the
    corpus search — `search.shared.passage_types()` takes it because the type
    is indexable and hangs off a file, with no line added anywhere."""
    conn = db.connect()
    pipeline = _graph("vision.describe", "store.item")
    describe, store = _node(pipeline, "n0"), _node(pipeline, "n1")
    item_id = _photograph(conn, "kraft-weg.png", _node(pipeline, "make")["step_key"])
    conn.execute(
        "INSERT INTO item_statements (item_type, item_id, step_key, role, text,"
        " created_at) VALUES (?,?,?,'interpret',"
        " 'Kraft-Weg-Diagramm einer Zugprobe.', '2026-08-22T00:00:00Z')",
        (PICTURE, item_id, describe["step_key"]))
    conn.commit()

    assert work.next_items(conn, pipeline, store, limit=10, active=True) == [item_id]
    runner.run(conn, pipeline, store, [item_id])

    [part] = projection.parts_of(conn, _file_of(conn, item_id), PICTURE)
    assert part["text"] == "Kraft-Weg-Diagramm einer Zugprobe."
    # Once projected there is nothing left to do — the projection's pending set
    # is "the projected value differs from the wanted one".
    assert work.pending_count(conn, pipeline, store, active=True) == 0


def _file_of(conn, item_id: int) -> int:
    return int(conn.execute("SELECT file_id FROM items WHERE id = ?",
                            (item_id,)).fetchone()[0])


# --- the graph ----------------------------------------------------------------

def test_the_editor_refuses_a_vision_step_over_something_with_no_picture(
        db, picture_type):
    """An edge that quietly never delivers an item is the hardest kind of
    broken graph to see, so it is refused where a person can read the reason."""
    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "text", "kind": "layout.native", "params": {}},
             {"node_id": "d", "kind": "vision.describe", "params": {}}]
    edges = [{"from_node": "src", "from_port": "out", "to_node": "text",
              "to_port": "in"},
             {"from_node": "text", "from_port": "out", "to_node": "d",
              "to_port": "in"}]
    problems = graph.validate(nodes, edges)
    assert any("picture" in p for p in problems), problems


def test_two_projections_of_different_types_are_both_allowed(db, picture_type,
                                                             maker):
    """`store.item` is a singleton because a projection owns a column, and a
    column holds one value — which is true PER TYPE. A pipeline that projects
    crops and photographs needs one of each; the old per-kind rule would have
    made the second type unprojectable rather than safe."""
    nodes = [
        {"node_id": "src", "kind": "source.documents", "params": {}},
        {"node_id": "make", "kind": "test.pictures", "params": {}},
        {"node_id": "gate", "kind": "pdf:gate", "params": {}},
        {"node_id": "detect", "kind": "pdf:figures", "params": {}},
        {"node_id": "store_pic", "kind": "store.item", "params": {}},
        {"node_id": "store_fig", "kind": "store.item", "params": {}},
    ]
    edges = [
        {"from_node": "src", "from_port": "out", "to_node": "make", "to_port": "in"},
        {"from_node": "src", "from_port": "out", "to_node": "gate", "to_port": "in"},
        {"from_node": "gate", "from_port": "has_graphics", "to_node": "detect",
         "to_port": "in"},
        {"from_node": "make", "from_port": "out", "to_node": "store_pic",
         "to_port": "text"},
        {"from_node": "detect", "from_port": "out", "to_node": "store_fig",
         "to_port": "text"},
    ]
    assert graph.validate(nodes, edges) == []

    # Two of the SAME type is still refused, for the original reason: they
    # would both own `figures.description`, and a column holds one value.
    nodes.append({"node_id": "store_again", "kind": "store.item", "params": {}})
    edges.append({"from_node": "detect", "from_port": "out",
                  "to_node": "store_again", "to_port": "text"})
    assert any("only once per pdf/figure" in p
               for p in graph.validate(nodes, edges)), graph.validate(nodes, edges)


def test_one_step_fed_two_kinds_of_picture_is_refused(db, picture_type, maker):
    """Resolving that silently is the trap the whole id-space argument is
    about: `step_results` is keyed by (kind, id), figure ids and item ids both
    start at 1, and one step serving both would settle one type's items against
    the other's. Two types mean two nodes, and the graph says so."""
    nodes = [
        {"node_id": "src", "kind": "source.documents", "params": {}},
        {"node_id": "make", "kind": "test.pictures", "params": {}},
        {"node_id": "gate", "kind": "pdf:gate", "params": {}},
        {"node_id": "detect", "kind": "pdf:figures", "params": {}},
        {"node_id": "describe", "kind": "vision.describe", "params": {}},
    ]
    edges = [
        {"from_node": "src", "from_port": "out", "to_node": "make", "to_port": "in"},
        {"from_node": "src", "from_port": "out", "to_node": "gate", "to_port": "in"},
        {"from_node": "gate", "from_port": "has_graphics", "to_node": "detect",
         "to_port": "in"},
        {"from_node": "make", "from_port": "out", "to_node": "describe",
         "to_port": "in"},
        {"from_node": "detect", "from_port": "out", "to_node": "describe",
         "to_port": "in"},
    ]
    problems = graph.validate(nodes, edges)
    assert any("one node per type" in p for p in problems), problems

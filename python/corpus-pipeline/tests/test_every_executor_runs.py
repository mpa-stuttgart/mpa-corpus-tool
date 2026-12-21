"""Every executor of the description cascade is DISPATCHED at least once.

Written after a column rename broke `llm.extract` and 1142 green tests said
nothing, and after measuring the rest: instrumenting `runner.run` over the
whole suite showed that **nine of thirty** node kinds were ever dispatched.
The other twenty-one were named in tests only inside a `nodes`/`edges` literal
— model lists, fingerprint freezes, graph validation — which proves a graph
containing them is well-formed and nothing about the code that runs them.

That is a whole class of silent breakage, not one typo. Every executor here
reads `files`, `items`, `item_text` or `item_statements` by column name, and a
rename in any of them is invisible until a corpus runs the step.

What this file is NOT: a test of what the models say. Each step gets a stubbed
answer, and the assertion is that the step ran, wrote what its declaration
claims it writes, and reported the item as done. That is the cheap half, and
it is the half that breaks.

Deliberately left out: `docgraph.link`, `docgraph.assemble` and
`embed.evidence`. They belong to the evidence-unit model, which is inventory
item 6 and about to change shape; pinning them now would freeze the thing that
has to move. `source.documents` and `merge` are pass-throughs with no body.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import (graph as pipelines, plugins, projection,
                        runner, runtime, statements, testing)

SHOT = "photo/shot"

#: A plugin whose item type is DRAWABLE FROM A BLOB. `pdf/figure` is
#: `visual="drawn"`, so a picture of one is fetched from a running plugin over
#: HTTP — which is why the vision steps had no dispatch coverage at all. A blob
#: type takes the network out and leaves the executor.
PHOTO_MANIFEST = {
    "id": "photo", "contract": "1.0", "version": "test",
    "presentation": {
        "content_types": [
            {"id": "shot", "parent": "mpa/file",
             "name": {"de": "Aufnahme", "en-US": "Shot"},
             "name_plural": {"de": "Aufnahmen", "en-US": "shots"},
             "locator": {}, "label": {"de": "Aufnahme", "en-US": "Shot"},
             "visual": "blob"},
        ],
        "file_types": [{"content_type": "image/png", "extensions": [".png"],
                        "subdivides": "shot"}],
    },
    "analysis": {"nodes": [
        {"kind": "extract", "input_type": "mpa/file", "output_type": "shot",
         "group": "ingest", "outputs": ["out", "error"],
         "reads_source": True, "text": True},
    ]},
}

ANSWER = "Eine geschweisste Zugprobe, Bruch ausserhalb der Naht."


class _Says:
    """A chat port that answers, instead of the suite's one that refuses.

    Per-kind answers because two steps parse what they get: `llm.classify`
    wants one of its declared outcomes and `llm.crosscheck` a verdict. The
    rest take prose.
    """

    def __init__(self):
        self.calls: list[dict] = []
        self.reply = ANSWER

    def chat(self, prompt, images=None, model=None, **kw):
        self.calls.append({"model": model, "images": len(images or []),
                           "prompt": prompt})

        class R:
            ok = True
            error = None
            text = self.reply
            duration_s = 0.1
        return R()

    def warmup(self, *a, **kw):
        return True

    def service_of(self, model):
        return None

    def loaded(self):
        return set()

    def is_cold(self, model=None):
        return False


class _Vectors:
    """An embedding port that returns a fixed vector. The suite's own port
    refuses, which is right for a unit test and is exactly why the two
    embedding steps had no dispatch coverage either.

    `numpy` and not a list: the store writes `vector.tobytes()`, so a port that
    answered with plain lists would pass its own type check and fail in the
    writer — which is the shape of bug this whole file exists to catch."""

    DIM = 8

    def embed_texts(self, texts, model, num_ctx=None, timeout=None):
        import numpy as np
        return [np.full(self.DIM, 0.1, dtype="float32") for _ in texts]

    def embed_images(self, pngs, model=None, timeout=None):
        import numpy as np
        return [np.full(self.DIM, 0.2, dtype="float32") for _ in pngs]


@pytest.fixture()
def cascade(db):
    """One file, one drawable item, a graph with the whole model cascade in it,
    and a model that answers. Returns (conn, pipeline, {node_id: node}, chat).
    """
    plugins.enable(plugins.parse(PHOTO_MANIFEST))
    conn = db.connect()
    says = _Says()
    runtime.configure(runtime.Runtime(
        store=runtime.current().store, blobs=runtime.current().blobs,
        chat=says, embed=_Vectors(),
        settings=runtime.current().settings))

    testing.seed_document(conn, doc_id=1, pages=1)
    # A one-pixel PNG is enough: nothing here decodes it, and a fixture that
    # needed a real image would be testing the image library.
    blob = runtime.get_blobs()
    ref = "shot/1.png"
    blob.put(ref, b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, locator, step_key, blob_ref, meta_json, created_at)"
        " VALUES (500, 1, 1, ?, NULL, 0, '{}', 'maker', ?, ?,"
        " '2026-08-25T00:00:00Z')",
        (SHOT, ref, json.dumps({"kind": "figure", "caption": "Bild 1"})))
    projection.put_item_text(conn, SHOT, 500, 1, "", ordinal=0, locator={},
                             label="Bild 1")
    conn.commit()

    p = _graph(conn)
    yield conn, p, {n["node_id"]: n for n in p["nodes"]}, says
    conn.close()


def _graph(conn):
    def node(node_id, kind, params=None):
        return {"node_id": node_id, "kind": kind, "params": params or {},
                "pos_x": 0, "pos_y": 0, "label": None}

    nodes = [
        node("source", "source.documents"),
        node("make", "photo:extract"),
        node("structure", "vision.structure", {"model": "m"}),
        node("describe", "vision.describe", {"model": "m"}),
        node("presort", "route.rule", {"rules": [
            {"id": "kritisch", "field": "has_table", "op": "==", "value": 1}]}),
        node("classify", "llm.classify", {"model": "m", "outcomes": [
            {"id": "einfach", "description": "eindeutig"},
            {"id": "schwierig", "description": "unklar"}]}),
        node("review", "llm.review", {"model": "m"}),
        node("crosscheck", "llm.crosscheck", {"model": "m"}),
        node("human", "human.review", {}),
        node("merge", "merge"),
        node("compose", "text.compose"),
        node("project", "store.item", {"model": "e"}),
        node("visual", "embed.visual", {"model": "v"}),
    ]

    def edge(a, b, port="out", into="in"):
        return {"from_node": a, "from_port": port, "to_node": b,
                "to_port": into}

    edges = [
        edge("source", "make"),
        edge("make", "structure"), edge("structure", "describe"),
        edge("describe", "presort"),
        edge("presort", "classify", "other"),
        edge("presort", "review", "kritisch"),
        edge("classify", "review", "schwierig"),
        edge("classify", "merge", "einfach"),
        edge("review", "crosscheck"),
        edge("crosscheck", "merge", "consistent"),
        edge("crosscheck", "human", "conflict"),
        edge("human", "merge", "accepted"),
        edge("merge", "compose"),
        # the projection takes a reading; its items are the reading's items
        edge("compose", "project", into="text"),
        edge("make", "visual"),
    ]
    assert pipelines.validate(nodes, edges) == []
    return pipelines.create(conn, "Kaskade", nodes, edges)


def _run(conn, p, node, ids=(500,)):
    return runner.run(conn, p, node, list(ids))


# --- the model steps ----------------------------------------------------------

def test_vision_structure_runs_and_records_a_statement(cascade):
    conn, p, by_id, says = cascade
    assert _run(conn, p, by_id["structure"]) == {500: "out"}
    assert says.calls and says.calls[0]["images"] == 1
    assert statements.text_of(conn, SHOT, 500,
                              by_id["structure"]["step_key"]) == ANSWER


def test_vision_describe_runs_and_publishes_a_candidate(cascade):
    conn, p, by_id, says = cascade
    assert _run(conn, p, by_id["describe"]) == {500: "out"}
    assert statements.text_of(conn, SHOT, 500,
                              by_id["describe"]["step_key"]) == ANSWER


def test_llm_review_reads_the_description_under_it(cascade):
    conn, p, by_id, says = cascade
    _run(conn, p, by_id["describe"])
    says.reply = "Korrigierte Fassung."
    assert _run(conn, p, by_id["review"]) == {500: "out"}
    assert statements.text_of(conn, SHOT, 500,
                              by_id["review"]["step_key"]) == "Korrigierte Fassung."
    # It saw what the step below it said — that is the whole point of a review.
    assert ANSWER in says.calls[-1]["prompt"]


def test_llm_crosscheck_leaves_by_a_verdict_port(cascade):
    conn, p, by_id, says = cascade
    _run(conn, p, by_id["describe"])
    _run(conn, p, by_id["review"])
    says.reply = json.dumps({"urteil": "stimmig", "begruendung": "passt"})
    out = _run(conn, p, by_id["crosscheck"])
    assert out[500] in ("consistent", "conflict")


def test_llm_classify_leaves_by_one_of_its_declared_outcomes(cascade):
    conn, p, by_id, says = cascade
    _run(conn, p, by_id["describe"])
    says.reply = json.dumps({"einstufung": "schwierig"})
    out = _run(conn, p, by_id["classify"])
    assert out[500] in ("einfach", "schwierig", "other")


# --- the steps with no model --------------------------------------------------

def test_route_rule_gives_every_item_exactly_one_outcome(cascade):
    conn, p, by_id, _ = cascade
    _run(conn, p, by_id["describe"])
    out = _run(conn, p, by_id["presort"])
    assert out == {500: "other"}


def test_human_review_decides_by_its_default_and_says_nothing(cascade):
    """It routes the item ON — that is the whole change of 2026-08-28: the
    step used to park it with an outcome no port matches, so everything below
    a review waited for a click.

    And it stores no statement. A decision's statement is the text a PERSON
    endorsed and it wins by being nearer, so writing one here would republish
    the reading underneath as if somebody had looked at it."""
    from mpa_corpus import nodes as node_types

    conn, p, by_id, _ = cascade
    _run(conn, p, by_id["describe"])
    assert _run(conn, p, by_id["human"]) == {500: "accepted"}
    row = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE step_key = ?"
        " AND target_id = 500", (by_id["human"]["step_key"],)).fetchone()
    assert row["outcome"] == "accepted"
    assert node_types.AUTO_DECISION in row["detail"]
    assert not statements.text_of(conn, SHOT, 500,
                                  by_id["human"]["step_key"])


def test_a_decision_already_there_is_not_overwritten(cascade):
    """A person's word is not something a re-run undoes — and neither is an
    automatic one, which would otherwise take the item back out of the queue
    it is sitting in."""
    conn, p, by_id, _ = cascade
    _run(conn, p, by_id["describe"])
    key = by_id["human"]["step_key"]
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " detail, created_at) VALUES (?,?,?,'rejected','{}','x')",
        (key, SHOT, 500))
    conn.commit()
    assert _run(conn, p, by_id["human"]) == {500: "rejected"}


def test_store_text_publishes_the_text_of_record(cascade):
    conn, p, by_id, says = cascade
    _run(conn, p, by_id["describe"])
    assert _run(conn, p, by_id["project"]) == {500: "out"}
    row = conn.execute(
        "SELECT text FROM item_text WHERE item_type = ? AND item_id = 500",
        (SHOT,)).fetchone()
    assert row["text"] == ANSWER


def test_the_projection_writes_the_vector_of_what_it_published(cascade):
    """One step, one key: the vector and the text it is a vector OF are two
    columns of the same slice, which is the whole reason the two nodes were
    merged."""
    conn, p, by_id, _ = cascade
    _run(conn, p, by_id["describe"])
    assert _run(conn, p, by_id["project"]) == {500: "out"}
    key = by_id["project"]["step_key"]
    assert conn.execute(
        "SELECT COUNT(*) FROM item_vectors WHERE item_type = ? AND item_id = 500"
        " AND step_key = ?", (SHOT, key)).fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE item_type = ? AND item_id = 500"
        " AND step_key = ?", (SHOT, key)).fetchone()[0] == 1


def test_the_vector_half_switches_off_and_the_text_still_publishes(cascade):
    """`embed: false` is how a graph says "publish, do not embed" — the reason
    the merge is a parameter and not the loss of a node."""
    conn, p, by_id, _ = cascade
    _run(conn, p, by_id["describe"])
    node = dict(by_id["project"])
    node["params"] = {**(node.get("params") or {}), "embed": False}
    assert _run(conn, p, node) == {500: "out"}
    assert conn.execute(
        "SELECT COUNT(*) FROM item_vectors WHERE item_type = ? AND item_id = 500"
        " AND step_key = ?", (SHOT, node["step_key"])).fetchone()[0] == 0
    assert conn.execute(
        "SELECT text FROM item_text WHERE item_type = ? AND item_id = 500"
        " AND step_key = ?", (SHOT, node["step_key"])).fetchone()["text"]


def test_embed_visual_embeds_the_picture_itself(cascade):
    """The one step that reads `ContentType.visual` and not
    `ContentType.described` — it needs no description at all, which is what
    lets it reach a page."""
    conn, p, by_id, _ = cascade
    assert _run(conn, p, by_id["visual"]) == {500: "out"}
    assert conn.execute(
        "SELECT COUNT(*) FROM item_visual_vectors WHERE item_type = ?"
        " AND item_id = 500", (SHOT,)).fetchone()[0] == 1


def test_text_compose_picks_the_nearest_reading_that_has_something_to_say(cascade):
    """The step at the centre of inventory item 23, and one that reads
    `item_statements` through `statements.pick_sql` — a column rename in that
    table is invisible everywhere else.

    Its rule is not "the nearest row wins" but "the nearest row that is not
    empty": a step that ran and had nothing to say does not shadow the step
    below it. Branch-routed producers cover disjoint items, so the two rules
    differ exactly here — where two steps read the SAME item and the nearer one
    came back blank.
    """
    conn, p, by_id, says = cascade
    _run(conn, p, by_id["describe"])
    # The review sits nearer to the composition than the description does, and
    # answers with nothing.
    says.reply = ""
    _run(conn, p, by_id["review"])

    assert _run(conn, p, by_id["compose"]) == {500: "out"}
    assert statements.text_of(conn, SHOT, 500,
                              by_id["compose"]["step_key"]) == ANSWER

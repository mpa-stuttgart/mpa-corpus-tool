"""A data state can be read AS IF the holdings had been analysed differently.

Two questions a comparison of data states has to be able to ask, and neither
could be answered from the rows before 2026-09-28:

* **as if only these aspects** — what a file analysed for less would hold. Per
  STEP, off the run's own gates (`aspects.open_steps`), plus one row-level half:
  a published text needs the aspects of the step whose words it is
  (`item_text.source_step`), because a scan's transcription reaches the corpus
  under the page projection's cheap gate.
* **as if nothing had been requested** — without what a request computed for a
  file whose scope did not want it (`item_demands`). What a request merely
  computed before the scheduler got there stays.

Both only take away, and both reach the retrieval — the keyword ladder
(`shared.scope_sql`) and the dense arms (their hits are read back through the
same clause, and a channel whose vector half is shut is not offered at all).
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.data import configs, embeddings
from backend.data.search import search_pages_tolerant, shared
from mpa_corpus import content, plugins, runner, testing, work
from mpa_corpus import embed as engine_embed
from mpa_corpus import graph as pipelines

EVERY_TIER = ["minimal", "standard", "full"]

NATIVE = "Zugversuch am Feinkornbaustahl"
SCANNED = "Kerbschlagbiegeversuch nach Charpy"
REQUESTED = "Härteprüfung nach Vickers"


def _graph(conn):
    """The seed's page spine without its router: the text layer and a
    transcription capped `full`, merged, published with a vector for
    `standard` and up."""
    testing.enable_pdf_plugin()
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "transcribe", "kind": "pdf:transcribe",
         "params": {"model": "vlm"}, "aspects": ["full"]},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": "publish", "kind": "store.item",
         "params": {"embed": True, "model": "embed-test", "min_chars": 0},
         "aspects": {"text": EVERY_TIER, "vector": ["standard", "full"]}},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "transcribe",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "transcribe", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "publish",
         "to_port": "text"},
    ]
    created = pipelines.create(conn, "Spine", nodes, edges)
    return pipelines.get_pipeline(conn, created["id"])


@pytest.fixture
def holdings(db, monkeypatch):
    """Three pages analysed `full`: a text layer, a scan the vision model read,
    and a page whose text a request published."""
    monkeypatch.setattr(
        engine_embed, "embed_texts",
        lambda texts, **kw: [np.ones(3, dtype=np.float32) for _ in texts])
    conn = db.connect()
    pipeline = _graph(conn)
    key = {n["node_id"]: n["step_key"] for n in pipeline["nodes"]}
    testing.seed_document(conn, doc_id=1, pages=3, name="A.pdf",
                          aspects=["full"])
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES (?,?,1,'out','2026-09-28T00:00:00Z')",
        (key["divide"], content.target_kind(content.FILE)))
    for page, layer, vision in ((101, NATIVE, ""), (102, "", SCANNED),
                                (103, REQUESTED, "")):
        testing.seed_page_text(conn, page, key["divide"], layer)
        testing.seed_page_text(conn, page, key["transcribe"], vision)
    for node_id in ("compose", "publish"):
        node = next(n for n in pipeline["nodes"] if n["node_id"] == node_id)
        runner.run(conn, pipeline, node,
                   work.pending_items(conn, pipeline, node))
    # Page 103's publication was asked for, for a file that did not want it.
    conn.execute(
        "INSERT INTO item_demands (item_type, item_id, step_key, demand_id,"
        " in_scope) VALUES (?, 103, ?, 1, 0)", (content.PAGE, key["publish"]))
    conn.commit()
    yield conn, pipeline, key
    conn.close()
    plugins.reset()


def _state(conn, pipeline, as_if=None) -> dict:
    config = configs.resolve_data_state(conn, config_id=pipeline["id"],
                                        as_if=as_if)
    return shared.with_state(conn, None, configs.search_state(config))


def _found(conn, pipeline, query, as_if=None) -> bool:
    hits, _, _ = search_pages_tolerant(conn, query,
                                       filters=_state(conn, pipeline, as_if))
    return bool(hits)


def test_the_unnarrowed_state_finds_all_three(holdings):
    conn, pipeline, _ = holdings
    assert all(_found(conn, pipeline, q) for q in (NATIVE, SCANNED, REQUESTED))


def test_as_if_minimal_the_scan_was_never_read(holdings):
    """Published under a `minimal` gate — and a vision model's words."""
    conn, pipeline, _ = holdings
    minimal = {"aspects": ["minimal"]}
    assert _found(conn, pipeline, NATIVE, minimal)
    assert not _found(conn, pipeline, SCANNED, minimal)
    assert _found(conn, pipeline, SCANNED, {"aspects": ["full"]})


def test_as_if_nothing_was_requested(holdings):
    conn, pipeline, _ = holdings
    unasked = {"requested": False}
    assert not _found(conn, pipeline, REQUESTED, unasked)
    assert _found(conn, pipeline, NATIVE, unasked)


def test_a_request_the_scope_wanted_anyway_stays(holdings):
    conn, pipeline, _ = holdings
    conn.execute("UPDATE item_demands SET in_scope = 1")
    conn.commit()
    assert _found(conn, pipeline, REQUESTED, {"requested": False})


def test_the_dense_arms_read_the_same_narrowing(holdings):
    """A dense hit is read back through the row it names, and the narrowing is
    in that read: a candidate it leaves out is not hydrated."""
    conn, pipeline, _ = holdings
    pages = [101, 102, 103]

    def rows(as_if):
        return set(embeddings._item_rows(conn, content.PAGE, pages,
                                         _state(conn, pipeline, as_if)))

    assert rows(None) == {101, 102, 103}
    assert rows({"aspects": ["standard"]}) == {101, 103}
    assert rows({"requested": False}) == {101, 102}


def test_a_shut_vector_half_offers_no_channel(holdings):
    conn, pipeline, key = holdings

    def vector_steps(as_if):
        config = configs.resolve_data_state(conn, config_id=pipeline["id"],
                                            as_if=as_if)
        return {c["vector_step"] for c in config["vector_channels"]}

    assert vector_steps(None) == {key["publish"]}
    assert vector_steps({"aspects": ["standard"]}) == {key["publish"]}
    assert vector_steps({"aspects": ["minimal"]}) == set()

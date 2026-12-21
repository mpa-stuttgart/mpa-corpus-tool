"""A built-in step that works item by item runs more than one slice (2026-12-18).

`test_a_step_runs_more_than_one_slice.py` let a contributed kind run several
slices at once and no built-in. On the house installation that left 383,000
items behind six single-writer steps — five `store.item` projections and a
`text.compose` — while the plugin steps beside them ran at their ceiling, and a
re-keyed `route.file` re-routed 194,714 files in 3,045 slices one after another.

Five built-ins write nothing beyond the items and files of their own slice and
are `item_wise` now. What makes that safe is the LEASE, which is per file:
`store.item` rebuilds a file's text (`projection.rebuild_files`), and only the
slice that holds the file does. These tests say so rather than assume it.

The other half: a model service takes one slice unless the deployment names it
(`scheduler_service_slices`) — otherwise every embedding projection still
queued behind one slot, whatever its kind declared.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np
import pytest

from mpa_corpus import (aspects, backlog, content, graph as pipelines, nodes,
                        runner, scheduler, statements, work)
from mpa_corpus import embed as embeddings
from mpa_corpus.config import EngineConfig
from mpa_corpus.testing import seed_document

#: The built-ins that work item by item. A kind joins only once its executor
#: has been read for anything it shares across items or files.
ITEM_WISE_BUILT_INS = {"store.item", "text.compose", "route.file",
                       "attr.regex", "attr.lookup"}

#: Kinds that compose across items, or keep state per file that more than one
#: of their items writes: one writer each.
ONE_WRITER = {"attr.derive", "store.attributes", "docgraph.assemble", "merge"}


def test_exactly_the_per_item_built_ins_are_item_wise():
    built_in = {k for k, nt in nodes.NODE_TYPES.items()
                if nt.item_wise and not nt.plugin}
    assert built_in == ITEM_WISE_BUILT_INS
    assert not {k for k in ONE_WRITER if k in nodes.NODE_TYPES
                and nodes.NODE_TYPES[k].item_wise}


# --- two slices of one projection ---------------------------------------------

PUBLISH = "publish"
RUN = 1


def _pipeline(conn):
    nodes_ = [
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
    created = pipelines.create(conn, "Publish", nodes_, edges)
    return pipelines.get_pipeline(conn, created["id"])


def _node(pipeline, node_id=PUBLISH):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


@pytest.fixture
def two_reports(db, monkeypatch):
    monkeypatch.setattr(
        embeddings, "embed_texts",
        lambda texts, **kw: [np.ones(3, dtype=np.float32) for _ in texts])
    conn = db.connect()
    for doc in (1, 2):
        seed_document(conn, doc_id=doc, pages=2, name=f"{doc}.pdf")
        conn.execute("UPDATE files SET aspects = ? WHERE id = ?",
                     ('["text","semantic-search"]', doc))
        aspects.resolve_file(conn, doc)
    pipeline = _pipeline(conn)
    divide, compose = _node(pipeline, "divide"), _node(pipeline, "compose")
    for doc in (1, 2):
        conn.execute(
            "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
            " target_id, outcome, created_at)"
            " VALUES (?,?,?,'out','2026-12-18T00:00:00Z')",
            (divide["step_key"], content.target_kind(content.FILE), doc))
        for page in (doc * 100 + 1, doc * 100 + 2):
            statements.put_reading(conn, content.PAGE, page,
                                   compose["step_key"], f"Seite {page}")
            conn.execute(
                "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
                " target_id, outcome, created_at)"
                " VALUES (?,?,?,'out','2026-12-18T00:00:00Z')",
                (compose["step_key"], content.target_kind(content.PAGE), page))
    conn.commit()
    yield db, conn, pipeline
    conn.close()


@pytest.fixture
def _leases(monkeypatch):
    backlog.reset()
    monkeypatch.setattr(backlog, "running", lambda: True)
    yield
    backlog.reset()


def test_two_slices_of_a_projection_write_their_own_files(two_reports, _leases):
    store, conn, pipeline = two_reports
    node = _node(pipeline)
    key = node["step_key"]
    entry = backlog._Entry((RUN, PUBLISH), {}, {"node_id": PUBLISH}, False, ())
    entry.complete = True
    for doc in (1, 2):
        entry.counts.put(doc, 4, 0, 4, at=0)   # enough for one claim each
    backlog._entries[(RUN, PUBLISH)] = entry

    first = backlog.claim(RUN, PUBLISH, key, batch=1)
    second = backlog.claim(RUN, PUBLISH, key, batch=1)
    assert first.files and second.files
    assert not set(first.files) & set(second.files)

    found: dict[int, list[int]] = {}
    errors: list[BaseException] = []
    inside = threading.Barrier(2)

    def slice_(lease):
        own = store.connect()
        try:
            items = work.next_items(own, pipeline, node, 64,
                                    files=list(lease.files))
            found[lease.files[0]] = items
            inside.wait(5)
            runner.run(own, pipeline, node, items)
        except BaseException as exc:      # noqa: BLE001 - reported below
            errors.append(exc)
        finally:
            own.close()

    threads = [threading.Thread(target=slice_, args=(lease,))
               for lease in (first, second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors, errors
    # Each slice took the items of the files it holds, and only those.
    assert {doc: sorted(ids) for doc, ids in found.items()} == {
        1: [101, 102], 2: [201, 202]}

    published = conn.execute(
        "SELECT item_id, file_id FROM item_text WHERE step_key = ?"
        " AND item_type = ?", (key, content.PAGE)).fetchall()
    assert sorted((r[0], r[1]) for r in published) == [
        (101, 1), (102, 1), (201, 2), (202, 2)]
    whole = conn.execute(
        "SELECT file_id, COUNT(*) FROM file_text WHERE step_key = ?"
        " GROUP BY file_id", (key,)).fetchall()
    assert sorted((r[0], r[1]) for r in whole) == [(1, 1), (2, 1)]
    vectors = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT item_id) FROM item_vectors"
        " WHERE step_key = ?", (key,)).fetchone()
    assert tuple(vectors) == (4, 4)
    # A projection is done by its rows (`C_PROJECTION`), and they are.
    assert work.pending_items(conn, pipeline, node) == []


# --- a model service ----------------------------------------------------------

def _projection(key: str) -> dict:
    return {"node": {"step_key": key, "kind": "store.item", "node_id": key},
            "run_id": RUN, "model": "embed-test", "item_wise": True,
            "batch": 64, "pipeline": {"id": 1}}


@pytest.fixture
def embedder(monkeypatch):
    monkeypatch.setattr(scheduler.runtime, "chat", lambda: SimpleNamespace(
        service_of=lambda model: "rag-text-embed"))
    monkeypatch.setattr(scheduler, "background_paused", lambda: False)
    monkeypatch.setattr(backlog, "spare", lambda *_a: True)
    scheduler._failing.clear()

    def configure(**kw):
        monkeypatch.setattr(scheduler.runtime, "config",
                            lambda: EngineConfig(**kw))
    configure()
    return configure


def test_a_model_service_takes_one_slice_unless_it_is_named(embedder):
    a, b = _projection("a"), _projection("b")
    assert scheduler._can_dispatch(a, [], cpu_slots=8, step_slices=4)
    assert not scheduler._can_dispatch(b, [a], cpu_slots=8, step_slices=4)
    assert not scheduler._can_dispatch(a, [a], cpu_slots=8, step_slices=4)


def test_a_named_service_takes_its_slices_from_every_step(embedder):
    embedder(scheduler_service_slices=(("rag-text-embed", 3),))
    a, b = _projection("a"), _projection("b")
    # Two projections beside each other, and a second slice of one of them...
    assert scheduler._can_dispatch(b, [a], cpu_slots=1, step_slices=4)
    assert scheduler._can_dispatch(a, [a, b], cpu_slots=1, step_slices=4)
    # ...up to what the service takes, whatever the step's own ceiling.
    assert not scheduler._can_dispatch(b, [a, a, b], cpu_slots=1,
                                       step_slices=4)
    assert scheduler._why_no_more(b, [a, a, b], EngineConfig(
        scheduler_workers=32, scheduler_step_slices=4,
        scheduler_service_slices=(("rag-text-embed", 3),))) == "resource_full"


def test_a_gpu_group_is_named_by_its_group(embedder):
    embedder(scheduler_resource_groups=(("embed-test", "gpu0"),),
             scheduler_service_slices=(("gpu0", 2),))
    a = _projection("a")
    assert scheduler._resource_of(a) == "gpu:gpu0"
    assert scheduler._can_dispatch(a, [a], cpu_slots=1, step_slices=4)
    assert not scheduler._can_dispatch(a, [a, a], cpu_slots=1, step_slices=4)

"""A project whose analysis is switched off is not picked up by the regular runs.

`projects.analysis_enabled = 0` keeps the scheduler off every file of the
project — annotated steps and unannotated ones alike — on both sides of the
progress bar, the way an aspect gate does (`work._aspect_clause`). Three things
it must NOT do, and those are the tests below the first: take away what was
computed, stop a demand for one thing in it, and need anything but switching
back on to make the open work reappear.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, tree, work
from mpa_corpus.testing import seed_document


def _pipeline(conn):
    """The documents and one file-level step, unannotated — the pause holds
    for a step no aspect gates."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "step", "kind": "attr.regex", "params": {}},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    p = pipelines.create(conn, "Test", nodes, edges)
    pipeline = pipelines.get_pipeline(conn, p["id"])
    return pipeline, next(n for n in pipeline["nodes"] if n["node_id"] == "step")


def _project_of(conn, file_id):
    return int(conn.execute("SELECT project_id FROM files WHERE id = ?",
                            (file_id,)).fetchone()[0])


@pytest.fixture
def two_projects(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    seed_document(conn, doc_id=2, pages=2, name="B.pdf")
    assert _project_of(conn, 1) != _project_of(conn, 2)
    yield conn
    conn.close()


def test_a_paused_project_leaves_both_sides_of_the_count(two_projects):
    conn = two_projects
    pipeline, node = _pipeline(conn)
    assert work.progress(conn, pipeline, node)["total"] == 2

    tree.set_project_analysis(conn, _project_of(conn, 1), False)
    conn.commit()
    assert work.progress(conn, pipeline, node) == \
        {"total": 1, "done": 0, "pending": 1}
    assert work.next_items(conn, pipeline, node, 10) == [2]


def test_pausing_removes_nothing_and_resuming_brings_the_work_back(two_projects):
    conn = two_projects
    pipeline, node = _pipeline(conn)
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES (?, ?, 1, 'out', '2026-09-15T00:00:00Z')",
        (node["step_key"], content.target_kind(content.FILE)))
    project = _project_of(conn, 1)

    tree.set_project_analysis(conn, project, False)
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM step_results WHERE step_key = ?",
                        (node["step_key"],)).fetchone()[0] == 1

    tree.set_project_analysis(conn, project, True)
    conn.commit()
    assert work.progress(conn, pipeline, node) == \
        {"total": 2, "done": 1, "pending": 1}


def test_a_demand_is_not_stopped_by_the_pause(two_projects):
    """Switching a project off stops the regular runs, not a question somebody
    asks about one thing in it."""
    conn = two_projects
    pipeline, node = _pipeline(conn)
    tree.set_project_analysis(conn, _project_of(conn, 1), False)
    tree.set_project_analysis(conn, _project_of(conn, 2), False)
    conn.commit()
    assert work.pending_items(conn, pipeline, node) == []
    assert work.pending_items(conn, pipeline, node, file_id=1,
                              ungated=True) == [1]


def test_the_pause_reaches_a_part_through_its_file(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=3, name="A.pdf")
    seed_document(conn, doc_id=2, pages=2, name="B.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
    ]
    edges = [{"from_node": "source", "to_node": "divide", "to_port": "in"},
             {"from_node": "divide", "to_node": "compose", "to_port": "text"}]
    p = pipelines.create(conn, "Teilen", nodes, edges)
    pipeline = pipelines.get_pipeline(conn, p["id"])
    node = next(n for n in pipeline["nodes"] if n["node_id"] == "compose")
    before = work.scope_total(conn, pipeline, node)

    tree.set_project_analysis(conn, _project_of(conn, 2), False)
    conn.commit()
    assert work.scope_total(conn, pipeline, node) == before - 2
    conn.close()

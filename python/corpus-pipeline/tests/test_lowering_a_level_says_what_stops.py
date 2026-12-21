"""Taking an aspect away is shown before it happens, in documents.

Lowering a project from `full` to `minimal` is one click and reaches every file
in it. `aspects.preview_change` answers what that click would stop — how many
documents, which names they lose and which steps stop for them — without
writing anything, so the surface can ask before it applies.

A dropped NAME is not by itself a loss. The tiers are annotated upwards, so
going from `minimal` to `standard` drops the name `minimal` and keeps every step
running; that must not warn. And the vector half of a publish is gated on its
own, so a level that keeps the text but stops the embedding still counts.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import aspects
from mpa_corpus.testing import seed_document

UP_FROM_MINIMAL = ["minimal", "standard", "full"]

PIPELINE = {
    "nodes": [
        {"node_id": "read", "kind": "text.compose", "params": {},
         "aspects": UP_FROM_MINIMAL},
        {"node_id": "publish", "kind": "store.item", "params": {},
         "aspects": {"text": UP_FROM_MINIMAL, "vector": ["standard", "full"]}},
        {"node_id": "ocr", "kind": "text.compose", "params": {},
         "aspects": ["full"]},
    ],
    "edges": [],
}


def _row(conn, file_id, name, parent_id=None, folder=False, wanted=None):
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type, aspects) VALUES (?, 1, ?, ?, ?, ?, ?)",
        (file_id, parent_id, name, name,
         "inode/directory" if folder else "application/pdf",
         json.dumps(wanted) if wanted else None))
    conn.commit()


@pytest.fixture
def project(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=1, name="Haupt.pdf", aspects=("full",))
    _row(conn, 10, "Anlagen", folder=True)
    _row(conn, 11, "Anlage-1.pdf", parent_id=10)
    _row(conn, 12, "Anlage-2.pdf", parent_id=10)
    aspects.resolve_project(conn, 1)
    yield conn
    conn.close()


def _steps(out):
    return {(s["node_id"], s["channel"]): s["documents"] for s in out["steps"]}


def test_lowering_the_base_counts_documents_not_folders(project):
    out = aspects.preview_change(project, 1, ["minimal"], pipeline=PIPELINE)
    assert out["documents"] == 3
    assert out["aspects"] == [{"aspect": "full", "documents": 3}]
    assert _steps(out) == {("ocr", ""): 3, ("publish", "vector"): 3}


def test_nothing_is_written(project):
    aspects.preview_change(project, 1, [], pipeline=PIPELINE)
    assert aspects.granted(project, 11) == {"full"}
    row = project.execute("SELECT aspects FROM projects WHERE id = 1").fetchone()
    assert json.loads(row[0]) == ["full"]


def test_a_dropped_name_that_stops_nothing_is_no_loss(project):
    project.execute("UPDATE projects SET aspects = ? WHERE id = 1",
                    (json.dumps(["minimal"]),))
    aspects.resolve_project(project, 1)
    out = aspects.preview_change(project, 1, ["standard"], pipeline=PIPELINE)
    assert out == {"documents": 0, "aspects": [], "steps": []}


def test_without_a_graph_every_dropped_name_counts(project):
    out = aspects.preview_change(project, 1, ["standard"])
    assert out["documents"] == 3
    assert out["steps"] == []


def test_a_folder_takes_back_only_what_it_added(project):
    project.execute("UPDATE projects SET aspects = ? WHERE id = 1",
                    (json.dumps(["minimal"]),))
    project.execute("UPDATE files SET aspects = ? WHERE id = 10",
                    (json.dumps(["full"]),))
    aspects.resolve_project(project, 1)
    out = aspects.preview_change(project, 1, [], file_id=10, pipeline=PIPELINE)
    # The two annexes under the folder, not the main report beside it.
    assert out["documents"] == 2
    assert _steps(out) == {("ocr", ""): 2, ("publish", "vector"): 2}


def test_a_step_that_stops_is_not_counted_again_for_its_vector(project):
    out = aspects.preview_change(project, 1, [], pipeline=PIPELINE)
    steps = _steps(out)
    assert steps[("publish", "")] == 3
    assert ("publish", "vector") not in steps


def test_a_file_of_another_project_is_refused(project):
    with pytest.raises(ValueError):
        aspects.preview_change(project, 1, [], file_id=999, pipeline=PIPELINE)


def test_a_step_on_another_branch_stops_for_nobody(project, monkeypatch):
    """A gate says a step MAY run for a file; whether the file ever reaches it
    is the router's. Taking `standard` off two PDFs listed the office figure
    steps as losses (2026-10-06). A divided file counts only for the steps that
    have work for it; one nothing has divided yet keeps the cautious answer."""
    from mpa_corpus import work

    # Document 1 is divided (seeded with a page) and only `read` and `publish`
    # have work for it; `ocr` is the branch it never takes. The annexes have
    # no items yet.
    reached = {"read": {1}, "publish": {1}, "ocr": set()}
    asked: list[str] = []

    def files_in_scope(conn, pipeline, node, active=False):
        asked.append(node["node_id"])
        return reached[node["node_id"]]

    monkeypatch.setattr(work, "files_in_scope", files_in_scope)
    out = aspects.preview_change(project, 1, ["minimal"], pipeline=PIPELINE)

    assert out["documents"] == 3
    assert _steps(out) == {("ocr", ""): 2, ("publish", "vector"): 3}
    assert sorted(set(asked)) == ["ocr", "publish"] and len(asked) == 2, \
        "asked once per step, and only for the steps that would stop"

"""The aspect routes: setting the wanted sets, and asking what they would cost.

Annotating is an inference over the whole graph — a cap here, an inheritance
there — and at a hundred nodes nobody traces it by eye. So the server answers the
question directly, and this file is about the two ways it has to be right:

* the three node states, including `always`, which is the one worth having. A
  node nothing gates runs for every file whatever anybody selects, and those are
  the nodes somebody FORGOT to annotate — the reason a "selective" project still
  costs everything. Folded into `runs`, they would be invisible exactly when
  somebody is hunting for them.
* `unserved`: an aspect somebody granted that NO node in the graph serves. It
  reads as "analysis was asked for" and nothing will ever answer it, which is the
  failure mode that looks most like success.
"""
from __future__ import annotations

import pytest

from backend.data import connect
from mpa_corpus import graph as pipelines


def _call(fn, *args, **kw):
    """An endpoint with its admin guard neutralised — the guards themselves are
    checked at the bottom of this file. The pattern `test_pipeline_runs` uses."""
    import backend.api.routes.pipelines as mod
    import backend.api.routes.projects as proj
    from backend.data import access
    root = {"id": "1", "isAdmin": True}
    saved = (mod.require_machine, proj.require_admin, proj.require_user,
             proj.require_project, proj.require_machine)
    mod.require_machine = lambda *a, **k: None
    proj.require_admin = proj.require_user = lambda *a, **k: root
    proj.require_machine = lambda *a, **k: root
    proj.require_project = lambda *a, **k: root
    conn = connect()
    try:
        # The admin reads in the instance's first group, where a project they
        # make goes (no default group since 2026-11-13).
        access.ensure_groups(conn)
        gid = conn.execute("SELECT id FROM access_groups ORDER BY id"
                           " LIMIT 1").fetchone()["id"]
        conn.execute("INSERT OR IGNORE INTO group_members (group_id, user_id,"
                     " role, added_at) VALUES (?, ?, 'admin', 'x')",
                     (gid, root["id"]))
        conn.commit()
    finally:
        conn.close()
    try:
        return fn(*args, **kw)
    finally:
        (mod.require_machine, proj.require_admin, proj.require_user,
         proj.require_project, proj.require_machine) = saved


class _Req:
    """Enough of a Request for guards that are patched out anyway."""
    headers: dict = {}
    cookies: dict = {}


# publish ← compose ← {divide, vlm} — the shape the design recommends: a gated
# publish, a capped expensive arm, and everything else inheriting.
_NODES = [
    {"node_id": "source", "kind": "source.documents", "params": {}},
    {"node_id": "divide", "kind": "pdf:extract", "params": {}},
    {"node_id": "vlm", "kind": "text.compose", "params": {},
     "aspects": ["vlm-text"]},
    {"node_id": "compose", "kind": "text.compose", "params": {}},
    {"node_id": "publish", "kind": "store.item", "params": {"embed": False},
     "aspects": ["text"]},
]
_EDGES = [
    {"from_node": "source", "from_port": "out", "to_node": "divide",
     "to_port": "in"},
    {"from_node": "divide", "from_port": "out", "to_node": "vlm",
     "to_port": "text"},
    {"from_node": "divide", "from_port": "out", "to_node": "compose",
     "to_port": "text"},
    {"from_node": "vlm", "from_port": "out", "to_node": "compose",
     "to_port": "text"},
    {"from_node": "compose", "from_port": "out", "to_node": "publish",
     "to_port": "text"},
]


@pytest.fixture
def spine(db):
    conn = connect()
    try:
        created = pipelines.create(conn, "Spine", _NODES, _EDGES)
        conn.commit()
        return int(created["id"])
    finally:
        conn.close()


def _preview(pipeline_id, aspects):
    from backend.api.models import AspectPreviewRequest
    from backend.api.routes.pipelines import api_aspect_preview
    return _call(api_aspect_preview, pipeline_id,
                 AspectPreviewRequest(aspects=aspects), _Req())


def _states(body):
    return {n["node_id"]: n["state"] for n in body["nodes"]}


def test_the_catalog_is_what_the_graph_declares(spine):
    assert _preview(spine, [])["catalog"] == ["text", "vlm-text"]


def test_selecting_the_base_runs_the_cheap_spine_and_not_the_arm(spine):
    """The whole point of the cap, seen through the surface."""
    states = _states(_preview(spine, ["text"]))
    assert states["publish"] == "runs"
    assert states["compose"] == "runs"
    assert states["divide"] == "runs"
    assert states["vlm"] == "off"


def test_adding_the_expensive_aspect_turns_the_arm_on(spine):
    assert _states(_preview(spine, ["text", "vlm-text"]))["vlm"] == "runs"


def test_selecting_nothing_leaves_every_gated_node_off(spine):
    states = _states(_preview(spine, []))
    assert states["publish"] == "off"
    assert states["vlm"] == "off"


def test_an_unannotated_node_reads_as_always_and_not_as_runs(db):
    """The third state, and the reason it exists: nothing gates `divide` here, so
    it costs the same whatever is selected."""
    conn = connect()
    try:
        created = pipelines.create(
            conn, "Plain",
            [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "divide", "kind": "pdf:extract", "params": {}}],
            [{"from_node": "source", "from_port": "out", "to_node": "divide",
              "to_port": "in"}])
        conn.commit()
    finally:
        conn.close()
    body = _preview(int(created["id"]), ["text"])
    assert _states(body)["divide"] == "always"
    assert body["totals"]["always"] == 2      # the source counts too
    assert body["totals"]["off"] == 0


def test_an_aspect_nobody_serves_is_named(spine):
    """The failure that looks like success: granted, and no step will answer."""
    assert _preview(spine, ["text", "erfundenes"])["unserved"] == ["erfundenes"]


def test_a_served_aspect_is_not_reported_as_unserved(spine):
    assert _preview(spine, ["text", "vlm-text"])["unserved"] == []


def test_the_preview_is_a_lookup_over_the_graph(spine, monkeypatch):
    """No count of the corpus: the picker asks on every level the pointer rests
    on, and a backlog per node is a COUNT over every item of its type. Nothing
    on the page showed it, and on a full corpus each hover cost seconds."""
    from mpa_corpus import work

    def counted(*a, **k):
        raise AssertionError("the aspect preview counted the corpus")

    for name in ("pending_count", "pending_sql", "scope_total", "scope_sql",
                 "progress", "pending_total"):
        monkeypatch.setattr(work, name, counted)
    body = _preview(spine, ["text"])
    assert all("pending" not in n for n in body["nodes"])
    assert "pending" not in body["totals"]


# --- setting the wanted sets -------------------------------------------------

def _create_project(**kw):
    from backend.api.routes.projects import ProjectIn, api_create_project
    return _call(api_create_project, ProjectIn(**kw), _Req())


def _patch_project(project_id, **kw):
    from backend.api.routes.projects import ProjectPatch, api_update_project
    return _call(api_update_project, project_id, ProjectPatch(**kw), _Req())


def test_a_project_is_created_with_a_base_set(db):
    out = _create_project(name="Mit Basis", aspects=["text", "metadata"])
    assert out["aspects"] == ["metadata", "text"]


def test_a_project_created_without_one_reports_null(db):
    """`null` and `[]` are different answers — nobody chose, against chosen to be
    nothing — and the surface has to tell them apart to know whether to ask."""
    assert _create_project(name="Ohne Basis")["aspects"] is None


def test_changing_the_base_reports_how_many_files_it_touched(db):
    """The one gesture here that can put thousands of items into the backlog, so
    it says the size of what it started."""
    created = _create_project(name="P")
    out = _patch_project(created["id"], aspects=["text"])
    assert out["aspects"] == ["text"]
    assert out["files_resolved"] == 0          # an empty project


def test_leaving_the_base_out_leaves_it_alone(db):
    created = _create_project(name="P", aspects=["text"])
    out = _patch_project(created["id"], name="Neu")
    assert out["aspects"] == ["text"]
    assert "files_resolved" not in out


def test_sending_an_empty_base_clears_it(db):
    created = _create_project(name="P", aspects=["text"])
    assert _patch_project(created["id"], aspects=[])["aspects"] is None


def test_the_preview_needs_admin(db, spine):
    """The guard itself, unpatched — the routes above run with it neutralised."""
    from fastapi import HTTPException
    from backend.api.models import AspectPreviewRequest
    from backend.api.routes.pipelines import api_aspect_preview
    with pytest.raises(HTTPException) as caught:
        api_aspect_preview(spine, AspectPreviewRequest(aspects=[]), _Req())
    assert caught.value.status_code in (401, 403)


# --- annotating a node through the editor's save ------------------------------

def _save_graph(pipeline_id, nodes, edges):
    from backend.api.models import PipelineGraphRequest
    from backend.api.routes.pipelines import api_save_graph
    return _call(api_save_graph, pipeline_id,
                 PipelineGraphRequest(nodes=nodes, edges=edges), _Req())


def test_a_node_annotation_survives_the_editor_s_save(db, spine):
    """The inspector writes `aspects` on the node and the autosave sends the whole
    graph. The request model has to carry the field or the chip a person just
    clicked disappears on the next load — silently, because saving succeeded."""
    payload = _save_graph(spine, _NODES, _EDGES)
    by_id = {n["node_id"]: n for n in payload["nodes"]}
    assert by_id["publish"]["declared_aspects"] == ["text"]
    assert by_id["vlm"]["declared_aspects"] == ["vlm-text"]
    assert by_id["compose"]["declared_aspects"] is None


def test_the_channel_keyed_form_survives_too(db, spine):
    nodes = [dict(n) for n in _NODES]
    for n in nodes:
        if n["node_id"] == "publish":
            n["aspects"] = {"text": ["text"], "vector": ["semantic-search"]}
    payload = _save_graph(spine, nodes, _EDGES)
    by_id = {n["node_id"]: n for n in payload["nodes"]}
    assert by_id["publish"]["declared_aspects"] == {
        "text": ["text"], "vector": ["semantic-search"]}


def test_clearing_an_annotation_sends_the_node_back_to_inheriting(db, spine):
    """`null` and `[]` are not the same instruction, and the inspector sends
    `null` when the last chip is unticked: the node inherits again. `[]` would
    mean "serves no aspect", a step the scheduler can never pick."""
    nodes = [dict(n) for n in _NODES]
    for n in nodes:
        if n["node_id"] == "vlm":
            n["aspects"] = None
    payload = _save_graph(spine, nodes, _EDGES)
    by_id = {n["node_id"]: n for n in payload["nodes"]}
    assert by_id["vlm"]["declared_aspects"] is None
    # And with nothing capping it, it inherits the publish's aspect.
    assert by_id["vlm"]["gate"] == ["text"]


def test_the_payload_tells_the_gate_from_the_declaration(db, spine):
    """Two different facts, and the canvas needs both: a declaration is editable,
    a gate is what the graph concluded."""
    payload = _save_graph(spine, _NODES, _EDGES)
    by_id = {n["node_id"]: n for n in payload["nodes"]}
    # Declared nothing, inherited from the publish it feeds.
    assert by_id["compose"]["declared_aspects"] is None
    assert by_id["compose"]["gate"] == ["text"]
    # Nothing gates the divider: it feeds both the capped arm and the spine.
    assert set(by_id["divide"]["gate"]) == {"text", "vlm-text"}


def test_the_catalogue_travels_with_the_payload(db, spine):
    payload = _save_graph(spine, _NODES, _EDGES)
    assert payload["aspect_catalog"] == ["text", "vlm-text"]


# --- the project page: what a file ends up analysed for -------------------------

def _walk(nodes):
    for node in nodes:
        yield node
        yield from _walk(node.get("children") or [])


def test_the_project_payload_carries_the_catalogue_and_the_resolved_set(db, spine):
    """The project page draws one control, and it needs three different facts:
    what there is to choose from (the graph), what a row SAYS (editable), and
    what it ends up with (the conclusion). Drawing only the third would make an
    inherited aspect look like something a person could clear on that file, and
    clearing it there would appear to do nothing."""
    from backend.api.routes.projects import (FilePatch, ProjectIn,
                                             api_create_project,
                                             api_get_project, api_move_file)
    from mpa_corpus import tree

    # The catalogue is the ACTIVE graph's — this page has no run picker and no
    # pipeline in its address, so there is exactly one graph it can mean, and
    # `spine` is it.
    created = _call(api_create_project,
                    ProjectIn(name="Mit Basis", aspects=["text"]), _Req())
    conn = connect()
    try:
        folder = tree.add_folder(conn, created["id"], "Anlagen", None)
        file_id = tree.add_file(conn, created["id"], "A.pdf",
                                "application/pdf", "builtin", "A.pdf",
                                parent_id=folder)
        conn.commit()
    finally:
        conn.close()

    # The folder adds one on top of the base, and the file under it gets both
    # without anybody annotating the file.
    _call(api_move_file, folder, FilePatch(aspects=["vlm-text"]), _Req())

    body = _call(api_get_project, created["id"])
    assert body["aspect_catalog"] == ["text", "vlm-text"]
    nodes = {n["id"]: n for n in _walk(body["tree"])}
    assert nodes[folder]["aspects"] == ["vlm-text"]
    assert sorted(nodes[file_id]["aspects_resolved"]) == ["text", "vlm-text"]
    # And the file itself says nothing: both of its aspects are the conclusion.
    assert nodes[file_id]["aspects"] is None

    # A level says the same of its rows: the projects page reads one at a time.
    from backend.api.routes.projects import api_project_children
    [inside] = _call(api_project_children, created["id"], folder)["nodes"]
    assert sorted(inside["aspects_resolved"]) == ["text", "vlm-text"]
    [top] = _call(api_project_children, created["id"])["nodes"]
    assert top["aspects"] == ["vlm-text"]
    assert top["aspects_resolved"] == nodes[folder]["aspects_resolved"]


def test_the_catalogue_is_offered_before_any_project_is_open(db, spine):
    """The create dialog stands on the LISTING, and the base of a new project has
    to be offerable there — a project created without one analyses almost
    nothing and looks finished."""
    from backend.api.routes.projects import api_list_projects

    assert spine                                   # the one graph there is
    assert api_list_projects()["aspect_catalog"] == ["text", "vlm-text"]


def test_the_page_counts_the_files_with_no_text_at_all(db, spine):
    """The number that makes a bad annotation visible. A file nobody asked for
    text about is in no progress bar and no backlog — the run says done, every
    counter is right, and the report is simply not in the corpus. That is the
    accepted cost of letting a person choose, on condition they can SEE it."""
    from backend.api.routes.projects import (ProjectIn, api_create_project,
                                             api_get_project)
    from mpa_corpus import tree

    assert spine
    created = _call(api_create_project, ProjectIn(name="Ohne Text"), _Req())
    conn = connect()
    try:
        one = tree.add_file(conn, created["id"], "A.pdf", "application/pdf",
                            "builtin", "A.pdf")
        tree.add_file(conn, created["id"], "B.pdf", "application/pdf",
                      "builtin", "B.pdf")
        tree.add_folder(conn, created["id"], "Anlagen", None)
        conn.commit()
    finally:
        conn.close()
    # A folder is not a file and does not count.
    assert _call(api_get_project, created["id"])["unpublished"] == 2

    conn = connect()
    try:
        conn.execute(
            "INSERT INTO file_text (file_id, file_version, step_key, text,"
            " char_count) VALUES (?, 1, '', 'Zugversuch', 10)", (one,))
        conn.commit()
    finally:
        conn.close()
    assert _call(api_get_project, created["id"])["unpublished"] == 1

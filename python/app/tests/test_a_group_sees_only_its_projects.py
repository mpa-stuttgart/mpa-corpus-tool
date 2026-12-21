"""A group sees only its projects (2026-10-14).

The tool serves several departments from one corpus. A group holds projects;
its members read them, its admins change them, a share hands one project to
one more person or group, and the global admin sees everything. The rule is
only worth something if EVERY door keeps it — a search arm, a by-id route or
an agent tool that forgets is the whole corpus again. So this suite asks every
door the same question: does a member of group A see group B's report?

The world: group A holds "Alpha" (alpha.pdf, page text with "Zugfestigkeit
Alpha"), group B holds "Beta" (beta.pdf, "Zugfestigkeit Beta"). anna is a
member of A, bernd of B, carla an admin of A, dora in no group, root the
global admin.

Since 2026-10-15 a person reads in ONE group at a time, the global admin
too (`test_one_reads_in_one_group.py`): where root is asked here, root has
picked a group first. Since 2026-11-06 the global admin reads only in the
groups they are a member of, like everybody, so root is an admin of both.
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.data import access
from mpa_corpus import content, testing
from mpa_corpus import graph as pipelines

PDF = b"%PDF-1.4 a report"


@pytest.fixture()
def world(db, monkeypatch, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth
    from mpa_corpus import plugins as contract

    monkeypatch.setattr(contract, "declared_media_type",
                        lambda ext: "application/pdf"
                        if ext.lstrip(".").lower() == "pdf" else "")
    with TestClient(app) as client:
        root = sign_in(client, "root", admin=True)
        people = {"root": root["id"]}
        for name in ("anna", "bernd", "carla", "dora"):
            people[name] = auth.create_user(name, "lange-passphrase")["id"]
        groups = {}
        for name in ("A", "B"):
            res = client.post("/api/groups", json={"name": name})
            assert res.status_code == 200, res.text
            groups[name] = res.json()["id"]
        for who, group, role in (("anna", "A", "member"), ("bernd", "B", "member"),
                                 ("carla", "A", "admin"), ("root", "A", "admin"),
                                 ("root", "B", "admin")):
            res = client.put(f"/api/groups/{groups[group]}/members/{people[who]}",
                             json={"role": role})
            assert res.status_code == 200, res.text
        projects, files, pages = {}, {}, {}
        for name, group, word in (("Alpha", "A", "Alpha"), ("Beta", "B", "Beta")):
            res = client.post("/api/projects", json={"name": name,
                                                     "group_id": groups[group]})
            assert res.status_code == 200, res.text
            pid = res.json()["id"]
            up = client.put(f"/api/projects/{pid}/files/{name.lower()}.pdf",
                            content=PDF,
                            headers={"content-type": "application/pdf"})
            assert up.status_code == 200, up.text
            fid = up.json()["id"]
            conn = db.connect()
            page = testing.seed_part(conn, fid * 100 + 1, fid, 0, {"page_no": 1},
                                     f"Die Zugfestigkeit {word} betrug 480 MPa.")
            conn.execute("UPDATE files SET parts = 1, part_type = ? WHERE id = ?",
                         (content.PAGE, fid))
            # Published by the seeded pipeline's projection, which is what a
            # search reads (`shared.with_state`).
            conn.execute("UPDATE item_text SET step_key = ? WHERE item_id = ?",
                         (pipelines.active_projection_steps(conn)[0], page))
            conn.commit()
            conn.close()
            projects[name], files[name], pages[name] = pid, fid, page
        client.post("/api/auth/logout")
        client.cookies.clear()
        yield {"client": client, "people": people, "groups": groups,
               "projects": projects, "files": files, "pages": pages, "db": db}


def _as(world, name, group=None):
    """Signed in as `name`, reading in `group` (by its letter) if named."""
    client = world["client"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={
        "username": name, "password": "lange-passphrase"})
    assert res.status_code == 200, res.text
    if group is not None:
        res = client.put("/api/auth/group",
                         json={"group_id": world["groups"][group]})
        assert res.status_code == 200, res.text
    return client


def _found(hits) -> set[int]:
    return {int(h["file_id"]) for h in hits or ()}


# --- search, filters, lists ---------------------------------------------------

def test_the_keyword_search_finds_only_the_own_groups_report(world):
    client = _as(world, "anna")
    res = client.get("/api/search", params={"q": "Zugfestigkeit"})
    assert res.status_code == 200, res.text
    assert _found(res.json()["hits"]) == {world["files"]["Alpha"]}

    client = _as(world, "bernd")
    res = client.get("/api/search", params={"q": "Zugfestigkeit"})
    assert _found(res.json()["hits"]) == {world["files"]["Beta"]}


def test_a_name_search_and_the_document_list_keep_to_it_too(world):
    client = _as(world, "anna")
    by_name = client.get("/api/search", params={"q": "beta"}).json()
    assert world["files"]["Beta"] not in _found(by_name["hits"])
    listed = client.get("/api/search").json()
    assert _found(listed["hits"]) == {world["files"]["Alpha"]}
    assert listed["doc_total"] == 1


def test_the_filter_counts_count_only_what_one_sees(world):
    client = _as(world, "anna")
    assert client.get("/api/filters").json()["total_docs"] == 1
    client = _as(world, "root", "B")
    assert client.get("/api/filters").json()["total_docs"] == 1


def test_somebody_in_no_group_sees_nothing(world):
    client = _as(world, "dora")
    assert client.get("/api/search", params={"q": "Zugfestigkeit"}).json()["hits"] == []
    assert client.get("/api/projects").json()["projects"] == []
    assert client.get("/api/filters").json()["total_docs"] == 0


def test_the_global_admin_reads_in_one_group_too(world):
    for group, name in (("A", "Alpha"), ("B", "Beta")):
        client = _as(world, "root", group)
        res = client.get("/api/search", params={"q": "Zugfestigkeit"})
        assert _found(res.json()["hits"]) == {world["files"][name]}
        names = {p["name"] for p in client.get("/api/projects").json()["projects"]}
        assert names == {name}


def test_a_scan_keeps_to_it(world):
    """The regular-expression arm of the query language reads page text by a
    path of its own (`search.scan`)."""
    import json

    client = _as(world, "anna")
    value = "Zugfestigkeit (Alpha|Beta)"
    ast = {"version": 1, "diagnostics": [],
           "root": {"kind": "text", "mode": "regex", "value": value,
                    "span": [0, len(value) + 2]}}
    res = client.get("/api/search", params={"ast": json.dumps(ast)})
    assert res.status_code == 200, res.text
    assert _found(res.json()["hits"]) == {world["files"]["Alpha"]}


# --- the dense and the visual arm ---------------------------------------------

def _vectors(world, table, step):
    conn = world["db"].connect()
    for name, vec in (("Alpha", [1.0, 0.0]), ("Beta", [1.0, 0.0])):
        conn.execute(
            f"INSERT OR REPLACE INTO {table} (item_type, item_id, step_key,"
            f" model, dim, vector, embedded_at) VALUES (?,?,?, 'm', 2, ?,"
            f" '2026-10-14T00:00:00Z')",
            (content.PAGE, world["pages"][name], step,
             np.asarray(vec, dtype=np.float32).tobytes()))
    conn.commit()
    return conn


@pytest.mark.parametrize("arm", ["dense", "visual"])
def test_the_vector_arms_mask_what_one_may_not_see(world, monkeypatch, arm):
    """One matrix for everybody, masked per asker — never a matrix per
    person."""
    from backend.data import embeddings
    from backend.services import visual_embed

    query = lambda *a, **k: np.asarray([1.0, 0.0], dtype=np.float32)  # noqa: E731
    monkeypatch.setattr(embeddings, "embed_query", query)
    monkeypatch.setattr(visual_embed, "embed_query", query)
    embeddings._cache.clear()
    table = "item_vectors" if arm == "dense" else "item_visual_vectors"
    search = (embeddings.search_items_dense if arm == "dense"
              else embeddings.search_items_visual)
    conn = _vectors(world, table, "vec")
    try:
        def hits_for(user):
            token = access.view_as(access.Viewer(user))
            try:
                return _found(search(conn, "Zugfestigkeit", limit=10,
                                     step_key="vec", item_type=content.PAGE))
            finally:
                access.reset(token)

        anna = {"id": world["people"]["anna"], "isAdmin": False}
        root = {"id": world["people"]["root"], "isAdmin": True}
        assert access.set_current_group(conn, root, world["groups"]["B"])
        assert hits_for(anna) == {world["files"]["Alpha"]}
        assert hits_for(root) == {world["files"]["Beta"]}
        assert hits_for(None) == set()
    finally:
        conn.close()


# --- projects and files by id ---------------------------------------------------

def test_the_project_list_and_page_answer_only_for_the_own_group(world):
    client = _as(world, "anna")
    listed = client.get("/api/projects").json()
    assert {p["name"] for p in listed["projects"]} == {"Alpha"}
    alpha = listed["projects"][0]
    assert alpha["group"]["name"] == "A"
    assert alpha["permissions"] == {"level": "read", "write": False,
                                    "manage": False}
    assert client.get(f"/api/projects/{world['projects']['Alpha']}").status_code == 200
    assert client.get(f"/api/projects/{world['projects']['Beta']}").status_code == 404
    # The level-at-a-time door of the holdings list keeps the same rule.
    alpha_id, beta_id = world["projects"]["Alpha"], world["projects"]["Beta"]
    assert client.get(f"/api/projects/{alpha_id}/children").status_code == 200
    assert client.get(f"/api/projects/{beta_id}/children").status_code == 404


@pytest.mark.parametrize("route", [
    "/api/content/{fid}", "/api/files/{fid}/items",
    "/api/doc?file_id={fid}"])
def test_a_file_of_another_group_does_not_exist_by_id(world, route):
    client = _as(world, "anna")
    mine = client.get(route.format(fid=world["files"]["Alpha"]))
    assert mine.status_code == 200, mine.text
    theirs = client.get(route.format(fid=world["files"]["Beta"]))
    assert theirs.status_code == 404


def test_nor_by_name(world):
    client = _as(world, "anna")
    assert client.get("/api/doc", params={"file": "alpha.pdf"}).status_code == 200
    assert client.get("/api/doc", params={"file": "beta.pdf"}).status_code == 404


def test_an_item_of_another_group_has_no_picture_and_no_sentences(world):
    client = _as(world, "anna")
    page = world["pages"]["Beta"]
    media = client.get(f"/api/items/{content.PAGE}/{page}/media")
    assert media.status_code == 404
    evidence = client.post("/api/evidence", json={
        "item_type": content.PAGE, "item_id": page, "claim": "480 MPa"})
    assert evidence.status_code == 404
    own = client.post("/api/evidence", json={
        "item_type": content.PAGE, "item_id": world["pages"]["Alpha"],
        "claim": "480 MPa"})
    assert own.status_code == 200, own.text


# --- the agent's tools ------------------------------------------------------------

def _tool(world, user, name, args):
    from backend.services.agentgraph import sources, tools

    filters = {access.VISIBLE: access.carried_for(user)}
    text, _count, rows = tools.dispatch_readonly(sources.new(), [], name, args,
                                                 filters, "de", user=user)
    return text, rows


def test_the_agent_reads_as_its_person(world):
    """A tool runs on a worker thread, outside the request: what it may see
    travels in the turn's filters (`access.VISIBLE`)."""
    anna = {"id": world["people"]["anna"], "name": "anna"}
    text, rows = _tool(world, anna, "search", {"query": "Zugfestigkeit"})
    assert "Alpha" in text and "Beta" not in text
    text, _ = _tool(world, anna, "filter_reports", {})
    assert "alpha.pdf" in text and "beta.pdf" not in text
    text, _ = _tool(world, anna, "read_page", {"file": "beta.pdf", "page": 1})
    assert "480 MPa" not in text
    text, _ = _tool(world, anna, "read_page", {"file": "alpha.pdf", "page": 1})
    assert "480 MPa" in text
    text, _ = _tool(world, anna, "document_info", {"file": "beta.pdf"})
    assert "[Quelle" not in text

    _as(world, "root", "B")
    root = {"id": world["people"]["root"], "name": "root"}
    text, _ = _tool(world, root, "search", {"query": "Zugfestigkeit"})
    assert "Beta" in text and "Alpha" not in text


def test_a_picture_label_is_not_read_by_id_alone(world):
    from backend.services.agentgraph import tools
    from backend.data.search import shared

    anna = {"id": world["people"]["anna"]}
    conn = world["db"].connect()
    token = tools._SEEN.set({shared.CHAT_FILES: (),
                             access.VISIBLE: access.carried_for(anna)})
    try:
        meta = tools._picture_meta(conn, world["files"]["Beta"])
        assert meta["filename"] == ""
        assert tools._picture_meta(conn, world["files"]["Alpha"])["filename"] \
            == "alpha.pdf"
    finally:
        tools._SEEN.reset(token)
        conn.close()


def test_a_turn_cannot_be_told_what_it_sees(world):
    """`VISIBLE` is the server's; a client's filters lose it at the door."""
    from backend.services.agentgraph import engine

    anna = {"id": world["people"]["anna"], "username": "anna"}
    out = engine._with_own({access.VISIBLE: "*", "doc_type": "Bericht"}, [], anna)
    assert out[access.VISIBLE] == [world["projects"]["Alpha"]]
    assert out["doc_type"] == "Bericht"


# --- shares ---------------------------------------------------------------------

def _share(world, project, **body):
    client = _as(world, "root")
    res = client.post(f"/api/projects/{world['projects'][project]}/shares",
                      json=body)
    assert res.status_code == 200, res.text
    return res.json()["shares"]


def test_a_share_to_a_group_shows_in_that_group(world):
    _share(world, "Beta", group_id=world["groups"]["A"], role="read")
    client = _as(world, "anna")
    res = client.get("/api/search", params={"q": "Zugfestigkeit"})
    assert _found(res.json()["hits"]) == set(world["files"].values())
    beta = next(p for p in client.get("/api/projects").json()["projects"]
                if p["name"] == "Beta")
    assert beta["permissions"]["level"] == "read"
    assert client.get(f"/api/content/{world['files']['Beta']}").status_code == 200
    # Read is read.
    up = client.put(f"/api/projects/{world['projects']['Beta']}/files/x.pdf",
                    content=PDF, headers={"content-type": "application/pdf"})
    assert up.status_code == 403
    # And dora, in no group, still sees nothing.
    client = _as(world, "dora")
    assert client.get("/api/projects").json()["projects"] == []


def test_a_share_to_a_person_shows_in_the_projects_own_group(world):
    """Not in anna's group: a personal share does not mix B into A. anna is
    a guest in B and reads it there, and only it (2026-10-15)."""
    _share(world, "Beta", user_id=world["people"]["anna"], role="read")
    client = _as(world, "anna")
    res = client.get("/api/search", params={"q": "Zugfestigkeit"})
    assert _found(res.json()["hits"]) == {world["files"]["Alpha"]}
    beta = client.get(f"/api/projects/{world['projects']['Beta']}")
    assert beta.status_code == 409
    assert beta.json()["detail"]["group_id"] == world["groups"]["B"]

    client = _as(world, "anna", "B")
    res = client.get("/api/search", params={"q": "Zugfestigkeit"})
    assert _found(res.json()["hits"]) == {world["files"]["Beta"]}
    assert {p["name"] for p in client.get("/api/projects").json()["projects"]} \
        == {"Beta"}
    assert client.get(f"/api/content/{world['files']['Beta']}").status_code == 200
    up = client.put(f"/api/projects/{world['projects']['Beta']}/files/x.pdf",
                    content=PDF, headers={"content-type": "application/pdf"})
    assert up.status_code == 403


def test_a_write_share_uploads_but_does_not_delete_or_share_the_project(world):
    _share(world, "Beta", user_id=world["people"]["anna"], role="write")
    client = _as(world, "anna")
    pid = world["projects"]["Beta"]
    up = client.put(f"/api/projects/{pid}/files/neu.pdf", content=PDF,
                    headers={"content-type": "application/pdf"})
    assert up.status_code == 200, up.text
    assert client.patch(f"/api/files/{up.json()['id']}",
                        json={"name": "umbenannt.pdf"}).status_code == 200
    assert client.delete(f"/api/files/{up.json()['id']}").status_code == 200
    assert client.delete(f"/api/projects/{pid}").status_code == 403
    assert client.post(f"/api/projects/{pid}/shares", json={
        "user_id": world["people"]["dora"], "role": "read"}).status_code == 403
    assert client.patch(f"/api/projects/{pid}",
                        json={"name": "Gamma"}).status_code == 403


def test_a_revoked_share_takes_the_project_away_again(world):
    shares = _share(world, "Beta", user_id=world["people"]["anna"], role="read")
    client = _as(world, "root")
    pid = world["projects"]["Beta"]
    res = client.delete(f"/api/projects/{pid}/shares/{shares[0]['id']}")
    assert res.status_code == 200 and res.json()["shares"] == []
    client = _as(world, "anna")
    assert client.get(f"/api/projects/{pid}").status_code == 404


# --- who may change what -------------------------------------------------------------

def test_a_member_reads_and_changes_nothing(world):
    client = _as(world, "anna")
    pid, fid = world["projects"]["Alpha"], world["files"]["Alpha"]
    assert client.put(f"/api/projects/{pid}/files/x.pdf", content=PDF,
                      headers={"content-type": "application/pdf"}).status_code == 403
    assert client.post(f"/api/projects/{pid}/folders",
                       json={"name": "Neu"}).status_code == 403
    assert client.patch(f"/api/files/{fid}", json={"name": "y.pdf"}).status_code == 403
    assert client.delete(f"/api/files/{fid}").status_code == 403
    assert client.delete(f"/api/projects/{pid}").status_code == 403
    assert client.post("/api/projects", json={
        "name": "Eigenes", "group_id": world["groups"]["A"]}).status_code == 403
    assert client.get(f"/api/projects/{pid}/shares").status_code == 403


def test_a_group_admin_changes_the_own_group_and_nothing_else(world):
    client = _as(world, "carla")
    pid = world["projects"]["Alpha"]
    made = client.post("/api/projects", json={"name": "Neu A",
                                              "group_id": world["groups"]["A"]})
    assert made.status_code == 200, made.text
    assert made.json()["group"]["name"] == "A"
    assert made.json()["permissions"]["manage"] is True
    assert client.patch(f"/api/projects/{pid}",
                        json={"name": "Alpha 2"}).status_code == 200
    up = client.put(f"/api/projects/{pid}/files/zwei.pdf", content=PDF,
                    headers={"content-type": "application/pdf"})
    assert up.status_code == 200, up.text
    assert client.post(f"/api/projects/{pid}/shares", json={
        "user_id": world["people"]["dora"], "role": "read"}).status_code == 200
    # Members of the own group, not of another.
    assert client.put(f"/api/groups/{world['groups']['A']}/members/"
                      f"{world['people']['dora']}",
                      json={"role": "member"}).status_code == 200
    assert client.put(f"/api/groups/{world['groups']['B']}/members/"
                      f"{world['people']['dora']}",
                      json={"role": "member"}).status_code == 404
    # Not B's project, not into B, not a new group.
    assert client.post("/api/projects", json={
        "name": "Neu B", "group_id": world["groups"]["B"]}).status_code == 404
    beta = world["projects"]["Beta"]
    assert client.delete(f"/api/projects/{beta}").status_code == 404
    assert client.patch(f"/api/projects/{pid}", json={
        "group_id": world["groups"]["B"]}).status_code == 403
    assert client.post("/api/groups", json={"name": "C"}).status_code == 403
    assert client.delete(f"/api/projects/{made.json()['id']}").status_code == 200


def test_a_group_admin_sees_the_people_a_member_does_not(world):
    assert _as(world, "carla").get("/api/people").status_code == 200
    assert _as(world, "anna").get("/api/people").status_code == 403


def test_a_group_admin_shares_with_a_group_they_are_not_in(world):
    """The share picker lists every group by name (`/api/groups/names`), so
    carla, admin of A, hands Alpha to B; anna, a member of A, still cannot."""
    client = _as(world, "carla")
    names = client.get("/api/groups/names")
    assert names.status_code == 200, names.text
    listed = names.json()["groups"]
    assert {g["name"] for g in listed} >= {"A", "B"}
    # Names and ids, nothing about who is in a group or what it holds.
    assert all(set(g) == {"id", "name"} for g in listed)
    # Her own list stays her groups.
    assert {g["name"] for g in client.get("/api/groups").json()["groups"]} == {"A"}
    pid = world["projects"]["Alpha"]
    res = client.post(f"/api/projects/{pid}/shares", json={
        "group_id": world["groups"]["B"], "role": "read"})
    assert res.status_code == 200, res.text
    assert [s["group"]["name"] for s in res.json()["shares"]] == ["B"]
    bernd = _as(world, "bernd")
    assert bernd.get(f"/api/projects/{pid}").status_code == 200

    client = _as(world, "anna")
    assert client.get("/api/groups/names").status_code == 200
    assert client.post(f"/api/projects/{pid}/shares", json={
        "group_id": world["groups"]["B"], "role": "write"}).status_code == 403


def _zipped(res) -> list[str]:
    import io
    import zipfile

    assert res.status_code == 200, res.text
    return sorted(zipfile.ZipFile(io.BytesIO(res.content)).namelist())


@pytest.mark.parametrize("via", ["member", "read share", "write share"])
def test_whoever_reads_a_project_downloads_it_as_a_zip(world, via):
    """The archive is every reader's: a member, a read share, a write share
    (2026-10-15) — and it holds the project's own files only."""
    client = _as(world, "root")
    folder = client.post(f"/api/projects/{world['projects']['Beta']}/folders",
                         json={"name": "Anhang"})
    assert folder.status_code == 200, folder.text
    up = client.put(f"/api/projects/{world['projects']['Beta']}/files/"
                    "Anhang/b2.pdf", content=PDF,
                    headers={"content-type": "application/pdf"})
    assert up.status_code == 200, up.text
    if via == "member":
        who, project = "bernd", "Beta"
    else:
        _share(world, "Beta", user_id=world["people"]["anna"],
               role="read" if via == "read share" else "write")
        who, project = "anna", "Beta"
    client = _as(world, who)
    pid = world["projects"][project]
    assert _zipped(client.get(f"/api/projects/{pid}/archive")) == \
        ["Anhang/b2.pdf", "beta.pdf"]
    assert _zipped(client.get(f"/api/projects/{pid}/archive",
                              params={"folder": folder.json()["id"]})) == \
        ["b2.pdf"]


def test_the_zip_reaches_no_other_project(world):
    client = _as(world, "root")
    folder = client.post(f"/api/projects/{world['projects']['Beta']}/folders",
                         json={"name": "Geheim"}).json()["id"]
    client = _as(world, "anna")
    alpha, beta = world["projects"]["Alpha"], world["projects"]["Beta"]
    assert _zipped(client.get(f"/api/projects/{alpha}/archive")) == ["alpha.pdf"]
    # Not the other group's project, not its folder through the own one.
    assert client.get(f"/api/projects/{beta}/archive").status_code == 404
    assert client.get(f"/api/projects/{alpha}/archive",
                      params={"folder": folder}).status_code == 404
    # A file is no folder.
    assert client.get(f"/api/projects/{alpha}/archive", params={
        "folder": world["files"]["Alpha"]}).status_code == 404
    # Nobody in no group takes anything.
    assert _as(world, "dora").get(
        f"/api/projects/{alpha}/archive").status_code == 404


def test_a_group_admin_sees_what_a_scope_would_run(world):
    """The "what runs" card and the "what it would stop" question are the
    scope picker's, and the scope is the project's admins' (2026-10-15):
    asked through the project or, while making one, through its group —
    the graph alone, and nothing of another project."""
    client = _as(world, "root")
    pipeline = client.get("/api/projects").json()["aspect_pipeline_id"]
    assert pipeline is not None
    want = {"aspects": ["minimal"]}
    machine = client.post(
        f"/api/admin/pipelines/{pipeline}/aspect-preview", json=want)
    assert machine.status_code == 200, machine.text
    assert machine.json()["nodes"]

    client = _as(world, "carla")
    alpha, beta = world["projects"]["Alpha"], world["projects"]["Beta"]
    runs = client.post(f"/api/projects/{alpha}/aspects/runs", json=want)
    assert runs.status_code == 200, runs.text
    assert runs.json() == machine.json()
    made = client.post(f"/api/groups/{world['groups']['A']}/aspects/runs",
                       json=want)
    assert made.status_code == 200 and made.json() == machine.json()
    stops = client.post(f"/api/projects/{alpha}/aspects/preview",
                        json={"aspects": []})
    assert stops.status_code == 200, stops.text
    assert stops.json()["documents"] <= 1
    # Not through another group's project, file or group, and not the
    # machine's own route.
    assert client.post(f"/api/projects/{beta}/aspects/runs",
                       json=want).status_code == 404
    assert client.post(f"/api/projects/{beta}/aspects/preview",
                       json={"aspects": []}).status_code == 404
    assert client.post(f"/api/projects/{alpha}/aspects/preview", json={
        "aspects": [], "file_id": world["files"]["Beta"]}).status_code == 400
    assert client.post(f"/api/groups/{world['groups']['B']}/aspects/runs",
                       json=want).status_code == 404
    # The standard pipeline is not carla's: it is the installation's, the
    # global admin's alone (2026-11-13), and does not exist for her.
    assert client.post(f"/api/admin/pipelines/{pipeline}/aspect-preview",
                       json=want).status_code == 404

    # A member reads the scope and does not choose it.
    client = _as(world, "anna")
    assert client.post(f"/api/projects/{alpha}/aspects/runs",
                       json=want).status_code == 403
    assert client.post(f"/api/projects/{alpha}/aspects/preview",
                       json={"aspects": []}).status_code == 403
    assert client.post(f"/api/groups/{world['groups']['A']}/aspects/runs",
                       json=want).status_code == 403


def test_the_global_admin_deletes_a_group_into_the_group_they_name(world):
    """Its projects move where the request says (`move_to`); without that a
    group that holds projects is refused. Every group can go — the first one
    too: there is no default group (2026-11-13)."""
    client = _as(world, "root")
    gid, target = world["groups"]["B"], world["groups"]["A"]
    assert client.delete(f"/api/groups/{gid}").status_code == 409
    assert client.delete(f"/api/groups/{gid}",
                         params={"move_to": gid}).status_code == 400
    assert client.delete(f"/api/groups/{gid}",
                         params={"move_to": 999999}).status_code == 404
    done = client.delete(f"/api/groups/{gid}", params={"move_to": target})
    assert done.status_code == 200
    assert done.json()["moved_projects"] == 1 and done.json()["moved_to"] == target
    # Administered, not read in (2026-11-06): the group's page lists it.
    held = client.get(f"/api/groups/{target}").json()["projects"]
    assert world["projects"]["Beta"] in {p["id"] for p in held}
    groups = client.get("/api/groups").json()["groups"]
    assert all("is_default" not in g for g in groups)
    first = next(g for g in groups if g["name"] == "Allgemein")
    assert client.delete(f"/api/groups/{first['id']}",
                         params={"move_to": target}).status_code == 200


# --- the gate --------------------------------------------------------------------

def test_nobody_signed_in_reads_nothing(world):
    client = world["client"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    for path in ("/api/search?q=Zugfestigkeit", "/api/filters", "/api/projects",
                 f"/api/projects/{world['projects']['Alpha']}",
                 f"/api/content/{world['files']['Alpha']}",
                 f"/api/doc?file_id={world['files']['Alpha']}",
                 f"/api/files/{world['files']['Alpha']}/items",
                 "/api/configs", "/api/groups", "/api/groups/names",
                 "/api/models",
                 "/api/plugins"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/evidence", json={
        "item_type": content.PAGE, "item_id": world["pages"]["Alpha"],
        "claim": "x"}).status_code == 401
    assert client.get("/api/health").status_code == 200


def test_a_file_says_whether_one_administers_its_project(world):
    """The reader offers the way into the project page to whoever runs that
    page for the project: the admins of its group and the global admin. A
    member reads the same file and is not offered a page that is not theirs."""
    fid = world["files"]["Alpha"]
    assert _as(world, "carla").get("/api/doc", params={"file_id": fid}) \
        .json()["can_manage"] is True
    assert _as(world, "root", "A").get("/api/doc", params={"file_id": fid}) \
        .json()["can_manage"] is True
    assert _as(world, "anna").get("/api/doc", params={"file_id": fid}) \
        .json()["can_manage"] is False

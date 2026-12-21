"""A project's tree opens a level at a time (2026-10-30).

The holdings list opens a project to read what it holds, and a mirrored
directory holds thousands of files: reading the whole tree with every file's
resolved aspects before drawing the first row read as a hang. The list asks
`GET /api/projects/{id}/children` for the level it draws, and a folder when it
opens; a folder says how many entries it holds.

And a file says where it sits: `/api/doc` names its project and the folders
above it, which is what a source list shows and what the reader's "reveal in
file tree" opens.

The projects page reads the same way (2026-11-02): it asks for the project
without its tree (`?tree=0`) and for the folders above a file it was sent to
(`/ancestors`).
"""
from __future__ import annotations

import pytest

PDF = b"%PDF-1.4 a report"


@pytest.fixture()
def world(db, monkeypatch, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from mpa_corpus import plugins as contract

    monkeypatch.setattr(contract, "declared_media_type",
                        lambda ext: "application/pdf"
                        if ext.lstrip(".").lower() == "pdf" else "")
    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        ids = {}
        for name in ("Alpha", "Beta"):
            res = client.post("/api/projects", json={"name": name})
            assert res.status_code == 200, res.text
            ids[name] = res.json()["id"]
        files = {}
        for path in ("bericht.pdf", "anlagen/messungen/zug.pdf",
                     "anlagen/foto.pdf"):
            res = client.put(f"/api/projects/{ids['Alpha']}/files/{path}",
                             content=PDF,
                             headers={"content-type": "application/pdf"})
            assert res.status_code == 200, res.text
            files[path] = res.json()["id"]
        res = client.put(f"/api/projects/{ids['Beta']}/files/x/y.pdf",
                         content=PDF, headers={"content-type": "application/pdf"})
        assert res.status_code == 200, res.text
        yield {"client": client, "projects": ids, "files": files}


def _level(client, project_id, parent_id=None):
    params = {} if parent_id is None else {"parent_id": parent_id}
    res = client.get(f"/api/projects/{project_id}/children", params=params)
    assert res.status_code == 200, res.text
    return {n["name"]: n for n in res.json()["nodes"]}


def test_the_root_comes_without_what_its_folders_hold(world):
    root = _level(world["client"], world["projects"]["Alpha"])
    assert set(root) == {"anlagen", "bericht.pdf"}
    folder = root["anlagen"]
    assert folder["is_folder"] and "children" not in folder
    # Two entries: the folder `messungen` and the file `foto.pdf`.
    assert folder["child_count"] == 2
    assert "child_count" not in root["bericht.pdf"]


def test_a_folder_is_read_when_it_opens(world):
    client, pid = world["client"], world["projects"]["Alpha"]
    anlagen = _level(client, pid)["anlagen"]
    inside = _level(client, pid, anlagen["id"])
    assert set(inside) == {"messungen", "foto.pdf"}
    deeper = _level(client, pid, inside["messungen"]["id"])
    assert set(deeper) == {"zug.pdf"}
    assert deeper["zug.pdf"]["id"] == world["files"]["anlagen/messungen/zug.pdf"]


def test_a_folder_of_another_project_is_not_a_level_of_this_one(world):
    client = world["client"]
    beta = world["projects"]["Beta"]
    x = _level(client, beta)["x"]
    res = client.get(f"/api/projects/{world['projects']['Alpha']}/children",
                     params={"parent_id": x["id"]})
    assert res.status_code == 404
    # A file is no level either.
    res = client.get(f"/api/projects/{beta}/children",
                     params={"parent_id": _level(client, beta, x["id"])["y.pdf"]["id"]})
    assert res.status_code == 404


def test_a_file_says_its_project_and_the_folders_above_it(world):
    client, pid = world["client"], world["projects"]["Alpha"]
    fid = world["files"]["anlagen/messungen/zug.pdf"]
    info = client.get("/api/doc", params={"file_id": fid}).json()
    assert info["project_id"] == pid
    assert info["project_name"] == "Alpha"
    anlagen = _level(client, pid)["anlagen"]["id"]
    messungen = _level(client, pid, anlagen)["messungen"]["id"]
    assert info["ancestors"] == [anlagen, messungen]

    top = client.get("/api/doc",
                     params={"file_id": world["files"]["bericht.pdf"]}).json()
    assert top["ancestors"] == []


def test_the_projects_page_asks_for_the_project_without_its_tree(world):
    client, pid = world["client"], world["projects"]["Alpha"]
    bare = client.get(f"/api/projects/{pid}", params={"tree": 0})
    assert bare.status_code == 200, bare.text
    assert "tree" not in bare.json()
    assert bare.json()["project"]["id"] == pid
    # Whoever wants all of it still gets all of it.
    assert {n["name"] for n in client.get(f"/api/projects/{pid}").json()["tree"]} \
        == {"anlagen", "bericht.pdf"}


def test_the_way_down_to_a_file_is_read_before_it_is_shown(world):
    client, pid = world["client"], world["projects"]["Alpha"]
    fid = world["files"]["anlagen/messungen/zug.pdf"]
    res = client.get(f"/api/projects/{pid}/ancestors", params={"file_id": fid})
    assert res.status_code == 200, res.text
    anlagen = _level(client, pid)["anlagen"]["id"]
    messungen = _level(client, pid, anlagen)["messungen"]["id"]
    assert res.json()["ancestors"] == [anlagen, messungen]
    # A file of another project is not on a way down in this one.
    other = client.get(f"/api/projects/{world['projects']['Beta']}/ancestors",
                       params={"file_id": fid})
    assert other.status_code == 404

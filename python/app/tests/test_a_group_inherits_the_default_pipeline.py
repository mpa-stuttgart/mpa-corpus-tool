"""A group analyses with the default pipeline until it makes its own
(2026-10-25).

"this is the default pipeline so that new groups do not need to define their
own pipeline". A new group has no pipeline: its projects are computed and read
in the default domain, with the default pipeline's adopted run, and an edit to
the default pipeline reaches it. Its admins make their own in the editor
(a copy, started and adopted, sharing every result), and can go back. The
dataset a group reads is chosen there too, with the star, like any other.

The world: group C (carla admin) holds "Gamma" with gamma.pdf; root is the
global admin.
"""
from __future__ import annotations

import pytest

from backend.data import access
from mpa_corpus import domains
from mpa_corpus import graph as pipelines
from mpa_corpus import runs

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
        sign_in(client, "root", admin=True)
        carla = auth.create_user("carla", "lange-passphrase")["id"]
        group = client.post("/api/groups", json={"name": "C"}).json()["id"]
        assert client.put(f"/api/groups/{group}/members/{carla}",
                          json={"role": "admin"}).status_code == 200
        pid = client.post("/api/projects", json={
            "name": "Gamma", "group_id": group}).json()["id"]
        up = client.put(f"/api/projects/{pid}/files/gamma.pdf", content=PDF,
                        headers={"content-type": "application/pdf"})
        assert up.status_code == 200, up.text
        yield {"client": client, "group": group, "file": up.json()["id"],
               "db": db}


def _as(world, name):
    client = world["client"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    password = "lange-passphrase" if name == "carla" else None
    if password is None:
        return client
    res = client.post("/api/auth/login", json={"username": name,
                                               "password": password})
    assert res.status_code == 200, res.text
    return client


def _default_analyses(conn, file_id: int) -> bool:
    clause, params = domains.analysed_sql(pipelines.active_pipeline(conn), "u")
    return conn.execute(f"SELECT 1 FROM files u WHERE u.id = ?{clause}",
                        (file_id, *params)).fetchone() is not None


def test_a_new_group_has_no_pipeline_and_reads_the_default(world):
    conn = world["db"].connect()
    try:
        assert access.inherits(conn, world["group"])
        assert access.domain_of_group(conn, world["group"]) is None
        assert access.own_domain_of_group(conn, world["group"]) == world["group"]
        assert conn.execute("SELECT COUNT(*) FROM pipelines WHERE domain = ?",
                            (world["group"],)).fetchone()[0] == 0
        # Its file is the default pipeline's to compute and to write live.
        assert _default_analyses(conn, world["file"])
        assert domains.owns_file(conn, pipelines.active_pipeline(conn),
                                 world["file"])
    finally:
        conn.close()


def test_its_editor_is_empty_and_says_why(world):
    carla = _as(world, "carla")
    res = carla.get("/api/admin/pipelines")
    assert res.status_code == 200, res.text
    assert res.json()["pipelines"] == [] and res.json()["inherits"] is True
    # The default pipeline is not its admins' to edit.
    assert carla.get("/api/admin/pipelines?scope=default").status_code == 403


def test_the_global_admin_opens_the_default_pipeline_from_anywhere(world):
    root = world["client"]
    me = root.get("/api/auth/me").json()
    # Reading in a group is a member's (2026-11-06); the admin joins it.
    assert root.put(f"/api/groups/{world['group']}/members/{me['id']}",
                    json={"role": "admin"}).status_code == 200
    assert root.put("/api/auth/group", json={"group_id": world["group"]}
                    ).status_code == 200
    listed = root.get("/api/admin/pipelines?scope=default").json()
    assert listed["pipelines"] and listed["inherits"] is False
    assert all(p["domain"] is None for p in listed["pipelines"])
    assert root.get("/api/admin/pipelines").json()["pipelines"] == []


def test_it_reads_the_default_dataset_and_cannot_choose_one(world):
    carla = _as(world, "carla")
    conn = world["db"].connect()
    try:
        used = runs.used(conn, None)
        assert runs.used(conn, access.domain_of_group(conn, world["group"]))["id"] \
            == used["id"]
    finally:
        conn.close()
    # The star on the default pipeline's run is the global admin's.
    assert carla.post(f"/api/admin/runs/{used['id']}/activate").status_code in (403, 404)


def test_making_its_own_moves_it_out_of_the_default(world):
    carla = _as(world, "carla")
    made = carla.post(f"/api/groups/{world['group']}/pipeline")
    assert made.status_code == 200, made.text
    state = made.json()
    assert state["inherits"] is False and len(state["pipelines"]) == 1
    assert state["dataset"]["pipeline_id"] == state["pipelines"][0]["id"]
    conn = world["db"].connect()
    try:
        assert access.domain_of_group(conn, world["group"]) == world["group"]
        assert not _default_analyses(conn, world["file"])
    finally:
        conn.close()
    assert carla.post(f"/api/groups/{world['group']}/pipeline").status_code == 409

    # Its dataset is chosen with the editor's star, like any other.
    again = carla.post(f"/api/admin/runs/{state['dataset']['id']}/activate")
    assert again.status_code == 200, again.text

    # And back.
    back = carla.delete(f"/api/groups/{world['group']}/pipeline")
    assert back.status_code == 200 and back.json()["inherits"] is True
    conn = world["db"].connect()
    try:
        assert _default_analyses(conn, world["file"])
    finally:
        conn.close()


def test_its_prompts_stay_its_own_while_it_inherits(world):
    from backend.services.agentgraph import research_prompts
    conn = world["db"].connect()
    try:
        assert research_prompts.setting_key(conn, world["group"]) \
            == f"{research_prompts.SETTING}@{world['group']}"
    finally:
        conn.close()


def test_its_admin_cannot_rewrite_the_default_levels(world):
    carla = _as(world, "carla")
    assert carla.put("/api/admin/aspect-levels",
                     json={"levels": None}).status_code == 403

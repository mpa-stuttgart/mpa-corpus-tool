"""A group's admins name their group (2026-12-14).

What a group is called and how it describes itself is the group's business:
its admins rename it and change its description on the tab Settings of the
group page, as the global admin always could. A member does not, somebody
outside the group does not even find it, and making or deleting a group
stays the global admin's.

The world: groups A (carla admin, mia member) and B, root the global admin,
otto in no group.
"""
from __future__ import annotations

import pytest

PASSWORD = "lange-passphrase"


@pytest.fixture()
def world(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth

    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        people = {n: auth.create_user(n, PASSWORD)["id"]
                  for n in ("carla", "mia", "otto")}
        a = client.post("/api/groups", json={"name": "A"}).json()["id"]
        b = client.post("/api/groups", json={"name": "B"}).json()["id"]
        for who, role in (("carla", "admin"), ("mia", "member")):
            assert client.put(f"/api/groups/{a}/members/{people[who]}",
                              json={"role": role}).status_code == 200
        yield {"client": client, "a": a, "b": b}


def _as(client, name):
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    assert res.status_code == 200, res.text


def test_a_group_admin_renames_and_describes_the_group(world):
    client, a = world["client"], world["a"]
    _as(client, "carla")
    res = client.patch(f"/api/groups/{a}",
                       json={"name": "Holzbau", "description": "Prüfberichte"})
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "Holzbau"
    assert res.json()["description"] == "Prüfberichte"
    # The page reads the new name where it reads the group's name.
    names = {g["name"] for g in client.get("/api/auth/me").json()["groups"]}
    assert "Holzbau" in names


def test_a_name_another_group_has_is_refused(world):
    client, a = world["client"], world["a"]
    _as(client, "carla")
    assert client.patch(f"/api/groups/{a}", json={"name": "B"}).status_code == 409
    assert client.patch(f"/api/groups/{a}", json={"name": "  "}).status_code == 400


def test_a_member_or_an_outsider_does_not(world):
    client, a, b = world["client"], world["a"], world["b"]
    _as(client, "mia")
    assert client.patch(f"/api/groups/{a}", json={"name": "X"}).status_code == 403
    _as(client, "carla")
    # A group one is not in does not exist for one.
    assert client.patch(f"/api/groups/{b}", json={"name": "X"}).status_code == 404
    _as(client, "otto")
    assert client.patch(f"/api/groups/{a}", json={"name": "X"}).status_code == 404


def test_making_and_deleting_a_group_stay_the_global_admins(world):
    client, a = world["client"], world["a"]
    _as(client, "carla")
    assert client.post("/api/groups", json={"name": "C"}).status_code == 403
    assert client.delete(f"/api/groups/{a}").status_code == 403

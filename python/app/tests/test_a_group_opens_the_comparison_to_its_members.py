"""A group opens the direct comparison to its members (2026-12-14).

The direct comparison sets data states side by side, and a group's data
states are its own (`/api/configs` lists those of the group one reads in), so
comparing them is a group's business: its admins always may, its members
once the admins opened it to them, a guest and somebody in no group never.
The global admin keeps it everywhere. The question catalogues and the
methods report stay the global admin's.

The world: group A (carla admin, mia member), root the global admin, and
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
        group = client.post("/api/groups", json={"name": "A"}).json()["id"]
        for who, role in (("carla", "admin"), ("mia", "member")):
            assert client.put(f"/api/groups/{group}/members/{people[who]}",
                              json={"role": role}).status_code == 200
        yield {"client": client, "group": group}


def _as(client, name):
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return res.json()["user"]


def _compares(client) -> bool:
    """Whether the comparison answers: what `me` says and what the door does
    have to agree."""
    says = client.get("/api/auth/me").json()["canCompare"]
    answers = client.get("/api/comparisons").status_code
    assert answers in (200, 403), answers
    assert says == (answers == 200)
    return says


def test_a_member_compares_once_the_admins_open_it(world):
    client, group = world["client"], world["group"]
    _as(client, "mia")
    assert _compares(client) is False
    _as(client, "carla")
    assert _compares(client) is True
    assert client.get(f"/api/groups/{group}/comparison").json() == {"members": False}
    res = client.put(f"/api/groups/{group}/comparison", json={"members": True})
    assert res.status_code == 200 and res.json() == {"members": True}
    _as(client, "mia")
    assert _compares(client) is True
    # Closed again, the door closes with it.
    _as(client, "carla")
    client.put(f"/api/groups/{group}/comparison", json={"members": False})
    _as(client, "mia")
    assert _compares(client) is False


def test_only_who_manages_the_group_opens_it(world):
    client, group = world["client"], world["group"]
    _as(client, "mia")
    assert client.put(f"/api/groups/{group}/comparison",
                      json={"members": True}).status_code == 403
    _as(client, "otto")
    assert client.get(f"/api/groups/{group}/comparison").status_code == 404


def test_the_global_admin_compares_and_nobody_outside_a_group_does(world):
    client, group = world["client"], world["group"]
    _as(client, "root")
    assert _compares(client) is True
    client.put(f"/api/groups/{group}/comparison", json={"members": True})
    _as(client, "otto")
    assert _compares(client) is False


def test_reading_as_if_is_the_comparison_s(world):
    """`as_if` limits a data state to some levels — a comparison column's
    third axis, refused before any model is asked."""
    client = world["client"]
    _as(client, "mia")
    res = client.post("/api/agent", json={
        "question": "Zugfestigkeit?", "model": "qwen3:32b",
        "as_if": {"aspects": ["minimal"]}, "stream": True})
    assert res.status_code == 403

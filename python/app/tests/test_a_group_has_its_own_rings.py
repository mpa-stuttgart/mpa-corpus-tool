"""A group has its own search rings (2026-11-30).

The rings act at query time, so they are a group setting like the levels and
the research prompts: a group's ring changes its search and no other
group's, a group without rings of its own reads the installation's, and the
installation without its own reads the shipped ones. Edited by the group's
admins (the installation's by the global admin); nothing is recomputed.

The world: groups A (carla admin) and B (bernd admin), root the global admin.
"""
from __future__ import annotations

import pytest

from backend.data import access, connect
from backend.data.search import rings as R
from backend.data.search.adapters import sqlite as adapter

RING = {"kind": "synonym", "members": ["quarzsand", "silicasand"]}


@pytest.fixture()
def world(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth

    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        people = {n: auth.create_user(n, "lange-passphrase")["id"]
                  for n in ("bernd", "carla")}
        groups = {}
        for name in ("A", "B"):
            groups[name] = client.post("/api/groups", json={"name": name}).json()["id"]
        for who, group in (("carla", "A"), ("bernd", "B")):
            assert client.put(f"/api/groups/{groups[group]}/members/{people[who]}",
                              json={"role": "admin"}).status_code == 200
        yield {"client": client, "groups": groups}


def _as(client, name):
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.post("/api/auth/login", json={
        "username": name, "password": "lange-passphrase"}).status_code == 200
    return client


def _expands(group: int | None, term: str) -> set[str]:
    """What the search of `group` adds to `term`, by the path the ladder takes."""
    conn = connect()
    try:
        filters = {} if group is None else {access.GROUP: group}
        rings = R.compiled(conn, R.group_of(filters))
        _, synonyms, materials, _, _ = adapter.variant_groups(conn, term, rings=rings)
    finally:
        conn.close()
    return {s.split(" → ", 1)[1] for s in synonyms + materials}


def test_a_group_s_ring_changes_its_search_and_no_other(world):
    client, groups = world["client"], world["groups"]
    a, b = groups["A"], groups["B"]
    assert _expands(a, "quarzsand") == set()
    _as(client, "carla")
    res = client.put(f"/api/groups/{a}/search-rings", json={"own": True, "rings": [RING]})
    assert res.status_code == 200, res.text
    assert res.json()["own"] is True and res.json()["rings"][0]["kind"] == "synonym"
    assert _expands(a, "quarzsand") == {"silicasand"}
    assert _expands(b, "quarzsand") == set()
    # A has only its own: the shipped rings are not A's any more.
    assert _expands(a, "kupfer") == set()
    assert _expands(b, "kupfer") == {"copper"}
    # Another group's admin can neither read nor write A's.
    _as(client, "bernd")
    assert client.get(f"/api/groups/{a}/search-rings").status_code in (403, 404)
    assert client.put(f"/api/groups/{a}/search-rings",
                      json={"own": False}).status_code in (403, 404)


def test_a_group_without_rings_reads_the_installation_s(world):
    client, groups = world["client"], world["groups"]
    # The global admin edits the installation's, which B reads.
    res = client.put("/api/search-rings", json={"own": True, "rings": [RING]})
    assert res.status_code == 200, res.text
    assert _expands(groups["B"], "silicasand") == {"quarzsand"}
    assert _expands(None, "silicasand") == {"quarzsand"}
    page = client.get(f"/api/groups/{groups['B']}/search-rings").json()
    assert page == {"own": False, "rings": [{"kind": "synonym", "members": [
        {"term": "quarzsand", "role": "both"}, {"term": "silicasand", "role": "both"}]}],
        # No ring here holds two values of a vocabulary (`rings.clashes`).
        "warnings": []}
    # Given up, the installation reads the shipped rings again.
    assert client.put("/api/search-rings", json={"own": False}).json()["own"] is False
    assert _expands(groups["B"], "kupfer") == {"copper"}


def test_an_empty_list_of_one_s_own_stays_empty(world):
    client, groups = world["client"], world["groups"]
    _as(client, "carla")
    res = client.put(f"/api/groups/{groups['A']}/search-rings",
                     json={"own": True, "rings": []})
    assert res.json() == {"own": True, "rings": [], "warnings": []}
    assert _expands(groups["A"], "kupfer") == set()


def test_a_ring_that_cannot_be_read_is_refused_and_a_member_cannot_edit(world):
    client, groups = world["client"], world["groups"]
    _as(client, "carla")
    res = client.put(f"/api/groups/{groups['A']}/search-rings",
                     json={"own": True, "rings": [{"kind": "colour", "members": ["a", "b"]}]})
    assert res.status_code == 422
    assert client.put("/api/search-rings", json={"own": False}).status_code == 403


def test_a_deleted_group_takes_its_rings(world):
    client, groups = world["client"], world["groups"]
    client.put(f"/api/groups/{groups['A']}/search-rings", json={"own": True, "rings": [RING]})
    assert client.delete(f"/api/groups/{groups['A']}").status_code == 200
    conn = connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM search_rings").fetchone()[0] == 0
        assert not R.has_own(conn, groups["A"])
    finally:
        conn.close()

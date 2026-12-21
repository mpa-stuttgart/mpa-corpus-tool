"""One reads in one group (2026-10-15).

The main page — the holdings, search, the agent, the chat history — never
reads across groups, and most people are in one. So a person has a current
group: the one they picked (`PUT /api/auth/group`), else their first (no
group comes first since 2026-11-13: there is no default group). The global
admin is bound the same way, and since 2026-11-06 reads only in the groups they are a member of: they
administer every group, which is not the same as reading in it. A project
shared with a person in person makes them a guest of its group and shows only
there; a chat belongs to the group it began in; a new project goes where its
maker is.

The world: the first group "Allgemein" (made at the first start, root its
admin), group A with anna (member), carla and root (admins), group B with
bernd and anna (members) and root (admin), dora in no group.
"""
from __future__ import annotations

import pytest

from backend.data import access


@pytest.fixture()
def world(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth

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
        for who, group, role in (("anna", "A", "member"), ("carla", "A", "admin"),
                                 ("bernd", "B", "member"), ("anna", "B", "member"),
                                 ("root", "A", "admin"), ("root", "B", "admin")):
            res = client.put(f"/api/groups/{groups[group]}/members/{people[who]}",
                             json={"role": role})
            assert res.status_code == 200, res.text
        projects = {}
        for name, group in (("Alpha", "A"), ("Beta", "B")):
            res = client.post("/api/projects", json={"name": name,
                                                     "group_id": groups[group]})
            assert res.status_code == 200, res.text
            projects[name] = res.json()["id"]
        yield {"client": client, "people": people, "groups": groups,
               "projects": projects, "db": db}


def _as(world, name):
    client = world["client"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={
        "username": name, "password": "lange-passphrase"})
    assert res.status_code == 200, res.text
    return client


def _names(client) -> set[str]:
    return {p["name"] for p in client.get("/api/projects").json()["projects"]}


def test_the_account_says_where_it_reads_and_where_it_may(world):
    me = _as(world, "anna").get("/api/auth/me").json()
    assert [(g["name"], g["role"]) for g in me["contexts"]] == [
        ("A", "member"), ("B", "member")]
    assert me["group"] == world["groups"]["A"]
    # The global admin reads in the groups they belong to (2026-11-06), and
    # starts in the first of them, like everybody: no group comes first.
    me = _as(world, "root").get("/api/auth/me").json()
    assert [(g["name"], g["role"]) for g in me["contexts"]] == [
        ("A", "admin"), ("Allgemein", "admin"), ("B", "admin")]
    assert me["group"] == world["groups"]["A"]
    # In no group, nowhere.
    me = _as(world, "dora").get("/api/auth/me").json()
    assert me["contexts"] == [] and me["group"] is None


def test_switching_changes_what_is_read_and_is_remembered(world):
    client = _as(world, "anna")
    assert _names(client) == {"Alpha"}
    res = client.put("/api/auth/group", json={"group_id": world["groups"]["B"]})
    assert res.status_code == 200 and res.json()["group"] == world["groups"]["B"]
    assert _names(client) == {"Beta"}
    # Another sign-in, the same group.
    client = _as(world, "anna")
    assert client.get("/api/auth/me").json()["group"] == world["groups"]["B"]
    assert _names(client) == {"Beta"}


def test_a_group_one_is_not_in_cannot_be_entered(world):
    client = _as(world, "bernd")
    res = client.put("/api/auth/group", json={"group_id": world["groups"]["A"]})
    assert res.status_code == 403
    assert _names(client) == {"Beta"}


def test_a_lost_membership_falls_back_to_a_group_one_is_in(world):
    client = _as(world, "anna")
    client.put("/api/auth/group", json={"group_id": world["groups"]["B"]})
    root = _as(world, "root")
    res = root.delete(f"/api/groups/{world['groups']['B']}/members/"
                      f"{world['people']['anna']}")
    assert res.status_code == 200, res.text
    client = _as(world, "anna")
    assert client.get("/api/auth/me").json()["group"] == world["groups"]["A"]
    assert _names(client) == {"Alpha"}


def test_a_person_share_makes_a_guest_of_its_group(world):
    root = _as(world, "root")
    res = root.post(f"/api/projects/{world['projects']['Alpha']}/shares",
                    json={"user_id": world["people"]["bernd"], "role": "read"})
    assert res.status_code == 200, res.text
    client = _as(world, "bernd")
    contexts = client.get("/api/auth/me").json()["contexts"]
    assert [(g["name"], g["role"]) for g in contexts] == [
        ("A", "guest"), ("B", "member")]
    # Not mixed into his own group; there he is told where it is.
    assert _names(client) == {"Beta"}
    found = client.get(f"/api/projects/{world['projects']['Alpha']}")
    assert found.status_code == 409
    assert found.json()["detail"]["reason"] == "other_group"
    assert found.json()["detail"]["group_name"] == "A"
    # As a guest in A, only what is shared with him.
    root.post("/api/projects", json={"name": "Alpha 2",
                                     "group_id": world["groups"]["A"]})
    client = _as(world, "bernd")
    assert client.put("/api/auth/group",
                      json={"group_id": world["groups"]["A"]}).status_code == 200
    assert _names(client) == {"Alpha"}


def test_a_new_project_goes_where_its_maker_reads(world):
    client = _as(world, "carla")
    listed = client.get("/api/projects").json()
    assert [g["name"] for g in listed["creatable_groups"]] == ["A"]
    made = client.post("/api/projects", json={"name": "Neu"})
    assert made.status_code == 200, made.text
    assert made.json()["group"]["id"] == world["groups"]["A"]
    # A member of the group administers nothing, so creates nothing there.
    assert _as(world, "anna").get("/api/projects").json()["creatable_groups"] == []
    root = _as(world, "root")
    root.put("/api/auth/group", json={"group_id": world["groups"]["B"]})
    made = root.post("/api/projects", json={"name": "Neu B"})
    assert made.json()["group"]["id"] == world["groups"]["B"]


def test_a_chat_belongs_to_the_group_it_began_in(world):
    client = _as(world, "anna")
    in_a = client.post("/api/chats", json={"prompt": "Zugfestigkeit?"}).json()["chat"]
    client.put("/api/auth/group", json={"group_id": world["groups"]["B"]})
    in_b = client.post("/api/chats", json={"prompt": "Härte?"}).json()["chat"]
    listed = [c["id"] for c in client.get("/api/chats").json()["chats"]]
    assert listed == [in_b["id"]]
    # Opened directly it says its group, for the page to go there.
    opened = client.get(f"/api/chats/{in_a['id']}").json()
    assert opened["group_id"] == world["groups"]["A"]
    client.put("/api/auth/group", json={"group_id": world["groups"]["A"]})
    assert [c["id"] for c in client.get("/api/chats").json()["chats"]] == [in_a["id"]]


def test_a_chat_from_before_groups_goes_to_the_retired_default_group(world):
    """A chat without a group was the default group's. The start that turns
    that group into an ordinary one writes it there (2026-11-13)."""
    client = _as(world, "root")
    first = next(g["id"] for g in client.get("/api/auth/me").json()["contexts"]
                 if g["name"] == "Allgemein")
    assert client.put("/api/auth/group", json={"group_id": first}).status_code == 200
    made = client.post("/api/chats", json={"prompt": "Alt"}).json()["chat"]
    conn = world["db"].connect()
    conn.execute("UPDATE chats SET group_id = NULL WHERE id = ?", (made["id"],))
    conn.execute("INSERT INTO app_settings (key, value) VALUES"
                 " ('default_group_id', ?)", (str(first),))
    conn.commit()
    access.ensure_groups(conn)
    conn.close()
    assert client.get(f"/api/chats/{made['id']}").json()["group_id"] == first
    assert [c["id"] for c in client.get("/api/chats").json()["chats"]] == [made["id"]]
    client.put("/api/auth/group", json={"group_id": world["groups"]["A"]})
    assert client.get("/api/chats").json()["chats"] == []


def test_a_turn_reads_in_its_persons_group(world):
    from backend.services.agentgraph import engine

    anna = {"id": world["people"]["anna"], "username": "anna"}
    out = engine._with_own({}, [], anna)
    assert out[access.VISIBLE] == [world["projects"]["Alpha"]]
    _as(world, "anna").put("/api/auth/group",
                           json={"group_id": world["groups"]["B"]})
    out = engine._with_own({}, [], anna)
    assert out[access.VISIBLE] == [world["projects"]["Beta"]]


def test_the_global_admin_in_no_group_reads_nothing_and_administers_everything(world):
    """2026-11-06: an installation whose first group had nobody in it — the
    global admin landed in it anyway and read its projects. Now the admin
    reads where they belong; in no group, nowhere. They still administer
    every group: the list, a group's page, its members."""
    conn = world["db"].connect()
    conn.execute("DELETE FROM group_members WHERE user_id = ?",
                 (world["people"]["root"],))
    conn.commit()
    conn.close()
    root = _as(world, "root")
    me = root.get("/api/auth/me").json()
    assert me["contexts"] == [] and me["group"] is None
    assert _names(root) == set()
    assert root.put("/api/auth/group", json={"group_id": world["groups"]["A"]}
                    ).status_code == 403
    listed = {g["name"] for g in root.get("/api/groups").json()["groups"]}
    assert listed >= {"A", "B", "Allgemein"}
    detail = root.get(f"/api/groups/{world['groups']['A']}")
    assert detail.status_code == 200
    assert {m["username"] for m in detail.json()["members"]} == {"anna", "carla"}


def test_the_first_account_of_an_instance_reads_in_the_first_group(db):
    """A fresh instance makes its first group at the first start, before any
    account; the first account — registered, or the bootstrapped admin — is
    made its admin, or the instance's first admin would read nowhere
    (2026-11-06). Nobody after the first joins it by being made."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth

    with TestClient(app) as client:
        first = client.post("/api/auth/register", json={
            "username": "erste", "password": "lange-passphrase"}).json()["user"]
        assert first["isAdmin"] is True
        assert [(g["name"], g["role"]) for g in first["contexts"]] == [
            ("Allgemein", "admin")]
        auth.create_user("zweite", "lange-passphrase")
        second = _as({"client": client}, "zweite").get("/api/auth/me").json()
        assert second["contexts"] == [] and second["group"] is None

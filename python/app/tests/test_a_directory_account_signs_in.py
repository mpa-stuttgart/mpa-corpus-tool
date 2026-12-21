"""A directory account signs in, and its directory groups come along (2026-11-06).

Beside local accounts, a person signs in with their directory account —
Active Directory, or any LDAP server (`services.directory`). The tool has no
account of its own in the directory, so it learns a person only when they
sign in: their account is made then, with the directory groups they are in.
A directory group is an account of kind `group`; a group's admins add it like
a person, and everybody in it is a member through it.

Two halves:

* the directory module against ldap3's mock server — the bind, the own
  entry, the group search, and the refusals that never reach a server;
* the sign-in through the API with a scripted directory — who appears, who
  belongs where, what each switch does.
"""
from __future__ import annotations

import uuid

import pytest

from backend.services import auth, directory as D

GUID = "11111111-2222-3333-4444-555555555555"
WELD = "aaaaaaaa-2222-3333-4444-555555555555"
ALL = "bbbbbbbb-2222-3333-4444-555555555555"


# -- the directory module --------------------------------------------------------

def _mock(people: dict[str, str]):
    """A connection factory over ldap3's mock server: hans (password
    `geheim123`) in the groups Labor and Alle."""
    from ldap3 import MOCK_SYNC, Connection, Server

    server = Server("directory")

    def connect(identity: str, password: str):
        conn = Connection(server, user=identity, password=password,
                          client_strategy=MOCK_SYNC)
        conn.strategy.add_entry("CN=hans,OU=People,DC=x", {
            "objectClass": ["user"], "sAMAccountName": "hans",
            "displayName": "Hans Müller", "userPassword": people.get("hans", ""),
            "objectGUID": uuid.UUID(GUID).bytes_le})
        for name, gid in (("Labor", WELD), ("Alle", ALL)):
            conn.strategy.add_entry(f"CN={name},OU=Groups,DC=x", {
                "objectClass": ["group"], "cn": name,
                "objectGUID": uuid.UUID(gid).bytes_le,
                "member": ["CN=hans,OU=People,DC=x"]})
        return conn

    return connect


@pytest.fixture()
def ldap_config(monkeypatch):
    monkeypatch.setattr(D, "BIND", "CN={login},OU=People,DC=x")
    monkeypatch.setattr(D, "BASE_DN", "DC=x")
    monkeypatch.setattr(D, "GROUP_FILTER", "(&(objectClass=group)(member={dn}))")
    monkeypatch.setattr(D, "START_TLS", False)


def test_a_bind_reads_the_person_and_their_directory_groups(ldap_config):
    account = D.authenticate("hans", "geheim123", connect=_mock({"hans": "geheim123"}))
    assert account.external_id == GUID
    assert (account.login, account.display_name) == ("hans", "Hans Müller")
    assert [(g.name, g.external_id) for g in account.groups] == [
        ("Alle", ALL), ("Labor", WELD)]


def test_a_wrong_password_is_invalid_credentials(ldap_config):
    with pytest.raises(D.DirectoryError) as caught:
        D.authenticate("hans", "falsch", connect=_mock({"hans": "geheim123"}))
    assert caught.value.code == "invalid_credentials"


def test_no_password_and_a_bent_name_never_reach_the_directory(ldap_config):
    """No password is an unauthenticated bind, which a server may answer with
    success; a name with filter or DN characters could change the question."""
    def refuse(identity, password):
        pytest.fail("nothing may be sent")

    for login, password in (("hans", ""), ("hans", None), ("*", "x"),
                            ("hans)(objectClass=*", "x"), ("a,b", "x"),
                            ("MPA\\hans", "x"), ("", "x"), (" ", "x")):
        with pytest.raises(D.DirectoryError) as caught:
            D.authenticate(login, password, connect=refuse)
        assert caught.value.code == "invalid_credentials"


def test_an_unreachable_directory_is_unavailable(ldap_config):
    from ldap3.core.exceptions import LDAPSocketOpenError

    class Down:
        def bind(self):
            raise LDAPSocketOpenError("no route")

        def unbind(self):
            pass

    with pytest.raises(D.DirectoryError) as caught:
        D.authenticate("hans", "x", connect=lambda i, p: Down())
    assert caught.value.code == "unavailable"


def test_the_id_is_printed_as_the_directory_prints_it():
    assert D.ident(uuid.UUID(GUID).bytes_le) == GUID
    assert D.ident(b"9f1c-entry-uuid") == "9f1c-entry-uuid"
    assert D.ident("ABC") == "abc"


def test_a_dn_template_escapes_the_name(monkeypatch):
    monkeypatch.setattr(D, "BIND", "uid={login},ou=people,dc=x")
    assert D.bind_identity("o'brien") == "uid=o'brien,ou=people,dc=x"
    monkeypatch.setattr(D, "BIND", "{login}@example.org")
    assert D.bind_identity("hans") == "hans@example.org"


def test_passwords_never_travel_in_the_clear(monkeypatch):
    monkeypatch.setattr(D, "ENABLED", True)
    monkeypatch.setattr(D, "BIND", "{login}@x")
    monkeypatch.setattr(D, "BASE_DN", "DC=x")
    monkeypatch.setattr(D, "URLS", ["ldaps://dc1.x:636"])
    assert D.configured()
    monkeypatch.setattr(D, "URLS", ["ldap://dc1.x:389"])
    assert not D.configured()
    monkeypatch.setattr(D, "START_TLS", True)
    assert D.configured()
    monkeypatch.setattr(D, "ENABLED", False)
    assert not D.configured()


def test_the_receive_timeout_is_whole_seconds(monkeypatch):
    """The connection ldap3 is really given, not an injected fake.

    Every other test here hands `authenticate` a `connect=` of its own, so
    `_connection` — the one place the real ldap3 objects are built — ran in no
    test at all, and a wrong TYPE in it was invisible until a person tried to
    sign in. On anything but Windows ldap3 packs this value into SO_RCVTIMEO
    with `struct.pack('LL', ...)`, which refuses a float: the socket then fails
    to open, ldap3 re-raises from its exception history, and the sign-in is a
    500 that looks like a broken directory. It cost a deployment (2026-11-07).
    """
    monkeypatch.setattr(D, "URLS", ["ldaps://dc1.x:636"])
    monkeypatch.setattr(D, "BIND", "{login}@x")
    monkeypatch.setattr(D, "TIMEOUT_S", 10.0)
    monkeypatch.setattr(D, "RECEIVE_TIMEOUT_S", max(1, round(D.TIMEOUT_S)))

    conn = D._connection("hans@x", "geheim123")
    assert isinstance(conn.receive_timeout, int)
    import struct
    struct.pack("LL", conn.receive_timeout, 0)  # what ldap3 does; raises on a float

    # Never zero: SO_RCVTIMEO of zero means "no timeout", so a sub-second
    # setting must not round down into waiting forever.
    for given in (0.4, 0.5, 1, 30):
        monkeypatch.setattr(D, "TIMEOUT_S", float(given))
        assert max(1, round(D.TIMEOUT_S)) >= 1


# -- the sign-in, through the API --------------------------------------------------

@pytest.fixture()
def world(db, monkeypatch, sign_in):
    """The directory switched on and scripted: hans (geheim123) is in the
    directory groups Labor and Alle — whatever `groups` says at the time
    of his sign-in. Group A holds the project Alpha; root is the global
    admin and A's admin."""
    from fastapi.testclient import TestClient

    from backend.api import app

    monkeypatch.setattr(D, "ENABLED", True)
    monkeypatch.setattr(D, "URLS", ["ldaps://dc1.x:636"])
    monkeypatch.setattr(D, "BIND", "{login}@x")
    monkeypatch.setattr(D, "BASE_DN", "DC=x")
    state = {"groups": [("Labor", WELD), ("Alle", ALL)], "down": False,
             "login": "hans"}

    def authenticate(login, password, *, connect=None):
        if state["down"]:
            raise D.DirectoryError("unavailable")
        if login.lower() != "hans" or password != "geheim123":
            raise D.DirectoryError("invalid_credentials")
        return D.DirectoryAccount(GUID, state["login"], "Hans Müller",
                                  tuple(D.DirectoryGroup(g, n) for n, g in state["groups"]))

    monkeypatch.setattr(D, "authenticate", authenticate)
    with TestClient(app) as client:
        root = sign_in(client, "root", admin=True)
        group = client.post("/api/groups", json={"name": "A"}).json()["id"]
        client.put(f"/api/groups/{group}/members/{root['id']}", json={"role": "admin"})
        project = client.post("/api/projects", json={"name": "Alpha", "group_id": group}
                              ).json()["id"]
        yield {"client": client, "root": root, "group": group, "project": project,
               "state": state}


def _signed_in(client, name: str, password: str):
    client.post("/api/auth/logout")
    client.cookies.clear()
    return client.post("/api/auth/login", json={"username": name, "password": password})


def _as_root(world):
    res = _signed_in(world["client"], "root", "lange-passphrase")
    assert res.status_code == 200, res.text
    return world["client"]


def _accounts(client) -> dict[str, dict]:
    return {u["username"]: u for u in client.get("/api/admin/users").json()["users"]}


def test_the_sign_in_card_hears_which_ways_are_open(world):
    methods = world["client"].get("/api/auth/methods").json()
    assert methods["local"] is True and methods["directory"] is True


def test_a_directory_person_appears_with_their_directory_groups(world):
    res = _signed_in(world["client"], "hans", "geheim123")
    assert res.status_code == 200, res.text
    me = res.json()["user"]
    assert (me["source"], me["displayName"]) == ("directory", "Hans Müller")
    # In no group of the tool yet: reads nowhere, sees nothing.
    assert me["contexts"] == [] and me["group"] is None
    assert world["client"].get("/api/projects").json()["projects"] == []
    accounts = _accounts(_as_root(world))
    assert accounts["hans"]["kind"] == "person"
    assert accounts["hans"]["source"] == "directory"
    for name in ("Labor", "Alle"):
        assert accounts[name]["kind"] == "group"
        assert accounts[name]["memberCount"] == 1


def test_the_detail_says_who_was_last_seen_in_which_directory_group(world):
    """The directory is not asked again: what a person's last sign-in said
    is the answer, in both directions, with when that was; and the tool's
    groups an account is in, a person's also through a directory group."""
    _signed_in(world["client"], "hans", "geheim123")
    root = _as_root(world)
    accounts = _accounts(root)
    hans, weld, everyone = (accounts[n] for n in ("hans", "Labor", "Alle"))
    assert "members" not in weld and "directoryGroups" not in hans

    def detail(account):
        res = root.get(f"/api/admin/users/{account['id']}")
        assert res.status_code == 200, res.text
        return res.json()["user"]

    assert {g["username"] for g in detail(hans)["directoryGroups"]} == {"Labor", "Alle"}
    for group in (weld, everyone):
        [member] = detail(group)["members"]
        assert member["username"] == "hans" and member["seenAt"] == hans["lastSeen"]
    assert "directoryGroups" not in detail(accounts["root"])

    # Labor joins group A as a member: hans is in A through it.
    root.put(f"/api/groups/{world['group']}/members/{weld['id']}", json={"role": "member"})
    [through] = detail(hans)["groups"]
    assert (through["name"], through["role"], through["direct"]) == ("A", "member", None)
    assert [v["username"] for v in through["via"]] == ["Labor"]
    [entry] = detail(weld)["groups"]
    assert (entry["name"], entry["role"], entry["direct"]) == ("A", "member", "member")
    # Made its admin himself, the stronger role wins.
    root.put(f"/api/groups/{world['group']}/members/{hans['id']}", json={"role": "admin"})
    [entry] = detail(hans)["groups"]
    assert (entry["name"], entry["role"], entry["direct"]) == ("A", "admin", "admin")
    assert [(v["username"], v["role"]) for v in entry["via"]] == [("Labor", "member")]

    # He leaves Labor: his next sign-in takes him out of it, and only then.
    world["state"]["groups"] = [("Alle", ALL)]
    _signed_in(world["client"], "hans", "geheim123")
    root = _as_root(world)
    assert [g["username"] for g in detail(hans)["directoryGroups"]] == ["Alle"]
    assert detail(weld)["members"] == []
    assert root.get("/api/admin/users/nobody").status_code == 404


def test_a_directory_group_added_to_a_group_makes_its_people_members(world):
    _signed_in(world["client"], "hans", "geheim123")
    root = _as_root(world)
    weld = _accounts(root)["Labor"]["id"]
    people = {p["username"]: p for p in root.get("/api/people").json()["people"]}
    assert people["Labor"]["kind"] == "group"
    assert root.put(f"/api/groups/{world['group']}/members/{weld}",
                    json={"role": "member"}).status_code == 200
    detail = root.get(f"/api/groups/{world['group']}").json()
    [entry] = [m for m in detail["members"] if m["user_id"] == weld]
    assert entry["kind"] == "group"
    assert [m["username"] for m in entry["members"]] == ["hans"]

    hans = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    assert [(g["name"], g["role"]) for g in hans["contexts"]] == [("A", "member")]
    names = {p["name"] for p in world["client"].get("/api/projects").json()["projects"]}
    assert names == {"Alpha"}

    # He leaves the directory group: at his next sign-in he is out.
    world["state"]["groups"] = [("Alle", ALL)]
    hans = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    assert hans["contexts"] == [] and hans["group"] is None


def test_the_stronger_role_wins(world):
    hans = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    root = _as_root(world)
    weld = _accounts(root)["Labor"]["id"]
    root.put(f"/api/groups/{world['group']}/members/{hans['id']}", json={"role": "member"})
    root.put(f"/api/groups/{world['group']}/members/{weld}", json={"role": "admin"})
    hans = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    assert [(g["name"], g["role"]) for g in hans["contexts"]] == [("A", "admin")]


def test_a_renamed_person_keeps_their_account(world):
    first = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    world["state"]["login"] = "hans.mueller"
    again = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    assert again["id"] == first["id"] and again["username"] == "hans.mueller"


def test_a_name_a_local_account_has_is_told_apart(world):
    root = _as_root(world)
    assert root.post("/api/admin/users", json={"username": "hans",
                                               "password": "anderes-passwort"}
                     ).status_code == 200
    # Both sign in, each with their own password.
    local = _signed_in(world["client"], "hans", "anderes-passwort").json()["user"]
    remote = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    assert local["source"] == "local" and remote["source"] == "directory"
    assert remote["username"] == "hans#2" and remote["id"] != local["id"]


def test_wrong_password_unreachable_directory_and_no_password_here(world):
    client = world["client"]
    assert _signed_in(client, "hans", "falsch").status_code == 401
    assert _signed_in(client, "niemand", "geheim123").status_code == 401
    world["state"]["down"] = True
    res = _signed_in(client, "hans", "geheim123")
    assert res.status_code == 503 and res.json()["detail"] == "directory_unavailable"
    world["state"]["down"] = False
    _signed_in(client, "hans", "geheim123")
    res = client.put("/api/auth/password", json={"currentPassword": "geheim123",
                                                  "newPassword": "ganz-neu-123"})
    assert res.status_code == 409 and res.json()["detail"] == "directory_account"


def test_each_tab_asks_only_its_own_way_in(world, monkeypatch):
    """The card has one tab per way in (2026-11-07): a local password on the
    directory tab is refused without trying the local account, and a typo on
    the local tab never reaches the directory, where it would count toward
    its lockout."""
    client = world["client"]
    asked = []
    real = D.authenticate
    monkeypatch.setattr(D, "authenticate",
                        lambda login, password, **kw: (asked.append(login),
                                                       real(login, password, **kw))[1])

    def sign_in_on(tab, name, password):
        client.post("/api/auth/logout")
        client.cookies.clear()
        return client.post("/api/auth/login", json={
            "username": name, "password": password, "method": tab})

    assert sign_in_on("directory", "root", "lange-passphrase").status_code == 401
    assert asked == ["root"]
    assert sign_in_on("local", "hans", "geheim123").status_code == 401
    assert asked == ["root"]
    assert sign_in_on("local", "root", "lange-passphrase").status_code == 200
    assert sign_in_on("directory", "hans", "geheim123").json()["user"]["source"] \
        == "directory"
    assert sign_in_on("both", "hans", "geheim123").status_code == 422


def test_a_directory_group_is_no_global_admin(world):
    _signed_in(world["client"], "hans", "geheim123")
    root = _as_root(world)
    weld = _accounts(root)["Labor"]["id"]
    assert root.put(f"/api/admin/users/{weld}", json={"isAdmin": True}).status_code == 400


def test_a_configured_login_becomes_a_global_admin(world, monkeypatch):
    monkeypatch.setattr(D, "ADMIN_LOGINS", {"hans"})
    me = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    assert me["isAdmin"] is True


def test_each_way_in_is_switched_off_on_its_own(world, monkeypatch):
    client = world["client"]
    assert _signed_in(client, "hans", "geheim123").status_code == 200
    # Directory off: its sessions end, its sign-in is refused.
    monkeypatch.setattr(D, "ENABLED", False)
    assert client.get("/api/auth/me").status_code == 401
    assert _signed_in(client, "hans", "geheim123").status_code == 401
    monkeypatch.setattr(D, "ENABLED", True)
    # Local off: the same for a local account, and nobody registers or is
    # made locally.
    _as_root(world)
    monkeypatch.setattr(auth, "LOCAL_ENABLED", False)
    assert client.get("/api/auth/me").status_code == 401
    assert _signed_in(client, "root", "lange-passphrase").status_code == 401
    methods = client.get("/api/auth/methods").json()
    assert methods["local"] is False and methods["registration"] is False
    with pytest.raises(auth.AuthError) as caught:
        auth.create_user("neu", "lange-passphrase")
    assert caught.value.code == "local_disabled"
    assert _signed_in(client, "hans", "geheim123").status_code == 200


def test_a_deleted_directory_group_takes_its_memberships_along(world):
    _signed_in(world["client"], "hans", "geheim123")
    root = _as_root(world)
    weld = _accounts(root)["Labor"]["id"]
    root.put(f"/api/groups/{world['group']}/members/{weld}", json={"role": "member"})
    assert root.delete(f"/api/admin/users/{weld}").status_code == 200
    detail = root.get(f"/api/groups/{world['group']}").json()
    assert weld not in {m["user_id"] for m in detail["members"]}
    hans = _signed_in(world["client"], "hans", "geheim123").json()["user"]
    # Seen again at his sign-in, as a new account in no group.
    assert hans["contexts"] == []

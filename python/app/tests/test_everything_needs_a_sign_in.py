"""Every route needs a sign-in, except the few that are open by name (2026-10-14).

Who may read a project is a property of a person, and a corpus that answers
anybody answers the person who may see the least with everything. So the gate
(`backend.api.gate`) stands in front of the whole API and refuses what is not
explicitly open. This test walks EVERY route the app has: a route added
tomorrow is closed unless somebody adds it to the open list on purpose.

The walk holds for every installation but one: an appliance may be configured
to have no sign-in at all (`auth.NO_AUTH`, MPA_AUTH_NONE), and then every
request is its one account. That is off by default and pinned off below, so
this file keeps enforcing the doctrine for everybody else; the other mode has
its own guard (`test_an_appliance_signs_nobody_in.py`).
"""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from backend.api import app, gate


def _routes():
    out = []
    for included in app.routes:
        router = getattr(included, "original_router", None)
        for route in (router.routes if router is not None else [included]):
            methods = getattr(route, "methods", None)
            path = getattr(route, "path", "")
            if not methods or not path.startswith("/api/"):
                continue
            for method in sorted(methods - {"HEAD", "OPTIONS"}):
                out.append((method, path))
    return out


def _concrete(path: str) -> str:
    path = re.sub(r"\{[^}]+:path\}", "a/b", path)
    return re.sub(r"\{[^}]+\}", "1", path)


ROUTES = _routes()


def test_the_walk_finds_the_api():
    assert len(ROUTES) > 100


def test_the_sign_in_is_required_unless_an_appliance_says_otherwise():
    """The premise of the whole walk below, named so a run with
    MPA_AUTH_NONE=1 in the environment fails here and says why, instead of
    failing a hundred route assertions that look like a broken gate."""
    from backend.services import auth

    assert auth.NO_AUTH is False


@pytest.mark.parametrize("method,path", ROUTES)
def test_a_route_is_closed_unless_it_is_open_by_name(db, method, path):
    concrete = _concrete(path)
    if gate.is_open(concrete):
        pytest.skip("open by name")
    with TestClient(app) as client:
        res = client.request(method, concrete)
    assert res.status_code == 401, (method, path, res.status_code)


def test_the_open_list_is_the_probe_the_sign_in_and_static_assets():
    opened = sorted({path for _, path in ROUTES if gate.is_open(_concrete(path))})
    assert opened == sorted([
        "/api/health",
        "/api/auth/group", "/api/auth/login", "/api/auth/logout", "/api/auth/me",
        "/api/auth/methods", "/api/auth/password", "/api/auth/register", "/api/auth/registration",
        "/api/plugins/{plugin_id}/ui.css", "/api/plugins/{plugin_id}/ui.js",
        "/api/plugins/{plugin_id}/ui/{path:path}",
        "/api/import/document/{relpath:path}", "/api/import/reference-reload",
        "/api/import/reference/{name}",
    ])


def test_the_open_routes_that_change_something_guard_themselves(db):
    """Open past the gate is not open: the import door asks for an admin or
    its token itself."""
    with TestClient(app) as client:
        assert client.put("/api/import/document/x.pdf",
                          content=b"x").status_code in (401, 403, 503)
        assert client.get("/api/auth/me").status_code == 401


def test_a_plugin_with_its_secret_passes_and_reads_everything(db, monkeypatch):
    """A plugin analyses every file; it reads as nobody in particular."""
    from backend.services.corpus import plugins as plugin_host

    monkeypatch.setattr(plugin_host, "plugin_for_secret",
                        lambda s: "pdf" if s == "geheim" else None)
    with TestClient(app) as client:
        assert client.get("/api/content/999").status_code == 401
        assert client.get("/api/content/999", headers={
            "X-Plugin-Secret": "falsch"}).status_code == 401
        res = client.get("/api/content/999", headers={"X-Plugin-Secret": "geheim"})
    assert res.status_code == 404           # past the gate, an unknown file


def test_a_forged_session_is_no_session(db):
    with TestClient(app) as client:
        from backend.services import auth
        client.cookies.set(auth.COOKIE_NAME, "erfunden")
        assert client.get("/api/projects").status_code == 401


# --- registration ---------------------------------------------------------------

def test_registration_is_off_by_default_after_the_first_account(db):
    from backend.services import auth

    assert auth.ALLOW_REGISTRATION is False
    with TestClient(app) as client:
        assert client.get("/api/auth/registration").json() == {"open": True}
        first = client.post("/api/auth/register", json={
            "username": "erste", "password": "lange-passphrase"})
        assert first.status_code == 200, first.text
        assert first.json()["user"]["isAdmin"] is True
        client.post("/api/auth/logout")
        client.cookies.clear()
        assert client.get("/api/auth/registration").json() == {"open": False}
        second = client.post("/api/auth/register", json={
            "username": "zweite", "password": "lange-passphrase"})
        assert second.status_code == 403


def test_the_global_admin_makes_accounts(db, sign_in):
    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        made = client.post("/api/admin/users", json={
            "username": "neu", "password": "lange-passphrase"})
        assert made.status_code == 200, made.text
        assert made.json()["user"]["isAdmin"] is False
        taken = client.post("/api/admin/users", json={
            "username": "neu", "password": "lange-passphrase"})
        assert taken.status_code == 409
        # Still root: making an account opens no session for it.
        assert client.get("/api/auth/me").json()["username"] == "root"
        sign_in(client, "leser", admin=False)
        assert client.post("/api/admin/users", json={
            "username": "noch", "password": "lange-passphrase"}).status_code == 403


def test_me_names_the_groups_and_roles(db, sign_in):
    with TestClient(app) as client:
        root = sign_in(client, "root", admin=True)
        gid = client.post("/api/groups", json={"name": "Labor"}).json()["id"]
        client.put(f"/api/groups/{gid}/members/{root['id']}",
                   json={"role": "admin"})
        me = client.get("/api/auth/me").json()
        assert {"id": gid, "name": "Labor", "role": "admin"} in me["groups"]

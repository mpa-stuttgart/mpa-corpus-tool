"""The session cookie is scoped to the path the page is served under.

On a host that other applications share by path, a cookie at "/" goes to every
one of them. `MPA_BASE_PATH` names the page's path (the gateway image is built
for the same one), and the cookie is set — and cleared — there.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.api import app
from backend.services import auth


def test_the_base_path_becomes_a_cookie_path():
    assert auth.cookie_path(None) == "/"
    assert auth.cookie_path("") == "/"
    assert auth.cookie_path("/") == "/"
    assert auth.cookie_path("mpa-corpus") == "/mpa-corpus"
    assert auth.cookie_path("/mpa-corpus/") == "/mpa-corpus"


def test_sign_in_and_out_set_the_cookie_on_the_page_path(db, sign_in, monkeypatch):
    monkeypatch.setattr(auth, "COOKIE_PATH", "/mpa-corpus")
    with TestClient(app) as client:
        sign_in(client)
        login = client.post("/api/auth/login",
                            json={"username": "pruefer",
                                  "password": "lange-passphrase"})
        assert login.status_code == 200, login.text
        assert "Path=/mpa-corpus" in login.headers["set-cookie"]
        out = client.post("/api/auth/logout")
        assert "Path=/mpa-corpus" in out.headers["set-cookie"]


def test_at_the_root_the_cookie_is_where_it_always_was(db, sign_in):
    with TestClient(app) as client:
        sign_in(client)
        login = client.post("/api/auth/login",
                            json={"username": "pruefer",
                                  "password": "lange-passphrase"})
        assert "Path=/;" in login.headers["set-cookie"] or \
            login.headers["set-cookie"].endswith("Path=/")

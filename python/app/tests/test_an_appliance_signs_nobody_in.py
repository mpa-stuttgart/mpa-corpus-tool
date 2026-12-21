"""An appliance signs nobody in (2026-12-03, MPA_AUTH_NONE).

The doctrine is that everything needs a sign-in, and
`test_everything_needs_a_sign_in.py` walks every route to keep it that way.
One installation is exempt on purpose: a single-box, air-gapped appliance,
where the machine's own login IS the access gate and a second one in front of
the corpus only costs the one person their password. There every `/api`
request reads as that box's ONE account.

What this guards:

* with the flag off nothing changes at all — the same request that answers
  here is refused there (`test_the_flag_is_what_does_it`);
* the identity is a REAL `users` row, so the group, the visible projects and
  the chats of that request hang on an id that exists — an invented one would
  leave the page on its "you are in no group" notice;
* a missing account refuses rather than inventing one;
* the account is still created when the local sign-in itself is switched off,
  because on an appliance nobody signs in with its password.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.api import app
from backend.services import auth

NAME = "dgx"


def _first_start(monkeypatch, username: str = NAME) -> int:
    """An appliance's first start, in the lifespan's order: the first group
    (`api.__init__._bootstrap_groups`), then the one account as its admin
    (`auth.ensure_default_admin` → `_first_into_first_group`). Returns the
    group id. The sign-in is NOT switched off here — each test says so
    itself, so that what the flag does is visible."""
    from backend.data import access, connect

    monkeypatch.setattr(auth, "DEFAULT_ADMIN_USER", username)
    monkeypatch.setattr(auth, "DEFAULT_ADMIN_PASSWORD", "lange-passphrase")
    conn = connect()
    try:
        access.ensure_groups(conn)
        auth.ensure_default_admin()
        return int(conn.execute(
            "SELECT id FROM access_groups ORDER BY id LIMIT 1").fetchone()["id"])
    finally:
        conn.close()


def test_every_request_is_the_one_account(db, monkeypatch):
    gid = _first_start(monkeypatch)
    monkeypatch.setattr(auth, "NO_AUTH", True)
    row = auth.appliance_user()
    with TestClient(app) as client:
        me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["username"] == NAME
    assert body["isAdmin"] is True
    assert body["source"] == auth.LOCAL
    # The real row, not an invention: everything keyed by the account (groups,
    # visible projects, chats, group_context) points at an id that exists.
    assert body["id"] == row["id"]
    assert body["groups"][0]["id"] == gid
    assert body["groups"][0]["role"] == "admin"
    assert body["group"] == gid              # read in the first group
    # Nothing was signed in, so nothing was handed out either.
    assert auth.COOKIE_NAME not in me.cookies


def test_a_closed_route_answers_without_a_cookie(db, monkeypatch):
    """Not just the sign-in route: the gate itself lets the request through."""
    _first_start(monkeypatch)
    monkeypatch.setattr(auth, "NO_AUTH", True)
    with TestClient(app) as client:
        assert client.get("/api/projects").status_code == 200
        assert client.get("/api/auth/me").status_code == 200


def test_the_flag_is_what_does_it(db, monkeypatch):
    """With the flag off — the default, and the production cluster — the very
    same request is refused, cookie-less, exactly as before."""
    _first_start(monkeypatch)
    monkeypatch.setattr(auth, "NO_AUTH", False)
    with TestClient(app) as client:
        assert client.get("/api/projects").status_code == 401
        assert client.get("/api/auth/me").status_code == 401
    assert auth.user_for_token(None) is None


def test_without_that_account_nothing_answers(db, monkeypatch):
    """A misconfiguration refuses; it does not invent somebody. The name is
    logged loudly (`appliance_user`) because the page then draws a sign-in
    card nobody can pass."""
    _first_start(monkeypatch)
    monkeypatch.setattr(auth, "NO_AUTH", True)
    monkeypatch.setattr(auth, "DEFAULT_ADMIN_USER", "niemand")
    # No password either, or the lifespan would simply make that account too
    # (`ensure_default_admin` runs at every start) and there would be nothing
    # missing to be about.
    monkeypatch.setattr(auth, "DEFAULT_ADMIN_PASSWORD", "")
    assert auth.appliance_user() is None
    with TestClient(app) as client:
        assert client.get("/api/projects").status_code == 401


def test_the_one_account_is_made_without_a_local_sign_in(db, monkeypatch):
    """`ensure_default_admin` is gated on the local sign-in, and that gate is
    what creates the account the appliance then reads as. With both off there
    would be no account, no identity and no way in — a bricked box."""
    monkeypatch.setattr(auth, "LOCAL_ENABLED", False)
    monkeypatch.setattr(auth, "NO_AUTH", True)
    _first_start(monkeypatch)
    made = auth.appliance_user()
    assert made is not None and made["username"] == NAME
    # A switched-off way in ends the sessions it opened (`user_for_token`);
    # the appliance's identity is not a session and is not touched by that.
    assert auth.user_for_token(None) == made


def test_neither_flag_makes_no_account(db, monkeypatch):
    """Today's behaviour, unchanged: no local sign-in and no appliance means
    no bootstrapped admin."""
    monkeypatch.setattr(auth, "LOCAL_ENABLED", False)
    monkeypatch.setattr(auth, "NO_AUTH", False)
    _first_start(monkeypatch)
    from backend.data import connect
    conn = connect()
    try:
        assert conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
    finally:
        conn.close()

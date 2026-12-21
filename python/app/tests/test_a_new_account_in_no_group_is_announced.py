"""A new account in no group is announced by mail (2026-11-15).

There is no default group: a directory person at their first sign-in, or a
local person who registered, reads nowhere until a group's admin adds them.
`services.mail` tells the configured addresses, in the background, one mail
for whoever came in while it collected.

What is checked here:

* who is announced — a first directory sign-in, a self-registration — and
  who is not: a second sign-in, an account the global admin made, a global
  admin, somebody whose directory group already belongs to a group, a way in
  the configuration leaves out;
* what the mail says: names, the way in, the link, nothing else;
* that a relay that fails costs no sign-in, keeps the accounts for the next
  attempt, and gives up after the last one;
* that a relay login never goes out in the clear.

No relay is spoken to: `flush(send=)` takes the message, and the worker
thread is never started.
"""
from __future__ import annotations

import pytest

from backend.services import auth, directory as D, mail

GUID = "11111111-2222-3333-4444-555555555555"
GRETA = "22222222-2222-3333-4444-555555555555"
WELD = "aaaaaaaa-2222-3333-4444-555555555555"


@pytest.fixture()
def outbox(monkeypatch):
    """Mail switched on for new accounts; nothing is sent until `flush`."""
    monkeypatch.setattr(mail, "NEW_ACCOUNTS", True)
    monkeypatch.setattr(mail, "NEW_ACCOUNTS_TO", ["konten@example.org", "it@example.org"])
    monkeypatch.setattr(mail, "NEW_ACCOUNTS_ON", {mail.DIRECTORY, mail.REGISTER})
    monkeypatch.setattr(mail, "HOST", "relay.example.org")
    monkeypatch.setattr(mail, "FROM", "recherche@example.org")
    monkeypatch.setattr(mail, "SECURITY", "starttls")
    monkeypatch.setattr(mail, "USER", "")
    monkeypatch.setattr(mail, "LANG", "de")
    monkeypatch.setattr(mail, "PUBLIC_URL", "https://recherche.example.org/mpa")
    monkeypatch.setattr(mail, "_start", lambda: None)
    monkeypatch.setattr(mail, "_pending", [])
    sent: list = []

    def flush(fail: Exception | None = None) -> bool:
        def send(msg):
            if fail is not None:
                raise fail
            sent.append(msg)
        return mail.flush(send=send)

    return {"sent": sent, "flush": flush}


@pytest.fixture()
def world(db, monkeypatch, sign_in, outbox):
    """The directory on and scripted: hans and greta sign in with geheim123;
    hans is in the directory group Labor. Group A exists; root is the
    global admin."""
    from fastapi.testclient import TestClient

    from backend.api import app

    monkeypatch.setattr(D, "ENABLED", True)
    monkeypatch.setattr(D, "URLS", ["ldaps://dc1.x:636"])
    monkeypatch.setattr(D, "BIND", "{login}@x")
    monkeypatch.setattr(D, "BASE_DN", "DC=x")
    people = {"hans": (GUID, "Hans Müller", (D.DirectoryGroup(WELD, "Labor"),)),
              "greta": (GRETA, "Greta Weiß", ())}

    def authenticate(login, password, *, connect=None):
        if login.lower() not in people or password != "geheim123":
            raise D.DirectoryError("invalid_credentials")
        ident, name, groups = people[login.lower()]
        return D.DirectoryAccount(ident, login.lower(), name, groups)

    monkeypatch.setattr(D, "authenticate", authenticate)
    with TestClient(app) as client:
        root = sign_in(client, "root", admin=True)
        group = client.post("/api/groups", json={"name": "A"}).json()["id"]
        outbox["sent"].clear()
        yield {"client": client, "root": root, "group": group, **outbox}


def _signed_in(client, name: str, password: str = "geheim123"):
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={"username": name, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["user"]


def _body(msg) -> str:
    return msg.get_content()


# -- who is announced ---------------------------------------------------------------

def test_a_first_directory_sign_in_in_no_group_is_announced(world):
    _signed_in(world["client"], "hans")
    assert world["flush"]() is True
    [msg] = world["sent"]
    assert msg["To"] == "konten@example.org, it@example.org"
    assert "recherche@example.org" in msg["From"]
    assert msg["Auto-Submitted"] == "auto-generated"
    assert "Hans Müller (hans)" in msg["Subject"]
    body = _body(msg)
    assert "erste Anmeldung mit dem Verzeichniskonto" in body
    assert "https://recherche.example.org/mpa/admin/groups" in body


def test_the_next_sign_in_is_not_announced_again(world):
    _signed_in(world["client"], "hans")
    world["flush"]()
    _signed_in(world["client"], "hans")
    world["flush"]()
    assert len(world["sent"]) == 1


def test_whoever_came_in_while_it_collected_is_in_one_mail(world):
    _signed_in(world["client"], "hans")
    _signed_in(world["client"], "greta")
    world["flush"]()
    [msg] = world["sent"]
    assert "2 neue Konten" in msg["Subject"]
    body = _body(msg)
    assert "Hans Müller (hans)" in body and "Greta Weiß (greta)" in body


def test_somebody_whose_directory_group_belongs_somewhere_is_not(world):
    """Labor signs in once through hans; the group is added to A; greta
    is new, but in no group — and someone new in Labor would need nobody."""
    client = world["client"]
    _signed_in(client, "hans")
    world["flush"]()
    world["sent"].clear()
    _signed_in(client, "root", "lange-passphrase")
    users = {u["username"]: u for u in client.get("/api/admin/users").json()["users"]}
    assert client.put(f"/api/groups/{world['group']}/members/{users['Labor']['id']}",
                      json={"role": "member"}).status_code == 200
    # A second person in Labor, new to the tool: already placed.
    from backend.data import connect
    conn = connect()
    try:
        auth.adopt(conn, D.DirectoryAccount(
            "33333333-2222-3333-4444-555555555555", "uwe", "Uwe Schmidt",
            (D.DirectoryGroup(WELD, "Labor"),)))
    finally:
        conn.close()
    world["flush"]()
    assert world["sent"] == []


def test_a_global_admin_from_the_directory_is_not(world, monkeypatch):
    monkeypatch.setattr(D, "ADMIN_LOGINS", {"greta"})
    _signed_in(world["client"], "greta")
    world["flush"]()
    assert world["sent"] == []


def test_an_account_the_admin_makes_is_not(world):
    client = world["client"]
    assert client.post("/api/admin/users", json={
        "username": "karla", "password": "lange-passphrase"}).status_code in (200, 201)
    world["flush"]()
    assert world["sent"] == []


def test_a_way_in_left_out_of_the_configuration_is_not(world, monkeypatch):
    monkeypatch.setattr(mail, "NEW_ACCOUNTS_ON", {mail.REGISTER})
    _signed_in(world["client"], "hans")
    world["flush"]()
    assert world["sent"] == []


def test_a_self_registration_is_announced(world, monkeypatch):
    monkeypatch.setattr(auth, "ALLOW_REGISTRATION", True)
    client = world["client"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/register",
                      json={"username": "karla", "password": "lange-passphrase"})
    assert res.status_code == 200, res.text
    world["flush"]()
    [msg] = world["sent"]
    assert "karla" in msg["Subject"]
    assert "selbst registriert" in _body(msg)


def test_switched_off_nothing_is_listed(world, monkeypatch):
    monkeypatch.setattr(mail, "NEW_ACCOUNTS", False)
    _signed_in(world["client"], "hans")
    assert mail._pending == []


# -- what the mail says --------------------------------------------------------------

def test_without_a_public_address_the_mail_names_the_page(outbox, monkeypatch):
    monkeypatch.setattr(mail, "PUBLIC_URL", "")
    msg = mail.compose([mail.NewAccount("hans", "Hans Müller", mail.DIRECTORY, 0.0)])
    body = _body(msg)
    assert "http" not in body
    assert "„Benutzer und Gruppen“" in body


def test_the_mail_speaks_the_configured_language(outbox):
    msg = mail.compose([mail.NewAccount("hans", "hans", mail.REGISTER, 0.0)],
                       lang="en-US")
    assert msg["Subject"] == "MPA-Corpus: new account in no group – hans"
    assert "registered themselves" in _body(msg)
    assert "01.01.1970" not in _body(msg) and "1970-01-01 00:00 UTC" in _body(msg)


# -- a relay that fails --------------------------------------------------------------

def test_a_failing_relay_costs_no_sign_in_and_keeps_the_account(world):
    _signed_in(world["client"], "hans")
    assert world["flush"](fail=ConnectionRefusedError("relay down")) is False
    assert [a.login for a in mail._pending] == ["hans"]
    assert mail._pending[0].attempts == 1
    assert world["flush"]() is True
    assert len(world["sent"]) == 1 and mail._pending == []


def test_it_gives_up_after_the_last_attempt(outbox, monkeypatch, caplog):
    mail._pending.append(mail.NewAccount("hans", "hans", mail.DIRECTORY, 0.0,
                                         attempts=mail.MAX_ATTEMPTS - 1))
    assert outbox["flush"](fail=OSError("no route")) is False
    assert mail._pending == []
    assert "gave up announcing new account(s) hans" in caplog.text


def test_a_sign_in_survives_a_mail_list_that_breaks(world, monkeypatch):
    monkeypatch.setattr(mail, "_pending", None)   # append raises
    _signed_in(world["client"], "hans")


# -- configuration -------------------------------------------------------------------

def test_a_relay_login_never_goes_out_in_the_clear(outbox, monkeypatch):
    monkeypatch.setattr(mail, "SECURITY", "none")
    assert mail.configured()            # a relay in the house on port 25
    monkeypatch.setattr(mail, "USER", "recherche")
    assert not mail.configured()
    assert any("in the clear" in p for p in mail.problems())

    class Relay:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, *a):
            pytest.fail("the password must not be sent")

        def send_message(self, msg):
            pytest.fail("nothing may be sent")

    monkeypatch.setattr(mail.smtplib, "SMTP", Relay)
    with pytest.raises(RuntimeError):
        mail.deliver(mail.compose([mail.NewAccount("hans", "hans", mail.DIRECTORY, 0.0)]))


def test_a_missing_piece_says_what_is_missing(outbox, monkeypatch):
    monkeypatch.setattr(mail, "HOST", "")
    monkeypatch.setattr(mail, "NEW_ACCOUNTS_TO", [])
    monkeypatch.setattr(mail, "SECURITY", "ssl")
    monkeypatch.setattr(mail, "NEW_ACCOUNTS_ON", set())
    found = " ".join(mail.problems())
    assert "MPA_MAIL_HOST" in found and "MPA_MAIL_NEW_ACCOUNTS_TO" in found
    assert "MPA_MAIL_SECURITY" in found and "no way in" in found
    assert not mail.configured()


def test_the_chart_names_the_ways_in(monkeypatch):
    """`on:` is a boolean to YAML 1.1: a values key called that came through
    Helm as `true`, the list as nothing, and nobody would have been
    announced. The chart renders the ways it was given."""
    import shutil
    import subprocess
    from pathlib import Path

    helm = shutil.which("helm") or str(Path.home() / "opt" / "bin" / "helm")
    if not Path(helm).exists():
        pytest.skip("helm is not installed")
    chart = Path(__file__).resolve().parents[3] / "deploy" / "helm" / "mpa-corpus"
    out = subprocess.run(
        [helm, "template", "t", str(chart), "--set", "backend.mail.enabled=true",
         "--set", "s3.accessKey=x", "--set", "s3.secretKey=x"],
        capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip(f"chart does not render standalone: {out.stderr[:200]}")
    assert 'MPA_MAIL_NEW_ACCOUNTS_ON, value: "directory,register"' in out.stdout


def test_starttls_upgrades_before_the_login(outbox, monkeypatch):
    monkeypatch.setattr(mail, "USER", "recherche")
    monkeypatch.setattr(mail, "PASSWORD", "s3cret")
    calls: list[str] = []

    class Relay:
        def __init__(self, host, port, timeout):
            calls.append(f"connect {host}:{port}")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context):
            calls.append("starttls")

        def login(self, user, password):
            calls.append(f"login {user}")

        def send_message(self, msg):
            calls.append("send")

    monkeypatch.setattr(mail.smtplib, "SMTP", Relay)
    mail.deliver(mail.compose([mail.NewAccount("hans", "hans", mail.DIRECTORY, 0.0)]))
    assert calls == ["connect relay.example.org:587", "starttls", "login recherche", "send"]

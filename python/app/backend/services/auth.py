"""Session-based authentication and account management (service layer).

Deliberately minimal and dependency-free (Python stdlib only) — no JWT, no
external hashing library. It uses server-side sessions backed by the index DB
(users/sessions tables, created with the schema in store.db_*), so the same code
runs on SQLite (dev) and Postgres (deploy) through the store seam.

Security choices:
  - Passwords are hashed with PBKDF2-HMAC-SHA256 (600k iterations by default,
    OWASP 2023 guidance), a per-user 16-byte random salt, and an optional
    server-side pepper (MPA_AUTH_PEPPER). The stored value is a self-describing
    string `pbkdf2_sha256$<rounds>$<salt_hex>$<hash_hex>`; verification is
    constant-time (hmac.compare_digest) and transparently re-hashes on login when
    the round count changed.
  - Sessions are opaque random tokens (secrets.token_urlsafe). Only the SHA-256
    of the token is stored, so a DB leak does not hand out live sessions; the raw
    token lives solely in the HttpOnly cookie.
  - The pepper and cookie flags come from the environment (see the module-level
    constants) — in the k8s deploy MPA_AUTH_PEPPER is a Secret and
    MPA_AUTH_COOKIE_SECURE=1 forces the Secure cookie flag.

Since 2026-10-14 the tool requires sign-in for everything but the probe, the
sign-in itself and static assets (`backend.api.gate`): who may read a project is
a property of a person (`backend.data.access`). Self-registration is off unless
MPA_AUTH_ALLOW_REGISTRATION=1 — except for the very first account of an
instance, which becomes its admin; afterwards the global admin creates
accounts (`create_user`). Everything is keyed by the account id.

Two ways in (2026-11-06), each switched on or off on its own: a LOCAL account
with a password kept here (MPA_AUTH_LOCAL, on by default), and a DIRECTORY
account (MPA_AUTH_DIRECTORY, `services.directory`), whose password the
directory checks. A directory account is made at its first sign-in and kept
up to date at every one after; so are the directory groups its person is in,
which are accounts of kind `group` that a group's admins add like a person
(`backend.data.access` counts their members in). A directory account has no
local password (`pw_hash` empty) and is found by its directory id, never by
its name, so a renamed person keeps their account.

A third way in is no way in at all (MPA_AUTH_NONE, 2026-12-03): on a
single-box, air-gapped appliance every request reads as the ONE account of the
installation, resolved from the database and never invented
(`appliance_user`, `user_for_token`). See the constant below for why that is
safe there and nowhere else.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import time
import uuid

from backend.data import connect
from backend.services import directory, mail

_log = logging.getLogger("backend.auth")

# --- Configuration (environment / k8s secrets) -------------------------------
# Server-side pepper mixed into every password hash. Optional but recommended:
# set it as a k8s Secret so a leaked DB alone cannot be brute-forced offline.
# NOTE: changing the pepper invalidates all existing passwords.
PEPPER = os.environ.get("MPA_AUTH_PEPPER", "").encode("utf-8")
# PBKDF2 iteration count. Higher = slower = safer; keep in sync with hardware.
PBKDF2_ROUNDS = int(os.environ.get("MPA_AUTH_PBKDF2_ROUNDS", "600000"))
# Cookie name and lifetime.
COOKIE_NAME = os.environ.get("MPA_AUTH_COOKIE_NAME", "mpa_session")
SESSION_DAYS = int(os.environ.get("MPA_AUTH_SESSION_DAYS", "30"))
# Secure flag: 0 in local dev (plain HTTP), 1 behind TLS in the deploy.
COOKIE_SECURE = os.environ.get("MPA_AUTH_COOKIE_SECURE", "0") == "1"
# The path the session cookie is scoped to: where the page is served
# (`MPA_BASE_PATH`, the same value the frontend image is built with). At the
# root it is "/"; under a path on a host shared with other applications it is
# that path, so the browser does not hand the session to the neighbours.
def cookie_path(base: str | None) -> str:
    """`MPA_BASE_PATH` as a cookie path: "/" or "/mpa-corpus", never a
    trailing slash (a cookie at "/mpa-corpus/" is not sent to "/mpa-corpus")."""
    return "/" + (base or "").strip().strip("/")


COOKIE_PATH = cookie_path(os.environ.get("MPA_BASE_PATH"))
# Open self-service registration. Off by default since 2026-10-14: who sees
# which project is decided per person, and a stranger who could make an account
# would be a person. The first account of an empty instance may always register
# (it becomes the admin); after that the global admin creates accounts.
ALLOW_REGISTRATION = os.environ.get("MPA_AUTH_ALLOW_REGISTRATION", "0") == "1"
# Default admin bootstrapped on startup (see ensure_default_admin). Username
# defaults to "admin"; the account is only created when a password is set and no
# account with that name exists yet — an existing account is never touched.
DEFAULT_ADMIN_USER = os.environ.get("MPA_AUTH_ADMIN_USER", "admin")
DEFAULT_ADMIN_PASSWORD = os.environ.get("MPA_AUTH_ADMIN_PASSWORD", "")
# Let the bootstrapped admin have a password below the minimum — for a local
# development instance and nothing else, where "admin/admin" is the point and
# the corpus is invented (scripts/dev.sh). It applies ONLY to the account
# created here: registration, password changes and every other path keep the
# minimum, so this cannot become a weak password somebody else's account gets.
ALLOW_WEAK_ADMIN = os.environ.get("MPA_AUTH_ALLOW_WEAK_ADMIN", "0") == "1"
# Sign-in with a local account (2026-11-06). Off, no local account signs in —
# its open sessions end too — nobody registers, and the admin creates none.
LOCAL_ENABLED = os.environ.get("MPA_AUTH_LOCAL", "1").strip() == "1"
# NO sign-in at all (2026-12-03): every request is the ONE account of this
# installation, the local person named by MPA_AUTH_ADMIN_USER. For a
# single-box, air-gapped appliance whose real access gate is the machine's own
# login — NEVER on a host anybody else can reach, because without a session
# there is nothing left to check: no cookie, so no CSRF barrier either, every
# admin surface open and the import door no longer asking for its token.
# It takes precedence over MPA_AUTH_LOCAL and MPA_AUTH_DIRECTORY: the gate
# waits for no cookie, `/api/auth/me` always answers, and the page therefore
# never draws the sign-in card. Off by default, and the doctrine that
# everything needs a sign-in holds whenever it is off
# (`test_everything_needs_a_sign_in.py`).
NO_AUTH = os.environ.get("MPA_AUTH_NONE", "0").strip() == "1"

SESSION_TTL_S = SESSION_DAYS * 24 * 3600
# How long a directory sign-in lasts. Without an account of its own in the
# directory the tool cannot ask whether a person was disabled there since;
# a shorter session is how soon that takes effect. Default: as a local one.
DIRECTORY_SESSION_TTL_S = int(float(os.environ.get(
    "MPA_DIRECTORY_SESSION_HOURS", str(SESSION_DAYS * 24))) * 3600)

#: Where an account comes from, and what it is.
LOCAL, DIRECTORY = "local", "directory"
PERSON, GROUP = "person", "group"

_USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
_MIN_PASSWORD = 8


class AuthError(Exception):
    """Domain error with a machine code so the route layer picks the HTTP status
    and the localized message. `code` is one of: taken, invalid_credentials,
    weak_password, bad_username, registration_disabled, wrong_password,
    directory_unavailable, directory_account (a directory account has no
    password here), local_disabled, not_a_person."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --- Password hashing --------------------------------------------------------

def _hash_password(password: str, *, rounds: int | None = None,
                   salt: bytes | None = None) -> str:
    rounds = rounds or PBKDF2_ROUNDS
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", PEPPER + password.encode("utf-8"),
                             salt, rounds)
    return f"pbkdf2_sha256${rounds}${salt.hex()}${dk.hex()}"


def _verify_password(password: str, stored: str) -> tuple[bool, bool]:
    """(ok, needs_rehash). needs_rehash is True when the password is correct but
    was hashed with a different round count than the current setting."""
    try:
        algo, rounds_s, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False, False
        rounds = int(rounds_s)
        salt = bytes.fromhex(salt_hex)
    except (ValueError, AttributeError):
        return False, False
    dk = hashlib.pbkdf2_hmac("sha256", PEPPER + password.encode("utf-8"),
                             salt, rounds)
    ok = hmac.compare_digest(dk.hex(), hash_hex)
    return ok, ok and rounds != PBKDF2_ROUNDS


# --- Sessions ----------------------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _user_public(row) -> dict:
    """The user shape the frontend consumes (see stores/auth.ts)."""
    keys = set(row.keys()) if hasattr(row, "keys") else set()
    source = row["source"] if "source" in keys else LOCAL
    display = row["display_name"] if "display_name" in keys else None
    return {"id": row["id"], "username": row["username"],
            "isAdmin": bool(row["is_admin"]), "source": source or LOCAL,
            "displayName": display or row["username"]}


def methods() -> dict:
    """The ways in the sign-in card offers: a local account, a directory
    account (and what the card calls it), registering."""
    return {"local": LOCAL_ENABLED, "directory": directory.configured(),
            "directoryLabel": directory.LABEL,
            "registration": registration_open()}


def _name_taken(conn, name: str, own_id: str | None = None) -> bool:
    """Whether an account already shows `name` (any case). Local names are
    unique by their login key; a directory account shows its name too, and
    two accounts that look alike in a member list are one too many."""
    return conn.execute(
        "SELECT 1 FROM users WHERE (LOWER(username) = ? OR username_key = ?)"
        " AND id <> ?", (name.lower(), name.lower(), own_id or "")).fetchone() is not None


def _free_name(conn, wanted: str, own_id: str | None = None) -> str:
    """`wanted`, or `wanted#2`, `#3`… where an account already shows it."""
    name = (wanted or "").strip() or "?"
    if not _name_taken(conn, name, own_id):
        return name
    n = 2
    while _name_taken(conn, f"{name}#{n}", own_id):
        n += 1
    return f"{name}#{n}"


# --- Account operations ------------------------------------------------------

def register(username: str, password: str) -> tuple[dict, str]:
    """Create an account and open a session. Returns (user, raw_session_token).
    The first ever account becomes admin (bootstrap) — and may register even
    with registration switched off, or an empty instance could never be
    signed into."""
    if not LOCAL_ENABLED or (not ALLOW_REGISTRATION and not _no_account_yet()):
        raise AuthError("registration_disabled")
    username = (username or "").strip()
    if not _USERNAME_RE.match(username):
        raise AuthError("bad_username")
    if len(password or "") < _MIN_PASSWORD:
        raise AuthError("weak_password")

    key = username.lower()
    conn = connect()
    try:
        if _name_taken(conn, username):
            raise AuthError("taken")
        is_first = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
        uid = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO users (id, username, username_key, pw_hash, is_admin,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, username, key, _hash_password(password), 1 if is_first else 0,
             _iso(_now())))
        _first_into_first_group(conn, uid)
        conn.commit()
        _announce_if_unplaced(conn, uid, mail.REGISTER)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        token = _open_session(conn, uid)
        return _user_public(row), token
    finally:
        conn.close()


def _first_into_first_group(conn, uid: str) -> None:
    """The first account of an instance is the admin of its first group
    (2026-11-06, 2026-11-13). A person reads only in the groups they belong
    to — the global admin too — and a fresh instance makes its first group at
    the first start, before any account exists (`access.ensure_groups`);
    without this its first admin would read nowhere. Nobody after the
    first."""
    from backend.data import access
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] != 1:
        return
    first = conn.execute("SELECT id FROM access_groups ORDER BY id LIMIT 1").fetchone()
    gid = int(first["id"]) if first is not None else None
    if gid is None or conn.execute(
            "SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
            (gid, uid)).fetchone() is not None:
        return
    conn.execute("INSERT INTO group_members (group_id, user_id, role, added_at)"
                 " VALUES (?, ?, ?, ?)", (gid, uid, access.ADMIN, _iso(_now())))


def registration_open() -> bool:
    return LOCAL_ENABLED and (ALLOW_REGISTRATION or _no_account_yet())


def _no_account_yet() -> bool:
    conn = connect()
    try:
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
    finally:
        conn.close()


def create_user(username: str, password: str, is_admin: bool = False) -> dict:
    """An account made by the global admin for somebody else — no session is
    opened, the admin stays who they are. The same rules as registering.
    It joins no group: which projects the person sees is the next decision
    (a group's admins add them), not a side effect of being created."""
    if not LOCAL_ENABLED:
        raise AuthError("local_disabled")
    username = (username or "").strip()
    if not _USERNAME_RE.match(username):
        raise AuthError("bad_username")
    if len(password or "") < _MIN_PASSWORD:
        raise AuthError("weak_password")
    key = username.lower()
    conn = connect()
    try:
        if _name_taken(conn, username):
            raise AuthError("taken")
        uid = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO users (id, username, username_key, pw_hash, is_admin,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, username, key, _hash_password(password), 1 if is_admin else 0,
             _iso(_now())))
        conn.commit()
        row = conn.execute(
            f"SELECT {_ADMIN_COLUMNS} FROM users WHERE id = ?",
            (uid,)).fetchone()
        return _user_admin(row)
    finally:
        conn.close()


def ensure_default_admin() -> None:
    """Bootstrap the configured default admin on startup (idempotent).

    Username/password come from MPA_AUTH_ADMIN_USER (default "admin") and
    MPA_AUTH_ADMIN_PASSWORD. No-op when the password is unset, when the
    credentials fail the same validation as self-registration, or when an
    account with that name already exists — an existing account is NEVER
    touched (no password reset, no admin re-grant). Called from the app
    lifespan; safe to invoke on every start.

    The one exception is MPA_AUTH_ALLOW_WEAK_ADMIN=1, which lets THIS account
    (and only this one) have a password below the minimum. It exists so a local
    development instance can be admin/admin, and it says so in the log every
    time it is used."""
    password = DEFAULT_ADMIN_PASSWORD
    # Without a local sign-in there is normally no local account to make —
    # except on an appliance (MPA_AUTH_NONE), where this account IS the
    # installation's one identity and nothing ever signs in with its password
    # (`appliance_user`). Without this an appliance configured with
    # MPA_AUTH_LOCAL=0 would create no account at all, find none to read as,
    # and refuse every request behind a sign-in card nobody can pass.
    if not password or not (LOCAL_ENABLED or NO_AUTH):
        return
    username = (DEFAULT_ADMIN_USER or "").strip()
    if not _USERNAME_RE.match(username):
        _log.warning("MPA_AUTH_ADMIN_USER '%s' is not a valid username — the"
                     " default admin is not created", username)
        return
    if len(password) < _MIN_PASSWORD:
        if not ALLOW_WEAK_ADMIN:
            _log.warning("MPA_AUTH_ADMIN_PASSWORD too short (< %d characters) —"
                         " the default admin is not created", _MIN_PASSWORD)
            return
        # Loud on purpose, and at every start: an instance that accepts a
        # four-character admin password should say so in its log rather than
        # look like any other.
        _log.warning("MPA_AUTH_ALLOW_WEAK_ADMIN is set — creating admin '%s'"
                     " with a password below the minimum. Development only.",
                     username)

    key = username.lower()
    conn = connect()
    try:
        if _name_taken(conn, username):
            return  # account exists — leave it untouched
        uid = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO users (id, username, username_key, pw_hash, is_admin,"
            " created_at) VALUES (?, ?, ?, ?, 1, ?)",
            (uid, username, key, _hash_password(password), _iso(_now())))
        _first_into_first_group(conn, uid)
        conn.commit()
        _log.info("default admin '%s' created at startup", username)
    finally:
        conn.close()


def login(username: str, password: str,
          method: str | None = None) -> tuple[dict, str]:
    """Verify credentials and open a session. Returns (user, raw_session_token).
    A single generic error (invalid_credentials) for unknown user and wrong
    password alike — no user enumeration through the login path.

    A local account first, where local sign-in is on; then the directory,
    where that is on — so a name that is both a local account and a directory
    login signs in with either password. `directory_unavailable` only when
    the directory was the last way left and no server of it answered.

    `method` is the way the person chose on the card (2026-11-07, one tab
    each): `local` asks only the local accounts, `directory` only the
    directory — a directory password is never tried as a local one, and a
    typo on the local tab costs no attempt against the directory's lockout.
    None (no choice made) tries both as before."""
    if method not in (None, LOCAL, DIRECTORY):
        raise AuthError("invalid_credentials")
    key = (username or "").strip().lower()
    conn = connect()
    try:
        row = None
        if LOCAL_ENABLED and method in (None, LOCAL):
            row = conn.execute(
                "SELECT * FROM users WHERE username_key = ? AND source = ?"
                " AND kind = ?", (key, LOCAL, PERSON)).fetchone()
            if row is not None:
                ok, needs_rehash = _verify_password(password or "", row["pw_hash"])
                if ok:
                    if needs_rehash:
                        conn.execute("UPDATE users SET pw_hash = ? WHERE id = ?",
                                     (_hash_password(password), row["id"]))
                        conn.commit()
                    token = _open_session(conn, row["id"])
                    return _user_public(row), token
        if directory.configured() and method in (None, DIRECTORY):
            try:
                account = directory.authenticate(username, password)
            except directory.DirectoryError as exc:
                if exc.code == "unavailable":
                    raise AuthError("directory_unavailable") from exc
                raise AuthError("invalid_credentials") from exc
            uid = adopt(conn, account)
            token = _open_session(conn, uid, DIRECTORY_SESSION_TTL_S)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            return _user_public(row), token
        if row is None:
            # Spend a hash cycle anyway so timing does not reveal whether the
            # username exists.
            _hash_password(password or "")
        raise AuthError("invalid_credentials")
    finally:
        conn.close()


def _directory_key(kind: str, external_id: str) -> str:
    """The login key of a directory account: never a name anybody types (a
    typed name has no `~`), so a local sign-in cannot find it."""
    return f"~{DIRECTORY}:{kind}:{external_id.lower()}"


def _upsert_directory(conn, kind: str, external_id: str, name: str,
                      display: str, now: str) -> str:
    """The account of a directory person or group, made or brought up to
    date; its id. Found by the directory's id, so a rename is the same
    account with a new name."""
    row = conn.execute(
        "SELECT id, username FROM users WHERE source = ? AND kind = ?"
        " AND external_id = ?", (DIRECTORY, kind, external_id)).fetchone()
    if row is not None:
        uid = row["id"]
        shown = row["username"]
        if shown.split("#", 1)[0].lower() != name.lower():
            shown = _free_name(conn, name, uid)
        conn.execute("UPDATE users SET username = ?, display_name = ?,"
                     " last_seen = ? WHERE id = ?", (shown, display, now, uid))
        return uid
    uid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO users (id, username, username_key, pw_hash, is_admin,"
        " created_at, source, kind, external_id, display_name, last_seen)"
        " VALUES (?, ?, ?, '', 0, ?, ?, ?, ?, ?, ?)",
        (uid, _free_name(conn, name), _directory_key(kind, external_id), now,
         DIRECTORY, kind, external_id, display, now))
    _log.info("directory %s %r seen for the first time", kind, name)
    return uid


def adopt(conn, account: "directory.DirectoryAccount") -> str:
    """Bring a directory sign-in into the accounts: the person, the directory
    groups they are in now, and which of those they are in (replacing what
    the last sign-in said). Returns the person's account id."""
    now = _iso(_now())
    first_time = conn.execute(
        "SELECT 1 FROM users WHERE source = ? AND kind = ? AND external_id = ?",
        (DIRECTORY, PERSON, account.external_id)).fetchone() is None
    uid = _upsert_directory(conn, PERSON, account.external_id, account.login,
                            account.display_name or account.login, now)
    groups = [_upsert_directory(conn, GROUP, g.external_id, g.name, g.name, now)
              for g in account.groups]
    conn.execute("DELETE FROM directory_members WHERE user_id = ?", (uid,))
    for gid in dict.fromkeys(groups):
        conn.execute("INSERT INTO directory_members (group_user_id, user_id,"
                     " seen_at) VALUES (?, ?, ?)", (gid, uid, now))
    if account.login.lower() in directory.ADMIN_LOGINS:
        if conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?"
                        " AND is_admin = 0", (uid,)).rowcount:
            _log.info("directory login %r made a global admin"
                      " (MPA_DIRECTORY_ADMIN_LOGINS)", account.login)
    conn.commit()
    if first_time:
        _announce_if_unplaced(conn, uid, mail.DIRECTORY)
    return uid


def _announce_if_unplaced(conn, uid: str, way: str) -> None:
    """A new account that reads nowhere waits for a group's admin: tell the
    configured addresses (`services.mail`, 2026-11-15). Not a global admin,
    who can add themselves; not one whose directory group already belongs
    somewhere, or who is a guest of a shared project."""
    from backend.data import access
    try:
        row = conn.execute("SELECT username, display_name, is_admin FROM users"
                           " WHERE id = ?", (uid,)).fetchone()
        if row is None or row["is_admin"] or access.contexts(conn, {"id": uid}):
            return
        mail.new_account(row["username"], row["display_name"], way)
    except Exception:   # noqa: BLE001 -- a mail is never worth a failed sign-in
        _log.exception("could not tell anybody about new account %s", uid)


def change_password(user_id: str, current: str, new: str) -> None:
    if len(new or "") < _MIN_PASSWORD:
        raise AuthError("weak_password")
    conn = connect()
    try:
        row = conn.execute(
            "SELECT pw_hash, source FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("invalid_credentials")
        if row["source"] != LOCAL:
            raise AuthError("directory_account")
        ok, _ = _verify_password(current or "", row["pw_hash"])
        if not ok:
            raise AuthError("wrong_password")
        conn.execute("UPDATE users SET pw_hash = ? WHERE id = ?",
                     (_hash_password(new), user_id))
        # Changing the password ends all other sessions of the user; the caller
        # re-issues a fresh session cookie for the current device.
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


# --- User management (admin) -------------------------------------------------
# These back the admin user-management UI. AuthError codes used here:
# user_not_found, last_admin (would leave no admin), cannot_delete_self.

_ADMIN_COLUMNS = ("id, username, is_admin, created_at, source, kind,"
                  " display_name, last_seen")


def _user_admin(row, members: int | None = None) -> dict:
    """The user shape the admin UI consumes — like _user_public plus where the
    account comes from, what it is, and for a directory group how many of
    its members have signed in."""
    out = {"id": row["id"], "username": row["username"],
           "isAdmin": bool(row["is_admin"]), "createdAt": row["created_at"],
           "source": row["source"] or LOCAL, "kind": row["kind"] or PERSON,
           "displayName": row["display_name"] or row["username"],
           "lastSeen": row["last_seen"]}
    if members is not None:
        out["memberCount"] = members
    return out


def list_users() -> list[dict]:
    """All accounts (admin view), oldest first: people, local and from the
    directory, and the directory groups they brought along."""
    conn = connect()
    try:
        counts = {r["group_user_id"]: int(r["n"]) for r in conn.execute(
            "SELECT group_user_id, COUNT(*) AS n FROM directory_members"
            " GROUP BY group_user_id")}
        rows = conn.execute(
            f"SELECT {_ADMIN_COLUMNS} FROM users"
            " ORDER BY created_at, username").fetchall()
        return [_user_admin(r, counts.get(r["id"], 0) if r["kind"] == GROUP else None)
                for r in rows]
    finally:
        conn.close()


def _account_ref(r) -> dict:
    return {"id": r["id"], "username": r["username"],
            "displayName": r["display_name"] or r["username"]}


def user_detail(user_id: str) -> dict:
    """One account as the detail panel of the admin page shows it
    (2026-11-26): the list's shape, the tool's groups it is in, and what the
    directory sign-ins said about it.

    The tool reads the directory only as the person signing in, so who is in
    a directory group is what each person's last sign-in said
    (`directory_members`, replaced by `adopt`), with when that was
    (`seenAt`): a directory group lists the people last seen in it
    (`members`), a directory person the directory groups of their last
    sign-in (`directoryGroups`). The directory is never asked here.

    `groups` are the tool's groups the account is in, directly or — for a
    person — through a directory group (`via`); `role` is the stronger of
    the two, as `access._member` reads it."""
    from backend.data import access
    conn = connect()
    try:
        row = conn.execute(f"SELECT {_ADMIN_COLUMNS} FROM users WHERE id = ?",
                           (user_id,)).fetchone()
        if row is None:
            raise AuthError("user_not_found")
        is_group = row["kind"] == GROUP
        holders = [user_id]
        if is_group:
            members = [{**_account_ref(r), "seenAt": r["seen_at"]} for r in conn.execute(
                "SELECT u.id, u.username, u.display_name, dm.seen_at"
                " FROM directory_members dm JOIN users u ON u.id = dm.user_id"
                " WHERE dm.group_user_id = ? ORDER BY dm.seen_at DESC, u.username",
                (user_id,))]
            out = _user_admin(row, len(members))
            out["members"] = members
        else:
            out = _user_admin(row)
            if row["source"] == DIRECTORY:
                known = [{**_account_ref(r), "seenAt": r["seen_at"]} for r in conn.execute(
                    "SELECT u.id, u.username, u.display_name, dm.seen_at"
                    " FROM directory_members dm JOIN users u ON u.id = dm.group_user_id"
                    " WHERE dm.user_id = ? ORDER BY u.username", (user_id,))]
                out["directoryGroups"] = known
                holders += [g["id"] for g in known]
        through = {g["id"]: g for g in out.get("directoryGroups", [])}
        groups: dict[int, dict] = {}
        marks = ",".join("?" * len(holders))
        for r in conn.execute(
                "SELECT m.group_id, m.user_id, m.role, g.name FROM group_members m"
                f" JOIN access_groups g ON g.id = m.group_id WHERE m.user_id IN ({marks})",
                holders):
            entry = groups.setdefault(int(r["group_id"]), {
                "id": int(r["group_id"]), "name": r["name"], "role": None,
                "direct": None, "via": []})
            if r["user_id"] == user_id:
                entry["direct"] = r["role"]
            else:
                via = through[r["user_id"]]
                entry["via"].append({"id": via["id"], "username": via["username"],
                                     "role": r["role"]})
            entry["role"] = access._best([entry["role"], r["role"]])
        out["groups"] = sorted(groups.values(), key=lambda g: (g["name"].lower(), g["id"]))
        return out
    finally:
        conn.close()


def _admin_count(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM users WHERE is_admin = 1").fetchone()[0]


def set_admin(user_id: str, is_admin: bool) -> dict:
    """Grant/revoke admin. Refuses to demote the last remaining admin."""
    conn = connect()
    try:
        row = conn.execute(
            f"SELECT {_ADMIN_COLUMNS} FROM users WHERE id = ?",
            (user_id,)).fetchone()
        if row is None:
            raise AuthError("user_not_found")
        if row["kind"] != PERSON:
            # A directory group stands for whoever is in it: global admin is
            # a person's, granted one by one.
            raise AuthError("not_a_person")
        if not is_admin and row["is_admin"] and _admin_count(conn) <= 1:
            raise AuthError("last_admin")
        conn.execute("UPDATE users SET is_admin = ? WHERE id = ?",
                     (1 if is_admin else 0, user_id))
        conn.commit()
        row = conn.execute(
            f"SELECT {_ADMIN_COLUMNS} FROM users WHERE id = ?",
            (user_id,)).fetchone()
        return _user_admin(row)
    finally:
        conn.close()


def delete_user(user_id: str, *, acting_user_id: str | None = None) -> None:
    """Delete an account and its dependent rows (sessions, chats, group
    memberships and shares). Refuses to
    delete the last admin or the acting admin themselves (avoids locking oneself
    out mid-session; another admin can remove the account instead)."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("user_not_found")
        if acting_user_id is not None and user_id == acting_user_id:
            raise AuthError("cannot_delete_self")
        if row["is_admin"] and _admin_count(conn) <= 1:
            raise AuthError("last_admin")
        # No DB-level cascade (SQLite runs without enforced FKs here) — remove the
        # dependents explicitly: chat messages, chats, sessions, then the user.
        conn.execute("DELETE FROM chat_messages WHERE chat_id IN"
                     " (SELECT id FROM chats WHERE user_id = ?)", (user_id,))
        conn.execute("DELETE FROM chats WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        # Out of every group and every share as well: an id that is gone must
        # not stand in a member list, and must grant nothing should it ever be
        # handed out again.
        from backend.data import access
        access.forget_user(conn, user_id)
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def _open_session(conn, user_id: str, ttl_s: int | None = None) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at)"
        " VALUES (?, ?, ?, ?)",
        (_token_hash(token), user_id, _iso(now),
         _iso(now + (SESSION_TTL_S if ttl_s is None else ttl_s))))
    conn.commit()
    return token


def appliance_user() -> dict | None:
    """The one account an installation without a sign-in reads as (NO_AUTH).

    A REAL `users` row and not a made-up identity: which group a request reads
    in, which projects it sees, whose chats these are — all of that hangs on
    `users.id` (`access.current_group`, `access.visible_projects`,
    `group_context`, `chats.user_id`). An invented id would point at nothing
    and leave the page on its "you are in no group" notice. The row is the one
    `ensure_default_admin` makes at the first start, which
    `_first_into_first_group` makes the admin of the first group.

    None means that account is missing — then nothing answers, which is the
    honest outcome and not a hole. It is logged loudly for that reason.
    """
    key = (DEFAULT_ADMIN_USER or "").strip().lower()
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username_key = ? AND kind = ?",
            (key, PERSON)).fetchone()
    finally:
        conn.close()
    if row is None:
        _log.error("MPA_AUTH_NONE is set but there is no account '%s' — every"
                   " request is refused. Check MPA_AUTH_ADMIN_USER and that"
                   " the first start created that account.", key)
        return None
    return _user_public(row)


def user_for_token(token: str | None) -> dict | None:
    """Resolve the session cookie to a user, or None. Expired sessions are
    swept opportunistically."""
    # No sign-in at all: the cookie decides nothing, there is one person. This
    # is the single seam — the gate, `/api/auth/me`, `deps.optional_user` and
    # the import door all resolve who is asking through here.
    if NO_AUTH:
        return appliance_user()
    if not token:
        return None
    conn = connect()
    try:
        th = _token_hash(token)
        now_iso = _iso(_now())
        row = conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id"
            " WHERE s.token_hash = ? AND s.expires_at > ?", (th, now_iso)
        ).fetchone()
        if row is None:
            # Drop the stale row if the token exists but is expired.
            conn.execute("DELETE FROM sessions WHERE token_hash = ? AND"
                         " expires_at <= ?", (th, now_iso))
            conn.commit()
            return None
        # A way in that was switched off ends the sessions it opened; a
        # directory group never had one.
        if row["kind"] != PERSON \
                or (row["source"] == LOCAL and not LOCAL_ENABLED) \
                or (row["source"] == DIRECTORY and not directory.configured()):
            return None
        return _user_public(row)
    finally:
        conn.close()


def logout(token: str | None) -> None:
    if not token:
        return
    conn = connect()
    try:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?",
                     (_token_hash(token),))
        conn.commit()
    finally:
        conn.close()

"""Sign-in against a directory: Active Directory, or any LDAP server (2026-11-06).

A person signs in with the name and password they use at work. The password
is checked by binding to the directory as that person: the tool keeps no copy
of it and needs no account of its own in the directory. Bound as the person,
it then reads two things: their own entry (a stable id, the login name, a
display name) and the directory groups they belong to. That is all it learns
about the directory, and it learns it one sign-in at a time: there is no
service account, so nobody is known before they have signed in once.

Everything about the directory is configuration (`MPA_DIRECTORY_*`): where it
is, how a typed name becomes a bind identity, where entries are found and
which attributes say what. The defaults are Active Directory's attribute names
and a nested group search, and every one of them can be set otherwise for
another LDAP server.

Safety rules that are not configuration:

* An empty password is refused before anything is sent. An LDAP simple bind
  with a name and no password is an *unauthenticated* bind, which many
  servers answer with success.
* A typed name is checked against the characters a filter or a DN could be
  bent with, and escaped where it goes into one.
* Passwords never travel in the clear: an `ldap://` URL needs StartTLS
  (`MPA_DIRECTORY_START_TLS=1`) unless `MPA_DIRECTORY_ALLOW_PLAIN=1` says
  otherwise, which is for a test directory and logs a warning.
"""
from __future__ import annotations

import logging
import os
import re
import ssl
import uuid
from dataclasses import dataclass, field
from typing import Callable

_log = logging.getLogger("backend.directory")


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip() == "1"


def _text(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# --- Configuration -------------------------------------------------------------

#: Sign-in against the directory at all.
ENABLED = _flag("MPA_AUTH_DIRECTORY", "0")
#: The servers, tried in order: `ldaps://dc1.example.loc:636,ldaps://dc2…`.
URLS = [u.strip() for u in _text("MPA_DIRECTORY_URLS").split(",") if u.strip()]
#: The CA certificate (PEM file) the servers' certificates are checked
#: against; empty = the system's CAs.
CA_FILE = _text("MPA_DIRECTORY_CA_FILE")
#: Check the server certificate. Off only for a test directory.
TLS_VERIFY = _flag("MPA_DIRECTORY_TLS_VERIFY", "1")
#: Upgrade an `ldap://` connection with StartTLS before the bind.
START_TLS = _flag("MPA_DIRECTORY_START_TLS", "0")
#: Allow a bind over an unencrypted connection (a test directory only).
ALLOW_PLAIN = _flag("MPA_DIRECTORY_ALLOW_PLAIN", "0")
#: How a typed name becomes the identity bound with: `{login}@example.loc`
#: (a UPN), `EXAMPLE\\{login}`, or a DN such as `uid={login},ou=people,…`.
BIND = _text("MPA_DIRECTORY_BIND")
#: Where a person's own entry is searched.
BASE_DN = _text("MPA_DIRECTORY_BASE_DN")
#: Their own entry; `{login}` is the typed name, escaped.
USER_FILTER = _text("MPA_DIRECTORY_USER_FILTER",
                    "(&(objectClass=user)(sAMAccountName={login}))")
#: Their directory groups; `{dn}` is their entry's DN, `{login}` the typed
#: name, both escaped. The default asks Active Directory for every group they
#: are in, nested ones included. Empty = no directory groups.
GROUP_FILTER = os.environ.get(
    "MPA_DIRECTORY_GROUP_FILTER",
    "(&(objectClass=group)(member:1.2.840.113556.1.4.1941:={dn}))").strip()
#: Where directory groups are searched; empty = `BASE_DN`. Narrowed to one
#: organisational unit, only the groups kept there come into the tool.
GROUP_BASE_DN = _text("MPA_DIRECTORY_GROUP_BASE_DN")
#: Attributes: a person's stable id, login name and display name; a group's
#: stable id and name.
ID_ATTR = _text("MPA_DIRECTORY_ID_ATTR", "objectGUID")
LOGIN_ATTR = _text("MPA_DIRECTORY_LOGIN_ATTR", "sAMAccountName")
NAME_ATTR = _text("MPA_DIRECTORY_NAME_ATTR", "displayName")
GROUP_ID_ATTR = _text("MPA_DIRECTORY_GROUP_ID_ATTR", "objectGUID")
GROUP_NAME_ATTR = _text("MPA_DIRECTORY_GROUP_NAME_ATTR", "cn")
#: The most directory groups taken over at one sign-in.
MAX_GROUPS = int(_text("MPA_DIRECTORY_MAX_GROUPS", "1000") or "1000")
#: Connect and answer timeout per server, seconds.
TIMEOUT_S = float(_text("MPA_DIRECTORY_TIMEOUT_S", "10") or "10")
#: The same timeout as WHOLE SECONDS, for `receive_timeout`.
#:
#: Not a style choice: on anything but Windows, ldap3 passes this value to
#: `struct.pack('LL', ...)` for SO_RCVTIMEO
#: (ldap3/strategy/base.py: `pack('LL', self.connection.receive_timeout, 0)`),
#: and pack refuses a float with "required argument is not an integer". The
#: exception is raised while the socket is being opened, so ldap3 re-raises it
#: from its own exception history and the bind never reaches the server: every
#: sign-in became a 500, which reads exactly like a broken directory rather
#: than a wrong type one frame down. A float here therefore cannot work at
#: all, whatever it is set to.
#:
#: At least one second, because SO_RCVTIMEO of zero means "no timeout": a
#: sub-second setting rounded down to 0 would make a silent server hang the
#: sign-in forever instead of failing after ten seconds.
RECEIVE_TIMEOUT_S = max(1, round(TIMEOUT_S))
#: What the sign-in card calls the directory account ("Ihr Windows-Konto");
#: empty = it says nothing beyond the form.
LABEL = _text("MPA_DIRECTORY_LABEL")
#: Directory logins made global admins when they sign in (comma-separated,
#: any case). Granted, never taken away: for an installation without local
#: sign-in, whose first admin can be nobody else.
ADMIN_LOGINS = {n.strip().lower() for n in _text("MPA_DIRECTORY_ADMIN_LOGINS").split(",")
                if n.strip()}

#: Characters a typed name may not contain: they could change the meaning of
#: a filter, a DN or a `DOMAIN\\name`, or are whitespace and controls.
_BAD_LOGIN = re.compile(r'[\x00-\x20"/\\\[\]:;|=,+*?<>()]')
_MAX_LOGIN = 256


class DirectoryError(Exception):
    """`code`: invalid_credentials (wrong name or password, or a name the
    directory has no single entry for), unavailable (no server answered),
    not_configured."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DirectoryGroup:
    external_id: str
    name: str


@dataclass(frozen=True)
class DirectoryAccount:
    external_id: str
    login: str
    display_name: str
    groups: tuple[DirectoryGroup, ...] = field(default=())


def configured() -> bool:
    """Whether directory sign-in is switched on and has what it needs. A
    configuration that would send passwords in the clear is not one."""
    if not ENABLED:
        return False
    if not (URLS and BIND and BASE_DN):
        _log.error("MPA_AUTH_DIRECTORY=1 but MPA_DIRECTORY_URLS, _BIND or"
                   " _BASE_DN is empty — directory sign-in is off")
        return False
    plain = [u for u in URLS if not u.lower().startswith("ldaps://")]
    if plain and not START_TLS and not ALLOW_PLAIN:
        _log.error("directory URL(s) %s are not ldaps:// and StartTLS is off —"
                   " passwords would travel in the clear; directory sign-in is"
                   " off (MPA_DIRECTORY_START_TLS=1, or MPA_DIRECTORY_ALLOW_PLAIN=1"
                   " for a test directory)", ", ".join(plain))
        return False
    return True


def valid_login(login: str) -> bool:
    login = login or ""
    return 0 < len(login) <= _MAX_LOGIN and not _BAD_LOGIN.search(login)


def bind_identity(login: str) -> str:
    """The identity bound with for `login` (`BIND`). A DN template gets the
    name escaped as an RDN value."""
    if "=" in BIND:
        from ldap3.utils.dn import escape_rdn
        return BIND.replace("{login}", escape_rdn(login))
    return BIND.replace("{login}", login)


def ident(raw: bytes | str | None) -> str:
    """A stable id as text: Active Directory's 16-byte objectGUID in the form
    AD itself prints, anything else as its text."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip().lower()
    if len(raw) == 16:
        return str(uuid.UUID(bytes_le=bytes(raw)))
    return bytes(raw).decode("utf-8", errors="replace").strip().lower()


def _first(entry: dict, name: str) -> bytes | None:
    """The first raw value of an attribute, matched case-insensitively."""
    raw = entry.get("raw_attributes") or {}
    for key, values in raw.items():
        if key.lower() == name.lower() and values:
            return values[0]
    return None


def _as_text(raw: bytes | str | None) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    return bytes(raw).decode("utf-8", errors="replace").strip()


Connect = Callable[[str, str], object]


def _connection(identity: str, password: str):
    """A connection to the first server that answers, not yet bound."""
    from ldap3 import (FIRST, NONE, SIMPLE, Connection, Server, ServerPool,
                       Tls)

    tls = Tls(validate=ssl.CERT_REQUIRED if TLS_VERIFY else ssl.CERT_NONE,
              ca_certs_file=CA_FILE or None)
    servers = [Server(url, get_info=NONE, connect_timeout=TIMEOUT_S, tls=tls)
               for url in URLS]
    pool = ServerPool(servers, FIRST, active=1, exhaust=False)
    return Connection(pool, user=identity, password=password,
                      authentication=SIMPLE, read_only=True,
                      receive_timeout=RECEIVE_TIMEOUT_S, raise_exceptions=False)


def _entries(conn) -> list[dict]:
    return [r for r in (getattr(conn, "response", None) or [])
            if r.get("type") == "searchResEntry"]


def _bind(conn) -> None:
    """Open (with StartTLS where configured) and bind; raises DirectoryError."""
    from ldap3.core.exceptions import LDAPException

    try:
        if START_TLS:
            conn.open()
            conn.start_tls()
        bound = conn.bind()
    except LDAPException as exc:
        _log.warning("directory: no server answered (%s)", exc)
        raise DirectoryError("unavailable") from exc
    if not bound:
        result = getattr(conn, "result", None) or {}
        if result.get("result") == 49:      # invalidCredentials
            raise DirectoryError("invalid_credentials")
        _log.warning("directory: bind refused for a sign-in (%s: %s)",
                     result.get("description"), result.get("message"))
        raise DirectoryError("unavailable")


def _person_entry(conn, safe: str) -> dict:
    """The one entry the bound sign-in names; raises DirectoryError."""
    from ldap3 import SUBTREE

    conn.search(BASE_DN, USER_FILTER.replace("{login}", safe), SUBTREE,
                attributes=[ID_ATTR, LOGIN_ATTR, NAME_ATTR], size_limit=2)
    found = _entries(conn)
    if len(found) != 1:
        # Bound, but no single entry for the name: the bind template and
        # the user filter do not describe the same person. Not a sign-in.
        _log.warning("directory: %d entries for a bound sign-in — check"
                     " MPA_DIRECTORY_BIND and MPA_DIRECTORY_USER_FILTER",
                     len(found))
        raise DirectoryError("invalid_credentials")
    return found[0]


def _groups_of(conn, entry: dict, safe: str) -> list[DirectoryGroup]:
    """The directory groups of the person behind `entry` (at most MAX_GROUPS)."""
    from ldap3 import SUBTREE
    from ldap3.utils.conv import escape_filter_chars

    groups: list[DirectoryGroup] = []
    if not GROUP_FILTER:
        return groups
    flt = (GROUP_FILTER.replace("{dn}", escape_filter_chars(entry["dn"]))
           .replace("{login}", safe))
    for group in conn.extend.standard.paged_search(
            GROUP_BASE_DN or BASE_DN, flt, SUBTREE,
            attributes=[GROUP_ID_ATTR, GROUP_NAME_ATTR],
            paged_size=500, generator=True):
        if group.get("type") != "searchResEntry":
            continue
        gid = ident(_first(group, GROUP_ID_ATTR))
        name = _as_text(_first(group, GROUP_NAME_ATTR))
        if gid and name:
            groups.append(DirectoryGroup(gid, name))
        if len(groups) >= MAX_GROUPS:
            _log.warning("directory: more than %d groups for one person —"
                         " the rest is not taken over"
                         " (MPA_DIRECTORY_GROUP_BASE_DN narrows them)",
                         MAX_GROUPS)
            break
    return groups


def authenticate(login: str, password: str, *,
                 connect: Connect | None = None) -> DirectoryAccount:
    """Bind as `login` with `password` and read who that is and which
    directory groups they are in. Raises DirectoryError."""
    from ldap3.core.exceptions import LDAPException
    from ldap3.utils.conv import escape_filter_chars

    if connect is None and not configured():
        raise DirectoryError("not_configured")
    login = (login or "").strip()
    # No password is an unauthenticated bind, which a server may answer with
    # success: refused here, before anything is sent.
    if not password or not valid_login(login):
        raise DirectoryError("invalid_credentials")
    conn = (connect or _connection)(bind_identity(login), password)
    try:
        _bind(conn)
        safe = escape_filter_chars(login)
        entry = _person_entry(conn, safe)
        external_id = ident(_first(entry, ID_ATTR))
        if not external_id:
            _log.warning("directory: the entry has no %s", ID_ATTR)
            raise DirectoryError("invalid_credentials")
        account_login = _as_text(_first(entry, LOGIN_ATTR)) or login
        display = _as_text(_first(entry, NAME_ATTR)) or account_login
        groups = _groups_of(conn, entry, safe)
        return DirectoryAccount(external_id, account_login, display,
                                tuple(sorted(set(groups), key=lambda g: g.name.lower())))
    except LDAPException as exc:
        _log.warning("directory: a search failed after the bind (%s)", exc)
        raise DirectoryError("unavailable") from exc
    finally:
        try:
            conn.unbind()
        except Exception:   # noqa: BLE001 -- closing is best effort
            pass


__all__ = ["ADMIN_LOGINS", "DirectoryAccount", "DirectoryError", "DirectoryGroup",
           "ENABLED", "LABEL", "authenticate", "bind_identity", "configured",
           "ident", "valid_login"]

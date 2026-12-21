"""Who sees which project, and who may change it (2026-10-14).

The tool serves several departments from one corpus. A **group** holds
projects; its members read them and chat about them, its admins change them
(create, upload, rename, delete, share). A **share** hands one project to one
more person or one more group, read or write — the department-crossing case,
without a general access-control list. The global admin (`users.is_admin`)
sees and changes everything; the machine that derives the corpus (pipelines,
runs, the scheduler) knows nothing of groups and analyses everything.

Everything is keyed by user id, never by a name: a name can be registered
again, an id cannot, and the identity provider that is coming can take the
memberships over as claims.

Two halves live here:

* **Visibility** — `visible_projects` says which projects a person may read,
  as a list of ids or `None` for everything. It is carried two ways, and the
  first that answers wins:
    1. the request's `Viewer` (a context variable the gate sets for every
       `/api` request, `backend.api.gate`), so every query a route makes
       inside its request is the asker's;
    2. the filter dict of an agent turn (`VISIBLE`), set by the engine at the
       turn's start, so a swarm worker on its own thread reads as its person.
  Neither present is a caller outside any request — the scheduler, the eval
  worker, a command-line tool — and sees everything. `holdings_sql` turns the
  answer into the one clause every reader uses.
* **Permissions** — `project_role` says what a person may do to a project.

A person reads in ONE group at a time (2026-10-15): the main page — the
holdings, search, the agent — never reads across groups, and most people are
in one. `current_group` is that group (stored per account in
`group_context`, else the first they may enter), and `visible_projects` is
the projects of that group plus the ones shared into it. The global admin is
bound the same way, and since 2026-11-06 reads only in the groups they are a
member of, like everybody: administering every group (`group_role`) is not
reading in it. Only `anywhere=True` asks across every group, for the doors
that say where a thing lives rather than show it. Somebody in no group reads
in none and sees nothing — the page says so.

A member is a person in `group_members`, or a person in a DIRECTORY GROUP
that is (2026-11-06): a directory group is an account of kind `group`, added
like a person, and `directory_members` says who was in it at their last
sign-in (`services.auth.adopt`). Every membership question below asks
through `_member`, so the two count the same everywhere; where a person is
in a group both ways, the stronger role wins.

The private chat-uploads project is outside both: its files belong to the
person who put them into a chat (`services.corpus.uploads`).
"""
from __future__ import annotations

import contextvars
import logging
import time
from dataclasses import dataclass, field

_log = logging.getLogger("backend.access")

#: The `app_settings` key the retired default group was kept under (until
#: 2026-11-13). Read once, by `ensure_groups`, to turn that group into an
#: ordinary one; nothing else knows it.
RETIRED_DEFAULT_SETTING = "default_group_id"

MEMBER, ADMIN = "member", "admin"
GROUP_ROLES = (MEMBER, ADMIN)
#: The role of a person in a group they are no member of, but one of whose
#: projects is shared with them in person: they may read in that group, and
#: see only what is shared with them there.
GUEST = "guest"
READ, WRITE = "read", "write"
SHARE_ROLES = (READ, WRITE)

#: What a person may do to a project, weakest first. `manage` is the project
#: itself (rename, delete, scope, share, move to another group): the global
#: admin and the admins of its group. `write` is its files: those two, and a
#: write share. `read` is everybody else who sees it.
LEVELS = ("read", "write", "manage")

#: The key a turn's visible projects travel under in a filter dict. Set by the
#: engine and never taken from a client (`strip_trusted`).
VISIBLE = "_visible"
#: The key a turn's group travels under in a filter dict, beside `VISIBLE`:
#: the group its person reads in, whose analysis it reads (2026-10-15).
GROUP = "_group"
#: `VISIBLE` for "every project" — the global admin, or a trusted caller.
EVERYTHING = "*"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _member(column: str = "m.user_id") -> str:
    """The condition that `column` (a member's account) is the person asked
    about or a directory group they are in. Takes the person's id twice."""
    return (f"({column} = ? OR {column} IN (SELECT dm.group_user_id"
            f" FROM directory_members dm WHERE dm.user_id = ?))")


def _best(roles) -> str | None:
    """The stronger of the roles a person holds in one group."""
    roles = [r for r in roles if r]
    if not roles:
        return None
    return ADMIN if ADMIN in roles else roles[0]


# --- the asker --------------------------------------------------------------

@dataclass
class Viewer:
    """Who a request reads as. `user` is the session user (None: nobody
    signed in, who sees no project); `unrestricted` is a plugin presenting its
    secret, which analyses the files and reads every one of them."""
    user: dict | None
    unrestricted: bool = False
    _projects: list[int] | None = field(default=None, repr=False)
    _group: int | None = field(default=None, repr=False)
    _resolved: bool = field(default=False, repr=False)

    def _resolve(self) -> None:
        if self._resolved:
            return
        from backend.data import connect
        conn = connect()
        try:
            self._group = current_group(conn, self.user)
            self._projects = visible_projects(conn, self.user, self._group)
        finally:
            conn.close()
        self._resolved = True

    def projects(self) -> list[int] | None:
        """The visible project ids (None = all), asked once per request."""
        if self.unrestricted:
            return None
        self._resolve()
        return self._projects

    def group(self) -> int | None:
        """The group the asker reads in; None for a plugin or nobody."""
        if self.unrestricted:
            return None
        self._resolve()
        return self._group


_VIEWER: contextvars.ContextVar[Viewer | None] = contextvars.ContextVar(
    "access_viewer", default=None)


def view_as(viewer: Viewer | None):
    """Make `viewer` the asker of everything that runs in this context; the
    token goes back to `reset`."""
    return _VIEWER.set(viewer)


def reset(token) -> None:
    _VIEWER.reset(token)


def current() -> Viewer | None:
    return _VIEWER.get()


def visible_of(filters: dict | None = None) -> list[int] | None:
    """The projects whoever is asking may read: None = every one.

    The request's viewer first, then what a turn carries in its filters,
    then nobody to ask (a background caller) — see the module doc."""
    viewer = _VIEWER.get()
    if viewer is not None:
        return viewer.projects()
    carried = (filters or {}).get(VISIBLE)
    if carried is None or carried == EVERYTHING:
        return None
    return sorted({int(i) for i in carried})


def group_carried_for(user: dict | None) -> int | None:
    """`GROUP` for a turn run for `user`: the request's group where there is a
    request, else the user's own."""
    viewer = _VIEWER.get()
    if viewer is not None:
        return viewer.group()
    if user is None:
        return None
    from backend.data import connect
    conn = connect()
    try:
        full = _full_user(conn, user)
        return current_group(conn, full) if full is not None else None
    finally:
        conn.close()


def carried_for(user: dict | None) -> list[int] | str:
    """`VISIBLE` for a turn run for `user`: the request's answer where there is
    a request, else the user's own. No user outside a request is a trusted
    caller (the eval worker) and reads everything."""
    viewer = _VIEWER.get()
    if viewer is not None:
        found = viewer.projects()
    elif user is None:
        return EVERYTHING
    else:
        from backend.data import connect
        conn = connect()
        try:
            found = visible_projects(conn, _full_user(conn, user))
        finally:
            conn.close()
    return EVERYTHING if found is None else list(found)


def _full_user(conn, user: dict) -> dict | None:
    """A user as a turn keeps it (id and name) with its admin flag read back."""
    row = conn.execute("SELECT id, username, is_admin FROM users WHERE id = ?",
                       (str(user.get("id") or ""),)).fetchone()
    if row is None:
        return None
    return {"id": row["id"], "username": row["username"],
            "isAdmin": bool(row["is_admin"])}


def strip_trusted(filters: dict | None) -> dict | None:
    """A client's filter dict without the keys only the server may set."""
    if not filters or not ({VISIBLE, GROUP} & set(filters)):
        return filters
    return {k: v for k, v in filters.items() if k not in (VISIBLE, GROUP)}


# --- the groups at the start ---------------------------------------------------

def ensure_groups(conn, first_name: str = "Allgemein") -> int | None:
    """What every start makes sure of — idempotent. There is no default group
    (2026-11-13): every group is an ordinary one, and the standard pipeline is
    the installation's, not a group's (`domain_scope`).

    * An instance that still has the retired default group turns it into an
      ordinary group: what it held without saying so (projects and chats with
      no group) is written to it, its research prompts move from the bare key
      to its own, and the setting goes. Its members, its projects and what it
      reads stay exactly as they were — it has no pipeline of its own, so it
      inherits the standard pipeline like every other group without one.
    * A fresh instance — no group and no account — gets a first group, so its
      first admin has somewhere to read (`auth._first_into_first_group`). It
      is ordinary from the first moment: deletable, renamable, inheriting.

    Returns the group made or migrated, None when there was nothing to do."""
    made = _retire_default_group(conn)
    if made is None and conn.execute(
            "SELECT 1 FROM access_groups LIMIT 1").fetchone() is None \
            and conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None:
        cur = conn.execute(
            "INSERT INTO access_groups (name, description, created_at)"
            " VALUES (?, NULL, ?)", (first_name, _now()))
        made = int(cur.lastrowid)
        _log.info("first group %r made on a fresh instance", first_name)
    conn.commit()
    return made


def _retire_default_group(conn) -> int | None:
    """Turn the retired default group into an ordinary one (2026-11-13)."""
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?",
                       (RETIRED_DEFAULT_SETTING,)).fetchone()
    if row is None:
        return None
    raw = str(row["value"] or "")
    gid = int(raw) if raw.isdigit() else None
    if gid is not None and conn.execute(
            "SELECT 1 FROM access_groups WHERE id = ?", (gid,)).fetchone() is None:
        gid = None
    if gid is not None:
        projects = conn.execute(
            "UPDATE projects SET group_id = ? WHERE group_id IS NULL"
            " AND private = 0", (gid,)).rowcount
        chats = conn.execute("UPDATE chats SET group_id = ? WHERE group_id IS NULL",
                             (gid,)).rowcount
        # Its prompts were the domain None's, which is the installation's now:
        # they move to the group's own key, unless it somehow has one.
        # (`research_prompts.SETTING`; the data layer imports no service).
        prompts = "research_prompts"
        bare = conn.execute("SELECT value FROM app_settings WHERE key = ?",
                            (prompts,)).fetchone()
        if bare is not None:
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value)"
                         " VALUES (?, ?)", (f"{prompts}@{gid}", bare["value"]))
            conn.execute("DELETE FROM app_settings WHERE key = ?", (prompts,))
        _log.info("default group %s is an ordinary group now: %d project(s) and"
                  " %d chat(s) written to it", gid, projects, chats)
    conn.execute("DELETE FROM app_settings WHERE key = ?",
                 (RETIRED_DEFAULT_SETTING,))
    return gid


def group_for_new_project(conn, wanted: int | None,
                          user: dict | None = None) -> int | None:
    """The group a new project goes into: the one named, else the one its
    maker reads in. None: no group is known, and the project is not made —
    a project always names its group (2026-11-13)."""
    if wanted is not None:
        return int(wanted)
    if user is not None:
        return current_group(conn, user)
    return None


def group_by_name(conn, name: str | None) -> int | None:
    name = (name or "").strip()
    if not name:
        return None
    row = conn.execute("SELECT id FROM access_groups WHERE name = ?",
                       (name,)).fetchone()
    if row is None:
        row = conn.execute("SELECT id FROM access_groups"
                           " WHERE LOWER(name) = LOWER(?)", (name,)).fetchone()
    return int(row["id"]) if row is not None else None


# --- visibility -------------------------------------------------------------

def _is_admin(user: dict | None) -> bool:
    return bool(user and (user.get("isAdmin") or user.get("is_admin")))


def visible_projects(conn, user: dict | None, group_id: int | None = None,
                     *, anywhere: bool = False) -> list[int] | None:
    """The ids of the projects `user` may read; None = every one.

    In one group (`group_id`, else their `current_group`): its projects for
    its members, guests only what is shared with them in person, and to its
    members also the projects shared into it. The global admin reads as what
    they are a member of (2026-11-06). Nobody signed in sees none.

    `anywhere=True` is the union over every group they may enter — None for
    the global admin — for the doors that find out where a thing lives. The
    private chat uploads are not a project anybody sees (`uploads`)."""
    if user is None:
        return []
    uid = str(user.get("id") or "")
    if anywhere:
        return None if _is_admin(user) else _visible_anywhere(conn, uid)
    if not uid and not _is_admin(user):
        return []
    group = group_id if group_id is not None else current_group(conn, user)
    if group is None:
        # No group to read in: nobody's — except the global admin's on an
        # instance with no group at all yet, who reads everything.
        if _is_admin(user) and conn.execute(
                "SELECT 1 FROM access_groups LIMIT 1").fetchone() is None:
            return None
        return []
    inside = conn.execute(
        f"SELECT 1 FROM group_members m WHERE m.group_id = ? AND {_member()}",
        (int(group), uid, uid)).fetchone() is not None
    in_person = ("p.id IN (SELECT s.project_id FROM project_shares s"
                 f" WHERE {_member('s.user_id')})")
    if inside:
        where = ("p.group_id = ? OR p.id IN (SELECT"
                 " s.project_id FROM project_shares s WHERE s.group_id = ?)")
        params: tuple = (int(group), int(group))
    else:
        where = f"p.group_id = ? AND {in_person}"
        params = (int(group), uid, uid)
    rows = conn.execute(
        f"SELECT p.id FROM projects p WHERE p.private = 0 AND ({where})"
        " ORDER BY p.id", params).fetchall()
    return [int(r["id"]) for r in rows]


def _visible_anywhere(conn, uid: str) -> list[int]:
    if not uid:
        return []
    rows = conn.execute(
        f"""SELECT p.id FROM projects p
           WHERE p.private = 0 AND (
             p.group_id IN
               (SELECT m.group_id FROM group_members m WHERE {_member()})
             OR p.id IN (SELECT s.project_id FROM project_shares s
                         WHERE {_member('s.user_id')})
             OR p.id IN (SELECT s.project_id FROM project_shares s
                         JOIN group_members m ON m.group_id = s.group_id
                         WHERE {_member()}))
           ORDER BY p.id""",
        (uid, uid, uid, uid, uid, uid)).fetchall()
    return [int(r["id"]) for r in rows]


# --- a group's analysis: its domain ------------------------------------------
#
# A group analyses its holdings with pipelines of its own (2026-10-15: "the
# groups should be able to modify the analysis pipelines, as their content
# might differ drastically"). The engine knows that as a DOMAIN
# (`mpa_corpus.domains`): every group is the domain of its id, and the domain
# None is the INSTALLATION's — the standard pipeline, which belongs to no group
# (2026-11-13) and analyses every group that has no pipeline of its own. The
# global admin alone manages it (`deps.require_machine`: no group answers for
# it).


def own_domain_of_group(conn, group_id: int | None) -> int | None:
    """The domain a group's OWN pipelines and settings live in: the group's
    id, whether it has a pipeline or not; None for no group. What manages a
    group's analysis asks this (the editor's list, its prompts, making its
    own pipeline); what READS asks `domain_of_group`."""
    return None if group_id is None else int(group_id)


def inherits(conn, group_id: int | None) -> bool:
    """Whether a group analyses with the STANDARD pipeline (2026-10-25): it
    has no pipeline of its own. A new group starts like this; it diverges by
    making its own (`group_analysis.start`)."""
    own = own_domain_of_group(conn, group_id)
    return own is not None and conn.execute(
        "SELECT 1 FROM pipelines WHERE domain = ?", (own,)).fetchone() is None


def domain_of_group(conn, group_id: int | None) -> int | None:
    """The engine domain a group's analysis is READ and computed in: its own
    while it has a pipeline of its own, else the installation's (None) — a
    group inherits the standard pipeline until it makes its own."""
    own = own_domain_of_group(conn, group_id)
    if own is None or inherits(conn, group_id):
        return None
    return own


def group_of_domain(conn, domain: int | None) -> int | None:
    """The group of an engine domain: None for the installation's, which no
    group owns."""
    return None if domain is None else int(domain)


def domain_scope(domain: int | None):
    """What a domain holds and analyses, as subqueries (`domains.set_scope`):
    the projects of its group and, analysed beside them, the projects shared
    into it. The installation's domain holds the projects of every group
    without a pipeline of its own, and the ones of no group — the private
    chat uploads, which a demand analyses."""
    from mpa_corpus import domains

    if domain is None:
        # Every group that has no pipeline of its own inherits the standard
        # pipeline (2026-10-25), so its files are this domain's to compute
        # and to write live. Read at query time, so a group that makes its
        # own pipeline leaves this scope on the next query.
        inheriting = "NOT EXISTS (SELECT 1 FROM pipelines ip WHERE ip.domain = {g})"
        own = ("SELECT p.id FROM projects p WHERE p.group_id IS NULL"
               f" OR {inheriting.format(g='p.group_id')}")
        shared = ("SELECT s.project_id FROM project_shares s"
                  " WHERE s.group_id IS NOT NULL"
                  f" AND {inheriting.format(g='s.group_id')}")
        params: tuple = ()
    else:
        own = "SELECT p.id FROM projects p WHERE p.group_id = ?"
        shared = "SELECT s.project_id FROM project_shares s WHERE s.group_id = ?"
        params = (int(domain),)
    return domains.Scope(own=(own, params),
                         analysed=(f"{own} UNION {shared}", params + params))


def current_domain(conn) -> int | None:
    """The domain the group the request's asker reads in is ANALYSED in (the
    installation's for a group that inherits); None outside a request."""
    viewer = _VIEWER.get()
    group = viewer.group() if viewer is not None else None
    return domain_of_group(conn, group)


def current_own_domain(conn) -> int | None:
    """The OWN domain of the group the asker reads in — whose pipelines its
    editor lists (empty while it inherits)."""
    viewer = _VIEWER.get()
    group = viewer.group() if viewer is not None else None
    return own_domain_of_group(conn, group)


# --- the group a person reads in --------------------------------------------

def contexts(conn, user: dict | None) -> list[dict]:
    """The groups `user` may read in, by name, each with their role in it:
    the groups they are a member of (in person or through a directory
    group), and as a guest each group one of whose projects is shared with
    them in person. The global admin too (2026-11-06): they administer every
    group, and read in the ones they belong to."""
    if user is None:
        return []
    uid = str(user.get("id") or "")
    if not uid:
        return []
    own = memberships(conn, uid)
    have = {g["id"] for g in own}
    guest = [{"id": int(r["id"]), "name": r["name"], "role": GUEST}
             for r in conn.execute(
                 f"""SELECT DISTINCT g.id, g.name FROM project_shares s
                    JOIN projects p ON p.id = s.project_id
                    JOIN access_groups g ON g.id = p.group_id
                    WHERE {_member('s.user_id')} AND p.private = 0""",
                 (uid, uid))
             if int(r["id"]) not in have]
    return sorted(own + guest, key=lambda g: (g["name"].lower(), g["id"]))


def current_group(conn, user: dict | None) -> int | None:
    """The group `user` reads in: the one they chose, while they may still
    enter it; else the first group they are a member of, else the first they
    are a guest in. None: they may enter none and see nothing."""
    choices = contexts(conn, user)
    if not choices:
        return None
    ids = {g["id"] for g in choices}
    row = conn.execute("SELECT group_id FROM group_context WHERE user_id = ?",
                       (str(user.get("id") or ""),)).fetchone()
    if row is not None and int(row["group_id"]) in ids:
        return int(row["group_id"])
    pool = [g for g in choices if g["role"] != GUEST] or choices
    return pool[0]["id"]


def set_current_group(conn, user: dict | None, group_id: int) -> bool:
    """Read in `group_id` from now on; False when `user` may not enter it."""
    if user is None or int(group_id) not in {g["id"] for g in contexts(conn, user)}:
        return False
    conn.execute("INSERT OR REPLACE INTO group_context (user_id, group_id,"
                 " set_at) VALUES (?, ?, ?)",
                 (str(user.get("id") or ""), int(group_id), _now()))
    conn.commit()
    return True


def group_of_project(conn, user: dict | None, project_id: int) -> int | None:
    """The group `user` would read `project_id` in: its own group when they
    may enter it, else a group it is shared into that they are a member of.
    None: they read it in no group."""
    row = conn.execute("SELECT group_id FROM projects WHERE id = ?",
                       (int(project_id),)).fetchone()
    if row is None:
        return None
    own = row["group_id"]
    candidates = [own] + [int(r["group_id"]) for r in conn.execute(
        "SELECT group_id FROM project_shares WHERE project_id = ?"
        " AND group_id IS NOT NULL ORDER BY group_id", (int(project_id),))]
    for gid in candidates:
        if gid is not None and int(project_id) in set(
                visible_projects(conn, user, int(gid)) or ()):
            return int(gid)
    return None


def holdings_clause(visible: list[int] | None, alias: str = "d"
                    ) -> tuple[str, list]:
    """The condition over `files {alias}` that keeps what may be read — the
    holdings (no private project) within the visible projects. Without `AND`,
    for `shared.holdings_sql` to combine with a chat's own files."""
    private = (f"NOT EXISTS (SELECT 1 FROM projects hp"
               f" WHERE hp.id = {alias}.project_id AND hp.private = 1)")
    if visible is None:
        return private, []
    if not visible:
        return "1 = 0", []
    # The visible ids are never private (`visible_projects`), so membership
    # alone is the whole condition.
    return (f"{alias}.project_id IN ({','.join('?' for _ in visible)})",
            list(visible))


# --- permissions ------------------------------------------------------------

def project_level(conn, user: dict | None, project_id: int) -> str | None:
    """What `user` may do to the project: 'manage', 'write', 'read' or None.

    'manage' — the global admin and the admins of the project's group.
    'write' — a write share (to the person or to one of their groups).
    'read' — a member of the project's group, or a read share.
    The private chat-uploads project is nobody's to manage but the global
    admin's; its files are their person's (`uploads.readable`)."""
    if user is None:
        return None
    if _is_admin(user):
        return "manage"
    row = conn.execute("SELECT group_id, private FROM projects WHERE id = ?",
                       (int(project_id),)).fetchone()
    if row is None or row["private"]:
        return None
    uid = str(user.get("id") or "")
    gid = row["group_id"]
    level = None
    role = _best(r["role"] for r in conn.execute(
        f"SELECT m.role FROM group_members m WHERE m.group_id = ? AND {_member()}",
        (gid if gid is not None else -1, uid, uid)))
    if role is not None:
        if role == ADMIN:
            return "manage"
        level = "read"
    for share in conn.execute(
            f"""SELECT s.role FROM project_shares s
               WHERE s.project_id = ? AND ({_member('s.user_id')} OR s.group_id IN
                 (SELECT m.group_id FROM group_members m WHERE {_member()}))""",
            (int(project_id), uid, uid, uid, uid)):
        if share["role"] == WRITE:
            return "write"
        level = "read"
    return level


def is_global_admin(conn, user: dict | None) -> bool:
    """Whether `user` is the global admin, read back from the account — a turn
    keeps its person without the flag."""
    if user is None:
        return False
    if _is_admin(user):
        return True
    full = _full_user(conn, user)
    return bool(full and full["isAdmin"])


def allows(level: str | None, needed: str) -> bool:
    return level is not None and LEVELS.index(level) >= LEVELS.index(needed)


def group_role(conn, user: dict | None, group_id: int) -> str | None:
    """'admin', 'member' or None — the global admin counts as admin of every
    group."""
    if user is None:
        return None
    if _is_admin(user):
        return ADMIN
    uid = str(user.get("id") or "")
    return _best(str(r["role"]) for r in conn.execute(
        f"SELECT m.role FROM group_members m WHERE m.group_id = ? AND {_member()}",
        (int(group_id), uid, uid)))


def administered_groups(conn, user: dict | None) -> list[int] | None:
    """The groups `user` administers; None = all (the global admin)."""
    if user is None:
        return []
    if _is_admin(user):
        return None
    uid = str(user.get("id") or "")
    return sorted({int(r["group_id"]) for r in conn.execute(
        f"SELECT m.group_id FROM group_members m WHERE {_member()} AND m.role = ?",
        (uid, uid, ADMIN))})


# --- who may compare --------------------------------------------------------

#: The setting a group's admins open the direct comparison to its members
#: with (`app_settings.DOMAIN_SETTINGS`, stored as `<name>@<group>`).
COMPARISON_SETTING = "comparison_for_members"


def members_compare(conn, group_id: int) -> bool:
    """Whether the members of `group_id` may use the direct comparison."""
    from backend.data import app_settings
    from mpa_corpus import domains

    key = domains.setting_key(COMPARISON_SETTING, own_domain_of_group(conn, group_id))
    return app_settings.get_setting(key, conn) == "1"


def set_members_compare(conn, group_id: int, on: bool) -> None:
    from backend.data import app_settings
    from mpa_corpus import domains

    key = domains.setting_key(COMPARISON_SETTING, own_domain_of_group(conn, group_id))
    app_settings.set_setting(key, "1" if on else "", conn)


def may_compare(conn, user: dict | None) -> bool:
    """Whether `user` may use the direct comparison (2026-12-14), in the
    group they read in: the global admin always, that group's admins always,
    its members when the admins opened it to them; a guest never. It
    compares that group's data states (`/api/configs`)."""
    if user is None:
        return False
    if is_global_admin(conn, user):
        return True
    group = current_group(conn, user)
    if group is None:
        return False
    role = group_role(conn, user, group)
    if role == ADMIN:
        return True
    return role == MEMBER and members_compare(conn, group)


def memberships(conn, user_id: str) -> list[dict]:
    """The groups a person belongs to — in person or through a directory
    group — with their stronger role, by name."""
    uid = str(user_id)
    found: dict[int, dict] = {}
    for r in conn.execute(
            "SELECT g.id, g.name, m.role FROM group_members m"
            " JOIN access_groups g ON g.id = m.group_id"
            f" WHERE {_member()} ORDER BY g.name", (uid, uid)):
        gid = int(r["id"])
        had = found.get(gid)
        role = _best([r["role"], had["role"] if had else None])
        found[gid] = {"id": gid, "name": r["name"], "role": role}
    return sorted(found.values(), key=lambda g: (g["name"].lower(), g["id"]))


def forget_user(conn, user_id: str) -> None:
    """Take a deleted account out of every group and every share. Explicit,
    because SQLite runs here without enforced foreign keys."""
    conn.execute("DELETE FROM group_members WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM project_shares WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM group_context WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM directory_members WHERE user_id = ?"
                 " OR group_user_id = ?", (user_id, user_id))


__all__ = ["ADMIN", "EVERYTHING", "GROUP",
           "GROUP_ROLES", "GUEST", "LEVELS", "MEMBER", "READ", "SHARE_ROLES", "VISIBLE",
           "Viewer", "WRITE", "administered_groups", "allows", "carried_for",
           "group_carried_for", "is_global_admin",
           "contexts", "current", "current_domain", "current_group",
           "current_own_domain", "inherits", "own_domain_of_group",
           "domain_of_group", "domain_scope",
           "ensure_groups", "forget_user", "group_by_name",
           "group_for_new_project", "group_of_domain", "group_of_project",
           "group_role",
           "holdings_clause", "memberships", "project_level", "reset",
           "set_current_group", "strip_trusted", "view_as", "visible_of",
           "visible_projects"]

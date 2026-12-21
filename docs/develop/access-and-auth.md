# Access and sign-in

Everything in MPA-Corpus needs a sign-in, and every read is the read of one person in one
group. This page covers the two ways in (local and directory accounts), the gate in front of
the API, sessions, groups and shares, the visibility rules that every query applies, the roles
for changing things, the privacy of chat uploads and the mail that announces new accounts.

The code lives in `python/app/backend/services/auth.py` (accounts, sessions, passwords),
`services/directory.py` (LDAP/Active Directory), `api/gate.py` (the gate), `data/access.py`
(groups, shares, visibility, levels) and `api/deps.py` (route guards).

## Two ways in, or none

Each way can be switched on and off on its own.

| Way | Switch | What it does |
|---|---|---|
| Local account | `MPA_AUTH_LOCAL` (default on) | Name and password kept by the tool, hashed with PBKDF2 (`MPA_AUTH_PBKDF2_ROUNDS`) and a server-side pepper (`MPA_AUTH_PEPPER`). Off: no local sign-in, open local sessions end, no local account is created or registered. |
| Directory account | `MPA_AUTH_DIRECTORY` (default off) | Active Directory or any LDAP server, configured through `MPA_DIRECTORY_*`. |
| No way in at all | `MPA_AUTH_NONE` (default off) | An appliance signs nobody in: every `/api` request reads as the ONE account `MPA_AUTH_ADMIN_USER` names, resolved from the database and never invented (`auth.appliance_user`). It overrides both ways above. |

`MPA_AUTH_NONE` is for a single-box, air-gapped appliance and nothing else: the machine's own
login is then the access gate, and a second one in front of the corpus only costs the one person
their password. Everywhere else it is a hole — every admin surface is open, the import door stops
asking for its token, and with no cookie there is no cross-site barrier either, so any page the
browser on that box opens can drive the whole API. Keep the port off every routable interface.
`MPA_AUTH_LOCAL` must stay on, because `auth.ensure_default_admin` is what creates the account the
appliance then reads as, and the sign-in stays reachable as the way back out
(`MPA_AUTH_NONE=0` and the generated admin password). Guard:
`test_an_appliance_signs_nobody_in.py`; with the flag off the doctrine holds unchanged
(`test_everything_needs_a_sign_in.py`).

`GET /api/auth/methods` tells the sign-in card which ways are open (and the label of the
directory, `MPA_DIRECTORY_LABEL`). The card has one tab per way, and the server only asks the way
the person chose.

### Local accounts

- Accounts are created by the global admin (`POST /api/admin/users`, page "Users and groups").
- Self-registration is off (`MPA_AUTH_ALLOW_REGISTRATION=0`). The only exception is the first
  account of an empty instance, which may register and becomes the global admin.
- `MPA_AUTH_ADMIN_USER` / `MPA_AUTH_ADMIN_PASSWORD` create an admin at start-up if it does not
  exist yet; an existing account is never touched.
- Changing the pepper makes every existing password unusable; set it once, as a secret.

### Directory accounts

The tool binds to the directory **as the person signing in**. It needs no service account of
its own and keeps no copy of the password. Bound as the person, it reads their own entry (a
stable id, the login, a display name) and the directory groups they are in, using a nested
group search by default. Consequences:

- Nobody is known before their first sign-in. At that moment the person and each of their
  directory groups become accounts (`users.source = directory`, `users.kind = person|group`,
  found by `external_id`, never by name, without a local password).
- Which directory groups a person is in is stored in `directory_members` and replaced at every
  sign-in (`auth.adopt`). The detail panel of the users page reads that cache both ways
  (`GET /api/admin/users/{id}`, `auth.user_detail`: a directory group's `members`, a directory
  person's `directoryGroups`, each with `seenAt`), together with the tool's groups the account
  is in (`groups`: `direct` role, `via` directory groups, `role` the stronger); the directory is
  never asked for it, since the tool has no account of its own there.
- A directory group can be a member of a group or receive a share like a person; it is never a
  global admin. The UI always calls it "directory group" to keep it apart from the tool's own
  groups.
- `MPA_DIRECTORY_ADMIN_LOGINS` makes the named logins global admins when they sign in.

Safety rules that are not configuration:

- Passwords never travel in the clear: `ldaps://`, or `ldap://` with StartTLS
  (`MPA_DIRECTORY_START_TLS=1`). Plain LDAP needs `MPA_DIRECTORY_ALLOW_PLAIN=1`, meant only for a
  test directory, and logs a warning.
- An empty password is refused before anything is sent (a simple bind without a password is an
  unauthenticated bind, which many servers answer with success).
- A typed name containing characters that could bend a filter or a DN is refused, and escaped
  where it is used.

All attribute names, filters, the bind pattern (`{login}@example.org`, `EXAMPLE\{login}` or a DN
template) and timeouts are listed on the [Configuration](./configuration) page; the defaults are
Active Directory's.

## Sessions and the cookie

Sessions are server-side. The cookie (`MPA_AUTH_COOKIE_NAME`, default `mpa_session`) holds an
opaque token, lives `MPA_AUTH_SESSION_DAYS` (directory sessions `MPA_DIRECTORY_SESSION_HOURS`),
and is `Secure` when `MPA_AUTH_COOKIE_SECURE=1`, which belongs to every deployment behind TLS.

The cookie path follows the base path (`auth.COOKIE_PATH` from `MPA_BASE_PATH`): an instance
served under `/mpa-corpus/` sets its cookie on `/mpa-corpus`, so a browser does not send it to
other applications on the same host. See [Frontend](./frontend#base-path) and
[Deployment](./deployment#serving-under-a-path).

## The gate

`backend.api.gate.LoginGate` is pure ASGI middleware in front of every `/api/` path. It refuses
any request without a session with 401, except paths that are explicitly open:

```python
OPEN_PATHS = re.compile(
    r"^/api/(?:health"
    r"|auth/.*"
    r"|plugins/[^/]+/(?:ui\.js|ui\.css|ui/.*)"
    r"|import/.*)$")
```

- `/api/health` (the probe) and `/api/auth/*` (sign-in itself);
- a plugin's browser module and assets;
- the import door, which checks its own token (`MPA_IMPORT_TOKEN`);
- any request carrying a plugin's secret (`X-Plugin-Secret`): a plugin analyses every file and
  reads as nobody in particular (`Viewer(unrestricted=True)`).

The directory agent's WebSocket authenticates itself and is not touched by the gate.

The design choice is "closed unless named": a new route that forgets to check anything is
closed, not open. For every request it lets through, the gate sets the `access.Viewer` as a
context variable, so every query inside the route reads as that person without passing a user
down. Because the gate is pure ASGI, a streamed answer (an agent turn) runs inside that context
to its last event. Guard: `test_everything_needs_a_sign_in.py` walks every route.

## Groups, members, shares

| Table | Holds |
|---|---|
| `access_groups` | The groups. |
| `group_members` | Member or admin of a group (`member` / `admin`), keyed by user id — a person or a directory group. |
| `project_shares` | A project shared with a person or a group, `read` or `write`. |
| `projects.group_id` | The group every project belongs to. |

- **Every project names its group.** There is no default group. A door that does not know the
  group creates no project: a directory agent offer without `group`, an import without
  `?group=`. Only the chat-uploads project has no group.
- **Membership through directory groups.** A person is a member if they are in the group
  themselves or in a directory group that is a member (`access._member`); the stronger role wins.
- A fresh instance gets one first group, whose admin the first account becomes
  (`access.ensure_groups`).
- Deleting a group takes its pipelines with it; its projects move to a named target group.

## Visibility: one reads in one group

A person reads in **one** group at a time (`access.current_group`, stored per account in
`group_context`, otherwise the first). What they see (`access.visible_projects`):

| Who | Sees |
|---|---|
| Member of the current group | The group's projects and the projects shared into it. |
| Guest (only a personal share, role `guest` in `access.contexts`) | Only their shares. |
| Global admin | Like a member, in the groups they belong to. They administer every group but do not read in groups they are not part of. |
| Someone in no group | A notice page instead of the pages that read the holdings; administration stays reachable. |

Switching groups (`PUT /api/auth/group`) does not reload the page; see [Frontend](./frontend).
A chat keeps reading in the group it started in (`chats.group_id`).

### One clause for every reader

All readers of the holdings — project lists, trees, search arms, filter counts, agent tools —
use the same SQL clause, `backend.data.search.shared.holdings_sql`:

```python
def holdings_sql(filters: dict | None = None, alias: str = "d") -> tuple[str, list]:
    own = sorted({int(i) for i in (filters or {}).get(CHAT_FILES) or ()})
    clause, params = access.holdings_clause(access.visible_of(filters), alias)
    ...
```

One clause means a list, a search arm and a tool cannot disagree about what is in the holdings.
Vector arms score first and mask afterwards. The visible set travels in the filters of an agent
turn as `access.VISIBLE`, set only by the server (`access.strip_trusted` removes it from client
input). Without a viewer and without that key (the scheduler, evaluation) everything is visible.

Doors that take an id — `/api/content/{id}`, item media, `/api/files/{id}/…`, `/api/doc`,
`/api/evidence` — answer 404 for a file the asker may not read (`deps.readable_or_404`), as if it
did not exist. Guards: `test_a_group_sees_only_its_projects.py`, `test_one_reads_in_one_group.py`,
`test_every_project_names_its_group.py`.

## Roles: what one may change

`access.project_level` returns one of three levels for a project; routes check them with
`deps.require_project(conn, request, project_id, needed)` (401 signed out, 404 not visible, 403
visible but not allowed):

| Level | Who | May |
|---|---|---|
| `manage` | Global admin, admins of the project's group | Create, rename, delete, set the analysis scope, share, move to another group |
| `write` | Additionally a write share | Upload, delete and rename files |
| `read` | Members of the group, read shares | Read |

Binding directories and creating or deleting groups is reserved to the global admin. A group's
admins name their group: `PATCH /api/groups/{id}` (name and description) is guarded by
`_may_manage` since 2026-12-14, like the group's members, prompts, rings and comparison switch;
the page offers it on the tab Settings of the group page (`GroupSettings.vue`). Guard
`test_a_group_admin_names_the_group.py`.

**Design rationale.** What a group is called and what it is for is the group's own business, and
the people who know are its admins; routing every rename through the global admin made them a
help desk for a text field. Making and deleting a group stay global: they decide where projects
live and who may be put in charge, which is the installation's. Everything a group admin sets
for the group sits on one tab, so a new per-group option has a place to go instead of landing
below whichever list is nearest.

### The machine is not the corpus

The pipeline machinery — editor, run view and every route behind them
(`/api/pipelines/runs*`, traces, hierarchies, item texts, `/api/admin/documents`, levels) — is
guarded by `deps.require_machine`: the global admin, and the admins of the group that owns the
pipeline (or of the current group). The default pipeline belongs to the installation and only
the global admin edits it; a pipeline of another group answers 404. Lists, counts, errors,
reviews and samples of a pipeline show only files of its domain, because a step key shared
between groups holds rows of all of them. The model brake and cleanup stay with `require_admin`.
See [Pipeline engine](./pipeline-engine) for domains.

## Chat uploads are private

A document attached in the chat (paper clip, drop, paste) and claimed by a plugin is stored by
`projects.store_file` in the project "Chat uploads":

- private (`projects.private`), outside the runs (`analysis_enabled = 0`, no aspects), no group;
- in a folder `<user_id>/<token>/<file>` — the account id, not the name, so a newly registered
  name inherits nothing;
- referenced in the message with `#` and the path.

It is in no holdings: lists, trees, search and tools only see it in the conversation it was put
into (`shared.CHAT_FILES`, which the engine builds from the `#` references of the conversation:
only paths with a token, only the person's own folder, never from the client). The id doors
answer for an upload only to its person (`uploads.readable`). Uploading is storing; the agent
asks for analysis when it needs it (`request_analysis`).

## New accounts are announced

An account that appears on its own — a directory person at first sign-in, a self-registered
local person — and is then in no group cannot read anything until a group admin adds it.
`services/mail.py` tells someone:

- only such accounts (never one the admin created, never a global admin);
- collected for `MPA_MAIL_NEW_ACCOUNTS_DIGEST_S`, then one mail to
  `MPA_MAIL_NEW_ACCOUNTS_TO` with a link built from `MPA_PUBLIC_URL`;
- sent by a worker thread, never on the request: a failing relay costs a log line, not a
  sign-in;
- a relay login never travels in the clear (`MPA_MAIL_SECURITY=none` only without a login);
- the mail names the account and the way in, nothing from the holdings.

Guard: `test_a_new_account_in_no_group_is_announced.py`.

## Local development

`scripts/dev.sh` writes a `.env` with a weak local admin (`MPA_AUTH_ALLOW_WEAK_ADMIN=1` allows
that one account a short password and logs it at every start). Scripts that read the corpus sign
in first (`POST /api/auth/login`) and carry the cookie.

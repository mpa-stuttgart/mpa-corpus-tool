"""Every project names its group, and there is no default group (2026-11-13).

The default group did two jobs: it owned the standard pipeline, and it caught
every project made without a group. The standard pipeline is the
installation's now (domain None, the global admin's), so the default group
had only the second job left. That job is gone too: a door that knows no
group makes no project. A project without one would be nobody's.

An instance that still has the default group keeps it, as an ordinary group:
what it held without saying so is written to it, and its prompts move to its
own key. Its people see what they saw. A fresh instance gets a first group so
its first admin has somewhere to read, and that group is ordinary from the
start.

Memberships are keyed by account id, so a deleted account leaves no trace in
a member list and a name registered again inherits nothing. That includes the
chat uploads, which are kept by account id.
"""
from __future__ import annotations

from types import SimpleNamespace

from backend.data import access
from backend.services import auth
from backend.services.corpus import mirrors, uploads
from mpa_corpus import tree


def _project(conn, name, group=None):
    pid = tree.create_project(conn, name)
    if group is not None:
        conn.execute("UPDATE projects SET group_id = ? WHERE id = ?", (group, pid))
    return pid


def _group(conn, name):
    cur = conn.execute("INSERT INTO access_groups (name, created_at)"
                       " VALUES (?, 'x')", (name,))
    return int(cur.lastrowid)


def _member(conn, gid, uid, role="member"):
    conn.execute("INSERT INTO group_members (group_id, user_id, role, added_at)"
                 " VALUES (?, ?, ?, 'x')", (gid, uid, role))


# --- the first start --------------------------------------------------------------

def test_a_fresh_instance_gets_one_ordinary_first_group(db):
    conn = db.connect()
    gid = access.ensure_groups(conn, "Allgemein")
    assert [r["name"] for r in conn.execute("SELECT name FROM access_groups")] \
        == ["Allgemein"]
    assert conn.execute("SELECT 1 FROM app_settings WHERE key = 'default_group_id'"
                        ).fetchone() is None
    # Ordinary: its own domain, inheriting the standard pipeline.
    assert access.own_domain_of_group(conn, gid) == gid
    assert access.inherits(conn, gid)
    assert access.domain_of_group(conn, gid) is None
    assert access.ensure_groups(conn, "Allgemein") is None
    assert conn.execute("SELECT COUNT(*) FROM access_groups").fetchone()[0] == 1
    conn.close()


def test_the_first_account_administers_the_first_group(db):
    conn = db.connect()
    gid = access.ensure_groups(conn, "Allgemein")
    conn.close()
    first, _ = auth.register("chefin", "lange-passphrase")
    conn = db.connect()
    assert access.group_role(conn, {"id": first["id"]}, gid) == access.ADMIN
    conn.close()


def test_an_instance_with_accounts_but_no_group_gets_none(db):
    """Somebody deleted every group: a start does not make one behind their
    back, and nothing becomes visible that was not."""
    conn = db.connect()
    auth.create_user("leser", "lange-passphrase")
    assert access.ensure_groups(conn, "Allgemein") is None
    assert conn.execute("SELECT COUNT(*) FROM access_groups").fetchone()[0] == 0
    conn.close()


# --- the retired default group ----------------------------------------------------

def test_the_default_group_becomes_an_ordinary_one(db):
    conn = db.connect()
    reader = auth.create_user("leser", "lange-passphrase")
    old = _group(conn, "Allgemein")
    other = _group(conn, "Labor")
    _member(conn, old, reader["id"])
    loose = _project(conn, "Ohne Gruppe")
    placed = _project(conn, "Im Labor", other)
    conn.execute("INSERT INTO chats (id, user_id, title, created_at, updated_at)"
                 " VALUES ('c1', ?, 'Alt', 'x', 'x')", (reader["id"],))
    conn.execute("INSERT INTO app_settings (key, value) VALUES"
                 " ('default_group_id', ?), ('research_prompts', '{\"prompts\": {}}')",
                 (str(old),))
    conn.commit()

    assert access.ensure_groups(conn, "Allgemein") == old

    assert {r["id"]: r["group_id"] for r in conn.execute(
        "SELECT id, group_id FROM projects")} == {loose: old, placed: other}
    assert conn.execute("SELECT group_id FROM chats WHERE id = 'c1'"
                        ).fetchone()[0] == old
    settings = {r["key"]: r["value"] for r in conn.execute(
        "SELECT key, value FROM app_settings WHERE key IN"
        " ('default_group_id', 'research_prompts', ?)",
        (f"research_prompts@{old}",))}
    assert settings == {f"research_prompts@{old}": '{"prompts": {}}'}
    # Its reader sees what they saw; it inherits the standard pipeline.
    assert access.visible_projects(conn, {"id": reader["id"]}) == [loose]
    assert access.own_domain_of_group(conn, old) == old
    assert access.domain_of_group(conn, old) is None
    # Nothing to do the second time.
    assert access.ensure_groups(conn, "Allgemein") is None
    conn.close()


# --- no group is nobody's ---------------------------------------------------------

def test_a_project_without_a_group_is_nobodys(db):
    """The engine knows no groups (`tree.create_project`); a project it makes
    without the host naming a group is not anybody's to read."""
    conn = db.connect()
    reader = auth.create_user("leser", "lange-passphrase")
    gid = _group(conn, "Allgemein")
    _member(conn, gid, reader["id"])
    late = _project(conn, "Später")
    conn.commit()
    assert access.visible_projects(conn, {"id": reader["id"]}) == []
    assert access.project_level(conn, {"id": reader["id"]}, late) is None
    access.ensure_groups(conn, "Allgemein")
    assert conn.execute("SELECT group_id FROM projects WHERE id = ?",
                        (late,)).fetchone()[0] is None
    conn.close()


def test_a_new_project_without_a_group_to_go_to_is_not_made(db):
    conn = db.connect()
    stranger = auth.create_user("neu", "lange-passphrase")
    assert access.group_for_new_project(conn, None, {"id": stranger["id"]}) is None
    assert access.group_for_new_project(conn, None) is None
    conn.close()


def test_a_new_account_sees_nothing_until_it_is_given_something(db):
    conn = db.connect()
    gid = access.ensure_groups(conn, "Allgemein")
    _project(conn, "Eins", gid)
    conn.commit()
    fresh = auth.create_user("neu", "lange-passphrase")
    assert access.visible_projects(conn, {"id": fresh["id"]}) == []
    conn.close()


def test_a_deleted_account_leaves_no_membership_and_no_share(db):
    conn = db.connect()
    gid = access.ensure_groups(conn, "Allgemein")
    conn.commit()
    conn.close()
    auth.create_user("chefin", "lange-passphrase", is_admin=True)
    gone = auth.create_user("weg", "lange-passphrase")
    conn = db.connect()
    _member(conn, gid, gone["id"])
    pid = _project(conn, "Eins", gid)
    conn.execute("INSERT INTO project_shares (project_id, user_id, role,"
                 " granted_at) VALUES (?, ?, 'read', 'x')", (pid, gone["id"]))
    conn.commit()
    conn.close()
    auth.delete_user(gone["id"])
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM group_members WHERE user_id = ?",
                        (gone["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM project_shares").fetchone()[0] == 0
    conn.close()


# --- mirrors ----------------------------------------------------------------------

def _connection(*roots):
    return SimpleNamespace(instance=SimpleNamespace(
        plugin_id="dir", instance_id="labor-pc", roots=list(roots)))


def test_a_mirrored_project_needs_the_group_its_source_names(db):
    """An offer that names no group, or one the host does not know, makes no
    project; it is adopted at the next announcement that names a known one."""
    conn = db.connect()
    named = _group(conn, "Werkstoffprüfung")
    conn.commit()
    made = mirrors.adopt_offers(conn, _connection(
        {"path": "a", "label": "A", "create": "auto",
         "group": "Werkstoffprüfung"},
        {"path": "b", "label": "B", "create": "auto", "group": "Gibt es nicht"},
        {"path": "c", "label": "C", "create": "auto"}))
    assert [conn.execute("SELECT group_id FROM projects WHERE id = ?",
                         (pid,)).fetchone()[0] for pid in made] == [named]
    again = mirrors.adopt_offers(conn, _connection(
        {"path": "c", "label": "C", "create": "auto",
         "group": "Werkstoffprüfung"}))
    assert len(again) == 1
    conn.close()


# --- the chat uploads -------------------------------------------------------------

def _upload(conn, owner_folder: str, name: str = "bericht.pdf") -> int:
    project = uploads.project_id(conn, "de")
    folder = tree.add_folder(conn, project, owner_folder, None)
    token = tree.add_folder(conn, project, "tok3n1234567", folder)
    fid = tree.add_file(conn, project, name, "application/pdf",
                        tree.BUILTIN_STORAGE, f"p{project}/{name}",
                        parent_id=token)
    conn.commit()
    return fid


def test_an_upload_is_kept_by_account_id_and_a_name_registered_again_inherits_none(db):
    conn = db.connect()
    first = auth.create_user("carl", "lange-passphrase", is_admin=False)
    auth.create_user("chefin", "lange-passphrase", is_admin=True)
    fid = _upload(conn, str(first["id"]))
    me = {"id": first["id"], "username": "carl"}
    assert uploads.chat_files(
        conn, [f"Chat-Uploads/{first['id']}/tok3n1234567/bericht.pdf"], me) == [fid]
    assert uploads.readable(conn, fid, me)
    conn.close()
    auth.delete_user(first["id"])
    again = auth.create_user("carl", "lange-passphrase")
    me = {"id": again["id"], "username": "carl"}
    conn = db.connect()
    assert uploads.chat_files(
        conn, ["Chat-Uploads/carl/tok3n1234567/bericht.pdf"], me) == []
    assert uploads.chat_files(
        conn, [f"Chat-Uploads/{first['id']}/tok3n1234567/bericht.pdf"], me) == []
    assert not uploads.readable(conn, fid, me)
    conn.close()

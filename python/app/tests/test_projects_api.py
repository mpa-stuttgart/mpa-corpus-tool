"""The project routes — the tree as the surface sees it.

The engine's own suite tests `mpa_corpus.tree` (repathing, cycles, the primary
file). What is tested HERE is the layer above it: what an upload does with the
bytes, that a path creates the folders it names, what a delete takes with it,
and the refusals that keep a name from becoming a path traversal or a
half-deleted folder.

Routes are called as functions with the guards lifted — the authorisation is
tested where it lives (api/deps.py, backend/data/access.py), the payload here.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from fastapi import HTTPException

from mpa_corpus import storage


class _Body:
    """The slice of `Request` an upload route reads."""

    def __init__(self, data: bytes, content_type: str = "application/pdf"):
        self._data = data
        self.headers = {"content-type": content_type}

    async def body(self):
        return self._data


def _api(monkeypatch):
    import backend.api.routes.projects as api

    from backend.data import access, connect

    # The global admin, who may everything: the permissions are tested where
    # they live (`test_a_group_sees_only_its_projects.py`), the payload here.
    root = {"id": "root", "username": "root", "isAdmin": True}
    monkeypatch.setattr(api, "require_admin", lambda *a, **k: root)
    monkeypatch.setattr(api, "require_user", lambda *a, **k: root)
    monkeypatch.setattr(api, "require_project", lambda *a, **k: root)
    conn = connect()
    try:
        # The admin reads in the instance's first group, where a project they
        # make goes (no default group since 2026-11-13).
        access.ensure_groups(conn)
        gid = conn.execute("SELECT id FROM access_groups ORDER BY id"
                           " LIMIT 1").fetchone()["id"]
        conn.execute("INSERT OR IGNORE INTO group_members (group_id, user_id,"
                     " role, added_at) VALUES (?, ?, 'admin', 'x')",
                     (gid, root["id"]))
        conn.commit()
    finally:
        conn.close()
    return api


def _upload(api, project_id, path, data=b"%PDF-1.4 test",
            content_type="application/pdf"):
    return asyncio.run(api.api_upload_file(project_id, path,
                                           _Body(data, content_type)))


@pytest.fixture()
def api(db, monkeypatch):                                        # noqa: F811
    return _api(monkeypatch)


def test_a_project_is_created_empty_and_listed(api):
    created = api.api_create_project(
        api.ProjectIn(name="Vorhaben A", description="Schweissversuche"), None)
    assert created["name"] == "Vorhaben A"
    assert created["primary_file_id"] is None
    assert created["file_count"] == 0

    listed = api.api_list_projects()
    assert listed["total"] == 1
    assert listed["projects"][0]["description"] == "Schweissversuche"


def test_analysis_can_be_switched_off_at_creation_and_on_again(api):
    created = api.api_create_project(
        api.ProjectIn(name="Vorhaben A", analysis_enabled=False), None)
    assert created["analysis_enabled"] is False

    # A patch that does not name it leaves it alone.
    renamed = api.api_update_project(created["id"],
                                     api.ProjectPatch(name="Vorhaben B"), None)
    assert renamed["analysis_enabled"] is False

    resumed = api.api_update_project(
        created["id"], api.ProjectPatch(analysis_enabled=True), None)
    assert resumed["analysis_enabled"] is True
    assert api.api_create_project(
        api.ProjectIn(name="Vorhaben C"), None)["analysis_enabled"] is True


def test_an_upload_stores_the_bytes_and_becomes_the_primary_file(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    node = _upload(api, project["id"], "bericht.pdf", b"%PDF-1.4 eins")

    assert node["name"] == "bericht.pdf"
    assert node["path"] == "bericht.pdf"
    assert node["is_folder"] is False
    assert node["storage_plugin"] == "builtin"
    assert node["size"] == len(b"%PDF-1.4 eins")

    # The bytes are where the provider says they are, under a project-scoped key.
    assert storage.get("builtin").read(f"p{project['id']}/bericht.pdf") \
        == b"%PDF-1.4 eins"
    # And the first file of a project opens it, with no second call.
    fetched = api.api_get_project(project["id"])
    assert fetched["project"]["primary_file_id"] == node["id"]


def test_an_upload_path_creates_the_folders_it_names(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    node = _upload(api, project["id"], "kapitel/anhang/scan.pdf")

    fetched = api.api_get_project(project["id"])
    [chapter] = fetched["tree"]
    assert chapter["name"] == "kapitel" and chapter["is_folder"]
    [annex] = chapter["children"]
    assert annex["name"] == "anhang" and annex["is_folder"]
    assert [c["id"] for c in annex["children"]] == [node["id"]]
    assert node["path"] == "kapitel/anhang/scan.pdf"
    # A folder holds no bytes and names no provider.
    assert chapter["storage_plugin"] is None


def test_a_second_upload_of_the_same_path_is_refused(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "bericht.pdf")
    with pytest.raises(HTTPException) as exc:
        _upload(api, project["id"], "bericht.pdf")
    assert exc.value.status_code == 409


def test_the_same_name_in_two_projects_is_two_files(api):
    one = api.api_create_project(api.ProjectIn(name="A"), None)
    two = api.api_create_project(api.ProjectIn(name="B"), None)
    a = _upload(api, one["id"], "bericht.pdf", b"%PDF-1.4 a")
    b = _upload(api, two["id"], "bericht.pdf", b"%PDF-1.4 b")
    assert a["id"] != b["id"]
    assert storage.get("builtin").read(f"p{one['id']}/bericht.pdf") == b"%PDF-1.4 a"
    assert storage.get("builtin").read(f"p{two['id']}/bericht.pdf") == b"%PDF-1.4 b"


@pytest.mark.parametrize("path", ["../etc/passwd", "a/../../b.pdf", "", "   ",
                                  "a/b:c.pdf", "con\x00.pdf"])
def test_a_path_may_not_walk_out_of_its_project(api, path):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    with pytest.raises(HTTPException) as exc:
        _upload(api, project["id"], path)
    assert exc.value.status_code == 400


def test_moving_a_folder_repaths_what_is_under_it(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "kapitel/scan.pdf")
    target = api.api_create_folder(project["id"],
                                   api.FolderIn(name="neu"), None)
    chapter = next(n for n in api.api_get_project(project["id"])["tree"]
                   if n["name"] == "kapitel")

    api.api_move_file(chapter["id"], api.FilePatch(parent_id=target["id"]), None)

    fetched = api.api_get_project(project["id"])
    [new_home] = [n for n in fetched["tree"] if n["name"] == "neu"]
    [moved] = new_home["children"]
    assert moved["path"] == "neu/kapitel"
    assert moved["children"][0]["path"] == "neu/kapitel/scan.pdf"


def test_renaming_a_file_leaves_the_name_it_arrived_under_alone(api, db):  # noqa: F811
    """`name` is the leaf in the tree and `filename` is what it was uploaded
    as — the report number is parsed from the latter, so a rename must not
    touch it."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    node = _upload(api, project["id"], "890900_Bericht.pdf")

    api.api_move_file(node["id"], api.FilePatch(name="Hauptbericht.pdf"), None)

    conn = db.connect()
    row = conn.execute("SELECT name, filename, path_in_project FROM files"
                       " WHERE id = ?", (node["id"],)).fetchone()
    conn.close()
    assert row["name"] == "Hauptbericht.pdf"
    assert row["path_in_project"] == "Hauptbericht.pdf"
    assert row["filename"] == "890900_Bericht.pdf"


def test_the_primary_file_can_be_set_and_cleared(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    first = _upload(api, project["id"], "eins.pdf")
    second = _upload(api, project["id"], "zwei.pdf")
    assert api.api_get_project(project["id"])["project"]["primary_file_id"] \
        == first["id"]

    api.api_update_project(project["id"],
                           api.ProjectPatch(primary_file_id=second["id"]), None)
    assert api.api_get_project(project["id"])["project"]["primary_file_id"] \
        == second["id"]

    api.api_update_project(project["id"],
                           api.ProjectPatch(primary_file_id=None), None)
    assert api.api_get_project(project["id"])["project"]["primary_file_id"] is None


def test_a_folder_cannot_be_the_primary_file(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    folder = api.api_create_folder(project["id"], api.FolderIn(name="k"), None)
    with pytest.raises(HTTPException) as exc:
        api.api_update_project(project["id"],
                               api.ProjectPatch(primary_file_id=folder["id"]),
                               None)
    assert exc.value.status_code == 400


def test_a_patch_that_names_no_primary_leaves_it_standing(api):
    """`primary_file_id: null` clears it, an absent field does not — the two
    have to stay distinguishable or every rename would clear the primary."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    node = _upload(api, project["id"], "eins.pdf")
    api.api_update_project(project["id"], api.ProjectPatch(name="Vorhaben B"),
                           None)
    fetched = api.api_get_project(project["id"])
    assert fetched["project"]["name"] == "Vorhaben B"
    assert fetched["project"]["primary_file_id"] == node["id"]


def test_deleting_a_file_takes_its_bytes_and_clears_the_primary(api, db):  # noqa: F811
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    keep = _upload(api, project["id"], "eins.pdf")
    drop = _upload(api, project["id"], "zwei.pdf")
    api.api_update_project(project["id"],
                           api.ProjectPatch(primary_file_id=drop["id"]), None)

    api.api_delete_file(drop["id"], None)

    fetched = api.api_get_project(project["id"])
    assert [n["id"] for n in fetched["tree"]] == [keep["id"]]
    # A primary pointing at a file that is gone would resolve to nothing.
    assert fetched["project"]["primary_file_id"] is None
    assert not storage.get("builtin").exists(f"p{project['id']}/zwei.pdf")
    assert storage.get("builtin").exists(f"p{project['id']}/eins.pdf")


def test_deleting_the_last_file_takes_the_project_with_it(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    only = _upload(api, project["id"], "eins.pdf")
    api.api_delete_file(only["id"], None)
    assert api.api_list_projects()["total"] == 0


def test_a_project_created_empty_stays_until_it_is_deleted(api):
    """Only a project emptied BY a delete disappears — one made to be filled
    later must survive its own emptiness."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    assert api.api_list_projects()["total"] == 1
    api.api_delete_project(project["id"], None)
    assert api.api_list_projects()["total"] == 0


def test_a_folder_that_still_holds_something_is_not_deleted(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "kapitel/scan.pdf")
    chapter = api.api_get_project(project["id"])["tree"][0]
    with pytest.raises(HTTPException) as exc:
        api.api_delete_file(chapter["id"], None)
    assert exc.value.status_code == 409
    # Nothing was taken along on the way to the refusal.
    assert api.api_get_project(project["id"])["tree"][0]["children"]


def test_deleting_a_project_takes_its_whole_tree(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "kapitel/anhang/scan.pdf")
    _upload(api, project["id"], "bericht.pdf")

    api.api_delete_project(project["id"], None)

    assert api.api_list_projects()["total"] == 0
    assert not storage.get("builtin").exists(f"p{project['id']}/bericht.pdf")
    assert not storage.get("builtin").exists(
        f"p{project['id']}/kapitel/anhang/scan.pdf")
    with pytest.raises(HTTPException) as exc:
        api.api_get_project(project["id"])
    assert exc.value.status_code == 404


def test_an_unknown_project_or_file_is_a_404(api):
    with pytest.raises(HTTPException) as exc:
        api.api_get_project(999)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        api.api_move_file(999, api.FilePatch(name="x"), None)
    assert exc.value.status_code == 404


def test_an_empty_upload_is_refused(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    with pytest.raises(HTTPException) as exc:
        _upload(api, project["id"], "leer.pdf", b"")
    assert exc.value.status_code == 400


# --- over the wire -----------------------------------------------------------
#
# The tests above call the routes as functions, which is where the payload
# lives. These two go through HTTP, because two things only exist there: the
# `{path:path}` parameter, and what a client does to a path before it is sent.

@pytest.fixture()
def client(db):                                                  # noqa: F811
    """The app over HTTP, with the bootstrap admin signed in.

    Entering the client runs the FastAPI lifespan, which reconfigures the
    engine — over the same blob store the `db` fixture installed, because that
    fixture replaced the process singleton the lifespan reads."""
    from fastapi.testclient import TestClient

    from backend.api import app

    with TestClient(app) as c:
        # The first account is admin by bootstrap (services.auth.register).
        res = c.post("/api/auth/register",
                     json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        yield c


def test_a_nested_project_can_be_made_filled_and_browsed_over_http(client):
    """Stage 1's acceptance criterion, through the real stack."""
    pid = client.post("/api/projects", json={"name": "Vorhaben A"}).json()["id"]

    pdf = b"%PDF-1.4 test"
    res = client.put(f"/api/projects/{pid}/files/kapitel/anhang/scan.pdf",
                     content=pdf, headers={"Content-Type": "application/pdf"})
    assert res.status_code == 200, res.text
    assert res.json()["path"] == "kapitel/anhang/scan.pdf"

    body = client.get(f"/api/projects/{pid}").json()
    [chapter] = body["tree"]
    assert chapter["name"] == "kapitel" and chapter["is_folder"]
    assert chapter["children"][0]["children"][0]["path"] \
        == "kapitel/anhang/scan.pdf"
    assert body["project"]["primary_file_id"] is not None


def test_a_percent_encoded_traversal_is_refused_by_the_server(client):
    """Sent encoded on purpose. An unencoded `../..` is resolved by the HTTP
    client and never reaches the route, so that spelling would prove nothing
    about the server — and it is not the spelling an attacker would use."""
    pid = client.post("/api/projects", json={"name": "Vorhaben A"}).json()["id"]

    for path in ("%2e%2e/%2e%2e/escape.pdf", "a%2Fb%3Ac.pdf", "%00.pdf"):
        res = client.put(f"/api/projects/{pid}/files/{path}",
                         content=b"%PDF-1.4 test",
                         headers={"Content-Type": "application/pdf"})
        assert res.status_code == 400, (path, res.status_code)
    assert client.get(f"/api/projects/{pid}").json()["tree"] == []


def test_a_german_file_name_survives_upload_and_read_back(api, db):  # noqa: F811
    """The names in this corpus have umlauts and ß in them. They become a
    storage key, a path on somebody's disk and a header value on the way back,
    and each of those is a place they could be mangled."""
    from mpa_corpus import storage

    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    name = "945942_Bericht_Reibrührschweißen_2024.pdf"
    node = _upload(api, project["id"], f"kapitel/anhang/{name}",
                   b"%PDF-1.4 Zugversuch")

    assert node["name"] == name
    assert node["path"] == f"kapitel/anhang/{name}"
    ref = f"p{project['id']}/kapitel/anhang/{name}"
    assert storage.get("builtin").read(ref) == b"%PDF-1.4 Zugversuch"

    conn = db.connect()
    row = conn.execute("SELECT name, filename, storage_ref FROM files"
                       " WHERE id = ?", (node["id"],)).fetchone()
    conn.close()
    assert row["name"] == name and row["filename"] == name
    assert row["storage_ref"] == ref


# --- who owns the shape of a tree --------------------------------------------
#
# A project bound to a holder is a REFLECTION. `mirror.apply_inventory` adds a
# row for every path in a listing it does not know and removes every row a
# complete listing did not mention — so a rename made only HERE comes back
# under its old name and the renamed row disappears, and a delete made only
# here comes back as a new file with a new id and nothing derived from it.
#
# The way out of that is not to hide the gestures but to forward them, and
# whether they may be forwarded is the holder's to say: a source in the agent's
# configuration names what it allows, one permission per gesture. What the
# routes below enforce is exactly that list — no permission, no gesture, and an
# agent that is not connected permits nothing at all.

def _bind(db, project_id, instance="laptop-7", plugin="dir", path="berichte"):
    """Make an existing project a mirror of a directory, the way
    `mirrors.bind` does at creation."""
    from backend.services.corpus import mirrors

    conn = db.connect()
    try:
        mirrors.bind(conn, project_id, plugin, instance, path)
        conn.commit()
    finally:
        conn.close()


class _Agent:
    """An agent that has dialled in, without a socket under it.

    `channel.Connection` needs an event loop and a WebSocket; what the routes
    ask of it is what it offers, what those offers allow, and — when a gesture
    is forwarded — that it was asked. So this records the asking."""

    def __init__(self, instance_id="laptop-7", plugin_id="dir", write=()):
        from backend.services.corpus import channel

        self.instance = channel.Instance(
            plugin_id=plugin_id, instance_id=instance_id, uploads=bool(write),
            roots=({"path": "berichte", "label": "Berichte",
                    "create": "manual", "write": list(write)},))
        self.calls: list[tuple[str, dict]] = []

    def call(self, op, args=None, timeout=None):
        self.calls.append((op, dict(args or {})))
        return {}


@pytest.fixture()
def agent():
    """A connected agent for the duration of one test, and gone after it."""
    from backend.services.corpus import channel

    made: list[_Agent] = []

    def connect(**kwargs):
        one = _Agent(**kwargs)
        channel.register(one)
        made.append(one)
        return one

    yield connect
    channel.reset()


def test_a_project_that_lives_here_says_so_and_names_no_plugin(api):
    """The built-in store is the host's own provider, not a third party — and
    the surface has to be able to say which of the two it is looking at."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    assert project["source"] == {
        "kind": "builtin", "plugin": None, "instance": None, "path": None,
        "connected": True, "offered": True,
        "permissions": ["upload", "delete", "rename"]}

    node = _upload(api, project["id"], "bericht.pdf")
    assert node["can_rename"] is True
    assert node["can_delete"] is True


def test_a_mirrored_project_names_its_holder_and_whether_it_answers(api, db):  # noqa: F811
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _bind(db, project["id"])

    source = api.api_get_project(project["id"])["project"]["source"]
    assert source["kind"] == "mirror"
    assert source["plugin"] == "dir"
    assert source["instance"] == "laptop-7"
    assert source["path"] == "berichte"
    # Nothing has dialled in during this test, and an agent that is not
    # connected is not an agent that is gone — it is one a viewer will find no
    # bytes behind, which is worth saying and not worth guessing.
    assert source["connected"] is False


class _Holder:
    """A provider standing in for an agent that dials in: it takes anything,
    and it says so with a priority that beats the built-in store."""

    def __init__(self, provider_id="dir"):
        self.id = provider_id
        self.written = {}

    def accepts(self, content_type, size, name=""):
        return 1

    def put(self, ref, data):
        self.written[ref] = data

    def read(self, ref):
        return self.written[ref]

    def exists(self, ref):
        return ref in self.written

    def delete(self, ref):
        self.written.pop(ref, None)


def test_an_upload_into_a_mirrored_project_lands_at_its_holder(api, db, agent):  # noqa: F811
    """A file put into a mirrored project goes into the mirrored directory, and
    under the key a LISTING of that directory would give it — otherwise the
    next listing does not recognise the file it has just been handed."""
    agent(write=["upload"])
    holder = _Holder()
    storage.register(holder)
    try:
        project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
        _bind(db, project["id"])
        node = _upload(api, project["id"], "kapitel/scan.pdf")
    finally:
        storage.unregister("dir")

    assert node["storage_plugin"] == "dir"
    # instance, then the bound directory, then the path inside the project.
    assert holder.written == {"laptop-7/berichte/kapitel/scan.pdf":
                              b"%PDF-1.4 test"}


def test_a_holder_does_not_take_an_upload_meant_for_the_corpus(api, db, monkeypatch):  # noqa: F811
    """Placement decides on the file; the HOLDER is decided by the project.

    A holder's keys begin with an instance and a project that lives here names
    none, so a holder that won a placement would be handed a key it cannot
    resolve — and the answer would be a 502 for every upload in the platform,
    from the moment somebody started one agent that takes uploads."""
    monkeypatch.setenv("MPA_PLUGINS", "")
    holder = _Holder()
    storage.register(holder)
    try:
        project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
        node = _upload(api, project["id"], "bericht.pdf")
    finally:
        storage.unregister("dir")

    assert node["storage_plugin"] == "builtin"
    assert holder.written == {}


def test_a_plugin_with_an_address_still_takes_what_it_claims(api, db, monkeypatch):  # noqa: F811
    """The other half of the same rule: a plugin this deployment CALLS is not
    a holder — it has one place for its bytes and no instances — so it wins a
    placement exactly as it declared."""
    monkeypatch.setenv("MPA_PLUGINS", "vault=http://127.0.0.1:9999")
    vault = _Holder("vault")
    storage.register(vault)
    try:
        project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
        node = _upload(api, project["id"], "bericht.pdf")
    finally:
        storage.unregister("vault")

    assert node["storage_plugin"] == "vault"
    assert list(vault.written) == [f"p{project['id']}/bericht.pdf"]


def _mirrored(api, db, agent=None, write=(), path="kapitel/scan.pdf"):
    """A project with one file in it, bound to a holder — connected with the
    given permissions, or not connected at all."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], path)
    _bind(db, project["id"])
    # The file arrived here through an upload, so its key is the platform's.
    # A file of a mirror comes from a LISTING and carries the holder's key —
    # instance, bound directory, path inside it — and that is what a rename
    # has to carry along, so the fixture says it the way a listing would.
    conn = db.connect()
    conn.execute(
        "UPDATE files SET storage_plugin = 'dir',"
        " storage_ref = 'laptop-7/berichte/' || path_in_project"
        " WHERE project_id = ? AND storage_ref IS NOT NULL", (project["id"],))
    conn.commit()
    conn.close()
    holder = agent(write=write) if agent is not None else None
    return project, holder


def test_a_mirror_whose_holder_is_away_permits_nothing(api, db):  # noqa: F811
    """Not reachable is not gone — the files stay — but a change nobody can
    carry out must not be recorded as though somebody had."""
    project, _ = _mirrored(api, db)

    tree = api.api_get_project(project["id"])["tree"]
    folder = tree[0]
    scan = folder["children"][0]
    assert folder["can_rename"] is False and folder["can_delete"] is False
    assert scan["can_rename"] is False and scan["can_delete"] is False

    with pytest.raises(HTTPException) as exc:
        api.api_move_file(scan["id"], api.FilePatch(name="anders.pdf"), None)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        api.api_delete_file(scan["id"], None)
    assert exc.value.status_code == 409

    # And nothing happened: the refusal is before the write, not after it.
    again = api.api_get_project(project["id"])["tree"][0]["children"][0]
    assert again["name"] == "scan.pdf"


def test_a_read_only_directory_refuses_the_same_three_gestures(api, db, agent):  # noqa: F811
    """The holder is here and answering; this directory is simply shared for
    reading. Read-only is the default and it is the directory's property, not
    the machine's."""
    project, _ = _mirrored(api, db, agent, write=())
    scan = api.api_get_project(project["id"])["tree"][0]["children"][0]
    assert scan["can_rename"] is False and scan["can_delete"] is False

    for gesture in (lambda: api.api_move_file(scan["id"],
                                              api.FilePatch(name="x.pdf"), None),
                    lambda: api.api_delete_file(scan["id"], None),
                    lambda: _upload(api, project["id"], "neu.pdf")):
        with pytest.raises(HTTPException) as exc:
            gesture()
        assert exc.value.status_code == 409


def test_a_scope_is_not_a_rename(api, db, agent):  # noqa: F811
    """What a file is analysed for is this platform's business, not the
    holder's: a read-only share, or a holder that is away, still takes a
    scope on a file and on a folder — and the holder is not asked anything."""
    for holder_here in (True, False):
        project, holder = _mirrored(api, db, agent if holder_here else None,
                                    write=())
        folder = api.api_get_project(project["id"])["tree"][0]
        scan = folder["children"][0]

        out = api.api_move_file(scan["id"], api.FilePatch(aspects=["full"]), None)
        assert out["aspects"] == ["full"] and out["name"] == "scan.pdf"
        api.api_move_file(folder["id"], api.FilePatch(aspects=["standard"]), None)
        # Naming the place it already has is not a move either.
        api.api_move_file(scan["id"], api.FilePatch(name="scan.pdf",
                                                    parent_id=folder["id"],
                                                    aspects=[]), None)
        if holder is not None:
            assert holder.calls == []

        # A real rename in the same share is still refused.
        with pytest.raises(HTTPException) as exc:
            api.api_move_file(scan["id"], api.FilePatch(name="x.pdf",
                                                        aspects=["full"]), None)
        assert exc.value.status_code == 409
        conn = db.connect()
        rows = conn.execute(
            "SELECT aspects FROM files WHERE id = ?", (scan["id"],)).fetchone()
        conn.close()
        assert rows["aspects"] in (None, "", "[]"), \
            "a refused patch writes no part of itself"


def test_the_tree_offers_exactly_what_the_source_allows(api, db, agent):  # noqa: F811
    """One permission per gesture, and having one does not imply the other:
    what the interface draws is what the holder listed."""
    project, _ = _mirrored(api, db, agent, write=["delete"])
    scan = api.api_get_project(project["id"])["tree"][0]["children"][0]
    assert scan["can_delete"] is True
    assert scan["can_rename"] is False

    source = api.api_get_project(project["id"])["project"]["source"]
    assert source["permissions"] == ["delete"]
    assert source["connected"] is True and source["offered"] is True


def test_a_delete_the_holder_allows_happens_at_the_holder(api, db, agent):  # noqa: F811
    """Removing the row alone would put the file back at the next listing: in
    a mirror the corpus IS the directory, so the file goes there or nowhere."""
    project, holder = _mirrored(api, db, agent, write=["delete"])
    scan = api.api_get_project(project["id"])["tree"][0]["children"][0]

    api.api_delete_file(scan["id"], None)

    assert holder.calls == [("delete", {"path": "berichte/kapitel/scan.pdf"})]
    assert api.api_get_project(project["id"])["tree"][0]["children"] == []


def test_a_rename_the_holder_allows_moves_the_file_and_its_key(api, db, agent):  # noqa: F811
    """The key a holder is asked with IS the path, so a rename that left the
    key behind would leave a row pointing at a file that is no longer there —
    and the reader would call it "not readable right now", which is the
    sentence reserved for an agent that is away."""
    project, holder = _mirrored(api, db, agent, write=["rename"])
    scan = api.api_get_project(project["id"])["tree"][0]["children"][0]

    api.api_move_file(scan["id"], api.FilePatch(name="anders.pdf"), None)

    assert holder.calls == [("rename", {"path": "berichte/kapitel/scan.pdf",
                                        "to": "berichte/kapitel/anders.pdf"})]
    conn = db.connect()
    ref = conn.execute("SELECT storage_ref FROM files WHERE id = ?",
                       (scan["id"],)).fetchone()["storage_ref"]
    conn.close()
    assert ref == "laptop-7/berichte/kapitel/anders.pdf"


def test_a_renamed_folder_takes_the_keys_below_it_along(api, db, agent):  # noqa: F811
    project, holder = _mirrored(api, db, agent, write=["rename"])
    folder = api.api_get_project(project["id"])["tree"][0]
    scan = folder["children"][0]

    api.api_move_file(folder["id"], api.FilePatch(name="anhang"), None)

    assert holder.calls == [("rename", {"path": "berichte/kapitel",
                                        "to": "berichte/anhang"})]
    conn = db.connect()
    ref = conn.execute("SELECT storage_ref FROM files WHERE id = ?",
                       (scan["id"],)).fetchone()["storage_ref"]
    conn.close()
    assert ref == "laptop-7/berichte/anhang/scan.pdf"


def test_a_holder_that_refuses_leaves_the_corpus_as_it_was(api, db, agent):  # noqa: F811
    """The holder is asked FIRST. A file the platform could not delete stays a
    file the platform lists, which is the state a person can retry from."""
    from backend.services.corpus import channel

    project, holder = _mirrored(api, db, agent, write=["delete"])
    scan = api.api_get_project(project["id"])["tree"][0]["children"][0]

    def refuse(op, args=None, timeout=None):
        raise channel.ChannelError("the file is open somewhere else")

    holder.call = refuse
    with pytest.raises(HTTPException) as exc:
        api.api_delete_file(scan["id"], None)
    assert exc.value.status_code == 502
    assert api.api_get_project(project["id"])["tree"][0]["children"][0]["id"] \
        == scan["id"]


def test_a_directory_that_is_no_longer_offered_says_so(api, db, agent):  # noqa: F811
    """A folder renamed on the share, or taken out of the agent's
    configuration. What is in the corpus stays readable — this platform keeps
    what it needs and is not a second copy of that share — and nothing more
    arrives from it."""
    project, holder = _mirrored(api, db, agent, write=["upload"])
    holder.instance.roots = ({"path": "andere", "write": ["upload"]},)

    source = api.api_get_project(project["id"])["project"]["source"]
    assert source["connected"] is True
    assert source["offered"] is False
    assert source["permissions"] == []
    with pytest.raises(HTTPException) as exc:
        _upload(api, project["id"], "neu.pdf")
    assert exc.value.status_code == 409
    # The file that is already there is untouched by any of it.
    assert api.api_get_project(project["id"])["tree"][0]["children"][0]["name"] \
        == "scan.pdf"


def test_a_folder_in_a_mirror_appears_when_a_file_does(api, db, agent):  # noqa: F811
    """There is no verb for an empty directory: an upload makes the folders on
    the way to its file, and a folder made here alone would be a row the next
    listing removes."""
    project, _ = _mirrored(api, db, agent, write=["upload", "rename", "delete"])
    with pytest.raises(HTTPException) as exc:
        api.api_create_folder(project["id"], api.FolderIn(name="anhang"), None)
    assert exc.value.status_code == 409


def test_the_whole_mirrored_project_can_still_be_let_go(api, db):  # noqa: F811
    """The escape hatch, and the reason refusing one file is not a dead end:
    unbinding is deleting the project, which takes the reflection and leaves
    the holder's directory untouched."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "bericht.pdf")
    _bind(db, project["id"])

    api.api_delete_project(project["id"], None)
    assert api.api_list_projects()["total"] == 0


# --- placement ----------------------------------------------------------------
# `before_id` is three-valued through `exclude_unset` and each value is a
# different instruction. The route is where that distinction is made, so it is
# tested here rather than only in the engine's suite.

def test_a_drag_moves_and_places_in_one_request(api):
    """One gesture, one request: a node dragged into a folder and dropped
    between two of its rows changes parent and position at once, and a client
    that had to send two would show the intermediate state."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "anhang/a.pdf")
    _upload(api, project["id"], "anhang/b.pdf")
    loose = _upload(api, project["id"], "c.pdf")
    folder = next(n for n in api.api_get_project(project["id"])["tree"]
                  if n["name"] == "anhang")
    first = folder["children"][0]

    api.api_move_file(loose["id"],
                      api.FilePatch(parent_id=folder["id"],
                                    before_id=first["id"]), None)

    [moved] = [n for n in api.api_get_project(project["id"])["tree"]
               if n["name"] == "anhang"]
    assert [n["name"] for n in moved["children"]] == ["c.pdf", "a.pdf", "b.pdf"]
    assert moved["children"][0]["path"] == "anhang/c.pdf"


def test_a_patch_that_names_no_position_leaves_the_order_alone(api):
    """The same distinction the primary file needs: absent is not `null`."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "a.pdf")
    _upload(api, project["id"], "b.pdf")
    tree = api.api_get_project(project["id"])["tree"]
    api.api_move_file(tree[0]["id"], api.FilePatch(before_id=None), None)
    assert [n["name"] for n in api.api_get_project(project["id"])["tree"]] \
        == ["b.pdf", "a.pdf"]

    # Now a rename that says nothing about position: it must not move.
    api.api_move_file(tree[0]["id"], api.FilePatch(name="z.pdf"), None)
    assert [n["name"] for n in api.api_get_project(project["id"])["tree"]] \
        == ["b.pdf", "z.pdf"]


def test_placing_before_a_node_of_another_folder_is_a_400(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "anhang/a.pdf")
    loose = _upload(api, project["id"], "c.pdf")
    folder = next(n for n in api.api_get_project(project["id"])["tree"]
                  if n["name"] == "anhang")

    with pytest.raises(HTTPException) as exc:
        api.api_move_file(loose["id"],
                          api.FilePatch(before_id=folder["children"][0]["id"]),
                          None)
    assert exc.value.status_code == 400


def test_a_mirrored_node_may_not_be_placed_either(api, db):  # noqa: F811
    """A placement is a statement about a listing, and in a mirrored project
    the listing is the holder's — the next inventory would restore it."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "a.pdf")
    _upload(api, project["id"], "b.pdf")
    tree = api.api_get_project(project["id"])["tree"]
    _bind(db, project["id"])

    with pytest.raises(HTTPException) as exc:
        api.api_move_file(tree[0]["id"], api.FilePatch(before_id=None), None)
    assert exc.value.status_code == 409
    assert [n["name"] for n in api.api_get_project(project["id"])["tree"]] \
        == ["a.pdf", "b.pdf"]


# --- download ------------------------------------------------------------------

def _zip_names(response):
    import zipfile
    with zipfile.ZipFile(response.path) as archive:
        return sorted(archive.namelist())


def test_a_project_downloads_as_a_zip_of_its_paths(api):
    """The archive mirrors the tree: the path INSIDE the zip is the path
    inside the project, so unzipping gives the folders back."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "bericht.pdf")
    _upload(api, project["id"], "anhang/messung.pdf")

    response = api.api_archive(project["id"], None)
    try:
        assert _zip_names(response) == ["anhang/messung.pdf", "bericht.pdf"]
        assert response.filename == "Vorhaben A.zip"
    finally:
        os.unlink(response.path)


def test_one_folder_downloads_without_the_project_around_it(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "bericht.pdf")
    _upload(api, project["id"], "anhang/messung.pdf")
    folder = next(n for n in api.api_get_project(project["id"])["tree"]
                  if n["name"] == "anhang")

    response = api.api_archive(project["id"], None, folder=folder["id"])
    try:
        # Relative to the folder — otherwise unzipping "anhang" gives a
        # directory called "anhang" holding a directory called "anhang".
        assert _zip_names(response) == ["messung.pdf"]
        assert response.filename == "anhang.zip"
    finally:
        os.unlink(response.path)


def test_a_file_is_not_a_folder_to_download(api):
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    node = _upload(api, project["id"], "bericht.pdf")
    with pytest.raises(HTTPException) as exc:
        api.api_archive(project["id"], None, folder=node["id"])
    assert exc.value.status_code == 404


def test_bytes_that_cannot_be_read_are_named_rather_than_fatal(api, db):  # noqa: F811
    """A mirrored project whose holder is offline would otherwise download as
    an error page. What is missing is listed, and everything readable is in."""
    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    _upload(api, project["id"], "da.pdf")
    gone = _upload(api, project["id"], "weg.pdf")
    conn = db.connect()
    conn.execute("UPDATE files SET storage_ref = NULL WHERE id = ?",
                 (gone["id"],))
    conn.commit()
    conn.close()

    response = api.api_archive(project["id"], None)
    try:
        assert _zip_names(response) == ["FEHLENDE-DATEIEN.txt", "da.pdf"]
    finally:
        os.unlink(response.path)

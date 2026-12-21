"""A group analyses its holdings with pipelines of its own (2026-10-15).

"the groups should be able to modify the analysis pipelines, as their content
might differ drastically". The engine knows a group's analysis as a DOMAIN
(`mpa_corpus.domains`): its pipelines, its adopted run, its levels, and the
projects its pipelines compute — its own and the ones shared into it. The
standard pipeline is the installation's domain, no group's (2026-11-13). A new
group inherits it until its admins make their own (2026-10-25, see
`test_a_group_inherits_the_default_pipeline.py`); A and B here have made theirs,
a copy of the standard primary pipeline that their admins change and nobody
else's.

The world: group A (carla admin, anna member) holds "Alpha" with alpha.pdf,
group B (bernd admin) holds "Beta" with beta.pdf, root is the global admin.
"""
from __future__ import annotations

import pytest

from backend.data import access, configs
from mpa_corpus import domains
from mpa_corpus import graph as pipelines
from mpa_corpus import runs

PDF = b"%PDF-1.4 a report"


@pytest.fixture()
def world(db, monkeypatch, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services import auth
    from mpa_corpus import plugins as contract

    monkeypatch.setattr(contract, "declared_media_type",
                        lambda ext: "application/pdf"
                        if ext.lstrip(".").lower() == "pdf" else "")
    with TestClient(app) as client:
        root = sign_in(client, "root", admin=True)
        people = {"root": root["id"]}
        for name in ("anna", "bernd", "carla"):
            people[name] = auth.create_user(name, "lange-passphrase")["id"]
        groups = {}
        for name in ("A", "B"):
            res = client.post("/api/groups", json={"name": name})
            assert res.status_code == 200, res.text
            groups[name] = res.json()["id"]
            own = client.post(f"/api/groups/{groups[name]}/pipeline")
            assert own.status_code == 200, own.text
        for who, group, role in (("carla", "A", "admin"), ("anna", "A", "member"),
                                 ("bernd", "B", "admin")):
            assert client.put(f"/api/groups/{groups[group]}/members/{people[who]}",
                              json={"role": role}).status_code == 200
        projects, files = {}, {}
        for name, group in (("Alpha", "A"), ("Beta", "B")):
            pid = client.post("/api/projects", json={
                "name": name, "group_id": groups[group]}).json()["id"]
            up = client.put(f"/api/projects/{pid}/files/{name.lower()}.pdf",
                            content=PDF, headers={"content-type": "application/pdf"})
            assert up.status_code == 200, up.text
            projects[name], files[name] = pid, up.json()["id"]
        yield {"client": client, "people": people, "groups": groups,
               "projects": projects, "files": files, "db": db}


def _as(world, name):
    client = world["client"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={
        "username": name, "password": "lange-passphrase"})
    assert res.status_code == 200, res.text
    return client


def _pipelines(client) -> list[dict]:
    res = client.get("/api/admin/pipelines")
    assert res.status_code == 200, res.text
    return res.json()["pipelines"]


def _analysed(conn, pipeline: dict) -> set[int]:
    clause, params = domains.analysed_sql(pipeline, "u")
    return {int(r[0]) for r in conn.execute(
        f"SELECT u.id FROM files u WHERE 1 = 1{clause}", params)}


def test_a_group_that_makes_its_own_starts_with_a_copy_of_the_default(world):
    conn = world["db"].connect()
    try:
        base = pipelines.active_pipeline(conn)
        for group in ("A", "B"):
            domain = access.domain_of_group(conn, world["groups"][group])
            own = pipelines.active_pipeline(conn, domain)
            assert own["domain"] == domain and own["id"] != base["id"]
            # The same steps, so nothing is computed twice.
            assert sorted(n["step_key"] for n in own["nodes"]) \
                == sorted(n["step_key"] for n in base["nodes"])
            adopted = runs.used(conn, domain)
            assert adopted is not None
            assert int(adopted["pipeline_id"]) == int(own["id"])
    finally:
        conn.close()


def test_a_group_admin_sees_and_changes_only_the_own_groups_pipelines(world):
    carla = _as(world, "carla")
    mine = _pipelines(carla)
    assert len(mine) == 1 and "A" in mine[0]["name"]
    pid = mine[0]["id"]
    assert carla.get(f"/api/admin/pipelines/{pid}").status_code == 200
    assert carla.put(f"/api/admin/pipelines/{pid}", json={
        "description": "Werkstoffe"}).status_code == 200
    theirs = _pipelines(_as(world, "bernd"))[0]["id"]
    carla = _as(world, "carla")
    assert carla.get(f"/api/admin/pipelines/{theirs}").status_code == 404
    assert carla.put(f"/api/admin/pipelines/{theirs}", json={
        "description": "x"}).status_code == 404
    # A member of the group runs nothing.
    anna = _as(world, "anna")
    assert anna.get("/api/admin/pipelines").status_code == 403
    assert anna.get(f"/api/admin/pipelines/{pid}").status_code == 403
    # The model brake and the cleanup stay the global admin's.
    carla = _as(world, "carla")
    assert carla.get("/api/admin/cleanup").status_code == 403


def test_a_new_pipeline_is_made_in_the_group_one_reads_in(world):
    carla = _as(world, "carla")
    made = carla.post("/api/admin/pipelines", json={"name": "Zweite A"})
    assert made.status_code == 200, made.text
    conn = world["db"].connect()
    try:
        assert domains.of_pipeline(conn, made.json()["id"]) == world["groups"]["A"]
    finally:
        conn.close()
    assert {p["name"] for p in _pipelines(carla)} >= {"Zweite A"}
    assert "Zweite A" not in {p["name"] for p in _pipelines(_as(world, "bernd"))}


def test_a_groups_pipeline_computes_its_projects_and_the_shared_ones(world):
    conn = world["db"].connect()
    try:
        a = pipelines.active_pipeline(conn, world["groups"]["A"])
        b = pipelines.active_pipeline(conn, world["groups"]["B"])
        assert _analysed(conn, a) == {world["files"]["Alpha"]}
        assert _analysed(conn, b) == {world["files"]["Beta"]}
    finally:
        conn.close()
    root = _as(world, "root")
    assert root.post(f"/api/projects/{world['projects']['Beta']}/shares", json={
        "group_id": world["groups"]["A"], "role": "read"}).status_code == 200
    conn = world["db"].connect()
    try:
        a = pipelines.active_pipeline(conn, world["groups"]["A"])
        assert _analysed(conn, a) == {world["files"]["Alpha"], world["files"]["Beta"]}
        # Computed for A's data state, live only in its own group.
        assert domains.owns_file(conn, a, world["files"]["Alpha"])
        assert not domains.owns_file(conn, a, world["files"]["Beta"])
        b = pipelines.active_pipeline(conn, world["groups"]["B"])
        assert domains.owns_file(conn, b, world["files"]["Beta"])
    finally:
        conn.close()


def test_each_group_reads_its_own_data_state(world):
    conn = world["db"].connect()
    try:
        a = access.domain_of_group(conn, world["groups"]["A"])
        b = access.domain_of_group(conn, world["groups"]["B"])
        state_a = configs.resolve_data_state(conn, domain=a, anywhere=False)
        state_b = configs.resolve_data_state(conn, domain=b, anywhere=False)
        assert state_a["run_id"] == runs.used_id(conn, a)
        assert state_b["run_id"] == runs.used_id(conn, b)
        assert state_a["run_id"] != state_b["run_id"]
        # A run named from another group is not read there.
        foreign = configs.resolve_data_state(conn, run_id=state_b["run_id"],
                                             domain=a, anywhere=False)
        assert foreign["run_id"] == state_a["run_id"]
    finally:
        conn.close()


def test_a_turn_reads_its_groups_state(world):
    from backend.services.agentgraph import engine

    _as(world, "anna")
    anna = {"id": world["people"]["anna"], "username": "anna"}
    out = engine._with_own({}, [], anna)
    assert out[access.GROUP] == world["groups"]["A"]


def test_the_runs_page_and_its_status_are_the_groups(world):
    carla = _as(world, "carla")
    listed = carla.get("/api/pipelines/runs")
    assert listed.status_code == 200, listed.text
    names = {p["name"] for p in listed.json()["pipelines"]}
    assert names and all("A" in n for n in names)
    assert carla.get("/api/pipelines/runs/status").status_code == 200
    assert _as(world, "anna").get("/api/pipelines/runs").status_code == 403


def test_the_levels_are_the_groups(world):
    carla = _as(world, "carla")
    levels = carla.get("/api/admin/aspect-levels").json()["levels"]
    renamed = [{**levels[0], "label": {"de": "Grundstufe", "en": "Base"}},
               *levels[1:]]
    res = carla.put("/api/admin/aspect-levels", json={"levels": renamed})
    assert res.status_code == 200, res.text
    assert carla.get("/api/admin/aspect-levels").json()["customized"] is True
    bernd = _as(world, "bernd")
    theirs = bernd.get("/api/admin/aspect-levels").json()
    assert theirs["customized"] is False
    assert theirs["levels"][0].get("label") != {"de": "Grundstufe", "en": "Base"}


def test_a_deleted_group_takes_its_analysis_along(world):
    root = _as(world, "root")
    gid = world["groups"]["B"]
    res = root.delete(f"/api/groups/{gid}",
                      params={"move_to": world["groups"]["A"]})
    assert res.status_code == 200, res.text
    conn = world["db"].connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM pipelines WHERE domain = ?",
                            (gid,)).fetchone()[0] == 0
        assert runs.used_id(conn, gid) is None
    finally:
        conn.close()


def test_the_editor_names_its_dataset_without_the_runs_page(world):
    # The dataset button reads the editor's own payload: the newest run of
    # each pipeline and the run the group reads, no runs-page fetch.
    carla = _as(world, "carla")
    body = carla.get("/api/admin/pipelines").json()
    newest = body["pipelines"][0]["newest_run"]
    assert newest is not None and newest["number"] == 1
    assert newest["id"] == body["used_run_id"]

"""The analysis levels as the dialog edits them, and the question asked before
one is lowered.

One list for the deployment (`aspects.LEVELS_SETTING`), each level one aspect,
served with a flag saying whether the graph serves it — the dialog shows a
level the picker hides. And a project
page asks `…/aspects/preview` before it takes an aspect away, so the number of
documents that stop being analysed is on screen before the click that does it.

Routes are called as functions with the guard lifted, as in
`test_projects_api.py`; that the guard is there is the last test.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient


@pytest.fixture()
def api(db, as_root):                                            # noqa: F811
    api = as_root
    # The default graph, whose tiers the seed levels stand for — without a
    # pipeline nothing is served and every level would be hidden.
    from backend.data import connect
    from mpa_corpus import graph as pipelines
    conn = connect()
    try:
        pipelines.ensure_seeded(conn)
    finally:
        conn.close()
    return api


def _names(payload):
    return [lv["id"] for lv in payload["levels"]]


def test_the_seed_levels_are_served_until_somebody_changes_them(api):
    payload = api.api_aspect_levels(None)
    assert _names(payload) == ["minimal", "minimal-plus", "standard", "full"]
    assert payload["customized"] is False
    assert all(lv["served"] for lv in payload["levels"])
    assert payload["defaults"][0]["name_de"] == "Minimal"


def test_a_saved_list_is_what_the_projects_page_offers(api):
    api.api_set_aspect_levels(api.AspectLevelsIn(levels=[
        {"id": "full", "name_de": "Gründlich", "name_en": "Thorough"},
        {"id": "minimal", "name_de": "Nur Text", "name_en": "Text only",
         "hint_de": "Schnell.", "hint_en": "Fast."},
        {"id": "docx/tables", "name_de": "Tabellen", "name_en": "Tables"},
    ]), None)

    payload = api.api_aspect_levels(None)
    assert payload["customized"] is True
    assert {lv["id"]: lv["served"] for lv in payload["levels"]} == \
        {"full": True, "minimal": True, "docx/tables": False}

    offered = api.api_list_projects()["aspect_levels"]
    assert [lv["id"] for lv in offered] == ["full", "minimal"]
    assert offered[1]["name_de"] == "Nur Text"


def test_null_goes_back_to_the_seed(api):
    api.api_set_aspect_levels(api.AspectLevelsIn(levels=[
        {"id": "minimal", "name_de": "Nur Text"}]), None)
    payload = api.api_set_aspect_levels(api.AspectLevelsIn(levels=None), None)
    assert payload["customized"] is False
    assert _names(payload) == ["minimal", "minimal-plus", "standard", "full"]


def test_a_list_that_would_make_the_picker_lie_is_a_400(api):
    with pytest.raises(HTTPException) as caught:
        api.api_set_aspect_levels(api.AspectLevelsIn(levels=[
            {"id": "minimal", "name_de": "A"},
            {"id": "minimal", "name_de": "B"}]), None)
    assert caught.value.status_code == 400


def test_an_empty_project_loses_nothing(api):
    created = api.api_create_project(
        api.ProjectIn(name="Vorhaben A", aspects=["full"]), None)
    out = api.api_preview_aspect_change(
        created["id"], api.AspectChangeIn(aspects=["minimal"]), None)
    # A zero rather than an error: the surface applies straight away.
    assert out == {"documents": 0, "aspects": [], "steps": []}


def test_lowering_a_project_is_counted_before_it_happens(api):
    from backend.data import connect
    from mpa_corpus import aspects

    created = api.api_create_project(
        api.ProjectIn(name="Vorhaben A", aspects=["full"]), None)
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO files (project_id, name, path_in_project, content_type)"
            " VALUES (?, 'Bericht.pdf', 'Bericht.pdf', 'application/pdf')",
            (created["id"],))
        aspects.resolve_project(conn, created["id"])
        conn.commit()
    finally:
        conn.close()

    out = api.api_preview_aspect_change(
        created["id"], api.AspectChangeIn(aspects=["minimal"]), None)
    assert out["documents"] == 1
    assert out["aspects"] == [{"aspect": "full", "documents": 1}]
    # Asking changed nothing.
    assert api.api_get_project(created["id"])["project"]["aspects"] == ["full"]


def test_an_unknown_project_is_a_404(api):
    with pytest.raises(HTTPException) as caught:
        api.api_preview_aspect_change(
            404, api.AspectChangeIn(aspects=[]), None)
    assert caught.value.status_code == 404


def test_every_one_of_them_is_admin(db):                         # noqa: F811
    from backend.api import app
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/admin/aspect-levels").status_code == 401
        assert anonymous.put("/api/admin/aspect-levels",
                             json={"levels": None}).status_code == 401
        assert anonymous.post("/api/projects/1/aspects/preview",
                              json={"aspects": []}).status_code == 401

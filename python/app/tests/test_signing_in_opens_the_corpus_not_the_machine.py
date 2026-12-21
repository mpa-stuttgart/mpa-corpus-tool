"""What a sign-in buys, in one place.

Since 2026-10-14 it buys the corpus itself: who may read a project is a
property of a person (`backend.data.access`), so nothing of the corpus answers
without one (`backend.api.gate`). Until then reading was open and a sign-in
bought a person only their own rows — the chat history and the stored
comparisons — which it still does (the comparisons once a group opens them).

Steering is a different question and not this one. The machine that derives
the corpus wants an admin, and a signed-in reader who is none is refused there
as before: opening the corpus to a person is never opening the controls.

The assertions are about the GUARD and not the payload: a route on an empty
corpus answers 200 or 404 depending on what it was asked for, and either way
it looked. Only 401 (and 403 for the machine) means it refused to.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def anonymous(db):                                               # noqa: F811
    from backend.api import app
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def reader(db, sign_in):                                         # noqa: F811
    """Signed in, no admin, in no group."""
    from backend.api import app
    with TestClient(app) as c:
        sign_in(c, "leser", admin=False)
        yield c


#: Reading the corpus.
CORPUS = [
    "/api/search?q=Zugversuch",
    "/api/filters",
    "/api/doc?file=bericht.pdf",
    "/api/content/1",
    "/api/items/mpa/page/1/media",
    "/api/configs",
    "/api/plugins",
    "/api/projects",
]

#: The machine that derives the corpus: runs, steps, results, traces. The
#: admins of a group run its pipelines (2026-10-15), like the editor — a run
#: carries prompts, failures and configuration, and that is not the corpus.
MACHINE = [
    "/api/files/1/hierarchy",
    "/api/items/mpa/page/1/text",
    "/api/pipelines/runs",
    "/api/pipelines/runs/status",
    "/api/pipelines/runs/view/1",
    "/api/pipelines/1/steps/describe/errors",
    "/api/pipelines/1/steps/human/review",
    "/api/pipelines/1/steps/describe/results",
    "/api/pipelines/1/steps/describe/example",
    "/api/pipelines/1/steps/describe/vector?item_id=1",
    "/api/pipelines/1/items/mpa/page/1/trace",
    "/api/pipelines/1/documents/problems",
]

#: A person's own rows.
MINE = [
    "/api/chats",
]

#: Rows of a person's own behind a group's permission: the direct comparison
#: is opened to a group's members by its admins (2026-12-14), and a reader in
#: no group has no group to compare in.
OPENED = [
    "/api/comparisons",
]


@pytest.mark.parametrize("path", CORPUS + MINE + OPENED + MACHINE)
def test_nothing_answers_without_a_name(anonymous, path):
    assert anonymous.get(path).status_code == 401, path


@pytest.mark.parametrize("path", CORPUS + MINE)
def test_a_signed_in_reader_is_answered(reader, path):
    assert reader.get(path).status_code not in (401, 403), path


@pytest.mark.parametrize("path", OPENED)
def test_comparing_is_opened_by_a_group(reader, path):
    assert reader.get(path).status_code == 403, path


@pytest.mark.parametrize("path", MACHINE)
def test_watching_the_machine_is_admin(reader, path):
    # 403, or 404 for somebody in no group: there is no group whose machine
    # it could be (`deps.require_machine`).
    assert reader.get(path).status_code in (403, 404), path


def test_steering_is_still_admin(reader):
    """The other axis, so that opening the corpus is never read as opening the
    controls: one route from each half of the admin surface."""
    assert reader.get("/api/admin/documents").status_code in (403, 404)
    assert reader.get("/api/admin/pipelines").status_code in (403, 404)
    assert reader.post("/api/admin/pipelines/1/pause",
                       json={"paused": True}).status_code in (403, 404)

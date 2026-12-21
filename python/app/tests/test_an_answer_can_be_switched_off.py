"""An operator can take ONE derived answer out of the corpus.

Everything a piece of a file contributes is derived, and derived badly often
enough: a transcription of a smeared scan, a description of a picture the model
misread, an embedding of either. The two answers to "this one is wrong" were to
leave it in the corpus or to recompute the whole step, and neither of them says
that.

`item_exclusions` is the third, and it is deliberately narrow. It stops the
corpus OFFERING a row and goes on holding it; it belongs to one publishing step,
so switching off what one pipeline published leaves the other pipeline's reading
of the same item alone; and the three channels — the published reading, its
vector, the picture's vector — are separate rows, because a bad visual
embedding over a good description is a real thing to want to turn off.

Separate rows and not separate GESTURES: a reading and the vector made of it
come from one step under one key, so they are switched together and the
picture's vector on its own.
"""

from __future__ import annotations

import numpy as np
import pytest

from mpa_corpus import exclusions, graph as pipelines
from mpa_corpus import projection, testing
from mpa_corpus.testing import seed_document as _doc


def _as_admin(fn, *args, **kw):
    """Call the route as a function — the authorisation is tested where it
    lives, the behaviour here. Only the SWITCH needs it: throwing an answer out
    of the corpus is admin, seeing that it is out is open."""
    import backend.api.routes.pipelines as pipelines_api

    class _Req:
        pass

    admin = pipelines_api.require_machine
    pipelines_api.require_machine = lambda *a, **k: {"username": "chef", "isAdmin": True}
    try:
        return fn(*args, _Req(), **kw)
    finally:
        pipelines_api.require_machine = admin


def _switch(item_type, item_id, step_key, channels, excluded):
    import backend.api.routes.pipelines as pipelines_api
    from backend.api.models import ItemExclusionRequest

    if isinstance(channels, str):
        channels = [channels]
    return _as_admin(
        pipelines_api.api_item_exclusion, item_type, item_id,
        ItemExclusionRequest(step_key=step_key, channels=channels,
                             excluded=excluded))


@pytest.fixture()
def corpus(db):
    """Two pages of one report, published and embedded by the seeded graph."""
    conn = db.connect()
    pipelines.ensure_seeded(conn)
    pipeline_id = pipelines.active_pipeline(conn)["id"]
    graph = pipelines.graph_of(conn, pipeline_id)
    by_id = {n["node_id"]: n for n in graph["nodes"]}
    publish = by_id["project_page"]["step_key"]

    page_ids = _doc(conn, doc_id=1, pages=2)
    for page, text, vec in ((page_ids[0], "Zugversuch an der Probe", [1.0, 0.0]),
                            (page_ids[1], "Kerbschlagbiegeversuch", [0.9, 0.1])):
        projection.put_item_text(conn, "mpa/page", page, 1, text,
                                 step_key=publish)
        conn.execute(
            "INSERT INTO item_vectors (item_type, item_id, step_key, model,"
            " dim, vector, embedded_at)"
            " VALUES (?,?,?,?,2,?, '2026-08-17T00:00:00Z')",
            ("mpa/page", page, publish, "qwen3-embedding:4b",
             np.asarray(vec, dtype=np.float32).tobytes()))
    conn.commit()
    yield conn, pipeline_id, publish, page_ids
    conn.close()


def _found(conn, query, steps=None):
    from backend.data.search import search_pages_tolerant, shared

    filters = shared.with_state(conn, None, {"text_steps": steps} if steps
                                else {"text_steps": None})
    hits, _hints, _ladder = search_pages_tolerant(conn, query, filters=filters)
    return [h["item_id"] for h in hits]


def test_a_switched_off_reading_is_not_found(corpus):
    conn, _pid, publish, pages = corpus

    assert _found(conn, "Zugversuch") == [pages[0]]

    _switch("mpa/page", pages[0], publish, exclusions.TEXT, True)

    assert _found(conn, "Zugversuch") == []
    # And back: the row was never gone, so nothing has to be recomputed.
    _switch("mpa/page", pages[0], publish, exclusions.TEXT, False)
    assert _found(conn, "Zugversuch") == [pages[0]]


def test_the_row_is_still_there_to_be_read(corpus):
    """Excluded means "not found", not "not there". The division of the file
    draws it, so a person can see what they switched off and switch it back."""
    conn, _pid, publish, pages = corpus
    import backend.api.routes.pipelines as pipelines_api

    _switch("mpa/page", pages[0], publish, exclusions.TEXT, True)
    tree = _as_admin(pipelines_api.api_file_hierarchy, 1)

    reading, = tree["items"][0]["readings"]
    assert reading["preview"].startswith("Zugversuch")
    assert reading["excluded"] is True
    assert reading["step_key"] == publish
    assert reading["live"] is True
    assert tree["items"][1]["readings"][0]["excluded"] is False


def test_a_switched_off_vector_is_no_longer_near_anything(corpus):
    conn, pipeline_id, publish, pages = corpus
    import backend.api.routes.pipelines as pipelines_api

    def near(item_id):
        return [n["target_id"] for n in _as_admin(
            pipelines_api.api_step_vector,
            pipeline_id, "project_page", item_id)["neighbors"]]

    assert near(pages[0]) == [pages[1]]

    _switch("mpa/page", pages[1], publish, exclusions.VECTOR, True)

    assert near(pages[0]) == []
    # The other channel is untouched — one switch, one index. Asked of the
    # reading that owns the vector, because they share a step key.
    tree = _as_admin(pipelines_api.api_file_hierarchy, 1)
    reading, = tree["items"][1]["readings"]
    assert reading["excluded"] is False
    assert reading["vector"]["excluded"] is True


def test_switching_off_one_reading_leaves_the_other_pipelines_alone(corpus):
    """The rule that makes this belong to a data set: every pipeline publishes
    its own reading since 2026-08-26, and an exclusion names one of them."""
    conn, _pid, publish, pages = corpus

    second = "0123456789abcdef"
    projection.put_item_text(conn, "mpa/page", pages[0], 1,
                             "Zugversuch an der Probe", step_key=second)
    conn.commit()

    _switch("mpa/page", pages[0], publish, exclusions.TEXT, True)

    assert _found(conn, "Zugversuch", steps=[second]) == [pages[0]]
    assert _found(conn, "Zugversuch", steps=[publish]) == []


def test_a_channel_with_no_row_is_refused(corpus):
    """A switch on something that does not exist is a no-op that looks like it
    worked — the failure this whole surface is against."""
    from fastapi import HTTPException

    _conn, _pid, publish, pages = corpus

    with pytest.raises(HTTPException) as err:
        _switch("mpa/page", pages[0], publish, exclusions.VISUAL, True)
    assert err.value.status_code == 404

    with pytest.raises(HTTPException) as err:
        _switch("mpa/page", pages[0], "", exclusions.TEXT, True)
    assert err.value.status_code == 400


def test_a_reading_and_its_vector_are_one_switch(corpus):
    """They are one step's work under one key — the text published and the
    vector made of exactly that text — so a wrong transcription and a vector of
    the wrong transcription are not two decisions.

    A channel with no row is skipped rather than refused: a step may publish
    without embedding, and the reading still has to be switchable."""
    conn, pipeline_id, publish, pages = corpus
    import backend.api.routes.pipelines as pipelines_api

    out = _switch("mpa/page", pages[0], publish,
                  [exclusions.TEXT, exclusions.VECTOR, exclusions.VISUAL], True)
    # The picture channel has no row here and is left out of the answer.
    assert out["channels"] == [exclusions.TEXT, exclusions.VECTOR]

    assert _found(conn, "Zugversuch") == []
    assert [n["target_id"] for n in _as_admin(
        pipelines_api.api_step_vector,
        pipeline_id, "project_page", pages[1])["neighbors"]] == []


def test_an_exclusion_goes_when_its_item_does(corpus):
    """An id comes back: `items.id` is a rowid and SQLite hands the highest one
    out again. A stale exclusion would silence the NEXT item of that type under
    that step, invisibly."""
    from mpa_corpus import retention

    conn, _pid, publish, pages = corpus
    _switch("mpa/page", pages[0], publish, exclusions.TEXT, True)

    retention.drop_items(conn, [("mpa/page", pages[0])])

    assert exclusions.of_file(conn, 1, 1).get(
        ("mpa/page", pages[0], publish)) is None

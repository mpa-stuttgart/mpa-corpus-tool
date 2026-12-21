"""One door for the picture of an item, and one set of arms to search them.

There were two doors. `/api/figure/{id}` served the crops of a PDF — a route
named after one type, reading `figures JOIN pages JOIN files` — and
`/api/items/{type}/{id}/media` served everything else, drawn by the plugin that
owns the type. So every caller that wanted to show a picture had to know which
of the two URLs to build, and a picture that was not a crop had no door here at
all.

The same split ran through the search: three arms written out for `mpa/figure`
(`figures_fts`, `figure_vectors`, `figure_visual_vectors`) and a general set for
everything else. A corpus whose pictures came from a plugin answered "no
graphics" to a keyword — the pictures were described, embedded, findable as
passages and visible in a browse, and the difference read as "the tool works
until you type a word".

Both are one now, and what decides is the type's own declaration
(`ContentType.visual`): a crop the host cut is re-cut from the report, a
plugin's picture is asked of the plugin.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, testing
from mpa_corpus.testing import (create_pipeline, seed_document, seed_figure,
                                seed_statement)


def _unguarded(fn, *args, **kwargs):
    import backend.api.routes.plugins as plugins_api

    class _Req:
        query_params: dict = {}

    admin = plugins_api.require_admin
    plugins_api.require_admin = lambda *a, **k: None
    try:
        return fn(*args, _Req(), **kwargs)
    finally:
        plugins_api.require_admin = admin


def test_the_media_door_serves_bytes_the_item_owns(db):
    """`VISUAL_BLOB`: the item has bytes of its own, so the host answers out of
    the blob store and no plugin is asked or has to be reachable. The route
    used to refuse this — it required the type to be declared DRAWABLE by a
    manifest, which is true of a plugin's pictures and of nothing already held.

    It was `VISUAL_CROP` that made the point here, until 2026-08-24: the host
    had a crop's PNG beside the report and could re-cut it from the source when
    the blob was gone. Both halves went with the detection, and the second half
    is why — a picture the rectangle can always reproduce did not need the
    first."""
    import backend.api.routes.plugins as plugins_api

    content.register(content.ContentType(
        id="cam/frame", parent=content.FILE, locator={"t": "int"},
        visual=content.VISUAL_BLOB))
    conn = db.connect()
    seed_document(conn, pages=1)
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, ordinal, locator,"
        " step_key, blob_ref, created_at) VALUES"
        " (1, 1, 1, 'cam/frame', 0, '{\"t\": 3}', 'k', '_frames/1.png',"
        " '2026-08-24')")
    conn.commit()
    conn.close()

    from backend.data import get_blobs
    get_blobs().put("_frames/1.png", b"a-frame")

    out = _unguarded(plugins_api.api_item_media, "cam/frame", 1)
    assert out.body == b"a-frame"
    assert out.media_type == "image/png"


def test_the_media_door_refuses_a_type_with_nothing_to_look_at(db):
    """A refusal before any round trip, and the same refusal for a type the
    host cannot draw and one no plugin declares: "no view of this kind exists"
    rather than a plugin that failed."""
    import backend.api.routes.plugins as plugins_api
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as raised:
        _unguarded(plugins_api.api_item_media, content.PAGE + "/block", 1)
    assert raised.value.status_code == 404


def test_a_crop_is_searched_by_the_general_picture_arms(db):
    """The keyword arm of the picture search is `run_prepared` scoped to the
    type — the same call a plugin's photographs get. Three arms were written
    out for the crops alone, and they are the reason a contributed picture was
    unsearchable by keyword for as long as it was."""
    from backend.data import configs
    from backend.services.agentgraph import tools

    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    seed_figure(conn, 1, pages[0], by_id["detect"]["step_key"],
                caption="Bild 1: Schweißnaht")
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret",
                   "Eine Schweißnaht im Querschliff.")
    from mpa_corpus import runner
    runner.run(conn, p, by_id["figure_store"], [1])
    conn.commit()

    config = configs.get_config(p["id"], conn)
    assert [s["item_type"] for s in config["picture_sources"]] \
        == [testing.FIGURE]

    hits = tools._retrieve_figures(conn, "Querschliff", None, config,
                                   mode="bm25")
    assert [(h["item_type"], h["figure_id"]) for h in hits] \
        == [(testing.FIGURE, 1)]
    # Every hit carries its own address, so nothing downstream has to assemble
    # a rectangle for a picture that may not have one.
    assert hits[0]["locator"]["page_no"] == 1
    conn.close()

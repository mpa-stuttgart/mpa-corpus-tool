"""A renderer that fails says so in the answer, not only in its own log.

`POST /media` mapped `LookupError` to 404 and let everything else fall through
to the server's unhandled path. That answers "Internal Server Error" with the
sentence nowhere but in THIS process's log — and the only party that ever calls
this route is the host, on the other side of a network, writing whatever it got
against the item it asked about.

Seen on 2026-08-26: `vision.describe` charged two crops of one report with
"HTTP Error 500: Internal Server Error", every scheduler pass, for ever. The
model was fine and the plugin was fine; a stored rectangle missed the paper and
MuPDF said so in a sentence about a bandwriter that never left the container.
Both halves are fixed — the rectangle is clamped (`pdf.clip_rect`) and this
route says what happened — because the second half is what makes the next one
findable in a minute instead of a day.

`HostUnreachable` gets its own arm here for the reason it has one at `/run`: a
renderer reaches the source bytes through the host like any step, so the host
being away is a thing that happens while drawing, and it is not "this plugin
draws no such thing".
"""
from __future__ import annotations

import pytest

from mpa_plugin_sdk import HostUnreachable, Media, Plugin


def _served(failure=None):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from mpa_plugin_sdk import asgi_app

    plugin = Plugin(id="pdf", version="1")
    plugin.content_type("figure", name={"de": "Abbildung", "en": "Figure"},
                        visual="drawn")

    @plugin.media("figure")
    def _draw(step, item):          # noqa: ARG001 -- the signature is the API
        if failure is not None:
            raise failure
        return Media(data=b"\x89PNG", media_type="image/png")

    del fastapi
    return TestClient(asgi_app(plugin, host="http://host.invalid", secret=""),
                      raise_server_exceptions=False)


def _ask(client, content_type="pdf/figure"):
    return client.post("/media", json={
        "content_type": content_type,
        "item": {"id": 1, "type": content_type, "file_id": 1,
                 "locator": {"page_no": 11, "x0": 700.0, "y0": 900.0,
                             "x1": 900.0, "y1": 1100.0}}})


def test_a_drawing_that_works_is_untouched():
    answer = _ask(_served())
    assert answer.status_code == 200
    assert answer.content == b"\x89PNG"
    assert answer.headers["content-type"].startswith("image/png")


def test_the_reason_travels_with_the_500():
    """The sentence, and the name of what raised it — a caller who reads
    "RuntimeError: Invalid bandwriter header dimensions/setup" knows to look at
    the rasteriser, and one who reads "Internal Server Error" knows nothing."""
    answer = _ask(_served(RuntimeError(
        "code=4: Invalid bandwriter header dimensions/setup")))
    assert answer.status_code == 500, answer.text
    assert "bandwriter" in answer.text
    assert "RuntimeError" in answer.text


def test_a_host_that_is_away_is_a_503_and_not_a_404():
    """The same rule as `/run`, and before the arm it subclasses: a 404 would
    say this plugin draws no such thing, about a type it draws."""
    answer = _ask(_served(HostUnreachable("could not fetch /api/content/1")))
    assert answer.status_code == 503, answer.text
    assert "could not fetch" in answer.text


def test_a_type_nobody_draws_is_still_a_404():
    """The one failure that IS about the request. It stays where it was."""
    answer = _ask(_served(), content_type="sheet/cell")
    assert answer.status_code == 404, answer.text
    assert "sheet/cell" in answer.text

"""Every item kind is reachable on the trace route, not only the file.

`target_kind` is a content type's own discriminator, and since types became
namespaced every one of them carries a slash — `mpa/page`, `pdf/figure`,
`pdf/block`. The route declared it as an ordinary path parameter, which cannot
hold one, so `/api/pipelines/1/items/mpa/page/447/trace` matched no route at
all. The only kind that still worked was `document`, because the file's
discriminator is the one word from before the type system.

Found on the deployment (2026-08-26) while looking for what `docgraph.link`
had stored: 404 for a page, for a crop and for a block, 200 for a document.
The editor builds the URL from `target_kind` verbatim, so the trace dialog —
the one surface built for asking why a step did what it did — was dead for
everything inside a file.

`/api/items/{item_type:path}/{item_id}/media` had the slash from its first day
and never broke. This is the same declaration.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mpa_corpus import content


@pytest.fixture()
def client(db, sign_in):
    from backend.api import app
    with TestClient(app) as c:
        sign_in(c)
        yield c


def _trace_url(kind: str, target_id: int = 1) -> str:
    return f"/api/pipelines/1/items/{kind}/{target_id}/trace"


def _routed(kind: str) -> bool:
    """Does any route accept this path?

    Asked of the ROUTER and not through a request. It used to be read off the
    endpoint's 401 — a refusal proved the request had reached it — and the
    trace has been open since 2026-09-01, so both "no route matched" and "the
    endpoint looked and found no such pipeline" are now a 404. A status cannot
    tell those apart; the router can, and routing is the whole question here."""
    from starlette.routing import Match

    from backend.api import app

    scope = {"type": "http", "method": "GET", "path": _trace_url(kind),
             "path_params": {}, "root_path": "", "headers": []}
    return any(route.matches(scope)[0] == Match.FULL for route in app.routes)


def test_the_route_matches_a_namespaced_kind():
    """The kind has to survive the path segment it travels in — an ordinary
    path parameter cannot hold the slash and matched nothing at all."""
    for kind in ("mpa/page", "pdf/figure", "pdf/block"):
        assert _routed(kind), (
            f"{kind}: no route matched — the kind cannot travel in an"
            f" ordinary path segment")


def test_the_file_kind_still_works():
    """The one that never broke, so a fix cannot be a swap."""
    assert _routed("document")


def test_every_registered_kind_is_addressable(db):
    """The general form: whatever a plugin contributes must be reachable too.
    A third party's type is namespaced by construction — the host assigns the
    prefix — so this is the normal case and not an edge one."""
    kinds = [t["target_kind"] for t in content.json()]
    assert any("/" in k for k in kinds), "no namespaced type registered"
    for kind in kinds:
        assert _routed(kind), kind


def test_an_unknown_kind_is_still_refused(client):
    """Reachable is not the same as accepted: a kind nobody registered has to
    come back as a bad request from the endpoint, not as a routing miss."""
    import backend.api.routes.pipelines as mod

    before = mod.require_machine
    mod.require_machine = lambda *a, **k: {"isAdmin": True}
    try:
        res = client.get(_trace_url("nobody/knows"))
        assert res.status_code == 400, res.text
    finally:
        mod.require_machine = before

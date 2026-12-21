"""Up, answering, and unable to do the job.

The host has always been able to tell whether a plugin is THERE — it asks it,
and a plugin that does not answer is down with a reason. The question it could
not ask is the other one: a service that is up, answers every call, and is
missing the binary, the codec or the mount that half its nodes need. That was
only ever visible as steps failing one item at a time, which reads like broken
input rather than a broken deployment.

Three states and not two, throughout: ready, not ready, and nobody asked.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mpa_corpus import plugins
from mpa_plugin_sdk import Capability, Plugin, asgi_app

MANIFEST_BASE = {
    "id": "probe", "contract": "1.0", "version": "1",
    "presentation": {"content_types": [{"id": "bit", "parent": "mpa/file"}]},
    "analysis": {"nodes": [{"kind": "read", "input_type": "mpa/file",
                            "output_type": "bit", "outputs": ["out", "error"]}]},
}


def _plugin(capabilities):
    p = Plugin(id="probe", version="1")
    p.content_type("bit", parent="mpa/file")
    p.node(kind="read", input_type="mpa/file", output_type="bit")(
        lambda step, item: None)
    if capabilities is not None:
        p.readiness(lambda: capabilities)
    return p


@pytest.fixture(autouse=True)
def _clean():
    yield
    plugins.reset()


# --- the contract -------------------------------------------------------------

def test_a_plugin_without_a_handler_says_nothing_and_changes_no_digest():
    """A manifest written before this existed must load unchanged — the host
    refuses one that moved under an unchanged version."""
    quiet = _plugin(None).manifest()
    assert "readiness" not in quiet
    assert plugins.parse(quiet).readiness is False
    # And it still answers the endpoint, truthfully: nothing to report.
    assert _plugin(None).ready() == {"ready": True, "capabilities": []}


def test_the_report_travels_over_the_endpoint():
    app = asgi_app(_plugin([Capability(id="tiff", ok=False, detail="no libtiff")]))
    with TestClient(app) as client:
        assert client.get("/").json()["readiness"] is True
        body = client.get("/ready").json()

    assert body["ready"] is False
    assert body["capabilities"] == [
        {"id": "tiff", "ok": False, "detail": "no libtiff"}]


def test_one_capability_missing_makes_the_plugin_not_ready():
    """A plugin that has lost TIFF and a plugin that has lost everything are
    different days, so the capabilities are reported one by one — but a plugin
    that cannot do something it declared is not "ready"."""
    report = _plugin([Capability(id="png", ok=True),
                      Capability(id="tiff", ok=False, detail="no libtiff")]).ready()
    assert report["ready"] is False


# --- what the host keeps ------------------------------------------------------

def test_the_host_namespaces_a_capability_like_everything_else():
    plugins.set_readiness("probe", {"ready": False, "capabilities": [
        {"id": "tiff", "ok": False, "detail": "no libtiff"}]})

    assert plugins.readiness_of("probe")["capabilities"][0]["id"] == "probe/tiff"
    assert plugins.degraded() == [
        {"plugin": "probe", "id": "probe/tiff", "ok": False,
         "detail": "no libtiff"}]


def test_nobody_asked_is_not_the_same_as_ready():
    """A plugin that has not been polled must not read as a clean bill of
    health — which is exactly what a restart looks like."""
    assert plugins.readiness_of("probe") is None

    plugins.set_readiness("probe", {"ready": True, "capabilities": []})
    assert plugins.readiness_of("probe")["ready"] is True

    # Could not be asked: back to "nobody knows", never to False.
    plugins.set_readiness("probe", None)
    assert plugins.readiness_of("probe") is None


def test_a_report_does_not_survive_the_plugin():
    plugins.enable(plugins.parse(MANIFEST_BASE))
    plugins.set_readiness("probe", {"ready": True, "capabilities": []})

    plugins.disable("probe")

    assert plugins.readiness_of("probe") is None


# --- the surface --------------------------------------------------------------

@pytest.fixture()
def client(db):                                                  # noqa: F811
    from backend.api import app

    with TestClient(app) as c:
        res = c.post("/api/auth/register",
                     json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        yield c


def test_the_status_page_shows_all_three_states(client):
    plugins.enable(plugins.parse(MANIFEST_BASE))
    plugins.set_readiness("probe", {"ready": False, "capabilities": [
        {"id": "tiff", "ok": False, "detail": "no libtiff"}]})

    body = client.get("/api/plugins/status").json()

    entry = next(p for p in body["plugins"] if p["id"] == "probe")
    assert entry["ready"] is False
    assert entry["capabilities"][0]["id"] == "probe/tiff"
    assert body["degraded"] and body["degraded"][0]["plugin"] == "probe"


def test_the_status_page_is_for_an_admin(db):                    # noqa: F811
    from backend.api import app

    with TestClient(app) as c:
        assert c.get("/api/plugins/status").status_code in (401, 403)


def test_the_inventory_names_nothing_the_host_draws_itself(client):
    """The browser is told which plugin draws what, and nothing else.

    There used to be a `host_views` field beside the inventory — the kinds of
    file the HOST drew rather than handing to whoever claimed them. It held one
    entry, `application/pdf` for the built-in pdf.js reader, and when that
    reader became the PDF plugin's it held none. An empty answer to a question
    nobody may ask again is not a smaller version of the feature, it is the
    feature waiting to be refilled: every surface that consumed it had to keep
    the branch, and the branch is what disagreed in the first place.

    So the question is gone from the contract and from the payload. This
    asserts the payload, because that is the half a browser can see."""
    body = client.get("/api/plugins").json()

    assert set(body) == {"ui_sdk", "plugins"}

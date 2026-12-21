"""What a step needs on the machine, asked in one place.

The engine used to ask exactly one such question — is Tesseract here — and it
asked it in the scheduler's main loop, by node kind, once a cycle, publishing
the answer under a field named after that one format. These are the properties
that make the general form usable in a loop that runs every few seconds.
"""
from mpa_corpus import capabilities


def _fresh(name, probe):
    capabilities.register(name, probe)
    capabilities.forget()


def test_an_unregistered_requirement_does_not_hold_work_back():
    # A requirement nobody knows how to check is not evidence of anything. The
    # step itself will say so if it really cannot run, and holding every item
    # back on a typo would be the worse failure.
    assert capabilities.available("nothing-knows-this") is True
    assert capabilities.available("") is True


def test_a_probe_that_raises_is_a_no():
    # It runs inside the scheduler's tick. A missing binary must not be able to
    # stop the loop that would have scheduled every OTHER step.
    def boom():
        raise OSError("no such file")

    _fresh("explodes", boom)
    assert capabilities.available("explodes") is False


def test_the_answer_is_cached_for_a_while():
    """Asked once per node per tick — a twenty-node graph must not shell out
    twenty times a second."""
    calls = []

    def probe():
        calls.append(1)
        return True

    _fresh("counted", probe)
    at = 1000.0
    for _ in range(5):
        assert capabilities.available("counted", now=at) is True
    assert len(calls) == 1

    # …and it does expire, so installing something takes effect while the
    # worker runs rather than at the next restart.
    assert capabilities.available("counted", now=at + capabilities.TTL + 1) is True
    assert len(calls) == 2


def test_the_snapshot_is_every_capability_by_name():
    _fresh("here", lambda: True)
    capabilities.register("gone", lambda: False)
    capabilities.forget()
    snap = capabilities.snapshot()
    assert snap["here"] is True
    assert snap["gone"] is False


def test_the_engine_itself_requires_nothing_installed():
    """There was one such requirement and it belonged to one format's step.

    It is the PDF plugin's now and is answered from the container the binary is
    in. What is left here is the registry — an empty one, on an engine that
    needs nothing installed to run any kind it ships."""
    from mpa_corpus import nodes as node_types

    assert not [nt.kind for nt in node_types.NODE_TYPES.values()
                if nt.requires and not nt.plugin]


def test_a_plugins_step_names_a_capability_of_its_plugin():
    """The other half of `@plugin.readiness`, and the reason it was only half.

    A plugin could REPORT that a binary was missing and nothing could act on
    the report — no node could say it needed one, so the scheduler handed the
    step every file in the holdings to fail one at a time. Both ends namespace
    the same way, which is what makes them meet."""
    from mpa_corpus import nodes as node_types, plugins, testing

    plugins.reset()
    testing.enable_pdf_plugin()
    assert node_types.get("pdf:searchable").requires == "pdf/tesseract"
    # Nobody has asked yet, so nobody can say — which is not a reason to hold
    # work back.
    assert capabilities.available("pdf/tesseract") is True

    plugins.set_readiness("pdf", {"ready": False, "capabilities": [
        {"id": "tesseract", "ok": False, "detail": "not installed"}]})
    capabilities.forget()
    assert capabilities.available("pdf/tesseract") is False

    # A plugin that answers again is believed again…
    plugins.set_readiness("pdf", {"capabilities": [
        {"id": "tesseract", "ok": True, "detail": "/usr/bin/tesseract"}]})
    capabilities.forget()
    assert capabilities.available("pdf/tesseract") is True

    # …and one that cannot be asked at all is back to "nobody can say". The
    # last verdict must not outlive the service that gave it: a restart would
    # otherwise be indistinguishable from a missing binary.
    plugins.set_readiness("pdf", {"capabilities": [
        {"id": "tesseract", "ok": False}]})
    capabilities.forget()
    assert capabilities.available("pdf/tesseract") is False
    plugins.set_readiness("pdf", None)
    capabilities.forget()
    assert capabilities.available("pdf/tesseract") is True
    plugins.reset()

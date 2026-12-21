"""The SDK from a plugin author's side.

What is worth testing here is the shape of the bargain: what a handler may
return, what happens when it throws, and that the plugin's half of the security
model — checking the secret — is not optional in a deployment that configured
one.
"""
from __future__ import annotations

import pytest

from mpa_plugin_sdk import Made, Plugin, Result, dispatch
from mpa_plugin_sdk.server import Unauthorized, check_secret
import base64
import json
import urllib.error
import urllib.request
from unittest import mock


def build() -> Plugin:
    plugin = Plugin(id="demo", version="1.0.0", name={"en-US": "Demo"})
    plugin.content_type(id="chunk", parent="mpa/file",
                        locator={"index": "int"})

    @plugin.node(kind="split", input_type="mpa/file", output_type="chunk")
    def split(step, item):
        return [Made(text=f"part {n}", locator={"index": n}) for n in range(2)]

    @plugin.node(kind="shout", input_type="chunk")
    def shout(step, item):
        return str(item.get("text", "")).upper()

    @plugin.node(kind="quiet", input_type="chunk")
    def quiet(step, item):
        return None

    @plugin.node(kind="boom", input_type="chunk")
    def boom(step, item):
        raise RuntimeError("the model said no")

    @plugin.node(kind="batch", input_type="chunk")
    def batch(step, items):
        return {int(i["id"]): Result(text=f"{len(items)} together")
                for i in items}

    return plugin


def _run(plugin: Plugin, kind: str, items: list[dict]) -> list[dict]:
    return plugin.run({"kind": kind, "step_key": "k", "params": {},
                       "items": items})["results"]


def test_the_manifest_says_what_it_contributes():
    m = build().manifest()
    assert m["id"] == "demo" and m["version"] == "1.0.0"
    assert [n["kind"] for n in m["analysis"]["nodes"]] == \
        ["split", "shout", "quiet", "boom", "batch"]
    # Bare names: the host prefixes the namespace, and a plugin that could
    # choose its own could claim a built-in one.
    [chunk] = m["presentation"]["content_types"]
    assert chunk["id"] == "chunk" and chunk["parent"] == "mpa/file"


def test_an_optional_field_nobody_set_is_not_in_the_manifest():
    """The host digests the manifest and REFUSES a plugin whose manifest moved
    under an unchanged version — a good rule, and one that turns "add a field
    with a default" into a breaking change for every plugin already deployed.
    Each would have to bump a version that is part of the step fingerprint,
    rekeying results that did not change.

    `visual` was such a field, and shipping it unconditionally took the PDF
    plugin off every running instance. So an unset optional field says nothing:
    the manifest of a plugin that does not use it is byte-identical to the one
    from before the field existed."""
    [chunk] = build().manifest()["presentation"]["content_types"]
    assert "visual" not in chunk

    plugin = Plugin(id="demo", version="1.0.0")
    plugin.content_type(id="photo", parent="mpa/file", visual="file")
    [photo] = plugin.manifest()["presentation"]["content_types"]
    assert photo["visual"] == "file"


def test_a_handler_may_return_made_items_a_string_or_nothing():
    plugin = build()
    [split] = _run(plugin, "split", [{"id": 1}])
    assert [m["locator"] for m in split["items"]] == [{"index": 0}, {"index": 1}]

    [shout] = _run(plugin, "shout", [{"id": 2, "text": "leise"}])
    assert shout["text"] == "LEISE" and shout["outcome"] == "out"

    # Nothing at all is legitimate and means "not done": the host leaves the
    # item pending rather than settling something nobody touched.
    assert _run(plugin, "quiet", [{"id": 3}]) == []


def test_a_handler_that_throws_fails_that_item_and_not_the_slice():
    results = _run(build(), "boom", [{"id": 1}, {"id": 2}])
    assert [r["outcome"] for r in results] == ["error", "error"]
    assert "the model said no" in results[0]["detail"]["error"]


def test_a_handler_taking_items_is_called_once_for_the_whole_slice():
    """By the parameter's NAME, because the name is what the author reads at
    the call site — a handler taking `item` that quietly received a list would
    fail somewhere far from its declaration."""
    results = _run(build(), "batch", [{"id": 1}, {"id": 2}, {"id": 3}])
    assert {r["item_id"] for r in results} == {1, 2, 3}
    assert all(r["text"] == "3 together" for r in results)


def test_an_unknown_kind_is_a_lookup_error_not_a_silent_empty_slice():
    with pytest.raises(LookupError, match="no handler"):
        _run(build(), "nope", [{"id": 1}])


def test_a_plugin_needs_an_id_and_a_version():
    with pytest.raises(ValueError, match="fingerprint"):
        Plugin(id="demo", version="")


def test_a_plugin_may_not_take_a_separator_into_its_id():
    for bad in ("a:b", "a/b", "a@b"):
        with pytest.raises(ValueError, match="HOST does the separating"):
            Plugin(id=bad, version="1")


def test_dispatch_needs_no_web_framework():
    plugin = build()
    assert dispatch([plugin], "demo", "/")["id"] == "demo"
    out = dispatch([plugin], "demo", "run",
                   {"kind": "shout", "items": [{"id": 1, "text": "hi"}]})
    assert out["results"][0]["text"] == "HI"
    with pytest.raises(LookupError):
        dispatch([plugin], "other", "/")


def test_the_secret_check_is_constant_time_and_only_skipped_when_unset():
    """No secret configured means no check — a local run should not need one.
    A secret configured and not presented is refused: an address anything can
    reach could otherwise be made to fetch corpus content with the plugin's own
    credential."""
    check_secret(None, expected="")
    check_secret("s3cret", expected="s3cret")
    with pytest.raises(Unauthorized):
        check_secret(None, expected="s3cret")
    with pytest.raises(Unauthorized):
        check_secret("guess", expected="s3cret")


def test_fetch_refuses_to_invent_a_url():
    from mpa_plugin_sdk import Step

    step = Step(kind="k", step_key="s", params={}, input_type="", output_type="")
    with pytest.raises(LookupError, match="no content_url"):
        step.fetch({"id": 1})
    with pytest.raises(LookupError, match="MPA_HOST"):
        step.fetch({"id": 1, "content_url": "/api/content/1"})


# --- what a plugin knows about a file -----------------------------------------

def test_a_declared_fact_reaches_the_manifest_and_an_undeclared_one_does_not():
    """The host has read `analysis.fields` since stage 8 and the SDK could
    never write it: there was no `field()`, and `manifest()` never emitted the
    key. A contract with a reader and no writer is one nobody uses — a third
    party would have had to hand-build the dict."""
    plugin = Plugin(id="demo", version="1.0.0")
    assert "fields" not in plugin.manifest()["analysis"]

    plugin.field("author", name={"de": "Verfasser"}, facet=True)
    plugin.field("sheets", type="multi")
    fields = plugin.manifest()["analysis"]["fields"]

    # Bare names, as everywhere: the host prefixes the namespace, which is what
    # stops two plugins claiming one fact and any plugin claiming `doc_type`.
    assert [f["id"] for f in fields] == ["author", "sheets"]
    assert fields[0]["facet"] is True and fields[1]["type"] == "multi"
    # And an optional key nobody set stays out, or the manifest of every
    # deployed plugin would move under an unchanged version.
    assert "vocabulary" not in fields[0] and "icon" not in fields[0]


def test_a_field_may_not_carry_a_namespace_or_a_type_nothing_renders():
    plugin = Plugin(id="demo", version="1.0.0")
    with pytest.raises(ValueError, match="bare name"):
        plugin.field("mpa/doc_type")
    with pytest.raises(ValueError, match="string, text, int, date"):
        plugin.field("author", type="freitext")


def test_a_step_says_that_it_states_facts_and_then_states_them():
    plugin = Plugin(id="demo", version="1.0.0")
    plugin.field("author")

    @plugin.node(kind="properties", input_type="mpa/file", attributes=True)
    def properties(step, item):
        return Result(attributes={"author": "M. Muster"})

    @plugin.node(kind="split", input_type="mpa/file", output_type="chunk")
    def split(step, item):
        return []

    nodes = {n["kind"]: n for n in plugin.manifest()["analysis"]["nodes"]}
    assert nodes["properties"]["attributes"] is True
    # Unset means absent, not False — same digest rule as everywhere.
    assert "attributes" not in nodes["split"]

    out = plugin.run({"kind": "properties", "items": [{"id": 7}]})
    assert out["results"][0]["attributes"] == {"author": "M. Muster"}


def test_a_step_says_what_has_to_be_installed_where_it_runs():
    """The other half of `@readiness`. Reporting alone puts a red line on a
    status page; naming it on the node is what makes the host hold the step
    back instead of handing it work it will fail item by item."""
    plugin = Plugin(id="demo", version="1.0.0")

    @plugin.node(kind="grind", input_type="mpa/file", requires="mill")
    def grind(step, item):
        return None

    @plugin.node(kind="split", input_type="mpa/file", output_type="chunk")
    def split(step, item):
        return []

    nodes = {n["kind"]: n for n in plugin.manifest()["analysis"]["nodes"]}
    assert nodes["grind"]["requires"] == "mill"
    # Unset means absent, not empty — same digest rule as everywhere.
    assert "requires" not in nodes["split"]


def test_saying_nothing_and_saying_there_is_nothing_are_different():
    """`{}` is "I looked and know nothing" and clears what this step said
    before; `None` is "not my business" and leaves it standing. A handler that
    returns text and no attributes must not silently erase a statement."""
    plugin = Plugin(id="demo", version="1.0.0")
    plugin.field("author")

    @plugin.node(kind="looked", input_type="mpa/file", attributes=True)
    def looked(step, item):
        return Result(attributes={})

    @plugin.node(kind="silent", input_type="mpa/file", attributes=True)
    def silent(step, item):
        return Result(text="etwas anderes")

    assert plugin.run({"kind": "looked", "items": [{"id": 1}]})[
        "results"][0]["attributes"] == {}
    assert "attributes" not in plugin.run(
        {"kind": "silent", "items": [{"id": 1}]})["results"][0]


# --- What a plugin may say about an item it made ------------------------------

def test_a_maker_may_say_what_it_already_knows_beside_what_it_read():
    """`text` and `label` are two claims and only one is a version of
    something.

    `text` is a READING of the item — a page's text layer, a sheet's cells as
    text — and a projection step may later publish a different one over it.
    `label` is what the maker already KNEW and nothing supersedes: a crop's
    caption, a table's exact cell text. Both are searched.

    The SDK could not say the second until 2026-08-24, although `items.make`
    had read it from the entry dicts all along — so a plugin that detected a
    table had to send its cell text as `text` and watch the first model that
    described the picture replace it. The gap was found porting the PDF
    detection onto this contract, which is what a first-party plugin on the
    public contract is for.
    """
    plugin = Plugin(id="demo", version="1.0.0")
    plugin.content_type(id="crop", parent="mpa/file", locator={"index": "int"})

    @plugin.node(kind="cut", input_type="mpa/file", output_type="crop")
    def cut(step, item):
        return [Made(locator={"index": 0}, label="Tabelle 3: 4711 | 220 MPa")]

    [made] = plugin.run({"kind": "cut", "step_key": "k", "params": {},
                         "items": [{"id": 1}]})["results"]
    [entry] = made["items"]
    assert entry["label"] == "Tabelle 3: 4711 | 220 MPa"
    assert "text" not in entry

    # And a step that says nothing about either sends neither, so the host can
    # tell "no reading" from "an empty reading".
    @plugin.node(kind="bare", input_type="mpa/file", output_type="crop")
    def bare(step, item):
        return [Made(locator={"index": 1})]

    [made] = plugin.run({"kind": "bare", "step_key": "k", "params": {},
                         "items": [{"id": 1}]})["results"]
    assert set(made["items"][0]) == {"ordinal", "locator"}


def test_a_drawable_type_may_decline_to_be_a_subject():
    """The other half of the split facet, from this side.

    `visual` says the host can obtain a picture; `described` says one of these
    is a SUBJECT — something to describe, judge and classify. A plugin could
    only ever say the first, so a type that admitted to being drawable was
    enrolled in `vision.describe` by saying so. Right for a figure, wrong for
    anything drawn in order to be READ.

    Emitted only when it is the unusual answer, because the host refuses a
    manifest whose content moved under an unchanged version: a field that
    always appeared would move the digest of every deployed plugin.
    """
    plugin = Plugin(id="demo", version="1.0.0")
    plugin.content_type(id="figure", parent="mpa/file", visual="drawn")
    plugin.content_type(id="sheet", parent="mpa/file", visual="drawn",
                        described=False)
    plugin.content_type(id="chunk", parent="mpa/file")

    by_id = {t["id"]: t for t in plugin.manifest()["presentation"]["content_types"]}
    assert "described" not in by_id["figure"]
    assert by_id["sheet"]["described"] is False
    # Nothing to be a subject of: no picture, so the question does not arise
    # and the answer is not written down.
    assert "described" not in by_id["chunk"] and "visual" not in by_id["chunk"]


# --- spending a model ---------------------------------------------------------

def test_a_handler_reaches_the_model_through_the_host():
    """`step.chat` is a call to the HOST, not to a model endpoint.

    A plugin is its own process and could hold an endpoint of its own; three
    things stop working if it does. The deployment's brake — the one that hands
    the GPU to the chat — can only hold calls it can see. "No page image leaves
    the house" is a promise the host makes about a confidential corpus, and a
    manifest cannot be trusted to keep it instead. And an endpoint configured
    once per plugin is one that gets configured wrong once.

    Asserted on the REQUEST rather than on an answer, because what the SDK owes
    is the shape: the host's address, the plugin's secret, the kind (so the
    host can check the declaration), and the pictures base64'd.
    """
    plugin = Plugin(id="demo", version="1.0.0")

    @plugin.node(kind="read", input_type="mpa/file", model_param="model",
                 params={"model": {"type": "vision_model",
                                   "default": "vlm-test"}})
    def read(step, item):
        return step.chat("Lies das", images=[b"\x89PNG-ish"])

    sent = {}

    def fake_urlopen(req, timeout=None):
        sent["url"] = req.full_url
        sent["headers"] = dict(req.headers)
        sent["body"] = json.loads(req.data)

        class _Res:
            def read(self): return b'{"ok": true, "text": "gelesen"}'
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return _Res()

    with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
        [out] = plugin.run({"kind": "read", "step_key": "k",
                            "params": {"model": "chosen-by-operator"},
                            "items": [{"id": 1}]},
                           host="http://host:8000", secret="s3cret")["results"]

    assert out["text"] == "gelesen"
    assert sent["url"] == "http://host:8000/api/plugins/model/chat"
    # By VALUE, like every other call back through the host: a plugin says who
    # it is by holding the secret the deployment gave it.
    assert sent["headers"]["X-plugin-secret"] == "s3cret"
    assert sent["body"]["kind"] == "read"
    assert sent["body"]["images"] == [base64.b64encode(b"\x89PNG-ish").decode()]
    # The model the OPERATOR set, resolved off the node's own `model_param` —
    # a handler should not have to repeat its own manifest to use it.
    assert sent["body"]["model"] == "chosen-by-operator"


def test_a_model_that_cannot_be_reached_is_an_answer_and_not_a_crash():
    """A refused call comes back as `ok=False` with a reason. It is a step's
    business whether that is worth a retry, and a handler that wants to fail
    the item can — but it should not have to catch a URL error from three
    layers down to find out."""
    plugin = Plugin(id="demo", version="1.0.0")

    @plugin.node(kind="read", input_type="mpa/file", model_param="model")
    def read(step, item):
        answer = step.chat("Lies das")
        return Result(outcome="out" if answer.ok else "error",
                      detail={"error": answer.error})

    def boom(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    with mock.patch.object(urllib.request, "urlopen", boom):
        [out] = plugin.run({"kind": "read", "step_key": "k", "params": {},
                            "items": [{"id": 1}]},
                           host="http://host:8000", secret="s")["results"]

    assert out["outcome"] == "error"
    assert "connection refused" in out["detail"]["error"]


def test_a_handler_with_no_host_fails_that_item_with_the_reason():
    """A deployment that forgot `MPA_HOST` is a configuration fault, and it
    reads as one: the item fails with the sentence that names the variable,
    rather than as a stack trace out of urllib."""
    plugin = Plugin(id="demo", version="1.0.0")

    @plugin.node(kind="read", input_type="mpa/file", model_param="model")
    def read(step, item):
        return step.chat("Lies das")

    [out] = plugin.run({"kind": "read", "step_key": "k", "params": {},
                        "items": [{"id": 1}]})["results"]
    assert out["outcome"] == "error"
    assert "MPA_HOST" in out["detail"]["error"]

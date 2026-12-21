"""How a plugin says why it gave up on one item.

The host shows exactly one sentence per failed item — in the step's error list,
and at the top of that item's failure page — and it reads it from one place:
`step_results.detail["error"]`. A plugin that put its reason under any other
key had it stored and never shown, so the page a person opens to find out what
went wrong said "no message".

`Result.error` is that place, named. `detail` stays what it always was and is
now what its name says: the machine-shaped evidence beside the sentence.
"""
from __future__ import annotations

import pytest

from mpa_plugin_sdk import Plugin, Result
from mpa_plugin_sdk.plugin import Answer


@pytest.fixture()
def one_item():
    p = Plugin(id="demo", version="1", name={"de": "Demo"})
    return p, [{"id": 7, "type": "mpa/file", "locator": {}}]


def test_the_sentence_lands_where_the_host_reads_it():
    out = Result(outcome="error", error="the page rendered to 0 bytes")

    assert out.payload(7)["detail"] == {"error": "the page rendered to 0 bytes"}


def test_evidence_and_sentence_ride_together():
    """`error` is what a person reads; `detail` is what it is based on. One
    dict, so a plugin that sets both does not get two half-answers."""
    out = Result(outcome="error", error="the model answered nothing",
                 detail={"dpi": 200, "model": "qwen3.6:35b-a3b"})

    assert out.payload(7)["detail"] == {
        "dpi": 200, "model": "qwen3.6:35b-a3b",
        "error": "the model answered nothing"}


def test_it_is_truncated_where_the_host_truncates():
    """The host stores 300 characters. Cut here as well, so a plugin author
    reading their own payload sees what the corpus will hold."""
    out = Result(outcome="error", error="x" * 900)

    assert len(out.payload(7)["detail"]["error"]) == 300


def test_a_success_carries_no_message():
    assert "detail" not in Result(text="Zugversuch").payload(7)


def test_a_handler_that_raises_fills_it_in(one_item):
    """The case nothing has to be written for. An exception out of a handler is
    the item's failure, and its text is the sentence."""
    p, items = one_item

    @p.node(kind="read", input_type="mpa/file", outputs=("out", "error"))
    def read(step, item):        # noqa: ARG001
        raise ValueError("this workbook has no sheets")

    [result] = p.run({"kind": "read", "items": items})["results"]

    assert result["outcome"] == "error"
    assert result["detail"]["error"] == "this workbook has no sheets"


@pytest.mark.parametrize("raised, said", [
    (TimeoutError("timed out"), "TimeoutError: timed out"),
    (KeyError("sheet1"), "KeyError: 'sheet1'"),
    (TypeError("unsupported operand"), "TypeError: unsupported operand"),
    (RuntimeError(), "RuntimeError"),
])
def test_an_exception_nobody_worded_says_its_type(one_item, raised, said):
    """What no plugin wrote as a sentence — the network's, the disk's, a
    bug's — names its type, so the row says what it was."""
    p, items = one_item

    @p.node(kind="read", input_type="mpa/file", outputs=("out", "error"))
    def read(step, item):        # noqa: ARG001
        raise raised

    [result] = p.run({"kind": "read", "items": items})["results"]

    assert result["detail"]["error"] == said


def test_a_model_answer_that_did_not_arrive_fills_it_in(one_item):
    """The other shape a handler may return. An `Answer` that is not ok is a
    failure whose reason the SDK already has."""
    p, items = one_item

    @p.node(kind="read", input_type="mpa/file", outputs=("out", "error"),
            model_param="model")
    def read(step, item):        # noqa: ARG001
        return Answer(False, "", "model unreachable")

    [result] = p.run({"kind": "read", "items": items})["results"]

    assert result["outcome"] == "error"
    assert result["detail"]["error"] == "model unreachable"


def test_a_node_without_a_failure_port_still_raises(one_item):
    """Unchanged, and deliberately: an item can only be failed through a port
    the node DECLARED, or it would leave through a branch the graph does not
    draw. Without one the slice goes back to the host, which reads that as its
    own condition and backs the step off."""
    p, items = one_item

    @p.node(kind="read", input_type="mpa/file", outputs=("out",))
    def read(step, item):        # noqa: ARG001
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        p.run({"kind": "read", "items": items})

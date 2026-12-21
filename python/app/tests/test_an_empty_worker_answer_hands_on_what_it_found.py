"""A worker whose answer comes back empty hands on what it found (2026-10-15).

Seen live on the shared vLLM services: a worker on a branch with nothing to
find was told to answer now at its check-in, the call returned no text, and
it settled `done` with no answer, no sources and no line in the log. The lead
then merged nothing for it. Now an empty answer is a partial result under its
own label: its last report and the tool results it gathered.

No model: the worker's model is scripted.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage  # noqa: E402

from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

from test_a_worker_takes_stock import _Script, rig  # noqa: E402,F401


class _SaysNothing(_Script):
    """Searches, asks, and then has nothing to say when asked to answer."""

    def invoke(self, messages, config=None):
        last = str(getattr(messages[-1], "content", ""))
        if last == S("subagent.answer_now", "de"):
            return AIMessage(content="")
        return super().invoke(messages, config)


def _run(script):
    swarm = SC.Swarm("t-empty", 1, ["Teilaufgabe"])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: script)
        return SA.run_subagent("Teilaufgabe", [], None, "de", "m",
                               swarm=swarm, index=0, round_no=1,
                               budget=False, max_steps=8)


def test_an_empty_answer_now_hands_on_the_partial_result(rig):  # noqa: F811
    result = _run(_SaysNothing(["p41", "p41", "p41", "p41", "p41"]))
    assert result["stopped"] is False
    head = S("subagent.empty_partial", "de", steps=result["steps"])
    assert result["answer"].startswith(head)
    # What it gathered goes to the merge, with its own numbers.
    assert "search(" in result["answer"] and "[Quelle 1]" in result["answer"]
    # The page gets no answer of its own to show.
    assert result["own_answer"] == ""


def test_an_answer_with_text_is_left_as_it_is(rig):  # noqa: F811
    result = _run(_Script(["p41", "p41", "p41", "p41", "p41"]))
    assert result["answer"].startswith("Ergebnis: Rm = 510 MPa")
    assert result["own_answer"] == result["answer"]


class _EchoesTheForm(_Script):
    """Answers in the digest form, heading length note and all."""

    def invoke(self, messages, config=None):
        last = str(getattr(messages[-1], "content", ""))
        if last == S("subagent.answer_now", "de"):
            return AIMessage(content="**Ergebnis (höchstens etwa 250 Wörter):**"
                                     " Rm = 510 MPa [Quelle 1].")
        return super().invoke(messages, config)


def test_the_form_s_length_note_is_the_prompt_s_not_the_worker_s(rig):  # noqa: F811
    # Live, 2026-10-15: workers copied the heading of the digest form with
    # its length note into their answers, and the page showed it.
    result = _run(_EchoesTheForm(["p41", "p41", "p41", "p41", "p41"]))
    assert result["own_answer"].startswith("**Ergebnis:** Rm = 510 MPa")
    assert "Wörter" not in result["answer"]

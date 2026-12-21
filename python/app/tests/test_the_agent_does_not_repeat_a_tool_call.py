"""The repetition loop one level up from the decoder's.

A decoder loop is a fixed point over tokens; this is the same shape over
ROUNDS. The model asks for something, the observation goes into the context,
and if it asks the same thing again it gets the same observation — so the
context it reasons from next is the one that produced the call in the first
place, only more so. Unlike the decoder's, each turn of this one costs a
retrieval and a whole round.

Two measures, and they are deliberately different:

  * An identical call is answered with a POINTER instead of being run again.
    Re-running it would append a second identical observation, which is
    precisely the feedback that makes the identical next call likely — and it
    would pay for the retrieval as well.
  * Two consecutive rounds of nothing but repeats make the turn answer with
    what it has. Better a real answer built on eight tools than twelve more
    rounds of asking the ninth again.

No LLM and no network: make_llm is stubbed with a scripted sequence of rounds,
the same way `test_agent_empty_round` does it.
"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import (AIMessage, AIMessageChunk,  # noqa: E402
                                     HumanMessage, ToolMessage)

from backend.i18n import t  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402


def _call(name: str, args: dict, cid: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content="", tool_call_chunks=[
        {"name": name, "args": json.dumps(args), "id": cid, "index": 0}])]


def _answer(text: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content=text)]


def _install(monkeypatch, tmp_path, rounds):
    calls: list[dict] = []

    class _Stub:
        def __init__(self, think, tools):
            self.think, self.tools = think, tools

        def stream(self, messages):
            calls.append({"tools": self.tools, "messages": list(messages)})
            yield from rounds[min(len(calls) - 1, len(rounds) - 1)]

    monkeypatch.setattr(G, "make_llm",
                        lambda model=None, *, think=False, tools=None, **kw:
                        _Stub(think, tools))
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    return calls


@pytest.fixture()
def dispatched(monkeypatch):
    """Count what actually reached a tool. The point of the whole change is
    that this number stops growing while the model keeps asking."""
    seen: list[tuple[str, dict]] = []

    def fake_dispatch(reg, memory, name, args, filters, lang, config_id,
                      run_id=None, user=None, as_if=None):
        seen.append((name, dict(args)))
        return (f"Treffer für {args.get('query')}", 1, [])

    monkeypatch.setattr(G, "dispatch_readonly", fake_dispatch)
    return seen


ARGS = {"query": "Zugversuch 1.4301"}


def test_the_same_call_twice_is_dispatched_once(tmp_path, monkeypatch, dispatched):
    _install(monkeypatch, tmp_path, [
        _call("search", ARGS, "c1"),
        _call("search", ARGS, "c2"),
        _answer("Zwei Berichte, beide 2013."),
    ])
    result = E.run_turn("Was gibt es zu 1.4301?", thread_id="t-repeat",
                        lang="de")
    assert result["status"] == "done"
    assert dispatched == [("search", ARGS)]


def test_the_repeat_is_answered_with_a_pointer_not_with_the_result_again(
        tmp_path, monkeypatch, dispatched):
    """Appending the result a second time is the feedback itself: the context
    that produced the call is then even more of what it was. Saying "you have
    this" is what changes it enough for the model to move on."""
    calls = _install(monkeypatch, tmp_path, [
        _call("search", ARGS, "c1"),
        _call("search", ARGS, "c2"),
        _answer("Fertig."),
    ])
    E.run_turn("Frage", thread_id="t-pointer", lang="de")

    # The third round's context: exactly one real observation, and one pointer.
    history = calls[2]["messages"]
    tool_msgs = [m for m in history if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 2
    assert tool_msgs[0].content.startswith("Treffer für")
    assert tool_msgs[1].content == t("agent.tool.repeat", "de")


def test_different_arguments_are_research_and_not_repetition(
        tmp_path, monkeypatch, dispatched):
    _install(monkeypatch, tmp_path, [
        _call("search", {"query": "Zugversuch"}, "c1"),
        _call("search", {"query": "Härteprüfung"}, "c2"),
        _answer("Beides gefunden."),
    ])
    E.run_turn("Frage", thread_id="t-different", lang="de")
    assert [a["query"] for _n, a in dispatched] == ["Zugversuch", "Härteprüfung"]


def test_two_stalled_rounds_make_the_turn_answer_with_what_it_has(
        tmp_path, monkeypatch, dispatched):
    """The escape. Without it a model that keeps re-asking burns rounds until
    the budget runs out, and the user waits through all of them for an answer
    that was available after the first tool."""
    calls = _install(monkeypatch, tmp_path, [
        _call("search", ARGS, "c1"),
        _call("search", ARGS, "c2"),
        _call("search", ARGS, "c3"),
        _answer("Aus den Belegen: zwei Berichte."),
    ])
    result = E.run_turn("Frage", thread_id="t-stalled", lang="de")

    assert result["answer"] == "Aus den Belegen: zwei Berichte."
    assert dispatched == [("search", ARGS)]
    # The last round ran WITHOUT tools — that is what forcing an answer means,
    # and it is the same machinery the round budget already uses.
    assert calls[-1]["tools"] is None


def test_one_repeated_round_is_not_a_loop(tmp_path, monkeypatch, dispatched):
    """Asking the same thing a second time is something a model does for an
    ordinary reason — it lost track of an answer in a long context. One round
    is not evidence, and cutting the turn short there would cost real
    research."""
    calls = _install(monkeypatch, tmp_path, [
        _call("search", ARGS, "c1"),
        _call("search", ARGS, "c2"),
        _call("search", {"query": "Kerbschlagbiegeversuch"}, "c3"),
        _answer("Fertig."),
    ])
    E.run_turn("Frage", thread_id="t-once", lang="de")
    # The round after the repeat still had its tools: nothing was forced.
    assert calls[2]["tools"] is not None
    assert len(dispatched) == 2


def test_a_call_still_waiting_for_its_answer_does_not_count_as_made():
    """`ask_user` PAUSES the turn: its call has no ToolMessage until the user
    answers it. Treating one as already made would
    strand the question the turn is waiting on."""
    asked = AIMessage(content="", tool_calls=[
        {"name": "ask_user", "args": {"question": "Welches Jahr?"},
         "id": "c1", "type": "tool_call"}])
    assert G._already_called([HumanMessage(content="Frage"), asked],
                             "ask_user", {"question": "Welches Jahr?"}) is None

    answered = ToolMessage(content="2013", tool_call_id="c1", name="ask_user")
    assert G._already_called([HumanMessage(content="Frage"), asked, answered],
                             "ask_user", {"question": "Welches Jahr?"}) is not None


def _asked(cid, name, args):
    return AIMessage(content="", tool_calls=[
        {"name": name, "args": args, "id": cid, "type": "tool_call"}])


def test_a_computation_in_between_makes_the_same_call_new():
    """`request_analysis` computes what a reading tool came back without, and
    tells the model to call it again. That call is the point of the request,
    not a repeat — refused, the computed page never reached the answer (found
    on the dev instance, 2026-09-28: a scan page transcribed on request, and
    `read_page` on it answered "you already did this")."""
    page = {"file": "Scan.pdf", "page": 3}
    history = [
        HumanMessage(content="Was steht auf Seite 3?"),
        _asked("c1", "read_page", page),
        ToolMessage(content="Seite nicht gefunden", tool_call_id="c1",
                    name="read_page"),
    ]
    assert G._already_called(history, "read_page", page) is not None

    request = {"what": "page_texts", "file": "Scan.pdf", "page": 3}
    history += [
        _asked("c2", "request_analysis", request),
        ToolMessage(content="2 Posten berechnet. Jetzt read_page noch einmal"
                    " aufrufen.", tool_call_id="c2", name="request_analysis"),
    ]
    assert G._already_called(history, "read_page", page) is None
    # The same request again is still a repeat.
    assert G._already_called(history, "request_analysis", request) is not None

    # And after the new call has been answered, a third one is a repeat again.
    history += [
        _asked("c3", "read_page", page),
        ToolMessage(content="[Quelle 1] Scan.pdf S. 3: …", tool_call_id="c3",
                    name="read_page"),
    ]
    assert G._already_called(history, "read_page", page) is not None

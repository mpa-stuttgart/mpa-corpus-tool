"""A finished worker shows its whole answer (2026-09-27).

Feedback: \"Jeder Agent ist ja sozusagen eine eigene Suche, also hat den
gleichen Wert wie eine einzelne Suche — wenn ich einen Worker anklicke und er
fertig ist, soll er mir auch die ganze Antwort geben."

A worker's answer used to go to the lead only (the digest, fitted to the
lead's window); the page saw a count of steps and sources. Now its `done`
carries the answer itself:

  * its own text, whole — not the digest the lead reads;
  * its [Quelle N] as `⟦i⟧` markers into `cites`, the finds they name as
    `found` carries them, in the order they are first cited — the worker's
    own numbers never reach the page;
  * cut at a word past SWARM_ANSWER_CHARS, and said so;
  * nothing for a worker that was stopped or ran out of steps: it gave no
    answer, and a partial result of tool excerpts is not one;
  * a branch outside the house sends its model's answer as it came back,
    without any marker — it cites no report.

No model: the workers are scripted, the tools register what the script says.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

from test_a_swarm_tells_what_it_found import FINDS, _Picker  # noqa: E402


class _Answering:
    """Searches its queries, then answers with `text`."""

    def __init__(self, queries: list[str], text: str):
        self.queries = queries
        self.text = text

    def invoke(self, messages, config=None):
        done = sum(1 for m in messages if isinstance(m, AIMessage))
        if done < len(self.queries):
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": self.queries[done]},
                 "id": f"s{done}"}])
        return AIMessage(content=self.text)


@pytest.fixture()
def rig(monkeypatch):
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        query = str(args.get("query") or "")
        lines = []
        for file, place, address in FINDS.get(query, []):
            n = sources.register(reg, file, place, matches=[query],
                                 **(address or {}))
            lines.append(f"[Quelle {n}] {file} {place or ''}")
        return "\n".join(lines) or "nichts", len(lines), []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    # The schemas read the corpus's filters from the store: two workers
    # starting at once lock the suite's SQLite file. The scripted workers
    # need no schema — as in every other swarm test.
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [])
    SC.reset()
    yield
    SC.reset()


def _delegate(tasks: dict[str, _Answering], *, max_steps: int = 8) -> list[dict]:
    events: list[dict] = []
    profile = SA.FanoutProfile(worker_model="m",
                               worker_think=False, max_steps=max_steps,
                               concurrency=2, request_class="swarm")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: _Picker(tasks))
        SA.run_delegate(sources.new(), [], {"tasks": list(tasks)}, None, "de",
                        "m", emit=events.append, round_no=1, profile=profile)
    return events


def _settled(events: list[dict]) -> dict[int, dict]:
    return {e["index"]: e for e in events
            if e.get("node") == "subagent" and e.get("status") in ("done", "stopped")}


# -- the marker text ----------------------------------------------------------------

def test_citations_become_markers_into_the_finds_they_name():
    reg = sources.new()
    a = sources.register(reg, "752329.pdf", "S. 4", matches=["Riss"],
                         file_id=1, file_version=1, item_type="mpa/page",
                         item_id=41, locator={"page_no": 4})
    b = sources.register(reg, "752466.pdf", "S. 9", matches=["Härte"],
                         file_id=2, file_version=1, item_type="mpa/page",
                         item_id=99, locator={"page_no": 9})
    text, cites, clipped = SA.answer_for_page(
        f"**Ergebnis:** Riss [Quelle {b}], Härte [Quelle {a}, {b}] ."
        f" Unbekannt [Quelle 99].", reg, 0)
    # In the order first cited, once each; the worker's numbers are gone.
    assert [c["key"] for c in cites] == ["2:mpa/page:99", "1:mpa/page:41"]
    assert text == "**Ergebnis:** Riss ⟦1⟧, Härte ⟦2⟧⟦1⟧. Unbekannt."
    assert "Quelle" not in text and not clipped
    for cite in cites:
        assert set(sources.ADDRESS_KEYS) <= set(cite) and "no" not in cite


def test_a_long_answer_is_cut_at_a_word_and_says_so():
    text, _, clipped = SA.answer_for_page("wort " * 100, sources.new(), 40)
    assert clipped and text.endswith("…") and len(text) <= 40
    assert not text[:-1].endswith(" wor")


# -- on the stream -------------------------------------------------------------------

def test_a_finished_worker_sends_its_whole_answer(rig, monkeypatch):
    # Longer than the digest limit: the lead reads the digest, the page the
    # whole — the digest's model call is scripted away.
    monkeypatch.setattr(C, "SUBAGENT_DIGEST_CHARS", 60)
    monkeypatch.setattr(SA, "_digest", lambda answer, *a, **kw: "Kurz [Quelle 1].")
    long = "Ergebnis: Rm = 510 MPa [Quelle 1]. " + "Weitere Befunde folgen. " * 6
    events = _delegate({"Zugfestigkeit": _Answering(["p41"], long),
                        "Härte": _Answering(["p99"], "Ergebnis: 220 HV [Quelle 1].")})
    done = _settled(events)
    assert set(done) == {0, 1}
    first = done[0]
    assert first["status"] == "done"
    assert first["answer"].startswith("Ergebnis: Rm = 510 MPa ⟦1⟧.")
    assert "Weitere Befunde folgen." in first["answer"]
    assert [c["key"] for c in first["cites"]] == ["1:mpa/page:41"]
    assert "answer_clipped" not in first
    assert done[1]["answer"] == "Ergebnis: 220 HV ⟦1⟧."
    assert [c["key"] for c in done[1]["cites"]] == ["2:mpa/page:99"]


def test_a_worker_without_an_answer_sends_none(rig):
    # Out of steps before it answered: the row settles, no answer on it.
    events = _delegate({"Zugfestigkeit": _Answering(["p41", "p99", "p41"], "nie")},
                       max_steps=1)
    [only] = _settled(events).values()
    assert only.get("exhausted") is True
    assert "answer" not in only and "cites" not in only


def test_the_answer_is_cut_where_the_setting_says(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_ANSWER_CHARS", 30)
    events = _delegate({"Zugfestigkeit": _Answering([], "Ergebnis: " + "lang " * 40)})
    [only] = _settled(events).values()
    assert only["answer_clipped"] is True and len(only["answer"]) <= 30


# -- what it says on the way (2026-10-15) ------------------------------------------

class _Saying(_Answering):
    """Says why beside its search: a reasoning chain, or plain words."""

    def __init__(self, queries: list[str], text: str, said: str, reasoning: bool):
        super().__init__(queries, text)
        self.said, self.reasoning = said, reasoning

    def invoke(self, messages, config=None):
        msg = super().invoke(messages, config)
        if not msg.tool_calls:
            return msg
        if self.reasoning:
            return AIMessage(content="", tool_calls=msg.tool_calls,
                             additional_kwargs={"reasoning_content": self.said})
        return AIMessage(content=self.said, tool_calls=msg.tool_calls)


def test_a_worker_says_what_it_thinks_beside_its_calls(rig):
    """"A worker looks like the agent": what it says beside a tool call —
    its reasoning where the model gives one, else its words — is posted as
    `thought`, readable as the page reads a worker; nothing said, nothing
    posted."""
    events = _delegate({
        "Zugfestigkeit": _Saying(["p41", "p41"], "Ergebnis: Rm [Quelle 1].",
                                 "Wie bei [Quelle 1] noch einmal prüfen.", reasoning=True),
        "Härte": _Saying(["p99"], "Ergebnis: 220 HV [Quelle 1].",
                         "Erst die Härte suchen.", reasoning=False),
        "Dichte": _Answering(["nothing"], "Ergebnis: keine Angabe."),
    })
    thoughts = [e for e in events if e.get("node") == "subagent"
                and e.get("status") == "thought"]
    assert {e["index"] for e in thoughts} == {0, 1}
    first, second = [e for e in thoughts if e["index"] == 0]
    assert first["step"] == 1 and second["step"] == 2
    # Said before the first find: the number names nothing yet, and goes.
    assert first["text"] == "Wie bei noch einmal prüfen."
    # After it, the place it names — never the worker's own number.
    assert second["text"] == "Wie bei (752329.pdf, S. 4) noch einmal prüfen."
    [words] = [e for e in thoughts if e["index"] == 1]
    assert words["text"] == "Erst die Härte suchen."


def test_a_long_thought_is_cut_at_a_word(monkeypatch):
    monkeypatch.setattr(C, "SWARM_THOUGHT_CHARS", 40)
    call = [{"name": "search", "args": {}, "id": "x"}]
    said = SA.own_words(AIMessage(content="wort " * 50, tool_calls=call), sources.new())
    assert said.endswith("…") and len(said) <= 40
    assert SA.own_words(AIMessage(content="", tool_calls=call), sources.new()) == ""

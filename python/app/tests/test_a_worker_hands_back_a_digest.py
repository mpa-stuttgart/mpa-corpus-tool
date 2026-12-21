"""A worker hands back a digest (2026-09-26).

A worker's final answer ran to SUBAGENT_NUM_PREDICT tokens of prose, and five
of them with their tool results were the 59k-token merge of 2026-09-26; the
merge's cut of that day is blunt. And every worker was handed EVERY note of
the lead's working memory at its start — up to MEMORY_MAX_NOTES ×
MEMORY_NOTE_CHARS in each prompt — while the lead's own memory list listed
them all too. Now:

  * the worker's system prompt asks for a digest as the final answer —
    findings with their [Quelle N], one line of evidence per source, what
    was not found, what stays open — and names the tools the worker has;
  * a final answer longer than SUBAGENT_DIGEST_CHARS is condensed ONCE by
    the same model, without tools (`subagent.condense`), as one more step
    with a progress row like every model call; a digest still too long, or
    a condense that fails or loses every citation, is a cut at a word closed
    with `subagent.digest_cut` — the worker still settles done, and the
    registry and the swarm's `numbers` stay complete;
  * a short answer gets no extra call, a partial result no digest step, and
    the `found` and `progress` events keep their shape;
  * the notes a worker is handed are chosen for its subtask
    (`select_notes`): the ones sharing the most word stems, at most
    SUBAGENT_MEMORY_NOTES within SUBAGENT_MEMORY_CHARS, the newest first
    among equals, under a head that says how many of how many — the old
    head when everything fits; its own notes go back in full;
  * the lead's memory list shows the newest MEMORY_LIST_MAX notes and says
    how many older ones there are.

No model: the workers are scripted, the tools register what the script says.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph import tools as TOOLS  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

TID = "t-digest"
LIMIT = C.SUBAGENT_DIGEST_CHARS
CONDENSE = S("subagent.condense", "de", chars=LIMIT)


def _address(file_id: int, item_id: int) -> dict:
    return {"file_id": file_id, "file_version": 1, "item_type": "mpa/page",
            "item_id": item_id, "locator": {"page_no": item_id % 100}}


#: What a search for `query` registers: (file, place, address).
FINDS = {
    "p41": [("752329.pdf", "S. 4", _address(1, 41))],
    "p99": [("752466.pdf", "S. 9", _address(2, 99))],
}


def _prose(chars: int, page: str = "p41") -> str:
    """A worker's answer of exactly `chars` characters, cited front and back."""
    head = f"Befund zu {page} [Quelle 1]. "
    tail = " Ende [Quelle 1]."
    filler = "Zugfestigkeit gemessen und bewertet " * (chars // 30 + 1)
    return (head + filler)[:chars - len(tail)] + tail


#: What a worker hands back when it condenses as asked.
DIGEST = ("Ergebnis: Rm 520 MPa bei S355 [Quelle 1].\n"
          "Belege: [Quelle 1] — 752329.pdf, S. 4 — Rm = 520 MPa, Re = 380 MPa.\n"
          "Nicht gefunden: Kerbschlagarbeit.\n"
          "Offen: Prüftemperatur.")


class _Worker:
    """Runs its script of tool calls (a string is a search, a tuple a named
    call), then answers `answer`; asked to condense, answers `condensed` —
    or raises it. Every call's messages are kept."""

    def __init__(self, script: list, answer: str, condensed=None):
        self.script, self.answer, self.condensed = script, answer, condensed
        self.calls: list[list] = []

    def invoke(self, messages, config=None):
        self.calls.append(list(messages))
        last = messages[-1]
        if isinstance(last, HumanMessage) and last.content == CONDENSE:
            if isinstance(self.condensed, Exception):
                raise self.condensed
            return AIMessage(content=self.condensed or "")
        done = sum(1 for m in messages if isinstance(m, AIMessage))
        if done < len(self.script):
            step = self.script[done]
            name, args = (step if isinstance(step, tuple)
                          else ("search", {"query": step}))
            return AIMessage(content="", tool_calls=[
                {"name": name, "args": args, "id": f"s{done}"}])
        return AIMessage(content=self.answer)

    @property
    def condense_calls(self) -> list[list]:
        return [c for c in self.calls
                if isinstance(c[-1], HumanMessage) and c[-1].content == CONDENSE]


@pytest.fixture()
def rig(monkeypatch):
    """The tools, scripted: a search registers what FINDS says for its
    query, a memory_write appends its note. The worker's tool schema reads
    the index for the live filters — it goes to a scripted model anyway."""
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        if name == "memory_write":
            mem.append(str(args.get("note") or ""))
            return "ok", 1, []
        query = str(args.get("query") or "")
        lines = []
        for file, place, address in FINDS.get(query, []):
            n = sources.register(reg, file, place, matches=[query], **address)
            lines.append(f"[Quelle {n}] {file} {place}")
        return "\n".join(lines) or "nichts", len(lines), []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [])
    SC.reset()
    yield
    SC.reset()


def _run(worker: _Worker, *, memory: list[str] | None = None,
         task: str = "Teilaufgabe",
         max_steps: int = 8) -> tuple[dict, list[dict], list[dict]]:
    """One worker on its own: its result, its events off the swarm's queue,
    and the kwargs of every model it was built with."""
    swarm = SC.Swarm(TID, 1, [task])
    builds: list[dict] = []

    def make_llm(model=None, **kw):
        builds.append(dict(kw))
        return worker

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", make_llm)
        res = SA.run_subagent(task, list(memory or []), None, "de", "m",
                              swarm=swarm, index=0, round_no=1,
                              max_steps=max_steps)
    return res, swarm.drain(), builds


def _of(events: list[dict], status: str) -> list[dict]:
    return [e for e in events if e.get("status") == status]


def _steps(events: list[dict]) -> list[tuple[int, str]]:
    return [(e["step"], e["tool"]) for e in _of(events, "progress")]


def _note_head() -> str:
    """The cut note up to its first number."""
    return S("subagent.digest_cut", "de", kept=1, total=2).split("1")[0]


# -- the digest -------------------------------------------------------------------

def test_a_long_answer_is_condensed_once_by_the_worker_itself(rig):
    worker = _Worker(["p41"], _prose(20_000), DIGEST)
    res, events, builds = _run(worker)
    # Three calls: the search, the answer, the condense — the last one asked
    # with the instruction on top of the worker's own answer.
    assert len(worker.calls) == 3
    [condense] = worker.condense_calls
    assert isinstance(condense[-2], AIMessage)
    assert condense[-2].content == _prose(20_000)
    # Built without tools and without reasoning; the worker's own calls with
    # tools, on the same output budget.
    assert "tools" in builds[0] and builds[0]["tools"] == []
    assert "tools" not in builds[-1] and builds[-1]["think"] is False
    assert builds[-1]["num_predict"] == builds[0]["num_predict"]
    # The digest is the worker's answer now: within the limit, uncut.
    assert res["answer"] == DIGEST
    assert len(res["answer"]) <= LIMIT
    assert _note_head() not in res["answer"]
    assert res["stopped"] is False and res["exhausted"] is False
    # The extra call is a step, and the step is a row like every model call.
    assert res["steps"] == 3
    assert _steps(events) == [(0, ""), (1, ""), (1, "search"), (2, ""), (3, "")]


def test_a_digest_still_too_long_is_cut_with_the_note(rig):
    worker = _Worker(["p41"], _prose(20_000), _prose(9_000))
    res, _, _ = _run(worker)
    assert len(worker.condense_calls) == 1
    assert len(res["answer"]) <= LIMIT
    # The cut is of the digest, not of the prose, and the note says so.
    head, note = res["answer"].rsplit("\n", 1)
    assert note == S("subagent.digest_cut", "de", kept=len(head), total=9_000)
    assert head.startswith("Befund zu p41 [Quelle 1].")
    # A prefix of the digest, ending on a word.
    assert _prose(9_000).startswith(head) and _prose(9_000)[len(head)] == " "


def test_a_condense_that_fails_cuts_the_answer_and_the_worker_settles_done(rig):
    worker = _Worker(["p41"], _prose(20_000), RuntimeError("engine gone"))
    res, events, _ = _run(worker)
    assert len(worker.condense_calls) == 1
    assert len(res["answer"]) <= LIMIT
    head, note = res["answer"].rsplit("\n", 1)
    assert note == S("subagent.digest_cut", "de", kept=len(head), total=20_000)
    assert head.startswith("Befund zu p41 [Quelle 1].")
    assert res["stopped"] is False and res["exhausted"] is False
    assert res["steps"] == 3 and _steps(events)[-1] == (3, "")


def test_a_digest_that_lost_every_citation_is_no_digest(rig):
    # The model answered the condense with prose that cites nothing: the
    # answer is cut instead, and its citations stay.
    worker = _Worker(["p41"], _prose(20_000), "Kurz gesagt: alles in Ordnung.")
    res, _, _ = _run(worker)
    head, note = res["answer"].rsplit("\n", 1)
    assert "[Quelle 1]" in head
    assert note == S("subagent.digest_cut", "de", kept=len(head), total=20_000)


def test_a_short_answer_gets_no_extra_call(rig):
    worker = _Worker(["p41"], "Befund [Quelle 1].")
    res, events, builds = _run(worker)
    assert len(worker.calls) == 2 and worker.condense_calls == []
    assert res["answer"] == "Befund [Quelle 1]." and res["steps"] == 2
    assert len(builds) == 2 and all("tools" in b for b in builds)
    assert _steps(events) == [(0, ""), (1, ""), (1, "search"), (2, "")]


def test_a_worker_out_of_steps_hands_back_its_partial_result_undigested(rig):
    worker = _Worker(["p41", "p99"], _prose(20_000), DIGEST)
    res, _, _ = _run(worker, max_steps=1)
    assert res["exhausted"] is True and worker.condense_calls == []
    assert res["answer"].startswith(
        S("subagent.exhausted_partial", "de", steps=1))


def test_the_step_is_off_at_zero(rig, monkeypatch):
    monkeypatch.setattr(C, "SUBAGENT_DIGEST_CHARS", 0)
    worker = _Worker(["p41"], _prose(20_000), DIGEST)
    res, _, _ = _run(worker)
    assert worker.condense_calls == [] and res["answer"] == _prose(20_000)


def test_the_events_keep_their_shape_and_the_extra_step_is_a_model_call(rig):
    worker = _Worker(["p41"], _prose(20_000), DIGEST)
    _, events, _ = _run(worker)
    progress = _of(events, "progress")
    assert len({frozenset(e) for e in progress}) == 1
    assert set(progress[0]) == {"type", "node", "round", "index", "status",
                                "step", "tool", "detail", "raw_args",
                                "sources", "elapsed_ms"}
    last = progress[-1]
    assert last["tool"] == "" and last["detail"] == "" and last["raw_args"] == {}
    assert last["sources"] == 1 and last["step"] == 3
    assert last["type"] == "phase" and last["node"] == "subagent"
    # The find was told once, at the search, as before — nothing else.
    [found] = _of(events, "found")
    assert found["step"] == 1
    assert [f["key"] for f in found["finds"]] == ["1:mpa/page:41"]
    # And, since 2026-09-27, what the search brought — for the search only:
    # the digest's step is a model call and brings no outcome of its own.
    assert [o["step"] for o in _of(events, "outcome")] == [1]
    assert {e["status"] for e in events} == {"progress", "found", "outcome"}


def test_the_prompt_names_the_tools_the_worker_has(monkeypatch):
    monkeypatch.setattr(TOOLS, "_live_filters", lambda conn=None: {})
    names = {tc["function"]["name"] for tc in TOOLS.subagent_tools()}
    assert names == {"search", "search_document", "find_figures", "read_page",
                     "document_info", "memory_write", "memory_read"}
    for lang in ("de", "en"):
        prompt = S("subagent.system", lang)
        for name in names:
            assert name in prompt, (lang, name)
        assert "[Quelle N]" in prompt and "250" in prompt


# -- the merge ------------------------------------------------------------------------

class _Picker:
    """One model object for the pool: it answers as the worker whose task
    the conversation opens with."""

    def __init__(self, workers: dict[str, _Worker]):
        self.workers = workers

    def invoke(self, messages, config=None):
        task = str(messages[1].content)
        for name, worker in self.workers.items():
            if task.startswith(name):
                return worker.invoke(messages, config)
        raise AssertionError(f"no worker for {task!r}")


def _delegate(workers: dict[str, _Worker]) -> tuple[str, dict, list[dict]]:
    """`run_delegate` outside the graph, every worker scripted by its task."""
    events: list[dict] = []
    reg = sources.new()
    profile = SA.FanoutProfile(worker_model="m",
                               worker_think=False, max_steps=8, concurrency=2,
                               request_class="swarm")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: _Picker(workers))
        text, count = SA.run_delegate(reg, [], {"tasks": list(workers)}, None,
                                      "de", "m", emit=events.append, round_no=1,
                                      profile=profile)
    assert count == len(workers)
    return text, reg, events


def test_the_merge_numbers_every_find_after_a_cut(rig):
    text, reg, events = _delegate({
        "Erster": _Worker(["p41"], _prose(20_000, "p41"), RuntimeError("gone")),
        "Zweiter": _Worker(["p99"], _prose(20_000, "p99"), DIGEST)})
    # Both settled done (in the order they finished — the condensing one is
    # a step behind); the cut one's row is a done row like the other's.
    settled = [ev for ev in events if ev.get("node") == "subagent"
               and ev.get("status") == "done"]
    assert sorted(ev["index"] for ev in settled) == [0, 1]
    assert all(ev["steps"] == 3 for ev in settled)
    # The registry has every find, numbered in task order, and the page is
    # told every number — the cut touched none of it.
    assert sorted(info["file"] for info in reg["info"].values()) == [
        "752329.pdf", "752466.pdf"]
    [done] = [ev for ev in events if ev.get("node") == "swarm"
              and ev.get("status") == "done"]
    assert done["numbers"] == {"1:mpa/page:41": 1, "2:mpa/page:99": 2}
    assert done["sources"] == 2
    # The kept part of the cut answer cites the parent's number, the digest
    # of the other worker too; the head says the lead reads the pages.
    assert "Befund zu p41 [Quelle 1]." in text
    assert "Rm 520 MPa bei S355 [Quelle 2]." in text
    assert text.count(_note_head()) == 1
    assert text.startswith(S("delegate.head", "de", n=2))
    assert "read_page" in S("delegate.head", "de", n=2)
    assert "read_page" in S("swarm.synthesize", "de")


# -- the memory a worker receives ---------------------------------------------------

TASK = "Nur Bericht 752329: Ergebnisse des Zugversuchs an S355"
#: Which of the thirty notes are about the task's report and test.
MATCHING = [i for i in range(30) if i % 5 in (0, 2)]


def _notes() -> list[str]:
    """Thirty notes of the lead: twelve about report 752329 and its tensile
    test, the others about other reports or other things."""
    notes = []
    for i in range(30):
        if i in MATCHING:
            notes.append(f"Notiz {i}: Bericht 752329, Zugversuch S355,"
                         f" Rm = {500 + i} MPa [Quelle {i + 1}]")
        elif i % 2:
            notes.append(f"Notiz {i}: Bericht 7524{i:02d}, Kerbschlagarbeit"
                         f" bei -20 °C [Quelle {i + 1}]")
        else:
            notes.append(f"Notiz {i}: Kunde fragt nach Lieferfrist und Kosten")
    return notes


def test_a_worker_reads_the_notes_that_fit_its_subtask(rig):
    notes = _notes()
    assert len(MATCHING) == C.SUBAGENT_MEMORY_NOTES == 12
    chosen, selected = SA.select_notes(notes, TASK)
    assert selected is True
    # The twelve about the report, the newest first among equals.
    assert chosen == [notes[i] for i in reversed(MATCHING)]
    # And that is what the worker's task text carries, under a head that
    # says how many of how many; its own note still goes back.
    worker = _Worker(["p41", ("memory_write", {"note": "Eigene Notiz"})],
                     "Befund [Quelle 1].")
    res, _, _ = _run(worker, memory=notes, task=TASK)
    prompt = str(worker.calls[0][1].content)
    assert prompt.startswith(TASK)
    assert S("mem.list_selected", "de", shown=12, total=30) in prompt
    assert S("mem.list_head", "de", n=30) not in prompt
    for i in range(30):
        assert (notes[i] in prompt) == (i in MATCHING), i
    assert "Lieferfrist" not in prompt and "Kerbschlagarbeit" not in prompt
    assert res["notes"] == ["Eigene Notiz"]


def test_when_every_note_fits_the_old_head_stays(rig):
    notes = _notes()[:5]
    assert SA.select_notes(notes, TASK) == (notes, False)
    worker = _Worker(["p41"], "Befund [Quelle 1].")
    _run(worker, memory=notes, task=TASK)
    prompt = str(worker.calls[0][1].content)
    assert S("mem.list_head", "de", n=5) in prompt
    assert S("mem.list_selected", "de", shown=5, total=5) not in prompt
    # In their order, every one of them.
    at = [prompt.index(n) for n in notes]
    assert at == sorted(at)


def test_the_selection_keeps_to_its_characters():
    fat = [f"Notiz {i}: Bericht 752329 " + "x" * 970 for i in range(12)]
    thin = "Notiz 12: Bericht 752329, kurz"
    chosen, selected = SA.select_notes(fat + [thin], TASK, limit=12, chars=6000)
    assert selected is True
    # Six fat ones fit the budget; the thin one further down is taken too —
    # a note that does not fit is passed over, not the end of the list.
    assert len(chosen) == 7 and thin in chosen
    assert sum(len(n) for n in chosen) <= 6000
    # Word stems: a plural and its singular are one, umlauts kept, a report
    # number is itself, a stop-word and a page number are nothing.
    assert SA._stems("Berichte Berichten Berichts") == {"bericht"}
    assert SA._stems("Zugfestigkeiten und Prüfungen der Proben, S. 4") == {
        "zugfest", "prüfung", "prob"}
    assert SA._stems("Bericht 752329, 2019") == {"bericht", "752329", "2019"}


# -- the lead's list ------------------------------------------------------------------

def test_the_leads_list_shows_the_newest_notes_and_counts_the_older():
    memory = [f"Notiz {i}" for i in range(1, 61)]
    text, count, rows = TOOLS.tool_memory_read(memory, "de")
    lines = text.split("\n")
    assert lines[0] == S("mem.list_head", "de", n=60)
    assert lines[1] == "21. Notiz 21" and lines[-2] == "60. Notiz 60"
    assert lines[-1] == S("mem.list_more", "de", rest=20)
    assert len(lines) == 2 + C.MEMORY_LIST_MAX == 42
    assert "20. Notiz 20" not in text
    assert count == 60 and rows == []
    # Forty fit whole, without the line.
    text, _, _ = TOOLS.tool_memory_read(memory[:40], "de")
    assert text.split("\n")[-1] == "40. Notiz 40"
    assert S("mem.list_more", "de", rest=1).split("1")[0] not in text
    assert TOOLS.tool_memory_read([], "de")[0] == S("mem.empty", "de")

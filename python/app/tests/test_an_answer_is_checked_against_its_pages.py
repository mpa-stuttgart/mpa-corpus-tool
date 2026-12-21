"""An answer is checked against its pages (2026-10-13).

Every sentence of the newest answer that cites a page is put to a model
that did not write it, with that page's text (agentgraph/verify.py,
graph.verify_node):

  * a claim is one sentence and one cited number; a bracket the registry
    does not know is no claim, a label beside a number is none;
  * the verdict is one of three words and one line of the page's own words,
    read in both languages; anything else is unchecked, and said so;
  * a citation without an address, a figure, a source of another corpus
    and a page without text stay unchecked with their reason — never
    counted as supported;
  * the questions go out a few at a time and the pass has a budget: what is
    not in by then is unchecked, and a model that fails costs one claim;
  * every verdict goes on the stream as it arrives, the pass closes with
    its counts, the trace keeps every claim;
  * an unsupported sentence is corrected ONCE where it stands, against the
    page the check read (2026-11-06): the answer is never withdrawn, the
    rest of it stays word for word, the corrected sentences are checked
    again and only marked, the stored answer is the corrected one;
    a correction that adds a number or several lines does not stand;
    "answer now" is never corrected;
  * no model: no check, no event, the turn ends as it always did.

No model and no store: the verifier and the lead are scripted, the page
text comes from a fake fetch, the checkpoint lives in tmp.
"""
from __future__ import annotations

import json
import time

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import (AIMessage, AIMessageChunk,  # noqa: E402
                                     HumanMessage)

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import verify as V  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

PAGE = ("Zugversuch nach DIN EN ISO 6892-1. Die Zugfestigkeit Rm lag bei"
        " 510 MPa. Die Dehngrenze Rp0,2 betrug 355 MPa. Bruchdehnung A 22 %.")


def _reg() -> dict:
    reg = sources.new()
    sources.register(reg, "752329.pdf", "S. 4", matches=["Rm"], file_id=1,
                     file_version=1, item_type="mpa/page", item_id=41,
                     locator={"page_no": 4})
    sources.register(reg, "752329.pdf", None)                     # document-level
    sources.register(reg, "752329.pdf", "S. 9", figure={"image_key": "k9"},
                     file_id=1, file_version=1, item_type="pdf/figure",
                     item_id=9)
    sources.register(reg, "752330.pdf", "S. 2")                  # no address
    return reg


# -- the claims ------------------------------------------------------------------------

def test_a_claim_is_one_sentence_and_one_number():
    reg = _reg()
    text = ("Die Zugfestigkeit lag bei 510 MPa [Quelle 1]. Die Dehngrenze"
            " betrug 355 MPa [Quelle 1, 2].\n\n- Siehe [Quelle 3].\n"
            "Ein Satz ohne Beleg. Unbekannt [Quelle 9].")
    claims = V.claims_of(text, reg)
    assert [(c.no, c.prose) for c in claims] == [
        (1, "Die Zugfestigkeit lag bei 510 MPa."),
        (1, "Die Dehngrenze betrug 355 MPa."),
        (2, "Die Dehngrenze betrug 355 MPa.")]
    # A label is no claim, an unknown number names no page.
    assert all(c.no != 3 and c.no != 9 for c in claims)
    assert V.claims_of(text, reg, limit=1) == claims[:1]
    assert V.claims_of("Kein Beleg hier.", reg) == []


def test_a_sentence_is_not_cut_at_an_abbreviation():
    reg = _reg()
    claims = V.claims_of("Der Wert steht auf S. 4, z. B. in Tab. 3 [Quelle 1].", reg)
    assert [c.prose for c in claims] == ["Der Wert steht auf S. 4, z. B. in Tab. 3."]
    assert claims[0].shared == 0 and not claims[0].partial_of_sentence


def test_a_sentence_that_cites_page_after_page_is_cut_at_its_brackets():
    """Live, 2026-10-13: a comparison table's row cited three reports and
    every page was judged against the whole row — unsupported, though it
    carried its own cell. A page is asked about what it is cited for."""
    reg = _reg()
    sources.register(reg, "801.pdf", "S. 2", file_id=2, file_version=1,
                     item_type="mpa/page", item_id=42, locator={"page_no": 2})
    text = ("Die Zugfestigkeit lag bei 510 MPa [Quelle 1], die Bruchdehnung"
            " bei 22 % [Quelle 5].")
    claims = V.claims_of(text, reg)
    assert [(c.no, c.prose, c.partial_of_sentence) for c in claims] == [
        (1, "Die Zugfestigkeit lag bei 510 MPa", True),
        (5, "die Bruchdehnung bei 22 %", True)]
    # The whole sentence stays as context.
    assert all(c.sentence == text for c in claims)
    # A table row is its cells, each read with the row's label: a page is
    # never asked about the other columns, and never about a bare number.
    row = ("| Merkmal | Bericht A | Bericht B |\n|---|---|---|\n"
           "| Zugfestigkeit | 510 MPa [Quelle 1] | 480 MPa [Quelle 5] |")
    claims = V.claims_of(row, reg)
    assert [(c.no, c.prose, c.partial_of_sentence) for c in claims] == [
        (1, "Zugfestigkeit: 510 MPa", False), (5, "Zugfestigkeit: 480 MPa", False)]
    # A bracket that names several pages: each claim knows how many others
    # share it; a part too short to be a claim is the whole sentence.
    claims = V.claims_of("Siehe [Quelle 5] und die Werte dort [Quelle 1, 5].", reg)
    assert [(c.no, c.prose, c.shared) for c in claims] == [
        (5, "Siehe und die Werte dort.", 0),
        (1, "und die Werte dort", 1), (5, "und die Werte dort", 1)]


def test_a_formula_stays_in_its_sentence():
    """The chat renders LaTeX, and the models write it: a full stop or an
    underscore inside a formula is neither a sentence end nor a markdown
    mark, and a display formula on lines of its own belongs to the sentence
    around it — not a stray "[Quelle 1]." to check and a value nobody
    checks."""
    reg = _reg()
    claims = V.claims_of("Es gilt $\\sigma = F/A. B = 2$ für die Probe [Quelle 1].",
                         reg)
    assert [c.prose for c in claims] == [
        "Es gilt $\\sigma = F/A. B = 2$ für die Probe."]
    claims = V.claims_of("Die Dehngrenze $R_{p0.2} = 355\\,\\mathrm{MPa}$ wurde"
                         " erreicht [Quelle 1]. Die Bruchdehnung lag bei 22 %"
                         " [Quelle 1].", reg)
    assert [c.prose for c in claims] == [
        "Die Dehngrenze $R_{p0.2} = 355\\,\\mathrm{MPa}$ wurde erreicht.",
        "Die Bruchdehnung lag bei 22 %."]
    for text in ("Die Zugfestigkeit ergibt sich aus\n$$\nR_m = \\frac{F_m}{S_0}"
                 " = 510\\,\\text{MPa}.\n$$\nwie im Bericht [Quelle 1].",
                 "Die Zugfestigkeit ergibt sich aus\n\\[ R_m = 510\\,"
                 "\\text{MPa}. \\]\n[Quelle 1]"):
        claims = V.claims_of(text, reg)
        assert len(claims) == 1 and "510" in claims[0].prose
        assert claims[0].prose.startswith("Die Zugfestigkeit ergibt sich aus")
    # A list after a display formula stays a list of its own.
    claims = V.claims_of("- Punkt:\n  $$E = 1$$\n- Die Zugfestigkeit lag bei"
                         " 510 MPa [Quelle 1].", reg)
    assert [c.prose for c in claims] == ["Die Zugfestigkeit lag bei 510 MPa."]
    # Prices are no formulas, and a broken formula breaks nothing.
    claims = V.claims_of("Die Prüfung kostete $5 und $10 je Probe [Quelle 1].", reg)
    assert [c.prose for c in claims] == ["Die Prüfung kostete $5 und $10 je Probe."]
    assert V.claims_of("Kaputt $\\frac{1}{$ und $$ offen [Quelle 1].", reg)


# -- the verdict -----------------------------------------------------------------------

@pytest.mark.parametrize("answer, verdict, quote", [
    ("URTEIL: gestützt\nBELEG: Rm lag bei 510 MPa.", V.SUPPORTED, "Rm lag bei 510 MPa."),
    ("gestützt\nBELEG: „Rm lag bei 510 MPa.“", V.SUPPORTED, "Rm lag bei 510 MPa."),
    ("nicht gestützt\nBELEG: Rp0,2 betrug 355 MPa", V.UNSUPPORTED, "Rp0,2 betrug 355 MPa"),
    ("teilweise\nBELEG: keiner", V.PARTIAL, ""),
    ("unsupported\nQUOTE: none", V.UNSUPPORTED, ""),
    ("<think>hm</think>URTEIL: supported\nBELEG: 510 MPa", V.SUPPORTED, "510 MPa"),
    # The quote first and the verdict under it, a blank line in front: the
    # verdict is read where it stands (Qwen 3.8 on vLLM, 2026-10-13).
    ("BELEG: 510 MPa\nURTEIL: gestützt", V.SUPPORTED, "510 MPa"),
    ("\n\nteilweise\nBELEG: keiner", V.PARTIAL, ""),
    ("BELEG: 510 MPa\ngestützt", V.SUPPORTED, "510 MPa"),
    # A quote alone is no verdict.
    ("BELEG: MPA-Nr. 856967 Masterarbeit", V.UNCHECKED, "MPA-Nr. 856967 Masterarbeit"),
    ("Ich bin mir nicht sicher.", V.UNCHECKED, ""),
    ("", V.UNCHECKED, ""),
])
def test_the_verdict_is_read_in_both_languages(answer, verdict, quote):
    assert V.parse(answer, "de") == (verdict, quote)


def test_the_question_is_prefilled_on_ollama_and_plain_on_a_compat_service(monkeypatch):
    """A vLLM service takes the prefilled assistant turn as a finished one
    and answers with the second line alone (live, 13 of 24 claims): there
    the model is asked plainly. A part of a sentence brings the sentence as
    context; a shared bracket brings the rule for it."""
    from backend.services import llm
    calls: list[list[dict]] = []

    def chat_raw(messages, **kw):
        calls.append(messages)
        return {"content": "URTEIL: gestützt\nBELEG: 510 MPa"}

    monkeypatch.setattr(llm, "chat_raw", chat_raw)
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {"qwen3.8-27b-int4": "qwen38-chat-server"})
    part = V.Claim(no=1, sentence="Rm 510 MPa [Quelle 1], A 22 % [Quelle 5].",
                   prose="Rm 510 MPa", shared=2, partial_of_sentence=True)
    whole = V.Claim(no=1, sentence="Rm lag bei 510 MPa [Quelle 1].",
                    prose="Rm lag bei 510 MPa.")
    assert V.ask_model("qwen3.8-27b-int4", "de", 5.0)(part, PAGE, "752329.pdf", "S. 4") \
        == (V.SUPPORTED, "510 MPa")
    assert [m["role"] for m in calls[-1]] == ["system", "user"]
    user = calls[-1][1]["content"]
    assert S("verify.user_context", "de", sentence=part.sentence) in user
    assert S("verify.user_shared", "de", n=2) in user
    assert "Rm 510 MPa\n" in user
    V.ask_model("qwen3:8b", "de", 5.0)(whole, PAGE, "752329.pdf", "S. 4")
    assert [m["role"] for m in calls[-1]] == ["system", "user", "assistant"]
    assert calls[-1][-1]["content"] == S("verify.prefill", "de")
    user = calls[-1][1]["content"]
    assert "Zur Einordnung" not in user and "weitere Belege" not in user


def test_a_long_quote_is_capped():
    verdict, quote = V.parse("gestützt\nBELEG: " + "x" * 500, "de")
    assert verdict == V.SUPPORTED and len(quote) == V.QUOTE_CHARS


# -- the pass ----------------------------------------------------------------------------

def _fetch(info: dict) -> tuple[str | None, str]:
    """The fake store: page 41 has the text, nothing else has any."""
    if info.get("figure"):
        return None, V.FIGURE
    if info.get("item_id") == 41:
        return PAGE, ""
    if info.get("item_type"):
        return None, V.NO_TEXT
    return None, V.NO_ADDRESS


def _ask(verdicts: dict[str, str], seen: list | None = None):
    """A verifier scripted by the number in the claim."""
    def ask(claim, excerpt, file, place):
        if seen is not None:
            seen.append((claim, excerpt, file, place))
        for key, word in verdicts.items():
            if key in claim.prose:
                if word == "raise":
                    raise RuntimeError("model down")
                if word == "slow":
                    time.sleep(0.6)
                    return V.SUPPORTED, ""
                return word, f"Seite sagt {key}"
        return V.UNCHECKED, ""
    return ask


def test_the_pass_checks_every_claim_it_can_and_says_why_not_the_rest():
    reg = _reg()
    text = ("Rm lag bei 510 MPa [Quelle 1]. Rp0,2 betrug 400 MPa [Quelle 1]."
            " Der Bericht gilt für Stahl [Quelle 2]. Die Abbildung zeigt"
            " einen Bruch [Quelle 3].")
    seen: list = []
    verdicts = list(V.run(V.claims_of(text, reg), reg, "de", "small",
                          ask=_ask({"510": V.SUPPORTED, "400": V.UNSUPPORTED}, seen),
                          fetch=_fetch, budget_s=5, concurrency=2))
    by_no = {(v.no, v.sentence[:6]): v for v in verdicts}
    assert by_no[(1, "Rm lag")].verdict == V.SUPPORTED
    assert by_no[(1, "Rm lag")].quote == "Seite sagt 510"
    assert by_no[(1, "Rp0,2 ")].verdict == V.UNSUPPORTED
    assert by_no[(2, "Der Be")].verdict == V.UNCHECKED
    assert by_no[(2, "Der Be")].reason == V.NO_ADDRESS
    assert by_no[(3, "Die Ab")].reason == V.FIGURE
    # Every verdict names its page; the model saw the page's text.
    assert by_no[(1, "Rm lag")].file == "752329.pdf"
    assert by_no[(1, "Rm lag")].place == "S. 4"
    assert all(PAGE in excerpt for _, excerpt, _, _ in seen)
    assert V.counts(verdicts) == {V.SUPPORTED: 1, V.PARTIAL: 0,
                                  V.UNSUPPORTED: 1, V.UNCHECKED: 2}


def test_a_failing_model_costs_one_claim_and_the_budget_the_rest():
    reg = _reg()
    text = "Rm lag bei 510 MPa [Quelle 1]. Rp0,2 betrug 355 MPa [Quelle 1]."
    verdicts = list(V.run(V.claims_of(text, reg), reg, "de", "small",
                          ask=_ask({"510": "raise", "355": V.PARTIAL}),
                          fetch=_fetch, budget_s=5, concurrency=2))
    assert sorted((v.verdict, v.reason) for v in verdicts) == [
        (V.PARTIAL, ""), (V.UNCHECKED, V.FAILED)]
    # Over the budget: what is not in is unchecked, and the pass returns
    # without waiting for the slow one.
    started = time.monotonic()
    verdicts = list(V.run(V.claims_of(text, reg), reg, "de", "small",
                          ask=_ask({"510": "slow", "355": V.SUPPORTED}),
                          fetch=_fetch, budget_s=0.2, concurrency=2))
    assert time.monotonic() - started < 0.55
    assert sorted((v.verdict, v.reason) for v in verdicts) == [
        (V.SUPPORTED, ""), (V.UNCHECKED, V.BUDGET)]


def test_a_long_page_is_shown_around_the_sentence_that_fits_the_claim():
    page = "Vorspann. " * 300 + PAGE + " Nachspann. " * 300
    excerpt = V._excerpt(page, "Rp0,2 betrug 355 MPa", 600)
    assert len(excerpt) <= 600 and "355 MPa" in excerpt


def _unsupported(sentence: str, no: int = 1, quote: str = "Rp0,2 betrug 355 MPa") -> V.Verdict:
    return V.Verdict(no=no, sentence=sentence, verdict=V.UNSUPPORTED, quote=quote,
                     file="752329.pdf", place="S. 4", source=sentence,
                     prose=sentence, excerpt=PAGE)


def test_a_correction_stands_only_as_one_line_with_the_sentences_own_numbers():
    before = "Rp0,2 betrug 400 MPa [Quelle 1]."
    assert V.corrected(before, "Rp0,2 betrug 355 MPa [Quelle 1].") == \
        "Rp0,2 betrug 355 MPa [Quelle 1]."
    assert V.corrected(before, "„Rp0,2 betrug 355 MPa [Quelle 1].“") == \
        "Rp0,2 betrug 355 MPa [Quelle 1]."
    assert V.corrected(before, "STREICHEN") == ""
    assert V.corrected(before, "DELETE.") == ""
    # A number the sentence did not cite, no citation left, two lines,
    # a table bar, nothing: the sentence stays as it was.
    assert V.corrected(before, "Rp0,2 betrug 355 MPa [Quelle 2].") is None
    assert V.corrected(before, "Rp0,2 betrug 355 MPa.") is None
    assert V.corrected(before, "Rp0,2 betrug 355 MPa [Quelle 1].\nGeändert.") is None
    assert V.corrected(before, "| 355 MPa [Quelle 1] |") is None
    assert V.corrected(before, "  ") is None
    # A list item keeps its mark.
    assert V.corrected("- Rp0,2: 400 MPa [Quelle 1].", "Rp0,2: 355 MPa [Quelle 1].") == \
        "- Rp0,2: 355 MPa [Quelle 1]."


def test_a_corrected_sentence_is_replaced_where_it_stands_and_a_struck_one_goes():
    answer = ("Rm lag bei 510 MPa [Quelle 1]. Rp0,2 betrug 400 MPa [Quelle 1]. Ende.\n"
              "- Härte 900 HV [Quelle 1].\n- Bruchdehnung A 22 % [Quelle 1].")
    fixes = {"Rp0,2 betrug 400 MPa [Quelle 1].": "Rp0,2 betrug 355 MPa [Quelle 1].",
             "- Härte 900 HV [Quelle 1].": "STREICHEN"}
    verdicts = [_unsupported(sentence) for sentence in fixes]
    asked: list = []

    def rewrite(sentence, said):
        asked.append((sentence, said))
        return fixes[sentence]

    out, edits = V.mend(answer, verdicts, "de", "small", rewrite=rewrite, budget_s=5)
    assert out == ("Rm lag bei 510 MPa [Quelle 1]. Rp0,2 betrug 355 MPa [Quelle 1]. Ende.\n"
                   "- Bruchdehnung A 22 % [Quelle 1].")
    assert [e.as_dict() for e in edits] == [
        {"before": "Rp0,2 betrug 400 MPa [Quelle 1].", "after": "Rp0,2 betrug 355 MPa [Quelle 1]."},
        {"before": "- Härte 900 HV [Quelle 1].", "after": ""}]
    # The corrector was given the verdicts with the page they were judged on.
    assert all(said[0].excerpt == PAGE for _, said in asked)


def test_a_sentence_struck_inside_a_paragraph_leaves_its_neighbours_joined():
    answer = "Rm lag bei 510 MPa [Quelle 1]. Härte 900 HV [Quelle 1]. Ende."
    out, _ = V.mend(answer, [_unsupported("Härte 900 HV [Quelle 1].")], "de", "small",
                    rewrite=lambda sentence, said: "STREICHEN", budget_s=5)
    assert out == "Rm lag bei 510 MPa [Quelle 1]. Ende."


def test_a_table_cell_is_corrected_without_its_row_label():
    reg = _reg()
    answer = ("| Kennwert | Wert |\n|---|---|\n"
              "| Rp0,2 | 400 MPa [Quelle 1] |")
    [claim] = V.claims_of(answer, reg)
    assert claim.source == "400 MPa [Quelle 1]" and claim.prose.startswith("Rp0,2")


def test_a_correction_that_fails_or_comes_late_leaves_the_sentence():
    answer = "Rp0,2 betrug 400 MPa [Quelle 1]."

    def down(sentence, said):
        raise RuntimeError("model down")

    assert V.mend(answer, [_unsupported(answer)], "de", "small", rewrite=down,
                  budget_s=5) == (answer, [])

    def slow(sentence, said):
        time.sleep(0.6)
        return "Rp0,2 betrug 355 MPa [Quelle 1]."

    assert V.mend(answer, [_unsupported(answer)], "de", "small", rewrite=slow,
                  budget_s=0.2) == (answer, [])


def test_the_corrector_is_told_the_sentence_what_the_page_says_and_the_page(monkeypatch):
    from backend.services import llm
    seen: list = []
    monkeypatch.setattr(llm, "chat_raw", lambda messages, **kw: (
        seen.append(messages) or {"content": "Rp0,2 betrug 355 MPa [Quelle 1]."}))
    rewrite = V.rewrite_model("small", "de", 30)
    v = _unsupported("Rp0,2 betrug 400 MPa [Quelle 1].")
    assert rewrite(v.source, [v]) == "Rp0,2 betrug 355 MPa [Quelle 1]."
    [system, user] = seen[0]
    assert "STREICHEN" in system["content"]
    assert "Rp0,2 betrug 400 MPa [Quelle 1]." in user["content"]
    assert "[Quelle 1] (752329.pdf, S. 4) — die Prüfung fand: Rp0,2 betrug 355 MPa" in user["content"]
    assert PAGE in user["content"]


def test_the_model_is_the_stands_unless_named_and_never_outside_the_house(monkeypatch):
    from backend.services.agentgraph import stand
    monkeypatch.setattr(C, "VERIFY_MODEL", "")
    monkeypatch.setattr(stand, "stand_model", lambda: "qwen3:8b")
    assert V.verify_model() == "qwen3:8b"
    monkeypatch.setattr(stand, "stand_model", lambda: None)
    assert V.verify_model() is None
    monkeypatch.setattr(C, "VERIFY_MODEL", "prüfer:7b")
    assert V.verify_model() == "prüfer:7b"
    monkeypatch.setattr(C, "VERIFY_MODEL", "gpt-oss:120b-cloud")
    assert V.verify_model() is None


# -- the node, in the graph --------------------------------------------------------------

def _search(no: int) -> list:
    return [AIMessageChunk(content="", tool_call_chunks=[
        {"name": "search", "args": json.dumps({"query": f"Zugversuch {no}"}),
         "id": f"c{no}", "index": 0}])]


def _answer(text: str) -> list:
    return [AIMessageChunk(content=text)]


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    rig = {"rounds": [], "calls": [], "asked": []}

    class _Lead:
        def stream(self, messages):
            rig["calls"].append(list(messages))
            yield from rig["rounds"][min(len(rig["calls"]) - 1,
                                         len(rig["rounds"]) - 1)]

    monkeypatch.setattr(G, "make_llm", lambda model=None, **kw: _Lead())

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        n = sources.register(reg, "752329.pdf", "S. 4", matches=["Rm"], file_id=1,
                             file_version=1, item_type="mpa/page", item_id=41,
                             locator={"page_no": 4})
        return f"[Quelle {n}] 752329.pdf S. 4: {PAGE}", 1, []

    monkeypatch.setattr(G, "dispatch_readonly", dispatch)
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    monkeypatch.setattr(V, "verify_model", lambda: "small")
    monkeypatch.setattr(V, "_default_fetch", lambda: _fetch)

    def scripted(model, lang, timeout, group=None):
        return _ask(rig.get("verdicts") or {}, rig["asked"])

    monkeypatch.setattr(V, "ask_model", scripted)

    def corrector(model, lang, timeout, group=None):
        return lambda sentence, said: (rig.get("fixes") or {}).get(sentence, "")

    monkeypatch.setattr(V, "rewrite_model", corrector)
    return rig


def _turn(question: str, tid: str, **kw) -> tuple[dict, list[dict]]:
    events = list(E.run_turn_events(question, thread_id=tid, lang="de",
                                    think=False, model="m", **kw))
    result = {k: v for k, v in events[-1].items() if k != "type"}
    return result, events


def _of(events: list[dict], node: str, status: str | None = None) -> list[dict]:
    return [e for e in events if e.get("node") == node
            and (status is None or e.get("status") == status)]


def test_an_unsupported_sentence_is_corrected_where_it_stands(rig):
    rig["rounds"][:] = [
        _search(1),
        _answer("Rm lag bei 510 MPa [Quelle 1]. Rp0,2 betrug 400 MPa [Quelle 1]."),
        _answer("never asked for")]
    rig["verdicts"] = {"510": V.SUPPORTED, "400": V.UNSUPPORTED, "355": V.SUPPORTED}
    rig["fixes"] = {"Rp0,2 betrug 400 MPa [Quelle 1].": "Rp0,2 betrug 355 MPa [Quelle 1]."}
    result, events = _turn("Welche Kennwerte hat Bericht 752329?", "t-verify")
    # The lead wrote one answer; nobody sent it back for another.
    assert len(rig["calls"]) == 2
    # The answer was never withdrawn: it was patched, one sentence of it.
    assert _of(events, "answer", "discard") == []
    [patch] = _of(events, "answer", "patch")
    corrected = "Rm lag bei 510 MPa [Quelle 1]. Rp0,2 betrug 355 MPa [Quelle 1]."
    assert patch["answer"] == corrected
    assert patch["edits"] == [{"before": "Rp0,2 betrug 400 MPa [Quelle 1].",
                               "after": "Rp0,2 betrug 355 MPa [Quelle 1]."}]
    # One pass, the correction said before it is made, the corrected
    # sentence checked once more.
    statuses = [e["status"] for e in _of(events, "verify")]
    assert statuses == ["active", "claim", "claim", "mending", "claim", "done"]
    [mending] = _of(events, "verify", "mending")
    assert mending["count"] == 1
    [done] = _of(events, "verify", "done")
    assert done == {**done, "supported": 2, "unsupported": 0, "repair": True,
                    "model": "small"}
    assert [v["verdict"] for v in done["verdicts"]] == [V.SUPPORTED, V.SUPPORTED]
    assert done["verdicts"][1]["sentence"] == "Rp0,2 betrug 355 MPa [Quelle 1]."
    # The person gets the corrected answer, and so does the next turn: the
    # stored message is replaced, not joined by a second one.
    assert result["answer"] == corrected
    state = G.get_graph().get_state({"configurable": {"thread_id": "t-verify"}}).values
    answers = [m for m in state["messages"]
               if isinstance(m, AIMessage) and not (m.tool_calls or [])]
    assert [m.content for m in answers] == [corrected]
    assert state["verify_repairs"] == 1 and state["repairing"] is False
    [trace] = [e for e in result["derivation"]["trace"] if e.get("kind") == "verify"]
    assert trace["repair"] is True and len(trace["edits"]) == 1


def test_a_correction_that_cannot_stand_leaves_the_answer_marked(rig):
    rig["rounds"][:] = [_search(1), _answer("Rp0,2 betrug 400 MPa [Quelle 1].")]
    rig["verdicts"] = {"400": V.UNSUPPORTED}
    rig["fixes"] = {"Rp0,2 betrug 400 MPa [Quelle 1].": "Rp0,2 betrug 355 MPa [Quelle 9]."}
    result, events = _turn("Rp0,2?", "t-unfixable")
    assert _of(events, "answer", "patch") == [] and _of(events, "answer", "discard") == []
    [done] = _of(events, "verify", "done")
    assert done["unsupported"] == 1 and done["repair"] is False and "verdicts" not in done
    assert result["answer"] == "Rp0,2 betrug 400 MPa [Quelle 1]."


def test_a_sentence_no_page_carries_is_struck(rig):
    rig["rounds"][:] = [_search(1),
                        _answer("Rm lag bei 510 MPa [Quelle 1]. Die Härte betrug 900 HV [Quelle 1].")]
    rig["verdicts"] = {"510": V.SUPPORTED, "900": V.UNSUPPORTED}
    rig["fixes"] = {"Die Härte betrug 900 HV [Quelle 1].": "STREICHEN"}
    result, events = _turn("Kennwerte?", "t-struck")
    assert result["answer"] == "Rm lag bei 510 MPa [Quelle 1]."
    [done] = _of(events, "verify", "done")
    assert done["supported"] == 1 and done["unsupported"] == 0
    assert [v["verdict"] for v in done["verdicts"]] == [V.SUPPORTED]


def test_a_supported_answer_is_marked_and_not_repaired(rig):
    rig["rounds"][:] = [_search(1), _answer("Rm lag bei 510 MPa [Quelle 1].")]
    rig["verdicts"] = {"510": V.PARTIAL}
    result, events = _turn("Rm?", "t-partial")
    [done] = _of(events, "verify", "done")
    assert done["partial"] == 1 and done["repair"] is False
    assert len(rig["calls"]) == 2
    assert result["answer"] == "Rm lag bei 510 MPa [Quelle 1]."


def test_an_answer_without_a_citation_or_without_a_model_is_not_checked(rig, monkeypatch):
    rig["rounds"][:] = [_answer("Dazu steht nichts im Bestand.")]
    _, events = _turn("Gibt es Schrauben?", "t-uncited")
    assert _of(events, "verify") == []
    monkeypatch.setattr(V, "verify_model", lambda: None)
    rig["rounds"][:] = [_search(1), _answer("Rm lag bei 510 MPa [Quelle 1].")]
    _, events = _turn("Rm?", "t-nomodel")
    assert _of(events, "verify") == []
    monkeypatch.setattr(C, "VERIFY", False)
    monkeypatch.setattr(V, "verify_model", lambda: "small")
    _, events = _turn("Rm?", "t-off")
    assert _of(events, "verify") == []


def test_an_answer_the_person_asked_for_now_is_never_corrected(rig, monkeypatch):
    """The node itself, on a state whose newest answer was "answer now":
    the claims are checked, the unsupported one is said, nothing is
    corrected."""
    events: list[dict] = []
    monkeypatch.setattr(G, "_writer", lambda: events.append)
    reg = _reg()
    rig["fixes"] = {"Rp0,2 betrug 400 MPa [Quelle 1].": "Rp0,2 betrug 355 MPa [Quelle 1]."}
    state = {"messages": [HumanMessage(content="Rp0,2?"),
                          AIMessage(content="Rp0,2 betrug 400 MPa [Quelle 1].", id="a1")],
             "sources": reg, "lang": "de", "round": 3, "user_finalized": True}
    rig["verdicts"] = {"400": V.UNSUPPORTED, "355": V.SUPPORTED}
    upd = G.verify_node(state)
    [done] = [e for e in events if e.get("status") == "done"]
    assert done["unsupported"] == 1 and done["repair"] is False
    assert upd["repairing"] is False and "messages" not in upd
    assert G._route_after_verify({**state, **upd}) == "__end__"
    # The same state without "answer now": corrected in place, by its id.
    state["user_finalized"] = False
    upd = G.verify_node(state)
    [message] = upd["messages"]
    assert message.id == "a1" and message.content == "Rp0,2 betrug 355 MPa [Quelle 1]."
    assert upd["verify_repairs"] == 1
    assert G._route_after_verify({**state, **upd}) == "__end__"
    # A correction already spent: marked, not corrected.
    upd = G.verify_node({**state, "verify_repairs": 1})
    assert "messages" not in upd


def test_the_route_after_an_answer_leads_through_the_check(monkeypatch):
    state = {"messages": [HumanMessage(content="?"), AIMessage(content="Antwort.")],
             "tier": C.TIER_MANUAL}
    assert G._route_after_agent(state) == "verify"
    monkeypatch.setattr(C, "VERIFY", False)
    assert G._route_after_agent(state) == "__end__"
    assert S("verify.prefill", "de") == "URTEIL: "


def test_the_corrector_reads_a_table_cell_with_its_row(monkeypatch):
    """Live, 2026-11-06: shown "400 MPa [Quelle 1]" alone, the corrector
    could not know it was the yield strength and struck the cell."""
    from backend.services import llm
    seen: list = []
    monkeypatch.setattr(llm, "chat_raw", lambda messages, **kw: (
        seen.append(messages) or {"content": "355 MPa [Quelle 1]"}))
    answer = "| Kennwert | Wert |\n|---|---|\n| Rp0,2 | 400 MPa [Quelle 1] |"
    [claim] = V.claims_of(answer, _reg())
    verdict = V.Verdict(no=1, sentence=claim.sentence, verdict=V.UNSUPPORTED,
                        source=claim.source, prose=claim.prose, excerpt=PAGE)
    out, edits = V.mend(answer, [verdict], "de", "small",
                        rewrite=V.rewrite_model("small", "de", 30), budget_s=5)
    assert out.endswith("| Rp0,2 | 355 MPa [Quelle 1] |")
    assert "Zelle einer Tabelle" in seen[0][1]["content"]
    assert "Rp0,2: 400 MPa [Quelle 1]" in seen[0][1]["content"]

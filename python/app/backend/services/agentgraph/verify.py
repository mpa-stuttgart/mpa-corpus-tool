"""An answer is checked against its pages (2026-10-13).

12.10.: "mach dich an die Arbeit, sodass wir den top State of the
Art Schwarm erarbeiten." The evidence behind this module: "Cited but Not
Verified" (arXiv 2605.06635, May 2026) measured frontier deep-research
reports whose links resolved in over 94 % of cases while the sentence in
front of the citation was carried by the page in only 39-77 % — and the
share fell with the number of tool calls the research had made, which is
exactly a swarm. "Reference hallucinations" (arXiv 2604.03173) measured that
a writer given a tool that checks the source cuts bad citations by one to
two orders of magnitude. Anthropic's harness notes (March 2026) add the
part that matters for how this is built: self-grading is lenient; only a
SEPARATE evaluator with a skeptical prompt moves the number.

So every sentence of the answer that cites a page is checked against that
page, by a model that is not the one that wrote the answer, after the
answer is written. The check is a graph node of its own (`graph.verify_node`,
after an agent round that ended in an answer): it reads the transcript's
final answer, finds every CLAIM — a sentence with a `[Quelle N]` in it, once
per cited number (`claims_of`); a sentence that cites page after page is
cut at its brackets and a table row at its cells, so each page is asked
about the part it is cited for — fetches the cited item's text out of the
store by its address (`item_text`, every reading, the way the evidence door
does for a click on a number) and asks the verifier model one question per
claim: does this page carry this sentence? On an Ollama model the answer is
PREFILLED (`verify.prefill`, the narrator's and the progress aside's trick)
so a small model cannot ramble; a vLLM service takes a prefilled turn as a
finished one and is asked plainly. The answer is one of three words and one
line of the page's own words that carry the claim.

**What a verdict is.** `supported`, `partial` (the page carries part of the
sentence, a value differs, a qualification is missing), `unsupported` (the
page says something else or nothing about it) — or `unchecked`, with the
reason: a citation without an address (a report-level citation, a chat from
before addresses), a figure (a crop is no text), no text in the store, the
model did not answer, the budget of the pass was spent before this claim's turn.
An unchecked claim is said to be unchecked; it is never counted as supported.

**A value is looked up before the model is asked** (2026-12-04). An
attribution model is weakest on numbers (AttrScore, Yue et al., Findings of
EMNLP 2023), and a value is what a test report is cited for. Every number of
the claim's prose, with its unit where one follows directly, is looked up in
the cited part's text (`missing_values`): decimal comma and point, thousands
separators, thin spaces, minus signs, tolerances and ranges written with a
dash, "bis" or "to" are normalised on both sides, and a place in the report
("S. 4", "Tabelle 3"), the cited file's own name and a designation the part
carries verbatim (1.4301, EN ISO 6892-1, S355J2) are not looked up as
numbers. A number the part does not carry settles the claim as unsupported
with the reason `value_missing`, without a model call, and the sentence is
corrected like any other. Where every number is found, the model is asked as
before: the lookup never makes a claim supported. A bracket shared with
other pages is left to the model (each page carries its part of the values),
and so is a figure, which has no text.

**What a verdict does.** Every claim's verdict goes on the stream as it
arrives (`verify`/`claim`), the pass closes with its counts (`verify`/`done`),
and the page marks the citation pills with them — the person reading an
answer sees which numbers were checked and what the check said. Where a claim
is unsupported and the turn still has a correction in its budget
(VERIFY_REPAIR_ROUNDS, one), that sentence is corrected where it stands
against the page the check read (`mend`, 2026-11-06; it was a whole new
answer from the lead until then, and the page showed no answer for two
minutes) — and the corrected sentences are checked once more, this time
without a correction: what the second pass finds is shown, not fixed. Never
after "answer now": the person asked for an answer, not for a better one.

**Which model.** MPA_VERIFY_MODEL, or the Stand's (MPA_STAND_MODEL, else the
narrator's; in the deployment the agent's own 27B model, see the Helm
values). Never a model outside the house: a claim and a page of
a confidential report go in. Empty and no Stand model: no check, no event.
The calls run as request class "swarm" — beside the person's own rounds, in
front of the batch — a few at a time (VERIFY_CONCURRENCY), each with its own
timeout, the whole pass with a budget (VERIFY_BUDGET_S) after which the rest
is unchecked: a check is worth seconds, not a research.

Nothing here decides whether the ANSWER is right. It decides whether the
pages say what the answer says they say — which is the one thing a reader
cannot see from the chat and the one thing a test report is cited for.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass
from typing import Callable, Iterator

from mpa_corpus.spelling import spell

from backend.data.usage import record as usage
from backend.i18n import DEFAULT as DEFAULT_LANG
from backend.services import evidence
from backend.services.agentgraph import config as C, research_prompts
from backend.services.agentgraph import sources
from backend.services.agentgraph.config import S
from backend.services.citations import CITE_RE, expand_body

_log = logging.getLogger(__name__)

#: The four verdicts.
SUPPORTED, PARTIAL, UNSUPPORTED, UNCHECKED = (
    "supported", "partial", "unsupported", "unchecked")
VERDICTS = (SUPPORTED, PARTIAL, UNSUPPORTED, UNCHECKED)

#: Why a claim stayed unchecked.
NO_ADDRESS, FIGURE, NO_TEXT, FAILED, BUDGET, TOO_MANY, UNKNOWN = (
    "no_address", "figure", "no_text", "failed", "budget", "too_many",
    "unknown")

#: The words the model may answer with, per verdict, both languages, folded.
_WORDS = {
    SUPPORTED: ("gestützt", "gestuetzt", "belegt", "supported", "ja", "yes"),
    PARTIAL: ("teilweise", "teils", "partial", "partly", "partially"),
    UNSUPPORTED: ("nicht gestützt", "nicht gestuetzt", "nicht belegt",
                  "unsupported", "nicht", "nein", "no", "not supported"),
}
#: The quote line the model writes under its verdict.
_QUOTE_LINE = re.compile(r"^\s*(?:beleg|quote|zitat|wortlaut)\s*:\s*(.*)$",
                         re.IGNORECASE | re.MULTILINE)
_TAGS = re.compile(r"</?think>", re.IGNORECASE)
#: A whole reasoning block, where a model wrote one before its verdict.
_THINK = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
#: The verdict line, wherever it stands in the answer.
_VERDICT_LINE = re.compile(r"^\s*(?:urteil|verdict)\s*:\s*(.*)$",
                           re.IGNORECASE | re.MULTILINE)
#: What of the page's own words a verdict keeps.
QUOTE_CHARS = 300
#: What of a claim the stream and the prompt carry.
SENTENCE_CHARS = 600
#: A sentence shorter than this around a number is a label, not a claim —
#: "Siehe [Quelle 3]." says nothing a page could carry; "Rm = 510 MPa."
#: does, and a test report's claims are terse.
MIN_CLAIM_CHARS = 12
#: The first call may have to load the model; the rest are quick.
FIRST_TIMEOUT_S = 90


@dataclass(frozen=True)
class Claim:
    """One sentence of the answer that cites one source."""
    no: int
    sentence: str
    #: What the page is asked about, as prose: the part of the sentence in
    #: front of the bracket that names `no` (since the bracket before it),
    #: brackets and markdown marks removed. A sentence with one bracket is
    #: its own part; a table row or a sentence that cites page after page
    #: is cut at its brackets, so a page is asked about what it is cited
    #: for and not about the other pages' cells (live, 2026-10-13: a
    #: comparison table's row cited three reports, and every page was
    #: judged against the whole row).
    prose: str
    #: How many OTHER numbers the same bracket names — a value the sentence
    #: gives for several pages at once, each carrying its part.
    shared: int = 0
    #: Whether the sentence carries more than this one bracket: the whole
    #: sentence is then shown as context, never as the claim.
    partial_of_sentence: bool = False
    #: The sentence exactly as it stands in the answer (a table cell without
    #: the row label it is read with): what a correction finds and replaces
    #: (`mend`, 2026-11-06). Empty where it is not the answer's own text.
    source: str = ""


@dataclass
class Verdict:
    """What the check said about one claim."""
    no: int
    sentence: str
    verdict: str
    quote: str = ""
    reason: str = ""
    file: str = ""
    place: str | None = None
    model: str = ""
    ms: int = 0
    #: The citation named the file and no place; the check found the part
    #: that carries the claim itself, and `place` is that part's
    #: (`evidence.locate_part`, 2026-10-15).
    located: bool = False
    #: The claim's sentence as the answer has it, and what the page was
    #: asked about (`Claim.source`, `Claim.prose`) — for a correction, never
    #: on the stream.
    source: str = ""
    prose: str = ""
    #: The page's text as the check showed it (`_excerpt`).
    excerpt: str = ""
    #: The claim's numbers the cited part does not carry, as the claim
    #: writes them: the claim was settled without the model
    #: (VALUE_MISSING, 2026-12-04).
    missing: tuple[str, ...] = ()

    def event(self, round_no: int) -> dict:
        return {"type": "phase", "node": "verify", "status": "claim",
                "round": round_no, **self.as_dict(), "model": self.model,
                "ms": self.ms}

    def as_dict(self) -> dict:
        out = {"no": self.no, "sentence": self.sentence,
               "verdict": self.verdict, "quote": self.quote,
               "reason": self.reason, "file": self.file,
               "place": self.place}
        if self.located:
            out["located"] = True
        if self.missing:
            out["missing"] = list(self.missing)
        return out


# -- the claims of an answer -----------------------------------------------------

#: A formula, in either spelling the page renders: `$$…$$`, `\[…\]`,
#: `\(…\)`, `$…$` (not a price: "5 $", "$5 und $10").
_MATH = re.compile(r"\$\$.+?\$\$|\\\[.+?\\\]|\\\(.+?\\\)"
                   r"|(?<![\d\\])\$(?=\S)[^$\n]+?(?<=\S)\$(?!\d)", re.DOTALL)
#: A display formula with the line breaks around it — unless the next line
#: is a block of its own (a list item, a heading, a table row, a blank line).
_DISPLAY = re.compile(
    r"[ \t]*\n?[ \t]*(\$\$.+?\$\$|\\\[.+?\\\])[ \t]*"
    r"(?:\n(?![ \t]*(?:[-•*+]\s|\d+[.)]\s|#{1,6}\s|\||\n)))?", re.DOTALL)


def _fold_display(text: str) -> str:
    """A display formula stands in the sentence it belongs to: "ergibt sich
    aus / $$R_m = 510$$ / [Quelle 1]." is one claim, not a stray "[Quelle
    1]." on a line of its own and a formula nobody checks."""
    return _DISPLAY.sub(lambda m: f" {' '.join(m.group(1).split())} ", text)


def _masked(text: str) -> tuple[str, list[str]]:
    """`text` with every formula replaced by a placeholder, and the
    formulas: a full stop or an underscore inside `$R_{p0.2}$` is neither a
    sentence end nor a markdown mark."""
    spans: list[str] = []

    def keep(m: re.Match) -> str:
        spans.append(m.group(0))
        return f"\x00{len(spans) - 1}\x00"

    return _MATH.sub(keep, text), spans


def _unmasked(text: str, spans: list[str]) -> str:
    return re.sub(r"\x00(\d+)\x00", lambda m: spans[int(m.group(1))], text)


def _paragraphs(text: str) -> list[str]:
    """The answer in blocks a sentence never crosses: paragraphs, list
    items, headings — every line break is one, since an answer is markdown
    and a line of it is a unit — and every CELL of a table row (a row that
    starts with a bar), since a comparison table puts one page per cell.
    A display formula is no block: it stays in its sentence."""
    return [block for block, _ in _blocks(text)]


def _blocks(text: str) -> list[tuple[str, str]]:
    """`_paragraphs`, each with the row label put in front of it ("Rm: "),
    or "" — so the sentence as the answer has it can be told apart from
    the one the page is asked about."""
    out: list[tuple[str, str]] = []
    for block in re.split(r"\n+", _fold_display(text or "")):
        block = block.strip()
        if not block:
            continue
        if not block.startswith("|"):
            out.append((block, ""))
            continue
        cells = [cell.strip() for cell in block.strip("|").split("|")]
        cells = [cell for cell in cells if cell]
        if not cells or all(_RULE.match(cell) for cell in cells):
            continue
        # The row's first cell is its label when it cites nothing ("Rm",
        # "Zugfestigkeit"): every other cell is read with it, so a page
        # is asked about "Zugfestigkeit: 510 MPa", not about a number.
        label = cells[0] if not CITE_RE.search(cells[0]) else ""
        for i, cell in enumerate(cells):
            if label and i == 0:
                continue
            out.append((f"{label}: {cell}", f"{label}: ") if label else (cell, ""))
    return out


#: A table's separator cell: "---", ":--:", "-".
_RULE = re.compile(r"^:?-+:?$")


def _parts(sentence: str) -> list[tuple[str, list[int], int]]:
    """The sentence cut at its brackets: for each bracket, the text since
    the bracket before it (what this bracket is cited for), the numbers it
    names, and how many brackets the sentence has."""
    out: list[tuple[str, list[int], int]] = []
    matches = list(CITE_RE.finditer(sentence))
    last = 0
    for match in matches:
        out.append((sentence[last:match.start()], expand_body(match.group(1)),
                    len(matches)))
        last = match.end()
    return out


#: A list marker, a heading mark or a table bar at the front of a block.
_LEAD = re.compile(r"^(?:[-•*]|\d+[.)]|#{1,6}|\|)\s*")


def _sentences(block: str) -> list[str]:
    """The sentences of one block of the answer, verbatim and in order:
    split where the evidence door splits a page (`evidence._BREAK`, never
    after an abbreviation) — but NOT merged where short, the way the door
    merges fragments of a page: "Rm = 510 MPa [Quelle 1]." is a claim of
    its own, and merged into its neighbour it would cite two pages for
    two values. A formula is never split ("$\\sigma = F/A. B = 2$")."""
    masked, spans = _masked(block)
    out: list[str] = []
    pending = ""
    for piece in evidence._BREAK.split(masked):
        pending = f"{pending} {piece}" if pending else piece
        if evidence._ends_with_abbrev(pending):
            continue
        out.append(pending.strip())
        pending = ""
    if pending.strip():
        out.append(pending.strip())
    return [_unmasked(s, spans) for s in out if s]


def _prose(sentence: str) -> str:
    """A sentence as prose: no list marker, no citation bracket, no markdown
    mark, no space left in front of its punctuation — and its formulas as
    they were written (the underscore of `$R_{p0,2}$` is no emphasis)."""
    masked, spans = _masked(_LEAD.sub("", sentence))
    text = evidence.clean_claim(masked)
    text = re.sub(r"\s+([.,;:!?])", r"\1", text).strip()
    # A part cut behind a bracket starts with the sentence's joint.
    return _unmasked(re.sub(r"^[,;:–—-]+\s*", "", text), spans)


def claims_of(text: str, reg: dict | None, limit: int | None = None
              ) -> list[Claim]:
    """Every (sentence, cited number) of `text` whose number the registry
    knows — once each, in the order they stand, at most `limit`
    (VERIFY_MAX_CLAIMS). A sentence that cites two numbers is two claims:
    each page is asked about the sentence on its own. A bracket the
    registry does not know names no page and is no claim."""
    info = (reg or {}).get("info") or {}
    limit = int(C.VERIFY_MAX_CLAIMS) if limit is None else int(limit)
    out: list[Claim] = []
    seen: set[tuple[str, int]] = set()
    for block, label in _blocks(text):
        for sentence in _sentences(block):
            if not CITE_RE.search(sentence):
                continue
            source = sentence[len(label):] if label and sentence.startswith(label) else sentence
            whole = _prose(sentence)
            if len(whole) < MIN_CLAIM_CHARS:
                continue
            shown = sentence if len(sentence) <= SENTENCE_CHARS else (
                sentence[:SENTENCE_CHARS - 1].rstrip() + "…")
            for part, nums, brackets in _parts(sentence):
                # What this bracket is cited for. A sentence with one
                # bracket is its own part; a part too short to be a claim
                # ("Siehe [Quelle 3]", "[Quelle 1] und [Quelle 2]") falls
                # back to the whole sentence.
                prose = _prose(part) if brackets > 1 else whole
                of_sentence = brackets > 1
                if len(prose) < MIN_CLAIM_CHARS:
                    prose, of_sentence = whole, False
                for no in nums:
                    if (prose, no) in seen or not (info.get(str(no)) or info.get(no)):
                        continue
                    seen.add((prose, no))
                    out.append(Claim(no=no, sentence=shown, prose=prose,
                                     shared=len(nums) - 1,
                                     partial_of_sentence=of_sentence,
                                     source=source))
    return out[:max(0, limit)] if limit else out


# -- the page a claim cites ----------------------------------------------------------

def _excerpt(text: str, prose: str, limit: int) -> str:
    """The page's text within `limit` characters: whole when it fits, else
    the window around the sentence that shares the most numbers and stems
    with the claim (`evidence.lexical_scores`) — the part of a long page
    the claim is most likely about."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    candidates = evidence.sentences(text)
    if not candidates:
        return text[:limit]
    scores = evidence.lexical_scores(prose, candidates)
    best = max(range(len(candidates)), key=lambda i: scores[i])
    at = text.find(candidates[best][:40])
    if at < 0:
        at = 0
    start = max(0, at - limit // 3)
    return text[start:start + limit]


def page_text(conn, info: dict) -> tuple[str | None, str]:
    """The text of the item a registry entry points at, or (None, why):
    by its address and every reading of it, the way the evidence door
    reads it for a click on a number."""
    if info.get("figure"):
        return None, FIGURE
    item_type, item_id = info.get("item_type"), info.get("item_id")
    if not item_type or item_id is None:
        return None, NO_ADDRESS
    try:
        readings = evidence._readings(conn, str(item_type), int(item_id))
    except Exception:   # noqa: BLE001 -- a store that does not answer is "no text"
        _log.warning("verify: the text of %s %s could not be read", item_type,
                     item_id, exc_info=True)
        return None, NO_TEXT
    text = "\n".join(r for r in readings if r).strip()
    return (text, "") if text else (None, NO_TEXT)


Fetch = Callable[[dict], tuple[str | None, str]]
#: A citation without a place, and the claim: the entry of the part that
#: carries it, or None.
Relocate = Callable[[dict, str], dict | None]


def _placeless(entry: dict) -> bool:
    """A citation of a whole file: it has the file's id, no item and no
    place. One with a place and no item is a find the check cannot open,
    not a report to look through."""
    return (entry.get("file_id") is not None and not entry.get("item_type")
            and not entry.get(sources.PLACE) and not entry.get("figure"))


def relocated(conn, entry: dict, prose: str, lang: str) -> dict | None:
    """The entry of the part of a cited file that carries `prose`, with its
    place in words; None where no part does."""
    from mpa_corpus import content

    from backend.services import evidence

    part = evidence.locate_part(conn, int(entry["file_id"]), prose)
    if part is None:
        return None
    where = content.render_locator(part["item_type"], part["locator"], lang)
    return {**entry, **part, sources.PLACE: where or entry.get(sources.PLACE)}


def _default_relocate(lang: str) -> Relocate:
    """A relocate over one connection, opened on first use and closed by
    the caller (`relocate.close`)."""
    from backend.data import connect

    holder: dict = {}

    def relocate(entry: dict, prose: str) -> dict | None:
        if "conn" not in holder:
            holder["conn"] = connect()
        try:
            return relocated(holder["conn"], entry, prose, lang)
        except Exception:   # noqa: BLE001 -- not found is what it is then
            _log.warning("verify: no part located in file %s",
                         entry.get("file_id"), exc_info=True)
            return None

    def close() -> None:
        conn = holder.pop("conn", None)
        if conn is not None:
            conn.close()

    relocate.close = close   # type: ignore[attr-defined]
    return relocate


def _default_fetch() -> Fetch:
    """A fetch over one connection, opened on first use and closed by the
    caller (`fetch.close`)."""
    from backend.data import connect

    holder: dict = {}

    def fetch(info: dict) -> tuple[str | None, str]:
        if "conn" not in holder:
            holder["conn"] = connect()
        return page_text(holder["conn"], info)

    def close() -> None:
        conn = holder.pop("conn", None)
        if conn is not None:
            conn.close()

    fetch.close = close   # type: ignore[attr-defined]
    return fetch


# -- the values of a claim (2026-12-04) ------------------------------------------------
#
# A model that judges attribution is weakest on numbers (AttrScore, Yue et
# al., Findings of EMNLP 2023), and a value is what a test report is cited
# for. So before the model is asked, every number of the claim is looked up
# in the cited part's text, deterministically: a number the part does not
# carry settles the claim as unsupported, with the reason VALUE_MISSING and
# without a model call. Where every number is found, the model is asked as
# before: the lookup only ever takes a verdict away, it never gives one.

#: Why a claim is unsupported without the model: one of its numbers is not
#: in the cited part.
VALUE_MISSING = "value_missing"

#: A unit directly behind a number, and the one spelling it is compared in.
#: Longer spellings first; matched without regard to case.
_UNIT_SPELLINGS: tuple[tuple[str, str], ...] = (
    ("n/mm²", "MPa"), ("n/mm2", "MPa"), ("mpa", "MPa"), ("gpa", "GPa"),
    ("kpa", "kPa"), ("j/cm²", "J/cm²"), ("j/cm2", "J/cm²"), ("kn", "kN"),
    ("kj", "kJ"), ("j", "J"), ("n", "N"),
    ("grad celsius", "°C"), ("° c", "°C"), ("°c", "°C"), ("°", "°"),
    ("prozent", "%"), ("percent", "%"), ("%", "%"), ("‰", "‰"),
    ("mm²", "mm²"), ("mm2", "mm²"), ("mm", "mm"), ("cm", "cm"), ("m²", "m²"),
    ("µm", "µm"), ("μm", "µm"), ("m", "m"),
    ("hv", "HV"), ("hbw", "HB"), ("hb", "HB"), ("hrc", "HRC"), ("hrb", "HRB"),
    ("stunden", "h"), ("hours", "h"), ("h", "h"), ("minuten", "min"),
    ("minutes", "min"), ("min", "min"), ("sekunden", "s"), ("seconds", "s"),
    ("ms", "ms"), ("s", "s"), ("khz", "kHz"), ("mhz", "MHz"), ("hz", "Hz"),
    ("kg", "kg"), ("mg", "mg"), ("g", "g"), ("mbar", "mbar"), ("bar", "bar"),
    ("ppm", "ppm"), ("kw", "kW"), ("kv", "kV"), ("k", "K"),
)
_UNIT_OF = dict(_UNIT_SPELLINGS)
#: A unit, with at most one space in front of it, and not the start of a
#: longer word ("m" of "mal", "h" of "hoch").
_UNIT = re.compile(
    r"[ ]?(" + "|".join(re.escape(s) for s, _ in sorted(
        _UNIT_SPELLINGS, key=lambda u: -len(u[0]))) + r")(?![^\W\d_])",
    re.IGNORECASE)
#: A number as it is written: digits, groups behind a point, a comma or an
#: apostrophe.
_NUMBER = re.compile(r"[0-9]+(?:[.,'’][0-9]+)*")
#: What joins two numbers into one value with one unit: a range ("10-20",
#: "10 bis 20", "10 to 20"), a tolerance ("510 ± 5"), a dimension ("10 × 20").
_JOINT = re.compile(r"\s*(?:-|bis|to|±|\+/-|x|×)\s*$", re.IGNORECASE)
#: The dashes and minus signs, all one character for the comparison; the
#: spaces of typesetting, all one space.
_DASHES = str.maketrans({c: "-" for c in "‐‑‒–—−﹣－"})
_SPACES = re.compile(r"[    ]")
#: A place in the report — a page, a table, a figure, a section — names no
#: value the cited part has to carry.
_PLACE = re.compile(
    r"(?<!\w)(?:S\.|Seiten?|Tab\.|Tabellen?|Abb\.|Abbildung(?:en)?|Bild(?:er)?"
    r"|Kap\.|Kapitel|Abschn\.|Abschnitt|Anlage|Anhang|p\.|pp\.|pages?|tables?"
    r"|fig\.|figures?|sections?|chapters?|annex|appendix)"
    r"\s*[0-9]+(?:[.,][0-9]+)*(?:\s*(?:-|bis|to|und|and|,)\s*[0-9]+(?:[.,][0-9]+)*)*",
    re.IGNORECASE)
#: The word in front of a standard's number ("EN ISO 6892-1", "SEP 1940").
_STANDARD_WORDS = frozenset({
    "din", "en", "iso", "iec", "astm", "sep", "vdi", "dvs", "asme", "api",
    "bs", "nf", "jis", "gb", "pren", "önorm", "sn", "ts", "kta", "aws",
    "sae", "uns", "w.-nr.", "w.nr.", "wnr.", "werkstoffnummer", "ad"})
_MATERIAL_NO = re.compile(r"^[0-9]\.[0-9]{4}$")
_DATE = re.compile(r"^[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{2,4}$")
#: A formula's markup, which carries no value of its own.
_TEX = re.compile(r"\\[A-Za-z]+|\\[,;:! ]|[{}$^_]")


@dataclass(frozen=True)
class _Value:
    """One number of a claim: what it may read as, its unit, its sign."""
    text: str
    readings: frozenset
    unit: str | None
    negative: bool = False


def _plain(text: str) -> str:
    """The text the numbers are read from: one kind of dash, one kind of
    space, no formula markup, thousands typeset with a thin space or an
    apostrophe joined, in the one spelling (a µm in the answer is the μm
    of the page, `mpa_corpus.spelling`)."""
    text = _SPACES.sub(" ", _TEX.sub(" ", spell(text).translate(_DASHES)))
    return re.sub(r"(?<=[0-9])['’](?=[0-9]{3}(?![0-9]))", "", text)


def _readings(token: str) -> set:
    """What a written number may mean, as decimals: "0,2" and "0.2" are
    the same; "1.234,5" and "1,234.5" too; "1.000" is one or a thousand.
    Empty for a token that is no single number ("12.03.2019")."""
    from decimal import Decimal, InvalidOperation

    t = token.replace("'", "").replace("’", "")
    try:
        if "." in t and "," in t:
            point = "." if t.rfind(".") > t.rfind(",") else ","
            group = "," if point == "." else "."
            if t.count(point) > 1:
                return set()
            return {Decimal(t.replace(group, "").replace(point, "."))}
        sep = "." if "." in t else "," if "," in t else None
        if sep is None:
            return {Decimal(t)}
        head, *groups = t.split(sep)
        if len(groups) > 1:
            return ({Decimal(head + "".join(groups))}
                    if all(len(g) == 3 for g in groups) else set())
        tail = groups[0]
        out = {Decimal(f"{head}.{tail}")}
        if len(tail) == 3 and len(head) <= 3 and head.lstrip("0"):
            out.add(Decimal(head + tail))
        return out
    except InvalidOperation:
        return set()


def _scan(text: str) -> list[tuple[str, set, str | None, int, int]]:
    """Every number of `text` with its readings, its unit and where it
    stands; a number in a range, a tolerance or a dimension takes the unit
    of the number it is joined to."""
    found: list[list] = []
    for match in _NUMBER.finditer(text):
        token = match.group(0)
        readings = _readings(token)
        if not readings:
            # Groups that are no single number: each group a number.
            at = match.start()
            for part in re.split(r"[.,'’]", token):
                if part:
                    found.append([part, _readings(part), None, at, at + len(part)])
                at += len(part) + 1
            continue
        unit = None
        tail = _UNIT.match(text, match.end())
        if tail:
            spelled = tail.group(1).casefold()
            unit = _UNIT_OF.get(spelled)
        found.append([token, readings, unit, match.start(),
                      tail.end() if tail else match.end()])
    for i in range(len(found) - 2, -1, -1):
        if found[i][2] is None and found[i + 1][2] is not None \
                and _JOINT.match(text[found[i][4]:found[i + 1][3]]):
            found[i][2] = found[i + 1][2]
    return [tuple(f) for f in found]


def _signed(text: str, start: int, *, strict: bool) -> bool:
    """Whether the number at `start` carries a minus. Strict (a claim): a
    dash right in front that does not close a range. Lenient (a page): any
    dash in front, with or without a space."""
    head = text[max(0, start - 3):start]
    if strict:
        return head.endswith("-") and not re.search(r"[0-9]\s*-$", text[:start]) \
            and not re.search(r"\w-$", head)
    return bool(re.search(r"-\s?$", head))


def _page_values(text: str) -> dict:
    """The page's numbers: each reading, signed where a dash stands in front
    and unsigned, with the units it stands with (None = none)."""
    plain = _plain(text)
    index: dict = {}
    for token, readings, unit, start, _end in _scan(plain):
        signed = _signed(plain, start, strict=False)
        for reading in readings:
            index.setdefault(reading, set()).add(unit)
            if signed:
                index.setdefault(-reading, set()).add(unit)
    # A thousand typeset with a plain space ("2 300"), read as one number
    # beside its groups.
    for match in re.finditer(r"(?<![0-9.,])[0-9]{1,3}(?: [0-9]{3})+(?![0-9]|[.,][0-9])",
                             plain):
        for reading in _readings(match.group(0).replace(" ", "")):
            index.setdefault(reading, set()).add(None)
    return index


def _folded(text: str) -> str:
    return " ".join(_plain(text).casefold().split())


def _designations(prose: str) -> list[str]:
    """The tokens of a claim that name a thing rather than a value: a
    material number (1.4301), a standard's number (EN ISO 6892-1), a date,
    anything that mixes letters and digits (S355J2, X5CrNi18-10, Rp0,2)."""
    out: list[str] = []
    words = _plain(prose).split()
    for i, word in enumerate(words):
        token = word.strip("()[]„“\"'«».,;:!?")
        if not any(ch.isdigit() for ch in token):
            continue
        before = words[i - 1].strip("(„\"'").casefold() if i else ""
        if (_MATERIAL_NO.match(token) or _DATE.match(token)
                or before in _STANDARD_WORDS
                or any(ch.isalpha() for ch in token)):
            out.append(token)
    return out


def _claim_values(prose: str, text: str, file: str = "") -> list[_Value]:
    """The numbers of a claim that its cited part has to carry: every
    number of its prose except those of a place in the report, those of a
    designation the part carries verbatim (compared as a string, not as a
    number), and those of the cited file's own name."""
    plain = _plain(prose)
    page = _folded(text)

    def blank(match: re.Match) -> str:
        return " " * len(match.group(0))

    masked = _PLACE.sub(blank, plain)
    for token in _designations(prose):
        if re.search(r"(?<!\w)" + re.escape(_folded(token)) + r"(?!\w)", page):
            masked = re.sub(r"(?<![\w.,])" + re.escape(token) + r"(?!\w)",
                            blank, masked)
    # The cited report's own name ("752329.pdf", "Bericht 752329") is the
    # citation, not a value of the part.
    stem = (file or "").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if len(stem) >= 4:
        masked = re.sub(r"(?<![\w.,])" + re.escape(stem) + r"(?:\.\w+)?(?!\w)",
                        blank, masked)
    out: list[_Value] = []
    for token, readings, unit, start, _end in _scan(masked):
        out.append(_Value(token, frozenset(readings), unit,
                          _signed(masked, start, strict=True)))
    return out


def missing_values(prose: str, text: str, file: str = "") -> list[str]:
    """The numbers of `prose` that `text` does not carry, as the claim
    writes them (with their unit) — empty when every one is found or the
    claim has none. A number is found where the text has one of its
    readings with the same unit or with none written beside it (a table
    puts its unit in the head); a negative number needs a minus in front."""
    if not text:
        return []
    index = _page_values(text)
    missing: list[str] = []
    for value in _claim_values(prose, text, file):
        wanted = {-r for r in value.readings} if value.negative else set(value.readings)
        units = set().union(*(index.get(r, set()) for r in wanted)) if wanted else set()
        found = bool(units) and (value.unit is None or value.unit in units
                                 or None in units)
        if not found:
            shown = ("-" if value.negative else "") + value.text
            shown = f"{shown} {value.unit}" if value.unit else shown
            if shown not in missing:
                missing.append(shown)
    return missing


def _own_part(claim: Claim) -> bool:
    """Whether the claim's prose is what this citation alone is cited for:
    not a bracket shared with other pages (each carries its part of the
    values), not a sentence of several brackets read whole because its own
    part was too short."""
    if claim.shared:
        return False
    return claim.partial_of_sentence or len(CITE_RE.findall(claim.sentence)) <= 1


# -- the model's verdict ---------------------------------------------------------------

def parse(answer: str, lang: str = DEFAULT_LANG) -> tuple[str, str]:
    """The model's answer into (verdict, quote). The verdict is the first
    of the three words after the prefill — "nicht gestützt" before
    "gestützt", so the negation is not read as the affirmation — and
    anything else is unchecked (the model did not say). The quote is the
    BELEG line, capped."""
    text = _TAGS.sub("", _THINK.sub("", answer or "")).strip()
    head = S("verify.prefill", lang).strip()
    if text.upper().startswith(head.upper()):
        text = text[len(head):]
    line = _VERDICT_LINE.search(text)
    # The verdict line where it stands; without one, the first line that
    # is not the quote (a model now and then writes "BELEG: …" first and
    # the verdict under it, or a blank line before the verdict).
    candidates = [line.group(1)] if line else [
        l for l in text.split("\n") if l.strip() and not _QUOTE_LINE.match(l)][:1]
    first = (candidates[0] if candidates else "").strip().strip('"').strip("'").casefold()
    verdict = UNCHECKED
    for candidate in (UNSUPPORTED, PARTIAL, SUPPORTED):
        if any(first.startswith(w) for w in _WORDS[candidate]):
            verdict = candidate
            break
    quote = ""
    hit = _QUOTE_LINE.search(text)
    if hit:
        quote = " ".join(hit.group(1).split()).strip('"').strip("„“").strip()
        if quote.casefold() in ("keiner", "keine", "none", "-", "—"):
            quote = ""
        if len(quote) > QUOTE_CHARS:
            quote = quote[:QUOTE_CHARS - 1].rstrip() + "…"
    return verdict, quote


Ask = Callable[[Claim, str, str, str | None], tuple[str, str]]


def ask_model(model: str, lang: str, timeout: float,
              group: int | None = None) -> Ask:
    """The one question per claim, on `model`: returns (verdict, quote).
    Raises when the model does not answer — the caller marks the claim
    unchecked.

    The answer is PREFILLED only on an Ollama model: a vLLM service takes
    the prefilled assistant turn as a finished one and now and then goes
    on with the second line alone — "BELEG: …" without a verdict (live,
    2026-10-13, 13 of 24 claims). Asked plainly, Qwen 3.8 writes both
    lines; `parse` reads the verdict line wherever it stands."""
    from backend.services import llm

    prefill = not llm.compat_service(model)

    def ask(claim: Claim, excerpt: str, file: str, place: str | None) -> tuple[str, str]:
        where = f"{file}, {place}" if place else file
        # The rule for a shared bracket stands right under the claim, in
        # front of the page: behind a long page a small model forgets it
        # (live, 2026-10-13: four pages that carried their own range were
        # judged unsupported with that range in the quote).
        shown = claim.prose
        if claim.shared:
            shown += "\n\n" + S("verify.user_shared", lang, n=claim.shared)
        user = S("verify.user", lang, claim=shown, where=where, text=excerpt)
        if claim.partial_of_sentence:
            # The whole sentence for context: the other brackets belong
            # to other pages, and this page is asked about its part.
            user = S("verify.user_context", lang, sentence=claim.sentence) + "\n\n" + user
        messages = [{"role": "system", "content": research_prompts.text(
                        "verify.system", lang, group)},
                    {"role": "user", "content": user}]
        if prefill:
            messages.append({"role": "assistant", "content": S("verify.prefill", lang)})
        with llm.request_class("swarm"), usage.spending(usage.VERIFY, group):
            message = llm.chat_raw(messages, model=model,
                                   max_tokens=int(C.VERIFY_NUM_PREDICT), think=False,
                                   timeout=int(timeout), lang=lang)
        return parse(str(message.get("content") or ""), lang)

    return ask


def verify_model() -> str | None:
    """The model the check runs on, or None when it is off: none named and
    no Stand model, or one named outside the house."""
    from backend.services.agentgraph import stand
    from backend.services.llm import is_external

    model = (C.VERIFY_MODEL or "").strip()
    if not model:
        return stand.stand_model()
    if is_external(model):
        _log.warning("the verifier model %s is a model outside the house — the"
                     " answer is not checked", model)
        return None
    return model


# -- the pass --------------------------------------------------------------------------

def run(claims: list[Claim], reg: dict, lang: str, model: str, *,
        ask: Ask | None = None, fetch: Fetch | None = None,
        relocate: Relocate | None = None,
        budget_s: float | None = None, concurrency: int | None = None,
        first_call: bool = True,
        interrupted: Callable[[], bool] | None = None,
        group: int | None = None) -> Iterator[Verdict]:
    """Check every claim: yields a verdict per claim as it is settled, on the
    CALLER's thread (the stream writer belongs to it). The texts are fetched
    first, one after the other on this thread (a local store, fast); the
    questions go out `concurrency` at a time; a claim whose answer is not in
    by `budget_s` is unchecked (BUDGET), as is every claim after an
    `interrupted()` — a stream that was left is not worth a verdict.

    `ask` and `fetch` are the two doors, injectable for a test: the model
    and the store."""
    info = (reg or {}).get("info") or {}
    budget = float(C.VERIFY_BUDGET_S) if budget_s is None else float(budget_s)
    workers = max(1, int(C.VERIFY_CONCURRENCY) if concurrency is None else int(concurrency))
    own_fetch = fetch is None
    fetch = fetch or _default_fetch()
    timeout = float(C.VERIFY_TIMEOUT_S)
    ask = ask or ask_model(model, lang, max(timeout, FIRST_TIMEOUT_S)
                           if first_call else timeout, group)
    deadline = time.monotonic() + budget
    interrupted = interrupted or (lambda: False)
    limit = max(400, int(C.VERIFY_PAGE_CHARS))

    own_relocate = relocate is None
    relocate = relocate or _default_relocate(lang)

    try:
        prepared = _prepare(claims, info, fetch, relocate)
    finally:
        for door, own in ((fetch, own_fetch), (relocate, own_relocate)):
            close = getattr(door, "close", None) if own else None
            if close is not None:
                close()

    def question(claim: Claim, entry: dict, text: str) -> Verdict:
        return _question(ask, model, limit, claim, entry, text)

    def checked(claim: Claim, entry: dict, text: str) -> Verdict | None:
        return value_check(claim, entry, text, model, limit)

    yield from _ask_all(prepared, question, model, workers, deadline,
                        interrupted, checked)


def _prepare(claims: list[Claim], info: dict, fetch: Fetch,
             relocate: Relocate) -> list[tuple[Claim, dict, str | None, str]]:
    """What each claim is checked against, or why it is not. A citation of a
    whole file is checked on the part that carries the claim, where one
    does (2026-10-15)."""
    prepared: list[tuple[Claim, dict, str | None, str]] = []
    for claim in claims:
        entry = info.get(str(claim.no)) or info.get(claim.no) or {}
        if _placeless(entry):
            part = relocate(entry, claim.prose)
            if part is not None:
                entry = {**part, "located": True}
        text, why = fetch(entry)
        prepared.append((claim, entry, text, why))
    return prepared


def _settled(claim: Claim, entry: dict, model: str, verdict: str,
             quote: str = "", reason: str = "", ms: int = 0,
             excerpt: str = "", missing: tuple[str, ...] = ()) -> Verdict:
    """The verdict on one claim, with what it was checked against."""
    return Verdict(no=claim.no, sentence=claim.sentence, verdict=verdict,
                   quote=quote, reason=reason,
                   file=str(entry.get("file") or ""),
                   place=entry.get(sources.PLACE), model=model, ms=ms,
                   located=bool(entry.get("located")),
                   source=claim.source, prose=claim.prose, excerpt=excerpt,
                   missing=missing)


def value_check(claim: Claim, entry: dict, text: str, model: str,
                limit: int) -> Verdict | None:
    """The claim settled as unsupported without the model, where one of its
    numbers is not in the cited part's text (VALUE_MISSING); None where the
    model is to be asked — every number found, none to look for, or a
    claim whose prose is not this citation's alone (`_own_part`)."""
    if not _own_part(claim):
        return None
    missing = missing_values(claim.prose, text, str(entry.get("file") or ""))
    if not missing:
        return None
    return _settled(claim, entry, model, UNSUPPORTED, reason=VALUE_MISSING,
                    excerpt=_excerpt(text, claim.prose, limit),
                    missing=tuple(missing))


def _question(ask: Ask, model: str, limit: int, claim: Claim, entry: dict,
              text: str) -> Verdict:
    """Ask the model about one claim against the excerpt of its page."""
    started = time.monotonic()
    excerpt = _excerpt(text, claim.prose, limit)
    verdict, quote = ask(claim, excerpt, str(entry.get("file") or ""),
                         entry.get(sources.PLACE))
    ms = int((time.monotonic() - started) * 1000)
    if verdict == UNCHECKED:
        return _settled(claim, entry, model, UNCHECKED, reason=UNKNOWN, ms=ms)
    return _settled(claim, entry, model, verdict, quote=quote, ms=ms,
                    excerpt=excerpt)


def _ask_all(prepared: list, question: Callable, model: str, workers: int,
             deadline: float, interrupted: Callable[[], bool],
             checked: Callable | None = None) -> Iterator[Verdict]:
    """The questions, `workers` at a time, each verdict yielded as it is in;
    whatever is still out at the deadline or when the stream left is
    unchecked. A claim `checked` settles (a number not in its part) is
    yielded at once and never goes to the model."""
    pending: dict = {}
    # Not a `with`: the pool's exit would wait for a question still out at
    # the model, and an over-budget pass has to return NOW — the question
    # runs out on its thread and its answer is dropped.
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="verify")
    try:
        for claim, entry, text, why in prepared:
            if text is None:
                yield _settled(claim, entry, model, UNCHECKED, reason=why)
                continue
            settled = checked(claim, entry, text) if checked else None
            if settled is not None:
                yield settled
                continue
            if interrupted():
                yield _settled(claim, entry, model, UNCHECKED, reason=BUDGET)
                continue
            fut = pool.submit(usage.carried(question), claim, entry, text)
            pending[fut] = (claim, entry)
        while pending:
            left = deadline - time.monotonic()
            if left <= 0 or interrupted():
                break
            done, _ = wait(list(pending), timeout=min(0.25, left),
                           return_when=FIRST_COMPLETED)
            for fut in done:
                claim, entry = pending.pop(fut)
                try:
                    yield fut.result()
                except Exception:   # noqa: BLE001 -- the model did not answer this one
                    _log.warning("verify: no verdict for [Quelle %d]", claim.no,
                                 exc_info=True)
                    yield _settled(claim, entry, model, UNCHECKED,
                                   reason=FAILED)
        # Over the budget, or the stream left: the rest is unchecked.
        for fut, (claim, entry) in list(pending.items()):
            fut.cancel()
            yield _settled(claim, entry, model, UNCHECKED, reason=BUDGET)
        pending.clear()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def counts(verdicts: list[Verdict] | list[dict]) -> dict:
    """How many of each verdict."""
    out = {v: 0 for v in VERDICTS}
    for verdict in verdicts:
        word = verdict.verdict if isinstance(verdict, Verdict) else verdict.get("verdict")
        if word in out:
            out[word] += 1
    return out


def by_value(verdicts: list[Verdict] | list[dict]) -> int:
    """How many claims the value check settled without the model."""
    return sum(1 for v in verdicts
               if (v.reason if isinstance(v, Verdict) else v.get("reason"))
               == VALUE_MISSING)


# -- the correction (2026-11-06) ------------------------------------------------------
#
# An unsupported claim sent the lead back for a whole new answer: the answer
# on the page was withdrawn, the lead reasoned and read pages again, and the
# person looked at nothing for two minutes to have one sentence fixed
# (2026-11-06: "this is extremely annoying"). Now the sentence is
# corrected where it stands. The check already holds what it takes — the
# sentence as the answer has it, the page's text, what the page says instead
# — so one short call per sentence rewrites it to what the page carries, or
# strikes it; the rest of the answer stays as it was, word for word. What a
# corrector may write is narrow (`corrected`): one line, no number the
# sentence did not cite, at least one that it did. Anything else, or no
# answer in time, leaves the sentence as it was, marked unsupported.

#: What the corrector answers for a sentence no part of which the page carries.
_STRIKE = ("streichen", "delete", "strike")


@dataclass(frozen=True)
class Edit:
    """One sentence of the answer and what replaced it ("" = struck)."""
    before: str
    after: str

    def as_dict(self) -> dict:
        return {"before": self.before, "after": self.after}


#: The sentence as the answer has it and its unsupported verdicts → what the
#: corrector wrote.
Rewrite = Callable[[str, list[Verdict]], str]


def to_mend(verdicts: list[Verdict]) -> list[Verdict]:
    """The claims a correction is for: unsupported, with the page's text
    the check read and the sentence as the answer has it."""
    return [v for v in verdicts
            if v.verdict == UNSUPPORTED and v.source and v.excerpt]


def rewrite_model(model: str, lang: str, timeout: float,
                  group: int | None = None) -> Rewrite:
    """The corrector on `model` (the check's: in the house, and warm)."""
    from backend.services import llm

    def rewrite(sentence: str, verdicts: list[Verdict]) -> str:
        pages = "\n\n".join(
            S("verify.mend_page", lang, no=v.no,
              where=f"{v.file}, {v.place}" if v.place else (v.file or "?"),
              says=_said(v, lang), text=v.excerpt)
            for v in verdicts)
        user = S("verify.mend_user", lang, sentence=sentence, pages=pages)
        # A table cell is read with its row label ("Rp0,2: 400 MPa"): the
        # corrector is told so, or it sees "400 MPa" and cannot know what of.
        read_as = verdicts[0].sentence
        if read_as != sentence and read_as.endswith(sentence):
            user = S("verify.mend_cell", lang, read_as=read_as) + "\n\n" + user
        messages = [{"role": "system", "content": research_prompts.text(
                        "verify.mend", lang, group)},
                    {"role": "user", "content": user}]
        with llm.request_class("swarm"), usage.spending(usage.MEND, group):
            message = llm.chat_raw(messages, model=model,
                                   max_tokens=200 + len(sentence) // 2, think=False,
                                   timeout=int(timeout), lang=lang)
        return str(message.get("content") or "")

    return rewrite


def _said(verdict: Verdict, lang: str) -> str:
    """What the check found, for the corrector: the numbers the page does
    not carry, the page's own words, or that it said nothing."""
    if verdict.missing:
        return S("verify.mend_value", lang, values=", ".join(verdict.missing))
    return verdict.quote or S("verify.mend_silent", lang)


def _cited(text: str) -> set[int]:
    return {n for m in CITE_RE.finditer(text) for n in expand_body(m.group(1))}


def corrected(sentence: str, raw: str) -> str | None:
    """What the corrector wrote, as the sentence that replaces `sentence`:
    "" to strike it, None where it cannot stand — several lines, a table
    bar, no citation left, a number the sentence did not cite, or nothing."""
    text = _TAGS.sub("", _THINK.sub("", raw or "")).strip().strip("`").strip()
    text = re.sub(r"^(?:satz|sentence|korrigiert|corrected)\s*:\s*", "", text,
                  flags=re.IGNORECASE).strip()
    if len(text) >= 2 and text[0] in "\"„“'" and text[-1] in "\"“”'":
        text = text[1:-1].strip()
    if not text:
        return None
    if text.casefold().strip(" .:[]") in _STRIKE:
        return ""
    if "\n" in text or "|" in text or len(text) > 3 * len(sentence) + 200:
        return None
    cited, had = _cited(text), _cited(sentence)
    if not cited or not cited <= had:
        return None
    # A list item, a heading: the corrector writes the sentence, the answer
    # keeps its mark.
    lead = _LEAD.match(sentence)
    if lead and not _LEAD.match(text):
        text = lead.group(0) + text
    return text


def _applied(answer: str, edit: Edit) -> str | None:
    """`answer` with `edit` made, or None where the sentence is not in it. A
    struck sentence takes its line with it when nothing else stood on it."""
    at = answer.find(edit.before)
    if at < 0:
        return None
    head, tail = answer[:at], answer[at + len(edit.before):]
    if edit.after:
        return head + edit.after + tail
    start = head.rfind("\n") + 1
    end = tail.find("\n")
    end = len(tail) if end < 0 else end
    if not _LEAD.sub("", head[start:]).strip() and not tail[:end].strip():
        return (head[:start] + tail[end + 1:]).rstrip() if end < len(tail) \
            else head[:start].rstrip()
    head, tail = head.rstrip(" "), tail.lstrip(" ")
    joint = " " if head and tail and not head.endswith("\n") \
        and not tail.startswith(("\n", ".", ",", ";", ":")) else ""
    return head + joint + tail


def mend(answer: str, verdicts: list[Verdict], lang: str, model: str, *,
         rewrite: Rewrite | None = None, budget_s: float | None = None,
         concurrency: int | None = None,
         interrupted: Callable[[], bool] | None = None,
         group: int | None = None) -> tuple[str, list[Edit]]:
    """Correct every unsupported sentence of `answer` where it stands: one
    call per sentence, a few at a time, within `budget_s`. Returns the
    answer and the edits made; a sentence whose correction failed, came too
    late or could not stand is left as it was."""
    targets: dict[str, list[Verdict]] = {}
    for verdict in to_mend(verdicts):
        if verdict.source in answer:
            targets.setdefault(verdict.source, []).append(verdict)
    if not targets:
        return answer, []
    budget = float(C.VERIFY_MEND_BUDGET_S) if budget_s is None else float(budget_s)
    workers = max(1, int(C.VERIFY_CONCURRENCY) if concurrency is None else int(concurrency))
    rewrite = rewrite or rewrite_model(model, lang, max(float(C.VERIFY_TIMEOUT_S), 30.0), group)
    interrupted = interrupted or (lambda: False)
    deadline = time.monotonic() + budget
    found = _rewrite_all(targets, rewrite, workers, deadline, interrupted)
    edits: list[Edit] = []
    for sentence in targets:
        if sentence not in found:
            continue
        edit = Edit(sentence, found[sentence])
        made = _applied(answer, edit)
        if made is not None:
            answer = made
            edits.append(edit)
    return answer, edits


def _rewrite_all(targets: dict[str, list[Verdict]], rewrite: Rewrite,
                 workers: int, deadline: float,
                 interrupted: Callable[[], bool]) -> dict[str, str]:
    """The corrections that can stand, by sentence, as many as came in by
    the deadline."""
    found: dict[str, str] = {}
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mend")
    try:
        pending = {pool.submit(usage.carried(rewrite), sentence, said): sentence
                   for sentence, said in targets.items()}
        while pending:
            left = deadline - time.monotonic()
            if left <= 0 or interrupted():
                break
            done, _ = wait(list(pending), timeout=min(0.25, left),
                           return_when=FIRST_COMPLETED)
            for fut in done:
                sentence = pending.pop(fut)
                try:
                    after = corrected(sentence, fut.result())
                except Exception:   # noqa: BLE001 -- this sentence stays as it was
                    _log.warning("verify: no correction for %r", sentence[:80],
                                 exc_info=True)
                    continue
                if after is None:
                    _log.info("verify: a correction that cannot stand for %r",
                              sentence[:80])
                elif after != sentence:
                    found[sentence] = after
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return found


def merged(verdicts: list[Verdict], edits: list[Edit],
           rechecked: list[Verdict]) -> list[Verdict]:
    """The verdicts after a correction: each corrected sentence's verdicts
    replaced, where they stood, by those of its correction; a struck
    sentence's dropped."""
    replaced = {edit.before: edit.after for edit in edits}
    again: dict[str, list[Verdict]] = {}
    for verdict in rechecked:
        again.setdefault(verdict.source, []).append(verdict)
    out: list[Verdict] = []
    seen: set[str] = set()
    for verdict in verdicts:
        if verdict.source not in replaced:
            out.append(verdict)
            continue
        if verdict.source not in seen:
            seen.add(verdict.source)
            out.extend(again.get(replaced[verdict.source], []))
    return out


#: The verdict events of one pass, for a thread that watches it end: the
#: graph node collects them, a test reads them.
__all__ = ["Claim", "Verdict", "claims_of", "page_text", "parse", "run",
           "counts", "by_value", "missing_values", "value_check",
           "VALUE_MISSING", "Edit", "mend", "merged", "corrected", "to_mend",
           "relocated", "verify_model", "ask_model", "rewrite_model",
           "SUPPORTED", "PARTIAL", "UNSUPPORTED", "UNCHECKED", "VERDICTS"]

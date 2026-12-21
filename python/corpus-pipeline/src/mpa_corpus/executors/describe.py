"""Describing a picture, and grounding the description in the text around it.

What is left of a module called `figures.py` that also FOUND them. The finding
was PDF geometry — `get_images`, `find_tables`, a rectangle in PDF points — and
it went to the PDF plugin with the type it produced (2026-08-24). The name went
with it: this module is not about `mpa/figure`, which no longer exists; it is
about what the corpus says about ANY picture, whoever cut it out of whatever.

What stays is the part that is about the corpus and not about a format: the
prompt a describer is given, the German caption vocabulary, and the rule that a
description is grounded in the sentences that mention the thing. An isolated
micrograph reads as "metallischer Werkstoff, geätzt" — useless — while the
caption "Bild 12: Schweißnaht Probe 3, 1.4301, WEZ" makes it searchable. So the
describe prompt is fed the caption, the referencing sentences and a trimmed
slice of the page text.

Runs entirely local (page images never leave the house), like the rest.
"""
from __future__ import annotations

import base64
import re

from mpa_corpus.llm import ollama_chat
from mpa_corpus import prompts

FIG_NUM_CTX = 12288     # crop image + trimmed page context + prompt
FIG_MAX_TOKENS = 600
CONTEXT_CHARS = 2400    # page-text slice handed to the describer as context

# Caption / reference vocabulary. German, and deliberately so: it is the
# holdings' vocabulary, not the code's — the same reason the search's synonym
# rings are German. The NUMBER is what links a picture to the sentences that
# mention it: a figure captioned "Bild 12" belongs with every "Bild 12" /
# "Abb. 12" in the page text.
_LABELS = r"(?:Abbildung|Abb\.?|Bild|Tabelle|Tab\.?|Diagramm|Fig\.?|Figure)"
# Number may be hierarchical ("Bild 2.1"): capture the whole thing so the edge
# matches "Bild 2.1" in the text, not the wrong "Bild 2".
CAPTION_RE = re.compile(rf"^\s*({_LABELS})\s*(\d+(?:\.\d+)*)", re.IGNORECASE)


# Prompt of the description step. Since the pipeline graph (2026-08-13) this is
# only the SEED for a new `vision.describe` node — the live text is the node
# parameter and is edited in the pipeline editor. It lives in the node catalogue
# (`mpa_corpus/prompts.py`), because an unset parameter falls back to it and the
# default therefore goes into the step fingerprint. Its placeholders:
#
# {kind_label}    "Abbildung" / "Tabelle"
# {kind_examples} the kind-dependent list of examples
# {context}       caption + referencing sentences + page-text slice (may be empty)
# {structure}     result of an upstream vision.structure node (may be empty)
# The fallback for an empty prompt: nothing filled it, so `{holdings}` goes
# (`mpa_corpus.holdings`).
DEFAULT_DESCRIBE_PROMPT = prompts.DEFAULT_DESCRIBE_PROMPT.replace("{holdings}", "")

_KIND_EXAMPLES = {
    "table": "Datentabelle, Kennwerte, …",
    "figure": "Diagramm, Foto, Zeichnung, Skizze, …",
}


def render_describe_prompt(template: str, kind: str, context: str,
                           structure: str = "") -> str:
    """Fill a description prompt template. The context/structure blocks carry
    their own heading, so an empty one leaves no dangling label behind."""
    kind_label = "Tabelle" if kind == "table" else "Abbildung"
    ctx = (f"\n\nKontext von der Seite (zur Einordnung — beschreibe aber nur, was "
           f"in der {kind_label} tatsächlich zu sehen ist):\n\"\"\"\n{context.strip()}\n\"\"\""
           ) if context.strip() else ""
    struct = (f"\n\nStrukturdaten aus der Vorverarbeitung (Achsen, Einheiten, "
              f"Legende, Zellen):\n\"\"\"\n{structure.strip()}\n\"\"\""
              ) if structure.strip() else ""
    return template.format(
        kind_label=kind_label,
        kind_examples=_KIND_EXAMPLES.get(kind, _KIND_EXAMPLES["figure"]),
        context=ctx, structure=struct)


# --- Reference edges ---------------------------------------------------------

def reference_spans(text: str, ref_no: str) -> list[tuple[str, str]]:
    """Find mentions of a figure/table number in a passage: e.g. ref_no '12'
    matches 'Bild 12', 'Abb. 12', 'Tabelle 12'. Returns (label, snippet) pairs,
    the snippet a trimmed window around the mention for display."""
    if not ref_no:
        return []
    pat = re.compile(rf"({_LABELS})\s*0*{re.escape(ref_no)}\b", re.IGNORECASE)
    out: list[tuple[str, str]] = []
    for m in pat.finditer(text):
        start = max(0, m.start() - 80)
        end = min(len(text), m.end() + 80)
        snippet = re.sub(r"\s+", " ", text[start:end]).strip()
        label = re.sub(r"\s+", " ", m.group(0)).strip()
        out.append((label, snippet))
    return out


# --- Description (VLM) -------------------------------------------------------

def describe(png: bytes, kind: str, model: str, base: str | None = None,
             context: str = "", prompt: str | None = None,
             structure: str = "", num_ctx: int = FIG_NUM_CTX,
             max_tokens: int = FIG_MAX_TOKENS, sampling=None) -> str:
    """VLM description of one figure/table crop, grounded in the page context.
    Raises on an LLM failure (the worker backs off, like a failed page).

    `prompt` is the template of the executing pipeline node; without one the
    module default applies (CLI use and tests)."""
    b64 = base64.b64encode(png).decode()
    text = render_describe_prompt(prompt or DEFAULT_DESCRIBE_PROMPT, kind,
                                  context, structure)
    result = ollama_chat(text, images=[b64], model=model, num_ctx=num_ctx,
                         num_predict=max_tokens, base=base, sampling=sampling)
    if getattr(result, "done_reason", None) == "length":
        raise RuntimeError("description reached its output limit before completion")
    return result.text.strip()


def build_context(caption: str | None, ref_spans: list[tuple[str, str]],
                  page_text: str) -> str:
    """Assemble the grounding context for the describer: caption first, then the
    referencing sentences, then a trimmed slice of the page text."""
    parts: list[str] = []
    if caption:
        parts.append(caption)
    for label, snippet in ref_spans[:4]:
        parts.append(snippet)
    if page_text:
        parts.append(page_text.strip()[:CONTEXT_CHARS])
    return "\n".join(parts)[:CONTEXT_CHARS + 600]

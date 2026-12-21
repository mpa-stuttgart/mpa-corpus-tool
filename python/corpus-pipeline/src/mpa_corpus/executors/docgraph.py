"""Semantic document graph: linking blocks, assembling evidence units.

Two halves, matching the two pipeline nodes:

  * **Linking** (`docgraph.link`, per part, VL model): the model sees the
    picture of the part and the already-extracted blocks with their ids, and
    connects them — heading levels, figure↔caption, text↔table,
    interprets/quantifies/refers, same experiment context, unit groupings,
    continuation flags across the part boundary. It never writes text of its
    own: the answer is ids and labels, parsed and validated here
    (`parse_link_answer`). A hallucinated id is dropped, not stored.
  * **Assembly** (`docgraph.assemble`, per document, deterministic, no model):
    `assemble_document` folds the per-part results into the section tree and
    the evidence units — including units that continue across a part boundary.
    Everything it produces resolves to member blocks, and through them to the
    part they sit on and its bounding box; the unit's `text` is the VERBATIM
    concatenation of its member blocks, and the semantic enrichment goes into
    the separate `context` field (section path, linked captions) — never
    mixed, so a retrieval hit can always show which words are the source and
    which are scaffolding.

A PART, throughout. Both halves spoke of pages until 2026-08-25 and the
assembly reported page NUMBERS, which made the one deterministic fold in the
engine a fold over a PDF. What a part is called is the business of whoever owns
its type; here it is a position in a document and an item id.

Both halves are pure functions over plain dicts; the executors in
`pipeline/runner.py` do the database IO around them, which keeps this module
testable without a corpus.
"""
from __future__ import annotations

import json
import re

from mpa_corpus import prompts

# Relation kinds the link step may store. Anything else from the model is
# mapped onto `same_context` rather than invented into the schema.
LINK_KINDS = ("caption_of", "refers_to", "interprets", "quantifies",
              "continues", "same_context")

# Block kinds the model may relabel a block to (matches page_blocks.kind plus
# `formula`, which no native extractor can place reliably).
RELABEL_KINDS = ("text", "heading", "table", "figure", "formula", "caption")

MAX_LINKS_PER_PAGE = 200
MAX_UNITS_PER_PAGE = 60

# The default prompt of the docgraph.link node. It lives in the node catalogue
# (pipeline/prompts.py) because it seeds an unset node parameter and thus enters
# the step fingerprint; German per the project language rules.
# The fallback for an empty prompt: nothing filled it, so `{holdings}` goes
# (`mpa_corpus.holdings`).
DEFAULT_LINK_PROMPT = prompts.DEFAULT_LINK_PROMPT.replace("{holdings}", "")


def render_block_list(blocks: list[dict], excerpt_chars: int = 240) -> str:
    """The block inventory as the model sees it: one line per block with id,
    kind, position and a text excerpt. Ids are the database ids — stable, and
    exactly what the answer must reference."""
    lines = []
    for b in blocks:
        x0, y0, x1, y1 = (round(v) for v in b["bbox"])
        excerpt = re.sub(r"\s+", " ", b.get("text") or "").strip()[:excerpt_chars]
        lines.append(f"[{b['id']}] {b['kind']} ({x0},{y0})-({x1},{y1})"
                     + (f": {excerpt}" if excerpt else ""))
    return "\n".join(lines)


def _extract_json(text: str) -> dict | None:
    """The outermost JSON object in a model answer — code fences and stray prose
    tolerated, think blocks stripped by the caller."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _as_id(value, valid: set[int]) -> int | None:
    try:
        i = int(value)
    except (TypeError, ValueError):
        return None
    return i if i in valid else None


def parse_link_answer(answer: str, valid_ids: set[int]) -> dict | None:
    """The model answer as a normalized semantics dict, or None when no JSON is
    readable (the caller charges the item an attempt). Ids not in `valid_ids`
    are dropped silently — the model may only connect blocks that exist."""
    data = _extract_json(answer)
    if data is None:
        return None
    out: dict = {"headings": [], "kinds": [], "links": [], "units": [],
                 "continues_prev": bool(data.get("continues_prev")),
                 "continues_next": bool(data.get("continues_next"))}
    for h in data.get("headings") or []:
        if not isinstance(h, dict):
            continue
        block = _as_id(h.get("block"), valid_ids)
        if block is None:
            continue
        try:
            level = max(1, min(6, int(h.get("level") or 1)))
        except (TypeError, ValueError):
            level = 1
        out["headings"].append({"block": block, "level": level})
    for k in data.get("kinds") or []:
        if not isinstance(k, dict):
            continue
        block = _as_id(k.get("block"), valid_ids)
        kind = str(k.get("kind") or "").strip().lower()
        if block is None or kind not in RELABEL_KINDS:
            continue
        out["kinds"].append({"block": block, "kind": kind})
    for ln in (data.get("links") or [])[:MAX_LINKS_PER_PAGE]:
        if not isinstance(ln, dict):
            continue
        src = _as_id(ln.get("from"), valid_ids)
        dst = _as_id(ln.get("to"), valid_ids)
        if src is None or dst is None or src == dst:
            continue
        kind = str(ln.get("kind") or "").strip().lower()
        if kind not in LINK_KINDS:
            kind = "same_context"
        out["links"].append({"from": src, "to": dst, "kind": kind})
    for u in (data.get("units") or [])[:MAX_UNITS_PER_PAGE]:
        if not isinstance(u, dict):
            continue
        blocks = []
        for b in (u.get("blocks") or []):
            block = _as_id(b, valid_ids)
            if block is not None and block not in blocks:
                blocks.append(block)
        if not blocks:
            continue
        label = re.sub(r"\s+", " ", str(u.get("label") or "")).strip()[:80]
        out["units"].append({"blocks": blocks, "label": label or None})
    return out


# --- Assembly -----------------------------------------------------------------
#
# Input: one entry per PART of the file, in document order:
#   {"part": int,          # the item id of the part these blocks sit on
#    "blocks": [{"id", "kind", "text", "bbox", "detail"} ...],  # reading order
#    "semantics": <parse_link_answer result or None>}
# Output: {"sections": [...], "units": [...], "links": int} with parent/section
# references as LIST INDICES — the executor maps them to database ids after
# inserting, so this stays a pure function.
#
# A PART and not a page. It read `page_no` and reported `page_from`/`page_to`,
# which made the one deterministic fold in the engine a fold over a PDF: a
# spreadsheet's sheets would have been numbered as pages, and the numbers went
# into columns that a retrieval hit was later resolved back through. Where the
# parts are is the ORDER they arrive in, and which part a unit begins and ends
# on is an item id — the same id `items.parent_id` carries, so nothing has to
# count anything back.

_SENTENCE_END_RE = re.compile(r"[.!?:;»\")\]]\s*$")


def _effective_kinds(part: dict) -> dict[int, str]:
    kinds = {b["id"]: b["kind"] for b in part["blocks"]}
    sem = part.get("semantics") or {}
    for h in sem.get("headings", []):
        kinds[h["block"]] = "heading"
    for k in sem.get("kinds", []):
        kinds[k["block"]] = k["kind"]
    return kinds


def _heading_levels(part: dict) -> dict[int, int]:
    levels: dict[int, int] = {}
    for b in part["blocks"]:
        if b["kind"] == "heading":
            detail = b.get("detail") or {}
            levels[b["id"]] = max(1, min(6, int(detail.get("level") or 1)))
    sem = part.get("semantics") or {}
    for h in sem.get("headings", []):
        levels[h["block"]] = h["level"]
    return levels


def _caption_texts(unit_blocks: list[int], links: list[dict],
                   text_of: dict[int, str], kinds: dict[int, str],
                   limit: int) -> list[str]:
    """Captions and referenced-block texts linked to a unit's members — the
    deterministic part of the semantic enrichment."""
    member = set(unit_blocks)
    picked: list[str] = []
    for ln in links:
        text = None
        if ln["kind"] == "caption_of" and ln["to"] in member:
            text = text_of.get(ln["from"])
        elif ln["kind"] in ("refers_to", "interprets", "quantifies") \
                and ln["from"] in member:
            target = ln["to"]
            if kinds.get(target) in ("caption", "table", "figure", "formula"):
                text = text_of.get(target)
        if text:
            flat = re.sub(r"\s+", " ", text).strip()[:200]
            if flat and flat not in picked:
                picked.append(flat)
        if len(picked) >= limit:
            break
    return picked


def _fallback_units(part: dict, kinds: dict[int, str],
                    max_unit_chars: int) -> list[dict]:
    """Units when the model gave none for a part: contiguous runs of body-text
    blocks between headings, split at the size cap. Better a coarse unit than
    a part falling out of the evidence index."""
    units: list[dict] = []
    current: list[int] = []
    size = 0

    def flush() -> None:
        nonlocal current, size
        if current:
            units.append({"blocks": current, "label": None})
        current, size = [], 0

    for b in part["blocks"]:
        kind = kinds.get(b["id"], b["kind"])
        if kind in ("heading", "header_footer"):
            flush()
            continue
        if kind not in ("text", "caption", "list"):
            continue
        text_len = len(b.get("text") or "")
        if size and size + text_len > max_unit_chars:
            flush()
        current.append(b["id"])
        size += text_len
    flush()
    return units


class _Assembly:
    """One document's blocks indexed for the fold, and the section tree over
    them — what every stage of `assemble_document` reads."""

    def __init__(self, parts: list[dict], max_context_chars: int) -> None:
        self.parts = parts
        self.max_context_chars = max_context_chars
        self.text_of: dict[int, str] = {}
        # Block -> WHICH part it sits on, as a position in `parts`. A position
        # and not the part's id, because a unit spans a range and a range
        # needs an order; the id is put back on the way out (`part_id`).
        self.at_part: dict[int, int] = {}
        self.all_links: list[dict] = []
        self.kinds: dict[int, str] = {}
        for pos, part in enumerate(parts):
            for b in part["blocks"]:
                self.text_of[b["id"]] = b.get("text") or ""
                self.at_part[b["id"]] = pos
            self.kinds.update(_effective_kinds(part))
            sem = part.get("semantics") or {}
            self.all_links.extend(sem.get("links", []))
        self.sections: list[dict] = []
        self.section_of_block: dict[int, int] = {}
        self._build_sections()

    def part_id(self, pos: int | None) -> int | None:
        return self.parts[pos]["part"] if pos is not None else None

    def _build_sections(self) -> None:
        """Section tree over all parts (stack by level)."""
        sections, kinds = self.sections, self.kinds
        stack: list[int] = []       # indices into `sections`
        for pos, part in enumerate(self.parts):
            levels = _heading_levels(part)
            for b in part["blocks"]:
                block_id = b["id"]
                if kinds.get(block_id) == "heading":
                    level = levels.get(block_id, 1)
                    while stack and sections[stack[-1]]["level"] >= level:
                        closed = sections[stack.pop()]
                        closed["part_to"] = self.part_id(pos)
                    idx = len(sections)
                    sections.append({
                        "level": level,
                        "title": re.sub(r"\s+", " ",
                                        self.text_of[block_id]).strip()[:200],
                        "part_from": self.part_id(pos),
                        "part_to": self.part_id(pos),
                        "heading_block": block_id,
                        "parent": stack[-1] if stack else None,
                        "seq": idx,
                    })
                    stack.append(idx)
                current = stack[-1] if stack else None
                if current is not None:
                    self.section_of_block[block_id] = current
                    sections[current]["part_to"] = self.part_id(pos)
                    for open_idx in stack[:-1]:
                        sections[open_idx]["part_to"] = self.part_id(pos)

    def section_path(self, idx: int | None) -> str:
        parts: list[str] = []
        while idx is not None:
            parts.append(self.sections[idx]["title"])
            idx = self.sections[idx]["parent"]
        return " > ".join(reversed(parts))

    def unit_entry(self, kind: str, blocks: list[int], label: str | None,
                   extra_context: list[str] | None = None,
                   text_override: str | None = None) -> dict:
        text_of = self.text_of
        text = text_override if text_override is not None else \
            "\n\n".join(text_of[b] for b in blocks if text_of.get(b)).strip()
        spans = sorted({self.at_part[b] for b in blocks if b in self.at_part})
        section_idx = next((self.section_of_block[b] for b in blocks
                            if b in self.section_of_block), None)
        context_parts: list[str] = []
        path = self.section_path(section_idx)
        if path:
            context_parts.append(f"Abschnitt: {path}")
        context_parts.extend(_caption_texts(blocks, self.all_links, text_of,
                                            self.kinds, limit=4))
        if extra_context:
            context_parts.extend(extra_context)
        return {
            "kind": kind,
            "title": label,
            "text": text,
            "context": " | ".join(context_parts)[:self.max_context_chars]
            or None,
            "part_from": self.part_id(spans[0]) if spans else None,
            "part_to": self.part_id(spans[-1]) if spans else None,
            "blocks": blocks,
            "section": section_idx,
        }


def _stitched_units(asm: _Assembly, max_unit_chars: int) -> list[dict]:
    """Units per part, then stitching across the part boundary."""
    part_units: list[list[dict]] = []
    for part in asm.parts:
        sem = part.get("semantics") or {}
        raw_units = sem.get("units") or _fallback_units(part, asm.kinds,
                                                        max_unit_chars)
        cleaned = []
        for u in raw_units:
            blocks = [b for b in u["blocks"] if b in asm.text_of]
            if blocks:
                cleaned.append({"blocks": blocks, "label": u.get("label"),
                                "continues_prev": bool(sem.get("continues_prev")),
                                "continues_next": bool(sem.get("continues_next"))})
        part_units.append(cleaned)

    stitched: list[dict] = []
    for units in part_units:
        for i, unit in enumerate(units):
            first_of_part = i == 0
            if (first_of_part and unit["continues_prev"] and stitched
                    and stitched[-1]["continues_next"]
                    and not _SENTENCE_END_RE.search(
                        asm.text_of.get(stitched[-1]["blocks"][-1], ""))):
                prev = stitched[-1]
                prev["blocks"] = prev["blocks"] + unit["blocks"]
                prev["continues_next"] = unit["continues_next"]
                prev["label"] = prev["label"] or unit["label"]
                continue
            stitched.append(dict(unit))
    return stitched


def _text_units(asm: _Assembly, stitched: list[dict],
                min_unit_chars: int) -> list[dict]:
    """The stitched units as entries, fragments folded into their neighbour."""
    units_out: list[dict] = []
    for unit in stitched:
        entry = asm.unit_entry("unit", unit["blocks"], unit["label"])
        if len(entry["text"]) < min_unit_chars:
            # A fragment (a stray line, a lone caption) is noise as its own
            # retrieval object — merge it into the previous unit of the same
            # section if one exists, else drop it (its text stays reachable
            # through the part it sits on).
            prev = units_out[-1] if units_out else None
            if prev is not None and prev["kind"] == "unit" \
                    and prev["section"] == entry["section"]:
                prev["blocks"] = prev["blocks"] + entry["blocks"]
                prev["text"] = (prev["text"] + "\n\n" + entry["text"]).strip()
                prev["part_to"] = entry["part_to"] or prev["part_to"]
            continue
        units_out.append(entry)
    return units_out


def _table_row_units(asm: _Assembly, max_rows_per_table: int) -> list[dict]:
    """Table rows (only where the grid is trustworthy)."""
    out: list[dict] = []
    for part in asm.parts:
        for b in part["blocks"]:
            if asm.kinds.get(b["id"]) != "table":
                continue
            cells = ((b.get("detail") or {}).get("cells")) or []
            rows = [r for r in cells if any((c or "").strip() for c in r)]
            if len(rows) < 2:
                continue
            width = len(rows[0])
            if width < 2 or any(len(r) != width for r in rows):
                continue        # ragged grid: not reliably structured
            out.extend(_rows_of_table(asm, b, rows, max_rows_per_table))
    return out


def _rows_of_table(asm: _Assembly, b: dict, rows: list,
                   max_rows_per_table: int) -> list[dict]:
    header = [c.strip() or f"Spalte {i + 1}"
              for i, c in enumerate(rows[0])]
    caption = next((asm.text_of.get(ln["from"]) for ln in asm.all_links
                    if ln["kind"] == "caption_of"
                    and ln["to"] == b["id"]), None)
    out: list[dict] = []
    for row in rows[1:1 + max_rows_per_table]:
        row_text = " | ".join(
            f"{h}: {c.strip()}" for h, c in zip(header, row)
            if (c or "").strip())
        if not row_text:
            continue
        extra = [re.sub(r"\s+", " ", caption).strip()[:200]] \
            if caption else None
        out.append(asm.unit_entry(
            "table_row", [b["id"]],
            (re.sub(r"\s+", " ", caption).strip()[:80]
             if caption else None),
            extra_context=extra, text_override=row_text))
    return out


def _section_units(asm: _Assembly, section_excerpt_chars: int) -> list[dict]:
    """Sections as coarse retrieval objects."""
    out: list[dict] = []
    for idx, sec in enumerate(asm.sections):
        body: list[str] = []
        size = 0
        for block_id, s_idx in asm.section_of_block.items():
            if s_idx != idx or asm.kinds.get(block_id) != "text":
                continue
            t = asm.text_of.get(block_id) or ""
            if not t:
                continue
            body.append(t)
            size += len(t)
            if size >= section_excerpt_chars:
                break
        text = (sec["title"] + "\n\n"
                + " ".join(body)[:section_excerpt_chars]).strip()
        out.append({
            "kind": "section",
            "title": asm.section_path(idx)[:200] or sec["title"],
            "text": text, "context": None,
            "part_from": sec["part_from"], "part_to": sec["part_to"],
            "blocks": [sec["heading_block"]] if sec["heading_block"] else [],
            "section": idx,
        })
    return out


def assemble_document(parts: list[dict], max_unit_chars: int = 2000,
                      min_unit_chars: int = 80, table_rows: bool = True,
                      max_rows_per_table: int = 40, section_units: bool = True,
                      section_excerpt_chars: int = 700,
                      max_context_chars: int = 600) -> dict:
    """Fold the per-part blocks + semantics of ONE document into the section
    tree and the evidence units. Deterministic; see the contract above."""
    asm = _Assembly(parts, max_context_chars)
    units_out = _text_units(asm, _stitched_units(asm, max_unit_chars),
                            min_unit_chars)
    if table_rows:
        units_out.extend(_table_row_units(asm, max_rows_per_table))
    # --- Equations -----------------------------------------------------------
    for part in parts:
        for b in part["blocks"]:
            if asm.kinds.get(b["id"]) == "formula" \
                    and (b.get("text") or "").strip():
                units_out.append(asm.unit_entry("equation", [b["id"]], None))
    if section_units:
        units_out.extend(_section_units(asm, section_excerpt_chars))
    return {"sections": asm.sections, "units": units_out,
            "links": len(asm.all_links)}

"""LLM metadata extraction per document — what `llm.extract` is made of.

What is extracted is NOT decided here. The node declares the facts it can read
(`Plugin`-style "declare, then say": `nodes.llm.extract.params["ask"]`,
read by `mpa_corpus.fields`), and this module turns that declaration into three
things that used to be written out separately and had to agree: the JSON object
the model is asked for, the closed lists it may answer from, and the attribute
rows the answer is stored as.

Until 2026-08-29 all three were literals. `prompts.META_PROMPT` spelled eight
German keys, `save_meta` mapped them onto ten field ids and split one of them
against a frozen set of joining-process abbreviations that lived in
`db_sqlite.py`, and `mpa_corpus.fields` registered the ten a third time. The
MPA's taxonomy, in the engine, in three places — and a department that wanted a
ninth fact got a code change.

The `vocabulary` table is still the target schema for a field that names one;
the model's answer is validated against the abbreviations and plaintext
mentions are mapped onto them. Which groups those are is the field's
declaration.

What is here is what the STEP calls. There was a command-line entry point
beside it once, writing `doc_meta` with no step key — a result no pipeline can
see and no `recompute` can redo.

A document with no text yet yields nothing and says so (`NOT_READY`); it is
picked up by itself once a step upstream has published text for it, and neither
it nor the step is charged for the wait.

Confidentiality: runs exclusively over the local path (no provider parameter,
on purpose).
"""
from __future__ import annotations

import json
import re
import time

from mpa_corpus import sampling as sampler
from mpa_corpus.llm import ollama_chat
from mpa_corpus import prompts, runtime


def _cfg():
    """The deployment's model facts (mpa_corpus.config)."""
    return runtime.config()


# Ollama tag, not the LiteLLM name: the batch ingest runs over the native
# /api/chat with an explicit num_ctx + a bounded keep_alive (see llm.ollama_chat
# for the reasoning)

#: The status of a document whose text is not published YET — a wait, not a
#: failure. The runner skips it uncharged and, when a whole slice is nothing
#: but these, raises `runner.NotReady` so the scheduler holds the step briefly
#: instead of walking it up the failure ladder. Named rather than compared as a
#: string in two files: it was, and the sentence read like a message.
NOT_READY = "no text yet"

MAX_PAGE_CHARS = 4000     # per input page
MAX_TOTAL_CHARS = 14000   # the whole extraction input
FULLTEXT_PAGE_LIMIT = 8   # up to here every page goes into the input

# Seed prompt of the metadata extraction — kept in the node catalogue, see
# pipeline/prompts.py.
# The fallback for an empty prompt: nothing filled it, so `{holdings}` goes
# (`mpa_corpus.holdings`).
PROMPT = prompts.META_PROMPT.replace("{holdings}", "")


def load_vocab(conn, asked, show_aliases: bool = False,
               domain: int | None = None) -> dict[str, dict[str, str]]:
    """The closed list each asked-for field may pick from: field id -> {abbr: label}.

    Read off the `ask` rows and not off the catalogue, because a step asks with
    what IT declared it would ask (`fields.Ask`) and the catalogue is every
    step's declarations folded together.

    It read three group names by hand until 2026-08-29 — `Werkstoffgruppe`,
    `VerfahrenHauptgruppe`, and five curated rows of `VerfahrenUntergruppe`
    that were listed as string literals — for two fields that the engine also
    declared. Which vocabulary closes a field's values is part of what the
    step ASKS now (`fields.Ask.vocabulary`), so a ninth closed list is a row in
    a form and not a branch here.

    `show_aliases` (the node's opt-in, 2026-11-30) adds each value's other
    spellings to its label (`mpa_corpus.vocabulary`), so the model answers
    with the value where the report writes another spelling. Since
    2026-12-04 those are the other members of the value's search ring in
    `domain` (the pipeline's group), read at run time: editing a ring
    recomputes no extraction.
    """
    from mpa_corpus import fields as catalog
    from mpa_corpus import vocabulary
    out: dict[str, dict[str, str]] = {}
    for f in asked:
        if not f.enumerated or not f.vocabulary:
            continue
        groups = [g for g, _, _ in catalog.vocabulary_groups(f.vocabulary)]
        rows = {}
        for v in catalog.values_of(conn, f):
            label = v["label"] or v["value"]
            if show_aliases:
                also = [a for g in groups for a in vocabulary.aliases(conn, g, v["value"], domain)]
                if also:
                    label = f"{label} (auch: {', '.join(dict.fromkeys(also))})"
            rows[v["value"]] = label
        if rows:
            out[f.id] = rows
    return out


def known_hint(doc, known) -> str:
    """What is ALREADY on the file's row, for the model to build on.

    It was `" (Dokumenttyp laut Dateiname: …)"`, reading `doc["doc_type"]` — one
    of the five built-in columns, with what that column MEANS ("laut
    Dateiname") written into the sentence. A deployment whose filename rule
    reads a case number and a department got no hint at all, and one that
    renamed `doc_type` got the old word.

    `known` is the ids of the column-backed fields; what an earlier attribute
    step wrote into those columns is on the row already, which is why this
    costs no query. Ids and not names: a name belongs to the declaration, and
    the declaration sits on the projection downstream of this step — where
    nothing that renders into this prompt may read it (`fields.Ask`). The model
    answers under ids anyway, so the hint speaks the question's vocabulary.
    """
    said = [f"{field_id}: {doc[field_id]}" for field_id in (known or ())
            if _has(doc, field_id)]
    return f" (bereits bekannt — {', '.join(said)})" if said else ""


def _has(doc, key: str) -> bool:
    try:
        return bool(doc[key])
    except (KeyError, IndexError):
        return False


def field_schema(asked, vocab: dict[str, dict[str, str]]) -> str:
    """The `{fields}` block of the extraction prompt.

    One line per asked-for field, in the shape its TYPE promises: a list for a
    `multi`, a scalar for everything else, and — where the field names a
    vocabulary — the abbreviations it is allowed to answer with, inside its own
    line. `prompts.META_PROMPT` had two placeholders for exactly the two closed
    lists the MPA has; a field renders its own now.

    A row with no `describe` still gets a line, asked for by its bare id: an
    undocumented fact asked for badly is better than one not asked for at all,
    and silently dropping it would mean a declared field that never fills.
    """
    lines = []
    for f in asked:
        allowed = vocab.get(f.id)
        if allowed:
            listing = ", ".join(f"{k}={v}" for k, v in sorted(allowed.items()))
            what = (f"NUR Kürzel aus dieser Liste: {listing}")
            if f.describe:
                what = f"{f.describe} — {what}"
        else:
            what = f.describe or _spelling(f)
        body = json.dumps(what, ensure_ascii=False)
        shape = f"[{body}]" if f.multi else body
        lines.append(f'  {json.dumps(f.id)}: {shape}')
    return ",\n".join(lines)


def _spelling(f) -> str:
    """What to put on a prompt line that has no description.

    The id, for an `Ask` — a question carries no name, deliberately: what a
    fact is CALLED is the declaration's, and the declaration sits on the
    projection one edge below, where nothing this step renders may read it
    (`fields.Ask`)."""
    return f.name.get("de") or f.name.get("en-US") or f.id


def _part_texts(conn, doc_id: int, part_type: str, text_step: str | None,
                publish_step: str) -> list[dict]:
    """Every current part of the file with its place and text, in order."""
    from mpa_corpus import content, projection
    if text_step:
        found = conn.execute(
            """SELECT p.ordinal, p.locator, t.text AS text FROM items p
               JOIN item_statements t ON t.item_id = p.id AND t.step_key = ?
                    AND t.item_type = p.type
               JOIN files d ON d.id = p.file_id
               WHERE p.file_id = ? AND p.type = ?
                 AND p.file_version = d.content_version
               ORDER BY p.ordinal""",
            (text_step, doc_id, part_type)).fetchall()
    else:
        # Nothing upstream offers a reading, so what this branch PUBLISHED is
        # the text there is — its own branch's, keyed by the projection step
        # (`publish_step`), not whatever the primary pipeline happens to show.
        found = conn.execute(
            """SELECT p.ordinal, p.locator, t.text AS text FROM items p
               JOIN item_text t ON t.item_id = p.id AND t.item_type = p.type
                    AND t.step_key = ?
               JOIN files d ON d.id = p.file_id
               WHERE p.file_id = ? AND p.type = ?
                 AND p.file_version = d.content_version
               ORDER BY p.ordinal""",
            (publish_step, doc_id, part_type)).fetchall()
    rows = []
    for r in found:
        ordinal = int(r["ordinal"] or 0)
        place = content.render_locator(
            part_type, projection.decode_locator(r["locator"]))
        rows.append({"ordinal": ordinal,
                     "place": place or f"#{ordinal + 1}",
                     "text": r["text"] or ""})
    return rows


def _chosen_parts(rows: list[dict], page_count: int,
                  fulltext_page_limit: int) -> list[dict]:
    """All parts of a short file; else the first four, a summary, the last."""
    if page_count <= fulltext_page_limit:
        return list(rows)
    chosen = [r for r in rows if r["ordinal"] < 4]
    summary = next(
        (r for r in rows if r["ordinal"] >= 4 and re.search(
            r"\b(Zusammenfassung|Kurzfassung|Abstract|Summary)\b", r["text"])),
        None,
    )
    if summary is not None:
        chosen.append(summary)
    last = rows[-1]
    if all(r["ordinal"] != last["ordinal"] for r in chosen):
        chosen.append(last)
    return chosen


def select_input_pages(conn, doc_id: int, page_count: int,
                       limits: dict | None = None,
                       text_step: str | None = None,
                       part_type: str = "",
                       publish_step: str = "") -> list[tuple[str, str]]:
    """The opening parts + a summary + the last one; short files in full.

    `limits` overrides the module constants with the parameters of the executing
    pipeline node. `text_step` reads the page text of a specific upstream text
    version instead of the projection — an analysis step must see the text its
    own predecessor produced, not whatever is currently projected. `part_type`
    is what the file is divided into, which the caller resolves from the graph:
    a file divided into sheets has its text in sheets, and this used to spell
    `pages` in SQL and answer nothing for one.

    Each excerpt is labelled with WHERE it comes from, rendered by the type
    that owns the address (`content.render_locator`) — "S. 3" for a page of a
    report, "Blatt 3" for a sheet. It used to read `locator["page_no"]` and the
    prompt spelled "Seite {n}" around it, which is the core deciding what a
    part of somebody else's format is called. A type that renders nothing falls
    back to its POSITION, written as `#3` rather than as a page: an unlabelled
    excerpt is worse than an approximate label, and an approximate label is
    worse than one that claims to be a page number and is not.

    WHICH parts are chosen is a question about position and always was — the
    first four, one that reads like a summary, the last — so it is asked of the
    ordinal, which the host owns. Asking it of a page number was the same
    question with an extra assumption, and it answered wrongly for a divider
    that skips empty pages.
    """
    from mpa_corpus import content
    limits = limits or {}
    max_page_chars = int(limits.get("max_page_chars") or MAX_PAGE_CHARS)
    max_total_chars = int(limits.get("max_total_chars") or MAX_TOTAL_CHARS)
    fulltext_page_limit = int(limits.get("fulltext_page_limit")
                              or FULLTEXT_PAGE_LIMIT)
    part_type = part_type or content.PAGE
    rows = _part_texts(conn, doc_id, part_type, text_step, publish_step)
    if not rows:
        return []
    chosen = _chosen_parts(rows, page_count, fulltext_page_limit)

    result, total = [], 0
    for r in chosen:
        text = re.sub(r"\s+", " ", r["text"]).strip()[:max_page_chars]
        if not text:
            continue
        if total + len(text) > max_total_chars:
            break
        result.append((r["place"], text))
        total += len(text)
    return result


def _parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _as_str_list(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if v and str(v).strip()]


#: How much of one stated value is kept. Not the archive's taste — a cap on
#: what a row can hold, so a model that starts narrating cannot fill a facet
#: with a paragraph. `_clean_standards` used to enforce a 3..60 character
#: window and a limit of 15, `test_object` was cut at 200 and `materials` at
#: 12; all four were one department's numbers applied to one department's
#: fields.
MAX_VALUE_CHARS = {"text": 4000, "string": 400}
DEFAULT_VALUE_CHARS = 200
MAX_LIST_VALUES = 25


def _map_abbreviations(values: list[str],
                       allowed: dict[str, str]) -> tuple[list[str], list[str]]:
    """Map stated values onto the abbreviations of a closed list; (kept, dropped).

    Matched on the abbreviation exactly and on the plain-text label
    case-insensitively, so a model that answers "Rührreibschweißen" where the
    vocabulary says `FSW` is understood rather than discarded."""
    lookup = {k.upper(): k for k in allowed}
    lookup.update({v.strip().lower(): k for k, v in allowed.items() if v})
    kept, dropped = [], []
    for v in values:
        key = lookup.get(v.upper()) or lookup.get(v.strip().lower())
        if key and key not in kept:
            kept.append(key)
        elif not key:
            dropped.append(v)
    return kept, dropped


def _clip(f, value: str) -> str:
    limit = MAX_VALUE_CHARS.get(f.type, DEFAULT_VALUE_CHARS)
    return re.sub(r"\s+", " ", value).strip()[:limit]


def read_answer(data: dict, asked, vocab: dict[str, dict[str, str]],
                ) -> tuple[dict[str, list[str]], list[str]]:
    """A model's JSON object -> what this step STATES, plus what was dropped.

    Generic over what was asked, which is the whole point: the answer is keyed
    by field id, so there is no table mapping German JSON keys onto field ids
    and no branch that knows what a `werkstoffgruppe` is. Each value is put
    into the shape its type promises (`fields.clean_value`) and a closed list
    is mapped onto its abbreviations.

    A key nothing asked for is ignored — a model that invents a field would
    otherwise write a row nothing can name, filter on or clear.
    """
    from mpa_corpus import fields as catalog
    stated: dict[str, list[str]] = {}
    dropped: list[str] = []
    for f in asked:
        raw = _as_str_list(data.get(f.id))
        if f.multi or f.enumerated:
            allowed = vocab.get(f.id)
            if allowed:
                raw, lost = _map_abbreviations(raw, allowed)
                dropped += lost
            values = [_clip(f, v) for v in raw][:MAX_LIST_VALUES]
        else:
            values = raw[:1]
        cleaned = []
        for value in values:
            ok = catalog.clean_value(f, _clip(f, value))
            if ok and ok not in cleaned:
                cleaned.append(ok)
        stated[f.id] = cleaned
    # Nothing is computed here any more. The year of a test date was a line in
    # `save_meta` that spelled both field names, then a `from` cell on the
    # declaration resolved right here — which meant the one step that spent a
    # model derived a year and a filename rule that read a perfectly good date
    # derived nothing. It is an `attr.derive` rule since 2026-08-31, downstream
    # of whichever step states the date.
    return stated, dropped


def extract_one(conn, doc: dict, vocab: dict, model: str, step_key: str,
                params: dict | None = None,
                text_step: str | None = None,
                part_type: str = "", publish_step: str = "",
                asked=(), known=(), prepared_inputs=None, persist=True) -> dict:
    """Extraction for one document. Returns a result dict for display/statistics.

    `model`, `params`, `text_step` and `asked` come from the executing
    pipeline node (`llm.extract`): its model, its prompt template and limits,
    the page text version it hangs off, and THE FACTS IT SAYS IT CAN READ.
    `step_key` is the address the result is stored under, and both it and the
    model are REQUIRED — they carried defaults for the debug CLI that stood
    beside this module, and a result written without a step key is one no
    pipeline can see.

    A node that asks for nothing extracts nothing and says so. That is not a
    degenerate case: a graph whose extraction step has an empty `ask` list is a
    graph that has not been told what this archive wants read out of a report,
    and asking a model for an empty JSON object would spend one call per file
    to find that out.
    """
    params = params or {}
    if not asked:
        return {"doc": doc, "status": "keine Felder erfragt"}
    inputs = prepared_inputs if prepared_inputs is not None else select_input_pages(
        conn, doc["id"], doc["parts"], params, text_step, part_type, publish_step)
    if not inputs:
        return {"doc": doc, "status": NOT_READY}

    excerpts = "\n\n".join(
        f"--- {place} ---\n{text}" for place, text in inputs
    )
    prompt = (params.get("prompt") or PROMPT).format(
        filename=doc["filename"], known=known_hint(doc, known),
        fields=field_schema(asked, vocab), excerpts=excerpts,
    )
    num_ctx = int(params.get("num_ctx") or _cfg().meta_num_ctx)

    last_error = None
    max_tokens = int(params.get("max_tokens") or 2000)
    sampling = sampler.from_params(params, fallback=sampler.STRUCTURED)
    for attempt in range(3):
        try:
            result = ollama_chat(prompt, model=model, num_ctx=num_ctx,
                                 num_predict=max_tokens, sampling=sampling,
                                 structured=True)
        except Exception as exc:  # network/cold start — wait briefly, retry
            last_error = f"LLM-Fehler: {exc}"
            time.sleep(15 * (attempt + 1))
            continue
        data = _parse_json(result.text)
        if data is not None:
            break
        # This loop used to note that an identical retry at temperature=0 comes
        # back deterministically identical, and grew the token budget as the
        # only thing that could change anything. Both halves were right and the
        # first one was the disease: greedy decoding made three attempts one
        # attempt, billed three times, and it was also what put the model in a
        # repetition loop often enough to need this loop at all. The call
        # underneath now varies its own seed when it catches itself repeating;
        # what is left here is the case that genuinely only heals with more
        # room — JSON cut off mid-object — plus a different draw for the case
        # where the model simply answered around the schema.
        last_error = f"keine JSON-Antwort: {result.text[:200]!r}"
        max_tokens = max(4000, max_tokens * 2)
        sampling = sampling.seeded(prompt).escalate(attempt + 1)
    else:
        return {"doc": doc, "status": last_error or "fehlgeschlagen"}

    stated, dropped = read_answer(data, asked, vocab)
    if persist:
        save_meta(conn, doc["id"], stated, step_key=step_key)
    return {
        "doc": doc, "status": "ok", "meta": stated,
        "duration_s": round(result.duration_s, 1),
        "dropped": dropped,
        "source_pages": [place for place, _ in inputs],
        # The record of the CALL, handed back for the step's `step_results`
        # row: which parts went in and what the model actually answered. It
        # was two columns on `doc_meta` (`source_pages`, `raw_json`) and it
        # never belonged there — nothing filters on either, and a fact about
        # a file is not the same thing as a note about the call that found it.
        "raw": data, "model": model,
    }


def save_meta(conn, doc_id: int, stated: dict[str, list[str]],
              step_key: str) -> None:
    """State what the model read out of a document, keyed by the STEP that read
    it (mpa_corpus.graph), so the states of several pipelines coexist. Only
    this step's own statements are written; the others are left untouched.

    It wrote `doc_meta` and `doc_tags` beside this until 2026-08-25 — two
    tables of its own, older than the field registry, that no other step could
    write and no general reader could look at. `attributes.put` is now the
    whole of it.

    And it knew the ten facts by name until 2026-08-29: it split `processes`
    into `process` and `topic` against a frozen set in `db_sqlite.py`, sliced a
    year off a test date, and named five categories in a literal list. All
    three were one department's taxonomy in the engine's executor. What arrives
    here is already what the step declared it would state.

    `raw_json` and `source_pages` are deliberately not fields: they are the
    record of one CALL, not facts ABOUT the file. Nothing can filter on them,
    and a field nothing can ask for should not be declared. The runner puts
    them in the step's `step_results` row, where the record of a call belongs.
    """
    from mpa_corpus import attributes as attribute_store

    attribute_store.put(conn, step_key, doc_id, stated)
    conn.commit()

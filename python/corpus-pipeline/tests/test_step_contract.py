"""The step fingerprint, frozen.

Every derived row in the index carries the `step_key` of the node that produced
it, and every read is scoped by the same key. The key is computed from the node
catalogue (`services/pipeline/nodes.py` + `prompts.py`), so a changed prompt, a
changed default, a changed parameter set or a changed hashing rule re-keys steps
that already have results behind them: the rows stay, the queries look under new
keys, and the corpus reads as empty without a single error message. No
exception, no failing request, no log line — the search simply stops finding
things.

Hence this file. It pins the fingerprint of every node kind, so such a change
cannot happen quietly: the test goes red and the new constant lands in the diff.

A change is not forbidden. A SILENT one is.

If this test fails after an intentional change:
  1. Note which kinds changed and why.
  2. Update the constants below in the same commit as the change.
  3. Remember that existing rows keep their old keys — that is by design (an
     edit makes a NEW step and never destroys results), but the corpus then
     needs a run to fill the new step before anything is found under it.
"""
from __future__ import annotations

from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types

# step_key(kind, {}, []) — the fingerprint of a node with no parameters set and
# no predecessors, i.e. the catalogue's defaults alone. Covers EVERY kind whose
# prompt is fingerprint input (the four catalogue defaults plus the task
# prompts of the QA cascade) and the deterministic ones, whose parameter
# defaults are just as much part of the contract.
#: Only the ENGINE's own kinds. `graphics.detect` was in here and is not any
#: more: it is the PDF plugin's `pdf:figures` since 2026-08-24, and a plugin
#: kind's fingerprint has the plugin's VERSION in it by design — freezing it
#: here would pin a number this repository does not control and would go red
#: every time a plugin was released, which is the opposite of a quiet-change
#: alarm. What a plugin's kinds hash to is that plugin's contract to keep.
GOLDEN = {
    "source.documents": "c06499e6bc68c002",
    # Re-keyed on 2026-08-28, deliberately, and for the second time. First
    # (2026-08-24) `store.page_text` and `store.figure` became one
    # `store.text`, and `embed.pages` and `embed.figures` one `embed.items`.
    # Now those two are one `store.item`: they worked on the same items and
    # resolved the same text through the same precedence, and split, the
    # vector sat under a key nothing related to the published row. A merged
    # kind is a new kind — the names it replaces are gone from the catalogue,
    # so nothing looks under their keys any more, and the corpus re-embeds.
    "store.item": "3dc1b8569dda1503",
    # Re-keyed on 2026-10-21, deliberately, with `llm.extract` and
    # `vision.analyze`: the three default prompts named one department of the
    # MPA (its subject, and its kind of defects as the examples of a
    # finding). The tool serves every department now, each group with a
    # pipeline of its own, so the defaults name none; a group that wants its
    # subject in the prompt sets it on its node. The corpus re-describes its
    # figures, re-extracts its metadata and re-reads its pages deeply where a
    # pipeline relies on these defaults, once, at that pipeline's next run.
    # Re-keyed again on 2026-11-30 with `llm.extract`, `vision.analyze` and
    # `docgraph.link`: no default names the institute or the document kind,
    # and each carries `{holdings}`. Installations pinned the old texts into
    # their nodes first (`tools/pin_prompt_defaults.py`), so only new
    # pipelines and nodes nobody pinned take the new key.
    "vision.describe": "a95a67681c7565ef",
    # Re-keyed on 2026-08-29: `llm.extract` gained a `fields` parameter and
    # lost the German JSON schema that used to be written out inside its
    # prompt. WHAT it extracts is a declaration now — an id, a semantic type, a
    # name per locale and the sentence the model is asked with, per fact — so
    # the same three places that had to agree (the prompt, the parser in
    # `metadata.save_meta`, the registrations in `mpa_corpus.fields`) are one
    # table in a form. A declaration IS the prompt, so it belongs in the
    # fingerprint and the corpus re-extracts; the two deterministic attribute
    # steps carry theirs with `affects_output=False`, because a label cannot
    # change what a regex found.
    #
    # And again later the same day, for `{type_hint}` -> `{known}`: the slot
    # rendered `doc_type` with what that column MEANS in this archive
    # ("Dokumenttyp laut Dateiname") written into the sentence around it, so a
    # deployment whose filename rule reads a case number got no hint and one
    # that renamed the field got the old word. Same re-extraction, and it was
    # already going to happen.
    #
    # And once more on 2026-08-31, when the `fields` table split in two. What
    # a step ASKS for is its prompt and stays in its fingerprint; what a fact
    # is CALLED moved to the projection, which is the step that already decides
    # which of the competing values is live. The corpus re-extracts once, and
    # that is the whole price: the two deterministic attribute steps re-key
    # nothing, because their copy of the declaration was `affects_output=False`
    # and `fingerprint_params` already dropped it.
    # And on 2026-10-21 with `vision.describe` (above): its frame no longer
    # names a department.
    "llm.extract": "2e2746237d406315",
    # New on 2026-09-28: the deep reading of a part as a picture, beside its
    # authoritative text (`mpa/analysis` items under the page; "Deep reading
    # becomes an item of its own" in the decision log). A new kind re-keys
    # nothing — no result row exists under it yet — and it is here from its
    # first day because its prompt is fingerprint input like every other.
    # Re-keyed on 2026-10-21 with `vision.describe` (above).
    "vision.analyze": "1c3203fa614ec7a9",
    # The three block producers were `layout.route` / `layout.native` /
    # `layout.paddle` and are the PDF plugin's since 2026-08-25. A plugin's
    # kind carries `plugin_id@version` in its fingerprint, so its key is not
    # this catalogue's to freeze — the plugin's own suite does that.
    "text.compose": "58f330bc653f6456",
    # Re-keyed on 2026-08-25: `docgraph.link` lost its `dpi`. It had one while
    # it rendered the page itself; the picture of a part comes from whoever
    # owns the type now, and a parameter that changes nothing is worse than a
    # re-key of a step with no stored results.
    "docgraph.link": "3c9340c73c5ce075",
    "docgraph.assemble": "40fc2a9db9578902",
    "embed.evidence": "e99b8afab26eab59",
    # ---- 2026-08-29: the sampler stopped being one number --------------------
    # All seven model kinds re-keyed together, and deliberately. `_llm()` used
    # to declare `temperature`, defaulting to **0.0** — greedy decoding, which
    # is what the Qwen family running here documents as the way to produce
    # endless repetitions, and which no retry can escape because `argmax` over
    # an unchanged input is unchanged. It now declares the whole sampler
    # (`top_p`, `top_k`, `min_p`, `repeat_penalty`, `repeat_last_n`,
    # `presence_penalty`) out of the presets in `mpa_corpus.sampling`, and the
    # three kinds whose answer is a FORM rather than language take the
    # structured preset, which runs its repetition penalty off.
    #
    # In the fingerprint because a sampler decides what came out: two steps
    # that decoded differently are two steps. The corpus re-derives once, which
    # is the honest price of having been greedy until now — and the reason this
    # went in as one change rather than seven.
    "llm.classify": "1b9f392b7f09471d",
    "llm.crosscheck": "d6162d3cc8efeed4",
    "llm.review": "48d2be353949ca2b",
    "vision.structure": "11e496dd39dd66c0",
    # The attribute chain (2026-08-21). No prompt, but its parameter defaults
    # are just as much the contract: an empty rule list and the register modes
    # are what a fresh deployment fingerprints against.
    "attr.regex": "6a811b197a010bb9",
    "attr.lookup": "3464f9dbc50c96c5",
    # The projection re-keyed on 2026-08-31 with the field DECLARATION, which
    # is in its fingerprint on purpose: a declaration decides which fields get
    # a row at all and the number that sits beside the text
    # (`fields.numeric`), so an edit has to re-project. Leaving it out and
    # relying on the pending set instead would not work — that compares
    # projected values against live values and never looks at `num`, so a
    # field changed from `string` to `int` would put no file in the queue and
    # the number column would stay empty for ever. Re-projecting is a pass over
    # `files` that spends no model.
    "store.attributes": "a1cbea0cab4d337b",
    # Values out of values (2026-08-31): the year of a date, a spelling
    # cleaned, a blank filled. Its empty rule list is what a fresh deployment
    # fingerprints against, like the two above it.
    "attr.derive": "d16cc71ab0cef745",
    # The passage cutter (2026-09-28, "A textbook RAG has passages, not a
    # page vector"). No prompt, no model — its four numbers ARE the contract:
    # a moved target, overlap, floor or context switch cuts every page again,
    # and the vectors under the old key are of passages nothing looks up any
    # more. Frozen for the same reason the attribute chain is.
    "text.chunk": "1cbd92e84a477d30",
}


def test_the_catalogue_still_fingerprints_the_way_the_other_house_expects():
    """Every covered kind keys exactly as it did when the contract was written."""
    actual = {kind: pipelines.step_key(kind, {}, []) for kind in GOLDEN}
    changed = {k: (GOLDEN[k], actual[k]) for k in GOLDEN if GOLDEN[k] != actual[k]}
    assert not changed, (
        "the step fingerprint changed for: "
        + ", ".join(f"{k} ({old} -> {new})" for k, (old, new) in changed.items())
        + ". If that was intended, update the constants here in the same"
          " change — see this module's docstring.")


def test_every_kind_that_carries_a_prompt_is_covered():
    """A new prompt-carrying kind must join the contract, not slip past it.

    The default prompts live in `mpa_corpus/prompts.py` precisely because they
    are fingerprint input. A kind added later with a prompt of its own has the
    same property, so it belongs in GOLDEN — otherwise the drift it could cause
    is exactly the silent kind this file guards against.

    The ENGINE's kinds, for the reason GOLDEN itself gives: a plugin's
    fingerprint has that plugin's version in it, which this repository does not
    set. `pdf:transcribe` carries a prompt and is deliberately not here — what
    that prompt hashes to is the PDF plugin's contract to keep, and its own
    version is what re-derives when it changes."""
    with_prompt = {
        kind for kind, nt in node_types.NODE_TYPES.items()
        if not nt.plugin and any(spec.type == "prompt" and spec.affects_output
                                 for spec in nt.params.values())
    }
    missing = sorted(with_prompt - set(GOLDEN))
    assert not missing, (
        f"kinds carrying a prompt but not in the contract: {missing}. Add them "
        "to GOLDEN here.")


def test_a_changed_prompt_really_does_change_the_key():
    """The guard only guards while prompts are fingerprint input at all.

    If `affects_output` were ever cleared on a prompt parameter, GOLDEN would
    stay green while prompt changes silently reused old results — the exact
    failure this file is about, one level deeper."""
    base = pipelines.step_key("vision.describe", {}, [])
    other = pipelines.step_key("vision.describe",
                               {"prompt": "Beschreibe die Abbildung."}, [])
    assert base != other, ("a different prompt produced the same step_key — "
                           "prompt parameters must affect the output")

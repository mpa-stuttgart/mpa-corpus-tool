import type { HitFact } from "@/composables/usePdfList";

/**
 * Document references (`#` mentions) in the agent composer.
 *
 * A reference points the agent at a specific report. In the composer it lives
 * as an inline, highlighted `#label` token in the prompt text — the label is a
 * short, human-readable name; the durable identity is the report's `file`
 * (documents.filename, the same id read_page/document_info use). The token stays
 * plain text (the composer keeps a real <textarea>), so it survives editing: a
 * reference counts as "live" only while its exact `#label` token is still in the
 * text, and the highlight overlay marks exactly those occurrences.
 *
 * Labels can contain spaces (they come from report titles); matching is always
 * against the exact inserted strings, never a re-parse, so a multi-word label is
 * unambiguous. Live *typing* of a mention, by contrast, is space-free (like
 * GitHub) — see {@link activeMentionAt}.
 */

import { splitByTokens } from "./inlineTokens";

/** The character that opens the reference menu. */
export const TRIGGER = "#";

/**
 * Separator placed right after an inserted token so following text clears the
 * pill's rounded cap — a normal space is narrower than the pill's visual bleed
 * and would sit under the cap, while an em space leaves too roomy a gap. An en
 * space (~0.5em) is the middle ground. It counts as whitespace (so it also
 * closes the mention) and is insignificant to the LLM.
 */
export const GAP = "\u2002";

/** A document the composer can reference. `file` is the backend id; `label` is
 *  the (composer-unique) inline token text. */
export interface DocRef {
    file: string;
    label: string;
    title?: string | null;
    /** What identifies the report, as the corpus declares it (`display="line"`).
     *  It was `mpa_no` and `doc_type`, two of this archive's columns. */
    facts?: readonly HitFact[];
}

const MAX_LABEL = 48;

/** A short, single-line base label for a document: its title, else the filename
 *  without the .pdf extension; whitespace collapsed and length-capped. */
export function baseLabel(doc: {
    file: string;
    title?: string | null;
}): string {
    const stem = doc.file.replace(/\.pdf$/i, "");
    const raw = (doc.title?.trim() || stem).replace(/\s+/g, " ").trim() || stem;
    return raw.length > MAX_LABEL ? `${raw.slice(0, MAX_LABEL - 1)}…` : raw;
}

/** A label unique among `taken` — suffixes " (2)", " (3)", … on collision, so
 *  every token maps back to exactly one reference. */
export function uniqueLabel(base: string, taken: Iterable<string>): string {
    const used = new Set(taken);
    if (!used.has(base)) return base;
    for (let n = 2; ; n++) {
        const candidate = `${base} (${n})`;
        if (!used.has(candidate)) return candidate;
    }
}

/** The inline token text of a reference (`#` + label). */
export function tokenFor(ref: DocRef): string {
    return TRIGGER + ref.label;
}

export interface ActiveMention {
    /** Index of the trigger `#` in the text. */
    start: number;
    /** The (space-free) query typed after `#`, up to the caret. */
    query: string;
}

/**
 * The mention being typed immediately before `caret`, or null. A mention opens
 * on `#` at the start of the text or after whitespace/opening punctuation, and
 * runs space-free up to the caret — so ordinary text like "issue #5 and more"
 * closes the mention at the first space, and a caret sitting just after an
 * already-inserted multi-word token never re-triggers.
 */
export function activeMentionAt(text: string, caret: number): ActiveMention | null {
    const before = text.slice(0, Math.max(0, caret));
    const m = /(?:^|[\s([{"'>])#([^\s#]*)$/u.exec(before);
    if (!m) return null;
    const query = m[1];
    return { start: caret - query.length - TRIGGER.length, query };
}

/** Replace the active mention at [start, caret) with a reference token followed
 *  by a {@link GAP} (so following text clears the pill). Skips the gap if the
 *  text already continues with one. Returns the new text and the caret position
 *  after the token + gap. */
export function insertReference(
    text: string,
    start: number,
    caret: number,
    ref: DocRef,
): { text: string; caret: number } {
    const token = tokenFor(ref);
    const rest = text.slice(caret);
    const gap = rest.startsWith(GAP) ? "" : GAP;
    return {
        text: text.slice(0, start) + token + gap + rest,
        caret: start + token.length + gap.length,
    };
}

/** The references whose exact `#label` token is still present in `text`. */
export function liveReferences(text: string, refs: readonly DocRef[]): DocRef[] {
    return refs.filter((r) => text.includes(tokenFor(r)));
}

export interface Segment {
    text: string;
    /** True for a reference token — the overlay shades these. */
    mark: boolean;
}

/**
 * Split `text` into plain and reference-token segments for the highlight
 * overlay. Only tokens of current references that actually occur are marked;
 * longest tokens win so a label that is a prefix of another cannot mis-split.
 */
export function highlightSegments(text: string, refs: readonly DocRef[]): Segment[] {
    return splitByTokens(text, refs.map(tokenFor)).map((run) => ({
        text: run.text,
        mark: run.token !== undefined,
    }));
}

/** A display segment of a sent prompt: a reference-token run carries its
 *  {@link DocRef}; plain runs do not. */
export interface RefSegment extends Segment {
    /** The reference this token belongs to (marked segments only). */
    ref?: DocRef;
}

/**
 * Like {@link highlightSegments}, but each reference-token segment additionally
 * carries its {@link DocRef} — for rendering a *sent* prompt as text with
 * clickable reference badges (see AgentMessage). Segments whose token no longer
 * maps to a reference stay plain.
 */
export function referenceSegments(text: string, refs: readonly DocRef[]): RefSegment[] {
    const byToken = new Map<string, DocRef>();
    for (const r of refs) byToken.set(tokenFor(r), r);
    return highlightSegments(text, refs).map((seg) => {
        if (!seg.mark) return seg;
        const ref = byToken.get(seg.text);
        return ref ? { ...seg, ref } : { ...seg, mark: false };
    });
}

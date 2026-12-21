/**
 * Where the sentences a claim rests on stand in a section, and where the
 * words of a search do.
 *
 * The host sends the sentences verbatim from the cited item's text
 * (`PluginFocus.passages`, ui_sdk 2.3). That text IS this file's lines — the
 * plugin publishes a section as exactly the lines it spans — but it has been
 * spelled on the way in (Unicode normalised, soft hyphens gone), and a
 * rendered Markdown section has lost its `**` and its `#`. So the match skips
 * what the two sides could disagree on: whitespace, soft hyphens, quotation
 * marks and Markdown's punctuation, and it folds case and compatibility forms.
 * A sentence that still does not match whole is tried in runs of
 * {@link RUN_WORDS} words, as in the PDF reader, and every run found is
 * painted.
 */

/** A half-open character range `[start, end)` in the original text. */
export interface Range {
    start: number;
    end: number;
}

/** What carries no meaning for the comparison. */
const SKIP = /[\s­"'‚‛“”„‟‘’«»‹›*_`#>|~\\]/u;

function fold(ch: string): string {
    return ch.normalize("NFKC").toLowerCase();
}

/** `text` with the skipped characters gone and the rest folded, and for each
 *  character of the result the index in `text` it came from. */
export function normalizeLoose(text: string): { norm: string; map: number[] } {
    let norm = "";
    const map: number[] = [];
    for (let i = 0; i < text.length; i++) {
        let ch = text[i];
        const code = text.charCodeAt(i);
        if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
            ch = text.slice(i, i + 2);
        }
        if (!SKIP.test(ch)) {
            for (const out of fold(ch)) {
                norm += out;
                map.push(i);
            }
        }
        i += ch.length - 1;
    }
    return { norm, map };
}

/** Every place `needle` stands in `text`, loosely, in order. */
export function findLoose(text: string, needle: string, haystack = normalizeLoose(text)): Range[] {
    const wanted = normalizeLoose(needle).norm;
    if (!wanted) return [];
    const found: Range[] = [];
    let at = haystack.norm.indexOf(wanted);
    while (at >= 0) {
        const last = haystack.map[at + wanted.length - 1];
        const endChar = text.charCodeAt(last);
        const width = endChar >= 0xd800 && endChar <= 0xdbff ? 2 : 1;
        found.push({ start: haystack.map[at], end: last + width });
        at = haystack.norm.indexOf(wanted, at + wanted.length);
    }
    return found;
}

/** Words per run when a sentence does not match whole. */
export const RUN_WORDS = 6;
/** A run shorter than this (compared loosely) is too common to paint alone. */
export const RUN_MIN_CHARS = 20;

function runsOf(sentence: string): string[] {
    const words = sentence.split(/\s+/).filter(Boolean);
    const out: string[] = [];
    for (let i = 0; i < words.length; i += RUN_WORDS) {
        const run = words.slice(i, i + RUN_WORDS);
        // A short tail joins the run before it rather than standing alone.
        if (run.length < RUN_WORDS / 2 && out.length) {
            out[out.length - 1] = `${out[out.length - 1]} ${run.join(" ")}`;
            break;
        }
        out.push(run.join(" "));
    }
    return out.filter((r) => normalizeLoose(r).norm.length >= RUN_MIN_CHARS);
}

function merged(found: Range[]): Range[] {
    found.sort((a, b) => a.start - b.start);
    const out: Range[] = [];
    for (const m of found) {
        const last = out[out.length - 1];
        if (last && m.start <= last.end + 2) last.end = Math.max(last.end, m.end);
        else out.push({ ...m });
    }
    return out;
}

/** The ranges of `text` to paint for `sentences`: each at its first place,
 *  whole or in runs. Empty when none of them stands here. */
export function findEvidence(text: string, sentences: readonly string[]): Range[] {
    const haystack = normalizeLoose(text);
    const found: Range[] = [];
    for (const sentence of sentences) {
        const whole = findLoose(text, sentence, haystack)[0];
        if (whole) {
            found.push(whole);
            continue;
        }
        for (const run of runsOf(sentence)) {
            const at = findLoose(text, run, haystack)[0];
            if (at) found.push(at);
        }
    }
    return merged(found);
}

/** Every place of every term of at least three characters. */
export function findTerms(text: string, terms: readonly string[]): Range[] {
    const haystack = normalizeLoose(text);
    const found: Range[] = [];
    for (const term of terms) {
        if (term.trim().length < 3) continue;
        found.push(...findLoose(text, term, haystack));
    }
    return merged(found);
}

/** What to paint in one text: the evidence where it stands here, else the
 *  search terms — the rule `PluginFocus.passages` states. */
export function paintFor(text: string, passages: readonly string[],
                         terms: readonly string[]): Range[] {
    const evidence = passages.length ? findEvidence(text, passages) : [];
    return evidence.length ? evidence : findTerms(text, terms);
}

/** A piece of a line, painted or not. */
export interface Segment {
    text: string;
    mark: boolean;
}

/**
 * The lines of a text (joined by single `\n`), each cut into segments at the
 * painted ranges. The offsets are those of the joined text; a range that runs
 * over a line break paints the end of one line and the start of the next.
 */
export function lineSegments(lines: readonly string[], ranges: readonly Range[]): Segment[][] {
    const out: Segment[][] = [];
    let offset = 0;
    let r = 0;
    for (const line of lines) {
        const segments: Segment[] = [];
        const lineEnd = offset + line.length;
        let at = offset;
        while (r < ranges.length && ranges[r].end <= offset) r++;
        for (let k = r; k < ranges.length && ranges[k].start < lineEnd; k++) {
            const start = Math.max(ranges[k].start, offset);
            const end = Math.min(ranges[k].end, lineEnd);
            if (start > at) segments.push({ text: line.slice(at - offset, start - offset), mark: false });
            if (end > start) segments.push({ text: line.slice(start - offset, end - offset), mark: true });
            at = Math.max(at, end);
        }
        if (at < lineEnd || !segments.length) {
            segments.push({ text: line.slice(at - offset), mark: false });
        }
        out.push(segments);
        offset = lineEnd + 1;
    }
    return out;
}

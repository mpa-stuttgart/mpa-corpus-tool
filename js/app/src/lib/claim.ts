/**
 * The claim a citation number stands behind.
 *
 * A click on `[N]` in an answer opens the cited place. What the reader wants to
 * see there is not the search words that found the place but the sentence the
 * CLAIM rests on — so the claim goes along with the click, and the backend
 * ranks the cited item's sentences against it (`/api/evidence`).
 *
 * The claim is the sentence the number sits in, read from the answer as it is
 * rendered: the text of the paragraph or list item before the button back to
 * the last sentence end, plus — when the number stands inside a sentence
 * rather than after it — the rest of that sentence. Citation markers are
 * removed; they are numbers, not words of the claim.
 *
 * Two readings of the same rule: {@link claimAround} on the rendered DOM, for
 * a click on the number itself; {@link claimFor} on the Markdown, for a click
 * that names the source from elsewhere — the sources list, the gallery, the
 * swarm's ledger — and should paint what the answer's number paints.
 */
import { citationBracket, expandCitationBody } from "./citations";
import { mathAwareText, NO_DELIMITERS } from "./mathText";

/** Longest claim sent; an answer sentence longer than this is a paragraph. */
export const MAX_CLAIM_CHARS = 600;

const MARKER = /\[(?:Quelle\s+)?\d+(?:[^\]]{0,40})\]/gi;
/** A sentence end: punctuation, optional closing quote or bracket, space,
 *  then something that can start a sentence. */
const END = /[.!?]["“”')\]]?\s+(?=["„(]?[A-ZÄÖÜ0-9])/g;
/** Words after which a full stop is not a sentence end. */
const ABBREV = new Set([
    "z", "b", "bzw", "ca", "vgl", "nr", "s", "abb", "tab", "u", "a", "d", "h",
    "o", "ggf", "inkl", "max", "min", "dipl", "ing", "dr", "prof", "etc",
    "evtl", "bspw", "usw", "e", "g", "i",
]);

function isAbbrevEnd(text: string, dot: number): boolean {
    const word = /([\p{L}]+)$/u.exec(text.slice(Math.max(0, dot - 12), dot));
    return !!word && ABBREV.has(word[1].toLowerCase());
}

/** Where the last sentence of `text` starts. */
function lastSentenceStart(text: string): number {
    let start = 0;
    for (const m of text.matchAll(END)) {
        if (!isAbbrevEnd(text, m.index)) start = m.index + m[0].length;
    }
    return start;
}

/** Where the first sentence of `text` ends (exclusive), or its length. */
function firstSentenceEnd(text: string): number {
    const end = /[.!?](?=\s|$)/g;
    for (const m of text.matchAll(end)) {
        if (!isAbbrevEnd(text, m.index)) return m.index + 1;
    }
    return text.length;
}

function tidy(text: string): string {
    return text.replace(MARKER, " ").replace(/\s+/g, " ").replace(/\s+([.,;:!?])/g, "$1").trim();
}

/**
 * The claim around a citation, from the text before and after it in its block.
 *
 * `before` may end in other citation buttons (`… [4] [7]`), whose text is part
 * of the range; they are removed before the sentence is looked for.
 */
export function claimFrom(before: string, after: string): string {
    const head = before.replace(MARKER, " ").replace(/\s+/g, " ");
    const sentence = head.slice(lastSentenceStart(head));
    const closed = /[.!?]["“”')\]]?\s*$/.test(sentence);
    const tail = closed ? "" : after.replace(MARKER, " ").replace(/\s+/g, " ");
    const claim = tidy(sentence + (tail ? tail.slice(0, firstSentenceEnd(tail)) : ""));
    return claim.length > MAX_CLAIM_CHARS ? claim.slice(0, MAX_CLAIM_CHARS) : claim;
}

/** The blocks a claim is looked for in: the element a sentence cannot cross. */
const BLOCK = "p, li, td, th, blockquote, dd, dt, h1, h2, h3, h4, h5, h6";

/** The claim around a rendered citation button. DOM only; the logic is
 *  {@link claimFrom}. */
export function claimAround(button: Element): string {
    const block = button.closest(BLOCK) ?? button.parentElement;
    if (!block) return "";
    const before = document.createRange();
    before.selectNodeContents(block);
    before.setEndBefore(button);
    const after = document.createRange();
    after.selectNodeContents(block);
    after.setStartAfter(button);
    // A formula reads as its TeX, once — not as KaTeX's three copies of it.
    const text = (range: Range) => mathAwareText(range, NO_DELIMITERS) ?? range.toString();
    return claimFrom(text(before), text(after));
}

/** A line that is a block of its own in Markdown — a list item, a table row,
 *  a heading, a quote. A sentence does not cross into or out of one. */
const OWN_LINE = /^\s*(?:[-*+]\s|\d+[.)]\s|\||#{1,6}\s|>)/;
/** What a line may start with that the rendered answer does not show. */
const LINE_MARK = /^\s*(?:[-*+]|\d+[.)]|#{1,6}|>)\s+/gm;
/** Inline marks the rendered answer does not show. */
const INLINE_MARK = /\*\*|__|`|(?<![\p{L}\p{N}])[*_](?=\S)|(?<=\S)[*_](?![\p{L}\p{N}])/gu;

/** The Markdown block around `[from, to)` in `text`: the cell of a table row,
 *  the line of a list item or heading, else the paragraph — its lines up to a
 *  blank one or a block of its own. */
function blockBounds(text: string, from: number, to: number): [number, number] {
    const lineStart = text.lastIndexOf("\n", from - 1) + 1;
    let lineEnd = text.indexOf("\n", to);
    if (lineEnd < 0) lineEnd = text.length;
    const line = text.slice(lineStart, lineEnd);
    if (/^\s*\|/.test(line)) {
        const cellStart = Math.max(lineStart, text.lastIndexOf("|", from - 1) + 1);
        let cellEnd = text.indexOf("|", to);
        if (cellEnd < 0 || cellEnd > lineEnd) cellEnd = lineEnd;
        return [cellStart, cellEnd];
    }
    if (OWN_LINE.test(line)) return [lineStart, lineEnd];
    let start = lineStart;
    while (start > 0) {
        const prevStart = text.lastIndexOf("\n", start - 2) + 1;
        const prev = text.slice(prevStart, start - 1);
        if (!prev.trim() || OWN_LINE.test(prev)) break;
        start = prevStart;
    }
    let end = lineEnd;
    while (end < text.length) {
        let nextEnd = text.indexOf("\n", end + 1);
        if (nextEnd < 0) nextEnd = text.length;
        const next = text.slice(end + 1, nextEnd);
        if (!next.trim() || OWN_LINE.test(next)) break;
        end = nextEnd;
    }
    return [start, end];
}

/** A formula, either spelling. The claim keeps its TeX — untouched by the
 *  inline marks, `R_{p0,2}` is no emphasis — without the delimiters, the way
 *  {@link claimAround} reads it off the rendered answer. */
const MATH_SPAN = /\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$|\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]/g;

/** Markdown as the rendered answer reads it: block and inline marks removed,
 *  formulas as their TeX, line breaks inside the block turned into spaces. */
function plain(markdown: string): string {
    const text = markdown.replace(LINE_MARK, "");
    let out = "";
    let last = 0;
    for (const m of text.matchAll(MATH_SPAN)) {
        const tex = (m[1] ?? m[2] ?? m[3] ?? m[4]).trim();
        out += text.slice(last, m.index).replace(INLINE_MARK, "") + tex;
        last = m.index + m[0].length;
    }
    out += text.slice(last).replace(INLINE_MARK, "");
    return out.replace(/\s*\n\s*/g, " ");
}

/**
 * The claim behind the FIRST citation of source `no` in a Markdown answer —
 * for a click that does not come from a number in the answer: a place in the
 * sources list, a picture in the gallery, a row in the swarm's ledger. They
 * open the same place the answer's number opens, and they paint the same
 * sentence. Empty where the answer does not cite the source in a bracket (a
 * figure embedded by `quelle:N` alone, an answer still being written); the
 * viewer then paints what it painted before — the matched words.
 *
 * The same reading as {@link claimAround}, on the Markdown instead of the
 * DOM: the block is the paragraph, the list item, the heading or the table
 * cell the number stands in.
 */
export function claimFor(answer: string, no: number): string {
    const re = citationBracket();
    let m: RegExpExecArray | null;
    while ((m = re.exec(answer)) !== null) {
        if (!expandCitationBody(m[1]).includes(no)) continue;
        const end = m.index + m[0].length;
        const [from, to] = blockBounds(answer, m.index, end);
        return claimFrom(plain(answer.slice(from, m.index)), plain(answer.slice(end, to)));
    }
    return "";
}

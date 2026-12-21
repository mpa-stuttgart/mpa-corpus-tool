/**
 * A streamed answer is revealed at a reading pace, not at the pace the network
 * delivers it (2026-09-26).
 *
 * The model's tokens arrive in bursts — a dozen words, a pause, half a table —
 * and every burst used to be painted the instant it landed, with the whole
 * markdown re-parsed underneath: bold that flipped from `**` to bold, a table
 * row that stood as a line of pipes until its separator arrived, `[Quelle 4]`
 * that turned into a pill only at the end. Someone trying to read along was
 * reading a text that kept jumping under their eyes.
 *
 * Two rules instead:
 *
 * - **Pace.** What is shown trails what has arrived by a steady margin and
 *   catches up in proportion to how far behind it is (`CATCH_UP_S`): a burst
 *   becomes an even flow, and the text is never more than about a second
 *   behind the model. The cut always lands on a word boundary.
 * - **Nothing half-formed.** Markdown that would re-render once it closes is
 *   held back until it does (`stableEnd`): an open `**`, `` ` ``, `$`, `\(`,
 *   `[`, an unfinished `$$` or `\[` block, a table before its separator line,
 *   the table row still being typed.
 *
 * Pure functions here; the ticking lives in `useStreamReveal`.
 */

/** Seconds the shown text takes to catch up with what has arrived, live. */
export const CATCH_UP_S = 0.9;
/** Once the stream has ended: drain the rest quicker, but still as a flow. */
export const SETTLE_CATCH_UP_S = 0.35;
/** The slowest pace, chars/s — a short tail still finishes promptly. */
export const MIN_CPS = 90;
/** How far past the pace's cut a word may run to end on its boundary. */
export const WORD_REACH = 16;

/** How many characters to show after `dtMs`, starting from `shown`. */
export function nextReveal(
    shown: number,
    target: number,
    dtMs: number,
    settled: boolean,
): number {
    if (shown >= target) return target;
    const backlog = target - shown;
    const cps = Math.max(MIN_CPS, backlog / (settled ? SETTLE_CATCH_UP_S : CATCH_UP_S));
    // A tab in the background gets no frames; coming back, it does not replay
    // the whole answer — a long gap simply covers a long stretch.
    const step = Math.max(1, Math.round((cps * Math.min(dtMs, 1000)) / 1000));
    return Math.min(target, shown + step);
}

/** Move `end` forward to the end of the word it falls into (bounded). */
export function toWordBoundary(text: string, end: number): number {
    if (end >= text.length) return text.length;
    const limit = Math.min(text.length, end + WORD_REACH);
    for (let i = end; i < limit; i++) {
        if (/\s/.test(text[i])) return i;
    }
    return end;
}

/** Length of the common prefix of two strings. */
export function commonPrefix(a: string, b: string): number {
    const n = Math.min(a.length, b.length);
    let i = 0;
    while (i < n && a.charCodeAt(i) === b.charCodeAt(i)) i++;
    return i;
}

const TABLE_SEPARATOR = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function isTableLine(line: string): boolean {
    return line.trimStart().startsWith("|");
}

/** How far past the pace's cut a construct may be completed in one step. */
export const CONSTRUCT_REACH = 600;

/**
 * Where to cut the arrived `text` near `end` so that what is shown renders the
 * way it will once complete.
 *
 * A cut inside a construct that has already closed in the arrived text moves
 * FORWARD past its end — a table row, a bold phrase, a citation appear as one
 * piece. Only a construct still open in what has arrived holds the text back.
 * (Judging the shown slice alone deadlocked: a cut in a table's header went
 * back before the table, the pace moved it a few words on, into the header
 * again — and the answer stood still until the stream ended.)
 */
export function stableEnd(text: string, end: number): number {
    const at = Math.min(end, text.length);
    const back = holdBack(text, at);
    if (back === at) return at;
    const reach = Math.min(text.length, at + CONSTRUCT_REACH);
    for (let f = at + 1; f <= reach; f++) {
        if (holdBack(text, f) === f) return f;
    }
    return back;
}

/**
 * The longest prefix of `text.slice(0, end)` that renders the way it will once
 * complete — judged on that slice alone.
 */
function holdBack(text: string, end: number): number {
    let cut = Math.min(end, text.length);
    let visible = text.slice(0, cut);

    // A display-math block renders only once closed.
    const displays = visible.split("$$").length - 1;
    if (displays % 2 === 1) {
        cut = visible.lastIndexOf("$$");
        visible = text.slice(0, cut);
    }
    // So does one in the LaTeX spelling, `\[ … \]` — held from its backslash,
    // or the bare `\` would stand alone at the end of the line meanwhile.
    const bracket = visible.lastIndexOf("\\[");
    if (bracket >= 0 && visible.indexOf("\\]", bracket) < 0) {
        cut = bracket;
        visible = text.slice(0, cut);
    }

    // A table: the row being typed stays back, and the whole block stays back
    // until its separator line is complete (before that it is a paragraph of
    // pipes, and it would jump into a grid a moment later).
    const lineStart = visible.lastIndexOf("\n") + 1;
    const partial = visible.slice(lineStart);
    const lines = visible.slice(0, lineStart).split("\n");
    lines.pop(); // the empty string after the last "\n"
    let blockStart = lines.length;
    while (blockStart > 0 && isTableLine(lines[blockStart - 1])) blockStart--;
    const tableLines = lines.slice(blockStart);
    if (isTableLine(partial) || (partial === "" && tableLines.length)) {
        const hasSeparator = tableLines.length >= 2 && TABLE_SEPARATOR.test(tableLines[1]);
        if (isTableLine(partial) || !hasSeparator) {
            // Back to the last complete row — or before the block, while it
            // has no separator yet.
            const keep = hasSeparator ? lines.length : blockStart;
            cut = lines.slice(0, keep).reduce((n, l) => n + l.length + 1, 0);
            return cut;
        }
    }

    // Inline marks on the line being typed: hold back from an unclosed one.
    let line = text.slice(lineStart, cut);
    const holdFrom = (index: number) => {
        if (index < 0) return;
        cut = lineStart + index;
        line = text.slice(lineStart, cut);
    };
    // A figure's `![` goes back together with its bang.
    const withBang = (index: number) => (index > 0 && line[index - 1] === "!" ? index - 1 : index);
    const unclosed = (mark: string) => (line.split(mark).length - 1) % 2 === 1;
    if (unclosed("`")) holdFrom(line.lastIndexOf("`"));
    if (unclosed("**")) holdFrom(line.lastIndexOf("**"));
    // An open `$`, an escaped `\$` not counted (`$$` blanked to keep indices).
    const dollars = [...line.replace(/\$\$/g, "  ").matchAll(/(?<!\\)\$/g)];
    if (dollars.length % 2 === 1) holdFrom(dollars[dollars.length - 1].index);
    const latexOpen = line.lastIndexOf("\\(");
    if (latexOpen >= 0 && line.indexOf("\\)", latexOpen) < 0) holdFrom(latexOpen);
    const open = line.lastIndexOf("[");
    if (open >= 0 && line.indexOf("]", open) < 0) {
        holdFrom(withBang(open));
    } else {
        // `[Quelle 4](…` — a link or figure target still being typed.
        const paren = line.lastIndexOf("](");
        if (paren >= 0 && line.indexOf(")", paren) < 0) {
            holdFrom(withBang(line.lastIndexOf("[", paren)));
        }
    }
    return cut;
}

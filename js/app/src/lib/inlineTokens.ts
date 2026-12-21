/**
 * Splitting text into inline token runs — for the place that shades tokens
 * behind a live `<textarea>`: the composer's `#label` document references
 * ({@link ../lib/references}).
 *
 * It keeps its tokens as plain text inside a real textarea so they survive
 * editing, and mirrors the text in a transparent overlay layer to shade the
 * runs (a textarea cannot style a substring itself). What it needs from here
 * is the runs in document order for the exact token strings that are
 * currently live. Offsets come along because a caller that only paints can
 * ignore them, while one that anchors a popover to a token or subdivides at a
 * selection cannot reconstruct them afterwards.
 */

export interface TokenRun {
    /** Offset of the run in the source text. */
    start: number;
    /** Offset one past the run. */
    end: number;
    text: string;
    /** The token this run is; absent on plain runs. */
    token?: string;
}

/**
 * Split `text` into plain and token runs. Only tokens that actually occur are
 * matched, and longest tokens win, so a token that is a prefix of another (or
 * shares its start) cannot mis-split. Always returns at least one run — an
 * empty text yields a single empty plain run — so callers can render without a
 * special case.
 */
export function splitByTokens(text: string, tokens: readonly string[]): TokenRun[] {
    const live = [...new Set(tokens)]
        .filter((token) => token && text.includes(token))
        .sort((a, b) => b.length - a.length);
    if (!live.length) return [{ start: 0, end: text.length, text }];

    const runs: TokenRun[] = [];
    let i = 0;
    while (i < text.length) {
        let best: { index: number; token: string } | null = null;
        for (const token of live) {
            const index = text.indexOf(token, i);
            // Strictly earlier wins, so on a tie the longer token (sorted first)
            // keeps the run.
            if (index !== -1 && (best === null || index < best.index)) best = { index, token };
        }
        if (!best) {
            runs.push({ start: i, end: text.length, text: text.slice(i) });
            break;
        }
        if (best.index > i) runs.push({ start: i, end: best.index, text: text.slice(i, best.index) });
        runs.push({
            start: best.index,
            end: best.index + best.token.length,
            text: best.token,
            token: best.token,
        });
        i = best.index + best.token.length;
    }
    return runs.length ? runs : [{ start: 0, end: 0, text: "" }];
}

/**
 * Make every offset in `cuts` a run boundary, so the caller can measure or
 * address the text between two of them.
 *
 * `isAtomic` runs stay whole and swallow any cut inside them — by default every
 * token run, since tearing a token in two would paint it as two half tokens and
 * make it addressable twice. A caller that shades some runs merely as a marker
 * (rather than as an editable unit) can let those be cut; the parts keep their
 * `token`, so the marking survives the split.
 */
export function subdivideAt(
    runs: readonly TokenRun[],
    cuts: readonly number[],
    isAtomic: (run: TokenRun) => boolean = (run) => run.token !== undefined,
): TokenRun[] {
    const points = [...new Set(cuts)].sort((a, b) => a - b);
    if (!points.length) return [...runs];

    const out: TokenRun[] = [];
    for (const run of runs) {
        if (isAtomic(run)) {
            out.push(run);
            continue;
        }
        let from = run.start;
        for (const cut of points) {
            if (cut <= from || cut >= run.end) continue;
            out.push({
                start: from,
                end: cut,
                text: run.text.slice(from - run.start, cut - run.start),
                token: run.token,
            });
            from = cut;
        }
        out.push({
            start: from,
            end: run.end,
            text: run.text.slice(from - run.start),
            token: run.token,
        });
    }
    return out;
}

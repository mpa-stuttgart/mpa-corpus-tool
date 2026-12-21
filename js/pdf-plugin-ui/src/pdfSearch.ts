// Pure helpers for the in-document PDF search. Kept free of pdf.js and DOM so
// the same matching logic drives both the whole-document hit counter (built from
// getTextContent) and the per-page highlight painter (built from the rendered
// text layer). Both callers concatenate the page's text items the *same* way —
// raw `str` values with no separator — so a match's character offsets are valid
// in either place and the Nth hit means the same thing everywhere.

/** A match as a half-open character range `[start, end)` in a page's text. */
export interface TextMatch {
    start: number;
    end: number;
}

/** Part of a match that falls inside one text item, in item-local offsets. */
export interface ItemRange {
    itemIndex: number;
    from: number;
    to: number;
}

/**
 * Concatenate a page's text-item strings into one searchable string and record
 * where each item starts. `starts[i]` is the offset of item `i`; the array has a
 * trailing sentinel (total length) so `starts[i+1]` is always valid.
 */
export function joinTextItems(itemsStr: string[]): { text: string; starts: number[] } {
    const starts: number[] = new Array(itemsStr.length + 1);
    let text = "";
    for (let i = 0; i < itemsStr.length; i++) {
        starts[i] = text.length;
        text += itemsStr[i];
    }
    starts[itemsStr.length] = text.length;
    return { text, starts };
}

/**
 * All non-overlapping occurrences of `query` in `text`, case-insensitively.
 * `toLowerCase` is effectively length-preserving for the Latin/German text in
 * these reports, so offsets stay aligned with the original string.
 */
export function findMatches(text: string, query: string): TextMatch[] {
    const needle = query.trim().toLowerCase();
    if (!needle) return [];
    const hay = text.toLowerCase();
    const matches: TextMatch[] = [];
    let from = 0;
    for (;;) {
        const start = hay.indexOf(needle, from);
        if (start === -1) break;
        matches.push({ start, end: start + needle.length });
        from = start + needle.length;
    }
    return matches;
}

/**
 * Split a match into the per-item slices it covers, so the painter can build one
 * DOM range per text item. `starts` comes from {@link joinTextItems}.
 */
export function matchItemRanges(match: TextMatch, starts: number[]): ItemRange[] {
    const ranges: ItemRange[] = [];
    for (let i = 0; i < starts.length - 1; i++) {
        const itemStart = starts[i];
        const itemEnd = starts[i + 1];
        if (itemEnd <= match.start) continue;
        if (itemStart >= match.end) break;
        ranges.push({
            itemIndex: i,
            from: Math.max(match.start, itemStart) - itemStart,
            to: Math.min(match.end, itemEnd) - itemStart,
        });
    }
    return ranges;
}

/**
 * FTS snippets from `/api/search` mark matched terms with `>>…<<`. Split a
 * snippet into plain/marked segments so the row can highlight matches without
 * `v-html` (the backend text is untrusted PDF content).
 */
export interface SnippetSegment {
    text: string;
    mark: boolean;
}

const MARK_RE = /(>>.*?<<)/g;

export function snippetSegments(snippet: string | null | undefined): SnippetSegment[] {
    if (!snippet) return [];
    const out: SnippetSegment[] = [];
    for (const part of snippet.split(MARK_RE)) {
        if (!part) continue;
        if (part.startsWith(">>") && part.endsWith("<<")) {
            out.push({ text: part.slice(2, -2), mark: true });
        } else {
            out.push({ text: part, mark: false });
        }
    }
    return out;
}

const ELLIPSIS = "…";

/** The last `max` characters of `text`, cut at a word boundary. */
function tail(text: string, max: number): string {
    if (text.length <= max) return text;
    const cut = text.slice(text.length - max);
    const space = cut.search(/\s/);
    return space >= 0 && space < cut.length - 1 ? cut.slice(space + 1) : cut;
}

/** The first `max` characters of `text`, cut at a word boundary. */
function head(text: string, max: number): string {
    if (text.length <= max) return text;
    const cut = text.slice(0, max);
    const space = cut.lastIndexOf(" ");
    return space > 0 ? cut.slice(0, space) : cut;
}

/**
 * A snippet fitted to one line of a result row (2026-10-30): the row truncates
 * at its end, so what stood before the first match and between two matches
 * decided whether the matches were on screen at all — a long lead-in pushed
 * them past the edge. The lead-in keeps a few words before the first match
 * behind an ellipsis, a long stretch between two matches keeps a few words on
 * either side around one, and the end is left to the row's own truncation.
 *
 * `lead` and `gap` are characters of context kept; the words themselves are
 * never cut in half. A snippet without a match is left as it is.
 */
export function fitSnippet(
    segments: readonly SnippetSegment[],
    { lead = 24, gap = 14 }: { lead?: number; gap?: number } = {},
): SnippetSegment[] {
    const first = segments.findIndex((s) => s.mark);
    if (first < 0) return [...segments];
    let last = -1;
    segments.forEach((s, i) => { if (s.mark) last = i; });
    const out: SnippetSegment[] = [];
    segments.forEach((seg, i) => {
        if (seg.mark) {
            out.push(seg);
            return;
        }
        // An ellipsis the source already put at an edge counts as text to cut.
        const text = seg.text;
        if (i < first) {
            const plain = text.replace(/^\s*…\s*/, "");
            const kept = tail(plain, lead);
            out.push({
                text: kept.length < plain.length || plain !== text
                    ? `${ELLIPSIS} ${kept.trimStart()}` : text,
                mark: false,
            });
        } else if (i < last && text.length > gap * 2 + 3) {
            const before = head(text, gap);
            const after = tail(text, gap);
            out.push({ text: `${before} ${ELLIPSIS} ${after.trimStart()}`, mark: false });
        } else {
            out.push(seg);
        }
    });
    return out;
}

/**
 * A page-level hit whose only "match" is the filename carries the pseudo-marker
 * `>>Match in filename<<` — not a real page-text find (CLAUDE.md: those cannot
 * be highlighted in the PDF). Such a snippet is not worth showing.
 */
export function isFilenameOnlySnippet(snippet: string | null | undefined): boolean {
    return (snippet ?? "").trim().startsWith(">>Match in filename<<");
}

function escapeRegExp(s: string): string {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * The searchable terms of a query, for client-side highlighting: quotes dropped,
 * leading/trailing `*` wildcards stripped (`schweiß*`, `*naht*` both highlight
 * the stem), tokens shorter than two chars ignored. Longest first so a compound
 * term wins over a prefix of it when both would match at the same spot.
 */
export function queryTerms(query: string | null | undefined): string[] {
    const terms = (query ?? "")
        .split(/\s+/)
        .map((t) => t.replace(/["']/g, "").replace(/^\*+|\*+$/g, "").trim())
        .filter((t) => t.length >= 2);
    return [...new Set(terms)].sort((a, b) => b.length - a.length);
}

/**
 * Split arbitrary text (a filename, a title) into plain/marked segments so the
 * query's terms can be highlighted without `v-html` — the same shape as
 * {@link snippetSegments}, but the marks come from the client-side query rather
 * than the backend's `>>…<<` markers.
 */
export function highlightQuery(
    text: string | null | undefined,
    query: string | null | undefined,
): SnippetSegment[] {
    const value = text ?? "";
    const terms = queryTerms(query);
    if (!value || !terms.length) return value ? [{ text: value, mark: false }] : [];
    const re = new RegExp(`(${terms.map(escapeRegExp).join("|")})`, "gi");
    const lower = new Set(terms.map((t) => t.toLowerCase()));
    const out: SnippetSegment[] = [];
    // A capturing split alternates plain text with the exact matched term, so a
    // segment is a match iff its (lower-cased) text is one of the query terms.
    for (const part of value.split(re)) {
        if (!part) continue;
        out.push({ text: part, mark: lower.has(part.toLowerCase()) });
    }
    return out;
}

/**
 * The distinct matched terms (`>>…<<`) across a set of page hits, for the PDF
 * viewer's client-side highlight (painted over the text layer). The filename-only
 * pseudo-marker is not a page-text find and is excluded.
 */
export function collectSnippetTerms(snippets: readonly (string | null | undefined)[]): string[] {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const snippet of snippets) {
        for (const seg of snippetSegments(snippet)) {
            if (!seg.mark) continue;
            const term = seg.text.trim();
            const key = term.toLowerCase();
            if (!term || key === "match in filename" || seen.has(key)) continue;
            seen.add(key);
            out.push(term);
        }
    }
    return out;
}

/**
 * Turning a selection in the text layer into something worth quoting.
 *
 * Pure and tested, because both halves are about what a MODEL reads. A passage
 * pasted with its column breaks intact reads to a language model like broken
 * prose, and a passage cut mid-word reads like a transcription error — neither
 * failure shows up in a screenshot, and both change the answer.
 *
 * The host has the same cleaning for quoting out of the chat (`lib/quotes`).
 * It is not shared and could not be: `@mpa/app` is private, a plugin has no
 * more access to it than a third party does. What is duplicated here is the
 * part that is about a PDF text layer specifically — which is the half that
 * belongs with the viewer anyway.
 */

/** Longest passage kept; a longer selection is cut at a word boundary.
 *  Generous enough for a full page of prose, short of pasting a chapter into
 *  the context — and the same cap the host applies to a chat quote, so a person
 *  does not learn two different limits. */
export const MAX_QUOTE_CHARS = 2000;

/**
 * A text-layer selection as one readable paragraph.
 *
 * The layer breaks every line, and German reports hyphenate across them, so
 * line breaks are JOINED rather than kept and `Zug-\nfestigkeit` becomes
 * `Zugfestigkeit`. Soft hyphens go entirely: they are invisible on screen and
 * would arrive in the prompt as a word nobody can search for.
 */
export function cleanPdfSelection(raw: string): string {
    return cap(
        raw
            .replace(/­/g, "")
            .replace(/(\p{Ll})-[ \t]*\n[ \t]*(\p{Ll})/gu, "$1$2")
            .replace(/[ \t]*\n[ \t]*/g, " ")
            .replace(/[ \t]{2,}/g, " ")
            .trim(),
    );
}

/** Cut over-long text at a word boundary near the cap. */
function cap(text: string): string {
    if (text.length <= MAX_QUOTE_CHARS) return text;
    const cut = text.slice(0, MAX_QUOTE_CHARS);
    const space = cut.lastIndexOf(" ");
    return `${(space > MAX_QUOTE_CHARS * 0.6 ? cut.slice(0, space) : cut).trimEnd()} […]`;
}

/**
 * Which page a DOM node sits on, from the `data-page` the page component
 * stamps on itself.
 *
 * This is the whole value of quoting out of a report: the agent gets the
 * passage AND the page it has to cite. A quote that could not say where it came
 * from would be worth nothing to the MPA, whose answers are only usable with a
 * page-exact reference.
 */
export function pageOfNode(node: Node): number | null {
    const el = node instanceof HTMLElement ? node : node.parentElement;
    const n = Number(el?.closest<HTMLElement>("[data-page]")?.dataset.page);
    return Number.isFinite(n) && n > 0 ? n : null;
}

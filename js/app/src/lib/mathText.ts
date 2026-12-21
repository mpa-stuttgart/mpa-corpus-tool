/**
 * The words of a rendered stretch of an answer, with its formulas read as the
 * TeX they were written in.
 *
 * KaTeX draws each formula twice — MathML for a screen reader (with the TeX in
 * an `<annotation>`) and HTML for the eye — so the plain text of a range over
 * `$R_{p0,2}$` is "Rp0,2R_{p0,2}Rp0,2​": the formula three times over, with a
 * zero-width space. A claim sent to `/api/evidence` or a quote dragged into the
 * composer would carry that. Here each formula is read once, as its source.
 * (Ctrl+C is the same problem; `katex/contrib/copy-tex`, loaded in `main.ts`,
 * answers it for the clipboard with the same reading.)
 */

/** Formula delimiters to put around the TeX: none for a claim, which is
 *  prose, `$`/`$$` for a quote, which is Markdown again in the composer. */
export interface Delimiters {
    inline: [string, string];
    display: [string, string];
}

export const NO_DELIMITERS: Delimiters = { inline: ["", ""], display: ["", ""] };
export const DOLLARS: Delimiters = { inline: ["$", "$"], display: ["$$", "$$"] };

function closestKatex(node: Node): Element | null {
    const element = node instanceof Element ? node : node.parentElement;
    return element?.closest(".katex") ?? null;
}

/**
 * The text of `range`, every formula in it as its TeX within `delimiters` —
 * or null when the range holds no formula (the caller's plain text is right
 * then) or is no DOM range at all. A range that starts or ends inside a
 * formula takes the whole formula: half a formula has no source.
 */
export function mathAwareText(range: Range, delimiters: Delimiters): string | null {
    if (typeof range.cloneRange !== "function") return null;
    const whole = range.cloneRange();
    const start = closestKatex(whole.startContainer);
    if (start) whole.setStartBefore(start);
    const end = closestKatex(whole.endContainer);
    if (end) whole.setEndAfter(end);
    const fragment = whole.cloneContents();
    if (!fragment.querySelector(".katex-mathml")) return null;
    for (const drawn of fragment.querySelectorAll(".katex-mathml + .katex-html")) drawn.remove();
    for (const mathml of fragment.querySelectorAll(".katex-mathml")) {
        const tex = mathml.querySelector("annotation")?.textContent ?? "";
        const [open, close] = mathml.closest(".katex-display")
            ? delimiters.display
            : delimiters.inline;
        mathml.replaceWith(document.createTextNode(open + tex + close));
    }
    return fragment.textContent ?? "";
}

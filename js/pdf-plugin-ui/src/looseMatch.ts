/**
 * Substring search that ignores what the two sides could never agree on:
 * whitespace and hyphenation.
 *
 * It exists because the texts matched here were never written to line up
 * character for character. A PDF text layer concatenates its items without any
 * separator ("betrug480 MPa") and German reports hyphenate across line breaks
 * ("Zug-festigkeit"), while a quoted passage was cleaned for reading — lines
 * joined, hyphenation repaired (see lib/quotes). An exact search between the two
 * finds nothing; a search over their letters finds the passage.
 *
 * Offsets come back in the *original* string, so a caller can go on working with
 * the untouched text (the PDF painter maps them onto text items, the chat jump
 * onto DOM text nodes).
 */

/** A match as a half-open character range `[start, end)` in the original text. */
export interface LooseMatch {
    start: number;
    end: number;
}

/** Characters that carry no meaning for the comparison: whitespace, every
 *  flavour of hyphen or dash a line break may have left behind, and every
 *  flavour of quotation mark — a text layer keeps the typographic „…“ a
 *  reading may have straightened, and the other way round. */
const SKIP = /[\s­‐-―−\-"'‚-‟‘’«»‹›]/;

/** Accents a text layer may set as a character of their own before the
 *  letter (LaTeX writes `Pr¨ufung`), as the combining mark they stand for. */
const SPACING_ACCENT: Record<string, string> = {
    "\u00A8": "\u0308", "\u00B4": "\u0301", "\u02C6": "\u0302", "\u02DC": "\u0303",
    "\u02DA": "\u030A", "\u02C7": "\u030C", "\u02D8": "\u0306", "\u00AF": "\u0304",
    "\u02D9": "\u0307", "\u02DD": "\u030B", "`": "\u0300", "^": "\u0302", "~": "\u0303",
};
/** Accents set after their letter (LaTeX's `c¸` for ç). */
const TRAILING_ACCENT: Record<string, string> = { "\u00B8": "\u0327", "\u02DB": "\u0328" };
/** The letter an accent is drawn on, where it is not the letter itself. */
const DOTLESS: Record<string, string> = { "ı": "i", "ȷ": "j" };
/** One character, one spelling — what NFKC leaves apart and the stored text
 *  has folded (`mpa_corpus.spelling.LOOKALIKES`). */
const LOOKALIKE: Record<string, string> = { "∆": "Δ", "ɛ": "ε" };
const MARK = /\p{M}/u;
const LETTER = /\p{L}/u;
/** Adobe's Symbol encoding from position 0x20, NUL where it names nothing a
 *  search can use: a Word-made PDF writes σ as the private-use U+F073, which
 *  the stored text spells σ (`mpa_corpus.spelling.SYMBOL`, held equal by
 *  `test_text_is_spelled_one_way.py`). */
export const SYMBOL = " !∀#∃%&∋()∗+,−./0123456789:;<=>?≅ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_\u0000αβχδεφγηιϕκλμνοπθρστυϖωξψζ{|}∼\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000€ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…⏐⎯↵ℵℑℜ℘⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇®©™∏√⋅¬∧∨⇔⇐⇑⇒⇓◊⟨®©™∑⎛⎜⎝⎡⎢⎣⎧⎨⎩⎪\u0000⟩∫⌠⎮⌡⎞⎟⎠⎤⎥⎦⎫⎬⎭\u0000";
/** One character as the stored text spells it. */
function folded(ch: string): string {
    const code = ch.charCodeAt(0);
    if (code >= 0xf020 && code <= 0xf0ff) {
        const symbol = SYMBOL[code - 0xf020];
        if (symbol && symbol !== "\u0000") return symbol;
    }
    return LOOKALIKE[ch] ?? ch;
}

/**
 * The character at `i` with the marks that belong to it, and the index after
 * them. Compared one code unit at a time, a decomposed `u` + U+0308 never met
 * the `ü` of the other side (2026-12-09): a letter takes the combining marks
 * that follow it, a spacing accent the letter after it (on a dotless ı, the
 * i), a cedilla the letter before it, so that NFKC composes the pair.
 */
function clusterAt(text: string, i: number): [string, number] {
    let cluster = folded(text[i]);
    let j = i + 1;
    const accent = SPACING_ACCENT[cluster];
    if (accent && j < text.length && LETTER.test(text[j])) {
        cluster = (DOTLESS[text[j]] ?? text[j]) + accent;
        j++;
    } else if (j < text.length && TRAILING_ACCENT[text[j]] && LETTER.test(cluster)) {
        cluster += TRAILING_ACCENT[text[j]];
        j++;
    }
    while (j < text.length && MARK.test(text[j])) cluster += text[j++];
    return [cluster, j];
}

/**
 * The comparable form of `text` — compatibility-normalised, lowercased,
 * without skippable characters — plus, per character of that form, the index
 * it came from in `text` and the index after its cluster. (Neither
 * `normalize` nor `toLowerCase` is length-preserving for every character, so
 * the map is built per produced character rather than assumed 1:1.)
 */
export function normalizeLoose(text: string): { norm: string; map: number[]; ends: number[] } {
    const map: number[] = [];
    const ends: number[] = [];
    let norm = "";
    for (let i = 0; i < text.length; ) {
        if (SKIP.test(text[i])) {
            i++;
            continue;
        }
        const [cluster, next] = clusterAt(text, i);
        // NFKC: a text layer keeps the ligature "ﬁ" that a reading spells
        // "fi", and a decomposed umlaut its two parts; both must compare equal.
        const low = cluster.normalize("NFKC").toLowerCase();
        norm += low;
        for (let k = 0; k < low.length; k++) {
            map.push(i);
            ends.push(next);
        }
        i = next;
    }
    return { norm, map, ends };
}

/**
 * Every non-overlapping occurrence of `needle` in `text`, compared loosely. A
 * match spans from the first to the last matching character in the original —
 * the whitespace it skipped over is inside the range, which is what a highlight
 * wants.
 *
 * A needle that normalizes to almost nothing (punctuation, a single letter)
 * is refused rather than painted all over the page.
 */
export function findLoose(text: string, needle: string): LooseMatch[] {
    const { norm: pin } = normalizeLoose(needle);
    if (pin.length < 3) return [];
    const { norm: hay, map, ends } = normalizeLoose(text);
    const matches: LooseMatch[] = [];
    let from = 0;
    for (;;) {
        const at = hay.indexOf(pin, from);
        if (at === -1) break;
        matches.push({ start: map[at], end: ends[at + pin.length - 1] });
        from = at + pin.length;
    }
    return matches;
}

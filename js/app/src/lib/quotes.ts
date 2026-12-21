/**
 * Quotes: a passage the user selected somewhere in the app and handed to the
 * agent as context.
 *
 * A quote is *not* a document reference (see lib/references): a reference points
 * at a whole report and is resolved by the agent's own tools, a quote carries the
 * text itself — a paragraph out of a report page, a cell range out of a
 * spreadsheet, or a sentence out of an earlier answer the user wants to dig
 * into.
 *
 * Wire format. A quote travels inside the prompt text, as a marked blockquote in
 * front of the question:
 *
 *     > [Zitat · 1998-0421.pdf, S. 12]
 *     > Die Zugfestigkeit betrug 480 MPa.
 *
 *     Was bedeutet das für die Schweißnaht?
 *
 * so it needs no field of its own anywhere: it goes out with the turn, is stored
 * with the turn, and comes back with a reopened chat — while the UI parses the
 * block back out ({@link parseQuotes}) and shows it as a collapsed chip instead
 * of a wall of quoted text. The source label is part of the text on purpose: an
 * answer about a passage has to be able to cite the page it came from.
 */

import type { ItemAddress } from "./citations";

/** Marker word of a quote header. The first is what we write (the corpus and the
 *  prompts are German); both are accepted when parsing, so a quote added in one
 *  UI language still renders as a chip in the other. */
const MARKERS = ["Zitat", "Quote"] as const;

/** Separator between the marker and the source label. */
const DOT = "·";

const HEADER = new RegExp(`^>[ \\t]*\\[(?:${MARKERS.join("|")})[ \\t]*${DOT}[ \\t]*(.+)\\]$`);

/** Longest passage kept; a longer selection is cut at a word boundary. Generous
 *  enough for a full page of prose, short of pasting a whole chapter into
 *  the context. */
export const MAX_QUOTE_CHARS = 2000;

/** Where a quote came from. `file`/`address` let the chip open the passage
 *  again; `label` is what the model reads. */
export interface QuoteSource {
    /** Where the passage was picked up. There were three, and one of them was
     *  the built-in PDF reader — since that reader became the PDF plugin's,
     *  every viewer quotes as `viewer` and cleans its own selection, because
     *  how a text layer breaks lines is a property of the format. */
    kind: "chat" | "viewer" | "upload";
    /** Human-readable origin, e.g. "1998-0421.pdf, S. 12" — goes into the text.
     *  Where it sits is said by the type that owns the address, so a sheet
     *  reads "Blatt Kosten" and not a page number it does not have. */
    label: string;
    /** The file the passage is in, by name — what a citation has always named
     *  and what the chip shows. */
    file?: string;
    /** Where the passage sits, IN WORDS — the same string the sources list
     *  shows for the same place, rendered by the type that owns it. It was a
     *  1-based page, kept beside the address "because everything page-shaped
     *  in the UI still reads it", and nothing is page-shaped any more. */
    place?: string;
    /** What was quoted, as an address: file, generation, item, locator. The
     *  chip opens THIS where it has one, so a quote out of a viewer of any
     *  kind lands where it came from. */
    address?: ItemAddress;
}

/** A selected passage plus its origin. */
export interface Quote extends QuoteSource {
    text: string;
}

/** A quote parsed back out of a sent prompt. Only the label survives the round
 *  trip as structure — where the quote came from is read back out of it by
 *  {@link quoteTarget}. */
export interface ParsedQuote {
    label: string;
    text: string;
}

/** A selection out of the chat: paragraphs are meaningful there, so only runs of
 *  blank lines and stray spacing are collapsed. */
export function cleanChatSelection(raw: string): string {
    return cap(
        raw
            .replace(/[ \t]{2,}/g, " ")
            .replace(/[ \t]*\n[ \t]*/g, "\n")
            .replace(/\n{3,}/g, "\n\n")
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

/** The wire block of a single quote (header line + `>`-prefixed passage). */
export function quoteBlock(quote: Quote): string {
    const body = quote.text
        .split("\n")
        .map((line) => (line ? `> ${line}` : ">"))
        .join("\n");
    return `> [${MARKERS[0]} ${DOT} ${quote.label}]\n${body}`;
}

/**
 * The text that actually goes out: the quote blocks, then the typed question.
 * Without quotes the prompt is passed through untouched, so an ordinary turn is
 * byte-for-byte what it always was.
 */
export function composeQuotedPrompt(text: string, quotes: readonly Quote[]): string {
    if (!quotes.length) return text;
    const head = quotes.map(quoteBlock).join("\n\n");
    const body = text.trim();
    return body ? `${head}\n\n${body}` : head;
}

/**
 * Split a sent prompt back into its leading quotes and the question below them.
 * Only a run of quote blocks at the very start is recognised — a `>` quotation
 * the user typed themselves further down stays part of the body.
 */
export function parseQuotes(text: string): { quotes: ParsedQuote[]; body: string } {
    const lines = text.split("\n");
    const quotes: ParsedQuote[] = [];
    let i = 0;
    while (i < lines.length) {
        const header = HEADER.exec(lines[i]);
        if (!header) break;
        i++;
        const body: string[] = [];
        while (i < lines.length && lines[i].startsWith(">")) {
            body.push(lines[i].replace(/^>[ \t]?/, ""));
            i++;
        }
        quotes.push({ label: header[1].trim(), text: body.join("\n").trim() });
        // Blank lines between this block and the next one (or the question).
        while (i < lines.length && lines[i].trim() === "") i++;
    }
    return quotes.length ? { quotes, body: lines.slice(i).join("\n") } : { quotes: [], body: text };
}

/**
 * The file and page behind a quote label, so a quote in a sent message can be
 * clicked back to where it came from.
 *
 * The label is all that survives the wire format, and it was built from the
 * file name and where the passage sits ("1998-0421.pdf, S. 12"), both of which
 * are language-independent. A chat quote ("Antwort des Agenten") carries no
 * file and yields null.
 *
 * The file name is recognised by having an EXTENSION, not by having `.pdf`.
 * The greedy `.pdf` this used to match was written when every quotable thing
 * in the corpus was a report — it silently returned null for a quote out of a
 * spreadsheet or a picture, so those chips were the only ones that did not
 * open. A page number is read where the label has one after the name; a label
 * that says "Blatt Kosten" yields the file and no page, which is the honest
 * answer and opens the file at its start.
 */
export function quoteTarget(label: string): { file: string } | null {
    // Greedy up to the last extension-looking suffix: report names contain
    // digits themselves, so anything after the name is the place.
    //
    // The FILE and no more. This used to read a page number back out of the
    // label as well, which worked for as long as every label ended in one —
    // "Blatt Kosten" has no number, "Folie 4" has one that is not a page, and
    // a label is a sentence for a person rather than an address. Once a quote
    // has been sent, its address is gone with the structure; the report is
    // what honestly survives a round trip through prompt text.
    const match = /^(.*\.[A-Za-z0-9]{1,8})/.exec(label.trim());
    return match ? { file: match[1] } : null;
}

/**
 * The passage cut into pieces the reader can highlight.
 *
 * Sentence by sentence rather than in one go: a quote may span a page break, and
 * a page only carries the part that is on it — with the whole passage as a
 * single term, such a quote would light up nothing at all. Fragments too short
 * to be distinctive are dropped, so a highlight marks the passage and not every
 * "und" on the page.
 */
export function quoteHighlightTerms(text: string, max = 12): string[] {
    const parts = text
        .split(/(?<=[.!?:;])\s+|\n+/)
        .map((part) => part.trim())
        .filter((part) => part.length >= 16);
    if (!parts.length) {
        const whole = text.trim();
        return whole.length >= 3 ? [whole] : [];
    }
    return parts.slice(0, max);
}

/** Two quotes are the same context twice when they carry the same passage from
 *  the same place — used to keep a double click from stacking duplicates. */
export function sameQuote(a: Quote, b: Quote): boolean {
    return a.text === b.text && a.label === b.label;
}

/** One-line preview of a passage for a chip (never longer than `max`). */
export function quotePreview(text: string, max = 140): string {
    const flat = text.replace(/\s+/g, " ").trim();
    return flat.length > max ? `${flat.slice(0, max - 1).trimEnd()}…` : flat;
}

/**
 * Bytes to lines, the way the plugin reads them (`mpa_plaintext_plugin.divide`).
 *
 * The reader never holds a whole file: it is handed byte RANGES, and has to
 * read each one exactly as the divider read the file — or a cited "lines
 * 120–158" would be drawn as other lines than the ones that were indexed. So
 * the rules are the plugin's, repeated here and tested against the same cases:
 *
 *   * a byte order mark decides (UTF-8, UTF-16 LE, UTF-16 BE);
 *   * without one, the first `SNIFF_BYTES` with NULs on one side of the code
 *     units only are UTF-16 (`utf16Of`, the plugin's `utf16_without_bom`);
 *   * without one, bytes that are valid UTF-8 are UTF-8, anything else is
 *     Windows-1252 — and the browser's decoder reads that encoding's five
 *     undefined bytes as the C1 controls the plugin reads them as;
 *   * `\r\n`, `\r` and `\n` each end one line, as in every editor.
 *
 * One difference is unavoidable: the plugin decided UTF-8 against Windows-1252
 * over the WHOLE file, this reader decides it per range it has seen. The two
 * disagree only for a Windows-1252 file whose shown ranges happen to be valid
 * UTF-8 with a non-ASCII byte in them, which takes text that already was
 * mojibake; once a range is not UTF-8, the whole file is read as Windows-1252
 * from then on (`Decoder`).
 */

export type Encoding = "utf-8" | "utf-16le" | "utf-16be" | "windows-1252";

/** The encoding a byte order mark announces, and how many bytes it takes. */
export function bomOf(head: Uint8Array): { encoding: Encoding; offset: number } | null {
    if (head[0] === 0xef && head[1] === 0xbb && head[2] === 0xbf) {
        return { encoding: "utf-8", offset: 3 };
    }
    if (head[0] === 0xff && head[1] === 0xfe) return { encoding: "utf-16le", offset: 2 };
    if (head[0] === 0xfe && head[1] === 0xff) return { encoding: "utf-16be", offset: 2 };
    return null;
}

/** How much of a file's head `utf16Of` looks at — the plugin's
 *  `SNIFF_BYTES`, so both read the same bytes. */
export const SNIFF_BYTES = 4096;

/**
 * UTF-16 without a byte order mark, told by its NULs: text of the Latin
 * scripts has a zero high byte in nearly every code unit, so at least half of
 * the code units carry a NUL on one side (the odd bytes for little-endian)
 * and at most a tenth as many on the other. The plugin's rule
 * (`utf16_without_bom`), over the same `SNIFF_BYTES`.
 */
export function utf16Of(head: Uint8Array): Encoding | null {
    const length = Math.min(head.length, SNIFF_BYTES) & ~1;
    const units = length / 2;
    if (!units) return null;
    let even = 0;
    let odd = 0;
    for (let i = 0; i < length; i++) {
        if (head[i] === 0) {
            if (i % 2) odd++;
            else even++;
        }
    }
    if (2 * odd >= units && 10 * even <= odd) return "utf-16le";
    if (2 * even >= units && 10 * odd <= even) return "utf-16be";
    return null;
}

/** Bytes per code unit — where a line break may stand. */
export function unitOf(encoding: Encoding | null): number {
    return encoding === "utf-16le" || encoding === "utf-16be" ? 2 : 1;
}

/**
 * Reads ranges of one file. The encoding is the BOM's when there is one;
 * otherwise UTF-8 until a range is not, and Windows-1252 from then on — the
 * reader asks `changed` and decodes again what it holds.
 */
export class Decoder {
    encoding: Encoding | null;
    /** Whether the encoding was guessed rather than announced by a BOM. */
    private readonly sniffing: boolean;
    /** Bumped when a guess turns out wrong — what the reader holds was
     *  decoded under the old one. */
    generation = 0;

    constructor(bom: Encoding | null) {
        this.encoding = bom;
        this.sniffing = bom === null;
    }

    decode(bytes: Uint8Array): string {
        if (this.encoding && !(this.sniffing && this.encoding === "utf-8")) {
            return new TextDecoder(this.encoding, { ignoreBOM: true }).decode(bytes);
        }
        try {
            const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })
                .decode(bytes);
            this.encoding = "utf-8";
            return text;
        } catch {
            if (this.encoding === "utf-8") this.generation++;
            this.encoding = "windows-1252";
            return new TextDecoder("windows-1252", { ignoreBOM: true }).decode(bytes);
        }
    }
}

const BREAK = /\r\n|\r|\n/;

/** The lines of a decoded range. A range that ends with a line break has no
 *  empty line after it, as in the plugin. */
export function splitLines(text: string): string[] {
    if (!text) return [];
    const lines = text.split(BREAK);
    if (lines.length > 1 && lines[lines.length - 1] === "" && /[\r\n]$/.test(text)) {
        lines.pop();
    }
    return lines;
}

/** How many line breaks a decoded text holds. */
export function breaksIn(text: string): number {
    let n = 0;
    for (let i = 0; i < text.length; i++) {
        const c = text.charCodeAt(i);
        if (c === 10) n++;
        else if (c === 13) {
            n++;
            if (text.charCodeAt(i + 1) === 10) i++;
        }
    }
    return n;
}

/** The bytes `text` takes in `encoding`. A JavaScript string counts UTF-16
 *  code units, which is exactly UTF-16's byte count halved, and one
 *  Windows-1252 character is one byte. */
export function byteLength(text: string, encoding: Encoding | null): number {
    if (encoding === "utf-16le" || encoding === "utf-16be") return text.length * 2;
    if (encoding === "windows-1252") return text.length;
    return new TextEncoder().encode(text).length;
}

/**
 * Where a chunk read from the middle of a file may end: just after its last
 * line break, so that no line is cut and no character either. A `\r` as the
 * very last byte is not taken — the `\n` that may follow it is in the next
 * chunk, and cutting between them would count one line twice. -1 for none.
 */
export function lastBreak(bytes: Uint8Array, encoding: Encoding | null): number {
    const unit = unitOf(encoding);
    const end = bytes.length - (bytes.length % unit);
    for (let i = end - unit; i >= 0; i -= unit) {
        const code = unit === 1 ? bytes[i]
            : encoding === "utf-16le" ? (bytes[i] | (bytes[i + 1] << 8))
                : ((bytes[i] << 8) | bytes[i + 1]);
        if (code === 10) return i + unit;
        if (code === 13 && i + unit < end) return i + unit;
    }
    return -1;
}

/**
 * Where a chunk without any line break may end without cutting a character:
 * before a UTF-8 continuation byte, at an even byte in UTF-16 and not between
 * the two halves of a surrogate pair.
 */
export function characterEnd(bytes: Uint8Array, encoding: Encoding | null): number {
    let end = bytes.length;
    if (encoding === "utf-16le" || encoding === "utf-16be") {
        end -= end % 2;
        if (end >= 2) {
            const code = encoding === "utf-16le"
                ? (bytes[end - 2] | (bytes[end - 1] << 8))
                : ((bytes[end - 2] << 8) | bytes[end - 1]);
            if (code >= 0xd800 && code <= 0xdbff) end -= 2;
        }
        return end;
    }
    if (encoding === "windows-1252") return end;
    // UTF-8 (or not known yet): back off to the lead byte of the last
    // character and drop it if it is incomplete.
    let lead = end - 1;
    while (lead > 0 && end - lead < 4 && (bytes[lead] & 0xc0) === 0x80) lead--;
    if (lead < 0) return end;
    const b = bytes[lead];
    const width = b >= 0xf0 ? 4 : b >= 0xe0 ? 3 : b >= 0xc0 ? 2 : 1;
    return lead + width > end ? lead : end;
}

/**
 * Where a Markdown chunk read from the start of a file is better cut: after
 * its last blank line, when that is in its second half — a paragraph or a
 * code block cut in two renders as two broken ones. The length is in
 * characters of `text`; the caller turns it into bytes (`byteLength`).
 */
export function paragraphEnd(text: string): number {
    let at = -1;
    for (const found of text.matchAll(BLANK_LINE)) at = found.index + found[0].length;
    return at >= text.length / 2 ? at : text.length;
}

const BLANK_LINE = /(?:\r\n|\r|\n)[ \t]*(?:\r\n|\r|\n)/g;

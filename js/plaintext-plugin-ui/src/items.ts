/**
 * What the sections of a text file are, once they have come back over the
 * host's API, and how the reader reads them a range at a time.
 *
 * Pure on purpose, and tested: everything here decides what a person reads
 * ("Z. 120–158") or which bytes the browser asks for, and neither wants a
 * mounted component to be checked.
 */

export const TEXT = "text/plain";
export const MARKDOWN = "text/markdown";

/** The media types the manifest claims — the same list, for the same reason
 *  as every first-party viewer's: a viewer offered for a format the plugin
 *  cannot read is an empty frame with a spinner in it. */
export const MEDIA_TYPES = [TEXT, MARKDOWN] as const;

const MARKDOWN_TYPES = new Set([MARKDOWN, "text/x-markdown"]);

/** Whether a file is drawn as Markdown: by the media type it is recorded
 *  under — the same fact the plugin divides by — and by its name where the
 *  type says nothing more than "text". */
export function isMarkdown(mediaType: string, name = ""): boolean {
    const kind = mediaType.split(";")[0].trim().toLowerCase();
    if (MARKDOWN_TYPES.has(kind)) return true;
    return kind !== TEXT && /\.(md|markdown)$/i.test(name);
}

/** This plugin's part type, namespaced by the id the deployment registered
 *  the plugin under. */
export function sectionType(pluginId: string): string {
    return `${pluginId}/section`;
}

/** One section as the host lists it (`GET /api/files/{id}/items`), without
 *  its text: a file of several hundred megabytes has as many megabytes of it,
 *  and the reader reads what it shows from the file, by range. */
export interface SectionItem {
    id: number;
    type: string;
    ordinal: number;
    locator?: Record<string, unknown> | null;
}

/** A section's address, read back out of its locator. */
export interface Section {
    id?: number;
    type?: string;
    locator?: Record<string, unknown>;
    number: number;
    firstLine: number;
    lastLine: number;
    /** Byte range `[start, end)` in the file. */
    start: number;
    end: number;
}

function int(value: unknown): number | null {
    const n = typeof value === "number" ? value : Number(value);
    return Number.isInteger(n) && n >= 0 ? n : null;
}

/** The address a locator names, or null when it is not one of ours. */
export function addressOf(locator: Record<string, unknown> | null | undefined):
        Omit<Section, "id" | "type" | "locator"> | null {
    if (!locator) return null;
    const number = int(locator.section_no);
    const firstLine = int(locator.first_line);
    const lastLine = int(locator.last_line);
    const start = int(locator.start);
    const end = int(locator.end);
    if (number === null || firstLine === null || lastLine === null
        || start === null || end === null || end < start || lastLine < firstLine
        || firstLine < 1) {
        return null;
    }
    return { number, firstLine, lastLine, start, end };
}

/** The sections of a listing, in file order; anything without a readable
 *  address is left out rather than guessed at. */
export function sectionsOf(items: readonly SectionItem[]): Section[] {
    const found: Section[] = [];
    for (const item of items) {
        const address = addressOf(item.locator);
        if (address) found.push({ id: item.id, type: item.type, locator: item.locator ?? {}, ...address });
    }
    return found.sort((a, b) => a.start - b.start);
}

/** How a citation into a section reads — the manifest's label template,
 *  said again here because the host lists citations with the viewer's word
 *  where it has one. */
export function sectionLabel(locator: Record<string, unknown> | null | undefined,
                             locale: string): string | undefined {
    const address = addressOf(locator);
    if (!address) return undefined;
    const { firstLine, lastLine } = address;
    return locale.startsWith("de") ? `Z. ${firstLine}–${lastLine}`
        : `lines ${firstLine}–${lastLine}`;
}

/** Where the parts of a file are, asked for by type and WITHOUT text. */
export function itemsUrl(fileId: number, type: string): string {
    return `/api/files/${fileId}/items?type=${encodeURIComponent(type)}`;
}

// --- reading by range ---------------------------------------------------------

/** A run of sections fetched as one range. */
export interface Chunk {
    /** Index of its first and last section. */
    from: number;
    to: number;
    start: number;
    end: number;
}

/** Bytes per range the reader asks for. A few thousand lines: enough that
 *  scrolling does not wait at every screen, small enough that a cited place
 *  deep in a large file is drawn at once. */
export const CHUNK_BYTES = 48 * 1024;

/** Whether a section starts a line of its own. A line longer than a section is
 *  divided into pieces that share its number; a range starting at the second
 *  piece would draw half a line as if it were a whole one. */
function startsALine(sections: readonly Section[], i: number): boolean {
    return i === 0 || sections[i].firstLine > sections[i - 1].lastLine;
}

/**
 * The sections, grouped into ranges of about `maxBytes` — each range starting
 * where a line starts. The bytes between two sections are blank lines (the
 * plugin puts every other line into a section), so a range from one section's
 * start to another's end holds everything between them.
 */
export function chunksOf(sections: readonly Section[], maxBytes = CHUNK_BYTES): Chunk[] {
    const chunks: Chunk[] = [];
    let from = 0;
    for (let i = 1; i <= sections.length; i++) {
        const done = i === sections.length
            || (startsALine(sections, i) && sections[i].end - sections[from].start > maxBytes);
        if (!done) continue;
        chunks.push({ from, to: i - 1, start: sections[from].start, end: sections[i - 1].end });
        from = i;
    }
    return chunks;
}

/** The chunk that holds `line`, by the first line of its first section. */
export function chunkOfLine(chunks: readonly Chunk[], sections: readonly Section[],
                            line: number): number {
    let lo = 0;
    let hi = chunks.length - 1;
    let found = 0;
    while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (sections[chunks[mid].from].firstLine <= line) {
            found = mid;
            lo = mid + 1;
        } else {
            hi = mid - 1;
        }
    }
    return found;
}

/** The chunk that holds a section, by its index. */
export function chunkOfSection(chunks: readonly Chunk[], index: number): number {
    return Math.max(0, chunks.findIndex((c) => c.from <= index && index <= c.to));
}

/** The `Range` header for `[start, end)`. */
export function rangeHeader(start: number, end: number): string {
    return `bytes=${start}-${Math.max(start, end - 1)}`;
}

/** The size of the whole file, read off a `Content-Range` answer. */
export function sizeOf(contentRange: string | null): number | null {
    const found = /\/(\d+)\s*$/.exec(contentRange ?? "");
    return found ? Number(found[1]) : null;
}

/** A selection as one quotable paragraph, cut at a word boundary. */
export const MAX_QUOTE_CHARS = 2000;

export function cleanSelection(raw: string): string {
    const flat = raw.replace(/\s+/g, " ").trim();
    if (flat.length <= MAX_QUOTE_CHARS) return flat;
    return `${flat.slice(0, MAX_QUOTE_CHARS).replace(/\s+\S*$/, "")} …`;
}

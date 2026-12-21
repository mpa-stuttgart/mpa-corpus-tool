/**
 * What the parts of an Office file are, once they have come back over the
 * host's API — and how a place the host names is found in the drawn file.
 *
 * Pure on purpose, and tested: everything here decides what a person reads
 * ("Folie 4", "Blatt Zugversuche") or where the viewer goes, and neither wants
 * a mounted component to be checked.
 */

export type Format = "docx" | "pptx" | "xlsx";

/** The media types the manifest claims, per format — the same list, for the
 *  same reason as the image plugin's: a viewer offered for a format the plugin
 *  cannot read is an empty frame with a spinner in it. */
export const MEDIA_TYPES: Readonly<Record<Format, string>> = {
    docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
};

/** A macro-enabled Word document, drawn as the `docx` it IS — with macros
 *  nobody here runs. */
export const DOCM = "application/vnd.ms-word.document.macroEnabled.12";

/** The Office 97–2003 binary formats, each drawn as the OOXML format it
 *  converts to — from the plugin's conversion where there is one, which the
 *  host keeps as the file's rendition named after that format, else by the
 *  library's legacy reader. */
export const LEGACY: Readonly<Record<Format, { mediaType: string; extension: string }>> = {
    docx: { mediaType: "application/msword", extension: "doc" },
    pptx: { mediaType: "application/vnd.ms-powerpoint", extension: "ppt" },
    xlsx: { mediaType: "application/vnd.ms-excel", extension: "xls" },
};

const FORMATS = Object.keys(MEDIA_TYPES) as Format[];

/** Every whole-file media type this viewer opens. */
export const CLAIMED_MEDIA_TYPES: readonly string[] = [
    ...Object.values(MEDIA_TYPES), DOCM, ...FORMATS.map((f) => LEGACY[f].mediaType),
];

/** The type ids this plugin's items carry, built from the id the plugin was
 *  REGISTERED under — a second office service registered as `buero` owns
 *  `buero/slide`, and must not claim `office`'s. */
export interface PartTypes {
    section: string;
    slide: string;
    sheet: string;
    sectionFigure: string;
    slideFigure: string;
}

export function partTypes(pluginId: string): PartTypes {
    return {
        section: `${pluginId}/section`,
        slide: `${pluginId}/slide`,
        sheet: `${pluginId}/sheet`,
        sectionFigure: `${pluginId}/section_figure`,
        slideFigure: `${pluginId}/slide_figure`,
    };
}

/** Which of the three a file is: by its media type, and by its name where a
 *  share sent something generic — the same order of trust the host's upload
 *  door keeps. Lowercased on both sides: `macroEnabled` is spelled with a
 *  capital. */
export function formatOf(mediaType: string | undefined, name = ""): Format | null {
    const media = (mediaType ?? "").toLowerCase();
    for (const format of FORMATS) {
        if (media === MEDIA_TYPES[format] || media === LEGACY[format].mediaType) return format;
    }
    if (media === DOCM.toLowerCase()) return "docx";
    const ext = /\.([a-z]+)$/i.exec(name)?.[1]?.toLowerCase();
    if (ext === "docm") return "docx";
    return FORMATS.find((f) => ext === f || ext === LEGACY[f].extension) ?? null;
}

/** The rendition to draw instead of the file, or undefined for the file
 *  itself: an Office 97–2003 file is binary, and only its conversion is
 *  OOXML. The rendition is named after the format it converts to. */
export function renditionOf(mediaType: string | undefined, name = ""): Format | undefined {
    const media = (mediaType ?? "").toLowerCase();
    const ext = /\.([a-z]+)$/i.exec(name)?.[1]?.toLowerCase();
    return FORMATS.find((f) => media
        ? media === LEGACY[f].mediaType
        : ext === LEGACY[f].extension);
}

function int(value: unknown): number | undefined {
    const n = typeof value === "string" ? Number(value) : value;
    return typeof n === "number" && Number.isInteger(n) && n > 0 ? n : undefined;
}

/**
 * How a citation into one of our items reads.
 *
 * Deliberately the same wording as the `label` templates in the manifest
 * (`mpa_office_plugin/__init__.py`): the manifest's version is what the MODEL
 * reads in its prompt and what the host falls back to when this module is not
 * loaded, and two spellings of the same place would be a difference nobody
 * can explain.
 */
export function partLabel(
    type: string,
    locator: Record<string, unknown> | null | undefined,
    types: PartTypes,
    locale = "de",
): string | undefined {
    const de = locale === "de";
    if (type === types.slide || type === types.slideFigure) {
        const n = int(locator?.slide_no);
        return n ? `${de ? "Folie" : "slide"} ${n}` : undefined;
    }
    if (type === types.section || type === types.sectionFigure) {
        const n = int(locator?.section_no);
        return n ? `${de ? "Abschn." : "sect."} ${n}` : undefined;
    }
    if (type === types.sheet) {
        const name = typeof locator?.sheet === "string" ? locator.sheet : "";
        return name ? `${de ? "Blatt" : "sheet"} ${name}` : undefined;
    }
    return undefined;
}

/** Where a focus points, in the terms of the drawn file. */
export type Target =
    | { kind: "slide"; index: number }
    | { kind: "sheet"; index: number }
    | { kind: "section"; number: number };

/** The place an item names, or null for one this viewer does not know — a
 *  whole-file citation, or another plugin's type. Zero-based where the
 *  library counts, the section by its NUMBER because nothing in the drawn
 *  document is numbered that way: it is found by its words. */
export function targetOf(
    item: { type: string; locator?: Record<string, unknown> } | undefined,
    types: PartTypes,
): Target | null {
    if (!item) return null;
    const loc = item.locator ?? {};
    if (item.type === types.slide || item.type === types.slideFigure) {
        const n = int(loc.slide_no);
        return n ? { kind: "slide", index: n - 1 } : null;
    }
    if (item.type === types.sheet) {
        const n = int(loc.sheet_no);
        return n ? { kind: "sheet", index: n - 1 } : null;
    }
    if (item.type === types.section || item.type === types.sectionFigure) {
        const n = int(loc.section_no);
        return n ? { kind: "section", number: n } : null;
    }
    return null;
}

/** Text as it is compared: whitespace collapsed, the Markdown the plugin wrote
 *  into a part's text taken out (heading marks, table pipes, list dashes), and
 *  case folded. The drawn document has none of that punctuation. */
export function normalise(text: string): string {
    return text
        .replace(/^#{1,6}\s+/gm, "")
        .replace(/^\|?[-|\s]+\|?$/gm, " ")
        .replace(/\|/g, " ")
        .replace(/^[-*]\s+/gm, "")
        .replace(/­/g, "")
        .replace(/\s+/g, " ")
        .trim()
        .toLowerCase();
}

/**
 * What to search the drawn file for, to land on a passage — longest first.
 *
 * A whole sentence is the best probe and the most fragile: the library finds
 * within the text it laid out, and a line break, a field result or a
 * hyphenation point Word inserted is enough to miss it. So the passage is
 * offered as shrinking prefixes of whole words, and the first that is found
 * wins. Too short a probe finds the wrong place, so nothing under three words
 * (or 12 characters) is offered.
 */
export function probesFor(passage: string, longest = 10): string[] {
    const words = passage
        .replace(/^#{1,6}\s+/gm, "")
        .replace(/\|/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .split(" ")
        .filter(Boolean);
    const probes: string[] = [];
    for (const n of [longest, 7, 5, 3]) {
        if (words.length < Math.min(n, 3)) continue;
        const probe = words.slice(0, n).join(" ");
        if (probe.length >= 12 && !probes.includes(probe)) probes.push(probe);
    }
    return probes;
}

/** A part as the host lists it (`GET /api/files/{id}/items?text=1`). */
export interface PartItem {
    id: number;
    type: string;
    ordinal: number;
    locator?: Record<string, unknown> | null;
    text?: string;
}

/** Where the parts of a file are, asked for by type: this viewer wants ITS
 *  parts and gets nothing when another plugin read the file. */
export function itemsUrl(fileId: number, type: string, text = false): string {
    return `/api/files/${fileId}/items?type=${encodeURIComponent(type)}${text ? "&text=1" : ""}`;
}

/**
 * The section a quoted passage is from, by its words.
 *
 * A Word document's pages are the viewer's own pagination and no address
 * anybody else can find, so a passage dragged out of page 7 is cited as the
 * SECTION its words stand in. The quote's opening is looked up in each
 * section's text; undefined when none holds it (a quote across two sections,
 * a header line, a document the analysis has not divided yet) — and then the
 * quote cites the file, which is true.
 */
export function sectionOfQuote(text: string, sections: readonly PartItem[]): PartItem | undefined {
    const wanted = normalise(text).slice(0, 80);
    if (wanted.length < 12) return undefined;
    const holding = sections.filter((s) => normalise(s.text ?? "").includes(wanted));
    return holding.length === 1 ? holding[0] : undefined;
}

/** The first words of a section that are worth searching for: its first line
 *  of body text, else its heading — a heading alone is often repeated in the
 *  table of contents, and the probe would land there. */
export function openingOf(text: string): string {
    const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
    const body = lines.find((l) => !/^#{1,6}\s/.test(l) && !/^\|/.test(l));
    return body ?? lines[0]?.replace(/^#{1,6}\s+/, "") ?? "";
}

/** A selection as one quotable paragraph, cut at a word boundary. */
export const MAX_QUOTE_CHARS = 2000;

export function cleanSelection(raw: string): string {
    const flat = raw.replace(/­/g, "").replace(/\s+/g, " ").trim();
    if (flat.length <= MAX_QUOTE_CHARS) return flat;
    return `${flat.slice(0, MAX_QUOTE_CHARS).replace(/\s+\S*$/, "")} …`;
}

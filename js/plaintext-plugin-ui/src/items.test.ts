import { describe, expect, it } from "vitest";
import {
    addressOf, chunkOfLine, chunkOfSection, chunksOf, cleanSelection, isMarkdown, itemsUrl,
    MAX_QUOTE_CHARS, rangeHeader, sectionLabel, sectionsOf, sectionType, sizeOf, type Section,
} from "./items";

const locator = { section_no: 3, first_line: 120, last_line: 158, start: 4000, end: 5200 };

describe("how a citation into a section reads", () => {
    it("names its lines, as the manifest's template does", () => {
        expect(sectionLabel(locator, "de")).toBe("Z. 120–158");
        expect(sectionLabel(locator, "en-US")).toBe("lines 120–158");
    });

    it("says nothing for a locator that is not one of ours", () => {
        expect(sectionLabel({ page_no: 3 }, "de")).toBeUndefined();
        expect(sectionLabel(undefined, "de")).toBeUndefined();
        expect(addressOf({ ...locator, end: 10 })).toBeNull();
        expect(addressOf({ ...locator, first_line: 0 })).toBeNull();
    });
});

describe("which files are drawn as Markdown", () => {
    it("goes by the media type, and by the name where the type says only text", () => {
        expect(isMarkdown("text/markdown")).toBe(true);
        expect(isMarkdown("text/x-markdown; charset=utf-8")).toBe(true);
        expect(isMarkdown("text/plain", "README.md")).toBe(false);
        expect(isMarkdown("", "README.MD")).toBe(true);
        expect(isMarkdown("application/octet-stream", "notes.txt")).toBe(false);
    });
});

describe("the addresses this viewer fetches", () => {
    it("asks for its own type, namespaced, and never for the text", () => {
        expect(sectionType("texte")).toBe("texte/section");
        expect(itemsUrl(42, "plaintext/section")).toBe("/api/files/42/items?type=plaintext%2Fsection");
        expect(itemsUrl(42, "plaintext/section")).not.toContain("text=1");
    });

    it("asks for a half-open range as HTTP's inclusive one", () => {
        expect(rangeHeader(0, 4)).toBe("bytes=0-3");
        expect(rangeHeader(10, 10)).toBe("bytes=10-10");
        expect(sizeOf("bytes 0-3/1234")).toBe(1234);
        expect(sizeOf("bytes */1234")).toBe(1234);
        expect(sizeOf(null)).toBeNull();
    });
});

function sectionAt(number: number, firstLine: number, lastLine: number, start: number, end: number): Section {
    return { number, firstLine, lastLine, start, end };
}

describe("reading a file a range at a time", () => {
    const sections = Array.from({ length: 10 }, (_, i) =>
        sectionAt(i + 1, i * 10 + 1, i * 10 + 8, i * 1000, i * 1000 + 900));

    it("lists the sections in file order and drops what it cannot place", () => {
        const listed = sectionsOf([
            { id: 2, type: "t", ordinal: 2, locator: { section_no: 2, first_line: 5, last_line: 6, start: 50, end: 60 } },
            { id: 1, type: "t", ordinal: 1, locator: { section_no: 1, first_line: 1, last_line: 3, start: 0, end: 30 } },
            { id: 9, type: "t", ordinal: 3, locator: { page_no: 1 } },
        ]);
        expect(listed.map((s) => s.id)).toEqual([1, 2]);
    });

    it("groups sections into ranges of about the size asked for", () => {
        const chunks = chunksOf(sections, 3000);
        expect(chunks.map((c) => [c.from, c.to])).toEqual([[0, 2], [3, 5], [6, 8], [9, 9]]);
        expect(chunks[1]).toMatchObject({ start: 3000, end: 5900 });
    });

    it("never starts a range in the middle of a divided line", () => {
        const long = [sectionAt(1, 1, 1, 0, 1000), sectionAt(2, 1, 1, 1000, 2000),
                      sectionAt(3, 1, 3, 2000, 2500), sectionAt(4, 5, 6, 2600, 2700)];
        expect(chunksOf(long, 500).map((c) => c.from)).toEqual([0, 3]);
    });

    it("finds the range of a line and of a section", () => {
        const chunks = chunksOf(sections, 3000);
        expect(chunkOfLine(chunks, sections, 1)).toBe(0);
        expect(chunkOfLine(chunks, sections, 31)).toBe(1);
        expect(chunkOfLine(chunks, sections, 30)).toBe(0);
        expect(chunkOfLine(chunks, sections, 999)).toBe(3);
        expect(chunkOfSection(chunks, 7)).toBe(2);
    });
});

describe("a quoted selection", () => {
    it("is one paragraph, cut at a word", () => {
        expect(cleanSelection("  a\n\n b  ")).toBe("a b");
        const long = cleanSelection("wort ".repeat(1000));
        expect(long.length).toBeLessThanOrEqual(MAX_QUOTE_CHARS + 2);
        expect(long.endsWith("wort …")).toBe(true);
    });
});

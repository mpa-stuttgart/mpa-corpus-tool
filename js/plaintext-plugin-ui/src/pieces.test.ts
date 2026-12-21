import { describe, expect, it } from "vitest";
import { chunksOf, type Section } from "./items";
import { lastLineOf, sectionPieces, stretchOf, textOfPiece } from "./pieces";
import { Decoder } from "./text";

/** Sections as `mpa_plaintext_plugin.divide` made them for the same bytes —
 *  the numbers below were read off the Python divider, so a drift in either
 *  side's line arithmetic is a red test here. */
function section(number: number, firstLine: number, lastLine: number,
                 start: number, end: number): Section {
    return { id: 100 + number, type: "plaintext/section", number, firstLine, lastLine, start, end,
             locator: { section_no: number, first_line: firstLine, last_line: lastLine, start, end } };
}

const utf8 = (text: string) => new TextEncoder().encode(text);

describe("a divided file, drawn out of its ranges", () => {
    it("decodes each section and counts the blank lines between them", () => {
        const bytes = utf8("# A\n\nalpha\n\n\n# B\nbeta\n");
        const sections = [section(1, 1, 3, 0, 10), section(2, 6, 7, 13, 21)];
        const [chunk] = chunksOf(sections);
        const slice = bytes.subarray(chunk.start, chunk.end);
        const pieces = sectionPieces(slice, chunk, sections, new Decoder(null));
        expect(pieces.map((p) => p.lines)).toEqual([["# A", "", "alpha"], ["# B", "beta"]]);
        expect(pieces.map((p) => p.gapBefore)).toEqual([0, 2]);
        expect(pieces.map(lastLineOf)).toEqual([3, 7]);
        expect(textOfPiece(pieces[1])).toBe("# B\nbeta");
    });

    it("draws the later pieces of a long line as its continuation", () => {
        const bytes = utf8(`${"x".repeat(450)}\nnext\n`);
        const sections = [section(1, 1, 1, 0, 199), section(2, 1, 1, 199, 398),
                          section(3, 1, 2, 398, 455)];
        const [chunk] = chunksOf(sections);
        const pieces = sectionPieces(bytes.subarray(chunk.start, chunk.end), chunk, sections,
                                     new Decoder(null));
        expect(pieces.map((p) => p.continued)).toEqual([false, true, true]);
        expect(pieces.map((p) => p.gapBefore)).toEqual([0, 0, 0]);
        expect(pieces[2].lines).toEqual(["x".repeat(52), "next"]);
        expect(pieces.flatMap((p) => p.lines).join("").replace("next", "")).toBe("x".repeat(450));
    });

    it("reads a UTF-16 range past its byte order mark", () => {
        const bytes = new Uint8Array([0xff, 0xfe, ...[..."ab\ncd\n"].flatMap((c) => [c.charCodeAt(0), 0])]);
        const sections = [section(1, 1, 2, 2, 12)];
        const [chunk] = chunksOf(sections);
        const pieces = sectionPieces(bytes.subarray(chunk.start, chunk.end), chunk, sections,
                                     new Decoder("utf-16le"));
        expect(pieces[0].lines).toEqual(["ab", "cd"]);
    });
});

describe("an undivided file, read from the start", () => {
    it("ends a stretch after its last whole line and numbers the next", () => {
        const bytes = utf8("one\ntwo\nthr");
        const stretch = stretchOf(bytes, 0, 1, false, new Decoder(null), false, false);
        expect(stretch.piece.lines).toEqual(["one", "two"]);
        expect(stretch.next).toBe(8);
        expect(stretch.nextLine).toBe(3);
        expect(stretch.nextContinues).toBe(false);
    });

    it("takes everything at the end of the file", () => {
        const stretch = stretchOf(utf8("one\ntwo"), 0, 1, false, new Decoder(null), false, true);
        expect(stretch.piece.lines).toEqual(["one", "two"]);
        expect(stretch.next).toBe(7);
    });

    it("cuts a line without any break at a whole character, and goes on in it", () => {
        const bytes = utf8("aä").subarray(0, 2); // "a" and half of "ä"
        const stretch = stretchOf(bytes, 0, 1, false, new Decoder(null), false, false);
        expect(stretch.piece.lines).toEqual(["a"]);
        expect(stretch.next).toBe(1);
        expect(stretch.nextLine).toBe(1);
        expect(stretch.nextContinues).toBe(true);
    });

    it("cuts Markdown after a blank line, so a paragraph is not drawn in halves", () => {
        const bytes = utf8("# T\n\nfirst paragraph here\n\nsecond\nstill second\n");
        const stretch = stretchOf(bytes, 0, 1, false, new Decoder(null), true, false);
        expect(stretch.piece.lines).toEqual(["# T", "", "first paragraph here", ""]);
        expect(stretch.nextLine).toBe(5);
        expect(new TextDecoder().decode(bytes.subarray(stretch.next))).toBe("second\nstill second\n");
    });
});

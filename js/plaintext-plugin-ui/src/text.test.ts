import { describe, expect, it } from "vitest";
import {
    bomOf, breaksIn, byteLength, characterEnd, Decoder, lastBreak, paragraphEnd, splitLines,
    utf16Of,
} from "./text";

const utf16le = (text: string) => {
    const out = new Uint8Array(text.length * 2);
    for (let i = 0; i < text.length; i++) {
        out[2 * i] = text.charCodeAt(i) & 0xff;
        out[2 * i + 1] = text.charCodeAt(i) >> 8;
    }
    return out;
};

describe("which encoding a file is in — the plugin's rules", () => {
    it("believes a byte order mark", () => {
        expect(bomOf(new Uint8Array([0xef, 0xbb, 0xbf, 0x41]))).toEqual({ encoding: "utf-8", offset: 3 });
        expect(bomOf(new Uint8Array([0xff, 0xfe, 0x41, 0]))).toEqual({ encoding: "utf-16le", offset: 2 });
        expect(bomOf(new Uint8Array([0xfe, 0xff, 0, 0x41]))).toEqual({ encoding: "utf-16be", offset: 2 });
        expect(bomOf(new Uint8Array([0x41]))).toBeNull();
    });

    it("tells UTF-16 without a byte order mark by its NULs, as the plugin does", () => {
        const le = utf16le("Prüfbericht Zugversuch\r\nProbe 1: 412 MPa\r\n");
        expect(utf16Of(le)).toBe("utf-16le");
        const be = new Uint8Array(le.length);
        for (let i = 0; i < le.length; i += 2) { be[i] = le[i + 1]; be[i + 1] = le[i]; }
        expect(utf16Of(be)).toBe("utf-16be");
        expect(utf16Of(new TextEncoder().encode("Prüfbericht"))).toBeNull();
        // A binary file: NULs on both sides.
        expect(utf16Of(new Uint8Array([0, 0, 0, 0, 0x50, 0x4b, 0, 0]))).toBeNull();
    });

    it("reads UTF-8 until a range is not, and Windows-1252 from then on", () => {
        const decoder = new Decoder(null);
        expect(decoder.decode(new TextEncoder().encode("Prüfung"))).toBe("Prüfung");
        expect(decoder.generation).toBe(0);
        expect(decoder.decode(new Uint8Array([0x50, 0x72, 0xfc, 0x66]))).toBe("Prüf");
        expect(decoder.encoding).toBe("windows-1252");
        expect(decoder.generation).toBe(1);
        // From now on everything is Windows-1252, the plugin's reading of the
        // whole file.
        expect(decoder.decode(new TextEncoder().encode("ü"))).toBe("Ã¼");
    });

    it("reads Windows-1252's undefined bytes as the C1 controls", () => {
        expect(new Decoder(null).decode(new Uint8Array([0x81, 0x8d, 0x8f, 0x90, 0x9d])))
            .toBe("\u0081\u008d\u008f\u0090\u009d");
    });

    it("does not draw the byte order mark", () => {
        expect(new Decoder("utf-8").decode(new Uint8Array([0x41]))).toBe("A");
    });
});

describe("lines", () => {
    it("ends one at each of CRLF, CR and LF, and none after a final break", () => {
        expect(splitLines("a\r\nb\rc\nd\n")).toEqual(["a", "b", "c", "d"]);
        expect(splitLines("a\n\n")).toEqual(["a", ""]);
        expect(splitLines("")).toEqual([]);
        expect(breaksIn("a\r\nb\rc\nd\n")).toBe(4);
    });

    it("counts bytes as the file does", () => {
        expect(byteLength("ä", "utf-8")).toBe(2);
        expect(byteLength("ä", "windows-1252")).toBe(1);
        expect(byteLength("𝄞", "utf-16le")).toBe(4);
    });
});

describe("where a range read from the middle may end", () => {
    it("after its last line break, never between CR and LF", () => {
        const enc = new TextEncoder();
        expect(lastBreak(enc.encode("ab\ncd"), "utf-8")).toBe(3);
        expect(lastBreak(enc.encode("ab\ncd\r"), "utf-8")).toBe(3);
        expect(lastBreak(enc.encode("ab\r\n"), "utf-8")).toBe(4);
        expect(lastBreak(enc.encode("abc"), "utf-8")).toBe(-1);
    });

    it("on a code unit in UTF-16, never on a stray byte that looks like a break", () => {
        // U+0A41 is 41 0A in little endian: an LF byte that is not a line break.
        const bytes = utf16le("aੁb");
        expect(lastBreak(bytes, "utf-16le")).toBe(-1);
        expect(lastBreak(utf16le("a\nb"), "utf-16le")).toBe(4);
    });

    it("after a whole character, where there is no break at all", () => {
        const bytes = new TextEncoder().encode("aä€");
        expect(characterEnd(bytes.subarray(0, 2), "utf-8")).toBe(1);
        expect(characterEnd(bytes.subarray(0, 5), "utf-8")).toBe(3);
        expect(characterEnd(bytes, "utf-8")).toBe(6);
        expect(characterEnd(utf16le("a𝄞").subarray(0, 4), "utf-16le")).toBe(2);
        expect(characterEnd(utf16le("ab").subarray(0, 3), "utf-16le")).toBe(2);
    });

    it("Markdown after its last blank line in the second half", () => {
        expect(paragraphEnd("aaaa\n\nbb")).toBe(6);
        expect(paragraphEnd("a\n\nbbbbbbbbbb")).toBe(13);
        expect(paragraphEnd("no blank line")).toBe(13);
    });
});

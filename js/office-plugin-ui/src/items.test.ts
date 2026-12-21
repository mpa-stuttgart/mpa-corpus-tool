import { describe, expect, it } from "vitest";
import {
    cleanSelection, DOCM, formatOf, LEGACY, MEDIA_TYPES, normalise, openingOf,
    partLabel, partTypes, probesFor, renditionOf, sectionOfQuote, targetOf,
} from "./items";

const types = partTypes("office");

describe("which format a file is", () => {
    it("is read off the media type the manifest claims", () => {
        expect(formatOf(MEDIA_TYPES.pptx, "x.bin")).toBe("pptx");
        expect(formatOf(MEDIA_TYPES.xlsx)).toBe("xlsx");
    });

    it("falls back to the name when a share sent something generic", () => {
        expect(formatOf("application/octet-stream", "Bericht.DOCX")).toBe("docx");
        expect(formatOf("application/octet-stream", "Bericht.odt")).toBeNull();
    });

    it("draws the other two Word files as the docx they are or become", () => {
        expect(formatOf(DOCM)).toBe("docx");
        expect(formatOf(DOCM.toLowerCase())).toBe("docx");
        expect(formatOf(LEGACY.docx.mediaType)).toBe("docx");
        expect(formatOf("application/octet-stream", "Altbericht.DOC")).toBe("docx");
        expect(formatOf("", "Vorlage.docm")).toBe("docx");
    });

    it("draws an old presentation and an old workbook as what they become", () => {
        expect(formatOf(LEGACY.pptx.mediaType)).toBe("pptx");
        expect(formatOf(LEGACY.xlsx.mediaType)).toBe("xlsx");
        expect(formatOf("application/octet-stream", "Status.PPT")).toBe("pptx");
        expect(formatOf("", "Messreihe.xls")).toBe("xlsx");
    });
});

describe("which bytes are drawn", () => {
    it("is the conversion for an Office 97–2003 file and the file for the rest", () => {
        expect(renditionOf(LEGACY.docx.mediaType, "a.doc")).toBe("docx");
        expect(renditionOf("", "a.doc")).toBe("docx");
        expect(renditionOf(LEGACY.pptx.mediaType, "a.ppt")).toBe("pptx");
        expect(renditionOf("", "a.xls")).toBe("xlsx");
        expect(renditionOf(DOCM, "a.docm")).toBeUndefined();
        expect(renditionOf(MEDIA_TYPES.docx, "a.docx")).toBeUndefined();
        expect(renditionOf(MEDIA_TYPES.xlsx, "a.xlsx")).toBeUndefined();
        // The recorded type wins over the name: a .doc that is really OOXML
        // was claimed as what it is.
        expect(renditionOf(MEDIA_TYPES.docx, "a.doc")).toBeUndefined();
    });
});

describe("how a citation reads", () => {
    it("says the place the way the manifest's templates do", () => {
        expect(partLabel("office/slide", { slide_no: 4 }, types)).toBe("Folie 4");
        expect(partLabel("office/slide_figure", { slide_no: 4, media: "x" }, types))
            .toBe("Folie 4");
        expect(partLabel("office/section", { section_no: 3 }, types, "en-US"))
            .toBe("sect. 3");
        expect(partLabel("office/sheet", { sheet_no: 2, sheet: "Zugversuche" }, types))
            .toBe("Blatt Zugversuche");
    });

    it("invents nothing for an address it cannot read", () => {
        expect(partLabel("office/slide", {}, types)).toBeUndefined();
        expect(partLabel("pdf/figure", { slide_no: 2 }, types)).toBeUndefined();
    });

    it("namespaces with the id the plugin was registered under", () => {
        const other = partTypes("buero");
        expect(partLabel("office/slide", { slide_no: 1 }, other)).toBeUndefined();
        expect(partLabel("buero/slide", { slide_no: 1 }, other)).toBe("Folie 1");
    });
});

describe("where a focus points", () => {
    it("goes to the slide of a slide or of a picture on it, zero-based", () => {
        expect(targetOf({ type: "office/slide", locator: { slide_no: 3 } }, types))
            .toEqual({ kind: "slide", index: 2 });
        expect(targetOf({ type: "office/slide_figure",
                          locator: { slide_no: 3, media: "ppt/media/a.png" } }, types))
            .toEqual({ kind: "slide", index: 2 });
    });

    it("keeps a section as its number, to be found by its words", () => {
        expect(targetOf({ type: "office/section_figure",
                          locator: { section_no: 5, media: "m" } }, types))
            .toEqual({ kind: "section", number: 5 });
    });

    it("knows no place in a whole-file citation", () => {
        expect(targetOf(undefined, types)).toBeNull();
        expect(targetOf({ type: "office/sheet", locator: {} }, types)).toBeNull();
    });
});

describe("finding a passage in the drawn file", () => {
    it("offers shrinking prefixes of whole words, longest first", () => {
        const probes = probesFor("Die Zugfestigkeit der Probe 2 lag mit 612 MPa"
            + " deutlich über dem geforderten Mindestwert von 520 MPa.");
        expect(probes[0].split(" ")).toHaveLength(10);
        expect(probes.at(-1)).toBe("Die Zugfestigkeit der");
        expect(new Set(probes).size).toBe(probes.length);
    });

    it("offers nothing too short to land anywhere in particular", () => {
        expect(probesFor("Probe 2")).toEqual([]);
    });

    it("strips the Markdown the plugin wrote into a part", () => {
        expect(normalise("# 2 Ergebnisse\n\n| P2 | 612 |\n|---|---|\n- Liste"))
            .toBe("2 ergebnisse p2 612 liste");
        expect(openingOf("# 2 Ergebnisse\n\n| a | b |\nDer Befund lautet"))
            .toBe("Der Befund lautet");
        expect(openingOf("## Nur eine Überschrift")).toBe("Nur eine Überschrift");
    });
});

describe("which section a quote is from", () => {
    const sections = [
        { id: 7, type: "office/section", ordinal: 0, locator: { section_no: 1 },
          text: "# 1 Auftrag\n\nZu prüfen waren drei Stumpfnähte an 1.4301." },
        { id: 8, type: "office/section", ordinal: 1, locator: { section_no: 2 },
          text: "# 2 Ergebnisse\n\nDie Zugfestigkeit der Probe 2 lag bei 612 MPa." },
    ];

    it("is the one whose text holds the quote's opening", () => {
        expect(sectionOfQuote("Die Zugfestigkeit der  Probe 2 lag", sections)?.id).toBe(8);
    });

    it("is none when nothing or more than one holds it", () => {
        expect(sectionOfQuote("Kommt nirgends vor im Bericht", sections)).toBeUndefined();
        expect(sectionOfQuote("Probe", sections)).toBeUndefined();
    });
});

describe("a selection as a quote", () => {
    it("is one line, cut at a word", () => {
        expect(cleanSelection("Zug­festigkeit\n  612 MPa")).toBe("Zugfestigkeit 612 MPa");
        const long = cleanSelection("Wort ".repeat(1000));
        expect(long.length).toBeLessThanOrEqual(2002);
        expect(long.endsWith(" …")).toBe(true);
    });
});

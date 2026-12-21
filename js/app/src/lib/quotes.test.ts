/**
 * Quotes travel inside the prompt text, so the round trip is the whole contract:
 * what is composed for the model must parse back into the same chips, and a
 * prompt that never had a quote must come back untouched.
 */
import { describe, expect, it } from "vitest";
import {
    cleanChatSelection,
    composeQuotedPrompt,
    parseQuotes,
    quoteHighlightTerms,
    quotePreview,
    quoteTarget,
    type Quote,
} from "./quotes";

const pdfQuote: Quote = {
    kind: "viewer",
    label: "1998-0421.pdf, S. 12",
    file: "1998-0421.pdf",
    place: "S. 12",
    text: "Die Zugfestigkeit betrug 480 MPa.",
};
const chatQuote: Quote = {
    kind: "chat",
    label: "Antwort des Agenten",
    text: "Erster Absatz.\n\nZweiter Absatz.",
};

describe("composeQuotedPrompt", () => {
    it("passes a prompt without quotes through unchanged", () => {
        expect(composeQuotedPrompt("Was bedeutet das?", [])).toBe("Was bedeutet das?");
    });

    it("puts the quote block in front of the question", () => {
        expect(composeQuotedPrompt("Was bedeutet das?", [pdfQuote])).toBe(
            "> [Zitat · 1998-0421.pdf, S. 12]\n" +
                "> Die Zugfestigkeit betrug 480 MPa.\n" +
                "\n" +
                "Was bedeutet das?",
        );
    });

    it("sends the quotes alone when nothing was typed", () => {
        expect(composeQuotedPrompt("   ", [pdfQuote]).endsWith("480 MPa.")).toBe(true);
    });
});

describe("parseQuotes", () => {
    it("leaves an ordinary prompt alone", () => {
        const parsed = parseQuotes("Was bedeutet das?");
        expect(parsed.quotes).toEqual([]);
        expect(parsed.body).toBe("Was bedeutet das?");
    });

    it("round-trips a single quote", () => {
        const parsed = parseQuotes(composeQuotedPrompt("Und nun?", [pdfQuote]));
        expect(parsed.quotes).toEqual([{ label: pdfQuote.label, text: pdfQuote.text }]);
        expect(parsed.body).toBe("Und nun?");
    });

    it("round-trips several quotes including blank lines inside a passage", () => {
        const parsed = parseQuotes(composeQuotedPrompt("Vergleiche beide.", [pdfQuote, chatQuote]));
        expect(parsed.quotes.map((q) => q.label)).toEqual([pdfQuote.label, chatQuote.label]);
        expect(parsed.quotes[1].text).toBe(chatQuote.text);
        expect(parsed.body).toBe("Vergleiche beide.");
    });

    it("accepts the English marker", () => {
        const parsed = parseQuotes("> [Quote · report.pdf, p. 3]\n> Tensile strength.\n\nWhy?");
        expect(parsed.quotes).toEqual([{ label: "report.pdf, p. 3", text: "Tensile strength." }]);
        expect(parsed.body).toBe("Why?");
    });

    it("keeps a quotation the user typed themselves in the body", () => {
        const text = "Ich zitiere:\n> [Zitat · irgendwo]\n> egal";
        expect(parseQuotes(text)).toEqual({ quotes: [], body: text });
    });

    it("does not mistake a quoted quote header for a second quote", () => {
        const nested: Quote = { ...chatQuote, text: "> [Zitat · anderswo]\n> verschachtelt" };
        const parsed = parseQuotes(composeQuotedPrompt("Frage", [nested]));
        expect(parsed.quotes).toHaveLength(1);
        expect(parsed.quotes[0].text).toBe(nested.text);
        expect(parsed.body).toBe("Frage");
    });

    it("keeps the question when it starts with a blank line", () => {
        expect(parseQuotes(`${composeQuotedPrompt("", [pdfQuote])}\n\n\nFrage`).body).toBe("Frage");
    });
});

describe("cleanChatSelection", () => {
    it("keeps paragraphs but collapses longer gaps", () => {
        expect(cleanChatSelection("Eins.\n\n\n\nZwei.")).toBe("Eins.\n\nZwei.");
    });
});

describe("quoteTarget", () => {
    it("reads the report back out of a label", () => {
        expect(quoteTarget("1998-0421.pdf, S. 12")).toEqual({ file: "1998-0421.pdf" });
        expect(quoteTarget("1998-0421.pdf, p. 12")).toEqual({ file: "1998-0421.pdf" });
    });

    it("reads no place back out of one", () => {
        // It used to read the number too, which worked for as long as every
        // label ended in one. "Blatt Kosten" has none, "Folie 4" has one that
        // is not a page, and a label is a sentence for a person rather than an
        // address — once a quote has been sent, its address is gone with the
        // structure and the report is what honestly survives.
        expect(quoteTarget("1998-0421.pdf, S. 12–13")).toEqual({ file: "1998-0421.pdf" });
        expect(quoteTarget("praesentation.pptx, Folie 4")).toEqual({
            file: "praesentation.pptx",
        });
    });

    it("is not confused by digits in the filename", () => {
        expect(quoteTarget("MPA 2001-0815 Bericht.pdf, S. 3")).toEqual({
            file: "MPA 2001-0815 Bericht.pdf",
        });
    });

    it("opens a quote out of any kind of file, not only a report", () => {
        // The greedy `.pdf` this used to match was written when everything
        // quotable was a report: a chip out of a spreadsheet was the only one
        // that did not open, and nothing said so.
        expect(quoteTarget("messreihe.xlsx, Blatt Kosten")).toEqual({
            file: "messreihe.xlsx",
        });
        expect(quoteTarget("bruch.png")).toEqual({ file: "bruch.png" });
    });

    it("has no target for a quote out of the conversation", () => {
        expect(quoteTarget("Antwort des Agenten")).toBeNull();
    });
});

describe("quoteHighlightTerms", () => {
    it("splits a passage into its sentences", () => {
        expect(
            quoteHighlightTerms("Die Zugfestigkeit betrug 480 MPa. Die Bruchdehnung lag bei 22 %."),
        ).toEqual(["Die Zugfestigkeit betrug 480 MPa.", "Die Bruchdehnung lag bei 22 %."]);
    });

    it("drops fragments too short to be distinctive", () => {
        expect(quoteHighlightTerms("Die Zugfestigkeit betrug 480 MPa. Ja.")).toEqual([
            "Die Zugfestigkeit betrug 480 MPa.",
        ]);
    });

    it("keeps a short passage whole rather than dropping everything", () => {
        expect(quoteHighlightTerms("480 MPa")).toEqual(["480 MPa"]);
    });

    it("caps the number of terms", () => {
        expect(quoteHighlightTerms("Der Werkstoff war unauffaellig. ".repeat(20), 5)).toHaveLength(5);
    });
});

describe("quotePreview", () => {
    it("flattens to one line and ellipsizes", () => {
        expect(quotePreview("Eins.\nZwei.", 40)).toBe("Eins. Zwei.");
        expect(quotePreview("a".repeat(50), 10)).toBe(`${"a".repeat(9)}…`);
    });
});

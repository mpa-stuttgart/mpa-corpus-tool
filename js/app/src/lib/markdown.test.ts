import { describe, expect, it } from "vitest";
import { renderAnswer, renderMarkdown, renderSentence } from "./markdown";

/**
 * An inline item in an answer carries its ADDRESS, not only a picture URL.
 *
 * The gallery that opens on a click hands the item to whoever owns its type,
 * and only that plugin knows what one of these looks like when it is not a
 * picture. Read back out of the DOM by `AgentMessage.openGallery`, because
 * that is where the ORDER of the items in the answer is.
 */
describe("an inline item in an answer", () => {
    const source = {
        no: 3,
        file_id: 41,
        file_version: 2,
        item_id: 88,
        locator: { page_no: 7, x0: 100, y0: 120, x1: 460, y1: 320 },
        figure: { figure_id: 88, item_type: "pdf/figure",
                  caption: "Bild 4: Bruchfläche" },
    };

    it("carries the address the type's owner needs", () => {
        const html = renderAnswer("![Bruchfläche](quelle:3)", [source]);
        expect(html).toContain('data-citation="3"');
        expect(html).toContain('data-item-type="pdf/figure"');
        expect(html).toContain('data-item-id="88"');
        expect(html).toContain('data-file-id="41"');
        expect(html).toContain('data-file-version="2"');
        // The locator travels whole and unparsed: its shape belongs to the
        // type, and the host has no business reading into it.
        expect(html).toContain("&#x22;page_no&#x22;:7");
    });

    it("still renders a picture for a source with no address", () => {
        // A type and an id are enough to fetch the picture. Where it SITS is a
        // second question, and a source that cannot answer it still has an
        // image to show.
        const html = renderAnswer("![Alt](quelle:3)", [
            { no: 3, figure: { figure_id: 88, item_type: "pdf/figure" } }]);
        expect(html).toContain('class="agent-fig"');
        expect(html).toContain("/api/items/pdf/figure/88/media");
        expect(html).not.toContain("data-file-id");
        expect(html).not.toContain("data-locator");
    });

    it("renders no picture for a source that names no type", () => {
        // A picture is fetched through the type that owns it. Without one there
        // is no door — and guessing one would name somebody else\'s plugin in a
        // URL. The alt text stays, so the reference still reads as words.
        const html = renderAnswer("![Alt](quelle:3)", [
            { no: 3, figure: { figure_id: 88 } }]);
        expect(html).not.toContain("<img");
        expect(html).toContain("Alt");
    });

    it("drops an image that names no source of this answer", () => {
        // The allowlist: the model never makes the browser fetch an external
        // host. The alt text survives so a mislabelled reference reads as words.
        const html = renderAnswer("![Katze](https://example.invalid/x.png)", [source]);
        expect(html).not.toContain("<img");
        expect(html).toContain("Katze");
    });
});

/**
 * Math in an answer. The corpus is materials engineering, so `$R_{p0,2}$` is
 * the normal case: without a math pass the dollars stand in the chat as raw
 * text, which is exactly the render bug this covers.
 */
describe("math in an answer", () => {
    it("renders $…$ as KaTeX instead of raw dollars", () => {
        const html = renderAnswer("Das Verhältnis $R_m/R_{p0,2}$ liegt bei 1,3.", []);
        expect(html).toContain('class="katex"');
        expect(html).not.toContain("$R_m");
    });

    it("reads the LaTeX spelling", () => {
        const html = renderAnswer(
            "Ein Stahl mit \\(R_m \\approx 335\\) MPa hätte \\(R_{eH} \\approx 235\\) MPa.",
            [],
        );
        expect(html.match(/class="katex"/g)).toHaveLength(2);
        expect(html).not.toContain("\\(");
    });

    it("renders \\[…\\] as display math in its own block", () => {
        const html = renderAnswer("Es gilt:\n\\[\nR_m = \\frac{F}{S_0}\n\\]\nfertig.", []);
        expect(html).toContain("katex-display");
    });

    it("keeps citations working next to math", () => {
        const html = renderAnswer("$R_{eH}$ liegt bei 235 MPa [Quelle 2].", [{ no: 2 }]);
        expect(html).toContain('data-citation="2"');
        expect(html).toContain('class="katex"');
    });

    it("turns a list that repeats the word into one button per number", () => {
        const html = renderAnswer("Vorteil [18] und FSW [Quelle 16, Quelle 39].", [
            { no: 16 }, { no: 18 }, { no: 39 },
        ]);
        expect(html.match(/data-citation="(\d+)"/g)).toEqual([
            'data-citation="18"', 'data-citation="16"', 'data-citation="39"',
        ]);
        expect(html).not.toContain("Quelle");
    });

    it("leaves a bracket that only looks like a list as text", () => {
        const html = renderAnswer("siehe [Quelle 16, Tabelle 3]", [{ no: 16 }]);
        expect(html).not.toContain("data-citation");
    });

    it("leaves dollars and backslash-brackets in code alone", () => {
        const html = renderAnswer("```\n$R_m$ und \\(x\\)\n```", []);
        expect(html).not.toContain("katex");
        expect(html).toContain("$R_m$");
        expect(html).toContain("\\(x\\)");
    });

    it("does not read prices as math", () => {
        const html = renderAnswer("Das kostet 5 $ und dann 3 $ mehr.", []);
        expect(html).not.toContain("katex");
        expect(html).toContain("5 $");
    });

    it("does not read prices in front of the number as math either", () => {
        for (const text of ["Kosten $5 und $10 gesamt.", "Es kostet 5$, 10$ oder 20$."]) {
            const html = renderAnswer(text, []);
            expect(html).not.toContain("katex");
        }
        expect(renderAnswer("Kosten $5 und $10 gesamt.", [])).toContain("$5 und $10");
    });

    it("keeps an escaped dollar a dollar next to real math", () => {
        const html = renderAnswer("Für \\$5 gilt $x$.", []);
        expect(html).toContain("Für $5 gilt");
        expect(html.match(/class="katex"/g)).toHaveLength(1);
    });

    it("renders $$…$$ on a line of its own as display math", () => {
        // How the models mostly write a display formula: remark-math alone
        // reads it as INLINE math at text size.
        for (const text of [
            "Es gilt:\n$$R_m = \\frac{F_m}{S_0}$$\nfertig.",
            "Es gilt:\n\n$$\nR_m = \\frac{F_m}{S_0}\n$$\n\nfertig.",
        ]) {
            const html = renderAnswer(text, []);
            expect(html).toContain('class="katex-display"');
            expect(html).toContain("<p>Es gilt:</p>");
            expect(html).toContain("<p>fertig.</p>");
        }
    });

    it("renders \\[…\\] on one line as display math too", () => {
        const html = renderAnswer("Es gilt:\n\\[ R_m = \\frac{F_m}{S_0} \\]\nfertig.", []);
        expect(html).toContain('class="katex-display"');
        expect(html).not.toContain("\\[");
    });

    it("keeps a display formula inside a list item or table cell where it stands", () => {
        // A block there would end the list or break the row: it stays inline,
        // in display style.
        const list = renderAnswer("- Es gilt \\[ a = b \\] [Quelle 3]\n- zwei", [{ no: 3 }]);
        expect(list.match(/<li>/g)).toHaveLength(2);
        expect(list).toContain("\\displaystyle a = b");
        expect(list).toContain('data-citation="3"');
        const indented = renderAnswer("- Punkt:\n  $$\n  E = mc^2\n  $$\n- zwei", []);
        expect(indented.match(/<li>/g)).toHaveLength(2);
        expect(indented).toContain('class="katex-display"');
        const table = renderAnswer("| a | b |\n|---|---|\n| $x_1$ | \\[ \\frac{a}{b} \\] |", []);
        expect(table.match(/<td>/g)).toHaveLength(2);
        expect(table.match(/class="katex"/g)).toHaveLength(2);
    });

    it("leaves a backslash-escaped citation a citation", () => {
        const html = renderAnswer("belegt \\[3\\] und \\[Quelle 3\\]", [{ no: 3 }]);
        expect(html).not.toContain("katex");
        expect(html.match(/data-citation="3"/g)).toHaveLength(2);
    });

    it("does not read an aligned line break as a display opener", () => {
        const html = renderAnswer(
            "$$\n\\begin{aligned} a &= b \\\\[2pt] c &= d \\end{aligned}\n$$",
            [],
        );
        expect(html.match(/class="katex-display"/g)).toHaveLength(1);
        expect(html).not.toContain("katex-error");
    });

    it("renders a broken formula softly instead of throwing", () => {
        const html = renderAnswer("Vorher $\\frac{1}{$ und $\\frac{1}{2}$ danach [Quelle 1].", [
            { no: 1 },
        ]);
        expect(html).toContain('class="katex-error"');
        // In the theme's muted colour, never KaTeX's fixed red.
        expect(html).toContain("var(--muted-foreground)");
        expect(html).not.toContain("#cc0000");
        // The rest of the answer stands.
        expect(html).toContain("danach");
        expect(html.match(/class="katex"/g)).toHaveLength(1);
        expect(html).toContain('data-citation="1"');
    });

    it("carries no native tooltip", () => {
        // KaTeX puts its parse error in a `title`; markdown has one for
        // every link and image. The app draws its tooltips itself.
        const answer = renderAnswer(
            'Vorher $\\frac{1}{$ und [ein Link](https://example.invalid "Titel") [Quelle 1].',
            [{ no: 1 }],
        );
        expect(answer).toContain('class="katex-error"');
        expect(answer).not.toContain("title=");
        expect(renderMarkdown('[ein Link](https://example.invalid "Titel") $\\frac{$'))
            .not.toContain("title=");
    });

    it("lets no formula fetch anything", () => {
        const html = renderAnswer(
            "$\\href{https://example.invalid}{x}$ und " +
                "$\\includegraphics{https://example.invalid/a.png}$",
            [],
        );
        expect(html).not.toMatch(/<a\b|<img\b|\bhref=|\bsrc=/);
    });

    it("still drops the model's own HTML", () => {
        // The KaTeX markup goes out as raw HTML; nothing else may.
        const html = renderAnswer('<img src="https://example.invalid/x.png"> <b>fett</b> $x$', []);
        expect(html).not.toContain("<img");
        expect(html).not.toContain("<b>");
        expect(html).toContain('class="katex"');
    });

    it("knows the siunitx units the models write", () => {
        const html = renderAnswer("$\\SI{235}{MPa}$ bei $20\\,\\celsius$", []);
        expect(html).not.toContain("katex-error");
        expect(html).not.toContain("var(--muted-foreground)");
    });

    it("renders a ```math fence as display math", () => {
        const html = renderAnswer("```math\nx^2\n```", []);
        expect(html).toContain('class="katex-display"');
        expect(html).not.toContain("<pre>");
    });

    it("renders math in thinking entries as well", () => {
        const html = renderMarkdown("Prüfe \\(R_m/R_{p0,2}\\) gegen\n$$\n1{,}2\n$$");
        expect(html.match(/class="katex"/g)).toHaveLength(2);
        expect(html).toContain('class="katex-display"');
    });

    it("leaves math in an inline code span alone", () => {
        const html = renderAnswer("Schreibe `$x$` oder `\\(x\\)`, das wird $y$.", []);
        expect(html).toContain("<code>$x$</code>");
        expect(html).toContain("<code>\\(x\\)</code>");
        expect(html.match(/class="katex"/g)).toHaveLength(1);
    });

    it("shows an unclosed display block as text, without throwing", () => {
        // What a stream ends on when the model never closes its block (the
        // reveal holds it back while it is open, see streamReveal).
        expect(() => renderAnswer("Es gilt\n\\[\nx = ", [])).not.toThrow();
        expect(() => renderAnswer("Es gilt\n$$\nx = ", [])).not.toThrow();
        expect(renderAnswer("Es gilt\n\\[\nx = ", [])).not.toContain("katex-error");
    });
});

describe("a claim's sentence", () => {
    it("renders the math of a checked sentence, without its list marker", () => {
        const html = renderSentence("- $R_{p0,2}$ liegt bei 235 MPa [Quelle 3].");
        expect(html).toContain('class="katex"');
        expect(html).not.toContain("<li>");
        expect(html).toContain("[Quelle 3]");
    });
});

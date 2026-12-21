import { describe, expect, it } from "vitest";
import type { Element, Root, RootContent } from "hast";
import { markTree, renderMarkdown, renderPainted, textOf } from "./markdown";

function elements(node: Root | Element): Element[] {
    const out: Element[] = [];
    for (const child of node.children as RootContent[]) {
        if (child.type === "element") out.push(child, ...elements(child));
    }
    return out;
}

const tags = (tree: Root) => elements(tree).map((e) => e.tagName);

describe("Markdown, drawn and nothing in it that runs or reaches out", () => {
    it("draws headings, lists, tables and code", () => {
        const tree = renderMarkdown("# T\n\n- a\n- b\n\n| x | y |\n|---|--:|\n| 1 | 2 |\n\n```\ncode\n```\n");
        expect(tags(tree)).toEqual(expect.arrayContaining(["h1", "ul", "li", "table", "td", "pre", "code"]));
    });

    it("never draws raw HTML", () => {
        const tree = renderMarkdown('<script>alert(1)</script>\n\n<div onclick="x()">hi</div>\n\ntext <b>bold</b>');
        expect(tags(tree)).not.toContain("script");
        expect(tags(tree)).not.toContain("div");
        expect(tags(tree)).not.toContain("b");
        expect(textOf(tree)).not.toContain("alert");
    });

    it("draws an image as its alternative text and fetches nothing", () => {
        const tree = renderMarkdown("![Schliffbild](https://example.org/x.png)");
        expect(tags(tree)).not.toContain("img");
        expect(textOf(tree)).toContain("Schliffbild");
        expect(JSON.stringify(tree)).not.toContain("example.org");
    });

    it("keeps a link only to the web or to mail, and opens it apart", () => {
        const tree = renderMarkdown("[a](https://example.org) [b](javascript:alert(1)) [c](#top) [d](mailto:x@example.org)");
        const links = elements(tree).filter((e) => e.tagName === "a");
        expect(links.map((a) => a.properties.href)).toEqual(["https://example.org", "mailto:x@example.org"]);
        expect(links[0].properties).toMatchObject({ target: "_blank", rel: "noopener noreferrer" });
        expect(JSON.stringify(tree)).not.toContain("javascript");
    });

    it("keeps only a task list's box, and that one cannot be ticked", () => {
        const tree = renderMarkdown("- [x] done\n- [ ] open\n");
        const boxes = elements(tree).filter((e) => e.tagName === "input");
        expect(boxes).toHaveLength(2);
        expect(boxes.every((b) => b.properties.disabled === true)).toBe(true);
    });

    it("drops every attribute it does not know", () => {
        const tree = renderMarkdown("# Title {#id}\n\ntext");
        for (const element of elements(tree)) {
            if (element.tagName !== "a" && element.tagName !== "input") {
                expect(Object.keys(element.properties).filter((k) => !["align", "start"].includes(k)))
                    .toEqual([]);
            }
        }
    });
});

describe("painting a drawn section", () => {
    it("wraps the evidence in marks, across an emphasis", () => {
        const tree = renderPainted("Die **Zugfestigkeit** lag bei 520 MPa.", ["Zugfestigkeit lag bei 520"], []);
        const marks = elements(tree).filter((e) => e.tagName === "mark");
        expect(marks.length).toBe(2);
        expect(marks.map((m) => textOf({ type: "root", children: m.children })).join(""))
            .toBe("Zugfestigkeit lag bei 520");
    });

    it("paints the terms where no evidence stands, and nothing without either", () => {
        const painted = renderPainted("Härte nach Brinell", ["anderer Satz ganz woanders"], ["Brinell"]);
        expect(tags(painted)).toContain("mark");
        expect(tags(renderPainted("Härte nach Brinell", [], []))).not.toContain("mark");
        const tree = renderMarkdown("abc");
        expect(markTree(tree, [])).toBe(tree);
    });
});

/**
 * Markdown, drawn — and nothing in it that runs or reaches out.
 *
 * A Markdown file in the holdings is somebody's file, and a file may say
 * anything: `<script>`, `<img src="https://…">`, `[x](javascript:…)`. So it is
 * parsed into a tree (micromark with GitHub's extensions, the same parser
 * family the application renders its answers with) and drawn from that tree
 * as Vue nodes, never as an HTML string:
 *
 *   * raw HTML is not drawn at all — `mdast-util-to-hast` leaves it out unless
 *     asked, and it is not asked;
 *   * only the elements and attributes on the lists below survive;
 *   * a link keeps its target only for `http`, `https` and `mailto`, and opens
 *     in a new tab without a referrer; a link inside the document (`#…`) is
 *     drawn as its text, because the page it would scroll is the host's;
 *   * an image is drawn as its alternative text: loading it would make the
 *     browser fetch whatever address the file names, and nothing leaves the
 *     house — not even a request.
 */
import type { Element, ElementContent, Root, RootContent, Text } from "hast";
import { fromMarkdown } from "mdast-util-from-markdown";
import { gfmFromMarkdown } from "mdast-util-gfm";
import { toHast } from "mdast-util-to-hast";
import { gfm } from "micromark-extension-gfm";
import { findEvidence, findTerms, type Range } from "./evidence";

/** The elements a rendered section may contain. */
const ELEMENTS = new Set([
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote",
    "pre", "code", "em", "strong", "del", "a", "table", "thead", "tbody", "tr",
    "th", "td", "hr", "br", "input", "sup", "section", "span",
]);

/** The attributes each may keep, by hast property name. */
const ATTRIBUTES: Record<string, readonly string[]> = {
    a: ["href"],
    th: ["align"],
    td: ["align"],
    ol: ["start"],
    input: ["type", "checked", "disabled"],
};

const SAFE_LINK = /^(?:https?:|mailto:)/i;

/** The tree of a Markdown text, made safe to draw. */
export function renderMarkdown(source: string): Root {
    const mdast = fromMarkdown(source, {
        extensions: [gfm()],
        mdastExtensions: [gfmFromMarkdown()],
    });
    const tree = toHast(mdast) as Root;
    return { type: "root", children: clean(tree.children) as RootContent[] };
}

function clean(nodes: readonly (RootContent | ElementContent)[]): ElementContent[] {
    const out: ElementContent[] = [];
    for (const node of nodes) {
        if (node.type === "text") {
            out.push({ type: "text", value: node.value });
        } else if (node.type === "element") {
            out.push(...cleanElement(node));
        }
        // Comments, raw HTML and doctypes are not drawn.
    }
    return out;
}

function cleanElement(node: Element): ElementContent[] {
    const tag = node.tagName;
    if (tag === "img") {
        const alt = String(node.properties?.alt ?? "").trim();
        return alt ? [{ type: "element", tagName: "span", properties: { dataImage: "" },
                        children: [{ type: "text", value: alt }] }] : [];
    }
    const children = clean(node.children);
    if (!ELEMENTS.has(tag)) return children;
    const properties: Record<string, string | number | boolean> = {};
    for (const name of ATTRIBUTES[tag] ?? []) {
        const value = node.properties?.[name];
        if (value === undefined || value === null || value === false) continue;
        properties[name] = typeof value === "boolean" || typeof value === "number"
            ? value : String(value);
    }
    if (tag === "input") {
        // Only the box of a task list item, and never one that can be ticked.
        if (properties.type !== "checkbox") return [];
        properties.disabled = true;
    }
    if (tag === "a") {
        const href = String(properties.href ?? "");
        if (!SAFE_LINK.test(href)) {
            return [{ type: "element", tagName: "span", properties: {}, children }];
        }
        properties.target = "_blank";
        properties.rel = "noopener noreferrer";
    }
    return [{ type: "element", tagName: tag, properties, children }];
}

/** The text of a tree, in reading order — what a person sees, and what the
 *  painted ranges are offsets into. */
export function textOf(tree: Root): string {
    let out = "";
    walkText(tree, (node) => {
        out += node.value;
    });
    return out;
}

function walkText(node: Root | Element, visit: (node: Text, parent: Root | Element, index: number) => void) {
    for (let i = 0; i < node.children.length; i++) {
        const child = node.children[i];
        if (child.type === "text") visit(child, node, i);
        else if (child.type === "element") walkText(child, visit);
    }
}

/**
 * The tree with `ranges` of its text wrapped in `<mark>` — text nodes split
 * where a range starts or ends, so a sentence over an emphasis is painted in
 * both halves.
 */
export function markTree(tree: Root, ranges: readonly Range[]): Root {
    if (!ranges.length) return tree;
    let offset = 0;
    const edits: { parent: Root | Element; index: number; parts: ElementContent[] }[] = [];
    walkText(tree, (node, parent, index) => {
        const start = offset;
        const end = offset + node.value.length;
        offset = end;
        const parts: ElementContent[] = [];
        let at = start;
        for (const range of ranges) {
            if (range.end <= start || range.start >= end) continue;
            const from = Math.max(range.start, start);
            const to = Math.min(range.end, end);
            if (from > at) parts.push({ type: "text", value: node.value.slice(at - start, from - start) });
            parts.push({ type: "element", tagName: "mark", properties: {},
                         children: [{ type: "text", value: node.value.slice(from - start, to - start) }] });
            at = to;
        }
        if (!parts.length) return;
        if (at < end) parts.push({ type: "text", value: node.value.slice(at - start) });
        edits.push({ parent, index, parts });
    });
    // Back to front, so an index still points where it did.
    for (const edit of edits.reverse()) {
        (edit.parent.children as ElementContent[]).splice(edit.index, 1, ...edit.parts);
    }
    return tree;
}

/** A section rendered and painted: the evidence where it stands in the drawn
 *  text, else the search terms. */
export function renderPainted(source: string, passages: readonly string[],
                              terms: readonly string[]): Root {
    const tree = renderMarkdown(source);
    if (!passages.length && !terms.length) return tree;
    const text = textOf(tree);
    const evidence = passages.length ? findEvidence(text, passages) : [];
    return markTree(tree, evidence.length ? evidence : findTerms(text, terms));
}

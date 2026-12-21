import katex from "katex";
import { remark } from "remark";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import remarkRehype from "remark-rehype";
import rehypeStringify from "rehype-stringify";
import { visit } from "unist-util-visit";
import type { Element, Root, Text } from "hast";
import { citationBracket, expandCitationBody, pictureUrl } from "./citations";

/**
 * Markdown → HTML for the agent chat, following the mdeo-cloud remark/rehype
 * setup. Two entry points:
 *
 * - {@link renderMarkdown} for plain agent output (thinking entries).
 * - {@link renderAnswer} additionally turns `[n]` markers into clickable
 *   citation buttons for the known source numbers (step 6) and turns item
 *   references (`![Beschreibung](quelle:N)`, N a picture source from
 *   find_figures) into inline pictures, each carrying the ADDRESS of the item
 *   it shows so the gallery can hand it to whoever owns its type.
 *
 * Raw HTML in the model output is intentionally **not** passed through
 * (`allowDangerousHtml: false`): the answer is rendered with `v-html`, and the
 * text comes from an LLM, so escaping embedded HTML removes the obvious script
 * injection vector. GFM tables/strikethrough still render — they arrive as
 * proper markdown nodes, not raw HTML.
 *
 * Images are an ALLOWLIST: a markdown image survives only when it points at a
 * figure source of THIS answer (`quelle:N`); every other image is dropped, so
 * the LLM can never make the browser fetch an arbitrary external URL (privacy /
 * DSGVO — nothing leaves the house — and no tracking-pixel exfil vector).
 *
 * Math renders through remark-math + KaTeX in every entry point: the corpus is
 * materials engineering, so `$R_{p0,2}$` in an answer is the normal case, not
 * an exotic one, and without a math pass those dollars stand in the chat as raw
 * text. KaTeX runs locally and emits only markup (no scripts, no fetches), so
 * the `v-html` stance above is unchanged (see `rehypeMath`).
 */

/** Code, in either form — math rewriting must not reach into it: a
 *  backslash-bracket in code is code, and an escaped dollar inside a code span
 *  would render its backslash (code spans know no escapes). */
const CODE_SPANS = /(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|``[\s\S]*?``|`[^`\n]*`)/;

/**
 * One math run of either spelling, or a stray dollar — in ONE pass, so a
 * formula is read once and nothing inside it is read again (`\\[2pt]` in an
 * aligned block is a line break, not a display opener). In order: display
 * `$$…$$`, display `\[…\]`, inline `\(…\)`, inline `$…$` by Pandoc's rules
 * (the opener not followed by whitespace, the closer not preceded by it and
 * not followed by a digit — plus: the opener not preceded by a digit, since
 * "5$, 10$" is two prices), and last a dollar that is none of these.
 */
const MATH_RUN = new RegExp(
    [
        String.raw`(\$\$[\s\S]+?\$\$)`,
        String.raw`(?<!\\)\\\[([\s\S]+?)\\\]`,
        String.raw`(?<!\\)\\\((.+?)\\\)`,
        String.raw`((?<![\d\\])\$(?!\s)(?:\\.|[^\\$\n])+?(?<![\s\\])\$(?!\d))`,
        String.raw`(?<!\\)\$`,
    ].join("|"),
    "g",
);

/** Whether a bracket body is a citation's (`1`, `Quelle 2, 3`): `\[1\]` is a
 *  model escaping the brackets of its source number, not a formula. */
function isCitationBody(body: string): boolean {
    const bracket = `[${body.trim()}]`;
    return citationBracket().exec(bracket)?.[0] === bracket;
}

/**
 * A display formula, wherever the model put it. On lines of its own it becomes
 * a fenced block (`$$` alone on a line, the body, `$$`) at the line's
 * indentation, which interrupts a paragraph and stays inside a list item.
 * Inside a line — a sentence, a list item, a table cell — it stays where it
 * is, as inline math in display style: a block there would end the list or
 * break the row. remark-math on its own reads `$$E = mc^2$$` alone on a line
 * as INLINE math at text size, and that is how the models mostly write it.
 */
function displayMath(
    text: string,
    start: number,
    end: number,
    tex: string,
    lineAtStart: boolean,
): string {
    const lineStart = text.lastIndexOf("\n", start - 1) + 1;
    const indent = text.slice(lineStart, start);
    let lineEnd = text.indexOf("\n", end);
    if (lineEnd < 0) lineEnd = text.length;
    const ownLines =
        !indent.trim() && !text.slice(end, lineEnd).trim() && (lineStart > 0 || lineAtStart);
    const lines = tex.split("\n").map((l) => l.trim()).filter(Boolean);
    if (ownLines) return `$$\n${lines.map((l) => indent + l).join("\n")}\n${indent}$$`;
    return `$\\displaystyle ${lines.join(" ")}$`;
}

/**
 * The models write math in two spellings: `$…$` / `$$…$$` (the markdown
 * convention) and `\(…\)` / `\[…\]` (the LaTeX one, which the Qwen models
 * reach for). remark-math reads only the dollars — and the LaTeX spelling
 * cannot be recovered after parsing, because CommonMark eats `\(` as a
 * punctuation escape. So it is rewritten here, on the raw source, before remark
 * sees it.
 *
 * The dollars themselves are the second half. micromark's math reads `$ … $`
 * like a code span — padding allowed — so two stray dollars in a sentence
 * ("5 $ und 3 $") would silently become a formula. Every dollar that does not
 * form a valid run is escaped instead, so it renders as the dollar it is.
 */
function normalizeMathDelimiters(source: string): string {
    return source
        .split(CODE_SPANS)
        .map((part, i, parts) => {
            if (i % 2 === 1) return part; // code, untouched
            // A part after a code span starts mid-line, unless the code ended one.
            const lineAtStart = i === 0 || parts[i - 1].endsWith("\n");
            return part.replace(MATH_RUN, (match: string, ...groups: unknown[]) => {
                const [dollars, bracket, paren, inline, offset, text] = groups as [
                    string | undefined, string | undefined, string | undefined,
                    string | undefined, number, string,
                ];
                const end = offset + match.length;
                if (dollars) {
                    return displayMath(text, offset, end, dollars.slice(2, -2), lineAtStart);
                }
                if (bracket !== undefined) {
                    return isCitationBody(bracket)
                        ? match
                        : displayMath(text, offset, end, bracket, lineAtStart);
                }
                if (paren !== undefined) return `$${paren.trim()}$`;
                return inline ? match : "\\$";
            });
        })
        .join("");
}

/** siunitx spellings the models reach for in a materials answer
 *  (`\SI{235}{MPa}`), which KaTeX does not know — plain units only. */
const MACROS: Readonly<Record<string, string>> = {
    "\\SI": "#1\\,\\mathrm{#2}",
    "\\qty": "#1\\,\\mathrm{#2}",
    "\\si": "\\mathrm{#1}",
    "\\unit": "\\mathrm{#1}",
    "\\num": "#1",
    "\\celsius": "{^\\circ\\mathrm{C}}",
};

const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
const escapeHtml = (s: string) => s.replace(/[&<>"]/g, (c) => ESCAPES[c]);

/** Formulas already drawn. A streamed answer is rendered again at every step
 *  of its reveal, and its formulas with it; the markup of one never changes. */
const drawn = new Map<string, string>();
const DRAWN_MAX = 500;

/** One formula as KaTeX markup. Never throws: a formula KaTeX cannot read
 *  stands as its source in the muted colour — a broken `\frac{` must not take
 *  the answer around it down. The parse error is not shown: KaTeX would put
 *  it in a native `title`, and the app has none (`noNativeTitle.test.ts`). */
function renderTex(tex: string, displayMode: boolean): string {
    const key = `${displayMode ? "D" : "I"}${tex}`;
    let html = drawn.get(key);
    if (html === undefined) {
        if (drawn.size >= DRAWN_MAX) drawn.clear();
        html = drawTex(tex, displayMode);
        drawn.set(key, html);
    }
    return html;
}

function drawTex(tex: string, displayMode: boolean): string {
    try {
        return katex.renderToString(tex, {
            displayMode,
            throwOnError: false,
            // Unicode in math mode ("$Härte$") is the normal case here.
            strict: "ignore",
            // No \href, \url, \includegraphics: nothing a formula says may make
            // the browser fetch anything (nothing leaves the house).
            trust: false,
            errorColor: "var(--muted-foreground)",
            macros: { ...MACROS },
        }).replace(KATEX_ERROR_TITLE, "$1");
    } catch {
        return `<span class="katex-error">${escapeHtml(tex)}</span>`;
    }
}

/** The `title` KaTeX gives a formula it could not parse. */
const KATEX_ERROR_TITLE = /(<span class="katex-error") title="[^"]*"/g;

/**
 * Rehype transform: no element of an answer carries a `title`. Markdown has
 * one for every link and image (`[text](url "title")`), and the browser would
 * show it as a native tooltip — the one kind the app does not draw.
 */
function rehypeNoTitles() {
    return (tree: Root) => {
        visit(tree, "element", (node: Element) => {
            if (node.properties && "title" in node.properties) delete node.properties.title;
        });
    };
}

/** The text of a hast node. */
function textOf(node: Element | Text): string {
    if (node.type === "text") return node.value;
    return node.children
        .map((c) => (c.type === "element" || c.type === "text" ? textOf(c) : ""))
        .join("");
}

const MATH_CLASSES = ["language-math", "math-inline", "math-display"];

/**
 * Rehype transform: every math node remark-math made — `code.math-inline`,
 * `pre > code.math-display`, a ```` ```math ```` fence — replaced by KaTeX's
 * markup, as a raw node. Rendered here rather than through rehype-katex so the
 * KaTeX that draws a formula is the one whose stylesheet the app loads
 * (`main.ts`): rehype-katex brought its own older copy (0.16 under the 0.18
 * stylesheet), and one version's markup under another's stylesheet is a layout
 * that is almost right.
 *
 * The raw node is why the stringifier allows raw HTML. remark-rehype runs
 * without `allowDangerousHtml`, so the model's own HTML is gone before this
 * point, and the only raw nodes in the tree are KaTeX's — which escapes what
 * it is given and, with `trust: false`, emits no link and no image.
 */
function rehypeMath() {
    return (tree: Root) => {
        visit(tree, "element", (node: Element, index, parent) => {
            if (!parent || index === undefined) return;
            let code: Element | undefined = node;
            if (node.tagName === "pre") {
                const inner = node.children.filter((c) => c.type === "element");
                code = inner.length === 1 ? inner[0] : undefined;
            } else if (node.tagName !== "code") {
                return;
            }
            if (code?.tagName !== "code") return;
            const classes = Array.isArray(code.properties?.className)
                ? code.properties.className.map(String)
                : [];
            if (!classes.some((c) => MATH_CLASSES.includes(c))) return;
            // A fence (`pre`) is display math, whatever its class says.
            const display = node.tagName === "pre" || classes.includes("math-display");
            parent.children.splice(index, 1, {
                type: "raw",
                value: renderTex(textOf(code), display),
            });
            return index + 1;
        });
    };
}

/** The minimal source shape the renderer needs: the citation number and, for a
 *  picture source (find_figures), what it takes to show it. Structurally a
 *  subset of the store's `Source`, so the raw `sources[]` can be passed in. */
export interface AnswerSource {
    no: number;
    /** The ADDRESS of the cited item, as the backend emits it beside every
     *  citation. Carried into the rendered span so the gallery can hand the
     *  item to whoever owns its type — the host draws a picture, a plugin may
     *  draw the thing. Absent on an answer stored before stage 7. */
    file_id?: number;
    file_version?: number;
    item_id?: number;
    locator?: Record<string, unknown>;
    figure?: {
        figure_id?: number;
        /** Which kind of picture, and so where its bytes come from. Absent for
         *  a crop — which is every chat stored before a plugin made one. */
        item_type?: string;
        caption?: string | null;
        kind?: "figure" | "table" | string | null;
    } | null;
}

/** One embeddable item, resolved from a citation number. */
interface FigureRef {
    figureId: number;
    itemType: string;
    caption?: string;
    /** Where it sits, for whoever owns the type. The host never reads it. */
    fileId?: number;
    fileVersion?: number;
    locator?: Record<string, unknown>;
}

/**
 * Rehype transform: replace source markers in text nodes with
 * `<button class="citation" data-citation="n">[n]` for every `n` the answer
 * actually cites. The backend's canonical form is `[Quelle N]` (the agent
 * system prompt); bare `[N]` is accepted too, as are comma-separated lists and
 * ranges in a single bracket (`[Quelle 4,5]` / `[4, 5]` / `[Quelle 1-3]` /
 * `[Quelle 16, Quelle 39]`), each
 * number rendering as its own compact `[N]` button. Non-cited markers and
 * anything inside code/`pre` are left alone; clicks on `[data-citation]` are
 * delegated by the chat to open the PDF + sources.
 */
function rehypeCitations(validNrs: Set<number>, marks?: ReadonlyMap<number, string>) {
    return (tree: Root) => {
        visit(tree, "text", (node: Text, index, parent) => {
            if (!parent || index === undefined || parent.type !== "element") return;
            if (parent.tagName === "code" || parent.tagName === "pre") return;

            // A bracket body is a comma-separated list of single numbers or
            // ranges (hyphen or en-dash), each optionally led by the word:
            // `1`, `4, 5`, `1-3`, `Quelle 16, Quelle 39`.
            const re = citationBracket();
            const out: Array<Text | Element> = [];
            let last = 0;
            let match: RegExpExecArray | null;
            while ((match = re.exec(node.value)) !== null) {
                const nrs = expandCitationBody(match[1]).filter((nr) => validNrs.has(nr));
                if (nrs.length === 0) continue;
                if (match.index > last) {
                    out.push({ type: "text", value: node.value.slice(last, match.index) });
                }
                for (const nr of nrs) {
                    // The check's mark (2026-10-13): what the cited page
                    // said about the sentence this number stands in, as a
                    // data attribute the stylesheet colours and a reader
                    // can see at a glance.
                    const mark = marks?.get(nr);
                    out.push({
                        type: "element",
                        tagName: "button",
                        properties: {
                            type: "button",
                            className: ["citation"],
                            dataCitation: String(nr),
                            ...(mark ? { dataVerdict: mark } : {}),
                        },
                        children: [{ type: "text", value: `[${nr}]` }],
                    });
                }
                last = match.index + match[0].length;
            }
            if (out.length === 0) return;
            if (last < node.value.length) out.push({ type: "text", value: node.value.slice(last) });
            parent.children.splice(index, 1, ...out);
            // Continue past the nodes we just inserted (skip re-visiting them).
            return index + out.length;
        });
    };
}

/**
 * Parse a figure-reference image target into its source number. The backend
 * teaches the model `![Beschreibung](quelle:N)`; a few tolerant spellings are
 * accepted (`Quelle 5`, `#5`, bare `5`, `bild:5`). Anything else — a real URL,
 * a path — returns null and the image is dropped.
 */
function parseFigureRef(src: string): number | null {
    const m = src
        .trim()
        .match(/^(?:quelle|source|fig(?:ure)?|bild|abb(?:ildung)?|tab(?:elle)?)?\s*[:#-]?\s*(\d+)$/i);
    return m ? Number(m[1]) : null;
}

/** The inline crop of one figure source: `<span class="agent-fig">` with its
 *  picture and, when there is one, its caption. */
function figureElement(fig: FigureRef, nr: number | null, caption: string): Element {
    const children: Element[] = [
        {
            type: "element",
            tagName: "img",
            properties: {
                src: pictureUrl(fig.figureId, fig.itemType),
                alt: caption || "Abbildung",
                loading: "lazy",
                className: ["agent-fig-img"],
            },
            children: [],
        },
    ];
    if (caption) {
        children.push({
            type: "element",
            tagName: "span",
            properties: { className: ["agent-fig-cap"] },
            children: [{ type: "text", value: caption }],
        });
    }
    return {
        type: "element",
        tagName: "span",
        properties: {
            className: ["agent-fig"],
            dataCitation: nr !== null ? String(nr) : undefined,
            // The ADDRESS, so the gallery can hand this item to
            // whoever owns its type rather than only its picture URL.
            // Read back out of the DOM by `AgentMessage.openGallery`,
            // which is where the order of the items in the answer is.
            dataItemType: fig.itemType,
            dataItemId: String(fig.figureId),
            dataFileId: fig.fileId != null ? String(fig.fileId) : undefined,
            dataFileVersion: fig.fileVersion != null ? String(fig.fileVersion) : undefined,
            dataLocator: fig.locator ? JSON.stringify(fig.locator) : undefined,
        },
        children,
    };
}

/**
 * Rehype transform over `img` nodes: a markdown image whose target names a
 * figure source of this answer becomes an inline crop
 * (`<span class="agent-fig" data-citation="N"><img …><span class="agent-fig-cap">…`);
 * clicking it opens the report at the figure's page (same `[data-citation]`
 * delegation as the `[n]` buttons). Every other image is removed — the LLM
 * never triggers a fetch to an external host (see the module note). Only
 * `<span>`/`<img>` are emitted, so the result is valid inside a `<p>`.
 */
function rehypeFigures(figures: Map<number, FigureRef>) {
    return (tree: Root) => {
        visit(tree, "element", (node: Element, index, parent) => {
            if (node.tagName !== "img" || !parent || index === undefined) return;
            const src = typeof node.properties?.src === "string" ? node.properties.src : "";
            const alt = typeof node.properties?.alt === "string" ? node.properties.alt : "";
            const nr = parseFigureRef(src);
            const fig = nr !== null ? figures.get(nr) : undefined;
            if (!fig) {
                // Not an internal figure reference — drop the image, keep any alt
                // text so a mislabelled reference still reads as words.
                const repl: Text[] = alt.trim() ? [{ type: "text", value: alt }] : [];
                parent.children.splice(index, 1, ...repl);
                return index;
            }
            const caption = (alt.trim() || fig.caption || "").trim();
            parent.children.splice(index, 1, figureElement(fig, nr, caption));
            // Continue past the span; do NOT descend into its inner <img> (its
            // picture src would not re-match and would be dropped).
            return index + 1;
        });
    };
}

/** Build the `no -> figure` lookup from an answer's sources (figure sources only).
 *
 *  Both the id and the TYPE are needed: a picture is fetched through the type
 *  that owns it, so a source carrying only an id is not a picture reference at
 *  all — it falls through below and keeps its alt text, rather than being
 *  addressed under a type nobody said it had. */
function figureMap(sources: readonly AnswerSource[]): Map<number, FigureRef> {
    const map = new Map<number, FigureRef>();
    for (const s of sources) {
        const id = s.figure?.figure_id;
        const itemType = s.figure?.item_type;
        if (typeof id === "number" && itemType) {
            map.set(s.no, { figureId: id, itemType,
                            caption: s.figure?.caption ?? undefined,
                            fileId: s.file_id, fileVersion: s.file_version,
                            locator: s.locator });
        }
    }
    return map;
}

export function renderMarkdown(source: string): string {
    return remark()
        .use(remarkGfm)
        .use(remarkMath)
        .use(remarkRehype)
        // Plain output (thinking / questions) carries no figures; strip any
        // image so no external URL is ever fetched from LLM text.
        .use(rehypeFigures, new Map())
        .use(rehypeNoTitles)
        .use(rehypeMath)
        .use(rehypeStringify, { allowDangerousHtml: true })
        .processSync(normalizeMathDelimiters(source))
        .toString();
}

/** A block's leading mark — list marker, heading, quote, table bar. */
const BLOCK_LEAD = /^\s*(?:[-*+•]|\d+[.)]|#{1,6}|>|\|)\s+/;

/** One sentence quoted out of an answer (a checked claim), rendered as it read
 *  there: its formulas drawn, its markers plain text. The mark of the block
 *  it came from goes — a claim is a sentence, not a one-item list. */
export function renderSentence(source: string): string {
    return renderMarkdown(source.replace(BLOCK_LEAD, ""));
}

/** Like {@link renderMarkdown}, but with clickable `[n]` citations and inline
 *  figures. Pass the answer's `sources[]` (citation numbers + figure payloads).
 *  `alsoCited` adds numbers that are citable before the answer's own sources
 *  exist — a streaming answer's live registry, so `[Quelle 4]` is a pill from
 *  the moment it is shown instead of turning into one at the end. */
export function renderAnswer(
    source: string,
    sources: readonly AnswerSource[],
    alsoCited: readonly number[] = [],
    marks?: ReadonlyMap<number, string>,
): string {
    return remark()
        .use(remarkGfm)
        .use(remarkMath)
        .use(remarkRehype)
        .use(rehypeCitations, new Set([...sources.map((s) => s.no), ...alsoCited]), marks)
        .use(rehypeFigures, figureMap(sources))
        .use(rehypeNoTitles)
        .use(rehypeMath)
        .use(rehypeStringify, { allowDangerousHtml: true })
        .processSync(normalizeMathDelimiters(source))
        .toString();
}

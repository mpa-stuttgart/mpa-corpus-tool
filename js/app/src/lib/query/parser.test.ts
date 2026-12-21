/**
 * The acceptance suite of docs/develop/query-language.md §12 — criterion by criterion, plus the
 * §6 "never hard-fail" behaviour and the §3.2 multi-value rules.
 *
 * These tests are the contract check: the block UI, the interpretation line and
 * the backend compiler all read the AST this file pins down.
 */
import { describe, expect, it } from "vitest";
import { parse, parseSimple } from "./parser";
import { serialize } from "./serialize";
import { resolveDateToken } from "./dates";
import { TEST_REGISTRY } from "./fixtures";
import { FILTER_REGISTRY } from "./registry";
import { MPA_REGISTRY } from "./testCorpus";
import type { Ast, Diagnostic, DiagnosticCode, FilterNode, QueryNode, TextNode } from "./types";

const p = (q: string): Ast => parse(q, TEST_REGISTRY);

/** The root, asserted non-null — every criterion below expects a tree. */
function root(q: string): QueryNode {
    const node = p(q).root;
    expect(node, `"${q}" parsed to nothing`).not.toBeNull();
    return node!;
}

function codes(ast: Ast): DiagnosticCode[] {
    return ast.diagnostics.map((d) => d.code);
}

function diagnostic(ast: Ast, code: DiagnosticCode): Diagnostic {
    const hit = ast.diagnostics.find((d) => d.code === code);
    expect(hit, `no ${code} diagnostic in ${JSON.stringify(codes(ast))}`).toBeDefined();
    return hit!;
}

function text(node: QueryNode): TextNode {
    expect(node.kind).toBe("text");
    return node as TextNode;
}

function filter(node: QueryNode): FilterNode {
    expect(node.kind).toBe("filter");
    return node as FilterNode;
}

/** Children of an `and`/`or` node. */
function children(node: QueryNode): QueryNode[] {
    expect(["and", "or"]).toContain(node.kind);
    return (node as { children: QueryNode[] }).children;
}

describe("§12 acceptance criteria", () => {
    it("1. `rechnung müller` — AND of two analyzed terms", () => {
        const node = root("rechnung müller");
        expect(node.kind).toBe("and");
        const parts = children(node).map(text);
        expect(parts.map((t) => [t.mode, t.value])).toEqual([
            ["analyzed", "rechnung"],
            ["analyzed", "müller"],
        ]);
        // Spans point at the source (the blocks and the highlighting key off them).
        expect(parts[1].span).toEqual([9, 15]);
    });

    it("2. `\"offene rechnung\"` — one phrase term", () => {
        const node = text(root('"offene rechnung"'));
        expect(node.mode).toBe("phrase");
        expect(node.value).toBe("offene rechnung");
    });

    it("3. `=\"Rechnung\"` — exact, case preserved", () => {
        const node = text(root('="Rechnung"'));
        expect(node.mode).toBe("exact");
        expect(node.value).toBe("Rechnung");
    });

    it("4. wildcards and fuzzy", () => {
        const wild = text(root("rechn*"));
        expect(wild.mode).toBe("wildcard");
        expect(wild.value).toBe("rechn*");

        const fuzzy = text(root("rechnung~1"));
        expect(fuzzy.mode).toBe("fuzzy");
        expect(fuzzy.value).toBe("rechnung");
        expect(fuzzy.fuzziness).toBe(1);

        // Bare `~` is the documented default of 2 (§4.1).
        expect(text(root("rechnung~")).fuzziness).toBe(2);
    });

    it("5. `status:open,pending` — one filter clause, two values (OR)", () => {
        const node = filter(root("status:open,pending"));
        expect(node.field).toBe("status");
        expect(node.op).toBe(":");
        expect(node.values.map((v) => v.value)).toEqual(["open", "pending"]);
        expect(node.values[0].label).toBe("Offen");
        expect(node.span).toEqual([0, "status:open,pending".length]);
    });

    it("5b. `status:(open OR pending)` — same AST as the comma list", () => {
        const grouped = filter(root("status:(open OR pending)"));
        expect(grouped.op).toBe(":");
        expect(grouped.values.map((v) => v.value)).toEqual(["open", "pending"]);
    });

    it("6. `-status:closed` — not wrapping a filter", () => {
        const node = root("-status:closed");
        expect(node.kind).toBe("not");
        const inner = filter((node as { child: QueryNode }).child);
        expect(inner.field).toBe("status");
        expect(inner.values.map((v) => v.value)).toEqual(["closed"]);

        // The keyword spelling produces the identical shape (bar the offsets).
        expect(stripSpans(root("NOT status:closed"))).toEqual(stripSpans(node));
    });

    it("7. `a OR b AND c` — or(a, and(b, c))", () => {
        const node = root("a OR b AND c");
        expect(node.kind).toBe("or");
        const [left, right] = children(node);
        expect(text(left).value).toBe("a");
        expect(right.kind).toBe("and");
        expect(children(right).map((c) => text(c).value)).toEqual(["b", "c"]);
    });

    it("8. `(a OR b) AND c` — and(group(or(a, b)), c)", () => {
        const node = root("(a OR b) AND c");
        expect(node.kind).toBe("and");
        const [group, c] = children(node);
        expect(group.kind).toBe("group");
        const inner = (group as { child: QueryNode }).child;
        expect(inner.kind).toBe("or");
        expect(children(inner).map((n) => text(n).value)).toEqual(["a", "b"]);
        expect(text(c).value).toBe("c");
    });

    it("9. `created:>-7d` — relative token kept raw, resolved at execution time", () => {
        const node = filter(root("created:>-7d"));
        expect(node.op).toBe(":>");
        expect(node.values[0].raw).toBe("-7d");
        expect(node.values[0].value).toBe("-7d");

        // Resolution is a separate step against the execution clock.
        const now = new Date(2026, 6, 30);
        expect(resolveDateToken("-7d", now)).toEqual({ from: "2026-07-23", to: "2026-07-30" });
    });

    it("10. `amount:100..500` — inclusive range with numeric values", () => {
        const node = filter(root("amount:100..500"));
        expect(node.op).toBe("..");
        expect(node.values.map((v) => v.value)).toEqual([100, 500]);
    });

    it("11. `tags:*` — exists; `-tags:*` — negated exists", () => {
        const exists = filter(root("tags:*"));
        expect(exists.op).toBe("exists");
        expect(exists.values).toEqual([]);

        const empty = root("-tags:*");
        expect(empty.kind).toBe("not");
        expect(filter((empty as { child: QueryNode }).child).op).toBe("exists");
    });

    it("12. `bank or sparkasse` — a connective whatever its case", () => {
        // Amended: the criterion originally demanded that a lowercase `or` stay
        // a search word. In this field a typed `oder` means the connective —
        // answering it with a block for the word "oder" is what users report as
        // broken. Prose keeps its words in the plain field, which has no
        // operators at all.
        expect(root("bank or sparkasse").kind).toBe("or");
        expect(root("bank OR sparkasse").kind).toBe("or");
        expect(root("bank Or sparkasse").kind).toBe("or");
        // Quotes are the escape hatch for searching the word itself.
        const quoted = root('bank "or" sparkasse');
        expect(quoted.kind).toBe("and");
        expect(children(quoted).map((c) => text(c).value)).toEqual(["bank", "or", "sparkasse"]);
        // A word that merely STARTS with a keyword is still a word.
        expect(root("bank order sparkasse").kind).toBe("and");
    });

    it("13. duplicate filters merge into one OR clause", () => {
        const ast = p("status:open status:pending");
        const node = filter(ast.root!);
        expect(node.values.map((v) => v.value)).toEqual(["open", "pending"]);
        const info = diagnostic(ast, "merged_duplicate_field");
        expect(info.severity).toBe("info");
        expect(info.params).toMatchObject({ field: "status", count: 2 });
    });

    it("14. unknown field — analyzed term plus a `did you mean`", () => {
        const ast = p("foo:bar");
        const node = text(ast.root!);
        expect(node.mode).toBe("analyzed");
        expect(node.value).toBe("foo:bar");
        expect(diagnostic(ast, "unknown_field").severity).toBe("warning");

        // Within edit distance 2 of a registry key -> suggestion.
        const near = p("statu:open");
        expect(diagnostic(near, "unknown_field").suggestion).toEqual({
            label: "status",
            replacement: "status:open",
        });
    });

    it("15. `status:(open` — group closed implicitly, still yields the clause", () => {
        const ast = p("status:(open");
        const node = filter(ast.root!);
        expect(node.values.map((v) => v.value)).toEqual(["open"]);
        expect(codes(ast)).toContain("unbalanced_paren");
        expect(ast.diagnostics.every((d) => d.severity !== "error")).toBe(true);
    });

    // Criterion 16 of docs/develop/query-language.md §12 read "no regex"; the feature was asked for
    // afterwards, so the criterion is now its opposite — a slashed token IS a
    // pattern, and only an unclosed slash stays a word.
    it("16. `/rechnung/` — a regular expression, `mm/s` is not", () => {
        const node = text(root("/rechnung/"));
        expect(node.mode).toBe("regex");
        expect(node.value).toBe("rechnung");

        expect(text(root("mm/s")).mode).toBe("analyzed");
        expect(text(root("/offen")).value).toBe("/offen");
        expect(text(root("/")).value).toBe("/");
    });

    it("17. empty input — no constraints, no diagnostics", () => {
        for (const q of ["", "   ", "\t\n"]) {
            const ast = p(q);
            expect(ast.root).toBeNull();
            expect(ast.diagnostics).toEqual([]);
        }
    });

    it("18. serialize(parse(q)) re-parses to the identical AST", () => {
        const queries = [
            "rechnung müller",
            '"offene rechnung"',
            '="Rechnung"',
            "rechn*",
            "rechnung~1",
            "rechnung~",
            "status:open,pending",
            "-status:closed",
            "a OR b AND c",
            "(a OR b) AND c",
            "created:>-7d",
            "created:2026-01-31..2026-02-28",
            "amount:100..500",
            "amount:>=1000",
            "tags:*",
            "-tags:*",
            "bank or sparkasse",
            "/rechnung/",
            'assignee:"Anna Müller" status:open',
            "title:rechn*",
            "(status:open OR status:pending) -tags:* müller",
            'title:"a,b" amount:<5',
        ];
        for (const q of queries) {
            const once = p(q);
            const rendered = serialize(once, TEST_REGISTRY);
            const twice = parse(rendered, TEST_REGISTRY);
            expect(stripSpans(twice.root), `${q} -> ${rendered}`).toEqual(
                stripSpans(once.root),
            );
            // Idempotent: serializing the re-parse changes nothing further.
            expect(serialize(twice, TEST_REGISTRY)).toBe(rendered);
        }
    });
});

/**
 * Spans are source offsets, so they legitimately differ between the typed query
 * and its canonical form. Criterion 18 is about the *semantic* AST — compare
 * everything but the spans.
 */
function stripSpans(node: QueryNode | null): QueryNode | null {
    if (!node) return null;
    switch (node.kind) {
        case "text":
        case "filter":
            return { ...node, span: undefined } as unknown as QueryNode;
        case "not":
        case "group":
            return { ...node, child: stripSpans(node.child)! };
        case "and":
        case "or":
            return { ...node, children: node.children.map((c) => stripSpans(c)!) };
    }
}

describe("§6 never hard-fail", () => {
    it("keeps the field name as a term when the value is missing", () => {
        const ast = p("status:");
        expect(text(ast.root!).value).toBe("status");
        expect(diagnostic(ast, "empty_filter_value").severity).toBe("info");
    });

    it("reads `field: value` as `field:value`", () => {
        const ast = p("status: open");
        expect(filter(ast.root!).values.map((v) => v.value)).toEqual(["open"]);
        expect(diagnostic(ast, "space_after_colon").severity).toBe("info");
    });

    it("closes an unterminated quote at the end of the input", () => {
        const ast = p('"offene rechnung');
        expect(text(ast.root!).mode).toBe("phrase");
        expect(text(ast.root!).value).toBe("offene rechnung");
        expect(codes(ast)).toContain("unterminated_quote");
    });

    it("drops a trailing boolean operator", () => {
        for (const q of ["rechnung AND", "rechnung OR", "rechnung NOT"]) {
            const ast = p(q);
            expect(text(ast.root!).value).toBe("rechnung");
            expect(diagnostic(ast, "trailing_operator").severity).toBe("info");
        }
    });

    it("marks a trailing connective precisely enough to draw it", () => {
        // The field renders the dangling connective while it waits for the next
        // block — otherwise a typed `oder` leaves no trace until that block is
        // finished. It reads the word out of this diagnostic's span, so the span
        // has to cover the connective and reach the end of the query.
        for (const [query, word] of [
            ["rechnung oder", "oder"],
            ["rechnung UND", "UND"],
            ["rechnung nicht", "nicht"],
            ["rechnung ||", "||"],
        ]) {
            const ast = p(query);
            const diag = ast.diagnostics.filter((d) => d.code === "trailing_operator").pop()!;
            expect(query.slice(diag.span[0], diag.span[1]).trim(), query).toBe(word);
            expect(diag.span[1], query).toBeGreaterThanOrEqual(query.trimEnd().length);
        }
    });

    it("ignores a stray closing bracket", () => {
        const ast = p("rechnung)");
        expect(text(ast.root!).value).toBe("rechnung");
        expect(codes(ast)).toContain("unbalanced_paren");
    });

    it("keeps the last value of a comma list on a single-value field", () => {
        const ast = p("amount:100,200");
        expect(filter(ast.root!).values.map((v) => v.value)).toEqual([200]);
        expect(diagnostic(ast, "multi_value_not_allowed").severity).toBe("warning");
    });

    it("warns about an unsupported operator and falls back to `:`", () => {
        const ast = p("status:>open");
        expect(filter(ast.root!).op).toBe(":");
        expect(diagnostic(ast, "operator_not_supported").severity).toBe("warning");
    });

    it("warns about a value outside a known enum, with the nearest option", () => {
        const ast = p("status:opne");
        expect(diagnostic(ast, "unknown_enum_value").suggestion).toEqual({
            label: "Offen",
            replacement: "open",
        });
        // The clause survives — a warning never removes a constraint.
        expect(filter(ast.root!).values.map((v) => v.raw)).toEqual(["opne"]);
    });

    it("stays silent about enum values while the option list is unknown", () => {
        expect(codes(p("tags:sonderfall"))).toEqual([]);
    });

    it("refuses to negate a field that says it cannot be negated", () => {
        const ast = p("-archived:true");
        expect(ast.root!.kind).toBe("filter");
        expect(diagnostic(ast, "negation_not_supported").severity).toBe("warning");
    });

    it("drops only the typo tolerance on short terms, and clamps distances", () => {
        // `~` is what asks the ladder for variants and synonyms, so it keeps
        // its meaning on a short abbreviation; only the edit distance goes.
        const short = p("abc~");
        expect(text(short.root!).mode).toBe("fuzzy");
        expect(text(short.root!).fuzziness).toBeUndefined();
        expect(diagnostic(short, "fuzzy_too_short").severity).toBe("info");

        const clamped = p("rechnung~5");
        expect(text(clamped.root!).fuzziness).toBe(2);
        expect(codes(clamped)).toContain("fuzziness_clamped");
    });

    it("guards leading wildcards below the minimum term length", () => {
        const ast = p("*ab");
        expect(text(ast.root!).value).toBe("ab");
        expect(text(ast.root!).mode).toBe("analyzed");
        expect(diagnostic(ast, "leading_wildcard_too_short").severity).toBe("warning");
        // Long enough -> allowed.
        expect(text(root("*schweiss")).mode).toBe("wildcard");
    });

    it("caps clause count and nesting depth with an error diagnostic", () => {
        const many = p(Array.from({ length: 60 }, (_, i) => `term${i}`).join(" "));
        expect(diagnostic(many, "too_many_clauses").severity).toBe("error");

        const deep = p("(".repeat(12) + "a" + ")".repeat(12));
        expect(diagnostic(deep, "too_deep").severity).toBe("error");
    });

    it("treats an invalid number or date as a value-less clause plus a warning", () => {
        expect(diagnostic(p("amount:viel"), "invalid_number").severity).toBe("warning");
        expect(diagnostic(p("created:irgendwann"), "invalid_date").severity).toBe("warning");
        expect(diagnostic(p("archived:vielleicht"), "invalid_boolean").severity).toBe("warning");
    });

    it("drops the sign of a negative number and offers the fix", () => {
        const ast = p("amount:-100");
        expect(filter(ast.root!).values.map((v) => v.value)).toEqual([100]);
        const diag = diagnostic(ast, "negative_number");
        expect(diag.severity).toBe("warning");
        expect(diag.suggestion?.replacement).toBe("100");
        // Both ends of a range and an explicit comparison go the same way.
        expect(filter(p("amount:-100..-50").root!).values.map((v) => v.value)).toEqual([100, 50]);
        expect(filter(p("amount:>-100").root!).values.map((v) => v.value)).toEqual([100]);
    });

    it("reads an open range as the matching comparison", () => {
        const ast = p("amount:100..");
        expect(filter(ast.root!).op).toBe(":>=");
        expect(filter(ast.root!).values.map((v) => v.value)).toEqual([100]);
        expect(diagnostic(ast, "range_open_end").severity).toBe("info");
    });
});

describe("§3 filter clauses", () => {
    it("resolves aliases and casing to the registry key", () => {
        expect(filter(root("assignee:anna")).field).toBe("assigned_to");
        expect(filter(root("STATUS:OPEN")).values.map((v) => v.value)).toEqual(["open"]);
    });

    it("accepts a quoted value with spaces, commas and colons", () => {
        const node = filter(root('assignee:"Müller, Anna: Team A"'));
        expect(node.values.map((v) => v.value)).toEqual(["Müller, Anna: Team A"]);
    });

    it("treats `*` and `?` inside quotes as literals", () => {
        expect(text(root('"rechn*"')).mode).toBe("phrase");
        expect(filter(root('tags:"a*b"')).values[0].value).toBe("a*b");
    });

    it("resolves an enum label as well as its code", () => {
        expect(filter(root('status:"Offen"')).values.map((v) => v.value)).toEqual(["open"]);
    });

    it("negates a whole value set rather than distributing it", () => {
        const node = root("-status:open,pending");
        expect(node.kind).toBe("not");
        expect(filter((node as { child: QueryNode }).child).values).toHaveLength(2);
    });

    it("leaves duplicates of a single-value field alone", () => {
        const ast = p("amount:100 amount:200");
        expect(codes(ast)).not.toContain("merged_duplicate_field");
        expect(children(ast.root!)).toHaveLength(2);
    });
});

describe("simple mode", () => {
    it("makes every whitespace token an analyzed term, operators and all", () => {
        const ast = parseSimple('status:open AND "quoted" -x');
        const terms = children(ast.root!).map(text);
        expect(terms.every((t) => t.mode === "analyzed")).toBe(true);
        expect(terms.map((t) => t.value)).toEqual(["status:open", "AND", '"quoted"', "-x"]);
        expect(ast.diagnostics).toEqual([]);
    });

    it("yields no constraints for empty input", () => {
        expect(parseSimple("   ").root).toBeNull();
    });

    it("is losslessly re-parsable in advanced mode for bare words (§8)", () => {
        const simple = parseSimple("rechnung müller");
        const advanced = parse("rechnung müller", TEST_REGISTRY);
        expect(advanced.root).toEqual(simple.root);
    });
});

describe("the live registry", () => {
    it("holds nothing about a corpus — only the two text scopes", () => {
        // Six filter fields stood here until 2026-08-29, and they were the
        // MPA's. A field is declared by the step that states it now, so what
        // ships with the application is what is NOT a fact about a file: where
        // a search term is looked for.
        expect(FILTER_REGISTRY.map((f) => f.key)).toEqual(["content", "title"]);
        expect(FILTER_REGISTRY.every((f) => f.textScope)).toBe(true);
    });

    it("takes its filters from what the data set declares", () => {
        expect(MPA_REGISTRY.filter((f) => !f.textScope).map((f) => f.key)).toEqual([
            "doc_type",
            "customer",
            "material_group",
            "process",
            "standard",
            "test_date",
            "test_object",
            "summary",
            "topic",
            "material",
            "year",
        ]);
        // Six of them get a badge; the rest are reachable by typing. Which is
        // which is `facet` on the declaration and not a list in this repo.
        expect(MPA_REGISTRY.filter((f) => !f.textScope && f.values !== undefined)
            .map((f) => f.key)).toEqual([
            "doc_type", "material_group", "process", "standard",
        ]);
    });

    it("parses the year badge in both directions of its from/to control", () => {
        const range = filter(parse("jahr:2000..2010", MPA_REGISTRY).root!);
        expect(range.field).toBe("year");
        expect(range.op).toBe("..");
        expect(range.values.map((v) => v.value)).toEqual([2000, 2010]);

        expect(filter(parse("year:>2000", MPA_REGISTRY).root!).op).toBe(":>");
    });

    it("keeps `material` its own field and not an alias of material_group", () => {
        // It reached the parser as a search WORD until 2026-08-29 — the static
        // registry left it out because no badge exposed it — while the backend
        // had accepted `material:` as a filter the whole time (it is a field
        // without a column). Two registries, two answers to the same query.
        // One list now, so the browser reads it as the field it is.
        const ast = parse("material:1.4301", MPA_REGISTRY);
        expect(filter(ast.root!).field).toBe("material");
        // And a corpus that declares no such fact still reads it as a word.
        const bare = parse("material:1.4301", FILTER_REGISTRY);
        expect(text(bare.root!).value).toBe("material:1.4301");
        expect(codes(bare)).toContain("unknown_field");
    });
});

/**
 * Regular expressions and text scopes — asked for after the acceptance suite
 * was written, so they get their own section rather than a renumbered §12.
 */
describe("regular expressions", () => {
    it("reads a slashed token as a pattern and gives it back unchanged", () => {
        const node = text(root("/1\\.4\\d{3}/"));
        expect(node.mode).toBe("regex");
        expect(node.value).toBe("1\\.4\\d{3}");
        expect(serialize(p("/1\\.4\\d{3}/"), TEST_REGISTRY)).toBe("/1\\.4\\d{3}/");
    });

    it("keeps an escaped slash inside the pattern", () => {
        const node = text(root("/mm\\/s/"));
        expect(node.value).toBe("mm\\/s");
        expect(serialize(p("/mm\\/s/"), TEST_REGISTRY)).toBe("/mm\\/s/");
    });

    it("accepts the redundant `i` flag — the match ignores case anyway", () => {
        const ast = p("/riss/i");
        expect(text(ast.root!).value).toBe("riss");
        expect(ast.diagnostics).toEqual([]);
    });

    it("refuses a broken pattern instead of searching for its text", () => {
        const ast = p("/rechnung(/");
        expect(diagnostic(ast, "invalid_regex").severity).toBe("error");
    });

    it("caps the pattern length", () => {
        const ast = p(`/${"a".repeat(201)}/`);
        expect(codes(ast)).toContain("invalid_regex");
    });

    it("combines with negation and with filters", () => {
        const ast = p("status:open -/rechnung/");
        const and = ast.root as Extract<QueryNode, { kind: "and" }>;
        expect(and.kind).toBe("and");
        expect(and.children[1].kind).toBe("not");
        expect(serialize(ast, TEST_REGISTRY)).toBe("status:open -/rechnung/");
    });
});

describe("text scopes", () => {
    const live = (q: string): Ast => parse(q, FILTER_REGISTRY);

    it("scopes a term to the title or to the page text", () => {
        expect(text(live("titel:zugversuch").root!)).toMatchObject({
            scope: "title",
            mode: "analyzed",
            value: "zugversuch",
        });
        expect(text(live("inhalt:zugversuch").root!).scope).toBe("content");
    });

    it("keeps every match mode inside a scope", () => {
        expect(text(live('titel:"offene naht"').root!)).toMatchObject({
            scope: "title",
            mode: "phrase",
        });
        expect(text(live("inhalt:/MPA[- ]?\\d+/").root!)).toMatchObject({
            scope: "content",
            mode: "regex",
            value: "MPA[- ]?\\d+",
        });
        expect(text(live("titel:schweiß*").root!).mode).toBe("wildcard");
    });

    it("writes the canonical head back and re-parses to the same tree", () => {
        // The alias the user typed gives way to the registry key, exactly as it
        // does for a filter — a shared link carries one spelling.
        const cases: Array<[string, string]> = [
            ["titel:zugversuch", "title:zugversuch"],
            ["inhalt:riss", "content:riss"],
            ["titel:/MPA-\\d+/", "title:/MPA-\\d+/"],
        ];
        for (const [typed, canonical] of cases) {
            const once = live(typed);
            const written = serialize(once, FILTER_REGISTRY);
            expect(written).toBe(canonical);
            expect(serialize(live(written), FILTER_REGISTRY)).toBe(canonical);
        }
    });

    it("falls back to a search word when nothing follows the colon", () => {
        const ast = live("titel:");
        expect(text(ast.root!).value).toBe("titel");
        expect(text(ast.root!).scope).toBeUndefined();
        expect(codes(ast)).toContain("empty_filter_value");
    });

    it("is not a filter — the agent hand-off must not turn it into a badge", () => {
        expect(text(live("titel:zugversuch").root!).kind).toBe("text");
    });
});

/**
 * The keywords follow the UI language — `jahr:` in German, `year:` in English.
 * The AST does not: it carries the canonical key, which is what the backend
 * validates and what makes a query language-independent on the wire.
 */
describe("localized keywords", () => {
    // Against a declared corpus (`testCorpus`), because the field names ARE
    // the declaration since 2026-08-29: `jahr:` is the German name of the
    // `year` an MPA graph states, not a row this repository keeps.
    const DE = "de";
    const EN = "en-US";

    it("writes field heads in the UI language, whichever was typed", () => {
        for (const typed of ["jahr:2004", "year:2004"]) {
            const ast = parse(typed, MPA_REGISTRY);
            expect(filter(ast.root!).field).toBe("year");
            expect(serialize(ast, MPA_REGISTRY, DE)).toBe("jahr:2004");
            expect(serialize(ast, MPA_REGISTRY, EN)).toBe("year:2004");
        }
    });

    it("reads a field whose name has an umlaut, as the German UI writes it", () => {
        // The parser read field keys as ASCII until 2026-12-09: `prüfdatum:`
        // stopped at `pr`, and the clause became a search word with no
        // warning, although autocomplete and the serializer write it so.
        for (const [typed, key] of [
            ["prüfdatum:2020", "test_date"],
            ["prüfgegenstand:Rohr", "test_object"],
        ] as const) {
            const ast = parse(typed, MPA_REGISTRY, DE);
            expect(filter(ast.root!).field).toBe(key);
            expect(codes(ast)).toEqual([]);
            expect(serialize(ast, MPA_REGISTRY, DE)).toBe(typed);
        }
        expect(codes(parse("prüfdatm:2020", MPA_REGISTRY, DE))).toContain("unknown_field");
    });

    it("accepts every language's spelling, in both directions", () => {
        const heads: Array<[string, string]> = [
            ["typ:Bericht", "doc_type"],
            ["type:Bericht", "doc_type"],
            ["verfahren:FSW", "process"],
            ["norm:DIN", "standard"],
            ["standard:DIN", "standard"],
            ["kunde:Muster", "customer"],
        ];
        for (const [typed, key] of heads) {
            expect(filter(parse(typed, MPA_REGISTRY).root!).field).toBe(key);
        }
        expect(text(parse("titel:riss", MPA_REGISTRY).root!).scope).toBe("title");
        expect(text(parse("title:riss", MPA_REGISTRY).root!).scope).toBe("title");
    });

    it("reads and writes the boolean keywords in both languages", () => {
        const ast = parse("bank ODER sparkasse", MPA_REGISTRY);
        expect(ast.root!.kind).toBe("or");
        expect(serialize(ast, MPA_REGISTRY, DE)).toBe("bank ODER sparkasse");
        expect(serialize(ast, MPA_REGISTRY, EN)).toBe("bank OR sparkasse");
        expect(parse("bank OR sparkasse", MPA_REGISTRY).root!.kind).toBe("or");
        expect(parse("NICHT laser", MPA_REGISTRY).root!.kind).toBe("not");
    });

    it("reads the connectives of both languages in any case", () => {
        for (const source of ["bank oder sparkasse", "bank Oder sparkasse", "bank or sparkasse"]) {
            expect(parse(source, MPA_REGISTRY).root!.kind).toBe("or");
        }
        expect(parse("nicht laser", MPA_REGISTRY).root!.kind).toBe("not");
        expect(parse("laser und riss", MPA_REGISTRY).root!.kind).toBe("and");
    });

    it("writes the connective of the UI language, capitalized", () => {
        const ast = parse("bank oder sparkasse", MPA_REGISTRY);
        expect(serialize(ast.root, MPA_REGISTRY, DE)).toBe("bank ODER sparkasse");
        expect(serialize(ast.root, MPA_REGISTRY, EN)).toBe("bank OR sparkasse");
    });

    it("suggests the misspelled field in the language being written", () => {
        const de = diagnostic(parse("jahre2:2004", MPA_REGISTRY, DE), "unknown_field");
        expect(de.suggestion?.replacement).toBe("jahr:2004");
        const en = diagnostic(parse("yaer:2004", MPA_REGISTRY, EN), "unknown_field");
        expect(en.suggestion?.replacement).toBe("year:2004");
    });

    it("re-parses what it wrote, in either language", () => {
        // Spans differ — the two spellings have different lengths — but the
        // tree must not.
        const source = "typ:Bericht ODER jahr:2000..2010";
        for (const locale of [DE, EN]) {
            const once = parse(source, MPA_REGISTRY);
            const written = serialize(once, MPA_REGISTRY, locale);
            expect(stripSpans(parse(written, MPA_REGISTRY).root!)).toEqual(
                stripSpans(once.root!),
            );
        }
    });
});

/**
 * The UI-facing half of the query language: the block layout and the edits the
 * field performs on the AST (docs/develop/query-language.md §7.1–§7.4), and the interpretation line
 * (§7.6) that has to restate every acceptance query of §12 correctly.
 */
import { describe, expect, it } from "vitest";
import { parse } from "./parser";
import { serialize } from "./serialize";
import {
    appendClause,
    extendSelection,
    modeApplies,
    pendingOperator,
    removeNode,
    setFilterOp,
    setFilterValues,
    selectionCover,
    setRowOperator,
    setTextMode,
    selectedQuery,
    setTextTerm,
    spaceAction,
    toBlocks,
    toggleNegation,
} from "./edit";
import { interpret, interpretWithCount } from "./interpret";
import { TEST_REGISTRY } from "./fixtures";
import { MPA_REGISTRY } from "./testCorpus";
import type {
    FilterField,
    FilterNode,
    NodeOp,
    QueryNode,
    TextMode,
    TextNode,
} from "./types";

const p = (q: string) => parse(q, TEST_REGISTRY).root;
const write = (root: QueryNode | null) => serialize(root, TEST_REGISTRY);

/** A translate stub: German-ish wording, enough to see the structure. */
const DICT: Record<string, string> = {
    "query.interpret.and": " und ",
    "query.interpret.or": " oder ",
    "query.interpret.orValue": " oder ",
    "query.interpret.not": "nicht {clause}",
    "query.interpret.group": "({clause})",
    "query.interpret.eq": "{field} ist {value}",
    "query.interpret.gt": "{field} über {value}",
    "query.interpret.ge": "{field} ab {value}",
    "query.interpret.lt": "{field} unter {value}",
    "query.interpret.le": "{field} bis {value}",
    "query.interpret.range": "{field} von {from} bis {to}",
    "query.interpret.exists": "{field} vorhanden",
    "query.interpret.text": "{value}",
    "query.interpret.phrase": "die Wortfolge „{value}“",
    "query.interpret.exact": "genau „{value}“",
    "query.interpret.wildcard": "Muster {value}",
    "query.interpret.fuzzy": "ähnlich zu {value}",
    "query.interpret.regex": "Muster /{value}/",
    "query.interpret.in.content": "im Inhalt {clause}",
    "query.interpret.in.title": "im Titel {clause}",
    "query.interpret.results": "{count} Treffer",
    "test.status": "Status",
    "test.amount": "Betrag",
    "test.tags": "Schlagworte",
    "test.assignee": "Zuständig",
    "test.created": "Erstellt",
};

const translate = (key: string, params: Record<string, unknown> = {}) => {
    const template = DICT[key];
    if (template === undefined) return key;
    return template.replace(/\{(\w+)\}/g, (_, name) => String(params[name] ?? ""));
};

const say = (q: string) =>
    interpret(p(q), { registry: TEST_REGISTRY, translate });

describe("§7.1 block layout", () => {
    it("renders one block per clause, in source order", () => {
        const row = toBlocks(p("status:open rechnung"));
        expect(row.op).toBe("and");
        expect(row.items.map((i) => i.type)).toEqual(["clause", "clause"]);
        const first = row.items[0];
        expect(first.type === "clause" && first.node.kind).toBe("filter");
    });

    it("marks a negated clause and keeps the `not` as the block's owner", () => {
        const row = toBlocks(p("-status:closed"));
        const [block] = row.items;
        expect(block.negated).toBe(true);
        expect(block.owner.kind).toBe("not");
        expect(block.type === "clause" && block.node.kind).toBe("filter");
    });

    it("renders a group as a nested row with its own operator", () => {
        const row = toBlocks(p("(a OR b) AND c"));
        expect(row.op).toBe("and");
        const [group] = row.items;
        expect(group.type).toBe("group");
        if (group.type !== "group") throw new Error("expected a group");
        expect(group.row.op).toBe("or");
        expect(group.row.items).toHaveLength(2);
    });

    it("collapses nesting beyond the display cap into a summary block", () => {
        // Two levels of brackets are rendered; the third becomes "( n … )".
        const row = toBlocks(p("a AND (((b OR c) AND d) AND e)"));
        const level1 = row.items[1];
        if (level1.type !== "group") throw new Error("expected a group");
        const level2 = level1.row.items[0];
        if (level2.type !== "group") throw new Error("expected a group");
        const level3 = level2.row.items[0];
        expect(level3.type).toBe("summary");
        expect(level3.type === "summary" && level3.clauses).toBe(2);
    });

    it("has no blocks for an empty query", () => {
        expect(toBlocks(null).items).toEqual([]);
    });
});

describe("§7.2/§7.3 edits", () => {
    it("deletes a whole block and its adjacent operator", () => {
        const root = p("status:open rechnung müller");
        const row = toBlocks(root);
        const next = removeNode(root, row.items[1].owner);
        expect(write(next)).toBe("status:open müller");
    });

    it("collapses the tree when only one clause survives", () => {
        const root = p("status:open rechnung");
        const row = toBlocks(root);
        expect(write(removeNode(root, row.items[0].owner))).toBe("rechnung");
        expect(
            removeNode(removeNode(root, row.items[0].owner), row.items[1].owner),
        ).toBeNull();
    });

    it("deleting a group takes everything in it", () => {
        const root = p("(a OR b) AND c");
        const [group] = toBlocks(root).items;
        expect(write(removeNode(root, group.owner))).toBe("c");
    });

    it("toggles negation both ways", () => {
        const root = p("status:open");
        const negated = toggleNegation(root, toBlocks(root).items[0].owner);
        expect(write(negated)).toBe("-status:open");
        const back = toggleNegation(negated, toBlocks(negated).items[0].owner);
        expect(write(back)).toBe("status:open");
    });

    it("flips the operator of a row", () => {
        const root = p("status:open rechnung");
        const row = toBlocks(root);
        expect(write(setRowOperator(root, row.node!, "or"))).toBe("status:open OR rechnung");
    });

    it("writes filter values back, dropping the clause when none are left", () => {
        const root = p("status:open");
        const node = toBlocks(root).items[0];
        if (node.type !== "clause" || node.node.kind !== "filter") throw new Error("filter");
        const filter = node.node as FilterNode;
        const widened = setFilterValues(root, filter, [
            { raw: "open", value: "open", label: "Offen" },
            { raw: "pending", value: "pending", label: "Wartend" },
        ]);
        expect(write(widened)).toBe("status:open,pending");
        expect(setFilterValues(root, filter, [])).toBeNull();
    });

    it("writes a text term back including its match mode", () => {
        const root = p("rechnung");
        const node = toBlocks(root).items[0];
        if (node.type !== "clause" || node.node.kind !== "text") throw new Error("text");
        const term = node.node as TextNode;
        expect(write(setTextTerm(root, term, { mode: "phrase" }))).toBe('"rechnung"');
        expect(write(setTextTerm(root, term, { mode: "fuzzy", fuzziness: 1 }))).toBe(
            "rechnung~1",
        );
        expect(setTextTerm(root, term, { value: "  " })).toBeNull();
    });

    it("appends an accepted suggestion at the end", () => {
        const root = p("rechnung");
        const clause: QueryNode = {
            kind: "filter",
            field: "status",
            op: ":",
            values: [{ raw: "open", value: "open" }],
            span: [0, 0],
        };
        expect(write(appendClause(root, clause))).toBe("rechnung status:open");
        expect(write(appendClause(null, clause))).toBe("status:open");
    });

    it("keeps every edit re-parsable into the same tree", () => {
        const root = p("(status:open OR status:pending) -tags:* müller");
        const edited = toggleNegation(root, toBlocks(root).items[1].owner);
        const text = write(edited);
        expect(write(parse(text, TEST_REGISTRY).root)).toBe(text);
    });
});

describe("§7.6 interpretation line", () => {
    it("restates the acceptance queries in plain language", () => {
        expect(say("rechnung müller")).toBe("rechnung und müller");
        expect(say('"offene rechnung"')).toBe("die Wortfolge „offene rechnung“");
        expect(say('="Rechnung"')).toBe("genau „Rechnung“");
        expect(say("rechn*")).toBe("Muster rechn*");
        expect(say("rechnung~1")).toBe("ähnlich zu rechnung");
        expect(say("status:open,pending")).toBe("Status ist Offen oder Wartend");
        expect(say("-status:closed")).toBe("nicht Status ist Geschlossen");
        expect(say("a OR b AND c")).toBe("a oder b und c");
        expect(say("(a OR b) AND c")).toBe("(a oder b) und c");
        expect(say("created:>-7d")).toBe("Erstellt über -7d");
        expect(say("amount:100..500")).toBe("Betrag von 100 bis 500");
        expect(say("tags:*")).toBe("Schlagworte vorhanden");
        expect(say("-tags:*")).toBe("nicht Schlagworte vorhanden");
        expect(say("bank or sparkasse")).toBe("bank oder sparkasse");
        expect(say('bank "or" sparkasse')).toBe("bank und die Wortfolge „or“ und sparkasse");
        expect(say("status:open status:pending")).toBe("Status ist Offen oder Wartend");
        expect(say("")).toBe("");
    });

    it("keeps a nested OR in brackets so the prose cannot lie", () => {
        expect(say("x AND (a OR b)")).toBe("x und (a oder b)");
    });

    it("appends the result count the way the line is shown", () => {
        expect(
            interpretWithCount(p("status:open"), 43, { registry: TEST_REGISTRY, translate }),
        ).toBe("Status ist Offen — 43 Treffer");
        expect(interpretWithCount(null, 12, { registry: TEST_REGISTRY, translate })).toBe(
            "12 Treffer",
        );
    });
});

describe("scopes and patterns in the field", () => {
    // The live registry, because `title`/`content` are its entries — the test
    // fixture models the generic field types, not this corpus.
    const live = (q: string) => parse(q, MPA_REGISTRY).root;
    const saylive = (q: string) =>
        interpret(live(q), { registry: MPA_REGISTRY, translate });

    it("names the scope first in the interpretation line", () => {
        expect(saylive("titel:zugversuch")).toBe("im Titel zugversuch");
        expect(saylive("inhalt:/MPA-\\d+/")).toBe("im Inhalt Muster /MPA-\\d+/");
        expect(saylive("/riss/")).toBe("Muster /riss/");
    });

    it("renders a scoped term as one block that carries its scope", () => {
        const row = toBlocks(live("titel:zugversuch riss"));
        expect(row.items.map((i) => i.type)).toEqual(["clause", "clause"]);
        const first = row.items[0];
        expect(first.type === "clause" && (first.node as TextNode).scope).toBe("title");
    });

    it("changing the scope rewrites the query, dropping it removes the head", () => {
        const root = live("riss");
        const node = root as TextNode;
        expect(serialize(setTextTerm(root, node, { scope: "title" }), MPA_REGISTRY)).toBe(
            "title:riss",
        );
        const scopedRoot = live("title:riss");
        expect(
            serialize(
                setTextTerm(scopedRoot, scopedRoot as TextNode, { scope: undefined }),
                MPA_REGISTRY,
            ),
        ).toBe("riss");
    });

    it("switching a term to a pattern keeps its value", () => {
        const root = live("riss");
        expect(
            serialize(setTextTerm(root, root as TextNode, { mode: "regex" }), MPA_REGISTRY),
        ).toBe("/riss/");
    });
});

/**
 * The operator row of the value editor. It writes LIVE, so every switch has to
 * survive `serialize -> parse` — that round trip is what broke the "between"
 * button: a half-written range came back as a comparison and the operator
 * flipped straight back.
 */
describe("§7.3 switching a filter's operator", () => {
    const YEAR: FilterField = {
        key: "year",
        labelKey: "test.year",
        names: { de: "jahr", "en-US": "year" },
        type: "number",
        multi: false,
        operators: [":", ":>", ":>=", ":<", ":<=", ".."],
        nullable: true,
        min: 1990,
        max: 2026,
    };
    const registry = [YEAR];

    /** What the popover does: switch, serialize, and read the result back. */
    function switchTo(source: string, op: NodeOp) {
        const root = parse(source, registry).root;
        const node = root as FilterNode;
        const seed = () => {
            const existing = node.values.find((v) => v.value !== null && v.value !== "");
            if (existing) return { ...existing };
            const value = YEAR.min ?? 0;
            return { raw: String(value), value };
        };
        const written = serialize(setFilterOp(root, node, op, seed), registry, "de");
        return { written, node: parse(written, registry).root as FilterNode | null };
    }

    it("`zwischen` yields a real range, not an open end that reads back as ≥", () => {
        const { written, node } = switchTo("jahr:>2010", "..");
        expect(written).toBe("jahr:2010..2010");
        expect(node?.op).toBe("..");
        expect(node?.values.map((v) => v.value)).toEqual([2010, 2010]);
    });

    it("keeps the lower bound when the range comes from an equality", () => {
        expect(switchTo("jahr:2004", "..").written).toBe("jahr:2004..2004");
    });

    it("drops the upper bound again on the way back to a comparison", () => {
        const { written, node } = switchTo("jahr:2000..2010", ":<");
        expect(written).toBe("jahr:<2000");
        expect(node?.op).toBe(":<");
    });

    it("never deletes the clause when leaving `hat einen Wert`", () => {
        // Both directions used to serialize to nothing, and the block vanished.
        for (const op of [":", ":>", ".."] as NodeOp[]) {
            const { written, node } = switchTo("jahr:*", op);
            expect(written, `switching jahr:* to ${op}`).not.toBe("");
            expect(node?.kind).toBe("filter");
            expect(node?.op).toBe(op);
        }
        // The seed is the corpus bound, not a made-up zero.
        expect(switchTo("jahr:*", ":").written).toBe("jahr:1990");
        expect(switchTo("jahr:*", "..").written).toBe("jahr:1990..1990");
    });

    it("leaves the clause alone when there is nothing to seed with", () => {
        const bare: FilterField = { ...YEAR, min: undefined, max: undefined };
        const root = parse("jahr:*", [bare]).root as FilterNode;
        expect(setFilterOp(root, root, "..", () => null)).toBe(root);
    });

    it("writes an open bound as an open end, never as an empty string", () => {
        // What the editor produces while a bound is being cleared: `jahr:2010..`
        // re-parses as ≥ — legible either way, but never `jahr:2010..""`.
        const root = parse("jahr:2000..2010", registry).root as FilterNode;
        const half = setFilterValues(root, root, [root.values[0], { raw: "", value: null }]);
        expect(serialize(half, registry, "de")).toBe("jahr:2000..");
        expect(parse("jahr:2000..", registry).root).toMatchObject({ op: ":>=" });
    });
});

describe("§7.1 the connective that is still waiting", () => {
    /** What the field asks after every keystroke. */
    const pending = (source: string) =>
        pendingOperator(source, parse(source, MPA_REGISTRY, "de").diagnostics);

    it("names the connective typed last, in every spelling", () => {
        // Without this the field shows nothing for a typed `oder` until the
        // NEXT block is finished — feedback several keystrokes too late.
        expect(pending("riss oder")).toEqual({ kind: "or", start: 5 });
        expect(pending("riss ODER")).toEqual({ kind: "or", start: 5 });
        expect(pending("riss und")).toEqual({ kind: "and", start: 5 });
        expect(pending("riss nicht")).toEqual({ kind: "not", start: 5 });
        expect(pending("riss ||")).toEqual({ kind: "or", start: 5 });
        expect(pending("titel:riss oder")).toEqual({ kind: "or", start: 11 });
    });

    it("says nothing once the connective has something to connect", () => {
        expect(pending("riss oder naht")).toBeNull();
        expect(pending("riss")).toBeNull();
        expect(pending("")).toBeNull();
        // A connective at the START connects nothing and stays a search word —
        // the parser keeps it as one, so there is nothing pending either.
        expect(pending("oder riss")).toBeNull();
    });

    it("ignores a connective dropped somewhere other than at the end", () => {
        // `(naht oder` loses its OR inside an unclosed bracket; drawing it after
        // the last block would put it where it does not belong.
        expect(pending("riss (naht oder) x")).toBeNull();
    });

    it("points at where the connective starts, which is what Backspace cuts", () => {
        const hit = pending("titel:riss ODER")!;
        expect("titel:riss ODER".slice(0, hit.start).trimEnd()).toBe("titel:riss");
    });
});

describe("§7.3 switching a term's match mode", () => {
    const MODES: TextMode[] = ["analyzed", "phrase", "exact", "wildcard", "fuzzy", "regex"];

    /** What the mode row does: switch, serialize, and read the result back. */
    function switchTo(source: string, mode: TextMode) {
        const root = parse(source, MPA_REGISTRY).root;
        const node = leafText(root);
        const written = serialize(setTextMode(root, node, mode), MPA_REGISTRY, "de");
        return { written, node: leafText(parse(written, MPA_REGISTRY).root) };
    }

    function leafText(root: QueryNode | null): TextNode {
        if (root?.kind === "text") return root;
        if (root && "children" in root) {
            const hit = root.children.find((c) => c.kind === "text");
            if (hit) return hit as TextNode;
        }
        throw new Error("no text node");
    }

    it("every offered mode survives being written and read back", () => {
        // The mode is not stored — it is read back out of the written form. A
        // switch that writes a form saying something else is a dead button, and
        // `Muster` was exactly that: `riss` set to wildcard read back as
        // `enthält`.
        for (const source of ["riss", "riss*", "*naht", "=riss", "riss~", "/ri.s/", "titel:riss"]) {
            for (const mode of MODES) {
                const node = leafText(parse(source, MPA_REGISTRY).root);
                if (!modeApplies(node.value, mode)) continue;
                expect(switchTo(source, mode).node?.mode, `${source} -> ${mode}`).toBe(mode);
            }
        }
    });

    it("`Muster` makes the term a pattern instead of leaving it a plain word", () => {
        expect(switchTo("riss", "wildcard").written).toBe("riss*");
        expect(switchTo("titel:riss", "wildcard").written).toBe("titel:riss*");
        // Idempotent: a term that is already a pattern keeps the one it has.
        expect(switchTo("*naht", "wildcard").written).toBe("*naht");
    });

    it("leaving `Muster` takes the asterisks with it", () => {
        // Left in place they would be read as a pattern again, and fuzzy is
        // refused outright on one.
        expect(switchTo("riss*", "analyzed").written).toBe("riss");
        expect(switchTo("riss*", "fuzzy").written).toBe("riss~");
        expect(switchTo("*naht", "analyzed").written).toBe("naht");
    });

    it("keeps a term that is nothing but wildcards", () => {
        // Not reachable by typing — the parser drops such a term — but stripping
        // it to an empty value would delete the block under the click.
        const node: TextNode = { kind: "text", mode: "wildcard", value: "**", span: [0, 2] };
        expect(setTextMode(node, node, "analyzed")).toBe(node);
        expect(setTextMode(node, node, "fuzzy")).toBe(node);
    });

    it("offers only the modes a multi-word term can carry", () => {
        // `offene naht` written plainly is two terms, so those modes are locked
        // in the editor rather than silently ignored.
        for (const mode of ["analyzed", "wildcard", "fuzzy"] as TextMode[]) {
            expect(modeApplies("offene naht", mode), mode).toBe(false);
        }
        for (const mode of ["phrase", "exact", "regex"] as TextMode[]) {
            expect(modeApplies("offene naht", mode), mode).toBe(true);
        }
        const root = parse('"offene naht"', MPA_REGISTRY).root;
        expect(setTextMode(root, leafText(root), "analyzed")).toBe(root);
        expect(switchTo('"offene naht"', "exact").written).toBe('="offene naht"');
    });
});

describe("§7.1 what a typed space does", () => {
    const act = (draft: string) => spaceAction(draft, MPA_REGISTRY);

    it("closes a finished clause into a block", () => {
        // The report: `typ:Bericht` plus a space stayed text. Inside a value the
        // space was declared to belong to the value, which is only true while a
        // quote is open.
        expect(act("typ:Bericht")).toBe("commit");
        expect(act("typ:Bericht,Studienarbeit")).toBe("commit");
        expect(act("jahr:2010")).toBe("commit");
        expect(act("jahr:2000..2010")).toBe("commit");
        expect(act("riss")).toBe("commit");
        expect(act('kunde:"Anna Müller"')).toBe("commit");
        expect(act("-typ:Bericht")).toBe("commit");
    });

    it("leaves the space inside a value that is still quoted", () => {
        expect(act('kunde:"Anna')).toBe("insert");
        expect(act('"offene')).toBe("insert");
    });

    it("swallows a space where a value is still missing", () => {
        // `typ: Bericht` is two things, not one — and committing `typ:` writes
        // half a clause into the query.
        expect(act("typ:")).toBe("swallow");
        expect(act("typ:Bericht,")).toBe("swallow");
        expect(act("jahr:>")).toBe("swallow");
        expect(act("jahr:2000..")).toBe("swallow");
        expect(act("   ")).toBe("swallow");
    });

    it("treats a colon that heads no field as an ordinary character", () => {
        // Nothing waits after `nr:` when `nr` is no field — it is a search word.
        expect(act("nr:")).toBe("commit");
        expect(act("Riss,")).toBe("commit");
    });
});

describe("§7.1 copying a selection over the blocks", () => {
    /** The query text for a selection covering the blocks at `picked`. */
    const copy = (source: string, ...picked: number[]) => {
        const items = toBlocks(parse(source, MPA_REGISTRY, "de").root).items;
        return selectedQuery(source, items, items.map((_, i) => picked.includes(i)));
    };

    it("hands out the query, not the block labels", () => {
        // A browser copies what the blocks SAY ("Dokumenttyp ist Bericht"),
        // which pastes back as nothing. What was selected is source text.
        expect(copy("typ:Bericht riss", 0)).toBe("typ:Bericht");
        expect(copy("typ:Bericht riss", 1)).toBe("riss");
        expect(copy("typ:Bericht riss", 0, 1)).toBe("typ:Bericht riss");
    });

    it("copies the whole query when everything is selected", () => {
        // Including what the parser dropped on the way — the string is the truth.
        expect(copy("riss oder naht", 0, 1)).toBe("riss oder naht");
        expect(copy("typ:Bericht ", 0)).toBe("typ:Bericht");
    });

    it("takes the marks around a block with it", () => {
        // Copied without its `-` or its brackets, a block would paste back as
        // its opposite or as a different structure.
        expect(copy("riss -typ:Bericht", 1)).toBe("-typ:Bericht");
        expect(copy("riss NICHT typ:Bericht", 1)).toBe("NICHT typ:Bericht");
        expect(copy("titel:riss (naht oder schweiß)", 1)).toBe("(naht oder schweiß)");
    });

    it("says nothing when the selection covers no block", () => {
        expect(copy("typ:Bericht riss")).toBe("");
        expect(copy("", 0)).toBe("");
    });
});

describe("§7.1 extending the selection with Shift and an arrow key", () => {
    /** The selection after pressing Shift+Left `left` times, then Shift+Right. */
    const press = (count: number, keys: (1 | -1)[]) =>
        keys.reduce<ReturnType<typeof extendSelection>>(
            (selection, step) => extendSelection(selection, step, count),
            null,
        );

    it("reaches out of the input and takes the last block first", () => {
        // The caret sits right of every block, so leftwards is the way in.
        expect(press(3, [-1])).toEqual({ anchor: 2, focus: 2 });
        expect(press(3, [-1, -1])).toEqual({ anchor: 2, focus: 1 });
        expect(press(3, [-1, -1, -1])).toEqual({ anchor: 2, focus: 0 });
    });

    it("stops at the first block instead of wrapping", () => {
        // Wrapping around to the other end is a selection nobody asked for.
        expect(press(2, [-1, -1, -1, -1])).toEqual({ anchor: 1, focus: 0 });
    });

    it("gives blocks back and finally lets go", () => {
        expect(press(3, [-1, -1, 1])).toEqual({ anchor: 2, focus: 2 });
        // Walked back out of the field: nothing selected, caret as it was.
        expect(press(3, [-1, 1])).toBeNull();
        // Rightwards from nothing there is nothing to take.
        expect(press(3, [1])).toBeNull();
        expect(press(0, [-1])).toBeNull();
    });

    it("marks the blocks in between, whichever way it was made", () => {
        expect(selectionCover({ anchor: 3, focus: 1 }, 4)).toEqual([false, true, true, true]);
        expect(selectionCover({ anchor: 1, focus: 3 }, 4)).toEqual([false, true, true, true]);
        expect(selectionCover(null, 2)).toEqual([false, false]);
    });
});

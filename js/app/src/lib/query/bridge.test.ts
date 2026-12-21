/**
 * The seams of docs/develop/query-language.md §8–§10: switching modes without losing the query, the
 * filter bar in both directions, and the request/URL parameters.
 */
import { describe, expect, it } from "vitest";
import { parse, parseSimple } from "./parser";
import {
    droppedBySimple,
    hasBlockingError,
    needsAdvanced,
    searchParams,
    toAdvanced,
    toFilterState,
    toSimple,
    urlQuery,
} from "./bridge";
import { MPA_REGISTRY } from "./testCorpus";
import { emptyFilterState, type FilterState } from "@/lib/filters";

// The corpus these assertions are about — a deployment that indexes test
// reports. It used to be `FILTER_REGISTRY`, which held those six fields
// because the application did; a field is a DECLARATION now, so a test that
// writes `typ:Bericht` has to say whose corpus it is writing about.
const registry = MPA_REGISTRY;
const p = (q: string) => parse(q, registry);

/** A filter-bar selection, written the short way: `{doc_type: [...]}` for a
 *  closed list, `{customer: "…"}` for free text, `{year: [from, to]}` for a
 *  range. */
function state(part: Record<string, string[] | string | [number | null, number | null]>): FilterState {
    const out = emptyFilterState();
    for (const [id, value] of Object.entries(part)) {
        if (typeof value === "string") out.texts[id] = value;
        else if (typeof value[0] === "string") out.values[id] = value as string[];
        else {
            const [from, to] = value as [number | null, number | null];
            out.ranges[id] = { from, to };
        }
    }
    return out;
}

describe("§8 mode switch", () => {
    it("simple -> advanced keeps the text and folds the badges in", () => {
        const next = toAdvanced(
            "schweißen",
            state({ doc_type: ["Bericht", "Gutachten"], year: [2000, 2010] }),
            registry,
        );
        expect(next).toBe("schweißen doc_type:Bericht,Gutachten year:2000..2010");
        // Lossless: the same words are still text terms afterwards.
        expect(toSimple(p(next))).toBe("schweißen");
    });

    it("simple -> advanced without badges changes nothing", () => {
        expect(toAdvanced("schweißen laser", emptyFilterState(), registry)).toBe(
            "schweißen laser",
        );
    });

    it("advanced -> simple keeps the words and counts what it drops", () => {
        const ast = p('doc_type:Bericht "offene rechnung" -year:2020 müller');
        expect(droppedBySimple(ast)).toBe(2);
        expect(toSimple(ast)).toBe('"offene rechnung" müller');
    });

    it("open years map to the from/to control in both directions", () => {
        expect(toAdvanced("", state({ year: [1999, null] }), registry)).toBe("year:>=1999");
        expect(toAdvanced("", state({ year: [null, 1999] }), registry)).toBe("year:<=1999");
        expect(toFilterState(p("year:>=1999").root, registry).state.ranges.year.from).toBe(1999);
        expect(toFilterState(p("year:<=1999").root, registry).state.ranges.year.to).toBe(1999);
    });

    it("hands the agent composer only what its badges can express", () => {
        const { state: mapped, dropped } = toFilterState(
            p("doc_type:Bericht kunde:Muster year:2000..2010 rechnung").root,
            registry,
        );
        expect(mapped.values.doc_type).toEqual(["Bericht"]);
        expect(mapped.texts.customer).toBe("Muster");
        expect([mapped.ranges.year.from, mapped.ranges.year.to]).toEqual([2000, 2010]);
        expect(dropped).toBe(0);

        // A negated or OR-ed clause has no badge — reported, never flattened.
        expect(toFilterState(p("-doc_type:Bericht").root, registry).dropped).toBe(1);
        expect(toFilterState(p("doc_type:Bericht OR standard:*").root, registry).dropped).toBe(2);
    });

    it("recognises a URL that needs the advanced field", () => {
        expect(needsAdvanced("doc_type:Bericht", registry)).toBe(true);
        expect(needsAdvanced("schweißen laser", registry)).toBe(false);
        expect(needsAdvanced("   ", registry)).toBe(false);
    });
});

describe("§9/§10 request and URL", () => {
    it("simple mode sends the plain text, advanced mode sends the AST", () => {
        expect(searchParams("simple", "  schweißen  ", parseSimple("schweißen"))).toEqual({
            q: "schweißen",
        });
        const ast = p("doc_type:Bericht");
        const params = searchParams("advanced", "typ:Bericht", ast);
        expect(JSON.parse(params.ast)).toEqual(JSON.parse(JSON.stringify(ast)));
        expect(searchParams("advanced", "", p(""))).toEqual({});
    });

    it("the URL carries the canonical query, not the typed one", () => {
        const ast = p("TYP:Bericht   schweißen");
        expect(urlQuery("advanced", "TYP:Bericht   schweißen", ast, registry)).toBe(
            "doc_type:Bericht schweißen",
        );
    });

    it("flags a query that must not be executed", () => {
        expect(hasBlockingError(p("schweißen"))).toBe(false);
        expect(
            hasBlockingError(p(Array.from({ length: 60 }, (_, i) => `t${i}`).join(" "))),
        ).toBe(true);
    });
});

describe("scoped terms and patterns at the seams", () => {
    it("counts them among what a switch to the standard search drops", () => {
        const ast = p("riss titel:zugversuch /MPA-\\d+/ typ:Bericht");
        expect(droppedBySimple(ast)).toBe(3);
        // Only the plain word survives; writing the others out as words would
        // search for something else.
        expect(toSimple(ast)).toBe("riss");
    });

    it("opens the query mode for a shared URL that carries one", () => {
        expect(needsAdvanced("titel:zugversuch", registry)).toBe(true);
        expect(needsAdvanced("/MPA-\\d+/", registry)).toBe(true);
        expect(needsAdvanced("zugversuch riss", registry)).toBe(false);
    });

    it("blocks the request for a broken pattern instead of sending it", () => {
        expect(hasBlockingError(p("/rechnung(/"))).toBe(true);
        expect(hasBlockingError(p("/rechnung/"))).toBe(false);
    });

    it("keeps them out of the agent hand-off, which only knows badges", () => {
        const { state: handed, dropped } = toFilterState(
            p("titel:zugversuch typ:Bericht").root, registry);
        expect(handed.values.doc_type).toEqual(["Bericht"]);
        expect(dropped).toBe(0);
    });
});

describe("the UI language at the seams", () => {
    it("folds the filter badges in using the language's spelling", () => {
        const badges = state({ doc_type: ["Bericht"], year: [2000, 2010] });
        expect(toAdvanced("schweißen", badges, registry, "de")).toBe(
            "schweißen typ:Bericht jahr:2000..2010",
        );
        expect(toAdvanced("schweißen", badges, registry, "en-US")).toBe(
            "schweißen type:Bericht year:2000..2010",
        );
    });

    it("puts the language's spelling in the URL, and reads back the other one", () => {
        const german = p("jahr:2004");
        expect(urlQuery("advanced", "jahr:2004", german, registry, "de")).toBe("jahr:2004");
        expect(urlQuery("advanced", "jahr:2004", german, registry, "en-US")).toBe("year:2004");
        // A link written in the other language still opens the query mode and
        // resolves to the same filter.
        expect(needsAdvanced("year:2004", registry)).toBe(true);
        // What goes on the wire is the canonical key either way — the backend
        // never sees a language.
        for (const source of ["jahr:2004", "typ:Bericht"]) {
            const sent = JSON.parse(searchParams("advanced", source, p(source)).ast);
            expect(sent.root.field).toBe(source.startsWith("jahr") ? "year" : "doc_type");
        }
    });
});

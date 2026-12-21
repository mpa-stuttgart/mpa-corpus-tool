/**
 * The suggestion list of the advanced field (docs/develop/query-language.md §7.5).
 *
 * The reported bug is the first test: after `typ:` nothing was offered. Not
 * because the rule was wrong, but because the option lists were never fetched —
 * they come from `/api/filters`, and the only thing that asked for them was the
 * filter bar, which advanced mode hides. So the vocabulary is what these tests
 * vary: the same fragment, once with a filled registry and once with the bare
 * one, and it must be visible which of the two the field is looking at.
 */
import { describe, expect, it } from "vitest";
import { moveActive, suggest } from "./suggest";
import type { Registry } from "./registry";
import { registryFor } from "./bridge";
import { MPA_FIELDS, MPA_REGISTRY, MPA_REGISTRY_BARE } from "./testCorpus";

/** Translate stub: the key itself, which keeps the assertions readable. */
const t = (key: string) => key;

/** The registry as it looks once `/api/filters` has answered — the whole of it
 *  since 2026-08-29, fields and values together, because a field is a
 *  declaration and not something the application ships. */
const FILLED: Registry = MPA_REGISTRY;

const ask = (draft: string, registry: Registry = FILLED, hasClauses = false) =>
    suggest(draft, { registry, locale: "de", t, hasClauses });

describe("§7.5 suggestions for a value", () => {
    it("offers the corpus values after a field head", () => {
        expect(ask("typ:").map((s) => s.insert)).toEqual([
            "typ:Bericht",
            "typ:Abschlussbericht",
            "typ:Studienarbeit",
        ]);
    });

    it("offers nothing when the vocabulary was never loaded", () => {
        // This is what the user saw. The rule is fine; the corpus was missing.
        expect(ask("typ:", MPA_REGISTRY_BARE)).toEqual([]);
    });

    it("narrows by what is typed — by code or by plain-text label", () => {
        expect(ask("verfahren:fs").map((s) => s.insert)).toEqual(["verfahren:FSW"]);
        expect(ask("verfahren:stir").map((s) => s.insert)).toEqual(["verfahren:FSW"]);
        // The label is what the row reads as, the code what the query carries.
        expect(ask("verfahren:fs")[0]).toMatchObject({
            label: "Friction Stir Welding",
            hint: "FSW",
        });
    });

    it("keeps what is already picked and appends after the comma", () => {
        const next = ask("typ:Bericht,");
        expect(next.map((s) => s.insert)).toEqual([
            "typ:Bericht,Abschlussbericht",
            "typ:Bericht,Studienarbeit",
        ]);
    });

    it("quotes a value that could not survive unquoted", () => {
        const registry = registryFor(
            MPA_FIELDS.map((f) => f.id !== "doc_type" ? f : {
                ...f,
                values: [{ value: "Bericht (extern)", label: null, docs: 1 }],
            }),
        );
        expect(ask("typ:", registry)[0].insert).toBe('typ:"Bericht (extern)"');
    });

    it("offers the comparisons for a number field, which has no value list", () => {
        expect(ask("jahr:").map((s) => s.insert)).toEqual([
            "jahr:>",
            "jahr:>=",
            "jahr:<",
            "jahr:<=",
        ]);
    });
});

describe("§7.5 suggestions for a field head", () => {
    it("finds a field by every spelling it answers to", () => {
        const heads = (draft: string) => ask(draft).map((s) => s.insert);
        expect(heads("ty")).toContain("typ:");
        expect(heads("type")).toContain("typ:");
        expect(heads("dokumenttyp")).toContain("typ:");
        // Inserted in the language of the session, whichever spelling was typed.
        expect(suggest("type", { registry: FILLED, locale: "en-US", t, hasClauses: false })
            .map((s) => s.insert)).toContain("type:");
    });

    it("stays out of the way for an ordinary search word", () => {
        expect(ask("riss")).toEqual([]);
    });

    it("offers the connectives only once there is something to connect", () => {
        // `od` matches no field, and the "then it is a search word" rule used to
        // empty the list before the keywords were considered — so the connective
        // suggestions of §7.5 never appeared at all.
        expect(ask("od", FILLED, true).map((s) => s.insert)).toEqual(["ODER"]);
        expect(ask("od", FILLED, false)).toEqual([]);
        expect(ask("nicht", FILLED, true).map((s) => s.insert)).toEqual(["NICHT"]);
    });

    it("keeps a seat for the keywords when every field matches", () => {
        // Eight fields would otherwise fill the list on their own.
        expect(ask("", FILLED, true).map((s) => s.insert)).toContain("ODER");
    });
});

describe("§7.5 walking the list with the arrow keys", () => {
    /** Every row the arrow key visits in `steps` presses, starting from nothing. */
    const walk = (count: number, step: 1 | -1, steps: number) => {
        let index = -1;
        return Array.from({ length: steps }, () => (index = moveActive(index, step, count)));
    };

    it("reaches every row, in order", () => {
        // The reported bug: `typ:Ber` offers two values and only the second one
        // could ever be highlighted — the step arithmetic advanced by two, so
        // with an even number of rows half of them were unreachable.
        expect(walk(2, 1, 4)).toEqual([0, 1, 0, 1]);
        expect(walk(4, 1, 5)).toEqual([0, 1, 2, 3, 0]);
    });

    it("goes back up, and starts at the last row", () => {
        // `(index - 1 + count + 1) % count` is `index` — ArrowUp did nothing.
        expect(walk(3, -1, 4)).toEqual([2, 1, 0, 2]);
        expect(moveActive(1, -1, 3)).toBe(0);
    });

    it("highlights nothing while there is nothing to highlight", () => {
        expect(moveActive(-1, 1, 0)).toBe(-1);
    });
});

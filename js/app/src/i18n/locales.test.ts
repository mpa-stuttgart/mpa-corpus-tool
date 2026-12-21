import { describe, expect, it } from "vitest";
import { messages } from "./messages";

const de = messages["de"];
const en = messages["en-US"];

/**
 * Both catalogues must carry the same keys — the project rule
 * (CLAUDE.md: "every key in both languages").
 *
 * This exists because the failure mode is silent: a key added to only one
 * locale, or nested one level off, renders as the raw dotted path in the
 * interface. Nothing throws, the type checker is happy, and it ships. That is
 * how `pipeline.palette` briefly ended up inside `documents.settings.configs`.
 */

type Tree = Record<string, unknown>;

function paths(value: unknown, prefix = ""): string[] {
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
        return [prefix];
    }
    return Object.entries(value as Tree).flatMap(([key, child]) =>
        paths(child, prefix ? `${prefix}.${key}` : key),
    );
}

describe("i18n catalogues", () => {
    const dePaths = new Set(paths(de));
    const enPaths = new Set(paths(en));

    it("has no key that exists only in German", () => {
        expect([...dePaths].filter((p) => !enPaths.has(p)).sort()).toEqual([]);
    });

    it("has no key that exists only in English", () => {
        expect([...enPaths].filter((p) => !dePaths.has(p)).sort()).toEqual([]);
    });

    it("has no key whose own name contains a dot", () => {
        // vue-i18n resolves message keys as PATHS: a literal key "embed.items"
        // inside `pipeline.node` is split into node → embed → pages and never
        // found — te() says false, and the interface silently shows the raw
        // id. That is how every unlabelled pipeline card ended up reading
        // "embed.items" instead of "Seiten einbetten". Dotted identifiers get
        // underscore keys instead (see useNodeLabel).
        const collect = (value: unknown, trail: string[] = []): string[] => {
            if (value === null || typeof value !== "object" || Array.isArray(value)) return [];
            return Object.entries(value as Tree).flatMap(([key, child]) => [
                ...(key.includes(".") ? [[...trail, key].join("/")] : []),
                ...collect(child, [...trail, key]),
            ]);
        };
        expect(collect(de)).toEqual([]);
        expect(collect(en)).toEqual([]);
    });

    it("uses proper umlauts in the German catalogue, never ae/oe/ue", () => {
        // CLAUDE.md again: German strings carry ä/ö/ü/ß. Transliterations are a
        // sign of a string typed around a broken keyboard layout.
        //
        // Only words that are NEVER correct German are listed. A blanket
        // ae/oe/ue search would flag "muss", "Auswahl" and every foreign name in
        // the catalogue, and a test that cries wolf gets deleted.
        const TRANSLITERATED =
            /\b(?:fuer|ueber|koenn\w*|waehl\w*|loesch\w*|zurueck|moeglich\w*|groess\w*|aender\w*|waehrend|naechst\w*|hinzufuegen|schliess\w*|pruef\w*|erklaer\w*)\b/i;
        const offenders: string[] = [];
        for (const path of dePaths) {
            const value = path
                .split(".")
                .reduce<unknown>((acc, key) => (acc as Tree)?.[key], de);
            if (typeof value !== "string") continue;
            if (TRANSLITERATED.test(value)) offenders.push(path);
        }
        expect(offenders).toEqual([]);
    });

    it("keeps placeholders consistent between the two languages", () => {
        // A {name} that survives in one language and not the other prints a
        // literal brace at the user.
        const mismatched: string[] = [];
        for (const path of dePaths) {
            const pick = (tree: unknown) =>
                path.split(".").reduce<unknown>((acc, key) => (acc as Tree)?.[key], tree);
            const a = pick(de);
            const b = pick(en);
            if (typeof a !== "string" || typeof b !== "string") continue;
            const slots = (text: string) =>
                [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(",");
            if (slots(a) !== slots(b)) mismatched.push(path);
        }
        expect(mismatched).toEqual([]);
    });
});

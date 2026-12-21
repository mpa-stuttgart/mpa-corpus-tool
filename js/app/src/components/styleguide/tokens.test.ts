/// <reference types="node" />
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { messages } from "@/i18n/messages";
import { ALL_TOKENS, COLOR_GROUPS } from "./tokens";

/**
 * The styleguide is only worth having if it cannot lie.
 *
 * `theme.test.ts` guards the other direction — that every token a component
 * asks for is declared. This one guards the catalogue: a token added to
 * `index.css` without a line in `tokens.ts` fails here, and so does a
 * catalogue entry for a token that has since been removed. Between the two
 * tests, the page shows exactly the token set the app actually has.
 *
 * Read from disk rather than imported: vitest stubs CSS imports to an empty
 * string, so `index.css` is only readable this way.
 */

// fileURLToPath, not .pathname: on Windows the raw pathname keeps the leading
// slash and percent-encoding ("/C:/...%20..."), which readFileSync rejects.
const CSS = readFileSync(
    fileURLToPath(new URL("../../index.css", import.meta.url)),
    "utf8",
);

/** The `:root` block only — the `@theme inline` aliases above it are the
 *  Tailwind mapping, not tokens of their own, and `.dark` only re-values what
 *  `:root` already introduced. */
function rootTokens(): string[] {
    const start = CSS.indexOf(":root {");
    const end = CSS.indexOf(".dark {");
    return [...CSS.slice(start, end).matchAll(/^\s*(--[\w-]+)\s*:/gm)].map((m) => m[1]);
}

function message(catalogue: unknown, key: string): unknown {
    return key
        .split(".")
        .reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], catalogue);
}

describe("token catalogue", () => {
    const declared = rootTokens();
    const documented = ALL_TOKENS.map((t) => t.name);

    it("documents every token index.css declares", () => {
        expect(declared.filter((n) => !documented.includes(n)).sort()).toEqual([]);
    });

    it("documents no token index.css does not declare", () => {
        expect(documented.filter((n) => !declared.includes(n)).sort()).toEqual([]);
    });

    it("lists each token exactly once", () => {
        const seen = documented.filter((n, i) => documented.indexOf(n) !== i);
        expect(seen.sort()).toEqual([]);
    });

    it("gives every entry a utility and a use", () => {
        const thin = ALL_TOKENS.filter((t) => !t.utility.trim() || !t.useKey.trim());
        expect(thin.map((t) => t.name)).toEqual([]);
    });

    it("finds the prose of every entry in both catalogues", () => {
        // The sentences live in the i18n catalogues; a key that resolves to
        // nothing would show its raw path on the page, in either language.
        const keys = [
            ...ALL_TOKENS.map((t) => t.useKey),
            ...COLOR_GROUPS.flatMap((g) => [g.titleKey, g.leadKey]),
        ];
        for (const [locale, catalogue] of Object.entries(messages)) {
            const missing = keys.filter((key) => {
                const text = message(catalogue, key);
                return typeof text !== "string" || !text.trim();
            });
            expect(missing, locale).toEqual([]);
        }
    });

    it("keeps no token prose in the catalogue that no entry asks for", () => {
        // The other direction: a sentence for a token that is gone would
        // survive silently in the catalogue.
        const used = new Set(ALL_TOKENS.map((t) => t.useKey));
        for (const [locale, catalogue] of Object.entries(messages)) {
            const prose = message(catalogue, "styleguide.tokens") as Record<string, unknown>;
            const orphans = Object.keys(prose)
                .map((leaf) => `styleguide.tokens.${leaf}`)
                .filter((key) => !used.has(key));
            expect(orphans, locale).toEqual([]);
        }
    });

    it("keeps group ids unique", () => {
        const ids = COLOR_GROUPS.map((g) => g.id);
        expect(new Set(ids).size).toBe(ids.length);
    });
});

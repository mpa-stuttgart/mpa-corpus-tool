/// <reference types="node" />
import { describe, expect, it } from "vitest";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
import { SHARED } from "./importmap";

const here = dirname(fileURLToPath(import.meta.url));

/**
 * The shared runtime is one list in three places that cannot see each other:
 * the host's import map, the modules that back it, and the SDK a third party
 * builds against without our source. Any two of them disagreeing produces the
 * same symptom — a plugin bundles its own Vue — and bundling one is not an
 * error anywhere. Nothing warns; injection simply stops working inside that
 * plugin.
 */
describe("the shared runtime", () => {
    it("names the same libraries in the SDK as in the host", () => {
        expect([...SHARED_EXTERNALS].sort()).toEqual([...SHARED].sort());
    });

    it("has a module behind every specifier it names", () => {
        const files = readdirSync(here)
            .filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"))
            .map((f) => f.replace(/\.ts$/, ""))
            .filter((f) => f !== "importmap");
        expect(files.sort()).toEqual([...SHARED].sort());
    });

    it("re-exports each library from its own file", () => {
        // One `export * from` per file, and only its own: two starred modules
        // in one file make a shared name ambiguous, which the ESM spec answers
        // by dropping it — and importing it is a link-time SyntaxError in
        // somebody else's plugin.
        for (const lib of SHARED) {
            const source = readFileSync(join(here, `${lib}.ts`), "utf8");
            const stars = source.match(/export \* from/g) ?? [];
            expect(stars).toHaveLength(1);
            expect(source).toContain(`export * from "${lib}"`);
        }
    });
});

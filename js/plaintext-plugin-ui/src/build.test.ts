import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
import {
    MODULE_FILE, OUT_DIR, REBUILD, sourcesHash, stampOf, STYLES_FILE,
} from "../scripts/stamp.ts";

/**
 * The artefact, when there is one.
 *
 * It is a build product and is NOT committed: the image build makes it
 * (`deploy/Dockerfile.backend`), a local instance makes it in watch mode
 * (`scripts/dev.sh`). So these tests skip on a fresh checkout — there is
 * nothing to say about a file nobody has built yet, and failing there would
 * only teach people to run the suite with a flag.
 *
 * Where a build DOES exist they are worth their run time, because both things
 * they check are invisible until someone opens a report:
 *
 *   * the bundle is the one these sources make (the stamp), so an edit without
 *     a rebuild is a red test rather than a viewer that is quietly the old one;
 *   * the bundle imports the shared runtime instead of packing its own, and
 *     imports NOTHING the host's import map cannot resolve.
 */
const modulePath = join(OUT_DIR, MODULE_FILE);
const stylesPath = join(OUT_DIR, STYLES_FILE);
const built = existsSync(modulePath) && existsSync(stylesPath);
const code = built ? readFileSync(modulePath, "utf8") : "";

describe.skipIf(!built)(`the built module in the python package (${REBUILD})`, () => {
    it("was built from these sources", () => {
        expect(stampOf(code), `the module carries no build stamp — ${REBUILD}`)
            .toBe(sourcesHash());
    });

    it("carries a stylesheet from the same build", () => {
        expect(stampOf(readFileSync(stylesPath, "utf8"))).toBe(sourcesHash());
    });

    it("imports the shared runtime instead of bundling it", () => {
        // Two Vues in one page is not a size problem: `inject` returns nothing,
        // effects belong to the wrong scheduler, pinia looks uninstalled, and
        // none of it says so at runtime.
        expect(imported(code)).toContain("vue");
    });

    it("bundles everything the page cannot resolve", () => {
        // The import map answers for these four and for nothing else, so a
        // specifier that is left external and is not on the list is a module
        // that fails to load in the browser and nowhere else.
        expect(imported(code).filter((name) => !SHARED_EXTERNALS.includes(name as never)))
            .toEqual([]);
    });
});

/** The bare specifiers the artefact expects the page to resolve. */
function imported(source: string): string[] {
    const found = new Set<string>();
    for (const match of source.matchAll(
        /(?:^|\n)\s*import\s+(?:[^;'"]*?\sfrom\s*)?["']([^"']+)["']/g)) {
        if (!match[1].startsWith(".") && !match[1].startsWith("/")) found.add(match[1]);
    }
    return [...found].sort();
}

import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
import {
    ASSET_DIR, MODULE_FILE, OUT_DIR, REBUILD, sourcesHash, stampOf, STYLES_FILE,
} from "../scripts/stamp.ts";

/**
 * The artefact, when there is one.
 *
 * It is a build product and is NOT committed: the image build makes it
 * (`deploy/Dockerfile.office-plugin`), a local instance makes it in watch mode
 * (`scripts/dev.sh`). So these tests skip on a fresh checkout — there is
 * nothing to say about a file nobody has built yet.
 *
 * Where a build DOES exist they check what is invisible until somebody opens a
 * file: that it is the build of these sources, that nothing in it imports what
 * the page cannot resolve — the engines are CHUNKS here, and a chunk is loaded
 * the same way the module is — and that every file a chunk fetches at runtime
 * (a parser, a worker) is actually there to be fetched.
 */
const modulePath = join(OUT_DIR, MODULE_FILE);
const stylesPath = join(OUT_DIR, STYLES_FILE);
const built = existsSync(modulePath) && existsSync(stylesPath);
const code = built ? readFileSync(modulePath, "utf8") : "";
const chunkDir = join(OUT_DIR, ASSET_DIR);
const chunks = built && existsSync(chunkDir)
    ? readdirSync(chunkDir).filter((name) => name.endsWith(".js"))
    : [];

describe.skipIf(!built)(`the built module in the python package (${REBUILD})`, () => {
    it("was built from these sources", () => {
        expect(stampOf(code), `the module carries no build stamp — ${REBUILD}`)
            .toBe(sourcesHash());
    });

    it("carries a stylesheet from the same build", () => {
        expect(stampOf(readFileSync(stylesPath, "utf8"))).toBe(sourcesHash());
    });

    it("imports the shared runtime instead of bundling it", () => {
        expect(imported(code)).toContain("vue");
    });

    it("bundles everything the page cannot resolve, in the module and its chunks", () => {
        const sources = [code, ...chunks.map((name) => readFileSync(join(chunkDir, name), "utf8"))];
        const foreign = sources.flatMap((source) => imported(source))
            .filter((name) => !SHARED_EXTERNALS.includes(name as never));
        expect(foreign).toEqual([]);
    });

    it("loads each engine from where the host serves assets", () => {
        // A chunk next to the module would be at /api/plugins/{id}/x.js, which
        // the host does not serve; under `ui/` it is an asset like any other.
        const loaded = [...code.matchAll(/import\("\.\/([^"]+)"\)/g)].map((m) => m[1]);
        expect(loaded.length).toBeGreaterThanOrEqual(3);
        for (const path of loaded) expect(path.startsWith(`${ASSET_DIR}/`)).toBe(true);
    });

    it("ships every file an engine fetches at runtime, and no data: URI for one", () => {
        const fetched = new Set<string>();
        for (const name of chunks) {
            const source = readFileSync(join(chunkDir, name), "utf8");
            expect(source, `${name} inlines an engine file`).not.toMatch(
                /"data:(?:application\/wasm|text\/javascript);base64,/);
            for (const m of source.matchAll(/"\.\/(ooxml\/[\w.-]+)"/g)) fetched.add(m[1]);
        }
        expect([...fetched].some((path) => path.endsWith(".wasm"))).toBe(true);
        for (const path of fetched) {
            expect(existsSync(join(chunkDir, path)), `${path} is named but missing`).toBe(true);
        }
    });
});

/** The bare specifiers an artefact expects the page to resolve. */
function imported(source: string): string[] {
    const found = new Set<string>();
    for (const match of source.matchAll(
        /(?:^|\n)\s*import\s+(?:[^;'"]*?\sfrom\s*)?["']([^"']+)["']/g)) {
        if (!match[1].startsWith(".") && !match[1].startsWith("/")) found.add(match[1]);
    }
    return [...found].sort();
}

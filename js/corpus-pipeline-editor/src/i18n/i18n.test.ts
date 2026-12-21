import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import de from "./de";
import en from "./en-US";

/**
 * Both catalogues carry the same keys — the project rule, and a failure that is
 * otherwise silent: a key added to only one locale, or nested one level off,
 * renders as the raw dotted path. Nothing throws, the type checker is happy,
 * and it ships.
 *
 * The host runs the same check over the MERGED catalogue; this one keeps the
 * package honest on its own, before it is merged into anything.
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

const dePaths = new Set(paths(de));
const enPaths = new Set(paths(en));

describe("editor catalogues", () => {
    it("has no key that exists only in German", () => {
        expect([...dePaths].filter((p) => !enPaths.has(p)).sort()).toEqual([]);
    });

    it("has no key that exists only in English", () => {
        expect([...enPaths].filter((p) => !dePaths.has(p)).sort()).toEqual([]);
    });

    it("keeps to its own namespaces", () => {
        // The host merges these into its messages SHALLOWLY: a top-level key
        // here that the host also has would quietly replace the host's whole
        // block. `items` joined the two in 2026-08-28 — what a file was
        // divided into, and what the corpus holds about each piece — and the
        // host's own catalogue calls that block `documents`.
        expect(Object.keys(de).sort()).toEqual(["items", "pipeline", "runs"]);
        expect(Object.keys(en).sort()).toEqual(["items", "pipeline", "runs"]);
    });

    /**
     * A card's description is a HOVER tooltip, in a 320px box, over the canvas
     * somebody is trying to read. These grew to 650 characters — fifteen lines
     * of prose following the pointer (2026-09-02) — because the same
     * string also served the inspector, where that length is right. They are
     * two keys now, and this is what keeps them two: the long form has a home,
     * so the short one has no reason to grow back into it.
     */
    it("keeps every step's one-liner short enough to hover", () => {
        const LIMIT = 120;
        const long = [de, en].flatMap((cat) =>
            Object.entries((cat as { pipeline: { desc: Record<string, string> } })
                .pipeline.desc)
                .filter(([, text]) => text.length > LIMIT)
                .map(([key, text]) => `${key} (${text.length})`),
        );
        expect(long).toEqual([]);
    });

    it("has no key whose own name contains a dot", () => {
        // vue-i18n resolves keys as PATHS: a literal "embed.items" inside
        // `pipeline.node` is split into node → embed → pages and never found.
        const dotted = [...dePaths, ...enPaths].filter((p) =>
            p.split(".").some((part) => part.includes(" ")),
        );
        expect(dotted).toEqual([]);
    });
});

/**
 * The badge on a step says what it leaves behind, and the kinds it can say are
 * a CLOSED set owned by the engine (`W_*` in `mpa_corpus.nodes`) — a plugin
 * does not declare them, the host derives a plugin's from what came back
 * (`plugins._writes`). So every one of them must be in both catalogues, and a
 * new one added on the Python side without a word here renders as the raw
 * dotted path with a console warning behind it.
 *
 * That is how `rendition` shipped: the whole file again, in another form, was
 * generalised out of `doc_ocr` on 2026-08-23 and the badge on `ocr.tesseract`
 * has read "pipeline.writes.rendition" since. The label falls back where the
 * set is open — a node's own name does, because a plugin brings ids nobody
 * here can know (`useNodeLabel`) — but this set is not open, so it is checked
 * rather than fallen back from.
 *
 * Reading the engine's source is the only way to ask: the labels live here and
 * the constants live there, and nothing else spans the two. Skipped where the
 * Python package is not beside us, so the package still tests on its own.
 */
const NODES_PY = fileURLToPath(
    new URL("../../../../python/corpus-pipeline/src/mpa_corpus/nodes.py",
           import.meta.url));
const enginePresent = existsSync(NODES_PY);

describe.skipIf(!enginePresent)("what a step writes, as the engine spells it", () => {
    const source = enginePresent ? readFileSync(NODES_PY, "utf8") : "";
    const values = (prefix: string) =>
        [...source.matchAll(new RegExp(`^${prefix}_[A-Z_]+ = "([a-z_]+)"`, "gm"))]
            .map((m) => m[1]);

    const kinds = values("W");
    const tiers = values("T");

    it("finds the constants it is checking against", () => {
        // A rename on the Python side must fail loudly here rather than leave
        // this suite passing over an empty list.
        expect(kinds.length).toBeGreaterThan(10);
        expect(tiers.sort()).toEqual(["derived", "live", "projection"]);
    });

    it.each([...kinds, ...tiers])("has a label for %s in both catalogues", (what) => {
        expect(dePaths.has(`pipeline.writes.${what}`)).toBe(true);
        expect(enPaths.has(`pipeline.writes.${what}`)).toBe(true);
    });

    /**
     * The folds of the parameter form are the same kind of closed set: the
     * catalogue decides which parameters are read once and never touched
     * (`nodes.PARAM_SECTIONS`), and a fold whose heading falls back to its key
     * is a heading reading "sampler" over seven numbers.
     */
    const sections = [...source.matchAll(/^S_[A-Z_]+ = "([a-z_]+)"/gm)]
        .map((m) => m[1]);

    it("finds the sections it is checking against", () => {
        expect(sections.length).toBeGreaterThan(0);
    });

    it.each(sections)("has a heading for the %s fold in both catalogues", (key) => {
        expect(dePaths.has(`pipeline.section.${key}`)).toBe(true);
        expect(enPaths.has(`pipeline.section.${key}`)).toBe(true);
    });
});

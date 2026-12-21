/// <reference types="node" />
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { messages } from "./messages";

const de = messages["de"];

/**
 * Every key the interface asks for must exist in the catalogue.
 *
 * The sibling test checks that the two catalogues agree with each other; this
 * one checks that they agree with the CODE. Both failures are silent in the
 * same way — vue-i18n renders the raw dotted path, nothing throws, the type
 * checker is happy — but they arrive from opposite directions, and only this
 * one catches a key that was trimmed away while a component still asks for it.
 *
 * That is not hypothetical here: the catalogues have been cut down and grown
 * back with whole surfaces more than once. A cut one line too deep leaves a
 * component rendering "runs.step.hint" at a user.
 *
 * Dynamic keys (`t(`runs.wait.${reason}`)`) cannot be resolved statically, so
 * their PREFIX is checked instead: the group has to exist, even when the leaf
 * is only known at runtime.
 *
 * The sources are read from disk rather than imported: this suite has no DOM
 * and does not mount components, so the only way to see what they ask for is
 * to read them.
 */

// fileURLToPath, not .pathname: on Windows the raw pathname keeps the leading
// slash and percent-encoding ("/C:/...%20...") and readdirSync fails.
const SRC = fileURLToPath(new URL("..", import.meta.url));

const STATIC_KEY = /\bt\(\s*["']([\w.\-]+)["']/g;
const DYNAMIC_KEY = /\bt\(\s*`([^`$]*)\$\{/g;

function sources(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) return sources(full);
        if (!/\.(ts|vue)$/.test(entry.name) || entry.name.endsWith(".test.ts")) return [];
        return [full];
    });
}

function has(catalogue: unknown, path: string): boolean {
    let node: unknown = catalogue;
    for (const part of path.split(".")) {
        if (node === null || typeof node !== "object") return false;
        node = (node as Record<string, unknown>)[part];
        if (node === undefined) return false;
    }
    return true;
}

describe("i18n usage", () => {
    const files = sources(SRC);

    it("finds the sources at all", () => {
        // A broken path would make every assertion below vacuously true.
        expect(files.length).toBeGreaterThan(20);
    });

    it("resolves every statically written key", () => {
        const missing: string[] = [];
        for (const file of files) {
            const text = readFileSync(file, "utf8");
            for (const m of text.matchAll(STATIC_KEY)) {
                if (!has(de, m[1])) missing.push(`${m[1]} (${file.slice(SRC.length)})`);
            }
        }
        expect(missing.sort()).toEqual([]);
    });

    it("resolves the group of every dynamic key", () => {
        const missing: string[] = [];
        for (const file of files) {
            const text = readFileSync(file, "utf8");
            for (const m of text.matchAll(DYNAMIC_KEY)) {
                // Cut at the last dot: `t(`a.b.verdict_${x}`)` names the
                // group a.b, not a.b.verdict_ — a prefix inside a key is a
                // naming habit, not a level.
                const group = m[1].replace(/[^.]*$/, "").replace(/\.$/, "");
                if (group && !has(de, group)) {
                    missing.push(`${group}.* (${file.slice(SRC.length)})`);
                }
            }
        }
        expect(missing.sort()).toEqual([]);
    });
});

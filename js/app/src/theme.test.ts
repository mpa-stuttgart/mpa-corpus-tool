/// <reference types="node" />
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/**
 * Every design token a component asks for must actually exist.
 *
 * This exists because the failure is silent and total. `--accent-blue` is in
 * the house token list and was used all over the pipeline editor, but it had
 * never been declared in index.css. An undeclared custom property makes the
 * whole declaration invalid at computed value time, so the browser does not
 * fall back to something reasonable — it drops the rule. The selected step's
 * edges did not turn blue, they turned INVISIBLE, and nothing reported a
 * problem: no build error, no console warning, no failing test.
 *
 * A typo in a token name fails exactly the same way, which is the other half
 * of what this guards.
 *
 * The files are read from disk rather than imported: vitest stubs CSS imports
 * to an empty string, so index.css is only readable this way.
 */

// fileURLToPath, not .pathname: on Windows the raw pathname keeps the
// leading slash and percent-encoding ("/C:/...%20...") and readdirSync fails.
const SRC = fileURLToPath(new URL(".", import.meta.url));

/** Set by the framework or a vendor stylesheet, not by us. */
const FOREIGN = /^--(tw-|vf-|reka-|radix-|shiki|un-)/;
/** `--x: …` in a stylesheet, a `<style>` block or an inline style binding. */
const DECLARATION = /(--[\w-]+)['"]?\s*:/g;
/** …and the same thing set from script, as the PDF page does per text layer. */
const SET_PROPERTY = /setProperty\(\s*["'](--[\w-]+)/g;

function walk(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const path = join(dir, entry.name);
        if (entry.isDirectory()) return walk(path);
        return /\.(vue|ts|css)$/.test(entry.name) ? [path] : [];
    });
}

function declarations(text: string): string[] {
    return [
        ...[...text.matchAll(DECLARATION)].map((m) => m[1]),
        ...[...text.matchAll(SET_PROPERTY)].map((m) => m[1]),
    ];
}

describe("design tokens", () => {
    const files = walk(SRC)
        .filter((f) => !f.endsWith("theme.test.ts"))
        .map((f) => [f.slice(SRC.length), readFileSync(f, "utf8")] as const);
    const css = files.find(([f]) => f === "index.css")![1];
    const darkAt = css.indexOf(".dark {");

    it("declares every custom property the interface reads", () => {
        // A component may declare its own tokens in its <style> block or set
        // one inline; those count as declared too.
        //
        // What does NOT count is the .dark block. A token declared only there
        // is undefined in light mode — the same silent nothing as not
        // declaring it at all — so index.css counts only up to that point.
        const declared = new Set(
            files.flatMap(([file, text]) =>
                declarations(file === "index.css" ? text.slice(0, darkAt) : text),
            ),
        );
        const missing = new Map<string, string[]>();
        for (const [file, text] of files) {
            for (const m of text.matchAll(/var\((--[\w-]+)/g)) {
                const name = m[1];
                if (declared.has(name) || FOREIGN.test(name)) continue;
                missing.set(name, [...(missing.get(name) ?? []), file]);
            }
        }
        expect(Object.fromEntries(missing)).toEqual({});
    });

    it("gives every light-mode token a dark-mode value", () => {
        // A token declared only in :root keeps its light value on a dark
        // ground — legible by luck rather than by design.
        const light = new Set(declarations(css.slice(0, darkAt)));
        const dark = new Set(declarations(css.slice(darkAt)));
        // Radii are measurements, not colours; they do not flip. The --color-*
        // aliases are the Tailwind theme mapping, declared once.
        const missing = [...light].filter(
            (n) =>
                !n.startsWith("--radius") &&
                !n.startsWith("--color-") &&
                !dark.has(n),
        );
        expect(missing.sort()).toEqual([]);
    });
});

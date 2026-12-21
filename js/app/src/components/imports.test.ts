/// <reference types="node" />
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";

/**
 * Every component a template names must be imported by that file.
 *
 * A `<SettingsSection>` whose import was forgotten does not throw and does not
 * fail the type checker: Vue cannot resolve it, warns once into the console,
 * and renders `<settingssection>` — an unknown element, so the browser keeps
 * the CHILDREN and drops everything the component itself would have drawn. The
 * result is a panel that looks nearly right with its headings, its badge and
 * its captions silently missing, which is exactly how it shipped past a green
 * `vue-tsc -b` and 370 green tests in this very change.
 *
 * `<script setup>` is what makes this checkable at all: a component used in the
 * template must be a binding in the setup block, so a name in one and not the
 * other is a defect with no legitimate form. This project registers nothing
 * globally (no `app.component(...)` anywhere), so the only exceptions are
 * Vue's own built-ins and the router's two.
 *
 * The sources are read from disk: this suite mounts nothing, and reading is the
 * only way to see what a template asks for.
 */

// fileURLToPath, not .pathname: on Windows the raw pathname keeps the leading
// slash and percent-encoding ("/C:/...%20...") and readdirSync fails.
const SRC = fileURLToPath(new URL("..", import.meta.url));

/** Vue's built-ins plus the router's, none of which are ever imported. */
const BUILT_IN = new Set([
    "Transition", "TransitionGroup", "KeepAlive", "Teleport", "Suspense",
    "Component", "Slot", "Template",
    "RouterView", "RouterLink",
]);

function vueFiles(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) return vueFiles(full);
        return entry.name.endsWith(".vue") ? [full] : [];
    });
}

/** The template block, or "" for a render-function-only component. */
function template(source: string): string {
    const start = source.indexOf("<template>");
    return start === -1 ? "" : source.slice(start);
}

/**
 * PascalCase tags a template opens. Kebab-case is deliberately not checked:
 * `<router-view>` and friends resolve through the same mechanism but would
 * need the whole casing dance to compare, and every component in this codebase
 * is written PascalCase.
 */
function usedComponents(tpl: string): Set<string> {
    const names = new Set<string>();
    for (const [, name] of tpl.matchAll(/<([A-Z][A-Za-z0-9]*)[\s/>]/g)) names.add(name);
    return names;
}

/** Every identifier the script block binds — imports and local definitions.
 *
 *  Comments are stripped first: a commented-out import still contains the
 *  words `import X from "…"`, so without this the check passes on the one
 *  edit most likely to cause the defect — someone disabling an import to try
 *  something and leaving it. (Found by the counter-test for this very file.)
 */
function bindings(source: string): Set<string> {
    const script = source
        .slice(0, source.indexOf("<template>") + 1 || undefined)
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/^[^\n]*?\/\/.*$/gm, (line) =>
            // Only a line whose `//` is not inside a string is a comment; the
            // cheap test is enough here, since an import path never holds one.
            line.includes('from "') && !line.trimStart().startsWith("//") ? line : "");
    const names = new Set<string>();
    // `import X from`, `import X, { A, B } from`, `import { A, B as C } from`
    for (const [, clause] of script.matchAll(/import\s+([^;]+?)\s+from\s+["']/g)) {
        for (const raw of clause.replace(/[{}]/g, ",").split(",")) {
            const part = raw.trim().split(/\s+as\s+/).pop()?.trim();
            if (part && /^[A-Za-z_$][\w$]*$/.test(part)) names.add(part);
        }
    }
    // A component can also be defined in the block: `const Foo = defineAsyncComponent(…)`
    for (const [, name] of script.matchAll(/\b(?:const|let|var|function|class)\s+([A-Z][\w$]*)/g)) {
        names.add(name);
    }
    return names;
}

describe("component imports", () => {
    // Every .vue under src, not a hand-kept list of directories: a component
    // outside the listed ones would be the one nobody checks.
    const files = vueFiles(SRC);

    it("finds the components to check", () => {
        expect(files.length).toBeGreaterThan(50);
    });

    it("imports every component its template uses", () => {
        const missing: string[] = [];
        for (const file of files) {
            const source = readFileSync(file, "utf8");
            const known = bindings(source);
            // A component may name ITSELF without importing itself — that is
            // how a recursive one is written (ProjectTreeNode, QueryBlock).
            // Vue resolves it from the file name.
            known.add(basename(file, ".vue"));
            for (const name of usedComponents(template(source))) {
                if (BUILT_IN.has(name) || known.has(name)) continue;
                missing.push(`${file.slice(SRC.length)}: <${name}>`);
            }
        }
        expect(missing).toEqual([]);
    });
});

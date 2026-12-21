import { readdirSync, readFileSync, statSync } from "node:fs";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * No native tooltip anywhere in the page (2026-08-05, again 2026-11-24).
 *
 * A `title` attribute is the browser's tooltip: it appears on the browser's
 * schedule, cannot be styled, never shows on touch, and looks like another
 * program beside reka's. The rule was written once and came back in fifty
 * places, so it is a test now. A hint is `TooltipHint` / `TooltipButton` in
 * the app and the editor, and `ui/Tooltip.vue` in a plugin's viewer.
 *
 * A `title` on a COMPONENT is fine when the component declares it as a prop
 * (a page header's title, a settings section's). Undeclared, it falls through
 * to the component's root element and is a native tooltip again — and so does
 * one on a component of a library, which this test cannot read.
 */

const PACKAGES = [
    "app/src",
    "corpus-pipeline-editor/src",
    "pdf-plugin-ui/src",
    "image-plugin-ui/src",
    "office-plugin-ui/src",
    "plaintext-plugin-ui/src",
];

function vueFiles(dir: string, out: string[] = []): string[] {
    for (const name of readdirSync(dir)) {
        if (name === "node_modules" || name === "dist") continue;
        const path = join(dir, name);
        if (statSync(path).isDirectory()) vueFiles(path, out);
        else if (name.endsWith(".vue")) out.push(path);
    }
    return out;
}

const TAG = /<([A-Za-z][\w.-]*)\b((?:[^>"']|"[^"]*"|'[^']*')*)>/g;
const TITLE = /(?:^|\s)(?::|v-bind:)?title=/;

/** The tags of a template that carry a `title`, with their line. */
function titledTags(src: string): { tag: string; line: number }[] {
    const start = src.indexOf("<template>");
    if (start < 0) return [];
    const found: { tag: string; line: number }[] = [];
    for (const m of src.slice(start).matchAll(TAG)) {
        if (!TITLE.test(m[2])) continue;
        const line = src.slice(0, start + (m.index ?? 0)).split("\n").length;
        found.push({ tag: m[1], line });
    }
    return found;
}

/** Whether a component's own source declares a `title` prop. */
function declaresTitle(src: string): boolean {
    const script = src.slice(0, src.indexOf("<template>"));
    return /defineProps[\s\S]*?\btitle\??\s*:/.test(script);
}

function isElement(tag: string): boolean {
    return tag === "component" || /^[a-z][a-z0-9]*$/.test(tag);
}

describe("a native title", () => {
    it("is recognised on an element and on a component", () => {
        expect(titledTags('<template><span :title="x">a</span></template>'))
            .toEqual([{ tag: "span", line: 1 }]);
        expect(titledTags('<template><Button\n  title="x"\n/></template>'))
            .toEqual([{ tag: "Button", line: 1 }]);
        expect(titledTags('<template><TooltipHint :text="x"><b>a</b></TooltipHint></template>'))
            .toEqual([]);
        expect(declaresTitle("<script setup>defineProps<{ title: string }>()</script><template/>"))
            .toBe(true);
        expect(declaresTitle("<script setup>defineProps<{ tooltip?: string }>()</script><template/>"))
            .toBe(false);
    });

    it("stands nowhere in the page", () => {
        const root = fileURLToPath(new URL("../../../../../", import.meta.url));
        const files = PACKAGES.flatMap((dir) => vueFiles(join(root, dir)));
        // A name can stand for several files (each plugin has its own
        // Button); a title is only safe if every one of them declares it.
        const byName = new Map<string, string[]>();
        for (const f of files) {
            const name = basename(f, ".vue");
            byName.set(name, [...(byName.get(name) ?? []), f]);
        }
        const offenders = files.flatMap((path) => {
            const src = readFileSync(path, "utf-8");
            return titledTags(src)
                .filter(({ tag }) => {
                    if (isElement(tag)) return true;
                    const own = byName.get(tag) ?? [];
                    return !own.length
                        || !own.every((f) => declaresTitle(readFileSync(f, "utf-8")));
                })
                .map(({ tag, line }) => `${path.slice(root.length)}:${line} <${tag}>`);
        });
        expect(offenders).toEqual([]);
    });
});

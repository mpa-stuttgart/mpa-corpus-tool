import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The guard over the shell's two surfaces.
 *
 * The rule is one sentence — chrome lies on the `--desk`, content lies on it in
 * sheets (`.sheet`, index.css) — and every full-page route broke it the same
 * way: it opened with `<div class="flex h-full flex-col bg-background">`, which
 * covers the desk edge to edge. That is invisible in review (a page background
 * is the most ordinary line in a template) and invisible on the page it was
 * written for (it looks fine on its own); it only shows as the card layout of
 * the research view stopping at the edge of the research view. So it gets a
 * test rather than a convention.
 *
 * Which views: read out of the router, so a route added tomorrow is covered the
 * day it is added rather than the day someone remembers this file. The two
 * views the editor package contributes are named here, because the router
 * imports them by symbol from the package.
 */

const here = fileURLToPath(new URL(".", import.meta.url));
const EDITOR = join(here, "..", "..", "corpus-pipeline-editor", "src");

/** Comments are not markup: this file's own prose names what it forbids. */
function withoutComments(source: string): string {
    return source.replace(/<!--[\s\S]*?-->/g, "").replace(/\/\*[\s\S]*?\*\//g, "");
}

function template(source: string): string {
    const from = source.indexOf("<template>");
    return withoutComments(source.slice(from < 0 ? 0 : from));
}

/** The opening tag of the outermost element a view renders. */
function rootTag(tpl: string): string {
    const after = tpl.slice(tpl.indexOf("<template>") + "<template>".length);
    const start = after.search(/<[A-Za-z]/);
    return after.slice(start, after.indexOf(">", start) + 1);
}

/** Every `.vue` the router mounts: the one static import plus every lazy one. */
function routedViews(): string[] {
    const router = readFileSync(join(here, "router", "index.ts"), "utf8");
    const paths = [...router.matchAll(/"(@\/components\/[^"]+\.vue)"/g)].map((m) => m[1]);
    expect(paths.length).toBeGreaterThan(8);
    return [
        ...new Set(paths.map((p) => join(here, p.replace("@/", "")))),
        join(EDITOR, "components", "runs", "RunsView.vue"),
        join(EDITOR, "components", "pipelines", "PipelineView.vue"),
    ];
}

describe("shell surfaces", () => {
    const views = routedViews();

    it.each(views.map((f) => [f.slice(f.lastIndexOf("/") + 1), f]))(
        "%s does not cover the desk with its own background",
        (_name, file) => {
            expect(rootTag(template(readFileSync(file, "utf8")))).not.toMatch(
                /\bbg-(background|card|sidebar)\b/,
            );
        },
    );

    it.each(
        views
            .map((f) => [f.slice(f.lastIndexOf("/") + 1), f, readFileSync(f, "utf8")] as const)
            .filter(([, , src]) => src.includes("<PageHeader")),
    )("%s puts its page header on the desk, above a sheet", (_name, _file, src) => {
        // The header names the page and lies on the desk; what it names lies on
        // a sheet. Either the page has ONE and takes it from PageShell, or its
        // body is several (the comparison tool) and it lays them itself — but a
        // PageHeader over a bare div is a header with nothing under it.
        const tpl = template(src);
        expect(tpl.includes("<PageShell") || /class="[^"]*\bsheet\b/.test(tpl)).toBe(true);
    });

    it("a page header wears no band of its own", () => {
        // --panel-header is what a COLUMN header wears, and it earns it there:
        // it says which of several sheets the header belongs to. A page has one.
        const header = readFileSync(join(here, "components", "shell", "PageHeader.vue"), "utf8");
        expect(template(header)).not.toContain("bg-panel-header");
    });
});

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, describe, expect, it } from "vitest";
import { createSSRApp, h } from "vue";
import { renderToString } from "vue/server-renderer";
import { i18n } from "@/i18n";
import { TooltipProvider } from "@/components/ui/tooltip";
import AgentToolStep from "@/components/agent/AgentToolStep.vue";
import { rebuildSteps, type ToolStep } from "@/composables/useAgent";
import type { StoredStep } from "@/stores/chatHistory";

/**
 * A step keeps its hits, on screen (2026-09-28: "wenn ich '5 Treffer'
 * aufklappe, sehe ich gar nicht die Treffer. Ich möchte immer volle
 * Transparenz"). A reopened step unfolds onto its rows, each a button that
 * opens where it points; a step with nothing behind it is no toggle; a step
 * of a chat stored before its rows were says so; a reopened swarm names its
 * workers and its finds — never "5 Treffer" for five workers. Rendered
 * server-side, as every surface test here: there is no DOM in this suite, so
 * the open state is drawn by the one step that starts open (`quick_search`),
 * whose rows are drawn by the same template as every other tool's.
 */

async function render(step: ToolStep, researching = false): Promise<string> {
    const pinia = createPinia();
    setActivePinia(pinia);
    const app = createSSRApp({
        render: () => h(TooltipProvider, null, () => h(AgentToolStep, { step, researching })),
    });
    app.use(i18n);
    app.use(pinia);
    return renderToString(app);
}

const reopen = (stored: StoredStep): ToolStep => rebuildSteps([stored])[0] as ToolStep;

const row = (no: number) => ({
    no, file: "752329.pdf", place: `S. ${no}`, matches: ["Zugversuch"], file_id: 1,
    file_version: 1, item_type: "mpa/page", item_id: no, locator: { page_no: no },
    snippet: `Rm = 510 MPa auf S. ${no}`,
});

/** The title row: the markup up to the end of its first element. */
const head = (html: string) => html.slice(html.indexOf("data-tool-step-head") - 200,
                                          html.indexOf("data-tool-step-head") + 1600);

afterEach(() => {
    i18n.global.locale.value = "de";
});

describe("a reopened step unfolds onto its hits", () => {
    it("is a toggle, folded, and names what it counted", async () => {
        const html = await render(reopen({ kind: "tool", tool: "search", args: "Zugversuch",
                                           count: 2, results: [row(4), row(7)] }));
        expect(html).toContain('data-tool-step-unfolds="true"');
        expect(html).toContain('aria-expanded="false"');
        expect(html).toContain("2 Treffer");
        // Folded: the rows are behind the toggle, not on the page.
        expect(html).not.toContain("data-tool-results");
    });

    it("reads its arguments as it did live", async () => {
        const html = await render(reopen({ kind: "tool", tool: "search",
                                           args: "query=Zugversuch 6892-1",
                                           raw_args: { query: "Zugversuch 6892-1" },
                                           count: 2, results: [row(4), row(7)] }));
        expect(head(html)).toContain("Zugversuch 6892-1");
        expect(head(html)).not.toContain("query=");
    });

    it("draws every row as a button that opens it, with its place and passage", async () => {
        const html = await render(reopen({ kind: "tool", tool: "quick_search", args: "Zugversuch",
                                           count: 2, results: [row(4), row(7)] }));
        expect(html).toContain('aria-expanded="true"');
        expect(html).toContain("data-tool-results");
        expect(html).toContain("Fundstellen");
        const rows = html.slice(html.indexOf("data-tool-results"));
        expect(rows.match(/<button[^>]*draggable="true"/g)).toHaveLength(2);
        expect(rows).toContain("752329.pdf");
        expect(rows).toContain("S. 4");
        expect(rows).toContain("Rm = 510 MPa auf S. 7");
    });
});

describe("a step with nothing behind it", () => {
    it("is no toggle and has no chevron, and keeps the chevron's room", async () => {
        const html = await render(reopen({ kind: "tool", tool: "memory_write", args: "Notiz",
                                           count: 1, results: [] }));
        expect(html).toContain('data-tool-step-unfolds="false"');
        expect(html).not.toContain("<button");
        expect(html).not.toContain("aria-expanded");
        expect(head(html)).toContain('class="size-3.5 shrink-0" aria-hidden="true"');
        // Saving a note found nothing: no "1 Treffer".
        expect(html).not.toContain("Treffer");
    });

    it("counts notes as notes", async () => {
        const html = await render(reopen({ kind: "tool", tool: "memory_read", args: "",
                                           count: 3, results: [] }));
        expect(html).toContain("3 Notizen");
        expect(html).not.toContain("Treffer");
    });
});

describe("a reopened swarm", () => {
    it("names its workers and its finds — never its workers as hits — and starts folded",
       async () => {
        const html = await render(reopen({ kind: "tool", tool: "delegate", args: "", count: 2,
                                           results: [row(1), row(2), row(3)] }));
        expect(html).toContain("2 Worker · 3 Fundstellen");
        expect(html).not.toContain("2 Treffer");
        expect(html).toContain('data-tool-step-unfolds="true"');
        expect(html).toContain('aria-expanded="false"');
    });

    it("counts its workers, never hits", async () => {
        const html = await render(reopen({ kind: "tool", tool: "delegate", args: "", count: 5 }));
        expect(html).toContain("5 Worker");
        expect(html).not.toContain("5 Treffer");
    });

    it("comes back with its workers, folded, and lists them when opened (2026-10-15)", async () => {
        const step = reopen({ kind: "tool", tool: "delegate", args: "", count: 2, results: [],
                              swarm: { round: 1, status: "done", workers: 2, rows: [
                                  { index: 0, task: "Zugfestigkeit", status: "done" },
                                  { index: 1, task: "Härte", status: "done" }] } });
        expect(step.subagents?.map((w) => w.task)).toEqual(["Zugfestigkeit", "Härte"]);
        const html = await render(step);
        expect(html).toContain('data-tool-step-unfolds="true"');
        expect(html).toContain('aria-expanded="false"');
        expect(html).not.toContain("data-swarm-workers");
    });

    it("opens by itself only while a swarm runs in it", () => {
        const source = readFileSync(join(fileURLToPath(new URL(".", import.meta.url)),
                                         "agent", "AgentToolStep.vue"), "utf8");
        expect(source).toMatch(/props\.step\.tool === "delegate" && !!props\.researching\)/);
    });
});

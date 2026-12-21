import { createPinia, setActivePinia } from "pinia";
import { afterEach, describe, expect, it } from "vitest";
import { createSSRApp, h } from "vue";
import { renderToString } from "vue/server-renderer";
import { i18n } from "@/i18n";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useWorkbenchStore, type ColumnId } from "@/stores/workbench";
import { COLUMN_META } from "./columns";
import WorkbenchColumn from "./WorkbenchColumn.vue";

/**
 * The guard over the mark in a column header (2026-09-26).
 *
 * The same mark stands on the rail and on the collapsed strip, and there it
 * says its name on hover — both are buttons with a tooltip. In the header it
 * stood bare beside a title that may name the SUBJECT instead of the kind
 * ("Neue Recherche", a file's name), so on the first screen — chat open, rail
 * button gone — the one icon a newcomer hovers first said nothing. Rendered
 * server-side, a tooltip trigger is what reka-ui marks it as; the text itself
 * only exists once the tooltip is open, which no SSR pass does.
 */

async function render(id: ColumnId, titleOverride?: string): Promise<string> {
    const pinia = createPinia();
    setActivePinia(pinia);
    // Every column expanded: the header only exists on the expanded shape.
    useWorkbenchStore().columns[id].collapsed = false;
    const app = createSSRApp({
        render: () => h(TooltipProvider, null, () => h(WorkbenchColumn, { id, titleOverride })),
    });
    app.use(i18n);
    app.use(pinia);
    return renderToString(app);
}

const header = (html: string) => html.match(/<header[\s\S]*?<\/header>/)?.[0] ?? "";
const mark = (head: string) => head.match(/<svg[^>]*>/)?.[0] ?? "";

afterEach(() => {
    i18n.global.locale.value = "de";
});

describe("the mark in a column header", () => {
    it("is a tooltip trigger when the title names the subject, not the kind", async () => {
        const head = header(await render("agent", "Neue Recherche"));
        expect(head).toContain("Neue Recherche");
        const svg = mark(head);
        expect(svg).toContain("lucide-message-square-text");
        expect(svg).toContain('data-slot="tooltip-trigger"');
    });

    it("is one on every column, the outward ones included", async () => {
        for (const id of Object.keys(COLUMN_META) as ColumnId[]) {
            const svg = mark(header(await render(id)));
            expect(svg, id).toContain('data-slot="tooltip-trigger"');
        }
    });
});

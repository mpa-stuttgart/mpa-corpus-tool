import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * A move into another group does not load the page anew (2026-10-15): the
 * routed region is keyed on the group, and what lives outside a component is
 * dropped by name in `lib/groupSwitch`.
 */
function source(path: string): string {
    return readFileSync(fileURLToPath(new URL(path, import.meta.url)), "utf-8");
}

const callers = [
    "../components/sidebar/GroupSwitcher.vue",
    "../components/projects/ProjectsView.vue",
    "../stores/chatHistory.ts",
];

describe("a move into another group", () => {
    it("re-mounts the routed page instead of loading the document", () => {
        expect(source("../components/workbench/Workbench.vue"))
            .toMatch(/<RouterView [^>]*:key="`\$\{auth\.session\}:\$\{auth\.place\}`"/);
        for (const path of callers) {
            const text = source(path);
            expect(text, path).toContain("enterGroup(");
            expect(text, path).not.toContain("location.assign");
            expect(text, path).not.toContain("location.reload");
        }
    });

    it("drops what was read in the group it left", () => {
        const text = source("./groupSwitch.ts");
        for (const call of [
            "useAgent().newChat()", "clearComposerReferences()", "clearComposerQuotes()",
            "clearComposerFilters()", "useSearchStore().resetFilters()",
            "setDataStateRunId(null)", "useViewerStore().clear()", "useProjectsStore().forget()",
            "useProjectTree().forget()", "useProjectGroups().forget()", "forgetDocs()",
            "useFilters().load(true)", "useConfigs().load(true)", "useAdminStore().reconnect()",
        ]) {
            expect(text, call).toContain(call);
        }
    });

    it("keeps the chat it moved for", () => {
        expect(source("../stores/chatHistory.ts")).toContain("{ keepChat: true }");
    });
});

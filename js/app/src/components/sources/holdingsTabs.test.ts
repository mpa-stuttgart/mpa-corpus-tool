import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The holdings and an answer's sources are two tabs of one column, and a file
 * can be found again in the holdings (2026-10-30). The store's half is in
 * `stores/sources.test.ts`; this guards the wiring the eye would miss.
 */

const read = (path: string) =>
    readFileSync(fileURLToPath(new URL(path, import.meta.url)), "utf-8");

describe("the holdings column", () => {
    it("offers both tabs while an answer has sources", () => {
        const browser = read("./SourcesBrowser.vue");
        expect(browser).toMatch(/<Tabs\s+v-if="sources\.agentActive"/);
        expect(browser).toContain('value="sources"');
        expect(browser).toContain('value="all"');
        expect(browser).toContain("sources.setMode(");
    });

    it("names the project of every cited document", () => {
        const group = read("./SourceGroup.vue");
        expect(group).toContain("loadDocInfo(");
        expect(group).toContain("data-source-project");
    });

    it("reveals the open file in its project's tree, from the reader's header", () => {
        const host = read("../workbench/ColumnHost.vue");
        expect(host).toContain("data-reveal-in-tree");
        expect(host).toContain("sources.revealInTree(");
        const browser = read("./SourcesBrowser.vue");
        expect(browser).toContain("() => sources.treeReveal");
        // Taken when handled, and handled on mount: from the folded rail the
        // list mounts after the request was made.
        expect(browser).toContain("sources.treeReveal = null");
        expect(browser).toMatch(/scrollToTreeFile\(target\.fileId\);\s*\},\s*\{ immediate: true \}/);
        expect(browser).toContain("projectTree.openPath(");
        expect(browser).toContain("[data-tree-file=");
        expect(read("./ProjectTree.vue")).toContain(":data-tree-file=");
    });

    it("reads the tree a level at a time", () => {
        const tree = read("./ProjectTree.vue");
        expect(tree).toContain("tree.level(props.projectId, props.parentId)");
        expect(tree).not.toContain("nodes: FileNode[]");
    });

    it("fits a result's snippet so its matches stay on screen", () => {
        expect(read("./SourceRow.vue")).toContain("fitSnippet(snippetSegments(");
        expect(read("./SearchResultGroup.vue")).toContain("fitSnippet(snippetSegments(");
    });
});

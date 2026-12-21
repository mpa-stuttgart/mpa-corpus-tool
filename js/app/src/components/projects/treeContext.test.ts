import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { opensOnPress, visibleRows, wellFormed, within } from "./treeContext";
import type { FileNode } from "@/stores/projects";

/** A node with only the fields these two functions read. */
function node(id: number, children?: FileNode[]): FileNode {
    return {
        id,
        parent_id: null,
        name: `n${id}`,
        path: `n${id}`,
        content_type: "text/plain",
        is_folder: children !== undefined,
        storage_plugin: null,
        content_version: 1,
        state: "ready",
        size: 1,
        parts: null,
        part_type: null,
        filename: `n${id}`,
        can_rename: true,
        can_delete: true,
        aspects: null,
        aspects_resolved: [],
        children,
    };
}

describe("within", () => {
    const deep = node(1, [node(2, [node(3, [node(4)])]), node(5)]);

    it("counts a node as within itself", () => {
        // What makes "drop a folder on itself" refused, and it is refused for
        // the same reason as dropping it on its own child.
        expect(within(deep, deep)).toBe(true);
    });

    it("finds a descendant at any depth", () => {
        expect(within(deep, node(4))).toBe(true);
    });

    it("does not find a stranger", () => {
        expect(within(deep, node(9))).toBe(false);
    });

    it("does not look upwards", () => {
        const child = (deep.children ?? [])[1];
        expect(within(child, deep)).toBe(false);
    });
});

describe("visibleRows", () => {
    // 1/ [2/ [3], 4], 5
    const tree = () => [node(1, [node(2, [node(3)]), node(4)]), node(5)];
    const drawn = (rows: ReturnType<typeof visibleRows>) =>
        rows.map((r) => (r.kind === "node" ? `${r.node.id}@${r.depth}` : `new@${r.depth}`));
    const allOpen = () => new Set([1, 2]);

    it("starts with every folder closed — a project of thousands of files is the top level", () => {
        expect(drawn(visibleRows(tree(), new Set()))).toEqual(["1@0", "5@0"]);
    });

    it("lays an opened tree out top to bottom with its depth", () => {
        expect(drawn(visibleRows(tree(), allOpen()))).toEqual(
            ["1@0", "2@1", "3@2", "4@1", "5@0"]);
    });

    it("draws what an opened folder holds, and only that", () => {
        expect(drawn(visibleRows(tree(), new Set([1])))).toEqual(
            ["1@0", "2@1", "4@1", "5@0"]);
        // A folder opened inside a closed one stays out of sight.
        expect(drawn(visibleRows(tree(), new Set([2])))).toEqual(["1@0", "5@0"]);
    });

    it("puts the new-folder row last in its group", () => {
        const rows = visibleRows(tree(), allOpen(), 2);
        expect(drawn(rows)).toEqual(["1@0", "2@1", "3@2", "new@2", "4@1", "5@0"]);
        expect(rows[3]).toMatchObject({ kind: "new", taken: ["n3"] });
    });

    it("holds a loading row in an opened folder whose level has not arrived", () => {
        const unread = { ...node(1, []), children: undefined };
        expect(visibleRows([unread, node(5)], new Set([1])).map((r) => r.key))
            .toEqual(["n1", "l1", "n5"]);
        expect(drawn(visibleRows([unread], new Set()))).toEqual(["1@0"]);
    });

    it("gives an empty folder a row to name something in", () => {
        expect(drawn(visibleRows([node(1, [])], new Set([1]), 1))).toEqual(["1@0", "new@1"]);
    });

    it("names at the root after everything else", () => {
        const rows = visibleRows(tree(), new Set(), null);
        expect(drawn(rows)).toEqual(["1@0", "5@0", "new@0"]);
        expect(rows[2]).toMatchObject({ taken: ["n1", "n5"] });
    });

    it("keys a node by its id, so a row keeps its component when others open", () => {
        expect(visibleRows(tree(), allOpen()).map((r) => r.key)).toEqual(
            ["n1", "n2", "n3", "n4", "n5"]);
    });
});

describe("wellFormed", () => {
    it("takes an ordinary file name", () => {
        expect(wellFormed("Abschlussbericht 2019.pdf")).toBe(true);
    });

    it("takes a name that is all extension", () => {
        expect(wellFormed(".gitignore")).toBe(true);
    });

    it("refuses what is empty once trimmed", () => {
        expect(wellFormed("   ")).toBe(false);
    });

    it("refuses a path separator, which is what makes it a name", () => {
        expect(wellFormed("Anhang/messung.txt")).toBe(false);
        expect(wellFormed("Anhang\\messung.txt")).toBe(false);
    });

    it("refuses the two names a directory already has", () => {
        expect(wellFormed(".")).toBe(false);
        expect(wellFormed("..")).toBe(false);
    });

    it("refuses what a Windows share would refuse", () => {
        for (const bad of ["a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b"]) {
            expect(wellFormed(bad)).toBe(false);
        }
    });

    it("refuses a control character", () => {
        expect(wellFormed("bericht\u0007.pdf")).toBe(false);
    });

    it("agrees with the server about the longest name", () => {
        expect(wellFormed("a".repeat(200))).toBe(true);
        expect(wellFormed("a".repeat(201))).toBe(false);
    });
});

describe("pressing a row", () => {
    const folder = node(1, []);
    const file = node(2);
    const held = (keys: Partial<Record<"ctrlKey" | "metaKey" | "shiftKey", boolean>>) =>
        ({ ctrlKey: false, metaKey: false, shiftKey: false, ...keys });

    it("opens a folder instead of showing it beside the tree", () => {
        expect(opensOnPress(folder)).toBe(true);
        expect(opensOnPress(folder, held({}))).toBe(true);
    });

    it("chooses a file", () => {
        expect(opensOnPress(file)).toBe(false);
    });

    it("leaves Ctrl and Shift to the selection, folders included", () => {
        // Marking a folder among files is how several things go at once.
        expect(opensOnPress(folder, held({ ctrlKey: true }))).toBe(false);
        expect(opensOnPress(folder, held({ metaKey: true }))).toBe(false);
        expect(opensOnPress(folder, held({ shiftKey: true }))).toBe(false);
    });

    it("is what a click on a row goes through", () => {
        // The context menu still CHOOSES its row (`tree.select`) — that is
        // where a folder's actions and its scope are. A plain click must not.
        const row = readFileSync(new URL("./ProjectTreeNode.vue", import.meta.url), "utf8");
        expect(row).toMatch(/role="treeitem"[\s\S]*?@click="tree\.press\(node, \$event\)"/);
        expect(row).not.toMatch(/@click="tree\.select\(/);
    });
});

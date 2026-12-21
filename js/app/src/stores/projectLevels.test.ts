import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { assemble, useProjectsStore, type FileNode } from "./projects";

/** The projects page reads a project's tree a level at a time (2026-11-02). */

function node(id: number, parent: number | null, folder = false): FileNode {
    return {
        id, parent_id: parent, name: `n${id}`, path: `n${id}`,
        content_type: folder ? "inode/directory" : "application/pdf",
        is_folder: folder, storage_plugin: null, content_version: 1, state: "ready",
        size: null, parts: null, part_type: null, filename: null,
        can_rename: true, can_delete: true, aspects: null, aspects_resolved: [],
        ...(folder ? { child_count: 1 } : {}),
    };
}

const PROJECT = { id: 5, permissions: { level: "manage", write: true, manage: true } };

/** A server holding `levels` (by `parent_id`, "root" for the root). */
function serve(levels: Record<string, FileNode[]>) {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
        calls.push(url);
        if (!url.includes("/children")) {
            return new Response(JSON.stringify({ project: PROJECT }));
        }
        const parent = new URL(url, "http://x").searchParams.get("parent_id") ?? "root";
        const nodes = levels[parent];
        return nodes
            ? new Response(JSON.stringify({ nodes }))
            : new Response(JSON.stringify({ detail: "gone" }), { status: 404 });
    }));
    return calls;
}

describe("a project's tree, a level at a time", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("asks for the project without its tree, then for the root alone", async () => {
        const calls = serve({ root: [node(1, null, true), node(2, null)] });
        const store = useProjectsStore();
        await store.open(5);
        expect(calls).toEqual(["/api/projects/5?tree=0", "/api/projects/5/children"]);
        expect(store.tree.map((n) => n.id)).toEqual([1, 2]);
        // A folder nobody opened has no children yet — not an empty list.
        expect(store.tree[0].children).toBeUndefined();
    });

    it("reads a folder once, when it is opened", async () => {
        const calls = serve({ root: [node(1, null, true)], 1: [node(3, 1)] });
        const store = useProjectsStore();
        await store.open(5);
        await Promise.all([store.loadFolder(1), store.loadFolder(1)]);
        expect(calls.filter((c) => c.includes("parent_id=1"))).toHaveLength(1);
        expect(store.tree[0].children?.map((n) => n.id)).toEqual([3]);
        expect(store.flat.map((n) => n.id)).toEqual([1, 3]);
    });

    it("re-reads every level it read on a refresh, and drops a folder that is gone", async () => {
        const levels: Record<string, FileNode[]> = {
            root: [node(1, null, true), node(2, null, true)],
            1: [node(3, 1)],
            2: [node(4, 2)],
        };
        const calls = serve(levels);
        const store = useProjectsStore();
        await store.open(5);
        await store.loadFolder(1);
        await store.loadFolder(2);
        levels.root = [node(1, null, true)];
        levels[1] = [node(3, 1), node(6, 1)];
        delete levels[2];
        calls.length = 0;
        await store.refresh();
        expect(calls.filter((c) => c.includes("/children"))).toHaveLength(3);
        expect(store.flat.map((n) => n.id)).toEqual([1, 3, 6]);
        expect(store.error).toBeUndefined();
    });

    it("forgets the folders of the project before", async () => {
        serve({ root: [node(1, null, true)], 1: [node(3, 1)] });
        const store = useProjectsStore();
        await store.open(5);
        await store.loadFolder(1);
        PROJECT.id = 6;
        try {
            await store.open(6);
        } finally {
            PROJECT.id = 5;
        }
        expect(store.tree[0].children).toBeUndefined();
    });
});

describe("assemble", () => {
    it("hangs a level under its folder and leaves an unread one as it came", () => {
        const levels = new Map<number | null, FileNode[]>([
            [null, [node(1, null, true), node(2, null, true)]],
            [1, [node(3, 1)]],
        ]);
        const [one, two] = assemble(levels);
        expect(one.children?.map((n) => n.id)).toEqual([3]);
        expect(two.children).toBeUndefined();
    });
});

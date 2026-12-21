import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useProjectTree } from "./useProjectTree";

/**
 * A project's tree is read a level at a time (2026-10-30): the root when the
 * project opens, a folder when it opens. The whole tree of a mirrored
 * directory took long enough to read as a hang.
 */

const LEVELS: Record<string, unknown[]> = {
    "/api/projects/1/children": [
        { id: 10, name: "anlagen", is_folder: true, child_count: 1 },
        { id: 11, name: "bericht.pdf", is_folder: false },
    ],
    "/api/projects/1/children?parent_id=10": [
        { id: 20, name: "messungen", is_folder: true, child_count: 1 },
    ],
    "/api/projects/1/children?parent_id=20": [
        { id: 30, name: "zug.pdf", is_folder: false },
    ],
};

const fetched: string[] = [];

beforeEach(() => {
    fetched.length = 0;
    useProjectTree().forget();
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
        fetched.push(url);
        const nodes = LEVELS[url];
        return nodes
            ? new Response(JSON.stringify({ nodes }), { status: 200 })
            : new Response("", { status: 404 });
    }));
});
afterEach(() => vi.unstubAllGlobals());

describe("a project tree, a level at a time", () => {
    it("reads only the root when a project opens", async () => {
        const tree = useProjectTree();
        await tree.load(1);
        expect(fetched).toEqual(["/api/projects/1/children"]);
        expect(tree.entry(1)?.nodes.map((n) => n.name)).toEqual(["anlagen", "bericht.pdf"]);
    });

    it("reads a folder when it opens, and only once", async () => {
        const tree = useProjectTree();
        await tree.load(1);
        tree.toggle(1, 10);
        expect(tree.isOpen(1, 10)).toBe(true);
        await vi.waitFor(() => expect(tree.level(1, 10)?.loaded).toBe(true));
        tree.toggle(1, 10);
        tree.toggle(1, 10);
        expect(fetched.filter((u) => u.endsWith("parent_id=10"))).toHaveLength(1);
    });

    it("opens the way to a file: every folder above it, read and open", async () => {
        const tree = useProjectTree();
        await tree.openPath(1, [10, 20]);
        expect(tree.isOpen(1, 10) && tree.isOpen(1, 20)).toBe(true);
        expect(tree.level(1, 20)?.nodes.map((n) => n.id)).toEqual([30]);
    });

    it("says when a level could not be read", async () => {
        const tree = useProjectTree();
        await tree.loadLevel(1, 99);
        expect(tree.level(1, 99)?.error).toBe("404");
    });
});

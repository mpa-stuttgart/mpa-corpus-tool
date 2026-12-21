import { reactive, ref } from "vue";
import type { FileNode } from "@/stores/projects";

/**
 * The tree of one project, fetched a LEVEL at a time when somebody opens it —
 * and kept.
 *
 * The source list shows one row per PROJECT (the report), because that is the
 * unit of work; what else the project holds — the manuscript, the measurement
 * series, the annexes — is a tree, and a tree nobody has opened is a request
 * nobody should have paid for. So the list carries `file_count` and this
 * fetches the rest on the first expand.
 *
 * One level per request (2026-10-30): the root when the project opens, a
 * folder when it opens (`GET /api/projects/{id}/children`). It was the whole
 * tree at once, and a mirrored directory of thousands of files took long
 * enough to read as a hang before its first row could be drawn.
 *
 * Which folders are open lives here too, per project, so the reader's "reveal
 * in file tree" can open the way to a file and the tree draws it open — and
 * which PROJECTS are open (`expandedProjects`): an opened project stays open
 * when its column folds to the rail and comes back, as its folders always did.
 *
 * The cache is module-level rather than per-component: the rail remounts when
 * the workbench rearranges its columns, and re-fetching the same three trees on
 * every layout change is the kind of waste that only shows up on a slow link.
 * A project's tree changes when somebody uploads into it, which happens on the
 * admin page and reloads there — `forget` is how that invalidation would
 * arrive here.
 */

/** A tree node as the level route serves it: a folder says how many entries
 *  it holds, so an empty one is told apart from one not read yet. */
export type LevelNode = FileNode & { child_count?: number };

interface Entry {
    nodes: LevelNode[];
    loading: boolean;
    loaded: boolean;
    error?: string;
}

/** `<project>:<folder>`, the root being folder `root`. */
function keyOf(projectId: number, parentId: number | null): string {
    return `${projectId}:${parentId ?? "root"}`;
}

const levels = reactive(new Map<string, Entry>());
const openFolders = reactive(new Map<number, Set<number>>());

/** The projects opened in the holdings list. A ref holding a fresh Set on every
 *  change, the way the list has always written it. */
const expandedProjects = ref(new Set<number>());

export function useProjectTree() {
    /** One level: the project's root (`parentId` null) or a folder's entries. */
    function level(projectId: number, parentId: number | null = null): Entry | undefined {
        return levels.get(keyOf(projectId, parentId));
    }

    /** The root level — what the list asks while a project opens. */
    function entry(projectId: number): Entry | undefined {
        return level(projectId, null);
    }

    async function loadLevel(projectId: number, parentId: number | null = null): Promise<void> {
        const key = keyOf(projectId, parentId);
        const known = levels.get(key);
        if (known && (known.loading || known.loaded)) return;
        // Every state change is a `set`, never a field assignment on an entry
        // already in the map. A reactive Map hands out a proxy of the stored
        // object on `get`, and writing to the object the caller happens to
        // hold writes past that proxy: the value changes and nothing re-runs.
        levels.set(key, { nodes: [], loading: true, loaded: false });
        try {
            const query = parentId == null ? "" : `?parent_id=${parentId}`;
            const res = await fetch(`/api/projects/${projectId}/children${query}`, {
                credentials: "same-origin",
            });
            if (!res.ok) throw new Error(String(res.status));
            const data = await res.json();
            levels.set(key, {
                nodes: (data.nodes ?? []) as LevelNode[],
                loading: false,
                loaded: true,
            });
        } catch (err) {
            levels.set(key, {
                nodes: [],
                loading: false,
                loaded: false,
                error: err instanceof Error ? err.message : String(err),
            });
        }
    }

    /** Open a project: its root level. */
    function load(projectId: number): Promise<void> {
        return loadLevel(projectId, null);
    }

    function isOpen(projectId: number, folderId: number): boolean {
        return openFolders.get(projectId)?.has(folderId) ?? false;
    }

    function setOpen(projectId: number, folderIds: readonly number[], open: boolean): void {
        const next = new Set(openFolders.get(projectId) ?? []);
        for (const id of folderIds) {
            if (open) next.add(id);
            else next.delete(id);
        }
        openFolders.set(projectId, next);
    }

    /** Open or close one folder; opening reads what it holds. */
    function toggle(projectId: number, folderId: number): void {
        const open = !isOpen(projectId, folderId);
        setOpen(projectId, [folderId], open);
        if (open) void loadLevel(projectId, folderId);
    }

    /** Open the way to a file: the root and every folder above it, outermost
     *  first (`ancestors` of `/api/doc`). Resolves once every level is read. */
    async function openPath(projectId: number, ancestors: readonly number[]): Promise<void> {
        setOpen(projectId, ancestors, true);
        await Promise.all([
            loadLevel(projectId, null),
            ...ancestors.map((id) => loadLevel(projectId, id)),
        ]);
    }

    function forget(projectId?: number): void {
        if (projectId === undefined) {
            levels.clear();
            openFolders.clear();
            expandedProjects.value = new Set();
            return;
        }
        for (const key of [...levels.keys()]) {
            if (key.startsWith(`${projectId}:`)) levels.delete(key);
        }
        openFolders.delete(projectId);
        if (expandedProjects.value.has(projectId)) {
            const next = new Set(expandedProjects.value);
            next.delete(projectId);
            expandedProjects.value = next;
        }
    }

    return { entry, level, load, loadLevel, isOpen, toggle, openPath, forget, expandedProjects };
}

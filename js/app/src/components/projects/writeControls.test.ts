import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
    mayManage, mayWrite, permitted, preferredGroup, useProjectsStore, type FileNode,
} from "@/stores/projects";

/**
 * Write controls stand only where the asker may write (2026-10-14).
 *
 * `write` is a project's files — upload, new folders, rename, move, delete;
 * `manage` is the project itself — its scope, its group, its shares,
 * deleting it. Reading includes the archive: a project or a folder as a zip is
 * every reader's (2026-10-15). The server refuses the rest anyway; the page
 * does not offer a gesture that would only collect the refusal.
 */

const read = (name: string) =>
    readFileSync(fileURLToPath(new URL(`./${name}`, import.meta.url)), "utf-8");

const node = (over: Partial<FileNode> = {}): FileNode => ({
    id: 1, parent_id: null, name: "a.pdf", path: "a.pdf", content_type: "application/pdf",
    is_folder: false, storage_plugin: null, content_version: 1, state: "ready", size: 1,
    parts: 1, part_type: null, filename: "a.pdf", can_rename: true, can_delete: true,
    aspects: null, aspects_resolved: [], ...over,
});

describe("the permission of a project", () => {
    it("reads write and manage off the answer", () => {
        const reader = { permissions: { level: "read" as const, write: false, manage: false } };
        const writer = { permissions: { level: "write" as const, write: true, manage: false } };
        expect([mayWrite(reader), mayManage(reader)]).toEqual([false, false]);
        expect([mayWrite(writer), mayManage(writer)]).toEqual([true, false]);
        expect(mayWrite(null)).toBe(false);
    });

    it("folds a reader's permission into every node of the tree", () => {
        const tree = [node({ is_folder: true, children: [node({ id: 2 })] })];
        const seen = permitted(tree, false);
        expect(seen[0].can_rename).toBe(false);
        expect(seen[0].children?.[0].can_delete).toBe(false);
        // What the holder says stays untouched for a writer.
        expect(permitted(tree, true)).toBe(tree);
    });

    it("creates in the first group the asker may create in", () => {
        expect(preferredGroup([{ id: 2, name: "B" }, { id: 1, name: "A" }])?.id).toBe(2);
        expect(preferredGroup([])).toBeNull();
    });
});

describe("the store", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("opens a read-only project with every node read-only", async () => {
        vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(
            url.includes("/children")
                ? { nodes: [node()] }
                : { project: { id: 5, permissions: { level: "read", write: false, manage: false } } },
        ))));
        const store = useProjectsStore();
        await store.open(5);
        expect(store.tree[0].can_rename).toBe(false);
        expect(store.tree[0].can_delete).toBe(false);
    });

    it("sends the group a new project goes to", async () => {
        const fetch = vi.fn(async () => new Response(JSON.stringify({ id: 9 })));
        vi.stubGlobal("fetch", fetch);
        const store = useProjectsStore();
        store.creatableGroups = [{ id: 4, name: "Holzbau" }];
        await store.createWithFiles("Neu", []);
        const [, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
        expect(JSON.parse(String(init.body)).group_id).toBe(4);
    });
});

describe("the projects page draws only what is allowed", () => {
    const page = read("ProjectsView.vue");
    const tree = read("ProjectFileTree.vue");
    const row = read("ProjectTreeNode.vue");

    it("puts uploads and new folders behind write", () => {
        expect(page).toMatch(/v-if="canWrite"[^>]*:tooltip="t\('projects\.folder\.add'\)"/s);
        expect(page).toMatch(/v-if="canWrite"[^>]*:tooltip="t\('projects\.upload\.button'\)"/s);
        expect(page).toContain(':writable="canWrite"');
        expect(tree).toContain("if (!props.writable) return;");
        expect(row).toContain('v-if="node.is_folder && tree.writable.value"');
    });

    it("puts the project's own controls behind manage", () => {
        expect(page).toMatch(/v-if="canManage"[^>]*:tooltip="t\('projects\.delete'\)"/s);
        expect(page).toMatch(/v-if="canManage"[^>]*:tooltip="t\('projects\.primary'\)"/s);
        expect(page.match(/:readonly="!canManage"/g)?.length).toBe(3);
        expect(page).toContain(':manages="canManage"');
    });

    it("offers the archive to every reader, of the project and of a folder", () => {
        const button = page.match(/<TooltipButton(?:(?!<\/TooltipButton>).)*?:tooltip="t\('projects\.downloadZip'\)"/s)?.[0] ?? "";
        expect(button).not.toBe("");
        expect(button.slice(button.lastIndexOf("<TooltipButton"))).not.toContain("v-if");
        expect(row).toContain(':disabled="node.state === \'missing\'"');
        expect(row).not.toMatch(/node\.is_folder && !tree\.manages/);
    });

    it("offers a new project only where there is a group to put it in", () => {
        expect(page).toMatch(/v-if="canCreate"[^>]*:tooltip="t\('projects\.new\.button'\)"/s);
        expect(page).toContain("const canCreate = computed(() => store.creatableGroups.length > 0);");
    });

    it("keeps the machine behind the corpus for whoever runs the group's pipelines", () => {
        expect(page).toContain("const machine = computed(() => administersCurrentGroup(auth.user));");
        expect(page).toContain('<AnalysisStatusBar v-if="machine"');
        expect(page).toContain(':can-edit-levels="machine"');
    });
});

describe("the scope picker's \"what runs\" card is the project's admins'", () => {
    const page = read("ProjectsView.vue");
    const dialog = read("NewProjectDialog.vue");
    const card = read("AspectRunsPreview.vue");
    const button = read("AspectScopeButton.vue");

    it("asks through the project for who manages it, not the machine's route", () => {
        expect(page).toContain("store.current && canManage.value && store.aspectPipelineId != null");
        expect(page).toContain("`/api/projects/${store.current.id}/aspects/runs`");
        expect(page.match(/:runs-at="runsAt"/g)?.length).toBe(3);
        expect(page).not.toContain(':pipeline-id="isAdmin ? store.aspectPipelineId : null"\n                            :unpublished');
        expect(button).toContain(':endpoint="runsAt"');
        expect(card).toContain("await fetch(props.endpoint, {");
        expect(card).not.toContain("/api/admin/");
    });

    it("asks through the group while a project is made in it", () => {
        expect(dialog).toContain("`/api/groups/${groupId.value}/aspects/runs`");
        expect(dialog).toContain(':endpoint="runsAt"');
    });
});

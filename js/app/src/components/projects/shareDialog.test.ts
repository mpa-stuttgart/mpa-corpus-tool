import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useGroupsStore } from "@/stores/groups";
import { useProjectsStore, type ProjectShare } from "@/stores/projects";
import { shareTargets, shareValue, targetBody } from "./shareTargets";

/**
 * Sharing a project beyond its group (2026-10-14): to one account or one
 * group, for reading or for writing. The picker offers what a share can still
 * add; the store sends exactly one target.
 */

const share = (over: Partial<ProjectShare>): ProjectShare => ({
    id: 1, role: "read", user: null, group: null, granted_by: "admin",
    granted_at: "2026-10-14T00:00:00Z", ...over,
});

describe("what the share picker offers", () => {
    const people = [
        { id: "u1", username: "carl" },
        { id: "u2", username: "berta" },
        { id: "u3", username: "anna" },
    ];
    const groups = [
        { id: 1, name: "Allgemein" },
        { id: 2, name: "Holzbau" },
        { id: 3, name: "Brandschutz" },
    ];

    it("groups first, then accounts, each by name", () => {
        const offered = shareTargets({ people, groups, shares: [], ownGroupId: null });
        expect(offered.map((x) => x.label)).toEqual(
            ["Allgemein", "Brandschutz", "Holzbau", "anna", "berta", "carl"]);
    });

    it("leaves out the group that holds it, what it is shared with, and the asker", () => {
        const offered = shareTargets({
            people, groups,
            shares: [share({ user: { id: "u2", username: "berta" } }),
                     share({ id: 2, group: { id: 3, name: "Brandschutz" } })],
            ownGroupId: 1,
            selfId: "u1",
        });
        expect(offered.map((x) => x.value)).toEqual(["group:2", "user:u3"]);
    });

    it("sends exactly one target per share", () => {
        expect(targetBody("user:u-7")).toEqual({ user_id: "u-7" });
        expect(targetBody("group:4")).toEqual({ group_id: 4 });
        expect(targetBody("group:x")).toBeNull();
        expect(targetBody("")).toBeNull();
        expect(shareValue(share({ group: { id: 4, name: "Holzbau" } }))).toBe("group:4");
    });
});

describe("the store's share calls", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("posts the target and the role, and marks the project as shared", async () => {
        const list = [share({ user: { id: "u2", username: "berta" }, role: "write" })];
        const fetch = vi.fn(async () => new Response(JSON.stringify({ shares: list })));
        vi.stubGlobal("fetch", fetch);
        const store = useProjectsStore();
        store.projects = [{ id: 5, shared: false } as never];
        const got = await store.share(5, { user_id: "u2" }, "write");
        expect(got).toEqual(list);
        const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
        expect(url).toBe("/api/projects/5/shares");
        expect(init.method).toBe("POST");
        expect(JSON.parse(String(init.body))).toEqual({ user_id: "u2", role: "write" });
        expect(store.projects[0].shared).toBe(true);
    });

    it("lists every group by name for the picker, not only the asker's", async () => {
        const all = [{ id: 1, name: "Allgemein" }, { id: 2, name: "Holzbau" }];
        const fetch = vi.fn(async () => new Response(JSON.stringify({ groups: all })));
        vi.stubGlobal("fetch", fetch);
        const groups = useGroupsStore();
        expect(await groups.loadNames()).toEqual(all);
        expect(groups.names).toEqual(all);
        const [url] = fetch.mock.calls[0] as unknown as [string];
        expect(url.split("?")[0]).toBe("/api/groups/names");
    });

    it("revokes one share by its id", async () => {
        const fetch = vi.fn(async () => new Response(JSON.stringify({ shares: [] })));
        vi.stubGlobal("fetch", fetch);
        const store = useProjectsStore();
        expect(await store.unshare(5, 9)).toEqual([]);
        const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
        expect(url).toBe("/api/projects/5/shares/9");
        expect(init.method).toBe("DELETE");
    });
});

describe("the share dialog", () => {
    const dialog = readFileSync(fileURLToPath(new URL("./ShareDialog.vue", import.meta.url)), "utf-8");
    const page = readFileSync(fileURLToPath(new URL("./ProjectsView.vue", import.meta.url)), "utf-8");

    it("offers read and write, and nothing beyond", () => {
        expect(dialog).toContain('<SelectItem value="read">');
        expect(dialog).toContain('<SelectItem value="write">');
        expect(dialog).not.toContain('value="manage"');
    });

    it("offers every group, so a group admin reaches another department", () => {
        expect(dialog).toContain("groups: groups.names,");
        expect(dialog).toContain("groups.loadNames()");
        expect(dialog).not.toContain("groups: groups.groups");
    });

    it("is opened only by who manages the project", () => {
        expect(page).toMatch(/v-if="canManage"\s+variant="ghost"\s+size="icon"\s+data-share-button/);
        expect(page).toContain('<ShareDialog v-model:open="shareOpen" :project="store.current" />');
    });
});

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import type { GroupSummary } from "@/stores/groups";
import { addablePeople, deletable, deleteQuestion, moveTargets } from "./groupRules";

/**
 * The groups page (2026-10-14): what it offers to whom, and what a delete
 * asks before it moves anything.
 */

const group = (over: Partial<GroupSummary> = {}): GroupSummary => ({
    id: 2, name: "Holzbau", description: null, created_at: "2026-10-14T00:00:00Z",
    role: "admin", can_manage: true, member_count: 1, project_count: 0,
    ...over,
});

describe("the rules of the groups page", () => {
    it("offers as members only accounts not yet in the group", () => {
        const people = [{ id: "b", username: "berta" }, { id: "a", username: "anton" },
                        { id: "c", username: "carl" }];
        const members = [{ user_id: "b", username: "berta", role: "member" as const,
                           added_at: "", is_global_admin: false }];
        expect(addablePeople(people, members).map((p) => p.username)).toEqual(["anton", "carl"]);
    });

    it("lets only the global admin delete, any group, while its projects have somewhere to go", () => {
        // No default group (2026-11-13): the first group goes like any other.
        const other = group({ id: 1, name: "Allgemein" });
        expect(deletable(group(), [group()], true)).toBe(true);
        expect(deletable(group(), [group()], false)).toBe(false);
        expect(deletable(group({ project_count: 3 }), [group(), other], true)).toBe(true);
        expect(deletable(group({ project_count: 3 }), [group()], true)).toBe(false);
    });

    it("offers every other group as the place the projects move to", () => {
        const groups = [group({ id: 3, name: "Zerspanung" }), group(),
                        group({ id: 1, name: "Allgemein" })];
        expect(moveTargets(groups, group()).map((g) => g.name)).toEqual(["Allgemein", "Zerspanung"]);
    });

    it("names how many projects move; the dialog asks where", () => {
        expect(deleteQuestion(group())).toEqual(
            { key: "groups.deleteConfirm", values: { name: "Holzbau" } });
        expect(deleteQuestion(group({ project_count: 4 }))).toEqual({
            key: "groups.deleteConfirmMove",
            values: { name: "Holzbau", n: 4 },
            plural: 4,
        });
    });
});

describe("the groups page", () => {
    const view = readFileSync(fileURLToPath(new URL("./GroupsView.vue", import.meta.url)), "utf-8");
    const rail = readFileSync(fileURLToPath(new URL("../sidebar/SidebarRail.vue", import.meta.url)), "utf-8");
    const router = readFileSync(fileURLToPath(new URL("../../router/index.ts", import.meta.url)), "utf-8");

    it("creates, renames and deletes only for who may create groups", () => {
        expect(view).toMatch(/v-if="store\.canCreate"\s+size="icon-sm"\s+variant="ghost"\s+data-group-create/);
        expect(view).toContain('<template v-if="store.canCreate && !renaming">');
    });

    it("asks before a delete, and the question is the catalogue's", () => {
        expect(view).toContain("askConfirm(");
        expect(view).toContain("deleteQuestion(group)");
        // A group that holds projects asks where they go.
        expect(view).toContain("<GroupDeleteDialog");
        expect(view).toContain("moveTargets(store.groups, moving.value)");
    });

    it("never spells the word for the thing outside the catalogue", () => {
        const template = view.slice(view.indexOf("<template>"));
        expect(template).not.toMatch(/>\s*Gruppe|>\s*Group/);
    });

    it("is the global admin's, a tab beside the accounts (2026-10-15)", () => {
        // The feedback tab (2026-11-24) and the installation's (2026-12-01)
        // light the same lamp.
        expect(rail).toContain(':active="ADMIN_PAGES.has(String(route.name))"');
        expect(rail).toContain(
            'new Set(["admin-users", "admin-groups", "admin-feedback", "admin-installation"])');
        expect(view).toContain('<PeopleTabs current="groups" />');
        const guarded = router.slice(router.indexOf('path: "/admin/groups"'));
        expect(guarded.slice(0, guarded.indexOf("\n        },"))).toContain(
            "beforeEnter: adminOnly,");
        const gate = router.slice(router.indexOf("async function adminOnly()"));
        expect(gate.slice(0, gate.indexOf("\n}"))).toContain(
            'if (!(await signedInUser())?.isAdmin) return { name: "home" };');
    });

    it("staffs a group through the one members component", () => {
        expect(view).toContain('<GroupMembers ref="members"');
    });
});

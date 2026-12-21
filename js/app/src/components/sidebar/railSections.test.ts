import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The rail in three sections (2026-10-15): what everybody uses, what the
 * admin of the group one reads in uses, what the global admin uses — each
 * drawn only for whoever it is for, behind a divider of its own.
 */
const rail = readFileSync(fileURLToPath(new URL("./SidebarRail.vue", import.meta.url)), "utf-8");
const template = rail.slice(rail.indexOf("<template>"));

function section(name: "group" | "admin"): string {
    const start = template.indexOf(`data-rail-section="${name}"`);
    const next = template.indexOf("data-rail-section=", start + 1);
    const end = next === -1 ? template.indexOf('<div class="flex-1" />') : next;
    return template.slice(start, end);
}

describe("the rail", () => {
    it("draws the group's section for whoever administers the group one reads in", () => {
        expect(rail).toContain("const showGroupSection = computed(() => administersCurrentGroup(auth.user));");
        expect(template).toContain('<div v-if="showGroupSection" class="my-1 h-px w-6 shrink-0 bg-seam" data-rail-section="group" />');
        expect(section("group")).toContain("router.push({ name: 'projects' })");
        // A group runs its own pipelines (2026-10-15).
        expect(section("group")).toContain("router.push({ name: 'admin-pipelines' })");
    });

    it("draws the global admin's section for the global admin only", () => {
        expect(rail).toContain("const showAdminSection = computed(() => !!auth.user?.isAdmin);");
        const admin = section("admin");
        expect(admin).toContain("router.push({ name: 'admin-users' })");
        // The default pipeline, whichever group one reads in (2026-10-25).
        expect(admin).toContain("router.push({ name: 'admin-pipelines', query: { scope: 'default' } })");
        expect(admin.match(/v-if="showAdminSection"/g)?.length).toBe(2);
    });

    it("offers the comparison above the sections, to whoever may compare in the group", () => {
        // A group's admins always, its members once opened (2026-12-14).
        expect(rail).toContain("const showComparison = computed(() => canCompare(auth.user));");
        const top = template.slice(0, template.indexOf('data-rail-section="group"'));
        expect(top).toContain('v-if="showComparison"');
        expect(top).toContain("router.push({ name: 'compare' })");
        expect(template.match(/name: 'compare' \}/g)?.length).toBe(1);
    });

    it("has one entry for the projects and the members, and one for accounts and groups", () => {
        expect(template).not.toContain("name: 'admin-groups'");
        expect(template.match(/name: 'projects'/g)?.length).toBe(1);
    });

    it("offers the switcher only where there is another group", () => {
        expect(template).toContain('<GroupSwitcher v-if="canSwitchGroup(auth.user)" />');
    });
});

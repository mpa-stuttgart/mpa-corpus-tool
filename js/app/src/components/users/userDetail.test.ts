import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import de from "@/i18n/locales/de";
import en from "@/i18n/locales/en-US";

/**
 * The account picked on the users page opens in a sheet to its right
 * (2026-11-26): the tool's groups it is in, directly or through a directory
 * group, and what the directory sign-ins said — a directory group's people
 * as of each one's last sign-in, a person's directory groups as of theirs.
 */
const read = (rel: string) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf-8");
const view = read("./UserManagementView.vue");
const panel = read("./UserDetail.vue");

describe("the users page", () => {
    it("opens the panel only once an account is picked, and keeps the pick in the query", () => {
        expect(view).toContain('<UserDetail\n                v-if="selectedId"');
        expect(view).toContain('route.query.user');
        expect(view).toContain('@click="pick(u.id)"');
        // A row no longer unfolds in place.
        expect(view).not.toContain("relationsOf");
    });

    it("picks with a button, so the switch and the bin keep acting on the row", () => {
        const row = view.slice(view.indexOf("data-user-pick"));
        expect(row.indexOf("data-user-pick")).toBeLessThan(row.indexOf("<Switch"));
        expect(view.slice(view.indexOf("data-user-pick"), view.indexOf("<Switch"))).toContain("</button>");
    });
});

describe("the detail panel", () => {
    it("reads one account and says its groups, its directory side and when", () => {
        expect(panel).toContain("admin.userDetail(id)");
        expect(panel).toContain("data-user-detail-groups");
        expect(panel).toContain("data-user-detail-members");
        expect(panel).toContain("data-user-detail-directory-groups");
        expect(panel).toContain("m.seenAt");
        expect(panel).toContain('name: "admin-groups", query: { group: String(id) }');
        expect(read("../groups/GroupsView.vue")).toContain("route.query.group");
    });

    it("says it is a record of sign-ins, in both languages, never a group", () => {
        for (const catalog of [de, en]) {
            const words = (catalog as unknown as { users: { detail: Record<string, string> } }).users.detail;
            for (const key of ["groups", "via", "alsoVia", "members", "membersNote", "directoryGroupsAt"]) {
                expect(words[key]).toBeTruthy();
            }
        }
        expect(de.users.detail.membersNote).toContain("letzten Anmeldung");
        expect(de.users.detail.directoryGroups).toContain("Verzeichnisgruppen");
    });
});

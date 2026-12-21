import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { administersCurrentGroup, canSwitchGroup, currentGroupOf } from "./auth";
import { useGroupsStore, type GroupSummary } from "./groups";

/**
 * The access groups (2026-10-14): the store speaks the routes, and the page
 * draws what it answers.
 */

const summary = (over: Partial<GroupSummary> = {}): GroupSummary => ({
    id: 1, name: "Allgemein", description: null, created_at: "2026-10-14T00:00:00Z",
    role: "admin", can_manage: true, member_count: 2, project_count: 3,
    ...over,
});

type Call = [string, RequestInit | undefined];

function stub(answers: Record<string, unknown>) {
    const calls: Call[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
        calls.push([url, init]);
        const path = url.split("?")[0];
        const key = `${init?.method ?? "GET"} ${path}`;
        const body = answers[key];
        if (body === undefined) return new Response(JSON.stringify({ detail: "nope" }), { status: 404 });
        if (body instanceof Response) return body;
        return new Response(JSON.stringify(body));
    }));
    return calls;
}

describe("the groups store", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("lists the groups and whether the asker may create them", async () => {
        stub({ "GET /api/groups": { groups: [summary()], can_create: true } });
        const store = useGroupsStore();
        await store.load();
        expect(store.groups.map((g) => g.name)).toEqual(["Allgemein"]);
        expect(store.canCreate).toBe(true);
    });

    it("asks in the page's language, so refusals arrive worded", async () => {
        const calls = stub({ "GET /api/groups": { groups: [], can_create: false } });
        await useGroupsStore().load();
        expect(calls[0][0]).toMatch(/\/api\/groups\?lang=/);
    });

    it("deletes into the group the person picked", async () => {
        const calls = stub({
            "DELETE /api/groups/7": { ok: true, id: 7, moved_projects: 4, moved_to: 1 },
            "GET /api/groups": { groups: [summary()], can_create: true },
        });
        const moved = await useGroupsStore().remove(7, 1);
        expect(moved).toBe(4);
        expect(calls[0][0]).toContain("/api/groups/7?move_to=1");
        expect(calls[0][1]?.method).toBe("DELETE");
    });

    it("deletes an empty group without naming a target", async () => {
        const calls = stub({
            "DELETE /api/groups/7": { ok: true, id: 7, moved_projects: 0, moved_to: null },
            "GET /api/groups": { groups: [summary()], can_create: true },
        });
        expect(await useGroupsStore().remove(7)).toBe(0);
        expect(calls[0][0]).not.toContain("move_to");
    });

    it("says why a delete was refused", async () => {
        stub({
            "DELETE /api/groups/1": new Response(JSON.stringify({ detail: "Die Gruppe hält noch 3 Projekte." }),
                                                 { status: 409 }),
        });
        const store = useGroupsStore();
        expect(await store.remove(1)).toBeNull();
        expect(store.error).toBe("Die Gruppe hält noch 3 Projekte.");
    });

    it("adds a member, or changes the role, with one PUT", async () => {
        const calls = stub({
            "PUT /api/groups/3/members/u-9": { group_id: 3, user_id: "u-9", role: "admin" },
            "GET /api/groups": { groups: [], can_create: false },
        });
        expect(await useGroupsStore().setMember(3, "u-9", "admin")).toBe(true);
        expect(calls[0][1]?.method).toBe("PUT");
        expect(JSON.parse(String(calls[0][1]?.body))).toEqual({ role: "admin" });
    });

    it("keeps the people list empty where the server refuses it", async () => {
        stub({ "GET /api/people": new Response(JSON.stringify({ detail: "forbidden" }), { status: 403 }) });
        const store = useGroupsStore();
        expect(await store.loadPeople()).toEqual([]);
    });
});

describe("the group one reads in (2026-10-15)", () => {
    const user = (isAdmin: boolean, roles: ("member" | "admin" | "guest")[], group: number | null = 1) => ({
        id: "u", username: "u", isAdmin, group,
        contexts: roles.map((role, i) => ({ id: i + 1, name: `G${i}`, role })),
    });

    it("is the one the account names, with the role there", () => {
        expect(currentGroupOf(user(false, ["member", "admin"], 2))?.role).toBe("admin");
        expect(currentGroupOf(user(false, ["member"], null))).toBeNull();
        expect(currentGroupOf(undefined)).toBeNull();
    });

    it("shows the group's section to its admins and to the global admin", () => {
        expect(administersCurrentGroup(user(true, ["admin"]))).toBe(true);
        expect(administersCurrentGroup(user(false, ["admin", "member"], 1))).toBe(true);
        // An admin of ANOTHER group reads here as a member.
        expect(administersCurrentGroup(user(false, ["member", "admin"], 1))).toBe(false);
        expect(administersCurrentGroup(user(false, ["guest"]))).toBe(false);
        expect(administersCurrentGroup(undefined)).toBe(false);
    });

    it("offers a switch only where there is a second group", () => {
        expect(canSwitchGroup(user(false, ["member"]))).toBe(false);
        expect(canSwitchGroup(user(false, ["member", "guest"]))).toBe(true);
        expect(canSwitchGroup({ id: "u", username: "u", isAdmin: false })).toBe(false);
    });
});

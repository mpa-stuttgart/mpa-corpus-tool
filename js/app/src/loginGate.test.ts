import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, reactive } from "vue";
import { gateFor, meansSessionGone, onceSignedIn, watchSessionExpiry } from "@/lib/sessionGate";
import { useAuthStore } from "@/stores/auth";
import { usePluginsStore } from "@/stores/plugins";

/**
 * The tool is behind a sign-in (2026-10-14): without a session the shell shows
 * the sign-in card and nothing of the corpus behind it — no workbench, no rail,
 * no plugin modules, no request but the auth ones. One page stays open, the
 * styleguide, because it holds no corpus data.
 */

const read = (path: string) =>
    readFileSync(fileURLToPath(new URL(path, import.meta.url)), "utf-8");

describe("what the shell draws", () => {
    const base = { sessionChecked: true, routed: true, signedIn: false, publicRoute: false };

    it("draws the sign-in card, and only that, without a session", () => {
        expect(gateFor(base)).toBe("sign-in");
    });

    it("draws the application once somebody is signed in", () => {
        expect(gateFor({ ...base, signedIn: true })).toBe("app");
    });

    it("waits for the session check rather than flashing either", () => {
        expect(gateFor({ ...base, sessionChecked: false })).toBe("wait");
        expect(gateFor({ ...base, routed: false })).toBe("wait");
    });

    it("keeps the open pages open without an account", () => {
        expect(gateFor({ ...base, publicRoute: true })).toBe("public");
        // …and draws them inside the application for somebody signed in.
        expect(gateFor({ ...base, publicRoute: true, signedIn: true })).toBe("app");
    });

    it("mounts the workbench only behind the gate", () => {
        const app = read("./App.vue");
        expect(app).toContain('<Workbench v-if="gate === \'app\'" />');
        expect(app).toContain('<LoginGate v-else-if="gate === \'sign-in\'" />');
        // The workbench is the one mount of the corpus surfaces.
        expect(app.match(/<Workbench\b/g)).toHaveLength(1);
    });

    it("marks exactly the styleguide as open", () => {
        const router = read("./router/index.ts");
        const open = [...router.matchAll(/path: "([^"]+)",\s*\n\s*name: "[^"]+",(?:\s*\/\/[^\n]*\n)*\s*meta: \{ public: true \}/g)]
            .map((m) => m[1]);
        expect(open.sort()).toEqual(["/styleguide"]);
    });
});

describe("nothing of the corpus is fetched without a session", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("starts the plugin inventory only after the sign-in", async () => {
        const fetch = vi.fn(async () => new Response(JSON.stringify({ ui_sdk: "2.3", plugins: [] })));
        vi.stubGlobal("fetch", fetch);
        const auth = useAuthStore();
        const plugins = usePluginsStore();
        onceSignedIn(auth, () => void plugins.load());
        await nextTick();
        expect(fetch).not.toHaveBeenCalled();

        auth.user = { id: "u1", username: "carl", isAdmin: false, groups: [] };
        await nextTick();
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(String((fetch.mock.calls[0] as unknown[])[0])).toBe("/api/plugins");

        // Once: a second sign-in does not load it again.
        auth.user = undefined;
        await nextTick();
        auth.user = { id: "u2", username: "berta", isAdmin: true, groups: [] };
        await nextTick();
        expect(fetch).toHaveBeenCalledTimes(1);
    });

    it("main.ts loads the plugins through the gate and nowhere else", () => {
        const main = read("./main.ts");
        expect(main).toContain("onceSignedIn(auth, () => void usePluginsStore(pinia).load(pinia));");
        expect(main.match(/usePluginsStore\(pinia\)\.load\(/g)).toHaveLength(1);
    });
});

describe("an expired session brings the card back", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("reads a 401 as session gone only off the auth routes", () => {
        expect(meansSessionGone("/api/projects", 401)).toBe(true);
        expect(meansSessionGone("http://host/api/search?q=x", 401)).toBe(true);
        expect(meansSessionGone("/api/auth/login", 401)).toBe(false);
        expect(meansSessionGone("/api/projects", 403)).toBe(false);
        expect(meansSessionGone("/assets/x.js", 401)).toBe(false);
    });

    it("asks /api/auth/me before it signs anybody out", async () => {
        const auth = reactive({
            user: { id: "u1" } as unknown,
            sessionRefused: vi.fn(async () => {}),
        });
        const target = { fetch: vi.fn(async () => new Response("", { status: 401 })) as unknown as typeof fetch };
        watchSessionExpiry(auth, target);
        await target.fetch("/api/projects");
        expect(auth.sessionRefused).toHaveBeenCalledTimes(1);
        await target.fetch("/api/auth/login");
        expect(auth.sessionRefused).toHaveBeenCalledTimes(1);
    });

    it("clears the user when the server agrees the session is gone", async () => {
        vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 401 })));
        const auth = useAuthStore();
        auth.user = { id: "u1", username: "carl", isAdmin: false };
        await auth.sessionRefused();
        expect(auth.user).toBeUndefined();
    });

    it("keeps the user when the server still knows them", async () => {
        const me = { id: "u1", username: "carl", isAdmin: false, groups: [] };
        vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(me))));
        const auth = useAuthStore();
        auth.user = { id: "u1", username: "carl", isAdmin: false };
        await auth.sessionRefused();
        expect(auth.user?.id).toBe("u1");
    });
});

describe("the sign-in card offers to register only where it is open", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("is closed until the server says otherwise", async () => {
        const auth = useAuthStore();
        expect(auth.registrationOpen).toBe(false);
        vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ open: true }))));
        await auth.checkRegistration();
        expect(auth.registrationOpen).toBe(true);
        vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
        await auth.checkRegistration();
        expect(auth.registrationOpen).toBe(false);
    });

    it("hides the toggle behind that answer", () => {
        const card = read("./components/auth/LoginCard.vue");
        expect(card).toContain('v-if="auth.registrationOpen || isSignup"');
    });
});

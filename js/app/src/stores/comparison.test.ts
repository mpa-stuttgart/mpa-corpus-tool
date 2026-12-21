import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentMessage } from "@/composables/useAgent";
import { useComparisonStore } from "./comparison";

vi.mock("./settings", () => ({
    useSettingsStore: () => ({ language: "de", defaultLlm: "qwen3:32b" }),
}));
vi.mock("./auth", () => ({ useAuthStore: () => ({ isAuthenticated: true }) }));

/**
 * A comparison column has a third axis — the analysis levels its data state is
 * read at — and keeps how long each of its answers took (2026-10-04).
 *
 * What is guarded here is that both reach where they matter: the levels into
 * the request that starts a column's thread and into the stored column, the
 * time onto the answer and into the stored turn, and both back out of a
 * stored comparison.
 */
beforeEach(() => setActivePinia(createPinia()));
afterEach(() => vi.unstubAllGlobals());

interface Call { url: string; method: string; body: Record<string, unknown> | null }

/** The backend, as far as a comparison talks to it: the history routes answer
 *  ok, and the agent answers every turn at once. */
function backend(): Call[] {
    const calls: Call[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const body = init?.body ? JSON.parse(String(init.body)) : null;
        calls.push({ url, method: init?.method ?? "GET", body });
        if (url === "/api/agent") {
            const events = [
                { type: "session", session_id: "s1" },
                { type: "result", status: "done", answer: "Bericht 9012345, S. 3.",
                  sources: [], session_id: "s1" },
            ];
            return new Response([
                ...events.map((ev) => `data: ${JSON.stringify(ev)}\n\n`),
                "data: [DONE]\n\n",
            ].join(""), { status: 200 });
        }
        if (url === "/api/comparisons" && init?.method === "POST") {
            return Response.json({ comparison: { id: "c1", title: "Titel" } });
        }
        return Response.json({ ok: true });
    }));
    return calls;
}

describe("the levels of a column", () => {
    it("travel with the request that starts its thread, and are stored with it", async () => {
        const calls = backend();
        const store = useComparisonStore();
        store.ensurePanels("qwen3:32b");
        const [limited, whole] = store.panels;
        store.setRun(limited.id, 2, "Standard · Lauf 2");
        store.setRun(whole.id, 2, "Standard · Lauf 2");
        store.setAspects(limited.id, ["minimal"]);

        await store.start("Welche Berichte behandeln Kupfer?");

        const asks = calls.filter((c) => c.url === "/api/agent").map((c) => c.body!);
        expect(asks).toHaveLength(2);
        expect(asks[0].as_if).toEqual({ aspects: ["minimal"] });
        expect(asks[0].run_id).toBe(2);
        // A column without levels reads its state as computed.
        expect(asks[1].as_if).toBeUndefined();
        // Both say they are a comparison's: what they spend is counted so.
        expect(asks.map((a) => a.comparison)).toEqual([true, true]);

        const opened = calls.find((c) => c.url === "/api/comparisons")!.body!;
        expect((opened.columns as { aspects: unknown }[]).map((c) => c.aspects))
            .toEqual([["minimal"], null]);
    });

    it("come back with a stored comparison", async () => {
        vi.stubGlobal("fetch", vi.fn(async () => Response.json({
            id: "c1", title: "Titel", created_at: "", updated_at: "", meta: null,
            columns: [
                { id: "a", position: 0, model: "qwen3:32b", run_id: 2,
                  run_label: "Standard · Lauf 2", aspects: ["minimal", "standard"],
                  messages: [
                      { id: "u1", role: "user", content: "Frage" },
                      { id: "a1", role: "agent", content: "Antwort",
                        elapsed_ms: 41_250 },
                  ] },
                { id: "b", position: 1, model: "qwen3:32b", run_id: 2,
                  messages: [] },
            ],
        })));
        const store = useComparisonStore();
        expect(await store.open("c1")).toBe(true);
        expect(store.panels.map((p) => p.aspects)).toEqual([["minimal", "standard"], null]);
        const answer = store.panels[0].panel.messages.value[1] as AgentMessage;
        expect(answer.elapsedMs).toBe(41_250);
    });
});

describe("how long an answer took", () => {
    it("is measured on the answer and stored with the turn", async () => {
        const calls = backend();
        const store = useComparisonStore();
        store.ensurePanels("qwen3:32b");

        await store.start("Welche Berichte behandeln Kupfer?");

        const answer = store.panels[0].panel.messages.value[1] as AgentMessage;
        expect(answer.status).toBe("answer");
        expect(answer.elapsedMs).toBeTypeOf("number");
        expect(answer.streamingSince).toBeUndefined();
        const stored = calls.filter((c) => c.url.endsWith("/nodes"))
            .flatMap((c) => c.body!.nodes as { role: string; elapsed_ms?: number | null }[]);
        const agent = stored.filter((n) => n.role === "agent");
        expect(agent).toHaveLength(2);
        expect(agent.every((n) => typeof n.elapsed_ms === "number")).toBe(true);
        // A prompt has no time of its own.
        expect(stored.filter((n) => n.role === "user")
            .every((n) => n.elapsed_ms === undefined)).toBe(true);
    });
});

import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAgentPanel } from "./agentPanel";

// The panel reads the UI language for a fresh start; the real settings store
// touches `document` (theme class), which a node test environment lacks.
vi.mock("@/stores/settings", () => ({
    useSettingsStore: () => ({ language: "de" }),
}));

function sse(...events: (object | "done")[]): Response {
    const body = events
        .map((ev) => (ev === "done" ? "data: [DONE]\n\n" : `data: ${JSON.stringify(ev)}\n\n`))
        .join("");
    return new Response(body, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
    });
}

describe("panel connection failures", () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it("marks a stream that ends without a result as disconnected", async () => {
        vi.stubGlobal("fetch", vi.fn(async () => sse(
            { type: "phase", node: "answer", status: "delta", delta: "Teilantwort" },
        )));

        const panel = createAgentPanel();
        await panel.send("Frage", {});

        const answer = panel.messages.value[1];
        expect(answer?.role).toBe("agent");
        if (!answer || answer.role !== "agent") throw new Error("answer missing");
        expect(answer.status).toBe("error");
        expect(answer.errorKind).toBe("disconnected");
    });

    it("marks a network failure as disconnected", async () => {
        vi.stubGlobal("fetch", vi.fn(async () => {
            throw new TypeError("network failure");
        }));

        const panel = createAgentPanel();
        await panel.send("Frage", {});

        const answer = panel.messages.value[1];
        expect(answer?.role).toBe("agent");
        if (!answer || answer.role !== "agent") throw new Error("answer missing");
        expect(answer.status).toBe("error");
        expect(answer.errorKind).toBe("disconnected");
    });
});

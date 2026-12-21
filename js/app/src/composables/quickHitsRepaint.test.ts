import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { watch } from "vue";
import { createPinia, setActivePinia } from "pinia";

/**
 * The instant keyword step must repaint when its hits arrive, whatever the
 * stream did first.
 *
 * It was written through the literal it pushed — the raw object behind the
 * reactive row — so nothing that drew the row heard about the hits or about
 * the spinner stopping. That went unnoticed while the stream's first visible
 * event came seconds later (the row re-rendered for another reason on the
 * way); once the first round's row arrives at once, the step keeps spinning
 * over its hits for the whole research.
 */

let releaseSearch: () => void = () => {};

beforeEach(() => {
    // The settings store paints the theme class on <html>; there is no DOM here.
    vi.stubGlobal("document", { documentElement: { classList: { toggle: () => {} } } });
    setActivePinia(createPinia());
    const searchDone = new Promise<void>((resolve) => { releaseSearch = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
        if (String(url).startsWith("/api/search")) {
            await searchDone;
            return new Response(JSON.stringify({ hits: [
                { filename: "MPA-1.pdf", item_type: "mpa/page", item_id: 1, file_id: 1,
                  file_version: 1, locator: { page_no: 3 }, snippet: ">>Riss<< im Grundwerkstoff" },
            ] }));
        }
        if (String(url) === "/api/agent") {
            const frames = [
                { type: "session", session_id: "t1" },
                // The stream's first event beats the index to it.
                { type: "phase", node: "llm", round: 1, status: "active" },
            ];
            const encoder = new TextEncoder();
            const body = new ReadableStream({
                async start(controller) {
                    for (const f of frames) {
                        controller.enqueue(encoder.encode(`data: ${JSON.stringify(f)}\n\n`));
                    }
                    // Only now does the index answer.
                    await new Promise((r) => setTimeout(r, 5));
                    releaseSearch();
                    await new Promise((r) => setTimeout(r, 5));
                    const result = { type: "result", status: "done", answer: "A", sources: [],
                                     session_id: "t1" };
                    controller.enqueue(encoder.encode(`data: ${JSON.stringify(result)}\n\n`));
                    controller.enqueue(encoder.encode("data: [DONE]\n\n"));
                    controller.close();
                },
            });
            return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
        }
        return new Response("{}", { status: 404 });
    }));
});
afterEach(() => {
    vi.unstubAllGlobals();
});

describe("the instant keyword step", () => {
    it("tells whoever draws it that its hits arrived", async () => {
        const { useAgent } = await import("./useAgent");
        const agent = useAgent();
        const seen: boolean[] = [];
        let stop: (() => void) | null = null;
        const sending = agent.send("Risse im Grundwerkstoff");
        // Watch the row the way a component does: through the reactive
        // message, synchronously on every change it is told about.
        const msg = agent.messages.value[agent.messages.value.length - 1];
        stop = watch(
            () => (msg.role === "agent" ? msg.steps.find((s) => s.key.startsWith("quick-")) : null),
            (step) => {
                if (step && step.kind === "tool") seen.push(step.active);
            },
            { deep: true, flush: "sync" },
        );
        await sending;
        stop();
        // The row was told that it stopped spinning (and got its hits).
        expect(seen).toContain(false);
        const quick = msg.role === "agent"
            ? msg.steps.find((s) => s.key.startsWith("quick-")) : null;
        expect(quick && quick.kind === "tool" ? quick.count : null).toBe(1);
    });
});

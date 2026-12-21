import { describe, expect, it } from "vitest";
import type { AgentMessage } from "@/composables/useAgent";
import { formatElapsed, turnTiming } from "./turnTiming";

describe("a duration, as a comparison reads it", () => {
    it("counts milliseconds under a second, where a search takes a few", () => {
        expect(formatElapsed(42)).toBe("42 ms");
        expect(formatElapsed(840)).toBe("840 ms");
    });

    it("keeps a tenth under ten seconds, where it still tells columns apart", () => {
        expect(formatElapsed(1_000)).toBe("1,0 s");
        expect(formatElapsed(4_290)).toBe("4,2 s");
        expect(formatElapsed(4_290, "en-US")).toBe("4.2 s");
    });

    it("counts whole seconds, then minutes, then hours", () => {
        expect(formatElapsed(42_900)).toBe("42 s");
        expect(formatElapsed(65_000)).toBe("1 min 05 s");
        expect(formatElapsed(3_723_000)).toBe("1 h 02 min");
    });

    it("never goes below nothing", () => {
        expect(formatElapsed(-5)).toBe("0 ms");
    });
});

function answer(over: Partial<AgentMessage>): AgentMessage {
    return { role: "agent", id: "a", status: "answer", sources: [], steps: [], ...over };
}

describe("where a turn's time went", () => {
    it("adds up the model load, the reasoning and the tool calls", () => {
        const timing = turnTiming(answer({
            elapsedMs: 41_250,
            steps: [
                { key: "m", kind: "model", active: false, model: "qwen3:32b", durationS: 20 },
                { key: "t1", kind: "thinking", active: false, text: "", durationS: 5 },
                { key: "s", kind: "tool", active: false, tool: "search", args: "", durationS: 2 },
                { key: "t2", kind: "thinking", active: false, text: "", durationS: 2.5 },
                { key: "r", kind: "tool", active: false, tool: "read_page", args: "", durationS: 1.5 },
                // A course correction is a row without a call behind it.
                { key: "x", kind: "tool", active: false, tool: "steer", args: "" },
            ],
        }));
        expect(timing).toEqual({ total: 41_250, load: 20, thought: 7.5, tools: 3.5, calls: 2 });
    });

    it("has nothing to say about a turn that was never timed", () => {
        expect(turnTiming(answer({}))).toBeNull();
    });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { watchStall } from "./stall";

describe("a deadline for silence", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it("fires once when nothing arrives", () => {
        const onStall = vi.fn();
        watchStall(onStall, 10_000);
        vi.advanceTimersByTime(9_000);
        expect(onStall).not.toHaveBeenCalled();
        vi.advanceTimersByTime(4_000);
        expect(onStall).toHaveBeenCalledTimes(1);
        vi.advanceTimersByTime(60_000);
        expect(onStall).toHaveBeenCalledTimes(1);
    });

    it("never fires while progress keeps coming, however long the load", () => {
        const onStall = vi.fn();
        const watch = watchStall(onStall, 10_000);
        for (let i = 0; i < 30; i++) {
            vi.advanceTimersByTime(8_000);
            watch.progress();
        }
        expect(onStall).not.toHaveBeenCalled();
        watch.stop();
    });

    it("stays quiet once stopped", () => {
        const onStall = vi.fn();
        watchStall(onStall, 10_000).stop();
        vi.advanceTimersByTime(60_000);
        expect(onStall).not.toHaveBeenCalled();
    });
});

import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

const driver = vi.hoisted(() => ({
    stopTour: vi.fn(),
    // A tour that stays on screen until something ends it.
    runTour: vi.fn(() => new Promise<never>(() => {})),
}));

vi.mock("@/lib/tour/driver", () => ({
    isRunning: () => false,
    refreshTour: vi.fn(),
    runTour: driver.runTour,
    stopTour: driver.stopTour,
    tourGeneration: () => 0,
    waitForAnchor: vi.fn(async () => {}),
}));

import { useToursStore } from "./tours";

describe("a research that starts under an open tour", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        driver.stopTour.mockClear();
    });

    it("ends the tour and counts it as seen", () => {
        const tours = useToursStore();
        void tours.start("agent");
        expect(tours.active).toBe("agent");

        tours.setBusy("agent", true);

        expect(driver.stopTour).toHaveBeenCalledTimes(1);
        expect(tours.hasSeen("agent")).toBe(true);
    });

    it("leaves a tour alone that was asked for while the research already ran", () => {
        const tours = useToursStore();
        tours.setBusy("agent", true);
        void tours.start("agent-answer");

        tours.setBusy("swarm", true);

        expect(driver.stopTour).not.toHaveBeenCalled();
        expect(tours.active).toBe("agent-answer");
    });
});

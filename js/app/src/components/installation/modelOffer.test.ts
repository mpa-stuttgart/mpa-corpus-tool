import { describe, expect, it } from "vitest";
import { candidates, isOffered, offerAll, toggle, type OfferPage } from "./modelOffer";

/**
 * The installation chooses which models the pickers offer (2026-12-16). A
 * slot without a list offers everything that qualifies; the first switch
 * makes it a list, and a model new to the store then waits to be chosen.
 */

const page = (offer: OfferPage["offer"]): OfferPage => ({
    offer,
    source: "live",
    catalog: {
        chat: [{ name: "qwen-chat", size_gb: 16 }, { name: "glm-ocr", size_gb: 2 }],
        vision: [{ name: "glm-ocr", size_gb: 2 }],
        embedding: [],
    },
});

describe("model offer", () => {
    it("offers everything in a slot without a list", () => {
        expect(isOffered({}, "chat", "anything")).toBe(true);
        expect(isOffered({ chat: [] }, "chat", "qwen-chat")).toBe(false);
    });

    it("turns the first switch into a list of what is offered now", () => {
        const next = toggle({}, "chat", "glm-ocr", ["qwen-chat", "glm-ocr"]);
        expect(next).toEqual({ chat: ["qwen-chat"] });
        expect(toggle(next, "chat", "glm-ocr", [])).toEqual({ chat: ["qwen-chat", "glm-ocr"] });
    });

    it("gives the list up again on offer all", () => {
        expect(offerAll({ chat: ["qwen-chat"], vision: [] }, "chat")).toEqual({ vision: [] });
    });

    it("keeps a chosen name the catalogue lacks right now", () => {
        const rows = candidates(page({ chat: ["qwen-chat", "asleep-model"] }), "chat");
        expect(rows.map((r) => [r.name, r.missing])).toEqual([
            ["qwen-chat", false], ["glm-ocr", false], ["asleep-model", true],
        ]);
    });
});

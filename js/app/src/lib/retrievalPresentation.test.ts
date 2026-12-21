import { describe, expect, it } from "vitest";
import { describeRetrievalChannel, humanizeChannelPart } from "./retrievalPresentation";

describe("retrieval channel presentation", () => {
    it("understands the item-vector ids emitted by the current search", () => {
        expect(describeRetrievalChannel("items:mpa/page")).toMatchObject({
            kind: "semantic",
            itemType: "mpa/page",
        });
        expect(describeRetrievalChannel("items:mpa/evidence")).toMatchObject({
            kind: "semantic",
            itemType: "mpa/evidence",
        });
        expect(describeRetrievalChannel("items:image/picture")).toMatchObject({
            kind: "semantic",
            itemType: "image/picture",
        });
        expect(describeRetrievalChannel("items-visual:mpa/page")).toMatchObject({
            kind: "visual",
            itemType: "mpa/page",
        });
    });

    it("keeps old stored turns readable", () => {
        expect(describeRetrievalChannel("bm25").kind).toBe("keyword");
        expect(describeRetrievalChannel("dense")).toMatchObject({
            kind: "semantic",
            itemType: "mpa/page",
        });
    });

    it("never exposes a transport address as the fallback label", () => {
        expect(humanizeChannelPart("items:vendor/fact_sheet")).toBe("Fact sheet");
        expect(describeRetrievalChannel("vendor:custom_score").fallback)
            .toBe("Custom score");
    });
});

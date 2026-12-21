import { describe, expect, it } from "vitest";
import {
    effectiveOrder,
    knownOrder,
    offeredOrders,
    RELEVANCE,
    type SortOrder,
} from "@/lib/order";

/**
 * The sort menu of the sources list. It was a five-key constant here, two of
 * whose entries were the MPA's own facts under names of their own (`date` =
 * `year`, `type` = `doc_type`). The list comes from the data set now
 * (`/api/filters`), so these are the rules that stay in the client.
 */
const ORDERS: SortOrder[] = [
    { key: "name", name: {} },
    { key: "length", name: {} },
    { key: "field:test_date", name: { de: "Prüfdatum", "en-US": "Test date" } },
];

describe("offeredOrders", () => {
    it("offers the score only while a keyword query is present", () => {
        expect(offeredOrders(ORDERS, true).map((o) => o.key)).toEqual([
            RELEVANCE,
            "name",
            "length",
            "field:test_date",
        ]);
        expect(offeredOrders(ORDERS, false).map((o) => o.key)).toEqual([
            "name",
            "length",
            "field:test_date",
        ]);
    });

    it("offers nothing but the score before the data set has answered", () => {
        // The picker mounts before `/api/filters` returns. An empty menu is
        // the honest state — it was five entries, two of which the server
        // would have refused on a corpus that declares no year.
        expect(offeredOrders([], false)).toEqual([]);
    });
});

describe("effectiveOrder", () => {
    it("falls back to the data set's default when there is no score", () => {
        expect(effectiveOrder(RELEVANCE, false, "field:test_date")).toBe(
            "field:test_date",
        );
        expect(effectiveOrder(RELEVANCE, true, "field:test_date")).toBe(RELEVANCE);
    });

    it("leaves a chosen order alone", () => {
        expect(effectiveOrder("field:mpa_no", false, "name")).toBe("field:mpa_no");
    });
});

describe("knownOrder", () => {
    it("rejects an order this data set cannot answer", () => {
        // A saved link outlives the graph it was made under. The server falls
        // back; the picker has to show something, and a key it cannot label
        // would be a blank row above a correctly sorted list.
        expect(knownOrder("field:revision", ORDERS, false)).toBe(false);
        expect(knownOrder("field:test_date", ORDERS, false)).toBe(true);
    });

    it("knows the score only while searching", () => {
        expect(knownOrder(RELEVANCE, ORDERS, true)).toBe(true);
        expect(knownOrder(RELEVANCE, ORDERS, false)).toBe(false);
    });
});

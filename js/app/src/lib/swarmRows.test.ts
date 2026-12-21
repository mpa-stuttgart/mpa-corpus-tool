import { describe, expect, it } from "vitest";
import type { SubagentEntry, SwarmFind } from "@/composables/useAgent";
import { swarmResultRows } from "./swarmRows";

/**
 * What a swarm found, as the rows of its delegate step (2026-09-28:
 * "wenn ich '5 Treffer' aufklappe, sehe ich gar nicht die Treffer"): every
 * find, clickable as a search's rows are — what a chat stored before its
 * workers were stored with it (2026-10-15) still reopens with.
 */

const page = (id: number, over: Partial<SwarmFind> = {}): SwarmFind => ({
    key: `1:mpa/page:${id}`, file: "752329.pdf", place: `S. ${id}`, matches: ["Zugversuch"],
    file_id: 1, file_version: 1, item_type: "mpa/page", item_id: id, locator: { page_no: id },
    ...over,
});

const worker = (index: number, over: Partial<SubagentEntry> = {}): SubagentEntry => ({
    index, task: `Teilfrage ${index + 1}`, status: "done", ...over,
});

describe("what a swarm found, as its step's rows", () => {
    it("lists every find once, numbered as the answer cites it, the unmerged after", () => {
        const rows = swarmResultRows(
            [worker(0, { finds: [page(4), page(7)] }),
             worker(1, { finds: [page(7), page(9)], cites: [page(9)] })],
            { "1:mpa/page:7": 1, "1:mpa/page:4": 2 },
        );
        expect(rows.map((r) => [r.no, r.place])).toEqual([
            [1, "S. 7"], [2, "S. 4"], [undefined, "S. 9"],
        ]);
    });

    it("keeps the address and the terms, so a row opens where the find points", () => {
        const [row] = swarmResultRows([worker(0, { finds: [page(4)] })], { "1:mpa/page:4": 3 });
        expect(row).toEqual({
            key: "1:mpa/page:4", no: 3, file: "752329.pdf", place: "S. 4", matches: ["Zugversuch"],
            file_id: 1, file_version: 1, item_type: "mpa/page", item_id: 4,
            locator: { page_no: 4 },
        });
    });

    it("brings the passage a worker's call matched", () => {
        const rows = swarmResultRows([worker(0, {
            finds: [page(4)],
            log: [{ key: "w0-1", kind: "tool", active: false, tool: "search", args: "",
                    count: 1, results: [{ key: page(4).key, file: "752329.pdf",
                                          snippet: "Rm = 510 MPa nach DIN EN ISO 6892-1" }] }],
        })]);
        expect(rows[0].snippet).toBe("Rm = 510 MPa nach DIN EN ISO 6892-1");
    });

    it("shows a picture with its crop", () => {
        const fig = page(12, {
            key: "1:pdf/figure:77", item_type: "pdf/figure", item_id: 77,
            figure: { figure_id: 77, image_key: "k77", kind: "figure", caption: "Bruchbild",
                      item_type: "pdf/figure", bbox: [1, 2, 3, 4] },
        });
        const [figRow] = swarmResultRows([worker(0, { finds: [fig] })]);
        expect(figRow).toMatchObject({ figure_id: 77, item_type: "pdf/figure", image_key: "k77",
                                       kind: "figure", caption: "Bruchbild", bbox: [1, 2, 3, 4] });
    });

    it("is empty for a swarm that found nothing", () => {
        expect(swarmResultRows([worker(0), worker(1, { status: "error" })])).toEqual([]);
    });
});

import { describe, expect, it } from "vitest";
import type { SubagentEntry, SwarmNote } from "@/composables/useAgent";
import * as board from "./swarmBoard";

/**
 * The swarm's board, as rules (2026-09-26): whom a note travels to — which is
 * what "read by all" is counted against. The person reads the board and has
 * nothing to write or hand over on it (2026-11-29).
 */

const note = (over: Partial<SwarmNote>): SwarmNote => ({
    id: "n", from: 0, to: null, text: "x", finds: [], readBy: [], at: 0,
    kind: "finding", basis: null, ...over,
});
const worker = (index: number, over: Partial<SubagentEntry> = {}): SubagentEntry =>
    ({ index, task: `T${index}`, status: "active", ...over }) as SubagentEntry;

describe("whom a note travels to", () => {
    it("is the one it names, else every worker but the writer", () => {
        const workers = [worker(0), worker(1), worker(2)];
        expect(board.noteRecipients(note({ from: 0, to: 2 }), workers)).toEqual([2]);
        expect(board.noteRecipients(note({ from: 0, to: null }), workers)).toEqual([1, 2]);
        expect(board.noteRecipients(note({ from: 1, to: null }), workers)).toEqual([0, 2]);
    });
});

describe("a board the person only reads", () => {
    it("has no door to write, to hand a find over or to drag one onto a worker", () => {
        const names = Object.keys(board);
        for (const gone of ["boardOpen", "canReceive", "DRAG_FIND", "writeDraggedFind",
                            "readDraggedFind", "carriesFind", "BOARD_NOTE_CHARS"]) {
            expect(names).not.toContain(gone);
        }
    });
});

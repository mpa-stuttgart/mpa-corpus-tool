import {
    swarmAddress,
    type SubagentEntry,
    type SwarmFind,
    type SwarmInfo,
    type SwarmNote,
    type ToolStep,
    type WorkerStep,
} from "@/composables/useAgent";
import type { AgentSource, Source } from "@/stores/sources";
import type { ToolStepNote } from "@/lib/toolNote";

/**
 * A worker as the chat draws an agent (2026-10-15, "A worker looks like the
 * agent"), as plain functions: the state word of its row in the list,
 * the numbers its finds carry, its steps with those numbers on their hits,
 * its answer with the citation pills of an answer, and the swarm's finds as
 * the sources list of an answer. Pure: the components draw what these
 * return, and the tests read them.
 */

/** A worker's state as its row says it: the stream's word, and two the page
 *  adds — a stop on its way (the turn ended the swarm), a place in the pool
 *  it waits for. */
export type RowState = SubagentEntry["status"] | "stopping" | "queued";

export function rowState(w: SubagentEntry): RowState {
    if (w.status !== "active") return w.status;
    if (w.stopRequested) return "stopping";
    // Announced, but the engine runs fewer workers at once than the wave has.
    if (w.queued) return "queued";
    return "active";
}

/**
 * The number every find of the swarm carries on this page: the one the merge
 * gave it (`SwarmInfo.numbers`, the `[Quelle N]` of the answer) — and, for a
 * find the merge has not numbered (the swarm still runs, or the find never
 * reached it), the next free one, in the order the workers found them. One
 * numbering per moment, so a hit row, a citation pill in a worker's answer
 * and the sources list agree on what [4] is.
 */
export function swarmNumbering(
    workers: readonly SubagentEntry[],
    merged: Readonly<Record<string, number>> | undefined,
): Map<string, number> {
    const out = new Map<string, number>();
    let top = 0;
    for (const [key, no] of Object.entries(merged ?? {})) {
        if (typeof no !== "number") continue;
        out.set(key, no);
        top = Math.max(top, no);
    }
    const take = (key: string | undefined) => {
        if (!key || out.has(key)) return;
        out.set(key, ++top);
    };
    for (const w of [...workers].sort((a, b) => a.index - b.index)) {
        for (const find of w.finds ?? []) take(find.key);
        for (const step of w.log ?? []) {
            if (step.kind !== "tool") continue;
            for (const row of (step as ToolStep).results ?? []) take(row.key);
        }
        for (const find of w.cites ?? []) take(find.key);
    }
    return out;
}

/** A worker's steps as the chat draws them, every hit carrying the number of
 *  the swarm's numbering. The log itself is not touched: the numbers move
 *  with the merge, the steps do not. */
export function numberedSteps(
    log: readonly WorkerStep[] | undefined, numbers: ReadonlyMap<string, number>,
): WorkerStep[] {
    return (log ?? []).map((step) => {
        if (step.kind !== "tool") return step;
        const tool = step as ToolStep;
        if (!tool.results?.length) return tool;
        return {
            ...tool,
            results: tool.results.map((row) => {
                const no = row.key ? numbers.get(row.key) : undefined;
                return no === undefined ? row : { ...row, no };
            }),
        };
    });
}

/** The translator a note is worded with (vue-i18n's `t`, plural third). */
type Words = (key: string, named?: Record<string, unknown>, plural?: number) => string;

/**
 * What a worker's call brought, as the note of its tool row (2026-10-15; the
 * lanes said it before the worker looked like the agent): after the count
 * "2 neu" or "nichts Neues" where every hit was known already, without a
 * count the new finds it registered; in amber "wie Schritt 12" where it
 * repeats a call it made before; and what it read, to unfold, where it
 * brought no rows. Nothing where the stream told nothing of it.
 */
export function workerToolNote(step: ToolStep, t: Words): ToolStepNote | undefined {
    const b = step.brought;
    if (!b || step.active) return undefined;
    const note: ToolStepNote = {};
    const count = step.count;
    if (count === undefined) {
        if (b.fresh) {
            note.text = t("agent.swarm.call.newFinds", { count: b.fresh }, b.fresh);
        }
    } else if (count > 0 && b.fresh !== undefined) {
        note.text = b.fresh
            ? t("agent.swarm.call.fresh", { count: b.fresh })
            : t("agent.swarm.call.nothingNew");
    }
    if (b.repeatOf !== undefined) {
        note.warn = t("agent.swarm.call.repeat", { step: b.repeatOf });
        note.warnHint = t("agent.swarm.call.repeatHint", { step: b.repeatOf });
    }
    if (b.text && !step.results?.length) note.body = b.text;
    return Object.keys(note).length ? note : undefined;
}

/** One find as a citation of an answer: what the citation pill opens through
 *  the viewer's one door, and what the sources list lists. */
export function findSource(find: SwarmFind, no: number): Source {
    return {
        no,
        file: find.file,
        ...(find.place ? { place: find.place } : {}),
        ...(find.matches?.length ? { matches: [...find.matches] } : {}),
        ...(find.file_id != null ? { file_id: find.file_id } : {}),
        ...(find.file_version != null ? { file_version: find.file_version } : {}),
        ...(swarmAddress(find) ?? {}),
        ...(find.facts ? { facts: find.facts } : {}),
        ...(find.figure?.figure_id != null
            ? { figure: { figure_id: find.figure.figure_id,
                          item_type: find.figure.item_type,
                          caption: find.figure.caption ?? null,
                          kind: find.figure.kind === "table" ? "table" as const
                              : "figure" as const } }
            : {}),
    };
}

const MARKS = /(?:⟦\d+⟧)+/g;
const MARK = /⟦(\d+)⟧/g;

/**
 * A finished worker's answer as an answer of the chat reads (2026-10-15): its
 * `⟦i⟧` markers (`subagents.answer_for_page`) become `[Quelle n]` in the
 * swarm's numbering, so the answer renderer draws the citation pills the
 * chat's answers carry; and the finds they name, as the sources the pills
 * open. A marker without its find is dropped with its bracket.
 */
export function workerAnswer(
    w: SubagentEntry, numbers: ReadonlyMap<string, number>,
): { text: string; sources: Source[] } {
    const cites = w.cites ?? [];
    const sources = new Map<number, Source>();
    const text = (w.answer ?? "")
        .replace(MARKS, (run) => {
            const nos: number[] = [];
            for (const match of run.matchAll(MARK)) {
                const find = cites[Number(match[1]) - 1];
                const no = find ? numbers.get(find.key) : undefined;
                if (!find || no === undefined || nos.includes(no)) continue;
                nos.push(no);
                if (!sources.has(no)) sources.set(no, findSource(find, no));
            }
            return nos.length ? ` [${nos.map((n) => `Quelle ${n}`).join(", ")}]` : "";
        })
        .replace(/[ \t]+([.,;:])/g, "$1")
        .replace(/[ \t]{2,}/g, " ");
    return { text, sources: [...sources.values()] };
}

/**
 * Everything the swarm found, as the sources of an answer (2026-10-15: the
 * column's "Quellen" is the chat's source list, one document with its places
 * under it): each find once, by its number — what the workers registered,
 * what their answers cite, what they handed round on the board.
 */
export function swarmSources(
    workers: readonly SubagentEntry[],
    numbers: ReadonlyMap<string, number>,
    notes: readonly SwarmNote[] = [],
): AgentSource[] {
    const out = new Map<number, AgentSource>();
    const take = (find: SwarmFind | undefined) => {
        if (!find?.key || !find.file) return;
        const no = numbers.get(find.key);
        if (no === undefined || out.has(no)) return;
        const s = findSource(find, no);
        out.set(no, {
            no,
            file: s.file,
            place: s.place,
            title: s.title ?? undefined,
            facts: s.facts ?? undefined,
            matches: s.matches,
            file_id: s.file_id,
            file_version: s.file_version,
            item_type: s.item_type,
            item_id: s.item_id,
            locator: s.locator,
        });
    };
    for (const w of workers) {
        for (const find of w.finds ?? []) take(find);
        for (const find of w.cites ?? []) take(find);
    }
    for (const note of notes) for (const find of note.finds) take(find);
    return [...out.values()].sort((a, b) => a.no - b.no);
}

/** The swarm head's numbers: workers, and the finds so far — what the merge
 *  kept once it is done. */
export function swarmCounts(
    swarm: SwarmInfo | null | undefined, workers: readonly SubagentEntry[],
): { workers: number; sources: number } {
    const sources = swarm?.status === "done" && swarm.sources !== undefined
        ? swarm.sources
        : workers.reduce((sum, w) => sum + (w.sources ?? 0), 0);
    return { workers: Math.max(swarm?.workers ?? 0, workers.length), sources };
}

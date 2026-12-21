import type {
    AgentMessage,
    ChatMessage,
    CompactStep,
    LedgerStep,
    StandStep,
    Step,
    SubagentEntry,
    SwarmInfo,
    SwarmNote,
    ToolBrought,
    ToolResult,
    ToolStep,
    UserMessage,
    Verdict,
    VerifyStep,
    WorkerStep,
} from "./agentTimeline";
import type {
    OutgoingNode,
    StoredNode,
    StoredStep,
    StoredSwarm,
    StoredWorker,
} from "@/stores/chatHistory";
import type { Source } from "@/stores/sources";
import { asNoteKind } from "@/lib/agentStream";
import { swarmResultRows } from "@/lib/swarmRows";

/** A chat as it is stored and read back: the display timeline of a turn as
 *  stored steps, and the conversation as a tree of nodes. */

/** Rebuild the display step tree of a stored agent turn (tool actions + thinking
 *  with durations). The steps are inert — no spinners — since the turn is done.
 *  Exported for the comparison history, whose columns store the same timeline. */
export function rebuildSteps(stored: StoredStep[] | null): Step[] {
    if (!stored) return [];
    // A stored row of a kind this page does not draw is a fact nobody can
    // show: left out, never drawn as a nameless tool.
    return stored.filter((s) => STORED_KINDS.has(s.kind))
        .map((s, i) => rebuildStep(s, `hist-${s.kind}-${i}`));
}

/** A worker call's stored `brought`, as the step holds it — or nothing. */
function broughtOf(raw: unknown): { brought: ToolBrought } | null {
    if (!raw || typeof raw !== "object") return null;
    const b = raw as { fresh?: unknown; repeat_of?: unknown; text?: unknown };
    const out: ToolBrought = {
        ...(typeof b.fresh === "number" ? { fresh: b.fresh } : {}),
        ...(typeof b.repeat_of === "number" ? { repeatOf: b.repeat_of } : {}),
        ...(typeof b.text === "string" && b.text ? { text: b.text } : {}),
    };
    return Object.keys(out).length ? { brought: out } : null;
}

function rebuildStep(s: StoredStep, key: string): Step {
    if (s.kind === "thinking") {
        return { key, kind: "thinking", active: false, text: s.text ?? "",
                 durationS: s.seconds, ...(s.said ? { said: s.said } : {}) };
    }
    if (s.kind === "model") {
        return { key, kind: "model", active: false, model: s.model ?? "",
                 durationS: s.seconds };
    }
    if (s.kind === "compact") {
        return { key, kind: "compact", active: false,
                 mode: s.mode === "stand" ? "stand" : "stub", count: s.count ?? 0,
                 throughRound: s.through_round, model: s.model, ms: s.ms,
                 beforeTokens: s.before_tokens, afterTokens: s.after_tokens,
                 text: s.text };
    }
    if (s.kind === "verify") {
        // The verdicts come back with the chat (2026-10-13): the marks
        // on the citations are what a reader checks an old answer by.
        const verdicts = (Array.isArray(s.verdicts) ? s.verdicts : [])
            .filter((v): v is Verdict => !!v && typeof v.no === "number");
        return { key, kind: "verify", active: false,
                 claims: s.claims ?? verdicts.length, model: s.model, verdicts,
                 supported: s.supported, partial: s.partial, unsupported: s.unsupported,
                 unchecked: s.unchecked, repair: s.repair === true,
                 ...(Array.isArray(s.edits) && s.edits.length ? { edits: s.edits } : {}) };
    }
    if (s.kind === "stand") {
        const what = s.what === "stalled" || s.what === "ceiling" ? s.what : "stand";
        return { key, kind: "stand", active: false, what,
                 ...(typeof s.step === "number" ? { step: s.step } : {}),
                 ...(s.text ? { text: s.text } : {}),
                 ...(typeof s.sources === "number" ? { sources: s.sources } : {}),
                 ...(typeof s.dry === "number" ? { dry: s.dry } : {}) };
    }
    if (s.kind === "ledger") {
        return { key, kind: "ledger", active: false,
                 round: s.round, progress: s.progress ?? null, loop: s.loop ?? null,
                 missing: s.missing, next: s.next, newSources: s.new_sources,
                 calls: s.calls, model: s.model, dry: s.dry ?? 0,
                 stalled: s.stalled === true, forced: s.forced === true };
    }
    // A step reopens with the rows it was stored with, clickable as they
    // were live (2026-09-28).
    const rows = Array.isArray(s.results) ? s.results : undefined;
    const rawArgs = s.raw_args && typeof s.raw_args === "object" ? s.raw_args : undefined;
    const swarm = s.swarm && Array.isArray(s.swarm.rows) ? rebuildSwarm(s.swarm, key) : null;
    return { key, kind: "tool", active: false,
             tool: s.tool, args: s.args ?? "", count: s.count, durationS: s.seconds,
             ...(rawArgs ? { rawArgs } : {}),
             ...(rows?.length ? { results: rows } : {}),
             ...(broughtOf(s.brought) ?? {}),
             ...(swarm ? { swarm: swarm.head, subagents: swarm.workers } : {}) };
}

/** A stored swarm as the page draws it (2026-10-15): its head, settled, and
 *  its workers with their steps, finds and answers — read, not steered. */
function rebuildSwarm(stored: StoredSwarm, key: string): { head: SwarmInfo;
                                                          workers: SubagentEntry[] } {
    const settledAs = (status: SwarmInfo["status"] | undefined): SwarmInfo["status"] =>
        status === "done" ? "done" : "interrupted";
    const workers = stored.rows
        .filter((w) => !!w && typeof w.index === "number")
        .map((w): SubagentEntry => ({
            index: w.index,
            task: w.task ?? "",
            status: w.status === "active" ? "interrupted" : w.status,
            round: stored.round,
            steps: w.steps,
            sources: w.sources,
            error: w.error,
            exhausted: w.exhausted || undefined,
            finds: Array.isArray(w.finds) ? w.finds : undefined,
            answer: w.answer,
            cites: Array.isArray(w.cites) ? w.cites : undefined,
            answerClipped: w.answer_clipped || undefined,
            log: (w.log ?? []).filter((x) => STORED_KINDS.has(x.kind))
                .map((x, i) => rebuildStep(x, `${key}-w${w.index}-${i}`) as WorkerStep),
        }));
    const head: SwarmInfo = {
        round: stored.round ?? 0,
        status: settledAs(stored.status),
        workers: stored.workers ?? workers.length,
        workerModel: stored.worker_model,
        sources: stored.sources,
        numbers: stored.numbers,
        notes: storedNotes(stored.notes),
        startedAt: 0,
    };
    return { head, workers };
}

/** A stored board as the page reads it: the workers' notes. A chat stored
 *  before 2026-11-29 may hold notes the person wrote (`from` null, kind
 *  `hint`); the board is the workers' now, and those are left out. */
function storedNotes(raw: unknown): SwarmNote[] | undefined {
    if (!Array.isArray(raw)) return undefined;
    const notes = raw
        .filter((n): n is SwarmNote => !!n && typeof n === "object"
            && typeof (n as SwarmNote).from === "number")
        .map((n) => ({ ...n, kind: asNoteKind(n.kind, "finding"),
                       readBy: Array.isArray(n.readBy) ? n.readBy : [],
                       finds: Array.isArray(n.finds) ? n.finds : [] }));
    return notes.length ? notes : undefined;
}

/** The stored step kinds this page draws. A kind it no longer draws (the
 *  swarm's questions, `ask`, until 2026-11-29) is left out. */
const STORED_KINDS: ReadonlySet<string> = new Set(
    ["thinking", "model", "tool", "compact", "verify", "ledger", "stand"]);


/** The rows a tool step is stored with: what it returned — for a `delegate`
 *  step that ran as a swarm, what its workers found, numbered as the answer
 *  cites it. */
function storedRows(s: ToolStep): ToolResult[] {
    if (s.tool === "delegate" && s.subagents?.length) {
        return swarmResultRows(s.subagents, s.swarm?.numbers ?? {});
    }
    return s.results ?? [];
}

/** The swarm of a `delegate` step as the chat stores it (2026-10-15): its
 *  head and every worker with its steps (stored as the chat's own), finds and
 *  answer — what a reopened chat needs to show the swarm as it ran. */
function storedSwarm(s: ToolStep): StoredSwarm | null {
    const workers = s.subagents ?? [];
    if (!workers.length) return null;
    const head = s.swarm;
    return {
        ...(head ? { round: head.round, status: head.status, workers: head.workers } : {}),
        ...(head?.workerModel ? { worker_model: head.workerModel } : {}),
        ...(head?.sources !== undefined ? { sources: head.sources } : {}),
        ...(head?.numbers ? { numbers: { ...head.numbers } } : {}),
        ...(head?.notes?.length ? { notes: head.notes.map((n) => ({ ...n })) } : {}),
        rows: workers.map((w): StoredWorker => ({
            index: w.index, task: w.task, status: w.status,
            ...(w.steps !== undefined ? { steps: w.steps } : {}),
            ...(w.sources !== undefined ? { sources: w.sources } : {}),
            ...(w.error ? { error: w.error } : {}),
            ...(w.exhausted ? { exhausted: true } : {}),
            ...(w.log?.length ? { log: w.log.map(storeStep) } : {}),
            ...(w.finds?.length ? { finds: w.finds } : {}),
            ...(w.answer ? { answer: w.answer } : {}),
            ...(w.cites?.length ? { cites: w.cites } : {}),
            ...(w.answerClipped ? { answer_clipped: true } : {}),
        })),
    };
}

/** A compaction row as the chat stores it. */
function storeCompact(s: CompactStep): StoredStep {
    // The Stand's text is kept: a reopened chat still shows what the
    // model remembered of the rounds it no longer saw.
    return { kind: "compact", mode: s.mode, count: s.count,
             ...(s.throughRound !== undefined ? { through_round: s.throughRound } : {}),
             ...(s.model ? { model: s.model } : {}),
             ...(s.ms !== undefined ? { ms: s.ms } : {}),
             ...(s.beforeTokens !== undefined ? { before_tokens: s.beforeTokens } : {}),
             ...(s.afterTokens !== undefined ? { after_tokens: s.afterTokens } : {}),
             ...(s.text ? { text: s.text } : {}) };
}

/** A verify row as the chat stores it. */
function storeVerify(s: VerifyStep): StoredStep {
    return { kind: "verify", claims: s.claims, verdicts: s.verdicts,
             ...(s.model ? { model: s.model } : {}),
             ...(s.supported !== undefined ? { supported: s.supported } : {}),
             ...(s.partial !== undefined ? { partial: s.partial } : {}),
             ...(s.unsupported !== undefined ? { unsupported: s.unsupported } : {}),
             ...(s.unchecked !== undefined ? { unchecked: s.unchecked } : {}),
             ...(s.repair ? { repair: true } : {}),
             ...(s.edits?.length ? { edits: s.edits } : {}) };
}

/** A ledger row as the chat stores it. */
function storeLedger(s: LedgerStep): StoredStep {
    return { kind: "ledger", progress: s.progress, loop: s.loop, dry: s.dry,
             stalled: s.stalled, forced: s.forced,
             ...(s.round !== undefined ? { round: s.round } : {}),
             ...(s.missing ? { missing: s.missing } : {}),
             ...(s.next ? { next: s.next } : {}),
             ...(s.newSources !== undefined ? { new_sources: s.newSources } : {}),
             ...(s.calls !== undefined ? { calls: s.calls } : {}),
             ...(s.model ? { model: s.model } : {}) };
}

/** A worker's stand row as the chat stores it. */
function storeStand(s: StandStep): StoredStep {
    return { kind: "stand", what: s.what,
             ...(s.step !== undefined ? { step: s.step } : {}),
             ...(s.text ? { text: s.text } : {}),
             ...(s.sources !== undefined ? { sources: s.sources } : {}),
             ...(s.dry !== undefined ? { dry: s.dry } : {}) };
}

/** A tool row as the chat stores it, with its rows and its swarm. */
function storeTool(tool: ToolStep): StoredStep {
    // Its rows travel with it (2026-09-28), always under their key: an
    // empty list is "nothing to open", a missing one a step that was
    // stored before and is kept saying so. A swarm keeps its workers.
    const swarm = tool.tool === "delegate" ? storedSwarm(tool) : null;
    return { kind: "tool", tool: tool.tool, args: tool.args, count: tool.count,
             seconds: tool.durationS,
             ...(tool.rawArgs ? { raw_args: tool.rawArgs } : {}),
             results: storedRows(tool),
             ...(tool.brought ? { brought: {
                 ...(tool.brought.fresh !== undefined ? { fresh: tool.brought.fresh } : {}),
                 ...(tool.brought.repeatOf !== undefined ? { repeat_of: tool.brought.repeatOf } : {}),
                 ...(tool.brought.text ? { text: tool.brought.text } : {}),
             } } : {}),
             ...(swarm ? { swarm } : {}) };
}

/** One step of the display timeline as the chat stores it — the lead's, and
 *  since 2026-10-15 a worker's in the same shape. */
function storeStep(s: Step): StoredStep {
    if (s.kind === "thinking") {
        return { kind: "thinking", text: s.text, seconds: s.durationS,
                 ...(s.said ? { said: s.said } : {}) };
    }
    if (s.kind === "model") return { kind: "model", model: s.model, seconds: s.durationS };
    if (s.kind === "compact") return storeCompact(s);
    if (s.kind === "verify") return storeVerify(s);
    if (s.kind === "ledger") return storeLedger(s);
    if (s.kind === "stand") return storeStand(s);
    return storeTool(s as ToolStep);
}

/** The agent-turn payload (answer text + replay spec + compact display timeline)
 *  for a stored node, or null when the turn has no content yet. Exported for the
 *  comparison history — a column stores the same payload, so it serializes a turn
 *  through this one function rather than a second, drifting copy. */
export function agentPayload(m: AgentMessage): { content: string; sources: Source[];
    tools: { tool: string; args: Record<string, unknown> }[]; steps: StoredStep[] } | null {
    const content = m.answer ?? m.question ?? "";
    if (!content) return null;
    // The turn's tool calls as a replay spec (structured args). What they
    // returned travels with the display timeline below (`results`,
    // 2026-09-28): a resumed chat reads its answers and sources, a reopened
    // one shows every hit a step counted.
    const tools = m.steps
        .filter((s): s is ToolStep => s.kind === "tool" && !!(s as ToolStep).rawArgs)
        .map((s) => ({ tool: s.tool, args: s.rawArgs as Record<string, unknown> }));
    // Compact display timeline (tool rows + thinking with durations) so a
    // reopened chat shows the actions and how long the agent reasoned.
    return { content, sources: m.sources ?? [], tools, steps: m.steps.map(storeStep) };
}

// --- Node-tree (de)serialization ------------------------------------------
//
// The live conversation is a flat `messages` array; a branched user turn carries
// its versions in `branches` and shows one (`active`) inline. Persistence is a
// tree of nodes with parent pointers: `collectNodes` flattens the live model to
// nodes (parent-before-child, the active branch of each version point emitted
// LAST so the backend's "append → becomes active" rule sets the right pointer);
// `buildFromNodes` rebuilds the live model from the stored nodes on reload.

/** Flatten a conversation slice to persistable nodes with parent pointers. */
export function collectNodes(msgs: ChatMessage[], parentId: string | null, out: OutgoingNode[]) {
    let prevId = parentId;
    for (let i = 0; i < msgs.length; i++) {
        const m = msgs[i];
        if (m.role === "agent") {
            const p = agentPayload(m);
            out.push({ id: m.id, parent_id: prevId, role: "agent",
                       content: p?.content ?? "", sources: p?.sources,
                       tools: p?.tools, steps: p?.steps });
            prevId = m.id;
            continue;
        }
        if (!m.branches || m.branches.length <= 1) {
            out.push({ id: m.id, parent_id: prevId, role: "user", content: m.text,
                       references: m.references });
            prevId = m.id;
            continue;
        }
        // Version point: siblings share `prevId` as parent. Emit inactive ones
        // first and the active one last, so on a batch insert (a fork) the
        // backend leaves the active branch as the parent's active child.
        const active = m.active ?? 0;
        const order = m.branches
            .map((_, idx) => idx)
            .filter((idx) => idx !== active)
            .concat(active);
        for (const idx of order) {
            const b = m.branches[idx];
            out.push({ id: b.id, parent_id: prevId, role: "user", content: b.text,
                       references: b.references });
            collectNodes(idx === active ? msgs.slice(i + 1) : b.tail, b.id, out);
        }
        return; // the active branch's downstream was consumed by the recursion
    }
}

/** Rebuild a settled (inert) agent message from a stored node. */
function agentFromNode(n: StoredNode): AgentMessage {
    return {
        role: "agent",
        id: n.id,
        steps: rebuildSteps(n.steps),
        status: "answer",
        answer: n.content,
        sources: n.sources ?? [],
    };
}

/**
 * Rebuild the flat live conversation from the stored node set. Starting at the
 * active root, follow each node's `active_child_id`; a user node whose parent has
 * several user children becomes a branched turn (its siblings are the versions,
 * the inactive ones' tails rebuilt recursively). Guards against a broken pointer
 * chain (visited set) so a bad record can never loop forever.
 */
export function buildFromNodes(nodes: StoredNode[], activeRootId: string | null): ChatMessage[] {
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const childrenOf = new Map<string, StoredNode[]>();
    for (const n of nodes) {
        const key = n.parent_id ?? "";
        (childrenOf.get(key) ?? childrenOf.set(key, []).get(key)!).push(n);
    }
    const build = (startId: string | null): ChatMessage[] => {
        const out: ChatMessage[] = [];
        const seen = new Set<string>();
        let cur = startId;
        while (cur && byId.has(cur) && !seen.has(cur)) {
            seen.add(cur);
            const node = byId.get(cur)!;
            if (node.role === "agent") {
                out.push(agentFromNode(node));
            } else {
                out.push(userFromNode(node));
            }
            cur = node.active_child_id;
        }
        return out;
    };
    const userFromNode = (node: StoredNode): UserMessage => {
        const um: UserMessage = { role: "user", id: node.id, text: node.content,
            references: node.references ?? undefined };
        const siblings = (childrenOf.get(node.parent_id ?? "") ?? []).filter(
            (s) => s.role === "user",
        );
        if (siblings.length > 1) {
            um.branches = siblings.map((s) => ({
                id: s.id,
                text: s.content,
                references: s.references ?? undefined,
                // Active version's downstream stays inline (empty tail, filled on
                // switch-away); inactive versions carry their remembered tail.
                tail: s.id === node.id ? [] : build(s.active_child_id),
            }));
            um.active = um.branches.findIndex((b) => b.id === node.id);
        }
        return um;
    };
    return build(activeRootId);
}

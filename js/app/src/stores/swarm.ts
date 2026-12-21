import { defineStore } from "pinia";
import { computed, ref, shallowRef, toRaw, type Ref, type ShallowRef } from "vue";
import {
    swarmAddress,
    type AgentMessage,
    type SubagentEntry,
    type SwarmFind,
    type SwarmInfo,
    type SwarmNote,
    type ToolStep,
} from "@/composables/useAgent";
import { swarmRunning, type PhaseEvent } from "@/lib/agentStream";
import { swarmNumbering, swarmSources } from "@/lib/swarmWorker";
import type { CitedSource } from "@/lib/evidence";
import type { AgentSource } from "./sources";
import { useViewerStore } from "./viewer";
import { useWorkbenchStore } from "./workbench";

/** What the column shows under its worker list (2026-10-15): the work of
 *  the selected worker, the swarm's sources, or its board. */
export type SwarmTab = "work" | "sources" | "board";

/**
 * What the column draws, derived from the message it shows, the step it was
 * pinned to and the worker picked.
 */
function useSwarmView(
    message: ShallowRef<AgentMessage | null>,
    pinned: ShallowRef<ToolStep | null>,
    selected: Ref<number | null>,
) {
    /** The delegate step whose swarm the column draws: the one it was opened
     *  on, else the newest one of the message with a head or rows. */
    const step = computed<ToolStep | null>(() => {
        const msg = message.value;
        if (!msg) return null;
        const pin = pinned.value;
        if (pin && msg.steps.some((s) => toRaw(s) === toRaw(pin))) {
            return msg.steps.find((s) => toRaw(s) === toRaw(pin)) as ToolStep;
        }
        for (let i = msg.steps.length - 1; i >= 0; i--) {
            const s = msg.steps[i];
            if (s.kind !== "tool") continue;
            const tool = s as ToolStep;
            if (tool.swarm || tool.subagents?.length) return tool;
        }
        return null;
    });
    const swarm = computed<SwarmInfo | null>(() => step.value?.swarm ?? null);
    const workers = computed<SubagentEntry[]>(() => step.value?.subagents ?? []);
    const running = computed(() => !!swarm.value && swarmRunning(swarm.value));
    const runningWorkers = computed(
        () => workers.value.filter((w) => w.status === "active").length);
    /** The turn of the shown swarm still streams. */
    const live = computed(() => message.value?.status === "streaming");

    /** The worker the column shows: the one picked — else the first still at
     *  work, else the first. The column always shows a worker, as the chat
     *  always shows its turn. */
    const shownWorker = computed<SubagentEntry | null>(() => {
        const list = workers.value;
        if (selected.value !== null) {
            const picked = list.find((w) => w.index === selected.value);
            if (picked) return picked;
        }
        return list.find((w) => w.status === "active")
            ?? list[0] ?? null;
    });

    /** Every find's number on this page (lib/swarmWorker): the merge's,
     *  else the next free one. */
    const numbers = computed(() => swarmNumbering(workers.value, swarm.value?.numbers));
    /** The swarm's finds as an answer's sources: one document, its places. */
    const sources = computed<AgentSource[]>(() =>
        swarmSources(workers.value, numbers.value, swarm.value?.notes ?? []));
    const findCount = computed(() => sources.value.length);

    /** The board: every note the workers wrote, in the order written. */
    const notes = computed<SwarmNote[]>(() => swarm.value?.notes ?? []);

    return {
        step, swarm, workers, running, runningWorkers, live, shownWorker,
        numbers, sources, findCount, notes,
    };
}

export const useSwarmStore = defineStore("swarm", () => {
    const message = shallowRef<AgentMessage | null>(null);
    /** The delegate step the column was opened on, where it is not simply
     *  the newest swarm of the message (an older wave). */
    const pinned = shallowRef<ToolStep | null>(null);
    /** The thread the shown swarm runs on (the stream's `session` event).
     *  None for a reopened chat. */
    const threadId = ref<string | null>(null);
    const selected = ref<number | null>(null);
    const tab = ref<SwarmTab>("work");
    /** The wave the column was last opened for. */
    let openedRound: number | undefined;
    /** The key of the find opened last — the ring where a find has no
     *  address the viewer could report back. */
    const lastOpened = ref<string | null>(null);

    const view = useSwarmView(message, pinned, selected);
    const { step } = view;

    /** Is this the step the column shows? Compared raw: the chat and the
     *  store hold the same message, but each may hold it through a proxy. */
    function shows(candidate: ToolStep | null | undefined): boolean {
        return !!candidate && !!step.value && toRaw(candidate) === toRaw(step.value);
    }

    function begin(msg: AgentMessage, thread: string | null = null) {
        message.value = msg;
        pinned.value = null;
        threadId.value = thread;
        selected.value = null;
        tab.value = "work";
        lastOpened.value = null;
    }

    /** The conversation went away (new chat, another chat loaded). */
    function reset() {
        message.value = null;
        pinned.value = null;
        threadId.value = null;
        selected.value = null;
        tab.value = "work";
        openedRound = undefined;
        lastOpened.value = null;
    }

    /**
     * One event of the chat's stream, after the reducer took it, with the
     * thread the stream runs on. A swarm that starts on another message
     * than the shown one takes the column (the next research replaces the
     * last); every other event of another message is not this column's.
     * Every start opens the column — the first of a message and the next
     * wave on the same one, where the person had closed it between.
     */
    function observe(msg: AgentMessage, ev: PhaseEvent, thread: string | null = null) {
        if (ev.node !== "swarm" && ev.node !== "subagent") return;
        const starts = ev.node === "swarm"
            && (ev.status === "active" || ev.status === "waiting");
        const same = !!message.value && toRaw(message.value) === toRaw(msg);
        if (!same) {
            if (!starts) return;
            begin(msg);
        } else if (starts && ev.round !== openedRound) {
            // The next wave of the same message: the column shows it.
            pinned.value = null;
            selected.value = null;
        }
        // Once per wave: a column the person shut during this wave stays
        // shut until the next one.
        if (starts && (!same || ev.round !== openedRound)) {
            openedRound = ev.round;
            openColumn();
        }
        if (thread) threadId.value = thread;
    }

    function select(index: number | null) {
        selected.value = index;
        if (index !== null && tab.value !== "work") tab.value = "work";
    }

    /** A worker picked where the column is not — its row in the chat: the
     *  column opens on it. */
    function focusWorker(index: number) {
        selected.value = index;
        tab.value = "work";
        openColumn();
    }

    /**
     * A worker picked in a swarm of the chat (2026-10-15): the column shows
     * that swarm — the live one, an older wave, the swarm of a reopened chat
     * — on that worker (or, without one, as it opens). A swarm the column
     * does not show yet is taken up with the thread its owner names: the
     * running turn's, or none for a finished one.
     */
    function show(msg: AgentMessage, host: ToolStep, index: number | null = null,
                  thread: string | null = null) {
        const same = !!message.value && toRaw(message.value) === toRaw(msg);
        if (!same) begin(msg, thread);
        pinned.value = host;
        if (index !== null) focusWorker(index);
        else openColumn();
    }

    /** A source of the swarm opened from the column: through the viewer's one
     *  door, and the column stays beside the document where space is tight —
     *  the CHAT yields (`keepBeside`). */
    function openCited(source: CitedSource, claim?: string): boolean {
        const went = useViewerStore().openCited(source, claim);
        if (went) useWorkbenchStore().keepBeside("swarm");
        return went;
    }

    /** A find chip of the board opened: the same door. */
    function openFind(find: SwarmFind) {
        const opened = openCited({
            file: find.file,
            file_id: find.file_id ?? undefined,
            ...(swarmAddress(find) ?? {}),
            matches: find.matches,
        });
        if (opened) lastOpened.value = find.key;
    }

    /** Is this find the one the document column shows? By address where it
     *  has one; else the one opened last, while its report is open. */
    function isShowing(find: SwarmFind): boolean {
        const viewer = useViewerStore();
        const address = swarmAddress(find);
        if (address) return viewer.showingItem(address);
        return lastOpened.value === find.key && viewer.target?.file === find.file;
    }

    function openColumn() {
        useWorkbenchStore().openColumn("swarm");
    }

    return {
        message, threadId, selected, tab, lastOpened, ...view,
        shows, begin, reset, observe, select, focusWorker, show,
        openCited, openFind, isShowing, openColumn,
    };
});

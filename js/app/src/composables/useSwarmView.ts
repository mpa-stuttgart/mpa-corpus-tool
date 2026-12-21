import { computed, type Ref } from "vue";
import type { SubagentEntry, SwarmInfo, ToolStep } from "@/composables/useAgent";
import { swarmRunning } from "@/lib/agentStream";
import { swarmCounts } from "@/lib/swarmWorker";

/**
 * What a surface that draws a swarm's head has to know about it, computed
 * once for both surfaces: the swarm column and the inline swarm of a
 * comparison. The numbers of the head and the narrator's word on the whole
 * swarm. Nothing to steer (2026-11-29): the lead agent manages its workers,
 * the person watches them.
 */
export function useSwarmView(step: Ref<ToolStep | null | undefined>) {
    const swarm = computed<SwarmInfo | null>(() => step.value?.swarm ?? null);
    const workers = computed<SubagentEntry[]>(() => step.value?.subagents ?? []);

    const counts = computed(() => swarmCounts(swarm.value, workers.value));

    /** The narrator's word on the whole swarm, with its model. Once the
     *  swarm has ended it is the last thing said while it ran — labelled so,
     *  and quieter. */
    const overview = computed(() => swarm.value?.narration ?? null);
    const overviewEnded = computed(() => !!swarm.value && !swarmRunning(swarm.value));
    const overviewMeta = computed(() => overview.value?.model ?? swarm.value?.narrator ?? "");

    /** The swarm's board (2026-09-26), for the head's count. */
    const notes = computed(() => swarm.value?.notes ?? []);

    return { swarm, workers, counts, notes, overview, overviewEnded, overviewMeta };
}

export type SwarmView = ReturnType<typeof useSwarmView>;

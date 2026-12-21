<script setup lang="ts">
import { computed, ref, toRef } from "vue";
import AgentSwarmHead from "@/components/agent/AgentSwarmHead.vue";
import type { SubagentEntry, ToolStep } from "@/composables/useAgent";
import { useSwarmView } from "@/composables/useSwarmView";
import { swarmNumbering } from "@/lib/swarmWorker";
import SwarmWorkerList from "./SwarmWorkerList.vue";
import SwarmWorkerView from "./SwarmWorkerView.vue";

/**
 * A swarm where no column shows it — a comparison column (2026-10-15): the same head, the same worker list and the same worker view
 * the swarm column draws, under the delegate row that started it. A click
 * on a worker shows its work right here.
 */
const props = defineProps<{ step: ToolStep }>();

const view = useSwarmView(toRef(props, "step"));

const picked = ref<number | null>(null);
const workers = computed<SubagentEntry[]>(() => props.step.subagents ?? []);
const shown = computed<SubagentEntry | null>(() =>
    workers.value.find((w) => w.index === picked.value)
    ?? workers.value.find((w) => w.status === "active")
    ?? workers.value[0] ?? null);
const numbers = computed(() => swarmNumbering(workers.value, props.step.swarm?.numbers));
</script>

<template>
    <div class="overflow-hidden rounded-[10px] border border-border" data-swarm-inline>
        <AgentSwarmHead :view="view" />
        <div class="border-t border-border px-1 py-1">
            <SwarmWorkerList
                :workers="workers"
                :selected="shown?.index ?? null"
                @select="picked = $event"
            />
        </div>
        <SwarmWorkerView
            v-if="shown"
            class="max-h-[32rem] border-t border-border"
            :w="shown"
            :numbers="numbers"
        />
    </div>
</template>

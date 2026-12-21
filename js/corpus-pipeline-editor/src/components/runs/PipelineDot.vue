<script setup lang="ts">
import { computed } from "vue";
import { useRunsStatusStore } from "../../stores/runsStatus";

/**
 * The state of one pipeline, as a dot — the same two colours the rail uses, in
 * the picker that lists the graphs.
 *
 * "Something is running" is half an answer on an instance with more than one
 * graph, and the other half was reachable nowhere except by opening each in
 * turn. Deliberately not shown on the picker's closed trigger: that line names
 * the pipeline being LOOKED at, and a dot there would be read as its state
 * rather than as the instance's.
 */
const props = defineProps<{ pipelineId: number }>();
const status = useRunsStatusStore();
const state = computed(() => status.pipelineState(props.pipelineId));
</script>

<template>
    <span
        v-if="state"
        class="relative flex size-2 shrink-0"
        :aria-hidden="true"
    >
        <span
            v-if="state === 'computing'"
            class="absolute hidden h-full w-full rounded-full bg-accent-blue opacity-75 motion-safe:inline-flex motion-safe:animate-ping"
        />
        <span
            class="relative inline-flex size-2 rounded-full"
            :class="state === 'computing' ? 'bg-accent-blue' : 'bg-accent-amber'"
        />
    </span>
</template>

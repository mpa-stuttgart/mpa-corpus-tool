<script setup lang="ts">
import { scopeQuery } from "../../lib/scope";
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { ChevronDown, UserCheck } from "@lucide/vue";
import { Popover, PopoverContent, PopoverTrigger } from "../../ui/popover";
import { useRunsStatusStore } from "../../stores/runsStatus";
import { useNodeLabel } from "../../lib/useNodeLabel";

/**
 * The waiting review queues, as ONE badge in the header of both pages of the
 * pair.
 *
 * A `human.review` step is the one step the worker never runs, so nothing on
 * the canvas ever moves for it: no packet crosses its edge, no slot is held,
 * the pulse that says "the machine is working" is honestly absent. Which left
 * a queue of items waiting for a person with no signal anywhere — not on the
 * page it belongs to, and least of all on a page somebody actually has open.
 *
 * One badge and not one per queue. A header is a row of fixed things, and a
 * control that grows a chip per review step pushes the rest of it sideways on
 * a graph nobody drew with that in mind. The count on the badge is the whole
 * backlog; WHICH queues make it up is a question, and a question belongs in a
 * menu rather than in the header's width.
 *
 * The menu is skipped when it would have one row: asking somebody to choose
 * between one thing is a click that carries no decision. Either way the queue
 * itself opens (`?review=1`) — the picker already answered which one, and
 * landing on the step panel with the button still to find is one click too
 * many.
 *
 * Amber, because blue on this canvas means the machine is moving, and this is
 * exactly what it is not.
 */
const { t, locale } = useI18n();
const router = useRouter();
const status = useRunsStatusStore();
const { kindLabel } = useNodeLabel();

const open = ref(false);
const backlog = computed(() => status.reviews);

/** Same as its sibling dialog: the package formats numbers itself rather than
 *  through vue-i18n, which would need a numberFormats entry per locale. */
function n(value: number): string {
    return value.toLocaleString(locale.value);
}

/** The step's own name if it has one, the kind's otherwise. */
function stepLabel(row: { node_id: string; label: string | null }): string {
    return row.label || row.node_id || kindLabel("human.review");
}

function go(row: { pipeline_id: number; run_id: number; node_id: string }): void {
    open.value = false;
    void router.push({
        name: "runs",
        // The queue belongs to a VERSION, so the address names it — beside the
        // pipeline, in the path.
        params: { pipeline: String(row.pipeline_id), run: String(row.run_id) },
        query: { ...scopeQuery(), step: row.node_id, review: "1" },
    });
}

/** One queue needs no menu. */
function onTrigger(event: Event): void {
    if (backlog.value.length !== 1) return;
    event.preventDefault();
    go(backlog.value[0]);
}
</script>

<template>
    <!-- Absent, not empty: a badge reading "0 offen" on every page for a step
         type most instances never draw is noise, and it trains the eye to skip
         exactly the spot the real number appears in. -->
    <Popover v-if="backlog.length" v-model:open="open">
        <PopoverTrigger
            data-tour="runs.reviews"
            class="flex items-center gap-1.5 rounded-[6px] bg-accent-amber/10 px-2 py-0.5
                   text-xs font-medium text-accent-amber-ink transition hover:bg-accent-amber/20
                   focus-visible:ring-2 focus-visible:ring-accent-amber focus-visible:outline-none"
            @click="onTrigger"
        >
            <UserCheck class="size-3.5 shrink-0" aria-hidden="true" />
            {{ t("runs.review.backlog", { n: n(status.reviewsPending) }) }}
            <ChevronDown v-if="backlog.length > 1" class="size-3 shrink-0 opacity-70" />
        </PopoverTrigger>
        <PopoverContent align="start" class="w-72">
            <p class="px-2 py-1.5 text-xs text-muted-foreground">
                {{ t("runs.review.backlogPick") }}
            </p>
            <button
                v-for="row in backlog"
                :key="`${row.pipeline_id}:${row.node_id}`"
                type="button"
                class="flex w-full items-center gap-2 rounded-[4px] px-2 py-1.5 text-left text-xs
                       transition hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
                @click="go(row)"
            >
                <UserCheck class="size-3.5 shrink-0 text-accent-amber-ink" aria-hidden="true" />
                <span class="min-w-0 flex-1">
                    <span class="block truncate font-medium">{{ stepLabel(row) }}</span>
                    <span class="block truncate text-muted-foreground">
                        {{ row.pipeline_name }}
                    </span>
                </span>
                <span class="shrink-0 font-semibold tabular-nums text-accent-amber-ink">
                    {{ t("runs.review.openCount", { n: n(row.pending) }) }}
                </span>
            </button>
        </PopoverContent>
    </Popover>
</template>

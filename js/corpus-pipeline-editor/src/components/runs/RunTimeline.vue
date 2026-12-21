<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { CircleQuestionMark } from "@lucide/vue";
import { slotLanes, zoomSteps, type RunSlot, type RunsPipeline } from "../../lib/runs";
import { useRunsStore } from "../../stores/runs";
import { useNodeLabel } from "../../lib/useNodeLabel";
import { Button } from "../../ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "../../ui/popover";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "../../ui/tooltip";
import RunLegend from "./RunLegend.vue";

/**
 * The slot strip: who had the machine, when, and for how long.
 *
 * The scheduler hands its planner slots around (`MPA_SCHEDULER_WORKERS`, one
 * by default), a slice at a time, and re-ranks after every slice; with more
 * than one slot, steps on different resources run side by side. On the graph
 * that shows as cards lighting up and going dark again; here it shows as what
 * it is: lanes of bars, in the order the graph runs its steps — the last hour by default,
 * the whole served history on demand. Long bars
 * are slow model steps, a rash of short ones is a cheap step being drained, and
 * a lane that stops while others continue is the step that ran out of work.
 *
 * Clicking a bar or a lane opens that step — the strip is a way INTO the graph,
 * not a picture beside it.
 *
 * The legend for the whole moving picture hangs off this header, because this
 * strip is where the slot IS — the packets crossing the canvas above are one
 * slice of it, seen from the side.
 */
const props = defineProps<{ pipeline: RunsPipeline; windowS: number; selected: string | null }>();
const emit = defineEmits<{ (e: "select", nodeId: string): void }>();

const { t, locale } = useI18n();
const { stepTitle } = useNodeLabel();
const store = useRunsStore();

/** At most this many lanes until asked for the rest; what is folded away is
 *  named as a count and that count is the button that unfolds it — a strip
 *  that hides half the machine is worse than a longer one, and the folded lane
 *  is often the one doing the work (it runs last in the graph). */
const MAX_LANES = 7;
const allLanes = ref(false);

/** Lane names by display rule, not by the worker's internal naming: the slot
 *  payload says "embed_figures", the strip must say what the card says —
 *  `stepTitle`, unique in the graph (`lib/stepTitles`). */
const titles = computed(() => new Map(props.pipeline.nodes.map((n) => [n.node_id, stepTitle(n)])));

/** The strip's own zoom: how much of the served window is on screen. The
 *  server remembers twelve hours (`SLOT_WINDOW_S`) and answers a zoom with
 *  that stretch merged at the strip's resolution, so a zoom is one small
 *  request (`refresh`).
 *  The steps themselves are in `lib/runs` with the rule for which of them to
 *  offer — a claim about the data, not about this template. */
const zoomS = ref<number | "all">(3600);

/** The run's history at the zoom on screen, as the server merged it into
 *  about a pixel per column (`/api/pipelines/runs/{id}/slots`). Not in the
 *  poll: twelve hours at a thousand slices an hour were five thousand bars
 *  sent every five seconds and drawn as as many components (2026-12-18). The
 *  live slices still come with the poll, so the right edge moves with it. */
const history = shallowRef<{ runId: number; at: number; spanS: number;
                             slots: RunSlot[] } | null>(null);
/** Columns the window is merged into: about a pixel each of a wide strip. */
const BUCKETS = 800;
/** Asked again this often even when no slice is seen finishing. */
const REFRESH_MS = 30_000;
let asking = 0;

async function refresh(): Promise<void> {
    const runId = props.pipeline.run_id;
    if (runId == null) {
        history.value = null;
        return;
    }
    const ticket = ++asking;
    const windowS = zoomS.value === "all"
        ? props.windowS : Math.min(zoomS.value, props.windowS);
    const body = await store.fetchSlots(runId, windowS, BUCKETS);
    if (ticket !== asking || !body) return;
    history.value = { runId, at: Date.now(), spanS: body.span_s, slots: body.slots };
}

/** Seconds since the history was read: its ages were the server's then. */
function sinceRead(): number {
    return history.value ? (Date.now() - history.value.at) / 1000 : 0;
}

watch([() => props.pipeline.run_id, zoomS], () => void refresh(), { immediate: true });
// A slice that was in flight and no longer is has become history.
watch(
    () => (props.pipeline.slices ?? []).map((s) => s.seq),
    (now, before) => {
        if (before?.some((seq) => !now.includes(seq))) void refresh();
    },
);
let timer: ReturnType<typeof setInterval> | null = null;
onMounted(() => {
    timer = setInterval(() => {
        if (!document.hidden) void refresh();
    }, REFRESH_MS);
});
onUnmounted(() => {
    if (timer) clearInterval(timer);
});

/** Oldest moment any served bar touches — how far "all" can actually reach. */
const spanS = computed(() => {
    let s = history.value ? history.value.spanS + sinceRead() : 0;
    for (const slice of props.pipeline.slices ?? []) s = Math.max(s, slice.started_ago_s);
    return s;
});

const zooms = computed(() => zoomSteps(spanS.value, props.windowS));

/** "All" earns its button only once there IS more than the hour. It is not the
 *  same as the widest step: the steps are round, this one ends where the bars
 *  do. */
const showAll = computed(() => spanS.value > 3600);
/** A zoom the strip no longer offers — the run switched to one with a shorter
 *  history — would leave every button unlit above a mostly empty strip. Fall
 *  back to the widest one that is offered. */
watch([zooms, showAll], ([steps, all]) => {
    const z = zoomS.value;
    if (z === "all") {
        if (!all) zoomS.value = 3600;
    } else if (!steps.includes(z)) {
        zoomS.value = steps[steps.length - 1] ?? 3600;
    }
});
const effWindow = computed(() => zoomS.value === "all"
    ? Math.max(3600, Math.ceil((spanS.value + 60) / 1800) * 1800)
    : Math.min(zoomS.value, props.windowS));

const shownSlots = computed(() => {
    const h = history.value;
    if (!h || h.runId !== props.pipeline.run_id) return [];
    // Recomputed with every poll (the slices are read below), so the bars
    // age between two reads of the history.
    const shift = sinceRead();
    return h.slots
        .map((s) => ({ ...s, started_ago_s: s.started_ago_s + shift }))
        .filter((s) => s.started_ago_s - s.dur_s < effWindow.value);
});

const all = computed(() =>
    slotLanes(
        shownSlots.value,
        props.pipeline.slices ?? [],
        effWindow.value,
        props.pipeline.nodes.map((n) => n.node_id),
    ).map((lane) => ({ ...lane, label: titles.value.get(lane.nodeId) ?? lane.label })),
);
const lanes = computed(() => allLanes.value ? all.value : all.value.slice(0, MAX_LANES));
const hidden = computed(() => Math.max(0, all.value.length - MAX_LANES));

/** Ticks at a round step, at most ~6 of them, oldest left, "now" on the right
 *  edge. From an hour upward the labels speak in hours, not "-300 min". */
const ticks = computed(() => {
    const minutes = Math.round(effWindow.value / 60);
    const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 180, 360];
    const step = STEPS.find((s) => minutes / s <= 6) ?? 720;
    const out: { left: number; label: string }[] = [];
    for (let m = Math.floor(minutes / step) * step; m > 0; m -= step) {
        out.push({
            left: ((minutes - m) / minutes) * 100,
            label: step >= 60
                ? t("runs.timeline.agoH", { n: m / 60 })
                : t("runs.timeline.ago", { n: m }),
        });
    }
    out.push({ left: 100, label: t("runs.timeline.now") });
    return out;
});

/** The bar the one tooltip stands on, and what it says: its own label. */
const hovered = shallowRef<{ el: HTMLElement; text: string } | null>(null);

function pointAt(event: Event): void {
    const el = (event.target as HTMLElement | null)?.closest<HTMLElement>("[data-bar]");
    hovered.value = el ? { el, text: el.getAttribute("aria-label") ?? "" } : null;
}

function barTitle(lane: { label: string }, bar: {
    items: number; done: number; durS: number; agoS: number; running: boolean;
    slices: number;
}): string {
    const secs = Math.max(1, Math.round(bar.durS));
    const dur = secs >= 90 ? t("runs.timeline.durMin", { v: Math.round(secs / 60) })
                           : t("runs.timeline.durSec", { v: secs });
    const items = t("runs.timeline.items", {
        done: bar.done.toLocaleString(locale.value),
        items: bar.items.toLocaleString(locale.value),
    });
    const when = bar.running
        ? t("runs.timeline.running")
        : bar.agoS >= 5400
          ? t("runs.timeline.startedAgoH",
              { n: (Math.round(bar.agoS / 360) / 10).toLocaleString(locale.value) })
          : t("runs.timeline.startedAgo", { n: Math.max(1, Math.round(bar.agoS / 60)) });
    const rate = bar.done > 0 && bar.durS >= 5
        ? ", " + t("runs.timeline.rate",
                   { v: Math.round((bar.done / bar.durS) * 60).toLocaleString(locale.value) })
        : "";
    const slices = bar.slices > 1
        ? ", " + t("runs.timeline.slices", { n: bar.slices.toLocaleString(locale.value) }, bar.slices)
        : "";
    return `${lane.label} — ${dur}, ${items}${slices}${rate}, ${when}`;
}
</script>

<template>
    <section class="shrink-0 border-t bg-background">
        <header class="flex items-baseline gap-2 px-4 pt-2">
            <h2 class="text-xs font-medium">{{ t("runs.timeline.title") }}</h2>
            <span class="text-[11px] text-muted-foreground">{{ t("runs.timeline.hint") }}</span>
            <span class="ml-auto flex items-center gap-2">
                <button
                    v-if="hidden"
                    type="button"
                    class="text-[11px] text-muted-foreground hover:text-foreground"
                    :aria-expanded="allLanes"
                    @click="allLanes = !allLanes"
                >
                    {{ allLanes ? t("runs.timeline.fewer") : t("runs.timeline.more", { n: hidden }, hidden) }}
                </button>
                <!-- What the moving picture means. It stood under the strip as
                     a paragraph, permanently: eleven lines of prose about the
                     scheduler, on every visit, taking room from the thing they
                     describe. A person needs them once. -->
                <!-- Zoom: the same history, asked again at that reach. -->
                <span class="flex items-center gap-0.5 rounded-full border p-0.5">
                    <button
                        v-for="z in zooms"
                        :key="z"
                        type="button"
                        class="min-w-6 rounded-full px-1.5 py-px text-center text-[10px] tabular-nums"
                        :class="zoomS === z
                            ? 'bg-accent text-foreground'
                            : 'text-muted-foreground hover:text-foreground'"
                        @click="zoomS = z"
                    >
                        {{ z >= 3600 ? `${z / 3600} h` : `${z / 60} min` }}
                    </button>
                    <!-- The whole served history, only offered once it exceeds
                         the hour — before that the button would change nothing. -->
                    <button
                        v-if="showAll"
                        type="button"
                        class="rounded-full px-1.5 py-px text-[10px]"
                        :class="zoomS === 'all'
                            ? 'bg-accent text-foreground'
                            : 'text-muted-foreground hover:text-foreground'"
                        @click="zoomS = 'all'"
                    >
                        {{ t("runs.timeline.all") }}
                    </button>
                </span>
                <!-- A popover, not a hover tooltip: the ? at the page head
                     opens on click, so this one answering only to hover read
                     as broken. Click is also the one gesture that works on
                     touch. -->
                <Popover>
                    <PopoverTrigger as-child>
                        <Button
                            size="icon-sm"
                            variant="ghost"
                            data-tour="runs.legend"
                            class="-my-1 size-6"
                            :aria-label="t('runs.legendLabel')"
                        >
                            <CircleQuestionMark class="size-3.5" />
                        </Button>
                    </PopoverTrigger>
                    <!-- Drawn, not described: every statement in here is about
                         something visible two centimetres away, so each stands
                         beside a specimen of it. See RunLegend. -->
                    <PopoverContent
                        side="bottom"
                        align="end"
                        class="max-h-[70vh] w-[26rem] max-w-[calc(100vw-2rem)]
                               overflow-y-auto text-left text-[11px] leading-relaxed"
                    >
                        <RunLegend />
                    </PopoverContent>
                </Popover>
            </span>
        </header>

        <p v-if="!lanes.length" class="px-4 py-2 text-[11px] text-muted-foreground">
            {{ t("runs.timeline.empty") }}
        </p>

        <!-- ONE tooltip for every bar, on whichever bar the pointer or the
             focus is on: a tooltip component per bar was thousands of them,
             rebuilt with every poll. The trigger is a stand-in; the content
             sits on the bar (`reference`). -->
        <div
            v-else
            class="px-4 py-1.5"
            @pointerover="pointAt"
            @pointerleave="hovered = null"
            @focusin="pointAt"
            @focusout="hovered = null"
        >
            <Tooltip
                :open="hovered !== null"
                disable-hoverable-content
                @update:open="(open: boolean) => { if (!open) hovered = null }"
            >
                <TooltipTrigger as-child>
                    <span class="sr-only" aria-hidden="true" />
                </TooltipTrigger>
                <TooltipContent
                    v-if="hovered"
                    :reference="hovered.el"
                    class="max-w-xs break-words"
                >
                    {{ hovered.text }}
                </TooltipContent>
            </Tooltip>
            <div v-for="lane in lanes" :key="lane.nodeId" class="flex items-center gap-2">
                <TooltipHint :text="lane.label" align="start">
                    <button
                        class="w-40 shrink-0 truncate py-px text-left text-[11px]"
                        :class="lane.nodeId === selected ? 'text-accent-blue' : 'text-muted-foreground hover:text-foreground'"
                        @click="emit('select', lane.nodeId)"
                    >
                        {{ lane.label }}
                    </button>
                </TooltipHint>
                <div class="relative h-3.5 min-w-0 flex-1 rounded-[3px] bg-muted/60">
                    <button
                        v-for="(bar, i) in lane.bars"
                        :key="i"
                        data-bar
                        class="absolute inset-y-0 rounded-[2px]"
                        :class="bar.running
                            ? 'bg-accent-blue'
                            : bar.error
                              ? 'bg-destructive/70'
                              : 'bg-primary/60 hover:bg-primary'"
                        :style="{ left: bar.left + '%', width: bar.width + '%' }"
                        :aria-label="barTitle(lane, bar)"
                        @click="emit('select', lane.nodeId)"
                    />
                </div>
            </div>

            <!-- Axis, once for all lanes. -->
            <div class="relative mt-1 ml-[10.5rem] h-3 min-w-0">
                <span
                    v-for="tick in ticks"
                    :key="tick.left"
                    class="absolute text-[10px] tabular-nums text-muted-foreground"
                    :class="tick.left === 0
                        ? ''
                        : tick.left === 100
                          ? '-translate-x-full'
                          : '-translate-x-1/2'"
                    :style="{ left: tick.left + '%' }"
                >
                    {{ tick.label }}
                </span>
            </div>
        </div>
    </section>
</template>

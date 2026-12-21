<script setup lang="ts">
import { computed, inject, onMounted, ref } from "vue";
import { useResizeObserver } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import {
    BookOpen,
    ChevronRight,
    CircleQuestionMark,
    CornerDownRight,
    FileSearch,
    Image as ImageIcon,
    Info,
    ListFilter,
    LoaderCircle,
    NotebookPen,
    Search,
    Users,
    Wrench,
} from "@lucide/vue";
import type { Component } from "vue";
import AgentStepRow from "./AgentStepRow.vue";
import StepDuration from "./StepDuration.vue";
import SwarmInline from "@/components/swarm/SwarmInline.vue";
import SwarmWorkerList from "@/components/swarm/SwarmWorkerList.vue";
import { useFilters } from "@/composables/useFilters";
import type { AgentMessage, ToolResult, ToolStep } from "@/composables/useAgent";
import { OPENS_BESIDE } from "@/lib/opensBeside";
import { SWARM_CONTROL } from "@/lib/swarmControl";
import { useWorkbenchStore } from "@/stores/workbench";
import { pictureUrl } from "@/lib/citations";
import { setDocDragData } from "@/lib/dragDoc";
import { snippetSegments } from "@/lib/snippet";
import { useViewerStore } from "@/stores/viewer";
import { usePluginsStore } from "@/stores/plugins";
import { TooltipHint } from "@/components/ui/tooltip";
import { describeRetrievalChannel, humanizeChannelPart } from "@/lib/retrievalPresentation";
import { argLine, fieldName, toolArgParts, type ArgPart } from "@/lib/toolArgs";
import type { ToolStepNote } from "@/lib/toolNote";

/**
 * A tool call in the step tree, GitHub-Copilot style: an icon (spinning while
 * the tool runs), a friendly label and a compact, localized rendering of its
 * arguments. The title row also carries the outcome (hits / subagent progress)
 * and the duration, so expanding is only ever needed for the detail: the pages
 * found (each a clickable row that opens the PDF) or the per-subagent status.
 *
 * A `delegate` step that ran as a swarm unfolds to its workers, one row each
 * (2026-10-15, "A worker looks like the agent"): where the chat has a
 * swarm column, a click on a row opens the column on that worker; where it
 * has none (a comparison), the worker's work opens right under
 * the list.
 */
const props = defineProps<{
    step: ToolStep;
    first?: boolean;
    last?: boolean;
    /** The turn is still running. The instant keyword step reads it (its hits
     *  arrive seconds in, and without a word beside them they read as THE
     *  answer — six rows and apparent silence), and so does a swarm, whose
     *  controls exist only while the turn does. */
    researching?: boolean;
    /** The chat turn this step belongs to: a swarm's column is opened on it. */
    message?: AgentMessage | null;
    /** What the host adds to the title row (`lib/toolNote`): words after the
     *  count, a warning in amber, words to unfold. A swarm worker's row says
     *  with it what a call brought; the step itself stays the chat's. */
    note?: ToolStepNote;
}>();

const { t, te, locale } = useI18n();

/** Label and help text for one search path. Internal ids contain a transport
 *  address (`items:mpa/page`); the interface names the kind of search and the
 *  kind of passage instead of exposing that address. */
function channelName(id: string): string {
    const channel = describeRetrievalChannel(id);
    if (channel.kind === "keyword") return t("agent.retrieval.channel.bm25");
    if (channel.kind === "semantic") {
        return t("agent.retrieval.channel.semantic", {
            type: itemTypeName(channel.itemType, channel.fallback),
        });
    }
    if (channel.kind === "visual") {
        return t("agent.retrieval.channel.visual", {
            type: itemTypeName(channel.itemType, channel.fallback),
        });
    }
    return channel.fallback;
}
/** The question's embedding is not a search path of its own: it is what the
 *  meaning searches search WITH. It used to stand as a pill beside them and
 *  read as a fourth path; now its model is told where it matters, in the hint
 *  of every path that used it. */
function channelHint(id: string): string {
    const kind = describeRetrievalChannel(id).kind;
    const own = te(`agent.retrieval.hint.${kind}`)
        ? t(`agent.retrieval.hint.${kind}`) : "";
    const embed = props.step.retrieval?.embed_model;
    if (kind !== "semantic" || !embed) return own;
    return `${own} ${t("agent.retrieval.hint.embedding", { model: embed })}`;
}
function itemTypeName(id: string | undefined, fallback: string): string {
    if (!id) return fallback;
    const token = id.split("/").filter(Boolean).at(-1) ?? id;
    const key = `agent.retrieval.itemType.${token}`;
    return te(key) ? t(key) : humanizeChannelPart(id);
}

/** The final-selection line says what the funnel DID, rather than drawing another
 *  progress-looking bar: candidates entered, cited finds left. */
const rerankText = computed(() => {
    const r = props.step.retrieval?.rerank;
    if (!r) return "";
    if (r.error) return t("agent.retrieval.rerankFailed");
    if (r.candidates !== undefined && r.kept !== undefined) {
        return t("agent.retrieval.rerankSelection", {
            candidates: r.candidates,
            kept: r.kept,
        });
    }
    return t("agent.retrieval.rerankDone");
});

/** A loud fallback: the search silently degrading to keyword-only is exactly
 *  the kind of thing the channel row exists to make visible. */
const retrievalFallback = computed(() => {
    const mode = props.step.retrieval?.mode;
    return mode && te(`agent.retrieval.fallback.${mode}`)
        ? t(`agent.retrieval.fallback.${mode}`) : "";
});
const plugins = usePluginsStore();
// The instant keyword step starts EXPANDED: it exists so the user sees hits
// the moment the index answers, and a collapsed list showed only "6 hits" —
// results nobody saw are results that never arrived. Every other tool step
// keeps its collapsed default; the agent's own steps are the process, not
// the first thing to read.
// A `delegate` step opens expanded too while its turn runs: its rows are the
// workers, and a swarm is watched and steered while it runs — folded away it
// can be neither. Reopened from the history it starts folded like every
// other step (2026-10-15: with its workers, which a click opens).
const open = ref(props.step.tool === "quick_search"
    || (props.step.tool === "delegate" && !!props.researching));
const viewer = useViewerStore();

const TOOL_ICONS: Record<string, Component> = {
    search: Search,
    search_document: FileSearch,
    filter_reports: ListFilter,
    find_figures: ImageIcon,
    read_page: BookOpen,
    document_info: Info,
    delegate: Users,
    memory_write: NotebookPen,
    memory_read: NotebookPen,
    ask_user: CircleQuestionMark,
    steer: CornerDownRight,
};
const icon = computed(() => TOOL_ICONS[props.step.tool] ?? Wrench);

// Friendly label per known tool; fall back to the raw backend name.
const label = computed(() => {
    const key = `agent.tools.${props.step.tool}`;
    const translated = t(key);
    return translated === key ? props.step.tool : translated;
});

// A metadata filter among the arguments is labelled with the name the corpus
// declares for it. It was a five-name table of the MPA's own fields against
// five i18n keys, so a deployment's `mandant` was shown to the user as
// `mandant: ACME` while the model had been offered it under its proper name.
// The filter arguments a tool takes are the declared facets since 2026-08-29
// (`agentgraph.tools._filter_args`), so which they are is a question for the
// same list the badges are drawn from (`lib/toolArgs`, shared with the rows
// of a swarm's workers).
const { data: filterData, load: loadFilters } = useFilters();
onMounted(loadFilters);

/**
 * The tool's arguments as localized, human-readable parts. Built from the
 * structured `rawArgs` so labels are translated (Werkstoffgruppe, not
 * material_group) and the query/file read as plain text — not a `k=v` dump.
 * Empty for `delegate`: its tasks are the subagent rows, shown separately.
 * The row for what came BACK is labelled by the type that owns it (see
 * `place`); the page argument reads as what was asked for.
 */
const argParts = computed<ArgPart[]>(() => {
    if (props.step.tool === "delegate") return [];
    return toolArgParts(props.step.rawArgs, props.step.args, {
        t,
        nameOf: (id) => fieldName(filterData.value?.fields, id, locale.value),
    });
});

/** The arguments condensed to one line for the title row (truncated by CSS). */
const argInline = computed(() => argLine(argParts.value));

/** How many subagents have settled (done or failed) of the total, or null. */
const subagentProgress = computed(() => {
    const subs = props.step.subagents;
    if (!subs?.length) return null;
    return { settled: subs.filter((s) => s.status !== "active").length, total: subs.length };
});

/**
 * The right-aligned title metadata: subagent progress (running: "1/3"; done:
 * "3 Subagenten") or the hit count, plus the duration once the step settles.
 */
const metaText = computed(() => {
    const bits: string[] = [];
    const p = subagentProgress.value;
    if (p) {
        bits.push(
            p.settled < p.total
                ? t("agent.subagentProgress", { done: p.settled, total: p.total })
                : t("agent.subagentCount", { count: p.total }),
        );
    } else if (props.step.tool === "delegate" && !props.step.active
               && props.step.count !== undefined) {
        // A reopened swarm (2026-09-28): the delegate's count is its workers,
        // and it read "5 Treffer" once the rows that said so were gone; what
        // the swarm found is its rows.
        const count = props.step.count;
        bits.push(t("agent.swarm.workers", { count }, count));
        const finds = props.step.results?.length ?? 0;
        if (finds) bits.push(t("agent.swarm.column.finds", { count: finds }, finds));
    } else if (props.step.tool === "memory_write") {
        // Saving a note counts nothing anybody could open; its "1" read
        // "1 Treffer" (2026-09-28).
    } else if (props.step.tool === "memory_read" && !props.step.active
               && props.step.count !== undefined) {
        const count = props.step.count;
        bits.push(t("agent.notesCount", { count }, count));
    } else if (!props.step.active && props.step.count !== undefined) {
        bits.push(t("agent.toolCount", { count: props.step.count }));
    }
    if (props.note?.text) bits.push(props.note.text);
    return bits.join(" · ");
});

// Expanded detail beyond the title row: results and/or subagents. When there is
// neither (memory notes, a clarifying question), fall back to the full args.
/** Whether the title row had to cut the arguments short. Only then is there
 *  anything to unfold: the instant keyword step opens expanded and has no rows
 *  of its own, and its detail was the question a second time, directly under
 *  the title row that already showed it in full. */
const argInlineEl = ref<HTMLElement | null>(null);
const argInlineCut = ref(false);
useResizeObserver(argInlineEl, () => {
    const el = argInlineEl.value;
    argInlineCut.value = !!el && el.scrollWidth > el.clientWidth + 1;
});
const showArgsDetail = computed(
    () => !isSwarm.value && !props.step.results?.length
        && argParts.value.length > 0 && argInlineCut.value,
);

/** Whether unfolding shows anything: the swarm, the rows, or the arguments
 *  the title row cut.
 *  Without, the title row is no toggle and has no chevron (2026-09-28,
 *  feedback: "5 Treffer" unfolded to nothing — a fold that opens onto nothing
 *  reads as hits that cannot be shown). */
const unfolds = computed(() => isSwarm.value
    || !!props.step.results?.length || showArgsDetail.value
    || !!props.note?.body);
function toggle() {
    if (unfolds.value) open.value = !open.value;
}

/** A long list — a swarm's finds — scrolls within the step rather than
 *  pushing the answer down by a screen. A search's eight rows never do. */
const LONG_LIST = 12;

/** Open what was found, through the viewer's one door: the row's snippet is
 *  the passage the retrieval found, and it is painted there — not only the
 *  words that found it. A row of a worker in the swarm column keeps the
 *  column beside the document (`OPENS_BESIDE`). */
const beside = inject(OPENS_BESIDE, null);
function openResult(r: ToolResult) {
    const went = viewer.openCited(r);
    if (went && beside) useWorkbenchStore().keepBeside(beside);
}

// --- A swarm's workers (2026-10-15) -------------------------------------

const control = inject(SWARM_CONTROL, null);
const isSwarm = computed(() => props.step.tool === "delegate"
    && (!!props.step.swarm || !!props.step.subagents?.length));
/** The chat has a column for its swarms: the rows open it. */
const toColumn = computed(() => !!control?.column && !!props.message);
/** The worker the column shows of THIS swarm, marked in the list. */
const pickedHere = computed(() => {
    const column = control?.column;
    return column && column.shows(props.step) && column.showing() ? column.picked() : null;
});
function pickWorker(index: number) {
    const column = control?.column;
    if (column && props.message) column.show(props.step, props.message, index);
}

/** Where a row's find sits, or "" — a row for a whole report points at no
 *  place inside it, and "Seite undefined" is not a better answer. */
function place(r: ToolResult): string {
    return plugins.labelFor(r, locale.value) ?? r.place ?? "";
}

/** A find dragged out of the step tree: the same report drag every other row
 *  offers, so a hit seen mid-research can be pulled straight into either
 *  composer as a reference. */
function dragResult(event: DragEvent, r: ToolResult) {
    if (!r.file) return;
    setDocDragData(event, { file: r.file });
}

const resultRows = computed(() => props.step.results ?? []);

/**
 * "These came from the index in a moment — the agent is still looking."
 *
 * Said at the instant step, not in the trailing working row: that row hides
 * itself while any step is active, which is most of a research. Said only once
 * the step has settled with something to show — before that the spinner is the
 * honest state, and after the turn ends the hits are simply part of the trail.
 */
const stillSearching = computed(
    () => props.step.tool === "quick_search"
        && !!props.researching
        && !props.step.active
        && !!props.step.count,
);

/** The colour of a find's number: blue, the house's own. */
const LINK_NO = "bg-accent-blue/15 text-accent-blue-ink";
</script>

<template>
    <AgentStepRow :first="first" :last="last" :expanded="open">
        <template #icon>
            <LoaderCircle v-if="step.active" class="size-3.5 animate-spin text-primary" />
            <component :is="icon" v-else class="size-3.5 text-muted-foreground" />
        </template>
        <div class="text-xs">
            <!-- The title row is a toggle only where unfolding shows
                 something; a step with nothing behind it keeps the chevron's
                 room, so the counts of a column of steps stay aligned. -->
            <component
                :is="unfolds ? 'button' : 'div'"
                :type="unfolds ? 'button' : undefined"
                class="flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-left"
                :class="unfolds ? 'transition-colors hover:bg-accent/60' : ''"
                :aria-expanded="unfolds ? open : undefined"
                data-tool-step-head
                :data-tool-step-unfolds="unfolds ? 'true' : 'false'"
                @click="toggle"
            >
                <span class="shrink-0 font-medium">{{ label }}</span>
                <span
                    v-if="argInline"
                    ref="argInlineEl"
                    class="min-w-0 flex-1 truncate text-muted-foreground"
                >
                    {{ argInline }}
                </span>
                <span v-else class="flex-1" />
                <span
                    v-if="metaText"
                    class="shrink-0 tabular-nums text-muted-foreground"
                    data-tool-step-meta
                >
                    {{ metaText }}
                </span>
                <TooltipHint v-if="note?.warn" :text="note.warnHint ?? note.warn">
                    <span class="shrink-0 text-accent-amber-ink" data-tool-step-warn>
                        <span v-if="metaText" aria-hidden="true">· </span>{{ note.warn }}
                    </span>
                </TooltipHint>
                <StepDuration v-if="!step.active" :seconds="step.durationS" />
                <ChevronRight
                    v-if="unfolds"
                    class="size-3.5 shrink-0 text-muted-foreground transition-transform"
                    :class="{ 'rotate-90': open }"
                />
                <span v-else class="size-3.5 shrink-0" aria-hidden="true" />
            </component>
            <!-- The search paths as one quiet line under the title: a name and
                 its count per path, then what the selection kept. No pills
                 and no lead label (2026-09-26: "keine doppelten
                 Informationen") - the title row already says it is a search,
                 the count is the only thing each path has to add, and the
                 query embedding is the meaning search's tool, not a path
                 (it lives in that path's hint). Settled results, never
                 loading state, and no durations.

                 Motion: a line or a path that ARRIVES while the turn runs
                 fades in (motion-hint, no `appear`), so a stored conversation
                 opens still and only the live search moves. -->
            <Transition name="motion-hint">
                <p
                    v-if="step.retrieval"
                    data-retrieval-line
                    class="mt-0.5 px-1.5 pb-0.5 text-[11px] leading-relaxed text-muted-foreground"
                    :aria-label="t('agent.retrieval.summary')"
                >
                    <!-- The hint sits INSIDE each span: a transition group
                         animates its own children, and a tooltip root renders
                         no element of its own to animate. -->
                    <TransitionGroup name="motion-hint">
                        <span
                            v-for="(ch, ci) in step.retrieval.channels"
                            :key="ch.id"
                            class="inline-block whitespace-nowrap"
                            :class="ch.error ? 'text-destructive' : ''"
                        >
                            <span v-if="ci > 0" class="px-1.5 opacity-50" aria-hidden="true">&#183;</span>
                            <TooltipHint :text="channelHint(ch.id)">
                                <span>
                                    {{ channelName(ch.id) }}
                                    <template v-if="ch.error">{{ t("agent.retrieval.failed") }}</template>
                                    <span
                                        v-else
                                        class="font-medium tabular-nums"
                                        :class="ch.count ? 'text-foreground/80' : ''"
                                    >{{ ch.count ?? 0 }}</span>
                                </span>
                            </TooltipHint>
                        </span>
                        <span
                            v-if="rerankText"
                            key="rerank"
                            class="inline-block whitespace-nowrap text-foreground/80"
                        >
                            <span class="px-1.5 text-muted-foreground" aria-hidden="true">&#8594;</span>
                            <TooltipHint :text="t('agent.retrieval.hint.rerank')">
                                <span>{{ rerankText }}</span>
                            </TooltipHint>
                        </span>
                        <span
                            v-if="retrievalFallback"
                            key="fallback"
                            class="inline-block text-accent-amber-ink"
                        >
                            <span class="px-1.5 opacity-50" aria-hidden="true">&#183;</span>{{ retrievalFallback }}
                        </span>
                    </TransitionGroup>
                </p>
            </Transition>
            <!-- What the rows below ARE, while they are the only thing there:
                 the first, cheap answer — with the real research still under
                 way. The spinner carries the "still" so the sentence does not
                 have to shout it. -->
            <div
                v-if="stillSearching"
                class="mt-0.5 flex items-center gap-1.5 px-1.5 pb-0.5 text-[11px]
                       text-muted-foreground"
            >
                <LoaderCircle class="size-3 shrink-0 animate-spin text-primary" />
                {{ t("agent.quickHitsWhileWorking") }}
            </div>
            <dl v-if="open && unfolds" class="mt-1 space-y-1.5 pl-1.5 text-muted-foreground">
                <!-- The swarm: one row per worker. Into the column where the
                     chat has one, else the worker's work right here. -->
                <SwarmWorkerList
                    v-if="isSwarm && toColumn"
                    :workers="step.subagents ?? []"
                    :selected="pickedHere"
                    pick-aria="agent.swarm.column.pickAria"
                    @select="pickWorker"
                />
                <SwarmInline v-else-if="isSwarm" :step="step" />
                <div v-if="resultRows.length && !isSwarm" class="flex flex-col gap-1">
                    <dt class="font-medium">{{ t("agent.toolResults") }}</dt>
                    <dd class="min-w-0">
                        <ul
                            class="flex flex-col gap-0.5"
                            :class="resultRows.length > LONG_LIST
                                ? 'max-h-96 overflow-y-auto overscroll-contain pr-1' : ''"
                            data-tool-results
                        >
                            <li v-for="(r, ri) in resultRows" :key="ri">
                                <button
                                    type="button"
                                    class="flex w-full items-start gap-1.5 rounded px-1.5 py-1 text-left transition-colors hover:bg-accent/60"
                                    draggable="true"
                                    @click="openResult(r)"
                                    @dragstart="dragResult($event, r)"
                                >
                                    <span
                                        v-if="r.no !== undefined"
                                        class="mt-0.5 shrink-0 rounded px-1 font-medium tabular-nums"
                                        :class="LINK_NO"
                                    >{{ r.no }}</span>
                                    <!-- Picture thumbnail (find_figures rows). Where its
                                         bytes come from is the type's answer, not this
                                         template's — a crop and a plugin's photograph
                                         are served from different doors. -->
                                    <img
                                        v-if="r.figure_id !== undefined && r.item_type"
                                        :src="pictureUrl(r.figure_id, r.item_type)"
                                        :alt="r.caption || r.label || 'Abbildung'"
                                        loading="lazy"
                                        class="mt-0.5 h-12 w-16 shrink-0 rounded border border-border bg-white object-contain"
                                    />
                                    <span class="min-w-0 flex-1">
                                        <span v-if="r.label" class="mr-1 rounded bg-accent px-1 text-[10px] font-medium uppercase text-muted-foreground">{{ r.label }}</span>
                                        <span class="font-medium text-foreground">{{ r.file }}</span>
                                        <span v-if="place(r)" class="text-muted-foreground"> · {{ place(r) }}</span>
                                        <span v-if="r.caption" class="block truncate text-foreground">{{ r.caption }}</span>
                                        <!-- FTS snippets mark matched terms with >>…<< —
                                             rendered as the same yellow highlight the
                                             search list uses, never as raw markers. -->
                                        <span v-if="r.snippet" class="block truncate text-muted-foreground">
                                            <template v-for="(seg, si) in snippetSegments(r.snippet)" :key="si">
                                                <mark
                                                    v-if="seg.mark"
                                                    class="rounded-sm bg-yellow-200/70 text-foreground dark:bg-yellow-500/30"
                                                    >{{ seg.text }}</mark
                                                >
                                                <template v-else>{{ seg.text }}</template>
                                            </template>
                                        </span>
                                    </span>
                                </button>
                            </li>
                        </ul>
                    </dd>
                </div>
                <!-- A step of a chat stored before its rows were: it counted
                     hits the history did not keep. Said, not an empty fold;
                     what the answer cites stands in its sources. -->
                <!-- What the call returned as words (a host's note): a read
                     with no rows to open. -->
                <p
                    v-if="note?.body"
                    class="whitespace-pre-line px-1.5 leading-snug"
                    data-tool-step-body
                >
                    {{ note.body }}
                </p>
                <div v-if="showArgsDetail" class="flex flex-col gap-0.5">
                    <div v-for="(p, pi) in argParts" :key="pi" class="flex gap-2">
                        <dt v-if="p.label" class="shrink-0 font-medium">{{ p.label }}</dt>
                        <dd class="min-w-0 break-words">{{ p.value }}</dd>
                    </div>
                </div>
            </dl>
        </div>
    </AgentStepRow>
</template>

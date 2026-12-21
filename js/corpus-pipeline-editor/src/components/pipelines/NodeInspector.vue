<script setup lang="ts">
import { scopeQuery } from "../../lib/scope";
import { computed, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { ChevronDown, ChevronRight, ChevronUp, ExternalLink, LoaderCircle, Play, Plus,
         RefreshCw, Settings2, SquareArrowOutUpRight, Trash2 } from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import { Input } from "../../ui/input";
import { Label } from "../../ui/label";
import { Textarea } from "../../ui/textarea";
import { ScrollArea, ScrollThumb } from "../../ui/scroll-area";
import { TooltipHint } from "../../ui/tooltip";
import ParamField from "./ParamField.vue";
import { outcomeParamOf } from "./ports";
import TraceStepBody from "../runs/TraceStepBody.vue";
import { usePipelineStore } from "../../stores/pipelines";
import type { NodeTypeSpec, PipelineNode } from "../../stores/pipelines";
import { fileHref, resultLocation, type StepExample } from "../../lib/runs";
import { contentTypeUnit, pictureUrl, targetKindOf }
    from "../../lib/contentTypes";
import { useNodeLabel } from "../../lib/useNodeLabel";
import {
    channelNames, declaredNames, isInherited, shortName, toggle, withChannel,
} from "../../lib/aspects";

/**
 * The parameter form of the selected step — generated from the node schema the
 * backend serves, never hand-written per kind. That is what keeps the editor
 * and the executor from drifting apart when a parameter is added.
 *
 * Two things carry the design:
 *  - Parameters that do NOT affect the output are marked as such. Retuning a
 *    batch size must not feel as dangerous as rewriting a prompt, and the
 *    fingerprint treats them differently, so the form says so.
 *  - A prompt can be tried on one real item before it reaches the corpus
 *    ("Probelauf"). Editing a prompt blind is how bad prompts get in.
 */
const props = defineProps<{
    node: PipelineNode;
    spec: NodeTypeSpec;
    /** The pipeline the node belongs to — the real example reads its SAVED
     *  state from the database. */
    pipelineId?: number | null;
    busy?: boolean;
    dryRunResult?: Record<string, unknown> | null;
    /** Every aspect this graph names, to offer (`mpa_corpus.aspects.catalog`).
     *  Derived from the nodes, so it grows the moment somebody types a new one
     *  anywhere — there is no aspect table to maintain. */
    aspectCatalog?: string[];
    /** What the GRAPH concluded for this node, which is not what it declares:
     *  an unannotated node inherits from what it feeds. Shown so that adding the
     *  first chip visibly replaces an inherited answer with a cap rather than
     *  looking like it adds to it. */
    gate?: string[] | null;
    /** The item texts arriving at this node, in the order it takes them
     *  (`lib/precedence.readingOrder`), with what each source is called. */
    readings?: { id: string; title: string; port: string }[];
}>();

const emit = defineEmits<{
    (e: "update", params: Record<string, unknown>): void;
    (e: "label", value: string): void;
    (e: "dry-run"): void;
    (e: "remove"): void;
    /** The node's own aspect declaration, replaced wholesale. An empty list
     *  means "nothing declared", which is not "declared to be nothing": the node
     *  goes back to inheriting. */
    (e: "aspects", value: string[] | Record<string, string[]> | null): void;
    /** Open the levels dialog — the words and order of these aspects. */
    (e: "configure-levels"): void;
    /** Move the item text at `index` of `readings` up (-1) or down (+1). */
    (e: "move-reading", index: number, delta: number): void;
}>();

const { t, te, locale } = useI18n();

/** What this node declares itself, flattened — for the chips of a node with
 *  one channel, and for the "inherited" note. */
const ownAspects = computed(() => declaredNames(props.node.aspects));
/** A step that makes a vector (`store.item`) has two halves paid for
 *  separately: publishing the text, and embedding it. Each gets its own row,
 *  and an edit to one never rewrites the other — flattening them was how a
 *  single click used to merge "embed only for standard" into the text gate. */
const hasVectorChannel = computed(() =>
    (props.spec.writes ?? []).some((w) => w.what === "vectors"));
const textAspects = computed(() => channelNames(props.node.aspects, "text"));
const vectorAspects = computed(() => channelNames(props.node.aspects, "vector"));
const aspectsInherited = computed(() => isInherited(props.node.aspects, props.gate));
/** Everything on offer: the graph's own vocabulary plus whatever this node
 *  already says, so a name only this node uses does not vanish from the list. */
const aspectChoices = computed(() => {
    // In the server's reading order (tiers cheapest first), not re-sorted here.
    const out = new Set(props.aspectCatalog ?? []);
    for (const a of ownAspects.value) out.add(a);
    return [...out];
});

function flipAspect(aspect: string): void {
    emit("aspects", toggle(ownAspects.value, aspect));
}

function flipChannel(channel: "text" | "vector", aspect: string): void {
    const current = channel === "text" ? textAspects.value : vectorAspects.value;
    emit("aspects", withChannel(props.node.aspects, channel, toggle(current, aspect)));
}

/** The textareas of this panel, by the field they belong to — a prompt or an
 *  outcome description. A textarea scrolls itself (see ScrollThumb), so the
 *  drawn bar needs the element, and these live in v-for: one ref would be one
 *  of them. */
const boxes = reactive<Record<string, HTMLElement | null>>({});
function keepBox(key: string, el: unknown): void {
    boxes[key] = ((el as { $el?: HTMLElement } | null)?.$el ?? null) as HTMLElement | null;
}
const { nodeTitle, kindDetail, kindLabel } = useNodeLabel();

const showAdvanced = ref(false);

/** Which folds of the parameter form are open. Closed to begin with — that is
 *  what a fold is FOR: the seven numbers of the sampler are in the fingerprint
 *  like everything else, and they are still the parameters somebody reads once
 *  and never touches, so above a prompt they push the prompt off the panel. */
const openSections = reactive<Record<string, boolean>>({});

/* --- the real example --------------------------------------------------------
 *
 * One stored result of THIS step, straight from the database: the analysed
 * excerpt the step read and what it made of it. The static description above
 * says what the step does; this shows what it DID — the ground a person needs
 * before adjusting a prompt or a threshold. Reads the saved graph, so a
 * freshly added node honestly has no example until it is saved and has run.
 */
const store = usePipelineStore();
// The runs page is the editor's sibling tab and is reached by name from
// PipelineView already; the one address a result has is built by
// `resultLocation` so both ends of the link spell it once.
const router = useRouter();
const example = ref<StepExample | null>(null);

/** The word beside the example's part count. It comes from the TYPE the file
 *  is divided into — "12 Seiten" for a report, "12 Blätter" for a spreadsheet
 *  — because the editor has no translation for a type a plugin contributed
 *  and no way to get one. */
const exampleUnit = computed(() =>
    contentTypeUnit(
        store.byContentType[example.value?.item?.part_type ?? ""],
        String(locale.value),
        example.value?.item?.part_type ?? "",
    ),
);
const exampleLoading = ref(false);
const exampleThumbBroken = ref(false);
// Guards the example against the answer that comes back LATE: clicking node
// A then B must not leave A's example under B's heading when A answers last.
let exampleSeq = 0;

async function loadExample(offset = 0): Promise<void> {
    exampleThumbBroken.value = false;
    const mine = ++exampleSeq;
    if (props.pipelineId == null) {
        example.value = null;
        return;
    }
    exampleLoading.value = true;
    try {
        const got = await store.loadExample(
            props.pipelineId, props.node.node_id, offset);
        if (mine !== exampleSeq) return;
        example.value = got;
    } finally {
        if (mine === exampleSeq) exampleLoading.value = false;
    }
}

/** The server wraps the offset, so "another" simply walks forward. */
function nextExample(): void {
    void loadExample((example.value?.offset ?? 0) + 1);
}

/** The way from this one example to the whole result it is one of: the runs
 *  page, on this step, on this item. The card here is a spot check while a
 *  prompt is being tuned; everything the item passed through, and what the
 *  corpus ended up holding, is a page over there and not a second rendering
 *  of it here. */
function openExampleResult(): void {
    const item = example.value?.item;
    if (item == null || props.pipelineId == null) return;
    const at = resultLocation({
        pipeline_id: props.pipelineId,
        node_id: props.node.node_id,
        target_kind: targetKindOf(store.byContentType[item.item_type],
                                  item.item_type),
        target_id: item.target_id,
    });
    void router.push({ name: "runs", ...at, query: { ...scopeQuery(), ...at.query } });
}

watch(() => [props.pipelineId, props.node.node_id].join("|"), () => {
    example.value = null;
    void loadExample();
}, { immediate: true });

const entries = computed(() =>
    Object.entries(props.spec.params).map(([name, spec]) => ({ name, spec })),
);
/** The parameters that stand in the open: they change the output and the
 *  catalogue did not fold them away. */
const main = computed(() => entries.value.filter(
    (e) => e.spec.affects_output && !e.spec.section));

/** The declared folds, in the order the schema lists their first parameter —
 *  the catalogue decides which parameters are read once and never touched
 *  (`nodes.PARAM_SECTIONS`), because only the catalogue that put them there
 *  can say so. */
const sections = computed(() => {
    const out: { key: string; params: typeof entries.value }[] = [];
    for (const entry of entries.value) {
        if (!entry.spec.affects_output || !entry.spec.section) continue;
        const group = out.find((g) => g.key === entry.spec.section);
        if (group) group.params.push(entry);
        else out.push({ key: entry.spec.section!, params: [entry] });
    }
    return out;
});

/** Scheduling: changing these costs nothing, and the form says so. Its own
 *  fold rather than a declared section, because "does this invalidate what the
 *  step already produced" is a property every parameter has an answer to. */
const advanced = computed(() => entries.value.filter((e) => !e.spec.affects_output));

function sectionLabel(key: string): string {
    const own = `pipeline.section.${key}`;
    return te(own) ? t(own) : key;
}

function sectionHint(key: string): string {
    const own = `pipeline.section.${key}Hint`;
    return te(own) ? t(own) : "";
}

function value(name: string): unknown {
    const v = props.node.params[name];
    return v === undefined ? props.spec.params[name]?.default : v;
}

function set(name: string, v: unknown): void {
    emit("update", { ...props.node.params, [name]: v });
}

/* --- outcome list (the user-defined ports of a classifier) ----------------- */
type Outcome = { id: string; description: string };

/** Which dynamic parameter this editor may draw — see ./ports. */
const outcomeParam = computed(() => outcomeParamOf(props.spec));

const outcomes = computed<Outcome[]>(() => {
    const raw = value(outcomeParam.value ?? "") as Outcome[] | undefined;
    return Array.isArray(raw) ? raw : [];
});

function setOutcome(i: number, patch: Partial<Outcome>): void {
    const next = outcomes.value.map((o, j) => (j === i ? { ...o, ...patch } : o));
    set(outcomeParam.value!, next);
}

function addOutcome(): void {
    set(outcomeParam.value!, [...outcomes.value, { id: "", description: "" }]);
}

function removeOutcome(i: number): void {
    set(
        outcomeParam.value!,
        outcomes.value.filter((_, j) => j !== i),
    );
}

const dryRunText = computed(() => {
    const r = props.dryRunResult;
    if (!r) return null;
    if (r.ok === false) return String(r.error ?? "");
    const result = r.result as Record<string, unknown> | null;
    if (!result) return t("pipeline.dryRun.noResult");
    return String(result.text ?? result.summary ?? result.outcome ?? JSON.stringify(result, null, 2));
});
</script>

<template>
    <div class="flex h-full flex-col">
        <header class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <h2 class="min-w-0 flex-1 truncate text-sm font-semibold">
                {{ nodeTitle(node) }}
            </h2>
            <span class="rounded-[6px] bg-muted px-1.5 py-0.5 font-mono text-[10px] text-foreground/70">
                {{ node.step_key?.slice(0, 8) }}
            </span>
        </header>

        <ScrollArea class="min-h-0 flex-1">
            <!-- `wrap-anywhere` for the whole column: the inspector shows text
                 the operator did not write — report file names, prompts, model
                 answers — and a single unbreakable token is enough to raise the
                 min-content width of its grid track. The column then grows past
                 the sidebar, which clips it, and the viewport scrolls up and
                 down only. Long words break here instead. -->
            <!-- One EXPLICIT column: an auto track sizes to its items'
                 min-content, so one unbreakable JSON block widened the whole
                 inspector and focus-scroll pushed everything off to the left.
                 minmax(0,1fr) caps the track at the panel, always. -->
            <div class="grid grid-cols-[minmax(0,1fr)] gap-4 wrap-anywhere p-3">
                <!-- What this step does, before its knobs: the parameters
                     below only make sense against the mechanism. The LONG
                     version — this panel is open because somebody is setting
                     the step up, which is the one place with room to read it;
                     the cards outside carry the one-liner. -->
                <p
                    v-if="kindDetail(node.kind)"
                    class="rounded-[10px] border bg-muted/30 p-2.5 text-xs leading-relaxed text-muted-foreground"
                >
                    {{ kindDetail(node.kind) }}
                </p>

                <!-- The real example: what this step DID to one stored item,
                     straight from the database — the ground for adjusting the
                     knobs below. Skipped only for pure topology. -->
                <section
                    v-if="!example || example.supported"
                    class="rounded-[10px] border"
                >
                    <header class="flex items-center gap-2 border-b px-2.5 py-2">
                        <!-- line-clamp, not truncate: nowrap makes the title's
                             min-content the whole line and widens the track. -->
                        <h3 class="min-w-0 flex-1 line-clamp-1 text-xs font-medium">
                            {{ t("pipeline.example.title") }}
                            <span
                                v-if="example && example.total > 1"
                                class="tabular-nums text-muted-foreground"
                            >
                                {{ t("pipeline.example.counter", {
                                    n: example.offset + 1,
                                    total: example.total.toLocaleString() }) }}
                            </span>
                        </h3>
                        <Button
                            v-if="example && example.total > 1"
                            size="sm"
                            variant="ghost"
                            class="h-6 shrink-0 px-1.5 text-xs"
                            :disabled="exampleLoading"
                            @click="nextExample"
                        >
                            <RefreshCw class="size-3" />
                            {{ t("pipeline.example.another") }}
                        </Button>
                        <!-- From the spot check to the whole result: the same
                             item, on the runs page, with everything it passed
                             through marked on the graph. -->
                        <TooltipHint
                            v-if="example?.item"
                            :text="t('pipeline.example.openResult')"
                        >
                            <Button
                                size="icon"
                                variant="ghost"
                                class="size-6 shrink-0"
                                :aria-label="t('pipeline.example.openResult')"
                                @click="openExampleResult"
                            >
                                <SquareArrowOutUpRight class="size-3" />
                            </Button>
                        </TooltipHint>
                    </header>

                    <p
                        v-if="exampleLoading && !example"
                        class="flex items-center gap-2 p-2.5 text-xs text-muted-foreground"
                    >
                        <LoaderCircle class="size-3.5 animate-spin" />
                        {{ t("pipeline.example.loading") }}
                    </p>
                    <p
                        v-else-if="!example || !example.item"
                        class="p-2.5 text-xs leading-relaxed text-muted-foreground"
                    >
                        {{ t("pipeline.example.empty") }}
                    </p>
                    <div v-else class="grid grid-cols-[minmax(0,1fr)] gap-2.5 p-2.5">
                        <!-- The item the example belongs to: crop, caption,
                             and the report page — openable in the PDF.

                             `min-w-0` because this row is a GRID ITEM, and a
                             grid item's automatic minimum size is its
                             min-content size: the report file name never
                             breaks, so the track grew to fit it whole, the
                             inspector's column grew with the track, and every
                             card in it was cut off at the sidebar's edge with
                             nothing to scroll sideways. The `truncate` below
                             only starts working once the row is allowed to be
                             narrower than its content. -->
                        <div class="flex min-w-0 items-start gap-2">
                            <img
                                v-if="example.item.figure_id && example.item.item_type
                                    && !exampleThumbBroken"
                                :src="pictureUrl(example.item.figure_id, example.item.item_type, 256)"
                                class="mt-0.5 max-h-24 max-w-32 shrink-0 rounded-[6px] border object-contain"
                                :alt="example.item.caption ?? ''"
                                loading="lazy"
                                @error="exampleThumbBroken = true"
                            />
                            <div class="min-w-0 flex-1 text-xs">
                                <p
                                    v-if="example.item.caption"
                                    class="leading-snug"
                                >
                                    {{ example.item.caption }}
                                </p>
                                <p class="flex items-baseline gap-1 text-muted-foreground">
                                    <span class="min-w-0 truncate">
                                        {{ example.item.filename }}
                                    </span>
                                    <!-- Where in the file, in the words the
                                         type that owns the address renders.
                                         It was a page number and the word
                                         "page" in front of it, which the host
                                         had read out of somebody else's
                                         locator. -->
                                    <span
                                        v-if="example.item.place"
                                        class="shrink-0 tabular-nums"
                                    >
                                        {{ example.item.place }}
                                    </span>
                                    <span
                                        v-else-if="example.item.parts"
                                        class="shrink-0 tabular-nums"
                                    >
                                        {{
                                            t("pipeline.example.docParts", {
                                                n: example.item.parts,
                                                unit: exampleUnit,
                                            })
                                        }}
                                    </span>
                                </p>
                            </div>
                            <TooltipHint v-if="example.item.filename" :text="t('runs.item.open')">
                                <a
                                    :href="fileHref(example.item.doc_id) ?? undefined"
                                    target="_blank"
                                    rel="noopener"
                                    class="mt-0.5 shrink-0 rounded-[6px] p-1 text-muted-foreground hover:text-accent-blue"
                                    :aria-label="t('runs.item.open')"
                                >
                                    <ExternalLink class="size-3.5" />
                                </a>
                            </TooltipHint>
                        </div>

                        <!-- Keyed on step AND item: the body keeps local state
                             (opened vector, broken-image flags) that must not
                             survive into the next example. -->
                        <TraceStepBody
                            v-if="example.step && pipelineId != null"
                            :key="`${example.step.node_id}:${example.step.target_id}`"
                            :pipeline-id="pipelineId"
                            :step="example.step"
                        />
                    </div>
                </section>

                <div class="grid gap-1.5">
                    <Label class="text-xs text-muted-foreground">
                        {{ t("pipeline.inspector.label") }}
                    </Label>
                    <Input
                        :model-value="node.label ?? ''"
                        :placeholder="kindLabel(node.kind)"
                        @update:model-value="emit('label', String($event))"
                    />
                </div>

                <!-- What this step is analysed FOR. A chip here is a CAP: the
                     step becomes "for these and nothing else" and stops
                     inheriting from what it feeds, which is what lets an
                     expensive arm be switched off while the cheap one beside it
                     keeps running.

                     So the inherited answer is shown when there is one, and
                     shown as the thing the first chip REPLACES — otherwise
                     adding an aspect looks additive, and the one surprising
                     consequence of the rule stays hidden until it bites. -->
                <div v-if="aspectChoices.length" class="grid gap-1.5">
                    <TooltipHint :text="t('pipeline.aspects.capHint')">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("pipeline.aspects.title") }}
                        </Label>
                    </TooltipHint>
                    <template v-if="hasVectorChannel">
                        <div
                            v-for="channel in (['text', 'vector'] as const)"
                            :key="channel"
                            class="grid gap-1"
                        >
                            <span class="text-[11px] text-foreground/70">
                                {{ channel === "text"
                                    ? t("pipeline.aspects.textChannel")
                                    : t("pipeline.aspects.vectorChannel") }}
                            </span>
                            <div class="flex flex-wrap gap-1">
                                <TooltipHint v-for="a in aspectChoices" :key="a" :text="a">
                                    <button
                                        type="button"
                                        :aria-pressed="(channel === 'text' ? textAspects : vectorAspects).includes(a)"
                                        :disabled="busy"
                                        class="rounded-[6px] px-2 py-0.5 text-[11px] transition
                                               disabled:opacity-50
                                               focus-visible:ring-2 focus-visible:ring-accent-blue
                                               focus-visible:outline-none"
                                        :class="(channel === 'text' ? textAspects : vectorAspects).includes(a)
                                            ? (channel === 'text'
                                                ? 'bg-accent-amber/10 text-accent-amber-ink'
                                                : 'bg-accent-blue/15 text-accent-blue-ink')
                                            : 'bg-muted text-foreground/60 hover:bg-muted/70'"
                                        @click="flipChannel(channel, a)"
                                    >{{ shortName(a) }}</button>
                                </TooltipHint>
                            </div>
                            <p
                                v-if="channel === 'vector'"
                                class="text-[11px] text-muted-foreground"
                            >
                                {{ vectorAspects.length
                                    ? t("pipeline.aspects.vectorNarrows")
                                    : t("pipeline.aspects.vectorFollows") }}
                            </p>
                        </div>
                    </template>
                    <div v-else class="flex flex-wrap gap-1">
                        <TooltipHint v-for="a in aspectChoices" :key="a" :text="a">
                            <button
                                type="button"
                                :aria-pressed="ownAspects.includes(a)"
                                :disabled="busy"
                                class="rounded-[6px] px-2 py-0.5 text-[11px] transition
                                       disabled:opacity-50
                                       focus-visible:ring-2 focus-visible:ring-accent-blue
                                       focus-visible:outline-none"
                                :class="ownAspects.includes(a)
                                    ? 'bg-accent-amber/10 text-accent-amber-ink'
                                    : 'bg-muted text-foreground/60 hover:bg-muted/70'"
                                @click="flipAspect(a)"
                            >{{ shortName(a) }}</button>
                        </TooltipHint>
                    </div>
                    <p
                        v-if="aspectsInherited"
                        class="text-[11px] text-muted-foreground"
                    >
                        {{ t("pipeline.aspects.inheritedNote",
                              { aspects: (gate ?? []).map(shortName).join(", ") }) }}
                    </p>
                    <p
                        v-else-if="!ownAspects.length"
                        class="text-[11px] text-muted-foreground"
                    >
                        {{ t("pipeline.aspects.always") }}
                    </p>
                    <button
                        type="button"
                        class="flex w-fit items-center gap-1 text-[11px] text-foreground/60 transition-colors
                               hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent-blue
                               focus-visible:outline-none"
                        @click="emit('configure-levels')"
                    >
                        <Settings2 class="size-3.5" /> {{ t("pipeline.levels.configure") }}
                    </button>
                </div>

                <!-- Which item text wins where several arrive equally near —
                     Tesseract's for every scanned page and a model's for the
                     weak ones. Only where there is a choice: one arriving
                     text has no order. Moving one recomputes only the items
                     whose winner changes (`work._ranked`). -->
                <div
                    v-if="spec.inputs.includes('text') && (readings?.length ?? 0) > 1"
                    class="grid gap-1.5"
                >
                    <TooltipHint :text="t('pipeline.inspector.precedence.hint')">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("pipeline.inspector.precedence.title") }}
                        </Label>
                    </TooltipHint>
                    <ol class="grid gap-1">
                        <li
                            v-for="(r, i) in readings"
                            :key="r.id"
                            class="flex items-center gap-1 rounded-[8px] border px-2 py-1"
                        >
                            <span class="w-4 font-mono text-[10px] text-muted-foreground">
                                {{ i + 1 }}
                            </span>
                            <TooltipHint :text="r.title" overflow>
                                <span class="min-w-0 flex-1 truncate text-xs">
                                    {{ r.title }}
                                    <span
                                        v-if="r.port !== 'out'"
                                        class="font-mono text-[10px] text-muted-foreground"
                                    >{{ r.port }}</span>
                                </span>
                            </TooltipHint>
                            <TooltipButton
                                size="icon-sm"
                                variant="ghost"
                                :disabled="busy || i === 0"
                                :tooltip="t('pipeline.inspector.rows.up')"
                                @click="emit('move-reading', i, -1)"
                            >
                                <ChevronUp class="size-4" />
                            </TooltipButton>
                            <TooltipButton
                                size="icon-sm"
                                variant="ghost"
                                :disabled="busy || i === (readings?.length ?? 0) - 1"
                                :tooltip="t('pipeline.inspector.rows.down')"
                                @click="emit('move-reading', i, 1)"
                            >
                                <ChevronDown class="size-4" />
                            </TooltipButton>
                        </li>
                    </ol>
                    <p class="text-[11px] text-muted-foreground">
                        {{ t("pipeline.inspector.precedence.note") }}
                    </p>
                </div>

                <!-- Outcomes: the ports the user defines themselves. -->
                <div v-if="outcomeParam" class="grid gap-2">
                    <Label class="text-xs text-muted-foreground">
                        {{ t("pipeline.inspector.outcomes") }}
                    </Label>
                    <div
                        v-for="(o, i) in outcomes"
                        :key="i"
                        class="grid gap-1.5 rounded-[10px] border p-2.5"
                    >
                        <div class="flex items-center gap-1">
                            <Input
                                :model-value="o.id"
                                class="font-mono"
                                :placeholder="t('pipeline.inspector.outcomeId')"
                                @update:model-value="setOutcome(i, { id: String($event) })"
                            />
                            <TooltipButton
                                size="icon-sm"
                                variant="ghost"
                                :tooltip="t('pipeline.inspector.removeOutcome')"
                                @click="removeOutcome(i)"
                            >
                                <Trash2 class="size-4" />
                            </TooltipButton>
                        </div>
                        <div class="group/scroll relative">
                            <Textarea
                                :ref="(el) => keepBox(`outcome:${i}`, el)"
                                :model-value="o.description"
                                rows="2"
                                class="text-sm"
                                :placeholder="t('pipeline.inspector.outcomeDescription')"
                                @update:model-value="setOutcome(i, { description: String($event) })"
                            />
                            <ScrollThumb :target="boxes[`outcome:${i}`] ?? null" />
                        </div>
                    </div>
                    <Button size="sm" variant="outline" @click="addOutcome">
                        <Plus class="size-4" />
                        {{ t("pipeline.inspector.addOutcome") }}
                    </Button>
                </div>

                <!-- Output-affecting parameters that stand in the open. -->
                <ParamField
                    v-for="{ name, spec: p } in main"
                    :key="name"
                    :name="name"
                    :spec="p"
                    :model-value="value(name)"
                    :class="name === outcomeParam ? 'hidden' : ''"
                    @update:model-value="set(name, $event)"
                />

                <!-- A declared fold, closed to begin with: the parameters the
                     catalogue says are read once and never touched. They are
                     in the fingerprint like everything above them — folded
                     away is not the same claim as free. -->
                <div
                    v-for="group in sections"
                    :key="group.key"
                    class="rounded-[10px] border"
                >
                    <button
                        class="flex w-full items-center gap-1.5 px-3 py-2 text-left text-sm"
                        :aria-expanded="openSections[group.key] === true"
                        @click="openSections[group.key] = !openSections[group.key]"
                    >
                        <ChevronRight
                            class="size-4 shrink-0 text-muted-foreground transition-transform"
                            :class="openSections[group.key] ? 'rotate-90' : ''"
                        />
                        <span class="min-w-0 flex-1 truncate">{{ sectionLabel(group.key) }}</span>
                        <span class="shrink-0 tabular-nums text-xs text-muted-foreground">
                            {{ group.params.length }}
                        </span>
                    </button>
                    <div v-if="openSections[group.key]" class="grid gap-3 border-t p-3">
                        <p v-if="sectionHint(group.key)" class="text-xs text-muted-foreground">
                            {{ sectionHint(group.key) }}
                        </p>
                        <ParamField
                            v-for="{ name, spec: p } in group.params"
                            :key="name"
                            :name="name"
                            :spec="p"
                            :model-value="value(name)"
                            @update:model-value="set(name, $event)"
                        />
                    </div>
                </div>

                <!-- Scheduling: changing these costs nothing, and the form
                     says so. The same fold as the declared ones, because it
                     reads as the same thing to whoever opens it. -->
                <div v-if="advanced.length" class="rounded-[10px] border">
                    <button
                        class="flex w-full items-center gap-1.5 px-3 py-2 text-left text-sm"
                        :aria-expanded="showAdvanced"
                        @click="showAdvanced = !showAdvanced"
                    >
                        <ChevronRight
                            class="size-4 shrink-0 text-muted-foreground transition-transform"
                            :class="showAdvanced ? 'rotate-90' : ''"
                        />
                        <span class="min-w-0 flex-1 truncate">
                            {{ t("pipeline.inspector.scheduling") }}
                        </span>
                        <span class="shrink-0 tabular-nums text-xs text-muted-foreground">
                            {{ advanced.length }}
                        </span>
                    </button>
                    <div v-if="showAdvanced" class="grid gap-3 border-t p-3">
                        <p class="text-xs text-muted-foreground">
                            {{ t("pipeline.inspector.schedulingHint") }}
                        </p>
                        <ParamField
                            v-for="{ name, spec: p } in advanced"
                            :key="name"
                            :name="name"
                            :spec="p"
                            :model-value="value(name)"
                            @update:model-value="set(name, $event)"
                        />
                    </div>
                </div>

                <div v-if="dryRunText" class="grid gap-1.5 rounded-[10px] border p-3">
                    <span class="text-sm font-medium">{{ t("pipeline.dryRun.title") }}</span>
                    <ScrollArea class="max-h-64">
                        <pre class="whitespace-pre-wrap text-xs leading-relaxed">{{ dryRunText }}</pre>
                    </ScrollArea>
                </div>
            </div>
        </ScrollArea>

        <div class="flex shrink-0 items-center gap-2 border-t p-2">
            <Button size="sm" variant="outline" :disabled="busy" @click="emit('dry-run')">
                <Play class="size-4" />
                {{ t("pipeline.inspector.dryRun") }}
            </Button>
            <TooltipButton
                size="sm"
                variant="ghost"
                class="ml-auto"
                :disabled="busy"
                :tooltip="t('pipeline.inspector.removeNode')"
                @click="emit('remove')"
            >
                <Trash2 class="size-4" />
            </TooltipButton>
        </div>
    </div>
</template>

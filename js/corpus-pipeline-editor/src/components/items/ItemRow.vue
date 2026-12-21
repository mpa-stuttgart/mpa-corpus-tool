<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronDown, ChevronRight, ChevronUp, Eye, EyeOff, LoaderCircle,
         Sigma, SquareArrowOutUpRight } from "@lucide/vue";
import { Badge } from "../../ui/badge";
import { Button } from "../../ui/button";
import { TooltipHint } from "../../ui/tooltip";
import { useEditorHost } from "../../host";
import { useRunsStore } from "../../stores/runs";
import { usePipelineStore } from "../../stores/pipelines";
import { contentTypeName, pictureUrl, targetKindOf }
    from "../../lib/contentTypes";
import type { ExclusionChannel, FileItem, ItemReading, ItemVector, VectorInfo,
              VectorNeighbor } from "../../lib/runs";
import VectorNeighbors from "./VectorNeighbors.vue";

/**
 * One piece of a file, and everything the corpus holds about it.
 *
 * Closed it is a line: where it sits, what type it is, the first words of what
 * the corpus says, and a mark per vector. Open it is a BOX PER READING — one
 * step's published text with the vector made under the same key inside it, and
 * a way to that step's RESULT — plus whatever vector belongs to no reading,
 * and the picture where there is one.
 *
 * A box per reading, because there may be several. Two pipelines publish two
 * readings of the same item (2026-08-26) and a retired key inside its grace day
 * is a third; this view showed the live text and EVERY vector, which is how a
 * figure came to show one text and two vectors with nothing on the page able to
 * say whose the second one was. Each box names its step and says whether the
 * corpus reads it.
 *
 * The steps used to list themselves here, a click further down. They were a
 * second, thinner rendering of a page the runs view already has — same trace,
 * without the stored outputs, without the inputs, and without the graph that
 * says where those steps sit. So this offers the address instead: the result,
 * where results live.
 *
 * Recursive: a crop hangs under the page it was cut from, a block under the
 * part it sits on. One component for every level, because the tree is
 * `items.parent_id` and the levels differ in nothing else.
 */
const props = defineProps<{
    item: FileItem;
    depth: number;
    runId: number | null;
    /** Every level down to the piece being revealed, itself included — see
     *  FileItems, which is the only place that can see the whole tree. */
    revealPath?: Set<string>;
    /** The revealed piece itself: the one scrolled to and marked. */
    revealKey?: string | null;
}>();

const { t, locale } = useI18n();
const store = useRunsStore();
const types = usePipelineStore();
const host = useEditorHost();

const open = ref(false);
const rowEl = ref<HTMLElement | null>(null);
/** This row's address in the tree, spelled as FileItems spells it. */
const itemKey = computed(() => `${props.item.type}:${props.item.id}`);

// Being revealed opens the row — and every row above it, because each of them
// is on the path too. Not a one-off on mount: the reveal arrives after the
// tree, and a second one arrives while this row is already drawn.
watch([() => props.revealPath, itemKey], ([path, key]) => {
    if (path?.has(key)) open.value = true;
}, { immediate: true });

// And brings it into view. After the tick, because the rows above have just
// been told to open and this one's position depends on them.
watch([() => props.revealKey, itemKey], async ([key, mine]) => {
    if (key !== mine) return;
    await nextTick();
    rowEl.value?.scrollIntoView({ block: "center", behavior: "smooth" });
}, { immediate: true });
/** Neighbours per vector, keyed as the chip is. */
const near = ref<Record<string, VectorInfo | null>>({});
const brokenPicture = ref(false);

const typeName = computed(() =>
    contentTypeName(types.byContentType[props.item.type], locale.value,
                    props.item.type));

/** The reading the corpus answers with, null while nothing publishes one. */
const live = computed<ItemReading | null>(() =>
    props.item.readings.find((r) => r.live) ?? null);

/** Every vector over this item, readings' and loose ones alike — what the
 *  closed line marks. */
const allVectors = computed<ItemVector[]>(() => [
    ...props.item.readings.flatMap((r) => (r.vector ? [r.vector] : [])),
    ...props.item.vectors,
]);

/** The heading of the row: what its MAKER called it, else where it sits. The
 *  label wins because it is the specific thing — "Bild 1: Zugprobe" beats
 *  "p. 7" — and neither is invented when both are missing. */
const heading = computed(() =>
    props.item.label.trim()
    || props.item.place
    || t("items.position", { n: props.item.ordinal + 1 }));

const hasPicture = computed(() =>
    !!types.byContentType[props.item.type]?.visual && !brokenPicture.value);

function vectorKey(v: ItemVector): string {
    return `${v.channel}:${v.step_key}`;
}

async function toggle(): Promise<void> {
    open.value = !open.value;
}

/** Whose result this is: anything on the row that names a step.
 *
 *  A RESULT IS A (STEP, ITEM) PAIR, so there is one per box and not one per
 *  row. It stood once at the bottom, under an `owner` that picked the live
 *  reading and fell back to whatever else named a step — which was the right
 *  answer while the row showed one reading, and a guess as soon as it shows
 *  three. The same page has a result of the divider, one of the reader and one
 *  of the description; which is meant decides what the arrow goes back to.
 *
 *  A key no graph knows any more names no node, and then there is no button:
 *  a link that 404s is worse than none. */
function canOpenResult(of: { pipeline_id: number | null;
                             node_id: string | null }): boolean {
    return Boolean(host.openResult && of.pipeline_id && of.node_id);
}

/** Where one of this piece's results lives. The editor knows the address and
 *  not the page — see `EditorHost.openResult`. */
function openResult(of: { pipeline_id: number | null; node_id: string | null;
                          run_id: number | null }): void {
    if (!host.openResult || !of.pipeline_id || !of.node_id) return;
    host.openResult({
        pipeline_id: of.pipeline_id,
        // Of the version that made it: a node id means a different step under
        // a different graph.
        run_id: of.run_id ?? props.runId,
        node_id: of.node_id,
        target_kind: targetKindOf(types.byContentType[props.item.type],
                                  props.item.type),
        target_id: props.item.id,
    });
}

/** Whether a neighbour can be shown: in the division of the file it belongs
 *  to, on the page that draws that file's tree. Needs the project as well —
 *  which file it is in is an id, which page draws its division is not.
 *
 *  The one way out from HERE. There were two, and the second led to the report
 *  in the main workbench: a fine thing to want and the wrong thing to offer in
 *  this column, which is open because somebody is reading what the analysis
 *  made of a file. The answer to "show me this one" is the same page, one file
 *  along. */
function canReveal(nb: VectorNeighbor): boolean {
    return !!host.revealItem && nb.doc_id != null && nb.project_id != null
        && !!nb.filename;
}

function revealNeighbor(nb: VectorNeighbor): void {
    if (!host.revealItem || nb.doc_id == null || !nb.filename) return;
    // The neighbours of a vector are the same item TYPE by construction —
    // one step's vector set — so the row's own type is the address's.
    host.revealItem({
        file_id: nb.doc_id, filename: nb.filename,
        project_id: nb.project_id,
        item_type: props.item.type, item_id: nb.target_id,
    });
}

/* Switching one answer off.
 *
 * Everything on this row is DERIVED, and derived badly often enough: a
 * transcription of a smeared scan, a description of a picture the model
 * misread, an embedding of either. The two answers to "this one is wrong" were
 * to leave it in the corpus or to recompute the whole step, and neither of them
 * says that.
 *
 * ONE switch per reading, and the vector goes with it: since 2026-08-28 one
 * step publishes the text and embeds it, they share a key, and the vector is of
 * exactly that text — so a wrong transcription and a vector of the wrong
 * transcription are not two decisions. A vector belonging to no reading keeps
 * its own switch: a picture's visual embedding is of the picture, and a bad one
 * over a good description is a real thing to turn off alone. */
const switching = ref<string | null>(null);
const canSwitch = computed(() => Boolean(host.user.value?.isAdmin));

async function switchOff(what: string, stepKey: string,
                         channels: ExclusionChannel[], excluded: boolean,
                         apply: () => void): Promise<void> {
    if (!stepKey || switching.value) return;
    switching.value = what;
    try {
        if (await store.setItemExcluded(props.item.type, props.item.id,
                                        stepKey, channels, excluded)) {
            apply();
        }
    } finally {
        switching.value = null;
    }
}

function toggleReading(r: ItemReading): void {
    const want = !r.excluded;
    const channels: ExclusionChannel[] = r.vector ? ["text", "vector"] : ["text"];
    // The row of the tree this component draws, which is the row the switch is
    // about — reloading a five-hundred-piece division to learn one boolean
    // would be the page that takes a minute to draw, twice.
    void switchOff(`r:${r.step_key}`, r.step_key, channels, want, () => {
        r.excluded = want;
        if (r.vector) r.vector.excluded = want;
    });
}

function toggleVector(v: ItemVector): void {
    const want = !v.excluded;
    void switchOff(vectorKey(v), v.step_key,
                   [v.channel === "visual" ? "visual" : "vector"], want,
                   () => { v.excluded = want; });
}

/* The whole reading, on demand.
 *
 * The tree carries a PREVIEW of each reading and not the text, and that is not
 * a display decision to undo: a 400-page report is five hundred pieces,
 * several readings apiece since 2026-08-26, and sending every one of them
 * whole is the page that takes a minute to draw. So the one somebody opens is
 * fetched whole, by its step — and it stays open while the row does. */
const whole = ref<Record<string, string>>({});
const fetching = ref<string | null>(null);

async function showWhole(r: ItemReading): Promise<void> {
    if (r.step_key in whole.value) {
        const { [r.step_key]: _gone, ...rest } = whole.value;
        whole.value = rest;
        return;
    }
    if (fetching.value) return;
    fetching.value = r.step_key;
    try {
        const full = await store.loadItemText(props.item.type, props.item.id,
                                              r.step_key);
        if (full) whole.value = { ...whole.value, [r.step_key]: full.text };
    } finally {
        fetching.value = null;
    }
}

async function openNear(v: ItemVector): Promise<void> {
    const key = vectorKey(v);
    if (key in near.value) {
        const { [key]: _gone, ...rest } = near.value;
        near.value = rest;
        return;
    }
    if (!v.pipeline_id || !v.node_id) return;
    near.value = { ...near.value, [key]: null };
    // Of the version that MADE this vector, not of the one being looked at: a
    // node id means a different step under a different graph.
    const info = await store.loadVector(
        v.pipeline_id, v.node_id, props.item.id, false,
        v.run_id ?? props.runId);
    near.value = { ...near.value, [key]: info ?? null };
}
</script>

<template>
    <li>
        <div
            ref="rowEl"
            class="cursor-pointer px-3 py-2 text-xs transition-colors hover:bg-accent/20"
            :class="revealKey === itemKey
                ? 'bg-accent/20 ring-1 ring-inset ring-accent-blue' : ''"
            :style="{ paddingLeft: `${12 + depth * 16}px` }"
            role="button"
            tabindex="0"
            :aria-expanded="open"
            @click="toggle"
            @keydown.enter.prevent="toggle"
            @keydown.space.prevent="toggle"
        >
            <div class="flex items-center gap-1.5">
                <component
                    :is="open ? ChevronDown : ChevronRight"
                    class="size-3 shrink-0 text-muted-foreground"
                />
                <span class="min-w-0 truncate font-medium">{{ heading }}</span>
                <span
                    v-if="item.label && item.place"
                    class="shrink-0 text-muted-foreground"
                >{{ item.place }}</span>

                <span class="ml-auto flex shrink-0 items-center gap-1">
                    <!-- A vector is shown as a MARK and never as numbers: what
                         a person wants here is "there is one, of this text, by
                         this model". -->
                    <TooltipHint
                        v-for="v in allVectors"
                        :key="vectorKey(v)"
                        :text="t(`items.vector.${v.channel}`, {
                            model: v.model || '?', dim: v.dim,
                            step: v.step_label || v.step_key.slice(0, 8),
                        }) + (v.excluded ? t('items.vector.off') : '')"
                    >
                        <!-- A switched-off vector loses its colour rather than
                             its place: it is still there, it is no longer
                             ranked, and both halves of that have to be legible
                             from the closed row. -->
                        <Sigma
                            class="size-3"
                            :class="v.excluded
                                ? 'text-muted-foreground opacity-50'
                                : v.channel === 'visual'
                                  ? 'text-accent-amber-ink' : 'text-accent-blue'"
                        />
                    </TooltipHint>
                    <Badge variant="secondary" class="px-1.5 py-px text-[10px]">
                        {{ typeName }}
                    </Badge>
                </span>
            </div>

            <!-- What the CORPUS says, which is the live reading and none of the
                 others: a closed line is the answer, not the ledger. -->
            <p
                v-if="live?.preview"
                class="mt-0.5 truncate text-muted-foreground"
                :class="[open ? 'hidden' : '', live.excluded ? 'opacity-50' : '']"
            >
                <span v-if="live.excluded" class="mr-1 uppercase tracking-wide">
                    {{ t("items.excluded") }} ·
                </span>{{ live.preview }}
            </p>
            <!-- Not indexed is a PROPERTY and not a failure: a layout block is
                 real, addressable and deliberately not a search hit. Unsaid,
                 an empty row here reads as something that went wrong. -->
            <p
                v-else-if="live && !live.indexed"
                class="mt-0.5 text-muted-foreground"
                :class="open ? 'hidden' : ''"
            >
                {{ t("items.notIndexed") }}
            </p>
        </div>

        <div v-if="open" class="grid gap-2 px-3 pb-3 text-xs"
             :style="{ paddingLeft: `${28 + depth * 16}px` }">
            <img
                v-if="hasPicture"
                :src="pictureUrl(item.id, item.type, 512)"
                class="max-h-64 w-auto max-w-full rounded-[6px] border object-contain"
                :alt="heading"
                @error="brokenPicture = true"
            >

            <!-- ONE BOX PER READING: the step that published it, what it says,
                 and the vector made under the same key. Boxed and not listed,
                 because with two of them a loose text over a loose vector
                 cannot say which belongs to which. -->
            <div
                v-for="r in item.readings"
                :key="r.step_key"
                class="overflow-hidden rounded-[6px] border"
                :class="r.live ? 'border-accent-blue/40' : ''"
            >
                <div class="flex items-center gap-1.5 border-b bg-muted/40 px-2 py-1">
                    <span class="min-w-0 flex-1 truncate text-[11px] font-medium">
                        {{ r.step_label || t("items.itemText.unknownStep") }}
                    </span>
                    <Badge
                        v-if="r.live"
                        variant="secondary"
                        class="shrink-0 px-1.5 py-px text-[10px] font-normal"
                    >{{ t("items.itemText.live") }}</Badge>
                    <TooltipHint v-else :text="t('items.itemText.unreadHint')">
                        <Badge
                            variant="outline"
                            class="shrink-0 px-1.5 py-px text-[10px] font-normal"
                        >{{ t("items.itemText.unread") }}</Badge>
                    </TooltipHint>
                    <Badge
                        v-if="r.excluded"
                        variant="outline"
                        class="shrink-0 px-1.5 py-px text-[10px] font-normal"
                    >{{ t("items.excluded") }}</Badge>
                    <!-- The way to THIS step's result: what it stored for this
                         item, its inputs, and the graph marking where it sits.
                         Per box, because a result is a (step, item) pair. -->
                    <TooltipHint
                        v-if="canOpenResult(r)"
                        :text="t('items.openResult')"
                    >
                        <Button
                            size="icon"
                            variant="ghost"
                            class="-my-0.5 size-6 shrink-0"
                            :aria-label="t('items.openResult')"
                            @click.stop="openResult(r)"
                        >
                            <SquareArrowOutUpRight class="size-3" />
                        </Button>
                    </TooltipHint>
                    <!-- Switching it off, for an admin. Not a delete: what is
                         drawn here goes on being drawn, which is how a person
                         sees what they switched off and switches it back. One
                         switch for the reading and its vector. -->
                    <TooltipHint
                        v-if="canSwitch"
                        :text="r.excluded
                            ? t(r.vector ? 'items.includePair' : 'items.include')
                            : t(r.vector ? 'items.excludePair' : 'items.exclude')"
                    >
                        <Button
                            size="icon"
                            variant="ghost"
                            class="-my-0.5 size-6 shrink-0"
                            :disabled="switching !== null"
                            :aria-pressed="r.excluded"
                            :aria-label="r.excluded
                                ? t('items.include') : t('items.exclude')"
                            @click.stop="toggleReading(r)"
                        >
                            <component
                                :is="r.excluded ? EyeOff : Eye"
                                class="size-3"
                            />
                        </Button>
                    </TooltipHint>
                </div>

                <div class="grid gap-1.5 p-2" :class="r.excluded ? 'opacity-50' : ''">
                    <span class="text-[11px] font-medium text-muted-foreground">
                        {{ t("items.text", { n: r.chars.toLocaleString(locale) }) }}
                    </span>
                    <!-- The whole text where it is open, the first words
                         otherwise. Capped in height rather than in characters
                         once it is: a page of a report is a page of text, and
                         it must not push the vectors under it off the screen.
                         -->
                    <p
                        v-if="r.preview"
                        class="whitespace-pre-wrap rounded-[6px] bg-muted/60 px-2 py-1.5 leading-relaxed"
                        :class="r.step_key in whole ? 'max-h-80 overflow-auto' : ''"
                    >
                        <template v-if="r.step_key in whole">
                            {{ whole[r.step_key] }}
                        </template>
                        <template v-else>
                            {{ r.preview }}<template v-if="r.truncated">…</template>
                        </template>
                    </p>
                    <p v-else class="text-muted-foreground">
                        {{ r.indexed ? t("items.noText") : t("items.notIndexed") }}
                    </p>
                    <button
                        v-if="r.preview && (r.truncated || r.step_key in whole)"
                        class="flex items-center gap-1 justify-self-start text-[11px] text-muted-foreground hover:text-foreground"
                        :disabled="fetching !== null"
                        @click.stop="showWhole(r)"
                    >
                        <LoaderCircle
                            v-if="fetching === r.step_key"
                            class="size-3 animate-spin"
                        />
                        <component
                            :is="r.step_key in whole ? ChevronUp : ChevronDown"
                            v-else
                            class="size-3"
                        />
                        {{ r.step_key in whole
                            ? t("items.showLess")
                            : t("items.showFull", {
                                n: r.chars.toLocaleString(locale) }) }}
                    </button>

                    <!-- The vector of exactly this text, inside the box of the
                         reading it is of. What it is NEAR opens on demand; the
                         components themselves stay out, being a debugging view
                         that lives where debugging lives. -->
                    <div v-if="r.vector" class="rounded-[6px] bg-muted/60">
                        <button
                            class="flex w-full min-w-0 items-center gap-1.5 px-2 py-1.5 text-left text-xs disabled:opacity-50"
                            :disabled="!r.vector.node_id"
                            :aria-expanded="vectorKey(r.vector) in near"
                            @click="openNear(r.vector)"
                        >
                            <component
                                :is="vectorKey(r.vector) in near ? ChevronDown : ChevronRight"
                                class="size-3 shrink-0 text-muted-foreground"
                            />
                            <Sigma
                                class="size-3 shrink-0"
                                :class="r.vector.excluded
                                    ? 'text-muted-foreground' : 'text-accent-blue'"
                            />
                            <span class="min-w-0 truncate">
                                {{ t("items.similar", {
                                    step: r.vector.step_label || r.vector.node_id || "",
                                }) }}
                            </span>
                        </button>
                        <div
                            v-if="vectorKey(r.vector) in near"
                            class="border-border/60 border-t px-2 py-1.5"
                        >
                            <VectorNeighbors
                                :info="near[vectorKey(r.vector)] ?? null"
                                :can-open="canReveal"
                                :open-hint="t('items.revealNeighbor')"
                                @open="revealNeighbor"
                            />
                        </div>
                    </div>
                </div>
            </div>
            <p v-if="!item.readings.length" class="text-muted-foreground">
                {{ t("items.noItemText") }}
            </p>

            <!-- What belongs to no reading: a picture's visual embedding, and
                 any key that published nothing. Its own switch, because it is
                 its own answer. -->
            <div
                v-for="v in item.vectors"
                :key="vectorKey(v)"
                class="rounded-[6px] bg-muted/60"
            >
                <div class="flex items-center gap-1.5 pr-1">
                <button
                    class="flex min-w-0 flex-1 items-center gap-1.5 px-2 py-1.5 text-left text-xs disabled:opacity-50"
                    :disabled="!v.node_id"
                    :aria-expanded="vectorKey(v) in near"
                    @click="openNear(v)"
                >
                    <component
                        :is="vectorKey(v) in near ? ChevronDown : ChevronRight"
                        class="size-3 shrink-0 text-muted-foreground"
                    />
                    <Sigma
                        class="size-3 shrink-0"
                        :class="v.excluded
                            ? 'text-muted-foreground'
                            : v.channel === 'visual'
                              ? 'text-accent-amber-ink' : 'text-accent-blue'"
                    />
                    <span class="min-w-0 truncate" :class="v.excluded ? 'opacity-60' : ''">
                        {{ t("items.similar", {
                            step: v.step_label || v.node_id
                                || t("items.itemText.unknownStep"),
                        }) }}
                    </span>
                </button>
                <Badge
                    v-if="v.excluded"
                    variant="outline"
                    class="shrink-0 px-1.5 py-px text-[10px] font-normal"
                >{{ t("items.excluded") }}</Badge>
                <TooltipHint
                    v-if="canOpenResult(v)"
                    :text="t('items.openResult')"
                >
                    <Button
                        size="icon"
                        variant="ghost"
                        class="size-6 shrink-0"
                        :aria-label="t('items.openResult')"
                        @click.stop="openResult(v)"
                    >
                        <SquareArrowOutUpRight class="size-3" />
                    </Button>
                </TooltipHint>
                <TooltipHint
                    v-if="canSwitch"
                    :text="v.excluded ? t('items.include') : t('items.exclude')"
                >
                    <Button
                        size="icon"
                        variant="ghost"
                        class="size-6 shrink-0"
                        :disabled="switching !== null"
                        :aria-pressed="v.excluded"
                        :aria-label="v.excluded
                            ? t('items.include') : t('items.exclude')"
                        @click.stop="toggleVector(v)"
                    >
                        <component :is="v.excluded ? EyeOff : Eye" class="size-3" />
                    </Button>
                </TooltipHint>
                </div>
                <div
                    v-if="vectorKey(v) in near"
                    class="border-border/60 border-t px-2 py-1.5"
                >
                    <VectorNeighbors
                        :info="near[vectorKey(v)] ?? null"
                        :can-open="canReveal"
                        :open-hint="t('items.revealNeighbor')"
                        @open="revealNeighbor"
                    />
                </div>
            </div>

        </div>

        <ul v-if="item.children.length" class="divide-y border-t">
            <ItemRow
                v-for="child in item.children"
                :key="`${child.type}:${child.id}`"
                :item="child"
                :depth="depth + 1"
                :run-id="runId"
                :reveal-path="revealPath"
                :reveal-key="revealKey"
            />
        </ul>
    </li>
</template>

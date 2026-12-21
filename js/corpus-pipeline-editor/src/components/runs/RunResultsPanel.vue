<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ArrowLeft, LoaderCircle, RotateCcw, Search } from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import { TooltipHint } from "../../ui/tooltip";
import { Input } from "../../ui/input";
import { ScrollArea } from "../../ui/scroll-area";
import { useEditorHost } from "../../host";
import { useRunsStore } from "../../stores/runs";
import type { RunNode, StepResultItem, StepResults } from "../../lib/runs";
import { pictureUrl, targetKindOf } from "../../lib/contentTypes";
import { useNodeLabel } from "../../lib/useNodeLabel";

/**
 * What one step actually produced, item by item — a page of the sidebar, not a
 * fold-out of the step panel.
 *
 * It was a section that expanded in place: a search field, a paged list and a
 * dialog over the canvas for whichever row was clicked. Three things at once
 * in a 384 px column, with the graph — the thing all of this is about —
 * covered by the dialog exactly while a person was reading the result it
 * belongs to. So results are a sub-page: the step panel keeps one button, this
 * takes the whole column, and the arrow goes back to the step.
 *
 * Recompute lives here rather than on the step panel because it is about these
 * rows: it throws them away so the scheduler computes them again.
 */
const props = defineProps<{
    pipelineId: number;
    /** The RUN whose graph is on screen — its step keys are what is read. */
    runId?: number | null;
    node: RunNode;
}>();
const emit = defineEmits<{
    (e: "back"): void;
    (e: "open", item: { kind: string; id: number }): void;
}>();

const { t, locale } = useI18n();
const { user } = useEditorHost();
const store = useRunsStore();
const { stepTitle } = useNodeLabel();

const title = computed(() => stepTitle(props.node));

/** WHAT this step works on, resolved — `input_type` is a FACET for half the
 *  catalogue and names a question rather than a thing. */
const artefact = computed(() => props.node.item_type || props.node.input_type);
const results = ref<StepResults | null>(null);
const loading = ref(false);
const query = ref("");
const brokenThumbs = ref(new Set<number>());

/* Recompute: throw the step's stored results away so they are computed again
 * (admin) — armed with a second click, because it deliberately deletes DONE
 * work. The route for results that are done but wrong. */
const recomputeArmed = ref(false);
const recomputing = ref(false);

function n(value: number): string {
    return value.toLocaleString(locale.value);
}

async function load(offset = 0): Promise<void> {
    loading.value = true;
    try {
        results.value = (await store.loadResults(
            props.pipelineId, props.node.node_id, offset,
            query.value, props.runId)) ?? null;
    } finally {
        loading.value = false;
    }
}

watch(() => [props.pipelineId, props.node.node_id, props.runId].join("|"), () => {
    results.value = null;
    query.value = "";
    recomputeArmed.value = false;
    void load();
}, { immediate: true });

function open(item: StepResultItem): void {
    // The stored discriminator, not the type id — for the three built-ins the
    // rows carry `document` / `page` / `figure` and always will.
    emit("open", {
        kind: targetKindOf(store.byContentType[artefact.value], artefact.value),
        id: item.target_id,
    });
}

/** One line summarising a result item's stored output. */
function outputPreview(item: StepResultItem): string {
    const out = item.output;
    if (!out) return "";
    if (out.kind === "attributes") {
        // The field ids, which is what the rest of this surface calls them:
        // an attribute step's parameters name fields by id too.
        return (out.fields ?? [])
            .map((f) => `${f.field}: ${f.values.join(", ")}`).join(" · ");
    }
    if (out.kind === "outcome") return out.outcome ?? "";
    if (out.kind === "detect") {
        return t("runs.trace.detectCount", { n: n(out.figures ?? 0) });
    }
    if (out.kind === "vector") {
        return t("runs.vector.line", { dim: n(out.dim ?? 0),
                                       model: out.model ?? "?" });
    }
    if (out.kind === "vector_set") {
        return t("runs.trace.vectorSetLine", { n: n(out.count ?? 0) });
    }
    if (out.kind === "semantics") {
        return t("runs.trace.semanticsLine", { links: n(out.links ?? 0),
                                               units: n(out.units ?? 0) });
    }
    if (out.kind === "docgraph") {
        return t("runs.trace.docgraphLine", { sections: n(out.sections ?? 0),
                                              units: n(out.units ?? 0),
                                              links: n(out.links ?? 0) });
    }
    if (out.kind === "rendition") {
        return t("runs.trace.renditionLine",
                 { kind: out.rendition ?? "?", note: out.note ?? "" }).trim();
    }
    return out.text ?? "";
}

async function recomputeAll(): Promise<void> {
    if (!recomputeArmed.value) {
        recomputeArmed.value = true;
        return;
    }
    recomputing.value = true;
    try {
        const out = await store.recompute(props.pipelineId, props.node.node_id,
                                          { everything: true }, props.runId);
        if (out) void load();
    } finally {
        recomputing.value = false;
        recomputeArmed.value = false;
    }
}
</script>

<template>
    <div class="flex h-full min-h-0 flex-col">
        <header class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <TooltipButton
                size="icon-sm"
                variant="ghost"
                class="-ml-1 shrink-0"
                :tooltip="t('runs.results.back')"
                @click="emit('back')"
            >
                <ArrowLeft />
            </TooltipButton>
            <div class="min-w-0 flex-1">
                <h2 class="truncate text-sm font-semibold">
                    {{ t("runs.results.title") }}
                    <span v-if="results" class="tabular-nums text-muted-foreground">
                        ({{ n(results.total) }})
                    </span>
                </h2>
                <p class="truncate text-xs text-muted-foreground">{{ title }}</p>
            </div>
            <TooltipHint
                v-if="user?.isAdmin && node.done > 0"
                :text="t('runs.recompute.hint')"
            >
                <Button
                    size="sm"
                    :variant="recomputeArmed ? 'destructive' : 'ghost'"
                    class="h-7 shrink-0"
                    :disabled="recomputing"
                    @click="recomputeAll"
                >
                    <RotateCcw class="size-3.5" />
                    {{ recomputeArmed
                        ? t("runs.recompute.confirm", { n: n(node.done) })
                        : t("runs.recompute.action") }}
                </Button>
            </TooltipHint>
        </header>

        <div class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <div class="relative min-w-0 flex-1">
                <Search class="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                <Input
                    v-model="query"
                    class="h-8 pl-7 text-xs"
                    :placeholder="t('runs.results.search')"
                    :aria-label="t('runs.results.search')"
                    @keydown.enter="load()"
                />
            </div>
            <Button size="sm" variant="outline" class="h-8" @click="load()">
                {{ t("runs.results.apply") }}
            </Button>
        </div>

        <ScrollArea class="min-h-0 flex-1">
            <p v-if="loading && !results" class="flex items-center gap-2 px-3 py-3 text-xs text-muted-foreground">
                <LoaderCircle class="size-3.5 animate-spin" />
                {{ t("runs.results.loading") }}
            </p>
            <p v-else-if="results && !results.items.length" class="px-3 py-3 text-xs text-muted-foreground">
                {{ t("runs.results.empty") }}
            </p>
            <ul v-else-if="results" class="divide-y">
                <li v-for="item in results.items" :key="`${item.target_id}`">
                    <TooltipHint :text="t('runs.results.openTrace')" align="start">
                    <button
                        class="flex w-full items-start gap-2 px-3 py-1.5 text-left hover:bg-muted/40"
                        @click="open(item)"
                    >
                        <img
                            v-if="item.figure_id && item.item_type && !brokenThumbs.has(item.figure_id)"
                            :src="`${pictureUrl(item.figure_id, item.item_type, 72)}`"
                            class="mt-0.5 size-9 shrink-0 rounded-[4px] border object-cover"
                            :alt="item.filename ?? ''"
                            loading="lazy"
                            @error="brokenThumbs = new Set(brokenThumbs).add(item.figure_id!)"
                        />
                        <span class="min-w-0 flex-1">
                            <span class="flex items-baseline gap-1 text-xs">
                                <span class="min-w-0 truncate">
                                    {{ item.filename || t("runs.errors.unknownItem") }}
                                </span>
                                <span v-if="item.place" class="shrink-0 tabular-nums text-muted-foreground">
                                    {{ item.place }}
                                </span>
                            </span>
                            <span class="block truncate text-[11px] text-muted-foreground">
                                {{ outputPreview(item) }}
                            </span>
                        </span>
                    </button>
                    </TooltipHint>
                </li>
            </ul>
        </ScrollArea>

        <div
            v-if="results && results.total > results.limit"
            class="flex shrink-0 items-center justify-between gap-2 border-t px-3 py-2 text-xs"
        >
            <Button
                size="sm"
                variant="ghost"
                class="h-7"
                :disabled="results.offset <= 0 || loading"
                @click="load(Math.max(0, results.offset - results.limit))"
            >
                {{ t("runs.results.prev") }}
            </Button>
            <span class="tabular-nums text-muted-foreground">
                {{ t("runs.results.pageOf", {
                    from: n(results.offset + 1),
                    to: n(Math.min(results.offset + results.limit, results.total)),
                    total: n(results.total) }) }}
            </span>
            <Button
                size="sm"
                variant="ghost"
                class="h-7"
                :disabled="results.offset + results.limit >= results.total || loading"
                @click="load(results.offset + results.limit)"
            >
                {{ t("runs.results.next") }}
            </Button>
        </div>
    </div>
</template>

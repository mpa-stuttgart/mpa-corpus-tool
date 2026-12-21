<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { LoaderCircle } from "@lucide/vue";
import { ScrollArea } from "../../ui/scroll-area";
import { Button } from "../../ui/button";
import { useRunsStore } from "../../stores/runs";
import { fileHref, type StepOutput, type TraceStep, type VectorInfo } from "../../lib/runs";
import { pictureUrl } from "../../lib/contentTypes";
import { apiUrl } from "../../lib/apiUrl";

/**
 * One step's real data, rendered: the INPUT the step read (page texts, the
 * context slice, the upstream statement, the exact string an embedding
 * hashed) and the OUTPUT it stored — in full, never a paraphrase. For
 * embedding steps the stored vector itself opens: components, norm, and the
 * nearest neighbours in the same set.
 *
 * Shared between the item trace dialog (runs view) and the real example on an
 * editor card's inspector — the two places must never drift apart in what
 * they call "the stored result".
 */
const props = defineProps<{
    pipelineId: number;
    /** The RUN whose graph is on screen — its step keys are the ones every
     *  fetch below has to read. Null while the pipeline has never been started
     *  and the draft is drawn. */
    runId?: number | null;
    step: TraceStep;
}>();

const { t, te, locale } = useI18n();
const store = useRunsStore();

/** The step's vector, once opened; null = loading, undefined = closed. */
const vector = ref<VectorInfo | null | undefined>(undefined);
const fullValues = ref(false);
const brokenCrops = ref(new Set<number>());
/* A picture is DRAWN on demand for most types (`ContentType.visual`), so the
 * request can fail where the reading succeeded — the plugin that draws it is
 * down, the file is gone. Said, rather than left as a broken image: this panel
 * is open because something went wrong, and a second silent failure inside it
 * is the last thing it should add. */
const brokenImage = ref(false);

async function openVector(full = false): Promise<void> {
    vector.value = null;
    if (full) fullValues.value = true;
    const info = await store.loadVector(
        props.pipelineId, props.step.node_id, props.step.target_id, full,
        props.runId);
    vector.value = info ?? null;
}

function outputTitle(output: StepOutput): string {
    const key = `runs.trace.output.${output.kind}`;
    return te(key) ? t(key) : output.kind;
}

function n(value: number): string {
    return value.toLocaleString(locale.value);
}

/** The verdict/outcome ports reuse the pipeline port names. */
function portLabel(port: string): string {
    const key = `pipeline.port.${port}`;
    return te(key) ? t(key) : port;
}
</script>

<template>
    <!-- `wrap-anywhere` because nothing in here is text this interface wrote:
         report file names, prompts, model answers. One unbreakable token is
         enough to push a grid track wider than the panel it sits in, and both
         places this is shown from — the inspector column and the trace dialog
         — clip what sticks out with nothing to scroll sideways. -->
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 wrap-anywhere">
        <p v-if="step.error" class="text-xs text-destructive">
            {{ step.error }}
        </p>

        <!-- Input: what the step read. -->
        <div v-if="step.input" class="grid grid-cols-[minmax(0,1fr)] gap-2">
            <!-- The input is rebuilt live — with the step's own helpers, so
                 that what is shown is the real one — which means rebuilding it
                 can fail: a plugin that is gone, a file that has moved. The
                 route says so instead of raising, and this said nothing at
                 all, so the failure looked like a step with no input. -->
            <p v-if="step.input.error" class="text-[11px] text-accent-amber-ink">
                {{ t("runs.trace.input.rebuildFailed", { error: step.input.error }) }}
            </p>
            <template v-if="step.input.pages?.length">
                <p class="text-[11px] font-medium text-muted-foreground">
                    {{ t("runs.trace.inputPages") }}
                </p>
                <div
                    v-for="p in step.input.pages"
                    :key="p.place"
                    class="rounded-[6px] border bg-muted/30 p-2"
                >
                    <p class="pb-1 text-[10px] text-muted-foreground">
                        {{ p.place }}
                    </p>
                    <ScrollArea class="max-h-40">
                        <pre class="whitespace-pre-wrap text-[11px] leading-relaxed">{{ p.text }}</pre>
                    </ScrollArea>
                </div>
            </template>
            <template
                v-for="field in (['context', 'previous', 'structure', 'embedded_text', 'prompt', 'compare_prompt'] as const)"
                :key="field"
            >
                <div v-if="step.input[field]" class="grid gap-1">
                    <p class="text-[11px] font-medium text-muted-foreground">
                        {{ t(`runs.trace.input.${field}`) }}
                    </p>
                    <ScrollArea class="max-h-40 rounded-[6px] border bg-muted/30">
                        <pre class="whitespace-pre-wrap p-2 text-[11px] leading-relaxed">{{ step.input[field] }}</pre>
                    </ScrollArea>
                </div>
            </template>
            <!-- A step whose code is in another process. What it read is the
                 REQUEST, so that is what is shown — the host's own payload,
                 verbatim. -->
            <template v-if="step.input.payload">
                <p class="text-[11px] font-medium text-muted-foreground">
                    {{ t("runs.trace.input.payload", { plugin: step.input.plugin ?? "" }) }}
                </p>
                <ScrollArea class="max-h-56 rounded-[6px] border bg-muted/30">
                    <pre class="whitespace-pre-wrap p-2 font-mono text-[10px] leading-relaxed">{{ JSON.stringify(step.input.payload, null, 2) }}</pre>
                </ScrollArea>
            </template>
            <template v-if="step.input.params">
                <p class="text-[11px] font-medium text-muted-foreground">
                    {{ t("runs.trace.input.params") }}
                </p>
                <ScrollArea class="max-h-40 rounded-[6px] border bg-muted/30">
                    <pre class="whitespace-pre-wrap p-2 font-mono text-[10px] leading-relaxed">{{ JSON.stringify(step.input.params, null, 2) }}</pre>
                </ScrollArea>
            </template>

            <!-- The picture the step was handed — the pixels the model saw.
                 The caption stays: an image on its own does not say which
                 report page it is. -->
            <p v-if="step.input.page_image" class="text-[11px] text-muted-foreground">
                {{ t("runs.trace.input.page_image", { at: step.input.page_image }) }}
            </p>
            <!-- Under the heading "real example" an unlabeled picture reads as
                 the step's OUTPUT — say that it is what the step was fed. -->
            <p
                v-else-if="step.input.image_url"
                class="text-[11px] text-muted-foreground"
            >
                {{ t("runs.trace.input.image") }}
            </p>
            <img
                v-if="step.input.image_url && !brokenImage"
                :src="apiUrl(step.input.image_url)"
                class="max-h-72 w-fit max-w-full rounded-[6px] border object-contain"
                alt=""
                loading="lazy"
                @error="brokenImage = true"
            />
            <p
                v-else-if="step.input.image_url"
                class="text-[11px] text-muted-foreground"
            >
                {{ t("runs.trace.input.imageGone") }}
            </p>
        </div>

        <!-- Output: what the step stored. -->
        <div v-if="step.output" class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
            <p class="text-[11px] font-medium text-muted-foreground">
                {{ outputTitle(step.output) }}
                <template v-if="step.output.role">
                    · {{ t(`runs.review.role.${step.output.role}`) }}
                </template>
                <template v-if="step.output.verdict">
                    · {{ portLabel(step.output.verdict) }}
                </template>
                <template v-if="step.output.outcome">
                    · {{ portLabel(step.output.outcome) }}
                </template>
                <template v-if="step.output.ms">
                    · {{ (step.output.ms / 1000).toFixed(1) }} s
                </template>
            </p>

            <p
                v-if="step.output.kind === 'detect'"
                class="text-[11px] text-muted-foreground"
            >
                {{ t("runs.trace.detectCount", { n: n(step.output.figures ?? 0) }) }}
            </p>

            <!-- The detections themselves: crop, kind and caption — what a
                 person needs to judge the geometry thresholds. -->
            <ul
                v-if="step.output.detected?.length"
                class="grid gap-1.5"
            >
                <li
                    v-for="d in step.output.detected"
                    :key="d.figure_id"
                    class="flex items-start gap-2 rounded-[6px] border p-1.5"
                >
                    <img
                        v-if="!brokenCrops.has(d.figure_id)"
                        :src="`${pictureUrl(d.figure_id, d.item_type)}`"
                        class="max-h-20 max-w-28 shrink-0 rounded-[4px] border object-contain"
                        :alt="d.caption ?? ''"
                        loading="lazy"
                        @error="brokenCrops = new Set(brokenCrops).add(d.figure_id)"
                    />
                    <span class="min-w-0 flex-1 text-[11px]">
                        <span class="block text-muted-foreground">
                            {{ t(`runs.review.kind.${d.figure_kind === "table" ? "table" : "figure"}`) }}
                            <template v-if="d.ref_no"> · {{ d.ref_no }}</template>
                        </span>
                        <span v-if="d.caption" class="block leading-snug">
                            {{ d.caption }}
                        </span>
                    </span>
                </li>
            </ul>

            <ScrollArea v-if="step.output.text" class="max-h-64 rounded-[6px] border">
                <pre
                    class="whitespace-pre-wrap p-2 text-[11px] leading-relaxed"
                >{{ step.output.text }}</pre>
            </ScrollArea>

            <div
                v-if="step.output.kind === 'attributes'"
                class="grid gap-1 rounded-[6px] border p-2 text-[11px]"
            >
                <p v-for="f in (step.output.fields ?? [])" :key="f.field">
                    <span class="text-muted-foreground">{{ f.field }}:</span>
                    {{ f.values.join(", ") }}
                </p>
                <p
                    v-if="!(step.output.fields ?? []).length"
                    class="text-muted-foreground"
                >{{ t("runs.trace.attributes.none") }}</p>
                <p v-if="step.output.source_parts" class="text-muted-foreground">
                    {{ t("runs.trace.attributes.sourceParts", { parts: step.output.source_parts }) }}
                </p>
            </div>

            <p
                v-if="step.output.comparison"
                class="rounded-[6px] border bg-muted/30 p-2 text-[11px]"
            >
                {{ step.output.comparison }}
            </p>

            <ScrollArea
                v-if="step.output.kind === 'outcome' && step.output.detail && Object.keys(step.output.detail).length"
                class="max-h-40 rounded-[6px] border bg-muted/30"
            >
                <pre
                    class="whitespace-pre-wrap p-2 text-[11px]"
                >{{ JSON.stringify(step.output.detail, null, 2) }}</pre>
            </ScrollArea>

            <!-- Embedding step: the vector itself opens. -->
            <template v-if="step.output.kind === 'vector'">
                <p class="text-[11px] text-muted-foreground">
                    {{ t("runs.vector.line", {
                        dim: n(step.output.dim ?? 0),
                        model: step.output.model ?? "?" }) }}
                </p>
                <Button
                    v-if="vector === undefined"
                    size="sm"
                    variant="outline"
                    class="justify-self-start"
                    @click="openVector()"
                >
                    {{ t("runs.vector.open") }}
                </Button>
                <LoaderCircle
                    v-else-if="vector === null"
                    class="size-4 animate-spin text-muted-foreground"
                />
                <div
                    v-else
                    class="grid gap-2 rounded-[6px] border p-2 text-[11px]"
                >
                    <p class="tabular-nums text-muted-foreground">
                        {{ t("runs.vector.stats", {
                            norm: vector.norm,
                            min: vector.min,
                            max: vector.max,
                        }) }}
                    </p>
                    <div v-if="vector.embedded_text" class="grid gap-1">
                        <p class="font-medium text-muted-foreground">
                            {{ t("runs.vector.embeddedText") }}
                        </p>
                        <ScrollArea class="max-h-32 rounded-[4px] bg-muted/30">
                            <pre class="whitespace-pre-wrap p-1.5">{{ vector.embedded_text }}</pre>
                        </ScrollArea>
                    </div>
                    <div class="grid gap-1">
                        <p class="font-medium text-muted-foreground">
                            {{ t("runs.vector.values", {
                                shown: n(vector.values_shown),
                                dim: n(vector.dim) }) }}
                        </p>
                        <!-- The components as numbers — a vector one can
                             actually read, not a picture of one. -->
                        <ScrollArea class="max-h-40 rounded-[4px] bg-muted/30">
                            <div class="p-1.5 font-mono text-[10px] leading-relaxed">
                                {{ vector.values.map((v) => v.toFixed(4)).join("  ") }}
                            </div>
                        </ScrollArea>
                        <Button
                            v-if="!fullValues && vector.values_shown < vector.dim"
                            size="sm"
                            variant="ghost"
                            class="justify-self-start"
                            @click="openVector(true)"
                        >
                            {{ t("runs.vector.showAll", { dim: n(vector.dim) }) }}
                        </Button>
                    </div>
                    <div
                        v-if="vector.neighbors.length"
                        class="grid gap-1"
                    >
                        <p class="font-medium text-muted-foreground">
                            {{ t("runs.vector.neighbors") }}
                        </p>
                        <ul class="divide-y rounded-[4px] border">
                            <li
                                v-for="nb in vector.neighbors"
                                :key="nb.target_id"
                                class="flex items-start gap-2 p-1.5"
                            >
                                <span class="w-12 shrink-0 tabular-nums text-muted-foreground">
                                    {{ nb.score.toFixed(3) }}
                                </span>
                                <span class="min-w-0 flex-1">
                                    <a
                                        v-if="nb.filename"
                                        :href="fileHref(nb.doc_id) ?? undefined"
                                        target="_blank"
                                        rel="noopener"
                                        class="text-accent-blue hover:underline"
                                    >
                                        {{ nb.place
                                            ? t("runs.errors.at", { file: nb.filename, place: nb.place })
                                            : nb.filename }}
                                    </a>
                                    <span v-if="nb.preview" class="block text-muted-foreground">
                                        {{ nb.preview }}
                                    </span>
                                </span>
                            </li>
                        </ul>
                    </div>
                </div>
            </template>
        </div>

        <p
            v-else-if="step.status === 'open'"
            class="text-[11px] text-muted-foreground"
        >
            {{ t("runs.trace.noResult") }}
        </p>
    </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { TriangleAlert } from "@lucide/vue";
import { Checkbox } from "../../ui/checkbox";
import { Input } from "../../ui/input";
import { Label } from "../../ui/label";
import { Textarea } from "../../ui/textarea";
import { ScrollThumb } from "../../ui/scroll-area";
import {
    Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger,
} from "../../ui/select";
import ParamRows from "./ParamRows.vue";
import { usePipelineStore, type NodeParamSpec } from "../../stores/pipelines";
import { groupModels } from "../../lib/models";
import { useEditorHost } from "../../host";

/**
 * One parameter of a step, drawn from what the registry says it IS.
 *
 * Its own component because the form has more than one place to draw a
 * parameter in — the open list, and every fold beneath it (`Param.section`) —
 * and a second copy of this markup is where the two would start disagreeing
 * about what a boolean or a model slot looks like.
 */
const props = defineProps<{
    name: string;
    spec: NodeParamSpec;
    modelValue: unknown;
}>();

const emit = defineEmits<{ (e: "update:modelValue", value: unknown): void }>();

const { t, te } = useI18n();

const {
    models, embeddingModels, visionModels, withheld, defaultModel,
    loading: modelsLoading, error: modelsError, load: loadModels,
} = useEditorHost().models();

/** The host's microphone, when it offers one: a prompt is prose, and spoken
 *  words join what is written at its end, as in every other field. */
const dictation = useEditorHost().dictation;
const dictationError = ref<string | null>(null);
function acceptDictation(words: string): void {
    if (!dictation) return;
    set(dictation.append(String(props.modelValue ?? ""), words));
}

// The model dropdowns offer what the GPU orchestrator offers — that needs the
// catalog actually fetched. The composable's shared state keeps the remount
// on every node selection from asking the orchestrator again.
onMounted(() => {
    void loadModels();
});

/** The prompt box draws its own scrollbar (see ScrollThumb), which needs the
 *  element. One per component, because there is one textarea in it. */
const box = ref<HTMLElement | null>(null);
function keepBox(el: unknown): void {
    box.value = ((el as { $el?: HTMLElement } | null)?.$el ?? null) as HTMLElement | null;
}

const label = computed(() => {
    const key = `pipeline.param.${props.name}`;
    return te(key) ? t(key) : props.name;
});

/** A sentence under the label, for a parameter whose label cannot say what
 *  it does (`pipeline.paramNote.<name>`); none for most. */
const note = computed(() => {
    const key = `pipeline.paramNote.${props.name}`;
    return te(key) ? t(key) : "";
});

const isModelType = computed(() =>
    props.spec.type === "model" || props.spec.type === "vision_model"
    || props.spec.type === "embed_model");

const pipelineStore = usePipelineStore();
/** A tag may stand in a chat or vision slot, never an embedding one: a vector
 *  space moved without recomputing would mix two (`mpa_corpus.model_tags`). */
const takesTags = computed(() =>
    props.spec.type === "model" || props.spec.type === "vision_model");
const tagOptions = computed(() => takesTags.value
    ? Object.entries(pipelineStore.modelTags)
        .map(([name, model]) => ({ value: pipelineStore.tagPrefix + name, model }))
        .sort((a, b) => a.value.localeCompare(b.value))
    : []);
const isTag = computed(() =>
    String(props.modelValue ?? "").startsWith(pipelineStore.tagPrefix));
if (takesTags.value) void pipelineStore.loadModelTags();

const options = computed(() => {
    if (props.spec.type === "vision_model") return visionModels.value;
    if (props.spec.type === "embed_model") return embeddingModels.value;
    if (props.spec.type === "model") return models.value;
    return [];
});

/** The slot's candidates as the two groups every picker draws: the models the
 *  pipelines run on, then the rest of the store (see groupModels). */
const groups = computed(() => groupModels(options.value, defaultModel.value));

/** The configured model is not in the orchestrator's catalog — a warning, not a
 *  veto: a pipeline may legitimately name a model before it is provisioned.
 *  Silent while the catalog is loading or unreachable (nothing is known), and
 *  for a model the catalog holds and the installation's offer only hides. */
const modelMissing = computed(() => {
    if (isTag.value) return !tagOptions.value.some((o) => o.value === props.modelValue);
    if (modelsLoading.value || modelsError.value) return false;
    if (!options.value.length) return false;
    const current = String(props.modelValue ?? "");
    return current !== "" && !options.value.some((m) => m.name === current)
        && !(withheld?.value ?? []).includes(current);
});

function set(value: unknown): void {
    emit("update:modelValue", value);
}
</script>

<template>
    <div class="grid gap-1.5">
        <Label class="text-xs text-muted-foreground">{{ label }}</Label>
        <p v-if="note" class="text-xs text-muted-foreground/80" data-param-note>{{ note }}</p>

        <template v-if="isModelType">
            <Select
                :model-value="String(modelValue ?? '')"
                @update:model-value="set(String($event))"
            >
                <!-- Named by the parameter it sets — the <Label> above cannot
                     name a combobox, and every slot in this panel would
                     otherwise read the same. -->
                <SelectTrigger size="sm" class="w-full gap-1.5" :aria-label="label">
                    <TriangleAlert
                        v-if="modelMissing"
                        class="size-3.5 shrink-0 text-accent-amber-ink"
                        :aria-label="t('pipeline.inspector.modelMissing')"
                    />
                    <span class="truncate">{{ modelValue }}</span>
                </SelectTrigger>
                <SelectContent>
                    <!-- A model the orchestrator does not currently offer must
                         stay selectable: the pipeline may legitimately name
                         one that is not provisioned yet. -->
                    <SelectItem
                        v-if="!options.some((m) => m.name === modelValue)
                            && !tagOptions.some((o) => o.value === modelValue)"
                        :value="String(modelValue ?? '')"
                    >
                        <span class="flex flex-col">
                            <span>{{ modelValue }}</span>
                            <span v-if="modelMissing" class="text-xs text-muted-foreground">
                                {{ t("pipeline.inspector.modelMissing") }}
                            </span>
                        </span>
                    </SelectItem>
                    <!-- Tags first: a step that names one follows it, and
                         moving the tag recomputes nothing. -->
                    <SelectGroup v-if="tagOptions.length">
                        <SelectLabel>{{ t("pipeline.tags.group") }}</SelectLabel>
                        <SelectItem v-for="o in tagOptions" :key="o.value" :value="o.value">
                            <span class="flex flex-col">
                                <span>{{ o.value }}</span>
                                <span class="text-xs text-muted-foreground">
                                    {{ t("pipeline.tags.pointsAt", { model: o.model }) }}
                                </span>
                            </span>
                        </SelectItem>
                    </SelectGroup>
                    <SelectGroup v-for="g in groups" :key="g.key">
                        <SelectLabel v-if="groups.length > 1">
                            {{ t(`settings.llm.group.${g.key}`) }}
                        </SelectLabel>
                        <SelectItem v-for="m in g.models" :key="m.name" :value="m.name">
                            <span class="flex flex-col">
                                <span>{{ m.name }}</span>
                                <span class="text-xs text-muted-foreground">
                                    {{ m.loaded ? t("settings.llm.loaded") : t("settings.llm.cold") }}
                                    <template v-if="m.size_gb"> · {{ m.size_gb }} GB</template>
                                    <template v-if="m.hint"> · {{ m.hint }}</template>
                                </span>
                            </span>
                        </SelectItem>
                    </SelectGroup>
                </SelectContent>
            </Select>
            <!-- Where the list comes from is visible, and so is its absence —
                 an empty dropdown must never look like "there are no models". -->
            <p v-if="modelsLoading" class="text-xs text-muted-foreground">
                {{ t("settings.llm.loading") }}
            </p>
            <p v-else-if="modelsError" class="text-xs text-muted-foreground">
                {{ t("settings.llm.error") }}
            </p>
        </template>

        <template v-else-if="spec.type === 'prompt'">
            <div class="group/scroll relative">
                <Textarea
                    :ref="keepBox"
                    :model-value="modelValue as string"
                    rows="12"
                    class="font-mono text-xs leading-relaxed md:text-xs"
                    :class="dictation ? 'pr-10' : undefined"
                    @update:model-value="set(String($event))"
                />
                <component
                    :is="dictation.button"
                    v-if="dictation"
                    v-model:error="dictationError"
                    class="absolute top-1.5 right-3"
                    data-prompt-dictation
                    @text="acceptDictation"
                />
                <ScrollThumb :target="box" />
            </div>
            <p v-if="dictationError" class="text-xs text-destructive">{{ dictationError }}</p>
            <p v-if="spec.placeholders.length" class="text-xs text-muted-foreground">
                {{ t("pipeline.inspector.placeholders") }}
                <code
                    v-for="ph in spec.placeholders"
                    :key="ph"
                    class="mr-1 rounded-[4px] bg-muted px-1 py-px"
                >{{ "{" + ph + "}" }}</code>
            </p>
        </template>

        <!-- Fixed choice set from the node schema (e.g. the paddle engine).
             The identifiers are shown verbatim — they are technical values,
             like outcome ids. -->
        <Select
            v-else-if="spec.type === 'select'"
            :model-value="String(modelValue ?? '')"
            @update:model-value="set(String($event))"
        >
            <SelectTrigger size="sm" class="w-full" :aria-label="label">
                <span class="truncate">{{ modelValue }}</span>
            </SelectTrigger>
            <SelectContent>
                <SelectItem v-for="opt in spec.options" :key="opt" :value="opt">
                    {{ opt }}
                </SelectItem>
            </SelectContent>
        </Select>

        <Checkbox
            v-else-if="spec.type === 'bool'"
            :model-value="modelValue as boolean"
            class="justify-self-start"
            :aria-label="label"
            @update:model-value="set(Boolean($event))"
        />

        <Input
            v-else-if="spec.type === 'int' || spec.type === 'float'"
            type="number"
            class="tabular-nums"
            :model-value="modelValue as number"
            :min="spec.minimum ?? undefined"
            :max="spec.maximum ?? undefined"
            :step="spec.type === 'float' ? 'any' : 1"
            @update:model-value="set(Number($event))"
        />

        <!-- A list-shaped parameter: rules, patterns, a mapping. The headings
             come from the schema and so does the shape of each cell, so this
             renders one a plugin invented too. -->
        <ParamRows
            v-else-if="(spec.columns ?? []).length"
            :model-value="modelValue"
            :columns="spec.columns ?? []"
            :cells="spec.cells"
            :param="name"
            @update:model-value="set($event)"
        />

        <Input
            v-else
            :model-value="modelValue as string"
            @update:model-value="set(String($event))"
        />
    </div>
</template>

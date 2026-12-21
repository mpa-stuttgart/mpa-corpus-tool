<script setup lang="ts">
import { computed, onMounted, ref, useTemplateRef, watch } from "vue";
import { unrefElement } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { BrainCircuit, TriangleAlert } from "@lucide/vue";
import {
    Select,
    SelectContent,
    SelectGroup,
    SelectItem,
    SelectLabel,
    SelectSeparator,
    SelectTrigger,
} from "@/components/ui/select";
import { groupModels, resolveModel, useModels } from "@/composables/useModels";
import { useSettingsStore } from "@/stores/settings";
import ModelOption from "@/components/agent/ModelOption.vue";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/**
 * The composer's LLM picker (`GET /api/models`). Defaults to the settings-store
 * default model, falling back to the backend's suggested default. `loaded`
 * (warm) and `hint` (e.g. too large for VRAM) surface as item captions and a
 * warning marker on the trigger (spec step 6).

 *
 * The house's models only, and nothing but models: a swarm is started by
 * the composer's own button (2026-10-14, "A swarm starts only at the button"),
 * not by a line in this menu and not by a model that decides for itself.
 */
const model = defineModel<string>({ default: "" });

function onPick(value: unknown) {
    model.value = String(value ?? "");
}

const { t } = useI18n();
const settings = useSettingsStore();
const { models, defaultModel, loading, error, reason, ollamaAwake, load } = useModels();

onMounted(load);

// Resolve an initial selection once the list is in: keep the caller's value if
// it is still offered, else prefer the persisted default, else the backend's
// (see resolveModel). Immediate, because a
// picker mounted after the catalogue arrived (a new comparison column, the
// composer re-mounted) sees no change to react to.
watch([models, () => model.value], ([list, current]) => {
    if (!list.length) return;
    const next = resolveModel(current, list, {
        persisted: settings.defaultLlm,
        serverDefault: defaultModel.value,
    });
    if (next !== current) model.value = next;
}, { immediate: true });

// What the tool runs on first, the rest of the store below it — the same two
// groups every model picker draws (see groupModels).
const groups = computed(() => groupModels(models.value, defaultModel.value));

const selected = computed(() => models.value.find((m) => m.name === model.value) ?? null);
const warning = computed(() => selected.value?.hint ?? null);

/**
 * What the trigger says when there is nothing to pick.
 *
 * The picker disables itself when the catalogue is unreachable or empty, and a
 * disabled control reading "Modell wählen" tells the user to do the one thing
 * they cannot do. It names the reason instead: the orchestrator is unreachable,
 * Ollama is asleep, or the orchestrator refused to start it (and then `reason`
 * carries why — that is the difference between "the first request wakes it"
 * and "it is not coming back on its own").
 */
const unavailable = computed(
    () => !loading.value && (error.value || models.value.length === 0),
);
const statusText = computed(() => {
    if (loading.value) return t("settings.llm.loading");
    if (error.value) return t("settings.llm.error");
    if (models.value.length === 0) {
        return ollamaAwake.value ? t("settings.llm.empty")
                                 : t("settings.llm.ollamaAsleep");
    }
    return t("settings.llm.placeholder");
});
/** The full sentence, for the tooltip and the accessible name. */
const statusDetail = computed(() =>
    reason.value ? `${statusText.value} — ${reason.value}` : statusText.value);

/** The menu is open: the trigger's tooltip stands down while it is. */
const open = ref(false);
/** The trigger, handed to the menu as its reference: under `<Tooltip>` the
 *  trigger anchors the tooltip (the nearest popper context wins), and a menu
 *  without an anchor is placed off-screen. */
const trigger = useTemplateRef("trigger");
const anchor = computed(() => unrefElement(trigger) ?? undefined);
</script>

<template>
    <Select
        v-model:open="open"
        :model-value="model"
        :disabled="loading || error || models.length === 0"
        @update:model-value="onPick"
    >
        <!-- The widest control in the composer row, so it is also the one that
             has to give: `min-w-20` keeps the name readable at a normal width
             and still lets a column dragged down to its minimum wrap instead of
             pushing the row out of the box. -->
        <!-- A combobox is named by its LABEL, never by its content: what stands
             in the trigger is the value. Without this it is an unnamed control
             that happens to display a model name. -->
        <!-- The trigger says what it chooses before what is chosen
             (2026-09-26: "Automatisch" alone did not read as the model
             picker). The word "Modell" stays muted and never truncates; the
             value gives way first. -->
        <Tooltip>
            <TooltipTrigger as-child>
                <SelectTrigger
                    ref="trigger"
                    data-tour="agent.model"
                    data-model-trigger
                    size="sm"
                    class="h-8 max-w-60 min-w-20 gap-1.5"
                    :aria-label="unavailable ? statusDetail : t('composer.modelLabel')"
                >
                    <TriangleAlert
                        v-if="warning"
                        class="size-3.5 shrink-0 text-amber-500"
                        :aria-label="warning"
                    />
                    <BrainCircuit
                        v-else
                        class="size-3.5 shrink-0 text-muted-foreground"
                        aria-hidden="true"
                    />
                    <span class="shrink-0 text-muted-foreground">{{ t("composer.modelPrefix") }}</span>
                    <!-- Trigger shows only the model name; the cold/warm caption stays
                         in the dropdown options where it belongs. -->
                    <span v-if="selected" class="truncate font-medium" translate="no">{{ selected.name }}</span>
                    <!-- Nothing to pick: say WHY rather than inviting a choice that
                         cannot be made. Amber, like every other "something is off". -->
                    <span
                        v-else
                        class="truncate"
                        :class="unavailable ? 'text-amber-600 dark:text-amber-500' : 'text-muted-foreground'"
                    >
                        {{ statusText }}
                    </span>
                </SelectTrigger>
            </TooltipTrigger>
            <TooltipContent v-if="!open">
                {{ unavailable ? statusDetail : t("composer.modelHint") }}
            </TooltipContent>
        </Tooltip>
        <SelectContent :reference="anchor" class="max-w-96">
            <!-- The menu names its question first: which language model
                 answers this research. -->
            <div class="px-2 pt-1.5 pb-1" data-model-menu-head>
                <p class="text-sm font-medium">{{ t("composer.modelMenuTitle") }}</p>
                <p class="text-xs text-muted-foreground">{{ t("composer.modelMenuNote") }}</p>
            </div>
            <SelectSeparator />
            <SelectGroup v-for="g in groups" :key="g.key">
                <SelectLabel v-if="groups.length > 1">
                    {{ t(`settings.llm.group.${g.key}`) }}
                </SelectLabel>
                <SelectItem v-for="m in g.models" :key="m.name" :value="m.name">
                    <ModelOption :model="m" />
                </SelectItem>
            </SelectGroup>
        </SelectContent>
    </Select>
</template>

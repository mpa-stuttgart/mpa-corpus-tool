<script setup lang="ts">
import { computed, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import {
    Select,
    SelectContent,
    SelectGroup,
    SelectItem,
    SelectLabel,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Switch } from "@/components/ui/switch";
import { useSettingsStore, type Theme } from "@/stores/settings";
import { useToursStore } from "@/stores/tours";
import { groupModels, useModels } from "@/composables/useModels";
import { runLabel } from "@/composables/useConfigs";
import { ADOPTED, useDataStateChoice } from "@/composables/useDataStateChoice";
import ModelOption from "@/components/agent/ModelOption.vue";
import SettingsSection from "@/components/settings/SettingsSection.vue";

const open = defineModel<boolean>("open", { default: false });

const { t } = useI18n();
const tours = useToursStore();
const settings = useSettingsStore();
const { models, defaultModel, loading, error, load } = useModels();


// Same two groups as every other model picker: what the tool runs on, then the
// rest of the store (see groupModels).
const groups = computed(() => groupModels(models.value, defaultModel.value));

// With nothing picked, the agent runs on whatever the backend suggests, so the
// placeholder says which model that is rather than "choose one".
const emptyPick = computed(() => {
    return defaultModel.value
        ? t("settings.llm.fallback", { model: defaultModel.value })
        : t("settings.llm.placeholder");
});

// What stands under the picker when it cannot offer a choice — one line, and
// only one, instead of three `v-if`s that could each be true.
const modelNote = computed(() => {
    if (loading.value) return { text: t("settings.llm.loading"), bad: false };
    if (error.value) return { text: t("settings.llm.error"), bad: true };
    if (models.value.length === 0) return { text: t("settings.llm.empty"), bad: false };
    return null;
});

/**
 * The data state every research retrieves against — the run whose vectors and
 * published readings the corpus answers from.
 *
 * It was a picker in the composer until 2026-09-02 (feedback: it belongs here).
 * A switch beside the prompt reads as a property of THIS question; it is not,
 * it is which corpus the whole application answers from, and one place to say
 * so is one place to look. The comparison lab keeps its own per-column
 * picker — there holding two at once IS the task.
 *
 * Since 2026-12-14 the composer offers the same choice again, to whoever may
 * compare in the group: comparing two pipeline results is their work, and
 * they switch between them while they research. It is still one value, the
 * application's (`settings.dataStateRunId`); the choice itself is
 * `useDataStateChoice`, shared by both pickers.
 */
const {
    runs: dataStates,
    value: dataStateValue,
    pick: pickDataState,
    adoptedName,
    note: stateNote,
    load: loadConfigs,
} = useDataStateChoice();

let loadedOnce = false;
watch(open, (isOpen) => {
    if (isOpen && !loadedOnce) {
        loadedOnce = true;
        load();
        void loadConfigs();
    }
});
</script>

<template>
    <Dialog v-model:open="open">
        <!-- One width, whoever is signed in: the dialog used to be narrower
             for a normal account and wider for an admin, so the same controls
             sat in two different layouts depending on a flag that has nothing
             to do with them.
             The height is capped and the BODY scrolls, not the page: with the
             releases list, the shell section and its network drives this pane
             outgrows a laptop window, and a centred dialog that outgrows the
             viewport loses its head and its foot off-screen with no way to
             reach them. Both panes scroll in a ScrollArea, so the bar here
             looks like the bar everywhere else in the application. -->
        <DialogContent class="grid max-h-[85dvh] grid-rows-[auto_minmax(0,1fr)] sm:max-w-lg">
            <DialogHeader>
                <DialogTitle>{{ t("settings.title") }}</DialogTitle>
                <DialogDescription>{{ t("settings.description") }}</DialogDescription>
            </DialogHeader>

            <!-- `min-h-0` on the pane because it does not scroll itself:
                 a scroll box gets a zero automatic minimum for free, a plain
                 box would grow past its row instead of handing the overflow to
                 the ScrollArea inside. `-mx-1 px-1` keeps the focus rings of the
                 controls inside the viewport instead of clipping them at its
                 edge. Which database the tool reads is the deployment's, not a
                 setting (2026-10-15). -->
            <div class="grid min-h-0 grid-rows-[minmax(0,1fr)]">
                <div class="min-h-0">
                    <ScrollArea class="-mx-1 h-full">
                        <div class="grid gap-5 px-1 py-1">
                            <!-- No scope line on these two: this device IS the normal
                                 case, said once in the dialog's description. Repeating
                                 it per section says the same sentence three times and
                                 makes the two that DO differ harder to spot. -->
                            <SettingsSection :title="t('settings.group.appearance')">
                                <!-- Two one-line choices side by side from `sm` up:
                                     stacked they are two thirds of the pane's height
                                     for six words of content. -->
                                <div class="grid gap-4 sm:grid-cols-2">
                                    <div class="grid gap-2">
                                        <Label>{{ t("language.label") }}</Label>
                                        <Select
                                            :model-value="settings.language"
                                            @update:model-value="settings.setLanguage($event as 'de' | 'en-US')"
                                        >
                                            <!-- The <Label> above sits beside the control, it does
                                                 not name it: a label cannot name a combobox. -->
                                            <SelectTrigger class="w-full" :aria-label="t('language.label')">
                                                <SelectValue />
                                            </SelectTrigger>
                                            <SelectContent>
                                                <SelectItem value="de">{{ t("language.de") }}</SelectItem>
                                                <SelectItem value="en-US">{{ t("language.en") }}</SelectItem>
                                            </SelectContent>
                                        </Select>
                                    </div>

                                    <div class="grid gap-2">
                                        <Label>{{ t("theme.label") }}</Label>
                                        <Select
                                            :model-value="settings.theme"
                                            @update:model-value="settings.setTheme($event as Theme)"
                                        >
                                            <SelectTrigger class="w-full" :aria-label="t('theme.label')">
                                                <SelectValue />
                                            </SelectTrigger>
                                            <SelectContent>
                                                <SelectItem value="light">{{ t("theme.light") }}</SelectItem>
                                                <SelectItem value="dark">{{ t("theme.dark") }}</SelectItem>
                                            </SelectContent>
                                        </Select>
                                    </div>
                                </div>

                                <!-- The guided tours, in "Appearance" because
                                     that is what they are: how much the tool
                                     says about itself unasked. The question
                                     mark in the rail is unaffected by the
                                     switch — silencing them is not giving them
                                     up. -->
                                <div data-tour="settings.tours" class="flex items-start justify-between gap-3">
                                    <div class="min-w-0">
                                        <Label for="tours-auto">{{ t("tours.preference.label") }}</Label>
                                        <p class="mt-0.5 text-xs text-muted-foreground">
                                            {{ t("tours.preference.hint") }}
                                        </p>
                                    </div>
                                    <Switch
                                        id="tours-auto"
                                        :model-value="tours.autoStart"
                                        :aria-label="t('tours.preference.label')"
                                        @update:model-value="tours.autoStart = Boolean($event)"
                                    />
                                </div>
                                <div class="flex items-center gap-3">
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        :disabled="tours.seenCount === 0"
                                        @click="tours.resetAll()"
                                    >
                                        {{ t("tours.preference.reset") }}
                                    </Button>
                                    <p class="text-xs text-muted-foreground">
                                        {{
                                            tours.seenCount === 0
                                                ? t("tours.preference.resetNone")
                                                : t("tours.preference.resetCount", { n: tours.seenCount })
                                        }}
                                    </p>
                                </div>
                            </SettingsSection>

                            <SettingsSection
                                data-tour="settings.llm"
                                :title="t('settings.group.agent')"
                            >
                                <div class="grid gap-2">
                                    <Label>{{ t("settings.llm.label") }}</Label>
                                    <Select
                                        :model-value="settings.defaultLlm"
                                        :disabled="loading || error || models.length === 0"
                                        @update:model-value="settings.setDefaultLlm($event as string)"
                                    >
                                        <SelectTrigger class="w-full" :aria-label="t('settings.llm.aria')">
                                            <!-- Nothing chosen is not nothing running:
                                                 the agent then answers on the
                                                 backend's default, so the empty state
                                                 names it instead of inviting a choice
                                                 as if no model were in play. -->
                                            <SelectValue :placeholder="emptyPick" />
                                        </SelectTrigger>
                                        <SelectContent>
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
                                    <p
                                        v-if="modelNote"
                                        class="text-xs"
                                        :class="modelNote.bad ? 'text-destructive' : 'text-muted-foreground'"
                                    >
                                        {{ modelNote.text }}
                                    </p>
                                    <p v-else class="text-xs text-muted-foreground">
                                        {{ t("settings.llm.hint") }}
                                    </p>
                                </div>
                            </SettingsSection>

                            <!-- Which data state the retrieval reads from. Only where
                                 there is something to choose: with a single state the
                                 question does not exist, and an empty picker reads as a
                                 setting somebody forgot to fill in. -->
                            <SettingsSection
                                v-if="dataStates.length > 0"
                                data-tour="settings.dataState"
                                :title="t('settings.group.retrieval')"
                            >
                                <div class="grid gap-2">
                                    <Label>{{ t("settings.dataState.label") }}</Label>
                                    <Select
                                        :model-value="dataStateValue"
                                        @update:model-value="pickDataState($event as string)"
                                    >
                                        <SelectTrigger
                                            class="w-full"
                                            :aria-label="t('settings.dataState.label')"
                                        >
                                            <SelectValue />
                                        </SelectTrigger>
                                        <SelectContent>
                                            <SelectItem :value="ADOPTED">
                                                <span class="flex flex-col">
                                                    <span>{{ t("settings.dataState.adopted") }}</span>
                                                    <span v-if="adoptedName" class="text-xs text-muted-foreground">
                                                        {{ adoptedName }}
                                                    </span>
                                                </span>
                                            </SelectItem>
                                            <!-- A run whose pin failed is listed but not
                                                 choosable: it says what happened without
                                                 pretending to be a corpus. -->
                                            <SelectItem
                                                v-for="state in dataStates"
                                                :key="state.run_id"
                                                :value="String(state.run_id)"
                                                :disabled="!state.selectable"
                                            >
                                                <span class="flex flex-col">
                                                    <span class="flex items-center gap-1.5">
                                                        {{ runLabel(state, t) }}
                                                        <span
                                                            v-if="state.used"
                                                            class="rounded-[6px] bg-primary/10 px-1.5 py-px text-[10px] font-medium text-primary"
                                                        >{{ t("runs.used") }}</span>
                                                    </span>
                                                    <span class="text-xs text-muted-foreground">
                                                        {{ stateNote(state) }}
                                                    </span>
                                                </span>
                                            </SelectItem>
                                        </SelectContent>
                                    </Select>
                                    <p class="text-xs text-muted-foreground">
                                        {{ t("settings.dataState.hint") }}
                                    </p>
                                </div>
                            </SettingsSection>
                        </div>
                    </ScrollArea>
                </div>
            </div>
        </DialogContent>
    </Dialog>
</template>

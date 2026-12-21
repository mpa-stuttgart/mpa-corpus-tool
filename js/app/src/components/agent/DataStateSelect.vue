<script setup lang="ts">
import { computed, onMounted, ref, useTemplateRef } from "vue";
import { unrefElement } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { Database } from "@lucide/vue";
import {
    Select,
    SelectContent,
    SelectItem,
    SelectSeparator,
    SelectTrigger,
} from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { runLabel } from "@/composables/useConfigs";
import { ADOPTED, useDataStateChoice } from "@/composables/useDataStateChoice";

/**
 * The composer's data-state picker (2026-12-14): which pipeline result this
 * research reads from. The same value as in the settings dialog
 * (`useDataStateChoice`); the composer shows it to whoever may compare in
 * the group, and only where there are two states to choose between — with
 * one, the question does not exist.
 */
const { t } = useI18n();
const { runs, value, pick, adoptedName, currentName, note, load } = useDataStateChoice();

onMounted(() => void load());

const choosable = computed(() => runs.value.filter((r) => r.selectable).length > 1);

const open = ref(false);
const trigger = useTemplateRef("trigger");
const anchor = computed(() => unrefElement(trigger) ?? undefined);
</script>

<template>
    <Select
        v-if="choosable"
        v-model:open="open"
        :model-value="value"
        @update:model-value="pick(String($event))"
    >
        <Tooltip>
            <TooltipTrigger as-child>
                <SelectTrigger
                    ref="trigger"
                    data-data-state-trigger
                    size="sm"
                    class="h-8 max-w-60 min-w-20 gap-1.5"
                    :aria-label="t('composer.dataStateLabel')"
                >
                    <Database class="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                    <span class="shrink-0 text-muted-foreground">{{ t("composer.dataStatePrefix") }}</span>
                    <span class="truncate font-medium">{{ currentName }}</span>
                </SelectTrigger>
            </TooltipTrigger>
            <TooltipContent v-if="!open">{{ t("composer.dataStateHint") }}</TooltipContent>
        </Tooltip>
        <SelectContent :reference="anchor" class="max-w-96">
            <div class="px-2 pt-1.5 pb-1">
                <p class="text-sm font-medium">{{ t("composer.dataStateMenuTitle") }}</p>
                <p class="text-xs text-muted-foreground">{{ t("composer.dataStateMenuNote") }}</p>
            </div>
            <SelectSeparator />
            <SelectItem :value="ADOPTED">
                <span class="flex flex-col">
                    <span>{{ t("settings.dataState.adopted") }}</span>
                    <span v-if="adoptedName" class="text-xs text-muted-foreground">{{ adoptedName }}</span>
                </span>
            </SelectItem>
            <SelectItem
                v-for="state in runs"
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
                    <span class="text-xs text-muted-foreground">{{ note(state) }}</span>
                </span>
            </SelectItem>
        </SelectContent>
    </Select>
</template>

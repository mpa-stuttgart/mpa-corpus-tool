<script setup lang="ts">
import { onMounted } from "vue";
import { useI18n } from "vue-i18n";
import {
    Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger,
} from "@/components/ui/select";
import { groupModels, useModels } from "@/composables/useModels";
import ModelOption from "@/components/agent/ModelOption.vue";

/**
 * The planner's model picker: the local catalog in its usual two groups —
 * the models the pipelines run on first, then the rest of the store.
 */
defineProps<{
    modelValue: string;
    ariaLabel: string;
    placeholder?: string;
}>();
const emit = defineEmits<{ "update:modelValue": [value: string] }>();

const { t } = useI18n();
const { models, defaultModel, load: loadModels } = useModels();

onMounted(() => {
    void loadModels();
});
</script>

<template>
    <Select
        :model-value="modelValue"
        @update:model-value="emit('update:modelValue', String($event))"
    >
        <SelectTrigger size="sm" class="w-full gap-1.5" :aria-label="ariaLabel">
            <span class="truncate" :class="modelValue ? '' : 'text-muted-foreground'">
                {{ modelValue || placeholder || t("evalLab.plan.modelPlaceholder") }}
            </span>
        </SelectTrigger>
        <SelectContent>
            <SelectGroup
                v-for="g in groupModels(models, defaultModel)"
                :key="g.key"
            >
                <SelectLabel v-if="groupModels(models, defaultModel).length > 1">
                    {{ t(`settings.llm.group.${g.key}`) }}
                </SelectLabel>
                <SelectItem v-for="m in g.models" :key="m.name" :value="m.name">
                    <!-- The planner spans a plan across models, so the SIZE is
                         the detail it needs — not the VRAM warning the
                         composer shows. -->
                    <ModelOption :model="m" detail="size" />
                </SelectItem>
            </SelectGroup>
        </SelectContent>
    </Select>
</template>

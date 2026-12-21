<script setup lang="ts">
import { useI18n } from "vue-i18n";
import type { LlmModel } from "@/composables/useModels";

/**
 * One line of a model picker: the tag, and under it what the catalog says
 * about it right now — warm or cold, plus one detail.
 *
 * It exists because three pickers drew this line: the composer, the settings
 * dialog and the planner. The first two were character-identical, the third
 * differed in its detail alone — which is the shape of a component with one
 * prop, not of three templates that have to stay in agreement.
 *
 * `detail` is what the picker's question needs: choosing what to answer with
 * wants the WARNING (too large for VRAM), spanning a plan across models wants
 * the SIZE. A picker that wants neither passes "none".
 */
withDefaults(
    defineProps<{
        model: Pick<LlmModel, "name" | "loaded" | "hint" | "note" | "size_gb">;
        detail?: "hint" | "size" | "none";
    }>(),
    { detail: "hint" },
);

const { t } = useI18n();
</script>

<template>
    <span class="flex flex-col">
        <!-- A model tag is an identifier: browser auto-translate must leave
             "qwen3.8:32b-instruct" alone. -->
        <span translate="no">{{ model.name }}</span>
        <span class="text-xs text-muted-foreground">
            {{ model.loaded ? t("settings.llm.loaded") : t("settings.llm.cold") }}
            <template v-if="detail === 'hint' && (model.hint || model.note)">
                &#183; {{ model.hint || model.note }}
            </template>
            <template v-else-if="detail === 'size' && model.size_gb">
                &#183; {{ model.size_gb }}&nbsp;GB
            </template>
        </span>
    </span>
</template>

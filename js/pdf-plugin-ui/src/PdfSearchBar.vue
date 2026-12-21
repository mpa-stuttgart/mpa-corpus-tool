<script setup lang="ts">
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { watchDebounced } from "@vueuse/core";
import { ChevronDown, ChevronUp, Search, X } from "@lucide/vue";
import { messages } from "./messages";
import Button from "./ui/Button.vue";
import Input from "./ui/Input.vue";

const props = defineProps<{
    modelValue: string;
    count: number;
    /** 1-based index of the active hit (0 when there are none). */
    current: number;
    /** True when this PDF has no text layer → in-document search can't match. */
    noTextLayer: boolean;
    /** True while the pages' text is still being read: no count yet, which
     *  is not the same as no hits. */
    reading: boolean;
}>();

const emit = defineEmits<{
    "update:modelValue": [value: string];
    next: [];
    prev: [];
    close: [];
}>();

const { t } = useI18n({ useScope: "local", messages, fallbackLocale: "de" });

// Local buffer so typing stays responsive; the (cheap) match recompute upstream
// is still debounced to avoid churn on very large documents.
const text = ref(props.modelValue);
watch(
    () => props.modelValue,
    (v) => {
        if (v !== text.value) text.value = v;
    },
);
watchDebounced(text, (v) => emit("update:modelValue", v), { debounce: 150 });

const inputEl = ref<InstanceType<typeof Input> | null>(null);
defineExpose({ focus: () => inputEl.value?.focus() });

function onEnter(e: KeyboardEvent) {
    if (e.shiftKey) emit("prev");
    else emit("next");
}
</script>

<template>
    <div class="flex items-center gap-1 border-b bg-background px-2 py-1.5">
        <Search class="size-4 shrink-0 text-muted-foreground" />
        <Input
            ref="inputEl"
            v-model="text"
            class="flex-1 border-0 focus-visible:ring-0"
            :placeholder="t('search.placeholder')"
            @keydown.enter.prevent="onEnter"
            @keydown.esc.prevent="emit('close')"
        />
        <span class="shrink-0 whitespace-nowrap text-xs tabular-nums text-muted-foreground">
            <template v-if="text.trim() && count">{{ current }} / {{ count }}</template>
            <template v-else-if="text.trim() && reading">{{ t("search.reading") }}</template>
            <template v-else-if="text.trim()">{{ t("search.none") }}</template>
        </span>
        <Button size="icon" :disabled="!count" :tooltip="t('search.prev')" @click="emit('prev')">
            <ChevronUp class="size-4" />
        </Button>
        <Button size="icon" :disabled="!count" :tooltip="t('search.next')" @click="emit('next')">
            <ChevronDown class="size-4" />
        </Button>
        <Button size="icon" :tooltip="t('search.close')" @click="emit('close')">
            <X class="size-4" />
        </Button>
    </div>
    <!-- Alt-scan without a text layer: explain why nothing is found here. -->
    <p
        v-if="noTextLayer"
        class="border-b bg-amber-50 px-3 py-1.5 text-xs text-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
    >
        {{ t("search.noTextLayer") }}
    </p>
</template>

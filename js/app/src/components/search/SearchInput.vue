<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useResizeObserver } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { Search } from "@lucide/vue";
import { AgentMark } from "@/components/agentIcon";
import DictationButton from "@/components/DictationButton.vue";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ScrollThumb } from "@/components/ui/scroll-area";
import { appendDictation } from "@/composables/useSpeechInput";

/**
 * Reusable search/prompt input. Two shapes behind one API:
 *
 * - `mode="search"` (sources browser, step 4): a single-line keyword field with
 *   a leading search icon and an optional agent hand-off button. No submit — the
 *   model updates continuously; debouncing lives in the reader (the list reload).
 * - `mode="agent"` (composer, step 6): a growing textarea prompt. Enter submits,
 *   Shift+Enter inserts a newline.
 *
 * Future seam (spec: slash-commands `/` and `#` source references): the field
 * sits in a relative wrapper so a command/reference menu can later anchor to it
 * (reka-ui/shadcn-vue ships no such combobox yet; candidate when built: a
 * `Command` palette bound to the caret).
 */
const props = withDefaults(
    defineProps<{
        modelValue: string;
        placeholder?: string;
        /** Agent hand-off button, shown only while the agent is not yet active. */
        showAgentButton?: boolean;
        mode?: "search" | "agent";
        /** Disables the field (agent mode: while a request is in flight). */
        disabled?: boolean;
    }>(),
    { placeholder: "", showAgentButton: false, mode: "search", disabled: false },
);

const emit = defineEmits<{
    "update:modelValue": [value: string];
    /** Interpret the current input as an agent prompt and open the agent column. */
    "agent-handoff": [];
    /** Agent mode: submit the prompt (Enter without Shift). */
    submit: [];
}>();

const { t } = useI18n();

const value = computed({
    get: () => props.modelValue,
    set: (v) => emit("update:modelValue", v),
});

const inputEl = ref<InstanceType<typeof Input> | null>(null);
const textareaEl = ref<HTMLTextAreaElement | null>(null);
const dictationActive = ref(false);
const dictationError = ref<string | null>(null);

function acceptDictation(text: string) {
    value.value = appendDictation(value.value, text);
}

// Grow the textarea with its content, capped so the composer never dominates
// the column (spec: no page scroll — the field scrolls internally past the cap).
const MAX_TEXTAREA_PX = 320;
function autosize() {
    const el = textareaEl.value;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_TEXTAREA_PX)}px`;
}
watch(() => props.modelValue, () => void nextTick(autosize));
// Recalculate on mount (a seeded draft may already span several lines) and on
// width changes — a narrower field rewraps the text, which must grow the box
// rather than turn it into a scroll container.
onMounted(autosize);
useResizeObserver(textareaEl, () => autosize());

function onKeydown(event: KeyboardEvent) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        emit("submit");
    }
}

// Lets callers (e.g. Ctrl/Cmd+F, or opening the composer) focus the field.
defineExpose({
    focus: () => {
        if (props.mode === "agent") {
            textareaEl.value?.focus();
            return;
        }
        const el = inputEl.value?.$el as HTMLInputElement | undefined;
        el?.focus();
        el?.select();
    },
});
</script>

<template>
    <!-- Agent composer: growing textarea, Enter to submit. Flat by design — the
         composer wraps it in the bordered box that also holds the controls. -->
    <div v-if="mode === 'agent'" class="group/scroll relative">
        <textarea
            ref="textareaEl"
            v-model="value"
            rows="1"
            :placeholder="placeholder"
            :disabled="disabled"
            autocomplete="off"
            spellcheck="false"
            class="block max-h-80 min-h-9 w-full resize-none bg-transparent px-3 pt-2.5 pb-1.5 text-sm outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50"
            @keydown="onKeydown"
        />
        <ScrollThumb :target="textareaEl" />
    </div>

    <!-- Sources browser: single-line keyword search -->
    <div v-else class="min-w-0 space-y-1">
        <div class="flex items-center gap-2">
            <div class="relative min-w-0 flex-1">
                <Search
                    class="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                />
                <Input
                    ref="inputEl"
                    v-model="value"
                    type="text"
                    :placeholder="placeholder"
                    class="h-9 pr-10 pl-8"
                    autocomplete="off"
                    spellcheck="false"
                />
                <DictationButton
                    v-model:active="dictationActive"
                    v-model:error="dictationError"
                    class="absolute top-1/2 right-0.5 -translate-y-1/2"
                    :disabled="disabled"
                    @text="acceptDictation"
                />
            </div>

            <Tooltip v-if="showAgentButton">
                <TooltipTrigger as-child>
                    <!-- `icon`, not `icon-sm`: this button stands in the
                         search row beside the field (h-9) and the syntax
                         toggle (size-9), and a 32 px square among 36 px ones
                         reads as an accident rather than a smaller thing. -->
                    <Button
                        variant="outline"
                        size="icon"
                        data-tour="sources.handover"
                        class="shrink-0"
                        :disabled="dictationActive"
                        :aria-label="t('search.askAgent')"
                        @click="emit('agent-handoff')"
                    >
                        <!-- The destination's own mark keeps the hand-off recognizable. -->
                        <AgentMark class="size-4" />
                    </Button>
                </TooltipTrigger>
                <TooltipContent side="bottom">{{ t("search.askAgent") }}</TooltipContent>
            </Tooltip>
        </div>
        <p v-if="dictationError" class="px-1 text-[11px] text-destructive">
            {{ dictationError }}
        </p>
    </div>
</template>

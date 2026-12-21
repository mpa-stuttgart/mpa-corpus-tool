<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, watch } from "vue";
import { useI18n } from "vue-i18n";
import { LoaderCircle, Mic } from "@lucide/vue";
import { TooltipButton } from "@/components/ui/button";
import {
    loadSpeechAvailability,
    speechOffered,
    useSpeechInput,
} from "@/composables/useSpeechInput";
import { canRecord } from "@/lib/audio";

withDefaults(defineProps<{ disabled?: boolean }>(), { disabled: false });

const emit = defineEmits<{ text: [value: string] }>();
const active = defineModel<boolean>("active", { default: false });
const visibleError = defineModel<string | null>("error", { default: null });
const { t } = useI18n();

const {
    recording,
    busy,
    error,
    toggle,
} = useSpeechInput((text) => emit("text", text));

const available = computed(() => speechOffered.value === true && canRecord());

watch([recording, busy], ([isRecording, isBusy]) => {
    active.value = isRecording || isBusy;
}, { immediate: true });
watch(error, (value) => { visibleError.value = value; }, { immediate: true });

onMounted(() => void loadSpeechAvailability());
onBeforeUnmount(() => {
    active.value = false;
    visibleError.value = null;
});
</script>

<template>
    <TooltipButton
        v-if="available"
        variant="ghost"
        size="icon-sm"
        class="shrink-0 text-muted-foreground/75 hover:text-foreground"
        :class="recording
            ? 'bg-destructive/15 text-destructive hover:bg-destructive/25 hover:text-destructive'
            : undefined"
        :aria-pressed="recording"
        :disabled="busy || (disabled && !recording)"
        :tooltip="busy
            ? t('agent.speech.busy')
            : recording
                ? t('agent.speech.stop')
                : t('agent.speech.start')"
        @click="toggle()"
    >
        <LoaderCircle v-if="busy" class="size-4 animate-spin" />
        <Mic
            v-else
            class="size-4"
            :class="recording ? 'animate-pulse motion-reduce:animate-none' : undefined"
        />
    </TooltipButton>
</template>

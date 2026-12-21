<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useGroupsStore, type PromptLang, type RekeyedStep } from "@/stores/groups";
import DictationButton from "@/components/DictationButton.vue";
import { appendDictation } from "@/composables/useSpeechInput";

/**
 * The description of a group's holdings (2026-11-30), which research prompts
 * and pipeline prompts carry as `{holdings}`. Unlike the prompts beside it it
 * is not saved as it is typed: a pipeline prompt is keyed over it, so a new
 * description computes those steps again (`mpa_corpus.holdings`). The field
 * says how many steps first, and saves when asked.
 *
 * `groupId` null edits the installation's, which the standard pipeline
 * carries — the global admin's; a group's is read from its prompt page
 * unless `initial` brings it. `lang` shows one language; without it both
 * stand one under the other (the tab Settings, the installation page).
 */
const props = defineProps<{
    groupId: number | null;
    initial?: Partial<Record<PromptLang, string>>;
    lang?: PromptLang;
}>();
const emit = defineEmits<{ saved: [holdings: Partial<Record<PromptLang, string>>] }>();

const { t } = useI18n();
const store = useGroupsStore();

const PREVIEW_AFTER_MS = 600;

const stored = ref<Record<PromptLang, string>>({ de: "", en: "" });
const draft = ref<Record<PromptLang, string>>({ de: "", en: "" });
const steps = ref<RekeyedStep[] | null>(null);
const previewing = ref(false);
const saving = ref(false);
const saved = ref(false);
const error = ref<string>();
const dictationErrors = reactive<Record<string, string | null>>({});
let timer: ReturnType<typeof setTimeout> | null = null;

const langs = computed<PromptLang[]>(() => (props.lang ? [props.lang] : ["de", "en"]));
const changed = computed(() => draft.value.de.trim() !== stored.value.de.trim()
    || draft.value.en.trim() !== stored.value.en.trim());

function take(text: Partial<Record<PromptLang, string>> | null | undefined): void {
    stored.value = { de: text?.de ?? "", en: text?.en ?? "" };
    draft.value = { ...stored.value };
    steps.value = null;
}

// Taken once per group: a description being typed must not be reset by a
// reload of anything around it.
watch(() => props.groupId, async (id) => {
    if (props.initial !== undefined) {
        take(props.initial);
        return;
    }
    const got = id === null
        ? await store.holdings()
        : (await store.prompts(id))?.holdings ?? null;
    if (props.groupId !== id) return;
    take(got);
    error.value = got ? undefined : store.error;
}, { immediate: true });

function schedulePreview(): void {
    saved.value = false;
    if (timer) clearTimeout(timer);
    if (!changed.value) {
        steps.value = null;
        return;
    }
    timer = setTimeout(() => void preview(), PREVIEW_AFTER_MS);
}

async function preview(): Promise<void> {
    timer = null;
    const asked = { ...draft.value };
    previewing.value = true;
    try {
        const got = await store.previewHoldings(props.groupId, asked);
        if (draft.value.de !== asked.de || draft.value.en !== asked.en) return;
        steps.value = got;
        error.value = got ? undefined : store.error;
    } finally {
        previewing.value = false;
    }
}

function set(lang: PromptLang, value: string | number): void {
    draft.value[lang] = String(value);
    schedulePreview();
}

function dictate(lang: PromptLang, words: string): void {
    set(lang, appendDictation(draft.value[lang], words));
}

async function save(): Promise<void> {
    if (timer) clearTimeout(timer);
    saving.value = true;
    try {
        const got = await store.saveHoldings(props.groupId, { ...draft.value });
        if (!got) {
            error.value = store.error;
            return;
        }
        take(got.holdings);
        saved.value = true;
        error.value = undefined;
        emit("saved", got.holdings);
    } finally {
        saving.value = false;
    }
}

function discard(): void {
    if (timer) clearTimeout(timer);
    draft.value = { ...stored.value };
    steps.value = null;
}
</script>

<template>
    <div class="grid gap-1.5" data-holdings>
        <template v-for="l in langs" :key="l">
            <label :for="`holdings-${groupId ?? 'installation'}-${l}`" class="text-sm font-medium">
                {{ groupId === null ? t("groups.prompts.installationHoldings") : t("groups.prompts.holdings") }}
                <span v-if="!lang" class="font-normal text-muted-foreground">
                    · {{ t(`groups.prompts.languages.${l}`) }}
                </span>
            </label>
            <div class="relative">
                <Textarea
                    :id="`holdings-${groupId ?? 'installation'}-${l}`"
                    :model-value="draft[l]"
                    :rows="3"
                    class="pr-10"
                    :placeholder="t('groups.prompts.holdingsPlaceholder')"
                    data-prompts-holdings
                    @update:model-value="set(l, $event)"
                />
                <DictationButton
                    class="absolute top-1.5 right-1.5"
                    v-model:error="dictationErrors[l]"
                    @text="dictate(l, $event)"
                />
            </div>
            <p v-if="dictationErrors[l]" class="px-1 text-xs text-destructive">{{ dictationErrors[l] }}</p>
        </template>
        <span class="text-xs text-muted-foreground">
            {{ groupId === null ? t("groups.prompts.installationHoldingsHint") : t("groups.prompts.holdingsHint", { name: "{holdings}" }) }}
        </span>
        <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>
        <div v-if="changed" class="flex flex-wrap items-center gap-2 rounded-[10px] border px-3 py-2" data-holdings-pending>
            <Loader2 v-if="previewing" class="size-3.5 animate-spin text-muted-foreground" />
            <span v-else-if="steps" class="text-sm" data-holdings-steps>
                {{ steps.length
                    ? t("groups.prompts.holdingsRecompute", { n: steps.length }, steps.length)
                    : t("groups.prompts.holdingsNoRecompute") }}
            </span>
            <ul v-if="steps?.length" class="w-full text-xs text-muted-foreground" data-holdings-step-list>
                <li v-for="s in steps.slice(0, 8)" :key="`${s.pipeline}-${s.node_id}`">
                    {{ s.pipeline_name ? `${s.pipeline_name} · ` : "" }}{{ s.label || s.node_id }} ({{ s.kind }})
                </li>
                <li v-if="steps.length > 8">{{ t("groups.prompts.holdingsMore", { n: steps.length - 8 }) }}</li>
            </ul>
            <span class="ml-auto flex gap-2">
                <Button variant="ghost" size="sm" @click="discard">{{ t("groups.prompts.holdingsDiscard") }}</Button>
                <Button size="sm" :disabled="saving || previewing || steps === null" @click="save">
                    <Loader2 v-if="saving" class="size-3.5 animate-spin" />
                    {{ t("groups.prompts.holdingsSave") }}
                </Button>
            </span>
        </div>
        <span v-else-if="saved" class="text-xs text-muted-foreground" data-holdings-saved>
            {{ t("groups.prompts.saved") }}
        </span>
    </div>
</template>

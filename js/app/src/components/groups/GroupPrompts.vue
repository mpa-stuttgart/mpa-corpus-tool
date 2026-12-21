<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, Loader2, PenLine, RotateCcw } from "@lucide/vue";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useGroupsStore, type GroupPrompt, type GroupPrompts, type PromptLang } from "@/stores/groups";
import { bodyOf, draftsOf, edited, isOwn, listed, placeholder, shown, type PromptDrafts } from "./groupPrompts";
import { TooltipHint } from "@/components/ui/tooltip";
import DictationButton from "@/components/DictationButton.vue";
import { appendDictation } from "@/composables/useSpeechInput";

/**
 * What a group tells its research agent (2026-10-21): its own text of any
 * prompt, in each language. A group is a department, and departments do
 * different work; the catalogue's texts name none. For who manages the group,
 * on the tab Research of the group page. The description of its holdings,
 * which every prompt carries, is on the tab Settings (2026-12-14,
 * `GroupSettings`).
 *
 * Saved as it is typed (a pause, or leaving the field), like the pipeline
 * editor: there is no save button to forget.
 *
 * Only the prompts the group changed are listed (2026-12-01, `listed`); the
 * others are one picker away, which opens the one chosen.
 */
const props = defineProps<{ groupId: number }>();

const { t } = useI18n();
const store = useGroupsStore();

const SAVE_AFTER_MS = 800;

const page = ref<GroupPrompts | null>(null);
const drafts = ref<PromptDrafts | null>(null);
const lang = ref<PromptLang>("de");
const open = reactive(new Set<string>());
/** Prompts picked for editing since the page opened (`listed`). */
const picked = reactive(new Set<string>());
const loading = ref(false);
const saving = ref(false);
const saved = ref(false);
const error = ref<string>();
let timer: ReturnType<typeof setTimeout> | null = null;

async function load(): Promise<void> {
    const id = props.groupId;
    loading.value = true;
    try {
        const got = await store.prompts(id);
        if (props.groupId !== id) return;
        page.value = got;
        drafts.value = got ? draftsOf(got) : null;
        error.value = got ? undefined : store.error;
    } finally {
        loading.value = false;
    }
}

watch(() => props.groupId, () => {
    void flush();
    page.value = null;
    drafts.value = null;
    open.clear();
    picked.clear();
    void load();
}, { immediate: true });

async function save(): Promise<void> {
    if (!drafts.value) return;
    timer = null;
    saving.value = true;
    try {
        const got = await store.savePrompts(props.groupId, bodyOf(drafts.value));
        if (got) {
            page.value = got;
            saved.value = true;
            error.value = undefined;
        } else {
            saved.value = false;
            error.value = store.error;
        }
    } finally {
        saving.value = false;
    }
}

function schedule(): void {
    saved.value = false;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void save(), SAVE_AFTER_MS);
}

async function flush(): Promise<void> {
    if (!timer) return;
    clearTimeout(timer);
    await save();
}

onBeforeUnmount(() => void flush());

function setText(prompt: GroupPrompt, value: string | number): void {
    if (!drafts.value) return;
    drafts.value.own[prompt.key][lang.value] = edited(prompt, lang.value, String(value));
    schedule();
}

/** Dictation, as in the feedback dialog: spoken words join the end of what
 *  the field shows and are saved like typed ones. One microphone listens at a
 *  time; its error stands under the field it belongs to. */
const dictationErrors = reactive<Record<string, string | null>>({});
function dictateText(prompt: GroupPrompt, words: string): void {
    if (!drafts.value) return;
    setText(prompt, appendDictation(shown(prompt, drafts.value, lang.value), words));
}

function reset(prompt: GroupPrompt): void {
    if (!drafts.value) return;
    drafts.value.own[prompt.key][lang.value] = null;
    schedule();
}

const rows = computed(() => (page.value && drafts.value
    ? listed(page.value.prompts, drafts.value, picked) : []));
const unlisted = computed(() => {
    const shownKeys = new Set(rows.value.map((p) => p.key));
    return (page.value?.prompts ?? []).filter((p) => !shownKeys.has(p.key));
});

function pick(key: unknown): void {
    if (typeof key !== "string" || !key) return;
    picked.add(key);
    open.add(key);
}

function toggle(key: string): void {
    if (open.has(key)) open.delete(key);
    else open.add(key);
}
</script>

<template>
    <section class="grid gap-4" data-group-prompts>
        <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="grid min-w-0 flex-1 gap-1">
                <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                    {{ t("groups.prompts.title") }}
                    <Loader2 v-if="loading || saving" class="size-3.5 animate-spin" />
                    <span v-else-if="saved" class="font-normal" data-prompts-saved>
                        {{ t("groups.prompts.saved") }}
                    </span>
                </h3>
                <p class="text-sm text-muted-foreground">{{ t("groups.prompts.intro") }}</p>
            </div>
            <Tabs v-model="lang">
                <TabsList
                    class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5"
                    :aria-label="t('groups.prompts.language')"
                >
                    <TabsTrigger value="de" class="rounded-full px-3 py-1.5 text-xs">
                        {{ t("groups.prompts.languages.de") }}
                    </TabsTrigger>
                    <TabsTrigger value="en" class="rounded-full px-3 py-1.5 text-xs">
                        {{ t("groups.prompts.languages.en") }}
                    </TabsTrigger>
                </TabsList>
            </Tabs>
        </div>

        <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>

        <template v-if="page && drafts">
            <p
                v-if="!rows.length"
                class="rounded-[10px] border border-dashed px-3 py-3 text-sm text-muted-foreground"
                data-prompts-all-default
            >
                {{ t("groups.prompts.allDefault", { n: page.prompts.length }) }}
            </p>
            <ul v-else class="divide-y rounded-[10px] border">
                <li v-for="p in rows" :key="p.key" :data-prompt="p.slug">
                    <button
                        type="button"
                        class="flex w-full items-center gap-2 px-3 py-2 text-left"
                        :aria-expanded="open.has(p.key)"
                        @click="toggle(p.key)"
                    >
                        <ChevronRight
                            class="size-3.5 shrink-0 text-muted-foreground transition-transform"
                            :class="open.has(p.key) ? 'rotate-90' : ''"
                        />
                        <span class="grid min-w-0 flex-1">
                            <span class="truncate text-sm">{{ t(`groups.prompts.items.${p.slug}.title`) }}</span>
                            <span class="truncate text-xs text-muted-foreground">
                                {{ t(`groups.prompts.items.${p.slug}.hint`) }}
                            </span>
                        </span>
                        <Badge :variant="isOwn(p, drafts, lang) ? 'secondary' : 'outline'" class="shrink-0">
                            {{ isOwn(p, drafts, lang) ? t("groups.prompts.own") : t("groups.prompts.default") }}
                        </Badge>
                    </button>
                    <div v-if="open.has(p.key)" class="grid gap-2 px-3 pb-3">
                        <div class="relative">
                            <Textarea
                                :model-value="shown(p, drafts, lang)"
                                :rows="14"
                                class="pr-10 font-mono text-xs md:text-xs"
                                spellcheck="false"
                                :aria-label="t(`groups.prompts.items.${p.slug}.title`)"
                                @update:model-value="setText(p, $event)"
                                @blur="flush"
                            />
                            <DictationButton
                                class="absolute top-1.5 right-1.5"
                                v-model:error="dictationErrors[p.key]"
                                @text="dictateText(p, $event)"
                            />
                        </div>
                        <p v-if="dictationErrors[p.key]" class="px-1 text-xs text-destructive">
                            {{ dictationErrors[p.key] }}
                        </p>
                        <div class="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                            <span>{{ t("groups.prompts.fills") }}</span>
                            <TooltipHint
                                v-for="name in p.fills"
                                :key="name"
                                :text="t(`groups.prompts.fill.${name}`)"
                            >
                                <code class="rounded bg-muted px-1.5 py-0.5">{{ placeholder(name) }}</code>
                            </TooltipHint>
                            <Button
                                v-if="isOwn(p, drafts, lang)"
                                variant="ghost"
                                size="sm"
                                class="ml-auto"
                                @click="reset(p)"
                            >
                                <RotateCcw class="size-3.5" />
                                {{ t("groups.prompts.reset") }}
                            </Button>
                        </div>
                    </div>
                </li>
            </ul>

            <Select v-if="unlisted.length" model-value="" @update:model-value="pick">
                <SelectTrigger size="sm" class="w-fit gap-1.5" data-prompts-pick>
                    <PenLine class="size-3.5" />
                    <span>{{ t("groups.prompts.pick") }}</span>
                </SelectTrigger>
                <SelectContent>
                    <SelectItem v-for="p in unlisted" :key="p.key" :value="p.key">
                        <span class="flex flex-col">
                            <span>{{ t(`groups.prompts.items.${p.slug}.title`) }}</span>
                            <span class="text-xs text-muted-foreground">
                                {{ t(`groups.prompts.items.${p.slug}.hint`) }}
                            </span>
                        </span>
                    </SelectItem>
                </SelectContent>
            </Select>
        </template>
    </section>
</template>

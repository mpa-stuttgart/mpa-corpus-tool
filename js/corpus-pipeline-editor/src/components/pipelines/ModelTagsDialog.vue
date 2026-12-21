<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2, Plus, Trash2 } from "@lucide/vue";
import { Button } from "../../ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "../../ui/dialog";
import { Input } from "../../ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger } from "../../ui/select";
import { useEditorHost } from "../../host";
import { usePipelineStore } from "../../stores/pipelines";

/**
 * The model tags of the installation (`mpa_corpus.model_tags`).
 *
 * A step that names `@default-vlm` spends whatever model the tag points at, so
 * moving a model for every such step is one change here — and it recomputes
 * nothing, because the steps are keyed by the tag. Embedding models cannot be
 * tagged: a vector space moved without recomputing would mix two.
 *
 * Edited by the global admin only; a tag reaches every group's steps. Everyone
 * else who opens it reads it.
 */
const props = defineProps<{ open: boolean }>();
const emit = defineEmits<{ (e: "update:open", value: boolean): void }>();

const { t } = useI18n();
const store = usePipelineStore();
const host = useEditorHost();
const { models: chatModels, visionModels, load: loadModels } = host.models();
/** A tag stands in a `model` or a `vision_model` parameter: both slots'
 *  offers, each name once. */
const models = computed(() => {
    const seen = new Set<string>();
    return [...chatModels.value, ...visionModels.value].filter((m) => !seen.has(m.name) && !!seen.add(m.name));
});
const canEdit = computed(() => !!host.user.value?.isAdmin);

interface Row { name: string; model: string }
const rows = ref<Row[]>([]);
const busy = ref(false);
const error = ref<string | null>(null);

watch(() => props.open, async (open) => {
    if (!open) return;
    error.value = null;
    void loadModels();
    await store.loadModelTags(true);
    rows.value = Object.entries(store.modelTags)
        .map(([name, model]) => ({ name, model }))
        .sort((a, b) => a.name.localeCompare(b.name));
}, { immediate: true });

const NAME = /^[A-Za-z0-9][A-Za-z0-9._:-]*$/;

/** What keeps the rows from being saved, one sentence each. */
const issues = computed(() => {
    const out: string[] = [];
    const seen = new Set<string>();
    for (const r of rows.value) {
        const name = r.name.trim().replace(/^@/, "");
        if (!NAME.test(name)) out.push(t("pipeline.tags.badName", { name: r.name }));
        else if (seen.has(name)) out.push(t("pipeline.tags.twice", { name }));
        seen.add(name);
        if (!r.model) out.push(t("pipeline.tags.noModel", { name: name || "?" }));
    }
    return out;
});

function add(): void {
    rows.value = [...rows.value, { name: "", model: "" }];
}

function remove(i: number): void {
    rows.value = rows.value.filter((_, j) => j !== i);
}

async function save(): Promise<void> {
    busy.value = true;
    try {
        const tags = Object.fromEntries(
            rows.value.map((r) => [r.name.trim().replace(/^@/, ""), r.model]));
        error.value = await store.saveModelTags(tags);
        if (!error.value) emit("update:open", false);
    } finally {
        busy.value = false;
    }
}
</script>

<template>
    <Dialog :open="open" @update:open="emit('update:open', $event)">
        <DialogContent class="max-h-[90vh] overflow-y-auto sm:max-w-xl" @open-auto-focus.prevent>
            <DialogHeader>
                <DialogTitle>{{ t("pipeline.tags.title") }}</DialogTitle>
                <DialogDescription>{{ t("pipeline.tags.intro") }}</DialogDescription>
            </DialogHeader>

            <p v-if="!rows.length" class="text-sm text-muted-foreground">
                {{ t("pipeline.tags.empty") }}
            </p>
            <ul v-else class="grid gap-2">
                <li v-for="(r, i) in rows" :key="i" class="flex items-center gap-2">
                    <span class="text-sm text-muted-foreground">{{ store.tagPrefix }}</span>
                    <Input
                        v-model="r.name"
                        class="h-8 w-44"
                        :disabled="!canEdit"
                        :aria-label="t('pipeline.tags.name')"
                        :placeholder="t('pipeline.tags.namePlaceholder')"
                    />
                    <Select v-model="r.model" :disabled="!canEdit">
                        <SelectTrigger size="sm" class="min-w-0 flex-1" :aria-label="t('pipeline.tags.model')">
                            <span class="truncate">{{ r.model || t("pipeline.tags.pick") }}</span>
                        </SelectTrigger>
                        <SelectContent>
                            <SelectItem
                                v-if="r.model && !models.some((m) => m.name === r.model)"
                                :value="r.model"
                            >
                                {{ r.model }}
                            </SelectItem>
                            <SelectItem v-for="m in models" :key="m.name" :value="m.name">
                                {{ m.name }}
                            </SelectItem>
                        </SelectContent>
                    </Select>
                    <Button
                        v-if="canEdit"
                        size="icon-sm"
                        variant="ghost"
                        :aria-label="t('pipeline.tags.remove')"
                        @click="remove(i)"
                    >
                        <Trash2 class="size-3.5" />
                    </Button>
                </li>
            </ul>

            <p v-for="(issue, i) in issues" :key="i" class="text-xs text-destructive">{{ issue }}</p>
            <p v-if="error" class="text-xs text-destructive">{{ error }}</p>
            <p v-if="!canEdit" class="text-xs text-muted-foreground">{{ t("pipeline.tags.readOnly") }}</p>

            <DialogFooter class="items-center gap-2 sm:justify-between">
                <Button v-if="canEdit" variant="ghost" size="sm" class="gap-1.5" @click="add">
                    <Plus class="size-3.5" /> {{ t("pipeline.tags.add") }}
                </Button>
                <span v-else />
                <div class="flex gap-2">
                    <Button variant="outline" size="sm" @click="emit('update:open', false)">
                        {{ t("pipeline.tags.cancel") }}
                    </Button>
                    <Button
                        v-if="canEdit"
                        size="sm"
                        :disabled="busy || issues.length > 0"
                        @click="save"
                    >
                        <Loader2 v-if="busy" class="size-3.5 animate-spin" />
                        {{ t("pipeline.tags.save") }}
                    </Button>
                </div>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>

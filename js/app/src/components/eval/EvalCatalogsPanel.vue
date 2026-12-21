<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { FilePlus2, Play, Trash2 } from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import { useEvalLabStore, type EvalCatalog } from "@/stores/evalLab";

/**
 * The question catalogs: upload (hidden input plus drop target),
 * the list as boundary-lined rows, and per catalog the entry into a new run.
 * The upload result line repeats what the parser said — skipped lines and
 * duplicates are said, not swallowed.
 */
const emit = defineEmits<{ create: [catalog: EvalCatalog] }>();

const { t } = useI18n();
const store = useEvalLabStore();

const fileInput = ref<HTMLInputElement | null>(null);
const uploadNote = ref<string | null>(null);
const uploadError = ref<string | null>(null);

async function onPick(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = "";
    if (!file) return;
    uploadNote.value = null;
    uploadError.value = null;
    try {
        const catalog = await store.uploadCatalog(file);
        const warnings = catalog.warnings?.length ? ` — ${catalog.warnings.join("; ")}` : "";
        uploadNote.value = t("evalLab.catalogs.uploaded", {
            name: catalog.name, n: catalog.question_count, gt: catalog.gt_count,
        }) + warnings;
    } catch (e) {
        uploadError.value = (e as Error).message;
    }
}

async function remove(catalog: EvalCatalog) {
    uploadError.value = null;
    try {
        await store.deleteCatalog(catalog.id);
    } catch (e) {
        uploadError.value = (e as Error).message;
    }
}
</script>

<template>
    <section>
        <div class="flex items-center gap-2 border-b px-4 py-2.5">
            <h2 class="text-sm font-semibold">{{ t("evalLab.catalogs.title") }}</h2>
            <span class="flex-1" />
            <Button size="sm" variant="outline" @click="fileInput?.click()">
                <FilePlus2 class="size-4" />
                {{ t("evalLab.catalogs.upload") }}
            </Button>
            <input
                ref="fileInput"
                type="file"
                accept=".csv,.xlsx,.json,.txt,.md"
                class="hidden"
                @change="onPick"
            />
        </div>

        <p v-if="uploadNote" class="border-b px-4 py-2 text-xs text-muted-foreground">
            {{ uploadNote }}
        </p>
        <p v-if="uploadError" class="border-b px-4 py-2 text-xs text-destructive">
            {{ uploadError }}
        </p>

        <p v-if="!store.catalogs.length" class="px-4 py-6 text-center text-sm text-muted-foreground">
            {{ t("evalLab.catalogs.empty") }}
        </p>

        <div
            v-for="catalog in store.catalogs"
            :key="catalog.id"
            class="group flex items-center gap-3 border-b px-4 py-2.5 last:border-b-0 hover:bg-accent/50"
        >
            <div class="min-w-0 flex-1">
                <div class="truncate text-sm font-medium">{{ catalog.name }}</div>
                <div class="text-xs text-muted-foreground">
                    {{ t("evalLab.catalogs.line", {
                        n: catalog.question_count, gt: catalog.gt_count }) }}
                    <template v-if="catalog.run_count">
                        · {{ t("evalLab.catalogs.runs", { n: catalog.run_count }) }}
                    </template>
                </div>
            </div>
            <TooltipButton
                variant="ghost"
                size="icon-sm"
                class="opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                :tooltip="t('evalLab.catalogs.newRun')"
                @click="emit('create', catalog)"
            >
                <Play class="size-4" />
            </TooltipButton>
            <TooltipButton
                variant="ghost"
                size="icon-sm"
                class="opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                :tooltip="t('evalLab.catalogs.delete')"
                @click="remove(catalog)"
            >
                <Trash2 class="size-4" />
            </TooltipButton>
        </div>
    </section>
</template>

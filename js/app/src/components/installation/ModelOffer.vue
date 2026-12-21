<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { readErrorDetail } from "@/lib/agentStreamEvents";
import { useModels } from "@/composables/useModels";
import { SLOTS, candidates, isOffered, offerAll, toggle, type Offer, type OfferPage, type Slot } from "./modelOffer";

/**
 * Which models the pickers offer (2026-12-16, `backend.data.model_offer`):
 * per slot — the language models, the models that see, the embedders — every
 * model that qualifies, or a list the global admin chose. The store behind
 * the orchestrator is shared with other tools and holds far more than this
 * one works with. Display only: a step naming a hidden model still runs.
 *
 * Saved as it is edited, like the search rings beside it.
 */
const { t, locale } = useI18n();
const { load: reloadModels } = useModels();

const SAVE_AFTER_MS = 600;

const page = ref<OfferPage | null>(null);
const loading = ref(false);
const saving = ref(false);
const saved = ref(false);
const error = ref<string>();
let timer: ReturnType<typeof setTimeout> | null = null;

function url(): string {
    return `/api/admin/model-offer?lang=${encodeURIComponent(locale.value)}`;
}

async function load(): Promise<void> {
    loading.value = true;
    try {
        const res = await fetch(url(), { credentials: "include" });
        if (!res.ok) {
            error.value = (await readErrorDetail(res)) ?? String(res.status);
            return;
        }
        page.value = (await res.json()) as OfferPage;
    } catch (e) {
        error.value = e instanceof Error ? e.message : String(e);
    } finally {
        loading.value = false;
    }
}

async function save(): Promise<void> {
    timer = null;
    if (!page.value) return;
    saving.value = true;
    try {
        const res = await fetch(url(), {
            method: "PUT",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ offer: page.value.offer }),
        });
        saved.value = res.ok;
        error.value = res.ok ? undefined : ((await readErrorDetail(res)) ?? String(res.status));
        // Every picker of this page shows the new offer, not the cached one.
        if (res.ok) void reloadModels(true);
    } catch (e) {
        error.value = e instanceof Error ? e.message : String(e);
    } finally {
        saving.value = false;
    }
}

function edit(next: Offer): void {
    if (!page.value) return;
    page.value = { ...page.value, offer: next };
    saved.value = false;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void save(), SAVE_AFTER_MS);
}

function flip(slot: Slot, name: string): void {
    if (!page.value) return;
    edit(toggle(page.value.offer, slot, name, candidates(page.value, slot).map((m) => m.name)));
}

function chosen(slot: Slot): number {
    return page.value?.offer[slot]?.length ?? 0;
}

onMounted(load);
onBeforeUnmount(() => {
    if (!timer) return;
    clearTimeout(timer);
    void save();
});
</script>

<template>
    <section class="grid gap-3" data-model-offer>
        <div class="grid gap-1">
            <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                {{ t("modelOffer.title") }}
                <Loader2 v-if="loading || saving" class="size-3.5 animate-spin" />
                <span v-else-if="saved" class="font-normal">{{ t("modelOffer.saved") }}</span>
            </h3>
            <p class="text-sm text-muted-foreground">{{ t("modelOffer.intro") }}</p>
        </div>

        <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>
        <p v-if="page && page.source !== 'live'" class="text-xs text-muted-foreground">
            {{ t("modelOffer.notLive") }}
        </p>

        <div v-if="page" class="grid gap-4 sm:grid-cols-3">
            <fieldset v-for="slot in SLOTS" :key="slot" class="grid content-start gap-1.5" :data-offer-slot="slot">
                <legend class="flex w-full items-center justify-between gap-2 pb-1">
                    <span class="text-sm font-medium">{{ t(`modelOffer.slot.${slot}`) }}</span>
                    <Badge :variant="page.offer[slot] ? 'secondary' : 'outline'" class="shrink-0">
                        {{ page.offer[slot] ? t("modelOffer.chosen", { n: chosen(slot) }) : t("modelOffer.all") }}
                    </Badge>
                </legend>
                <p class="text-xs text-muted-foreground">{{ t(`modelOffer.hint.${slot}`) }}</p>
                <label
                    v-for="m in candidates(page, slot)"
                    :key="m.name"
                    class="flex items-center gap-2 text-sm"
                >
                    <Checkbox
                        :model-value="isOffered(page.offer, slot, m.name)"
                        @update:model-value="flip(slot, m.name)"
                    />
                    <span class="min-w-0 truncate" :class="{ 'text-muted-foreground': m.missing }">{{ m.name }}</span>
                    <span v-if="m.missing" class="shrink-0 text-xs text-muted-foreground">{{ t("modelOffer.missing") }}</span>
                    <span v-else-if="m.size_gb" class="shrink-0 text-xs text-muted-foreground">{{ m.size_gb }} GB</span>
                </label>
                <p v-if="!candidates(page, slot).length" class="text-xs text-muted-foreground">
                    {{ t("modelOffer.none") }}
                </p>
                <p v-else-if="page.offer[slot] && !chosen(slot)" class="text-xs text-destructive">
                    {{ t("modelOffer.empty") }}
                </p>
                <Button
                    v-if="page.offer[slot]"
                    variant="ghost"
                    size="sm"
                    class="justify-self-start"
                    @click="edit(offerAll(page.offer, slot))"
                >
                    {{ t("modelOffer.offerAll") }}
                </Button>
            </fieldset>
        </div>
    </section>
</template>

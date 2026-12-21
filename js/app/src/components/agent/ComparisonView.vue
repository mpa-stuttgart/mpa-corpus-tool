<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { storeToRefs } from "pinia";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { ArrowUp, History, Plus, Search, SplitSquareHorizontal,
         SquarePen } from "@lucide/vue";
import ComparisonHistoryDialog from "./ComparisonHistoryDialog.vue";
import ComparisonPanel from "./ComparisonPanel.vue";
import ComposerInput from "./ComposerInput.vue";
import DictationButton from "@/components/DictationButton.vue";
import FilterBar from "@/components/filters/FilterBar.vue";
import FilePeek from "@/components/plugins/FilePeek.vue";
import SidebarRailButton from "@/components/sidebar/SidebarRailButton.vue";
import { TooltipButton } from "@/components/ui/button";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import CompareTabs from "@/components/compare/CompareTabs.vue";
import PageHeader from "@/components/shell/PageHeader.vue";
import TourHelpButton from "@/components/tour/TourHelpButton.vue";
import { liveReferences, type DocRef } from "@/lib/references";
import type { ItemAddress } from "@/lib/citations";
import { useComparisonStore } from "@/stores/comparison";
import { useSettingsStore } from "@/stores/settings";
import { useConfigs } from "@/composables/useConfigs";
import { useSuggestions } from "@/composables/useSuggestions";
import { appendDictation } from "@/composables/useSpeechInput";
import { canCompare, useAuthStore } from "@/stores/auth";
import { useViewerStore } from "@/stores/viewer";

/**
 * The comparison tool — the `/compare` route; a group's, for its admins and,
 * once they open it, its members (2026-12-14). A shared prompt at the top fans
 * out to several panels, each running the same question against a different
 * model, laid out in resizable columns. The shared box mirrors the agent
 * composer (filter "+" seam and send button inside; no model picker — the model
 * is chosen per panel); models are added via the thin rail on the right and
 * removed on each panel. Each panel is continued independently after the shared
 * start (see {@link ComparisonPanel}).
 *
 * The comparison itself lives in {@link useComparisonStore}, not here: leaving
 * this page must not end a running comparison, and coming back must show it as
 * it stands. The view is a window onto the store.
 *
 * A signed-in comparison is also written to the history as it runs, so the
 * route carries its id (`/compare/:id`) and the header offers the two controls
 * that go with that: the history browser and a fresh start.
 */
const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const settings = useSettingsStore();
const auth = useAuthStore();
const store = useComparisonStore();
const { panels, prompt, filters, references, running, runningIndex, comparisonId, title } =
    storeToRefs(store);

// The data states feed every panel's picker — load them once here. The public
// list, not the admin one: what a column needs is which run it can retrieve
// against, and that is the same question the composer asks.
void useConfigs().load();
store.ensurePanels(settings.defaultLlm);

// The addressed comparison (`/compare/:id`) is loaded into the store — unless it
// is already the one on screen, so returning to the page never reloads a running
// comparison over itself. A stored comparison that is gone (deleted elsewhere)
// falls back to the empty page rather than an error screen.
const historyOpen = ref(false);
watch(
    () => route.params.id as string | undefined,
    async (id) => {
        if (!id || id === comparisonId.value) return;
        if (!(await store.open(id))) await router.replace({ name: "compare" });
    },
    { immediate: true },
);

// Starting a run opens its history record; put its id in the URL so the page can
// be shared and reloaded — replace, not push, so Back leaves the tool instead of
// stepping through one comparison's own lifetime.
watch(comparisonId, (id) => {
    if (id && route.params.id !== id) void router.replace({ name: "compare-run",
                                                            params: { id } });
});

/** Empty panels on the default model — the "new comparison" button. */
function newComparison() {
    store.reset(settings.defaultLlm);
    if (route.params.id) void router.replace({ name: "compare" });
}

// Whoever may compare in the group (2026-12-14): if the session loses that
// while here (demoted, or the group closed it to its members), leave for the
// default page (the route guard blocks fresh entries).
watch(
    () => auth.ready && canCompare(auth.user),
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);

function addPanel() {
    store.addPanel(settings.defaultLlm);
}

// Shared prompt box — mirrors the agent composer.
const composer = ref<InstanceType<typeof ComposerInput> | null>(null);
const dictationActive = ref(false);
const dictationError = ref<string | null>(null);

function acceptDictation(text: string) {
    prompt.value = appendDictation(prompt.value, text);
}

// Same rotating sample as the agent's empty state (useSuggestions draws it).
const { suggestions } = useSuggestions();

/** Hand the shared prompt to the store's sequential runner (it survives this
 *  view; see the store's docstring). */
function startComparison(text?: string) {
    if (dictationActive.value) return;
    const question = (text ?? prompt.value).trim();
    if (!question || running.value) return;
    // Only references whose `#token` is still in the text count (like the composer).
    const refs = liveReferences(question, references.value).map((r) => r.file);
    prompt.value = "";
    references.value = [];
    void store.start(question, refs);
}

function registerReference(ref: DocRef) {
    store.registerReference(ref);
}

const canStart = computed(() =>
    !!prompt.value.trim() && !running.value && !dictationActive.value);

// Citations and tool-result rows route through the viewer store (the shared
// components already call it). This page has no PDF column — so while it is
// mounted, a new viewer target opens as an overlay instead, and the
// comparison stays on screen.
const viewer = useViewerStore();
const peek = ref<{ file: string; item: ItemAddress | null;
                   highlight: string[] } | null>(null);
watch(
    () => viewer.target,
    (target) => {
        if (target) {
            peek.value = { file: target.file, item: target.item ?? null,
                           highlight: target.hl ?? [] };
        }
    },
);
</script>

<template>
    <!-- Header and composer lie on the desk; only the model columns are
         sheets. The page used to cover the desk with its own --background, so
         the top third was a white lid over a desk that only started where the
         columns did (see PageHeader). -->
    <div class="flex h-full w-full flex-col">
        <!-- Slim title row: names the page and pairs it with the other modes.
             The stored comparison's name rides along as the header's note —
             what the history row will be found under. -->
        <PageHeader
            :icon="SplitSquareHorizontal"
            :title="t('rail.comparison')"
            :note="title || undefined"
        >
            <CompareTabs current="direct" />

            <!-- The history lives with the tool it records, not on the sidebar
                 rail: the rail's button opens the agent chats. Signed-in only —
                 there is nothing stored without a name to store it under. -->
            <template #actions>
                <TourHelpButton :tours="auth.user?.isAdmin ? ['compare', 'eval'] : ['compare']" />
                <template v-if="auth.isAuthenticated">
                <TooltipButton
                    variant="ghost"
                    size="icon-sm"
                    :disabled="running || dictationActive"
                    :tooltip="t('comparisonHistory.new')"
                    @click="newComparison"
                >
                    <SquarePen class="size-4" />
                </TooltipButton>
                <TooltipButton
                    variant="ghost"
                    size="icon-sm"
                    :tooltip="t('comparisonHistory.open')"
                    @click="historyOpen = true"
                >
                    <History class="size-4" />
                </TooltipButton>
                </template>
            </template>
        </PageHeader>

        <!-- The shared composer box (mirrors the agent composer) + sample
             queries. On the desk with the title row above it: it asks the
             question that every column answers, so it belongs to none of them
             and lies on the ground they lie on.

             No horizontal padding of its own, unlike the title row above it.
             The header sets TEXT on the desk, so it is inset like the text in
             a sheet's header; these are BOXES, and a box on the desk lines its
             edge up with the sheets under it — a composer indented 12 px past
             the columns it feeds reads as belonging to something narrower. -->
        <header class="flex flex-col gap-2 pb-1.5">
            <div
                class="rounded-xl border border-input bg-background shadow-xs transition-[color,box-shadow] focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/50 dark:bg-input/30"
            >
                <ComposerInput
                    ref="composer"
                    data-tour="compare.composer"
                    v-model="prompt"
                    :placeholder="t('comparison.promptPlaceholder')"
                    :references="references"
                    @register-reference="registerReference"
                    @submit="startComparison()"
                />

                <div class="flex items-center gap-2 px-2 pb-2">
                    <div class="min-w-0 flex-1">
                        <FilterBar
                            v-model="filters"
                            compact
                            menu-placement="top"
                            @reference="composer?.insertTrigger()"
                        />
                    </div>

                    <DictationButton
                        v-model:active="dictationActive"
                        v-model:error="dictationError"
                        :disabled="running"
                        @text="acceptDictation"
                    />

                    <TooltipButton
                        size="icon-sm"
                        :disabled="!canStart"
                        :tooltip="t('comparison.start')"
                        @click="startComparison()"
                    >
                        <ArrowUp class="size-4" />
                    </TooltipButton>
                </div>
                <p v-if="dictationError" class="px-2 pb-2 text-xs text-destructive">
                    {{ dictationError }}
                </p>
            </div>

            <div class="flex flex-wrap items-center gap-2">
                <button
                    v-for="(s, i) in suggestions"
                    :key="i"
                    type="button"
                    class="group inline-flex items-center gap-1.5 rounded-lg border bg-card px-2.5 py-1 text-left text-xs text-muted-foreground transition-colors hover:border-ring hover:text-foreground disabled:pointer-events-none disabled:opacity-50"
                    :disabled="running || dictationActive"
                    @click="startComparison(s)"
                >
                    <Search class="size-3.5 shrink-0 text-muted-foreground" />
                    <span class="min-w-0">{{ s }}</span>
                </button>
            </div>
        </header>

        <!-- Body: the resizable model columns, with the add-model rail on the
             right. Same separation as the workbench — sheets on the desk,
             grooves and sheet edges between them (see index.css). The frame of
             desk around them is the shell's (Workbench). -->
        <div data-tour="compare.columns" class="flex min-h-0 flex-1 gap-1.5">
            <ResizablePanelGroup direction="horizontal" class="min-w-0 flex-1">
                <template v-for="(cfg, i) in panels" :key="cfg.id">
                    <ResizablePanel :min-size="20" class="min-w-0">
                        <ComparisonPanel
                            :panel="cfg.panel"
                            :model="cfg.model"
                            :run-id="cfg.runId"
                            :aspects="cfg.aspects"
                            :filters="filters"
                            :queued="running && i > runningIndex"
                            :removable="panels.length > 1"
                            @update:model="(m) => store.setModel(cfg.id, m)"
                            @update:run-id="(r, label) => store.setRun(cfg.id, r, label)"
                            @update:aspects="(a) => store.setAspects(cfg.id, a)"
                            @remove="store.removePanel(cfg.id)"
                        />
                    </ResizablePanel>
                    <ResizableHandle
                        v-if="i < panels.length - 1"
                        with-handle
                        class="w-1.5 bg-transparent data-[state=hover]:bg-transparent
                               data-[state=drag]:bg-transparent"
                    />
                </template>
            </ResizablePanelGroup>

            <div data-rail class="sheet flex h-full w-12 shrink-0 flex-col items-center gap-1 p-1">
                <SidebarRailButton
                    :tooltip="t('comparison.addModel')"
                    :disabled="running"
                    @click="addPanel"
                >
                    <Plus />
                </SidebarRailButton>
            </div>
        </div>

        <FilePeek
            :file="peek?.file ?? null"
            :item="peek?.item"
            :highlight="peek?.highlight"
            @close="peek = null"
        />

        <ComparisonHistoryDialog v-model:open="historyOpen" />
    </div>
</template>

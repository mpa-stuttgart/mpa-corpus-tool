<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, SplitSquareHorizontal } from "@lucide/vue";
import EvalCatalogsPanel from "./EvalCatalogsPanel.vue";
import EvalRunDetail from "./EvalRunDetail.vue";
import EvalRunsPanel from "./EvalRunsPanel.vue";
import { TooltipButton } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import CompareTabs from "@/components/compare/CompareTabs.vue";
import PageHeader from "@/components/shell/PageHeader.vue";
import TourHelpButton from "@/components/tour/TourHelpButton.vue";
import PageShell from "@/components/shell/PageShell.vue";
import { useAuthStore } from "@/stores/auth";
import { useEvalLabStore, type EvalCatalog, type EvalRun } from "@/stores/evalLab";

/**
 * The catalog side of the comparison tool (`/compare/catalogs[...]`): upload
 * a question catalog, lay a run out in the planner, let the night answer,
 * accept and rank the answers next morning. The tabs in the header pair this
 * page with the live comparison and the methods behind both — one tool,
 * three working modes (see docs/develop/comparison-lab.md).
 */
const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const store = useEvalLabStore();

const runId = computed(() => {
    const raw = route.params.runId;
    const id = Number(Array.isArray(raw) ? raw[0] : raw);
    return Number.isFinite(id) && id > 0 ? id : null;
});

onMounted(() => {
    void store.loadCatalogs();
    void store.loadRuns();
});

// Overview polling: keep the run list moving while a night run computes.
let timer: ReturnType<typeof setInterval> | null = null;
onMounted(() => {
    timer = setInterval(() => {
        if (document.visibilityState !== "visible" || runId.value !== null) return;
        if (store.runs.some((r) => r.status === "running"
            || ["pending", "running"].includes(r.judge_state))) {
            void store.loadRuns();
        }
    }, 5000);
});
onBeforeUnmount(() => {
    if (timer) clearInterval(timer);
});

// Route guard companion: losing admin mid-session leaves the page (fresh
// entries are blocked by the router).
watch(
    () => auth.ready && auth.user?.isAdmin,
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);

// Back from a run that was deleted, or via the back arrow.
function toOverview() {
    void router.push({ name: "compare-catalogs" });
    void store.loadRuns();
}

function openRun(run: EvalRun) {
    void router.push({ name: "compare-catalog-run", params: { runId: String(run.id) } });
}

/** What this page is showing: an open run by its own name, else the lab. */
const pageTitle = computed(() =>
    runId.value !== null
        ? (store.runs.find((r) => r.id === runId.value)?.name ?? t("evalLab.title"))
        : t("evalLab.title"),
);

/** Both ways into a new run lead to the planner — with the catalog already
 *  picked when the click came from a catalog row. */
function toPlanner(catalog?: EvalCatalog) {
    void router.push({
        name: "compare-catalog-plan",
        query: catalog ? { catalog: String(catalog.id) } : {},
    });
}
</script>

<template>
    <PageShell>
        <template #header>
            <PageHeader :icon="SplitSquareHorizontal" :title="pageTitle">
                <template v-if="runId !== null" #lead>
                    <TooltipButton
                        variant="ghost"
                        size="icon-sm"
                        :tooltip="t('evalLab.back')"
                        @click="toOverview"
                    >
                        <ArrowLeft class="size-4" />
                    </TooltipButton>
                </template>

                <template #actions>
                    <TourHelpButton :tours="['eval', 'compare']" />
                </template>

                <CompareTabs current="catalogs" />
            </PageHeader>
        </template>

        <p v-if="store.error" class="border-b px-4 py-2 text-xs text-destructive">
            {{ store.error }}
        </p>

        <!-- Run detail -->
        <EvalRunDetail
            v-if="runId !== null"
            :run-id="runId"
            :can-steer="!!auth.user?.isAdmin"
            class="min-h-0 flex-1"
            @deleted="toOverview"
        />

        <!-- Overview: catalogs + runs -->
        <ScrollArea v-else class="min-h-0 flex-1">
            <div class="mx-auto w-full max-w-4xl">
                <EvalCatalogsPanel data-tour="eval.catalogs" @create="toPlanner($event)" />
                <EvalRunsPanel
                    data-tour="eval.runs"
                    class="mt-6"
                    :runs="store.runs"
                    @open="openRun"
                    @plan="toPlanner()"
                />
            </div>
        </ScrollArea>
    </PageShell>
</template>

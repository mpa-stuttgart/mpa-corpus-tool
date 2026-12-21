<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { RotateCw, SplitSquareHorizontal } from "@lucide/vue";
import { useNodeLabel, usePipelineStore } from "@mpa/corpus-pipeline-editor";
import CompareTabs from "@/components/compare/CompareTabs.vue";
import MethodsCheck from "./MethodsCheck.vue";
import MethodsMatrix from "./MethodsMatrix.vue";
import PageHeader from "@/components/shell/PageHeader.vue";
import PageShell from "@/components/shell/PageShell.vue";
import { TooltipButton } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { defaultColumns, type MethodsOverview, type Namer } from "@/lib/methods";
import { useAuthStore } from "@/stores/auth";

/**
 * The third working mode of the comparison tool (`/compare/methods`): the
 * methods the answers are retrieved from.
 *
 * Two questions, in the order they have to be asked. First whether each run
 * is really through — `done` is not that: a run closes when nothing is
 * pending, and an item that failed for good is not pending, and a closed run
 * no longer sees the reports that arrive after it. Then what each method is
 * made of and where two of them differ, as rows over the runs a person picks
 * (by default, per pipeline the run its draft is — what the catalog
 * evaluation reads).
 *
 * The columns stand in the query (`?runs=3,5`), so a comparison can be sent
 * to someone as a link.
 */
const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const pipelineStore = usePipelineStore();
const { kindLabel } = useNodeLabel();

const overview = ref<MethodsOverview | null>(null);
const loading = ref(false);
const error = ref<string | null>(null);
const columns = ref<number[]>([]);

async function detail(res: Response): Promise<string> {
    try {
        const data = await res.json();
        if (typeof data?.detail === "string") return data.detail;
    } catch {
        /* body was not JSON */
    }
    return `HTTP ${res.status}`;
}

/** Asked again while the server counts in the background. */
const POLL_MS = 3000;
let poll: ReturnType<typeof setTimeout> | null = null;

async function load(fresh = false) {
    if (poll) clearTimeout(poll);
    poll = null;
    loading.value = true;
    error.value = null;
    try {
        const res = await fetch(`/api/admin/methods${fresh ? "?fresh=true" : ""}`,
                                { credentials: "include" });
        if (!res.ok) throw new Error(await detail(res));
        const next = (await res.json()) as MethodsOverview;
        const first = !overview.value?.runs.length;
        overview.value = next;
        // The columns are chosen once there is something to choose from, and
        // kept when a recount arrives — a person's choice outlives a count.
        if (first && next.runs.length) columns.value = fromQuery() ?? defaultColumns(next);
        if (next.error) error.value = next.error;
        if (next.computing) poll = setTimeout(() => void load(), POLL_MS);
    } catch (err) {
        error.value = err instanceof Error ? err.message : String(err);
    } finally {
        loading.value = false;
    }
}

onBeforeUnmount(() => {
    if (poll) clearTimeout(poll);
});

/** A count is under way on the server. */
const counting = computed(() => loading.value || !!overview.value?.computing);

/** The columns the address names — only runs that exist and have a graph. */
function fromQuery(): number[] | null {
    const raw = route.query.runs;
    const text = Array.isArray(raw) ? raw[0] : raw;
    if (!text || !overview.value) return null;
    const known = new Set(overview.value.runs.filter((r) => r.graph).map((r) => r.run_id));
    const ids = String(text).split(",").map(Number).filter((id) => known.has(id));
    return ids.length ? ids : null;
}

watch(columns, (ids) => {
    const text = ids.join(",");
    if ((route.query.runs ?? "") === text) return;
    void router.replace({ query: { ...route.query, runs: text || undefined } });
});

onMounted(() => {
    void load();
    // Plugin kinds carry their own names in their manifest; the editor's
    // store is where those arrive.
    void pipelineStore.loadNodeTypes();
});

// Losing admin mid-session leaves the page (fresh entries are blocked by the
// router), like every other page of the tool.
watch(
    () => auth.ready && auth.user?.isAdmin,
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);

const numbers = computed(() => new Intl.NumberFormat(locale.value));

function typeName(id: string): string {
    const type = overview.value?.content_types.find((c) => c.id === id);
    if (!type) return id;
    return type.name_plural[locale.value] ?? type.name_plural.de ?? id;
}

const namer = computed<Namer>(() => ({
    t: (key, params) => t(key, params ?? {}),
    kind: kindLabel,
    type: typeName,
    n: (value) => numbers.value.format(value),
}));

/** When the numbers were counted — a clock time, not a duration — and
 *  whether a newer count is under way. */
const asOf = computed(() => {
    if (!overview.value?.runs.length) return overview.value?.computing ? t("methods.counting") : undefined;
    const when = new Date(overview.value.generated_at);
    if (Number.isNaN(when.getTime())) return undefined;
    const stamp = t("methods.asOf", {
        time: when.toLocaleTimeString(locale.value, { hour: "2-digit", minute: "2-digit" }),
    });
    return overview.value.computing ? `${stamp} · ${t("methods.counting")}` : stamp;
});
</script>

<template>
    <PageShell>
        <template #header>
            <PageHeader :icon="SplitSquareHorizontal" :title="t('methods.title')" :note="asOf">
                <template #actions>
                    <TooltipButton
                        variant="ghost"
                        size="icon-sm"
                        :disabled="counting"
                        :tooltip="t('methods.recount')"
                        @click="load(true)"
                    >
                        <RotateCw class="size-4" :class="counting ? 'motion-safe:animate-spin' : ''" />
                    </TooltipButton>
                </template>

                <CompareTabs current="methods" />
            </PageHeader>
        </template>

        <p v-if="error" class="border-b px-4 py-2 text-xs text-destructive">
            {{ error }}
        </p>

        <ScrollArea class="min-h-0 flex-1">
            <div class="mx-auto w-full max-w-5xl pb-10">
                <p
                    v-if="!overview?.runs.length && counting"
                    class="px-4 py-8 text-center text-sm text-muted-foreground"
                    data-methods-counting
                >
                    {{ t("methods.loading") }}
                </p>
                <p
                    v-else-if="overview && !overview.runs.length && !overview.error"
                    class="px-4 py-8 text-center text-sm text-muted-foreground"
                >
                    {{ t("methods.empty") }}
                </p>
                <template v-else-if="overview?.runs.length">
                    <MethodsCheck :overview="overview" :namer="namer" />
                    <MethodsMatrix
                        v-model:columns="columns"
                        class="mt-8"
                        :overview="overview"
                        :namer="namer"
                    />
                </template>
            </div>
        </ScrollArea>
    </PageShell>
</template>

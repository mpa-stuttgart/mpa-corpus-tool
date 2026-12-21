<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { LoaderCircle, RotateCcw, UserCheck } from "@lucide/vue";
import { Button } from "../../ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from "../../ui/dialog";
import { Input } from "../../ui/input";
import { ScrollArea } from "../../ui/scroll-area";
import { useEditorHost } from "../../host";
import { useRunsStore } from "../../stores/runs";
import { useNodeLabel } from "../../lib/useNodeLabel";
import type { ReviewFact, ReviewItem, ReviewQueue, RunNode } from "../../lib/runs";

/**
 * The review queue of a `human.attributes` step: what is known ABOUT a report,
 * confirmed or corrected by a person.
 *
 * Its sibling `ReviewDialog` reviews a picture, and the difference between the
 * two is the whole reason they are two components. There, one item has one
 * text and the decision is which of several readings to endorse. Here a report
 * has a TABLE of facts, each with its own value, and the interesting thing on
 * screen is the disagreement: the register says one thing about this file and
 * the model another, and a person picks — or types a third.
 *
 * So the middle is a table of the DECLARED fields, not of the stated ones. A
 * fact nothing has said yet is exactly the case somebody is here to settle,
 * and a row that only appeared once a machine had guessed would hide it.
 *
 * Reading is for every signed-in user; the decision buttons are admin, like
 * every other steering control on this page.
 */
const props = defineProps<{
    pipelineId: number;
    /** The RUN whose graph is on screen — its step keys are the ones every
     *  fetch below has to read. */
    runId?: number | null;
    node: RunNode;
}>();
const emit = defineEmits<{ (e: "close"): void }>();

const { t, te, locale } = useI18n();
const { user } = useEditorHost();
const store = useRunsStore();
const { nodeTitle } = useNodeLabel();

const queue = ref<ReviewQueue | null>(null);
const loading = ref(false);
const busy = ref(false);
const tab = ref<"open" | "decided">("open");
const selectedId = ref<number | null>(null);
/** What the person has typed, per field, for the selected report. One value
 *  per line, because a `multi` holds several and a comma is a character that
 *  occurs in a company name. */
const draft = ref<Record<string, string>>({});
const bulkNotice = ref<string | null>(null);

const items = computed<ReviewItem[]>(() =>
    (tab.value === "open" ? queue.value?.open : queue.value?.decided) ?? [],
);
const current = computed<ReviewItem | null>(
    () => items.value.find((i) => i.figure_id === selectedId.value) ?? null,
);
const isAdmin = computed(() => Boolean(user.value?.isAdmin));

async function load(): Promise<void> {
    loading.value = true;
    try {
        queue.value = (await store.loadReview(props.pipelineId, props.node.node_id,
                                              props.runId)) ?? null;
        const list = tab.value === "open" ? queue.value?.open : queue.value?.decided;
        selectedId.value = list?.[0]?.figure_id ?? null;
    } finally {
        loading.value = false;
    }
}

onMounted(() => void load());

watch(tab, () => {
    selectedId.value = items.value[0]?.figure_id ?? null;
});

// The form starts from what the machine says — correcting beats retyping, and
// a blank form would make "leave this one alone" and "empty this one" look the
// same.
watch(current, (item) => {
    const next: Record<string, string> = {};
    for (const fact of item?.facts ?? []) next[fact.field] = fact.live.join("\n");
    draft.value = next;
}, { immediate: true });

/** What a fact is called, in the active locale. The name rides along with the
 *  declaration, so nothing here looks one up. */
function factName(fact: ReviewFact): string {
    return fact.name[locale.value] || fact.name.de || fact.name["en-US"] || fact.field;
}

/** Has the person changed anything about this report. A correction that
 *  matches the machine word for word is an acceptance, and sending it would
 *  pin a copy of the extraction under the review step. */
const edited = computed(() =>
    (current.value?.facts ?? []).some(
        (f) => (draft.value[f.field] ?? "") !== f.live.join("\n")),
);

/** The typed form as the API takes it: one value per line, blanks dropped. A
 *  field the person emptied simply is not stated — this step then says nothing
 *  about it, and whatever the pipeline says stands. */
function values(): Record<string, string[]> {
    const out: Record<string, string[]> = {};
    for (const [field, text] of Object.entries(draft.value)) {
        const lines = text.split("\n").map((v) => v.trim()).filter(Boolean);
        if (lines.length) out[field] = lines;
    }
    return out;
}

async function decide(decision: "accepted" | "corrected" | "rejected"): Promise<void> {
    const item = current.value;
    const q = queue.value;
    if (!item || !q || busy.value) return;
    busy.value = true;
    try {
        const res = await store.decideReview(props.pipelineId, props.node.node_id, {
            figure_id: item.figure_id,
            decision,
            ...(decision === "corrected" ? { values: values() } : {}),
        }, props.runId);
        if (!res) return;
        q.pending_total = res.pending;
        q.open = q.open.filter((i) => i.figure_id !== item.figure_id);
        q.decided = [
            {
                ...item,
                decision: {
                    outcome: decision,
                    decided_by: user.value?.username ?? null,
                    at: new Date().toISOString(),
                },
            },
            ...q.decided,
        ];
        q.counts[decision] = (q.counts[decision] ?? 0) + 1;
        q.decided_total += 1;
        if (tab.value === "open") {
            selectedId.value = q.open[0]?.figure_id ?? null;
            // The page held the first slice of a larger queue: refill it.
            if (!q.open.length && q.pending_total > 0) await load();
        }
    } finally {
        busy.value = false;
    }
}

/**
 * The wholesale pass: every open report is marked as looked at and nothing is
 * written into the corpus. Its sibling skips an item with no statement to
 * adopt; here accepting means "what the pipeline says about this report
 * stands", which is true whether or not anything has been said.
 */
async function acceptAll(): Promise<void> {
    const q = queue.value;
    if (!q || busy.value) return;
    busy.value = true;
    try {
        const res = await store.decideReview(props.pipelineId, props.node.node_id, {
            decision: "accepted",
            all_open: true,
        }, props.runId);
        if (!res) return;
        bulkNotice.value = t("runs.review.attributes.bulkDone",
                             { n: n(res.decided ?? 0) });
        await load();
    } finally {
        busy.value = false;
    }
}

async function reopen(): Promise<void> {
    const item = current.value;
    const q = queue.value;
    if (!item?.decision || !q || busy.value) return;
    busy.value = true;
    try {
        const res = await store.decideReview(props.pipelineId, props.node.node_id, {
            figure_id: item.figure_id,
            decision: "reopen",
        }, props.runId);
        if (!res) return;
        const outcome = item.decision.outcome;
        q.counts[outcome] = Math.max(0, (q.counts[outcome] ?? 0) - 1);
        q.decided_total = Math.max(0, q.decided_total - 1);
        q.pending_total = res.pending;
        q.decided = q.decided.filter((i) => i.figure_id !== item.figure_id);
        // A reopened report loses the correction with the decision, so what it
        // shows again is what the pipeline says — refetched rather than
        // guessed at here.
        await load();
    } finally {
        busy.value = false;
    }
}

function n(value: number): string {
    return value.toLocaleString(locale.value);
}

/** A decision names the port the report left through, so it is spelled where
 *  every other port is. */
function portLabel(port: string): string {
    const key = `pipeline.port.${port}`;
    return te(key) ? t(key) : port;
}

function fmtDate(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
        ? iso
        : d.toLocaleString(locale.value, { dateStyle: "short", timeStyle: "short" });
}
</script>

<template>
    <Dialog :open="true" @update:open="(v: boolean) => !v && emit('close')">
        <DialogContent
            class="flex h-[86vh] w-[95vw] max-w-[1100px] flex-col gap-0 p-0 sm:max-w-[1100px]"
        >
            <DialogHeader class="shrink-0 space-y-1 border-b px-4 py-3 text-left">
                <DialogTitle class="flex items-center gap-2 text-sm font-semibold">
                    <UserCheck class="size-4 text-primary" />
                    {{ nodeTitle(node) }}
                    <span v-if="queue" class="font-normal text-muted-foreground">
                        &#183; {{ t("runs.review.openCount", { n: n(queue.pending_total) }) }}
                        &#183; {{ t("runs.review.decidedCount", { n: n(queue.decided_total) }) }}
                    </span>
                </DialogTitle>
                <DialogDescription class="text-xs">
                    {{ t("runs.review.attributes.hint") }}
                </DialogDescription>
            </DialogHeader>

            <p v-if="loading && !queue" class="px-4 py-8 text-center text-sm text-muted-foreground">
                {{ t("runs.review.loading") }}
            </p>

            <div v-else-if="queue" class="flex min-h-0 flex-1">
                <aside class="flex w-72 shrink-0 flex-col border-r">
                    <div class="flex shrink-0 items-center gap-1 border-b p-2">
                        <button
                            class="rounded-full px-3 py-1 text-xs"
                            :class="tab === 'open' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground'"
                            @click="tab = 'open'"
                        >
                            {{ t("runs.review.tabOpen", { n: n(queue.pending_total) }) }}
                        </button>
                        <button
                            class="rounded-full px-3 py-1 text-xs"
                            :class="tab === 'decided' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground'"
                            @click="tab = 'decided'"
                        >
                            {{ t("runs.review.tabDecided", { n: n(queue.decided_total) }) }}
                        </button>
                    </div>

                    <div
                        v-if="isAdmin && queue.pending_total > 0"
                        class="shrink-0 border-b px-2 py-2"
                    >
                        <Button
                            size="sm"
                            variant="outline"
                            class="h-7 w-full"
                            :disabled="busy"
                            @click="acceptAll"
                        >
                            <LoaderCircle v-if="busy" class="size-3.5 animate-spin" />
                            {{ t("runs.review.bulkAccept", { n: n(queue.pending_total) }) }}
                        </Button>
                        <p class="mt-1 px-1 text-[11px] leading-snug text-muted-foreground">
                            {{ t("runs.review.attributes.bulkHint") }}
                        </p>
                    </div>
                    <p
                        v-if="bulkNotice"
                        class="shrink-0 border-b px-3 py-2 text-[11px] text-muted-foreground"
                    >
                        {{ bulkNotice }}
                    </p>

                    <ScrollArea class="min-h-0 flex-1">
                        <ul class="p-1">
                            <li v-for="item in items" :key="item.figure_id">
                                <button
                                    class="w-full truncate rounded-md px-2 py-1.5 text-left text-xs"
                                    :class="item.figure_id === selectedId
                                        ? 'bg-primary/10 text-primary'
                                        : 'hover:bg-muted/60'"
                                    @click="selectedId = item.figure_id"
                                >
                                    {{ item.filename }}
                                </button>
                            </li>
                        </ul>
                        <p
                            v-if="!items.length"
                            class="px-3 py-6 text-center text-xs text-muted-foreground"
                        >
                            {{ t("runs.review.empty") }}
                        </p>
                    </ScrollArea>
                </aside>

                <!-- One report: every declared fact, what each step says about
                     it, and the box the person corrects it in. -->
                <section v-if="current" class="flex min-h-0 flex-1 flex-col">
                    <ScrollArea class="min-h-0 flex-1">
                        <div class="space-y-3 p-4">
                            <h3 class="text-sm font-medium">{{ current.filename }}</h3>
                            <p
                                v-if="current.decision"
                                class="rounded-md bg-muted/50 px-3 py-2 text-[11px] text-muted-foreground"
                            >
                                {{ portLabel(current.decision.outcome) }}
                                &#183; {{ current.decision.decided_by || "—" }}
                                &#183; {{ fmtDate(current.decision.at) }}
                            </p>

                            <div
                                v-for="fact in current.facts"
                                :key="fact.field"
                                class="rounded-[10px] border p-3"
                            >
                                <div class="flex flex-wrap items-baseline gap-2">
                                    <span class="text-xs font-medium">{{ factName(fact) }}</span>
                                    <span class="font-mono text-[10px] text-muted-foreground">
                                        {{ fact.field }} &#183; {{ fact.type }}
                                    </span>
                                </div>
                                <!-- Who says what. The disagreement IS the
                                     reason somebody is looking, so it is shown
                                     rather than resolved away. -->
                                <ul
                                    v-if="fact.said.length"
                                    class="mt-1.5 space-y-0.5 text-[11px] text-muted-foreground"
                                >
                                    <li v-for="said in fact.said" :key="said.node_id">
                                        <span class="font-mono">{{ said.label || said.node_id }}</span>
                                        &#183; {{ said.values.join(", ") }}
                                    </li>
                                </ul>
                                <p v-else class="mt-1.5 text-[11px] text-muted-foreground">
                                    {{ t("runs.review.attributes.unstated") }}
                                </p>
                                <textarea
                                    v-if="fact.type === 'multi' || fact.type === 'text'"
                                    v-model="draft[fact.field]"
                                    rows="3"
                                    class="mt-2 w-full rounded-md border bg-background px-2 py-1.5 text-xs"
                                    :disabled="!isAdmin || Boolean(current.decision)"
                                    :placeholder="t('runs.review.attributes.perLine')"
                                />
                                <Input
                                    v-else
                                    v-model="draft[fact.field]"
                                    class="mt-2 h-8 text-xs"
                                    :disabled="!isAdmin || Boolean(current.decision)"
                                />
                            </div>
                        </div>
                    </ScrollArea>

                    <footer
                        v-if="isAdmin"
                        class="flex shrink-0 flex-wrap items-center gap-2 border-t px-4 py-3"
                    >
                        <template v-if="!current.decision">
                            <Button size="sm" :disabled="busy || !edited"
                                    @click="decide('corrected')">
                                {{ t("runs.review.attributes.correct") }}
                            </Button>
                            <Button size="sm" variant="outline" :disabled="busy"
                                    @click="decide('accepted')">
                                {{ t("runs.review.attributes.accept") }}
                            </Button>
                            <Button size="sm" variant="ghost" :disabled="busy"
                                    @click="decide('rejected')">
                                {{ t("runs.review.reject") }}
                            </Button>
                            <p class="ml-auto text-[11px] text-muted-foreground">
                                {{ t("runs.review.attributes.acceptHint") }}
                            </p>
                        </template>
                        <Button v-else size="sm" variant="outline" :disabled="busy"
                                @click="reopen">
                            <RotateCcw class="size-3.5" />
                            {{ t("runs.review.reopen") }}
                        </Button>
                    </footer>
                </section>
            </div>
        </DialogContent>
    </Dialog>
</template>

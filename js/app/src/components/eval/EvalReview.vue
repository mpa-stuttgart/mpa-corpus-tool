<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Check, ChevronDown, ChevronRight, Eye, Scale } from "@lucide/vue";
import EvalAnswerCard from "./EvalAnswerCard.vue";
import FilePeek from "@/components/plugins/FilePeek.vue";
import type { ItemAddress } from "@/lib/citations";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
    useEvalLabStore,
    type EvalQuestionDetail,
    type EvalQuestionRow,
} from "@/stores/evalLab";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * The acceptance pass: question by question, the answers side by side (or
 * stacked from three up), voted blind. The letters are fixed per question
 * (server-side shuffle), configuration names, judge verdicts and timings sit
 * in the `reveal` block and appear only after the own vote — or on explicit
 * uncovering, which the saved vote then carries as `revealed` so the tally
 * can say how blind it was. Citations open the report page as an overlay;
 * the review never leaves the screen.
 */
const props = defineProps<{ runId: number; refreshKey?: number }>();

const { t } = useI18n();
const store = useEvalLabStore();

const questions = ref<EvalQuestionRow[]>([]);
const detail = ref<EvalQuestionDetail | null>(null);
const selectedId = ref<number | null>(null);
const loading = ref(false);
const error = ref<string | null>(null);
const notes = ref("");
const revealedEarly = ref(false);
const showGroundTruth = ref(false);
const showOthers = ref(false);

const peek = ref<{ file: string; item: ItemAddress | null;
                   highlight: string[] } | null>(null);

async function loadQuestions(keepSelection = true) {
    try {
        questions.value = await store.loadQuestions(props.runId);
        error.value = null;
        if (!keepSelection || selectedId.value === null) {
            // Start at the first question that still lacks the own vote.
            const next = questions.value.find((q) => !q.my_review) ?? questions.value[0];
            if (next) await select(next.id);
        }
    } catch (e) {
        error.value = (e as Error).message;
    }
}

async function select(questionId: number) {
    selectedId.value = questionId;
    loading.value = true;
    revealedEarly.value = false;
    showGroundTruth.value = false;
    showOthers.value = false;
    try {
        detail.value = await store.loadQuestion(props.runId, questionId);
        notes.value = detail.value.my_review?.notes ?? "";
        error.value = null;
    } catch (e) {
        error.value = (e as Error).message;
    } finally {
        loading.value = false;
    }
}

onMounted(() => void loadQuestions(false));
watch(() => props.refreshKey, () => void loadQuestions());
watch(() => props.runId, () => {
    selectedId.value = null;
    detail.value = null;
    void loadQuestions(false);
});

const revealed = computed(() => !!detail.value?.my_review || revealedEarly.value);
const votedCount = computed(() => questions.value.filter((q) => q.my_review).length);

/** Stacked from three answers up; two compare best side by side. */
const gridClass = computed(() =>
    (detail.value?.items.length ?? 0) <= 2
        ? "grid gap-3 lg:grid-cols-2"
        : "flex flex-col gap-3");

async function vote(verdict: "pick" | "tie" | "none", itemId?: number) {
    if (!detail.value) return;
    try {
        detail.value = await store.saveReview(props.runId, detail.value.question_id, {
            verdict,
            best_item_id: verdict === "pick" ? itemId : null,
            notes: notes.value.trim() || null,
            revealed: revealedEarly.value,
        });
        error.value = null;
        await loadQuestions();
    } catch (e) {
        error.value = (e as Error).message;
    }
}

/** Jump onward after a vote — the next question without one. */
async function nextUnvoted() {
    const next = questions.value.find((q) => !q.my_review && q.id !== selectedId.value);
    if (next) await select(next.id);
}

function revealInfo(itemId: number) {
    return revealed.value ? (detail.value?.reveal[String(itemId)] ?? null) : null;
}

function letterOf(itemId: number | null | undefined): string {
    if (!itemId || !detail.value) return "?";
    return detail.value.items.find((i) => i.item_id === itemId)?.letter ?? "?";
}

function verdictLabel(verdict: string | null): string {
    if (verdict === "richtig" || verdict === "teilweise" || verdict === "falsch") {
        return t(`evalLab.judge.${verdict}`);
    }
    return verdict ?? "";
}
</script>

<template>
    <div class="flex h-full min-h-0">
        <!-- Question rail -->
        <aside class="flex w-64 shrink-0 flex-col border-r">
            <div class="border-b px-3 py-2 text-xs text-muted-foreground">
                {{ t("evalLab.review.progress", { done: votedCount, total: questions.length }) }}
            </div>
            <ScrollArea class="min-h-0 flex-1">
                <button
                    v-for="q in questions"
                    :key="q.id"
                    type="button"
                    class="flex w-full items-center gap-2 border-b px-3 py-2 text-left text-xs last:border-b-0 hover:bg-accent/50"
                    :class="q.id === selectedId ? 'bg-accent/60' : ''"
                    @click="select(q.id)"
                >
                    <span class="w-6 shrink-0 tabular-nums text-muted-foreground">{{ q.position }}.</span>
                    <span class="min-w-0 flex-1 truncate">{{ q.question }}</span>
                    <TooltipHint v-if="q.items.open" :text="t('evalLab.review.stillComputing')">
                        <span class="size-2 shrink-0 animate-pulse rounded-full bg-primary/60" />
                    </TooltipHint>
                    <span v-else-if="q.items.error && !q.items.done" class="shrink-0 text-destructive">!</span>
                    <Check v-if="q.my_review" class="size-3.5 shrink-0 text-primary" />
                </button>
            </ScrollArea>
        </aside>

        <!-- Question detail -->
        <div class="flex min-w-0 flex-1 flex-col">
            <p v-if="error" class="px-4 py-3 text-xs text-destructive">{{ error }}</p>
            <p v-else-if="!detail && !loading" class="px-4 py-6 text-center text-sm text-muted-foreground">
                {{ t("evalLab.review.empty") }}
            </p>

            <template v-if="detail">
                <div class="border-b px-4 py-3">
                    <div class="flex items-baseline gap-2">
                        <span class="text-xs text-muted-foreground">
                            {{ t("evalLab.review.questionOf", {
                                n: detail.position, total: questions.length }) }}
                        </span>
                        <span class="flex-1" />
                        <button
                            v-if="!revealed"
                            type="button"
                            class="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                            @click="revealedEarly = true"
                        >
                            <Eye class="size-3.5" />
                            {{ t("evalLab.review.reveal") }}
                        </button>
                    </div>
                    <p class="mt-1 text-sm font-medium">{{ detail.question }}</p>
                    <button
                        v-if="detail.ground_truth"
                        type="button"
                        class="mt-2 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                        @click="showGroundTruth = !showGroundTruth"
                    >
                        <component :is="showGroundTruth ? ChevronDown : ChevronRight" class="size-3.5" />
                        {{ t("evalLab.review.groundTruth") }}
                    </button>
                    <p v-if="showGroundTruth && detail.ground_truth" class="mt-1 rounded-md bg-muted/40 px-3 py-2 text-xs whitespace-pre-wrap">
                        {{ detail.ground_truth }}
                    </p>
                </div>

                <ScrollArea class="min-h-0 flex-1">
                    <div class="px-4 py-3" :class="gridClass">
                        <EvalAnswerCard
                            v-for="item in detail.items"
                            :key="item.item_id"
                            :item="item"
                            :reveal="revealInfo(item.item_id)"
                            @open-source="peek = $event"
                        />
                    </div>

                    <!-- After the vote (or uncovering): judge verdicts + the room -->
                    <div v-if="revealed" class="border-t px-4 py-3 text-xs">
                        <h3 class="mb-2 flex items-center gap-1.5 font-medium">
                            <Scale class="size-3.5" />
                            {{ t("evalLab.review.judgeHeading") }}
                        </h3>
                        <div v-for="item in detail.items" :key="item.item_id" class="mb-2">
                            <template v-for="j in (detail.reveal[String(item.item_id)]?.judgments ?? [])" :key="j.kind + String(j.item_id)">
                                <p v-if="j.kind === 'gt'" class="text-muted-foreground">
                                    <span class="font-medium text-foreground">{{ item.letter }}:</span>
                                    {{ verdictLabel(j.verdict) }}
                                    <span class="tabular-nums">({{ j.score }} {{ t("evalLab.judge.points") }})</span>
                                    <template v-if="j.rationale"> — {{ j.rationale }}</template>
                                </p>
                                <p v-else-if="j.kind === 'rank'" class="text-muted-foreground">
                                    <span class="font-medium text-foreground">{{ item.letter }}:</span>
                                    {{ t("evalLab.judge.rank", { rank: j.score }) }}
                                </p>
                            </template>
                        </div>
                        <p v-if="detail.rank_note?.rationale" class="text-muted-foreground">
                            {{ detail.rank_note.rationale }}
                        </p>
                        <p v-if="!Object.values(detail.reveal).some((r) => r.judgments.length)" class="text-muted-foreground">
                            {{ t("evalLab.review.noJudgments") }}
                        </p>

                        <template v-if="detail.reviews.length">
                            <button
                                type="button"
                                class="mt-3 inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
                                @click="showOthers = !showOthers"
                            >
                                <component :is="showOthers ? ChevronDown : ChevronRight" class="size-3.5" />
                                {{ t("evalLab.review.allVotes", { n: detail.reviews.length }) }}
                            </button>
                            <ul v-if="showOthers" class="mt-1 space-y-0.5 text-muted-foreground">
                                <li v-for="(r, i) in detail.reviews" :key="i">
                                    {{ r.username }}:
                                    <template v-if="r.verdict === 'pick'">
                                        {{ t("evalLab.review.votedFor", { letter: letterOf(r.best_item_id) }) }}
                                    </template>
                                    <template v-else>{{ t(`evalLab.review.verdict_${r.verdict}`) }}</template>
                                    <template v-if="r.revealed"> ({{ t("evalLab.review.sawNames") }})</template>
                                    <template v-if="r.notes"> — {{ r.notes }}</template>
                                </li>
                            </ul>
                        </template>
                    </div>
                </ScrollArea>

                <!-- Vote bar -->
                <footer class="border-t px-4 py-2.5">
                    <div class="flex flex-wrap items-center gap-2">
                        <Button
                            v-for="item in detail.items.filter((i) => i.status === 'done')"
                            :key="item.item_id"
                            size="sm"
                            :variant="detail.my_review?.best_item_id === item.item_id ? 'default' : 'outline'"
                            @click="vote('pick', item.item_id)"
                        >
                            {{ t("evalLab.review.pickBest", { letter: item.letter }) }}
                        </Button>
                        <Button
                            size="sm"
                            :variant="detail.my_review?.verdict === 'tie' ? 'default' : 'outline'"
                            @click="vote('tie')"
                        >
                            {{ t("evalLab.review.verdict_tie") }}
                        </Button>
                        <Button
                            size="sm"
                            :variant="detail.my_review?.verdict === 'none' ? 'default' : 'outline'"
                            @click="vote('none')"
                        >
                            {{ t("evalLab.review.verdict_none") }}
                        </Button>
                        <Input
                            v-model="notes"
                            class="h-8 min-w-40 flex-1 text-xs"
                            :placeholder="t('evalLab.review.notesPlaceholder')"
                        />
                        <Button
                            v-if="detail.my_review"
                            size="sm"
                            variant="ghost"
                            @click="nextUnvoted"
                        >
                            {{ t("evalLab.review.next") }}
                        </Button>
                    </div>
                </footer>
            </template>
        </div>

        <FilePeek
            :file="peek?.file ?? null"
            :item="peek?.item"
            :highlight="peek?.highlight"
            @close="peek = null"
        />
    </div>
</template>

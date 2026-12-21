<script setup lang="ts">
import { claimAround } from "@/lib/claim";
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
    Check,
    ChevronDown,
    ChevronLeft,
    ChevronRight,
    CircleAlert,
    Copy,
    Cpu,
    FastForward,
    FileText,
    GitBranch,
    LoaderCircle,
    Pencil,
    RotateCcw,
    TextQuote,
} from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import DictationButton from "@/components/DictationButton.vue";
import AgentStepRow from "./AgentStepRow.vue";
import AgentThinking from "./AgentThinking.vue";
import AgentCompactStep from "./AgentCompactStep.vue";
import AgentLedgerStep from "./AgentLedgerStep.vue";
import AgentVerifyStep from "./AgentVerifyStep.vue";
import AgentToolStep from "./AgentToolStep.vue";
import ItemLightbox, { type LightboxItem } from "./ItemLightbox.vue";
import { renderAnswer, renderMarkdown } from "@/lib/markdown";
import { verdictMarks } from "@/lib/agentStream";
import { referenceSegments } from "@/lib/references";
import { parseQuotes, quoteHighlightTerms, quotePreview, quoteTarget } from "@/lib/quotes";
import { CHAT_QUOTE_JUMP } from "@/lib/quoteJump";
import { useAgent, type ChatMessage, type VerifyStep } from "@/composables/useAgent";
import { appendDictation } from "@/composables/useSpeechInput";
import { useViewerStore } from "@/stores/viewer";
import { useSourcesStore } from "@/stores/sources";
import { useStreamReveal } from "@/composables/useStreamReveal";
import { TooltipHint } from "@/components/ui/tooltip";
import { ScrollArea, ScrollThumb } from "@/components/ui/scroll-area";

/**
 * One entry in the conversation: a user prompt (filled bubble) or an agent turn
 * (live step tree + markdown answer with `[n]` citations, or a clarifying
 * question / error / expired-session state).
 *
 * User prompts reveal copy / edit / retry actions on hover and, once a turn has
 * alternate versions (from an edit or retry), a `< 1/2 >` switcher. Agent turns
 * carry a persistent copy / retry / fork ("new chat from here") action bar.
 * Actions bubble up to the chat with this message's `index`.
 */
const props = defineProps<{ message: ChatMessage; index: number }>();
const emit = defineEmits<{
    /** A citation number was clicked; `claim` is the sentence it stands
     *  behind (lib/claim), absent where the click came from a list. */
    citation: [nr: number, claim?: string];
    openReference: [file: string];
    pickOption: [text: string];
    restart: [];
    edit: [index: number, text: string];
    retry: [index: number];
    newChatFrom: [index: number];
    switchVersion: [index: number, version: number];
}>();

const { t } = useI18n();
const agent = useAgent();
const busy = agent.streaming;

// Narrow the union once so the template can access role-specific fields
// (vue-tsc does not narrow `message` across v-if/v-else branches).
const userMsg = computed(() => (props.message.role === "user" ? props.message : null));
const agentMsg = computed(() => (props.message.role === "agent" ? props.message : null));

// Passages the user quoted into this question travel inside its text (see
// lib/quotes) — split them back off so the bubble shows the question, with the
// quotes as folded chips above it rather than as a wall of quoted lines. A
// prompt without quotes comes back unchanged.
const parsedPrompt = computed(() => (userMsg.value ? parseQuotes(userMsg.value.text) : null));
const promptQuotes = computed(() => parsedPrompt.value?.quotes ?? []);
/** The quote unfolded to its full passage, by index. */
const openQuote = ref<number | null>(null);

// Where each quote leads back to: a report page, or — with no document in the
// label — a passage somewhere above in this conversation.
const viewer = useViewerStore();
const jumpInChat = inject(CHAT_QUOTE_JUMP, null);
const quoteTargets = computed(() => promptQuotes.value.map((q) => quoteTarget(q.label)));

/**
 * Follow a quote back to where it was taken from: the reader opens the report
 * with the passage marked, a chat quote scrolls the conversation to the
 * sentence it came from. A source that is no longer there (an edited-away turn)
 * falls back to unfolding the passage here — it is still the passage that was
 * asked about.
 *
 * The report and not the place within it: a quote in a SENT prompt is text, and
 * all that is left of where it came from is its label. The marked terms are
 * what carry a reader to the passage, and they survive.
 */
function goToQuote(index: number) {
    const quote = promptQuotes.value[index];
    const target = quoteTargets.value[index];
    if (target) {
        viewer.openDocument(target.file, quoteHighlightTerms(quote.text));
        return;
    }
    if (!jumpInChat?.(quote.text, props.index)) openQuote.value = index;
}

// A sent prompt is shown as static text with its `#` document references marked
// as clickable, numbered badges (the composer's live pills, made permanent — see
// lib/references). Falls back to a single plain run when the turn has no
// references, so an ordinary prompt renders exactly as before.
const promptSegments = computed(() =>
    userMsg.value && parsedPrompt.value
        ? referenceSegments(parsedPrompt.value.body, userMsg.value.references ?? [])
        : [],
);

// The answer is shown at a reading pace while it streams, never half-formed
// (lib/streamReveal): one can read along instead of chasing bursts. Its
// `[Quelle N]` are pills from the moment they show, off the live registry —
// the answer's own `sources` only arrive with the final result.
const streaming = computed(() => agentMsg.value?.status === "streaming");
const sourcesStore = useSourcesStore();
const { shown: shownAnswer, revealing } = useStreamReveal(
    () => agentMsg.value?.answer,
    () => streaming.value,
);
// A row that joins while the turn runs fades up (motion.css `motion-stream`);
// a reopened conversation stands as it is.
const rowIn = computed(() => (streaming.value ? "motion-stream-in" : ""));
const liveCited = computed(() =>
    streaming.value || revealing.value ? sourcesStore.agentSources.map((s) => s.no) : [],
);
// The check's marks on the citations (2026-10-13): what the cited page said
// about the sentence a number stands in, off the newest verify row.
const marks = computed(() => (agentMsg.value ? verdictMarks(agentMsg.value) : undefined));
/** Sentences of the answer being corrected right now (2026-11-06, "An
 *  answer stays in place while a sentence is corrected"): the answer
 *  stays where it is and says so; the marked citations show which. */
const mending = computed(() => {
    const steps = agentMsg.value?.steps ?? [];
    for (let i = steps.length - 1; i >= 0; i--) {
        const s = steps[i];
        if (s.kind === "verify") return s.active ? ((s as VerifyStep).mending ?? 0) : 0;
    }
    return 0;
});
const answerHtml = computed(() =>
    agentMsg.value && shownAnswer.value
        ? renderAnswer(shownAnswer.value, agentMsg.value.sources, liveCited.value, marks.value)
        : "",
);
const questionHtml = computed(() =>
    agentMsg.value?.question ? renderMarkdown(agentMsg.value.question) : "",
);

// The step tree shows a trailing "working" indicator while the agent is busy
// but no individual step is currently active and no answer is streaming yet
// (e.g. between rounds, or while the model warms up before the first token).
const idle = computed(
    () =>
        agentMsg.value?.status === "streaming" &&
        !agentMsg.value.steps.some((s) => s.active) &&
        !agentMsg.value.answer,
);
// Between two steps it is shown only once the gap lasts: that gap is a few
// hundred ms, and a row that flashed up and vanished there — its rail line
// changing length with it — was most of what made a running research look
// restless. Before the first step it stands at once: that is the answer to
// having just asked.
const WORKING_ROW_DELAY_MS = 450;
const working = ref(false);
let workingTimer: ReturnType<typeof setTimeout> | undefined;
watch(
    idle,
    (now) => {
        clearTimeout(workingTimer);
        if (!now) working.value = false;
        else if (!agentMsg.value?.steps.length) working.value = true;
        else workingTimer = setTimeout(() => (working.value = true), WORKING_ROW_DELAY_MS);
    },
    { immediate: true },
);
onBeforeUnmount(() => clearTimeout(workingTimer));

// The last rail row: the trailing step, unless the "working" row follows it.
function isLastStep(i: number): boolean {
    return !working.value && i === (agentMsg.value?.steps.length ?? 0) - 1;
}

// --- Inline answer clicks: figures open the gallery, `[n]` open the source ---

const galleryOpen = ref(false);
const galleryItems = ref<LightboxItem[]>([]);
const galleryStart = ref(0);

/** Delegate clicks inside the rendered answer: an inline figure opens the
 *  fullscreen gallery (the source page is only reachable from there), a `[n]`
 *  citation button opens the cited report. */
function onAnswerClick(event: MouseEvent) {
    const el = event.target as HTMLElement;
    const figEl = el.closest<HTMLElement>(".agent-fig");
    if (figEl) {
        openGallery(figEl, event.currentTarget as HTMLElement);
        return;
    }
    const cite = el.closest<HTMLElement>("button.citation");
    if (!cite) return;
    const nr = Number(cite.dataset.citation);
    if (Number.isFinite(nr)) emit("citation", nr, claimAround(cite));
}

/** Collect every inline item of this answer into a gallery, starting on the
 *  clicked one. Read from the rendered DOM so the order matches the answer.
 *
 *  The ADDRESS comes along, not just the picture URL: the gallery hands the
 *  item to whoever owns its type, and only that plugin knows what one of these
 *  looks like when it is not a picture. `markdown.ts` writes the attributes. */
function openGallery(clicked: HTMLElement, root: HTMLElement) {
    const nodes = Array.from(root.querySelectorAll<HTMLElement>(".agent-fig"));
    if (!nodes.length) return;
    galleryItems.value = nodes.map((node) => ({
        no: Number(node.dataset.citation),
        src: node.querySelector("img")?.getAttribute("src") ?? "",
        caption: node.querySelector(".agent-fig-cap")?.textContent?.trim() || "",
        itemType: node.dataset.itemType || undefined,
        itemId: numberOr(node.dataset.itemId),
        fileId: numberOr(node.dataset.fileId),
        fileVersion: numberOr(node.dataset.fileVersion),
        locator: parseLocator(node.dataset.locator),
    }));
    galleryStart.value = Math.max(0, nodes.indexOf(clicked));
    galleryOpen.value = true;
}

function numberOr(value: string | undefined): number | undefined {
    const n = Number(value);
    return value !== undefined && Number.isFinite(n) ? n : undefined;
}

/** The locator, which the host stored and never parsed. A malformed one is
 *  nothing rather than an exception: the embed still has the address. */
function parseLocator(value: string | undefined): Record<string, unknown> | undefined {
    if (!value) return undefined;
    try {
        const parsed = JSON.parse(value);
        return parsed && typeof parsed === "object" ? parsed : undefined;
    } catch {
        return undefined;
    }
}

// --- Copy (both roles) ----------------------------------------------------

const copied = ref(false);
let copyTimer: ReturnType<typeof setTimeout> | undefined;
async function copy(text: string) {
    if (!text) return;
    try {
        await navigator.clipboard.writeText(text);
        copied.value = true;
        clearTimeout(copyTimer);
        copyTimer = setTimeout(() => (copied.value = false), 1500);
    } catch {
        // Clipboard denied (e.g. insecure context) — nothing to recover, no-op.
    }
}

// --- User turn: edit + versions -------------------------------------------

const editing = ref(false);
const draft = ref("");
const dictationActive = ref(false);
const dictationError = ref<string | null>(null);
const editBox = ref<HTMLTextAreaElement | null>(null);

function startEdit() {
    if (!userMsg.value) return;
    draft.value = userMsg.value.text;
    editing.value = true;
    void nextTick(() => {
        const el = editBox.value;
        el?.focus();
        el?.setSelectionRange(el.value.length, el.value.length);
    });
}
function cancelEdit() {
    editing.value = false;
    draft.value = "";
}
function saveEdit() {
    if (dictationActive.value) return;
    const text = draft.value.trim();
    if (!text) return;
    editing.value = false;
    emit("edit", props.index, text);
}
function acceptEditDictation(text: string) {
    draft.value = appendDictation(draft.value, text);
}
function onEditKeydown(event: KeyboardEvent) {
    if (event.key === "Escape") {
        event.preventDefault();
        cancelEdit();
    } else if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        saveEdit();
    }
}
// A re-run replaces the live path; drop a half-finished edit if this turn changes.
watch(() => userMsg.value?.text, cancelEdit);

const versionCount = computed(() => userMsg.value?.branches?.length ?? 0);
const activeVersion = computed(() => userMsg.value?.active ?? 0);
const hasVersions = computed(() => versionCount.value > 1);

function stepVersion(delta: number) {
    const next = activeVersion.value + delta;
    if (next < 0 || next >= versionCount.value) return;
    emit("switchVersion", props.index, next);
}

// --- Agent turn: action bar -----------------------------------------------

// Not while the answer is still being revealed: the actions would stand under
// a text that is still growing, and be pushed down line by line.
const agentSettled = computed(
    () =>
        (agentMsg.value?.status === "answer" || agentMsg.value?.status === "question") &&
        !revealing.value,
);
const agentCopyText = computed(() => agentMsg.value?.answer ?? agentMsg.value?.question ?? "");
</script>

<template>
    <!-- User prompt -->
    <div
        v-if="userMsg"
        data-quote-source="user"
        :data-quote-index="index"
        class="group flex flex-col items-end gap-1"
    >
        <!-- Inline editor: resets the conversation to this point on save -->
        <div v-if="editing" class="w-full max-w-[95%] rounded-2xl border bg-card p-2">
            <div class="group/scroll relative">
                <textarea
                    ref="editBox"
                    v-model="draft"
                    rows="2"
                    class="block max-h-64 min-h-16 w-full resize-y bg-transparent px-1 text-sm outline-none"
                    @keydown="onEditKeydown"
                />
                <ScrollThumb :target="editBox" />
            </div>
            <p v-if="dictationError" class="mt-1 px-1 text-xs text-destructive">
                {{ dictationError }}
            </p>
            <div class="mt-1 flex items-center justify-end gap-1.5">
                <DictationButton
                    v-model:active="dictationActive"
                    v-model:error="dictationError"
                    :disabled="busy"
                    @text="acceptEditDictation"
                />
                <Button variant="ghost" size="sm" @click="cancelEdit">
                    {{ t("actions.cancel") }}
                </Button>
                <Button
                    size="sm"
                    :disabled="!draft.trim() || busy || dictationActive"
                    @click="saveEdit"
                >
                    {{ t("agent.actions.saveEdit") }}
                </Button>
            </div>
        </div>

        <template v-else>
            <div
                class="max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-3 py-2 text-sm whitespace-pre-wrap text-primary-foreground"
            ><!-- Quoted passages: folded to a line each. They went out with the
                     question, so they stay reachable — but the question is what
                     the bubble is about. The line leads back to where the passage
                     came from, the chevron shows it right here. --><div
                    v-if="promptQuotes.length"
                    class="mb-1.5 flex flex-col gap-1"
                ><div
                        v-for="(quote, qi) in promptQuotes"
                        :key="qi"
                        data-quote-chip
                        class="rounded-md bg-primary-foreground/15 text-xs"
                    ><div class="flex items-start"><TooltipHint
                                :text="quoteTargets[qi] ? t('quote.openSource') : t('quote.jumpToChat')"
                            ><button
                                    type="button"
                                    class="flex min-w-0 flex-1 items-start gap-1.5 rounded-md px-2 py-1 text-left hover:bg-primary-foreground/20"
                                    @click="goToQuote(qi)"
                                ><TextQuote class="mt-0.5 size-3.5 shrink-0 opacity-80" /><span
                                        class="min-w-0 flex-1"
                                    ><span class="block font-medium opacity-90">{{
                                            quote.label
                                        }}</span><span class="block truncate opacity-80">{{
                                            quotePreview(quote.text, 80)
                                        }}</span></span></button></TooltipHint><button
                            type="button"
                            class="shrink-0 rounded-md px-1.5 py-1.5 hover:bg-primary-foreground/20"
                            :aria-expanded="openQuote === qi"
                            :aria-label="openQuote === qi ? t('quote.collapse') : t('quote.expand')"
                            @click="openQuote = openQuote === qi ? null : qi"
                        ><ChevronDown
                                class="size-3.5 opacity-80 transition-transform"
                                :class="{ 'rotate-180': openQuote === qi }"
                            /></button></div><ScrollArea
                        v-if="openQuote === qi"
                        class="max-h-40"
                    ><p
                            class="px-2 pb-1.5 opacity-80"
                        >{{ quote.text }}</p></ScrollArea></div></div><template v-for="(seg, i) in promptSegments" :key="i"><TooltipHint
                        v-if="seg.ref"
                        :text="seg.ref.title || seg.ref.label"
                    ><button
                            type="button"
                            class="reference-badge"
                            @click="seg.ref && emit('openReference', seg.ref.file)"
                        ><FileText
                                class="size-3 shrink-0"
                            /><span class="min-w-0 truncate">{{ seg.ref.label }}</span></button></TooltipHint><template
                        v-else
                        >{{ seg.text }}</template
                    ></template></div>

            <!-- Hover actions, then the persistent version switcher (kept at the
                 right edge so it does not float alone under the bubble). -->
            <div class="flex h-6 items-center gap-0.5 text-muted-foreground">
                <div
                    class="flex items-center gap-0.5 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100"
                >
                    <TooltipButton
                        variant="ghost"
                        size="icon-xs"
                        :tooltip="copied ? t('agent.actions.copied') : t('agent.actions.copy')"
                        @click="copy(userMsg.text)"
                    >
                        <Check v-if="copied" class="size-3.5 text-primary" />
                        <Copy v-else class="size-3.5" />
                    </TooltipButton>
                    <TooltipButton
                        variant="ghost"
                        size="icon-xs"
                        :disabled="busy"
                        :tooltip="t('agent.actions.edit')"
                        @click="startEdit"
                    >
                        <Pencil class="size-3.5" />
                    </TooltipButton>
                    <TooltipButton
                        variant="ghost"
                        size="icon-xs"
                        :disabled="busy"
                        :tooltip="t('agent.actions.retry')"
                        @click="emit('retry', index)"
                    >
                        <RotateCcw class="size-3.5" />
                    </TooltipButton>
                </div>

                <div v-if="hasVersions" class="flex items-center gap-0.5 text-xs">
                    <button
                        type="button"
                        class="rounded p-0.5 hover:text-foreground disabled:opacity-40 disabled:hover:text-muted-foreground"
                        :disabled="activeVersion === 0"
                        :aria-label="t('agent.actions.prevVersion')"
                        @click="stepVersion(-1)"
                    >
                        <ChevronLeft class="size-3.5" />
                    </button>
                    <span class="tabular-nums">{{ activeVersion + 1 }}/{{ versionCount }}</span>
                    <button
                        type="button"
                        class="rounded p-0.5 hover:text-foreground disabled:opacity-40 disabled:hover:text-muted-foreground"
                        :disabled="activeVersion === versionCount - 1"
                        :aria-label="t('agent.actions.nextVersion')"
                        @click="stepVersion(1)"
                    >
                        <ChevronRight class="size-3.5" />
                    </button>
                </div>
            </div>
        </template>
    </div>

    <!-- Agent turn -->
    <div
        v-else-if="agentMsg"
        data-quote-source="agent"
        :data-quote-index="index"
        class="group min-w-0 space-y-2"
    >
        <!-- Live step tree -->
        <div v-if="agentMsg.steps.length || working" data-tour="agent.steps">
            <template v-for="(step, i) in agentMsg.steps" :key="step.key">
                <AgentThinking
                    :class="rowIn"
                    v-if="step.kind === 'thinking'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <AgentToolStep
                    :class="rowIn"
                    v-else-if="step.kind === 'tool'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                    :researching="agentMsg.status === 'streaming'"
                    :message="agentMsg"
                />
                <!-- The transcript condensed before a round (2026-09-26). -->
                <AgentCompactStep
                    :class="rowIn"
                    v-else-if="step.kind === 'compact'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <!-- The answer checked against its pages (2026-10-13). -->
                <AgentVerifyStep
                    :class="rowIn"
                    v-else-if="step.kind === 'verify'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <!-- The lead's ledger after a round (2026-10-13). -->
                <AgentLedgerStep
                    :class="rowIn"
                    v-else-if="step.kind === 'ledger'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <AgentStepRow v-else-if="step.kind === 'model'" :class="rowIn" :first="i === 0" :last="isLastStep(i)">
                    <template #icon>
                        <LoaderCircle v-if="step.active" class="size-3.5 animate-spin" />
                        <Cpu v-else class="size-3.5" />
                    </template>
                    <div class="py-1 text-xs text-muted-foreground">
                        {{
                            step.active
                                ? t("agent.modelLoading")
                                : t("agent.modelLoaded")
                        }}
                    </div>
                </AgentStepRow>
            </template>
            <AgentStepRow
                v-if="working"
                class="motion-stream-in"
                :first="agentMsg.steps.length === 0"
                :last="true"
            >
                <template #icon>
                    <LoaderCircle class="size-3.5 animate-spin" />
                </template>
                <div class="flex items-center gap-2 py-1 text-xs text-muted-foreground">
                    <!-- A plain line, not a switch (2026-11-06): it turned on
                         reading along for every reasoning row to come, and one
                         click changed what every later row did. Each row
                         above opens by itself. -->
                    <span data-agent-working>{{ t("agent.working") }}</span>
                </div>
            </AgentStepRow>
        </div>

        <!-- "Answer now": force the running research to answer from what it has
             gathered so far. Styled like an expandable tool row — muted, its icon
             aligned in the step rail, a hover background on the label. -->
        <AgentStepRow
            v-if="agentMsg.status === 'streaming' && agent.canFinalize.value && !agentMsg.answer"
            :first="true"
            :last="true"
        >
            <template #icon>
                <FastForward class="size-3.5 text-muted-foreground" />
            </template>
            <button
                type="button"
                class="flex items-center rounded px-1.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent/60"
                @click="agent.finalizeNow()"
            >
                {{ t("agent.answerNow") }}
            </button>
        </AgentStepRow>

        <!-- The check is correcting sentences of the answer: it stays, a
             little quieter, under one line that says so. -->
        <div
            v-if="answerHtml && mending"
            class="flex items-center gap-1.5 text-xs text-muted-foreground"
            data-answer-mending
            role="status"
        >
            <LoaderCircle class="size-3.5 animate-spin" aria-hidden="true" />
            <span>{{ t("agent.verify.mending", { count: mending }, mending) }}</span>
        </div>

        <!-- Answer -->
        <div
            v-if="answerHtml"
            data-tour="agent.answer"
            class="agent-md transition-opacity"
            :class="[rowIn, mending ? 'opacity-70' : '']"
            :data-streaming-answer="streaming || revealing ? '' : undefined"
            v-html="answerHtml"
            @click="onAnswerClick"
        />

        <!-- Fullscreen item gallery (opened by clicking an inline item) -->
        <ItemLightbox
            v-model:open="galleryOpen"
            :items="galleryItems"
            :start="galleryStart"
            @open-source="emit('citation', $event)"
        />

        <!-- Clarifying question -->
        <template v-if="agentMsg.status === 'question'">
            <div class="agent-md" v-html="questionHtml" />
            <div v-if="agentMsg.options?.length" class="flex flex-wrap gap-1.5">
                <Button
                    v-for="(opt, i) in agentMsg.options"
                    :key="i"
                    variant="outline"
                    size="sm"
                    @click="emit('pickOption', opt)"
                >
                    {{ opt }}
                </Button>
            </div>
        </template>

        <!-- Expired session → restart -->
        <div
            v-else-if="agentMsg.status === 'expired'"
            class="flex items-center gap-2 rounded-md border border-dashed p-2 text-xs text-muted-foreground"
        >
            <CircleAlert class="size-4 shrink-0" />
            <span class="flex-1">{{ t("agent.expired") }}</span>
            <Button variant="outline" size="sm" @click="emit('restart')">
                <RotateCcw class="size-3.5" />
                {{ t("agent.restart") }}
            </Button>
        </div>

        <!-- Error / aborted -->
        <p
            v-else-if="agentMsg.status === 'error'"
            class="flex items-center gap-1.5 text-xs text-destructive"
        >
            <CircleAlert class="size-3.5 shrink-0" />
            {{
                agentMsg.error
                    || t(agentMsg.errorKind === "disconnected" ? "agent.disconnected" : "agent.error")
            }}
        </p>
        <p v-else-if="agentMsg.status === 'aborted'" class="text-xs text-muted-foreground italic">
            {{ t("agent.aborted") }}
        </p>

        <!-- Everything that can be done with a settled answer: copy, retry,
             fork. -->
        <div
            v-if="agentSettled"
            data-tour="agent.actions"
            class="flex items-center gap-0.5 text-muted-foreground opacity-70 transition-opacity group-hover:opacity-100 focus-within:opacity-100"
        >
            <TooltipButton
                variant="ghost"
                size="icon-xs"
                :tooltip="copied ? t('agent.actions.copied') : t('agent.actions.copy')"
                @click="copy(agentCopyText)"
            >
                <Check v-if="copied" class="size-3.5 text-primary" />
                <Copy v-else class="size-3.5" />
            </TooltipButton>
            <TooltipButton
                variant="ghost"
                size="icon-xs"
                :disabled="busy"
                :tooltip="t('agent.actions.retry')"
                @click="emit('retry', index)"
            >
                <RotateCcw class="size-3.5" />
            </TooltipButton>
            <TooltipButton
                variant="ghost"
                size="icon-xs"
                :disabled="busy"
                :tooltip="t('agent.actions.newChatFrom')"
                @click="emit('newChatFrom', index)"
            >
                <GitBranch class="size-3.5" />
            </TooltipButton>
        </div>
    </div>
</template>

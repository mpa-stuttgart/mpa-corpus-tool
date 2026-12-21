<script setup lang="ts">
import { computed, nextTick, onUnmounted, provide, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ArrowUpRight, Info, X } from "@lucide/vue";
import AgentTimeline from "./AgentTimeline.vue";
import AgentComposer from "./AgentComposer.vue";
import ChatMeasureGrips from "./ChatMeasureGrips.vue";
import AuthDialog from "@/components/auth/AuthDialog.vue";
import { useAgent } from "@/composables/useAgent";
import { useChatMeasure } from "@/composables/useChatMeasure";
import { useComposer } from "@/composables/useComposer";
import { useSuggestions } from "@/composables/useSuggestions";
import { SWARM_CONTROL } from "@/lib/swarmControl";
import { useAuthStore } from "@/stores/auth";
import { useSwarmStore } from "@/stores/swarm";
import { useToursStore } from "@/stores/tours";
import { useViewerStore } from "@/stores/viewer";
import { useWorkbenchStore } from "@/stores/workbench";

/**
 * The agent column. With a conversation running, the timeline scrolls above a
 * bottom-docked composer. Empty, it lifts the composer to the vertical centre,
 * with a few starter suggestions under it and no heading over it (spec step 6).
 * Citation / quick-reply / restart actions route through the shared
 * {@link useAgent} state; suggestions submit through the shared composer.
 */
const { t } = useI18n();
const agent = useAgent();
const { submit, model, filters } = useComposer();
const auth = useAuthStore();
const tours = useToursStore();
const viewer = useViewerStore();
const workbench = useWorkbenchStore();

// This column's swarms have a column of their own (2026-09-26): the delegate
// row lists the workers, and a click on one opens the column on it
// (2026-10-15) — the live swarm with its thread, any other swarm of the chat
// to be read. Watched there, never steered (2026-11-29).
const swarmColumn = useSwarmStore();
provide(SWARM_CONTROL, {
    threadId: () => agent.threadId.value,
    column: {
        shows: (step) => swarmColumn.shows(step),
        showing: () => workbench.columns.swarm.open && !workbench.columns.swarm.collapsed,
        show: (step, message, index) => swarmColumn.show(
            message, step, index,
            message.status === "streaming" ? agent.threadId.value : null),
        close: () => workbench.dismissColumn("swarm"),
        picked: () => swarmColumn.shownWorker?.index ?? null,
    },
});

// What the agent tour is about is this column standing on the screen — a
// STATE, and not a moment. So it is offered for as long as that state holds
// and the tour has not been had: when the column appears, when it is expanded
// again, and when whatever else had the screen has given it back.
//
// Which button opened the column never came into it and does not now — a
// hand-off from the holdings, the mark in the rail and `/agent` in the address
// bar all mount this component. What differed between them was what else was
// happening at that one moment: a tour still running, a dialog, a keystroke
// two seconds old. A single mount had one try and no second one, and a first
// visit that fell in the wrong second lost the tour for good.
//
// `nextTick` because a tour resolves its anchors when it starts, and the
// composer is not in the DOM before it.
const columnShowing = computed(
    () => workbench.columns.agent.open && !workbench.columns.agent.collapsed,
);
watch(
    [columnShowing, () => tours.active],
    ([showing, running]) => {
        if (showing && !running) void nextTick(() => tours.request("agent"));
    },
    { immediate: true },
);

// While an answer is coming in, nothing else may take the screen. Reported
// from here because this is the column that knows, and cleared on unmount so a
// column closed mid-stream does not leave the tours muted for good.
//
// The end of a turn is the moment worth explaining: there is an answer with
// citations under it, rows above it saying how it was found, a bar of things to
// do with it, and the finds standing in the holdings column. A tour ran at the
// START of a turn for half a day and was withdrawn — whatever it explains, a
// tour that opens over work in progress takes the screen from the work.
// `nextTick` because a tour resolves its anchors when it starts.
watch(agent.streaming, (value, was) => {
    tours.setBusy("agent", value);
    if (was && !value) void nextTick(() => tours.request("agent-answer"));
}, { immediate: true });
onUnmounted(() => tours.setBusy("agent", false));

// A reference badge in a sent prompt was clicked: open that report at its first
// page (references are document-level, so there is no page/highlight to jump to).
function onOpenReference(file: string) {
    viewer.openDocument(file);
}

// Edit / retry re-run through the shared agent state, reusing the composer's
// current model and filter selection (same frame as a normal send).
function rerunOpts() {
    return { model: model.value, filters: filters.value };
}
function onEdit(index: number, text: string) {
    void agent.editMessage(index, text, rerunOpts());
}
function onRetry(index: number) {
    void agent.retryTurn(index, rerunOpts());
}

// Nudge signed-out users to sign in for a persisted chat history. Closable; the
// choice is remembered (auth store, localStorage). Sign-in stays optional.
const authDialogOpen = ref(false);
const showSignInHint = computed(
    () => auth.ready && !auth.isAuthenticated && !auth.agentHintDismissed,
);

// A random sample from the suggestion pool, redrawn whenever the empty state
// comes back (restart, new chat) — that return is the moment a second sample
// is worth anything. See useSuggestions for why it is not on a timer.
const { suggestions, reshuffle } = useSuggestions();
watch(agent.hasMessages, (has) => {
    if (!has) reshuffle();
});

function onPickOption(text: string) {
    void agent.send(text);
}

function onPickSuggestion(text: string) {
    void submit(text);
}

// The reader's own width for the conversation (ChatMeasureGrips), handed to
// every `chat-measure` below as a custom property; unset is the house measure.
const { measure } = useChatMeasure();
const measureStyle = computed(() =>
    measure.value === null ? undefined : { "--chat-measure": `${measure.value}px` },
);
</script>

<template>
    <!-- `@container/chat`: the conversation measures itself against this
         column (chat-measure, index.css), so closing a neighbour widens the
         text and the composer together, not the sheet around them.
         `--chat-measure` is the width the reader dragged, if any. -->
    <div class="@container/chat flex h-full flex-col" :style="measureStyle">
        <!-- Sign-in nudge: closable, only while signed out (chat history is a
             signed-in feature). Sign-in itself stays optional. -->
        <div
            v-if="showSignInHint"
            class="flex items-start gap-2 border-b bg-muted/50 px-3 py-2 text-xs text-muted-foreground"
        >
            <Info class="mt-0.5 size-4 shrink-0 text-primary" />
            <p class="min-w-0 flex-1">
                {{ t("auth.agentHint.text") }}
                <button
                    type="button"
                    class="font-medium text-primary underline-offset-2 hover:underline"
                    @click="authDialogOpen = true"
                >
                    {{ t("auth.agentHint.action") }}
                </button>
            </p>
            <!-- p-1.5 and not p-0.5: a 16px icon with 2px around it is a 20px
                 target, under the 24px WCAG 2.5.8 asks for. The coarse-pointer
                 rule in index.css gives it 44px of HEIGHT on a finger but
                 leaves the width alone, so this is the half that has to be
                 said here. -->
            <button
                type="button"
                class="shrink-0 self-start rounded p-1.5 hover:bg-accent hover:text-accent-foreground"
                :aria-label="t('actions.close')"
                @click="auth.agentHintDismissed = true"
            >
                <X class="size-4" />
            </button>
        </div>

        <AuthDialog v-model:open="authDialogOpen" />

        <!-- Both states under one frame, so the grips on the measure's edges
             stand in the same place before and after the first question. -->
        <div class="relative flex min-h-0 flex-1 flex-col">
        <ChatMeasureGrips />

        <!-- Conversation: scrolling timeline over the docked composer -->
        <template v-if="agent.hasMessages.value">
            <div class="min-h-0 flex-1">
                <AgentTimeline
                    :messages="agent.messages.value"
                    :fork-of="agent.forkOf.value"
                    @citation="agent.openCitation"
                    @open-reference="onOpenReference"
                    @pick-option="onPickOption"
                    @restart="agent.restart"
                    @edit="onEdit"
                    @retry="onRetry"
                    @new-chat-from="agent.newChatFrom"
                    @switch-version="agent.switchVersion"
                />
            </div>
            <AgentComposer />
        </template>

        <!-- Empty: centered composer with starter suggestions. The
             column height is the budget — the suggestions keep their
             size, the composer gives way (a long prompt scrolls inside the
             field) so the view itself does not start scrolling. Should even the
             shrunk stack not fit, `justify-center-safe` keeps the top reachable
             and the scroll goes without a bar, as everywhere else. -->
        <!-- The same measure as the conversation, not a fixed 42rem: that left
             a narrow box in a wide white sheet (2026-09-26). -->
        <div v-else class="scrollbar-none flex min-h-0 flex-1 flex-col overflow-y-auto px-4">
            <div
                data-chat-empty
                class="chat-measure flex min-h-0 flex-1 flex-col justify-center-safe gap-5 py-8"
            >
                <!-- No heading and no mark above the composer (2026-09-26):
                     the field says what to do, and a question or a face over it
                     only repeats that in a softer voice. -->
                <AgentComposer :docked="false" />

                <!-- Suggestions as list rows in ONE box (the house pattern:
                     rows with dividers, not a stack of cards), no leading mark,
                     and the "this fills the box"
                     arrow only under the pointer. Deliberately muted — no card
                     background, grey text that only wakes under the pointer:
                     these are hints, not content, and must not compete with
                     the composer above them. -->
                <div class="flex shrink-0 flex-col gap-2">
                    <p class="px-1 text-xs font-medium text-muted-foreground">
                        {{ t("agent.suggestionsTitle") }}
                    </p>
                    <div class="divide-y divide-border/60 overflow-hidden rounded-lg border border-border/60">
                        <button
                            v-for="(s, i) in suggestions"
                            :key="i"
                            type="button"
                            class="group flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-muted-foreground transition-colors hover:bg-accent/50 hover:text-foreground"
                            @click="onPickSuggestion(s)"
                        >
                            <span class="min-w-0 flex-1">{{ s }}</span>
                            <ArrowUpRight
                                class="size-3.5 shrink-0 opacity-0 transition-opacity group-hover:opacity-60"
                            />
                        </button>
                    </div>
                </div>
            </div>
        </div>
        </div>
    </div>
</template>


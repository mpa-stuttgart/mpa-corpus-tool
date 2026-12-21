<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useResizeObserver } from "@vueuse/core";
import { ArrowDown } from "@lucide/vue";
import { ScrollArea } from "@/components/ui/scroll-area";
import AgentMessage from "./AgentMessage.vue";
import ForkNotice from "./ForkNotice.vue";
import { useSelectionDrag } from "@/composables/useSelectionDrag";
import { CHAT_QUOTE_JUMP, jumpToChatQuote } from "@/lib/quoteJump";
import type { ChatMessage } from "@/composables/useAgent";
import type { QuoteSource } from "@/lib/quotes";
import type { ForkOrigin } from "@/stores/chatHistory";
import { useToursStore } from "@/stores/tours";
import { chatOverlayHeight } from "@/composables/useChatOverlay";
import { followStep, followTarget } from "@/lib/followScroll";

/**
 * The scrollable conversation. Follows the end as a turn streams in, unless the
 * user has scrolled up to read earlier content (then it stays put).
 *
 * Following is a glide, not a jump, and it stops where reading starts
 * (2026-09-26): once the top of a streaming answer reaches the top of the view,
 * the view holds there and the answer grows below it — one reads from its first
 * line at one's own pace instead of chasing its last. "Zum Ende" goes on to the
 * newest line and follows from there (lib/followScroll).
 */
const props = defineProps<{ messages: ChatMessage[]; forkOf?: ForkOrigin | null }>();

// The "forked from …" divider sits after the branch-point message (forkOf.at).
// Fallback to the top when the anchor turn is not on the visible path.
const forkAtTop = computed(
    () => !!props.forkOf && (!props.forkOf.at || !props.messages.some((m) => m.id === props.forkOf!.at)),
);
defineEmits<{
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
const tours = useToursStore();

const root = ref<InstanceType<typeof ScrollArea> | null>(null);
// The scrolling element — also the region the selection button watches.
const viewport = ref<HTMLElement | null>(null);
// Whether the view is pinned to the bottom (auto-follows new content).
let stick = true;
// And what it was before a tour took the wheel. A tour scrolls this transcript
// to put the thing it explains under its highlight — driver.js does it when it
// opens a step, and `alignTallAnchor` does it again for a step taller than the
// box. None of that is the reader deciding to go back and read something
// earlier, but it arrives as the same `scroll` event, and reading it as one
// unpinned the conversation for the rest of its life: `stick` went false, and
// the rule that puts the view back at the end when the tour is over asks
// `stick` first. So the reader's pin is remembered and handed back.
let stickBeforeTour = true;

function findViewport(): HTMLElement | null {
    const el = root.value?.$el as HTMLElement | undefined;
    return el?.querySelector<HTMLElement>("[data-slot='scroll-area-viewport']") ?? null;
}

function scrollToBottom() {
    // Looked up again if the first look came too early — a viewport that was
    // never found is a timeline that never follows anything.
    const el = viewport.value ?? (viewport.value = findViewport());
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    ownTop = el.scrollTop;
}

/** Where this component last put the scroll position itself — a scroll event
 *  landing there is the glide, not the reader. */
let ownTop = -1;
/** Past the anchor: the reader asked for the end ("Zum Ende", or scrolled
 *  there), so the growing answer is followed to its last line. */
let pastAnchor = false;
let glide = 0;
/** Content below the view — offer the way down. */
const below = ref(false);

function reducedMotion(): boolean {
    return !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

/** The streaming answer's top, in the viewport's scroll coordinates. */
function answerTop(el: HTMLElement): number | null {
    const answer = content.value?.querySelector<HTMLElement>("[data-streaming-answer]");
    if (!answer) return null;
    return el.scrollTop + answer.getBoundingClientRect().top - el.getBoundingClientRect().top;
}

function measureBelow(el: HTMLElement) {
    below.value = el.scrollHeight - el.scrollTop - el.clientHeight > 48;
}

/** Glide towards the end (or the anchor), one frame at a time. */
function follow() {
    if (glide) return;
    const frame = () => {
        glide = 0;
        const el = viewport.value ?? (viewport.value = findViewport());
        if (!el || !stick || tours.active) return;
        const bottom = el.scrollHeight - el.clientHeight;
        const anchor = pastAnchor ? null : answerTop(el);
        const target = followTarget({ bottom, anchor, scrollTop: el.scrollTop });
        const next = followStep(el.scrollTop, target, reducedMotion());
        if (next !== el.scrollTop) {
            const before = el.scrollTop;
            el.scrollTop = next;
            ownTop = el.scrollTop;
            // A position the browser would not take (fractional pixels at the
            // end) must not become a loop.
            if (el.scrollTop !== before) glide = requestAnimationFrame(frame);
        } else if (anchor !== null && target < bottom) {
            // Holding on the answer's first line: following is over for this
            // turn. Otherwise the end of the stream — the anchor gone, the
            // actions arriving — would glide the view away from what is
            // being read.
            stick = false;
        }
        measureBelow(el);
    };
    glide = requestAnimationFrame(frame);
}

function onScroll() {
    const el = viewport.value;
    if (!el) return;
    measureBelow(el);
    // Not while a tour is running: that scrolling is the tour's, not the
    // reader's (see `stickBeforeTour`).
    if (tours.active) return;
    // The glide's own step is not the reader moving.
    if (Math.abs(el.scrollTop - ownTop) < 2) return;
    const atEnd = el.scrollHeight - el.scrollTop - el.clientHeight < 32;
    stick = atEnd;
    // Scrolled all the way down by hand: they want the end, follow it.
    if (atEnd) pastAnchor = true;
    if (!atEnd && glide) {
        cancelAnimationFrame(glide);
        glide = 0;
    }
}

/** "Zum Ende": to the newest line, and keep following it. */
function toLatest() {
    stick = true;
    pastAnchor = true;
    follow();
}

onBeforeUnmount(() => cancelAnimationFrame(glide));

onMounted(() => {
    viewport.value = findViewport();
    viewport.value?.addEventListener("scroll", onScroll, { passive: true });
    // This component is mounted only once there ARE messages (AgentChat), so a
    // reopened conversation arrives with its whole transcript already in the
    // props — the watcher below never sees a change, and the view opened on
    // the first question instead of the latest answer. Start where the
    // conversation is.
    if (props.messages.length) void nextTick(scrollToBottom);
});

// The transcript's own height is the thing to follow, not the props: a
// streamed step grows in place, a table renders a moment after its markdown
// arrived, the reader's scrollbar is laid out a tick after mount — none of
// them is a change of `messages`, and each one left the view a few lines
// above the end while it was pinned there. Content taller than a moment ago
// and the view still pinned: keep it at the end.
const content = ref<HTMLElement | null>(null);
useResizeObserver(content, () => {
    // While a tour is pointing INTO this transcript, following the bottom
    // would slide the thing being explained out from under the highlight —
    // and the agent tour that runs during a research is pointing at rows that
    // grow. So the box is re-measured where it is instead, and the view is put
    // back at the end when the tour is over.
    if (tours.active) return tours.refresh();
    if (stick) follow();
    else if (viewport.value) measureBelow(viewport.value);
});
watch(() => tours.active, (running, was) => {
    if (running && !was) stickBeforeTour = stick;
    if (running || !was) return;
    stick = stickBeforeTour;
    if (stick) void nextTick(scrollToBottom);
});

// A passage out of the conversation is quotable too — dragged into the
// composer, a sentence from an answer quoted as context is how a
// follow-up gets pinned to what was actually said, instead of to "the
// previous answer" in general. Which turn it came from is read off the
// message wrapper (`data-quote-source`).
function resolveQuote(range: Range): QuoteSource | null {
    const node = range.commonAncestorContainer;
    const el = node instanceof HTMLElement ? node : node.parentElement;
    const role = el?.closest<HTMLElement>("[data-quote-source]")?.dataset.quoteSource;
    if (!role) return null;
    return {
        kind: "chat",
        label: role === "user" ? t("quote.source.user") : t("quote.source.agent"),
    };
}
useSelectionDrag(viewport, resolveQuote);

// The way back: a quote in a question leads to the turn it was taken from. The
// search needs the scrolling viewport and the turns around the quoting message,
// both of which live here — the message only asks (see lib/quoteJump).
provide(CHAT_QUOTE_JUMP, (text: string, beforeIndex: number) =>
    viewport.value ? jumpToChatQuote(viewport.value, text, beforeIndex) : false,
);

// A new turn: follow it again, and read its answer from the top. Growth within
// a turn is the resize observer's (a deep watch here walked the whole
// transcript on every streamed token).
watch(
    () => props.messages.length,
    (now, was) => {
        if (tours.active || now <= (was ?? 0)) return;
        pastAnchor = false;
        // The reader just asked: they are looking at the end.
        if (props.messages.at(-1)?.role === "user") stick = true;
        if (stick) follow();
    },
    { flush: "post" },
);
</script>

<template>
    <div class="relative h-full">
        <ScrollArea ref="root" class="h-full">
            <!-- chat-measure (index.css): the transcript grows with its column,
                 on the same edges as the docked composer below it. -->
            <!-- The bottom padding makes room for the caption hanging over the
                 end of the conversation (AgentProgressHint), so the line being
                 read is never under it. -->
            <div ref="content" data-chat-transcript class="chat-measure space-y-4 p-3"
                :style="chatOverlayHeight ? { paddingBottom: `calc(0.75rem + ${chatOverlayHeight}px)` } : undefined"
            >
                <!-- Anchor not on this path: fall back to a top divider. -->
                <ForkNotice v-if="forkOf && forkAtTop" :fork-of="forkOf" />

                <!-- Keyed by the message's node id, not its place: a version
                     switched in at the same place is another turn, and must not
                     inherit the rows the old one had opened (2026-11-06). -->
                <template v-for="(message, i) in messages" :key="message.id">
                    <AgentMessage
                        :message="message"
                        :index="i"
                        @citation="(nr, claim) => $emit('citation', nr, claim)"
                        @open-reference="$emit('openReference', $event)"
                        @pick-option="$emit('pickOption', $event)"
                        @restart="$emit('restart')"
                        @edit="(idx, text) => $emit('edit', idx, text)"
                        @retry="$emit('retry', $event)"
                        @new-chat-from="$emit('newChatFrom', $event)"
                        @switch-version="(idx, v) => $emit('switchVersion', idx, v)"
                    />
                    <!-- Fork origin: divider right after the branch-point message. -->
                    <ForkNotice
                        v-if="forkOf && !forkAtTop && message.id === forkOf.at"
                        :fork-of="forkOf"
                    />
                </template>
            </div>
        </ScrollArea>

        <!-- The way to the newest line, while there is one below the view. -->
        <Transition name="motion-hint">
            <button
                v-if="below"
                type="button"
                data-chat-to-latest
                class="absolute right-3 z-10 flex items-center gap-1 rounded-md border
                       bg-background/95 px-2 py-1 text-xs text-muted-foreground shadow-xs
                       backdrop-blur-sm hover:text-foreground"
                :style="{ bottom: `calc(0.75rem + ${chatOverlayHeight}px)` }"
                @click="toLatest"
            >
                <ArrowDown class="size-3.5" aria-hidden="true" />
                {{ t("agent.toLatest") }}
            </button>
        </Transition>
    </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { MIN_CHAT_MEASURE, useChatMeasure } from "@/composables/useChatMeasure";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * The two edges of the conversation, to be dragged (2026-09-26: "Das
 * Chatfenster soll man flexibel groß und klein ziehen können").
 *
 * An overlay the size of the measure itself (`chat-measure`), lying over the
 * chat and letting every pointer through except on its two grips. The
 * conversation is centred, so a drag moves both edges: the width is twice the
 * pointer's distance from the middle. It stops at MIN_CHAT_MEASURE and short
 * of the column's edge (EDGE_ROOM), where the scrollbar lives.
 *
 * The grips stand just OUTSIDE the edge, not on it: a capsule drawn on the
 * composer's own border read as a rendering fault.
 *
 * Like the column handles, the grips are visible at rest — a way to resize
 * that has to be found by sweeping the pointer is not there. Double-click
 * gives the house measure back; the arrow keys move a focused grip.
 */
const { t } = useI18n();
const chat = useChatMeasure();

/** Room kept free between a dragged edge and the column's (px): the grip
 *  outside the edge (w-4 + 4 px) and the scrollbar beyond it. */
const EDGE_ROOM = 32;
/** One arrow key step (px). */
const KEY_STEP = 32;

const overlay = ref<HTMLElement | null>(null);
const dragging = ref(false);

function bounds() {
    const box = overlay.value?.getBoundingClientRect();
    const room = overlay.value?.parentElement?.getBoundingClientRect().width ?? 0;
    return {
        width: box?.width ?? 0,
        center: box ? box.left + box.width / 2 : 0,
        max: Math.max(MIN_CHAT_MEASURE, room - 2 * EDGE_ROOM),
    };
}

function apply(width: number) {
    chat.set(Math.min(width, bounds().max));
}

let center = 0;
function onPointerDown(e: PointerEvent) {
    if (e.button !== 0) return;
    e.preventDefault(); // no text selection starting under the drag
    center = bounds().center;
    dragging.value = true;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
}
function onPointerMove(e: PointerEvent) {
    if (!dragging.value) return;
    apply(2 * Math.abs(e.clientX - center));
}
function onPointerUp() {
    if (!dragging.value) return;
    dragging.value = false;
    chat.commit();
}

/** Left grip: left arrow widens. Right grip: right arrow widens. */
function onKey(e: KeyboardEvent, side: "left" | "right") {
    const outward = side === "left" ? "ArrowLeft" : "ArrowRight";
    const inward = side === "left" ? "ArrowRight" : "ArrowLeft";
    if (e.key !== outward && e.key !== inward) return;
    e.preventDefault();
    const now = chat.measure.value ?? bounds().width;
    apply(now + (e.key === outward ? KEY_STEP : -KEY_STEP));
    chat.commit();
}

const valueNow = computed(() => Math.round(chat.measure.value ?? bounds().width));
</script>

<template>
    <div
        ref="overlay"
        data-chat-measure-grips
        class="chat-measure pointer-events-none absolute inset-0 z-20"
    >
        <TooltipHint
            v-for="side in (['left', 'right'] as const)"
            :key="side"
            :text="t('agent.measureHandle')"
            :side="side"
        >
            <div
                role="separator"
                aria-orientation="vertical"
                tabindex="0"
                :data-chat-measure-grip="side"
                :data-state="dragging ? 'drag' : undefined"
                :aria-label="t('agent.measureHandle')"
                :aria-valuenow="valueNow"
                :aria-valuemin="MIN_CHAT_MEASURE"
                class="group pointer-events-auto absolute inset-y-0 flex w-4 cursor-col-resize touch-none items-center justify-center rounded-full focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
                :class="side === 'left' ? 'right-full mr-1' : 'left-full ml-1'"
                @pointerdown="onPointerDown"
                @pointermove="onPointerMove"
                @pointerup="onPointerUp"
                @pointercancel="onPointerUp"
                @dblclick="chat.reset()"
                @keydown="onKey($event, side)"
            >
                <div
                    class="h-9 w-[3px] rounded-full bg-foreground/15 transition-colors duration-150
                           group-hover:bg-foreground/45 group-data-[state=drag]:bg-foreground/60
                           group-focus-visible:bg-foreground/60"
                />
            </div>
        </TooltipHint>
    </div>
</template>

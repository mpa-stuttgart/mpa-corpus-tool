<script setup lang="ts">
import { computed, ref } from "vue";
import { useEventListener, useResizeObserver } from "@vueuse/core";

/**
 * The ScrollArea's bar, drawn over a box that scrolls itself.
 *
 * A `<textarea>` cannot be a reka ScrollArea: the caret, the undo stack and the
 * text selection live in the element that scrolls, and no wrapper can take that
 * over. The OS bar is hidden on every textarea (see index.css) and this draws
 * the app's own one on top instead — same width, same --border thumb, same
 * fade-in as {@link ScrollBar}, so a long prompt looks like every other scroller
 * in the app.
 *
 * Put it after the field inside a `relative group/scroll` wrapper whose top edge
 * is the field's; the track is as tall as the field's visible box. The group is
 * named because these wrappers sit inside other `group`s (a hovered message row
 * is not a hovered field).
 */
const props = defineProps<{
    target: HTMLElement | null;
    /** What makes the box scroll, when it can grow without the box being
     *  resized or scrolled — a plugin's viewer whose pictures arrive late. */
    content?: HTMLElement | null;
}>();

const scrollTop = ref(0);
const scrollHeight = ref(0);
const clientHeight = ref(0);

function measure() {
    const el = props.target;
    if (!el) return;
    scrollTop.value = el.scrollTop;
    scrollHeight.value = el.scrollHeight;
    clientHeight.value = el.clientHeight;
}

// Scrolling moves the thumb; typing and resizing change its length. A textarea
// reports neither of the last two as a scroll event, and once it has hit its
// height cap further text does not resize it either — hence all three.
useEventListener(() => props.target, "scroll", measure, { passive: true });
useEventListener(() => props.target, "input", measure);
useResizeObserver(() => props.target, measure);
useResizeObserver(() => props.content ?? null, measure);

/** The track's padding, top and bottom (`p-px`). The thumb travels inside it:
 *  measured against the field's full height it ended 1 px below the track at
 *  the bottom, and that pixel made the box AROUND the scroller scrollable, so
 *  the operating system's bar appeared there once the end was reached. */
const TRACK_INSET_PX = 2;

/** Below this the thumb would be a dot with no grip. Same floor as reka's. */
const MIN_THUMB_PX = 24;

const scrollable = computed(() => Math.max(0, scrollHeight.value - clientHeight.value));
const visible = computed(() => scrollable.value > 1);
const thumbHeight = computed(() => {
    const track = Math.max(0, clientHeight.value - TRACK_INSET_PX);
    if (!scrollHeight.value) return Math.min(track, MIN_THUMB_PX);
    const proportional = (clientHeight.value / scrollHeight.value) * track;
    return Math.min(track, Math.max(MIN_THUMB_PX, proportional));
});
const travel = computed(() => clientHeight.value - TRACK_INSET_PX - thumbHeight.value);
const thumbTop = computed(() => {
    if (travel.value <= 0 || scrollable.value === 0) return 0;
    return (scrollTop.value / scrollable.value) * travel.value;
});

// --- Dragging the thumb ---------------------------------------------------
const dragging = ref(false);
let grabbedAt = 0;
let grabbedTop = 0;

function onPointerDown(event: PointerEvent) {
    const el = props.target;
    if (!el || event.button !== 0) return;
    // Keep the caret and the focus where they are — this is the scrollbar, not
    // a spot in the text.
    event.preventDefault();
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    dragging.value = true;
    grabbedAt = event.clientY;
    grabbedTop = el.scrollTop;
}

function onPointerMove(event: PointerEvent) {
    const el = props.target;
    if (!dragging.value || !el) return;
    if (travel.value <= 0) return;
    el.scrollTop = grabbedTop + ((event.clientY - grabbedAt) / travel.value) * scrollable.value;
    measure();
}

function onPointerUp(event: PointerEvent) {
    if (!dragging.value) return;
    dragging.value = false;
    (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
}

defineExpose({ measure });
</script>

<template>
    <!-- Visible while the field is hovered, focused or being dragged: the same
         "only when it is your business" as the reka bar's hover mode, plus the
         focused case, because a field being typed into is being read. -->
    <div
        v-show="visible"
        data-slot="scroll-thumb"
        class="absolute right-0 top-0 flex w-2.5 touch-none select-none overflow-hidden border-l border-l-transparent p-px opacity-0 transition-opacity group-hover/scroll:opacity-100 group-focus-within/scroll:opacity-100"
        :class="{ 'opacity-100': dragging }"
        :style="{ height: `${clientHeight}px` }"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
    >
        <div
            class="relative flex-1 rounded-full bg-border"
            :style="{
                height: `${thumbHeight}px`,
                transform: `translateY(${thumbTop}px)`,
            }"
        />
    </div>
</template>

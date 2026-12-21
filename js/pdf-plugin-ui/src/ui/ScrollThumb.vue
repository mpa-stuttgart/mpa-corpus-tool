<script setup lang="ts">
import { computed, ref } from "vue";
import { useEventListener, useResizeObserver } from "@vueuse/core";

/**
 * The reader's scrollbar, drawn rather than the operating system's.
 *
 * The application hides the native bar everywhere and draws a thin one of its
 * own, so an OS bar in the middle of the interface reads as a piece of another
 * program. Its component belongs to the application's private package and a
 * plugin cannot import it, so this is the same bar written here — like the
 * package's own `Button` and `Input`, and for the same reason.
 *
 * `target` is the box that scrolls; `content` is what makes it scroll. Both,
 * because a document reader is the case the application's version does not
 * have: pages get their real size as their proxies arrive and again on every
 * zoom, so the scroll height changes without the scroller being resized and
 * without anybody scrolling. Watching only `target` would leave a thumb sized
 * for a document of a different length.
 */
const props = defineProps<{
    target: HTMLElement | null;
    content: HTMLElement | null;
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

useEventListener(() => props.target, "scroll", measure, { passive: true });
useResizeObserver(() => props.target, measure);
useResizeObserver(() => props.content, measure);

/** The track's padding, top and bottom (`p-px`). The thumb travels inside it:
 *  measured against the field's full height it ended 1 px below the track at
 *  the bottom, and that pixel made the box AROUND the scroller scrollable, so
 *  the operating system's bar appeared there once the end was reached. */
const TRACK_INSET_PX = 2;

/** Below this the thumb would be a dot with no grip. Same floor as the app's. */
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
    // Not a click into the document: this is the bar, not a place in the text.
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
</script>

<template>
    <!-- Shown while the reader is hovered or the thumb is being dragged, the
         same "only when it is your business" as everywhere else in the app.
         `v-show`, not `v-if`: a bar that is not needed yet is a bar that is
         about to be, and mounting one the moment a document gets long enough
         is the flicker this replaced. -->
    <div
        v-show="visible"
        class="absolute right-0 top-0 z-10 flex w-2.5 touch-none select-none overflow-hidden border-l
               border-l-transparent p-px opacity-0 transition-opacity
               group-hover/scroll:opacity-100"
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

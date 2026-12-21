<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";

/**
 * The reader's scrollbar, drawn rather than the operating system's — the PDF
 * and office readers', written here again because a plugin cannot import
 * another plugin's components, and without `@vueuse/core`, which this package
 * does not bundle for two listeners.
 *
 * `target` is the box that scrolls; `content` is what makes it scroll, which
 * grows as ranges are read without the box being resized.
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

const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
watch(() => [props.target, props.content] as const, ([target, content], old) => {
    const [oldTarget] = old ?? [null, null];
    oldTarget?.removeEventListener("scroll", measure);
    observer?.disconnect();
    target?.addEventListener("scroll", measure, { passive: true });
    if (target) observer?.observe(target);
    if (content) observer?.observe(content);
    measure();
}, { immediate: true });
onBeforeUnmount(() => {
    props.target?.removeEventListener("scroll", measure);
    observer?.disconnect();
});

/** The track's padding, top and bottom (`p-px`). The thumb travels inside it:
 *  measured against the field's full height it ended 1 px below the track at
 *  the bottom, and that pixel made the box AROUND the scroller scrollable. */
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

const dragging = ref(false);
let grabbedAt = 0;
let grabbedTop = 0;

function onPointerDown(event: PointerEvent) {
    const el = props.target;
    if (!el || event.button !== 0) return;
    event.preventDefault();
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    dragging.value = true;
    grabbedAt = event.clientY;
    grabbedTop = el.scrollTop;
}

function onPointerMove(event: PointerEvent) {
    const el = props.target;
    if (!dragging.value || !el || travel.value <= 0) return;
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

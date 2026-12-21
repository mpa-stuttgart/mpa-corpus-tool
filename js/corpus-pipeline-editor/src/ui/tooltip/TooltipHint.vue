<script setup lang="ts">
import { ref, useTemplateRef } from "vue";
import { unrefElement } from "@vueuse/core";
import Tooltip from "./Tooltip.vue";
import TooltipContent from "./TooltipContent.vue";
import TooltipTrigger from "./TooltipTrigger.vue";

/**
 * The app's tooltip for anything that is not a Button: a truncated label, a
 * badge, a timestamp, a plain element. {@link TooltipButton} does the same for
 * controls; between them there is no reason left to write a native `title`.
 *
 * Native tooltips are out (2026-08-05). They appear on the browser's schedule
 * instead of ours, cannot be styled, never show on touch, and sit in a
 * different place with different type — a UI where half the hints look one way
 * and half the other reads as half-finished. `noNativeTitle.test.ts` keeps it
 * that way.
 *
 * An empty `text` renders the slot bare, so a conditional hint does not force a
 * `v-if` around the markup it belongs to.
 *
 * `overflow` is for a label that repeats its own text: it opens only while the
 * element is cut off (`truncate`, `line-clamp`). A name that fits needs no
 * second copy of itself beside the pointer.
 *
 * One hint per spot: a hint inside another hint's trigger fights it for the
 * same pointer, so say both in the outer one instead.
 */
const props = withDefaults(
    defineProps<{
        text?: string | null;
        side?: "top" | "right" | "bottom" | "left";
        align?: "start" | "center" | "end";
        overflow?: boolean;
    }>(),
    { text: "", side: "top", align: "center", overflow: false },
);

const open = ref(false);
const trigger = useTemplateRef("trigger");

function cutOff(): boolean {
    const el = unrefElement(trigger);
    if (!(el instanceof HTMLElement)) return true;
    return el.scrollWidth > el.clientWidth || el.scrollHeight > el.clientHeight;
}

function setOpen(next: boolean): void {
    open.value = next && (!props.overflow || cutOff());
}
</script>

<template>
    <Tooltip v-if="text" :open="open" @update:open="setOpen">
        <TooltipTrigger ref="trigger" as-child>
            <slot />
        </TooltipTrigger>
        <!-- Long hints are common here (filenames, error messages) — wrap them
             instead of letting one line run off the viewport. -->
        <TooltipContent :side="side" :align="align" class="max-w-xs break-words">
            {{ text }}
        </TooltipContent>
    </Tooltip>
    <slot v-else />
</template>

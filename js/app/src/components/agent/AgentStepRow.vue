<script setup lang="ts">
/**
 * One row in the agent step tree: a fixed-width rail carrying the step icon,
 * with a vertical line running through the icon centre that connects
 * consecutive steps into a timeline. `first`/`last` trim the line so it does
 * not dangle above the first icon or below the last. When the row is
 * `expanded`, the trailing trim is dropped so the line runs the full height
 * alongside the expanded content instead of stopping at the icon.
 */
defineProps<{ first?: boolean; last?: boolean; expanded?: boolean }>();
</script>

<template>
    <div class="relative flex gap-2">
        <div class="relative flex w-5 shrink-0 justify-center">
            <span
                v-if="!(first && last) || expanded"
                class="absolute left-1/2 w-px -translate-x-1/2 bg-border"
                :class="[first ? 'top-[12px]' : 'top-0', last && !expanded ? 'h-[12px]' : 'bottom-0']"
            />
            <!-- Icon box is as tall as the label's first text line (mt-1 + h-4 =
                 the button's pt-1 + text-xs line-height) so the icon centres on the
                 text to its right, not 1px above it; the connector anchors (12px)
                 track that centre. -->
            <span
                class="relative z-10 mt-1 flex h-4 w-3.5 items-center justify-center bg-background text-muted-foreground"
            >
                <slot name="icon" />
            </span>
        </div>
        <div class="min-w-0 flex-1 pb-1.5">
            <slot />
        </div>
    </div>
</template>

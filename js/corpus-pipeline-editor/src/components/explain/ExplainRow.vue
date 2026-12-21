<script setup lang="ts">
/**
 * One line of a drawn explanation: the thing itself on the left, one sentence
 * about it on the right.
 *
 * The specimen is not an illustration OF the surface — it is a piece of the
 * surface, drawn with the same tokens and, where there is one, the same class
 * the real canvas uses. A legend whose swatch is repainted by hand goes wrong
 * on the day somebody changes the real colour, and nothing would say so.
 *
 * The box is one fixed size for every row, so a column of them lines up and
 * the eye can compare two specimens without measuring; the caption wraps.
 */
</script>

<template>
    <li class="flex items-start gap-3">
        <!-- Decorative by construction: whatever the picture says, the caption
             beside it says in words. A screen reader that walked the SVG would
             read the same statement twice, the second time as coordinates. -->
        <span
            class="flex h-[30px] w-[84px] shrink-0 items-center justify-center"
            aria-hidden="true"
        >
            <slot />
        </span>
        <span class="min-w-0 flex-1 pt-0.5">
            <slot name="caption" />
        </span>
    </li>
</template>

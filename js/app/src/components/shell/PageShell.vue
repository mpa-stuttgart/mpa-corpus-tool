<script setup lang="ts">
/**
 * A full-page route, composed the way the shell composes everything: chrome on
 * the desk, content on a sheet.
 *
 * The `header` slot (a {@link PageHeader}, normally) lies directly on the
 * desk, and the default slot is the page's one sheet — the same surface a
 * workbench column is, at the same inset, with the same edge. That is the
 * whole component, and it is a component rather than two lines copied into
 * eight views because the alternative is what those eight views were: each one
 * covering the desk with its own `bg-background`, so the card layout that the
 * research view had stopped at the edge of the research view, and every other
 * page went full-bleed.
 *
 * A route whose body is several sheets (the comparison tool, the workbench)
 * does not use this — it lays its own sheets on the desk — but it puts its
 * header on the desk for the same reason.
 */
</script>

<template>
    <div class="flex h-full min-h-0 w-full flex-col">
        <slot name="header" />
        <div class="sheet flex min-h-0 w-full flex-1 flex-col">
            <slot />
        </div>
    </div>
</template>

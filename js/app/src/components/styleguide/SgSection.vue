<script setup lang="ts">
/**
 * One chapter of the styleguide: a slim header with a rule under it, then the
 * specimens. Same shape as the app's own page headers — the page is built out
 * of the system it documents, which is the point of having it in the app at
 * all rather than as a separate document.
 */
defineProps<{
    id: string;
    title: string;
    lead?: string;
}>();
</script>

<template>
    <section :id="id" class="scroll-mt-2">
        <header class="flex flex-col gap-1 border-b px-4 py-3">
            <h2 class="text-sm font-semibold">{{ title }}</h2>
            <p v-if="lead" class="max-w-3xl text-xs leading-relaxed text-muted-foreground">
                {{ lead }}
            </p>
        </header>
        <div class="px-4 pb-6">
            <slot />
        </div>
    </section>
</template>

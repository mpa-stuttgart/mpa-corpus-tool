<script setup lang="ts">
/**
 * A labelled specimen: what it is on the left, the live thing on the right.
 *
 * Rows with dividers rather than cards — a grid of boxes turns a reference
 * into a gallery, and the house rules ask for list rows either way.
 */
defineProps<{
    title: string;
    note?: string;
    /** The markup or class list that produces the specimen, shown verbatim. */
    code?: string;
    /** Let the specimen area lay itself out instead of the default wrap row. */
    bare?: boolean;
}>();
</script>

<template>
    <div class="flex flex-col gap-3 border-b py-4 last:border-b-0 md:flex-row md:gap-6">
        <div class="md:w-64 md:shrink-0">
            <p class="text-xs font-medium">{{ title }}</p>
            <p v-if="note" class="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                {{ note }}
            </p>
            <code
                v-if="code"
                class="mt-1.5 block rounded bg-muted px-1.5 py-1 font-mono text-[11px] leading-relaxed break-all text-muted-foreground"
                >{{ code }}</code
            >
        </div>
        <div v-if="bare" class="min-w-0 flex-1">
            <slot />
        </div>
        <div v-else class="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            <slot />
        </div>
    </div>
</template>

<script setup lang="ts">
import type { Component } from "vue";

/**
 * The header of a full-page route: it names where you are and holds what you
 * can do here.
 *
 * It exists because the pages had five of these and no two were alike: the
 * users page put a 20 px primary-coloured icon beside a semibold title over
 * `py-3`, the projects page dropped the icon and set the same title in medium
 * over `py-2`, the comparison used `py-2.5`, the comparison planner had no
 * icon, and the audit page set its title at `text-lg` with no band and no rule
 * under it at all. Five answers to one question, in a tool whose columns had
 * long since agreed on one — so moving between two pages meant the heading
 * moved, changed weight, and sometimes changed size.
 *
 * It lies on the DESK, not in a band of its own, and carries no rule under it
 * (it wore `--panel-header` over `--seam` until 2026-09-01). That band is what
 * a COLUMN's header wears, and it earns it there: it says this header belongs
 * to this one sheet among several. A page has one sheet, and the desk visible
 * around it says the same thing already — so a second band above it drew a
 * strip that separated the page from nothing, and on a route whose body is
 * several sheets (the comparison) it read as a white lid laid over the desk.
 * Naming the page is shell work, and shell lies on the ground.
 *
 * `min-h-11` rather than `h-11`: at 200 % text size the row has to be allowed
 * to wrap instead of pushing its buttons out of the window — which is exactly
 * what the pipeline header did before it was given `flex-wrap` (2026-08-17).
 */
defineProps<{
    /** The page's own mark, drawn like a column's: small and muted, because it
     *  identifies rather than decorates. */
    icon?: Component;
    title: string;
    /** A quiet second fact beside the title — a count, a one-line what-this-is.
     *  Beside and not underneath: a page has the width for it, a column does
     *  not. */
    note?: string;
}>();
</script>

<template>
    <header
        class="flex min-h-11 shrink-0 flex-wrap items-center gap-x-2 gap-y-1 px-3 py-1.5"
    >
        <!-- The way BACK out of this page, where there is one — a detail view
             reached from a list. It sits ahead of the mark because that is
             where a person looks for it, and it takes the mark's place rather
             than standing beside it: two glyphs before the title read as two
             marks for one page. -->
        <slot name="lead">
            <component :is="icon" v-if="icon" class="size-4 shrink-0 text-muted-foreground" />
        </slot>
        <h1 class="shrink-0 text-sm font-medium leading-tight">{{ title }}</h1>
        <p v-if="note" class="min-w-0 truncate text-[11px] text-muted-foreground tabular-nums">
            {{ note }}
        </p>
        <!-- Where the page's own NAVIGATION goes — tabs, a switch between two
             views of the same thing. It belongs beside the name of the page
             and not among the buttons on the right: those do something, these
             say where you are. -->
        <slot />
        <!-- Everything the page can do, pushed right. `ml-auto` on the group
             rather than a spacer element, so a wrapped row keeps the buttons
             together instead of scattering them. -->
        <div v-if="$slots.actions" class="ml-auto flex flex-wrap items-center gap-2">
            <slot name="actions" />
        </div>
    </header>
</template>

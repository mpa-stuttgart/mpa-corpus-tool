<script setup lang="ts">
/**
 * One block of the settings dialog: a heading, one line saying where the
 * setting applies, and the controls.
 *
 * The dialog grew a section at a time — language, theme, model, then the
 * data state — and every newcomer brought its own
 * `border-t pt-4` and its own idea of a caption. Read top to bottom that is a
 * list with things appended to it, and nothing on it says which of these
 * choices is this browser's, which is this account's and which is the whole
 * installation's. That is the one question a settings dialog has to answer
 * before any of its controls make sense, so it is a prop and not a comment.
 *
 * The separator is drawn by the section itself and suppressed on the first
 * one, so sections can appear and disappear (a shell-only block, a list that
 * is empty) without anyone counting rules.
 */
defineProps<{
    title: string;
    /** Where the choice applies: this browser, this account, everyone. */
    scope?: string;
}>();
</script>

<template>
    <section class="grid gap-3 border-t pt-5 first:border-t-0 first:pt-0">
        <div class="grid gap-1">
            <div class="flex flex-wrap items-center gap-2">
                <!-- Semibold against the medium of the field labels below it:
                     at the same weight a heading and a label read as one flat
                     list, and the rule above it is the only thing separating
                     them. -->
                <h3 class="text-sm leading-none font-semibold">{{ title }}</h3>
                <!-- A state that belongs to the heading, not to the controls
                     under it: "reachable, 12 ms" says something about the
                     section as a whole. -->
                <slot name="badge" />
            </div>
            <p v-if="scope" class="text-xs text-muted-foreground">{{ scope }}</p>
        </div>
        <div class="grid gap-4">
            <slot />
        </div>
    </section>
</template>

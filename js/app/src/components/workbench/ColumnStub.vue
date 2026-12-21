<script setup lang="ts">
import type { Component } from "vue";

/**
 * A column with nothing in it yet — what the document column shows before a
 * citation or a file has been opened in it.
 *
 * It was the scaffolding of step 2 until 2026-09-01: the message read
 * "Dateiansicht folgt in Schritt 5" and under it stood forty numbered rows,
 * there to prove that scrolling stayed inside the column. Reachable, because a
 * column stays open while the conversation it was opened from is replaced — so
 * the most visible empty surface of the workbench told whoever found it which
 * step of a rebuild the tool was in.
 *
 * An empty state names what is missing and says what fills it. Nothing else:
 * it is the one place a person looks at while they have not yet done anything.
 */
defineProps<{ icon?: Component; title: string; hint?: string }>();
</script>

<template>
    <div class="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
        <component
            :is="icon"
            v-if="icon"
            class="size-6 text-muted-foreground/50"
            aria-hidden="true"
        />
        <p class="text-sm font-medium text-muted-foreground">{{ title }}</p>
        <p v-if="hint" class="max-w-[26rem] text-xs leading-relaxed text-muted-foreground/80">
            {{ hint }}
        </p>
    </div>
</template>

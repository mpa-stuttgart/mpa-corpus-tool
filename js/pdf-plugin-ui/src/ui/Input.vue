<script setup lang="ts">
/**
 * A text field that looks like the host's.
 *
 * The sibling of {@link Button}, and here for the same reason: `@mpa/app` is a
 * private workspace, so a plugin cannot import the application's `ui/input` any
 * more than a third party could. What it can share is everything underneath —
 * the colour tokens, Tailwind — which is enough for a field that is
 * indistinguishable from a first-party one in both themes.
 *
 * `defineExpose` hands the real element out, because the search bar has to
 * focus and select it: `$el` on a component with more than one root node is not
 * a promise worth making across a package boundary.
 */
import { ref } from "vue";
import { cn } from "./cn";

defineProps<{ class?: string; placeholder?: string; ariaLabel?: string }>();
const model = defineModel<string | number>({ default: "" });

const el = ref<HTMLInputElement | null>(null);
defineExpose({
    focus: () => {
        el.value?.focus();
        el.value?.select();
    },
});
</script>

<template>
    <input
        ref="el"
        v-model="model"
        type="text"
        :placeholder="placeholder"
        :aria-label="ariaLabel"
        :class="cn(
            'h-7 min-w-0 rounded-md border border-border bg-background px-2 text-xs',
            'text-foreground placeholder:text-muted-foreground',
            'outline-none focus-visible:ring-2 focus-visible:ring-ring',
            $props.class,
        )"
    />
</template>

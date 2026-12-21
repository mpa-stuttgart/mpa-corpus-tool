<script setup lang="ts">
import type { ButtonVariants } from "./button";
import { buttonVariants } from "./button";
import { cn } from "./cn";
import Tooltip from "./Tooltip.vue";

/** `tooltip` is the hint beside the pointer and, for a button that shows only
 *  an icon, its accessible name. */
const props = defineProps<{
    variant?: ButtonVariants["variant"];
    size?: ButtonVariants["size"];
    class?: string;
    disabled?: boolean;
    tooltip?: string;
}>();
</script>

<template>
    <Tooltip :text="props.tooltip">
        <button
            type="button"
            :class="cn(buttonVariants({ variant: props.variant, size: props.size }), props.class)"
            :disabled="props.disabled"
            :aria-label="props.tooltip"
        >
            <slot />
        </button>
    </Tooltip>
</template>

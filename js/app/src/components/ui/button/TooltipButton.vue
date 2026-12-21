<script setup lang="ts">
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

// Icon button with a shadcn-vue tooltip instead of a plain `title`. All button
// props/attrs (variant, size, disabled, class, @click, as/href, …) forward to
// the inner Button via $attrs; `tooltip` doubles as the accessible label.
defineOptions({ inheritAttrs: false });

withDefaults(
    defineProps<{
        tooltip: string;
        side?: "top" | "right" | "bottom" | "left";
        align?: "start" | "center" | "end";
    }>(),
    { side: "top", align: "center" },
);
</script>

<template>
    <Tooltip>
        <TooltipTrigger as-child>
            <Button v-bind="$attrs" :aria-label="tooltip">
                <slot />
            </Button>
        </TooltipTrigger>
        <TooltipContent :side="side" :align="align">
            {{ tooltip }}
        </TooltipContent>
    </Tooltip>
</template>

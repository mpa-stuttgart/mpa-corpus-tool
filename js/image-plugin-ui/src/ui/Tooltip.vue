<script setup lang="ts">
import { UI_SCOPE } from "@mpa/plugin-sdk";
import {
    TooltipArrow,
    TooltipContent,
    TooltipPortal,
    TooltipProvider,
    TooltipRoot,
    TooltipTrigger,
} from "reka-ui";

/**
 * The viewer's tooltip: reka's, drawn like the host's, never a native `title`.
 * A native one appears on the browser's schedule, cannot be styled and never
 * shows on touch; beside the host's own tooltips it reads as another program.
 *
 * Three things differ from the host's copy, and all three follow from this
 * module bundling its own reka-ui (only Vue and friends come from the page):
 *
 *   * Its own provider. The host's `TooltipProvider` is an injection of the
 *     HOST's reka; this copy cannot see it, and a root without one throws.
 *   * Its own scope. The content is teleported to `<body>`, out of the element
 *     the host wraps the viewer in, and every rule of this package's stylesheet
 *     starts with that wrapper's class (`scopedStyles()`). So the teleported
 *     part carries `UI_SCOPE` itself, or it is drawn unstyled.
 *   * Its motion is the host's: `motion-hint` is a class of the host's
 *     stylesheet, which is not scoped and so reaches this one too.
 *
 * An empty `text` renders the slot bare.
 */
withDefaults(
    defineProps<{
        text?: string | null;
        side?: "top" | "right" | "bottom" | "left";
    }>(),
    { text: "", side: "top" },
);
</script>

<template>
    <TooltipProvider v-if="text" :delay-duration="300">
        <TooltipRoot>
            <TooltipTrigger as-child>
                <slot />
            </TooltipTrigger>
            <TooltipPortal>
                <div :class="UI_SCOPE" style="display: contents">
                    <TooltipContent
                        :side="side"
                        :side-offset="4"
                        class="motion-hint z-50 w-fit max-w-xs origin-(--reka-tooltip-content-transform-origin)
                               rounded-md bg-foreground px-3 py-1.5
                               text-xs text-balance break-words text-background"
                    >
                        {{ text }}
                        <TooltipArrow
                            class="z-50 size-2.5 translate-y-[calc(-50%_-_2px)] rotate-45 rounded-xs
                                   bg-foreground fill-foreground"
                        />
                    </TooltipContent>
                </div>
            </TooltipPortal>
        </TooltipRoot>
    </TooltipProvider>
    <slot v-else />
</template>

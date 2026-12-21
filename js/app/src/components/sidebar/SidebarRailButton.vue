<script setup lang="ts">
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

// Attributes go to the inner button, not to the tooltip root — same contract as
// TooltipButton, whose shape this follows.
defineOptions({ inheritAttrs: false });

/**
 * The states are `--sidebar-accent`, not `--accent`: this button sits on the
 * desk (the navigation rail) or on a sheet's own icon strip (a collapsed
 * column), and `--accent` is the hover grey tuned for white. Its own token is a
 * step below the DESK, so the active rail item is still visible now that the
 * rail IS the desk — at 0.93 on a ground barely lighter it was not.
 *
 * 36 px over `p-1.5`, so the content box is 24 px: the rail's width is margin
 * now that it is the desk, and it carries as little of it as it can. The
 * padding is not free to round down with it — the account badge is a 24 px
 * circle, and a 20 px content box squeezed it into an oval.
 */
defineProps<{
    /** Doubles as the accessible name: the rail is icons only, so without this
     *  every one of its buttons is an unnamed control. The tooltip itself lives
     *  in a portal and is reachable by hover or focus, which leaves nothing for
     *  a screen reader — or for anyone reading the DOM — to go on. */
    tooltip: string;
    active?: boolean;
}>();
</script>

<template>
    <Tooltip>
        <TooltipTrigger as-child>
            <button
                v-bind="$attrs"
                type="button"
                :aria-label="tooltip"
                :data-active="active"
                :class="
                    cn(
                        'flex size-9 items-center justify-center rounded-md p-1.5 text-sm',
                        'outline-hidden ring-ring transition-colors focus-visible:ring-2',
                        'hover:bg-sidebar-accent hover:text-sidebar-accent-foreground',
                        'data-[active=true]:bg-sidebar-accent data-[active=true]:text-sidebar-accent-foreground',
                        '[&>svg]:size-[18px] [&>svg]:shrink-0',
                    )
                "
            >
                <slot />
            </button>
        </TooltipTrigger>
        <TooltipContent side="right" align="center">
            {{ tooltip }}
        </TooltipContent>
    </Tooltip>
</template>

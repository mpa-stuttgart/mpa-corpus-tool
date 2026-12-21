<script setup lang="ts">
import type { SplitterResizeHandleEmits, SplitterResizeHandleProps } from "reka-ui"
import type { HTMLAttributes } from "vue"
import { reactiveOmit } from "@vueuse/core"
import { SplitterResizeHandle, useForwardPropsEmits } from "reka-ui"
import { cn } from "@/lib/utils"
import { TooltipHint } from "@/components/ui/tooltip"

/**
 * `hint` is the handle's tooltip. It hangs on a strip inside the handle, not
 * on the handle itself: a tooltip trigger sets `data-state` on its element,
 * and the handle's own `data-state` (hover, drag) is what draws it. The strip
 * lies above the grip, or the grip under the pointer would take the hover, and
 * takes nothing from the splitter, which finds its handles by position.
 */
const props = defineProps<SplitterResizeHandleProps & {
  class?: HTMLAttributes["class"], withHandle?: boolean, hint?: string,
}>()
const emits = defineEmits<SplitterResizeHandleEmits>()

const delegatedProps = reactiveOmit(props, "class", "withHandle", "hint")
const forwarded = useForwardPropsEmits(delegatedProps, emits)
</script>

<template>
  <SplitterResizeHandle
    data-slot="resizable-handle"
    v-bind="forwarded"
    :class="cn('group bg-border focus-visible:ring-ring transition-colors data-[state=hover]:bg-ring/40 data-[state=drag]:bg-ring relative flex w-px items-center justify-center after:absolute after:inset-y-0 after:left-1/2 after:w-2 after:-translate-x-1/2 focus-visible:ring-1 focus-visible:ring-offset-1 focus-visible:outline-hidden data-[orientation=vertical]:h-px data-[orientation=vertical]:w-full data-[orientation=vertical]:after:left-0 data-[orientation=vertical]:after:h-2 data-[orientation=vertical]:after:w-full data-[orientation=vertical]:after:-translate-y-1/2 data-[orientation=vertical]:after:translate-x-0 [&[data-orientation=vertical]>div]:rotate-90', props.class)"
  >
    <template v-if="props.withHandle">
      <!-- Grab cue: a slim capsule, visible AT REST and stronger under the
           pointer.

           It used to fade in on hover only. That reads well on a page whose
           divider you can already see — but inside the workbench the handle
           itself is transparent (the groove of desk between two sheets is the
           divider), so at rest there was nothing on screen at all. A column
           dragged shut then leaves a seam nobody can find again: the way to
           pull it back open is there, and invisible. A control you must
           discover by sweeping the pointer across the window is not quieter,
           it is missing. -->
      <div
        class="z-10 h-9 w-[3px] rounded-full bg-foreground/20 transition-colors duration-150
               group-data-[state=hover]:bg-foreground/45 group-data-[state=drag]:bg-foreground/60
               group-focus-visible:bg-foreground/60"
      />
    </template>
    <TooltipHint v-if="props.hint" :text="props.hint" side="right">
      <span
        class="absolute inset-y-0 left-1/2 z-20 w-3 -translate-x-1/2"
        aria-hidden="true"
        data-handle-hint
      />
    </TooltipHint>
  </SplitterResizeHandle>
</template>

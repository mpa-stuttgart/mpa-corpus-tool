<script setup lang="ts">
import type { SliderRootEmits, SliderRootProps } from "reka-ui"
import type { HTMLAttributes } from "vue"
import { reactiveOmit } from "@vueuse/core"
import {
  SliderRange,
  SliderRoot,
  SliderThumb,
  SliderTrack,
  useForwardPropsEmits,
} from "reka-ui"
import { cn } from "@/lib/utils"

/**
 * A range control with one handle per value in `model-value` — two of them for
 * a from/to pair, which is the only use this house has for it.
 *
 * The thumb draws 16px and CATCHES 28px: `after:-inset-1.5` widens the hit area
 * without widening the mark. A handle you can see but not reliably grab is the
 * failure mode of every slider, and it is worst on the coarse pointer the rest
 * of index.css already accommodates.
 */
const props = defineProps<SliderRootProps & { class?: HTMLAttributes["class"] }>()

const emits = defineEmits<SliderRootEmits>()

const delegatedProps = reactiveOmit(props, "class")

const forwarded = useForwardPropsEmits(delegatedProps, emits)
</script>

<template>
  <SliderRoot
    data-slot="slider"
    v-bind="forwarded"
    :class="cn(
      'relative flex w-full touch-none items-center select-none data-[disabled]:opacity-50',
      props.class,
    )"
  >
    <SliderTrack
      data-slot="slider-track"
      class="bg-muted relative h-1.5 w-full grow overflow-hidden rounded-full"
    >
      <SliderRange data-slot="slider-range" class="bg-primary absolute h-full" />
    </SliderTrack>
    <SliderThumb
      v-for="(_, key) in (props.modelValue as number[] | undefined) ?? [0]"
      :key="key"
      data-slot="slider-thumb"
      class="border-primary bg-background ring-ring/50 focus-visible:ring-3 relative block size-4 shrink-0 rounded-full border-2 shadow-sm transition-[color,box-shadow] outline-none after:absolute after:-inset-1.5 after:content-[''] hover:ring-4 disabled:pointer-events-none"
    />
  </SliderRoot>
</template>

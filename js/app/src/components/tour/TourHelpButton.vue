<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Check, CircleQuestionMark } from "@lucide/vue";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { TooltipButton } from "@/components/ui/button";
import { TOURS_BY_ID, tourKey, type TourId } from "@/lib/tour/tours";
import { useToursStore } from "@/stores/tours";

/**
 * The question mark at the head of a whole page.
 *
 * The other half of the rule decided on 2026-09-07: a page carries its help at
 * its head, the workbench carries it in the rail. It goes FIRST in the actions
 * group, because help comes before the things that do something.
 *
 * One tour and it starts it, and the tooltip names it. Several and it opens a
 * list — a page with two working modes (watching a run, steering it) has two
 * answers to "what is this", and a button that silently picked one of them
 * would be picking for the reader.
 */
const props = defineProps<{ tours: TourId[] }>();

const { t } = useI18n();
const tours = useToursStore();
const open = ref(false);

const offered = computed(() => props.tours.map((id) => TOURS_BY_ID[id]));
const single = computed(() => (offered.value.length === 1 ? offered.value[0] : null));

function run(id: TourId) {
    open.value = false;
    void tours.start(id);
}
</script>

<template>
    <TooltipButton
        v-if="single"
        variant="ghost"
        size="icon-sm"
        :tooltip="t(tourKey(single, 'title'))"
        side="bottom"
        @click="run(single.id)"
    >
        <CircleQuestionMark class="size-3.5" />
    </TooltipButton>

    <Popover v-else v-model:open="open">
        <PopoverTrigger as-child>
            <button
                type="button"
                :aria-label="t('tours.menu.title')"
                class="inline-flex size-8 shrink-0 items-center justify-center rounded-md
                       text-muted-foreground outline-hidden ring-ring transition-colors
                       focus-visible:ring-2 hover:bg-accent hover:text-accent-foreground
                       data-[state=open]:bg-accent data-[state=open]:text-accent-foreground"
            >
                <CircleQuestionMark class="size-3.5" />
            </button>
        </PopoverTrigger>
        <PopoverContent side="bottom" align="end" class="w-72 p-1">
            <button
                v-for="tour in offered"
                :key="tour.id"
                type="button"
                class="flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left
                       transition-colors hover:bg-accent hover:text-accent-foreground"
                @click="run(tour.id)"
            >
                <span class="min-w-0 flex-1">
                    <span class="block truncate text-sm">{{ t(tourKey(tour, 'title')) }}</span>
                    <span class="block text-xs text-muted-foreground">
                        {{ t(tourKey(tour, 'hint')) }}
                    </span>
                </span>
                <Check
                    v-if="tours.hasSeen(tour.id)"
                    class="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
                    :aria-label="t('tours.menu.seen')"
                />
            </button>
        </PopoverContent>
    </Popover>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronDown, X } from "@lucide/vue";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/**
 * A filter badge: a pill button that opens a local popover menu to pick values.
 * When something is selected the pill turns "active", names the selected values
 * (up to {@link maxChips}, with a `+N` overflow counter) and swaps its chevron
 * for an X that clears the selection. The menu body is a slot so each filter
 * type supplies its own control.
 *
 * ONE PILL, NOT TWO HALVES (2026-09-02). The pill used to be two bordered
 * buttons welded together — the trigger and, once something was selected, a
 * clear button glued to its right. Six of those side by side is a row of twelve
 * outlines over a list that is itself a stack of thin rules, and the loudest
 * thing on the surface was the CONTROL and not the corpus. Now the wrapper
 * carries the shape and the fill, both buttons inside it are bare, and an
 * inactive badge has no outline at all — a quiet fill that only firms up on
 * hover. The X replaces the chevron rather than standing beside it: an active
 * badge already says it can be opened, and two glyphs for two different actions
 * on one pill is one glyph too many.
 *
 * `menuPlacement` decides whether the menu opens below (sources browser) or
 * above (agent composer, step 6) the badge.
 */
const props = withDefaults(
    defineProps<{
        label: string;
        /** Selected value labels; empty means nothing is selected. */
        chips: string[];
        /** How many chip names to spell out before collapsing to `+N`. */
        maxChips?: number;
        menuPlacement?: "bottom" | "top";
        /** Popover width/padding override for the menu body. */
        menuClass?: string;
        /** Open the menu the moment the badge mounts (freshly added via "+"). */
        defaultOpen?: boolean;
    }>(),
    { maxChips: 2, menuPlacement: "bottom", menuClass: "w-64 p-0", defaultOpen: false },
);

const emit = defineEmits<{ clear: [] }>();

const { t } = useI18n();

const active = computed(() => props.chips.length > 0);
const shownChips = computed(() => props.chips.slice(0, props.maxChips).join(", "));
const overflow = computed(() => Math.max(0, props.chips.length - props.maxChips));

/** The pill: shape and fill live on the wrapper so the buttons inside can be
 *  bare and the whole reads as one control. */
const WRAP = "inline-flex max-w-60 items-center rounded-full transition-colors";
const ACTIVE_WRAP = "bg-primary/10 text-foreground hover:bg-primary/15";
const INACTIVE_WRAP = "bg-muted/60 text-muted-foreground hover:bg-muted hover:text-foreground";

const TRIGGER =
    "inline-flex h-7 min-w-0 items-center gap-1 rounded-full pl-2.5 text-xs font-medium outline-none focus-visible:ring-ring/50 focus-visible:ring-3";
</script>

<template>
    <div :class="[WRAP, active ? ACTIVE_WRAP : INACTIVE_WRAP]">
        <Popover :default-open="defaultOpen">
            <PopoverTrigger as-child>
                <button
                    type="button"
                    :aria-label="label"
                    :class="[TRIGGER, active ? 'pr-1' : 'pr-2.5']"
                >
                    <!-- Active pills drop the filter name to save space; the
                         selected values identify the filter. -->
                    <span v-if="!active" class="shrink-0">{{ label }}</span>
                    <span v-else class="min-w-0 flex-1 truncate">{{ shownChips }}</span>
                    <span
                        v-if="overflow > 0"
                        class="shrink-0 rounded-full bg-foreground/10 px-1.5 text-[11px] leading-4"
                    >
                        +{{ overflow }}
                    </span>
                    <!-- Inactive: a chevron says the pill opens. Active: the X
                         beside it says the more useful thing, and the pill still
                         opens when its text is clicked. -->
                    <ChevronDown v-if="!active" class="size-3 shrink-0 opacity-50" />
                </button>
            </PopoverTrigger>
            <PopoverContent :side="menuPlacement" align="start" :class="menuClass">
                <slot />
            </PopoverContent>
        </Popover>

        <Tooltip v-if="active">
            <TooltipTrigger as-child>
                <button
                    type="button"
                    class="mr-1 inline-flex size-5 shrink-0 items-center justify-center rounded-full outline-none transition-colors hover:bg-foreground/10 focus-visible:ring-ring/50 focus-visible:ring-3"
                    :aria-label="t('filters.clear')"
                    @click="emit('clear')"
                >
                    <X class="size-3" />
                </button>
            </TooltipTrigger>
            <TooltipContent side="bottom">{{ t("filters.clear") }}</TooltipContent>
        </Tooltip>
    </div>
</template>

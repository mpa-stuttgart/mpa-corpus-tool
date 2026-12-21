<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { TooltipHint } from "@/components/ui/tooltip";
import { swarmAddress, type SwarmFind } from "@/composables/useAgent";
import { usePluginsStore } from "@/stores/plugins";

/**
 * One find as a chip — `[4] 752329 · S. 4` — a button that opens the find
 * where it points while the swarm goes on (2026-09-26). The number in front
 * is the one the merge gave it, absent before the merge; a ring says the
 * document column shows this very place.
 *
 * The place is labelled by the type that owns the item (the plugins store),
 * as every other list labels it; the report's name is shown without its
 * extension to keep a row of chips readable, and said whole to a screen
 * reader and on hover.
 */
const props = defineProps<{
    find: SwarmFind;
    /** The number the merge gave it. */
    no?: number;
    /** The document column shows this find right now. */
    showing?: boolean;
    /** The answer stands and does not cite it. */
    uncited?: boolean;
}>();

const emit = defineEmits<{ open: [find: SwarmFind] }>();

const { t, locale } = useI18n();
const plugins = usePluginsStore();

const place = computed(() => {
    const address = swarmAddress(props.find);
    return (address && plugins.labelFor(address, locale.value)) ?? props.find.place ?? "";
});
const stem = computed(() => props.find.file.replace(/\.[A-Za-z0-9]{1,5}$/, ""));
const label = computed(() => place.value
    ? t("agent.swarm.column.findAria", { file: props.find.file, place: place.value })
    : t("agent.swarm.column.findAriaFile", { file: props.find.file }));
</script>

<template>
    <span class="inline-flex max-w-full items-stretch">
        <TooltipHint :text="t('agent.swarm.column.findHint')">
            <button
                type="button"
                data-swarm-find
                :data-find-key="find.key"
                :data-find-showing="showing ? 'true' : undefined"
                :data-find-no="no"
                class="inline-flex max-w-full items-center gap-1 rounded-[6px] border bg-background px-1.5 py-px text-[11px] leading-5 transition-colors hover:bg-accent focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
                :class="showing ? 'border-primary/60 ring-2 ring-ring/40' : 'border-border'"
                :aria-label="label"
                :aria-current="showing ? 'true' : undefined"
                @click="emit('open', find)"
            >
                <span
                    v-if="no !== undefined"
                    class="shrink-0 rounded px-1 font-medium tabular-nums"
                    :class="uncited ? 'bg-muted text-muted-foreground' : 'bg-accent-blue/15 text-accent-blue-ink'"
                >{{ no }}</span>
                <span class="truncate font-medium text-foreground">{{ stem }}</span>
                <span v-if="place" class="shrink-0 text-muted-foreground">· {{ place }}</span>
            </button>
        </TooltipHint>
    </span>
</template>

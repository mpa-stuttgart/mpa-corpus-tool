<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronDown, ChevronRight, LoaderCircle,
         SquareArrowOutUpRight } from "@lucide/vue";
import { Button } from "../../ui/button";
import { TooltipHint } from "../../ui/tooltip";
import type { VectorInfo, VectorNeighbor } from "../../lib/runs";

/**
 * What a vector is NEAR — the nearest others in the same set.
 *
 * Its own component because four places draw the same list — a reading's
 * vector and a loose one on the projects page, and both again in the runs
 * sidebar — and the second copy of sixty lines of template is where they stop
 * agreeing.
 *
 * WHERE A NEIGHBOUR LEADS IS THE PARENT'S ANSWER. The same reasoning as
 * `EditorHost`, one level down: a neighbour is an ADDRESS, and which page
 * shows it depends on which page is asking. From the division of a file it is
 * the division of the neighbour's file; from a result in the runs view it is
 * that neighbour's result under the step that made the vector, because leaving
 * the runs view is not what somebody comparing two embeddings wants.
 *
 * `info` is `null` while it is being fetched, which is the state a spinner
 * belongs to.
 */
defineProps<{
    info: VectorInfo | null;
    /** Whether this neighbour can be opened at all — a row whose projection
     *  has gone answers with nothing, and a button that opens nothing is worse
     *  than no button. */
    canOpen: (nb: VectorNeighbor) => boolean;
    /** What the one way out is called, in the words of the page offering it. */
    openHint: string;
}>();
const emit = defineEmits<{ (e: "open", nb: VectorNeighbor): void }>();

const { t } = useI18n();

/** Which neighbour rows are open.
 *
 *  A neighbour arrives with its text (`preview`) and the report it sits in,
 *  and the list threw both away — it showed a score and a place, which is the
 *  one thing about a neighbour that cannot be judged on its own. "0.83, p. 41"
 *  says nothing about whether the embedding landed where it should; the
 *  sentence does. */
const open = ref<Set<number>>(new Set());

function toggle(targetId: number): void {
    const next = new Set(open.value);
    if (!next.delete(targetId)) next.add(targetId);
    open.value = next;
}
</script>

<template>
    <LoaderCircle
        v-if="info === null"
        class="size-3.5 animate-spin text-muted-foreground"
    />
    <ul v-else-if="info.neighbors?.length" class="divide-border/60 grid divide-y">
        <li v-for="nb in info.neighbors" :key="nb.target_id">
            <!-- Openable, because a score and a place cannot be judged: what
                 says whether the embedding landed where it should is the
                 neighbour's own text, which travels with it. -->
            <div
                class="flex cursor-pointer items-baseline gap-2 rounded-[4px] px-1 py-1 hover:bg-accent/30"
                role="button"
                tabindex="0"
                :aria-expanded="open.has(nb.target_id)"
                @click.stop="toggle(nb.target_id)"
                @keydown.enter.prevent.stop="toggle(nb.target_id)"
                @keydown.space.prevent.stop="toggle(nb.target_id)"
            >
                <component
                    :is="open.has(nb.target_id) ? ChevronDown : ChevronRight"
                    class="size-3 shrink-0 text-muted-foreground"
                />
                <span class="shrink-0 tabular-nums text-muted-foreground">
                    {{ nb.score.toFixed(2) }}
                </span>
                <span class="min-w-0 truncate">{{ nb.place || nb.filename }}</span>
            </div>
            <div v-if="open.has(nb.target_id)" class="ml-5 grid gap-1 pb-1.5">
                <div class="flex items-center gap-1.5">
                    <span
                        v-if="nb.filename"
                        class="text-muted-foreground min-w-0 flex-1 truncate text-[11px]"
                    >{{ nb.filename }}</span>
                    <div v-else class="flex-1" />
                    <!-- One way out, and where it leads is the parent's. -->
                    <TooltipHint v-if="canOpen(nb)" :text="openHint">
                        <Button
                            size="icon"
                            variant="ghost"
                            class="size-6 shrink-0"
                            :aria-label="openHint"
                            @click.stop="emit('open', nb)"
                        >
                            <SquareArrowOutUpRight class="size-3" />
                        </Button>
                    </TooltipHint>
                </div>
                <p
                    v-if="nb.preview"
                    class="whitespace-pre-wrap rounded-[6px] bg-background/70 px-2 py-1.5 leading-relaxed"
                >{{ nb.preview }}</p>
                <p v-else class="text-muted-foreground">{{ t("items.noText") }}</p>
            </div>
        </li>
    </ul>
    <p v-else class="text-muted-foreground">{{ t("items.noNeighbors") }}</p>
</template>

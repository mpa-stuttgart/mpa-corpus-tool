<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { LoaderCircle } from "@lucide/vue";
import { ScrollArea } from "../../ui/scroll-area";
import { useRunsStore } from "../../stores/runs";
import { usePipelineStore } from "../../stores/pipelines";
import { contentTypeUnit } from "../../lib/contentTypes";
import type { FileItem } from "../../lib/runs";
import ItemRow from "./ItemRow.vue";

/**
 * How ONE file was divided, and what the corpus holds about each piece.
 *
 * The projects page had a flat list of crops here. That is one type, of one
 * item, of one branch: everything a plugin contributes was invisible in it,
 * and so was every level except that one — the parts themselves, the layout
 * blocks under them, the evidence units the engine assembles. A file is
 * divided into parts and the parts carry items of their own, and this is that
 * tree, from `items.parent_id` and nothing else.
 *
 * Three things per piece, in the order somebody reading a report wants them:
 * WHERE it sits (in words, rendered by the type that owns the address), WHAT
 * the corpus says it contains, and whether anything embedded that. The steps
 * that led there open underneath — the same trace the run view shows — because
 * they answer a second question and would otherwise push the first one off the
 * row.
 */
const props = defineProps<{
    fileId: number;
    /** Which data state to read. Null is the live corpus, which is what the
     *  projects page means. */
    runId?: number | null;
    /** One piece to reveal: opened, with every level above it opened too, and
     *  scrolled to. Set when somebody arrived here FOR that piece — a
     *  neighbour of a vector, which may be anywhere in the corpus. */
    reveal?: { type: string; id: number } | null;
}>();

const { t, locale } = useI18n();
const store = useRunsStore();
const types = usePipelineStore();

const tree = ref<Awaited<ReturnType<typeof store.loadFileItems>>>(undefined);
const loading = ref(false);

/**
 * The type registry, because every name on this surface comes out of it — what
 * a file was divided INTO, what each piece is called, and whether the host can
 * draw a picture of it.
 *
 * Asked for here rather than assumed: the pipeline and run views load it on
 * their way in, and this component is also embedded by the projects page,
 * which does not. Without it every lookup falls back to the raw id and the
 * header reads "In 244 mpa/page geteilt". The call is idempotent — it returns
 * at once once the catalogue is in hand.
 */
void types.loadNodeTypes();

async function load(): Promise<void> {
    loading.value = true;
    tree.value = await store.loadFileItems(props.fileId, props.runId);
    loading.value = false;
}

watch(() => [props.fileId, props.runId], load, { immediate: true });

/** How many pieces there are at all, at every level — the number the header
 *  shows, because "12 Seiten" says nothing about the 40 crops under them. */
const total = computed(() => {
    const count = (items: FileItem[]): number =>
        items.reduce((n, i) => n + 1 + count(i.children), 0);
    return tree.value ? count(tree.value.items) : 0;
});

const itemKey = (item: FileItem) => `${item.type}:${item.id}`;

/**
 * The way down to the piece being revealed: every level from the top of the
 * tree to it, itself last, or empty when nothing is being revealed and when
 * the piece is not in THIS file.
 *
 * Computed here and not in the rows, because a row cannot see its ancestors —
 * the tree is `items.parent_id` and the component is recursive, so the only
 * place that holds the whole shape is the one that fetched it.
 */
const revealPath = computed(() => {
    const want = props.reveal;
    if (!want || !tree.value) return new Set<string>();
    const target = `${want.type}:${want.id}`;
    const trail = (items: FileItem[], above: string[]): string[] | null => {
        for (const item of items) {
            const here = [...above, itemKey(item)];
            if (itemKey(item) === target) return here;
            const deeper = trail(item.children, here);
            if (deeper) return deeper;
        }
        return null;
    };
    return new Set(trail(tree.value.items, []) ?? []);
});

/** The piece itself — the one that gets scrolled to and marked, and only when
 *  it was actually found. A ring on nothing is worse than no ring. */
const revealKey = computed(() => {
    const want = props.reveal;
    const target = want ? `${want.type}:${want.id}` : null;
    return target && revealPath.value.has(target) ? target : null;
});

/** The word for the file's parts, from the type that owns them. Never guessed:
 *  12 is "12 pages" for a report and "12 sheets" for a workbook, and beating
 *  somebody else's noun into a plural is not a rule the host may invent.
 *
 *  It goes beside a count, so it is the PLURAL that belongs here — the type
 *  answers with its singular when it declared no plural, which is the smaller
 *  lie of the two. */
const partWord = computed(() => {
    const id = tree.value?.part_type;
    return id ? contentTypeUnit(types.byContentType[id], locale.value, id) : "";
});
</script>

<template>
    <div class="flex h-full min-h-0 flex-col">
        <div
            v-if="tree"
            class="flex items-baseline gap-2 border-b px-3 py-2 text-[11px] text-muted-foreground"
        >
            <span class="font-medium text-foreground">
                {{ t("items.divided", { n: tree.parts, unit: partWord }) }}
            </span>
            <span>{{ t("items.total", { n: total }) }}</span>
        </div>

        <div v-if="loading && !tree" class="flex items-center gap-2 px-3 py-4 text-xs text-muted-foreground">
            <LoaderCircle class="size-3.5 animate-spin" />
            {{ t("items.loading") }}
        </div>

        <!-- Not divided yet is the ORDINARY state of a file the import has
             just registered: `files.part_type` is written by whoever divides,
             so it is empty until then. It is not an error and does not read
             like one. -->
        <p
            v-else-if="tree && !tree.items.length"
            class="px-3 py-4 text-center text-xs text-muted-foreground"
        >
            {{ t("items.notDivided") }}
        </p>

        <ScrollArea v-else-if="tree" class="min-h-0 flex-1">
            <ul class="divide-y">
                <ItemRow
                    v-for="item in tree.items"
                    :key="`${item.type}:${item.id}`"
                    :item="item"
                    :depth="0"
                    :run-id="runId ?? null"
                    :reveal-path="revealPath"
                    :reveal-key="revealKey"
                />
            </ul>
        </ScrollArea>

        <p v-else class="px-3 py-4 text-center text-xs text-muted-foreground">
            {{ store.error || t("items.unavailable") }}
        </p>
    </div>
</template>

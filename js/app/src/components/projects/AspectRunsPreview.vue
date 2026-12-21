<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * What a set of aspects keeps running, asked of the server (`graph.aspect_runs`)
 * — the same derivation the runs page counts with — so "nothing runs" is
 * something a person sees before the scheduler shows it by doing nothing.
 *
 * Asked where the host says (`endpoint`): through the project for who manages
 * it (`/api/projects/{id}/aspects/runs`), through the group while one is made
 * in it (`/api/groups/{id}/aspects/runs`) — a group's admin chooses a scope
 * with this card beside it, not only the global admin (2026-10-15). `null`
 * draws nothing.
 *
 * Its own component because it is drawn BESIDE the scope picker (`sideCard`),
 * not under it: under it, it was below the fold of a scrolling popover.
 */
const props = defineProps<{
    /** The POST route that answers; `null` asks nothing. */
    endpoint: string | null;
    aspects: string[];
    title: string;
}>();

const { t, n } = useI18n();

interface PreviewNode { node_id: string; kind: string; state: "runs" | "off" | "always" }
const preview = ref<PreviewNode[] | null>(null);
const failed = ref(false);
const busy = ref(false);
let asked = 0;

async function ask(): Promise<void> {
    if (props.endpoint == null) return;
    const mine = ++asked;
    busy.value = true;
    failed.value = false;
    try {
        const res = await fetch(props.endpoint, {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ aspects: props.aspects }),
        });
        if (!res.ok) throw new Error(String(res.status));
        const body = await res.json();
        if (mine === asked) preview.value = body.nodes ?? [];
    } catch {
        if (mine === asked) {
            preview.value = null;
            failed.value = true;
        }
    } finally {
        if (mine === asked) busy.value = false;
    }
}

watch(() => [props.endpoint, props.aspects.join("|")], () => void ask(),
      { immediate: true });

const running = computed(() => (preview.value ?? []).filter((x) => x.state !== "off"));
const stopped = computed(() => (preview.value ?? []).filter((x) => x.state === "off"));
</script>

<template>
    <div class="text-sm">
        <div class="mb-1 flex items-center gap-1.5 text-xs font-medium">
            {{ title }}
            <Loader2 v-if="busy" class="size-3 animate-spin" />
        </div>
        <p v-if="failed" class="text-muted-foreground text-xs">
            {{ t("projects.scope.failed") }}
        </p>
        <template v-else-if="preview">
            <p
                class="text-xs"
                :class="running.length ? 'text-muted-foreground' : 'text-amber-700 dark:text-amber-300'"
            >
                {{ running.length
                    ? t("projects.scope.runs", { n: n(running.length), total: n(preview.length) })
                    : t("projects.scope.runsNone") }}
            </p>
            <div v-if="running.length" class="mt-1.5 flex flex-wrap gap-1">
                <TooltipHint v-for="x in running" :key="x.node_id" :text="x.kind">
                    <span
                        class="rounded-[6px] bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-700 dark:text-emerald-300"
                    >{{ x.node_id }}</span>
                </TooltipHint>
            </div>
            <div v-if="running.length && stopped.length" class="mt-1.5 flex flex-wrap items-center gap-1">
                <span class="text-muted-foreground mr-0.5 text-[11px]">{{ t("projects.scope.off") }}:</span>
                <TooltipHint v-for="x in stopped" :key="x.node_id" :text="x.kind">
                    <span
                        class="bg-muted text-muted-foreground rounded-[6px] px-1.5 py-0.5 font-mono text-[10px]"
                    >{{ x.node_id }}</span>
                </TooltipHint>
            </div>
        </template>
        <p v-else class="text-muted-foreground text-xs">{{ t("projects.scope.loading") }}</p>
    </div>
</template>

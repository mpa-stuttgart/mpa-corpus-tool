<script setup lang="ts">
import { computed, onMounted, onUnmounted } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2, PauseCircle } from "@lucide/vue";
import { TooltipHint } from "@/components/ui/tooltip";
import { useAdminStore } from "@/stores/admin";

/**
 * What the analysis is doing right now, as one line.
 *
 * It used to be the header of the Documents page and outlived it: the numbers
 * are about the corpus, not about a list of files, and the page that shows the
 * holdings is where somebody asks "is it done yet". This subscribes to the
 * event stream itself (one message per second at most, and only on change), so
 * whoever renders it does not have to know that there is a stream.
 *
 * Everything here is now counted over the primary pipeline's OWN steps. It
 * used to add up four fixed stages — metadata, graphics, page vectors, figure
 * vectors — which were four node kinds named in the backend: a pipeline whose
 * work happened anywhere else reported itself finished while it ran, and a
 * step contributed by a plugin could never have appeared at all.
 */
// The root is a TooltipHint, which renders its slot bare when there is no
// error to show — a fragment, where a `data-tour` given to this component is
// dropped. So whatever the caller passes goes on the line itself.
defineOptions({ inheritAttrs: false });

const { t } = useI18n();
const admin = useAdminStore();

/** How far the primary pipeline has got. `active` = there is work outstanding
 *  anywhere, the blob index included. */
const progress = computed(() => {
    const s = admin.status;
    if (!s?.progress) return null;
    const { done, total } = s.progress;
    const pct = total ? Math.round((done / total) * 100) : 100;
    return { total, done, pct, active: s.pending.index > 0 || done < total };
});

/** What the worker is in RIGHT NOW, as one sentence. The scheduler picks a
 *  STEP, so the step is what names the work — an embedding slice carries no
 *  filename worth a headline, and naming its node does. */
const nowLabel = computed(() => {
    const s = admin.status;
    if (!s) return "";
    const w = s.worker;
    if (w.busy && w.step)
        return w.doc
            ? t("documents.status.stepOn", { step: w.step, doc: w.doc })
            : t("documents.status.step", { step: w.step });
    if (s.index.busy && s.index.doc) return t("documents.status.indexing", { doc: s.index.doc });
    if (s.reconcile?.busy) return t("documents.status.reconciling");
    if (s.paused?.models) return t("documents.status.paused");
    return "";
});

/** A capability a step needs and this machine has not got — the general form
 *  of what was a banner about Tesseract. Named, because "something is missing"
 *  is not actionable and the name is. */
const missing = computed(() =>
    Object.entries(admin.status?.ready ?? {}).filter(([, there]) => !there).map(([n]) => n));

let unwatch: (() => void) | undefined;
onMounted(() => (unwatch = admin.watchAnalysis()));
onUnmounted(() => unwatch?.());
</script>

<template>
    <TooltipHint v-if="admin.status && progress" :text="admin.status.worker.last_error ?? ''">
        <div v-bind="$attrs" class="flex min-w-0 items-center justify-end gap-2 text-xs text-muted-foreground">
            <template v-if="progress.active">
                <Loader2
                    v-if="admin.status.worker.busy || admin.status.index.busy"
                    class="size-3.5 shrink-0 animate-spin"
                />
                <PauseCircle v-else-if="admin.status.paused?.models" class="size-3.5 shrink-0" />
                <div class="h-1.5 w-20 shrink-0 overflow-hidden rounded-full bg-muted">
                    <div
                        class="h-full rounded-full bg-primary transition-all"
                        :style="{ width: progress.pct + '%' }"
                    />
                </div>
                <span class="shrink-0 tabular-nums">
                    {{ t("documents.status.progress", { done: progress.done, total: progress.total, pct: progress.pct }) }}
                </span>
                <span v-if="admin.status.pending.index" class="shrink-0">
                    {{ t("documents.status.pendingIndex", { count: admin.status.pending.index }) }}
                </span>
                <span v-if="missing.length" class="shrink-0 text-amber-700 dark:text-amber-400">
                    {{ t("documents.status.notReady", { names: missing.join(", ") }) }}
                </span>
                <span v-if="nowLabel" class="min-w-0 truncate">· {{ nowLabel }}</span>
            </template>
            <span v-else>{{ t("documents.status.idle") }}</span>
        </div>
    </TooltipHint>
</template>

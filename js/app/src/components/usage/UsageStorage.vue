<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { Info, Loader2, RefreshCw } from "@lucide/vue";
import { TooltipButton } from "@/components/ui/button";
import { TooltipHint } from "@/components/ui/tooltip";
import { derived, derivedBytes, originals, type StorageUsage } from "./usage";
import { useUsageFormat } from "./useUsageFormat";

/**
 * What a group holds, from the last snapshot: its originals — those the
 * platform keeps and those a directory agent keeps on its own machine —
 * and what the analysis derived from them, kind by kind. A group's share of
 * the indexes every group shares is an estimate by rows, said as one.
 */
const props = defineProps<{ storage: StorageUsage; busy?: boolean }>();
const emit = defineEmits<{ recount: [] }>();

const { t } = useI18n();
const f = useUsageFormat();

const own = computed(() => originals(props.storage.kinds));
const rows = computed(() => derived(props.storage.kinds));
const total = computed(() => derivedBytes(props.storage.kinds));
const indexes = computed(() => Object.entries(props.storage.index_estimate ?? {}));
const counting = computed(() => props.busy || props.storage.running);
</script>

<template>
    <section class="grid gap-2" data-usage-storage>
        <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
            {{ t("usage.storage.title") }}
            <span class="font-normal">
                {{ storage.taken_at
                    ? t("usage.storage.takenAt", { when: f.when(storage.taken_at) })
                    : t("usage.storage.never") }}
            </span>
            <Loader2 v-if="counting" class="size-3.5 animate-spin" />
            <TooltipButton
                variant="ghost"
                size="icon-xs"
                :tooltip="t('usage.storage.recountHint')"
                :disabled="counting"
                data-usage-recount
                @click="emit('recount')"
            >
                <RefreshCw />
            </TooltipButton>
        </h3>
        <p v-if="storage.error" class="text-xs text-destructive" role="alert">{{ storage.error }}</p>
        <div class="grid grid-cols-2 gap-2">
            <div class="rounded-[10px] border px-3 py-2" data-usage-originals="platform">
                <div class="flex items-center gap-1 text-xs text-muted-foreground">
                    {{ t("usage.storage.platform") }}
                    <TooltipHint :text="t('usage.storage.platformHint')">
                        <Info class="size-3" role="img" :aria-label="t('usage.storage.platformHint')" />
                    </TooltipHint>
                </div>
                <div class="text-lg font-medium tabular-nums">{{ f.bytes(own.platform.bytes) }}</div>
                <div class="text-xs text-muted-foreground">{{ t("usage.storage.files", { n: f.count(own.platform.rows) }) }}</div>
            </div>
            <div class="rounded-[10px] border px-3 py-2" data-usage-originals="agent">
                <div class="flex items-center gap-1 text-xs text-muted-foreground">
                    {{ t("usage.storage.agent") }}
                    <TooltipHint :text="t('usage.storage.agentHint')">
                        <Info class="size-3" role="img" :aria-label="t('usage.storage.agentHint')" />
                    </TooltipHint>
                </div>
                <div class="text-lg font-medium tabular-nums">{{ f.bytes(own.agent.bytes) }}</div>
                <div class="text-xs text-muted-foreground">{{ t("usage.storage.files", { n: f.count(own.agent.rows) }) }}</div>
            </div>
        </div>
        <table class="w-full text-xs">
            <thead class="text-left">
                <tr class="border-b text-muted-foreground">
                    <th class="py-1.5 pr-2 font-medium">{{ t("usage.storage.derived") }}</th>
                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.storage.rows") }}</th>
                    <th class="py-1.5 pl-2 text-right font-medium">{{ t("usage.storage.bytes") }}</th>
                </tr>
            </thead>
            <tbody>
                <tr v-for="row in rows" :key="row.kind" class="border-b last:border-b-0" :data-usage-kind="row.kind">
                    <td class="py-1 pr-2">{{ t(`usage.storage.kinds.${row.kind}`) }}</td>
                    <td class="px-2 py-1 text-right tabular-nums">{{ f.count(row.rows) }}</td>
                    <td class="py-1 pl-2 text-right tabular-nums">{{ f.bytes(row.bytes) }}</td>
                </tr>
                <tr class="font-medium">
                    <td class="py-1 pr-2">{{ t("usage.storage.total") }}</td>
                    <td />
                    <td class="py-1 pl-2 text-right tabular-nums">{{ f.bytes(total) }}</td>
                </tr>
            </tbody>
        </table>
        <div v-if="indexes.length" class="grid gap-1 text-xs" data-usage-indexes>
            <div class="flex items-center gap-1 text-muted-foreground">
                {{ t("usage.storage.indexes") }}
                <TooltipHint :text="t('usage.storage.indexesHint')">
                    <Info class="size-3" role="img" :aria-label="t('usage.storage.indexesHint')" />
                </TooltipHint>
            </div>
            <div v-for="[kind, share] in indexes" :key="kind" class="flex justify-between gap-2">
                <span>{{ t(`usage.storage.kinds.${kind}`) }}</span>
                <span class="tabular-nums">
                    ≈ {{ f.bytes(share.bytes) }}
                    <span class="text-muted-foreground">({{ Math.round(share.share * 100) }} %)</span>
                </span>
            </div>
        </div>
    </section>
</template>

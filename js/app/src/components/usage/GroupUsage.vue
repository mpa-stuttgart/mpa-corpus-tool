<script setup lang="ts">
import { watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import UsagePeriodPicker from "./UsagePeriodPicker.vue";
import UsagePipeline from "./UsagePipeline.vue";
import UsageStorage from "./UsageStorage.vue";
import UsageTokens from "./UsageTokens.vue";
import { fetchGroupUsage, type GroupUsage } from "./usage";
import { useUsageReport } from "./useUsageReport";

/**
 * What the group uses (2026-12-16), for its admins: the tab „Nutzung“ of the
 * group page. What it holds (the last snapshot), what its models spent in the
 * period, and how long the pipeline ran for it. A project shared into another
 * group counts here, for the group that owns it.
 */
const props = defineProps<{ groupId: number }>();

const { t } = useI18n();
const usage = useUsageReport<GroupUsage>(
    (period, lang) => fetchGroupUsage(props.groupId, period, lang),
    (r) => r.storage.running,
    () => props.groupId,
);
const { report, error, loading, busy } = usage;

watch(() => props.groupId, () => void usage.load());
</script>

<template>
    <div class="grid gap-6" data-group-usage>
        <div class="flex flex-wrap items-center justify-between gap-2">
            <UsagePeriodPicker @change="usage.load($event)" />
            <Loader2 v-if="loading" class="size-4 animate-spin text-muted-foreground" />
        </div>
        <p v-if="error" class="text-sm text-destructive" role="alert">
            {{ t("usage.error", { error }) }}
        </p>
        <template v-if="report">
            <UsageStorage :storage="report.storage" :busy="busy" @recount="usage.countAgain()" />
            <UsageTokens :tokens="report.tokens" />
            <UsagePipeline :pipeline="report.pipeline" />
        </template>
    </div>
</template>

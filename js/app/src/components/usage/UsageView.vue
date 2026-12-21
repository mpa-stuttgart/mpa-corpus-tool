<script setup lang="ts">
import { computed, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { Gauge, Info, Loader2, RefreshCw } from "@lucide/vue";
import { TooltipButton } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { TooltipHint } from "@/components/ui/tooltip";
import PageHeader from "@/components/shell/PageHeader.vue";
import PageShell from "@/components/shell/PageShell.vue";
import PeopleTabs from "@/components/users/PeopleTabs.vue";
import { useAuthStore } from "@/stores/auth";
import UsagePeriodPicker from "./UsagePeriodPicker.vue";
import UsagePipeline from "./UsagePipeline.vue";
import UsageEstimated from "./UsageEstimated.vue";
import UsageTokens from "./UsageTokens.vue";
import {
    derivedBytes,
    fetchInstallationUsage,
    originals,
    type GroupFigures,
    type InstallationUsage,
} from "./usage";
import { useUsageFormat } from "./useUsageFormat";
import { useUsageReport } from "./useUsageReport";

/**
 * Every group side by side (`/admin/usage`, 2026-12-16): the global admin's,
 * a tab beside the accounts, the groups, the feedback and the installation —
 * it reads across groups, which only the global admin does, and it is about
 * the groups, not a setting of the installation. The chat uploads, which
 * belong to no group, are a row of their own; below the table what belongs
 * to no group at all (the database, the indexes, the blob store) and the
 * installation's tokens and pipeline time as a whole.
 */
const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const f = useUsageFormat();

watch(
    () => auth.ready && auth.user?.isAdmin,
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);

const usage = useUsageReport<InstallationUsage>(
    (period, lang) => fetchInstallationUsage(period, lang),
    (r) => r.installation.storage.running,
    () => null,
);
const { report, error, loading, busy } = usage;

const counting = computed(() => busy.value || !!report.value?.installation.storage.running);

const rows = computed<(GroupFigures & { label: string })[]>(() => {
    const r = report.value;
    if (!r) return [];
    return [
        ...r.groups.map((g) => ({ ...g, label: g.name })),
        { ...r.uploads, label: t("usage.admin.uploads") },
    ];
});
</script>

<template>
    <PageShell>
        <template #header>
            <PageHeader :icon="Gauge" :title="t('rail.usersAndGroups')">
                <PeopleTabs current="usage" />
            </PageHeader>
        </template>

        <ScrollArea class="min-h-0 flex-1">
            <div class="mx-auto grid max-w-6xl gap-6 p-4" data-installation-usage>
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <UsagePeriodPicker @change="usage.load($event)" />
                    <Loader2 v-if="loading" class="size-4 animate-spin text-muted-foreground" />
                </div>
                <p v-if="error" class="text-sm text-destructive" role="alert">
                    {{ t("usage.error", { error }) }}
                </p>
                <template v-if="report">
                    <section class="grid gap-2 overflow-x-auto">
                        <h3 class="flex items-center gap-1 text-xs font-medium text-muted-foreground">
                            {{ t("usage.admin.title") }}
                            <TooltipHint :text="t('usage.admin.hint')">
                                <Info class="size-3" role="img" :aria-label="t('usage.admin.hint')" />
                            </TooltipHint>
                        </h3>
                        <table class="w-full min-w-[48rem] text-xs" data-usage-groups>
                            <thead class="text-left">
                                <tr class="border-b text-muted-foreground">
                                    <th class="py-1.5 pr-2 font-medium">{{ t("usage.admin.group") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.storage.platform") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.storage.agent") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.storage.derived") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.models.prompt") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.models.completion") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.pipeline.wall") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.pipeline.sliceTime") }}</th>
                                    <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.pipeline.items") }}</th>
                                    <th class="py-1.5 pl-2 text-right font-medium">{{ t("usage.pipeline.cpu") }}</th>
                                </tr>
                            </thead>
                            <tbody>
                                <tr
                                    v-for="g in rows"
                                    :key="g.id"
                                    class="border-b last:border-b-0"
                                    :data-usage-group="g.id"
                                >
                                    <td class="py-1 pr-2 break-words" :class="{ 'text-muted-foreground': g.id === 0 }">{{ g.label }}</td>
                                    <td class="px-2 py-1 text-right tabular-nums">{{ f.bytes(originals(g.storage).platform.bytes) }}</td>
                                    <td class="px-2 py-1 text-right tabular-nums">{{ f.bytes(originals(g.storage).agent.bytes) }}</td>
                                    <td class="px-2 py-1 text-right tabular-nums">{{ f.bytes(derivedBytes(g.storage)) }}</td>
                                    <td class="px-2 py-1 text-right tabular-nums">
                                        {{ f.count(g.prompt) }}<UsageEstimated :n="g.estimated ?? 0" />
                                    </td>
                                    <td class="px-2 py-1 text-right tabular-nums">{{ f.count(g.completion) }}</td>
                                    <td class="px-2 py-1 text-right tabular-nums">{{ f.duration(g.wall_ms) }}</td>
                                    <td class="px-2 py-1 text-right tabular-nums">{{ f.duration(g.slice_ms) }}</td>
                                    <td class="px-2 py-1 text-right tabular-nums">{{ f.count(g.items) }}</td>
                                    <td class="py-1 pl-2 text-right tabular-nums">
                                        {{ g.cpu_items ? f.duration(g.cpu_ms) : "–" }}
                                    </td>
                                </tr>
                            </tbody>
                        </table>
                    </section>

                    <section class="grid gap-2" data-usage-installation>
                        <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                            {{ t("usage.admin.installation") }}
                            <span class="font-normal">
                                {{ report.installation.storage.taken_at
                                    ? t("usage.storage.takenAt", { when: f.when(report.installation.storage.taken_at) })
                                    : t("usage.storage.never") }}
                            </span>
                            <Loader2 v-if="counting" class="size-3.5 animate-spin" />
                            <TooltipButton
                                variant="ghost"
                                size="icon-xs"
                                :tooltip="t('usage.storage.recountHint')"
                                :disabled="counting"
                                data-usage-recount
                                @click="usage.countAgain()"
                            >
                                <RefreshCw />
                            </TooltipButton>
                        </h3>
                        <p v-if="report.installation.storage.error" class="text-xs text-destructive" role="alert">
                            {{ report.installation.storage.error }}
                        </p>
                        <div
                            v-for="(m, kind) in report.installation.storage.kinds"
                            :key="kind"
                            class="flex justify-between gap-2 text-xs"
                        >
                            <span>{{ t(`usage.storage.kinds.${kind}`) }}</span>
                            <span class="tabular-nums">{{ f.bytes(m.bytes) }}</span>
                        </div>
                    </section>

                    <UsageTokens :tokens="report.installation.tokens" />
                    <UsagePipeline :pipeline="report.installation.pipeline" />
                </template>
            </div>
        </ScrollArea>
    </PageShell>
</template>

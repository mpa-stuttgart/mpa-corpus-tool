<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { Info } from "@lucide/vue";
import { TooltipHint } from "@/components/ui/tooltip";
import { byModel, byPurpose, tokenTotal, type TokenRow, type TokenSum } from "./usage";
import { useUsageFormat } from "./useUsageFormat";
import UsageEstimated from "./UsageEstimated.vue";

/**
 * The tokens the models read and wrote, by what they were for and by model.
 * Tokens and not GPU time: a service batches the calls of everybody, so a
 * second of GPU belongs to no one call; the tokens a call carried are exact.
 */
const props = defineProps<{ tokens: TokenRow[] }>();

const { t } = useI18n();
const f = useUsageFormat();

const purposes = computed(() => byPurpose(props.tokens));
const models = computed(() => byModel(props.tokens));
const total = computed(() => tokenTotal(props.tokens));

/** "Pipeline: vision.describe" for a step, "Comparison: Subagent" for what
 *  a comparison spent, the purpose alone otherwise. */
function purposeLabel(row: TokenSum): string {
    const [purpose, detail] = row.key.split(":", 2) as [string, string | undefined];
    const name = t(`usage.models.purposes.${purpose}`);
    if (!detail) return name;
    const kind = purpose === "comparison" ? t(`usage.models.purposes.${detail}`) : detail;
    return t("usage.models.step", { purpose: name, kind });
}

const tables = computed(() => [
    { key: "purpose", head: t("usage.models.purpose"), rows: purposes.value, label: purposeLabel },
    { key: "model", head: t("usage.models.model"), rows: models.value, label: (r: TokenSum) => r.key },
]);
</script>

<template>
    <section class="grid gap-2" data-usage-tokens>
        <h3 class="flex items-center gap-1 text-xs font-medium text-muted-foreground">
            {{ t("usage.models.title") }}
            <TooltipHint :text="t('usage.models.hint')">
                <Info class="size-3" role="img" :aria-label="t('usage.models.hint')" />
            </TooltipHint>
        </h3>
        <p v-if="!tokens.length" class="text-xs text-muted-foreground">{{ t("usage.models.none") }}</p>
        <template v-else>
            <p class="text-xs" data-usage-token-total>
                {{ t("usage.models.total", {
                    prompt: f.count(total.prompt),
                    completion: f.count(total.completion),
                    calls: f.count(total.calls),
                }) }}
            </p>
            <table v-for="table in tables" :key="table.key" class="w-full text-xs" :data-usage-tokens-by="table.key">
                <thead class="text-left">
                    <tr class="border-b text-muted-foreground">
                        <th class="py-1.5 pr-2 font-medium">{{ table.head }}</th>
                        <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.models.prompt") }}</th>
                        <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.models.completion") }}</th>
                        <th class="py-1.5 pl-2 text-right font-medium">{{ t("usage.models.calls") }}</th>
                    </tr>
                </thead>
                <tbody>
                    <tr v-for="row in table.rows" :key="row.key" class="border-b last:border-b-0">
                        <td class="py-1 pr-2 break-words">
                            {{ table.label(row) }}<UsageEstimated :n="row.estimated" />
                        </td>
                        <td class="px-2 py-1 text-right tabular-nums">{{ f.count(row.prompt) }}</td>
                        <td class="px-2 py-1 text-right tabular-nums">{{ f.count(row.completion) }}</td>
                        <td class="py-1 pl-2 text-right tabular-nums">{{ f.count(row.calls) }}</td>
                    </tr>
                </tbody>
            </table>
            <p class="text-xs text-muted-foreground">{{ t("usage.models.allocated") }}</p>
            <p v-if="total.estimated" class="text-xs text-muted-foreground" data-usage-estimated-note>
                {{ t("usage.models.estimated", { n: f.count(total.estimated) }) }}
            </p>
        </template>
    </section>
</template>

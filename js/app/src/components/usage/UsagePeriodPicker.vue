<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PERIOD_CHOICES, periodQuery, type Period, type PeriodChoice } from "./usage";

/**
 * The period a usage page reads: the last day, week or month, or two dates.
 * Emits the `from`/`to` the API takes, or nothing while two dates do not
 * make a period yet.
 */
const emit = defineEmits<{ change: [period: Period] }>();

const { t } = useI18n();

const choice = ref<PeriodChoice>("7d");
const today = new Date().toISOString().slice(0, 10);
const from = ref(today);
const to = ref(today);

const query = computed(() =>
    periodQuery(choice.value, new Date(), { from: from.value, to: to.value }),
);
const invalid = computed(() => choice.value === "custom" && query.value === null);

watch(
    [choice, from, to],
    () => {
        if (query.value) emit("change", query.value);
    },
    { immediate: true },
);
</script>

<template>
    <div class="flex flex-wrap items-center gap-2" data-usage-period>
        <Tabs v-model="choice">
            <TabsList
                class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5"
                :aria-label="t('usage.period.label')"
            >
                <TabsTrigger
                    v-for="c in PERIOD_CHOICES"
                    :key="c"
                    :value="c"
                    class="rounded-full px-3 py-1.5 text-xs"
                >
                    {{ t(`usage.period.${c}`) }}
                </TabsTrigger>
            </TabsList>
        </Tabs>
        <template v-if="choice === 'custom'">
            <label class="flex items-center gap-1.5 text-xs text-muted-foreground">
                {{ t("usage.period.from") }}
                <Input v-model="from" type="date" class="h-8 w-36" :aria-invalid="invalid" />
            </label>
            <label class="flex items-center gap-1.5 text-xs text-muted-foreground">
                {{ t("usage.period.to") }}
                <Input v-model="to" type="date" class="h-8 w-36" :aria-invalid="invalid" />
            </label>
            <span v-if="invalid" class="text-xs text-destructive" role="alert">
                {{ t("usage.period.invalid") }}
            </span>
        </template>
    </div>
</template>

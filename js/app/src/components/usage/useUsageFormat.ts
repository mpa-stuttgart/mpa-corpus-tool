import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { formatBytes, formatCount, formatDuration, type DurationUnits } from "./usage";

/** The usage tables' numbers in the page's language: bytes, durations, counts. */
export function useUsageFormat() {
    const { t, locale } = useI18n();
    const units = computed<DurationUnits>(() => ({
        d: t("usage.units.d"),
        h: t("usage.units.h"),
        min: t("usage.units.min"),
        s: t("usage.units.s"),
    }));
    return {
        bytes: (n: number) => formatBytes(n, locale.value),
        duration: (ms: number) => formatDuration(ms, units.value),
        count: (n: number) => formatCount(n, locale.value),
        when: (iso: string | null) =>
            iso ? new Date(iso).toLocaleString(locale.value) : "",
    };
}

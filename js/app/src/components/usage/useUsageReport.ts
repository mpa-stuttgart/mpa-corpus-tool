import { onBeforeUnmount, ref, type Ref } from "vue";
import { useI18n } from "vue-i18n";
import { recount, type Period } from "./usage";

/** While a snapshot runs, the page asks again this often. */
const POLL_MS = 3000;

/**
 * One usage report on a page: read for a period, read again after a
 * recount until the snapshot is through, and the error if it failed.
 * `read` is the door (`fetchGroupUsage` or `fetchInstallationUsage`).
 */
export function useUsageReport<T>(
    read: (period: Period, lang: string) => Promise<T>,
    running: (report: T) => boolean,
    group: () => number | null,
) {
    const { locale } = useI18n();
    const report = ref<T | null>(null) as Ref<T | null>;
    const error = ref<string>();
    const loading = ref(false);
    const busy = ref(false);
    let period: Period | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function load(next?: Period): Promise<void> {
        if (next) period = next;
        if (!period) return;
        clearTimeout(timer);
        loading.value = true;
        try {
            report.value = await read(period, locale.value);
            error.value = undefined;
            if (running(report.value)) timer = setTimeout(() => void load(), POLL_MS);
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
        } finally {
            loading.value = false;
        }
    }

    async function countAgain(): Promise<void> {
        busy.value = true;
        try {
            await recount(group(), locale.value);
            await load();
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
        } finally {
            busy.value = false;
        }
    }

    onBeforeUnmount(() => clearTimeout(timer));
    return { report, error, loading, busy, load, countAgain };
}

import { defineStore } from "pinia";
import { computed, watch, watchEffect } from "vue";
import { usePreferredDark, useStorage } from "@vueuse/core";
import { i18n, DEFAULT_LOCALE, SUPPORTED_LOCALES, type AppLocale } from "@/i18n";
import { STORAGE_KEYS } from "@/lib/storageKeys";

/** The two themes there are. There is no third, system-following one. */
export type Theme = "light" | "dark";

/**
 * Persisted user settings (language, color theme, default LLM).
 *
 * - Theme is binary: light or dark, persisted in localStorage and applied as the
 *   `dark` class on the document element. The system preference decides only
 *   what the first visit looks like — from the first explicit choice on, the
 *   theme is the user's and no longer follows the desktop switching around them.
 * - Language and default LLM are persisted via `useStorage` (localStorage) and
 *   survive reloads. Language changes are mirrored into the i18n instance.
 * - The data state a research retrieves against lives here too (2026-09-02):
 *   it used to be a picker inside the composer, and a switch that sits where
 *   questions are typed reads as a property of THIS question — it is not, it
 *   is which corpus the whole application answers from. Chosen once, in the
 *   settings; the comparison lab keeps its own per-column picker, because
 *   there the point IS to have two at once.
 */
export const useSettingsStore = defineStore("settings", () => {
    const preferredDark = usePreferredDark();
    const theme = useStorage<Theme>(STORAGE_KEYS.theme, preferredDark.value ? "dark" : "light");
    // Anything but the two modes — an "auto" from the earlier three-way setting,
    // or a hand-edited entry — resolves once against the system and stays put.
    if (theme.value !== "light" && theme.value !== "dark") {
        theme.value = preferredDark.value ? "dark" : "light";
    }

    watchEffect(() => {
        document.documentElement.classList.toggle("dark", theme.value === "dark");
    });

    const language = useStorage<AppLocale>(STORAGE_KEYS.language, DEFAULT_LOCALE);
    const defaultLlm = useStorage<string>(STORAGE_KEYS.defaultLlm, "");
    // The run a retrieval reads from (pipeline_runs.id). `null` means "follow
    // the adopted data state" — the normal case, and the reason this is not
    // seeded with whatever run happened to be adopted on first visit: a stored
    // number would freeze this browser onto that run for good.
    const dataStateRunId = useStorage<number | null>(STORAGE_KEYS.dataState, null);

    // Keep the i18n active locale in sync with the persisted language.
    watch(
        language,
        (value) => {
            const next = SUPPORTED_LOCALES.includes(value) ? value : DEFAULT_LOCALE;
            i18n.global.locale.value = next;
        },
        { immediate: true },
    );

    function toggleTheme() {
        theme.value = theme.value === "dark" ? "light" : "dark";
    }

    function setTheme(value: Theme) {
        theme.value = value;
    }

    /** Flip between the two supported UI languages. */
    function toggleLanguage() {
        language.value = language.value === "de" ? "en-US" : "de";
    }

    function setLanguage(value: AppLocale) {
        language.value = value;
    }

    function setDefaultLlm(value: string) {
        defaultLlm.value = value;
    }

    /** Pick the data state, or `null` to follow the adopted one. */
    function setDataStateRunId(value: number | null) {
        dataStateRunId.value = value;
    }

    const isDark = computed(() => theme.value === "dark");

    return {
        theme,
        isDark,
        language,
        defaultLlm,
        dataStateRunId,
        toggleTheme,
        setTheme,
        toggleLanguage,
        setLanguage,
        setDefaultLlm,
        setDataStateRunId,
    };
});

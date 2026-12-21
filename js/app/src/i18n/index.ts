import { createI18n } from "vue-i18n";
import { messages } from "./messages";

export const SUPPORTED_LOCALES = ["de", "en-US"] as const;
export type AppLocale = (typeof SUPPORTED_LOCALES)[number];

export const DEFAULT_LOCALE: AppLocale = "de";

/**
 * Central i18n instance. German is the default; American English is the
 * fallback. The active locale is driven by the settings store (persisted).
 */
export const i18n = createI18n({
    legacy: false,
    locale: DEFAULT_LOCALE,
    fallbackLocale: "en-US",
    messages,
});

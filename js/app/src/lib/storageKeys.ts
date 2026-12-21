/**
 * Every name this application keeps in the browser's storage, in one place.
 *
 * Per browser, not per account: the theme, the language, which tours were
 * seen, how wide the conversation was pulled. All of them carry the prefix
 * `mpa-` since the tool is called MPA (2026-10-14; MPA-Corpus since 2026-11-30).
 *
 * A new entry gets its name here, so the guard test sees it.
 */

/** localStorage, one value each. */
export const STORAGE_KEYS = {
    theme: "mpa-theme",
    language: "mpa-language",
    defaultLlm: "mpa-default-llm",
    dataState: "mpa-data-state",
    tours: "mpa-tours",
    toursAuto: "mpa-tours-auto",
    authHintDismissed: "mpa-auth-hint-dismissed",
    chatMeasure: "mpa-chat-measure",
    signInMethod: "mpa-sign-in-method",
    /** The composer's switch "research with subagents" (2026-11-29). */
    subagents: "mpa-subagents",
} as const;

/** sessionStorage: the one-recovery-per-tab marker of staleBundle. */
export const SESSION_KEYS = {
    staleBundleReload: "mpa-stale-bundle-reload",
} as const;

/**
 * The splitter's `autoSaveId` per combination of columns, `<prefix><ids>`.
 * The splitter (reka-ui) stores it under `reka:` in front of that.
 */
export const COLUMNS_SAVE_ID_PREFIX = "mpa-columns:";

/** The column layouts as they stand in localStorage. */
export const COLUMNS_STORAGE_PREFIX = `reka:${COLUMNS_SAVE_ID_PREFIX}`;

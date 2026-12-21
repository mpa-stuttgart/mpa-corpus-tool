/**
 * The specifiers a plugin UI module may import, and the entry that serves each.
 *
 * One list, read by the build (to add the entries and write the import map)
 * and by `js/plugin-sdk` (to mark exactly these external). Two lists would
 * drift, and the drift would show up as a plugin bundling its own Vue —
 * silently, because bundling one is not an error.
 */
export const SHARED = ["vue", "pinia", "vue-i18n", "vue-router"] as const;


import { ref } from "vue";

/**
 * Which pipelines the editor and the runs page are about (2026-10-25).
 *
 * `null` — the group one reads in: its OWN pipelines, none while it inherits
 * the default one. `"default"` — the default pipeline, opened from the global
 * admin's section of the rail whichever group one reads in. It travels in the
 * address (`?scope=default`) so the two tabs, a reload and a pasted link stay
 * on it, and every list the two pages fetch asks the server for it.
 */
export type EditorScope = "default" | null;

export const editorScope = ref<EditorScope>(null);

/** Read the scope off a route's query. */
export function scopeFromQuery(value: unknown): void {
    const next: EditorScope = value === "default" ? "default" : null;
    if (editorScope.value !== next) editorScope.value = next;
}

/** The query that keeps a navigation in the current scope. */
export function scopeQuery(): Record<string, string> {
    return editorScope.value ? { scope: editorScope.value } : {};
}

/** A list URL asked in the current scope. */
export function scoped(url: string): string {
    if (!editorScope.value) return url;
    return `${url}${url.includes("?") ? "&" : "?"}scope=${editorScope.value}`;
}

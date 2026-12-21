import { ref } from "vue";
import { STORAGE_KEYS } from "@/lib/storageKeys";

/**
 * The width of the agent conversation, as the reader dragged it.
 *
 * `null` is the house measure (`chat-measure`, index.css: it follows the
 * column). A number is the reader's own width in px: the empty state, the
 * transcript and the docked composer all wear it, so a chat pulled wide on
 * "Neue Recherche" is just as wide once the answer stands under it. The
 * column still caps it — the measure is `max-width`, the box is `width: 100%`.
 *
 * One value for the browser, not per column combination: it says how wide the
 * reader likes a conversation, not how the columns happen to share the screen.
 * Storage may be missing (private window, blocked site data) — then the drag
 * still works and is simply not remembered.
 */

const STORAGE_KEY = STORAGE_KEYS.chatMeasure;

/** Narrowest a drag leaves the conversation (px): a paragraph, not a sliver. */
export const MIN_CHAT_MEASURE = 360;

function load(): number | null {
    try {
        const raw = localStorage.getItem(STORAGE_KEY);
        const value = raw === null ? NaN : Number(raw);
        return Number.isFinite(value) && value >= MIN_CHAT_MEASURE ? value : null;
    } catch {
        return null;
    }
}

const measure = ref<number | null>(load());

function save(value: number | null) {
    try {
        if (value === null) localStorage.removeItem(STORAGE_KEY);
        else localStorage.setItem(STORAGE_KEY, String(Math.round(value)));
    } catch {
        /* not remembered — the drag itself still works */
    }
}

export function useChatMeasure() {
    return {
        /** The reader's width in px, or null for the house measure. */
        measure,
        /** Set while dragging; `commit` writes it to storage once. */
        set(value: number) {
            measure.value = Math.max(MIN_CHAT_MEASURE, Math.round(value));
        },
        commit() {
            save(measure.value);
        },
        /** Back to the house measure (double-click on a grip). */
        reset() {
            measure.value = null;
            save(null);
        },
    };
}

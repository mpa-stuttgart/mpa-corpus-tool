import { ref, watch } from "vue";
import { useMutationObserver } from "@vueuse/core";

/**
 * The box a plugin's viewer is mounted in, and what makes it tall.
 *
 * The box scrolls without the operating system's bar and the app's thumb is
 * drawn over it (`ScrollThumb`). The thumb has to hear the content grow, a
 * picture that arrives after the first paint, and the box does not say so:
 * it neither resizes nor scrolls. What grows is the viewer's root, which sits
 * inside the loader's scope element (`plugins/loader.ts`); that one is
 * `display: contents` and has no box to observe, so the root is looked up
 * beneath it, again whenever the viewer swaps it (loading, failed, drawn).
 */
export function useViewerScroll() {
    const box = ref<HTMLElement | null>(null);
    const content = ref<HTMLElement | null>(null);

    function find(): void {
        const root = box.value?.firstElementChild?.firstElementChild;
        content.value = root instanceof HTMLElement ? root : null;
    }

    watch(box, find, { flush: "post" });
    useMutationObserver(() => box.value?.firstElementChild as HTMLElement | undefined,
                        find, { childList: true });

    return { box, content };
}

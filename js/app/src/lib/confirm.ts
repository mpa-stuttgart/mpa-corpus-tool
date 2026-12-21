import { shallowRef } from "vue";

/**
 * Asking before a gesture that costs something, in a dialog of the house.
 *
 * Not `window.confirm`: the browser draws that in the chrome's own typeface
 * above the page, titled with the host name, with the OS's buttons — and an
 * "OK" that does not say what it does. Here the button names the act ("Löschen")
 * and a destructive one is drawn as such.
 *
 * One question at a time, answered by `ConfirmHost` (mounted once in `App.vue`).
 * A second question while one is open answers the first with "no": the person
 * moved on, and two stacked dialogs would hide which one a click answers.
 */
export interface ConfirmRequest {
    /** A few words: what is about to happen. */
    title: string;
    /** What it costs, in a sentence or two. */
    message?: string;
    /** The label of the button that does it — the act, not "OK". */
    action: string;
    /** Drawn red: the act takes something away. */
    destructive?: boolean;
}

export interface PendingConfirm extends ConfirmRequest {
    answer: (yes: boolean) => void;
}

export const pendingConfirm = shallowRef<PendingConfirm | null>(null);

export function askConfirm(request: ConfirmRequest): Promise<boolean> {
    pendingConfirm.value?.answer(false);
    return new Promise((resolve) => {
        const pending: PendingConfirm = {
            ...request,
            answer: (yes) => {
                if (pendingConfirm.value === pending) pendingConfirm.value = null;
                resolve(yes);
            },
        };
        pendingConfirm.value = pending;
    });
}

import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";
import { useAuthStore } from "./auth";

/**
 * A surface holds answers, and every answer was given to somebody.
 *
 * Half the backend is signed-in-only, and signing in changes none of the inputs
 * a mounted surface watches: the file id is the same file id, the content URL
 * is the same URL. So the shell re-mounts the routed region when WHO IS ASKING
 * changes, and this counter is what tells it that it has — including the sign
 * OUT, which is a change of asker like any other.
 *
 * What it must NOT count is the startup session check finding a cookie. The
 * research view has no route guard and mounts before that answer arrives, so a
 * bump there would re-mount it on every cold load of a signed-in browser.
 */
describe("how often who-is-asking has changed", () => {
    beforeEach(() => setActivePinia(createPinia()));

    const someone = { id: "u1", username: "carl", isAdmin: false };

    it("starts at nought and stays there while the session check runs", async () => {
        const auth = useAuthStore();
        expect(auth.session).toBe(0);
        // What `checkAuth` does in order: the user first, `ready` last.
        auth.user = someone;
        auth.ready = true;
        await nextTick();
        expect(auth.session).toBe(0);
    });

    it("counts a sign-in after the check has settled", async () => {
        const auth = useAuthStore();
        auth.ready = true;
        await nextTick();
        auth.user = someone;
        await nextTick();
        expect(auth.session).toBe(1);
    });

    it("counts a sign-out too — nobody is an asker as well", async () => {
        const auth = useAuthStore();
        auth.ready = true;
        auth.user = someone;
        await nextTick();
        auth.user = undefined;
        await nextTick();
        expect(auth.session).toBe(2);
    });

    it("does not move when the same user is re-read", async () => {
        const auth = useAuthStore();
        auth.ready = true;
        auth.user = someone;
        await nextTick();
        auth.user = { ...someone, username: "carl" };
        await nextTick();
        expect(auth.session).toBe(1);
    });
});

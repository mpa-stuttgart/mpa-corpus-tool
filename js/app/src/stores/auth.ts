import { defineStore } from "pinia";
import { computed, ref, watch, type Ref } from "vue";
import { useStorage } from "@vueuse/core";
import { STORAGE_KEYS } from "@/lib/storageKeys";
import { i18n } from "@/i18n";

/** A group the signed-in user belongs to, and their role in it. */
export interface AuthGroup {
    id: number;
    name: string;
    role: "member" | "admin";
}

/** A group this account may read in (2026-10-15), and its role there: a
 *  `guest` is in no such group, but one of its projects is shared with them
 *  in person. The global admin may read in every group, as its admin. */
export interface AuthContext {
    id: number;
    name: string;
    role: "member" | "admin" | "guest";
}

/** A way in the sign-in card offers, one tab each (2026-11-07). */
export type SignInMethod = "local" | "directory";

/** The ways in the sign-in card offers (`GET /api/auth/methods`,
 *  2026-11-06): a local account, a directory account and what the card calls
 *  it, registering. */
export interface SignInMethods {
    local: boolean;
    directory: boolean;
    directoryLabel: string;
    registration: boolean;
}

/** The authenticated user, mirrored from `GET /api/auth/me`. */
export interface AuthUser {
    id: string;
    username: string;
    /** Where the account comes from: its password is kept here, or the
     *  directory checks it (2026-11-06). Absent = local. */
    source?: "local" | "directory";
    /** The name the directory gives, else the username. */
    displayName?: string;
    /** The GLOBAL admin: sees and changes everything, groups included. */
    isAdmin: boolean;
    /** The access groups this account is in (2026-10-14). Optional only so
     *  an answer without them reads as "in none" rather than as a crash. */
    groups?: AuthGroup[];
    /** The groups this account may read in, by name (2026-10-15). */
    contexts?: AuthContext[];
    /** The group it reads in: the main page never reads across groups.
     *  null = none it may enter. */
    group?: number | null;
    /** Whether it may use the direct comparison in that group (2026-12-14):
     *  the global admin, the group's admins, its members once the admins
     *  opened it to them. */
    canCompare?: boolean;
}

/** The group this account reads in, with its role there. */
export function currentGroupOf(user: AuthUser | undefined | null): AuthContext | null {
    if (user?.group == null) return null;
    return user.contexts?.find((g) => g.id === user.group) ?? null;
}

/** Whether this account administers the group it reads in — what shows the
 *  rail's group section (the projects page). The global admin administers
 *  every group. */
export function administersCurrentGroup(user: AuthUser | undefined | null): boolean {
    return !!user?.isAdmin || currentGroupOf(user)?.role === "admin";
}

/** Whether this account may compare data states in the group it reads in —
 *  what shows the rail's comparison button and opens `/compare`. */
export function canCompare(user: AuthUser | undefined | null): boolean {
    return !!user?.isAdmin || !!user?.canCompare;
}

/** Whether there is a group to switch to — what shows the switcher. Most
 *  people are in one group, and for them the context is no choice. */
export function canSwitchGroup(user: AuthUser | undefined | null): boolean {
    return (user?.contexts?.length ?? 0) > 1;
}

type Result = { success: true } | { success: false; error: string };

/** Translate an HTTP status (with the backend's machine-code detail) into a
 * localized message. The backend returns proper status codes and a short code
 * as `detail`; the wording lives here, the same split mdeo-cloud uses. */
function messageForStatus(status: number, detail: string): string {
    const t = i18n.global.t;
    switch (status) {
        case 409:
            if (detail === "directory_account") return t("auth.errors.directoryAccount");
            return t("auth.errors.taken");
        case 401:
            return t("auth.errors.invalidCredentials");
        case 403:
            return t("auth.errors.registrationDisabled");
        case 400:
            if (detail === "weak_password") return t("auth.errors.weakPassword");
            if (detail === "bad_username") return t("auth.errors.badUsername");
            if (detail === "wrong_password") return t("auth.errors.wrongPassword");
            return t("auth.errors.generic");
        case 503:
            if (detail === "directory_unavailable") return t("auth.errors.directoryUnavailable");
            return t("auth.errors.unavailable");
        default:
            return t("auth.errors.unavailable");
    }
}

async function readDetail(res: Response): Promise<string> {
    try {
        const data = await res.json();
        return typeof data?.detail === "string" ? data.detail : "";
    } catch {
        return "";
    }
}

async function post(path: string, body: unknown): Promise<Response> {
    return fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify(body),
    });
}

/** The count of changes of who is asking (see `session` below), kept from
 *  the signed-in user once the startup check is `ready`. */
function useSessionCount(user: Ref<AuthUser | undefined>, ready: Ref<boolean>): Ref<number> {
    /** WHO is asking. `null` is signed out, which is an identity like any
     *  other — it is what makes signing OUT count as a change too. */
    const identity = computed<string | null>(() => user.value?.id ?? null);

    /**
     * How often WHO IS ASKING has changed since the application started.
     *
     * Half the backend is signed-in-only: the bytes of a report, an item's
     * picture, the agent, the chat history, the runs.
     * A surface that asked one of those while signed out is holding a refusal,
     * and signing in changes none of the inputs it watches — the same file id,
     * the same content URL, the same route — so nothing re-asks and the reader
     * goes on looking at "Anmeldung erforderlich" over the report they signed
     * in to read.
     *
     * The shell keys the routed region on this number, so a change re-mounts
     * whatever page is open and it asks its own questions again under the new
     * asker. It is a COUNT rather than the identity itself for one reason: the
     * research view has no route guard and mounts before the startup session
     * check has answered, so keying on the identity would re-mount it once on
     * every cold load with a valid cookie. `checkAuth` sets the user before it
     * sets `ready`, so the session it FINDS is the one the first mount already
     * had, and only a later sign-in or sign-out moves this.
     */
    const session = ref(0);
    // `flush: "sync"`, because the guard below asks about the MOMENT of the
    // change and not about the next tick. `checkAuth` sets the user and then,
    // in its `finally`, `ready` — both in one go — so a watcher running after
    // the pair would read the settled `ready` and count the session it had
    // just FOUND as a change of asker. Which would re-mount the research view
    // on every cold load of a signed-in browser.
    watch(identity, () => {
        // Before `ready` there is nothing mounted that could hold a stale
        // answer — the startup check is what establishes the first asker.
        if (ready.value) session.value++;
    }, { flush: "sync" });
    return session;
}

/**
 * Session-based authentication. Since 2026-10-14 the tool needs a session for
 * everything: without one the application shows the sign-in card and nothing
 * of the corpus behind it (`App.vue`, `lib/sessionGate.ts`), and every `/api`
 * route but the auth ones answers 401. The session lives in an HttpOnly cookie
 * the browser sends automatically — hence `credentials: "include"` on every
 * call and no token handling in JS.
 */
export const useAuthStore = defineStore("auth", () => {
    const user = ref<AuthUser | undefined>();
    const authError = ref<string>();
    const isAuthenticating = ref(false);
    /** True once the initial `checkAuth` settled — avoids a sign-in flash. */
    const ready = ref(false);
    /** Whether the sign-in card offers to register (`GET /api/auth/registration`):
     *  only where self-registration is switched on, or on an instance that has
     *  no account yet. Closed until the server says otherwise. */
    const registrationOpen = ref(false);
    /** The ways in the sign-in card offers. Until the server answers: the
     *  local form, nothing else — what every instance had before. */
    const methods = ref<SignInMethods>({
        local: true, directory: false, directoryLabel: "", registration: false,
    });

    // The agent-column hint ("sign in for chat history") is dismissable and the
    // choice persists across reloads.
    const agentHintDismissed = useStorage(STORAGE_KEYS.authHintDismissed, false);

    const isAuthenticated = computed(() => user.value != undefined);

    const session = useSessionCount(user, ready);

    /** Ask the backend whether the session cookie is still valid. Call once on
     * startup. Silent on failure (just means signed out / backend down). */
    async function checkAuth(): Promise<void> {
        try {
            const res = await fetch("/api/auth/me", { credentials: "include" });
            if (res.ok) user.value = await res.json();
        } catch {
            // offline or backend down — treat as signed out
        } finally {
            ready.value = true;
        }
    }

    /** Ask whether the sign-in card may offer to register. Closed on any
     *  failure: a door that cannot be checked is not offered. */
    async function checkRegistration(): Promise<void> {
        try {
            const res = await fetch("/api/auth/registration", { credentials: "include" });
            registrationOpen.value = res.ok ? (await res.json())?.open === true : false;
        } catch {
            registrationOpen.value = false;
        }
    }

    /** Ask which ways in there are (2026-11-06) — and with it whether
     *  registering is open. Unanswered, the card stays the local form. */
    async function checkMethods(): Promise<void> {
        try {
            const res = await fetch("/api/auth/methods", { credentials: "include" });
            if (!res.ok) return;
            const data = await res.json();
            methods.value = {
                local: data?.local !== false,
                directory: data?.directory === true,
                directoryLabel: typeof data?.directoryLabel === "string" ? data.directoryLabel : "",
                registration: data?.registration === true,
            };
            registrationOpen.value = methods.value.registration;
        } catch {
            // Keep what there was.
        }
    }

    /**
     * A request was refused for want of a session while somebody was signed
     * in: the session expired, or was ended elsewhere. Asked once more of
     * `/api/auth/me` rather than believed — one 401 from a route that answers
     * it for its own reasons must not sign anybody out — and when that agrees,
     * the user is cleared and the shell shows the sign-in card again.
     */
    let revalidating: Promise<void> | null = null;
    function sessionRefused(): Promise<void> {
        if (!user.value) return Promise.resolve();
        revalidating ??= (async () => {
            try {
                const res = await fetch("/api/auth/me", { credentials: "include" });
                if (res.status === 401) user.value = undefined;
                else if (res.ok) user.value = await res.json();
            } catch {
                // Offline is not signed out; the next request asks again.
            } finally {
                revalidating = null;
            }
        })();
        return revalidating;
    }

    /** `method` is the tab the person signs in on (2026-11-07); the server
     * then asks only that way in. */
    async function login(
        username: string,
        password: string,
        method?: SignInMethod,
    ): Promise<Result> {
        return submitCredentials("/api/auth/login", username, password, method);
    }

    async function register(username: string, password: string): Promise<Result> {
        return submitCredentials("/api/auth/register", username, password);
    }

    async function submitCredentials(
        path: string,
        username: string,
        password: string,
        method?: SignInMethod,
    ): Promise<Result> {
        authError.value = undefined;
        isAuthenticating.value = true;
        try {
            const res = await post(path, method ? { username, password, method } : { username, password });
            if (!res.ok) {
                const error = messageForStatus(res.status, await readDetail(res));
                authError.value = error;
                return { success: false, error };
            }
            const data = await res.json();
            user.value = data.user;
            return { success: true };
        } catch {
            const error = i18n.global.t("auth.errors.unavailable");
            authError.value = error;
            return { success: false, error };
        } finally {
            isAuthenticating.value = false;
        }
    }

    async function logout(): Promise<void> {
        try {
            await fetch("/api/auth/logout", { method: "POST", credentials: "include" });
        } finally {
            user.value = undefined;
        }
    }

    /**
     * Read in another group from now on (`PUT /api/auth/group`). Everything on
     * the page was read in the old one — the holdings, the history, a project,
     * an open chat — so the page moves with it (`lib/groupSwitch.enterGroup`).
     */
    async function switchGroup(groupId: number): Promise<boolean> {
        try {
            const res = await fetch("/api/auth/group", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                credentials: "include",
                body: JSON.stringify({ group_id: groupId }),
            });
            if (!res.ok) return false;
            user.value = await res.json();
            return true;
        } catch {
            return false;
        }
    }

    /** Counts the moves into another group, like `session` counts askers:
     *  the shell keys the routed region on both, so a move re-mounts the open
     *  page and it asks its questions again in the new group
     *  (`lib/groupSwitch.enterGroup`). */
    const place = ref(0);

    function movedGroup(): void {
        place.value++;
    }

    async function changePassword(
        currentPassword: string,
        newPassword: string,
    ): Promise<Result> {
        try {
            const res = await fetch("/api/auth/password", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                credentials: "include",
                body: JSON.stringify({ currentPassword, newPassword }),
            });
            if (!res.ok) {
                return { success: false, error: messageForStatus(res.status, await readDetail(res)) };
            }
            return { success: true };
        } catch {
            return { success: false, error: i18n.global.t("auth.errors.unavailable") };
        }
    }

    return {
        user,
        authError,
        isAuthenticating,
        ready,
        registrationOpen,
        methods,
        isAuthenticated,
        session,
        agentHintDismissed,
        checkAuth,
        checkRegistration,
        checkMethods,
        sessionRefused,
        login,
        register,
        logout,
        changePassword,
        switchGroup,
        place,
        movedGroup,
    };
});

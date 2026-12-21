import { watch } from "vue";
import { apiPath } from "./apiBase";

/**
 * The tool is behind a sign-in (2026-10-14).
 *
 * Several departments use one installation, and which projects a person sees
 * depends on who they are. Without a session there is therefore nothing to
 * show: the shell draws the sign-in card and mounts nothing of the corpus
 * behind it — no rail, no workbench, no plugin modules, no request other than
 * the auth ones. One page stays open because it carries no corpus data: the
 * house styleguide (`/styleguide`). It says so with `meta.public` on its
 * route.
 */

/** What the shell draws. `wait` until both the session check and the first
 *  navigation have answered, so neither the card nor the corpus flashes up
 *  for somebody who turns out to be the other case. */
export type Gate = "wait" | "public" | "sign-in" | "app";

export function gateFor(state: {
    /** The startup session check has answered. */
    sessionChecked: boolean;
    /** The router has resolved the first address. */
    routed: boolean;
    signedIn: boolean;
    /** The route is one of the pages open without an account. */
    publicRoute: boolean;
}): Gate {
    if (state.signedIn) return "app";
    if (!state.routed || !state.sessionChecked) return "wait";
    return state.publicRoute ? "public" : "sign-in";
}

/** The part of the auth store this module needs — an interface, so the tests
 *  can hand in a plain reactive object. */
export interface SessionSource {
    readonly user: unknown;
    sessionRefused(): Promise<void>;
}

/**
 * Run `start` the first time somebody is signed in — and never before.
 *
 * For what the application fetched at startup regardless of who was asking,
 * the plugin inventory first among it: with every route behind the session,
 * asking before the sign-in only collects a 401 and remembers it.
 */
export function onceSignedIn(auth: SessionSource, start: () => void): void {
    let started = false;
    watch(() => !!auth.user, (signedIn) => {
        if (!signedIn || started) return;
        started = true;
        start();
    }, { immediate: true });
}

/** Whether a 401 from this address means "your session is gone". The auth
 *  routes answer 401 for a wrong password, which is not that. */
export function meansSessionGone(url: string, status: number,
                                 base?: string): boolean {
    if (status !== 401) return false;
    // In the API's own space: under a path the page asks `/<base>/api/...`.
    const path = apiPath(url, base);
    return path.startsWith("/api/") && !path.startsWith("/api/auth/");
}

/**
 * Notice an expired session wherever it shows up.
 *
 * There is no central request helper in this application — every store calls
 * `fetch` itself — so the one place every request passes is `fetch`. The
 * wrapper changes nothing about the request or the answer; it only tells the
 * auth store when an `/api` route refused for want of a session, and the store
 * checks that against `/api/auth/me` before it signs anybody out.
 */
export function watchSessionExpiry(auth: SessionSource,
                                   target: { fetch: typeof fetch } = globalThis): void {
    const original = target.fetch.bind(target);
    target.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const res = await original(input, init);
        const url = typeof input === "string" ? input
            : input instanceof URL ? input.href : input.url;
        if (auth.user && meansSessionGone(url, res.status)) void auth.sessionRefused();
        return res;
    }) as typeof fetch;
}

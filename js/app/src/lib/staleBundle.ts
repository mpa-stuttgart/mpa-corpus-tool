import { defineAsyncComponent, type AsyncComponentLoader } from "vue";
import { SESSION_KEYS } from "./storageKeys";

/**
 * A page that outlived its deployment.
 *
 * Most of this application is loaded on demand — every route below the
 * workbench, and the columns' contents — and a deployment gives each of those
 * chunks a new hashed name. A tab that was open across it therefore asks for a
 * file that no longer exists.
 *
 * Nothing about that reaches the person. `import()` rejects; vue-router aborts
 * the navigation and `defineAsyncComponent` renders nothing; the console gets a
 * line nobody is reading. What is left is a control that does nothing at all —
 * and only SOME controls, the ones whose code was not already in memory, which
 * is why this arrives as "the comparison button stopped working" rather than
 * "my tab is stale".
 *
 * There is exactly one repair: fetch the page again, for real. The fresh
 * `index.html` names the chunks that exist.
 */

/** Marker for the guard below — one recovery per window, per tab. */
const RELOAD_MARK = SESSION_KEYS.staleBundleReload;

/** How long after a recovery a second one is refused. */
const RELOAD_QUIET_MS = 10_000;

/** What the browsers say when a module the page asked for is not there. Chrome,
 *  Firefox and Safari each word it differently, and vite's preload helper adds
 *  a fourth; all four mean the same thing here. */
const MISSING_MODULE = [
    "failed to fetch dynamically imported module",
    "error loading dynamically imported module",
    "importing a module script failed",
    "unable to preload",
];

/** Whether a failure is "the chunk this needs is not on the server (any more)". */
export function isStaleBundleError(error: unknown): boolean {
    const message = (error instanceof Error ? error.message : String(error ?? ""))
        .toLowerCase();
    return MISSING_MODULE.some((phrase) => message.includes(phrase));
}

/**
 * Load `href` again from the server, once.
 *
 * The guard is for the case a reload cannot fix — a chunk that is genuinely
 * missing on the server, not merely renamed. Without it the fresh page fails
 * the same way and asks for another reload, and the tab never comes to rest.
 * One attempt per {@link RELOAD_QUIET_MS} leaves the failure exactly as bad as
 * it already was, and still recovers a tab whose deployment changes later.
 *
 * Returns whether the reload was started.
 */
export function recoverFromStaleBundle(href: string): boolean {
    let last = 0;
    try {
        last = Number(sessionStorage.getItem(RELOAD_MARK) ?? 0);
        if (Date.now() - last < RELOAD_QUIET_MS) {
            console.warn("[stale bundle] chunk still missing after a reload — staying put");
            return false;
        }
        sessionStorage.setItem(RELOAD_MARK, String(Date.now()));
    } catch {
        // Storage blocked (private mode, hardened browser): without a memory the
        // guard cannot hold, and a loop is worse than a dead control.
        return false;
    }
    window.location.assign(href);
    return true;
}

/**
 * {@link defineAsyncComponent} that survives a deployment: a chunk that is gone
 * reloads the page instead of leaving an empty column behind. Any other load
 * error is passed on unchanged, so a genuinely broken component still fails
 * where it fails.
 */
export function defineDeployAwareAsyncComponent(loader: AsyncComponentLoader) {
    return defineAsyncComponent({
        loader,
        onError(error, _retry, fail) {
            // A stale chunk is repaired by the page, not by another attempt at
            // the same address — retrying would only fetch the same 404 again.
            if (isStaleBundleError(error)) recoverFromStaleBundle(window.location.href);
            fail();
        },
    });
}

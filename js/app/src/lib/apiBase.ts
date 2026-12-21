/**
 * Where this page's API lives, when the page is not at the root of its host.
 *
 * The tool can be served under a path (`https://host/mpa-corpus/`) behind a
 * proxy that shares the host with other applications. Vite then builds with
 * `base` set (`MPA_BASE_PATH`), and every asset URL of the bundle carries it —
 * but nothing that names an API route does: the stores, the plugins and the
 * backend itself all spell `/api/...`, an address in the API's own space, and
 * on a shared host that address belongs to whoever owns the root.
 *
 * So `/api/...` stays the one spelling everywhere, and this module places it
 * under the page's base where the browser is about to use it: in `fetch`
 * (installed once, `installApiBase`), in an `EventSource`, in an `import()` of
 * a plugin module, and in the handful of functions whose result ends up in an
 * `<img src>` or an `<a href>`, which no wrapper sees.
 *
 * Idempotent by construction: only a path that starts with `/api/` is
 * prefixed, and a prefixed one no longer does.
 */

/** The page's base without its trailing slash: `""` at the root. */
export function basePrefix(base: string = import.meta.env.BASE_URL ?? "/"): string {
    return base.replace(/\/+$/, "");
}

/** `path` as the browser must request it from this page. Anything that is not
 *  an API path (`blob:`, `data:`, another origin, an asset) is left alone. */
export function apiUrl(path: string, base?: string): string {
    if (!path.startsWith("/api/") && path !== "/api") return path;
    return basePrefix(base) + path;
}

/** The inverse, for whoever must recognise an API route by its path: the
 *  path of `url` in the API's own space (`/api/...`), base removed. */
export function apiPath(url: string, base?: string): string {
    let path: string;
    try {
        path = new URL(url, "http://local").pathname;
    } catch {
        return url;
    }
    const prefix = basePrefix(base);
    return prefix && path.startsWith(`${prefix}/`) ? path.slice(prefix.length) : path;
}

/**
 * Place every `fetch` to `/api/...` under the page's base.
 *
 * There is no central request helper — every store and every plugin calls
 * `fetch` itself — so `fetch` is the one place all of them pass. Strings and
 * `URL`s are rewritten when they name an API path on this origin; a `Request`
 * is rebuilt with the new address and everything else it carries. At the root
 * nothing is installed, so a root deployment runs exactly the `fetch` it
 * always ran.
 */
export function installApiBase(target: { fetch: typeof fetch } = globalThis,
                               base?: string): void {
    const prefix = basePrefix(base);
    if (!prefix) return;
    const original = target.fetch.bind(target);
    const sameOrigin = (u: URL) =>
        typeof location === "undefined" || u.origin === location.origin;
    target.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
        if (typeof input === "string") {
            return original(apiUrl(input, base), init);
        }
        if (input instanceof URL) {
            if (sameOrigin(input) && input.pathname.startsWith("/api/")) {
                const moved = new URL(input.href);
                moved.pathname = prefix + input.pathname;
                return original(moved, init);
            }
            return original(input, init);
        }
        const url = new URL(input.url);
        if (sameOrigin(url) && url.pathname.startsWith("/api/")) {
            url.pathname = prefix + url.pathname;
            return original(new Request(url.href, input), init);
        }
        return original(input, init);
    }) as typeof fetch;
}

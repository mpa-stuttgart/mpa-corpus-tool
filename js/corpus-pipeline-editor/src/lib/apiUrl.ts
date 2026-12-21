/**
 * An API path (`/api/...`) as this page must request it.
 *
 * The application may be served under a path (`MPA_BASE_PATH`, Vite's `base`);
 * the host places every `fetch` there itself (`js/app/src/lib/apiBase.ts`),
 * but an address this package writes into an `<img src>` or `<a href>` passes
 * no wrapper. The package is bundled by the application's build, so
 * `BASE_URL` is the application's base; at the root this is the identity.
 */
export function apiUrl(path: string): string {
    if (!path.startsWith("/api/")) return path;
    return (import.meta.env.BASE_URL ?? "/").replace(/\/+$/, "") + path;
}

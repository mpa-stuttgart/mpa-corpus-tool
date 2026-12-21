/**
 * Where the direct comparison lives when it is not on this instance.
 *
 * Since 2026-10-07 the three-method comparison runs on an instance of its own
 * (port 8044), and the comparison entry of the report tool sends there. That
 * started as a hand patch into the built bundle of the live gateway, which the
 * next build from main would have dropped without a word. As a build option it
 * stays: `VITE_COMPARISON_ELSEWHERE`, a build argument of
 * deploy/Dockerfile.gateway, set by the deploy that wants it
 * (scripts/release-images.sh). Empty means the comparison is here.
 *
 * `{host}` stands for the host the page was loaded from, so one image serves
 * every address it is reached under, as the patch did with
 * `window.location.hostname`.
 */
export function comparisonElsewhere(
    spec: string = import.meta.env.VITE_COMPARISON_ELSEWHERE ?? "",
    host: string = window.location.hostname,
): string | null {
    const value = (spec ?? "").trim();
    if (!value) return null;
    try {
        return new URL(value.replace(/\{host\}/g, host)).href;
    } catch {
        // A broken build argument must not cost the route: the comparison
        // then opens here, and the console says why.
        console.warn(`VITE_COMPARISON_ELSEWHERE is not a URL: ${value}`);
        return null;
    }
}

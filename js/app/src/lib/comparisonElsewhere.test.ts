import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { comparisonElsewhere } from "./comparisonElsewhere";

const root = fileURLToPath(new URL("../../../../", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(root, ...parts), "utf8");

/** The text of one route, from its `path:` to the next one. */
function routeBlock(router: string, path: string): string {
    const at = router.indexOf(`path: "${path}",`);
    expect(at).toBeGreaterThan(-1);
    const next = router.indexOf("path:", at + 6);
    return router.slice(at, next === -1 ? undefined : next);
}

/**
 * The direct comparison can live on another instance (2026-10-07: the
 * three-method comparison on port 8044). It began as a hand patch in the live
 * bundle, which a build from main would have dropped without a word; as a
 * build option it stays. These pin the four places that make it one: the
 * helper, the route, the build argument, and the deploy that sets it.
 */
describe("the comparison can live elsewhere", () => {
    it("is here unless a deploy says otherwise", () => {
        expect(comparisonElsewhere("", "192.0.2.10")).toBeNull();
        expect(comparisonElsewhere("   ", "192.0.2.10")).toBeNull();
    });

    it("goes to the host the page was loaded from", () => {
        expect(comparisonElsewhere("http://{host}:8044/compare/trio", "192.0.2.10"))
            .toBe("http://192.0.2.10:8044/compare/trio");
        expect(comparisonElsewhere("http://{host}:8044/compare/trio", "localhost"))
            .toBe("http://localhost:8044/compare/trio");
    });

    it("keeps the comparison here when the setting is broken", () => {
        expect(comparisonElsewhere("not a url", "192.0.2.10")).toBeNull();
    });

    it("sends the comparison entry away before its own permission check", () => {
        const entry = routeBlock(read("js", "app", "src", "router", "index.ts"), "/compare");
        const asks = entry.indexOf("comparisonElsewhere()");
        expect(asks).toBeGreaterThan(-1);
        // The check is the router's named gate (`comparerOnly`, 2026-12-14).
        expect(asks).toBeLessThan(entry.indexOf("return comparerOnly();"));
        expect(entry).toContain("window.location.assign(elsewhere)");
    });

    it("keeps a stored comparison on this instance", () => {
        const stored = routeBlock(read("js", "app", "src", "router", "index.ts"), "/compare/:id");
        expect(stored).not.toContain("comparisonElsewhere");
    });

    it("hands the setting from the gateway build to Vite", () => {
        const docker = read("deploy", "Dockerfile.gateway");
        const arg = docker.indexOf("ARG VITE_COMPARISON_ELSEWHERE");
        expect(arg).toBeGreaterThan(-1);
        expect(arg).toBeLessThan(docker.indexOf("RUN npm run build"));
    });

    it("is set by the image build", () => {
        const script = read("scripts", "release-images.sh");
        expect(script).toContain("VITE_COMPARISON_ELSEWHERE=${VITE_COMPARISON_ELSEWHERE:-}");
    });
});

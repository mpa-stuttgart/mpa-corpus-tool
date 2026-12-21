import { defineConfig } from "vitest/config";

// The editor's own unit tests: the pure modules it brings — the auto-layout,
// the edge routing, the run ledger's derivations and its two catalogues. No
// DOM, no mounted components; what needs a browser belongs in the host's e2e
// walk, not here.
export default defineConfig({
    test: {
        environment: "node",
        include: ["src/**/*.test.ts"],
    },
});

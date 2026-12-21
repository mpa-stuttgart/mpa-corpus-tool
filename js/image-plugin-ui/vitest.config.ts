import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";

// The module's own unit tests: the pure pieces (which page an item is, which
// address its picture has), the contribution `register()` hands back, and the
// state of the artefact this package ships. No DOM and no mounted components —
// what needs a browser belongs in the host's walk, not here. The vue plugin is
// here so the SFC compiles when `register.ts` pulls it in; nothing mounts it.
export default defineConfig({
    plugins: [vue()],
    test: {
        environment: "node",
        include: ["src/**/*.test.ts"],
    },
});

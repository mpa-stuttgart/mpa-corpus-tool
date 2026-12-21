/**
 * Building a plugin's browser module.
 *
 * Two settings carry the whole arrangement, and both are contract rather than
 * taste:
 *
 *   * `external` is the host's shared list, imported from `@mpa/plugin-sdk`
 *     rather than typed out. These specifiers are resolved by the PAGE, through
 *     the import map the host declares, so the module gets the application's
 *     own Vue. Bundling one instead is not a size problem: `inject` returns
 *     nothing, effects belong to the wrong scheduler, pinia looks uninstalled,
 *     and nothing says so.
 *   * `outDir` is inside the PYTHON package. The artefact is what ships — a
 *     plugin is installed as a wheel, on a machine with no Node on it — so the
 *     build writes into `mpa_plaintext_plugin/ui/`. That directory is NOT in the
 *     repository (a bundle in a diff is unreviewable); `scripts/stamp.ts` is
 *     what stops a local copy going stale unnoticed.
 *
 * Tailwind runs here, over this package's own sources, and emits this
 * package's own stylesheet: a runtime-loaded module cannot join the host's
 * scan, which happened at the host's build time when these files did not
 * exist. Its colours still come from the host (`src/styles.css`).
 */
import { fileURLToPath } from "node:url";
import tailwind from "@tailwindcss/vite";
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
import { scopedStyles } from "@mpa/plugin-sdk/build";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";
import { MODULE_FILE, OUT_DIR, STYLES_FILE, stampBuild } from "./scripts/stamp.ts";

export default defineConfig({
    plugins: [vue(), tailwind(), scopedStyles(), stampBuild()],
    resolve: {
        alias: [{
            // The Markdown parser decodes `&auml;` and its kind through this
            // package, whose browser build does it by writing the reference
            // into a DOM element's `innerHTML` — at import time, too. The
            // plain build looks it up in a table: no DOM, nothing of the file
            // near an HTML parser, and a module that loads without a page
            // (`verify:plugin-runtime`).
            find: /^decode-named-character-reference$/,
            replacement: fileURLToPath(import.meta.resolve("decode-named-character-reference")),
        }],
    },
    build: {
        outDir: OUT_DIR,
        // Explicit because the directory is outside this package: vite refuses
        // to clear one it does not own without being told in as many words.
        emptyOutDir: true,
        target: "es2022",
        // Not minified on purpose. This file is committed and reviewed like any
        // other, it is read by whoever writes the next plugin, and the few
        // kilobytes are not worth an unreadable diff.
        minify: false,
        lib: {
            entry: fileURLToPath(new URL("src/register.ts", import.meta.url)),
            formats: ["es"],
            fileName: () => MODULE_FILE,
            cssFileName: STYLES_FILE.replace(/\.css$/, ""),
        },
        rollupOptions: { external: [...SHARED_EXTERNALS] },
    },
});

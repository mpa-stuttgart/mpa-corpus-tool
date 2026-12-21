/**
 * Building a plugin's browser module.
 *
 * Three settings carry the whole arrangement, and all three are contract
 * rather than taste:
 *
 *   * `external` is the host's shared list, imported from `@mpa/plugin-sdk`
 *     rather than typed out. These specifiers are resolved by the PAGE, through
 *     the import map the host declares, so the module gets the application's
 *     own Vue. Bundling one instead is not a size problem: `inject` returns
 *     nothing, effects belong to the wrong scheduler, pinia looks uninstalled,
 *     and nothing says so.
 *   * `outDir` is inside the PYTHON package. The artefact is what ships — a
 *     plugin is installed as a wheel, on a machine with no Node on it — so the
 *     build writes into `mpa_pdf_plugin/ui/`. `scripts/stamp.ts` is what stops
 *     it going stale unnoticed.
 *   * `base: "./"` with `assetsDir: "ui"` puts everything that is NOT the
 *     module into `ui/` beside it and makes the bundle address those files
 *     relative to `import.meta.url`. That is what makes them resolve at
 *     runtime: the host serves the module at `/api/plugins/{id}/ui.js` and this
 *     directory at `/api/plugins/{id}/ui/…`, so a relative address lands
 *     correctly without the bundle knowing the plugin id, the base path, or
 *     that there is a host at all.
 *
 * Tailwind runs here, over this package's own sources, and emits this
 * package's own stylesheet: a runtime-loaded module cannot join the host's
 * scan, which happened at the host's build time when these files did not
 * exist. Its colours still come from the host (`src/styles.css`).
 */
import { createRequire } from "node:module";
import { createReadStream, readFileSync, readdirSync } from "node:fs";
import { dirname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import tailwind from "@tailwindcss/vite";
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
import { scopedStyles } from "@mpa/plugin-sdk/build";
import vue from "@vitejs/plugin-vue";
import { defineConfig, type Plugin } from "vite";
import { MODULE_FILE, OUT_DIR, STYLES_FILE, WORKER_FILE, stampBuild } from "./scripts/stamp.ts";

/**
 * The two things pdf.js needs as FILES, emitted into the asset directory
 * straight from the installed `pdfjs-dist`.
 *
 * **The worker.** pdf.js rasterises off the main thread, and a worker is a URL
 * by construction — it cannot be bundled into the module that starts it. It is
 * emitted here rather than imported with `?url` because a vite LIBRARY build
 * inlines `?url` assets as data URIs: the worker then travels as 1.3 MB of
 * base64 inside the module, and browsers refuse to start a worker from a
 * `data:` URL anyway, so pdf.js silently falls back to decoding on the main
 * thread. The symptom is a reader that freezes the page on a large scan.
 *
 * **The WASM image decoders** (JBIG2, JPEG 2000, ICC/QCMS). pdf.js fetches
 * `${wasmUrl}<name>.wasm` at the moment it meets an image it cannot decode in
 * JavaScript, so these can be neither bundled nor imported — they are looked up
 * by name, at runtime, from a directory. Without them the old scans fail with
 * "JBig2 failed to initialize", which is exactly the part of this corpus that
 * most needs a reader.
 *
 * Kept local, never a CDN: the corpus is confidential and the deployment is
 * offline. This used to be the application's plugin (`js/app/vite.config.ts`)
 * and moved here with the reader — a decoder belongs to whoever decodes.
 */
function pdfjsFiles(): Plugin {
    const require = createRequire(import.meta.url);
    const distDir = dirname(require.resolve("pdfjs-dist/package.json"));
    const wasmDir = join(distDir, "wasm");
    const workerFile = join(distDir, "build", "pdf.worker.min.mjs");
    const route = "/ui/pdfjs-wasm/";
    return {
        name: "pdfjs-files",
        // The dev server is only reached by this package's own tests and by
        // nothing else — a plugin module has no dev server of its own, it lives
        // in the host's page — but a middleware costs one function and keeps
        // `vite dev` from being a differently-behaving build.
        configureServer(server) {
            server.middlewares.use((req, res, next) => {
                const url = req.url?.split("?")[0];
                if (!url?.startsWith(route)) return next();
                const file = normalize(join(wasmDir, url.slice(route.length)));
                if (!file.startsWith(wasmDir)) {
                    res.statusCode = 403;
                    return res.end();
                }
                if (file.endsWith(".wasm")) res.setHeader("Content-Type", "application/wasm");
                else if (file.endsWith(".js")) res.setHeader("Content-Type", "text/javascript");
                createReadStream(file)
                    .on("error", () => {
                        res.statusCode = 404;
                        res.end();
                    })
                    .pipe(res);
            });
        },
        generateBundle() {
            this.emitFile({
                type: "asset",
                // Unhashed and exact: `src/pdfjs.ts` names it, and a hash would
                // make the two ends disagree on every rebuild.
                fileName: `ui/${WORKER_FILE}`,
                source: readFileSync(workerFile),
            });
            for (const name of readdirSync(wasmDir)) {
                if (!name.endsWith(".wasm") && !name.endsWith(".js")) continue;
                // Skip the JS-scripting sandbox — we do not enable PDF scripting.
                if (name.startsWith("quickjs")) continue;
                this.emitFile({
                    type: "asset",
                    // Unhashed and exact: pdf.js composes the name itself.
                    fileName: `ui/pdfjs-wasm/${name}`,
                    source: readFileSync(join(wasmDir, name)),
                });
            }
        },
    };
}

export default defineConfig({
    // Relative, so every emitted asset address is resolved against
    // `import.meta.url` rather than against a path this build cannot know.
    base: "./",
    plugins: [vue(), tailwind(), pdfjsFiles(), scopedStyles(), stampBuild()],
    build: {
        outDir: OUT_DIR,
        // Explicit because the directory is outside this package: vite refuses
        // to clear one it does not own without being told in as many words.
        emptyOutDir: true,
        target: "es2022",
        // Everything that is not the module or its stylesheet, in one place
        // the plugin can hand to `ui(assets=…)`.
        assetsDir: "ui",
        // Nothing inlined as a data URI. A library build would otherwise turn
        // a font or an icon into base64 inside the module, which is the same
        // mistake the worker taught us: an asset that must be a file has to be
        // a file. (The worker and the decoders are emitted by `pdfjsFiles`
        // precisely because even this setting does not stop lib mode inlining
        // a `?url` import.)
        assetsInlineLimit: 0,
        // Not minified on purpose. This file is read by whoever writes the next
        // plugin, and an unreadable diff is worth more than the kilobytes —
        // except that pdf.js itself arrives minified either way, which is why
        // the module is no longer small and no longer meant to be read whole.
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

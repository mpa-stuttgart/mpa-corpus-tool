/**
 * Building a plugin's browser module — the PDF reader's arrangement, with one
 * more thing the host has to be able to serve.
 *
 *   * `external` is the host's shared list from `@mpa/plugin-sdk`: the page
 *     resolves those specifiers through its import map, so the module gets
 *     the application's own Vue.
 *   * `outDir` is inside the PYTHON package (`mpa_office_plugin/ui/`); the
 *     artefact is what ships, and `scripts/stamp.ts` keeps it honest.
 *   * `base: "./"` with `assetsDir: "ui"` puts everything that is not the
 *     module into `ui/` beside it, addressed relative to `import.meta.url`.
 *     The host serves the module at `/api/plugins/{id}/ui.js` and that
 *     directory at `/api/plugins/{id}/ui/…`, so a relative address resolves
 *     without the bundle knowing the plugin id or that there is a host.
 *
 * The one more thing is CHUNKS. `@silurus/ooxml` is three engines, each a
 * WebAssembly parser and a renderer, and the reader imports the one it needs
 * when a file of that kind is opened (`src/engines.ts`). A library build puts
 * those chunks next to the module by default — at `/api/plugins/{id}/x.js`,
 * which the host does not serve. They go under `ui/` like every other asset,
 * so the module's `./ui/docx-….js` lands on the asset route.
 *
 * And the FILES the engines fetch at runtime — see `ooxmlFiles` below.
 */
import { createRequire } from "node:module";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import tailwind from "@tailwindcss/vite";
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
import { scopedStyles } from "@mpa/plugin-sdk/build";
import vue from "@vitejs/plugin-vue";
import { defineConfig, type Plugin } from "vite";
import { ASSET_DIR, MODULE_FILE, OUT_DIR, STYLES_FILE, stampBuild } from "./scripts/stamp.ts";

/** Where the engines' runtime files go, relative to the chunks that use them
 *  (which are in {@link ASSET_DIR} themselves). */
const ENGINE_FILES = "ooxml";

/**
 * The three WebAssembly parsers and the workers, as FILES.
 *
 * The library addresses each as `new URL("docx_parser_bg.wasm",
 * import.meta.url)`, which is the portable form — and the one a vite LIBRARY
 * build turns into a `data:` URI whatever `assetsInlineLimit` says: a 2 MB
 * parser became 2.6 MB of base64 inside the chunk that fetches it, and each
 * render worker a megabyte and a half inside its host. The PDF reader learned
 * the same about its worker (`pdfjs.ts`).
 *
 * So the address is rewritten before vite sees it, to a name under
 * `ui/ooxml/` that does not exist at build time — vite leaves such a URL alone
 * for the browser to resolve — and the files are emitted there, straight out
 * of the installed package. Kept local, never a CDN: the holdings are
 * confidential and the deployment is offline.
 *
 * The legacy add-on (`@silurus/ooxml-legacy-office`, 2026-10-24) is read the
 * same way: each of its 97–2003 readers (`.doc`, `.ppt` and `.xls` since
 * 2026-10-28) is a WebAssembly parser and a module the library's source
 * worker imports, both addressed off `import.meta.url`.
 */
function ooxmlFiles(): Plugin {
    const require = createRequire(import.meta.url);
    const dist = dirname(require.resolve("@silurus/ooxml/docx"));
    const assets = join(dist, "assets");
    const legacy = dirname(require.resolve("@silurus/ooxml-legacy-office/doc"));
    const reference = /new URL\("(?:\.\/)?(?:assets\/)?([\w.-]+\.(?:wasm|m?js))", import\.meta\.url\)/g;
    return {
        name: "ooxml-files",
        enforce: "pre",
        transform(code, id) {
            if (!(id.startsWith(dist) || id.startsWith(legacy))
                || !code.includes("import.meta.url")) return null;
            const rewritten = code.replace(
                reference,
                (_, name) => `new URL(/* @vite-ignore */ "./${ENGINE_FILES}/${name}", import.meta.url)`);
            return rewritten === code ? null : { code: rewritten, map: null };
        },
        generateBundle() {
            const files = [
                // `pptx-font-demand.mjs` (0.90): the slide engine's font
                // lookup, fetched beside its worker like the parsers.
                ...readdirSync(dist).filter((n) => n.endsWith(".wasm") || n.endsWith("-source-worker.mjs")
                        || n.endsWith("-font-demand.mjs"))
                    .map((n) => join(dist, n)),
                ...readdirSync(assets).filter((n) => /^render-worker-.*\.js$/.test(n))
                    .map((n) => join(assets, n)),
                ...["doc", "ppt", "xls"].flatMap((f) => [
                    `legacy_${f}_direct_bg.wasm`, `legacy-${f}-source-module.mjs`,
                ]).map((n) => join(legacy, n)),
            ];
            for (const file of files) {
                this.emitFile({
                    type: "asset",
                    // Unhashed and exact: the rewritten address names it.
                    fileName: `${ASSET_DIR}/${ENGINE_FILES}/${file.split("/").pop()}`,
                    source: readFileSync(file),
                });
            }
        },
    };
}

export default defineConfig({
    base: "./",
    plugins: [vue(), tailwind(), ooxmlFiles(), scopedStyles(), stampBuild()],
    build: {
        outDir: OUT_DIR,
        // Explicit because the directory is outside this package: vite refuses
        // to clear one it does not own without being told in as many words.
        emptyOutDir: true,
        target: "es2022",
        assetsDir: ASSET_DIR,
        assetsInlineLimit: 0,
        // Not minified, like the other plugin surfaces: the module is read by
        // whoever writes the next plugin. The engines arrive minified anyway.
        minify: false,
        lib: {
            entry: fileURLToPath(new URL("src/register.ts", import.meta.url)),
            formats: ["es"],
            fileName: () => MODULE_FILE,
            cssFileName: STYLES_FILE.replace(/\.css$/, ""),
        },
        rollupOptions: {
            external: [...SHARED_EXTERNALS],
            output: { chunkFileNames: `${ASSET_DIR}/[name]-[hash].js` },
        },
    },
});

import { fileURLToPath, URL } from "node:url";
import { loadEnv, type Plugin } from "vite";
// `vitest/config` re-exports Vite's defineConfig with the `test` block typed —
// the config stays one file for dev server, build and unit tests.
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
import tailwindcss from "@tailwindcss/vite";
// The list lives with the modules it names, and the config reads it rather
// than repeating it — a second copy would drift, and the drift shows up as a
// plugin bundling its own Vue, which is not an error anywhere.
import { SHARED } from "./src/plugins/runtime/importmap.js";


/**
 * The shared runtime for plugin UI modules, and the import map that points at
 * it (stage 5).
 *
 * A plugin's UI module is fetched at runtime from `/api/plugins/{id}/ui.js`,
 * so nothing in our build ever sees it and its bare imports are resolved by
 * the browser. This adds one build entry per shared library
 * (`src/plugins/runtime/*.ts`) and writes an import map into the page mapping
 * `"vue"`, `"pinia"`, … at those entries, so the plugin gets the host's
 * instances rather than its own. See `src/plugins/runtime/README.md` for why
 * a second Vue is a correctness bug and not a size problem.
 *
 * The URLs are the HASHED build names, resolved after bundling. A fixed
 * filename would be simpler and would eventually serve a plugin a stale
 * runtime out of a cache while the application ran a new one — which is two
 * Vues again, arriving as a deployment-only bug.
 *
 * In dev there is no bundle: vite serves the source module and rewrites its
 * imports, and every consumer of `vue` ends up at the same pre-bundled dep, so
 * pointing the import map at the source path gives the same one instance.
 */
function sharedRuntime(): Plugin {
    const entryName = (lib: string) => `mpa-runtime-${lib}`;
    let dev = false;
    // The resolved `base` ("/" or "/mpa-corpus/"). An import map is not an
    // asset reference Vite rewrites: written as `/${file}` it names the root
    // of the host, which under a path is somebody else's — and the plugin that
    // loads first then gets 404s, or a second Vue, or "does not provide an
    // export named …". So every URL in the map carries the base explicitly.
    let base = "/";

    const tag = (map: Record<string, string>) => ({
        tag: "script",
        attrs: { type: "importmap" },
        children: JSON.stringify({ imports: map }, null, 2),
        injectTo: "head-prepend" as const,
    });

    /**
     * The guarantee, checked where it can be checked: each runtime entry must
     * reach its library through a chunk the APPLICATION also loads. If the
     * bundler ever gave an entry its own copy of Vue — a change of chunking
     * strategy, a `manualChunks` added later — the entry's imports would stop
     * overlapping the application's graph, and the page would quietly hold two
     * Vues. Nothing at runtime reports that; every symptom looks like a bug in
     * whichever plugin noticed first.
     */
    const assertShared = (bundle: Record<string, unknown>) => {
        const importsOf = (file: string) =>
            ((bundle[file] as { imports?: string[] })?.imports ?? []);
        const reachable = new Set<string>();
        const walk = (file: string) => {
            for (const next of importsOf(file)) {
                if (reachable.has(next)) continue;
                reachable.add(next);
                walk(next);
            }
        };
        const appEntry = Object.keys(bundle).find(
            (f) => (bundle[f] as { isEntry?: boolean; name?: string }).isEntry
                && !(bundle[f] as { name?: string }).name?.startsWith("mpa-runtime-"),
        );
        if (appEntry) walk(appEntry);
        for (const [file, chunk] of Object.entries(bundle)) {
            const c = chunk as { name?: string; isEntry?: boolean };
            if (!c.isEntry || !c.name?.startsWith("mpa-runtime-")) continue;
            const shared = importsOf(file).filter((i) => reachable.has(i));
            if (!shared.length) {
                throw new Error(
                    `mpa-shared-runtime: ${c.name} does not share a chunk with` +
                    " the application — the page would hold two copies of it",
                );
            }
        }
    };

    return {
        name: "mpa-shared-runtime",
        config(_config, { command }) {
            dev = command === "serve";
            if (dev) return;
            const input: Record<string, string> = { index: "index.html" };
            for (const lib of SHARED) {
                input[entryName(lib)] = `src/plugins/runtime/${lib}.ts`;
            }
            // `preserveEntrySignatures` is what keeps the re-exports alive.
            // Without it the bundler sees four entries whose exports nothing in
            // THIS build consumes, shakes them out, and emits four files that
            // import the vendor chunk for its side effects and export nothing —
            // an import map pointing at empty modules, and every plugin failing
            // on "does not provide an export named …".
            return {
                build: {
                    rollupOptions: { input, preserveEntrySignatures: "strict" },
                },
            };
        },
        configResolved(config) {
            base = config.base;
        },
        transformIndexHtml: {
            // After the bundle exists, so the hashed file names are known.
            order: "post" as const,
            handler(_html: string, ctx: { bundle?: Record<string, unknown> }) {
                if (dev) {
                    return [tag(Object.fromEntries(SHARED.map(
                        (lib: string) => [lib, `${base}src/plugins/runtime/${lib}.ts`])))];
                }
                const map: Record<string, string> = {};
                for (const [file, chunk] of Object.entries(ctx.bundle ?? {})) {
                    const c = chunk as {
                        name?: string; isEntry?: boolean; exports?: string[];
                    };
                    if (!c.isEntry || !c.name?.startsWith("mpa-runtime-")) continue;
                    const lib = c.name.slice("mpa-runtime-".length);
                    if (!c.exports?.length) {
                        // The failure this build has actually had: nothing in
                        // THIS build consumes the re-exports, the bundler shakes
                        // them out, and the entry becomes a bare side-effect
                        // import. The import map then points at an empty module
                        // and every plugin fails on "does not provide an export
                        // named …" — at runtime, in somebody else's plugin.
                        throw new Error(
                            `mpa-shared-runtime: the ${lib} entry exports nothing` +
                            " — preserveEntrySignatures is not in force",
                        );
                    }
                    map[lib] = `${base}${file}`;
                }
                assertShared(ctx.bundle ?? {});
                const missing = SHARED.filter((lib: string) => !(lib in map));
                if (missing.length) {
                    // Loud, at build time: an import map missing an entry means
                    // every plugin that imports it loads its own copy, and the
                    // symptom is an injection that is mysteriously undefined.
                    throw new Error(
                        `mpa-shared-runtime: no build entry for ${missing.join(", ")}`,
                    );
                }
                return [tag(map)];
            },
        },
    };
}

/** `MPA_BASE_PATH` as Vite wants `base`: one leading and one trailing slash,
 *  "/" when unset. `mpa-corpus`, `/mpa-corpus` and `/mpa-corpus/` agree. */
export function basePath(raw: string | undefined): string {
    const trimmed = (raw ?? "").trim().replace(/^\/+|\/+$/g, "");
    return trimmed ? `/${trimmed}/` : "/";
}

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
    const env = loadEnv(mode, process.cwd(), "");
    // Backend origin for the dev /api proxy. Defaults to the locally running
    // backend (uv run dev). Override via MPA_API_TARGET to point at a
    // different origin, e.g. the deployment: MPA_API_TARGET=https://recherche.example.org
    //
    // The shell wins over the .env file, and that is the whole point: a script
    // that starts this server as a child process — the audit runner, on its own
    // pair of ports — can only reach it through the environment. `loadEnv` reads
    // FILES, so without this line such a run proxies every /api call to the
    // default port, gets 502 for each, and audits a signed-out, dataless app
    // while reporting every page as clean.
    const apiTarget =
        process.env.MPA_API_TARGET || env.MPA_API_TARGET || "http://127.0.0.1:8040";
    // Where the page is served: "/" at the root of its host, "/mpa-corpus/"
    // behind a proxy that shares the host by path. Read like MPA_API_TARGET,
    // shell first, so the image build can pass it as a build argument. It is
    // a build-time fact — the bundle's asset URLs carry it — and the page
    // places every `/api/...` under it at runtime (src/lib/apiBase.ts). The
    // proxy in front is expected to strip it: the gateway serves at its root.
    const base = basePath(process.env.MPA_BASE_PATH || env.MPA_BASE_PATH);
    // The dev server is served under the base too, and so are its API calls;
    // the backend is not, so the proxy takes the base off again.
    const apiPrefix = base === "/" ? "/api" : `${base}api`;

    return {
        base,
        plugins: [vue(), tailwindcss(), sharedRuntime()],
        resolve: {
            alias: {
                "@": fileURLToPath(new URL("./src", import.meta.url)),
            },
        },
        server: {
            proxy: {
                [apiPrefix]: {
                    target: apiTarget,
                    rewrite: (path: string) =>
                        base === "/" ? path : path.slice(base.length - 1),
                    changeOrigin: true,
                    secure: false,
                    ws: true,
                },
            },
        },
        // Unit tests (vitest run). Only pure modules are tested here — the query
        // language of `src/lib/query/` is the contract the UI and the backend
        // both key off, so it carries the acceptance suite of docs/develop/query-language.md §12.
        test: {
            environment: "node",
            include: ["src/**/*.test.ts"],
        },
    };
});

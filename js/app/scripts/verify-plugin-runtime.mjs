/**
 * Does a plugin module, resolved the way the browser resolves it, get the
 * application's own Vue?
 *
 * Everything else about the shared runtime is checked where it can be: the
 * build refuses an entry that exports nothing or that does not share a chunk
 * with the application, and a unit test holds the host's list, the modules on
 * disk and the SDK's list together. None of that EXECUTES the arrangement.
 * This does: it reads the import map out of the built page, rewrites a real
 * plugin module's bare imports exactly as the map says, imports it, and
 * compares the functions it received with the ones in the single chunk that
 * implements Vue.
 *
 * Identity is the whole test. Two Vues in a page is not a size problem — it is
 * `inject` returning undefined, effects belonging to the wrong scheduler, and
 * pinia looking uninstalled — and none of those says anything at runtime.
 *
 *     npm run build --workspace app
 *     node app/scripts/verify-plugin-runtime.mjs \
 *         ../python/plugin-sdk/examples/wordcount/ui.js
 *
 * Not part of `npm test`: it needs a build, and the unit suite deliberately
 * runs without one.
 */
import { readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const pluginModule = resolve(process.argv[2]
    ?? join(root, "..", "..", "python", "plugin-sdk", "examples", "wordcount", "ui.js"));

const fail = (message) => {
    console.error(`FAIL  ${message}`);
    process.exit(1);
};

let html;
try {
    html = readFileSync(join(dist, "index.html"), "utf8");
} catch {
    fail(`no build in ${dist} — run: npm run build --workspace app`);
}

const found = /<script type="importmap">([\s\S]*?)<\/script>/.exec(html);
if (!found) fail("the built page declares no import map");
const imports = JSON.parse(found[1]).imports;
console.log("import map:", imports);

const assets = join(dist, "assets");
// Hoisted to the workspace root by npm, so ask the resolver rather than
// guessing at a directory layout.
const version = JSON.parse(readFileSync(
    fileURLToPath(import.meta.resolve("vue/package.json")), "utf8")).version;

/** Every chunk a file imports, transitively. The emitted chunks name each other
 *  by relative path, so this is the module graph as the browser walks it. */
function graph(file, seen = new Set()) {
    const source = readFileSync(file, "utf8");
    for (const match of source.matchAll(/from\s*"\.\/([^"]+)"|import\s*"\.\/([^"]+)"/g)) {
        const next = join(assets, match[1] ?? match[2]);
        if (seen.has(next)) continue;
        seen.add(next);
        graph(next, seen);
    }
    return seen;
}

const fromRuntime = graph(join(dist, imports.vue.replace(/^\//, "")));
const appEntryFile = join(dist, /src="\/(assets\/index-[^"]+\.js)"/.exec(html)[1]);
const fromApp = graph(appEntryFile);

/** The one chunk that IMPLEMENTS Vue, not the entry that re-exports it: the
 *  chunk in the runtime entry's own graph carrying Vue's version literal. Two
 *  matches would BE the failure this whole arrangement exists to prevent. */
const implementations = [...fromRuntime].filter(
    (file) => readFileSync(file, "utf8").includes(version));
if (implementations.length !== 1) {
    fail(`expected exactly one chunk implementing Vue ${version}, found`
        + ` ${implementations.length}`);
}
const core = implementations[0];
console.log("vue implementation:", core.slice(assets.length + 1));

// Structural half: the application loads that very chunk. Without this, the
// identity check below would pass against a Vue only the plugin ever sees.
if (!fromApp.has(core)) {
    fail("the application does not load the chunk the import map resolves to");
}
console.log("  ok    the application loads the same chunk");

// The plugin module, with its bare imports resolved as the map says. Written
// beside the chunks so the relative imports inside them still resolve. As
// file URLs: a bare Windows path ("C:\...") is not a module specifier, and the
// ESM loader refuses it as the unknown scheme "c:".
let source = readFileSync(pluginModule, "utf8");
for (const [specifier, url] of Object.entries(imports)) {
    const target = pathToFileURL(join(dist, url.replace(/^\//, ""))).href;
    source = source.replaceAll(`from "${specifier}"`, `from "${target}"`);
}
const temporary = join(assets, "__verify-plugin.mjs");
writeFileSync(temporary, source);

try {
    const plugin = await import(pathToFileURL(temporary).href);
    if (typeof plugin.register !== "function") fail("the module exports no register()");

    const vue = await import(pathToFileURL(join(dist, imports.vue.replace(/^\//, ""))).href);
    const theOne = new Set(Object.values(await import(pathToFileURL(core).href)));

    // The five that break loudest when there are two: injection (the host's
    // provides), the lifecycle (the app's scheduler), and vnode creation.
    for (const name of ["h", "inject", "provide", "onMounted", "defineComponent"]) {
        if (!theOne.has(vue[name])) {
            fail(`the plugin's ${name} is not the application's ${name}`);
        }
        console.log(`  ok    ${name} is the application's own`);
    }

    // And it really registers against that Vue.
    const contribution = plugin.register({
        plugin: { id: "verify", version: "0" }, uiSdk: "1",
        user: { value: undefined }, locale: { value: "de" }, theme: { value: "light" },
        contentUrl: (id) => `/api/content/${id}`, cite: () => {},
    });
    const viewer = (contribution?.viewers ?? [])[0];
    if (!viewer?.component) fail("register() contributed no viewer");
    const vnode = vue.h(viewer.component, { fileId: 1 });
    if (vnode.__v_isVNode !== true) fail("the plugin's h did not produce a vnode");
    console.log(`  ok    its viewer claims ${JSON.stringify(viewer.contentTypes)}`);
    console.log("\none Vue in the page.");
} finally {
    unlinkSync(temporary);
}

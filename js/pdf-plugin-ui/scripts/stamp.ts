/**
 * The stamp that keeps a local build honest.
 *
 * This package's output does not live here — it is written into the Python
 * package (`python/pdf-plugin/src/mpa_pdf_plugin/ui/`), which is what a plugin
 * SERVES: a wheel, installed on a machine with no Node toolchain near it. The
 * artefact is a build product and is not in the repository; the image build
 * makes it (`deploy/Dockerfile.backend`) and a development instance makes it in
 * watch mode (`scripts/dev.sh`).
 *
 * What remains is the local copy, which can be older than the sources next to
 * it — a watcher that was not running, a build from another branch. So the
 * build writes the hash of the sources it was made from into the first line of
 * the artefact, `src/build.test.ts` recomputes it, and a stale one is a red
 * test with the command in its message rather than a viewer that is quietly
 * not the one on screen.
 *
 * Test files are deliberately not hashed: they do not reach the bundle, and a
 * new test case is not a reason to rebuild.
 */
import { createHash } from "node:crypto";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

export const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

/** Where the build writes, and where the Python package reads from. One
 *  constant: the two ends of this are in different languages and the only
 *  thing holding them together is this path. */
export const OUT_DIR = resolve(
    ROOT, "..", "..", "python", "pdf-plugin", "src", "mpa_pdf_plugin", "ui");
export const MODULE_FILE = "module.js";
export const STYLES_FILE = "styles.css";

/** The directory of files the module needs at RUNTIME, relative to the module.
 *  Named in three places that must agree — the vite config emits into it,
 *  `src/pdfjs.ts` addresses it relative to `import.meta.url`, and
 *  `mpa_pdf_plugin` hands it to `plugin.ui(assets=…)` — so it is a constant
 *  here and a literal nowhere. */
export const ASSET_DIR = "ui";

/** pdf.js's worker, emitted under {@link ASSET_DIR}. Unhashed and exact,
 *  because `src/pdfjs.ts` names it rather than importing it. */
export const WORKER_FILE = "pdf.worker.mjs";

const INPUTS = ["src", "vite.config.ts"];

function walk(path: string, found: string[]): string[] {
    const stats = statSync(path);
    if (stats.isFile()) {
        if (!/\.test\.ts$/.test(path)) found.push(path);
        return found;
    }
    for (const entry of readdirSync(path).sort()) walk(join(path, entry), found);
    return found;
}

/** Every file the bundle is made of, as repo-relative paths. */
export function sourceFiles(): string[] {
    const found: string[] = [];
    for (const input of INPUTS) walk(join(ROOT, input), found);
    return found.map((file) => relative(ROOT, file).split(sep).join("/")).sort();
}

/** One hash over the sources: path and content of each, so a rename counts as
 *  a change. */
export function sourcesHash(): string {
    const digest = createHash("sha256");
    for (const file of sourceFiles()) {
        digest.update(file);
        digest.update("\0");
        digest.update(readFileSync(join(ROOT, file)));
        digest.update("\0");
    }
    return digest.digest("hex");
}

export const REBUILD = "npm run build --workspace @mpa/pdf-plugin-ui";

export function banner(hash: string): string {
    return `/* @generated from js/pdf-plugin-ui — do not edit.\n`
        + ` * sources sha256:${hash}\n`
        + ` * rebuild: ${REBUILD} */\n`;
}

/** Reads the hash back out of a built artefact, or null if it carries none. */
export function stampOf(source: string): string | null {
    return /sources sha256:([0-9a-f]{64})/.exec(source)?.[1] ?? null;
}

/** The vite plugin that writes it. Both artefacts get the stamp: they are made
 *  by the same build, and a stylesheet from another one is just as wrong. */
export function stampBuild() {
    return {
        name: "mpa-stamp-build",
        // After vite's own css plugin: the stylesheet is added to the bundle
        // during generateBundle, and a stamp written before that lands on the
        // module alone.
        enforce: "post" as const,
        generateBundle(_options: unknown, bundle: Record<string, any>) {
            const line = banner(sourcesHash());
            for (const file of Object.values(bundle)) {
                if (file.type === "chunk") file.code = line + file.code;
                else if (file.fileName.endsWith(".css")) file.source = line + file.source;
            }
        },
    };
}

/**
 * pdf.js, and the two files it cannot be given as one bundle.
 *
 * A viewer that DECODES a format is the reason `presentation.ui.assets` exists.
 * pdf.js does its rasterising off the main thread, so the worker is a second
 * file by construction, and the image codecs a scan needs (JBIG2, JPEG 2000,
 * the ICC transform) are WASM modules it fetches at the moment it meets one.
 * None of that can be inlined into a module, and none of it may come from a
 * CDN — the corpus is confidential and the deployment is offline.
 *
 * So both are shipped in this plugin's asset directory and addressed RELATIVE
 * to this module. At runtime the module is served from
 * `/api/plugins/{id}/ui.js` and its assets from `/api/plugins/{id}/ui/…`, so
 * `import.meta.url` resolves them correctly without this file knowing the
 * deployment's plugin id, the host's base path, or that there is a host at
 * all. Hard-coding either would break the second PDF service somebody
 * registers under another id.
 */
import { GlobalWorkerOptions } from "pdfjs-dist";

/**
 * The worker, addressed rather than imported.
 *
 * `import worker from "…?url"` would be the obvious way and is the wrong one
 * here: a vite LIBRARY build inlines such an asset as a `data:` URI, so the
 * worker would travel as a megabyte of base64 inside this module — and a
 * browser will not start a worker from a `data:` URL anyway, so pdf.js would
 * quietly fall back to decoding on the main thread and freeze the page on the
 * first large scan. The build emits it as a file (`pdfjsFiles` in
 * `vite.config.ts`) and this names it.
 */
GlobalWorkerOptions.workerSrc =
    new URL("./ui/pdf.worker.mjs", import.meta.url).href;

/**
 * Where pdf.js looks for its WASM image decoders. A DIRECTORY: pdf.js appends
 * `<name>.wasm` itself when it meets an image it cannot decode in JavaScript.
 *
 * Without it the old scans fail with "JBig2 failed to initialize" — which is
 * exactly the part of the corpus that most needs a reader, since those are the
 * documents nobody can search in the PDF itself.
 *
 * Emitted by this package's vite config (`pdfjsWasm`), straight out of the
 * installed `pdfjs-dist`.
 */
export const wasmUrl = new URL("./ui/pdfjs-wasm/", import.meta.url).href;

export { getDocument, TextLayer } from "pdfjs-dist";
export type {
    PDFDocumentProxy,
    PDFPageProxy,
    PageViewport,
    RenderTask,
} from "pdfjs-dist";

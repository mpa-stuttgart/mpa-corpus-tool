# @mpa/pdf-plugin-ui — the PDF reader

The browser part of `mpa-pdf-plugin`: **the** reader of the platform — pdf.js
with text layer, search in the document, highlighting of passages and quoting
into the chat. It is at the same time the **template** for every further
plugin, which is why it lives here, in the same npm workshop as the
application, and not as a hand-written ESM file in the Python package.

Two examples, two heights:

- `python/plugin-sdk/examples/wordcount/ui.js` — the floor. Plain ESM, no
  build step, one file. That is everything the contract requires.
- **this package** — the ceiling. Single-file components, TypeScript,
  Tailwind, the core's design tokens, its own test suite, a worker and three
  WASM decoders. That is what you want as soon as the UI is more than a list.

## Why this lives here and not in the core (2026-08-23)

This reader used to be the core's, and that was the honest answer to a fair
question: what a contributed viewer could reach was not enough to build it. It
could not request the **searchable version** of a scan, not ship the
**worker** pdf.js decodes on, not know **where** the core wants it and whether
the **keyboard** belongs to it, and not **hand** a quote anywhere.

Each of these four is now carried by the contract — `ui_sdk 2.1`
(`view.focus`, `view.showing`, `view.cite`, `view.quotable`, `view.active`),
`presentation.ui.assets` and `GET /api/content/{id}?rendition=…` —, and that
is the only honest way to have a first-party reader: on the same terms as
everyone else. As long as the core drew it itself, each of these gaps was
invisible, because it did not hit **us**.

With that the core draws **no** kind of file itself any more — and since
2026-08-24 the contract cannot even name one: the place where it could say so
is deleted, not empty (see `docs/plugins/contract.md`). `js/app` no longer
depends on `pdfjs-dist`.

## What the module brings along

A bundle was enough as long as a viewer was a list. pdf.js **decodes**:

| File | Why it has to be a file |
| --- | --- |
| `ui/pdf.worker.mjs` | pdf.js rasterizes beside the main thread — a worker is by definition a URL. |
| `ui/pdfjs-wasm/*.wasm` | JBIG2, JPEG 2000, ICC: pdf.js fetches them **by name**, at the moment it hits an image JavaScript does not decode. Without them exactly the 38 old scans fail that need a reader most. |

The build (`vite.config.ts`, `pdfjsFiles`) puts both under `ui/` **next to**
the module, `plugin.ui(assets=…)` registers the directory, and the core serves
it under `/api/plugins/{id}/ui/…`. They are addressed relative to
`import.meta.url` — so the bundle knows neither the plugin id nor the base
path, and a second PDF service under another id works without a change.

Not imported via `?url`, but **emitted** by the build: a vite **library**
build inlines a `?url` import as a `data:` URI. The worker would then travel as
a megabyte of Base64 inside the module, and a browser does not start a worker
from a `data:` URL anyway — pdf.js would silently fall back to the main
thread, and the symptom would be a page that freezes on the first large scan.

## What the reader gets from the core

| | |
| --- | --- |
| `view.file` | `{id, version, name, mediaType}` — not the core's tree node. |
| `view.focus` | Where to (`item.locator.page_no`) and what to highlight (`terms`). Reactive: a second citation into the same report remounts nothing. |
| `view.showing(...)` | Which page is visible right now — the column header lives on this. |
| `view.dragQuote(...)` / `view.cite(...)` / `view.quotable` | Where a quote goes, and whether it goes anywhere at all. The reader quotes only by dragging a selection (`selectionDrag.ts`); there has been no button for it since 2026-09-26, `cite` is called by a viewer that draws its own. In the file preview of the administration it goes nowhere, and there the reader does not serve the drag at all. |
| `view.active` | Whether `Ctrl+F` belongs to this reader. Otherwise it grabs the keyboard from a column in which someone is typing. |
| `host.contentUrl(id, {rendition: "searchable"})` | The OCR copy of a scan. A kind nobody made is answered with the file — an unread scan shows itself, unsearchable, instead of returning a 404. |
| `host.contentUrl(id, {download: true})` | The **original** for the download button: what is stored is the report, not its OCR derivative. |

## Own building blocks instead of borrowed ones

`@mpa/app` is a private package — a third party cannot get at it, so this
package cannot either. That is why it has its own `Button`, its own `Input`,
its own drag from the selection (`selectionDrag.ts`), its own text cleanup
(`selection.ts`) and its own `ScrollThumb`. What the core **does** share is
everything below that: `vue`, `vue-i18n`, Tailwind and the color tokens —
enough for the reader to look like the tool in both themes.

The `ScrollThumb` is the case where this pays off: the application hides the
operating system's scrollbar everywhere and draws a narrow one of its own, so
a native bar in the middle of the reader reads like a piece of another
program. The original in the core belongs to a private package, so it is
repeated here — with one difference the core does not need: it **also**
observes the page column, because in a reader the scroll height changes
without anyone scrolling or anything changing its size.

## What is shared and what is not

A plugin module runs **in the core's page**. The whole split follows from
that:

| shared | how | why |
| --- | --- | --- |
| `vue`, `vue-i18n` (and `pinia`, `vue-router`) | import map of the page, `external` in the build | Two Vues in one page are not a size problem but a correctness problem: `inject` returns nothing, effects belong to the wrong scheduler, Pinia looks uninstalled — and none of it reports itself. |
| Tailwind and the color tokens | convention, see `src/styles.css` | The viewer looks like the tool in both themes without a line of dark-mode code. |
| **not** shared: the cascade | `scopedStyles()` in the build, `UI_SCOPE` at the mount point | Both sheets contain `.px-3` and `.flex`, in the same layer, and the later one wins. Unseparated, this package knocked the left padding off the application's search field — the magnifier sat on the first letter, on every page. |
| npm packages (`clsx`, `class-variance-authority`, `@lucide/vue`) | bundled as usual | Public, the same for every third party. |
| **not** shared: components, stores and texts of the application | — | `@mpa/app` is a private package. A third party cannot get at it, so this package cannot either — otherwise the template would be one that only works in-house. |

The own catalogue (`src/messages.ts`) is loaded via `useI18n` into a **local
scope** of the core's i18n instance — so switching the language works without
any wiring. It once carried `pdf.*` in the core's catalogue; the words a
reader needs belong to the reader.

## The build output lives in the Python package — and not in the repo

`npm run build --workspace @mpa/pdf-plugin-ui` writes to

    python/pdf-plugin/src/mpa_pdf_plugin/ui/module.js
    python/pdf-plugin/src/mpa_pdf_plugin/ui/styles.css

That is where it belongs, because that is what a plugin ships: it is installed
as a wheel, on a machine that has no Node. The core fetches both files via the
contract (`plugin.ui(...)`) and serves them under its own origin.

**It is not checked in.** A bundle in a diff is not readable, and a checked-in
build output is one whose build somebody forgets at some point. Who builds it:

| | |
|---|---|
| the image | `deploy/Dockerfile.pdf-plugin` — a Node stage builds, the plugin stage copies the result in |
| the development instance | `scripts/dev.sh` — build once, then in watch mode |
| by hand | `npm run build --workspace @mpa/pdf-plugin-ui` |

Without a build the PDF plugin is one **without** a browser module: listed,
its steps run, no viewer offers itself. That is a permitted state of the
contract (`mpa_pdf_plugin/__init__.py` therefore checks instead of failing on
import) — and for exactly that reason a quiet one, which is why the image does
not leave it to chance.

That leaves the local state, which can be older than the sources next to it.
A guard stands against that: the build writes the hash of its sources into the
first line of both outputs, `src/build.test.ts` recomputes it (and skips
itself when nothing is built at all — there is nothing to say about a file
nobody has built).

The same test checks the other end: the output **imports** `vue` and
`vue-i18n` and bundles everything else. A specifier the import map does not
know and that stays external anyway is a module that fails only in the
browser.

## Working on it

    npm test      --workspace @mpa/pdf-plugin-ui   # units and the guard
    npm run typecheck --workspace @mpa/pdf-plugin-ui
    npm run build --workspace @mpa/pdf-plugin-ui   # writes into the Python package

There is no dev server: the module lives only in the core's page.
`scripts/dev.sh` takes care of the way there — it builds once, starts the
plugin service, the core and the application and then keeps the build running
in watch mode; reloading the page is enough, neither the plugin nor the backend
needs a restart (the plugin reads the file from disk per request, and the core
caches a UI against the fingerprint of the manifest, which does not move when
building, and therefore switches that off in development). The UI only becomes
visible once `MPA_PLUGINS` in the `.env` points to the running service
(`pdf=http://127.0.0.1:8091`) — the core fetches the module there and serves it
under its own origin. That the build really gets **one** Vue in the page is
checked by

    npm run build --workspace app
    node app/scripts/verify-plugin-runtime.mjs \
        ../python/pdf-plugin/src/mpa_pdf_plugin/ui/module.js

— it reads the import map from the built page, resolves the module's imports
exactly as the browser does and compares the functions it gets with those of
the application.

## Files

| File | Content |
| --- | --- |
| `src/register.ts` | The only export. Gets the host, returns the contribution. |
| `src/PdfReader.vue` | The reader: toolbar, page run, zoom, search, quoting. |
| `src/PdfPage.vue` | One page: raster, text layer, highlights. Rasterizes with a delay, so that a zoom does not recompute 60 times per second. |
| `src/usePdfDocument.ts` | The opened document, its text and the search index over it. |
| `src/pdfjs.ts` | The one entry into pdf.js — and the addresses of worker and decoders. |
| `src/pdfSearch.ts`, `src/looseMatch.ts` | Searching in the text layer: strict for the typed query, loose for a quote that was never typed against this layer. |
| `src/selectionDrag.ts`, `src/selection.ts` | The drag from a selection — the only way a passage leaves the reader — and what makes a quotable paragraph out of a selection. |
| `src/items.ts` | What a page is, what it is called and at which resolution a crop is fetched enlarged — pure and tested. |
| `src/PdfCrop.vue` | A crop on its own, in the middle of an answer in the chat (`embeds`). Four lines: a crop **is** an image, but which DPI and which shape it has is in the rectangle of its locator — and the core does not read a foreign locator. |
| `src/host.ts` | The host via `provide`/`inject`, not as a module variable (a deployment instance can register the same plugin twice). |
| `src/messages.ts` | The own catalogue, German and English. |
| `src/styles.css` | Tailwind without preflight, colors from the core's tokens. |
| `src/ui/` | The own button, the own input field and the own scrollbar. |
| `scripts/stamp.ts` | The stamp, the target of the build and the names of the shipped files. |

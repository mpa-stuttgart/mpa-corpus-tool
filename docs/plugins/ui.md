# Plugin UIs

A plugin may bring a **browser module**: a viewer that draws its files in the
research workbench, and optionally an embed that draws one of its items inside
a chat answer. The module is plain ES module code that the core (called host
in the SDK) loads at runtime into its own page. This page covers the contract
it is written against, `ui_sdk 3.x`, and how to build one.

Two examples at two heights:

- `python/plugin-sdk/examples/wordcount/ui.js` — plain ESM, no build step,
  one file. The floor of what the contract requires.
- `js/image-plugin-ui` — the smallest *useful* plugin UI: a picture drawn by
  the plugin, the platform's description underneath, a quote button.
- `js/pdf-plugin-ui` — the full reader (pdf.js, workers, WASM decoders,
  search, zoom at the pointer, passage highlighting, quoting by drag). The
  template to copy when a UI is more than a list: copy it and delete.

## How a module gets into the page

```text
 browser                     core                          plugin
 -------                     ----                          ------
 GET /api/plugins            inventory from manifests
 GET /api/plugins/{id}/ui.js ----- GET /ui.js (secret) --->  file on disk
 GET /api/plugins/{id}/ui/x  ----- GET /ui/x ------------>   assets dir
 import(module).register(host)
```

The core fetches the module server-side and serves it under **its own
origin**. The browser never talks to a plugin and never sees a secret, so a
third party's module is exactly as privileged as a first-party one — no more.

Declare it in the plugin:

```python
plugin.ui("ui/module.js", styles="ui/styles.css", assets="ui/ui", ui_sdk="3.0")
```

- `module` and `styles` are files on disk; the manifest carries
  `presentation.ui = {module: "/ui.js", styles: "/ui.css", ui_sdk, assets: true}`.
- `assets` is a **directory** of everything else the module needs at runtime:
  a worker, WASM, fonts, images. The core serves it next to the module
  (`/api/plugins/{id}/ui/…`), so a bundle that addresses files relative to
  `import.meta.url` resolves correctly without knowing its plugin id or the
  core's base path. Only an allow-list of file kinds is served (`.js`, `.wasm`,
  `.css`, fonts, images — no `.html`, no `.env`), and a path that leaves the
  directory is refused, on both ends.
- `ui_sdk` is the contract version the module is written against. Pin it in
  your plugin rather than taking the SDK's default: the string is in the
  manifest, and the manifest moves your plugin version. A core speaking a
  different **major** refuses the module visibly instead of loading it and
  failing half-way.

## `register(host)`

The module must have a **named export** `register`. It receives the
`PluginHost` and returns what it contributes:

```ts
import type { PluginHost, PluginContribution } from "@mpa/plugin-sdk";

export function register(host: PluginHost): PluginContribution {
    return {
        viewers: [{ contentTypes: ["text/plain", `${host.plugin.id}/paragraph`],
                    name: { de: "Absätze", "en-US": "Paragraphs" },
                    component: ParagraphView }],
        embeds: [ /* optional, ui_sdk 2.1 */ ],
    };
}
```

`PluginHost` carries only what a plugin cannot find out itself:

| Member | Meaning |
| --- | --- |
| `plugin` | `{ id, version }` as registered in this deployment |
| `uiSdk` | The contract version the core speaks — light up newer features conditionally |
| `user`, `locale`, `theme` | Reactive refs |
| `contentUrl(fileId, { version?, rendition?, make?, download? })` | The **one** address for a file's bytes |
| `apiUrl(path)` | (`ui_sdk 2.5`) Places an API path of the core under the deployment's base path |

There is no database access, no address of another plugin, no way to bytes
around the content door. A plugin that needs data of its own asks its own
service, server-side, where the core sees the hop.

A module that throws on import, lacks `register` or throws inside it is
recorded as broken with the reason; the application and the other plugins keep
running, and the plugin's icons keep drawing because they come from the
manifest.

## A viewer: one prop, `view`

A viewer component receives exactly one prop, `view: ViewerContext`, and it is
about **this mount**. The workbench column has a chat to quote into, a header
that names the open place, and a notion of which column owns the keyboard; the
admin file preview has none of these. A viewer that assumed one would be
reporting into the void half the time.

| Member | Direction | Meaning |
| --- | --- | --- |
| `file` | in | `{ id, version?, name, mediaType }` — not the core's tree node |
| `focus` | in, reactive | Where the core wants the viewer (`item`: an `ItemRef` with your locator) and what to paint there (`terms`, and since 2.3 `passages`) |
| `active` | in, reactive | Whether the keyboard belongs to this mount — only then take `Ctrl+F` |
| `showing(at)` | out | What is visible now (`{ item?, label? }`); `undefined` is an answer — between two parts you are honestly at neither. Call on change, not per frame |
| `cite(citation)` | out | Hand a passage to the composer |
| `dragQuote(event, citation)` | out | (2.2) The same, dragged: call it in `dragstart` over a selection you can locate |
| `quotable` | in | Whether anything accepts a quote here — ask before offering a quote button |

Watch `focus`, don't read it once: a second citation into the already open
file changes `focus` without remounting the viewer.

### Focus and passage highlighting

A citation opens a place **and** shows why it was offered. Since 2.3,
`focus.passages` carries the sentences a clicked claim rests on — ranked by the
core against the item's text — and a viewer paints those instead of every
search word on the page. Fall back to `terms` where you find no passage; a
viewer written against 2.2 keeps painting `terms`, and an older core simply
sends no passages.

### Citing: click and drag go through one conversion

A `PluginCitation` is `{ fileId?, file, page?, itemType?, itemId?, locator?,
text? }`. Your viewer found the passage, so your viewer is what can say where
it was — including the locator, whose shape only your content type declares.
`cite()` and `dragQuote()` go through **one** conversion in the core
(`quoteFrom`), so clicking and dragging can never disagree about what a place
is, and the place label comes from your content type's `label` template.

The platform's own readers no longer draw a button on a selection: a passage
is quoted by dragging it into the composer. A selection drags in the browser
whether a viewer serves the gesture or not — unserved, it carries only
`text/plain`, and the file and page are lost. So serve `dragstart`. `cite()`
remains for a viewer that draws its own button (the image plugin's "Quote").

## Embeds: an item is drawn by whoever owns its type

A viewer draws a **file** in a column. An embed (`ui_sdk 2.1`) draws a single
**item**, enlarged, inside a chat answer:

```js
embeds: [{
    contentTypes: [`${host.plugin.id}/range`],
    component: {
        props: { item: Object },
        setup: (props) => () => h(Grid, { cells: props.item.locator.cells }),
    },
}],
```

The component gets one prop, `item: EmbedItem` — the address (`fileId`,
`type`, `id`, `locator`), the corpus's `caption`, and the core's `mediaUrl`
for a picture of it (append your own drawing parameters, such as `&dpi=220`,
but don't spell out the route). The frame — background, counter, caption, the
way back to the source, arrow keys between items — belongs to the core. You
owe the middle, and it must not claim a size: `max-height: 100%` is the whole
requirement.

Contribute none and the core draws a picture of the item, which is right for
anything that *is* a picture. Contribute one for a table, a measurement
series, or when only you know how to fetch the picture. Not for pages: a page
is something to read in a column.

## Bytes: `contentUrl`

```js
fetch(host.contentUrl(view.file.id, { version: view.file.version }))
```

- `version` pins a generation: bytes replaced since answer `409`.
- `rendition: "searchable"` asks for a whole-file form a step made. A kind
  nobody made is answered with the file, and `X-Content-Rendition` says which
  (`original` or the kind).
- `make: true` (2.4) has the claimant make the rendition **now** if no step
  has (`plugin.rendition` on the Python side). `422`: this file cannot be
  converted; `503`: not reachable right now. Ask only when you cannot show the
  file otherwise — it costs a conversion.
- `download: true` asks for the same bytes as an attachment.

For any other address of the core you write into `src` or `href` yourself, use
`host.apiUrl(path)` (2.5): the core may be served under a path prefix, and
`fetch` and `contentUrl` already account for it.

## One Vue in the page

Build with `vue`, `pinia`, `vue-i18n` and `vue-router` **external**. The
core's page declares an import map that resolves exactly these specifiers to
the application's own instances:

```js
// vite.config.js
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
export default { build: { rollupOptions: { external: [...SHARED_EXTERNALS] } } };
```

A bundled second Vue is not a size problem but a correctness problem:
`provide`/`inject` hang on the runtime that created the application, effects
belong to the scheduler that created them, and "the active pinia" is a module
variable. Each failure looks like a bug in your plugin. Everything else
(`clsx`, icon packages, pdf.js) is bundled normally. Bring your own small
components and your own message catalogue (loaded into a local scope of the
core's i18n instance) rather than reaching for the application's.

Check it:

```bash
npm run build --workspace app
npm run verify:plugin-runtime --workspace app -- path/to/module.js
```

The script reads the import map from the built page, rewrites your module's
bare imports as the browser would, and compares `h`, `inject`, `provide`,
`onMounted` and `defineComponent` with the application's.

## Styles: bring your own, in your scope

A runtime-loaded bundle cannot join the core's Tailwind scan, so ship
compiled CSS (`presentation.ui.styles`) and take **colour** from the core's
CSS variables (`var(--foreground)`, `var(--muted-foreground)`, `var(--border)`,
`var(--card)`, …). Then the viewer follows the theme instead of being a light
rectangle in a dark page.

Your stylesheet lands in the core's document after the application's. Both
are Tailwind builds, both contain `.px-3` in the same layer, and the later
sheet wins — a second sheet that has `.px-3` but not `.pl-8` silently takes
the left padding from every `class="px-3 pl-8"` input of the application. So
every selector of a plugin sheet is prefixed with `UI_SCOPE`
(`mpa-plugin-ui`), the class the core puts on the element each viewer is
mounted in:

```js
// vite.config.js
import { scopedStyles } from "@mpa/plugin-sdk/build";
export default { plugins: [vue(), tailwind(), scopedStyles()] };
```

Your components do not change. Reordering layers does not help in either
direction; a scope is the only cut that separates both sides. A hand-written
sheet without a build (like the wordcount example) prefixes its own class
names instead.

What a viewer teleports to `<body>` leaves that element, and with it the
scope: a tooltip, a popover. Such content carries `UI_SCOPE` itself, on a
wrapper with `display: contents`. The reference plugins have it in
`ui/Tooltip.vue`, which is also the reason none of them writes a native
`title` (the core draws no native tooltips, and a viewer should not be the
one place that does): reka's tooltip, with a `TooltipProvider` of its own,
because the module bundles its own reka-ui and cannot see the core's.
`ui/Button.vue` takes the hint as `tooltip`, which is also the accessible
name of an icon button.

## Building into the Python package

The artefact is what a plugin ships, and a plugin is installed as a wheel on
a machine without Node. So the UI package builds **into the Python package**:

```text
js/pdf-plugin-ui  --npm run build-->  python/pdf-plugin/src/mpa_pdf_plugin/ui/
                                        module.js      (line 1: source hash)
                                        styles.css     (line 1: source hash)
                                        ui/            worker, WASM, chunks
```

- Vite settings that carry the arrangement: `external` from
  `SHARED_EXTERNALS`, `outDir` inside the Python package, and `base: "./"`
  with `assetsDir: "ui"` so assets resolve relative to `import.meta.url`.
- The output is **gitignored**: a bundle in a diff is not reviewable. The
  image build and the development script build it.
- The plugin registers the UI only if the files exist. Without a build it is a
  plugin without a browser module — a state the contract allows: listed, its
  steps run, no viewer offers itself.
- The build writes a hash of its sources into the first line of each
  artefact, and a test (`src/build.test.ts`) recomputes it, so a stale local
  build is noticed instead of silently served.

There is no dev server for a plugin UI: the module lives only in the core's
page. Build in watch mode and reload the page; neither the plugin nor the
backend needs a restart, because the plugin reads the file per request.

## Where to start

| Want | Start from |
| --- | --- |
| Understand the minimum | `examples/wordcount/ui.js` |
| A viewer that shows one picture and its description | `js/image-plugin-ui` |
| A reader with pages, search, zoom, focus and drag-to-quote | `js/pdf-plugin-ui` (zoom keeps the point under the cursor: `zoomAnchor.ts`) |
| A viewer for formats decoded in WASM, chunk per format | `js/office-plugin-ui` |
| A reader that fetches a large file by byte range, and draws Markdown safely | `js/plaintext-plugin-ui` (`ranges.ts`, `markdown.ts`) |

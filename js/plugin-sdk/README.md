# @mpa/plugin-sdk

Writing a UI for the corpus platform — `ui_sdk 2.5`.

A plugin that brings a viewer declares a `presentation.ui` in its manifest and
ships an ES module. The core (called host in the SDK) fetches this module
server-side and serves it under **its own origin**
(`/api/plugins/{id}/ui.js`). That is not a redirect but the design: one
origin, one credential, one cache — and third-party code is thereby exactly as
privileged as first-party code, no more and no less.

## The smallest complete module

```js
import { h } from "vue";

export function register(host) {
    return {
        viewers: [{
            contentTypes: ["application/vnd.ms-excel"],
            name: { de: "Tabellenblatt", "en-US": "Sheet" },
            component: {
                props: { view: Object },
                setup(props) {
                    return () => h("a",
                        { href: host.contentUrl(props.view.file.id) },
                        props.view.file.name);
                },
            },
        }],
    };
}
```

In the manifest:

```jsonc
"presentation": {
  "ui": { "module": "/ui.js", "styles": "/ui.css", "ui_sdk": "3.0" },
  "file_types": [{ "content_type": "application/vnd.ms-excel",
                   "extensions": [".xls", ".xlsx"],
                   "icon": "<svg viewBox=\"0 0 24 24\">…</svg>" }]
}
```

## The four rules that really count

**One Vue in the page.** Build with `SHARED_EXTERNALS` as *external* (`vue`,
`pinia`, `vue-i18n`, `vue-router`). The page declares an import map that
points exactly these specifiers to the core's instances. If you bundle a Vue
of your own, that is not a size problem but a correctness problem:
`provide`/`inject` hangs on the runtime that created the application, so the
core's provisions are invisible to your components; effects belong to the
scheduler that created them; "the active Pinia instance" is a module variable.
Each of these errors looks like an error in your plugin.

```js
// vite.config.js
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
export default { build: { rollupOptions: { external: [...SHARED_EXTERNALS] } } };
```

**`register` is a named export.** A default export is what a bundler emits
for anything at all — a wrongly built module would therefore load, return
whatever its last statement produced, and fail somewhere else entirely. A
missing `register` is an immediate refusal with your name on it.

**You bring your styles yourself — and keep them in your scope.** The core
scans Tailwind at build time; a bundle loaded at runtime cannot take part in
that. Ship compiled CSS (`presentation.ui.styles`) and take the color from the
core's CSS variables (`var(--foreground)`, `var(--muted)`, …) — then your
viewer follows the theme instead of being wrong in dark mode.

The core attaches your stylesheet to **its** document, after the
application's. Both are built with Tailwind, so both contain `.px-3`, `.flex`,
`.absolute` — the same names, the same `@layer utilities`, and within a layer
the later sheet wins. The values are the same, so most of it you do not see.
What you see is the **order** between utilities that overlap: Tailwind puts
`.px-3` before `.pl-8`, so that `class="px-3 pl-8"` gives 32 px on the left. A
second sheet that contains `.px-3` and not `.pl-8` makes `.px-3` the last rule
of the layer — and every input field **of the application** built that way
loses its left padding. Here it was the search field: the magnifier sat on the
first letter of the placeholder, on every page, as soon as any plugin was
loaded.

That is why every selector of your stylesheet gets a class in front of it
that the core sets on the element in which it mounts a viewer (`UI_SCOPE`).
That does two things at once: your rules no longer hit anything of the core,
and within your viewer they beat its utilities on specificity. Nothing changes
for your components — write Tailwind classes as usual:

```js
// vite.config.js
import { scopedStyles } from "@mpa/plugin-sdk/build";
export default { plugins: [vue(), tailwind(), scopedStyles()] };
```

Ordering the layers instead does not help, in either direction: whichever
sheet loses, it also loses on the other's markup, and the same overlap then
breaks the other side. The scope is the only cut that separates the two.

**Exactly one door leads to bytes.** `host.contentUrl(fileId)` is the address,
and it goes through the core. That is where access to a confidential corpus
is decided, where it is logged, and it is the only address that works equally
for your viewer, the browser and another plugin. `{ version }` pins a
generation: bytes that have been replaced since answer 409 instead of silently
being something else.

## What the core hands you

Two things, and the separation between them is the design.

**`PluginHost`** is your plugin — built once, the same object everywhere. It
carries only what a plugin cannot find out itself: `plugin` (your id and
version), `user`, `locale`, `theme`, `contentUrl` and `apiUrl`. No database
access, no address of another plugin, no way to bytes past the door. Whoever
needs data of their own asks their own service — server-side, where the core
sees the hop.

**`view: ViewerContext`** is the one prop your viewer component gets, and it
applies to **this mount**. For the surfaces on which a viewer is drawn are not
the same surface: the research column has a chat to quote into, a header that
names the open place, and a notion of which column owns the keyboard. The file
preview in the administration has none of the three. (Up to `ui_sdk 1`,
`focus`, `showing` and `cite` hung on the plugin and answered for the research
column, whoever asked — a viewer in the preview reported its position to a
header that was not even on the screen.)

- **`view.file`** — `{ id, version, name, mediaType }`. Deliberately not the
  core's tree node: its shape belongs to the core and changes with it.
- **`view.focus`** (in, reactive): where the core wants to go (`item`, an
  address in the shape your content type declared) and **what to highlight
  there** (`terms`). A citation of the agent opens a place *and* shows why
  exactly this one was offered. Reactive, because a second citation into the
  same open file remounts nothing: whoever reads `focus` only once appears
  stuck.
- **`view.showing(at)`** (out): what is visible right now. `undefined` is an
  **answer**: whoever scrolls between two parts is honestly at neither, and a
  guessed place would otherwise end up in a citation. Call it on changes, not
  in every frame.
- **`view.cite({ fileId, file, page?, itemType?, locator?, text })`** hands a
  passage back to the composer. Your viewer is what found the place, so it is
  what can say where it was.
- **`view.dragQuote(event, citation)`** (since `ui_sdk 2.2`) is the same
  handover, **dragged** instead of clicked. Call it in a `dragstart` over a
  selection your viewer can locate; the core attaches the place to the drag,
  and a drop onto a composer arrives as exactly the citation `cite` would have
  made. This hook exists because a selection can be dragged in the browser
  whether a viewer serves the gesture or not — unserved, it carries
  `text/plain` and nothing else, so the wording arrives, and the report and
  page it comes from do not. `quotable` applies as for `cite`.
- **`view.quotable`** — whether there is anything at all that accepts a quote.
  Ask before you offer the button: a button that does nothing is worse than a
  viewer that offers less.
- **`view.active`** — whether the keyboard belongs to this mount. Grabbing
  `Ctrl+F` from a column in which nobody is typing is worse than not offering
  it at all.

### The same file, put differently

`host.contentUrl(fileId, { rendition: "searchable" })` returns the version
that a step made from the file — the OCR copy of a scan, the PDF preview of a
format the browser does not draw. A kind nobody made is answered **with the
file** instead of with a 404 (an unread scan shows itself, unsearchable); what
it turned out to be is in the header `X-Content-Rendition`. `{ version }` pins
a generation, `{ download: true }` asks for the same bytes as an attachment.

`{ rendition, make: true }` (`ui_sdk 2.4`) has the version made **now** where
no step has made it yet — by the plugin that claims the file, if its manifest
offers it (`plugin.rendition` in the Python SDK). For a viewer that cannot
draw the file as it is: the Office reader first draws a `.doc` itself and only
has converted what it rejects. `422` means "this file cannot be converted",
`503` "not reachable right now"; if nobody can make it, the file comes with
`X-Content-Rendition: original`. Ask for it only when you cannot show the file
otherwise: it costs a conversion.

### Shipping more than one file

A UI used to be exactly one file. That is no longer enough as soon as a viewer
**decodes** a format: a decoder beside the main thread is by definition a
second file, and the WASM it loads a third. Put them in a directory and
register it:

```python
plugin.ui("dist/module.js", styles="dist/styles.css", assets="dist/ui")
```

The manifest then carries `presentation.ui.assets: true` — a flag, not a
path. The core serves the directory **next to** your module
(`/api/plugins/{id}/ui/…`), so that a bundle that addresses its worker relative
to `import.meta.url` resolves correctly without knowing where it is mounted
and under which id this deployment registered you. Only an **allow-list** of
kinds is served (`.js`, `.wasm`, `.css`, fonts, images — no `.html`, no
`.env`), and a path that leaves the directory is no path.

## One item on its own, in the middle of an answer

A viewer draws a **file**, in a column, with header and keyboard. An
**embed** is the same idea in the other size: a single item, enlarged and on
its own, in the middle of an answer in the chat.

```js
export function register(host) {
    return {
        viewers: [ /* … */ ],
        embeds: [{
            contentTypes: [`${host.plugin.id}/range`],
            component: {
                props: { item: Object },
                setup: (props) => () => h(Grid, { cells: props.item.locator.cells }),
            },
        }],
    };
}
```

Your component gets **one** prop, `item` (`EmbedItem`): the address
(`fileId`, `type`, `id`, `locator`), what the corpus says about the item
(`caption`) and the **core's** address for a picture of it (`mediaUrl`).
Append to the latter what your own drawer understands (`&dpi=220`) — but do
not spell out the route: how an item picture is addressed belongs to the core
and may move.

The **frame** belongs to the core as well: background, counter, caption, the
way back to the source and the arrow keys between the items of the same
answer. Those are questions about the **answer**, not about your item. You owe
the middle, and it must not assume a size — `max-height: 100%` on what you
draw is the whole requirement.

Contribute **none**, and the core draws a picture of the item, as it always
has. For anything that **is** a picture that is the right answer; contribute
one when your item is a table, a measurement series or a model — or when only
you know **how** to fetch the picture. And only for the types where it fits: a
page is something to **read**, in a column, and a reader mounted in the middle
of an answer has no room to be one.

## When something does not load

A module that throws on import, does not bring `register` or throws inside
`register` takes down neither the application nor the other plugins. It is
recorded as broken, with a reason, and your plugin's icons keep drawing —
they come from the manifest the core holds, not from the bundle.

A `ui_sdk` whose major version the core does not speak is refused **visibly**
and not loaded at all: a module written against another core imports cleanly
and then asks for something that does not exist — which reads like a broken
plugin instead of a mismatched one.

## Verifying that there really is one Vue in the page

The build refuses a runtime unit that exports nothing or that shares no bundle
with the application — both are errors that otherwise only surface in a
third-party plugin. The agreement is executed here:

```bash
npm run build --workspace app
npm run verify:plugin-runtime --workspace app -- pfad/zu/ui.js
```

The script reads the import map from the built page, rewrites the bare
specifiers of your module exactly as the browser would, loads it and compares
`h`, `inject`, `provide`, `onMounted` and `defineComponent` with the functions
from the one bundle that actually contains Vue. Identical objects or failure —
there is nothing in between.

## Two examples, two heights

`python/plugin-sdk/examples/wordcount/` is the floor: plain ESM, no build
step, one file — the same plugin serves manifest, node kind and UI. The
contract requires no more.

`js/pdf-plugin-ui` is the ceiling and the template as soon as a UI is more
than a list: single-file components, TypeScript, Tailwind with the core's
color tokens, its own catalogue in a local scope of `vue-i18n`, its own test
suite. It also describes how the build output gets into the Python package and
how a forgotten build is noticed instead of staying quiet.

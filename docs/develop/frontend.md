# Frontend

The browser side is an npm workspace under `js/`. This page describes the web app (`js/app`),
the pipeline editor package, how plugin UIs are loaded into the page, the base path, browser
storage and the motion rules.

| Package | Path | What it is |
|---|---|---|
| `app` | `js/app` | The single-page application. |
| `@mpa/corpus-pipeline-editor` | `js/corpus-pipeline-editor` | Pipeline editor and run view, mounted by the app. |
| `@mpa/plugin-sdk` | `js/plugin-sdk` | Types and helpers for plugin UIs (see [Plugin UIs](../plugins/ui)). |
| `*-plugin-ui` | `js/pdf-plugin-ui`, `js/image-plugin-ui`, `js/office-plugin-ui`, `js/plaintext-plugin-ui` | Browser modules of the first-party plugins. |

```bash
cd js
npm install
npm run dev          # Vite dev server for the app; /api is proxied to MPA_API_TARGET
npm test             # Vitest in every workspace
npm run typecheck
```

The dev server proxies `/api` to `http://127.0.0.1:8040` by default (`uv run dev`); point it
elsewhere with `MPA_API_TARGET`.

## Stack

Vue 3 with `<script setup>` and TypeScript, Pinia for stores, vue-router, vue-i18n, Tailwind CSS 4,
reka-ui for accessible primitives, Vue Flow for the pipeline canvas, KaTeX for formulas in
answers, pdf.js inside the PDF plugin's reader. Tests are Vitest; many of them are *surface
tests* that pin a user-visible rule (for example `composerSubmit.test.ts`: a question is sent with
Enter, there is no send button).

### Layout of `js/app/src`

| Path | Contents |
|---|---|
| `main.ts` | App setup: Pinia, router, i18n, the `fetch` wrapper for the base path, the core object for the editor (`EditorHost`), plugin loading after sign-in. |
| `router/index.ts` | Routes; `meta.corpus` marks pages that read the holdings in a group. |
| `stores/` | Pinia stores: `auth`, `agent`, `swarm`, `sources`, `viewer`, `workbench`, `projects`, `groups`, `plugins`, `settings`, `comparison`, … |
| `composables/` | `useAgent` (the chat turn), `useProjectTree`, `useStreamReveal`, … |
| `lib/` | Framework-free logic with unit tests: stream reducer (`agentStream*`), citations, markdown and math, snippet fitting, outlook, storage keys, `apiBase`. |
| `components/` | Feature folders: `agent`, `swarm`, `sources`, `workbench`, `projects`, `groups`, `users`, `compare`, `eval`, `methods`, `auth`, `ui` (primitives). |
| `plugins/` | The plugin loader, the core object handed to plugins (`host` in the code), the shared runtime for the import map. |
| `i18n/` | `locales/de.ts` and `locales/en-US.ts`. Every key exists in both; no literal user-visible strings in components. |
| `motion.css` | The motion roles (see below). |

## Main areas

### The workbench (`/`, `/agent`, `/chat/:id`)

The research page is a row of resizable columns (`components/workbench`): **sources** (the
holdings and the sources of an answer), **agent** (the conversation), **swarm** (a running swarm,
opened once per wave) and **document** (the reader).

- The agent column renders the event stream (see [Research agent](./research-agent#the-event-stream)):
  research steps, tool rows with their hits, reasoning, the answer text paced by
  `lib/streamReveal` so it can be read along, verification marks on citations.
- The sources column has two tabs next to an answer: "sources of this answer" (grouped per
  document, with its passages folded under it) and "holdings" (the project tree,
  `sources/ProjectTree`, reading one folder level per request).
- Every source opens through one door, `viewer.openCited(source, claim?)`: the reader opens at
  the cited item and highlights the sentence the claim rests on (`POST /api/evidence`).
- Columns are resized at their edge; dragged too narrow they fold (`layoutStorage.ts` remembers
  widths per combination, never a folded layout). A group of columns is keyed by position, so a
  column joining does not rebuild its neighbours.

### Projects (`/projects`)

The project page of the current group: file tree (one level per request, folders closed until
opened), upload by drop, the division of a file into items with their texts and vectors, the
analysis scope (`AspectScopeButton`), sharing (`ShareDialog`), and for group admins the tabs
"Members", "Analysis" (own pipeline and data state) and "Research" (prompts).

### Administration

| Route | Who | What |
|---|---|---|
| `/admin/users`, `/admin/groups`, `/admin/feedback` | Global admin | Accounts, directory accounts, groups, feedback (`PeopleTabs`). |
| `/admin/pipelines/:pipeline?` | Pipeline admins | The pipeline editor (from the editor package). |
| `/runs/:pipeline?/:run?` | Pipeline admins | The run view; what is watched is in the path, where in the query (`?step=&results=1&item=<kind>:<id>`). |
| `/compare`, `/compare/:id` | Whoever may compare in the group (`canCompare`) | Direct comparison. |
| `/compare/catalogs…`, `/compare/methods` | Global admin | Catalogue evaluations, method report. |

### Feedback

The rail's bottom group carries a feedback button for everybody (`FeedbackDialog`). The dialog
takes the place once, as it opens, from the page as a whole rather than from the component in
front (`lib/feedbackLocation.ts`: route path and name, the loaded chat, the viewer's document and
the place its viewer reports, the group, open columns, window size, browser), shows what it will
send, and posts it with the words to `POST /api/feedback`. Dictation is the shared
`DictationButton`, which every prose field shares: the composers, the history search, a
group's research prompts and, handed over as `EditorHost.dictation` (the button and
`appendDictation`), a step's prompt in the pipeline editor (guard `dictationSurfaces.test.ts`).
The global admin reads the notes on the third tab of the people page
(`FeedbackView`, `GET/PUT/DELETE /api/admin/feedback…`, table `feedback`); a note's path opens
the same page through the router. Guard `feedbackSurfaces.test.ts`, backend
`test_feedback_carries_its_place.py`.

### Switching groups

The routed area hangs on `auth.place`; `PUT /api/auth/group` switches without a reload, and
`lib/groupSwitch.forgetGroup` drops what was read outside a component under the old group
(guard `groupSwitch.test.ts`). Somebody in no group sees `NoGroupNotice` instead of the pages
marked `meta.corpus`.

## The pipeline editor package

`@mpa/corpus-pipeline-editor` exports **views, not routes**: `PipelineEditorView` and `RunsView`.
Paths, names and above all the guards belong to the core. Everything the package cannot know
arrives through an injected core object, the `EditorHost` (`src/host.ts`):

```ts
const editorHost = {
    user,                 // the signed-in user; `isAdmin` = may steer the machine
    analysis: { status, watchAnalysis },   // the host's one live event stream
    models: useModels,    // the model catalogue for the pickers
    onDataStateChanged,   // a run was adopted
    openResult,           // where the host shows one stored result
    fileLink, revealItem, // where the host opens a file or an item
    dictation,            // the host's microphone beside a step's prompt
};
configureEditor(editorHost);          // for the editor's stores (no inject there)
app.provide(EDITOR_HOST, editorHost); // for its components
```

Handing these over once means one signed-in user, one event stream and one model catalogue in the
application, not a second set inside the editor. The package's strings merge into the core's
catalogue, its classes into the core's Tailwind build (`@source` in `index.css`), and its colours
come from the core's CSS variables.

## Plugin UIs in the page

A plugin may ship a browser module that contributes viewers for its file types and embeds for
its item types. The core loads it at runtime from `/api/plugins/{id}/ui.js`
(`js/app/src/plugins/loader.ts`), after sign-in and without blocking the first paint.

**One Vue in the page.** A plugin module is built elsewhere and its imports are resolved by the
browser. If it bundled its own Vue, `provide`/`inject`, reactivity, Pinia's active instance and
the router would silently split into two worlds. So the app builds one entry per shared library
(`plugins/runtime/vue.ts`, `pinia.ts`, `vue-i18n.ts`, `vue-router.ts` — one file per library,
because `export *` across several modules drops names that collide) and writes an import map that
points the bare specifiers at them. The list `SHARED` in `plugins/runtime/importmap.ts` is read
both by the build and by `@mpa/plugin-sdk`, which marks exactly these as external.

```bash
npm run verify:plugin-runtime --workspace app
```

**One stylesheet per area.** Every selector of a plugin stylesheet carries the scope class
`UI_SCOPE` (`mpa-plugin-ui`, from `@mpa/plugin-sdk`, whose Vite plugin `scopedStyles()` prefixes
them at build time); the loader wraps
every plugin component in an element with that class. A plugin's CSS cannot reach the core, and
the core's theme reaches the plugin through CSS variables.

Details of the contract a plugin UI implements (`ui_sdk`, the `view` prop, `ViewerContext`) are
on the [Plugin UIs](../plugins/ui) page.

## Base path

The tool can be served under a path on a shared host (`https://apps.example.org/mpa-corpus/`).

- At build time `MPA_BASE_PATH` becomes Vite's `base`: every asset URL and the import map carry
  it.
- In code, `/api/...` stays the one spelling. `lib/apiBase.ts` places it under the base where the
  browser uses it: the `fetch` wrapper installed in `main.ts` (`installApiBase`), `apiUrl()` for
  `EventSource`, a plugin's `import()`, and every address that ends up in `src` or `href`.
  Plugins get the same through `host.apiUrl`.
- The backend sets the session cookie on the same path (see
  [Access and sign-in](./access-and-auth#sessions-and-the-cookie)).

Guard: `apiBase.test.ts`. The deployment side is described under
[Deployment](./deployment#serving-under-a-path).

## Browser storage

Every name the app keeps in `localStorage` or `sessionStorage` is declared in
`lib/storageKeys.ts`, all prefixed `mpa-` (`mpa-theme`, `mpa-language`, `mpa-chat-measure`, …).
Storage is per browser, not per account, and holds only conveniences: theme, language, tours
seen, column widths, the chat width. Old names are not migrated. Guard: `storageKeys.test.ts`.

## Tooltips

A hint beside the pointer is reka's tooltip, never the browser's `title`. A native tooltip appears
on the browser's schedule, cannot be styled, never shows on touch and sits in another place in
another type; a page where half the hints look one way and half the other reads as unfinished.

- `TooltipButton` for a control that shows only an icon (the hint is also its accessible name),
  `TooltipHint` around anything else: a truncated label, a badge, a button with words. With
  `overflow`, a hint that repeats its label opens only while the label is cut off. An empty text
  renders the element bare.
- One hint per spot. A hint inside another hint's trigger fights it for the same pointer; the
  outer one says both.
- A tooltip around the trigger of a popover, menu or select takes that trigger as its own anchor
  (every reka trigger anchors the nearest popper root), so the floating content gets the trigger
  as `:reference`. Guard: `tooltipAroundTrigger.test.ts`.
- A tooltip trigger sets `data-state` on its element. Where an element draws itself from its own
  `data-state` (a resize handle), the hint hangs on a strip inside it (`ResizableHandle` `hint`).
- An answer's HTML carries no `title` either: markdown link titles and KaTeX's parse error are
  dropped (`lib/markdown.ts`).
- A plugin viewer brings its own copy (see [Plugin UIs](../plugins/ui)).

Guard: `noNativeTitle.test.ts` reads every `.vue` file of the app, the editor and the plugin UIs;
a `title` passes only as a prop its component declares.

## Motion

Motion lives in one place, `src/motion.css`, as roles. A surface names its role and says nothing
about duration, easing or distance:

| Role | Used by |
|---|---|
| `motion-veil` | The dim behind a modal |
| `motion-panel` | Dialogs, the lightbox |
| `motion-anchored` | Popovers, selects, menus growing out of their control |
| `motion-hint` | Tooltips |
| `motion-column` | A column joining or leaving the workbench |
| `motion-stream` | A row joining a streaming answer |

Answer text is not animated by CSS; it is paced by `lib/streamReveal`. Guard: `motion.test.ts`.

Other rules the surface tests pin: the UI shows no durations (except the pipeline editor, the
comparison lab and the usage view, whose subject is how long the pipeline ran — see
[Usage per group](./usage)), a selection offers no button (a quote is dragged into the composer), a document
is added to a chat by dragging, not by a button.

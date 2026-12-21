# mpa-pdf-plugin

PDF support for the corpus platform — as a **plugin**, on the public
contract.

This package answers one question: **does the contract carry the platform's
most difficult file type itself?** If not, the contract is wrong, and noticing
that here costs a rebuild instead of an apology to three outside plugin
authors.

That is why exactly the rules that apply to a third party apply here:

- It imports `mpa_plugin_sdk` and permissive PDF libraries — **not**
  `mpa_corpus`, **not** `backend`. `tests/test_contract_only.py` reads the imports, not the prose: a
  comment that claims a boundary is not a boundary.
- It touches no database. It returns items, the core stores them.
- Its UI gets from the core (called host in the SDK) what is on `PluginHost`
  and `view`, and nothing else: no component, no store, no text of the
  application.
- It never gets bytes in a request. It asks for `content_url` like everyone
  else, and what this address may mean is decided by the core.
- Its items end up in `items`, not in `pages`. A plugin may not write the
  narrow tables the machine grew up with, and this one is not exempt.

## What it contributes

| | |
|---|---|
| `pdf/page` | a page, addressed via `{"page_no": int}` — 1-based as in the viewer and as in every citation |
| `pdf:extract` | a PDF in, its pages out; `empty` is an output, not an error |
| `pdf:route` | does this report have a text layer? Decision over the **whole** document |
| Page image | `@plugin.media` — drawn on request, nothing stored |
| Icon + **reader** | file type icon and the browser module: pdf.js with text layer, search in the document, highlighting of passages and quoting (`ui/module.js`, `ui/styles.css`, `ui/ui/`) |
| `subdivides` | a PDF divides into `pdf/page` — the declaration by which a graph notices that something else already divides the same files |
| Readiness | `@plugin.readiness` opens an empty one-page PDF: whether PDFium really decodes in **this** build is a property of the image and not of the source code |

## Operation

As a service of its own, like every plugin — there is no shorter way just
because this one comes from the same house:

```bash
MPA_HOST=http://127.0.0.1:8040 MPA_PLUGIN_SECRET=… \
    uv run uvicorn mpa_pdf_plugin.service:app --port 8091
```

On the core:

```
MPA_PLUGINS="pdf=http://pdf-plugin:8091"
MPA_PLUGIN_SECRETS="pdf=…"
```

`MPA_HOST` is the opposite direction: bytes are never in a request, the plugin
fetches them back through the core with its own secret, and the core decides
what this address may mean. In a release that is the plugin's service in the
Helm chart (`deploy/helm/mpa-corpus`), in development the `pdf-plugin` tile
(`scripts/dev.sh`); both are tested the way they run —
`python/app/tests/test_pdf_plugin.py` starts core and plugin over real
sockets.

## What it divides

Since 2026-08-24 **this plugin** divides every report in the holdings:
`pdf:extract` declares `mpa/file → mpa/page`, and `file_type(subdivides=…)`
says that a PDF divides into `mpa/page`. Before that the core's index thread
did it, on import, without being a node — the last producer on a path a third
party cannot take.

**Why `mpa/page` and not `pdf/page`.** Because an id cannot be renamed. The
rows are in `pages`, their ids in `figures.page_id`, in a dozen derived tables
and in citations the MPA has had for years. So it is not the type that moved
but the **producer**: the engine marks `mpa/page` as
`content.ContentType.contributed` — it keeps the table and no longer makes the
rows —, and the contract reads that as permission to name the type spelled
out in full in a manifest. The permission hangs on the media type
`application/pdf`, so no other plugin can take it, and a node may only
produce the type if the same manifest claims PDFs.

**The holdings were not divided anew.** `items.make` **adopts** a division
that is already there if the **addresses** match — the text may long have
changed, that is exactly what a transcription overwrites. The pages of all
reports have thereby kept the ids they had.

## How it reads a PDF

Every library it links is permissive, so the plugin is Apache-2.0 like the
rest of the repository (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md`):

- `engine` opens a PDF through PDFium (`pypdfium2`), the only module that
  imports it, one lock around every call (PDFium is not thread-safe). It
  answers every box in the frame of the page as shown.
- `textlayout` builds blocks, lines and spans from PDFium's characters by
  MuPDF's line rule, so a page divides where it divided before.
- `tables` finds ruled tables with pdfplumber, over the edges PyMuPDF made
  of a page's paths.
- OCR runs the Tesseract command line (`ocr_seats`, one process per call),
  and `pypdf` writes the searchable copy.

Until 2026-12-16 all of this was PyMuPDF (AGPL-3.0); the step versions and
the pixel sizes of a crop were kept where the output did not change. The
built-in steps `text.extract`, `layout.*`, `graphics.*` and
`vlm.page_transcribe` that once read PDFs in the core are this plugin's since
2026-08-24/25, which is when `pymupdf` left the core package.

The **reader** has been here since 2026-08-23 and no
longer in the core — the same pdf.js reader with text layer, search in the
document, highlighting of passages and quoting into the chat, only on the
public contract. That was not possible before, and that was the answer to a
fair question: what a contributed viewer could reach was not enough. Four
gaps, four contribution points — `ui_sdk 2` (where to, what to highlight, what
is visible, where a quote goes, who owns the keyboard),
`presentation.ui.assets` (the worker and the WASM decoders without which the
old scans do not decode) and `GET /api/content/{id}?rendition=searchable` (the
OCR copy of a scan). As long as the core drew itself, each of these gaps was
invisible, because it did not hit **us**.

## The UI lives in the npm workspace

`ui/module.js` and `ui/styles.css` are **generated**. The viewer is written in
`js/pdf-plugin-ui` — with the same tools as the application (SFCs, TypeScript,
Tailwind, the core's color tokens) — and the build writes them here:

```
npm run build --workspace @mpa/pdf-plugin-ui
```

They are **not** in the repo: a bundle in a diff is not readable. They are
built in the image (`deploy/Dockerfile.pdf-plugin` has a Node stage for it) and
in the development instance (`scripts/dev.sh`, in watch mode). Without a build
this plugin is one **without** a browser module — listed, steps run, no
viewer —, which the contract allows and which `__init__.py` therefore checks
instead of failing on import.

The first line of both files carries the hash of their sources;
`js/pdf-plugin-ui/src/build.test.ts` recomputes it, so that an old local state
is a red test and not a viewer that is not the one from the diff. Editing by
hand here is pointless — the next build overwrites it.

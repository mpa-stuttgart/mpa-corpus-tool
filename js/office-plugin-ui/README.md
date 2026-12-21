# @mpa/office-plugin-ui — the Office reader

The browser part of `mpa-office-plugin`: a reader for Word documents,
PowerPoint presentations and Excel workbooks, drawn by
[`@silurus/ooxml`](https://github.com/yukiyokotani/office-open-xml-viewer)
(Rust parser as WebAssembly, canvas renderer). Around the three engines it does
what the PDF reader does around its pages: go where a citation points, mark
what it rests on, search in the document, drag a selection into the chat as a
quote, download.

## What the analysis sees and what the reader draws

The two agree on slides and sheets and disagree on Word.

- **Slide and sheet** are the same in the reader as in the corpus
  (`office/slide`, `office/sheet`): a citation jumps there by number
  (`targetOf`), and what is currently visible the reader reports as that item.
- **A Word document** is split by the analysis at its headings
  (`office/section`), because a `.docx` has no pages — the pages here are the
  pagination of **this** reader and not an address anyone else finds. A
  section is therefore **found**: via the sentences the citation rests on
  (`focus.passages`), otherwise via its first words (`openingOf`), searched as
  progressively shorter word sequences (`probesFor`). A dragged selection
  quotes the section whose text contains it (`sectionOfQuote`), otherwise the
  file.

The position the reader reports is the page or slide under the line at 40 % of
the column height — the rule of the PDF reader. The engines report the topmost
one, and at the end of a deck the scroll is limited, so a quoted second-to-last
slide would otherwise appear under the name of the slide before it
(`engines.readingIndex`).

## What the build has to do (`vite.config.ts`)

- **Chunks under `ui/`.** Each format is its own chunk, loaded when a file of
  that kind is opened (`engines.ts`). Next to the module they would be at
  `/api/plugins/{id}/x.js`, and the core does not serve that.
- **WASM and render workers as files.** The library addresses them as
  `new URL(…, import.meta.url)`, and a Vite **library** build turns that into
  `data:` URIs, whatever `assetsInlineLimit` says — 2.6 MB of Base64 per
  parser. `ooxmlFiles` rewrites the address to `ui/ooxml/…` beforehand and puts
  the files there; `build.test.ts` checks that every file named is present.
- **No fonts from Google.** `useGoogleFonts: false`, explicitly: the holdings
  are confidential and the deployment is offline.

## What is missing

A selection in the Excel grid is a cell range and not a sentence; there is no
quoting there. And the highlighting has one color for everything — the library
takes it once at build time —, where the PDF reader distinguishes citation and
search hit.

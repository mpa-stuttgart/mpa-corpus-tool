# @mpa/image-plugin-ui — the UI of the image plugin

The browser part of `mpa-image-plugin`: a viewer that has the plugin draw an
image, shows the **platform's description** underneath and quotes the place
into the chat.

The smallest useful plugin UI there is — and precisely for that reason worth
reading. Whoever starts a new UI copies `js/pdf-plugin-ui` and deletes; whoever
wants to know what **has to remain** reads this package.

## What is different here from the PDF plugin

Two differences, and both are the point:

- **There is no locator.** An `mpa/page` has a page number, an `mpa/figure` a
  rectangle — an `image/picture` is the *whole file*. So there is no place to
  scroll to and none to name: `items.pictureLabel()` answers `undefined`, the
  manifest declares no `label` template, and `cite()` sends no `page`. An
  invented "p. 1" would end up in a citation that somebody looks up.
- **The description comes from the core, not from here.** `vision.describe`
  wrote it, `store.figure` projects it, `?text=1` reads it back. The plugin
  brings **no analysis of its own** — showing what someone else says about
  one's own item is exactly what the contract is for.

## Storing and analysing are two different things

An uploaded file is stored as soon as the upload returns: the bytes are with
the provider, `state` is `ready`, `/api/content/{id}` serves them. **No**
pipeline has to have run for that — and there does not even have to be a
plugin for the file type.

An *item* (`image/picture`) only comes into being once `image:extract` has
run, and a description only after that. A viewer that shows nothing until then
therefore reads like a lost upload — on exactly the screen whose job it is to
show the opposite. So until then this one shows the **file itself**
(`items.fileUrl`), with a line underneath that says what is still pending.

What is **missing** in this branch is just as deliberate: no zoom and no
quoting. Both address an item — a zoom step orders a drawing from the plugin, a
citation names something that has to be findable again later. And a format the
browser does not decode (TIFF, BMP) shows nothing here: that is what the
plugin's drawer is for, and it needs an item.

## What is shared and what is not

Unchanged from `js/pdf-plugin-ui`, where it is explained in detail:

| shared | how |
| --- | --- |
| `vue`, `vue-i18n` (and `pinia`, `vue-router`) | import map of the page, `external` in the build |
| Tailwind and the core's color tokens | convention, see `src/styles.css` |
| npm packages (`clsx`, `class-variance-authority`, `@lucide/vue`) | bundled as usual |
| **not** shared: components, stores and texts of the application | — |

Two Vues in one page are not a size problem but a correctness problem:
`inject` returns nothing, effects belong to the wrong scheduler, Pinia looks
uninstalled — and none of it reports itself. That is why the package has its
own small `Button` (`src/ui/`) and its own catalogue (`src/messages.ts`),
which is loaded via `useI18n` into a **local scope** of the core's i18n
instance.

## The build output lives in the Python package — and not in the repo

`npm run build --workspace @mpa/image-plugin-ui` writes to

    python/image-plugin/src/mpa_image_plugin/ui/module.js
    python/image-plugin/src/mpa_image_plugin/ui/styles.css

That is where it belongs, because that is what a plugin ships: a wheel, on a
machine without Node. It is **not** in the repo (a bundle in a diff cannot be
reviewed); it is built in the image (`deploy/Dockerfile.image-plugin`) and in
the development instance (`scripts/dev.sh`, in watch mode).

The local state can be stale. The first line of both outputs carries the hash
of the sources, `src/build.test.ts` recomputes it — and skips itself without a
build, because there is nothing to say about a file nobody has built.

Without a build the plugin is one **without** a browser module. The contract
allows that, `mpa_image_plugin/__init__.py` therefore checks it, and the core
draws it honestly: the plugin is in the list, its icon and its content type
come from the manifest, and no viewer offers itself.

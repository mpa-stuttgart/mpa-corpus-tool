# The shared runtime

Four files, each re-exporting one library, each an entry of the application's
build — and the import map in the page points the matching bare specifier at
it. A plugin's UI module is built by somebody else and loaded at runtime, so
its imports are resolved by the BROWSER and not by our build. Left alone it
would bring its own Vue.

**Two Vues in one page is not "slightly larger", it is broken.**
`provide`/`inject` is keyed on the runtime that created the app, so the host's
injections are invisible to the plugin's components; reactive effects belong to
whichever scheduler created them; pinia's "active instance" is a module-level
variable, so a plugin's store would look uninstalled; `vue-i18n`'s global and
the router's history are the same story. Every one of those failures looks like
a bug in the plugin.

**Why one file per library and not one file for all four.** `export * from` is
ambiguous when two of the starred modules export the same name: the ESM spec
excludes ambiguous names from the namespace, and importing one is a link-time
`SyntaxError`. Four packages that grow independently is exactly where that
collision arrives later, in somebody else's plugin, reading as "the requested
module does not provide an export named …". One file per library cannot
collide.

**Why not the UI kit as well.** These four are singletons — two copies are a
correctness bug. `@/components/ui/*` is a convenience, and exporting it now
would freeze an API surface nobody has needed yet. A plugin styles itself from
the host's CSS variables instead, which is what the theme is for. Stage 6 (PDF
as a plugin) is what will say which pieces are genuinely needed, from
experience rather than from guessing.

Each file re-exports wholesale rather than curating. This is not an API of
ours; it is the identity of somebody else's. Narrowing it would only mean a
plugin failing on an export that exists in the version it was built against.

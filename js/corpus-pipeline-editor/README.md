# @mpa/corpus-pipeline-editor

The editor for the corpus pipeline (`mpa-corpus-pipeline`): the graph on a
canvas, an inspector per step, the cost preview before activating — and the
run view next to it, which shows what a run has computed so far, where it is
stuck and what a step actually produced.

## Embedding

```ts
import {
    EDITOR_HOST, PipelineEditorView, RunsView, configure, editorMessages,
} from "@mpa/corpus-pipeline-editor";
import "@mpa/corpus-pipeline-editor/styles.css";

const host = {
    user,                 // ref to the signed-in user
    analysis,             // { status, watchAnalysis } — the live state
    models,               // () => model catalogue of the machine
    onDataStateChanged,   // optional: a run was adopted
};
configure(host);                // for the stores (no inject context)
app.provide(EDITOR_HOST, host); // for the components
```

The two views are components, not finished routes: path, name and above all
the **guards** belong to the host application. It decides who may open the
editor — a package that answered the question would answer it for all hosts.

The host application merges the texts (`editorMessages`) into its catalogue;
the namespaces `pipeline.*` and `runs.*` belong to the package alone.

## The look comes from the host application

No color scheme of its own. The components are built with Tailwind classes
over the host application's CSS variables: `--background`, `--foreground`,
`--card`, `--border`, `--muted-foreground`, `--primary`, `--ring`,
`--accent-blue`, `--desk`, `--panel-header`, `--seam` and `--pipeline-edge`
(the edge color of the graph UIs). A host that sets them gets an editor that
looks like the rest of its application.

**Important for the build**: Tailwind v4 generates its utilities at BUILD TIME
from what it reads. The host application must let it read this directory too;
in the web app that is this line of `js/app/src/index.css`:

```css
@source "../../corpus-pipeline-editor/src";
```

— otherwise the view arrives without a single class. That is not a slow error
but an invisible one.

The own copies of the controls (Button, Input, Dialog …) are deliberate:
shadcn building blocks are copied, not imported, and a shared UI package would
have rewritten every `@/components/ui/…` import of the host application to
save twelve files.

## Tests

```
npm test                     # in the package: auto layout, edge routing, run derivations, catalogues
npm test --workspaces        # from js/: all packages
```

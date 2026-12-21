/**
 * The pipeline editor and run monitor of the corpus pipeline.
 *
 * Two surfaces, mounted by the host application:
 *
 *   * the EDITOR — the graph on a canvas, one inspector per step, the cost
 *     preview before activating,
 *   * the RUNS view — what a run has computed so far, where it is stuck, what a
 *     step actually produced, and the review of the items a model was unsure
 *     about.
 *
 * Both speak the engine's HTTP routes; everything they cannot know about the
 * application around them — who is signed in, the live analysis state, the
 * model catalogue — arrives through `provideEditorHost` (see `host.ts`).
 *
 * Wiring in a host:
 *
 *     import { PipelineEditorView, RunsView, editorMessages,
 *              provideEditorHost, configure } from "@mpa/corpus-pipeline-editor";
 *     import "@mpa/corpus-pipeline-editor/styles.css";
 *
 *     const host = { user, analysis, models, onDataStateChanged };
 *     configure(host);                  // for the stores, which have no inject
 *     provideEditorHost(host);          // for the components
 *     { path: "/admin/pipelines", component: PipelineEditorView, beforeEnter: … }
 *
 * Views rather than ready-made routes: paths, names and above all the GUARDS
 * belong to the host. Who may open the editor is its decision, and a package
 * that answered it would be answering it for every host.
 *
 * The strings merge into the host's catalogue, the classes into its Tailwind
 * build (`@source`), the theme comes from its CSS variables — the package
 * brings no palette of its own.
 */
import { defineAsyncComponent } from "vue";

import de from "./i18n/de";
import enUS from "./i18n/en-US";

export { EDITOR_HOST, configure, provideEditorHost, useEditorHost } from "./host";
export type { EditorFileAddress, EditorHost, EditorItemAddress, EditorModel,
              EditorModels, EditorResultAddress, EditorUser, EditorDictation } from "./host";
/** The runs page's address for one stored result — the host builds the query
 *  with the same function the page reads it back with. */
export { resultLocation } from "./lib/runs";
export { usePipelineStore } from "./stores/pipelines";
export type { NodeParamSpec, NodeTypeSpec, PipelineNode } from "./stores/pipelines";
export { useRunsStore } from "./stores/runs";
export { useRunsStatusStore } from "./stores/runsStatus";
export { useNodeLabel } from "./lib/useNodeLabel";
export { groupModels } from "./lib/models";

/** The editor's strings, to merge into the host's catalogue. */
export const editorMessages = { "de": de, "en-US": enUS };

/**
 * The two views, lazily loaded: the canvas pulls VueFlow and elkjs behind it,
 * which an application that never opens the editor should not download.
 *
 * A bare loader, because these two go into a ROUTE, and a route component is
 * allowed to be one. What goes into a TEMPLATE may not — see below.
 */
export const PipelineEditorView = () =>
    import("./components/pipelines/PipelineView.vue");

export const RunsView = () => import("./components/runs/RunsView.vue");

/**
 * The analysis levels dialog — one list for the deployment, opened wherever
 * aspects are chosen: the host's projects page, and in the editor a node's
 * aspect card and the scope preview. Exported rather than drawn twice. Lazy
 * and a component, for the reason given at `FileItemsView` below.
 */
export const AspectLevelsDialog = defineAsyncComponent(
    () => import("./components/pipelines/AspectLevelsDialog.vue"));
/** Which words a level shows in which language — shared with the host's
 *  scope picker, so both name a level the same way. */
export { levelHint, levelName } from "./lib/levels";
export type { AspectLevelLabels, EditableLevel } from "./lib/levels";

/**
 * How ONE file was divided, and what the corpus holds about each piece — the
 * tree of its items with their text, their vectors and the steps that made
 * them.
 *
 * A corpus question rather than a pipeline one, and exported from here anyway:
 * the text, the vector and the trace it opens are all this package's routes and
 * this package's stores, and a second implementation in the host would be a
 * second place for the data state to be resolved. Lazy for the same reason as
 * the views above.
 *
 * A COMPONENT and not a loader, because this one is placed in a template, and
 * there a bare function is a FUNCTIONAL component: Vue calls it and renders
 * what comes back. What came back was the import promise, so the tab read
 * `[object Promise]` — no warning, no error, nothing that a type checker or a
 * build could see.
 */
export const FileItemsView = defineAsyncComponent(
    () => import("./components/items/FileItems.vue"));

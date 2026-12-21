import { inject, provide, type Component, type InjectionKey, type Ref } from "vue";

/**
 * What the editor needs from the application it is mounted in.
 *
 * Everything the editor does on its own — the canvas, the inspector, the run
 * ledger, the review dialog — it does through the engine's own HTTP routes
 * (`/api/admin/pipelines/…`, `/api/pipelines/…`). Four things it cannot know:
 * who is signed in, what the live analysis state is, which models the machine
 * offers, and who else in the host cares when a data state is adopted.
 *
 * They are handed over once, at application setup, and reached through
 * `useEditorHost()`. Deliberately an injection and not four imports: the host
 * owns those states (one auth store, ONE event stream), and a second copy
 * inside this package would be a second source of truth for "may I write here".
 */

/** The signed-in user, as far as the editor is concerned. */
export interface EditorUser {
    username?: string;
    /** May steer the machine — start, stop, adopt, decide, retry. The host
     *  says who: here the global admin and the admins of the group whose
     *  pipelines these are. */
    isAdmin?: boolean;
}

/** One model of the machine's catalogue (`GET /api/models`). */
export interface EditorModel {
    name: string;
    size_gb: number;
    loaded: boolean;
    hint?: string | null;
    capabilities: readonly string[];
    embedding: boolean;
    vision: boolean;
    /** A pipeline step names this model — pickers lead with it. */
    in_use?: boolean;
}

export interface EditorModels {
    models: Readonly<Ref<readonly EditorModel[]>>;
    /** Embeds text but cannot chat — the candidates for an embedding step. */
    embeddingModels: Readonly<Ref<readonly EditorModel[]>>;
    /** Can read images — the candidates for a description step. */
    visionModels: Readonly<Ref<readonly EditorModel[]>>;
    /** Models the catalogue holds and the installation's offer hides from a
     *  picker: a step naming one is not naming a missing model. */
    withheld?: Readonly<Ref<readonly string[]>>;
    defaultModel: Readonly<Ref<string>>;
    loading: Readonly<Ref<boolean>>;
    /** Truthy when the catalogue could not be fetched. The editor only says
     *  that the list is unavailable, never why — that is the host's screen. */
    error: Readonly<Ref<unknown>>;
    load: (force?: boolean) => Promise<unknown>;
}

/**
 * The live analysis state, as far as the editor reads it: which step the
 * scheduler currently has in hand. Everything else in the host's status payload
 * is the host's business.
 *
 * The lane was called `vlm` while there were two of them and one was named
 * after a kind of model. There is one, because what the scheduler picks is a
 * STEP — and the editor, which draws steps, was the reader that noticed: it
 * read `vlm.step` out of a payload that had stopped carrying one and drew no
 * node as running, with nothing anywhere saying so.
 */
export interface AnalysisState {
    worker?: {
        step?: string | null;
        busy?: boolean;
        /** The pipeline the worker is on, by name — what lets a canvas scope
         *  "running" to ITS graph instead of pulsing for a same-named step
         *  somewhere else. */
        config?: string | null;
    } | null;
}

/** One message of the host's analysis stream. Shape is the engine's route's;
 *  the editor's store knows how to read it. */
export type AnalysisMessage = Record<string, unknown>;

export interface EditorHost {
    /** The signed-in user. The editor only asks whether it may write. */
    user: Readonly<Ref<EditorUser | undefined>>;
    /**
     * The live analysis state and the way to keep it flowing. The host owns the
     * event stream (one per browser tab, counted across every view that
     * watches); `watchAnalysis()` joins it and returns the way out again.
     */
    analysis: {
        status: Readonly<Ref<AnalysisState | undefined>>;
        /** Join the stream; the returned function leaves it again. The callback
         *  receives every message — the canvas animates from the per-node
         *  progress the host's header counts from. */
        watchAnalysis: (onMessage?: (data: AnalysisMessage) => void) => () => void;
    };
    /** The machine's model catalogue, as the pickers offer it. */
    models: () => EditorModels;
    /**
     * A run was adopted — whatever else in the host retrieves against a data
     * state should reload. Optional: a host without a second view of the states
     * needs nothing here.
     */
    onDataStateChanged?: () => void;
    /**
     * Show one stored RESULT where the host shows runs — the item's way
     * through the pipeline, under the step it is read from.
     *
     * The editor knows the address of a result and nothing about the page that
     * renders it. The runs view IS such a page, but it is a view this package
     * exports and not a route it owns, so which address bar it lives at is the
     * host's answer. `resultQuery()` builds the query the runs view reads, so
     * both ends spell the address once. Optional for the same reason
     * `onDataStateChanged` is — a host with nowhere to open one simply does
     * not offer the button.
     */
    openResult?: (result: EditorResultAddress) => void;
    /**
     * Show one item where the host shows a file's DIVISION — the piece
     * revealed in the tree it belongs to, its ancestors opened above it.
     *
     * There was a second door beside this one, `openItem`, leading to the
     * REPORT at the place the item sits — where you go to READ it. It is gone
     * (2026-08-29): the only surface that offered it is the division of a
     * file, which is open because somebody is reading what the analysis made
     * of that file, and the answer to "show me this one" there is the same
     * page, one file along. A hook nothing calls is not the small version of
     * the feature.
     *
     * Optional like the other one, and needs the project as well: which file a
     * neighbour is in is answered by an id, which page draws that file's tree
     * is not.
     */
    revealItem?: (item: EditorItemAddress) => void;
    /**
     * Where a FILE is opened in this application, as an address a link can
     * carry — the file in its project, in the viewer its type has. A run's
     * error lists offer it on every row that names a file: the raw content
     * door (`lib/runs.fileHref`) shows a PDF and downloads anything else, and
     * "open the file" has to work for every type there is (2026-11-03).
     *
     * An href rather than a call, so it opens beside the run (a new tab) and
     * the run stays where it was. Optional: without it, or for a file with no
     * project (a chat upload), the raw door stands in.
     */
    fileLink?: (file: EditorFileAddress) => string | null;
    /**
     * The microphone beside a prompt box: the host's dictation, transcribed in
     * the house. Optional: without it, or while the deploy has no
     * transcription service (the button then draws nothing), a prompt is typed.
     */
    dictation?: EditorDictation;
}

/**
 * Dictation as the host offers it to a written field. The button records and
 * transcribes and emits each settled slice as `text`; `v-model:active` is
 * true while it records or sends, `v-model:error` carries what went wrong,
 * already in words. `append` joins those words to the field the way every
 * field of the host joins them, so the spacing is spelled once.
 */
export interface EditorDictation {
    button: Component;
    append: (current: string, words: string) => string;
}

/** A file as the host opens it: by id, in the project that holds it. */
export interface EditorFileAddress {
    file_id: number;
    project_id: number;
}

/** Where one item lives: the file, and the item inside it. `filename` travels
 *  with it because a host may address a report by name — resolving it a
 *  second time would be a second answer to which file this is. */
export interface EditorItemAddress {
    file_id: number;
    filename: string;
    item_type: string;
    item_id: number;
    /** The project the file sits in: the tree an item is revealed in is a
     *  project's, and which one that is cannot be looked up by the page that
     *  receives the address. */
    project_id?: number | null;
}

/** Where one stored result lives.
 *
 *  Four parts, and the step is one of them: a result is a (step, item) pair,
 *  not an item on its own. The same page has a result for the divider, for the
 *  reader and for the description, and which one is being read decides what
 *  the panel is a sub-page OF. */
export interface EditorResultAddress {
    pipeline_id: number;
    /** The version. Omitted asks for whichever one the runs page opens on —
     *  what a caller looking at the live corpus means. */
    run_id?: number | null;
    node_id: string;
    /** What `step_results.target_kind` holds — the discriminator, which for
     *  the three built-ins is not the type id. */
    target_kind: string;
    target_id: number;
}

/**
 * The injection key. Exported so a host can `app.provide(EDITOR_HOST, host)` at
 * application level, where there is no component setup to call
 * `provideEditorHost()` in.
 */
export const EDITOR_HOST: InjectionKey<EditorHost> = Symbol("corpus-editor-host");

export function provideEditorHost(host: EditorHost): void {
    provide(EDITOR_HOST, host);
}

/**
 * The host, from inside a component. Fails loudly rather than degrading: an
 * editor that silently believes nobody is signed in would hide every write
 * button and look like a permissions problem.
 */
export function useEditorHost(): EditorHost {
    const host = inject(EDITOR_HOST, null);
    if (!host) {
        throw new Error(
            "@mpa/corpus-pipeline-editor: no host provided — call " +
            "provideEditorHost() in the application's setup",
        );
    }
    return host;
}

/**
 * The host outside a component tree — the run store adopts a data state and has
 * to tell the rest of the application. Registered once by `provideEditorHost`'s
 * caller (see `configure`), because a pinia store has no injection context.
 */
let ambient: EditorHost | null = null;

export function configure(host: EditorHost): void {
    ambient = host;
}

export function editorHost(): EditorHost | null {
    return ambient;
}

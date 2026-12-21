import { useSearchStore } from "@/stores/search";
import { useUiStore } from "@/stores/ui";
import type { ColumnId } from "@/stores/workbench";
import type { TourAnchor } from "./anchors";

/**
 * The catalogue: which tours exist, what they point at, in what order.
 *
 * The rules this file obeys are written down in `docs/develop/guided-tours.md`.
 * The two that decide what a step may look like:
 *
 * - **A tour explains the way, not the thing.** Where a surface already has a
 *   help of its own — the query language, the run legend, the editor's `?` —
 *   the step points AT it and does not restate it. Two explanations of one
 *   thing drift, and the one nobody maintains is the one people read.
 * - **No text in here.** A step names an i18n key; both catalogues carry it
 *   (`tours.test.ts` is the guard). The key is a NAME, not a number, so that
 *   reordering a tour does not silently reshuffle its prose.
 */

/** Every tour there is. The catalogue below is the authority; this type is what
 *  the rest of the application is allowed to ask for. */
export type TourId =
    | "welcome" | "sources" | "query"
    | "agent" | "agent-answer"
    | "document" | "quotes" | "settings"
    | "runs-watch" | "runs-operate" | "projects" | "pipeline-editor"
    | "compare" | "eval";

/**
 * Where a tour belongs — read by the help menu to fill its "Here" group.
 *
 * - `app`: about the application as a whole, offered everywhere.
 * - `column`: about one workbench column, offered while that column stands.
 * - `route`: about a whole page, offered while it is open.
 */
export type TourScope =
    | { kind: "app" }
    | { kind: "column"; column: ColumnId }
    | { kind: "route"; routes: string[] };

export interface TourStep {
    /** Names the two i18n keys: `tours.<tour>.step.<key>.title` and `.body`. */
    key: string;
    /** What the step points at. Absent = a step with nothing to point at, shown
     *  in the middle of the screen — the welcome tour promises two things it
     *  cannot show yet, and that is its job (see the doc). */
    anchor?: TourAnchor;
    /**
     * What to do when the anchor is not on the page.
     *
     * `drop` (the default) is the house rule: a missing anchor loses its step,
     * it never aborts the tour. `float` keeps the step and shows it centred —
     * for the handful whose SUBJECT is the point even before the thing exists
     * ("this is what an answer looks like", on a conversation that has not had
     * one yet). A tour that dropped those would be four steps of controls and
     * nothing about the work.
     */
    whenMissing?: "drop" | "float";
}

export interface Tour {
    id: TourId;
    /**
     * Put the surface into the state the tour is about, before it starts.
     *
     * Allowed to touch a store — open a column, unfold a row of filters,
     * switch a mode — and nothing else: never something that leaves the
     * house, never something that discards. It runs once, ahead of
     * `awaitAnchor` and ahead of any step, which is what keeps the step
     * numbering honest (see driver.ts).
     */
    before?: () => void;
    /**
     * An anchor the tour will not start without, waited for briefly.
     *
     * A tour that opens on a surface still loading resolves its steps against
     * a skeleton and drops the ones that matter. This is for the tours that
     * start from a MOUNT rather than from a gesture — by the time somebody
     * clicks, the list they clicked in is there; on a cold load it is not.
     */
    awaitAnchor?: TourAnchor;
    /**
     * Raised only when a surface changed enough that the old tour would be
     * WRONG — never for an edited sentence. Raising it shows the tour again to
     * everyone who has already seen it, so it is a decision with a log entry,
     * not a side effect of a commit.
     */
    version: number;
    scope: TourScope;
    /** 1 the way in, 2 the neighbouring surfaces, 3 the admin surfaces. Groups
     *  the "Everything" list in the help menu. */
    tier: 1 | 2 | 3;
    /** Offered only to an admin. */
    admin?: boolean;
    /** Offered only to whoever may compare in the group (2026-12-14). */
    comparer?: boolean;
    /**
     * Where this tour's words live, when they are not in the app's own
     * `tours.<id>` group.
     *
     * The pipeline editor is a package with its own catalogue, and that
     * catalogue is merged over the app's at the TOP level (i18n/messages.ts) —
     * so a `tours` group in it would not add to this one, it would replace it.
     * Its tours therefore speak from under a key the package already owns.
     * Which is the arrangement the whole package has: it exports what it knows
     * and the host decides where it goes.
     */
    keyBase?: string;
    steps: TourStep[];
}

/**
 * T1 — the overview.
 *
 * Five steps, and every one of them points at something on the screen. It got
 * there by losing three (2026-09-07), and the three came off for the
 * same reason:
 *
 * - The composer's controls. On a first visit the agent column is closed,
 *   so the step had nothing to point at and arrived as a centred box
 *   describing controls the reader could not see — a promise where a
 *   demonstration belonged. They are steps of the AGENT tour now, which runs
 *   with the composer on screen.
 * - The file column. Same box, same reason: until a citation opens one it has
 *   no place in the row. What it was trying to say — that a report opens
 *   beside the list — is now said where it can be shown, on a row of the list
 *   itself, together with the thing the step never mentioned at all: that the
 *   chevron opens a project and shows every file in it.
 * - The analysis. Watching the pipeline work is not what somebody opening this
 *   tool for the first time came to do; it is machinery, and a first look that
 *   spends a step on it says the machinery is the point. The runs page has
 *   tours of its own, and the dot on the rail button is what fetches anybody
 *   who wants them.
 *
 * The rule they all failed is worth keeping: an overview earns its steps by
 * pointing, not by promising.
 */
const welcome: Tour = {
    id: "welcome",
    version: 1,
    scope: { kind: "app" },
    tier: 1,
    // It opens on a cold load, so it waits for the holdings to arrive: the
    // step about opening a report is the one that would be dropped, and it is
    // the step that says what this tool is for.
    awaitAnchor: "sources.hit",
    steps: [
        { key: "rail", anchor: "rail" },
        { key: "sources", anchor: "column.sources" },
        { key: "open", anchor: "sources.hit" },
        // Gone while the agent column stands — then the column itself is the
        // answer and the button has nothing to say.
        { key: "agent", anchor: "rail.agent", whenMissing: "float" },
        { key: "help", anchor: "rail.help" },
    ],
};

/**
 * T2 — searching the holdings.
 *
 * Step `mode` points at the query-language toggle and stops there: what the
 * operators are is `QueryHelp`'s, and it is one click away.
 */
const sources: Tour = {
    id: "sources",
    version: 1,
    scope: { kind: "column", column: "sources" },
    tier: 1,
    steps: [
        { key: "search", anchor: "sources.search" },
        // Absent on a narrow viewport, where there is only the simple field.
        { key: "mode", anchor: "sources.mode" },
        // Absent in query mode: there the filters are blocks in the field.
        { key: "filters", anchor: "sources.filters" },
        { key: "sort", anchor: "sources.sort" },
        { key: "hit", anchor: "sources.hit", whenMissing: "float" },
        { key: "open", anchor: "sources.hit", whenMissing: "float" },
        // And its opposite: the hand-off button hides once the agent is live.
        { key: "handover", anchor: "sources.handover" },
    ],
};

/**
 * T3 — researching with the agent.
 *
 * Everything you can do BEFORE asking, and nothing else: the column this opens
 * on is empty, and steps about citations, search paths and an action bar
 * floated over it as centred boxes describing things that were not there. That
 * is the fault T1 lost three steps to on the same day, and the same rule — a
 * tour earns its steps by pointing, not by promising.
 *
 * What was in here is now {@link agentAnswer}, which waits for a turn to be
 * over and then explains the whole of what that turn left on the screen.
 */
const agent: Tour = {
    id: "agent",
    version: 3,
    scope: { kind: "column", column: "agent" },
    tier: 1,
    steps: [
        { key: "prompt", anchor: "agent.composer" },
        { key: "model", anchor: "agent.model" },
        { key: "attach", anchor: "agent.attach" },
        // Signed out there is no history button, so this drops. The ordinary
        // rule, and better than a centred box promising one.
        { key: "history", anchor: "rail.history" },
    ],
};

/**
 * T3b — what came back.
 *
 * Everything a finished turn has put on the screen and nothing before it: the
 * rows the agent worked in, the answer under them, what can be done with it,
 * and the finds that arrived in the holdings column on the way.
 *
 * The first two of those were once a tour of their own that ran WHILE the
 * research did — the single exception to "nothing starts while an answer is
 * streaming", built on 2026-09-07 and withdrawn the same day. It read
 * well in the plan and badly on the screen: whatever it explains, a tour that
 * opens over work in progress takes the screen from the work. So the
 * explanations stayed and the moment moved. Only "you can interject while it
 * runs" went with it, being the one sentence that is untrue by the time this
 * tour can run.
 *
 * Two tours (this and {@link agent}) rather than one, because the anchors
 * resolve ONCE at the start: steps that only become true later would have to
 * be counted or dropped at the moment the tour opens, and "1 of 8" would be a
 * lie about what is still coming either way.
 */
const agentAnswer: Tour = {
    id: "agent-answer",
    version: 3,
    scope: { kind: "column", column: "agent" },
    tier: 1,
    awaitAnchor: "agent.answer",
    // Down the screen, then to the left — the order somebody reading a
    // finished turn goes in anyway.
    steps: [
        { key: "steps", anchor: "agent.steps" },
        { key: "answer", anchor: "agent.answer" },
        { key: "actions", anchor: "agent.actions" },
        // The holdings column IS the other half of the answer. The COLUMN, not
        // its list: the list may still be showing the whole holdings, and what
        // is being pointed at is the place, which does not move.
        { key: "finds", anchor: "column.sources" },
    ],
};

/**
 * T2a — the advanced search.
 *
 * A tour about the OTHER shape of the same line, so it starts by putting the
 * line into that shape: `before()` switches the search over. Simple → advanced
 * is the safe direction — the query travels across and nothing is dropped,
 * which is exactly why the reverse switch asks first. Without it the tour would
 * be a menu entry that does nothing whenever somebody is in the simple field,
 * which is most of the time.
 *
 * It points at the `?` on the field and stops there. What the operators are is
 * `QueryHelp`'s, it is one click away, and a tour reciting them would be a
 * second copy of a list that changes whenever the data state does.
 */
const query: Tour = {
    id: "query",
    version: 1,
    scope: { kind: "column", column: "sources" },
    tier: 2,
    before: () => useSearchStore().setMode("advanced"),
    awaitAnchor: "query.help",
    steps: [
        { key: "field", anchor: "sources.search" },
        { key: "help", anchor: "query.help" },
        // These two are one slot in two states: examples while the line is
        // empty, the reading of the query once there is one. Whichever is on
        // screen shows; the other drops, which is the ordinary rule.
        { key: "examples", anchor: "query.examples" },
        { key: "notes", anchor: "query.notes" },
        { key: "raw", anchor: "query.raw" },
        { key: "back", anchor: "sources.mode" },
    ],
};

/**
 * T4 — the file column.
 *
 * Four steps, all pointing at the same box, and that is the point rather than
 * a shortcut: what is INSIDE the box belongs to whichever plugin claims the
 * file type, and the host does not reach in there (docs/develop/guided-tours.md,
 * section 7, point 4). So the tour says what the column is, what puts things
 * in it, and where its limits are — and stops at the edge. A reader is
 * operated by reading and turning pages; that needs no instructions, and the
 * instructions would be in the wrong place.
 */
const documentTour: Tour = {
    id: "document",
    version: 1,
    scope: { kind: "column", column: "document" },
    tier: 2,
    steps: [
        { key: "plugin", anchor: "column.document" },
        { key: "citation", anchor: "column.document" },
        { key: "scans", anchor: "column.document" },
        { key: "quotes", anchor: "column.document" },
    ],
};

/**
 * T5 — quoting by dragging.
 *
 * Offered from the help menu only. It used to start after the first click on
 * the pill over a selection; the pill went on 2026-09-26, and a tour that
 * opened on a live selection would take the focus and swallow the very gesture
 * it explains. So it says what a dragged selection becomes — the half nobody
 * discovers — and where it can be trimmed and followed back.
 */
const quotes: Tour = {
    id: "quotes",
    version: 1,
    scope: { kind: "column", column: "document" },
    tier: 2,
    steps: [
        { key: "drag", anchor: "column.document" },
        { key: "trim", anchor: "agent.composer", whenMissing: "float" },
        { key: "back", anchor: "agent.answer", whenMissing: "float" },
    ],
};

/**
 * T9 — the settings.
 *
 * The only tour with no automatic trigger: a dialog somebody opened is a
 * dialog they came to for something, and a tour that starts over it takes the
 * screen from a person mid-errand. From the help menu it opens the dialog
 * itself (`before`), which is also what makes `?tour=settings` work as a link
 * somebody can put in an email.
 */
const settings: Tour = {
    id: "settings",
    version: 1,
    scope: { kind: "app" },
    tier: 2,
    before: () => useUiStore().openSettings(),
    awaitAnchor: "settings.tours",
    steps: [
        // Absent while the deployment has no adopted run to choose between.
        { key: "dataState", anchor: "settings.dataState" },
        { key: "llm", anchor: "settings.llm" },
        { key: "tours", anchor: "settings.tours" },
    ],
};

/**
 * T10 — watching the machine work.
 *
 * Its own tour rather than the steering one with half the steps greyed out:
 * watching is not an admin privilege here, and a tour whose second half is
 * about controls the reader cannot see is a tour about being locked out.
 */
const runsWatch: Tour = {
    id: "runs-watch",
    version: 1,
    scope: { kind: "route", routes: ["runs"] },
    tier: 3,
    keyBase: "runs.tour.watch",
    awaitAnchor: "runs.canvas",
    steps: [
        { key: "canvas", anchor: "runs.canvas" },
        { key: "strip", anchor: "runs.strip" },
        { key: "legend", anchor: "runs.legend" },
        { key: "dataflow", anchor: "runs.dataflow" },
        // Only there when something is actually waiting for a person.
        { key: "reviews", anchor: "runs.reviews" },
    ],
};

/**
 * T13 — steering the runs. Admin, and every one of its anchors is a control
 * that is simply not rendered for anybody else, so the tour would be empty
 * rather than wrong — the flag is what keeps it out of their menu as well.
 */
const runsOperate: Tour = {
    id: "runs-operate",
    version: 1,
    scope: { kind: "route", routes: ["runs"] },
    tier: 3,
    admin: true,
    keyBase: "runs.tour.operate",
    awaitAnchor: "runs.canvas",
    steps: [
        { key: "pause", anchor: "runs.pause" },
        { key: "models", anchor: "runs.models" },
        { key: "address", anchor: "runs.canvas" },
        { key: "failure", anchor: "runs.canvas" },
        { key: "reviews", anchor: "runs.reviews" },
        { key: "recompute", anchor: "runs.canvas" },
        { key: "dataset", anchor: "runs.canvas" },
    ],
};

/** T11 — the corpus: projects, their files, and what the analysis made of them. */
const projects: Tour = {
    id: "projects",
    version: 1,
    scope: { kind: "route", routes: ["projects"] },
    tier: 3,
    admin: true,
    awaitAnchor: "projects.list",
    steps: [
        { key: "list", anchor: "projects.list" },
        // Both appear only once something is picked out, which is the order a
        // person goes through the page in anyway.
        { key: "tree", anchor: "projects.tree" },
        { key: "file", anchor: "projects.file" },
        { key: "division", anchor: "projects.file" },
        { key: "recompute", anchor: "projects.file" },
        { key: "analysis", anchor: "projects.analysis" },
    ],
};

/**
 * T12 — the analysis pipeline.
 *
 * It shows the WAY through the editor and not what `EditorHelp` already draws
 * — cards, ports, edges, badges, the path a line takes. Step two points at
 * that popover and stops.
 */
const pipelineEditor: Tour = {
    id: "pipeline-editor",
    version: 1,
    scope: { kind: "route", routes: ["admin-pipelines"] },
    tier: 3,
    admin: true,
    keyBase: "pipeline.tour",
    awaitAnchor: "editor.palette",
    steps: [
        { key: "palette", anchor: "editor.palette" },
        { key: "help", anchor: "editor.help" },
        // Only there once a card is selected.
        { key: "inspector", anchor: "editor.inspector" },
        { key: "version", anchor: "editor.start" },
        { key: "cost", anchor: "editor.cost" },
        { key: "dataset", anchor: "editor.dataset" },
    ],
};

/**
 * T15 — the comparison tool, twice.
 *
 * Two tours because they are two ways of working, one question mark because
 * the tool is one: both pages offer both, with the one you are standing on
 * first. Asking the same question of four configurations at once, or asking a
 * whole catalogue of them overnight, are not two halves of one explanation.
 */
const compare: Tour = {
    id: "compare",
    version: 1,
    scope: { kind: "route", routes: ["compare", "compare-run"] },
    tier: 3,
    comparer: true,
    awaitAnchor: "compare.columns",
    steps: [
        { key: "composer", anchor: "compare.composer" },
        { key: "columns", anchor: "compare.columns" },
        { key: "state", anchor: "compare.columns" },
        { key: "followup", anchor: "compare.columns" },
    ],
};

const evalLab: Tour = {
    id: "eval",
    version: 1,
    scope: { kind: "route", routes: ["compare-catalogs", "compare-catalog-run", "compare-catalog-plan"] },
    tier: 3,
    admin: true,
    awaitAnchor: "eval.catalogs",
    steps: [
        { key: "catalogs", anchor: "eval.catalogs" },
        { key: "plan", anchor: "eval.catalogs" },
        { key: "overnight", anchor: "eval.runs" },
        { key: "accept", anchor: "eval.runs" },
    ],
};

/** Every tour, in the order the help menu lists them. */
export const TOURS: Tour[] = [
    welcome, sources, query, agent, agentAnswer,
    documentTour, quotes, settings,
    projects, pipelineEditor, runsWatch, runsOperate, compare, evalLab,
];

/**
 * The i18n key for one of a tour's texts. Every reader of a tour's words goes
 * through here, so a package that keeps its own catalogue needs to say so in
 * one place (`keyBase`) rather than at each call.
 */
export function tourKey(tour: Tour, suffix: string): string {
    return `${tour.keyBase ?? `tours.${tour.id}`}.${suffix}`;
}

export const TOURS_BY_ID: Record<TourId, Tour> = Object.fromEntries(
    TOURS.map((tour) => [tour.id, tour]),
) as Record<TourId, Tour>;

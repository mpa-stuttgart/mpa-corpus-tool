/**
 * Where a tour is allowed to point.
 *
 * A guided tour is the one thing in this application that reaches ACROSS
 * components: it names a control in the sources column while standing in the
 * rail. Written as a query in the tour catalogue, that coupling is invisible —
 * a class renamed three files away breaks a step nobody runs until a new
 * person opens the tool, and it breaks it silently (driver.js simply finds
 * nothing).
 *
 * So the anchors are DECLARED, once, here. A step names an anchor, this table
 * turns the name into a selector, and `tours.test.ts` checks that every name
 * in the table is actually in a template — the same arrangement the house
 * already uses for `data-column`.
 *
 * Two kinds of entry:
 *
 * - Most are `[data-tour="<name>"]`: an attribute that exists FOR the tour,
 *   sitting on the element the step is about. It says in the markup that
 *   something points here, which is the whole point of naming it.
 * - A few reuse an attribute the house already has (`data-column`). Adding a
 *   second name to an element that already carries an unambiguous one would
 *   be two names for one thing, and the older name is the one the rest of the
 *   application reads.
 *
 * Never `[data-rail]`: a collapsed workbench column carries it too
 * (WorkbenchColumn.vue), so it does not identify the navigation rail.
 */

/** The anchors, name → selector. Grouped by the surface they live on. */
export const TOUR_ANCHORS = {
    // The navigation rail — app chrome, present on every route.
    "rail": '[data-tour="rail"]',
    "rail.agent": '[data-tour="rail.agent"]',
    "rail.history": '[data-tour="rail.history"]',
    "rail.help": '[data-tour="rail.help"]',

    // A whole workbench column, by the name the layout already gives it.
    "column.sources": '[data-column="sources"]',
    "column.document": '[data-column="document"]',

    // The holdings browser.
    "sources.search": '[data-tour="sources.search"]',
    "sources.mode": '[data-tour="sources.mode"]',
    "sources.filters": '[data-tour="sources.filters"]',
    "sources.sort": '[data-tour="sources.sort"]',
    "sources.hit": '[data-tour="sources.hit"]',
    "sources.handover": '[data-tour="sources.handover"]',

    // The advanced search — the same line, in its other shape. The field
    // itself is `sources.search`: it IS the same control.
    "query.help": '[data-tour="query.help"]',
    "query.raw": '[data-tour="query.raw"]',
    "query.notes": '[data-tour="query.notes"]',
    "query.examples": '[data-tour="query.examples"]',

    // The settings dialog.
    "settings.llm": '[data-tour="settings.llm"]',
    "settings.dataState": '[data-tour="settings.dataState"]',
    "settings.tours": '[data-tour="settings.tours"]',

    // The corpus page.
    "projects.list": '[data-tour="projects.list"]',
    "projects.tree": '[data-tour="projects.tree"]',
    "projects.file": '[data-tour="projects.file"]',
    "projects.analysis": '[data-tour="projects.analysis"]',

    // The run view and the pipeline editor. Both belong to
    // @mpa/corpus-pipeline-editor: the anchors are declared here, with every
    // other anchor, and the words are in the package's own catalogue (see
    // Tour.keyBase). The package exports views and knows nothing of routes;
    // the same direction holds for what points at it.
    "runs.canvas": '[data-tour="runs.canvas"]',
    "runs.strip": '[data-tour="runs.strip"]',
    "runs.legend": '[data-tour="runs.legend"]',
    "runs.dataflow": '[data-tour="runs.dataflow"]',
    "runs.reviews": '[data-tour="runs.reviews"]',
    "runs.pause": '[data-tour="runs.pause"]',
    "runs.models": '[data-tour="runs.models"]',
    "editor.palette": '[data-tour="editor.palette"]',
    "editor.inspector": '[data-tour="editor.inspector"]',
    "editor.help": '[data-tour="editor.help"]',
    "editor.cost": '[data-tour="editor.cost"]',
    "editor.start": '[data-tour="editor.start"]',
    "editor.dataset": '[data-tour="editor.dataset"]',

    // The comparison tool, in its two working modes.
    "compare.composer": '[data-tour="compare.composer"]',
    "compare.columns": '[data-tour="compare.columns"]',
    "eval.catalogs": '[data-tour="eval.catalogs"]',
    "eval.runs": '[data-tour="eval.runs"]',

    // The agent column: composer, and what an answer is made of.
    "agent.composer": '[data-tour="agent.composer"]',
    "agent.model": '[data-tour="agent.model"]',
    "agent.attach": '[data-tour="agent.attach"]',
    "agent.answer": '[data-tour="agent.answer"]',
    "agent.steps": '[data-tour="agent.steps"]',
    "agent.actions": '[data-tour="agent.actions"]',
} as const;

export type TourAnchor = keyof typeof TOUR_ANCHORS;

/**
 * The element a step points at, or `null` while it is not on the page.
 *
 * The FIRST match wins, which is deliberate: `agent.answer` sits on every
 * answer in the conversation, and the step is about the earliest one — the
 * reader is being shown what an answer looks like, not a particular answer.
 */
export function resolveAnchor(anchor: TourAnchor): HTMLElement | null {
    return document.querySelector<HTMLElement>(TOUR_ANCHORS[anchor]);
}

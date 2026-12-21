import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createPinia, setActivePinia, type Pinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createSSRApp, h, reactive, type Component } from "vue";
import { renderToString } from "vue/server-renderer";
import { i18n } from "@/i18n";
import { TooltipProvider } from "@/components/ui/tooltip";
import AgentToolStep from "@/components/agent/AgentToolStep.vue";
import SwarmColumn from "@/components/swarm/SwarmColumn.vue";
import SwarmSources from "@/components/swarm/SwarmSources.vue";
import SwarmWorkerList from "@/components/swarm/SwarmWorkerList.vue";
import SwarmWorkerView from "@/components/swarm/SwarmWorkerView.vue";
import { applyPhase, type PhaseEvent } from "@/lib/agentStream";
import { agentPayload, rebuildSteps } from "@/composables/useAgent";
import { SWARM_CONTROL, type SwarmControlHost } from "@/lib/swarmControl";
import { swarmNumbering } from "@/lib/swarmWorker";
import { useSwarmStore } from "@/stores/swarm";
import type { AgentMessage, SubagentEntry, SwarmFind, ToolStep } from "@/composables/useAgent";

/**
 * A worker looks like the agent (2026-10-15: "The swarm UI needs to
 * be aligned more with the regular UI of an agent" — "A worker looks like
 * the agent"). A worker's work is drawn with the chat's own components —
 * reasoning rows, tool rows with their hits, its answer through the answer
 * renderer with citation pills — and where it took stock as a settled row;
 * the workers are a list of rows in the chat's step style, the swarm's finds
 * the sources list of an answer, and the tree, the colour per worker, the
 * strip, the lanes and the journal are gone. Watched, never steered
 * (2026-11-29): no box, no stop, no question, no merge button.
 * Rendered server-side, as every surface test here: there is no DOM.
 */

const COMPONENTS = fileURLToPath(new URL(".", import.meta.url));
const SRC = join(COMPONENTS, "..");
const read = (...parts: string[]) => readFileSync(join(COMPONENTS, ...parts), "utf8");
const template = (source: string) => source.slice(source.indexOf("<template>"));

// The settings store toggles the dark class on the document the moment it
// is created, and there is no document in this suite.
if (typeof document === "undefined") {
    (globalThis as { document?: unknown }).document = {
        documentElement: { classList: { toggle() {} } },
        activeElement: null,
    };
}

let pinia: Pinia;
beforeEach(() => {
    pinia = createPinia();
    setActivePinia(pinia);
});
afterEach(() => {
    i18n.global.locale.value = "de";
    vi.unstubAllGlobals();
});

async function render(component: Component, props: Record<string, unknown>,
                      host?: SwarmControlHost): Promise<string> {
    const app = createSSRApp({
        render: () => h(TooltipProvider, null, () => h(component, props)),
    });
    app.use(i18n);
    app.use(pinia);
    if (host) app.provide(SWARM_CONTROL, host);
    return renderToString(app);
}

type Ev = Omit<PhaseEvent, "type">;

const page = (id: number): SwarmFind => ({
    key: `1:mpa/page:${id}`, file: "752329.pdf", place: `S. ${id}`, matches: ["Zugversuch"],
    file_id: 1, file_version: 1, item_type: "mpa/page", item_id: id, locator: { page_no: id },
});

/** A turn whose swarm ran as the stream tells it: worker 0 says why, searches,
 *  reads, reports and answers citing what it found; worker 1 takes stock. */
function recorded(): { msg: AgentMessage; feed: (...evs: Ev[]) => void } {
    const msg = reactive<AgentMessage>({ role: "agent", id: "m", steps: [], status: "streaming",
                                         sources: [] }) as AgentMessage;
    const timer = new Map<number, number>();
    const feed = (...evs: Ev[]) => {
        for (const ev of evs) applyPhase(msg, { type: "phase", ...ev } as PhaseEvent, timer);
    };
    feed({ node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
         { node: "swarm", status: "active", round: 1, workers: 2, worker_model: "m" },
         { node: "subagent", status: "active", round: 1, index: 0, task: "Zugfestigkeit 752329" },
         { node: "subagent", status: "active", round: 1, index: 1, task: "Härte 752329" },
         { node: "subagent", status: "progress", round: 1, index: 0, step: 1, sources: 0 },
         { node: "subagent", status: "thought", round: 1, index: 0, step: 1,
           text: "Zuerst die Zugversuche suchen." },
         { node: "subagent", status: "progress", round: 1, index: 0, step: 1, tool: "search",
           detail: "Zugversuch Rm", raw_args: { query: "Zugversuch Rm" }, sources: 0 },
         { node: "subagent", status: "found", round: 1, index: 0, step: 1, finds: [page(4)] },
         { node: "subagent", status: "outcome", round: 1, index: 0, step: 1, tool: "search",
           count: 1, fresh: 1, more: 0, hits: [{ ...page(4), snippet: "Rm = 510 MPa" }] },
         { node: "subagent", status: "progress", round: 1, index: 0, step: 2, sources: 1 },
         { node: "subagent", status: "report", round: 1, index: 0, step: 2, n: 1,
           text: "BISHER: Rm gefunden" },
         { node: "subagent", status: "stand", round: 1, index: 1, step: 12, sources: 0,
           text: "BISHER: nichts\nOFFEN: Härte\nWEITER: nichts" });
    return { msg, feed };
}

const delegateOf = (msg: AgentMessage) => msg.steps.find((s) => s.kind === "tool") as ToolStep;
const workersOf = (msg: AgentMessage) => delegateOf(msg).subagents as SubagentEntry[];

describe("a worker's work is drawn like a turn of the chat", () => {
    it("with the chat's reasoning rows and tool rows, its hits counted", async () => {
        const { msg } = recorded();
        const [w] = workersOf(msg);
        const html = await render(SwarmWorkerView, {
            w, numbers: swarmNumbering(workersOf(msg), undefined) });
        // AgentThinking: its own words and its report.
        expect(html.match(/data-thinking-step/g)).toHaveLength(2);
        // AgentToolStep: the search with what it asked and what it brought.
        expect(html).toContain("data-tool-step-head");
        expect(html).toContain("Zugversuch Rm");
        expect(html).toContain("1 Treffer");
        // Between two calls it is in a model call: the chat's working row.
        expect(html).toContain('data-tail="thinking"');
        expect(html).toContain("Recherchiert");
        // Nothing to steer it with: no box, no square (2026-11-29).
        expect(html).not.toContain("data-worker-hint-input");
        expect(html).not.toContain("data-worker-stop");
    });

    it("with where it took stock, as a settled row with nothing to answer", async () => {
        const { msg, feed } = recorded();
        const stock = workersOf(msg)[1];
        let html = await render(SwarmWorkerView, { w: stock, numbers: new Map() });
        expect(html).toContain('data-stand-what="stand"');
        expect(html).toContain("Stand aufgenommen");
        expect(html).toContain("nach Schritt 12");
        expect(html).not.toContain("data-swarm-checkin");
        expect(html).not.toContain("<textarea");
        // Then it finds nothing new and writes its answer: said, not asked.
        feed({ node: "subagent", status: "stalled", round: 1, index: 1, step: 16, dry: 4 });
        html = await render(SwarmWorkerView, { w: stock, numbers: new Map() });
        expect(html).toContain('data-stand-what="stalled"');
        expect(html).toContain("Nichts Neues mehr, antwortet jetzt");
        expect(html).toContain("4 Aufrufe ohne Neues");
        feed({ node: "subagent", status: "ceiling", round: 1, index: 0, step: 60 });
        html = await render(SwarmWorkerView, { w: workersOf(msg)[0], numbers: new Map() });
        expect(html).toContain("Schrittgrenze erreicht, antwortet jetzt");
    });

    it("with its answer through the answer renderer, its citations as pills", async () => {
        const { msg, feed } = recorded();
        feed({ node: "subagent", status: "done", round: 1, index: 0, steps: 2, sources: 1,
               answer: "**Ergebnis:** Rm = 510 MPa ⟦1⟧.", cites: [page(4)] });
        const workers = workersOf(msg);
        const html = await render(SwarmWorkerView, {
            w: workers[0], numbers: swarmNumbering(workers, undefined) });
        expect(html).toContain("data-swarm-worker-answer");
        expect(html).toMatch(/<button[^>]*class="citation[^"]*"[^>]*data-citation="1"/);
        expect(html).toContain("<strong>Ergebnis:</strong>");
        // Read, not steered: no box, nothing to put on the board.
        expect(html).not.toContain("data-worker-hint-input");
        expect(html).not.toContain("data-swarm-answer-share");
        // The pill opens the cited place through the viewer's one door, with
        // the sentence it stands behind.
        const view = read("swarm", "SwarmWorkerView.vue");
        expect(view).toContain("renderAnswer(answer.value.text, answer.value.sources)");
        expect(view).toContain("viewer.openCited(source, claimAround(cite))");
    });

    it("with what each call brought beside its count: new, nothing new, the step it repeats", async () => {
        const { msg, feed } = recorded();
        feed({ node: "subagent", status: "progress", round: 1, index: 0, step: 3, tool: "search",
               detail: "Zugversuch Rm", raw_args: { query: "Zugversuch Rm" }, sources: 1 },
             { node: "subagent", status: "outcome", round: 1, index: 0, step: 3, tool: "search",
               count: 1, fresh: 0, more: 0, repeat_of: 1,
               hits: [{ ...page(4), snippet: "Rm = 510 MPa" }] },
             { node: "subagent", status: "progress", round: 1, index: 0, step: 4,
               tool: "read_page", detail: "752329.pdf S. 4",
               raw_args: { file: "752329.pdf", page: 4 }, sources: 1 },
             { node: "subagent", status: "outcome", round: 1, index: 0, step: 4,
               tool: "read_page", fresh: 0, text: "Seite 4: Rm = 510 MPa, A = 22 %" });
        const workers = workersOf(msg);
        const calls = (workers[0].log ?? []).filter((x) => x.kind === "tool") as ToolStep[];
        expect(calls.map((c) => c.brought)).toEqual([
            { fresh: 1 },
            { fresh: 0, repeatOf: 1 },
            { fresh: 0, text: "Seite 4: Rm = 510 MPa, A = 22 %" },
        ]);
        const html = await render(SwarmWorkerView, {
            w: workers[0], numbers: swarmNumbering(workers, undefined) });
        const metas = [...html.matchAll(/data-tool-step-meta[^>]*>([^<]*)</g)]
            .map((m) => m[1].trim());
        expect(metas).toEqual(["1 Treffer · 1 neu", "1 Treffer · nichts Neues"]);
        // The repeat in amber, once, on the call that repeats.
        expect(html.match(/data-tool-step-warn/g)).toHaveLength(1);
        expect(html).toMatch(/text-accent-amber[^"]*" data-tool-step-warn[^>]*>.*wie Schritt 1/s);
        // The read brought no rows: what it read unfolds instead.
        expect(html.match(/data-tool-step-unfolds="true"/g)).toHaveLength(3);

        // A reopened chat keeps it.
        const stored = agentPayload({ ...msg, answer: "x" } as AgentMessage)!.steps;
        const again = rebuildSteps(stored).find((x) => x.kind === "tool") as ToolStep;
        const log = (again.subagents?.[0].log ?? []).filter((x) => x.kind === "tool") as ToolStep[];
        expect(log.map((c) => c.brought)).toEqual(calls.map((c) => c.brought));
    });

    it("keeps the tool row generic: a note is the host's, the lead's rows carry none", async () => {
        const step: ToolStep = { key: "s", kind: "tool", active: false, tool: "search",
                                 args: "Zugversuch", count: 3 };
        const plain = await render(AgentToolStep, { step });
        expect(plain).not.toContain("data-tool-step-warn");
        expect(plain).toMatch(/data-tool-step-meta[^>]*>\s*3 Treffer\s*</);
        const noted = await render(AgentToolStep, {
            step, note: { text: "2 neu", warn: "wie Schritt 7", warnHint: "derselbe Aufruf" } });
        expect(noted).toMatch(/data-tool-step-meta[^>]*>\s*3 Treffer · 2 neu\s*</);
        expect(noted).toContain("wie Schritt 7");
        const tool = read("agent", "AgentToolStep.vue");
        expect(tool).not.toContain("step.brought");
        expect(tool).not.toContain("swarmWorker");
        expect(read("swarm", "SwarmWorkerView.vue")).toContain(':note="workerToolNote(step, t)"');
    });

    it("with the chat's own components, and none of the swarm's old ones", () => {
        const view = read("swarm", "SwarmWorkerView.vue");
        for (const part of ["AgentThinking", "AgentToolStep", "AgentCompactStep"]) {
            expect(view).toContain(`import ${part} from "@/components/agent/${part}.vue"`);
        }
        expect(view).toContain('import SwarmWorkerStand from "./SwarmWorkerStand.vue"');
        expect(view).not.toContain("SwarmWorkerComposer");
        expect(view).not.toContain("AgentAskStep");
    });
});

describe("no tree, no colour per worker, no lanes, no journal", () => {
    const GONE = ["components/agent/AgentSwarmTree.vue", "components/agent/AgentSwarmWorker.vue",
                  "components/agent/AgentSwarmWorkerControls.vue",
                  "components/agent/AgentSwarmPanel.vue", "components/swarm/SwarmStrip.vue",
                  "components/swarm/SwarmLanes.vue", "components/swarm/SwarmJournal.vue",
                  "components/swarm/SwarmLedger.vue", "lib/swarmTone.ts", "lib/swarmTree.ts",
                  "lib/swarmLanes.ts", "lib/swarmJournal.ts", "lib/swarmPanel.ts",
                  // The swarm's management, gone 2026-11-29.
                  "components/agent/AgentSwarmPlan.vue", "components/agent/AgentAskStep.vue",
                  "components/swarm/SwarmReview.vue", "components/swarm/SwarmCheckin.vue",
                  "components/swarm/SwarmWorkerComposer.vue", "stores/swarmBoardDraft.ts",
                  "lib/swarmPlan.ts", "lib/swarmCheckin.ts", "lib/swarmAnswer.ts"];

    it("keeps none of them", () => {
        expect(GONE.filter((f) => existsSync(join(SRC, f)))).toEqual([]);
    });

    it("draws no swarm surface in tones of its own or as a drawing", () => {
        const files = readdirSync(join(COMPONENTS, "swarm")).filter((f) => f.endsWith(".vue"))
            .map((f) => join("swarm", f))
            .concat(["agent/AgentSwarmHead.vue"]);
        const offenders = files.filter((f) => {
            const source = template(read(...f.split("/")));
            return /<svg\b|<path\b|text-(violet|fuchsia|rose|cyan)-|workerTone|offset-path/
                .test(source);
        });
        expect(offenders).toEqual([]);
    });
});

describe("the workers are a list of rows", () => {
    it("in the step rows' style: state icon, who, task, state in a word", async () => {
        const { msg, feed } = recorded();
        feed({ node: "subagent", status: "done", round: 1, index: 1, steps: 12, sources: 0 });
        const html = await render(SwarmWorkerList, { workers: workersOf(msg), selected: 1 });
        expect(html.match(/data-swarm-worker="/g)).toHaveLength(2);
        expect(html).toContain('data-worker-status="active"');
        expect(html).toContain('data-worker-status="done"');
        expect(html).not.toContain('data-worker-status="asking"');
        expect(html).toContain("Worker 1");
        expect(html).toContain("Zugfestigkeit 752329");
        expect(html).toContain(">sucht<");
        expect(html).toContain(">fertig<");
        // Nothing is dropped on a worker: a row is picked, not handed to.
        expect(html).not.toContain("ring-primary/50");
        expect(html).toMatch(/aria-current="true"[^>]*data-swarm-worker="1"/);
    });

    it("unfold from the delegate row, and a click opens the column on the worker", async () => {
        const { msg } = recorded();
        const show = vi.fn();
        const host: SwarmControlHost = {
            threadId: () => "t1",
            column: { shows: () => true, showing: () => true, show, close: vi.fn(),
                      picked: () => 1 },
        };
        const html = await render(AgentToolStep, { step: delegateOf(msg), researching: true,
                                                   message: msg }, host);
        expect(html).toContain("data-swarm-workers");
        expect(html).toMatch(/aria-current="true"[^>]*data-swarm-worker="1"/);
        // In the chat, the list only: the work stands in the column.
        expect(html).not.toContain("data-swarm-worker-view");
        const step = read("agent", "AgentToolStep.vue");
        expect(template(step)).toContain('@select="pickWorker"');
        expect(step).toContain("column.show(props.step, props.message, index)");
        const chat = read("agent", "AgentChat.vue");
        expect(chat).toContain("swarmColumn.show(");
        expect(chat).toContain('message.status === "streaming" ? agent.threadId.value : null');
    });

    it("open the worker right there where the chat has no column", async () => {
        const { msg } = recorded();
        const html = await render(AgentToolStep, { step: delegateOf(msg), researching: true,
                                                   message: msg },
                                  { threadId: () => "t1" });
        expect(html).toContain("data-swarm-inline");
        expect(html).toContain("data-swarm-head");
        expect(html).toContain("data-swarm-workers");
        // The first one at work is shown.
        expect(html).toContain('data-swarm-worker-view="0"');
        expect(html).not.toContain("data-swarm-checkin");
    });
});

describe("the column", () => {
    function shown(msg: AgentMessage) {
        const store = useSwarmStore();
        store.begin(msg, "t1");
        return store;
    }

    it("heads the swarm, lists its workers and shows one as the chat shows a turn", async () => {
        const { msg } = recorded();
        shown(msg);
        const html = await render(SwarmColumn, {});
        expect(html).toContain("data-swarm-head");
        expect(html).toContain("2 Worker");
        // The head says how the swarm stands and offers nothing to steer.
        expect(html).not.toContain("data-swarm-finish");
        expect(html).not.toContain("data-swarm-add");
        expect(html).toContain("data-swarm-workers");
        // The first one at work, shown as the chat shows a turn.
        expect(html).toContain('data-swarm-worker-view="0"');
        expect(html).not.toContain("data-swarm-review");
        // Three tabs: the work, the sources, the board.
        expect(html).toContain("data-swarm-tab-work");
        expect(html).toContain("data-swarm-tab-sources");
        expect(html).toContain("data-swarm-tab-board");
        expect(html).not.toContain("data-swarm-tab-journal");
    });

    it("lists the swarm's finds as an answer's sources, by document", async () => {
        const { msg } = recorded();
        shown(msg);
        const html = await render(SwarmSources, {});
        expect(html).toContain('data-source-group="752329.pdf"');
        expect(html).toContain("752329.pdf");
        expect(template(read("swarm", "SwarmSources.vue"))).toContain("<SourceGroup");
        expect(read("swarm", "SwarmSources.vue")).toContain("store.openCited(source)");
    });

    it("keeps itself beside the document a find opens from it", () => {
        const column = read("swarm", "SwarmColumn.vue");
        expect(column).toContain('provide(OPENS_BESIDE, "swarm")');
        const step = read("agent", "AgentToolStep.vue");
        expect(step).toContain("inject(OPENS_BESIDE, null)");
        expect(step).toContain("useWorkbenchStore().keepBeside(beside)");
    });

    it("has nothing to steer the swarm with: no box, no merge, no direction, no form", async () => {
        const { msg } = recorded();
        shown(msg);
        useSwarmStore().tab = "board";
        const html = await render(SwarmColumn, {});
        expect(html).toContain("data-swarm-board");
        expect(html).not.toContain("data-swarm-board-form");
        expect(html).not.toContain("data-board-input");
        const head = template(read("agent", "AgentSwarmHead.vue"));
        expect(head).not.toMatch(/<button\b/);
        expect(head).not.toMatch(/<input\b/);
    });

    it("speaks English too", async () => {
        const { msg } = recorded();
        shown(msg);
        i18n.global.locale.value = "en-US";
        const html = await render(SwarmColumn, {});
        expect(html).toContain("2 workers");
        expect(html).toContain(">searching<");
        expect(html).not.toContain(">asking<");
    });
});

describe("the wiring around the chat", () => {
    it("names the search paths once, as one quiet line", () => {
        // 2026-09-26: "keine doppelten Informationen".
        const source = read("agent", "AgentToolStep.vue");
        const markup = template(source);
        expect(markup).toContain("data-retrieval-line");
        expect(markup).not.toContain("agent.retrieval.embedding");
        expect(markup).toContain('<TransitionGroup name="motion-hint">');
        expect(source).toContain('t("agent.retrieval.hint.embedding", { model: embed })');
    });

    it("gives every surface with a swarm the thread it runs on", () => {
        for (const file of ["AgentChat.vue", "ComparisonPanel.vue"]) {
            expect(read("agent", file)).toContain("provide(SWARM_CONTROL");
        }
        expect(read("swarm", "SwarmColumn.vue")).toContain("provide(SWARM_CONTROL");
    });

    it("resolves the model in every picker", () => {
        expect(read("agent", "ModelSelect.vue")).toContain("resolveModel(");
    });

    it("says on the trigger that it picks the model, not only which one", () => {
        const menu = template(read("agent", "ModelSelect.vue"));
        expect(menu).toContain('t("composer.modelPrefix")');
        expect(menu).toContain("data-model-menu-head");
        expect(i18n.global.t("composer.modelPrefix")).toBe("Modell");
    });
});

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createSSRApp, h, reactive, type Component } from "vue";
import { renderToString } from "vue/server-renderer";
import { i18n } from "@/i18n";
import { TooltipProvider } from "@/components/ui/tooltip";
import AgentLedgerStep from "@/components/agent/AgentLedgerStep.vue";
import AgentVerifyStep from "@/components/agent/AgentVerifyStep.vue";
import SwarmBoard from "@/components/swarm/SwarmBoard.vue";
import SwarmWorkerStand from "@/components/swarm/SwarmWorkerStand.vue";
import { SWARM_CONTROL, type SwarmControlHost } from "@/lib/swarmControl";
import { useSwarmStore } from "@/stores/swarm";
import type {
    AgentMessage,
    LedgerStep,
    SubagentEntry,
    SwarmInfo,
    ToolStep,
    VerifyStep,
} from "@/composables/useAgent";

/**
 * The surfaces of 2026-10-13 on screen (server-rendered, there is no DOM in
 * this suite): the row of a checked answer with its verdicts, the row of
 * the lead's ledger, the row where a worker took stock, and the kinds of the
 * notes on the board — plus the wiring the templates must keep. The held
 * wave and the scope question went with the swarm's management (2026-11-29).
 */

const COMPONENTS = fileURLToPath(new URL(".", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(COMPONENTS, ...parts), "utf8");
const template = (source: string) => source.slice(source.indexOf("<template>"));

let pinia: ReturnType<typeof createPinia> | null = null;
function withStores() {
    pinia = createPinia();
    setActivePinia(pinia);
    return pinia;
}

async function render(
    component: Component, props: Record<string, unknown>, thread?: string | null,
    host?: Partial<SwarmControlHost>,
): Promise<string> {
    const app = createSSRApp({
        render: () => h(TooltipProvider, null, () => h(component, props)),
    });
    app.use(i18n);
    if (pinia) app.use(pinia);
    if (thread !== undefined) app.provide(SWARM_CONTROL, { threadId: () => thread, ...host });
    return renderToString(app);
}

afterEach(() => {
    i18n.global.locale.value = "de";
    pinia = null;
    vi.unstubAllGlobals();
});

describe("the row of a checked answer", () => {
    const checked: VerifyStep = {
        key: "v", kind: "verify", active: false, round: 3, claims: 3, model: "qwen3:8b",
        supported: 1, partial: 0, unsupported: 1, unchecked: 1, repair: true,
        verdicts: [
            { no: 1, sentence: "Rm = 510 MPa [Quelle 1].", verdict: "supported",
              quote: "Rm 510 MPa", file: "752329.pdf", place: "S. 4" },
            { no: 1, sentence: "Rp0,2 = 400 MPa [Quelle 1].", verdict: "unsupported",
              quote: "Rp0,2 355 MPa", file: "752329.pdf", place: "S. 4" },
            { no: 2, sentence: "Siehe Abbildung [Quelle 2].", verdict: "unchecked",
              reason: "figure", file: "752329.pdf", place: "S. 9" },
        ],
    };

    it("counts the verdicts, says the answer was corrected, and lists every claim", async () => {
        const html = await render(AgentVerifyStep, { step: checked });
        expect(html).toContain("data-verify-step");
        expect(html).toContain('data-verify-repair="true"');
        expect(html).toContain("Belege geprüft");
        expect(html).toContain("1 gestützt · 1 nicht gestützt · 1 ungeprüft");
        expect(html).toContain("Antwort korrigiert");
        expect(html).toContain("qwen3:8b");
        // Folded: the claims unfold on a click, and the button says so.
        expect(html).toContain('aria-expanded="false"');
        expect(html).not.toContain("data-verify-claims");
        // Never a duration.
        expect(html).not.toMatch(/\d+ ?(ms|s\b)/);
    });

    it("spins while the verdicts arrive, and speaks English too", async () => {
        const live = await render(AgentVerifyStep, {
            step: { ...checked, active: true, verdicts: [], supported: undefined,
                    unsupported: undefined, unchecked: undefined, repair: false } });
        expect(live).toContain("animate-spin");
        expect(live).toContain("prüft 3 Belege");
        expect(live).not.toContain("data-verify-repair");
        i18n.global.locale.value = "en-US";
        const html = await render(AgentVerifyStep, { step: checked });
        expect(html).toContain("Citations checked");
        expect(html).toContain("1 supported · 1 unsupported · 1 unchecked");
        expect(html).toContain("Answer corrected");
    });

    it("says why a claim is unsupported when its value is not in the cited part", () => {
        // The value check (2026-12-04) settles a claim without the model and
        // gives its reason, as an unchecked claim does.
        expect(template(read("agent", "AgentVerifyStep.vue"))).toContain('v-if="v.reason"');
        expect(i18n.global.t("agent.verify.reason.value_missing"))
            .toBe("Wert nicht in der zitierten Stelle");
        i18n.global.locale.value = "en-US";
        expect(i18n.global.t("agent.verify.reason.value_missing"))
            .toBe("value not in the cited part");
    });

    it("hangs in both step trees, and marks the citation pills", () => {
        for (const file of ["AgentMessage.vue", "ComparisonMessage.vue"]) {
            const source = read("agent", file);
            expect(template(source)).toContain("<AgentVerifyStep");
            expect(template(source)).toContain("<AgentLedgerStep");
            expect(source).toContain("verdictMarks(");
        }
        const css = readFileSync(join(COMPONENTS, "..", "index.css"), "utf8");
        for (const verdict of ["supported", "partial", "unsupported"]) {
            expect(css).toContain(`.citation[data-verdict="${verdict}"]`);
        }
    });
});

describe("the row of the lead's ledger", () => {
    const stalled: LedgerStep = {
        key: "l", kind: "ledger", active: false, round: 4, progress: false, loop: true,
        missing: "die Prüfnorm", next: "anders suchen", newSources: 0, calls: 2,
        model: "qwen3:8b", dry: 2, stalled: true, forced: false,
    };

    it("says the research stands still, counts the dry rounds, marks the re-planning", async () => {
        const html = await render(AgentLedgerStep, { step: stalled });
        expect(html).toContain("data-ledger-step");
        expect(html).toContain('data-ledger-progress="no"');
        expect(html).toContain('data-ledger-stalled="true"');
        expect(html).toContain("Fortschrittsbuch");
        expect(html).toContain("nichts Neues · wiederholt sich · 2 Runden ohne Fortschritt");
        expect(html).toContain("Neuplanung angestoßen");
        expect(html).not.toMatch(/\d+ ?(ms|s\b)/);
    });

    it("says a moving round moves, a forced answer forced, an unsaid one unsaid", async () => {
        const moving = await render(AgentLedgerStep, {
            step: { ...stalled, progress: true, loop: false, dry: 0, stalled: false } });
        expect(moving).toContain("kommt voran");
        expect(moving).not.toContain("data-ledger-mark");
        const forced = await render(AgentLedgerStep, {
            step: { ...stalled, dry: 4, forced: true } });
        expect(forced).toContain("Antwort erzwungen");
        const unsaid = await render(AgentLedgerStep, {
            step: { ...stalled, progress: null, loop: null, dry: 0, stalled: false,
                    missing: undefined, next: undefined, newSources: undefined } });
        expect(unsaid).toContain("kein Urteil");
        expect(unsaid).not.toContain('aria-expanded');
        i18n.global.locale.value = "en-US";
        const html = await render(AgentLedgerStep, { step: stalled });
        expect(html).toContain("Progress ledger");
        expect(html).toContain("re-planning triggered");
    });
});

function delegate(swarm: Partial<SwarmInfo>, workers: Partial<SubagentEntry>[]): ToolStep {
    return {
        key: "d", kind: "tool", active: true, tool: "delegate", args: "",
        swarm: { round: 7, status: "waiting", workers: workers.length, startedAt: Date.now(),
                 ...swarm },
        subagents: workers.map((w, i) => ({ index: i, task: `Teilfrage ${i + 1}`,
                                            status: "active", ...w }) as SubagentEntry),
    };
}

describe("a worker that takes stock", () => {
    const stand = { key: "w0-1", kind: "stand", active: false, what: "stand", step: 12,
                    sources: 2, text: "BISHER: Rm = 510 MPa\nOFFEN: Rp0,2\nWEITER: S. 5" };

    it("is a quiet row that unfolds to its three lines, and asks nothing", async () => {
        const html = await render(SwarmWorkerStand, { step: stand });
        expect(html).toContain('data-stand-what="stand"');
        expect(html).toContain("Stand aufgenommen");
        expect(html).toContain("nach Schritt 12 · 2 Quellen");
        expect(html).toContain('aria-expanded="false"');
        expect(html).not.toContain("data-stand-have");
        expect(html).not.toContain("text-accent-amber");
        expect(html).not.toMatch(/Weitersuchen|Jetzt antworten|Hinweis geben/);
    });

    it("says why it stops searching, without lines to unfold", async () => {
        const stalled = await render(SwarmWorkerStand, {
            step: { key: "w0-2", kind: "stand", active: false, what: "stalled", step: 16, dry: 1 } });
        expect(stalled).toContain("Nichts Neues mehr, antwortet jetzt");
        expect(stalled).toContain("ein Aufruf ohne Neues");
        expect(stalled).not.toContain("aria-expanded");
        i18n.global.locale.value = "en-US";
        const ceiling = await render(SwarmWorkerStand, {
            step: { key: "w0-3", kind: "stand", active: false, what: "ceiling", step: 60 } });
        expect(ceiling).toContain("Step ceiling reached, answering now");
        expect(ceiling).toContain("after step 60");
    });

    it("has no row in the chat: nobody is asked", () => {
        expect(template(read("agent", "AgentMessage.vue"))).not.toContain("<AgentAskStep");
        expect(template(read("swarm", "SwarmColumn.vue"))).not.toContain("<SwarmReview");
    });
});

describe("the notes on the board say what they are", () => {
    it("wears a pill per kind and the basis beside it, and has no field to write with", async () => {
        withStores();
        const store = useSwarmStore();
        const step = delegate({ status: "active", notes: [
            { id: "n1", from: 0, to: 1, text: "S. 1 gegen S. 3", finds: [], step: 2, readBy: [],
              at: 0, kind: "contradiction", basis: "interpreted" },
            { id: "n3", from: 1, to: null, text: "Wer hat die Norm?", finds: [], step: 3,
              readBy: [], at: 0, kind: "open", basis: "observed" },
        ] }, [{}, {}]);
        const msg = reactive({ role: "agent", id: "m", steps: [step], status: "streaming",
                               sources: [] }) as AgentMessage;
        store.begin(msg);
        store.threadId = "t1";
        const html = await render(SwarmBoard, {}, "t1");
        expect(html).toContain('data-note-kind-value="contradiction"');
        expect(html).toContain("Widerspruch");
        expect(html).toContain('data-note-basis-value="interpreted"');
        expect(html).toContain("Schlussfolgerung");
        expect(html).toContain('data-note-kind-value="open"');
        expect(html).toContain("Offene Frage");
        expect(html).toContain("steht so auf der Seite");
        // Read, not written (2026-11-29): no field, no kinds to pick.
        expect(html).not.toContain("data-board-kinds");
        expect(html).not.toContain("data-swarm-board-form");
        expect(html).not.toContain("<textarea");
    });
});

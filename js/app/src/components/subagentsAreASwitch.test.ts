import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { i18n } from "@/i18n";
import * as useModels from "@/composables/useModels";
import { STORAGE_KEYS } from "@/lib/storageKeys";

const src = fileURLToPath(new URL("..", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(src, ...parts), "utf8");
const template = (source: string) => source.slice(source.indexOf("<template>"));

function sources(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) return full.includes(join("i18n", "locales")) ? [] : sources(full);
        if (!/\.(ts|vue)$/.test(entry.name) || entry.name.endsWith(".test.ts")) return [];
        return [full];
    });
}

/**
 * Subagents are a switch the lead runs (2026-11-29: "I do not want a UI to
 * manage these, this button should serve as a toggle, and then the subagents
 * are managed completely by the main agent"). The composer's button turns
 * research with subagents on and off; on, every turn carries
 * `subagents: true` and the lead decides itself whether to delegate, to how
 * many workers and in how many waves. There is no plan to draft, no wave to
 * approve, no worker to stop, hint or redirect, no direction to add, no
 * merge to ask for and nothing to write on the board — the page watches.
 *
 * It replaces "A swarm starts only at the button": the button is still the
 * only thing that lets a swarm happen, and nothing lights it up by itself.
 */

const agentBodies: Record<string, unknown>[] = [];
const store = new Map<string, string>();

beforeEach(() => {
    vi.resetModules();
    vi.stubGlobal("document", { documentElement: { classList: { toggle: () => {} } } });
    vi.stubGlobal("localStorage", {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => void store.set(k, v),
        removeItem: (k: string) => void store.delete(k),
    });
    setActivePinia(createPinia());
    agentBodies.length = 0;
    store.clear();
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
        if (String(url).startsWith("/api/search")) {
            return new Response(JSON.stringify({ hits: [] }));
        }
        if (String(url) === "/api/agent") {
            agentBodies.push(JSON.parse(String(init?.body ?? "{}")));
            const frames = [
                { type: "session", session_id: "t1" },
                { type: "result", status: "done", answer: "Stahl ist A1.", sources: [],
                  session_id: "t1" },
            ];
            const encoder = new TextEncoder();
            const body = new ReadableStream({
                start(controller) {
                    for (const f of frames) {
                        controller.enqueue(encoder.encode(`data: ${JSON.stringify(f)}\n\n`));
                    }
                    controller.enqueue(encoder.encode("data: [DONE]\n\n"));
                    controller.close();
                },
            });
            return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
        }
        return new Response("{}", { status: 404 });
    }));
});
afterEach(() => {
    vi.unstubAllGlobals();
});

describe("the switch sends subagents with every turn", () => {
    it("is off until the person turns it on, and then every turn carries it", async () => {
        const { useAgent } = await import("@/composables/useAgent");
        const agent = useAgent();
        expect(agent.subagents.value).toBe(false);
        await agent.send("Welche Brandschutzklasse hat Stahl?");
        expect(agentBodies[0]).toMatchObject({ question: "Welche Brandschutzklasse hat Stahl?",
                                               subagents: false });
        expect(agentBodies[0]).not.toHaveProperty("plan");

        agent.setSubagents(true);
        await agent.send("Und für Holz?");
        // A follow-up on the thread: the same switch, no plan beside it.
        expect(agentBodies[1]).toMatchObject({ session_id: "t1", answer: "Und für Holz?",
                                               subagents: true });
        expect(agentBodies[1]).not.toHaveProperty("plan");

        // A new conversation keeps the switch as it was set.
        agent.newChat();
        await agent.send("Und für Glas?");
        expect(agentBodies[2]).toMatchObject({ question: "Und für Glas?", subagents: true });

        agent.setSubagents(false);
        await agent.send("Und für Beton?");
        expect(agentBodies[3]).toMatchObject({ subagents: false });
    });

    it("is kept per browser, so a reload finds it as it was set", async () => {
        const first = await import("@/composables/useAgent");
        first.useAgent().setSubagents(true);
        expect(store.get(STORAGE_KEYS.subagents)).toBe("on");
        vi.resetModules();
        const again = await import("@/composables/useAgent");
        expect(again.useAgent().subagents.value).toBe(true);
        again.useAgent().setSubagents(false);
        expect(store.has(STORAGE_KEYS.subagents)).toBe(false);
    });

    it("holds for the page where the browser refuses its storage", async () => {
        vi.stubGlobal("localStorage", {
            getItem: () => { throw new Error("denied"); },
            setItem: () => { throw new Error("denied"); },
            removeItem: () => { throw new Error("denied"); },
        });
        const { useAgent } = await import("@/composables/useAgent");
        const agent = useAgent();
        expect(agent.subagents.value).toBe(false);
        agent.setSubagents(true);
        expect(agent.subagents.value).toBe(true);
    });
});

describe("the composer's button is a switch", () => {
    const composer = read("components", "agent", "AgentComposer.vue");
    const markup = template(composer);
    const button = markup.slice(markup.lastIndexOf("<TooltipButton", markup.indexOf("data-subagents-toggle")),
                                markup.indexOf("</TooltipButton>", markup.indexOf("data-subagents-toggle")));

    it("says whether it is on, always there, never disabled", () => {
        expect(button).toContain(':aria-pressed="subagentsOn"');
        expect(button).toContain('@click="toggleSubagents"');
        expect(button).not.toContain("v-if");
        expect(button).not.toContain(":disabled");
        expect(markup).not.toContain("data-plan-button");
    });

    it("has a tooltip in both languages for each state", () => {
        for (const locale of ["de", "en-US"] as const) {
            for (const key of ["agent.subagents.on", "agent.subagents.off"]) {
                expect(i18n.global.te(key, locale)).toBe(true);
            }
        }
        expect(i18n.global.t("agent.subagents.on", {}, { locale: "de" }))
            .toContain("Mit Subagents recherchieren: an");
        expect(i18n.global.t("agent.subagents.off", {}, { locale: "en-US" }))
            .toContain("Research with subagents: off");
    });
});

describe("nothing on the page manages the subagents", () => {
    const all = sources(src).map((file) => [file, readFileSync(file, "utf8")] as const);

    it("calls none of the removed doors", () => {
        const doors = [
            "/api/agent/plan", "/workers/", "}/swarm`", "/review`", "/board`",
        ];
        for (const [file, text] of all) {
            for (const door of doors) {
                expect(text.includes(door), `${file} names ${door}`).toBe(false);
            }
        }
    });

    it("has no plan draft, no held wave, no check-in, no worker composer, no board form", () => {
        const gone = [
            "AgentSwarmPlan", "SwarmReview", "SwarmCheckin", "SwarmWorkerComposer",
            "AgentAskStep", "planSwarm", "sendBranch", "startPlannedSwarm", "fetchPlanAwake",
            "SwarmDraft", "planContext", "swarmBoardDraft", "DRAG_FIND", "store.handOver", "dropFind",
            "focusAsk", "decideWorker", "hintWorker", "stopWorker", "finishSwarm", "addDirection",
            "postBoardNote", "reviewWave", "data-board-input", "data-swarm-add", "data-swarm-finish",
            "data-checkin-continue",
        ];
        for (const [file, text] of all) {
            for (const name of gone) {
                expect(text.includes(name), `${file} names ${name}`).toBe(false);
            }
        }
    });

    it("keeps none of their words", () => {
        for (const key of ["agent.plan", "agent.ask", "agent.swarm.checkin", "agent.swarm.review",
                           "agent.swarm.add", "agent.swarm.finish", "agent.swarm.board.write",
                           "agent.swarm.workerStatus.asking", "groups.prompts.items.plan"]) {
            expect(i18n.global.te(key, "de"), key).toBe(false);
            expect(i18n.global.te(key, "en-US"), key).toBe(false);
        }
    });
});

describe("nothing else lets a swarm happen", () => {
    const composer = read("components", "agent", "AgentComposer.vue");

    it("no hint row while typing, no /schwarm command", () => {
        expect(composer).not.toContain("data-plan-hint");
        expect(composer).not.toContain("planHint");
        const box = read("composables", "useComposer.ts");
        expect(box).not.toContain("slashPlan");
        expect(box).not.toContain("/schwarm");
    });

    it("no deepen button under an answer", () => {
        const message = read("components", "agent", "AgentMessage.vue");
        expect(message).not.toContain("data-plan-deepen");
        expect(message).not.toContain("deepenAsSwarm");
        expect(read("composables", "useAgent.ts")).not.toContain("deepenAsSwarm");
    });

    it("no plan line in the model menu", () => {
        const menu = read("components", "agent", "ModelSelect.vue");
        expect(menu).not.toContain("data-plan-menu");
        expect(menu).not.toContain("PLAN_ACTION");
        expect(menu).not.toContain('emit("plan")');
        expect(template(composer)).toContain('<ModelSelect v-model="model" />');
        expect(i18n.global.te("settings.llm.plan.label", "de")).toBe(false);
    });

    it("no model that picks its own tier", () => {
        for (const file of [["components", "agent", "ModelSelect.vue"],
                            ["components", "settings", "SettingsDialog.vue"]]) {
            const source = read(...file);
            expect(source).not.toContain("AutoModelOption");
            expect(source).not.toMatch(/\bauto\.value\b/);
        }
        expect("AUTO_MODEL" in useModels).toBe(false);
        expect("autoChoice" in useModels).toBe(false);
        expect(i18n.global.te("settings.llm.auto.label", "de")).toBe(false);
        expect(i18n.global.te("agent.triage.title", "de")).toBe(false);
    });
});

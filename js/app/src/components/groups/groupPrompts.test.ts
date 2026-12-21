import { describe, expect, it } from "vitest";
import type { GroupPrompts } from "@/stores/groups";
import { bodyOf, draftsOf, edited, isOwn, listed, placeholder, shown } from "./groupPrompts";

/** A group writes its own prompts (2026-10-21): what a field shows, what an
 *  edit stores, what a save sends. */

const page: GroupPrompts = {
    languages: ["de", "en"],
    holdings: { de: "Prüfberichte der Abteilung Holzbau", en: "" },
    prompts: [
        {
            key: "agent.system_prompt", slug: "lead", fills: ["holdings", "max_steps"],
            default: { de: "Du bist der Recherche-Agent.{holdings}", en: "You are the research agent.{holdings}" },
            own: { de: null, en: null },
        },
        {
            key: "verify.system", slug: "verify", fills: ["holdings"],
            default: { de: "Prüfe jeden Satz.", en: "Check every sentence." },
            own: { de: "Eigene Prüfung.", en: null },
        },
    ],
};

describe("the prompt tab", () => {
    it("shows the group's own text, else the catalogue's", () => {
        const drafts = draftsOf(page);
        expect(shown(page.prompts[0], drafts, "de")).toBe("Du bist der Recherche-Agent.{holdings}");
        expect(shown(page.prompts[1], drafts, "de")).toBe("Eigene Prüfung.");
        expect(shown(page.prompts[1], drafts, "en")).toBe("Check every sentence.");
        expect(isOwn(page.prompts[1], drafts, "de")).toBe(true);
        expect(isOwn(page.prompts[1], drafts, "en")).toBe(false);
    });

    it("stores the catalogue's text typed back, or nothing, as none", () => {
        const lead = page.prompts[0];
        expect(edited(lead, "de", "  Du bist der Recherche-Agent.{holdings}\n")).toBeNull();
        expect(edited(lead, "de", "   ")).toBeNull();
        expect(edited(lead, "de", "Du recherchierst für Holzbau.")).toBe("Du recherchierst für Holzbau.");
    });

    it("sends every prompt, without the ones left as they were or the description", () => {
        const drafts = draftsOf(page);
        drafts.own["agent.system_prompt"].en = "Own lead.";
        expect(bodyOf(drafts)).toEqual({
            prompts: {
                "agent.system_prompt": { de: null, en: "Own lead." },
                "verify.system": { de: "Eigene Prüfung.", en: null },
            },
        });
        drafts.own["verify.system"].de = null;
        drafts.own["agent.system_prompt"].en = null;
        expect(bodyOf(drafts).prompts).toEqual({});
    });

    it("writes a placeholder the way a text names it", () => {
        expect(placeholder("holdings")).toBe("{holdings}");
    });

    it("lists only the group's own prompts and the ones picked for editing", () => {
        const drafts = draftsOf(page);
        expect(listed(page.prompts, drafts, new Set()).map((p) => p.slug)).toEqual(["verify"]);
        // Own in the other language counts: a row stays when the tab switches.
        drafts.own["verify.system"] = { de: null, en: "Own check." };
        expect(listed(page.prompts, drafts, new Set()).map((p) => p.slug)).toEqual(["verify"]);
        // A picked one stays while it is written, even back at the default.
        const picked = new Set(["agent.system_prompt"]);
        expect(listed(page.prompts, drafts, picked).map((p) => p.slug)).toEqual(["lead", "verify"]);
        drafts.own["verify.system"] = { de: null, en: null };
        expect(listed(page.prompts, drafts, new Set())).toEqual([]);
    });
});

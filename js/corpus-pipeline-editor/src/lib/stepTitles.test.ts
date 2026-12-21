import { describe, expect, it } from "vitest";

import { authoredLabel, uniqueStepTitles } from "./stepTitles";

const KINDS: Record<string, string> = {
    "store.item": "Element veröffentlichen",
    "vision.describe": "Bild beschreiben",
    "text.chunk": "Passagen schneiden",
};
const UNITS: Record<string, string> = {
    project_page: "Seite", project_figure: "Abbildung",
    caption_a: "Bild", caption_b: "Bild", chunk: "Seite",
};

type N = { node_id: string; kind: string; label?: string | null };
const titles = (nodes: N[]) => uniqueStepTitles(
    nodes, (n) => n.label || KINDS[n.kind], (n) => UNITS[n.node_id] ?? "");

describe("uniqueStepTitles", () => {
    it("leaves a name that occurs once as it is", () => {
        expect(titles([{ node_id: "chunk", kind: "text.chunk" }]).get("chunk"))
            .toBe("Passagen schneiden");
    });

    it("says what a repeated name works on", () => {
        const t = titles([
            { node_id: "project_page", kind: "store.item" },
            { node_id: "project_figure", kind: "store.item" },
        ]);
        expect(t.get("project_page")).toBe("Element veröffentlichen · Seite");
        expect(t.get("project_figure")).toBe("Element veröffentlichen · Abbildung");
    });

    it("treats an authored label like any name", () => {
        const t = titles([
            { node_id: "project_page", kind: "store.item", label: "Veröffentlichen" },
            { node_id: "project_figure", kind: "store.item", label: "Veröffentlichen" },
            { node_id: "chunk", kind: "text.chunk", label: "Veröffentlichen" },
        ]);
        expect(new Set(t.values()).size).toBe(3);
    });

    it("numbers what the unit cannot tell apart, in graph order", () => {
        const t = titles([
            { node_id: "caption_a", kind: "vision.describe" },
            { node_id: "caption_b", kind: "vision.describe" },
        ]);
        expect(t.get("caption_a")).toBe("Bild beschreiben · Bild · 1");
        expect(t.get("caption_b")).toBe("Bild beschreiben · Bild · 2");
    });

    it("never names a step by its node id", () => {
        const t = titles([{ node_id: "project_page", kind: "store.item" }]);
        expect(t.get("project_page")).not.toContain("project_page");
    });
});

describe("authoredLabel", () => {
    it("reads the node id an old summary wrote as no label", () => {
        expect(authoredLabel({ node_id: "project_page", label: "project_page" })).toBe("");
        expect(authoredLabel({ node_id: "x", label: "Seitentext" })).toBe("Seitentext");
        expect(authoredLabel({ node_id: "x", label: null })).toBe("");
    });
});

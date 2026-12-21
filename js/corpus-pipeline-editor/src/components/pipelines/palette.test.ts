import { describe, expect, it } from "vitest";
import { paletteSections } from "./palette";
import type { NodeTypeSpec } from "../../stores/pipelines";

function spec(over: Partial<NodeTypeSpec>): NodeTypeSpec {
    return { kind: "x", group: "ingest", params: {}, ...over } as NodeTypeSpec;
}

const ENGINE = [
    spec({ kind: "source.documents", group: "ingest" }),
    spec({ kind: "store.item", group: "projection" }),
    spec({ kind: "embed.evidence", group: "embed" }),
];

const PDF = [
    spec({ kind: "pdf:extract", group: "ingest", plugin: "pdf@2026-08-25.1",
           plugin_name: { de: "PDF", "en-US": "PDF" } }),
    spec({ kind: "pdf:transcribe", group: "model", plugin: "pdf@2026-08-25.1",
           plugin_name: { de: "PDF", "en-US": "PDF" } }),
];

const IMAGE = [
    spec({ kind: "image:extract", group: "ingest", plugin: "image@2026-08-24.1",
           plugin_name: { de: "Bilder", "en-US": "Images" } }),
];

describe("paletteSections", () => {
    it("keeps the engine's kinds in their groups", () => {
        const out = paletteSections(ENGINE, "de");
        expect(out.map((s) => s.group)).toEqual(["ingest", "projection", "embed"]);
        expect(out.every((s) => s.plugin === null)).toBe(true);
    });

    it("puts everything one plugin brings into ONE block", () => {
        const out = paletteSections([...ENGINE, ...PDF, ...IMAGE], "de");
        const pdf = out.find((s) => s.plugin?.id === "pdf");
        // `pdf:extract` is an ingest kind and `pdf:transcribe` a model one —
        // the two groups they would otherwise sit in.
        expect(pdf?.specs.map((s) => s.kind))
            .toEqual(["pdf:extract", "pdf:transcribe"]);
        expect(out.filter((s) => s.plugin).length).toBe(2);
    });

    it("does not mix a plugin's kinds into the engine's groups", () => {
        const out = paletteSections([...ENGINE, ...PDF], "de");
        const ingest = out.find((s) => s.group === "ingest");
        expect(ingest?.specs.map((s) => s.kind)).toEqual(["source.documents"]);
    });

    it("names a block the way the plugin names itself, per locale", () => {
        expect(paletteSections(IMAGE, "de")[0].plugin?.name).toBe("Bilder");
        expect(paletteSections(IMAGE, "en-US")[0].plugin?.name).toBe("Images");
        // A language the manifest does not carry falls back rather than
        // showing an id where the other blocks show words.
        expect(paletteSections(IMAGE, "fr")[0].plugin?.name).toBe("Bilder");
    });

    it("falls back to the id when a plugin names itself nothing", () => {
        const bare = [spec({ kind: "x:y", plugin: "x@1" })];
        expect(paletteSections(bare, "de")[0].plugin)
            .toEqual({ id: "x", version: "1", name: "x" });
    });

    it("carries the build a block's steps come from", () => {
        expect(paletteSections(PDF, "de")[0].plugin?.version).toBe("2026-08-25.1");
    });

    it("puts the plugins after the engine, in a stable order", () => {
        const out = paletteSections([...PDF, ...ENGINE, ...IMAGE], "de");
        expect(out.map((s) => s.key)).toEqual([
            "group:ingest", "group:projection", "group:embed",
            "plugin:image@2026-08-24.1", "plugin:pdf@2026-08-25.1",
        ]);
    });
});

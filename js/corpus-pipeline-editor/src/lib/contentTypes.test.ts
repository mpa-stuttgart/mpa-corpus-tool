import { describe, expect, it } from "vitest";
import { connectable, contentTypeName, targetKindOf } from "./contentTypes";
import type { ContentTypeSpec } from "../stores/pipelines";

const type = (over: Partial<ContentTypeSpec> & { id: string }): ContentTypeSpec => ({
    parent: null,
    name: {},
    citable: true,
    indexable: true,
    locator: {},
    target_kind: over.id,
    ...over,
});

const REGISTRY: Record<string, ContentTypeSpec> = {};
for (const t of [
    type({ id: "mpa/file", target_kind: "document", name: { de: "Datei", "en-US": "File" } }),
    type({ id: "mpa/page", parent: "mpa/file", target_kind: "page", name: { de: "Seite" } }),
    type({ id: "mpa/figure", parent: "mpa/page", target_kind: "figure" }),
    type({ id: "xlsx/sheet", parent: "mpa/file" }),
]) REGISTRY[t.id] = t;

describe("contentTypeName", () => {
    it("takes the exact locale before the language", () => {
        expect(contentTypeName(REGISTRY["mpa/file"], "en-US")).toBe("File");
        expect(contentTypeName(REGISTRY["mpa/file"], "de")).toBe("Datei");
    });

    it("falls back through language, then English, then the id", () => {
        // Declared as `de` only, asked for as `de-AT`.
        expect(contentTypeName(REGISTRY["mpa/page"], "de-AT")).toBe("Seite");
        // Declared nowhere: the id is a poor label but it is the truth, and
        // rendering nothing would be worse.
        expect(contentTypeName(REGISTRY["mpa/figure"], "de")).toBe("mpa/figure");
        expect(contentTypeName(undefined, "de", "plugin/thing")).toBe("plugin/thing");
    });
});

describe("targetKindOf", () => {
    it("gives the stored discriminator, not the id", () => {
        // The three with history keep the words their rows were written with.
        expect(targetKindOf(REGISTRY["mpa/file"])).toBe("document");
        expect(targetKindOf(REGISTRY["mpa/page"])).toBe("page");
        // Anything new carries its own id.
        expect(targetKindOf(REGISTRY["xlsx/sheet"])).toBe("xlsx/sheet");
    });
});

describe("connectable", () => {
    it("allows the same type and either direction across a parent boundary", () => {
        expect(connectable(REGISTRY, "mpa/page", "mpa/page")).toBe(true);
        expect(connectable(REGISTRY, "mpa/page", "mpa/file")).toBe(true);
        expect(connectable(REGISTRY, "mpa/file", "mpa/page")).toBe(true);
        // Grandparent, not just parent — a figure is part of a file too.
        expect(connectable(REGISTRY, "mpa/figure", "mpa/file")).toBe(true);
    });

    it("refuses two types on different branches", () => {
        // Both are parts of a file and neither contains the other, so there is
        // no relation for the derivation to follow: every item on one side
        // would arrive at nothing, forever, with no error anywhere.
        expect(connectable(REGISTRY, "xlsx/sheet", "mpa/page")).toBe(false);
        expect(connectable(REGISTRY, "mpa/page", "xlsx/sheet")).toBe(false);
    });

    it("does not pile a second complaint onto an unknown type", () => {
        expect(connectable(REGISTRY, "nope/nope", "mpa/page")).toBe(true);
    });

    it("breaks a cycle instead of following it", () => {
        // A registry filled from manifests can contain one.
        const looped: Record<string, ContentTypeSpec> = {
            "a/one": type({ id: "a/one", parent: "a/two" }),
            "a/two": type({ id: "a/two", parent: "a/one" }),
        };
        expect(connectable(looped, "a/one", "mpa/page")).toBe(true);
        expect(connectable(looped, "a/one", "a/two")).toBe(true);
    });
});

import { describe, expect, it } from "vitest";
import { messages } from "./messages";

/**
 * The plugin's two catalogues carry the same keys and the same placeholders.
 *
 * The failure is silent otherwise: a key in one language only renders as its
 * raw path in the other, and a `{name}` that survives in one language prints a
 * literal brace at the user. The host checks its own catalogues; a plugin
 * brings its own, so it checks them here.
 */

type Tree = Record<string, unknown>;

function leaves(value: unknown, prefix = ""): [string, unknown][] {
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
        return [[prefix, value]];
    }
    return Object.entries(value as Tree).flatMap(([key, child]) =>
        leaves(child, prefix ? `${prefix}.${key}` : key),
    );
}

const de = new Map(leaves(messages.de));
const en = new Map(leaves(messages["en-US"]));
const slots = (text: unknown) =>
    typeof text === "string"
        ? [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(",")
        : "";

describe("the plugin's catalogues", () => {
    it("are the only two languages", () => {
        expect(Object.keys(messages).sort()).toEqual(["de", "en-US"]);
    });

    it("have no key that exists in one language only", () => {
        expect([...de.keys()].filter((k) => !en.has(k)).sort()).toEqual([]);
        expect([...en.keys()].filter((k) => !de.has(k)).sort()).toEqual([]);
    });

    it("say every message in both languages", () => {
        const empty = [...de, ...en].filter(([, v]) => typeof v !== "string" || !v.trim());
        expect(empty.map(([k]) => k)).toEqual([]);
    });

    it("keep the same placeholders in both languages", () => {
        expect([...de.keys()].filter((k) => slots(de.get(k)) !== slots(en.get(k)))).toEqual([]);
    });
});

/**
 * A field a plugin declared, in the query language (2026-08-24).
 *
 * Nothing about a corpus ships with the application, so a field a deployment's
 * plugin declares at runtime arrives the same way every other field does:
 * `/api/filters` publishes it, `registryFor` builds the registry out of the
 * list, and from there everything downstream — the parser, the suggestions,
 * the blocks, the URL — treats it like any other field.
 *
 * Which is a smaller claim than it was on 2026-08-24, and deliberately: back
 * then a plugin's field was APPENDED to six the application knew, and the
 * interesting property was that appending was enough. Since 2026-08-29 there
 * is nothing to append to — the archive's own fields come down the same wire.
 */
import { describe, expect, it } from "vitest";
import { parse } from "./parser";
import { registryFor } from "./bridge";
import { declaredField, labelOf, resolveField, type DeclaredField } from "./registry";
import { serialize } from "./serialize";
import { suggest } from "./suggest";
import { MPA_FIELDS } from "./testCorpus";

const AUTHOR: DeclaredField = {
    key: "docx.author",
    id: "docx/author",
    type: "text",
    multi: false,
    facet: false,
    operators: [":"],
    nullable: true,
    name: { de: "Verfasser", "en-US": "Author" },
    plugin: "docx@1",
};

const SHEET: DeclaredField = {
    key: "docx.sheet",
    id: "docx/sheet",
    type: "enum",
    multi: true,
    facet: true,
    operators: [":"],
    nullable: true,
    name: { de: "Blatt", "en-US": "Sheet" },
    values: [{ value: "Entwurf", label: null, docs: 3 }],
};

const registry = registryFor([...MPA_FIELDS, AUTHOR, SHEET]);

describe("a contributed field", () => {
    it("parses under its own name in either language", () => {
        for (const written of ["docx.author:Wagner", "Verfasser:Wagner", "Author:Wagner"]) {
            const ast = parse(written, registry);
            const node = ast.root;
            expect(node?.kind).toBe("filter");
            expect(node?.kind === "filter" && node.field).toBe("docx.author");
        }
    });

    it("is written back in the language of the session", () => {
        const ast = parse("Author:Wagner", registry);
        // Lowercase, because a field head in a query is not a label: the
        // declaration says the fact is called "Verfasser" and `querySpelling`
        // is what that word looks like in a grammar where nothing is
        // case-sensitive and a space separates terms.
        expect(serialize(ast.root, registry, "de")).toBe("verfasser:Wagner");
    });

    it("keeps the corpus's own fields untouched", () => {
        expect(resolveField(registry, "jahr")?.key).toBe("year");
        // And a plugin's key can never be one of the corpus's — the host
        // refuses a manifest without a namespace, so nothing here arbitrates.
        expect(registry.filter((f) => f.key === "doc_type")).toHaveLength(1);
    });

    it("carries its own name instead of an i18n key", () => {
        const field = declaredField(AUTHOR);
        const shout = (key: string) => key.toUpperCase();
        expect(labelOf(field, shout, "de")).toBe("Verfasser");
        expect(labelOf(field, shout, "en-US")).toBe("Author");
        // So does every other field — there is no i18n catalogue left to fall
        // back to, because the archive named them and not the application.
        const year = resolveField(registry, "year");
        expect(year && labelOf(year, shout, "de")).toBe("Jahr");
        // What still answers with a key is what is NOT a fact about a file:
        // the two text scopes are host syntax.
        const title = resolveField(registry, "title");
        expect(title && labelOf(title, shout)).toBe("QUERY.SCOPE.TITLE");
    });

    it("brings the values the corpus actually holds", () => {
        const field = resolveField(registry, "docx.sheet");
        expect(field?.values).toEqual([{ value: "Entwurf", label: "Entwurf" }]);
    });

    it("is offered by the suggestions like any other field", () => {
        const items = suggest("Verf", {
            registry,
            locale: "de",
            t: (key: string) => key,
            hasClauses: false,
        });
        expect(items.some((s) => s.insert === "verfasser:")).toBe(true);
    });

    it("is left out when the backend published none", () => {
        const bare = registryFor([]);
        expect(resolveField(bare, "docx.author")).toBeNull();
        // And so is everything else: a corpus whose graph declares no fields
        // has a query language with two text scopes in it, which is the honest
        // answer rather than the MPA's six.
        expect(bare.map((f) => f.key)).toEqual(["content", "title"]);
    });
});

import { describe, expect, it } from "vitest";
import { groupByProject } from "./groupHits";
import type { SearchHit } from "@/composables/usePdfList";

function hit(over: Partial<SearchHit>): SearchHit {
    return {
        filename: "bericht.pdf",
        storage_ref: "bericht.pdf",
        path: null,
        // What a row says about its report is the corpus's own declaration
        // since 2026-08-29 (`display`), so a hit carries a list and not five
        // named fields of one archive's.
        titles: [],
        facts: [],
        doc_parts: null,
        doc_part_type: null,
        snippet: "… der >>Zugversuch<< an Probe A …",
        score: -2,
        ...over,
    };
}

/** One declared fact, as the server labels it. */
function fact(id: string, value: string) {
    return { id, name: { de: id }, value };
}

describe("grouping search hits", () => {
    it("keeps two files of the same name in different projects apart", () => {
        // The failure this function exists for: grouping was by file NAME, and
        // every project's tree holds a `zugversuch.csv`.
        const groups = groupByProject([
            hit({ filename: "zugversuch.csv", file_id: 11, project_id: 1, project_name: "A" }),
            hit({ filename: "zugversuch.csv", file_id: 22, project_id: 2, project_name: "B" }),
        ]);
        expect(groups).toHaveLength(2);
        expect(groups.map((g) => g.project.project_name)).toEqual(["A", "B"]);
    });

    it("puts every matching file of one project into one card", () => {
        const groups = groupByProject([
            hit({ filename: "bericht.pdf", file_id: 1, project_id: 7, item_id: 4 }),
            hit({ filename: "bericht.pdf", file_id: 1, project_id: 7, item_id: 9 }),
            hit({ filename: "zugversuch.csv", file_id: 2, project_id: 7 }),
        ]);
        expect(groups).toHaveLength(1);
        expect(groups[0].files).toHaveLength(2);
        expect(groups[0].files[0].matches).toHaveLength(2);
        expect(groups[0].files[1].matches).toHaveLength(1);
    });

    it("takes the header metadata from the file that has any", () => {
        // The CSV matched first and nothing is stated about it; the report has
        // facts. It asked `doc_type` — one of the MPA's columns, and the wrong
        // question for a corpus that declares something else.
        const groups = groupByProject([
            hit({ filename: "zugversuch.csv", file_id: 2, project_id: 7 }),
            hit({ filename: "bericht.pdf", file_id: 1, project_id: 7, item_id: 4,
                  facts: [fact("doc_type", "Bericht"), fact("mpa_no", "881234")] }),
        ]);
        expect(groups[0].project.facts.map((f) => f.value))
            .toEqual(["Bericht", "881234"]);
        // …without reordering the files: the CSV still matched first.
        expect(groups[0].files[0].doc.filename).toBe("zugversuch.csv");
    });

    it("shows a file that matched by name with no match rows", () => {
        const groups = groupByProject([
            // What the ladder's filename step produces (see snippet.ts).
            hit({ filename: "zugversuch.csv", file_id: 2, project_id: 7,
                  snippet: ">>Match in filename<< zugversuch.csv" }),
        ]);
        expect(groups[0].files).toHaveLength(1);
        expect(groups[0].files[0].matches).toHaveLength(0);
    });

    it("gives a hit without a project a card of its own", () => {
        const groups = groupByProject([
            hit({ filename: "a.pdf", file_id: 1 }),
            hit({ filename: "b.pdf", file_id: 2 }),
        ]);
        expect(groups).toHaveLength(2);
    });

    it("keeps the order the server ranked in", () => {
        const groups = groupByProject([
            hit({ file_id: 5, project_id: 2, project_name: "second best" }),
            hit({ file_id: 1, project_id: 1, project_name: "best" }),
        ]);
        expect(groups.map((g) => g.project.project_name)).toEqual(["second best", "best"]);
    });
});

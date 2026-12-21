import { describe, expect, it } from "vitest";
import { carriesFiles, planDrop, projectNameFor, type DropMode } from "./dropImport";

function file(name: string): File {
    return new File(["x"], name);
}

/** A drag event, as far as this module looks at one. */
function drag(types: string[]): DragEvent {
    return { dataTransfer: { types } } as unknown as DragEvent;
}

describe("projectNameFor", () => {
    it("drops the extension — the file keeps it, the project has no use for it", () => {
        expect(projectNameFor(file("MPA-2024-117 Bericht.pdf")))
            .toBe("MPA-2024-117 Bericht");
    });

    it("keeps a name that is nothing but an extension", () => {
        expect(projectNameFor(file(".gitignore"))).toBe(".gitignore");
    });

    it("drops only the last one", () => {
        expect(projectNameFor(file("bericht.tar.gz"))).toBe("bericht.tar");
    });

    it("takes a name without one as it stands", () => {
        expect(projectNameFor(file("Anhang"))).toBe("Anhang");
    });
});

describe("planDrop", () => {
    const dropped = [file("A.pdf"), file("B.pdf"), file("C.png")];

    it("makes one project per file, each named after its own", () => {
        expect(planDrop(dropped, "each")).toEqual([
            { name: "A", files: [dropped[0]] },
            { name: "B", files: [dropped[1]] },
            { name: "C", files: [dropped[2]] },
        ]);
    });

    it("makes one project of all of them under the typed name", () => {
        expect(planDrop(dropped, "one", "  Bauteilpruefung  ")).toEqual([
            { name: "Bauteilpruefung", files: dropped },
        ]);
    });

    it("falls back to the first file's name — a blank field is not a refusal", () => {
        expect(planDrop(dropped, "one", "   ")).toEqual([
            { name: "A", files: dropped },
        ]);
    });

    it("leaves two files of one name as two projects of one name", () => {
        // Nothing is addressed by a project's name, and numbering them would
        // invent a name nobody dropped.
        const twice = [file("Bericht.pdf"), file("Bericht.png")];
        expect(planDrop(twice, "each").map((p) => p.name))
            .toEqual(["Bericht", "Bericht"]);
    });

    it("plans nothing for a drop that carried nothing usable", () => {
        for (const mode of ["each", "one"] as DropMode[]) {
            expect(planDrop([], mode)).toEqual([]);
            expect(planDrop([file("  ")], mode)).toEqual([]);
        }
    });
});

describe("carriesFiles", () => {
    it("knows an upload from a row being dragged about inside the tree", () => {
        expect(carriesFiles(drag(["Files"]))).toBe(true);
        expect(carriesFiles(drag(["text/plain"]))).toBe(false);
        expect(carriesFiles({} as DragEvent)).toBe(false);
    });
});

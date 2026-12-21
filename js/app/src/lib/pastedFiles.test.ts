import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

import { pastedFiles } from "./pastedFiles";

/** The part of a DataTransfer a paste handler reads. */
function clipboard(...files: File[]): DataTransfer {
    return {
        items: files.map((file) => ({ kind: "file", getAsFile: () => file })),
    } as unknown as DataTransfer;
}

const AT = new Date(2026, 9, 14, 15, 30, 12);

describe("pastedFiles", () => {
    it("names a clipboard picture after what it is and when", () => {
        const [file] = pastedFiles(
            clipboard(new File(["x"], "image.png", { type: "image/png" })),
            "Eingefügtes Bild", AT);
        expect(file.name).toBe("Eingefügtes Bild 2026-10-14 15.30.12.png");
        expect(file.type).toBe("image/png");
    });

    it("gives a nameless picture the extension its type says", () => {
        const [file] = pastedFiles(
            clipboard(new File(["x"], "", { type: "image/jpeg" })), "Pasted image", AT);
        expect(file.name).toBe("Pasted image 2026-10-14 15.30.12.jpg");
    });

    it("keeps a file that has a name of its own", () => {
        const [file] = pastedFiles(
            clipboard(new File(["x"], "Schliffbild.png", { type: "image/png" }),
                      new File(["y"], "Bericht.pdf", { type: "application/pdf" })),
            "Eingefügtes Bild", AT);
        expect(file.name).toBe("Schliffbild.png");
    });

    it("tells two pictures of one paste apart", () => {
        const names = pastedFiles(
            clipboard(new File(["x"], "image.png", { type: "image/png" }),
                      new File(["y"], "image.png", { type: "image/png" })),
            "Pasted image", AT).map((f) => f.name);
        expect(new Set(names).size).toBe(2);
    });

    it("finds nothing in a paste of text", () => {
        const text = {
            items: [{ kind: "string", getAsFile: () => null }],
        } as unknown as DataTransfer;
        expect(pastedFiles(text, "Pasted image", AT)).toEqual([]);
        expect(pastedFiles(null, "Pasted image", AT)).toEqual([]);
    });
});

describe("the chat composer takes a pasted picture", () => {
    const src = fileURLToPath(new URL("..", import.meta.url));
    const composer = readFileSync(join(src, "components/agent/AgentComposer.vue"), "utf8");

    it("listens for a paste and attaches what it carries", () => {
        expect(composer).toMatch(/@paste="onPaste"/);
        expect(composer).toMatch(/pastedFiles\(/);
        expect(composer).toMatch(/attachFiles\(files\)/);
    });
});

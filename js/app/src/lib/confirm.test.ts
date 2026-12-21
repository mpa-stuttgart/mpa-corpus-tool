import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { askConfirm, pendingConfirm } from "./confirm";

/** Every source file of the page and of the packages it draws. */
function sources(dir: string, out: string[] = []): string[] {
    for (const name of readdirSync(dir)) {
        if (name === "node_modules" || name === "dist") continue;
        const path = join(dir, name);
        if (statSync(path).isDirectory()) sources(path, out);
        else if (/\.(vue|ts)$/.test(name) && !/\.test\.ts$/.test(name)) out.push(path);
    }
    return out;
}

describe("a question before an act (the house asks, not the browser)", () => {
    it("is answered by the button that names the act", async () => {
        const answer = askConfirm({ title: "Projekt löschen", action: "Löschen", destructive: true });
        expect(pendingConfirm.value?.action).toBe("Löschen");
        pendingConfirm.value?.answer(true);
        expect(await answer).toBe(true);
        expect(pendingConfirm.value).toBeNull();
    });

    it("a second question answers the first with no", async () => {
        const first = askConfirm({ title: "a", action: "A" });
        const second = askConfirm({ title: "b", action: "B" });
        expect(await first).toBe(false);
        expect(pendingConfirm.value?.title).toBe("b");
        pendingConfirm.value?.answer(false);
        expect(await second).toBe(false);
    });

    it("no page opens the browser's own dialog", () => {
        const root = fileURLToPath(new URL("../../../", import.meta.url));
        const offenders = ["app/src", "corpus-pipeline-editor/src", "pdf-plugin-ui/src",
                           "image-plugin-ui/src", "office-plugin-ui/src",
                           "plaintext-plugin-ui/src"]
            .flatMap((dir) => sources(join(root, dir)))
            .filter((path) => /(^|[^.\w])(window\.)?(alert|confirm|prompt)\(/m.test(
                readFileSync(path, "utf-8").replace(/^\s*(\/\/|\*).*$/gm, "")));
        expect(offenders).toEqual([]);
    });
});

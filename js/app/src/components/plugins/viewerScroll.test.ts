import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const js = fileURLToPath(new URL("../../../..", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(js, ...parts), "utf8");

/**
 * A viewer scrolls without the operating system's bar. Two ways it came back:
 * the docx and pptx engines scroll in a box of their own, and the drawn thumb
 * of the PDF reader ended 1 px below its track, which made the host's box
 * around the reader scrollable at the end of a report (an overlay bar shows
 * only while its box scrolls, so it appeared only there).
 */
describe("a viewer scrolls without the operating system's bar", () => {
    for (const file of ["PluginViewer.vue", "ItemViewer.vue"]) {
        it(`${file} hides the bar of the box a viewer sits in and draws the app's`, () => {
            const source = read("app", "src", "components", "plugins", file);
            expect(source).toContain('class="scrollbar-none min-h-0 flex-1 overflow-auto"');
            expect(source).toContain("<ScrollThumb");
        });
    }

    it("the office reader draws its thumb over the engine's column", () => {
        expect(read("office-plugin-ui", "src", "engines.ts")).toContain('classList.add("scrollbar-none")');
        expect(read("office-plugin-ui", "src", "OfficeReader.vue")).toContain("<ScrollThumb");
    });

    it("the text reader draws its thumb over its column", () => {
        const source = read("plaintext-plugin-ui", "src", "TextReader.vue");
        expect(source).toContain("scrollbar-none");
        expect(source).toContain("<ScrollThumb");
    });

    for (const thumb of [
        ["pdf-plugin-ui", "src", "ui", "ScrollThumb.vue"],
        ["office-plugin-ui", "src", "ui", "ScrollThumb.vue"],
        ["plaintext-plugin-ui", "src", "ui", "ScrollThumb.vue"],
        ["corpus-pipeline-editor", "src", "ui", "scroll-area", "ScrollThumb.vue"],
    ]) {
        it(`${thumb[0]}'s thumb stays inside its track`, () => {
            const source = read(...thumb);
            expect(source).toContain("clientHeight.value - TRACK_INSET_PX - thumbHeight.value");
            expect(source).toContain("overflow-hidden");
        });
    }
});

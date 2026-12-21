import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const src = fileURLToPath(new URL("..", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(src, ...parts), "utf8");

describe("dictation surfaces", () => {
    it("uses one subtle control", () => {
        const button = read("components", "DictationButton.vue");
        expect(button).toContain('variant="ghost"');
        expect(button).toContain('size="icon-sm"');
        expect(button).toContain(':aria-pressed="recording"');
        expect(button).toContain("text-muted-foreground/75");
        expect(button).toContain("busy || (disabled && !recording)");
    });

    for (const file of [
        "AgentComposer.vue",
        "ComparisonView.vue",
        "ComparisonPanel.vue",
        "AgentMessage.vue",
        "HistoryDialog.vue",
    ]) {
        it(`${file} offers dictation`, () => {
            expect(read("components", "agent", file)).toContain("<DictationButton");
        });
    }

    // Both histories search through the one shared dialog, dictation included.
    for (const file of ["ChatHistoryDialog.vue", "ComparisonHistoryDialog.vue"]) {
        it(`${file} offers dictation through the shared history dialog`, () => {
            expect(read("components", "agent", file)).toContain("<HistoryDialog");
        });
    }

    it("GroupPrompts.vue offers dictation beside the holdings and every prompt", () => {
        // The holdings field is its own editor since 2026-11-30 (it saves on
        // its own, after saying what it recomputes), with its own button.
        const prompts = read("components", "groups", "GroupPrompts.vue");
        expect(prompts.match(/<DictationButton/g)).toHaveLength(1);
        expect(prompts).toContain("appendDictation");
        const holdings = read("components", "groups", "HoldingsEditor.vue");
        expect(holdings.match(/<DictationButton/g)).toHaveLength(1);
        expect(holdings).toContain("appendDictation");
    });

    // The editor is a package and cannot import the button; the host hands it
    // over, and the prompt box of a step draws what it was handed.
    it("the pipeline editor's prompt box offers the host's dictation", () => {
        const main = read("main.ts");
        expect(main).toContain("dictation: { button: DictationButton, append: appendDictation }");
        const field = readFileSync(join(src, "..", "..", "corpus-pipeline-editor", "src",
            "components", "pipelines", "ParamField.vue"), "utf8");
        expect(field).toContain(':is="dictation.button"');
        expect(field).toContain("dictation.append(");
    });

    it("SearchInput.vue offers dictation for research and list searches", () => {
        const search = read("components", "search", "SearchInput.vue");
        expect(search).toContain("<DictationButton");
        expect(search).toContain('v-model:active="dictationActive"');
        expect(search).toContain(':disabled="dictationActive"');
    });
});

describe("compact composers", () => {
    it("keeps a long passage in a bounded quote instead of the prompt", () => {
        const quotes = read("components", "agent", "ComposerQuotes.vue");
        const composer = read("components", "agent", "AgentComposer.vue");

        expect(quotes).toContain("max-h-24");
        // The unfolded passage is an editor now, bounded like the read-only
        // box before it: it grows to ten lines and scrolls inside.
        expect(quotes).toContain("max-h-40");
        expect(quotes).toContain("truncate");
        expect(composer).toContain("flex-wrap");
        expect(composer).toContain("min-w-0");
    });

    it("keeps narrow comparison controls usable", () => {
        const panel = read("components", "agent", "ComparisonPanel.vue");
        expect(panel).toContain("flex flex-wrap items-end gap-2");
        expect(panel).toContain("min-w-0 basis-32 flex-1");
    });
});

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * Feedback from anywhere (2026-11-24): a button in the rail's bottom group,
 * a dialog that dictates like every prose field and says what it sends, and
 * the global admin's tab that reads the notes.
 */
const read = (rel: string) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf-8");

describe("feedback", () => {
    it("is a button in the rail's bottom group, for everybody", () => {
        const rail = read("../sidebar/SidebarRail.vue");
        const template = rail.slice(rail.indexOf("<template>"));
        const bottom = template.slice(template.indexOf('<div class="flex-1" />'));
        expect(bottom).toContain("data-rail-feedback");
        expect(bottom.indexOf("data-rail-feedback")).toBeLessThan(bottom.indexOf("<TourMenu"));
        expect(template).toContain('<FeedbackDialog v-model:open="feedbackDialogOpen" />');
        const button = bottom.slice(0, bottom.indexOf("data-rail-feedback"));
        expect(button.slice(button.lastIndexOf("<SidebarRailButton"))).not.toContain("v-if");
    });

    it("dictates and says what travels with the words", () => {
        const dialog = read("./FeedbackDialog.vue");
        expect(dialog).toContain("<DictationButton");
        expect(dialog).toContain("appendDictation(text.value, words)");
        expect(dialog).toContain("data-feedback-location");
        // Taken as the dialog opens, from the page as a whole.
        expect(dialog).toContain("location.value = takeLocation();");
        expect(dialog).toContain("route.fullPath");
        expect(dialog).toContain("agent.chatId.value");
        expect(dialog).toContain("viewer.target");
    });

    it("reads back what its writer sent, from the dialog itself", () => {
        const dialog = read("./FeedbackDialog.vue");
        expect(dialog).toContain("data-feedback-show-mine");
        expect(dialog).toContain("/api/feedback/mine");
        expect(dialog).toContain("data-feedback-state");
        // Opening the dialog is writing, whatever it showed last time.
        expect(dialog).toContain('mode.value = "write";\n}, { immediate: true });');
    });

    it("is read on a tab beside the accounts and the groups", () => {
        expect(read("../users/PeopleTabs.vue")).toContain('feedback: "admin-feedback"');
        expect(read("./FeedbackView.vue")).toContain('<PeopleTabs current="feedback" />');
    });
});

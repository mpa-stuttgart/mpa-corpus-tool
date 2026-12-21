import { describe, expect, it } from "vitest";
import { feedbackLocation } from "./feedbackLocation";

describe("feedbackLocation", () => {
    it("carries the page, the chat, the document and the group", () => {
        const loc = feedbackLocation({
            fullPath: "/chat/abc?q=naht",
            routeName: "chat",
            href: "https://host/mpa/chat/abc?q=naht",
            title: "MPA-Corpus",
            group: { id: 3, name: "Werkstoffe" },
            chatId: "abc",
            document: { file: "Bericht.pdf", fileId: 7, place: "Seite 3" },
            columns: ["sources", "agent", "document"],
            viewport: { width: 1440.4, height: 900 },
            language: "de",
            userAgent: "UA",
        });
        expect(loc).toEqual({
            path: "/chat/abc?q=naht",
            route: "chat",
            url: "https://host/mpa/chat/abc?q=naht",
            title: "MPA-Corpus",
            group: { id: 3, name: "Werkstoffe" },
            chat: "abc",
            document: { file: "Bericht.pdf", fileId: 7, place: "Seite 3" },
            columns: ["sources", "agent", "document"],
            viewport: "1440×900",
            language: "de",
            userAgent: "UA",
        });
    });

    it("says only what is known", () => {
        const loc = feedbackLocation({
            fullPath: "",
            routeName: Symbol("anonymous"),
            href: "https://host/",
            group: null,
            chatId: null,
            document: { file: "Notiz.docx", fileId: null, place: null },
            columns: [],
        });
        expect(loc).toEqual({
            path: "/",
            url: "https://host/",
            document: { file: "Notiz.docx" },
        });
    });
});

import { describe, expect, it } from "vitest";
import { conversionErrorOf, isEncrypted, loadErrorOf, messages, retries } from "./messages";

/** What the reader says when a Word 97–2003 file will not show (2026-10-24):
 *  never again "not converted yet", which left nothing to do. */
describe("the reader's failures", () => {
    it("tells a file the converter refuses from a converter that is away", () => {
        expect(conversionErrorOf(422)).toBe("unconvertible");
        expect(conversionErrorOf(503)).toBe("converterAway");
        expect(conversionErrorOf(404)).toBe(loadErrorOf(404));
    });

    it("does not convert an encrypted file: LibreOffice cannot open it either", () => {
        expect(isEncrypted(Object.assign(new Error("x"), { code: "unsupported-encryption" })))
            .toBe(true);
        expect(isEncrypted(Object.assign(new Error("x"), { code: "unsupported-content" })))
            .toBe(false);
        expect(isEncrypted(new Error("parser crashed"))).toBe(false);
    });

    it("offers loading again only where that can change the outcome", () => {
        expect(retries("converterAway")).toBe(true);
        expect(retries("unconvertible")).toBe(false);
        expect(retries("encrypted")).toBe(false);
    });

    it("says every failure in both languages", () => {
        for (const why of ["unconvertible", "converterAway", "encrypted"] as const) {
            expect(messages.de.errors[why]).toBeTruthy();
            expect(messages["en-US"].errors[why]).toBeTruthy();
        }
        expect(JSON.stringify(messages)).not.toContain("unconverted");
    });
});

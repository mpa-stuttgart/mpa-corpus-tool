import { describe, expect, it } from "vitest";
import { UI_SCOPE } from "./index";
import { scopeCss } from "./scope";

/**
 * A plugin's stylesheet lands in the host's document. These are the shapes
 * Tailwind actually emits, and what each has to become so that the sheet paints
 * the plugin and nothing else.
 */
describe("scoping a plugin's stylesheet", () => {
    it("puts every utility under the scope, so it stops matching the host", () => {
        const out = scopeCss("@layer utilities { .px-3 { padding-inline: 12px } }");
        // The whole point: no `.px-3` is left that could reach the host's own
        // inputs, so every one of them carries the scope.
        expect(out.match(/\.px-3/g)).toHaveLength(1);
        expect(out).toContain(`.${UI_SCOPE} .px-3`);
    });

    it("outranks the host inside the plugin, which is the other half", () => {
        // `.mpa-plugin-ui .px-3` is 0-2-0 against the host's 0-1-0, so within a
        // viewer the plugin's own sheet wins whichever of the two ships a
        // class — the reason ordering the layers would not have done.
        expect(scopeCss(".pl-8 { padding-left: 2rem }"))
            .toBe(`.${UI_SCOPE} .pl-8 { padding-left: 2rem }`);
    });

    it("moves the theme off the document root rather than nowhere", () => {
        // `.scope :root` matches nothing at all. On the scope element the
        // variables still inherit down to everything the plugin draws — and
        // stop being statements about the host's document.
        const out = scopeCss("@layer theme { :root, :host { --spacing: .25rem } }");
        expect(out).toContain(`.${UI_SCOPE} {`);
        expect(out).not.toContain(":root");
        // `:root` and `:host` are the same element here; it is written once.
        expect(out.match(new RegExp(`\\.${UI_SCOPE}`, "g"))).toHaveLength(1);
    });

    it("leaves the steps of an animation alone", () => {
        // `to` and `0%` are not selectors, and scoping them silently kills
        // every animation the plugin ships.
        const out = scopeCss("@keyframes spin { from { rotate: 0deg } to { rotate: 360deg } }");
        expect(out).toBe("@keyframes spin { from { rotate: 0deg } to { rotate: 360deg } }");
    });

    it("reaches into the at-rules Tailwind wraps its output in", () => {
        const out = scopeCss(
            "@layer properties { @supports (top: 1px) { *, :before { --tw-x: initial } } }");
        expect(out).toContain(`.${UI_SCOPE} *`);
        expect(out).toContain(`.${UI_SCOPE} :before`);
    });

    it("scopes a media query's contents, not the query", () => {
        const out = scopeCss("@media (min-width: 40rem) { .container { max-width: 40rem } }");
        expect(out).toContain("@media (min-width: 40rem)");
        expect(out).toContain(`.${UI_SCOPE} .container`);
    });
});

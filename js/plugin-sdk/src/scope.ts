/**
 * Keeping a plugin's stylesheet inside the plugin.
 *
 * A browser module is loaded into the HOST's page and its stylesheet is
 * attached to the host's `<head>`, after the application's own. Both are built
 * with Tailwind, so both emit `.px-3`, `.flex`, `.absolute` — the same class
 * names, in the same `@layer utilities`, and within one layer the later sheet
 * wins. The plugin's copy therefore lands on top of the application's, on the
 * application's own markup.
 *
 * The values are identical, so most of it is invisible. What is not invisible
 * is ORDER between utilities that overlap. Tailwind emits `.px-3` before
 * `.pl-8` on purpose, so `class="px-3 pl-8"` gives a left padding of 32px. Load
 * a second sheet that contains `.px-3` and not `.pl-8`, and that `.px-3` is now
 * the last rule in the layer: every input in the application built that way
 * loses its left padding. In this application it was the search field — the
 * magnifier sat on top of the first letter of the placeholder, on every page,
 * from the moment any plugin loaded. Nothing in either build is wrong; they
 * simply must not share a cascade.
 *
 * So they do not. Every selector this emits is prefixed with a class the host
 * puts on the element it mounts a viewer in, which does two things at once:
 * the rules no longer MATCH anything of the host's, and inside the viewer they
 * outrank the host's utilities on specificity (`.mpa-plugin-ui .px-3` is 0-2-0
 * against 0-1-0) — so a plugin's own markup is painted by the plugin's own
 * sheet, whichever of the two ships a given class.
 *
 * Ordering the layers instead does not work, in either direction: whichever
 * sheet loses, it loses on the OTHER one's markup too, and the same overlap
 * (`px` against `pl`) then breaks the other side. Scope is the only cut that
 * separates them.
 */
import postcss, { type AtRule, type ChildNode, type Container,
                 type Document, type Rule } from "postcss";
import type { Plugin } from "vite";

import { UI_SCOPE } from "./index.ts";

/** Selectors that address the document root. A plugin's theme variables are
 *  declared on these; moved to the scope element they still inherit down to
 *  everything the plugin draws, and stop being declarations about the host's
 *  document. */
const ROOTS = new Set([":root", ":host", "html", "body"]);

function inKeyframes(node: ChildNode): boolean {
    for (let p: Container | Document | undefined = node.parent; p; p = p.parent) {
        if (p.type === "atrule" && /keyframes$/.test((p as AtRule).name)) return true;
    }
    return false;
}

function scopeSelector(selector: string, scope: string): string {
    const trimmed = selector.trim();
    if (!trimmed) return selector;
    // `:root { --x: … }` becomes `.scope { --x: … }` rather than
    // `.scope :root`, which would match nothing at all.
    if (ROOTS.has(trimmed)) return `.${scope}`;
    return `.${scope} ${trimmed}`;
}

/** The rewrite itself, exported so it can be tested without a build. */
export function scopeCss(css: string, scope: string = UI_SCOPE): string {
    const root = postcss.parse(css);
    root.walkRules((rule: Rule) => {
        // A keyframe step is `0%`/`from`, not a selector.
        if (inKeyframes(rule)) return;
        // Deduplicated: `:root, :host` are two ways of saying the same thing
        // and both become the scope, which would otherwise be written twice.
        rule.selectors = [...new Set(rule.selectors.map((s) => scopeSelector(s, scope)))];
    });
    return root.toString();
}

/**
 * Vite plugin: scope this module's stylesheet as it is emitted.
 *
 * Put it after `tailwindcss()` in `plugins`. It rewrites the CSS assets of the
 * bundle and touches nothing else, so what a plugin author writes — plain
 * Tailwind classes in plain components — does not change.
 */
export function scopedStyles(scope: string = UI_SCOPE): Plugin {
    return {
        name: "mpa-scoped-plugin-styles",
        // After vite's own css plugin: the stylesheet is only added to the
        // bundle during generateBundle, so a rewrite ordered before it finds
        // no CSS and silently does nothing.
        enforce: "post",
        generateBundle(_options, bundle) {
            for (const file of Object.values(bundle)) {
                if (file.type !== "asset" || !file.fileName.endsWith(".css")) continue;
                const css = typeof file.source === "string"
                    ? file.source
                    : new TextDecoder().decode(file.source);
                file.source = scopeCss(css, scope);
            }
        },
    };
}

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * A tooltip around another floating element's trigger (2026-11-14).
 *
 * Every reka trigger registers itself as the anchor of the NEAREST popper
 * context. Inside `<Tooltip>` that is the tooltip's, so a popover or menu
 * whose trigger sits under a `TooltipTrigger` never gets an anchor of its own
 * and opens off-screen (`translate(0, -200%)`): the group switcher and the
 * context meter both did. Such a file hands its content the trigger as
 * `:reference`. A select's trigger is one too (2026-11-24): the comparison's
 * data-state picker had its tooltip outside the select, so the menu took the
 * anchor and the tooltip had none.
 */

function vueFiles(dir: string, out: string[] = []): string[] {
    for (const name of readdirSync(dir)) {
        if (name === "node_modules" || name === "dist") continue;
        const path = join(dir, name);
        if (statSync(path).isDirectory()) vueFiles(path, out);
        else if (name.endsWith(".vue")) out.push(path);
    }
    return out;
}

const FLOATING_TRIGGER = /<(PopoverTrigger|DropdownMenuTrigger|HoverCardTrigger|SelectTrigger)\b/;

/** The floating triggers that sit inside a `<TooltipTrigger>` block. */
function triggersUnderATooltip(src: string): string[] {
    const found: string[] = [];
    const open = /<TooltipTrigger\b[^>]*>/g;
    for (let m = open.exec(src); m; m = open.exec(src)) {
        const end = src.indexOf("</TooltipTrigger>", m.index);
        const inner = src.slice(m.index + m[0].length, end < 0 ? undefined : end);
        const hit = inner.match(FLOATING_TRIGGER);
        if (hit) found.push(hit[1]);
    }
    return found;
}

describe("a tooltip around a popover's trigger", () => {
    it("is recognised", () => {
        expect(triggersUnderATooltip(
            "<TooltipTrigger as-child><PopoverTrigger>x</PopoverTrigger></TooltipTrigger>",
        )).toEqual(["PopoverTrigger"]);
        expect(triggersUnderATooltip(
            "<PopoverTrigger as-child><TooltipTrigger>x</TooltipTrigger></PopoverTrigger>",
        )).toEqual([]);
    });

    it("leaves the popover its anchor through `:reference`", () => {
        const root = fileURLToPath(new URL("../../../../../", import.meta.url));
        const offenders = ["app/src", "corpus-pipeline-editor/src"]
            .flatMap((dir) => vueFiles(join(root, dir)))
            .filter((path) => {
                const src = readFileSync(path, "utf-8");
                return triggersUnderATooltip(src).length > 0 && !/:reference=/.test(src);
            });
        expect(offenders).toEqual([]);
    });
});

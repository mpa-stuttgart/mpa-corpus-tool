/**
 * What a citation points at.
 *
 * `[Quelle 3]` used to mean "report X, page 7". Since stage 7 it carries an
 * ADDRESS: the file, the generation those bytes were, the item and the item's
 * locator. That buys two things a page number cannot:
 *
 *   * a citation into something that has no pages at all — a sheet, a slide, a
 *     part of a kind a plugin invented — lands somewhere;
 *   * a citation into a report that has since been re-read can be told from one
 *     into the report as it is now, exactly, without consulting a clock.
 *
 * The locator is the shape the content TYPE declares, and nothing here reads
 * it: the host owns citation identity and hands the locator to whoever owns the
 * type. There was one exception, `pageOf`, for the surfaces that were
 * page-shaped themselves — a list showing "S. 12", a viewer opened at a number.
 * Both ask the owner now ({@link renderLocator}, `focus.item`), so nothing in
 * the browser reads a locator field by name.
 */
import { apiUrl } from "./apiBase";

/** The address of one item, as the backend emits it beside every citation.
 *  Every field optional: every citation stored before stage 7 has no
 *  address. */
export interface ItemAddress {
    file_id?: number;
    file_version?: number;
    item_type?: string;
    item_id?: number;
    locator?: Record<string, unknown>;
}

/** The FILE itself, with no place inside it. The address a corpus listing and a
 *  filename match carry: the row IS the report, and there is nothing in it to
 *  point at. */
export const FILE_TYPE = "mpa/file";
/** The namespace the ENGINE'S own types live in, and the one id no plugin may
 *  have (`mpa_corpus.content.ENGINE`, enforced in `plugins.parse`). */
export const ENGINE_NS = "mpa";

/**
 * Which plugin contributed a type — empty for one the engine ships.
 *
 * A RULE and not a list. This was `[mpa/file, mpa/page, mpa/figure]`, which is
 * the same answer only for as long as those are the three, and the browser is
 * the last place that would find out they are not: a type it has never heard
 * of arrives in a citation from a plugin that was installed this morning.
 * Since every contributed type is `{plugin_id}/{name}` and `mpa` is refused as
 * a plugin id, the prefix answers it with nothing to keep in step.
 */
export function ownerOfType(type: string | undefined | null): string {
    const prefix = (type ?? "").split("/", 1)[0];
    return prefix === "" || prefix === ENGINE_NS ? "" : prefix;
}

export function isBuiltinType(type: string | undefined | null): boolean {
    return !type || ownerOfType(type) === "";
}

/**
 * Does this address name a part somebody DREW, or a place in a file?
 *
 * A part is opened by the plugin that owns its type, and that is now all of
 * them — `mpa/page` included, since the reader that used to answer for the
 * built-ins became the PDF plugin's, and the crops of a page since the
 * detection followed it there (2026-08-24). One case is left, and it is
 * structural rather than a list that grows:
 *
 *   * `mpa/file` is the file. A corpus listing addresses every row this way,
 *     and so does a hit on a filename — what matched is the report, not a
 *     place in it. There is no viewer to ask for, because there is nothing
 *     inside to point at.
 *
 * It opens the file, focused where the locator says. Asking a registry for a
 * viewer of `mpa/file` was asking a question with no possible answer, and the
 * whole corpus list gave it: every report opened as "no view for mpa/file".
 *
 * `mpa/figure` was the second case, for a real reason: the host cut those
 * crops itself and no manifest claimed the type, so a citation into one had
 * nowhere to go but the file. Now the plugin that makes them claims them, and
 * a crop opens the report at its page like any other part — from the same
 * declaration, instead of from a name written out here.
 */
export function opensAsFile(address: ItemAddress): boolean {
    return !address.item_type || address.item_type === FILE_TYPE;
}

/**
 * Are these two addresses the same place?
 *
 * The item, and the item alone: two generations of one report have the same
 * page 7 and are not the same thing to cite, but a find is the same find
 * whichever arm of the retrieval produced it. Undefined on either side is
 * false — a citation with no address is not "the same place" as anything, it
 * is a citation that never learned where it pointed.
 *
 * This is what the lists compare to mark the open find. They compared page
 * numbers, which is a comparison only a report can take part in.
 */
export function sameItem(a: ItemAddress | null | undefined,
                         b: ItemAddress | null | undefined): boolean {
    if (!a || !b) return false;
    if (!a.item_type || a.item_id == null) return false;
    return a.item_type === b.item_type && a.item_id === b.item_id;
}

/**
 * Where the picture of an item comes from.
 *
 * One door, whatever the type. The host asks the type how it gets a picture of
 * one of these (`ContentType.visual`) and either cuts it out of the report
 * itself or asks the plugin that owns the type.
 *
 * There was a second answer, `/api/figure/{id}`, for the crops of a PDF — a
 * route named after one type, reading `figures JOIN pages JOIN files`. It went
 * with that table (2026-08-24). The type is REQUIRED here: guessing one names
 * somebody else's plugin in a URL, and every payload carries it.
 *
 * The rule lives here rather than at each `<img>` because there are four of
 * them — the inline figure in an answer, the tool step, the lightbox, the
 * sources list — and a fifth would otherwise be written out again and be
 * silently wrong for every contributed picture.
 */
export function pictureUrl(id: number, itemType: string): string {
    return apiUrl(`/api/items/${itemType}/${id}/media`);
}

/** Longest rendered place, mirroring the host's own cap (`content.MAX_LABEL`):
 *  a template comes from a third party and is shown in a list. */
export const MAX_LABEL = 120;

const FIELD = /\{([A-Za-z_][A-Za-z0-9_]*)\}/g;

/**
 * Where an item sits, in words, from the template its type declared.
 *
 * The same rendering the host does server-side (`mpa_corpus.content
 * .render_locator`), because the same citation is read in two places: by the
 * model, in the prompt, and by a person, in this list. Two spellings of one
 * place would be two answers to "which page was that".
 *
 * Undefined for everything the type's owner has not said — no template, or a
 * template naming a field the locator does not carry. Half a label with the
 * braces showing is worse than none, and the caller has its own fallback.
 */
export function renderLocator(
    templates: Record<string, string> | undefined,
    locator: Record<string, unknown> | undefined,
    locale: string,
): string | undefined {
    if (!templates) return undefined;
    const template = templates[locale] ?? templates.de ?? Object.values(templates)[0];
    if (!template) return undefined;
    let missing = false;
    const rendered = template.replace(FIELD, (_all, field: string) => {
        const value = locator?.[field];
        if (value === undefined || value === null) {
            missing = true;
            return "";
        }
        return String(value);
    });
    if (missing) return undefined;
    return rendered.trim().slice(0, MAX_LABEL) || undefined;
}

/**
 * One citation bracket in an answer, as the renderer and the swarm ledger both
 * read it. The canonical form is `[Quelle N]`; a bracket may also hold a comma
 * list or a range (`[Quelle 4, 5]`, `[1-3]`), and the model repeats the word
 * inside a list as often as not (`[Quelle 16, Quelle 39]`) — every element may
 * carry it. Group 1 is the body; expand it with {@link expandCitationBody}.
 * A fresh expression per call, since a global one carries `lastIndex`.
 *
 * Mirrors `CITE_RE` in `backend/services/citations.py`.
 */
export function citationBracket(): RegExp {
    const item = String.raw`(?:Quelle\s+)?\d+(?:\s*[-–]\s*\d+)?`;
    return new RegExp(String.raw`\[(${item}(?:\s*,\s*${item})*)\]`, "gi");
}

/**
 * The source numbers a citation bracket body names, de-duplicated, order
 * preserved: `"1-3, Quelle 7"` -> `[1, 2, 3, 7]`.
 */
export function expandCitationBody(body: string): number[] {
    const out: number[] = [];
    const seen = new Set<number>();
    const push = (n: number) => {
        if (!seen.has(n)) {
            seen.add(n);
            out.push(n);
        }
    };
    for (const raw of body.split(",")) {
        const part = raw.trim().replace(/^Quelle\s+/i, "");
        const range = part.match(/^(\d+)\s*[-–]\s*(\d+)$/);
        if (range) {
            const a = Number(range[1]);
            const b = Number(range[2]);
            const step = a <= b ? 1 : -1;
            for (let n = a; step > 0 ? n <= b : n >= b; n += step) push(n);
        } else if (/^\d+$/.test(part)) {
            push(Number(part));
        }
    }
    return out;
}

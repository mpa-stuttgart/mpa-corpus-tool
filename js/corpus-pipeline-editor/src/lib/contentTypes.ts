/**
 * Naming a content type on the surface.
 *
 * The name comes from the REGISTRY, not from the editor's own catalogue. Until
 * now the three units were translated through `pipeline.unit.document|page|
 * figure`, which works exactly as long as the set is closed — and the point of
 * content types is that it is not: a plugin contributes `xlsx/sheet` and the
 * editor has no translation for it, nor any way to get one.
 *
 * So the type carries its names and the editor picks the one for the active
 * locale. The fallbacks go from the exact locale, to its language, to English,
 * to whatever the type declared first, to the bare id — an id is a poor label
 * but it is the truth, and rendering nothing would be worse.
 */
import type { ContentTypeSpec } from "../stores/pipelines";
import { apiUrl } from "./apiUrl";

/** The one type the engine names itself: a whole file. Spelled once, because
 *  "does this step work on a file or on something inside one" decides which
 *  surface a step gets, and a literal per call site is where the two would
 *  come apart. */
export const FILE_TYPE = "mpa/file";

export function contentTypeName(
    spec: ContentTypeSpec | undefined,
    locale: string,
    id?: string,
): string {
    if (!spec) return id ?? "";
    const names = spec.name ?? {};
    const language = locale.split("-")[0];
    return (
        names[locale] ??
        names[language] ??
        Object.entries(names).find(([k]) => k.split("-")[0] === language)?.[1] ??
        names["en-US"] ??
        names["en"] ??
        Object.values(names)[0] ??
        spec.id
    );
}

/**
 * What SEVERAL of them are called — the word that goes beside a count.
 *
 * Same fallback chain as {@link contentTypeName}, run over the plural names
 * first and over the singular second. A type that declared only a singular is
 * answered with it: pluralising somebody else's word in somebody else's
 * language is not a rule this surface gets to invent, and "12 Blatt" is a
 * smaller lie than "12 Seiten".
 */
export function contentTypeUnit(
    spec: ContentTypeSpec | undefined,
    locale: string,
    id?: string,
): string {
    if (!spec) return id ?? "";
    const plural = spec.name_plural ?? {};
    const language = locale.split("-")[0];
    return (
        plural[locale] ??
        plural[language] ??
        Object.entries(plural).find(([k]) => k.split("-")[0] === language)?.[1] ??
        plural["en-US"] ??
        plural["en"] ??
        Object.values(plural)[0] ??
        contentTypeName(spec, locale, id)
    );
}

/**
 * What `step_results.target_kind` holds for items of this type — the value the
 * trace and example routes are addressed with.
 *
 * Read off the registry rather than derived from the id, because for the three
 * built-ins it is NOT the id: those rows were written before types existed and
 * still carry `document` / `page` / `figure`.
 */
export function targetKindOf(
    spec: ContentTypeSpec | undefined,
    id?: string,
): string {
    return spec?.target_kind ?? id ?? "";
}

/**
 * May a step producing `fromType` feed a step reading `toType`?
 *
 * The client-side twin of `mpa_corpus.content.connectable`, and deliberately a
 * twin rather than the authority: the server validates before a graph is
 * published, this only stops the connection being drawn in the first place. Two
 * types on different branches — a `pdf/page` and an `xlsx/sheet`, both parts of
 * a file, neither containing the other — have no relation the derivation can
 * follow, so items on one side would arrive at nothing. Forever, with no error
 * anywhere, which is why it is worth catching at the gesture.
 */
export function connectable(
    byId: Record<string, ContentTypeSpec>,
    fromType: string,
    toType: string,
): boolean {
    if (fromType === toType) return true;
    if (!byId[fromType] || !byId[toType]) return true;   // unknown: not our complaint
    return descendsFrom(byId, fromType, toType) || descendsFrom(byId, toType, fromType);
}

function descendsFrom(
    byId: Record<string, ContentTypeSpec>,
    id: string,
    ancestor: string,
): boolean {
    const seen = new Set<string>([id]);
    let current = byId[id]?.parent ?? null;
    // Cycles are broken rather than followed: the registry can be filled from
    // manifests, and a walk that does not terminate is the worse failure.
    while (current && !seen.has(current)) {
        if (current === ancestor) return true;
        seen.add(current);
        current = byId[current]?.parent ?? null;
    }
    return false;
}


/**
 * Where a picture of one item comes from.
 *
 * One door, whatever the type: the host asks the type how it gets a picture of
 * one of these and either cuts it out of the report itself or asks the plugin
 * that owns the type. There was a second, `/api/figure/{id}`, for the crops of
 * a PDF — a route named after one type — and it went with that type's table
 * (2026-08-24).
 *
 * The type is REQUIRED. Guessing one names somebody else's plugin in a URL,
 * and the payloads all carry it: the server resolves it, because a step's
 * declared input may be a facet rather than a type.
 */
export function pictureUrl(id: number, itemType: string, width?: number): string {
    // `width` is the pixel size the caller will SHOW. The renderer sizes the
    // raster for it — a 36-px thumbnail must not cost a full page at 110 dpi.
    const w = width ? `?w=${Math.round(width)}` : "";
    return apiUrl(`/api/items/${itemType}/${id}/media${w}`);
}

/** Whether a step's items can be shown as pictures at all — the flag the runs
 *  panel lays a thumbnail slot out on. `visual` comes from the registry, so a
 *  plugin's type answers for itself. */
export function hasPicture(spec: ContentTypeSpec | undefined): boolean {
    return Boolean(spec?.visual);
}

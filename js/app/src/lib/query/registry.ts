/**
 * The query language's registry — the fields a query may name.
 *
 * NOTHING ABOUT THE CORPUS IS IN THIS FILE ANY MORE (2026-08-29). Six entries
 * stood here — `doc_type`, `process`, `material_group`, `standard`, `customer`,
 * `year` — derived, as the module used to say, from an existing UI control. The
 * control was the MPA's filter bar, so the query language of every deployment
 * was the MPA's: a department that indexed contracts could type `verfahren:`
 * and not `mandant:`, whatever its own pipeline extracted.
 *
 * A field is declared by the step that states it now (`mpa_corpus.fields`), and
 * `GET /api/filters` publishes what the adopted data set declares — its key,
 * its type, its name per language, the further spellings it answers to and, for
 * a closed list, its values. {@link declaredField} turns one of those into a
 * registry entry, and the whole registry is that plus the two below.
 *
 * What stays static is what is NOT a fact about a file: `content` and `title`
 * carry a `textScope` and turn into search TERMS (`titel:zugversuch`), not into
 * a filter clause. They are host syntax — where a term is looked for — and no
 * data set declares them.
 *
 * The parser also supports `date`, `boolean` and `ref` fields (they are part of
 * the contract and covered by the test fixtures). Nothing declares one today;
 * the day something does, it needs a declaration and nothing else.
 */
import type { FieldValue, FilterField } from "./types";

export const FILTER_REGISTRY: FilterField[] = [
    // The two text scopes. They are NOT filters (nothing in the filter bar
    // stands for them) — they say WHERE a search term is looked for, which the
    // plain field cannot express at all: it always searches page text and
    // filenames together. `textScope` makes the parser emit a text node, so
    // everything downstream treats them as terms, not as badges.
    {
        key: "content",
        labelKey: "query.scope.content",
        names: { de: "inhalt", "en-US": "content" },
        aliases: ["text", "volltext", "seite", "seiten"],
        type: "text",
        multi: false,
        operators: [":"],
        negatable: true,
        nullable: false,
        textScope: "content",
        hintKey: "query.hint.content",
    },
    {
        key: "title",
        labelKey: "query.scope.title",
        names: { de: "titel", "en-US": "title" },
        aliases: ["bericht", "dateiname", "datei"],
        type: "text",
        multi: false,
        operators: [":"],
        negatable: true,
        nullable: false,
        textScope: "title",
        hintKey: "query.hint.title",
    },
];

/**
 * A declared name as it is SPELLED IN A QUERY.
 *
 * A field's declaration carries one name per language and it is the archive's
 * word for the fact — "Werkstoffgruppe", "Prüfdatum", "Material group". That is
 * what a badge says. Inside a query it has to survive a grammar where a space
 * separates terms and where nothing is case-sensitive, so it is lowercased and
 * its spaces become underscores: `material_group:`, `prüfdatum:`.
 *
 * Deterministic on purpose. The canonical key is accepted at all times anyway,
 * so a name that slugs to something surprising costs a nicer spelling and never
 * an unreachable field — and a declaration that wants a particular spelling
 * lists it under `aliases`.
 */
export function querySpelling(name: string): string {
    return name
        .trim()
        .toLowerCase()
        .replace(/[\s\-/]+/g, "_")
        .replace(/[^\p{L}\p{N}_.]/gu, "");
}

/** A registry as the parser consumes it (a plain list — order drives the UI). */
export type Registry = readonly FilterField[];

/**
 * One field as `GET /api/filters` publishes it — the shape of the endpoint's
 * `fields` list. Everything here is decided at runtime by which data set is
 * adopted and which plugins are enabled, which is exactly why it cannot live in
 * a static list.
 */
export interface DeclaredField {
    key: string;
    id: string;
    type: FilterField["type"];
    multi: boolean;
    facet: boolean;
    // Readonly throughout: it arrives through a `readonly(ref)` and is never
    // written here — the registry copies what it needs.
    operators: readonly string[];
    nullable: boolean;
    name: Readonly<Record<string, string>>;
    icon?: string | null;
    plugin?: string;
    values?: ReadonlyArray<{
        value: string;
        label: string | null;
        icon?: string | null;
        docs: number;
    }>;
    min?: number | null;
    max?: number | null;
    /** Further spellings the query accepts — the declaration's `aliases`. */
    aliases?: readonly string[];
}

/**
 * A declared field in the shape the parser consumes.
 *
 * Its `key` is the field id with the slash swapped for a dot (`docx.author`):
 * the namespace is what stops two plugins claiming the same fact, and a slash
 * is where the query grammar starts a regular expression. Both spellings of
 * the name are accepted at all times — a link shared across languages must not
 * break on the language — and so are the further spellings the declaration
 * lists (`prozess` beside `verfahren`), which used to be an `aliases` array in
 * the static entry above and are a cell of the declaration now.
 */
export function declaredField(spec: DeclaredField): FilterField {
    const names: Record<string, string> = {};
    for (const [locale, name] of Object.entries(spec.name)) {
        names[locale] = querySpelling(name);
    }
    return {
        key: spec.key,
        id: spec.id,
        labelKey: spec.key,
        // The declaration gives ONE name and the two uses of it are not the
        // same string: `label` is what the archive calls the fact and goes on
        // a badge ("Werkstoffgruppe", "Prüfdatum"); `names` is what it looks
        // like inside a query, where a capital reads as noise and a space
        // separates terms.
        label: { ...spec.name },
        names,
        aliases: [...(spec.aliases ?? [])],
        icon: spec.icon ?? null,
        type: spec.type,
        multi: spec.multi,
        operators: spec.operators.filter((op): op is FilterField["operators"][number] =>
            [":", ":>", ":>=", ":<", ":<=", ".."].includes(op),
        ),
        negatable: true,
        nullable: spec.nullable !== false,
        ...(spec.values
            ? { values: spec.values.map((v) => ({ value: v.value, label: v.label || v.value })) }
            : {}),
        ...(spec.min !== null && spec.min !== undefined ? { min: spec.min } : {}),
        ...(spec.max !== null && spec.max !== undefined ? { max: spec.max } : {}),
    };
}

/**
 * The name a field is shown under. A contributed field carries its own text
 * per language (the manifest wrote it); everything else has an i18n key.
 *
 * Every caller that used to write `t(field.labelKey)` goes through here, so
 * there is one answer to "what is this field called" rather than one per
 * surface — a plugin's field would otherwise read as a raw key in whichever
 * surface was forgotten.
 */
export function labelOf(
    field: FilterField,
    translate: (key: string) => string,
    locale?: string,
): string {
    const own = field.label;
    if (own) {
        return (
            (locale && own[locale]) ||
            own["en-US"] ||
            Object.values(own)[0] ||
            field.key
        );
    }
    return translate(field.labelKey);
}

/**
 * Case-insensitive lookup of a key, a localized name or an alias -> the field.
 *
 * Every language's spelling is accepted no matter which one the UI is in: a
 * German colleague's link (`jahr:2004`) must open in an English session, and a
 * user who learned `year:` must not be corrected for typing it. Only what the
 * field WRITES BACK follows the UI language — see {@link fieldName}.
 */
export function resolveField(registry: Registry, name: string): FilterField | null {
    const needle = name.trim().toLowerCase();
    if (!needle) return null;
    for (const field of registry) {
        if (field.key === needle) return field;
    }
    for (const field of registry) {
        if (Object.values(field.names ?? {}).some((n) => n.toLowerCase() === needle)) return field;
    }
    for (const field of registry) {
        if (field.aliases?.some((a) => a.toLowerCase() === needle)) return field;
    }
    return null;
}

/**
 * How the field is spelled in the query string for a UI language. Falls back to
 * the canonical key, so a registry without `names` (the test fixture) and a
 * caller without a locale (the backend contract, a test) both keep working.
 */
export function fieldName(field: FilterField, locale?: string): string {
    if (!locale) return field.key;
    return field.names?.[locale] ?? field.key;
}

/** Every spelling a field answers to — for the "did you mean" search. */
function spellings(field: FilterField): string[] {
    return [field.key, ...Object.values(field.names ?? {}), ...(field.aliases ?? [])];
}

/**
 * The boolean keywords, per UI language. The parser accepts ALL of them at all
 * times and in ANY case (same reason as {@link resolveField}); the query string
 * is written in the ones of the active language, capitalized, so the operator
 * stands out from the search words around it.
 */
export const OPERATOR_WORDS: Record<string, { and: string; or: string; not: string }> = {
    "de": { and: "UND", or: "ODER", not: "NICHT" },
    "en-US": { and: "AND", or: "OR", not: "NOT" },
};

/** The default spelling — also what a caller without a locale writes. */
export const DEFAULT_OPERATOR_WORDS = OPERATOR_WORDS["en-US"];

export function operatorWords(locale?: string) {
    return (locale && OPERATOR_WORDS[locale]) || DEFAULT_OPERATOR_WORDS;
}

/** Every accepted spelling of a boolean keyword, longest first (`ODER` before `OR`). */
export const ALL_OPERATOR_WORDS: Array<[string, "and" | "or" | "not"]> = Object.values(
    OPERATOR_WORDS,
)
    .flatMap((words) => [
        [words.and, "and"] as [string, "and"],
        [words.or, "or"] as [string, "or"],
        [words.not, "not"] as [string, "not"],
    ])
    .filter(([word], index, all) => all.findIndex(([other]) => other === word) === index)
    .sort((a, b) => b[0].length - a[0].length);

export function getField(registry: Registry, key: string): FilterField | null {
    return registry.find((f) => f.key === key) ?? null;
}

/** Whether a field accepts an operator (used for diagnostics, not for parsing). */
export function supportsOp(field: FilterField, op: string): boolean {
    return op === "exists" ? field.nullable !== false : field.operators.includes(op as never);
}

/** Levenshtein distance, capped — drives the "did you mean" suggestions. */
export function editDistance(a: string, b: string, max = 3): number {
    if (a === b) return 0;
    if (Math.abs(a.length - b.length) > max) return max + 1;
    let prev = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i++) {
        const row = [i];
        for (let j = 1; j <= b.length; j++) {
            row[j] = Math.min(
                prev[j] + 1,
                row[j - 1] + 1,
                prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1),
            );
        }
        prev = row;
    }
    return prev[b.length];
}

/**
 * Nearest field within edit distance 2 of what the user typed — the suggestion
 * behind an `unknown_field` diagnostic. Every spelling is searched, but the
 * answer is the one of the UI language: the suggestion is inserted into the
 * query, so it must read like the rest of it.
 */
export function nearestField(
    registry: Registry,
    name: string,
    locale?: string,
): string | null {
    const needle = name.toLowerCase();
    let best: FilterField | null = null;
    let bestDist = 3;
    for (const field of registry) {
        for (const candidate of spellings(field)) {
            const d = editDistance(needle, candidate.toLowerCase());
            if (d < bestDist) {
                bestDist = d;
                best = field;
            }
        }
    }
    return best && bestDist <= 2 ? fieldName(best, locale) : null;
}

/** Nearest option of an `enum` field within edit distance 2 (value or label). */
export function nearestValue(field: FilterField, raw: string): FieldValue | null {
    const needle = raw.toLowerCase();
    let best: FieldValue | null = null;
    let bestDist = 3;
    for (const option of field.values ?? []) {
        for (const candidate of [option.value, option.label]) {
            const d = editDistance(needle, (candidate ?? "").toLowerCase());
            if (d < bestDist) {
                bestDist = d;
                best = option;
            }
        }
    }
    return bestDist <= 2 ? best : null;
}

/**
 * Exact option of an `enum`/`ref` field for a user-typed value — matched
 * case-insensitively against both the code and the plain-text label, so
 * `verfahren:fsw` and `verfahren:"Rührreibschweißen"` both resolve.
 */
export function matchValue(field: FilterField, raw: string): FieldValue | null {
    const needle = raw.trim().toLowerCase();
    if (!needle) return null;
    const options = field.values ?? [];
    return (
        options.find((o) => o.value.toLowerCase() === needle) ??
        options.find((o) => (o.label ?? "").toLowerCase() === needle) ??
        null
    );
}

/**
 * The static registry with the runtime option lists filled in (from
 * `/api/filters`). Returns a new list; the static module stays untouched.
 */
export function withFilterValues(
    registry: Registry,
    values: Partial<Record<string, FieldValue[]>>,
    bounds: Partial<Record<string, { min: number | null; max: number | null }>> = {},
): FilterField[] {
    return registry.map((field) => {
        const next: FilterField = { ...field };
        const options = values[field.key];
        if (options) next.values = options;
        const range = bounds[field.key];
        if (range?.min !== null && range?.min !== undefined) next.min = range.min;
        if (range?.max !== null && range?.max !== undefined) next.max = range.max;
        return next;
    });
}

/**
 * The suggestion list of the advanced field (docs/develop/query-language.md §7.5).
 *
 * Out of the component for the same reason as the block edits in `edit.ts`: what
 * the field offers while typing is a rule, not markup, and rules belong where a
 * test can reach them. The one that was missing here cost the whole feature —
 * the option lists arrive at runtime from `/api/filters`, and a session that had
 * never loaded them offered nothing after `typ:` while looking perfectly healthy.
 */
import { DATE_PRESETS } from "./dates";
import { fieldName, labelOf, operatorWords, resolveField, type Registry } from "./registry";
import type { FilterField } from "./types";

/** One row of the dropdown: what it inserts, what it reads as, what it is. */
export interface Suggestion {
    /** What replaces the typed fragment. A `field:` head keeps the caret. */
    insert: string;
    label: string;
    /** Right-hand hint: the field type, or the role of a keyword. */
    hint: string;
}

export interface SuggestOptions {
    registry: Registry;
    /** UI language — decides the spelling that is INSERTED, not what is accepted. */
    locale?: string;
    /** Translate. The same seam the interpretation line uses, so tests can stub it. */
    t: (key: string) => string;
    /** Whether the query already holds a clause — only then is a connective offered. */
    hasClauses: boolean;
}

export const MAX_SUGGESTIONS = 8;

const OP_LABELS: Record<string, string> = { ":>": "gt", ":>=": "ge", ":<": "lt", ":<=": "le" };

/** The `field:` head of the fragment, when the caret is already inside a value. */
export function valueContext(
    draft: string,
    registry: Registry,
): { field: FilterField; typed: string } | null {
    const cut = draft.indexOf(":");
    if (cut < 0) return null;
    const field = resolveField(registry, draft.slice(0, cut));
    if (!field) return null;
    return { field, typed: draft.slice(cut + 1) };
}

function numberOrDateSuggestions(
    field: FilterField,
    typedRaw: string,
    { locale, t }: SuggestOptions,
): Suggestion[] {
    // A number or date field has no option list — offer the operators and, for
    // dates, the relative presets (§7.5). Presets insert the RELATIVE token, so
    // a saved query stays relative.
    const typed = typedRaw.trim();
    const head = fieldName(field, locale);
    const ops = field.operators
        .filter((op) => op !== ":" && op !== "..")
        .map((op) => ({
            insert: `${head}${op}`,
            label: t(`query.editor.op.${OP_LABELS[op] ?? "eq"}`),
            hint: t(`query.type.${field.type}`),
        }));
    const presets =
        field.type === "date"
            ? DATE_PRESETS.map((preset) => ({
                  insert: `${head}:${preset.token}`,
                  label: t(preset.labelKey),
                  hint: preset.token,
              }))
            : [];
    return [...ops, ...presets]
        .filter((entry) => !typed || entry.insert.includes(typed))
        .slice(0, MAX_SUGGESTIONS);
}

function valueSuggestions(
    field: FilterField,
    typedRaw: string,
    { locale }: SuggestOptions,
): Suggestion[] {
    // Inside a value: offer the option list, minus what is already picked in
    // this fragment (the comma case of §7.5). The options arrive from
    // /api/filters ordered by document count, so the most used values are
    // already on top — that is the "usage frequency" ranking of §7.5.
    const parts = typedRaw.split(",");
    const typed = parts[parts.length - 1].trim().toLowerCase();
    const chosen = new Set(parts.slice(0, -1).map((p) => p.trim().toLowerCase()));
    const head = typedRaw.slice(0, typedRaw.length - parts[parts.length - 1].length);
    return (field.values ?? [])
        .filter((o) => !chosen.has(o.value.toLowerCase()))
        .filter(
            (o) =>
                !typed ||
                o.value.toLowerCase().startsWith(typed) ||
                o.label.toLowerCase().includes(typed),
        )
        .slice(0, MAX_SUGGESTIONS)
        .map((o) => ({
            insert: `${fieldName(field, locale)}:${head}${
                /[\s,()"]/.test(o.value) ? `"${o.value}"` : o.value
            }`,
            label: o.label,
            hint: o.value,
        }));
}

/**
 * Where ArrowDown/ArrowUp lands. `-1` means nothing is highlighted yet: from
 * there Down takes the first row and Up the last, and both wrap.
 *
 * A function of its own for arithmetic this short because the arithmetic that
 * reads as obvious was wrong: `(index + step + count + 1) % count` advances by
 * TWO per keystroke and subtracts nothing at all going up. With two rows it sat
 * on the second one forever, with four it could reach only two of them — the
 * list looked healthy and half of it was unreachable.
 */
export function moveActive(index: number, step: 1 | -1, count: number): number {
    if (count <= 0) return -1;
    if (index < 0) return step === 1 ? 0 : count - 1;
    return (index + step + count) % count;
}

/** What the dropdown offers for the fragment currently in the trailing input. */
export function suggest(draft: string, options: SuggestOptions): Suggestion[] {
    const { registry, locale, t, hasClauses } = options;
    const fragment = draft.trim();
    const context = valueContext(draft, registry);

    if (context && (context.field.type === "number" || context.field.type === "date")) {
        return numberOrDateSuggestions(context.field, context.typed, options);
    }
    if (context) return valueSuggestions(context.field, context.typed, options);

    const needle = fragment.toLowerCase();
    const fields = registry
        .filter(
            (f) =>
                !needle ||
                // Every spelling a user might start typing — the key, the names
                // of both languages, the aliases and the plain-text label.
                [f.key, ...Object.values(f.names ?? {}), ...(f.aliases ?? [])].some((name) =>
                    name.toLowerCase().startsWith(needle),
                ) ||
                labelOf(f, t, locale).toLowerCase().startsWith(needle),
        )
        .map((f) => ({
            insert: `${fieldName(f, locale)}:`,
            label: labelOf(f, t, locale),
            hint: t(`query.type.${f.type}`),
        }));

    const words = operatorWords(locale);
    const connectives = hasClauses
        ? [words.and, words.or, words.not]
              .filter((k) => !fragment || k.startsWith(fragment.toUpperCase()))
              .map((k) => ({ insert: k, label: k, hint: t("query.suggest.operator") }))
        : [];

    // A fragment that matches no field is an ordinary search word — then the
    // dropdown stays out of the way (§7.5, last row). A half-typed connective is
    // the exception, and it used to fall into this hole: `od` matches no field,
    // so the list was emptied before the keywords were ever considered.
    if (fragment && fields.length === 0) return connectives;

    // The keywords keep their seats — a full page of fields must not crowd out
    // the three rows that are the point of the advanced field.
    const room = Math.max(1, MAX_SUGGESTIONS - connectives.length);
    return [...fields.slice(0, room), ...connectives];
}

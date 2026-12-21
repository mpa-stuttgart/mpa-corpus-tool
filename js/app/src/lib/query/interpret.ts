/**
 * The interpretation line (docs/develop/query-language.md §7.6) — a plain-language restatement of the
 * AST, plus the user-facing text of a diagnostic.
 *
 * Generated FROM THE AST, never from the source string: the whole point is to
 * show what the search actually understood, so a misread query is visible
 * before the result list teaches it the hard way. This is a required feature,
 * not polish — it is the main teaching mechanism for the syntax.
 *
 * The module stays free of vue-i18n: it takes a `translate` function, so the
 * same code runs in tests without an app instance.
 */
import { getField, labelOf, type Registry } from "./registry";
import type { Diagnostic, FilterNode, FilterValueNode, QueryNode, TextNode } from "./types";

/** `t` of vue-i18n, narrowed to what this module needs. */
export type Translate = (key: string, params?: Record<string, unknown>) => string;

export interface InterpretOptions {
    /** Registry with the runtime option lists, for value labels. */
    registry: Registry;
    translate: Translate;
    /** Field label — the registry only carries the i18n key. */
    fieldLabel?: (key: string) => string;
    /** UI language, for a contributed field's own name. */
    locale?: string;
}

function label(node: FilterNode, opts: InterpretOptions): string {
    const field = getField(opts.registry, node.field);
    if (!field) return node.field;
    if (field.label) return labelOf(field, opts.translate, opts.locale);
    return opts.fieldLabel?.(field.labelKey) ?? opts.translate(field.labelKey);
}

/** A filter value as the user should read it: the option label beats the code. */
function valueText(value: FilterValueNode): string {
    return value.label || String(value.value ?? value.raw);
}

function filterPhrase(node: FilterNode, opts: InterpretOptions): string {
    const { translate: t } = opts;
    const field = label(node, opts);
    const values = node.values.map(valueText);
    const joined = values.join(t("query.interpret.orValue"));
    switch (node.op) {
        case "exists":
            return t("query.interpret.exists", { field });
        case "..":
            return t("query.interpret.range", {
                field,
                from: values[0] ?? "",
                to: values[1] ?? "",
            });
        case ":>":
            return t("query.interpret.gt", { field, value: joined });
        case ":>=":
            return t("query.interpret.ge", { field, value: joined });
        case ":<":
            return t("query.interpret.lt", { field, value: joined });
        case ":<=":
            return t("query.interpret.le", { field, value: joined });
        default:
            return t("query.interpret.eq", { field, value: joined });
    }
}

function textPhrase(node: TextNode, t: Translate): string {
    const key = {
        analyzed: "query.interpret.text",
        phrase: "query.interpret.phrase",
        exact: "query.interpret.exact",
        wildcard: "query.interpret.wildcard",
        fuzzy: "query.interpret.fuzzy",
        regex: "query.interpret.regex",
    }[node.mode];
    const term = t(key, { value: node.value });
    // The scope is named first ("im Titel …") — that is the part a misreading
    // hinges on, and it is the whole reason the term was written with a head.
    return node.scope ? t(`query.interpret.in.${node.scope}`, { clause: term }) : term;
}

function phrase(node: QueryNode, opts: InterpretOptions, depth: number): string {
    const { translate: t } = opts;
    switch (node.kind) {
        case "filter":
            return filterPhrase(node, opts);
        case "text":
            return textPhrase(node, t);
        case "not":
            return t("query.interpret.not", { clause: phrase(node.child, opts, depth) });
        case "group": {
            // Depth 0 for the child: this node contributes the brackets, and a
            // nested OR must not add a second pair around the same words.
            const inner = phrase(node.child, opts, 0);
            // Brackets only where they change the reading — a group around a
            // single clause is noise in prose.
            return node.child.kind === "and" || node.child.kind === "or"
                ? t("query.interpret.group", { clause: inner })
                : inner;
        }
        case "and":
        case "or": {
            const joiner = t(
                node.kind === "and" ? "query.interpret.and" : "query.interpret.or",
            );
            const text = node.children.map((c) => phrase(c, opts, depth + 1)).join(joiner);
            // An OR nested inside something else needs its brackets back, or the
            // prose claims something the AST does not say.
            return depth > 0 && node.kind === "or"
                ? t("query.interpret.group", { clause: text })
                : text;
        }
    }
}

/**
 * The AST as one sentence. Empty string for an empty query — the caller hides
 * the line then (§7.6 shows it only for a non-empty query).
 */
export function interpret(root: QueryNode | null, opts: InterpretOptions): string {
    if (!root) return "";
    return phrase(root, opts, 0);
}

/** The interpretation plus the result count, as the line is actually shown. */
export function interpretWithCount(
    root: QueryNode | null,
    count: number | null,
    opts: InterpretOptions,
): string {
    const sentence = interpret(root, opts);
    if (count === null) return sentence;
    const results = opts.translate("query.interpret.results", { count });
    return sentence ? `${sentence} — ${results}` : results;
}

/**
 * A diagnostic in the user's language. The parser's `message` is the English
 * fallback (it is what the backend and the tests read); the UI translates by
 * code, which is the stable part of the contract.
 */
export function diagnosticText(diagnostic: Diagnostic, t: Translate): string {
    const key = `query.diag.${diagnostic.code}`;
    const translated = t(key, diagnostic.params ?? {});
    // vue-i18n returns the key itself when it is missing — then the parser's
    // own message is still better than showing a key to the user.
    return translated === key ? diagnostic.message : translated;
}

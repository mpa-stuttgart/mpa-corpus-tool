/**
 * Canonical serialization of the AST back to a query string (docs/develop/query-language.md §9).
 *
 * Serializing happens FROM THE AST, never from the source string: normalized
 * field keys, normalized operator spelling, preserved relative date tokens,
 * preserved explicit groups. `parse -> serialize -> parse` is stable and
 * idempotent (acceptance criterion 18), which is what makes the block editor
 * safe: every edit mutates the AST, re-serializes, and re-parses.
 *
 * Adjacent clauses are joined by a plain space (the implicit AND of §2), so a
 * plain keyword search reads identically in simple and advanced mode and a
 * shared URL stays legible.
 */
import { fieldName, getField, operatorWords, type Registry } from "./registry";
import type { Ast, FilterNode, QueryNode, TextNode } from "./types";
import { isPlainText } from "./types";

/** Precedence levels — decide where parentheses are required. */
const PREC = { or: 1, and: 2, not: 3, primary: 4 } as const;

function escapeQuoted(value: string): string {
    return value.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

function quote(value: string): string {
    return `"${escapeQuoted(value)}"`;
}

/** Whether a filter value must be quoted to survive a re-parse. */
function valueNeedsQuotes(value: string, rangeCapable: boolean): boolean {
    if (value === "") return true;
    if (/[\s(),"]/.test(value)) return true;
    // A bare `*` would re-parse as the "has any value" form.
    if (value === "*") return true;
    // `..` inside a value of a range-capable field would re-parse as a range.
    if (rangeCapable && value.includes("..")) return true;
    return false;
}

function serializeFilter(node: FilterNode, registry: Registry, locale?: string): string {
    const field = getField(registry, node.field);
    const rangeCapable = field?.operators.includes("..") ?? false;
    // The AST carries the canonical key; the query string is written in the UI
    // language (`jahr:` / `year:`). Both spellings parse, either way round.
    const head = field ? fieldName(field, locale) : node.field;
    if (node.op === "exists") return `${head}:*`;
    const render = (raw: string) =>
        valueNeedsQuotes(raw, rangeCapable) ? quote(raw) : raw;
    // Prefer the normalized value over the raw token: the AST is canonical, the
    // raw token only records what the user typed.
    const parts = node.values.map((v) =>
        render(v.value === null || v.value === undefined ? v.raw : String(v.value)),
    );
    if (node.op === "..") {
        // An empty bound is an open end (`jahr:2010..`), not the empty string:
        // `render("")` quotes, and `jahr:2010..""` re-parses into nonsense.
        const bound = (index: number) => {
            const value = node.values[index];
            if (!value) return "";
            const raw = value.value === null || value.value === undefined
                ? value.raw
                : String(value.value);
            return raw.trim() === "" ? "" : render(raw);
        };
        return `${head}:${bound(0)}..${bound(1)}`;
    }
    return `${head}${node.op}${parts.join(",")}`;
}

function serializeTerm(node: TextNode): string {
    switch (node.mode) {
        case "regex":
            // A bare `/` inside the pattern can only come from a hand-built AST;
            // escaping it keeps the round-trip honest.
            return `/${node.value.replace(/(^|[^\\])\//g, "$1\\/")}/`;
        case "phrase":
            return quote(node.value);
        case "exact":
            return /[\s(),"]/.test(node.value) || node.value === ""
                ? `=${quote(node.value)}`
                : `=${node.value}`;
        case "fuzzy":
            return `${node.value}~${node.fuzziness === 1 ? "1" : ""}`;
        case "wildcard":
        case "analyzed":
        default:
            return /[\s(),"]/.test(node.value) ? quote(node.value) : node.value;
    }
}

/**
 * A scoped term keeps its head. `content:` is written out too, even though the
 * page text is where an unscoped term is searched anyway: the scope also says
 * that filename matches do NOT count, so dropping it would change the query.
 */
function serializeText(node: TextNode, registry: Registry, locale?: string): string {
    const term = serializeTerm(node);
    if (!node.scope) return term;
    const field = registry.find((f) => f.textScope === node.scope);
    return `${field ? fieldName(field, locale) : node.scope}:${term}`;
}

function serializeNode(
    node: QueryNode,
    registry: Registry,
    parentPrec: number,
    locale?: string,
): string {
    switch (node.kind) {
        case "filter":
            return serializeFilter(node, registry, locale);
        case "text":
            return serializeText(node, registry, locale);
        case "group":
            return `(${serializeNode(node.child, registry, PREC.or, locale)})`;
        case "not": {
            const child = node.child;
            const inner =
                child.kind === "and" || child.kind === "or"
                    ? `(${serializeNode(child, registry, PREC.or, locale)})`
                    : serializeNode(child, registry, PREC.not, locale);
            return `-${inner}`;
        }
        case "and": {
            const text = node.children
                .map((c) => serializeNode(c, registry, PREC.and, locale))
                .join(" ");
            return parentPrec > PREC.and ? `(${text})` : text;
        }
        case "or": {
            const text = node.children
                .map((c) => serializeNode(c, registry, PREC.or, locale))
                .join(` ${operatorWords(locale).or} `);
            return parentPrec > PREC.or ? `(${text})` : text;
        }
    }
}

/**
 * AST (or a bare node) -> canonical query string. `locale` decides the spelling
 * of the field heads and the OR keyword; without it the canonical keys and the
 * English words are written, which is what the tests and the wire contract
 * expect.
 */
export function serialize(
    input: Ast | QueryNode | null,
    registry: Registry,
    locale?: string,
): string {
    if (!input) return "";
    const node = "version" in input ? input.root : input;
    if (!node) return "";
    return serializeNode(node, registry, PREC.or, locale);
}

/**
 * The text-only reduction of a query — what survives a switch to simple mode
 * (§8, the lossy direction). Filter clauses, boolean structure and negations are
 * dropped, and so are scoped terms and regular expressions: the plain field has
 * no spelling for them, and writing them out as words would search for
 * something else entirely.
 */
export function serializeTextTerms(input: Ast | QueryNode | null): string {
    if (!input) return "";
    const node = "version" in input ? input.root : input;
    const out: string[] = [];
    const walk = (n: QueryNode | null): void => {
        if (!n) return;
        switch (n.kind) {
            case "text":
                if (isPlainText(n)) out.push(serializeTerm(n));
                break;
            case "filter":
                break;
            case "not":
            case "group":
                walk(n.child);
                break;
            case "and":
            case "or":
                n.children.forEach(walk);
                break;
        }
    };
    walk(node);
    return out.join(" ");
}

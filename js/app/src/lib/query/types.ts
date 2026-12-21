/**
 * The search query language — types shared by the parser, the UI and the wire
 * format (`docs/develop/query-language.md` §1.2 and §5).
 *
 * The AST is the ONE contract: the parser is its only producer, the block UI and
 * the interpretation line render from it, the backend compiles from it. It is
 * versioned so a stored/shared query can be migrated instead of guessed at.
 */

/** Comparison/range operators a field may accept in the query string. */
export type FilterOp = ":" | ":>" | ":>=" | ":<" | ":<=" | "..";

/** Operator as it appears in a `filter` node — `exists` is the `field:*` form. */
export type NodeOp = FilterOp | "exists";

export type FieldType = "enum" | "text" | "number" | "date" | "boolean" | "ref";

/** One selectable value of an `enum` field (the `ref` lookup returns the same). */
export interface FieldValue {
    value: string;
    label: string;
}

/**
 * One filter field of the query language. Derived from an existing UI control —
 * see `registry.ts`; the language exposes exactly these fields and nothing more.
 */
export interface FilterField {
    /**
     * Canonical name of the field. This is the WIRE name: it is what the AST
     * carries and what the backend validates against, so it never changes with
     * the UI language.
     */
    key: string;
    /**
     * The field id this key stands for — what `/api/search` and
     * `file_field_values` call it (`docx/author` where the key is
     * `docx.author`). Absent for the two text scopes, which name no field.
     */
    id?: string;
    /**
     * What the field is called IN THE QUERY STRING, per UI language — the
     * spelling the field writes back and suggests (`jahr:` in German, `year:`
     * in English). Every spelling of every language stays acceptable to the
     * parser, so a link shared across languages keeps working; only the emitted
     * one follows the UI. Missing entry falls back to {@link key}.
     */
    names?: Record<string, string>;
    /** i18n key of the human-readable name (block label, suggestions, prose). */
    labelKey: string;
    /**
     * The human-readable name of a DECLARED field, per language, straight from
     * the declaration. A field that is declared at runtime cannot have a key in
     * a catalogue that ships with the application, so it brings its own text
     * instead. Read through `labelOf`, never directly — the two text scopes
     * still answer with {@link labelKey}.
     */
    label?: Record<string, string>;
    /**
     * Inline SVG for the field, sanitised by the backend. Configured on the
     * declaration; absent is the normal case.
     */
    icon?: string | null;
    /** Alternate names the parser accepts. Never emitted, only accepted. */
    aliases?: string[];
    type: FieldType;
    /** Whether the underlying control allows more than one value. */
    multi: boolean;
    operators: FilterOp[];
    /** Whether `-field:value` / `NOT field:value` is meaningful. Default true. */
    negatable?: boolean;
    /** Whether `field:*` (has value) / `-field:*` (is empty) applies. */
    nullable?: boolean;
    /**
     * Fixed option list for `enum`. Static entries stay empty here and are
     * filled at runtime from `/api/filters` (see `withFilterValues`) — the
     * corpus decides which document types, processes, groups and standards
     * exist, so hard-coding them would rot.
     */
    values?: FieldValue[];
    /**
     * Known bounds of a `number` field, filled at runtime from `/api/filters`
     * like {@link values}. They are not validation — a query outside them is
     * legal — but the value editor needs *something* to start a comparison
     * from when the clause has no value yet ("has any value").
     */
    min?: number;
    max?: number;
    /** Async lookup for `ref` fields. */
    lookup?: { endpoint: string; minChars?: number };
    /** Free-text hint (i18n key) shown in the value editor and the cheat sheet. */
    hintKey?: string;
    /**
     * Marks a `field:` head that scopes a SEARCH TERM instead of filtering a
     * metadata column: `titel:riss` looks for the word in the report title,
     * `inhalt:riss` in the page text. The parser turns such a head into a
     * {@link TextNode} carrying this scope — it is in the registry so the
     * suggestions, the cheat sheet and the value editor treat it like any other
     * field, but it is not a filter and never becomes a filter badge.
     */
    textScope?: TextScope;
}

/** A parsed value of a filter clause. `value` is null while unresolvable. */
export interface FilterValueNode {
    /** The token exactly as the user wrote it — kept for round-tripping. */
    raw: string;
    value: string | number | boolean | null;
    /** Display text for coded values (enum label, resolved `ref` name). */
    label?: string;
}

export interface FilterNode {
    kind: "filter";
    /** Registry key (already normalized from an alias / other casing). */
    field: string;
    op: NodeOp;
    values: FilterValueNode[];
    span: [number, number];
}

export type TextMode = "analyzed" | "phrase" | "exact" | "wildcard" | "fuzzy" | "regex";

/**
 * Where a search term is looked for. `content` is the default (the page text)
 * and is left implicit; `title` restricts to the report's title, filename and
 * MPA number — the metadata the filename rung of the search ladder matches on.
 */
export type TextScope = "content" | "title";

export interface TextNode {
    kind: "text";
    mode: TextMode;
    value: string;
    fuzziness?: 1 | 2;
    /** Undefined means the default scope — see {@link TextScope}. */
    scope?: TextScope;
    span: [number, number];
}

/**
 * Whether a term is an ordinary search word, i.e. one that a plain search field
 * can hold. A scope or a regular expression has no spelling in the simple mode,
 * so those terms are what a mode switch drops.
 */
export function isPlainText(node: TextNode): boolean {
    return !node.scope && node.mode !== "regex";
}

export type QueryNode =
    | { kind: "and"; children: QueryNode[] }
    | { kind: "or"; children: QueryNode[] }
    | { kind: "not"; child: QueryNode }
    | { kind: "group"; child: QueryNode }
    | FilterNode
    | TextNode;

export type DiagnosticSeverity = "error" | "warning" | "info";

/**
 * Diagnostic codes. Stable strings — the UI maps them to translated messages
 * and the backend emits the same set, so a code is the contract, not the text.
 */
export type DiagnosticCode =
    | "unbalanced_paren"
    | "unterminated_quote"
    | "trailing_operator"
    | "empty_filter_value"
    | "unknown_field"
    | "unknown_enum_value"
    | "space_after_colon"
    | "multi_value_not_allowed"
    | "merged_duplicate_field"
    | "operator_not_supported"
    | "invalid_number"
    | "negative_number"
    | "invalid_date"
    | "invalid_boolean"
    | "range_open_end"
    | "exists_not_supported"
    | "negation_not_supported"
    | "fuzzy_too_short"
    | "fuzziness_clamped"
    | "fuzzy_ignored"
    | "leading_wildcard_too_short"
    | "invalid_regex"
    | "too_many_clauses"
    | "too_deep"
    | "parse_failed"
    | "case_sensitive_unsupported"
    | "query_timeout";

export interface Diagnostic {
    severity: DiagnosticSeverity;
    code: DiagnosticCode;
    /** Message parameters — the UI renders them through i18n by `code`. */
    params?: Record<string, string | number>;
    /** Plain-language fallback (used by the backend and in tests). */
    message: string;
    span: [number, number];
    /** "Did you mean" — `replacement` replaces the diagnostic's span. */
    suggestion?: { label: string; replacement: string };
}

export interface Ast {
    version: 1;
    root: QueryNode | null;
    diagnostics: Diagnostic[];
}

export const AST_VERSION = 1 as const;

/** All leaf clauses of a tree in source order (blocks, counting, interpretation). */
export function leaves(node: QueryNode | null): Array<FilterNode | TextNode> {
    if (!node) return [];
    switch (node.kind) {
        case "filter":
        case "text":
            return [node];
        case "not":
        case "group":
            return leaves(node.child);
        case "and":
        case "or":
            return node.children.flatMap(leaves);
    }
}

/** Number of leaf clauses — the cap of §10 counts these. */
export function clauseCount(node: QueryNode | null): number {
    return leaves(node).length;
}

/** Maximum nesting depth of boolean/group nodes (§10 cap). */
export function depth(node: QueryNode | null): number {
    if (!node) return 0;
    switch (node.kind) {
        case "filter":
        case "text":
            return 1;
        case "not":
        case "group":
            return 1 + depth(node.child);
        case "and":
        case "or":
            return 1 + Math.max(...node.children.map(depth), 0);
    }
}

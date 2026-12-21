/**
 * The query parser (docs/develop/query-language.md §2 grammar, §5 AST, §6 behaviour).
 *
 * Two entry points, ONE AST shape:
 *   - {@link parseSimple}   simple mode — whitespace tokenization, every token an
 *                           `analyzed` text term, no operators, no diagnostics.
 *   - {@link parse}         advanced mode — the full grammar.
 *
 * Hard rule of §6: **never fail**. Every malformed input still yields a usable
 * AST plus diagnostics; if the parser itself throws, the whole raw input becomes
 * a single `analyzed` term. A user always gets results.
 *
 * Recursive descent over the raw string (no separate token stream) because every
 * leaf needs its exact `span` in the source: the blocks, the highlighting and
 * the inline diagnostics all key off it.
 */
import {
    ALL_OPERATOR_WORDS,
    matchValue,
    nearestField,
    nearestValue,
    resolveField,
    supportsOp,
    type Registry,
} from "./registry";
import { isDateToken } from "./dates";
import {
    AST_VERSION,
    clauseCount,
    depth,
    type Ast,
    type Diagnostic,
    type DiagnosticCode,
    type DiagnosticSeverity,
    type FilterField,
    type FilterNode,
    type FilterOp,
    type FilterValueNode,
    type NodeOp,
    type QueryNode,
    type TextMode,
    type TextNode,
} from "./types";

/** Caps of §10 — exceeding either is an `error`, and errors block execution. */
export const MAX_CLAUSES = 50;
export const MAX_DEPTH = 8;
/** Fuzzy below this term length is noise, not forgiveness (§10). */
export const MIN_FUZZY_LEN = 4;
/** A leading wildcard needs at least this much literal text to be affordable. */
export const MIN_LEADING_WILDCARD_LEN = 3;

/**
 * Longest accepted regular expression. A pattern is run against the whole page
 * text without an index behind it, so its length is the one thing that can be
 * bounded cheaply before the database sees it (the server enforces the same).
 */
export const MAX_REGEX_LEN = 200;

const WS_RE = /\s/;
/** Characters that end a bare value (`value_char` of the grammar). */
const VALUE_STOP = new Set(['"', "(", ")", ","]);
/** A field key: letters/digits/underscore, dots for nesting. A letter is
 *  any letter: a German field name such as `prüfdatum` is a key the UI
 *  itself writes (`querySpelling`), so an ASCII class made it a search word. */
const FIELD_KEY_RE = /^[\p{L}_][\p{L}\p{N}_.]*/u;

function isWs(ch: string | undefined): boolean {
    return ch !== undefined && WS_RE.test(ch);
}

/** A value token as read from the source, before typing. */
interface RawValue {
    /** Token text — quotes removed and escapes resolved for a quoted value. */
    raw: string;
    quoted: boolean;
    /** Offsets of the token INCLUDING its quotes (diagnostics point at it). */
    span: [number, number];
}

class Parser {
    private readonly src: string;
    private readonly registry: Registry;
    /** UI language — decides the SPELLING of a "did you mean", nothing else:
     * every language's keywords are accepted whatever this says. */
    private readonly locale: string | undefined;
    private pos = 0;
    readonly diagnostics: Diagnostic[] = [];

    // Plain assignments, not parameter properties: the build runs with
    // `erasableSyntaxOnly` (type-stripping only, no TS-specific emit).
    constructor(source: string, registry: Registry, locale?: string) {
        this.src = source;
        this.registry = registry;
        this.locale = locale;
    }

    // --- low-level helpers ---------------------------------------------------

    private at(offset = 0): string | undefined {
        return this.src[this.pos + offset];
    }

    private get atEnd(): boolean {
        return this.pos >= this.src.length;
    }

    private skipWs(): void {
        while (isWs(this.at())) this.pos++;
    }

    private diag(
        severity: DiagnosticSeverity,
        code: DiagnosticCode,
        message: string,
        span: [number, number],
        extra?: {
            params?: Record<string, string | number>;
            suggestion?: { label: string; replacement: string };
        },
    ): void {
        this.diagnostics.push({ severity, code, message, span, ...extra });
    }

    /**
     * Boolean keyword at the caret. The words are recognized WHATEVER THEIR CASE
     * and must stand alone: in this field `riss oder naht` is a disjunction, and
     * so is `riss ODER naht`. Requiring capitals made the field answer a typed
     * `oder` with a search-word block for the word "oder", which is not what
     * anybody means here. Prose stays searchable in the plain field, which has no
     * operators at all; inside this one, a quoted `"oder"` searches for the word.
     */
    private peekKeyword(): { kind: "and" | "or" | "not"; length: number } | null {
        const rest = this.src.slice(this.pos);
        if (rest.startsWith("||")) return { kind: "or", length: 2 };
        if (rest.startsWith("&&")) return { kind: "and", length: 2 };
        // Every language's words, longest first — `ODER` must win over `OR`.
        for (const [word, kind] of ALL_OPERATOR_WORDS) {
            if (rest.slice(0, word.length).toLowerCase() !== word.toLowerCase()) continue;
            const after = rest[word.length];
            // A keyword ends at whitespace, a paren or end of input — `ORDER`
            // and `ANDREAS` are words, not operators.
            if (after === undefined || isWs(after) || after === "(" || after === ")") {
                return { kind, length: word.length };
            }
        }
        return null;
    }

    /** Whether a `key:` head starts at the caret (used for look-ahead). */
    private peekFilterHead(): { key: string; colon: number } | null {
        const match = FIELD_KEY_RE.exec(this.src.slice(this.pos));
        if (!match) return null;
        const colon = this.pos + match[0].length;
        return this.src[colon] === ":" ? { key: match[0], colon } : null;
    }

    // --- grammar ------------------------------------------------------------

    /**
     * Top level. Tolerates leftovers a strict `or_expr` would choke on (a stray
     * `)` mid-query) by consuming them with a diagnostic and continuing, so the
     * rest of the query still contributes clauses.
     */
    parseTop(): QueryNode | null {
        const parts: QueryNode[] = [];
        while (true) {
            this.skipWs();
            if (this.atEnd) break;
            if (this.at() === ")") {
                this.diag(
                    "warning",
                    "unbalanced_paren",
                    "Closing bracket without a matching opening bracket — ignored.",
                    [this.pos, this.pos + 1],
                );
                this.pos++;
                continue;
            }
            const before = this.pos;
            const node = this.parseOr();
            if (node) parts.push(node);
            if (this.pos === before) this.pos++; // never spin on an unparsable char
        }
        if (parts.length === 0) return null;
        return parts.length === 1 ? parts[0] : { kind: "and", children: parts };
    }

    private parseOr(): QueryNode | null {
        const children: QueryNode[] = [];
        const first = this.parseAnd();
        if (first) children.push(first);
        while (true) {
            const save = this.pos;
            this.skipWs();
            const keyword = this.peekKeyword();
            if (!keyword || keyword.kind !== "or") {
                this.pos = save;
                break;
            }
            const opStart = this.pos;
            this.pos += keyword.length;
            const next = this.parseAnd();
            if (!next) {
                this.diag("info", "trailing_operator", "Trailing OR dropped.", [
                    opStart,
                    this.pos,
                ]);
                break;
            }
            children.push(next);
        }
        if (children.length === 0) return null;
        return children.length === 1 ? children[0] : { kind: "or", children };
    }

    private parseAnd(): QueryNode | null {
        const children: QueryNode[] = [];
        const first = this.parseNot();
        if (first) children.push(first);
        else return null;
        while (true) {
            const save = this.pos;
            this.skipWs();
            if (this.atEnd || this.at() === ")") {
                this.pos = save;
                break;
            }
            const keyword = this.peekKeyword();
            if (keyword?.kind === "or") {
                this.pos = save;
                break;
            }
            const opStart = this.pos;
            let explicit = false;
            if (keyword?.kind === "and") {
                this.pos += keyword.length;
                explicit = true;
            }
            const next = this.parseNot();
            if (!next) {
                if (explicit) {
                    this.diag("info", "trailing_operator", "Trailing AND dropped.", [
                        opStart,
                        this.pos,
                    ]);
                } else {
                    this.pos = save;
                }
                break;
            }
            children.push(next);
        }
        return children.length === 1 ? children[0] : { kind: "and", children };
    }

    private parseNot(): QueryNode | null {
        this.skipWs();
        if (this.atEnd) return null;
        const start = this.pos;
        const keyword = this.peekKeyword();
        if (keyword?.kind === "not") {
            this.pos += keyword.length;
            const child = this.parseNot();
            if (!child) {
                this.diag("info", "trailing_operator", "Trailing NOT dropped.", [
                    start,
                    this.pos,
                ]);
                return null;
            }
            return this.negate(child, start);
        }
        if (this.at() === "-") {
            const after = this.at(1);
            // A dash is only a negation when something follows it directly;
            // otherwise it is a stray character (and `A-B` keeps its dash,
            // because a bare word only excludes a *leading* dash).
            if (after !== undefined && !isWs(after) && after !== ")") {
                this.pos++;
                const child = this.parseNot();
                if (!child) return null;
                return this.negate(child, start);
            }
            this.pos++; // drop the stray dash
            return this.parseNot();
        }
        return this.parsePrimary();
    }

    /** Wrap in `not`, warning when the field says negation is meaningless. */
    private negate(child: QueryNode, start: number): QueryNode {
        if (child.kind === "filter") {
            const field = this.registry.find((f) => f.key === child.field);
            if (field && field.negatable === false) {
                this.diag(
                    "warning",
                    "negation_not_supported",
                    `The filter "${child.field}" cannot be negated — negation ignored.`,
                    [start, child.span[1]],
                    { params: { field: child.field } },
                );
                return child;
            }
        }
        return { kind: "not", child };
    }

    private parsePrimary(): QueryNode | null {
        this.skipWs();
        if (this.atEnd) return null;
        if (this.at() === "(") return this.parseGroup();
        if (this.at() === ",") {
            // A comma outside a value list separates nothing — treat as space.
            this.pos++;
            return this.parseNot();
        }
        const head = this.peekFilterHead();
        if (head) {
            const field = resolveField(this.registry, head.key);
            if (field?.textScope) return this.parseScopedText(field, head);
            if (field) return this.parseFilter(field, head);
            // Unknown key: the whole `foo:bar` token becomes a search term.
            const start = this.pos;
            const text = this.parseTextTerm();
            const suggestionKey = nearestField(this.registry, head.key, this.locale);
            const raw = this.src.slice(start, this.pos);
            this.diag(
                "warning",
                "unknown_field",
                `"${head.key}" is not a filter — searched as text instead.`,
                [start, this.pos],
                {
                    params: { field: head.key },
                    suggestion: suggestionKey
                        ? {
                              label: suggestionKey,
                              replacement: suggestionKey + raw.slice(head.key.length),
                          }
                        : undefined,
                },
            );
            return text;
        }
        return this.parseTextTerm();
    }

    private parseGroup(): QueryNode | null {
        const start = this.pos;
        this.pos++; // "("
        const child = this.parseOr();
        this.skipWs();
        if (this.at() === ")") {
            this.pos++;
        } else {
            this.diag(
                "warning",
                "unbalanced_paren",
                "Missing closing bracket — closed at the end of the query.",
                [start, this.pos],
            );
        }
        if (!child) return null;
        return { kind: "group", child };
    }

    /**
     * `titel:riss`, `inhalt:"offene naht"`, `titel:/MPA-\d+/` — a search term
     * with a scope, not a filter. Everything after the colon is read exactly as
     * a free term is, so all match modes are available inside a scope too.
     */
    private parseScopedText(field: FilterField, head: { key: string; colon: number }): QueryNode {
        const start = this.pos;
        this.pos = head.colon + 1;
        // Same leniency as a filter: `titel: riss` is a typo, not a new term.
        if (isWs(this.at())) {
            const save = this.pos;
            this.skipWs();
            if (this.valueStartsHere() && !this.peekKeyword() && !this.peekFilterHead()) {
                this.diag(
                    "info",
                    "space_after_colon",
                    `Space after "${head.key}:" ignored — read as a search term.`,
                    [start, this.pos],
                    { params: { field: head.key } },
                );
            } else {
                this.pos = save;
            }
        }
        const term = this.valueStartsHere() ? this.parseTextTerm() : null;
        if (!term) {
            // Nothing behind the colon: keep the key itself as a search word.
            return this.keyAsSearchWord(head, start);
        }
        return { ...term, scope: field.textScope, span: [start, this.pos] };
    }

    // --- filter clauses -----------------------------------------------------

    private parseFilter(field: FilterField, head: { key: string; colon: number }): QueryNode {
        const start = this.pos;
        this.pos = head.colon + 1; // past the ":"
        const op = this.readComparisonOp();
        // "field: value" — a space after the colon is a typo, not a new term (§6).
        const spaceAfterColon = this.skipSpaceBeforeValue();
        if (!this.valueStartsHere()) {
            // Empty value: drop the clause, keep the key as a search term (§6).
            return this.keyAsSearchWord(head, start);
        }
        if (spaceAfterColon) {
            this.diag(
                "info",
                "space_after_colon",
                `Space after "${head.key}:" ignored — read as a filter value.`,
                [start, this.pos],
                { params: { field: head.key } },
            );
        }
        const parsed = this.parseFilterValues(field, op, start);
        return { ...parsed, span: [start, this.pos] };
    }

    /** `>=`, `<=`, `>` or `<` right after the colon; plain `:` otherwise. */
    private readComparisonOp(): FilterOp {
        const rest = this.src.slice(this.pos);
        for (const candidate of [">=", "<=", ">", "<"] as const) {
            if (rest.startsWith(candidate)) {
                this.pos += candidate.length;
                return `:${candidate}` as FilterOp;
            }
        }
        return ":";
    }

    /**
     * Skip whitespace after a filter's colon when a value follows it; returns
     * whether it did. Otherwise the caret stays where it was.
     */
    private skipSpaceBeforeValue(): boolean {
        if (!isWs(this.at())) return false;
        const save = this.pos;
        this.skipWs();
        const hasValue =
            !this.atEnd &&
            this.at() !== ")" &&
            this.at() !== "," &&
            !this.peekKeyword() &&
            !this.peekFilterHead();
        if (!hasValue) this.pos = save;
        return hasValue;
    }

    /** `key:` without a value — the key itself is kept as a search word. */
    private keyAsSearchWord(head: { key: string; colon: number }, start: number): TextNode {
        this.diag(
            "info",
            "empty_filter_value",
            `"${head.key}" without a value — searched as text instead.`,
            [start, this.pos],
            { params: { field: head.key } },
        );
        return { kind: "text", mode: "analyzed", value: head.key, span: [start, head.colon] };
    }

    private valueStartsHere(): boolean {
        const ch = this.at();
        if (ch === undefined || isWs(ch) || ch === ")" || ch === ",") return false;
        return true;
    }

    private parseFilterValues(
        field: FilterField,
        requestedOp: FilterOp,
        start: number,
    ): Omit<FilterNode, "span"> {
        const op = this.supportedOp(field, requestedOp, start);
        const exists = this.readExistsClause(field, op, start);
        if (exists) return exists;

        const raws: RawValue[] =
            this.at() === "(" ? this.readValueGroup() : this.readValueList();

        // Range: `100..500` on a field that supports it (never after an explicit
        // comparison operator, and never for a quoted value — quotes are literal).
        if (op === ":" && raws.length === 1 && !raws[0].quoted && field.operators.includes("..")) {
            const range = this.rangeClause(field, raws[0], start);
            if (range) return range;
        }
        return {
            kind: "filter",
            field: field.key,
            op,
            values: this.listValues(field, raws, start),
        };
    }

    /** The requested operator, or `:` (with a warning) when the field lacks it. */
    private supportedOp(field: FilterField, requestedOp: FilterOp, start: number): NodeOp {
        if (supportsOp(field, requestedOp)) return requestedOp;
        this.diag(
            "warning",
            "operator_not_supported",
            `The filter "${field.key}" does not support "${requestedOp}" — read as ":".`,
            [start, this.pos],
            { params: { field: field.key, op: requestedOp } },
        );
        return ":";
    }

    /**
     * `field:*` — has any value (§3.1). Only a bare asterisk, and only when
     * nothing else follows it, is the existence form; null when it is not one.
     */
    private readExistsClause(
        field: FilterField,
        op: NodeOp,
        start: number,
    ): Omit<FilterNode, "span"> | null {
        if (this.at() !== "*" || !this.isValueEnd(this.at(1))) return null;
        this.pos++;
        if (field.nullable === false) {
            this.diag(
                "warning",
                "exists_not_supported",
                `The filter "${field.key}" is always set — "*" searched as a value.`,
                [start, this.pos],
                { params: { field: field.key } },
            );
            const star: RawValue = {
                raw: "*",
                quoted: false,
                span: [this.pos - 1, this.pos],
            };
            return {
                kind: "filter",
                field: field.key,
                op,
                values: [this.coerce(field, star)],
            };
        }
        return { kind: "filter", field: field.key, op: "exists", values: [] };
    }

    /** `lower..upper`, or an open end read as `:>=`/`:<=`; null without `..`. */
    private rangeClause(
        field: FilterField,
        token: RawValue,
        start: number,
    ): Omit<FilterNode, "span"> | null {
        const cut = token.raw.indexOf("..");
        if (cut < 0) return null;
        const lower = token.raw.slice(0, cut);
        const upper = token.raw.slice(cut + 2);
        const lowerSpan: [number, number] = [token.span[0], token.span[0] + cut];
        const upperSpan: [number, number] = [token.span[0] + cut + 2, token.span[1]];
        if (lower && upper) {
            return {
                kind: "filter",
                field: field.key,
                op: "..",
                values: [
                    this.coerce(field, { raw: lower, quoted: false, span: lowerSpan }),
                    this.coerce(field, { raw: upper, quoted: false, span: upperSpan }),
                ],
            };
        }
        const openEnd: NodeOp = lower ? ":>=" : ":<=";
        this.diag("info", "range_open_end", `Open range read as "${openEnd}".`, [start, this.pos], {
            params: { op: openEnd },
        });
        const bound: RawValue = {
            raw: lower || upper,
            quoted: false,
            span: lower ? lowerSpan : upperSpan,
        };
        return {
            kind: "filter",
            field: field.key,
            op: openEnd,
            values: [this.coerce(field, bound)],
        };
    }

    /** The typed values of a list; a single-value field keeps the last one. */
    private listValues(field: FilterField, raws: RawValue[], start: number): FilterValueNode[] {
        let values = raws.map((r) => this.coerce(field, r));
        if (values.length > 1 && !field.multi) {
            this.diag(
                "warning",
                "multi_value_not_allowed",
                `The filter "${field.key}" takes one value — kept the last one.`,
                [start, this.pos],
                { params: { field: field.key } },
            );
            values = values.slice(-1);
        }
        if (values.length === 0) {
            values = [
                this.coerce(field, { raw: "", quoted: false, span: [this.pos, this.pos] }),
            ];
        }
        return values;
    }

    private isValueEnd(ch: string | undefined): boolean {
        return ch === undefined || isWs(ch) || ch === ")" || ch === ",";
    }

    /** `a,b,c` — a comma list is ALWAYS an OR (§3.2). */
    private readValueList(): RawValue[] {
        const out: RawValue[] = [];
        while (true) {
            const value = this.readSingleValue();
            if (value) out.push(value);
            if (this.at() === ",") {
                this.pos++;
                continue;
            }
            break;
        }
        return out;
    }

    /** `status:(open OR pending)` — the explicit spelling of a comma list. */
    private readValueGroup(): RawValue[] {
        const start = this.pos;
        this.pos++; // "("
        const out: RawValue[] = [];
        while (true) {
            this.skipWs();
            if (this.atEnd) {
                this.diag(
                    "warning",
                    "unbalanced_paren",
                    "Missing closing bracket — closed at the end of the query.",
                    [start, this.pos],
                );
                break;
            }
            if (this.at() === ")") {
                this.pos++;
                break;
            }
            if (this.at() === ",") {
                this.pos++;
                continue;
            }
            const keyword = this.peekKeyword();
            if (keyword) {
                // Inside a value group every connective means OR (§3.2); an AND
                // would contradict the multi-value semantics.
                this.pos += keyword.length;
                continue;
            }
            const before = this.pos;
            const value = this.readSingleValue();
            if (value) out.push(value);
            if (this.pos === before) this.pos++;
        }
        return out;
    }

    private readSingleValue(): RawValue | null {
        if (this.at() === '"') {
            const start = this.pos;
            const read = this.readQuoted();
            return { ...read, span: [start, this.pos] };
        }
        const start = this.pos;
        while (!this.atEnd) {
            const ch = this.at()!;
            if (isWs(ch) || VALUE_STOP.has(ch)) break;
            this.pos++;
        }
        const raw = this.src.slice(start, this.pos);
        return raw ? { raw, quoted: false, span: [start, this.pos] } : null;
    }

    /**
     * `/muster/` — a regular expression. Returns the pattern, or null when the
     * token is not one; then `pos` is untouched and the caller reads an ordinary
     * word. Only a token that STARTS with a slash and closes again counts, so
     * `mm/s` and a lone `/` stay search words.
     *
     * Backslash escapes are carried over verbatim (`\/` stays `\/`), which is
     * valid in both the JS and the Python engine and lets the canonical form
     * round-trip. A trailing `i` is accepted and dropped: the match is
     * case-insensitive anyway, like everything else in this index.
     */
    private readRegex(): string | null {
        if (this.at() !== "/") return null;
        let i = this.pos + 1;
        let pattern = "";
        let closed = false;
        while (i < this.src.length) {
            const ch = this.src[i];
            if (ch === "\\" && i + 1 < this.src.length) {
                pattern += ch + this.src[i + 1];
                i += 2;
                continue;
            }
            if (ch === "/") {
                closed = true;
                i++;
                break;
            }
            pattern += ch;
            i++;
        }
        if (!closed || !pattern) return null;
        const start = this.pos;
        this.pos = this.src[i] === "i" ? i + 1 : i;
        if (pattern.length > MAX_REGEX_LEN) {
            this.diag(
                "error",
                "invalid_regex",
                `The regular expression is longer than ${MAX_REGEX_LEN} characters.`,
                [start, this.pos],
                { params: { value: pattern.slice(0, 40), max: MAX_REGEX_LEN } },
            );
            return pattern;
        }
        try {
            new RegExp(pattern, "iu");
        } catch {
            try {
                // Without `u` a few patterns the Python engine accepts still
                // compile; only a genuinely broken one reaches the diagnostic.
                new RegExp(pattern, "i");
            } catch (error) {
                this.diag(
                    "error",
                    "invalid_regex",
                    `Invalid regular expression: ${(error as Error).message}`,
                    [start, this.pos],
                    { params: { value: pattern } },
                );
            }
        }
        return pattern;
    }

    /** `"…"` with `\"` and `\\` escapes; unterminated closes at end (§6). */
    private readQuoted(): { raw: string; quoted: boolean } {
        const start = this.pos;
        this.pos++; // opening quote
        let out = "";
        let closed = false;
        while (!this.atEnd) {
            const ch = this.at()!;
            if (ch === "\\") {
                const next = this.at(1);
                if (next !== undefined) {
                    out += next;
                    this.pos += 2;
                    continue;
                }
                this.pos++;
                continue;
            }
            if (ch === '"') {
                this.pos++;
                closed = true;
                break;
            }
            out += ch;
            this.pos++;
        }
        if (!closed) {
            this.diag(
                "warning",
                "unterminated_quote",
                "Missing closing quote — closed at the end of the query.",
                [start, this.pos],
            );
        }
        return { raw: out, quoted: true };
    }

    /** Raw token -> typed value, with the per-type diagnostics of §6. */
    private coerce(field: FilterField, token: RawValue): FilterValueNode {
        switch (field.type) {
            case "number":
                return this.coerceNumber(token);
            case "boolean":
                return this.coerceBoolean(token);
            case "date":
                return this.coerceDate(token);
            case "enum":
            case "ref":
                return this.coerceChoice(field, token);
            default:
                return { raw: token.raw, value: token.raw };
        }
    }

    private coerceNumber({ raw, span }: RawValue): FilterValueNode {
        if (raw === "") return { raw, value: null };
        const num = Number(raw.replace(",", "."));
        if (!Number.isFinite(num)) {
            this.diag("warning", "invalid_number", `"${raw}" is not a number.`, span, {
                params: { value: raw },
            });
            return { raw, value: null };
        }
        // No number field of the registry runs below zero (`year` is the
        // only one, and a report is not from -2004). The minus is a slip
        // — most often the negation prefix typed after the colon instead
        // of before the field — so the sign is dropped rather than the
        // filter: `jahr:-2004` searches 2004 and says so, where a
        // silently ignored value would look like a working filter.
        if (num < 0) {
            const positive = -num;
            this.diag(
                "warning",
                "negative_number",
                `"${raw}" is negative — read as ${positive}.`,
                span,
                {
                    params: { value: raw, positive },
                    suggestion: {
                        label: String(positive),
                        replacement: String(positive),
                    },
                },
            );
            return { raw, value: positive };
        }
        return { raw, value: num };
    }

    private coerceBoolean({ raw, span }: RawValue): FilterValueNode {
        const lower = raw.toLowerCase();
        if (["true", "1", "yes", "ja"].includes(lower)) return { raw, value: true };
        if (["false", "0", "no", "nein"].includes(lower)) return { raw, value: false };
        this.diag("warning", "invalid_boolean", `"${raw}" is neither true nor false.`, span, {
            params: { value: raw },
        });
        return { raw, value: null };
    }

    private coerceDate({ raw, span }: RawValue): FilterValueNode {
        if (isDateToken(raw)) return { raw, value: raw };
        this.diag("warning", "invalid_date", `"${raw}" is not a date.`, span, {
            params: { value: raw },
        });
        return { raw, value: null };
    }

    /** An `enum`/`ref` value: the option it names, or the raw text. */
    private coerceChoice(field: FilterField, { raw, span }: RawValue): FilterValueNode {
        const hit = matchValue(field, raw);
        if (hit) return { raw, value: hit.value, label: hit.label };
        // Only complain when the option list is actually known — before
        // `/api/filters` has answered, every value is provisional.
        if ((field.values?.length ?? 0) > 0) {
            const near = nearestValue(field, raw);
            this.diag(
                "warning",
                "unknown_enum_value",
                `"${raw}" is not a value of "${field.key}".`,
                span,
                {
                    params: { value: raw, field: field.key },
                    suggestion: near
                        ? { label: near.label || near.value, replacement: near.value }
                        : undefined,
                },
            );
        }
        return { raw, value: raw };
    }

    // --- text terms ---------------------------------------------------------

    private parseTextTerm(): TextNode | null {
        const start = this.pos;
        const pattern = this.readRegex();
        if (pattern !== null) {
            return {
                kind: "text",
                mode: "regex",
                value: pattern,
                span: [start, this.pos],
            };
        }
        let exact = false;
        if (this.at() === "=") {
            exact = true;
            this.pos++;
        }
        const word = this.readTermWord();
        let value = word.value;
        if (!value) return null;

        // Fuzzy is a SUFFIX on a bare word (`rechnung~`, `rechnung~1`) and is
        // deliberately opt-in — default fuzzy demos well and ruins real data.
        let fuzzyDigits: string | null = null;
        if (!word.quoted) {
            const match = /~(\d*)$/.exec(value);
            if (match) {
                fuzzyDigits = match[1];
                value = value.slice(0, match.index);
                if (!value) return null;
            }
        }

        const moded = this.termMode(value, exact, word.quoted, start);
        if (!moded) return null;
        value = moded.value;
        let mode = moded.mode;
        let fuzziness: 1 | 2 | undefined;
        if (fuzzyDigits !== null) {
            ({ mode, fuzziness } = this.applyFuzzy(mode, value, fuzzyDigits, start));
        }

        return { kind: "text", mode, value, fuzziness, span: [start, this.pos] };
    }

    /** The term's text: a quoted phrase, or a bare word up to the next stop. */
    private readTermWord(): { value: string; quoted: boolean } {
        if (this.at() === '"') return { value: this.readQuoted().raw, quoted: true };
        const from = this.pos;
        while (!this.atEnd) {
            const ch = this.at()!;
            if (isWs(ch) || ch === "(" || ch === ")" || ch === '"' || ch === ",") break;
            this.pos++;
        }
        return { value: this.src.slice(from, this.pos), quoted: false };
    }

    /**
     * Exact, phrase, wildcard or analyzed. A too-short leading wildcard is cut
     * off (with a warning); null when nothing is left of the term then.
     */
    private termMode(
        value: string,
        exact: boolean,
        quoted: boolean,
        start: number,
    ): { mode: TextMode; value: string } | null {
        if (exact) return { mode: "exact", value };
        // `*` and `?` inside quotes are literal (§3.3) — a quoted term is a
        // phrase, never a pattern.
        if (quoted) return { mode: "phrase", value };
        if (!value.includes("*") && !value.includes("?")) return { mode: "analyzed", value };
        let mode: TextMode = "wildcard";
        const literal = value.replace(/[*?]/g, "");
        if (
            (value.startsWith("*") || value.startsWith("?")) &&
            literal.length < MIN_LEADING_WILDCARD_LEN
        ) {
            this.diag(
                "warning",
                "leading_wildcard_too_short",
                `A leading wildcard needs at least ${MIN_LEADING_WILDCARD_LEN} characters — searched as "${value.replace(/^[*?]+/, "")}".`,
                [start, this.pos],
                { params: { min: MIN_LEADING_WILDCARD_LEN } },
            );
            value = value.replace(/^[*?]+/, "");
            if (!value.includes("*") && !value.includes("?")) mode = "analyzed";
            if (!value) return null;
        }
        return { mode, value };
    }

    /** What a `~` suffix makes of a term read in `mode`. */
    private applyFuzzy(
        mode: TextMode,
        value: string,
        fuzzyDigits: string,
        start: number,
    ): { mode: TextMode; fuzziness: 1 | 2 | undefined } {
        if (mode !== "analyzed") {
            this.diag(
                "info",
                "fuzzy_ignored",
                "Fuzzy search does not apply to this term — ignored.",
                [start, this.pos],
            );
            return { mode, fuzziness: undefined };
        }
        if (value.length < MIN_FUZZY_LEN) {
            // `~` still counts: it is what asks for spelling variants and
            // synonyms, and short technical abbreviations (FSW, WIG) are
            // exactly where those rings matter most. Only the edit-distance
            // part is dropped — on a three-letter word it is noise.
            this.diag(
                "info",
                "fuzzy_too_short",
                `Typo tolerance needs at least ${MIN_FUZZY_LEN} characters — variants and synonyms still apply.`,
                [start, this.pos],
                { params: { min: MIN_FUZZY_LEN } },
            );
            return { mode: "fuzzy", fuzziness: undefined };
        }
        if (fuzzyDigits === "") return { mode: "fuzzy", fuzziness: 2 };
        if (fuzzyDigits === "1" || fuzzyDigits === "2") {
            return { mode: "fuzzy", fuzziness: Number(fuzzyDigits) as 1 | 2 };
        }
        this.diag("warning", "fuzziness_clamped", "Fuzzy distance must be 1 or 2 — using 2.", [
            start,
            this.pos,
        ]);
        return { mode: "fuzzy", fuzziness: 2 };
    }
}

/**
 * Merge duplicate clauses of the same `multi` field inside one AND level into a
 * single OR clause (§3.2). Repeating a field key is the single most common user
 * error with this syntax — `status:open status:pending` is an AND and therefore
 * usually finds nothing. Negated clauses are left alone: they mean something
 * sensible as an AND already.
 */
function mergeDuplicates(
    node: QueryNode | null,
    registry: Registry,
    diagnostics: Diagnostic[],
): QueryNode | null {
    if (!node) return null;
    switch (node.kind) {
        case "filter":
        case "text":
            return node;
        case "not":
            return {
                kind: "not",
                child: mergeDuplicates(node.child, registry, diagnostics)!,
            };
        case "group":
            return {
                kind: "group",
                child: mergeDuplicates(node.child, registry, diagnostics)!,
            };
        case "or":
            return {
                kind: "or",
                children: node.children.map((c) => mergeDuplicates(c, registry, diagnostics)!),
            };
        case "and":
            return mergeAndLevel(
                node.children.map((c) => mergeDuplicates(c, registry, diagnostics)!),
                registry,
                diagnostics,
            );
    }
}

/** The plain `:` clauses of `multi` fields among `children`, by field key. */
function multiClausesByField(children: QueryNode[], registry: Registry): Map<string, FilterNode[]> {
    const byField = new Map<string, FilterNode[]>();
    for (const child of children) {
        if (child.kind !== "filter" || child.op !== ":") continue;
        const field = registry.find((f) => f.key === child.field);
        if (!field?.multi) continue;
        const bucket = byField.get(child.field) ?? [];
        bucket.push(child);
        byField.set(child.field, bucket);
    }
    return byField;
}

/** One AND level of {@link mergeDuplicates}, its children already merged. */
function mergeAndLevel(
    children: QueryNode[],
    registry: Registry,
    diagnostics: Diagnostic[],
): QueryNode {
    const merged = new Map<FilterNode, FilterNode>();
    const dropped = new Set<FilterNode>();
    for (const [field, bucket] of multiClausesByField(children, registry)) {
        if (bucket.length < 2) continue;
        const values: FilterValueNode[] = [];
        for (const clause of bucket) {
            for (const value of clause.values) {
                if (!values.some((v) => v.value === value.value)) values.push(value);
            }
        }
        const span: [number, number] = [
            Math.min(...bucket.map((c) => c.span[0])),
            Math.max(...bucket.map((c) => c.span[1])),
        ];
        merged.set(bucket[0], { ...bucket[0], values, span });
        for (const clause of bucket.slice(1)) dropped.add(clause);
        diagnostics.push({
            severity: "info",
            code: "merged_duplicate_field",
            message: `Combined ${bucket.length} "${field}" filters into one (any of the values).`,
            params: { field, count: bucket.length },
            span,
        });
    }
    const next = children
        .filter((c) => !(c.kind === "filter" && dropped.has(c)))
        .map((c) => (c.kind === "filter" ? (merged.get(c) ?? c) : c));
    return next.length === 1 ? next[0] : { kind: "and", children: next };
}

/** Simple mode: whitespace tokenization, every token an `analyzed` term (§0). */
export function parseSimple(source: string): Ast {
    const root: QueryNode[] = [];
    const re = /\S+/g;
    let match: RegExpExecArray | null;
    while ((match = re.exec(source)) !== null) {
        root.push({
            kind: "text",
            mode: "analyzed",
            value: match[0],
            span: [match.index, match.index + match[0].length],
        });
    }
    return {
        version: AST_VERSION,
        root: root.length === 0 ? null : root.length === 1 ? root[0] : { kind: "and", children: root },
        diagnostics: [],
    };
}

/** Advanced mode: the full grammar. Never throws (§6). */
export function parse(source: string, registry: Registry, locale?: string): Ast {
    try {
        const parser = new Parser(source, registry, locale);
        let root = parser.parseTop();
        const diagnostics = parser.diagnostics;
        root = mergeDuplicates(root, registry, diagnostics);

        const clauses = clauseCount(root);
        if (clauses > MAX_CLAUSES) {
            diagnostics.push({
                severity: "error",
                code: "too_many_clauses",
                message: `The query has ${clauses} conditions — at most ${MAX_CLAUSES} are allowed.`,
                params: { count: clauses, max: MAX_CLAUSES },
                span: [0, source.length],
            });
        }
        const nesting = depth(root);
        if (nesting > MAX_DEPTH) {
            diagnostics.push({
                severity: "error",
                code: "too_deep",
                message: `The query is nested ${nesting} levels deep — at most ${MAX_DEPTH} are allowed.`,
                params: { depth: nesting, max: MAX_DEPTH },
                span: [0, source.length],
            });
        }
        diagnostics.sort((a, b) => a.span[0] - b.span[0] || a.span[1] - b.span[1]);
        return { version: AST_VERSION, root, diagnostics };
    } catch (error) {
        // Last line of defence (§6): a user must always get results.
        if (typeof console !== "undefined") {
            console.error("query parser failed, falling back to a plain text search", error);
        }
        const trimmed = source.trim();
        return {
            version: AST_VERSION,
            root: trimmed
                ? { kind: "text", mode: "analyzed", value: trimmed, span: [0, source.length] }
                : null,
            diagnostics: [
                {
                    severity: "warning",
                    code: "parse_failed",
                    message: "The query could not be interpreted — searched as plain text.",
                    span: [0, source.length],
                },
            ],
        };
    }
}
